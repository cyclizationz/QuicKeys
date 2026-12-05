# QuicKeys camera control, Sponza rendering and WAN experiments

[Read the English report and architecture diagram](keyboard-response-rt.pdf) · [LaTeX source](keyboard-response-rt.tex) · [Per-edge measurements](../results_rtos/guest-auxtimes.csv.gz)

The measured loopback burst p95 was 13.427 ms with an 8 ms endpoint and 1.624 ms with a 1 ms endpoint. Both tests required a Linux guest to confirm each press and release. The procedure below preserves this boundary across a LAN and one regional WAN route. These local TCG numbers precede the render workload. WAN and GPU-load comparisons are pending.

## Stage 2 — audit the task model before using the WAN

From the repository root run:

```bash
python3 scripts/check_input_model.py
```

The first two count columns give peak sends and daemon parses in any sliding half-open 5 ms window within that boot. The span gives one witness for the parse peak. The bucket column gives the smallest whole-token burst capacity that fits that boot at 400 edges/s. All eight boots exceed the initial two-edge assumption. Five tokens cover the archived traces at that rate. Treat larger future bursts as test outcomes and record admission delay, overflow and key state.

The report works through two fixed-priority models. One polls at 5/10/10 ms. The second allows immediate edges within a token bucket and gates repair at 10 ms. The script uses integer microseconds and a 30 µs aggregate blocking allowance for both. A job's thread CPU time, per-core competing execution and time blocked on HID I/O require fresh instrumentation. The host experiment below now measures worker CPU and handoff time. Guest-side and interference bounds remain open.

Before restarting the G5, reproduce the ordinary-Linux 1 ms baseline on the LAN. The branch includes a bounded HID writer and per-edge CPU/elapsed tracing. Extend correlation IDs across snapshots and the guest observer, and add writer completion timestamps. Implement and verify the release gates, admission and per-thread dispatch policy. Run matched ordinary, FIFO/RM and EDF/CBS trials with identical periodic gates, CPU placement, background load and inputs. Run the immediate-edge policy as a separate comparison. For each policy include open-loop bursts at and above the admitted envelope, deliberate release suppression with authoritative snapshots, and a deliberate CPU budget overrun. Record late, deferred and dropped work, snapshot backlog, and whether a held key repeats or stops. Keep failed runs. Observing a larger CPU time falsifies its assumed execution bound.

## Reproduce the host handoff and release-loss trials

[6,400 traced edges](../results_rtos/host-handoff/edges.csv.gz) · [16 block records and renderer CPU ticks](../results_rtos/host-handoff/runs.json)

From the repository root, summarize the published measurements:

```bash
python3 scripts/bench_host_edges.py summary results_rtos/host-handoff/edges.csv.gz
```

The host-only build exercises the actual UDP daemon and watchdog. It excludes QUIC. GCC 15.2, Boost headers, Python 3 and Blender 5.0.1 were used. The full build for snapshot and guest trials is described below. Fetch the pinned scene with the existing script. Select available CPU IDs and use a fresh output directory:

```bash
g++ -O2 -std=c++17 -pthread -Idaemon/include daemon/src/main.cpp -o /tmp/qk-host-daemon
g++ -O2 -std=c++17 -pthread -Idaemon/include daemon/tests/hid_queue.cpp -o /tmp/qk-queue-test
/tmp/qk-queue-test
taskset -c 0,1 python3 scripts/run_host_handoff.py --daemon /tmp/qk-host-daemon \
  --scene "$HOME/quickeys-assets/Sponza/glTF/Sponza.gltf" --cpu 2 --renderer-cpus 2-5 --out /tmp/qk-host-run
python3 scripts/bench_host_edges.py summary /tmp/qk-host-run/edges.csv.gz
```

Each block has five alternating edges every 12.5 ms for 80 groups. The generator records planned releases and actual sends. The daemon logs to a regular file. The 80 ms pause withholds the reader at block startup. Each UDP send timestamp identifies one worker row. Full HID reports are paired by stream order and checked against every expected state. `recv_ns` is userspace receive return. `state_ready_ns` follows report construction. `write_start_ns` and `done_ns` surround synchronous write or queue submission. `sink_ns` follows a complete eight-byte read. The queue can deliver before the producer records `done_ns`. Lock wait/hold columns cover the two state-lock sections only. CPU columns are thread time since receive return. The trace buffer holds 65,536 samples and flushes on orderly shutdown. After the timed edges the source suppresses a release with the watchdog on, records whether an unsolicited correction arrived, and restores all-up before exit. A failed block retains its daemon log and any partial traces.

