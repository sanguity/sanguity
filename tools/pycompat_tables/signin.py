"""signin: what the Python server's sign-in does with what it is given, for the Rust server's signin. Each line is a kind,
then cells of JSON, separated by tabs:

  g  address, its group
  u  a name as typed, as a new account keeps it
  p  password, username, the shortest taken, why it is refused or null
  s  a setup code as typed, as it is read
  c  Cookie headers, a cookie's name, the token read or null
  k  secure, URL base, what was done (start, known, logout), the Set-Cookie headers, tokens as TOKEN, dates as DATE
  d  seconds since 1970, the date in a cookie's header
  h  a token, what is stored of it
  o  a session's row, the lengths, the time, whether it is over, how long it lasts
  t  a script of throttle calls, what each answered
  e  the most keys kept, a script of calls on one table, what each answered and how many keys were then kept
  i  a script of ticket calls, what each answered

`lines(seed, scale)` with another seed and a larger scale writes other cases of the same kinds."""
import gzip, json, os, random, re, subprocess, sys, tempfile, unicodedata

CRATE = "server"
UNICODE = "15.0.0"
GZIP = True

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def lines(seed="signin", scale=1):
    # in a process of its own: the server reads its settings as it is imported
    with tempfile.TemporaryDirectory() as data:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SANGUITY_", "CONNECTED_"))}
        env.update(SANGUITY_DATA=data, SANGUITY_KEY_FILE=os.path.join(data, "keys", "data_key"),
                   SANGUITY_BACKUPS=os.path.join(data, "backups"), SANGUITY_RECORDS=os.path.join(data, "records"))
        made = subprocess.run([sys.executable, os.path.abspath(__file__), str(seed), str(scale)], env=env, cwd=ROOT,
                              check=True, capture_output=True, text=True, encoding="ascii")
    return made.stdout.splitlines()


# characters that names, passwords and codes are made of: letters and digits of several scripts, marks, blanks, controls
ODD = ["a", "b", "e", "s", "A", "Z", "0", "1", "7", "_", "-", ".", "!", "|", "%", " ", "  ", "\t", "\n", "\x00", "\x1c",
       "\x85", "\xa0", "\xad", "\u200b", "\u2028", "\u3000", "\ufeff", "\U000e0041", "\u0130", "\u212a", "\u00c9",
       "\u00df", "\u03a3", "\u0663", "\uff15", "\u00b2", "\u00bd", "\u4e09", "\u0301", "\U0001f600", "sanguity", "Ann"]


def some(r, most, pieces=ODD):
    return "".join(r.choice(pieces) for _ in range(r.randrange(most)))


def address(r, few=False):
    n = r.randrange(6 if few else 2 ** 16)
    return f"10.{n // 65536}.{n // 256 % 256}.{n % 256}"


def addresses(r):
    four = ".".join(str(r.choice((0, 1, 10, 127, 192, 255, r.randrange(256)))) for _ in range(4))
    groups = [r.choice((0, 0, 1, 0xffff, 0x2001, 0x2002, r.randrange(65536))) for _ in range(8)]
    six = ":".join(f"{g:x}" for g in groups)
    return [four, six, f"::ffff:{four}", f"2002:{r.randrange(65536):x}:{r.randrange(65536):x}::{r.randrange(9):x}",
            f"2001:0:{r.randrange(65536):x}::{r.randrange(65536):x}:{r.randrange(65536):x}",
            f"2001:db8:{r.randrange(9):x}:{r.randrange(9):x}::{r.randrange(65536):x}"]


