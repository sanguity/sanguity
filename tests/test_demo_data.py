#!/usr/bin/env python3
"""The demo fills every page (#1176, demo mode 5): demo/generate.py writes the demo profile's own parts in an export's
shapes (the journal with its photos, own medications, plan years, bills, family entries, an insurance plan with its
card photos, follow-ups, records requests), each one export.check_parts takes, with its last day today or tomorrow,
and the same bytes for the same --end; and its own settings (About this person, the emergency card, a key document
mark, a symptom group) in demo-profile.json, each one settings.from_file keeps, settings.json staying the setup build's.

  pip install -r requirements-dev.txt
  python3 tests/test_demo_data.py
"""
import atexit, hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-data-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"))
sys.path.insert(0, ROOT)

from unittest import mock   # noqa: E402

from server import accounts, atrest, config, costplan, crypto, db as dbm, demo, docrules, documents, edits, export, followups, insurance, journal_photos, look, medications, oop, problems, profiles as prof, records, settings, supply, visitprep, watch_store, whats_new   # noqa: E402

GENERATOR = os.path.join(ROOT, "demo", "generate.py")


def generate(out, end, *flags):
    """The demo written by its generator into out (its watch summary into out/watch), as data.json gives it."""
    subprocess.run([sys.executable, "-I", GENERATOR, out, "--end", end, *flags, "--watch", os.path.join(out, "watch")],
                   check=True, stdout=subprocess.DEVNULL)
    with open(os.path.join(out, "data.json"), encoding="utf-8") as f:
        return json.load(f)


def tree_hashes(path):
    """{each file's path under path: its sha256}"""
    out = {}
    for root, _, files in os.walk(path):
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, path)] = hashlib.sha256(f.read()).hexdigest()
    return out