The opt-in daemon flag `--hid-queue 64` puts device writes on a single writer thread. On saturation the newest waiting full state is replaced. Intermediate taps can disappear. On shutdown the daemon reports replacement and failed-write counts. A disconnected sink cannot confirm delivery. The inherited-FD host fixture requires a fresh connection after peer failure. Cross-stream sequence reconciliation and admission control are independent work. The measured software-renderer arm exercises host CPU contention without a guest, hardware encoder or network hop. The suite stops its own renderer after the last block.

## Renderer resource accounting

The [renderer counter run](../results_rtos/renderer-resources/runs.json) repeats the host handoff suite with matching before/after Blender process counters. Each render window covers a complete benchmark invocation, including startup and the suppressed-release observation. The inner keyboard timestamps cover a shorter interval. Reproduce with the same suite command above in a fresh output directory. From the repository root, summarize the archived resource windows with:

```python
import json
from pathlib import Path

data = json.loads(Path("results_rtos/renderer-resources/runs.json").read_text())
windows = [b for b in data["blocks"].values() if "renderer_before" in b]
seconds = sum((b["renderer_after"]["stamp_ns"] - b["renderer_before"]["stamp_ns"]) / 1e9
              for b in windows)
cpu = sum(b["renderer_cpu_ticks"] for b in windows) / data["clock_ticks_per_s"]
peak_gib = max(b["renderer_after"]["lifetime_peak_rss_kib"] for b in windows) / 2**20
print(f"{seconds:.3f} wall s, {cpu:.2f} CPU s, {cpu/seconds:.2f} cores, {peak_gib:.2f} GiB peak RSS")
```

The **1080p60 hardware profile** in report §3.2 is a different workload. On the accelerated render host, compare idle, Sponza viewport only, and Sponza plus capture/NVENC at matched scene, camera replay, resolution and clocks. For each block collect renderer and FFmpeg process CPU separately, sender and receiver counts and bytes, and decoded throughput. On the assigned NVIDIA device, run `nvidia-smi dmon -i 0 -s umt -d 1 -c 60` during each 60-second block. Preserve unsupported counters as missing. Record baseline and loaded framebuffer memory, SM, encoder and PCIe samples. Device-level samples include other work on that device. FFmpeg's periodic progress output can identify encoder/output backlogs. These external counters require no game hooks. Per-picture graphics and encoder service times remain open when only aggregate counters are available. [NVIDIA counter definitions](https://docs.nvidia.com/deploy/nvidia-smi/index.html#device-monitoring) · [FFmpeg progress output](https://ffmpeg.org/ffmpeg.html)

## Laptop B — run the guest and daemon

Use the branch's patched QEMU 8.2.0 and rebuild the daemon on B using the dependencies in [INSTALL.md](../INSTALL.md). The repository includes an old build directory with machine-specific paths, so use a fresh build directory. Use a dedicated test VM with an idle keyboard. Run the UDP session on your LAN or a private peer VPN. The UDP receiver accepts raw keyboard events. Keep it off the public interface.

On B, from the checkout, run in separate terminals:

```bash
# Terminal 1. Set QEMU_BIN and IMG to the patched binary and test image.
QK_ACK_PORT=4447 FAST_POLL=off scripts/run_qemu.sh
```

```bash
# Terminal 2. Replace SERVER_PRIVATE_IP with B's LAN or VPN address.
cmake -S daemon -B /tmp/quickeys-rtos-build -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/quickeys-rtos-build -j
/tmp/quickeys-rtos-build/daemon --udp-edges SERVER_PRIVATE_IP:4444 \
  --hid-socket "${HID_SOCK:-${XDG_RUNTIME_DIR:-/tmp}/hidra.kbd}" \
  --watchdog-ms 0 --stuck-ms 0
```

Inside the guest, copy in `scripts/guest_key_ack.c`, compile it and identify the USB keyboard's evdev node. The observer consumes test events and returns one byte per edge on ttyS1.

```bash
cc -O2 -Wall -o guest_key_ack guest_key_ack.c
cat /proc/bus/input/devices
sudo ./guest_key_ack /dev/input/eventN /dev/ttyS1
```

