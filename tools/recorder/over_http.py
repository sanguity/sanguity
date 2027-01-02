#!/usr/bin/env python3
"""What the server answers over HTTP: the requests of scenes/<name>.json and their whole answers; scenes/README.md
states the scenes and what is written.

  python3 -I -B tools/recorder/over_http.py --code ROOT --fixtures DIR --out DIR [--scenes DIR] [--scene GLOB]
      [--installs DIR] [--time-limit SECONDS] [--any-versions]
  python3 -I -B tools/recorder/over_http.py --differences A B

Each scene runs in a process of its own with a new data folder; each step of a scene marked "apart", in a fork of it,
on the install as made. --installs writes, into a new or empty folder, what another server needs to answer the same
requests. --differences names each answer of two recordings that isn't the same, by its route and who asked. Exit 0:
everything was recorded (or no difference); 1: something failed (or there are differences); 2: nothing recorded."""
import argparse, base64, contextlib, copy, ctypes, fnmatch, hashlib, json, os, pickle, platform, re, shutil, signal
import sqlite3, subprocess, sys, tempfile, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE, os.path.dirname(HERE)) if p not in sys.path]
import acts, canon, made, record, shapes, still   # noqa: E402

SCENES = os.path.join(HERE, "scenes")
SEED = 1
LAYERS = ["answers", "table"]
LONG = 40_000   # a body whose canonical text is longer is written as its SHA-256 and length
WHO = ("nobody", "viewer", "editor", "owner", "admin-one-step", "admin")
ACCOUNTS = {"admin-one-step": "admin", "admin": "admin-two"}   # who a scene names: the account that is signed in
TOTP = "MADEUPSECRET2345"   # the second step of "admin"; made up
FREE = 50 * 1024 ** 3   # the free space the server is told of, and the total twice that
UNSAID = ("date", "server")
ACCOUNT = 1000   # the user's and the group's number the server is told it runs as
ORDERLESS = ("/api/lab-test-pages", "/api/explanations")   # their "names" come in no fixed order
DAY = "2026-11-01T09:00:00"
RECORDS = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
           "events": [{"id": 1, "t": DAY, "k": "visit", "title": "Annual physical", "sub": "Dr. Fictional Example"}],
           "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 1, "txt": [],
                     "pts": [[DAY, 13.1, 12, 16, ""]]}]}


# ---------------------------------------------------------------- the installs

def people(session):
    """acts' people (an owner, an editor and a viewer of one profile, someone it isn't shared with, an admin it isn't
    shared with), a second admin who has a second step, and a few records in the profile."""
    from server import accounts, crypto
    db = session.db
    session.records(RECORDS)
    second = accounts.create(db, "admin-two", is_admin=True, password=record.PASSWORD)[0]
    session._cookies["admin-two"] = acts._sign_in(session.loop, session.app, "admin-two")
    db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(TOTP), second))


def gates(session):
    """people, and two accounts of no profile, signed in and then held at a sign-in gate: "must-change" with a password
    change pending, "no-second-step" without a second step on a server that has since required two-factor sign-in."""
    from server import accounts, db as dbm
    people(session)
    db = session.db
    for name in ("must-change", "no-second-step"):
        accounts.create(db, name, password=record.PASSWORD)
        session._cookies[name] = acts._sign_in(session.loop, session.app, name)
    db.execute("UPDATE users SET must_change_pw=1 WHERE username='must-change'")
    dbm.meta_set(db, "require_2fa", "1")


INSTALLS = {"people": people, "gates": gates}


def _held():
    """What an answer says of the machine is held still."""
    from server import general
    usage = type(shutil.disk_usage(tempfile.gettempdir()))
    shutil.disk_usage = lambda path: usage(2 * FREE, FREE, FREE)
    platform.machine = lambda: "x86_64"
    sqlite3.sqlite_version = "3.0.0"
    general._checkout_label = lambda root: "a checkout"   # as the released image says it without a version

    class Os:   # os to general.py alone: elsewhere the files' real owner is asked about
        getuid = getgid = staticmethod(lambda: ACCOUNT)

        def __getattr__(self, name):
            return getattr(os, name)
    general.os = Os()


