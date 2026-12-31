"""The reference recorder's keys (tools/recorder/keys.py): what every function that makes a record's key gives for made-up
arguments, so a second writer can be held to it. A record's key decides whether a file uploaded again is the same record,
so every place the server or the receiver hashes is either compared (keys.REACHED, checked to be run by its TABLE entry)
or named in keys.NOT_COMPARED with why: a new one fails here by name."""
import ast, collections, copy, hashlib, json, os, subprocess, sys, tempfile, types, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
sys.path.insert(0, RECORDER)
import canon, keys

# helpers that hash what they're given: whoever calls one makes a key too
HELPERS = ("server.records._hash", "server.records.key_hashes", "server.doccat.key_hash", "server.doccat.rec_hash",
           "server.crypto.keyed_name", "server.doc_sha.of_bytes", "server.doc_sha.of_file",
           "server.importers.pdf_labs._sha16",
           # the functions that make a key of fields their caller puts together: each caller is a key of its own
           "server.importers.fhir.hkey", "server.importers.ccda._hkey", "server.importers.epic_mychart._hkey",
           "server.importers.pdf_labs._hkey", "server.importers.carespace.hkey", "server.importers._claims.hkey",
           "server.importers._payments.Keys", "server.manual_items._hkey", "server.edits._h", "server.oop._h",
           "server.importers.apple_health.workout_key", "server.lookmarks.ref", "server.lookmarks.target",
           "server.calendar._uid", "server.calendar._uid_secret", "server.records._key_secret", "server.doc_sha.secret",
           "server.phone_type._hash", "server.phone_review._values")
CALLS = ("hmac.new", "hmac.digest", "hmac.HMAC", "uuid.uuid5", "uuid.uuid3", "server.security.pepper_mac", *HELPERS)
MODULES = ("hashlib", "hmac", "uuid", "server.security")   # passed around whole, one hides what is called of it

# places that name more than one of the above (every other place names one): a second added to a place fails too
COUNTS = {
    "server/phone_review.py:_payment_asks": 2,
    "server/phone_type.py:_no_unit_ask": 3,
    "server/milestones.py:_as_given": 2,
    "server/phone_backup.py:_held": 2,
    "server/phone_reminders.py:coming.tag": 2,
    "server/phone_review.py:_values": 2,
    "server/calendar.py:_uid": 2,
    "server/calendar.py:_uid_secret": 2,
    "server/crypto.py:keyed_name": 3,
    "server/doc_add.py:add": 2,
    "server/doc_sha.py:of_bytes": 3,
    "server/doc_sha.py:of_file": 3,
    "server/doccat.py:drop_links": 2,
    "server/doccat.py:link": 2,
    "server/doccat.py:move_keys": 2,
    "server/importers/carespace.py:parse": 3,
    "server/importers/ccda.py:_allergies": 2,
    "server/importers/ccda.py:_results": 2,
    "server/importers/claims_uhc.py:parse": 2,
    "server/importers/epic_mychart.py:_letters": 2,
    "server/importers/epic_mychart.py:_results": 2,
    "server/importers/payments_csv.py:parse": 2,
    "server/importers/payments_ofx.py:_read": 2,
    "server/importers/payments_ofx.py:lookup": 2,
    "server/look.py:say": 3,
    "server/lookmarks.py:target": 2,
    "server/manual_items.py:_payment": 2,
    "server/notify.py:_refill_tag": 3,
    "server/offsite_jobs.py:_tested_key": 3,
    "server/offsite_s3.py:Target.put": 2,
    "server/offsite_s3.py:_digests": 2,
    "server/offsite_s3.py:_hmac": 2,
    "server/offsite_s3.py:sign": 3,
    "server/preview.py:find": 2,
    "server/records.py:_hash": 2,
    "server/records.py:key_hashes": 2,
    "server/records.py:rekey_stamped": 2,
    "server/records.py:store": 3,
    "server/security.py:pepper_mac": 2,
    "server/sync.py:_link_labdays": 2,
    "server/sync.py:_save": 2,
    "server/twofactor.py:_code": 2,
    "server/twofactor.py:recovery_matches": 2,
    "watch/receiver.py:H.do_POST": 2,
}


def scan(source, module, package=False):
    """{function ("<module>" outside one): how many times it names a hash, a MAC, a uuid5 or one of HELPERS}, under
    whatever name it was imported as. A reference counts, not only a call: `f = hashlib.sha256` hides the call."""
    tree = ast.parse(source)
    names = {n.name: f"{module}.{n.name}" for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    found = collections.Counter()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom):
            up = module.split(".")
            base = up[:len(up) - n.level + bool(package)] if n.level else []
            base = ".".join(base + ([n.module] if n.module else []))
            for a in n.names:
                if a.name == "*" and base in MODULES:
                    found["<module>"] += 1
                names[a.asname or a.name] = f"{base}.{a.name}"

    def dotted(node):
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if isinstance(node, ast.Attribute):
            base = dotted(node.value)
            return base and f"{base}.{node.attr}"
        return None

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            inside = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inside = where + [child.name]
            here = ".".join(where) or "<module>"
            if isinstance(child, (ast.Name, ast.Attribute)) and isinstance(child.ctx, ast.Load):
                name = dotted(child)
                if name and (name.startswith("hashlib.") or name in CALLS or name in MODULES):
                    found[here] += 1
                    continue
                if isinstance(child, ast.Attribute) and dotted(child.value) in MODULES:
                    continue   # something else of one of them: hmac.compare_digest, uuid.uuid4
            walk(child, inside)
    walk(tree, [])
    return dict(found)


