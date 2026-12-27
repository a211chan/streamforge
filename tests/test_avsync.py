"""同期ズラし（映像と音声をわざとズラす機能）のテスト。

前半は純関数と状態遷移だけを見る。最後の1つは本物の FFmpeg を動かし、
送出中の変更が FFmpeg に届いて効くところまで確かめる（無ければスキップ）。
"""

import array
import asyncio
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from app import avsync
from app.avsync import ACK_TIMEOUT_SEC, SyncController, plan
from app.capabilities import detect
from app.command import SnapshotSpec, build_command
from app.config import Config
from app.db import init_db
from app.models import EncodeSettings, JobCreate, SourceSpec, SyncSettings
from app.runner import JobRunner, SyncDisabled

FFMPEG = shutil.which("ffmpeg")
OK = "Command reply for stream 0: ret:0 res:"
ALL_CHANNELS = "|".join(["{0}"] * 8)
NOT_HERE = "Command reply for stream -1: ret:-38 res:"


def command(sync=None, **kw):
    return build_command(
        ffmpeg_path="ffmpeg", protocol="rtmp", target_url="rtmp://example.com/live/key",
        source=kw.pop("source", SourceSpec()), encode=kw.pop("encode", EncodeSettings()),
        sync=sync, **kw,
    )


class TestPlan(unittest.TestCase):
    def test_positive_delays_audio_only(self):
        p = plan(300, 30)
        self.assertEqual((p.video_frames, p.audio_ms), (0, 300))

    def test_negative_on_frame_boundary_delays_video_only(self):
        p = plan(-100, 30)
        self.assertEqual((p.video_frames, p.audio_ms), (3, 0))

    def test_difference_is_exact_even_off_frame_boundary(self):
        for fps in (24, 25, 30, 50, 60):
            for ms in (-1, -10, -50, -333, -1001, -5000):
                with self.subTest(fps=fps, ms=ms):
                    p = plan(ms, fps)
                    self.assertGreaterEqual(p.audio_ms, 0)
                    self.assertLess(p.audio_ms, 1000 / fps)
                    self.assertAlmostEqual(p.audio_ms - p.video_frames * 1000 / fps, ms, places=2)


class TestCommand(unittest.TestCase):
    def test_disabled_changes_nothing(self):
        self.assertEqual(command(), command(SyncSettings(enabled=False, offset_ms=300)))
        self.assertIn("-nostdin", command())

    def test_enabled_opens_stdin_without_overwrite_prompt(self):
        argv = command(SyncSettings(enabled=True))
        self.assertNotIn("-nostdin", argv)
        self.assertIn("-y", argv)

    def test_audio_filter_comes_after_existing_ones(self):
        argv = command(SyncSettings(enabled=True, offset_ms=250),
                       source=SourceSpec(type="live_url", url="https://example.com/a.m3u8"))
        self.assertEqual(argv[argv.index("-af") + 1], "asendcmd=c='0 adelay@avsync delays " + ALL_CHANNELS.format(250)
                         + "',adelay@avsync=delays=0:all=1")

    def test_preview_branch_is_not_shifted(self):
        argv = command(SyncSettings(enabled=True, offset_ms=-100), snapshot=SnapshotSpec("s.jpg"))
        graph = argv[argv.index("-filter_complex") + 1]
        snap = next(c for c in graph.split(";") if c.endswith("[snap]"))
        self.assertNotIn("avsync", snap)
        main = next(c for c in graph.split(";") if c.endswith("[vout]"))
        self.assertIn("setpts@avsync=PTS+round(3/(30*TB))", main)

    def test_passthrough_is_untouched(self):
        src = SourceSpec(type="live_url", url="https://example.com/a.m3u8")
        enc = EncodeSettings(mode="passthrough")
        self.assertEqual(command(SyncSettings(enabled=True), source=src, encode=enc),
                         command(source=src, encode=enc))

    def test_range_is_limited(self):
        with self.assertRaises(ValidationError):
            SyncSettings(offset_ms=avsync.MAX_OFFSET_MS + 1)


def audio_command(ms):
    # 値を1つだけ送ると左チャンネルしかずれないので、必ず全チャンネル分を並べる
    return f"cadelay@avsync -1 delays {ALL_CHANNELS.format(ms)}\n"


def ready_controller(offset_ms):
    c = SyncController(offset_ms, 30)
    c.mark_ready(0)
    return c


