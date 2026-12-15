"""exe（PyInstaller）の入口。`python -m app.main` と同じものを起動する。

app/main.py は相対 import を使うため、パッケージとして読み込める入口を別に置いている。
"""

import sys

# exe は PYTHONUTF8 などの環境変数を読まない。出力をファイルやパイプへ回すと
# 標準出力が cp1252 / cp932 になり、日本語のログ1行で落ちるので、ここで UTF-8 に固定する
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from app.main import main  # noqa: E402

if __name__ == "__main__":
    main()
