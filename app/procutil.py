"""子プロセス（FFmpeg）の起動・停止・生存確認を OS ごとの差を吸収してまとめる。

POSIX（macOS / Linux）と Windows ではプロセスの扱いが根本的に違う。

| 操作         | POSIX                          | Windows                                         |
|--------------|--------------------------------|-------------------------------------------------|
| グループ分離 | start_new_session=True         | CREATE_NEW_PROCESS_GROUP                        |
| 穏当な停止   | SIGTERM をグループへ            | CTRL_BREAK_EVENT をグループへ（FFmpeg は受けて終了処理する） |
| 強制停止     | SIGKILL をグループへ            | taskkill /T /F で子孫ごと                        |
| 生存確認     | os.kill(pid, 0)                | OpenProcess + GetExitCodeProcess                |

**Windows で os.kill(pid, 0) を使ってはいけない。** CTRL_C_EVENT / CTRL_BREAK_EVENT
以外のシグナル番号は TerminateProcess になり、生存確認のつもりでプロセスを殺す。
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
from typing import Any

IS_WINDOWS = sys.platform == "win32"


def spawn_kwargs() -> dict[str, Any]:
    """create_subprocess_exec に渡す、プロセスグループを分離するための引数。"""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if IS_WINDOWS:
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _pid_alive_windows(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    ERROR_ACCESS_DENIED = 5

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # 権限で開けないなら存在はしている。それ以外は居ない
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def terminate_group(pgid: int | None, pid: int | None) -> None:
    """穏当に止める。FFmpeg が出力を閉じてから終われるようにする。"""
    if IS_WINDOWS:
        # CREATE_NEW_PROCESS_GROUP で起動していれば、グループ ID はリーダーの pid と同じ
        target = pgid or pid
        if target:
            with contextlib.suppress(OSError):
                os.kill(target, signal.CTRL_BREAK_EVENT)
        return
    _signal_group(pgid, pid, signal.SIGTERM)


def kill_group(pgid: int | None, pid: int | None) -> None:
    """応答しないときの最終手段。子孫ごと強制終了する。"""
    if IS_WINDOWS:
        target = pid or pgid
        if target:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(target)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
        return
    _signal_group(pgid, pid, signal.SIGKILL)


def _signal_group(pgid: int | None, pid: int | None, sig: int) -> None:
    """プロセスグループへ送る。取れなければ単体の pid にフォールバックする。"""
    if pgid:
        try:
            os.killpg(pgid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if pid:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.kill(pid, sig)
