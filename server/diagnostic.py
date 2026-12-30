"""The diagnostic report (#1118): what a person can copy into a bug report so the maintainers can see how their install
is set up and what it holds, without it saying anything about them. The rule: a report is built only from typed fields,
and check() runs on every report before it leaves the server. A value is only a bool, a whole number (never a bool), a
version, a day, a size (width x height), a quarter (a device pixel ratio, rounded to 0.25), a word from the field's
fixed list in this file, or (recent errors, an admin's report only when asked) an hour, a route's template, an
exception's class or a list of frames, each of one fixed shape (server/<file>.py:<line> in <function>, or <library>).
No name, id, username, address, path, host, time zone or IP, and no text anyone typed, has a
type it could pass as. A count that points at a condition is never made.

A new field, or a new install or restart setting, is added here in the slice that brings it; check() refuses a field
it doesn't know. An Invalid error names the section and field, never the value."""
import collections, datetime, logging, math, os, platform, random, re, sqlite3, sys, traceback

from . import (accounts, backup_jobs, clock, config, connections, db as dbm, demo, general, kinds, offsite_jobs, oidc, outside, records,
               server_settings, settings, share_links, watch_store)

log = logging.getLogger("sanguity")

BOOL, INT, VERSION, DAY, SIZE, QUARTER = "bool", "int", "version", "day", "size", "quarter"   # an enum is a tuple of words
HOUR, ROUTE, EXCEPTION, FRAMES = "hour", "route", "exception", "frames"   # recent errors' (slice 3)

ARCHES = ("x86_64", "aarch64", "armv7l", "other")
STAGES = ("beta", "none")
ROLES = ("admin", "admin, second factor needed", "not an admin")
PROFILE_ROLES = ("owner", "editor", "viewer")
# the event kinds (docs/importers.md's `k` row); a kind not here is counted as "other"
EVENT_KINDS = ("lab", "labitem", "imaging", "study", "procedure", "immunization", "visit", "stay", "med", "document",
               "letter", "message", "appt_msg", "auto_msg", "claim", "rx")
IMPORT_ORIGINS = ("build", "dataset", "upload", "manual", "sync")
# where a recent error happened: a request, or the thread it ran on (THREAD_NAMES); any other thread is "other"
THREADS = ("request", "main", "jobs", "sync", "backups", "notify", "ocr", "uploads", "updates", "settings", "other")
# every thread the server names (threading.Thread(name=...): tests/test_diagnostic.py keeps it so), and its kind
THREAD_NAMES = {"MainThread": "main", "https": "main", "sharing": "main", "sanguity-jobs": "jobs",
                "sanguity-sync": "sync", "sanguity-backups": "backups", "sanguity-offsite": "backups",
                "sanguity-notify": "notify", "sanguity-ocr": "ocr",
                "sanguity-reader": "jobs",   # the phone app's file reader, of the job that asked for it
                "sanguity-check": "other",   # the phone app's check of its database, asked again (phone.sound)
                "sanguity-words": "ocr",   # and what has it read documents' words
                "sanguity-handing-on": "uploads", "sanguity-update-check": "updates", "settings-watch": "settings",
                "sanguity-directory": "other", "sanguity-demo-reset": "other",
                "sanguity-updater": "updates"}   # (#1598) one-click update's watcher
MAX_FRAMES = 12
# every importer's NAME, records.FORMAT and routes_manual.NAME (tests/test_diagnostic.py keeps it so)
IMPORT_FORMATS = ("apple-health", "bcbs", "carespace", "ccda", "claims-csv", "csv", "epic-mychart", "fhir", "manual",
                  "payments-csv", "payments-firefly", "payments-ofx", "payments-qif", "pdf-labs", "sanguity",
                  "sanguity-data", "scan-labs", "uhc")
PAYMENT_KINDS = ("csv", "firefly", "ofx", "qif")   # every payments importer's CHOOSES (tests/test_diagnostic.py keeps it so)

