"""Visit prep (#1668, design 2026-12-11-visit-prep): questions, notes and references for an
upcoming appointment. So far, the appointment's identity: its source key, else its date, title and place as the
import gave them, untrimmed. The calendar feed hashes it into each event's UID (calendar._uid), so it must never
change by a byte. A prep keeps it, inside its sealed body, from slice 2 on."""
import json

from . import crypto


def ident(u):
    """An upcoming item's identity, as the calendar feed has always made it."""
    return "upcoming|" + (u.get("key") or f"{u.get('t')}|{u.get('title')}|{u.get('where')}")


def _seal(obj):
    """A prep's or an item's body, sealed (atrest.FIELDS lists both)."""
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _open(text):
    return json.loads(crypto.dec(text))
