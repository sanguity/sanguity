"""The reference recorder's canonical form (tools/recorder/canon.py; its rules are tools/recorder/README.md, which a
second writer works from): nothing that differs may be written the same, and the same thing is always written the same."""
import io, os, subprocess, sys, unittest, warnings, zipfile, zlib
from decimal import Decimal as StdDecimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
sys.path.insert(0, RECORDER)
sys.path.insert(0, ROOT)
import canon
from server import pdfdoc
from server.importers.common import Check, NotRead
from server.importers.fhir import Decimal


def written(value):
    return canon.dumps(value).removesuffix("\n")


def pdf_of(stream, level=9, size="612 792"):
    """A one-page PDF drawing `stream`, its content packed at `level` (None: not packed)."""
    data, packed = (stream, b"") if level is None else (zlib.compress(stream, level), b" /Filter /FlateDecode")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s] /Contents 4 0 R >>" % size.encode(),
            b"<< /Length %d%s >>\nstream\n" % (len(data), packed) + data + b"\nendstream"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 5\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def built(objs, trailer=""):
    """A PDF of objects 1, 2, … as given (object 1 the catalogue); `trailer` adds to the trailer."""
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref, size = len(out), len(objs) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R %s>>\nstartxref\n%d\n%%%%EOF\n" % (size, trailer.encode(), xref)
    return bytes(out)


def stream_of(entries, data, level=None):
    if level is not None:
        data, entries = zlib.compress(data, level), entries + " /Filter /FlateDecode"
    return b"<< %s /Length %d >>\nstream\n" % (entries.encode(), len(data)) + data + b"\nendstream"


def rich(pixels=bytes(range(12)) * 9, uri="https://example.org/a", title="Summary", level=9, draw=b"q /Im0 Do Q",
         xobject="/Subtype /Image /Width 6 /Height 6 /ColorSpace /DeviceRGB /BitsPerComponent 8", packed=None,
         author="Ann", language="en", date="D:20260101", number="(1)", dest="/Dest [3 0 R /Fit]", producer="Sanguity",
         font="/Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding"):
    """A page turned a quarter, drawing one XObject in one font, with two links; a title, author, language and the
    dates and ids that aren't recorded."""
    info = "<< /Title (%s) /Author (%s) /CreationDate (%s) /ModDate (%s) /Creator (%s) %s>>" % (
        title, author, date, date, date, "" if producer is None else "/Producer (%s) " % producer)
    return built([
        b"<< /Type /Catalog /Pages 2 0 R /Lang (%s) >>" % language.encode(),
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 /Rotate 90 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Annots [7 0 R 8 0 R] "
        b"/Resources << /Font << /F1 6 0 R >> /XObject << /Im0 5 0 R >> >> >>",
        stream_of("", draw, level),
        stream_of("/Type /XObject " + xobject, pixels, level if packed is None else packed),
        b"<< /Type /Font %s >>" % font.encode(),
        b"<< /Type /Annot /Subtype /Link /Rect [10 20 30.5 40] /A << /S /URI /URI (%s) >> >>" % uri.encode(),
        b"<< /Type /Annot /Subtype /Link /Rect [0 0 1 1] %s >>" % dest.encode(),
        info.encode()], "/Info 9 0 R /ID [%s %s] " % (number, number))


def zip_of(entries, level=6, method=zipfile.ZIP_DEFLATED):
    sink = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(sink, "w", method, compresslevel=level) as zf:
        warnings.simplefilter("ignore")   # a name twice
        for name, data in entries:
            zf.writestr(zipfile.ZipInfo(name), data, compress_type=method, compresslevel=level)
    return sink.getvalue()


def entry(name, content):
    """An entry of zip_of's, as canon.zipped writes it."""
    return [name, content, "0600", "1980-01-01T00:00:00"]


TEXT = b"BT /F1 10 Tf 40.00 700.00 Td (Haemoglobin 13.5) Tj ET\n" * 40


