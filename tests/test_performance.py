#!/usr/bin/env python3
"""Big records stay fast (#201): the performance budgets, checked on ten years of fictional records.

The fixture is the demo with --big (demo/generate.py): about 5,000 lab results in 47 tests, 2,000 claims, 1,000
documents (a small PDF each) and ten years of daily watch data, loaded as the setup build into its own temporary data
folder and served by the real backend. On it this measures, and fails when a budget in BUDGETS is missed:

  - the records API (GET /api/profiles/{pid}/data): its size as sent and as nginx compresses it, and how long it takes
    when the records changed since the last request (put together from the database) and when they didn't (kept);
    a lab day's details as the drawer opens it (#217: each record's details come when it's opened, so they aren't in
    the records' size; what they were with them is printed as records_whole_bytes); the watch data's size and time
    likewise
  - an import of a large export through the background job path: the profile's export zip uploaded into an empty
    profile, previewed and saved, and a ten-year Apple Health export.xml the same way
  - a connected source's first pull from the fake SMART on FHIR server (tests/fakefhir) serving a big patient, with
    its preview saved
  - in a headless browser: the records page ready on each tab (from the page's request to the app's
    "sanguity:ready" mark, app.js), each tab's first draw with the period "All", and how many elements each tab has
  - the app's static files (#253): its stylesheets, fonts and SVG icons, in bytes
  - (#328, #1321; ColdLoad) each page's cold load on a slow connection, on the demo profile: Chromium throttled to
    1.6 Mbps down, 750 kbps up and 150 ms, nothing cached, no service worker, the app served as the published image's
    nginx sends it (comment-free copies from tools/slim.py, each page's scripts joined by tools/join.py, gzipped);
    each page's first contentful paint, the Overview's ready mark, its API requests and when its scripts ended before
    that mark (#1321, cold-load 3), what a page is sent before its first paint and (the Overview) before its ready mark,
    the ready mark of a deep link to a tab whose scripts load when it's first opened (#1321, cold-load 2: Labs' charts
    and Costs, report only), and how much of each stylesheet and script it uses
    (python3 tests/test_performance.py ColdLoad runs these alone)

Times are the median of several runs and their budgets leave room for CI's slower machines; sizes and element counts
are exact, so those budgets are tight. docs/performance.md says what each budget is for and what was measured.

  python3 tests/test_performance.py            (PERF_REPORT=path.json also writes the measurements there)
"""
import base64, gzip, json, os, random, re, shutil, socket, statistics, subprocess, sys, tempfile, threading, time, unittest
from datetime import date, datetime, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-perf-test-")
END = "2026-11-15"
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, as before #1096 made them a switch, off by default
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_SERVE_STATIC="1", SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"),
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

# ---------------------------------------------------------------- the budgets (docs/performance.md)
# Sizes and element counts are of the big fixture and exact, so their budgets are close to what they are. Times are in
# seconds (_s) or milliseconds (_ms), the median of RUNS runs, with room for CI's slower machines: about ten times
# what a developer's machine measures (docs/performance.md has those numbers).
BUDGETS = {
    "records_bytes": 2_600_000,         # GET /api/profiles/{pid}/data, the JSON the records page reads (details apart, #217)
    "records_gzip_bytes": 350_000,      # the same as nginx sends it (gzip at nginx's default level, 1)
    "records_cold_s": 2.5,              # .../data right after the records changed: put together from the database
    "records_s": 0.25,                  # .../data again, nothing changed (kept, records.served)
    "details_s": 0.25,                  # GET .../details?ids=: a lab day's results, as the drawer opens it (#217)
    "documents_s": 0.25,                # GET .../documents: the Documents tab's list of 1,000 documents, nothing changed (documents 1)
    "documents_cold_s": 2.5,            # the same right after the records changed: worked out with them, no file read
    "household_cold_s": 2.5,            # GET /api/household right after the records changed (#1669): the big profile's medications put together once
    "household_s": 0.25,                # GET /api/household again, nothing changed (each profile's digest kept)
    "household_news_cold_s": 2.5,       # household_cold_s with news on the big profile too (#1670): its records still put together once
    "household_waiting_s": 3.0,         # GET /api/household with 30 waiting imports on six more profiles to read again (#1671): household.LOOK_SECONDS and one more
    "supply_cold_s": 2.5,               # GET …/medications/supply right after the records changed (#1667, refill 5): put together once, then counted
    "supply_s": 0.5,                    # the same again, nothing changed: the kept records parsed, the watch file read, each count worked out
    "watch_bytes": 1_500_000,           # GET .../watch: ten years of daily watch data, and home readings (#180, #184)
    "watch_s": 0.5,
    "build_load_s": 5,                  # the big build loaded into a profile (the first start, `setup rebuild`)
    "export_s": 6,                      # "Export everything" of the big profile, a zip with its 1,000 documents
    "fhir_export_s": 16,                # the same as FHIR R4 (#205): every record a resource, ten years of daily measures
    "import_s": 10,                     # that zip imported into an empty profile: uploaded, previewed and saved
    "apple_health_s": 10,               # a ten-year Apple Health export.xml (17 MB) imported the same way
    "sync_s": 15,                       # a connected source's first pull of a big patient, its preview saved
    "page_ready_ms": 1500,              # the records page ready, loaded on each tab
    "tab_draw_ms": 1000,                # a tab's first draw with the period "All", the page loaded on another tab
    "tab_elements": 12_000,             # elements in a tab with the period "All" (Body and activity decimated, #292)
    "phone_page_ready_ms": 5000,        # the same at 375 px with the CPU four times slower, like a phone's
    "phone_tab_draw_ms": 3000,
    "pan_frame_ms": 150,                # a frame of dragging a tab's charts with the period "All" (#292): every chart drawn
    "phone_pan_frame_ms": 250,          # again for the moved window, to the frame after; on a phone as above (CI's runner
                                        # is about 2.2 times slower; the heatmap's pixel columns one path a colour, #300)
    "share_page_px": 20_000,            # a share link's page with every section, of any date, at 1400 px (#491)
    "static_bytes": 320_000,           # www/'s stylesheets, fonts and SVG icons as nginx sends them, whatever the records
                                        # (#253; compressed as sent since Redesign 4; 320 KB for 0.2.0's features: the owner's choices)
    # a cold load at 1.6 Mbps (#1321, ColdLoad: first contentful paint and the ready mark): an absolute target, not ten
    # times the dev machine, served as the published image sends it (comment-free copies, tools/slim.py). Where slice 3b
    # doesn't reach the issue's, the median measured here +10%, to the next 100 ms (owner OK 2026-12-21)
    "cold_signin_paint_ms": 600,        # sign-in's and setup's first paint, each (the issue's)
    "cold_paint_ms": 1200,              # every other page's: the Overview, Settings, Sources, Sharing, the guide,
                                        # Household and Help (the issue's, since slice 2b; 776 ms on 3b)
    "cold_ready_ms": 4000,              # the Overview's sanguity:ready (the issue's, owner OK 2026-12-21; was 4,700 in 3b, 5,400 in 3a, 6,700 before; 3,781 ms on slice 4)
    "signin_sent_bytes": 38_000,        # the stylesheets and scripts a page links, as the image sends them (#1321,
    "records_sent_bytes": 489_000,      # StaticBudgets): the larger of sign-in's and setup's, and the records
                                        # page's; the measured +10%, to the next 1,000 (owner OK 2026-12-21: was 71,000 and 780,000; 3b adds early.js)
}
RUNS = 3
PAN_RUNS = 5   # drags of a tab (PAN_JS) after one not counted; its time is the best of their medians (#1601)

from server import atrest, config, crypto, db as dbm, demo, household, jobs, main, profiles as prof, records, security, sync   # noqa: E402
from tests.fakefhir import FakeFHIR   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
USER, PW = "demo", "a long demo passphrase"
MEASURED = {}
BASE = None


def measure(name, value):
    MEASURED[name] = value
    return value


def median_time(f, runs=RUNS):
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        f()
        times.append(time.perf_counter() - t)
    return statistics.median(times)


SLIM_COPIES = None


def slim_copies():
    """{"/js/<name>": bytes, "/css/<name>": bytes, "/<page>.html": bytes, ...}: what the published image serves where it
    isn't www/'s own file, the scripts and stylesheets without their comments and the pages with their scripts joined
    (tools/join.py published), made once; the comment-free copies alone, or {}, on a base commit without either tool."""
    global SLIM_COPIES
    if SLIM_COPIES is not None:
        return SLIM_COPIES
    try:
        from tools import slim
    except ImportError:
        SLIM_COPIES = {}
        return SLIM_COPIES
    try:
        from tools import join
        SLIM_COPIES = {"/" + p: s.encode("utf-8") for p, s in join.published(os.path.join(ROOT, "www")).items()}
        return SLIM_COPIES
    except ImportError:
        pass
    out = {}
    for sub, ext, fn in (("js", ".js", slim.slim_js), ("css", ".css", slim.slim_css)):
        folder = os.path.join(ROOT, "www", sub)
        for name in sorted(os.listdir(folder)):
            if name.endswith(ext):
                with open(os.path.join(folder, name), encoding="utf-8", newline="") as f:
                    out[f"/{sub}/{name}"] = fn(f.read()).encode("utf-8")
    SLIM_COPIES = out
    return SLIM_COPIES


def nginx_level(path):
    """the gzip level nginx.conf sends path at: its location's gzip_comp_level (/css/ and /js/, #1321), else nginx's default, 1"""
    with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
        levels = dict(re.findall(r"^\s*location (/\w+/) \{ gzip_comp_level (\d); \}$", f.read(), re.M))
    return next((int(n) for loc, n in levels.items() if path.startswith(loc)), 1)


