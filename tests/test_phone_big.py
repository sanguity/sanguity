#!/usr/bin/env python3
"""A big file in the phone app: nothing done with one keeps the rest of the app from running for long (server/steady.py).

Fictional data only.

  python3 tests/test_phone_big.py
"""
import gc, json, os, random, sys, threading, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_phone_mode as mode   # sets phone mode's environment, before the app is imported   # noqa: E402

from server import config, db as dbm, jobs, phone_words, records, steady   # noqa: E402

HOW = ({}, {"separators": (",", ":"), "ensure_ascii": False}, {"separators": (",", ":"), "allow_nan": False})


def some(rng, deep=0):
    """Anything JSON says, a long list or object among it now and then."""
    kind = rng.randrange(9 if deep < 5 else 6)
    if kind < 6:
        return (None, True, rng.randrange(-9, 9), rng.random(), "é\ud83d\ude00 \"x\\", "")[kind]
    n = rng.choice((0, 1, 3, 5, steady.PIECE + 1 if deep and rng.random() < 0.05 else 2))
    if kind == 6:
        return {rng.choice((f"k{i}", i, f"“{i}")): some(rng, deep + 1) for i in range(n)}
    return [some(rng, deep + 1) for _ in range(n)]


class Texts(unittest.TestCase):
    def test_said_as_json_says_it(self):
        rng, most = random.Random(8), steady.PIECE
        long = [{str(i): i for i in range(n)} for n in (most - 1, most, most + 1, 2 * most, 2 * most + 1)]
        long += [[*x] for x in long] + [{i: [i] for i in range(most * 2)}, {1: 0, "1": 1, None: 2, True: 3, 0.5: 4}]
        long += [{"data": {"labs": [{"name": "Fictionase", "pts": [[f"2026-01-01T00:00:{i}", i] for i in range(most * 3)]}, {}], "events": [], "x": [*long]}}]
        for obj in long + [some(rng) for _ in range(300)]:
            for how in HOW:
                self.assertEqual(steady.dumps(obj, **how), json.dumps(obj, **how))
                with mock.patch.object(steady, "PIECE", 3):   # weakened: a smaller piece, so what is small stands beside what is not in every order
                    self.assertEqual(steady.dumps(obj, **how), json.dumps(obj, **how))
            text = json.dumps(obj)
            for given in (text, text.encode()):
                self.assertEqual(steady.loads(given), json.loads(given))

    def test_what_json_refuses(self):
        for obj in (float("nan"), {"a": [0] * steady.PIECE + [float("inf")]}, {"a": {"b": float("nan")}}):
            self.assertRaises(ValueError, steady.dumps, obj, allow_nan=False)
        self.assertRaises(TypeError, steady.dumps, {"a": {1, 2}})
        self.assertRaises(ValueError, steady.loads, "{")

    def test_many_small_ones_are_written_together(self):
        """Each value of the records apart took the phone longer than all the rest of the writing."""
        written, real = [], json.JSONEncoder.encode
        with mock.patch.object(json.JSONEncoder, "encode", lambda self, o: written.append(1) or real(self, o)):   # weakened: only counted
            steady.dumps({"details": {str(i): {"rows": [i], "said": {"a": i}} for i in range(steady.PIECE)}})
        self.assertLess(len(written), 20)

    def test_others_have_their_turn_in_the_middle(self):
        """Python passes its lock on where a function of its own begins, never within its C code: counted, for each way."""
        n = 0

        def seen(frame, event, arg):
            nonlocal n
            n += event == "call"
        data = {"labs": [{"pts": [[i, i] for i in range(steady.PIECE * 10)]}], "events": [{"id": i} for i in range(steady.PIECE * 10)]}
        text = json.dumps(data)
        for what, given, least in ((steady.loads, text, steady.PIECE * 10), (steady.dumps, data, 20), (json.loads, text, 0)):
            n = 0
            sys.setprofile(seen)
            try:
                what(given)
            finally:
                sys.setprofile(None)
            self.assertGreaterEqual(n, least)
        self.assertLess(n, 10, "json.loads alone: the control")


