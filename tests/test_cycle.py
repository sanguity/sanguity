#!/usr/bin/env python3
"""Menstrual cycle tracking, opt-in (#183; server/cycle.py, cycle_tracking.py, routes_cycle.py, watch/receiver.py).

Off, nothing is kept: the receiver takes every cycle record out of an upload before it archives it (raw/ and its
database never see them), and sexual activity is taken out of every upload, on or off. On, Health Connect's and
Apple Health's records (fictional payloads in each app's shape) are kept and shown as spans and marks, in words that
describe. Deleting (or turning it off) removes them from the receiver's database and every archived upload, and
hides them at once. Only owners turn it on, off or delete; owners and editors see it; viewers get nothing. Never in
a share link; in an export and the visit summary only when ticked. All data here is fictional.

  python3 tests/test_cycle.py
"""
import datetime, errno, glob, gzip, hashlib, hmac, importlib.util, io, json, os, re, shutil, sqlite3, sys, tarfile, tempfile, threading, time, unittest, urllib.request, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-cycle-test-")
RX = os.path.join(TMP, "rx")   # the receiver's DATA, laid out as compose mounts it for the app
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(RX, "public", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_KEYS=os.path.join(RX, "keys", "receiver-secrets.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles", "rx/keys", "rx/public"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, cycle, cycle_tracking, db as dbm, export, main, profiles as prof, records, settings, share_links, whats_new  # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
spec = importlib.util.spec_from_file_location("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
rx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rx)
rx.DATA, rx.KEYS_FILE, rx.SECRET_FILE = RX, os.environ["SANGUITY_WATCH_KEYS"], os.path.join(TMP, "no-legacy-secret")

H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
TZ = "America/Chicago"
FLOWS = [("2026-03-02", 1), ("2026-03-03", 2), ("2026-03-04", 3), ("2026-03-05", 2), ("2026-03-06", 1)]
# words a cycle feature must never say: no predictions, no fertile windows, no judgements
PREDICTS = re.compile(r"predict|fertil|expected|next period|likely|window|late|irregular|normal|should", re.I)


def utc(day, hour=8):
    """A local Chicago time (UTC-6 in March) as Health Connect's instant."""
    t = datetime.datetime.fromisoformat(f"{day}T{hour:02d}:00:00") + datetime.timedelta(hours=6)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def ldc(seq=1, **extra):
    """Life Dashboard's upload: a period logged as one, its flow day by day, an ovulation test, cervical
    mucus, spotting, sexual activity (never kept), basal body temperature, and steps (always kept)."""
    return {"source": "health_connect", "timezone": TZ, "sequence": seq, "timestamp": "2026-03-20T12:00:00Z",
            "menstruation_period": [{"uuid": "hc-period-1", "start_time": "2026-03-02T06:00:00Z", "end_time": "2026-03-07T06:00:00Z", "source": "Fictional Cycle App"}],
            "menstruation_flow": [{"uuid": f"hc-flow-{d}", "time": utc(d), "flow": f, "source": "Fictional Cycle App"} for d, f in FLOWS],
            "ovulation_test": [{"uuid": "hc-ovu-1", "time": utc("2026-03-15"), "result": "RESULT_POSITIVE", "source": "Fictional Cycle App"}],
            "cervical_mucus": [{"uuid": "hc-mucus-1", "time": utc("2026-03-14"), "appearance": 5, "sensation": 1, "source": "Fictional Cycle App"}],
            "intermenstrual_bleeding": [{"uuid": "hc-spot-1", "time": utc("2026-03-19", 22), "source": "Fictional Cycle App"}],   # 04:00 UTC the 20th
            "sexual_activity": [{"uuid": "hc-sex-1", "time": utc("2026-03-12"), "protection_used": 1}],
            "basal_body_temperature": [{"uuid": "hc-bbt-1", "time": utc("2026-03-12"), "celsius": 36.4}],
            "steps": [{"bucket_start": "2026-03-10T14:00:00Z", "bucket_end": "2026-03-10T15:00:00Z", "total": 900, "complete": True}],
            "daily_totals": [{"date": "2026-03-10", "steps": 900}], **extra}


def hae():
    """Health Auto Export's upload: flow in words and numbers (one marked as a cycle's start), an LH-surge test,
    spotting by HealthKit's own name, sexual activity, and steps."""
    z = "-0600"
    return {"data": {"metrics": [
        {"name": "menstrual_flow", "units": "", "data": [
            {"date": f"2026-01-0{d} 00:00:00 {z}", "value": v, "source": "Fictional Phone", **({"isCycleStart": True} if d == 5 else {})}
            for d, v in ((5, "Light"), (6, "Heavy"), (7, 3), (8, "HKCategoryValueMenstrualFlowLight"), (9, "None"))]},
        {"name": "ovulation_test_result", "units": "", "data": [{"date": f"2026-01-18 07:30:00 {z}", "value": "LH surge", "source": "Fictional Phone"}]},
        {"name": "HKCategoryTypeIdentifierIntermenstrualBleeding", "data": [{"date": f"2026-01-23 09:00:00 {z}", "source": "Fictional Phone"}]},
        {"name": "Sexual Activity", "units": "", "data": [{"date": f"2026-01-12 22:00:00 {z}", "qty": 1}]},
        {"name": "step_count", "units": "count", "data": [{"date": f"2026-01-10 09:00:00 {z}", "qty": 4000, "source": "Fictional Phone"}]}]}}


def sealed_keys(doc):
    crypto.write_file(rx.KEYS_FILE, json.dumps(doc).encode())
    rx._keys.update(sig=False, doc=None)


def plain_cycle(con):
    """(#1546) Every plain value in a sanguity.db that says cycle: [(table, column, value)]. Sealed fields aside."""
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        cur = con.execute(f'SELECT * FROM "{t}"')
        cols = [d[0] for d in cur.description]
        for row in cur:
            out += [(t, c, v) for c, v in zip(cols, row)
                    if isinstance(v, str) and not v.startswith(crypto.FIELD) and "cycle" in v.replace(TMP, "").lower()]   # (TMP: this test's own)
    return out


def archived(slot):
    """Every archived upload of a slot, as text."""
    return [rx.read_raw(p).decode() for _, p in rx.raw_files(slot)]


CYCLE_WORDS = ("menstruation", "menstrual", "ovulation", "cervical", "intermenstrual", "sexual", "basal_body", "hc-flow", "LH surge")
# an Apple Health export.xml's record types, lower-cased: cycle records, and what's never kept (#555)
HK_CYCLE = (b"hkcategorytypeidentifiermenstrualflow", b"hkcategorytypeidentifierovulationtestresult",
            b"hkcategorytypeidentifiercervicalmucusquality", b"hkcategorytypeidentifierintermenstrualbleeding",
            b"hkquantitytypeidentifierbasalbodytemperature")
HK_NEVER = (b"hkcategorytypeidentifiersexualactivity",)
# (#1239.5) HealthKit's other reproductive-health records, with Health Auto Export's names as it writes its metrics
REPRO = [("HKCategoryTypeIdentifierPregnancy", "Pregnancy"), ("HKCategoryTypeIdentifierPregnancyTestResult", "Pregnancy Test Result"),
         ("HKCategoryTypeIdentifierContraceptive", "Contraceptive"), ("HKCategoryTypeIdentifierLactation", "Lactation"),
         ("HKCategoryTypeIdentifierProgesteroneTestResult", "Progesterone Test Result"),
         ("HKCategoryTypeIdentifierIrregularMenstrualCycles", "Irregular Menstrual Cycles"),
         ("HKCategoryTypeIdentifierInfrequentMenstrualCycles", "Infrequent Menstrual Cycles"),
         ("HKCategoryTypeIdentifierProlongedMenstrualPeriods", "Prolonged Menstrual Periods"),
         ("HKCategoryTypeIdentifierPersistentIntermenstrualBleeding", "Persistent Intermenstrual Bleeding"),
         ("HKCategoryTypeIdentifierBleedingDuringPregnancy", "Bleeding During Pregnancy"),
         ("HKCategoryTypeIdentifierBleedingAfterPregnancy", "Bleeding After Pregnancy")]


def repro_hae():
    """Health Auto Export's upload holding each of REPRO under both its names, and steps."""
    rows = [{"date": "2026-01-14 06:00:00 -0600", "qty": 1, "source": "Fictional Phone"}]
    return {"data": {"metrics": [{"name": n, "units": "", "data": rows} for pair in REPRO for n in pair] +
                     [{"name": "step_count", "units": "count", "data": [{"date": "2026-01-10 09:00:00 -0600", "qty": 4000, "source": "Fictional Phone"}]}]}}


def repro_xml():
    """An Apple Health export.xml holding a record of each of REPRO, and steps (fictional)."""
    rec = ('  <Record type="{}" sourceName="Fictional Phone" value="HKCategoryValueNotApplicable" '
           'startDate="2026-01-14 06:00:00 -0600" endDate="2026-01-14 06:00:00 -0600"/>\n')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n' + "".join(rec.format(hk) for hk, _ in REPRO) +
            '  <Record type="HKQuantityTypeIdentifierStepCount" sourceName="Fictional Phone" unit="count" value="4000" '
            'startDate="2026-01-10 09:00:00 -0600" endDate="2026-01-10 10:00:00 -0600"/>\n</HealthData>\n').encode()


class Records(unittest.TestCase):
    """server/cycle.py on its own: each app's shapes, the spans and marks, the words."""
    def setUp(self):
        import sqlite3
        self.con = sqlite3.connect(":memory:")
        self.con.executescript(cycle.TABLE)

    def test_health_connect(self):
        from zoneinfo import ZoneInfo
        n = cycle.from_health_connect(self.con.cursor(), ldc(), ZoneInfo(TZ))
        self.assertEqual(n, 9, "a period, five flow days, a test, mucus, spotting")
        recs = cycle.records(self.con)
        self.assertEqual([(r["kind"], r["day"], r.get("value")) for r in recs if r["kind"] == "flow"],
                         [("flow", d, {1: "light", 2: "medium", 3: "heavy"}[f]) for d, f in FLOWS])
        self.assertIn({"kind": "period", "day": "2026-03-02", "end": "2026-03-06", "app": "Health Connect", "source": "Fictional Cycle App"}, recs,
                      "a period ending at midnight ends the day before")
        self.assertIn({"kind": "spotting", "day": "2026-03-19", "app": "Health Connect", "source": "Fictional Cycle App"}, recs,
                      "the day is the phone's: 10 pm in Chicago, the 20th in UTC")
        self.assertIn({"kind": "mucus", "day": "2026-03-14", "value": "egg white", "detail": "light", "app": "Health Connect",
                       "source": "Fictional Cycle App"}, recs)
        self.assertIn("positive", [r.get("value") for r in recs if r["kind"] == "ovulation"])
        cycle.from_health_connect(self.con.cursor(), {"deleted_records": [{"type": "ovulation_test", "uuid": "hc-ovu-1"}]}, ZoneInfo(TZ))
        self.assertNotIn("ovulation", [r["kind"] for r in cycle.records(self.con)], "deleted on the phone: deleted here")

    def test_health_auto_export(self):
        for m in hae()["data"]["metrics"]:
            cycle.from_hae(self.con.cursor(), m, rx.hae_when)
        recs = cycle.records(self.con)
        self.assertEqual([(r["day"], r.get("value")) for r in recs if r["kind"] == "flow"],
                         [("2026-01-05", "light"), ("2026-01-06", "heavy"), ("2026-01-07", "medium"), ("2026-01-08", "light"), ("2026-01-09", "none")],
                         "HealthKit's words, its numbers (3: medium) and its identifiers")
        self.assertEqual({(r["kind"], r.get("value")) for r in recs if r["kind"] != "flow"}, {("ovulation", "positive"), ("spotting", None)})
        self.assertNotIn("sexual", json.dumps(recs).lower())

    def test_view_describes_what_was_recorded(self):
        from zoneinfo import ZoneInfo
        cycle.from_health_connect(self.con.cursor(), ldc(), ZoneInfo(TZ))
        for m in hae()["data"]["metrics"]:
            cycle.from_hae(self.con.cursor(), m, rx.hae_when)
        # Apple Health also sent flow on a day Health Connect did, and the same spotting: Health Connect's is the day's
        both = {"name": "menstrual_flow", "data": [{"date": "2026-03-04 00:00:00 -0600", "value": "Light", "source": "Fictional Phone"},
                                                   {"date": "2026-03-10 00:00:00 -0600", "value": "Light", "source": "Fictional Phone"}]}
        cycle.from_hae(self.con.cursor(), both, rx.hae_when)
        v = cycle.view(cycle.records(self.con))
        self.assertEqual([(s["from"], s["to"], s["logged"]) for s in v["spans"]],
                         [("2026-01-05", "2026-01-08", False), ("2026-03-02", "2026-03-06", True), ("2026-03-10", "2026-03-10", False)],
                         "a logged period, runs of flow days outside it; a day of no flow isn't one")
        march = v["spans"][1]
        self.assertEqual(march["flow"], [[d, {1: "light", 2: "medium", 3: "heavy"}[f]] for d, f in FLOWS], "the 4th: Health Connect's heavy")
        self.assertEqual([(m["kind"], m["day"]) for m in v["marks"]],
                         [("ovulation", "2026-01-18"), ("spotting", "2026-01-23"), ("mucus", "2026-03-14"), ("ovulation", "2026-03-15"), ("spotting", "2026-03-19")])
        said = [cycle.words(s) for s in v["spans"]] + [(cycle.mark_words(m),) for m in v["marks"]]
        self.assertEqual(said[1], ("Period, 5 days", "Logged as a period in Health Connect · flow light, medium, heavy"))
        self.assertEqual(said[0][0], "Flow recorded on 4 days")
        self.assertIn(("Cervical mucus: egg white (sensation: light)",), said)
        for words in said:
            self.assertIsNone(PREDICTS.search(" ".join(words)), words)

    def test_cycle_start_splits_a_run(self):
        rows = [{"date": f"2026-02-0{d} 00:00:00 -0600", "value": "Light", **({"isCycleStart": 1} if d == 3 else {})} for d in (1, 2, 3)]
        cycle.from_hae(self.con.cursor(), {"name": "menstrual_flow", "data": rows}, rx.hae_when)
        self.assertEqual([(s["from"], s["to"]) for s in cycle.view(cycle.records(self.con))["spans"]],
                         [("2026-02-01", "2026-02-02"), ("2026-02-03", "2026-02-03")])

    def test_a_day_logged_in_two_apps_keeps_its_flow(self):
        flow = lambda day, v, app="Apple Health", src="A", **k: {"kind": "flow", "day": day, "value": v, "app": app, "source": src, **k}
        says = lambda *rs: [s["flow"] for s in cycle.view(list(rs))["spans"]]
        for a, b in (("Apple Health", "Apple Health"), ("Health Connect", "Apple Health"), ("Apple Health", "Health Connect")):
            for x, y in (("none", "medium"), ("medium", "none")):   # "none" in one app takes no flow recorded in another away
                self.assertEqual(says(flow("2026-12-01", x, a, "Alpha"), flow("2026-12-01", y, b, "Beta")), [[["2026-12-01", "medium"]]], (a, b, x, y))
        for x, y in (("light", "heavy"), ("heavy", "light")):   # two sources in one app: the heaviest
            self.assertEqual(says(flow("2026-12-01", x), flow("2026-12-01", y, src="B")), [[["2026-12-01", "heavy"]]])
        self.assertEqual(says(flow("2026-12-01", "medium"), flow("2026-12-02", "light", detail="start"), flow("2026-12-02", "heavy", src="B")),
                         [[["2026-12-01", "medium"]], [["2026-12-02", "heavy"]]], "a cycle's start marked by either still starts a run")
        self.assertEqual(says(flow("2026-12-01", "none"), flow("2026-12-01", "none", src="B")), [])

    def test_a_flow_corrected_in_its_app_stays_corrected(self):
        flow = lambda v, **k: {"kind": "flow", "day": "2026-12-01", "value": v, "app": "Apple Health", "source": "Health", **k}
        says = lambda *rs: [s["flow"] for s in cycle.view(list(rs))["spans"]]   # (the receiver's records come before an uploaded export's)
        self.assertEqual(says(flow("light"), flow("heavy")), [[["2026-12-01", "light"]]])
        self.assertEqual(says(flow("none"), flow("medium")), [])
        self.assertEqual(says(flow("light"), flow("heavy"), flow("none", source="B")), [[["2026-12-01", "light"]]])
        self.assertEqual(says(flow("heavy"), flow("light", detail="start")), [[["2026-12-01", "light"]]], "the row marked as the start, as before")

    def test_one_period_logged_in_two_apps_says_each_ones_dates(self):
        period = lambda a, b, src, app="Health Connect": {"kind": "period", "day": f"2026-12-{a:02}", "end": f"2026-12-{b:02}", "app": app, "source": src}
        spans = lambda *rs: cycle.view(list(rs))["spans"]
        days = lambda *rs: [(int(s["from"][8:]), int(s["to"][8:])) for s in spans(*rs)]
        flow = {"kind": "flow", "day": "2026-12-06", "value": "light", "app": "Health Connect", "source": "Clue"}
        one, = spans(period(1, 5, "Flo"), period(2, 6, "Clue"), flow)
        self.assertEqual((one["from"], one["to"], one["flow"]), ("2026-12-01", "2026-12-05", [["2026-12-06", "light"]]), "dates one of them logged")
        self.assertEqual([(p["from"], p["to"], p["source"]) for p in one["periods"]], [("2026-12-01", "2026-12-05", "Flo"), ("2026-12-02", "2026-12-06", "Clue")])
        self.assertEqual(cycle.words(one), ("Period, with different dates in each app",
            "Logged as a period from 2026-12-01 to 2026-12-05 in Health Connect (Flo) and from 2026-12-02 to 2026-12-06 in Health Connect (Clue) · flow light"))
        self.assertIn("from Dec 1 to Dec 5 in", cycle.words(one, lambda d: f"Dec {int(d[8:])}")[1])
        self.assertIn(" and on 2026-12-03 in Health Connect (Clue)", cycle.words(*spans(period(1, 5, "Flo"), period(3, 3, "Clue")))[1])
        # the visit summary: each app's dates in its own format, and there while either's last day is in its range
        from unittest import mock
        from server import summary
        st = {"on": True, "deletion": None, "marks": [], "spans": [{**one, **dict(zip(("title", "text"), cycle.words(one)))}]}
        with mock.patch.object(cycle_tracking, "status", return_value=st), summary.dated({"date_format": "dmy"}):   # weakened: the spans worked out above, given here instead of a database
            row, = cycle_tracking.summary_rows(None, 1, {}, "2026-12-05", "2026-12-20")
            self.assertEqual(cycle_tracking.summary_rows(None, 1, {}, "2026-12-06", "2026-12-20"), [])
            sent = cycle_tracking.for_export(None, 1)["spans"][0]
        self.assertEqual((row["title"], row["text"]), ("Period, with different dates in each app",
            "Logged as a period from 1 Dec 2026 to 5 Dec 2026 in Health Connect (Flo) and from 2 Dec 2026 to 6 Dec 2026 in Health Connect (Clue) · flow light"))
        self.assertIn("from 2026-12-02 to 2026-12-06 in Health Connect (Clue)", sent["text"])
        self.assertEqual(len(sent["periods"]), 2)
        same, = spans(period(1, 5, "Flo"), period(1, 5, "Clue"))
        self.assertEqual((cycle.words(same)[0], "periods" in same), ("Period, 5 days", False), "the same dates: one, as logged")
        self.assertEqual(len(spans(period(1, 5, "Flo"), period(1, 6, "Clue", "Apple Health"))), 1)
        for apart in ([(1, 5, "Flo"), (5, 9, "Clue")],                          # one day in common
                      [(1, 28, "Flo"), (1, 5, "Clue"), (27, 31, "Clue")],       # one left open over two of the other's
                      [(1, 5, "Flo"), (3, 8, "Flo")], [(1, 5, "Flo"), (6, 8, "Clue")], [(1, 5, None), (2, 6, None)]):
            got = spans(*(period(*x) for x in apart))
            self.assertEqual([(int(s["from"][8:]), int(s["to"][8:])) for s in got], sorted((a, b) for a, b, _ in apart), "each as logged")
            self.assertEqual([cycle.words(s)[0] for s in got], [f"Period, {b - a + 1} days" for a, b in sorted((a, b) for a, b, _ in apart)])
        self.assertEqual(days(period(1, 5, "A"), period(4, 8, "B"), period(7, 11, "C")), [(1, 5), (4, 8), (7, 11)], "a chain isn't one")

    def test_thousands_of_periods_that_overlap_dont_hold_up_the_page(self):
        day = lambda n: (datetime.date(2020, 1, 1) + datetime.timedelta(days=n)).isoformat()   # noqa: E731
        recs = [{"kind": "period", "day": day(n % 30), "end": day(30 + n // 30), "app": "Health Connect", "source": f"App {n}"} for n in range(12000)]
        began = time.monotonic()
        one, = cycle.view(recs)["spans"]
        self.assertLess(time.monotonic() - began, 3)
        self.assertEqual((one["from"], one["to"], len(one["periods"])), (day(0), day(30), 12000))

    def test_the_page_says_each_apps_dates(self):
        from tests.pagejs import DOM_PAGE, page_js
        P = lambda a, b, src: {"from": a, "to": b, "app": "Health Connect", "source": src}
        one = {"from": "2026-12-01", "to": "2026-12-05", "logged": True, "app": "Health Connect", "flow": [],
               "periods": [P("2026-12-01", "2026-12-05", "Flo"), P("2026-12-02", "2026-12-06", "Clue")]}
        title, text = cycle.words(one)
        said = lambda s: page_js(f"""(async () => {{ useDates('UTC', 'dmy'); await cycleLoad(); openCycle(CYCLE[0]);
            return [CYCLE[0].sub, HEAD, BODY.textContent, isoDay(CYCLE[0].te)]; }})()""", ["util.js", "dates.js", "util-app.js", "cycle.js"], DOM_PAGE + f"""
            var PROFILE = {{id: 1, role: 'owner'}}, EV = [], byId = new Map(), LEGEND_HAS = {{}}, state = {{}}, OFFLINE = {{on: false}}, HEAD, BODY = new N('div'), missed = () => {{}},
              cycleId = () => 1, drawerHeld = () => false, drawerHead = (k, t, sub) => {{ HEAD = [t, sub]; return BODY; }}, drawerFacts = rows => el('p', {{}}, rows.filter(r => r[1]).map(r => r.join(': ') + '; ').join('')),
              showDrawer = () => {{}}, renderTimeline = () => {{}},
              fetch = async () => ({{ok: true, status: 200, clone() {{ return this; }}, json: async () => ({{on: true, spans: [{json.dumps(s)}], marks: []}})}});""")
        sub, head, body, end = said({**one, "title": title, "text": text})
        self.assertEqual(sub, "Logged as a period from 1 Dec 2026 to 5 Dec 2026 in Health Connect (Flo) and from 2 Dec 2026 to 6 Dec 2026 in Health Connect (Clue)")
        self.assertEqual(head, ["Period, with different dates in each app", "Cycle tracking"])
        self.assertIn("Health Connect (Flo): 1 Dec 2026 – 5 Dec 2026; Health Connect (Clue): 2 Dec 2026 – 6 Dec 2026", body)
        self.assertNotIn("As the phone app recorded it", body)
        self.assertNotIn("logged as one", body)
        self.assertEqual(end, "2026-12-06", "drawn to the last day either logged")
        plain = {**one, "title": "Period, 5 days", "text": "Logged as a period in Health Connect"}
        del plain["periods"]
        _, head, body, _ = said(plain)
        self.assertEqual(head[1], "Cycle tracking · 1 Dec 2026 – 5 Dec 2026")
        self.assertIn("As the phone app recorded it", body)

    def test_strip(self):
        p = ldc(deleted_records=[{"type": "menstruation_flow", "uuid": "x"}, {"type": "sleep", "uuid": "y"}])
        self.assertEqual(cycle.strip(p, False), 8, "every cycle list, sexual activity, basal temperature, the cycle deletion")
        self.assertEqual(sorted(p), ["daily_totals", "deleted_records", "sequence", "source", "steps", "timestamp", "timezone"])
        self.assertEqual(p["deleted_records"], [{"type": "sleep", "uuid": "y"}])
        p = ldc()
        self.assertEqual(cycle.strip(p, True), 1, "on: only sexual activity goes")
        self.assertIn("menstruation_flow", p)
        h = hae()
        self.assertEqual(cycle.strip(h, False), 4)
        self.assertEqual([m["name"] for m in h["data"]["metrics"]], ["step_count"])
        h = hae()
        cycle.strip(h, True)
        self.assertNotIn("Sexual Activity", [m["name"] for m in h["data"]["metrics"]])
        body = json.dumps({"source": "health_connect", "steps": []}).encode()
        self.assertIs(cycle.keep(body, False), body, "nothing to take out: the upload as it came, byte for byte")


    def test_deletions_that_arent_a_list(self):   # #1479
        for p in ({"source": "health_connect", "deleted_records": 5}, {"deleted_records": "menstruation_flow"}):
            self.assertFalse(cycle.holds(p), p)
            self.assertFalse(cycle.has_any(p), p)

    def test_other_reproductive_records_go_with_the_cycle_records(self):   # #1239.5
        """Pregnancy and its tests, contraceptive, progesterone tests, lactation, the cycle-deviation notices: off,
        taken out of a phone's upload and an uploaded export.xml as the cycle records are; on, kept as they are."""
        from server.importers import apple_health
        h = repro_hae()
        self.assertEqual(cycle.strip(h, False), 2 * len(REPRO), "each, under either name")
        self.assertEqual([m["name"] for m in h["data"]["metrics"]], ["step_count"])
        self.assertTrue(cycle.holds(repro_hae()))
        h = repro_hae()
        self.assertEqual(cycle.strip(h, True), 0, "on: kept")
        for on, left in ((False, 0), (True, len(REPRO))):
            out = []
            apple_health.without([repro_xml()], out.append, cycle_tracking._left_out(on))
            xml = b"".join(out).lower()
            self.assertEqual(sum(hk.lower().encode() in xml for hk, _ in REPRO), left, f"tracking on: {on}")
            self.assertIn(b"hkquantitytypeidentifierstepcount", xml)


def signed(body, secret):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class App(unittest.TestCase):
    """The app and the receiver together, as compose runs them: the app writes the receiver's secrets file, the receiver
    reads it, and the app reads the receiver's cycle.json."""
    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, {"built": "2026-03-20", "source": "fictional", "details": {}, "costs": [], "upcoming": [], "labs": [],
                                        "events": [{"id": 1, "t": "2026-02-01T09:00:00", "k": "visit", "title": "Office visit"}]}, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = TestClient(main.app, base_url="http://testserver")
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/watch/receiver/rotate", headers=H)
        cls.secret = r.json()["secret"]
        cls.slot = json.loads(crypto.read_file(rx.KEYS_FILE))["profiles"][0]["slot"]
        cls.http = rx.ThreadingHTTPServer(("127.0.0.1", 0), rx.H)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.stores = {}

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.ctx.__exit__(None, None, None)

    def url(self, rest=""):
        return f"/api/profiles/{self.pid}/cycle{rest}"

    def post(self, payload, hae_app=False):
        """Upload to the receiver as the phone would, then fold it in as its worker does."""
        body = json.dumps(payload).encode()
        hdr = {"Authorization": f"Bearer {self.secret}"} if hae_app else {"X-Signature": signed(body, self.secret)}
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_address[1]}/ingest", data=body, headers=hdr, method="POST")
        self.assertEqual(urllib.request.urlopen(req).status, 200)
        slot, path, digest = rx.work.get(timeout=5)   # where it's archived (#1482)
        store = self.stores.setdefault(slot, rx.Store(slot))
        store.ingest(json.loads(rx.read_raw(path)), digest)
        store.save()
        store.write_summary()
        return store

    def test_1_off_means_nothing_is_kept(self):
        self.assertFalse(self.c["robin"].get(self.url()).json()["on"], "off by default")
        store = self.post(ldc())
        self.post(hae(), hae_app=True)
        for text in archived(self.slot):
            for w in CYCLE_WORDS:
                self.assertNotIn(w, text, "not even in the raw archive")
        self.assertIn('"steps"', archived(self.slot)[0], "the rest of the upload is kept")
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        self.assertFalse(os.path.exists(rx.cycle_file(self.slot)))
        self.assertEqual(self.c["robin"].get(self.url()).json()["spans"], [])
        image = crypto.read_file(store.path)
        self.assertNotIn(b"hc-flow", image)
        self.assertNotIn(b"menstru", rx.read_raw(rx.raw_files(self.slot)[0][1]))

    def test_2_roles(self):
        self.assertEqual(self.c["kim"].get(self.url()).status_code, 403, "viewers don't see it")
        self.assertFalse(self.c["lee"].get(self.url()).json()["can_change"])
        self.assertTrue(self.c["robin"].get(self.url()).json()["can_change"])
        for r in (self.c["lee"].put(self.url(), json={"on": True}, headers=H), self.c["lee"].post(self.url("/delete"), headers=H),
                  self.c["kim"].put(self.url(), json={"on": True}, headers=H)):
            self.assertEqual(r.status_code, 403, "only owners turn it on or delete it")
        self.assertEqual(self.c["robin"].put(self.url(), json={"on": True}).status_code, 403, "the CSRF check, like every change")

    def test_3_on_keeps_both_apps_and_shows_them(self):
        r = self.c["robin"].put(self.url(), json={"on": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["on"])
        doc = json.loads(crypto.read_file(rx.KEYS_FILE))
        self.assertEqual(doc["cycle"], [self.slot], "the receiver is told")
        self.post(ldc(seq=2))
        store = self.post(hae(), hae_app=True)
        text = "\n".join(archived(self.slot))
        self.assertIn("menstruation_flow", text, "on: archived, so the receiver can rebuild")
        self.assertNotIn("sexual", text.lower(), "sexual activity: never, on or off")
        self.assertNotIn("Sexual", text)
        daily = crypto.read_file(rx.summary_file(self.slot)).decode()
        for w in ("menstru", "ovulation", "cervical", "period"):
            self.assertNotIn(w, daily.lower(), "never in daily.json, which the export and share links read")
        st = self.c["lee"].get(self.url()).json()
        self.assertEqual([(s["from"], s["to"], s["title"]) for s in st["spans"]],
                         [("2026-01-05", "2026-01-08", "Flow recorded on 4 days"), ("2026-03-02", "2026-03-06", "Period, 5 days")])
        self.assertEqual(len(st["marks"]), 5)
        self.assertEqual(st["count"], store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0])
        self.assertIsNone(PREDICTS.search(json.dumps([[s["title"], s["text"]] for s in st["spans"]] + [m["title"] for m in st["marks"]])))
        self.assertTrue(crypto.file_is_encrypted(rx.cycle_file(self.slot)), "sealed on disk")
        self.assertNotIn(b"hc-flow", open(rx.cycle_file(self.slot), "rb").read())

    def test_4_never_in_share_links_export_or_summary_unless_ticked(self):
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/links", json={"hours": 24, "sections": list(share_links.SECTION_IDS)}, headers=H)
        view = TestClient(main.app).post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H).json()
        for w in ("menstru", "ovulation", "cervical", "Period, 5 days", "Flow recorded"):
            self.assertNotIn(w, json.dumps(view), "a share link never carries it")
        plain = zipfile.ZipFile(io.BytesIO(self.c["lee"].get(f"/api/profiles/{self.pid}/export").content))
        self.assertNotIn("cycle/cycle.json", plain.namelist(), "not unless ticked")
        self.assertNotIn(b"menstru", b"".join(plain.read(n) for n in plain.namelist()).lower())
        ticked = zipfile.ZipFile(io.BytesIO(self.c["lee"].get(f"/api/profiles/{self.pid}/export?cycle=1").content))
        got = json.loads(ticked.read("cycle/cycle.json"))
        self.assertEqual([s["title"] for s in got["spans"]], ["Flow recorded on 4 days", "Period, 5 days"])
        self.assertIn("cycle/cycle.json", ticked.read("README.txt").decode())
        self.assertEqual(self.c["kim"].get(f"/api/profiles/{self.pid}/export?cycle=1").status_code, 403)
        # loaded into another profile, an export leaves the cycle records out (and doesn't refuse the zip)
        zipped = self.c["lee"].get(f"/api/profiles/{self.pid}/export?cycle=1").content
        db = dbm.connect()
        try:
            other = prof.create_profile(db, "Copy (fictional)", owner_id=self.uid["robin"])
            export.import_archive(db, other, io.BytesIO(zipped))
            kept = [p for p in glob.glob(os.path.join(prof.profile_dir(other), "**", "*"), recursive=True) if "cycle" in os.path.basename(p)]
            self.assertEqual(kept, [])
            log = [json.loads(crypto.dec(r["detail"])) if r["detail"] else None for r in db.execute(
                "SELECT detail FROM activity WHERE profile_id=? AND action='export' ORDER BY id", (self.pid,))]
        finally:
            db.close()
        self.assertIn({"cycle": True}, log)
        self.assertIn(None, log)
        # the visit summary: offered to owners and editors only, and never ticked by default
        opts = self.c["kim"].get(f"/api/profiles/{self.pid}/summary").json()
        self.assertNotIn("cycle", [s["id"] for s in opts["sections"]])
        mine = {s["id"]: s for s in self.c["lee"].get(f"/api/profiles/{self.pid}/summary").json()["sections"]}
        self.assertTrue(mine["cycle"]["ask"])
        self.assertEqual(self.c["kim"].post(f"/api/profiles/{self.pid}/summary/preview", json={"sections": ["cycle"], "since": "2025-12-01"},
                                            headers=H).status_code, 403)
        r = self.c["lee"].post(f"/api/profiles/{self.pid}/summary/preview", json={"sections": ["medications", "cycle"], "since": "2025-12-01"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        rows = next(x for x in r.json()["extra"] if x["id"] == "cycle")["rows"]
        self.assertIn({"when": "2026-03-02", "title": "Period, 5 days", "text": "Logged as a period in Health Connect · flow light, medium, heavy"}, rows)
        r = self.c["lee"].post(f"/api/profiles/{self.pid}/summary/preview", json={"sections": ["medications"], "since": "2025-12-01"}, headers=H)
        self.assertNotIn("cycle", [x["id"] for x in r.json()["extra"]])
        self.assertNotIn("Period", json.dumps(r.json()))

    def test_5_delete_reaches_every_copy_it_can(self):
        store = self.stores[self.slot]
        r = self.c["robin"].post(self.url("/delete"), headers=H)
        st = r.json()
        self.assertTrue(st["on"], "deleting leaves it on")
        self.assertEqual((st["spans"], st["marks"]), ([], []), "hidden at once, before the receiver has done it")
        self.assertIsNone(st["deletion"]["done"])
        token = json.loads(crypto.read_file(rx.KEYS_FILE))["cycle_purge"][self.slot]
        rx.cycle_sweep(self.stores)   # the receiver's worker, between uploads
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        for text in archived(self.slot):
            for w in CYCLE_WORDS:
                self.assertNotIn(w, text, "every archived upload rewritten without them")
        self.assertIn('"steps"', "".join(archived(self.slot)), "the rest of each upload stays")
        reloaded = rx.Store(self.slot)
        self.assertEqual(reloaded.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0, "the saved database too")
        self.assertNotIn(b"hc-flow", crypto.read_file(reloaded.path), "vacuumed: nothing left in its free pages")
        self.assertEqual(reloaded.catch_up(), 0, "rewritten uploads aren't folded in again")
        said = json.loads(crypto.read_file(rx.cycle_file(self.slot)))
        self.assertEqual((said["purged"], said["records"]), (token, []))
        st = self.c["robin"].get(self.url()).json()
        self.assertTrue(st["deletion"]["done"])
        rx.cycle_sweep(self.stores)
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file(self.slot)))["purged_at"], said["purged_at"], "done once")
        # still on: the next upload is kept again
        self.post(ldc(seq=3))
        self.assertEqual(len(self.c["robin"].get(self.url()).json()["spans"]), 1)

    def test_6_turning_off_deletes_too(self):
        r = self.c["robin"].put(self.url(), json={"on": False}, headers=H)
        self.assertFalse(r.json()["on"])
        self.assertEqual(r.json()["spans"], [])
        doc = json.loads(crypto.read_file(rx.KEYS_FILE))
        self.assertEqual(doc["cycle"], [])
        token = doc["cycle_purge"][self.slot]
        self.assertFalse(self.c["robin"].get(self.url()).json()["deletion"]["done"])
        db = dbm.connect()
        try:   # kept, sealed, while it holds the deletion the receiver is asked for, until it's done
            row = db.execute("SELECT value, sealed FROM settings WHERE key=? AND profile_id=?", (cycle_tracking.KEY, self.pid)).fetchone()
            self.assertNotIn("_cycle", json.dumps(settings.to_file(db, self.pid)), "not in a settings export")
            self.assertIsNone(row["value"])
            self.assertTrue(row["sealed"].startswith(crypto.FIELD), "the setting is sealed")
        finally:
            db.close()
        rx.cycle_sweep(self.stores)
        self.assertEqual(self.stores[self.slot].db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        self.assertFalse(any("menstru" in t for t in archived(self.slot)))
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file(self.slot)))["purged"], token)
        st = self.c["robin"].get(self.url()).json()
        self.assertTrue(st["deletion"]["done"], "said once it's done...")
        # ...and then the setting goes (#935): nothing the app keeps, a backup included, says it was ever on
        db = dbm.connect()
        try:
            self.assertIsNone(db.execute("SELECT 1 FROM settings WHERE key=? AND profile_id=?", (cycle_tracking.KEY, self.pid)).fetchone())
            log = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
                "SELECT detail FROM activity WHERE profile_id=? AND action='settings' ORDER BY id", (self.pid,))]
            # (#1546) nor anything else plain in sanguity.db: each change is logged as a setting, its kind sealed
            self.assertEqual(plain_cycle(db), [], "nothing outside sealed fields says it was ever on")
        finally:
            db.close()
        doc = json.loads(crypto.read_file(rx.KEYS_FILE))
        self.assertEqual((doc["cycle"], doc["cycle_purge"]), ([], {}), "the receiver has nothing more to do for it")
        st = self.c["robin"].get(self.url()).json()
        self.assertEqual((st["on"], st["deletion"], st["can_change"]), (False, None, True), "off, as if never on")
        with tempfile.TemporaryDirectory() as t:
            from server import backup
            with tarfile.open(backup.create(dest=t)) as tar:
                with open(os.path.join(t, "db"), "wb") as f:
                    f.write(tar.extractfile("sanguity.db").read())
            con = sqlite3.connect(os.path.join(t, "db"))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM settings WHERE key=?", (cycle_tracking.KEY,)).fetchone()[0], 0)
            self.assertEqual(plain_cycle(con), [], "nor in a backup made then (#1546)")
            con.close()
        rx.cycle_sweep(self.stores)
        # (#946) and the receiver's cycle.json and its own note of the deletion go, as the app has seen it done
        self.assertFalse(os.path.exists(rx.cycle_file(self.slot)), "no cycle.json left saying it was ever on")
        self.assertEqual([rx.Store(self.slot).meta(k) for k in ("cycle_purged", "cycle_purged_at")], [None, None])
        self.post(ldc(seq=4))
        self.assertFalse(any("menstru" in t for t in archived(self.slot)), "off again: left out again")
        self.assertEqual(self.stores[self.slot].db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        self.assertEqual(log, [{"kind": "cycle", "change": c} for c in ("on", "delete", "off")], "logged, never a record")
        self.assertNotIn("_cycle", json.dumps(self.c["robin"].get(f"/api/profiles/{self.pid}/settings").json()))

    # ---- uploaded Apple Health exports (#223): read only while tracking is on, kept apart, deleted with the rest
    def start_import(self, pid, xml=None):
        """Upload the fictional export.xml, or xml, and start its import: the job's id."""
        if xml is None:
            with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
                xml = f.read()
        c = self.c["robin"]
        up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": "apple_health_export/export.xml"}, content=xml,
                               headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
        self.assertEqual(c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code, 200)
        return c.post(f"/api/profiles/{pid}/uploads/{up}/import", headers=H).json()["id"]

    def wait_job(self, pid, jid, states):
        import time
        end = time.time() + 20
        while time.time() < end:
            j = self.c["robin"].get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} didn't reach {states}")

    def import_export(self, pid, confirm=True, xml=None):
        """Upload the fictional export.zip (tests/fixtures/apple_health), or xml, as the Sources page does and import
        it: the job, once it's waiting in its preview (or done, confirmed)."""
        import time
        c, jid = self.c["robin"], self.start_import(pid, xml)
        end, seen = time.time() + 20, None
        while time.time() < end:
            j = c.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] == "preview" and confirm and seen is None:
                seen = j
                self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
            elif j["state"] == "preview" and not confirm or j["state"] in ("done", "failed"):
                return (seen or j), j
            time.sleep(0.05)
        self.fail(f"job {jid} didn't finish")

    def test_7_an_uploaded_export_only_while_on(self):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Sam (fictional)", owner_id=self.uid["robin"])
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["kim"], pid))
        finally:
            db.close()
        url = f"/api/profiles/{pid}/cycle"
        cycle_dir = cycle_tracking.imported_dir(pid)

        def on_disk():
            """Everything the profile's folder holds, as bytes, decrypted where sealed, the uploaded files too (#555:
            they were kept as they came, cycle records and all)."""
            out = b""
            for p in glob.glob(os.path.join(prof.profile_dir(pid), "**", "*"), recursive=True):
                if os.path.isfile(p):
                    out += crypto.read_file(p) if crypto.file_is_encrypted(p) else open(p, "rb").read()
            return out
        # off: an export's cycle records are never read; nothing kept, not even in the preview, and not counted
        preview, done = self.import_export(pid)
        self.assertEqual(done["state"], "done", done)
        self.assertNotIn("cycle", preview["counts"])
        self.assertEqual(preview["counts"]["bp_readings"], 3, "the new kinds are counted")
        self.assertEqual((preview["counts"]["cgm_days"], preview["counts"]["heights"]), (1, 2))
        self.assertFalse(os.path.exists(cycle_dir))
        for w in (b"menstru", b"ovulation", b"egg white", b"spotting", b'"flow"', *HK_NEVER):
            self.assertNotIn(w, on_disk().lower())
        self.assertEqual(self.c["robin"].get(url).json()["spans"], [])
        watch = self.c["robin"].get(f"/api/profiles/{pid}/watch").json()
        self.assertEqual(len(watch["bp_readings"]), 3)
        # on: the next upload's are kept, apart from the watch summary, and shown
        self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
        preview, done = self.import_export(pid)
        self.assertEqual(preview["counts"]["cycle"], 5, "the preview counts them")
        self.assertNotIn("cycle", done["counts"], "the import's own counts never say")
        st = self.c["robin"].get(url).json()
        self.assertEqual(([(s["from"], s["to"], s["app"]) for s in st["spans"]], st["count"]),
                         ([("2024-03-09", "2024-03-10", "Apple Health")], 5))
        self.assertEqual([m["title"] for m in st["marks"]], ["Cervical mucus: egg white", "Ovulation test: positive", "Spotting"])
        self.assertTrue(crypto.file_is_encrypted(cycle_tracking.imported_path(pid, done["import_id"])))
        own = crypto.read_file(watch_store_own(pid))
        self.assertNotIn(b"ovulation", own, "never in the watch summary")
        self.assertEqual(len(self.c["robin"].get(f"/api/profiles/{pid}/watch").json()["bp_readings"]), 3, "the same readings, once")
        self.assertEqual(self.c["kim"].get(url).status_code, 403)
        # undoing the import takes its records away
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)
        self.assertEqual(self.c["robin"].get(url).json()["count"], 0)
        self.assertFalse(os.path.exists(cycle_tracking.imported_path(pid, done["import_id"])))
        # turning it off deletes what uploads brought, and a waiting preview's too
        _, done = self.import_export(pid)
        waiting, _ = self.import_export(pid, confirm=False)
        self.assertEqual(waiting["counts"]["cycle"], 5)
        self.assertIn(HK_CYCLE[0], on_disk().lower(), "while it's on, the uploaded export keeps them")
        self.assertNotIn(HK_NEVER[0], on_disk().lower(), "never sexual activity")
        self.assertEqual(self.c["robin"].put(url, json={"on": False}, headers=H).status_code, 200)
        self.assertFalse(os.path.exists(cycle_dir))
        self.assertNotIn("cycle", self.c["robin"].get(f"/api/profiles/{pid}/jobs/{waiting['id']}").json()["counts"])
        for w in (b"menstru", b"ovulation", b"egg white", b'"spotting"', *HK_CYCLE, *HK_NEVER):
            self.assertNotIn(w, on_disk().lower(), "nothing left anywhere in the profile's folder, its uploads included")
        self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/jobs/{waiting['id']}/confirm", headers=H).status_code, 202)

    def test_8_deleted_while_a_preview_is_read_again_or_cancelled(self):   # #526
        """drop_imported writes a waiting preview again as freshen does (jobs.rewrite_preview, under its lock): one being
        read again at the same moment doesn't get its cycle records back, and a cancelled one's file doesn't come back."""
        from unittest import mock
        from server import jobs
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Alex (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)

        def held(jid):
            return json.loads(crypto.read_file(jobs.preview_path(pid, jid)))

        def counts(jid):
            d = dbm.connect()
            try:
                return json.loads(crypto.dec(d.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()["summary"]))["counts"]
            finally:
                d.close()

        def run(f, *a):
            d = dbm.connect()
            try:
                f(d, pid, *a)
            finally:
                d.close()
        # read again (the profile's records changed since: an import saved) while the deletion runs
        jid = self.import_export(pid, confirm=False)[0]["id"]
        self.import_export(pid)
        self.assertEqual(counts(jid)["cycle"], 5)
        inside, go, report = threading.Event(), threading.Event(), jobs._report

        def slow(*a):
            inside.set()
            go.wait(5)
            return report(*a)
        with mock.patch.object(jobs, "_report", slow):
            fresh = threading.Thread(target=run, args=(jobs.freshen, jid))
            fresh.start()
            self.assertTrue(inside.wait(5))
            drop = threading.Thread(target=run, args=(cycle_tracking.drop_imported,))
            drop.start()
            drop.join(0.3)
            self.assertTrue(drop.is_alive(), "it waits for the preview read again")
            go.set()
            fresh.join(5)
            drop.join(5)
        self.assertNotIn("cycle", held(jid)["watch"])
        self.assertNotIn("cycle", counts(jid))
        self.assertNotIn("cycle", self.c["robin"].get(f"/api/profiles/{pid}/jobs/{jid}").json()["counts"])
        # cancelled while its file is written again: it doesn't come back
        gone = self.import_export(pid, confirm=False)[0]["id"]
        write = crypto.write_file

        def cancelled_first(path, data):
            if path == jobs.preview_path(pid, gone):
                run(lambda d, p: jobs.discard(d, p, gone, {"id": self.uid["robin"], "username": "robin"}))
            write(path, data)
        with mock.patch.object(jobs.crypto, "write_file", cancelled_first):
            run(cycle_tracking.drop_imported)
        self.assertFalse(os.path.exists(jobs.preview_path(pid, gone)))
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs/{gone}").json()["state"], "discarded")


    def test_9_cycle_records_only(self):   # #534
        """An export of cycle records only: saved, counted for the person who saved it alone (never in the import's
        counts, which Import history shows others); one waiting when tracking is turned off has nothing new left."""
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Jo (fictional)", owner_id=self.uid["robin"])
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], pid))
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["kim"], pid))
            whats_new.start(db, self.uid["lee"], pid); whats_new.start(db, self.uid["kim"], pid)
        finally:
            db.close()
        flow = ('<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" startDate="{0} 00:00:00 -0500" '
                'endDate="{0} 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>\n')
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-11-13 09:00:00 -0500"/>\n'
               + flow.format("2026-11-09") + flow.format("2026-11-10") + "</HealthData>\n").encode()
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)
        preview, done = self.import_export(pid, xml=xml)
        self.assertEqual((preview["new"], preview["counts"]["cycle"]), (True, 2))
        self.assertEqual((done["state"], done.get("cycle")), ("done", 2), done)
        self.assertNotIn("cycle", done["counts"])
        self.assertNotIn("cycle", self.c["lee"].get(f"/api/profiles/{pid}/jobs/{done['id']}").json(), "only to who saved it")
        entry = self.c["lee"].get(f"/api/profiles/{pid}/imports").json()["imports"][0]
        self.assertEqual((entry["id"], entry["can_undo"]), (done["import_id"], True))
        self.assertNotIn("cycle", json.dumps(entry["counts"]))
        news = lambda who: [i["id"] for i in self.c[who].get(f"/api/profiles/{pid}/news").json()["imports"]]   # noqa: E731
        self.assertEqual((news("lee"), news("kim")), ([done["import_id"]], []), "(#1670) What's new never tells a viewer of it")
        # waiting when tracking is turned off, or everything is deleted: nothing is left in it, so it's cancelled as
        # Cancel would (#539), its upload removed, and nothing is left waiting
        from server import uploads
        for turn_off in (False, True):
            waiting, _ = self.import_export(pid, confirm=False, xml=xml.replace(b"2026-11-", b"2026-10-"))
            self.assertTrue(waiting["new"])
            if turn_off:
                self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": False}, headers=H).status_code, 200)
            else:
                self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/cycle/delete", headers=H).status_code, 200)
            j = self.c["robin"].get(f"/api/profiles/{pid}/jobs/{waiting['id']}").json()
            self.assertEqual(j["state"], "discarded", j)
            self.assertFalse(os.path.exists(uploads.folder(pid, waiting["upload_id"])), "its upload is gone")
            self.assertFalse(os.path.exists(os.path.join(prof.profile_dir(pid), "previews", str(waiting["id"]))))
            self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json(), [])
            self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/jobs/{waiting['id']}/confirm", headers=H).status_code, 409)
        d = dbm.connect()
        try:
            logged = [json.loads(crypto.dec(r["detail"]))["job"] for r in d.execute(
                "SELECT detail FROM activity WHERE profile_id=? AND action='discard' AND actor_id=?", (pid, self.uid["robin"]))]
        finally:
            d.close()
        self.assertEqual(len(logged), 2, "each in the activity log, as cancelled by who turned it off or deleted")

    def test_9b_turned_off_while_an_export_is_read_or_saved(self):   # #539
        """An export being read when tracking is turned off (or everything deleted) leaves its cycle records out of its
        preview, or is cancelled if that was all it held; one being saved keeps none and doesn't count them."""
        from unittest import mock
        from server import jobs, labmap
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Ari (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        url = f"/api/profiles/{pid}/cycle"
        flow = ('<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" startDate="2026-09-0{0} 00:00:00 -0500" '
                'endDate="2026-09-0{0} 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>\n')
        only = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-09-13 09:00:00 -0500"/>\n'
                + flow.format(1) + flow.format(2) + "</HealthData>\n").encode()
        plan = labmap.plan

        def paused(gate, *calls):
            """While an export is read (past the parse, before its preview is written): calls run, then it goes on."""
            inside, go = threading.Event(), threading.Event()

            def slow(*a, **k):
                inside.set()
                go.wait(10)
                return gate(*a, **k)
            return inside, go, slow
        for xml, change in ((None, "off"), (None, "delete"), (only, "off")):
            self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
            inside, go, slow = paused(plan)
            with mock.patch.object(jobs.labmap, "plan", slow):
                jid = self.start_import(pid, xml)
                self.assertTrue(inside.wait(10))
                r = (self.c["robin"].put(url, json={"on": False}, headers=H) if change == "off"
                     else self.c["robin"].post(f"{url}/delete", headers=H))
                self.assertEqual(r.status_code, 200)
                go.set()
                j = self.wait_job(pid, jid, ("preview", "discarded", "failed"))
            if xml is only:
                self.assertEqual(j["state"], "discarded", "nothing else in it: cancelled, its upload removed")
                self.assertFalse(os.path.exists(jobs.uploads.folder(pid, j["upload_id"])))
                self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json(), [])
                continue
            self.assertEqual(j["state"], "preview", j)
            self.assertNotIn("cycle", j["counts"], change)
            self.assertNotIn("cycle", json.loads(crypto.read_file(jobs.preview_path(pid, jid)))["watch"])
            self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
            done = self.wait_job(pid, jid, ("done", "failed", "discarded"))
            # (the same export again, after "off": nothing new, cancelled with its upload, #547)
            self.assertEqual((done["state"], done.get("cycle")), ("done" if change == "off" else "discarded", None), done)
        # read while on, then turned off while it's saved: none kept, none counted; one of cycle records only then
        # keeps nothing, so it's cancelled as an empty preview is (#542): no import of nothing, no upload left
        self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
        imports = len(self.c["robin"].get(f"/api/profiles/{pid}/imports").json()["imports"])
        for xml, rest in ((only.replace(b"2026-09-", b"2026-08-"), False), (None, True)):
            self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
            waiting, _ = self.import_export(pid, confirm=False, xml=xml)
            self.assertTrue(waiting["counts"]["cycle"])
            # paused before the save's transaction (#592: its duplicates are found inside it, under the write lock)
            inside, go, slow = paused(jobs.labmap.recheck)
            with mock.patch.object(jobs.labmap, "recheck", slow):
                self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/jobs/{waiting['id']}/confirm", headers=H).status_code, 202)
                self.assertTrue(inside.wait(10))
                self.assertEqual(self.c["robin"].put(url, json={"on": False}, headers=H).status_code, 200)
                go.set()
                done = self.wait_job(pid, waiting["id"], ("done", "failed", "discarded"))
            self.assertNotIn("cycle", done, "a save counts what was kept: none")
            # the rest of the export is here already: cancelled as all duplicates are (#547), with no import either
            self.assertEqual(len(self.c["robin"].get(f"/api/profiles/{pid}/imports").json()["imports"]), imports, "no import of nothing")
            self.assertEqual((done["state"], done["import_id"], done["message"]),
                             ("discarded", None, jobs.NOTHING_NEW if rest else jobs.NOTHING), done)
            self.assertFalse(os.path.exists(jobs.uploads.folder(pid, waiting["upload_id"])), "its upload is gone")
            self.assertFalse(os.path.exists(jobs.preview_path(pid, waiting["id"])))
        self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
        self.assertEqual(self.c["robin"].get(url).json()["count"], 0)
        self.assertNotIn("cycle", self.c["robin"].get(f"/api/profiles/{pid}/jobs/{done['id']}").json())
        self.assertEqual(self.c["robin"].put(url, json={"on": False}, headers=H).status_code, 200)

    def test_9c_an_upload_holding_nothing(self):   # #542
        """An upload left holding nothing once read (cycle records only, with tracking off; only a type Sanguity
        ignores; an empty export.xml) is cancelled at once, its upload removed, saying why: nothing else would show it.
        A saved import's cycle records are named to who saved it only while they're kept."""
        from server import jobs, uploads
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Noa (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        head = '<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-09-13 09:00:00 -0500"/>\n'
        flow = ('<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" startDate="2026-09-01 00:00:00 -0500" '
                'endDate="2026-09-01 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>\n')
        ignored = ('<Record type="HKQuantityTypeIdentifierDietaryWater" sourceName="Test Phone" unit="mL" '
                   'startDate="2026-09-01 08:00:00 -0500" endDate="2026-09-01 08:00:00 -0500" value="250"/>\n')
        for body in (flow, ignored, ""):
            j = self.wait_job(pid, self.start_import(pid, (head + body + "</HealthData>\n").encode()), ("preview", "discarded", "failed"))
            self.assertEqual((j["state"], j["message"]), ("discarded", jobs.NOTHING), body or "empty")
            self.assertFalse(os.path.exists(uploads.folder(pid, j["upload_id"])), "its upload is gone")
            self.assertFalse(os.path.exists(jobs.preview_path(pid, j["id"])))
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json(), [])
        # one left from before, holding nothing: cancelled whatever it held when tracking is turned on, then
        # everything deleted (drop_imported)
        url = f"/api/profiles/{pid}/cycle"
        self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
        waiting, _ = self.import_export(pid, confirm=False)
        held = json.loads(crypto.read_file(jobs.preview_path(pid, waiting["id"])))
        crypto.write_file(jobs.preview_path(pid, waiting["id"]), json.dumps(
            {**held, "data": {**held["data"], "events": [], "labs": [], "costs": []}, "watch": {}}).encode())
        self.assertEqual(self.c["robin"].post(f"{url}/delete", headers=H).status_code, 200)
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/jobs/{waiting['id']}").json()["state"], "discarded")
        self.assertFalse(os.path.exists(uploads.folder(pid, waiting["upload_id"])))
        # a saved import's cycle records: named to who saved it while they're kept, not once tracking is turned off
        _, done = self.import_export(pid, xml=(head + flow + "</HealthData>\n").encode())
        self.assertEqual(done.get("cycle"), 1, done)
        self.assertEqual(self.c["robin"].put(url, json={"on": False}, headers=H).status_code, 200)
        self.assertNotIn("cycle", self.c["robin"].get(f"/api/profiles/{pid}/jobs/{done['id']}").json(), "deleted: not named")

    def test_9d_an_uploaded_export_holds_them_only_while_on(self):   # #555
        """An uploaded Apple Health export was kept as it came, its cycle records (and sexual activity) in it, until its
        review was cancelled or its import undone, whatever was deleted; the card said deleting couldn't reach it. Now
        its export.xml is written again without them, streamed, the rest byte for byte: as it's uploaded (sexual
        activity always, cycle records and basal body temperature while tracking is off), and when tracking is turned
        off or everything deleted. One that isn't Apple Health's, or can't be read, is left as it came."""
        from server import uploads
        from server.importers import apple_health
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        # the filter alone: a piece at a time of any size, the same; the rest of the file as it was
        off, on = cycle.HAE_NEVER | set(cycle.HAE) | cycle.HAE_ALSO, cycle.HAE_NEVER
        outs = []
        for size in (1, 13, 4096, 1 << 20):
            out = bytearray()
            self.assertEqual(apple_health.without((src[i:i + size] for i in range(0, len(src), size)), out.extend, off), 7)
            outs.append(bytes(out))
        self.assertEqual(len(set(outs)), 1)
        lines, cut, inside = src.decode().splitlines(True), [], False
        for line in lines:   # the same file with each of those records' lines taken out
            low = line.lower().encode()
            if line.lstrip().startswith("<Record") and any(t in low for t in HK_CYCLE + HK_NEVER):
                inside = not line.rstrip().endswith("/>")
            elif inside:
                inside = line.strip() != "</Record>"
            else:
                cut.append(line)
        self.assertEqual(outs[0], "".join(cut).encode())
        kept = bytearray()
        self.assertEqual(apple_health.without([src], kept.extend, on), 1, "on: sexual activity alone")
        self.assertIn(HK_CYCLE[0], bytes(kept).lower())
        same = bytearray()
        self.assertEqual((apple_health.without([src], same.extend, {"hkquantitytypeidentifiernone"}), bytes(same)), (0, src))
        for bad in (src.replace(b"<HealthData", b'<!ENTITY x "y"><HealthData', 1), src[:len(src) // 2]):
            with self.assertRaises(ValueError):
                apple_health.without([bad], bytearray().extend, off)
        # uploaded, as the page uploads it
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Kit (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        c, url = self.c["robin"], f"/api/profiles/{pid}/cycle"

        def upload(files):
            up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
            for rel, body in files.items():
                self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": rel}, content=body,
                                       headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
            self.assertEqual(c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code, 200)
            return up

        def stored(up):
            d = dbm.connect()
            try:
                files = {rel: crypto.read_file(p) for u, rel, p in uploads.stored_files(d, pid) if u == up}
                info = uploads.info(d, pid, up)
            finally:
                d.close()
            self.assertEqual(info["bytes"], sum(len(b) for b in files.values()), "the upload's size as it's kept")
            return files
        other = b'<?xml version="1.0"?>\n<Notes><Record type="HKCategoryTypeIdentifierMenstrualFlow"/></Notes>\n'
        off_up = upload({"apple_health_export/export.xml": src, "notes/export.xml": other, "export_cda.xml": b"<x/>"})
        got = stored(off_up)
        self.assertEqual(got["apple_health_export/export.xml"], outs[0], "tracking off: written again without them")
        self.assertEqual((got["notes/export.xml"], got["export_cda.xml"]), (other, b"<x/>"), "not Apple Health's: as it came")
        short = upload({"export.xml": src[:len(src) // 2]})
        self.assertEqual(stored(short)["export.xml"], src[:len(src) // 2], "one that can't be read: as it came")
        self.assertEqual(c.put(url, json={"on": True}, headers=H).status_code, 200)
        on_up = upload({"apple_health_export/export.xml": src})
        self.assertEqual(stored(on_up)["apple_health_export/export.xml"], bytes(kept), "on: its cycle records kept, sexual activity not")
        # read the same way as before, cycle records aside
        d = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(d, "export.xml"), "wb") as f:
            f.write(outs[0])
        with open(os.path.join(d, "whole.xml"), "wb") as f:
            f.write(src)
        def watch(name, **how):   # its watch data, but for when it was read (updated): that, checked to be now
            t0 = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            got = apple_health.parse({"export.xml": os.path.join(d, name)}, **how)["data"]["watch"]
            at = datetime.datetime.fromisoformat(got.pop("updated"))
            self.assertTrue(t0 <= at <= datetime.datetime.now(datetime.timezone.utc), (t0, at))
            return got
        self.assertEqual(watch("export.xml", cycle=True), watch("whole.xml"))
        # everything deleted while on, then turned on again with a new upload and turned off: each written again
        self.assertEqual(c.post(f"{url}/delete", headers=H).status_code, 200)
        self.assertEqual(stored(on_up)["apple_health_export/export.xml"], outs[0])
        again = upload({"apple_health_export/export.xml": src})
        self.assertEqual(stored(again)["apple_health_export/export.xml"], bytes(kept))
        self.assertEqual(c.put(url, json={"on": False}, headers=H).status_code, 200)
        self.assertEqual(stored(again)["apple_health_export/export.xml"], outs[0])
        for up in (off_up, on_up, again):
            self.assertFalse([w for w in HK_CYCLE + HK_NEVER if w in stored(up)["apple_health_export/export.xml"].lower()])

    def test_9d2_a_tag_that_never_ends_is_left_as_it_came_in_bounded_memory(self):   # #1186
        """without() runs in the server's own process, as an upload is finished. An export.xml crafted with a <Record>
        start tag whose attribute never ends (or a record left out that never closes) kept all of it unwritten, with
        expat's buffer beside it: a zip of 1.4 MB took the server's memory up by 770 MB. Now it's refused past a few
        MB, with the file left as it came: fed a gigabyte of each, a process allowed 400 MB peaks under 150."""
        import subprocess
        code = r"""
import resource, sys
sys.path.insert(0, sys.argv[1])
from server.importers import apple_health
resource.setrlimit(resource.RLIMIT_AS, (400 * 1024 ** 2, 400 * 1024 ** 2))
def pieces(head, filler):
    yield head
    for _ in range(1024):
        yield filler
for head, filler in ((b'<HealthData><Record type="HKCategoryTypeIdentifierSexualActivity" value="', b"a" * (1 << 20)),
                     (b'<HealthData><Record type="HKCategoryTypeIdentifierSexualActivity">', b"<M k='v'/>" * 104858)):
    try:
        apple_health.without(pieces(head, filler), lambda b: None, {"hkcategorytypeidentifiersexualactivity"})
    except MemoryError:
        print("memory"); continue
    except ValueError as e:
        print("refused"); continue
    print("read")
print(next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmHWM")))   # this program's, not its parent's
"""
        r = subprocess.run([sys.executable, "-I", "-c", code, ROOT], capture_output=True, text=True, timeout=300)
        *said, peak = r.stdout.split() or ["?", "0"]
        self.assertEqual(said, ["refused", "refused"], r.stderr[-2000:])
        self.assertLess(int(peak), 150, "MB at its peak")

    def test_9d3_the_rewrite_runs_in_a_child_bounded_in_memory_and_time(self):   # #1186
        """An upload's export.xml is written again (strip_uploads) in a child process (server.sandbox), with its
        memory and time limit, not in the server's: an 88 KB zip of '<a>' opened and never closed took the server up
        by 810 MB (expat keeps each open element), and a DOCTYPE giving <Record> 400,000 default attributes held an
        upload's finish, and every other upload's behind it, for 33 s per 500 records. The first is refused at its time
        limit and not kept (#1545: it would keep what it mustn't), and the finish says so; the second, not well-formed,
        is either refused so (the child out of its memory) or left as it came (expat out of its memory: not
        well-formed, which its import refuses, #547), as the child's memory runs out in one or the other."""
        import time
        from unittest import mock
        from server import sandbox
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Lee (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        c = self.c["robin"]
        self.addCleanup(self._drop_uploads, pid)

        def finish(body, refused):
            up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
            self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": "apple_health_export/export.xml"},
                                   content=body, headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
            t = time.monotonic()
            r = c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H)
            took = time.monotonic() - t
            if refused is None:   # (either)
                refused = r.status_code == 422
            self.assertEqual(r.status_code, 422 if refused else 200, r.text)
            d = dbm.connect()
            try:
                got = [crypto.read_file(p) for u, rel, p in uploads.stored_files(d, pid) if u == up]
            finally:
                d.close()
            if refused:
                self.assertIn("more time or memory", r.json()["detail"])
                self.assertIn("wasn't kept", r.json()["detail"])
                self.assertEqual(got, [], "not kept")
            else:
                self.assertEqual(got, [body], "left as it came")
            return took

        def rss():
            return next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmRSS"))
        from server import uploads
        rec = b'<Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
        dtd = b"<!DOCTYPE HealthData [\n<!ATTLIST Record\n" + b"".join(b' a%d CDATA "x"\n' % i for i in range(100_000)) + b">\n]>\n"
        with mock.patch.object(sandbox, "SECONDS", 2):
            took = finish(b'<?xml version="1.0"?>\n<!-- <HealthData -->\n' + dtd + b"<HealthData>\n" + rec * 1000 + b"</HealthData>\n", True)
        self.assertLess(took, 8, "s: the rewrite stopped at its time limit")
        before = rss()
        with mock.patch.object(sandbox, "MEMORY", 400 * 1024 ** 2):
            finish(b'<?xml version="1.0"?>\n<HealthData>' + b"<a>" * (16 * 1024 ** 2 // 3), None)
        self.assertLess(rss() - before, 300, "MB the server grew by")

    def test_9d4_a_rewrite_holds_only_its_own_profiles_uploads(self):   # #1186
        """An upload's export.xml crafted to take the rewrite's whole time (a DOCTYPE giving <Record> 100,000 default
        attributes) held every other account's upload's finish behind it, as there was one lock for all: another
        profile's ordinary export finishes at once meanwhile."""
        import threading, time
        from unittest import mock
        from server import sandbox
        db = dbm.connect()
        try:
            mine = prof.create_profile(db, "Lee (fictional)", owner_id=self.uid["robin"])
            theirs = prof.create_profile(db, "Kim (fictional)", owner_id=self.uid["kim"])
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, mine, theirs)

        def finish(c, pid, body, took):
            up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
            self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": "apple_health_export/export.xml"},
                                   content=body, headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
            t = time.monotonic()
            took.append(c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code)
            took.append(time.monotonic() - t)
        rec = b'<Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
        dtd = b"<!DOCTYPE HealthData [\n<!ATTLIST Record\n" + b"".join(b' a%d CDATA "x"\n' % i for i in range(100_000)) + b">\n]>\n"
        crafted, plain = [], []
        with mock.patch.object(sandbox, "SECONDS", 12):   # (20,000 records: past the limit on any machine)
            t = threading.Thread(target=finish, args=(self.c["robin"], mine, b'<?xml version="1.0"?>\n<!-- <HealthData -->\n' + dtd + b"<HealthData>\n" + rec * 20000 + b"</HealthData>\n", crafted))
            t.start()
            time.sleep(3)   # (its child started)
            finish(self.c["kim"], theirs, b'<?xml version="1.0"?>\n<HealthData>\n' + rec * 50 + b"</HealthData>\n", plain)
            t.join()
        self.assertEqual((crafted[0], plain[0]), (422, 200), "the crafted one refused at its limit, not kept (#1545)")
        self.assertGreaterEqual(crafted[1], 11, "s: the crafted one ran to its time limit")
        self.assertLess(plain[1], 4, "s: the other profile's didn't wait for it")

    def test_9d5_one_account_runs_one_rewrite_at_a_time(self):   # #1186
        """With a lock per profile, an account with three profiles ran three rewrite children at once, each up to its
        memory and time limit: an account's rewrites now run one after another, however many profiles it has, while
        another account's ordinary finish still answers at once."""
        import threading, time
        from unittest import mock
        from server import sandbox
        db = dbm.connect()
        try:
            mine = [prof.create_profile(db, f"Lee {i} (fictional)", owner_id=self.uid["robin"]) for i in range(3)]
            theirs = prof.create_profile(db, "Kim 2 (fictional)", owner_id=self.uid["kim"])
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, *mine, theirs)

        def finish(c, pid, body, took):
            up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
            self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": "apple_health_export/export.xml"},
                                   content=body, headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
            t = time.monotonic()
            took.append(c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code)
            took.append(time.monotonic() - t)
        rec = b'<Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
        dtd = b"<!DOCTYPE HealthData [\n<!ATTLIST Record\n" + b"".join(b' a%d CDATA "x"\n' % i for i in range(100_000)) + b">\n]>\n"
        body = b'<?xml version="1.0"?>\n<!-- <HealthData -->\n' + dtd + b"<HealthData>\n" + rec * 20000 + b"</HealthData>\n"
        crafted, plain = [[], [], []], []
        with mock.patch.object(sandbox, "SECONDS", 4):
            ts = [threading.Thread(target=finish, args=(self.c["robin"], pid, body, took)) for pid, took in zip(mine, crafted)]
            for t in ts:
                t.start()
            time.sleep(3)   # (the first child started)
            finish(self.c["kim"], theirs, b'<?xml version="1.0"?>\n<HealthData>\n' + rec * 50 + b"</HealthData>\n", plain)
            for t in ts:
                t.join()
        self.assertEqual([c[0] for c in crafted] + plain[:1], [422] * 3 + [200], "the crafted ones refused, not kept (#1545)")
        self.assertGreaterEqual(max(c[1] for c in crafted), 11, "s: the third waited for the other two, at 4 s each")
        self.assertLess(plain[1], 4, "s: another account's didn't wait for them")

    def test_9d6_a_copy_the_child_cant_write_is_said_not_passed_over(self):   # #1186 with #1205
        """The rewrite runs in the child (#1186), and a copy it can't write there (no room, a folder it can't write
        to) came back as a ValueError, which strip_uploads passes over as a file it can't read: the export kept the
        records it mustn't, unsaid. It's RewriteFailed (an OSError) now, NotRewritten names the child's type, and the
        file is as it came."""
        if os.geteuid() == 0:
            self.skipTest("root writes any folder")
        from server import uploads
        body = b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n</HealthData>\n'
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Ari (fictional)", owner_id=self.uid["robin"])
            up = uploads.create(db, pid, self.uid["robin"])
            uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(body))
            uploads.finish(db, pid, up, unzip=False)
            where = uploads.folder(pid, up)
            os.chmod(where, 0o500)
            try:
                with self.assertRaises(cycle_tracking.NotRewritten) as caught:
                    cycle_tracking.strip_uploads(db, pid, up)
            finally:
                os.chmod(where, 0o700)
            self.assertEqual(caught.exception.failed, ["PermissionError"])
            (got,) = [crypto.read_file(p) for u, rel, p in uploads.stored_files(db, pid) if u == up]
            self.assertEqual(got, body, "as it came")
            self.assertEqual(cycle_tracking.strip_uploads(db, pid, up), 1, "written again once it can be")
        finally:
            db.close()

    def test_9d7_a_rewrite_the_child_was_refused_is_said_and_tried_again(self):   # #1545
        """A rewrite the child was refused (past its time or memory, or killed by the system under memory pressure) was
        passed over as a file that can't be read (sandbox.Refused is a ValueError): the export kept its cycle records,
        unsaid, and strip_old marked it done for good. NotRewritten names it now, in words, the file is as it came, and
        the next start tries it again."""
        from unittest import mock
        from server import sandbox, uploads
        body = (b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
                b' <Record type="HKCategoryTypeIdentifierMenstrualFlow" value="HKCategoryValueMenstrualFlowLight"/>\n</HealthData>\n')
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Ola (fictional)", owner_id=self.uid["robin"])
            up = uploads.create(db, pid, self.uid["robin"])
            uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(body))
            uploads.finish(db, pid, up, unzip=False)

            def kept():
                (got,) = [crypto.read_file(p) for u, rel, p in uploads.stored_files(db, pid) if u == up]
                return got
            with mock.patch.object(sandbox, "run", side_effect=sandbox.Refused()):
                with self.assertRaises(cycle_tracking.NotRewritten) as caught:
                    cycle_tracking.strip_uploads(db, pid, up)
                self.assertEqual(caught.exception.failed, ["Refused"])
                self.assertIn("more time or memory than this server allows", caught.exception.said)
                self.assertNotIn("room", caught.exception.said, "not a disk that's full")
                self.assertEqual(kept(), body, "as it came")
                # at a start: said, and noted to be tried again (9d8: the uploads after it go on meanwhile)
                dbm.meta_set(db, cycle_tracking.STRIPPED, f"{up}:{up - 1}")
                self.assertEqual(cycle_tracking.strip_old(db), 0)
                self.assertEqual(cycle_tracking._refusals(db), {f"s{up}": 1}, "tried again at the next start")
            self.assertEqual(cycle_tracking.strip_old(db), 2, "the next start: both left out")
            self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{up}:{up}")
            self.assertEqual(cycle_tracking._refusals(db), {}, "done: not tried again")
            self.assertFalse([w for w in HK_CYCLE + HK_NEVER if w in kept().lower()])
        finally:
            db.close()

    def test_9d8_an_export_always_refused_holds_up_no_other_and_is_given_up_after_three_starts(self):   # #1545
        """A rewrite refused at every start (a file past the child's limits) stopped strip_old there, so every upload
        after it waited, and each start spent up to the child's whole time on it again, start-up holding the app lock;
        a deletion's retry at start (restored) the same. Now a refusal alone carries on to the next upload, and after
        three starts that one is said once (no profile, no upload named) and not tried at start again: the deletion it
        holds up is still not done on the page."""
        import contextlib
        from unittest import mock
        from server import sandbox, uploads
        body = (b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
                b' <Record type="HKCategoryTypeIdentifierMenstrualFlow" value="HKCategoryValueMenstrualFlowLight"/>\n</HealthData>\n')
        db = dbm.connect()
        try:
            old, deleting = (prof.create_profile(db, f"{n} (fictional)", owner_id=self.uid["robin"]) for n in ("Pia", "Rae"))
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, old, deleting)
        real, ran, refuse = sandbox.run, [], set()

        def run(target, *a, **k):
            if target == "server.uploads:rewritten" and a[1] in refuse:
                ran.append(a[1])
                raise sandbox.Refused()
            return real(target, *a, **k)
        db = dbm.connect()
        try:
            def put(pid):
                up = uploads.create(db, pid, self.uid["robin"])
                uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(body))
                uploads.finish(db, pid, up, unzip=False)
                return up, next(p for u, rel, p in uploads.stored_files(db, pid) if u == up)

            def holds(path):
                return any(w in crypto.read_file(path).lower() for w in HK_CYCLE + HK_NEVER)
            (bad, bad_path), (good, good_path) = put(old), put(old)
            refuse.add(bad_path)
            dbm.meta_set(db, cycle_tracking.STRIPPED, f"{good}:{bad - 1}")   # (as an older version kept them)
            said = io.StringIO()
            with mock.patch.object(sandbox, "run", side_effect=run), contextlib.redirect_stdout(said):
                for start in range(1, 5):
                    cycle_tracking.strip_old(db)
                    self.assertFalse(holds(good_path), "the one after it written again, at the first start")
                    self.assertTrue(holds(bad_path))
                    self.assertEqual(len(ran), min(start, 3), f"start {start}: tried three times, then not at start")
            self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{good}:{good}")
            self.assertEqual(said.getvalue().count("isn't tried again at start"), 1, said.getvalue())
            self.assertFalse(re.findall(r"\d", re.sub(r"^\d+ |at \d+ starts", "", said.getvalue(), flags=re.M)), "no upload named")
            # a deletion's retry at start (restored): the same, and the deletion is still not done
            ran.clear()
            with dbm.transaction(db):
                cycle_tracking.turn(db, deleting, True, self.uid["robin"])
            (bad2, bad2_path), (good2, good2_path) = put(deleting), put(deleting)
            refuse.add(bad2_path)
            with dbm.transaction(db):   # everything deleted, and a stop before the app's part was done
                cycle_tracking.delete_all(db, deleting, self.uid["robin"])
            said = io.StringIO()
            with mock.patch.object(sandbox, "run", side_effect=run), contextlib.redirect_stdout(said):
                for start in range(1, 5):
                    cycle_tracking.restored(db)
                    self.assertFalse(holds(good2_path), "the other upload written again, at the first start")
                    self.assertTrue(holds(bad2_path))
                    self.assertEqual(ran.count(bad2_path), min(start, 3), f"start {start}")
                    self.assertTrue(cycle_tracking.owed(db, deleting), "still owed")
            self.assertEqual(said.getvalue().count("isn't tried again at start"), 1, said.getvalue())
            self.assertFalse(re.findall(r"\d", re.sub(r"^(Deleting cycle records: )?\d+ |at \d+ starts", "", said.getvalue(), flags=re.M)),
                             "no profile or upload named")
            self.assertIsNone(cycle_tracking.status(db, deleting, "owner")["deletion"]["done"], "not done, on the page")
            uploads.discard(db, deleting, bad2)   # once it's gone, the deletion is done
            self.assertEqual(cycle_tracking.restored(db), 1)
            self.assertFalse(cycle_tracking.owed(db, deleting))
        finally:
            db.close()

    def test_9d9_an_upload_with_two_refused_exports_is_tried_at_three_starts(self):   # #1545
        """A deletion's retry at start counted a refusal once a file: an upload with two exports refused was counted
        twice a start, so its count passed TRIES without reaching it, was never said to be given up, and each start
        said it would be tried again. Now an upload counts once a start: tried at three starts, said once, not tried
        at a fourth, and "tried again" said only while it is."""
        import contextlib
        from unittest import mock
        from server import sandbox, uploads
        body = (b'<?xml version="1.0"?>\n<HealthData>\n'
                b' <Record type="HKCategoryTypeIdentifierMenstrualFlow" value="HKCategoryValueMenstrualFlowLight"/>\n</HealthData>\n')
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Sif (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, pid)
        real, ran = sandbox.run, []
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                cycle_tracking.turn(db, pid, True, self.uid["robin"])
            up = uploads.create(db, pid, self.uid["robin"])
            for rel in ("apple_health_export/export.xml", "older/apple_health_export/export.xml"):
                uploads.add_file(db, pid, up, rel, io.BytesIO(body))
            uploads.finish(db, pid, up, unzip=False)
            paths = {p for u, rel, p in uploads.stored_files(db, pid) if u == up}
            self.assertEqual(len(paths), 2)

            def run(target, *a, **k):
                if target == "server.uploads:rewritten" and a[1] in paths:
                    ran.append(a[1])
                    raise sandbox.Refused()
                return real(target, *a, **k)
            with dbm.transaction(db):   # everything deleted, and a stop before the app's part was done
                cycle_tracking.delete_all(db, pid, self.uid["robin"])
            said = io.StringIO()
            with mock.patch.object(sandbox, "run", side_effect=run), contextlib.redirect_stdout(said):
                for start in range(1, 5):
                    cycle_tracking.restored(db)
                    self.assertEqual(len(ran), 2 * min(start, 3), f"start {start}: both files, at three starts")
                    self.assertTrue(cycle_tracking.owed(db, pid))
            self.assertEqual(said.getvalue().count("isn't tried again at start"), 1, said.getvalue())
            self.assertEqual(said.getvalue().count("It's tried again at the next start"), 2, said.getvalue())
            uploads.discard(db, pid, up)   # once it's gone, the deletion is done (and owes nothing to a later test's start)
            cycle_tracking.restored(db)
            self.assertFalse(cycle_tracking.owed(db, pid))
        finally:
            db.close()

    def test_9e_an_older_versions_uploads_are_written_so_once_at_start(self):   # #555
        """An upload an older version kept as it came (before #555, or brought back by a backup made by one) held its
        sexual activity, and its cycle records whatever tracking was, until tracking was turned off: nothing wrote it
        again at start-up. Now the first start writes each of them once as strip_uploads does as an upload is finished,
        by its profile's tracking, going on where a stop part-way left off; a later start reads none, and a database
        without the mark (a backup's from before) has them read again."""
        import inspect
        from server import uploads
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            off, on = (prof.create_profile(db, f"{n} (fictional)", owner_id=self.uid["robin"]) for n in ("Wren", "Yara"))
            with dbm.transaction(db):
                cycle_tracking.turn(db, on, True, self.uid["robin"])
            v = cycle_tracking.setting(db, on)   # (turned on a little before the uploads: not in their second, #1205)
            v["since"] -= 10
            with dbm.transaction(db):
                cycle_tracking._store(db, on, v, self.uid["robin"])

            def old(pid):   # as an older version kept it: finished, never written again
                up = uploads.create(db, pid, self.uid["robin"])
                uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(src))
                uploads.finish(db, pid, up)
                return pid, up

            def holds(pid_up):
                pid, up = pid_up
                xml = next(crypto.read_file(p) for u, rel, p in uploads.stored_files(db, pid) if u == up).lower()
                return [w in xml for w in (HK_CYCLE[0], HK_NEVER[0])]
            a1, b1, a2 = old(off), old(on), old(off)
            self.assertEqual([holds(x) for x in (a1, b1, a2)], [[True, True]] * 3)
            # a stop part-way, after a1: the start goes on from b1, by each profile's tracking
            dbm.meta_set(db, cycle_tracking.STRIPPED, f"{a2[1]}:{a1[1]}")
            self.assertGreater(cycle_tracking.strip_old(db), 0)
            self.assertEqual([holds(x) for x in (a1, b1, a2)], [[True, True], [True, False], [False, False]],
                             "off: neither; on: its cycle records, never sexual activity; a1 done before the stop")
            self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{a2[1]}:{a2[1]}")
            # a later start reads none, an upload finished since among them (written so as it was finished)
            later = old(off)
            self.assertEqual(cycle_tracking.strip_old(db), 0)
            self.assertEqual(holds(later), [True, True], "not read again: one finished since was written as it was")
            # a database without the mark, as a backup's from before is: its uploads read again at the next start
            dbm.meta_set(db, cycle_tracking.STRIPPED, None)
            self.assertGreater(cycle_tracking.strip_old(db), 0)
            self.assertEqual([holds(x) for x in (a1, b1, a2, later)], [[False, False], [True, False], [False, False], [False, False]])
            self.assertEqual(cycle_tracking.strip_old(db), 0)
            self.assertTrue("cycle_tracking.strip_old(db)" in inspect.getsource(main.lifespan), "run at each start")
        finally:
            db.close()


    def test_9e2_an_older_versions_exports_read_again_for_the_other_reproductive_records(self):   # #1239.5
        """An uploaded Apple Health export a version before #1239.5 wrote again with tracking off (or kept after its
        first start read every upload) kept pregnancy, contraceptive, lactation and the rest: the first start with
        #1239.5 reads every upload once again, and an export uploaded while it's off holds none of them."""
        from server import uploads
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Ines (fictional)", owner_id=self.uid["robin"])
            up = uploads.create(db, pid, self.uid["robin"])
            uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(repro_xml()))
            uploads.finish(db, pid, up)

            def held(u):
                xml = next(crypto.read_file(p) for x, rel, p in uploads.stored_files(db, pid) if x == u).lower()
                return sum(hk.lower().encode() in xml for hk, _ in REPRO)
            self.assertEqual(held(up), len(REPRO))
            for k in ("uploads_health_stripped", "uploads_health_stripped_2", cycle_tracking.STRIPPED):
                dbm.meta_set(db, k, None)
            dbm.meta_set(db, "uploads_health_stripped_2", f"{up}:{up}")   # as #1205's first start left it: every upload read
            self.assertGreater(cycle_tracking.strip_old(db), 0)
            self.assertEqual(held(up), 0, "read again, by its profile's tracking: off")
            self.assertEqual(cycle_tracking.strip_old(db), 0, "once")
        finally:
            db.close()
        fresh = self._upload(pid, {"apple_health_export/export.xml": repro_xml()})
        self.assertFalse([hk for hk, _ in REPRO if hk.lower() in self._kept(pid, fresh)[(fresh, "apple_health_export/export.xml")].decode().lower()],
                         "uploaded while it's off: none kept")

    def _drop_uploads(self, *pids):
        """Remove the profiles' uploads: a crafted export left as it came (9g2, or 9d3-9d5 should one be kept) would
        otherwise be read again by a later test's strip_old (9e: every ready upload, #1205) at the child's full time
        limit, 10 minutes."""
        from server import uploads
        db = dbm.connect()
        try:
            for pid in pids:
                for (up,) in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (pid,)).fetchall():
                    uploads.discard(db, pid, up)
        finally:
            db.close()

    def _upload(self, pid, files, zipped=False):
        """Upload files as the page does (zipped: as one zip, unpacked as it's finished); the upload's id."""
        c = self.c["robin"]
        if zipped:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for rel, body in files.items():
                    z.writestr(rel, body)
            files = {"export.zip": buf.getvalue()}
        up = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        for rel, body in files.items():
            self.assertEqual(c.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": rel}, content=body,
                                   headers={**H, "Content-Type": "application/octet-stream"}).status_code, 200)
        r = c.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return up

    def _kept(self, pid, up=None):
        """{(upload id, relpath): the sealed file's plaintext} of the profile's ready uploads (or up's alone)."""
        from server import uploads
        d = dbm.connect()
        try:
            return {(u, rel): crypto.read_file(p) for u, rel, p in uploads.stored_files(d, pid) if up in (None, u)}
        finally:
            d.close()

    def test_9f_an_uploaded_export_whatever_its_file_is_called(self):   # #1205
        """An Apple Health export whose file isn't named export.xml (an iPhone in another language names it so, as
        "eksport.xml"; or one renamed "export (1).xml") was imported, as the importer reads any .xml with <HealthData
        in its head, but never written again: its upload kept every sexual activity and cycle record with tracking off,
        after it was turned off, and in Export everything. Now it's written again as an export.xml is."""
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Siv (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        url = f"/api/profiles/{pid}/cycle"

        def holds(xml):
            return [w.decode() for w in HK_CYCLE + HK_NEVER if w in xml.lower()]
        never = self._upload(pid, {"apple_health_export/eksport.xml": src}, zipped=True)   # tracking never on
        renamed = self._upload(pid, {"Export (1).XML": src})
        for up in (never, renamed):
            (xml,) = self._kept(pid, up).values()
            self.assertEqual(holds(xml), [], "off: written again without them, whatever it's called")
            self.assertIn(b"HKQuantityTypeIdentifierStepCount", xml, "the rest as it was")
        self.assertEqual(self.c["robin"].put(url, json={"on": True}, headers=H).status_code, 200)
        on_up = self._upload(pid, {"apple_health_export/exportar.xml": src}, zipped=True)
        (xml,) = self._kept(pid, on_up).values()
        self.assertEqual(holds(xml), [w.decode() for w in HK_CYCLE], "on: its cycle records kept, sexual activity not")
        self.assertEqual(self.c["robin"].put(url, json={"on": False}, headers=H).status_code, 200)
        self.assertEqual([holds(x) for x in self._kept(pid).values()], [[]] * 3, "turned off: written again")
        z = zipfile.ZipFile(io.BytesIO(self.c["robin"].get(f"/api/profiles/{pid}/export").content))
        self.assertEqual([n for n in z.namelist() if holds(z.read(n))], [], "nor in Export everything")


    def test_9g_an_export_unticked_leaves_out_an_uploaded_exports_cycle_records(self):   # #1205
        """With tracking on, an uploaded Apple Health export keeps its cycle records (#555), and Export everything put
        each upload's files in uploads/ as they're kept: with "Include the cycle records too" left unticked, the zip had
        no cycle/cycle.json and its README said nothing, but the export.xml in it held every one. Now an Apple Health
        export is handed out without them unless the box is ticked; with it ticked, as it's kept."""
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Tove (fictional)", owner_id=self.uid["robin"])
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (self.uid["lee"], pid))
        finally:
            db.close()
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)
        up = self._upload(pid, {"apple_health_export/export.xml": src, "renamed.xml": src, "notes.txt": b"menstrualflow"})
        self.assertIn(HK_CYCLE[0], self._kept(pid, up)[(up, "apple_health_export/export.xml")].lower(), "kept while on")

        def holds(xml):
            return [w.decode() for w in HK_CYCLE + HK_NEVER if w in xml.lower()]
        for who in ("robin", "lee"):
            r = self.c[who].get(f"/api/profiles/{pid}/export")
            self.assertEqual(r.status_code, 200)
            z = zipfile.ZipFile(io.BytesIO(r.content))
            self.assertNotIn("cycle/cycle.json", z.namelist())
            got = {n: z.read(n) for n in z.namelist() if n.startswith(f"uploads/{up}/")}
            for rel in ("apple_health_export/export.xml", "renamed.xml"):
                xml = got[f"uploads/{up}/{rel}"]
                self.assertEqual(holds(xml), [], f"unticked: {rel} without them")
                self.assertIn(b"HKQuantityTypeIdentifierStepCount", xml, "the rest as it's kept")
                self.assertTrue(xml.rstrip().endswith(b"</HealthData>"), "whole")
            self.assertEqual(got[f"uploads/{up}/notes.txt"], b"menstrualflow", "not an Apple Health export: as it's kept")
            self.assertIn("without its cycle records", z.read("README.txt").decode(), "and the README says so")
        z = zipfile.ZipFile(io.BytesIO(self.c["lee"].get(f"/api/profiles/{pid}/export?cycle=1").content))
        self.assertEqual(holds(z.read(f"uploads/{up}/apple_health_export/export.xml")), [w.decode() for w in HK_CYCLE],
                         "ticked: as it's kept, sexual activity never")
        self.assertNotIn("without its cycle records", z.read("README.txt").decode())
        # cut where it stops being readable: what's handed out holds none of them either way
        broken = src.replace(b"</HealthData>", b"<Record type=\"HKCategoryTypeIdentifierMenstrualFlow\" value=\"1\"></HealthData>")
        sealed = os.path.join(TMP, "handed-out.xml")
        crypto.write_file(sealed, broken)
        out = b"".join(cycle_tracking.handed_out("x/export.xml", sealed, False))
        self.assertEqual(holds(out), [])
        crypto.write_file(sealed, b"<Notes/>")
        self.assertEqual(b"".join(cycle_tracking.handed_out("a.xml", sealed, False)), b"<Notes/>")
        # an uploaded export of Sanguity's keeps its cycle/cycle.json while tracking is on (#918): handed out only ticked
        spans = b'{"spans": [{"from": "2026-10-01", "kind": "menstrual_flow"}]}'
        exp = self._upload(pid, {"exp/README.txt": b"Sanguity export: Tove\n", "exp/data.json": b"{}",
                                 "exp/cycle/cycle.json": spans, "other/cycle/cycle.json": b"{}"})
        self.assertEqual(self._kept(pid, exp)[(exp, "exp/cycle/cycle.json")], spans, "kept while on (#918)")
        for who in ("robin", "lee"):
            z = zipfile.ZipFile(io.BytesIO(self.c[who].get(f"/api/profiles/{pid}/export").content))
            self.assertNotIn(f"uploads/{exp}/exp/cycle/cycle.json", z.namelist(), "unticked: left out")
            self.assertIn(f"uploads/{exp}/exp/README.txt", z.namelist(), "the rest of it as it's kept")
            self.assertIn(f"uploads/{exp}/other/cycle/cycle.json", z.namelist(), "not an export of Sanguity's: as it's kept")
            self.assertIn("nor an uploaded Sanguity export's cycle/cycle.json", z.read("README.txt").decode(), "and said")
        z = zipfile.ZipFile(io.BytesIO(self.c["robin"].get(f"/api/profiles/{pid}/export?cycle=1").content))
        self.assertEqual(z.read(f"uploads/{exp}/exp/cycle/cycle.json"), spans, "ticked: as it's kept")


    def test_9g2_an_export_reads_an_uploaded_export_in_a_child(self):   # #1186 with #1205
        """Export everything hands an uploaded Apple Health export out without its cycle records (#1205), which read
        it with expat in the server's own process: the '<a>' opened and never closed that #1186 took out of the
        server for the rewrite (expat keeps each open element, 55 times the file) took it up by 220 MB for a 4 MB
        upload each time its profile was exported. It's read in a child process now, as the rewrite is: cut where the
        child is refused, the server as it was; an export left unread stops its child."""
        import time
        from unittest import mock
        from server import sandbox, uploads
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Uma (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, pid)
        c = self.c["robin"]

        def rss():
            return next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmRSS"))
        body = b'<?xml version="1.0"?>\n<HealthData>' + b"<a>" * (8 * 1024 ** 2 // 3)
        from server.importers import apple_health
        here = AssertionError("an uploaded export read in the server's own process")   # (the child has its own)
        with mock.patch.object(apple_health, "without", side_effect=here), mock.patch.object(apple_health, "stripped", side_effect=here):
            up = self._upload(pid, {"apple_health_export/export.xml": body})   # (kept: its finish's rewrite, in the child, isn't
        with mock.patch.object(sandbox, "MEMORY", 400 * 1024 ** 2), mock.patch.object(apple_health, "stripped", side_effect=here):   # refused at the full limit, #1545)
            self.assertEqual(self._kept(pid, up)[(up, "apple_health_export/export.xml")], body, "left as it came")
            before = rss()
            r = c.get(f"/api/profiles/{pid}/export")
            self.assertEqual(r.status_code, 200)
            self.assertLess(rss() - before, 150, "MB the server grew by")
            got = zipfile.ZipFile(io.BytesIO(r.content)).read(f"uploads/{up}/apple_health_export/export.xml")
            self.assertTrue(body.startswith(got) and len(got) < len(body), "cut where the child was refused")
        # an export nobody reads to its end: the child goes, and the account's next one isn't kept waiting
        slow = b'<?xml version="1.0"?>\n<HealthData>\n' + b' <Record type="HKQuantityTypeIdentifierStepCount" value="1"/>\n' * 400_000 + b"</HealthData>\n"
        up2 = self._upload(pid, {"apple_health_export/export.xml": slow})
        db = dbm.connect()
        try:
            path = next(p for u, rel, p in uploads.stored_files(db, pid) if u == up2)
        finally:
            db.close()
        lock = uploads.account_handouts(self.uid["robin"])
        pieces = cycle_tracking.handed_out("apple_health_export/export.xml", path, False, lock)
        self.assertTrue(next(pieces).startswith(b"<?xml"))
        pieces.close()
        t = time.monotonic()
        self.assertTrue(lock.acquire(timeout=20), "the child was stopped once nobody read it")
        lock.release()
        self.assertLess(time.monotonic() - t, 20)
        whole = b"".join(cycle_tracking.handed_out("apple_health_export/export.xml", path, False, lock))
        self.assertEqual(whole, slow, "nothing to leave out: handed out as it's kept")

    def test_9g3_a_hand_out_read_slowly_is_whole_and_holds_up_no_upload(self):   # #1186 with #1205
        """The hand-out's child (9g2) had the sandbox's 600 s, wall-clock, while its download was read (the child is
        paced by it): a 2 GB export.xml fetched over a slow uplink was cut with no word said. Its time grows with the
        file now (uploads.HANDING_RATE), a crafted one still cut by its own. And it held account_rewrites, which an
        upload's finish takes: a download paused held up the account's uploads. It has a lock of its own now."""
        import itertools, threading, time
        from unittest import mock
        from server import sandbox, uploads
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Uli (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, pid)
        slow = b'<?xml version="1.0"?>\n<HealthData>\n' + b' <Record type="HKQuantityTypeIdentifierStepCount" value="1"/>\n' * 400_000 + b"</HealthData>\n"
        up = self._upload(pid, {"apple_health_export/export.xml": slow})
        db = dbm.connect()
        try:
            path = next(p for u, rel, p in uploads.stored_files(db, pid) if u == up)
        finally:
            db.close()
        rel = "apple_health_export/export.xml"
        # SECONDS of 1, and this file's allowance about 30 s: a read that takes 3 s is whole
        with mock.patch.object(sandbox, "SECONDS", 1), \
                mock.patch.object(uploads, "HANDING_RATE", max(1, os.path.getsize(path) // 30)):
            whole = b"".join(cycle_tracking.handed_out(rel, path, False))
            self.assertEqual(whole, slow, "read straight through: whole")
            pieces = cycle_tracking.handed_out(rel, path, False)
            first = next(pieces)
            time.sleep(3)   # the reader pauses, past SECONDS
            self.assertEqual(first + b"".join(pieces), whole, "read with a pause: every byte, not cut")
            # a child that never ends its work (it hands a small file out again and again) is cut by its allowance
            small = os.path.join(TMP, "handed-small.xml")
            crypto.write_file(small, b"<HealthData/>" * 64)
            t, n = time.monotonic(), 0
            with self.assertRaises(ValueError):
                for piece in uploads.handed_on(small, "itertools:cycle"):
                    n += len(piece)
            self.assertLess(time.monotonic() - t, 120, "cut by its allowance (about SECONDS), not left to run")
            self.assertGreater(n, 0)
        # a hand-out open and unread holds its own lock, not the one an upload's finish takes
        uid = self.uid["robin"]
        db = dbm.connect()
        try:
            p = export.plan(db, pid)
        finally:
            db.close()
        out = export.stream(p, "robin", uid=uid)
        self.addCleanup(out.close)
        for _ in out:
            if uploads.account_handouts(uid).locked():
                break
        self.assertTrue(uploads.account_handouts(uid).locked(), "the hand-out holds account_handouts")
        rewrites = uploads.account_rewrites(uid)
        self.assertTrue(rewrites.acquire(blocking=False), "an upload's finish isn't kept waiting by the download")
        rewrites.release()
        done = []
        th = threading.Thread(target=lambda: done.append(self._upload(pid, {"notes.txt": b"meanwhile"})), daemon=True)
        th.start()
        th.join(60)
        self.assertTrue(done, "an upload finished while the export's download waited")
        out.close()
        self.assertTrue(uploads.account_handouts(uid).acquire(timeout=20), "closed: its child stopped, the lock free")
        uploads.account_handouts(uid).release()

    def test_9h_turning_it_off_carried_on_after_a_stop_or_a_failure(self):   # #1205
        """Turning tracking off committed, then rewrote the uploads (drop_imported) with nothing noted: a stop in the
        seconds that takes (an export.xml is often gigabytes) left them holding every cycle record, the receiver's part
        done, the page saying deleted, and no start did it again; and a rewrite that failed (no room for the copy) was
        passed over, the PUT answering 200. Now the deletion is noted owed in the transaction that asks for it, isn't
        done (nor its setting forgotten) until all of it is, the page says so, and each start does it again; an upload
        finished while its rewrite fails isn't kept."""
        import errno, inspect
        from server import uploads
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Una (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        c, url = self.c["robin"], f"/api/profiles/{pid}/cycle"

        def holds(up):
            (xml,) = self._kept(pid, up).values()
            return [w.decode() for w in HK_CYCLE if w in xml.lower()]
        receiver_done = {}   # the receiver's part, done: cycle.json says the latest deletion's token
        real_read, real_rewrite = cycle_tracking.read, uploads.rewrite

        def no_room(*a, **k):
            raise OSError(errno.ENOSPC, "No space left on device")
        try:
            cycle_tracking.read = lambda db, p: ({"purged": cycle_tracking.setting(db, p).get("purge"), "purged_at": "2026-11-29T18:00:00"}
                                                 if receiver_done.get(p) else real_read(db, p))
            self.assertEqual(c.put(url, json={"on": True}, headers=H).status_code, 200)
            up = self._upload(pid, {"apple_health_export/export.xml": src})
            self.assertEqual(holds(up), [w.decode() for w in HK_CYCLE])
            # (a) a stop right after turning it off committed, before the uploads were written again
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    cycle_tracking.turn(db, pid, False, self.uid["robin"])
            finally:
                db.close()
            receiver_done[pid] = True
            st = c.get(url).json()
            self.assertEqual((st["on"], st["deletion"]["done"], st["deletion"]["uploads_left"]), (False, None, True),
                             "not done while the app's own part is left")
            db = dbm.connect()
            try:
                self.assertEqual(cycle_tracking.forget_done(db, pid), 0, "nor its setting forgotten")
                self.assertTrue(cycle_tracking.setting(db, pid).get("purge"))
                self.assertEqual(holds(up), [w.decode() for w in HK_CYCLE])
                self.assertEqual(cycle_tracking.restored(db), 1, "the next start does it")
                self.assertEqual(holds(up), [])
                self.assertFalse(cycle_tracking.owed(db, pid))
                self.assertEqual(cycle_tracking.restored(db), 0, "once")
            finally:
                db.close()
            self.assertTrue("cycle_tracking.restored(db)" in inspect.getsource(main.lifespan), "run at each start")
            st = c.get(url).json()
            self.assertEqual((st["deletion"]["uploads_left"], bool(st["deletion"]["done"])), (False, True))
            # (b) no room for the copy: said, not passed over, and done at a later start
            receiver_done[pid] = False
            self.assertEqual(c.put(url, json={"on": True}, headers=H).status_code, 200)
            up2 = self._upload(pid, {"apple_health_export/export.xml": src})
            uploads.rewrite = no_room
            r = c.put(url, json={"on": False}, headers=H)
            self.assertEqual(r.status_code, 200)
            receiver_done[pid] = True
            self.assertEqual((r.json()["deletion"]["done"], r.json()["deletion"]["uploads_left"]), (None, True), "said")
            self.assertEqual(c.get(url).json()["deletion"]["uploads_left"], True)
            self.assertEqual(holds(up2), [w.decode() for w in HK_CYCLE], "(as it was: no room)")
            db = dbm.connect()
            try:
                self.assertEqual(cycle_tracking.restored(db), 0, "a start while there's still no room: still owed")
                self.assertTrue(cycle_tracking.owed(db, pid))
                # an upload finished meanwhile can't be written without them: not kept, and said
                before = {r[0] for r in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (pid,))}
            finally:
                db.close()
            new = c.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
            c.put(f"/api/profiles/{pid}/uploads/{new}/files", params={"path": "export.xml"}, content=src,
                  headers={**H, "Content-Type": "application/octet-stream"})
            r = c.post(f"/api/profiles/{pid}/uploads/{new}/finish", headers=H)
            self.assertEqual(r.status_code, 507, r.text)
            self.assertIn("wasn't kept", r.json()["detail"])
            db = dbm.connect()
            try:
                self.assertEqual({r[0] for r in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'", (pid,))}, before)
                # an older version's upload read at start: not passed over, the mark left where it was
                dbm.meta_set(db, cycle_tracking.STRIPPED, f"{up2}:{up2 - 1}")
                cycle_tracking.strip_old(db)
                self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{up2}:{up2 - 1}", "tried again at the next start")
                uploads.rewrite = real_rewrite   # room again
                cycle_tracking.strip_old(db)
                self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{up2}:{up2}")
                self.assertEqual(cycle_tracking.restored(db), 1)
                self.assertEqual(holds(up2), [])
                self.assertFalse(cycle_tracking.owed(db, pid))
                self.assertEqual(cycle_tracking.forget_done(db, pid), 1, "done: its setting goes (#935)")
                self.assertIsNone(dbm.meta_get(db, cycle_tracking.OWED), "nor any note left saying which profiles")
            finally:
                db.close()
        finally:
            cycle_tracking.read, uploads.rewrite = real_read, real_rewrite


    def test_9i_an_older_versions_uploads_read_again_at_the_first_start_with_1205(self):   # #1205
        """#555's first start (strip_old) read only files named export.xml, and passed over one whose rewrite failed,
        then marked every upload read: an Apple Health export called otherwise ("eksport.xml", "export (1).xml") kept
        its sexual activity and cycle records, and a turn-off's rewrite that failed left its cycle records, at every
        later start. Now the first start with #1205 reads every upload once again, by each profile's tracking."""
        from server import uploads
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            off, on, was, deleted, again, late, tie, tie_del = (
                prof.create_profile(db, f"{n} (fictional)", owner_id=self.uid["robin"])
                for n in ("Ada", "Bea", "Cai", "Dag", "Eir", "Fen", "Gry", "Hal"))

            def back(pid, by=10):   # (the setting's times a little earlier: an upload made after them, not in the same second)
                v = cycle_tracking.setting(db, pid)
                v.update({k: v[k] - by for k in ("since", "purge_at") if k in v})
                with dbm.transaction(db):
                    cycle_tracking._store(db, pid, v, self.uid["robin"])
            with dbm.transaction(db):
                for pid in (on, deleted, again):
                    cycle_tracking.turn(db, pid, True, self.uid["robin"])
            back(on)
            back(deleted, 20)

            def old(pid, rel):   # as an older version kept it
                up = uploads.create(db, pid, self.uid["robin"])
                uploads.add_file(db, pid, up, rel, io.BytesIO(src))
                uploads.finish(db, pid, up)
                return pid, up

            def holds(pid_up):
                pid, up = pid_up
                xml = next(crypto.read_file(p) for u, rel, p in uploads.stored_files(db, pid) if u == up).lower()
                return [w in xml for w in (HK_CYCLE[0], HK_NEVER[0])]
            renamed_off = old(off, "apple_health_export/eksport.xml")
            renamed_on = old(on, "export (1).xml")
            left = old(was, "apple_health_export/export.xml")   # a turn-off whose rewrite #555 passed over
            # tracking on at the update, but the upload made before a deletion #555 said was done (another file name)
            del_on = old(deleted, "apple_health_export/eksport.xml")
            # made while tracking was on, turned off (#555's rewrite passed over it), then on again before the update
            off_on = old(again, "apple_health_export/eksport.xml")
            # made while tracking was off, turned on later (#555's rewrite at the turn-on passed over it): only "since" guards
            off_then = old(late, "apple_health_export/eksport.xml")
            # turned on, or a deletion asked, in the very second of the upload: can't be told apart, so it holds none
            same_on = old(tie, "apple_health_export/eksport.xml")
            same_del = old(tie_del, "apple_health_export/eksport.xml")
            with dbm.transaction(db):
                cycle_tracking.turn(db, was, True, self.uid["robin"])
                cycle_tracking.turn(db, was, False, self.uid["robin"])
                cycle_tracking.delete_all(db, deleted, self.uid["robin"])
                cycle_tracking.turn(db, again, False, self.uid["robin"])
                # (the turn-off's deletion done, its row gone as forget_done leaves it: the turn-on's row has no purge_at)
                db.execute("DELETE FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL",
                           (cycle_tracking.KEY, again))
                cycle_tracking.turn(db, again, True, self.uid["robin"])
                cycle_tracking.turn(db, late, True, self.uid["robin"])
                cycle_tracking.turn(db, tie, True, self.uid["robin"])
                cycle_tracking.turn(db, tie_del, True, self.uid["robin"])
                cycle_tracking.delete_all(db, tie_del, self.uid["robin"])
                cycle_tracking._set_owed(db, {})   # (as #555 left it: nothing owed)
            for pid in (deleted, again, late):   # (the deletion and turn-on after the upload, not in its second)
                v = cycle_tracking.setting(db, pid)
                v.update({k: v[k] + 10 for k in ("since", "purge_at") if k in v})
                with dbm.transaction(db):
                    cycle_tracking._store(db, pid, v, self.uid["robin"])
            for pid_up, keys in ((same_on, ("since",)), (same_del, ("purge_at",))):   # (the upload's own second)
                pid, up = pid_up
                created = db.execute("SELECT created FROM uploads WHERE id=?", (up,)).fetchone()["created"]
                v = cycle_tracking.setting(db, pid)
                v["since"] = created - 10
                v.update({k: created for k in keys})
                with dbm.transaction(db):
                    cycle_tracking._store(db, pid, v, self.uid["robin"])
            self.assertTrue(all(cycle_tracking.is_on(db, p) for p in (deleted, again, late, tie, tie_del)))
            self.assertNotIn("purge_at", cycle_tracking.setting(db, again))
            self.assertNotIn("purge_at", cycle_tracking.setting(db, late))
            # as #555's first start left the meta row: every upload read
            top = same_del[1]
            dbm.meta_set(db, cycle_tracking.STRIPPED, None)
            dbm.meta_set(db, "uploads_health_stripped", f"{top}:{top}")
            self.assertGreater(cycle_tracking.strip_old(db), 0)
            self.assertEqual([holds(x) for x in (renamed_off, renamed_on, left, del_on, off_on, off_then, same_on,
                                                    same_del)],
                             [[False, False], [True, False], [False, False], [False, False], [False, False],
                              [False, False], [False, False], [False, False]])
            self.assertEqual(dbm.meta_get(db, cycle_tracking.STRIPPED), f"{top}:{top}")
            self.assertIsNone(dbm.meta_get(db, "uploads_health_stripped"), "#555's row gone")
            self.assertEqual(cycle_tracking.strip_old(db), 0, "once")
        finally:
            db.close()

    def test_9j_a_deletions_retry_leaves_what_came_after_it(self):   # #1205
        """A deletion the app owed (a stop, or no room for the copy) was done again at a start as a fresh one, as of
        then: tracking on again meanwhile, an Apple Health export uploaded and imported since lost its cycle records,
        its upload written again and the import's own deleted. Now the retry does only what there was when it was
        asked."""
        from server import uploads
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Dag (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()

        def holds(up):
            (xml,) = self._kept(pid, up).values()
            return any(w in xml.lower() for w in HK_CYCLE)
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)
        before = self._upload(pid, {"apple_health_export/export.xml": src})
        d = cycle_tracking.imported_dir(pid)
        os.makedirs(d, exist_ok=True)
        db = dbm.connect()
        try:
            imp_to = db.execute("SELECT COALESCE(MAX(id), 0) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
            crypto.write_file(os.path.join(d, f"{imp_to}.json"), b"[]")
            with dbm.transaction(db):   # everything deleted, and a stop before the app's part was done
                cycle_tracking.delete_all(db, pid, self.uid["robin"])
            self.assertTrue(cycle_tracking.owed(db, pid))
        finally:
            db.close()
        after = self._upload(pid, {"apple_health_export/export.xml": src})   # still on: kept with them
        crypto.write_file(os.path.join(d, f"{imp_to + 1}.json"), b"[]")   # an import's own, since
        self.assertTrue(holds(before) and holds(after))
        db = dbm.connect()
        try:
            self.assertEqual(cycle_tracking.restored(db), 1)
            self.assertFalse(holds(before), "what there was when it was asked: deleted")
            self.assertTrue(holds(after), "uploaded since: left")
            self.assertEqual(sorted(os.listdir(d)), [f"{imp_to + 1}.json"], "imported since: left")
            self.assertFalse(cycle_tracking.owed(db, pid))
        finally:
            db.close()

    def test_9l_a_deletion_reaches_job_rows_and_what_a_restore_set_aside(self):   # #1591
        """Turning tracking off (or deleting everything) left a saved import's job row counting the cycle records it
        brought ("cycle" in its sealed summary, in every backup after, once the setting was forgotten: #935's kind of
        trace), and a cancelled preview's its counts; and the profile's data a restore set aside (before-restore-<time>/,
        kept 30 days) kept every one of them: the imports' own, the uploaded exports' and a waiting preview's. Now the
        job rows count none, and the set-aside copy of the profile's data is done as the live one is, up to the ids the
        deletion covers: its cycle files deleted (an import's own, an uploaded Sanguity export's cycle/cycle.json), its
        Apple Health exports and previews written again without them. Another profile's set-aside data is left, and so
        is another person's set aside under this profile's number (a backup from another copy of the install, #1189:
        another profiles.uid in the database set aside with it)."""
        import shutil, sqlite3
        from server import backup, uploads
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Lin (fictional)", owner_id=self.uid["robin"])
            other = prof.create_profile(db, "Mae (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        flow = ('<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" startDate="{0} 00:00:00 -0500" '
                'endDate="{0} 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>\n')
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-11-13 09:00:00 -0500"/>\n'
               + flow.format("2026-11-09") + flow.format("2026-11-10") + "</HealthData>\n").encode()
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)
        _, done = self.import_export(pid, xml=xml)
        waiting, _ = self.import_export(pid, confirm=False, xml=xml.replace(b"2026-11-", b"2026-10-"))
        self.assertEqual((done.get("cycle"), waiting["counts"].get("cycle")), (2, 2))

        def summaries():
            d = dbm.connect()
            try:
                return {r["id"]: json.loads(crypto.dec(r["summary"])) for r in d.execute(
                    "SELECT id, summary FROM jobs WHERE profile_id=? AND summary IS NOT NULL", (pid,))}
            finally:
                d.close()
        self.assertEqual(summaries()[done["id"]].get("cycle"), 2)
        # a restore set the profile's data aside (as restore() moves it: profiles/<id>/ whole), and an Apple Health
        # export uploaded to it; an uploaded Sanguity export's cycle/cycle.json beside it (#918); another profile's
        # data, and an upload past the ids the deletion covers (a restored database's, #1205), are left
        aside = os.path.join(TMP, "before-restore-20261201-120000")
        self.addCleanup(shutil.rmtree, aside, True)
        mine, theirs = (os.path.join(aside, "profiles", str(p)) for p in (pid, other))
        shutil.copytree(prof.profile_dir(pid), mine)
        shutil.copytree(prof.profile_dir(pid), theirs)
        up = done["upload_id"]
        shutil.copytree(os.path.join(mine, "uploads", str(up)), os.path.join(mine, "uploads", str(up + 1000)))
        cycle_json = json.dumps({"note": "Menstrual cycle records from the phone apps, as recorded: Sanguity doesn't predict or "
                                 "interpret them.", "spans": [{"from": "2026-11-09"}], "marks": []}, indent=1).encode()
        crypto.write_file(os.path.join(mine, "uploads", str(up), "f-cycle-json"), cycle_json)
        stranger = os.path.join(TMP, "before-restore-20261202-120000")   # another person's, with this profile's number
        self.addCleanup(shutil.rmtree, stranger, True)
        shutil.copytree(prof.profile_dir(pid), os.path.join(stranger, "profiles", str(pid)))
        d = dbm.connect()
        try:
            uid = d.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        finally:
            d.close()
        for where, who in ((aside, uid), (stranger, "another-person")):   # (the database set aside with it)
            con = sqlite3.connect(os.path.join(where, "sanguity.db"))
            con.execute("CREATE TABLE profiles(id INTEGER PRIMARY KEY, uid TEXT)")
            con.execute("INSERT INTO profiles(id, uid) VALUES(?, ?)", (pid, who))
            con.commit()
            con.close()
        self.assertEqual([r["name"] for r in backup.replaced()], [os.path.basename(aside), os.path.basename(stranger)])

        def held(base):
            """What of the cycle records the folder holds: the imports' own files, records in its uploads (an Apple
            Health export, an uploaded Sanguity export's cycle.json) and previews."""
            out = set()
            for p in glob.glob(os.path.join(base, "**", "*"), recursive=True):
                if not os.path.isfile(p) or p.endswith(".db"):
                    continue
                if os.sep + os.path.join("watch", "cycle") + os.sep in p:
                    out.add("imported")
                body = crypto.read_file(p).lower()
                if any(w in body for w in HK_CYCLE):
                    out.add("upload" if os.sep + "uploads" + os.sep in p else "preview")
                if b"menstrual cycle records from the phone apps" in body:
                    out.add("cycle.json")
                if os.sep + "previews" + os.sep in p and b'"cycle"' in body:
                    out.add("preview")
            return out
        self.assertEqual(held(mine), {"imported", "upload", "preview", "cycle.json"})
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": False}, headers=H).status_code, 200)
        for jid, v in summaries().items():
            self.assertNotIn("cycle", v, f"job {jid}")
            self.assertNotIn("cycle", v.get("counts") or {}, f"job {jid}")
        self.assertEqual(held(os.path.join(mine, "watch")) | held(os.path.join(mine, "previews")), set())
        self.assertEqual(held(os.path.join(mine, "uploads", str(up))), set())
        self.assertEqual(sorted(os.listdir(os.path.join(mine, "uploads", str(up)))),
                         sorted(n for n in os.listdir(os.path.join(theirs, "uploads", str(up)))), "the export kept, without them")
        self.assertEqual(held(os.path.join(mine, "uploads", str(up + 1000))), {"upload"}, "past the deletion's ids: left")
        self.assertEqual(held(theirs), {"imported", "upload", "preview"}, "another profile's: left")
        self.assertEqual(held(stranger), {"imported", "upload", "preview"}, "another person's with its number: left")
        st = self.c["robin"].get(f"/api/profiles/{pid}/cycle").json()
        self.assertFalse(st["deletion"]["uploads_left"], "the app's part done")

    def test_9l3_a_waiting_review_that_cant_be_written_or_read(self):
        """A deletion while a waiting review can't be written again without its cycle records (no room), or read, answers
        as for an upload that can't be: not done, the review as it was, the uploads done all the same. Saved meanwhile it
        brings none, tracking on or off. Once there's room, a later start does it."""
        import contextlib
        from unittest import mock
        from server import jobs
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Noa (fictional)", owner_id=self.uid["robin"])
        self.addCleanup(self._drop_uploads, pid)
        c, url = self.c["robin"], f"/api/profiles/{pid}/cycle"
        write, read = crypto.write_file, crypto.read_file

        def no_room(path, data):
            if os.sep + "previews" + os.sep in path:
                raise OSError(errno.ENOSPC, "No space left on device")
            write(path, data)

        def not_read(path):
            if os.sep + "previews" + os.sep in path:
                raise OSError(errno.EIO, "Input/output error")
            return read(path)

        def asked(off):
            """Tracking turned off (or everything deleted), with nothing said to be done. """
            with contextlib.redirect_stdout(io.StringIO()):
                r = c.put(url, json={"on": False}, headers=H) if off else c.post(url + "/delete", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["deletion"]["done"], r.json()["deletion"]["uploads_left"]), (None, True))
        for off in (True, False):
            for name, fail in (("write_file", no_room), ("read_file", not_read)):
                with self.subTest(name, off=off):
                    c.put(url, json={"on": True}, headers=H)
                    jid = self.import_export(pid, confirm=False)[0]["id"]
                    path = jobs.preview_path(pid, jid)
                    before = read(path)
                    self.assertIn(b'"cycle"', before)
                    with mock.patch.object(crypto, name, fail):   # weakened: a disk that fails for the review's file alone
                        asked(off)
                        with contextlib.redirect_stdout(io.StringIO()) as said:
                            self.assertEqual(cycle_tracking.restored(db), 0, "a start: still owed, and it goes on")
                        self.assertIn("tried again at the next start", said.getvalue())
                    self.assertEqual(read(path), before, "as it was")
                    for body in self._kept(pid).values():
                        self.assertFalse(any(w in body.lower() for w in HK_CYCLE), "the uploads done all the same")
                    self.assertEqual(cycle_tracking.restored(db), 1)
                    self.assertNotIn(b'"cycle"', read(path))
                    self.assertFalse(c.get(url).json()["deletion"]["uploads_left"])
                    self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/discard", headers=H).status_code, 200)
        # saved while its deletion waits, tracking on: it brings none
        jid = self.import_export(pid, confirm=False)[0]["id"]
        with mock.patch.object(crypto, "write_file", no_room):   # weakened: as above
            asked(False)
        self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
        self.assertIn(self.wait_job(pid, jid, ("done", "discarded", "failed"))["state"], ("done", "discarded"))
        self.assertFalse(os.path.exists(cycle_tracking.imported_dir(pid)))
        self.assertEqual(cycle_tracking.restored(db), 1)

    def _review(self, db, pid, held=None, counts=None, state="preview", stage=None):
        """A review of a visit and one cycle record, as its job keeps it. -> (its job's id, its file)"""
        from server import jobs
        up = db.execute("INSERT INTO uploads(profile_id, state, created) VALUES(?, 'discarded', ?)", (pid, dbm.now())).lastrowid
        jid = db.execute("INSERT INTO jobs(profile_id, upload_id, state, stage, importer, created, summary) VALUES(?, ?, ?, ?, 'apple-health', ?, ?)",
                         (pid, up, state, stage, dbm.now(), crypto.enc(json.dumps({"counts": counts or {"cycle": 1, "events": 1}})))).lastrowid
        path = jobs.preview_path(pid, jid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps(held if held is not None else {
            "data": {"events": [{"id": 1, "t": "2025-03-04", "k": "visit", "title": "Visit"}]}, "watch": {"cycle": [{"kind": "flow"}]}}).encode())
        return jid, path

    def _counts(self, db, jid):
        return json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]))["counts"]

    def test_9l4_a_review_being_saved_as_everything_is_deleted(self):   # #1068
        """A review confirmed and not saved yet when a deletion is asked brings no cycle records, though the deletion is
        done before it's saved, what it owed can't be read, or tracking is off and on again. One uploaded after keeps its own."""
        from unittest import mock
        from server import jobs
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Ines (fictional)", owner_id=self.uid["robin"])
        self.addCleanup(self._drop_uploads, pid)
        c, url, recheck = self.c["robin"], f"/api/profiles/{pid}/cycle", jobs.labmap.recheck
        for how in ("delete", "unread", "off and on"):
            with self.subTest(how):
                c.put(url, json={"on": True}, headers=H)
                jid = self.import_export(pid, confirm=False)[0]["id"]
                inside, go = threading.Event(), threading.Event()

                def slow(*a, **k):
                    inside.set()
                    go.wait(20)
                    return recheck(*a, **k)
                with mock.patch.object(jobs.labmap, "recheck", slow):
                    try:
                        self.assertEqual(c.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H).status_code, 202)
                        self.assertTrue(inside.wait(10))
                        if how == "off and on":
                            self.assertEqual(c.put(url, json={"on": False}, headers=H).status_code, 200)
                            done = {"purged": cycle_tracking.setting(db, pid)["purge"]}
                            # weakened: stands in for the file the receiver writes; the deletion and the save run as they are
                            with mock.patch.object(cycle_tracking, "read", lambda *a: done):   # weakened: the receiver, another program, has done its part
                                self.assertEqual(cycle_tracking.forget_done(db, pid), 0, "its setting stays while the review is saved")
                            self.assertEqual(c.put(url, json={"on": True}, headers=H).status_code, 200)
                        else:
                            self.assertEqual(c.post(url + "/delete", headers=H).status_code, 200)
                        self.assertFalse(c.get(url).json()["deletion"]["uploads_left"])
                        if how == "unread":
                            dbm.meta_set(db, cycle_tracking.OWED, "not sealed")
                    finally:
                        go.set()
                    j = self.wait_job(pid, jid, ("done", "discarded", "failed"))
                dbm.meta_set(db, cycle_tracking.OWED, None)
                self.assertIn(j["state"], ("done", "discarded"), j)
                self.assertNotIn("cycle", j)
                self.assertFalse(os.path.exists(cycle_tracking.imported_dir(pid)))
        done = self.import_export(pid)[1]   # tracking on, uploaded after
        self.assertEqual(done["state"], "done", done)
        self.assertTrue(os.path.isfile(cycle_tracking.imported_path(pid, done["import_id"])), "what came after it is kept")

    def test_9l5_a_stop_while_a_review_is_saved_or_written_again(self):   # #1068
        """A stop leaves no cycle records or count of them in a review a finished deletion covers: one being saved then
        (put back to be confirmed at the next start), nor one whose file was written again and its summary not yet."""
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Juno (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            cycle_tracking.turn(db, pid, True, None)
        saving, path = self._review(db, pid, state="running", stage="saving")
        half, _ = self._review(db, pid, held={"data": {"events": [{"id": 1, "t": "2025-03-04", "k": "visit", "title": "Visit"}]}, "watch": {}})
        with dbm.transaction(db):
            cycle_tracking.delete_all(db, pid, None)
        self.assertTrue(cycle_tracking.drop_imported(db, pid))
        self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (saving,)).fetchone()[0], "running")
        self.assertNotIn(b'"cycle"', crypto.read_file(path))
        for jid in (saving, half):
            self.assertNotIn("cycle", self._counts(db, jid))

    def test_9l5b_a_save_that_fails_as_everything_is_deleted(self):   # #1068
        """Its failure is written with the summary as it is by then: a deletion just before it stays out of the counts,
        whether the failure is saved with its upload taken out or, that failing, on its own."""
        from unittest import mock
        from server import jobs
        db, other = dbm.connect(), dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(other.close)
        real = dbm.transaction
        for alone in (False, True):
            with self.subTest(alone=alone):
                pid = prof.create_profile(db, "Mika (fictional)", owner_id=self.uid["robin"])
                with real(db):
                    cycle_tracking.turn(db, pid, True, None)
                jid, _ = self._review(db, pid, state="running", stage="saving")
                j = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()

                def deleted_first(con):
                    if con is db:
                        with real(other):
                            cycle_tracking.delete_all(other, pid, None)
                        self.assertTrue(cycle_tracking.drop_imported(other, pid))
                        if alone:
                            raise OSError(errno.EIO, "Input/output error")
                    return real(con)
                with mock.patch.object(dbm, "transaction", deleted_first), self.assertLogs(jobs.log, "ERROR"):   # weakened: the deletion is made to come first, then the real transaction runs, or fails as a disk would
                    jobs._failed(db, j, jobs.Failed("Made to fail."), "saving")
                self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0], "failed")
                self.assertEqual(self._counts(db, jid), {"events": 1})

    def test_9l5c_turned_on_as_its_finished_deletion_is_forgotten(self):   # #1068
        """Tracking turned on just as the setting of a finished deletion goes: it stays, and on."""
        from unittest import mock
        db, other = dbm.connect(), dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(other.close)
        pid = prof.create_profile(db, "Nico (fictional)", owner_id=self.uid["robin"])
        for on in (True, False):
            with dbm.transaction(db):
                cycle_tracking.turn(db, pid, on, None)
        self.assertTrue(cycle_tracking.drop_imported(db, pid))
        done, owed, asked = {"purged": cycle_tracking.setting(db, pid)["purge"]}, cycle_tracking.owed, []

        def turned_on(con, p):
            if not asked:
                asked.append(p)
                with dbm.transaction(other):
                    cycle_tracking.turn(other, pid, True, None)
            return owed(con, p)
        # weakened: the receiver's file, and the moment the other change lands; forget_done itself runs as it is
        with mock.patch.object(cycle_tracking, "read", lambda *a: done), mock.patch.object(cycle_tracking, "owed", turned_on):   # weakened: owed still answers, after the other change
            self.assertEqual(cycle_tracking.forget_done(db, pid), 0)
        self.assertEqual(asked, [pid])
        self.assertTrue(cycle_tracking.is_on(db, pid))

    def test_9l6_a_review_file_of_the_wrong_shape(self):   # #1068
        """One that opens and isn't a review's stays as it is and the deletion isn't done; the start goes on."""
        import contextlib
        db = dbm.connect()
        self.addCleanup(db.close)
        for held in ([], {"watch": {"cycle": [{"kind": "flow"}]}}, {"data": [], "watch": {}}, {"data": {"events": []}, "watch": ["cycle"]}):
            with self.subTest(held=held):
                pid = prof.create_profile(db, "Kai (fictional)", owner_id=self.uid["robin"])
                with dbm.transaction(db):
                    cycle_tracking.turn(db, pid, True, None)
                _, path = self._review(db, pid, held=held)
                good, _ = self._review(db, pid)
                before = crypto.read_file(path)
                with dbm.transaction(db):
                    cycle_tracking.turn(db, pid, False, None)
                try:
                    with contextlib.redirect_stdout(io.StringIO()) as said:
                        cycle_tracking.restored(db)
                    self.assertIn("tried again at the next start", said.getvalue())
                    self.assertTrue(cycle_tracking.owed(db, pid), "not said to be done")
                    self.assertEqual(crypto.read_file(path), before)
                    self.assertNotIn("cycle", self._counts(db, good), "the others are done all the same")
                finally:
                    db.execute("DELETE FROM jobs WHERE profile_id=?", (pid,))   # (nothing of it left for the next one)
                self.assertEqual(cycle_tracking.restored(db), 1)

    def test_9l7_which_jobs_a_finished_deletion_covers(self):   # #1068
        """By its own numbers; an older version's setting, without them, by when it was asked; and after a restore of
        other records, by the numbers there are then."""
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = prof.create_profile(db, "Lou (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            cycle_tracking.turn(db, pid, True, None)
        jid, _ = self._review(db, pid)
        with dbm.transaction(db):
            cycle_tracking.delete_all(db, pid, None)
        self.assertTrue(cycle_tracking.drop_imported(db, pid))
        after, _ = self._review(db, pid)
        covered = lambda: [cycle_tracking.covers(db, pid, j) for j in (jid, after)]   # noqa: E731
        self.assertEqual(covered(), [True, False])
        v = cycle_tracking.setting(db, pid)
        asked = v["purge_at"]
        db.execute("UPDATE jobs SET created=? WHERE id=?", (asked - 60, jid))
        db.execute("UPDATE jobs SET created=? WHERE id=?", (asked + 60, after))
        for upto in (None, "damaged", [1, 2]):
            old = {k: x for k, x in v.items() if k != "purge_upto"}
            cycle_tracking._store(db, pid, {**old, **({"purge_upto": upto} if upto else {})}, None)
            self.assertEqual(covered(), [True, False], upto)
        for upto in ([0, 0, 0], [10**6] * 3):   # another database's numbers
            cycle_tracking._store(db, pid, {**v, "since": asked, "purge_upto": upto}, None)
            stood = cycle_tracking.mark(db, pid)
            cycle_tracking._set_note(db, cycle_tracking.RESTORED, [pid])
            cycle_tracking.restored(db)
            self.assertEqual((covered(), cycle_tracking.mark(db, pid)), ([True, False], stood))

    def test_9l2_a_set_aside_database_without_uid_or_that_cant_be_read(self):   # #1591
        """The profile a restore set aside is told by backup._same_profiles' identity: profiles.uid, or 'p<id>.<created>'
        in a database from before the column (schema version 59). Another person's there is left, this one's done; a
        database set aside that can't be read can't tell whose it is: left, and the deletion is said and stays owed
        (the next start tries again) until it can be told or the folder goes."""
        import contextlib, shutil, sqlite3
        flow = ('<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Test Phone" startDate="2026-11-09 00:00:00 -0500" '
                'endDate="2026-11-09 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>\n')
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n' + flow + "</HealthData>\n").encode()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Tove (fictional)", owner_id=self.uid["robin"])
            db.execute("UPDATE profiles SET uid='p' || id || '.' || created WHERE id=?", (pid,))   # (made before version 59)
            created = db.execute("SELECT created FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        finally:
            db.close()
        self.addCleanup(self._drop_uploads, pid)
        self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": True}, headers=H).status_code, 200)
        self._upload(pid, {"apple_health_export/export.xml": xml})
        asides = {}
        for name, made in (("same", created), ("other", created + 1), ("unreadable", None)):
            where = asides[name] = os.path.join(TMP, f"before-restore-2026120{len(asides) + 3}-120000")
            self.addCleanup(shutil.rmtree, where, True)
            shutil.copytree(prof.profile_dir(pid), os.path.join(where, "profiles", str(pid)))
            if made is None:
                with open(os.path.join(where, "sanguity.db"), "wb") as f:
                    f.write(b"not a database " * 100)
                continue
            con = sqlite3.connect(os.path.join(where, "sanguity.db"))   # without the uid column
            con.execute("CREATE TABLE profiles(id INTEGER PRIMARY KEY, name TEXT, created INTEGER)")
            con.execute("INSERT INTO profiles(id, name, created) VALUES(?, 'x', ?)", (pid, made))
            con.commit()
            con.close()

        def holds(where):
            return any(any(w in crypto.read_file(p).lower() for w in HK_CYCLE)
                       for p in glob.glob(os.path.join(where, "profiles", str(pid), "uploads", "*", "*")))
        self.assertTrue(all(holds(w) for w in asides.values()))
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(self.c["robin"].put(f"/api/profiles/{pid}/cycle", json={"on": False}, headers=H).status_code, 200)
        self.assertFalse(holds(asides["same"]), "this profile's ('p<id>.<created>'): done")
        self.assertTrue(holds(asides["other"]), "another person's with its number: left")
        self.assertTrue(holds(asides["unreadable"]), "whose it is can't be told: left")
        self.assertIn("Deleting cycle records", said.getvalue(), "said")
        self.assertNotIn("uploaded Apple Health export", said.getvalue(), "a database that can't be read, not an export")
        self.assertTrue(self.c["robin"].get(f"/api/profiles/{pid}/cycle").json()["deletion"]["uploads_left"], "still owed")
        shutil.rmtree(asides["unreadable"])   # (the folder gone: the next start finishes it)
        db = dbm.connect()
        try:
            cycle_tracking.restored(db)
            self.assertFalse(cycle_tracking.owed(db, pid))
        finally:
            db.close()

    def test_9k_only_an_apple_health_export_is_written_again(self):   # #1205
        """Every .xml of an upload went through uploads.rewrite, which reads the manifest each time: finishing an
        upload of thousands of a portal's .xml files took minutes. Now the manifest is read once, and only an .xml with
        <HealthData in its head is written again."""
        from server import uploads
        with open(os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml"), "rb") as f:
            src = f.read()
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Eir (fictional)", owner_id=self.uid["robin"])
        finally:
            db.close()
        real, calls = uploads.rewrite, []

        def counted(*a, **k):
            calls.append(a[3])
            return real(*a, **k)
        files = {f"ccda/doc{i}.xml": b"<ClinicalDocument>menstrualflow</ClinicalDocument>" for i in range(40)}
        try:
            uploads.rewrite = counted
            up = self._upload(pid, {**files, "apple_health_export/eksport.xml": src}, zipped=True)
        finally:
            uploads.rewrite = real
        self.assertEqual(calls, ["apple_health_export/eksport.xml"], "the Apple Health export alone")
        kept = self._kept(pid, up)
        self.assertFalse(any(w in kept[(up, "apple_health_export/eksport.xml")].lower() for w in HK_CYCLE))
        self.assertEqual(kept[(up, "ccda/doc0.xml")], files["ccda/doc0.xml"], "the rest as it came")


def watch_store_own(pid):
    from server import watch_store
    return watch_store.own_path(pid)


class Receiver(unittest.TestCase):
    """The receiver on its own: what it does before it knows, and uploads archived before this feature."""
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rx-", dir=TMP)
        self.keys = os.path.join(self.dir, "keys.json")
        self.old = rx.DATA, rx.KEYS_FILE
        rx.DATA, rx.KEYS_FILE = self.dir, self.keys
        rx._keys.update(sig=False, doc=None)

    def tearDown(self):
        rx.DATA, rx.KEYS_FILE = self.old
        rx._keys.update(sig=False, doc=None)

    def test_old_archives_are_scrubbed_once(self):
        body = json.dumps(ldc()).encode()
        rx.archive(body, "")   # archived whole, as the receiver did before #183
        store = rx.Store("")
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0, "no keys file: no profile has it on")
        self.assertIn("menstruation", archived("")[0])
        rx.cycle_sweep({"": store})
        self.assertNotIn("menstruation", archived("")[0], "an upload from before is scrubbed")
        self.assertNotIn("sexual_activity", archived("")[0])
        self.assertIn("daily_totals", archived("")[0])
        self.assertEqual(store.meta("cycle_clean"), "1", "once")

    def test_unreadable_keys_keep_nothing_and_delete_nothing(self):
        with open(self.keys, "wb") as f:
            f.write(b"not sealed")
        self.assertIsNone(rx.cycle_state())
        self.assertFalse(rx.cycle_on(""))
        sealed_keys({"profiles": [], "cycle": [""]})
        self.assertTrue(rx.cycle_on(""))
        store = rx.Store("")
        body = json.dumps(ldc()).encode()
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        self.assertGreater(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        with open(self.keys, "wb") as f:
            f.write(b"broken again, mid-write")
        rx.cycle_sweep({"": store})   # what was read last stands: still on, nothing deleted
        self.assertGreater(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)

    def test_a_deletion_for_a_profile_with_nothing_received(self):
        sealed_keys({"profiles": [], "cycle": [], "cycle_purge": {"7": "token-7"}})
        rx.cycle_sweep({})
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file("7")))["purged"], "token-7", "said done: there was nothing")
        self.assertFalse(os.path.isdir(rx.slot_dir("7")), "and no store made for it")
        sealed_keys({"profiles": [], "cycle": [], "cycle_purge": {}})   # (#946) the app has seen it done: it goes
        rx.cycle_sweep({})
        self.assertFalse(os.path.exists(rx.cycle_file("7")))

    def test_an_archive_an_older_version_cleaned_is_cleaned_again_once(self):   # #1239.5
        """A receiver from before #1239.5 cleaned a profile's archive with tracking off, leaving the other reproductive
        records in it, and marked it clean: the first sweep after the update takes them out too, then not again."""
        sealed_keys({"profiles": [], "cycle": []})
        body = json.dumps(repro_hae()).encode()
        rx.archive(body, "")
        store = rx.Store("")
        store.meta("cycle_clean", 1)   # as the older version left it
        store.db.commit()
        rx.cycle_sweep({"": store})
        a = archived("")[0].lower()
        self.assertFalse([n for pair in REPRO for n in pair if n.lower() in a], "taken out")
        self.assertIn("step_count", a)
        before = os.stat(rx.raw_files("")[0][1]).st_mtime_ns
        rx.cycle_sweep({"": rx.Store("")})
        self.assertEqual(os.stat(rx.raw_files("")[0][1]).st_mtime_ns, before, "once")

    def _upload_as_tracking_goes_off(self, payload, before=False):
        """(#1239.1) An upload checked while tracking is on (its cycle records kept), held just before it is written
        to raw/ while the owner turns tracking off and the worker's sweep deletes everything; then written, folded in
        as the worker does, and the next sweep run. Returns the store."""
        sealed_keys({"profiles": [{"slot": "", "secret": "fictional-secret"}], "cycle": [""], "legacy": False})
        stores = {"": rx.Store("")}
        getattr(rx, "seen", {}).clear()   # (#1481) uploads the receiver doesn't remember having (more than 10,000 since)
        if before:   # the same upload came earlier while it was on, and was folded in
            first = cycle.keep(json.dumps(payload).encode(), True)   # as the receiver kept it: the same bytes as below
            rx.archive(first, "")
            stores[""].ingest(json.loads(first), hashlib.sha256(first).hexdigest())
        http = rx.Server(("127.0.0.1", 0), rx.H)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        inside, go, real = threading.Event(), threading.Event(), rx._archive

        def held(body, slot):
            inside.set()
            go.wait(10)
            return real(body, slot)
        body, answer = json.dumps(payload).encode(), []
        req = urllib.request.Request(f"http://127.0.0.1:{http.server_address[1]}/ingest", data=body, method="POST",
                                     headers={"X-Signature": signed(body, "fictional-secret")})
        t = threading.Thread(target=lambda: answer.append(urllib.request.urlopen(req, timeout=30).status))
        rx._archive = held
        try:
            t.start()
            self.assertTrue(inside.wait(10), "the upload was checked")
            sealed_keys({"profiles": [{"slot": "", "secret": "fictional-secret"}], "cycle": [], "legacy": False})   # turned off
            rx.cycle_sweep(stores)   # the worker's sweep, idle: deleted, marked clean, before the upload is written
            self.assertEqual(stores[""].meta("cycle_clean"), "1")
            go.set()
            t.join(30)
        finally:
            go.set()
            rx._archive = real
            http.shutdown()
            http.server_close()
        self.assertEqual(answer, [200])
        self.assertTrue(any("basal_body" in a for a in archived("")), "written with what was kept while it was on")
        item = rx.work.get(timeout=5)
        if before:
            self.assertEqual(stores[""].ingest(json.loads(rx.read_raw(item[1])), item[2]), "duplicate", "the same bytes as the first")
        rx.fold(stores, item)
        rx.settle(stores, {""})   # uploads stop coming: the next sweep
        for a in archived(""):
            self.assertFalse([w for w in CYCLE_WORDS if w in a], "nothing of it left in raw/")
        self.assertEqual(stores[""].db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        return stores[""]

    def test_an_upload_arriving_as_tracking_is_turned_off(self):   # #1239.1
        self._upload_as_tracking_goes_off(ldc())
        self.assertIn("daily_totals", archived("")[0], "the rest of it kept")

    def test_the_same_upload_sent_again_as_tracking_is_turned_off(self):   # #1239.1
        self._upload_as_tracking_goes_off(ldc(), before=True)

    def test_an_upload_of_basal_temperature_alone_arriving_as_tracking_is_turned_off(self):   # #1239.1
        self._upload_as_tracking_goes_off({"source": "health_connect", "timezone": TZ, "sequence": 2, "timestamp": "2026-03-21T12:00:00Z",
                                           "basal_body_temperature": [{"uuid": "hc-bbt-2", "time": utc("2026-03-13"), "celsius": 36.5}]})

    def test_an_apple_upload_arriving_as_tracking_is_turned_off(self):   # #1239.1
        h = hae()
        h["data"]["metrics"].append({"name": "basal_body_temperature", "units": "degC",
                                     "data": [{"date": "2026-01-14 06:00:00 -0600", "qty": 36.4, "source": "Fictional Phone"}]})
        self._upload_as_tracking_goes_off(h)

    def test_the_sweeps_log_names_no_profile_and_no_count(self):   # #1543
        """The container log is plain and kept: a line naming the slot whose cycle records went, or how many uploads
        held them, says that profile tracked its cycle. The sweep says neither, says nothing when nothing was
        rewritten (a profile that never tracked, at its first upload), and words the first-time check as a check."""
        said = []
        real, rx.log = rx.log, lambda *a: said.append(" ".join(map(str, a)))
        self.addCleanup(setattr, rx, "log", real)
        sealed_keys({"profiles": [], "cycle": []})
        body = json.dumps({"source": "health_connect", "timezone": TZ, "sequence": 1, "timestamp": "2026-03-21T12:00:00Z",
                           "steps": [{"start": utc("2026-03-20"), "end": utc("2026-03-20", 9), "count": 4000}]}).encode()
        rx.archive(body, "7")   # never tracked: nothing of the kind in it
        rx.cycle_sweep({"7": rx.Store("7")})
        self.assertEqual(rx.Store("7").meta("cycle_clean"), "1", "checked")
        self.assertEqual(said, [], "nothing rewritten: nothing said")
        for n in (1, 2):   # an older version's uploads, archived whole: the first-time check rewrites them
            b = json.dumps(ldc(seq=n)).encode()
            rx.archive(b, "8")
        rx.cycle_sweep({"8": rx.Store("8")})
        self.assertFalse(any("menstru" in a for a in archived("8")))
        sealed_keys({"profiles": [], "cycle": ["9"]})
        store = rx.Store("9")
        for n in (1, 2, 3):
            b = json.dumps(ldc(seq=n)).encode()
            rx.archive(b, "9")
            store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        sealed_keys({"profiles": [], "cycle": [], "cycle_purge": {"9": "token-9"}})   # turned off: a deletion asked
        rx.cycle_sweep({"9": store})
        self.assertFalse(any("menstru" in a for a in archived("9")))
        self.assertEqual(len(said), 2, said)
        for line in said:
            self.assertFalse(re.search(r"\d|first profile", line), f"no slot, no count: {line}")
        self.assertIn("check", said[0], "the first-time check is said as a check")

    def _said(self):
        said = []
        real, rx.log = rx.log, lambda *a: said.append(" ".join(map(str, a)))
        self.addCleanup(setattr, rx, "log", real)
        return said

    def test_a_deletion_that_rewrites_no_upload_says_nothing(self):   # #1543
        """Records in the database, every archived upload already without them: the deletion asked for rewrites none,
        so it says nothing."""
        said = self._said()
        sealed_keys({"profiles": [], "cycle": ["5"]})
        store = rx.Store("5")
        b = json.dumps(ldc()).encode()
        store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())   # folded in, never archived with them
        rx.archive(cycle.keep(b, False), "5")
        self.assertGreater(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0)
        sealed_keys({"profiles": [], "cycle": [], "cycle_purge": {"5": "token-5"}})
        rx.cycle_sweep({"5": store})
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0, "done")
        self.assertEqual(store.meta("cycle_purged"), "token-5")
        self.assertEqual(said, [])

    def test_a_sweeps_skips_and_failures_name_no_profile(self):   # #1543
        """An archived upload it can't read, and a sweep that fails, are said without the slot or the upload's path
        (which holds the slot): the sweep runs for a deletion asked for."""
        said = self._said()
        slot = "98765"
        sealed_keys({"profiles": [], "cycle": [slot]})
        store = rx.Store(slot)
        b = json.dumps(ldc()).encode()
        rx.archive(b, slot)
        store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        junk = os.path.join(rx.slot_dir(slot), "raw", "2026", "03", "21", "120000000000-000000000000.json.gz")
        os.makedirs(os.path.dirname(junk), exist_ok=True)
        with open(junk, "wb") as f:
            f.write(b"not an upload")

        def fails():
            raise OSError(f"fictional failure writing {rx.slot_dir(slot)}")
        store.write_summary = fails
        sealed_keys({"profiles": [], "cycle": [], "cycle_purge": {slot: "token-x"}})
        rx.cycle_sweep({slot: store})
        self.assertTrue(any(line.startswith("skip") for line in said), said)
        self.assertTrue(any(line.startswith("FAILED") for line in said), said)
        for line in said:
            self.assertNotIn(slot, line)
            self.assertNotIn("first profile", line)

    def test_reprocess_remembers_deletions_done(self):
        sealed_keys({"profiles": [], "cycle": [""], "cycle_purge": {"": "token-a"}})
        store = rx.Store("")
        store.cycle_purge("token-a")
        rx.reprocess()
        self.assertEqual(rx.Store("").meta("cycle_purged"), "token-a", "a rebuild doesn't delete again what came after")


