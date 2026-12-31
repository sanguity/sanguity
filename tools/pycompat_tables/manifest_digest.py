"""manifest_digest: what server/backup.py's _manifest_digest makes of a backup's manifest, whose seal it is under. A line
holds a manifest as JSON and its digest: keys in any order, a seal that doesn't count, and what json.dumps writes its own
way (text outside ASCII, whole numbers of any length, fractions)."""
import json, os, sys

CRATE = "store"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFESTS = [
    {},
    {'seal': 'x'},
    {'format': 1, 'files': {'b': '2', 'a': '1'}, 'seal': None},
    {'created': '2026-11-15T12:00:00', 'schema': 78, 'times': {'build/made-up.json': 1794744000000000000}},
    {'\xe9': '\xe9', 'z': '\u2028', '\U0001f600': 1, '\uff21': 2, 'a': '\x7f\x00\n\t"\\/'},
    {'n': [0, -1, 1.5, 1e+300, -0.0, 100000000000000000000000000]},
    {'a': {'b': {'d': 1, 'c': [True, False, None]}}},
    {'files': {'profiles/1/uploads/1/made up.pdf': 'cd' * 32, 'profiles/1/uploads/1/Made': 'ab' * 32},
     'version': 3},
]


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import backup
    return [f"{json.dumps(manifest)}\t{backup._manifest_digest(manifest)}" for manifest in MANIFESTS]
