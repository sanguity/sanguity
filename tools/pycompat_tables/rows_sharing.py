"""rows_sharing: 0.4.2's share links and calendar feeds (server/share_links.py, server/calendar.py), one step after the
other on one database: accounts whose access is given, taken away and given back, links and feeds made, found, listed,
counted and ended. The steps are _rows.py's, and of a link or a feed those named below after what takes them."""
import json

from pycompat_tables import _rows
from pycompat_tables._rows import made

CRATE = "store"
STEPS = 900
DAY = 86400
TOKENS = [f"{i:02}-made-up-token-of-a-link" for i in range(24)]
SECTIONS = [["visits"], ["results", "visits"], ["conditions", "medications"]]
LABELS = ["", "For Dr. Example", "Zoë's second opinion 🩺", "a\tb \\ \" \u2028"]
TZS = [None, "", "Europe/Paris", "America/New_York", "UTC"]
# rows of these tables as the store crate wrote them, sealed by it: 0.4.2 opens them
RUST_LINKS = [
    (1, 1, 1, "u", "ca6872c99d5a46217176edac8a0fc8d92f63911e04e43c0ec88e7d1862c44556", "enc:1:Yw3NKbyHvUH3aWi0BUKrDMVjsBFdykpacrFXi1BhvY/1MbSy7xPbTy6JcJ8+CrfM2myX",
     "enc:1:Yw3NKdXq59C7Ora61/kgcMPHyjjPVTsNxCVP7YFb2Ck4T6Wmi31Px9aKS1ohgzj7yZoqS0/4REE8z7LaejBWVS+pjsckMQ"
     "OkSGpAXvlRJAfnVm7OCsjcvI5Ww/ZRRMbmUTTES1h3qTPzGtIiDVNVnBw=", 1799990000, 1800076400, None, None, 0, None, 1),
    (2, 1, 2, "v", "adc91df0f70d40a527c853a739844b733d1dd1e0840e08105bd1912b303586ac", None,
     "enc:1:Yw3NKfvHL2Am696OuqlgauTWD51mb2DqOe/x0MJAyEC1bS2h5lGGmZc0lab5c1ocQ276mJ5BY0eGpGkoNItHgKj74VkzR0"
     "ecb/j4xq7D/h0r0Y1uwjPmjyCgnGxXRMkFzuZRaqaP1T8vJdJLrE4xH/xNByRkjT8yB0vT9vY80mNkuSp/APLZdcb1mg==", 1799999000, 1800863000, None, None, 0, None, 0),
    (3, 2, 1, "u", "43b3d2f77de7ef93efb4dddb4164b7bb90ac8911e1fd43c476ea14040249bb9c", "enc:1:Yw3NKd0NMW39n6nkZaiiYABNwgGtGjV8rwDj+0RhuGbXkL87YQ==",
     "enc:1:Yw3NKdFZNCKCsRq6vvd4lGUZns4Lqly4qNH9Zrlm6ALwVCQyHDTM6t/3Fk44eimQ31dpTC0iHoTO3IPZXDaWYwXRx+zFq0"
     "nunMVJPNi7+NFCw528dZqhOPYcKMutcwXdzqTazNTDlmIrhNTG3qMxoUQ=", 1799999001, 1800002601, 1799999999, "v", 0, None, 0),
]


def lines():
    return made("rows_sharing")


