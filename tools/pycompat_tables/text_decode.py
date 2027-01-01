"""text_decode: bytes in hex, the encoding declared for them (empty for none), then as a JSON string what 0.4.2's
importers/_ofx.text_of makes of such bytes: decode with "replace", a byte order mark deciding first."""
import json, random

CRATE = "records"
DECLARED = ["", "utf-8", "utf-16", "cp1252", "latin-1"]
FIXED = [
    b"", b"a", b"\xef\xbb\xbf", b"\xef\xbb\xbfa", b"\xef\xbb\xbf\xef\xbb\xbfa", b"\xef\xbb", b"\xff\xfe", b"\xfe\xff",
    b"\xff\xfea\x00", b"\xfe\xff\x00a", b"\xff\xfea", b"\xff\xfea\x00b", b"\xff\xfe\x00\xd8", b"\xff\xfe\x00\xd8a",
    b"\xff\xfe\x00\xd8a\x00", b"\xff\xfe\x00\xdc", b"\xff\xfe\x00\xd8\x00\xd8\x00\xdc", b"\xfe\xff\xd8\x00",
    b"\xfe\xff\xd8\x00\xdc", b"\x00\xd8", b"a\x00\x00", b"\xed\xa0\x80", b"\xc0\xaf", b"\xf0\x9f\x98", b"\xe2\x82",
    b"\xe2\x28\xa1", b"\x80", b"\x81", b"\x80\x81\x8d\x8f\x90\x9d\x9f\xff", bytes(range(256)),
]
BYTES = [0x00, 0x41, 0x80, 0x81, 0x9f, 0xbf, 0xc2, 0xd8, 0xdc, 0xe0, 0xed, 0xef, 0xf0, 0xf4, 0xfe, 0xff]


def decoded(raw, declared):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    return raw.decode(declared or "utf-8", "replace")


def lines():
    chance = random.Random("text_decode")
    mixed = [bytes(chance.choice(BYTES) for _ in range(chance.randrange(1, 10))) for _ in range(150)]
    mixed += [b"\xff\xfe" + m for m in mixed[:50]] + [b"\xfe\xff" + m for m in mixed[:50]]
    return ["\t".join((raw.hex(), declared, json.dumps(decoded(raw, declared))))
            for raw in FIXED + mixed for declared in DECLARED]