class NginxGzip:
    """main.app as the published image's nginx sends it (#1321), for a cold load's requests only (the sg-cold cookie),
    so every other budget measures the app as before: comment-free copies of the scripts and stylesheets (tools/slim.py,
    docker/app.Dockerfile's pages stage), each page's scripts joined (tools/join.py), the types gzip_types names and the
    page itself (text/html, which nginx always compresses), 1 KB and more (gzip_min_length), each at its location's level (nginx_level). The app names a script text/javascript,
    nginx by its mime.types (application/javascript in nginx's own): either in gzip_types counts for both, as #328's
    and #1319's measurements sent the scripts compressed."""
    JS = {"text/javascript", "application/javascript"}

    def __init__(self, app):
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        types = set(re.search(r"^\s*gzip_types\s+([^;]+);", conf, re.M).group(1).split()) | {"text/html"}
        self.app, self.types = app, types | (self.JS if types & self.JS else set())
        self.least = int(re.search(r"^\s*gzip_min_length\s+(\d+);", conf, re.M).group(1))
        self.slim = slim_copies()
        measure("cold_slim", bool(self.slim))

    async def __call__(self, scope, receive, send):
        h = {k.lower(): v for k, v in scope.get("headers") or []} if scope["type"] == "http" else {}
        if b"gzip" not in h.get(b"accept-encoding", b"") or b"sg-cold=1" not in h.get(b"cookie", b""):
            return await self.app(scope, receive, send)   # (lifespan passes through too)
        start, body, path = None, [], "/index.html" if scope["path"] == "/" else scope["path"]
        if path.startswith("/js/joined-") and path in self.slim:   # not in www/: another script's answer, with its contents
            scope = {**scope, "path": "/js/util.js", "raw_path": b"/js/util.js"}

        async def held(msg):
            nonlocal start
            if msg["type"] == "http.response.start":
                start = msg
                return
            body.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            data, hs = b"".join(body), {k.lower(): v for k, v in start["headers"]}
            if start["status"] == 200 and path in self.slim:
                data = self.slim[path]
            mine = {b"content-length", *([b"cache-control"] if path.startswith("/js/joined-") else [])}   # (a joined file's is main.py's own)
            headers = [(k, v) for k, v in start["headers"] if k.lower() not in mine]
            if len(mine) > 1 and start["status"] == 200:
                headers.append((b"cache-control", main.FONT_CACHE.encode()))
            kind = hs.get(b"content-type", b"").split(b";")[0].decode().strip()
            if kind in self.types and len(data) >= self.least and b"content-encoding" not in hs:
                data = gzip.compress(data, nginx_level(path))
                headers += [(b"content-encoding", b"gzip"), (b"vary", b"Accept-Encoding")]
            await send({**start, "headers": headers + [(b"content-length", str(len(data)).encode())]})
            await send({"type": "http.response.body", "body": data})
        await self.app(scope, receive, held)


# ---------------------------------------------------------------- the server, on the big fixture

def setUpModule():
    global BASE, CLIENT, SYNC_PATCH, SERVER
    subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), os.path.join(TMP, "build"), "--end", END, "--big",
                    "--watch", os.path.join(TMP, "watch")], check=True, stdout=subprocess.DEVNULL)
    dbm.init()
    db = dbm.connect()
    atrest.check_key(db)
    atrest.load_pepper(db)
    t = time.perf_counter()
    prof.bootstrap(db)   # the build into profile 1, as at the first start
    measure("build_load_s", time.perf_counter() - t)
    uid = db.execute("INSERT INTO users(username, pw_hash, is_admin, created) VALUES(?, ?, 1, 0)", (USER, security.hash_password(PW))).lastrowid
    db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, 1, 'owner')", (uid,))
    for name in ("Imported (fictional)", "Apple Health (fictional)", "Connected (fictional)"):
        prof.create_profile(db, name, owner_id=uid)
    db.close()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    BASE = f"http://127.0.0.1:{port}"
    os.environ["PUBLIC_ORIGINS"] = BASE   # the return address a connected source signs in back to
    config.CONNECT_ALLOW_HTTP = True      # the fake SMART on FHIR server is plain HTTP on this machine
    SYNC_PATCH = mock.patch.object(sync, "start", lambda: None)   # the pull is started by the test, and timed
    SYNC_PATCH.start()
    import uvicorn
    SERVER = uvicorn.Server(uvicorn.Config(NginxGzip(main.app), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=SERVER.run, daemon=True).start()
    while not SERVER.started:
        time.sleep(0.05)
    import httpx
    CLIENT = httpx.Client(base_url=BASE, timeout=120)
    r = CLIENT.post("/api/login", json={"username": USER, "password": PW}, headers=H)
    assert r.status_code == 200, r.text


def tearDownModule():
    CLIENT.close()
    SERVER.should_exit = True
    SYNC_PATCH.stop()
    width = max(map(len, BUDGETS))
    print("\nmeasured on the big fixture (budget):", file=sys.stderr)
    for k, budget in BUDGETS.items():
        v = MEASURED.get(k)
        shown = "-" if v is None else f"{v:,.2f}" if isinstance(v, float) else f"{v:,}"
        print(f"  {k:<{width}}  {shown:>12}  ({budget:,})", file=sys.stderr)
    for k, v in MEASURED.items():
        if k not in BUDGETS:
            print(f"  {k:<{width}}  {json.dumps(v)}", file=sys.stderr)
    if os.environ.get("PERF_REPORT"):
        with open(os.environ["PERF_REPORT"], "w", encoding="utf-8") as f:
            json.dump(MEASURED, f, indent=1)
    shutil.rmtree(TMP, ignore_errors=True)


def wait_job(pid, jid, timeout=300):
    """The job once done or failed; its preview is confirmed (saved) on the way."""
    end = time.time() + timeout
    while time.time() < end:
        j = CLIENT.get(f"/api/profiles/{pid}/jobs/{jid}").json()
        if j["state"] == "preview":
            r = CLIENT.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", headers=H)
            assert r.status_code == 202, r.text
        elif j["state"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError(f"job {jid} didn't finish: {j}")


def upload(pid, files):
    """An upload of {path: bytes} through the API, as the import page sends one; returns its id."""
    up = CLIENT.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
    for path, data in files.items():
        r = CLIENT.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": path}, content=data,
                       headers={**H, "Content-Type": "application/octet-stream"})
        assert r.status_code == 200, r.text
    r = CLIENT.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H)
    assert r.status_code == 200, r.text
    return up


def count(pid, table):
    db = dbm.connect()
    try:
        return db.execute(f"SELECT COUNT(*) FROM {table} WHERE profile_id=?", (pid,)).fetchone()[0]
    finally:
        db.close()


# ---------------------------------------------------------------- a ten-year Apple Health export, fictional