def sites(root):
    """{"server/records.py:_hash": how many} over server/ and watch/."""
    out = {}
    for top in ("server", "watch"):
        for folder, _, files in os.walk(os.path.join(root, top)):
            for name in sorted(files):
                if not name.endswith(".py"):
                    continue
                path = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                module = path[:-3].replace("/", ".").removesuffix(".__init__")
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    for where, n in scan(f.read(), module, name == "__init__.py").items():
                        out[f"{path}:{where}"] = n
    return out


class TheScan(unittest.TestCase):
    """What the scan sees, so that a new key can't come in under another name."""

    def found(self, source):
        return scan(source, "server.new")

    def test_every_way_of_naming_a_hash_counts(self):
        for source in ("import hashlib\ndef f(x): return hashlib.sha256(x)",
                       "import hashlib as h\ndef f(x): return h.sha256(x)",
                       "from hashlib import sha256 as s\ndef f(x): return s(x)",
                       "def f(x):\n    import hashlib\n    return hashlib.sha1(x)",
                       "import hashlib\ndef f(x): return getattr(hashlib, 'sha256')(x)",
                       "import hmac\ndef f(k, x): return hmac.new(k, x)",
                       "import hmac as m\ndef f(k, x): return m.digest(k, x, 'sha256')",
                       "from hmac import new\ndef f(k, x): return new(k, x)",
                       "from uuid import uuid5 as u\ndef f(n, x): return u(n, x)",
                       "from . import security as sec\ndef f(x): return sec.pepper_mac(x)",
                       "from .security import pepper_mac as m\ndef f(x): return m(x)",
                       "import server.security\ndef f(x): return server.security.pepper_mac(x)",
                       "from . import records\ndef f(db, k): return records.key_hashes(db, [k])",
                       "from .crypto import keyed_name\ndef f(t): return keyed_name(t)"):
            self.assertEqual(self.found(source), {"f": 1}, source)
        self.assertEqual(self.found("from .security import pepper_mac\nmac = pepper_mac"), {"<module>": 1})
        self.assertEqual(self.found("class C:\n    def f(self):\n        import uuid\n        return uuid.uuid5(1, 'a')"), {"C.f": 1})

    def test_what_makes_no_key_does_not_count(self):
        self.assertEqual(self.found("import hmac, uuid\nfrom . import security as sec\n"
                                    "def f(a, b): return hmac.compare_digest(a, b), uuid.uuid4(), sec.new_token()"), {})

    def test_a_new_key_through_an_existing_hasher_counts(self):
        for source in ("from .importers._claims import hkey\ndef f(): return hkey('a', 'b')",
                       "from .importers import ccda\ndef f(): return ccda._hkey('a')",
                       "from . import manual_items as m\ndef f(): return m._hkey('a')",
                       "from .edits import _h\ndef f(): return _h('a')",
                       "from .importers import apple_health as ah\ndef f(s): return ah.workout_key(s, s, 'a')",
                       "from . import lookmarks, calendar\ndef f(): return lookmarks.ref('a')",
                       "from . import records\ndef f(db): return records._key_secret(db)",
                       "from . import doc_sha\ndef f(db): return doc_sha.secret(db)"):
            self.assertEqual(self.found(source), {"f": 1}, source)

    def test_every_place_is_compared_or_says_why_not(self):
        found, named = sites(ROOT), set(keys.REACHED) | set(keys.NOT_COMPARED) | set(keys.IN_A_LAYER)
        self.assertEqual(sorted(set(found) - named), [], "a new hash: add it to keys.TABLE, or to keys.NOT_COMPARED with why")
        self.assertEqual(sorted(named - set(found)), [], "named in keys.py, and not there any more")
        self.assertEqual({p: n for p, n in found.items() if n != COUNTS.get(p, 1)}, {}, "a place hashes more or less than it did")
        self.assertEqual(sorted(set(keys.REACHED) & set(keys.NOT_COMPARED)), [])
        self.assertTrue(all(keys.NOT_COMPARED.values()))
        self.assertEqual(sorted(set(keys.IN_A_LAYER) & (set(keys.REACHED) | set(keys.NOT_COMPARED))), [])
        for place, layer in keys.IN_A_LAYER.items():   # the layer named calls the function named
            with open(os.path.join(ROOT, "tools", "recorder", "layers", layer + ".py"), encoding="utf-8") as f:
                self.assertIn("security." + place.rsplit(":", 1)[1] + "(", f.read())


# the fixed inputs, said here on their own: every space str.split knows, marks that don't show, letters whose case or
# form changes, digits of other scripts, a lone surrogate, and a very long name
SPACES = [chr(c) for c in range(0x110000) if chr(c).isspace()]
TEXTS = [None, "", *(f"{c}Ab{c}{c}Cd{c}" for c in SPACES),
         *(f"a{c}b" for c in "\u200b\u200c\u200d\u2060\ufeff\u00ad\u200e\u200f\u202a\u202e\u2066\u2069\u061c"),
         "Stra\u00dfe", "\u0130stanbul", "\ufb01brinogen", "Caf\u00e9", "Cafe\u0301", "\u0663\u0664", "\u096b", "\uff15",
         "a\ud800b", "n" * 1000]
HUGE_TOO = ("fhir.hkey", "records._hash", "common.name_norm")   # a 10,000-character text as well
VALUES = [-0.0, 1e16, 1e-7, 5, 5.0]
NO_TEXT = {"jobs._account_key", "cycle.LEFT_OUT", "phone_reminders.coming"}                 # a number, or nothing
# the hashes of the phone app's engine and of a start's own work
OF_THE_PHONE = ("main._phones_profiles", "milestones._as_given", "phone_backup._held", "phone_meds._id", "phone_meds.ref",
                "phone_move.stamp", "phone_reminders.coming", "phone_review._mark", "phone_review._marked",
                "phone_review._values", "phone_taking._print", "phone_type._hash", "phone_words._copied", "series._key")