class Generator(unittest.TestCase):
    def test_every_part_is_filled(self):
        data = generate(os.path.join(TMP, "g1"), "2026-11-15")
        got = export.check_parts(data)
        for part in export.PARTS + ("insurance",):   # a part added to PARTS later fails here until the demo fills it
            self.assertTrue(got[part], part)
        self.assertEqual({b["kind"] for _, b in got["journal"]}, {"note", "symptom", "side_effect", "mood"})
        self.assertEqual(export.brings(data)["photos"], 2)
        self.assertEqual((len(got["costPlans"]), len(got["costBills"]), len(got["insurance"])), (2, 2, 1))
        self.assertEqual(sorted(b["status"] for _, b in got["requests"]), ["received", "waiting"])
        self.assertEqual(sorted(b["done"] for _, b in got["followups"]), [False, True])
        self.assertEqual(sorted(b["status"] for _, b in got["appeals"]), ["decided", "decided", "sent"])   # (#1673; claim appeals 3: the stay bill's dispute, owner OK 2026-12-18)
        self.assertEqual(got["insurance"][0][1]["appeals"], "aca")   # (#1673) the card's Appeal rules
        # (visit-prep 8) a prep before the next visit and one after a past one
        self.assertEqual([len(b["items"]) for _, b in got["prep"]], [5, 2])
        self.assertEqual(got["prep"][0][0]["appt"]["ident"], visitprep.ident(data["upcoming"][0]))
        self.assertEqual([(b["med"], b["usual_days"], len(b["counts"])) for _, b in got["supply"]],
                         [("acyclovir", 30, 0), ("ondansetron", None, 1)])   # (refill 8, #1667) the three bases

    def test_photos_are_pictures_the_app_keeps(self):
        out = os.path.join(TMP, "g2"); data = generate(out, "2026-11-15")
        names = [p["file"] for e in data["journal"] for p in e.get("photos") or []] + \
                [x[s] for x in data["insurance"] for s in ("front", "back")]
        self.assertEqual(len(names), 4)
        for n in names:
            with open(os.path.join(out, n), "rb") as f:
                raw = f.read()
            self.assertEqual(journal_photos.strip(raw)[1], "png", n)
            self.assertLess(len(raw), 64 * 1024, n)

    def test_same_output_for_the_same_end(self):
        a, b = os.path.join(TMP, "g3a"), os.path.join(TMP, "g3b")
        generate(a, "2026-11-15"); generate(b, "2026-11-15")
        self.assertEqual(tree_hashes(a), tree_hashes(b))   # every file, PNGs and demo-profile.json included

    def test_waiting_for_yous_examples_change_nothing_before_them(self):
        """(#1671) What the demo has for Sources → Waiting for you is added after everything else: each earlier event keeps
        its id (EARLIER, of the demo without them; new when the demo's own story changes), and the latest lab day, whose
        results the Overview reads, stays the full draw it was; no visit is ahead, which would head Recent activity."""
        EARLIER, LATEST = (315, "34f4711d6db74e8f"), {
            "Automated Abs Neutrophil Cnt": 4.25, "Hemoglobin": 14.3, "Lymphocytes Absolute": 1.58, "Platelet Count":
            259, "WBC": 6.9, "ALT": 24, "AST": 21, "Total Bilirubin": 0.6, "Creatinine": 0.93, "Potassium, Blood":
            4.2, "Sodium, Blood": 140}
        data = generate(os.path.join(TMP, "g-waiting"), "2026-12-11", "--unit-question")
        events = sorted(data["events"], key=lambda e: e["id"])
        added = [e for e in events if (e.get("key") or "").startswith("demo:")][-3:]
        self.assertEqual([e["key"] for e in added], ["demo:message:ahead", "demo:labitem:bili-umol", "demo:labday:bili-umol"])
        earlier = [[e["id"], e["t"], e["k"], e["title"]] for e in events if e not in added]
        self.assertEqual((len(earlier), hashlib.sha256(json.dumps(earlier).encode()).hexdigest()[:16]), EARLIER)
        self.assertGreater(added[0]["id"], earlier[-1][0])
        days = sorted((e["t"][:10], e["title"]) for e in events if e["k"] == "lab")
        self.assertEqual(days[-1], ("2026-11-12", "11 lab results"))
        self.assertLess(added[2]["t"], days[-1][0], "the lone result before it")
        self.assertEqual({s["name"]: s["pts"][-1][1] for s in data["labs"] if s["pts"][-1][0][:10] == days[-1][0]}, LATEST)
        self.assertEqual([e["k"] for e in events if e["t"][:10] > "2026-12-11"], ["auto_msg"])
        plain = generate(os.path.join(TMP, "g-plain"), "2026-12-11")   # the setup build's: without the unit question, the rest the same
        self.assertEqual(sorted(plain["events"], key=lambda e: e["id"]), events[:-2])
        self.assertEqual(plain["labs"], [s for s in data["labs"] if s["unit"] != "umol/L"])
        self.assertEqual({k: v for k, v in data["details"].items() if k in plain["details"]}, plain["details"])
        self.assertEqual({k: v for k, v in plain.items() if k not in ("events", "details", "labs")},
                         {k: v for k, v in data.items() if k not in ("events", "details", "labs")})

    def test_allergies_and_conditions_for_the_visit_summary(self):   # #1373
        data = generate(os.path.join(TMP, "g-problems"), "2026-11-15")
        rows, nka, _ = problems.allergies(data)
        self.assertEqual([(r["name"], r["reactions"], r["severity"]) for r in rows], [("Penicillin", ["Rash"], "Mild")])
        self.assertEqual(sorted((c["name"], c["active"]) for c in problems.conditions(data)),
                         [("Anemia", False), ("Hodgkin lymphoma, in remission", True)])

    def test_home_readings_from_the_watch_start(self):   # #1769: blood pressure and temperature, without --big too
        out = os.path.join(TMP, "g-home"); generate(out, "2026-11-15")
        with open(os.path.join(out, "watch", "daily.json"), encoding="utf-8") as f:
            watch = json.load(f)
        first = date(2026, 11, 15) - timedelta(days=730 - 150 + 30)   # the watch's first day: a month before diagnosis
        self.assertEqual(min(p[0] for m in watch["metrics"] for p in m["pts"]), first.isoformat())
        for lst, group in (("bp_readings", "Blood pressure"), ("temp_readings", "Body temperature")):
            self.assertGreater(len(watch.get(lst) or []), 3, lst)
            self.assertGreaterEqual(min(r[0] for r in watch[lst])[:10], first.isoformat(), lst)
            self.assertTrue([m for m in watch["metrics"] if m["group"] == group and m["pts"]], group)
        stay = date(2026, 11, 15) - timedelta(days=730 - 150 - 21 - 2 * 21 - 9)   # the hospital stay's first day
        fever = [r[1] for r in watch["temp_readings"] if stay.isoformat() <= r[0][:10] <= (stay + timedelta(days=1)).isoformat()]
        self.assertTrue(fever and max(fever) >= 38.0, "a fever the day of the hospital stay")
        self.assertFalse([m["key"] for m in watch["metrics"] if m["group"] in ("Glucose", "Oxygen & breathing")], "--big's only")
        self.assertNotIn("ecg", watch)
        last = "2026-11-15T11:55:00+00:00"   # the watch's last upload, 06:55 in New York: no reading after it
        self.assertLessEqual(max(r[0] for lst in ("bp_readings", "temp_readings") for r in watch[lst]), last)
        labs = {s["name"] for s in generate(os.path.join(TMP, "g-home2"), "2026-11-15")["labs"]}
        self.assertFalse(labs & {"Blood pressure, systolic", "Temperature", "SpO2 (clinic)"}, "visit vitals stay --big's")

    def test_parts_load_with_end_tomorrow(self):
        data = generate(os.path.join(TMP, "g4"), (date.today() + timedelta(days=1)).isoformat())
        export.check_parts(data)   # raises ValueError if any entry is refused

    def test_payments_from_each_kind_of_file(self):   # (#1164, finance 6)
        import collections
        out = os.path.join(TMP, "g-pay")
        data = generate(out, "2026-11-15")
        pays = data["outOfPocket"]["payments"]
        prefixes = collections.Counter(p["key"].split(":")[0] for p in pays)
        self.assertEqual((prefixes["payments-firefly"], prefixes["payments-ofx"], prefixes["payments-qif"]), (2, 1, 1))
        self.assertEqual(set(prefixes), {"payments-csv", "payments-firefly", "payments-ofx", "payments-qif"})
        self.assertEqual([p["key"].split(":")[0] for p in pays[-4:]],
                         ["payments-firefly", "payments-firefly", "payments-ofx", "payments-qif"])
        self.assertEqual([(p["payee"], p["amount"], p["account"], p["group"]) for p in pays[-4:-2]],
                         [("Corner Pharmacy", 15.0, "HSA card", "Pharmacy")] * 2)
        self.assertEqual((pays[-2]["payee"], pays[-2]["amount"], pays[-2]["account"]),
                         ("LAKESIDE PHARMACY", 23.8, "Card …0921"))
        self.assertEqual((pays[-1]["payee"], pays[-1]["amount"], pays[-1]["group"]),
                         ("Northfield Vision Center", 60.0, "Vision"))
        raw = json.dumps(data)
        self.assertNotIn("Harbor Market", raw)
        self.assertNotIn("HARBOR MARKET", raw)
        written = [n for _, _, fs in os.walk(out) for n in fs]
        for name in ("firefly.csv", "card.ofx", "card.qif"):
            self.assertNotIn(name, written)

    def test_no_payment_looks_like_part_of_a_claim(self):   # Waiting for you's payments stay the one shown twice, whatever the day
        # (a visit's share is drawn by the day: it was over the $23.80 pharmacy purchase, and so asked about, on all but 2026-12-24)
        for end in ("2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26", "2027-01-02", "2027-02-28"):
            data = generate(os.path.join(TMP, "g-otc"), end)
            self.assertEqual(look.part_payments(oop.annotate(DB, 0, data)), [], end)   # (0: no profile's, so no marks, plans or bills)

    def test_supply_shows_all_three_bases_and_one_low(self):   # (#1667, refill 8)
        end = date(2026, 11, 15)
        data = generate(os.path.join(TMP, "g-supply"), end.isoformat())
        meds = {m["key"]: m for m in medications.history(data)}
        own = {r["med"]: r for r in data["supply"]}
        lines = data["reminders"]
        doses = data["doses"]
        est = {k: supply.count(meds[k], [r for r in lines if r["med"] == k], [d for d in doses if d["med"] == k], end, own.get(k))
               for k in ("allopurinol", "acyclovir", "ondansetron")}
        self.assertEqual({k: e["basis"] for k, e in est.items()},
                         {"allopurinol": "days", "acyclovir": "units", "ondansetron": "count"})
        self.assertEqual([k for k, e in est.items() if e["low"]], ["acyclovir"])
        self.assertEqual((est["allopurinol"]["days_left"], est["acyclovir"]["days_left"], est["ondansetron"]["end"]), (20, 5, None))
        self.assertEqual(est["acyclovir"]["other"]["basis"], "days")
        self.assertEqual(est["ondansetron"]["other"]["basis"], "days")


