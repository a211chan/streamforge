"""光と音のテストパターン。光と音が本当に同じ瞬間に出るかを、実際の出力で確かめる。"""

import array
import shutil
import subprocess
import unittest

from app import syncpattern
from app.command import build_command
from app.models import EncodeSettings, SourceSpec

FFMPEG = shutil.which("ffmpeg")


class TestCommand(unittest.TestCase):
    def build(self, **kw):
        return build_command(
            ffmpeg_path="ffmpeg", protocol="rtmp", target_url="rtmp://example.com/live/key",
            source=SourceSpec(pattern="syncflash", **kw), encode=EncodeSettings(),
        )

    def test_replaces_picture_and_tone(self):
        argv = self.build()
        self.assertIn(syncpattern.video_graph(1920, 1080, 30), argv)
        self.assertIn(syncpattern.audio_graph(48000), argv)
        self.assertFalse([a for a in argv if a.startswith("sine=")])

    def test_can_be_silent(self):
        self.assertNotIn(syncpattern.audio_graph(48000), self.build(with_tone=False))


@unittest.skipUnless(FFMPEG, "FFmpeg が無い")
class TestOnRealFFmpeg(unittest.TestCase):
    def render(self, *args) -> bytes:
        return subprocess.run(
            [FFMPEG, "-nostdin", "-loglevel", "error", "-f", "lavfi", *args, "-"],
            check=True, capture_output=True, stdin=subprocess.DEVNULL,
        ).stdout

    def test_flash_starts_on_every_second_at_common_frame_rates(self):
        w, h = 160, 90
        for fps in (24, 25, 30, 50, 60):
            with self.subTest(fps=fps):
                raw = self.render("-i", syncpattern.video_graph(w, h, fps), "-t", "3",
                                  "-pix_fmt", "rgb24", "-f", "rawvideo")
                size = w * h * 3
                # 左上の1点の赤成分。白でも赤でも光っていれば高い
                lit = [raw[i] > 128 for i in range(0, len(raw), size)]
                starts = [n for n in range(len(lit)) if lit[n] and (n == 0 or not lit[n - 1])]
                self.assertEqual(starts, [0, fps, fps * 2])

    def test_needle_is_centred_when_it_flashes(self):
        w, h = 480, 270
        raw = self.render("-i", syncpattern.video_graph(w, h, 30), "-ss", "1", "-frames:v", "1",
                          "-pix_fmt", "rgb24", "-f", "rawvideo")
        row = raw[int(h * 0.52) * w * 3:][:w * 3]
        # 白い画面の上の橙だけを拾う（青成分が低い）
        needle = [x for x in range(w) if row[x * 3] > 180 and row[x * 3 + 2] < 100]
        self.assertTrue(needle)
        self.assertAlmostEqual(sum(needle) / len(needle), w / 2, delta=3)

    def test_beep_starts_on_every_second(self):
        rate = 48000
        raw = self.render("-i", syncpattern.audio_graph(rate), "-t", "3", "-f", "s16le")
        samples = array.array("h", raw).tolist()
        for sec in range(3):
            onset = next(i for i in range(sec * rate, len(samples)) if abs(samples[i]) > 500)
            self.assertLess(onset - sec * rate, rate // 1000)     # 1ms 以内
            if sec:
                before = samples[sec * rate - rate // 2:sec * rate]
                self.assertLess(max(map(abs, before)), 10)


if __name__ == "__main__":
    unittest.main()
