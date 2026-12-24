"""Check for new versions (#1159): off by default. Once an admin turns it on (the install setting updates.check, Install →
General → This server), the server asks GitHub's releases API for Sanguity's latest release, at most once a day, as an
admin's page loads (/api/me starts it in the background; nothing waits for it), and tells admins when it's newer than
the version this server runs. The only request: GET of RELEASES at its host alone (HOST), through net.py's gateway
under a permit that names no host while it's off, listed under Outside connections (PURPOSE). Nothing about this
server or anyone is sent: no version, no identifier, no cookie; GitHub sees the request's address, as for any visit.

  check(db)        ask now (the background thread's): {"latest", "url", "notes"} kept in meta, or why it failed
  state(db)        {"on", "current", "latest", "url", "notes", "newer", "checked", "problem", "releases", "how"}: what
                   the page shows
  maybe_check(db)  from /api/me, for an admin: a check in a thread of its own when it's on and the last is a day old
  release_digests(body)  the two image digests of a release's body, or None
  digests(db)      {"version", "app", "updater"} of the latest release as last kept, or None

(#1597) The notice is something to act on: the new release's Upgrade notes (upgrade_notes: from the release's body, the
same one answer, kept as text and shown as text), the releases page for any release between (they aren't asked for),
Back up now (the Backups page's own), and how to update for the way this server runs (general.update_ways). After an
update, updated(db) is "Updated to X.Y.Z" for an admin until one dismisses it (seen(db)): with the check off too, as
it asks nobody; first-run setup marks the version it starts on as seen, so a fresh install says nothing.
(#1598) The same answer's digests line, kept with the release it came with.
"""
import json, re, threading, time

from . import config, db as dbm, general, nesting, net, outside, settings, updater

PURPOSE = "Update check"
HOST = "api.github.com"
RELEASES = "https://api.github.com/repos/sanguity/sanguity/releases/latest"
RELEASES_PAGE = "https://github.com/sanguity/sanguity/releases/"
META = "updates.latest"
SEEN = "updates.seen"   # (#1597) the version an admin was last told this server runs ("Updated to")
EVERY = 86400
MOST = 256 * 1024   # bytes of the answer read
NOTES_MOST = 8 * 1024   # (#1597) bytes of the Upgrade notes kept
# (#1597) a release's "## Upgrade notes" (under an overview) or "### Upgrade notes" (in its section as it is), as
# .github/scripts/changelog.py writes them, to the next heading or the rule before the link to every change
NOTES = re.compile(r"^#{2,3}[ \t]+Upgrade notes[ \t]*\n(.*?)(?=^#{1,3}[ \t]|^-{3,}[ \t]*$|\Z)", re.M | re.S)
# (#1598) the line .github/scripts/changelog.py's DIGESTS_LINE writes, last in a release's body (the server can't import
# that script: the same text by value). Matched a whole line at a time with fullmatch, never with a "$" (it also
# matches before a final "\n").
DIGESTS = re.compile(r"Image digests \(one-click update\): app (sha256:[0-9a-f]{64})  updater (sha256:[0-9a-f]{64})[ \t]*")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# control characters but the line's end and a tab, and those that turn text's direction (a file name read backwards)
ODD = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_lock = threading.Lock()
_running = []


def on():
    return bool(settings.install_value("updates.check"))


def hosts():
    return {HOST} if on() else set()


def permit(db, who=None, ip=None):
    return net.Permit(PURPOSE, hosts, lambda host, purpose: outside.record(db, None, host, purpose, who, ip))