FIELDS = {
    "sanguity": {"version": VERSION, "stage": STAGES, "schema": INT, "deployment": tuple(general.KINDS),
                 "python": VERSION, "sqlite": VERSION, "arch": ARCHES, "made": DAY, "connected_sources": BOOL},
    "server": {"role": ROLES, "https_builtin": BOOL, "url_base_set": BOOL, "public_addresses": INT, "public_https": BOOL,
               "trusted_proxies": ("none", "some", "all"), "proxy_set": BOOL, "proxy_scheme": ("http", "socks5"),
               "sharing_port": BOOL, "sharing_proxies": BOOL, "blocked_hosts": INT, "sign_in_provider": BOOL, "oidc_only": BOOL, "notification_server": BOOL,
               "ocr_languages": INT, **{f"connections.{s}": INT for s in connections.STATES}, "demo_profile": BOOL},
    "accounts": {"accounts": INT, "admins": INT, "second_factor": INT, "two_factor_required": BOOL},
    "backups": {"scheduled": BOOL, "keep": INT, "late": BOOL, "last_ok": BOOL, "days_since_last": INT, "encrypted": BOOL,
                "offsite_late": BOOL, "offsite_copies": INT},   # (#156) off-site copies: late or failing; how many there
    "profile": {"role": PROFILE_ROLES, "readable": BOOL, "shared_with": INT, "share_links": INT,
                **{f"events.{k}": INT for k in EVENT_KINDS + ("other",)},
                **{k: INT for k in ("lab_series", "lab_results", "medications_own", "medication_supply",
                                    "medication_supply_remind", "payments", "bills", "plan_years",
                                    "journal", "followups", "records_requests", "appeals", "visit_preps", "visit_prep_items",
                                    "documents", "document_rules", "insurance_cards", "imports_undone")},
                **{f"imports.origin.{o}": INT for o in IMPORT_ORIGINS + ("other",)},
                **{f"imports.format.{f}": INT for f in IMPORT_FORMATS + ("other",)},
                "phone_watch": BOOL, "phone_watch_days": INT, "news_seen": BOOL,
                **{f"payment_choices.{k}": BOOL for k in PAYMENT_KINDS},
                **{f"connections.{s}": INT for s in connections.STATES}},
    # filled by the page (slice 2), defined here so the route serves it
    "browser": {"browser": ("Firefox", "Chrome", "Edge", "Safari", "Samsung Internet", "other"), "browser_major": INT,
                "os": ("Windows", "macOS", "iOS", "iPadOS", "Android", "Linux", "ChromeOS", "other"),
                "viewport": SIZE, "screen": SIZE, "pixel_ratio": QUARTER, "touch": BOOL,
                "color_scheme": ("light", "dark", "no-preference"), "theme": ("system", "light", "dark"),
                "reduced_motion": BOOL, "forced_colors": BOOL, "contrast": ("no-preference", "more", "less", "custom"),
                "standalone": BOOL, "service_worker": BOOL, "cookies": BOOL, "offline_records": BOOL},
    # one of report["errors"] (slice 3): never a message, a line of code or a path
    "error": {"hour_utc": HOUR, "route": ROUTE, "thread": THREADS, "type": EXCEPTION, "frames": FRAMES},
}
# the sections that are a list of one field list's sections
LISTS = {"profiles": "profile", "errors": "error"}


# Every install setting (settings.SETTINGS, scope "install") and restart setting (server_settings.DEFS) is in exactly
# one of these (#1118, F6): IN is reported as its value and whether it is the default, OUT never, with why. Only a
# setting of a safe kind can be IN: a toggle, a number or one choice from a fixed list.
SAFE_KINDS = {"install": {"toggle", "number", "choice"}, "restart": {"number", "choice"}}

SETTINGS_IN = frozenset({
    # install
    "sync.attachAuto", "sync.attachMaxMB", "sync.attachBudgetMB", "sync.staleDays", "security.sessionDays",
    "security.sessionHours", "security.idleMinutes", "security.profiles", "security.passwordMin",
    "security.passwordMin2fa", "security.tempPasswordDays", "security.reauthMinutes", "security.cookieSecure",
    "security.triesHere", "security.triesAddress", "security.triesAccount", "directory.weekly", "ocr.downloads",
    "activity.days", "updates.check", "outside.none", "outside.healthLinks", "outside.signIn", "outside.notifications",
    "outside.directory", "outside.offsite",
    "offsite.kind", "offsite.addressing", "offsite.send", "offsite.keepDaily", "offsite.keepWeekly",   # (#156)
    "offsite.keepMonthly", "offsite.deletes", "offsite.lockDays", "offsite.check", "offsite.limitKbps", "offsite.escrow",
    # restart
    "UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES", "UPLOAD_MAX_ZIP_RATIO", "JOURNAL_PHOTO_MAX_MB",
    "SYNC_HOURS", "SYNC_MAX_RESOURCES", "SYNC_MAX_ATTACHMENT_MB", "SHL_MAX_MB", "SHL_MAX_FILES", "CONNECT_TIMEOUT",
    "SHL_TIMEOUT", "OIDC_TIMEOUT", "NOTIFY_TIMEOUT", "DIRECTORY_TIMEOUT", "DOWNLOAD_TIMEOUT", "HASH_PARALLEL",
    "SLOT_GRACE_DAYS", "RESTORE_KEEP_DAYS", "HTTPS_PORT", "HTTPS_HSTS", "LOG_LEVEL", "SHARING_TLS",
})