Replace `eventN` with the USB keyboard's event node. Keep the guest observer running. The QEMU ACK socket on B listens only on loopback.

## Render-server workload

Three processes own distinct parts of the experiment. On **A**, a focused window or replay sends camera edges, and a decoder shows return video. On **B's host**, the QuicKeys daemon drives the patched USB keyboard. In **B's graphics-enabled Linux guest**, Blender runs the Sponza viewport, FFmpeg captures its dedicated X11 display, and a separate evdev reader confirms timing trials. The evdev reader does not grab the keyboard. Only use test machines on a private LAN/VPN.

**GPU prerequisite.** The default launcher is an input-only VM. Use an already configured KVM guest with GPU acceleration and an encoder visible inside the guest. An existing VFIO assignment can be passed as `GPU_PCI=0000:BB:DD.F GUEST_CPUS=4 GUEST_RAM_MB=8192` to the launcher. Substitute the real assigned graphics function. If your VM requires a particular machine type, firmware or extra PCI functions, keep its working GPU configuration and add QuicKeys' patched keyboard, chardev and guest ACK serial port from `scripts/run_qemu.sh`. Verify the GPU driving the guest X11 screen is the one intended for this experiment. A cloud GPU VM without control of its virtual keyboard can validate rendering only and belongs in a separate deployment cohort.

**Start the scene inside B's guest.** Use Blender 5.0.x and an X11 session set to 1920×1080. Fetching the pinned original also retrieves its attribution metadata. The glTF, buffer and textures stay outside the checkout.

```bash
python3 renderer/fetch_sponza.py "$HOME/quickeys-assets/Sponza"
blender --factory-startup -W --python-exit-code 1 \
  --python renderer/sponza_view.py -- "$HOME/quickeys-assets/Sponza/glTF/Sponza.gltf"
```

The initial view is down the atrium. WASD moves, Q/E turns and R resets the pose. The point light moves continuously. Keep this window focused in the guest. From another terminal in the same guest X11 session, send the display to A. Set `DISPLAY` to the dedicated guest screen. Physical scanout and game-frame instrumentation are outside this protocol.

```bash
# B guest; substitute A's reachable private IPv4 address.
VIDEO_KBPS=12000 VIDEO_PORT=5004 renderer/stream_x11.sh CLIENT_PRIVATE_IP
```

On A, start the decoder and the keyboard client from separate terminals. Place the keyboard window next to the video and keep it focused. The camera client handles only the listed movement/reset keys and sends releases when focus leaves.

```bash
# A: lower the decoder queueing delay; tune the receive buffer only between matched blocks.
ffplay -loglevel info -flags low_delay -framedrop -probesize 65536 -analyzeduration 100000 \
  -window_title "QuicKeys Sponza" 'udp://0.0.0.0:5004?fifo_size=4096&overrun_nonfatal=1'
# A: live camera control. Close this producer before starting a replay or timing trial.
python3 client/camera_keys.py --peer SERVER_PRIVATE_IP --csv live.csv
# A: repeat a fixed reset / hold / strafe / turn route, then exit.
python3 client/camera_keys.py --peer SERVER_PRIVATE_IP --replay --csv route-01.csv
```

The reference stream uses H.264/NVENC without lookahead or B-frames over MPEG-TS/UDP. Inspect the sender log for the actual encoder, input dimensions and speed. Record bitrate and on-wire traffic separately. `ENCODER=libx264` selects an explicit CPU-encode control. For 720p change the **guest display resolution** and `CAPTURE_SIZE=1280x720` together; changing capture size alone crops the display. For a bitrate-only comparison use `VIDEO_KBPS=6000` without changing the resolution. The fixed-rate sender has no congestion controller; start below measured sustainable bandwidth and run lower-rate profiles separately.

For a hybrid camera run, install the project's client dependencies and use `--snapshot-hz 60 --ca CA.pem --server-name CERT_DNS_NAME` on the **same** camera client. Configure the msquic daemon with a test certificate/key for that name and trust its issuing CA on A. QUIC snapshots use UDP/4445; UDP edges use /4444. Do not use the repository's shared example private key as a peer identity. A stopped or lost edge can leave a held direction in the edge-only arm. Reset guest state between failed blocks. The current daemon still lacks cross-stream sequence reconciliation; record spurious/reversed transitions.

