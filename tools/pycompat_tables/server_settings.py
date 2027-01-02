"""server_settings: the settings that need a restart, as server/server_settings.py has them, for the Rust server's. Each
cell but a name is JSON, and fields are separated by tabs:

  d  name  what the page is told of it  1 where the receiver has it too  where it's changed
  c  name  a value given  the value taken, or - where it's refused  the refusal's words, or -
  e  name  the environment's text  the value taken from it, or null  what's said where it isn't as given, or null
  f  values  the receiver's file  nginx' file, or null where none is written
  s  the settings file's object  what the page is told of it all, without connected sources'
  j  the settings file's text  its text once 33 was saved for SHL_MAX_MB at AT
  w  the settings file's object  what the sharing port's settings leave to put right, or null
  z  TZ  seconds from 1970  the offset from UTC then  the zone's name then
  k, p  certificates and their keys (pycompat_tables/_certificates.py)

An e row of a text setting has "what's given", or "it", where a note would name the text typed for it.

An IPv4-mapped address is in no line that would show it, as the Pythons this is written by differ in how they do."""
import json, os, subprocess, sys, tempfile

CRATE = "server"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = "/made-up/data"   # not there: a file's path is checked all the same


def without_what_was_typed(d, text, said):
    """A text setting's note with "what's given", or "it", where the text would stand"""
    if said is None or d.kind != "text":
        return said
    return said.replace(f"of {text[:60]!r} is", "of it is").replace(repr(text[:40]), "what's given")


# the zones there are for the checks: names every machine has, as which old ones it has (US/Central, GB-Eire) is its own affair
ZONES = ("UTC", "America/Chicago", "America/Argentina/Buenos_Aires", "America/Port-au-Prince", "Asia/Tokyo", "Etc/GMT+5", "Europe/Dublin",
         "Europe/Paris", "Factory", "posixrules")


def zones(folder):
    """A time zone database of these names and nothing else: a check asks only which there are"""
    for name in ZONES:
        path = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"TZif")   # what Python knows a zone's file by
    return folder


def lines():
    # in a process of its own: the server reads its settings as it is imported
    with tempfile.TemporaryDirectory() as folder:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LD_LIBRARY_PATH") if k in os.environ}
        env.update(SANGUITY_DATA=DATA, SANGUITY_KEY_FILE=os.path.join(folder, "data_key"),
                   PYTHONTZPATH=zones(os.path.join(folder, "zones")))
        made = subprocess.run([sys.executable, os.path.abspath(__file__)], env=env, cwd=ROOT, check=True,
                              capture_output=True, text=True, encoding="ascii")
    return made.stdout.splitlines()


