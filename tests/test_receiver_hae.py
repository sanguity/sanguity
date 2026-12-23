"""iPhone sync through Health Auto Export (#148): watch/receiver.py takes the app's REST API uploads beside Life
Dashboard Companion's, on the same address, with the profile's secret in an "Authorization: Bearer" header, and
folds them into the same daily summary; and Apple Health's medication doses (#235). All data here is fictional,
written for these tests.

  python tests/test_receiver_hae.py
"""
import hashlib, hmac, importlib.util, json, os, shutil, socket, sys, tempfile, threading, time, unittest, urllib.error, urllib.request, weakref

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-hae-")
os.environ["SANGUITY_KEY_FILE"] = os.path.join(TMP, "keys", "data_key")

from server import crypto   # noqa: E402
from server.importers import apple_health as ah   # noqa: E402

crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])
crypto.keyring.load()
spec = importlib.util.spec_from_file_location("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
rx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rx)

Z = "-0500"
W, P = "Fictional Watch", "Fictional Phone"

# ---- the same readings twice: as an iPhone's export.xml, and as Health Auto Export sends them
XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE HealthData [
<!ELEMENT HealthData (ExportDate,Me,(Record|Correlation|Workout|ActivitySummary)*)>
]>
<HealthData locale="en_US">
 <ExportDate value="2024-03-11 10:00:00 {Z}"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="{W}" unit="count" startDate="2024-03-09 08:00:00 {Z}" endDate="2024-03-09 08:59:00 {Z}" value="400"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="{W}" unit="count" startDate="2024-03-09 09:00:00 {Z}" endDate="2024-03-09 09:59:00 {Z}" value="600"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="{P}" unit="count" startDate="2024-03-09 08:00:00 {Z}" endDate="2024-03-09 08:59:00 {Z}" value="500"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="{W}" unit="count" startDate="2024-03-10 10:00:00 {Z}" endDate="2024-03-10 10:30:00 {Z}" value="300"/>
 <Record type="HKQuantityTypeIdentifierDistanceWalkingRunning" sourceName="{W}" unit="km" startDate="2024-03-09 08:00:00 {Z}" endDate="2024-03-09 08:59:00 {Z}" value="1.2"/>
 <Record type="HKQuantityTypeIdentifierActiveEnergyBurned" sourceName="{W}" unit="kcal" startDate="2024-03-09 08:00:00 {Z}" endDate="2024-03-09 08:59:00 {Z}" value="200"/>
 <Record type="HKQuantityTypeIdentifierActiveEnergyBurned" sourceName="{W}" unit="kcal" startDate="2024-03-09 09:00:00 {Z}" endDate="2024-03-09 09:59:00 {Z}" value="100"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="{W}" unit="count/min" startDate="2024-03-09 08:00:00 {Z}" endDate="2024-03-09 08:00:00 {Z}" value="60"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="{W}" unit="count/min" startDate="2024-03-09 12:00:00 {Z}" endDate="2024-03-09 12:00:00 {Z}" value="80"/>
 <Record type="HKQuantityTypeIdentifierHeartRate" sourceName="{W}" unit="count/min" startDate="2024-03-09 23:00:00 {Z}" endDate="2024-03-09 23:00:00 {Z}" value="100"/>
 <Record type="HKQuantityTypeIdentifierRestingHeartRate" sourceName="{W}" unit="count/min" startDate="2024-03-09 12:00:00 {Z}" endDate="2024-03-09 12:00:00 {Z}" value="55"/>
 <Record type="HKQuantityTypeIdentifierHeartRateVariabilitySDNN" sourceName="{W}" unit="ms" startDate="2024-03-09 03:00:00 {Z}" endDate="2024-03-09 03:01:00 {Z}" value="42.5"/>
 <Record type="HKQuantityTypeIdentifierOxygenSaturation" sourceName="{W}" unit="%" startDate="2024-03-09 02:00:00 {Z}" endDate="2024-03-09 02:00:00 {Z}" value="0.97"/>
 <Record type="HKQuantityTypeIdentifierOxygenSaturation" sourceName="{W}" unit="%" startDate="2024-03-09 04:00:00 {Z}" endDate="2024-03-09 04:00:00 {Z}" value="0.95"/>
 <Record type="HKQuantityTypeIdentifierRespiratoryRate" sourceName="{W}" unit="count/min" startDate="2024-03-09 02:00:00 {Z}" endDate="2024-03-09 02:00:00 {Z}" value="14"/>
 <Record type="HKQuantityTypeIdentifierBodyMass" sourceName="Fictional Scale" unit="kg" startDate="2024-03-09 07:00:00 {Z}" endDate="2024-03-09 07:00:00 {Z}" value="80"/>
 <Record type="HKQuantityTypeIdentifierBodyFatPercentage" sourceName="Fictional Scale" unit="%" startDate="2024-03-09 07:00:00 {Z}" endDate="2024-03-09 07:00:00 {Z}" value="0.22"/>
 <Record type="HKQuantityTypeIdentifierLeanBodyMass" sourceName="Fictional Scale" unit="kg" startDate="2024-03-09 07:00:00 {Z}" endDate="2024-03-09 07:00:00 {Z}" value="62"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-08 22:40:00 {Z}" endDate="2024-03-09 06:00:00 {Z}" value="HKCategoryValueSleepAnalysisInBed"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-08 23:00:00 {Z}" endDate="2024-03-08 23:50:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepCore"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-08 23:50:00 {Z}" endDate="2024-03-09 00:30:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepDeep"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-09 00:30:00 {Z}" endDate="2024-03-09 01:30:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepCore"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-09 01:30:00 {Z}" endDate="2024-03-09 02:10:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepREM"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-09 02:10:00 {Z}" endDate="2024-03-09 02:20:00 {Z}" value="HKCategoryValueSleepAnalysisAwake"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-09 02:20:00 {Z}" endDate="2024-03-09 05:00:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepCore"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="{W}" startDate="2024-03-09 05:00:00 {Z}" endDate="2024-03-09 06:00:00 {Z}" value="HKCategoryValueSleepAnalysisAsleepREM"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="31.6" durationUnit="min" sourceName="{W}" startDate="2024-03-10 07:00:00 {Z}" endDate="2024-03-10 07:32:00 {Z}"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeTraditionalStrengthTraining" duration="45" durationUnit="min" sourceName="{W}" startDate="2024-03-10 18:00:00 {Z}" endDate="2024-03-10 18:45:00 {Z}"/>
