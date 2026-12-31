"""What a share link shows (share_links.build): made-up links of the owner's with every section ticked, with and
without Insurance cards, each long section in full, one with a date range and one limited to chosen labs; and each link the profile keeps.
Nothing where there are neither records nor insurance cards. The links made here are never stored."""
import json

NAME = "share"


def record(run):
    from server import crypto, db as dbm, insurance, main, records, share_links   # noqa: F401  (main: the sections)
    db, pid, uid = run.db, run.pid, run.uid
    if not (records.served(db, pid) or insurance.listing(db, pid)):
        return None
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    everything = list(share_links.SECTION_IDS)

    def link(sections, start=None, end=None, labs=()):
        _, scope = share_links.clean("Made-up link", sections, list(labs), start, end, 24, None, name)
        scope = {**scope, share_links.LABS_AS: share_links.TICKED}   # as create() keeps it
        return {"scope": crypto.enc(json.dumps(scope)), "profile_id": pid, "created_by": uid, "profile_name": name,
                "expires": dbm.now() + 86400}
    whole = link(everything)
    made = {"whole": share_links.build(db, whole),
            "without insurance": share_links.build(db, link([s for s in everything if s != "insurance"])),
            **{s: share_links.build(db, whole, section=s) for s in share_links.LONG if share_links.shows(whole, s)},
            "ranged": share_links.build(db, link(everything, "2026-01-01", "2026-10-31")),
            "chosen labs": share_links.build(db, link(everything, labs=["Glucose", "Made-up test 1"]))}
    kept = db.execute("SELECT l.*, p.name AS profile_name FROM share_links l JOIN profiles p ON p.id = l.profile_id "
                      "WHERE l.profile_id=? ORDER BY l.id", (pid,)).fetchall()
    return {"made": made, "kept": [share_links.build(db, r) for r in kept]}


def sections(value):
    """A large one by each section of each link, so that a difference is named."""
    out = {f"made {k}: {s}": part for k, built in value["made"].items() for s, part in built.items()}
    out.update({f"kept {n}": built for n, built in enumerate(value["kept"])})
    return out
