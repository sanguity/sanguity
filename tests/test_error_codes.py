#!/usr/bin/env python3
"""Named errors (server/said.py): an answer carries a code beside its sentence, so no page has to match the words. The
sign-in refusals by route, off-site copies' refusals and page, the appeal form's, a scanned report's check, every code listed once, and the pages' matches on a sentence, which may only get fewer.

  python3 tests/test_error_codes.py
"""
import ast, atexit, glob, json, os, re, shutil, sys, tempfile, unittest
from collections import Counter
from unittest import mock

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

from server import (appeals, db as dbm, jobs, main, offsite, offsite_jobs, offsite_s3, offsite_webdav, passkeys, routes_appeals, routes_offsite, said,   # noqa: E402
                    settings)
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
             "STALE": "passkey_unknown",
             "BUSY": "offsite_busy", "SAVED_TICK": "offsite_tick_saved", "KEY_FILE_TICK": "offsite_tick_key_file",
             "NOT_TESTED": "offsite_not_tested", "NEED_PHRASE": "offsite_need_phrase",
             "DECIDED_ALREADY": "scan_decided_already", "DATE_NEEDED": "scan_field",
             "A test name is 1 to 80 characters.": "scan_field", "The flag must be blank, H, L, HH, LL or A.": "scan_field",
             "The ordering provider is at most 80 characters.": "scan_field"}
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
    if name == "_no":   # (routes_offsite's: the status, the sentence, the code)
        return arg(1, "detail"), arg(2, "code")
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
# may only fall. None is left.
TABLES = {}


def table_rows(src, start, row):
    """The rows of the statement that starts with start, to its semicolon at a line's end."""
    if start not in src:
        return 0
    body = src[src.index(start) + len(start):]
    return len(re.findall(row, body[:re.search(r";[ \t]*(?://.*)?$", body, re.M).start()]))


