#!/usr/bin/env python3
"""Receiver for the phone apps' uploads, on one address: Life Dashboard webhooks (Health Connect on Android; Apple
Health on iPhone, the same payload with "source": "healthkit_ios", its HRV Apple's SDNN, kept apart from Health
Connect's RMSSD), and Health Auto Export (Apple Health, iPhone) REST API automations (#148), now for what only it sends.

- Verifies X-Signature (HMAC-SHA256 of the raw body; Life Dashboard), or the secret itself sent as
  "Authorization: Bearer <secret>" (Health Auto Export, which can add a header but not sign), with one profile's
  secret (below), which says whose upload it is. An upload with neither header, or a wrong bearer secret, is refused
  before its body is read; an address that sent BAD_FREE bad signatures in 15 minutes waits before the receiver reads
  another signed body from it, the waits doubling up to 15 minutes, as for sign-ins (#222). Wrong bearer secrets are
  counted apart (#1221.3): past BAD_FREE they are answered 429, and they never hold up a signed upload. An address is
  the peer's, or behind a reverse proxy named in RECEIVER_TRUSTED_PROXIES, the one X-Forwarded-For says it saw
  (#1221.3; none named, the default: the peer's, as before). At most
  PREAUTH_READS (4) signed bodies are read at once before their signature is checked (more are answered 503, saying
  why), a connection that sends nothing for 30 seconds is closed, and an unchecked body that, after those 30 seconds,
  averages under PREAUTH_RATE (16 KB a second) is answered 408 and closed, however steadily it trickles (#1221.2).
  A signed body that never arrives whole (too slow, silent, or ended by its caller) is a bad signature for its
  address too. So the memory unchecked uploads take is bounded (four 32 MB bodies at most), but they can still be
  made to wait: one address sending 16 KB a second on each of four connections (bodies over about 7 MB, so fewer
  than BAD_FREE end in any 15 minutes), or about eight addresses sending nothing, can keep the four reads busy and
  signed uploads answered 503 for as long as they keep at it; uploads with a bearer secret are never held up by them.
  At most AUTH_READS (4) uploads whose secret is right are read and parsed at once, SLOT_READS (2) of them one
  profile's, a bearer one's body paced as an unchecked one's; more are answered 503 too (#1482). An upload waiting to be folded in is queued as where it's
  archived, and the worker reads it from there: no body is held in memory past its archive (#1482).
- An upload a profile already has (the same bytes; the newest 10,000 a profile) is answered "ok" and not archived or
  queued again (#1481).
- Archives every payload, gzipped, under <slot>/raw/YYYY/MM/DD/ (the source of truth).
- Folds records into an SQLite database following docs/webhook.md:
  dedupe on uuid / sequence, bucket replace-vs-combine, deletions.
- A day's totals (steps, distance, calories) are kept per sender, the Android app, an iPhone or another sender, an
  upload's sequence compared only with its own sender's for that day, since each install counts its own (#1944). The
  day's figures take each total from one sender, never two added (both may count the same steps): Health Connect's,
  as below, else the iPhone's, else another sender's, of several the one whose name sorts first.
- Health Auto Export's JSON ({"data": {"metrics": [...], "workouts": [...]}}) is kept reading by reading, keyed by
  metric, source and time (a whole sleep night by source and day, a workout by start, end and type), so repeated and
  overlapping uploads count once; days are each reading's own local date. The day's figures are made with the Apple
  Health importer's own mapping and aggregation (server/importers/apple_health.py), so an iPhone gives the same
  Health tab as an uploaded export.xml, HRV as SDNN. On a day both apps sent one metric, Health Connect's value wins.
- Blood glucose from both apps (#181, server/glucose.py): every reading kept, meter readings passed on as they are,
  a continuous glucose monitor's summarised per day (average, low, high, hours with readings, time in ranges, and
  each hour of the day's count and percentiles for the 24-hour profile, #303).
- Home blood pressure (#180) and body temperature (#184) are kept reading by reading from both apps, a reading sent
  again (or by both) counted once, and summed up by day; the summary lists the readings too.
- ECG recordings and irregular rhythm notifications from Health Auto Export (#182, server/ecg.py): each one kept by its
  key (sent again: once), listed in the summary's "ecg"; a recording's samples written beside the summary as a file of
  its own, ecg/<16 hex>.json.gz, sealed, which the app reads when its drawer opens. Health Connect has no ECG type.
- Medication doses from Health Auto Export (#235, server/med_log.py): Apple Health's Medications dose events (iOS 26
  and later, the app's "medications" list), each kept by its medication, time and scheduled time (sent again: once),
  only while marked Taken or Skipped (another status, such as Not Logged, takes it out again), listed in the summary's
  "med_doses". Health Connect has no dose events.
- A workout's heart rate (#197, server/hrzones.py): Health Auto Export's readings during it (or only its average and
  maximum), Health Connect's heart rate samples in the session's time; kept as seconds at each bpm, so the app works
  out the zones for whatever maximum heart rate applies.
- Writes per-day summaries for Sanguity: $DATA/public/daily.json, or public/profiles/<slot>/daily.json; and, beside
  $KEYS_FILE (the one folder the app necessarily shares), when it last wrote each slot's (receiver-status.json, #1619:
  slots and times only), so the app can say when it reads another watch folder than this one; and beside each
  summary, received.json (#1914, sealed: {"version": 1, "received": unix time}), when the last upload that changed
  anything came, which only an upload sets (a summary written again without one leaves it), for "Received" and "synced".
- Menstrual cycle records (#183, server/cycle.py) only for a profile whose owner turned cycle tracking on ("cycle" in
  $KEYS_FILE): for any other they are taken out of the upload before it is archived, so they are never kept at all.
  Sexual activity is taken out of every upload. A profile's cycle records are in public/.../cycle.json, never in
  daily.json; turning tracking off, or asking for them to be deleted, deletes them here and in every archived upload.
- Backups (#227, server/backup.py): the app reads this folder read-only and takes each watch.db and raw/ into its
  backups. Restoring one leaves them in keys/restore/ (the one folder here the app writes); on start, before anything
  else, apply_restore() moves what is here to $DATA/before-restore-<time>/ and the backup's in. That folder is
  deleted $RESTORE_KEEP_DAYS (30) days after the restore (restore_sweep, #593). A backup with none of this folder's
  data leaves it as it is, but for the slots its restore.json lists as "aside" (#1189: today's profile N, another than
  the backup's), which go to that folder alone.

One secret per profile (#46). The app makes each profile's secret on its Settings page and writes them all, sealed,
to $KEYS_FILE (server/watch_keys.py); an upload goes to the profile whose secret signed it. Each profile has a slot:
"" is the receiver's top folder ($DATA/watch.db, $DATA/raw/, public/daily.json), as before #46; any other is the
profile's id, with its own $DATA/profiles/<slot>/watch.db and raw/, and public/profiles/<slot>/daily.json. The
install's single secret from before, $SECRET_FILE, still works for slot "" until that profile (the first) makes one
of its own in the app ("legacy": false in $KEYS_FILE), and always while there's no $KEYS_FILE. A profile deleted in
the app is listed under "deleted" in $KEYS_FILE, and everything its slot keeps is deleted here (slot_sweep, #588);
its secret is gone from the file already, and its id is never a profile's again. An upload whose secret goes while
it's being kept is taken out again and refused. A slot no profile reads ("slots" in $KEYS_FILE) and no secret uploads
to (one a profile deleted before #588 left) is deleted $SLOT_GRACE_DAYS (7) days after it's first found so
(orphan_sweep, #593), at start and hourly after; nothing is taken while $KEYS_FILE doesn't say which slots are read.

Encrypted at rest with the app's key ($SANGUITY_KEY_FILE, see server/crypto.py): every file here is sealed, so
it runs on the app's image and imports server.crypto. The database is kept in memory and saved as a sealed
snapshot, $DATA/watch.db, once uploads have been folded in; on start it is loaded back and the uploads archived
since the last snapshot are folded in again (a crash loses nothing raw/ holds). Plaintext files from before
encryption, and files sealed with an older key, are re-sealed with the current key on start.

Run:  python3 receiver.py            (serve on :8080)
      python3 receiver.py --reprocess (rebuild watch.db and daily.json from raw/; with the receiver stopped)
"""
import bisect, gzip, io, hashlib, hmac, ipaddress, json, math, os, queue, re, shutil, sqlite3, sys, threading, time, traceback, zlib
from datetime import datetime, timedelta, timezone, date as Date
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (HERE, os.path.dirname(HERE)):   # /app in the container, the repository's root otherwise
    if os.path.isfile(os.path.join(_d, "server", "crypto.py")):
        sys.path.insert(0, _d)
        break
os.environ.setdefault("SANGUITY_KEY_FILE", "/run/secrets/sanguity/data_key")
from server import crypto   # noqa: E402  (the app's own encryption and key file)
from server.importers import apple_health as ah   # noqa: E402  (Apple Health's mapping, for Health Auto Export)
from server import glucose   # noqa: E402  (blood glucose, meters and CGMs, #181)
from server import cycle   # noqa: E402  (menstrual cycle tracking, opt-in, #183)
from server import ecg   # noqa: E402  (ECG recordings and irregular rhythm notifications, #182)
from server.nesting import depth   # noqa: E402  (how deep an upload nests, counted before anything parses it)
from server import hrzones   # noqa: E402  (a workout's heart rate, #197)
from server.importers import common as importers_common   # noqa: E402  (json_cost_bytes: what a parse would take)
from server import security   # noqa: E402  (the app's own throttle, for bad signatures, #222)

DATA = os.environ.get("DATA", "/data")
SECRET_FILE = os.environ.get("SECRET_FILE", "/run/secret/watch_secret")
KEYS_FILE = os.environ.get("KEYS_FILE") or os.path.join(DATA, "keys", "receiver-secrets.json")
# (#1121) the receiver's settings changed on the app's Settings → Install (#1173: Phone receiver's, Backups'): the app copies them here, beside
# the secrets, as the app starts and at Restart now (server/server_settings.py). Read once, as the receiver starts;
# settings_watch restarts it when the file changes. (#1158) The app's copy alone: the environment sets none of them.
SETTINGS_FILE = os.path.join(os.path.dirname(KEYS_FILE), "receiver-settings.json")


def _settings_sig():
    try:
        st = os.stat(SETTINGS_FILE)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


SETTINGS_SIG = _settings_sig()   # (before the read: a change while reading is a change seen)
GIVEN = _read_settings()


def _zone_given():
    """The time zone the app copied here, where this machine's time zone database knows it; else None."""
    name = GIVEN.get("TZ")
    if not isinstance(name, str) or not name:
        return None
    try:
        ZoneInfo(name)
        return name
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC" if name == "UTC" else None


DEFAULT_TZ = _zone_given() or "UTC"
PORT = int(os.environ.get("PORT", "8080"))
MAX_BODY = 32 * 1024 * 1024
BAD_FREE = 10   # bad signatures or secrets an address may send in 15 minutes before it waits (#222)
IDLE = 30   # (#1221.2) seconds a connection may send nothing before it's closed
MOST_CONNECTIONS = 256   # connections served at once, each on a thread of its own (the all-in-one container's app needs threads too); the next ones are closed
HEAD_SECONDS = 60   # a request's head is all here within this, however steadily it comes (a body is read_paced's)
REFUSED_SAID = 60   # seconds between two log lines about connections closed for the most
MIN_FREE = 256 * 1024 ** 2   # room a disk keeps before an upload is taken (an upload may need 4 times its own size)
PARSE_MEMORY = 768 * 1024 ** 2   # most memory an upload's parse is estimated to take (at 32 MB, honest uploads are estimated at 15 to 21 times their size; they take 5 to 9)
PREAUTH_READS = 4   # (#1221.2) signed bodies read at once before their signature is checked; more are answered 503
PREAUTH_RATE = 16 * 1024   # (#1221.2's review) bytes a second an unchecked body must average after IDLE's grace, else 408
AUTH_READS = 4   # (#1482) uploads with a right secret read and parsed at once; more are answered 503
SLOT_READS = 2   # (#1482) of those, at most this many for one profile, so its slow uploads can't hold up another's


def _days(name, default):
    """A number of days from the app's copy (#1121), in seconds; the default when it has none, or it's unreadable or
    below zero."""
    try:
        v = float(GIVEN.get(name) or default)
    except (TypeError, ValueError):
        v = default
    return (v if 0 <= v < 1e6 else default) * 86400   # (NaN isn't >= 0)


SLOT_GRACE = _days("SLOT_GRACE_DAYS", 7)   # a slot nothing names is deleted this long after it's first found (#593)
RESTORE_KEEP = _days("RESTORE_KEEP_DAYS", 30)   # a before-restore-<time>/ folder is deleted this long after (#593)


def trusted_proxies(text):
    """(#1221.3) The reverse proxies named in the app's copy (RECEIVER_TRUSTED_PROXIES: addresses and networks,
    comma-separated, as the app checked them): [network]. One it can't read is left out, as is one that is every
    address; none (the default): [], X-Forwarded-For believed from nobody, as before."""
    out = []
    for item in text.split(",") if isinstance(text, str) else ():
        try:
            n = ipaddress.ip_network(item.strip())
        except ValueError:
            continue
        if n.prefixlen and n not in out:
            out.append(n)
    return out


PROXIES = trusted_proxies(GIVEN.get("RECEIVER_TRUSTED_PROXIES"))


def _address(text):
    try:
        a = ipaddress.ip_address(text.strip().split("%")[0])
    except ValueError:
        return None
    return a.ipv4_mapped or a if a.version == 6 else a


def caller(peer, forwarded):
    """(#1221.3) The address an upload is counted by: its peer's, unless the peer is one of PROXIES; then the last
    address in X-Forwarded-For (forwarded: each such header's text) that isn't one of them, the one the nearest proxy
    saw (what a caller wrote in front of it isn't believed), else the peer's."""
    def trusted(a):
        return a is not None and any(a in n for n in PROXIES)
    if not trusted(_address(peer)):
        return peer
    for hop in reversed([h for f in forwarded for h in f.split(",")]):
        a = _address(hop)
        if a is None:
            break   # not an address: nothing further left of it is believed either
        if not trusted(a):
            return str(a)
    return peer


class BadSignatures(security.Throttle):
    """Bad signatures per address (#222), in memory: after BAD_FREE inside the window, the address waits (30 seconds,
    doubling, at most 15 minutes) before another signed body is read; wrong bearer secrets on keys of their own
    ("bearer:", #1221.3), which answer the next wrong one 429 and never hold up a signed upload. A restart forgets
    them. A phone still signing with the secret from before one was made again in the app is refused either way; given
    the new one, it waits at most 15 minutes. A right bearer secret is known before the body is read, so it's never held up."""
    FREE = {"ip": BAD_FREE, "bearer": BAD_FREE}


throttle = BadSignatures()
reading = threading.BoundedSemaphore(PREAUTH_READS)   # (#1221.2) up to 128 MB held by callers not yet known
authed = threading.BoundedSemaphore(AUTH_READS)   # (#1482) and by those known, as they're read, parsed and archived
_reads, _reads_lock = {}, threading.Lock()   # (#1482) {slot: how many of AUTH_READS its uploads hold}


def take_read(slot):
    """(#1482) One of AUTH_READS for an upload to a slot; False when all are taken, or SLOT_READS by that slot."""
    with _reads_lock:
        if _reads.get(slot, 0) >= SLOT_READS or not authed.acquire(blocking=False):
            return False
        _reads[slot] = _reads.get(slot, 0) + 1
        return True


def give_read(slot):
    with _reads_lock:
        _reads[slot] -= 1
        if not _reads[slot]:
            del _reads[slot]
        authed.release()


def reads_held():
    """(#1482) How many of AUTH_READS uploads hold now."""
    with _reads_lock:
        return sum(_reads.values())
BUSY = b"Too many uploads are being checked at once. Try again in a minute."
FULL = b"The server's disk is nearly full, so the upload was not kept. It will be taken once there is room."
TOO_BIG = b"The upload would take more of the server's memory to read than health data does, so it was not read."
SLOW = b"The upload came in too slowly, so it was stopped. Try again on a better connection."


class TooSlow(Exception):
    """An unchecked body that fell behind PREAUTH_RATE."""


def read_paced(sock, rfile, n, silent=IDLE):
    """(#1221.2's review) n bytes of an unchecked body, or TooSlow once fewer have come than PREAUTH_RATE a second
    after IDLE seconds: so within IDLE + n / PREAUTH_RATE (about 35 minutes for 32 MB), however steadily it trickles.
    The per-read timeout alone let a byte every 29 seconds hold a pre-auth read for good. silent: the handler's own
    timeout, which still closes one that sends nothing that long (TimeoutError, as before). None: the caller closed or
    reset the connection before the body was all here."""
    start, parts, got = time.monotonic(), [], 0
    try:
        while got < n:
            left = start + IDLE + got / PREAUTH_RATE - time.monotonic()
            if left <= 0:
                raise TooSlow
            sock.settimeout(min(silent, left))
            try:
                part = rfile.read1(min(n - got, 64 * 1024))
            except TimeoutError:
                if time.monotonic() >= start + IDLE + got / PREAUTH_RATE:
                    raise TooSlow from None
                raise   # silent past the handler's timeout: closed by handle_one_request, as before
            except OSError:   # the caller reset it: nobody to answer (counted by the caller, as a bad try)
                return None
            if not part:
                return None   # the caller closed it before its body was all here
            parts.append(part)
            got += len(part)
    finally:
        try:
            sock.settimeout(silent)
        except OSError:
            pass
    return b"".join(parts)

