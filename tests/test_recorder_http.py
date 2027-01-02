"""The reference recorder's HTTP layer (tools/recorder/over_http.py, shapes.py and scenes/): whole requests and their
answers; two recordings are the same and the committed one is the server's; the ground scene asks every route as every
role and each sign-in gate is told from the others; every field and parameter has its shape and every kind of refusal is
there; no password, key or token is in it; a changed answer is found and named; and another server is held to a
recording from what --installs writes alone.

  python3 tests/test_recorder_http.py
"""
import ast, base64, concurrent.futures, datetime, hashlib, http.client, json, os, re, shutil, socket, subprocess, sys
import ssl, tempfile, time, unittest, unittest.mock, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
HTTP = os.path.join(FIXTURES, "recorded", "http")
SCENES = os.path.join(HTTP, "scenes")
GROUND = os.path.join(RECORDER, "scenes", "ground.json")
WHO = ["nobody", "viewer", "editor", "owner", "admin-one-step", "admin"]
RANK = {"viewer": 1, "editor": 2, "owner": 3}
LIMIT = 2 * 1024 ** 2   # the whole of the layer
sys.path[:0] = [ROOT, RECORDER]
import fakes, over_http, record as recorder   # noqa: E402

CONNECTIONS = "connected sources are off: 404 before any role is asked"
# routes with a least role whose refusals don't show that it was asked, each with why
UNSHOWN = {
    ("POST", "/api/connect/return"): CONNECTIONS,
    **{(method, "/api/profiles/{pid}/connect" + rest): CONNECTIONS for method, rest in (
        ("POST", "/start"), ("POST", "ions/{cid}/sync"), ("POST", "ions/{cid}/reconnect"), ("PATCH", "ions/{cid}"),
        ("POST", "ions/{cid}/remove"), ("POST", "ions/{cid}/attachments/{sid}/fetch"),
        ("POST", "ions/{cid}/disconnect"), ("GET", "ions"), ("GET", "ions/warnings"))},
    **{one: "an admin's: the role is asked of the profile that what is named belongs to, and nothing here is named"
       for one in (("DELETE", "/api/settings/install/demo"), ("PATCH", "/api/labmaps/{mid}"),
                   ("DELETE", "/api/labmaps/{mid}"), ("POST", "/api/labmaps/undo/{cid}"))},
    # an admin's routes with no profile role, whose admin gate doesn't show
    **{(method, path): CONNECTIONS for method, path in (
        ("GET", "/api/connect/sources"), ("POST", "/api/connect/sources"), ("PATCH", "/api/connect/sources/{cid}"),
        ("DELETE", "/api/connect/sources/{cid}"), ("POST", "/api/connect/sources/{cid}/test"),
        ("GET", "/api/provider-directory"), ("POST", "/api/provider-directory/update"))},
}
NOT_ADMIN = {"detail": "Only an admin can do that."}
NO_SECOND_STEP = {"detail": "admin_two_factor_required"}
# kinds of refusal pydantic has for a type in shapes.tsv that no request gets from 0.4.2, each with why
NOT_SEEN = {}


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return json.load(f)


def run(script, *args):
    return subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, script), *args], capture_output=True,
                          text=True, timeout=1800)


def record(out, *extra):
    return run("over_http.py", "--code", ROOT, "--fixtures", FIXTURES, "--out", out, "--any-versions", *extra)


def table(recording, scene):
    """[(step, [[status, headers, body] for each account])] of one recorded scene."""
    answers = {a[0]: a[1:] for a in read(recording, scene, "answers.json")}
    return [(row[0], [answers[a] for a in row[1:]]) for row in read(recording, scene, "table.json")]


def routes():
    """{(method, path): (gate, least role)}: tests/test_security_refresh.py's ROUTES, read without running it."""
    with open(os.path.join(ROOT, "tests", "test_security_refresh.py"), encoding="utf-8") as f:
        for node in ast.parse(f.read()).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ROUTES":
                return {tuple(k.value for k in key.elts): (value.elts[0].id, ast.literal_eval(value.elts[1]))
                        for key, value in zip(node.value.keys, node.value.values)}
    raise AssertionError("no ROUTES")


def shapes():
    with open(os.path.join(HTTP, "shapes.tsv"), encoding="utf-8") as f:
        return [line.split("\t") for line in f.read().splitlines()]


def ground():
    """({(method, route): [answers of each of its steps]}, [(wrong form's label, answer)]) of the committed ground."""
    steps, forms = {}, []
    for label, answers in table(SCENES, "ground"):
        if label.endswith("]"):
            forms.append((label, answers[0]))
        else:
            method, path = label.removesuffix(" (good shape)").split(" ", 1)
            steps.setdefault((method, path), []).append(answers)
    return steps, forms


# every field, parameter and validator of each route, found from the models' own annotations (not as shapes.py does)
NAMES = r'''
import json, sys, typing
sys.path.insert(0, sys.argv[1])
from server import main, route_policy

def fields(annotation, prefix, out, seen):
    if isinstance(annotation, type) and hasattr(annotation, "model_fields"):
        if annotation in seen:
            return
        decorators = annotation.__pydantic_decorators__
        for name in (*decorators.field_validators, *decorators.model_validators):
            out.append(["validator", f"{annotation.__name__}.{name}"])
        for name, info in annotation.model_fields.items():
            path = (prefix + "." if prefix else "") + (info.alias or name)
            out.append(["body", path])
            fields(info.annotation, path, out, seen | {annotation})
        return
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if origin is typing.Annotated:
        fields(args[0], prefix, out, seen)
    elif origin is list:
        fields(args[0], prefix + "[]", out, seen)
    elif origin is dict:
        fields(args[1], prefix + "{}", out, seen)
    elif origin is not typing.Literal:
        real = [a for a in args if a is not type(None)]
        for i, a in enumerate(real):
            choice = prefix + (f"|{i}" if len(real) > 1 else "")
            if choice != prefix:
                out.append(["body", choice])
            fields(a, choice, out, seen)

def params(dependant):
    for d in dependant.dependencies:
        yield from params(d)
    yield from (("path", p) for p in dependant.path_params)
    yield from (("query", p) for p in dependant.query_params)

out = []
for r in route_policy.api_routes(main.app):
    for method in sorted(r.methods):
        found = [[kind, p.alias] for kind, p in params(r.dependant)]
        if r.body_field is not None:
            fields(r.body_field.field_info.annotation, "", found, frozenset())
        out += [[method, r.path, *one] for one in found]
print(json.dumps(out))
'''


