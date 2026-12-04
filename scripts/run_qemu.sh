#!/usr/bin/env bash
set -euo pipefail

# Use the built QEMU from source by default, fallback to system QEMU
QEMU_BIN="${QEMU_BIN:-/home/tiehangz/_deps/qemu/build/qemu-system-x86_64}"
IMG="${IMG:-$HOME/vm/guest.img}"
# Use a user-writable path for the Unix socket (fallback to /tmp)
HID_SOCK="${HID_SOCK:-${XDG_RUNTIME_DIR:-/tmp}/hidra.kbd}"

# QEMU will LISTEN on this socket; the daemon will CONNECT.
rm -f "$HID_SOCK"

# Optional guest benchmark return channel on ttyS1.
ack_args=()
if [[ -n "${QK_ACK_PORT:-}" ]]; then
    ack_args=(-serial null
        -chardev "socket,id=keyack,host=127.0.0.1,port=$QK_ACK_PORT,server=on,wait=off,nodelay=on"
        -serial chardev:keyack)
fi

# Use only an already configured and assigned GPU on this optional path.
gpu_args=()
if [[ -n "${GPU_PCI:-}" ]]; then
    gpu_args=(-device "vfio-pci,host=$GPU_PCI")
fi

exec "$QEMU_BIN" \
    -m "${GUEST_RAM_MB:-4096}" \
    -smp "${GUEST_CPUS:-1}" \
    "${gpu_args[@]}" \
    "${ack_args[@]}" \
    -enable-kvm \
    -cpu host \
    -drive file="$IMG",if=virtio \
    -device qemu-xhci,id=xhci \
    -chardev socket,id=hidkbd,path="$HID_SOCK",server=on,wait=off \
    -device "usb-kbd,chardev=hidkbd,bus=xhci.0,fast-poll=${FAST_POLL:-on}" \
    -netdev user,id=n0 \
    -device virtio-net-pci,netdev=n0

