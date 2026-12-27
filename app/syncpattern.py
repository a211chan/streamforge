"""光と音が同時に出るテストパターン（同期の確認用）。

内蔵の testsrc2 は 1kHz が鳴りっぱなしなので、映像と音声がずれていても分からない。
ここでは1秒ごとに画面全体を光らせ、同じ瞬間に短い音を鳴らす。

  * 橙の針が1秒で画面を横切り、光る瞬間に中央の長い目盛りを通る。
    **音が鳴った瞬間の針の位置がズレの量**になる（目盛り1つが 100ms）。
    右なら音声が後ろ、左なら音声が先行
  * 1秒周期だけでは ±500ms を超えると1周ずれて見える。10秒ごとに赤い光と
    高い音を出すので、赤と高音を突き合わせれば ±5秒まで読める
"""

from __future__ import annotations

FLASH_SEC = 0.1
LONG_CYCLE_SEC = 10


def video_graph(width: int, height: int, fps: int) -> str:
    """lavfi の入力に渡す映像のグラフ。"""
    # 光るかどうかはフレーム番号で決める。秒で比べると、fps によっては
    # 割り算の誤差で1フレーム遅れて光る
    flash = max(1, round(fps * FLASH_SEC))
    every = f"lt(mod(n,{fps}),{flash})"
    marked = f"lt(mod(n,{fps * LONG_CYCLE_SEC}),{flash})"

    line = max(2, width // 480)
    ticks = []
    for i in range(1, 10):
        top, tall = (0.45, 0.3) if i == 5 else (0.55, 0.1)
        ticks.append(
            f"drawbox=x=iw*{i}/10-{line // 2}:y=ih*{top}:w={line}:h=ih*{tall}:color=gray:t=fill"
        )
    boxes = ",".join([
        f"drawbox=color=white:t=fill:enable='{every}'",
        f"drawbox=color=red:t=fill:enable='{marked}'",
        *ticks,
    ])
    # overlay の n は1から始まり1フレームずれるので、針の位置は t で決める
    return (
        f"color=c=black:s={width}x{height}:r={fps},{boxes}[bg];"
        f"color=c=orange:s={line * 3}x{max(2, height // 5)}:r={fps}[needle];"
        "[bg][needle]overlay=x='W*mod(t+0.5,1)-w/2':y=H*0.5"
    )


def audio_graph(samplerate: int) -> str:
    """lavfi の入力に渡す音声のグラフ。"""
    return (
        f"aevalsrc='0.5*sin(2*PI*if(lt(mod(t,{LONG_CYCLE_SEC}),1),2000,1000)*t)"
        f"*lt(mod(t,1),{FLASH_SEC})':s={samplerate}"
    )