</HealthData>
"""

SLEEP = [("2024-03-08 22:40:00", "2024-03-09 06:00:00", "In Bed"), ("2024-03-08 23:00:00", "2024-03-08 23:50:00", "Core"),
         ("2024-03-08 23:50:00", "2024-03-09 00:30:00", "Deep"), ("2024-03-09 00:30:00", "2024-03-09 01:30:00", "Core"),
         ("2024-03-09 01:30:00", "2024-03-09 02:10:00", "REM"), ("2024-03-09 02:10:00", "2024-03-09 02:20:00", "Awake"),
         ("2024-03-09 02:20:00", "2024-03-09 05:00:00", "Core"), ("2024-03-09 05:00:00", "2024-03-09 06:00:00", "REM")]


def metric(name, units, *rows):
    return {"name": name, "units": units, "data": [dict(r) for r in rows]}


def pt(date, qty, src=W):
    return {"date": f"{date} {Z}", "qty": qty, "source": src}


def hae_payload():
    return {"data": {
        "metrics": [
            metric("step_count", "count", pt("2024-03-09 08:00:00", 400), pt("2024-03-09 09:00:00", 600),
                   pt("2024-03-09 08:00:00", 500, P), pt("2024-03-10 10:00:00", 300)),
            metric("walking_running_distance", "km", pt("2024-03-09 08:00:00", 1.2)),
            metric("active_energy", "kJ", pt("2024-03-09 08:00:00", 836.8), pt("2024-03-09 09:00:00", 418.4)),
            metric("heart_rate", "count/min", *({"date": f"2024-03-09 {h}:00:00 {Z}", "Min": v, "Avg": v, "Max": v, "source": W}
                                                for h, v in (("08", 60), ("12", 80), ("23", 100)))),
            metric("resting_heart_rate", "count/min", pt("2024-03-09 12:00:00", 55)),
            metric("heart_rate_variability", "ms", pt("2024-03-09 03:00:00", 42.5)),
            metric("blood_oxygen_saturation", "%", pt("2024-03-09 02:00:00", 97), pt("2024-03-09 04:00:00", 95)),
            metric("respiratory_rate", "count/min", pt("2024-03-09 02:00:00", 14)),
            metric("weight_body_mass", "kg", pt("2024-03-09 07:00:00", 80, "Fictional Scale")),
            metric("body_fat_percentage", "%", pt("2024-03-09 07:00:00", 22, "Fictional Scale")),
            metric("lean_body_mass", "kg", pt("2024-03-09 07:00:00", 62, "Fictional Scale")),
            metric("sleep_analysis", "hr", *({"startDate": f"{s} {Z}", "endDate": f"{e} {Z}", "value": v, "source": W,
                                              "qty": 0} for s, e, v in SLEEP)),
            metric("dietary_water", "mL", pt("2024-03-09 12:00:00", 500)),   # not on the Health tab: ignored
        ],
        "workouts": [
            {"id": "FICTIONAL-1", "name": "Running", "start": f"2024-03-10 07:00:00 {Z}", "end": f"2024-03-10 07:32:00 {Z}",
             "duration": 1896, "activeEnergyBurned": {"qty": 300, "units": "kcal"}},
            {"id": "FICTIONAL-2", "name": "Traditional Strength Training", "start": f"2024-03-10 6:00:00 PM {Z}",
             "end": f"2024-03-10 6:45:00 PM {Z}", "duration": 2700},   # on a 12-hour clock, as iOS may write it
        ]}}


def pts(summary, key):
    return dict(next((m["pts"] for m in summary["metrics"] if m["key"] == key), []))


def names(summary):
    return {m["key"]: m["name"] for m in summary["metrics"]}


def body(p):
    return json.dumps(p).encode()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rx-", dir=TMP)
        rx.DATA = self.dir
        self.store = rx.Store()

    def ingest(self, p, digest=None):
        b = body(p)
        return self.store.ingest(json.loads(b), digest or hashlib.sha256(b).hexdigest())


class SameAsExport(Base):
    def test_same_summary_as_the_export(self):
        xml = os.path.join(self.dir, "export.xml")
        with open(xml, "w", encoding="utf-8") as f:
            f.write(XML)
        want = ah.parse({"apple_health_export/export.xml": xml})["data"]["watch"]
        self.assertTrue(self.ingest(hae_payload()).endswith("records"))
        got = self.store.summary()
        self.assertEqual([m["key"] for m in got["metrics"]], [m["key"] for m in want["metrics"]])
        for g, w in zip(got["metrics"], want["metrics"]):
            self.assertEqual((g["name"], g["unit"], g["group"]), (w["name"], w["unit"], w["group"]), g["key"])
            self.assertEqual([d for d, _ in g["pts"]], [d for d, _ in w["pts"]], g["key"])
            for (_, a), (_, b) in zip(g["pts"], w["pts"]):
                self.assertAlmostEqual(a, b, delta=0.011, msg=g["key"])
        self.assertEqual([(x["start"], x["end"], x["name"], x["kind"], x["minutes"]) for x in got["exercise"]],
                         [(x["start"], x["end"], x["name"], x["kind"], x["minutes"]) for x in want["exercise"]])
        # and the figures themselves
        self.assertEqual(pts(got, "steps"), {"2024-03-09": 1000, "2024-03-10": 300})   # the watch's, not watch + phone
        self.assertEqual(pts(got, "active_cal"), {"2024-03-09": 300})                  # from kJ
        self.assertEqual(pts(got, "spo2_avg"), {"2024-03-09": 96})
        self.assertEqual(pts(got, "body_fat"), {"2024-03-09": 22})
        self.assertEqual(pts(got, "weight"), {"2024-03-09": 176.37})                   # pounds, as the receiver's
        self.assertEqual(pts(got, "sleep_h"), {"2024-03-09": 6.83})                    # in bed isn't sleep
        self.assertEqual(names(got)["hrv"], "HRV (SDNN)")                              # Apple's measure, named so

    def test_heart_rate_min_avg_max(self):
        self.ingest({"data": {"metrics": [metric("heart_rate", "bpm",
                     {"date": f"2024-03-09 08:00:00 {Z}", "Min": 52, "Avg": 70, "Max": 120},
                     {"date": f"2024-03-09 09:00:00 {Z}", "Min": 61, "Avg": 90, "Max": 101})]}})
        s = self.store.summary()
        self.assertEqual((pts(s, "hr_avg"), pts(s, "hr_min"), pts(s, "hr_max")),
                         ({"2024-03-09": 80}, {"2024-03-09": 52}, {"2024-03-09": 120}))

    def test_aggregated_sleep_and_pounds(self):
        night = {"date": f"2024-03-09 00:00:00 {Z}", "sleepStart": f"2024-03-08 23:00:00 {Z}", "sleepEnd": f"2024-03-09 06:00:00 {Z}",
                 "inBed": 7.5, "asleep": 0, "core": 4.5, "deep": 1, "rem": 1, "awake": 0.5, "source": W}
        self.ingest({"data": {"metrics": [metric("sleep_analysis", "hr", night),
                                          metric("weight_body_mass", "lb", pt("2024-03-09 07:00:00", 175))]}})
        s = self.store.summary()
        self.assertEqual((pts(s, "sleep_h"), pts(s, "sleep_deep_min"), pts(s, "sleep_light_min"), pts(s, "sleep_awake_min")),
                         ({"2024-03-09": 6.5}, {"2024-03-09": 60}, {"2024-03-09": 270}, {"2024-03-09": 30}))
        self.assertEqual(pts(s, "weight"), {"2024-03-09": 175})
        # the same night again, longer (the morning's upload after a 4 am one): replaced, not added
        self.ingest({"data": {"metrics": [metric("sleep_analysis", "hr", dict(night, sleepEnd=f"2024-03-09 07:00:00 {Z}", core=5.5))]}})
        self.assertEqual(pts(self.store.summary(), "sleep_h"), {"2024-03-09": 7.5})


class Duplicates(Base):
    def test_repeated_upload_is_a_duplicate(self):
        self.assertTrue(self.ingest(hae_payload()).endswith("records"))
        first = self.store.summary()
        self.assertEqual(self.ingest(hae_payload()), "duplicate")
        self.assertEqual(self.store.summary()["metrics"], first["metrics"])

    def test_overlapping_uploads_count_once(self):
        self.ingest(hae_payload())
        first = self.store.summary()
        # "Since last sync" or "Today" sends hours already sent, plus new ones; and workouts again
        again = {"data": {"metrics": [metric("step_count", "count", pt("2024-03-09 09:00:00", 600), pt("2024-03-10 10:00:00", 300),
                                             pt("2024-03-10 11:00:00", 250)),
                                      metric("sleep_analysis", "hr", *({"startDate": f"{s} {Z}", "endDate": f"{e} {Z}", "value": v,
                                                                        "source": W} for s, e, v in SLEEP[3:]))],
                          "workouts": hae_payload()["data"]["workouts"]}}
        self.assertTrue(self.ingest(again).endswith("records"))
        s = self.store.summary()
        self.assertEqual(pts(s, "steps"), {"2024-03-09": 1000, "2024-03-10": 550})
        self.assertEqual(pts(s, "sleep_h"), pts(first, "sleep_h"))
        self.assertEqual(len(s["exercise"]), 2)

    def test_reprocess_from_raw_gives_the_same(self):
        b = body(hae_payload())
        rx.archive(b)
        rx.archive(b)   # the same upload twice in raw/
        self.store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        want = self.store.summary()
        fresh = rx.Store()   # nothing saved yet: a new database, folding in all of raw/ (--reprocess does the same)
        self.assertEqual(fresh.catch_up(), 1)
        self.assertEqual(fresh.summary()["metrics"], want["metrics"])


class BesideLifeDashboard(Base):
    def test_one_summary_health_connect_wins_a_shared_day(self):
        self.ingest({"source": "health_connect", "timezone": "UTC", "sequence": 1, "timestamp": "2024-03-09T20:00:00Z",
                     "daily_totals": [{"date": "2024-03-09", "steps": 5000}],
                     "heart_rate_variability": [{"uuid": "v1", "time": "2024-03-09T08:00:00Z", "heart_rate_variability_millis": 30}],
                     "weight": [{"uuid": "w1", "time": "2024-03-08T08:00:00Z", "kilograms": 81}]})
        self.ingest(hae_payload())
        s = self.store.summary()
        self.assertEqual(pts(s, "steps"), {"2024-03-09": 5000, "2024-03-10": 300})
        self.assertEqual(pts(s, "hrv"), {"2024-03-09": 30})
        self.assertEqual(names(s)["hrv"], "HRV (RMSSD)")
        self.assertEqual(pts(s, "hrv_sdnn"), {"2024-03-09": 42.5})   # SDNN beside it, never averaged with RMSSD
        self.assertEqual(names(s)["hrv_sdnn"], "HRV (SDNN)")
        self.assertEqual(set(pts(s, "weight")), {"2024-03-08", "2024-03-09"})
        self.assertEqual(len(s["exercise"]), 2)

    def test_life_dashboard_payloads_of_other_senders_are_folded_in(self):
        self.assertEqual(self.ingest({"source": "something_else", "steps": []}), "0 records")   # owner OK 2026-12-18 (#1701, R4)
        self.assertFalse(rx.is_hae({"data": {"other": []}}))
        self.assertFalse(rx.is_hae({"data": "x"}))
        self.assertTrue(rx.is_hae({"data": {"workouts": []}}))


def dose(name, start, status, scheduled=None, **more):
    """One of Health Auto Export's medication dose events (#235), as its export format documents them (iOS 26)."""
    return {"displayText": name, "start": f"{start} {Z}", **({"scheduledDate": f"{scheduled} {Z}"} if scheduled else {}),
            "status": status, "isArchived": False, "units": "count", "codings": [], **more}


class MedicationDoses(Base):
    """Apple Health's Medications dose events from Health Auto Export (#235): Taken and Skipped kept, by medication,
    start and scheduled time; sent again once; a later status replaces it, and one that isn't a dose logged takes it out."""
    def test_doses_kept_once_and_replaced(self):
        A = "Fictionamide 10 mg tablet"
        first = {"data": {"medications": [
            dose(A, "2024-03-09 08:05:00", "Taken", "2024-03-09 08:00:00", dosage=1, scheduledDosage=1),
            dose(A, "2024-03-09 20:00:00", "Skipped", "2024-03-09 20:00:00"),
            dose(A, "2024-03-10 08:00:00", "Snoozed", "2024-03-10 08:00:00"),
            dose(A, "2024-03-10 20:00:00", "Not Logged", "2024-03-10 20:00:00"),
            {"start": f"2024-03-10 08:00:00 {Z}", "status": "Taken"},   # no name: left out
        ]}}
        self.assertTrue(rx.is_hae(first))
        self.ingest(first)
        s = self.store.summary()
        self.assertEqual(s["med_doses"], [["2024-03-09T08:05:00-05:00", A, "taken", 1.0, "count", "Apple Health"],
                                          ["2024-03-09T20:00:00-05:00", A, "skipped", None, "", "Apple Health"]])
        again = {"data": {"medications": [dose(A, "2024-03-09 08:05:00", "Taken", "2024-03-09 08:00:00", dosage=1),
                                          dose(A, "2024-03-09 20:00:00", "Taken", "2024-03-09 20:00:00", dosage=1)]}}
        self.ingest(again)
        self.assertEqual([r[2] for r in self.store.summary()["med_doses"]], ["taken", "taken"], "sent again: once; Skipped became Taken")
        self.ingest({"data": {"medications": [dose(A, "2024-03-09 20:00:00", "Not Logged", "2024-03-09 20:00:00")]}})
        self.assertEqual(len(self.store.summary()["med_doses"]), 1, "un-logged in Apple Health: taken out")

    def test_reprocess_and_backfill(self):
        b = body({"data": {"medications": [dose("Fictionamide 10 mg tablet", "2024-03-09 08:05:00", "Taken")]}})
        rx.archive(b)
        fresh = rx.Store()
        self.assertEqual(fresh.catch_up(), 1)
        self.assertEqual(len(fresh.summary()["med_doses"]), 1)
        # a database from before #235 (no "meds" mark): its archived uploads' doses are read once
        fresh.db.execute("DELETE FROM hae_doses")
        fresh.db.execute("DELETE FROM meta WHERE k='meds'")
        fresh.save()
        old = rx.Store()
        self.assertEqual(old._meds_backfill(), 1)
        self.assertEqual(len(old.summary()["med_doses"]), 1)
        self.assertEqual(old._meds_backfill(), 0, "once")

    def test_no_doses_no_list(self):
        self.ingest(hae_payload())
        self.assertNotIn("med_doses", self.store.summary())


