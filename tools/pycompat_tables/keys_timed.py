"""keys_timed: a function's name, its arguments as a JSON list (each time as ISO 8601 with its offset), then what the
server's own code gives for them as JSON, or ! where it refuses them. A dose's name and key are expressions inside the
receiver's hae_dose, taken from its source by what they say: the receiver reads its settings as it is imported."""
import datetime, hashlib, json, random, sqlite3, types

from pycompat_tables.keys_source import Source, server, text, value

CRATE = "records"
UNICODE = "15.0.0"

RECEIVER = "../watch/receiver.py"
NAME = '" ".join(str(m.get("displayText") or m.get("nickname") or "").split())[:300]'
KEY = """hashlib.sha256(f"{name.lower()}|{t.isoformat()}|{m.get('scheduledDate') or ''}".encode()).hexdigest()[:24]"""

TIMES = ["2026-01-02T09:30:00+00:00", "2026-01-02T04:30:00-05:00", "2026-01-02T15:00:00+05:30",
         "2026-01-02T09:30:00.000001+00:00", "2026-01-02T09:30:00.999999-04:00", "2026-01-02T09:30:59+01:00",
         "2026-12-31T23:30:00-05:00", "2024-02-28T23:30:00-01:00", "2026-01-02T09:30:00+00:00:30",
         "2026-01-02T09:30:00-00:00:00.5", "2026-01-02T09:30:00+23:59", "0002-01-01T00:00:00+00:00",
         "9998-12-31T23:59:59-12:00", "0001-01-01T00:00:00+01:00", "9999-12-31T23:00:00-05:00"]


# uuids of every kind JSON has; the fractions are ones every SQLite writes alike
UUIDS = [None, "", " ", "0", "made-up-uuid", True, False, 0, 5, -1, 2**63 - 1, -2**63, 2**63, 10**30, 0.0, -0.0, 5.0,
         -1.5, 0.125, 1e16, 1e20, 1e-07, float("inf"), float("-inf"), float("nan"), [], ["a"], {}, {"a": 1}]


def moment(chance):
    offset = datetime.timezone(datetime.timedelta(minutes=chance.choice([0, 1, -300, 330, 345, 840, -720])))
    t = datetime.datetime(2000, 1, 1, tzinfo=offset) + datetime.timedelta(
        seconds=chance.randrange(10**9), microseconds=chance.choice([0, 0, 1, 500000]))
    return t.isoformat()


def rows(chance):
    yield from first_rows(chance)
    yield from stored_rows(random.Random("keys_timed stored"))


def first_rows(chance):
    times = TIMES + [moment(chance) for _ in range(40)]
    kinds = ["HKWorkoutActivityTypeRunning", "HKWorkoutActivityTypeOther", "", "a|b", "\u03b2 \U0001f600"]
    for start in times:
        yield "workout", [start, chance.choice(times), chance.choice(kinds)]
        yield "workout", [start, start, kinds[0]]
        for kind in ("ecg", "rhythm"):
            yield "ecg", [kind, start]
    names = [None, "", " ", "Made Up 10 mg", "  MADE   UP\x1f10 MG ", "\u0130buprofen", "\u0391\u03a3", "x" * 299 + " yz",
             "\U0001f600" * 301, "\u0130" * 300, 0, False, [], {}, 5, 5.0, True, ["a"]]
    scheduled = [None, "", "2026-01-02 08:00:00 -0500", " ", 0, 0.0, False, [], 5, 5.0, True, ["x", "it's"], {"a": 1.5}]
    for name in names:
        yield "app_dose", [name, "Nickname", TIMES[1], None]
        yield "app_dose", [None, name, TIMES[2], None]
    for said in scheduled:
        yield "app_dose", ["Made Up", None, TIMES[0], said]
    for start in times:
        yield "app_dose", ["Made Up", None, start, None]
    for _ in range(120):
        yield "app_dose", [chance.choice([*names, text(chance, 14)]), chance.choice([None, text(chance, 14)]),
                           chance.choice(times), chance.choice([None, value(chance)])]


def stored_rows(chance):
    """Added after the others, at the end, so that no row before them changes"""
    times = [None, "", "2026-01-02T09:30:00Z", 0, 5, 20260102, 1.5, True, False, [], ["a"], {}, {"a": "it's"}]
    ids = [*UUIDS, ["it's", None], "\u03b2 \U0001f600"]
    for kind in ("glucose", "flow", "period", "ovulation", "mucus", "spotting"):
        for uuid in ids:
            yield "record_id", [kind, uuid, "2026-01-02T09:30:00Z"]
        for at in times:
            yield "record_id", [kind, None, at]
    for kind in ("sleep", "ex", "heart_rate", "blood_pressure"):
        for uuid in UUIDS:
            yield "receiver_id", [kind, uuid, "2026-01-02T09:30:00Z"]
        yield "receiver_id", [kind, None, " 2026-01-02T09:30:00+05:30 "]
    edges = ["1969-12-31T23:59:59.500000+00:00", "1969-12-31T23:59:58+00:00", "1900-01-01T00:00:00.000001+00:00",
             "1970-01-01T00:00:00+00:00", "9998-12-31T23:59:59.999999+00:00"]
    for at in [*TIMES, *edges, *(moment(chance) for _ in range(20))]:
        yield "glucose_hae_id", [at]
        yield "hae_time_id", ["Made Up Watch", at]
    for source in [None, "", "a|b", 0, 5, 5.0, False, True, [], ["a"], {}, "\u03b2"]:
        yield "hae_time_id", [source, TIMES[1]]
        for other in (None, "", "Other", 7):
            yield "hae_night_id", [source, other, "2026-01-02"]
    lone, long = "a\ud800", "x" * 299
    for display in (None, "", 0, False, [], {}, " ", "Made Up", lone, [lone], {"b\udfff": 1}, long + "\ud800",
                    long + "x\ud800", long + " \ud800", "  " * 200 + long + "\ud800", "\ud83d\ude00"):
        for nickname in (None, "Nickname", lone):
            yield "dose_holds_replacement", [display, nickname, None]
    for said in ("", 0, "2026-01-02", lone, [lone], {"a": "\udc00"}, "x" * 400 + "\ud800"):
        yield "dose_holds_replacement", ["Made Up", None, said]