def _drawn(given):
    """What still.py doesn't hold (secrets.choice and the system's generator: a one-time password, recovery codes, a
    phrase's positions) drawn from a seed too, and what is shown of it counted among the random values."""
    import random, secrets
    from server import accounts, passkeys, twofactor
    rng = random.Random()
    secrets.choice = rng.choice
    secrets.SystemRandom = random.SystemRandom = lambda: rng
    still._noted(given, accounts, "temp_password", lambda: True)
    still._noted(given, twofactor, "new_secret", lambda: True)
    made_codes = twofactor.new_recovery_codes

    def codes():
        out = made_codes()
        given.values.extend(c for c in out if c not in given.values)
        return out
    twofactor.new_recovery_codes = codes
    return rng


# ---------------------------------------------------------------- a request and its answer

def filled(value, kept):
    """value with each "{name}" of kept put in."""
    if isinstance(value, str):
        for name, got in kept.items():
            value = value.replace("{%s}" % name, str(got))
        return value
    if isinstance(value, dict):
        return {k: filled(v, kept) for k, v in value.items()}
    return [filled(v, kept) for v in value] if isinstance(value, list) else value


def pointed(value, pointer):
    for part in pointer.split("/")[1:]:
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def written(session, who, send, fixtures):
    """(headers, body) of one step as a client sends it, as who (WHO, or an account's own name)."""
    data, kind = b"", None
    if "json" in send:
        data, kind = json.dumps(send["json"]).encode(), "application/json"
    elif "text" in send:   # a body as its characters: one no JSON writer would write
        data, kind = send["text"].encode("ascii"), "application/json"
    elif "file" in send:
        with open(os.path.join(fixtures, send["file"]), "rb") as f:
            data, kind = f.read(), "application/octet-stream"
    headers = {"host": "localhost", "x-sanguity": "1", "content-type": kind,
               "content-length": str(len(data)) if kind else None}
    if who != "nobody":
        headers["cookie"] = session._cookies[ACCOUNTS.get(who, who)]
    headers.update(send.get("headers") or {})
    return {k: v for k, v in headers.items() if v is not None}, data


def request(session, who, send, fixtures):
    """((status, headers, body), the request as sent) of one step, sent as who."""
    path, _, query = send["path"].partition("?")
    headers, data = written(session, who, send, fixtures)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http",
             "method": send["method"], "path": urllib.parse.unquote(path), "raw_path": path.encode(), "root_path": "",
             "query_string": query.encode("ascii"), "client": acts.CLIENT, "server": None,
             "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    sent = {"as": who, "method": send["method"], "path": send["path"], "headers": headers,
            "body": base64.b64encode(data).decode("ascii")}
    return acts.call(session.loop, session.app, scope, data), sent


class Names:
    """Random values as <t1>, <t2>, by first appearance: the same value has the same name wherever these are used."""

    def __init__(self, values):
        self.randoms, self.known = canon.Randoms(values), {}

    def __call__(self, text):
        parts = self.randoms.split(text)
        for i in range(1, len(parts), 2):
            parts[i] = f"<t{self.known.setdefault(parts[i], len(self.known) + 1)}>"
        return "".join(parts)


def ordered(value, path):
    """value with the one map that has no order, the names of ORDERLESS's answers, in the order of its keys."""
    if path in ORDERLESS and isinstance(value, dict) and isinstance(value.get("names"), dict):
        return {**value, "names": dict(sorted(value["names"].items()))}
    return value


