"""Acts (acts.py): settings, About this person, profiles and who has them. Every setting is given one value it takes and
one it refuses, by the route that changes it; one with no route of its own here (the off-site page's) is put as a step
beside the requests, "put <key> <value>", and "refused <key> <value>: <words>" where it isn't taken. About this
person is changed and refused; profiles are made, renamed, shared, left, read as far as, and deleted.

An answer that carries every setting is kept whole the first time of its kind, and after that as {"brief": what it says
of the one changed}. The admin has a second factor from a step of the settings cases on."""
import os
import datetime, json

from acts import Parts

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()

MODULES = ("person", "profiles", "routes_settings", "routes_person", "routes_latest", "routes_news", "settings", "accounts",
           "latest_seen", "whats_new", "server_settings", "main.new_profile", "main.delete_profile", "main.rename_profile",
           "main.share", "main.unshare")
ROUTES = ("settings", "person", "latest", "news")
UNREACHED = {
    "making an account draws its one-time password, which the recorder can't hold still: for the accounts' cases": (
        "accounts.create: raise AccountError(\"That username is taken.\", 409, \"username\")",
        "accounts.create: raise AccountError(\"That username is taken.\", 409, \"username\") (2)",
        "accounts.create: raise AccountError(p, field=\"password\")",
        "accounts.create: raise AccountError(p, field=\"username\")",
    ),
    "raised as the server defines its settings, when it is loaded": (
        "server_settings.define: raise ValueError(f\"{name} is defined twice\")",
        "server_settings.define: raise ValueError(f\"{name}: its default doesn't pass its own check\")",
        "server_settings.define: raise ValueError(f\"{name}: no section of Settings → Install for its group, {group}\")",
        "settings.define: raise ValueError(f\"setting {key} is defined twice\")",
        "settings.define: raise ValueError(f\"setting {key}: a variable's setting is scope='install', private=False\")",
        "settings.define: raise ValueError(f\"setting {key}: its default isn't {env}'s ({v.default!r})\")",
        "settings.define: raise ValueError(f\"setting {key}: no section {section}\")",
        "settings.define: raise ValueError(f\"setting {key}: one kept by profile is scope='user', private (sealed) and screen=False\")",
        "settings.define: raise ValueError(f\"setting {key}: scope must be one of {SCOPES}\")",
        "settings.define: raise ValueError(f\"setting {key}: {env} isn't a variable of config.VARS, or another setting stands for it\")",
    ),
    "reading the settings at the server's start, not a request": (
        "server_settings._days: raise ValueError(text)",
        "server_settings.start: raise _unreadable_at_start(err)",
    ),
    "passes on a failure of the settings file's write: no request makes one fail": (
        "server_settings._write: raise",
    ),
    "the route looks each name up first": (
        "server_settings.change: raise LookupError(f\"There's no setting called {name} here.\")",
    ),
    "only the phone app reads a stored value this way": (
        "settings._value: raise SettingError(\"not a value of this setting\")",
    ),
    "only loading a data file or an export reaches it: for the imports' cases": (
        "profiles._check: raise ValueError(\"it isn't a Sanguity data file (expected an object with an \\\"events\\\" list)\")",
        "profiles.import_dataset: raise",
    ),
    "passes on a failure part way through a delete's own writes: no request makes one fail": (
        "profiles.delete_profile: raise",
    ),
    "a guard against a caller outside a transaction": (
        "profiles.clear_profile: raise RuntimeError(\"clear_profile runs inside a transaction\")",
    ),
    "the server's start refusing a data folder, not a request": (
        "profiles.check_folders: raise SystemExit(",
    ),
    "the restart settings' names are each looked up first": (
        "routes_settings.restart_values: raise HTTPException(409, str(e))",
    ),
    "passes on a failure of the file's or the log's write: no request makes one fail": (
        "routes_settings.restart_values: raise HTTPException(500, f\"Not saved: {server_settings.path()} couldn't be written ({type(e).__name__}).\")",
    ),
}
MEANWHILE = "the membership another connection changes as the change begins (a step before it)"
REFUSED_WRITES = (
    (403, r"/settings/meds[.]refillLead$", MEANWHILE),
    (404, r"/person$", MEANWHILE),
    (403, r"/api/profiles/[0-9]+$", MEANWHILE),
    (404, r"/members$", MEANWHILE),
)
# requests whose answer stays whole where the case keeps only a part: each route's answer whole once
WHOLE = {
    "acts/access-ends": (
        ("POST", r"/api/me/notify/topic$"),
        ("POST", r"/calendar$"),
        ("POST", r"/links$"),
        ("POST", r"/manual$"),
        ("POST", r"/watch/receiver/rotate$"),
        ("PUT", r"/api/me/notify$"),
    ),
    "acts/person": (
        ("DELETE", r"/person/heights/[^/]+$"),
        ("POST", r"/person/heights$"),
    ),
    "acts/profiles": (
        ("PUT", r"/api/settings/install/[^/]+$"),
        ("PUT", r"/api/settings/user/[^/]+$"),
    ),
    "acts/settings-carried": (
        ("PUT", r"/settings/[^/]+/name$"),
    ),
    "acts/settings-install": (
        ("POST", r"/api/settings/install/reset$"),
    ),
    "acts/settings-pages": (
        ("POST", r"/api/settings/install/restart$"),
        ("POST", r"/api/settings/install/taken/seen$"),
        ("POST", r"/api/settings/install/updates/seen$"),
        ("PUT", r"/api/settings/install/defaults/[^/]+$"),
        ("PUT", r"/api/settings/install/restart/values$"),
    ),
    "acts/settings-profile": (
        ("POST", r"/settings/reset$"),
    ),
}


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    return [(f"acts/{name}", "UTC", AT, play) for name, play in (
        ("settings-profile", profile_settings), ("settings-user", user_settings), ("settings-install", install_settings),
        ("settings-pages", install_pages), ("person", about_person), ("profiles", profiles),
        ("settings-values", values_refused), ("settings-restart-values", restart_values_refused), ("settings-carried", carried),
        ("access-ends", access_ends))]


def _view(name, **more):
    return {"name": name, "labs": ["ALT"], **more}