def apple_health_xml(days=3652, seed=201):
    """export.xml with what a watch and a scale record each day for ten years: steps and heart rate through the day,
    resting heart rate, HRV, a night's sleep in stages, a weight every few days and a workout every few days; and
    (#223) a glucose meter's reading a day, home blood pressure every other day and a temperature once a week."""
    rnd, end = random.Random(seed), date.fromisoformat(END)
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE HealthData [\n<!ELEMENT HealthData (ExportDate,Me,(Record|Workout)*)>\n]>\n'
           '<HealthData locale="en_US">\n <ExportDate value="2026-11-15 09:00:00 -0500"/>\n <Me HKCharacteristicTypeIdentifierBiologicalSex="HKBiologicalSexNotSet"/>\n']

    def rec(kind, unit, value, start, minutes=1):
        s, e = start.strftime("%Y-%m-%d %H:%M:%S -0500"), (start + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S -0500")
        out.append(f' <Record type="HKQuantityTypeIdentifier{kind}" sourceName="Example Watch" unit="{unit}" creationDate="{e}" '
                   f'startDate="{s}" endDate="{e}" value="{value}"/>\n')
    for n in range(days):
        d = datetime.combine(end - timedelta(days=days - n), datetime.min.time())
        for h in (8, 11, 14, 17, 19, 21):
            rec("StepCount", "count", rnd.randint(300, 2500), d + timedelta(hours=h), 30)
            rec("HeartRate", "count/min", rnd.randint(58, 110), d + timedelta(hours=h, minutes=5))
        rec("RestingHeartRate", "count/min", rnd.randint(54, 64), d + timedelta(hours=7))
        rec("HeartRateVariabilitySDNN", "ms", rnd.randint(30, 60), d + timedelta(hours=3))
        night = d - timedelta(hours=1)
        for stage, mins in (("AsleepCore", 240), ("AsleepDeep", 70), ("AsleepREM", 95)):
            s, e = night.strftime("%Y-%m-%d %H:%M:%S -0500"), (night + timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M:%S -0500")
            out.append(f' <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Example Watch" creationDate="{e}" '
                       f'startDate="{s}" endDate="{e}" value="HKCategoryValueSleepAnalysis{stage}"/>\n')
            night += timedelta(minutes=mins)
        rec("BloodGlucose", "mg/dL", rnd.randint(80, 140), d + timedelta(hours=7, minutes=20))   # a meter's, daily (#223)
        if n % 2 == 0:   # home blood pressure every other day, as Apple writes it: the records, and the correlation (#223)
            s = (d + timedelta(hours=7, minutes=30)).strftime("%Y-%m-%d %H:%M:%S -0500")
            sys_, dia = rnd.randint(110, 135), rnd.randint(70, 88)
            parts = [f'<Record type="HKQuantityTypeIdentifierBloodPressure{k}" sourceName="Example Cuff" unit="mmHg" startDate="{s}" endDate="{s}" value="{v}"/>'
                     for k, v in (("Systolic", sys_), ("Diastolic", dia))]
            out.append("".join(f" {p}\n" for p in parts) + f' <Correlation type="HKCorrelationTypeIdentifierBloodPressure" sourceName="Example Cuff" '
                       f'startDate="{s}" endDate="{s}">\n' + "".join(f"  {p}\n" for p in parts) + " </Correlation>\n")
        if n % 7 == 0:
            rec("BodyTemperature", "degF", round(97.8 + rnd.uniform(0, 1.2), 1), d + timedelta(hours=7, minutes=40))   # (#223)
        if n % 3 == 0:
            rec("BodyMass", "lb", round(178 + rnd.uniform(-2, 2), 1), d + timedelta(hours=7, minutes=10))
            s, e = (d + timedelta(hours=18)).strftime("%Y-%m-%d %H:%M:%S -0500"), (d + timedelta(hours=18, minutes=40)).strftime("%Y-%m-%d %H:%M:%S -0500")
            out.append(f' <Workout workoutActivityType="HKWorkoutActivityTypeWalking" duration="40" durationUnit="min" sourceName="Example Watch" '
                       f'creationDate="{e}" startDate="{s}" endDate="{e}"/>\n')
    out.append("</HealthData>\n")
    return "".join(out).encode()


# ---------------------------------------------------------------- a big patient on the fake FHIR server, fictional

LOINC = [("718-7", "Hemoglobin", "g/dL", 13.5, 17.5), ("777-3", "Platelets", "10*3/uL", 150, 400), ("6690-2", "WBC", "10*3/uL", 4, 11),
         ("2160-0", "Creatinine", "mg/dL", 0.7, 1.3), ("2345-7", "Glucose", "mg/dL", 70, 99), ("2951-2", "Sodium", "mmol/L", 136, 145),
         ("2823-3", "Potassium", "mmol/L", 3.5, 5.1), ("1742-6", "ALT", "U/L", 7, 56), ("1920-8", "AST", "U/L", 10, 40),
         ("2093-3", "Cholesterol", "mg/dL", 125, 200)]


def big_patient(fake, seed=201):
    """Ten years of a fictional patient's records added to pat-1: 5,000 lab results on 500 days, each day's in a
    report, 500 visits, 1,000 claims and 200 documents with a small PDF each."""
    rnd, end = random.Random(seed), date.fromisoformat(END)
    for n in range(500):
        day = end - timedelta(days=3650 - n * 7)
        t = f"{day.isoformat()}T08:{rnd.randint(10, 59)}:00-05:00"
        obs = []
        for code, name, unit, lo, hi in LOINC:
            v = round(rnd.uniform(lo * 0.9, hi * 1.05), 1)
            obs.append(fake.add({"resourceType": "Observation", "status": "final",
                                 "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
                                 "code": {"coding": [{"system": "http://loinc.org", "code": code, "display": name}], "text": name},
                                 "effectiveDateTime": t, "valueQuantity": {"value": v, "unit": unit},
                                 "referenceRange": [{"low": {"value": lo, "unit": unit}, "high": {"value": hi, "unit": unit}}]}, patient="pat-1"))
        fake.add({"resourceType": "DiagnosticReport", "status": "final", "category": [{"coding": [{"code": "LAB"}]}],
                  "code": {"text": "ROUTINE PANEL"}, "effectiveDateTime": t, "result": [{"reference": f"Observation/{o['id']}"} for o in obs]},
                 patient="pat-1")
        fake.add({"resourceType": "Encounter", "status": "finished", "class": {"code": "AMB"}, "type": [{"text": "Office visit"}],
                  "period": {"start": t, "end": t}, "reasonCode": [{"text": "Routine check-up"}]}, patient="pat-1")
        for k in range(2):
            billed = round(rnd.uniform(90, 480), 2)
            fake.add({"resourceType": "ExplanationOfBenefit", "status": "active", "use": "claim", "outcome": "complete",
                      "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "professional"}]},
                      "created": f"{day.isoformat()}T00:00:00Z", "billablePeriod": {"start": day.isoformat(), "end": day.isoformat()},
                      "insurer": {"display": "Example Health Plan (fictional)"}, "provider": {"display": "Lakeside Family Medicine (fictional)"},
                      "item": [{"sequence": 1, "productOrService": {"text": ["Office visit", "Laboratory tests"][k]}, "servicedDate": day.isoformat(),
                                "adjudication": [{"category": {"coding": [{"code": "submitted"}]}, "amount": {"value": billed, "currency": "USD"}},
                                                 {"category": {"coding": [{"code": "benefit"}]}, "amount": {"value": round(billed * 0.6, 2), "currency": "USD"}}]}],
                      "total": [{"category": {"coding": [{"code": "submitted"}]}, "amount": {"value": billed, "currency": "USD"}}]}, patient="pat-1")
        if n % 5 == 0:
            pdf = b"%PDF-1.4\n% fictional document " + str(n).encode() + b"\n%%EOF\n"
            b = fake.add({"resourceType": "Binary", "contentType": "application/pdf", "data": base64.b64encode(pdf).decode()})
            fake._owner[("Binary", b["id"])] = "pat-1"
            fake.add({"resourceType": "DocumentReference", "status": "current", "type": {"text": "Visit summary"}, "date": t,
                      "content": [{"attachment": {"contentType": "application/pdf", "url": f"Binary/{b['id']}", "title": "Visit summary"}}]},
                     patient="pat-1")


# ---------------------------------------------------------------- the server's budgets

class ServerBudgets(unittest.TestCase):
    def assertBudget(self, name, value):
        measure(name, value)
        self.assertLessEqual(value, BUDGETS[name], f"{name} is over its budget (docs/performance.md): {value:,} > {BUDGETS[name]:,}")

    def test_build_load(self):
        self.assertGreater(count(1, "events"), 5000, "the big fixture was loaded")
        self.assertBudget("build_load_s", MEASURED["build_load_s"])

    def test_records_api(self):
        def cold():
            records.forget()   # as after an import or an edit (records_rev changes)
            r = CLIENT.get("/api/profiles/1/data")
            self.assertEqual(r.status_code, 200)
        self.assertBudget("records_cold_s", median_time(cold))
        body = CLIENT.get("/api/profiles/1/data").content
        self.assertBudget("records_s", median_time(lambda: CLIENT.get("/api/profiles/1/data")))
        self.assertBudget("records_bytes", len(body))
        self.assertBudget("records_gzip_bytes", len(gzip.compress(body, 1)))
        d = json.loads(body)
        measure("records_parts_bytes", {k: len(json.dumps(v, separators=(",", ":"), ensure_ascii=False).encode()) for k, v in d.items()
                                        if isinstance(v, (list, dict))})
        self.assertGreaterEqual(sum(s["n"] for s in d["labs"]), 5000)
        self.assertEqual(len(d["costs"]), 2000)
        self.assertGreaterEqual(sum(e["k"] == "document" for e in d["events"]), 1000)
        # #217: each record's details come when it's opened; what the page read before, with all of them
        db = dbm.connect()
        try:
            whole = records.served(db, 1)
        finally:
            db.close()
        measure("records_whole_bytes", len(whole))
        measure("records_whole_gzip_bytes", len(gzip.compress(whole, 1)))
        day = next(e for e in d["events"] if e["k"] == "lab" and len(d["details"].get(str(e["id"]), {}).get("ids", [])) > 5)
        url = f"/api/profiles/1/details?ids={','.join(map(str, d['details'][str(day['id'])]['ids']))}"
        got = CLIENT.get(url)
        self.assertEqual(got.status_code, 200)
        self.assertTrue(all(x["type"] == "result" and x["rows"] for x in got.json()["details"].values()))
        self.assertBudget("details_s", median_time(lambda: CLIENT.get(url)))
        measure("details_lab_day_bytes", len(got.content))
        # documents 1 (#1399): the Documents tab's list, from the records kept and the documents rows; no file is read
        def docs_cold():
            records.forget()
            self.assertEqual(CLIENT.get("/api/profiles/1/documents").status_code, 200)
        self.assertBudget("documents_cold_s", median_time(docs_cold))
        listed = CLIENT.get("/api/profiles/1/documents")
        self.assertGreaterEqual(len(listed.json()["docs"]), 1000)
        self.assertBudget("documents_s", median_time(lambda: CLIENT.get("/api/profiles/1/documents")))
        measure("documents_bytes", len(listed.content))

    def test_links_cost(self):
        """(documents 3b, #1766) Each document's links are worked out with the records: 1,000 documents, each held by
        two records (its own and a visit's), with 5,000 of a person's rows (linked and unlinked) between them, listed
        within the Documents list's own budgets, cold and kept."""
        from server import crypto, doccat, documents
        db = dbm.connect()
        pid = prof.create_profile(db, "Links (fictional)")
        try:
            t = "2026-10-14T09:00:00"
            events, details, docs = [], {}, []
            for i in range(1000):
                doc = f"perfLinks{i:05d}aaaaaa"
                docs.append(doc)
                events += [{"id": 2 * i + 1, "t": t, "k": "document", "title": f"Scan {i}", "key": f"fhir:DocumentReference/perf-{i}"},
                           {"id": 2 * i + 2, "t": t, "k": "visit", "title": f"Visit {i}", "key": f"fhir:Encounter/perf-{i}"}]
                details[str(2 * i + 1)] = details[str(2 * i + 2)] = {"type": "file", "url": f"api/profiles/{pid}/documents/{doc}"}
            with dbm.transaction(db):
                iid = records.store(db, pid, {"events": events, "details": details, "labs": [], "costs": []}, "upload", fmt="fhir")
                path = crypto.enc(os.path.join(TMP, "no-such-file.pdf"))
                db.executemany("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES(?, ?, ?, 'pdf', ?)",
                               [(d, pid, path, iid) for d in docs])
                doc_hashes = records.key_hashes(db, [f"fhir:DocumentReference/perf-{i}" for i in range(1000)])
                rows = []
                for i in range(1000):
                    key = f"fhir:DocumentReference/perf-{i}"
                    refs = [("unlinked", {"type": "event", "key": f"fhir:Encounter/perf-{i}"}),   # the visit's made link hidden
                            ("linked", {"type": "event", "key": f"fhir:Encounter/perf-{(i + 1) % 1000}"}),
                            *(("linked", {"type": "followup", "id": n}) for n in (1, 2, 3))]
                    rows += [(pid, doc_hashes[key], doccat.rec_hash(db, ref), records._enc({"doc": key, "rec": ref}), state, 0)
                             for state, ref in refs]
                db.executemany("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, ?, ?, ?, ?, ?)", rows)
                records._bump(db, pid)
            self.assertEqual(count(pid, "doc_links"), 5000)

            def cold():
                records.forget(pid)
                return documents.listing(db, pid)
            listed = cold()["docs"]
            self.assertEqual(len(listed), 1000)
            one = next(d for d in listed if d["doc"] == docs[0])
            self.assertEqual([(x["type"], x.get("from"), x.get("gone")) for x in one["links"]],
                             [("event", "import", None), ("event", None, None)] + [("followup", None, True)] * 3)
            took = measure("documents_links_cold_s", median_time(cold))
            self.assertLessEqual(took, BUDGETS["documents_cold_s"], f"the listing with links is over its budget: {took:,} s")
            kept = measure("documents_links_s", median_time(lambda: documents.listing(db, pid)))
            self.assertLessEqual(kept, BUDGETS["documents_s"], f"the kept listing with links is over its budget: {kept:,} s")
        finally:
            prof.delete_profile(db, pid)
            records.forget(pid)
            db.close()

    def test_household_api(self):
        """(#1669) Household with the big profile and three others: after a change to the big profile (records.forget(1)
        drops its digest too, so its medications are put together again; the others' are kept, as a change to one
        profile leaves them) and again with nothing changed. Only the big profile is forgotten: run after
        test_export_and_import (unittest's order), profile 2 is a copy of it, schedule lines and all, and forgetting
        every profile timed both put together, twice what household_cold_s names (2.1 to 2.7 s on CI's slower runners)."""
        CLIENT.get("/api/household")   # not counted: every profile's digest kept first, whichever tests ran before this

        def cold():
            records.forget(1)   # as after an import or an edit of the big profile (its records_rev changes)
            r = CLIENT.get("/api/household")
            self.assertEqual(r.status_code, 200)
            return r
        self.assertBudget("household_cold_s", median_time(cold))
        self.assertBudget("household_s", median_time(lambda: CLIENT.get("/api/household")))
        got = CLIENT.get("/api/household").json()
        self.assertEqual(len(got["profiles"]), 4)
        big = next(p for p in got["profiles"] if p["id"] == 1)
        self.assertTrue(big["doses"], "the demo's schedule gives today's doses")

    def test_household_api_with_news(self):
        """(#1670) The same right after the records changed, the big profile with something new too: its records put
        together once for its doses and for what's flagged in the new import, as without news (they were put together
        twice). The import, from no one's account, and the account's marker go after it: every other budget is of the
        big fixture alone."""
        t = f"{END}T08:00:00"
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username=?", (USER,)).fetchone()[0]
        try:
            with dbm.transaction(db):
                before = records.imports(db, 1)
                db.execute("INSERT INTO news_seen(user_id, profile_id, import_id, at) VALUES(?, 1, ?, 1)", (uid, max(before)))
                records.store(db, 1, {"events": [{"id": 1, "t": t, "k": "lab", "title": "Lab results"}], "details": {}, "costs": [],
                                      "labs": [{"name": "Fictional ferritin", "unit": "ng/mL", "panel": "", "n": 1, "txt": [],
                                                "pts": [[t, 9, 15, 150, "L", "9"]]}]}, "sync")

            def cold():
                records.forget(1)
                return CLIENT.get("/api/household").json()
            cold()   # not counted: the others' digests kept first
            self.assertBudget("household_news_cold_s", median_time(cold))
            big = next(p for p in cold()["profiles"] if p["id"] == 1)
            self.assertTrue(big["doses"], "the demo's schedule gives today's doses")
            self.assertEqual(big["news"], {"imports": 1, "results_flagged": 1})
        finally:
            with dbm.transaction(db):
                records.drop(db, 1, [i for i in records.imports(db, 1) if i not in before])
                db.execute("DELETE FROM news_seen WHERE user_id=? AND profile_id=1", (uid,))
            records.forget(1)
            db.close()

    def test_household_api_with_waiting_imports(self):
        """(#1671) Six more profiles with five waiting imports each, every one read before the records changed (as after a
        lab name matched on any profile: jobs._stamp): Household reads them again for household.LOOK_SECONDS at most,
        the rest left for the next load. The profiles go after it."""
        db, pids = dbm.connect(), []
        uid = db.execute("SELECT id FROM users WHERE username=?", (USER,)).fetchone()[0]
        whole = json.loads(CLIENT.get("/api/profiles/1/data").content)
        data = {"events": whole["events"], "details": {}, "costs": [], "labs": whole["labs"]}
        try:
            for n in range(6):
                pids.append(pid := prof.create_profile(db, f"Waiting {n} (fictional)", owner_id=uid))
                with dbm.transaction(db):
                    records.store(db, pid, data, "dataset")
                labs, unit = jobs._plans(db, pid, "sanguity", data)
                sealed = jobs._sealed("sanguity", data, None, [], labs, unit, {}).encode()
                for _ in range(5):
                    with dbm.transaction(db):
                        up = db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(?, 0, 'ready')", (pid,)).lastrowid
                        jid = db.execute("INSERT INTO jobs(profile_id, upload_id, state, importer, summary, created) VALUES(?, ?, 'preview', 'sanguity', ?, 0)",
                                         (pid, up, crypto.enc(json.dumps({"new": True, "stamp": "before"})))).lastrowid
                    os.makedirs(os.path.dirname(jobs.preview_path(pid, jid)), exist_ok=True)
                    crypto.write_file(jobs.preview_path(pid, jid), sealed)
            # not counted: each profile's records put together and kept, no waiting import read again
            with mock.patch.object(household, "LOOK_SECONDS", 0):   # weakened: only so that the load timed is the one that reads them
                CLIENT.get("/api/household")
            t = time.perf_counter()
            got = CLIENT.get("/api/household").json()
            self.assertBudget("household_waiting_s", time.perf_counter() - t)
            self.assertEqual([p["look"] for p in got["profiles"] if p["id"] in pids], [5] * 6)
            measure("household_waiting_left", sum(json.loads(crypto.dec(r[0]))["stamp"] == "before" for r in db.execute(
                "SELECT summary FROM jobs WHERE state='preview' AND profile_id IN (SELECT value FROM json_each(?))", (json.dumps(pids),))))
        finally:
            for pid in pids:
                prof.delete_profile(db, pid)
                records.forget(pid)
            db.close()

    def test_supply_api(self):
        """(#1667, refill 5) GET …/medications/supply, which the Overview asks for once Today's doses is drawn, after its
        records: right after the records changed (put together once, then each current medication counted) and again
        with nothing changed (the kept records parsed and counted: nothing put together, counted)."""
        url = "/api/profiles/1/medications/supply"

        def cold():
            records.forget(1)   # as after an import or an edit of the big profile (its records_rev changes)
            r = CLIENT.get(url)
            self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertBudget("supply_cold_s", median_time(cold))
        self.assertEqual(CLIENT.get("/api/profiles/1/data").status_code, 200)   # (the records kept, as the page's own GET leaves them)
        made, real = [], records._assemble

        def counted(*a, **k):
            made.append(1)
            return real(*a, **k)
        with mock.patch.object(records, "_assemble", counted):   # weakened: only counted, it runs as it is
            self.assertBudget("supply_s", median_time(lambda: CLIENT.get(url)))
        self.assertEqual(made, [], "the count read after the page's records put nothing together")
        got = CLIENT.get(url)
        measure("supply_bytes", len(got.content))
        self.assertGreaterEqual(len(got.json()["estimates"]), 3, "the big profile's current medications")

    def test_watch_api(self):
        body = CLIENT.get("/api/profiles/1/watch").content
        self.assertBudget("watch_bytes", len(body))
        self.assertBudget("watch_s", median_time(lambda: CLIENT.get("/api/profiles/1/watch")))
        self.assertGreaterEqual(len(json.loads(body)["metrics"][0]["pts"]), 3400, "ten years of days")

    def test_export_and_import(self):
        t = time.perf_counter()
        r = CLIENT.get("/api/profiles/1/export")
        self.assertBudget("export_s", time.perf_counter() - t)
        self.assertEqual(r.status_code, 200)
        measure("export_zip_bytes", len(r.content))
        t = time.perf_counter()
        f = CLIENT.get("/api/profiles/1/export?format=fhir")   # #205
        self.assertBudget("fhir_export_s", time.perf_counter() - t)
        self.assertEqual(f.status_code, 200)
        measure("fhir_export_zip_bytes", len(f.content))
        t = time.perf_counter()
        up = upload(2, {"export.zip": r.content})
        jid = CLIENT.post(f"/api/profiles/2/uploads/{up}/import", headers=H).json()["id"]
        j = wait_job(2, jid)
        self.assertBudget("import_s", time.perf_counter() - t)
        self.assertEqual((j["state"], j["importer"]), ("done", "sanguity"), j)
        self.assertEqual(count(2, "events"), count(1, "events"))
        self.assertEqual(count(2, "documents"), count(1, "documents"))

    def test_apple_health_import(self):
        xml = apple_health_xml()
        measure("apple_health_xml_bytes", len(xml))
        t = time.perf_counter()
        up = upload(3, {"apple_health_export/export.xml": xml})
        jid = CLIENT.post(f"/api/profiles/3/uploads/{up}/import", headers=H).json()["id"]
        j = wait_job(3, jid)
        self.assertBudget("apple_health_s", time.perf_counter() - t)
        self.assertEqual((j["state"], j["importer"]), ("done", "apple-health"), j)
        self.assertGreaterEqual(j["counts"]["watch_days"], 3600)

    def test_sync_pull(self):
        with FakeFHIR(patients=["robin-example"], max_count=1000) as fake:
            big_patient(fake)
            cid = f"perf-{fake.port}"
            fake.register_client(cid, [BASE + "/connect/return"])
            r = CLIENT.post("/api/connect/sources", headers=H, json={"name": "Fake portal (fictional)", "vendor": "epic",
                                                                       "issuer": fake.fhir_base, "client_id": cid, "auth": "public"})
            self.assertEqual(r.status_code, 201, r.text)
            sid = r.json()["id"]
            self.assertTrue(CLIENT.post(f"/api/connect/sources/{sid}/test", headers=H).json()["ok"])
            url = CLIENT.post("/api/profiles/4/connect/start", json={"source": sid}, headers=H).json()["url"]
            back = fake.authorize(url, patient="pat-1")
            r = CLIENT.post("/api/connect/return", headers=H, json={"code": back.code, "state": back.state})
            self.assertEqual(r.status_code, 200, r.text)
            conn = r.json()["connection"]
            t = time.perf_counter()
            db = dbm.connect()
            try:
                res = sync.pull(db, conn)
            finally:
                db.close()
            self.assertTrue(res["ok"], res)
            j = wait_job(4, res["job"])
            self.assertBudget("sync_s", time.perf_counter() - t)
            self.assertEqual(j["state"], "done", j)
            measure("sync_requests", len(fake.requests))
        self.assertGreaterEqual(count(4, "results"), 5000)


# ---------------------------------------------------------------- the static files' budget (#253)

class StaticBudgets(unittest.TestCase):
    def test_static_bytes(self):
        """the stylesheets, fonts and SVG icons in www/, as nginx sends them: what the redesign adds to the app's own
        files. Stylesheets and icons go compressed (gzip_types in nginx.conf, level 1, files of 1 KB and more), fonts as
        they are (woff2 is compressed already), so a comment costs next to nothing and a rule what it really adds. A page
        fetches its stylesheets and Inter's Latin file; the other fonts only when a page has a character or a title in
        them, and the service worker keeps them all"""
        def sizes(sub, ext, packed):
            folder, out = os.path.join(ROOT, "www", sub), {}
            for n in sorted(os.listdir(folder)):
                if n.endswith(ext):
                    with open(os.path.join(folder, n), "rb") as f:
                        b = f.read()
                    out[n] = len(gzip.compress(b, 1)) if packed and len(b) >= 1024 else len(b)
            return out
        parts = {"css": sizes("css", ".css", True), "fonts": sizes("fonts", ".woff2", False), "icons": sizes("icons", ".svg", True)}
        self.assertTrue(parts["css"] and parts["fonts"], parts)
        measure("static_parts_bytes", {k: sum(v.values()) for k, v in parts.items()})
        raw = sum(os.path.getsize(os.path.join(ROOT, "www", "css", n)) for n in parts["css"])
        measure("static_css_raw_bytes", raw)   # the stylesheets on disk, comments and all
        slim = slim_copies()
        slim_css = {n: (len(gzip.compress(slim[f"/css/{n}"], 1)) if len(slim[f"/css/{n}"]) >= 1024 else len(slim[f"/css/{n}"]))
                    for n in parts["css"]} if slim else parts["css"]
        measure("static_slim_bytes", sum(slim_css.values()) + sum(parts["fonts"].values()) + sum(parts["icons"].values()))
        total = measure("static_bytes", sum(sum(v.values()) for v in parts.values()))
        self.assertLessEqual(total, BUDGETS["static_bytes"],
                             f"static_bytes is over its budget (docs/performance.md): {total:,} > {BUDGETS['static_bytes']:,} {parts}")

    def test_what_a_page_sends_first(self):
        """(#1321) what each page's markup links, its stylesheets and scripts, as the published image's nginx sends
        them (comment-free, each page's scripts joined: tools/join.py; gzip at nginx_level's level at 1 KB or more): all of it arrives before the page
        is ready, the stylesheets before it paints. Sign-in's (the larger of sign-in's and setup's) and the records
        page's have budgets: the smallest and the largest. sent_source_bytes_by_page keeps the checkout's sizes."""
        slim = slim_copies()
        sent, source = {}, {}
        for page in sorted(os.listdir(os.path.join(ROOT, "www"))):
            if not page.endswith(".html"):
                continue
            with open(os.path.join(ROOT, "www", page), encoding="utf-8") as f:
                html = f.read()
            linked = lambda html: [re.sub(r"^(\.\./)+", "", path)   # (connect-return.html: ../, one deeper)   # noqa: E731
                                   for path in re.findall(r'<link rel="stylesheet" href="([^"]+)"', html) + re.findall(r'<script src="([^"]+)"', html)]
            total = raw_total = 0
            for rel in linked(html):
                with open(os.path.join(ROOT, "www", rel), "rb") as f:
                    b = f.read()
                raw_total += len(gzip.compress(b, 1)) if len(b) >= 1024 else len(b)
            for rel in linked(slim.get("/" + page, html.encode()).decode()):
                if (sb := slim.get("/" + rel)) is None:
                    with open(os.path.join(ROOT, "www", rel), "rb") as f:
                        sb = f.read()
                total += len(gzip.compress(sb, nginx_level("/" + rel))) if len(sb) >= 1024 else len(sb)
            sent[page[:-5]] = total
            source[page[:-5]] = raw_total
        measure("sent_bytes_by_page", sent)
        measure("sent_source_bytes_by_page", source)
        got = {"signin_sent_bytes": measure("signin_sent_bytes", max(sent["login"], sent["setup"])),
               "records_sent_bytes": measure("records_sent_bytes", sent["index"])}
        self.assertEqual({k: f"{v:,} > {BUDGETS[k]:,}" for k, v in got.items() if v > BUDGETS[k]}, {},
                         "over budget (docs/performance.md)")


# ---------------------------------------------------------------- the page's budgets, in a headless browser

READY_JS = "() => { const m = performance.getEntriesByName('sanguity:ready')[0]; return m ? m.startTime : null; }"
# (#1321, cold-load 2) every tab's scripts in (app.js tabsAllIn): the records page loads Labs', Body's and Costs' after its
# ready mark, so a measurement that opens a tab next waits for them too; true on a commit without the loader
ALL_IN_JS = "() => typeof tabsAllIn === 'undefined' || tabsAllIn"
# a tab's first draw: from choosing it to the frame after (style, layout and paint included), and how many elements
# the tab has then (each tab's own; tabs not shown keep theirs, as they were last drawn)
DRAW_JS = """async t => { const [tab, view] = t.split("-");
  const s = performance.now(); switchTab(tab, view || "chart", true);
  // (documents 1) the Documents tab asks for its list as it's first drawn: its draw is to its rows
  if (tab === "documents") while (!document.querySelector("#docList .doc-row, #view-documents .empty-state")) await new Promise(r => setTimeout(r, 5));
  await new Promise(r => requestAnimationFrame(() => setTimeout(r)));
  return [performance.now() - s, document.getElementById("view-" + tab).getElementsByTagName("*").length]; }"""
TABS = ("overview", "health", "medications", "timeline", "documents", "labs", "labs-heatmap", "labs-latest", "costs")   # Medications since #275, Labs' Latest #993, Documents (documents 1); owner OK 2026-12-25 (the glossary in Help, not a tab)
# every card of Body and activity's with Chart | Table, shown as a table (#460): each its latest 200 rows, Show more for
# the rest; {all: every card's choice is Table, more: the Show more buttons}
H_TABLES = ["#h-body", "#h-heart", "#h-bp", "#h-glucose", "#h-temp", "#h-oxygen", "#h-resp", "#h-sleep", "#h-activity", "#h-zones", "#h-vo2", "#h-growth"]
H_TABLES_JS = """() => { const segs = [...document.querySelectorAll('#view-health .view-seg')];
  return {all: segs.length > 0 && segs.every(s => s.querySelector('[aria-pressed=true]').textContent === 'Table'), more: document.querySelectorAll('#view-health .h-more').length}; }"""
# Body and activity's sections on the ten years, each with its cards (#276)
SECTIONS = [["hs-body", ["h-body"]], ["hs-vitals", ["h-heart", "h-bp", "h-glucose", "h-temp", "h-oxygen"]], ["hs-sleep", ["h-sleep"]], ["hs-activity", ["h-activity"]]]
# the Timeline's Events list with the period "All" (#277): its first page, then Show more until every event it lists is
# drawn, each press timed to the frame after; {want: the events it lists, first: rows drawn at first, rows: drawn at the
# end, presses, ms: the slowest press, focused: the first new row has focus, elements: the tab's with everything shown}
TL_ALL_JS = """async () => { const frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r)));
  switchTab("timeline", "timeline"); await frame();
  const rows = () => document.querySelectorAll("#list .tl-row[data-id]").length, want = tlListed().length, first = rows(), times = [];
  for (let b; (b = document.getElementById("tlMore"));) { const s = performance.now(); b.click(); await frame(); times.push(performance.now() - s); }
  return {want, first, rows: rows(), presses: times.length, ms: Math.round(Math.max(0, ...times)), focused: !times.length || document.activeElement.matches("#list .tl-row"),
    elements: document.getElementById("view-timeline").getElementsByTagName("*").length}; }"""
# a drag across a tab's charts with the period "All" (#292): pointer events as the mouse sends them, 8 px a frame, left
# then back; each frame timed from the move to the frame after it (panZoom draws every chart again in it), the median.
# The Timeline's lanes too, and the overview strip's window with them (#631)
PAN_TABS = ("health", "labs", "labs-heatmap", "timeline")
PAN_JS = """async t => { const [tab, view] = t.split("-"), frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r)));
  switchTab(tab, tab === "timeline" ? "timeline" : view === "heatmap" ? "heatmap" : "chart", true); await frame(); await frame();
  const svg = document.querySelector(tab === "health" ? "#view-health svg.ck" : tab === "timeline" ? "#tl" : view === "heatmap" ? "#hm" : "#charts .chart svg");
  svg.scrollIntoView({block: "center"}); await frame();
  const r = svg.getBoundingClientRect(), y = r.top + r.height / 2, times = [];
  const at = (type, x) => svg.dispatchEvent(new PointerEvent(type, {bubbles: true, pointerId: 7, pointerType: "mouse", button: 0, buttons: 1, isPrimary: true, clientX: x, clientY: y}));
  let x = r.left + r.width / 2; at("pointerdown", x);
  for (let i = 0; i < 24; i++) { x += i < 12 ? -8 : 8; const s = performance.now(); at("pointermove", x); await frame(); times.push(performance.now() - s); }
  at("pointerup", x); await new Promise(r => setTimeout(r, 400)); applyPreset("all"); await frame();   // after it springs back (#382)
  return Math.round(times.sort((p, q) => p - q)[12]); }"""


def browser_check_js(*names):
    """what browser_check.py keeps at its top level (GRID654_JS, NAV659_JS…), read from that file: the ten years are
    checked as it checks the demo"""
    import ast
    with open(os.path.join(ROOT, "tests", "browser_check.py"), encoding="utf-8") as f:
        got = {n.targets[0].id: n.value.value for n in ast.parse(f.read()).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in names}
    return [got[n] for n in names]


def records_page(browser, errors, tab):
    """a page of the big profile's records at 1400 px, signed in and ready, on tab; its script errors into errors"""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/login.html")
    page.fill("#u", USER)
    page.fill("#p", PW)
    page.click("#b")
    page.wait_for_url(lambda u: "login" not in u)
    page.goto(f"{BASE}/index.html?profile=1#{tab}")
    page.wait_for_function(READY_JS, timeout=60000)
    page.wait_for_function(ALL_IN_JS, timeout=60000)
    return page


FRAMES_JS = "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"


# ---------------------------------------------------------------- a cold load on a slow connection (#328, #1321)
# Each page loaded as a first visit over a slow connection: nothing cached, no service worker, Chromium's throttling at
# #328's values (literal CDP numbers, not a DevTools preset), the app compressed as nginx sends it (NginxGzip, through
# the sg-cold cookie), a fresh context at 1400 px each time; one load not counted, then the median of the runs.
COLD_NET = {"offline": False, "latency": 150, "downloadThroughput": 1_600_000 / 8, "uploadThroughput": 750_000 / 8}   # #328's: 1.6 Mbps, 750 kbps, 150 ms
COLD_RUNS, COLD_SOME = 5, 3   # #328's pages and setup five times; the others three
SETUP_NEEDED = '{"needed": true, "records": false, "password_min": 12}'   # setup.html as a new install has it (setup.js :11-13), else it goes to sign-in
# (name, address, signed in, runs, waits for sanguity:ready); {pid}: the demo profile; a page whose file isn't there is left out (an older commit)
COLD_PAGES = (("sign-in", "login.html", False, COLD_RUNS, False), ("setup", "setup.html", False, COLD_RUNS, False),
              ("overview", "index.html?profile={pid}#overview", True, COLD_RUNS, True), ("settings", "settings.html?profile={pid}", True, COLD_RUNS, False),
              ("sources", "sources.html?profile={pid}", True, COLD_SOME, False), ("sharing", "sharing.html?profile={pid}", True, COLD_SOME, False),
              ("guide", "guide.html?profile={pid}", True, COLD_SOME, False), ("household", "household.html", True, COLD_SOME, False),
              ("help", "help.html", True, COLD_SOME, False))
COLD_KINDS = ("html", "css", "js", "font", "api", "other")
COLD_JS = r"""() => { const paint = Object.fromEntries(performance.getEntriesByType('paint').map(p => [p.name, p.startTime]));
  const fcp = paint['first-contentful-paint'] ?? null, mark = performance.getEntriesByName('sanguity:ready')[0], nav = performance.getEntriesByType('navigation')[0];
  const kind = r => /\/api\//.test(r.name) ? 'api' : /\.css(\?|$)/.test(r.name) ? 'css' : /\.js(\?|$)/.test(r.name) ? 'js' : /\.woff2(\?|$)/.test(r.name) ? 'font' : 'other';
  const sent = {html: nav ? nav.encodedBodySize : 0}, first = {html: sent.html}, readySent = mark ? {html: sent.html} : {};
  for (const r of performance.getEntriesByType('resource')) { const k = kind(r); sent[k] = (sent[k] || 0) + r.encodedBodySize;
    if (fcp != null && r.responseEnd <= fcp) first[k] = (first[k] || 0) + r.encodedBodySize;
    if (mark && r.responseEnd <= mark.startTime) readySent[k] = (readySent[k] || 0) + r.encodedBodySize; }
  const api = performance.getEntriesByType('resource').filter(r => /\/api\//.test(r.name))
    .map(r => [r.name.split('/api/')[1].split('?')[0].replace(/^profiles\/\d+\//, 'profiles/{pid}/'), Math.round(r.startTime), Math.round(r.responseEnd)])
    .sort((a, b) => a[1] - b[1]);
  const jsBefore = mark ? performance.getEntriesByType('resource').filter(r => /\/js\//.test(r.name) && r.responseEnd <= mark.startTime) : [];
  const scriptsEnd = jsBefore.length ? Math.round(Math.max(...jsBefore.map(r => r.responseEnd))) : null;
  return {fp: paint['first-paint'] ?? null, fcp, ready: mark ? mark.startTime : null, load: nav ? nav.loadEventStart || null : null, sent, first,
    ready_sent: readySent, api, scripts_end: scriptsEnd, all: typeof tabsAllIn === 'undefined' || tabsAllIn}; }"""


def cold_pages(pid):
    """COLD_PAGES' rows whose page is in www/ (an older commit has fewer), the demo profile's id in each address"""
    return [(name, path.format(pid=pid), *rest) for name, path, *rest in COLD_PAGES
            if os.path.isfile(os.path.join(ROOT, "www", re.split(r"[?#]", path)[0]))]


def cold_context(browser, path, cookies, errors):
    """a page at 1400 px in a context of its own: nothing kept from another, no service worker; setup.html as a new
    install has it; its script errors into errors"""
    ctx = browser.new_context(viewport={"width": 1400, "height": 900}, service_workers="block")
    if cookies:
        ctx.add_cookies(cookies)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"{path}: {e}"))
    if path.startswith("setup.html"):
        page.route("**/api/setup", lambda r: r.fulfill(content_type="application/json", body=SETUP_NEEDED))
    return ctx, page


