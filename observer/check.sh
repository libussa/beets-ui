#!/usr/bin/env bash
# Run from the repository root, offline. Each part gets its own container and
# directories, so they run together. Keep the synthetic feeds for inspection.
set -euo pipefail
umask 077
mkdir -p .bench

check() {
    local dest
    dest=$(mktemp -d "$PWD/.bench/observer.XXXXXX")
    mkdir "$dest"/{config,music,downloads}
    if docker run --rm --network none --user "$(id -u):$(id -g)" -e BEETSDIR=/config -e PYTHONPATH=/proof \
        -v "$dest/config:/config" -v "$dest/music:/music" -v "$dest/downloads:/downloads" \
        -v "$PWD/proof:/proof:ro" -v "$PWD/observer:/observer:ro" --entrypoint /lsiopy/bin/python \
        lscr.io/linuxserver/beets@sha256:83cc57e302570cfb5d4ec88172e9b1d92f8b4972ef22ed2ef3b1ba540e710363 \
        "/observer/$1" "${@:2}" >"$dest/check.log" 2>&1; then
        echo "Passed: $*. Feed in $dest/config/inbox"
    else
        echo "FAILED: $*. Private log in $dest/check.log"
        return 1
    fi
}

pids=()
check check.py & pids+=($!)
for part in requests changes crashes restarts plugins retries as_is automatic discs layouts library scan repair refresh delete replace missed pause; do
    check worker_check.py "$part" & pids+=($!)
done
status=0
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit $status
