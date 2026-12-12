"""The lab names a profile's records hold, for finding the same test under two names (server.manage lab-names).

Many sources name one test their own way ("Hemoglobin", "HGB", "Hgb Lvl"), so Labs can chart one test as several.
This lists, per profile, each name as its import gave it (labmap._reported: before a match), with its unit(s), its
LOINC code(s), how many results, the series Labs charts it as now (after lab-aliases.json, the importers' rules and
lab name matches, labmap.charted) and where that came from: "list" (lab-aliases.json: Sanguity's list of tests, by
the name or its LOINC code), "match" (a lab name match someone made, #23/#1097) or "name" (the name itself). Then
"Likely the same test": series charted apart that are probably one (the same LOINC code; the same name once case,
punctuation, filler words such as Blood, Serum, Plasma, Lvl, Level and Total and the abbreviations labmap.ABBREV and
lab-aliases.json know are evened out; or the same unit and a similar name), never two a qualifier tells apart (HDL
and LDL, labmap.told_apart). It groups, it doesn't decide: matching is done in the app. Then (#1336) "Not in
Sanguity's list": each name charted that lab-aliases.json doesn't know (no name, spelling or Sanguity's name of its
own) and the profile's user hasn't renamed (Settings → Names, labNicknames), with the name Labs shows it by (the tidy
rules' name, common.lab_names as the records' labNames have it, or "-" for the name as charted), its unit(s) and how
many results, most first: what lab-aliases.json could learn next. A watch's metrics and a visit's Vitals aren't labs,
so they aren't listed there.

Names, units, codes and counts only: never a value, a date, a source's name (a clinic's can say who someone is) or a
note. A profile is "Profile <id>", its name only with --names (a profile's name may be a person's). A name Labs shows
is worked out from the name as charted, before a source's name in it is "(a source)", and printed only if every
source's name the name as charted has is still found in it, as many times (the tidy rules can change a word of one,
"Lab:" to "Lab", and a shorter source's name inside it would still be found), and it differs from the name as charted
once masked: else "-". A name the user gave a lab is never printed, not even one that reads as the name as charted
(its letter case or punctuation changed), which leaves the lab listed with "-".

Read-only: the database is opened with SQLite's mode=ro, never migrated or written, nor the key file made, so it
runs with the app stopped or running (a reader takes no lock a WAL database's writer waits for). With no -wal file
beside the database (nothing has it open for writing right now; the app opens a connection per request, so a
running app that's idle has none either) it's opened immutable too, so SQLite makes no -wal or -shm file: one made by
another account (docker compose exec as root) could keep the app from opening its database. Immutable, SQLite
takes no lock and trusts the file not to change, so the run checks it didn't (its size and time, and whether a -wal
came): if it did, the run is done again once (plain mode=ro if a -wal is there now), and if it changed again it
stops and says to run it again.
"""
import collections, difflib, json, os, re, sqlite3, sys, urllib.parse

from . import config, crypto, db as dbm, labmap, records, security as sec, settings, units as units_mod
from .importers import common

FROM = {"list": "Sanguity's list", "match": "a lab name match", "name": "the name itself"}
HOW = ("To chart two names as one test: on Labs, open the one to move and choose Same test as…, or on the profile's "
       "page, Labs and ranges → Lab name matches → Add. Each match can be undone.")
USAGE = "Usage: python -m server.manage lab-names [--profile ID] [--names] [--json]"


def _state(path):
    """What tells whether the database changed during an immutable read: its size and time, and whether a -wal is there."""
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns, os.path.exists(path + "-wal")


