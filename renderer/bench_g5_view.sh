#!/usr/bin/env bash
# Bounded NVENC control using a dedicated display or the local Blender window.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ${1:-} == --headless ]]; then exec bash renderer/g5_headless_x.sh; fi
mode=dedicated
if [[ ${1:-} == --local ]]; then mode=local; shift; fi
if (( $# )); then echo "Usage: bash renderer/bench_g5_view.sh [--local|--headless]" >&2; exit 2; fi
export DISPLAY=${DISPLAY:-:0}
umask 077
nvidia-smi -L || { echo "Run from a terminal with access to the NVIDIA device." >&2; exit 1; }
out=$(mktemp -d "${HOME}/qk1080-results.XXXXXXXX")
echo "Trial directory: $out"
nvidia-smi --query-gpu=name,driver_version --format=csv > "$out/device.csv"
cat "$out/device.csv"
tools=(xdpyinfo:x11-utils blender:blender ffmpeg:ffmpeg ffprobe:ffmpeg)
if [[ "$mode" == local ]]; then tools+=(xdotool:xdotool xwininfo:x11-utils); else tools+=(glxinfo:mesa-utils); fi
for pair in "${tools[@]}"; do
    if ! command -v "${pair%%:*}" >/dev/null; then
        echo "Missing ${pair%%:*} (Ubuntu package ${pair#*:}). Display $DISPLAY has not been verified." >&2
        exit 1
    fi
done
xdpyinfo > "$out/display.txt" || { echo "Cannot access $DISPLAY with this login." >&2; exit 1; }
window_args=(-W)
blender_cmd=(blender)
if [[ "$mode" == local ]]; then
    if ! grep -Eq 'dimensions: +1920x1080 pixels' "$out/display.txt"; then
        window_args=(-p 0 0 1920 1080)
    fi
    # Use an X11 window on XWayland so capture can select the benchmark PID.
    blender_cmd=(env WAYLAND_DISPLAY=quickeys-unused-wayland-socket __NV_PRIME_RENDER_OFFLOAD=1
                 __GLX_VENDOR_LIBRARY_NAME=nvidia blender --gpu-backend opengl)
else
    grep -Eq 'dimensions: +1920x1080 pixels' "$out/display.txt" || { echo "Trial requires a 1920x1080 X11 display" >&2; exit 1; }
    glxinfo -B > "$out/glx.txt"
    grep -Ei 'OpenGL renderer string:.*NVIDIA' "$out/glx.txt" || { echo "Display did not report an NVIDIA renderer" >&2; exit 1; }
fi
asset=${QK_SCENE_DIR:-"$HOME/quickeys-assets/Sponza"}
scene="$asset/glTF/Sponza.gltf"
if ! python3 - "$scene" <<'PY'
import json, sys
from pathlib import Path
from urllib.parse import unquote
p = Path(sys.argv[1])
if not p.is_file():
    sys.exit(1)
d = json.loads(p.read_text())
sys.exit(0 if all((p.parent / unquote(o["uri"])).is_file() for o in d["buffers"] + d["images"]) else 1)
PY
then
    python3 renderer/fetch_sponza.py "$asset"
fi
trial_args=()
if [[ -n "${QK_CAMERA_SSH:-}" || "${QK_CAMERA_CHECK:-0}" == 1 ]]; then
    export QK_MOTION=${QK_MOTION:-1} QK_CAMERA_TRIAL_DIR="$out"
    blender_cmd+=(--enable-event-simulate)
    camera_daemon=${QK_CAMERA_DAEMON:-"$out/camera-daemon"}
    if [[ -z ${QK_CAMERA_DAEMON:-} ]]; then
        g++ -std=c++17 -O2 -pthread -Idaemon/include daemon/src/main.cpp -o "$camera_daemon"
    fi
    trial_args=(--daemon "$camera_daemon" --out "$out" --progress "$out/ffmpeg.progress")
    if [[ -n "${QK_CAMERA_SSH:-}" ]]; then trial_args+=(--ssh "$QK_CAMERA_SSH"); fi
    if [[ -n "${QK_CAMERA_IDENTITY:-}" ]]; then trial_args+=(--identity "$QK_CAMERA_IDENTITY"); fi
    if [[ -n "${QK_CAMERA_PEER:-}" ]]; then trial_args+=(--peer "$QK_CAMERA_PEER" --port "${QK_CAMERA_PORT:-4444}"); fi
fi
camera_pid=
blender_pid=
monitor_pid=
cleanup() {
    for pid in "$camera_pid" "$monitor_pid" "$blender_pid"; do
        if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; fi
    done
}
trap cleanup EXIT
# Seed preferences in the trial directory so first-run setup and the startup
# splash stay off without changing the desktop user's Blender profile.
export BLENDER_USER_CONFIG="$out/blender-config"
mkdir "$BLENDER_USER_CONFIG"
blender -b --factory-startup --python-exit-code 1 --python-expr \
    'import bpy; bpy.context.preferences.view.show_splash = False; assert "FINISHED" in bpy.ops.wm.save_userpref()' > "$out/profile.log" 2>&1
[[ -s "$BLENDER_USER_CONFIG/userpref.blend" ]] || { echo "Missing trial preferences; see $out/profile.log" >&2; exit 1; }
"${blender_cmd[@]}" "${window_args[@]}" --python-exit-code 1 --python renderer/sponza_view.py -- "$scene" > "$out/blender.log" 2>&1 &
blender_pid=$!
for ((i=0;i<180;i++)); do
    grep -q 'QuicKeys: camera controls active' "$out/blender.log" && break
    kill -0 "$blender_pid" || { tail "$out/blender.log"; exit 1; }
    sleep 1
done
grep -q 'QuicKeys: camera controls active' "$out/blender.log" || { echo "Viewport did not become ready" >&2; exit 1; }
if [[ "$mode" == local ]]; then
    grep -Ei 'QuicKeys: viewport GPU.*NVIDIA' "$out/blender.log" || { echo "Blender did not report an NVIDIA viewport; see $out/blender.log" >&2; exit 1; }
    window=
    while read -r candidate; do
        [[ "$candidate" =~ ^[1-9][0-9]*$ ]] || continue
        [[ "$(xdotool getwindowpid "$candidate" 2>/dev/null)" == "$blender_pid" ]] || continue
        xwininfo -id "$candidate" > "$out/window.txt" || continue
        if awk '/Width:/ {w=$2} /Height:/ {h=$2} END {exit !(w==1920 && h==1080)}' "$out/window.txt"; then
            window=$candidate; break
        fi
    done < <(xdotool search --all --onlyvisible --pid "$blender_pid" --class '[Bb]lender' || true)
    if [[ -z "$window" ]]; then echo "Expected an exact 1920x1080 Blender window for PID $blender_pid. See $out/window.txt" >&2; exit 1; fi
    export QK_CAPTURE_WINDOW=$window
    echo "Capturing the benchmark window $window. Keep it visible during warmup and capture."
fi
sleep 30
kill -0 "$blender_pid"
preview_args=()
if [[ "$mode" == local ]]; then preview_args=(-window_id "$window"); fi
ffmpeg -nostdin -v error -f x11grab "${preview_args[@]}" -draw_mouse 0 -video_size 1920x1080 \
    -i "$DISPLAY+0,0" -frames:v 1 -vf scale=960:540 "$out/preview.jpg"
echo "Review viewport framing and overlays in $out/preview.jpg"
nvidia-smi dmon -s umt -d 1 > "$out/gpu.log" 2>&1 &
monitor_pid=$!
if (( ${#trial_args[@]} )); then
    if [[ -n ${QK_SNAPSHOT_PYTHON:-} ]]; then
        snapshot_args=(--out "$out" --daemon "$camera_daemon" --progress "$out/ffmpeg.progress"
                       --holds 28 --drop-every "${QK_DROP_EVERY:-4}")
        if [[ -n ${QK_CAMERA_SSH:-} ]]; then
            snapshot_args+=(--ssh "$QK_CAMERA_SSH" --host "${QK_SNAPSHOT_HOST:?missing controller address}")
            if [[ -n ${QK_CAMERA_IDENTITY:-} ]]; then snapshot_args+=(--identity "$QK_CAMERA_IDENTITY"); fi
        fi
        "$QK_SNAPSHOT_PYTHON" scripts/snapshot_trial.py "${snapshot_args[@]}" &
    else
        if [[ ${QK_MOTION:-1} == 1 ]]; then
            if [[ -n ${QK_WRITER_NICE:-} ]]; then trial_args+=(--writer-nice "$QK_WRITER_NICE"); fi
            trial_args+=(--motion --blender-pid "$blender_pid" --holds 28 --drop-every "${QK_DROP_EVERY:-4}")
        fi
        python3 scripts/run_camera_trial.py "${trial_args[@]}" &
    fi
    camera_pid=$!
fi
python3 - "$out" "$mode" <<'PY'
import json, os, resource, subprocess, sys, time
from pathlib import Path
from renderer.g5_return import stream_output
out = Path(sys.argv[1])
env = dict(os.environ, CAPTURE_SIZE="1920x1080", VIDEO_KBPS="12000", ENCODER="h264_nvenc",
           QK_FRAMES="3600", QK_LOCAL_TS=str(out/"viewport.ts"), QK_PROGRESS=str(out/"ffmpeg.progress"))
env.pop("QK_RETURN_PIPE", None)
with (out/"encoder.log").open("w") as log, stream_output(out, env, log) as (output, receiver):
    accounting = resource.getrusage(resource.RUSAGE_CHILDREN)
    start_ns = time.monotonic_ns()
    proc = subprocess.Popen(["bash", "renderer/stream_x11.sh", "127.0.0.1"], env=env,
                            stdout=output, stderr=log)
    policies = set()
    try:
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            for entry in Path(f"/proc/{proc.pid}/task").iterdir():
                try:
                    tid = int(entry.name)
                    policies.add((os.sched_getscheduler(tid), os.sched_getparam(tid).sched_priority,
                                  os.getpriority(os.PRIO_PROCESS, tid)))
                except ProcessLookupError:
                    continue
        if proc.wait(timeout=147):
            raise RuntimeError("capture failed; see encoder.log")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    end_ns = time.monotonic_ns()
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    ffmpeg_cpu_s = (used.ru_utime-accounting.ru_utime) + (used.ru_stime-accounting.ru_stime)
    elapsed = (end_ns-start_ns)/1e9
info = json.loads(subprocess.check_output(["ffprobe","-v","error","-count_frames","-select_streams","v:0",
    "-show_entries","stream=width,height,codec_name,nb_read_frames","-of","json",str(out/"viewport.ts")]))["streams"][0]
frames = int(info["nb_read_frames"])
if (info["width"], info["height"], info["codec_name"], frames) != (1920,1080,"h264",3600):
    raise RuntimeError(f"Unexpected encoded output: {info}")
summary = dict(ffmpeg_cpu_s=ffmpeg_cpu_s, ffmpeg_amortized_cpu_ms_per_picture=1000*ffmpeg_cpu_s/frames,
               ffmpeg_policy_rtpriority_nice=sorted(policies), capture_start_ns=start_ns, capture_end_ns=end_ns, stream=info, capture_encode_wall_s=elapsed, output_pictures_per_s=frames/elapsed,
               mpegts_bytes=(out/"viewport.ts").stat().st_size, endpoint="file on render host", capture_mode=sys.argv[2],
               gpu=(out/"device.csv").read_text().splitlines()[1:],
               viewport_gpu=next((line for line in (out/"blender.log").read_text().splitlines()
                                  if "QuicKeys: viewport GPU" in line), None))
if receiver is not None:
    from fractions import Fraction
    sender = json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
        "-show_entries","stream=time_base:packet=pts","-of","json",str(out/"viewport.ts")]))
    src_tb = Fraction(sender["streams"][0]["time_base"])
    rows = [json.loads(row) for row in (out/"g5-decode.jsonl").read_text().splitlines()]
    dst_tb = Fraction(next(row["value"] for row in rows if row["kind"]=="timebase"))
    src_pts = [int(row["pts"])*src_tb for row in sender["packets"]]
    dst_pts = [row["pts"]*dst_tb for row in rows if row["kind"]=="picture"]
    summary["receiver_pts_match"] = src_pts==dst_pts
    summary.update(endpoint="local file and G5 decoder", return_video=receiver,
                   receiver_count_matches=receiver["decoded_pictures"]==frames)
(out/"summary.json").write_text(json.dumps(summary, indent=2)+"\n")
print(json.dumps(summary, indent=2))
if receiver is not None and not (summary["receiver_count_matches"] and summary["receiver_pts_match"]):
    sys.exit("G5 decoded picture count or PTS sequence differs; inspect g5-decode.jsonl")
PY
kill -0 "$blender_pid" || { echo "Renderer exited before trial verification" >&2; exit 1; }

if [[ -n "$camera_pid" ]]; then wait "$camera_pid"; fi

if [[ -f "$out/motion-summary.json" || -f "$out/snapshot-summary.json" ]]; then
    python3 - "$out" <<'PYTHON'
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
video = json.loads((out/"summary.json").read_text())
if (out/"snapshot-summary.json").exists():
    trial = json.loads((out/"snapshot-summary.json").read_text())
    start, end = trial["first_intent_at_relay_ns"], trial["last_dispatch_ns"]
else:
    motion = json.loads((out/"motion-summary.json").read_text())
    start, end = motion["window_start_ns"], motion["window_end_ns"]
covered = video["capture_start_ns"] <= start < end <= video["capture_end_ns"]
video["motion_block_within_capture_process"] = covered
(out/"summary.json").write_text(json.dumps(video, indent=2)+"\n")
if not covered:
    sys.exit("Camera block exceeded the capture interval. Keep records as a partial overlap.")
PYTHON
fi
