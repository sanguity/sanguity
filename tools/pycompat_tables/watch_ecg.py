"""watch_ecg: a function's name, its arguments as a JSON list, then what 0.4.2's own server/ecg.py gives for them,
written as compact JSON so that the order of the keys is held too; null for a text that is no recording."""
import gzip, json, random, sys

from pycompat_tables._labs import line, server

CRATE = "records"
UNICODE = "15.0.0"

HEAD = [("Name", "Made Up"), ("Date of Birth", "Jan 2, 1960"), ("Recorded Date", "2026-09-12 08:15:04 -0400"),
        ("Classification", "Sinus  Rhythm"), ("Symptoms", "None, then \u201cfluttering\u201d"),
        ("Software Version", "2.0"), ("Device", "Watch7,4"), ("Sample Rate", "512 hertz"), ("Lead", "Lead I"),
        ("Unit", "\u00b5V")]
TIMES = [
    "2026-10-03 08:15:00 -0400", "2026-10-03  08:15:00\u202f-04:00", "2026-1-3 8:5:0 +0000",
    "2026-10- 3 08:15:00 +0530", "2026-10-03 08:15:00 PM -0400", "2026-10-03 12:00:00 am +0100",
    "2026-10-03 12:30:00 pm Z", "2026-10-03 08:15:00 -04:00:30", "2026-10-03 08:15:00 +000030.5",
    "2026-10-03 08:15:00 -04:0030", "2026-10-03 08:15:00 +2400", "2026-10-03 08:15:00 z",
    "2026-10-03T08:15:00-04:00", "2026-10-03T08:15:00.123456Z", "2026-10-03T08:15:00", "2026-10-03",
    "20261003T081500+0100", "2026-02-30 08:15:00 +0000", "2026-10-03 24:00:00 +0000", "2026-10-03 08:15:61 +0000",
    "2026-10-03 13:15:00 PM +0000", "0001-06-01 00:00:00 +0000", "9999-06-01 00:00:00 +0000",
    "0002-01-01 00:00:00 +0100", "\uff12026-10-03 08:15:00 +0000", "2026-10-03 08:15:00 +0000 x", "2026-10-03Z08:15:00-04:00", "yesterday", "",
]
KEY = "0123456789abcdef"
# what the Rust's pack writes for the waves below: 0.4.2 opens each, and the table keeps what it finds
RUST_PACKED = [
    "1f8b08000000000002030162009dff7b226b6579223a226563673a30313233343536373839616263646566222c2272617465"
    "223a3531322c22756e6974223a22c2b556222c226c656164223a224c6561642049222c2273616d706c6573223a5b302c2d31322e3334362c372c352e305d7d34787c0762000000",
    "1f8b080000000000020355ca4d0e40301040e1bbcc56c9d4bf1ec4462caa86886a44db858863b98093e9d6dbbeef82954e10"
    "406a16c8d32c2fcaaa6ee4a0469a80c1211d81305e6b06de2c2ec8f769c3b072db3559101dc77f09b2189382718a32c4fefe005e73f40b62000000",
    "1f8b0800000000000203015100aeff7b226b6579223a226563673a30313233343536373839616263646566222c2272617465"
    "223a3330302e352c22756e6974223a22c2b556222c226c656164223a6e756c6c2c2273616d706c6573223a5b5d7dc5df79c151000000",
]


def compact(v):
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def csv_text(head, samples, blank="\n"):
    cell = lambda v: f'"{v}"' if "," in v or '"' in v else v
    return "".join(f"{cell(k)},{cell(v)}\n" for k, v in head) + blank + "".join(f"{s}\n" for s in samples)


def changed(**values):
    return [(k, values.get(k.lower().replace(" ", "_"), v)) for k, v in HEAD]