MANY = ", ".join(f"198.51.{i}.0/24" for i in range(21))
ODD = (None, True, [], {}, [7], {"on": 1}, "")   # for every setting
PROXIES = ("*", "10.0.0.1", " 10.0.0.1 , 10.0.0.2 ", "10.0.0.1,10.0.0.1", "10.0.0.0/8", "10.0.0.0/255.0.0.0", "10.0.0.0/0.255.255.255",
           "10.0.0.5/8", "10.0.0.1/40", "10.0.0.1/", "10.0.0.1/-1", "10.0.0.0/08", "10.0.0.0/8/8", "10.0.0.01", "10.0.0", "10.0.0.256",
           "proxy.example.test", "unix:/run/proxy.sock", "0.0.0.0/0", "::/0", "0.0.0.0/0, 10.0.0.1", "*, 10.0.0.1", "*, *",
           "0.0.0.0/1, 128.0.0.0/1", "::/1, 8000::/1", "10.0.0.1, 0.0.0.0/2, 64.0.0.0/2, 128.0.0.0/1", "0.0.0.0/1, 10.0.0.1",
           "fd00::5", "FD00:0::5", "fd00::/8", "fd00::1/8", "2001:db8::/32, 10.0.0.0/8", "fe80::1%eth0", "fe80::1%", "fe80::%eth0/64",
           "fe80::1%eth0/64", "1:2:3:4:5:6:7:8", "1:2:3:4:5:6:7::", "::2:3:4:5:6:7:8", "1:0:0:2:0:0:0:3", "1:2:3:4:5:6:7", "1::2::3",
           ":1::2", "1::2:", "12345::", "g::", "64:ff9b::1.2.3.4", "1.2.3.4::", "0.0.0.0/7, 10.0.0.1", "0.0.0.0/7", "10.0.0.1, 128.0.0.0/2",
           "2000::/16", "2a00::/28", "::/80", "1.0.0.0/8, 0.0.0.0/8", "64:ff9b::/96", "64:ff9b::/97", "64:ff9b::/64", "64:ff9b::a00:0/104",
           "64:ff9b::100:0/104, 64:ff9b::/104", "fc00::/7", "fc00::/7, fe00::/7", "fc00::/8, fd00::/8",
           "fd00::/8, 2a06:98c0::/29, 2a06:98c8::/29", "2a06:98c0::/29", "172.16.0.0/12, 192.168.0.0/16", "172.18.0.0/16, 10.0.0.2",
           "2.0.0.0/8, 5.0.0.0/8", "1.0.0.0/8, 2.0.0.0/8", "0.0.0.0/2, 64.0.0.0/3, 96.0.0.0/3, 128.0.0.0/1",
           "2a06:98c0::/29, 2a06:98c8::/29, 1.0.0.0/8, 0.0.0.0/8", "::/1, 8000::/1, 0.0.0.0/1, 128.0.0.0/1",
           "104.16.0.0/13, 2400:cb00::/32, 10.0.0.2", MANY, MANY + ", x", ", ,", " ", "\u0661\u0660.0.0.1", "caf\u00e9" * 20,
           ["10.0.0.1", "10.0.0.2"], ["10.0.0.1"] * 20, ["10.0.0.1"] * 21, ["10.0.0.1", 7], ["*"], [None], ["10.0.0.2", "0.0.0.0/7"],
           [" "], 7, 1.5, {"a": "*"})
