"""exe（PyInstaller）の入口。`python -m app.main` と同じものを起動する。

app/main.py は相対 import を使うため、パッケージとして読み込める入口を別に置いている。
"""

from app.main import main

if __name__ == "__main__":
    main()
