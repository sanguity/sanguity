"""settings_stored: what server/settings.py reads back of a saved row of each of the install's own settings that isn't
one its check takes. A line "row": the key, the row's text as JSON, the value in force as JSON or "-" where its default
is, and what the log says as JSON, or null where it reads back. A line "strictest": the key and the value in force
where the saved settings can't be read and none were read before."""
import json, os, sys

CRATE = "actions"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# ten rows every setting is asked of
BAD = ["", "not json", "null", "\"x\"", "-1", "5.5", "true", "[]", "{}", "99999999999999999999"]

MORE = {
    "activity.days": ["5", "29", "3651", "90.0"],
    "sync.staleDays": ["0", "7"],
    "sync.attachMaxMB": ["51", "60", "50"],
    "security.passwordMin": ["5", "65", "14"],
    "security.sessionHours": ["99", "13"],
    "security.profiles": ["\"nobody\""],
    "outside.healthLinks": ["0"],
    "outside.signIn": ["\"off\""],
    "outside.none": ["\"yes\"", "false"],
    "outside.blocked": ["[\"a b\",\"ok.example\"]", "[\"OK.example:443\",\"ok.example\",5,[1],\"\"]", "\"ok.example\"",
                        "[\"ok.example\"]"],
    "host.publicOrigins": ["[\"nope\"]", "[\"https://health.example.com\"]"],
}


def lines():
    from server import settings
    out = []
    kept = dict(settings._saved)
    try:
        for key, s in settings.SETTINGS.items():
            if not settings._own(s):
                continue
            for text in BAD + MORE.get(key, []):
                settings._saved["origins"], settings._saved["origins_unread"] = None, False
                values, failed = settings._read_rows([(key, text)])
                settings._origins_read(values, failed)
                # the public addresses are looked at whatever was read, and outside.none is on where what's blocked
                # isn't known
                values = {k: v for k, v in values.items() if k == key or k == "outside.none"}
                failed = {k: v for k, v in failed.items() if k == key}
                value = json.dumps(values[key], separators=(",", ":")) if key in values else "-"
                if key == "outside.blocked" and values.get("outside.none"):
                    value += " none"
                out.append("\t".join(("row", key, json.dumps(text), value,
                                      json.dumps(failed.get(key)))))
        for key, value in {**settings.strictest(), **settings.ENDS_NONE}.items():
            out.append("\t".join(("strictest", key, json.dumps(value, separators=(",", ":")))))
    finally:
        settings._saved.update(kept)
    return out