def masked(value):
    """What is shown of something drawn, and is too short or too plain to be found as a random value: the last four of a
    secret, a recovery phrase's words, the places asked back and its end."""
    if isinstance(value, dict):
        out = {k: masked(v) for k, v in value.items()}
        if isinstance(out.get("masked"), str):
            out["masked"] = re.sub("(\u2022+)[^\u2022]{4}$", r"\1<tail>", out["masked"])
        if isinstance(out.get("words"), list) and "positions" in out:
            out["words"], out["positions"] = ["<word>"] * len(out["words"]), ["<n>"] * len(out["positions"])
            if "expires" in out:
                out["expires"] = "<n>"   # by the machine's own clock
        return out
    return [masked(v) for v in value] if isinstance(value, list) else value


def entry(status, headers, raw, name, work, path):
    """[status, headers, body] as written: every header but UNSAID and those acts.USUAL says (one of those that is
    missing is null); the body in the canonical form, or its SHA-256 and length where that is long."""
    kind = headers.get("content-type", "").partition(";")[0]
    if not raw:
        body = None
    elif kind == "application/json":
        body = ordered(masked(json.loads(raw)), path)
    elif kind in ("application/zip", "application/pdf"):
        body = canon.zipped(raw) if kind == "application/zip" else canon.pdf(raw)
    else:
        body = raw.decode("utf-8") if kind.startswith("text/") else raw
    kept = {k: v for k, v in headers.items() if k not in UNSAID and acts.USUAL.get(k) != v}
    kept.update({k: None for k in acts.USUAL if k not in headers})
    # the packed length is zlib's own, and a phrase's is that of the words drawn
    if "content-length" in kept:
        if kind in ("application/zip", "application/pdf") or (isinstance(body, dict) and "positions" in body):
            kept["content-length"] = "*"
        elif work.encode() in raw:   # the length of what is written, not of the machine's own folder
            kept["content-length"] = str(len(raw.replace(work.encode(), b"<data>")))
    if "set-cookie" in kept:   # a cleared cookie's date is the machine's own clock
        kept["set-cookie"] = re.sub("expires=[^;\n]+", "expires=<date>", kept["set-cookie"])
    head = json.loads(name(canon.dumps(kept)))
    text = name(canon.dumps(body).replace(work, "<data>"))
    if len(text) > LONG:
        return [status, head, {"sha256": hashlib.sha256(text.encode("ascii")).hexdigest(), "length": len(text)}]
    return [status, head, json.loads(text)]


# ---------------------------------------------------------------- wrong forms

PATTERNED = {r"^\d{4}-\d{2}-\d{2}$": "2026-11-15"}   # a value each pattern of a body takes
GONE = 999999   # an id that isn't there


def sample(one):
    """A value a Node takes."""
    limits = one.limits
    if one.kind == "literal":
        return one.expected[0]
    if one.kind == "union":
        return sample(one.choices[0])
    if one.kind == "list":
        return [sample(one.item)] * limits.get("min_length", 0)
    if one.kind == "dict":
        return {}
    if one.fields is not None:
        return {name: sample(inner) for name, inner in one.fields.items() if inner.needed}
    if one.kind == "bool":
        return True
    if one.kind in ("int", "float"):
        return max(limits.get("ge", 1), 1)
    if "pattern" in limits:
        return PATTERNED[limits["pattern"]]
    return "a" * max(limits.get("min_length", 1), 1)


def filled_to_the_most(one):
    """A model's value with every list and dict of it as long as it may be: past a limit on all of them together."""
    out = sample(one)
    for name, inner in one.fields.items():
        most = inner.limits.get("max_length", 0)
        if inner.kind == "list":
            out[name] = [sample(inner.item)] * most
        elif inner.kind == "dict":
            out[name] = {f"k{i}": sample(inner.value) for i in range(most)}
    return out


