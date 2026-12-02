from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any

import requests
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, sys_tags
from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version

from .errors import ForgePublishError

NAME = "forge-publish"
INDEX = "https://pypi.org/simple/"
RELEASES = "https://pypi.org/pypi/forge-publish/json"
MAX_RESPONSE = 4 * 1024 * 1024
MANUAL = (
    "Use the original installation manager and source to upgrade manually "
    "(pipx upgrade forge-publish, or python -m pip install --upgrade forge-publish "
    "inside its virtual environment)."
)
_ENVIRONMENT = {
    "path",
    "home",
    "userprofile",
    "systemroot",
    "windir",
    "systemdrive",
    "comspec",
    "pathext",
    "temp",
    "tmp",
    "tmpdir",
    "appdata",
    "localappdata",
    "xdg_data_home",
    "xdg_cache_home",
    "xdg_config_home",
    "pipx_home",
    "pipx_bin_dir",
    "pipx_man_dir",
    "pipx_shared_libs",
    "pipx_local_venvs",
    "lang",
    "lc_all",
    "lc_ctype",
    "programfiles",
    "programfiles(x86)",
    "programdata",
}


class UpdateError(ForgePublishError):
    """Raised when an update cannot be checked or performed safely."""


@dataclass(frozen=True)
class Installation:
    version: Version
    manager: str
    executable: str


def _unsupported(reason: str) -> UpdateError:
    return UpdateError(f"{reason} {MANUAL}")


def _environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.casefold() in _ENVIRONMENT}
    env.update(
        {
            "PIP_CONFIG_FILE": os.devnull,
            "PIP_INDEX_URL": INDEX,
            "PIP_ONLY_BINARY": ":all:",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "PIP_KEYRING_PROVIDER": "disabled",
            "PIPX_DISABLE_SHARED_LIBS_AUTO_UPGRADE": "1",
            "PIPX_DEFAULT_BACKEND": "pip",
        }
    )
    return env


def _run(command: list[str], env: dict[str, str], operation: str) -> str:
    try:
        result = subprocess.run(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"Unable to complete {operation}. {MANUAL}") from exc
    if result.returncode:
        # Package manager output can contain private paths or credentials.
        raise UpdateError(f"{operation} failed (exit {result.returncode}). {MANUAL}")
    return result.stdout.strip()


def _pipx(prefix: Path, metadata: Path, env: dict[str, str]) -> str:
    try:
        with metadata.open("rb") as stream:
            raw = stream.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise _unsupported("pipx installation metadata is too large.")
        data = json.loads(raw)
        package = data["main_package"]
        if (
            package["package"] != NAME
            or package["package_or_url"] != NAME
            or package.get("pip_args")
            or package.get("pinned")
            or package.get("suffix")
            or package.get("lock_file")
            or package.get("cooldown_days")
            or data.get("injected_packages")
            or data.get("venv_args")
            or data.get("environment") not in (None, NAME)
            or data.get("backend", "pip") not in (None, "pip")
        ):
            raise _unsupported("Custom, pinned or ambiguous pipx environment.")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise _unsupported("Cannot verify pipx installation metadata.") from exc

    executable = shutil.which("pipx")
    if executable is None:
        raise _unsupported("pipx was not found on PATH.")
    if sys.platform == "win32" and Path(executable).suffix.lower() != ".exe":
        raise _unsupported("Unsupported pipx executable.")
    location = _run(
        [executable, "environment", "--value", "PIPX_LOCAL_VENVS"],
        env,
        "pipx environment discovery",
    )
    if not location or (Path(location) / NAME).resolve() != prefix:
        raise _unsupported("pipx does not manage the active environment.")
    return executable


def _check_source(env: dict[str, str]) -> None:
    # Indexed installations do not record the originating index (PEP 610).
    # Refuse known custom sources rather than silently switching them to PyPI.
    overrides = {
        "pip_extra_index_url",
        "pip_find_links",
        "pip_no_index",
        "pip_trusted_host",
        "pip_cert",
        "pip_client_cert",
    }
    for key, value in os.environ.items():
        name = key.casefold()
        if name == "pip_index_url" and value.rstrip("/") != INDEX.rstrip("/"):
            raise _unsupported("A custom pip index is configured.")
        if name in overrides and value:
            raise _unsupported("Custom pip source or trust settings are configured.")
    config_env = {k: v for k, v in env.items() if not k.startswith("PIP_")}
    config_file = os.environ.get("PIP_CONFIG_FILE")
    if config_file:
        config_env["PIP_CONFIG_FILE"] = config_file
    output = _run(
        [sys.executable, "-I", "-m", "pip", "config", "list"],
        config_env,
        "pip configuration inspection",
    )
    for line in output.splitlines():
        key, _, value = line.partition("=")
        setting = key.rsplit(".", 1)[-1]
        if (
            setting == "index-url"
            and value.strip("'\"").rstrip("/") != INDEX.rstrip("/")
        ):
            raise _unsupported("A custom pip index is configured.")
        if setting in {
            "extra-index-url",
            "find-links",
            "no-index",
            "trusted-host",
            "cert",
            "client-cert",
        }:
            raise _unsupported("Custom pip source or trust settings are configured.")


