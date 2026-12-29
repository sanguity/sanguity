"""The reference recorder's notification cases (tools/recorder/cases/sender.py) and layer: what becomes of a
notification after its row is made (notify.run_queued), with the sending function replaced by one that only notes what
it was given: nothing is sent."""
import importlib.util, json, os, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORD = os.path.join(ROOT, "tools", "recorder", "record.py")
CASES = ("made/sender", "made/sender-refills", "made/sender-profiles", "made/sender-records")


class Sender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls.tmp.name, "out")
        run = subprocess.run([sys.executable, "-I", "-B", RECORD, "--code", ROOT, "--fixtures",
                              os.path.join(ROOT, "tests", "fixtures"), "--out", cls.out, "--case", "made/sender*",
                              "--any-versions"], env={**os.environ, "PYTHONHASHSEED": "1"}, capture_output=True,
                             text=True, timeout=900)
        cls.run_ = run

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, case, layer):
        with open(os.path.join(self.out, *case.split("/"), layer + ".json"), encoding="ascii") as f:
            return json.load(f)

    def steps(self, case):
        self.assertEqual(self.run_.returncode, 0, self.run_.stderr)
        steps = self.read(case, "sender")["steps"]
        self.assertEqual(len({s["step"] for s in steps}), len(steps))
        return {s["step"]: s for s in steps}

    def told(self, step):
        return sorted((g["to"], g["answer"]) for g in step["given"])

    def rows(self, step, **where):
        return [r for r in step["rows"] if all(r[k] == v for k, v in where.items())]

    def row(self, step, **where):
        found = self.rows(step, **where)
        self.assertEqual(len(found), 1, (where, found))
        return found[0]

    def newest(self, step, who):
        return max(self.rows(step, who=who), key=lambda r: r["id"])

    def state(self, step, who):
        r = self.newest(step, who)
        return r["state"], r["tries"]

    def test_recorded(self):
        self.assertEqual(self.run_.returncode, 0, self.run_.stderr)
        for case in CASES:
            self.assertNotIn("failed", self.read(case, "case"))

    def test_sent_once(self):
        s = self.steps("made/sender")
        self.assertEqual(self.told(s["sent"]), [("helper", "sent"), ("recorder", "sent")])
        self.assertEqual(s["sent"]["returned"], 2)
        self.assertEqual(self.state(s["sent"], "helper"), ("sent", 1))
        self.assertEqual(s["sent"]["given"][0]["words"], "Sanguity: a dose is due for Fictional")
        self.assertEqual(s["sent: looked again"]["given"], [])

    def test_tried_again(self):
        s = self.steps("made/sender")
        first = s["tries: refused"]
        at = first["at"]
        row = self.newest(first, "helper")
        self.assertEqual((row["state"], row["tries"], row["next_at"] - at), ("queued", 1, 60))
        for name in ("tries: 59s on", "tries: 359s on", "tries: 2159s on", "tries: long after"):
            self.assertEqual(s[name]["given"], [], name)
        self.assertEqual(self.newest(s["tries: refused again"], "helper")["next_at"] - at, 360)
        self.assertEqual(self.newest(s["tries: no answer"], "helper")["next_at"] - at, 2160)
        self.assertEqual(self.state(s["tries: the fourth"], "helper"), ("failed", 4))
        failed = [a for a in s["tries: the fourth"]["activity"] if a["action"] == "notify.fail"]
        self.assertEqual([(a["detail"]["kind"], a["detail"]["tries"]) for a in failed], [("doses", 4)])
        self.assertEqual(self.state(s["retry: sent"], "helper"), ("sent", 2))

    def test_the_hour(self):
        s = self.steps("made/sender")
        self.assertEqual(self.told(s["hour: at 3600s"]), [("helper", "sent"), ("recorder", "sent")])
        self.assertEqual(s["hour: at 3601s"]["given"], [])
        self.assertEqual(self.state(s["hour: at 3601s"], "helper"), ("dropped", 0))
        self.assertEqual(s["hour: the retry is past it"]["given"], [])
        self.assertEqual(self.state(s["hour: the retry is past it"], "helper"), ("dropped", 1))
        self.assertEqual({g["kind"] for g in s["results: a day on"]["given"]}, {"results"})
        self.assertEqual(self.state(s["results: a day on"], "helper"), ("sent", 1))

    def test_logged_after(self):
        s = self.steps("made/sender")
        for name, tries in (("logged: before the send", 0), ("logged: before the retry", 1), ("paused: the line", 0)):
            self.assertEqual(s[name]["given"], [], name)
            self.assertEqual(self.state(s[name], "helper"), ("dropped", tries), name)
            self.assertEqual(self.state(s[name], "recorder"), ("dropped", tries), name)

        changed = s["changed: the line's times"]   # the time already past is still that day's: it goes
        self.assertEqual(self.told(changed), [("helper", "sent"), ("recorder", "sent")])

    def test_changed_with_nothing_logged(self):
        s = self.steps("made/sender")
        self.assertEqual(s["changed: nothing logged"]["given"], [])
        self.assertEqual(self.state(s["changed: nothing logged"], "recorder"), ("dropped", 0))
        self.assertEqual(self.told(s["changed: the new time"]), [("recorder", "sent")])

    def test_the_hour_is_from_the_row(self):
        step = self.steps("made/sender")["late: sent an hour after its row"]
        row = self.newest(step, "recorder")
        self.assertEqual((step["at"] - row["created"], row["created"] - int(row["key"].split(":")[2])), (3600, 600))
        self.assertEqual(self.told(step), [("recorder", "sent")])

    def test_remind_me_off_before_the_retry(self):
        s = self.steps("made/sender")
        self.assertEqual(self.state(s["remind off: refused"], "recorder"), ("queued", 1))
        self.assertEqual(s["remind off: before the retry"]["given"], [])
        self.assertEqual(self.state(s["remind off: before the retry"], "recorder"), ("dropped", 1))

    def test_the_claim(self):
        s = self.steps("made/sender")
        self.assertEqual(len(s["claim: another look sends the other"]["given"]), 2)
        self.assertEqual(len({g["to"] for g in s["claim: another look sends the other"]["given"]}), 2)
        refused = s["claim: another look is refused the other"]
        self.assertEqual(sorted(g["answer"] for g in refused["given"]), ["refused", "sent"])
        self.assertEqual(len(s["claim: another look 299s on"]["given"]), 2)
        twice = s["claim: another look 300s on"]
        self.assertEqual(sorted(g["to"] for g in twice["given"]).count("helper")
                         + sorted(g["to"] for g in twice["given"]).count("recorder"), 3)
        first = twice["given"][0]["to"]
        self.assertEqual(self.state(twice, first), ("sent", 2))
        stands = s["claim: refused after another sent it"]
        first = stands["given"][0]["to"]
        self.assertEqual(self.state(stands, first), ("sent", 1))
        stopped = s["claim: the sender stops"]
        first = stopped["given"][0]["to"]
        self.assertEqual(self.state(stopped, first), ("queued", 0))
        self.assertEqual(self.newest(stopped, first)["next_at"] - stopped["at"], 300)
        self.assertNotIn(first, [g["to"] for g in s["claim: stopped, 299s on"]["given"]])
        self.assertEqual([g["to"] for g in s["claim: stopped, 300s on"]["given"]], [first])
        slow = s["claim: a slow send"]
        second = slow["given"][1]["to"]
        self.assertEqual(self.newest(slow, second)["next_at"] - slow["at"], 420)

        refused = s["claim: a slow send refused"]
        self.assertEqual(self.newest(refused, refused["given"][0]["to"])["next_at"] - refused["at"], 60)

        dropped = s["claim: dropped by another look"]
        self.assertEqual(len(dropped["given"]), 1)
        first = dropped["given"][0]["to"]
        other = "helper" if first == "recorder" else "recorder"
        self.assertEqual(self.state(dropped, first), ("sent", 1))
        self.assertEqual(self.state(dropped, other), ("dropped", 0))
        last = s["claim: the fourth try refused after another sent it"]
        self.assertEqual(self.state(last, "helper"), ("sent", 4))
        self.assertEqual([a["detail"]["tries"] for a in last["activity"]], [4])

    def test_gone_and_cleaned(self):
        s = self.steps("made/sender")
        self.assertEqual(s["gone: no server"]["given"], [])
        self.assertEqual(self.rows(s["gone: no server"], state="queued"), [])
        for name in ("gone: opted out", "gone: unshared"):
            self.assertEqual(self.told(s[name]), [("recorder", "sent")], name)
            self.assertEqual(self.state(s[name], "helper"), ("dropped", 0), name)
        oldest = min(r["created"] for r in s["clean: at 7 days"]["rows"])
        self.assertEqual(s["clean: at 7 days"]["at"] - oldest, 7 * 86400)
        self.assertEqual(min(r["created"] for r in s["clean: a second later"]["rows"]) > oldest, True)
        many = s["many: 51 queued, 8 days on"]
        self.assertEqual(len(many["given"]), 50)
        self.assertEqual([(r["state"], r["tries"]) for r in many["rows"]], [("queued", 0)])

    def test_refills(self):
        s = self.steps("made/sender-refills")
        self.assertEqual(s["before nine"]["returned"], 0)
        self.assertEqual(s["at nine"]["returned"], 1)
        self.assertEqual(self.state(s["refused four times"], "recorder"), ("failed", 4))
        for name in ("failed: the same day", "failed: next day before nine", "sent: the day after"):
            self.assertEqual(s[name]["returned"], 0, name)
        again = s["failed: next day at nine"]
        self.assertEqual(again["returned"], 1)
        row = self.newest(again, "recorder")
        self.assertEqual((row["state"], row["tries"], row["created"]), ("queued", 0, again["at"]))
        self.assertEqual(self.state(s["off: dropped"], "recorder"), ("dropped", 0))
        self.assertEqual(s["on again: counted at once"]["returned"], 1)
        self.assertEqual(self.state(s["late: a day and a second"], "recorder"), ("dropped", 0))
        self.assertEqual(s["late: counted at the next look"]["returned"], 1)
        self.assertEqual(self.state(s["late: a day"], "recorder"), ("sent", 1))
        named = s["named: sent"]["given"]
        self.assertEqual([(g["kind"], g["med"]) for g in named], [("refills_named", "Namedol")])
        self.assertEqual(named[0]["words"], "Sanguity: Namedol is running low for Fictional")
        gone = s["named: stopped before it went"]["given"]
        self.assertEqual([(g["kind"], g["med"]) for g in gone], [("refills_named", None)])
        self.assertEqual(gone[0]["words"], "Sanguity: a supply is running low for Fictional")
        self.assertEqual(s["evening: failed, the next day"]["returned"], 1)
        self.assertEqual(self.state(s["no server: dropped"], "recorder"), ("dropped", 0))
        self.assertEqual(s["no server: set again, counted at once"]["returned"], 1)
        self.assertGreater(s["another person: counted at once"]["returned"], 0)
        kept = s["clean: a supply's row 8 days on"]["rows"]
        self.assertTrue(kept and {r["kind"] for r in kept} == {"refills"})
        self.assertEqual(s["clean: 62 days and a second"]["rows"], [])

    def test_two_profiles(self):
        s = self.steps("made/sender-profiles")
        both = s["two: a dose in both"]
        self.assertEqual(sorted((g["to"], g["name"]) for g in both["given"]),
                         [("helper", "Fictional"), ("helper", "Other"), ("recorder", "Fictional"),
                          ("recorder", "Other"), ("third", "Other")])
        self.assertEqual(sorted({g["name"] for g in s["two: logged in the other"]["given"]}), ["Fictional"])
        self.assertEqual({g["name"] for g in s["two: a time only the other has"]["given"]}, {"Other"})
        self.assertEqual(len(s["two: a time only the other has"]["given"]), 3)
        self.assertEqual(sorted((g["to"], g["name"]) for g in s["two: unshared from the other"]["given"]),
                         [("helper", "Fictional"), ("recorder", "Fictional"), ("recorder", "Other"), ("third", "Other")])
        self.assertNotIn("third", [g["to"] for g in s["disabled: the account"]["given"]])
        self.assertEqual(self.state(s["disabled: the account"], "third"), ("dropped", 0))
        self.assertEqual(s["disabled: enabled again"]["optins"].get("third"), None)
        self.assertEqual(s["disabled: its opt-in left"]["optins"]["third"], 1)
        self.assertEqual(self.state(s["disabled: its opt-in left"], "third"), ("dropped", 0))
        self.assertIn("third", [g["to"] for g in s["disabled: on again with its opt-in"]["given"]])

    def test_each_profile_its_own_zone(self):
        s = self.steps("made/sender-profiles")
        midnight, nine = s["zones: no zone, 00:00"], s["zones: no zone, 09:00"]
        self.assertEqual(sorted((g["to"], g["name"]) for g in midnight["given"]),
                         [("helper", "Other"), ("recorder", "Other"), ("third", "Other")])
        self.assertEqual(sorted((g["to"], g["name"]) for g in nine["given"]),
                         [("helper", "Fictional"), ("recorder", "Fictional")])

    def test_a_membership_gone_with_its_opt_in_left(self):
        s = self.steps("made/sender-profiles")
        gone = s["removed: its opt-in left"]
        self.assertEqual(gone["optins"]["third"], 1)
        self.assertNotIn("third", [g["to"] for g in gone["given"]])
        self.assertEqual(self.state(gone, "third"), ("dropped", 0))
        after = s["removed: the next morning"]
        self.assertNotIn("third", [g["to"] for g in after["given"]])
        self.assertEqual(self.newest(after, "third"), self.newest(gone, "third"))

    def test_a_tie(self):
        s = self.steps("made/sender-profiles")
        self.assertEqual(len([g for g in s["tie: between two times"]["given"] if g["to"] == "recorder"]), 2)
        self.assertEqual(len([g for g in s["tie: nearer the first"]["given"] if g["to"] == "recorder"]), 1)

    def test_ended_by_the_records_and_resumed(self):
        s = self.steps("made/sender-records")
        days = self.read("made/sender-records", "sender")["days"]
        made = {d["day"]: d["made"] for d in days}
        self.assertEqual([made[f"2026-11-0{n}"] for n in range(2, 10)], [1, 1, 0, 0, 0, 0, 1, 1])
        line = s["resumed: turned on"]["line"]
        self.assertEqual(line["resumed"], [["2026-11-03", "2026-11-08"]])
        ended = s["ended: by the second upload"]["medication"]
        self.assertEqual(ended["ended"], "2026-11-03")
        self.assertTrue(ended["ended_by"])


if __name__ == "__main__":
    unittest.main()