# {key: [values refused]}, each with its own words or its own reason
REFUSED = {
    "overview.keyLabs": [["x"] * 501, [str(n) for n in range(51)], [1], ["x" * 121]],
    "labNicknames": [{str(n): "x" for n in range(501)}],
    "visitWorkouts": ["x", ["x"], [{"match": ""}], [{"match": "a", "regex": "yes"}], [{"match": str(n)} for n in range(51)],
                      *([{"match": m, "regex": True}] for m in (
                          "a" * 101, "(", "(?P<x>a)", "(?i)a", "(?i:a)", "(a)\\1", "a(?=b)", "\\Aa", "[]a]", "a?" * 9, "a{101}",
                          "a*b*c*", "(a+)+", "(a|b)" * 9, "a?" * 8 + "|b", "a*b*" + "(a|b)" * 6))],
    "milestones": ["x", ["x"], [{"date": "2026-02-30"}], [{"date": "2026-01-01", "label": 1}],
                   [{"date": "2026-01-01", "primary": "yes"}],
                   [{"date": "2026-01-01", "primary": True}, {"date": "2026-01-02", "primary": True}],
                   [{"date": f"2026-01-01", "label": str(n)} for n in range(51)]],
    "trends.views": ["x", ["x"], [{"name": "a", "other": 1}], [_view("a"), _view("A")], [{"name": "a", "labs": []}],
                     [_view("a", default="yes")], [_view("a", default=True), _view("b", default=True)],
                     [_view(str(n)) for n in range(31)]],
    "tabs": ["x", {"order": "x"}, {"hidden": ["overview", "health", "medications", "timeline", "documents", "labs", "costs"]}],
    "costs.paymentChoices": [{"csv": "x"}, {"made": {}}],
    "keyDocs": [{f"made:{n}": {"kind": "poa", "kept": "x"} for n in range(100)}],
}
REFUSED_OWN = {"units": ["x", {"lab": "x"}], "dates.timeZone": ["x y", "Mars/Base"], "household.left": [[0], "x"]}
REFUSED_INSTALL = {
    "host.publicOrigins": [5, ["http://a b"], [f"https://a{n}.example.com" for n in range(21)]],
    "notify.url": ["ftp://ntfy.example.com"],
    "instance.name": [5, "x" * 41],
    "security.idleMinutes": [2],
}
# ones the page has no field for: put beside the requests
REFUSED_BESIDE = {
    "outside.blocked": ["x", ["a b"]],
    "offsite.endpoint": [5, "https://a b", "https://[x", "https://made:pw@storage.example.com", "ftp://storage.example.com",
                         "sftp://storage.example.com/path", "http://storage.example.com"],
    "offsite.bucket": [5, "a/../b"],
    "offsite.prefix": [5, "a//b"],
    "offsite.user": [5, "a:b"],
    "documents.views": [{"1": [{"name": " "}]}],
}


def values_refused(s):
    """Each way a setting's value is refused, with its words."""
    second_factor(s)
    for key, bad in REFUSED.items():
        if key == "keyDocs":   # one mark held first: a hundred more are over the most
            s.ask("editor", "PUT", "settings/keyDocs", {"value": {"made:held": {"kind": "poa"}}})
            brief(s, marked=1)
        for value in bad:
            s.ask("editor", "PUT", f"settings/{key}", {"value": value}, want=400)
    for key, bad in REFUSED_OWN.items():
        for value in bad:
            s.ask("viewer", "PUT", f"/api/settings/user/{key}", {"value": value}, want=400)
    s.clock(s.instant + 61)
    for key, bad in REFUSED_INSTALL.items():
        for value in bad:
            s.ask("admin", "PUT", f"/api/settings/install/{key}", {"value": value}, want=400)
    for key, bad in REFUSED_BESIDE.items():
        for value in bad:
            beside(s, key, value, refused=True)
    # fewer days of activity kept: asked first, with how many entries would go
    s.clock(s.instant + 200 * 86400)
    s.ask("admin", "PUT", "/api/settings/install/activity.days", {"value": 100}, want=409)


RESTART_REFUSED = {
    "UPLOAD_MAX_FILES": ["x", 0],
    "FORWARDED_ALLOW_IPS": [",", "*,10.0.0.1", "10.0.0.5/8", "0.0.0.0/1,128.0.0.0/1", ",".join(f"10.0.0.{n}" for n in range(101))],
    "TZ": ["123", "Mars/Base"],
    "RECEIVER_TRUSTED_PROXIES": ["*", "10.0.0.0/7", "12.0.0.0/8,13.0.0.0/8"],
    "URL_BASE": ["x" * 101, "/a b", "/api/x"],
    "HTTPS_CERT": ["x" * 301, "/etc/made.pem"],
    "HTTPS_HSTS": ["x"],
    "OUTBOUND_PROXY": ["http://made@proxy.lan:3128", "proxy.lan", "x" * 301],
    "OUTBOUND_PROXY_USER": ["a b"],
    "OUTBOUND_PROXY_BYPASS": ["a_b!", ",".join(f"a{n}" for n in range(101))],
    "SHARING_ADDRESS": ["x" * 301, "https://share.example.com:x", "https://made@share.example.com", "https://share.example.com/path",
                        "http://share.example.com"],
    "SHARING_PORT": [80, "x"],
}


def _certificate(days):
    """A made-up certificate and its key, the same each time, ending days after AT."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "made.example.com")])
    at = datetime.datetime.fromtimestamp(AT, datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(at - datetime.timedelta(days=900)).not_valid_after(at + datetime.timedelta(days=days))
            .sign(key, None))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def restart_values_refused(s):
    """Each way a setting that waits for a restart is refused, and certificate files that can't be used."""
    second_factor(s)
    values = "/api/settings/install/restart/values"
    for name, bad in RESTART_REFUSED.items():
        s.clock(s.instant + 61)   # (the sign-in fresh again)
        for value in bad:
            s.ask("admin", "PUT", values, {"values": {name: value}}, want=400)
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", values, {"values": {"SHARING_PORT": 8444}}, want=400)
    for port in (8000, 8443):
        s.ask("admin", "PUT", values, {"values": {"SHARING_PORT": port, "SHARING_ADDRESS": "https://share.example.com"}}, want=400)
    s.ask("admin", "PUT", values, {"values": {"SHARING_TLS": "builtin"}}, want=400)
    # a list of trusted proxies that leaves out the one this request came through
    s.ask("admin", "PUT", values, {"values": {"FORWARDED_ALLOW_IPS": "10.0.0.1"}}, want=409, peer="10.9.9.9")

    def files(name, make):
        def do(db):
            from server import config
            cert, key = make()
            for path, body in (("made.pem", cert), ("made.key", key)):
                with open(os.path.join(config.DATA_DIR, path), "wb") as f:
                    f.write(body)
        s.step(name, do)
    pair = {"values": {"HTTPS_CERT": "made.pem", "HTTPS_KEY": "made.key"}}
    files("certificate files that aren't PEM", lambda: (b"made up\n", b"made up\n"))
    s.ask("admin", "PUT", values, pair, want=400)
    s.clock(s.instant + 61)
    files("a certificate that has expired, and its key", lambda: _certificate(-1))
    s.ask("admin", "PUT", values, pair, want=400)

    def folder(db):
        from server import config
        os.mkdir(os.path.join(config.DATA_DIR, "made-folder"))
    s.step("a folder where a certificate is named", folder)
    s.ask("admin", "PUT", values, {"values": {"HTTPS_CERT": "made-folder", "HTTPS_KEY": "made.key"}}, want=400)


