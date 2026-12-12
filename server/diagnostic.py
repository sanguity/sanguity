"""The diagnostic report (#1118): what a person can copy into a bug report so the maintainers can see how their install
is set up and what it holds, without it saying anything about them. The rule: a report is built only from typed fields,
and check() runs on every report before it leaves the server. A value is only a bool, a whole number (never a bool), a
version, a day, a size (width x height), a quarter (a device pixel ratio, rounded to 0.25) or a word from the field's
fixed list in this file. No name, id, username, address, path, host, time zone or IP, and no text anyone typed, has a
type it could pass as. A count that points at a condition is never made.

A new field, or a new install or restart setting, is added here in the slice that brings it; check() refuses a field
it doesn't know. An Invalid error names the section and field, never the value."""
import datetime, math, re

from . import connections, general

BOOL, INT, VERSION, DAY, SIZE, QUARTER = "bool", "int", "version", "day", "size", "quarter"   # an enum is a tuple of words

ARCHES = ("x86_64", "aarch64", "armv7l", "other")
STAGES = ("beta", "none")
ROLES = ("admin", "admin, second factor needed", "not an admin")
PROFILE_ROLES = ("owner", "editor", "viewer")
# the event kinds (docs/importers.md's `k` row); a kind not here is counted as "other"
EVENT_KINDS = ("lab", "labitem", "imaging", "study", "procedure", "immunization", "visit", "stay", "med", "document",
               "letter", "message", "appt_msg", "auto_msg", "claim", "rx")
IMPORT_ORIGINS = ("build", "dataset", "upload", "manual", "sync")
# every importer's NAME, records.FORMAT and routes_manual.NAME (tests/test_diagnostic.py keeps it so)
IMPORT_FORMATS = ("apple-health", "bcbs", "carespace", "ccda", "claims-csv", "csv", "epic-mychart", "fhir", "manual",
                  "payments-csv", "pdf-labs", "sanguity", "sanguity-data", "uhc")

FIELDS = {
    "sanguity": {"version": VERSION, "stage": STAGES, "schema": INT, "deployment": tuple(general.KINDS),
                 "python": VERSION, "sqlite": VERSION, "arch": ARCHES, "made": DAY, "connected_sources": BOOL},
    "server": {"role": ROLES, "https_builtin": BOOL, "url_base_set": BOOL, "public_addresses": INT, "public_https": BOOL,
               "trusted_proxies": ("none", "some", "all"), "proxy_set": BOOL, "proxy_scheme": ("http", "socks5"),
               "blocked_hosts": INT, "sign_in_provider": BOOL, "oidc_only": BOOL, "notification_server": BOOL,
               "ocr_languages": INT, **{f"connections.{s}": INT for s in connections.STATES}, "demo_profile": BOOL},
    "accounts": {"accounts": INT, "admins": INT, "second_factor": INT, "two_factor_required": BOOL},
    "backups": {"scheduled": BOOL, "keep": INT, "late": BOOL, "last_ok": BOOL, "days_since_last": INT, "encrypted": BOOL},
    "profile": {"role": PROFILE_ROLES, "shared_with": INT, "share_links": INT,
                **{f"events.{k}": INT for k in EVENT_KINDS + ("other",)},
                **{k: INT for k in ("lab_series", "lab_results", "medications_own", "payments", "bills", "plan_years",
                                    "journal", "followups", "records_requests", "documents", "insurance_cards",
                                    "imports_undone")},
                **{f"imports.origin.{o}": INT for o in IMPORT_ORIGINS + ("other",)},
                **{f"imports.format.{f}": INT for f in IMPORT_FORMATS + ("other",)},
                "phone_watch": BOOL, "phone_watch_days": INT,
                **{f"connections.{s}": INT for s in connections.STATES}},
    # filled by the page (slice 2), defined here so the route serves it
    "browser": {"browser": ("Firefox", "Chrome", "Edge", "Safari", "Samsung Internet", "other"), "browser_major": INT,
                "os": ("Windows", "macOS", "iOS", "iPadOS", "Android", "Linux", "ChromeOS", "other"),
                "viewport": SIZE, "screen": SIZE, "pixel_ratio": QUARTER, "touch": BOOL,
                "color_scheme": ("light", "dark", "no-preference"), "theme": ("system", "light", "dark"),
                "reduced_motion": BOOL, "forced_colors": BOOL, "contrast": ("no-preference", "more", "less", "custom"),
                "standalone": BOOL, "service_worker": BOOL, "cookies": BOOL, "offline_records": BOOL},
}


class Invalid(ValueError):
    """A report that isn't only typed fields; its message is the section and field, never the value."""


# [0-9], not \d (which takes any script's digits); fullmatch, so no trailing newline gets through
_VERSION = re.compile(r"[0-9]+\.[0-9]+(\.[0-9]+)?(-rc\.[0-9]+)?")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SIZE = re.compile(r"[0-9]{2,5}x[0-9]{2,5}")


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


_OK = {BOOL: _bool, INT: _int, VERSION: _version, DAY: _day, SIZE: _size, QUARTER: _quarter}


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
        if name == "profiles":
            if type(values) is not list:
                raise Invalid(name)
            for one in values:
                _section("profiles", FIELDS["profile"], one)
        elif type(name) is str and name != "profile" and name in FIELDS:
            _section(name, FIELDS[name], values)
        else:
            raise Invalid("report")
    return report


def public_fields():
    """FIELDS for JSON: each fixed list as a list."""
    return {s: {f: list(k) if isinstance(k, tuple) else k for f, k in fields.items()} for s, fields in FIELDS.items()}
