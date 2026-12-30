"""An old install, packed: a released tag's own server code run on its own demo data, cut to what a test of the
format needs, with a few made-up rows of its own, then a backup made with it, and all of it written into one archive
with the key that opens it (tests/fixtures/old-installs/, its README says what is in one).

  python3 -I -B tools/recorder/old_installs.py --tag v0.3.0 --out tests/fixtures/old-installs/0.3.0.tar.gz

The tag's code is taken with git archive into a temporary folder and run in a process of its own, its environment only
what it needs, with network calls refused. It needs today's packages and httpx (requirements-dev.txt). The archives
aren't repeatable (a new key, the day's demo): they are made once and kept."""
import argparse, gzip, hashlib, io, json, os, platform, re, shutil, subprocess, sys, tarfile, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TAG = re.compile(r"v\d+\.\d+\.\d+")
# the demo's account: made up, its password random and never kept
USER = "fictional"
# the data folder an install stores in its rows, as a Docker install has it, whatever folder made this one
DATA_AS = "/data"


def _environment(work):
    """All the old code's process sees: its folders under work, no name, address or setting of this machine."""
    pack, other = os.path.join(work, "pack"), os.path.join(work, "other")
    # TMPDIR: a server starting anywhere on the machine sweeps /tmp/sanguity-upload-*, an upload being read among them
    return {"PATH": "/usr/bin:/bin", "HOME": other, "TMPDIR": os.path.join(other, "tmp"), "TZ": "UTC", "LC_ALL": "C.UTF-8",
            "SANGUITY_DATA": os.path.join(pack, "data"), "SANGUITY_KEY_FILE": os.path.join(pack, "key"),
            "SANGUITY_BACKUPS": os.path.join(pack, "backup"), "SANGUITY_RECORDS": os.path.join(other, "records"),
            "SANGUITY_LEGACY_WWW": os.path.join(other, "www"),
            "SANGUITY_WATCH_FILE": os.path.join(other, "watch", "public", "daily.json"),
            "SANGUITY_WATCH_KEYS": os.path.join(other, "watch", "keys", "receiver-secrets.json"),
            "SANGUITY_WATCH_STORE": os.path.join(other, "watch")}


def _offline(event, args):
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname"):
        raise RuntimeError(f"no network here: {event}")


def counts(data):
    """How many entries each list and object of the assembled records holds."""
    return {k: len(v) for k, v in data.items() if isinstance(v, (list, dict))}


def _move_paths(db, crypto, folder):
    """The rows that keep a whole path under folder (the documents' files, a profile's watch summary), written as
    under DATA_AS: no path of the machine that made this stays in it."""
    for r in db.execute("SELECT id, path FROM documents").fetchall():
        path = crypto.dec(r[1])
        if path.startswith(folder + os.sep):
            db.execute("UPDATE documents SET path=? WHERE id=?", (crypto.enc(DATA_AS + path[len(folder):]), r[0]))
    for r in db.execute("SELECT id, watch_file FROM profiles WHERE watch_file IS NOT NULL").fetchall():
        if r[1].startswith(folder + os.sep):
            db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (DATA_AS + r[1][len(folder):], r[0]))


def _ends(rows, n):
    """The first and the last n of a list, in order (all of a short one)."""
    return rows if len(rows) <= 2 * n else rows[:n] + rows[-n:]


def _event_key(e):
    """The key the demo's links and appeals name an event by (demo/generate.py's content_key)."""
    fields = (e["k"], str(e["t"])[:16], e["title"])
    return "build:h:" + hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode("utf-8")).hexdigest()[:16]


def cut_records(data, profile=""):
    """The demo's data.json cut to what a test of the format needs: every part and every kind of entry stays, the long
    lists keep their ends, and every event something else names (a link, an appeal, a follow-up, a visit's prep, a
    document's own) stays with its detail and cost."""
    events, details = data["events"], data.get("details") or {}
    said = json.dumps({k: v for k, v in data.items() if k not in ("events", "details", "costs")}) + profile
    days = {about["t"][:10] for x in data.get("followups") or [] if (about := x.get("about"))}
    days |= {x["visit"]["t"][:10] for x in data.get("prep") or [] if x.get("visit")}
    kinds = {}
    for e in events:
        kinds.setdefault(e["k"], []).append(e["id"])
    keep = {i for ids in kinds.values() for i in _ends(ids, 2)}
    for e in events:
        detail = details.get(str(e["id"])) or {}
        if (_event_key(e) in said or str(e["t"])[:10] in days or detail.get("type") == "file"
                or detail.get("status") == "PROVIDER_DENIED"):
            keep.add(e["id"])
    data["events"] = [e for e in events if e["id"] in keep]
    data["details"] = {k: v for k, v in details.items() if int(k) in keep}
    if "costs" in data:
        ends = {c["id"] for c in _ends(data["costs"], 3)}
        data["costs"] = [c for c in data["costs"] if c["id"] in keep or c["id"] in ends]
    for series in data.get("labs") or []:
        points = series.get("pts") or []
        flagged = [p for p in points if p[4]][-1:]   # the newest out of range, which a visit's prep can name
        series["pts"] = [p for p in points if p in _ends(points, 2) or p in flagged]
        series["txt"] = _ends(series.get("txt") or [], 2)
        if "n" in series:
            series["n"] = len(series["pts"]) + len(series["txt"])
    paid = data.get("outOfPocket") or {}
    for k, v in paid.items():
        if isinstance(v, list):
            paid[k] = _ends(v, 4)
    if "doses" in data:
        data["doses"] = data["doses"][-12:]


