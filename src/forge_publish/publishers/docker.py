from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, urlsplit

import requests

from ..config import TOKEN_ENV_VAR, Config
from ..errors import PackageError
from ..tls import create_session, request_failure_reason
from . import docker_archive

_COMPONENT = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")
_TAG = re.compile(r"\w[\w.-]{0,127}", re.ASCII)
_IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
_SOURCE = re.compile(r"[a-z0-9][a-z0-9._:/-]*")
_DIGEST = re.compile(r"(?m)^\S+: digest: (sha256:[a-f0-9]{64})\b")
_DEFAULT_INSECURE_NETWORKS = {"127.0.0.0/8", "::1/128"}
_DOCKER_HUB = {"docker.io", "index.docker.io", "registry-1.docker.io"}


@dataclass(frozen=True)
class PublishPlan:
    source: str
    authority: str
    hostname: str
    owner: str
    package: str
    version: str

    @property
    def target(self) -> str:
        return f"{self.authority}/{self.owner}/{self.package}:{self.version}"


def _registry(config: Config) -> tuple[str, str]:
    try:
        parsed = urlsplit(config.url)
        port = parsed.port
    except ValueError as exc:
        raise PackageError("Invalid Docker registry URL.") from exc

    hostname = parsed.hostname
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.path not in ("", "/")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or hostname in _DOCKER_HUB
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", hostname)
        or ("." not in hostname and port is None)
        or port == 0
    ):
        raise PackageError(
            "Docker requires a canonical HTTPS registry URL with a DNS name "
            "or IPv4 address, no subpath, and a dot or explicit port."
        )

    authority = hostname if port is None else f"{hostname}:{port}"
    return authority, hostname


def _source_parts(source: str) -> tuple[str | None, str | None]:
    if _IMAGE_ID.fullmatch(source):
        return None, None

    name, separator, tag = source.rpartition(":")
    if not separator or not _SOURCE.fullmatch(name) or not _TAG.fullmatch(tag):
        raise PackageError(
            "Specify an explicit tagged local image (name:tag) or full sha256 "
            "image ID with --package and --version."
        )
    parts = name.split("/")
    if not _COMPONENT.fullmatch(parts[-1]):
        raise PackageError("Invalid local Docker image name.")
    return parts[-1], tag


def plan(
    config: Config,
    source: str,
    package: str | None,
    version: str | None,
) -> PublishPlan:
    authority, hostname = _registry(config)
    source_name, source_tag = _source_parts(source)
    owner = config.owner.lower()
    package = source_name if package is None else package.lower()

    if not _COMPONENT.fullmatch(owner):
        raise PackageError("Forgejo owner is not a valid Docker namespace.")
    if package is None or not _COMPONENT.fullmatch(package):
        raise PackageError("Specify a valid single-component --package name.")
    if version is None:
        if source_tag is None or source_tag == "latest":
            raise PackageError("Specify --version; latest is never implicit.")
        version = source_tag
    if not _TAG.fullmatch(version):
        raise PackageError("Invalid Docker version/tag (maximum 128 characters).")
    if len(f"{owner}/{package}") > 255:
        raise PackageError("Docker repository name exceeds 255 characters.")
    return PublishPlan(source, authority, hostname, owner, package, version)


def _environment() -> dict[str, str]:
    excluded = {TOKEN_ENV_VAR.casefold(), "docker_auth_config"}
    return {k: v for k, v in os.environ.items() if k.casefold() not in excluded}


@dataclass(frozen=True)
class DockerCLI:
    executable: str
    environment: dict[str, str]
    host: str | None = None
    config_dir: Path | None = None

    def run(
        self,
        arguments: list[str],
        *,
        operation: str,
        password: str | None = None,
        stream: BinaryIO | None = None,
    ) -> str:
        command = [self.executable]
        if self.config_dir is not None:
            command.extend(["--config", str(self.config_dir)])
        if self.host is not None:
            command.extend(["--host", self.host])
        command.extend(arguments)
        stdin_text = None if stream is not None else ""
        if password is not None:
            stdin_text = password + "\n"
        try:
            result = subprocess.run(
                command,
                input=stdin_text,
                stdin=stream,
                capture_output=True,
                text=True,
                errors="replace",
                env=self.environment,
                check=False,
            )
        except OSError as exc:
            raise PackageError(f"Unable to execute Docker {operation}.") from exc
        if result.returncode:
            # Never include subprocess output: registry errors can echo secrets.
            raise PackageError(
                f"Docker {operation} failed (exit {result.returncode}). "
                "Check the selected daemon, image, registry TLS and permissions."
            )
        return result.stdout.strip()


