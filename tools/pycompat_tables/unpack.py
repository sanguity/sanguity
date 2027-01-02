"""unpack: a case's name, a made zip in hex, the rules it is unpacked by (JSON), then what 0.4.2's uploads._unpacked
makes of it: each file's path, length and CRC-32, or its refusal's words and status. The last two cases have no zip: they
are the record types cycle_tracking._left_out names, with cycle tracking on and off.

The zips are written byte by byte (zip_words' writer), and a run of zeros is packed by hand, so that the table is the
same whatever compresses."""
import contextlib, json, os, random, stat, sys, tempfile, warnings, zlib

from pycompat_tables._labs import ROOT
from pycompat_tables.zip_words import entry, made

CRATE = "records"
UNICODE = "15.0.0"   # the paths are put in Unicode's composed form
MIB = 1 << 20
RULES = {"name": "export.zip", "into": "", "phone": False, "most_files": 20000, "most_bytes": 2048 * MIB,
         "most_file": 50 * MIB, "ratio": 200, "files_allowed": 20000, "bytes_allowed": 2048 * MIB}
TEXT = b"Made-up: a glucose of 5.4, a pulse of 61. "


def zeros(n):
    """(n zeros as one block of deflate's fixed table, how many they are): a zero, then runs of 258 from one back"""
    runs = (n - 1) // 258
    bits, held, out = 0, 0, bytearray()

    def put(value, width):
        nonlocal bits, held
        bits |= value << held
        held += width
        while held >= 8:
            out.append(bits & 255)
            bits >>= 8
            held -= 8

    def code(value, width):   # a Huffman code goes in from its top bit
        put(int(format(value, "0%db" % width)[::-1], 2), width)

    put(1, 1)
    put(1, 2)
    code(0x30, 8)
    for _ in range(runs):
        code(0xC5, 8)
        code(0, 5)
    code(0, 7)
    if held:
        put(0, 8 - held)
    return bytes(out), 1 + 258 * runs


def bomb(name, n):
    packed, size = zeros(n)
    data = bytes(size)
    return entry(name, data, 8, packed=packed)