KEYS = {"person.birthDate", "person.sex", "person.heights", "person.bloodType", "person.contacts",
        "emergency.card", "keyDocs", "journal.groups"}


class ProfileSettings(unittest.TestCase):
    def load(self, end):
        out = os.path.join(TMP, "s-" + end); data = generate(out, end)
        return data, settings.from_file(settings.read_file(os.path.join(out, "demo-profile.json")))

    def test_profile_settings_load(self):
        data, values = self.load("2026-11-15")
        self.assertEqual(set(values), KEYS)
        doc = next(e for e in data["events"] if e["title"] == "PET/CT end of treatment (PDF)")
        self.assertEqual(list(values["keyDocs"]), [edits.key_of(doc)])
        self.assertTrue(all(values["emergency.card"]["sections"][s]["lines"]
                            for s in ("alerts", "allergies", "blood", "contacts", "medications", "conditions", "careteam", "insurance")))
        own = values["emergency.card"]["sections"]["custom-1"]
        self.assertEqual((own["heading"], own["print"], own["lock"], [x["text"] for x in own["lines"]]),
                         ("Pets at home", True, False, ["Two cats, indoors only", "Neighbour with a key: Dana Ortiz, 555-0163"]))
        self.assertEqual(values["emergency.card"]["order"][-1], "custom-1", "(#1697) a section of its own, last")

    def test_profile_settings_load_with_end_tomorrow(self):
        _, values = self.load((date.today() + timedelta(days=1)).isoformat())
        self.assertEqual(set(values), KEYS)   # from_file leaves a refused value out, so a missing key is a refusal

    def test_settings_json_stays_the_builds(self):
        out = os.path.join(TMP, "s3"); generate(out, "2026-11-15")
        self.assertEqual(set(settings.from_file(settings.read_file(os.path.join(out, "settings.json")))), {"visitWorkouts"})


