# StreamForge の Linux 向けコンテナイメージ。
#
#   docker build -t streamforge .
#   docker run -d -p 127.0.0.1:8080:8080 -v streamforge-data:/data streamforge
#
# FFmpeg は Debian 公式パッケージを使う（SRT / RTMP は使えるが、WHIP は入っていない）。
# 社内の公式 FFmpeg を使うときは、バイナリをマウントして STREAMFORGE_FFMPEG で差し替える:
#   docker run ... -v /opt/ffmpeg/bin/ffmpeg:/opt/ffmpeg:ro -e STREAMFORGE_FFMPEG=/opt/ffmpeg streamforge
# FFmpeg を入れずにイメージを作るときは --build-arg WITH_FFMPEG=0。

FROM python:3.13-slim

ARG WITH_FFMPEG=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-dejavu-core \
 && if [ "$WITH_FFMPEG" = "1" ]; then apt-get install -y --no-install-recommends ffmpeg; fi \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/streamforge
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# root で動かさない。データは /data に集約してボリュームにする
RUN useradd --system --create-home --uid 10001 streamforge \
 && mkdir -p /data && chown streamforge:streamforge /data
USER streamforge

ENV PYTHONUNBUFFERED=1 \
    STREAMFORGE_HOST=0.0.0.0 \
    STREAMFORGE_PORT=8080 \
    STREAMFORGE_DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/system/capabilities', timeout=4)" || exit 1

# FFmpeg を止めるときに SIGTERM を受け取れるよう、Python を PID 1 にする
CMD ["python", "-m", "app.main"]
