"""offsite: what server/offsite.py writes and takes, with made-up keys and each nonce prefix counted up, so that the
table is the same each time. No recovery word is in it: a word is named by its place in the list. A line's first column
says what it is:

  vector    V1 to V11's name, its value (V11: the places of three phrases' words)
  outer     a data key, its outer key, the outer key's id
  words     a phrase's 16 bytes, the places of its 10 words
  parse     a phrase as typed, as a JSON list of pieces: a number is the word at that place, a string is itself,
            ["u", i] the word in capitals, ["t", i] with a capital, ["r", i, old, new] with old replaced by new; then
            ok and the 16 bytes, or !count and how many words there were, !word and which, or !range
  list      what is done to the word list's text, ok or !
  envelope  a key envelope, sealed under the phrase of bytes 0 to 15; ok with its keys, writer (JSON) and time, or
            !damaged, !wrong
  seal      keys, writer (JSON), time, the envelope seal_envelope makes of them under that phrase
  padded    the whole length of an envelope whose body is filled out with spaces, ok or !damaged
  copy      data keys, a file; ok with the outer key id and what it opens to, or !notsealed, !nokey, !damaged

Bytes are hex, several keys are joined by commas."""
import base64, hashlib, json, os, random, sys, tempfile, unicodedata

CRATE = "vault"
UNICODE = "15.0.0"   # casefold(), \\s and \\d of a phrase as typed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
E = bytes(range(16))                       # the made-up phrase's bytes
DK = bytes(range(32))                      # made-up data keys
DK2 = bytes(range(32, 64))
PHRASE_WRONG = bytes(16)


class Counted:
    """In place of crypto's secrets: each token_bytes is the next number, or zeros"""

    def __init__(self, zeros=False):
        self.n, self.zeros = 0, zeros

    def token_bytes(self, size):
        self.n += 1
        return bytes(size) if self.zeros else self.n.to_bytes(size, "big")


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, offsite
    before = crypto.secrets
    try:
        with tempfile.TemporaryDirectory() as folder:
            return (vectors(crypto, offsite, folder) + outers(offsite) + phrases(offsite) + lists(offsite, folder)
                    + envelopes(crypto, offsite) + copies(crypto, offsite, folder))
    finally:
        crypto.secrets = before
        offsite.words.cache_clear()
        offsite._index.cache_clear()


def read(path):
    with open(path, "rb") as f:
        return f.read()


def stream(crypto, path, data, key, chunk):
    with crypto.StreamWriter(path, chunk=chunk, key=key) as w:
        w.write(data)
    return read(path)


def vectors(crypto, offsite, folder):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    crypto.secrets = Counted(zeros=True)
    ko = offsite.outer_key(DK)
    out = [("V1", HKDF(hashes.SHA256(), 42, bytes(range(13)), bytes(range(0xf0, 0xfa))).derive(b"\x0b" * 22))]
    out += [(f"V{n}", offsite.outer_key(dk)) for n, dk in ((2, DK), (3, DK2), (4, b"\xff" * 32))]
    out.append(("V5", Scrypt(salt=b"SodiumChloride", length=64, n=16384, r=8, p=1).derive(b"pleaseletmein")))
    out.append(("V6", offsite.phrase_key(E)))
    path = os.path.join(folder, "v")
    out += [(f"V7.{len(p)}", stream(crypto, path, p, ko, 16))
            for p in (b"Zq7 fictional backup bytes!", b"", b"A" * 32)]
    src = os.path.join(folder, "sanguity-backup-20261211-030000.tar.gz")
    with open(src, "wb") as f:
        f.write(b"Zq7 fictional backup bytes!")
    sealed = offsite.seal_file(src, path, DK)
    out += [("V8", read(path)), ("V8.sha", bytes.fromhex(sealed.sha256))]
    out.append(("V9", crypto.seal(b"Zq7 fictional field", key=DK)))
    v10 = offsite.seal_envelope(E, [DK], "zq7-test-uid", 1765497600)
    out += [("V10", v10), ("V10.sha", hashlib.sha256(v10).digest())]
    rows = [f"vector\t{name}\t{value.hex()}" for name, value in out]
    index = {w: i for i, w in enumerate(offsite.words())}
    for n, entropy in enumerate((bytes(16), E, b"\xff" * 16), 1):
        rows.append(f"vector\tV11.{n}\t{','.join(str(index[w]) for w in offsite.words_of(entropy))}")
    return rows


