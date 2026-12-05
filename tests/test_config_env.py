"""環境変数による設定の上書き（Docker / exe で使う）。"""

from __future__ import annotations

import unittest
from pathlib import Path

from app.config import Config, apply_env


class TestApplyEnv(unittest.TestCase):
    def test_no_env_keeps_defaults(self):
        cfg = apply_env(Config(), {})
        self.assertEqual(cfg.host, "127.0.0.1")
        self.assertEqual(cfg.port, 8080)
        self.assertEqual(cfg.ffmpeg_path, "ffmpeg")

    def test_env_overrides_server_and_ffmpeg(self):
        cfg = apply_env(Config(), {
            "STREAMFORGE_HOST": "0.0.0.0",
            "STREAMFORGE_PORT": "9090",
            "STREAMFORGE_FFMPEG": "/opt/ffmpeg",
        })
        self.assertEqual((cfg.host, cfg.port, cfg.ffmpeg_path), ("0.0.0.0", 9090, "/opt/ffmpeg"))

    def test_data_dir_moves_media_and_logs_with_it(self):
        cfg = apply_env(Config(), {"STREAMFORGE_DATA_DIR": "/data"})
        self.assertEqual(cfg.data_dir, Path("/data"))
        self.assertEqual(cfg.media_dir, Path("/data") / "media")
        self.assertEqual(cfg.log_dir, Path("/data") / "logs")


if __name__ == "__main__":
    unittest.main()
