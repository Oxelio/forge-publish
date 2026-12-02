from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from packaging.version import Version

from forge_publish import _update_handoff as handoff
from forge_publish import updater


@pytest.fixture
def kernel(monkeypatch, tmp_path):
    api = Mock()
    api.OpenProcess.return_value = 123
    api.WaitForSingleObject.return_value = 0
    launcher = tmp_path / "forge-publish.exe"
    launcher.touch()

    def identify(handle, flags, buffer, size):
        buffer.value = str(launcher)
        return True

    api.QueryFullProcessImageNameW.side_effect = identify
    monkeypatch.setattr(handoff, "_kernel32", lambda: api)
    monkeypatch.setattr(handoff.sys, "argv", [str(launcher)])
    return api, launcher


def test_open_verified_launcher(kernel):
    api, _ = kernel
    assert handoff._launcher_handle(api) == 123
    api.CloseHandle.assert_not_called()


def test_open_launcher_failure(kernel):
    api, _ = kernel
    api.OpenProcess.return_value = None
    with pytest.raises(updater.UpdateError, match="Cannot open"):
        handoff._launcher_handle(api)
    api.CloseHandle.assert_not_called()


def test_query_launcher_failure(kernel):
    api, _ = kernel
    api.QueryFullProcessImageNameW.side_effect = None
    api.QueryFullProcessImageNameW.return_value = False
    with pytest.raises(updater.UpdateError, match="Cannot identify"):
        handoff._launcher_handle(api)
    api.CloseHandle.assert_called_once_with(123)


def test_refuse_different_launcher(kernel, monkeypatch, tmp_path):
    api, _ = kernel
    other = tmp_path / "other" / "forge-publish.exe"
    other.parent.mkdir()
    other.touch()
    monkeypatch.setattr(handoff.sys, "argv", [str(other)])
    with pytest.raises(updater.UpdateError, match="identity differs"):
        handoff._launcher_handle(api)
    api.CloseHandle.assert_called_once_with(123)


def test_refuse_unrecognized_parent(kernel):
    api, _ = kernel

    def identify(handle, flags, buffer, size):
        buffer.value = "powershell.exe"
        return True

    api.QueryFullProcessImageNameW.side_effect = identify
    with pytest.raises(updater.UpdateError, match="Unrecognized"):
        handoff._launcher_handle(api)
    api.CloseHandle.assert_called_once_with(123)


def test_wait_uses_handle_and_closes_it(kernel):
    api, _ = kernel
    handoff._wait_for_launcher(123)
    api.WaitForSingleObject.assert_called_once_with(123, 60_000)
    api.CloseHandle.assert_called_once_with(123)


def test_wait_timeout_prevents_upgrade(kernel):
    api, _ = kernel
    api.WaitForSingleObject.return_value = 258
    with pytest.raises(updater.UpdateError, match="did not exit"):
        handoff._wait_for_launcher(123)
    api.CloseHandle.assert_called_once_with(123)


@pytest.fixture
def worker(monkeypatch, tmp_path, kernel):
    api, _ = kernel
    launch = Mock()
    startup = Mock()
    monkeypatch.setattr(handoff.sys, "platform", "win32")
    monkeypatch.setattr(
        handoff.subprocess, "STARTUPINFO", lambda: startup, raising=False
    )
    monkeypatch.setattr(
        handoff.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False
    )
    monkeypatch.setattr(handoff.subprocess, "Popen", launch)
    monkeypatch.setattr(handoff.tempfile, "tempdir", str(tmp_path))
    install = updater.Installation(
        Version("2.4"), "pip", "python", "personal", tmp_path
    )
    return api, launch, startup, install


def test_start_worker_inherits_wait_handle_only(worker, capsys):
    api, launch, startup, install = worker
    handoff.start(install, Version("2.5"), {"PIP_INDEX_URL": updater.INDEX})
    launch.assert_called_once()
    assert startup.lpAttributeList == {"handle_list": [123]}
    assert launch.call_args.kwargs["close_fds"] is True
    assert launch.call_args.kwargs["env"] == {"PIP_INDEX_URL": updater.INDEX}
    assert "forge_publish._update_handoff" in launch.call_args.args[0]
    assert launch.call_args.args[0][-5:] == [
        "123",
        "2.4",
        "2.5",
        "personal",
        str(install.location),
    ]
    api.CloseHandle.assert_called_once_with(123)
    output = capsys.readouterr().out
    assert "upgrade has not completed yet" in output
    assert "Updated successfully" not in output
    path = Path(output.split("Status file : ", 1)[1].strip())
    assert path.is_file()


def test_start_worker_failure_cleans_log(worker):
    api, launch, _, install = worker
    launch.side_effect = OSError("failure")
    target = Version("2.5")
    with pytest.raises(updater.UpdateError, match="Cannot start"):
        handoff.start(install, target, {})
    api.CloseHandle.assert_called_once_with(123)
    assert not list(install.location.glob("forge-publish-update-*.log"))