SAMPLE_TYPES = {  # payload key -> value field(s)
    "heart_rate": ("bpm", None),
    "resting_heart_rate": ("bpm", None),
    "heart_rate_variability": ("heart_rate_variability_millis", None),
    "oxygen_saturation": ("percentage", None),
    "respiratory_rate": ("rate", None),
    "skin_temperature": ("delta_celsius", None),
    "body_temperature": ("celsius", None),
    "blood_pressure": ("systolic", "diastolic"),
    "weight": ("kilograms", None),
    "body_fat": ("percentage", None),
    "lean_body_mass": ("kilograms", None),
    "bone_mass": ("kilograms", None),
    "body_water_mass": ("kilograms", None),
    "basal_metabolic_rate": ("kilocalories_per_day", None),
    # cardio fitness (#226): Health Connect's Vo2MaxRecord, its value field named after the record's property
    # (vo2MillilitersPerMinuteKilogram) as Life Dashboard names the others ("kilocalories_per_day"); inferred, not seen
    "vo2_max": ("vo2_milliliters_per_minute_kilogram", None),
}
LB = 2.20462
ASLEEP = {"sleeping", "light", "deep", "rem"}

# Health Auto Export metric name -> the HealthKit type it reads, then mapped as the Apple Health importer maps it
HAE_QUANTITY = {
    "step_count": "HKQuantityTypeIdentifierStepCount",
    "walking_running_distance": "HKQuantityTypeIdentifierDistanceWalkingRunning",
    "active_energy": "HKQuantityTypeIdentifierActiveEnergyBurned",
    "heart_rate": "HKQuantityTypeIdentifierHeartRate",
    "resting_heart_rate": "HKQuantityTypeIdentifierRestingHeartRate",
    "heart_rate_variability": "HKQuantityTypeIdentifierHeartRateVariabilitySDNN",
    "heart_rate_variability_sdnn": "HKQuantityTypeIdentifierHeartRateVariabilitySDNN",
    "blood_oxygen_saturation": "HKQuantityTypeIdentifierOxygenSaturation",
    "respiratory_rate": "HKQuantityTypeIdentifierRespiratoryRate",
    "weight_body_mass": "HKQuantityTypeIdentifierBodyMass",
    "body_mass": "HKQuantityTypeIdentifierBodyMass",
    "body_fat_percentage": "HKQuantityTypeIdentifierBodyFatPercentage",
    "lean_body_mass": "HKQuantityTypeIdentifierLeanBodyMass",
    "vo2_max": "HKQuantityTypeIdentifierVO2Max",   # cardio fitness (#226)
}
HAE_UNITS = {"rate": {"bpm": 1, "breaths/min": 1}, "count": {"steps": 1},   # spellings besides HealthKit's own
             "vo2": {"ml/(kg·min)": 1, "ml/(kg*min)": 1, "ml/kg/min": 1, "ml/kg·min": 1, "mL/(kg·min)": 1, "mL/kg/min": 1}}
HAE_STAGE = {   # a sleep segment's "value" -> the receiver's stage; in bed overlaps the others and isn't sleep
    "core": "light", "deep": "deep", "rem": "rem", "awake": "awake", "asleep": "sleeping", "unspecified": "sleeping",
    "in bed": None, "inbed": None}

# ---- home readings kept one by one (#180, #184): blood pressure and body temperature, from both phone apps
HAE_VITALS = {"blood_pressure", "body_temperature"}   # Health Auto Export metrics kept reading by reading (Store._hae_vitals)
VITALS_META = ah.VITALS_META   # the daily summary of them, after the other metrics (shared with export.xml, #223)
HAE_TEMP = {"degc": "C", "°c": "C", "c": "C", "cel": "C", "degf": "F", "°f": "F", "f": "F", "[degf]": "F"}   # a unit's spellings
APP = {"health_connect": "Health Connect", "health_auto_export": "Apple Health"}   # which phone app sent a reading
# Life Dashboard for iPhone (2026-12-06): the Android app's payload, with this source; an upload with none is Android's
IOS = "healthkit_ios"
LD_SOURCES = ("health_connect", IOS, None)   # (#1701) the glucose backfill's alone: _ingest takes any sender's (R4)
SENDER_MAX = 64   # (#1943) characters of another sender's source kept as its samples' app
# (#1944) the Android app's daily totals' sender (totals.sender, never NULL in its key): sender() never gives it to another
ANDROID = "health_connect"
SDNN = "heart_rate_variability_sdnn"   # an iPhone's HRV buckets: Apple Health's SDNN, kept apart from Health Connect's RMSSD
HRV_UNKNOWN = "heart_rate_variability_unknown"   # (#1701) another sender's without a method: kept, on no line (R28)
HRV_BUCKET = {"rmssd": "heart_rate_variability", "sdnn": SDNN, "unknown": HRV_UNKNOWN}   # an HRV bucket's type by method


def hrv_method(p, r):
    """(#1701, R28) How an HRV record or bucket is read: by its own "method", else by the upload's source: Health
    Connect's (or an upload's without one) RMSSD, an iPhone's SDNN, another sender's unknown, on neither line."""
    if isinstance(r, dict) and r.get("method") in ("rmssd", "sdnn"):
        return r["method"]
    return "sdnn" if p.get("source") == IOS else "rmssd" if p.get("source") in ("health_connect", None) else "unknown"


def sender(p):
    """(#1943) Which phone app an upload's samples came from, as samples.app keeps it: None for the Android app's (source
    "health_connect", or none), IOS for an iPhone's, else another sender's own source (#1701, R4) as a short label:
    without direction controls (server/bidi.py's) or other invisible characters, spaces run together, cut to SENDER_MAX
    characters. "" when it has no words left, isn't a string, or would read as one of the phone apps' own keys: its
    readings are then "Another app", never Health Connect's or Apple Health's."""
    s = p.get("source")
    if s is None or s == "health_connect":
        return None
    if s == IOS:
        return IOS
    if not isinstance(s, str):
        return ""
    s = s[:SENDER_MAX * 4]   # (enough for the label: what follows isn't read, however long the source)
    s = " ".join("".join(c for c in s if c.isprintable() or c.isspace()).split())[:SENDER_MAX].strip()
    return "" if s in (IOS, *APP) else s


def app_name(key):
    """(#1943) A home reading's app as the page shows it (_readings' key): Health Connect, Apple Health, or another
    sender's, "Another app: <its source>"."""
    return APP[key] if key in APP else f"Another app: {key}" if key else "Another app"


def ld_app(app):
    """(#1966) A Life Dashboard Protocol sender (sender()'s) as the glucose and cycle tables' app column keeps it, beside
    Health Auto Export's "hae": "hc" for the Android app's (as every one sent this way was before), IOS for an iPhone's,
    else another sender's cleaned source; "" for one that would read as "hc" or "hae", so it's never taken for theirs."""
    return "hc" if app is None else "" if app in ("hc", "hae") else app


def number(v):
    """A reading's value as a float, or None when it isn't a number."""
    if isinstance(v, dict):   # Health Auto Export may send {"qty": 72, "units": "bpm"}
        v = v.get("qty")
    if isinstance(v, bool):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):   # OverflowError: a whole number past the largest float
        return None
    return v if v == v and abs(v) != float("inf") else None


SEQ_MAX = 2 ** 53 - 1   # (#1701) the largest sequence an upload can carry (the Life Dashboard Protocol's R31)


