"""records_settings: every setting server/settings.py defines, for the Rust that resolves a person's settings from the
rows. One setting a line, tabs between: its key, the scope it is set at, 1 where it is kept by profile (else 0), its
default as JSON, 1 where it is one of the install's own that isn't private (else 0), and 1 where a phone takes only a
value of the default's kind (else 0)."""
import json, os, sys

CRATE = "records"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def lines():
    from server import settings
    return ["\t".join((key, s.scope, "1" if s.by_profile else "0", json.dumps(s.default, separators=(",", ":")),
                       "1" if settings._own(s) else "0", "1" if key in settings.LOST else "0"))
            for key, s in settings.SETTINGS.items()]