## WAN placement and block protocol

1. Keep the patched render host B fixed for LAN and WAN. First use the laptop as A on the LAN. For the WAN arm use only the existing Linux `g5.xlarge` in `us-east-1` as the scripted client A. Verify private connectivity to B, use the SSH ACK tunnel and timing command below on the G5, and send B's video stream to the G5's private address. A headless diagnostic receiver can use `ffmpeg -nostdin -i 'udp://0.0.0.0:5004?fifo_size=4096&overrun_nonfatal=1' -an -f null -`. Record host roles, endpoint region and input direction. For the complementary cloud-renderer use case, the same G5 can run the native Sponza workload and stream video back to the laptop in a separate block. A native-renderer workload needs its own input observation point if the patched guest path is unavailable.
2. Before each route block record access type, link speed, endpoint region, VPN direct/relay status, power state, GPU/encoder, display mode and UTC time. Run 60 seconds of baseline RTT probes, then short directional throughput probes. End the throughput probes before timed input. Collect low-rate RTT during streaming. Record loss bursts, reordering, and receive-buffer overflows when observable; ICMP loss is a probe-specific result.
3. Run the fixed camera replay and verify visible motion in the decoded stream. Then stop the camera producer. Keep Blender and the video sender active, run the existing A-key timing client below, and let the guest evdev probe observe the same A-key the viewport receives. The moving light maintains a repeatable render load between taps. Never run the independent snapshot generator during an A-key timing block.
4. On each route use at least five paired 8/1 ms blocks, balancing AB/BA order over two time windows with matched seeds and 500 taps per workload per arm. Include an input-only vs renderer-plus-stream pair at fixed 1 ms. Retain aborted blocks, count unconfirmed events and summarize paired block-level changes. Report receiver-side stalls and decoded throughput separately. To profile delivery without guessing from sender FPS, substitute an FFmpeg decoder for FFplay in a matched diagnostic run and timestamp decoded output on A; keep the live-view arm for visual task completion. Avoid running two receivers against the same UDP port.
5. Primary latency is **A UDP send to A guest-confirmation receipt**. To isolate host scheduling, run a matched B-local keyboard probe with the renderer and stream active. Its B-local send-to-ACK measures the host chain plus local UDP/return overhead. Actual one-way measurements require synchronized clocks with quantified uncertainty. Do not use half of application RTT as one-way latency.

Repeat the same regional route in quiet and busy time windows. Report per-block maxima and censored timeouts alongside p95/p99, loaded RTT and burst loss. Keep a contemporaneous trace of low-rate path probes. Replay measured delay and outage durations on the LAN for repeatable stress, labeling those runs as emulation. A longer observed delay can falsify a claimed hard bound at the matching endpoint. The largest finite observation is a lower bound on the unknown worst case. Close the measurement window and stop the existing instance after exporting the logs.

## Laptop A — time guest-confirmed keyboard delivery

Open an SSH tunnel to B for the return traffic. A sends the forward traffic as UDP directly to B's private address. If using an overlay, record whether its route is direct or relayed.

```bash
# Terminal 1 on A. Substitute the SSH login and B's reachable private address.
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:5447:127.0.0.1:4447 USER@SERVER_PRIVATE_IP
```

```bash
# Terminal 2 on A. Use a new CSV path for each block.
python3 scripts/bench_guest_keys.py --peer SERVER_PRIVATE_IP --udp-port 4444 \
  --ack-port 5447 --pairs 500 --seed 714 --timeout 5 --csv lan-off-01.csv
```

For the paired measurement reboot B's test VM with `FAST_POLL=on` and restart the guest probe. Restart the daemon if its socket connection belonged to the old VM. Use the same workload seed within each pair and a fresh seed across pairs. Start a fresh guest probe for each invocation. After a failed run, release the test key and reset the probe and keyboard state before repeating. Keep the failed CSV. The program records initiated but unconfirmed transitions, exits nonzero on a timeout, wrong edge or closed return stream, and stops that block. An unconfirmed edge might have been delayed on either path. Count observed, unconfirmed and unsent planned trials separately; do not pool an interrupted block as a completed one.

The CSV's `ack_ns - send_ns` uses only A's monotonic clock and includes the SSH return trip. The existing benchmark is closed-loop between taps, with genuinely back-to-back transitions within each burst. Add an open-loop, sequence-tagged generator before making sustained-load or random-loss claims. Do not run an unrelated empty snapshot sender alongside the scripted A-key workload; it can release the test key and invalidate the result.