OTHER = "some_other_sender"   # (#1966) another sender of the Life Dashboard Protocol (#1701, R4), with a source of its own


def sent(source, seq=1, **extra):
    """ldc() as another sender sends it (None: without a source, as the Android app's)."""
    p = ldc(seq=seq, **extra)
    if source is None:
        p.pop("source")
    else:
        p["source"] = source
    return p


def flow_on(source, day, flow, src, seq=1, uuid=None):
    """A Life Dashboard Protocol upload holding one day's flow."""
    return {"source": source, "timezone": TZ, "sequence": seq, "timestamp": "2026-03-20T12:00:00Z",
            "menstruation_flow": [{"uuid": uuid or f"flow-{source}-{day}", "time": utc(day), "flow": flow, "source": src}]}


class ReceiverAnotherSender(unittest.TestCase):   # (after App, whose start makes the key, as Receiver)
    """(#1966) Cycle records from another Life Dashboard Protocol sender show as that sender's, as #1943's vitals do,
    "Another app: <source>", not as Health Connect's; an iPhone's as Apple Health's, as its vitals are; the Android app's
    as before. The table keeps the sender (the app column: "hc" for the Android app's, as every one sent this way was
    before, the iPhone's own key, else the cleaned source), and on a day two apps sent a record the same one is shown
    as before: a Life Dashboard Protocol sender's over Health Auto Export's, else by its source."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rx-", dir=TMP)
        self.keys = os.path.join(self.dir, "keys.json")
        self.old = rx.DATA, rx.KEYS_FILE
        rx.DATA, rx.KEYS_FILE = self.dir, self.keys
        self.addCleanup(self.restore)
        rx._keys.update(sig=False, doc=None)
        sealed_keys({"profiles": [], "cycle": ["", *map(str, range(1, 20))]})

    def restore(self):
        rx.DATA, rx.KEYS_FILE = self.old
        rx._keys.update(sig=False, doc=None)

    def ingest(self, p, store):
        body = json.dumps(p).encode()
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        return store

    def keys_of(self, store):
        return {a for (a,) in store.db.execute("SELECT DISTINCT app FROM cycle")}

    def test_its_records_are_its_own(self):
        store = self.ingest(sent(OTHER), rx.Store(""))
        recs = cycle.records(store.db)
        self.assertEqual({r["app"] for r in recs}, {f"Another app: {OTHER}"})
        self.assertEqual(self.keys_of(store), {OTHER})
        v = cycle.view(recs)
        self.assertEqual({s["app"] for s in v["spans"]} | {m["app"] for m in v["marks"]}, {f"Another app: {OTHER}"})
        self.assertEqual(cycle.words(v["spans"][0]), ("Period, 5 days", f"Logged as a period in Another app: {OTHER} · flow light, medium, heavy"))
        android = self.ingest(sent("health_connect"), rx.Store("1"))
        theirs = cycle.records(android.db)
        drop = lambda rs: [{k: x for k, x in r.items() if k not in ("app", "via")} for r in rs]
        self.assertEqual(drop(recs), drop(theirs), "the records themselves, as the Android app's")
        self.assertEqual(cycle.app_name(OTHER), rx.app_name(OTHER), "the vitals' words (#1943)")

    def test_the_phones_labels(self):
        stores = {}
        for slot, source, key, name in (("2", "health_connect", "hc", "Health Connect"), ("3", None, "hc", "Health Connect"),
                                        ("4", rx.IOS, rx.IOS, "Apple Health")):
            store = stores[slot] = self.ingest(sent(source), rx.Store(slot))
            self.assertEqual(self.keys_of(store), {key}, source)
            recs = cycle.records(store.db)
            self.assertEqual({r["app"] for r in recs}, {name}, source)
            self.assertEqual(cycle.words(cycle.view(recs)["spans"][0])[1], f"Logged as a period in {name} · flow light, medium, heavy", source)
        android = cycle.records(stores["2"].db)   # the Android app's records exactly as before
        self.assertIn({"kind": "period", "day": "2026-03-02", "end": "2026-03-06", "app": "Health Connect", "source": "Fictional Cycle App"}, android)
        self.assertIn({"kind": "spotting", "day": "2026-03-19", "app": "Health Connect", "source": "Fictional Cycle App"}, android)
        apple = self.ingest(hae(), rx.Store("5"))
        self.assertEqual((self.keys_of(apple), {r["app"] for r in cycle.records(apple.db)}), ({"hae"}, {"Apple Health"}))
        self.assertEqual(cycle.IPHONE, rx.IOS)

    def test_its_source_is_cleaned_and_never_one_of_the_tables_own_keys(self):
        for source, want in (("‮band‬ fictional", "band fictional"), ("x" * 500, "x" * rx.SENDER_MAX), (7, ""), ("", ""),
                             ("hc", ""), ("hae", ""), (" hc ", ""), ("health_auto_export", ""), ("health​kit_ios", ""),
                             (" health_connect ", "")):
            store = rx.Store("6")
            store.db.execute("DELETE FROM cycle")
            store.db.execute("DELETE FROM processed")
            self.ingest(flow_on(source, "2026-03-04", 2, "Fictional Cycle App"), store)
            self.assertEqual(self.keys_of(store), {want}, repr(source))
            self.assertEqual([r["app"] for r in cycle.records(store.db)], [f"Another app: {want}" if want else "Another app"], repr(source))

    def test_a_day_health_auto_export_sent_too_is_still_its(self):
        """As test_view_describes_what_was_recorded: Apple Health's flow (Health Auto Export's) on a day the Life
        Dashboard Protocol sender sent its own, and the same spotting, are shown as that sender's."""
        both = {"name": "menstrual_flow", "data": [{"date": "2026-03-04 00:00:00 -0600", "value": "Light", "source": "Fictional Phone"}]}
        spot = {"name": "intermenstrual_bleeding", "data": [{"date": "2026-03-19 09:00:00 -0600", "source": "A Fictional Phone"}]}
        for slot, source, name in (("7", OTHER, f"Another app: {OTHER}"), ("8", rx.IOS, "Apple Health"), ("9", "health_connect", "Health Connect")):
            store = self.ingest({"data": {"metrics": [both, spot]}}, rx.Store(slot))
            self.ingest(sent(source), store)
            v = cycle.view(cycle.records(store.db))
            march = next(s for s in v["spans"] if s["from"] == "2026-03-02")
            self.assertEqual(march["flow"], [[d, {1: "light", 2: "medium", 3: "heavy"}[f]] for d, f in FLOWS], source)
            self.assertEqual(march["app"], name, source)
            self.assertEqual([(m["app"], m.get("source")) for m in v["marks"] if m["kind"] == "spotting"], [(name, "Fictional Cycle App")], source)

    def test_a_day_two_senders_sent_is_shown_by_its_source_as_before(self):
        """The Android app's and an iPhone's (or another sender's) flow on one day: whichever's source sorts first, as
        when both were kept as Health Connect's."""
        for slot, first in (("10", rx.IOS), ("11", OTHER)):
            store = self.ingest(flow_on("health_connect", "2026-03-04", 3, "B Fictional App"), rx.Store(slot))
            self.ingest(flow_on(first, "2026-03-04", 1, "A Fictional App", seq=2), store)
            span, = cycle.view(cycle.records(store.db))["spans"]
            self.assertEqual((span["flow"], span["source"]), ([["2026-03-04", "light"]], "A Fictional App"), first)
            self.assertEqual(span["app"], cycle.app_name(first))
        for slot, second in (("12", rx.IOS), ("13", OTHER)):
            store = self.ingest(flow_on("health_connect", "2026-03-04", 3, "A Fictional App"), rx.Store(slot))
            self.ingest(flow_on(second, "2026-03-04", 1, "B Fictional App", seq=2), store)
            span, = cycle.view(cycle.records(store.db))["spans"]
            self.assertEqual((span["flow"], span["app"]), ([["2026-03-04", "heavy"]], "Health Connect"), second)

    def test_a_run_from_two_apps_names_both(self):
        store = self.ingest(flow_on("health_connect", "2026-03-02", 2, "Fictional Cycle App"), rx.Store("14"))
        self.ingest(flow_on(OTHER, "2026-03-03", 2, "Fictional Cycle App", seq=2), store)
        span, = cycle.view(cycle.records(store.db))["spans"]
        self.assertEqual(span["app"], f"Health Connect and Another app: {OTHER}")
        self.assertEqual(cycle.words(span)[1], f"From Health Connect and Another app: {OTHER} · flow medium")
        self.ingest({"data": {"metrics": [{"name": "menstrual_flow", "data": [{"date": "2026-03-01 00:00:00 -0600", "value": "Light",
                                                                                "source": "Fictional Phone"}]}]}}, store)
        span, = cycle.view(cycle.records(store.db))["spans"]
        self.assertEqual(span["app"], f"Health Connect, Apple Health and Another app: {OTHER}")
        both = self.ingest(flow_on("health_connect", "2026-03-02", 2, "Fictional Cycle App"), rx.Store("15"))
        self.ingest({"data": {"metrics": [{"name": "menstrual_flow", "data": [{"date": "2026-03-01 00:00:00 -0600", "value": "Light",
                                                                               "source": "Fictional Phone"}]}]}}, both)
        span, = cycle.view(cycle.records(both.db))["spans"]
        self.assertEqual(span["app"], "Health Connect and Apple Health", "as before")

    def test_deleted_by_it(self):
        store = self.ingest(sent(OTHER), rx.Store("16"))
        self.ingest({"source": OTHER, "timezone": TZ, "sequence": 2,
                     "deleted_records": [{"type": "ovulation_test", "uuid": "hc-ovu-1"}]}, store)
        self.assertNotIn("ovulation", [r["kind"] for r in cycle.records(store.db)])
        self.assertIn("mucus", [r["kind"] for r in cycle.records(store.db)])

    # ---- a database from before (#1966): the iPhone's records in it are "hc", the Android app's
    def upload(self, p, store):
        body = json.dumps(p).encode()
        rx.archive(body, store.slot)
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())

    def from_before(self, store):
        """The store as the receiver before #1966 left it, then the receiver's next start: (the store, its log)."""
        store.db.execute("UPDATE cycle SET app='hc' WHERE app != 'hae'")
        store.db.execute("DELETE FROM meta WHERE k='iphone_rows'")
        store.save()
        said, real = [], rx.log
        rx.log = lambda *a: said.append(" ".join(map(str, a)))
        self.addCleanup(setattr, rx, "log", real)
        store = rx.Store(store.slot)
        self.assertEqual(store.catch_up(), 1)
        rx.log = real
        return store, said

    def test_an_iphones_records_from_before_become_its_own(self):
        """So a record it sends again with its uuid (a flow corrected, a period made longer) replaces the one kept; the
        Android app's of the same day aren't touched, and the log doesn't say there are any."""
        period = lambda end, seq: {"source": rx.IOS, "timezone": TZ, "sequence": seq, "timestamp": "2026-03-20T12:00:00Z",
                                   "menstruation_period": [{"uuid": "p1", "start_time": "2026-04-02T06:00:00Z", "end_time": end, "source": "App"}]}
        store = rx.Store("17")
        self.upload(flow_on("health_connect", "2026-03-04", 2, "App", uuid="android-1"), store)
        android = store.db.execute("SELECT * FROM cycle").fetchall()
        self.upload(flow_on(rx.IOS, "2026-03-05", 1, "App", seq=2, uuid="u1"), store)
        self.upload(period("2026-04-04T06:00:00Z", 3), store)
        store, said = self.from_before(store)
        self.assertEqual(store.db.execute("SELECT * FROM cycle WHERE app='hc'").fetchall(), android)
        self.assertEqual({r["app"] for r in cycle.records(store.db) if r["day"] != "2026-03-04"}, {"Apple Health"})
        self.assertEqual(len(said), 1)
        for word in ("cycle", "flow", "period", "17"):   # (#1543) the log is plain
            self.assertNotIn(word, said[0])
        self.upload(flow_on(rx.IOS, "2026-03-05", 3, "App", seq=4, uuid="u1"), store)
        self.upload(period("2026-04-07T06:00:00Z", 5), store)
        spans = cycle.view(cycle.records(store.db))["spans"]
        self.assertEqual([(s["from"], s["to"], s["flow"]) for s in spans],
                         [("2026-03-04", "2026-03-05", [["2026-03-04", "medium"], ["2026-03-05", "heavy"]]), ("2026-04-02", "2026-04-07", [])])

    def test_an_iphones_records_without_a_uuid_become_its_own_too(self):
        """Each kind, kept by its time; the Android app's at the same times from a source of another name stay."""
        def bare(source, src, seq, **extra):
            p = sent(source, seq=seq, **extra)
            for key in cycle.HC:
                for r in p.get(key) or []:
                    r.pop("uuid", None)
                    r["source"] = src
            return p
        store = rx.Store("16")
        self.upload(bare(rx.IOS, "A Fictional Phone", 1), store)
        theirs = store.db.execute("SELECT kind, id, src, day, end_day, v, v2 FROM cycle ORDER BY kind, id").fetchall()
        self.assertEqual({k for k, *_ in theirs}, set(cycle.HC.values()))
        self.assertTrue(all("@" in r[1] for r in theirs), theirs)
        store, _ = self.from_before(store)
        self.assertEqual(self.keys_of(store), {rx.IOS})
        self.assertEqual(store.db.execute("SELECT kind, id, src, day, end_day, v, v2 FROM cycle ORDER BY kind, id").fetchall(), theirs)
        store = rx.Store("15")
        self.upload(bare(rx.IOS, "A Fictional Phone", 1), store)
        self.upload(bare("health_connect", "B Fictional App", 2), store)   # (kept by kind and time alone then: the later one's)
        store.db.execute(f"DELETE FROM cycle WHERE app='{rx.IOS}'")
        android = store.db.execute("SELECT * FROM cycle ORDER BY kind, id").fetchall()
        store, _ = self.from_before(store)
        self.assertEqual(store.db.execute("SELECT * FROM cycle ORDER BY kind, id").fetchall(), android)

    def test_one_sent_again_replaces_it_when_its_first_upload_is_gone(self):
        store = rx.Store("18")
        self.upload(flow_on(rx.IOS, "2026-03-05", 1, "App", uuid="u1"), store)
        self.upload(flow_on("health_connect", "2026-03-07", 1, "App", uuid="android-1"), store)
        os.remove(rx.raw_files("18")[0][1])
        store, _ = self.from_before(store)
        self.assertEqual(self.keys_of(store), {"hc"}, "as it was")
        self.ingest(flow_on(rx.IOS, "2026-03-05", 3, "App", seq=2, uuid="u1"), store)
        self.ingest(flow_on(OTHER, "2026-03-07", 3, "App", seq=3, uuid="android-1"), store)   # passing on the Android phone's
        self.assertEqual(store.db.execute("SELECT app, id, v FROM cycle ORDER BY app").fetchall(),
                         [("hc", "android-1", "light"), (rx.IOS, "u1", "heavy"), (OTHER, "android-1", "heavy")])

    def test_what_was_deleted_doesnt_come_back(self):
        """Cycle tracking turned off and its records deleted, an archived upload that still holds them left by a stop
        half-way: the start adds none, on or off."""
        for on in ([], ["19"]):
            store = rx.Store("19")
            self.upload({**flow_on(rx.IOS, "2026-03-05", 1, "App", uuid="u1"),
                         "blood_glucose": [{"uuid": "g1", "time": "2026-03-05T12:00:00Z", "milligrams_per_deciliter": 100, "source": "App"}]}, store)
            store.db.execute("DELETE FROM cycle")
            store.db.execute("UPDATE glucose SET app='hc'")
            sealed_keys({"profiles": [], "cycle": on})
            store, _ = self.from_before(store)
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM cycle").fetchone()[0], 0, on)
            self.assertEqual(store.db.execute("SELECT app FROM glucose").fetchall(), [(rx.IOS,)], on)
            shutil.rmtree(rx.slot_dir("19"))
            sealed_keys({"profiles": [], "cycle": ["19"]})


