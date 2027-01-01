"""zip_words: a case's name, a made zip in hex (or a fixture's path), then what 0.4.2 makes of it with Python's zipfile:
why the list isn't read, or each entry of it with its name, its path as an upload takes one, and what reading it gives.
The made zips are written here byte by byte, so that the table is the same whatever writes a zip; the damaged ones are
a seeded mixture of changes to them."""
import bz2, json, os, random, stat, struct, sys, tempfile, warnings, zipfile, zlib

from pycompat_tables._labs import ROOT

CRATE = "records"
UNICODE = "15.0.0"   # the paths are put in Unicode's composed form

FIXTURES = ["tests/fixtures/export/before-names.zip",
            "tests/fixtures/importers/epic-mychart/willowbrook-export/visit-records/willowbrook_visit_records.zip"]
TEXT = b"Made-up: a glucose of 5.4, a pulse of 61. " * 4
# TEXT, deflated with a fixed table
PACKED = bytes.fromhex("f34d4c49d52d2db052485448cf294dce2f4e55c84f5330d533d1018a1494e640f866867a0abe03aa1200")
# made-up words deflated with a table of the stream's own
DYNAMIC = bytes.fromhex(
    "7551d10a8030087cf72bf6030541eb7fa28e5e1605b1ffcfb159b61c0c9cc7797aeafbd19d315c70d3e0b085b81cfc9748fb"
    "bca28be70378a6d798e459a69660597e927d3952a908bf8eb90268753534ec2694e1e480b93969896a9b045b4f225edd9a82"
    "1ab0579636af6c5019514109f1cfa58a13903d981ebed4e206")


def deflated(data):
    """data in one stored block of a deflate stream"""
    return b"\x01" + struct.pack("<HH", len(data), len(data) ^ 0xFFFF) + data


def entry(name=b"a.txt", data=TEXT, method=0, packed=None, crc=None, size=None, csize=None, flags=0, attr=0,
          extra=b"", version=20, local_name=None, local_flags=None, offset=None, local_extra=b"", descriptor=False):
    if packed is None:
        packed = {8: deflated, 12: bz2.compress}.get(method, lambda d: d)(data)
    return {"name": name, "method": method, "packed": packed, "crc": zlib.crc32(data) if crc is None else crc,
            "size": len(data) if size is None else size, "csize": len(packed) if csize is None else csize,
            "flags": flags, "attr": attr, "extra": extra, "version": version,
            "local_name": name if local_name is None else local_name,
            "local_flags": flags if local_flags is None else local_flags, "offset": offset, "local_extra": local_extra,
            "descriptor": descriptor}


def made(entries, before=b"", comment=b"", count=None, size=None, start=None, zip64=False, locator=None,
         record64=b"PK\x06\x06"):
    """A zip of `entries`, with what its end says replaced where given"""
    body, listed = b"", b""
    for e in entries:
        at = len(body)
        # with a data descriptor, what is known only after the file stands after it
        sums = (e["crc"], e["csize"] & 0xFFFFFFFF, e["size"] & 0xFFFFFFFF)
        body += struct.pack("<4s5H3L2H", b"PK\x03\x04", e["version"], e["local_flags"], e["method"], 0, 0x21,
                            *((0, 0, 0) if e["descriptor"] else sums), len(e["local_name"]), len(e["local_extra"]))
        body += e["local_name"] + e["local_extra"] + e["packed"]
        if e["descriptor"]:
            body += struct.pack("<4s3L", b"PK\x07\x08", *sums)
        at = at if e["offset"] is None else e["offset"]
        listed += struct.pack("<4s6H3L5H2L", b"PK\x01\x02", 0x0314, e["version"], e["flags"], e["method"], 0, 0x21,
                              e["crc"], e["csize"] & 0xFFFFFFFF, e["size"] & 0xFFFFFFFF, len(e["name"]),
                              len(e["extra"]), 0, 0, 0, e["attr"], at & 0xFFFFFFFF)
        listed += e["name"] + e["extra"]
    n = len(entries) if count is None else count
    size = len(listed) if size is None else size
    start = len(body) if start is None else start
    end = b""
    if zip64:
        at = len(body) + len(listed)
        end = struct.pack("<4sQ2H2L4Q", record64, 44, 45, 45, 0, 0, n, n, size, start)
        end += struct.pack("<4sLQL", b"PK\x06\x07", 0, at, 1)
        n, size, start = 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF
    if locator is not None:
        end = locator
    end += struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, min(n, 0xFFFF), min(n, 0xFFFF), size, start, len(comment))
    return before + body + listed + end + comment


