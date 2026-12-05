#!/usr/bin/env bash
# Two return-off WAN blocks. The controller sends edges over SSH and state over QUIC.
set -euo pipefail
cd "$(dirname "$0")/.."
if (( $# != 2 )); then echo "Usage: bash renderer/run_snapshot_pair.sh ubuntu@CONTROLLER_IPV4 SSH_IDENTITY" >&2; exit 2; fi
export QK_CAMERA_SSH=$1 QK_CAMERA_IDENTITY=$2 QK_SNAPSHOT_HOST=${1#*@}
export QK_MOTION=1 QK_CAMERA_CHECK=1
unset QK_VIDEO_SSH QK_RETURN_SSH QK_RETURN_VIDEO QK_CAMERA_PEER QK_CAMERA_DAEMON QK_WRITER_NICE
ssh -o IdentitiesOnly=yes -o ConnectTimeout=8 -i "$2" "$1" 'set -eu
if [ ! -x "$HOME/.venvs/qk-snapshot/bin/python" ]; then python3 -m venv "$HOME/.venvs/qk-snapshot"; fi
"$HOME/.venvs/qk-snapshot/bin/python" -c "import aioquic; assert aioquic.__version__ == \"1.9.2\"" 2>/dev/null ||
    "$HOME/.venvs/qk-snapshot/bin/python" -m pip install aioquic==1.9.2
command -v openssl >/dev/null'
envdir="${XDG_CACHE_HOME:-$HOME/.cache}/quickeys-snapshot-venv"
if [[ ! -x "$envdir/bin/python" ]]; then python3 -m venv "$envdir"; fi
export QK_SNAPSHOT_PYTHON="$envdir/bin/python"
"$QK_SNAPSHOT_PYTHON" -c 'import aioquic; assert aioquic.__version__ == "1.9.2"' 2>/dev/null ||
    "$QK_SNAPSHOT_PYTHON" -m pip install aioquic==1.9.2
"$QK_SNAPSHOT_PYTHON" scripts/snapshot_trial.py --probe --host "$QK_SNAPSHOT_HOST" --ssh "$1" --identity "$2"
matrix=$(mktemp -d "$HOME/qk-wan-snapshot.XXXXXXXX")
echo "Snapshot pair logs: $matrix"
status=0
for drop in 0 4; do
    QK_DROP_EVERY="$drop" bash renderer/bench_g5_view.sh --local 2>&1 | tee "$matrix/drop-$drop.log" || status=1
done
echo "Snapshot pair logs: $matrix"
exit "$status"