# Today's. Remove a line when its match goes; add none: have the server name the error (server/said.py) and read code.
TODAY = r"""
admin-offsite.js  /^Word (\d+) /.exec(e.message)
admin-offsite.js  /^Tick/.test(e.message)
admin-offsite.js  /^Tick that you have a copy of the key file/.test(e.message)
admin-offsite.js  /^Test the connection/.test(e.message)
admin-offsite.js  /^Make the recovery phrase/.test(e.message)
admin-offsite.js  e.message !== "Something off-site is running already. Wait for it to finish, then try again."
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


# ---------------------------------------------------------------- off-site copies
# The page's table as it was before the server named the field (admin-offsite.js OFS_FIELD), and ofsFieldOf with it.
OFS_TABLE = [(r"^The off-site address|^An S3 address|^The WebDAV address|isn't on the local network|couldn't be reached|folder or copy wasn't found|couldn't create or write|upload size limit|server refused a WebDAV", "endpoint"),
             (r"^The off-site region|in another region", "region"),
             (r"^The off-site bucket|^An S3 bucket|bucket with a dot|no bucket of that name", "bucket"),
             (r"^The off-site folder within it|^That isn't a valid file name or folder for WebDAV", "prefix"),
             (r"^The off-site user name", "user"),
             (r"^The WebDAV server refused the user name or password|^The password must be|^Type the password again", "password"),
             (r"^The WebDAV user name and password", "user"),
             (r"doesn't know that access key|^An access key id and a secret key|access key and secret key aren't set", "access_key_id"),
             (r"refused the secret key|^Type the secret key again", "secret"),
             (r"^Off-site daily copies", "keep_daily"), (r"^Off-site weekly copies", "keep_weekly"), (r"^Off-site monthly copies", "keep_monthly"),
             (r"^Days each off-site copy is locked|^WebDAV doesn't support object lock", "lock_days"), (r"^Off-site upload speed limit", "limit_kbps")]


def field_before(sentence, user=""):
    """The field the page gave a sentence, with `user` in its user name box; None for none."""
    if re.search(r"^The WebDAV user name and password", sentence) and user.strip():
        return "password"
    return next((f for rx, f in OFS_TABLE if re.search(rx, sentence)), None)


# routes_offsite's refusals that rightly have no code, each by what it says as written: the page does nothing about them
NO_CODE = Counter(["jobs.Refused.NOT_YET", "jobs.Refused.NO_COPY", "PHRASE_OFF_FIRST", "NO_PENDING", "EXPIRED",
                   "PHRASE_STILL", "jobs.Refused.NOTHING_YET", "STORAGE_DELETES", "STORAGE_DELETES",
                   "said or jobs.Refused.OFF",   # (_config: off, or its settings not readable or not ready)
                   "said",                       # (_name: NOT_A_NAME)
                   "jobs.locked_said(end)"])


PERMIT = object()   # a Target's constructor keeps it and asks nothing of it


class OffsiteFields(unittest.TestCase):
    def raised(self, f, *args, **kw):
        try:
            f(*args, **kw)
        except Exception as e:
            return e
        self.fail(f"nothing raised: {args} {kw}")

    def check(self, e, sentence=None, user=""):
        said_ = str(getattr(e, "detail", e))
        if sentence is not None:
            self.assertEqual(said_, sentence)
        self.assertEqual(getattr(e, "field", None), field_before(said_, user), said_)

    def test_every_route_refusal_has_a_code_or_is_listed(self):
        """A new _no without a code, or an HTTPException, fails here; so does a _field whose field isn't one of the page's."""
        with open(routes_offsite.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        helpers = {x for d in tree.body if getattr(d, "name", None) in ("_no", "_field") for x in ast.walk(d)}
        fields = {f for _, f in OFS_TABLE}
        uncoded, wrong = Counter(), []
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call) or n in helpers:
                continue
            name = getattr(n.func, "id", getattr(n.func, "attr", None))
            arg = lambda i, k: n.args[i] if len(n.args) > i else next((x.value for x in n.keywords if x.arg == k), None)
            if name == "HTTPException" or name == "_no" and arg(2, "code") is None:
                uncoded[ast.unparse(arg(1, "detail"))] += 1
            elif name == "_field":
                field = arg(2, "field")
                if not (field.value in fields if isinstance(field, ast.Constant) else ast.unparse(field) == "field"):
                    wrong.append((n.lineno, ast.unparse(field)))
        self.assertEqual(uncoded, NO_CODE, "a refusal without a code: give it one (said.CODES), or list it in NO_CODE")
        self.assertEqual(wrong, [], "not one of the page's fields")

    def test_offsite_fields_as_before(self):
        """(the storage's errors) every place S3Error and WebDAVError are made from one of their sentences, and each
        answer of the storage's that becomes one"""
        for module, cls in ((offsite_s3, offsite_s3.S3Error), (offsite_webdav, offsite_webdav.WebDAVError)):
            seen = set()
            with open(module.__file__, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for n in ast.walk(tree):
                if not (isinstance(n, ast.Call) and getattr(n.func, "id", None) == cls.__name__):
                    continue
                words = n.args[0]
                if isinstance(words, ast.Call):   # (.format)
                    words = words.func.value
                if not isinstance(words, ast.Attribute):
                    continue   # (_CODES[code]: by _refusal below)
                name = words.attr
                seen.add(name)
                if name == "NO_SIGN_IN" and cls is offsite_webdav.WebDAVError:
                    continue   # (by the user name: below)
                sentence = getattr(cls, name).format(status=500, why="it took too long to answer", host="nas.example")
                given = [k.value.value for k in n.keywords if k.arg == "field"]
                made = cls(sentence, field=given[0]) if given else cls(sentence)
                self.assertEqual(made.field, field_before(sentence), f"{module.__name__}:{n.lineno} {name}")
            self.assertGreater(len(seen), 8, cls.__name__)
        for code in offsite_s3._CODES:
            e = offsite_s3._refusal(400, f"<Error><Code>{code}</Code></Error>".encode(), False)
            self.check(e)
        for status in (400, 401, 403, 404, 405, 409, 413, 500, 503, 507):
            self.check(offsite_webdav._refusal(status))

    def test_webdav_sign_in_field_follows_the_user_name(self):
        make = lambda user, password: offsite_webdav.Target(PERMIT, "https://dav.example.com/files", "sanguity", user, password)
        for user, password in (("", "zq7-pass"), ("robin", ""), ("", "")):
            self.check(self.raised(make, user, password), offsite_webdav.WebDAVError.NO_SIGN_IN, user)

    def test_settings_refusals_by_their_key(self):
        cases = [("endpoint", "not a url"), ("endpoint", "https://a:b@s3.example.com"), ("endpoint", "http://s3.example.com"),
                 ("endpoint", "sftp://nas.lan/folder"), ("region", "Not A Region"), ("bucket", "a/../b"),
                 ("prefix", "a b"), ("user", "a:b"), ("addressing", "zq7"), ("send", "zq7"), ("deletes", "zq7"),
                 ("check", "zq7"), ("keep_daily", -1), ("keep_weekly", -1), ("keep_monthly", -1), ("lock_days", -1),
                 ("limit_kbps", -1)]
        for name, value in cases:
            with self.subTest(name=name, value=value):
                e = self.raised(routes_offsite._clean, name, value)
                self.assertEqual(e.status_code, 400)
                self.check(e)
                self.assertEqual(getattr(e, "code", None), "offsite_field" if field_before(e.detail) else None)
        e = self.raised(routes_offsite._clean, "endpoint", "not a url", "webdav")
        self.check(e, settings.OFFSITE_ADDRESS_WEBDAV)

    def test_the_routes_own_sign_in_refusals(self):
        for f, args, sentence in ((routes_offsite._sign_in, ("AKID", ""), offsite_s3.S3Error.NO_SIGN_IN),
                                  (routes_offsite._sign_in, ("a b", "c"), offsite.BAD_SIGN_IN),
                                  (routes_offsite._sign_in_webdav, ("a\nb",), offsite.BAD_PASSWORD)):
            e = self.raised(f, *args)
            self.check(e, sentence)
            self.assertEqual(e.code, "offsite_field")


class OffsiteRoutes(unittest.TestCase):
    """By HTTP: the code, the field and the number beside today's sentence, the status as it was."""
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(main.app).__enter__()
        offsite_jobs.stop()
        offsite_jobs._stop.clear()
        main.app.dependency_overrides[main.admin] = lambda: {"id": 1, "sid": "zq7", "username": "ada"}

    @classmethod
    def tearDownClass(cls):
        main.app.dependency_overrides.clear()
        cls.c.__exit__(None, None, None)

    def setUp(self):
        self.addCleanup(self.sql, "DELETE FROM offsite_runs")
        self.addCleanup(routes_offsite._PENDING.clear)
        self.addCleanup(offsite_jobs._params.clear)

    def sql(self, q, *args):
        db = dbm.connect()
        try:
            return db.execute(q, args).lastrowid
        finally:
            db.close()

    def answered(self, method, path, body, status, detail, code=None, **more):
        r = self.c.request(method, path, json=body, headers=H)
        want = {"detail": detail, **({"code": code} if code else {}), **more}
        self.assertEqual((r.status_code, r.json()), (status, want), r.text)

    def place(self, **over):
        return {"kind": "s3", "endpoint": "https://s3.example.com", "bucket": "zq7-bucket", "access_key_id": "AKID",
                "secret": "zq7-secret", **over}

    def test_a_field(self):
        self.answered("POST", "/api/offsite/test", self.place(region="Not A Region"), 400, settings.OFFSITE_REGION,
                      "offsite_field", field="region")
        self.answered("POST", "/api/offsite/test", self.place(access_key_id=None, secret=None), 400,
                      offsite_jobs.Refused.NEW_SECRET, "offsite_field", field="secret")
        dav = {"kind": "webdav", "endpoint": "https://dav.example.com/files", "user": "robin"}
        self.answered("POST", "/api/offsite/test", dav, 400, offsite_jobs.Refused.NEW_PASSWORD, "offsite_field",
                      field="password")
        self.answered("PUT", "/api/offsite", {**dav, "lock_days": 1}, 400, routes_offsite.NO_LOCK_WEBDAV, "offsite_field",
                      field="lock_days")

    def test_the_policy_s_webdav_lock(self):
        # weakened: the place kept is given, not saved first: the route's own refusal is what is asked
        with mock.patch.object(offsite_jobs, "config", lambda db: mock.Mock(kind="webdav")):   # weakened: the place kept is given, not saved first: the route's own refusal is what is asked
            self.answered("PUT", "/api/offsite/policy", {"lock_days": 1}, 400, routes_offsite.NO_LOCK_WEBDAV,
                          "offsite_field", field="lock_days")

    def test_no_webdav_sign_in_kept(self):
        for user, field in (("", "user"), ("robin", "password")):
            values = {"kind": "webdav", "endpoint": "https://dav.example.com/files", "user": user}
            saved = {"offsite." + k: v for k, v in values.items()}
            with mock.patch.object(settings, "install_values", lambda *a: saved):   # weakened: a place kept without its sign-in is given: sign_in_for's own refusal is what is asked
                db = dbm.connect()
                try:
                    with self.assertRaises(offsite_jobs.Refused) as got:
                        offsite_jobs.sign_in_for(db, values, None)
                finally:
                    db.close()
            self.assertEqual(str(got.exception), offsite_webdav.WebDAVError.NO_SIGN_IN)
            self.assertEqual(got.exception.field, field)
            self.assertEqual(field, field_before(str(got.exception), user))

    def test_not_tested(self):
        self.answered("PUT", "/api/offsite", self.place(), 409, routes_offsite.NOT_TESTED, "offsite_not_tested")

    def test_the_phrase_and_the_key_file(self):
        # weakened: a passed Test connection is given: the refusals after it are what is asked
        with mock.patch.object(offsite_jobs, "tested", lambda *a, **k: True):   # weakened: a passed Test connection is given: the refusals after it are what is asked
            self.answered("PUT", "/api/offsite", self.place(), 409, routes_offsite.NEED_PHRASE, "offsite_need_phrase")
            self.answered("PUT", "/api/offsite", self.place(escrow=False), 400, routes_offsite.KEY_FILE_TICK,
                          "offsite_tick_key_file")

    def pending(self):
        routes_offsite._PENDING["zq7"] = {"entropy": bytes(16), "positions": (2, 5), "at": routes_offsite.time.time(), "uid": 1}
        return offsite.words_of(bytes(16))

    def test_a_wrong_word_and_the_tick(self):
        words = self.pending()
        path = "/api/offsite/phrase/confirm"
        self.answered("POST", path, {"w1": "zq7", "w2": words[4], "saved": True}, 400, routes_offsite.WRONG_WORD.format(n=2),
                      "offsite_wrong_word", word=2)
        self.answered("POST", path, {"w1": words[1], "w2": "zq7", "saved": True}, 400, routes_offsite.WRONG_WORD.format(n=5),
                      "offsite_wrong_word", word=5)
        self.answered("POST", path, {"w1": words[1], "w2": words[4]}, 400, routes_offsite.SAVED_TICK, "offsite_tick_saved")

    def test_busy(self):
        rid = self.sql("INSERT INTO offsite_runs(kind, origin, state, created_name, created) "
                       "VALUES('prune', 'manual', 'queued', 'ada', 0)")
        offsite_jobs._params[rid] = {"all": True}
        self.answered("POST", "/api/offsite/phrase/confirm", {}, 409, offsite_jobs.Refused.BUSY, "offsite_busy")

        def busy(*a, **k):
            raise offsite_jobs.Busy(offsite_jobs.Refused.BUSY)
        # weakened: a run already going is given: what the route makes of it is asked
        with mock.patch.object(offsite_jobs, "submit", busy), self.assertRaises(said.Coded) as got:   # weakened: a run already going is given: what the route makes of it is asked
            routes_offsite._submit(None, "upload", {}, mock.Mock(client=None, headers={}))
        self.assertEqual((got.exception.status_code, got.exception.code), (409, "offsite_busy"))

    def test_a_failed_test_names_its_field_beside_the_steps(self):
        values = {"kind": "s3", "endpoint": "https://s3.example.com", "bucket": "zq7-bucket"}
        sign_in = {"access_key_id": "AKID", "secret": "zq7-secret"}
        wrong = offsite_s3.S3Error(offsite_s3.S3Error.WRONG_SECRET)

        def refuse(*a, **k):
            raise wrong
        db = dbm.connect()
        try:
            for target in (dict(side_effect=refuse), None):   # (refused as it's set up, and at its first request)
                with self.subTest(at="constructor" if target else "request"):
                    how = (mock.patch.object(offsite_s3.Target, "__init__", **target) if target
                           else mock.patch.object(offsite_s3.Target, "write", refuse))
                    with how:
                        got = offsite_jobs.test_values(db, values, sign_in)
                    self.assertEqual(got["steps"], [{"step": "write", "ok": False, "said": str(wrong)}])
                    self.assertEqual((got["code"], got["field"]), ("offsite_field", "secret"))
        finally:
            db.close()


# the page's call() (settings.js) and its off-site script; what would focus a field, open a step or say a line is noted
OFS_PAGE = r"""
var GOT = [], ANSWER, sayIn = (m, t) => { if (t) GOT.push(["say", t]); }, announce = () => {}, hold = () => {}, fresh = f => f(),
  noAnswer = () => "", api = async () => ({ok: false, status: ANSWER[0], json: async () => ANSWER[1]});
"""


def offsite_page(run, status, answer):
    with open(os.path.join(ROOT, "www", "js", "settings.js"), encoding="utf-8") as f:
        src = f.read()
    call = src[src.index("async function call("):src.index("\nconst same = ")]
    stubs = ('ofsErr = (st, f) => GOT.push(["field", f]); ofsShow = (st, i) => GOT.push(["show", i]); ofsValues = () => ({});'
             'ofsPhraseStart = () => GOT.push(["again"]); ofsCounts = () => true; OFS = {settings: {}};'
             'const d = {querySelector: () => null};')
    return page_js("(async () => { ANSWER = %s; %s %s return GOT; })()" % (json.dumps([status, answer]), stubs, run),
                   ["admin-offsite.js"], OFS_PAGE + call)


SAVE = ('await ofsSave({mode: "change-how", steps: ["where", "phrase", "how"], d, keyTick: {checked: false},'
        ' inputs: {endpoint: {}, secret: {}, key_file_kept: {}}});')
TEST = 'await ofsTest({d, inputs: {}, testBtn: {}, testOut: {replaceChildren() {}}});'
CONFIRM = ('await ofsConfirm({d, positions: [3, 7], inputs: {w1: {value: ""}, w2: {value: ""}, saved: {checked: false}}});')


class OffsitePage(unittest.TestCase):
    """The page reads the field and the code, and a one-sentence refusal's words only where an older server's answer has
    no code: run, with the sentence reworded."""
    def test_a_field_is_focused_by_its_name(self):
        answer = {"detail": "Reworded.", "code": "offsite_field", "field": "secret"}
        for run in (SAVE, TEST):
            self.assertEqual(offsite_page(run, 400, answer), [["field", "secret"]], run)
        self.assertEqual(offsite_page(SAVE, 400, {"detail": "The off-site region is wrong."}), [["say", "The off-site region is wrong."]])

    def test_a_failed_test_s_field_is_focused(self):
        run = ('call = async () => ({ok: false, field: "secret", steps: [{step: "write", ok: false, said: "Reworded."}]});'
               'present = (...x) => x; el = () => ({}); icon = () => null;' + TEST)
        self.assertEqual(offsite_page(run, 200, {}), [["field", "secret"]])

    def test_the_save_s_own_refusals(self):
        for code, sentence, got in (
                ("offsite_tick_key_file", routes_offsite.KEY_FILE_TICK, [["field", "key_file_kept"]]),
                ("offsite_not_tested", routes_offsite.NOT_TESTED, [["show", 0], ["say", None]]),
                ("offsite_need_phrase", routes_offsite.NEED_PHRASE, [["show", 1], ["say", None]])):
            for detail in ({"detail": "Reworded.", "code": code}, {"detail": sentence}):
                with self.subTest(detail=detail):
                    want = [[k, detail["detail"]] if v is None else [k, v] for k, v in got]
                    self.assertEqual(offsite_page(SAVE, 409, detail), want)

    def test_the_confirm_s_refusals(self):
        for status, code, sentence, more, got in (
                (400, "offsite_wrong_word", routes_offsite.WRONG_WORD.format(n=3), {"word": 3}, [["field", "w1"]]),
                (400, "offsite_wrong_word", routes_offsite.WRONG_WORD.format(n=7), {"word": 7}, [["field", "w2"]]),
                (400, "offsite_tick_saved", routes_offsite.SAVED_TICK, {}, [["field", "saved"]]),
                (409, "offsite_busy", offsite_jobs.Refused.BUSY, {}, [["say", None]])):
            for detail in ({"detail": "Reworded.", "code": code, **more}, {"detail": sentence}):
                with self.subTest(detail=detail):
                    want = [[k, detail["detail"]] if v is None else [k, v] for k, v in got]
                    self.assertEqual(offsite_page(CONFIRM, status, detail), want)
        answer = {"detail": offsite_jobs.Refused.BUSY, "code": "updating"}   # (another code isn't read as busy)
        self.assertEqual(offsite_page(CONFIRM, 409, answer), [["again"], ["say", answer["detail"]]])


# ---------------------------------------------------------------- appeals: each refusal of the form names its field

# The page's table as it was (appeals.js APL_FIELD_OF): the sentence -> the field, the first that matches.
APL_TABLE = [(r"^The status", "status"), (r"^(The|Give the) decision's date", "decided"), (r"^(The|Give the) day it was sent", "filed"),
             (r"^(The|Give the) denial notice", "denied"), (r"^(The|Give the) bill's date", "denied"),
             (r"^Say what was decided|^The outcome", "outcome"), (r"^The amount", "amount"), (r"^The plan's reference", "ref"),
             (r"^The note", "note"), (r"^Give your own days", "days_file"), (r"^Pick a level", "level"),
             (r"^Pick (what the care|a choice of care)|choice of care\.$", "care"), (r"^Pick the rules", "rule")]
APL_CONTROLS = {"status": "aplStatus", "decided": "aplDecided", "filed": "aplFiled", "denied": "aplDenied", "outcome": "aplOutcome",
                "amount": "aplAmount", "ref": "aplRef", "note": "aplNote", "days_file": "aplDaysFile", "level": "aplLevel",
                "care": "aplCare", "rule": "aplRule"}
APL_C = {"claim": "k", "care": "after"}                        # a claim's appeal that passes
APL_B = {"of": "bill", "bill": 1}                              # a bill's dispute that passes
APL_SENT = {**APL_C, "status": "sent", "filed": "2026-02-01"}
APL_DONE = {**APL_SENT, "status": "decided", "decided": "2026-03-01"}
# what appeals.check refuses, one or more for each place it raises
APL_REFUSED = [
    None, {**APL_C, "colour": 1}, {**APL_C, "of": "x"},
    *({**base, key: value} for base, key in ((APL_C, "denied"), (APL_B, "denied"), (APL_C, "filed"), (APL_C, "decided"))
      for value in ("soon", "2026-02-30", "0001-01-01")),
    {**APL_C, "ref": 5}, {**APL_C, "ref": "x" * 101}, {**APL_C, "note": 5}, {**APL_C, "note": "x" * 2001},
    {**APL_C, "rule": "other", "care": None, "days": "soon"}, {**APL_C, "rule": "other", "care": None, "days": {"file": 0}},
    {**APL_B, "claim": "k"}, {**APL_B, "bill": "1"}, {**APL_B, "rule": "aca"}, {**APL_B, "level": "alj"}, {**APL_B, "care": "after"},
    {**APL_C, "bill": 1}, {"care": "after"}, {**APL_C, "rule": "x"}, {**APL_C, "level": "x"}, {**APL_C, "status": "x"},
    {"claim": "k"}, {**APL_C, "rule": "medicare"}, {**APL_C, "care": "x"},
    {**APL_C, "status": "sent"}, {**APL_SENT, "denied": "2026-03-01"}, {**APL_B, "status": "sent", "filed": "2026-02-01", "denied": "2026-03-01"},
    {**APL_DONE, "decided": None}, {**APL_DONE, "decided": "2026-01-01"}, APL_DONE, {**APL_DONE, "outcome": "x"},
    {**APL_C, "prev": 0}, {**APL_C, "amount": "lots"}, {**APL_C, "amount": -1}, {**APL_C, "amount": "1,23,4"},
]

# The refusals that may name no field, each with why: a constant of appeals.py by its name, else the sentence as written.
APL_NO_FIELD = {
    "There's nothing to save.": "the whole body",
    "f'An appeal keeps no “{k}”.'": "a key the form doesn't send",
    "OF_WORDS": "claim or bill: set by where the form was opened",
    "SAY_CLAIM": "which claim: set by where the form was opened",
    "SAY_BILL": "which bill: set by where the form was opened",
    "BILL_NO_CLAIM": "a key the form doesn't send for a dispute",
    "CLAIM_NO_BILL": "a key the form doesn't send for a claim",
    "BILL_RULE_WORDS": "the menu offers only what passes; the page's old table matched no field",
    "NO_PREV": "the level before: the page sets it",
    "NO_PREV_BILL": "the level before: the page sets it",
    "The appeal before this one is of another claim.": "the level before: the page sets it",
    "An appeal can't come before itself.": "the level before: the page sets it",
    "NO_CLAIM": "the claim isn't in the profile: no control",
    "NO_BILL": "the bill isn't in the profile: no control",
    "NO_APPEAL": "the appeal itself is gone",
    "MOST_SAID": "the profile's limit",
}


def apl_field(sentence):
    return next((field for rx, field in APL_TABLE if re.search(rx, sentence)), None)


def apl_refusals():
    """[(the refusal, what asked for it)]: every AppealError appeals.py raises."""
    db = mock.MagicMock()
    db.execute.return_value.fetchone.return_value = None
    kept = {"of": "claim", "claim": "k"}
    asks = [(f"check({f!r})"[:120], lambda f=f: appeals.check(f)) for f in APL_REFUSED]
    asks += [("claim_key", lambda: appeals.claim_key(db, 1, 1)), ("bill_here", lambda: appeals.bill_here(db, 1, 1)),
             ("set_show", lambda: appeals.set_show(db, 1, {}, 1, True)),
             ("check_prev itself", lambda: appeals.check_prev(db, 1, {"prev": 2}, 2)),
             ("check_prev gone", lambda: appeals.check_prev(db, 1, {"prev": 2})),
             ("add at most", lambda: appeals.add(db, 1, {}, kept))]
    others = [("check_prev other claim", lambda: appeals.check_prev(db, 1, {**kept, "claim": "j", "prev": 2})),
              ("check_prev other bill", lambda: appeals.check_prev(db, 1, {"of": "bill", "bill": 1, "prev": 2}))]
    got = []

    def take(some):
        for name, ask in some:
            try:
                ask()
            except appeals.AppealError as e:
                got.append((e, name))
            else:
                raise AssertionError(f"not refused: {name}")
    # weakened: what the profile holds is given: every refusal is raised by the real code
    with mock.patch.object(appeals, "count", return_value=appeals.MOST), mock.patch.object(appeals, "get", return_value=None):   # weakened: what the profile holds is given: every refusal is raised by the real code
        take(asks)
    # weakened: the appeal kept is given: every refusal is raised by the real code
    with mock.patch.object(appeals, "get", return_value=kept):   # weakened: the appeal kept is given: every refusal is raised by the real code
        take(others)
    return got


class AppealFields(unittest.TestCase):
    def test_appeal_fields_as_before(self):
        raised = set()
        for e, name in apl_refusals():
            tb = e.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            raised.add(tb.tb_lineno)
            with self.subTest(name, said=str(e)):
                self.assertEqual(getattr(e, "field", None), apl_field(str(e)))
        with open(os.path.join(ROOT, "server", "appeals.py"), encoding="utf-8") as f:
            raises = {n.lineno for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)
                      and getattr(n.exc.func, "id", None) in ("AppealError", "NotHere")}
        self.assertEqual(sorted(raises - raised), [], "lines of appeals.py whose refusal isn't tried here")
        self.assertEqual({apl_field(str(e)) for e, _ in apl_refusals()} - {None}, set(APL_CONTROLS))

    def test_only_these_refusals_lack_a_field(self):
        """Read from the two files, so a new refusal has a field or a line in APL_NO_FIELD."""
        unnamed = set()
        for name in ("appeals.py", "routes_appeals.py"):
            with open(os.path.join(ROOT, "server", name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            # (_said passes an AppealError's own words on: the error is held to this where it is raised)
            passed = {id(n) for d in tree.body if isinstance(d, ast.FunctionDef) and d.name == "_said" for n in ast.walk(d)
                      if isinstance(n, ast.Call) and len(n.args) > 1 and ast.unparse(n.args[1]) == "str(x)"}
            for n in ast.walk(tree):
                called = getattr(getattr(n, "func", None), "attr", getattr(getattr(n, "func", None), "id", None))
                if called not in ("AppealError", "NotHere", "HTTPException", "Coded", "JSONResponse", "response") or id(n) in passed:
                    continue
                at = {"AppealError": (0, 1), "NotHere": (0, 1), "Coded": (1, 3)}.get(called)
                if at:
                    named = n.args[at[1]] if len(n.args) > at[1] else next((k.value for k in n.keywords if k.arg == "field"), None)
                    if named is not None and not (isinstance(named, ast.Constant) and named.value not in APL_CONTROLS):
                        continue
                i = at[0] if at else 1
                said_ = n.args[i] if len(n.args) > i else n
                for w in (said_.body, said_.orelse) if isinstance(said_, ast.IfExp) else (said_,):
                    unnamed.add(w.value if isinstance(w, ast.Constant) else w.attr if isinstance(w, ast.Attribute) else
                                w.id if isinstance(w, ast.Name) else ast.unparse(w))
        self.assertEqual(sorted(unnamed - set(APL_NO_FIELD)), [], "a refusal with no field: name it, or say why in APL_NO_FIELD")
        self.assertEqual(sorted(set(APL_NO_FIELD) - unnamed), [], "gone: remove it from APL_NO_FIELD")
        for w in APL_NO_FIELD:
            self.assertIsNone(apl_field(getattr(appeals, w, w)), w)

    def test_the_routes_answer_with_the_field(self):
        app = FastAPI()
        app.include_router(routes_appeals.router)
        app.add_exception_handler(said.Coded, said.answer)
        app.dependency_overrides.update({main.user: lambda: {"id": 1}, main.get_db: lambda: mock.MagicMock()})
        c = TestClient(app)
        status = "The status is drafting, sent, decided or withdrawn."
        # weakened: no profile or appeal is saved: the route's answer to a real refusal is asked
        with mock.patch.object(routes_appeals, "need"), mock.patch.object(routes_appeals, "dbm"), \
                mock.patch.object(appeals, "get", return_value={"of": "bill", "bill": 1}):   # weakened: no profile or appeal is saved: the route's answer to a real refusal is asked
            for r in (c.post("/api/profiles/1/appeals", json={**APL_B, "status": "x"}),
                      c.put("/api/profiles/1/appeals/1", json={"of": "bill", "status": "x"})):
                self.assertEqual((r.status_code, r.json()), (400, {"detail": status, "code": "appeal_field", "field": "status"}))
            r = c.post("/api/profiles/1/appeals", json={"of": "bill"})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": appeals.SAY_BILL}))
            r = c.post("/api/profiles/1/appeals", json={**APL_B, "rule": "aca"})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": appeals.BILL_RULE_WORDS}))


# The appeal's form under the real util.js, followups.js (ownSend) and appeals.js; the drawer's own functions stubbed.
APL_PAGE = DOM_PAGE + r"""
var ANSWERS = {}, fetch = async (url) => new Response(...(ANSWERS[url] || [404, {}]));
var Response = class { constructor(status, body) { this.status = status; this.ok = status < 400; this.body = JSON.stringify(body); }
  async json() { return JSON.parse(this.body); } clone() { return this; } };
var PROFILE = {id: 1}, DATA = {appeals: [], details: {}, oop: {bills: []}}, byId = new Map([[1, {id: 1, ts: 0, k: "visit"}]]), EV = [];
var drawerHeld = () => false, drawerNow = () => 1, drawerBusy = () => () => {}, drawerForget = () => {}, showDrawer = () => {},
  drawerHead = () => { const d = document.createElement("div"); document.body.replaceChildren(d); return d; }, drawerStill = null;
var usd2 = String, usd = String, fmtD = String, dayTs = () => 0;
var turns = async () => { for (let i = 0; i < 50; i++) await null; };
"""


def apl_saved(rule, answer):
    """The form of an appeal by rule, saved and answered with answer -> [what has focus (its id, a radio's name), what its
    message line says]."""
    a = {"id": 9, "of": "claim", "claim": 1, "rule": rule, "level": "internal", "status": "decided", "care": "after", "rev": "r"}
    run = """(async () => {
      ANSWERS["api/profiles/1/appeals/9"] = [400, %s]; await aplForm(%s);
      document.activeElement = document.body; fire(document.body.querySelector("form"), "submit"); await turns();
      const x = document.activeElement; return [x.id && x.tagName !== "input" || x.type !== "radio" ? x.id || "" : x.name, document.getElementById("aplMsg").textContent]; })()"""
    return page_js(run % (json.dumps(answer), json.dumps(a)), ["util.js", "util-app.js", "followups.js", "appeals.js"], APL_PAGE)


class AppealsPage(unittest.TestCase):
    """The form goes by the code and field, never by the sentence, which it says as sent."""
    def test_the_field_is_focused_by_its_code(self):
        for field, control in APL_CONTROLS.items():
            with self.subTest(field):
                answer = {"detail": "Reworded.", "code": "appeal_field", "field": field}
                self.assertEqual(apl_saved("other" if field == "days_file" else "aca", answer), [control, "Reworded."])

    def test_a_group_s_mark_goes_when_another_of_it_is_picked(self):
        a = {"id": 9, "of": "claim", "claim": 1, "rule": "aca", "level": "internal", "status": "sent", "care": "after", "rev": "r"}
        got = page_js("""(async () => {
          ANSWERS["api/profiles/1/appeals/9"] = [400, {detail: "Reworded.", code: "appeal_field", field: "care"}]; await aplForm(%s);
          fire(document.body.querySelector("form"), "submit"); await turns();
          const all = document.querySelectorAll("input").filter(i => i.name === "aplCare"), msg = document.getElementById("aplMsg");
          const said = () => [all.filter(i => i.getAttribute("aria-invalid")).length, msg.textContent, msg.parentNode.lastElementChild === msg], was = said();
          fire(all.find(i => !i.checked), "input"); return [was, said()]; })()""" % json.dumps(a), ["util.js", "util-app.js", "followups.js", "appeals.js"], APL_PAGE)
        self.assertEqual(got, [[1, "Reworded.", False], [0, "", True]])

    def test_an_older_server_s_refusal_is_still_said(self):
        words = "The status is drafting, sent, decided or withdrawn."
        self.assertEqual(apl_saved("aca", {"detail": words}), ["", words])

    def test_another_answer_focuses_nothing(self):
        words = "The status is drafting, sent, decided or withdrawn."
        for answer in ({"detail": words, "code": "not_signed_in", "field": "status"},
                       {"detail": words, "code": "appeal_field", "field": "nowhere"}):
            with self.subTest(**answer):
                self.assertEqual(apl_saved("aca", answer), ["", words])


# ---------------------------------------------------------------- a scanned report's check: each refused box names its field

# The page's patterns as they were (scan-check.js), the first that matches; `test` is the box it calls name.
SCAN_TABLE = [(r"^The value", "value"), (r"^The range", "range"), (r"^The unit", "unit"), (r"^The flag", "flag"), (r"test name", "test"),
              (r"provider", "provider"), (r"specimen", "specimen"), (r"(?i)date", "date")]
SCAN_ROW = {"value": "88", "flag": "", "unit": "mg/dL", "range": "65-99"}
SCAN_LINE = {"name": "ALBUMIN", **SCAN_ROW}
SCAN_HEAD = {"provider": "LIN, AVERY", "specimen": "ZX918273A"}
SCAN = {"rows": [{"ref": "r1", "t": "2026-03-14T12:00:00", "flag": "", "checks": [], "state": "to check"},
                 {"ref": "r2", "t": "2026-03-14T12:00:00", "flag": "", "checks": [{"words": "x"}], "state": "to check"},
                 {"ref": "r3", "t": "2026-03-14T12:00:00", "flag": "", "checks": [], "state": "confirmed"},
                 {"ref": "r4", "t": "2026-03-14T12:00:00", "flag": "", "checks": [], "state": "as read"}],
        "unread": [{"ref": "u1", "why": {"code": "undated"}, "state": "to check"}],
        "report": {"ref": "h1", "layout": "quest", "dates": ["2026-03-14"], "state": "to check"}}
SCAN_CHANGE = lambda **kw: {"change": {"r1": {**SCAN_ROW, **kw}}}   # noqa: E731
SCAN_ADD = lambda **kw: {"add": {"u1": {**SCAN_LINE, "date": "03/14/2026", **kw}}}   # noqa: E731
SCAN_REPORT = lambda **kw: {"change": {"h1": {**SCAN_HEAD, **kw}}}   # noqa: E731
# what a decision is refused for, one or more for each place that raises, and the field named
SCAN_REFUSED = [
    (SCAN_CHANGE(value="1,2.3"), "value"), (SCAN_CHANGE(range="1-2-3"), "range"), (SCAN_CHANGE(unit="mg/dL!"), "unit"),
    (SCAN_CHANGE(flag="AA"), "flag"), (SCAN_ADD(value=""), "value"), (SCAN_ADD(name=""), "test"), (SCAN_ADD(name="A" * 81), "test"),
    (SCAN_ADD(date="soon"), "date"), (SCAN_ADD(date="01/01/2999"), "date"), ({"add": {"u1": SCAN_LINE}}, "date"),
    (SCAN_REPORT(provider="P" * 81), "provider"), (SCAN_REPORT(specimen="zx 9182"), "specimen"),
    (SCAN_REPORT(dates={"2026-03-14": "soon"}), "date"), (SCAN_REPORT(dates={"2026-03-14": "01/01/2999"}), "date"),
    (SCAN_CHANGE(more="x"), None), (SCAN_REPORT(more="x"), None), ({"keep": ["r1"]}, None), ({}, None), ({"confirm": ["r9"]}, None),
    ({"leave": ["h1"]}, None), ({"undo": ["r4"]}, None), ({"confirm": ["r1", "r2"]}, None)]


class ScanFields(unittest.TestCase):
    def refused(self, body):
        try:   # (assertRaises drops the traceback, read below)
            jobs._decided(SCAN, body, "robin")
        except jobs.Refused as e:
            return e
        self.fail(f"not refused: {body}")

    def test_scan_fields_as_before(self):
        raised = set()

        def ask(body):
            e = self.refused(body)
            tb = e.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            raised.add(tb.tb_lineno)
            self.assertEqual(e.status, 400, body)
            return e
        for body, field in SCAN_REFUSED:
            with self.subTest(body=body):
                e = ask(body)
                self.assertEqual(next((f for rx, f in SCAN_TABLE if re.search(rx, str(e))), None), field, "as the page picked it")
                self.assertEqual((e.code, e.field), ("scan_field" if field else None, field), str(e))
        e = ask({"confirm": ["r3"]})
        self.assertEqual((str(e), e.code, e.field), (jobs.DECIDED_ALREADY, "scan_decided_already", None))
        e = ask({"confirm": ["r1", "h1"]})   # (the page has no form open for it)
        self.assertEqual((str(e), e.code, e.field), (jobs.HEADER_ALONE, None, None))
        with open(jobs.__file__, encoding="utf-8") as f:
            checks = [d for d in ast.parse(f.read()).body if getattr(d, "name", None) in ("_typed", "_day", "_header", "_decided")]
        self.assertEqual(len(checks), 4)
        raises = {n.lineno for d in checks for n in ast.walk(d) if isinstance(n, ast.Raise)}
        self.assertEqual(sorted(raises - raised), [], "lines of jobs.py whose refusal isn't tried here")

    def test_the_box_refused_is_named_whatever_was_typed(self):
        """The words typed are in the sentence; the field isn't read from them."""
        for body, field in ((SCAN_REPORT(specimen="provider"), "specimen"), (SCAN_REPORT(dates={"2026-03-14": "specimen"}), "date"),
                            (SCAN_ADD(date="test name"), "date")):
            self.assertEqual(self.refused(body).field, field, body)

    def test_a_refusal_with_neither_is_as_before(self):
        e = jobs.Refused("Words.")
        self.assertEqual((str(e), e.status, e.code, e.field), ("Words.", 409, None, None))


SCAN_PAGE = DOM_PAGE + r"""
var ANSWER, fetch = async url => { const [status, body] = String(url).endsWith("/scan") ? ANSWER : [200, {user: {username: "robin"}}];
  return {ok: status < 400, status, json: async () => body}; };
window.matchMedia = () => ({matches: false, addEventListener() {}, removeEventListener() {}});
var turns = async () => { for (let i = 0; i < 100; i++) await null; };
"""
SCAN_JOB = {"id": 5, "profile_id": 1, "state": "preview", "scan": {"pages": [],
    "rows": [{"ref": "r1", "name": "GLUCOSE", **SCAN_ROW, "checks": [], "state": "to check", "page": 1, "line": 1}],
    "unread": [{"ref": "u1", "text": "ALBUMIN 4:3", "why": {"code": "undated", "words": "Not read."}, "state": "to check", "page": 1, "line": 2}],
    "report": {"ref": "h1", **SCAN_HEAD, "dates": ["2026-03-14", "2026-03-15"], "state": "to check"}}}


def scan_saved(form, answer):
    """The n-th item's form (0 the header's, 1 the row's, 2 the line's) opened and saved, answered with answer -> [the
    box with focus by its id, or the button's words; the boxes tied to the message; the message]."""
    return page_js("""(async () => { ANSWER = [400, %s]; const box = document.createElement("div"); document.body.append(box);
      SgScanCheck.draw(%s, box, () => {}); await turns();
      const opens = box.querySelectorAll("button").filter(b => ["Change…", "Type it in…"].includes(b.textContent));
      fire(opens[%d], "click"); const form = box.querySelector("form"); fire(form, "submit"); await turns();
      const x = document.activeElement, all = [...form.querySelectorAll("input"), ...form.querySelectorAll("select")];
      return [x.id || x.textContent, all.filter(i => i.getAttribute("aria-describedby")).map(i => i.id), form.querySelector(".scan-err").textContent]; })()"""
                   % (json.dumps(answer), json.dumps(SCAN_JOB), form), ["util.js", "scan-check.js"], SCAN_PAGE)


class ScanPage(unittest.TestCase):
    """The card's forms go by the code and field, never by the sentence, which they say as sent."""
    def test_the_box_is_focused_by_its_field(self):
        for form, field, box in ((0, "provider", "sc5h1provider"), (0, "specimen", "sc5h1specimen"), (0, "date", "sc5h1date_2026-03-14"),
                                 (1, "value", "sc5r1value"), (1, "range", "sc5r1range"), (1, "unit", "sc5r1unit"), (1, "flag", "sc5r1flag"),
                                 (2, "test", "sc5u1name"), (2, "date", "sc5u1date"), (2, "value", "sc5u1value")):
            with self.subTest(form=form, field=field):
                self.assertEqual(scan_saved(form, {"detail": "Reworded.", "code": "scan_field", "field": field}), [box, [box], "Reworded."])

    def test_another_answer_leaves_focus_on_save(self):
        words = "The value \"x\" isn't a result as a lab prints one."
        for answer in ({"detail": words}, {"detail": words, "code": "updating", "field": "value"},
                       {"detail": words, "code": "scan_field", "field": "nowhere"}, {"detail": words, "code": "scan_field", "field": "provider"}):
            with self.subTest(**answer):
                self.assertEqual(scan_saved(1, answer), ["Save", [], words])


if __name__ == "__main__":
    unittest.main()