def write(seed, scale):
    r = random.Random(f"{seed}")
    from server import accounts, config, db as dbm, main, security as sec
    from starlette.requests import Request
    from starlette.responses import Response

    def out(kind, *cells):
        print("\t".join([kind] + [json.dumps(c, ensure_ascii=True, separators=(",", ":")) for c in cells]))

    for _ in range(60 * scale):
        for a in addresses(r):
            out("g", a, sec.address_group(a))
    for name in ["", "Ann", " Ann \u200b", "\xadA\x00n\tn\x85"] + [some(r, 12) for _ in range(300 * scale)]:
        out("u", name, sec.username_typed(name))
    # every control and format character, and what is on each side of it
    edges = [c for c in range(0x110000) if unicodedata.category(chr(c)) in ("Cc", "Cf")]
    for c in sorted({c + d for c in edges for d in (-1, 0, 1) if c + d >= 0}):
        name = f"a{chr(c)}b"
        out("u", name, sec.username_typed(name))

    def problem(pw, username, least):
        out("p", pw, username, least, sec.password_problem(pw, username, least))

    with gzip.open(os.path.join(ROOT, "server", "passwords", "common.txt.gz"), "rb") as f:
        words = f.read().decode("utf-8").split("\n")[:-1]
    for word in [words[0], words[-1]] + r.sample(words, 5000 * scale):
        word = "".join(c.upper() if r.random() < 0.3 else c for c in word)
        if r.random() < 0.3:
            word = r.choice(("", " ", "1", "!!", "_9 ")) + word + r.choice(("", " ", "2027", "!", "\n", "\u0663"))
        if r.random() < 0.1:
            at = r.randrange(len(word))
            word = word[:at] + r.choice((" ", "\t ", "x")) + word[at:]
        problem(word, r.choice(("", "ann", word[:5])), 8)
    letters = ["a", "n", "s", "A", "N", "g", "u", "i", "t", "y", "sanguity", "SANGUITY", "ann", "1", "2", " ", "!", "\u212a",
               "\u0130", "\u00e9", "correct", "horse", "battery", "staple", "password"]
    for _ in range(1500 * scale):
        pw = some(r, r.choice((3, 6, 12)), letters if r.random() < 0.8 else ODD)
        problem(pw, r.choice(("", "ann", "Ann", "a1n2", "sang", "n", some(r, 5, letters))), r.choice((8, 12, 15)))
    for pw in ("x" * 256, "abcd" * 64, "abcd" * 64 + "e", "abcd", "aaaaaaaaaaaaaaaa", "123456789012", "sanguityannsanguity"):
        problem(pw, "ann", 12)

    code = ["A", "B", "H", "Z", "a", "h", "2", "9", "-", " ", "_", ".", "\u00df", "\u0663", "\u00b2", "\u0130", "\xa0",
            "ABCD", "efgh", "JKLM"]
    for typed in ["", "abcd-efgh-jklm", " ABCD efgh JKLM "] + [some(r, 14, code) for _ in range(300 * scale)]:
        out("s", typed, main.setup_code_typed(typed))

    def request(headers, scheme="http"):
        return Request({"type": "http", "method": "POST", "path": "/", "scheme": scheme, "query_string": b"",
                        "headers": [(b"cookie", h.encode("latin-1")) for h in headers] if headers is not None else [],
                        "client": ("192.0.2.1", 1), "server": ("localhost", 80)})

    parts = ["sg_session", "__Host-sg_session", "sg_device", "=", "=", "=", ";", ";", " ", "\t", "\xa0", "\x85", '"', '"',
             "\\", "\\0", "1", "4", "7", "9", "abc", "TOKEN", ",", "$", "\u00e9", "x" * 99, "x" * 101]
    fixed = [["sg_session=one; sg_session=two"], ["sg_session=one", "sg_session=two"], ["sg_session=" + "x" * 200],
             ["sg_session=" + "x" * 201], ["sg_session="], ["sg_session=one;sg_session="], ['sg_session="a\\073b"'],
             ["sg_session"], ["=sg_session"], []]
    # blanks that are neither a space nor a tab, around a name and a value
    fixed += [[f"sg_session=one; {before}sg_session{after}=two"] for before, after in
              (("\xa0", ""), ("", "\xa0"), ("\x85", ""), ("", "\x85"), ("\t ", " \t"))]
    fixed += [["sg_session=\xa0one\x85"]]
    made = [[("sg_session=" if r.random() < 0.5 else "") + some(r, 12, parts) for _ in range(r.choice((1, 1, 1, 2)))]
            for _ in range(1500 * scale)]
    for at, headers in enumerate(fixed + made):
        name = r.choice(("sg_session", "sg_session", "sg_session", "__Host-sg_session", "sg_device"))
        if at < len(fixed):
            name = "sg_session"
        token = request(headers).cookies.get(name)
        out("c", headers, name, token if token and len(token) <= 200 else None)

    # the cookies as a sign-in and a sign-out set them, by main's own functions over an empty database
    dbm.init()
    sec.set_pepper(bytes(32))
    db = dbm.connect()
    uid = db.execute("INSERT INTO users(username, pw_hash, created) VALUES('ann', 'x', 0)").lastrowid

    def headers_of(response):
        texts = response.headers.getlist("set-cookie")
        texts = [re.sub(r"^((?:__Host-)?sg_session[^=]*|sg_device)=[A-Za-z0-9_-]{43};", r"\1=TOKEN;", t) for t in texts]
        return [re.sub(r"expires=[^;]*;", "expires=DATE;", t) for t in texts]

    for base in ("", "/sanguity", "/a/b.c~d_e-f"):
        config.url_base = lambda base=base: base
        for secure in (False, True):
            scheme = "https" if secure else "http"
            for with_second in (False, True):
                db.execute("UPDATE users SET totp_secret=? WHERE id=?", ("x" if with_second else None, uid))
                response = Response()
                main._start_session(request([], scheme), response, db, uid, None)
                out("k", secure, base, "start " + ("two" if with_second else "one"), headers_of(response))
            # one from plain HTTP, left over at an HTTPS sign-in
            response = Response()
            main._start_session(request([f"{config.session_cookie(False)[0]}=old"], scheme), response, db, uid, None)
            out("k", secure, base, "left", headers_of(response))
            response = Response()
            main._remember_device(request([], scheme), response, db, uid)
            out("k", secure, base, "known", headers_of(response))
            response = Response()
            main.logout(request([], scheme), response, db)
            out("k", secure, base, "logout", headers_of(response))

    import http.cookies
    import time
    real = time.time
    for at in [0, 951827696, 1798848000] + [r.randrange(4 * 10 ** 9) for _ in range(100 * scale)]:
        time.time = lambda at=at: at
        out("d", at, http.cookies._getdate(0))
    time.time = real

    for token in ["", "a", "TOKEN"] + [sec.new_token.__globals__["base64"].urlsafe_b64encode(r.randbytes(32)).decode().rstrip("=")
                                       for _ in range(30 * scale)]:
        out("h", token, sec.token_hash(token))

    class Passkeys:
        def execute(self, *a):
            return self

        def fetchone(self):
            return None

    for _ in range(3000 * scale):
        lengths = {"SESSION_DAYS": r.choice((1, 2, 30)), "SESSION_HOURS_WITHOUT_2FA": r.choice((0, 1, 12, 24, 100, 720)),
                   "SESSION_IDLE_MINUTES": r.choice((0, 0, 1, 5, 60))}
        now = 1_800_000_000
        edge = [lengths["SESSION_DAYS"] * 86400, lengths["SESSION_HOURS_WITHOUT_2FA"] * 3600, 0,
                lengths["SESSION_IDLE_MINUTES"] * 60]
        ago = lambda: r.choice(edge) + r.choice((-1, 0, 1, r.randrange(3_000_000)))
        row = {"id": 1, "s_created": now - ago(), "last_seen": now - ago(), "expires": now - ago() + r.choice((0, 5_000_000)),
               "idp_mfa": int(r.random() < 0.2), "totp_secret": "x" if r.random() < 0.4 else None}
        out("o", row, lengths, now, main._over(Passkeys(), row, now, lengths), main._lifetime(Passkeys(), row, lengths))

    throttle(r, sec, scale, out)
    feeds_and_links(r, sec, scale, out)
    eviction(r, sec, scale, out)
    tickets(r, main, scale, out)