class TestController(unittest.TestCase):
    def test_waits_for_first_frame(self):
        # フィルタが組み上がる前のコマンドは、返事も無く捨てられる
        c = SyncController(0, 30)
        self.assertEqual(c.request(300, 0), "")
        self.assertTrue(c.as_dict()["pending"])
        self.assertEqual(c.mark_ready(1), audio_command(300))
        self.assertEqual(c.mark_ready(2), "")

    def test_applied_only_after_ffmpeg_confirms(self):
        c = ready_controller(0)
        self.assertEqual(c.request(300, 0), audio_command(300))
        self.assertEqual(c.applied_ms, 0)
        # 宛先の居ないフィルタグラフの返事は、失敗として数えない
        self.assertEqual(c.on_line(NOT_HERE, 1), (None, ""))
        self.assertTrue(c.pending)
        self.assertEqual(c.on_line(OK, 1), (300, ""))
        self.assertEqual(c.applied_ms, 300)

    def test_crossing_zero_needs_both_replies(self):
        c = ready_controller(300)
        self.assertEqual(c.request(-100, 0).count("\n"), 2)
        self.assertEqual(c.on_line(OK, 1), (None, ""))
        self.assertEqual(c.on_line(OK, 2), (-100, ""))

    def test_only_the_latest_value_is_sent_while_waiting(self):
        c = ready_controller(0)
        c.request(100, 0)
        for ms in (110, 120, 130):
            self.assertEqual(c.request(ms, 0), "")
        self.assertEqual(c.on_line(OK, 1), (100, audio_command(130)))
        self.assertEqual(c.on_line(OK, 2), (130, ""))

    def test_timeout_reports_once_and_resends_everything(self):
        c = ready_controller(0)
        c.request(100, 0)
        self.assertFalse(c.check_timeout(ACK_TIMEOUT_SEC - 1))
        self.assertTrue(c.check_timeout(ACK_TIMEOUT_SEC))
        self.assertFalse(c.check_timeout(ACK_TIMEOUT_SEC + 1))
        self.assertTrue(c.error)
        self.assertEqual(c.applied_ms, 0)
        # どこまで効いたか分からないので、次は両方を送り直す
        self.assertEqual(c.request(100, 20).count("\n"), 2)

    def test_chatter_is_recognised(self):
        self.assertTrue(SyncController.is_chatter(
            "Enter command: <target>|all <time>|-1 <command>[ <argument>]"))
        self.assertTrue(SyncController.is_chatter(NOT_HERE))
        self.assertFalse(SyncController.is_chatter("[flv @ 0x1] Failed to update header"))


@unittest.skipUnless(
    FFMPEG and detect(FFMPEG).protocols.get("rtmp") and detect(FFMPEG).encoders.get("libx264"),
    "RTMP と libx264 が使える FFmpeg が無い",
)
class TestLiveChange(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="streamforge-sync-")
        self.root = Path(self.tmp.name)
        self.conn = init_db(self.root / "test.db")
        self.runner = JobRunner(
            self.conn, Config(data_dir=self.root, log_dir=self.root / "logs", ffmpeg_path=FFMPEG)
        )

    async def asyncTearDown(self):
        # 終了処理まで待つ。ログを開いたままだと、Windows で一時ディレクトリを消せない
        await self.runner.stop()
        await self.runner._finalize_task
        self.conn.close()
        self.tmp.cleanup()

    async def _start(self, sync: SyncSettings) -> int:
        # 送出先の代わりにファイルへ書く。FFmpeg から見れば flv の書き出し先が違うだけ
        out = str(self.root / "out.flv")
        encode = EncodeSettings(width=320, height=180, bitrate_kbps=300, preset="ultrafast")
        spec = JobCreate(target_url=out, encode=encode, sync=sync, duration_sec=60)
        return await self.runner.start(spec, "rtmp", url=out, display_url=out)

    async def test_offset_is_applied_without_restarting(self):
        job_id = await self._start(SyncSettings(enabled=True))
        pid = self.runner._proc.pid
        state = await self.runner.set_sync_offset(-50)
        self.assertTrue(state["pending"])
        for _ in range(100):
            if self.runner.snapshot()["sync"]["applied_ms"] == -50:
                break
            await asyncio.sleep(0.1)
        self.assertEqual(self.runner.snapshot()["sync"]["applied_ms"], -50)
        self.assertEqual(self.runner._proc.pid, pid)
        events = self.conn.execute(
            "SELECT message FROM job_events WHERE job_id=? AND kind='sync'", (job_id,)
        ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertIn("-50ms", events[0]["message"])

    async def test_job_started_without_it_refuses(self):
        await self._start(SyncSettings())
        with self.assertRaises(SyncDisabled):
            await self.runner.set_sync_offset(100)


def _onset(samples: list[int], start: int) -> int:
    """start 以降で最初に音が立ち上がる位置。"""
    return next(i for i in range(start, len(samples)) if abs(samples[i]) > 3000)


@unittest.skipUnless(FFMPEG, "FFmpeg が無い")
class TestAudioDelayOnRealFFmpeg(unittest.TestCase):
    """adelay の癖で一度まちがえた2点を、本物の音声で押さえる。

      * 起動時の遅延が、後から変えた値に上乗せされない
      * 途中の変更が左右両方のチャンネルに効く
    """

    RATE = 8000

    def test_changes_are_absolute_and_reach_every_channel(self):
        # 1秒ごとに短い音が鳴る素材。+300ms で始め、2.5秒で +100ms に変える
        later = avsync._audio_delays(plan(100, 30))
        af = ",".join([
            f"asendcmd=c='2.5 {avsync.AUDIO_TARGET} delays {later}'",
            *avsync.audio_filters(300, 30),
        ])
        tone = "0.5*sin(2*PI*1000*t)*lt(mod(t,1),0.1)*gte(t,0.5)"
        raw = subprocess.run(
            [FFMPEG, "-nostdin", "-loglevel", "error", "-f", "lavfi",
             "-i", f"aevalsrc='{tone}|{tone}':s={self.RATE}:d=5",
             "-af", af, "-f", "s16le", "-"],
            check=True, capture_output=True, stdin=subprocess.DEVNULL,
        ).stdout
        samples = array.array("h", raw)
        for ch in (0, 1):
            with self.subTest(channel=ch):
                one = samples[ch::2].tolist()
                before = _onset(one, int(0.9 * self.RATE)) / self.RATE
                after = _onset(one, int(3.9 * self.RATE)) / self.RATE
                self.assertAlmostEqual(before, 1.3, places=2)
                self.assertAlmostEqual(after, 4.1, places=2)


if __name__ == "__main__":
    unittest.main()