def carried(s):
    """Settings saved under a lab's name as an older import had it, applied to the lab and then saved as its own; one
    target of a person's beside another; the latest a due date may be."""
    def lab(name, n):
        return {"name": name, "unit": "U/L", "panel": "Made", "key": f"made:lab{n}", "pts": [[f"2026-10-0{n}", 20, 5, 40]], "txt": []}
    s.records({"events": [], "details": {}, "costs": [], "labs": [lab("ALT", 1), lab("ALT (SGPT)", 2), lab("Platelet Count", 3)]})
    old = "ALT (SGPT)"
    for key, value in (("labNicknames", {old: "Liver"}), ("overview.keyLabs", [old]), ("trends.defaultLabs", [old]),
                       ("trends.views", [{"name": "Made", "labs": [old]}]),
                       ("ranges.overrides", [{"lab": old, "unit": "U/L", "low": 5, "high": 40}])):
        beside(s, key, value)
    got = s.ask("editor", "GET", "settings")
    s.ask("editor", "PUT", "settings/overview.keyLabs", {"value": [old, "Platelet Count"], "was": got["overview"]["keyLabs"]})
    brief(s, key="overview.keyLabs")
    s.ask("editor", "PUT", "settings/trends.defaultLabs", {"value": [old]})
    brief(s, key="trends.defaultLabs")
    for name, to in (("Platelet Count", "Platelet Count"), ("ALT", "ALT"), ("ALT", "")):
        s.ask("editor", "PUT", "settings/labNicknames/name", {"name": name, "to": to})
        brief(s, renamed=name, to=to)
    s.ask("editor", "PUT", "person", {"targets": {"weight": {"low": 60, "high": 80, "unit": "kg"}}})
    brief(s, target="weight")
    s.ask("editor", "PUT", "person", {"targets": {"steps": {"low": 8000}}})
    brief(s, target="steps")
    s.ask("editor", "PUT", "person", {"birthDate": "1980-04-30"})
    brief(s, born="1980-04-30")
    s.ask("editor", "PUT", "person", {"dueDate": "1980-09-18"}, want=400)
    s.ask("editor", "PUT", "person", {"dueDate": "1980-09-17"})
    brief(s, due="1980-09-17")


def access_ends(s):
    """What a person's access held, given one of each, then the role lowered, the access removed and given again: asked
    after by them too. Sharing with a disabled account, and access that ends while a change waits to be written."""
    first, second = s.records(_records(), _records())
    member = "members"
    second_factor(s)

    def role(name, want=200):
        s.ask("owner", "PUT", member, {"username": "editor", "role": name}, want=want)
        brief(s, role=name)

    def url(db):
        from server import db as dbm, settings
        with dbm.transaction(db):
            settings.put(db, "notify.url", "https://ntfy.example.com", scope="install")
    s.step("put notify.url", url)
    role("owner")
    s.ask("editor", "POST", "links", {"label": "Made link", "sections": ["results"], "hours": 24})
    brief(s, made="link")
    s.ask("editor", "POST", "calendar", {"tz": "UTC"})
    brief(s, made="calendar")
    s.ask("editor", "POST", "watch/receiver/rotate")
    brief(s, made="secret")
    s.ask("editor", "POST", "/api/me/notify/topic")
    brief(s, made="topic")
    for kind in ("results", "doses"):
        s.ask("editor", "PUT", "/api/me/notify", {"profile": s.pid, "kind": kind, "on": True})
        brief(s, on=kind)
    for end in ("latest/seen", "news/seen"):
        s.ask("editor", "PUT", end, {"import": first})
        brief(s, up_to=first)
    s.ask("editor", "PUT", "doc-views", {"value": [{"name": "Made view"}]})
    for name in ("editor", "viewer"):
        role(name)
    s.ask("owner", "DELETE", f"{member}/{s.db.execute('SELECT id FROM users WHERE username=?', ('editor',)).fetchone()[0]}")
    for end in ("settings", "person", "latest/seen", "news"):
        s.ask("editor", "GET", end, want=404)
    s.ask("editor", "PUT", "latest/seen", {"import": second}, want=404)
    s.ask("editor", "PUT", "settings/theme", {"value": "dark"}, want=404)
    role("editor")
    for end in ("latest/seen", "news"):
        s.ask("editor", "GET", end)
    # a membership gone with nothing tidied behind it (as an older version left one): sharing again tidies first
    s.ask("editor", "PUT", "latest/seen", {"import": first})
    brief(s, up_to=first)

    def gone(db):
        db.execute("DELETE FROM memberships WHERE profile_id=? AND user_id=(SELECT id FROM users WHERE username='editor')", (s.pid,))
    s.step("the editor's membership is gone, nothing else", gone)
    role("editor")
    # a marker asked past the profile's newest import, with a later one in another profile
    other = s.ask("owner", "POST", "/api/profiles", {"name": "Other"})["id"]

    def elsewhere(db):
        from server import db as dbm, records
        with dbm.transaction(db):
            records.store(db, other, _records(), "upload")
    s.step("an import into the other profile", elsewhere)
    s.ask("viewer", "PUT", "latest/seen", {"import": 999})
    brief(s, up_to=999)
    # what is new to one person: what came after their marker and they didn't type in
    s.ask("viewer", "PUT", "latest/seen", {"import": second})
    brief(s, up_to=second)
    s.ask("editor", "PUT", "latest/seen", {"import": second})
    brief(s, up_to=second)
    s.ask("editor", "POST", "manual", {"rows": [{"date": "2026-11-01", "test": "ALT", "value": "30", "unit": "U/L"}], "save": True})
    brief(s, typed=1)

    def more(db):
        from server import db as dbm, records
        with dbm.transaction(db):
            records.store(db, s.pid, {"events": [], "details": {}, "costs": [], "labs": [
                {"name": "AST", "unit": "U/L", "panel": "Made", "key": "made:ast", "pts": [["2026-11-02", 20, 5, 40]], "txt": []}]},
                          "upload")
    s.step("an import brings a result", more)
    for by in ("viewer", "editor"):
        s.ask(by, "GET", "latest/seen")
    # a disabled account: its notifications end, and nothing is shared with it
    theirs = s.db.execute("SELECT id FROM users WHERE username='none'").fetchone()[0]
    s.clock(s.instant + 61)
    s.ask("admin", "PATCH", f"/api/users/{theirs}", {"disabled": True})
    s.ask("owner", "PUT", member, {"username": "none", "role": "viewer"}, want=404)
    # access that ends while a change waits to be written
    s.meanwhile("editor", "viewer")
    s.ask("editor", "PUT", "settings/meds.refillLead", {"value": 5}, want=403)
    role("editor")
    s.meanwhile("editor")
    s.ask("editor", "PUT", "person", {"sex": "male"}, want=404)
    role("owner")
    s.meanwhile("editor", "editor")
    s.ask("editor", "PATCH", f"/api/profiles/{s.pid}", {"name": "Late"}, want=403)
    role("owner")
    s.meanwhile("editor")
    s.ask("editor", "PUT", member, {"username": "viewer", "role": "editor"}, want=404)