class Upload(unittest.TestCase):
    """Over HTTP: the profile's secret as a bearer header picks the profile; a wrong or missing one is refused."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="rx-http-", dir=TMP)
        rx.DATA = cls.dir
        rx.SECRET_FILE = os.path.join(cls.dir, "no-install-secret")
        rx.KEYS_FILE = os.path.join(cls.dir, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(rx.KEYS_FILE))
        crypto.write_file(rx.KEYS_FILE, json.dumps({"legacy": False, "profiles": [
            {"profile": 1, "slot": "", "secret": "fictional-first-profile-secret"},
            {"profile": 7, "slot": "7", "secret": "fictional-second-profile-secret"}]}).encode())
        from http.server import ThreadingHTTPServer
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), rx.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/ingest"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def post(self, data, **headers):
        try:
            return urllib.request.urlopen(urllib.request.Request(self.url, data=data, headers=headers), timeout=5).status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def queued(self):
        out = []
        while not rx.work.empty():
            out.append(rx.work.get_nowait())
        return out

    def test_bearer_secret_picks_the_profile(self):
        b = body(hae_payload())
        self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 200)
        self.assertEqual(self.post(b, Authorization="bearer  fictional-first-profile-secret"), 200)
        q = self.queued()
        self.assertEqual([slot for slot, _, _ in q], ["7", ""])
        self.assertEqual(rx.read_raw(q[0][1]), b, "queued as archived")
        store = rx.Store("7")
        self.assertTrue(store.ingest(json.loads(rx.read_raw(q[0][1])), q[0][2]).endswith("records"))
        self.assertEqual(pts(store.summary(), "steps"), {"2024-03-09": 1000, "2024-03-10": 300})

    def test_wrong_or_missing_secret_refused(self):
        b = body(hae_payload())
        before = [len(rx.raw_files(s)) for s in ("", "7")]
        self.assertEqual(self.post(b), 401)
        self.assertEqual(self.post(b, Authorization="Bearer a-guess"), 401)
        self.assertEqual(self.post(b, Authorization="Bearer "), 401)
        self.assertEqual(self.post(b, Authorization="fictional-second-profile-secret"), 401)   # without "Bearer"
        self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret-and-more"), 401)
        self.assertEqual(self.queued(), [])
        self.assertEqual([len(rx.raw_files(s)) for s in ("", "7")], before)   # nothing archived either

    def test_an_unreadable_secrets_file_refuses_the_retired_shared_secret(self):   # #1712
        """A secrets file the receiver can't read (damaged, not the app's, or not a file) fails closed: no upload is
        taken, the retired shared secret's (slot "") least of all, and the log says why, never a secret. One read
        well before stays in force; with no secrets file at all (an install from before #46), the shared secret
        still works."""
        import contextlib, io
        retired = "fictional-retired-shared-secret"
        saved = rx.KEYS_FILE, rx.SECRET_FILE, dict(rx._keys), rx.throttle

        def put_back():
            rx.KEYS_FILE, rx.SECRET_FILE = saved[0], saved[1]
            rx._keys.clear()
            rx._keys.update(saved[2])
            rx.throttle = saved[3]
        self.addCleanup(put_back)
        where = tempfile.mkdtemp(prefix="rx-1712-", dir=TMP)
        rx.SECRET_FILE = os.path.join(where, "watch_secret")
        with open(rx.SECRET_FILE, "w") as f:
            f.write(retired + "\n")
        b = body(hae_payload())
        signed = "sha256=" + hmac.new(retired.encode(), b, hashlib.sha256).hexdigest()

        def tries(keys_file):
            rx.KEYS_FILE = keys_file
            rx._keys.update(sig=False, doc=None)   # (the receiver's first read, as it starts)
            rx.throttle = rx.BadSignatures()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                got = (self.post(b, Authorization="Bearer " + retired), self.post(b, **{"X-Signature": signed}))
            self.queued()
            return got, out.getvalue()

        def damaged(name, content):
            p = os.path.join(where, name)
            with open(p, "wb") as f:
                f.write(content)
            return p
        broken = os.path.join(where, "a-folder")
        os.makedirs(broken)
        sealed = crypto.seal(json.dumps({"legacy": True, "profiles": []}).encode())
        for what, keys_file in (("not sealed with a key it has, nor JSON", damaged("garbage", b"\x00\x01not the app's")),
                                ("sealed, then damaged", damaged("cut", sealed[:-5])),
                                ("JSON, but not an object", damaged("null", b"null")),
                                ("a list", damaged("list", b"[]")),
                                ("a folder, not a file", broken)):
            with self.subTest(what):
                got, said = tries(keys_file)
                self.assertEqual(got, (401, 401), "refused, bearer and signed alike")
                self.assertIn("can't read the secrets file", said)
                self.assertIn("refusing every upload until it can be read", said)
                self.assertNotIn(retired, said)
        # no secrets file at all: an install from before #46, whose shared secret still works
        got, _ = tries(os.path.join(where, "none-yet.json"))
        self.assertEqual(got, (200, 200))
        # read well once, then damaged: what was read stays in force, and the retired secret stays out
        good = os.path.join(where, "good.json")
        crypto.write_file(good, json.dumps({"legacy": False, "profiles": [
            {"profile": 1, "slot": "", "secret": "fictional-first-profile-secret"}]}).encode())
        rx.KEYS_FILE = good
        rx._keys.update(sig=False, doc=None)
        self.assertEqual([s for s, _ in rx.keys()], [""])
        with open(good, "wb") as f:
            f.write(b"\x00damaged")
        rx.throttle = rx.BadSignatures()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.post(b, Authorization="Bearer fictional-first-profile-secret"), 200)
            self.assertEqual(self.post(b, Authorization="Bearer " + retired), 401)
        self.queued()

    def test_life_dashboard_signature_still_works(self):
        b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        sig = "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()
        self.assertEqual(self.post(b, **{"X-Signature": sig}), 200)
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"])
        self.assertEqual(self.post(b, **{"X-Signature": "sha256=" + "0" * 64}), 401)

    def signed_post(self, b):
        return self.post(b, **{"X-Signature": "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()})

    def test_a_signed_body_that_isnt_json_as_the_protocol_reads_it_is_refused_and_not_kept(self):   # #1701: R29, R39, R42
        """The Life Dashboard Protocol's strict JSON: a signed body with what JSON doesn't have, a number no double holds,
        half a surrogate pair, nesting past 64 levels, a name twice or no object at all is answered 400, and nothing of
        it is archived or folded in."""
        self.queued()
        day = '"daily_totals":[{"date":"2024-03-09","steps":%s}]'
        bad = {
            "NaN": '{"source":"health_connect",%s}' % (day % "NaN"),
            "Infinity": '{"source":"health_connect",%s}' % (day % "-Infinity"),
            "a number no double holds": '{"source":"health_connect",%s}' % (day % "1e400"),
            "a whole number no double holds": '{"source":"health_connect",%s}' % (day % ("1" + "0" * 400)),
            "half a surrogate pair in a value": '{"source":"health_connect","note":"\\ud800",%s}' % (day % "10"),
            "half a surrogate pair in a name": '{"\\udfc3":1,"source":"health_connect",%s}' % (day % "10"),
            "nested 65 levels": '{"source":"health_connect","deep":%s%s,%s}' % ("[" * 64, "]" * 64, day % "10"),
            "nested ten thousand levels": '{"source":"health_connect","deep":%s%s}' % ("[" * 10000, "]" * 10000),
            "a name twice": '{"source":"health_connect",%s,%s}' % (day % "10", day % "20"),
            "a name twice, once written with an escape": '{"source":"health_connect","\\u0073ource":"x",%s}' % (day % "10"),
            "a name twice, two levels down": '{"source":"health_connect","daily_totals":[{"date":"2024-03-09","steps":1,"steps":2}]}',
            "not an object": '[{"source":"health_connect"}]',
        }
        before = len(rx.raw_files("7"))
        for what, text in bad.items():
            with self.subTest(what):
                self.assertEqual(self.signed_post(text.encode()), 400)
        self.assertEqual(self.signed_post(b'{"source":"health_connect","note":"\xff"}'), 400, "bytes that aren't UTF-8")
        self.assertEqual(len(rx.raw_files("7")), before, "nothing archived")
        self.assertEqual(self.queued(), [], "nor folded in")

    def test_each_upload_refused_400_is_logged_without_its_words(self):   # #1701
        """An owner whose phone shows failed uploads finds why in the receiver's log: one line each, saying why and from
        where, with nothing the upload held."""
        import contextlib, io
        word = "fictional-word-1701"
        sent = [(self.signed_post, '{"source":"health_connect","note":"%s","steps":NaN}' % word),
                (self.signed_post, '{"protocol":"2.0","source":"health_connect","note":"%s"}' % word),
                (self.signed_post, '["%s"]' % word),
                (self.bearer_post, '["%s"]' % word),
                (self.bearer_post, '{"data":{"metrics":%s"%s"%s}}' % ("[" * 70, word, "]" * 70))]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual([post(text.encode()) for post, text in sent], [400] * len(sent))
        self.assertEqual(self.queued(), [])
        lines = [line for line in out.getvalue().splitlines() if "refused:" in line]
        self.assertEqual(len(lines), len(sent), out.getvalue())
        for line, why in zip(lines, ("isn't JSON as the Life Dashboard Protocol reads it", "of another major version",
                                     "isn't JSON as the Life Dashboard Protocol reads it", "nested past 64 levels",
                                     "nested past 64 levels")):
            self.assertIn(why, line)
            self.assertIn("from 127.0.0.1", line)
            self.assertNotIn(word, line)

    def test_a_bearer_upload_that_also_signs_is_read_strictly(self):   # #1701 (lead, 2026-12-18)
        """A right bearer secret picks the profile, but a sender that also signs (X-Signature) has said it speaks the
        Life Dashboard Protocol: its body is read strictly, as a signed one's. The same body with the bearer secret
        alone is read as before."""
        import contextlib, io
        day = '"daily_totals":[{"date":"2024-03-09","steps":%s}]'
        bad = {
            "another major version": '{"protocol":"2.0","source":"health_connect",%s}' % (day % "10"),
            "NaN": '{"source":"health_connect",%s}' % (day % "NaN"),
            "a name twice": '{"source":"health_connect",%s,%s}' % (day % "10", day % "20"),
        }
        self.queued()
        before = len(rx.raw_files("7"))
        with contextlib.redirect_stdout(io.StringIO()):
            for what, text in bad.items():
                b = text.encode()
                sig = "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()
                with self.subTest(what, signs=True):
                    self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret", **{"X-Signature": sig}), 400)
        self.assertEqual(len(rx.raw_files("7")), before, "nothing archived")
        self.assertEqual(self.queued(), [], "nor folded in")
        for what, text in bad.items():
            with self.subTest(what, signs=False):
                self.assertEqual(self.bearer_post(text.encode()), 200)
        self.assertEqual(len(self.queued()), len(bad))

    def bearer_post(self, b):
        return self.post(b, Authorization="Bearer fictional-second-profile-secret")

    def test_a_signed_body_read_strictly_isnt_held_while_it_is_read_again(self):   # #1701
        """What the strict parse made of a signed upload (as large as the upload, in memory) is let go before the
        upload is read again to be kept (cycle.keep), so the two are never held at once."""
        made, held = [], []

        class Payload(dict):   # (a dict that can be watched for going)
            pass

        def strict_json(b, real=rx.strict_json):
            p = Payload(real(b))
            made.append(weakref.ref(p))
            return p

        def keep(b, on, real=rx.cycle.keep):
            held.append([ref() is not None for ref in made])
            return real(b, on)
        self.addCleanup(setattr, rx, "strict_json", rx.strict_json)
        self.addCleanup(setattr, rx.cycle, "keep", rx.cycle.keep)
        rx.strict_json, rx.cycle.keep = strict_json, keep
        self.queued()
        self.assertEqual(self.signed_post(b'{"source":"health_connect","daily_totals":[{"date":"2024-03-09","steps":10}]}'), 200)
        self.assertEqual(held, [[False]])
        self.assertEqual(len(self.queued()), 1)

    def test_a_signed_body_the_protocol_reads_is_kept(self):   # #1701: R29, R39
        """At the edge of what it refuses: 64 levels, brackets in a string, a surrogate pair written as two escapes, a
        byte order mark in front, a whole number past 2^53 that a double holds."""
        self.queued()
        day = '"daily_totals":[{"date":"2024-03-09","steps":10}]'
        good = {
            "nested 64 levels": '{"source":"health_connect","deep":%s%s,"text":"[[[[{{{{",%s}' % ("[" * 63, "]" * 63, day),
            "a surrogate pair written as two escapes": '{"source":"health_connect","title":"run \\ud83c\\udfc3",%s}' % day,
            "a byte order mark in front": '\ufeff{"source":"health_connect","x":1,%s}' % day,
            "a whole number past 2^53": '{"source":"health_connect","big":%d,%s}' % (2 ** 60, day),
        }
        for what, text in good.items():
            with self.subTest(what):
                self.assertEqual(self.signed_post(text.encode()), 200)
        self.assertEqual(len(self.queued()), len(good))

    def test_a_signed_upload_of_another_major_version_is_refused_and_not_kept(self):   # #1701: R11, R16, R30
        """"protocol" is "<major>.<minor>": a major other than 1 isn't read as Life Dashboard Protocol 1.x, and is answered
        400; none, null or a major of 1 is 1.x."""
        self.queued()
        day = '"daily_totals":[{"date":"2024-03-09","steps":10}]'
        upload = lambda protocol: ('{"protocol":%s,"source":"health_connect",%s}' % (protocol, day)).encode()
        before = len(rx.raw_files("7"))
        for protocol in ('"2.0"', '"0.9"', '"10.0"', '"v1"', '" 1.1"', '2', '1', '1.1', 'true', '[]', '{}'):
            with self.subTest(protocol=protocol):
                self.assertEqual(self.signed_post(upload(protocol)), 400)
        self.assertEqual(len(rx.raw_files("7")), before, "nothing archived")
        self.assertEqual(self.queued(), [], "nor folded in")
        for protocol in ('"1.1"', '"1.0"', '"1"', 'null'):
            with self.subTest(protocol=protocol):
                self.assertEqual(self.signed_post(upload(protocol)), 200)
        self.assertEqual(len(self.queued()), 4)

    def test_a_health_auto_export_body_nested_past_64_levels_or_not_an_object_is_refused_and_not_kept(self):   # #1701
        """A bearer upload is read as before (no strict parse: that's a signed one's), but one nested past 64 levels, or
        that isn't a JSON object, is answered 400 and nothing of it is archived or folded in (owner, 2026-12-18)."""
        self.queued()
        bad = {
            "nested 65 levels": '{"data":{"metrics":%s%s}}' % ("[" * 63, "]" * 63),
            "nested 900 levels": '{"data":{"metrics":%s%s}}' % ("[" * 898, "]" * 898),
            "a Life Dashboard body nested 65 levels": '{"source":"health_connect","deep":%s%s}' % ("[" * 64, "]" * 64),
            "an array": '[{"source":"health_connect"}]',
            "an empty array": "[]",
            "a number": "1",
            "null": "null",
            "a string": '"x"',
            "an array after a byte order mark": "\ufeff[]",
        }
        before = len(rx.raw_files("7"))
        for what, text in bad.items():
            with self.subTest(what):
                self.assertEqual(self.post(text.encode(), Authorization="Bearer fictional-second-profile-secret"), 400)
        self.assertEqual(len(rx.raw_files("7")), before, "nothing archived")
        self.assertEqual(self.queued(), [], "nor folded in")
        good = {
            "nested 64 levels": '{"data":{"metrics":%s%s,"x":"[[[[{{{{"}}' % ("[" * 62, "]" * 62),
            "white space before it": ' \r\n\t{"data":{"metrics":[]}}',
            "a byte order mark before it": '\ufeff{"data":{"metrics":[]}}',
            "NaN, as before": '{"data":{"metrics":[]},"x":NaN}',
        }
        for what, text in good.items():
            with self.subTest(what):
                self.assertEqual(self.post(text.encode(), Authorization="Bearer fictional-second-profile-secret"), 200)
        self.assertEqual(len(self.queued()), len(good))

    def test_a_deleted_record_whose_type_is_a_list_is_answered_and_the_rest_kept(self):
        self.queued()
        p = {"source": "health_connect", "timezone": "UTC", "deleted_records": [{"type": ["steps"], "uuid": "a"}, {"type": "sleep", "uuid": ["b"]}],
             "weight": [{"uuid": "w", "time": "2024-03-09T10:00:00Z", "kilograms": 80}]}
        self.assertEqual(self.signed_post(body(p)), 200)
        (_, path, digest), = self.queued()
        store = rx.Store("deleted-list")
        self.assertEqual(store.ingest(json.loads(rx.read_raw(path)), digest), "1 records")

    def test_a_body_nested_ten_thousand_levels_is_answered_where_a_thread_has_1_mib_of_stack(self):   # #1701
        """python:alpine, the app's image, gives a thread 1 MiB of stack (CPython built with THREAD_STACK_SIZE=0x100000).
        The parser ran out of it at about 8,000 levels, which ended the receiver (and the all-in-one image's app with
        it). Signed or with a bearer secret, such a body is answered 400 before anything parses it, and the receiver
        goes on."""
        self.addCleanup(threading.stack_size, threading.stack_size(1 << 20))   # each request's thread, from here on
        self.queued()
        b = ('{"data":{"metrics":%s%s}}' % ("[" * 10000, "]" * 10000)).encode()
        self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 400)
        self.assertEqual(self.signed_post(b), 400)
        self.assertEqual(self.queued(), [])
        self.assertEqual(self.post(body(hae_payload()), Authorization="Bearer fictional-second-profile-secret"), 200)
        self.assertEqual(len(self.queued()), 1)

    def test_the_same_upload_sent_again_is_archived_once(self):   # #1481
        """A replayed upload (the phone's own retry, or a copy someone captured) is answered "ok", as it's kept already,
        and isn't archived or queued again; nor is one the profile's database has from before the receiver started."""
        self.queued()
        b = body({"data": {"metrics": [metric("step_count", "count", pt("2024-03-12 08:00:00", 1481))]}})
        sig = {"X-Signature": "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()}
        before = len(rx.raw_files("7"))
        self.assertEqual([self.post(b, **sig) for _ in range(3)], [200, 200, 200])
        self.assertEqual(len(rx.raw_files("7")), before + 1, "archived once")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"], "queued once")
        old = body({"data": {"metrics": [metric("step_count", "count", pt("2024-03-12 09:00:00", 1482))]}})
        store = rx.Store("7")
        store.ingest(json.loads(old), hashlib.sha256(old).hexdigest())
        rx.seen_load({"7": store})   # as the receiver starts
        self.assertEqual(self.post(old, Authorization="Bearer fictional-second-profile-secret"), 200)
        self.assertEqual(len(rx.raw_files("7")), before + 1, "one it had at start isn't archived again")
        self.assertEqual(self.queued(), [])

    def test_uploads_past_the_reads_at_once_are_answered_503(self):   # #1482
        """At most AUTH_READS (4) uploads with a right secret are read and parsed at once: another is answered 503,
        saying why, and isn't archived, so their memory is bounded as the unchecked ones' is."""
        self.queued()
        authed, most = getattr(rx, "authed", threading.BoundedSemaphore(4)), getattr(rx, "AUTH_READS", 4)
        b = body({"data": {"metrics": [metric("step_count", "count", pt("2024-03-13 08:00:00", 1482))]}})
        sig = {"X-Signature": "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()}
        before = len(rx.raw_files("7"))
        for _ in range(most):
            self.assertTrue(authed.acquire(blocking=False))
        try:
            self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 503)
            self.assertEqual(self.post(b, **sig), 503)
            self.assertEqual(len(rx.raw_files("7")), before, "not archived")
            self.assertEqual(self.queued(), [])
        finally:
            for _ in range(most):
                authed.release()
        self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 200, "taken once one is free")
        self.assertEqual(len(rx.raw_files("7")), before + 1)
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"])

    def test_a_trickling_upload_with_a_right_secret_is_cut_off_too(self):   # #1482
        """Its read holds one of the AUTH_READS: a body sent a byte at a time is cut off as an unchecked one is,
        answered 408, and its read let go."""
        from unittest import mock
        got = "still reading"
        with mock.patch.object(rx, "IDLE", 1), mock.patch.object(rx.H, "timeout", 1):   # (1 second here, for the test's sake)
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Length: 1000000\r\n"
                           "Authorization: Bearer fictional-second-profile-secret\r\n\r\n").encode())
                c.settimeout(0.3)
                for _ in range(30):   # a byte every 0.3 s for up to 9 s: never silent for the 1-second timeout
                    try:
                        c.sendall(b"{")
                    except OSError:
                        got = "closed"
                        break
                    try:
                        head = c.recv(64)
                    except (socket.timeout, TimeoutError):
                        continue
                    except OSError:
                        head = b""
                    got = int(head.split()[1]) if head else "closed"
                    break
        self.assertEqual(got, 408)
        most = getattr(rx, "AUTH_READS", 4)
        for _ in range(20):
            if self.free_reads() == most:
                break
            threading.Event().wait(0.1)
        self.assertEqual(self.free_reads(), most, "its read let go")
        self.assertEqual(self.queued(), [])

    @staticmethod
    def free_reads():
        """How many of the AUTH_READS are free: each that can be taken, taken and given back at once (#1482)."""
        authed, n = getattr(rx, "authed", None), 0
        if authed is None:
            return getattr(rx, "AUTH_READS", 4)
        while n < getattr(rx, "AUTH_READS", 4) and authed.acquire(blocking=False):
            n += 1
        for _ in range(n):
            authed.release()
        return n

    def test_the_queue_holds_where_an_upload_is_archived_not_its_body(self):   # #1482
        """However many uploads are waiting to be folded in, none of their bodies is held in memory: the worker reads
        each from raw/."""
        self.queued()
        sent = [body({"data": {"metrics": [metric("step_count", "count", pt("2024-03-14 08:00:00", 1000 + i))]}}) for i in range(3)]
        for b in sent:
            self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 200)
        q = self.queued()
        self.assertEqual(len(q), 3)
        self.assertFalse([x for item in q for x in item if isinstance(x, (bytes, bytearray, memoryview))], "no body queued")
        archived = {p for _, p in rx.raw_files("7")}
        self.assertEqual([rx.read_raw(path) for slot, path, _ in q if slot == "7" and path in archived], sent)
        store = rx.Store("7")
        self.assertTrue(rx.fold({"7": store}, q[0]), "folded in from raw/")

    def test_one_profiles_slow_uploads_dont_refuse_another_profiles(self):   # #1482
        """Of the AUTH_READS, one profile holds at most two at once: while two of its uploads are still coming in, a
        third of its own is answered 503 and another profile's is taken."""
        self.queued()
        socks = []
        try:
            for _ in range(2):   # two uploads of profile 7, each with only the start of its body sent
                c = socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10)
                socks.append(c)
                c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Length: 100000\r\n"
                           "Authorization: Bearer fictional-second-profile-secret\r\n\r\n{").encode())
            held = getattr(rx, "reads_held", lambda: 2)
            for _ in range(50):
                if held() >= 2:
                    break
                threading.Event().wait(0.1)
            b = body({"data": {"metrics": [metric("step_count", "count", pt("2024-03-15 08:00:00", 1482))]}})
            self.assertEqual(self.post(b, Authorization="Bearer fictional-second-profile-secret"), 503, "a third of its own")
            self.assertEqual(self.post(b, Authorization="Bearer fictional-first-profile-secret"), 200, "another profile's")
        finally:
            for c in socks:
                c.close()
        self.assertEqual([slot for slot, _, _ in self.queued()], [""])
        for _ in range(50):
            if self.free_reads() == getattr(rx, "AUTH_READS", 4):
                break
            threading.Event().wait(0.1)
        self.assertEqual(self.free_reads(), getattr(rx, "AUTH_READS", 4), "their reads let go once they're gone")

    # ---- refused before the body is read, and bad signatures slowed (#222)
    def setUp(self):
        rx.throttle = rx.BadSignatures()   # each test from a clean slate
        getattr(rx, "seen", {}).clear()   # (#1481) as a receiver just started: no upload taken yet

    def head_only(self, **headers):
        """Send only a request's head, its Content-Length saying 32 MB follow, and read the answer's head: a receiver
        that read the body first would never answer (the socket times out and the test fails)."""
        with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=3) as c:
            c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Type: application/json\r\n"
                       f"Content-Length: {rx.MAX_BODY}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n").encode())
            f = c.makefile("rb")
            status = int(f.readline().split()[1])
            head = {}
            while (line := f.readline().decode().strip()):
                k, _, v = line.partition(":")
                head[k.strip().lower()] = v.strip()
            return status, head

    def test_unsigned_refused_before_reading_its_body(self):
        self.assertEqual(self.head_only()[0], 401, "neither X-Signature nor a bearer secret")
        self.assertEqual(self.head_only(Authorization="Bearer ")[0], 401)
        self.assertEqual(self.head_only(Authorization="fictional-second-profile-secret")[0], 401)   # without "Bearer"
        self.assertEqual(self.head_only(Authorization="Bearer a-guess")[0], 401, "a wrong secret is known before the body")
        self.assertEqual(self.head_only()[1].get("connection"), "close", "what's left of the body is never read")
        self.assertEqual(self.queued(), [])

    def test_bad_signatures_slow_the_address(self):
        b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        good = {"X-Signature": "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()}
        bad = {"X-Signature": "sha256=" + "0" * 64}
        for _ in range(30):   # unsigned ones cost nothing now, so they don't count
            self.assertEqual(self.post(b), 401)
        for _ in range(rx.BAD_FREE):
            self.assertEqual(self.post(b, **bad), 401)
        status, head = self.head_only(**bad)
        self.assertEqual(status, 429, "the address waits: its next signed body isn't read")
        self.assertGreaterEqual(int(head["retry-after"]), 25)
        self.assertEqual(self.post(b, **good), 429, "a signed upload from it waits too, its body unread")
        self.assertEqual(self.post(b, Authorization="Bearer fictional-first-profile-secret"), 200,
                         "a right secret is known before the body, so it isn't held up")
        self.assertEqual(self.post(b, Authorization="Bearer a-guess"), 401)   # (#1221.3) counted apart, not here
        rx.throttle.fail("ip:127.0.0.1")
        self.assertGreater(rx.throttle.wait("ip:127.0.0.1"), int(head["retry-after"]), "each bad one more waits longer")
        with rx.throttle._lock:   # 15 minutes on: the address may send again
            rx.throttle._fails = {k: [t - 16 * 60 for t in v] for k, v in rx.throttle._fails.items()}
        self.assertEqual(self.post(b, **good), 200)
        self.assertEqual([slot for slot, _, _ in self.queued()], ["", "7"])

    # ---- (#1221.3) behind a reverse proxy: the caller's own address, and wrong bearer secrets counted apart
    def signed(self, good=True):
        b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        key = b"fictional-second-profile-secret" if good else b"a-guessed-secret"
        return b, {"X-Signature": "sha256=" + hmac.new(key, b, hashlib.sha256).hexdigest()}

    def test_with_no_proxy_named_every_upload_counts_by_the_address_it_comes_from(self):
        """The default, as before: X-Forwarded-For is believed from nobody, so callers can't claim to be another."""
        self.assertEqual(rx.PROXIES, [], "none named unless the settings name one")
        b, bad = self.signed(False)
        for i in range(rx.BAD_FREE):
            self.assertEqual(self.post(b, **bad, **{"X-Forwarded-For": f"203.0.113.{i + 1}"}), 401)
        b, good = self.signed()
        self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "198.51.100.7"}), 429,
                         "a claimed address changes nothing: the receiver's peer is the one counted")
        self.assertEqual(self.queued(), [])

    def test_behind_a_named_proxy_a_strangers_bad_uploads_hold_up_only_the_stranger(self):
        from unittest import mock
        with mock.patch.object(rx, "PROXIES", rx.trusted_proxies("127.0.0.1")):   # the uploads' reverse proxy
            b, bad = self.signed(False)
            for _ in range(rx.BAD_FREE):
                self.assertEqual(self.post(b, **bad, **{"X-Forwarded-For": "203.0.113.9"}), 401)
            b, good = self.signed()
            self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "203.0.113.9"}), 429, "the stranger waits")
            self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}), 429,
                             "what the stranger wrote in front of the address the proxy saw isn't believed")
            self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "198.51.100.7"}), 200,
                             "a phone uploading through the same proxy isn't held up")
            self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "198.51.100.7, 127.0.0.1"}), 200,
                             "a proxy named in front of another is passed over to the caller")
            self.assertEqual(self.post(b, **good), 200, "no forwarded address: the proxy's own, not waiting")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"], "the same upload each time: kept once (#1481)")

    def test_the_trusted_proxies_as_the_settings_give_them(self):
        nets = rx.trusted_proxies("10.0.0.5, 172.16.0.0/12, fd00::/8, not-an-address, *, 0.0.0.0/0, 10.0.0.5/8")
        self.assertEqual([str(n) for n in nets], ["10.0.0.5/32", "172.16.0.0/12", "fd00::/8"],
                         "only addresses and networks, never every address")
        for none in ("", None, 3, ["10.0.0.5"]):
            self.assertEqual(rx.trusted_proxies(none), [])

    def test_wrong_bearer_secrets_counted_apart_from_signed_uploads(self):
        b, good = self.signed()
        for _ in range(3 * rx.BAD_FREE):
            status = self.post(b, Authorization="Bearer a-guess")
        self.assertEqual(status, 429, "a guesser of bearer secrets is told to wait")
        self.assertEqual(self.post(b, **good), 200, "signed uploads from the address aren't held up by them")
        self.assertEqual(self.post(body(hae_payload()), Authorization="Bearer fictional-first-profile-secret"), 200,
                         "nor a right bearer secret")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7", ""])

    # ---- (#1221.2) bodies read before their signature is checked: a few at once, and none held open for long
    def stalled(self, n, wait=3):
        """n connections opened at once (threads and a Barrier), each sending a signed upload's head saying 32 MB
        follow and then 1 KB of it, and stalling: [status, or None for no answer within wait seconds], and the
        sockets, still open."""
        gate, socks, got = threading.Barrier(n), [None] * n, [None] * n

        def one(i):
            c = socks[i] = socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=wait)
            gate.wait()
            c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Type: application/json\r\n"
                       f"Content-Length: {rx.MAX_BODY}\r\nX-Signature: sha256={'0' * 64}\r\n\r\n").encode() + b"{" * 1024)
            try:
                line = c.makefile("rb").readline()
                got[i] = (int(line.split()[1]), line) if line else ("closed", line)
            except (socket.timeout, TimeoutError):
                got[i] = None
            except OSError:   # cut off while sending
                got[i] = ("closed", b"")
        threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return got, socks

    def test_a_flood_of_unchecked_bodies_is_answered_503(self):
        most = getattr(rx, "PREAUTH_READS", 4)
        got, socks = self.stalled(most + 6)
        try:
            self.assertEqual(sum(1 for g in got if g is None), most, f"{most} bodies read at once, the rest not: {got}")
            self.assertEqual([g[0] for g in got if g is not None], [503] * 6, got)
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=3) as c:   # what it says
                c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Length: 10\r\n"
                           f"X-Signature: sha256={'0' * 64}\r\n\r\n").encode())
                answer = c.makefile("rb").read().decode()
            self.assertIn("503", answer.splitlines()[0])
            self.assertIn("Retry-After:", answer)
            self.assertIn("Too many uploads", answer.split("\r\n\r\n", 1)[1], "a refusal says why, in plain words")
            b = body(hae_payload())
            self.assertEqual(self.post(b, Authorization="Bearer fictional-first-profile-secret"), 200,
                             "a right bearer secret is known before its body, so the flood doesn't hold it up")
        finally:
            for c in socks:
                c.close()
        b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        good = {"X-Signature": "sha256=" + hmac.new(b"fictional-second-profile-secret", b, hashlib.sha256).hexdigest()}
        for _ in range(50):   # the stalled ones gone, their reads are free again
            if self.post(b, **good) == 200:
                break
            threading.Event().wait(0.1)
        else:
            self.fail("a signed upload is still refused once the flood has gone")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["", "7"])

    def test_a_trickling_sender_is_cut_off_by_the_overall_deadline(self):
        """(#1221.2's review) A body sent a byte at a time, never silent long enough for the per-read timeout, is cut
        off once it falls behind the slowest rate a phone is allowed (after IDLE seconds' grace): answered 408 and
        closed, its pre-auth read let go. Four such trickles would otherwise keep every signed upload at 503."""
        from unittest import mock
        with mock.patch.object(rx, "IDLE", 1), mock.patch.object(rx.H, "timeout", 1):   # (1 second here, for the test's sake)
            got = [None] * getattr(rx, "PREAUTH_READS", 4)
            gate = threading.Barrier(len(got))

            def trickle(i):
                with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                    gate.wait()
                    c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Length: 1000000\r\n"
                               f"X-Signature: sha256={'0' * 64}\r\n\r\n").encode())
                    c.settimeout(0.3)
                    for _ in range(30):   # a byte every 0.3 s for up to 9 s: never silent for the 1-second timeout
                        try:
                            c.sendall(b"{")
                        except OSError:
                            got[i] = "closed"
                            return
                        try:
                            head = c.recv(64)
                        except (socket.timeout, TimeoutError):
                            continue
                        except OSError:
                            head = b""
                        got[i] = int(head.split()[1]) if head else "closed"
                        return
                    got[i] = "still reading"
            threads = [threading.Thread(target=trickle, args=(i,)) for i in range(len(got))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(got, [408] * len(got), "each trickle cut off, answered 408")
        b, good = self.signed()
        self.assertEqual(self.post(b, **good), 200, "their reads are free again")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"])

    def test_an_unchecked_body_that_never_arrives_whole_counts_as_a_bad_try(self):
        """(#1221.2's re-review) A signed upload cut off unread (too slow: 408; silent: closed) or ended by its caller
        before its body is all here (closed, or reset) counts as a bad try for its address, as one read whole and
        failing does (#222): a caller reconnecting at once is answered 429 unread after BAD_FREE of them, while a
        phone at another address behind the same named proxy still gets in."""
        from unittest import mock
        stranger = {"X-Forwarded-For": "203.0.113.9"}

        def head(c, n=1000000):
            c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\n"
                       f"Content-Length: {n}\r\nX-Signature: sha256={'0' * 64}\r\nX-Forwarded-For: 203.0.113.9\r\n\r\n").encode())

        def answer(c):
            try:
                got = c.recv(64)
            except (socket.timeout, TimeoutError):
                raise
            except OSError:
                return "closed"
            return int(got.split()[1]) if got else "closed"

        def trickle():   # a byte every 0.3 s: cut off as too slow
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                head(c)
                c.settimeout(0.3)
                for _ in range(30):
                    try:
                        c.sendall(b"{")
                        return answer(c)
                    except (socket.timeout, TimeoutError):
                        continue
                    except OSError:
                        return "closed"
                return "still reading"

        def silent():   # nothing after the head: cut off at the handler's timeout (408 here, as IDLE is that too)
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                head(c)
                return answer(c)

        def almost(reset=False):   # all but the last byte, then gone
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                head(c, 4096)
                c.sendall(b"{" * 4095)
                if reset:
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
                return "sent"
        with mock.patch.object(rx, "PROXIES", rx.trusted_proxies("127.0.0.1")), \
                mock.patch.object(rx, "IDLE", 1), mock.patch.object(rx.H, "timeout", 1):
            tries = [trickle, silent, almost, lambda: almost(True)]
            said = [tries[i % 4]() for i in range(rx.BAD_FREE)]
            self.assertEqual([said[i] for i in range(0, rx.BAD_FREE, 4)], [408] * len(range(0, rx.BAD_FREE, 4)), said)
            self.assertTrue(all(said[i] in (408, "closed") for i in range(1, rx.BAD_FREE, 4)), said)
            for _ in range(50):   # (the server notes the last ones as their connections end)
                if rx.throttle.wait("ip:203.0.113.9"):
                    break
                threading.Event().wait(0.1)
            b, good = self.signed()
            self.assertEqual(self.post(b, **good, **stranger), 429, "the caller's next signed upload waits, unread")
            self.assertEqual(self.head_only(**{"X-Signature": "sha256=" + "0" * 64, **stranger})[0], 429)
            self.assertEqual(self.post(b, **good, **{"X-Forwarded-For": "198.51.100.7"}), 200,
                             "a phone at another address isn't held up")
        self.assertEqual([slot for slot, _, _ in self.queued()], ["7"])

    def test_a_silent_upload_counts_as_a_bad_try(self):
        """(#1221.2's re-review) A signed upload that goes silent after its head, closed at the handler's timeout long
        before it could fall behind the rate (IDLE left at 30 seconds), is counted as a bad try for its address too."""
        from unittest import mock
        for _ in range(rx.BAD_FREE - 1):
            rx.throttle.fail("ip:127.0.0.1")
        self.assertEqual(rx.throttle.wait("ip:127.0.0.1"), 0)
        self.assertEqual(rx.IDLE, 30)
        with mock.patch.object(rx.H, "timeout", 1):
            with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10) as c:
                c.sendall(("POST /ingest HTTP/1.1\r\nHost: receiver\r\nContent-Length: 1000000\r\n"
                           f"X-Signature: sha256={'0' * 64}\r\n\r\n").encode() + b"{" * 100)
                self.assertEqual(c.recv(64), b"", "closed, unanswered, at the handler's timeout")
        for _ in range(50):   # (counted as its handler ends)
            if rx.throttle.wait("ip:127.0.0.1"):
                break
            threading.Event().wait(0.1)
        b, good = self.signed()
        self.assertEqual(self.post(b, **good), 429, "the tenth bad try: the address waits")

    def test_a_slow_sender_is_cut_off(self):
        self.assertEqual(getattr(rx.H, "timeout", None), 30, "a connection that sends nothing for 30 seconds is closed")
        from unittest import mock
        with mock.patch.object(rx.H, "timeout", 1):   # (1 second here, for the test's sake)
            got, socks = self.stalled(getattr(rx, "PREAUTH_READS", 4), wait=6)
            for c in socks:
                c.close()
        self.assertEqual([g and g[0] for g in got], ["closed"] * len(got), "each stalled body cut off by the receiver")