def _local_cli() -> DockerCLI:
    executable = shutil.which("docker")
    if executable is None:
        raise PackageError("Docker CLI is not installed or available in PATH.")
    environment = _environment()
    cli = DockerCLI(executable, environment)
    docker_vars = {key.upper(): value for key, value in environment.items()}
    host = docker_vars.get("DOCKER_HOST")
    if docker_vars.get("DOCKER_CONTEXT") or not host:
        context = cli.run(["context", "show"], operation="context discovery")
        host = cli.run(
            [
                "context",
                "inspect",
                "--format",
                "{{.Endpoints.docker.Host}}",
                "--",
                context,
            ],
            operation="context inspection",
        )
    if not host or not host.startswith(("unix:///", "npipe:////./pipe/")):
        raise PackageError(
            "Docker publishing supports local Unix socket and Windows named-pipe "
            "contexts only; remote TCP/SSH contexts are not supported."
        )
    excluded = {
        "docker_context",
        "docker_host",
        "docker_tls",
        "docker_tls_verify",
        "docker_cert_path",
        "docker_api_version",
    }
    clean = {k: v for k, v in environment.items() if k.casefold() not in excluded}
    return DockerCLI(executable=executable, environment=clean, host=host)


def _image_id(cli: DockerCLI, reference: str) -> str:
    image_id = cli.run(
        ["image", "inspect", "--format", "{{.Id}}", "--", reference],
        operation="image inspection",
    )
    if not _IMAGE_ID.fullmatch(image_id):
        raise PackageError("Docker did not return a single valid image ID.")
    return image_id


def _local_tag_ids(cli: DockerCLI, target: str) -> set[str]:
    output = cli.run(
        ["image", "ls", "--quiet", "--no-trunc", "--", target],
        operation="local target inspection",
    )
    return set(output.splitlines())


def _target_exists(cli: DockerCLI, target: str, image_id: str) -> bool:
    ids = _local_tag_ids(cli, target)
    if not ids:
        return False
    if ids != {image_id}:
        raise PackageError(
            "Destination tag already refers to another local image. "
            "Choose a different destination or resolve the collision manually."
        )
    return True


def _require_secure_registry(cli: DockerCLI, publication: PublishPlan) -> None:
    raw = cli.run(
        ["info", "--format", "{{json .RegistryConfig}}"],
        operation="registry security inspection",
    )
    try:
        config = json.loads(raw)
        networks = {
            str(ipaddress.ip_network(network))
            for network in config["InsecureRegistryCIDRs"]
        }
        indexes = config["IndexConfigs"]
        if not isinstance(indexes, dict):
            raise TypeError
        insecure = {
            name.casefold()
            for name, info in indexes.items()
            if info["Secure"] is not True
        }
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PackageError("Unable to verify Docker registry TLS policy.") from exc
    if (
        networks - _DEFAULT_INSECURE_NETWORKS
        or publication.authority.casefold() in insecure
        or publication.hostname.casefold() in insecure
    ):
        raise PackageError(
            "Docker daemon permits insecure registries. Remove custom insecure "
            "CIDRs or the insecure target registry before publishing."
        )
    try:
        addresses = socket.getaddrinfo(publication.hostname, None)
        if not addresses:
            raise ValueError
        ips = [ipaddress.ip_address(str(address[4][0])) for address in addresses]
        if any(ip.is_loopback for ip in ips):
            raise PackageError(
                "Docker treats loopback registries as insecure. Use a non-loopback "
                "registry address with a trusted TLS certificate."
            )
    except (OSError, ValueError) as exc:
        raise PackageError("Unable to resolve the Docker registry securely.") from exc