ANOTHER_MARK = "4b506da8c430d554"   # another mark than today's


def listed():
    """Health Auto Export's separate lists as its page shows them, written out here: "cycleTracking" and "symptoms",
    beside metrics under its other names for some, and a step count with a cycle's start mark on a row (made up)."""
    return {"cycleTracking": [
        {"start": "2026-03-04 00:00:00 +0000", "end": "2026-03-04 23:59:00 +0000", "name": "Menstrual Flow", "value": "Medium", "isCycleStart": True},
        {"start": "2026-03-05 00:00:00 +0000", "end": "2026-03-05 23:59:00 +0000", "name": "Sexual Activity", "value": "Unspecified"}],
        "symptoms": [{"name": "Headache", "severity": "Mild", "cycleStart": True}, {"name": "Sexual Activity"},
                     {"name": "Persistent Menstrual Bleeding", "severity": "Mild"}],
        "metrics": [{"name": "Infrequent Menstrual Cycle", "data": [{"qty": 1}]}, {"name": "Prolonged Menstrual Period", "data": [{"qty": 1}]},
                    {"name": "menstruation_period", "data": [{"qty": 1}]},
                    {"name": "step_count", "isCycleStart": False, "data": [{"qty": 5, "isCycleStart": True}]}]}


def listed_off():
    return {"symptoms": [{"name": "Headache", "severity": "Mild"}], "metrics": [{"name": "step_count", "data": [{"qty": 5}]}]}