DB = UID = PID = None


def setUpModule():   # one demo profile for the read-only tests: generating it takes a few seconds
    global DB, UID, PID
    dbm.init()
    DB = dbm.connect()
    atrest.check_key(DB); atrest.load_pepper(DB)
    UID = accounts.create(DB, "ada", is_admin=True, password="a long password here")[0]
    PID = demo.add(DB, UID)


class DemoProfile(unittest.TestCase):
    def test_demo_data_fills_every_page(self):
        p = export.plan(DB, PID)
        for part in export.PARTS + ("insurance",):
            self.assertTrue(p["data"].get(part), part)
        self.assertEqual((len(p["photos"]), len(p["cards"])), (2, 2))
        self.assertTrue(KEYS <= set(settings.stored(DB, "profile", PID)))
        served = json.loads(records.served(DB, PID))
        self.assertEqual([e["title"] for e in served["events"] if e.get("keyDoc")], ["PET/CT end of treatment (PDF)"])

    def test_a_prep_before_and_after(self):   # (visit-prep 8, #1668) the next visit's, and a past one's, done
        end = date.today()   # (demo.add without an end: the generator's today)
        v = visitprep.preps(DB, PID, None, end)
        self.assertEqual(v["general"]["items"], [])
        self.assertEqual(len(v["preps"]), 2)
        past, up = v["preps"]   # by their appointment's time
        self.assertEqual((up["appt"]["title"], up["status"], up["done"]), ("Follow-up visit", "upcoming", False))
        self.assertEqual([i["kind"] for i in up["items"]], ["question", "question", "note", "journal", "result"])
        self.assertFalse([i for i in up["items"] if i["private"]], "shared")
        self.assertEqual(up["items"][3]["target"]["title"], "Rash")
        self.assertEqual(up["items"][4]["target"]["name"], "Hemoglobin")
        self.assertTrue(up["items"][4]["target"]["flag"], "a result that was out of range")
        day = (end - timedelta(days=40)).isoformat()
        self.assertEqual((past["appt"]["title"], past["status"], past["done"], past["visit"]),
                         ("Office visit", "past", True, {"t": day, "title": "Office visit"}))
        self.assertEqual([i["state"] for i in past["items"]], ["asked", "not_asked"])
        self.assertTrue(past["items"][0]["answer"])
        fu = next(f for f in followups.listing(DB, PID) if f["text"] == "Repeat blood count")
        self.assertEqual(past["items"][0]["followup"], fu["id"])
        self.assertEqual(fu["about"], {"title": "Office visit", "t": day})
        served = json.loads(records.served(DB, PID))
        self.assertTrue([e for e in served["events"] if e["k"] == "visit" and e["title"] == "Office visit" and e["t"][:10] == day],
                        "the visit it was matched to is in the records")

    def test_home_readings_on_body_and_activity(self):   # #1769
        watch = watch_store.load(DB, PID)
        self.assertTrue(watch.get("bp_readings") and watch.get("temp_readings"))

    def test_documents_are_catalogued(self):   # (#1401) Kinds, tags, a From, a note, Kept at and two in the Inbox
        served = json.loads(records.served(DB, PID))
        docs = [e for e in served["events"] if e.get("doc")]
        self.assertEqual(sorted(t["name"] for t in served["docTags"]), ["Dental", "Hospital stay", "Insurance", "School forms"])
        self.assertEqual(sum(1 for e in docs if e["doc"].get("filed") is False), 2)
        self.assertEqual([e["title"] for e in docs if e["doc"]["kind"] == "key"], ["PET/CT end of treatment (PDF)"])
        self.assertTrue(any(e["doc"].get("note") for e in docs) and any(e["doc"].get("from") for e in docs))
        named = {t["id"]: t["name"] for t in served["docTags"]}
        tagged = sorted((named[t], e["doc"].get("from", "")) for e in docs for t in e["doc"]["tags"])
        self.assertEqual(tagged, [("Dental", ""), ("Hospital stay", ""), ("Insurance", "Example Health Plan"),
                                  ("Insurance", "Example Health Plan")])
        self.assertEqual([e["doc"].get("kept") for e in docs if "Dental" in (named[t] for t in e["doc"]["tags"])],
                         ["Blue folder, top drawer"])
        self.assertEqual([e["doc"].get("from") for e in docs if e["doc"].get("note")], ["Dr. Avery Lin"])

    def test_documents_have_a_rule_and_suggestions(self):   # (documents 4, #1402) the insurer's letters filed by a rule
        served = json.loads(records.served(DB, PID))
        (rule,) = served["docRules"]
        rid = rule["id"]
        self.assertEqual(served["docRules"], [{"id": rid, "label": "Example Health Plan", "on": True}])
        ins = next(t["id"] for t in served["docTags"] if t["name"] == "Insurance")
        docs = {e["title"]: e["doc"] for e in served["events"] if e.get("doc")}
        for title in ("Prior authorization approved (PDF)", "Explanation of benefits, hospital stay (PDF)"):
            self.assertEqual(docs[title]["ruled"], {"kind": rid, "from": rid, "tags": {str(ins): rid}}, title)
        self.assertEqual(docs["Lab requisition, scanned (PDF)"]["suggest"],
                         {"title": "Lakeside Family Medicine - Lab requisition", "from": "Dr. Sam Okafor"})
        self.assertEqual(docs["Pharmacy receipt (PDF)"]["suggest"], {"title": "Lakeside Pharmacy - Receipt", "from": "Lakeside Pharmacy"})
        self.assertEqual(sum(1 for d in docs.values() if d.get("ruled")), 2)
        while docrules.step(DB):   # the background run over the demo, as the live demo's OCR thread has it: no change
            pass
        again = json.loads(records.served(DB, PID))
        self.assertEqual({e["title"]: e["doc"] for e in again["events"] if e.get("doc")}, docs)

    def test_documents_are_linked(self):   # (documents 3b, #1766) a summary to its follow-up visit, an EOB to its bill; (#1673) the appeal letter to its appeal
        listed = {d["doc"]: d for d in documents.listing(DB, PID)["docs"]}
        persons = [(x["type"]) for d in listed.values() for x in d["links"] if not x.get("from")]
        self.assertEqual(sorted(persons), ["appeal", "bill", "event"])   # (#1673: the appeal letter to its appeal; owner OK 2026-12-18)
        self.assertFalse(any(x.get("gone") for d in listed.values() for x in d["links"]))
        served = json.loads(records.served(DB, PID))
        ev = {e["id"]: e for e in served["events"]}
        mine = {ev[d["events"][0]]["title"]: [x for x in d["links"] if not x.get("from")] for d in listed.values()}
        visit = ev[mine["Treatment summary (PDF)"][0]["id"]]
        summary = next(e for e in served["events"] if e["title"] == "Treatment summary (PDF)")
        self.assertEqual((visit["k"], visit["title"], visit["t"][:10]), ("visit", "Follow-up visit", summary["t"][:10]),
                         "the first follow-up visit, the day the summary was taken there")
        eob = mine["Explanation of benefits, hospital stay (PDF)"]
        self.assertEqual([x["type"] for x in eob], ["bill"])
        bill = next(b for b in costplan.bills(DB, PID) if b["id"] == eob[0]["id"])
        self.assertEqual(bill["provider"], "Northfield General Hospital", "the hospital stay's bill")
        self.assertEqual(mine["Pharmacy receipt (PDF)"], [], "nothing of its own to link")
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=? AND state='unlinked'", (PID,)).fetchone()[0], 0,
                         "the discharge papers' links from the import kept")

    def test_appeals_find_their_claims(self):   # (#1673) each by its claim's key, as the generator works it out
        served = json.loads(records.served(DB, PID))
        ev, det = {e["id"]: e for e in served["events"]}, served["details"]
        got = {a["ref"]: a for a in served["appeals"]}
        self.assertEqual(set(got), {"EX-AP-1001", "EX-AP-2207", "EX-BD-3310"})   # (claim appeals 3: the stay bill's dispute, owner OK 2026-12-18)
        denied, sent = got["EX-AP-1001"], got["EX-AP-2207"]
        self.assertEqual((det[str(denied["claim"])]["status"], denied["status"], denied["outcome"], denied["due"]),
                         ("PROVIDER_DENIED", "decided", "approved", None))
        self.assertEqual((ev[sent["claim"]]["title"], sent["status"], sent["due"]["lead"], sent["due"]["what"]),
                         ("Office visit", "sent", "Decision due by", "decide"))

    def test_the_bill_dispute_finds_its_bill(self):   # (#1673, claim appeals 3) by the bill's id, remapped by export.restore
        served = json.loads(records.served(DB, PID))
        x = next(a for a in served["appeals"] if a.get("ref") == "EX-BD-3310")
        self.assertEqual((x["of"], x["status"], x["outcome"], x["due"], x["next_level"], "billGone" in x),
                         ("bill", "decided", "partly", None, "independent", False))
        bill = next(b for b in served["oop"]["bills"] if b["id"] == x["bill"])
        self.assertEqual((bill["provider"], bill["amount"]), ("Northfield General Hospital", 1240.0), "the hospital stay's bill")
        stay = [b for b in served["oop"]["bills"] if b["provider"] == "Northfield General Hospital" and b["amount"] == 1240.0]
        self.assertEqual([b["id"] for b in stay], [x["bill"]])

    def test_add_outside_demo_keeps_no_built_day(self):   # add without end: as before #1176's reset
        self.assertIsNone(dbm.meta_get(DB, demo.BUILT_META))

    def test_photo_reader_stays_in_its_folder(self):
        folder = os.path.join(TMP, "reader"); os.makedirs(os.path.join(folder, "journal", "photos"))
        with open(os.path.join(TMP, "outside.png"), "wb") as f:
            f.write(b"x")
        os.symlink(os.path.join(TMP, "outside.png"), os.path.join(folder, "journal", "photos", "5.png"))
        os.symlink(os.path.join(TMP), os.path.join(folder, "insurance"))   # a folder of the name, pointing out
        read = demo._photo_reader(folder)
        for name in ("../outside.png", "journal/photos/../../outside.png", "/etc/passwd", "journal/photos/1.jpg",
                     "insurance/1-side.png", "journal/photos/9.png", "journal/photos/5.png", "insurance/1-front.png",
                     os.path.join(TMP, "outside.png"), "journal/photos/1.png\n", 5, None):
            self.assertIsNone(read(name), name)
        self.assertIsNone(demo._photo_reader(None)("journal/photos/1.png"))

    def test_photo_reader_reads_a_sealed_photo_in_its_folder(self):
        folder = os.path.join(TMP, "reader2"); os.makedirs(os.path.join(folder, "journal", "photos"))
        crypto.write_file(os.path.join(folder, "journal", "photos", "3.png"), b"picture")
        self.assertEqual(demo._photo_reader(folder)("journal/photos/3.png"), b"picture")

    def test_renew_keeps_todays_parts(self):
        pid = prof.create_profile(DB, "Build", owner_id=UID)
        data = generate(os.path.join(TMP, "renew"), "2026-11-15")
        with dbm.transaction(DB):
            demo.own_parts(DB, pid, data, renew=True)
        for table in ("journal", "med_entries", "cost_plans", "cost_bills", "family_entries", "insurance_plans",
                      "followups", "records_requests", "visit_preps", "visit_prep_items", "med_supply", "claim_appeals"):   # (visit-prep 8: no demo prep either; owner OK 2026-12-18; claim appeals 1, #1673: nor its appeals, owner OK 2026-12-18)
            self.assertEqual(DB.execute(f"SELECT count(*) FROM {table} WHERE profile_id=?", (pid,)).fetchone()[0], 0, table)
        self.assertGreater(DB.execute("SELECT count(*) FROM med_doses WHERE profile_id=?", (pid,)).fetchone()[0], 80)
        self.assertFalse(KEYS & set(settings.stored(DB, "profile", pid)))

    def test_failed_own_parts_take_their_photos_back(self):   # the profile stays (demo mode's reset), its photos don't
        pid = prof.create_profile(DB, "Kept", owner_id=UID)
        out = os.path.join(TMP, "failed"); data = generate(out, "2026-11-15")
        for root, _, files in os.walk(out):   # sealed, as demo._generate leaves them
            for n in files:
                with open(os.path.join(root, n), "rb") as f:
                    body = f.read()
                crypto.write_file(os.path.join(root, n), body)
        with mock.patch.object(insurance, "restore", side_effect=ValueError("refused")):
            with self.assertRaises(ValueError), dbm.transaction(DB):
                demo.own_parts(DB, pid, data, folder=out)
        left = [n for r, _, fs in os.walk(prof.profile_dir(pid)) for n in fs]
        self.assertEqual(left, [])
        self.assertEqual(DB.execute("SELECT count(*) FROM journal WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_its_adder_has_nothing_new(self):   # (whats-new 2, #1670) the demo's own import isn't news to the admin who added it
        self.assertEqual(whats_new.marker(DB, UID, PID)["import"], records.imports(DB, PID)[-1])
        self.assertEqual(whats_new.new_imports(DB, UID, PID), [])

    def test_payments_from_each_kind_of_file_are_labelled_and_matched(self):   # (#1164, finance 6)
        import collections
        served = json.loads(records.served(DB, PID))
        oop = served["oop"]["payments"]
        counts = collections.Counter(x.get("src") for x in oop)
        self.assertEqual((counts["firefly"], counts["ofx"], counts["qif"]), (2, 1, 1))
        det = served["details"]
        ev = {e["id"]: e for e in served["events"]}
        ff = [x for x in oop if x.get("src") == "firefly"]
        for x in ff:
            self.assertTrue(x.get("claim"), x)
            self.assertEqual(x.get("hsa"), "HSA", x)
            self.assertEqual(ev[x["claim"]]["k"], "claim")
            self.assertEqual(det[str(x["claim"])]["owe"], 15.0)

    def test_z_failed_add_leaves_no_photo_files(self):   # (z: runs last, and puts the shared demo back)
        global PID
        demo.remove(DB)
        with mock.patch.object(insurance, "restore", side_effect=ValueError("refused")):
            with self.assertRaises(ValueError):
                demo.add(DB, UID)
        self.assertIsNone(demo.profile_id(DB))
        left = [os.path.join(r, n) for r, _, fs in os.walk(os.path.join(config.DATA_DIR, "profiles"))
                for n in fs if os.sep + "journal" + os.sep in r or os.sep + "insurance" + os.sep in r]
        self.assertEqual(left, [])
        PID = demo.add(DB, UID)   # put the shared demo back for the other tests


if __name__ == "__main__":
    unittest.main()