def steps(rig, rng, count):
    from server import calendar, security, share_links as links
    db, asked = rig.db, []
    security.new_token = lambda: asked[-1]

    def with_token(token, run):
        asked.append(token)
        return run()

    def link(r):
        return None if r is None else {"id": r["id"], "profile": r["profile_id"], "maker": r["created_by"],
                                       "label": rig.crypto.dec(r["label"]) if r["label"] else "", "name": r["profile_name"],
                                       "scope": json.loads(rig.crypto.dec(r["scope"])), "internet": bool(r["internet"])}

    def find(token):
        """As the store finds it: one that was revoked or has expired ends nothing, where 0.4.2 ends what else of the
        profile's its maker may no longer have"""
        live = db.execute("SELECT 1 FROM share_links WHERE token_hash=? AND revoked IS NULL AND expires > ?",
                          (security.token_hash(token), rig.now)).fetchone()
        stop = links.stop_unowned
        if not live:
            links.stop_unowned = lambda *of: 0
        try:
            return link(links.find(db, token))
        finally:
            links.stop_unowned = stop

    def make_link(pid, uid, name, token, label, scope, hours, internet):
        """The link's number, or "full" with nothing of the refused one kept"""
        db.execute("SAVEPOINT made")
        try:
            return with_token(token, lambda: links.create(db, pid, {"id": uid, "username": name}, label, scope, hours, internet))[1]
        except links.LinkError:
            db.execute("ROLLBACK TO made")
            return "full"

    def viewed(pid, lid, again):
        r = db.execute("SELECT * FROM share_links WHERE id=? AND profile_id=?", (lid, pid)).fetchone()
        if r is None:
            return False
        links.viewed(db, r, "192.0.2.1", "results" if again else None)
        return True

    def found(r):
        return None if r is None else {**calendar._row(r), "user_id": r["user_id"], "name": r["profile_name"]}

    def fetched(pid, fid):
        r = db.execute("SELECT * FROM calendar_feeds WHERE id=? AND profile_id=?", (fid, pid)).fetchone()
        before = db.total_changes
        if r is not None:
            calendar.fetched(db, r)
        return db.total_changes != before

    def owner(pid, fid):   # (routes_calendar.revoke_any)
        r = db.execute("SELECT user_id FROM calendar_feeds WHERE id=? AND profile_id=?", (fid, pid)).fetchone()
        return r and r["user_id"]

    rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'Wé', 'x', 0), (4, 'x', 'x', 0)")
    for uid, pid, role in ((1, 1, "owner"), (2, 1, "owner"), (3, 1, "viewer"), (4, 1, "editor"), (1, 2, "owner"), (3, 2, "owner")):
        rig.sql(f"INSERT INTO memberships(user_id, profile_id, role) VALUES({uid}, {pid}, '{role}')")
    rig.raw("share_links", rig.stored("share_links")[0], RUST_LINKS)
    for pid in (1, 2):
        rig.step("link.list", [rig.now, pid], lambda pid=pid: links.listing(db, pid, 1))
    people, gone = [1, 2, 3, 4], 5

    def one_of(table):
        """(its profile, its token, its number) of a row of the table, mostly; else drawn"""
        rows = db.execute(f"SELECT profile_id, token_hash, id FROM {table} ORDER BY id").fetchall()
        if not rows or rng.random() < .15:
            return rng.choice([1, 2, 3]), rng.choice(TOKENS), rng.randrange(1, 60)
        r = rng.choice(rows[-8:])
        return r[0], next(t for t in TOKENS if security.token_hash(t) == r[1]), r[2]

    def turn():
        nonlocal gone
        rig.now += rng.choice([0, 1] if (drawn := rng.random()) < .8 else [20, 59, 60, 61, 3600] if drawn < .985 else [9 * DAY, 31 * DAY])
        pid, uid, new = rng.choice([1, 1, 1, 2, 3]), rng.choice(people), rng.choice(TOKENS)
        owners = [r[0] for r in db.execute("SELECT user_id FROM memberships WHERE profile_id=? AND role='owner' ORDER BY 1", (pid,))]
        members = [r[0] for r in db.execute("SELECT user_id FROM memberships WHERE profile_id=? ORDER BY 1", (pid,))]
        what = rng.randrange(31)
        if what < 5:
            scope = {"sections": rng.choice(SECTIONS), "labs": [], "from": rng.choice([None, "2026-01-02"]), "to": None}
            if rng.random() < .3:
                scope["seenAs"] = "Robin Éxample"
            args = [pid, rng.choice(owners or [uid]), "name then", new, rng.choice(LABELS), scope, rng.choice([1, 24, 24 * 20]), rng.random() < .3]
            rig.step("link.make", [rig.now, *args], lambda: make_link(*args))
        elif what < 7:
            rig.step("link.list", [rig.now, pid], lambda: links.listing(db, pid, uid))
        elif what == 7:
            pid, _, lid = one_of("share_links")
            rig.step("link.get", [rig.now, pid, lid], lambda: links.get(db, pid, lid))
        elif what == 8:
            rig.step("link.working", [rig.now, pid], lambda: links.working(db, pid))
        elif what < 12:
            token = one_of("share_links")[1]
            rig.step("link.find", [rig.now, token], lambda: find(token))
        elif what == 12:
            (pid, _, lid), again = one_of("share_links"), rng.random() < .3
            rig.step("link.viewed", [rig.now, pid, lid, again], lambda: viewed(pid, lid, again))
        elif what == 13:
            pid, _, lid = one_of("share_links")
            rig.step("link.revoke", [rig.now, pid, lid, "who"], lambda: links.revoke(db, pid, lid, {"username": "who"}))
        elif what == 14:
            of = rng.choice([None, pid])
            rig.step("link.stop", [rig.now, of], lambda: links.stop_unowned(db, of))
        elif what < 18:
            uid = rng.choice(members or [uid])
            given = [rng.choice(calendar.DETAILS), rng.random() < .5, rng.random() < .5, rng.choice(TZS), rng.random() < .3]
            rig.step("feed.make", [rig.now, pid, uid, new, *given], lambda: bool(with_token(
                new, lambda: calendar.create(db, pid, uid, given[0], given[1], given[3], given[2], given[4]))))
        elif what == 18:
            uid = rng.choice(members or [uid])
            net = rng.choice([None, True, False])
            rig.step("feed.rotate", [rig.now, pid, uid, new, net],
                     lambda: with_token(new, lambda: calendar.rotate(db, pid, uid, net)) is not None)
        elif what == 19:
            uid = rng.choice(members or [uid])
            maybe = lambda *of: rng.choice([None, None, *of])   # noqa: E731
            given = [maybe(*calendar.DETAILS), maybe(True, False), maybe(True, False), maybe("", "Asia/Tokyo"), maybe(True, False)]
            rig.step("feed.change", [pid, uid, *given],
                     lambda: calendar.change(db, pid, uid, given[0], given[1], given[3], given[2], given[4]))
        elif what == 20:
            uid = rng.choice(members or [uid])
            rig.step("feed.mine", [pid, uid], lambda: calendar.mine(db, pid, uid))
        elif what == 21:
            rig.step("feed.list", [pid], lambda: calendar.everyone(db, pid))
        elif what < 25:
            pid, token, _ = one_of("calendar_feeds")
            rig.step("feed.find", [pid, token], lambda: found(calendar.find(db, pid, token)))
        elif what == 25:
            which, (_, _, fid) = rng.randrange(6), one_of("calendar_feeds")
            if which == 0:
                rig.step("feed.remove", [pid, fid], lambda: calendar.revoke(db, pid, feed_id=fid))
            elif which == 1:
                rig.step("feed.remove_own", [pid, uid], lambda: calendar.revoke(db, pid, uid=uid) is not None)
            elif which == 2:
                rig.step("feed.drop_of", [uid], lambda: calendar.drop_for(db, uid))
            elif which == 3:
                rig.step("feed.drop_lost", [], lambda: calendar.drop_without_access(db))
            elif which == 4:
                rig.step("feed.owner", [pid, fid], lambda: owner(pid, fid))
            else:
                rig.step("feed.count", [uid], lambda: calendar.count_for(db, uid))
        elif what == 26:
            pid, _, fid = one_of("calendar_feeds")
            rig.step("feed.fetched", [rig.now, pid, fid], lambda: fetched(pid, fid))
        elif what == 27:   # access taken away, or given
            if rng.random() < .5:
                rig.sql(f"DELETE FROM memberships WHERE user_id={uid} AND profile_id={pid}")
            elif pid < 3:
                rig.sql(f"INSERT OR REPLACE INTO memberships(user_id, profile_id, role) VALUES({uid}, {pid}, "
                        f"'{rng.choice(['owner', 'owner', 'owner', 'editor', 'viewer'])}')")
        elif what == 28:
            rig.sql(f"UPDATE users SET disabled={int(rng.random() < .25)} WHERE id={uid}")
            if rng.random() < .5:   # (accounts.end_lost_access)
                rig.step("link.stop", [rig.now, None], lambda: links.stop_unowned(db, None))
                rig.step("feed.drop_lost", [], lambda: calendar.drop_without_access(db))
        elif what == 29 and rng.random() < .15:   # an account removed, and another made
            rig.sql(f"DELETE FROM users WHERE id={uid}")
            people.remove(uid)
            rig.sql(f"INSERT INTO users(id, username, pw_hash, created) VALUES({gone}, 'n{gone}', 'x', 0)")
            people.append(gone)
            gone += 1
            rig.sql(f"INSERT INTO memberships(user_id, profile_id, role) VALUES({people[-1]}, 1, 'owner')")

    for at in range(count):
        turn()
        if at % 30 == 29:
            rig.rows("share_links")
            rig.rows("calendar_feeds")
        if at == count // 2:   # what 0.4.2 sealed, read from here on
            rig.raw("share_links", *rig.stored("share_links"))
            rig.raw("calendar_feeds", *rig.stored("calendar_feeds"))
    # more links than a profile may have open at once
    rig.sql("INSERT INTO users(id, username, pw_hash, created) VALUES(900, 'many', 'x', 0)")
    rig.sql("INSERT INTO memberships(user_id, profile_id, role) VALUES(900, 2, 'owner')")
    for n in range(links.MAX_ACTIVE + 2):
        args = [2, 900, "many", f"many-{n:02}-made-up-token-of-a-link", "", {"sections": SECTIONS[0], "labs": [], "from": None, "to": None}, 24, False]
        rig.step("link.make", [rig.now, *args], lambda: make_link(*args))
    rig.rows("share_links")
    rig.rows("calendar_feeds")