SETTINGS_OUT = {
    # install
    "experimental.connectedSources": "Reported to everyone as sanguity.connected_sources, as /api/me already says.",
    "sync.attachTypes": "A list (kind choices), not one of the report's types.",
    "host.publicOrigins": "Addresses; their count and whether one is https are in This server.",
    "phone.uploadUrl": "An address.",
    "notify.url": "An address; whether one is set is in This server.",
    "ocr.languages": "Language codes typed in by an admin; their count is in This server.",
    "instance.name": "Free text the admin typed.",
    "outside.blocked": "Hosts; their count is in This server.",
    "offsite.endpoint": "An address.",   # (#156) where off-site copies go
    "offsite.region": "A storage region says roughly where its owner is.",
    "offsite.bucket": "A name the admin chose, which may name them.",
    "offsite.prefix": "A folder name the admin chose.",
    "offsite.user": "A user name at the storage.",
    # restart
    "FORWARDED_ALLOW_IPS": "Addresses; reported as none, some or all in This server.",
    "RECEIVER_TRUSTED_PROXIES": "Addresses.",
    "OUTBOUND_PROXY_BYPASS": "Addresses.",
    "TZ": "A time zone says where someone lives.",
    "URL_BASE": "A path; whether one is set is in This server.",
    "HTTPS_CERT": "Paths; whether built-in HTTPS is on is in This server.",
    "HTTPS_KEY": "Paths; whether built-in HTTPS is on is in This server.",
    "OUTBOUND_PROXY": "An address; whether one is set and its scheme are in This server.",
    "OUTBOUND_PROXY_USER": "A user name for the proxy.",
    "SHARING_PORT": "A port number; whether the sharing port is on is in This server.",
    "SHARING_ADDRESS": "An address.",
    "SHARING_TRUSTED_PROXIES": "Addresses; whether any are set is in This server.",
}


def setting_type(key):
    """The report type of a setting of SETTINGS_IN: toggle a bool, number a whole number, choice its fixed words."""
    if key in settings.SETTINGS:
        kind = settings.SETTINGS[key].kind
        if kind == "choice":
            return tuple(settings.CHOICES[key])
    else:
        d = server_settings.DEFS[key]
        kind = d.kind
        if kind == "choice":
            return tuple(d.check.choices)
    return {"toggle": BOOL, "number": INT}[kind]


FIELDS["settings"] = {k: setting_type(k) for k in sorted(SETTINGS_IN)}
FIELDS["settings_default"] = {k: BOOL for k in sorted(SETTINGS_IN)}


class Invalid(ValueError):
    """A report that isn't only typed fields; its message, and `where`, the section and field, never the value."""
    def __init__(self, where):
        super().__init__(where)
        self.where = where


# [0-9], not \d (which takes any script's digits); fullmatch, so no trailing newline gets through
_VERSION = re.compile(r"[0-9]+\.[0-9]+(\.[0-9]+)?(-rc\.[0-9]+)?")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SIZE = re.compile(r"[0-9]{2,5}x[0-9]{2,5}")
_HOUR = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}")
# a route's template, never a real path: each part a word of letters, - and _ (2fa, calendar.ics and lab-results.csv,
# the app's only others, by name: tests/test_diagnostic.py checks every template passes) or a {name} (its converter too, {part:path});
# no other digit or dot, so no id, day or file name passes
_ROUTE = re.compile(r"(GET|POST|PUT|PATCH|DELETE) /api(/([A-Za-z_-]+|2fa|calendar\.ics|lab-results\.csv|\{[A-Za-z_][A-Za-z0-9_]*(:[a-z]+)?\}))+")
_EXCEPTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
_FRAME = re.compile(r"server/[a-z0-9_]+(/[a-z0-9_]+)*\.py:[0-9]+ in ([A-Za-z_][A-Za-z0-9_]*|<[a-z]+>)")


