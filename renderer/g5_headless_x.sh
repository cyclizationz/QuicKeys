#!/usr/bin/env bash
# Start one private NVIDIA X server for the benchmark on a single-GPU Ubuntu EC2 host.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
nvidia-smi -L
packages=()
for entry in xdpyinfo:x11-utils glxinfo:mesa-utils xauth:xauth blender:blender ffmpeg:ffmpeg ffprobe:ffmpeg; do
    if ! command -v "${entry%%:*}" >/dev/null; then packages+=("${entry#*:}"); fi
done
if [[ ! -x /usr/lib/xorg/Xorg ]]; then packages+=(xserver-xorg-core); fi
if (( ${#packages[@]} )); then
    echo "Installing Ubuntu benchmark prerequisites: ${packages[*]}"
    sudo -n apt-get update
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-remove "${packages[@]}"
fi

# Pin Xorg to the same GPU that was identified during preflight. Xorg wants decimal PCI IDs.
bus=$(nvidia-smi --query-gpu=pci.bus_id --format=csv,noheader)
if [[ ! "$bus" =~ ^([0-9A-Fa-f]+):([0-9A-Fa-f]+):([0-9A-Fa-f]+)\.([0-7])$ ]]; then
    echo "Expected one NVIDIA PCI address on this G5, got: $bus" >&2; exit 1
fi
domain=$((16#${BASH_REMATCH[1]})); pci_bus=$((16#${BASH_REMATCH[2]}))
slot=$((16#${BASH_REMATCH[3]})); func=$((16#${BASH_REMATCH[4]}))
bus_id="PCI:$pci_bus:$slot:$func"
if (( domain )); then bus_id="PCI:$pci_bus@$domain:$slot:$func"; fi
for num in {90..109}; do
    if [[ ! -e /tmp/.X11-unix/X$num && ! -e /tmp/.X$num-lock ]]; then break; fi
done
if [[ -e /tmp/.X11-unix/X$num || -e /tmp/.X$num-lock ]]; then echo "No free trial display" >&2; exit 1; fi
export DISPLAY=:$num
logs=$(mktemp -d "$HOME/qk1080-xorg.XXXXXXXX")
echo "Headless display $DISPLAY; Xorg log directory: $logs"
run=$(sudo -n mktemp -d /run/quickeys-xorg.XXXXXXXX)
unit="quickeys-xorg-${run##*.}"
started=0
cleanup_x() {
    if (( started )); then sudo -n systemctl stop "$unit.service" 2>/dev/null || true; fi
    if sudo -n test -f "$run/Xorg.log"; then sudo -n cat "$run/Xorg.log" > "$logs/Xorg.log"; fi
    sudo -n rm -f "$run/Xorg.log" "$run/Xorg.log.old" "$run/xorg.conf" "$run/auth"
    sudo -n rmdir "$run"
    rm -f "$logs/auth"
}
trap cleanup_x EXIT
export XAUTHORITY="$logs/auth"
touch "$XAUTHORITY"
cookie=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
printf 'add %s MIT-MAGIC-COOKIE-1 %s\n' "$DISPLAY" "$cookie" | xauth -q -f "$XAUTHORITY"
unset cookie
sudo -n install -m 600 "$XAUTHORITY" "$run/auth"
sudo -n tee "$run/xorg.conf" >/dev/null <<EOF
Section "ServerFlags"
    Option "AutoAddDevices" "false"
    Option "AutoAddGPU" "false"
EndSection
Section "Device"
    Identifier "G5"
    Driver "nvidia"
    BusID "$bus_id"
    Option "AllowEmptyInitialConfiguration" "true"
    Option "UseDisplayDevice" "None"
EndSection
Section "Screen"
    Identifier "Benchmark"
    Device "G5"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Virtual 1920 1080
    EndSubSection
EndSection
EOF
sudo -n systemd-run --quiet --collect --unit="$unit" --property=RuntimeMaxSec=1800 \
    /usr/lib/xorg/Xorg "$DISPLAY" -noreset -nolisten tcp -novtswitch -sharevts \
    -auth "$run/auth" -config "$run/xorg.conf" -logfile "$run/Xorg.log"
started=1
for ((attempt=0; attempt<60; attempt++)); do
    if xdpyinfo >/dev/null 2>&1; then
        bash renderer/bench_g5_view.sh
        exit 0
    fi
    sudo -n systemctl is-active --quiet "$unit.service" || break
    sleep 1
done
echo "Dedicated Xorg failed to become accessible. Check NVIDIA's Xorg driver module and the log below." >&2
sudo -n tail -50 "$run/Xorg.log" >&2 || sudo -n journalctl -u "$unit.service" -n 30 --no-pager >&2
exit 1
