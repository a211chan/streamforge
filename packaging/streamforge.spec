# -*- mode: python ; coding: utf-8 -*-
# Windows 向け exe のビルド定義。リポジトリのルートで実行する:
#   pip install -r requirements.txt -r packaging/requirements-build.txt
#   pyinstaller packaging/streamforge.spec
# 出力は dist/StreamForge/（StreamForge.exe と _internal/ のフォルダ一式）。
#
# 1ファイル（--onefile）にしないのは、起動のたびに一時フォルダへ展開する作りが
# ウイルス対策ソフトに誤検知されやすく、起動も遅くなるため。
# FFmpeg は同梱しない。PATH 上のものか、exe の隣の config.toml で指定したものを使う。

from PyInstaller.utils.hooks import collect_submodules

ROOT = SPECPATH + "/.."

a = Analysis(
    [ROOT + "/packaging/launcher.py"],
    pathex=[ROOT],
    datas=[
        (ROOT + "/app/static", "app/static"),
    ],
    # uvicorn はプロトコル実装やループを文字列から import するので、静的解析で拾えない
    hiddenimports=collect_submodules("uvicorn"),
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    # UTF-8 モード。open() の既定エンコーディングを OS のロケールに依らず UTF-8 にする
    [("X utf8_mode=1", None, "OPTION")],
    exclude_binaries=True,
    name="StreamForge",
    console=True,          # ログを見せ、Ctrl+C で止められるようにする
    icon=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="StreamForge",
)
