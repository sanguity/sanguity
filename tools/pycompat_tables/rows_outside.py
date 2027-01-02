"""rows_outside: 0.4.2's contacts with other computers (server/outside.py) and the lines about them in the activity log,
one step after the other on one database: contacts noted, listed for an admin and for a member, and cleared as
routes_outside.clear_log clears them; and the accounts whose codes stopped (alerts.codes_stopped), by the newest line of
each. No host is contacted. The steps are _rows.py's, and those named below after what takes them."""
from pycompat_tables import _rows
from pycompat_tables._rows import made

CRATE = "store"
STEPS = 500
HOSTS = ["one.example.test", "two.example.test:8443", "[2001:db8::1]", "xn--bcher-kva.example.test"]
# contacts as the store crate wrote them, their hosts sealed by it: 0.4.2 opens them
RUST_CONTACTS = [
    (1, 1, "SMART Health Link", "enc:1:Yw3NKWMeYgNCq5+mmMoFfonIoyfy/1tJpawzwcHv+F583bkcfm/848g3jfhs1IUx", 1799990000, 1799990500, 2),
    (2, None, "Notification server", "enc:1:Yw3NKS6pZigth22IebQ5tjSt1cWpc/u4oP74Q7zjAvzHTq/4abgXwgovP60vO5UaskKXkdE=", 1799990501, 1799990501, 1),
]


def lines():
    return made("rows_outside")


def steps(rig, rng, count):
    from server import activity, alerts, outside
    db = rig.db
    purposes = [outside.LINK, outside.DIRECTORY, outside.SOURCE + "sync", "Notification server"]
    systems = [activity.SCHEDULED_SYNC, activity.NOTIFICATIONS]

    def who(name):
        return {"id": {"u": 1, "v": 2}[name], "username": name} if name in "uv" else None

    def note(pid, host, purpose, name, ip):
        outside.record(db, pid, host, purpose, who(name), ip, None if who(name) else name)

    def view(admin, pids):
        seen = outside._contacts(db, {pid: "" for pid in pids}, admin)
        return [[c["profile"], c["purpose"], c["host"], c["first"], c["last"], c["count"]] for c in seen]

    def clear(name, ip):   # (routes_outside.clear_log: with nothing there it returns before it writes a thing)
        there = db.execute("SELECT (SELECT COUNT(*) FROM activity WHERE action=?) + (SELECT COUNT(*) FROM outside_contacts)",
                           (outside.ACTION,)).fetchone()[0]
        if not there:
            return [0, []]
        per = outside.clear(db)
        gone = sum(per.values())
        activity.log(db, "outside.cleared", who(name), None, {"contacts": gone}, ip)
        for pid, k in sorted((p, k) for p, k in per.items() if p is not None):
            activity.log(db, "outside.cleared", who(name), pid, {"contacts": k})
        return [gone, sorted([p, k] for p, k in per.items() if p is not None)]

    rig.sql("INSERT INTO profiles(id, name, created) VALUES(3, 'c', 0)")
    rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'W', 'x', 0), (4, 'Á', 'x', 0), (5, 'a', 'x', 0)")
    rig.raw("outside_contacts", rig.stored("outside_contacts")[0], RUST_CONTACTS)
    rig.step("contact.list", [True, [1, 2, 3]], lambda: view(True, [1, 2, 3]))

    def turn():
        rig.now += rng.choice([0, 1] if (drawn := rng.random()) < .6 else [60, 3600] if drawn < .98 else [90000, 400 * 86400])
        what, pid, uid = rng.randrange(20), rng.choice([None, 1, 1, 2, 3]), rng.randrange(1, 6)
        name, ip = rng.choice(["u", "v", *systems]), rng.choice([None, "192.0.2.7"])
        if what < 11:
            of = [pid, rng.choice(HOSTS), rng.choice(purposes), name, ip]
            rig.step("contact.note", [rig.now, *of], lambda: note(*of))
        elif what < 14:
            pids = sorted(rng.sample([1, 2, 3], rng.randrange(4)))
            admin = rng.random() < .4
            rig.step("contact.list", [admin, [1, 2, 3] if admin else pids], lambda: view(admin, [1, 2, 3] if admin else pids))
        elif what == 14:
            rig.step("contact.count", [], lambda: db.execute("SELECT COUNT(*) FROM outside_contacts").fetchone()[0])   # (clear_log)
        elif what == 15 and rng.random() < .5:
            name = rng.choice("uv")
            rig.step("contact.clear", [rig.now, name, ip], lambda: clear(name, ip))
        elif what < 18:
            rig.sql(f"UPDATE users SET totp_secret={rng.choice(['NULL', repr('enc:1:made'), repr('enc:1:made')])}, "
                    f"totp_fails={rng.choice([0, 99, 100, 100, 101])} WHERE id={uid}")
            if rng.random() < .6:
                at, of = rig.now - rng.choice([0, 0, 500]), rng.choice(["2fa.stopped", "2fa.stopped", "2fa.off"])

                def line():
                    now, rig.now = rig.now, at
                    try:
                        activity.log(db, of, {"id": uid, "username": "then"}, detail={"wrong": 100}, ip=ip)
                    finally:
                        rig.now = now
                rig.step("log", [at, of, uid, ip], line)
        else:
            rig.step("stopped", [], lambda: alerts.codes_stopped(db))

    for at in range(count):
        turn()
        if at % 50 == 49:
            rig.rows("outside_contacts")
            rig.rows("activity")
        if at == count // 2:   # what 0.4.2 sealed, read from here on
            rig.raw("outside_contacts", *rig.stored("outside_contacts"))
            rig.raw("activity", *rig.stored("activity"))
    rig.rows("outside_contacts")
    rig.rows("activity")