def unicode_path(name, said, version=1, crc=None):
    data = struct.pack("<BL", version, zlib.crc32(name) if crc is None else crc) + said
    return struct.pack("<HH", 0x7075, len(data)) + data


def extra64(*values):
    return struct.pack("<HH", 1, 8 * len(values)) + b"".join(struct.pack("<Q", v) for v in values)


PATHS = ["a.txt", "a/b.txt", "a//./b", "../a", "/a", "C:\\a", "c:a", "a/../../b", "a\\b", "a/..", "..a", "a\x1fb",
         "a\x7fb", "a\u0085b", "", " ", "\u00a0", ".", "./", "a/", "dir/sub/", "e\u0301.txt", "\u212b", "x" * 255,
         "x" * 256, "é" * 128, "a/" * 31 + "b", "a/" * 32 + "b", ("y" * 200 + "/") * 5 + "z" * 19,
         ("y" * 200 + "/") * 5 + "z" * 20, "./" * 600 + "a", "1:a", "é:a", "a:b", " a ", "__MACOSX/a"]


def cases():
    e = entry
    out = {
        "empty": made([]),
        "nothing": b"",
        "short": b"PK\x05\x06" + bytes(10),
        "not a zip": b"x" * 100,
        "one of each packing": made([e(), e(b"b.txt", method=8), e(b"c.txt", method=12),
                                     e(b"d.txt", method=8, packed=PACKED)]),
        "empty files": made([e(b"s", b""), e(b"d", b"", 8), e(b"b", b"", 12), e(b"z", b"", 0, packed=b"")]),
        "names twice": made([e(data=b"first"), e(data=b"second")]),
        "cp437": made([e(bytes(range(128, 256))), e(b"low\x01\x7f"), e("é.txt".encode("cp437"))]),
        "utf-8": made([e("é ∑ 王.txt".encode(), flags=0x800), e(b"\xef\xbb\xbfa", flags=0x800)]),
        "utf-8 that isn't": made([e(b"a\xff", flags=0x800, local_flags=0)]),
        "utf-8 cut": made([e(b"\xef\xbb\xbfa\xc3", flags=0x800, local_flags=0)]),
        "utf-8 that isn't before the file": made([e(b"a\xc3", local_flags=0x800)]),
        "nul": made([e(b"a\0b")]),
        "link": made([e(b"l", b"/etc", attr=(stat.S_IFLNK | 0o777) << 16), e(b"f", attr=(stat.S_IFREG | 0o600) << 16)]),
        "folder": made([e(b"d/", b""), e(b"d/a")]),
        "bytes before": made([e()], before=b"#!/bin/sh\n" * 3),
        "comment": made([e()], comment=b"a note"),
        "comment with a signature": made([e()], comment=b"PK\x05\x06"),
        "bytes after": made([e()]) + b"tail",
        "truncated": made([e()])[:-30],
        "cut short of the end": made([e()])[:-1],
        "directory offset": made([e()], size=10 ** 6),
        "directory short": made([e()], size=20),
        "directory magic": made([e()], size=200, before=bytes(200)),
        "name runs past the directory": made([e(extra=b"")], size=48),
        "version": made([e(version=64)]),
        "version 6.3": made([e(version=63)]),
        "extra corrupt": made([e(extra=struct.pack("<HH", 0x9999, 40))]),
        "extra of three bytes": made([e(extra=b"\x01\x00\x08")]),
        "unicode path": made([e(b"old", extra=unicode_path(b"old", "né.txt".encode()))]),
        "unicode path with a nul": made([e(b"old", extra=unicode_path(b"old", b"a\0b"))]),
        "unicode path of another name": made([e(b"old", extra=unicode_path(b"old", b"new", crc=1))]),
        "unicode path of another version": made([e(b"old", extra=unicode_path(b"old", b"new", version=2))]),
        "unicode path empty": made([e(b"old", extra=unicode_path(b"old", b""))]),
        "unicode path short": made([e(extra=struct.pack("<HH", 0x7075, 2) + b"\x01\x00")]),
        "unicode path not utf-8": made([e(b"old", extra=unicode_path(b"old", b"\xff"))]),
        "header magic": made([e()], before=b"")[:0] + b"XX" + made([e()])[2:],
        "header truncated": made([e(offset=10 ** 6)]),
        "header before the file": made([e()], start=10),
        "names differ": made([e(local_name=b"b.txt")]),
        "names differ oddly": made([e(b"a'\n", local_name=b"b'\"\x00\xff\\\t\r")]),
        "patched": made([e(flags=0x20)]),
        "strong": made([e(flags=0x40)]),
        "encrypted": made([e(flags=1)]),
        "encrypted and another packing": made([e(flags=1, method=99)]),
        "other packing": made([e(method=99)]),
        "deflate64": made([e(method=9)]),
        "runs into the next": made([e(csize=len(TEXT) + 1), e(b"b")]),
        "runs into the list": made([e(csize=10 ** 6)]),
        "two at one place": made([e(data=b"one"), e(data=b"one", offset=0)]),
        "bad crc": made([e(crc=1)]),
        "bad crc deflated": made([e(crc=1, method=8)]),
        "bad crc bzip2": made([e(crc=1, method=12)]),
        "bad crc empty": made([e(data=b"", crc=1)]),
        "says less": made([e(size=10)]),
        "says less, checked for less": made([e(size=10, crc=zlib.crc32(TEXT[:10]))]),
        "says more": made([e(size=10 ** 6)]),
        "says less deflated": made([e(size=10, method=8, crc=zlib.crc32(TEXT[:10]))]),
        "says more bzip2": made([e(size=10 ** 6, method=12)]),
        "deflate that isn't": made([e(method=8, packed=b"\x07\xff\xff")]),
        "deflate cut": made([e(method=8, packed=deflated(TEXT)[:40])]),
        "deflate with more after": made([e(method=8, packed=deflated(TEXT) + b"more")]),
        "bzip2 that isn't": made([e(method=12, packed=b"BZh9 not at all")]),
        "bzip2 cut": made([e(method=12, packed=bz2.compress(TEXT)[:30])]),
        "bzip2 with more after": made([e(method=12, packed=bz2.compress(TEXT) + b"more")]),
        "dynamic huffman": made([e(data=zlib.decompress(DYNAMIC, -15), method=8, packed=DYNAMIC)]),
        "local extra": made([e(local_extra=struct.pack("<HHL", 0x5455, 4, 0)), e(b"b", method=8)]),
        "data descriptor": made([e(method=8, flags=8, descriptor=True), e(b"b", flags=8, descriptor=True)]),
        "zip64": made([e(), e(b"b", method=8)], zip64=True),
        "zip64 with bytes before": made([e()], before=b"stub" * 9, zip64=True),
        "zip64 sizes": made([e(size=0xFFFFFFFF, csize=0xFFFFFFFF, offset=0xFFFFFFFF,
                               extra=extra64(len(TEXT), len(TEXT), 0))]),
        "zip64 size missing": made([e(size=0xFFFFFFFF, extra=struct.pack("<HH", 1, 4) + bytes(4))]),
        "zip64 packed size missing": made([e(csize=0xFFFFFFFF, extra=struct.pack("<HH", 1, 0))]),
        "zip64 place missing": made([e(offset=0xFFFFFFFF, extra=struct.pack("<HH", 1, 0))]),
        "two disks": made([e()], locator=struct.pack("<4sLQL", b"PK\x06\x07", 0, 0, 2)),
        "on another disk": made([e()], locator=struct.pack("<4sLQL", b"PK\x06\x07", 1, 0, 1)),
    }
    for i, path in enumerate(PATHS):
        flags = 0 if path.isascii() else 0x800
        out[f"path {i}"] = made([e(path.encode(), flags=flags)])
    bases = [out[n] for n in ("one of each packing", "zip64", "folder", "names twice", "unicode path", "comment")]
    changed(out, "changed", bases, 500, random.Random(4))
    later = [out[n] for n in ("dynamic huffman", "local extra", "data descriptor")]
    changed(out, "changed more", later, 150, random.Random(5))
    return out