def installation(env: dict[str, str]) -> Installation:
    try:
        dist = distribution(NAME)
        version = Version(dist.version)
    except (PackageNotFoundError, InvalidVersion) as exc:
        raise _unsupported(
            "Cannot determine the installed distribution version."
        ) from exc
    prefix = Path(sys.prefix).resolve()
    if prefix == Path(sys.base_prefix).resolve():
        raise _unsupported("Only isolated virtual environments are supported.")
    if dist.read_text("direct_url.json") is not None:
        raise _unsupported(
            "Editable, local and direct-URL installations are unsupported."
        )
    if not Path(dist.locate_file("")).resolve().is_relative_to(prefix):
        raise _unsupported("Distribution is outside the active virtual environment.")
    try:
        settings = (prefix / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError as exc:
        raise _unsupported("Cannot verify the active virtual environment.") from exc
    options = {
        key.strip().lower(): value.strip().lower()
        for key, _, value in (line.partition("=") for line in settings.splitlines())
    }
    if options.get("include-system-site-packages") != "false":
        raise _unsupported(
            "Environments sharing system site packages are unsupported."
        )
    _check_source(env)
    metadata = prefix / "pipx_metadata.json"
    if metadata.exists():
        return Installation(version, "pipx", _pipx(prefix, metadata, env))
    if prefix.name == NAME and prefix.parent.name == "venvs":
        raise _unsupported("Possible pipx environment without valid metadata.")
    if (dist.read_text("INSTALLER") or "").strip() != "pip":
        raise _unsupported("Unknown installation manager.")
    if not sys.executable:
        raise _unsupported("Cannot locate the active Python interpreter.")
    _run([sys.executable, "-I", "-m", "pip", "--version"], env, "pip discovery")
    return Installation(version, "pip", sys.executable)


def _compatible(file: Any, version: Version, python: Version, tags: set[Tag]) -> bool:
    if not isinstance(file, dict) or file.get("yanked") is not False:
        return False
    if file.get("packagetype") != "bdist_wheel":
        return False
    try:
        filename = file.get("filename")
        if not isinstance(filename, str):
            return False
        name, wheel_version, _, wheel_tags = parse_wheel_filename(filename)
        requires = file.get("requires_python")
        if requires is not None:
            if not isinstance(requires, str):
                return False
            if not SpecifierSet(requires).contains(python, prereleases=True):
                return False
    except (KeyError, TypeError, InvalidSpecifier, InvalidWheelFilename):
        return False
    return (
        name == canonicalize_name(NAME)
        and wheel_version == version
        and not tags.isdisjoint(wheel_tags)
    )


def select_release(data: Any, installed: Version, python: Version) -> Version | None:
    if not isinstance(data, dict) or not isinstance(data.get("releases"), dict):
        raise UpdateError("PyPI returned invalid release metadata.")
    supported = set(sys_tags())
    candidates: list[Version] = []
    compatible = False
    for raw, files in data["releases"].items():
        try:
            version = Version(raw)
        except (InvalidVersion, TypeError):
            continue
        if version.is_prerelease or version.is_devrelease or version.local is not None:
            continue
        if not isinstance(files, list) or not any(
            _compatible(file, version, python, supported) for file in files
        ):
            continue
        compatible = True
        if version > installed:
            candidates.append(version)
    if not compatible:
        raise UpdateError("No compatible stable PyPI wheel was found.")
    return max(candidates, default=None)


def _release_metadata() -> Any:
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                RELEASES,
                timeout=(10, 30),
                verify=True,
                allow_redirects=False,
                stream=True,
            ) as response:
                if response.status_code != 200:
                    raise UpdateError(
                        f"PyPI check failed (HTTP {response.status_code})."
                    )
                data = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE:
                        raise UpdateError(
                            "PyPI response exceeds the metadata size limit."
                        )
                return json.loads(data)
    except (requests.RequestException, ValueError) as exc:
        raise UpdateError(
            "Cannot check PyPI release metadata over verified HTTPS."
        ) from exc


def _command(install: Installation, version: Version) -> list[str]:
    if install.manager == "pipx":
        return [install.executable, "upgrade", NAME]
    return [
        install.executable,
        "-I",
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--index-url",
        INDEX,
        "--only-binary=:all:",
        f"{NAME}=={version}",
    ]


def _verify_version(expected: Version, env: dict[str, str]) -> None:
    actual = _run(
        [
            sys.executable,
            "-I",
            "-c",
            "from importlib.metadata import version; print(version('forge-publish'))",
        ],
        env,
        "installed-version verification",
    )
    try:
        matches = Version(actual) == expected
    except InvalidVersion:
        matches = False
    if not matches:
        raise UpdateError("Update did not install the selected version. " + MANUAL)


def update(*, check: bool, dry_run: bool) -> None:
    env = _environment()
    install = installation(env)
    python = Version(".".join(map(str, sys.version_info[:3])))
    target = select_release(_release_metadata(), install.version, python)
    print(f"Installed : {install.version}")
    if target is None:
        print("Already up to date (no newer compatible stable release).")
        return
    print(f"Available : {target}")
    if check:
        return
    print(f"Manager   : {install.manager}")
    print(f"Target    : {NAME}=={target} from {INDEX}")
    if dry_run:
        print("DRY RUN — no package installation.")
        return
    if sys.platform == "win32" and Path(sys.argv[0]).name != "__main__.py":
        raise UpdateError(
            "Windows may lock the running launcher. Run the following in a new "
            f'terminal: "{sys.executable}" -m forge_publish update. '
            "Alternatively use your original installation manager."
        )
    try:
        with tempfile.TemporaryDirectory(prefix="forge-publish-update-") as directory:
            constraint = Path(directory) / "constraints.txt"
            constraint.write_text(f"{NAME}=={target}\n", encoding="utf-8")
            env["PIP_CONSTRAINT"] = str(constraint)
            _run(_command(install, target), env, "package upgrade")
            _verify_version(target, env)
    except OSError as exc:
        raise UpdateError("Cannot prepare the isolated update constraint.") from exc
    print(f"Updated successfully to {target}.")