def outers(offsite):
    rng = random.Random(1)
    keys = [DK, DK2, b"\xff" * 32, bytes(32)] + [rng.randbytes(32) for _ in range(20)]
    return [f"outer\t{k.hex()}\t{offsite.outer_key(k).hex()}\t{offsite.outer_key_id(k)}" for k in keys]


def places(n):
    """The places of the 10 words of the number n, below 7776**10"""
    out = []
    for _ in range(10):
        n, d = divmod(n, 7776)
        out.append(d)
    return out[::-1]


def render(words, pieces):
    out = []
    for p in pieces:
        if isinstance(p, int):
            out.append(words[p])
        elif isinstance(p, str):
            out.append(p)
        elif p[0] == "u":
            out.append(words[p[1]].upper())
        elif p[0] == "t":
            out.append(words[p[1]].title())
        else:
            out.append(words[p[1]].replace(p[2], p[3]))
    return "".join(out)


def typed():
    """Phrases as typed, each a list of pieces"""
    ten = places(int.from_bytes(E, "big"))

    def joined(items, sep=" ", head="", tail=""):
        out = [head] if head else []
        for i, item in enumerate(items):
            out += ([sep] if i else []) + [item]
        return out + ([tail] if tail else [])

    yield joined(ten)
    yield joined(ten, ",")
    yield joined(ten, ", ", "  ", "\n")
    yield joined(ten, ",,,\r\n")
    yield joined([["u", i] for i in ten])
    yield joined([["t", i] for i in ten])
    # numbers as a sheet has them, before the words
    for mark in (". ", " ", ") ", ".. ", ".", ""):
        out = []
        for n, i in enumerate(ten, 1):
            out += [f"{n}{mark}", i, " "]
        yield out
    # numbers of other scripts (decimal ones are numbers, superscripts and Roman ones aren't), and numbers anywhere
    for number in ("\uff11.", "\u0661", "\u0967.", "1234567890123456789012345678901234567890", "\u00b2", "\u2160",
                   "\u00bd", "1..", ".1", "1,", "#1", "-1", "+1", "1\uff0e", "\U0001d7d9"):
        yield [number, " "] + joined(ten)
        yield joined(ten, tail=" " + number)
    # every space Python has, and some that look like one
    spaces = [chr(c) for c in range(0x110000) if chr(c).isspace()]
    for space in spaces + ["\u200b", "\ufeff", "\u180e", ";", "-", "\u3001", "\uff0c", "\0"]:
        yield joined(ten, space)
    # casefold, not lower(): a long s, a Kelvin sign, a sharp s, a ligature, a dotted I
    for old, new in (("s", "\u017f"), ("k", "\u212a"), ("ss", "\u00df"), ("fi", "\ufb01"), ("i", "\u0130"),
                     ("i", "\u0131"), ("a", "\uff41"), ("e", "e\u0301"), ("a", "A")):
        out = []
        for i in ten:
            out += [["r", i, old, new], " "]
        yield out
    # too few, too many
    for count in (0, 1, 9, 11, 20):
        yield joined((ten * 2)[:count])
    yield ["  ,, \n "]
    yield ["1. 2. 3."]
    yield joined(ten[:9], tail=" 10.")
    # a word that isn't in the list, at each place; two of them; one among too few
    for at in range(10):
        yield joined(ten[:at] + ["zq7canary"] + ten[at + 1:])
    yield joined(ten[:3] + ["zq7canary", "zq7other"] + ten[5:])
    yield joined(["zq7canary"] + ten[:8])
    yield joined(ten[:9] + [["r", ten[9], "", "-"]])
    # past 16 bytes: the first number that is, the last that isn't, the largest, and an unknown word after a large one
    for n in ((1 << 128) - 1, 1 << 128, (1 << 128) + 1, 7776 ** 10 - 1, 7775 * 7776 ** 9, 0, 1, 7776):
        yield joined(places(n))
    yield joined(places(7776 ** 10 - 1)[:9] + ["zq7canary"])
    # hyphenated words, which a hyphen mustn't split
    yield None