def cut_watch(watch):
    """The demo's watch summary cut to its last two weeks of each measure and a few of each kind of reading."""
    for metric in watch["metrics"]:
        pts = metric["pts"]
        metric["pts"] = dict(list(pts.items())[-14:]) if isinstance(pts, dict) else pts[-14:]
    for k in ("exercise", "bp_readings", "temp_readings"):
        if k in watch:
            watch[k] = watch[k][-4:]


def _cut(out, crypto):
    """The generator's output in out, cut, before the old code loads it."""
    def rewrite(name, cut, *more):
        path = os.path.join(out, *name)
        value = json.loads(crypto.read_file(path))
        cut(value, *more)
        crypto.write_file(path, json.dumps(value).encode())
    profile = os.path.join(out, "demo-profile.json")
    rewrite(("data.json",), cut_records, crypto.read_file(profile).decode() if os.path.isfile(profile) else "")
    rewrite(("watch", "daily.json"), cut_watch)


# what the second made-up account signs in with, to have a session and two-factor sign-in of its own
SECOND, PASSPHRASE = "fictional-two", "made up words for a throwaway test"
RENAMED = "Made-up renamed visit"
LABS_CSV = b"date,test,value,unit,range\n2025-01-02,Made-up Test A,1.5,mg/dL,1-2\n2025-01-02,Made-up Test B,7,U/L,5-9\n"


