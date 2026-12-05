# INSTALL.md — QuicKeys Setup (Ubuntu 22.04+)

## System Dependencies
```bash
sudo apt update
sudo apt install -y build-essential cmake ninja-build pkg-config git \
  libssl-dev libprotobuf-dev protobuf-compiler libboost-all-dev \
  python3-pip libglib2.0-dev libatomic1 libpixman-1-dev libslirp-dev\
  usbredirect libusbredirparser-dev libusbredirhost-dev libusb-1.0-0-dev \
  libsdl2-dev libsdl2-image-dev libepoxy-dev libgbm-dev libgtk-3-dev \
  libcap-ng-dev libepoxy-dev zlib1g-dev meson acpica-tools
```

## Build msquic (QUIC with TLS 1.3 via OpenSSL with Quic patch on Linux)
```bash
git clone https://github.com/microsoft/msquic.git
cd msquic
git submodule update --init --recursive
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DQUIC_TLS_LIB=quictls -DQUIC_BUILD_SHARED=ON
cmake --build build
sudo cmake --install build
```

## (Alternative) Build msquic with system OpenSSL

```bash
sudo apt install -y libssl-dev
git clone https://github.com/microsoft/msquic.git
cd msquic && git submodule update --init --recursive
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
-DQUIC_TLS_LIB=openssl \
-DQUIC_USE_SYSTEM_LIBCRYPTO=ON \
-DQUIC_BUILD_SHARED=OFF
cmake --build build
sudo cmake --install build
```

## Generate protobuf stubs
```bash
cd daemon/proto
protoc --cpp_out=../include --python_out=../../client remoter.proto
```

## Build daemon
```bash
cd daemon
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
ln -sf build/daemon ../bin_daemon   # convenience link
```

## Build QEMU with USB-HID socket backend
```bash
git clone https://gitlab.com/qemu-project/qemu.git
cd qemu
git checkout v8.2.0
git apply /absolute/path/to/QuicKeys/qemu/0001-usb-hid-socket-backend.patch
mkdir build && cd build
../configure --target-list=x86_64-softmmu --enable-kvm --enable-usb-redir \
--extra-ldflags="-latomic"
make -j$(nproc)
ln -sf $(pwd)/qemu-system-x86_64 ~/bin/qemu-QuicKeys
```

## Python client (UDP edges + QUIC snapshots)
```bash
cd client
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Run
- Start QEMU to create the HID socket, then start the daemon in a second terminal:
```bash
scripts/run_qemu.sh
# Second terminal
scripts/run_daemon.sh
```
- Send edges (UDP) and snapshots (QUIC):
```bash
python client/client.py --target 127.0.0.1 --udp-port 4444 --script "apt ENTER"
python client/quic_snapshots.py --host 127.0.0.1 --port 4445 --hz 120
```

See `scripts/netem.sh` for loss/jitter emulation.

## Measure guest keyboard response

Use the matching patched QEMU binary. Run `FAST_POLL=off QK_ACK_PORT=4447 scripts/run_qemu.sh` for the stock endpoint interval, then repeat with `FAST_POLL=on` in a fresh VM. Start the daemon with `scripts/run_daemon.sh`. The QEMU launcher listens on loopback for an acknowledgment from the guest's second serial port.

Inside the Linux guest, compile `scripts/guest_key_ack.c` with `cc -O2 -Wall -o guest_key_ack guest_key_ack.c`. Find the QEMU **USB** keyboard's event entry in `/proc/bus/input/devices` and run `sudo ./guest_key_ack /dev/input/eventN /dev/ttyS1`, substituting the matching event number. Keep the guest keyboard idle during the test.

On the host run one test per guest probe:
```bash
python3 scripts/bench_guest_keys.py --ack-port 4447 --udp-port 4444 --csv off.csv
```
Use a fresh CSV filename for each run. The benchmark times each UDP send through the host daemon, QEMU and guest evdev, including the acknowledgment back to the host. It checks isolated transitions and back-to-back taps independently. A timeout or an unexpected edge fails the run. To measure just the QEMU and guest stages, use `--report-port PORT` with a QEMU keyboard chardev bound to that loopback TCP port.

A supervisor can pass a connected Unix stream endpoint to the daemon with `--hid-fd N` in place of `--hid-socket PATH`. Pair it with QEMU's `-chardev socket,id=hidkbd,fd=M,server=off` on the opposite endpoint. This mode requires the supervising process to pass the descriptors across exec and recreate the pair after a disconnect.

For guest-confirmed measurements across two machines, use the benchmark's `--peer` option on the sending laptop. For the distinct renderer/input/return-video experiment, see the [WAN matrix runner](scripts/run_wan_matrix.py) and the [recorded matrix](results_rtos/wan-matrix/).