# the keys the finding of round 2 added: stored, and made where no upload case may reach
ALSO = ("edits.add_batch", "_payments.clean", "_payments.masked", "_payments.masked_account", "receiver.Store._hae_workout",
        "ccda._Out.unique", "ccda._Out.series_key", "epic_mychart._Out.unique", "epic_mychart._series_list",
        "manual_items.own_payment_keys", "_claims.Claims.key", "csv_labs.build", "notify._env_origin")
AS_BYTES = {"doc_sha.of_bytes", "doc_sha.of_file", "pdf_labs._sha16", "phone_words._copied"}   # text reaches these as its bytes, in hex


def leaves(v):
    if isinstance(v, dict):
        for k, item in v.items():
            yield k
            yield from leaves(item)
    elif isinstance(v, (list, tuple)):
        for item in v:
            yield from leaves(item)
    else:
        yield v


def same(a, b):
    return type(a) is type(b) and repr(a) == repr(b)


class TheRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys.setup(ROOT)
        cls.rows = {name: keys.rows(name, 30, 1) for name in keys.TABLE}

    def test_every_entry_gets_every_fixed_input_it_can_take(self):
        self.assertEqual(len(SPACES), 29)
        for name, rows in self.rows.items():
            if name in NO_TEXT:
                continue
            with self.subTest(name):
                seen = {(type(x), repr(x)) for x in leaves([args for args, _ in rows])}
                wanted = TEXTS
                if name in AS_BYTES:
                    wanted = [t.encode("utf-8", "surrogatepass").hex() for t in TEXTS if t is not None]
                missing = [t for t in wanted if (type(t), repr(t)) not in seen]
                self.assertEqual([repr(t)[:40] for t in missing], [])
                if name in keys.ANY_VALUE:
                    self.assertEqual([v for v in VALUES if (type(v), repr(v)) not in seen], [])

    def test_a_few_are_given_a_very_long_text(self):
        for name in HUGE_TOO:
            self.assertIn("n" * 10000, leaves([args for args, _ in self.rows[name]]), name)

    def test_the_functions_of_any_value_are_given_numbers(self):
        for name in ("fhir.hkey", "ccda._hkey", "epic_mychart._hkey", "pdf_labs._hkey", "carespace.hkey", "_claims.hkey",
                     "manual_items._hkey", "oop._h", "edits.content_key", "edits.day_key", "oop.payment_key"):
            self.assertIn(name, keys.ANY_VALUE)

    def test_no_entry_only_refuses(self):
        for name, rows in self.rows.items():
            with self.subTest(name):
                good = [1 for _, got in rows if type(got) is not canon.Refused and got not in (None, "")]
                self.assertGreater(len(good) * 2, len(rows), name)

    def test_a_refusal_is_its_type_and_words(self):
        got = dict((args[0], out) for args, out in self.rows["emergency._key"] if args[0] == "a\ud800b")["a\ud800b"]
        self.assertEqual((type(got), got.kind), (canon.Refused, "UnicodeEncodeError"))
        self.assertIn("surrogates not allowed", got.words)
        self.assertEqual(json.loads(canon.dumps(got)), {"~refused": ["UnicodeEncodeError", got.words]})
        self.assertEqual(json.loads(canon.dumps({"~refused": 1})), {"~~refused": 1})

    def test_each_reached_place_is_run_by_its_entry(self):
        ran = collections.defaultdict(set)
        for name in set(keys.REACHED.values()):
            args = [a for a, got in self.rows[name] if type(got) is not canon.Refused]

            def note(frame, event, arg, name=name):
                if event == "call":
                    path = os.path.relpath(frame.f_code.co_filename, ROOT).replace(os.sep, "/")
                    ran[name].add(f"{path}:{frame.f_code.co_qualname.replace('.<locals>', '')}")
            sys.setprofile(note)
            try:
                for a in args:
                    keys.call(name, a)
            finally:
                sys.setprofile(None)
        for place, name in keys.REACHED.items():
            if not place.endswith(":<module>"):
                self.assertTrue(any(p == place or p.startswith(place + ".") for p in ran[name]), f"{place} isn't run by {name}")

    def results(self, name):
        return [got for _, got in self.rows[name] if type(got) is not canon.Refused]

    def test_the_keys_made_where_no_upload_case_may_reach(self):
        for name in ALSO:
            self.assertIn(name, self.rows)
        self.assertTrue(all(k.startswith("rule:") and len(k) == 21 for k in self.results("edits.add_batch")))
        self.assertTrue(any(k.startswith("apple-health:workout:") for k in self.results("receiver.Store._hae_workout")))
        self.assertTrue(any("\u2026" in t for t in self.results("_payments.masked")))
        for name in ("ccda._Out.unique", "epic_mychart._Out.unique", "manual_items.own_payment_keys"):
            self.assertTrue(any(str(k).endswith(":2") for got in self.results(name) for k in got), name)
        self.assertTrue(any(None in got for got in self.results("_claims.Claims.key")))
        for name in ("epic_mychart._series_list", "csv_labs.build"):
            keys_of_series = [k for got in self.results(name) for _, k in got["series"]]
            self.assertTrue(any(k.endswith("|mg/dL") for k in keys_of_series), name)
            self.assertTrue(any(k.endswith("|mg/dL|sugar") or k.endswith("|mg/dL|Sugar") for k in keys_of_series), name)
        for args, got in self.rows["notify._env_origin"]:
            if type(got) is not canon.Refused:
                self.assertEqual(got, hashlib.sha256(args[0].encode()).hexdigest())

    def test_the_keys_of_the_phone_app_and_of_start_up(self):
        for name in OF_THE_PHONE:
            self.assertIn(name, self.rows)

        def pairs(name):
            return [(args, got) for args, got in self.rows[name] if type(got) is not canon.Refused]

        def sha(value):
            return hashlib.sha256(value).hexdigest()
        for (key,), got in pairs("phone_meds.ref"):
            self.assertEqual(got, sha(key.encode("utf-8", "surrogatepass"))[:16])
        for (day, slot, said, key, end), got in pairs("phone_meds._id"):
            self.assertEqual(got, f"{day}{slot}.{sha(said.encode('utf-8', 'surrogatepass'))[:8]}."
                                  f"{sha(key.encode('utf-8', 'surrogatepass'))[:16]}{end}")
        for (hexed,), got in pairs("phone_words._copied"):
            self.assertEqual(got, [len(hexed) // 2, sha(bytes.fromhex(hexed))])
        for (people,), got in pairs("main._phones_profiles"):
            made = {pid: sha(b"sanguity profile\x00" + (uid or "").encode())[:16] for pid, _, uid in people}
            self.assertEqual({pid: mark for pid, _, mark in got}, made)
        for of, got in pairs("phone_type._hash"):
            self.assertEqual(got, sha(json.dumps(of[0]).encode())[:16])
        # a reminder's moment is written as the number it is: a whole one and the same with a fraction are two ids
        said = {repr(args[1]): got["reminders"] for args, got in pairs("phone_reminders.coming") if args[0] == 1}
        self.assertNotEqual(said["1800000000"][0][0], said["1800000000.0"][0][0])
        for name in ("phone_backup._held", "series._key", "phone_review._values"):
            self.assertGreater(len({repr(got) for _, got in pairs(name)}), 10, name)

    def test_an_objects_keys_are_hashed_in_their_own_order(self):
        ordered = json.dumps
        for name, module in (("phone_review._mark", "phone_review"), ("phone_type._hash", "phone_type")):
            with self.subTest(name):
                sorting = types.SimpleNamespace(dumps=lambda value: ordered(value, sort_keys=True))
                with mock.patch.object(getattr(keys.S, module), "json", sorting):
                    other = [keys.call(name, args) != got for args, got in self.rows[name]
                             if type(got) is not canon.Refused]
                self.assertIn(True, other)
        options = [args[0]["options"] for args, _ in self.rows["phone_review._mark"]]
        self.assertTrue(all(len(some) > 1 and all(list(o) == ["value", "said", "own"] for o in some) for some in options))
        answer = ["problems", "said", "flags", "asks", "already", "button", "can_save"]
        self.assertTrue(any(len(of) == 2 and type(of[0]) is dict and list(of[0]) == answer
                            for (of,), _ in self.rows["phone_type._hash"]))

    def test_a_backups_digest_is_of_each_row_as_python_writes_it(self):
        backup, plain = keys.S.phone_backup, repr
        rows = [(args, got) for args, got in self.rows["phone_backup._held"] if type(got) is not canon.Refused]

        def writes(wrong):
            return mock.patch.object(backup, "repr", wrong, create=True)
        for what, port in (("a backslash not doubled", writes(lambda v: plain(v).replace("\\\\", "\\"))),
                           ("a ' not escaped beside a \"", writes(lambda v: plain(v).replace("\\'", "'"))),
                           ("a table that isn't counted", mock.patch.object(backup, "NOT_COUNTED", frozenset()))):
            with self.subTest(what), port:
                self.assertTrue(any(keys.call("phone_backup._held", args) != got for args, got in rows))
        # a table with no profile_id: its rows are no profile's
        self.assertGreater(len({got[""] for _, got in rows}), 1)

    def test_the_settings_rows_of_a_stamp_are_as_the_table_holds_them(self):
        for (_, _, rows), _ in self.rows["phone_move.stamp"]:
            self.assertGreater(len(rows), 1)
            self.assertTrue(any(sealed is not None for _, _, _, sealed, _, _ in rows))
            for _, key, value, sealed, _, changed in rows:
                self.assertEqual((type(key), type(changed), (value is None) != (sealed is None)), (str, int, True))

    def test_an_option_of_a_units_question_is_among_the_rows(self):
        meanings = [m for (_, some), _ in self.rows["phone_review._values"] for m in some]
        self.assertTrue(any(type(m) is list and len(m) == 2 and type(m[0]) is dict and list(m[0]) == ["choice", "target"]
                            and type(m[1]) is str for m in meanings))

    def test_a_fhir_fraction_keeps_the_files_digits(self):
        from server.importers import fhir
        seen = set()
        for (r, mixed), got in self.rows["fhir.resource_key"]:
            v = (r.get("valueQuantity") or {}).get("value")
            self.assertNotEqual(type(v), float)
            if type(v) is fhir.Decimal:
                seen.add(v.text)
        self.assertEqual({"5.0", "2.50", "1234567.5", "1E5"} - seen, set())
        read = '{"resourceType": "Observation", "valueQuantity": {"value": 5.0, "unit": "mg/dL"}}'
        args = [json.loads(read, parse_float=fhir.Decimal), False]
        self.assertEqual(keys.call("fhir.resource_key", args), fhir.resource_key(args[0]))
        self.assertNotEqual(fhir.resource_key(args[0]), fhir.resource_key(json.loads(read)))
        self.assertIn('"~decimal": "5.0"', canon.dumps(args))
        self.assertEqual(keys.call("fhir.resource_key", args), fhir.resource_key(args[0]))

    def test_dropping_a_field_of_a_fhir_resource_changes_a_key(self):
        def quantity(r):
            return r.get("valueQuantity") or {}
        for field, holder in (("meta", dict), ("_fullUrl", dict), ("effectivePeriod", dict), ("comparator", quantity)):
            with self.subTest(field):
                changed = 0
                for args, got in self.rows["fhir.resource_key"]:
                    if (holder(args[0]) if holder is quantity else args[0]).get(field) is None:
                        continue
                    without = copy.deepcopy(args)
                    del (quantity(without[0]) if holder is quantity else without[0])[field]
                    changed += keys.call("fhir.resource_key", without) != got
                self.assertGreater(changed, 0)

    def test_the_apps_dose_keys_hard_cases(self):
        doses = [(args[0], got) for args, got in self.rows["receiver.hae_dose"] if type(got) is not canon.Refused and got]
        starts = [str(m.get("start")) for m, _ in doses]
        self.assertTrue(any("8:00:00\u202fAM +0100" in t for t in starts))
        self.assertTrue(any(t.endswith("T08:00:00Z") for t in starts))
        self.assertTrue(any(not m.get("displayText") and m.get("nickname") for m, _ in doses))
        self.assertTrue(any(len(str(m.get("displayText"))) > 300 and not str(m.get("displayText")).isascii() for m, _ in doses))

    def test_a_result_points_number_alone_names_it(self):
        points = [(args, got) for args, got in self.rows["crossmatch.point_key"] if args[1][5] in ("", None)]
        said = {repr(args[1][1]): got.split("\x1f")[-1] for args, got in points if type(got) is not canon.Refused}
        self.assertEqual([said.get(n) for n in ("5.0", "5", "None", "5.4")], ["5.0", "5", "", "5.4"])


class TheEnvironment(unittest.TestCase):
    def test_nothing_of_the_callers_settings_reaches_the_server(self):
        hostile = {name: "/nowhere/real" for name in
                   ("SANGUITY_DATA", "SANGUITY_RECORDS", "SANGUITY_KEY_FILE", "SANGUITY_WATCH_KEYS", "SANGUITY_DEMO",
                    "DATA", "KEYS_FILE", "SECRET_FILE", "PORT")}
        code = ("import json, os, sys, time; sys.path.insert(0, sys.argv[1]); import keys; keys.setup(sys.argv[2]); "
                "from server import config; r = keys.S.receiver; "
                "print(json.dumps([keys._work.name, config.DATA_DIR, config.KEY_FILE, config.RECORDS_DIR, config.WATCH_KEYS, "
                "r.DATA, r.KEYS_FILE, r.SECRET_FILE, config.DEMO, r.PORT, time.tzname[0]]))")
        out = subprocess.run([sys.executable, "-B", "-c", code, RECORDER, ROOT], check=True, capture_output=True, text=True,
                             env={**os.environ, **hostile, "PORT": "9", "TZ": "Pacific/Kiritimati"}).stdout
        work, *paths, demo, port, zone = json.loads(out)
        self.assertEqual([p for p in paths if not (p == work or p.startswith(work + os.sep))], [])
        self.assertEqual((demo, port, zone), (False, 8080, "UTC"))


class TheCommand(unittest.TestCase):
    def test_two_runs_write_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = []
            for run in ("a", "b"):
                out = os.path.join(tmp, run)
                subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "keys.py"), "--code", ROOT, "--out", out,
                                "--count", "40", "--seed", "7"], check=True)
                files = {}
                for name in sorted(os.listdir(os.path.join(out, "keys"))):
                    with open(os.path.join(out, "keys", name), "rb") as f:
                        files[name] = f.read()
                got.append(files)
                with open(os.path.join(out, "made.json"), encoding="ascii") as f:
                    made = json.load(f)
                self.assertEqual((made["format"], made["cases"], made["done"]), (canon.FORMAT, {"keys": list(keys.TABLE)}, True))
                self.assertEqual(sorted(made), ["cases", "code", "done", "format", "pypdf", "python", "sqlite", "unicode"])
            self.assertEqual(sorted(got[0]), sorted(f"{n}.json" for n in keys.TABLE))
            self.assertEqual([n for n in got[0] if got[0][n] != got[1].get(n)], [])

    def test_what_it_is_meant_to_hold_is_written_before_the_first_function_runs(self):
        with tempfile.TemporaryDirectory() as out:
            seen = []

            def stop(*a):
                with open(os.path.join(out, "made.json"), encoding="ascii") as f:
                    seen.append(json.load(f))
                raise KeyboardInterrupt
            with mock.patch.object(keys, "rows", stop), self.assertRaises(KeyboardInterrupt):
                keys.main(["--code", ROOT, "--out", out])
            self.assertEqual(seen[0]["cases"], {"keys": list(keys.TABLE)})
            self.assertNotIn("done", seen[0])