class Offsets(unittest.TestCase):   # #1482
    def test_only_ascii_offsets_are_remembered(self):
        """Health Auto Export's dates end in an offset, "-0500": only those of four ASCII digits are remembered, so
        offsets in other digits (which int() reads too) can't fill the memory, one by one."""
        self.assertEqual(ah._when("2024-03-09 08:00:00 -0500").utcoffset().total_seconds(), -5 * 3600)
        n = len(ah._ZONES)
        for i in range(10000):
            ah._when("2024-03-09 08:00:00 +" + "".join(chr(0x660 + int(d)) for d in f"{i:04d}"))   # Arabic-Indic digits
        self.assertLessEqual(len(ah._ZONES), n)


class SaysWhenItWrote(Base):
    """(#1619) Once it writes a slot's summary, the receiver says when, in receiver-status.json beside the secrets (the
    folder the app and it necessarily share), so the app can tell when it reads another watch folder than the one
    written. Only slots and times; merged with what's there; a folder it can't write doesn't fail the upload."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        keys = os.path.join(self.dir, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(keys))
        p = mock.patch.object(rx, "KEYS_FILE", keys)
        p.start()
        self.addCleanup(p.stop)
        self.status = os.path.join(self.dir, "keys", "receiver-status.json")

    def said(self):
        with open(self.status, "rb") as f:
            raw = f.read()
        self.assertEqual(raw[:4], b"SGE1", "the status file is sealed like everything the receiver writes")
        return json.loads(rx.crypto.unseal(raw))

    def test_sealed_and_an_old_plain_one_is_read_then_replaced_sealed(self):
        with open(self.status, "w") as f:
            json.dump({"version": 1, "slots": {"": 1700000000, "9": 1700000001}}, f)   # as the version before wrote it
        self.assertEqual(rx._said_slots(), {"": 1700000000, "9": 1700000001})
        rx.said_written({"7": 1700000002})
        self.assertEqual(self.said()["slots"], {"": 1700000000, "9": 1700000001, "7": 1700000002})
        self.assertEqual(rx._said_slots()["7"], 1700000002)
        # sealed but damaged: nothing is read from it
        with open(self.status, "r+b") as f:
            f.seek(-3, 2)
            f.write(b"xyz")
        self.assertEqual(rx._said_slots(), {})

    def test_written_after_the_summary(self):
        import time
        self.ingest(hae_payload())
        before = time.time()
        rx.settle({"": self.store}, {""})
        self.assertTrue(os.path.isfile(rx.summary_file("")))
        said = self.said()
        self.assertEqual(set(said), {"version", "slots"})
        self.assertEqual((said["version"], list(said["slots"])), (1, [""]))
        self.assertIsInstance(said["slots"][""], int)
        self.assertGreaterEqual(said["slots"][""], int(before))
        self.assertGreaterEqual(said["slots"][""], int(os.path.getmtime(rx.summary_file(""))))
        # another slot: merged with what's there, the first slot's time kept
        other = rx.Store("7")
        b = body(hae_payload())
        other.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        rx.settle({"": self.store, "7": other}, {"7"})
        self.assertEqual(sorted(self.said()["slots"]), ["", "7"])
        self.assertEqual(self.said()["slots"][""], said["slots"][""])
        self.assertEqual([n for n in os.listdir(os.path.dirname(self.status)) if n.endswith(".tmp")], [])   # renamed into place
        # a file that isn't the receiver's shape: written again with what it knows
        with open(self.status, "w") as f:
            f.write("not json")
        rx.settle({"7": other}, {"7"})
        self.assertEqual(list(self.said()["slots"]), ["7"])
        # its slot deleted (the profile deleted in the app, #588): its time goes too
        rx._delete_slot({"7": other}, "7")
        self.assertEqual(self.said()["slots"], {})

    def test_each_slot_its_own_time(self):
        """(review) Each slot's time is taken when its own summary is written, not once after all of them: a slow
        settle with many slots would otherwise date the first ones later than their summaries."""
        from unittest import mock
        other = rx.Store("7")
        b = body(hae_payload())
        other.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        self.ingest(hae_payload())
        clock = iter(range(1800000000, 1900000000, 1000))
        with mock.patch.object(rx.time, "time", lambda: next(clock)):
            rx.settle({"": self.store, "7": other}, {"", "7"})
        said = self.said()["slots"]
        self.assertLess(said[""], said["7"], said)

    def test_a_status_file_it_cant_read_doesnt_stop_uploads(self):
        """(review) A status file nested past the parser's depth (or too big to read) is logged, quietly, and never
        escapes: not from settle (it would end the worker thread, and no upload after it would be folded in), not
        from a deleted slot's sweep, and not as the receiver starts (said_prune: a restart loop)."""
        import contextlib, io
        with open(self.status, "w") as f:
            f.write("[" * 200000)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.ingest(hae_payload())
            rx.settle({"": self.store}, {""})
            rx.said_prune()
            other = rx.Store("7")
            b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
            other.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
            rx.settle({"": self.store, "7": other}, {"7"})   # the next upload is still folded in and written
            rx._delete_slot({"7": other}, "7")
        self.assertTrue(os.path.isfile(rx.summary_file("")))
        self.assertNotIn("Traceback", out.getvalue())
        self.assertIn("summary written: 7", out.getvalue())

    def test_at_start_only_slots_with_a_summary_here(self):
        """A slot whose summary isn't here any more (a restore without it, #227) leaves the file as the receiver
        starts, so the app doesn't take it for one written elsewhere; one with its summary stays."""
        self.ingest(hae_payload())
        rx.settle({"": self.store}, {""})
        rx.crypto.write_file(self.status, json.dumps({"version": 1, "slots": {"": 1700000000, "9": 1700000000}}).encode())
        rx.said_prune()
        self.assertEqual(self.said()["slots"], {"": 1700000000})
        before = os.path.getmtime(self.status)
        rx.said_prune()   # nothing to drop: not written again
        self.assertEqual(os.path.getmtime(self.status), before)

    def test_a_folder_it_cant_write_doesnt_fail_the_upload(self):
        import contextlib, io
        from unittest import mock
        os.makedirs(self.status)   # where the file goes, a folder: it can't be written there
        self.ingest(hae_payload())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rx.settle({"": self.store}, {""})
        self.assertTrue(os.path.isfile(rx.summary_file("")), "the summary is written all the same")
        self.assertIn("summary written: first profile", out.getvalue())
        self.assertIn("couldn't say when it wrote", out.getvalue())
        self.assertNotIn("Traceback", out.getvalue())
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.status))), ["receiver-status.json"])   # no temporary file left
        # and a write that fails part way (a full disk) leaves none behind either
        os.rmdir(self.status)
        real = os.replace

        def full(src, dst):
            if dst == self.status:
                raise OSError(28, "No space left on device")
            return real(src, dst)
        with mock.patch.object(rx.os, "replace", full), contextlib.redirect_stdout(io.StringIO()) as out:
            rx.settle({"": self.store}, {""})
        self.assertIn("couldn't say when it wrote", out.getvalue())
        self.assertEqual(os.listdir(os.path.dirname(self.status)), [])


