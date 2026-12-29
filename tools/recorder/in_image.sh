#!/usr/bin/env bash
# Record what the server inside a published image makes of the made-up files, with this checkout's recorder and fixtures.
#
#   bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT [record.py's own arguments]
#
# The image is named by its digest, so that the same command always records the same server; OUT is a new or empty
# folder. The container has no network, a root it can't write to, memory for its /tmp, and two folders of this
# machine's: this checkout, read-only, and OUT. The exit code is record.py's (README.md), or Docker's own.
set -euo pipefail
LC_ALL=C   # [a-z] below is those 26 letters

refuse() {
  echo "Not recording: $1" >&2
  exit 2
}

[ $# -ge 2 ] && [ -n "$2" ] || refuse "say bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT"
image=$1 out=$2
shift 2
[[ "$out" == /* ]] || out=./$out   # one named - is a folder of that name, not cd's word for the one before
[[ "$image" =~ ^[a-z0-9][A-Za-z0-9._:/-]*@sha256:[0-9a-f]{64}$ ]] \
  || refuse "the image has to be named by its digest, as name@sha256:... (64 hex digits)."
repo=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
[[ "$repo$out" != *:* ]] || refuse "a folder's path has a colon in it, which Docker would take for the end of the path."
if [ -e "$out" ] && { [ ! -d "$out" ] || [ -n "$(ls -A -- "$out")" ]; }; then
  refuse "$out is there already and isn't an empty folder."
fi
mkdir -p -- "$out"   # here, not by Docker, which would make it as root
out=$(CDPATH='' cd -- "$out" && pwd -P)
[[ "$out" != *:* ]] || refuse "a folder's path has a colon in it, which Docker would take for the end of the path."

# the folders come last: of an option given twice, record.py takes the last
exec docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" --entrypoint python3 \
  -v "$repo:/repo:ro" -v "$out:/out" "$image" \
  -I -B /repo/tools/recorder/record.py "$@" --code /app --fixtures /repo/tests/fixtures --out /out