def cold_load(browser, path, cookies, ready, errors):
    """one load of path at 1400 px in a context of its own: nothing cached, no service worker, #328's connection, the
    app compressed as nginx sends it (the sg-cold cookie); COLD_JS's answer once it has painted (and is ready, with
    every tab's scripts in: #1321, so sent counts the ones loaded after the ready mark too)"""
    ctx, page = cold_context(browser, path, [{"name": "sg-cold", "value": "1", "url": BASE}, *cookies], errors)
    try:
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
        cdp.send("Network.emulateNetworkConditions", COLD_NET)
        page.goto(f"{BASE}/{path}", wait_until="load", timeout=120000)
        got = None
        for _ in range(1200):   # (the real CSP: no wait_for_function)
            got = page.evaluate(COLD_JS)
            if got["fcp"] is not None and (got["ready"] is not None and got["all"] or not ready):
                return got
            time.sleep(0.05)
        raise AssertionError(f"{path}: no first paint{' or ready mark' if ready else ''} a minute after load: {got}")
    finally:
        ctx.close()


def page_use(browser, path, cookies, ready, errors):
    """what one load of path uses of its stylesheets and scripts, unthrottled, in a context of its own, tracked from
    before it starts to its ready mark (ready) or its load: {sheet: [bytes of the rules used, bytes]} (CSS rule usage)
    and {script: [characters run, characters]} (V8's precise coverage, each function's ranges applied in their order,
    the outer first, so a block not run inside a function run counts as not run)"""
    ctx, page = cold_context(browser, path, cookies, errors)
    try:
        cdp, sheets = ctx.new_cdp_session(page), {}
        cdp.on("CSS.styleSheetAdded", lambda e: sheets.__setitem__(e["header"]["styleSheetId"], e["header"]))
        for method, params in (("DOM.enable", {}), ("CSS.enable", {}), ("CSS.startRuleUsageTracking", {}), ("Profiler.enable", {}),
                               ("Profiler.startPreciseCoverage", {"callCount": False, "detailed": True})):
            cdp.send(method, params)
        page.goto(f"{BASE}/{path}", wait_until="load", timeout=120000)
        for _ in range(1200 if ready else 0):
            if page.evaluate(READY_JS) is not None:
                break
            time.sleep(0.05)
        rules = cdp.send("CSS.stopRuleUsageTracking")["ruleUsage"]
        scripts = cdp.send("Profiler.takePreciseCoverage")["result"]
    finally:
        ctx.close()
    css = {}
    for sid, h in sheets.items():
        if "/css/" not in h.get("sourceURL", ""):
            continue
        used = sorted((r["startOffset"], r["endOffset"]) for r in rules if r["styleSheetId"] == sid and r["used"])
        # (an @layer or @media block a used rule is in is reported as used whole: only the rules with none inside count)
        inner = [(a, b) for a, b in used if not any(a <= c and d <= b and (c, d) != (a, b) for c, d in used)]
        css[h["sourceURL"].split("?")[0].rsplit("/", 1)[-1]] = [sum(b - a for a, b in inner), h["length"]]
    js = {}
    for s in scripts:
        url = s["url"].split("?")[0]
        if "/js/" not in url:
            continue
        name = url.rsplit("/", 1)[-1]
        with open(os.path.join(ROOT, "www", "js", name), encoding="utf-8") as f:
            n = len(f.read().encode("utf-16-le")) // 2   # (V8's offsets count UTF-16 units)
        counts = bytearray(n)
        for fn in s["functions"]:
            for r in fn["ranges"]:
                counts[r["startOffset"]:r["endOffset"]] = (b"\1" if r["count"] else b"\0") * (min(r["endOffset"], n) - r["startOffset"])
        js[name] = [sum(counts), n]
    return css, js