class Numbers(unittest.TestCase):
    def test_each_number_as_repr_gives_it(self):
        for value, text in ((5, "5"), (5.0, "5.0"), (-0.0, "-0.0"), (0.0, "0.0"), (0.1 + 0.2, "0.30000000000000004"),
                            (1e16, "1e+16"), (1e15, "1000000000000000.0"), (1e-7, "1e-07"), (0.0001, "0.0001"),
                            (0.00001, "1e-05"), (2 ** 64 + 1, "18446744073709551617"), (-(2 ** 70), "-1180591620717411303424")):
            self.assertEqual(written(value), text)

    def test_more_digits_than_python_writes_names_the_path(self):
        self.assertEqual(written(10 ** 4300 - 1), "9" * 4300)
        for value in ({"a": [10 ** 4300]}, {"a": [{10 ** 4300: 1}]}):
            with self.assertRaisesRegex(ValueError, r"^a\[0\].*4,300 digits"):
                canon.dumps(value)

    def test_not_finite(self):
        for value, name in ((float("nan"), "nan"), (float("inf"), "inf"), (float("-inf"), "-inf")):
            self.assertEqual(written(value), '{\n "~float": "%s"\n}' % name)

    def test_true_is_not_one(self):
        self.assertEqual([written(v) for v in (True, False, None, 1)], ["true", "false", "null", "1"])

    def test_a_fhir_decimal_keeps_its_text(self):
        self.assertEqual(written(Decimal("2.0")), '{\n "~decimal": "2.0"\n}')
        self.assertEqual(written(Decimal("2.00")), '{\n "~decimal": "2.00"\n}')
        self.assertNotEqual(written(Decimal("2.0")), written(2.0))

    def test_the_standard_librarys_decimal_is_not_one(self):
        with self.assertRaisesRegex(TypeError, r"a: a Decimal"):
            canon.dumps({"a": StdDecimal("2.0")})


class Text(unittest.TestCase):
    def test_ascii_only_and_the_escapes(self):
        self.assertEqual(written('a"\\/\b\f\n\r\t\x00\x7f é\U0001f600'),
                         r'"a\"\\/\b\f\n\r\t\u0000\u007f \u00e9\ud83d\ude00"')

    def test_composed_and_decomposed_differ(self):
        self.assertEqual(written("\u00e9"), r'"\u00e9"')
        self.assertEqual(written("e\u0301"), r'"e\u0301"')

    def test_a_lone_surrogate_is_written_and_read_back(self):
        for s, text in (("a\ud800b", r'"a\ud800b"'), ("\udcff", r'"\udcff"'), ("\udc00\ud800", r'"\udc00\ud800"')):
            self.assertEqual(written(s), text)
            self.assertEqual(canon.loads(canon.dumps(s)), s)
            self.assertEqual(canon.dumps(canon.loads(canon.dumps({s: s}))), canon.dumps({s: s}))

    def test_two_surrogates_that_would_read_as_one_character_raise(self):
        for value in ({"a": ["\ud83d\ude00"]}, {"a": [{"\ud83d\ude00": 1}]}):
            with self.assertRaisesRegex(ValueError, r"a\[0\]"):
                canon.dumps(value)


