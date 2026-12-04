# QuicKeys (former working title "HIDra")

Robust, low-latency remote keyboard input via **USB-HID in QEMU**, using **UDP edges** + **QUIC snapshots (msquic)** and **protobuf**.

## Quick Start
See **INSTALL.md** for setup. TL;DR:
1) Build daemon (C++) with msquic & protobuf-lite.  
2) Build QEMU with the USB-HID socket patch.  
3) Run `scripts/run_qemu.sh` and `scripts/run_daemon.sh`.  
4) Drive input with `client/client.py` (UDP) and `client/quic_snapshots.py` (QUIC).


## Remote camera control and keyboard response

[English report (PDF)](docs/keyboard-response-rt.pdf) · [Sponza renderer and WAN runbook](docs/keyboard-response-rt.md) · [Per-edge traces](results_rtos/guest-auxtimes.csv.gz)