def phrases(offsite):
    words = offsite.words()
    index = {w: i for i, w in enumerate(words)}
    rng = random.Random(2)
    entropies = [bytes(16), E, b"\xff" * 16, bytes(15) + b"\x01", b"\x01" + bytes(15)]
    entropies += [rng.randbytes(16) for _ in range(200)]
    out = [f"words\t{e.hex()}\t{','.join(str(index[w]) for w in offsite.words_of(e))}" for e in entropies]
    hyphened = [i for i, w in enumerate(words) if "-" in w]
    seen = set()
    for pieces in typed():
        if pieces is None:
            pieces = []
            for i in (hyphened * 10)[:10]:
                pieces += [i, " "]
        text = json.dumps(pieces)
        if text in seen:
            continue
        seen.add(text)
        try:
            result = "ok " + offsite.entropy_of(render(words, pieces)).hex()
        except offsite.PhraseError as e:
            said = str(e)
            if said.startswith("A recovery phrase is 10 words; that was "):
                result = "!count " + said.rstrip(".").rsplit(" ", 1)[1]
            elif said.endswith(" isn't one of the recovery words."):
                result = "!word " + said.split()[1]
            elif said.startswith("Those words aren't"):
                result = "!range"
            else:
                raise
        out.append(f"parse\t{text}\t{result}")
    return out


def damaged_list(text, what):
    """The word list's text with `what` done to it"""
    lines = text.split("\n")[:-1]

    def joined(new):
        return "".join(line + "\n" for line in new)

    first = lines[0].split("\t")
    changes = {
        "whole": lambda: text,
        "no last line feed": lambda: text[:-1],
        "two last line feeds": lambda: text + "\n",
        "windows line ends": lambda: text.replace("\n", "\r\n"),
        "empty": lambda: "",
        "a line feed alone": lambda: "\n",
        "one short": lambda: joined(lines[:-1]),
        "two swapped": lambda: joined([lines[1], lines[0]] + lines[2:]),
        "a word twice": lambda: joined([lines[0], lines[1].split("\t")[0] + "\t" + first[1]] + lines[2:]),
        "a capital": lambda: joined([first[0] + "\t" + first[1].title()] + lines[1:]),
        "a blank line": lambda: joined(lines[:1] + [""] + lines[1:]),
        "a space after": lambda: joined([lines[0] + " "] + lines[1:]),
        "one more": lambda: joined(lines + ["66667\tzq"]),
        "a wrong number": lambda: joined(["11112\t" + first[1]] + lines[1:]),
        "an arabic digit": lambda: joined(["1111\u0661\t" + first[1]] + lines[1:]),
        "a space for the tab": lambda: joined([" ".join(first)] + lines[1:]),
        "a digit in a word": lambda: joined([lines[0] + "1"] + lines[1:]),
        "a hyphen at the end": lambda: joined([lines[0] + "-"] + lines[1:]),
        "a hyphen at the start": lambda: joined([first[0] + "\t-" + first[1]] + lines[1:]),
        "two hyphens": lambda: joined([lines[0] + "--zq"] + lines[1:]),
        "a hyphened word": lambda: joined([lines[0] + "-zq"] + lines[1:]),
        "another word": lambda: joined([first[0] + "\tzqzq"] + lines[1:]),
        "a letter beyond ascii": lambda: joined([first[0] + "\t\u00e9"] + lines[1:]),
        "no word": lambda: joined([first[0] + "\t"] + lines[1:]),
    }
    return changes[what]()


LIST_CHANGES = ("whole", "no last line feed", "two last line feeds", "windows line ends", "empty", "a line feed alone",
                "one short", "two swapped", "a word twice", "a capital", "a blank line", "a space after", "one more",
                "a wrong number", "an arabic digit", "a space for the tab", "a digit in a word", "a hyphen at the end",
                "a hyphen at the start", "two hyphens", "a hyphened word", "another word", "a letter beyond ascii",
                "no word")


def lists(offsite, folder):
    real = offsite._WORDLIST
    text = read(real).decode("ascii")
    path = os.path.join(folder, "list")
    out = []
    try:
        for what in LIST_CHANGES:
            with open(path, "wb") as f:
                f.write(damaged_list(text, what).encode("utf-8"))
            offsite._WORDLIST = path
            offsite.words.cache_clear()
            try:
                offsite.words()
                result = "ok"
            except RuntimeError:
                result = "!"
            out.append(f"list\t{what}\t{result}")
    finally:
        offsite._WORDLIST = real
        offsite.words.cache_clear()
    return out