class Containers(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(canon.dumps({"b": [1, []], "a": {}}), '{\n "b": [\n  1,\n  []\n ],\n "a": {}\n}\n')

    def test_key_order_is_kept(self):
        self.assertEqual(written({"b": 1, "a": 2}), '{\n "b": 1,\n "a": 2\n}')
        self.assertNotEqual(written({"b": 1, "a": 2}), written({"a": 2, "b": 1}))

    def test_a_tuple_is_a_list(self):
        self.assertEqual(written((1, (2,))), written([1, [2]]))

    def test_bytes(self):
        self.assertEqual(written(b"abc"), '{\n "~bytes": [\n  3,\n  '
                         '"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"\n ]\n}')
        self.assertEqual(written(bytearray(b"abc")), written(b"abc"))

    def test_a_set_is_sorted_by_each_elements_text(self):
        self.assertEqual(written({10, 9}), '{\n "~set": [\n  10,\n  9\n ]\n}')
        self.assertEqual(written(frozenset()), '{\n "~set": []\n}')

    def test_a_set_is_sorted_by_the_written_text_not_pythons(self):
        self.assertEqual(written({"z", "\u00e9"}), '{\n "~set": [\n  "\\u00e9",\n  "z"\n ]\n}')

    def test_sets_inside_sets(self):
        self.assertEqual(written([frozenset({frozenset({1})})]),
                         '[\n {\n  "~set": [\n   {\n    "~set": [\n     1\n    ]\n   }\n  ]\n }\n]')
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import canon\n"
                "v = frozenset()\n"
                "for _ in range(60): v = frozenset({v})\n"
                "canon.dumps(v)")
        subprocess.run([sys.executable, "-c", code, RECORDER], check=True, timeout=30)   # once an item, not twice a level

    def test_a_subclass_is_not_taken_for_what_it_extends(self):
        for base, value in ((str, "x"), (int, 1), (float, 1.5), (dict, {}), (list, []), (tuple, ())):
            other = type("Other", (base,), {})(value)
            with self.assertRaisesRegex(TypeError, r"^a\[0\]: a Other"):
                canon.dumps({"a": [other]})
        with self.assertRaisesRegex(TypeError, r"^a: a Check as a key"):
            canon.dumps({"a": {Check("x"): 1}})
        looks_alike = type("Decimal", (float,), {"text": "2.0"})(2)
        with self.assertRaises(TypeError):
            canon.dumps(looks_alike)

    def test_an_importers_warnings_keep_what_they_carry(self):
        self.assertEqual(written(Check("Dates")), '{\n "~check": "Dates"\n}')
        self.assertEqual(written(NotRead("No columns", "a.csv", True)),
                         '{\n "~notread": [\n  "No columns",\n  "a.csv",\n  true\n ]\n}')
        self.assertNotEqual(written(Check("x")), written("x"))
        self.assertNotEqual(written(NotRead("x", "a")), written(NotRead("x", "b")))

    def test_a_set_in_two_hash_seeds_is_the_same(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import canon; "
                "words = {'w%d' % i for i in range(40)}; print(list(words)); "
                "sys.stdout.write(canon.dumps({'s': words, 't': {('a', frozenset(words))}}))")
        out = [subprocess.run([sys.executable, "-c", code, RECORDER], env={**os.environ, "PYTHONHASHSEED": seed},
                              capture_output=True, check=True, text=True).stdout.split("\n", 1) for seed in ("1", "2")]
        self.assertNotEqual(out[0][0], out[1][0], "the seeds give two orders")
        self.assertEqual(out[0][1], out[1][1])

    def test_a_mark_in_the_data_is_not_taken_for_one(self):
        self.assertEqual(written({"~float": 1}), '{\n "~~float": 1\n}')
        self.assertEqual(written({"~~x": 1, "x~": 2}), '{\n "~~~x": 1,\n "x~": 2\n}')
        self.assertNotEqual(written({"~float": "nan"}), written(float("nan")))

    def test_keys_that_are_not_text(self):
        self.assertEqual(written({1: 0, 2.5: 0, False: 0, None: 0}),
                         '{\n "1": 0,\n "2.5": 0,\n "false": 0,\n "null": 0\n}')
        self.assertEqual(written({Decimal("2.0"): 0}), '{\n "2.0": 0\n}')

    def test_two_keys_written_the_same_raise(self):
        for value in ({1: "a", "1": "b"}, {None: 1, "null": 2}):
            with self.assertRaisesRegex(ValueError, r"a\.b"):
                canon.dumps({"a": {"b": value}})

    def test_another_type_names_the_path(self):
        import datetime
        with self.assertRaisesRegex(TypeError, r"^a\.b\[2\]: a datetime"):
            canon.dumps({"a": {"b": [1, 2, datetime.datetime(2026, 1, 1)]}})
        with self.assertRaisesRegex(TypeError, r"^value: a object"):
            canon.dumps(object())
        with self.assertRaisesRegex(TypeError, r"^a: a tuple as a key"):
            canon.dumps({"a": {(1, 2): 3}})


class ReadBack(unittest.TestCase):
    def test_written_again_it_is_the_same_text(self):
        value = {"~float": [5, 5.0, -0.0, 1e16, 1e-7, 2 ** 70, float("nan"), Decimal("2.0"), b"x", {3, 1}],
                 "é": [None, True, {}, [], "\ud800", ["k", 1]], "pairs": [["a", 1]]}
        text = canon.dumps(value)
        self.assertEqual(canon.dumps(canon.loads(text)), text)

    def test_numbers_and_objects_as_written(self):
        got = canon.loads('{"b": 5.00, "a": [5, []], "b": {}}')
        self.assertIsInstance(got, canon.Obj)
        self.assertEqual([k for k, _ in got], ["b", "a", "b"])
        self.assertEqual(got[0][1], canon.Num("5.00"))
        self.assertNotEqual(got[0][1], canon.Num("5.0"))
        self.assertNotIsInstance(got[1][1], canon.Obj)

    def test_an_empty_object_is_not_an_empty_array(self):
        for one, other in (("{}", "[]"), ('[{}]', '[[]]'), ('{"a": {}}', '{"a": []}'), ('{"a": 1}', '[["a", 1]]')):
            self.assertNotEqual(canon.loads(one), canon.loads(other))
            self.assertFalse(canon.loads(one) == canon.loads(other))
            self.assertFalse(canon.loads(other) == canon.loads(one))
            self.assertEqual(canon.loads(one), canon.loads(one))

    def test_a_constant_that_is_not_json_is_refused(self):
        with self.assertRaises(ValueError):
            canon.loads("[NaN]")


