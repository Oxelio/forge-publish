from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from click.testing import CliRunner
from packaging.version import Version

from forge_publish import cli, updater


def wheel(version, *, yanked=False, python=">=3.11", tag="py3-none-any"):
    return {
        "filename": f"forge_publish-{version}-{tag}.whl",
        "packagetype": "bdist_wheel",
        "requires_python": python,
        "yanked": yanked,
    }


@pytest.mark.parametrize(
    ("installed", "python", "expected"),
    [("2.4", "3.11", "2.10"), ("2.4", "3.14", "3.0"), ("9.0", "3.14", None)],
)
def test_release_selection(installed, python, expected):
    releases = {
        "2.9": [wheel("2.9")],
        "2.10": [wheel("2.10")],
        "3.0": [wheel("3.0", python=">=3.14")],
        "4.0": [wheel("4.0", yanked=True)],
        "5.0rc1": [wheel("5.0rc1")],
        "5.0.dev1": [wheel("5.0.dev1")],
        "6.0": [wheel("6.0", tag="cp27-cp27m-win32")],
        "7.0": [{"packagetype": "sdist", "yanked": False}],
        "invalid": [wheel("2.0")],
        "8.0": [wheel("8.0", python="broken")],
    }
    result = updater.select_release(
        {"releases": releases}, Version(installed), Version(python)
    )
    assert result == (Version(expected) if expected is not None else None)


@pytest.mark.parametrize("data", [[], {}, {"releases": []}])
def test_invalid_release_response(data):
    with pytest.raises(updater.UpdateError, match="invalid release metadata"):
        updater.select_release(data, Version("2.4"), Version("3.11"))


def test_no_compatible_release():
    data = {"releases": {"2.4": [wheel("2.4", python=">=4")]}}
    with pytest.raises(updater.UpdateError, match="No compatible"):
        updater.select_release(data, Version("2.4"), Version("3.11"))


def test_environment_isolation(monkeypatch):
    keys = ("FORGE_PUBLISH_TOKEN", "PIP_EXTRA_INDEX_URL", "PYTHONPATH", "NPM_TOKEN")
    for key in keys:
        monkeypatch.setenv(key, "secret")
    env = updater._environment()
    assert "secret" not in env.values()
    assert env["PIP_INDEX_URL"] == updater.INDEX
    assert env["PIP_KEYRING_PROVIDER"] == "disabled"
    assert env["PIP_ONLY_BINARY"] == ":all:"


