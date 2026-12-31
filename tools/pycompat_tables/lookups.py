"""lookups: the hashes that stand for names, files and links in the database, each made by the server's own function,
with two made-up peppers and two made-up data keys. A line's first column says what it is, the second which pepper or
data key made it:

  pepper    a pepper
  key       a data key
  label     the label's name, the text after it in what pepper_mac() was given, the function's result
  source    a record's key, records._hash() of it
  document  a file's length (byte n is (31 * n + 7) % 251), doc_sha.of_bytes() of it
  uid       "profile|identifier", calendar._uid() of the two
  tag       a key, notify._refill_tag() of it
  account   a profile's number, jobs._account_key() of it
  name      a text, crypto.keyed_name() of it

Bytes are hex; text is a JSON string; a hash is as the function returns it."""
import hashlib, json, os, sys

CRATE = "vault"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PEPPERS = [bytes(range(32)), hashlib.sha256(b"made-up pepper 2").digest()]
KEYS = [bytes(range(32)), hashlib.sha256(b"made-up key 1").digest()]
LABELS = {   # the name in the Rust: the bytes before the text
    "EditTarget": b"sanguity edit target\x00", "CostMark": b"sanguity cost mark\x00",
    "SameResult": b"sanguity same result\x00", "LabMap": b"sanguity lab map\x00",
    "UnitChoice": b"sanguity unit choice\x00", "CsvMap": b"sanguity csv map\x00", "Look": b"sanguity look\x00"}
SIZES = (0, 1, 63, 64, 65, 65535, 65536, 65537, 200000)

AWKWARD = ["", " ", "\t\r\n", "\x1c\x1d\x1e\x1f", "\x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000",
           "\u200b", "\ufeff", "\x00", "a", "  a  ", "fhir:Observation/made-up-1", "labday:2026-01-02|Glucose",
           "A|B", "a\x1fb", "a\x1eb", "\u03b2\u2082-microglobulin", "10\u00b3/\u00b5L", "10\u00b3/\u03bcL",
           "IBUPROFEN\u0130500", "caf\u00e9", "cafe\u0301", "\u6f22\u5b57 \U0001F600", "\U00031350\U0010FFFD",
           'say "no"\\ \x7f', "x" * 63, "x" * 64, "x" * 65, "made-up " * 200]


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import (calendar, crossmatch, crypto, csvmap, doc_sha, edits, jobs, labmap, lookmarks, notify, oop,
                        records, security, unitchoices, uploads)
    pepper, mac, handed = security._pepper, security.pepper_mac, crypto.keyring._handed
    given = []

    def recorded(data):
        given.append(data)
        return mac(data)

    security.pepper_mac = recorded
    try:
        out = []
        for n, one in enumerate(PEPPERS):
            security.set_pepper(one)
            out.append(f"pepper\t{n}\t{one.hex()}")

            def label(name, function, *args):
                result = function(*args)
                before = LABELS[name]
                assert given[-1].startswith(before), name
                out.append(f"label\t{n}\t{name}\t{json.dumps(given[-1][len(before):].decode('utf-8'))}\t{result}")

            for text in AWKWARD:
                label("EditTarget", edits.target_hash, text)
                label("CostMark", oop.target_hash, text)
            results = [crossmatch.point_key(s, p) for s, p in (
                ({"key": "made-up|mg/dL", "unit": "mg/dL"}, ["2026-01-02", 5.0, None, None, "", "5,0"]),
                ({"name": " Glucose ", "unit": "mmol/L"}, ["2026-01-02T03:04:05+00:00", 5]),
                ({"key": " ", "name": "\u0130ron", "unit": "\u00b5g/dL"}, ["2026-01-02", 1e16]),
                ({"name": "\u03b2\u2082", "unit": None}, ["2026-01-02", None]))]
            for a, b in [(results[0], results[1]), (results[1], results[0]), (results[2], results[3]),
                         (results[3], results[3]), ("", ""), ("z", "a"), ("\U00010000", "\uffff"),
                         (crossmatch.with_imp(results[0], 7), crossmatch.with_imp(results[0], 3))]:
                label("SameResult", crossmatch.pair_hash, a, b)
            for text in AWKWARD:
                label("LabMap", labmap.lookup, "made-up", text, "mg/dL", None)
                label("UnitChoice", unitchoices.lookup, text, None, "mg/dL")
                label("CsvMap", csvmap.lookup, ["Date", text, "Unit"])
                label("Look", lookmarks.ref, "made-up", text, 7)
            label("LabMap", labmap.lookup, "csv", "Glucose", "mmol/L", "2345-7", 3)
            label("LabMap", labmap.lookup, "csv", "Glucose", None, None, None)
            label("UnitChoice", unitchoices.lookup, "Glucose", " 2345-7 ", "10\u00b3/\u00b5L")
            label("CsvMap", csvmap.lookup, [])
            label("CsvMap", csvmap.lookup, ["\uff24\uff21\uff34\uff25", "  Stra\u00dfe\u00a0 (mg) ", "x" * 500])
            label("Look", lookmarks.ref, "made-up")
            label("Look", lookmarks.target, next(iter(lookmarks.OF)), "b", "a")

            secret = records._key_secret(None)
            for text in AWKWARD:
                out.append(f"source\t{n}\t{json.dumps(text)}\t{json.dumps(records._hash(secret, text))}")
            for size in SIZES:
                data = bytes((31 * i + 7) % 251 for i in range(size))
                out.append(f"document\t{n}\t{size}\t{doc_sha.of_bytes(None, data)}")
            uids = calendar._uid_secret(None)
            for pid, ident in [(1, ""), (0, "dose"), (12, "a|b"), (10 ** 20, "made-up")] + [(3, t) for t in AWKWARD]:
                uid = calendar._uid(uids, pid, ident)
                out.append(f"uid\t{n}\t{json.dumps(f'{pid}|{ident}')}\t{json.dumps(uid)}")
            for text in AWKWARD:
                out.append(f"tag\t{n}\t{json.dumps(text)}\t{notify._refill_tag(None, text)}")
            for pid in (1, 2, 10, 42, 2 ** 63 - 1, 10 ** 30):
                out.append(f"account\t{n}\t{pid}\t{jobs._account_key(None, pid)}")

        for n, key in enumerate(KEYS):
            # the second key is there too and must not be used: the current one names files
            crypto.keyring.hand_over([key, KEYS[1 - n]])
            out.append(f"key\t{n}\t{key.hex()}")
            for text in AWKWARD:
                out.append(f"name\t{n}\t{json.dumps(text)}\t{crypto.keyed_name(text)}")
            for upload, rel in ((1, "Labs/R\u00c9SULTS.PDF"), (7, "Stra\u00dfe/\u0130.csv"), (12, "export.xml")):
                text = f"{upload}/{rel.casefold()}"
                out.append(f"name\t{n}\t{json.dumps(text)}\t{uploads._key(upload, rel)}")
        return out
    finally:
        security.pepper_mac = mac
        security.set_pepper(pepper)
        crypto.keyring.hand_over(handed)
