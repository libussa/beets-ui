#!/usr/bin/env bash
# Start from the repository root. Every run gets fresh working directories.
set -euo pipefail
umask 077
mkdir -p .bench
if [[ ! -e .bench/.gitignore ]]; then printf '*\n' > .bench/.gitignore; fi
mkdir -p .bench/proof
dest=$(mktemp -d "$PWD/.bench/proof/run.XXXXXX")
echo "Private output in $dest"
if [[ ${1:-} == replay ]]; then
    for mode in baseline session; do
        mkdir "$dest/$mode"
        cp -a --reflink=auto .bench/seed/{music,config} "$dest/$mode/"
        mounts=()
        if [[ $mode == session ]]; then mounts=(-v "$dest/baseline:/baseline:ro"); fi
        docker compose -f .bench/compose.yaml run --rm -T \
            -v "$dest/$mode/config:/config" -v "$dest/$mode/music:/music" \
            -v "$PWD/proof:/proof:ro" -v "$PWD/.bench/seed/fixtures.json:/fixtures.json:ro" \
            -v "$PWD/.bench/conductor/releases.json:/releases.json:ro" "${mounts[@]}" \
            --entrypoint /lsiopy/bin/python beet /proof/bench.py "$mode"
    done
else
    mkdir "$dest"/{config,music,downloads}
    docker run --rm --network none --user "$(id -u):$(id -g)" -e BEETSDIR=/config \
        -v "$dest/config:/config" -v "$dest/music:/music" \
        -v "$dest/downloads:/downloads" -v "$PWD/proof:/proof:ro" \
        --entrypoint /lsiopy/bin/python \
        lscr.io/linuxserver/beets@sha256:83cc57e302570cfb5d4ec88172e9b1d92f8b4972ef22ed2ef3b1ba540e710363 \
        /proof/synthetic.py
fi