def listed_on():
    d = listed()
    del d["cycleTracking"][1], d["symptoms"][1]
    return d


class SeparateLists(unittest.TestCase):
    """Health Auto Export's "cycleTracking" and "symptoms" lists, beside its metrics."""
    def test_the_lists_are_left_out_under_data_and_at_the_top(self):
        for wrap in (lambda d: {"data": d}, lambda d: d):
            for on, n, want in ((False, 9, listed_off()), (True, 2, listed_on())):
                p = wrap(listed())
                self.assertEqual(cycle.holds(p), True)
                self.assertEqual(p, wrap(listed()), "holds leaves it as it is")
                self.assertEqual(cycle.strip(p, on), n, on)
                self.assertEqual(p, wrap(want), on)
                self.assertEqual(json.dumps(p), json.dumps(wrap(want)), "in the order it came")

    def test_both_forms_of_an_upload_are_stripped_together(self):
        both = {"data": {"metrics": [{"name": "Menstrual Flow"}], "menstruation_flow": [], "Cycle Tracking": {"a": 1}},
                "cycleTracking": "x", "ovulation_test": [], "Sexual-Activity": [], "symptoms": [{"name": "Spotting"}],
                "Deleted Records": [{"type": "Menstruation Flow"}, {"type": "steps"}], "steps": []}
        p = json.loads(json.dumps(both))
        self.assertEqual(cycle.strip(p, False), 8)
        self.assertEqual(p, {"data": {"metrics": []}, "symptoms": [], "Deleted Records": [{"type": "steps"}], "steps": []})
        p = json.loads(json.dumps(both))
        self.assertEqual(cycle.strip(p, True), 1)
        self.assertNotIn("Sexual-Activity", p)
        p = {"cycleTracking": {"name": "sexual activity"}, "data": {"cycle_tracking": [{"name": "SexualActivity"}, {"name": "Spotting"}]}}
        self.assertEqual(cycle.strip(p, True), 2)
        self.assertEqual(p, {"data": {"cycle_tracking": [{"name": "Spotting"}]}})

    def test_metrics_keyed_by_name_are_stripped_by_their_keys(self):
        upload = {"data": {"metrics": {"Menstrual Flow": [], "step_count": {"data": [{"cycleStart": True, "qty": 1}]},
                                       "heart_rate": [{"is_cycle_start": 1}], "Sexual Activity": []}}}
        p = json.loads(json.dumps(upload))
        self.assertEqual(cycle.strip(p, False), 4)
        self.assertEqual(p, {"data": {"metrics": {"step_count": {"data": [{"qty": 1}]}, "heart_rate": [{}]}}})
        p = json.loads(json.dumps(upload))
        self.assertEqual(cycle.strip(p, True), 1)
        self.assertIn("Menstrual Flow", p["data"]["metrics"])

    def test_names_that_only_look_alike_stay(self):
        for name in ("menstrual", "flow", "cycle", "cycling_distance", "HKQuantityTypeIdentifierDistanceCycling", "periods",
                     "spotting_count", "sexual", "activity", "sexual_activity_score", "pregnancies", "ovulation_tests",
                     "basal_energy_burned", "body_temperature", "lactate", "HKCategoryTypeIdentifierMindfulSession"):
            upload = {"data": {"metrics": [{"name": name}], name: []}, name: [{"name": name, "start": "s"}],
                      "symptoms": [{"name": name, "start": 1}], "deleted_records": [{"type": name}]}
            for on in (False, True):
                p = json.loads(json.dumps(upload))
                self.assertEqual((cycle.strip(p, on), p), (0, upload), name)
        body = json.dumps(upload).encode()
        self.assertIs(cycle.keep(body, False), body)

    def test_a_repeated_key_is_written_once(self):
        body = b'{"data":{"symptoms":[{"name":"Spotting"}],"symptoms":[{"name":"Headache"}],"metrics":[]}}'
        for on in (False, True):
            self.assertEqual(json.loads(cycle.keep(body, on)), {"data": {"symptoms": [{"name": "Headache"}], "metrics": []}})
            self.assertNotIn(b"Spotting", cycle.keep(body, on))


