"""The phone receiver's scene of over_http.py: watch/receiver.py served on 127.0.0.1 in the scene's process, each upload
sent over a socket, folded in at once as its worker would, and what it then says opened. scenes/README.md states the
scene and what is written.

  record_scene(args, scene, instant)   answers.json, table.json, summaries.json and case.json of one scene"""
import base64, datetime, gzip, hashlib, hmac, importlib.util, json, os, shutil, socket, sys, threading

import canon, fakes, record, still

TICK = 60   # the clock moves on by this before each upload, so that the newer of two is newer
PREFIX = "receiver_"   # a scene's key "first" is fakes.SECRETS["receiver_first"]


def _key(name):
    return fakes.SECRETS[PREFIX + name]


def body_of(send):
    """The bytes of a step's upload: "json" written with no space in it, "text" as its characters, "base64", "repeat"
    (head, item `times` over, tail: a body too big to write out), or none."""
    if "repeat" in send:
        r = send["repeat"]
        return (r["head"] + r["item"] * r["times"] + r["tail"]).encode("utf-8")
    if "json" in send:
        return json.dumps(send["json"], separators=(",", ":")).encode()
    if "text" in send:
        return send["text"].encode("utf-8")
    return base64.b64decode(send.get("base64", ""))


def request_of(send):
    """(method, path, headers, body) of a step: "sign": the key its body is signed with; "bearer": the key sent as it
    is. "headers" adds to these or replaces them (null takes one out)."""
    data = body_of(send)
    headers = {"Host": "receiver.test", "Content-Type": "application/json", "Content-Length": str(len(data))}
    if "sign" in send:   # "sign_of": the signature is that of another body
        signed = send["sign_of"].encode("utf-8") if "sign_of" in send else data
        headers["X-Signature"] = "sha256=" + hmac.new(_key(send["sign"]).encode(), signed, hashlib.sha256).hexdigest()
    if "bearer" in send:
        headers["Authorization"] = "Bearer " + _key(send["bearer"])
    headers.update(send.get("headers") or {})
    headers = {k: v for k, v in headers.items() if v is not None}
    return send.get("method", "POST"), send.get("path", "/ingest"), headers, data


def exchange(port, method, path, headers, data):
    """(status, {header: value}, body) of one request over a socket, whole. data None: the head alone is sent, for an
    upload answered before its body is read (a body nobody reads would have the connection reset under the answer)."""
    with socket.create_connection(("127.0.0.1", port), 20) as s:
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
        s.sendall(head.encode("latin-1") + (data or b""))
        got = b""
        while (more := s.recv(65536)):
            got += more
    head, _, body = got.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    if not lines[0].startswith("HTTP/1.0 "):   # its answers are HTTP/1.0, each closing its connection
        raise SystemExit("The receiver didn't answer in HTTP/1.0.")
    said = dict(line.split(": ", 1) for line in lines[1:])
    said = {k.lower(): v for k, v in said.items() if k.lower() not in ("date", "server")}
    return int(lines[0].split()[1]), said, body


def _load(code):
    """watch/receiver.py of a checkout, or the image's receiver.py beside its server/."""
    path = os.path.join(code, "watch", "receiver.py")
    if not os.path.isfile(path):
        path = os.path.join(code, "receiver.py")
    spec = importlib.util.spec_from_file_location("watch_receiver", path)
    rx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rx)
    return rx