class Pdf(unittest.TestCase):
    def test_two_packings_are_the_same_and_a_moved_word_differs(self):
        fast, small = pdf_of(TEXT, 0), pdf_of(TEXT, 9)
        self.assertNotEqual(fast, small)
        self.assertEqual(canon.pdf(fast), canon.pdf(small))
        self.assertNotEqual(canon.pdf(fast), canon.pdf(pdf_of(TEXT.replace(b"40.00 700.00", b"40.00 699.00", 1), 9)))
        self.assertEqual(canon.pdf(small), {"pages": [{"size": [0, 0, 612, 792], "rotate": 0, "content": [TEXT.decode("latin-1")],
                                                    "fonts": {}, "images": {}, "links": []}]})

    def test_a_size_keeps_whole_and_fraction_apart(self):
        self.assertEqual(written(canon.pdf(pdf_of(TEXT, size="595.28 792.0"))["pages"][0]["size"]),
                         "[\n 0,\n 0,\n 595.28,\n 792.0\n]")

    def test_the_servers_own(self):
        doc = pdfdoc.Document("Summary")
        for word in ("one", "two"):
            doc.page().text(40, 700, word)
        pages = canon.pdf(doc.output())["pages"]
        self.assertEqual(len(pages), 2)
        self.assertIn("(two) Tj", pages[1]["content"][0])
        canon.dumps(pages)