def connect_readonly(path=None):
    """The database, read-only (mode=ro): nothing is written, migrated or made; immutable when nothing has it open
    for writing right now (no -wal file: not that the app is stopped), so not even a -wal or -shm file is made beside
    it. An immutable read takes no lock: check _state before and after (run does)."""
    path = path or config.DB_PATH
    if not os.path.isfile(path):
        sys.exit(f"No database at {path}.")
    still = "" if os.path.exists(path + "-wal") else "&immutable=1"
    db = sqlite3.connect(f"file:{urllib.parse.quote(os.path.abspath(path))}?mode=ro{still}", uri=True, timeout=10,
                         check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=10000")
    return db


def _open_secrets(db):
    """The key (never made here) and the pepper (for the lookups of matches; never made either)."""
    try:
        crypto.keyring.load()
    except crypto.KeyError_ as e:
        sys.exit(f"{e} The records can't be read without the key they were written with.")
    stored = dbm.meta_get(db, "pepper")
    if stored:
        import base64
        try:
            sec.set_pepper(base64.b64decode(crypto.dec(stored)))
        except crypto.KeyError_ as e:
            sys.exit(f"{e} The key file at {config.KEY_FILE} isn't the one this database was written with.")
    return bool(stored)


def _unit_text(u):
    return " ".join(str(u or "").split())


A_SOURCE = "(a source)"   # a source's name in a series' name, as printed ("Glucose, Blood (a source)")


def _dec(text):
    try:
        return json.loads(crypto.dec(text))
    except (ValueError, TypeError, crypto.KeyError_):
        return None


def _source_names(db, pid):
    """The names of profile pid's sources: its results' source (a clinic's or a lab's), its events' provider and its
    imports' own names, longest first. An importer names a known test reported in a second unit "<test> (<source>)"
    (common.resolve_name, carespace), so one can be in a series' name."""
    names = set()
    for (body,) in db.execute("SELECT body FROM results WHERE profile_id=?", (pid,)):
        b = _dec(body)
        if isinstance(b, list) and len(b) > 6 and isinstance(b[6], str):
            names.add(b[6])
    for (body,) in db.execute("SELECT body FROM events WHERE profile_id=?", (pid,)):
        b = _dec(body)
        if isinstance(b, dict) and isinstance(b.get("provider"), str):
            names.add(b["provider"])
    for (name,) in db.execute("SELECT name FROM imports WHERE profile_id=? AND name IS NOT NULL", (pid,)):
        try:
            names.add(crypto.dec(name))
        except (ValueError, TypeError, crypto.KeyError_):
            pass
    names = {" ".join(n.split()) for n in names if isinstance(n, str)}
    return sorted((n for n in names if len(n) >= 2), key=lambda n: (-len(n), n))


def _unsourced(name, sources, found=None):
    """name with each source's name in it (whole words, any case or spacing) printed as "(a source)". found (a
    Counter), when given, counts each source's name masked, by that name (#1336)."""
    for src in sources:
        pat = r"(?<!\w)" + r"\s+".join(map(re.escape, src.split())) + r"(?!\w)"
        name, a = re.subn(r"\(\s*" + pat + r"\s*\)", A_SOURCE, name, flags=re.I)
        name, b = re.subn(pat, A_SOURCE, name, flags=re.I)
        if found is not None and a + b:
            found[src] += a + b
    return name


def nicknames(db, pid):
    """(#1336) Profile pid's labNicknames (the names its user gave labs: Settings → Names) as the app has them, the
    profile's over the install's over the default; read with settings.stored on this read-only connection, never
    effective() or merged() (nothing else of the settings is needed). A scope whose settings can't be read (one sealed
    with another key) is passed over: the names it has aren't known here."""
    have = settings.SETTINGS["labNicknames"].default
    for scope in ("install", "profile"):
        try:
            v = settings.stored(db, scope, pid).get("labNicknames")
        except (crypto.KeyError_, ValueError, TypeError):
            continue
        if isinstance(v, dict):
            have = v
    return have


def pieces(db, pid, peppered=True, nick=None):
    """Profile pid's saved series, one each: {"reported", "charted", "unit", "loinc", "results", "from", "unlisted",
    "shown"}. A source's name in a series' name is "(a source)" here: never printed (a clinic's can say who someone
    is). (#1336) unlisted: lab-aliases.json doesn't know the name as charted, the user (nick: labNicknames) hasn't
    renamed it and it's a lab (not a watch's metric or a visit's Vitals); shown: the name Labs shows it by when that
    isn't the name as charted (common.display_name over common.lab_names of the profile's labs, as the records'
    labNames have it), sources masked as in charted, or None (as charted once masked, a name of the user's that reads
    as the name as charted: never printed, or a source's name in it the mask no longer finds)."""
    sources = _source_names(db, pid)
    counts = {r[0]: r[1] for r in db.execute("SELECT series_id, COUNT(*) FROM results WHERE profile_id=? GROUP BY series_id", (pid,))}
    series = labmap._series(db, pid)
    shown, refiled = labmap.charted(db, pid, series), labmap.refiled_as(db, pid)   # (#1695: as charted; refiled, a match's)
    # (#1336) the names Labs shows, worked out as records._lab_names does: from the series' names as charted (as the
    # records have them, before any spacing is evened out here), a watch's and a visit's Vitals left out
    as_charted = {sid: str(shown.get(sid, b["name"])) for sid, _, _, b in series}
    other = {as_charted[sid] for sid, _, _, b in series if b.get("watch") or b.get("panel") == "Vitals"}
    sanguity = common.lab_names([n for n in as_charted.values() if n not in other], reserved=other | records.watch_charts())
    found = {}
    if peppered:   # matches remembered for these names (the profile's own, else one for every profile)
        by_fmt = collections.defaultdict(dict)
        for sid, _, fmt, b in series:
            by_fmt[fmt][sid] = (labmap._reported(b), str(b.get("unit") or ""), labmap.series_loinc(b))
        for fmt, idents in by_fmt.items():
            found.update(labmap.remembered(db, pid, [fmt], idents, flagged=True))
    out = []
    for sid, _, _, b in series:
        reported = " ".join(labmap._reported(b).split())
        if not reported:
            continue
        charted = " ".join(str(shown.get(sid, b["name"])).split())
        code = labmap.series_loinc(b).split("|")[0]   # a key "loinc:2345-7|mmol/L": one code in several units (ccda)
        m = found.get(sid)
        if sid in refiled or (m and m["target"] and " ".join(m["target"].split()) == charted != reported):
            origin = "match"
        elif charted != reported or charted in common.lab_defs() or common.canonical_lab(reported, code) == charted:
            origin = "list"
        else:
            origin = "name"
        raw = as_charted[sid]
        unlisted = raw not in other and not common._known(raw) and not common.renamed(raw, nick, sanguity)   # (#1336)
        masked = collections.Counter()
        reported, charted = _unsourced(reported, sources), _unsourced(charted, sources, masked)
        said = None
        # (#1336) a name the user gave it, even one that reads as the name as charted (its letter case or punctuation
        # changed), is the user's own text: never printed, so "-". One that reads as Sanguity's name gets Sanguity's
        # name, as the records' labNames have it ("Protein (urine)" for "protein (URINE)"), not the user's text
        own = common._nickname(nick, raw)
        if unlisted and (own is None or common._loose(own) != common._loose(raw)):
            labs_name = " ".join(common.display_name(raw, {k: v for k, v in nick.items() if k != raw}, sanguity).split())
            if labs_name != " ".join(raw.split()):
                got = collections.Counter()
                said = _unsourced(labs_name, sources, got)
                if any(got[src] < n for src, n in masked.items()) or said == charted:
                    # a tidy rule changed a word of a source's name, so the mask no longer finds that source (a shorter
                    # one inside it may still be found: each source is counted, not the masks), or the name Labs shows
                    # differs only inside a source's name: not printed
                    said = None
        out.append({"reported": reported, "charted": charted, "unit": _unit_text(b.get("unit")), "loinc": code,
                    "results": counts.get(sid, 0) + (len(b["txt"]) if isinstance(b.get("txt"), list) else 0), "from": origin,
                    "unlisted": unlisted, "shown": said})
    return out


def _gather(parts, by, extra):
    """parts summed up by one of their fields: [{"name", "units", "loinc", "results", and extra's}], by name."""
    out = {}
    for x in parts:
        e = out.setdefault(x[by], {"name": x[by], "units": set(), "loinc": set(), "results": 0, **{k: set() for k in extra}})
        if x["unit"]:
            e["units"].add(x["unit"])
        if x["loinc"]:
            e["loinc"].add(x["loinc"])
        e["results"] += x["results"]
        for k, src in extra.items():
            e[k].add(x[src])
    return [{k: sorted(v, key=str.lower) if isinstance(v, set) else v for k, v in e.items()}
            for e in sorted(out.values(), key=lambda e: (e["name"].lower(), e["name"]))]


def profile_names(parts):
    """Each distinct name as reported: [{"name", "units", "loinc", "results", "charted_as", "from"}], by name."""
    return _gather(parts, "reported", {"charted_as": "charted", "from": "from"})


# ---------------------------------------------------------------- likely the same test

def evened(name):
    """A name for comparing: lab-aliases.json's name for it where it knows it, abbreviations spelled out, filler
    words (Blood, Serum, Plasma, Lvl, Level, ...) and Total left out, then lab-aliases.json's name again."""
    def strip(n):
        words = labmap.even(n).split()
        return " ".join(w for w in words if w != "total") or " ".join(words)
    name = " ".join(name.replace(A_SOURCE, " ").split()) or name   # "Glucose, Blood (a source)": Glucose, Blood
    k = strip(common.canonical_lab(name) or name)
    again = common.canonical_lab(k)
    return strip(again) if again else k


def _specimens(name):
    return labmap.specimens(name) - {"blood", "serum", "plasma"}   # what blood tests are done on: not another test


def _units_agree(a, b):
    canon = common.canonical_lab(a["name"]) or a["name"]
    return any(common.unit_for(canon, u) == common.unit_for(canon, v) for u in a["units"] or [""] for v in b["units"] or [""])


ROMAN = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii", "xiii"}
SIMILAR_NAME = "similar name, same unit"


def marks(name):
    """The words of a name that tell one test from another of a similar name: numbered ones (B12, T3, C4, 125), short
    ones (Ab, Ag, AM, PM, I, T) and Roman numerals (Factor V, VII, VIII)."""
    return {w for w in evened(name).split() if any(c.isdigit() for c in w) or len(w) <= 3 or w in ROMAN}


def _why(a, b):
    """Why series a and b are probably one test, or None."""
    shared = sorted(set(a["loinc"]) & set(b["loinc"]))
    if shared:
        return f"same LOINC code ({', '.join(shared)})"
    if a["loinc"] and b["loinc"]:   # two codes: two tests (a "direct LDL" isn't calculated LDL)
        return None
    if labmap.told_apart(a["name"], b["name"]) or _specimens(a["name"]) != _specimens(b["name"]):
        return None
    ka, kb = evened(a["name"]), evened(b["name"])
    if ka == kb:
        return "same name written another way"
    ca, cb = common.canonical_lab(a["name"]), common.canonical_lab(b["name"])
    if ca and cb and ca != cb:   # two tests lab-aliases.json knows apart (MCH, MCHC)
        return None
    if (marks(a["name"]) == marks(b["name"]) and _units_agree(a, b)
            and difflib.SequenceMatcher(None, ka, kb).ratio() >= labmap.SIMILAR):
        return SIMILAR_NAME
    return None


def likely_same(parts):
    """Groups of series (as charted) that are probably one test: [{"series": [{"name", "units", "loinc", "results",
    "reported"}], "why": [...], "units_differ"}], biggest first."""
    series = {s["name"]: s for s in _gather(parts, "charted", {"reported": "reported"})}
    order = sorted(series, key=str.lower)
    parent = {n: n for n in order}

    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    why, similar = collections.defaultdict(set), []
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            w = _why(series[a], series[b])
            if w == SIMILAR_NAME:   # a weak link: a pair of its own, never one that joins groups (Factor V, VII, VIII)
                similar.append((a, b))
            elif w:
                ra, rb = root(a), root(b)
                if ra != rb:
                    parent[rb] = ra
                why[(a, b)].add(w)
    groups = collections.defaultdict(list)
    for n in order:
        groups[root(n)].append(n)

    def group(members, reasons):
        canon = next((c for m in members if (c := common.canonical_lab(m, next(iter(series[m]["loinc"]), None)))), members[0])
        units = sorted({u for m in members for u in series[m]["units"]})
        differ = any(units_mod.exact_factor(canon, u, units[0]) != 1 for u in units[1:])   # one unit however written (unit_for)
        return {"series": [series[m] for m in sorted(members, key=lambda m: (-series[m]["results"], m.lower()))],
                "why": sorted(reasons), "units_differ": differ}

    out = [group(members, {w for (a, b), ws in why.items() if a in members for w in ws})
           for members in groups.values() if len(members) > 1]
    out += [group([a, b], {SIMILAR_NAME}) for a, b in similar if root(a) != root(b)]
    return sorted(out, key=lambda g: (-len(g["series"]), g["series"][0]["name"].lower()))


# ---------------------------------------------------------------- not in Sanguity's list (#1336)

def not_in_list(parts):
    """The names charted that lab-aliases.json doesn't know and the user hasn't renamed: [{"name" (as charted),
    "shown" (the name Labs shows it by, or None for the name as charted), "units", "results"}], most results first,
    then by name. Two names as charted printed alike (each with "(a source)") are one, said as charted unless both are
    shown by one name."""
    out = {}
    for x in parts:
        if not x["unlisted"]:
            continue
        e = out.setdefault(x["charted"], {"name": x["charted"], "shown": x["shown"], "units": set(), "results": 0})
        if e["shown"] != x["shown"]:
            e["shown"] = None
        if x["unit"]:
            e["units"].add(x["unit"])
        e["results"] += x["results"]
    return [{**e, "units": sorted(e["units"], key=str.lower)}
            for e in sorted(out.values(), key=lambda e: (-e["results"], e["name"].lower(), e["name"]))]


# ---------------------------------------------------------------- the command

def gather(db, pid=None, names=False):
    peppered = _open_secrets(db)
    if pid is not None and not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():
        sys.exit(f"No profile {pid}.")
    rows = db.execute("SELECT id, name FROM profiles" + (" WHERE id=?" if pid is not None else "") + " ORDER BY id",
                      (pid,) if pid is not None else ()).fetchall()
    out = []
    for p in rows:
        parts = pieces(db, p["id"], peppered, nicknames(db, p["id"]))
        out.append({"profile": p["id"], **({"name": p["name"]} if names else {}), "labs": profile_names(parts),
                    "likely_same": likely_same(parts), "not_in_list": not_in_list(parts)})
    return {"profiles": out, "how_to_match": HOW}


def _table(rows, heads):
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(heads)]
    line = lambda cells: "  ".join(c.ljust(w) for c, w in zip(cells, widths)).rstrip()   # noqa: E731
    return [line(heads)] + [line(r) for r in rows]