def _check_remote_tag(
    config: Config, publication: PublishPlan, *, allow_existing_tag: bool
) -> None:
    if not config.token:
        raise PackageError("No Forgejo token configured.")
    owner = quote(publication.owner, safe="")
    package = quote(publication.package, safe="")
    version = quote(publication.version, safe="")
    url = (
        f"{config.url.rstrip('/')}/api/v1/packages/{owner}/container/"
        f"{package}/{version}"
    )
    token = config.token

    def authenticate(request: requests.PreparedRequest) -> requests.PreparedRequest:
        request.headers["Authorization"] = f"token {token}"
        return request

    try:
        with (
            create_session() as session,
            session.get(
                url,
                auth=authenticate,
                timeout=(10, 30),
                verify=config.tls.verify,
                allow_redirects=False,
                stream=True,
            ) as response,
        ):
            status = response.status_code
    except requests.RequestException as exc:
        raise PackageError(
            f"Forgejo tag check failed. {request_failure_reason(exc)}"
        ) from exc
    except OSError as exc:
        raise PackageError(
            "Forgejo tag check failed. Check the configured TLS CA bundle."
        ) from exc
    if status == 404:
        return
    if status == 200:
        if allow_existing_tag:
            return
        raise PackageError(
            "The destination package version already exists. "
            "Use --allow-existing-tag only if replacement is intentional."
        )
    raise PackageError(
        f"Forgejo tag check failed (HTTP {status}). "
        "Check the canonical URL and package read/write permissions."
    )


def _isolated_cli(cli: DockerCLI, directory: Path) -> DockerCLI:
    # A nonempty auths map prevents Docker's automatic native-store discovery.
    # This placeholder is not a credential and is never used for publication.
    (directory / "config.json").write_text(
        json.dumps({"auths": {"forge-publish.invalid": {}}}),
        encoding="utf-8",
    )
    environment = {
        key: value
        for key, value in cli.environment.items()
        if key.casefold() != "docker_config"
    }
    return DockerCLI(
        executable=cli.executable,
        environment=environment,
        host=cli.host,
        config_dir=directory,
    )


def publish(
    config: Config,
    source: str,
    package: str | None,
    version: str | None,
    *,
    dry_run: bool,
    allow_existing_tag: bool = False,
) -> None:
    publication = plan(config, source, package, version)
    cli = _local_cli()
    image_id = _image_id(cli, publication.source)
    _target_exists(cli, publication.target, image_id)

    print(f"Source : {publication.source} ({image_id})")
    print(f"Target : {publication.target}")
    print(f"Remote replacement : {'allowed' if allow_existing_tag else 'refused'}")
    if dry_run:
        print("DRY RUN — no authentication, remote check, tag or push.")
        return

    token = _preflight_remote(
        config, cli, publication, allow_existing_tag=allow_existing_tag
    )
    _push(config, cli, publication, image_id, token)


def _preflight_remote(
    config: Config,
    cli: DockerCLI,
    publication: PublishPlan,
    *,
    allow_existing_tag: bool,
) -> str:
    token = config.token
    if not token or any(character in token for character in ("\r", "\n")):
        raise PackageError("A valid single-line Forgejo token is required.")
    _require_secure_registry(cli, publication)
    _check_remote_tag(config, publication, allow_existing_tag=allow_existing_tag)
    return token


@contextmanager
def _authenticated_cli(
    config: Config, cli: DockerCLI, authority: str, token: str
) -> Iterator[DockerCLI]:
    try:
        with tempfile.TemporaryDirectory(prefix="forge-publish-docker-") as directory:
            isolated = _isolated_cli(cli, Path(directory))
            isolated.run(
                [
                    "login",
                    f"--username={config.username}",
                    "--password-stdin",
                    authority,
                ],
                operation="login",
                password=token,
            )
            yield isolated
    except OSError as exc:
        raise PackageError(
            "Unable to create, use or clean temporary Docker files."
        ) from exc


def _push_image(cli: DockerCLI, publication: PublishPlan, image_id: str) -> str | None:
    if not _target_exists(cli, publication.target, image_id):
        cli.run(
            ["image", "tag", image_id, publication.target],
            operation="tag",
        )
    if _image_id(cli, publication.target) != image_id:
        raise PackageError("Destination image changed before publication.")
    output = cli.run(["image", "push", publication.target], operation="push")
    digest = _DIGEST.search(output)
    return digest.group(1) if digest is not None else None