def body(**over):
    d = {"format": 1, "keys": [b64(DK)], "updated": 1, "writer": "u", **over}
    return json.dumps(d, separators=(",", ":"), sort_keys=True).encode()


def b64(key):
    return base64.b64encode(key).decode("ascii")


def raw(keys=None, updated="1", writer='"u"', fmt="1", more=""):
    keys = keys or f'["{b64(DK)}"]'
    return f'{{"format":{fmt},"keys":{keys},"updated":{updated},"writer":{writer}{more}}}'.encode()


def bodies():
    one = b64(DK)
    many = [b64(bytes([i]) * 32) for i in range(66)]
    yield body()
    yield body(keys=[one, b64(DK2)], writer="zq7-test-uid", updated=1765497600)
    yield body(keys=[b64(DK2), one])
    for n in (64, 65, 0):
        yield body(keys=many[:n])
    yield body(keys=[one, one])
    yield body(keys=[one, b64(DK2), one])
    for fmt in (True, False, 0, 2, -1, 1.0, "1", None, [1]):
        yield body(format=fmt)
    yield raw(fmt="1.0e0")
    yield raw(fmt="01")
    for keys in (one, {}, {"a": one}, None, 5):
        yield body(keys=keys)
    for key in (None, 1, "", one.rstrip("="), one + "=", one + "==", one[:-1] + "==", one[:-2] + "\n=", " " + one,
                one + " ", one + "\n", one[:-2] + "9=", one[:-1] + "A", base64.urlsafe_b64encode(b"\xff" * 32).decode(),
                b64(b"\xff" * 32), b64(bytes(31)), b64(bytes(33)), b64(bytes(64)), "\u00e9" * 44, one[:20] + "=" + one[20:]):
        yield body(keys=[key])
    for writer in ("", "u", "x" * 64, "x" * 65, "\u00e9" * 64, "\u00e9" * 65, "\U0001f600" * 64, "\U0001f600" * 65,
                   "a\0b", "\ud800", "x" * 63 + "\udc00", 5, None, ["u"], True):
        yield body(writer=writer)
    for updated in (0, 1 << 63, (1 << 64) - 1, 1 << 64, 10 ** 30, -1, -(10 ** 30), True, False, 1.5, 0.0, "1", None):
        yield body(updated=updated)
    for updated in ("-0", "1E2", "1e400", "NaN", "Infinity", "-Infinity", "01", "1.", "+1", "9" * 4300, "9" * 4301,
                    "-" + "9" * 4300):
        yield raw(updated=updated)
    for field in ("format", "keys", "updated", "writer"):
        d = json.loads(body())
        del d[field]
        yield json.dumps(d).encode()
        d = json.loads(body())
        d[field.upper()] = d.pop(field)
        yield json.dumps(d).encode()
    yield body(extra=1)
    yield raw(more=',"writer":"v"')
    yield raw(more=',"writer":"u"')
    yield raw(more=',"format":1')
    yield raw(more=',"\\u0077riter":"u"')
    yield raw(more=',"extra":NaN')
    yield raw(keys=f'["\\u0041{one[1:]}"]')
    yield raw(keys=f'["{one}"]', writer='"\\/"')
    yield raw(writer='{"a":1,"a":2}')
    yield b" \t\r\n" + body() + b" \t\r\n"
    yield json.dumps(json.loads(body()), indent=2).encode()
    yield json.dumps({"writer": "u", "updated": 1, "keys": [one], "format": 1}).encode()
    yield b"\xef\xbb\xbf" + body()
    yield body() + b"x"
    yield body() + body()
    yield body().decode().encode("utf-16")
    yield b'{"format":1,"keys":["' + one.encode() + b'"],"updated":1,"writer":"\xff"}'
    yield b'{"format":1,"keys":["' + one.encode() + b'"],"updated":1,"writer":"\xed\xa0\x80"}'
    yield from (b"", b"{}", b"[]", b"null", b'"x"', b"1", b"not json", b"\xff\xfe", b"[" * 3000, b'{"a":' * 3000,
                b"[" + body() + b"]")