def _bool(v):
    return type(v) is bool


def _int(v):
    return type(v) is int and v >= 0


def _version(v):
    return type(v) is str and (v in ("checkout", "unknown") or _VERSION.fullmatch(v) is not None)


def _day(v):
    if type(v) is not str or not _DAY.fullmatch(v):
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _size(v):
    return type(v) is str and _SIZE.fullmatch(v) is not None


def _quarter(v):
    return type(v) in (int, float) and math.isfinite(v) and 0 < v <= 16 and (v * 4) == int(v * 4)


def _hour(v):
    return type(v) is str and _HOUR.fullmatch(v) is not None and _day(v[:10]) and int(v[11:]) < 24


def _route(v):
    return type(v) is str and len(v) <= 200 and _ROUTE.fullmatch(v) is not None


def _exception(v):
    return type(v) is str and len(v) <= 120 and (v == "other" or _EXCEPTION.fullmatch(v) is not None)


def _frame(v):
    return type(v) is str and (v == "<library>" or _FRAME.fullmatch(v) is not None)


def _frames_ok(v):
    return type(v) is list and 1 <= len(v) <= MAX_FRAMES and all(_frame(f) for f in v)


_OK = {BOOL: _bool, INT: _int, VERSION: _version, DAY: _day, SIZE: _size, QUARTER: _quarter, HOUR: _hour, ROUTE: _route,
       EXCEPTION: _exception, FRAMES: _frames_ok}


def _ok(kind, value):
    if isinstance(kind, tuple):
        return type(value) is str and value in kind
    return _OK[kind](value)


def _section(name, fields, values):
    if type(values) is not dict:
        raise Invalid(name)
    for field, value in values.items():
        kind = fields.get(field) if type(field) is str else None
        if kind is None or not _ok(kind, value):
            raise Invalid(f"{name}.{field}" if type(field) is str and field in fields else name)


def check(report):
    """`report` if it holds only known sections and fields, each of its type; else Invalid naming where."""
    if type(report) is not dict:
        raise Invalid("report")
    for name, values in report.items():
        if type(name) is str and name in LISTS:
            if type(values) is not list:
                raise Invalid(name)
            for one in values:
                _section(name, FIELDS[LISTS[name]], one)
        elif type(name) is str and name not in LISTS.values() and name in FIELDS:
            _section(name, FIELDS[name], values)
        else:
            raise Invalid("report")
    return report


def public_fields():
    """FIELDS for JSON: each fixed list as a list."""
    return {s: {f: list(k) if isinstance(k, tuple) else k for f, k in fields.items()} for s, fields in FIELDS.items()}


# ---------------------------------------------------------------- recent errors (slice 3)
# The last 20 errors the server logged since it started, in memory only (never written anywhere): main.QuietTracebacks,
# the filter every logged exception passes, notes each one here. An entry is the time, the thread's kind, the route's
# template (main.guard stamps it on an exception raised through a request), the exception's class and its server/
# frames: never its message or arguments, the log line's text, a line of code, a path or the thread's own name.

ERRORS = collections.deque(maxlen=20)   # {"created": real-clock seconds, "thread", "type", "frames"?, "route"?}, oldest first
SERVER_DIR = os.path.dirname(os.path.realpath(__file__))


def _frames(summary):
    """Each frame as server/<path>.py:<line> in <function> when its file is in this package (never an absolute path),
    else <library>; a run of <library> as one; the innermost MAX_FRAMES, outermost first."""
    out = []
    for fr in summary:
        one = "<library>"
        path = os.path.realpath(fr.filename or "")
        if path.startswith(SERVER_DIR + os.sep):
            here = "server/" + os.path.relpath(path, SERVER_DIR).replace(os.sep, "/") + f":{fr.lineno} in {fr.name}"
            if _frame(here):
                one = here
        if not (one == "<library>" and out and out[-1] == "<library>"):
            out.append(one)
    return out[-MAX_FRAMES:]


