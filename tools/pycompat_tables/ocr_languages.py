"""ocr_languages: what 0.4.2 makes of a language file an admin adds. Each line is a kind, what is given and what is said
of it, as JSON (bytes in hex):

  name     a file's name: [its language's code, null], or [null, the refusal]
  file     a file's bytes: "shape" (ocr._shape), "kept" (ocr._config_ok), and where it has the shape "clean", the bytes
           ocr._clean leaves
  refused  which refusal of ocr.import_language it is, and its words
  names    the languages offered, by code

Every file is made up here: none is a language Tesseract could use."""
import os, random, struct, sys, tempfile
from unittest import mock

from pycompat_tables._labs import ROOT, line

CRATE = "server"
DRAWN = 80

KEPT = ["preserve_interword_spaces 1", "tosp_old_to_method T", "tessedit_char_whitelist 0123456789", "tessedit_char_blacklist |",
        "tessedit_ocr_engine_mode 1", "pageseg_devanagari_split_strategy 1", "segment_nonalphabetic_script 1",
        "merge_fragments_in_matrix 0", "classify_enable_learning 0", "textord_heavy_nr 1", "language_model_ngram_on 1",
        "chop_enable 1", "wordrec_enable_assoc 1", "segsearch_max_pain_points 2", "edges_max_children_per_outline 40", "lstm_choice_mode 2"]
CUT = ["debug_file /data/made-up", "tessedit_write_params_to_file /data/made-up", "classify_debug_level 1", "textord_show_blobs 1",
       "chop_enable /tmp/x", "chop_enable a\\b", "chop_enable", "chop_enable ", "# a note", "chop 1", "chop_ 1", "Chop_enable 1",
       "chop_Enable 1", "chop_enable\x001", "chop_enable 1\x7f", "chop_enable 1\x012", "chop_enable a\tb", "tessedit_create_pdf 1",
       "tessedit_char_list a", "xchop_enable 1", "language_model 1", "lstm_path 1", "lstm_dir 1", "wordrec_output 1", "edges_print 1",
       "edges_display 1", "edges_save 1", "edges_dump 1", "textord_log 1", "textord_logical 1", "preserve_interword_spaces1 1", "chop_\u00e9 1"]


def shaped(parts, count=24, tail=b""):
    """A language file of {part: its bytes}"""
    at, starts, body = 4 + 8 * count, [-1] * count, b""
    for i in sorted(parts):
        starts[i], at, body = at, at + len(parts[i]), body + parts[i]
    return struct.pack("<i", count) + struct.pack(f"<{count}q", *starts) + body + tail


def table(starts, size, count=None):
    """A file of size bytes whose table says these starts, whatever they are"""
    head = struct.pack("<i", len(starts) if count is None else count) + struct.pack(f"<{len(starts)}q", *starts)
    return head + bytes(i % 251 for i in range(max(0, size - len(head))))


def with_config(config, **given):
    return shaped({0: config, 5: b"made up", 17: b"parts"}, **given)


def files():
    found = [b"", b"\x01\0\0\0", b"\x7fELF not a language" * 9, shaped({3: b"abc"}), shaped({0: b""}), shaped({0: b"", 4: b"x"})]
    first = 4 + 8 * 3
    # each place at its edges: in the table, at the file's end, before the last, the same as it, and below 0
    for starts in ([first, 30, 31], [first - 1, 30, 31], [30, 30, 30], [31, 30, 32], [-1, -1, -1], [-2, 30, 31], [-1, 30, 39], [-1, 30, 40],
                   [30, -1, -1], [-1, 31, 30], [30, -1, 29], [2 ** 63 - 1, -1, -1], [-2 ** 63, -1, -1]):
        found.append(table(starts, 40))
    for count in (-1, 0, 1, 2, 4, 63, 64, 65, 2 ** 31 - 1, -2 ** 31):
        found.append(table([30, 31, 32], 40, count))
    found += [table([4 + 8 * n + 1] + [-1] * (n - 1), 4 + 8 * n + 3) for n in (1, 2, 63, 64, 65)]
    found += [table([first, 30, 31], 40)[:n] for n in (3, 4, 11, 12, 27, 28, 32)]
    found += [table([-1, -1, 12], 13, 1), table([12], 13), table([12], 12), table([4], 11), table([12], 12 + 8)[:12]]
    found += [with_config(x) for x in (b"", b"\n", "\n".join(KEPT + CUT).encode() + b"\n", "\n".join(KEPT).encode() + b"\n",
                                       "\n".join(KEPT).encode(), b"chop_enable 1\r\nchop_enable 2\rchop_enable 3\n")]
    found += [with_config(x.encode() + b"\n") for x in KEPT + CUT]
    # what ends a line, what is a space, and what isn't UTF-8
    for c in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f", "\x85", "\xa0", "\u2028", "\u2029", "\u3000", "\u200b", "\ufeff"):
        found.append(with_config(f"chop_enable 1{c}chop_enable 2\nchop_enable{c}3\n".encode()))
    found += [with_config(b"chop_enable \xff\xc3\n"), with_config(b"chop_enable 1\n\xe2\x82"), with_config(b"\xffchop_enable 1\n"),
              with_config(b"  chop_enable   1 2  \n"), with_config(b"chop_enable 1\n", count=64), with_config(b"debug_file x\n", tail=b"more"),
              shaped({0: b"chop_enable 1\n"}), shaped({0: b"debug_file x\n"}), shaped({0: b"chop_enable 1"}, count=1),
              # bytes between the table and its first part
              table([40, 50, -1], 60), table([40, 40, 40], 60), table([-1, 50, 55], 60)]
    return found


