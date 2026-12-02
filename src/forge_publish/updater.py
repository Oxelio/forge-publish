from __future__ import annotations

import json
import os
import shutil
import site
import subprocess
import sys
import sysconfig
import tempfile
from dataclasses import dataclass
from importlib.metadata import (
    Distribution,
    PackageNotFoundError,
    distribution,
    distributions,
)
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
    "with the original installation scope)."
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
    scope: str = "venv"
    location: Path | None = None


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


def _check_source(env: dict[str, str], flags: list[str] | None = None) -> None:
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
        [sys.executable, *(flags or ["-I"]), "-m", "pip", "config", "list"],
        config_env,
        "pip configuration inspection",
    )
    for line in output.splitlines():
        key, _, value = line.partition("=")
        setting = key.rsplit(".", 1)[-1]
        index_url = value.strip("'\"").rstrip("/")
        if setting == "index-url" and index_url != INDEX.rstrip("/"):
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


def _installed_version() -> Version:
    try:
        return Version(distribution(NAME).version)
    except (PackageNotFoundError, InvalidVersion) as exc:
        raise _unsupported(
            "Cannot determine the installed distribution version."
        ) from exc


def _interpreter_flags(scope: str) -> list[str]:
    # -I also disables the user site, so use safe-path and ignore environment
    # flags for an existing user-site installation.
    return ["-E", "-P"] if scope == "user" else ["-I"]


def _distribution_location(dist: Distribution) -> Path:
    return Path(str(dist.locate_file(""))).resolve()


def _verify_venv(prefix: Path, location: Path) -> None:
    if not location.is_relative_to(prefix):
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
        raise _unsupported("Environments sharing system site packages are unsupported.")


def _personal_directory(path: Path) -> bool:
    # Do not infer safety solely from writability (e.g. elevated privileges).
    if not path.is_relative_to(Path.home().resolve()):
        return False
    if not path.is_dir() or not os.access(path, os.W_OK):
        return False
    if os.name == "posix":
        return path.stat().st_uid == os.getuid() and os.getuid() != 0
    return True


def _base_scope(prefix: Path, location: Path) -> str:
    marker = Path(sysconfig.get_path("stdlib")) / "EXTERNALLY-MANAGED"
    if marker.exists():
        raise _unsupported("This Python installation is externally managed.")
    if any(key.casefold() == "pythonuserbase" for key in os.environ):
        raise _unsupported("Custom Python user-site paths are unsupported.")
    user_site = Path(site.getusersitepackages()).resolve()
    if location == user_site and site.ENABLE_USER_SITE is True:
        if _personal_directory(location):
            return "user"
        raise _unsupported("The user site is not a verified personal directory.")
    paths = sysconfig.get_paths()
    package_paths = {Path(paths[key]).resolve() for key in ("purelib", "platlib")}
    if (
        location in package_paths
        and location.is_relative_to(prefix)
        and _personal_directory(prefix)
        and _personal_directory(location)
    ):
        return "personal"
    raise _unsupported(
        "The installation is not in a verified personal Python directory."
    )


def _pip_installation(
    dist: Distribution, prefix: Path, location: Path, env: dict[str, str]
) -> Installation:
    if prefix == Path(sys.base_prefix).resolve():
        scope = _base_scope(prefix, location)
    else:
        _verify_venv(prefix, location)
        scope = "venv"
    if (dist.read_text("INSTALLER") or "").strip() != "pip":
        raise _unsupported("Unknown installation manager.")
    if not sys.executable:
        raise _unsupported("Cannot locate the active Python interpreter.")
    flags = _interpreter_flags(scope)
    _check_source(env, flags)
    _run([sys.executable, *flags, "-m", "pip", "--version"], env, "pip discovery")
    return Installation(Version(dist.version), "pip", sys.executable, scope, location)