# ---------------------------------------------------------------- inputs that are there for one reason

LOINC = {"system": "http://loinc.org", "code": "2345-7"}


def obs(**more):
    return [{"resourceType": "Observation", "code": {"coding": [LOINC]}, "effectiveDateTime": "2026-03-14", **more}, False]


def whole(rt, rid, **more):
    """A resource with every field resource_key reads."""
    return {"resourceType": rt, "id": rid, "identifier": None, "code": {"coding": [LOINC], "text": "Glucose"}, **more}


def typed(kind, title="Office visit", where="Lakeside Clinic", who="Dr. Rivera", clock="", amount="12.50", **over):
    """A typed record written out here on its own: every field its own value."""
    def of(field, text):
        return f"{field} {text}" if text else text
    rx = kind == "rx"
    return [{"kind": kind, "title": title, "name": of("name", title), "drug": of("drug", title),
             "vaccine": of("vaccine", title), "payee": of("payee", title), "provider": of("provider", title),
             "activity": of("activity", title), "where": where, "pharmacy": of("pharmacy", where), "site": of("site", where),
             "who": who, "instructions": of("instructions", who), "dose": of("dose", who), "claim": of("claim", who),
             "date": "2026-03-14", "admit": "2026-03-14", "start": "2026-03-14", "since": "2026-03-14",
             "discharge": "2026-03-17", "time": clock, "admit_time": clock, "discharge_time": "16:45" if clock else "",
             "billed": "20.00" if rx else amount, "amount": amount, "owe": amount if rx else "3.10", "minutes": "30",
             "upload": "1", "file": "r.pdf", **over}]


