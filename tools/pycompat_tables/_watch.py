"""What the tables watch_rows and watch_saved share: watch/receiver.py on a folder of its own, made-up uploads from both
phone apps, and each upload as the rows its _ingest writes, in the terms of crates/store/src/watchdb/tables.rs."""
import contextlib, datetime as dt, hashlib, importlib.util, json, os, random, sqlite3, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY = bytes(range(32))   # made up
START = dt.datetime(2026, 12, 31, 23, 59, 58, 999990, dt.timezone.utc)
IOS = "healthkit_ios"


class Clock(dt.datetime):
    """In place of the receiver's datetime: now() is at, which a run moves on"""
    at = START

    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(Clock.at.timestamp(), tz).replace(microsecond=Clock.at.microsecond)


class Cursor(sqlite3.Cursor):
    def execute(self, sql, params=()):
        self.connection.said.append((" ".join(sql.split()), tuple(params)))
        return super().execute(sql, params)


class Recorded(sqlite3.Connection):
    """A connection that keeps each statement it is given"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.said = []

    def cursor(self, factory=Cursor):
        return super().cursor(factory)

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)


@contextlib.contextmanager
def receiver(tracked=lambda: True):
    """watch/receiver.py on an empty folder, its clock Clock's; tracked() says whether the profile tracks its cycle"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto
    spec = importlib.util.spec_from_file_location("watch_receiver_of_tables", os.path.join(ROOT, "watch", "receiver.py"))
    rx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rx)
    connect, pack = sqlite3.connect, rx.ecg.pack
    keyring, Clock.at = crypto.keyring, START
    crypto.keyring = crypto.Keyring(os.devnull)
    crypto.keyring.hand_over([KEY])
    sqlite3.connect = lambda *args, **kwargs: connect(*args, factory=Recorded, **kwargs)
    rx.ecg.pack = lambda wave: json.dumps(wave).encode("ascii")   # gzip's bytes depend on the machine's zlib
    rx.datetime, rx.log, rx.cycle_on, rx.DEFAULT_TZ = Clock, lambda *a: None, lambda slot: tracked(), "UTC"
    try:
        with tempfile.TemporaryDirectory() as folder:
            rx.DATA = folder
            yield rx
    finally:
        sqlite3.connect, rx.ecg.pack, crypto.keyring = connect, pack, keyring
        crypto._ciphers.clear()


def body_of(payload):
    return json.dumps(payload).encode("ascii")


def digest_of(body):
    return hashlib.sha256(body).hexdigest()


FIELDS = {   # a table's INSERT, and the field of Taken its rows are in
    "samples(type,": "samples", "sleep VALUES": "sleep", "exercise(uuid,": "exercise", "hae_points VALUES": "points",
    "hae_vitals VALUES": "vitals", "glucose VALUES": "glucose", "cycle VALUES": "cycle", "hae_doses VALUES": "doses"}