def own(one):
    """[(form, value)] for one value itself: what its kind or its limits turn down, or may."""
    limits, kind = one.limits, one.kind
    if kind == "any":
        return [("null", None)]
    if kind == "union":
        wrong = {} if any(c.kind == "list" for c in one.choices) else []
        return [("null", None), ("wrong-type", wrong)]
    if kind in ("int", "float"):
        out = [("null", None), ("wrong-type", []), ("number-as-text", "5"), ("true-as-number", True), ("text", "abc"),
               ("nan", float("nan"))]
        if kind == "int":
            out += [("fraction", 1.5), ("whole-float", 1.0), ("too-many-digits", "1" * 5000)]
        if "le" in limits:
            out.append(("too-big", limits["le"] + 1))
        if "ge" in limits:
            out.append(("too-small", limits["ge"] - 1))
        return out
    wrong = {"str": 5, "bool": []}.get(kind, "x")
    out = [("null", None), ("wrong-type", "zz" if kind == "literal" else wrong)]
    if kind == "bool":
        out += [("yes", "yes"), ("text", "abc")]
    if "max_length" in limits:
        most = limits["max_length"] + 1
        out.append(("too-long", "a" * most if kind == "str" else [sample(one.item)] * most if kind == "list"
                    else {f"k{i}": sample(one.value) for i in range(most)}))
    if limits.get("min_length"):
        least = limits["min_length"] - 1
        out.append(("too-short", "a" * least if kind == "str" else [sample(one.item)] * least))
    if "pattern" in limits:
        out.append(("no-pattern", "x"))
    return out


def wrong(one):
    """[(where inside, form, value)] of every wrong form of a Node and of what it holds."""
    out = [("", form, value) for form, value in own(one)]
    if one.fields is not None:
        good = sample(one)
        for name, inner in one.fields.items():
            if inner.needed:
                out.append(("." + name, "missing", {k: v for k, v in good.items() if k != name}))
            out += [("." + name + where, form, {**good, name: value}) for where, form, value in wrong(inner)]
        if "validator" in one.limits and one.kind == "ScanDecision":
            out.append(("", "too-many-in-all", filled_to_the_most(one)))
        if one.limits.get("extra") == "forbid":
            out.append(("", "extra-field", {**good, "fictional_extra": 1}))
    if one.item is not None:
        out += [("[]" + where, form, [value]) for where, form, value in wrong(one.item)]
    if one.key is not None:
        if "max_length" in one.key.limits:
            out.append(("{key}", "too-long", {"a" * (one.key.limits["max_length"] + 1): sample(one.value)}))
        out += [("{}" + where, form, {"a": value}) for where, form, value in wrong(one.value)]
    for i, choice in enumerate(one.choices or ()):
        out += [(f"|{i}{where}", form, value) for where, form, value in wrong(choice)
                if where or form not in ("null", "wrong-type")]
    return out


def body_part(value):
    """The send's part for a body: as its characters where it holds what no JSON file can (NaN)."""
    text = json.dumps(value)
    return {"text": text} if "NaN" in text else {"json": value}


def body_forms(body):
    """[(label's end, the send's body part)] of one body: every value in it wrong, then the whole body's own."""
    out = []
    for where, form, value in wrong(body):
        out.append((f"{where.lstrip('.') or 'body'} {form}", body_part(value)))
    good = sample(body) if body.fields is not None else {}
    text = next((name for name, inner in (body.fields or {}).items() if inner.kind == "str"), "x")
    whole = json.dumps(good)
    plus = lambda raw: whole[:-1] + (", " if good else "") + f'"x": {raw}}}'   # noqa: E731
    deep = lambda levels: "[" * (levels - 1) + "]" * (levels - 1)   # the body is the first level   # noqa: E731
    if body.limits.get("extra") != "forbid":
        out.append(("body extra-field", {"json": {**good, "fictional_extra": 1}}))
    out += [("body lone-surrogate", {"json": {**good, text: "\ud800"}}),
            ("body cut-short", {"text": plus('"a')[:-3]}),
            ("body 100-levels", {"text": plus(deep(100))}),
            ("body 101-levels", {"text": plus(deep(101))})]
    return out


