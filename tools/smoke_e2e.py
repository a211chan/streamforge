"""起動済みの StreamForge に対して「送出して、止める」を実際に通す確認。

ローカルに FFmpeg の SRT リスナーを立て、そこへ API 経由で送出を開始し、
フレームが出ていることを確かめてから停止する。CI では Linux / Windows / コンテナで使う。

    python tools/smoke_e2e.py --base-url http://127.0.0.1:8080 --ffmpeg ffmpeg

依存は標準ライブラリだけ。失敗したら終了コード 1 で、理由とジョブのログ末尾を出す。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request

# CI のログは cp932 などのことがあるので、日本語で落ちないようにする
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def call(base: str, method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    # CI の HTTP(S)_PROXY を経由させない（ローカルホスト宛て）
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as res:
            return json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{method} {path} -> {exc.code}: {exc.read().decode('utf-8', 'replace')}")


def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.5)
    raise TimeoutError(f"{timeout:.0f}秒待っても {what} になりませんでした")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8080")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="SRT リスナーに使う FFmpeg")
    ap.add_argument("--port", type=int, default=9000)
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    wait_for(
        lambda: _alive(base), 60, "API が応答する状態"
    )
    caps = call(base, "GET", "/api/system/capabilities")
    print(f"ffmpeg: {caps.get('version')}  srt: {caps.get('protocols', {}).get('srt')}")
    print(f"font: {(caps.get('font') or {}).get('path')}")
    if not caps.get("available"):
        print(f"NG: FFmpeg が使えません: {caps.get('error')}")
        return 1

    listener = subprocess.Popen(
        [
            args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", f"srt://127.0.0.1:{args.port}?mode=listener",
            "-f", "null", "-",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    job_id = None
    try:
        time.sleep(1.0)
        job = call(base, "POST", "/api/jobs", {
            "target_url": f"srt://127.0.0.1:{args.port}?mode=caller",
            "duration_sec": 0,
            # 同期ズラしは標準入力を使うので、OS ごとの差が出やすい。ここで一緒に通す
            "sync": {"enabled": True, "offset_ms": 0},
        })
        job_id = job["id"]
        print(f"job #{job_id} を開始しました")

        # 送出が続いていて、進捗のサンプルが記録されていること
        def has_samples():
            j = call(base, "GET", f"/api/jobs/{job_id}")
            if j.get("status") != "running":
                raise RuntimeError(f"送出が {j.get('status')} になりました: {j.get('last_error')}")
            rep = call(base, "GET", f"/api/jobs/{job_id}/report?log=none")
            return rep.get("samples")

        samples = wait_for(has_samples, 40, "進捗が記録される状態")
        print(f"進捗サンプル {len(samples)} 件。最新: {samples[-1]}")

        call(base, "PATCH", f"/api/jobs/{job_id}/sync", {"offset_ms": -200})

        def sync_event():
            events = call(base, "GET", f"/api/jobs/{job_id}/report?log=none")["events"]
            return [e for e in events if e["kind"].startswith("sync")]

        changed = wait_for(sync_event, 20, "同期ズラしの変更が反映された状態")[-1]
        if changed["kind"] != "sync":
            raise RuntimeError(f"送出中に同期をずらせませんでした: {changed['message']}")
        print(f"同期ズラし: {changed['message']}")

        call(base, "DELETE", f"/api/jobs/{job_id}")
        final = wait_for(
            lambda: (j := call(base, "GET", f"/api/jobs/{job_id}"))["status"] != "running" and j,
            20,
            "停止",
        )
        print(f"停止後の状態: {final['status']} (exit_code={final.get('exit_code')})")
        if final["status"] != "stopped":
            raise RuntimeError(f"停止したはずが {final['status']}: {final.get('last_error')}")

        running = call(base, "GET", "/api/jobs").get("running_job_id")
        if running is not None:
            raise RuntimeError(f"停止後も稼働中のジョブが残っています: #{running}")
    except Exception as exc:  # noqa: BLE001 - 原因とログを出して落とす
        print(f"NG: {exc}")
        if job_id is not None:
            with _suppress():
                print(call(base, "GET", f"/api/jobs/{job_id}").get("log", "")[-3000:])
        return 1
    finally:
        listener.kill()
        listener.wait()

    print("OK: 送出して止められました")
    return 0


def _alive(base: str) -> bool:
    try:
        call(base, "GET", "/api/system/capabilities")
        return True
    except (OSError, SystemExit):
        return False


class _suppress:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return True


if __name__ == "__main__":
    sys.exit(main())