def _exc_name(e):
    """The exception's class: its bare name for a builtin, module.qualname for this package's or the standard library's,
    else "other" (a library's names could say what it was reading)."""
    t = type(e)
    mod, name = getattr(t, "__module__", None) or "", getattr(t, "__qualname__", None) or ""
    first = mod.split(".")[0]
    if mod == "builtins":
        out = name
    elif first == "server" or (first in sys.stdlib_module_names and not first.startswith("_")):
        out = f"{mod}.{name}"
    else:
        return "other"
    return out if _exception(out) else "other"


def note_error(record):
    """Note a log record at ERROR or above that carries an exception (an error, not a handled warning) in ERRORS."""
    if record.levelno < logging.ERROR or not record.exc_info or not isinstance(record.exc_info, tuple):
        return
    exc = record.exc_info[1]
    if not isinstance(exc, BaseException):
        return
    route = getattr(exc, "sanguity_route", None)
    name = record.threadName
    thread = ("request" if route is not None or name == "AnyIO worker thread"
              else THREAD_NAMES.get(name, "other") if type(name) is str else "other")
    entry = {"created": float(record.created), "thread": thread, "type": _exc_name(exc)}
    frames = _frames(traceback.extract_tb(exc.__traceback__))
    if frames:
        entry["frames"] = frames
    if _route(route):
        entry["route"] = route
    ERRORS.append(entry)


# ---------------------------------------------------------------- the report (build)

_ARCH_NAMES = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}


def _version_of(v):
    return v if type(v) is str and _VERSION.fullmatch(v) else "unknown"


def _sanguity(now):
    v = general.version()
    arch = platform.machine().lower()
    arch = _ARCH_NAMES.get(arch, arch)
    return {"version": "checkout" if v["checkout"] else _version_of(v["version"]),   # never the label: it has a commit
            "stage": general.STAGE if general.STAGE in STAGES else "none", "schema": len(dbm.SCHEMA),
            "deployment": general.deployment(), "python": "%d.%d" % sys.version_info[:2],
            "sqlite": _version_of(sqlite3.sqlite_version), "arch": arch if arch in ARCHES else "other",
            "made": datetime.datetime.fromtimestamp(clock.shown(now), datetime.timezone.utc).date().isoformat(),   # the app's day
            "connected_sources": settings.connected_sources()}


def role_of(db, s):
    """One of ROLES: an admin with access to the admin's pages right now (main.admin), one who still needs a second
    factor for them, or anyone else."""
    if not s["is_admin"]:
        return "not an admin"
    return "admin, second factor needed" if accounts.admin_needs_second_factor(db, s) else "admin"


def _counts(rows, states):
    """{state: n} for every state of the fixed list (0 when none); a state not in it isn't counted."""
    out = dict.fromkeys(states, 0)
    for state, n in rows:
        if state in out:
            out[state] = n
    return out


def _trusted(value):
    items = [i.strip() for i in (value if isinstance(value, (list, tuple)) else str(value or "").split(","))]
    items = [i for i in items if i]
    return "none" if not items else "all" if "*" in items else "some"


def _server(db):
    origins = [o for o in (config.setting("PUBLIC_ORIGINS") or ()) if isinstance(o, str)]
    proxy = server_settings.value("OUTBOUND_PROXY") or ""
    scheme = proxy.split("://", 1)[0] if isinstance(proxy, str) and "://" in proxy else None
    states = db.execute("SELECT state, COUNT(*) FROM connections GROUP BY state").fetchall()
    out = {"https_builtin": server_settings.https_files() is not None,
           "url_base_set": bool(server_settings.value("URL_BASE")),
           "public_addresses": len(origins), "public_https": any(o.startswith("https://") for o in origins),
           "trusted_proxies": _trusted(server_settings.value("FORWARDED_ALLOW_IPS")),
           "proxy_set": bool(proxy), "blocked_hosts": len(outside.blocked()),
           "sharing_port": server_settings.value("SHARING_PORT") != "",   # (#1339) on or off, never the port
           "sharing_proxies": bool(server_settings.value("SHARING_TRUSTED_PROXIES")),   # (set or not, never which)
           "sign_in_provider": oidc.configured(oidc.load(db)), "oidc_only": oidc.only(db),
           "notification_server": bool(settings.install_value("notify.url")),
           "ocr_languages": len(settings.install_value("ocr.languages") or []),
           **{f"connections.{k}": n for k, n in _counts(states, connections.STATES).items()},
           "demo_profile": demo.profile_id(db) is not None}
    if scheme in FIELDS["server"]["proxy_scheme"]:
        out["proxy_scheme"] = scheme
    return out