def param_forms(one):
    """[(form, text)] for a path's or a query's value, which is always text."""
    return [(form, value if isinstance(value, str) else str(value)) for form, value in own(one)
            if form in ("text", "fraction", "too-many-digits", "too-big", "too-small", "too-long", "too-short",
                        "no-pattern") or (form == "wrong-type" and one.kind == "literal")]


def address(route, pid, path_values=None, query=None):
    """The route's path with its ids put in (ids that aren't there, but for the profile's), and its query: what is
    needed, and query's own {name: text, or None to leave it out}."""
    path = route.path.replace("{pid}", str(pid)) if "pid" not in (path_values or {}) else route.path
    given = {name: str(sample(one) if one.kind == "literal" else GONE if one.kind == "int" else "0" * 32)
             for where, name, one, _ in route.params if where == "path"}
    given.update(path_values or {})
    path = re.sub(r"\{([^}:]+)(:path)?\}", lambda m: urllib.parse.quote(given.get(m[1], "x"), safe=""), path)
    asked = {name: str(sample(one)) for where, name, one, _ in route.params if where == "query" and one.needed}
    asked.update(query or {})
    asked = {k: v for k, v in asked.items() if v is not None}
    return path + ("?" + urllib.parse.urlencode(asked) if asked else "")


def who_may(route):
    """The account wrong forms are sent as: one the route's gate lets in."""
    from server import main
    waiting, calls = [route.dependant], []
    while waiting:
        one = waiting.pop()
        calls.append(one.call)
        waiting += one.dependencies
    return "admin" if main.admin in calls else "owner"


def refused(route, send):
    """Whether the request's shape is turned down before its route runs: by the models themselves."""
    path, _, query = send["path"].partition("?")
    asked = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
    found = route.route.path_regex.match(urllib.parse.unquote(path))
    for where, name, _, field in route.params:
        given = (found.groupdict() if where == "path" else asked).get(name)
        if given is None:
            if field.field_info.is_required():
                return True
        elif field.validate(given, {}, loc=(where, name))[1]:
            return True
    if route.route.body_field is None:
        return False
    try:
        body = json.loads(send["text"]) if "text" in send else send.get("json")
    except (ValueError, RecursionError):
        return True
    return bool(route.route.body_field.validate(body, {}, loc=("body",))[1])


def form_steps(app, pid):
    """The steps of every wrong form: each body shape once, by the first route that reads it; each query value of each
    route; each path value's shape once."""
    out, bodies, paths = [], set(), set()
    for route in shapes.routes(app):
        who, label = who_may(route.route), f"{route.method} {route.path}"

        def add(end, path, body):
            send = {"method": route.method, "path": path, **body}
            out.append({"label": f"{label} [{end}]", "as": who, "send": send, "refused": refused(route, send)})
        good = {} if route.body is None else {"json": sample(route.body) if route.body.fields is not None else {}}
        key = tuple(row[:3] + row[4:] for row in shapes.body_rows(route))
        if route.body is not None and key not in bodies:
            bodies.add(key)
            for end, body in body_forms(route.body):
                add(end, address(route, pid), body)
        for where, name, one, _ in route.params:
            if where == "query":
                if one.needed:
                    add(f"?{name} missing", address(route, pid, query={name: None}), good)
                for form, text in param_forms(one):
                    add(f"?{name} {form}", address(route, pid, query={name: text}), good)
            elif (seen := (name, shapes.row(name, one))) not in paths:
                paths.add(seen)
                for form, text in param_forms(one):
                    add(f"{{{name}}} {form}", address(route, pid, path_values={name: text}), good)
    return out


# ---------------------------------------------------------------- one scene, in its own process