@pytest.fixture
def installed_environment(tmp_path, monkeypatch):
    prefix = tmp_path / "venv"
    prefix.mkdir()
    (prefix / "pyvenv.cfg").write_text(
        "include-system-site-packages = false\n", encoding="utf-8"
    )
    dist = Mock(version="2.4.0")
    dist.locate_file.return_value = prefix
    dist.read_text.side_effect = lambda name: "pip" if name == "INSTALLER" else None
    monkeypatch.setattr(updater, "distribution", lambda _: dist)
    monkeypatch.setattr(updater, "distributions", lambda **_: [dist])
    monkeypatch.setattr(updater.sys, "prefix", str(prefix))
    monkeypatch.setattr(updater.sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(updater.sys, "executable", str(prefix / "python"))
    monkeypatch.setattr(updater, "_check_source", Mock())
    run = Mock(return_value="")
    monkeypatch.setattr(updater, "_run", run)
    return prefix, dist, run


def test_detect_pip(installed_environment):
    prefix, _, _ = installed_environment
    installation = updater.installation({})
    assert installation.manager == "pip"
    assert installation.version == Version("2.4.0")
    assert installation.executable == str(prefix / "python")


@pytest.mark.parametrize("case", ["system", "direct", "outside", "unknown", "shared"])
def test_unsupported_installation(installed_environment, monkeypatch, case):
    prefix, dist, _ = installed_environment
    if case == "system":
        monkeypatch.setattr(updater.sys, "base_prefix", str(prefix))
        monkeypatch.setattr(updater, "_personal_directory", lambda _: False)
        monkeypatch.setattr(updater.sysconfig, "get_path", lambda _: str(prefix))
    elif case == "direct":
        dist.read_text.side_effect = lambda name: (
            '{"url": "file:///local"}' if name == "direct_url.json" else "pip"
        )
    elif case == "outside":
        dist.locate_file.return_value = prefix.parent
    elif case == "unknown":
        dist.read_text.side_effect = lambda _: None
    else:
        (prefix / "pyvenv.cfg").write_text(
            "include-system-site-packages = true", encoding="utf-8"
        )
    with pytest.raises(updater.UpdateError, match="manually"):
        updater.installation({})


def pipx_metadata(prefix, **overrides):
    metadata = {
        "main_package": {
            "package": "forge-publish",
            "package_or_url": "forge-publish",
            "pip_args": [],
            **overrides,
        },
        "injected_packages": {},
        "backend": "pip",
    }
    path = prefix / "pipx_metadata.json"
    path.write_text(json.dumps(metadata), encoding="utf-8")
    return path


def test_detect_pipx(tmp_path, monkeypatch):
    prefix = tmp_path / "forge-publish"
    prefix.mkdir()
    metadata = pipx_metadata(prefix)
    monkeypatch.setattr(updater.shutil, "which", lambda _: "pipx.exe")
    monkeypatch.setattr(updater, "_run", lambda *_: str(tmp_path))
    assert updater._pipx(prefix, metadata, {}) == "pipx.exe"


@pytest.mark.parametrize(
    "overrides",
    [
        {"package_or_url": "file:///local"},
        {"pinned": True},
        {"pip_args": ["--extra-index-url", "https://private.invalid"]},
        {"suffix": "-test"},
        {"lock_file": "locked.toml"},
    ],
)
def test_reject_custom_pipx(tmp_path, overrides):
    path = pipx_metadata(tmp_path, **overrides)
    with pytest.raises(updater.UpdateError, match="Custom"):
        updater._pipx(tmp_path, path, {})


def test_pipx_missing_manager(tmp_path, monkeypatch):
    path = pipx_metadata(tmp_path)
    monkeypatch.setattr(updater.shutil, "which", lambda _: None)
    with pytest.raises(updater.UpdateError, match="not found"):
        updater._pipx(tmp_path, path, {})


def test_pipx_mismatched_environment(tmp_path, monkeypatch):
    path = pipx_metadata(tmp_path)
    monkeypatch.setattr(updater.shutil, "which", lambda _: "pipx.exe")
    monkeypatch.setattr(updater, "_run", lambda *_: str(tmp_path / "wrong"))
    with pytest.raises(updater.UpdateError, match="does not manage"):
        updater._pipx(tmp_path, path, {})


@pytest.fixture
def update_environment(monkeypatch):
    install = updater.Installation(Version("2.4"), "pip", "python")
    monkeypatch.setattr(updater, "installation", lambda _: install)
    monkeypatch.setattr(updater, "_installed_version", lambda: install.version)
    monkeypatch.setattr(
        updater, "_release_metadata", lambda: {"releases": {"2.5": [wheel("2.5")]}}
    )
    run = Mock()
    monkeypatch.setattr(updater, "_run", run)
    verify = Mock()
    monkeypatch.setattr(updater, "_verify_version", verify)
    return run, verify


@pytest.mark.parametrize("option", ["--check", "--dry-run"])
def test_cli_read_only(update_environment, option):
    run, verify = update_environment
    result = CliRunner().invoke(cli.main, ["update", option])
    assert result.exit_code == 0, result.output
    assert "2.5" in result.output
    run.assert_not_called()
    verify.assert_not_called()


def test_up_to_date(update_environment, monkeypatch, capsys):
    run, verify = update_environment
    monkeypatch.setattr(
        updater, "_release_metadata", lambda: {"releases": {"2.4": [wheel("2.4")]}}
    )
    updater.update(check=False, dry_run=False)
    assert "Already up to date" in capsys.readouterr().out
    run.assert_not_called()
    verify.assert_not_called()


@pytest.mark.parametrize("manager", ["pip", "pipx"])
def test_upgrade_exact_version(update_environment, monkeypatch, manager, capsys):
    run, verify = update_environment
    install = updater.Installation(Version("2.4"), manager, "manager")
    monkeypatch.setattr(updater, "installation", lambda _: install)
    monkeypatch.setattr(updater.sys, "argv", ["__main__.py"])

    def execute(command, env, operation):
        constraint = Path(env["PIP_CONSTRAINT"])
        assert constraint.read_text(encoding="utf-8") == "forge-publish==2.5\n"
        assert operation == "package upgrade"
        assert env["PIP_INDEX_URL"] == updater.INDEX
        if manager == "pipx":
            assert command == ["manager", "upgrade", "forge-publish"]
        else:
            assert command[-1] == "forge-publish==2.5"

    run.side_effect = execute
    updater.update(check=False, dry_run=False)
    run.assert_called_once()
    verify.assert_called_once()
    assert "Updated successfully to 2.5" in capsys.readouterr().out
    assert not Path(run.call_args.args[1]["PIP_CONSTRAINT"]).exists()


def test_windows_launcher_handoff(update_environment, monkeypatch):
    from forge_publish import _update_handoff

    run, verify = update_environment
    start = Mock()
    monkeypatch.setattr(_update_handoff, "start", start)
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater.sys, "argv", ["forge-publish.exe"])
    updater.update(check=False, dry_run=False)
    start.assert_called_once()
    run.assert_not_called()
    verify.assert_not_called()


