"""Exercise real upgrades in disposable environments using public PyPI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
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


def version(python, env, cwd):
    return run(
        [
            python,
            "-I",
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


def verify_upgrade(python, launcher, env, root):
    if version(python, env, root) != FIXTURE:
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
    if version(python, env, root) != FIXTURE:
        raise RuntimeError("Read-only update modified packages.")
    if os.name == "nt":
        failure = run([launcher, "update"], env=env, cwd=root, expect_failure=True)
        if "Windows may lock" not in failure:
            raise RuntimeError("Windows launcher failure was not handled safely.")
        if version(python, env, root) != FIXTURE:
            raise RuntimeError("Windows launcher refusal changed the installation.")
        command = [python, "-I", "-m", "forge_publish", "update"]
    else:
        command = [launcher, "update"]
    output = run(command, env=env, cwd=root)
    if f"Updated successfully to {target}" not in output:
        raise RuntimeError("Upgrade did not report the expected version.")
    if version(python, env, root) != target:
        raise RuntimeError("Installed distribution metadata did not match target.")
    run([launcher, "--version"], env=env, cwd=root)


def main():
    repository = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix="forge-publish-update-ci-") as directory:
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


if __name__ == "__main__":
    main()