def brief(s, **said):
    """The last step's answer kept as only what's said here."""
    s.brief(said)


def beside(s, key, value, refused=False):
    """A setting put as a step beside the requests, as the command line and an import do; refused: the words of it."""
    from server import db as dbm, settings
    words = []

    def put(db):
        try:
            with dbm.transaction(db):
                settings.put(db, key, value, scope=settings.SETTINGS[key].scope, pid=s.pid if settings.SETTINGS[key].scope == "profile" else None)
        except settings.SettingError as e:
            words.append(str(e))
    s.step(f"put {key} {json.dumps(value)}", put)
    if bool(words) != refused:
        raise AssertionError(f"{key} {value!r}: {words}")
    if words:
        s.steps[-1]["do"] = f"refused {key} {json.dumps(value)}: {words[0]}"


def second_factor(s):
    """From here on the admin has a second factor of their own, as an admin of a server with more than one account needs."""
    def do(db):
        from server import crypto
        db.execute("UPDATE users SET totp_secret=? WHERE username='admin'", (crypto.enc("MADEUPSECRET2345"),))
    s.step("the admin turns on a second factor", do)


# ---------------------------------------------------------------- every setting, one value taken and one refused

# {key: (taken, refused)} of a profile's settings
PROFILE = {
    "overview.keyLabs": (["Hemoglobin", "ALT"], "Hemoglobin"),
    "trends.defaultLabs": (["ALT"], [1]),
    "labNicknames": ({"Platelet Count": "Plates"}, ["Plates"]),
    "sources": ({"Made Clinic": "Clinic"}, "Clinic"),
    "overview.homeTiles": (["bp"], ["sleep debt"]),
    "summary.ticked": (["bmi"], "bmi"),
    "visitWorkouts": ([{"match": "physio", "name": "Physio", "minutes": 30}], [{"match": "physio", "name": "Physio", "minutes": 0}]),
    "milestones": ([{"date": "2026-03-01", "name": "Made-up milestone", "primary": True}], [{"date": "someday", "name": "x"}]),
    "tabs": ({"order": ["overview", "timeline"], "hidden": ["timeline"]}, {"order": ["nowhere"], "hidden": []}),
    "trends.views": ([{"name": "Made view", "labs": ["ALT"]}], "Made view"),
    "ranges.overrides": ([{"lab": "ALT", "unit": "U/L", "low": 5, "high": 40}], [{"lab": "ALT"}]),
    "person.birthDate": ("1980-04-30", "1850-01-01"),
    "person.sex": ("female", "other"),
    "person.heights": ([{"date": "2026-05-01", "cm": 170, "unit": "cm"}], ["170"]),
    "person.maxHr": (180, 5000),
    "person.dueDate": ("2026-05-01", "May"),
    "person.bloodType": ("O+", "C+"),
    "person.contacts": ([{"name": "Made Person", "relationship": "friend", "phone": "+1 555 0100"}], [{"name": "Made"}]),
    "emergency.card": ({"name": "Made Person"}, "a card"),
    "person.targets": ({}, "none"),
    "costs.taxStart": (4, 13),
    "costs.paymentChoices": ({}, "all"),
    "journal.groups": ([{"name": "Made group", "symptoms": ["Made ache", "Made itch"]}], "Made group"),
    "meds.refillLead": (14, 0),
    "keyDocs": ({"made:letter": {"kind": "poa", "kept": "  In  the drawer "}}, "poa"),
}
USER = {
    "theme": ("dark", "pink"),
    "textSize": ("large", "huge"),
    "tone": ("cool", "loud"),
    "inRange": ("green", "red"),
    "guide": ("done", "later"),
    "latest.show": ("new", "some"),
    "dates.timeZone": ("Europe/Paris", "Mars/Base"),
    "dates.format": ("ymd", "backwards"),
    "household.left": ([], "all"),
    "household.start": (True, "yes"),
    "units": ({"lab": "si"}, {"lab": "metric-ish"}),
}
INSTALL = {
    "sync.attachAuto": (False, "no"),
    "sync.attachMaxMB": (10, 0),
    "sync.attachTypes": (["pdf"], ["video"]),
    "sync.attachBudgetMB": (100, 0),
    "sync.staleDays": (7, 400),
    "host.publicOrigins": (["http://localhost", "https://health.example.com"], ["health.example.com"]),
    "phone.uploadUrl": ("https://health.example.com/ingest", "health.example.com"),
    "notify.url": ("https://ntfy.example.com", "http://ntfy.example.com"),
    "security.sessionDays": (14, 0),
    "security.sessionHours": (10, 13),
    "security.idleMinutes": (1440, 2),
    "security.profiles": ("everyone", "nobody"),
    "security.passwordMin": (14, 8),
    "security.passwordMin2fa": (10, 2),
    "security.tempPasswordDays": (3, 0),
    "security.reauthMinutes": (3, 10),
    "security.cookieSecure": ("never", "sometimes"),
    "security.triesHere": (4, 9),
    "security.triesAddress": (15, 5),
    "security.triesAccount": (20, 5),
    "experimental.connectedSources": (True, "on"),
    "directory.weekly": (True, 1),
    "ocr.languages": (["deu"], ["German!"]),
    "ocr.downloads": (True, "yes"),
    "activity.days": (400, 5),
    "instance.name": ("Home", "x" * 200),
    "updates.check": (True, "yes"),
    "outside.none": (True, "yes"),
    "outside.healthLinks": (False, "no"),
    "outside.signIn": (False, "no"),
    "outside.notifications": (False, "no"),
    "outside.directory": (False, "no"),
    "outside.offsite": (False, "no"),
    "outside.blocked": (["blocked.example.com"], "blocked.example.com"),
}
# set from their own page: the settings routes refuse them
OFFSITE = {
    "offsite.kind": ("s3", "tape"),
    "offsite.endpoint": ("https://storage.example.com", "storage"),
    "offsite.region": ("eu-made-1", "eu made"),
    "offsite.bucket": ("made-bucket", "../up"),
    "offsite.prefix": ("made/folder", "made/../folder"),
    "offsite.addressing": ("virtual", "sideways"),
    "offsite.user": ("made-user", "made:user"),
    "offsite.send": ("daily", "hourly"),
    "offsite.keepDaily": (3, -1),
    "offsite.keepWeekly": (2, -1),
    "offsite.keepMonthly": (6, -1),
    "offsite.deletes": ("storage", "sometimes"),
    "offsite.lockDays": (30, -1),
    "offsite.check": ("off", "yearly"),
    "offsite.limitKbps": (512, -1),
    "offsite.escrow": (False, "no"),
}