def test_failed_upgrade_not_reported_success(update_environment, monkeypatch, capsys):
    run, verify = update_environment
    monkeypatch.setattr(updater.sys, "argv", ["__main__.py"])
    run.side_effect = updater.UpdateError("failed")
    with pytest.raises(updater.UpdateError, match="failed"):
        updater.update(check=False, dry_run=False)
    verify.assert_not_called()
    assert "Updated successfully" not in capsys.readouterr().out


@pytest.mark.parametrize("version", ["2.4", "invalid"])
def test_verify_wrong_version(monkeypatch, version):
    monkeypatch.setattr(updater, "_run", lambda *_: version)
    with pytest.raises(updater.UpdateError, match="did not install"):
        updater._verify_version(Version("2.5"), {})


def test_verify_success(monkeypatch):
    monkeypatch.setattr(updater, "_run", lambda *_: "2.5.0")
    updater._verify_version(Version("2.5"), {})


@pytest.mark.parametrize(
    "error", [OSError("secret"), subprocess.TimeoutExpired("pip", 1)]
)
def test_run_errors_are_redacted(monkeypatch, error):
    monkeypatch.setattr(updater.subprocess, "run", Mock(side_effect=error))
    with pytest.raises(updater.UpdateError, match="Unable to complete") as exc:
        updater._run(["pip"], {}, "upgrade")
    assert "secret" not in str(exc.value)


def test_run_failure_redacted(monkeypatch):
    result = subprocess.CompletedProcess(["pip"], 1, "secret", "secret")
    monkeypatch.setattr(updater.subprocess, "run", Mock(return_value=result))
    with pytest.raises(updater.UpdateError, match="exit 1") as exc:
        updater._run(["pip"], {}, "upgrade")
    assert "secret" not in str(exc.value)


def test_run_success(monkeypatch):
    result = subprocess.CompletedProcess(["pip"], 0, "2.5\n", "")
    monkeypatch.setattr(updater.subprocess, "run", Mock(return_value=result))
    assert updater._run(["pip"], {}, "upgrade") == "2.5"


def test_reject_custom_pip_index(monkeypatch):
    monkeypatch.setenv("PIP_INDEX_URL", "https://private.invalid/simple/")
    with pytest.raises(updater.UpdateError, match="custom pip index"):
        updater._check_source({})


def test_reject_pip_config_override(monkeypatch):
    monkeypatch.setenv("PIP_INDEX_URL", updater.INDEX)
    monkeypatch.setattr(updater, "_run", lambda *_: "global.find-links='/tmp/private'")
    with pytest.raises(updater.UpdateError, match="Custom pip source"):
        updater._check_source({})


def test_pypi_metadata(monkeypatch):
    response = Mock(status_code=200)
    response.iter_content.return_value = [b'{"releases":{}}']
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    session = Mock()
    session.get.return_value = response
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(updater.requests, "Session", lambda: session)
    assert updater._release_metadata() == {"releases": {}}
    assert session.trust_env is False
    assert session.get.call_args.kwargs["verify"] is True
    assert session.get.call_args.kwargs["allow_redirects"] is False
    response.status_code = 301
    with pytest.raises(updater.UpdateError, match="HTTP 301"):
        updater._release_metadata()
    response.status_code = 200
    monkeypatch.setattr(updater, "MAX_RESPONSE", 1)
    with pytest.raises(updater.UpdateError, match="size limit"):
        updater._release_metadata()


def test_pypi_network_failure(monkeypatch):
    monkeypatch.setattr(
        updater.requests,
        "Session",
        Mock(side_effect=requests.ConnectionError("secret")),
    )
    with pytest.raises(updater.UpdateError, match="verified HTTPS") as exc:
        updater._release_metadata()
    assert "secret" not in str(exc.value)


def test_check_independent_of_installation_manager(update_environment, monkeypatch):
    unsupported = Mock(side_effect=updater.UpdateError("unsupported installation"))
    monkeypatch.setattr(updater, "installation", unsupported)
    result = CliRunner().invoke(cli.main, ["update", "--check"])
    assert result.exit_code == 0, result.output
    assert "Available : 2.5" in result.output
    unsupported.assert_not_called()


