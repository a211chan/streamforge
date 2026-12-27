"""映像と音声の同期をわざとズラす（リップシンク調査用）。

`offset_ms` の符号は**音声の向き**で決める。

  * 正 … 音声を後ろへ（音声遅れ）。音声の前に無音を足す
  * 負 … 音声を前へ（音声先行）。未来の音は取れないので、代わりに映像を後ろへ送る

どちらもタイムスタンプだけを飛ばすのではなく、**中身を詰めてずらす**。
音声は `adelay` が無音で、映像は `setpts` の後ろの `fps` が前フレームの複製で隙間を
埋めるので、出力のタイムスタンプは途切れない。配信先やプレイヤーが
ストリームごとに時刻を 0 へ揃え直しても、ズレは消えない。

生のフレームは溜めない。先に進んだ側は**符号化済みのパケット**のまま muxer で
待つので、映像をずらしてもメモリと CPU はほとんど増えない。

送出中の変更は、FFmpeg の標準入力から対話コマンド（`c`）でフィルタへ送る。
zmq フィルタでも同じことはできるが、libzmq 入りのビルドが要る。標準入力なら
どのビルドでも使え、ポートも開けない。FFmpeg 6.1 / 7.1 / 9.0 で実測済み。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

MAX_OFFSET_MS = 5000

# フィルタに付ける名前。対話コマンドの宛先になる
VIDEO_TARGET = "setpts@avsync"
AUDIO_TARGET = "adelay@avsync"

# 1ch から 7.1ch まで。余った分は adelay が読み飛ばす
_MAX_CHANNELS = 8

# FFmpeg は進捗の周期（1秒）ごとにしか標準入力を見ない。2コマンドで2〜3秒かかるので、
# それを十分に超えても返事が無ければ、効いていないと判断する
ACK_TIMEOUT_SEC = 10.0

_REPLY = re.compile(r"^Command reply for stream -?\d+: ret:(-?\d+)")
_PROMPT = "Enter command: <target>"


@dataclass(frozen=True)
class SyncPlan:
    """オフセットを、映像と音声それぞれの遅延量に割り振ったもの。"""

    video_frames: int
    audio_ms: float


def plan(offset_ms: int, fps: int) -> SyncPlan:
    """映像はフレーム単位でしかずらせないので、端数は音声側で埋める。

    例: 30fps で -50ms → 映像を2枚（66.7ms）遅らせ、音声も16.7ms遅らせる。
    差は 50ms ちょうどになる。
    """
    if offset_ms >= 0:
        return SyncPlan(0, float(offset_ms))
    lead = -offset_ms
    # 誤差で1枚余計に数えないよう、切り上げの前に丸める
    frames = math.ceil(round(lead * fps / 1000, 6))
    return SyncPlan(frames, max(0.0, round(frames * 1000 / fps - lead, 3)))


def _video_expr(p: SyncPlan, fps: int) -> str:
    # setpts は結果を切り捨てるので、round() で枚数ぴったりに揃える
    return f"PTS+round({p.video_frames}/({fps}*TB))"


def _audio_delays(p: SyncPlan) -> str:
    """全チャンネル分の遅延を並べる。

    `adelay` の `all=1` は**起動時にしか効かない**。送出中に値を1つだけ送ると
    左チャンネルだけがずれて、二重に聞こえる（実測）。
    """
    return "|".join([f"{p.audio_ms:g}"] * _MAX_CHANNELS)


def video_filters(offset_ms: int, fps: int) -> list[str]:
    # start_time=0 は、先頭の空きも前フレームの複製で埋めるため
    return [
        f"{VIDEO_TARGET}={_video_expr(plan(offset_ms, fps), fps)}",
        f"fps={fps}:start_time=0",
    ]


def audio_filters(offset_ms: int, fps: int) -> list[str]:
    """開始時の値も、起動オプションではなく先頭で送るコマンドとして渡す。

    `adelay` を 0 以外で起動すると、その分は先頭の余白として固定され、後から
    変えた値に**上乗せされ続ける**（300 で起動して 100 に変えると 400 になる。実測）。
    """
    p = plan(offset_ms, fps)
    filters = [f"{AUDIO_TARGET}=delays=0:all=1"]
    if p.audio_ms:
        filters.insert(0, f"asendcmd=c='0 {AUDIO_TARGET} delays {_audio_delays(p)}'")
    return filters


def describe(offset_ms: int) -> str:
    if offset_ms > 0:
        return f"+{offset_ms}ms（音声が後ろ）"
    if offset_ms < 0:
        return f"{offset_ms}ms（音声が先行）"
    return "0ms（ズレなし）"


class SyncController:
    """送出中の変更を FFmpeg へ渡し、本当に効いたかを返事で確かめる。

    入出力は持たない。書き込むべき文字列を返し、ログ行と時刻を受け取るだけにして、
    プロセス無しでテストできるようにしてある。

    返事を待つあいだに来た変更は**最後の値だけ**を覚える。FFmpeg は1秒に1つしか
    コマンドを読まないので、スライダーの途中の値まで送ると延々と追いつかない。
    """

    def __init__(self, offset_ms: int, fps: int) -> None:
        self.fps = fps
        self.target_ms = offset_ms
        self.applied_ms = offset_ms
        self.error = ""
        # フィルタが組み上がる前に送ったコマンドは、返事も無く捨てられる（実測）。
        # 最初のフレームが出るまでは送らずに待つ
        self._ready = False
        self._inflight_ms: int | None = None
        self._waiting = 0            # あと何個の成功が返れば適用済みか
        self._sent_at = 0.0
        # FFmpeg に入っているはずの値。途中で失敗したら分からなくなるので None にする
        self._believed: SyncPlan | None = plan(offset_ms, fps)

    @property
    def pending(self) -> bool:
        return self._inflight_ms is not None

    def as_dict(self) -> dict:
        return {
            "enabled": True,
            "target_ms": self.target_ms,
            "applied_ms": self.applied_ms,
            "pending": self.pending or (self.target_ms != self.applied_ms and not self.error),
            "error": self.error,
        }

    def request(self, offset_ms: int, now: float) -> str:
        """目標を変え、いま標準入力へ書くべき文字列を返す（無ければ空）。"""
        self.target_ms = offset_ms
        self.error = ""
        return self._send(now) if self._ready and not self.pending else ""

    def mark_ready(self, now: float) -> str:
        """フレームが出始めたら呼ぶ。待たせていた変更があれば返す。"""
        if self._ready:
            return ""
        self._ready = True
        return self._send(now) if self.target_ms != self.applied_ms else ""

    def _send(self, now: float) -> str:
        new, old = plan(self.target_ms, self.fps), self._believed
        lines = []
        if old is None or new.video_frames != old.video_frames:
            lines.append(f"c{VIDEO_TARGET} -1 expr {_video_expr(new, self.fps)}\n")
        if old is None or new.audio_ms != old.audio_ms:
            lines.append(f"c{AUDIO_TARGET} -1 delays {_audio_delays(new)}\n")
        if not lines:
            self.applied_ms = self.target_ms
            return ""
        self._believed = new
        self._inflight_ms = self.target_ms
        self._waiting = len(lines)
        self._sent_at = now
        return "".join(lines)

    @staticmethod
    def is_chatter(line: str) -> bool:
        """対話コマンドのやりとりで出る行。異常ではないのでログには流さない。"""
        return line.startswith(_PROMPT) or bool(_REPLY.match(line))

    def on_line(self, line: str, now: float) -> tuple[int | None, str]:
        """ログ1行を見る。(いま適用が確認できた値, 続けて書くべき文字列) を返す。

        返事はフィルタグラフの数だけ来て、宛先の居ないグラフは失敗を返す。
        そのため失敗は数えず、成功だけを数える。
        """
        m = _REPLY.match(line)
        if not m or not self.pending or int(m[1]) != 0:
            return None, ""
        self._waiting -= 1
        if self._waiting > 0:
            return None, ""
        applied = self._inflight_ms
        self.applied_ms = applied
        self._inflight_ms = None
        return applied, self._send(now) if self.target_ms != applied else ""

    def check_timeout(self, now: float) -> bool:
        """返事が来ないまま時間切れになったら True（1回だけ）。"""
        if not self.pending or now - self._sent_at < ACK_TIMEOUT_SEC:
            return False
        self._inflight_ms = None
        self._waiting = 0
        self._believed = None
        self.error = (
            "FFmpeg がズレの変更を受け付けませんでした。音声の無い素材か、"
            "送出中の変更に対応していない古い FFmpeg（6.1 未満）の可能性があります"
        )
        return True