In `--peer` mode plain UDP edges intentionally omit A's timestamp, so the daemon's age filter cannot reject edges based on unrelated clock epochs. Its legacy receive-delay field becomes zero for these packets and cannot measure network latency. To test a cross-host age filter or report **one-way** delay, instrument synchronized send and receive clocks, document the clock correction sign and error, and timestamp guest delivery independently. For example, if B's clock leads A's by an estimated offset θ, the corrected A-to-B delay is B_receive − A_send − θ. With a 3 ms uncertainty, an estimate of 49 ms against a 50 ms deadline is indeterminate. Keep the single-clock ACK result when synchronization is poor. Do not halve the SSH-assisted application round trip.

## Measure 1080p60 and distinguish a path interruption from a late sender

The archived [1080p local controls and probe logs](../results_rtos/sponza-1080-control/) include draw timestamps, the software encoder/decoder control, and both ends of the loopback probe. To reproduce the loopback summary from the published data:

```bash
python3 scripts/wan_gaps.py analyze --hz 60 \
  --sender results_rtos/sponza-1080-control/probe-send.csv.gz \
  --receiver results_rtos/sponza-1080-control/probe-recv.csv.gz --out /tmp/qk-loopback-gaps.csv
```

**Primary placement.** On the local workstation, run `bash renderer/bench_g5_view.sh --local` from a graphical desktop terminal. This opens the pinned Sponza scene, selects NVIDIA for Blender, verifies the renderer reported by Blender, and requires that process’s X11/XWayland window to measure exactly 1920×1080. The launcher creates trial-only preferences with the startup splash disabled and saves `preview.jpg` after warmup. Inspect the preview for overlays and camera framing. Keep the window visible and unobscured through warmup and capture. No sudo or cloud X server is needed. The local result JSON and video stay in the printed trial directory. The workstation has a Ryzen 7 9800X3D and a PCI-visible GeForce RTX 5070 Ti. The first completed workstation run confirmed both remote W holds and releases. Its 4K source window and visible splash disqualify it as a clean 1080p viewport trial. See report §6.3.

Use the G5 as the remote timing client. Input-direction probes go **G5 → workstation** and video-direction probes go **workstation → G5**. Use a reachable private route between them. First run the native local media control; add the guest observer for guest-confirmed keyboard trials. For WAN streaming from the workstation target the G5’s private address and use the benchmark window ID for `QK_CAPTURE_WINDOW` while Blender is running. Omit `QK_LOCAL_TS` for network output.

### Verify keyboard input against the actual camera pose

Run the following from a terminal on the render workstation. Set `QK_CAMERA_SSH` to the existing G5 SSH destination and `QK_CAMERA_IDENTITY` to the local SSH identity file. The launcher uses the existing authenticated SSH connection method and runs the Python simulator on the G5. No Blender or X server is required there. The workstation needs a C++17 compiler and Boost headers to build the UDP daemon, or a compatible executable specified in `QK_CAMERA_DAEMON`.

```bash
QK_CAMERA_SSH="ubuntu@G5_HOST" QK_CAMERA_IDENTITY="/path/to/identity.pem" \
  bash renderer/bench_g5_view.sh --local
```

The default run follows 28 alternating W/S holds over 56 seconds of a 60-second capture. Use two otherwise identical runs with `QK_DROP_EVERY=0` (baseline) and `QK_DROP_EVERY=4` (withhold seven primary releases). Each hold lasts 1.8 s, with a duplicate release at 1.92 s and reversal at 2.0 s. Source deadlines are absolute, so the next movement never waits for a pose ACK. A withheld edge stays in the intention log. Timestamps travel as opaque packet tags and are joined to daemon receipts. A sent tag missing at the daemon stays in the loss count. The retry is a controlled redundant edge. Snapshot repair and the watchdog are disabled. The SSH-forwarded run sends UDP only on the workstation; set `QK_CAMERA_PEER` for the direct UDP WAN experiment.