def test_detect_personal_installation(installed_environment, monkeypatch):
    prefix, dist, _ = installed_environment
    location = prefix / "site-packages"
    dist.locate_file.return_value = location
    monkeypatch.setattr(updater.sys, "base_prefix", str(prefix))
    monkeypatch.setattr(updater.sysconfig, "get_path", lambda _: str(prefix))
    monkeypatch.setattr(
        updater.sysconfig,
        "get_paths",
        lambda: {"purelib": str(location), "platlib": str(location)},
    )
    monkeypatch.setattr(updater, "_personal_directory", lambda _: True)
    monkeypatch.delenv("PYTHONUSERBASE", raising=False)
    install = updater.installation({})
    assert install.scope == "personal"
    assert install.location == location.resolve()
    command = updater._command(install, Version("2.5"))
    assert "--no-user" in command
    assert "-I" in command


def test_detect_user_installation(installed_environment, monkeypatch):
    prefix, dist, _ = installed_environment
    location = prefix.parent / "user-site"
    dist.locate_file.return_value = location
    monkeypatch.setattr(updater.sys, "base_prefix", str(prefix))
    monkeypatch.setattr(updater.sysconfig, "get_path", lambda _: str(prefix))
    monkeypatch.setattr(updater.site, "getusersitepackages", lambda: str(location))
    monkeypatch.setattr(updater.site, "ENABLE_USER_SITE", True)
    monkeypatch.setattr(updater, "_personal_directory", lambda _: True)
    monkeypatch.delenv("PYTHONUSERBASE", raising=False)
    install = updater.installation({})
    assert install.scope == "user"
    assert install.location == location.resolve()
    command = updater._command(install, Version("2.5"))
    assert "--user" in command
    assert "-E" in command
    assert "-P" in command
    assert "-I" not in command


def test_refuse_externally_managed_python(installed_environment, monkeypatch):
    prefix, _, run = installed_environment
    monkeypatch.setattr(updater.sys, "base_prefix", str(prefix))
    monkeypatch.setattr(updater.sysconfig, "get_path", lambda _: str(prefix))
    (prefix / "EXTERNALLY-MANAGED").touch()
    with pytest.raises(updater.UpdateError, match="externally managed"):
        updater.installation({})
    run.assert_not_called()


def test_refuse_duplicate_installations(installed_environment, monkeypatch):
    prefix, dist, run = installed_environment
    other = Mock()
    other.locate_file.return_value = prefix.parent
    monkeypatch.setattr(updater, "distributions", lambda **_: [dist, other])
    with pytest.raises(updater.UpdateError, match="ambiguous"):
        updater.installation({})
    run.assert_not_called()


def test_refuse_custom_user_site(installed_environment, monkeypatch):
    prefix, _, run = installed_environment
    monkeypatch.setattr(updater.sys, "base_prefix", str(prefix))
    monkeypatch.setattr(updater.sysconfig, "get_path", lambda _: str(prefix))
    monkeypatch.setenv("PYTHONUSERBASE", str(prefix))
    with pytest.raises(updater.UpdateError, match="Custom Python user-site"):
        updater.installation({})
    run.assert_not_called()


def test_verify_installation_scope(tmp_path, monkeypatch):
    location = tmp_path / "site-packages"
    install = updater.Installation(Version("2.4"), "pip", "python", "user", location)
    run = Mock(return_value=f"2.5.0\n{location}")
    monkeypatch.setattr(updater, "_run", run)
    updater._verify_version(Version("2.5"), {}, install)
    assert "-P" in run.call_args.args[0]
    run.return_value = f"2.5.0\n{tmp_path}"
    with pytest.raises(updater.UpdateError, match="did not install"):
        updater._verify_version(Version("2.5"), {}, install)


def test_refuse_non_newer_update(update_environment):
    run, verify = update_environment
    install = updater.Installation(Version("2.5"), "pip", "python")
    target = Version("2.4")
    with pytest.raises(updater.UpdateError, match="not newer"):
        updater.perform_update(install, target, {})
    run.assert_not_called()
    verify.assert_not_called()


def test_personal_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.Path, "home", lambda: tmp_path)
    assert not updater._personal_directory(tmp_path.parent)
    missing = tmp_path / "missing"
    assert not updater._personal_directory(missing)
    monkeypatch.setattr(updater.os, "access", lambda *_: False)
    assert not updater._personal_directory(tmp_path)