def result(test, unit):
    return {"t": "2026-03-14T12:00:00", "test": test, "reported": "5.4", "unit": unit, "panel": "", "lab": "", "range": "",
            "kept": "", "flag": "", "x": 5.4, "lo": None, "hi": None, "loinc": "2345-7"}


def point(key, **more):
    return [{"key": key, "name": "Glucose (mg/dL)", "unit": "mg/dL", **more}, ["2026-03-14", 5.4, None, None, "", ""]]


ASKED_SERIES = {"name": "Glucose (mg/dL)", "unitAsk": {"test": "Glucose"}}
LONG_ASKED = " " + "\u00c9" * 40 + " "


def inputs():
    """(entry, arguments, why it is there)."""
    key = "fhir.resource_key"
    for args, why in (
            (obs(effectiveDateTime="2026-03-14T09:30Z"), "a time with Z and no seconds"),
            (obs(effectiveDateTime="2026"), "a year alone"), (obs(valueString="Neg"), "a text value"),
            (obs(valueInteger=7), "a whole number value"), (obs(valueCodeableConcept={"text": "Positive"}), "a coded value"),
            (obs(valueRange={"low": {"value": 1, "unit": "mg"}, "high": {"value": 2}}), "a range"),
            (obs(valueRatio={"numerator": {"value": 1}, "denominator": {"value": 128}}), "a ratio"),
            ([{"resourceType": "Immunization", "occurrenceDateTime": "2026-03-14",
               "vaccineCode": {"coding": [{"system": "http://hl7.org/fhir/sid/cvx", "code": "140"}]}}, False],
             "another kind's time and code fields"),
            (obs(code={"coding": [LOINC, {"code": "GLU"}]}), "two codings, one with no system"),
            (obs(identifier=[{"use": "x"}, {"value": "1"}]), "the first identifier with a value"),
            (obs(identifier=[{"system": "urn:X", "value": "1"}]), "an identifier's system as written"),
            (obs(id=" Ab-1 "), "an id as written")):
        yield key, args, why
    month = whole("Observation", None, valueQuantity={"value": 12345678, "unit": "mg/dL"}, effectiveDateTime="2026-03")
    yield key, [month, False], "a month alone"
    stamped = whole("Observation", "a1", valueQuantity={"value": keys.S.fhir.Decimal("5.4"), "unit": "mg/dL"},
                    effectiveDateTime="2026-03-14", meta={"source": "https://one.example/fhir#request-1"})
    stamped["identifier"] = [{"system": "urn:x", "value": None}]
    yield key, [stamped, True], "a server that stamps #request-1 on its source"
    yield "manual_items.read", typed("stay", clock="09:30", amount="1"), "a stay of three days"
    yield ("manual_items.read", typed("stay", clock="09:30", amount="1", discharge="2026-03-14", discharge_time="09:30"),
           "a stay discharged as it began")
    yield "manual_items.read", typed("claim", "X-ray"), "the care a claim's title says"
    yield "manual_items.read", [{**typed("claim")[0], "title": ""}], "a claim with no title"
    yield "manual_items.read", typed("rx", owe=""), "a fill with nothing said of what is owed"
    yield "manual_items.read", typed("rx", amount="0"), "a fill that owes nothing"
    yield "manual_items.read", typed("payment", file="Scan 2.PDF"), "a receipt's file as named"
    yield "manual_items.read", typed("payment", amount="($5.00)"), "money back in brackets"
    yield "manual_items.read", typed("payment", amount="12,50"), "a decimal comma"
    yield "crossmatch.point_key", point(" csv:Glucose|mg/dL "), "a source key as written"
    yield "crossmatch.point_key", point(None, unitAsk={"test": "Glucose"}), "a series named for its unit"
    yield "units.test_of", [ASKED_SERIES], "a series named for its unit"
    yield "units.test_of", [{**ASKED_SERIES, "unitAsk": {"test": LONG_ASKED}}], "that name whole, its spaces kept"
    yield "crossmatch.point_key", point(None, unitAsk={"test": LONG_ASKED}), "that name whole"
    yield ("oop.payment_key", [{"key": " Pay:1 ", "d": "2026-03-14", "payee": "Pharmacy", "amount": 12.5}],
           "a source key as written")
    yield "family.entry_key", [{"key": " Fam:1 ", "relation": "Mother", "name": "Ann", "age": 61}], "a source key as written"
    yield "edits.keys_of", [{"k": "lab", "t": "2026-03-14", "title": "Glucose", "key": " A:1 "}], "a source key as written"
    yield "lookmarks.target", ["result", "A:1", " B:2 "], "both keys as written"
    yield ("csv_labs.build", [[result("Glucose", "\u00b5g/dL"), result("Glucose", "ug/dL"), result("Glucose", "mg/dL")]],
           "the two ways of writing micro are one unit")
    for name, why in (("zolpidem 5 mg / amlodipine 10 mg", "a combination, its names in order"),
                      ("Benazepril-amlodipine 5-20 mg", "a combination joined by a hyphen"),
                      ("\u2028|amlodipine 5 mg-benazepril 20 mg\n", "a combination, each with its strength"),
                      ("TAB / A\U0001f600", "a form word before the slash")):
        given = {name: 0.5} if name.startswith("\u2028") else name
        yield "medications.med_key", [given], why
    yield ("stale.rev", [{"body": "enc:made-up-body", "changed": "2026-03-14T09:30:00+00:00", "remind": 1, "paused": None},
                         ["remind", "paused"]], "a schedule line's version")
    for args, why in (
            (obs(code={"coding": [{"system": "urn:b", "code": "2"}, {"system": "urn:a", "code": "1"}]}),
             "codings are put in order"),
            ([{"resourceType": "Observation", "issued": "2026-03-15", "effectiveDateTime": "2026-03-14"}, False],
             "which time comes first"),
            ([{"resourceType": "Observation", "type": {"text": "Other"}, "code": {"text": "Glucose"}}, False],
             "which code comes first"),
            (obs(valueRange={"high": {"value": 2, "unit": "mg"}}), "a range with no low"),
            (obs(effectiveDateTime="2026-02-30"), "a day not on the calendar, kept as written"),
            (obs(code={"coding": [{"display": "Blood sugar"}], "text": "Glucose"}), "the text before a coding's display")):
        yield "fhir.resource_key", args, why
    yield "manual_items.read", typed("problem", amount="1", since=""), "a problem with no date"
    yield "manual_items.read", typed("upcoming", clock="12:00", amount="1"), "noon typed is a time"
    yield "manual_items.read", typed("workout", clock="09:30", amount="1", minutes="30.5"), "minutes with a fraction"
    for more, why in (({"orig": {"k": "stay", "title": "Old"}}, "found by what it was imported as"),
                      ({"_keys": ["A:1"]}, "found by the keys it was stored under")):
        yield "edits.keys_of", [{"k": "visit", "t": "2026-03-14", "title": "New", **more}], why
    yield "medications.med_key", ["Vitamin B-12 1000 mcg"], "a vitamin's number written with a hyphen"


