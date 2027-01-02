"""settings_checks: what each setting's check in server/settings.py makes of a value, on 2026-11-15. One value a line,
tabs between: the key, the value sent as JSON, "ok", "no" or "raises", and then the value kept or the words it is
refused in, as JSON, or null."""
import datetime, json, os, sys

CRATE = "actions"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# what every check is asked
ANY = [None, True, False, 0, 1, 3, 5, 12, 12.0, 12.5, -1, 100000, "", " ", "a", "  two  words ", "﻿", [], ["a"], [1],
       {}, {"a": "b"}]

LONG = "x" * 130
RANGE = {"lab": " ALT ", "unit": "U / L", "sex": "female", "ageFrom": 2, "ageTo": 12.0, "low": 1, "high": 40.5}
TARGET = {"low": 80, "high": 130.006, "unit": "mg/dL", "by": "  Dr  Made Up ", "on": "2026-01-31"}
HEIGHT = {"date": "2020-05-01", "cm": 170.456, "unit": "ftin"}
CONTACT = {"name": " Sam  Made ", "relationship": "friend", "phone": "+1 (555) 010-0100 ext. 4"}
ADDRESSES = ["https://health.example.com", "HTTPS://Health.Example.COM:443/", "http://a.b:80", "http://nas:8080",
             "https://[::1]:8443", "https://[fe80::1]", "ftp://x.example.com", "https://x.example.com/p",
             "https://u@x.example.com", "https://x.example.com:0", "https://x.example.com:65536", "https://-x.com",
             "https://x.example.com?q=1", "https://x.example.com#f", "example.com", "https://", "https://a b",
             "https://[oops", "https://x:port", "http://192.168.1.20/ntfy/", "http://10.0.0.5", "http://100.64.1.1",
             "http://8.8.8.8", "http://[fd00::1]:81", "http://[2001:db8::1]", "http://[::ffff:8.8.8.8]",
             "http://[2606:4700::1111]", "http://ntfy.lan.", "http://localhost", "http://ntfy.example.com",
             "https://ntfy.example.com/push/", "https://ntfy.example.com?", "sftp://box.example.com:22",
             "sftp://box.example.com/dir", "https://cloud.example.com/dav/alice/", "  https://s3.example.com  ",
             "https://s3.example.com/\tx", "http://192.0.0.9", "http://192.0.0.8", "http://172.32.0.1", "http://fe80",
             "http://box.home.arpa", "http://home.arpa", "http://100.64.0.1", "http://100.127.255.254",
             "http://100.128.0.1", "http://100.63.255.255", "http://[2001:4:112::1]", "http://[2001:4:113::1]",
             "http://[fe80::1%25eth0]", "http://[2606:4700::1111%25eth0]", "http://[fe80::1%eth0]"]

