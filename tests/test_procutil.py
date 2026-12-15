"""OS ごとのプロセス制御・パスの扱い。CI では ubuntu / windows / macos の3つで回る。"""

from __future__ import annotations

import asyncio
import os
import sys
import unittest

from app import procutil
from app.capabilities import whip_ffmpeg_hint
from app.overlay import _drawtext, escape_path

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


class TestSpawnAndStop(unittest.IsolatedAsyncioTestCase):
    """実際に子プロセスを立てて止める。ここが壊れると送出を止められない。"""

    async def spawn(self):
        proc = await asyncio.create_subprocess_exec(
            *SLEEPER,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            **procutil.spawn_kwargs(),
        )
        self.addAsyncCleanup(self._reap, proc)
        return proc

    async def _reap(self, proc):
        if proc.returncode is None:
            proc.kill()
            await proc.wait()

    async def test_alive_check_does_not_kill(self):
        # Windows で os.kill(pid, 0) を使うと、この確認だけでプロセスが死ぬ
        proc = await self.spawn()
        for _ in range(3):
            self.assertTrue(procutil.pid_alive(proc.pid))
        await asyncio.sleep(0.2)
        self.assertIsNone(proc.returncode, "生存確認でプロセスが終了した")

    async def test_terminate_group_stops_the_child(self):
        proc = await self.spawn()
        await asyncio.sleep(0.3)   # Windows はコンソールハンドラの準備を待つ
        procutil.terminate_group(proc.pid, proc.pid)
        await asyncio.wait_for(proc.wait(), timeout=10)
        self.assertFalse(procutil.pid_alive(proc.pid))

    async def test_kill_group_stops_the_child(self):
        proc = await self.spawn()
        procutil.kill_group(proc.pid, proc.pid)
        await asyncio.wait_for(proc.wait(), timeout=10)
        self.assertFalse(procutil.pid_alive(proc.pid))


class TestPidAlive(unittest.TestCase):
    def test_self_is_alive(self):
        self.assertTrue(procutil.pid_alive(os.getpid()))

    def test_empty_pid_is_not_alive(self):
        self.assertFalse(procutil.pid_alive(None))
        self.assertFalse(procutil.pid_alive(0))


class TestFontPath(unittest.TestCase):
    def test_windows_drive_letter_is_escaped(self):
        self.assertEqual(
            escape_path(r"C:\Windows\Fonts\consola.ttf"), r"C\:/Windows/Fonts/consola.ttf"
        )

    def test_posix_path_is_unchanged(self):
        self.assertEqual(escape_path("/usr/share/fonts/x.ttf"), "/usr/share/fonts/x.ttf")

    def test_drawtext_quotes_the_font_path(self):
        f = _drawtext(font_path=r"C:\f\x.ttf", text="a", position="top-left", scale=20)
        self.assertIn(r"fontfile='C\:/f/x.ttf'", f)


class TestWhipHint(unittest.TestCase):
    def test_brew_is_only_suggested_on_macos(self):
        self.assertIn("brew", whip_ffmpeg_hint("darwin"))
        self.assertNotIn("brew", whip_ffmpeg_hint("win32"))
        self.assertNotIn("brew", whip_ffmpeg_hint("linux"))


if __name__ == "__main__":
    unittest.main()
