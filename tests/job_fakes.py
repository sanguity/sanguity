"""Stand-in importers for tests/test_jobs.py, alongside the real ones: imported by the test, and by the child process
an upload is read in (server.sandbox.PRELOAD), whose install() adds them to the registry there. Fictional data only."""
import contextlib, os, re, time, types

from server import importers as reg

_real_importers = reg.importers


class _Gate:
    """Held shut until set: a file, since the importers run in a child process the test can't signal otherwise."""
    @property
    def path(self):   # at use, so a test file that runs in a process of its own data folder's finds it
        return os.path.join(os.environ["SANGUITY_DATA"], "gate-open")

    def set(self):
        open(self.path, "w").close()

    def clear(self):
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.path)

    def wait(self, seconds):
        end = time.time() + seconds
        while not os.path.exists(self.path) and time.time() < end:
            time.sleep(0.02)


GATE = _Gate()


def _data(title="Fictional visit", file=None):
    d = {"events": [{"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": title}], "details": {}, "labs": [], "costs": []}
    if file:
        d["details"]["1"] = {"type": "file", "url": file}
    return d


def _note_title(files):
    """Named after the note, so two uploads with different notes aren't duplicates of each other."""
    path = files.get("notes/visit.txt")
    if not path:
        return "Visit with a note"
    with open(path, encoding="utf-8") as f:
        return "Visit: " + f.read()[:60]


def _marker(name):
    return lambda files: 1.0 if f"{name}.txt" in files else 0.0


def _slow(files):
    GATE.wait(20)
    return {"data": _data("Slow visit"), "warnings": []}


def _hog(files):
    """A pattern that backtracks for about 3 s in the regular expression engine, holding the interpreter all the while:
    as a crafted file did in an importer, before each pattern was made linear (#1186)."""
    re.match(r"(?:a|a)*b", "a" * 27)
    return {"data": _data("Hog visit"), "warnings": []}


def _boom(files):
    raise RuntimeError(f"an importer bug, halfway through {', '.join(sorted(files))}")   # a message quoting a file's name


def _choosing_detect(files):
    """(#1164) A .csv that begins as Actual Budget's exportToCSV does."""
    for rel, p in files.items():
        if rel.lower().endswith(".csv"):
            try:
                with open(p, encoding="utf-8-sig", newline="") as f:
                    head = f.readline().strip()
            except (OSError, UnicodeDecodeError):
                continue
            if head.startswith("Account,Date,Payee,Notes") and all(w in head.split(",") for w in ("Category", "Amount", "Cleared")):
                return 0.95
    return 0.0


def _choosing_parse(files, choose=None, hints=()):
    """(#1164) A payments file chosen from, Actual Budget's exportToCSV shape (tests/fixtures/payments-choose/):
    categories and accounts to tick, money in as refunds, payee words. Rows with no category are transfers."""
    import collections, csv
    from server.importers import _payments as pay
    rows = []
    for rel, p in sorted(files.items()):
        with open(p, encoding="utf-8-sig", newline="") as f:
            rows += list(csv.DictReader(f))
    rows = rows[:pay.MAX_ROWS]
    texts = [f"{r['Payee']} {r['Notes']}" for r in rows]
    choices = pay.choices(len(rows), [r["Date"] for r in rows],
                          lists=[pay.offer("categories", "Categories", collections.Counter(r["Category"] for r in rows if r["Category"])),
                                 pay.offer("accounts", "Accounts", collections.Counter(r["Account"] for r in rows if r["Account"]))],
                          flags=[{"key": "deposits", "label": "Count money in under these as refunds", "on": True}],
                          words=pay.suggest(texts, hints))
    data = {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": []}}
    if choose is None:
        return {"data": data, "warnings": [], "choices": choices}
    keys, transfers = pay.Keys("choosing-test"), 0
    for r, text in zip(rows, texts):
        if not r["Category"]:
            transfers += 1
            continue
        amount = float(r["Amount"])
        if not pay.picked(choose, {"categories": r["Category"], "accounts": r["Account"]}, text) or (amount > 0 and not choose.get("deposits", True)):
            continue
        p = pay.payment(r["Date"], r["Payee"], -amount, r["Account"], r["Notes"], r["Category"], keys)
        if p:
            data["outOfPocket"]["payments"].append(p)
    return {"data": data, "warnings": [], "choices": choices,
            "choice": pay.applied(choose, len(rows), len(data["outOfPocket"]["payments"]), [(transfers, "transfers")])}


CHOOSER = types.SimpleNamespace(NAME="choosing-test", LABEL="Choosing test format", CHOOSES="actual",
                                detect=_choosing_detect, parse=_choosing_parse)

FAKES = [types.SimpleNamespace(NAME="slow", LABEL="Slow test format", detect=_marker("slow"), parse=_slow),
         types.SimpleNamespace(NAME="hog", LABEL="Hog test format", detect=_marker("hog"), parse=_hog),
         types.SimpleNamespace(NAME="boom", LABEL="Broken test format", detect=_marker("boom"), parse=_boom),
         types.SimpleNamespace(NAME="badshape", LABEL="Bad shape test format", detect=_marker("badshape"),
                               parse=lambda files: {"data": {"events": [{"id": 1, "t": "2025-01-01"}], "details": {}, "labs": [], "costs": []}}),
         # (#1218) a number no browser can read, from an importer that doesn't leave it out itself
         types.SimpleNamespace(NAME="nonfinite", LABEL="Non-finite test format", detect=_marker("nonfinite"),
                               parse=lambda files: {"data": {**_data("Visit with a lab"), "labs": [
                                   {"name": "Fictional test", "unit": "%", "pts": [["2025-04-01T10:00:00", float("inf"), None, None, ""]],
                                    "txt": []}]}, "warnings": []}),
         types.SimpleNamespace(NAME="withdoc", LABEL="Document test format", detect=_marker("withdoc"),
                               parse=lambda files: {"data": _data(_note_title(files), "notes/visit.txt"), "warnings": ["one warning"]}),
         CHOOSER]


def big(send, n):
    """sandbox.run's stand-in for a child that sends back more than MAX_RESULT."""
    return "a" * n


def today(send):
    """sandbox.run's stand-in for an import that reads today (#1751): the child's clock's today, and what the importers'
    "after today" note says of a result dated that day and of one two days later (importers.ahead_of_today)."""
    import datetime
    from server import clock
    day = clock.today()
    later = (day + datetime.timedelta(days=2)).isoformat()
    lab = lambda d: {"labs": [{"pts": [[d, 1.0]]}]}
    return [day.isoformat(), bool(reg.ahead_of_today(lab(day.isoformat()))), bool(reg.ahead_of_today(lab(later)))]


def starts(send, pidfile):
    """sandbox.run's stand-in for a child that starts a process of its own (pdf_labs' reader) and outlives its time."""
    import subprocess, sys
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(pidfile, "w") as f:
        f.write(str(p.pid))
    time.sleep(120)


def importers():
    return reg.accept(list(_real_importers()) + FAKES)


def install():
    reg.importers = importers


def spins(send, seconds):
    """sandbox.run's stand-in for a reading that goes on (tests/test_phone_reader.py), and that passes over any Exception."""
    send("begun")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            time.sleep(0.01)
        except Exception:   # weakened: as an importer passes over a row it can't read; what stops a reader isn't one
            pass
    return "ended"


def crashes(send, what):
    """sandbox.run's stand-in for an importer's bug, whose message quotes the file."""
    raise RuntimeError(what)


def hogs(send, n):
    """sandbox.run's stand-in for a reading that takes n bytes of memory."""
    return len(bytearray(n))