def lines():
    server()
    from server import crypto, cycle, ecg, glucose
    from server.importers import apple_health
    src, at = Source(), datetime.datetime.fromisoformat

    def app_dose(display, nickname, start, scheduled):
        m = {"displayText": display, "nickname": nickname, "scheduledDate": scheduled}
        name = src(RECEIVER, NAME, m=m, str=str)
        if not name:
            return None
        return src(RECEIVER, KEY, hashlib=hashlib, name=name, t=at(start), m=m)

    def dose_holds_replacement(display, nickname, scheduled):
        # as the reader hands a bearer upload over
        m = crypto.mended({"displayText": display, "nickname": nickname, "scheduledDate": scheduled})
        said = src(RECEIVER, NAME, m=m, str=str), str(src(RECEIVER, "m.get('scheduledDate') or ''", m=m))
        return any("\ufffd" in one for one in said)

    def first(call, at):
        """What the first statement the server's function runs is given at `at`; None where it runs none"""
        ran = []
        call(types.SimpleNamespace(execute=lambda sql, params: ran.append(params)))
        return ran[0][at] if ran else None

    def record_id(kind, uuid, said):
        # from_before gives the id of any record; the upload path has to give the same, and may keep none only of a time
        # its module can't read
        if kind == "glucose":
            module, r = glucose, {"uuid": uuid, "time": said, "milligrams_per_deciliter": 100}
            got = first(lambda c: glucose.from_before(c, {"blood_glucose": [r]}), 1)
            kept = first(lambda c: glucose.from_health_connect(c, {"blood_glucose": [r]}, datetime.timezone.utc), 2)
        else:
            key = next(k for k, v in cycle.HC.items() if v == kind)
            module, r = cycle, {"uuid": uuid, "flow": 2, "result": 1, "appearance": 2}
            r.update({"start_time": said, "end_time": said} if kind == "period" else {"time": said})
            got = first(lambda c: cycle.from_before(c, {key: [r]}), 1)
            kept = first(lambda c: cycle.from_health_connect(c, {key: [r]}, datetime.timezone.utc), 2)
        assert kept == got or kept is None and module._instant(said) is None, \
            f"{module.__name__} writes a record's id two ways"
        return got

    def stored(value):
        """value as a TEXT column of the receiver's database keeps it"""
        db = sqlite3.connect(":memory:")
        try:
            db.execute("CREATE TABLE t(uuid TEXT)")
            db.execute("INSERT INTO t VALUES(?)", (value,))
            return db.execute("SELECT uuid FROM t").fetchone()[0]
        finally:
            db.close()

    def receiver_id(kind, uuid, said):
        field = {"sleep": "session_end_time", "ex": "start_time"}.get(kind, "time")
        expression = {"sleep": """r.get("uuid") or f"sleep@{r['session_end_time']}\"""",
                      "ex": """r.get("uuid") or f"ex@{r['start_time']}\""""}.get(
                          kind, """r.get("uuid") or f"{key}@{r['time']}\"""")
        return stored(src(RECEIVER, expression, r={"uuid": uuid, field: said}, key=kind))

    def glucose_hae_id(said):
        when = at(said)
        if when.tzinfo is None:
            raise ValueError("the receiver reads only times with an offset")
        m = {"units": "mg/dL", "data": [{"date": said, "qty": 100}]}
        return first(lambda c: glucose.from_hae(c, m, lambda _: when), 2)

    def hae_time_id(source, said):
        m = {"name": "menstrual_flow", "data": [{"source": source, "date": said, "flow": 2}]}
        return first(lambda c: cycle.from_hae(c, m, at), 2)

    def hae_night_id(source, sleep_source, day):
        r = {"source": source, "sleepSource": sleep_source}
        src_ = src(RECEIVER, 'str(r.get("source") or r.get("sleepSource") or "")', r=r, str=str)
        return src(RECEIVER, """f"{src}|{(hae_when(r.get('date')) or end).date().isoformat()}\"""", src=src_, r=r,
                   hae_when=lambda _: None, end=datetime.datetime.fromisoformat(day))

    functions = {"dose_holds_replacement": dose_holds_replacement, "record_id": record_id, "receiver_id": receiver_id, "glucose_hae_id": glucose_hae_id,
                 "hae_time_id": hae_time_id, "hae_night_id": hae_night_id,
                 "workout": lambda start, end, kind: apple_health.workout_key(at(start), at(end), kind),
                 "ecg": lambda kind, start: ecg.key(kind, at(start)), "app_dose": app_dose}
    out, seen = [], set()
    for name, args in rows(random.Random(16)):
        said = json.dumps(args)
        if (name, said) in seen:
            continue
        seen.add((name, said))
        try:
            got = json.dumps(functions[name](*json.loads(said)))
        except (ValueError, OverflowError, sqlite3.Error):
            got = "!"
        out.append(f"{name}\t{said}\t{got}")
    return out
