"""The reference recorder's plans and reminders layers, on the made-up profiles of cases/reminders.py: schedules of
every kind with what a sender would have made of them over the days, across the night New York's clocks go back
(2026-11-01) and London's a week before; the night they go forward (2026-03-08); a supply counted from pharmacy fills;
and three insurance years."""
import os, shutil, subprocess, sys, unittest

from test_recorder_record import FIXTURES, RECORDER, ROOT, Temp, made, recorded, tree, value
sys.path.insert(0, RECORDER)
import compare   # noqa: E402

NY = "made/reminders@America/New_York"
UTC = "made/reminders"
SPRING = "made/spring@America/New_York"
FILLS = "made/fills"
AGAIN = "made/changed-again"


class Reminders(Temp):
    def record(self, name, seed):
        out = self.path(name)
        run = recorded(out, "--case", "made/*", seed=seed)
        self.assertEqual(run.returncode, 0, run.stderr)
        return out

    def test_plans_and_reminders_the_same_twice(self):
        out = self.record("1", "1")
        self.assertEqual(tree(out), tree(self.record("2", "2")))
        for case in (UTC, NY):
            self.check(out, case)
        self.spring(out)
        self.fills(out)
        self.changed_again(out)

    def test_other_random_values_give_the_same(self):
        out = self.record("1", "0")
        other = self.path("other-seed")
        shutil.copytree(RECORDER, os.path.join(other, "recorder"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), other)
        script = os.path.join(other, "recorder", "record.py")
        with open(script, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("\nSEED = 1\n", source)
        with open(script, "w", encoding="utf-8") as f:
            f.write(source.replace("\nSEED = 1\n", "\nSEED = 2\n"))
        second = os.path.join(other, "out")
        run = subprocess.run([sys.executable, "-B", script, "--code", ROOT, "--fixtures", FIXTURES, "--out", second,
                              "--case", "made/*", "--any-versions"], capture_output=True, text=True, timeout=600)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotEqual(value(out, UTC, "case")["random"], value(second, UTC, "case")["random"])
        self.assertEqual([str(d) for d in compare.differences(out, second)], [])

    def check(self, out, case):
        about = value(out, case, "case")
        self.assertNotIn("failed", about)
        self.assertNotIn("logged", about)
        got = value(out, case, "reminders")
        names = {line["id"]: line["name"] for line in got["listing"]}
        med = {line["name"]: line["med"] for line in got["listing"]}

        def of(key, name):
            return [d for d in got[key] if names[d["line"]] == name]

        def days(key, name):
            return sorted({d["day"] for d in of(key, name)})

        daily = [(d["day"], d["time"], d["local"]) for d in of("moments", "Examplol")]
        self.assertIn(("2026-11-01", "01:30", "2026-11-01T01:30:00-04:00"), daily)   # the first of the two 01:30s
        self.assertIn(("2026-11-01", "08:00", "2026-11-01T08:00:00-05:00"), daily)
        self.assertEqual(daily.count(("2026-11-02", "23:55", "2026-11-02T23:55:00-05:00")), 1)   # two doses, one moment
        self.assertIn("2026-11-03", [d["day"] for d in of("open", "Examplol") if d["time"] == "23:55"])   # one of two logged
        self.assertIn(("2026-11-07", "23:55", "2026-11-07T23:55:00-05:00"), daily)   # the day before, by New York's
        # London's clocks went back inside the window
        self.assertEqual({d["local"][-6:] for d in of("moments", "Fictivam")}, {"+01:00", "+00:00"})
        for name in ("Quietol", "Pausidol", "Relievex"):   # Remind me off, paused, as needed
            self.assertEqual(of("moments", name), [], name)
        self.assertEqual((days("moments", "Windowin")[0], days("moments", "Windowin")[-1]), ("2026-10-28", "2026-11-03"))
        self.assertIn("2026-10-30", days("moments", "Restol"))   # paused then, and resumed since: nothing is kept of it
        # a medicine's start and the days between its stop and restart are the second step's to leave out
        self.assertEqual((days("moments", "Latestart")[0], days("open", "Latestart")[0]), ("2026-10-22", "2026-10-30"))
        self.assertIn("2026-10-30", days("moments", "Comebackin"))
        self.assertNotIn("2026-10-30", days("open", "Comebackin"))
        self.assertIn("2026-11-02", days("open", "Comebackin"))

        # what would be sent now is less than what was due: a stopped medicine, a dose logged
        self.assertIn("2026-11-05", days("moments", "Placebrin"))
        self.assertEqual(days("open", "Placebrin")[-1], "2026-11-02")   # pressed at 08:00 on 11-03: not its 09:00
        self.assertEqual([d["time"] for d in of("open", "Lastday") if d["day"] == "2026-11-08"], ["09:00"])
        self.assertEqual(of("open", "Gonesoon"), [])
        self.assertIsNone(got["scheduled"][med["Gonesoon"]])
        self.assertIsNone(got["counts"][med["Gonesoon"]])

        # on hold from 11-02: nothing sent after, and not in the calendar; a stop given ahead: its day's doses still due
        self.assertIn("2026-11-07", days("moments", "Holdin"))
        self.assertEqual(of("open", "Holdin"), [])
        self.assertEqual([d["time"] for d in of("open", "Planstop") if d["day"] == "2026-11-06"], ["09:15", "21:15"])
        self.assertNotIn("2026-11-07", days("open", "Planstop"))
        for day, hm in (("2026-11-05", "20:00"), ("2026-11-06", "20:00"), ("2026-11-04", "23:55")):
            self.assertIn((day, hm), [(d["day"], d["time"]) for d in of("open", "Examplol")])
        self.assertNotIn("2026-11-02", days("open", "Nightin"))   # logged ten minutes past the midnight after it
        self.assertNotIn("2026-11-02", days("open", "Laterin"))   # logged at 12:00 for its 08:04
        later = {int(row["key"].split(":")[2]) for row in got["sent"] if row["kind"] == "doses" and row["user_id"] == sorted({r["user_id"] for r in got["sent"]})[0]}
        at = {d["day"]: int(d["at"]) for d in of("moments", "Laterin")}
        self.assertNotIn(at["2026-10-30"], later)   # 08:04, turned on at 08:04:30
        self.assertIn(at["2026-10-31"], later)
        self.assertNotIn(at["2026-11-06"], later)   # noticed 16 minutes late

        counts = got["counts"][med["Examplol"]]
        self.assertEqual((counts["skipped"], counts["late"]), (1, 1))

        sent = got["sent"]
        self.assertEqual({row["kind"] for row in sent}, {"doses", "refills"})
        people = sorted({row["user_id"] for row in sent})
        self.assertEqual(len(people), 3)
        owner, helper, third = people
        self.assertEqual({row["kind"] for row in sent if row["user_id"] == third}, {"refills"})
        first = min(row["created"] for row in sent if row["user_id"] == owner)
        self.assertGreaterEqual(first, 1793361720)   # 10-30 12:02 UTC, when the account's owner turned them on
        moments = {int(row["key"].split(":")[2]) for row in sent if row["kind"] == "doses"}
        self.assertIn(1793883600, moments)       # 11-05 08:00 New York, noticed 15 minutes late
        self.assertNotIn(1793970000, moments)    # 11-06 08:00, noticed 20 minutes late
        self.assertEqual({row["still"] for row in sent if row["kind"] == "doses"}, {True, False})

        supply = {e["name"]: e for e in got["supply"]}
        own = supply["Examplol"]
        self.assertEqual((own["basis"], own["end"], own["lead"], own["low"]), ("count", "2026-11-14", 3, False))
        self.assertEqual((supply["Relievex"]["basis"], supply["Relievex"]["left"]), ("count", 11.0))
        self.assertEqual([e["name"] for e in got["remind_due"]], ["Latera"])

        feed = got["feed"]
        self.assertIn(feed["address"].split("token=")[1], about["random"])
        full = feed["full"].replace("\r\n ", "")
        for text in ("TZID:America/New_York", "TZID:Europe/London", "SUMMARY:Supply: Examplol\\, counted to 2026-11-14",
                     "UNTIL=20261121T045959Z", "SUMMARY:Todayin"):
            self.assertIn(text, full)
        self.assertNotIn("SUMMARY:Quietol", full)
        self.assertNotIn("SUMMARY:Pausidol", full)
        self.assertNotIn("Examplol", feed["minimal"])

        plans = value(out, case, "plans")
        self.assertEqual([p["start"] for p in plans["plans"]], ["2020-02-29", "2025-01-15", "2026-01-28"])
        self.assertEqual(plans["plans"][0]["end"], "2021-02-28")
        years = {y["start"]: y for y in plans["years"]}
        self.assertEqual((years["2025-01-15"]["towardDeductible"], years["2025-01-15"]["deductible"]), (60.0, 50.0))
        self.assertEqual(years["2025-01-15"]["claimCount"], 3)
        self.assertEqual(years["2026-01-28"]["claimCount"], 2)
        self.assertEqual(years["2026-01-01"]["claimCount"], 1)   # 01-21: in neither

    def spring(self, out):
        self.assertNotIn("failed", value(out, SPRING, "case"))
        got = value(out, SPRING, "reminders")
        moved = [d for d in got["moments"] if d["day"] == "2026-03-08"]
        self.assertEqual([(d["time"], d["local"]) for d in moved],
                         [("02:30", "2026-03-08T03:30:00-04:00"), ("03:30", "2026-03-08T03:30:00-04:00")])
        at = str(int(moved[0]["at"]))
        self.assertEqual(sum(row["key"].split(":")[2] == at for row in got["sent"]), 1)   # one notification for both

    def fills(self, out):
        self.assertNotIn("failed", value(out, FILLS, "case"))
        got = value(out, FILLS, "reminders")
        supply = {e["name"]: e for e in got["supply"]}
        alone = supply["Fillonly 10 mg tablet"]
        self.assertEqual((alone["basis"], alone["end"], alone["carried"]), ("days", "2026-11-30", 6))
        both = supply["Fillsched 5 mg tablet"]
        self.assertEqual((both["basis"], both["end"], both["other"]["end"]), ("units", "2026-11-17", "2026-11-30"))
        long = supply["Fillninety 10 mg tablet"]   # 90 days, then 30 nineteen days later: 30 carried, no more
        self.assertEqual((long["end"], long["other"]["end"]), ("2026-12-19", "2026-12-19"))
        twice = supply["Filltwice 20 mg tablet"]   # two equal fills two days apart are one
        self.assertEqual((twice["end"], twice.get("carried")), ("2026-11-09", None))

    def changed_again(self, out):
        """Each line's times and days, in the order they were made: changed twice or three times on 2026-11-06."""
        self.assertNotIn("failed", value(out, AGAIN, "case"))
        lines = {}
        for line in value(out, AGAIN, "reminders")["listing"]:
            lines.setdefault(line["name"], []).append((line["times"], line["from"], line["until"]))
        self.assertEqual(lines, {
            # its dose logged first: that day stays as it was, and the last change counts from the day after
            "Loggedfirst": [(["10:30"], "2026-11-07", None), (["08:00"], "2026-10-01", "2026-11-06")],
            # logged between the changes: the day keeps the first change's time
            "Loggedbetween": [(["11:00"], "2026-11-07", None), (["08:00"], "2026-10-01", "2026-11-05"),
                              (["09:00"], "2026-11-06", "2026-11-06")],
            # the dose taken out of the log again: the kept days end a day sooner, and the day is the last change's
            "Takenout": [(["10:30"], "2026-11-06", None), (["08:00"], "2026-10-01", "2026-11-05")],
            # the same, where the kept line held that day alone: nothing is left of it
            "Nothingleft": [(["12:00"], "2026-11-06", None), (["08:00"], "2026-10-01", "2026-11-05")]})


class Found(Temp):
    def test_what_earlier_finds_is_in_a_recording(self):
        """made/changed-again changes a line again on the day it was changed: with a server whose earlier() finds nothing
        there, both layers differ."""
        code = self.path("code")
        for folder in ("server", "demo"):
            shutil.copytree(os.path.join(ROOT, folder), os.path.join(code, folder),
                            ignore=shutil.ignore_patterns("__pycache__"))
        for file in made.ROOT_JSON + ("requirements.txt",):
            if os.path.exists(os.path.join(ROOT, file)):
                shutil.copy(os.path.join(ROOT, file), code)
        with open(os.path.join(code, "server", "med_reminders.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef earlier(db, pid, rid, was):\n    return []\n")
        outs = [self.path("now"), self.path("nothing")]
        for out, server in zip(outs, (ROOT, code)):
            run = recorded(out, "--case", AGAIN, code=server)
            self.assertEqual(run.returncode, 0, run.stderr)
        for layer in ("reminders", "rows"):
            now, then = (value(out, AGAIN, layer) for out in outs)
            self.assertNotEqual(now, then, layer)


if __name__ == "__main__":
    unittest.main()
