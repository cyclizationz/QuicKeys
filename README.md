# QuicKeys (former working title "HIDra")

Robust, low-latency remote keyboard input via **USB-HID in QEMU**, using **UDP edges** + **QUIC snapshots (msquic)** and **protobuf**.

## Quick Start
See **INSTALL.md** for setup. TL;DR:
1) Build daemon (C++) with msquic & protobuf-lite.  
2) Build QEMU with the USB-HID socket patch.  
3) Run `scripts/run_qemu.sh` and `scripts/run_daemon.sh`.  
4) Drive input with `client/client.py` (UDP) and `client/quic_snapshots.py` (QUIC).


## Remote camera control and keyboard response

The [six-condition WAN matrix](results_rtos/wan-matrix/) contains the G5 input, camera, and return-video measurements. The [matrix runner](scripts/run_wan_matrix.py) and [analysis script](scripts/analyze_wan_matrix.py) reproduce the experiment and its scores. The [guest control traces](results_rtos/guest-auxtimes.csv.gz) document the separate USB input experiment.
