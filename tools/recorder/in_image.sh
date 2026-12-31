#!/usr/bin/env bash
# Record what the server inside a published image makes of the made-up files, with this checkout's recorder and fixtures.
#
#   bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT [record.py's own arguments]
#
# The image is named by its digest, so that the same command always records the same server; OUT is a new or empty
# folder, and so is OUT.inputs beside it, for the folders the start-up cases start on. The container has no network, a
# root it can't write to, memory for its /tmp, and three folders of this machine's: this checkout, read-only, OUT and
# OUT.inputs. The exit code is record.py's (README.md), or Docker's own.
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
# folder PATH: PATH made, where it is new or an empty folder, and resolved into $made
folder() {
  if [ -e "$1" ] && { [ ! -d "$1" ] || [ -n "$(ls -A -- "$1")" ]; }; then
    refuse "$1 is there already and isn't an empty folder."
  fi
  mkdir -p -- "$1"   # here, not by Docker, which would make it as root
  made=$(CDPATH='' cd -- "$1" && pwd -P)
  [[ "$made" != *:* ]] || refuse "a folder's path has a colon in it, which Docker would take for the end of the path."
}
folder "$out"
out=$made
folder "$out.inputs"   # (from the resolved path: beside the folder, however it was named)
inputs=$made

# the folders come last: of an option given twice, record.py takes the last
exec docker run --rm --network none --read-only --tmpfs /tmp --user "$(id -u):$(id -g)" --entrypoint python3 \
  -v "$repo:/repo:ro" -v "$out:/out" -v "$inputs:/out.inputs" "$image" \
  -I -B /repo/tools/recorder/record.py "$@" --code /app --fixtures /repo/tests/fixtures --out /out