def profile_settings(s):
    first = True
    for key, (taken, refused) in PROFILE.items():
        answer = s.ask("editor", "PUT", f"settings/{key}", {"value": taken})
        if not first:
            held = answer
            for part in key.split("."):
                held = held.get(part) if isinstance(held, dict) else None
            brief(s, value=held)
        first = False
        s.ask("editor", "PUT", f"settings/{key}", {"value": refused}, want=400)
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, "PUT", "settings/meds.refillLead", {"value": 5}, want=want)
        s.ask(by, "DELETE", "settings/meds.refillLead", want=want)
    for by, want in (("admin", 404), (None, 401)):
        s.ask(by, "PUT", "settings/meds.refillLead", {"value": 5}, want=want)
    # a change made from a value read before
    s.ask("owner", "PUT", "settings/meds.refillLead", {"value": 5, "was": 7}, want=409)
    s.ask("owner", "PUT", "settings/meds.refillLead", {"value": 5, "was": 7, "was_before": 14}, want=200)
    brief(s, refillLead=5)
    s.ask("owner", "PUT", "settings/no.such", {"value": 1}, want=404)
    s.ask("owner", "DELETE", "settings/no.such", want=404)
    s.ask("owner", "PUT", "settings/documents.views", {"value": []}, want=404)
    s.ask("editor", "DELETE", "settings/meds.refillLead")
    brief(s, reset="meds.refillLead")
    s.ask("editor", "DELETE", "settings/meds.refillLead")   # nothing left to reset: nothing logged
    brief(s, reset=None)
    s.ask("editor", "PUT", "settings/sync.staleDays", {"value": 5}, want=403)   # the server's: an admin's
    s.ask("editor", "PUT", "settings/offsite.kind", {"value": "s3"}, want=403)
    s.ask("editor", "PUT", "settings/theme", {"value": "light"})
    brief(s, theme="light")
    s.ask("viewer", "PUT", "settings/theme", {"value": "dark"})
    brief(s, theme="dark")
    s.ask("editor", "PUT", "settings/labNicknames/name", {"name": "ALT", "to": "Liver"})
    brief(s, renamed="ALT")
    s.ask("editor", "PUT", "settings/labNicknames/name", {"name": "ALT"})
    brief(s, renamed=None)
    s.ask("editor", "PUT", "settings/meds.refillLead/name", {"name": "ALT", "to": "Liver"}, want=400)
    s.ask("editor", "PUT", "settings/documents.views/name", {"name": "a"}, want=404)
    s.ask("editor", "PUT", "settings/no.such/name", {"name": "a"}, want=404)
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, "PUT", "settings/labNicknames/name", {"name": "ALT", "to": "x"}, want=want)
    for by, want in (("none", 404), ("admin", 404)):
        s.ask(by, "POST", "settings/reset", {"section": "names"}, want=want)
    s.ask("viewer", "POST", "settings/reset", {"section": "names"}, want=403)
    s.ask("editor", "POST", "settings/reset", {"section": "nowhere"}, want=404)
    s.ask("editor", "POST", "settings/reset", {"section": "documents"}, want=404)
    got = s.ask("editor", "POST", "settings/reset", {"section": "names"})
    brief(s, reset=got["reset"], kept=got["kept"])
    got = s.ask("viewer", "POST", "settings/reset", {"section": "appearance"})   # their own
    brief(s, reset=got["reset"], kept=got["kept"])
    got = s.ask("owner", "POST", "settings/reset", {"section": "names"})
    brief(s, reset=got["reset"], kept=got["kept"])
    s.ask("owner", "PUT", "settings/labNicknames/name", {"name": "ALT", "to": "Liver"})
    brief(s, renamed="ALT")


def user_settings(s):
    for key, (taken, refused) in USER.items():
        got = s.ask("viewer", "PUT", f"/api/settings/user/{key}", {"value": taken})
        brief(s, value=got.get(key))
        s.ask("viewer", "PUT", f"/api/settings/user/{key}", {"value": refused}, want=400)
    for by in ("owner", "editor", "none"):
        s.ask(by, "PUT", "/api/settings/user/theme", {"value": "light"})
        brief(s, theme="light")
        s.ask(by, "POST", "/api/settings/user/reset", {"section": "appearance"})
        brief(s, reset="appearance")
    s.ask("viewer", "POST", "/api/settings/user/reset", {"section": "appearance"})   # what's set goes, one line
    s.ask("viewer", "POST", "/api/settings/user/reset", {"section": "nowhere"}, want=404)
    s.ask(None, "PUT", "/api/settings/user/theme", {"value": "dark"}, want=401)
    # filled in by the first page after a sign-in: only where there's none, and not logged
    s.ask("owner", "PUT", "/api/settings/user/dates.timeZone", {"value": "Asia/Tokyo", "if_unset": True})
    brief(s, zone="Asia/Tokyo")
    s.ask("owner", "PUT", "/api/settings/user/dates.timeZone", {"value": "Europe/Paris", "if_unset": True})
    brief(s, zone="Asia/Tokyo")
    s.ask("owner", "PUT", "/api/settings/user/dates.timeZone", {"value": "Nowhere", "if_unset": True}, want=400)
    s.ask("owner", "PUT", "/api/settings/user/theme", {"value": "dark", "was": "light"}, want=409)
    s.ask("owner", "PUT", "/api/settings/user/meds.refillLead", {"value": 3}, want=404)
    s.ask("owner", "PUT", "/api/settings/user/no.such", {"value": 3}, want=404)
    s.ask("owner", "PUT", "/api/settings/user/documents.views", {"value": []}, want=404)


def install_item(answer, key):
    for section in answer["sections"]:
        for item in section["settings"]:
            if item["key"] == key:
                return item["value"]
    return None