def sequence(v):
    """(#1701) An upload's sequence as the Life Dashboard Protocol's R31 reads it: a whole number from 0 to 2^53 - 1
    (1845.0 is 1845), else None, as if none was sent: a word, a fraction, a negative, true, or one past 2^53 - 1."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not v.is_integer()):
        return None
    return int(v) if 0 <= v <= SEQ_MAX else None


def totals_sent(p, kept):
    """(#2043) The days of kept ({day: (sequence, its four figures)}) a phone app's upload sent just so: with that
    sequence (0 where an older version kept none, as of 41.0) and those figures. A test upload, never folded in, sent none."""
    if p.get("test"):
        return set()
    seq, days = p.get("sequence"), p.get("daily_totals")
    seqs = {number(seq) or 0} | (set() if isinstance(seq, int) else {0})
    return {t["date"] for t in (days if isinstance(days, list) else ())
            if isinstance(t, dict) and isinstance(t.get("date"), str) and t["date"] in kept
            and kept[t["date"]][0] in seqs
            and kept[t["date"]][1] == [number(t.get(k)) for k in ("steps", "distance_meters", "active_calories", "total_calories")]}


# (#1701) A signed upload as the Life Dashboard Protocol reads JSON (R29, R39, R42), before anything of it is kept; and
# any upload's nesting, before anything parses it: python:alpine gives a thread 1 MiB of stack, and the parser recursing
# into about 8,000 levels ran out of it, which ended the receiver (and the all-in-one image's app with it)
MAX_DEPTH = 64   # arrays and objects inside each other, the upload's own object the first


def strict_json(body):
    """(#1701) A signed upload as the Life Dashboard Protocol reads it: a JSON object in UTF-8 (a byte order mark in
    front skipped), nested at most MAX_DEPTH deep, without NaN or Infinity, a number no double holds, half a surrogate
    pair or a name twice in one object. Else ValueError, and nothing of it is kept. Python's parser takes all of those."""
    def refuse(*_):
        raise ValueError("not JSON as the Life Dashboard Protocol reads it")

    def finite(text):
        v = float(text)
        return v if math.isfinite(v) else refuse()

    def whole(text):
        v = int(text)   # (more than 4,300 digits: ValueError)
        return v if abs(v) <= SEQ_MAX else finite(text)   # past 2^53, a double's: none holds a 1 and 400 zeros

    def once(pairs):
        d = dict(pairs)
        return d if len(d) == len(pairs) else refuse()

    text = body.decode("utf-8").removeprefix("\ufeff")
    if depth(text) > MAX_DEPTH:
        refuse()
    p = json.loads(text, parse_constant=refuse, parse_float=finite, parse_int=whole, object_pairs_hook=once)
    json.dumps(p, ensure_ascii=False).encode("utf-8")   # half a surrogate pair, in a name or a value: UnicodeEncodeError
    return p if isinstance(p, dict) else refuse()


AN_OBJECT = re.compile(r"[ \t\n\r]*\{")   # what a JSON object starts with: JSON's white space, then its brace


def bearer_json(body):
    """(#1701) A bearer upload (Health Auto Export's), read as before but for this, checked before anything parses it:
    ValueError when it nests past MAX_DEPTH or isn't a JSON object, else None (cycle.keep then parses it, and answers
    400 to what isn't JSON, as before). Decoded as json.loads decodes bytes."""
    text = body.decode(json.detect_encoding(body), "surrogatepass")
    if depth(text) > MAX_DEPTH or not AN_OBJECT.match(text):
        raise ValueError("nested past MAX_DEPTH, or not a JSON object")


def protocol_1(p):
    """(#1701) Whether a signed upload is the Life Dashboard Protocol's 1.x: without "protocol", with null (R30), or with
    one whose major is 1, such as "1.1". Another major isn't read as 1.x (R11): answered 400 (R16), nothing kept."""
    v = p.get("protocol")
    return v is None or (isinstance(v, str) and v.split(".")[0] == "1")


def refusal(body, signed):
    """(#1701) Why an upload whose secret is right is answered 400 before anything of it is kept, or None. Nested past
    MAX_DEPTH or not a JSON object, either kind; a signed one (R29, R39, R42) read as the Life Dashboard Protocol reads
    it, and of its 1.x (R11, R16). What the strict parse made of it goes here, before cycle.keep reads it again."""
    try:
        if not signed:
            bearer_json(body)
        elif not protocol_1(strict_json(body)):
            return "of another major version of the Life Dashboard Protocol"
    except ValueError:
        return ("that isn't JSON as the Life Dashboard Protocol reads it" if signed else
                "nested past 64 levels, or that isn't a JSON object")
    return None


DAY = re.compile(r"\d{4}-\d\d-\d\d")   # a daily total's date


def stages_of(v):
    """A night's sleep stages as kept: objects only, each with its stage's name and length (a number, or none)."""
    return [{"stage": s.get("stage") if isinstance(s.get("stage"), str) else None,
             "duration_seconds": number(s.get("duration_seconds"))}
            for s in (v if isinstance(v, list) else ()) if isinstance(s, dict)]


def pulse_of(r):
    """A blood pressure reading's pulse (bpm), when the app sent one with it."""
    for k in ("pulse", "pulse_bpm", "bpm", "heart_rate"):
        if (v := number(r.get(k))) is not None:
            return v
    return None


def compact(v):
    """128.0 -> 128, 36.65 -> 36.65: the summary's numbers as short as they can be written."""
    v = round(v, 2)
    return int(v) if v == int(v) else v


def log(*a):
    print(datetime.now().isoformat(timespec="seconds"), *a, flush=True)


def unit_shown(unit):
    """A unit the phone sent, for the log only if it looks like one (#592): short, letters, digits and unit marks; any
    other text from the payload isn't written."""
    return repr(unit) if isinstance(unit, str) and re.fullmatch(r"[A-Za-z0-9/%.·°µ^ _-]{1,16}", unit) else "(not shown)"


def quiet(e):
    """An exception as the log says it (#592): its type and the line it was raised at, never its message nor a
    traceback's, as the app's QuietTracebacks: a payload that doesn't parse can be quoted in both (a reading's value,
    a medication's name)."""
    tb = traceback.extract_tb(e.__traceback__) if e is not None else []
    where = f" at {os.path.basename(tb[-1].filename)}:{tb[-1].lineno} in {tb[-1].name}" if tb else ""
    return f"{type(e).__name__}{where} (its message isn't logged: it may quote health data)"


def secret():
    """The install's single secret from before #46 (slot ""), or None."""
    try:
        with open(SECRET_FILE, "rb") as f:
            return f.read().strip() or None
    except FileNotFoundError:
        return None


_keys = {"sig": False, "doc": None, "said": None}


def keys():
    """[(slot, secret)] the receiver takes now: every profile's from $KEYS_FILE (read again when it changes), and
    the install's single secret for slot "" while that's still in use. (#1712) A file there that can't be read takes
    nothing new: see _unreadable."""
    try:
        st = os.stat(KEYS_FILE)
        sig = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        sig = None
    except OSError as e:   # there, but not to be looked at (its folder's permissions)
        return _unreadable(e)
    if sig != _keys["sig"]:
        doc = None
        if sig is not None:
            try:
                doc = json.loads(crypto.read_file(KEYS_FILE))
                if not isinstance(doc, dict):
                    raise ValueError("not a secrets file")
            except Exception as e:   # unreadable: try again next time
                return _unreadable(e)
        _keys.update(sig=sig, doc=doc, said=None)
    return _from(_keys["doc"])


def _unreadable(e):
    """(#1712) The secrets file is there but can't be read (damaged, sealed with a key the key file lacks, not the
    app's, not a file): the secrets read from it last stay in force; with none read yet, every upload is refused. Never
    the retired shared secret (slot "") in their place: that's taken only while there's no secrets file at all (an
    install from before #46). Said once until it's read again, by the error's type alone (never a secret)."""
    kept = isinstance(_keys["doc"], dict)
    said = (f"can't read the secrets file {KEYS_FILE} ({type(e).__name__}): "
            + ("keeping the secrets read from it last until it can be read" if kept
               else "refusing every upload until it can be read"))
    if _keys["said"] != said:
        _keys["said"] = said
        log(said)
    return _from(_keys["doc"]) if kept else []


def _from(doc):
    out = []
    if isinstance(doc, dict):
        ps = doc.get("profiles")
        for p in ps if isinstance(ps, list) else []:
            if not isinstance(p, dict):
                continue
            slot, sec = str(p.get("slot", "")), p.get("secret")
            if (slot == "" or slot.isdigit()) and isinstance(sec, str) and sec:
                out.append((slot, sec.encode()))
    if not isinstance(doc, dict) or doc.get("legacy", True):
        if (old := secret()):
            out.append(("", old))
    return out


def slot_dir(slot):
    return DATA if slot == "" else os.path.join(DATA, "profiles", slot)


def summary_file(slot):
    if slot == "":
        return os.path.join(DATA, "public", "daily.json")
    return os.path.join(DATA, "public", "profiles", slot, "daily.json")


def slots_on_disk():
    """"" and every profile slot that has a folder."""
    top = os.path.join(DATA, "profiles")
    return [""] + sorted((n for n in (os.listdir(top) if os.path.isdir(top) else ()) if n.isdigit()), key=int)


def parse_t(s):
    """An upload's time; None in year 1 or 9999 (#1486)."""
    return within(datetime.fromisoformat(s.replace("Z", "+00:00")))


def within(t):
    """(#1486) A time, or None in year 1 or 9999: any offset can carry those past the calendar's ends, where its day or
    UTC can't be worked out, and the whole upload failed."""
    return None if t is None or t.year in (1, 9999) else t


def zone(name):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name in ("UTC", "Etc/UTC"):   # a system without a time zone database (Windows without tzdata)
            return timezone.utc
        raise


def known_zone(name):
    """zone(name), or None for a name that isn't a time zone here (or no name at all)."""
    try:
        return zone(name) if name and isinstance(name, str) else None
    except (ZoneInfoNotFoundError, ValueError, OSError):   # (OSError: a folder of the database, such as "America")
        return None


STAMP = "%Y%m%d%H%M%S%f"   # raw/ file names sort by this (YYYY/MM/DD/HHMMSSffffff-...)


def raw_files(slot="", onerror=None):
    """(stamp, path) of every archived upload of a slot, oldest first. onerror: told of a folder it can't list."""
    top = os.path.join(slot_dir(slot), "raw")
    out = []
    for r, _, fs in os.walk(top, onerror=onerror):
        for f in fs:
            if f.endswith(".json.gz"):
                p = os.path.join(r, f)
                out.append(("".join(os.path.relpath(p, top).split(os.sep))[:20], p))
    return sorted(out)


def read_raw(path):
    return gzip.decompress(crypto.read_file(path))   # sealed, or plaintext from before encryption


def damaged(path, e):
    """Whether what failed reading an archived upload is the file's own doing, so no later try reads it: bad gzip, no
    JSON, or a seal that fails its check. Not one that may pass: the disk, memory, a key that isn't there now."""
    if isinstance(e, (gzip.BadGzipFile, EOFError, zlib.error, ValueError, RecursionError)):   # (BadGzipFile is an OSError)
        return True
    if isinstance(e, crypto.KeyError_):
        try:
            return _known_key(path)
        except (OSError, crypto.KeyError_):
            return False
    return False


# an archived upload's path in its raw/, which says when it was archived
RAW_NAME = re.compile(r"[0-9]{4}/[0-9]{2}/[0-9]{2}/[0-9]{12}-[^/]*\.json\.gz")

# a temporary file of _archive's or a rewrite's (crypto.write_file's name beside an upload's; ".tmp" alone: before #521)
RAW_TMP = re.compile(r"[0-9]{12}-[0-9a-f]{12}\.json\.gz(\.[0-9a-f]{12})?\.tmp")


def _in_raw(slot, path):
    """A path in a slot's raw/, as a deletion that waits remembers it."""
    return os.path.relpath(path, os.path.join(slot_dir(slot), "raw")).replace(os.sep, "/")


def _stamp(rel):
    """An archived upload's time from its path in raw/, as raw_files orders them."""
    return rel.replace("/", "")[:20]


def _waited(waiting, rel, stamp):
    """Whether a deletion that's waiting covers this archived upload."""
    return rel in waiting["files"] or stamp < waiting["before"] and \
        any(f == "." or rel.startswith(f + "/") for f in waiting["folders"])


def temp_sweep():
    """At start, before anything writes: the temporary files a stop left in each slot's raw/YYYY/MM/DD/. No link is
    followed or removed."""
    for slot in slots_on_disk():
        top = os.path.join(slot_dir(slot), "raw")
        if os.path.islink(top):
            continue
        for d, _, names in os.walk(top):
            if not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", os.path.relpath(d, top).replace(os.sep, "/")):
                continue
            for name in names:
                p = os.path.join(d, name)
                if RAW_TMP.fullmatch(name) and not os.path.islink(p):
                    try:
                        os.remove(p)
                    except OSError as e:
                        log("couldn't remove a temporary file a stop left", type(e).__name__)


def migrate():
    """Seal what is still plaintext, or sealed with an older key, with the current key, in every slot something is kept
    for (a cycle.json alone under public/profiles/N included, #1189). Returns the count."""
    return sum(_migrate(slot) for slot in slots_found())


def _migrate(slot):
    n = 0
    db = os.path.join(slot_dir(slot), "watch.db")
    if os.path.isfile(db) and not crypto.file_is_encrypted(db):   # an SQLite file from before encryption
        con = sqlite3.connect(db)
        try:
            con.execute("PRAGMA journal_mode=DELETE")   # folds in and removes its -wal; an in-memory copy can't use WAL
            image = con.serialize()
        except sqlite3.DatabaseError:   # (#596) not one: sealed as it is below, then set aside by Store
            image = None
        finally:
            con.close()
        if image is not None:
            crypto.write_file(db, image)
            for ext in ("-wal", "-shm"):
                if os.path.exists(db + ext):
                    os.remove(db + ext)
            n += 1
    paths = [p for _, p in raw_files(slot)] + [db, summary_file(slot), cycle_file(slot), received_file(slot)] + ecg_files(slot)   # ECG samples (#182), cycle.json (#1189), received.json (#1914)
    for p in paths:
        if os.path.isfile(p):
            with open(p, "rb") as f:
                head = f.read(8)
            if crypto.needs_resealing(head):
                try:
                    crypto.write_file(p, crypto.read_file(p))
                except crypto.KeyError_:
                    if p != db or not _known_key(p):
                        raise   # a key the key file lacks: every slot's would fail
                    continue   # (#596) a damaged database, under an older key: Store sets it aside
                n += 1
    return n


def _known_key(path):
    """Whether a file is sealed with a key the key file has (so a seal that fails its check is damage, not a lost key)."""
    with open(path, "rb") as f:
        head = f.read(8)
    return head[:4] in (crypto.MAGIC, crypto.STREAM) and head[4:8] in crypto.keyring.load()[1]


_aside_left = set()   # (#1728) the deletions a set-aside database was left by, said in the log already


def unreadable(slot):
    """A slot's watch.db files set aside as unreadable (#596)."""
    d = slot_dir(slot)
    return sorted(os.path.join(d, n) for n in (os.listdir(d) if os.path.isdir(d) else ()) if n.startswith("watch.db.unreadable-"))


class Store:
    """One slot's database, in memory; save() writes it to its watch.db sealed, and a new Store loads it from there."""
    def __init__(self, slot=""):
        self.slot = slot
        os.makedirs(slot_dir(slot), exist_ok=True)
        self.path = os.path.join(slot_dir(slot), "watch.db")
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.loaded = os.path.isfile(self.path)
        self.caught = None   # (#1914) the newest archived upload catch_up folded in that changed anything: its stamp
        self.cycle_later = False   # an upload couldn't be read for now: its cycle clean-up is the next start's
        if self.loaded:
            try:
                self.db.deserialize(crypto.read_file(self.path))
                self.db.execute("SELECT count(*) FROM sqlite_master").fetchone()   # what isn't a database fails here
            except (sqlite3.DatabaseError, crypto.KeyError_) as e:   # (#596) one damaged slot doesn't stop the others
                if isinstance(e, crypto.KeyError_) and not _known_key(self.path):
                    raise   # a key the key file lacks: every slot's would fail
                self._set_aside(e)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
        CREATE TABLE IF NOT EXISTS samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT,
            v3 REAL, PRIMARY KEY(type, uuid));
        CREATE INDEX IF NOT EXISTS samples_day ON samples(type, day);
        CREATE TABLE IF NOT EXISTS buckets(type TEXT, start INTEGER, end_ INTEGER, day TEXT, n INTEGER,
            avg REAL, min REAL, max REAL, total REAL, PRIMARY KEY(type, start));
        CREATE TABLE IF NOT EXISTS sleep(uuid TEXT PRIMARY KEY, end_t INTEGER, day TEXT, duration INTEGER, stages TEXT, src TEXT);
        CREATE TABLE IF NOT EXISTS exercise(uuid TEXT PRIMARY KEY, start_t INTEGER, end_t INTEGER, day TEXT, type TEXT,
            name TEXT, title TEXT, duration INTEGER, src TEXT);
        CREATE TABLE IF NOT EXISTS totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
            active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender));
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS hae_points(key TEXT, src TEXT, t INTEGER, day TEXT, v REAL, mn REAL, mx REAL,
            PRIMARY KEY(key, src, t));
        CREATE TABLE IF NOT EXISTS hae_sleep(src TEXT, start TEXT, end_ TEXT, stage TEXT, night TEXT,
            PRIMARY KEY(src, start, stage));
        """)
        self._totals_per_sender()   # (#1944) a database from before keeps one totals row a day: the Android app's
        self._glucose_init()   # blood glucose (#181), below
        self._vitals_tables()   # home blood pressure and body temperature (#180, #184)
        self.db.executescript(cycle.TABLE)   # menstrual cycle records, kept only while tracking is on (#183)
        self._ecg_init()   # ECG recordings and irregular rhythm notifications (#182)
        self._workout_hr_init()   # a workout's heart rate (#197)
        self._meds_init()   # medication doses (#235)
        self.db.commit()   # (#1577) what a new store notes above isn't rolled back with an upload that fails

    def _totals_per_sender(self):
        """(#1944) A database from before keeps one totals row a day, without its sender: each becomes the Android app's
        (they were the phone's, or can't be told apart), its sequence kept, and the table is keyed by day and sender."""
        if "sender" in {r[1] for r in self.db.execute("PRAGMA table_info(totals)")}:
            return
        self.db.execute("ALTER TABLE totals RENAME TO totals_before_1944")
        self.db.execute("""CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
            active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender))""")
        self.db.execute("INSERT INTO totals SELECT day, ?, seq, steps, distance, active_cal, total_cal FROM totals_before_1944",
                        (ANDROID,))
        self.db.execute("DROP TABLE totals_before_1944")

    def _set_aside(self, e):
        """(#596) Its watch.db moved aside, and any -wal and -shm beside it, each sealed (as it is, when it wasn't:
        --reprocess runs no migrate), and the store started empty: catch_up folds in all of raw/ again."""
        aside = f"{self.path}.unreadable-{datetime.now(timezone.utc).strftime(STAMP)}"
        for src, dest in ((self.path, aside), (self.path + "-wal", aside + "-wal"), (self.path + "-shm", aside + "-shm")):
            if not os.path.isfile(src):
                continue
            if crypto.file_is_encrypted(src):
                os.replace(src, dest)
            else:
                with open(src, "rb") as f:
                    crypto.write_file(dest, f.read())
                os.remove(src)
        log(f"set aside the watch.db of {f'profile {self.slot}' if self.slot else 'the first profile'}, which can't be "
            f"read ({type(e).__name__}), as {aside}: starting it again from its archived uploads")
        self.db.close()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.loaded = False

    def own(self):
        """Whether the slot has anything of its own: its watch.db, an archived upload, or an upload folded in since."""
        return self.loaded or bool(raw_files(self.slot)) or \
            self.db.execute("SELECT 1 FROM processed LIMIT 1").fetchone() is not None

    def meta(self, k, v=None):
        if v is None:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
            return r[0] if r else None
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, str(v)))

    def save(self):
        """Write the database to disk, sealed (atomically: a crash leaves the previous snapshot)."""
        self.meta("saved", datetime.now(timezone.utc).strftime(STAMP))
        self.db.commit()
        crypto.write_file(self.path, self.db.serialize())

    def catch_up(self):
        """Fold in the uploads archived since the last snapshot (all of raw/ for a new database). Returns how many
        were new. Those already in it are recognised by their digest and skipped. (#1914) The newest of them that
        changed anything is kept as self.caught, for received_start: one folded in before a stop, never settled."""
        n = self._glucose_backfill()   # an existing database's glucose, once (#181)
        n += self._glucose_hourly_backfill()   # and its CGM days' hours, once (#303)
        n += self._ecg_backfill()   # and its ECGs, once (#182)
        n += self._workout_hr_backfill()   # and its Health Auto Export workouts' heart rate, once (#197)
        n += self._meds_backfill()   # and its medication doses, once (#235)
        n += self._iphone_backfill()   # and its iPhone's glucose, cycle records and daily totals made the iPhone's, once (#1966, #2043)
        saved = self.meta("saved")
        waiting = self._cycle_waiting()
        if self.loaded and not saved:
            return n   # a database from before snapshots: it was written as uploads came in, so it is current
        since = (datetime.strptime(saved, STAMP) - timedelta(minutes=10)).strftime(STAMP) if saved else ""
        for stamp, p in raw_files(self.slot):
            if stamp < since:
                continue
            waited = waiting is not None and _waited(waiting, _in_raw(self.slot, p), stamp)
            try:
                body = read_raw(p)
                digest = hashlib.sha256(body).hexdigest()
                if waited:   # a deletion waits for this one: none of its cycle records is folded in
                    body = cycle.keep(body, False)
                changed = self.ingest(json.loads(body), digest) not in ("skipped", "duplicate")
                n += changed
                if changed:
                    self.caught = max(self.caught or stamp, stamp)
            except Exception as e:
                if waited:   # (its name is never logged)
                    log("skip an archived upload it can't read", type(e).__name__)
                else:
                    log("skip", p, quiet(e))
        return n

    def ingest(self, p, digest):
        if cycle.holds(p) and not cycle_on(self.slot):   # (#1239.1) checked while on, written after it went off and
            self.meta("cycle_clean", 0)   # the deletion ran (or the same upload again): the next sweep takes it out of raw/
            self.db.commit()
        try:
            return self._ingest(p, digest)
        except BaseException:   # (#1577) all of it or nothing: what it folded in before failing isn't kept by a later
            self.db.rollback()   # commit, and its digest stays unrecorded, so each restart's catch_up adds nothing
            raise

    def _ingest(self, p, digest):
        hae = is_hae(p)
        # (#1701, R4) another sender's upload, whatever its source, is folded in; a Screen Time payload isn't health data
        if not hae and (p.get("test") or p.get("source") == "screen_time"):
            return "skipped"
        if self.db.execute("SELECT 1 FROM processed WHERE digest=?", (digest,)).fetchone():
            return "duplicate"
        if hae:
            return self._ingest_hae(p["data"], digest)
        tz = known_zone(p.get("timezone"))
        if tz:
            self.meta("tz", p["timezone"])
        else:   # none sent, or one this receiver's time zone data hasn't: the last one known, never an upload lost for it
            if p.get("timezone"):
                log("an upload's time zone isn't one this receiver knows: its days are in the last one known")
            tz = known_zone(self.meta("tz")) or zone(DEFAULT_TZ)
        day = lambda dt: dt.astimezone(tz).date().isoformat()
        seq = sequence(p.get("sequence"))   # (#1701) None: none sent, or one R31 reads as none
        kept_seq = 0 if seq is None else seq   # what's kept: an upload without one is replaced by whatever comes next
        app = sender(p)   # which phone: an iPhone's readings are Apple Health's; another sender's, its own (#1943)
        c = self.db.cursor()
        n = self.far = 0
        for key, (f1, f2) in SAMPLE_TYPES.items():
            for r in p.get(key) or []:
                if "bucket_start" in r:
                    n += self._bucket(c, HRV_BUCKET[hrv_method(p, r)] if key == "heart_rate_variability" else key, r, day)
                    continue
                if f1 not in r or "time" not in r:
                    continue
                v = number(r[f1])   # (a value that isn't a finite number isn't kept: it stopped the summary)
                if v is None:
                    continue
                t = parse_t(r["time"])
                if t is None:
                    self.far += 1
                    continue
                c.execute("INSERT OR REPLACE INTO samples(type, uuid, t, day, v, v2, src, v3, app, method) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (key, r.get("uuid") or f"{key}@{r['time']}", int(t.timestamp()), day(t),
                           v, number(r.get(f2)) if f2 else None, r.get("source"), pulse_of(r) if key == "blood_pressure" else None, app,
                           hrv_method(p, r) if key == "heart_rate_variability" else None))
                n += 1
        for key in ("steps", "distance", "active_calories", "total_calories"):
            for r in p.get(key) or []:
                if "bucket_start" in r:
                    n += self._bucket(c, key, r, day)
        for r in p.get("sleep") or []:
            end = parse_t(r["session_end_time"])
            if end is None:
                self.far += 1
                continue
            c.execute("INSERT OR REPLACE INTO sleep VALUES(?,?,?,?,?,?)",
                      (r.get("uuid") or f"sleep@{r['session_end_time']}", int(end.timestamp()), day(end),
                       number(r.get("duration_seconds")) or 0, json.dumps(stages_of(r.get("stages"))), r.get("source")))
            n += 1
        for r in p.get("exercise") or []:
            s, e = parse_t(r["start_time"]), parse_t(r["end_time"])
            if s is None or e is None:
                self.far += 1
                continue
            c.execute(EXERCISE_INSERT,
                      (r.get("uuid") or f"ex@{r['start_time']}", int(s.timestamp()), int(e.timestamp()), day(s),
                       r.get("type"), r.get("name"), r.get("title"), number(r.get("duration_seconds")), r.get("source"), None))
            n += 1
        n += self._glucose_hc(c, p, tz)   # blood glucose (#181)
        n += self._cycle_in(lambda: cycle.from_health_connect(c, p, tz, ld_app(app))) if cycle.has_any(p) else 0   # (#183, #1966)
        who = ANDROID if app is None else app   # (#1944) its daily totals' sender
        for t in p.get("daily_totals") or []:
            if not (isinstance(t, dict) and isinstance(t.get("date"), str) and DAY.fullmatch(t["date"])):   # (None stopped the summary)
                continue
            # (#1944) compared only with its own sender's day: each install counts its own sequence
            old = c.execute("SELECT seq FROM totals WHERE day=? AND sender=?", (t["date"], who)).fetchone()
            # (#1701, R31) an upload without a sequence isn't known to be older: its days apply; (an older version kept a word)
            if old is None or seq is None or seq >= (number(old[0]) or 0):
                c.execute("INSERT OR REPLACE INTO totals(day, sender, seq, steps, distance, active_cal, total_cal) "
                          "VALUES(?,?,?,?,?,?,?)", (t["date"], who, kept_seq, *(number(t.get(k)) for k in
                                                    ("steps", "distance_meters", "active_calories", "total_calories"))))
        for d in p.get("deleted_records") or []:
            typ, u = (x if isinstance(x, str) else None for x in (d.get("type"), d.get("uuid")))   # (a list is no type)
            if not u:
                continue
            if typ in SAMPLE_TYPES:
                # its sample, and a series' ("<uuid>#<n>"): matched as it is, never as a pattern (#1483)
                c.execute("DELETE FROM samples WHERE type=? AND (uuid=? OR substr(uuid, 1, ?)=?)", (typ, u, len(u) + 1, u + "#"))
            elif typ == "sleep":
                c.execute("DELETE FROM sleep WHERE uuid=?", (u,))
            elif typ == "exercise":
                c.execute("DELETE FROM exercise WHERE uuid=?", (u,))
        c.execute("INSERT INTO processed VALUES(?,?,?)", (kept_seq, digest, datetime.now(timezone.utc).isoformat()))
        self.meta("last_payload", p.get("timestamp") or "")
        self.db.commit()
        if self.far:
            log(f"left out {self.far} records whose time can't be put on a day")
        return f"{n} records"

    def _bucket(self, c, key, r, day):
        s, e = parse_t(r["bucket_start"]), parse_t(r["bucket_end"])
        if s is None or e is None:
            self.far += 1
            return 0
        k = (key, int(s.timestamp()))
        old = c.execute("SELECT n, avg, min, max, total FROM buckets WHERE type=? AND start=?", k).fetchone()
        n, avg, mn, mx, tot = (number(r.get(f)) for f in ("sample_count", "avg", "min", "max", "total"))
        n = n or 0
        if old and not r.get("complete"):
            on, oavg, omn, omx, otot = (number(x) for x in old)   # (an older version's may be words)
            tn = (on or 0) + n
            if avg is not None and oavg is not None and tn:
                avg = (oavg * (on or 0) + avg * n) / tn
            avg = avg if avg is not None else oavg
            mn = min(x for x in (mn, omn) if x is not None) if (mn is not None or omn is not None) else None
            mx = max(x for x in (mx, omx) if x is not None) if (mx is not None or omx is not None) else None
            tot = (tot or 0) + (otot or 0) if (tot is not None or otot is not None) else None
            n = tn
        c.execute("INSERT OR REPLACE INTO buckets VALUES(?,?,?,?,?,?,?,?,?)",
                  (key, k[1], int(e.timestamp()), day(s), n, avg, mn, mx, tot))
        return 1

    # ------------------------------------------------------------ Health Auto Export (iPhone, #148)
    def _ingest_hae(self, d, digest):
        c = self.db.cursor()
        n = 0
        for m in d.get("metrics") or []:
            if not isinstance(m, dict):
                continue
            name, rows = str(m.get("name") or "").lower(), [r for r in m.get("data") or [] if isinstance(r, dict)]
            if name == "sleep_analysis":
                n += sum(self._hae_sleep(c, r) for r in rows)
                continue
            if name == "blood_glucose":   # (#181)
                n += self._glucose_hae(c, m)
                continue
            if cycle.hae_name(name) in cycle.HAE:   # menstrual cycle records, only while tracking is on (#183)
                n += self._cycle_in(lambda: cycle.from_hae(c, m, hae_when))
                continue
            if name in HAE_VITALS:   # home blood pressure and body temperature (#180, #184)
                n += self._hae_vitals(c, name, m.get("units"), rows)
                continue
            hk = HAE_QUANTITY.get(name)
            if not hk:
                continue
            key, kind = ah.QUANTITY[hk]
            unit = m.get("units")
            f = 1 if kind == "percent" else ah.UNITS[kind].get(unit, HAE_UNITS.get(kind, {}).get(unit))
            if f is None:
                log("skipped Health Auto Export's", name, "in a unit it can't convert:", unit_shown(unit))
                continue
            for r in rows:
                t = hae_when(r.get("date"))
                raw = [r.get("qty"), None, None] if r.get("qty") is not None else [r.get("Avg"), r.get("Min"), r.get("Max")]
                v, mn, mx = (number(x) for x in raw)
                v, mn, mx = (number(x * f) if x is not None else None for x in (v, mn, mx))   # (finite after the unit too)
                if t is None or v is None:
                    continue
                if kind == "percent":   # HealthKit keeps a fraction (0.97); the app may send that or a percentage
                    v, mn, mx = (x * 100 if x is not None and x <= 1 else x for x in (v, mn, mx))
                c.execute("INSERT OR REPLACE INTO hae_points VALUES(?,?,?,?,?,?,?)",
                          (key, str(r.get("source") or ""), int(t.timestamp()), t.date().isoformat(), v, mn, mx))
                n += 1
        for w in d.get("workouts") or []:
            n += self._hae_workout(c, w) if isinstance(w, dict) else 0
        n += self._ecg_hae(c, d)   # (#182)
        n += self._meds_hae(c, d)   # (#235)
        c.execute("INSERT INTO processed VALUES(?,?,?)", (0, digest, datetime.now(timezone.utc).isoformat()))
        self.meta("last_payload", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        self.db.commit()
        return f"{n} records"

    def _hae_sleep(self, c, r):
        src = str(r.get("source") or r.get("sleepSource") or "")
        if "startDate" in r:   # one segment ("Aggregate sleep data" off)
            s, e = hae_when(r.get("startDate")), hae_when(r.get("endDate"))
            stage = HAE_STAGE.get(str(r.get("value") or "").strip().lower(), "?")
            if s is None or e is None or e <= s or stage in (None, "?"):
                return 0
            c.execute("INSERT OR REPLACE INTO hae_sleep VALUES(?,?,?,?,NULL)", (src, s.isoformat(), e.isoformat(), stage))
            return 1
        # a whole night: hours per stage, without their order, laid end to end up to when sleep ended. A later
        # upload of the same night (it grew, or came again) replaces it.
        end = hae_when(r.get("sleepEnd")) or hae_when(r.get("inBedEnd"))
        if end is None:
            return 0
        h = {k: max(0.0, number(r.get(k)) or 0) for k in ("deep", "rem", "core", "asleep", "awake", "totalSleep")}
        h = {k: 0 if x > 24 else x for k, x in h.items()}   # hours in a night: more than a day counts as none
        parts = [("deep", h["deep"]), ("rem", h["rem"]), ("light", h["core"]), ("sleeping", h["asleep"]), ("awake", h["awake"])]
        if not any(x for _, x in parts[:4]):
            parts[3] = ("sleeping", h["totalSleep"])
        night = f"{src}|{(hae_when(r.get('date')) or end).date().isoformat()}"
        c.execute("DELETE FROM hae_sleep WHERE night=?", (night,))
        t = end
        for stage, hours in reversed(parts):
            if hours:
                s = t - timedelta(hours=hours)
                c.execute("INSERT OR REPLACE INTO hae_sleep VALUES(?,?,?,?,?)", (src, s.isoformat(), t.isoformat(), stage, night))
                t = s
        return 1

    def _hae_workout(self, c, w):
        s, e = hae_when(w.get("start")), hae_when(w.get("end"))
        if s is None or e is None:
            return 0
        name = " ".join(str(w.get("name") or "Workout").split())
        words = name.lower().split()
        dur = w.get("duration")   # seconds, or {"qty", "units"}
        sec = number(dur)
        if sec is not None and isinstance(dur, dict):
            unit = dur.get("units")
            sec = number(sec * ah.DURATION.get(unit if isinstance(unit, str) and unit else "s", 1))
        if sec is None:
            sec = (e - s).total_seconds()
        key = ah.workout_key(s, e, ah.WORKOUT_PREFIX + name.replace(" ", ""))   # as an export.xml's same workout
        hr = hae_workout_hr(w, s, e)   # (#197)
        c.execute(EXERCISE_INSERT,
                  (key, int(s.timestamp()), int(e.timestamp()), s.date().isoformat(), None, "_".join(words),
                   " ".join(words).capitalize(), round(sec), "health_auto_export", json.dumps(hr) if hr else None))
        return 1

    def _hae_summary(self):
        """{key: {day: value}} from Health Auto Export's uploads, made as the Apple Health importer makes an export's:
        cumulative metrics from the fullest source of the day, the rest averaged, sleep by night and best source."""
        agg = ah._Aggregates()
        for key, src, day, v, mn, mx in self.db.execute("SELECT key, src, day, v, mn, mx FROM hae_points"):
            v, mn, mx = (number(x) for x in (v, mn, mx))   # (an older version kept NaN, as nothing, and Infinity)
            if v is None:
                continue
            if key in ah.CUMULATIVE:
                agg.cum[(key, day, src)] = agg.cum.get((key, day, src), 0.0) + v
                continue
            lo, hi = (v if mn is None else mn), (v if mx is None else mx)
            a = agg.avg.get((key, day))
            if a is None:
                agg.avg[(key, day)] = [v, 1, lo, hi]
            else:
                a[0] += v; a[1] += 1; a[2] = min(a[2], lo); a[3] = max(a[3], hi)
        for src, s, e, stage in self.db.execute("SELECT src, start, end_, stage FROM hae_sleep"):
            agg.sleep.append((src, datetime.fromisoformat(s), datetime.fromisoformat(e), stage))
        return {m["key"]: dict(m["pts"]) for m in agg.summary()["metrics"]}

    # ------------------------------------------------------------ blood glucose: meters and CGMs (#181, server/glucose.py)
    def _glucose_init(self):
        self.db.executescript(glucose.TABLE)
        if not self.loaded:
            self.meta("glucose", 1)   # a new database: every upload's glucose is folded in as it comes
            self.meta("glucose_hourly", 1)   # and its summaries have each CGM day's hours from the first (#303)
            self.meta("iphone_rows", 1)   # and an iPhone's readings and cycle records are its own (#1966)
            self.meta("iphone_totals", 1)   # and its daily totals (#2043)

    def _glucose_hc(self, c, p, tz):
        n, skipped = glucose.from_health_connect(c, p, tz, ld_app(sender(p)))   # kept as its sender's (#1966)
        if skipped:
            log(f"left out {skipped} blood glucose entries that aren't single readings (hourly buckets, no value or time)")
        return n

    def _glucose_hae(self, c, m):
        n, skipped = glucose.from_hae(c, m, hae_when)
        if skipped:
            log(f"left out {skipped} of Health Auto Export's blood glucose rows: grouped into hours, or not in mg/dL or mmol/L")
        return n

    def _glucose_backfill(self):
        """A database from before the receiver read glucose: fold in the glucose of every upload in raw/ once (the
        uploads it already has are otherwise skipped as duplicates). Returns how many uploads had some."""
        if not self.loaded or self.meta("glucose") is not None:
            return 0
        c, n, tz = self.db.cursor(), 0, known_zone(self.meta("tz")) or zone(DEFAULT_TZ)
        for _, path in raw_files(self.slot):
            try:
                p = json.loads(read_raw(path))
                if is_hae(p):
                    got = sum(self._glucose_hae(c, m) for m in p["data"].get("metrics") or []
                              if isinstance(m, dict) and str(m.get("name") or "").lower() == "blood_glucose")
                elif isinstance(p, dict) and not p.get("test") and p.get("source") in LD_SOURCES:
                    got = self._glucose_hc(c, p, known_zone(p.get("timezone")) or tz)
                else:
                    got = 0
                n += bool(got)
            except Exception as e:
                log("skip", path, quiet(e))
        self.meta("glucose", 1)
        self.db.commit()
        if n:
            log(f"read the blood glucose of {n} earlier uploads")
        return n

    def _glucose_hourly_backfill(self):
        """A database from before the summary kept each CGM day's hours (#303): their readings are here already, so its
        summary is written again once, on start, for the days it has to get them (catch_up's count says so). Returns 1
        then, else 0."""
        if not self.loaded or self.meta("glucose_hourly") is not None:
            return 0
        self.meta("glucose_hourly", 1)
        self.db.commit()
        if self.db.execute("SELECT 1 FROM glucose LIMIT 1").fetchone() is None:
            return 0
        log("each CGM day's hours of readings: the summary is written again with them")
        return 1

    def _iphone_backfill(self):
        """(#1966) A database from before an iPhone's glucose and cycle records were kept as its own: those its uploads in
        raw/ sent are made so, once, or its next ones would count as another phone's, and one sent again corrected would
        stand beside the old. Rows only change hands: none is added (nothing deleted since comes back, whatever is
        missing from raw/), and one no upload here sent stays as it was. (#2043) Its daily totals from before #1944 too,
        in the same read, under a mark of their own: a database may have had the first done already. Killed before the
        snapshot, it's done again. Returns 1 when it read raw/, so the snapshot keeps that it did, else 0."""
        if not self.loaded:
            return 0
        c = self.db.cursor()
        rows = self.meta("iphone_rows") is None and c.execute(
            "SELECT EXISTS(SELECT 1 FROM glucose WHERE app='hc') OR EXISTS(SELECT 1 FROM cycle WHERE app='hc')").fetchone()[0]
        totals = {} if self.meta("iphone_totals") is not None else {
            d: (number(seq) or 0, [number(v) for v in vals]) for d, seq, *vals in c.execute(
                "SELECT day, seq, steps, distance, active_cal, total_cal FROM totals WHERE sender=?", (ANDROID,))}
        due = bool(rows or totals)
        placed, others = set(), []   # the days an iPhone's upload sent as they're kept; the uploads that may be Android's
        for _, path in raw_files(self.slot) if due else ():
            try:
                body = read_raw(path)
                p = json.loads(body) if IOS.encode() in body else None
                if isinstance(p, dict) and sender(p) == IOS:
                    if totals:
                        placed |= totals_sent(p, totals)
                    if rows:
                        glucose.from_before(c, p)
                        cycle.from_before(c, p)
                elif totals and b'"daily_totals"' in body:
                    others.append(path)
            except Exception as e:   # (#1543) not its path: that names the slot; nor that there are cycle records
                log("skip an archived upload it can't read", type(e).__name__)
        for path in others if placed else ():   # only with both phones: a day Android's sent just the same is Android's
            try:
                p = json.loads(read_raw(path))
                if isinstance(p, dict) and sender(p) is None:
                    placed -= totals_sent(p, totals)
            except Exception as e:
                log("skip an archived upload it can't read", type(e).__name__)
        for d in placed:
            own = c.execute("SELECT seq FROM totals WHERE day=? AND sender=?", (d, IOS)).fetchone()
            if own is None or (number(own[0]) or 0) < totals[d][0]:
                c.execute("UPDATE OR REPLACE totals SET sender=? WHERE day=? AND sender=?", (IOS, d, ANDROID))
            else:   # the iPhone sent the day again since: the newer figure is there
                c.execute("DELETE FROM totals WHERE day=? AND sender=?", (d, ANDROID))
        self.meta("iphone_rows", 1)
        self.meta("iphone_totals", 1)
        self.db.commit()
        if due:
            log("checked the archived uploads once for what an iPhone sent, kept as the iPhone's now")
        return int(due)

    # ------------------------------------------------------------ ECGs and irregular rhythm notifications (#182, server/ecg.py)
    def _ecg_init(self):
        self.db.execute("CREATE TABLE IF NOT EXISTS ecg(key TEXT PRIMARY KEY, start TEXT, meta TEXT, wave BLOB)")
        if not self.loaded:
            self.meta("ecg", 1)   # a new database: every upload's ECGs are folded in as they come

    def _ecg_hae(self, c, d):
        """Health Auto Export's ECGs and irregular rhythm notifications, by key: one sent again replaces itself, keeping
        what only the earlier copy had (its samples, when the later one came without)."""
        evs, waves, skipped = ecg.from_hae(d, hae_when)
        if skipped:
            log(f"left out {skipped} of Health Auto Export's ECG and heart notification entries (no start it could read, "
                "or a high or low heart rate alert)")
        for ev in evs:
            old = c.execute("SELECT meta, wave FROM ecg WHERE key=?", (ev["key"],)).fetchone()
            meta = {**json.loads(old[0]), **ev} if old else ev
            wave = ecg.pack(waves[ev["key"]]) if ev["key"] in waves else (old[1] if old else None)
            c.execute("INSERT OR REPLACE INTO ecg VALUES(?,?,?,?)", (ev["key"], ev["start"], json.dumps(meta), wave))
        return len(evs)

    def _ecg_backfill(self):
        """A database from before the receiver read ECGs: fold in those of every Health Auto Export upload in raw/ once
        (an ECG automation's uploads were archived, then left out). Returns how many uploads had some."""
        if not self.loaded or self.meta("ecg") is not None:
            return 0
        c, n = self.db.cursor(), 0
        for _, path in raw_files(self.slot):
            try:
                p = json.loads(read_raw(path))
                n += bool(is_hae(p) and self._ecg_hae(c, p["data"]))
            except Exception as e:
                log("skip", path, quiet(e))
        self.meta("ecg", 1)
        self.db.commit()
        if n:
            log(f"read the ECGs of {n} earlier uploads")
        return n

    def _ecg_summary(self):
        return [{**json.loads(m), **({"wave": True} if w else {})}
                for m, w in self.db.execute("SELECT meta, wave IS NOT NULL FROM ecg ORDER BY start, key")]

    def write_waves(self):
        """Each recording's samples beside the summary (ecg/<16 hex>.json.gz, sealed), and none it no longer lists."""
        d = os.path.join(os.path.dirname(summary_file(self.slot)), "ecg")
        keep = set()
        for k, w in self.db.execute("SELECT key, wave FROM ecg WHERE wave IS NOT NULL"):
            name = ecg.file_name(k)
            if not name:
                continue
            keep.add(name)
            if not os.path.isfile(os.path.join(d, name)):
                os.makedirs(d, exist_ok=True)
                crypto.write_file(os.path.join(d, name), w)
        for name in os.listdir(d) if os.path.isdir(d) else ():
            if name.endswith(".json.gz") and name not in keep:
                os.remove(os.path.join(d, name))

    # ------------------------------------------------------------ medication doses from Health Auto Export (#235)
    def _meds_init(self):
        self.db.execute("CREATE TABLE IF NOT EXISTS hae_doses(key TEXT PRIMARY KEY, start INTEGER, row TEXT)")
        if not self.loaded:
            self.meta("meds", 1)   # a new database: every upload's doses are folded in as they come

    def _meds_hae(self, c, d):
        """Health Auto Export's dose events, by key: one sent again replaces itself, and one no longer marked Taken or
        Skipped (the person un-logged it) is taken out."""
        n = 0
        for m in d.get("medications") or []:
            got = hae_dose(m) if isinstance(m, dict) else None
            if got is None:
                continue
            key, start, row = got
            if row is None:
                c.execute("DELETE FROM hae_doses WHERE key=?", (key,))
            else:
                c.execute("INSERT OR REPLACE INTO hae_doses VALUES(?,?,?)", (key, start, json.dumps(row)))
                n += 1
        return n

    def _meds_backfill(self):
        """A database from before the receiver read doses: fold in those of every Health Auto Export upload in raw/
        once. Returns how many uploads had some."""
        if not self.loaded or self.meta("meds") is not None:
            return 0
        c, n = self.db.cursor(), 0
        for _, path in raw_files(self.slot):
            try:
                p = json.loads(read_raw(path))
                n += bool(is_hae(p) and self._meds_hae(c, p["data"]))
            except Exception as e:
                log("skip", path, quiet(e))
        self.meta("meds", 1)
        self.db.commit()
        if n:
            log(f"read the medication doses of {n} earlier uploads")
        return n

    def _meds_summary(self):
        return [json.loads(r) for (r,) in self.db.execute("SELECT row FROM hae_doses ORDER BY start, key")]

    # ------------------------------------------------------------ home readings kept one by one (#180, #184)
    def _vitals_tables(self):
        """Health Auto Export's readings kept one by one, and the store's own migration: a database from before #180
        has samples without v3, a blood pressure reading's pulse (its readings there show, without one); one from before
        Life Dashboard for iPhone, without app (which phone sent a sample: NULL for Android, IOS for an iPhone, another
        sender's own source since #1943); one from before #1701, without method (how an HRV is read, R28: rmssd, sdnn or
        unknown; NULL, by its app, in rows from before)."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(samples)")}
        if "v3" not in cols:
            self.db.execute("ALTER TABLE samples ADD COLUMN v3 REAL")
        if "app" not in cols:
            self.db.execute("ALTER TABLE samples ADD COLUMN app TEXT")
        if "method" not in cols:
            self.db.execute("ALTER TABLE samples ADD COLUMN method TEXT")
        self.db.execute("""CREATE TABLE IF NOT EXISTS hae_vitals(kind TEXT, src TEXT, t INTEGER, day TEXT, v REAL, v2 REAL,
            v3 REAL, PRIMARY KEY(kind, src, t))""")

    def _hae_vitals(self, c, name, unit, rows):
        """Health Auto Export's readings of a metric in HAE_VITALS, keyed by source and time (sent again: once); the day
        is the reading's own local date."""
        n = 0
        for r in rows:
            t = hae_when(r.get("date"))
            if t is None:
                continue
            row = None
            if name == "body_temperature":   # in °C, as Health Connect sends it
                v, scale = number(r.get("qty") if r.get("qty") is not None else r.get("Avg")), HAE_TEMP.get(str(unit or "").strip().lower())
                if v is not None and scale:
                    v = number(round((v - 32) * 5 / 9, 2) if scale == "F" else v)   # (past the largest number once in °C: left out)
                    row = None if v is None else ("temp", v, None, None)
            elif name == "blood_pressure":
                sys_, dia = number(r.get("systolic")), number(r.get("diastolic"))
                if sys_ is not None and dia is not None:
                    row = ("bp", sys_, dia, pulse_of(r))
            if row:
                c.execute("INSERT OR REPLACE INTO hae_vitals VALUES(?,?,?,?,?,?,?)",
                          (row[0], str(r.get("source") or ""), int(t.timestamp()), t.date().isoformat(), *row[1:]))
                n += 1
        return n

    def _readings(self, kind):
        """[(t, day, v, v2, v3, source, app)] of one kind from both apps, oldest first. A reading with the same minute
        and values as one already listed (sent again under another id, or by both apps) is that one: Health Connect's
        comes first. app: "health_connect" (the Android app's), "health_auto_export" (an iPhone's, or Health Auto
        Export's), or another Life Dashboard sender's own source (#1943, sender()); a reading it sent as well as a phone
        app is listed once, as the phones' are, whichever the rule above keeps."""
        typ = {"bp": "blood_pressure", "temp": "body_temperature"}[kind]
        key = {IOS: "health_auto_export", None: "health_connect"}
        rows = [(t, d, number(v), number(v2), number(v3), src or "", key.get(app, app))
                for t, d, v, v2, v3, src, app in
                self.db.execute("SELECT t, day, v, v2, v3, src, app FROM samples WHERE type=? ORDER BY t, uuid", (typ,))]
        rows += [(t, d, v, v2, v3, src, "health_auto_export") for t, d, v, v2, v3, src in
                 self.db.execute("SELECT t, day, v, v2, v3, src FROM hae_vitals WHERE kind=? ORDER BY t, src", (kind,))]
        return ah.once(rows)   # the same rule as an uploaded export.xml's (#223)

    def _vitals_summary(self):
        """{"days": {metric key: {day: value}}, "bp_readings": [[time, systolic, diastolic, pulse, source, app]],
        "temp_readings": [[time, °C, source, app]]}: each day's readings, average and highest, and the readings
        themselves (time in UTC). Summed up as an uploaded export.xml's are (apple_health.home_summary, #223)."""
        name = lambda rows: [(*r[:6], app_name(r[6])) for r in rows]
        return ah.home_summary(name(self._readings("bp")), name(self._readings("temp")))

    # ------------------------------------------------------------ menstrual cycle tracking, opt-in (#183, server/cycle.py)
    def _cycle_in(self, fold):
        """Fold an upload's cycle records in, only while this profile has tracking on (an upload archived before it
        was turned off, read again, keeps nothing)."""
        if not cycle_on(self.slot):
            return 0
        self.meta("cycle_clean", 0)   # there's something to delete when it's turned off
        return fold()

    def cycle_purge(self, token=None):
        """Delete every cycle record this profile's slot keeps: the database's (vacuumed, so nothing is left in its
        free pages) and each archived upload's, rewritten without them. token: the deletion the app asked for, said
        back in cycle.json. Returns how many archived uploads were rewritten. (#1728) Asked for, it also deletes each
        watch.db the slot set aside as unreadable (#596): the records can't be taken out of a file that can't be
        opened, and everything else it held is folded in again from raw/, where raw/ could be read (a reading only in
        an archived upload that can't be read is lost with it).

        What can't be removed, read or rewritten for now doesn't stop the rest, but the deletion isn't said done while
        it's there. It is remembered (meta "cycle_waiting", saved with the database's deletion), and each later sweep
        for the same token goes through that alone (_cycle_retry): what arrived since is not deleted."""
        waiting = self._cycle_waiting()
        if token and waiting and waiting["token"] == token:
            return self._cycle_retry(waiting)
        before = datetime.now(timezone.utc).strftime(STAMP)
        aside, failed = [], []   # failed: what stopped each thing left, for the log
        if token:
            for path in unreadable(self.slot):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
                except OSError as e:
                    aside.append(os.path.basename(path))
                    failed.append(("delete a database set aside as unreadable", e))
        own = self.own()
        self.db.execute("DELETE FROM cycle")
        n, files, folders = 0, [], []

        def unlisted(e):
            if not isinstance(e, FileNotFoundError):   # (no raw/: nothing to list)
                folders.append(_in_raw(self.slot, e.filename))
                failed.append(("read an archived upload", e))
        for _, path in raw_files(self.slot, onerror=unlisted):
            rewritten, e = self._cycle_clean(path, token)
            n += rewritten
            if e is not None:
                files.append(_in_raw(self.slot, path))
                failed.append(("read an archived upload", e))
        if n:
            forget(self.slot)   # (#1481) one sent again is taken again
        self.meta("cycle_clean", 1)
        if files or folders:   # not marked: tried again at the next start, not at each sweep
            self.cycle_later = True
            self.db.execute("DELETE FROM meta WHERE k='cycle_left_out'")
        else:
            self.meta("cycle_left_out", cycle.LEFT_OUT)   # (#1239.5) with what it took out
        if token:
            self._cycle_asked({"token": token, "before": before, "files": files, "folders": folders, "aside": aside}, failed)
        self.db.commit()
        self.db.execute("VACUUM")
        if own or token:   # (#596) a store with nothing of its own (demo data's slot at a first start) keeps no
            self.save()   # watch.db for it, and doesn't write its empty summary over one it didn't make
        self._cycle_write()   # said done at once: a summary that fails below doesn't leave cycle.json showing them
        if own or not os.path.exists(summary_file(self.slot)):
            self.write_summary()
        if n:   # (#1543) never which profile nor how many: the log is plain, and that would say it tracked its cycle
            log("deleted the cycle records asked for, rewriting the archived uploads that held them" if token else
                "checked the archived uploads for cycle records, rewriting those that held them")
        return n

    def _cycle_clean(self, path, token):
        """One archived upload written again without what isn't kept while tracking is off: (1 if it was written
        again, else 0; what stopped it for now, else None). A damaged one is passed over."""
        try:
            body = read_raw(path)
            kept = cycle.keep(body, False)
        except Exception as e:
            later = not damaged(path, e)
            # (#1543) its name alone, not its path: that names the slot. A deletion asked for says what it waits for
            # once, without names (_cycle_asked)
            if not (token and (later or token in _aside_left)):
                log("skip an archived upload it can't read", os.path.basename(path), type(e).__name__)
            return 0, e if later else None
        if kept is body:
            return 0, None
        try:
            crypto.write_file(path, gzip.compress(kept))
        except (OSError, MemoryError, crypto.KeyError_) as e:
            if not token:
                raise
            return 0, e   # a deletion asked for waits for it, as for one it can't read
        self.db.execute("INSERT OR IGNORE INTO processed VALUES(?,?,?)",
                        (0, hashlib.sha256(kept).hexdigest(), datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return 1, None

    def _cycle_waiting(self):
        """What a deletion asked for still waits for, or None: {"token", "before": the STAMP of its first pass,
        "files" and "folders": paths in raw/, "aside": names of databases set aside}."""
        v = self.meta("cycle_waiting")
        return json.loads(v) if v else None

    def _cycle_asked(self, waiting, failed):
        """Note the deletion asked for as done, or as waiting for what's left of it (said once)."""
        token = waiting["token"]
        if not (waiting["files"] or waiting["folders"] or waiting["aside"]):
            self.meta("cycle_purged", token)
            self.meta("cycle_purged_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
            self.db.execute("DELETE FROM meta WHERE k='cycle_waiting'")
            return
        self.meta("cycle_waiting", json.dumps(waiting))
        if token not in _aside_left:   # said once; (#1543) never which profile nor the file: that names it
            _aside_left.add(token)
            what, e = failed[0] if failed else ("read an archived upload", None)
            why = f" ({type(e).__name__})" if e is not None else ""
            log(f"couldn't {what}{why}: the cycle records' deletion asked for isn't done until it can be, and is tried "
                "again at each sweep")

    def _cycle_retry(self, waiting):
        """A later sweep of a deletion that's waiting: what was remembered, and nothing else. Of a folder that couldn't
        be listed, the uploads archived before the first pass, by the time in their path; one whose path doesn't say is
        left, and the folder still waited for."""
        top = os.path.join(slot_dir(self.slot), "raw")
        failed, aside, folders, files, n = [], [], [], [], 0
        for name in waiting["aside"]:
            try:
                os.remove(os.path.join(slot_dir(self.slot), name))
            except FileNotFoundError:
                pass
            except OSError as e:
                aside.append(name)
                failed.append(("delete a database set aside as unreadable", e))
        todo = dict.fromkeys(waiting["files"])
        for folder in waiting["folders"]:
            def unlisted(e):
                if not isinstance(e, FileNotFoundError):
                    folders.append(_in_raw(self.slot, e.filename))
                    failed.append(("read an archived upload", e))
            for d, _, names in os.walk(os.path.normpath(os.path.join(top, folder)), onerror=unlisted):
                for name in sorted(names):
                    if not name.endswith(".json.gz"):
                        continue
                    rel = _in_raw(self.slot, os.path.join(d, name))
                    if not RAW_NAME.fullmatch(rel):
                        folders.append(folder)
                    elif _stamp(rel) < waiting["before"]:
                        todo[rel] = None
        for rel in todo:
            path = os.path.join(top, rel)
            rewritten, e = self._cycle_clean(path, waiting["token"])
            n += rewritten
            if e is not None and not isinstance(e, FileNotFoundError):   # (gone: done)
                files.append(rel)
                failed.append(("read an archived upload", e))
        left = {**waiting, "files": files, "folders": list(dict.fromkeys(folders)), "aside": aside}
        done = not (files or folders or aside)
        if n:
            forget(self.slot)
        if done:
            self.meta("cycle_left_out", cycle.LEFT_OUT)
        self._cycle_asked(left, failed)
        if n or done or left != waiting:   # (else nothing changed: not written at each sweep)
            self.save()
        if done:
            self._cycle_write()
        if n:
            log("deleted the cycle records asked for, rewriting the archived uploads that held them")
        return n

    def _cycle_write(self):
        """cycle.json: while tracking is on, every record kept; after a deletion, which one was done (the app shows
        it); otherwise no file."""
        path, on, token = cycle_file(self.slot), cycle_on(self.slot), self.meta("cycle_purged")
        if on or token:
            doc = {"on": on, "purged": token, "purged_at": self.meta("cycle_purged_at"),
                   "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "records": cycle.records(self.db) if on else []}
            os.makedirs(os.path.dirname(path), exist_ok=True)
            crypto.write_file(path, json.dumps(doc, separators=(",", ":")).encode())
        elif os.path.exists(path):
            os.remove(path)

    # ------------------------------------------------------------ a workout's heart rate (#197, server/hrzones.py)
    def _workout_hr_init(self):
        """The store's own migration: exercise gains hr (Health Auto Export's heart rate for the workout, as
        hrzones.packed writes it), and samples an index by time, for the heart rate during a Health Connect session.
        A database from before reads its Health Auto Export workouts again from raw/ once (_workout_hr_backfill)."""
        if "hr" not in {r[1] for r in self.db.execute("PRAGMA table_info(exercise)")}:
            self.db.execute("ALTER TABLE exercise ADD COLUMN hr TEXT")
        self.db.execute("CREATE INDEX IF NOT EXISTS samples_t ON samples(type, t)")
        if not self.loaded:
            self.meta("workout_hr", 1)

    def _workout_hr_backfill(self):
        if not self.loaded or self.meta("workout_hr") is not None:
            return 0
        c, n = self.db.cursor(), 0
        for _, path in raw_files(self.slot):
            try:
                p = json.loads(read_raw(path))
                if is_hae(p):
                    n += sum(self._hae_workout(c, w) for w in p["data"].get("workouts") or [] if isinstance(w, dict))
            except Exception as e:
                log("skip", path, quiet(e))
        self.meta("workout_hr", 1)
        self.db.commit()
        return 0

    def _workout_hr(self, s, e, hr):
        """A workout's "hr" for the summary: Health Auto Export's as kept, else the heart rate samples Health Connect
        sent during it (hourly buckets can't be put in zones); None without either."""
        if hr:
            return json.loads(hr)
        got = hrzones.packed(*hrzones.histogram(self.db.execute(
            "SELECT t, v FROM samples WHERE type='heart_rate' AND t BETWEEN ? AND ? AND typeof(v) IN ('integer', 'real')", (s, e)).fetchall(), s, e))
        return got or None

    # ------------------------------------------------------------ daily summary
    def day_totals(self):
        """(#1944) {day: (steps, distance, active_cal, total_cal)}, each total one sender's, never two added (they may
        count the same steps): the Android app's, else the iPhone's, else another sender's (of several, the one whose
        name sorts first); a total a sender left out (or kept as words, by an older version) is the next one's."""
        out = {}
        for d, *vals in self.db.execute(
                "SELECT day, steps, distance, active_cal, total_cal FROM totals ORDER BY sender = ? DESC, sender = ? DESC, sender",
                (ANDROID, IOS)):
            if not isinstance(d, str):   # (an older version's row without a day: on no day)
                continue
            got = out.setdefault(d, [None] * 4)
            for i, v in enumerate(vals):
                if got[i] is None:
                    got[i] = number(v)
        return {d: tuple(v) for d, v in out.items()}

    def summary(self):
        q = self.db.execute
        out = {}

        def put(key, d, v):
            # a day's sum past the largest number is left out, not Infinity; and a value that isn't a number (an older
            # version kept one as the phone sent it) is left out, not the whole summary stopped
            if isinstance(d, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                out.setdefault(key, {})[d] = round(v, 2)

        # measured series: weighted mean over raw samples + buckets
        # (an HRV from Health Connect is RMSSD, on hrv; an iPhone's is Apple Health's SDNN, read apart (_sdnn: its samples
        # by their app, its buckets by a type of their own) and put on hrv, or on hrv_sdnn beside an RMSSD, below)
        # (#1701, R28) a sample by its method, else (one from before) by its app; another sender's without one is on neither
        how = f"COALESCE(method, CASE WHEN app = '{IOS}' THEN 'sdnn' ELSE 'rmssd' END)"
        for typ, kavg, kmin, kmax, which, btyp in (("heart_rate", "hr_avg", "hr_min", "hr_max", "1", None),
                                      ("heart_rate_variability", "hrv", None, None, f"{how} = 'rmssd'", None),
                                      ("heart_rate_variability", "_sdnn", None, None, f"{how} = 'sdnn'", SDNN),
                                      ("oxygen_saturation", "spo2_avg", "spo2_min", None, "1", None),
                                      ("respiratory_rate", "resp", None, None, "1", None),
                                      ("vo2_max", "vo2max", None, None, "1", None),   # cardio fitness (#226)
                                      ("skin_temperature", "skin_temp", None, None, "1", None)):
            acc = {}
            num = "typeof({0}) IN ('integer', 'real', 'null')"   # (numbers or none: an older version kept words as sent)
            for d, s, n, mn, mx in q(f"SELECT day, SUM(v), COUNT(*), MIN(v), MAX(v) FROM samples WHERE type=? AND {which} "
                                     "AND typeof(v) IN ('integer', 'real') GROUP BY day", (typ,)):
                acc[d] = [s, n, mn, mx]
            for d, s, n, mn, mx in q("SELECT day, SUM(avg*n), SUM(n), MIN(min), MAX(max) FROM buckets WHERE type=? AND "
                                     f"{num.format('avg')} AND {num.format('n')} GROUP BY day", (btyp or typ,)):
                s, n, mn, mx = (number(x) for x in (s, n, mn, mx))
                a = acc.setdefault(d, [0, 0, None, None])
                a[0] += s or 0; a[1] += n or 0
                a[2] = mn if a[2] is None else (a[2] if mn is None else min(a[2], mn))
                a[3] = mx if a[3] is None else (a[3] if mx is None else max(a[3], mx))
            for d, (s, n, mn, mx) in acc.items():
                if n:
                    put(kavg, d, s / n)
                if kmin:
                    put(kmin, d, mn)
                if kmax:
                    put(kmax, d, mx)
        for d, v in q("SELECT day, AVG(v) FROM samples WHERE type='resting_heart_rate' AND typeof(v) IN ('integer', 'real') GROUP BY day"):
            put("hr_rest", d, v)
        # body composition (smart scale): one value per day, pounds for masses
        for typ, key, f in (("weight", "weight", LB), ("body_fat", "body_fat", 1), ("lean_body_mass", "lean_mass", LB),
                            ("bone_mass", "bone_mass", LB), ("body_water_mass", "water_mass", LB), ("basal_metabolic_rate", "bmr", 1)):
            for d, v in q("SELECT day, AVG(v) FROM samples WHERE type=? AND typeof(v) IN ('integer', 'real') GROUP BY day", (typ,)):
                put(key, d, v * f if v is not None else None)
        for d, (steps, dist, act, _) in self.day_totals().items():
            put("steps", d, steps)
            put("distance_km", d, dist / 1000 if dist is not None else None)
            put("active_cal", d, act)
        sl = {}
        for d, dur, stages in q("SELECT day, duration, stages FROM sleep"):
            st = stages_of(json.loads(stages or "[]"))   # (an older version kept them as sent)
            a = sl.setdefault(d, {"asleep": 0, "deep": 0, "rem": 0, "light": 0, "awake": 0})
            if st:
                for s in st:
                    sec = s["duration_seconds"] or 0   # one past the largest number counts as none
                    if s.get("stage") in ASLEEP:
                        a["asleep"] += sec
                    if s.get("stage") in ("deep", "rem", "light"):
                        a[s["stage"]] += sec
                    if s.get("stage") in ("awake", "awake_in_bed"):
                        a["awake"] += sec
            else:
                a["asleep"] += number(dur) or 0
        for d, a in sl.items():
            put("sleep_h", d, a["asleep"] / 3600)
            for k in ("deep", "rem", "light", "awake"):
                if a[k]:
                    put(f"sleep_{k}_min", d, a[k] / 60)
        rmssd = "hrv" in out   # Health Connect's HRV; Apple's (SDNN) measures something else, so not on its line
        sdnn = out.pop("_sdnn", {})   # an iPhone's, through Life Dashboard: on hrv (the Heart card's line) unless RMSSD is there
        if sdnn:
            out["hrv_sdnn" if rmssd else "hrv"] = sdnn
        for k, days in self._hae_summary().items():
            k = "hrv_sdnn" if k == "hrv" and rmssd else k   # (Health Auto Export's SDNN: on the same line as an iPhone's)
            for d, v in days.items():
                out.setdefault(k, {}).setdefault(d, v)   # a day Health Connect gave this metric for keeps its value
        rows = q("SELECT start_t, end_t, type, name, title, duration, hr, src FROM exercise ORDER BY start_t").fetchall()
        sent_by_both = sent_by_life_dashboard([(s, e) for s, e, *_, src in rows if src != "health_auto_export"])
        exercises =[{"start": datetime.fromtimestamp(s, timezone.utc).isoformat(), "end": datetime.fromtimestamp(e, timezone.utc).isoformat(),
                      "name": (title or name or f"type {typ}"), "kind": name or typ, "minutes": round((number(dur) or (e - s)) / 60),
                      **({"hr": h} if (h := self._workout_hr(s, e, hr)) else {})}   # its heart rate (#197)
                     for s, e, typ, name, title, dur, hr, src in rows
                     if not (src == "health_auto_export" and sent_by_both(s, e))]   # (sent by both: once)
        META = {
            "steps": ("Steps", "steps", "Activity"), "distance_km": ("Distance", "km", "Activity"),
            "active_cal": ("Active calories", "kcal", "Activity"),
            "hr_rest": ("Resting heart rate", "bpm", "Heart"), "hr_avg": ("Heart rate, daily average", "bpm", "Heart"),
            "hr_min": ("Heart rate, daily low", "bpm", "Heart"), "hr_max": ("Heart rate, daily high", "bpm", "Heart"),
            "hrv": ("HRV (RMSSD)" if rmssd else "HRV (SDNN)", "ms", "Heart"), "hrv_sdnn": ("HRV (SDNN)", "ms", "Heart"),
            "spo2_avg": ("SpO2, daily average", "%", "Oxygen & breathing"), "spo2_min": ("SpO2, daily low", "%", "Oxygen & breathing"),
            "resp": ("Respiratory rate", "breaths/min", "Oxygen & breathing"),
            "vo2max": ah.META["vo2max"],   # cardio fitness (#226)
            "sleep_h": ("Sleep", "hours", "Sleep"), "sleep_deep_min": ("Deep sleep", "min", "Sleep"),
            "sleep_rem_min": ("REM sleep", "min", "Sleep"), "sleep_light_min": ("Light sleep", "min", "Sleep"),
            "sleep_awake_min": ("Awake during sleep", "min", "Sleep"),
            "skin_temp": ("Skin temperature change", "°C", "Other"),
            "weight": ("Weight", "lb", "Body"), "body_fat": ("Body fat", "%", "Body"), "lean_mass": ("Lean mass", "lb", "Body"),
            "bone_mass": ("Bone mass", "lb", "Body"), "water_mass": ("Body water", "lb", "Body"),
            "bmr": ("Basal metabolic rate", "kcal/day", "Body"),
        }
        vitals = self._vitals_summary()   # home blood pressure and body temperature (#180, #184)
        META.update(VITALS_META)
        out.update(vitals.pop("days"))
        metrics = [{"key": k, "name": META[k][0], "unit": META[k][1], "group": META[k][2],
                    "pts": sorted(out[k].items())} for k in META if k in out]
        metrics += glucose.summary(self.db)   # blood glucose (#181): meter readings, and CGM days summarised
        ecgs = self._ecg_summary()   # ECGs and irregular rhythm notifications (#182), without their samples
        doses = self._meds_summary()   # medication doses logged in Apple Health (#235)
        return {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tz": self.meta("tz") or DEFAULT_TZ,
                "last_payload": self.meta("last_payload"), "metrics": metrics, "exercise": exercises, **vitals,
                **({"ecg": ecgs} if ecgs else {}), **({"med_doses": doses} if doses else {})}

    def write_summary(self):
        path = summary_file(self.slot)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.write_waves()   # first, so the summary never lists samples that aren't there yet (#182)
        crypto.write_file(path, json.dumps(self.summary(), separators=(",", ":")).encode())
        self._cycle_write()   # (#183)


# ---- menstrual cycle tracking, opt-in (#183): which profiles turned it on, and the deletions they asked for
def cycle_state():
    """({slots with cycle tracking on}, {slot: the latest deletion asked for}) from $KEYS_FILE, or None while it
    exists but couldn't be read yet: then nothing is kept, and nothing is deleted."""
    keys()   # reads the file again when it changed
    doc = _keys["doc"]
    if not isinstance(doc, dict):
        return (set(), {}) if _keys["sig"] is None else None   # no file: no profile has turned it on
    on = {s for s in doc.get("cycle") or [] if isinstance(s, str)}
    purge = doc.get("cycle_purge")
    return on, {str(k): str(v) for k, v in purge.items() if v} if isinstance(purge, dict) else {}


def cycle_on(slot):
    st = cycle_state()
    return st is not None and slot in st[0]


def cycle_file(slot):
    return os.path.join(os.path.dirname(summary_file(slot)), "cycle.json")


def _cycle_sweep_slot(stores, slot, on, purge):
    """cycle_sweep's work for one slot."""
    store, token = stores.get(slot), purge.get(slot)
    if store is not None:
        if token and token != store.meta("cycle_purged"):
            store.cycle_purge(token)
            if slot not in on and store.meta("cycle_clean") != "1":   # written as tracking went off, while it waits
                store.cycle_purge()
        elif slot not in on and (store.meta("cycle_clean") != "1" or   # (#1239.5) or cleaned of fewer types
                                 store.meta("cycle_left_out") != cycle.LEFT_OUT and not store.cycle_later):
            store.cycle_purge()
        elif not token and store.meta("cycle_purged") is not None:   # (#946) seen done by the app
            store.db.execute("DELETE FROM meta WHERE k IN ('cycle_purged', 'cycle_purged_at')")
            store.save()
            store._cycle_write()
    elif token:   # nothing ever received for it: nothing to delete, but say it's done
        path = cycle_file(slot)
        try:
            done = os.path.isfile(path) and json.loads(crypto.read_file(path)).get("purged") == token
        except Exception:
            done = False
        if not done:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            crypto.write_file(path, json.dumps({"on": slot in on, "purged": token, "records": [],
                                                "purged_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}).encode())


def cycle_sweep(stores):
    """Carry out what the app asked: a profile that turned tracking off keeps nothing (its records and every archived
    upload's go, once), and a deletion asked for is done once, and said back in cycle.json. Once the app no longer asks
    for it (it has seen it done, and forgotten it: cycle_tracking.forget_done, #935), what says it was done goes too
    (#946): the store's note of it, and cycle.json where tracking is off, so nothing here says it was ever on."""
    st = cycle_state()
    if st is None:
        return
    on, purge = st
    for slot in sorted(set(stores) | set(purge)):
        try:   # one profile that fails (its summary can't be written) doesn't hold up the others'
            _cycle_sweep_slot(stores, slot, on, purge)
        except Exception as e:
            log("FAILED the cycle records' sweep of a profile", quiet(e))   # (#1543) not which: that says it tracked
    # (#946) a deletion said done for a slot that never received anything (just above), no longer asked for: it goes
    top = os.path.join(DATA, "public", "profiles")
    for slot in [""] + sorted(n for n in (os.listdir(top) if os.path.isdir(top) else ()) if n.isdigit()):
        path = cycle_file(slot)
        if slot in stores or slot in purge or slot in on or os.path.isfile(os.path.join(slot_dir(slot), "watch.db")) or not os.path.isfile(path):
            continue
        try:
            doc = json.loads(crypto.read_file(path))
        except Exception:
            continue
        if isinstance(doc, dict) and doc.get("purged") and not doc.get("records"):
            os.remove(path)


DELETED_DONE = "deleted-slots.json"   # in $DATA: the deletion of slot "" done last (#588); a profile slot: its absence


def deleted_state():
    """{slot: the deletion asked for} from $KEYS_FILE: the slots of profiles deleted in the app (#588). None while it
    exists but couldn't be read yet: then nothing is deleted."""
    keys()   # reads the file again when it changed
    doc = _keys["doc"]
    if not isinstance(doc, dict):
        return {} if _keys["sig"] is None else None
    asked = doc.get("deleted")
    if not isinstance(asked, dict):
        return {}
    return {str(k): str(v) for k, v in asked.items() if v and (k == "" or str(k).isdigit())}


def slot_paths(slot):
    """Everything kept for a slot: its database and archived uploads, and its summary, ECG samples and cycle.json
    (what the app reads). A profile slot's are two folders; slot "", the top folder's own files (never keys/,
    profiles/, the other slots' public/profiles/ or a restore's before-restore-*/)."""
    if slot != "":
        return [slot_dir(slot), os.path.dirname(summary_file(slot))]
    pub = os.path.dirname(summary_file(""))
    return [os.path.join(DATA, n) for n in ("watch.db", "watch.db-wal", "watch.db-shm", "raw")] + unreadable("") + \
           [summary_file(""), os.path.join(pub, "ecg"), cycle_file(""), received_file("")]


def _remove(path):
    """Moved aside first (a name slots_on_disk skips), then deleted, so a failure halfway leaves no slot half there."""
    if not os.path.lexists(path):
        return
    aside = os.path.join(os.path.dirname(path), ".deleting-" + os.path.basename(path))
    shutil.rmtree(aside, ignore_errors=True)
    os.replace(path, aside)
    if os.path.isdir(aside) and not os.path.islink(aside):
        shutil.rmtree(aside)
    else:
        os.remove(aside)


def live_slots():
    """The slots a secret uploads to now."""
    return {slot for slot, _ in keys()}


def named_slots():
    """Every slot a profile in the app reads ("slots" in $KEYS_FILE, #593) or a secret uploads to. None when the file
    doesn't say (there's none, it couldn't be read yet, or an app from before #593 wrote it): then no slot is taken
    for one nothing names."""
    live = live_slots()
    doc = _keys["doc"]
    if not isinstance(doc, dict) or not isinstance(doc.get("slots"), list):
        return None
    return live | {str(s) for s in doc["slots"] if isinstance(s, (str, int))}


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _write_json(path, v):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(v, f)
    os.replace(tmp, path)


def _delete_slot(stores, slot):
    """Everything a slot keeps, and its database in memory. Returns whether anything was on disk."""
    stores.pop(slot, None)
    heard.pop(slot, None)   # (#1914) its note goes with its summary (slot_paths)
    forget(slot)   # (#1481)
    paths = [p for p in slot_paths(slot) if os.path.lexists(p)]
    for p in paths:
        _remove(p)
    said_written({}, drop=(slot,))   # (#1619) when its summary was written goes with it
    return bool(paths)


def slot_sweep(stores):
    """Carry out what the app asked when a profile was deleted (#588): everything its slot keeps is deleted, so no
    profile made later ever reads it. Never a slot a profile's secret still uploads to, nor one a profile reads. A
    profile slot's id never comes again, so it is deleted whenever anything of it is found (an upload that raced the
    deletion too). Slot "", which another profile may come to read: once for each deletion asked, and again whenever
    something is found there while no profile reads it and no secret takes it (an upload checked just before its
    secret went, #593); from an app that doesn't say which slots its profiles read, only once."""
    asked = deleted_state()
    if not asked:
        return
    live, named = live_slots(), named_slots()
    done_file = os.path.join(DATA, DELETED_DONE)
    done = _json(done_file)
    for slot, token in sorted(asked.items()):
        if slot in live or (named is not None and slot in named):
            continue
        if slot == "" and done.get("") == token and named is None:
            continue
        if _delete_slot(stores, slot):
            log(f"deleted what was kept for {slot or 'the first profile'}: its profile was deleted in the app")
        if slot == "" and done.get("") != token:
            done[""] = token
            _write_json(done_file, done)


ORPHANS = "orphan-slots.json"   # in $DATA: {slot: when it was first found with nothing naming it} (#593)


def slots_found():
    """Every slot something is kept for: "" and each profile slot with a folder (its database's or its summary's)."""
    out = set()
    for top in (os.path.join(DATA, "profiles"), os.path.join(DATA, "public", "profiles")):
        try:
            out |= {n for n in os.listdir(top) if n.isdigit()}
        except OSError:
            pass
    return sorted(s for s in out | {""} if any(os.path.lexists(p) for p in slot_paths(s)))


def orphan_sweep(stores, now=None):
    """A slot no profile reads and no secret uploads to (left by a profile deleted before #588, or by one the app
    forgot), deleted SLOT_GRACE after it's first found so (#593); found named again, it starts again. Nothing while
    $KEYS_FILE doesn't say which slots the app's profiles read."""
    now = time.time() if now is None else now
    named = named_slots()
    if named is None:
        return
    path = os.path.join(DATA, ORPHANS)
    seen = _json(path)
    found = {s: seen[s] if isinstance(seen.get(s), (int, float)) else now for s in slots_found() if s not in named}
    for slot, first in sorted(found.items()):
        if now - first >= SLOT_GRACE:
            if _delete_slot(stores, slot):
                log(f"deleted what was kept for {slot or 'the first profile'}: no profile or secret has named it since "
                    f"{datetime.fromtimestamp(first, timezone.utc).date()}")
            del found[slot]
    if found != seen:
        _write_json(path, found)


RESTORE_NAME = re.compile(r"before-restore-(\d{8}-\d{6})(?:-1)*")   # as apply_restore names them


def restore_sweep(now=None):
    """A before-restore-<time>/ folder (what was here before a restore: it may hold a profile deleted since) is
    deleted RESTORE_KEEP after it was made (#593). Only folders named as apply_restore names them."""
    now = time.time() if now is None else now
    try:
        names = os.listdir(DATA)
    except OSError:
        return
    for n in sorted(names):
        m = RESTORE_NAME.fullmatch(n)
        path = os.path.join(DATA, n)
        if not m or os.path.islink(path) or not os.path.isdir(path):
            continue
        try:
            made = max(datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").timestamp(), os.stat(path).st_mtime)
        except (ValueError, OSError):
            continue
        if now - made >= RESTORE_KEEP:
            _remove(path)
            log(f"deleted {n}: what was here before a restore, kept {RESTORE_KEEP / 86400:g} days")


def leftover_sweep():
    """What a deletion interrupted halfway left, moved aside (_remove's .deleting- names): deleted."""
    for top in (DATA, os.path.join(DATA, "profiles"), os.path.join(DATA, "public"), os.path.join(DATA, "public", "profiles")):
        try:
            names = os.listdir(top)
        except OSError:
            continue
        for n in names:
            p = os.path.join(top, n)
            if n.startswith(".deleting-"):
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)


def start_sweep(stores=None, now=None):
    """At start, before anything is loaded, and from time to time after: what deleted profiles kept (#588), slots
    nothing names past their grace period, before-restore-<time>/ folders past their time and deletions left halfway
    (#593), and (called only before it serves) the temporary files a stop left in raw/."""
    stores = {} if stores is None else stores
    leftover_sweep()
    temp_sweep()
    slot_sweep(stores)
    orphan_sweep(stores, now)
    restore_sweep(now)


EXERCISE_INSERT = ("INSERT OR REPLACE INTO exercise(uuid, start_t, end_t, day, type, name, title, duration, src, hr) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)")


def hae_workout_hr(w, s, e):
    """A Health Auto Export workout's heart rate (#197), as hrzones.packed writes it, or None: its minute-by-minute
    readings ("heartRateData": [{date, Min, Avg, Max}], or {date, qty}) and its average and maximum ("heartRate":
    {avg, max}, each {qty, units}; older versions "avgHeartRate" and "maxHeartRate"), the app's own figures winning."""
    rows = w.get("heartRateData") if isinstance(w.get("heartRateData"), list) else []
    readings, top = [], []
    for r in rows:
        if not isinstance(r, dict) or (t := hae_when(r.get("date"))) is None:
            continue
        v = number(r.get("Avg") if r.get("Avg") is not None else r.get("qty"))
        if v is not None:
            readings.append((int(t.timestamp()), v))
            top.append(number(r.get("Max")) or v)
    hist, avg, mx = hrzones.histogram(readings, int(s.timestamp()), int(e.timestamp()))
    hr = w.get("heartRate") if isinstance(w.get("heartRate"), dict) else {}
    a = number(hr.get("avg")) if hr.get("avg") is not None else number(w.get("avgHeartRate"))
    m = number(hr.get("max")) if hr.get("max") is not None else number(w.get("maxHeartRate"))
    if m is None and top:
        m = max(top)
    return hrzones.packed(hist, a if a is not None else avg, m if m is not None else mx) or None


def same_workout(s, e, s2, e2):
    """Whether two workouts (start, end in epoch seconds) are one recorded twice: Life Dashboard's and Health Auto
    Export's of the same run overlap for most of the shorter one."""
    return min(e, e2) - max(s, s2) >= 0.5 * max(1, min(e - s, e2 - s2))


LONG_WORKOUT = 2 * 86400   # (#1480) seconds: Life Dashboard's workouts longer than this are checked on their own


def sent_by_life_dashboard(ld):
    """(#1480) For Life Dashboard's workouts [(start, end)]: whether one is the same as a workout (start, end), by
    same_workout. Of those up to LONG_WORKOUT long, only those starting before its end, and not before its start less
    the longest of them, can overlap it: found by bisecting, not by comparing every pair. The few longer ones (a
    clock gone wrong) are checked each, so one of them doesn't widen every workout's window to all the others."""
    short = sorted((s, e) for s, e in ld if e - s <= LONG_WORKOUT)
    long_ = [(s, e) for s, e in ld if e - s > LONG_WORKOUT]
    starts = [s for s, _ in short]
    longest = max((e - s for s, e in short), default=0)

    def sent(s, e):
        near = short[bisect.bisect_left(starts, s - longest):bisect.bisect_left(starts, e)]
        return any(same_workout(s, e, a, b) for a, b in near) or any(same_workout(s, e, a, b) for a, b in long_)
    return sent


def is_hae(p):
    """A Health Auto Export upload: {"data": {"metrics": [...], "workouts": [...]}}, or its ECG and heart rate
    notification automations' {"data": {"ecg": [...]}} and {"data": {"heartRateNotifications": [...]}} (#182), or its
    medications automation's {"data": {"medications": [...]}} (#235)."""
    d = p.get("data") if isinstance(p, dict) else None
    return isinstance(d, dict) and any(k in d for k in ("metrics", "workouts", "ecg", "heartRateNotifications", "medications"))


HAE_DOSE = {"taken": "taken", "skipped": "skipped"}   # Apple Health's dose statuses that say what the person logged


def hae_dose(m):
    """One of Health Auto Export's dose events ({displayText, nickname?, start, scheduledDate?, status, dosage?, units,
    ...}) as (key, start, summary row or None): the row [start with its offset, name, "taken" | "skipped", dosage, units,
    "Apple Health"]; None for a status that isn't a dose logged (Not Interacted, Notification Not Sent, Snoozed, Not
    Logged, Unspecified). The key is the medication, the start and the scheduled time, so a status changed later
    replaces the dose. None altogether when it has no name or start it can read."""
    name = " ".join(str(m.get("displayText") or m.get("nickname") or "").split())[:300]   # the drug's name, as the records list it
    t = hae_when(m.get("start"))
    if not name or t is None:
        return None
    key = hashlib.sha256(f"{name.lower()}|{t.isoformat()}|{m.get('scheduledDate') or ''}".encode()).hexdigest()[:24]
    status = HAE_DOSE.get(" ".join(str(m.get("status") or "").lower().split()))
    if status is None:
        return key, int(t.timestamp()), None
    dose = number(m.get("dosage"))
    return key, int(t.timestamp()), [t.isoformat(), name, status, dose, str(m.get("units") or "") if dose is not None else "", APP["health_auto_export"]]


def ecg_files(slot):
    """The ECG samples written beside a slot's summary (#182)."""
    d = os.path.join(os.path.dirname(summary_file(slot)), "ecg")
    return [os.path.join(d, n) for n in sorted(os.listdir(d))] if os.path.isdir(d) else []


def hae_when(s):
    """Health Auto Export's dates, "2024-03-09 08:00:00 -0500" (or on a 12-hour clock, "8:00:00 AM -0500", maybe with
    a narrow space) -> an aware datetime in that offset, whose local date is the reading's day; None for one it can't
    read, or in year 1 or 9999 (#1486)."""
    if not isinstance(s, str):
        return None
    s = " ".join(s.replace(" ", " ").split())
    if (t := ah._when(s)) is not None:
        return within(t)
    for fmt in ("%Y-%m-%d %I:%M:%S %p %z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return within(datetime.strptime(s, fmt))
        except ValueError:
            pass
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return within(t) if t.tzinfo else None
    except ValueError:
        return None


def archive(body, slot=""):
    return _archive(body, slot)[0]


def _archive(body, slot):
    """(its digest, the file) of an upload archived under the slot's raw/."""
    now = datetime.now(timezone.utc)
    d = os.path.join(slot_dir(slot), "raw", now.strftime("%Y/%m/%d"))
    os.makedirs(d, exist_ok=True)
    digest = hashlib.sha256(body).hexdigest()
    path = os.path.join(d, f"{now.strftime('%H%M%S%f')}-{digest[:12]}.json.gz")
    crypto.write_file(path, gzip.compress(body))   # still named .json.gz: gzipped, then sealed
    return digest, path


def unarchive(path, slot):
    """Take an archived upload out again, and the day folders it leaves empty (never raw/ itself)."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    top, d = os.path.join(slot_dir(slot), "raw"), os.path.dirname(path)
    while d.startswith(top + os.sep):
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)


work = queue.Queue()
SEEN_MAX = 10000   # (#1481) the newest digests remembered a slot
seen, seen_lock = {}, threading.Lock()   # (#1481) {slot: {digest: None}}: what each slot has, folded in or queued


def first_time(slot, digest):
    """(#1481) Whether a slot hasn't an upload with this digest yet (its database had none at start, and none was taken
    since), noting that it has now. One it has is answered "ok" and not archived or queued again: a replay archived
    every time filled raw/ and held up the worker."""
    with seen_lock:
        got = seen.setdefault(slot, {})
        if digest in got:
            return False
        got[digest] = None
        if len(got) > SEEN_MAX:
            del got[next(iter(got))]
        return True


def unseen(slot, digest):
    """(#1481) An upload taken by first_time but not kept after all."""
    with seen_lock:
        seen.get(slot, {}).pop(digest, None)


def forget(slot):
    """(#1481) Every upload a slot had: its archive rewritten or deleted, they no longer stand for what it keeps."""
    with seen_lock:
        seen.pop(slot, None)


def seen_load(stores):
    """(#1481) As the receiver starts, before it serves: each slot's newest SEEN_MAX uploads folded in."""
    for slot, store in stores.items():
        for (digest,) in reversed(store.db.execute("SELECT digest FROM processed ORDER BY rowid DESC LIMIT ?", (SEEN_MAX,)).fetchall()):
            first_time(slot, digest)


SWEEP_EVERY = 3600   # seconds between the worker's sweeps of slots nothing names and old restore folders (#593)
SETTLE_EVERY = 60   # (#1481) seconds at most between settles while uploads keep coming


def fold(stores, item):
    """Fold one queued upload (its slot, where it's archived, its digest) into its slot's database, read from raw/
    (#1482: the queue holds no body). Returns whether it changed anything. Not for a slot no secret uploads to any
    more (its profile deleted since the upload was checked, #593): what it kept is being deleted."""
    slot, path, digest = item
    if slot not in live_slots():
        log("not folded in: no secret uploads to", slot or "the first profile", "any more")
        return False
    try:
        if slot not in stores:
            stores[slot] = Store(slot)
        body, waiting = read_raw(path), stores[slot]._cycle_waiting()
        rel = _in_raw(slot, path)
        if waiting and _waited(waiting, rel, _stamp(rel)):   # a deletion waits for this one: none of its cycle records
            body = cycle.keep(body, False)
        res = stores[slot].ingest(json.loads(body), digest)
        log("ingested", res, "for", slot or "first profile")
        changed = res not in ("skipped", "duplicate")
        if changed:   # (#1914) when it came, noted once its summary is written (settle)
            heard[slot] = max(heard.get(slot, 0), archived_at(slot, path))
        return changed
    except Exception as e:   # logged without what it held (quiet, #592): it stays in raw/, folded in again at next start
        log("FAILED to process payload", digest[:12], quiet(e))
        return False


def worker(stores):
    """Folds uploads in, one at a time; the sweeps run, and a slot's snapshot and summary are written, once uploads stop
    coming for 5 seconds, and (#1481) at least every SETTLE_EVERY while they keep coming."""
    dirty, swept = set(), time.monotonic()
    settled = swept
    while True:
        try:
            item = work.get(timeout=5)
        except queue.Empty:
            item = None
        if item is not None:
            if fold(stores, item):
                dirty.add(item[0])
            if time.monotonic() - settled < SETTLE_EVERY:
                continue
        try:
            slot_sweep(stores)   # (#588)
            if time.monotonic() - swept >= SWEEP_EVERY:   # (#593)
                swept = time.monotonic()
                orphan_sweep(stores)
                restore_sweep()
            dirty &= set(stores)   # a deleted slot's summary isn't written again
        except Exception as e:
            log("FAILED the slots' sweep", quiet(e))
        settle(stores, dirty)
        dirty, settled = set(), time.monotonic()


def settle(stores, dirty):
    """Once uploads stop coming: the cycle sweep (#183), then each changed slot's snapshot and summary."""
    try:
        cycle_sweep(stores)
    except Exception as e:
        log("FAILED the cycle records' sweep", quiet(e))
    written = {}
    for slot in sorted(dirty):
        try:
            stores[slot].save(); stores[slot].write_summary(); log("summary written:", slot or "first profile")
            written[slot] = int(time.time())   # its own time, right after its own summary (#1619)
        except Exception as e:
            log("FAILED to save", slot or "first profile", quiet(e))
            continue
        if slot in heard:
            said_received(slot, heard.pop(slot))
    if written:
        said_written(written)


STATUS_NAME = "receiver-status.json"   # beside $KEYS_FILE: {"version": 1, "slots": {slot: when its summary was last written}}
STATUS_MAX = 64 * 1024   # bytes, as the app reads it (server/watch_keys.py): a bigger file is taken for none
STATUS_SEAL = 64         # bytes the seal adds (marker, key id, nonce, tag)


def status_file():
    return os.path.join(os.path.dirname(KEYS_FILE), STATUS_NAME)


def _said_slots():
    """{slot: time} from the status file; {} when there's none or it can't be read (too big, not JSON, nested past the
    parser's depth, the wrong shape), so the next write replaces it."""
    try:
        with open(status_file(), "rb") as f:
            raw = f.read(STATUS_MAX + STATUS_SEAL + 1)
        # sealed (as it's written now); one the version before wrote, plain, passes through unseal and is sealed by the next write
        doc = json.loads(crypto.unseal(raw)) if len(raw) <= STATUS_MAX + STATUS_SEAL else None
    except Exception:
        return {}
    said = doc.get("slots") if isinstance(doc, dict) else None
    return {s: t for s, t in said.items() if isinstance(s, str) and isinstance(t, int) and not isinstance(t, bool)} \
        if isinstance(said, dict) else {}


def said_written(times, drop=()):
    """(#1619) When each slot's summary was last written ({slot: time}, each taken right after its own), in the keys
    folder, the one the app and the receiver necessarily share (the app writes the secrets there): written well after
    the summary the app sees, or with none there, the app reads another watch folder than this one, and Phone and
    watch says so (server/watch_keys.py). Merged with what's there, written whole (a temporary file renamed into
    place), once a settle, and only when something changes; drop: slots that go. Only slots and times. Nothing here
    escapes: a failure is logged (quietly) and never fails an upload, the worker or the start; it's only for telling."""
    try:
        path = status_file()
        kept = _said_slots()
        before = dict(kept)
        kept.update(times)
        for s in drop:
            kept.pop(s, None)
        if kept == before:
            return
        try:
            crypto.write_file(path, json.dumps({"version": 1, "slots": kept}, separators=(",", ":")).encode())   # sealed, a temporary file renamed into place
        except OSError as e:
            log("couldn't say when it wrote the summaries, in", path, type(e).__name__)
    except Exception as e:
        log("FAILED to say when it wrote the summaries", quiet(e))


def said_prune():
    """As it starts: a slot whose summary isn't here (a restore without its data, #227) leaves the status file, so the
    app doesn't take it for one written where it can't see. Written only when something goes; nothing escapes."""
    try:
        gone = [s for s in _said_slots() if not os.path.isfile(summary_file(s))]
    except Exception as e:
        log("FAILED to check the slots it said it wrote", quiet(e))
        return
    if gone:
        said_written({}, drop=gone)


RECEIVED_NAME = "received.json"   # (#1914) beside each summary: {"version": 1, "received": when its last upload came}
heard = {}   # (#1914) {slot: when its newest upload folded in since the last settle came}; the worker's alone


def received_file(slot):
    return os.path.join(os.path.dirname(summary_file(slot)), RECEIVED_NAME)


def _stamp_time(stamp):
    return int(datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc).timestamp())


def archived_at(slot, path):
    """When an archived upload came (its raw/ name says, as _archive gave it), unix time; now, if the name doesn't."""
    try:
        return _stamp_time("".join(os.path.relpath(path, os.path.join(slot_dir(slot), "raw")).split(os.sep))[:20])
    except ValueError:
        return int(time.time())


def said_received(slot, t):
    """(#1914) When the slot's last upload that changed anything came, beside its summary (the folder the app reads it
    from, so it's there whenever the summary is), for Sources' "Received" and the records page's "synced": set only
    here, from an upload, so a summary written again without one (a catch-up, --reprocess, a re-encryption, a sweep)
    leaves the time. Only the time; sealed. A failure is logged (quietly), never fails an upload or the start."""
    try:
        crypto.write_file(received_file(slot), json.dumps({"version": 1, "received": int(t)}, separators=(",", ":")).encode())
    except Exception as e:
        log("FAILED to say when", slot or "first profile", "last received an upload", quiet(e))


def _noted(slot):
    """The time in a slot's note, or None (none there, or not the shape said_received writes)."""
    try:
        with open(received_file(slot), "rb") as f:
            doc = json.loads(crypto.unseal(f.read(1025)))
    except Exception:
        return None
    t = doc.get("received") if isinstance(doc, dict) else None
    return t if isinstance(t, int) and not isinstance(t, bool) and t > 0 else None


def received_start(store):
    """(#1914) At start and after --reprocess, once its catch_up ran: an upload it folded in (one the receiver stopped
    before settling) moves the note on to its time, never back; a slot with a summary and no note (a restore sets
    public/ aside and its summary is written again; a receiver from before this wrote none) is noted with its newest
    archived upload's time. Never the time it starts."""
    slot = store.slot
    try:
        if not os.path.isfile(summary_file(slot)):
            return
        noted = _noted(slot)
        if noted is not None:
            try:
                t = _stamp_time(store.caught) if store.caught else None
            except ValueError:   # (a raw/ name not as _archive gives it)
                t = None
            if t is not None and t > noted:
                said_received(slot, t)
            return
        for stamp, _ in reversed(raw_files(slot)):
            try:
                t = _stamp_time(stamp)
            except ValueError:
                continue
            return said_received(slot, t)
    except Exception as e:
        log("FAILED to check when", slot or "first profile", "last received an upload", quiet(e))


class _InTime(io.RawIOBase):
    """A connection's bytes. A request's head is read within HEAD_SECONDS in all; once it's here `until` is None and the
    socket's own timeout is all there is."""
    def __init__(self, sock):
        self.sock, self.until = sock, None

    def readable(self):
        return True

    def readinto(self, b):
        if self.until is not None:
            left = self.until - time.monotonic()
            if left <= 0:
                raise TimeoutError("the head took too long")
            self.sock.settimeout(min(IDLE, left))
        return self.sock.recv_into(b)


class Server(ThreadingHTTPServer):
    def __init__(self, *a, **kw):
        self.slots = threading.BoundedSemaphore(MOST_CONNECTIONS)
        self.refused, self.said = 0, None
        super().__init__(*a, **kw)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):   # all the places are taken: this one is closed, and said now and then
            self.refused += 1
            now = time.monotonic()
            if self.said is None or now - self.said >= REFUSED_SAID:
                log(f"closed: too many connections open at once ({MOST_CONNECTIONS}); {self.refused} closed since the last line")
                self.said, self.refused = now, 0
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:   # no thread to answer it: its place given back
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):   # in place of socketserver's traceback on stderr (#592)
        log("FAILED to answer", client_address[0], quiet(sys.exc_info()[1]))


class H(BaseHTTPRequestHandler):
    server_version = "watch-receiver"
    timeout = IDLE   # (#1221.2) a socket silent this long is closed (handle_one_request's TimeoutError), its read let go

    def setup(self):
        super().setup()
        self.rfile.close()   # (the socket's own reader: its place in the socket's count given back)
        self.timed = _InTime(self.connection)
        self.rfile = io.BufferedReader(self.timed)

    def handle_one_request(self):
        self.timed.until = time.monotonic() + HEAD_SECONDS
        super().handle_one_request()

    def parse_request(self):
        ok = super().parse_request()
        self.timed.until = None   # the head is here: the body is timed by read_paced
        try:
            self.connection.settimeout(self.timeout)
        except OSError:
            pass
        return ok

    def _send(self, code, msg=b""):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(msg)))
        self.end_headers()
        self.wfile.write(msg)

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(204)
        self._send(404)

    def _refuse(self, code, wait=0, msg=b""):
        """Answer without reading the body, and close the connection (what's left of the body is never read)."""
        self.close_connection = True
        self.send_response(code)
        if wait:
            self.send_header("Retry-After", str(wait))
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(msg)))
        self.send_header("Connection", "close")
        self.end_headers()
        if msg:
            self.wfile.write(msg)

    def do_POST(self):
        if self.path.split("?")[0] not in ("/ingest", "/ingest/"):
            return self._send(404)
        given = (self.headers.get("X-Signature") or "").strip().encode()
        auth = (self.headers.get("Authorization") or "").strip()   # Health Auto Export's header: "Bearer <secret>"
        token = (auth[7:].strip() if auth[:7].lower() == "bearer " else "").encode()
        who = caller(self.client_address[0], self.headers.get_all("X-Forwarded-For") or [])   # (#1221.3)
        if not given and not token:   # (#222) neither signed nor carrying a secret: refused before reading anything
            log("rejected: neither signed nor a secret, from", who)
            return self._refuse(401)
        n = int(self.headers.get("Content-Length") or 0) if (self.headers.get("Content-Length") or "").isdigit() else 0
        if n <= 0 or n > MAX_BODY:
            return self._refuse(413 if n > MAX_BODY else 400)
        ip, slot, body = "ip:" + who, None, None
        if token:   # the secret itself: checked before the body is read, every one compared (#222)
            for s, key in keys():
                if hmac.compare_digest(key, token) and slot is None:
                    slot = s
        if slot is None and given:
            if (wait := throttle.wait(ip)):   # too many bad ones from this address lately: not read (#222)
                return self._refuse(429, wait)
            if not reading.acquire(blocking=False):   # (#1221.2) as many unchecked bodies as it reads at once
                log("refused: too many uploads being checked at once, from", who)
                return self._refuse(503, 30, BUSY)
            try:   # (#1221.2's re-review) a body that never arrives whole is a bad try too, as one that fails (#222):
                # else a caller could hold the reads by reconnecting, or skip the count by leaving just short of the end
                body = read_paced(self.connection, self.rfile, n, self.timeout)
            except TooSlow:
                throttle.fail(ip)
                log("refused: an upload came in too slowly, from", who)
                try:
                    return self._refuse(408, 0, SLOW)
                except OSError:   # gone meanwhile
                    return
            except TimeoutError:   # silent past the handler's timeout: closed by handle_one_request
                throttle.fail(ip)
                log("closed: an upload stopped coming, from", who)
                raise
            finally:
                reading.release()
            if body is None:   # it went before its body was all here: counted, nobody to answer
                throttle.fail(ip)
                log("rejected: an upload ended before its body was all sent, from", who)
                self.close_connection = True
                return
            for s, key in keys():   # every one compared, so the time taken doesn't say which matched
                expected = ("sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()).encode()
                if hmac.compare_digest(expected, given) and slot is None:
                    slot = s
        if slot is None and not given:   # (#1221.3) a wrong bearer secret: counted apart, never toward a signed upload's wait
            throttle.fail("bearer:" + who)
            log("rejected: wrong secret from", who)
            return self._refuse(429, wait) if (wait := throttle.wait("bearer:" + who)) else self._refuse(401)
        if slot is None:
            throttle.fail(ip)
            log("rejected: bad signature from", who)
            return self._refuse(401)
        if not take_read(slot):   # (#1482) as many as it reads and parses at once, two a profile
            log("refused: too many uploads being read at once, from", who)
            return self._refuse(503, 30, BUSY)
        try:
            self._keep(slot, body, n, who)
        finally:
            give_read(slot)

    def _keep(self, slot, body, n, who):
        """An upload whose secret is right: read (a bearer one), its cycle records left out, archived and queued."""
        # (#1701) signed, as the Life Dashboard Protocol sends, or with X-Signature beside a right bearer secret (it has
        # said it speaks the protocol: lead, 2026-12-18); a bearer one alone is Health Auto Export's
        signed = body is not None or bool((self.headers.get("X-Signature") or "").strip())
        free = shutil.disk_usage(DATA).free
        if free < max(MIN_FREE, 4 * n):   # the disk is nearly full: nothing is kept, and the phone tries again later (5xx)
            log("refused: the disk is nearly full, from", who)
            return self._refuse(503, 900, FULL)
        if body is None:   # (#1482) paced as an unchecked one is, as its read holds one of AUTH_READS
            try:
                body = read_paced(self.connection, self.rfile, n, self.timeout)
            except TooSlow:
                log("refused: an upload came in too slowly, from", who)
                try:
                    return self._refuse(408, 0, SLOW)
                except OSError:   # gone meanwhile
                    return
            if body is None:   # it went before its body was all here
                self.close_connection = True
                return
        if importers_common.json_cost_bytes(body) > PARSE_MEMORY:   # (as an importer's json_cost, before anything parses it)
            log("refused: an upload too large to read, from", who)
            return self._refuse(413, 0, TOO_BIG)
        why = refusal(body, signed)   # (#1701) nothing kept of it: nested past 64 levels, not an object, or (signed) not R29's
        if why:
            log(f"refused: an upload {why}, from", who)   # (so an owner whose phone shows failures finds why; no words of it)
            return self._send(400)
        try:   # cycle records left out unless this profile turned tracking on, before anything is kept (#183)
            body = cycle.keep(body, cycle_on(slot))
        except ValueError:
            return self._send(400)
        digest = hashlib.sha256(body).hexdigest()
        if not first_time(slot, digest):   # (#1481) sent before: kept already, or queued to be
            return self._send(200, b"ok")
        try:
            path = _archive(body, slot)[1]
        except BaseException:
            unseen(slot, digest)   # not kept: sent again, it's taken
            raise
        if slot not in live_slots():   # its secret went while this was checked and written (#593): not kept
            unarchive(path, slot)
            unseen(slot, digest)
            log("rejected: the secret went before the upload was kept, from", who)
            return self._refuse(401)
        work.put((slot, path, digest))
        self._send(200, b"ok")

    def log_message(self, *a):
        pass


def reprocess():
    for slot in slots_on_disk():
        db = os.path.join(slot_dir(slot), "watch.db")
        old = Store(slot)   # the deletions it has done (#183), kept across the rebuild
        done = {k: v for k in ("cycle_purged", "cycle_purged_at", "cycle_waiting") if (v := old.meta(k))}
        for ext in ("", "-wal", "-shm"):
            if os.path.exists(db + ext):
                os.remove(db + ext)
        store = Store(slot)
        for k, v in done.items():
            store.meta(k, v)
        store.db.commit()   # (an upload that fails below rolls back to here)
        n = store.catch_up()   # a new database: every upload in raw/
        store.save()
        store.write_summary()
        received_start(store)   # (#1914) the one noted stays; none there: the newest upload's
        log(f"reprocessed {len(raw_files(slot))} payloads of {slot or 'the first profile'} ({n} with new records)")


# ---- a backup's data, restored (#227): server.manage restore leaves it in keys/restore/, and it's moved in on start
RESTORED = ("watch.db", "raw", "profiles")   # what a backup holds of this folder; public/ is written again from it


def restore_dir():
    return os.path.join(os.path.dirname(KEYS_FILE), "restore")


def apply_restore():
    """Move a restored backup's data in, if server.manage restore left one: what is here now goes to
    $DATA/before-restore-<time>/ (deleted RESTORE_KEEP after, by restore_sweep, #593), with public/'s files (the
    folder stays: the app has it mounted by itself), which are written again from the restored databases. Returns
    that folder, or None. Stopped part-way, the next start goes on: once all that was here is aside, restore.json says so
    ("into"), so what is already moved in is never taken for it."""
    src = restore_dir()
    if not os.path.isfile(os.path.join(src, "restore.json")):
        return None
    try:
        with open(os.path.join(src, "restore.json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        doc = {}
    into = doc.get("into") if isinstance(doc, dict) else None
    if isinstance(into, str) and RESTORE_NAME.fullmatch(into):
        return _restore_in(src, os.path.join(DATA, into))
    aside = os.path.join(DATA, "before-restore-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    while os.path.exists(aside):
        aside += "-1"
    os.makedirs(aside)
    if isinstance(doc, dict) and isinstance(doc.get("aside"), list):   # (#1189) a backup with no data of this folder's
        # whose profile N is another than today's: only what today's profile N has here goes aside, the rest stays
        slots = [s for s in doc["aside"] if isinstance(s, str) and (s == "" or s.isdigit())]
        for slot in slots:
            for p in slot_paths(slot):
                if os.path.lexists(p):
                    dest = os.path.join(aside, os.path.relpath(p, DATA))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.move(p, dest)
        _restore_done(src)
        log(f"set aside the phone and watch data of {', '.join(f'profile {s}' if s else 'the first profile' for s in slots)}, another "
            f"profile than the restored backup's with the same number, in {aside}")
        return aside
    for n in RESTORED + ("watch.db-wal", "watch.db-shm"):
        if os.path.lexists(os.path.join(DATA, n)):
            shutil.move(os.path.join(DATA, n), os.path.join(aside, n))
    pub = os.path.join(DATA, "public")
    for n in os.listdir(pub) if os.path.isdir(pub) else ():
        os.makedirs(os.path.join(aside, "public"), exist_ok=True)
        shutil.move(os.path.join(pub, n), os.path.join(aside, "public", n))
    tmp = os.path.join(src, "restore.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**(doc if isinstance(doc, dict) else {}), "into": os.path.basename(aside)}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(src, "restore.json"))
    return _restore_in(src, aside)


def _restore_done(src):
    """The staged restore gone, restore.json first: a stop in the middle leaves nothing that asks for it again."""
    os.remove(os.path.join(src, "restore.json"))
    shutil.rmtree(src)


def _restore_in(src, aside):
    """The last half of apply_restore: the restored data moved in (what a stop left of it), then the staging goes."""
    for n in RESTORED:
        if os.path.lexists(os.path.join(src, n)):
            shutil.move(os.path.join(src, n), os.path.join(DATA, n))
    _restore_done(src)
    log(f"restored the phone and watch data from a backup; what was here is in {aside}")
    return aside


def settings_changed():
    """Whether receiver-settings.json is another than the one read at start (made, changed or removed)."""
    return _settings_sig() != SETTINGS_SIG


def settings_watch(srv, every=5, wait=60):
    """(#1121) Restart on a change to the settings the app copied here: once the uploads waiting are folded in (at most
    wait seconds; any left are archived already, and folded in at the next start), the server stops and the receiver
    exits."""
    while not settings_changed():
        time.sleep(every)
    log("its settings changed (Settings → General on the app): restarting to read them")
    until = time.monotonic() + wait
    while not work.empty() and time.monotonic() < until:
        time.sleep(0.5)
    srv.shutdown()


def load_key():
    try:
        crypto.keyring.load()
    except crypto.KeyError_ as e:
        sys.exit(f"{e} The setup service makes it (docker compose up); the receiver uses the app's key.")


if __name__ == "__main__":
    os.makedirs(DATA, exist_ok=True)
    load_key()
    apply_restore()   # a backup's data, restored with server.manage restore (#227)
    if "--reprocess" in sys.argv:
        reprocess(); sys.exit(0)
    if secret() is None and not os.path.isfile(KEYS_FILE):   # fail fast when there's no secret at all
        sys.exit(f"No secret: neither {SECRET_FILE} nor {KEYS_FILE} exists.")
    if (n := migrate()):
        log(f"encrypted {n} files with the current key")
    start_sweep()   # what deleted profiles kept (#588), slots nothing names and old restore folders (#593)
    stores, named = {}, named_slots()
    for slot in slots_on_disk():
        if slot == "" and named is not None and "" not in named and "" not in slots_found():
            continue   # nothing kept for slot "" and nothing names it: no empty summary written for it (#593)
        store = stores[slot] = Store(slot)
        try:   # one profile whose summary fails doesn't stop the receiver, as settle() (logged without what it held)
            if (n := store.catch_up()):
                log(f"folded in {n} uploads of {slot or 'the first profile'} archived since the last snapshot")
                store.save(); store.write_summary()
            elif not os.path.exists(summary_file(slot)):
                store.write_summary()
            received_start(store)   # (#1914) none noted (a restore, data from before): the newest upload's time
        except Exception as e:
            log("FAILED to save", slot or "first profile", quiet(e))
    cycle_sweep(stores)   # cycle records of profiles that haven't turned tracking on: none kept, not even archived (#183)
    seen_load(stores)   # (#1481) before serving: an upload each slot has isn't archived again
    said_prune()   # (#1619) only slots with a summary here
    log(f"taking uploads signed with {len(keys())} secret(s)")
    threading.Thread(target=worker, args=(stores,), daemon=True).start()
    log(f"listening on :{PORT}")
    srv = Server(("0.0.0.0", PORT), H)
    threading.Thread(target=settings_watch, args=(srv,), daemon=True).start()
    srv.serve_forever()
    sys.exit(0)   # its settings changed: Docker's restart policy starts it again, reading them