def installation(env: dict[str, str]) -> Installation:
    try:
        dist = distribution(NAME)
        version = Version(dist.version)
    except (PackageNotFoundError, InvalidVersion) as exc:
        raise _unsupported(
            "Cannot determine the installed distribution version."
        ) from exc
    if dist.read_text("direct_url.json") is not None:
        raise _unsupported(
            "Editable, local and direct-URL installations are unsupported."
        )
    location = _distribution_location(dist)
    installed = {
        (_distribution_location(item), item.version)
        for item in distributions(name=NAME)
    }
    if installed != {(location, dist.version)}:
        raise _unsupported("Multiple or ambiguous Forge Publish installations.")
    prefix = Path(sys.prefix).resolve()
    metadata = prefix / "pipx_metadata.json"
    if metadata.exists():
        if prefix == Path(sys.base_prefix).resolve():
            raise _unsupported("Invalid pipx environment.")
        _verify_venv(prefix, location)
        _check_source(env, ["-I"])
        return Installation(
            version, "pipx", _pipx(prefix, metadata, env), "venv", location
        )
    if prefix.name == NAME and prefix.parent.name == "venvs":
        raise _unsupported("Possible pipx environment without valid metadata.")
    return _pip_installation(dist, prefix, location, env)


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
        *_interpreter_flags(install.scope),
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--user" if install.scope == "user" else "--no-user",
        "--index-url",
        INDEX,
        "--only-binary=:all:",
        f"{NAME}=={version}",
    ]


def _verify_version(
    expected: Version, env: dict[str, str], install: Installation | None = None
) -> None:
    scope = install.scope if install else "venv"
    script = "from importlib.metadata import version; print(version('forge-publish'))"
    if install and install.location is not None:
        script = (
            "from importlib.metadata import distribution; "
            "d = distribution('forge-publish'); "
            "print(d.version); print(d.locate_file(''))"
        )
    actual = _run(
        [sys.executable, *_interpreter_flags(scope), "-c", script],
        env,
        "installed-version verification",
    )
    version, _, location = actual.partition("\n")
    try:
        matches = Version(version) == expected
        if install and install.location is not None:
            matches = matches and Path(location).resolve() == install.location
    except InvalidVersion:
        matches = False
    if not matches:
        raise UpdateError("Update did not install the selected version. " + MANUAL)


def update(*, check: bool, dry_run: bool) -> None:
    installed = _installed_version()
    python = Version(".".join(map(str, sys.version_info[:3])))
    target = select_release(_release_metadata(), installed, python)
    print(f"Installed : {installed}")
    if target is None:
        print("Already up to date (no newer compatible stable release).")
        return
    print(f"Available : {target}")
    if check:
        return
    env = _environment()
    install = installation(env)
    if install.version != installed:
        raise UpdateError("The installed version changed during update planning.")
    print(f"Manager   : {install.manager} ({install.scope})")
    print(f"Target    : {NAME}=={target} from {INDEX}")
    if dry_run:
        print("DRY RUN — no package installation.")
        return
    if sys.platform == "win32" and Path(sys.argv[0]).name != "__main__.py":
        from . import _update_handoff

        _update_handoff.start(install, target, env)
        return
    perform_update(install, target, env)


def perform_update(
    install: Installation, target: Version, env: dict[str, str]
) -> None:
    if target <= install.version:
        raise UpdateError(
            "The selected version is not newer than the installed version."
        )
    try:
        with tempfile.TemporaryDirectory(prefix="forge-publish-update-") as directory:
            constraint = Path(directory) / "constraints.txt"
            constraint.write_text(f"{NAME}=={target}\n", encoding="utf-8")
            env["PIP_CONSTRAINT"] = str(constraint)
            _run(_command(install, target), env, "package upgrade")
            _verify_version(target, env, install)
    except OSError as exc:
        raise UpdateError("Cannot prepare the isolated update constraint.") from exc
    print(f"Updated successfully to {target}.")
