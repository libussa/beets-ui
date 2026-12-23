#!/usr/bin/env bash
# Check the plugins offline in the Beets image they are made for. Each part gets
# its own container and directories, so they run together. Name parts to run only
# those. The synthetic feeds stay in .bench for inspection.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
mkdir -p .bench
IMAGE=lscr.io/linuxserver/beets@sha256:83cc57e302570cfb5d4ec88172e9b1d92f8b4972ef22ed2ef3b1ba540e710363
PARTS=(inbox requests changes crashes restarts plugins retries as_is automatic discs layouts
    library scan repair refresh delete replace missed pause)

check() {
    local dest
    dest=$(mktemp -d "$PWD/.bench/checks.XXXXXX")
    mkdir "$dest"/{config,music,downloads}
    local command=(worker_check.py "$1")
    if [[ $1 == inbox ]]; then command=(inbox_check.py); fi
    if docker run --rm --network none --user "$(id -u):$(id -g)" \
        -e BEETSDIR=/config -e PYTHONPATH=/worker:/checks \
        -v "$dest/config:/config" -v "$dest/music:/music" -v "$dest/downloads:/downloads" \
        -v "$PWD/worker:/worker:ro" -v "$PWD/worker/checks:/checks:ro" \
        --entrypoint /lsiopy/bin/python "$IMAGE" "/checks/${command[0]}" "${command[@]:1}" >"$dest/check.log" 2>&1; then
        echo "Passed: $1. Feed in $dest/config/inbox"
    else
        echo "FAILED: $1. Log in $dest/check.log"
        return 1
    fi
}

if (($#)); then PARTS=("$@"); fi
pids=()
for part in "${PARTS[@]}"; do check "$part" & pids+=($!); done
status=0
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit $status
