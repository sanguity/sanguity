"""The recordings kept in the repository (tests/fixtures/recorded/, made in the published image of 0.4.2): the README
and recorder.yml name one image, the README names each recording's code, every case and layer the recorder knows of is
there and none failed, no file is over 1 MB, and the large uploads left out are made again from their cases.

  python3 tests/test_recorder_recorded.py
"""
import json, os, re, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
RECORDED = os.path.join(FIXTURES, "recorded")
sys.path[:0] = [os.path.join(ROOT, "tools", "recorder"), os.path.join(ROOT, "tools")]
import compare, importer, record   # noqa: E402

LIMIT = 1024 ** 2
SETS = ("server", "phone", "importer-csv")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def known(name):
    """{case: its layers} as the recorder of that recording would write them today."""
    if name == "server":
        folder = os.path.join(record.HERE, "layers")   # as record.main names them; a layer imports the server
        layers = {n[:-3] for n in os.listdir(folder) if n.endswith(".py") and n[0] != "_"}
        return {c.id: layers | {"case"} for c in record.all_cases(FIXTURES)}
    if name == "phone":
        phone = next(m for m in record.found("cases") if m.__name__ == "recorder_cases_phone")
        return {case[0]: {"rows", "requests", "end", "case"} for case in phone.phone_cases()}
    return {c.id: {"request", "answer", "case"} for c in importer.cases_of("csv").cases()}


class Recorded(unittest.TestCase):
    def test_one_image_and_its_code_are_named(self):
        readme = read("tests", "fixtures", "recorded", "README.md")
        image = re.search(r"(?m)^ +IMAGE: (\S+)", read(".github", "workflows", "recorder.yml"))[1]
        self.assertEqual(set(re.findall(r"ghcr\.io/\S+@sha256:[0-9a-f]{64}", readme)), {image})
        codes = {json.loads(read("tests", "fixtures", "recorded", name, "made.json"))["code"]["digest"]
                 for name in SETS}
        self.assertEqual(len(codes), 1, codes)
        self.assertIn(codes.pop(), readme)

    def test_every_case_and_layer_is_there_and_none_failed(self):
        for name in SETS:
            with self.subTest(name):
                # _read refuses an unfinished recording, and a file that made.json doesn't name
                named, held = compare._read(os.path.join(RECORDED, name), "A")
                here = {case: set(layers) for case, layers in held.items()}
                self.assertEqual(sorted(named), sorted(known(name)))
                self.assertEqual(sorted(here), sorted(named))
                for case, layers in known(name).items():
                    self.assertEqual((named[case], here[case]), (layers, layers), case)
                self.assertEqual(compare._failed_cases(sorted(named), (held, held)), {})

    def test_no_file_is_over_a_megabyte(self):
        found = [(os.path.getsize(os.path.join(folder, n)), n) for folder, _, names in os.walk(RECORDED) for n in names]
        self.assertTrue(found)
        self.assertEqual([f for f in found if f[0] > LIMIT], [])

    def test_the_uploads_left_out_are_made_again_from_their_cases(self):
        module = importer.cases_of("csv")
        cases = module.cases()
        for case in cases:
            with open(os.path.join(RECORDED, "importer-csv", case.id, "request.json"), encoding="ascii") as f:
                self.assertEqual(json.load(f)["files"], list(case.files), case.id)
        case = next(c for c in cases if c.id == "csv/big/blank_lines")
        with tempfile.TemporaryDirectory() as tmp:
            (path,) = importer.materialise(case.files, tmp, FIXTURES, module.Fixture).values()
            self.assertGreater(os.path.getsize(path), LIMIT)


if __name__ == "__main__":
    unittest.main()