def text(report):
    out = ["Lab names in the records: names, units, LOINC codes and counts only (no values, dates, sources or notes).",
           "From: how it's charted as it is: Sanguity's list (lab-aliases.json), a lab name match someone made, or the name itself."]
    for p in report["profiles"]:
        out += ["", f"Profile {p['profile']}" + (f": {p['name']}" if "name" in p else "")]
        if not p["labs"]:
            out.append("  No lab results.")
            continue
        rows = [[e["name"], ", ".join(e["units"]) or "-", ", ".join(e["loinc"]) or "-", str(e["results"]),
                 ", ".join(e["charted_as"]), ", ".join(FROM[f] for f in e["from"])] for e in p["labs"]]
        out += ["  " + r for r in _table(rows, ["Name as reported", "Unit", "LOINC", "Results", "Charted as", "From"])]
        out += ["", "  Likely the same test (suggestions only: check each before matching)"]
        if not p["likely_same"]:
            out.append("    None found.")
        for i, g in enumerate(p["likely_same"], 1):
            out.append(f"    {i}. " + "; ".join(
                f"{s['name']} ({', '.join(s['units']) or 'no unit'}, {s['results']} result{'' if s['results'] == 1 else 's'}"
                + (f"; reported as {', '.join(r for r in s['reported'] if r != s['name'])}" if any(r != s['name'] for r in s['reported']) else "")
                + ")" for s in g["series"]))
            out.append("       why: " + "; ".join(g["why"]) + ("; the units differ, so check they're one test" if g["units_differ"] else ""))
        out += ["", "  Not in Sanguity's list (shown tidied or as recorded; most results first)"]   # (#1336)
        if not p["not_in_list"]:
            out.append("    None found.")
        else:
            rows = [[e["name"], e["shown"] or "-", ", ".join(e["units"]) or "-", str(e["results"])] for e in p["not_in_list"]]
            out += ["    " + r for r in _table(rows, ["Name as charted", "Shown as", "Unit", "Results"])]
    out += ["", report["how_to_match"]]
    return "\n".join(out)