MORE = {
    "overview.keyLabs": [["ALT", " ALT ", "AST"], [LONG], [" "], ["l%d" % i for i in range(51)], ["a"] * 501],
    "labNicknames": [{" A  b ": " c "}, {"a": ""}, {"": "a"}, {"a": 1}, {"n%d" % i: "x" for i in range(501)}, {"": ""}, {" ": 1}],
    "sync.attachTypes": [["text", "pdf"], ["pdf", "doc"], "pdf"],
    "sync.attachMaxMB": [50, 51, 20.0],
    "host.publicOrigins": [ADDRESSES[:6], "https://a.example.com, http://b:1\nhttps://a.example.com",
                           ["https://h%d.example.com" % i for i in range(21)]] + [[a] for a in ADDRESSES],
    "phone.uploadUrl": ADDRESSES,
    "notify.url": ADDRESSES,
    "offsite.endpoint": ADDRESSES,
    "offsite.region": [" us-west-004 ", "US", "a" * 64],
    "offsite.bucket": ["/srv/backups/", "/", "a/../b", "a\\b", "a\nb", "x" * 256],
    "offsite.prefix": [None, "/a/b/", "a//b", "a/./b", "a b", "x" * 201],
    "offsite.user": [" alice ", "a:b", "a\tb", "x" * 201],
    "offsite.kind": ["s3", "ftp"],
    "security.idleMinutes": [4, 5, 1440, 1441],
    "security.profiles": ["admins", "Everyone signed in"],
    "overview.homeTiles": [["temp", "bp"], ["bmi"]],
    "summary.ticked": [["bmi", "ecg"], ["x"]],
    "visitWorkouts": [
        [{"match": "  Physical  therapy ", "name": "PT", "minutes": 45}], [{"match": "a.b"}], [{"match": "plain"}],
        [{"match": "x", "regex": 1}], [{"match": "x", "minutes": 0}], [{"match": "x", "minutes": 1.5}],
        [{"match": "x", "minutes": True}], [{"match": "x", "name": " "}], [{"match": " "}], [{"match": "x" * 201}],
        [{"name": "n"}], ["x"], [{"match": "x"}] * 51,
    ] + [[{"match": p, "regex": True}] for p in (
        "a*b+", "a*b+c?", "a*a*a*", "(a+)+", "(a?){20}", "(a|b)*", "(ab)?c{2,3}", "(?:a|b)(?:c|d)", "(.|)" * 8,
        "(.|)" * 9, "(.|)" * 5 + ".*.*!", "(.|)" * 6 + ".*.*!", "a?" * 9, "a{101}", "a{,}", "a{x}", "a{0,1}",
        "[a)](b|c)", "[\\]a]b", "[]a]", "[^]a]", "(a)\\1", "a(?=b)", "a(?!b)", "(?<=a)b", "(?<!a)b", "(?>a)", "a++",
        "a*+", "a{2}+", "\\Aa", "a\\Z", "^a$", "(?P<n>a)", "a(?#c)", "(?i)a", "(?i:a)", "(", "a)", "*a", "a**", "[a",
        "a\\", "\\.\\(", "a" * 101, "(a){2}", "((a)b)+", "(?:a)+", "a|b|c", "x{2,}y{3,}", "z{1}", "a*??", "a??*", "(*)",
        "|*", "((a", "[]", "a\\", "$+[", "$*", "a$?", "$+", "^*", "a|$*", "($)+", "(\\")],
    "milestones": [
        [{"date": "2026-03-01", "label": " Surgery "}, {"date": "2025-01-01T10:00", "primary": True}],
        [{"date": "2026-03-01"}, {"date": "2026-03-01", "primary": True}], [{"date": "1899-12-31"}],
        [{"date": "2101-01-01"}], [{"date": "no"}], [{"date": 5}], [{}], [1],
        [{"date": "2026-01-01", "primary": True}, {"date": "2026-01-02", "primary": True}],
        [{"date": "2026-01-01", "primary": "yes"}], [{"date": "2026-01-01", "label": "x" * 61}],
        [{"date": "2026-01-%02d" % (i % 28 + 1), "label": str(i)} for i in range(51)],
    ],
    "tabs": [
        {"order": ["labs"], "hidden": ["costs"]}, {"order": ["trends", "health"], "hidden": ["heatmap"]},
        {"order": ["heatmap", "costs", "trends"], "hidden": ["heatmap", "trends"]}, {"order": ["words", "labs"]},
        {"order": ["nothing-of-the-sort-at-all-and-a-very-long-name-indeed"]}, {"order": [1]}, {"extra": []},
        {"hidden": ["overview", "health", "medications", "timeline", "documents", "labs", "costs"]},
    ],
    "theme": ["dark", "system", "blue"],
    "textSize": ["large", "huge"],
    "tone": ["cool"],
    "inRange": ["green"],
    "guide": ["done", "no"],
    "latest.show": ["new"],
    "dates.timeZone": ["America/Chicago", "UTC", "No/Such_Place", "a/b/c/d", "1a", "America/" + "x" * 60, "posixrules", "posix/UTC",
                       "right/UTC"],
    "dates.format": ["dmy", "x"],
    "household.left": [None, [3, 1, 3], [0], [True], [1.0], [2**53], [2**53 + 1], list(range(1, 502))],
    "trends.views": [
        [{"name": " A ", "labs": ["ALT"], "default": True}, {"name": "B", "labs": ["AST"]}],
        [{"name": "a", "labs": ["x"]}, {"name": "A", "labs": ["x"]}], [{"name": "a", "labs": []}],
        [{"name": "a", "labs": ["x"], "default": 1}], [{"name": "a", "labs": ["x"], "more": 1}], [{"labs": ["x"]}],
        [{"name": "a", "labs": ["x"], "default": True}, {"name": "b", "labs": ["x"], "default": True}], [1],
        [{"name": str(i), "labs": ["x"]} for i in range(31)],
    ],
    "units": [{"lab": "si"}, {"lab": "x"}, {"weight": 1}, {"colour": "red"}, {"height": "ftin", "temperature": "C"}],
    "ranges.overrides": [
        [RANGE], [RANGE, dict(RANGE, sex="male")], [RANGE, dict(RANGE, lab="alt", unit="U/L")],
        [RANGE, dict(RANGE, ageFrom=13, ageTo=None)], [dict(RANGE, low=None, high="")], [dict(RANGE, low=50)],
        [dict(RANGE, sex="x")], [dict(RANGE, ageFrom=1.5)], [dict(RANGE, ageTo=131)], [dict(RANGE, ageFrom=20)],
        [dict(RANGE, low="1")], [dict(RANGE, low=True)], [dict(RANGE, lab="")], [dict(RANGE, unit="u" * 31)], [1],
        [dict(RANGE, lab="l%d" % i) for i in range(201)],
    ],
    "person.birthDate": ["1980-04-30", "2026-11-15", "2026-11-16", "1899-12-31", "19800430", "x", "1980-4-30"],
    "person.sex": ["female", "male", "other"],
    "person.heights": [
        [HEIGHT, {"date": "2019-01-01", "cm": 100}], [HEIGHT, HEIGHT], [dict(HEIGHT, cm=19)], [dict(HEIGHT, cm="1")],
        [dict(HEIGHT, unit="in")], [dict(HEIGHT, unit="")], [dict(HEIGHT, unit=0)], [dict(HEIGHT, date="2027-01-01")],
        [dict(HEIGHT, date=1)], [1],
    ],
    "person.maxHr": [99, 100, 180, 180.0, 180.5, 230, 231, 10**400, -10**400],
    "person.dueDate": ["2026-12-31", "2027-04-04", "2027-04-05", "x"],
    "person.bloodType": ["AB-", "C+"],
    "person.contacts": [
        [CONTACT], [CONTACT] * 6, [dict(CONTACT, phone="")], [dict(CONTACT, phone="call me")],
        [dict(CONTACT, phone="1-2")], [dict(CONTACT, name="n" * 81)], [dict(CONTACT, relationship=1)], [1],
    ],
    "emergency.card": [
        {"name": " Made  Up ", "details": {"dob": "1 May", "language": "x" * 121}},
        {"name": "a‮b\u0007c", "details": {"donor": "yes"}, "detailsFrom": {"donor": "0a1f", "dob": "0a"}},
        {"sections": {"custom-2": {"heading": " Mine ", "lines": ["one", {"text": " two ", "from": "0b"}, ""]},
                      "custom-6": {"heading": "no"}, "custom-3": {"lines": ["x"]},
                      "allergies": {"print": 0, "lock": "x", "lines": [{"text": "Penicillin", "from": "ZZ"},
                                                                      {"text": "Latex", "from": "0b"}]}},
         "order": ["custom-2", "contacts", "custom-2", "nothing"], "qr": {"on": False, "lock": True},
         "seen": ["0a", "0a", "xx", 5, ""], "saved": "2026-11-01"},
        {"sections": {"allergies": {"lines": "x"}}}, {"sections": {"alerts": {"lines": ["x"] * 41}}},
        {"sections": {"alerts": {"lines": ["x" * 301]}}}, {"name": 5}, {"saved": "x", "qr": {"on": 1, "lock": 1}},
    ],
    "person.targets": [
        {"glucose": TARGET, "bp": {"sysLow": 90, "sysHigh": 130, "diaHigh": 80}}, {"steps": {"low": 8000}},
        {"glucose": dict(TARGET, unit="mmol/L")}, {"glucose": dict(TARGET, unit="x")},
        {"temp": {"high": 38, "unit": "F"}}, {"weight": {"low": 70}}, {"x": {}}, {"spo2": 5}, {"spo2": {}},
        {"spo2": {"low": 101}}, {"spo2": {"low": 95, "high": 94}}, {"spo2": {"low": True}},
        {"bp": {"sysLow": 59}}, {"bp": {"diaLow": 90, "diaHigh": 90}}, {"bp": {}},
        {"steps": {"low": 8000, "by": 5}}, {"steps": {"low": 8000, "by": "x" * 81}},
        {"steps": {"low": 8000, "on": "2027-01-01"}},
    ],
    "costs.taxStart": [13],
    "costs.paymentChoices": [
        {"csv": {"categories": [" A\u0000b ", ""], "words": ["phys  io"], "all": True}}, {"bank": {}}, {"csv": 5},
        {"csv": {"Bad": True}}, {"csv": {"categories": "x"}}, {"csv": {"categories": [1]}},
        {"csv": {"words": ["x" * 41]}}, {"csv": {"words": ["x"] * 61}},
    ],
    "journal.groups": [
        [{"name": " Migraine  day ", "symptoms": ["Headache", "headache", " ", "Nausea‮"]}],
        [{"name": "a", "symptoms": []}], [{"name": "", "symptoms": ["x"]}], [{"name": "a", "symptoms": "x"}],
        [{"name": "a", "symptoms": ["x"]}, {"name": "A", "symptoms": ["x"]}], [{"name": "n" * 81, "symptoms": ["x"]}],
        [{"name": "a", "symptoms": ["s%d" % i for i in range(13)]}], [{"name": "a", "symptoms": ["x"] * 121}],
        [{"name": str(i), "symptoms": ["x"]} for i in range(21)], [1],
    ],
    "meds.refillLead": [60, 61],
    "keyDocs": [
        {"k1": {"kind": "poa", "kept": " at  home "}}, {"k1": {"kind": "x"}}, {"k1": 1}, {" ": {"kind": "dnr"}},
        {"k1": {"kind": "dnr", "kept": 5}}, {"k1": {"kind": "dnr", "kept": "x" * 201}},
    ],
    "documents.views": [{"made-up-uid": []}, {"": []}, {"u": 1}],
    "activity.days": [29, 30, 3650, 3651],
    "instance.name": [" Home  box ", "x" * 41, "a\u0085b", "a\u0001b"],
    "ocr.languages": [["deu", "chi_sim", "deu"], ["eng"], ["de"], ["x%02d" % i for i in range(9)], ["abc"] * 9],
    "outside.blocked": [["FHIR.Example.org:443", "fhir.example.org.", "10.0.0.5:8443", "[::1]:80"], ["a b"], [""],
                        [5], ["h%d" % i for i in range(101)]],
}


def lines():
    from server import clock, settings
    today, clock.today = clock.today, lambda: datetime.date(2026, 11, 15)
    try:
        out = []
        for key, s in settings.SETTINGS.items():
            for value in ANY + MORE.get(key, []):
                try:
                    said = ("ok", s.clean(json.loads(json.dumps(value))))
                except settings.SettingError as e:
                    said = ("no", str(e))
                except ValueError:   # what 0.4.2 raises and answers no words for
                    said = ("raises", None)
                out.append("\t".join((key, json.dumps(value, separators=(",", ":")), said[0],
                                      json.dumps(said[1], separators=(",", ":")))))
        return out
    finally:
        clock.today = today