def opened(offsite, blob):
    try:
        d = offsite.open_envelope(blob, E)
    except offsite.WrongPhrase:
        return "!wrong"
    except offsite.Refused:
        return "!damaged"
    keys = ",".join(k.hex() for k in d["keys"])
    return f"ok {keys} {json.dumps(d['writer']).replace(' ', chr(92) + 'u0020')} {d['updated']}"


def envelopes(crypto, offsite):
    crypto.secrets = Counted()
    key = offsite.phrase_key(E)
    out = []
    for text in bodies():
        blob = crypto.seal(text, key=key)
        out.append(f"envelope\t{blob.hex()}\t{opened(offsite, blob)}")
    good = crypto.seal(body(), key=key)
    changed = [good[:n] for n in (0, 3, 4, 7, 8, 20, 35, 36, len(good) - 1)]
    changed += [good[:i] + bytes([good[i] ^ 1]) + good[i + 1:] for i in (0, 4, 7, 8, 19, 20, len(good) - 1)]
    changed += [good + b"\0", b"SGS1" + good[4:], good[:4] + bytes(32), good[:4] + bytes(31)]
    changed += [crypto.seal(body(), key=offsite.phrase_key(PHRASE_WRONG)), crypto.seal(body(), key=DK)]
    out += [f"envelope\t{blob.hex()}\t{opened(offsite, blob)}" for blob in changed]
    rng = random.Random(3)
    for keys, writer, updated in (([DK], "zq7-test-uid", 1765497600), ([DK, DK2], "x" * 64, 0),
                                  ([rng.randbytes(32) for _ in range(64)], "u", 1),
                                  ([DK2], "\u00e9 \"\\/\n\x7f\U0001f600\u2028", (1 << 64) - 1)):
        blob = offsite.seal_envelope(E, keys, writer, updated)
        said = json.dumps(writer).replace(" ", chr(92) + "u0020")
        out.append(f"seal\t{','.join(k.hex() for k in keys)}\t{said}\t{updated}\t{blob.hex()}")
    for total in (offsite._ENVELOPE_MOST - 1, offsite._ENVELOPE_MOST, offsite._ENVELOPE_MOST + 1):
        blob = crypto.seal(body() + b" " * (total - offsite._SGE_LEAST - len(body())), key=key)
        assert len(blob) == total
        out.append(f"padded\t{total}\t{opened(offsite, blob).split()[0]}")
    return out


def copies(crypto, offsite, folder):
    crypto.secrets = Counted()
    ko, ko2 = offsite.outer_key(DK), offsite.outer_key(DK2)
    path = os.path.join(folder, "copy")
    plain = bytes(i % 251 for i in range(300))
    good = stream(crypto, path, plain, ko, crypto.CHUNK)
    empty = stream(crypto, path, b"", ko2, crypto.CHUNK)
    files = [good, empty, stream(crypto, path, plain, ko, 16), stream(crypto, path, plain, ko, crypto.CHUNK - 1)]
    files += [good[:n] for n in (0, 3, 4, 18, 19, 20, 35, len(good) - 1)]
    files += [good[:i] + bytes([good[i] ^ 1]) + good[i + 1:] for i in (0, 4, 8, 15, 18, 19, len(good) - 1)]
    for size in (0, 16, crypto.CHUNK + 1, 0xFFFFFFFF):
        files.append(good[:15] + size.to_bytes(4, "big") + good[19:])
    files += [good + b"\0", good[:19] + empty[19:], crypto.seal(plain, key=ko), b"made up, never sealed",
              stream(crypto, path, plain, DK, crypto.CHUNK)]
    out = []
    for keys in ([DK, DK2], [DK2, DK], [DK], [DK2], [], [DK, DK]):
        for data in files if keys == [DK, DK2] else (good, empty):
            src, dest = os.path.join(folder, "src"), os.path.join(folder, "dest")
            with open(src, "wb") as f:
                f.write(data)
            try:
                kid = offsite.unseal_file(src, dest, keys)
                result = f"ok {kid} {read(dest).hex()}"
                os.remove(dest)
            except offsite.Refused as e:
                result = {offsite.Refused.NOT_SEALED: "!notsealed", offsite.Refused.NO_KEY: "!nokey",
                          offsite.Refused.DAMAGED: "!damaged"}[str(e)]
                assert not os.path.exists(dest) and not os.path.exists(dest + ".part")
            out.append(f"copy\t{','.join(k.hex() for k in keys)}\t{data.hex()}\t{result}")
    return out
