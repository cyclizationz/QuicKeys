# QuicKeys guest response and two-laptop experiment

[Read the four-page English report](keyboard-response-rt.pdf) · [LaTeX source](keyboard-response-rt.tex) · [Per-edge measurements](../results_rtos/guest-auxtimes.csv.gz)

The measured loopback burst p95 was 13.427 ms with an 8 ms endpoint and 1.624 ms with a 1 ms endpoint. Both tests required a Linux guest to confirm each press and release. The procedure below measures the same boundary across two laptops. No two-laptop or game-frame results have been collected.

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

## Laptop A — send and time the test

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

## What to measure

| Stage | Controlled comparison | Evidence to retain |
|---|---|---|
| Wired LAN | Corrected 8 vs 1 ms, no snapshots or encoder, at least five paired blocks | Client CSV, guest endpoint interval, KVM version, boot ID, route, link speed and time window |
| Wi-Fi then WAN | Repeat the paired test per route and time window | Per-block p50/p95/p99/max, expected and unconfirmed counts, concurrent link traffic, RTT distribution and direct/relay status |
| Host contention | Hold route and poll interval fixed, add a reproducible encoder load, vary CPU affinity | Per-thread CPU time and runnable delays, encoder settings, vCPU placement, frame rate |
| Hybrid recovery (instrumentation extension) | Generate UDP edges and 60/120 Hz snapshots from the same key-state source, inject a lost key-up | Sequence IDs, intended and received edges, first repairing snapshot, guest release, false releases, on-wire input bytes and CPU |
| Game frame or visible response (instrumentation extension) | Record game input-sampling times and consumed edge IDs, or film physical input and screen response together | First consuming frame, frame misses vs residual slack, event handling vs state sampling, camera uncertainty |

The CSV's `ack_ns - send_ns` uses only A's monotonic clock and includes the SSH return trip. The existing benchmark is closed-loop between taps, with genuinely back-to-back transitions within each burst. Add an open-loop, sequence-tagged generator before making sustained-load or random-loss claims. Do not run an unrelated empty snapshot sender alongside the scripted A-key workload; it can release the test key and invalidate the result.

In `--peer` mode plain UDP edges intentionally omit A's timestamp, so the daemon's age filter cannot reject edges based on unrelated clock epochs. Its legacy receive-delay field becomes zero for these packets and cannot measure network latency. To test a cross-host age filter or report **one-way** delay, instrument synchronized send and receive clocks, document the clock correction sign and error, and timestamp guest delivery independently. For example, if B's clock leads A's by an estimated offset θ, the corrected A-to-B delay is B_receive − A_send − θ. With a 3 ms uncertainty, an estimate of 49 ms against a 50 ms deadline is indeterminate. Keep the single-clock ACK result when synchronization is poor. Do not halve the SSH-assisted application round trip.

## Reproduce the published local table

The compressed CSV contains 6,400 acknowledged transitions from eight completed TCG runs. The original pre-fix trial timed out on its first press and has no latency sample. Group the rows by configuration (drop the trailing `-a` or `-b` from `run`) and `mode`. Compute milliseconds as `(ack_ns - send_ns) / 1e6`, sort, and select nearest rank `ceil(p*n)` using 1-based indices. The separate `daemon_receive_elapsed_ms` column came from the same-host daemon logs and is available for attributing outliers.
