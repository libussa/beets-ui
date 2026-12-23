#!/usr/bin/env bash
# Run from the repository root, offline. Keep the synthetic feed for inspection.
set -euo pipefail
umask 077
mkdir -p .bench
dest=$(mktemp -d "$PWD/.bench/observer.XXXXXX")
mkdir "$dest"/{config,music,downloads}
echo "Private check log and reports in $dest"
docker run --rm --network none --user "$(id -u):$(id -g)" -e BEETSDIR=/config -e PYTHONPATH=/proof \
    -v "$dest/config:/config" -v "$dest/music:/music" -v "$dest/downloads:/downloads" \
    -v "$PWD/proof:/proof:ro" -v "$PWD/observer:/observer:ro" --entrypoint /lsiopy/bin/python \
    lscr.io/linuxserver/beets@sha256:83cc57e302570cfb5d4ec88172e9b1d92f8b4972ef22ed2ef3b1ba540e710363 \
    /observer/check.py >"$dest/check.log" 2>&1
echo "Passed. Feed in $dest/config/inbox"
