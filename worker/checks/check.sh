#!/usr/bin/env bash
# Build the package and check it offline in the Beets image it is made for. Each
# part gets its own container and directories, so they run together. Name parts to
# run only those. The synthetic feeds stay in .bench for inspection.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
PARTS=(package inbox requests changes crashes restarts plugins providers retries as_is automatic
    discs layouts library scan repair refresh delete replace missed pause watch)
if (($#)); then PARTS=("$@"); fi
IMAGE=$(sed -n 's/^FROM //p' worker/checks/Dockerfile)
mkdir -p .bench
BUILD=$(mktemp -d "$PWD/.bench/package.XXXXXX")
trap 'rm -r "$BUILD"' EXIT
uv build -q --wheel --out-dir "$BUILD/dist" worker
uv pip install -q --no-deps --python-version 3.12 --target "$BUILD/site" "$BUILD"/dist/*.whl
docker pull -q "$IMAGE" >/dev/null
export IMAGE BUILD

check() {
    local dest command
    dest=$(mktemp -d "$PWD/.bench/checks.XXXXXX")
    mkdir "$dest"/{config,music,downloads}
    case $1 in
        # Without an index, this fails unless the image has all it depends on.
        package) command=(--entrypoint /lsiopy/bin/pip "$IMAGE" install --no-index
            --dry-run "/build/dist/$(basename "$BUILD"/dist/*.whl)") ;;
        inbox) command=(--entrypoint /lsiopy/bin/python "$IMAGE" /checks/inbox_check.py) ;;
        *) command=(--entrypoint /lsiopy/bin/python "$IMAGE" /checks/worker_check.py "$1") ;;
    esac
    if docker run --rm --network none --user "$(id -u):$(id -g)" \
        -e BEETSDIR=/config -e PYTHONPATH=/build/site:/checks -e PYTHONDONTWRITEBYTECODE=1 \
        -v "$dest/config:/config" -v "$dest/music:/music" -v "$dest/downloads:/downloads" \
        -v "$BUILD:/build:ro" -v "$PWD/worker/checks:/checks:ro" \
        "${command[@]}" >"$dest/check.log" 2>&1; then
        echo "Passed: $1. Files in $dest"
    else
        echo "FAILED: $1. Files in $dest"
        tail -n 30 "$dest/check.log"
        return 1
    fi
}
export -f check
printf '%s\n' "${PARTS[@]}" | xargs -P "${JOBS:-20}" -I{} bash -c 'check {}'
