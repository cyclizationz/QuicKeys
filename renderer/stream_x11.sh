#!/usr/bin/env bash
# Capture a dedicated guest X11 display and send MPEG-TS/H.264 to the private client.
set -euo pipefail
peer=${1:?Usage: stream_x11.sh CLIENT_PRIVATE_IPV4}
port=${VIDEO_PORT:-5004}
rate=${VIDEO_KBPS:-12000}
encoder=${ENCODER:-h264_nvenc}
case "$encoder" in
    h264_nvenc) options=(-preset p2 -tune ull -rc cbr -zerolatency 1 -rc-lookahead 0) ;;
    libx264) options=(-preset ultrafast -tune zerolatency) ;;
    *) echo "Choose h264_nvenc or libx264" >&2; exit 2 ;;
esac
capture_window=()
if [[ -n "${QK_CAPTURE_WINDOW:-}" ]]; then
    [[ "$QK_CAPTURE_WINDOW" =~ ^[1-9][0-9]*$ ]] || { echo "Invalid X11 window ID" >&2; exit 2; }
    capture_window=(-window_id "$QK_CAPTURE_WINDOW")
fi
progress=()
limit=()
if [[ -n "${QK_PROGRESS:-}" ]]; then
    progress=(-stats_period 1 -progress "$QK_PROGRESS")
fi
if [[ -n "${QK_FRAMES:-}" ]]; then
    [[ "$QK_FRAMES" =~ ^[1-9][0-9]*$ ]] || { echo "QK_FRAMES must be positive" >&2; exit 2; }
    limit=(-frames:v "$QK_FRAMES")
fi
destination="udp://${peer}:${port}?pkt_size=1316"
file_options=()
if [[ ${QK_RETURN_PIPE:-0} == 1 ]]; then
    destination=pipe:1
    file_options=(-nostdin)
elif [[ -n "${QK_LOCAL_TS:-}" ]]; then
    destination=$QK_LOCAL_TS
    file_options=(-nostdin -n)
fi
exec ffmpeg "${file_options[@]}" "${progress[@]}" -hide_banner -f x11grab "${capture_window[@]}" -draw_mouse 0 -framerate 60 \
  -video_size "${CAPTURE_SIZE:-1920x1080}" -i "${DISPLAY:?Set the guest X11 display}+0,0" \
  "${limit[@]}" -an -pix_fmt yuv420p -c:v "$encoder" "${options[@]}" -bf 0 -g 60 \
  -b:v "${rate}k" -maxrate "${rate}k" -bufsize "$((rate / 4))k" \
  -muxdelay 0 -muxpreload 0 -mpegts_flags +resend_headers -f mpegts \
  "$destination"