@pytest.fixture
def completion(monkeypatch, tmp_path):
    wait = Mock()
    perform = Mock()
    install = updater.Installation(
        Version("2.4"), "pip", "python", "personal", tmp_path
    )
    monkeypatch.setattr(handoff, "_wait_for_launcher", wait)
    monkeypatch.setattr(updater, "installation", lambda _: install)
    monkeypatch.setattr(updater, "select_release", lambda *_: Version("2.5"))
    monkeypatch.setattr(updater, "_release_metadata", dict)
    monkeypatch.setattr(updater, "perform_update", perform)
    return wait, perform, install


def test_complete_waits_and_revalidates(completion):
    wait, perform, install = completion
    handoff.complete(123, install.version, Version("2.5"), "personal", install.location)
    wait.assert_called_once_with(123)
    perform.assert_called_once()


def test_complete_rejects_changed_installation(completion):
    _, perform, install = completion
    original = Version("2.3")
    target = Version("2.5")
    with pytest.raises(updater.UpdateError, match="Installation changed"):
        handoff.complete(123, original, target, "personal", install.location)
    perform.assert_not_called()


def test_complete_rejects_changed_release(completion):
    _, perform, install = completion
    target = Version("2.6")
    with pytest.raises(updater.UpdateError, match="available release changed"):
        handoff.complete(123, install.version, target, "personal", install.location)
    perform.assert_not_called()


def test_main_invalid_platform(monkeypatch, capsys):
    monkeypatch.setattr(handoff.sys, "platform", "linux")
    assert handoff.main() == 1
    assert "Invalid Windows" in capsys.readouterr().out


@pytest.mark.parametrize("fail", [False, True])
def test_main_reports_failure_without_claiming_success(monkeypatch, capsys, fail):
    complete = Mock()
    if fail:
        complete.side_effect = updater.UpdateError("test failure")
    monkeypatch.setattr(handoff, "complete", complete)
    monkeypatch.setattr(handoff.sys, "platform", "win32")
    monkeypatch.setattr(
        handoff.sys, "argv", ["worker", "123", "2.4", "2.5", "personal", "."]
    )
    assert handoff.main() == int(fail)
    complete.assert_called_once()
    output = capsys.readouterr().out
    assert ("Update failed:" in output) == fail
    assert "Updated successfully" not in output


def test_venv_redirector_ancestry(kernel, monkeypatch, tmp_path):
    api, launcher = kernel
    python = tmp_path / "python.exe"
    python.touch()
    monkeypatch.setattr(handoff.sys, "executable", str(python))
    monkeypatch.setattr(handoff.os, "getppid", lambda: 10)
    monkeypatch.setattr(handoff, "_parent_pid", lambda *_: 20)
    api.OpenProcess.side_effect = [123, 456]

    def identify(handle, flags, buffer, size):
        buffer.value = str(python if handle == 123 else launcher)
        return True

    api.QueryFullProcessImageNameW.side_effect = identify
    assert handoff._launcher_handle(api) == 456
    api.CloseHandle.assert_called_once_with(123)


def test_parent_pid_reads_snapshot_and_closes_it():
    api = Mock()
    api.CreateToolhelp32Snapshot.return_value = 99
    api.Process32FirstW.return_value = True

    def next_process(snapshot, pointer):
        pointer._obj.th32ProcessID = 10
        pointer._obj.th32ParentProcessID = 20
        return True

    api.Process32NextW.side_effect = next_process
    assert handoff._parent_pid(api, 10) == 20
    api.CloseHandle.assert_called_once_with(99)


def test_parent_pid_missing_process():
    api = Mock()
    api.CreateToolhelp32Snapshot.return_value = 99
    api.Process32FirstW.return_value = False
    with pytest.raises(updater.UpdateError, match="Cannot locate"):
        handoff._parent_pid(api, 10)
    api.CloseHandle.assert_called_once_with(99)


def test_parent_pid_snapshot_failure():
    api = Mock()
    api.CreateToolhelp32Snapshot.return_value = None
    with pytest.raises(updater.UpdateError, match="Cannot inspect"):
        handoff._parent_pid(api, 10)
    api.CloseHandle.assert_not_called()


def test_windows_api_prototypes(monkeypatch):
    api = Mock()
    loader = Mock(return_value=api)
    monkeypatch.setattr(handoff.sys, "platform", "win32")
    monkeypatch.setattr(handoff.ctypes, "WinDLL", loader, raising=False)
    assert handoff._kernel32() is api
    loader.assert_called_once_with("kernel32", use_last_error=True)
    assert api.OpenProcess.restype == handoff.wintypes.HANDLE
    assert api.WaitForSingleObject.restype == handoff.wintypes.DWORD


def test_windows_api_rejects_non_windows(monkeypatch):
    monkeypatch.setattr(handoff.sys, "platform", "linux")
    with pytest.raises(updater.UpdateError, match="requires Windows"):
        handoff._kernel32()


def test_windows_startup_rejects_non_windows(monkeypatch):
    monkeypatch.setattr(handoff.sys, "platform", "linux")
    with pytest.raises(updater.UpdateError, match="requires Windows"):
        handoff._startup_info(123)
