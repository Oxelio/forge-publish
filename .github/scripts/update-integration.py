"""Exercise real upgrades in disposable environments using public PyPI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NAME = "forge-publish"
FIXTURE = "0.0.0"


def run(arguments, *, env, cwd, expect_failure=False):
    result = subprocess.run(
        [str(arg) for arg in arguments],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=360,
        check=False,
    )
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    if (result.returncode != 0) != expect_failure:
        raise RuntimeError(f"Unexpected exit status: {result.returncode}")
    return result.stdout + result.stderr if expect_failure else result.stdout


def executable(root, name):
    if os.name == "nt":
        return root / "Scripts" / f"{name}.exe"
    return root / "bin" / name


def version(python, env, cwd, *, user=False):
    return run(
        [
            python,
            *(["-E", "-P"] if user else ["-I"]),
            "-c",
            "from importlib.metadata import version; print(version('forge-publish'))",
        ],
        env=env,
        cwd=cwd,
    ).strip()


def build_fixture(root, env, repository):
    project = root / "fixture"
    shutil.copytree(
        repository,
        project,
        ignore=shutil.ignore_patterns(
            ".git",
            ".venv",
            "dist",
            "build",
            "*.egg-info",
            "__pycache__",
            "node_modules",
        ),
    )
    pyproject = project / "pyproject.toml"
    content = pyproject.read_text(encoding="utf-8")
    lines = content.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("version = "):
            lines[index] = f'version = "{FIXTURE}"'
            break
    else:
        raise RuntimeError("Cannot locate fixture package version.")
    pyproject.write_text("\n".join(lines) + "\n", encoding="utf-8")
    wheels = root / "wheels"
    wheels.mkdir()
    run(
        [sys.executable, "-m", "pip", "wheel", "--wheel-dir", wheels, project],
        env=env,
        cwd=root,
    )
    run(
        [sys.executable, "-m", "pip", "download", "--dest", wheels, "pip==26.2.1"],
        env=env,
        cwd=root,
    )
    return wheels


def wait_for_worker(output):
    if "upgrade has not completed yet" not in output:
        raise RuntimeError("The Windows launcher did not hand off the update.")
    status = Path(
        next(
            line.split("Status file : ", 1)[1]
            for line in output.splitlines()
            if line.startswith("Status file : ")
        )
    )
    deadline = time.monotonic() + 300
    try:
        while time.monotonic() < deadline:
            try:
                result = status.read_text(encoding="utf-8", errors="replace")
            except PermissionError:
                time.sleep(0.5)
                continue
            if "Update failed:" in result:
                raise RuntimeError(result)
            if "Updated successfully to " in result:
                return result
            time.sleep(0.5)
        raise RuntimeError("Windows update worker timed out.")
    finally:
        # The worker may still hold the status file during error handling.
        try:
            status.unlink(missing_ok=True)
        except PermissionError:
            pass


def verify_upgrade(python, launcher, env, root, *, user=False):
    if version(python, env, root, user=user) != FIXTURE:
        raise RuntimeError("Fixture version was not installed.")
    check = run([launcher, "update", "--check"], env=env, cwd=root)
    target = next(
        line.split(":", 1)[1].strip()
        for line in check.splitlines()
        if line.startswith("Available")
    )
    dry_run = run([launcher, "update", "--dry-run"], env=env, cwd=root)
    if f"{NAME}=={target}" not in dry_run:
        raise RuntimeError("Check and dry-run selected different versions.")
    if version(python, env, root, user=user) != FIXTURE:
        raise RuntimeError("Read-only update modified packages.")
    output = run([launcher, "update"], env=env, cwd=root)
    if os.name == "nt":
        output = wait_for_worker(output)
    if f"Updated successfully to {target}" not in output:
        raise RuntimeError("Upgrade did not report the expected version.")
    if version(python, env, root, user=user) != target:
        raise RuntimeError("Installed distribution metadata did not match target.")
    run([launcher, "--version"], env=env, cwd=root)


def verify_personal_and_user(root, env, install_env):
    # Relocate the runner's trusted standalone Python into a disposable
    # personal directory; never install fixtures into the runner's base.
    personal = root / "personal-python"
    shutil.copytree(
        Path(sys.base_prefix),
        personal,
        symlinks=False,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    python = personal / "python.exe" if os.name == "nt" else personal / "bin/python"
    actual = run(
        [python, "-I", "-c", "import sys; print(sys.prefix); print(sys.base_prefix)"],
        env=env,
        cwd=root,
    ).splitlines()
    if [Path(value).resolve() for value in actual] != [personal.resolve()] * 2:
        raise RuntimeError("Relocated interpreter is not an independent base Python.")
    launcher = personal / (
        "Scripts/forge-publish.exe" if os.name == "nt" else "bin/forge-publish"
    )
    run(
        [python, "-I", "-m", "pip", "install", "--no-user", NAME],
        env=install_env,
        cwd=root,
    )
    verify_upgrade(python, launcher, env, root)
    run([python, "-I", "-m", "pip", "uninstall", "-y", NAME], env=env, cwd=root)

    user_home = root / "user-home"
    user_home.mkdir()
    appdata = user_home / "AppData" / "Roaming"
    appdata.mkdir(parents=True)
    user_env = {**env, "HOME": str(user_home), "APPDATA": str(appdata)}
    if os.name == "nt":
        user_env["USERPROFILE"] = str(user_home)
    user_install = {**install_env, **user_env}
    run(
        [python, "-E", "-P", "-m", "pip", "install", "--user", NAME],
        env=user_install,
        cwd=root,
    )
    scripts = run(
        [
            python,
            "-E",
            "-P",
            "-c",
            (
                "import sysconfig; print(sysconfig.get_path('scripts', "
                "scheme=sysconfig.get_preferred_scheme('user')))"
            ),
        ],
        env=user_env,
        cwd=root,
    ).strip()
    user_launcher = Path(scripts) / (f"{NAME}.exe" if os.name == "nt" else NAME)
    verify_upgrade(python, user_launcher, user_env, root, user=True)


def main():
    repository = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(
        prefix="forge-publish-update-ci-", dir=Path.home()
    ) as directory:
        root = Path(directory)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith(("PIP_", "PIPX_", "PYTHON"))
        }
        env["PIP_CONFIG_FILE"] = os.devnull
        env["PIP_INDEX_URL"] = "https://pypi.org/simple/"
        env["FORGE_PUBLISH_TOKEN"] = "integration-token-must-not-be-inherited"
        env["PIPX_HOME"] = str(root / "pipx-home")
        env["PIPX_BIN_DIR"] = str(root / "pipx-bin")
        env["PIPX_MAN_DIR"] = str(root / "pipx-man")
        env["PIPX_DEFAULT_BACKEND"] = "pip"
        env["PIPX_DISABLE_SHARED_LIBS_AUTO_UPGRADE"] = "1"
        wheels = build_fixture(root, env, repository)
        install_env = {
            **env,
            "PIP_NO_INDEX": "1",
            "PIP_FIND_LINKS": str(wheels),
        }
        venv = root / "pip-venv"
        run([sys.executable, "-m", "venv", venv], env=env, cwd=root)
        python = executable(venv, "python")
        run([python, "-m", "pip", "install", NAME], env=install_env, cwd=root)
        verify_upgrade(python, executable(venv, NAME), env, root)

        pipx = shutil.which("pipx")
        if pipx is None:
            raise RuntimeError("pipx is unavailable.")
        run(
            [pipx, "install", "--python", sys.executable, NAME],
            env=install_env,
            cwd=root,
        )
        location = run(
            [pipx, "environment", "--value", "PIPX_LOCAL_VENVS"], env=env, cwd=root
        ).strip()
        pipx_venv = Path(location) / NAME
        verify_upgrade(
            executable(pipx_venv, "python"),
            executable(pipx_venv, NAME),
            env,
            root,
        )
        verify_personal_and_user(root, env, install_env)


if __name__ == "__main__":
    main()
