#!/usr/bin/env bash
# Record what the server inside a published image makes of the made-up files, with this checkout's recorder and fixtures.
#
#   bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT [--phone | --acts | --http | --shapes | --importer NAME | --calls | --pages | --speed] [its own arguments]
#
# --phone records the phone app's answers (phone.py) in place of record.py, --acts what each action writes (acts.py,
# with its --area), --http what is answered over HTTP (over_http.py), --shapes each route's body field by field
# (shapes.py, into OUT/shapes.tsv), and --importer what one importer answers
# (importer.py), --calls answers the calls kept in tests/fixtures/calls/ again and compares (calls.py), --pages reads the PDFs kept in
# tests/fixtures/pages/ again and compares (pages.py), and --speed measures that importer against the Rust one (../import_speed.py, which records nothing: its
# table goes to OUT and its files to /tmp). The image is named by its digest, so that
# the same command always records the same server. OUT is a new or empty folder; so is OUT.inputs beside it, which
# record.py's run writes the folders its start-up cases start on into, and importer.py's the files its cases upload. The container has no network, a root it can't
# write to, memory for its /tmp, and three folders of this machine's: this checkout, read-only, OUT and OUT.inputs (two
# with --phone, --acts, --http or --shapes). It runs as the user who runs this, so that both can write what is mounted. The exit code is the
# recorder's (README.md), or Docker's own.
set -euo pipefail
LC_ALL=C   # [a-z] below is those 26 letters

refuse() {
  echo "Not recording: $1" >&2
  exit 2
}

[ $# -ge 2 ] && [ -n "$2" ] || refuse "say bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST OUT"
image=$1 out=$2
shift 2
recorder=record.py
if [ "${1:-}" = --phone ]; then
  recorder=phone.py
  shift
elif [ "${1:-}" = --acts ]; then
  recorder=acts.py
  shift
elif [ "${1:-}" = --http ]; then
  recorder=over_http.py
  shift
elif [ "${1:-}" = --shapes ]; then
  recorder=shapes.py
  shift
elif [ "${1:-}" = --calls ]; then
  recorder=calls.py
  shift
elif [ "${1:-}" = --pages ]; then
  recorder=pages.py
  shift
elif [ "${1:-}" = --speed ]; then
  recorder=import_speed.py   # (in tools/, not beside the recorders)
  shift
elif [ "${1:-}" = --importer ]; then
  recorder=importer.py   # (--importer and its name are the recorder's own arguments)
fi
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
[ "$recorder" != pages.py ] || set -- "$@" --fresh   # each PDF in a new Python, as the server reads one
folder "$out"
out=$made
mounts=(-v "$repo:/repo:ro" -v "$out:/out")
if [[ ! "$recorder" =~ ^(phone|acts|over_http|shapes)\.py$ ]]; then
  folder "$out.inputs"   # (from the resolved path: beside the folder, however it was named)
  mounts+=(-v "$made:/out.inputs")
fi
user="$(id -u):$(id -g)"
script=tools/recorder/$recorder
[ "$recorder" != import_speed.py ] || script=tools/$recorder
written=/out
[ "$recorder" != shapes.py ] || written=/out/shapes.tsv

echo "Recording $image with $recorder as user $user into $out" >&2
# the folders come last: of an option given twice, the recorder takes the last
exec docker run --rm --network none --read-only --tmpfs /tmp --user "$user" --entrypoint python3 \
  "${mounts[@]}" "$image" \
  -I -B "/repo/$script" "$@" --code /app --fixtures /repo/tests/fixtures --out "$written"
