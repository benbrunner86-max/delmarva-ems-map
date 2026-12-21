#!/usr/bin/env bash
# Delmarva Incidents Now: films the map in a virtual screen and sends it, with its music, to YouTube.
# Started by the delmarva-stream service; if any part stops, everything stops and the service restarts it.
set -uo pipefail
# settings come from /etc/delmarva-stream.env (loaded by the service)
: "${YOUTUBE_STREAM_KEY:?}" "${MAP_URL:?}"
STREAM_OUT="${STREAM_OUT:-rtmps://a.rtmps.youtube.com:443/live2/${YOUTUBE_STREAM_KEY}}"
SIZE="${STREAM_SIZE:-1280x720}"
FPS="${STREAM_FPS:-30}"
DISPLAY_NUM=":99"
export DISPLAY="$DISPLAY_NUM"
XDG_RUNTIME_DIR="${TMPDIR:-/tmp}/streamer-runtime"
export XDG_RUNTIME_DIR
mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"

trap 'kill 0 2>/dev/null' EXIT INT TERM

Xvfb "$DISPLAY_NUM" -screen 0 "${SIZE}x24" -nolisten tcp &
sleep 2
pulseaudio --kill 2>/dev/null || true
pulseaudio --daemonize=no --exit-idle-time=-1 --log-target=stderr \
  -L "module-null-sink sink_name=stream sink_properties=device.description=stream" \
  -L "module-native-protocol-unix" &
sleep 2
pactl set-default-sink stream 2>/dev/null || true

/opt/delmarva-stream/venv/bin/python /opt/delmarva-stream/browser.py &
sleep 20                                    # let the map load before filming

ffmpeg -hide_banner -loglevel warning -nostdin \
  -thread_queue_size 1024 -f x11grab -draw_mouse 0 -video_size "$SIZE" -framerate "$FPS" -i "$DISPLAY_NUM" \
  -thread_queue_size 1024 -f pulse -i stream.monitor \
  -c:v libx264 -preset "${X264_PRESET:-veryfast}" -tune zerolatency -pix_fmt yuv420p \
  -b:v "${VIDEO_KBPS:-3000}k" -maxrate "${VIDEO_KBPS:-3000}k" -bufsize "$(( ${VIDEO_KBPS:-3000} * 2 ))k" \
  -g "$(( FPS * 2 ))" -keyint_min "$(( FPS * 2 ))" -sc_threshold 0 \
  -c:a aac -b:a 128k -ar 44100 -ac 2 \
  -f flv "$STREAM_OUT" &

wait -n                                     # any part ending ends the run; systemd starts it again
exit 1