def run(args):
    """python -m server.manage lab-names [--profile ID] [--names] [--json]"""
    pid, rest = None, list(args)
    if "--profile" in rest:
        i = rest.index("--profile")
        try:
            pid = int(rest[i + 1])
        except (IndexError, ValueError):
            sys.exit(USAGE)
        del rest[i:i + 2]
    if set(rest) - {"--json", "--names"}:
        sys.exit(USAGE)
    path = config.DB_PATH
    if not os.path.isfile(path):
        sys.exit(f"No database at {path}.")
    for _ in range(2):   # an immutable read the app wrote during is done again once (plain mode=ro if a -wal came)
        before = _state(path)
        db = connect_readonly(path)
        try:
            have = db.execute("PRAGMA user_version").fetchone()[0]
            if have != len(dbm.SCHEMA):
                sys.exit(f"This database is at schema version {have}, and this version of Sanguity reads {len(dbm.SCHEMA)}: "
                         "start the app once (it upgrades the database), or use the matching version.")
            report = gather(db, pid, "--names" in rest)
        finally:
            db.close()
        if before[2] or _state(path) == before:   # a -wal was there: plain mode=ro, which locks as any reader does
            break
    else:
        sys.exit("The app wrote to the database meanwhile: run lab-names again.")
    print(json.dumps(report, ensure_ascii=False, indent=2) if "--json" in rest else text(report))