Inspect `motion-summary.json` for signed motion, verified stops, unintended travel, receiver gaps, CPU demand and scheduling policy. The clean and injected blocks keep the same retry schedule. For direct WAN omissions, the receiver has no timestamp for the suppressed packet. The analyzer leaves intention-to-stop blank there. For SSH forwarding, the clock starts at the workstation relay's observation. Check `motion_block_within_capture_process` in `summary.json` and inspect `preview.jpg`. FFmpeg CPU per picture is an aggregate over threads, including setup. It cannot give the worst CPU cost or the graphics/encoder device service of a frame.

**Returning the video to the G5.** The native hardware control sends all video to a local file. Its [paired results](../results_rtos/continuous-motion/native-gpu.json) cover Blender, X11 capture, conversion, NVENC and muxing. For a bidirectional run set `QK_VIDEO_SSH` to the existing G5 login and `QK_CAMERA_SSH` to that same login. The video uses a separate SSH/TCP connection. The G5 needs Python 3 and FFmpeg. Its headless decoder emits a PTS record for each decoded picture; it needs no X server, GPU decoder or inbound UDP port. Both the local archive and the decoder receive identical MPEG-TS bytes from one encoding pass. Backpressure on the video socket can slow the sender. The standalone private-UDP return experiment described above is a separate transport comparison.

```bash
export QK_CAMERA_SSH="ubuntu@G5_HOST" QK_CAMERA_IDENTITY="/path/to/identity.pem"
export QK_VIDEO_SSH="$QK_CAMERA_SSH"
for loss in 0 4; do
  QK_MOTION=1 QK_DROP_EVERY="$loss" bash renderer/bench_g5_view.sh --local || break
done
```

A completed streaming run records `receiver_count_matches` and `receiver_pts_match` in `summary.json`. The G5 timestamps each decoded picture record on its monotonic clock in `g5-decode.jsonl`. Inspect startup, the maximum interpicture gap, `gaps_over_two_periods` and first-picture-relative lateness, alongside input misses, stop time and unintended travel. Preserve SSH/decode errors. Application-observed gaps include transport, decoder and observer scheduling. Source-to-picture delay additionally needs a validated match from the key to the first affected picture. The headless endpoint excludes display.

**Resuming a matrix.** Run `python3 scripts/run_wan_matrix.py MATRIX_DIR ubuntu@G5_HOST /path/to/identity.pem --input-cpu A --decode-cpu B` from the checkout with the same G5, directory and CPU IDs as the first invocation. The runner recognizes both the original shell logs and its own attempts. It retains completed negative motion observations, runs the remaining conditions, and preserves incomplete attempts under separate log names. The first clean WAN input block is archived with its original score and a dispatch-aligned analysis in [the trial record](../results_rtos/continuous-motion/wan-return-off-clean.json.gz).

The [six-condition WAN results](../results_rtos/wan-matrix/) include rescored camera stops, per-key lower bounds and the G5 picture observations. Reproduce from the original logs and referenced trial directories with `python3 scripts/analyze_wan_matrix.py MATRIX_DIR OUTPUT_DIR`. Report §6.8 compares the deadline and continuity outcomes.

**Scheduler comparison.** Keep the same G5 input path, camera script, encoder, bitrate and clean/loss settings. First compare return off vs on under the inherited scheduler. With return on, compare shared vs disjoint CPU sets for the G5 simulator and decoder. `QK_G5_INPUT_CPUS` and `QK_G5_VIDEO_CPUS` accept Linux CPU lists from the G5's allowed mask (inspect `taskset -pc $$` on the G5). Leave them unset for the normal baseline. Check `motion-source.json` and `return_video.receiver_cpus` for effective placement. CPU affinity alone provides no execution-time reservation. Repeat in alternating order over matched time windows; SSH encryption and kernel work also consume CPU.

Use `python3 scripts/video_demand.py RUN_DIR/viewport.ts --mbit 12 20 100` to replay the transport demand on hypothetical constant-goodput FIFO links. It uses recorded PTS as job releases and attributes TS bytes to pictures by file offset. [Transport demand and paced local decoder traces](../results_rtos/continuous-motion/) accompany report §6.7. The local decoder replay uses a local process in place of SSH; it measures no WAN service.

For the optional split, `QK_WRITER_NICE=5` starts the existing 64-report queue and changes only the writer thread's nice value. Verify its per-thread policy, nice value and queue replacement/failure counts. Omit the variable for the direct baseline. To reproduce a background arm, set `QK_MOTION=1 QK_CHECK_UDP_PEER=127.0.0.1`, `QK_DROP_EVERY`, `QK_CAMERA_DAEMON`, and `QK_CAMERA_CHECK_OUT` for the background Blender command below. Run `python3 scripts/motion_analysis.py RUN_DIR` to regenerate the summary. The [continuous-control records](../results_rtos/continuous-motion/) contain matched direct runs and the separate queued-writer run.