def page_times(viewport, throttle=1):
    """{tab: median ms to the page ready, loaded on that tab}, {tab: median ms of its first draw with the period
    "All"}, {tab: its elements}, {tab: the best of PAN_RUNS drags' median frame (PAN_JS, #292, #1601)}, any script or console errors, what Costs' out-of-pocket list shows before and
    after Show all N (#1304), Body and activity's sections with their cards (#276), the Timeline's list shown whole
    (TL_ALL_JS, #277), and Body and activity with every card on Table (H_TABLES_JS, #460: its draw and elements are
    the tab's "health, every table"). throttle: Chromium's CPU slowdown (4: a phone)."""
    from playwright.sync_api import sync_playwright
    errors, ready_ms, draw_ms, elements = [], {}, {}, {}
    with sync_playwright() as p:
        browser = p.chromium.launch()

        def signed_in():   # a page in a context of its own, signed in, with the CPU as slow as asked
            page = browser.new_page(viewport=viewport)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.goto(BASE + "/login.html")
            page.fill("#u", USER)
            page.fill("#p", PW)
            page.click("#b")
            page.wait_for_url(lambda u: "login" not in u)
            page.context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": throttle})
            return page
        page = signed_in()

        def ready():   # the ready mark's time, once every tab's scripts are in too (ALL_IN_JS, #1321)
            for _ in range(1200):
                v = page.evaluate(READY_JS)
                if v is not None and page.evaluate(ALL_IN_JS):
                    return v
                time.sleep(0.05)
            raise AssertionError(f"the records page wasn't ready within a minute: {page.url} {page.inner_text('body')[:300]!r}")
        for tab in TABS:   # the page loaded on each tab, as a link or a reload would; profile 1 is the big one
            runs = []
            for n in range(RUNS):
                page.goto(f"{BASE}/index.html?profile=1&run={n}#{'labs-chart' if tab == 'labs' else tab}")   # (#labs on a phone opens Latest, #997)
                runs.append(ready())
            ready_ms[tab] = round(statistics.median(runs))
        page.evaluate("() => applyPreset('all')")   # the most there is to draw, ten years; kept for the loads below
        for tab in TABS:   # the first time the tab is drawn since the page loaded on another (what it works out once is in that)
            runs = []
            for n in range(RUNS):
                page.goto(f"{BASE}/index.html?profile=1&draw={n}#{'timeline' if tab == 'overview' else 'overview'}")
                ready()
                ms, elements[tab] = page.evaluate(DRAW_JS, tab)
                runs.append(ms)
            if tab == "health":
                sections = page.evaluate("() => [...document.querySelectorAll('#view-health .h-sec')].map(s => [s.id, [...s.querySelectorAll('.card')].map(c => c.id)])")
            draw_ms[tab] = round(statistics.median(runs))
        # Costs lists the first 25 out-of-pocket amounts (the page is still on it): Show all N adds the rest, the first
        # of them focused (#1304). They're in its Payments and bills view (#278)
        page.evaluate("() => { costState.view = 'paid'; renderCosts(); }")
        rows = "() => document.querySelectorAll('#paidTable tbody tr').length"
        more = page.locator("#paidTable > button.btn")
        paged = [page.evaluate(rows), more.inner_text()]
        want = page.evaluate("() => paidRows().length")
        more.click()
        paged += [page.evaluate(rows) == want, page.evaluate("() => document.querySelector('#paidTable tbody tr:nth-child(26)').contains(document.activeElement)")]   # its button (#202)
        tl_all = page.evaluate(TL_ALL_JS)
        runs = []
        for n in range(RUNS):   # Body and activity again, every card on Table (#460)
            page.goto(f"{BASE}/index.html?profile=1&tables={n}#overview")
            ready()
            page.evaluate("ks => { for (const k of ks) state.tables.add(k); }", H_TABLES)
            ms, elements["health, every table"] = page.evaluate(DRAW_JS, "health")
            runs.append(ms)
        draw_ms["health, every table"] = round(statistics.median(runs))
        tables = page.evaluate(H_TABLES_JS)
        pan_ms = {}
        page.close()   # the drags in a page of their own: this one has been through every tab, and kept their memory
        page = signed_in()
        page.goto(f"{BASE}/index.html?profile=1&pan=1#overview")
        ready()
        page.evaluate("() => applyPreset('all')")
        for tab in PAN_TABS:   # one drag first, not counted: the first pays for compiling and layout caches; then the
            page.evaluate(PAN_JS, tab)   # best of PAN_RUNS medians, as a slower page raises all of them (#1601)
            pan_ms[tab] = min(page.evaluate(PAN_JS, tab) for _ in range(PAN_RUNS))
        browser.close()
    return ready_ms, draw_ms, elements, errors, paged, sections, tl_all, tables, pan_ms