def take(rx, store, payload):
    """(what ingest answers, the upload as a Taken) of one upload folded into store"""
    out = {name: [] for name in ("samples", "buckets", "sleep", "exercise", "totals", "deletions", "points", "nights",
                                 "vitals", "glucose", "ecg", "doses", "cycle")}
    hae = rx.is_hae(payload)
    out["tracking"] = "unwanted" if rx.cycle.holds(payload) and not rx.cycle_on("") else "nothing"
    bucket, ecg, cycle = rx.Store._bucket, rx.Store._ecg_hae, rx.Store._cycle_in

    def a_bucket(self, c, key, r, day):
        s, e = rx.parse_t(r["bucket_start"]), rx.parse_t(r["bucket_end"])
        if s is not None and e is not None:
            n, *rest = (rx.number(r.get(f)) for f in ("sample_count", "avg", "min", "max", "total"))
            out["buckets"].append([key, int(s.timestamp()), int(e.timestamp()), day(s), n or 0, *rest, bool(r.get("complete"))])
        return bucket(self, c, key, r, day)

    def the_ecgs(self, c, d):
        events, waves, _ = rx.ecg.from_hae(d, rx.hae_when)
        out["ecg"] += [[ev["key"], ev["start"], json.dumps(ev),
                        rx.ecg.pack(waves[ev["key"]]).decode("ascii") if ev["key"] in waves else None] for ev in events]
        return ecg(self, c, d)

    def cycles(self, fold):
        if rx.cycle_on(""):
            out["tracking"] = "kept"
        return cycle(self, fold)

    rx.Store._bucket, rx.Store._ecg_hae, rx.Store._cycle_in = a_bucket, the_ecgs, cycles
    store.db.said.clear()
    try:
        answer = store.ingest(payload, digest_of(body_of(payload)))
    finally:
        rx.Store._bucket, rx.Store._ecg_hae, rx.Store._cycle_in = bucket, ecg, cycle
    for sql, params in store.db.said:
        params = list(params)
        for start, name in FIELDS.items():
            if sql.startswith("INSERT OR REPLACE INTO " + start):
                out[name].append(params + [False] if name in ("glucose", "cycle") else params)
        if sql.startswith("DELETE FROM glucose WHERE app='hc'"):
            out["glucose"][-1][-1] = True
        elif sql.startswith("DELETE FROM cycle WHERE app='hc'"):
            out["cycle"][-1][-1] = True
        elif sql.startswith("DELETE FROM hae_doses"):
            out["doses"].append([params[0], 0, None])
        elif sql.startswith("DELETE FROM hae_sleep WHERE night"):
            out["nights"].append([params[0], []])
        elif sql.startswith("INSERT OR REPLACE INTO hae_sleep"):
            if len(params) == 4:
                out["nights"].append([None, []])
            out["nights"][-1][1].append(params[:4])
    out.update(sequence=None, zone=None, last_payload=None)
    if not hae:
        out["sequence"] = seq = rx.sequence(payload.get("sequence"))
        out["zone"] = payload["timezone"] if rx.known_zone(payload.get("timezone")) else None
        out["last_payload"] = str(payload.get("timestamp") or "")
        who = rx.sender(payload)
        out["totals"] = [[t["date"], rx.ANDROID if who is None else who, seq,
                          *(rx.number(t.get(k)) for k in ("steps", "distance_meters", "active_calories", "total_calories"))]
                         for t in payload.get("daily_totals") or []
                         if isinstance(t, dict) and isinstance(t.get("date"), str) and rx.DAY.fullmatch(t["date"])]
        out["deletions"] = [[d.get("type"), d["uuid"]] for d in payload.get("deleted_records") or [] if d.get("uuid")]
    return answer, out


def cell(value):
    return {"blob": value.decode("ascii")} if isinstance(value, bytes) else value