GIVEN = [
    'fhir:h:8b5ea666541fcb14',
    'fhir:h:71cee56831a502b6',
    'fhir:h:b828204092000522',
    'fhir:h:1447a9d7e7e85438',
    'fhir:h:f980d29cc5b776f2',
    'fhir:h:0e2e5ed17ebc9cc5',
    'fhir:h:78a025de9c58506c',
    'fhir:h:aa04ad12c9b7ab6c',
    'fhir:h:c5e17d3b16efb1ee',
    'fhir:Observation?identifier=|1',
    'fhir:Observation?identifier=urn:X|1',
    'fhir:Observation/ Ab-1 ',
    'fhir:h:9e6a4d8564b7646d',
    'fhir:https://one.example/fhir|Observation/a1',
    ['manual:h:958f6ba7a6502767'],
    ['manual:h:a915f07178a78a76'],
    ['manual:h:a8489e2f0bf53233'],
    ['manual:h:f6921c17b16fcd33'],
    ['manual:h:f3acfc69a688bb95'],
    ['manual:h:5a9c860483338c55'],
    ['manual:h:347970003b5edf4f', 'manual:h:861cecf2e12acb4e'],
    ['manual:h:e18c8ec73af6b71c', 'manual:h:b62efd5535c8c0be'],
    ['manual:h:347970003b5edf4f', 'manual:h:eb5b40c6038d52ce'],
    'pt\x1f csv:Glucose|mg/dL \x1fmg/dl\x1f2026-03-14\x1f5.4',
    'pt\x1fn:glucose\x1fmg/dl\x1f2026-03-14\x1f5.4',
    'Glucose',
    ' \xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9\xc9 ',
    'pt\x1fn:\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\xe9\x1fmg/dl\x1f2026-03-14\x1f5.4',
    ' Pay:1 ',
    ' Fam:1 ',
    [' A:1 '],
    'a2ec70ed10216f75e3c708c529ae2430',
    {'events': [['Glucose', 'csv:h:75924f680651a812'], ['Glucose', 'csv:h:ac5f69b9c231ff40'], ['Glucose', 'csv:h:555de913a490ae68'],
                ['3 lab results', 'csv:labday:2026-03-14']],
     'series': [['Glucose, Blood', 'loinc:2345-7|\xb5g/dL'], ['Glucose, Blood (mg/dl)', 'loinc:2345-7|mg/dL']]},
    'amlodipine-zolpidem',
    'amlodipine-benazepril',
    'benazepril-u2028 amlodipine',
    'tab a',
    '3c1fcd2ee4bf24766037',
    'fhir:h:ee89474b440c92fe',
    'fhir:h:0480f03221f2833a',
    'fhir:h:73df96ff4b976ce8',
    'fhir:h:6a9c9b5cf57ac327',
    'fhir:h:6569491564fbaf15',
    'fhir:h:a79e26672455479c',
    ['manual:h:987a6c3a488dcd17'],
    ['manual:h:2c4a99a5e538d6ce'],
    ['manual:h:12c2ef485bd0fa64'],
    ['build:h:e68a77c6cba4f835', 'build:d:e68a77c6cba4f835'],
    ['A:1'],
    'vitamin b12',
]