class ColdLoad(unittest.TestCase):
    """each page's cold load on a slow connection (#328, #1321), on the demo profile: the records a new install first
    shows (server/demo.py add, the normal encrypted import), as the dev server #328 measured had. It's added here and
    removed after, before ServerBudgets counts the profiles (unittest runs the classes in their names' order)"""
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username=?", (USER,)).fetchone()[0]
            cls.pid = demo.add(db, uid)
            # taken away after the class, and also when the sign-in below fails (tearDownClass doesn't run then), so the
            # next class never finds a profile more
            cls.addClassCleanup(cls.forget_demo, cls.pid)
        finally:
            db.close()
        with sync_playwright() as p:   # signed in once, unthrottled, through the sign-in page, as records_page is
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(BASE + "/login.html")
            page.fill("#u", USER)
            page.fill("#p", PW)
            page.click("#b")
            page.wait_for_url(lambda u: "login" not in u)
            cls.cookies = [c for c in page.context.cookies() if c["name"] == "sg_session"]
            browser.close()

    @staticmethod
    def forget_demo(pid):
        db = dbm.connect()
        try:
            demo.remove(db)
        finally:
            db.close()
        records.forget(pid)

    def test_a_cold_load_of_each_page(self):
        """each page loaded cold (cold_load): its first paint and first contentful paint, the Overview's ready mark,
        its load event, and what it was sent by kind, all of it and what had arrived by its first contentful paint
        (the run of the median first contentful paint's), and, for the Overview, what had arrived by its ready mark (that
        run's too: #1321, cold-load 2, what the ready waited for). Every page paints, the Overview is ready, no script
        fails, and each is within its budget (#1321: sign-in's and setup's first paint, every other page's, the
        Overview's ready)"""
        from playwright.sync_api import sync_playwright
        got, errors = {k: {} for k in ("fcp", "fp", "ready", "load", "sent", "first", "ready_sent", "api", "scripts_end")}, []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for name, path, signed, runs, ready in cold_pages(self.pid):
                cookies = self.cookies if signed else []
                cold_load(browser, path, cookies, ready, errors)   # not counted: then the server has the records kept, as a running install has
                loads = sorted((cold_load(browser, path, cookies, ready, errors) for _ in range(runs)), key=lambda g: g["fcp"])
                for k in ("fcp", "fp", "load") + (("ready",) if ready else ()):
                    got[k][name] = round(statistics.median(g[k] for g in loads))
                mid = loads[len(loads) // 2]
                got["sent"][name] = {k: mid["sent"].get(k, 0) for k in COLD_KINDS}
                got["first"][name] = {k: mid["first"].get(k, 0) for k in COLD_KINDS}
                if ready:
                    got["ready_sent"][name] = {k: mid["ready_sent"].get(k, 0) for k in COLD_KINDS}
                    got["api"][name] = mid["api"]
                    got["scripts_end"][name] = mid["scripts_end"]
            browser.close()
        for k, v in got.items():
            measure({"fcp": "cold_fcp_ms", "fp": "cold_fp_ms", "ready": "cold_ready_ms", "load": "cold_load_ms",
                     "sent": "cold_sent", "first": "cold_before_paint", "ready_sent": "cold_before_ready",
                     "api": "cold_api", "scripts_end": "cold_scripts_end_ms"}[k] + "_by_page", v)
        self.assertEqual(errors, [])
        self.assertIn("overview", got["ready"])
        paths = {a[0] for a in got["api"]["overview"]}
        self.assertTrue({"me", "profiles/{pid}/data"} <= paths, got["api"]["overview"])
        over, auth = {}, ("sign-in", "setup")   # (#1321) the budgets, as PageBudgets.check holds a tab's
        for name, values in (("cold_signin_paint_ms", {k: v for k, v in got["fcp"].items() if k in auth}),
                             ("cold_paint_ms", {k: v for k, v in got["fcp"].items() if k not in auth}),
                             ("cold_ready_ms", got["ready"])):
            measure(name + "_by_page", values)
            measure(name, max(values.values()))
            over.update({f"{name} on {k}": f"{v:,} > {BUDGETS[name]:,}" for k, v in values.items() if v > BUDGETS[name]})
        self.assertEqual(over, {}, "over budget (docs/performance.md)")

    def test_a_deep_link_to_a_tab(self):
        """(report only, #1321, cold-load 2) the records page loaded cold on a tab whose scripts load when it's first
        opened, Labs' charts and Costs: one load not counted, then COLD_SOME, the median of their ready marks. Every
        run reaches the ready mark, with no script error"""
        from playwright.sync_api import sync_playwright
        got, errors = {}, []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for tab in ("labs-chart", "costs"):
                path = f"index.html?profile={self.pid}#{tab}"
                cold_load(browser, path, self.cookies, True, errors)   # not counted, as in test_a_cold_load_of_each_page
                loads = [cold_load(browser, path, self.cookies, True, errors) for _ in range(COLD_SOME)]
                self.assertTrue(all(g["ready"] is not None for g in loads), (tab, loads))
                got[tab] = round(statistics.median(g["ready"] for g in loads))
            browser.close()
        measure("cold_deep_ready_ms", got)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(got), ["costs", "labs-chart"])

    def test_what_each_page_uses(self):
        """(report only: what's left to cut, for a later slice of #1321) how much of each stylesheet and script a page
        uses as it loads (page_use): the rules it matched, the code it ran"""
        from playwright.sync_api import sync_playwright
        css, js, errors = {}, {}, []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for name, path, signed, _, ready in cold_pages(self.pid):
                sheets, scripts = page_use(browser, path, self.cookies if signed else [], ready, errors)
                css[name] = {k: f"{u / 1000:.1f} / {t / 1000:.1f} KB" for k, (u, t) in sheets.items()}
                used, total = sum(u for u, _ in scripts.values()), sum(t for _, t in scripts.values())
                js[name] = f"{used / 1000:.1f} / {total / 1000:.1f} KB, raw ({len(scripts)} scripts)"
            browser.close()
        measure("cold_css_used_by_page", css)
        measure("cold_js_used_by_page", js)
        self.assertEqual(errors, [])
        self.assertTrue(all(css.values()) and all(js) and "overview" in css, [css, js])

    def test_the_proxy_sends_as_nginx_does(self):
        """(#1321) a cold load's requests (the sg-cold cookie) come compressed as nginx.conf sends them: stylesheets,
        scripts and the page gzipped, a font and a file under 1 KB as they are, and scripts and stylesheets without
        their comments (tools/slim.py, as the published image serves them); without the cookie, as before"""
        import httpx

        def get(path, cold=True):
            h = {"Accept-Encoding": "gzip", **({"Cookie": "sg-cold=1"} if cold else {})}
            r = httpx.get(BASE + path, headers=h)
            self.assertEqual(r.status_code, 200, path)
            return r

        def enc(path, cold=True):
            return get(path, cold).headers.get("content-encoding")
        self.assertEqual([enc("/css/app.css"), enc("/js/util.js"), enc("/login.html"), enc("/fonts/inter-v4.001-latin.woff2"),
                          enc("/icons/icon.svg"), enc("/css/app.css", cold=False)], ["gzip", "gzip", "gzip", None, None, None])
        from tools import slim
        for path, fn in (("/js/util.js", slim.slim_js), ("/css/app.css", slim.slim_css)):
            with open(os.path.join(ROOT, "www", path.lstrip("/")), encoding="utf-8", newline="") as f:
                src = f.read()
            self.assertEqual(get(path, cold=True).content, fn(src).encode("utf-8"), path)
            self.assertEqual(get(path, cold=False).content, src.encode("utf-8"), path)