def _push(
    config: Config,
    cli: DockerCLI,
    publication: PublishPlan,
    image_id: str,
    token: str,
) -> None:
    with _authenticated_cli(config, cli, publication.authority, token) as isolated:
        digest = _push_image(isolated, publication, image_id)
    if digest is not None:
        print(f"Digest : {digest}")
    print(f"Published successfully: {publication.target}")


def _require_absent(cli: DockerCLI, reference: str) -> None:
    canonical = docker_archive.canonical_reference(reference)
    registry, _, repository = canonical.partition("/")
    familiar = canonical
    if registry == "docker.io":
        namespace, _, image = repository.partition("/")
        familiar = image if namespace == "library" and "/" not in image else repository
    for candidate in sorted({reference, canonical, familiar}):
        if _local_tag_ids(cli, candidate):
            raise PackageError(
                f"Archive publication refuses existing local tag: {reference}. "
                "Use the local-image command or resolve the collision manually."
            )


def _preflight_archive(
    cli: DockerCLI,
    contents: docker_archive.ArchiveContents,
    selected: docker_archive.ArchiveTag,
    publication: PublishPlan,
) -> None:
    target = docker_archive.canonical_reference(publication.target)
    if target in contents.tags and contents.tags[target] != selected:
        raise PackageError("Destination conflicts with another embedded archive tag.")
    for tag in contents.tags.values():
        _require_absent(cli, tag.reference)
    if target not in contents.tags:
        _require_absent(cli, publication.target)


def _file_signature(stream: BinaryIO) -> tuple[int, int, int]:
    info = os.fstat(stream.fileno())
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _verify_unchanged(stream: BinaryIO, signature: tuple[int, int, int]) -> None:
    if _file_signature(stream) != signature:
        raise PackageError("Docker archive changed during inspection or loading.")


def _load_archive(
    cli: DockerCLI,
    stream: BinaryIO,
    contents: docker_archive.ArchiveContents,
    selected: docker_archive.ArchiveTag,
    signature: tuple[int, int, int],
) -> str:
    _verify_unchanged(stream, signature)
    stream.seek(0)
    try:
        cli.run(["image", "load", "--quiet"], operation="load", stream=stream)
    except PackageError as exc:
        raise PackageError(
            "Docker load failed; images or tags may have been partially loaded. "
            "No publication was attempted. Inspect the daemon before retrying."
        ) from exc
    _verify_unchanged(stream, signature)
    loaded: dict[str, str] = {}
    for tag in contents.tags.values():
        image_id = _image_id(cli, tag.reference)
        if not tag.matches(image_id):
            raise PackageError(
                f"Loaded image identity does not match archive metadata: "
                f"{tag.reference}. "
                "No publication was attempted."
            )
        loaded[tag.reference] = image_id
    return loaded[selected.reference]


def publish_archive(
    config: Config,
    archive: Path,
    source: str | None,
    package: str | None,
    version: str | None,
    *,
    dry_run: bool,
    allow_existing_tag: bool = False,
) -> None:
    if not archive.is_file():
        raise PackageError("Docker archive must be a readable regular file.")
    try:
        with archive.open("rb") as stream:
            signature = _file_signature(stream)
            contents = docker_archive.inspect(stream)
            _verify_unchanged(stream, signature)
            selected = contents.select(source)
            publication = plan(config, selected.reference, package, version)
            cli = _local_cli()
            _preflight_archive(cli, contents, selected, publication)

            print(f"Archive: {archive}")
            print(f"Source : {selected.reference}")
            print(f"Target : {publication.target}")
            print("Tags to load: " + ", ".join(sorted(contents.tags)))
            if dry_run:
                print("DRY RUN — no load, authentication, remote check, tag or push.")
                return

            token = _preflight_remote(
                config, cli, publication, allow_existing_tag=allow_existing_tag
            )
            # Recheck tags immediately before load, using the same daemon.
            _preflight_archive(cli, contents, selected, publication)
            image_id = _load_archive(cli, stream, contents, selected, signature)
            _push(config, cli, publication, image_id, token)
    except OSError as exc:
        raise PackageError("Unable to read or use Docker archive.") from exc
