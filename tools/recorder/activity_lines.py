"""Makes activity.json of crates/store/tests/data/recorded/: a few lines written by the own activity.log and activity.once
of the server at CODE, and what its readers give for them. Everything is made up, and sealed with the throwaway key that
lies in FOLDER, where the file is written. folder.py --collect runs it.

The recorded folders hold no line with an item or a session, nor a private one, so these are kept for those.

    python3 -B tools/recorder/activity_lines.py FOLDER CODE"""
import json, os, shutil, sys, tempfile

NOW = 1794744000


def main(recorded, code):
    with tempfile.TemporaryDirectory() as folder:
        key = os.path.join(folder, "key")
        shutil.copy(os.path.join(recorded, "key"), key)
        os.environ["SANGUITY_DATA"], os.environ["SANGUITY_KEY_FILE"] = os.path.join(folder, "data"), key
        sys.path.insert(0, code)
        from server import activity, crypto, db as dbm
        dbm.now = lambda: NOW
        dbm.init()
        db = dbm.connect()
        db.executescript("""INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
                            INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0);""")
        u, v = ({"id": i, "username": n, "sid": sid} for i, n, sid in ((1, "u", 5), (2, "v", 6)))
        activity.once(db, u, 1, "view", "192.0.2.1")
        activity.once(db, u, 1, "view", "192.0.2.1")   # once: not written again
        activity.once(db, u, 1, "document", "192.0.2.1", {"title": "Made-up lett\u00e9r"}, key="made-up-document")
        activity.once(db, v, 1, "view", "192.0.2.2", {"on": "household"}, key="household")
        private = {"change": "add", "kind": "question", "private": True}
        activity.log(db, "prep", u, 1, private, item=activity.PRIVATE)
        activity.log(db, "prep", v, 1, private, item=activity.PRIVATE)
        activity.log(db, "prep", v, 1, {"change": "add", "kind": "note"}, "192.0.2.2")
        activity.log(db, "link", None, 1, {"change": "view", "link": 1}, "198.51.100.7", actor=activity.SHARE_LINK)
        activity.log(db, "outside", None, 1, {"host": "fhir.example.test", "purpose": "sync"}, actor=activity.SCHEDULED_SYNC)
        activity.log(db, "password", u)
        activity.log(db, "settings.install", actor=activity.COMMAND_LINE, detail={"setting": "x", "from": 1, "to": 2.5})
        activity.log(db, "records.rekey", detail={"left": ["events"]}, actor=activity.START_UP)
        rows = [dict(r) for r in db.execute("SELECT * FROM activity ORDER BY id")]
        for r in rows:
            r["opened"] = crypto.dec(r["detail"])
        out = {"rows": rows,
               "readers": {"1": activity.for_profile(db, 1, reader=1), "2": activity.for_profile(db, 1, reader=2)},
               "accounts": activity.for_accounts(db)}
        db.close()
    with open(os.path.join(recorded, "activity.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    main(*(os.path.abspath(p) for p in sys.argv[1:]))