class Doses(unittest.TestCase):
    """A dose logged in the profile that has the big file: the records kept in memory for the page get the doses as they are now."""
    def kept(self, phone=True):
        """Its records read, and a dose's write: -> what's kept of them after it, and of which revisions it's known that a dose alone led to them."""
        config.PHONE = phone
        self.addCleanup(setattr, config, "PHONE", True)
        pid = mode.inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"] if phone else self.pid
        self.pid = pid
        db = dbm.connect()
        self.addCleanup(db.close)
        with dbm.transaction(db):
            records.store(db, pid, {"events": [{"id": 1, "t": "2026-01-01", "k": "note", "title": "Größe “x”", "sub": ""}], "details": {}}, "test")
        records.page(db, pid)
        self.assertIn(pid, records._cache)
        with dbm.transaction(db):
            records.keep_doses(db, pid)
        entry = records._cache[pid]
        self.assertEqual(entry["key"][0], records.rev(db, pid), "kept, not worked out again")
        return entry, [n for (of, _), those in records._dosed.items() if of == pid for n in those]

    def test_a_piece_at_a_time(self):
        read, written = [], []
        with mock.patch.object(steady, "loads", side_effect=lambda t: read.append(len(t)) or json.loads(t)):   # weakened: only to hear that it's asked, for these texts
            with mock.patch.object(steady, "dumps", side_effect=lambda o, **how: written.append(1) or json.dumps(o, **how)):   # weakened: the same
                entry, _ = self.kept()
        self.assertIn(len(entry["body"]), read)
        self.assertGreaterEqual(len(read), 2)
        self.assertGreaterEqual(len(written), 4, "body and page, worked out and then with the doses")

    def test_on_a_server_no_note_is_kept_of_them(self):
        entry, dosed = self.kept()
        self.assertEqual(dosed, [entry["key"][0]])
        records.forget()
        self.assertEqual(records._dosed, {})
        self.assertEqual(self.kept(phone=False)[1], [])


class AtOnce(unittest.TestCase):
    """The app's screens and its reminders ask for the same records as it opens: they're put together once, for all of them."""
    def setUp(self):
        self.addCleanup(setattr, config, "PHONE", True)
        self.pid = mode.inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]
        db = dbm.connect()
        self.addCleanup(db.close)
        with dbm.transaction(db):
            records.store(db, self.pid, {"events": [{"id": 1, "t": "2026-01-01", "k": "note", "title": "Fictional", "sub": ""}], "details": {}}, "test")
        records.forget()
        self.db, self.times = db, 0

    def asked(self, ask, name, slow, n=3):
        """What n threads get that ask at once, each on a connection of its own, while records.<name> is slow() first."""
        real, got, line, count = getattr(records, name), [], threading.Barrier(n), threading.Lock()

        def slowly(*args, **how):
            with count:
                self.times += 1
                mine = self.times
            slow(mine)
            return real(*args, **how)

        def one():
            db = dbm.connect()
            try:
                line.wait(20)
                got.append(ask(db))
            except RuntimeError as e:
                got.append(e)
            finally:
                db.close()
        with mock.patch.object(records, name, slowly):   # weakened: the real one runs, later
            threads = [threading.Thread(target=one) for _ in range(n)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        self.assertEqual(len(got), n)
        self.assertEqual(records._making, {})
        return got

    def test_put_together_once(self):
        got = self.asked(lambda db: records._entry(db, self.pid), "_assemble", lambda _: time.sleep(0.3))
        self.assertEqual(self.times, 1)
        self.assertTrue(all(e is got[0] for e in got))
        self.assertIn(b"Fictional", got[0]["body"])

    def test_on_a_server_each_does_as_ever(self):
        config.PHONE = False
        self.asked(lambda db: records._entry(db, self.pid), "_assemble", lambda _: time.sleep(0.3))
        self.assertGreater(self.times, 1)

    def test_a_write_meanwhile_and_somebody_else(self):
        other = mode.inside("POST", "/api/profiles", {"name": "Ignaz Fictional"}).json()["id"]
        with dbm.transaction(self.db):
            records.store(self.db, other, {"events": [{"id": 1, "t": "2026-01-01", "k": "note", "title": "Another", "sub": ""}], "details": {}}, "test")
        records.forget()
        begun, go_on, got = threading.Event(), threading.Event(), {}
        real = records._assemble

        def slowly(db, pid, *args, **how):
            data = real(db, pid, *args, **how)
            if pid == self.pid and not begun.is_set():
                begun.set()
                go_on.wait(20)
            return data

        def ask(name, pid):
            db = dbm.connect()
            try:
                got[name] = records._entry(db, pid)
            finally:
                db.close()
        with mock.patch.object(records, "_assemble", slowly):   # weakened: the real one runs, and then waits
            first, waits = (threading.Thread(target=ask, args=(name, self.pid)) for name in ("first", "waits"))
            first.start()
            self.assertTrue(begun.wait(20))
            waits.start()
            ask("other", other)   # not kept waiting
            with dbm.transaction(self.db):
                records.store(self.db, self.pid, {"events": [{"id": 1, "t": "2026-01-02", "k": "note", "title": "Later", "sub": ""}], "details": {}}, "test")
            ask("after", self.pid)
            go_on.set()
            first.join(20)
            waits.join(20)
        self.assertIn(b"Another", got["other"]["body"])
        self.assertNotIn(b"Fictional", got["other"]["body"])
        self.assertNotIn(b"Later", got["first"]["body"])
        self.assertIn(b"Later", got["after"]["body"])
        self.assertIn(b"Later", records._entry(self.db, self.pid)["body"], "and whatever is kept last, the next one has it as it is")
        self.assertIn("waits", got)
        self.assertEqual(records._making, {})

    def test_what_is_made_of_them_too(self):
        records._entry(self.db, self.pid)
        made = []

        def make(page, lab_ids):
            made.append(1)
            time.sleep(0.3)
            return object()
        got = self.asked(lambda db: records.made(db, self.pid, "test", 1, make), "_assemble", lambda _: None)
        self.assertEqual((len(made), len({id(x) for x in got})), (1, 1))
        self.assertIsNot(records.made(self.db, self.pid, "test", 2, make), got[0], "of another stamp: made anew")

    def test_one_that_fails_leaves_it_to_the_others(self):
        def slow(mine):
            time.sleep(0.3)
            if mine == 1:
                raise RuntimeError("fictional")
        got = self.asked(lambda db: records._entry(db, self.pid), "_assemble", slow)
        self.assertEqual(sorted(type(x) is dict for x in got), [False, True, True])

    def test_a_wait_has_an_end(self):
        with mock.patch.object(records, "MAKING_WAIT", 0.1):   # weakened: a shorter wait, only so the test is soon done
            got = self.asked(lambda db: records._entry(db, self.pid), "_assemble", lambda mine: time.sleep(1 if mine == 1 else 0), n=2)
        self.assertEqual(self.times, 2)
        self.assertEqual(got[0]["body"], got[1]["body"])

    def test_nobody_waits_for_itself_nor_with_records_of_its_own(self):
        key = tuple(self.db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (self.pid,)).fetchone())
        start = time.monotonic()
        with records._one_makes(("records", self.pid, key)):
            records._entry(self.db, self.pid)
        self.assertEqual(records._making, {})
        records.forget()

        def in_its_transaction():
            db = dbm.connect()
            try:
                with dbm.transaction(db):
                    records._bump(db, self.pid)
                    records._entry(db, self.pid)
                with records.once(db):
                    records._entry(db, self.pid)
            finally:
                db.close()
        key = (key[0] + 1, key[1])   # as it is after that transaction
        with records._one_makes(("records", self.pid, key)):
            other = threading.Thread(target=in_its_transaction)
            other.start()
            other.join(20)
            self.assertFalse(other.is_alive())
        self.assertLess(time.monotonic() - start, 15)


