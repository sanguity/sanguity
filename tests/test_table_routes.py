"""The table routes (tools/pycompat_tables/routes.py), which holds the Rust server's table of routes to the Python
server's. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_routes.py
"""
import os, sys, unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "routes.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.startswith(kind + "\t")]


class Routes(unittest.TestCase):
    def test_every_route_by_what_it_asks(self):
        self.assertEqual(len(rows("r")), 337)
        self.assertEqual(Counter(r[2] for r in rows("r")),
                         {"none": 13, "any": 5, "settled": 14, "user": 229, "admin": 76})
        self.assertEqual(Counter(r[5] for r in rows("r")), {"allow": 49, "preview": 7, "read_only": 26, "hidden": 255})

    def test_a_few_written_by_hand(self):
        written = {(r[0], r[1]): r[2:] for r in rows("r")}
        self.assertEqual(written[("GET", "/api/profiles/{pid}/calendar.ics")],
                         ["none", "-", "-", "hidden", "allow", "allow", "none", "1", "0"])
        self.assertEqual(written[("POST", "/api/share/view")],
                         ["none", "-", "-", "hidden", "read_only", "allow", "file:1024", "0", "0"])
        self.assertEqual(written[("DELETE", "/api/profiles/{pid}")],
                         ["user", "owner", "delete a profile", "hidden", "read_only", "hidden", "json", "0", "0"])
        self.assertEqual(written[("PUT", "/api/profiles/{pid}/uploads/{upload_id}/files")][-3], "file:4294967296")
        found = {(m, path): route for m, path, route in rows("f")}
        self.assertEqual(found[("HEAD", "/api/profiles/7/calendar.ics")], "/api/profiles/{pid}/calendar.ics")
        self.assertEqual(found[("HEAD", "/api/me")], "-")

    def test_the_routes_of_connected_sources(self):
        connected = {r[1] for r in rows("r") if r[-1] == "1"}
        self.assertEqual(sum(r[-1] == "1" for r in rows("r")), 19)   # 15 of connections and 4 of the directory
        self.assertTrue(all("connect" in path or "directory" in path for path in connected), connected)

    def test_the_query_parameters(self):
        self.assertEqual(len({(r[0], r[1]) for r in rows("q")}), 27)
        written = {(r[0], r[1], r[2]): r[3:] for r in rows("q")}
        self.assertEqual(written[("DELETE", "/api/labmaps/{mid}", "profile")], ["0", "int"])
        self.assertEqual(written[("POST", "/api/labmaps/undo/{cid}", "profile")], ["1", "int"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("routes")
        self.assertTrue(committed() == pycompat_data.data("routes"),
                        "run python3 tools/pycompat_data.py routes and commit what it writes")


if __name__ == "__main__":
    unittest.main()