def schema(db):
    return [list(r) for r in db.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid")]


def dump(db):
    """Every row of every table, in the order of their numbers, or of their keys where they have none"""
    out = {}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY rowid").fetchall():
        order = {"glucose": "app, src, id", "cycle": "app, kind, id"}.get(name, "rowid")
        out[name] = [[cell(v) for v in row] for row in db.execute(f"SELECT * FROM {name} ORDER BY {order}")]
    return out


# ---------------------------------------------------------------- made-up uploads
ZONES = ("America/Chicago", "Pacific/Auckland", "UTC", None, "Nowhere/Made_Up")
SENDERS = (None, "health_connect", IOS, IOS, "another.app", "A second app")
SOURCES = ("Fictional Watch", "Fictional Ring", None)
SAMPLES = {"heart_rate": "bpm", "resting_heart_rate": "bpm", "heart_rate_variability": "heart_rate_variability_millis",
           "oxygen_saturation": "percentage", "respiratory_rate": "rate", "skin_temperature": "delta_celsius",
           "body_temperature": "celsius", "blood_pressure": "systolic", "weight": "kilograms", "body_fat": "percentage",
           "vo2_max": "vo2_milliliters_per_minute_kilogram"}
DAYS = ("2026-03-07", "2026-03-08", "2026-03-09")


class Draw:
    """Made-up uploads. exact: every amount is in eighths and no zero has a sign, so that SQLite adds them and keeps them
    alike in every version. passed: test and Screen Time uploads, which the receiver passes over, and sexual activity, which
    it only finds to take out, are drawn too"""
    def __init__(self, seed, exact=True, passed=False):
        self.r, self.exact, self.passed = random.Random(seed), exact, passed

    def some(self, most, make):
        return [make() for _ in range(self.r.randint(0, most))]

    def amount(self, low, high):
        return self.r.randint(low * 8, high * 8) / 8 if self.exact else self.r.choice(
            (self.r.uniform(low, high), round(self.r.uniform(low, high), 1), self.r.randint(low, high)))

    def maybe(self, value, odds=0.5):
        return value if self.r.random() < odds else None

    def time(self):
        return f"{self.r.choice(DAYS)}T{self.r.randint(0, 23):02}:{self.r.choice((0, 5, 30)):02}:00" + self.r.choice(("Z", "+00:00", "-06:00"))

    def source(self, record):
        source = self.r.choice(SOURCES)
        return {**record, "source": source} if source else record

    def uuid(self, kind, record):
        return {**record, "uuid": f"{kind}-{self.r.randint(0, 5)}" + self.r.choice(("", "", "#1", "#2"))} if self.r.random() < 0.8 else record

    def sample(self, kind):
        if kind in ("heart_rate", "heart_rate_variability", "oxygen_saturation") and self.r.random() < 0.4:
            return self.bucket(kind)
        r = {"time": self.time(), SAMPLES[kind]: self.r.choice((self.amount(40, 130), self.amount(40, 130), "61.5", "no number"))}
        if kind == "blood_pressure":
            r.update(diastolic=self.amount(50, 90), **({"pulse": 62} if self.r.random() < 0.5 else {}))
        if kind == "heart_rate_variability" and self.r.random() < 0.5:
            r["method"] = self.r.choice(("rmssd", "sdnn", "other"))
        return self.source(self.uuid(kind, r))

    def bucket(self, kind):
        day, hour = self.r.choice(DAYS), self.r.randint(6, 8)
        out = {"bucket_start": f"{day}T{hour:02}:00:00Z", "bucket_end": f"{day}T{hour + 1:02}:00:00Z",
               "sample_count": self.r.choice((0, 1, 2, 4, 2.5, None)), "complete": self.r.choice((True, False, False, None))}
        for name in ("avg", "min", "max", "total"):
            if self.r.random() < 0.7:
                out[name] = self.r.choice((self.amount(0, 90), 0.0, 0.0 if self.exact else -0.0, None))
        return out

    def life_dashboard(self):
        r = self.r
        p = {"timestamp": r.choice(DAYS) + "T09:00:00Z", "sequence": r.choice((1, 2, 3, 4, 5.0, None, "x", 2.5)),
             "timezone": r.choice(ZONES), "source": r.choice(SENDERS)}
        for name in ("timestamp", "sequence", "timezone", "source"):
            if p[name] is None or r.random() < 0.05:
                del p[name]
        for kind in SAMPLES:
            if r.random() < 0.4:
                p[kind] = self.some(4, lambda: self.sample(kind))
        for kind in ("steps", "active_calories"):
            if r.random() < 0.3:
                p[kind] = self.some(3, lambda: self.bucket(kind))
        if r.random() < 0.4:
            p["sleep"] = self.some(2, lambda: self.source(self.uuid("sleep", {
                "session_end_time": self.time(), "duration_seconds": r.choice((27000, 100.5, None)),
                "stages": [{"stage": r.choice(("deep", "rem", "awake", 5)), "duration_seconds": r.choice((600, 30.5, "x"))}
                           for _ in range(r.randint(0, 3))]})))
        if r.random() < 0.4:
            p["exercise"] = self.some(2, lambda: self.source(self.uuid("exercise", {
                "start_time": self.time(), "end_time": self.time(), "type": r.choice(("79", "56")), "name": r.choice(("running", None)),
                "title": r.choice(("Morning run", None)), "duration_seconds": r.choice((1800, 1800.5, None))})))
        if r.random() < 0.5:
            p["blood_glucose"] = self.some(4, lambda: self.source(self.uuid("glucose", {
                "time": self.time(), "milligrams_per_deciliter": self.amount(60, 200), "specimen_source": r.choice((1, 2, None))})))
        for name, more in (("menstruation_flow", {"flow": 2}), ("ovulation_test", {"result": 1}),
                           ("intermenstrual_bleeding", {}), ("cervical_mucus", {"appearance": 3, "sensation": 2})):
            if r.random() < 0.2:
                p[name] = self.some(2, lambda: self.source(self.uuid(name, {"time": self.time(), **more})))
        if r.random() < 0.1:
            p["basal_body_temperature"] = [{"time": self.time(), "celsius": 36.5}]
        if r.random() < 0.6:
            p["daily_totals"] = [{"date": day, "steps": r.choice((r.randint(0, 9000), None)), "distance_meters": self.maybe(self.amount(0, 900)),
                                  "active_calories": self.maybe(self.amount(0, 900)), "total_calories": self.maybe(self.amount(900, 2000))}
                                 for day in r.sample(DAYS, r.randint(1, 3))] + [{"date": "no day", "steps": 5}]
        if r.random() < 0.4:
            kinds = [*SAMPLES, "sleep", "exercise", "blood_glucose", "menstruation_flow", "ovulation_test", "made_up"]
            p["deleted_records"] = self.some(5, lambda: (lambda k: {"type": k, "uuid": f"{k.split('_')[-1] if 'glucose' in k else k}-{r.randint(0, 5)}"})(r.choice(kinds)))
        if self.passed:
            if r.random() < 0.25:
                p["sexual_activity"] = self.some(2, lambda: {"time": self.time(), "protection_used": r.choice((1, 2))})
            if r.random() < 0.1:
                p["deleted_records"] = [*p.get("deleted_records", []), {"type": "sexual_activity", "uuid": "sexual_activity-1"}]
            if r.random() < 0.2:
                p["test"] = True
            elif r.random() < 0.2:
                p["source"] = "screen_time"
        return p

    def when(self, day=None):
        return f"{day or self.r.choice(DAYS)} {self.r.randint(0, 23):02}:{self.r.choice((0, 30)):02}:00 {self.r.choice(('-0600', '+1300'))}"

    def rows(self, make):
        return self.some(4, lambda: self.source({"date": self.when(), **make()}))

    def health_auto_export(self):
        r, metrics = self.r, []
        for name, units in (("step_count", "count"), ("heart_rate", "count/min"), ("walking_running_distance", "km"),
                            ("blood_oxygen_saturation", "%"), ("weight_body_mass", "kg"), ("heart_rate_variability", "ms")):
            if r.random() < 0.4:
                metrics.append({"name": name, "units": units, "data": self.rows(lambda: r.choice((
                    {"qty": self.amount(0, 90)}, {"Avg": self.amount(50, 60), "Min": self.amount(40, 50), "Max": self.amount(60, 90)}, {"qty": "x"})))})
        if r.random() < 0.5:
            metrics.append({"name": "sleep_analysis", "data": self.some(4, self.sleep)})
        if r.random() < 0.3:
            metrics.append({"name": "blood_glucose", "units": "mg/dL", "data": self.rows(lambda: {"qty": self.amount(60, 200)})})
        if r.random() < 0.3:
            metrics.append({"name": "blood_pressure", "units": "mmHg", "data": self.rows(
                lambda: {"systolic": self.amount(100, 140), "diastolic": self.amount(60, 90), **({"pulse": 60} if r.random() < 0.5 else {})})})
        if r.random() < 0.3:
            metrics.append({"name": "body_temperature", "units": r.choice(("degC", "degF")), "data": self.rows(lambda: {"qty": self.amount(36, 38)})})
        if r.random() < 0.3:
            metrics.append({"name": "menstrual_flow", "data": self.rows(lambda: {"value": r.choice(("Light", "Heavy", "?"))})})
        d = {"metrics": metrics}
        if r.random() < 0.4:
            d["workouts"] = self.some(3, lambda: {"name": r.choice(("Running", "Outdoor Walk")), "start": self.when(DAYS[0]), "end": self.when(DAYS[1]),
                                                  "duration": r.choice((1800, {"qty": 30, "units": "min"}, None)),
                                                  **({"heartRateData": self.rows(lambda: {"Avg": 90, "Max": 120})} if r.random() < 0.5 else {})})
        if r.random() < 0.4:
            d["ecg"] = self.some(3, lambda: {"start": r.choice(DAYS) + " 08:00:00 -0600", "classification": r.choice(("Sinus Rhythm", None)),
                                             "averageHeartRate": self.maybe(64), "source": self.maybe("Fictional Watch \u00e9"), "samplingFrequency": 512,
                                             **({"voltageMeasurements": [{"date": i, "voltage": i * 1.5, "units": "mcV"} for i in range(r.randint(1, 4))]}
                                                if r.random() < 0.5 else {})})
            d["heartRateNotifications"] = [{"start": r.choice(DAYS) + " 09:00:00 -0600", "heartNotification": "Irregular Rhythm"}]
        if r.random() < 0.4:
            d["medications"] = self.some(4, lambda: {"displayText": r.choice(("Fictionol 5 mg", "Madeupine")), "start": r.choice(DAYS) + " 08:00:00 -0600",
                                                     "status": r.choice(("Taken", "Skipped", "Not Logged")), "dosage": r.choice((1, 2.5, None)), "units": "tablet"})
        return {"data": d}

    def sleep(self):
        r, source = self.r, self.r.choice(("Fictional Watch", "Fictional Ring"))
        if r.random() < 0.5:
            day = r.choice(DAYS)
            return {"startDate": f"{day} 0{r.randint(1, 3)}:00:00 -0600", "endDate": f"{day} 0{r.randint(3, 6)}:30:00 -0600",
                    "value": r.choice(("Core", "Deep", "REM", "Awake", "In Bed")), "source": source}
        day = r.choice(DAYS)
        return {"date": f"{day} 00:00:00 -0600", "sleepEnd": f"{day} 0{r.randint(6, 8)}:00:00 -0600", "source": source,
                **{k: r.choice((0, 0.5, 1.25, 2)) for k in ("deep", "rem", "core", "awake") if r.random() < 0.7},
                **({"totalSleep": r.choice((0, 7.5))} if r.random() < 0.5 else {})}

    def upload(self):
        return self.life_dashboard() if self.r.random() < 0.6 else self.health_auto_export()