In the original short diagnostic (`QK_MOTION=0`), the G5 sends two serialized W press/hold/release trials, holding 250 and 650 ms after receiving movement confirmation. By default the command crosses SSH, a workstation relay sends a UDP edge to the real QuicKeys daemon on loopback, and its eight-byte HID report enters an adapter private to this Blender instance. The adapter asks Blender to generate a W press/release in its own window. The ordinary camera handler handles the event. Keep this window visible and leave the movement keys untouched for the trial. This application adapter bypasses QEMU USB and the guest OS.

A press passes when the camera position advances along its viewing direction. A release passes when W left the held set, the hold advanced across multiple timer ticks and the camera remained stationary for two consecutive timer ticks. The G5 records command-to-pose-confirmation round trips on its own monotonic clock. The workstation also records HID-read, key-handler, and confirmed-pose timestamps on one clock. Polling for the next camera tick, confirming two steady ticks, relay polling, and the SSH return path all contribute. This endpoint measures the camera transform, before video presentation.

For a **direct UDP forward path**, also set `QK_CAMERA_PEER` to the workstation's private IPv4 address reachable from the G5 over the peer link, with `QK_CAMERA_PORT=4444` or another available private UDP port. The G5 then sends the UDP edge itself and uses SSH for control and pose acknowledgments. Keep direct and SSH-forwarded results separate. For a same-host control set `QK_CAMERA_CHECK=1` and omit `QK_CAMERA_SSH`. The initial trials use one producer, one outstanding edge, and disable snapshots and the watchdog. An omitted release remains unconfirmed.

The [background control traces](../results_rtos/camera-control/) include both working paths and the trial with an omitted release. The terminal prints the four observations. The G5 retains `qk-camera-*/trial.jsonl` and the workstation retains `pose.jsonl`, `camera-worker.csv` and `camera-result.json` or `camera-failure.json` in the printed output directory. A failed video run and a passed camera trial can coexist; inspect both outputs. For an independent background control, set `QK_CAMERA_DAEMON` and `QK_CAMERA_CHECK_OUT` to an executable and a new output directory, then run `blender -b --factory-startup --python-exit-code 1 --python renderer/check_camera_trial.py -- /path/to/Sponza.gltf`. This uses the real scene, controller and UDP daemon, and a manually driven event loop. Setting `QK_CHECK_OMIT_RELEASE=1` deliberately removes the release from that event loop and should fail.

**Optional cloud-renderer comparison.** On a headless single-GPU Ubuntu G5, run `bash renderer/bench_g5_view.sh --headless` via SSH. This mode uses passwordless sudo to install missing benchmark utilities, starts a cookie-authenticated temporary NVIDIA Xorg display at 1920×1080, and stops it after the trial. The existing NVIDIA installation must include its Xorg display driver. The command prints the Xorg log directory as well as the trial directory. It leaves the EC2 instance running.

On an existing dedicated, NVIDIA-accelerated 1920×1080 X11 display, run `DISPLAY=:0 bash renderer/bench_g5_view.sh` from the checkout for the G5-only measurement. It verifies the display and scene, warms up the moving-light viewport, times a 3,600-picture NVENC capture to a local MPEG-TS file, and verifies the output by decoding it. The JSON printed to the terminal gives achieved output pictures/s including sender startup. The GPU log, video and detailed timestamps stay in the printed trial directory. A WAN receiver and a count of unique scene redraws are separate measurements.

For this optional comparison use the existing US-East G5 as the **render server** for the graphics trial and the laptop as the receiver. Record this direction separately from earlier plans that kept the render server on the LAN. Use a private route between the endpoints. Keep the regional hardware workload and profile fixed for a location comparison.

