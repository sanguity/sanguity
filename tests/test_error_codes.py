#!/usr/bin/env python3
"""Named errors (server/said.py): an answer carries a code beside its sentence, so no page has to match the words. The
sign-in refusals by route, every code listed once, and the pages' matches on a sentence, which may only get fewer.

  python3 tests/test_error_codes.py
"""
import ast, atexit, glob, json, os, re, shutil, sys, tempfile, unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-codes-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), PUBLIC_ORIGINS="https://health.example.com/",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("data", "records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import FastAPI, HTTPException   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from server import main, passkeys, said   # noqa: E402
from tests.pagejs import DOM_PAGE, page_html, page_js   # noqa: E402
from tests.softkey import SoftKey   # noqa: E402

H = {"X-Sanguity": "1", "Origin": SoftKey.ORIGIN}
AGAIN = "That took too long. Enter your password again."


class Answer(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.add_exception_handler(said.Coded, said.answer)

        def refuse(e):
            e.headers = {"Retry-After": "5"}
            raise e
        app.get("/today")(lambda: refuse(HTTPException(401, "Not signed in.")))
        app.get("/coded")(lambda: refuse(said.Coded(401, "Not signed in.", "not_signed_in")))
        app.get("/field")(lambda: refuse(said.Coded(400, "Words.", "not_signed_in", "username")))
        self.c = TestClient(app)

    def test_coded_answer_keeps_detail(self):
        a, b = self.c.get("/today"), self.c.get("/coded")
        self.assertEqual((b.status_code, b.json()["detail"]), (a.status_code, a.json()["detail"]))
        self.assertEqual(b.json(), {**a.json(), "code": "not_signed_in"})
        drop = lambda r: {k: v for k, v in r.headers.items() if k != "content-length"}
        self.assertEqual(drop(b), drop(a))
        self.assertEqual(self.c.get("/field").json(), {"detail": "Words.", "code": "not_signed_in", "field": "username"})

    def test_no_field_when_none(self):
        self.assertNotIn("field", self.c.get("/coded").json())

    def test_more_is_added_to_the_answer(self):
        app = FastAPI()
        app.add_exception_handler(said.Coded, said.answer)

        def refuse():
            raise said.Coded(400, "Words.", "not_signed_in", more={"word": 3})
        app.get("/")(refuse)
        self.assertEqual(TestClient(app).get("/").json(), {"detail": "Words.", "code": "not_signed_in", "word": 3})
        self.assertEqual(said.Coded(400, "Words.", "not_signed_in", "u", more={"word": 3}).more, {"word": 3})

    def test_more_is_a_dict(self):
        for more in ([("word", 3)], [], "word", {"word"}):
            with self.subTest(more=more), self.assertRaises(TypeError):
                said.Coded(400, "Words.", "not_signed_in", more=more)

    def test_more_cant_replace_what_the_answer_says(self):
        for key in ("detail", "code", "field"):
            with self.subTest(key):
                with self.assertRaises(ValueError):
                    said.response(400, "Words.", more={key: "x"})
                e = said.Coded(400, "Words.", "not_signed_in", more={"word": 3})
                e.more[key] = "x"   # changed since it was raised
                with self.assertRaises(ValueError):
                    said.response(e.status_code, e.detail, e.code, e.field, more=e.more)

    def test_a_passkey_refusal_takes_its_code_by_name(self):
        with self.assertRaises(TypeError):
            passkeys.PasskeyError("Words.", 401, True, "took_too_long")


class SignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(main.app).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.c.__exit__(None, None, None)

    def refused(self, r, detail, code, status=401):
        self.assertEqual((r.status_code, r.json()), (status, {"detail": detail, "code": code}), r.text)

    def passkey(self, state=None):
        if state is None:
            state = self.c.post("/api/login/passkey/options", json={}, headers=H).json()["state"]
        unknown = {"id": "bm90LWhlcmU", "response": {}}
        return self.c.post("/api/login/passkey", json={"state": state, "credential": unknown}, headers=H)

    def test_each_sign_in_refusal_has_its_code(self):
        self.refused(self.c.get("/api/me"), "Not signed in.", "not_signed_in")
        self.refused(self.passkey(), passkeys.STALE, "passkey_unknown")
        self.refused(self.c.post("/api/login/code", json={"ticket": "gone", "code": "000000"}, headers=H),
                     AGAIN, "took_too_long_password")
        self.refused(self.passkey("gone"), "That took too long. Try again.", "took_too_long")

    def test_password_step_only_after_the_password_kind(self):
        ticket = {"ticket": "gone"}
        for r in (self.c.post("/api/login/passkey/options", json=ticket, headers=H),
                  self.c.post("/api/login/passkey", json={**ticket, "state": "x", "credential": {}}, headers=H)):
            self.refused(r, AGAIN, "took_too_long_password")
        self.assertEqual(self.passkey("gone").json()["code"], "took_too_long")

    def test_a_refusal_with_no_code_is_as_before(self):
        r = self.c.post("/api/login/passkey/options", json={}, headers={**H, "Origin": "http://testserver"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(list(r.json()), ["detail"])


def server_calls():
    for path in sorted(glob.glob(os.path.join(ROOT, "server", "**", "*.py"), recursive=True)):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                name = getattr(n.func, "attr", getattr(n.func, "id", None))
                yield f"{os.path.relpath(path, ROOT)}:{n.lineno}", name, n


# Each named sentence and its code. A sentence is its text, or the constant that holds it; any other expression as written.
SENTENCES = {"Not signed in.": "not_signed_in",
             "That took too long. Enter your password again.": "took_too_long_password",
             "That took too long. Try again.": "took_too_long",
             "STALE": "passkey_unknown"}
PHRASES = ("Not signed in", "That took too long.", "isn't registered here")


class Expr(str):
    """A sentence that isn't written at the call, as its expression is."""


def words_of(node):
    """A sentence as written at a call: one, or one of two. A literal or a named constant is itself; anything else (str(e),
    an f-string, a variable) is an Expr, which only the call knows."""
    if isinstance(node, ast.IfExp):
        return words_of(node.body) + words_of(node.orelse)
    if isinstance(node, ast.Constant):
        return [node.value]
    name = getattr(node, "attr", getattr(node, "id", ""))
    return [name if name.isupper() else Expr(ast.unparse(node))]


def codes_of(node):
    """A code as written: none, a string, or one of two; "?" for anything else."""
    if node is None:
        return [None]
    if isinstance(node, ast.IfExp):
        return codes_of(node.body) + codes_of(node.orelse)
    return [node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else "?"]


def said_at(name, call):
    """(the sentence's node, the code's node) of a call that refuses with a sentence, or None for another call."""
    arg = lambda i, k: call.args[i] if len(call.args) > i else next((x.value for x in call.keywords if x.arg == k), None)
    if name == "HTTPException":
        return arg(1, "detail"), None
    if name == "Refused":   # (a module's own refusal, when it names a code)
        code = next((x.value for x in call.keywords if x.arg == "code"), None)
        return (arg(0, "message"), code) if code is not None else None
    if name == "PasskeyError":
        return arg(0, "message"), arg(9, "code")   # (by name only)
    if name == "Coded" or name == "response" and ast.unparse(call.func) in ("said.response", "response"):
        return arg(1, "detail"), arg(2, "code")
    if name == "JSONResponse" and call.args and isinstance(call.args[0], ast.Dict):
        d = {getattr(k, "value", None): v for k, v in zip(call.args[0].keys, call.args[0].values)}
        return (d["detail"], d.get("code")) if "detail" in d else None
    return None


def passed_on(sentence, code):
    """A caught refusal answered with its own code (str(exc), exc.code), or said.py building what it was given."""
    if isinstance(code, ast.Attribute) and code.attr == "code":
        return any(isinstance(x, ast.Name) and x.id == code.value.id for x in ast.walk(sentence))
    return isinstance(code, ast.Name) and code.id == "code" and isinstance(sentence, ast.Name) and sentence.id == "detail"


def miscoded(tree):
    """[(line, why)] for the calls whose sentence and code don't go together."""
    wrong = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        at = said_at(getattr(n.func, "attr", getattr(n.func, "id", None)), n)
        if not at or at[0] is None or at[1] is not None and passed_on(*at):
            continue
        sentence, code = at
        words, codes = words_of(sentence), codes_of(code)
        if ast.unparse(n.func).endswith("JSONResponse") and not any(w in SENTENCES or any(p in w for p in PHRASES) for w in words):
            continue   # (the answers written out before codes had one home: demo_read_only, updating, demo_busy)
        if code is None or len(codes) == 1 and all(isinstance(w, Expr) for w in words):
            codes = codes * len(words)
        if len(words) != len(codes) or isinstance(code, ast.IfExp) and (
                not isinstance(sentence, ast.IfExp) or ast.dump(sentence.test) != ast.dump(code.test)):
            wrong.append((n.lineno, "the sentence and the code don't branch alike"))
            continue
        for w, c in zip(words, codes):
            if w not in SENTENCES and any(p in w for p in PHRASES):
                wrong.append((n.lineno, f"{w!r} isn't in SENTENCES"))
            elif isinstance(w, Expr):
                if c is not None and c not in said.CODES:
                    wrong.append((n.lineno, f"{c} isn't in CODES"))
            elif SENTENCES.get(w) != c:
                wrong.append((n.lineno, f"{w!r} says {c}, not {SENTENCES.get(w)}"))
    return wrong


class Codes(unittest.TestCase):
    def test_every_code_is_listed_once(self):
        with open(os.path.join(ROOT, "server", "said.py"), encoding="utf-8") as f:
            listed = next(n.value for n in ast.parse(f.read()).body
                          if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "CODES")
        keys = [k.value for k in listed.keys]
        self.assertEqual(len(keys), len(set(keys)), "a code listed twice")
        self.assertLessEqual(set(SENTENCES.values()), set(said.CODES), "SENTENCES names codes that are listed")

    def test_every_refusal_has_its_sentence_s_code(self):
        used = set()
        for path in sorted(glob.glob(os.path.join(ROOT, "server", "**", "*.py"), recursive=True)):
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            self.assertEqual(miscoded(tree), [], os.path.relpath(path, ROOT))
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    at = said_at(getattr(n.func, "attr", getattr(n.func, "id", None)), n)
                    if at and at[1] is not None and not ast.unparse(n.func).endswith("JSONResponse"):
                        used.update(codes_of(at[1]))
        self.assertEqual(used - {"?", None}, set(said.CODES), "every code in CODES is used")

    def test_it_finds_a_wrong_one(self):
        """(the check bites) wrong, missing, by position, one branch of two; and what it lets by"""
        again = '"That took too long. Enter your password again."'
        for src in (f'said.Coded(401, {again}, "took_too_long")', 'said.Coded(403, passkeys.STALE, "not_signed_in")',
                    'HTTPException(401, "Not signed in.")', 'PasskeyError("That took too long. Try again.", 401)',
                    'PasskeyError(STALE, 401, code="took_too_long")', 'said.response(401, "Not signed in.", "took_too_long")',
                    'said.response(401, "Not signed in.")', 'said.Coded(401, "Other words.", "not_signed_in")',
                    'said.Coded(401, "Other words.", which)', 'JSONResponse({"detail": "Not signed in."}, status_code=401)',
                    f'said.Coded(401, STALE if a else {again}, "passkey_unknown" if a else "took_too_long")',
                    f'said.Coded(401, STALE if a else {again}, "took_too_long_password" if a else "passkey_unknown")',
                    f'said.Coded(401, STALE if a else {again}, "passkey_unknown" if not a else "took_too_long_password")',
                    f'said.Coded(401, STALE if a else {again}, "passkey_unknown")',
                    'said.Coded(400, str(e), "nonsense", field)', 'said.Coded(400, str(e), which, field)',
                    'said.Coded(400, f"Not signed in.{x}", "not_signed_in")', 'said.Coded(400, OTHER_SAID, "not_signed_in")',
                    'Refused("Not signed in.", code="took_too_long")', 'net.Refused(str(e), code="nonsense")'):
            self.assertEqual(len(miscoded(ast.parse(src))) > 0, True, src)
        for src in ('said.Coded(401, "Not signed in.", "not_signed_in")', 'said.response(exc.status, str(exc), exc.code)',
                    'HTTPException(403, "Only an admin can do that.")',
                    'said.Coded(400, str(e), "took_too_long", field)', 'said.Coded(400, f"No {x}.", "took_too_long")',
                    'said.Coded(400, str(e) if a else why.words, "took_too_long")', 'Refused(str(e), code="took_too_long")',
                    'Refused("Not signed in.", 401)', 'Refused("Not signed in.", code="not_signed_in")', 'PasskeyError("The passkey didn\'t check out.", 401)',
                    f'said.Coded(401, STALE if a else {again}, "passkey_unknown" if a else "took_too_long_password")'):
            self.assertEqual(miscoded(ast.parse(src)), [], src)


# ---------------------------------------------------------------- the pages
RX = r"/(?![*/ ])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*"
STR = r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`"
OTHER = r"(?:" + STR + r"|\b[A-Z][A-Z0-9_]+\b)"
PART = r"(?:[^()\n]|\((?:[^()\n]|\([^()\n]*\))*\))"
TAKEN = r"(?:message|detail|said)"   # what a name can be taken from
ASSIGNED = r"\b([A-Za-z_$][\w$]*) *=(?![=>])[^=;,\n]*?\." + TAKEN + r"\b(?![\w$(])"


def names_taken(src):
    """The names a script assigns or destructures from .detail, .message or .said."""
    names = set(re.findall(ASSIGNED, src))
    for inside in re.findall(r"\{([^{}()\n]*)\} *=(?![=>])", src):
        names.update(new or old for old, new in re.findall(r"\b(" + TAKEN + r")\b(?: *: *([A-Za-z_$][\w$]*))?", inside))
    return names - {"detail", "said"}


def shapes(names):
    shown = r"(?:\.(?:message|detail|textContent|innerText)\b|\b(?:said|detail|why)\b"   # an error's words, as sent or shown
    if names:
        shown += r"|(?<![\w$.])(?:" + "|".join(map(re.escape, sorted(names))) + r")(?![\w$:])"
    shown += ")"
    expr = r"(?:[\w$?.\[\]]*)?" + shown + r"(?:\??\.(?:trim|toLowerCase)\(\))?(?: *\|\| *(?:\"\"|''))?\)?"
    args = r"\(" + PART + r"*?" + shown + PART + r"*\)"
    return [r"(?:" + RX + r"|\b[\w$]+)\.(?:test|exec)" + args,
            r"new RegExp\(" + PART + r"*\)\.(?:test|exec)" + args,
            r"\(?" + expr + r"\??\.(?:match|matchAll|search|includes|startsWith|endsWith|indexOf)\((?:" + RX + "|" + OTHER + r")\)",
            r"(?:\[[^\[\]\n]*\]|\b[A-Z][A-Z0-9_]+)\.(?:includes|indexOf|has)\( *" + expr + r" *\)",
            r"\bswitch *\( *" + expr + r" *\)",
            r"(?<![\w$.])" + expr + r" *[!=]==? *" + OTHER,
            OTHER + r" *[!=]==? *" + expr]


def matches(src):
    """The places a script's source matches error words: a regex, a string or a list of them held against them. A
    machine word ("reauth_required") is a name, not a sentence. A guard on the source's shapes, which other ways of
    writing a match get past: the tests that run a page (SignInPage) are the proof of what it does."""
    found = []
    for shape in shapes(names_taken(src)):
        for m in re.finditer(shape, src):
            text = m.group(0)
            if re.search(r"typeof\s*$", src[max(0, m.start() - 8):m.start()]):
                continue
            words = [s[1:-1] for s in re.findall(STR, text) if len(s) > 2]   # ("" beside an || says nothing)
            if words and not re.search(r"\.(?:test|exec)\(", text) and all(re.fullmatch(r"[a-z0-9_]+", w) for w in words):
                continue
            found.append(text)
    return found


# The tables of regexes held against an error's words, which the scan sees only as their one use: each one's rows, which
# may only fall.
TABLES = {("admin-offsite.js", "const OFS_FIELD = "): (r"\[" + RX + ", ", 14),
          ("appeals.js", "const APL_FIELD_OF = "): (r"\[" + RX + ", ", 13),
          ("scan-check.js", "const k = "): (RX + r"\.test\(why\)", 8)}


def table_rows(src, start, row):
    """The rows of the statement that starts with start, to its semicolon at a line's end."""
    if start not in src:
        return 0
    body = src[src.index(start) + len(start):]
    return len(re.findall(row, body[:re.search(r";[ \t]*(?://.*)?$", body, re.M).start()]))


# Today's. Remove a line when its match goes; add none: have the server name the error (server/said.py) and read code.
TODAY = r"""
admin-offsite.js  /^The WebDAV user name and password/.test(said || "")
admin-offsite.js  re.test(said || "")
admin-offsite.js  /^Word (\d+) /.exec(e.message)
admin-offsite.js  /^Tick/.test(e.message)
admin-offsite.js  /^Tick that you have a copy of the key file/.test(e.message)
admin-offsite.js  /^Test the connection/.test(e.message)
admin-offsite.js  /^Make the recovery phrase/.test(e.message)
admin-offsite.js  e.message !== "Something off-site is running already. Wait for it to finish, then try again."
appeals.js  re.test(said)
appeals.js  b.textContent.trim() === "Draft a letter"
doserow.js  on.textContent === "Saving…"
followups.js  /^in (\d+) (day|week|month)/.exec(f.said)
gen-update.js  e.message === "signed out"
import-jobs.js  x.textContent === "Undo…"
login.js  /isn't registered here/.test(j.detail || "")
login.js  /too long. Enter your password/.test(j.detail || "")
login.js  /too long/.test(j.detail || "")
login.js  e.message === "Failed to fetch"
login.js  e.message === "Failed to fetch"
overview.js  ?.textContent !== "Weight"
palette.js  b.textContent === "New share link"
ranges.js  said.endsWith(CRITICAL_SAID)
scan-check.js  DECIDED.test(got.detail)
scan-check.js  /^The value/.test(why)
scan-check.js  /^The range/.test(why)
scan-check.js  /^The unit/.test(why)
scan-check.js  /^The flag/.test(why)
scan-check.js  /test name/.test(why)
scan-check.js  /provider/.test(why)
scan-check.js  /specimen/.test(why)
scan-check.js  /date/i.test(why)
settings-nav.js  msg.textContent === "Saving…"
settings.js  /^Move /.test(t.textContent)
sidebar.js  msg.textContent === "Saving…"
sources-waiting.js  /^Couldn't read/.test(msg.textContent)
util.js  j?.detail !== "Not signed in."
"""


class Pages(unittest.TestCase):
    def test_pages_match_no_sentence(self):
        now = Counter()
        for path in glob.glob(os.path.join(ROOT, "www", "js", "**", "*.js"), recursive=True):
            with open(path, encoding="utf-8") as f:
                now.update(f"{os.path.basename(path)}  {m}" for m in matches(f.read()))
        today = Counter(TODAY.strip().splitlines())
        self.assertEqual(sorted((now - today).elements()), [], "a new match on an error's words: read its code instead")
        self.assertEqual(sorted((today - now).elements()), [], "gone: remove its line from TODAY")

    def test_the_tables_of_matches_only_shrink(self):
        for (name, start), (row, rows) in TABLES.items():
            with open(os.path.join(ROOT, "www", "js", name), encoding="utf-8") as f:
                self.assertEqual(table_rows(f.read(), start, row), rows, f"{name} {start}: a row added, read a code instead; "
                                                                          "a row gone, lower its count")

    def test_it_finds_one(self):
        """(the check bites) each shape, and what it lets by"""
        for src in ('/too late/i.test(j.detail || "")', "RULE.test(e.message)", 'e.message === "No such file."',
                    '"No such file." !== j.detail', '(j.detail || "").includes("too long")', "msg.textContent.startsWith('Sorry, ')",
                    're.test(said || "")', '/x/.test(why)', 'const d = j.detail; if (d === "No such file.") stop();',
                    'const {detail: why_} = j; why_.includes("too long")', 'const {message} = e; /x/.test(message)',
                    'switch (j.detail) { case "No such file.": }', '["No such file.", "Gone."].includes(e.message)',
                    'SAID.includes(j.detail)', 'new RegExp("too " + "long").test(j.detail)'):
            self.assertEqual(len(matches(src)), 1, src)
        for src in ('j.detail === "reauth_required"', 'typeof j.detail === "string"', 'j.code === "took_too_long"',
                    '/x/.test(name) && j.detail', "const msg = e.message", 'const d = j.detail; if (d === "reauth_required") go();'):
            self.assertEqual(matches(src), [], src)


# The sign-in page as its HTML has it, under the real util.js and login.js. ANSWERS: what the server answers, by address.
PAGE = DOM_PAGE + r"""
var ANSWERS = {}, SIGNALS = [], fetch = async (url) => answer(...(ANSWERS[url] || [404, {}]));
var Response = class { constructor(body, o) { this.status = o.status; this.ok = o.status < 400; this.body = body; }
  async json() { return JSON.parse(this.body); } clone() { return this; } };
var answer = (status, body) => new Response(JSON.stringify(body), {status});
var URLSearchParams = class { has() { return false; } get() { return null; } };
var SgLogout = {due: () => false, signedIn() {}, finish: async () => true, KEY: ""};
var PublicKeyCredential = {signalUnknownCredential: async x => { SIGNALS.push(x.credentialId); }};
window.PublicKeyCredential = PublicKeyCredential; window.isSecureContext = true;
Object.assign(location, {hostname: "health.example.com", protocol: "https:", port: "", replace() {}});
var bytes = () => new Uint8Array(1).buffer;
navigator.credentials = {get: async () => ({id: "THEKEY", rawId: bytes(), type: "public-key", getClientExtensionResults: () => ({}),
  response: {clientDataJSON: bytes(), authenticatorData: bytes(), signature: bytes(), userHandle: null}})};
var TextEncoder = class { encode() { return new Uint8Array(0); } };
var atob = s => "", btoa = s => "";
var turns = async () => { for (let i = 0; i < 50; i++) await null; };
""" + page_html("login.html")


def sign_in(run):
    return page_js("(async () => { await turns(); " + run + " })()", ["util.js", "login.js"], PAGE)


# to the second step (or not), then the passkey button or the code's Continue, answered with REFUSAL
TRY = """const $id = i => document.getElementById(i), REFUSAL = [401, %s], second = %s, by = %s;
  ANSWERS["api/login"] = [200, {two_factor: true, ticket: "T", methods: {code: true, passkey: true, sites: []}}];
  ANSWERS["api/login/passkey/options"] = [200, {state: "S", options: {rpId: "health.example.com", challenge: ""}}];
  ANSWERS["api/login/passkey"] = ANSWERS["api/login/code"] = REFUSAL;
  $id("u").value = "robin"; $id("p").value = "typed before";
  if (second) { fire($id("f"), "submit"); await turns(); $id("c").value = "000000"; }
  if (by === "passkey") fire($id("pk"), "click"); else fire($id("f"), "submit");
  await turns();
  return [document.activeElement.id, $id("step1").hidden, $id("p").value, SIGNALS, $id("e").textContent];"""


class SignInPage(unittest.TestCase):
    """The pages read the code, and the sentence only where an older server's answer has none: run, with the sentence
    reworded, and with today's and no code."""
    def both(self, code, sentence, second, by, focus, step1_hidden, password, signals):
        for detail in ({"detail": "Reworded.", "code": code}, {"detail": sentence}):
            with self.subTest(by=by, second=second, answer=detail):
                got = sign_in(TRY % (json.dumps(detail), json.dumps(second), json.dumps(by)))
                self.assertEqual(got, [focus, step1_hidden, password, signals, detail["detail"]])

    def test_a_passkey_not_registered_here_is_told_to_the_device(self):
        for second in (False, True):
            self.both("passkey_unknown", passkeys.STALE, second, "passkey", "pk", second, "typed before", ["THEKEY"])

    def test_too_long_after_the_password_goes_back_to_it(self):
        for by in ("passkey", "code"):
            self.both("took_too_long_password", "That took too long. Enter your password again.", True, by, "p", False, "", [])

    def test_too_long_alone_stays(self):
        for second in (False, True):
            self.both("took_too_long", "That took too long. Try again.", second, "passkey", "pk", second, "typed before", [])

    def test_another_code_is_not_read_as_these(self):
        for code in ("took_too_long", "not_signed_in", "updating"):
            detail = {"detail": passkeys.STALE + " That took too long. Enter your password again.", "code": code}
            got = sign_in(TRY % (json.dumps(detail), "true", '"passkey"'))
            self.assertEqual(got[:4], ["pk", True, "typed before", []], code)

    def test_signed_out_is_said_on_a_change(self):
        words = "Your sign-in has ended. Sign in again in a new tab, then try again: this page stays as it is."
        for body, detail in (({"detail": "Reworded.", "code": "not_signed_in"}, words), ({"detail": "Not signed in."}, words),
                             ({"detail": "Not signed in.", "code": "took_too_long"}, "Not signed in."),
                             ({"detail": "Wrong username or password."}, "Wrong username or password.")):
            with self.subTest(**body):
                got = sign_in('ANSWERS["api/profiles/1/journal"] = [401, %s]; const r = await api("profiles/1/journal", '
                              '{method: "POST", body: "{}"}); return (await r.json()).detail;' % json.dumps(body))
                self.assertEqual(got, detail)

    def test_the_tabs_own_answer_is_named(self):
        with open(os.path.join(ROOT, "www", "js", "pwa.js"), encoding="utf-8") as f:
            self.assertIn('code: "not_signed_in"', f.read())


if __name__ == "__main__":
    unittest.main()
