"""Windows launcher handoff; the worker waits on an inherited process handle."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path
from typing import Any

from packaging.version import Version

from . import updater
from .updater import Installation, UpdateError

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0
_WAIT_MS = 60_000
_TH32CS_SNAPPROCESS = 0x00000002
_FALLBACK = "Use the environment's Python interpreter with -m forge_publish update."


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _kernel32() -> Any:
    if sys.platform != "win32":
        raise UpdateError("The Windows update worker requires Windows.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = kernel.Process32FirstW.argtypes
    kernel.Process32NextW.restype = wintypes.BOOL
    return kernel


def _parent_pid(kernel: Any, pid: int) -> int:
    snapshot = kernel.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        raise UpdateError("Cannot inspect the Windows process ancestry. " + _FALLBACK)
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        found = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID)
            found = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    raise UpdateError("Cannot locate the Windows launcher ancestor. " + _FALLBACK)


def _open_process(kernel: Any, pid: int) -> tuple[int, Path]:
    handle = kernel.OpenProcess(
        _SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, True, pid
    )
    if not handle:
        raise UpdateError("Cannot open the Windows launcher process. " + _FALLBACK)
    buffer = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buffer))
    if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
        kernel.CloseHandle(handle)
        raise UpdateError("Cannot identify the Windows launcher. " + _FALLBACK)
    return int(handle), Path(buffer.value)


def _verify_launcher(launcher: Path) -> None:
    if launcher.name.casefold() != "forge-publish.exe":
        raise UpdateError("Unrecognized Windows launcher. " + _FALLBACK)
    invocation = Path(sys.argv[0])
    if invocation.is_absolute():
        candidate = (
            invocation.with_suffix(".exe") if not invocation.suffix else invocation
        )
        if not candidate.samefile(launcher):
            raise UpdateError("Windows launcher identity differs. " + _FALLBACK)


def _launcher_handle(kernel: Any) -> int:
    pid = os.getppid()
    handle, launcher = _open_process(kernel, pid)
    try:
        # Windows venvs can insert a Python redirector between the actual
        # interpreter and the distlib entry-point launcher.
        is_python = launcher.name.casefold() == "python.exe"
        if is_python and launcher.samefile(sys.executable):
            ancestor = _parent_pid(kernel, pid)
            next_handle, next_launcher = _open_process(kernel, ancestor)
            kernel.CloseHandle(handle)
            handle, launcher = next_handle, next_launcher
        _verify_launcher(launcher)
    except OSError as exc:
        kernel.CloseHandle(handle)
        raise UpdateError("Cannot verify the Windows launcher. " + _FALLBACK) from exc
    except UpdateError:
        kernel.CloseHandle(handle)
        raise
    return handle


def _wait_for_launcher(handle: int) -> None:
    kernel = _kernel32()
    try:
        if kernel.WaitForSingleObject(handle, _WAIT_MS) != _WAIT_OBJECT_0:
            raise UpdateError("Windows launcher did not exit; no update performed.")
    finally:
        kernel.CloseHandle(handle)


def _startup_info(handle: int) -> tuple[Any, int]:
    if sys.platform != "win32":
        raise UpdateError("The Windows update worker requires Windows.")
    startup = subprocess.STARTUPINFO()
    startup.lpAttributeList = {"handle_list": [handle]}
    return startup, subprocess.CREATE_NO_WINDOW


def start(install: Installation, target: Version, env: dict[str, str]) -> None:
    if install.location is None:
        raise UpdateError("Cannot verify the installation scope. " + _FALLBACK)
    kernel = _kernel32()
    handle = _launcher_handle(kernel)
    log_path: Path | None = None
    try:
        startup, creationflags = _startup_info(handle)
        with tempfile.NamedTemporaryFile(
            prefix="forge-publish-update-", suffix=".log", delete=False
        ) as log:
            log_path = Path(log.name)
            subprocess.Popen(
                [
                    sys.executable,
                    *updater._interpreter_flags(install.scope),
                    "-X",
                    "utf8",
                    "-u",
                    "-m",
                    "forge_publish._update_handoff",
                    str(handle),
                    str(install.version),
                    str(target),
                    install.scope,
                    str(install.location),
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                startupinfo=startup,
                creationflags=creationflags,
            )
    except OSError as exc:
        if log_path is not None:
            log_path.unlink(missing_ok=True)
        raise UpdateError(
            "Cannot start the Windows update worker. " + _FALLBACK
        ) from exc
    finally:
        kernel.CloseHandle(handle)
    print("Update worker started; the upgrade has not completed yet.")
    print(f"Status file : {log_path}")


def complete(
    handle: int, original: Version, target: Version, scope: str, location: Path
) -> None:
    _wait_for_launcher(handle)
    env = updater._environment()
    install = updater.installation(env)
    if (
        install.version != original
        or install.scope != scope
        or install.location != location
    ):
        raise UpdateError("Installation changed before the Windows update; retry.")
    python = Version(".".join(map(str, sys.version_info[:3])))
    available = updater.select_release(updater._release_metadata(), original, python)
    if available != target:
        raise UpdateError("The available release changed; retry the update.")
    updater.perform_update(install, target, env)


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 6:
        print("Invalid Windows update worker invocation.")
        return 1
    try:
        handle, original, target, scope, location = sys.argv[1:]
        complete(int(handle), Version(original), Version(target), scope, Path(location))
    except (ValueError, OSError, UpdateError) as exc:
        if isinstance(exc, UpdateError):
            print(f"Update failed: {exc}")
        else:
            print("Update failed: invalid worker arguments or local filesystem error.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