def run_steps(session, steps, fixtures, work, kept, apart):
    """([[label, entry…]], [the requests sent]) of the steps, run one after another from here. apart: each answer's
    random values are named for itself, as each request is the first since the install."""
    name, rows, sent = None, [], []
    for number, step in steps:
        session.given.seed(f"{SEED} {session.case} {number}")
        session.drawn.seed(f"{SEED} {session.case} {number} drawn")
        session.held.hold_names()
        label = step.get("label") or f"{step['send']['method']} {step.get('route') or step['send']['path']}"
        everyone = WHO if step["as"] == "*" else (step["as"],)
        answers = []
        for who in everyone:
            send = filled(copy.deepcopy(step["send"]), kept)
            (status, headers, raw), request_sent = request(session, who, send, fixtures)
            if step.get("refused") and status < 400:
                raise SystemExit(f"{label}: its shape is refused, and it was answered {status}")
            name = Names(()) if apart or name is None else name
            name.randoms = canon.Randoms(session.given.values)
            answers.append(entry(status, headers, raw, name, work, send["path"].partition("?")[0]))
            # and as the scene has it, each {name} for a reader to fill from its own answers; it counts the length
            unsent = step["send"]
            headers, data = written(session, who, unsent, fixtures) if "file" not in unsent else (
                request_sent["headers"], base64.b64decode(request_sent["body"]))
            sent.append({"label": label, "step": number, "apart": apart, **request_sent, "keep": step.get("keep") or {},
                         "unfilled": {"path": unsent["path"], "body": base64.b64encode(data).decode("ascii"),
                                      "headers": {k: v for k, v in headers.items() if k != "content-length"}}})
            for key, pointer in (step.get("keep") or {}).items():
                kept[key] = pointed(json.loads(raw), pointer)
        rows.append([label, *answers])
    return rows, sent


def forked(session, steps, fixtures, work, apart):
    """run_steps in a forked process: what it writes in memory goes with it."""
    receive, send = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if not child:
        code = 1
        try:
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG: it goes when the scene's process is stopped
            os.close(receive)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)   # a restart asked for: the answer is still recorded
            import asyncio
            from server import db as dbm
            session.loop = asyncio.new_event_loop()
            session.db = dbm.connect()
            kept = {"pid": session.pid}
            with os.fdopen(send, "wb") as f:
                pickle.dump(run_steps(session, steps, fixtures, work, kept, apart), f)
            code = 0
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)
    os.close(send)
    with os.fdopen(receive, "rb") as f:
        told = f.read()
    if os.waitpid(child, 0)[1] or not told:
        raise SystemExit(f"step {steps[0][0]} {steps[0][1]['send']}: its process died")
    return pickle.loads(told)   # (from the fork just above)


def each_alone(steps):
    """The steps of a scene marked "apart": one for each account of "*", so that none sees what another did."""
    for number, step in steps:
        for who in WHO if step["as"] == "*" else (step["as"],):
            yield number, {**step, "as": who}


def write(out, rows):
    """answers.json, each answer once under the start of its own hash, and table.json, a step to a line; both in the
    acts' tight form (canon.tight)."""
    answers, table = {}, []
    for label, *entries in rows:
        ids = []
        for each in entries:
            ident = hashlib.sha256(canon.dumps(each).encode("ascii")).hexdigest()[:10]
            answers[ident] = [ident, *each]
            ids.append(ident)
        table.append([label, *ids])
    for name, value in (("answers", [answers[i] for i in sorted(answers)]), ("table", table)):
        record._write(out, name + ".json", canon.tight(canon.dumps(value)))