def install_settings(s):
    # shared with the admin, who has no second factor yet
    s.ask("owner", "PUT", "members", {"username": "admin", "role": "editor"})
    s.ask("admin", "PUT", "settings/sync.staleDays", {"value": 9}, want=403)
    s.ask("admin", "PUT", "/api/settings/install/sync.staleDays", {"value": 9}, want=403)
    second_factor(s)
    for key, (taken, refused) in INSTALL.items():
        path = f"/api/settings/install/{key}"
        s.ask("admin", "PUT", path, {"value": refused}, want=400)
        s.clock(s.instant + 61)   # the admin's sign-in is as new
        typed = None
        if key in ("host.publicOrigins", "security.cookieSecure"):
            typed = s.ask("admin", "PUT", path, {"value": taken}, want=409)["detail"]["confirm"]["type"]
        answer = s.ask("admin", "PUT", path, {"value": taken, **({"confirm": typed} if typed else {})})
        brief(s, value=install_item(answer, key))
    for key, (taken, refused) in OFFSITE.items():
        beside(s, key, taken)
        beside(s, key, refused, refused=True)
        if key == "offsite.kind":
            s.ask("admin", "PUT", f"/api/settings/install/{key}", {"value": "off"}, want=403)
            s.ask("admin", "DELETE", f"settings/{key}", want=403)
    s.ask("admin", "POST", "/api/settings/install/reset", {"section": "offsite"}, want=403)
    for by in ("owner", "editor", "viewer", "none"):
        s.ask(by, "PUT", "/api/settings/install/sync.staleDays", {"value": 2}, want=403)
        s.ask(by, "POST", "/api/settings/install/reset", {"section": "sync"}, want=403)
    for by in ("owner", "editor"):
        s.ask(by, "DELETE", "settings/sync.staleDays", want=403)
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", "/api/settings/install/no.such", {"value": 1}, want=404)
    s.ask("admin", "PUT", "/api/settings/install/theme", {"value": "dark"}, want=404)
    s.ask("admin", "PUT", "/api/settings/install/sync.staleDays", {"value": 7})   # held already: nothing to do
    brief(s, value=7)
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", "/api/settings/install/sync.staleDays", {"value": 8, "was": 1}, want=409)
    s.ask("admin", "PUT", "settings/sync.staleDays", {"value": 8})   # by the profile's route
    brief(s, value=8)
    s.clock(s.instant + 600)
    # a sign-in that's no longer fresh
    def stale(db):
        db.execute("UPDATE sessions SET verified_at=verified_at-3600")
    s.step("the sign-ins are an hour old", stale)
    s.ask("admin", "PUT", "/api/settings/install/sync.staleDays", {"value": 9}, want=403)
    s.ask("admin", "DELETE", "settings/sync.staleDays", want=403)
    s.clock(s.instant + 61)
    s.ask("admin", "DELETE", "settings/sync.staleDays")
    brief(s, reset="sync.staleDays")
    s.ask("admin", "DELETE", "settings/sync.staleDays")
    brief(s, reset=None)
    s.ask("admin", "POST", "/api/settings/install/reset", {"section": "nowhere"}, want=404)
    s.clock(s.instant + 61)
    got = s.ask("admin", "POST", "/api/settings/install/reset", {"section": "sync"})
    brief(s, reset=got["reset"])
    got = s.ask("admin", "POST", "/api/settings/install/reset", {"section": "sync"})
    brief(s, reset=got["reset"])
    # back to the default asks first, as the change did
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", "/api/settings/install/security.cookieSecure", {"value": "always"}, want=409)   # asked, not done
    s.ask("admin", "DELETE", "settings/security.cookieSecure")
    brief(s, reset="security.cookieSecure")
    s.clock(s.instant + 61)
    got = s.ask("admin", "POST", "/api/settings/install/reset", {"section": "security"})
    brief(s, reset=got["reset"])
    # a shorter sign-in that would end the ones left unused: asked first, with how many
    s.clock(s.instant + 61)
    s.step("the other sign-ins have been unused for an hour", lambda db: db.execute(
        "UPDATE sessions SET last_seen=last_seen-3600 WHERE user_id IN (SELECT id FROM users WHERE username='none')"))
    got = s.ask("admin", "PUT", "/api/settings/install/security.idleMinutes", {"value": 30}, want=409)
    s.ask("admin", "PUT", "/api/settings/install/security.idleMinutes", {"value": 30, "confirm": got["detail"]["confirm"]["type"]})
    brief(s, value=30)


def install_pages(s):
    """The install's own pages: who may ask, and the few of their changes that reach nobody outside."""
    second_factor(s)
    pages = (("POST", "/api/settings/install/taken/seen", None), ("PUT", "/api/settings/install/defaults/dates.format", {"value": "ymd"}),
             ("POST", "/api/settings/install/updates/check", None), ("POST", "/api/settings/install/updates/seen", None),
             ("POST", "/api/settings/install/updates/apply", {"version": "9.9.9"}),
             ("POST", "/api/settings/install/updates/cancel", None),
             ("PUT", "/api/settings/install/restart/values", {"values": {}}), ("POST", "/api/settings/install/restart", None))
    for method, path, body in pages:
        for by in ("owner", "editor", "viewer", "none"):
            s.ask(by, method, path, body, want=403)
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", "/api/settings/install/defaults/theme", {"value": "dark"}, want=404)
    s.ask("admin", "PUT", "/api/settings/install/defaults/dates.format", {"value": "backwards"}, want=400)
    for value in ("ymd", "ymd", None, None):
        s.clock(s.instant + 61)
        s.ask("admin", "PUT", "/api/settings/install/defaults/dates.format", {"value": value})
        brief(s, value=value)
    s.ask("admin", "POST", "/api/settings/install/updates/check", want=409)
    s.clock(s.instant + 61)
    s.ask("admin", "POST", "/api/settings/install/updates/apply", {"version": "9.9.9"}, want=409)
    s.ask("admin", "POST", "/api/settings/install/updates/cancel", want=409)
    restart_refused(s)
    restart_taken(s)


def restart_taken(s):
    """A value saved for the next start and put back, Restart now, and what the admin's pages mark as seen."""
    values = "/api/settings/install/restart/values"

    def quiet(answer):
        s.brief({k: answer[k] for k in ("pending", "restarting", "changes", "updated", "taken") if k in answer})
    def dated(db):
        from server import server_settings
        real = server_settings.change
        server_settings.change = lambda values, by=None, now=None: real(values, by, s.instant)
    s.step("the settings file is dated by the clock", dated)
    for value in (500, "500", None):
        s.clock(s.instant + 61)
        quiet(s.ask("admin", "PUT", values, {"values": {"UPLOAD_MAX_FILES": value}}))
    s.ask("admin", "PUT", values, {"values": []}, want=422)
    quiet(s.ask("admin", "PUT", values, {"values": {"UPLOAD_MAX_FILES": 7}}))

    def stays(db):
        from server import server_settings
        server_settings.stop_soon = lambda seconds=1.0: None
    s.step("the restart is not carried out", stays)
    s.clock(s.instant + 61)
    quiet(s.ask("admin", "POST", "/api/settings/install/restart"))
    quiet(s.ask("admin", "POST", "/api/settings/install/taken/seen"))
    quiet(s.ask("admin", "POST", "/api/settings/install/updates/seen", {}))
    s.ask("admin", "POST", "/api/settings/install/updates/seen", {"run": []}, want=422)


