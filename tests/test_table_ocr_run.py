"""The table ocr_run (tools/pycompat_tables/ocr_run.py), which holds the command line and the environment the Rust server
gives Tesseract to 0.4.2's. It is checked on its own, against values written down here, and it must be byte for byte what
the tool writes.

  python3 tests/test_table_ocr_run.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "ocr_run.tsv")


class OcrRun(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("ocr_run")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("ocr_run"),
                            "run python3 tools/pycompat_data.py ocr_run and commit what it writes")

    def test_every_run_writes_no_file_and_is_told_nothing_of_ours(self):
        with open(TABLE, encoding="ascii") as f:
            found = [[json.loads(cell) for cell in line.rstrip("\n").split("\t")[1:]] for line in f]
        self.assertEqual(len(found), 37)
        for asked, said in found:
            args = said["args"]
            self.assertEqual(args[:5], ["TESSERACT", "stdin", "stdout", "--tessdata-dir", "FOLDER"])
            self.assertEqual(args[5:11], ["-l", "+".join(asked["codes"]), "-c", "debug_file=/dev/null", "-c", "tessedit_write_params_to_file="])
            self.assertEqual("tessedit_create_tsv=1" in args, asked["tsv"])
            self.assertEqual("--dpi" in args, bool(asked["dpi"]))
            self.assertEqual(any(a.startswith("tessedit_page_number=") for a in args), asked["page"] is not None)
            self.assertEqual(said["env"], {"LC_ALL": "C", "OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/bin"})


if __name__ == "__main__":
    unittest.main()