GIVEN = {
    "HTTPS_PORT": ("1023", "65535", 443, 8443.0), "HASH_PARALLEL": (0, 9, float("nan"), float("inf"), float("-inf"), 10 ** 400),
    "UPLOAD_MAX_FILE_MB": (" 7 ", "7.0", "\u0667", "+7", "1_0", "9" * 20, "0" * 19 + "7", "0" * 20 + "7", "\u00a07\u2003", "-7", 4096.5, "x",
                           1e300, -1, "4096", "4,096"),
    "SHARING_PORT": (1023, 1024, 65535, 65536, 8444.5, "84 44", "port", " 8444 ", "  ", False),
    "FORWARDED_ALLOW_IPS": PROXIES, "RECEIVER_TRUSTED_PROXIES": PROXIES, "SHARING_TRUSTED_PROXIES": PROXIES,
    "TZ": ("UTC", "America/Chicago", " Europe/Paris ", "america/chicago", "Mars/Olympus_Mons", ":America/Chicago", "/etc/localtime",
           "America/Port-au-Prince", "CET-1CEST,M3.5.0,M10.5.0/3", "America/Argentina/Buenos_Aires", "Etc/GMT+5", "A/B/C/D", "../UTC", "a" * 64, "a" * 65,
           " " * 62 + "UTC", "9A", "UTC\u00e9", 7, "Europe/Dublin", "posixrules", "Factory"),
    "URL_BASE": ("/", "sanguity", "/sanguity/", "//a//", "/a//b", "/a/b", "//", "/a/../b", "/.", "/...", "/a b", "/API/x", "/js", "/connect",
                 "/connector", "/caf\u00e9", "/" + "a" * 99, "/" + "a" * 100, "~._-", 7, "  /x  ", "/a\n", "/\u212apI", "/Css"),
    "HTTPS_CERT": ("tls/cert.pem", "../elsewhere.pem", "/etc/ssl/x.pem", DATA + "/tls/c.pem", DATA, ".", "tls/../c.pem", "./c.pem",
                   "a//b", "tls/\0.pem", "a" * 300, "a" * 301, "  ", 7, DATA + "-more/c.pem", "tls/"),
    "HTTPS_KEY": ("tls/key.pem", "..", 7, "x" * 301),
    "HTTPS_HSTS": ("on", " ON ", "yes", 1, ["on"], "of\u017f"), "LOG_LEVEL": ("debug", "TRACE", "verbose", "\u0130nfo", 1),
    "SHARING_TLS": ("builtin", "Built-in certificate", "acme", "off"),
    "OUTBOUND_PROXY": ("http://proxy.lan:3128", "HTTP://Proxy.lan:3128/", "socks5://10.0.0.2:1080", "ftp://proxy.lan:21", "http://proxy.lan",
                       "http://proxy.lan:0", "http://proxy.lan:65536", "http://proxy.lan:99999", "http://proxy.lan:100000",
                       "http://ann:word@proxy.lan:1", "http://[fd00::5]:3128", "http://[fd00::g]:3128", "http://a_b:1", "http://[]:1", "http://-a:1", "http://a-:1", "http://a..b:1",
                       "http://a:1//", "http://a:1/x", "http://" + "a" * 253 + ":1", "http://" + "a" * 254 + ":1", "http://a:\u0661",
                       "x" * 301, "https://a:1", "  ", 7, "/"),
    "OUTBOUND_PROXY_USER": ("sanguity", " sg ", "two words", "a:b", "a" * 100, "a" * 101, "!~", "caf\u00e9", "\x7f", 7, "a\tb"),
    "OUTBOUND_PROXY_BYPASS": (".example.org, 10.0.0.0/8", "*.Example.org", "*.", "not a host!", "10.0.0.5/8", "[fd00::5]", "fd00::5/8", "a.b.",
                              ".a", "..a", "a..b", "-a", "a-", "a" * 63, "a" * 64, "nas,nas", "nas", ["nas", "10.0.0.1"], ",".join(["a"] * 50),
                              ",".join(["a"] * 51), "fe80::1%eth0", 7, "1.2.3", "0a.b0", "*", "a_b", "caf\u00e9" * 20, "10.0.0.0/33", ["nas", 7, None]),
    "SHARING_ADDRESS": ("https://share.example.test", " HTTPS://Share.Example.Test/ ", "https://share.example.test:8443", "http://share.lan",
                        "http://192.168.1.20:8444", "http://[fd00::5]:8444", "http://nas", "http://share.example.test",
                        "https://share.example.test/sanguity", "https://ann:word@share.example.test", "https://@a.example", "https://share.example.test?x=1",
                        "https://share.example.test?", "https://share.example.test#x", "ftp://share.example.test", "share.example.test", "https://",
                        "https://share.example.test:99999", "https://share.example.test:65535", "https://share.example.test:65536",
                        "https://share example.test", "x" * 301, 42, "https://share.example.test:08443", "https://Share.Example.Test:",
                        "http://[FD00:0::5]:8444", "https://203.0.113.9", "http://share_app:8444", "https://[::1", "https://[zz]", "https://::1]",
                        "https://share.example.test\\x", "https://share.example.test\0", "\x01https://a.example", "https://%41.example", "https://a..b",
                        "https://share.example.test.", "https://sh\u00e4re.example", "https://\u212aelvin.example", "http://[fe80::1%25eth0]:8444",
                        "https://share.example.test:0", "https://-", "http://134744072", "https://1.2.3", "https://share.123", "http://0x7f000001",
                        "http://0177.0.0.1", "http://010.0.0.1", "https://a.0x", "https://share.0x1F", "https://[v1.x]", "https://[v1.x]:8443",
                        "https://[1.2.3.4]", "https://[2001:DB8::1]:8443", "https://123share.example.test", "https://share.test1",
                        "https://0x.example.test", "https://share.example.test:443", "http://share.lan:80", "https://share.example.test:0443",
                        "http://[fd00::5]:80", "https://share.example.test:80", "http://share.lan:443", "http://100.64.0.1", "http://100.128.0.1",
                        "http://8.8.8.8", "http://127.0.0.1", "http://169.254.1.1", "http://172.32.0.1", "http://[::1]", "http://[2a00::1]",
                        "http://[fe80::1]", "http://192.0.2.1", "http://198.18.0.1", "http://240.0.0.1", "http://localhost", "http://a.localhost",
                        "http://share.home.arpa", "http://a.internal", "http://a.localdomain", "http://a.home", "http://a.local", "http://a.com",
                        "https://" + "a" * 63 + ".example", "https://" + "a" * 64 + ".example", "https://a-.example", "https://_a_.example",
                        "https://share.example.test:+1", "https://share.example.test:\u0661", "https:share.example.test", "https:///x", "1ttps://a.b",
                        "ht~tps://a.b", "https://" + ".".join(["a" * 49] * 5) + ".abc", "https://" + ".".join(["a" * 49] * 5) + ".abcd",
                        "http://" + "a" * 70 + ".example", "https://a\u2100b.example", "https://a@\u2100b.example",
                        "https://share.example.test" + " " * 274, "https://share.example.test" + " " * 275, "http://" + "a" * 60 + ".example",
                        "https://ann@[v1.x]", "https://ann@[vz.x]", "https://ann@[v1z.x]", "https://ann@[v.x]", "https://ann@[v1.]", "https://ann@[::1]",
                        "https://ann@[1.2.3.4]"),
}
TEXTS = {   # what the environment could hold, for any setting of the same kind
    "number": ("7", " 7 ", "+7", "1_0", "99999999", "-5", "7.5", "2.5", "4e1", "forty", "nan", "\u0667", "0x10", "1" * 30, "1" * 50, "soon", "84.0", "80", "70000"),
    "text": ("*", "10.0.0.1", "172.18.0.5/16", "172.18.0.5/16, 10.0.0.1", "*, 10.0.0.1", "unix:/run/proxy.sock", MANY + ", 10.0.0.1",
             "https://Share.Example.Test", "http://proxy.lan:3128", "a b", "/sanguity", "/api", "0.0.0.0/1, 128.0.0.0/1", "it's", "a" * 70),
    "zone": ("Asia/Tokyo", "Mars/Olympus_Mons", ":UTC", "UTC", "Etc/GMT+5"),
    "path": ("tls/a.pem", "../a.pem", "tls/caf\u00e9.pem"),
    "choice": ("on", "debug", "builtin", "ON", "never"),
}
FILES = ({}, {"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 10, "RESTORE_KEEP_DAYS": 60, "RECEIVER_TRUSTED_PROXIES": "172.18.0.2, 10.0.0.0/8"},
         {"URL_BASE": "/sanguity", "HASH_PARALLEL": 4}, {"SLOT_GRACE_DAYS": 11, "HASH_PARALLEL": 4}, {"RESTORE_KEEP_DAYS": 1, "URL_BASE": "/a/b~c"})
AT = 1_794_744_000
DOCS = ({}, {"good": {"UPLOAD_MAX_FILE_MB": 2048, "TZ": "Europe/Paris"}},
        {"good": {"SHL_MAX_MB": 32}, "pending": {"SHL_MAX_MB": 64, "SYNC_HOURS": 6, "HASH_PARALLEL": 99}, "changed": {"at": AT, "by": "ada"}},
        {"good": {"SHL_MAX_MB": 32}, "pending": {"SHL_MAX_MB": 32}}, {"good": {}, "pending": {"HTTPS_HSTS": "on"}, "trying": {"at": AT}},
        {"good": {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test"},
         "fell_back": {"at": AT, "tried_at": None, "why": "Made up.", "values": {"HASH_PARALLEL": 8}, "kept": {}}})
TEXTS_HELD = ('{"taken": {}}', '{"taken": {}, "good": {"SHL_MAX_MB": 32.0}, "pending": {"HASH_PARALLEL": 4}, "changed": {"by": "ada"}, "fell_back": 1}',
              '{"taken": {}, "b": [1, [2.50, {"\u00e9\\n": "\u00fc\\"", "a": []}], {}], "a": [true, null, 1e400, -0.0, 1E5, 12345678901234567890]}')
SHARING = ({}, {"SHARING_PORT": 8444}, {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test"},
           {"SHARING_ADDRESS": "https://share.example.test", "SHARING_TLS": "builtin"},
           {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test", "SHARING_TLS": "builtin"},
           {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test", "SHARING_TLS": "builtin", "HTTPS_CERT": "no.pem", "HTTPS_KEY": "no.pem"})
# what every C library reads alike; a rule whose summer time has no dates, or with more behind it, is not among them
CLOCKS = ("UTC", "America/Chicago", ":America/Chicago", "Asia/Kolkata", ":Asia/Kolkata", "ABC5", "<+03>-3", "<-0330>3:30", "XYZ-5:45:30", "UTC0", "GMT+2",
          "EST5EDT,M3.2.0,M11.1.0", "CET-1CEST,M3.5.0,M10.5.0/3", "NZST-12NZDT,M9.5.0,M4.1.0/3", "AAA3BBB1,J60/0,J300/1:30",
          "AAA3BBB,59/0,299/12:00:01", "<-02>2<-01>,M3.5.0/-1,M10.5.0/0", "", ":", "Mars/Olympus_Mons", "nowhere", "12", "AB3")
MOMENTS = (1767225600, 1772323199, 1774745999, 1774746000, 1775059200, 1783000000, 1792886400, 1793512799, 1793512800, 1798761599)


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def taken(ss, name, value):
    """What a check makes of a value, and its words"""
    try:
        return compact(ss.DEFS[name].check(value)), "-"
    except ss.Refused as e:
        return "-", compact(str(e))


def written(ss, config, values):
    """The receiver's file and nginx', as a start with these values writes them"""
    with tempfile.TemporaryDirectory() as folder:
        os.mkdir(os.path.join(folder, "web"))
        config.DATA_DIR, config.WATCH_KEYS = folder, os.path.join(folder, "receiver-secrets.json")
        ss.write_receiver(values)
        ss.write_web(values)
        out = []
        for path in (ss.receiver_path(), ss.web_path()):
            try:
                with open(path, encoding="ascii", newline="") as f:
                    out.append(f.read())
            except FileNotFoundError:
                out.append(None)
        return out


def told(ss, config, doc):
    """What the page is told, by a process that read the file once"""
    with tempfile.TemporaryDirectory() as folder:
        config.DATA_DIR = folder
        ss.write_doc(doc)
        ss.forget()
        state = ss.state()
        state["settings"] = [r for r in state["settings"] if r["section"] not in ("sec-sync", "directory")]
        return state


def saved(ss, config, text):
    """The file as it is once a value is saved in it"""
    with tempfile.TemporaryDirectory() as folder:
        config.DATA_DIR = folder
        with open(ss.path(), "w", encoding="utf-8") as f:
            f.write(text)
        ss.forget()
        ss.change({"SHL_MAX_MB": 33}, now=AT)
        with open(ss.path(), encoding="ascii", newline="") as f:
            return f.read()


def checks(ss):
    for name, d in ss.DEFS.items():
        bounds = () if getattr(d.check, "lo", None) is None else (
            d.check.lo - 1, d.check.lo, d.check.hi, d.check.hi + 1, d.check.lo + .5, float(d.check.lo), f" {d.check.hi} ")
        for value in ODD + bounds + GIVEN.get(name, ()):
            yield "\t".join(("c", name, compact(value), *taken(ss, name, value)))


def main():
    import time
    sys.path.insert(0, ROOT)
    from server import config, server_settings as ss
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from pycompat_tables import _certificates
    for name, d in ss.DEFS.items():
        print("d", name, compact(d.public()), int(d.receiver), compact(ss.where(name)), sep="\t")
    for line in checks(ss):
        print(line)
    for name, d in ss.DEFS.items():
        for text in TEXTS[d.kind]:
            value, said = ss.salvage(d, text.strip())
            said = without_what_was_typed(d, text.strip(), said)
            print("e", name, compact(text), compact(value), compact(said), sep="\t")
    for line in _certificates.lines(compact):
        print(line)
    for values in SHARING:
        print("w", compact(values), compact(ss.sharing_warning(values)), sep="\t")
    for values in FILES:
        print("f", compact(values), *map(compact, written(ss, config, values)), sep="\t")
    for text in TEXTS_HELD:
        print("j", compact(text), compact(saved(ss, config, text)), sep="\t")
    for doc in DOCS:
        doc = json.loads(json.dumps(doc, sort_keys=True))   # as the file has it
        print("s", compact(doc), compact(told(ss, config, doc)), sep="\t")
    for tz in CLOCKS:
        os.environ["TZ"] = tz
        time.tzset()
        for at in MOMENTS:
            there = time.localtime(at)
            unread = tz in ("Mars/Olympus_Mons", "nowhere", "12", "AB3")   # UTC, under whatever name
            # an empty TZ is UTC, which a machine without the old names calls Universal
            zone = "UTC" if tz in ("", ":") else there.tm_zone
            print("z", compact(tz), at, there.tm_gmtoff, "-" if unread else zone, sep="\t")


if __name__ == "__main__":
    main()