class SaysWhenItReceived(Base):
    """(#1914) The time of the phone's last upload that changed anything, noted by the receiver beside the slot's
    summary (received.json, sealed: {"version": 1, "received": unix time}), for Sources' "Received" and the records
    page's "synced". Only an upload sets it: a summary written again without one (a settle with nothing folded in, a
    catch-up, --reprocess, a re-encryption, a restore) leaves it. Where there's none (a restore, which sets public/
    aside, or data from before), the receiver's start notes its newest archived upload's time, never its own."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        p = mock.patch.object(rx, "live_slots", lambda: {"", "7"})
        p.start()
        self.addCleanup(p.stop)

    def note(self, slot=""):
        with open(rx.received_file(slot), "rb") as f:
            raw = f.read()
        self.assertEqual(raw[:4], b"SGE1", "sealed like everything the receiver writes")
        return json.loads(rx.crypto.unseal(raw))

    def upload(self, stores, slot, p):
        b = body(p)
        path = rx._archive(b, slot)[1]
        return rx.fold(stores, (slot, path, hashlib.sha256(b).hexdigest()))

    def later(self, by):
        from unittest import mock
        real = rx.time.time
        return mock.patch.object(rx.time, "time", lambda: real() + by)

    def test_an_upload_sets_it(self):
        import time
        stores = {"": self.store}
        before = int(time.time())
        self.assertTrue(self.upload(stores, "", hae_payload()))
        self.assertFalse(os.path.exists(rx.received_file("")), "not before its summary is written")
        with self.later(30):   # the summary written a while after the upload came: the upload's time
            rx.settle(stores, {""})
        got = self.note()
        self.assertEqual(set(got), {"version", "received"})
        self.assertEqual(got["version"], 1)
        self.assertIsInstance(got["received"], int)
        self.assertTrue(before <= got["received"] <= int(time.time()), (before, got))
        self.assertEqual(os.path.dirname(rx.received_file("")), os.path.dirname(rx.summary_file("")))
        # another profile's slot: its own note, beside its own summary
        self.assertTrue(self.upload(stores, "7", hae_payload()))
        rx.settle(stores, {"7"})
        self.assertEqual(os.path.dirname(rx.received_file("7")), os.path.dirname(rx.summary_file("7")))
        self.assertGreaterEqual(self.note("7")["received"], got["received"])
        # one that changes nothing (the phone app's test upload, the same one sent again): no new readings
        with self.later(600):
            self.assertFalse(self.upload(stores, "", {"source": "health_connect", "test": True}))
            self.assertFalse(self.upload(stores, "", hae_payload()))
            rx.settle(stores, set())
        self.assertEqual(self.note(), got)
        # deleted with its slot (the profile deleted, #588)
        rx._delete_slot(stores, "")
        self.assertFalse(os.path.exists(rx.received_file("")))

    def test_a_summary_written_again_without_an_upload_leaves_it(self):
        stores = {"": self.store}
        self.upload(stores, "", hae_payload())
        rx.settle(stores, {""})
        got = self.note()
        with self.later(3600):
            rx.settle(stores, {""})          # a settle with nothing folded in (as a test calls it, or a sweep)
            self.store.write_summary()        # a cycle sweep, a start's catch-up
            rx.crypto.write_file(rx.summary_file(""), rx.crypto.read_file(rx.summary_file("")))   # re-sealed
            rx.received_start(self.store)     # the start: there's one already
            rx.reprocess()                    # --reprocess: every upload folded in again
        self.assertEqual(self.note(), got)

    def test_none_there_the_newest_archived_upload(self):
        """A restore sets public/ aside and writes the summary again from the backup's data; a receiver from before
        this wrote none. At start, the newest upload archived is the time noted, not the time it starts."""
        from unittest import mock
        stores = {"": self.store}
        self.upload(stores, "", hae_payload())
        rx.settle(stores, {""})
        got = self.note()
        os.remove(rx.received_file(""))
        with self.later(3600):
            self.store.write_summary()
            rx.received_start(self.store)
        self.assertEqual(self.note(), got)
        # nothing archived (only a summary): none noted, so the app reads the summary's time as before
        os.remove(rx.received_file(""))
        with mock.patch.object(rx, "raw_files", lambda slot="": []):
            rx.received_start(self.store)
        self.assertFalse(os.path.exists(rx.received_file("")))

    def test_an_upload_folded_but_not_settled_before_a_restart(self):
        """(review) The receiver stopped after folding an upload in but before writing its summary: at the next start
        its catch-up folds it in again from raw/, and the note takes that upload's time (never the start's), not the
        time an earlier upload left there."""
        from datetime import datetime, timedelta, timezone
        stores = {"": self.store}
        b = body(hae_payload())
        path = rx._archive(b, "")[1]
        hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)   # the earlier upload, archived an hour ago
        old = os.path.join(self.dir, "raw", hour_ago.strftime("%Y/%m/%d"), hour_ago.strftime("%H%M%S%f") + "-" + os.path.basename(path).split("-", 1)[1])
        os.makedirs(os.path.dirname(old), exist_ok=True)
        os.replace(path, old)
        rx.fold(stores, ("", old, hashlib.sha256(b).hexdigest()))
        rx.settle(stores, {""})
        first = self.note()["received"]
        self.assertEqual(first, rx.archived_at("", old))
        # the next upload, folded in, and the receiver stops before its settle
        b2 = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        path2 = rx._archive(b2, "")[1]
        self.assertTrue(rx.fold(stores, ("", path2, hashlib.sha256(b2).hexdigest())))
        rx.heard.clear()   # what was in memory goes with the receiver
        with self.later(3600):   # the start, an hour on, as the main loop does it
            store = rx.Store("")
            self.assertTrue(store.catch_up())
            store.save(); store.write_summary()
            rx.received_start(store)
        self.assertEqual(self.note()["received"], rx.archived_at("", path2))
        self.assertGreater(self.note()["received"], first)
        # the start after it: nothing new folded in, the note stays
        got = self.note()
        with self.later(7200):
            store = rx.Store("")
            store.catch_up()
            rx.received_start(store)
        self.assertEqual(self.note(), got)

    def test_a_note_it_cant_write_doesnt_fail_the_upload(self):
        import contextlib, io
        os.makedirs(rx.received_file(""))   # a folder where the note goes
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.upload({"": self.store}, "", hae_payload())
            rx.settle({"": self.store}, {""})
            rx.received_start(self.store)
        self.assertIn("summary written: first profile", out.getvalue())
        self.assertNotIn("Traceback", out.getvalue())


class Limits(unittest.TestCase):
    """The receiver's connections, the room an upload needs on disk and the memory its parse would take."""
    KEY = b"fictional-limits-secret"

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="rx-limits-", dir=TMP)
        rx.DATA = cls.dir
        rx.SECRET_FILE = os.path.join(cls.dir, "no-install-secret")
        rx.KEYS_FILE = os.path.join(cls.dir, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(rx.KEYS_FILE))
        crypto.write_file(rx.KEYS_FILE, json.dumps({"legacy": False, "profiles": [
            {"profile": 1, "slot": "", "secret": cls.KEY.decode()}]}).encode())

    def serve(self, **patches):
        from unittest import mock
        for k, v in patches.items():
            p = mock.patch.object(rx, k, v)
            p.start()
            self.addCleanup(p.stop)
        srv = rx.Server(("127.0.0.1", 0), rx.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return srv.server_address[1]

    def health(self, port):
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            c.sendall(b"GET /healthz HTTP/1.1\r\nHost: receiver\r\nConnection: close\r\n\r\n")
            return int(c.recv(64).split()[1])

    def test_no_more_connections_than_the_most_are_held_open(self):
        port = self.serve(MOST_CONNECTIONS=3)
        held = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(3)]
        try:
            for c in held:   # each is taken by its own thread once it has said something
                c.sendall(b"GET /healthz HTTP/1.1\r\n")
            time.sleep(0.3)
            with socket.create_connection(("127.0.0.1", port), timeout=5) as extra:
                try:
                    extra.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n")
                    first = extra.recv(64)
                except OSError:
                    first = b""
                self.assertEqual(first, b"", "a fourth connection was answered")
            held.pop().close()
            for _ in range(50):   # its place is given back once its thread ends
                try:
                    if self.health(port) == 204:
                        break
                except (OSError, IndexError, ValueError):
                    pass
                time.sleep(0.1)
            else:
                self.fail("a place given up was never given to another")
        finally:
            for c in held:
                c.close()

    def test_a_head_sent_a_byte_at_a_time_is_cut_off_within_the_head_time(self):
        port = self.serve(HEAD_SECONDS=1)
        started, closed = time.monotonic(), False
        with socket.create_connection(("127.0.0.1", port), timeout=10) as c:
            c.settimeout(0.2)
            for _ in range(40):   # a byte every 0.2 s, never silent for IDLE
                try:
                    c.sendall(b"G")
                    if c.recv(64) == b"":
                        closed = True
                        break
                except (socket.timeout, TimeoutError):
                    continue
                except OSError:
                    closed = True
                    break
        self.assertTrue(closed, "the head was still being waited for")
        self.assertLess(time.monotonic() - started, 4)

    def test_a_slow_body_after_its_head_is_still_paced_by_the_body_rules(self):
        """The head's time ends with the head: a body sent over longer than HEAD_SECONDS still arrives."""
        port = self.serve(HEAD_SECONDS=1)
        b = body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]})
        with socket.create_connection(("127.0.0.1", port), timeout=10) as c:
            c.sendall(("POST /ingest HTTP/1.1\r\nHost: r\r\nContent-Length: %d\r\nAuthorization: Bearer %s\r\n\r\n"
                       % (len(b), self.KEY.decode())).encode())
            time.sleep(1.5)
            c.sendall(b)
            self.assertEqual(int(c.recv(64).split()[1]), 200)

    def test_connections_refused_for_the_most_are_logged_once_in_a_while_not_each(self):
        import contextlib, io
        port = self.serve(MOST_CONNECTIONS=1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            first = socket.create_connection(("127.0.0.1", port), timeout=5)
            first.sendall(b"GET /healthz HTTP/1.1\r\n")
            time.sleep(0.2)
            for _ in range(20):
                socket.create_connection(("127.0.0.1", port), timeout=5).close()
            time.sleep(0.3)
        first.close()
        lines = [x for x in out.getvalue().splitlines() if "too many connections" in x]
        self.assertEqual(len(lines), 1, lines)

    def post(self, port, b, wait=5):
        with socket.create_connection(("127.0.0.1", port), timeout=wait) as c:
            c.sendall(("POST /ingest HTTP/1.1\r\nHost: r\r\nContent-Length: %d\r\nAuthorization: Bearer %s\r\n\r\n"
                       % (len(b), self.KEY.decode())).encode() + b)
            return c.recv(2048).decode("latin-1")

    def test_an_upload_is_refused_503_when_the_disk_is_nearly_full(self):
        from unittest import mock
        port = self.serve()
        before = len(rx.raw_files(""))
        full = shutil._ntuple_diskusage(100 * 1024 ** 3, 100 * 1024 ** 3 - 1024, 1024)
        with mock.patch.object(rx.shutil, "disk_usage", return_value=full):   # weakened: the real disk's free room isn't ours to fill
            answer = self.post(port, body({"source": "health_connect", "timezone": "UTC", "daily_totals": [{"date": "2024-03-09", "steps": 10}]}))
        self.assertTrue(answer.startswith("HTTP/1.0 503") or answer.startswith("HTTP/1.1 503"), answer[:40])
        self.assertIn("Retry-After", answer)
        self.assertEqual(len(rx.raw_files("")), before, "kept though the disk was full")

    def test_an_upload_whose_parse_would_take_too_much_memory_is_refused_before_it_is_parsed(self):
        from unittest import mock
        port = self.serve()
        big = b'{"daily_totals":[' + b"[]," * 5_000_000 + b"[]]}"   # few bytes, very many objects
        before = len(rx.raw_files(""))
        with mock.patch.object(rx.json, "loads", side_effect=AssertionError("parsed")), \
                mock.patch.object(rx, "strict_json", side_effect=AssertionError("parsed")):   # weakened: only to prove nothing parses it
            answer = self.post(port, big, wait=30)
        self.assertRegex(answer, r"^HTTP/1\.[01] 413", answer[:60])
        self.assertEqual(len(rx.raw_files("")), before)

    def test_a_large_upload_of_real_readings_is_still_taken(self):
        port = self.serve()
        rows = [{"uuid": f"u{i}", "bpm": 60 + i % 40, "time": "2026-12-01T10:00:00Z"} for i in range(60000)]   # about 4 MB
        answer = self.post(port, body({"source": "health_connect", "timezone": "UTC", "heart_rate": rows}), wait=30)
        self.assertRegex(answer, r"^HTTP/1\.[01] 200", answer[:60])

    def test_the_largest_uploads_of_real_readings_are_taken(self):
        """Health Auto Export's minute heart rates and the Life Dashboard apps' heart rate samples, each as large as an
        upload may be: the memory estimate counts about 20 times their size, the real peak is 5 to 9 times."""
        port = self.serve()
        hae, n, size = [], 0, 0
        while size < rx.MAX_BODY - 1_000_000:
            hae.append('{"Min":%d,"Max":%d,"Avg":%d,"date":"2024-%02d-%02d %02d:%02d:00 -0500","source":"Fictional Watch"}'
                       % (58 + n % 9, 61 + n % 9, 60 + n % 9, 1 + n // 43200 % 12, 1 + n // 1440 % 28, n // 60 % 24, n % 60))
            size += len(hae[-1]) + 1
            n += 1
        b = ('{"data":{"metrics":[{"name":"heart_rate","units":"count/min","data":[' + ",".join(hae) + "]}]}}").encode()
        self.assertGreater(len(b), 31 * 1024 ** 2)
        self.assertLessEqual(rx.importers_common.json_cost_bytes(b), rx.PARSE_MEMORY)
        self.assertRegex(self.post(port, b, wait=120), r"^HTTP/1\.[01] 200")
        rows, i, size = [], 0, 0
        while size < rx.MAX_BODY - 1_000_000:
            rows.append('{"uuid":"hr-%d","bpm":%d,"time":"2024-%02d-%02dT%02d:%02d:00Z","source":"Fictional Watch"}'
                        % (i, 60 + i % 40, 1 + i // 43200 % 12, 1 + i // 1440 % 28, i // 60 % 24, i % 60))
            size += len(rows[-1]) + 1
            i += 1
        b = ('{"source":"health_connect","timezone":"UTC","heart_rate":[' + ",".join(rows) + "]}").encode()
        self.assertGreater(len(b), 31 * 1024 ** 2)
        self.assertLessEqual(rx.importers_common.json_cost_bytes(b), rx.PARSE_MEMORY)
        self.assertRegex(self.post(port, b, wait=120), r"^HTTP/1\.[01] 200")


class QuietLog(Base):
    """An upload that doesn't fold in, a snapshot that can't be saved and an earlier upload that can't be read are
    logged without a traceback or the exception's message, which can quote what the upload held (#592)."""
    SECRET = "Truvada 200mg HIV clinic 412"   # what a payload held, quoted in the exception's message

    def logged(self, fn):
        import contextlib, io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            fn()
        return out.getvalue() + err.getvalue()

    def failing(self, *a, **k):
        raise ValueError(f"could not convert string to float: '{self.SECRET}'")

    def check(self, text, says):
        self.assertIn(says, text)
        self.assertIn("ValueError at test_receiver_hae.py:", text, "its type and where, to find the bug by")
        self.assertNotIn(self.SECRET, text)
        self.assertNotIn("Traceback", text)

    def test_a_bad_upload_logged_without_what_it_held(self):
        from unittest import mock
        b = body(hae_payload())
        with mock.patch.object(rx.Store, "ingest", self.failing), mock.patch.object(rx, "live_slots", lambda: {""}):
            text = self.logged(lambda: rx.fold({"": self.store}, ("", rx._archive(b, "")[1], hashlib.sha256(b).hexdigest())))
        self.check(text, "FAILED to process payload")
        with mock.patch.object(rx.Store, "save", self.failing), mock.patch.object(rx, "cycle_sweep", self.failing):
            text = self.logged(lambda: rx.settle({"": self.store}, {""}))
        self.check(text, "FAILED to save first profile")
        self.check(text, "FAILED the cycle records' sweep")
        rx.archive(b)   # an earlier upload, read again when the receiver starts: skipped, quietly
        with mock.patch.object(rx.Store, "ingest", self.failing):
            text = self.logged(lambda: rx.Store().catch_up())
        self.check(text, "skip")

    def test_a_unit_it_cant_convert_logged_only_if_it_looks_like_one(self):
        self.assertEqual(rx.unit_shown("furlongs/fortnight"), "(not shown)")   # longer than a unit
        self.assertEqual(rx.unit_shown("stone"), "'stone'")
        for odd in (self.SECRET, "my note: dizzy", None, 3, ["mg"]):
            self.assertEqual(rx.unit_shown(odd), "(not shown)")

    def test_an_error_answering_logged_without_a_traceback(self):
        srv = rx.Server(("127.0.0.1", 0), rx.H)
        try:
            try:
                self.failing()
            except ValueError:
                text = self.logged(lambda: srv.handle_error(None, ("127.0.0.1", 1)))
        finally:
            srv.server_close()
        self.check(text, "FAILED to answer 127.0.0.1")


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, True)
