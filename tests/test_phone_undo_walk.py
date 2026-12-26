#!/usr/bin/env python3
"""Imports, renames, schedule lines and undos in the phone app, in any order (server/phone_undo.py, server/phone_lines.py): no line
reminds for another medication than the one it was set on, none starts or stops without a word, and nothing is said that isn't so.

Fictional data only.

  python3 tests/test_phone_undo_walk.py
"""
import json, os, random, re, sys, unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_undo as undo   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)
from test_phone_undo import DOUBT, NEW, OLD, PAUSED, SCRAP, TODAY, YESTERDAY, Refusal, done, edit, inside, mode, new_profile, record, rows_of   # noqa: E402

from server import db as dbm, export, history, med_log, med_reminders, medications, phone_lines, phone_meds, phone_undo, preview, records   # noqa: E402


def setUpModule():
    undo.setUpModule()


def tearDownModule():
    undo.tearDownModule()


class Walk(unittest.TestCase):
    """Made-up histories by seed: medications of the records and one of the person's own, two or three imports that rename some, some to one name,
    records hidden, shown and renamed by the person, schedule lines, doses and side effects set in between, paused lines resumed, and the imports
    undone in any order. The rules are asked of each step by the walk's own books (lines), never by phone_undo's:
    - A line reminds only under a medication with a record it was set on, or one that came in under the name of one, and never where those are two
      medications of two names by now.
    - One that reminds and didn't has been resumed, or what's undone had stopped or paused it and its medication is of the same records again.
    - One that reminded and doesn't was stopped with its medication, or paused for a reason above; and it's said.
    - What's under another name is said, but where a whole medication went along with the person's rename, or with an undo to its name before.
    - A sentence names nothing that's as it was. What's said beforehand is what's said, and done.
    hurt: with a damaged row at most steps, that's whole again after it: a line that isn't due while it's damaged is asked about no more till then.
    SEEDS=0-400 python3 tests/test_phone_undo_walk.py walks more of them."""   # weakened: written anew, by the rules of phone_lines; an earlier build's imports have tests of their own
    WENT_WRONG = (54, 61, 62, 64, 74, 80, 91, 121, 128, 218, 220, 225, 517, 6142)   # as this was written, and with a damaged row
    HURT = (44, 106, 121, 148, 161, 217, 292, 420, 489, 498, 657, 700, 930, 966, 1120)
    AGAIN = (95, 109, 129, 147, 197, 388, 1028, 1039, 1166, 1563, 1963)   # a name that one that's gone had alone, or beside a damaged correction
    NAMES = ["Fictionamide 5 mg", "Fictinol 5 mg", "Otheramide 5 mg", "Newinol 5 mg"]
    ALL = {medications.med_key(n): n for n in (*NAMES, "Mine 57")}

    def store(self, pid, events, edits_=(), tell=False, details=None, again=False, **more):
        """An export saved as jobs._save does; again: with records here, as it has them by now. -> (the import, what its review says of what's set on
        medications)"""
        data = {"events": events, "details": details or {}, "labs": [], "costs": [], "corrections": {"edits": list(edits_)}, **more}

        def save(db):
            export.restore(db, pid, data, lambda n: None, [])
            if not again:
                return records.store(db, pid, data, "upload", fmt="sanguity")
            iid = records.store(db, pid, preview.trim(data, dups := preview.find(db, pid, "sanguity", data)), "upload", fmt="sanguity")
            preview.change(db, pid, iid, data, dups, lambda url: None)
            return iid
        said = []
        with mode.database() as db:
            if tell:
                was = phone_undo.hanging(db, pid, note=False)
                with export.undone(db):
                    save(db)
                    said = [x["said"] for x in phone_lines.listed(phone_lines.told(db, pid, was, "import", will=True)[0])]
            with dbm.transaction(db):
                was = phone_undo.before(db, pid)
                iid = save(db)
                phone_undo.keep(db, pid, iid, was)
        return iid, said

    def spoiled(self, pid, R, but=None):
        """A record, a correction or something set that no key opens, by R; none of import but's records. -> (what it is, what puts it back while the row is there)"""
        t = R.choice(("edits", "edits", "events", "events", "med_reminders", "med_doses", "journal"))
        if not (got := {i: r for i, r in rows_of(pid, t).items() if t != "events" or r["import_id"] != but}):
            return None, lambda: None
        i, column = R.choice(sorted(got)), R.choice(("value", "target_key")) if t == "edits" else "body"

        def put(value, was):
            with mode.database() as db, dbm.transaction(db):
                db.execute(f"UPDATE {t} SET {column}=? WHERE id=? AND {column}=?", (value, i, was))
                records._bump(db, pid)
        with mode.database() as db:
            was = db.execute(f"SELECT {column} FROM {t} WHERE id=?", (i,)).fetchone()[0]
        put(SCRAP, was)
        return (t, i, column), lambda: put(was, SCRAP)

    @staticmethod
    def rings(db, pid, meds):
        """The ids of the lines that give a dose today or in the week after under one of these medications, as the phone's reminders go by them."""
        by = {m["key"]: m for m in meds if not m.get("held")}
        days = [date.today() + timedelta(days=n) for n in range(8)]
        return {r["id"] for r in med_reminders.listing(db, pid) if not r["paused"] and (m := by.get(r["med"])) and any(
            med_log.scheduled([r], day, m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by")) for day in days)}

    def state(self, pid):
        """({a medication's key: (its name, its records' source keys, those of them shown, whether it's taken, those joined into one)}, {what's set: (that key, whether it reminds, whether it's paused)})"""
        with mode.database() as db:
            of = {e["id"]: e["key"] for e in medications.raw(db, pid)["events"]}
            seen = json.loads(records.served(db, pid) or b"{}").get("medications") or []   # (as the phone has them)
            shown, rings = {i for m in seen for i in phone_undo._where([m])}, self.rings(db, pid, seen)
            self.assertEqual({m["key"]: {i for i in phone_undo._where([m]) if i in shown} for m in phone_undo.medicines(db, pid) if not m.get("hidden")},
                             {m["key"]: {*phone_undo._where([m])} for m in seen}, "the medications that lines are asked of are those the phone shows")
            meds = {m["key"]: (m["name"], frozenset(of[i] for i in phone_undo._where([m])), frozenset(of[i] for i in phone_undo._where([m]) if i in shown), (m.get("hidden"), m.get("held"), m.get("stop"), m.get("ended")), frozenset(of.get(i) for i in m.get("within", ()))) for m in phone_undo.medicines(db, pid)}
        named, out = {medications.med_key(m[0]): k for k, m in meds.items() if k.startswith("own:")}, {}
        for t in ("med_reminders", "med_doses", "journal"):
            for i, r in rows_of(pid, t).items():
                key = phone_undo._key(t, json.loads(r["body"])["med"])
                key = named.get(key, key) if t == "journal" else key
                m = meds.get(key)
                out[t, i] = key, t == "med_reminders" and i in rings, bool(r["paused"]) if t == "med_reminders" else False
        return meds, out

    def due(self, pid):
        """The schedule lines that can remind as it is, whatever can't be read."""
        with mode.database() as db:
            return {("med_reminders", i) for i in self.rings(db, pid, [m for m in phone_undo.medicines(db, pid) if not m.get("hidden")])}

    def walk(self, seed, hurt=False, wide=False, again=False):
        R, H, W, A, pid = random.Random(seed), random.Random(f"hurt {seed}"), random.Random(f"wide {seed}"), random.Random(f"again {seed}"), new_profile()
        quoted = lambda y: {medications.med_key(n) for n in re.findall("“([^”]*)”", y)}   # noqa: E731
        base = [record(i + 1, self.NAMES[i % 3], day, "med") for i, day in enumerate(R.sample([(date.today() - timedelta(days=n)).isoformat() for n in range(20, 60)], R.choice((2, 3, 3, 4))))]
        self.store(pid, base, details={str(x["id"]): {"type": "med", "status": "Active", "instructions": f"{x['id']} a day"} for x in base} if wide else None)
        if again:
            self.store(pid, [record(90, "Office visit")])
        plain = lambda name: self.ALL.get(medications.med_key(name), name)   # noqa: E731  (one medication, whatever the strength)
        title = {x["key"]: x["title"] for x in base}   # the name each record came in under, or a file has given it in place
        mine_ = {}   # {a record the person has given a name: it}
        gone_as = {}   # {a record that's gone, and that the person had made one with another by its name: that name}
        lines, under, stopped, dim, trace = {}, {}, {}, set(), []   # what's set: {it: the records it was set on}; {it: the names they had then}; {a line: [(the change that stopped or paused it, its medication's records then)]}
        imports, hidden, own, named, mine = [], {}, {}, {}, None   # named: {an import: {a record: the medication's key before it}}

        def step(what, change, act):
            """act() does the change, and gives what's said of it before and after ([sentences] each); then the rules are asked."""
            meds, was = self.state(pid)
            bad, mend = self.spoiled(pid, H, change[1] if change[0] == "undo" else None) if hurt and change[0] not in ("import", "resumed", "changed") and H.random() < .7 else (None, lambda: None)
            trace.append([what, bad])
            sound = was
            if bad:   # (as it is by then: the damage has stopped a line, or shown it another name)
                due = self.due(pid)
                was = {x: (at, x in due, paused) if x[0] == "med_reminders" else (at, rang, paused) for x, (at, rang, paused) in was.items()}
            try:
                then, said = act()
            except Refusal:   # (what's damaged is in the way: it's as it was, and goes on without)
                bad, was = None, sound
                mend()
                then, said = act()
            trace[-1] += [then, said]
            if bad:   # (one that isn't due while it's there is asked about again once it's saved anew: a file's import is what mends it)
                due = self.due(pid)
            mend()
            after, now = self.state(pid)
            for x, (at, rang, _) in sound.items() if bad else ():   # (what its medication was called can't be seen any more, as that comes back by another name)
                if x[0] == "med_reminders" and x != bad[:2] and rang and x in now and now[x][0] not in after:
                    self.assertTrue(any({at, now[x][0]} & quoted(y) for y in said), ("silent for good, unsaid", x, at, now[x], (seed, trace)))
            for x in [x for x in lines if bad and x[0] == "med_reminders" and x in now and now[x][1] != (x in due)]:   # (or is due only while it's there: what it was joined with can't be read)
                lines.pop(x)
            with mode.database() as db:
                raw = medications.raw(db, pid)["events"]
            ids, names_ = {e["id"]: e["key"] for e in raw}, {e["key"]: plain(e["title"]) for e in raw if e["k"] in medications.MED_KINDS}
            why = (seed, trace)
            whole_ = dict(lines)
            for x in lines if change[0] == "import" else ():   # (one that gets another name in place isn't of what stays with those set on with it)
                if x in now and (here := lines[x] & after.get(now[x][0], ((), frozenset()))[1]) and now[x][0] == was.get(x, now[x])[0]:
                    lines[x] = frozenset(k for k in lines[x] if k in here or names_.get(k, title[k]) == title[k])
            title.update({**names_, **title} if change[0] == "import" else names_)   # (the import's own word for one here counts from the next change on)
            there = {k for m in after.values() for k in m[1]}
            for key, m in meds.items():
                for k in m[1] - there:   # (or it's joined into another's)
                    if medications.med_key(mine_.get(k)) == key and (key not in after or m[1] & after[key][1]):
                        gone_as[k] = plain(mine_[k])
            for k in there:
                gone_as.pop(k, None)
            if bad and bad[0] in phone_undo.BY_MED:   # (one that can't be read itself stays where it is, unsaid)
                lines.pop(bad[:2], None)
            self.assertEqual([done(x) for x in then] if then is not None else said, said, why)
            for x, (at, rings, paused) in now.items():
                if x not in was or x not in lines :
                    continue
                at0, rang, held = was[x]
                of, m, m0 = lines[x], after.get(at), meds.get(at0)
                unseen = bad and (bad[0] == "edits" or bad[0] == "events" and ids.get(bad[1]) in {*of, *(m[1] if m else ()), *(m0[1] if m0 else ())})   # (nor say what becomes of it: whether it may remind counts)
                called = {k: gone_as[k] if k in gone_as and (medications.med_key(gone_as[k]) == at or gone_as[k] in {title[y] for y in of - {k}}) else title[k] for k in of}
                names = {*called.values()}
                records_, shown = (m[1], m[2] or m[1]) if m else (frozenset(), frozenset())
                its = at.startswith("own:") or bool(m and of & m[4] or {title.get(k) for k in (shown | m[4] if m else shown)} & {*names, *(title[k] for k in of)})
                at_ = lambda k: next((key for key, y in after.items() if k in y[1] | y[4]), medications.med_key(title[k]))   # noqa: E731
                here = {k: next((key for key, y in after.items() if k in y[1] | y[4]), medications.med_key(called[k])) for k in of}
                two = len(set(here.values())) > 1 and len(names) > 1 and len({title[k] for k in of}) > 1
                sure = its and (at.startswith("own:") or not m or bool(of & m[4] or {title.get(k) for k in shown | m[4]} & names)) and len({gone_as.get(k, title[k]) for k in of}) < 2   # (of the one name it has, whichever is asked)
                mine_said = {medications.med_key(n) for n in (*(y[0] for y in (m, m0) if y), *names, *under[x], *(title[k] for k in of))}
                came = [y for y in said if quoted(y) & mine_said]   # what's said that names it, in whichever strength
                if change[0] == "import" and not hurt and m0 and m0[2] and at0 in after and of & after[at0][2]:
                    self.assertEqual(at, at0, ("a file took it from a record that's still listed there", x, why))
                if rings and not (rang and at == at0 and m0 and m[1:3] == m0[1:3]):   # (what goes on as it was is none of the change's)
                    self.assertTrue(its and (not two or at.startswith("own:")), ("it reminds under another", x, at, sorted(of), why))
                again = False
                if rings and not rang:
                    again = change[0] in ("resumed", "changed") and x == change[1] or change[0] == "own stop" and at == change[1] or \
                        any(c == change or c[0] == change[0] == "hide" for c, had in stopped.get(x, ()) if had == records_ or bad or x in dim)
                    self.assertTrue(again, ("it woke", x, at, stopped.get(x), sorted(records_), why))
                    self.assertTrue(change[0] in ("resumed", "changed") or unseen or any("again" in y for y in came), ("it runs again, unsaid", x, why))
                if rang and not rings and not (unseen and not paused):
                    self.assertTrue(any(re.search(PAUSED, y) if paused else "stop" in y or "isn't among" in y for y in came), ("it stopped, unsaid", x, was[x], now[x], after.get(at), why))
                if paused and not held and rang and m and not bad:
                    lost = at != at0 and not any(k in y[1] for y in after.values() for k in of)   # (nothing's left of what it was set on, and it's under another name)
                    self.assertTrue(not sure or two or len({at_(k) for k in whole_[x]}) > 1 and len({title[k] for k in whole_[x]}) > 1 or lost or any(DOUBT.split(",")[0] in y for y in came), ("paused for nothing", x, at, why))
                left = {k for k in (m0[1] if m0 else ()) if any(k in y[1] for y in after.values())}
                whole = change[0] != "import" and left and left == records_ and all(named.get(change, {}).get(k, at) == at for k in left)
                if at != at0 and m and not whole and not unseen and not (not m[2] and records_ and (not m0 or not m0[2])):
                    self.assertTrue(any(medications.med_key(m[0]) in quoted(y) or "another medication of that name" in y for y in came), ("it changed place, unsaid", x, at0, at, why))
                if x[0] == "med_reminders" and held is False and (paused or rang and not rings):
                    stopped.setdefault(x, []).append((change, m0[1] if m0 else frozenset()))
                    if bad:   # (what its medication was of couldn't all be seen)
                        dim.add(x)
            title.update(names_)
            kept = {n for n in self.ALL.values() if (k := medications.med_key(n)) in meds and meds[k] == after.get(k) and not any(k in (was[x][0], now[x][0]) and (was[x] != now[x] or any(c == change for c, _ in stopped.get(x, ()))) for x in now if x in was)
                    and not any(k == at0 and rang for x, (at0, rang, _) in was.items() if x not in now)}   # (a line of its own went)
            for y in (y for y in said if not bad and not (hurt and "paused" in y)):   # (a name that's in none of what changed; one noted or stopped beside damage before is still in doubt)
                of = set(re.findall("“([^”]*)”", re.sub(f"^The schedules? “.*?(?={PAUSED})", "", y)))   # (without the paused lines' own words)
                self.assertFalse(DOUBT.split(",")[0] not in y and of and of <= kept, ("nothing of it changed", y, why))
            self.assertTrue(not re.search(PAUSED, " ".join(said)) or any(paused for *_, paused in now.values()), why)

        def asked(method, at, body=None):
            r = inside(method, at, body) if body is not None else inside(method, at)
            if r.status_code == 409:
                raise Refusal
            self.assertIn(r.status_code, (200, 201), (r.body, trace))
            return r.json()

        def edits_at(path=""):
            return f"/api/profiles/{pid}/edits{path}"

        def undo():
            iid = imports.pop(R.randrange(len(imports)))

            def act():
                with mode.database() as db:
                    then = [x["said"] for x in phone_undo.left(db, pid, iid)[0]]
                    r = history.undo(db, pid, iid, db.execute("SELECT * FROM users").fetchone())
                self.assertEqual(r["note"], phone_lines.joined(r.get("notes", ())))
                return [x for x in then if done(x)], [x["said"] for x in r.get("notes", ())]
            step(f"undo {iid}", ("undo", iid), act)

        def edited(k, action, **body):
            """The person's correction of record k."""
            with mode.database() as db:
                i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == k)
            got = []

            def act():
                got[:] = [asked("POST", edits_at(), {"event": i, "action": action, **body})]
                return None, [x["said"] for x in got[0].get("notes", ())]
            step(f"{action} {k}", (action, k), act)
            return got[0]["id"]

        def back(action, k, eid):
            step(f"{action} {k} back", (action, k), lambda: (None, [x["said"] for x in asked("DELETE", edits_at(f"/{eid}")).get("notes", ())]))

        def shown():
            return sorted(k for m in self.state(pid)[0].values() for k in m[2])
        todo = ["import"] * R.choice((2, 3)) + ["line"] * 4 + [x for x in ("hide", "hide", "show", "own", "own", "mine", "stop", "resume", "resume") if R.random() < .5]
        R.shuffle(todo)
        for x in ("strength", "strength", "entry", "entry", "change", "change", "twice", "lines") if wide else ():
            if W.random() < .6:
                todo.insert(W.randrange(1, len(todo) + 1), x)
        for x in ("amend", "amend", "amend", "join", "join", "apart", "apart", "loose", "taken", "taken", "resume", "visit", "show") if again else ():
            if A.random() < .6:
                todo.insert(A.randrange(1, len(todo) + 1), x)
        steps, aim = [*todo, *(["resume"] if R.random() < .5 else [])], None
        for n, what in enumerate(steps):
            if what == "import":
                new = [record(10 + n, R.choice(self.NAMES), (date.today() - timedelta(days=R.randrange(1, 60))).isoformat(), "med")] if R.random() < .3 else []
                title.update({x["key"]: x["title"] for x in new})
                fixes = [edit("rename", x["id"], x, title=to) for x in R.sample([*base, *new], R.choice((1, 1, 2))) if (to := R.choice(self.NAMES)) != x["title"]]
                was, got = self.state(pid)[0], []

                def act():
                    iid, then = self.store(pid, new, fixes, True)
                    got.append(iid)
                    return None, [done(x) for x in then]
                step("import " + str([(x["key"], x["title"]) for x in new] + [(f["key"], f["value"]["title"]) for f in fixes]), ("import", n), act)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
                if len(imports) > 1 and R.random() < .2:
                    undo()
            elif what in ("amend", "join"):   # (again: records here that a file has otherwise by now, or has as one)
                with mode.database() as db:
                    raw = medications.raw(db, pid)
                here, changed, details = [e for e in raw["events"] if e["k"] in medications.MED_KINDS], [], {}
                new = [record(10 + n, A.choice(self.NAMES), (date.today() - timedelta(days=A.randrange(1, 60))).isoformat(), "med")] if A.random() < .3 else []
                if what == "join":
                    pairs = [*here, record(90, "Office visit")]
                    x, y = A.sample(pairs, 2) if len(pairs) > 1 else (None, None)
                    fixes = [{**edit("merge", 0, x, other=y["key"]), "key": x["key"]}] if x else []
                else:
                    fixes = [edit("rename", x["id"], x, title=to) for x in A.sample(base, 1) if (to := A.choice(self.NAMES)) != x["title"]] if A.random() < .3 else []
                    for e in A.sample(here, min(len(here), A.choice((1, 1, 2)))):
                        x = {**{k: e[k] for k in ("t", "k", "title", "sub", "key")}, "id": 1000 + e["id"]}
                        d = {**(raw["details"].get(str(e["id"])) or {"type": "med"}), "status": "Active"}
                        how = A.choice(("name", "name", "strength", "ended", "active", "day"))
                        x.update({"title": A.choice(self.NAMES)} if how == "name" else {"title": x["title"].replace("5 mg", "10 mg")} if how == "strength" else
                                 {"t": (date.today() - timedelta(days=A.randrange(1, 60))).isoformat() + "T10:00:00"} if how == "day" else {})
                        d.update({"status": "Completed", "end": (date.today() - timedelta(days=A.randrange(0, 9))).isoformat()} if how == "ended" else {})
                        changed.append(x)
                        details[str(x["id"])] = d
                    changed.append(record(200 + n, "Check-up", TODAY))   # (so it's the newer file)
                title.update({x["key"]: x["title"] for x in new})
                got = []

                def send():
                    iid, then = self.store(pid, [*new, *changed], fixes, True, details, again=bool(changed))
                    got.append(iid)
                    return None, [done(x) for x in then]
                was = self.state(pid)[0]
                step(f"{what} " + str([(x["key"], x["title"], x["t"][:10], (details.get(str(x["id"])) or {}).get("status")) for x in (*new, *changed)] + [(f["key"], f["value"].get("title") or f["other"]) for f in fixes]), ("import", n), send)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
            elif what in ("apart", "loose"):   # (a file's correction taken back by itself)
                mine_too = {*own.values(), *hidden.values()}
                if eids := [i for i, r in rows_of(pid, "edits").items() if i not in mine_too and r["action"] in (("merge",) if what == "apart" else ("rename",))]:
                    back(what, "", A.choice(eids))
            elif what == "visit":   # (hidden, it isn't joined with a medication's record any more, till it's shown)
                with mode.database() as db:
                    here = any(e["key"] == "f:90" for e in medications.raw(db, pid)["events"])
                if here and "f:90" not in hidden:
                    hidden["f:90"] = edited("f:90", "hide")
            elif what == "taken":   # (the person gives a record a name that another has, had or gets, and sets a line on it)
                called = {k: m[0] for m in self.state(pid)[0].values() for k in m[1]}
                brought, away = [k for k in shown() if k not in {x["key"] for x in base}], [x["title"] for x in base if x["key"] in called and called[x["key"]] != x["title"]]
                often = brought and away and A.random() < .7   # (an import's record, and what one that has another name by now came in as)
                if (k := A.choice(brought if often else shown() or [None])) and k not in own:
                    mine_[k] = A.choice(away if often else self.NAMES).replace("5 mg", A.choice(("5 mg", "10 mg")))
                    own[k] = edited(k, "rename", title=mine_[k])
                    aim = medications.med_key(mine_[k])
                    steps.insert(n + 1, "line")
            elif what in ("strength", "entry", "twice", "lines"):   # (wide: what else a file can bring that ends a schedule, or starts it)
                meds = self.state(pid)[0]
                if not (at := W.choice(sorted(k for k, m in meds.items() if m[2] and not k.startswith("own:")) or [None])):
                    continue
                new, details, more, day = [], {}, {}, lambda: (date.today() - timedelta(days=W.randrange(0, 20))).isoformat()
                if what in ("strength", "twice"):
                    name = W.choice(self.NAMES)
                    for i in range(1 + (what == "twice")):   # (listed on one day with two sets of directions)
                        new.append(record(100 + 2 * n + i, name.replace("5 mg", "10 mg"), day() if not i else new[0]["t"][:10], "med"))
                        title[new[-1]["key"]] = name   # (one medication, whatever the strength)
                        details[str(new[-1]["id"])] = {"type": "med", "instructions": f"{i + 1} a day", **({"status": "Active"} if what == "twice" else W.choice(({"status": "Active"}, {"status": "Stopped"}, {"status": "Stopped", "end": day()})))}
                elif what == "entry":
                    more["medEntries"] = [{"key": at, **W.choice(({"status": "On hold"}, {"status": "On hold", "stop": TODAY}, {"stop": day()}, {"hidden": True}, {"dose": "2 a day"}))}]
                else:   # (one of its own, turned off and on again there)
                    more["reminders"] = [{"med": at, "name": meds[at][0], "times": ["09:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "resumed": [[NEW, YESTERDAY]], "on": True}]
                got = []

                def bring():
                    iid, then = self.store(pid, new, (), True, details, **more)
                    got.append(iid)
                    return None, [done(x) for x in then]
                was = self.state(pid)[0]
                step(f"{what} {new or more}", ("import", n), bring)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
            elif what == "change" and (held := sorted(x for x, (key, *_) in self.state(pid)[1].items() if x in lines and x[0] == "med_reminders" and key in self.state(pid)[0] and self.state(pid)[0][key][2] and not any(self.state(pid)[0][key][3]))):
                x, (meds, _) = W.choice(held), self.state(pid)
                key = self.state(pid)[1][x][0]
                there = f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(key)}/schedule"
                ids = set(rows_of(pid, "med_reminders"))
                lines[x] = meds[key][2]
                under[x].add(meds[key][0])
                stopped.pop(x, None)

                def put():
                    line = next(y for y in asked("GET", there)["lines"] if y["id"] == x[1])
                    asked("PUT", f"{there}/{x[1]}", {**line, "times": [{"at": f"{W.randrange(24):02}:15", "amount": 1, "unit": "tablet"}]})
                    return None, []
                step(f"change {x[1]}", ("changed", x), put)
                for i in set(rows_of(pid, "med_reminders")) - ids:   # (the days before it, that have ended)
                    lines["med_reminders", i], under["med_reminders", i] = lines[x], {*under[x]}
            elif what == "mine" and not mine:
                asked("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictizole", "start": OLD})
                mine = next(k for k in self.state(pid)[0] if k.startswith("own:"))
            elif what == "stop" and mine:
                at = next(e["id"] for e in (dict(r) for r in rows_of(pid, "med_entries").values()) if json.loads(e["body"]).get("own"))
                for stop in (NEW, ""):
                    was = asked("GET", f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(mine)}")["own"]
                    step(f"stop {stop}", ("own stop", mine), lambda: (None, [x["said"] for x in asked("PUT", f"/api/profiles/{pid}/medications/own/{at}", {**was["fields"], "stop": stop, "was": was["was"]}).get("notes", ())]))
            elif what == "line" and (meds := {k: m for k, m in self.state(pid)[0].items() if m[2] or k == mine}):
                key = R.choice(sorted(meds, key=lambda k: (medications.is_own(k), meds[k][0], k))) if aim not in meds else aim   # (one's own has another key each time)
                aim, name = None, meds[key][0]
                body = {"med": key, "name": name, "times": ["08:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [], "asneeded": False}
                with mode.database() as db, dbm.transaction(db):
                    ids = [db.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(b))).lastrowid for t, b in (
                        ("med_reminders", body), ("med_doses", {"med": key, "name": name, "t": f"{OLD}T08:00", "status": "taken"}),
                        ("journal", {"kind": "side_effect", "t": f"{OLD}T09:00", "title": "x", "med": name}))]
                lines.update({x: meds[key][2] for x in zip(("med_reminders", "med_doses", "journal"), ids)})
                under.update({x: {name} for x in zip(("med_reminders", "med_doses", "journal"), ids)})
                trace.append(["line", ids[0], key, sorted(meds[key][2])])
            elif what == "resume" and (held := sorted(x for x, (key, _, paused) in self.state(pid)[1].items() if paused and x in lines and key in self.state(pid)[0] and self.state(pid)[0][key][2])):
                x = R.choice(held)
                key = self.state(pid)[1][x][0]
                lines[x] = self.state(pid)[0][key][2]
                under[x].add(self.state(pid)[0][key][0])   # (the person's word that it belongs there)
                stopped.pop(x, None)
                step(f"resume {x[1]}", ("resumed", x), lambda: (asked("PATCH", f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(key)}/schedule/{x[1]}", {"paused": False}), (None, []))[1])
            elif what == "hide" and (k := R.choice(shown() or [None])):
                hidden[k] = edited(k, "hide")
            elif what == "show" and hidden:
                back("hide", k := R.choice(sorted(hidden)), hidden.pop(k))
            elif what == "own" and (k := R.choice(shown() or [None])) and k not in own:
                mine_[k] = R.choice(("Mine 57", "Mine 57", *self.NAMES))
                own[k] = edited(k, "rename", title=mine_[k])
                if R.random() < .4:
                    mine_.pop(k)
                    back("rename", k, own.pop(k))
        for k in sorted(hidden) if R.random() < .5 else ():
            back("hide", k, hidden.pop(k))
        while imports:
            undo()
        for k in sorted(hidden):
            back("hide", k, hidden.pop(k))

    def seeds(self, *more):
        first, _, last = os.environ.get("SEEDS", "").partition("-")
        return range(int(first), int(last)) if last else [*range(30), *more]

    def test_no_line_reminds_for_another_or_goes_unsaid(self):
        for seed in self.seeds(*self.WENT_WRONG):
            with self.subTest(seed=seed):
                self.walk(seed)

    def test_nor_by_what_else_a_file_brings(self):
        """Another strength that stopped, two sets of directions, a change of the person's own (on hold, stopped, hidden) and lines of its own; and the
        lines here changed, the days before kept. Without damage and beside a damaged row."""
        for seed in self.seeds(58):
            with self.subTest(seed=seed):
                self.walk(seed, wide=True)
                self.walk(seed, wide=True, hurt=True)

    def test_nor_by_records_that_a_file_changes_or_joins(self):
        """Records here that a newer file has under another name, day or strength, or as ended, or joined with another's or a visit's; a file's correction
        taken back by itself; a name of another's that the person gives. Without damage and beside a damaged row."""
        for seed in self.seeds(*self.AGAIN):
            with self.subTest(seed=seed):
                self.walk(seed, again=True)
                self.walk(seed, again=True, hurt=True)

    def test_nor_beside_a_damaged_row(self):
        for seed in self.seeds(*self.HURT):
            with self.subTest(seed=seed):
                self.walk(seed, hurt=True)


if __name__ == "__main__":
    unittest.main()