def _accounts(db):
    users = db.execute("SELECT id, is_admin, totp_secret FROM users").fetchall()
    return {"accounts": len(users), "admins": sum(1 for u in users if u["is_admin"]),
            "second_factor": sum(1 for u in users if accounts.has_second_factor(db, u)),
            "two_factor_required": accounts.two_factor_required(db)}


def _backups(db, now):
    sched, keep = backup_jobs.schedule(db)
    out = {"scheduled": sched != "off", "keep": keep, "late": backup_jobs.late(db), "encrypted": True}
    last = db.execute("""SELECT state FROM backup_runs WHERE kind='backup' AND state IN ('done', 'failed')
                         ORDER BY id DESC LIMIT 1""").fetchone()
    if last is not None:
        out["last_ok"] = last["state"] == "done"
    fs = backup_jobs.files()
    if fs and not fs[0].get("ahead"):
        out["days_since_last"] = max(0, (now - fs[0]["at"]) // 86400)
    out.update(offsite_late=offsite_jobs.late(db), offsite_copies=offsite_jobs.copies(db))
    return out


def _settings(db):
    """({key: value}, {key: whether it is the default}) of SETTINGS_IN, each value as its own check gives it today (a
    number a whole number, never a float a stored or environment value could be); one its check refuses is left out."""
    install = settings.install_values(db)
    values, defaults = {}, {}
    for k in sorted(SETTINGS_IN):
        d = settings.SETTINGS[k] if k in settings.SETTINGS else server_settings.DEFS[k]
        try:
            v = d.check(install[k] if k in settings.SETTINGS else server_settings.value(k))
        except (ValueError, TypeError):
            continue
        values[k], defaults[k] = v, v == d.default
    return values, defaults


# a profile's own rows, counted (each table has profile_id); never cycle records, condition presets or anything else
# that points at a condition
_ROWS = {"lab_series": "series", "lab_results": "results", "medications_own": "med_entries", "bills": "cost_bills",
         "plan_years": "cost_plans", "journal": "journal", "followups": "followups", "records_requests": "records_requests",
         "documents": "documents", "document_rules": "doc_rules", "insurance_cards": "insurance_plans", "imports_undone": "import_undos",
         "visit_preps": "visit_preps",   # (#1668) every member sees every prep; its items are counted as the person sees them
         "medication_supply": "med_supply",   # (refill 3, #1667)
         "appeals": "claim_appeals"}   # (#1673) appeals of claims


def _keyed(values, fixed):
    """{word: n} for every word of fixed and "other" (0 when none): a value not in fixed is counted as "other"."""
    out = dict.fromkeys(fixed + ("other",), 0)
    for v in values:
        out[v if v in fixed else "other"] += 1
    return out


def _odd(db, pid):
    """The ids of the events saved as a kind Sanguity doesn't have. A page shows one as a report (kinds.shown); here it's "other"."""
    out = set()
    for r in db.execute("SELECT id, body FROM events WHERE profile_id=?", (pid,)):
        body = records.dec_or_none(r["body"])
        k = body.get("k") if isinstance(body, dict) else None
        if not (isinstance(k, str) and k in kinds.RECORDS):
            out.add(r["id"])
    return out


def _profile(db, pid, role, uid):
    """What a profile holds, as counts by kind: never its name, its id or anything typed in it. A profile that can't be
    read is its role and readable: false (_profiles). uid: the reporting account; visit prep items are the ones it
    sees, never another's private ones (#1668)."""
    from . import med_supply, visitprep
    data = records.assemble(db, pid) or {}
    odd = _odd(db, pid)
    events = ["other" if e.get("id") in odd else e.get("k") for e in data.get("events") or [] if isinstance(e, dict)]
    payments = (data.get("outOfPocket") or {}).get("payments") or []
    imports = db.execute("SELECT origin, format FROM imports WHERE profile_id=?", (pid,)).fetchall()
    states = db.execute("SELECT state, COUNT(*) FROM connections WHERE profile_id=? GROUP BY state", (pid,)).fetchall()
    out = {"role": role, "readable": True,
           "shared_with": db.execute("SELECT COUNT(*) FROM memberships WHERE profile_id=?", (pid,)).fetchone()[0] - 1,
           **{f"events.{k}": n for k, n in _keyed(events, EVENT_KINDS).items()},
           **{f: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for f, t in _ROWS.items()},
           "payments": len(payments),
           "visit_prep_items": visitprep.count_items(db, pid, uid),
           "medication_supply_remind": sum(1 for _, b in med_supply._rows(db, pid) if b.get("remind")),   # (refill 3, F6) Remind me
           **{f"imports.origin.{k}": n for k, n in _keyed([r["origin"] for r in imports], IMPORT_ORIGINS).items()},
           **{f"imports.format.{k}": n for k, n in _keyed([r["format"] for r in imports], IMPORT_FORMATS).items()},
           "phone_watch": watch_store.has(db, pid),
           # (#1670, F6) whether the reporting account has a marker of What's new there: never its value
           "news_seen": db.execute("SELECT 1 FROM news_seen WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone() is not None,
           **{f"connections.{k}": n for k, n in _counts(states, connections.STATES).items()}}
    if role == "owner":   # (share links are the owner's to see: a viewer's report leaves them out)
        out["share_links"] = share_links.working(db, pid)
    if role in ("owner", "editor"):   # (#1164, finance 6, F6) whether a payments file's choice is remembered, per kind: never its names or words; a viewer is never given the setting
        from . import settings
        had = settings.stored(db, "profile", pid).get("costs.paymentChoices") or {}
        out.update({f"payment_choices.{k}": bool(had.get(k)) for k in PAYMENT_KINDS})
    if out["phone_watch"]:
        watch = watch_store.load(db, pid) or {}
        days = {str(p[0])[:10] for m in watch.get("metrics") or [] if isinstance(m, dict)
                for p in m.get("pts") or [] if isinstance(p, (list, tuple)) and p}
        if days:
            out["phone_watch_days"] = len(days)
    return out


def _profiles(db, s):
    """One per profile the person is on (an admin's too: no other), in a random order, so none can be told by its place.
    One whose records can't be read (a damaged blob, bad JSON, an unreadable watch file) is its role and readable:
    false, and the log names only the exception's class: its message might quote stored text."""
    out = []
    for r in db.execute("SELECT profile_id, role FROM memberships WHERE user_id=?", (s["id"],)).fetchall():
        try:
            one = _profile(db, r["profile_id"], r["role"], s["id"])
        except Exception as e:   # weakened: by design (#1118): one unreadable profile must not fail the whole report; it reads as readable: false, and the log names only the class
            log.warning("diagnostic report: a profile couldn't be read (%s)", type(e).__name__)
            one = {"role": r["role"], "readable": False}
        out.append(one)
    random.SystemRandom().shuffle(out)
    return out


def _errors():
    """ERRORS for the report, newest first: each one's hour (UTC, on the app's clock), thread, class, frames and route."""
    out = []
    for e in reversed(list(ERRORS)):
        hour = datetime.datetime.fromtimestamp(clock.shown(e["created"]), datetime.timezone.utc).strftime("%Y-%m-%dT%H")
        one = {"hour_utc": hour, "thread": e["thread"], "type": e["type"]}
        if "route" in e:
            one["route"] = e["route"]
        if "frames" in e:
            one["frames"] = list(e["frames"])
        out.append(one)
    return out


def build(db, s, now=None, errors=False):
    """The report for session s: the Sanguity part, and the install's part to an admin with access to the admin's pages
    (anyone else: their role alone), with the recent errors when such an admin asks (errors); checked (Invalid naming
    the section and field, never the value)."""
    now = dbm.now() if now is None else now
    role = role_of(db, s)
    report = {"sanguity": _sanguity(now), "server": {"role": role}}
    if role == "admin":
        report["server"].update(_server(db))
        report["accounts"] = _accounts(db)
        report["backups"] = _backups(db, now)
        report["settings"], report["settings_default"] = _settings(db)
        if errors:
            report["errors"] = _errors()
    report["profiles"] = _profiles(db, s)
    return check(report)