class KeyNames(unittest.TestCase):
    def test_long_keys_arent_held(self):
        cycle._plain_kept.cache_clear()
        cycle.strip({"steps": [], "x" * 10000: 1, "symptoms": [{"y" * 10000: 1}]}, False)
        self.assertEqual(cycle._plain_kept.cache_info().currsize, 2)
        self.assertIsNotNone(cycle._plain_kept.cache_info().maxsize)
        self.assertEqual(cycle._plain("Menstrual " * 20 + "Flow"), "menstrual" * 20 + "flow")


class Stopped(BaseException):
    """The process ending at one step: not an Exception, so nothing on the way takes it for a file it can't read."""


class StoredLists(unittest.TestCase):
    """Uploads kept from before, cleaned once at a start."""
    def setUp(self):
        Receiver.setUp(self)
        self.said = []
        real, rx.log = rx.log, lambda *a: self.said.append(" ".join(map(str, a)))
        self.addCleanup(setattr, rx, "log", real)

    tearDown = Receiver.tearDown

    STEPS = {"data": {"metrics": [{"name": "step_count", "data": [{"date": "2026-03-10 09:00:00 -0600", "qty": 40}]}]}}
    JUNK = os.path.join("raw", "2026", "03", "21", "120000000000-000000000000.json.gz")

    def kept_from_before(self, slot, on=False):
        """A slot with another mark, whose uploads hold the lists: marked clean, with one upload with nothing to take
        out, and one file that can't be read."""
        sealed_keys({"profiles": [], "cycle": [slot] if on else []})
        for body in ({"data": listed()}, {"data": {"symptoms": [{"name": "Spotting"}]}}, self.STEPS):
            rx.archive(json.dumps(body).encode(), slot)
        junk = os.path.join(rx.slot_dir(slot), self.JUNK)
        os.makedirs(os.path.dirname(junk), exist_ok=True)
        with open(junk, "wb") as f:
            f.write(b"not an upload")
        store = rx.Store(slot)
        store.meta("cycle_clean", 1)
        store.meta("cycle_left_out", ANOTHER_MARK)
        store.save()

    def files(self, slot):
        """{file in the slot's raw/: its upload, parsed; the unreadable one's bytes}."""
        out = {}
        for _, p in rx.raw_files(slot):
            name = os.path.relpath(p, rx.slot_dir(slot))
            if name == self.JUNK:
                with open(p, "rb") as f:
                    out[name] = f.read()
            else:
                self.assertTrue(crypto.file_is_encrypted(p))
                self.assertEqual(os.stat(p).st_mode & 0o777, 0o600) if os.name == "posix" else None
                out[name] = json.loads(rx.read_raw(p))
        return out

    def start(self, slot):
        store = rx.Store(slot)
        store.catch_up()
        rx.cycle_sweep({slot: store})
        return store

    def cleaned(self, before):
        return {k: {"data": listed_off()} if v == {"data": listed()} else {"data": {"symptoms": []}} if v == {"data": {"symptoms": [{"name": "Spotting"}]}}
                else v for k, v in before.items()}

    def test_uploads_kept_from_before_are_cleaned_once(self):
        self.kept_from_before("3")
        before = self.files("3")
        steps = next(os.path.join(rx.slot_dir("3"), k) for k, v in before.items() if v == self.STEPS)
        untouched = os.stat(steps).st_mtime_ns, os.stat(steps).st_ino
        self.start("3")
        self.assertEqual(self.files("3"), self.cleaned(before), "the same names")
        self.assertEqual((os.stat(steps).st_mtime_ns, os.stat(steps).st_ino), untouched, "nothing removed: not written")
        self.assertEqual(rx.Store("3").meta("cycle_left_out"), cycle.LEFT_OUT)
        skipped = [s for s in self.said if s.startswith("skip")]
        self.assertTrue(any(os.path.basename(self.JUNK) in s for s in skipped), self.said)
        self.assertFalse([s for s in skipped if rx.slot_dir("3") in s or "profiles" in s], "no path")
        stamps = [os.stat(p).st_ino for _, p in rx.raw_files("3")]
        del self.said[:]
        self.start("3")
        self.assertEqual([os.stat(p).st_ino for _, p in rx.raw_files("3")], stamps, "not at each start")
        self.assertFalse([s for s in self.said if "cycle" in s], self.said)

    def test_with_tracking_on_nothing_is_rewritten(self):
        self.kept_from_before("4", on=True)
        before = self.files("4")
        self.start("4")
        self.assertEqual(self.files("4"), before)

    def test_stopped_at_each_step_nothing_else_is_lost_and_the_next_start_finishes(self):
        steps = [(rx, "read_raw"), (crypto, "write_file"), (crypto, "seal"), (os, "fsync"), (os, "replace"), (rx, "forget")]
        k, stopped = 0, True
        while stopped:
            k += 1
            slot = str(100 + k)
            self.kept_from_before(slot)
            before = self.files(slot)
            store = rx.Store(slot)
            store.catch_up()
            reals = [(mod, name, getattr(mod, name)) for mod, name in steps]
            count = [0]

            def stopping(real):
                def step(*a, **kw):
                    count[0] += 1
                    if count[0] == k:
                        raise Stopped()
                    return real(*a, **kw)
                return step
            for mod, name, real in reals:
                setattr(mod, name, stopping(real))
            try:
                rx.cycle_sweep({slot: store})
                stopped = False
            except Stopped:
                pass
            finally:
                for mod, name, real in reals:
                    setattr(mod, name, real)
            after = self.cleaned(before)
            for name, got in self.files(slot).items():
                self.assertIn(got, (before[name], after[name]), f"step {k}: whole, as it was or cleaned")
            self.assertEqual(set(self.files(slot)), set(before), f"step {k}")
            self.start(slot)
            self.assertEqual(self.files(slot), after, f"step {k}")
            self.assertEqual(rx.Store(slot).meta("cycle_left_out"), cycle.LEFT_OUT, f"step {k}")
        self.assertGreater(k, 20, "every step of two rewrites, and of the store's own writes")

    OLD = os.path.join("raw", "2025", "01", "02", "030405000006-abcdefabcdef.json.gz")   # older than any snapshot

    def old_upload(self, slot, sealed=None):
        path = os.path.join(rx.slot_dir(slot), self.OLD)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = gzip.compress(json.dumps({"data": listed()}).encode())
        with open(path, "wb") as f:
            f.write(sealed(body) if sealed else crypto.seal(body))
        return path

    def test_a_file_unreadable_for_a_moment_is_cleaned_at_the_next_start(self):
        for slot, error in (("5", OSError(errno.EIO, "fictional")), ("6", OSError(errno.EMFILE, "fictional")), ("7", MemoryError()),
                            ("8", crypto.KeyError_("fictional: no key now"))):
            self.kept_from_before(slot)
            old = self.old_upload(slot)
            real, known, failed = rx.read_raw, rx._known_key, []

            def once(p):
                if p == old and not failed:
                    failed.append(True)
                    if isinstance(error, crypto.KeyError_):
                        rx._known_key = lambda _: False
                    raise error
                return real(p)
            rx.read_raw = once
            try:
                store = self.start(slot)
                self.assertTrue(failed, error)
                self.assertEqual(json.loads(real(old)), {"data": listed()})
                self.assertIn({"data": listed_off()}, self.files(slot).values(), "the rest is cleaned")
                self.assertNotEqual(rx.Store(slot).meta("cycle_left_out"), cycle.LEFT_OUT, error)
                del self.said[:]
                rx.cycle_sweep({slot: store})
                self.assertEqual((json.loads(real(old)), self.said), ({"data": listed()}, []), "not at each sweep")
                self.start(slot)
            finally:
                rx.read_raw, rx._known_key = real, known
            self.assertEqual(json.loads(real(old)), {"data": listed_off()}, error)
            self.assertEqual(rx.Store(slot).meta("cycle_left_out"), cycle.LEFT_OUT, error)

    def test_a_file_under_a_key_that_isnt_there_is_tried_again(self):
        self.kept_from_before("9")
        other = os.urandom(32)
        old = self.old_upload("9", lambda body: crypto.seal(body, other))
        self.start("9")
        self.assertNotEqual(rx.Store("9").meta("cycle_left_out"), cycle.LEFT_OUT)
        self.old_upload("9")   # the same under the key that is there
        self.start("9")
        self.assertEqual(json.loads(rx.read_raw(old)), {"data": listed_off()})
        self.assertEqual(rx.Store("9").meta("cycle_left_out"), cycle.LEFT_OUT)

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "a folder's mode closes it to its owner on posix, not root")   # weakened: root passes any mode; CI is not root
    def test_a_folder_it_cant_list_is_tried_again(self):
        self.kept_from_before("10")
        old = self.old_upload("10")
        os.chmod(os.path.dirname(old), 0)
        try:
            self.start("10")
        finally:
            os.chmod(os.path.dirname(old), 0o700)
        self.assertNotEqual(rx.Store("10").meta("cycle_left_out"), cycle.LEFT_OUT)
        self.start("10")
        self.assertEqual(json.loads(rx.read_raw(old)), {"data": listed_off()})

    def test_damaged_files_are_passed_over_and_the_mark_recorded(self):
        whole = crypto.seal(gzip.compress(b"{}"))
        for slot, bytes_ in (("11", b"not an upload"), ("12", whole[:-1] + bytes([whole[-1] ^ 1])),
                             ("13", crypto.seal(gzip.compress(b"{}")[:-4])), ("14", crypto.seal(gzip.compress(b"not JSON"))),
                             ("15", crypto.seal(gzip.compress(b"[" * 100000)))):
            self.kept_from_before(slot)
            path = self.old_upload(slot, lambda _: bytes_)
            del self.said[:]
            self.start(slot)
            self.assertEqual(rx.Store(slot).meta("cycle_left_out"), cycle.LEFT_OUT, slot)
            self.assertTrue(any(os.path.basename(path) in x for x in self.said), self.said)

    def test_a_deletion_asked_for_isnt_done_while_a_file_cant_be_read_for_now(self):
        for slot, on in (("17", False), ("18", True)):
            self.kept_from_before(slot)   # (with its damaged file, which doesn't hold it up)
            old = self.old_upload(slot)
            sealed_keys({"profiles": [], "cycle": [slot] if on else [], "cycle_purge": {slot: f"token-{slot}"}})
            real, failing = rx.read_raw, [True]

            def read(p):
                if p == old and failing:
                    raise OSError(errno.EIO, "fictional")
                return real(p)
            rx.read_raw = read
            try:
                del self.said[:]
                store = rx.Store(slot)
                for _ in range(3):
                    rx.cycle_sweep({slot: store})
                    self.assertIsNone(store.meta("cycle_purged"), on)
                waiting = [x for x in self.said if "isn't done" in x]
                self.assertEqual(len(waiting), 1, self.said)
                for x in self.said:
                    self.assertNotIn(os.path.basename(old), x)
                    self.assertNotIn(rx.slot_dir(slot), x)
                self.assertEqual(sum(os.path.basename(self.JUNK) in x for x in self.said), 1, "the damaged one, once")
                failing.clear()
                rx.cycle_sweep({slot: store})
            finally:
                rx.read_raw = real
            self.assertEqual(store.meta("cycle_purged"), f"token-{slot}", on)
            self.assertEqual(json.loads(real(old)), {"data": listed_off()}, on)

    def flow(self, day, seq):
        """A Life Dashboard upload of one day's flow."""
        return json.dumps({"source": "health_connect", "timezone": TZ, "sequence": seq, "timestamp": "2026-03-20T12:00:00Z",
                           "menstruation_flow": [{"uuid": f"flow-{day}", "time": utc(day), "flow": 2, "source": "Fictional Cycle App"}]}).encode()

    def arrives(self, slot, store, day, seq):
        """An upload as the receiver takes it while tracking is on: archived and folded in. Returns its file."""
        body = self.flow(day, seq)
        path = rx._archive(body, slot)[1]
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        store.save()
        return path

    def unreadable_for_now(self, *paths):
        """read_raw failing for those files until the list returned is cleared."""
        real, failing = rx.read_raw, list(paths)

        def read(p):
            if p in failing:
                raise OSError(errno.EIO, "fictional")
            return real(p)
        rx.read_raw = read
        self.addCleanup(setattr, rx, "read_raw", real)
        return failing

    def flows(self, store):
        return [d for d, in store.db.execute("SELECT day FROM cycle WHERE kind='flow' ORDER BY day")]

    def asked(self, slot, token, on=True):
        sealed_keys({"profiles": [], "cycle": [slot] if on else [], "cycle_purge": {slot: token}})

    def waiting_deletion(self, slot):
        """Tracking on, an upload from before the request (with a cycle record) that can't be read for now, and the
        deletion asked for: its first pass run. Returns the store, the file and the list to clear."""
        sealed_keys({"profiles": [], "cycle": [slot]})
        store = rx.Store(slot)
        old = self.arrives(slot, store, "2026-03-02", 1)
        failing = self.unreadable_for_now(old)
        self.asked(slot, "token-1")
        rx.cycle_sweep({slot: store})
        self.assertEqual(self.flows(store), [])
        self.assertIsNone(store.meta("cycle_purged"))
        return store, old, failing

    def check_kept_while_waiting(self, slot, restart):
        store, old, failing = self.waiting_deletion(slot)
        new, days = [], []
        for seq, day in enumerate(("2026-03-08", "2026-03-09", "2026-03-10"), 2):
            new.append(self.arrives(slot, store, day, seq))
            days.append(day)
            if restart:
                store = self.start(slot)
            else:
                rx.cycle_sweep({slot: store})
            self.assertEqual(self.flows(store), days)
            for p, d in zip(new, days):
                self.assertIn(f"flow-{d}".encode(), gzip.decompress(crypto.read_file(p)))
            self.assertIsNone(store.meta("cycle_purged"))
        failing.clear()
        if restart:
            store = self.start(slot)   # (its catch_up reads the file, now readable, before the sweep)
        else:
            rx.cycle_sweep({slot: store})
        self.assertEqual(self.flows(store), days, "what came since stays, what came before doesn't come back")
        self.assertNotIn(b"flow-", rx.read_raw(old))
        for p, d in zip(new, days):
            self.assertIn(f"flow-{d}".encode(), rx.read_raw(p))
        self.assertEqual(store.meta("cycle_purged"), "token-1")
        self.assertIsNone(store.meta("cycle_waiting"))
        self.asked(slot, "token-2")
        rx.cycle_sweep({slot: store})
        self.assertEqual((self.flows(store), store.meta("cycle_purged")), ([], "token-2"), "a new request: everything")
        self.assertFalse([p for p in new if b"flow-" in rx.read_raw(p)])

    def test_what_arrives_after_a_request_stays_while_a_file_cant_be_read(self):
        self.check_kept_while_waiting("19", restart=False)

    def test_what_arrives_after_a_request_stays_over_restarts(self):
        self.check_kept_while_waiting("20", restart=True)

    def test_a_queued_upload_a_deletion_waits_for_folds_in_no_cycle_record(self):
        store, old, failing = self.waiting_deletion("29")
        failing.clear()
        store.db.execute("DELETE FROM processed")
        sealed_keys({"profiles": [{"slot": "29", "secret": "fictional-secret-29"}], "cycle": ["29"], "cycle_purge": {"29": "token-1"}})
        self.assertTrue(rx.fold({"29": store}, ("29", old, "queued")), "folded in")
        self.assertEqual(self.flows(store), [])

    def test_a_rebuild_keeps_what_a_deletion_waits_for(self):
        store, old, failing = self.waiting_deletion("21")
        self.arrives("21", store, "2026-03-08", 2)
        failing.clear()
        rx.reprocess()
        store = self.start("21")
        self.assertEqual(self.flows(store), ["2026-03-08"])
        self.assertNotIn(b"flow-", rx.read_raw(old))
        self.assertEqual(store.meta("cycle_purged"), "token-1")

    def test_a_waited_for_file_that_is_gone_or_damaged_counts_as_done(self):
        for slot in ("22", "23"):
            store, old, failing = self.waiting_deletion(slot)
            failing.clear()
            if slot == "22":
                os.remove(old)
            else:
                with open(old, "wb") as f:
                    f.write(b"not an upload")
            rx.cycle_sweep({slot: store})
            self.assertEqual(store.meta("cycle_purged"), "token-1")

    def test_tracking_off_while_waiting_leaves_nothing(self):
        store, old, failing = self.waiting_deletion("24")
        self.asked("24", "token-off", on=False)
        rx.cycle_sweep({"24": store})
        late = rx._archive(self.flow("2026-03-08", 2), "24")[1]   # checked while on, written after
        store.ingest(json.loads(rx.read_raw(late)), "late")
        rx.cycle_sweep({"24": store})
        self.assertNotIn(b"flow-", rx.read_raw(late), "not left for as long as the other can't be read")
        self.assertIsNone(store.meta("cycle_purged"))
        failing.clear()
        rx.cycle_sweep({"24": store})
        self.assertEqual((self.flows(store), store.meta("cycle_purged")), ([], "token-off"))
        self.assertFalse([p for _, p in rx.raw_files("24") if b"flow-" in rx.read_raw(p)])

    def test_a_file_that_cant_be_rewritten_for_now_is_waited_for_alone(self):
        sealed_keys({"profiles": [], "cycle": ["25"]})
        store = rx.Store("25")
        old = self.arrives("25", store, "2026-03-02", 1)
        self.asked("25", "token-1")
        real, failing = crypto.write_file, [old]

        def write(path, data):
            if path in failing:
                raise OSError(errno.EACCES, "fictional")
            return real(path, data)
        crypto.write_file = write
        try:
            rx.cycle_sweep({"25": store})
            self.arrives("25", store, "2026-03-08", 2)
            rx.cycle_sweep({"25": store})
            self.assertEqual((self.flows(store), store.meta("cycle_purged")), (["2026-03-08"], None))
            failing.clear()
            rx.cycle_sweep({"25": store})
        finally:
            crypto.write_file = real
        self.assertEqual((self.flows(store), store.meta("cycle_purged")), (["2026-03-08"], "token-1"))
        self.assertNotIn(b"flow-", rx.read_raw(old))

    def test_a_set_aside_database_that_cant_be_removed_is_waited_for_alone(self):
        sealed_keys({"profiles": [], "cycle": ["26"]})
        store = rx.Store("26")
        self.arrives("26", store, "2026-03-02", 1)
        aside = os.path.join(rx.slot_dir("26"), "watch.db.unreadable-20260101000000000000")
        os.makedirs(os.path.join(aside, "in-the-way"))   # a folder: os.remove can't
        self.asked("26", "token-1")
        rx.cycle_sweep({"26": store})
        self.arrives("26", store, "2026-03-08", 2)
        rx.cycle_sweep({"26": store})
        self.assertEqual((self.flows(store), store.meta("cycle_purged")), (["2026-03-08"], None))
        shutil.rmtree(aside)
        rx.cycle_sweep({"26": store})
        self.assertEqual((self.flows(store), store.meta("cycle_purged")), (["2026-03-08"], "token-1"))

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "a folder's mode closes it to its owner on posix, not root")   # weakened: root passes any mode; CI is not root
    def test_a_folder_that_cant_be_listed_is_waited_for_and_only_its_older_files(self):
        for slot, unknown in (("27", False), ("28", True)):
            sealed_keys({"profiles": [], "cycle": [slot]})
            store = rx.Store(slot)
            old = self.arrives(slot, store, "2026-03-02", 1)
            day = os.path.dirname(old)
            odd = os.path.join(day, "notes.json.gz")   # a name that doesn't say when
            if unknown:
                shutil.copy(old, odd)
            self.asked(slot, "token-1")
            os.chmod(day, 0)
            try:
                rx.cycle_sweep({slot: store})
                rx.cycle_sweep({slot: store})
                self.assertIsNone(store.meta("cycle_purged"))
            finally:
                os.chmod(day, 0o700)
            new = self.arrives(slot, store, "2026-03-08", 2)
            rx.cycle_sweep({slot: store})
            self.assertEqual(self.flows(store), ["2026-03-08"])
            self.assertNotIn(b"flow-", rx.read_raw(old))
            self.assertIn(b"flow-2026-03-08", rx.read_raw(new))
            self.assertEqual(store.meta("cycle_purged"), None if unknown else "token-1")
            if unknown:
                self.assertIn(b"flow-", rx.read_raw(odd), "left as it is")
                os.remove(odd)
                rx.cycle_sweep({slot: store})
                self.assertEqual((self.flows(store), store.meta("cycle_purged")), (["2026-03-08"], "token-1"))

    def test_temporary_files_a_kill_left_are_removed_at_a_start(self):
        sealed_keys({"profiles": [], "cycle": []})
        day = os.path.join(rx.slot_dir("16"), "raw", "2026", "03", "21")
        os.makedirs(day)
        name = "120000000000-0123456789ab.json.gz"
        gone = [os.path.join(day, name + ".a1b2c3d4e5f6.tmp"), os.path.join(day, name + ".tmp")]
        stay = [os.path.join(day, n) for n in (name, "notes.tmp", name + ".mine.tmp", name + ".a1b2c3d4e5f6.tmp.bak",
                                               "x" + name + ".a1b2c3d4e5f6.tmp")]
        elsewhere = os.path.join(self.dir, "elsewhere")
        os.makedirs(os.path.join(elsewhere, "21"))
        stay += [os.path.join(rx.slot_dir("16"), name + ".a1b2c3d4e5f6.tmp"),   # not in raw/
                 os.path.join(rx.slot_dir("16"), "raw", name + ".a1b2c3d4e5f6.tmp"),   # not in a day's folder
                 os.path.join(elsewhere, name + ".a1b2c3d4e5f6.tmp"), os.path.join(elsewhere, "21", name + ".a1b2c3d4e5f6.tmp")]
        for p in gone + stay:
            with open(p, "wb") as f:
                f.write(b"part of an upload")
        if os.name == "posix":   # links: neither the link nor what it leads to goes
            link = os.path.join(day, name + ".ffffffffffff.tmp")
            os.symlink(stay[-2], link)
            os.symlink(elsewhere, os.path.join(rx.slot_dir("16"), "raw", "2026", "04"))
            stay.append(link)
        rx.start_sweep()
        self.assertEqual([p for p in gone if os.path.lexists(p)], [])
        self.assertEqual([p for p in stay if not os.path.lexists(p)], [])