def restart_refused(s):
    """The settings that wait for a restart, and Restart now: the values and states that are refused."""
    values, restart = "/api/settings/install/restart/values", "/api/settings/install/restart"
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", values, {"values": {"NOT_ONE": "1"}}, want=404)
    s.ask("admin", "PUT", values, {"values": {"FORWARDED_ALLOW_IPS": "nowhere"}}, want=400)
    s.ask("admin", "PUT", values, {"values": {"FORWARDED_ALLOW_IPS": "*"}}, want=409)
    for bad in ({"HTTPS_CERT": "made.pem"}, {"HTTPS_CERT": "made.pem", "HTTPS_KEY": "made.key"}, {"SHARING_PORT": "8444"}):
        s.ask("admin", "PUT", values, {"values": bad}, want=400)
    s.ask("admin", "PUT", values, {"values": {"URL_BASE": "/made"}}, want=409)

    def settings_file(name, text):
        def do(db):
            from server import server_settings
            if text is None:
                os.remove(server_settings.path())
                return
            with open(server_settings.path(), "w", encoding="ascii") as f:
                f.write(text)
        s.step(name, do)
    settings_file("the server's settings file is half written", "{")
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", values, {"values": {"URL_BASE": ""}}, want=400)
    s.ask("admin", "POST", restart, want=409)
    settings_file("the settings in force are still being tried", '{"trying": {"at": 1}}')
    s.ask("admin", "POST", restart, want=409)
    settings_file("the server's settings file is gone", None)


# ---------------------------------------------------------------- About this person

def about_person(s):
    def put(body, by="editor", want=200):
        s.ask(by, "PUT", "person", body, want=want)
        if want == 200:
            brief(s, sent=body)
    s.ask(None, "PUT", "person", {"sex": "female"}, want=401)
    put({"birthDate": "2000-02-31"}, want=400)
    put({"maxHr": "180"})
    put({"maxHr": True}, want=400)
    put({"sex": 1}, want=422)
    put({"sex": ""})
    s.ask("editor", "POST", "person/heights", {"date": "2026-04-01", "unit": "m"}, want=422)
    s.ask("editor", "PUT", "settings/tone", {"was": 1}, want=422)
    s.ask("editor", "DELETE", "settings/tone", {"confirm": 1})
    s.ask("editor", "PUT", "settings/labNicknames/name", {}, want=422)
    s.ask("editor", "POST", "settings/reset", {}, want=422)
    got = s.ask("editor", "PUT", "person", {"targets": {"weight": {"low": 60, "high": 80, "unit": "kg"}}})
    assert got
    put({"targets": {"weight": {"low": 60, "high": 80, "unit": "kg"}}})
    put({"targets": {"weight": None}})
    s.ask("admin", "PUT", "person", {"sex": "male"}, want=404)
    s.ask(None, "PUT", "person", {"sex": "male"}, want=401)
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, "PUT", "person", {"sex": "male"}, want=want)
        s.ask(by, "POST", "person/heights", {"date": "2026-05-01", "cm": 170}, want=want)
        s.ask(by, "DELETE", "person/heights/2026-05-01", want=want)
    s.ask("owner", "PUT", "person", {"birthDate": "1980-04-30", "sex": "female", "maxHr": 180, "bloodType": "O+"})
    put({"contacts": [{"name": " Made  Person ", "phone": "+1 (555) 0100"}], "contactsWas": []})
    put({"contacts": [], "contactsWas": []}, want=409)
    put({"targets": {"bp_sys": {"value": 130, "unit": "mmHg"}}}, want=400)
    put({"targets": {"weight": {"max": 80, "unit": "kg"}}}, want=400)
    put({"birthDate": "1980-04-30"})                                   # held already: nothing changes
    put({"dueDate": "1980-06-01"})
    put({"birthDate": "", "sex": ""}, want=400)                        # a due date goes with a birth date
    put({"dueDate": "1980-04-01"}, want=400)
    put({"dueDate": "1981-04-01"}, want=400)
    put({"dueDate": "someday"}, want=400)
    put({"dueDate": "2028-01-01"}, want=400)
    put({"dueDate": ""})
    for bad in ({"birthDate": "April"}, {"birthDate": "1899-12-31"}, {"birthDate": "2026-11-16"}, {"sex": "x"},
                {"maxHr": 20}, {"bloodType": "C"}, {"contacts": ["x"]}, {"contacts": [{"name": 1, "phone": "555"}]},
                {"contacts": [{"name": "x" * 200, "phone": "555"}]}, {"contacts": [{"name": "x"}]},
                {"contacts": [{"name": "x", "phone": "call"}]},
                {"contacts": [{"name": "x", "phone": "555"}] * 11}, {"targets": {"nothing": {"value": 1}}}):
        put(bad, want=400)
    for day, body in (("2026-05-01", {"cm": 170}), ("2026-06-01", {"unit": "ftin", "ft": 5, "inches": 7}),
                      ("2026-06-01", {"unit": "ftin", "cm": 172.72}), ("2026-07-01", {"unit": "ftin", "ft": 5})):
        s.ask("editor", "POST", "person/heights", {"date": day, **body})
        brief(s, date=day)
    for body in ({"unit": "ftin"}, {}, {"cm": 19}, {"cm": 300}, {"unit": "ftin", "ft": -1}, {"unit": "ftin", "inches": -1}):
        s.ask("editor", "POST", "person/heights", {"date": "2026-05-02", **body}, want=400)
    for day in ("May", "1899-01-01", "2027-01-01"):
        s.ask("editor", "POST", "person/heights", {"date": day, "cm": 170}, want=400)
    s.ask("editor", "POST", "person/heights", {"date": "1979-01-01", "cm": 100}, want=400)   # before the birth date
    for value in ("170", [{"date": "2026-05-01", "cm": "170"}], [{"date": "2026-05-01", "cm": 170, "unit": "m"}], [{"cm": 170}],
                  [{"date": "2026-05-01", "cm": 170}] * 2):
        s.ask("owner", "PUT", "settings/person.heights", {"value": value}, want=400)
    many = Parts((b'{"value": [', 1), (b"{}, ", 400), (b"{}]}", 1))   # one more than the most
    s.ask("owner", "PUT", "settings/person.heights", many, want=400, headers={"content-type": "application/json"})
    s.ask("owner", "PUT", "settings/person.contacts", {"value": "x"}, want=400)
    s.ask("editor", "DELETE", "person/heights/2026-05-01")
    brief(s, removed="2026-05-01")
    s.ask("editor", "DELETE", "person/heights/2026-05-01", want=404)
    s.ask("owner", "POST", "person/heights", {"date": "2026-05-01", "cm": 171})
    brief(s, date="2026-05-01")
    s.ask("owner", "DELETE", "person/heights/2026-05-01")
    brief(s, removed="2026-05-01")


# ---------------------------------------------------------------- profiles, who has them, what was seen

def _records():
    """An import with a document's record, so that a profile deleted has something to take with it."""
    return {"events": [{"id": 1, "k": "visit", "t": "2026-10-02T09:00:00", "title": "Made-up visit", "key": "made:v"}],
            "details": {}, "labs": [], "costs": []}


