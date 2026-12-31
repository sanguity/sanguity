"""base64_lenient: what Python's base64 does with any text, as a key file or a sealed field holds it. A line's first
column says what it is:

  b64  the text, b64decode() of it, b64decode(validate=True) of it
  b32  the text, b32decode() of it
  enc  bytes, then b64encode(), urlsafe_b64encode() and b32encode() of them

The text is a JSON string whose characters are its bytes (U+0000 to U+00FF). Bytes are hex; a refusal is !. The keys
in it are made up."""
import base64, itertools, json, random

CRATE = "vault"
# not about Unicode: it names the Python, as what b64decode(validate=True) takes differs between versions (3.11 takes
# QUJD====), and 15.0.0 is the Unicode of 3.12, the image's
UNICODE = "15.0.0"

KEY = base64.b64encode(bytes(range(32))).decode()   # a made-up key, as a key file writes one
KEY2 = base64.b64encode(bytes(range(32, 64))).decode()


def by_hand():
    """What a person makes of a key file's line, and each shape of padding"""
    k, bare = KEY, KEY.rstrip("=")
    yield from (k, bare, k + "=", k + "==", k + "====", "=" + k, "==" + k, k + "text", k + " text", k + "=text",
                k + KEY2, k + "\x0c" + KEY2, k + " " + KEY2, bare + KEY2, f'"{k}"', f"'{k}'", f"`{k}`", "key=" + k,
                "KEY = " + k, "export KEY=" + k, k[:10] + " " + k[10:], k[:10] + "\t" + k[10:], " ".join(k),
                k[:10] + "-" + k[10:], k[:10] + "_" + k[10:], k + " # my key", k + ",", k + ";", k + "\x00",
                k + "\x1c", "\x1f" + k, k + "\x85", k + "\xa0", "\xef\xbb\xbf" + k, k[:-2], k[:-1], k + "A",
                k + "AAAA", k.lower(), k.swapcase(), k.replace("A", "="), k[:20] + "=" + k[20:],
                k[:21] + "=" + k[21:], k[:22] + "==" + k[22:], k[:23] + "=" + k[23:])
    yield from ("", "=", "==", "===", "====", "A", "AB", "ABC", "ABCD", "Q=", "Q==", "Q===", "QQ", "QQ=", "QQ==",
                "QR==", "QU=", "QUI=", "QUJ=D=", "QUI=QUJD", "QQ==QUJD", "QUJD=QUJD", "QU=JD", "QU==JD", "QU=!=JD",
                "QU= =", "QUI==", "QUIx=", "QQ=x=", "QQ=xx", "QU=A=", "QU=ABCD=", "QU=ABCD=EFGH", "QU=ABCDE=",
                "Q=U=", "QUJD====", "////", "++++", "-_-_", "QUJD\n", "QU\nJD", "QUJD\r\n", "\xff\xfe", "!!!!")


def lenient_texts():
    rng = random.Random("base64_lenient")
    yield from by_hand()
    for length in range(5):   # every text of up to 4 of these
        for text in itertools.product("QR/=!\n", repeat=length):
            yield "".join(text)
    for _ in range(700):
        yield "".join(rng.choice("ABQz09+/=====-_ \n\t\x0c\x1c!\"'\x80\xff") for _ in range(rng.randrange(5, 21)))
    for _ in range(500):   # a key's line with a few characters put in, taken out or changed
        line = list(rng.choice((KEY, KEY2, KEY.rstrip("="))))
        for _ in range(rng.randrange(1, 4)):
            at, new = rng.randrange(len(line)), rng.choice(" =\t\x0c\"'x-_#!A0+/\xe9")
            how = rng.randrange(3)
            line[at:at + (how != 0)] = [] if how == 2 else [new]
        yield "".join(line)


def answer(how, data):
    try:
        return how(data).hex()
    except ValueError:   # binascii.Error is one
        return "!"


def lines():
    rows = []
    for text in dict.fromkeys(lenient_texts()):   # none twice
        data = text.encode("latin-1")
        strict = answer(lambda d: base64.b64decode(d, validate=True), data)
        rows.append(f"b64\t{json.dumps(text)}\t{answer(base64.b64decode, data)}\t{strict}")
    rng = random.Random("base32")
    texts = ["", "=", "========", "A=======", "AA======", "AAA=====", "AAAA====", "AAAAA===", "AAAAAA==", "AAAAAAA=",
             "AAAAAAAA", "77======", "77777777", "MZXW6YTB", "mzxw6ytb", "MZXW6===", "MZXW6Y==", "01888888",
             "AAAA=AAA", "AAAAAAAA========", "AA======AAAAAAAA", "AAAAAAAAAA======", "MZXW6 ==", "MZXW6===\n"]
    for length in (10, 20):   # secrets as the second sign-in step keeps them, with the padding it puts back
        for _ in range(60):
            secret = base64.b32encode(rng.randbytes(length)).decode().rstrip("=")
            texts.append(secret + "=" * (-len(secret) % 8))
    for _ in range(300):
        text = "".join(rng.choice("AZ27Q") for _ in range(rng.randrange(1, 17)))
        texts.append(text + "=" * (-len(text) % 8))
    for _ in range(200):
        texts.append("".join(rng.choice("AB7=1a ") for _ in range(rng.choice((7, 8, 8, 16)))))
    for text in dict.fromkeys(texts):
        rows.append(f"b32\t{json.dumps(text)}\t{answer(base64.b32decode, text.encode('latin-1'))}")
    for length in itertools.chain(range(41), (63, 64, 65, 255)):
        for data in (rng.randbytes(length), b"\xff" * length, b"\xfb\xef\xbe"[:length % 4] * (length // 3 + 1)):
            written = (base64.b64encode(data), base64.urlsafe_b64encode(data), base64.b32encode(data))
            rows.append("enc\t" + "\t".join([data.hex()] + [w.decode() for w in written]))
    return list(dict.fromkeys(rows))