def changed(out, called, bases, n, rng):
    """Into out, n of the bases with a few bytes of each changed, and some cut short"""
    for i in range(n):
        data = bytearray(bases[i % len(bases)])
        for _ in range(rng.choice((1, 1, 1, 2, 3))):
            at = rng.randrange(len(data))
            data[at] = rng.choice((0, 1, 8, 12, 0x14, 0x40, 0xFF, data[at] ^ (1 << rng.randrange(8))))
        if rng.random() < 0.05:
            del data[rng.randrange(len(data)):]
        out[f"{called} {i}"] = bytes(data)


def refused(x):
    """[the type's name, str()] of what zipfile raised; zlib's own reason is left off"""
    words = "Error -3 while decompressing data" if isinstance(x, zlib.error) else str(x)
    return [type(x).__name__, words]


# the start of each sentence uploads.clean_path has
PATH_SENTENCES = {"A file needs a name": "NoName", "Not allowed in a file name": "Character",
                  "Only relative paths": "NotRelative", "A path can't go up": "GoesUp", "That path is too long": "TooLong"}


def answer(path, uploads):
    try:
        listed = uploads.zip_listing(path)
        if listed[1] > uploads.MAX_ZIP_LISTING or listed[0] > uploads.MAX_ZIP_ENTRIES:
            return {"open": ["", "ListsTooMuch"]}
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, NotImplementedError, UnicodeDecodeError, OSError) as x:
        return {"open": refused(x)}
    entries = []
    with zf:
        for i in zf.infolist():
            link = stat.S_ISLNK(i.external_attr >> 16)
            clean, why = None, {}
            try:
                clean = None if link else uploads.clean_path(i.filename)
            except uploads.UploadError as x:
                why = {"refused": next(kind for start, kind in PATH_SENTENCES.items() if str(x).startswith(start))}
            one = {"name": i.filename, "clean": clean, "size": i.file_size, "packed": i.compress_size,
                   "kind": "folder" if i.is_dir() else "link" if link else "file", **why}
            try:
                with zf.open(i) as f:
                    # (LZMA and what later Pythons open are not opened here: said as any other packing is)
                    if i.compress_type not in uploads.OPENED_PACKINGS:
                        raise NotImplementedError("That compression method is not supported")
                    got = f.read()
                one["data"] = [len(got), zlib.crc32(got)]
            except NotImplementedError as x:
                later = i.compress_type not in uploads.OPENED_PACKINGS and not i.flag_bits & 0x60
                one["error"] = ["NotImplementedError", "That compression method is not supported"] if later else refused(x)
            except RuntimeError as x:
                # (asked for by name, as the server's importers never ask for a file with a password)
                one["error"] = ["RuntimeError", f"File {i.filename!r} is encrypted, password required for extraction"]
            except Exception as x:
                if i.flag_bits & 0x1 == 0 and i.compress_type == zipfile.ZIP_LZMA:
                    x = NotImplementedError("That compression method is not supported")
                one["error"] = refused(x)
            entries.append(one)
    return {"entries": entries}


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import uploads
    out = []
    with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)   # (zipfile's, of the overlaps and empty names made here)
        at = os.path.join(folder, "a.zip")
        for name, data in cases().items():
            with open(at, "wb") as f:
                f.write(data)
            out.append("\t".join((json.dumps(name), data.hex(), json.dumps(answer(at, uploads)))))
        for path in FIXTURES:
            said = answer(os.path.join(ROOT, path), uploads)
            out.append("\t".join((json.dumps("fixture " + os.path.basename(path)), "@" + path, json.dumps(said))))
    return out