class EveryTimeAndCodeField(unittest.TestCase):
    """One row for each field resource_key takes a time or a code from, listed in keys.py (TIMES, CODED, PERIODS)."""

    @classmethod
    def setUpClass(cls):
        keys.setup(ROOT)

    def test_every_name_of_the_server_is_listed(self):
        from server.importers import fhir
        periods = [c for c in fhir.resource_key.__code__.co_consts if type(c) is tuple and "period" in c]
        self.assertEqual(len(periods), 1)
        for theirs, ours in ((fhir.HASH_TIME, keys.TIMES), (fhir.HASH_CODE, keys.CODED), (periods[0], keys.PERIODS)):
            self.assertEqual(sorted(set(theirs) - set(ours)), [])

    def test_each_listed_name_has_a_row_its_key_depends_on(self):
        rows = {canon.dumps(a): got for a, got in keys.rows("fhir.resource_key", 0, 1)}
        coded = {"coding": [LOINC]}
        for names, kind, value in ((keys.TIMES, "Encounter", "2026-03-14"), (keys.PERIODS, "Encounter", {"start": "2026-03-14"}),
                                   (keys.CODED, "Procedure", coded)):
            for name in names:
                with self.subTest(name):
                    got = rows.get(canon.dumps([{"resourceType": kind, name: value}, False]))
                    self.assertIsNotNone(got)
                    self.assertNotEqual(got, keys.call("fhir.resource_key", [{"resourceType": kind}, False]))