class Garbage(unittest.TestCase):
    def setUp(self):
        self.addCleanup(steady.stop)

    def test_what_was_looked_through_isnt_again_until_a_job_ends(self):
        steady.start()
        self.assertTrue(gc.isenabled())
        gc.collect()
        self.assertGreater(gc.get_freeze_count(), 10_000, "all that's in use")
        self.assertLess(len(gc.get_objects()), 5_000, "and the next look goes through little")
        steady.all()
        self.assertEqual(gc.get_freeze_count(), 0)
        gc.collect()
        self.assertGreater(gc.get_freeze_count(), 10_000)
        steady.stop()
        self.assertEqual(gc.get_freeze_count(), 0)
        gc.collect()
        self.assertLess(gc.get_freeze_count(), 2_000, "(but for Python's own) and once it's stopped, as Python does it")

    def test_and_as_the_app_leaves_the_screen(self):
        self.addCleanup(phone_words.go_on)
        steady.start()
        gc.collect()
        phone_words.pause()
        self.assertEqual(gc.get_freeze_count(), 0)

    def test_garbage_goes_after_a_job(self):
        class Round:
            pass
        import weakref
        steady.start()
        x = Round()
        x.itself, gone = x, weakref.ref(x)
        gc.collect()
        del x
        gc.collect()
        self.assertIsNotNone(gone(), "set aside as it was in use")
        steady.all()
        gc.collect()
        self.assertIsNone(gone())

    def test_with_the_jobs(self):
        jobs.start()
        try:
            self.assertIn(steady._looked, gc.callbacks)
            jobs.start()
            self.assertEqual(gc.callbacks.count(steady._looked), 1)
        finally:
            jobs.stop()
        self.assertNotIn(steady._looked, gc.callbacks)

    def test_on_a_server_nothing_of_it(self):
        config.PHONE = False
        try:
            steady.start()
            self.assertNotIn(steady._looked, gc.callbacks)
        finally:
            config.PHONE = True


def setUpModule():
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()


if __name__ == "__main__":
    unittest.main()