def _use(db, pid, uid):
    """Rows the demo doesn't write, made by the release's own functions, so that a later schema step which moves or
    rebuilds a table has something in it to lose. All of it plainly made up."""
    from server import accounts, activity, backup_jobs, config, db as dbm, edits, jobs, labmap, main, records
    from server import share_links, summary, twofactor, uploads
    from fastapi.testclient import TestClient

    who = {"id": uid, "username": USER}
    visits = [e["id"] for e in records.assemble(db, pid)["events"] if e["k"] == "visit"]
    with dbm.transaction(db):
        edits.add(db, pid, uid, "rename", visits[0], title=RENAMED)
        edits.add(db, pid, uid, "hide", visits[1])
        edits.add(db, pid, uid, "merge", visits[2], other_id=visits[3])
        if hasattr(summary, "save_questions"):   # (before the visit prep took the drafts over)
            summary.save_questions(db, pid, uid, "Is this a made-up question?\nAnd is this another?")
        # a change to cycle tracking, under the name the release logged it by (schema step 62 renames "cycle")
        if db.execute("PRAGMA user_version").fetchone()[0] < 62:
            activity.log(db, "cycle", who, pid, {"change": "on"})
        test = labmap.tests(db, pid)[0]["name"]   # one of the demo's own
        labmap.set_matches(db, pid, [("csv_labs", "Made-up Test A", "mg/dL", "")], test, who)
        label, scope = share_links.clean("Made-up link", ["visits", "results"], [], None, None, 24)
        share_links.create(db, pid, who, label, scope, 24)

    def upload(name, body, finish=True):
        up = uploads.create(db, pid, uid)
        uploads.add_file(db, pid, up, name, io.BytesIO(body))
        if finish:
            uploads.finish(db, pid, up)
        return up

    upload("made-up-notes.txt", b"A made-up note, still being sent.\n", finish=False)
    for name, body in (("made-up-labs.csv", LABS_CSV), ("made-up-nothing.txt", b"Nothing an importer reads.\n")):
        jobs.run(jobs.submit(db, pid, upload(name, body), uid))   # one waits in review, one fails
    states = [r[0] for r in db.execute("SELECT state FROM jobs ORDER BY id")]
    if states != ["preview", "failed"]:
        raise SystemExit(f"The made-up imports ended {states}, not one waiting in review and one failed.")

    backup_jobs.submit(db, "backup", who)   # the page's Back up now; its file is not the one packed
    backup_jobs.run_queued()
    for n in os.listdir(config.BACKUP_DIR):
        os.remove(os.path.join(config.BACKUP_DIR, n))

    accounts.create(db, SECOND, password=PASSPHRASE)
    client, headers = TestClient(main.app, base_url="http://testserver"), {"X-Sanguity": "1"}

    def post(path, body):
        r = client.post(path, json=body, headers=headers)
        if r.status_code != 200:
            raise SystemExit(f"{path} answered {r.status_code}: {r.text[:200]}")
        return r.json()

    post("/api/login", {"username": SECOND, "password": PASSPHRASE})
    secret = post("/api/me/2fa/start", {"password": PASSPHRASE})["secret"]
    post("/api/me/2fa/confirm", {"code": twofactor._code(secret, int(time.time() // 30)), "password": PASSPHRASE})


def _install(code, tag):
    """In the old code's own process: a new install with the demo, a backup of it, and about.json beside them."""
    sys.addaudithook(_offline)
    sys.path.insert(0, code)
    from server import accounts, atrest, backup, config, crypto, db as dbm, demo, records

    dbm.init()
    db = dbm.connect()
    atrest.check_key(db)   # as the app's start does: makes the key, then the pepper
    atrest.load_pepper(db)
    atrest.seal_everything(db)
    uid = accounts.create(db, USER, is_admin=True)[0]
    generate = demo._generate

    def generate_cut(out, *args):   # the release's own generator, then less of what it made
        generate(out, *args)
        _cut(out, crypto)
    demo._generate = generate_cut
    pid = demo.add(db, uid)
    _use(db, pid, uid)
    assembled = counts(records.assemble(db, pid))
    _move_paths(db, crypto, config.DATA_DIR)
    db.execute("VACUUM")   # no free page keeps what was deleted, nor the paths as they were
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    schema = db.execute("PRAGMA user_version").fetchone()[0]
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                      "ORDER BY name")]
    tables = {n: db.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    db.close()
    backup.create()
    about = {"tag": tag, "schema": schema, "python": platform.python_version(), "tables": tables, "assembled": assembled}
    with open(os.path.join(os.path.dirname(config.DATA_DIR), "about.json"), "w", encoding="ascii") as f:
        json.dump(about, f, indent=1)
        f.write("\n")


def _header(name, size):
    """A tar header with nothing of this machine in it: no owner or group, no time."""
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = size, 0o600, 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _write_tar(out, members):
    """members: (name, bytes) pairs, written in order as a tar.gz whose headers hold no name or time."""
    with open(out, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as z, \
            tarfile.open(fileobj=z, mode="w") as tar:
        for name, body in members:
            tar.addfile(_header(name, len(body)), io.BytesIO(body))


def _fix_backup(path):
    """The old code's backup with its tar and gzip headers' times zeroed: the same members, the same bytes in each."""
    with tarfile.open(path, "r:gz") as tar:
        members = [(m.name, tar.extractfile(m).read()) for m in tar.getmembers()]
    _write_tar(path, members)


def _pack(folder, out):
    """data/, key, backup/ and about.json of folder, sorted; the running app's own files (its lock) left out."""
    members = []
    for root, dirs, files in os.walk(folder):
        for n in files:
            path = os.path.join(root, n)
            name = os.path.relpath(path, folder).replace(os.sep, "/")
            if name == "data/app.lock" or name.startswith("data/sanguity.db-"):
                if name.endswith("-wal") and os.path.getsize(path):
                    raise SystemExit("The database's write-ahead log wasn't emptied.")
                continue
            if os.path.islink(path) or not os.path.isfile(path):
                raise SystemExit(f"{name} isn't an ordinary file.")
            with open(path, "rb") as f:
                members.append((name, f.read()))
    _write_tar(out, sorted(members))


def make(tag, out):
    if not TAG.fullmatch(tag):   # (never an option to git, nor a branch that moves)
        raise SystemExit("--tag takes a release's tag, such as v0.3.0.")
    with tempfile.TemporaryDirectory(prefix="sanguity-old-") as work:
        code = os.path.join(work, "code")
        source = subprocess.run(["git", "-C", ROOT, "archive", "--format=tar", f"refs/tags/{tag}"],
                                check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(source)) as tar:
            tar.extractall(code, filter="data")
        env = _environment(work)
        for d in (env["HOME"], env["TMPDIR"], env["SANGUITY_RECORDS"], os.path.dirname(env["SANGUITY_WATCH_FILE"]),
                  os.path.dirname(env["SANGUITY_WATCH_KEYS"]), os.path.join(work, "pack")):
            os.makedirs(d, exist_ok=True)
        subprocess.run([sys.executable, "-I", "-B", os.path.abspath(__file__), "--child", code, "--tag", tag],
                       check=True, env=env, cwd=work)
        pack = os.path.join(work, "pack")
        backups = os.listdir(os.path.join(pack, "backup"))
        if len(backups) != 1:
            raise SystemExit("Expected the one backup.")
        _fix_backup(os.path.join(pack, "backup", backups[0]))
        _pack(pack, os.path.join(work, "out.tar.gz"))
        shutil.move(os.path.join(work, "out.tar.gz"), out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pack an old install made by a released tag's own code.")
    ap.add_argument("--tag", required=True, help="a release's tag, such as v0.3.0")
    ap.add_argument("--out", help="the archive to write")
    ap.add_argument("--child", help=argparse.SUPPRESS)   # the old code's folder, in its own process
    a = ap.parse_args(argv)
    if a.child:
        return _install(a.child, a.tag)
    if not a.out:
        ap.error("--out is needed")
    make(a.tag, os.path.abspath(a.out))


if __name__ == "__main__":
    main()