def one(args):
    work = args.work
    with open(os.path.join(args.scenes, args.one + ".json"), encoding="utf-8") as f:
        scene = json.load(f)
    import datetime
    instant = datetime.datetime.fromisoformat(scene["now"].replace("Z", "+00:00")).timestamp()
    record._check_zone("UTC", instant)
    session = acts._start(work, args.code, instant)
    session.case = args.one
    INSTALLS[scene["install"]](session)
    _held()
    session.drawn = _drawn(session.given)
    steps = list(scene["steps"])
    if scene.get("forms"):
        steps += form_steps(session.app, session.pid)
    steps = list(enumerate(steps, 1))
    session.db.close()
    snapshot = work + ".installed"
    shutil.copytree(work, snapshot, symlinks=True)
    if args.installs:
        install = os.path.join(args.installs, args.one)
        shutil.copytree(snapshot, os.path.join(install, "data"), symlinks=True,
                        ignore=shutil.ignore_patterns("tmp", still.CHILD + ".py"))
        named = {step["as"] for _, step in steps} - {*WHO, "*"}
        cookies = {who: session._cookies[ACCOUNTS.get(who, who)] for who in (*WHO[1:], *sorted(named))}
        record._write(install, "cookies.json", json.dumps({"pid": session.pid, "cookies": cookies}, indent=1) + "\n")
        record._write(install, "environment.json", json.dumps(environment("UTC"), indent=1) + "\n")
    rows, sent = [], []
    try:
        if scene.get("apart"):
            # what is refused for its shape writes nothing: all of those from one fork, each other request from its own
            shared = [step for step in steps if step[1].get("refused")]
            alone = [step for step in each_alone(steps) if not step[1].get("refused")]
            by_step = {}
            for group in [shared] * bool(shared) + [[step] for step in alone]:
                record._restore(snapshot, work)
                got, requests = forked(session, group, args.fixtures, work, True)
                for (number, step), (label, *answers) in zip(group, got):
                    by_step.setdefault(number, [[label], []])
                    by_step[number][0] += answers
                    by_step[number][1] += requests[:len(answers)]
                    requests = requests[len(answers):]
            rows = [by_step[number][0] for number in sorted(by_step)]
            sent = [one for number in sorted(by_step) for one in by_step[number][1]]
        else:
            rows, sent = forked(session, steps, args.fixtures, work, False)
    finally:
        shutil.rmtree(snapshot, ignore_errors=True)
    if args.installs:
        record._write(install, "requests.json", json.dumps(sent, indent=1) + "\n")
    out = os.path.join(args.out, args.one)
    write(out, rows)
    files = [step["send"]["file"] for _, step in steps if "file" in step["send"]]
    about = {"zone": "UTC", "instant": record._iso(instant), "files": files, "choices": [], "random": []}
    record._write(out, "case.json", canon.tight(canon.dumps(about)))   # last: a case without it died half-way
    return 0


# ---------------------------------------------------------------- all of them

def environment(zone):
    """The variables the recorder sets for the server, the data folder written <data>; none it passes on from its caller."""
    return {k: v for k, v in record._env("<data>", zone).items()
            if k.startswith("SANGUITY_") or k in ("LANG", "LC_ALL", "TZ", "TMPDIR")}