def throttle(r, sec, scale, out):
    import types
    real = sec.time
    names = ["ann", "Ann", " ANN ", "an\u200bn", "ben", "a|b", "a%7Cb", "2fa|1", "pw|ann", "x" * 70, "\u0130nn"]
    for _ in range(150 * scale):
        t, clock = sec.SignInThrottle(), [1_000_000.0]
        sec.time = types.SimpleNamespace(time=lambda: clock[0])
        lowered = {}
        t.limit = lambda kind: lowered.get(kind)
        # one script keeps to a few names and addresses and one or two steps, so that counts add up
        users, ips = r.sample(names, 2), [address(r, True) for _ in range(2)]
        steps = r.sample(("login", "login", "password", "code", "setup", "passkey", "options", "provider"), 2)
        script, answers = [], []
        for _ in range(r.choice((40, 200, 600))):
            move = r.choice((0.0, 0.01, 0.4, 1.0, 29.0, 30.0, 31.0, 61.0, 900.0, 899.5, 3600.0)) if r.random() < 0.25 else 0.01
            clock[0] = round(clock[0] + move, 2)
            if r.random() < 0.02:
                lowered = {"pair": r.choice((None, 0, 3, 5, 9)), "ip": r.choice((None, 10, 25)), "user": r.choice((None, 10))}
                script.append(["lower", lowered["pair"], lowered["ip"], lowered["user"]])
                answers.append(None)
                continue
            step, user, ip = r.choice(steps), r.choice(users), r.choice(ips)
            device, uid = r.choice((None, None, "d" * 64, "e" * 64)), r.choice((None, 1, 2))
            if step == "login":
                args = [user, ip, user if device else None, device]
                typed = user.strip()[:64]
                keys = sec.login_keys(user if device else sec.username_typed(typed), ip, device)
            elif step == "password":
                args, keys = [user, ip], sec.password_keys(user, ip)
            elif step == "code":
                per = r.random() < 0.7
                args, keys = [uid or 3, ip, per], sec.code_keys(uid or 3, ip, per)
            elif step == "setup":
                args, keys = [ip], (sec.key("pair", "setup", ip),)
            elif step == "passkey":
                args, keys = [ip, device, uid], sec.passkey_keys(ip, device, uid=uid)
            elif step == "options":
                args, keys = [ip, device, uid], sec.passkey_keys(ip, device, uid=uid, step="passkey-options")
            else:
                args, keys = [ip, device], sec.oidc_keys(ip, device)
            op = r.choice(("take", "take", "take", "take", "fail", "fail", "wait", "give", "clear"))
            if op in ("clear",) and r.random() < 0.7:
                op = "take"
            if op == "take":
                answer = t.take(*keys)
            elif op == "wait":
                answer = t.wait(*keys)
            else:
                {"fail": t.fail, "give": t.give_back, "clear": t.clear}[op](*keys)
                answer = None
            script.append([op, step, clock[0]] + args)
            answers.append(answer)
        out("t", script, answers)
    # one account guessed at from an address of its own each time, so that its hour's stop is reached and lifted
    for _ in range(4 * scale):
        t, clock = sec.SignInThrottle(), [1_000_000.0]
        sec.time = types.SimpleNamespace(time=lambda: clock[0])
        user, pace = r.choice(names), r.choice((1.0, 20.0, 35.0))
        script, answers = [], []
        for _ in range(450):
            clock[0] = round(clock[0] + r.choice((0.01, pace, pace, 300.0 if r.random() < 0.1 else pace)), 2)
            ip, op = address(r), r.choice(("take", "fail", "fail", "wait"))
            keys = sec.login_keys(sec.username_typed(user.strip()[:64]), ip)
            answer = t.take(*keys) if op == "take" else t.wait(*keys) if op == "wait" else t.fail(*keys)
            script.append([op, "login", clock[0], user, ip, None, None])
            answers.append(answer)
        out("t", script, answers)
    sec.time = real