class PdfAll(unittest.TestCase):
    """Everything of a PDF that shows: a rule that left one of these out would call two files the same."""

    def test_the_whole_form(self):
        self.assertEqual(canon.pdf(rich()), {
            "title": "Summary", "author": "Ann", "producer": "Sanguity", "language": "en",
            "pages": [{"size": [0, 0, 612, 792], "rotate": 90, "content": ["q /Im0 Do Q"],
                       "fonts": {"/F1": {"subtype": "/Type1", "baseFont": "/Helvetica", "encoding": "/WinAnsiEncoding"}},
                       "images": {"/Im0": {"width": 6, "height": 6, "bits": 8, "colorSpace": "/DeviceRGB",
                                           "data": bytes(range(12)) * 9}},
                       "links": [{"box": [10, 20, 30.5, 40], "target": {"/A": {"/S": "/URI", "/URI": "https://example.org/a"}}},
                                 {"box": [0, 0, 1, 1], "target": {"/Dest": [{"page": 0}, "/Fit"]}}]}]})

    def test_packed_twice_is_the_same_and_dates_and_ids_are_not_recorded(self):
        self.assertNotEqual(rich(level=1), rich(level=9))
        self.assertEqual(canon.dumps(canon.pdf(rich(level=1))), canon.dumps(canon.pdf(rich(level=9))))
        self.assertEqual(canon.pdf(rich()), canon.pdf(rich(date="D:20270101", number="(2)")))

    def test_each_thing_that_differs_alone_shows(self):
        base = canon.dumps(canon.pdf(rich()))
        for name, other in (("photo", rich(pixels=bytes(range(1, 13)) * 9)), ("link's target", rich(uri="https://example.org/b")),
                            ("title", rich(title="Another")), ("author", rich(author="Bo")), ("language", rich(language="nl")),
                            ("destination", rich(dest="/Dest [3 0 R /XYZ 0 0 0]")),
                            ("producer", rich(producer="Other")), ("no producer", rich(producer=None)),
                            ("encoding", rich(font="/Subtype /Type1 /BaseFont /Helvetica")),
                            ("font's kind", rich(font="/Subtype /TrueType /BaseFont /Helvetica /Encoding /WinAnsiEncoding")),
                            ("a name for a string", rich(dest="/Dest /ab")),
                            ):
            self.assertNotEqual(canon.dumps(canon.pdf(other)), base, name)

    def test_the_servers_photos(self):
        def jpeg(last):
            return b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x02\x00\x03\x01\x01\x11\x00\xff\xd9" + last
        one, two = (canon.pdf(pdfdoc.from_jpegs([(jpeg(x), 90)])) for x in (b"1", b"2"))
        self.assertNotEqual(one, two)
        self.assertEqual(one["pages"][0]["rotate"], 90)
        self.assertEqual(one["pages"][0]["images"]["/Im0"],
                         {"width": 3, "height": 2, "bits": 8, "colorSpace": "/DeviceGray", "data": jpeg(b"1")})
        self.assertNotIn("title", one)

    def test_a_jpeg_packed_again_is_the_jpeg(self):
        xobject = "/Subtype /Image /Width 6 /Height 6 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter [/FlateDecode /DCTDecode]"
        data = b"\xff\xd8\xff not unpacked further"
        one = built([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                     b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents 4 0 R /Resources << /XObject << /I 5 0 R >> >> >>",
                     stream_of("", b"/I Do"), stream_of("/Type /XObject " + xobject, zlib.compress(data))])
        self.assertEqual(canon.pdf(one)["pages"][0]["images"]["/I"]["data"], data)

    def test_a_soft_mask_shows(self):
        def masked(alpha):
            return canon.pdf(built([
                b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents 4 0 R /Resources << /XObject << /I 5 0 R >> >> >>",
                stream_of("", b"/I Do"),
                stream_of("/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /SMask 6 0 R", b"a"),
                stream_of("/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8", alpha)]))
        self.assertNotEqual(masked(b"a"), masked(b"b"))

    def test_the_servers_fonts_and_producer(self):
        def card(author):
            doc = pdfdoc.Document("Card", author=author)
            doc.page().text(40, 700, "caf\u00e9")
            return canon.pdf(doc.output())
        self.assertEqual(card("Sanguity")["producer"], "Sanguity")
        self.assertNotIn("producer", card(None))
        self.assertEqual(card(None)["pages"][0]["fonts"]["/F2"],
                         {"subtype": "/Type1", "baseFont": "/Helvetica-Bold", "encoding": "/WinAnsiEncoding"})

    def test_a_name_and_a_string_read_differently(self):
        def dest(value):
            return canon.pdf(rich(dest="/Dest " + value))["pages"][0]["links"][1]["target"]["/Dest"]
        got = [dest(v) for v in ("/ab", "(ab)", "(/ab)", "(\\\\/ab)")]
        self.assertEqual(got, ["/ab", "ab", "\\/ab", "\\\\/ab"])

    def test_bits_and_decode_and_masks_are_the_files(self):
        def image(entries):
            xobject = "/Subtype /Image /Width 1 /Height 1 " + entries
            return canon.pdf(rich(xobject=xobject, pixels=b"a"))["pages"][0]["images"]["/Im0"]
        self.assertEqual(image("/ColorSpace /DeviceGray /BitsPerComponent 1")["bits"], 1)
        self.assertEqual(image("/ColorSpace /DeviceGray /BitsPerComponent 8 /Decode [1 0]")["decode"], [1, 0])
        self.assertIs(image("/ImageMask true /BitsPerComponent 1")["imageMask"], True)
        self.assertEqual(image("/ColorSpace /DeviceGray /BitsPerComponent 8 /Mask [0 1]")["mask"], [0, 1])

    def test_every_content_stream_in_order(self):
        one = built([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                     b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents [4 0 R 5 0 R] >>",
                     stream_of("", b"q"), stream_of("", b"Q")])
        self.assertEqual(canon.pdf(one)["pages"][0]["content"], ["q", "Q"])

    def test_a_reference_to_a_page_says_which(self):
        one = built([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
                     b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Annots [5 0 R] >>",
                     b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] >>",
                     b"<< /Type /Annot /Subtype /Link /Rect [0 0 1 1] /Dest [4 0 R /Fit] >>"])
        self.assertEqual(canon.pdf(one)["pages"][0]["links"][0]["target"], {"/Dest": [{"page": 1}, "/Fit"]})

    def test_what_the_form_does_not_cover_stops_it(self):
        for other in (rich(xobject="/Subtype /Form /BBox [0 0 1 1]"), rich(draw=b"/Gone Do"),
                      rich(xobject="/Subtype /Image /Width 6 /Height 6 /BitsPerComponent 1 /ImageMask true /Filter /CCITTFaxDecode",
                           level=None)):
            with self.assertRaises(ValueError):
                canon.pdf(other)


