#!/usr/bin/env python3
"""The demo fills every page (#1176, demo mode 5): demo/generate.py writes the demo profile's own parts in an export's
shapes (the journal with its photos, own medications, plan years, bills, family entries, an insurance plan with its
card photos, follow-ups, records requests), each one export.check_parts takes, with its last day today or tomorrow,
and the same bytes for the same --end.

  pip install -r requirements-dev.txt
  python3 tests/test_demo_data.py
"""
import atexit, hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-data-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"))
sys.path.insert(0, ROOT)

from server import export, journal_photos   # noqa: E402

GENERATOR = os.path.join(ROOT, "demo", "generate.py")


def generate(out, end):
    """The demo written by its generator into out (its watch summary into out/watch), as data.json gives it."""
    subprocess.run([sys.executable, "-I", GENERATOR, out, "--end", end, "--watch", os.path.join(out, "watch")],
                   check=True, stdout=subprocess.DEVNULL)
    with open(os.path.join(out, "data.json"), encoding="utf-8") as f:
        return json.load(f)


def tree_hashes(path):
    """{each file's path under path: its sha256}"""
    out = {}
    for root, _, files in os.walk(path):
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, path)] = hashlib.sha256(f.read()).hexdigest()
    return out


class Generator(unittest.TestCase):
    def test_every_part_is_filled(self):
        data = generate(os.path.join(TMP, "g1"), "2026-11-15")
        got = export.check_parts(data)
        for part in export.PARTS + ("insurance",):   # a part added to PARTS later fails here until the demo fills it
            self.assertTrue(got[part], part)
        self.assertEqual({b["kind"] for _, b in got["journal"]}, {"note", "symptom", "side_effect", "mood"})
        self.assertEqual(export.brings(data)["photos"], 2)
        self.assertEqual((len(got["costPlans"]), len(got["costBills"]), len(got["insurance"])), (2, 2, 1))
        self.assertEqual(sorted(b["status"] for _, b in got["requests"]), ["received", "waiting"])
        self.assertEqual(sorted(b["done"] for _, b in got["followups"]), [False, True])

    def test_photos_are_pictures_the_app_keeps(self):
        out = os.path.join(TMP, "g2"); data = generate(out, "2026-11-15")
        names = [p["file"] for e in data["journal"] for p in e.get("photos") or []] + \
                [x[s] for x in data["insurance"] for s in ("front", "back")]
        self.assertEqual(len(names), 4)
        for n in names:
            with open(os.path.join(out, n), "rb") as f:
                raw = f.read()
            self.assertEqual(journal_photos.strip(raw)[1], "png", n)
            self.assertLess(len(raw), 64 * 1024, n)

    def test_same_output_for_the_same_end(self):
        a, b = os.path.join(TMP, "g3a"), os.path.join(TMP, "g3b")
        generate(a, "2026-11-15"); generate(b, "2026-11-15")
        self.assertEqual(tree_hashes(a), tree_hashes(b))   # every file, PNGs and demo-profile.json included

    def test_parts_load_with_end_tomorrow(self):
        data = generate(os.path.join(TMP, "g4"), (date.today() + timedelta(days=1)).isoformat())
        export.check_parts(data)   # raises ValueError if any entry is refused


if __name__ == "__main__":
    unittest.main()