def feeds_and_links(r, sec, scale, out):
    """The throttles of the calendar feeds' route and the share links' route, by their own keys"""
    import types
    from server import calendar, share_links
    real = sec.time
    for _ in range(40 * scale):
        kind = r.choice(("feed", "link"))
        t = calendar.FeedThrottle() if kind == "feed" else share_links.ShareThrottle()
        clock = [1_000_000.0]
        sec.time = types.SimpleNamespace(time=lambda: clock[0])
        words = ("feed_wrong", "feed") if kind == "feed" else ("link_wrong", "link", "photo")
        word, who = r.choice(words), ["d" * 64, "e" * 64]
        ips = [address(r, True) for _ in range(2)]
        script, answers = [], []
        for _ in range(r.choice((60, 300))):
            clock[0] = round(clock[0] + (r.choice((29.0, 31.0, 900.0)) if r.random() < 0.03 else 0.01), 2)
            step = word if r.random() < 0.8 else r.choice(words)
            if step.endswith("_wrong"):
                arg = r.choice(ips)
                key = "bad:" + arg
            else:
                arg = r.choice(who)
                key = f"{step}:{arg}"
            op = r.choice(("take", "fail", "fail", "wait"))
            answer = t.take(key) if op == "take" else t.wait(key) if op == "wait" else t.fail(key)
            script.append([op, step, clock[0], arg])
            answers.append(answer)
        out("t", script, answers)
    sec.time = real


