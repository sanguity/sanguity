"""rows_notices: 0.4.2's notifications (server/notify.py), one step after the other on one database: each person's topic
made, made new and read; kinds turned on and off, and who wants which as access comes and goes; notifications made,
queued again, and looks at what is due, which go through or don't as the step says. Nothing is sent: what would be is in
the answer. The steps are _rows.py's, and those named below after what takes them."""
import datetime

from pycompat_tables import _rows
from pycompat_tables._rows import made

CRATE = "store"
STEPS = 900
DAY = 86400
ALL = ("results", "doses", "refills", "refills_named")
SERVERS = ("https://told.example.test", "https://other.example.test:8443", "")
# a topic as the store crate wrote it, sealed by it: 0.4.2 opens it
RUST_TOPICS = [
    (1, "enc:1:Yw3NKTLC4RLZ5sTAY7C06O2KD4kmYctCIn/gHM3G/CzI+bCIfnw9JWOJUEIj5cV64tOqXfm1swTsNB/t2+NT", 1799999000, None),
    (3, "enc:1:Yw3NKZGoIdVNI74ipnfjbq8Kcf2U22Chgd3p7Z2ca9Rh9MsdW3UA64uUbwrYGot52GvNOF6+YMMwK7ZvH5+M", 1799999001, 1799999001),
]


def lines():
    return made("rows_notices")