1. Start a dedicated 1920×1080 accelerated X11 session on the G5. Verify the display dimensions with `xdpyinfo`, GPU renderer with `glxinfo -B`, and encoder activity with `nvidia-smi dmon -s umt`. Start the pinned Sponza scene using the Blender command in this runbook. Warm up until the textured viewport and moving light are visible. Record the driver, Blender version, route, resolution, and warmup time. A virtual screen using software GL is a separate cohort.
2. Start the decoder on the laptop before starting the stream. For the diagnostic block, FFmpeg can decode to a null sink and write progress with `-stats_period 1 -progress laptop.progress`. Record local monotonic start/end times, decoded picture count and gaps between receiver observations. An idle live UDP input can keep a decoder waiting after the sender stops; end the receiver after the scheduled block plus a declared drain interval. Use a separate matched block for FFplay viewing.
3. On the G5 run `CAPTURE_SIZE=1920x1080 VIDEO_KBPS=12000 QK_FRAMES=3600 QK_PROGRESS=g5.progress bash renderer/stream_x11.sh LAPTOP_PRIVATE_IP` with the guest display selected. Record monotonic elapsed time and the final sender count. Count divided by elapsed time gives achieved output pictures/s; 3,600 slots is a nominal 60 s block. Compare with receiver count and elapsed time, encoder utilization, route probes, and whether the fixed camera replay completes. FFmpeg output can repeat a captured picture. A 60 Hz stream does not certify 60 distinct 3D updates.
4. For an independent offscreen draw control, run the same Blender scripts using `QK_DRAW_OUT=/tmp/qk-draw QK_DRAWS=3 blender -b --factory-startup --python-exit-code 1 --python renderer/sponza_view.py --python renderer/measure_sponza.py -- /path/to/Sponza.gltf`. The output directory must be new. First and subsequent jobs are retained separately. `QK_SAVE_FIRST=/tmp/qk-first.png` optionally saves one picture outside its measured interval. To reproduce the static software media control run `python3 renderer/measure_static_media.py /tmp/qk-first.png --out /tmp/qk-static`. These controls do not need game instrumentation.

**One-way freshness probe.** Use a new UUID per direction per block, shared between the two commands. Start the receiver first. For workstation-to-G5 traffic (the primary video direction; reverse it for input):

```bash
# G5, on its private interface
python3 scripts/wan_gaps.py receive --bind G5_PRIVATE_IP --peer LAPTOP_PRIVATE_IP \
    --session BLOCK_UUID --duration 75 --out east-up-recv.csv
# Laptop, after the receiver is ready
python3 scripts/wan_gaps.py send --peer G5_PRIVATE_IP --session BLOCK_UUID \
    --hz 60 --count 3600 --out east-up-send.csv
# After bringing the small receiver log next to the sender log
python3 scripts/wan_gaps.py analyze --sender east-up-send.csv --receiver east-up-recv.csv \
    --hz 60 --out east-up-gaps.csv
```

On the G5 alone, omit `--sender` to estimate completed uplink gaps from the sender timestamps carried in the probes. Total attempts and trailing losses then remain unknown. For G5-to-laptop, exchange the sender and receiver roles and use a new UUID, filenames and port (e.g. `--port 5451` on both endpoints). The receiver only accepts the configured source IP and session. For longer or delayed starts extend the receiver duration so it covers startup, all sends and the drain interval. Run unloaded and streaming blocks across multiple time windows. Collect both endpoint logs. Sequence gaps count as missing **at recovery**; packets arriving later are separately counted. A trailing gap is right-censored. An empty receiver log has no completed gap and must remain in the results. See the report for the sender-corrected interruption formula.

**Region changes.** Keep the first G5 and persistent EBS data in us-east-1. To test another region sequentially, re-fetch branch code and the pinned public scene there, or copy an EBS-backed AMI if reproducing the installed environment matters. Save private assets and irreplaceable traces to persistent storage before stopping. The small endpoint logs are enough for the interruption analysis. Moving a stopped instance between regions is a separate launch and data-placement operation. [EC2 stop/start](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/Stop_Start.html) · [Cross-region AMI copying and charges](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/CopyingAMIs.html)

## Reproduce the published local table

The compressed CSV contains 6,400 acknowledged transitions from eight completed TCG runs. The original pre-fix trial timed out on its first press and has no latency sample. Group the rows by configuration (drop the trailing `-a` or `-b` from `run`) and `mode`. Compute milliseconds as `(ack_ns - send_ns) / 1e6`, sort, and select nearest rank `ceil(p*n)` using 1-based indices. The separate `daemon_receive_elapsed_ms` column came from the same-host daemon logs and is available for attributing outliers.