def _scene(args, name):
    work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-"))
    try:
        os.mkdir(os.path.join(work, "tmp"))
        command = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", args.code, "--fixtures",
                   args.fixtures, "--out", args.out, "--scenes", args.scenes, "--one", name, "--work", work]
        if args.installs:
            command += ["--installs", args.installs]
        try:
            done = subprocess.run(command, env=record._env(work, "UTC"), stdin=subprocess.DEVNULL, cwd=work,
                                  timeout=args.time_limit)
        except subprocess.TimeoutExpired:
            return f"past its {args.time_limit} seconds"
        if not done.returncode and not os.path.isfile(os.path.join(args.out, name, "case.json")):
            return "ended without its recording"
        return done.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(work + ".installed", ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(work + ".logged")


def differences(a, b):
    """A line for each answer of recording b that isn't a's: "<scene>: <step>, as <who>: <status> -> <status>"."""
    def held(root, scene):
        try:
            with open(os.path.join(root, scene, "table.json"), encoding="ascii") as f:
                table = json.load(f)
            with open(os.path.join(root, scene, "answers.json"), encoding="ascii") as f:
                answers = {one[0]: one[1:] for one in json.load(f)}
        except FileNotFoundError:
            return {}
        out, met = {}, {}
        for label, *ids in table:
            nth = met[label] = met.get(label, 0) + 1
            for i, ident in enumerate(ids):
                who = f", as {WHO[i]}" if len(ids) == len(WHO) else ""
                out[label + (f" (#{nth})" if nth > 1 else ""), who] = answers[ident]
        return out
    out = []
    for scene in sorted({n for root in (a, b) for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))}):
        one, two = held(a, scene), held(b, scene)
        for key in [*one, *(k for k in two if k not in one)]:
            x, y = one.get(key), two.get(key)
            # as text: a changed order of names is a difference, and so is false for 0
            x_text, y_text = (None if v is None else canon.dumps(v) for v in (x, y))
            if x_text == y_text:
                continue
            said = f"{scene}: {key[0]}{key[1]}: "
            if x is None or y is None:
                out.append(said + f"only in {a if y is None else b}")
            elif x[0] != y[0]:
                out.append(said + f"{x[0]} -> {y[0]}")
            else:
                out.append(said + f"{x[0]}, its {'headers' if canon.dumps(x[1]) != canon.dumps(y[1]) else 'body'} differ")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record what the server answers over HTTP.")
    parser.add_argument("--code")
    parser.add_argument("--fixtures")
    parser.add_argument("--out")
    parser.add_argument("--differences", nargs=2, metavar=("A", "B"), help="name what differs between two recordings")
    parser.add_argument("--installs", help="a folder the install, its cookies and each request are written to")
    parser.add_argument("--scenes", default=SCENES)
    parser.add_argument("--scene", help="only the scenes whose name matches")
    parser.add_argument("--time-limit", type=int, default=record.TIME_LIMIT)
    parser.add_argument("--any-versions", action="store_true")
    parser.add_argument("--one", help=argparse.SUPPRESS)
    parser.add_argument("--work", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.differences:
        found = differences(*args.differences)
        print("".join(line + "\n" for line in found), end="")
        return 1 if found else 0
    if not (args.code and args.fixtures and args.out):
        parser.error("--code, --fixtures and --out are needed")
    args.installs = args.installs and os.path.abspath(args.installs)
    args.code, args.fixtures, args.out, args.scenes = (os.path.abspath(p) for p in
                                                       (args.code, args.fixtures, args.out, args.scenes))
    if args.one:
        return one(args)

    def refuse(words):
        print(f"Not recording: {words}", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(args.code, "server")):
        return refuse("--code has no server folder.")
    if not args.any_versions and (other := record.differing(args.code)):
        return refuse(f"the installed packages aren't the pinned ones: {', '.join(other)}.")
    if os.path.exists(args.out) and (not os.path.isdir(args.out) or os.listdir(args.out)):
        return refuse("--out is there already and isn't an empty folder.")
    if args.installs and os.path.exists(args.installs) and (not os.path.isdir(args.installs)
                                                            or os.listdir(args.installs)):
        return refuse("--installs is there already and isn't an empty folder.")
    names = sorted(n[:-5] for n in os.listdir(args.scenes) if n.endswith(".json")
                   and (args.scene is None or fnmatch.fnmatchcase(n[:-5], args.scene)))
    if not names:
        return refuse("no scene matches.")
    os.makedirs(args.out, exist_ok=True)
    meant = {n: LAYERS for n in names}
    made.write(args.out, args.code, meant)
    failed = [(n, code) for n in names if (code := _scene(args, n))]
    for name, code in failed:
        print(f"{name}: not recorded ({code})", file=sys.stderr)
    if not failed:
        made.write(args.out, args.code, meant, done=True)
    print(f"{len(names) - len(failed)} of {len(names)} scenes recorded")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