class Zipped(unittest.TestCase):
    def test_each_entry_has_its_permissions_and_date(self):
        def one(mode=0o600, date=(2026, 11, 15, 12, 0, 2), **kw):
            sink = io.BytesIO()
            with zipfile.ZipFile(sink, "w") as zf:
                info = zipfile.ZipInfo("documents/1/a.txt", date)
                info.external_attr = mode << 16
                zf.writestr(info, b"x")
            return canon.zipped(sink.getvalue(), **kw)["entries"][0]
        self.assertEqual(one(), ["documents/1/a.txt", "x", "0600", "2026-11-15T12:00:02"])
        self.assertEqual(one(as_given=lambda name: True), ["documents/1/a.txt", b"x", "0600", "2026-11-15T12:00:02"])
        self.assertEqual(one(mode=0o100644)[2], "100644")
        self.assertNotEqual(one(), one(mode=0o644))
        self.assertNotEqual(one(), one(date=(2026, 11, 15, 12, 0, 4)))
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(zipfile.ZipInfo("t", (2026, 1, 2, 3, 4, 6)), b"t", compress_type=zipfile.ZIP_DEFLATED)
        [[_, content, _, _]] = canon.zipped(zip_of([("in.zip", inner.getvalue())]))["entries"]
        self.assertEqual(content["zip"]["entries"][0][3], "2026-01-02T03:04:06")

    def test_entries_in_order_text_and_bytes(self):
        data = zip_of([("b.txt", "é\r\n".encode()), ("a.bin", b"\xff\x00"), ("b.txt", b"again")])
        self.assertEqual(canon.zipped(data), {"entries": [entry("b.txt", "é\r\n"), entry("a.bin", b"\xff\x00"),
                                                          entry("b.txt", "again")]})

    def test_a_byte_order_mark_stays(self):
        self.assertEqual(canon.zipped(zip_of([("t.csv", b"\xef\xbb\xbfa")]))["entries"], [entry("t.csv", "\ufeffa")])

    def test_two_packings_are_the_same(self):
        entries = [("t.csv", TEXT)]
        self.assertNotEqual(zip_of(entries, 1), zip_of(entries, 9))
        self.assertEqual(canon.zipped(zip_of(entries, 1)), canon.zipped(zip_of(entries, 9)))

    def test_a_packed_pdf_or_zip_inside_is_taken_apart(self):
        def outer(level):
            return canon.zipped(zip_of([("summary.pdf", pdf_of(TEXT, level)), ("in.zip", zip_of([("t", TEXT)], level or 1))],
                                       method=zipfile.ZIP_STORED))
        self.assertEqual(outer(1), outer(9))
        self.assertEqual(outer(9)["entries"], [entry("summary.pdf", {"pdf": canon.pdf(pdf_of(TEXT))}),
                                               entry("in.zip", {"zip": {"entries": [entry("t", TEXT.decode())]}})])

    def test_a_file_the_user_gave_is_its_bytes(self):
        fast, small = pdf_of(TEXT, 1), pdf_of(TEXT, 9)
        def got(data, **kw):
            return canon.zipped(zip_of([("documents/1/a.pdf", data), ("uploads/1/t.txt", b"text"), ("summary.pdf", data)]), **kw)
        mine = lambda name: name.startswith(("documents/", "uploads/"))
        self.assertEqual(got(fast, as_given=mine)["entries"],
                         [entry("documents/1/a.pdf", fast), entry("uploads/1/t.txt", b"text"),
                          entry("summary.pdf", {"pdf": canon.pdf(fast)})])
        self.assertNotEqual(got(fast, as_given=mine), got(small, as_given=mine))
        self.assertEqual(got(fast), got(small))

    def test_one_with_nothing_packed_keeps_its_bytes(self):
        plain = pdf_of(b"\xff", None)   # (not UTF-8, so it isn't text)
        stored = zip_of([("t", b"\xff")], method=zipfile.ZIP_STORED)
        broken = b"%PDF-1.4 /FlateDecode \xff"
        got = canon.zipped(zip_of([("p", plain), ("z", stored), ("x", broken)]))
        self.assertEqual(got["entries"], [entry("p", plain), entry("z", stored), entry("x", broken)])


class Refusals(unittest.TestCase):
    def test_a_refusal_is_a_mark_of_its_own(self):
        self.assertEqual(written(canon.Refused("ValueError", "No columns")),
                         '{\n "~refused": [\n  "ValueError",\n  "No columns"\n ]\n}')
        self.assertNotEqual(written(canon.Refused("ValueError", "x")), written(canon.Refused("KeyError", "x")))
        self.assertNotEqual(written(canon.Refused("ValueError", "x")), written({"~refused": ["ValueError", "x"]}))


if __name__ == "__main__":
    unittest.main()