def _parts(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", (v or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def _is_newer(latest, current):
    """latest, a release's version, is newer than the one running: 0.4.0 is newer than its prerelease 0.4.0-rc.1."""
    base, pre, _ = (current or "").partition("-")
    a, b = _parts(latest), _parts(base)
    return bool(a and b and (a > b or pre and a == b))


def upgrade_notes(body):
    """(#1597) The release's Upgrade notes from its body, untrusted text from GitHub, as text: each section's, joined;
    without control or direction characters; at most NOTES_MOST bytes, cut at a line's end with "…" after. None
    without any. Shown as text, never as markup or links (gen-instance.js)."""
    if not isinstance(body, str):
        return None
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    text = ODD.sub("", "\n\n".join(p.strip("\n") for p in NOTES.findall(body) if p.strip())).strip()
    if not text:
        return None
    if len(text.encode()) > NOTES_MOST:
        cut = text.encode()[:NOTES_MOST - len("\n…".encode())].decode(errors="ignore")
        text = (cut[:cut.rfind("\n")] if "\n" in cut else cut).rstrip() + "\n…"
    return text


def release_digests(body):
    """(#1598) {"app", "updater"} from the release's body: exactly one whole line of the form DIGESTS (CRLF and CR read
    as LF), else None: no line, two, or a malformed one."""
    if not isinstance(body, str):
        return None
    found = [m for m in (DIGESTS.fullmatch(l) for l in body.replace("\r\n", "\n").replace("\r", "\n").split("\n")) if m]
    return {"app": found[0].group(1), "updater": found[0].group(2)} if len(found) == 1 else None


def digests(db):
    """(#1598) {"version", "app", "updater"}: the latest release kept by check() and its digests, or None without both."""
    k = _kept(db)
    d = k.get("digests")
    if not (k.get("latest") and isinstance(d, dict)):
        return None
    app, updater = d.get("app"), d.get("updater")
    if not all(isinstance(x, str) and DIGEST.fullmatch(x) for x in (app, updater)):
        return None
    return {"version": k["latest"], "app": app, "updater": updater}


def check(db, who=None, ip=None):
    """Ask GitHub for the latest release; kept in meta with when, or why it failed."""
    kept = {"checked": dbm.now()}
    try:
        conn = net.connection(permit(db, who, ip), RELEASES, timeout=config.setting("NOTIFY_TIMEOUT"))
        try:
            conn.request("GET", "/repos/sanguity/sanguity/releases/latest",
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "Sanguity"})
            r = conn.getresponse()
            body = r.read(MOST + 1)
        finally:
            conn.close()
        if r.status != 200 or len(body) > MOST:
            raise ValueError(f"GitHub answered {r.status}")
        doc = nesting.loads(body, "it")
        if not isinstance(doc, dict):
            raise ValueError("it isn't a release")
        tag = str(doc.get("tag_name") or "")[:40]
        if not _parts(tag):
            raise ValueError("GitHub's latest release has no version number Sanguity reads")
        url = str(doc.get("html_url") or "")
        kept.update(latest=tag.lstrip("v"), url=url if url.startswith(RELEASES_PAGE) and len(url) < 300 else RELEASES_PAGE,
                    notes=upgrade_notes(doc.get("body")), digests=release_digests(doc.get("body")))
    except net.Refused as e:
        kept["problem"] = str(e)
    except net.Errors as e:
        kept["problem"] = f"GitHub couldn't be reached: {net.why(e)}."
    except ValueError as e:
        kept["problem"] = f"The answer couldn't be read: {str(e).rstrip('.')}."
    old = _kept(db)
    if "problem" in kept and old.get("latest"):   # a failed check keeps what the last one found
        kept.update(latest=old["latest"], url=old.get("url"), notes=old.get("notes"), digests=old.get("digests"))
    dbm.meta_set(db, META, json.dumps(kept))
    return kept


def _kept(db):
    try:
        return json.loads(dbm.meta_get(db, META) or "{}")
    except ValueError:
        return {}


def state(db):
    k = _kept(db)
    current = general.version()["version"]
    newer = bool(on() and _is_newer(k.get("latest"), current))
    return {"on": on(), "current": current, "latest": k.get("latest"), "url": k.get("url"), "newer": newer,
            "checked": k.get("checked"), "problem": k.get("problem"), "host": HOST,
            "notes": k.get("notes"), "releases": RELEASES_PAGE, "how": general.update_ways()}   # (#1597)


def updated(db):
    """(#1597) {"version", "url"}: the version this server runs and its release page, while it's newer than the last an
    admin was told of (SEEN; none: an install from before this, told once), else None. A checkout has no version.
    Asks nobody."""
    v = (general.version()["version"] or "").lstrip("v")
    if not _parts(v):
        return None
    told = _parts(dbm.meta_get(db, SEEN))
    if told and told >= _parts(v):
        return None
    return {"version": v, "url": RELEASES_PAGE + "tag/v" + v}


def seen(db):
    """(#1597) "Updated to" read (or a fresh install's first version): not said again until a newer one."""
    if (u := updated(db)):
        dbm.meta_set(db, SEEN, u["version"])


def maybe_check(db):
    """For an admin's /api/me: a check in the background when it's on and the last was EVERY ago or more."""
    if updater.frozen() is not None:   # (F7, #1598) nobody asked; it waits for the update
        return
    if not on() or dbm.now() - (_kept(db).get("checked") or 0) < EVERY:
        return
    with _lock:
        if _running:
            return
        _running.append(time.monotonic())

    @updater.pauses("the update check")   # (F7, #1598) counted while it runs: an update's freeze waits for its write
    def checked():
        d = dbm.connect()
        try:
            check(d)
        finally:
            d.close()

    def run():
        try:
            checked()
        except Exception:
            pass
        finally:
            _running.clear()
    threading.Thread(target=run, name="sanguity-update-check", daemon=True).start()