def eviction(r, sec, scale, out):
    """One table filled past what it keeps. 0.4.2's throttle, but that the key just counted is not one it forgets."""
    import heapq, types

    class Keeps(sec.Throttle):
        def _add(self, keys, now):
            for k in keys:
                times = self._fails.setdefault(k, [])
                times.append(now)
                del times[:-self.MAX_TIMES]
            if len(self._fails) > self.MAX_KEYS:
                for k in [k for k, t in self._fails.items() if now - t[-1] >= self._kept(k.split(":", 1)[0])]:
                    del self._fails[k]
                if len(self._fails) > self.MAX_KEYS:
                    drop = len(self._fails) - self.MAX_KEYS * 9 // 10
                    blocking = lambda k: len(self._fails[k]) >= self.free(k.split(":", 1)[0])
                    for k in heapq.nsmallest(drop, [k for k in self._fails if k not in keys],
                                             key=lambda k: (blocking(k), len(self._fails[k]), self._fails[k][-1])):
                        del self._fails[k]

    real = sec.time
    for _ in range(12 * scale):
        most = r.choice((5, 12, 30, 100))
        t, clock = Keeps(), [1_000_000.0]
        t.MAX_KEYS = most
        sec.time = types.SimpleNamespace(time=lambda: clock[0])
        step = r.choice(("setup", "options", "provider"))
        ips = [f"10.9.{n // 256}.{n % 256}" for n in range(most * 3)]
        script, answers = [], []
        for _ in range(900):
            # never twice at one time, so that which key is idlest is never a toss
            clock[0] = round(clock[0] + (r.choice((100.0, 900.0)) if r.random() < 0.01 else 0.01), 2)
            ip = r.choice(ips[:3]) if r.random() < 0.3 else r.choice(ips)
            if step == "setup":
                args, keys = [ip], (sec.key("pair", "setup", ip),)
            elif step == "options":
                args, keys = [ip, None, None], sec.passkey_keys(ip, step="passkey-options")
            else:
                args, keys = [ip, None], sec.oidc_keys(ip)
            op = r.choice(("take", "fail", "fail", "wait"))
            answer = t.take(*keys) if op == "take" else t.wait(*keys) if op == "wait" else t.fail(*keys)
            script.append([op, step, clock[0]] + args)
            answers.append([answer, len(t._fails)])
        out("e", most, script, answers)
    sec.time = real


def tickets(r, main, scale, out):
    dbm = main.dbm
    real = dbm.now
    for _ in range(100 * scale):
        t, clock, given = main._Tickets(), [1_000_000], []
        dbm.now = lambda: clock[0]
        script, answers = [], []
        for _ in range(r.choice((10, 60))):
            clock[0] += r.choice((0, 0, 0, 0, 0, 1, 99, 299, 300, 301))
            op = r.choice(("issue", "get", "get", "failed", "failed", "failed", "failed", "consume", "invalidate"))
            if op == "issue" or not given:
                uid = r.choice((1, 2, 3))
                given.append(t.issue(uid))
                script.append(["issue", clock[0], uid])
                answers.append(None)
                continue
            # the newest more often than any other, so that one ticket gets several wrong answers while it is good
            at = len(given) - 1 if r.random() < 0.8 else r.randrange(len(given))
            if op == "invalidate":
                uid = r.choice((1, 2, 3))
                t.invalidate(uid)
                script.append([op, clock[0], uid])
                answers.append(None)
                continue
            if op == "get":
                answer = t.get(given[at])
            elif op == "consume":
                taken = t.consume(given[at])
                answer = None if taken is None else taken[0]
            else:
                t.failed(given[at])
                answer = None
            script.append([op, clock[0], at])
            answers.append(answer)
        out("i", script, answers)
    dbm.now = real


if __name__ == "__main__":
    sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
    write(sys.argv[1], int(sys.argv[2]))