class TheInputsWithAReason(unittest.TestCase):
    """Each is one row of the recording, with what the server gives for it: taking one out fails here."""

    @classmethod
    def setUpClass(cls):
        keys.setup(ROOT)

    def test_each_is_recorded_with_its_result(self):
        said, rows = [], {}
        for name, args, why in inputs():
            if name not in rows:
                rows[name] = {canon.dumps(a): got for a, got in keys.rows(name, 0, 1)}
            with self.subTest(name, why=why):
                self.assertIn(canon.dumps(args), rows[name], why)
                said.append(rows[name][canon.dumps(args)])
        self.assertEqual(said, GIVEN)


# ---------------------------------------------------------------- planted wrong ports

# What a second writer could get wrong about one argument: the field left out, case folded, trimmed, cut by bytes, or
# taken for its neighbour. Each is put in front of the function; the recording catches it when some row comes out
# otherwise.
PORTS = {"dropped": lambda v: None,
         "folded": lambda v: v.casefold() if isinstance(v, str) else v,
         "trimmed": lambda v: v.strip() if isinstance(v, str) else v,
         "cut": lambda v: v.encode("utf-8", "surrogatepass")[:64].decode("utf-8", "ignore") if isinstance(v, str) else v}


def paths(v, at=()):
    if isinstance(v, (dict, list, tuple)):
        for k, item in v.items() if isinstance(v, dict) else enumerate(v):
            yield from paths(item, at + (k,))
    else:
        yield at


def get(v, path):
    for p in path:
        v = v[p]
    return v


def put(v, path, x):
    """v with x at path; v itself, not copied, where nothing changes on the way."""
    if not path:
        return x
    out = dict(v) if isinstance(v, dict) else list(v)
    out[path[0]] = put(v[path[0]], path[1:], x)
    return out


def blind(name, rows):
    """"<field>:<port>" for each planted port the rows don't catch, "<field>+<field>" for two fields swapped. A field is
    its place in the arguments, "*" where that is a made-up key (one that only a few rows have)."""
    often = collections.Counter(k for args, _ in rows for k in {x for p in paths(args) for x in p if type(x) is str})

    def field(p):
        return ".".join(str(x) if type(x) is int or often[x] >= 8 else "*" for x in p)
    places = [{} for _ in rows]   # a row's {field: its paths}
    for (args, _), at in zip(rows, places):
        for p in paths(args):
            at.setdefault(field(p), []).append(p)
    every = list(dict.fromkeys(f for at in places for f in at))
    said = [canon.dumps(got) for _, got in rows]

    def caught(port):
        for (args, _), text, at in zip(rows, said, places):
            wrong = port(args, at)
            if wrong is not args and canon.dumps(keys.call(name, wrong)) != text:
                return True
        return False

    def one(f, change):
        def port(args, at):
            for p in at.get(f, ()):
                x = get(args, p)
                y = change(x)
                if not (y is x or type(y) is type(x) and y == x):
                    args = put(args, p, y)
            return args
        return port

    def two(f, g):
        def port(args, at):
            if f in at and g in at:
                p, q = at[f][0], at[g][0]
                x, y = get(args, p), get(args, q)
                if not (type(x) is type(y) and x == y):
                    return put(put(args, p, y), q, x)
            return args
        return port
    out = [f"{f}:{what}" for f in every for what, change in PORTS.items() if not caught(one(f, change))]
    out += [f"{f}+{g}" for f, g in zip(every, every[1:]) if not caught(two(f, g))]
    return " ".join(sorted(out))


# the ports no recording can catch, or the one of 10 MB didn't: written down from it, before it was made smaller (those of
# a field added since, from the rows that brought it). Only ports of an argument are here: one inside a function's source
# (a branch turned round, a replace left out) is neither in this list nor tried by these tests
with open(os.path.join(ROOT, "tests", "fixtures", "recorder_keys_blind.json"), encoding="ascii") as f:
    BLIND = json.load(f)
MOST_BYTES = 3_000_000   # the keys, plain, as committed


class ThePlantedPorts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys.setup(ROOT)
        cls.rows = {name: keys.rows(name, keys.COUNT, 1) for name in keys.TABLE}

    def test_the_recording_still_catches_each(self):
        for name, rows in self.rows.items():
            with self.subTest(name):
                self.assertEqual(sorted(set(blind(name, rows).split()) - set(BLIND.get(name, "").split())), [])

    def test_the_recording_is_small(self):
        self.assertLessEqual(sum(len(canon.dumps(rows)) for rows in self.rows.values()), MOST_BYTES)


if __name__ == "__main__":
    unittest.main()