def drawn(rng, n):
    """n files: settings drawn from both lists, then a byte of the table or the settings changed in some"""
    for _ in range(n):
        ends = rng.choice(("\n", "\r\n", "\r", "\x0c", "\u2028", " "))
        config = ends.join(rng.choice(KEPT + CUT) for _ in range(rng.randrange(5))) + rng.choice(("", "\n"))
        parts = {i: bytes(rng.randrange(256) for _ in range(rng.randrange(4))) for i in rng.sample(range(1, 24), rng.randrange(4))}
        raw = bytearray(shaped({0: config.encode(), **parts} if rng.random() < 0.8 else parts or {1: b"x"}, count=rng.choice((24, 24, 30)),
                               tail=b"\0" * rng.randrange(3)))
        for _ in range(rng.choice((0, 0, 1, 2))):
            raw[rng.choice((rng.randrange(len(raw)), rng.randrange(20), 4 + 8 * rng.randrange(24)))] = rng.randrange(256)
        if rng.random() < 0.1:
            del raw[rng.randrange(len(raw)):]
        yield bytes(raw)


def names():
    found = ["deu.traineddata", "chi_sim.traineddata", "eng.traineddata", "osd.traineddata", "Deu.traineddata", "de.traineddata", "deu.txt",
             "deu", "", "deu-x.traineddata", "deu.traineddata\n", "\ndeu.traineddata", "deu.Traineddata", "deu_traineddata", "d\u00e9u.traineddata",
             "../deu.traineddata", "deu.traineddata.traineddata", "___.traineddata", "de1.traineddata", ".traineddata", "deu .traineddata",
             "deu\0.traineddata", "\u0434\u0435\u0443.traineddata"]
    return found + ["a" * n + ".traineddata" for n in (2, 3, 16, 17)]


def about(ocr, data, path):
    with open(path, "wb") as f:
        f.write(data)
    said = {"shape": ocr._shape(path), "kept": ocr._config_ok(path)}
    if said["shape"]:
        ocr._clean(path)
        with open(path, "rb") as f:
            said["clean"] = f.read().hex()
    return said


def file_lines(all_of_them):
    ocr = server()
    with tempfile.TemporaryDirectory() as folder:
        for data in dict.fromkeys(all_of_them):
            yield line("file", data.hex(), about(ocr, data, os.path.join(folder, "made-up")))


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import ocr
    return ocr


def refusal(ocr, what):
    try:
        return [what(), None]
    except ocr.LanguageError as e:
        return [None, str(e)]


def refusals(ocr):
    def unusable(*_, **__):
        raise ocr._Unreadable()

    good = with_config(b"")
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(ocr, "LANG_DIR", folder), \
            mock.patch.object(ocr, "available", lambda: False):
        add = lambda data: refusal(ocr, lambda: ocr.import_language("deu.traineddata", data))[1]   # noqa: E731
        yield line("refused", "too big", add(b"\0" * (ocr.MAX_LANG_BYTES + 1)))
        yield line("refused", "not one", add(b"made up"))
        yield line("refused", "no tesseract", add(good))
        with mock.patch.object(ocr, "available", lambda: True), mock.patch.object(ocr, "_tesseract", unusable):
            yield line("refused", "unusable", add(good))


def lines():
    ocr = server()
    for name in names():
        yield line("name", name, refusal(ocr, lambda: ocr.code_of(name)))
    yield from file_lines(files() + list(drawn(random.Random(1178), DRAWN)))
    yield from refusals(ocr)
    yield line("names", None, sorted(ocr.NAMES.items()))
