#!/usr/bin/env python3
"""A profile's activity log says what happened, and its kinds come in a few groups (#1687): every kind a profile's log
holds has words of its own on the page (a medication entry reads "removed a dose log", never just "medication"), and
never the medication's name, which the log doesn't keep; the kinds are filtered by group (Records, Imports and
downloads, Medications, Settings and the profile, Sharing and connections), the server's groups and the page's the
same, each kind in exactly one. Fictional people only.

  python3 tests/test_activity_words.py
"""
import os, re, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-activity-words-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, atrest, db as dbm, main, profiles as prof   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

H = {"X-Sanguity": "1"}
PW = "a fictional owner's long passphrase"
NEEDS_NODE = unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)


def words(entries):
    """What the page's activity.js says for each {action, detail} entry."""
    import json
    return page_js(f"{json.dumps(entries)}.map(e => describe(e))", ["activity.js"])


class Groups(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        db = dbm.connect()
        atrest.check_key(db); atrest.load_pepper(db); prof.bootstrap(db)
        cls.uid = accounts.create(db, "tom", is_admin=False, password=PW)[0]
        cls.pid = prof.create_profile(db, "Ben (fictional)", owner_id=cls.uid)
        who = {"id": cls.uid, "username": "tom"}
        for action, detail in (("medication", {"change": "dose.delete", "status": "taken"}), ("settings", {"setting": "units", "label": "Units"}),
                               ("view", None), ("share", {"username": "kim", "role": "viewer"}), ("export", None),
                               ("journal", {"action": "add", "kind": "note"})):
            activity.log(db, action, who, cls.pid, detail)
        db.close()

    def test_every_kind_of_a_profiles_log_is_in_exactly_one_group(self):
        seen = [a for actions in activity.FILTER_GROUPS.values() for a in actions]
        self.assertEqual(sorted(seen), sorted(set(seen)), "a kind in two groups")
        self.assertEqual(set(seen), set(activity.PROFILE_ACTIONS))
        self.assertEqual(list(activity.FILTER_GROUPS), ["records", "imports", "medications", "settings", "sharing"])

    def test_a_group_filters_to_its_kinds(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        got = {g: sorted(e["action"] for e in activity.for_profile(db, self.pid, group=g)) for g in activity.FILTER_GROUPS}
        self.assertEqual(got, {"records": ["journal", "view"], "imports": ["export"], "medications": ["medication"],
                               "settings": ["settings"], "sharing": ["share"]})

    def test_the_route_takes_a_group_and_refuses_one_it_doesnt_know(self):
        c = TestClient(main.app, base_url="http://testserver")
        self.assertEqual(c.post("/api/login", json={"username": "tom", "password": PW}, headers=H).status_code, 200)
        r = c.get(f"/api/profiles/{self.pid}/activity?group=medications", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([(e["action"], e["detail"]) for e in r.json()], [("medication", {"change": "dose.delete", "status": "taken"})])
        self.assertEqual(c.get(f"/api/profiles/{self.pid}/activity?group=nonsense", headers=H).status_code, 400)
        r = c.get(f"/api/profiles/{self.pid}/activity?action=view", headers=H)   # a single kind, as before
        self.assertEqual([e["action"] for e in r.json()], ["view"])

    @NEEDS_NODE
    def test_an_undo_says_the_corrections_it_took_back(self):
        e = lambda **d: {"action": "undo", "detail": {"label": "Sanguity export", **d}}   # noqa: E731
        self.assertEqual(words([e(), e(corrections=1), e(corrections=3), e(med_changes=1), e(corrections=1, med_changes=2)]), [
            "undid an import (Sanguity export), removing what it brought",
            "undid an import (Sanguity export), removing what it brought and taking back 1 correction it put in the profile",
            "undid an import (Sanguity export), removing what it brought and taking back 3 corrections it put in the profile",
            "undid an import (Sanguity export), removing what it brought and taking back 1 change to a medication it put in the profile",
            "undid an import (Sanguity export), removing what it brought and taking back 1 correction and 2 changes to medications it put in the profile"])

    @NEEDS_NODE
    def test_the_pages_groups_are_the_servers(self):
        got = page_js("ACT_GROUPS.map(([g, label, kinds]) => [g, kinds])", ["activity.js"])
        self.assertEqual({g: sorted(k) for g, k in got}, {g: sorted(a) for g, a in activity.FILTER_GROUPS.items()})
        self.assertEqual([g for g, _ in got], list(activity.FILTER_GROUPS))


@NEEDS_NODE
class Words(unittest.TestCase):
    def test_a_medication_entry_says_what_happened(self):
        m = lambda change, **d: {"action": "medication", "detail": {"change": change, **d}}
        self.assertEqual(words([m("dose.delete", status="taken"), m("dose.add", status="skipped"), m("dose.add", status="taken"),
                                m("dose.change", status="late"), m("reminder.add", times=2), m("reminder.pause"),
                                m("reminder.delete"), m("own.add"), m("listed.hide"), m("taking.stop"), m("taking.back"),
                                m("something.new")]), [
            "removed a dose log", "logged a dose as skipped", "logged a dose as taken", "corrected a dose log",
            "set a medication reminder", "paused a medication reminder", "removed a medication reminder",
            "added a medication", "hid a medication of the records", "marked a medication stopped",
            "undid marking a medication stopped or started", "changed a medication"])

    def test_a_medications_supply_entries(self):   # refill running low (#1667, refill 4): which part changed, never the medication
        m = lambda change: {"action": "medication", "detail": {"change": change}}   # noqa: E731
        said = words([m("supply.usual"), m("supply.lead"), m("supply.remind.on"), m("supply.remind.off"), m("supply.uncounted"),
                      m("supply.counted"), m("supply.count.add"), m("supply.count.delete")])
        self.assertEqual(said, [
            "changed a medication's usual supply", "changed when a medication's supply is said to be running low",
            "turned on Remind me for a medication's supply", "turned off Remind me for a medication's supply",
            "chose not to count a medication's supply", "chose to count a medication's supply again",
            "noted how much of a medication is left", "removed a note of how much of a medication was left"])
        bad = re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I)
        self.assertEqual([w for w in said if bad.search(w)], [])

    def test_documents_added_or_deleted(self):   # documents 2 (#1400): counts only, never a title
        d = lambda **x: {"action": "documents", "detail": x}
        self.assertEqual(words([d(change="add", count=1), d(change="add", count=3), d(change="delete")]),
                         ["added a document", "added 3 documents", "deleted a document"])
        self.assertIn("documents", activity.FILTER_GROUPS["imports"])

    def test_documents_changed(self):   # documents 3 (#1401): counts only, never a title, tag, From, note or Kept at
        d = lambda **x: {"action": "documents", "detail": x}
        self.assertEqual(words([d(change="details", count=1), d(change="bulk", count=12), d(change="tag", count=1)]),
                         ["changed a document's details", "changed 12 documents", "changed the document tags"])
        self.assertEqual(words([d(change="bulk", count=1, undo=True), d(change="bulk", count=12, undo=True)]),
                         ["undid a change to 1 document", "undid a change to 12 documents"])

    def test_documents_linked(self):   # documents 3b (#1766): counts only, never a title, key or reference
        d = lambda **x: {"action": "documents", "detail": x}
        self.assertEqual(words([d(change="link", count=1), d(change="unlink", count=1), d(change="unlink", count=1, **{"import": True}),
                                d(change="link", count=1, **{"import": True}), d(change="link", count=2),
                                d(change="link", count=3, **{"import": True})]),
                         ["linked a document to a record", "unlinked a document from a record",
                          "unlinked a document from the record it came with",
                          "showed a document's link to the record it came with again",
                          "linked 2 documents to a record",
                          "showed 3 documents' links to the record they came with again"])

    def test_document_rules(self):   # documents 4 (#1402): counts only, never a rule's words, a tag, a Kind or a From
        d = lambda **x: {"action": "documents", "detail": x}   # noqa: E731
        self.assertEqual(words([d(change="rule", count=1), d(change="rule", count=1, apply=True), d(change="rule", count=14, apply=True),
                                d(change="rule", count=1, undo=True), d(change="rule", count=14, undo=True)]),
                         ["changed the document rules", "applied a document rule to a document", "applied a document rule to 14 documents",
                          "undid a document rule on a document", "undid a document rule on 14 documents"])

    def test_visit_prep_entries(self):   # visit-prep 3 (#1668): what was done, to what kind of item, never its words
        p = lambda **x: {"action": "prep", "detail": x}   # noqa: E731
        self.assertEqual(words([p(change="add", kind="prep"), p(change="change", kind="prep"), p(change="remove", kind="prep"),
                                p(change="add", kind="question", private=False), p(change="add", kind="note", private=True),
                                p(change="change", kind="result", private=False), p(change="asked", kind="question", private=True),
                                p(change="remove", kind="journal", private=False), p(change="add", kind="followup", private=False)]),
                         ["started a visit prep for an appointment", "moved a visit prep to another appointment", "removed a visit prep",
                          "added a question to a visit prep", "added a note to a visit prep (only they can see it)",
                          "changed a lab result in a visit prep",
                          "marked whether a question was asked, in a visit prep (only they can see it)",
                          "removed a journal entry from a visit prep", "added a follow-up to a visit prep"])
        self.assertIn("prep", activity.FILTER_GROUPS["records"])

    def test_visit_prep_after_the_visit_entries(self):   # visit-prep 7 (#1668): done, matched, carried, a follow-up made; never words
        p = lambda **x: {"action": "prep", "detail": x}   # noqa: E731
        self.assertEqual(words([p(change="done", kind="prep"), p(change="undone", kind="prep"), p(change="visit", kind="prep"),
                                p(change="carry", kind="question", private=False), p(change="carry", kind="question", private=True),
                                p(change="followup", kind="question", private=False)]),
                         ["marked a visit prep done", "marked a visit prep not done",
                          "changed which visit in the records a visit prep is matched to",
                          "carried a question to another visit prep", "carried a question to another visit prep (only they can see it)",
                          "made a follow-up from a question in a visit prep"])

    def test_waiting_for_you_answers(self):   # needs-a-look 2 (#1671): the record's title, as an edit's; how many results
        e = lambda **x: {"action": "edit", "detail": x}   # noqa: E731
        self.assertEqual(words([e(action="date_ok", title="Fictional visit"), e(action="date_ok", title="Lab results", n=3),
                                e(action="date_ok", title="Fictional visit", undone=True)]),
                         ["said the date of “Fictional visit” is right", "said the date of “Lab results” is right, for 3 results",
                          "undid saying the date of “Fictional visit” is right"])

    @NEEDS_NODE
    def test_update_entries_say_what_happened(self):   # updater 2 (#1598): Install activity's words for an update
        u = lambda action, **x: {"action": action, "detail": {"from": "9.0.0", "to": "9.0.1", **x}}   # noqa: E731
        name = "sanguity-backup-20261218-031500.tar.gz"
        self.assertEqual(words([u("update.request"), u("update.cancel"), u("update.done", backup=name),
                                u("update.rollback", why="The app didn't answer its health check within 20 minutes."),
                                u("update.fail", stage="requested", why="The updater stopped answering. Nothing was changed."),
                                u("update.stuck"),
                                {"action": "backup.create", "detail": {"name": name, "size": 1, "origin": "update"}},
                                {"action": "backup.create", "detail": {"name": name, "size": 1}},
                                {"action": "backup.restore", "detail": {"name": name, "kept": False, "rollback": "fictional"}}]), [
            "asked to update Sanguity from 9.0.0 to 9.0.1",
            "cancelled the update from 9.0.0 to 9.0.1",
            f"updated Sanguity from 9.0.0 to 9.0.1, after making the backup {name}",
            "went back to 9.0.0 because the update to 9.0.1 didn't start properly: The app didn't answer its health check "
            "within 20 minutes.",
            "couldn't update Sanguity from 9.0.0 to 9.0.1: The updater stopped answering. Nothing was changed.",
            "couldn't update Sanguity from 9.0.0 to 9.0.1, nor go back: it needs finishing by hand",
            f"made a backup before updating, {name}",
            f"made a backup, {name}",
            f"restored the backup {name}, going back from an update"])
        self.assertEqual(words([u("update.done"), u("update.rollback"), u("update.fail")]), [
            "updated Sanguity from 9.0.0 to 9.0.1", "went back to 9.0.0 because the update to 9.0.1 didn't start properly",
            "couldn't update Sanguity from 9.0.0 to 9.0.1"], "without a backup or a why: the words alone")
        self.assertEqual(words([{"action": "backup.restore", "detail": {"name": name, "kept": True}}]),
                         [f"restored the backup {name}"], "a restore that isn't a rollback: as before")

    def test_an_appeal_of_a_claim(self):   # claim appeals 1b (#1673): what was done, never its level, dates or note; bills and plan years as before
        c = lambda of, change: {"action": "edit", "detail": {"action": "cost", "of": of, "change": change}}   # noqa: E731
        self.assertEqual(words([c("appeal", x) for x in ("add", "change", "remove")]),
                         ["added an appeal of a claim", "changed an appeal of a claim", "removed an appeal of a claim"])
        self.assertEqual(words([c("bill", "add"), c("plan", "remove")]), ["added a bill on Costs", "removed a plan year on Costs"])

    def test_an_appeals_feed_choice(self):   # claim appeals 2 (#1673): their own feed's choice, never what the appeal says
        c = {"action": "edit", "detail": {"action": "cost", "of": "appeal", "change": "show"}}
        self.assertEqual(words([c]), ["chose what their own calendar feed says of an appeal of a claim"])
        o = {"action": "edit", "detail": {"action": "cost", "of": "appeal", "change": "show", "others": True}}   # an owner's end of the others'
        self.assertEqual(words([o]), ["ended other people's choice to show an appeal of a claim's words in their calendar feeds"])

    def test_notification_choices(self):   # refill running low (#1667, refill 7): what was turned on, never the medication
        got = words([{"action": "notify", "detail": {"kind": k, "on": on}} for k, on in
                     (("refills", True), ("refills", False), ("refills_named", True), ("refills_named", False), ("doses", True), ("results", False))]
                    + [{"action": "notify.fail", "detail": {"kind": "refills", "tries": 4, "why": "The notification server answered 500."}}])
        self.assertEqual(got, ["turned on notifications of supply running low", "turned off notifications of supply running low",
                               "turned on the medication's name in notifications of supply running low",
                               "turned off the medication's name in notifications of supply running low",
                               "turned on notifications of dose reminders", "turned off notifications of new records",
                               "couldn't send a notification of a supply running low after 4 tries (The notification server answered 500.)"])

    def test_a_dispute_of_a_bill(self):   # claim appeals 3 (#1673): what was done, never its bill, amount or note
        c = lambda ch, **m: {"action": "edit", "detail": {"action": "cost", "of": "dispute", "change": ch, **m}}   # noqa: E731
        self.assertEqual(words([c("add"), c("change"), c("remove"), c("show"), c("show", others=True)]),
                         ["added a dispute of a bill", "changed a dispute of a bill", "removed a dispute of a bill",
                          "chose what their own calendar feed says of a dispute of a bill",
                          "ended other people's choice to show a dispute of a bill's words in their calendar feeds"])

    def test_not_the_same_visit(self):   # needs-a-look 3 (#1671): the older record's title, as an edit's
        e = lambda **x: {"action": "edit", "detail": x}   # noqa: E731
        self.assertEqual(words([e(action="not_same_visit", title="Oncology follow-up (fictional)"),
                                e(action="not_same_visit", title="Oncology follow-up (fictional)", undone=True),
                                e(action="not_same_visit")]),
                         ["said two records titled “Oncology follow-up (fictional)” from different sources aren't the same",
                          "undid saying two records titled “Oncology follow-up (fictional)” from different sources aren't the same",
                          "said two records titled “a visit” from different sources aren't the same"])

    def test_a_payment_that_paid_no_part_of_a_claim(self):
        e = {"action": "edit", "detail": {"action": "not_same_visit", "of": "payment", "title": "MRI (fictional)"}}
        self.assertEqual(words([e, {**e, "detail": {**e["detail"], "undone": True}}]),
                         ["said a payment didn't pay part of “MRI (fictional)”", "undid saying a payment didn't pay part of “MRI (fictional)”"])

    def test_unit_choices(self):   # needs-a-look 4 (#1648): the test and the unit, as an edit's title
        e = lambda **x: {"action": "edit", "detail": {"action": "unit", **x}}   # noqa: E731
        self.assertEqual(words([e(choice="apart", title="Vitamin D, 25-OH (fictional)", unit="nmol/L"),
                                e(choice="alias", title="Lipase (fictional)", unit="units/L", to="U/L"),
                                e(choice="other", title="Vitamin D, 25-OH (fictional)", unit="nmol/L", to="Vitamin B1"),
                                e(choice="apart", title="Vitamin D, 25-OH (fictional)", unit="nmol/L", undone=True),
                                e(choice="apart"), e(choice="alias"), e(choice="other"), e(undone=True)]),
                         ["kept results of “Vitamin D, 25-OH (fictional)” in nmol/L as a chart of their own",
                          "said units/L is the same unit as U/L for “Lipase (fictional)”",
                          "charted results of “Vitamin D, 25-OH (fictional)” in nmol/L as “Vitamin B1”",
                          "asked again about results of “Vitamin D, 25-OH (fictional)” in nmol/L",
                          "kept results of “a test” in another unit as a chart of their own",
                          "said another unit is the same unit as its chart's for “a test”",
                          "charted results of “a test” in another unit as “another test”",
                          "asked again about results of “a test” in another unit"])

    def test_every_kind_of_a_profiles_log_has_words_of_its_own(self):
        bare = [a for a, said in zip(activity.PROFILE_ACTIONS, words([{"action": a, "detail": {}, "profile_id": 1} for a in activity.PROFILE_ACTIONS]))
                if said == a]
        self.assertEqual(bare, [])

    def test_an_import_with_unit_choices(self):   # needs-a-look 5 (#1648)
        imp = lambda **d: {"action": "import", "detail": {"counts": {"results": 3}, "skipped": {"events": 0, "results": 0}, **d}}
        self.assertEqual(words([imp(units=2), imp(labs={"matched": 1}, units=1)]), [
            "imported an upload, choosing for 2 tests in another unit",
            "imported an upload, matching 1 lab name to existing series, choosing for 1 test in another unit"])

    def test_the_sharing_ports_marks(self):   # sharing-port 5 (#1339): what slice 4 logs, said
        link = lambda **d: {"action": "link", "detail": {"link": 3, "label": "Clinic", **d}}   # noqa: E731
        cal = lambda **d: {"action": "calendar", "detail": d}   # noqa: E731
        self.assertEqual(words([
            link(change="view", via="internet"), link(change="view", all="visits", via="internet"), link(change="view"),
            link(change="create", internet=True), link(change="create"),
            cal(change="create", details="minimal", internet=True), cal(change="create", details="full"),
            cal(change="rotate", internet=True), cal(change="rotate", internet=False), cal(change="rotate"),
            cal(change="change", details="minimal", labs=True, meds=True, internet=True),
            cal(change="change", details="full", labs=False, meds=True, internet=False),
            cal(change="change", details="full", labs=True, meds=True), cal(change="revoke")]), [
            "opened the share link “Clinic” through the sharing port", "showed all of visits on the share link “Clinic” through the sharing port",
            "opened the share link “Clinic”", "made the share link “Clinic” on the sharing port", "made the share link “Clinic”",
            "made a calendar feed (minimal details) on the sharing port", "made a calendar feed (full details)",
            "gave their calendar feed a new address, on the sharing port",
            "gave their calendar feed a new address, not on the sharing port", "gave their calendar feed a new address",
            "changed their calendar feed to minimal details, with expected labs, on the sharing port",
            "changed their calendar feed to full details, without expected labs, not on the sharing port",
            "changed their calendar feed to full details, with expected labs", "turned off their calendar feed"])


class ReviewWords(unittest.TestCase):
    def test_every_part_an_export_brings_is_said_in_its_review(self):   # (documents 4, #1402: its rules)
        # what a loaded export brings besides its records is counted by export.brings and said on its review and its
        # result by the import review's list (import-jobs.js RESTORED): a part with no words there would go unsaid
        import inspect, re
        from server import export
        counted = re.findall(r'"(\w+)": len\(|"(\w+)": sum\(', inspect.getsource(export.brings))
        counted = [a or b for a, b in counted]
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            js = f.read()
        listed = js[js.index("const RESTORED"):js.index("function restoredLine")]
        said = dict(re.findall(r'\["(\w+)", \["([^"]+)", "[^"]+"\]\]', listed))
        self.assertIn("docRules", counted)
        self.assertEqual([k for k in counted if k not in said], [], "a part the review doesn't say")
        self.assertEqual(said["docRules"], "document rule")
        self.assertIn('["docRules", ["document rule", "document rules"]]', listed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
