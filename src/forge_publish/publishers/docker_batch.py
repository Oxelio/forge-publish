"""Explicit sequential Docker release manifests."""

from __future__ import annotations

import tomllib
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from ..config import Config, resolve_token
from ..errors import PackageError
from . import docker, docker_archive

MAX_MANIFEST = 64 * 1024
MAX_IMAGES = 32
_FIELDS = {"source", "archive", "package", "version"}


@dataclass(frozen=True)
class Entry:
    source: str | None
    archive: Path | None
    package: str
    version: str


@dataclass(frozen=True)
class OpenArchive:
    path: Path
    stream: BinaryIO
    signature: tuple[int, int, int]
    contents: docker_archive.ArchiveContents
    selected: docker_archive.ArchiveTag


@dataclass(frozen=True)
class PreparedImage:
    publication: docker.PublishPlan
    image_id: str | None = None
    archive: OpenArchive | None = None

    @property
    def target(self) -> str:
        return docker_archive.canonical_reference(self.publication.target)

    def writes(self) -> set[str]:
        tags = {self.target}
        if self.archive is not None:
            tags.update(self.archive.contents.tags)
        return tags

    def reads(self) -> set[str]:
        source = self.publication.source
        if self.archive is not None or docker._IMAGE_ID.fullmatch(source):
            return set()
        return {docker_archive.canonical_reference(source)}


@dataclass
class Result:
    target: str
    status: str = "not attempted"
    digest: str | None = None