def texts():
    samples = ["0.5", "-12.3456", "7", "1000000000000000", "1e300", "nan", "inf", "x", "", " 2.5 ", "2.675", "-0.0"]
    out = [csv_text(HEAD, samples), "\ufeff" + csv_text(HEAD, samples), "\n\n" + csv_text(HEAD, samples, ""),
           csv_text(HEAD, samples).replace("\n", "\r\n"), csv_text(HEAD, []), csv_text(HEAD[2:3], ["1", "2"]),
           csv_text([("Naam", "Made Up"), ("Geboortedatum", "x")] + [(f"k{i}", v) for i, (_, v) in enumerate(HEAD[2:])],
                    ["1", "2"]),
           csv_text(HEAD[:2] + HEAD[3:], ["1"]), csv_text(HEAD + [(f"x{i}", "y") for i in range(20)], ["1"]),
           csv_text(HEAD + [(f"x{i}", "y") for i in range(21)], ["1"]), "", "1\n2\n", '"open\n',
           csv_text(HEAD, ["1"]) + "a\rb,c\n"]
    for unit in ("mV", "V", " uV ", "\u03bcV", "MICROVOLTS", "volts", ""):
        out.append(csv_text(changed(unit=unit), ["0.25", "1e308", "-3"]))
    for rate in ("", "0", "-5", "hertz", "..", "0.0001 hertz", "  300.5Hz", "1e-9", "\u0665\u0661\u0662 hertz"):
        out.append(csv_text(changed(sample_rate=rate), ["1", "2", "3"]))
    for at in TIMES:
        out.append(csv_text(changed(recorded_date=at), ["1"]))
    long = "word " * 200
    out.append(csv_text(changed(classification=long, symptoms=long, device="", lead=""), ["1"]))
    return out


def lines():
    server()
    from server import ecg

    out = [line("when", [s], None if (t := ecg.when(s)) is None else compact(t.isoformat())) for s in TIMES]
    for text in texts():
        try:
            ev, wave = ecg.from_csv(text)
        except (ValueError, ecg.csv.Error):
            out.append(line("from_csv", [text], None))
            continue
        out.append(line("from_csv", [text], compact([ev, wave])))

    chance = random.Random("watch_ecg")
    for at in TIMES[:12]:
        for kind in (ecg.IRREGULAR, "HKQuantityTypeIdentifierStepCount"):
            attrs = {"type": kind, "startDate": at, "endDate": chance.choice(TIMES[:12]),
                     "sourceName": chance.choice(["A  Watch", "", "w" * 300])}
            ev = ecg.from_record(attrs)
            out.append(line("from_record", [attrs], None if ev is None else compact(ev)))

    keys = [f"ecg:{KEY}", f"rhythm:{KEY}", f"ecg:{KEY[::-1]}", f"ecg:{KEY}\n", "ecg:0123", f"ECG:{KEY}", "", None, 5]
    for _ in range(40):
        lists = []
        for _side in range(2):
            rows = []
            for _row in range(chance.randrange(4)):
                row = {}
                for name, values in (("key", keys), ("start", ["2026-01-02", "2025-05-05", None, 7]),
                                     ("device", ["a", "b"]), ("lead", ["I", None]), ("avg_hr", [60, 61.5])):
                    if chance.random() < 0.7:
                        row[name] = chance.choice(values)
                rows.append(chance.choice([row, row, row, "x"]))
            lists.append(chance.choice([rows, rows, rows, []]))
        out.append(line("merge", lists, compact(ecg.merge(*lists))))

    waves = [{"key": f"ecg:{KEY}", "rate": 512, "unit": "\u00b5V", "lead": "Lead I", "samples": [0, -12.346, 7, 5.0]},
             {"key": f"ecg:{KEY}", "rate": None, "unit": "\u00b5V", "samples": [1e15, -0.5, 1e300]},
             {"key": f"ecg:{KEY}", "rate": 300.5, "unit": "\u00b5V", "lead": None, "samples": []}]
    for wave in waves:
        raw = ecg.pack(wave)
        assert ecg.unpack(raw) == wave
        out.append(line("packed", [raw.hex()], compact(wave)))
    out += [line("opened", [h], compact(ecg.unpack(bytes.fromhex(h)))) for h in RUST_PACKED]
    return out