def _clocks(rx):
    """The receiver's clocks at the recorder's; what measures a connection's pace stays."""
    import time
    from server import clock, security

    class Time:
        def __getattr__(self, name):
            return getattr(time, name)

        def time(self):
            return clock.time()

    class At(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime.fromtimestamp(clock.time(), tz)
    rx.time = security.time = Time()
    rx.datetime = At


def _opened(data_folder):
    """{path: its value} of everything the receiver says to the app, unsealed: the summaries, the cycle records, each
    ECG's samples, when it last received and wrote. The databases and the archive of uploads aren't among them."""
    from server import crypto
    found = [os.path.join("keys", "receiver-status.json")]
    for at, _, names in os.walk(os.path.join(data_folder, "public")):
        found += [os.path.relpath(os.path.join(at, n), data_folder) for n in names]
    out = {}
    for rel in sorted(found):
        path = os.path.join(data_folder, rel)
        if os.path.isfile(path):
            raw = crypto.read_file(path)
            out[rel] = json.loads(gzip.decompress(raw) if rel.endswith(".gz") else raw)
    return out


def _archived(data_folder):
    """{path: the upload's bytes} of each one kept."""
    from server import crypto
    return {os.path.relpath(os.path.join(at, n), data_folder): gzip.decompress(crypto.read_file(os.path.join(at, n)))
            for at, _, names in os.walk(data_folder) if f"{os.sep}raw{os.sep}" in at + os.sep for n in names}


def since(before, now):
    """A daily summary that was there before, as what changed in it: {"~changed": {name: value, null: gone}}, and for
    "metrics" {key: the metric, or null} with "~metrics" the keys in their order where that changed."""
    changed = {k: v for k, v in now.items() if k != "metrics" and before.get(k) != v}
    changed.update({k: None for k in before if k not in now})
    was, are = ({m["key"]: m for m in d.get("metrics", [])} for d in (before, now))
    if was != are:
        changed["metrics"] = {k: m for k, m in are.items() if was.get(k) != m}
        changed["metrics"].update({k: None for k in was if k not in are})
    if list(was) != list(are):
        changed["~metrics"] = list(are)
    return {"~changed": changed}


def _room(rx, free):
    """The disk the receiver asks about, held: `free` of twice as much."""
    usage = type(shutil.disk_usage(os.sep))

    class Shutil:
        def __getattr__(self, name):
            return getattr(shutil, name)

        def disk_usage(self, path):
            return usage(2 * free[0], 2 * free[0] - free[0], free[0])
    rx.shutil = Shutil()


def _started(rx):
    """The receiver started again on what is on its disk, as its __main__ does before it serves: what was queued is
    gone with the process, each database is loaded and catches up on the archive, and the uploads it has are
    remembered. Returns the databases."""
    while not rx.work.empty():
        rx.work.get()
    rx.seen.clear()
    rx.throttle = rx.BadSignatures()
    rx.apply_restore()
    rx.start_sweep()
    stores = {}
    for slot in rx.slots_on_disk():
        store = stores[slot] = rx.Store(slot)
        if (n := store.catch_up()):
            rx.log(f"folded in {n} uploads of {slot or 'the first profile'} archived since the last snapshot")
            store.save()
            store.write_summary()
        elif not os.path.exists(rx.summary_file(slot)):
            store.write_summary()
        rx.received_start(store)
    rx.cycle_sweep(stores)
    rx.seen_load(stores)
    rx.said_prune()
    return stores


def record_scene(args, scene, instant, guard):
    work = args.work
    data_folder = os.path.join(work, "receiver")
    keys = os.path.join(data_folder, "keys")
    key_file = os.path.join(work, "keys", "data_key")
    for folder in (keys, os.path.dirname(key_file)):
        os.makedirs(folder, exist_ok=True)
    with open(key_file, "wb") as f:
        f.write(base64.b64encode(record.KEY) + b"\n")
    variables = {"DATA": data_folder, "KEYS_FILE": os.path.join(keys, "receiver-secrets.json"),
                 "SECRET_FILE": os.path.join(keys, "no-shared-secret"), "SANGUITY_KEY_FILE": key_file}
    os.environ.update(variables)
    sys.path.insert(0, args.code)
    sys.addaudithook(guard)   # this machine is reached, nothing else: this scene's process has no acts._start
    given = still.hold(instant, "receiver")
    from server import crypto
    crypto.keyring.load()
    # what the app copies beside the keys for the receiver to read as it starts
    with open(os.path.join(keys, "receiver-settings.json"), "w", encoding="utf-8") as f:
        json.dump(scene.get("settings", {}), f)
    rx = _load(args.code)
    _clocks(rx)
    free = [64 * 1024 ** 3]
    _room(rx, free)
    doc = {"version": 1, "legacy": False, "cycle": scene["cycle"], "cycle_purge": {}, "deleted": {},
           "slots": [p["slot"] for p in scene["profiles"]],
           "profiles": [{"profile": p["profile"], "slot": p["slot"], "secret": _key(p["key"])}
                        for p in scene["profiles"]]}
    crypto.write_file(rx.KEYS_FILE, json.dumps(doc, separators=(",", ":")).encode())

    def tidy(text):
        return fakes.hide(text.replace(work, "<data>"))
    lines = []
    rx.log = lambda *a: lines.append(tidy(" ".join(str(x) for x in a)))
    install = args.installs and os.path.join(args.installs, args.one)
    if install:
        shutil.copytree(work, os.path.join(install, "data"), ignore=shutil.ignore_patterns("tmp"))
        record._write(install, "environment.json", json.dumps(
            {k: v.replace(work, "<data>") for k, v in variables.items()}, indent=1) + "\n")
    def serve():
        out = rx.Server(("127.0.0.1", 0), rx.H)
        threading.Thread(target=out.serve_forever, args=(0.05,), daemon=True).start()
        return out
    stores = _started(rx)
    server = serve()
    answers, table, summaries, sent = {}, [], [], []
    said, kept, now = {}, {}, instant
    try:
        for number, step in enumerate(scene["steps"], 1):
            now += step.get("after", TICK)   # "after": the seconds since the upload before
            given.at(now)
            given.seed(f"{args.seed} {args.one} {number}")
            label = f"{number}. {step['label']}"
            if "do" in step:
                sent.append({"label": label, "step": number, **{k: v for k, v in step.items() if k != "label"}})
                if step["do"] == "disk":   # nothing is sent or said
                    free[0] = step["free"]
                    continue
                elif step["do"] == "restart":
                    server.shutdown()
                    server.server_close()
                    stores = _started(rx)
                    server = serve()
                else:
                    raise SystemExit(f"step {label}: a step does {step['do']!r}, which isn't known")
            else:
                send = step["send"]
                method, path, headers, data = request_of(send)
                alone = send.get("head_only")
                try:
                    status, got, body = exchange(server.server_address[1], method, path, headers,
                                                 None if alone else data)
                except OSError as e:
                    raise SystemExit(f"step {label}: no answer ({type(e).__name__})") from None
                if step.get("want", status) != status:
                    raise SystemExit(f"step {label}: wanted {step['want']}, answered {status}")
                answer = [status, got, tidy(body.decode("utf-8", "surrogateescape"))]
                ident = hashlib.sha256(canon.dumps(answer).encode("ascii")).hexdigest()[:10]
                answers[ident] = [ident, *answer]
                table.append([label, ident])
                shown = {"repeat": send["repeat"]} if "repeat" in send else {"body": base64.b64encode(
                    fakes.hide(data.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
                ).decode("ascii")}
                sent.append({"label": label, "step": number, "method": method, "path": path,
                             "headers": {k: fakes.hide(v) for k, v in headers.items()}, "head_only": bool(alone),
                             **shown})
            dirty = set()
            while not step.get("hold") and not rx.work.empty():   # "hold": the receiver stops before its worker does
                item = rx.work.get()
                if rx.fold(stores, item):
                    dirty.add(item[0])
            rx.settle(stores, dirty)
            # what changed since the upload before: a file's value, null for one gone
            opened, new = _opened(data_folder), _archived(data_folder)
            entry = {name: value for name, value in opened.items() if said.get(name) != value}
            for name in entry:
                if name.endswith("daily.json") and name in said:
                    entry[name] = since(said[name], entry[name])
            entry.update({name: None for name in said if name not in opened})
            # what was archived of it, where that isn't the bytes sent (records left out before anything is kept)
            added, removed = sorted(new.keys() - kept.keys()), sorted(kept.keys() - new.keys())
            if added:
                entry["archived"] = added
            if removed:
                entry["removed"] = removed
            # what an upload's archive holds, where that isn't the bytes sent (records left out before anything is kept),
            # and what an archive was rewritten to
            differs = {name: tidy(new[name].decode("utf-8")) for name in sorted(new)
                       if new[name] != (kept[name] if name in kept else data)}
            if differs:
                entry["kept"] = differs
            entry["log"], lines[:] = list(lines), []
            summaries.append([label, entry])
            said, kept = opened, new
    finally:
        server.shutdown()
        server.server_close()
    if install:
        record._write(install, "requests.json", json.dumps(sent, indent=1) + "\n")
    out = os.path.join(args.out, args.one)
    for name, value in (("answers", [answers[i] for i in sorted(answers)]), ("table", table), ("summaries", summaries)):
        record._write(out, name + ".json", canon.tight(canon.dumps(value)))
    about = {"zone": "UTC", "instant": record._iso(instant), "files": [], "choices": [], "random": []}
    record._write(out, "case.json", canon.tight(canon.dumps(about)))   # last: a case without it died half-way
    return 0