class Recording(unittest.TestCase):
    """The scenes recorded twice, once for all the tests here."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.first, cls.second = os.path.join(cls.tmp, "a"), os.path.join(cls.tmp, "b")
        cls.installs = os.path.join(cls.tmp, "installs")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:   # minutes each, so both at once
            for done in pool.map(lambda args: record(*args), [(cls.first, "--installs", cls.installs), (cls.second,)]):
                if done.returncode:
                    raise AssertionError(done.stdout[-2000:] + done.stderr[-4000:])

    def compared(self, a, b):
        return run("compare.py", a, b)

    def test_recording_twice_is_the_same(self):
        done = self.compared(self.first, self.second)
        self.assertEqual(done.returncode, 0, done.stdout[-3000:])
        for name in ("answers.json", "table.json"):
            with open(os.path.join(self.first, "ground", name), "rb") as a, \
                    open(os.path.join(self.second, "ground", name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)

    def test_the_committed_recording_is_the_servers(self):
        named = run("over_http.py", "--differences", SCENES, self.first)
        self.assertEqual(named.returncode, 0, named.stdout[-3000:] + named.stderr[-2000:])
        done = self.compared(SCENES, self.first)
        self.assertEqual(done.returncode, 0, done.stdout[-3000:])

    def test_the_committed_layer_is_small(self):
        sizes = [os.path.getsize(os.path.join(at, n)) for at, _, names in os.walk(HTTP) for n in names]
        self.assertLess(sum(sizes), LIMIT)

    def test_every_route_is_in_the_ground(self):
        from server import route_policy
        every = sorted(route_policy.DEMO)   # every route of the app: tests/test_demo_mode.py holds it to that
        steps = read(GROUND)["steps"]
        self.assertTrue(all(s["as"] == "*" for s in steps))
        asked = [(s["send"]["method"], s["route"]) for s in steps]
        self.assertEqual(sorted(set(asked)), every)
        self.assertLessEqual(max(asked.count(one) for one in every), 2)
        rows = [row for row in read(SCENES, "ground", "table.json") if not row[0].endswith("]")]
        self.assertEqual(len(rows), len(steps))
        self.assertEqual({len(row) for row in rows}, {1 + len(WHO)})

    def test_each_role_is_answered_as_itself(self):
        got = {step: answers for step, answers in table(SCENES, "ground")}
        status = lambda step: [a[0] for a in got[step]]   # noqa: E731
        self.assertEqual(status("GET /api/profiles/{pid}/data"), [401, 200, 200, 200, 404, 404])
        self.assertEqual(status("GET /api/users"), [401, 403, 403, 403, 403, 200])

    def test_every_role_below_a_routes_least_and_every_admin_gate_is_seen_refused(self):
        steps, _ = ground()
        unshown, ungated = [], []
        for route, (gate, least) in routes().items():
            if gate == "ADMIN":
                # no one signed out, no other role, and no admin without a second step
                if not any([a[i][0] for i in range(5)] == [401, 403, 403, 403, 403]
                           and [a[i][2] for i in range(1, 5)] == [NOT_ADMIN] * 3 + [NO_SECOND_STEP]
                           and a[5][0] != 401 and a[5][2] not in (NOT_ADMIN, NO_SECOND_STEP) for a in steps[route]):
                    ungated.append(route)
            if not least:
                continue
            asked = steps[route]
            lower = [WHO.index(who) for who, rank in RANK.items() if rank < RANK[least]]
            shown = all(any(a[i][0] == 403 for a in asked) for i in lower)
            # someone the profile isn't shared with is told there is no such profile: the role was asked
            shown = shown and any(a[WHO.index(who)][2] == {"detail": "No such profile."}
                                  for a in asked for who in ("admin-one-step", "admin"))
            if not shown:
                unshown.append(route)
        self.assertEqual(sorted(unshown), sorted(r for r in UNSHOWN if routes()[r][1]))
        self.assertEqual(sorted(ungated),
                         sorted(r for r, why in UNSHOWN.items() if routes()[r][0] == "ADMIN" and why == CONNECTIONS))

    def test_the_three_sign_in_gates_are_told_apart(self):
        asked = {"ANY": "/api/me", "SETTLED": "/api/me/passkeys", "USER": "/api/uploads/limits"}
        for gate, path in asked.items():
            self.assertEqual(routes()["GET", path][0], gate, path)
        got = {step: (answers[0][0], answers[0][2].get("detail")) for step, answers in table(SCENES, "gates")}
        ok, change, second = (200, None), (403, "password_change_required"), (403, "two_factor_required")
        for who, answered in (("must-change", (ok, change, change)), ("no-second-step", (ok, ok, second))):
            self.assertEqual(tuple(got[f"GET {path} as {who}"] for path in asked.values()), answered, who)

    def test_every_body_is_sent_in_its_wrong_forms(self):
        _, forms = ground()
        said = {label.rsplit(" [", 1)[1][:-1].rsplit(" ", 1)[-1] for label, _ in forms}
        self.assertEqual(said, {"missing", "null", "wrong-type", "number-as-text", "true-as-number", "too-long",
                                "too-short", "too-big", "too-small", "no-pattern", "text", "fraction", "whole-float",
                                "too-many-digits", "yes", "nan", "extra-field", "lone-surrogate", "cut-short",
                                "100-levels", "101-levels", "too-many-in-all"})

    def test_a_body_of_100_levels_is_taken_and_101_are_not(self):
        _, forms = ground()
        taken = [a for label, a in forms if label.endswith("100-levels]")]
        refused = [a for label, a in forms if label.endswith("101-levels]")]
        self.assertTrue(taken)
        self.assertEqual(len(taken), len(refused))
        said = {"detail": "That request is nested too deeply to be read."}
        self.assertNotIn(said, [a[2] for a in taken])
        self.assertEqual({(a[0], json.dumps(a[2])) for a in refused}, {(400, json.dumps(said))})

    def test_every_field_parameter_and_validator_is_in_the_shapes(self):
        with tempfile.TemporaryDirectory() as work:
            os.mkdir(os.path.join(work, "tmp"))
            done = subprocess.run([sys.executable, "-s", "-P", "-B", "-c", NAMES, ROOT], env=recorder._env(work, "UTC"),
                                  cwd=work, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        rows = shapes()[1:]
        there = {(r[0], r[1], r[2], r[3]) for r in rows}
        validators = {(r[0], r[1], limit.partition("=")[2]) for r in rows for limit in r[7].split() if
                      limit.startswith("validator=")}
        wanted = json.loads(done.stdout)
        self.assertGreater(len(wanted), 500)
        missing = [w for w in wanted if (tuple(w[:2]) + (w[3],) not in validators if w[2] == "validator"
                                         else tuple(w) not in there)]
        self.assertEqual(missing, [])

    def test_every_kind_of_refusal_is_recorded(self):
        seen = set()
        for _, answers in table(SCENES, "ground"):
            for status, _, body in answers:
                if status == 422 and isinstance(body.get("detail"), list):
                    seen.update(error["type"] for error in body["detail"])
        possible = set()
        for row in shapes()[1:]:
            possible |= kinds(row)
        self.assertEqual(sorted(possible - seen), sorted(NOT_SEEN))

    def test_no_secret_is_in_a_recording(self):
        secrets = [recorder.PASSWORD, over_http.TOTP, base64.b64encode(recorder.KEY).decode(),
                   base64.b64encode(recorder.PEPPER).decode(), recorder.KEY.hex(), recorder.PEPPER.hex()]
        for out in (SCENES, self.first):
            for at, _, names in os.walk(out):
                for name in names:
                    with open(os.path.join(at, name), encoding="ascii") as f:
                        text = f.read()
                    for secret in secrets:
                        self.assertNotIn(secret, text, name)
        # a sign-in's cookie is named, its token a placeholder
        cookies = [h["set-cookie"] for _, _, h, _ in read(SCENES, "ground", "answers.json") if "set-cookie" in h]
        self.assertTrue(cookies)
        for line in "\n".join(cookies).split("\n"):
            self.assertRegex(line, r'^[A-Za-z_-]+=(<t\d+>|""|);')

    def test_what_was_sent_is_recorded(self):
        def sent(scene):
            return [one for _, got in read(self.first, scene, "received.json") for one in got]

        def asked(scene):
            return {(one["to"], one["method"]) for one in sent(scene)}
        signed = sent("offsite")
        self.assertEqual({("s3", "PUT"), ("s3", "GET"), ("s3", "DELETE"), ("webdav", "PUT"), ("webdav", "PROPFIND"),
                          ("webdav", "MOVE"), ("webdav", "GET"), ("webdav", "DELETE")}, asked("offsite"))
        for one in signed:
            headers = {name.lower(): value for name, value in one["headers"]}
            if one["to"] == "s3":
                self.assertRegex(headers["authorization"], r"^AWS4-HMAC-SHA256 .*Signature=<signature>$", one["path"])
        texts = {one["body"] for one in sent("notify")}
        kinds = ("a test notification", "a dose is due", "new records", "is running low", "a supply is running low")
        for kind in kinds:
            self.assertTrue(any(kind in text for text in texts), kind)
        token = [one["body"] for one in sent("provider") if one["path"].endswith("/token")]
        verifiers = [t["code_verifier"] for t in token]
        # each sign-in's own, numbered as first seen
        self.assertEqual(verifiers, [f"<code-verifier-{n}>" for n in range(1, len(verifiers) + 1)])
        self.assertGreater(len(verifiers), 5)
        # the proxy asked for a tunnel, and what went through it
        self.assertEqual({("proxy", "CONNECT"), ("proxy", "GET"), ("proxy", "SOCKS5")}, asked("outside"))
        for scene in ("outside", "notify", "offsite", "provider"):
            answered = {one["answered"] for one in sent(scene)}
            self.assertTrue({"dropped", 302} <= answered, (scene, answered))
        sealed = [one["body"] for one in signed if isinstance(one["body"], dict) and "sealed" in one["body"]]
        self.assertTrue(sealed)
        for body in sealed:
            self.assertTrue(body["opens"], body)
        self.assertIn("sanguity.db", [name for body in sealed for name in body.get("files", ())])
        uploads = read(self.first, "receiver", "summaries.json")
        self.assertGreaterEqual(len(uploads), 60)
        labels = [row[0] for row in read(self.first, "receiver", "table.json")]
        self.assertEqual([label for label, _ in uploads if label in labels], labels)   # (a restart answers nothing)
        self.assertTrue(any(name.startswith("public/") for _, entry in uploads for name in entry))
        answered = {row[0]: row[1] for row in table(self.first, "receiver")}
        for label, entry in uploads:   # what was kept of each: archived where it was taken, nothing where refused
            if label in answered and answered[label][0][0] != 200:
                self.assertNotIn("archived", entry, label)
        self.assertGreater(sum(len(entry.get("archived", ())) for _, entry in uploads), 40)
        self.assertTrue(any("removed" in entry or "kept" in entry for _, entry in uploads))

    def test_another_seed_records_the_same(self):
        out = os.path.join(self.tmp, "seeded")
        done = record(out, "--seed", "2", "--scene", "[!g]*")
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-4000:])
        for scene in sorted(os.listdir(out)):
            if not os.path.isdir(os.path.join(out, scene)):
                continue
            for name in sorted(os.listdir(os.path.join(out, scene))):
                with open(os.path.join(out, scene, name), "rb") as a, open(os.path.join(self.first, scene, name), "rb") as b:
                    one = a.read()
                    self.assertTrue(one == b.read(), f"{scene}/{name}")
                # a header of a sealed body that isn't the body's own
                self.assertNotIn(b"<another", one, f"{scene}/{name}")

    def test_every_name_a_reader_fills_is_given(self):
        scenes = [n for n in os.listdir(self.installs) if os.path.exists(os.path.join(self.first, n, "received.json"))]
        self.assertEqual(sorted(scenes), ["notify", "offsite", "outside", "provider"])
        fakes_names = {"ntfy", "s3", "webdav", "provider", "proxy", "socks", *fakes.SECRETS}
        for scene in scenes:
            install = os.path.join(self.installs, scene)
            cookies = read(install, "cookies.json")
            given = {"pid", *fakes_names, *(f"cookie_{who}" for who in cookies["cookies"])}
            for one in read(install, "requests.json"):
                if one.get("do") == "authorize":
                    self.assertIn(one["url"].strip("{}"), given, one["label"])
                    given |= {"code", "state"}
                if "unfilled" not in one:
                    continue
                unfilled = one["unfilled"]
                text = " ".join([unfilled["path"], base64.b64decode(unfilled["body"]).decode("utf-8", "replace"),
                                 *unfilled["headers"].values()])
                used = set(re.findall(r"\{([a-z][a-z_0-9]*)\}", text)) - {"n"}
                self.assertTrue(used <= given, f"{scene} {one['label']}: {used - given} not given")
                given |= {*one["keep"], *one.get("keep_cookie", ())}

    def test_a_secret_sent_is_named_never_shown(self):
        spelled = [way for value in fakes.SECRETS.values()
                   for way in (value, urllib.parse.quote_plus(value), base64.b64encode(value.encode()).decode())]
        texts = {}
        for out in (SCENES, self.first, self.installs):
            for at, folders, names in os.walk(out):
                if "data" in folders and out == self.installs:
                    folders.remove("data")   # the server's own folder: sealed with the recorder's public key
                for name in names:
                    with open(os.path.join(at, name), encoding="utf-8") as f:
                        texts[os.path.join(at, name)] = f.read()
                    if name == "requests.json":
                        for i, one in enumerate(json.loads(texts[os.path.join(at, name)])):
                            body = base64.b64decode(one.get("body", "")).decode("utf-8", "replace")
                            texts[f"{at} request {i}"] = body
        for where, text in texts.items():
            # never the value in what a failure says
            self.assertFalse(any(way in text for way in spelled), f"a secret is shown in {where}")
        for scene, names in (("offsite", ("s3_key_id", "webdav_password")), ("notify", ("ntfy_token",)),
                             ("provider", ("oidc_secret",)), ("outside", ("proxy_password",))):
            with open(os.path.join(self.first, scene, "received.json"), encoding="ascii") as f:
                got = f.read()
            for name in names:
                self.assertIn(f"<{name}>", got, scene)

    def test_a_changed_answer_is_found(self):
        altered = os.path.join(self.tmp, "altered")
        shutil.copytree(SCENES, altered)
        path = os.path.join(altered, "ground", "answers.json")
        with open(path, encoding="ascii") as f:
            text = f.read()
        self.assertIn('"content-type":"application/json"', text)
        with open(path, "w", encoding="ascii") as f:
            f.write(text.replace('"content-type":"application/json"', '"content-type":"text/plain"', 1))
        done = self.compared(SCENES, altered)
        self.assertEqual(done.returncode, 1, done.stdout[-2000:])
        self.assertIn("content-type", done.stdout)

    def test_a_changed_answer_is_named_by_its_route_and_statuses(self):
        altered = os.path.join(self.tmp, "renamed")
        shutil.copytree(SCENES, altered)
        rows = read(altered, "ground", "table.json")
        answers = read(altered, "ground", "answers.json")
        row = next(r for r in rows if r[0] == "GET /api/users")
        old = next(a for a in answers if a[0] == row[4])
        answers.append(["0000000000", 200, *old[2:]])
        row[4] = "0000000000"
        for name, value in (("table", rows), ("answers", answers)):
            with open(os.path.join(altered, "ground", name + ".json"), "w", encoding="ascii") as f:
                json.dump(value, f)
        done = run("over_http.py", "--differences", SCENES, altered)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["ground: GET /api/users, as owner: 403 -> 200"])

    def test_a_changed_order_and_false_for_zero_are_found(self):
        def reordered(body):
            return dict(reversed(body.items()))

        def zero(body):
            return {k: 0 if v is False else v for k, v in body.items()}
        ident = next(r for r in read(SCENES, "ground", "table.json") if r[0] == "GET /api/setup")[1]
        for change in (reordered, zero):
            altered = os.path.join(self.tmp, change.__name__)
            shutil.copytree(SCENES, altered)
            answers = read(altered, "ground", "answers.json")
            answer = next(a for a in answers if a[0] == ident)
            before, answer[3] = json.dumps(answer[3]), change(answer[3])
            self.assertNotEqual(json.dumps(answer[3]), before)
            with open(os.path.join(altered, "ground", "answers.json"), "w", encoding="ascii") as f:
                json.dump(answers, f)
            done = run("over_http.py", "--differences", SCENES, altered)
            self.assertEqual(done.returncode, 1, change.__name__ + done.stderr)
            self.assertIn("ground: GET /api/setup, as nobody: 200, its body differ", done.stdout.splitlines())

    def test_the_install_and_each_request_are_written_for_another_server(self):
        folder = os.path.join(self.installs, "ground")
        cookies = read(folder, "cookies.json")
        self.assertEqual(sorted(cookies["cookies"]), sorted(WHO[1:]))
        self.assertTrue(os.path.isfile(os.path.join(folder, "data", "sanguity.db")))
        requests = read(folder, "requests.json")
        rows = read(SCENES, "ground", "table.json")
        self.assertEqual([r["label"] for r in requests], [row[0] for row in rows for _ in row[1:]])
        one = requests[1]
        self.assertEqual((one["as"], one["method"], one["path"], one["headers"]["host"]),
                         ("viewer", "GET", "/api/setup", "localhost"))
        self.assertEqual(one["headers"]["cookie"], cookies["cookies"]["viewer"])
        self.assertTrue(all(base64.b64decode(r["body"], validate=True) is not None for r in requests))
        self.assertEqual((one["step"], one["apart"], one["keep"], one["unfilled"]["path"]), (1, True, {}, "/api/setup"))
        # what the recorder set the server's environment to, with no path of this machine
        environment = read(folder, "environment.json")
        self.assertEqual((environment["SANGUITY_DATA"], environment["SANGUITY_KEY_FILE"], environment["TZ"]),
                         ("<data>", "<data>/keys/data_key", "UTC"))
        self.assertEqual(sorted(environment), sorted(
            k for k in recorder._env("<data>", "UTC") if k.startswith("SANGUITY_") or k in ("LANG", "LC_ALL", "TZ", "TMPDIR")))
        self.assertEqual([v for v in environment.values() if "/" in v and not v.startswith("<data>/")], [])

    def test_the_shapes_are_the_models(self):
        out = os.path.join(self.tmp, "shapes.tsv")
        done = run("shapes.py", "--code", ROOT, "--out", out, "--any-versions")
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        with open(out, encoding="utf-8") as f, open(os.path.join(HTTP, "shapes.tsv"), encoding="utf-8") as g:
            made = f.read()
            self.assertEqual(g.read(), made)
        rows = shapes()
        self.assertEqual(rows[0], ["method", "path", "in", "field", "type", "needed", "default", "limits"])
        for row in (["POST", "/api/profiles/{pid}/summary/lab-day", "body", "day", "str", "yes", "", "max_length=10"],
                    ["GET", "/api/diagnostic", "query", "errors", "int", "no", "0", "ge=0 le=1"],
                    ["PUT", "/api/profiles/{pid}/medications/supply", "body", "usual_days|0", "int", "yes", "", "strict"]):
            self.assertIn(row, rows)


def kinds(row):
    """The kinds of refusal pydantic has for one row of shapes.tsv."""
    kind, limits = row[4].removesuffix("|null"), dict(x.partition("=")[::2] for x in row[7].split())
    lax = "strict" not in limits
    out = {"str": {"string_type"}, "int": {"int_type", "finite_number"}, "float": {"float_type"}, "bool": {"bool_type"},
           "list": {"list_type"}, "dict": {"dict_type"}, "literal": {"literal_error"}}.get(kind, set())
    if kind == "int" and lax:
        out |= {"int_parsing", "int_from_float", "int_parsing_size"}
    if kind in ("float", "bool") and lax:
        out |= {f"{kind}_parsing"}
    if row[2] != "body":   # a path's or a query's value is always text
        out -= {"int_type", "float_type", "bool_type", "string_type", "finite_number", "int_from_float"}
    words = "string" if kind == "str" else None
    for limit, said in (("min_length", "too_short"), ("max_length", "too_long")):
        if limit in limits:
            out.add(f"{words}_{said}" if words else said)
    for limit, said in (("ge", "greater_than_equal"), ("le", "less_than_equal"), ("pattern", "string_pattern_mismatch"),
                        ("validator", "value_error"), ("extra", "extra_forbidden")):
        if limit in limits:
            out.add(said)
    if kind[:1].isupper():
        out.add("model_attributes_type")
    if row[5] == "yes" and row[2] != "path" and not row[3].endswith(("]", "}")) and "|" not in row[3]:
        out.add("missing")
    return out


class Written(unittest.TestCase):
    """What an answer is written as."""

    def entry(self, body, path="/api/x", headers=None, status=200, work="/tmp/rec-abcdefgh"):
        raw = json.dumps(body).encode() if body is not None else b""
        said = {"content-type": "application/json", "content-length": str(len(raw)), "date": "x", **(headers or {})}
        return over_http.entry(status, said, raw, over_http.Names(["f" * 32]), work, path)

    def test_the_work_folders_length_is_not_counted(self):
        one = self.entry({"at": "/tmp/rec-abcdefgh/data"})
        two = self.entry({"at": "/somewhere/much/longer/rec-abcdefgh/data"}, work="/somewhere/much/longer/rec-abcdefgh")
        self.assertEqual(one, two)
        self.assertEqual(one[2], {"at": "<data>/data"})
        self.assertEqual(one[1]["content-length"], str(len(json.dumps({"at": "<data>/data"}))))

    def test_only_a_name_map_that_has_no_order_is_sorted(self):
        body = {"b": 1, "a": 2, "names": {"z": 1, "y": 2}}
        self.assertEqual(list(self.entry(body)[2]), ["b", "a", "names"])
        self.assertEqual(list(self.entry(body)[2]["names"]), ["z", "y"])
        for path in ("/api/lab-test-pages", "/api/explanations"):
            got = self.entry(body, path)[2]
            self.assertEqual((list(got), list(got["names"])), (["b", "a", "names"], ["y", "z"]), path)

    def test_what_is_drawn_and_too_short_to_name_is_masked(self):
        got = self.entry({"masked": "\u2022\u2022\u2022\u2022aB9z", "words": ["one"], "positions": [3], "expires": 7},
                         headers={"set-cookie": 'a=""; expires=Sat, 02 Jan 2027 05:51:59 GMT; Path=/'})
        self.assertEqual(got[2], {"masked": "\u2022\u2022\u2022\u2022<tail>", "words": ["<word>"],
                                  "positions": ["<n>"], "expires": "<n>"})
        self.assertEqual(got[1]["set-cookie"], 'a=""; expires=<date>; Path=/')
        self.assertEqual(got[1]["content-length"], "*")

    def test_the_usual_headers_are_left_out_and_a_missing_one_said(self):
        got = self.entry({}, headers={"cache-control": "no-store", "x-frame-options": "SAMEORIGIN"})[1]
        self.assertNotIn("cache-control", got)
        self.assertEqual(got["x-frame-options"], "SAMEORIGIN")
        self.assertIsNone(got["x-robots-tag"])
        self.assertNotIn("date", got)

    def test_the_accounts_an_answer_says_the_server_runs_as_are_held(self):
        from server import general
        before, usage, machine = general.os, shutil.disk_usage, over_http.platform.machine
        version, label = over_http.sqlite3.sqlite_version, general._checkout_label
        try:
            over_http._held()
            self.assertEqual((general.os.getuid(), general.os.getgid()), (1000, 1000))
            self.assertIs(general.os.path, os.path)
        finally:
            general.os, shutil.disk_usage, over_http.platform.machine = before, usage, machine
            over_http.sqlite3.sqlite_version, general._checkout_label = version, label


TINY = {"install": "people", "now": "2026-11-15T12:00:00Z", "steps": [
    {"as": "owner", "send": {"method": "POST", "path": "/api/profiles/{pid}/calendar", "json": {}},
     "keep": {"feed": "/feed/id"}},
    {"as": "owner", "send": {"method": "GET", "path": "/api/profiles/{pid}/calendar"}},
    {"as": "owner", "send": {"method": "DELETE", "path": "/api/profiles/{pid}/calendar/{feed}"}},
    {"as": "owner", "send": {"method": "POST", "path": "/api/login", "file": "recorder-http.txt",
                             "headers": {"x-sanguity": None}}},
    {"as": "nobody", "send": {"method": "GET", "path": "/api/%73etup"}}]}
APART = {"install": "people", "now": "2026-11-15T12:00:00Z", "apart": True, "steps": TINY["steps"][:2]}


# a feed's address holds a random token; a later step asks it, and another sends it in a body
FEED = {"install": "people", "now": "2026-11-15T12:00:00Z", "steps": [
    {"as": "owner", "send": {"method": "POST", "path": "/api/profiles/{pid}/calendar", "json": {}},
     "keep": {"feed": "/feed/id", "address": "/path"}},
    {"as": "owner", "send": {"method": "GET", "path": "/api/profiles/{pid}/calendar"}},
    {"as": "nobody", "send": {"method": "GET", "path": "/{address}"}},
    {"as": "nobody", "send": {"method": "POST", "path": "/api/login",
                              "json": {"username": "nobody-here", "password": "{address}"}}},
    {"as": "owner", "send": {"method": "DELETE", "path": "/api/profiles/{pid}/calendar/{feed}"}},
    {"as": "nobody", "send": {"method": "GET", "path": "/{address}"}}]}
# python -m server with the clock where the scene's stands: tools/recorder/scenes/README.md's hook for it
HOOKED = r'''
import runpy, sys
sys.path.insert(0, sys.argv[1])
from server import clock, db
instant = float(sys.argv[2])
clock.time, db.now = lambda: instant, lambda: int(instant)
runpy.run_module("server", run_name="__main__", alter_sys=True)
'''


def replayed(install, now, work):
    """[(the request as sent, its answer as a recording writes it)] of a real server started on a copy of what
    --installs wrote for a scene that isn't "apart", each {name} filled from this server's own answers."""
    data = os.path.join(work, "data")
    shutil.copytree(os.path.join(install, "data"), data)
    os.mkdir(os.path.join(data, "tmp"))
    env = {k: v.replace("<data>", data) for k, v in read(install, "environment.json").items()}
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env.update(PATH=os.environ["PATH"], HOST="127.0.0.1", PORT=str(port))
    instant = datetime.datetime.fromisoformat(now.replace("Z", "+00:00")).timestamp()
    kept, out = {"pid": read(install, "cookies.json")["pid"]}, []

    def asked(method, path, headers, body):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                connection.putheader(name, value)
            if "content-type" in headers:
                connection.putheader("content-length", str(len(body)))
            connection.endheaders(body or None)
            answer = connection.getresponse()
            return answer.status, {k.lower(): v for k, v in answer.getheaders()}, answer.read()
        finally:
            connection.close()

    def filled(text, written=str):
        for name, value in kept.items():
            text = text.replace("{%s}" % name, written(value))
        return text
    with open(os.path.join(work, "server.log"), "w+") as log:
        server = subprocess.Popen([sys.executable, "-s", "-P", "-B", "-c", HOOKED, ROOT, str(instant)], env=env, cwd=work,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 60
            while True:
                try:
                    asked("GET", "/api/healthz", {"host": "localhost"}, b"")
                    break
                except OSError:
                    if server.poll() is not None or time.monotonic() > deadline:
                        log.seek(0)
                        raise AssertionError("no server: " + log.read()[-3000:])
                    time.sleep(0.1)
            for one in read(install, "requests.json"):
                unfilled = one["unfilled"]
                path = filled(unfilled["path"])
                headers = {name: filled(value) for name, value in unfilled["headers"].items()}
                body = filled(base64.b64decode(unfilled["body"]).decode("utf-8"),
                              lambda value: json.dumps(str(value))[1:-1]).encode("utf-8")
                status, said, raw = asked(one["method"], path, headers, body)
                for name, pointer in one["keep"].items():
                    kept[name] = over_http.pointed(json.loads(raw), pointer)
                out.append(({"path": path, "body": body}, over_http.entry(
                    status, said, raw, over_http.Names(()), data, path.partition("?")[0])))
        finally:
            server.terminate()
            try:
                server.wait(30)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    return out


class Scenes(unittest.TestCase):
    def scenes(self, tmp, *extra, **named):
        scenes, out, fixtures = (os.path.join(tmp, n) for n in ("scenes", "out", "fixtures"))
        os.makedirs(scenes)
        os.makedirs(fixtures)
        with open(os.path.join(fixtures, "recorder-http.txt"), "w", encoding="ascii") as f:
            f.write("fictional")
        for name, scene in named.items():
            with open(os.path.join(scenes, name + ".json"), "w", encoding="ascii") as f:
                json.dump(scene, f)
        done = run("over_http.py", "--code", ROOT, "--fixtures", fixtures, "--out", out, "--scenes", scenes,
                   "--any-versions", *extra)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr[-4000:])
        return out

    def test_a_scene_keeps_what_one_step_gave_for_the_next_unless_each_is_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.scenes(tmp, tiny=TINY, apart=APART)
            made, listed, deleted, refused, decoded = [answers[0] for _, answers in table(out, "tiny")]
            self.assertEqual([made[0], deleted[0], refused[0], decoded[0]], [200, 200, 403, 200])
            # the feed made is the one listed (and then deleted, by the id kept from it)
            self.assertEqual(made[2]["feed"]["id"], listed[2]["mine"]["id"])
            self.assertRegex(made[2]["path"], r"<t\d+>")
            self.assertEqual(read(out, "tiny", "case.json")["files"], ["recorder-http.txt"])
            made, listed = [answers[0] for _, answers in table(out, "apart")]
            self.assertEqual((made[0], listed[2]["mine"]), (200, None))


    def test_another_server_is_held_to_a_kept_random_value_from_the_requests_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            installs = os.path.join(tmp, "installs")
            out = self.scenes(tmp, "--installs", installs, feed=FEED)
            install = os.path.join(installs, "feed")
            requests = read(install, "requests.json")
            self.assertEqual([r["step"] for r in requests], [1, 2, 3, 4, 5, 6])
            self.assertEqual([r["apart"] for r in requests], [False] * 6)
            self.assertEqual(requests[0]["keep"], FEED["steps"][0]["keep"])
            self.assertEqual(requests[2]["unfilled"]["path"], "/{address}")
            self.assertIn(b"{address}", base64.b64decode(requests[3]["unfilled"]["body"]))
            os.mkdir(os.path.join(tmp, "second"))
            answered = replayed(install, FEED["now"], os.path.join(tmp, "second"))
            # its token is its own, and was sent where the recorder's had been
            self.assertNotEqual(answered[2][0]["path"], requests[2]["path"])
            self.assertNotEqual(answered[3][0]["body"], base64.b64decode(requests[3]["body"]))
            names = {}
            for (label, recorded), (_, got) in zip(table(out, "feed"), answered, strict=True):
                self.matches(recorded[0], got, names, label)
            self.assertEqual([got[0] for _, got in answered], [200, 200, 200, 401, 200, 404])

    def matches(self, recorded, got, names, label):
        """got is the recorded answer, its headers in any order, with this server's own value wherever the recording
        has <tN>: the same one each time."""
        text = lambda a: json.dumps([a[0], dict(sorted(a[1].items())), a[2]])   # noqa: E731
        parts = re.split(r"<t(\d+)>", text(recorded))
        pattern, new = re.escape(parts[0]), set()
        for number, after in zip(parts[1::2], parts[2::2]):
            if number in names:
                pattern += re.escape(names[number])
            elif number in new:
                pattern += f"(?P=t{number})"
            else:
                new.add(number)
                pattern += f"(?P<t{number}>[A-Za-z0-9_-]+)"
            pattern += re.escape(after)
        found = re.fullmatch(pattern, text(got))
        self.assertTrue(found, f"{label}: recorded {text(recorded)}, answered {text(got)}")
        names.update({number: found[f"t{number}"] for number in new})

    def test_a_used_installs_folder_is_refused_in_words_before_anything_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            installs, out = os.path.join(tmp, "installs"), os.path.join(tmp, "out")
            os.makedirs(os.path.join(installs, "ground"))
            done = run("over_http.py", "--code", ROOT, "--fixtures", FIXTURES, "--out", out, "--installs", installs,
                       "--any-versions")
            self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
            self.assertEqual(done.stderr, "Not recording: --installs is there already and isn't an empty folder.\n")
            self.assertFalse(os.path.exists(out))

    def test_one_folder_for_the_installs_and_the_recording_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            both = os.path.join(tmp, "both")
            os.mkdir(both)
            done = run("over_http.py", "--code", ROOT, "--fixtures", FIXTURES, "--out", both, "--installs", both,
                       "--any-versions")
            self.assertEqual(done.returncode, 2, done.stdout[-2000:] + done.stderr[-2000:])
            self.assertEqual(done.stderr, "Not recording: --installs and --out are the same folder: the recording and "
                                          "the installs would be mixed.\n")
            self.assertEqual(os.listdir(both), [])


class Fakes(unittest.TestCase):
    """The two fakes that are the recorder's own, and the guard of a scene's process."""

    def test_the_provider_takes_a_right_code_once_and_refuses_the_rest(self):
        provider = fakes.Provider(lambda: 1_000_000)
        provider.start()
        self.addCleanup(provider.server.server_close)
        self.addCleanup(provider.server.shutdown)
        verifier = "a" * 43
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        code, state = provider.authorize(f"{provider.issuer}/auth?state=s&nonce=n&redirect_uri=r&code_challenge={challenge}")
        self.assertEqual(state, "s")
        form = {"code": code, "redirect_uri": "r", "code_verifier": verifier, "client_id": fakes.CLIENT_ID,
                "client_secret": fakes.SECRETS["oidc_secret"]}
        self.assertEqual(provider.exchange({**form, "client_secret": "no"}, None)[0], 401)
        status, said = provider.exchange(form, None)
        self.assertEqual(status, 200)
        claims = json.loads(base64.urlsafe_b64decode(said["id_token"].split(".")[1] + "=="))
        self.assertEqual((claims["nonce"], claims["iat"], claims["iss"]), ("n", 1_000_000, provider.issuer))
        self.assertEqual(provider.exchange(form, None), (400, {"error": "invalid_grant"}))
        code, _ = provider.authorize(f"{provider.issuer}/auth?redirect_uri=r&code_challenge={challenge}")
        self.assertEqual(provider.exchange({**form, "code": code, "code_verifier": "b" * 43}, None)[0], 400)
        provider.down = True
        connection = http.client.HTTPConnection(provider.host, timeout=10)
        self.addCleanup(connection.close)
        for method in ("GET", "POST"):
            connection.request(method, provider.PATH + "/token", b"")
            answer = connection.getresponse()
            answer.read()
            self.assertEqual(answer.status, 503, method)

    def test_the_proxy_goes_no_further_unless_it_is_the_far_host(self):
        sink = fakes.Sink()
        proxy = fakes.Proxy(sink)
        proxy.start()
        self.addCleanup(proxy.stop)

        def asked(context=None):
            connection = http.client.HTTPSConnection(*proxy.host.split(":"), timeout=10, context=context)
            connection.set_tunnel("api.github.com", 443)
            try:
                connection.request("GET", "/releases")
                return json.loads(connection.getresponse().read())
            finally:
                connection.close()
        with self.assertRaisesRegex(OSError, "403"):
            asked()
        with unittest.mock.patch.dict(os.environ):
            proxy.trust()
            proxy.fault = {"kind": "pass", "times": 1}
            self.assertEqual(asked(ssl.create_default_context())["tag_name"], "v9.9.9")
        self.assertEqual([(one["method"], one["answered"]) for one in sink.take()],
                         [("CONNECT", 403), ("CONNECT", 200), ("GET", 200)])
        folders = list(proxy.folders)
        proxy.stop()
        self.assertEqual([os.path.exists(folder) for folder in folders], [False])

    def test_an_answer_ends_the_connection_though_the_client_sent_more(self):
        proxy = fakes.Proxy(fakes.Sink())
        proxy.start()
        self.addCleanup(proxy.stop)
        with socket.create_connection(("127.0.0.1", proxy.sock.getsockname()[1]), timeout=10) as client:
            client.sendall(b"CONNECT api.github.com:443 HTTP/1.1\r\n\r\nwhat a client sends on")
            got = b""
            while more := client.recv(100):   # (a reset would raise)
                got += more
        self.assertTrue(got.startswith(b"HTTP/1.1 403 "), got)

    def test_a_request_a_fake_drops_is_told_before_the_connection_goes(self):
        world = fakes.World(["webdav"], lambda: 1_000_000)
        self.addCleanup(world.stop)
        world.set("webdav", {"lose_put_answer": 1})
        fake = world.fakes["webdav"]
        connection = http.client.HTTPConnection(fake.host, timeout=10)
        self.addCleanup(connection.close)
        auth = base64.b64encode(f"{fakes.WEBDAV_USER}:{fakes.SECRETS['webdav_password']}".encode()).decode()
        with self.assertRaises((http.client.RemoteDisconnected, ConnectionResetError)):
            connection.request("PUT", urllib.parse.urlsplit(fake.url).path + "/copy", b"made up",
                               {"Authorization": "Basic " + auth})
            connection.getresponse()
        told = [(one["method"], one["answered"]) for one in world.sink.take()]
        self.assertEqual(told, [("PUT", "dropped")])

    def test_a_scenes_process_reaches_this_machine_alone(self):
        far = ("192.0.2.1", 443)
        for event, args in (("socket.connect", (None, far)), ("socket.sendto", (None, far)),
                            ("socket.sendmsg", (None, far)), ("socket.getaddrinfo", ("example.org", 443)),
                            ("socket.gethostbyname", ("example.org",)), ("socket.gethostbyaddr", ("192.0.2.1",)),
                            ("socket.getnameinfo", (far,))):
            with self.assertRaises(RuntimeError, msg=event):
                over_http._only_this_machine(event, args)
        over_http._only_this_machine("socket.connect", (None, ("127.0.0.1", 1)))
        over_http._only_this_machine("socket.sendmsg", (None, None))
        over_http._only_this_machine("socket.gethostbyaddr", ("127.0.0.1",))


class Workflow(unittest.TestCase):
    def test_the_image_records_the_layer_and_compares_it_with_the_committed_one(self):
        with open(os.path.join(ROOT, ".github", "workflows", "recorder.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('bash tools/recorder/in_image.sh "$IMAGE" "$RECORDINGS/http" --http', text)
        self.assertIn('compare.py tests/fixtures/recorded/http/scenes "$RECORDINGS/http"', text)
        self.assertIn('over_http.py --differences tests/fixtures/recorded/http/scenes "$RECORDINGS/http"', text)
        self.assertIn('bash tools/recorder/in_image.sh "$IMAGE" "$RECORDINGS/shapes" --shapes', text)
        self.assertIn('diff tests/fixtures/recorded/http/shapes.tsv "$RECORDINGS/shapes/shapes.tsv"', text)


if __name__ == "__main__":
    unittest.main()