class Upgrade(unittest.TestCase):
    def test_older_cycle_entries_are_logged_as_settings(self):   # #1546
        """Schema step 62 re-labels the activity entries an older version logged as "cycle": a setting changed, like
        any other, the change sealed in its detail as it was; every other entry stays as it was."""
        from unittest import mock
        path = os.path.join(tempfile.mkdtemp(prefix="upgrade-", dir=TMP), "sanguity.db")
        con = sqlite3.connect(path, isolation_level=None)
        con.row_factory = sqlite3.Row
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:61]):   # weakened: builds a version-61 database to test step 62 on; SCHEMA itself is not what is tested
            dbm.upgrade(con)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 61)
        con.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'robin', 'x', 0)")
        con.execute("INSERT INTO profiles(id, name, created) VALUES(1, 'Robin (fictional)', 0)")
        sealed = {c: f"{crypto.FIELD}fictional-sealed-{c}" for c in ("on", "delete", "off")}   # copied as it is, never opened
        for c in ("on", "delete", "off"):
            con.execute("INSERT INTO activity(at, profile_id, actor_id, actor, action, detail, ip) VALUES(5, 1, 1, 'robin', 'cycle', ?, '127.0.0.1')",
                        (sealed[c],))
        con.execute("INSERT INTO activity(at, profile_id, actor_id, actor, action, detail, ip) VALUES(6, 1, 1, 'robin', 'view', NULL, '127.0.0.1')")
        dbm.upgrade(con)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        got = [(r["action"], r["detail"]) for r in con.execute("SELECT action, detail FROM activity ORDER BY id")]
        self.assertEqual(got, [("settings", sealed["on"]), ("settings", sealed["delete"]), ("settings", sealed["off"]), ("view", None)])
        self.assertEqual(plain_cycle(con), [])
        con.close()