def _entry(raw: object, directory: Path) -> Entry:
    if not isinstance(raw, dict) or set(raw) - _FIELDS:
        raise PackageError("Invalid manifest entry or unsupported field.")
    for value in raw.values():
        if (
            not isinstance(value, str)
            or not value
            or value.strip() != value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise PackageError("Manifest fields must be nonempty strings.")
    source = raw.get("source")
    archive = raw.get("archive")
    if source is None and archive is None:
        raise PackageError("Manifest entry requires source or archive.")
    if "package" not in raw or "version" not in raw:
        raise PackageError("Manifest entry requires explicit package and version.")
    archive_path = Path(archive) if archive is not None else None
    if (
        archive_path is not None
        and archive_path.anchor
        and not archive_path.is_absolute()
    ):
        raise PackageError("Drive-relative archive paths are ambiguous.")
    return Entry(
        source,
        directory / archive_path if archive_path is not None else None,
        raw["package"],
        raw["version"],
    )


def read_manifest(path: Path) -> list[Entry]:
    try:
        if not path.is_file():
            raise PackageError("Manifest must be a readable regular file.")
        with path.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            raise PackageError("Manifest exceeds the 64 KiB size limit.")
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise PackageError("Unable to read valid UTF-8 TOML manifest.") from exc
    images = data.get("images")
    if (
        set(data) != {"images"}
        or not isinstance(images, list)
        or not 1 <= len(images) <= MAX_IMAGES
    ):
        raise PackageError(
            "Manifest requires 1–32 [[images]] entries and no other keys."
        )
    entries: list[Entry] = []
    for index, raw_entry in enumerate(images, start=1):
        try:
            entries.append(_entry(raw_entry, path.absolute().parent))
        except PackageError as exc:
            raise PackageError(f"Manifest image {index}: {exc}") from exc
    return entries


def _prepare(
    config: Config, cli: docker.DockerCLI, entry: Entry, stack: ExitStack
) -> PreparedImage:
    if entry.archive is None:
        if entry.source is None:
            raise PackageError("Local image source is required.")
        publication = docker.plan(config, entry.source, entry.package, entry.version)
        image_id = docker._image_id(cli, publication.source)
        docker._target_exists(cli, publication.target, image_id)
        return PreparedImage(publication, image_id)
    if not entry.archive.is_file():
        raise PackageError("Docker archive must be a readable regular file.")
    stream = stack.enter_context(entry.archive.open("rb"))
    signature = docker._file_signature(stream)
    contents = docker_archive.inspect(stream)
    docker._verify_unchanged(stream, signature)
    selected = contents.select(entry.source)
    publication = docker.plan(config, selected.reference, entry.package, entry.version)
    docker._preflight_archive(cli, contents, selected, publication)
    archive = OpenArchive(entry.archive, stream, signature, contents, selected)
    return PreparedImage(publication, archive=archive)


def _check_conflicts(images: list[PreparedImage]) -> None:
    targets = {image.target for image in images}
    if len(targets) != len(images):
        raise PackageError("Duplicate manifest destination.")
    writes: set[str] = set()
    reads: set[str] = set()
    for image in images:
        image_writes = image.writes()
        image_reads = image.reads()
        if writes & (image_writes | image_reads) or reads & image_writes:
            raise PackageError("Cross-entry local tag conflict in manifest.")
        writes.update(image_writes)
        reads.update(image_reads)


def _prepare_all(
    config: Config, cli: docker.DockerCLI, entries: list[Entry], stack: ExitStack
) -> list[PreparedImage]:
    images: list[PreparedImage] = []
    for index, entry in enumerate(entries, start=1):
        try:
            images.append(_prepare(config, cli, entry, stack))
        except (PackageError, OSError) as exc:
            detail = (
                str(exc) if isinstance(exc, PackageError) else "Cannot read archive."
            )
            raise PackageError(f"Manifest image {index}: {detail}") from exc
    _check_conflicts(images)
    return images


def _print_plan(images: list[PreparedImage], allow_existing_tag: bool) -> None:
    print(f"Docker release: {len(images)} images")
    print(f"Remote replacement : {'allowed' if allow_existing_tag else 'refused'}")
    for index, image in enumerate(images, start=1):
        publication = image.publication
        print(f"[{index}] Source : {publication.source}")
        if image.archive is not None:
            print(f"    Archive: {str(image.archive.path)!r}")
            print("    Tags to load: " + ", ".join(sorted(image.archive.contents.tags)))
        elif image.image_id is not None:
            print(f"    Image ID: {image.image_id}")
        print(f"    Target : {publication.target}")


def _ready_image(cli: docker.DockerCLI, image: PreparedImage) -> str:
    publication = image.publication
    archive = image.archive
    if archive is not None:
        docker._preflight_archive(cli, archive.contents, archive.selected, publication)
        return docker._load_archive(
            cli, archive.stream, archive.contents, archive.selected, archive.signature
        )
    image_id = docker._image_id(cli, publication.source)
    if image_id != image.image_id:
        raise PackageError("Local source image changed after manifest preflight.")
    return image_id


def _remote_preflight(
    config: Config,
    cli: docker.DockerCLI,
    images: list[PreparedImage],
    allow_existing_tag: bool,
) -> str:
    token = resolve_token(config)
    config.token = token
    for image in images:
        docker._preflight_remote(
            config, cli, image.publication, allow_existing_tag=allow_existing_tag
        )
    return token


def _summary(results: list[Result]) -> None:
    print("Release summary:")
    for index, result in enumerate(results, start=1):
        digest = f" ({result.digest})" if result.digest else ""
        print(f"[{index}] {result.status}: {result.target}{digest}")


def _execute(
    config: Config,
    cli: docker.DockerCLI,
    images: list[PreparedImage],
    *,
    allow_existing_tag: bool,
) -> None:
    results = [Result(image.publication.target) for image in images]
    try:
        token = _remote_preflight(config, cli, images, allow_existing_tag)
        with docker._authenticated_cli(
            config, cli, images[0].publication.authority, token
        ) as isolated:
            for image, result in zip(images, results, strict=True):
                try:
                    docker._check_remote_tag(
                        config,
                        image.publication,
                        allow_existing_tag=allow_existing_tag,
                    )
                    image_id = _ready_image(isolated, image)
                    result.digest = docker._push_image(
                        isolated, image.publication, image_id
                    )
                    result.status = "success"
                except PackageError:
                    result.status = "failed"
                    raise
                except OSError as exc:
                    result.status = "failed"
                    raise PackageError("Unable to use archive during release.") from exc
    finally:
        _summary(results)


def publish(
    config: Config,
    manifest: Path,
    *,
    dry_run: bool,
    allow_existing_tag: bool = False,
) -> None:
    entries = read_manifest(manifest)
    cli = docker._local_cli()
    try:
        with ExitStack() as stack:
            images = _prepare_all(config, cli, entries, stack)
            _print_plan(images, allow_existing_tag)
            if dry_run:
                print("DRY RUN — no authentication, remote check, load, tag or push.")
                return
            _execute(config, cli, images, allow_existing_tag=allow_existing_tag)
    except OSError as exc:
        raise PackageError("Unable to read or use manifest archives.") from exc