def cases():
    e = entry
    out = {}

    def add(case, data, /, **rules):
        out[case] = (data, {**RULES, **rules})

    nested = [e(b"a.txt", TEXT), e(b"d/", b""), e(b"d/b.txt", TEXT), e(b"__MACOSX/a", b"fork"), e(b"z.zip", b"PK\x05\x06")]
    for into in ("", "export/", "a/b/", "./", "x/./", "e\u0301/"):
        add(f"files into {into!r}", made(nested), into=into)
    add("nothing", made([]))
    add("folders only", made([e(b"d/", b"")]), most_files=0)
    add("an empty file", made([e(b"a", b"")]))
    add("two of one name", made([e(data=b"one"), e(data=b"two")]))
    add("as many files as fit", made([e(b"a"), e(b"b")]), most_files=2)
    add("a file too many", made([e(b"a"), e(b"b"), e(b"c")]), most_files=2, files_allowed=7)
    add("a file at the limit", made([e(data=TEXT)]), most_file=len(TEXT))
    add("a file past the limit", made([e(data=TEXT)]), most_file=len(TEXT) - 1)
    add("the bytes left at the limit", made([e(b"a"), e(b"b")]), most_bytes=2 * len(TEXT))
    add("a byte past what is left", made([e(b"a"), e(b"b")]), most_bytes=2 * len(TEXT) - 1, bytes_allowed=3 * MIB)
    add("nothing left", made([e(b"a")]), most_bytes=0, bytes_allowed=1536 * MIB)
    for size in (0, 7, 1024, 1536, 10 * 1024 + 1, MIB, MIB + MIB // 2, 50 * MIB, 3 * 1024 * MIB + 5):
        add(f"said in words {size}", made([e(data=TEXT)]), most_file=0, most_bytes=1, files_allowed=1,
            bytes_allowed=size)
        add(f"a file said in words {size}", made([e(data=TEXT)]), most_file=min(size, len(TEXT) - 1))
    add("zeros within the ratio", made([bomb(b"z", MIB)]), ratio=200)
    add("zeros past the ratio", made([bomb(b"z", 3 * MIB)]), ratio=100)
    add("zeros past the ratio on a phone", made([bomb(b"the \"z\"\xe2\x80\x9d", 3 * MIB)]), ratio=100, phone=True)
    add("zeros within a larger ratio", made([bomb(b"z", 3 * MIB)]), ratio=200)
    add("zeros past the file limit before the ratio", made([bomb(b"z", 3 * MIB)]), ratio=100, most_file=MIB)
    add("zeros past the ratio before the file limit", made([bomb(b"z", 5 * MIB)]), ratio=100, most_file=4 * MIB + 1)
    add("a link", made([e(b"l", b"/etc", attr=(stat.S_IFLNK | 0o777) << 16)]))
    add("a folder marked a link", made([e(b"l/", b"", attr=(stat.S_IFLNK | 0o777) << 16)]))
    add("another packing", made([e(method=99)]))
    add("a password", made([e(flags=1)]))
    add("says less", made([e(size=10)]))
    add("bad crc", made([e(crc=1)]))
    add("not a zip", b"PK\x03\x04" + bytes(100))
    add("names differ", made([e(local_name=b"b.txt")]))
    add("refused after a file", made([e(b"a"), e(b"../b")]))
    for phone in (False, True):
        said = " on a phone" if phone else ""
        zname = "my “export”\u202e  of\x01 " + "x" * 90 + ".zip"
        add("a long zip name" + said, made([e(flags=1)]), name=zname, phone=phone)
        add("not a zip" + said, b"PK\x05\x06" + bytes(10), phone=phone)
        add("goes up" + said, made([e(b"../a")]), phone=phone)
        add("a link" + said, made([e("l “\u200f”".encode(), b"x", flags=0x800, attr=(stat.S_IFLNK | 0o777) << 16)]),
            phone=phone)
        add("too long for its folder" + said, made([e(("y" * 200 + "/").encode() * 5 + b"z" * 15)]),
            into="a-folder/", phone=phone)

    paths = [b"/a", b"C:\\a", b"c:a", b"a/../../b", b"a\\b", b"a/..", b"..a", b"a\x1fb", b"a\x7fb", b"", b" ", b".",
             b"./", b"a//./b", b"x" * 255, b"x" * 256, "é".encode() * 128, b"a/" * 31 + b"b", b"a/" * 32 + b"b",
             (b"y" * 200 + b"/") * 5 + b"z" * 20, b"./" * 600 + b"a", b"a\0b", b"e\xcc\x81.txt",
             ("/" + "é" * 210).encode()]
    for i, path in enumerate(paths):
        add(f"path {i}", made([e(path, flags=0x800)]))
        add(f"path {i} in a folder", made([e(path, flags=0x800)]), into="in/")
    add("cp437", made([e(bytes(range(128, 200)))]))

    draw = random.Random(20270102)
    parts = [b"a", b"B", b"..", b".", b"", b"c:", b"\\", b"\x01", b" ", b"e\xcc\x81", b"\xe2\x84\xab", b"__MACOSX",
             b"\xff", b"q" * 130]
    for i in range(400):
        entries = []
        for _ in range(draw.choice((1, 1, 1, 2, 3))):
            name = b"/".join(draw.choice(parts if draw.random() < 0.4 else parts[:2])
                             for _ in range(draw.randint(1, 4)))
            name = (b"/" if draw.random() < 0.05 else b"") + name + (b"/" if draw.random() < 0.08 else b"")
            flags = 0x800 if draw.random() < 0.5 and b"\xff" not in name else 0
            kind = draw.choice((stat.S_IFREG, stat.S_IFREG, stat.S_IFREG, 0, stat.S_IFLNK))
            if kind == stat.S_IFLNK and draw.random() < 0.6:
                kind = stat.S_IFREG
            entries.append(e(name, TEXT[:draw.randrange(len(TEXT))], flags=flags | (draw.random() < 0.03),
                             attr=(kind | 0o600) << 16))
        add(f"drawn {i}", made(entries), into=draw.choice(("", "", "in/", "é b/")), phone=draw.random() < 0.3,
            most_files=draw.choice((20000, 20000, 1)), most_bytes=draw.choice((2048 * MIB, 2048 * MIB, 40)),
            most_file=draw.choice((50 * MIB, 50 * MIB, 30)))
    return out


@contextlib.contextmanager
def ruled(uploads, rules):
    """uploads reading the server's settings from `rules`"""
    config = uploads.config
    kept = (config.setting, config.PHONE, uploads.max_file, uploads.max_total)
    said = {"UPLOAD_MAX_ZIP_RATIO": rules["ratio"], "UPLOAD_MAX_FILES": rules["files_allowed"]}
    config.setting, config.PHONE = said.__getitem__, rules["phone"]
    uploads.max_file = lambda: rules["most_file"]
    uploads.max_total = lambda: rules["bytes_allowed"]
    try:
        yield
    finally:
        config.setting, config.PHONE, uploads.max_file, uploads.max_total = kept


def answer(at, rules, uploads):
    files = []
    try:
        with ruled(uploads, rules):
            got = uploads._unpacked(at, rules["name"], rules["into"], rules["most_files"], rules["most_bytes"])
            next(got)
            for x in got:
                if isinstance(x, str):
                    files.append([x, 0, 0])
                else:
                    files[-1][1] += len(x)
                    files[-1][2] = zlib.crc32(x, files[-1][2])
    except uploads.UploadError as error:
        return {"refused": str(error), "status": error.status}
    return {"files": files}


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import cycle_tracking, uploads
    out = []
    with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)   # (zipfile's, of the names made here)
        at = os.path.join(folder, "a.zip")
        for name, (data, rules) in cases().items():
            with open(at, "wb") as f:
                f.write(data)
            out.append("\t".join((json.dumps(name), data.hex(), json.dumps(rules, sort_keys=True),
                                  json.dumps(answer(at, rules, uploads)))))
    for tracking in (True, False):
        out.append("\t".join((json.dumps(f"left out, tracking {tracking}"), "", json.dumps({"tracking": tracking}),
                              json.dumps(sorted(cycle_tracking._left_out(tracking))))))
    return out