class Leftovers(unittest.TestCase):
    def test_freed_space_keeps_no_bytes(self):   # #1546
        """The app's connections zero what they free (secure_delete), so a re-labelled entry or a deleted setting
        leaves no plain bytes in the file's free space, whatever SQLite's build defaults to."""
        from unittest import mock
        real = sqlite3.connect

        def off_by_default(*a, **k):   # a build whose default is off (this one's may be on)
            con = real(*a, **k)
            con.execute("PRAGMA secure_delete=OFF")
            return con
        with mock.patch.object(dbm.sqlite3, "connect", off_by_default):
            db = dbm.connect()
        try:
            self.assertEqual(db.execute("PRAGMA secure_delete").fetchone()[0], 1)
        finally:
            db.close()

    @unittest.skipUnless(__import__("shutil").which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails; weakened: skips only where node is absent outside CI, CI fails without it
    def test_the_activity_page_tells_cycle_entries_from_other_settings(self):   # #1546
        """A cycle entry, new (its kind sealed) or re-labelled by schema step 62 ({"change"} alone), reads as cycle
        tracking; any other setting's entry never does, one with a "change" of its own (a height typed in on the
        import page, routes_manual.py) included."""
        import subprocess
        entries = [{"kind": "cycle", "change": "on"}, {"change": "delete"}, {"kind": "cycle", "change": "off"},
                   {"setting": "heights", "label": "Height", "change": "add", "typed": True},
                   {"setting": "units", "label": "Units"}, {"section": "labs", "label": "Labs", "reset": True}]
        js = ("const vm = require('vm'), fs = require('fs'); const ctx = vm.createContext({});"
              "vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);"
              "ctx.entries = JSON.parse(process.argv[2]);"
              "console.log(JSON.stringify(vm.runInContext('entries.map(d => describe({action: \"settings\", detail: d}))', ctx)));")
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "activity.js"), json.dumps(entries)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [
            "turned cycle tracking on", "deleted the cycle records kept", "turned cycle tracking off, deleting what was kept",
            "changed the setting “Height”", "changed the setting “Units”", "reset the Labs settings to their defaults"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