def steps(rig, rng, count):
    from server import notify
    db, server, outcomes, went = rig.db, [SERVERS[0]], [], []

    class Topics:
        """In place of notify's secrets: each topic's letters are the next number"""
        n = 0

        def token_urlsafe(self, _):
            self.n += 1
            return f"made-up-{self.n:016}"

    topics = notify.secrets = Topics()
    upcoming = lambda n=1: [f"{notify.TOPIC_PREFIX}made-up-{topics.n + i:016}" for i in range(1, n + 1)]   # noqa: E731

    def send(db, kind, uid, name=None, p=None, med=None):
        went.append([kind, uid, name])
        if not outcomes.pop(0):
            raise notify.SendError("It didn't go through.")

    notify.url, notify.send = lambda: server[0], send
    notify._still_due, notify._refill_med = (lambda db, r: True), (lambda db, r: "Made-up")

    def changed(run):
        before = db.total_changes
        run()
        return db.total_changes - before

    def choose(uid, pid, kind, on):
        try:
            return notify.choose(db, uid, pid, kind, on)
        except ValueError:
            return "needs"

    def people(pid, kind):
        since = {r[0]: r[1] for r in db.execute(notify._WANTED.format(what="o.user_id, o.created"), (pid, kind))}   # (due_doses)
        return [[uid, since[uid]] for uid in notify.wanting(db, pid, kind)]

    def first(pid, kind):   # (_zone)
        r = db.execute(notify._WANTED.format(what="o.user_id") + " ORDER BY o.created LIMIT 1", (pid, kind)).fetchone()
        return r and r[0]

    def look(goes):
        outcomes[:], went[:] = goes, []
        return [notify.run_queued(db, rig.now), list(went)]

    def results(pid, iid, besides):
        before = db.execute("SELECT COUNT(*) FROM notify_sent").fetchone()[0]
        notify.new_results(db, pid, iid, besides)
        return db.execute("SELECT COUNT(*) FROM notify_sent").fetchone()[0] - before

    rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'w', 'x', 0), (4, 'x', 'x', 0)")
    rig.sql("INSERT INTO profiles(id, name, created) VALUES(3, 'B', 0), (4, 'Éa', 0)")
    for uid, pid in ((1, 1), (2, 1), (3, 1), (4, 1), (1, 2), (3, 2), (1, 3), (1, 4)):
        rig.sql(f"INSERT INTO memberships(user_id, profile_id, role) VALUES({uid}, {pid}, 'viewer')")
    rig.raw("notify_topics", rig.stored("notify_topics")[0], RUST_TOPICS)
    for uid in (1, 3):
        rig.step("topic.get", [uid], lambda uid=uid: notify.topic(db, uid, make=False))
    imports = 0

    def turn():
        nonlocal imports
        rig.now += rng.choice([0, 1] if (drawn := rng.random()) < .7 else [60, 299, 300, 600, 601, 3600] if drawn < .97 else [DAY, 7 * DAY, 62 * DAY])
        pid, uid, kind, what = rng.choice([1, 1, 1, 2, 3, 4]), rng.choice([1, 2, 3, 4]), rng.choice(ALL), rng.randrange(36)
        day = datetime.date(2027, 1, 15 + rng.randrange(3)).isoformat()
        hm = rng.choice(["08:00", "20:30"])
        old = f"doses:{pid}:{day}:{hm}:{uid}"
        key = rng.choice([old, f"doses:{pid}:{rig.now // 600}:{uid}", f"refills:{pid}:{rng.randrange(3):016x}:{day}:{uid}"])
        had = [r[0] for r in db.execute("SELECT key FROM notify_sent WHERE key NOT LIKE 'many%' ORDER BY id DESC LIMIT 12")]
        if had and rng.random() < .3:
            key = rng.choice(had)
        if what == 0:
            rig.step("topic.get", [uid], lambda: notify.topic(db, uid, make=False))
        elif what == 1:
            rig.step("topic.put", [rig.now, uid, upcoming()[0], None], lambda: notify.new_topic(db, uid) and None)
        elif what == 2:
            rig.step("topic.renew", [rig.now, uid, upcoming()[0]], lambda: notify.renew(db, uid))
        elif what == 3:
            rig.step("topic.renewed", [uid], lambda: notify.renewed(db, uid))
        elif what == 4:
            rig.step("topic.seen", [uid], lambda: changed(lambda: notify.seen(db, uid)) > 0)
        elif what == 5 and server[0] and rng.random() < .4:
            notify._follow(db)
            other = next(s for s in SERVERS if s and s != server[0])
            n = rig.step("topic.count", [], lambda: notify.topics_made_new(db, other))
            server[0] = other
            rig.step("topic.all_new", [rig.now, upcoming(n)], lambda: notify._follow(db))
        elif what < 12:
            rig.step("want.on", [rig.now, uid, pid, kind, upcoming()[0]], lambda: choose(uid, pid, kind, True))
        elif what < 14:
            rig.step("want.off", [uid, pid, kind], lambda: choose(uid, pid, kind, False))
        elif what < 16:
            rig.step("want.people", [pid, kind], lambda: people(pid, kind))
        elif what == 16:
            rig.step("want.first", [pid, kind], lambda: first(pid, kind))
        elif what == 17:
            rig.step("want.wants", [uid, pid, kind], lambda: notify.wants(db, uid, pid, kind))
        elif what < 20:
            rig.step("want.choices", [uid], lambda: notify.choices(db, uid))
        elif what == 20:
            rig.step("want.profiles", [kind], lambda: [r[0] for r in db.execute(
                "SELECT DISTINCT profile_id FROM notify_optins WHERE kind=?", (kind,))])   # (due_doses, due_refills)
            rig.step("want.count", [], lambda: db.execute("SELECT COUNT(DISTINCT user_id) FROM notify_optins").fetchone()[0])   # (routes_notify)
        elif what == 21:
            rig.step("want.drop_lost", [], lambda: notify.drop_without_access(db))
        elif what < 24:
            imports += rng.randrange(2)
            besides = rng.choice([[], [uid], [1, 3]])
            rig.step("sent.results", [rig.now, pid, imports, besides], lambda: results(pid, imports, besides))
        elif what < 28:
            rig.step("sent.make", [rig.now, key, uid, pid, key.split(":")[0]], lambda: notify._make(db, key, uid, pid, key.split(":")[0]))
        elif what == 28:
            drawn = db.execute("SELECT key FROM notify_sent WHERE state IN ('failed', 'dropped') ORDER BY id DESC LIMIT 5").fetchall()
            key, today = rng.choice([key, *(r[0] for r in drawn)]), rig.now - rng.choice([0, 60, 50000])
            rig.step("sent.again", [rig.now, key, today], lambda: notify._again(db, key, rig.now, today))
        elif what == 29:
            old = next((k for k in had if len(k.split(":")) == 6), old)
            _, pid, day, hm, uid = old.split(":", 3)[0:3] + [":".join(old.split(":")[3:5]), old.split(":")[5]]
            made_at = db.execute("SELECT created FROM notify_sent WHERE key=?", (old,)).fetchone()
            at = (made_at[0] if made_at else rig.now) + rng.choice([-1, 0, 1])
            rig.step("sent.made", [old, at], lambda: notify._made_before(db, pid, datetime.date.fromisoformat(day), hm, uid, at))
            rig.step("sent.made", [key, None], lambda: db.execute("SELECT 1 FROM notify_sent WHERE key=?", (key,)).fetchone() is not None)   # (due_doses)
        elif what < 34:
            goes = [rng.random() < .6 for _ in range(60)]
            if rng.random() < .04:   # a while without a server
                was, server[0] = server[0], ""
                rig.step("sent.look", [rig.now, False, []], lambda: look([]))
                server[0] = was
            else:
                rig.step("sent.look", [rig.now, True, goes], lambda: look(goes))
        elif what == 34:
            if rng.random() < .5:
                rig.sql(f"DELETE FROM memberships WHERE user_id={uid} AND profile_id={pid}")
            else:
                rig.sql(f"INSERT OR REPLACE INTO memberships(user_id, profile_id, role) VALUES({uid}, {pid}, 'viewer')")
        elif what == 35:
            rig.sql(f"UPDATE users SET disabled={int(rng.random() < .2)} WHERE id={uid}")

    for at in range(count):
        turn()
        if at % 30 == 29:
            for table in ("notify_topics", "notify_optins", "notify_sent"):
                rig.rows(table)
        if at == count // 3:   # more than one look sends
            rig.sql("UPDATE users SET disabled=0")
            for n in range(53):
                rig.step("sent.make", [rig.now, f"many:{n}", 1, 1, "results"], lambda n=n: notify._make(db, f"many:{n}", 1, 1, "results"))
            rig.step("sent.look", [rig.now, True, [True] * 60], lambda: look([True] * 60))
            rig.step("sent.look", [rig.now, True, [True] * 60], lambda: look([True] * 60))
        if at == count // 2:   # what 0.4.2 sealed, read from here on
            for table in ("notify_topics", "notify_optins", "notify_sent"):
                rig.raw(table, *rig.stored(table))
    for table in ("notify_topics", "notify_optins", "notify_sent"):
        rig.rows(table)