class PageBudgets(unittest.TestCase):
    def check(self, prefix, by_tab):
        over = {}
        for name, values in by_tab.items():
            measure(prefix + name + "_by_tab", values)
            measure(prefix + name, max(values.values()))
            over.update({f"{prefix + name} on {t}": f"{v:,} > {BUDGETS[prefix + name]:,}" for t, v in values.items() if v > BUDGETS[prefix + name]})
        self.assertEqual(over, {}, "over budget (docs/performance.md)")

    def check_timeline(self, tl_all, prefix):
        """ten years on the Timeline (#277): the list draws a page at first and, with Show more, every event it lists,
        the first new row focused each time; each press is within the tab draw budget (check, with the tabs)"""
        measure(prefix + "timeline_list", tl_all)
        self.assertTrue(tl_all["presses"] > 0 and tl_all["first"] < tl_all["want"], tl_all)
        self.assertEqual([tl_all["rows"], tl_all["focused"]], [tl_all["want"], True], tl_all)

    def test_desktop(self):
        ready_ms, draw_ms, elements, errors, paged, sections, tl_all, tables, pan_ms = page_times({"width": 1400, "height": 900})
        self.assertEqual(errors, [])
        self.assertEqual([paged[0], paged[1].startswith("Show all "), *paged[2:]], [25, True, True, True], paged)
        self.assertEqual(sections, SECTIONS, "Body and activity's sections (#276)")
        self.assertTrue(tables["all"] and tables["more"] > 0, f"Body and activity, every card on Table, paged (#460): {tables}")
        self.check_timeline(tl_all, "")
        self.check("", {"page_ready_ms": ready_ms, "tab_draw_ms": {**draw_ms, "timeline, Show more": tl_all["ms"]}, "tab_elements": elements, "pan_frame_ms": pan_ms})

    def test_phone(self):   # 375 px wide, with the CPU four times slower
        ready_ms, draw_ms, _, errors, _, _, tl_all, _, pan_ms = page_times({"width": 375, "height": 800}, throttle=4)
        self.assertEqual(errors, [])
        self.check_timeline(tl_all, "phone_")
        self.check("phone_", {"page_ready_ms": ready_ms, "tab_draw_ms": {**draw_ms, "timeline, Show more": tl_all["ms"]}, "pan_frame_ms": pan_ms})

    def test_event_track(self):
        """Labs' event track over the charts (#294) on the ten years, with the period "All", procedures and imaging and the
        medications on: at 1400, 375 and 320 px every event on it once and in no chart, named or counted under a "+N",
        no name on another, past the plot or with a leader through it (browser_check.py's TRACK_JS, read from that file:
        it checks the demo the same way)"""
        import ast
        from playwright.sync_api import sync_playwright
        with open(os.path.join(ROOT, "tests", "browser_check.py"), encoding="utf-8") as f:
            track_js = next(n.value.value for n in ast.parse(f.read()).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TRACK_JS")
        got, errors = {}, []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE + "/login.html")
            page.fill("#u", USER)
            page.fill("#p", PW)
            page.click("#b")
            page.wait_for_url(lambda u: "login" not in u)
            page.goto(f"{BASE}/index.html?profile=1#labs-chart")   # (its charts: Labs opens on Latest, #1160)
            page.wait_for_function(READY_JS, timeout=60000)
            page.wait_for_function(ALL_IN_JS, timeout=60000)
            page.evaluate("() => { applyPreset('all'); state.marks = true; medsOnTrends = true; renderAll(); }")
            for width in (1400, 375, 320):
                page.set_viewport_size({"width": width, "height": 900 if width > 400 else 800})
                page.evaluate("() => renderCharts()")
                page.wait_for_timeout(500)
                got[width] = page.evaluate(track_js)
            browser.close()
        measure("event_track", {w: {k: v for k, v in t.items() if k != "problems"} for w, t in got.items()})
        self.assertEqual(errors, [])
        for width, t in got.items():
            self.assertTrue(t["items"] > 0 and t["layers"] > 0 and t["inCharts"] == 0 and t["rows"] <= 3 and not t["problems"], (width, t))

    def test_value_axes(self):
        """every chart's value axis on the ten years (#654): each gridline's label its number as it is, never rounded to
        another ("92.5%" and "$2.5K", not "93%" and "$3K"), no axis saying one number twice; Body and activity at 30 days,
        6 months and All, Costs' two charts in every period, the claims by month and by year, Labs' with every lab
        (browser_check.py's GRID654_JS and AXIS654_JS: it checks the demo the same way)"""
        from playwright.sync_api import sync_playwright
        grid_js, axis_js = browser_check_js("GRID654_JS", "AXIS654_JS")
        errors, bad, lines = [], [], {}

        def read(where, sel):
            page.evaluate(FRAMES_JS)
            page.wait_for_timeout(200)
            got = page.evaluate(axis_js, sel)
            bad.extend(f"{where}: {x}" for x in got["problems"])
            lines[where.split(" ")[0]] = lines.get(where.split(" ")[0], 0) + got["lines"]
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = records_page(browser, errors, "health")
            page.evaluate(grid_js, True)
            for per in ("30d", "6m", "all"):
                page.evaluate("p => applyPreset(p)", per)
                read(f"health {per}", "#view-health svg")
            page.evaluate("() => switchTab('costs')")
            for per in page.evaluate("() => [...PRESETS.map(p => p[0]), ...MILESTONES.map(msKey), ...periodYears()]"):
                for view, by in (("claims", "month"), ("claims", "year"), ("paid", "")):
                    page.evaluate("([p, v, by]) => { costState.view = v; costState.by = by; applyPreset(p); }", [per, view, by])
                    read(f"costs-{view} {per} {by}", "#view-costs svg")
            page.evaluate("() => { switchTab('labs', 'chart'); state.sel = new Set(SERIES.filter(s => s.pts.length).map(s => s.name)); }")
            for per in ("all", "2y", "1y", "90d"):
                page.evaluate("p => applyPreset(p)", per)
                read(f"labs {per}", "#view-labs svg")
            browser.close()
        measure("value_axes_gridlines", lines)
        self.assertEqual(errors, [])
        self.assertTrue(not bad and len(lines) == 4 and all(lines.values()), [bad[:12], lines])

    def test_body_readings(self):
        """Body and activity's charts on the ten years against their tables (#659): each chart's name counts as many
        readings as its table lists, from the same first one, and Home, the right arrow and End reach every one, at 90
        days and All (browser_check.py's NAV659_JS: it checks the demo the same way). Body fat's and lean mass's took
        their 14-day averages' points: 1,624 of 1,633 readings, 9 out of reach. A chart of weeks counts its weeks and
        the readings its table lists (#721); and All holds every row and tile count 2 years does (ALL721_JS)"""
        from playwright.sync_api import sync_playwright
        nav_js, all_js = browser_check_js("NAV659_JS", "ALL721_JS")
        errors, got = [], {}
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = records_page(browser, errors, "health")
            for per in ("90d", "all"):
                page.evaluate("p => applyPreset(p)", per)
                got[per] = page.evaluate(nav_js)
            all721 = page.evaluate(all_js)
            browser.close()
        measure("body_readings", {k: dict(v["charts"]) for k, v in got.items()})
        measure("body_all_rows", all721["rows"])
        self.assertEqual(errors, [])
        for per, g in got.items():
            self.assertTrue(not g["problems"] and len(g["charts"]) >= 9 and "Body fat" in dict(g["charts"]), (per, g))
        self.assertTrue(not all721["problems"] and len(all721["rows"]) >= 8, all721)

    def test_body_focus(self):
        """Body and activity on the ten years, with All, as it's drawn again (#720): each control that draws it again
        (Chart | Table, the options), pressed and pressed back at 1400×800, 412×860 and 360×800, keeps focus wholly in
        sight once the charts are drawn a frame later (browser_check.py's FOCUS720_JS: it checks the demo the same way);
        and so does every chart given focus, at 1400→1200 px and with the records loaded again. Heart rate's and the
        glucose option went down out of sight, the charts above them placeholders when keepFocus looked"""
        from playwright.sync_api import sync_playwright
        focus_js, focused_js, chart_js = browser_check_js("FOCUS720_JS", "FOCUSED720_JS", "BODY_CHART720_JS")
        errors, bad, n = [], {}, {}
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = records_page(browser, errors, "health")
            page.evaluate("() => applyPreset('all')")
            for w, h in ((1400, 800), (412, 860), (360, 800)):
                page.set_viewport_size({"width": w, "height": h})
                page.wait_for_timeout(500)
                got = page.evaluate(focus_js)
                n[f"{w}×{h}"] = got["n"]
                if got["problems"]:
                    bad[f"{w}×{h}"] = got["problems"]
            for how in ("1400→1200 px", "the records loaded again"):
                n[how] = 0
                while True:
                    page.set_viewport_size({"width": 1400, "height": 900})
                    page.wait_for_timeout(500)
                    if not page.evaluate(chart_js, n[how]):
                        break
                    n[how] += 1
                    page.keyboard.press("ArrowRight")
                    page.wait_for_timeout(100)
                    was = page.evaluate(focused_js)
                    if how.startswith("1400"):
                        page.set_viewport_size({"width": 1200, "height": 900})
                    else:
                        page.evaluate("() => api('profiles/1/data').then(r => r.json()).then(d => { storeRecords(d); return true; })")
                    page.wait_for_timeout(800)
                    got = page.evaluate(focused_js)
                    if not (got[1] and got[0] == was[0]):
                        bad[f"{was[0]}, {how}"] = [was[2:], got]
                    page.keyboard.press("Escape")
            browser.close()
        measure("body_focus", n)
        self.assertEqual(errors, [])
        self.assertTrue(not bad and all(v >= 9 for v in n.values()), bad or n)

    def test_share_page(self):
        """a share link with every section the big profile offers, of any date (#491): at 1400 px its page is within
        share_page_px, each long table (2,000 claims, 1,000 readings a home measure) showing its latest 20 and saying
        so, and the view sending only those (#498); Costs' Show all asks for every claim and lists them, the first
        one added focused"""
        from playwright.sync_api import sync_playwright
        offered = [s["id"] for s in CLIENT.get("/api/profiles/1/links", headers=H).json()["sections"]]
        r = CLIENT.post("/api/profiles/1/links", headers=H, json={"label": "Every section (performance)", "sections": offered, "hours": 1})
        self.assertEqual(r.status_code, 200, r.text)
        errors = []
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            with page.expect_response(lambda x: x.url.endswith("/api/share/view")) as first:
                page.goto(f"{BASE}/{r.json()['path']}")
            sent = first.value.json()   # #498: the view sends a long section's latest rows, with how many it has
            page.locator("#share-costs .share-unfold").click(timeout=60000)   # the claims are folded
            page.wait_for_selector("#share-costs .share-more", timeout=60000)
            page.wait_for_timeout(300)
            height = measure("share_page_px", page.evaluate("document.documentElement.scrollHeight"))
            long = page.evaluate("""() => [...document.querySelectorAll('#shareBody .share-more')].map(m => [m.closest('section').id,
              m.closest('section').querySelectorAll('tbody tr').length, m.querySelector('.hint').textContent, m.querySelector('button').textContent])""")
            page.locator("#share-costs .share-more button").click()   # asks the server for the rest (#498)
            page.wait_for_function("() => document.querySelectorAll('#share-costs tbody tr').length > 20", timeout=60000)
            costs = page.evaluate("""() => { const rows = [...document.querySelectorAll('#share-costs tbody tr')];
              return [rows.length, rows.indexOf(document.activeElement), !!document.querySelector('#share-costs .share-more')]; }""")
            browser.close()
        measure("share_page_sections", offered)
        self.assertEqual(errors, [])
        self.assertTrue({"costs", "home_bp", "glucose", "oxygen"} <= set(offered), offered)
        self.assertTrue(["share-costs", 20, "The latest 20 of 2,000 claims.", "Show all 2,000"] in long
                        and all(n == 20 and t.startswith("The latest 20 of ") for _, n, t, _ in long)
                        and {"share-costs", "share-home_bp", "share-glucose", "share-oxygen"} <= {s for s, *_ in long}, long)
        self.assertEqual(costs, [2000, 20, False])
        rows = {k: len(v["rows"] if isinstance(v, dict) else v) for k, v in sent.items()
                if k in ("visits", "procedures", "costs", "home_bp", "glucose", "oxygen", "temperature")}
        self.assertTrue(sent["cut"].get("costs") == 2000 and {"home_bp", "glucose", "oxygen"} <= set(sent["cut"])
                        and all(n <= 40 and (n == 20) == (k in sent["cut"]) for k, n in rows.items()), [sent["cut"], rows])
        self.assertLessEqual(height, BUDGETS["share_page_px"], "over budget (docs/performance.md)")

    def test_share_printed(self):
        """a year's link to visits, lab results and medications, and ten years of lab results (#509), each printed with
        every history open: no page before the last more than a quarter empty (#505 left the year's page 4 608 pt short,
        a history's last rows alone on it), and Latest results' column names above its first row on each page with its
        rows, never on a page holding only a history (#505: most of the ten years' 173 pages had them over the
        history's own). browser_check.py checks the breaks on the small demo (#501)"""
        import io
        from playwright.sync_api import sync_playwright
        from pypdf import PdfReader
        year = (date.fromisoformat(END) - timedelta(days=365)).isoformat()
        made = [CLIENT.post("/api/profiles/1/links", headers=H, json={"label": label, "sections": sections, "from": since, "hours": 1})
                for label, sections, since in (("A year, printed (performance)", ["visits", "results", "medications"], year),
                                               ("Ten years of results, printed (performance)", ["results"], "2016-11-15"))]
        self.assertEqual([r.status_code for r in made], [200, 200], [r.text for r in made])
        printed = {}
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            for r in made:
                page.goto("about:blank")
                page.goto(f"{BASE}/{r.json()['path']}")
                page.wait_for_selector("#share-results .share-latest", timeout=60000)
                page.locator("#share-results .share-tools button", has_text="Open every history").click()
                head = " ".join(page.evaluate("[...document.querySelectorAll('#share-results .share-latest>thead th')].map(c => c.textContent)"))
                tests = page.evaluate("[...document.querySelectorAll('#share-results .share-open')].map(b => b.textContent)")
                page.emulate_media(media="print")
                pdf = page.pdf(format="Letter")
                page.emulate_media(media="screen")
                back = page.evaluate("[!document.querySelector('.share-split'), document.querySelectorAll('#share-results .share-latest').length]")
                pages = []   # each page's lowest text, in points up from its foot (a Letter page is 792 tall), the first head and row
                for p_ in PdfReader(io.BytesIO(pdf)).pages:
                    ys = []
                    lines = [ln.strip() for ln in p_.extract_text(visitor_text=lambda t, cm, tm, fd, fs: ys.append(tm[5] * cm[3] + cm[5]) if t.strip() else None).splitlines()]
                    # (a row's lines after the section's heading where the page has it: the page's headline over it can name a
                    # flagged test, #1314)
                    sec = lines.index("Lab results") if "Lab results" in lines else -1
                    rows = [i for i, ln in enumerate(lines) if i > sec and any(ln.startswith(t) for t in tests) and not ln.endswith(": every result")]
                    pages.append([round(min(ys)) if ys else 792, [i for i, ln in enumerate(lines) if ln == head][:1], rows[:1]])
                printed[r.json()["link"]["label"]] = [head, back, pages]
            browser.close()
        measure("share_printed_pages", {k: len(v[2]) for k, v in printed.items()})
        for label, (head, back, pages) in printed.items():
            self.assertEqual([head, back], ["Test Latest Place in its range Trend Results", [True, 1]], f"{label}: the histories put back after printing")   # (owner OK 2026-12-24)
            self.assertTrue(len(pages) > 3 and max(p[0] for p in pages[:-1]) <= 792 / 4, [label, pages])
            self.assertTrue(all(bool(h) == bool(rs) and (not rs or h[0] < rs[0]) for _, h, rs in pages), [label, pages])
        self.assertGreater(sum(1 for _, h, rs in printed["Ten years of results, printed (performance)"][2] if not rs), 50, "pages holding only a history")

if __name__ == "__main__":
    unittest.main(verbosity=2)
