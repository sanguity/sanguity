"""settings_registry: what server/settings.py says of each setting besides its value, for the Rust that shows and
changes them, in the registry's order. A line "section", the id and its title as JSON; or a line "setting", the key,
its section, the scope it is set at, 1 where it is private (else 0), 1 where it is kept by profile (else 0), "editor"
where only those who edit read it (else "-"), its label as JSON, the one page that changes it as JSON, or null, and 1 where it stands for a variable of the
environment (else 0)."""
import json, os, sys

CRATE = "actions"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def lines():
    from server import settings
    out = ["\t".join(("section", sid, json.dumps(title))) for sid, title, _ in settings.SECTIONS]
    for key, s in settings.SETTINGS.items():
        out.append("\t".join(("setting", key, s.section, s.scope, "1" if s.private else "0",
                              "1" if s.by_profile else "0", s.readers or "-", json.dumps(s.label),
                              json.dumps(settings.OWN_PAGES.get(s.section)),
                              "1" if s.env else "0")))
    return out