def profiles(s):
    first, second = s.records(_records(), _records())
    member = "members"
    s.ask("admin", "PATCH", f"/api/profiles/{s.pid}", {"name": "Renamed"}, want=404)
    s.ask(None, "PATCH", f"/api/profiles/{s.pid}", {"name": "Renamed"}, want=401)
    for by, want in (("editor", 403), ("viewer", 403), ("none", 404)):
        s.ask(by, "PATCH", f"/api/profiles/{s.pid}", {"name": "Renamed"}, want=want)
        s.ask(by, "DELETE", f"/api/profiles/{s.pid}", {"confirm_name": "Fictional"}, want=want)
        s.ask(by, "PUT", member, {"username": "none", "role": "viewer"}, want=want)
    for name in ("", "x" * 81):
        s.ask("owner", "PATCH", f"/api/profiles/{s.pid}", {"name": name}, want=400)
        s.ask("owner", "POST", "/api/profiles", {"name": name}, want=400)
    s.ask("owner", "PATCH", f"/api/profiles/{s.pid}", {"name": "x" * 80})
    s.ask("owner", "PATCH", f"/api/profiles/{s.pid}", {"name": "  Fictional  "})
    s.ask("owner", "PATCH", f"/api/profiles/{s.pid}", {"name": "Fictional"})   # its own name again: nothing logged
    made = s.ask("none", "POST", "/api/profiles", {"name": "Second"})
    s.ask("viewer", "POST", "/api/profiles", {"name": "Third"})
    s.ask("admin", "POST", "/api/profiles", {"name": "‮Made"})
    # what each has read up to, and what their own views are: gone with their access
    for by in ("owner", "editor", "viewer"):
        s.ask(by, "PUT", "latest/seen", {"import": first})
        s.ask(by, "PUT", "news/seen", {"import": first})
        brief(s, up_to=first)
    s.ask("viewer", "PUT", "latest/seen", {"import": second + 5})
    s.ask("viewer", "PUT", "latest/seen", {"import": first})
    s.ask("viewer", "PUT", "news/seen", {"import": second})
    brief(s, up_to=second)
    for by, want in (("none", 404), ("admin", 404), (None, 401)):
        s.ask(by, "PUT", "latest/seen", {"import": first}, want=want)
        s.ask(by, "PUT", "news/seen", {"import": first}, want=want)
    s.ask("viewer", "PUT", "doc-views", {"value": [{"name": "Made view"}]})
    s.ask("viewer", "PUT", "/api/settings/user/household.left", {"value": []})
    brief(s, left=[])
    s.ask("viewer", "GET", "news/import/999", want=404)
    theirs = s.db.execute("SELECT id FROM profiles WHERE name='Third'").fetchone()[0]
    brief_views = s.ask("viewer", "PUT", f"/api/profiles/{theirs}/doc-views", {"value": [{"name": "Kept view"}]})
    assert brief_views
    s.ask("viewer", "GET", "settings")
    s.ask("viewer", "GET", "person")
    s.ask("viewer", "GET", "latest/seen")
    s.ask("viewer", "GET", "news")
    for method, path, body in (("PUT", "latest/seen", {"import": -1}), ("PUT", "news/seen", {"import": "x"}),
                               ("PUT", "/api/profiles/1", {}), ("POST", "/api/profiles", {}), ("PUT", "members", {"username": "x"})):
        s.ask("owner", method, path, body, want=405 if path == "/api/profiles/1" else 422)
    s.ask("owner", "PUT", "latest/seen", {"import": True})
    s.ask("owner", "PUT", "news/seen", {"import": float(first)})
    s.ask("owner", "PUT", "news/seen", {"import": str(first)})
    # shared, a role changed, left, and taken away
    s.ask("owner", "PUT", member, {"username": "nobody", "role": "viewer"}, want=404)
    s.ask("owner", "PUT", member, {"username": "recorder", "role": "editor"}, want=409)
    s.ask("owner", "PUT", member, {"username": "none", "role": "viewer"})
    s.ask("owner", "PUT", member, {"username": "none", "role": "editor"})
    ids = {r["username"]: r["id"] for r in s.db.execute("SELECT id, username FROM users")}
    s.ask("viewer", "DELETE", f"{member}/{ids['none']}", want=403)
    s.ask("none", "DELETE", f"{member}/{ids['none']}")                          # their own: they leave
    s.ask("owner", "DELETE", f"{member}/{ids['none']}", want=404)
    s.ask("owner", "DELETE", f"{member}/{ids['recorder']}", want=409)
    s.ask("owner", "DELETE", f"{member}/{ids['viewer']}")
    s.ask("owner", "PUT", member, {"username": "viewer", "role": "viewer"})   # shared again: starts at the newest
    # only an admin makes profiles
    second_factor(s)
    s.clock(s.instant + 61)
    s.ask("admin", "PUT", "/api/settings/install/security.profiles", {"value": "admins"})
    brief(s, value="admins")
    s.ask("owner", "POST", "/api/profiles", {"name": "Fourth"}, want=403)
    # a file of the profile's, and another account's views of its documents, there when it goes
    s.ask("owner", "PUT", member, {"username": "editor", "role": "editor"})
    up = s.ask("editor", "POST", "uploads")["id"]
    s.ask("editor", "PUT", f"uploads/{up}/files?path=made.pdf", b"%PDF-1.4\n%made up\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                                                              b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n")
    s.ask("editor", "POST", f"uploads/{up}/finish")

    def filed(db):
        from server import config, crypto
        folder = os.path.join(config.DATA_DIR, "profiles", str(s.pid), "records")
        os.makedirs(folder, exist_ok=True)
        crypto.write_file(os.path.join(folder, "made.pdf"), b"made up")
    s.step("a file in the profile's folder", filed)
    s.ask("viewer", "PUT", "doc-views", {"value": [{"name": "Made view"}]})
    # deleted: the name typed wrong, then right but the sign-in not fresh, then gone with all it held
    s.ask("owner", "DELETE", f"/api/profiles/{s.pid}", {"confirm_name": "fictional"}, want=400)
    s.step("the sign-ins are an hour old", lambda db: db.execute("UPDATE sessions SET verified_at=verified_at-3600"))
    s.ask("owner", "DELETE", f"/api/profiles/{s.pid}", {"confirm_name": "Fictional"}, want=403)
    s.clock(s.instant + 61)
    s.ask("owner", "DELETE", f"/api/profiles/{s.pid}", {"confirm_name": " Fictional "})
    s.ask("owner", "DELETE", f"/api/profiles/{s.pid}", {"confirm_name": "Fictional"}, want=404)
    s.ask("none", "DELETE", f"/api/profiles/{made['id']}", {"confirm_name": "Second"})
