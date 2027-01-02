#!/usr/bin/env python3
"""Python and Rust on the same input, there and back. The Rust side is crates/records/examples/parity.rs, built here;
tests/test_rust_parity.py runs what this module has on made-up input, and in CI that input is new each day.

  python3 tools/parity.py keys COPY [--key-file FILE]

runs both sides over a STOPPED COPY of a data folder (COPY/sanguity.db), made for this and nothing else, with the copy's
key file (COPY/data_key unless given). Everything is opened for reading only. It prints counts alone, never a value, a
name or an id: for each key function and column, the rows, those where Rust differs from Python, and those where what
Python makes now isn't what is stored (an older rule made it); then the rows that couldn't be read, the documents it
didn't compare and the tables that aren't there. Exit 0 with every row read and no difference; 1 else, and when no row
was compared, a table isn't there or a document has no file in the copy, which a last line says; 2 refused.

A stored key is compared where the row holds what it was made from. The others can't be made again: an importer's own
ids and hashes (of the file's fields, not all of them kept), a typed record's key, an own medication's random key,
payments' account lookups (the bank and account aren't kept), hashes of tokens, passwords and recovery codes, calendar
UIDs and reminder tags (not stored), a workout's and an app dose's key (the activity type and the scheduled time aren't
kept), the names of exported files, an emergency card's hidden items (their text isn't kept) and the settings' prints."""
import argparse, base64, datetime, functools, glob, gzip, hashlib, io, json, os, random, re, sqlite3, subprocess, sys, tempfile
import unicodedata, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in (ROOT, os.path.join(ROOT, "tools")):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import run_tests   # noqa: E402
from pycompat_tables import keys_marks, keys_medication, keys_prints, keys_source, keys_timed, lookups   # noqa: E402

PEPPER = keys_marks.PEPPER                                 # made up, the bytes 0 to 31: the Rust's too
CURRENT, OLDER = bytes(range(32)), hashlib.sha256(b"made-up key 1").digest()
SOURCES = ["crates/records/src/keys/*.rs", "crates/records/src/labs/names.rs", "crates/records/src/labs/units.rs",
           "crates/vault/src/lookup.rs"]
SIZES = (0, 1, 1 << 20, (2 << 20) + 1)
FIELD_SIZES = (0, 1, 5000)
PASSWORDS = ("correct horse battery staple", "caf\u00e9 au lait \U0001F600", "cafe\u0301 \u0130\xdf\u017f \xa0", "")
# a phone's password as typed, accent apart and spaces about it, and the one form both sides have it in
PHONE_TYPED = "  zq7 made-up cre\u0300me pa\u00df words\u3000"
PHONE_PASSWORD = "zq7 made-up cr\u00e8me pa\u00df words"
PHRASE, FILE_KEY, WRITER, WRITTEN = bytes(range(16)), bytes(range(64, 96)), "parity", 1767000000
CALLS = 20000


# ---------------------------------------------------------------- what is compared

def public_functions(root=ROOT):
    """Every public function of the Rust files of SOURCES, as module::name or module::Type::name"""
    found = set()
    for pattern in SOURCES:
        for path in sorted(glob.glob(os.path.join(root, pattern))):
            module, owner = os.path.basename(path)[:-3], None
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("impl"):
                        # `impl Type {`, `impl<R> Type<R> {`, `impl Trait for Type {`
                        head = re.sub(r"<[^<>]*>", "", line).split("{")[0].split()
                        owner = None if line.rstrip().endswith("}") else head[-1]
                    elif line.startswith("}"):
                        owner = None
                    m = re.match(r"\s*pub\s+(?:const\s+)?fn\s+(\w+)", line)
                    if m:
                        found.add("::".join(x for x in (module, owner, m.group(1)) if x))
    return found


def _covers():
    out = {}
    plain = {
        "source": "hash_a hash_b hash_c csv_key manual_key build_key build_day_key rule_key payment_key payment_text "
                  "claim_id claim_dated_id claim_detail_id claim_key_id ofx_account series_suffix loinc_series "
                  "pdf_loinc_series file_print pdf_file_id fhir_id fhir_identifier_id fhir_labitem_id fhir_labday_id "
                  "fhir_content_id fhir_presented_id fhir_series fhir_number_text ccda_id ccda_stay_id ccda_series "
                  "epic_visit_id epic_last_id epic_labday_id epic_document_id epic_component_series epic_name_series "
                  "carespace_labitem_id carespace_labday_id carespace_document_id carespace_series pdf_result_id "
                  "pdf_repeat_id pdf_labday_id csv_labday_id is_day_key is_record_key is_plain_key named_key "
                  "said_source document_key",
        "names": "name_norm even_header unit_plain unit_ident unit_norm unit_key unit_split unit_for test_of split_for",
        "units": "is_unit same_unit after_number",
        "medication": "med_key",
        "marks": "edit_target cost_mark point_key pair_hash keys_for lab_map unit_choice csv_map look shown rows_held",
        "timed": "workout ecg app_dose record_id receiver_id glucose_hae_id hae_time_id hae_night_id "
                 "dose_holds_replacement",
        "prints": "family_entry emergency_item row_print rules_print config_print cookie_suffix "
                  "offsite_target export_named",
        "lookup": "lookup payment_account_key file_name",
    }
    for module, names in plain.items():
        for name in names.split():
            out[f"{module}::{name}"] = (f"{module}::{name}",)
    for call, functions in {
        "source::repeats": "source::Repeats::next",
        "source::unique": "source::Unique::take",
        "source::renumbered": "source::Unique::hold source::Unique::take",
        "source::first_unused": "source::FirstUnused::take",
        "source::claim_keys": "source::ClaimKeys::new source::ClaimKeys::key",
        "source::name_unit_series pdf": "source::name_unit_series",
        "source::name_unit_series csv": "source::name_unit_series",
        "prints::export_ids": "prints::Export::new prints::Export::patient prints::Export::export_id",
        "prints::export_party": "prints::Export::export_party",
        "prints::export_bundle": "prints::Export::export_bundle",
        "lookup::SourceKeys::hash": "lookup::SourceKeys::hash",
        "lookup::SourceKeys::search": "lookup::SourceKeys::search",
        "lookup::DocumentBytes::of": "lookup::DocumentBytes::of",
        "lookup::CalendarIds::uid": "lookup::CalendarIds::uid",
        "lookup::CalendarIds::tag": "lookup::CalendarIds::tag",
        "names::LabNames::canonical": "names::LabNames::built_in names::LabNames::as_reported names::LabNames::canonical",
        "names::LabNames::read": "names::LabNames::read",
        "names::LabNames::loinc_of": "names::LabNames::loinc_of",
        "names::LabNames::learned": "names::LabNames::learned",
        "names::LabNames::series": "names::LabNames::series",
        "names::LabNames::specimen_said": "names::LabNames::specimen_said",
        "names::LabNames::resolve": "names::LabNames::resolve names::SeriesUnits::add",
        "names::SeriesUnits::unit": "names::SeriesUnits::unit",
    }.items():
        out[call] = tuple(functions.split())
    return out


COVERS = _covers()   # a call of the Rust example -> the public functions it runs


# ---------------------------------------------------------------- generated input

class Raw(str):
    """A number as a file writes it"""


# payment amounts at the edges of what a float holds, and past them
AMOUNTS = [Raw("1e400"), Raw("-1e400"), Raw("1e309"), 10 ** 400, -(10 ** 400), int(sys.float_info.max) + 2 ** 970,
           int(sys.float_info.max) + 2 ** 969, 1e308, 2.675, -0.001]

RAW = ["5", "5.0", "-0", "-0.0", "1E2", "1e2", "2.50", "1e16", "100000000000000000000", "1e400", "-1e400", "NaN",
       "Infinity", "-Infinity", "0.000001", "1.5e-7", "123456.5e0", "1234567.0", str(2 ** 64 + 1), str(-10 ** 30)]
# what keys_source's pools lack: characters newer than Unicode 15.0, a long s, a lone accent
NEWER = ["\u1c8a", "\ua7dc", "\U00016ea0", "\U0001e5d0", "\u2427", "\u017f", "\u0301", "\u03b2\u2082", "\u0130"]
# DIFFERENCES "A lone surrogate in a field a source key takes": no generated text holds a surrogate.
# DIFFERENCES "Task 16", a time with no offset: every generated time has one.
# DIFFERENCES "Task 16", point_key, a point Python would index as a string: no generated point is a string.
# DIFFERENCES "float() of a very long number" and "a float literal of over 10,000 characters": none is that long.


def spellings(pattern):
    """Every text a pattern of the server's matches, each repeat none or once, \\w as one letter: so that what the code
    knows is read from it and not written down again"""
    def of(tree):
        out = [""]
        for op, arg in tree:
            name = str(op)
            if name == "LITERAL":
                more = [chr(arg)]
            elif name == "IN":
                more = [s for part in arg for s in of([part])]
            elif name == "CATEGORY":
                more = ["x" if str(arg).endswith("WORD") else " "]
            elif name == "BRANCH":
                more = [s for branch in arg[1] for s in of(branch)]
            elif name == "SUBPATTERN":
                more = of(arg[3])
            elif name in ("MAX_REPEAT", "MIN_REPEAT"):
                low, high, inner = arg
                more = ["".join([s] * n) for n in range(low, min(high, low + 1) + 1) for s in of(inner)]
            elif name in ("AT", "ASSERT", "ASSERT_NOT"):
                continue
            else:
                raise ValueError(f"a pattern has what spellings() doesn't read: {name}")
            out = [a + b for a in out for b in dict.fromkeys(more)]
        return out

    return list(dict.fromkeys(of(re._parser.parse(pattern))))


@functools.lru_cache(maxsize=None)
def unit_spellings():
    """Every way of writing a unit the server's lists and patterns know"""
    from server import units
    from server.importers import common
    counted = [s for rule, _ in (*common._COUNTS, *common._COUNTS_SPLIT) for s in spellings(rule.pattern)]
    out = [s + "ul" for s in counted if s.endswith("/")] + ["10*3" + s for s in counted if s.startswith("/")]
    out += [s for s in counted if not s.startswith("/") and not s.endswith("/")]
    for table in (common._NORM, common._KEY, common._CMM_SPLIT):
        out += [s for pair in table for s in pair]
    for table in (units._COUNTS, units._WEIGHT, units._TEMP, units._LENGTH):
        out += [s for pair in table.items() for s in pair]
    out += [s for conventional, si, _ in units.TESTS.values() for s in (conventional, si)]
    out += [unit for _, unit in common.VITALS.values()]
    out += ["seconds", "secs", "sec", "meq/l", "mEq/L", "MEQ / L", "% meq/l", "secsecs", "%", "g/dL", "x10**6/uL"]
    return list(dict.fromkeys(s for s in out if isinstance(s, str) and s))


def canons():
    """The tests unit_for has a rule of its own for, and some that look like one"""
    from server.importers import common
    return [*sorted(common.MONOVALENT), "MCHC", "mchc", "Sodium", "co2", "Potassium", "Glucose, Blood"]


@functools.lru_cache(maxsize=None)
def medication_words():
    """(the words for a form, the units a strength may have, what may stand under a unit), from medications' patterns"""
    from server import medications
    forms = medications._FORM.split("|")
    amounts = [s for s in spellings(medications._FORM_WORD.pattern) if s not in forms]
    return forms, [*amounts, "mg", "mcg", "ml", "%"], spellings(medications._DENOM)


@functools.lru_cache(maxsize=None)
def lab_words():
    """(every lab's name and alias of lab-aliases.json, their LOINC codes, words of panels and specimens, what may
    stand after a number)"""
    from pycompat_tables import lab_names, lab_unit
    from server.importers import common
    names = lab_names.listed(common)
    codes = [d["loinc"] for d in common.lab_defs().values() if d.get("loinc")]
    return names, codes, lab_names.specimens(), lab_unit.units_written() + lab_unit.SHAPES + lab_unit.FLAGS


class Make:
    """Awkward values, from one seeded random"""

    def __init__(self, chance):
        self.c = chance

    def text(self, most=8):
        c = self.c
        if c.randrange(40) == 0:
            return keys_source.text(c, 6) * c.randrange(20, 300)
        pool = NEWER if c.randrange(8) == 0 else None
        if pool:
            return "".join(c.choice(pool + ["a", " ", "|", ":", "5"]) for _ in range(c.randrange(1, most)))
        return keys_source.text(c, most)

    def word(self):
        c = self.c
        return c.choice(["", " ", "Made Up", "  MADE\x1fup\xa0", "mg/dL", " MG / DL ", "10\xb3/\u03bcL", "10\xb3/\xb5L",
                         "gm/dl", "Sodium", "\u03b2\u2082-microglobulin", "\u0130ron", "Vitamin B-12 1000 mcg",
                         "Amlodipine 5 mg-benazepril 20 mg", "IBUPROFEN\u0130500", "718-7", "2026-01-02",
                         "2026-01-02T09:30:00-05:00", self.text(), self.text(), self.text(20)])

    def number(self):
        c = self.c
        return c.choice([*keys_source.NUMBERS, 5, 5.0, -0.0, 1e16, 100.0, 2 ** 64 + 1, -(10 ** 30),
                         c.randrange(-10 ** 6, 10 ** 6) / c.choice([1, 8, 1000])])

    def value(self, depth=0):
        c = self.c
        kind = c.randrange(12 if depth < 3 else 9)
        if kind < 3:
            return self.word()
        if kind < 5:
            return self.number()
        if kind < 7:
            return c.choice([None, "", 0, False, True, [], {}, 0.0])
        if kind < 9:
            return keys_source.value(c, depth)
        if kind == 9:
            return Raw(c.choice(RAW))
        if kind == 10:
            return [self.value(depth + 1) for _ in range(c.randrange(4))]
        return {self.text(5): self.value(depth + 1) for _ in range(c.randrange(4))}

    def fields(self):
        return [self.value() for _ in range(self.c.randrange(7))]

    def texts(self, n):
        return [self.word() for _ in range(n)]

    def key(self):
        c = self.c
        blank = "".join(c.choice("\x1c\x1d\x1e\x1f") for _ in range(c.randrange(1, 5)))
        return c.choice(["", " ", "fhir:Observation/1", "ccda:1.2^3", "ccda:h:0123456789abcdef", "a|b:c", "x:h:",
                         "carespace:labday:2026-01-02", "fhir:labitem:2026-01-02|Made Up", "csv:labday:2026-01-02\n",
                         "x:lab" + "day:\u0662026-01-\uff10\uff12", "a#b#c", blank,
                         ":".join(c.choice(["a", "b|c", "", "#"]) for _ in range(c.randrange(2, 6))) + ":h:x",
                         self.text(10) + ":" + self.text(6), self.word()])

    def when(self):
        c = self.c
        if c.randrange(10) == 0:
            return c.choice(keys_timed.TIMES)
        return keys_timed.moment(c)

    def day(self):
        return self.c.choice(["2026-01-02", "", "2026", self.text(4)])

    def hexed(self):
        c = self.c
        size = c.choice([0, 1, 63, 64, 65, c.randrange(400)] * 20 + [65536, 65537])
        return c.randbytes(size).hex()

    def account(self):
        good = "0123456789abcdef" * 4
        return self.c.choice([good, good, good, good.upper(), good[:-2], good + "00", good[:-1] + " ", self.word()])

    def cid(self):
        return self.c.choice(["A1", "B2", "", None, 0, 5, 5.0, 6, 6.0, True, 1, "7", 7, 10 ** 30, 1e30, -3, -3.0,
                              -0.5, self.text(3), [], ["x"], {}])

    def payment(self):
        c = self.c
        if c.randrange(20) == 0:
            return c.choice([[], None, "x", 5])
        out = {k: self.value() for k in ("d", "payee", "amount", "account", "memo", "key") if c.randrange(4)}
        if c.randrange(4) == 0:
            out["amount"] = c.choice([*AMOUNTS, c.randrange(-10 ** 9, 10 ** 9) / 1000])
        return out

    def unit(self):
        c = self.c
        unit = c.choice(keys_marks.UNITS if c.randrange(4) == 0 else unit_spellings())
        if unit is None or c.randrange(3):
            return unit
        return c.choice([unit.upper(), unit.title(), " " + unit.replace("/", " / "), unit.replace("u", "\xb5"),
                         unit.replace("u", "\u03bc"), unit + self.word(), "cells " + unit])

    def lab_name(self):
        c = self.c
        name = c.choice(lab_words()[0]) if c.randrange(4) else c.choice([self.word(), "", self.text(8)])
        return c.choice([name, name, name.upper(), name.lower(), f" {name}\t"])

    def learned(self):
        from server.importers import common
        name = self.c.choice(sorted(common.learned_alias()))
        return self.c.choice([name, name, name.upper(), name + " "])

    def loinc(self):
        c = self.c
        return c.choice(["", "", c.choice(lab_words()[1]), f" {c.choice(lab_words()[1])} ", "99999-9", self.text(8)])

    def panel(self):
        c = self.c
        return c.choice([c.choice(lab_words()[2]), c.choice(lab_words()[2]) + " " + self.word(), self.word()])

    def reported(self, name):
        from server.importers import common
        return [common.name_norm(name)] if self.c.randrange(5) == 0 else []

    def after(self):
        c = self.c
        said = [c.choice(lab_words()[3]) for _ in range(c.randrange(1, 4))]
        return " ".join(said).strip() or "mg"

    def medication(self):
        c = self.c
        forms, amounts, under = medication_words()
        drug = lambda: c.choice(keys_medication.DRUGS)   # noqa: E731
        dose = lambda: c.choice(keys_medication.DOSES) + c.choice(["", " "]) + c.choice(amounts)   # noqa: E731
        return c.choice([
            lambda: f"{drug()} {dose()}/{c.choice(under)} {c.choice(keys_medication.DOSES)}",
            lambda: f"{drug()} {dose()}{c.choice([' / ', ' + ', '-', '/'])}{drug()} {dose()}",
            lambda: f"{drug()} {c.choice(forms)} {dose()}",
            lambda: " ".join(c.choice(keys_medication.DRUGS + keys_medication.DOSES + keys_medication.UNITS + forms)
                             for _ in range(c.randrange(1, 7))),
            self.word])()

    def series(self):
        c = self.c
        if c.randrange(30) == 0:
            return c.choice([None, 5, "x", []])
        out = keys_marks.series(c)
        if c.randrange(3) == 0:
            out["name"] = c.choice([self.word(), self.number(), None, [], {}])
        return out

    def point(self):
        if self.c.randrange(15) == 0:
            return self.c.choice([None, 0, 5, 5.0, True, {}, {"0": "2026-01-02"}])
        out = keys_marks.point(self.c)
        if self.c.randrange(3) == 0:
            out = [self.when(), self.value(), 1, 9, "", self.value()][:self.c.randrange(7)]
        return out

    def entry(self):
        c = self.c
        keys = ["key", "ver", "imp", "own", "relation", "name", "conditions", "deceased", "note", "\u03b2",
                "\U0001f600", "\uffff", "Z", "a"]
        if c.randrange(30) == 0:
            return c.choice([None, [], "x"])
        return {k: self.value() for k in c.sample(keys, c.randrange(6))}

    def rule(self):
        c = self.c
        out = {"minutes": self.number(), "name": self.value(), "regex": c.random() < .5, "match": self.text(20)}
        if c.randrange(10) == 0:
            del out[c.choice(list(out))]
        return out

    def more(self):
        return {k: self.c.choice([None, True, False, "", "Made Up App", "\u03b2 \x7f", 2.0, 0])
                for k in self.c.sample(["app", "version", "nameless"], self.c.randrange(3))}


def _generators():
    one = lambda *kinds: lambda m: [getattr(m, k)() for k in kinds]   # noqa: E731
    say = lambda names: lambda m: [m.c.choice(names)]   # noqa: E731
    g = {
        "source::hash_a": lambda m: ["fhir", m.fields()],
        "source::hash_b": lambda m: ["carespace", m.fields()],
        "source::hash_c": lambda m: ["ccda", m.fields()],
        "source::csv_key": one("day", "word", "word", "word"),
        "source::manual_key": lambda m: [m.fields()],
        "source::build_key": one("value", "value", "value"),
        "source::build_day_key": one("value", "value", "value"),
        "source::rule_key": one("value", "value", "value"),
        "source::payment_key": one("payment"),
        "source::payment_text": lambda m: [m.text(30), m.c.choice([0, 1, 3, 5, 80, 500])],
        "source::repeats": lambda m: ["payments-csv", m.c.choices([m.texts(5) for _ in range(3)], k=m.c.randrange(8))],
        "source::unique": lambda m: [m.c.choice(["ccda", "epic"]),
                                     [[m.c.choice(["id:1", "id:2"]), ["2026-01-02", "problem", m.c.choice("xy")]]
                                      for _ in range(m.c.randrange(8))]],
        "source::renumbered": lambda m: [m.c.choices(["a", "a:2", "a:3", "b"], k=m.c.randrange(5)),
                                         m.c.choices(["a", "a:2", "b"], k=m.c.randrange(8))],
        "source::first_unused": lambda m: [[m.c.choices(["a", "b", "c", "d", "", None], k=m.c.randrange(4))
                                            for _ in range(m.c.randrange(8))]],
        "source::claim_keys": lambda m: [m.c.choice(["bcbs", "uhc"]),
                                         (pairs := [[m.cid(), m.c.choice(["", "2026-01-01", "2026-01-02"])]
                                                    for _ in range(m.c.randrange(6))]),
                                         m.c.choices(pairs, k=m.c.randrange(5)) if pairs else []],
        "source::claim_id": one("word", "word"),
        "source::claim_dated_id": one("word", "word", "day"),
        "source::claim_detail_id": one("word", "word"),
        "source::claim_key_id": one("word", "value"),
        "source::ofx_account": one("account", "text", "text"),
        "source::series_suffix": lambda m: [m.c.choice(["as is", "lower"]), m.c.choice([None, m.word()]),
                                            m.c.choice([None, m.word()])],
        "source::loinc_series": one("word"),
        "source::pdf_loinc_series": lambda m: [m.word(), m.c.choice([None, m.word()])],
        "source::name_unit_series pdf": one("word", "word"),
        "source::name_unit_series csv": one("word", "word"),
        "source::file_print": one("hexed"),
        "source::pdf_file_id": one("hexed"),
        "source::fhir_id": lambda m: [m.c.choice(["", "https://ehr.invalid/fhir", "urn:made up"]),
                                      m.c.choice(["", "Observation", m.word()]), m.value()],
        "source::fhir_identifier_id": lambda m: [m.word(), m.value(), m.value()],
        "source::fhir_labitem_id": lambda m: [m.day(), m.c.choice([None, m.word()])],
        "source::fhir_labday_id": one("day"),
        "source::fhir_content_id": lambda m: [m.key(), m.c.randrange(1, 12)],
        "source::fhir_presented_id": lambda m: [m.key(), m.c.randrange(1, 12)],
        "source::fhir_series": lambda m: [m.c.choice(["", "http://loinc.org|1-2", m.word()]), m.word()],
        "source::fhir_number_text": lambda m: [m.value()],
        "source::ccda_id": lambda m: [m.word(), m.word(), m.c.choice(["", "UNK"])],
        "source::ccda_stay_id": one("key"),
        "source::document_key": one("hexed"),
        "source::ccda_series": one("word", "word", "word"),
        # source.rs, epic_visit_id, of an empty key: "gives an empty one: the caller stores none"; none is generated
        "source::epic_visit_id": lambda m: [m.c.choice(["visit", "stay", "lab", "med"]),
                                            m.c.choice(["ccda:1^a", "ccda:1^a:stay", "epic-mychart:x",
                                                        "ccda:" + m.text()])],
        "source::epic_last_id": one("key"),
        "source::epic_labday_id": one("day", "word"),
        "source::epic_document_id": one("word"),
        "source::epic_component_series": one("value"),
        "source::epic_name_series": one("word"),
        "source::carespace_labitem_id": one("day", "word"),
        "source::carespace_labday_id": one("day"),
        "source::carespace_document_id": one("word"),
        "source::carespace_series": lambda m: [m.c.random() < .5, m.word()],
        "source::pdf_result_id": lambda m: [m.c.choice(["quest", m.word()]), m.c.choice(["", "SP 1", m.word()]),
                                            m.word()],
        "source::pdf_repeat_id": one("key", "when", "word"),
        "source::pdf_labday_id": one("day"),
        "source::csv_labday_id": one("day"),
        "source::is_day_key": one("key"),
        "source::is_record_key": one("key"),
        "source::is_plain_key": one("key"),
        "source::named_key": one("key", "word"),
        "source::said_source": lambda m: [m.c.choice([
            {"ver": {"server": "#".join(m.c.choice(["a", " ", "", "https://ehr.invalid/fhir", m.text()])
                                        for _ in range(m.c.randrange(2, 5))), "source": m.word()}},
            {"ver": {"server": m.value()}}, {"ver": {"source": m.value()}},
            {"ver": {"server": m.value(), "source": m.word()}}, {"ver": m.value()}, m.value()])],
        "names::unit_for": lambda m: [m.c.choice([*canons(), m.word()]),
                                      m.c.choice([m.unit() or "", m.word(), "mEq/L", "% meq/l", "secsecs"])],
        "names::test_of": lambda m: [m.c.choice([None, "", m.word()]), m.word()],
        "names::split_for": lambda m: [m.c.choice([*canons(), *lab_words()[0]]), m.unit() or ""],
        "names::LabNames::canonical": lambda m: [name := m.lab_name(), m.loinc(), m.reported(name)],
        "names::LabNames::read": lambda m: [m.lab_name(), m.loinc()],
        "names::LabNames::loinc_of": lambda m: [name := m.lab_name(), m.reported(name)],
        "names::LabNames::learned": lambda m: [m.c.choice([m.lab_name(), m.learned()])],
        "names::LabNames::series": lambda m: [name := m.lab_name(), m.loinc(),
                                              [m.panel() for _ in range(m.c.randrange(3))],
                                              m.c.choice([None, m.panel()]), m.reported(name)],
        "names::LabNames::specimen_said": lambda m: [m.lab_name(), [m.panel() for _ in range(m.c.randrange(3))],
                                                     m.c.choice([None, m.panel()])],
        "names::LabNames::resolve": lambda m: [name := m.lab_name(), m.unit() or "", m.word(),
                                               [[m.c.choice([name, name.lower(), m.lab_name()]), m.unit() or ""]
                                                for _ in range(m.c.randrange(4))], m.reported(name)],
        "names::SeriesUnits::unit": lambda m: [[[m.c.choice("aAb"), m.unit() or ""] for _ in range(m.c.randrange(4))],
                                               m.c.choice("aAb")],
        "units::is_unit": lambda m: [m.c.choice([m.after(), m.unit() or "", m.text(12)]), m.c.randrange(2) == 0],
        "units::same_unit": lambda m: [a := m.unit() or "", m.c.choice([a, a.upper(), m.unit() or "", m.after()]),
                                       m.c.choice([*canons(), "", m.lab_name()])],
        "units::after_number": lambda m: [m.after(), m.c.choice(["", m.unit() or ""]), m.c.randrange(4) == 0,
                                          m.c.choice([*canons(), "", m.lab_name()])],
        "marks::edit_target": one("key"),
        "marks::cost_mark": one("key"),
        "marks::point_key": lambda m: [m.series(), m.point()],
        "marks::pair_hash": lambda m: [m.c.choice(["a", "pt\x1fk\x1f5", "\uffff", "\U00010000", m.text()])
                                       for _ in range(2)],
        "marks::keys_for": lambda m: [x for one in [m.c.choice(["a", "pt\x1fk\x1f5", m.text()])] for _ in "ab"
                                      for x in (m.c.choice([one, one, "a", m.text()]),
                                                m.c.choice([None, 1, 2, -1, 2 ** 40]))],
        "marks::lab_map": lambda m: [m.c.choice(["fhir", "csv", "pdf-labs", "\u03b2"]), m.word(), m.unit() or "",
                                     m.c.choice(["", " 718-7 ", "\x1f", "1-2", m.text(4)]),
                                     m.c.choice([None, 1, 0, 2 ** 40])],
        "marks::unit_choice": lambda m: [m.word(), m.c.choice([None, "", " ", " 718-7\x1f", "1-2", m.text(4)]),
                                         m.unit() or ""],
        "marks::csv_map": lambda m: [[m.c.choice([m.word(), "x" * 199 + "\U0001f600yz"])
                                      for _ in range(m.c.randrange(6))]],
        "marks::look": lambda m: [m.c.choice(["event", "paid", "date", "date-pt", "date-lab", "unit", "payment"]),
                                  m.fields()],
        "timed::workout": lambda m: [m.when(), m.when(), m.c.choice(["HKWorkoutActivityTypeRunning", "", "a|b",
                                                                      m.text()])],
        "timed::ecg": lambda m: [m.c.choice(["ecg", "rhythm"]), m.when()],
        "timed::dose_holds_replacement": lambda m: [m.c.choice([m.value(), "a\ufffd", "x" * 299 + " \ufffd"]),
                                                    m.c.choice([m.value(), "\ufffd"]), m.value()],
        "timed::record_id": lambda m: [m.c.choice(["glucose", "period", "flow"]), m.value(), m.value()],
        "timed::receiver_id": lambda m: [m.c.choice(["sleep", "ex", "heart_rate"]),
                                         m.c.choice([m.c.choice(keys_timed.UUIDS), m.word()]), m.word()],
        "timed::glucose_hae_id": lambda m: [m.when()],
        "timed::hae_time_id": lambda m: [m.value(), m.when()],
        "timed::hae_night_id": lambda m: [m.value(), m.value(), m.when()[:10]],
        "timed::app_dose": lambda m: [m.value(), m.value(), m.when(), m.value()],
        "marks::shown": lambda m: [m.fields()],
        "marks::rows_held": lambda m: [{"rows": [[m.value()] for _ in range(m.c.randrange(4))],
                                        "keys": m.c.choice([None, m.fields()])}],
        "prints::export_named": lambda m: [m.c.choice(["record", "appointment", "problem", "relative", "series", "ecg"]),
                                          m.entry()],
        "prints::family_entry": one("entry"),
        "prints::emergency_item": lambda m: [m.c.choice(["conditions", "allergies", "contacts.phone", ""]), m.text(20)],
        "prints::row_print": lambda m: [(row := m.entry()),
                                        m.c.sample(sorted(row), m.c.randrange(len(row) + 1))
                                        if isinstance(row, dict) else []],
        "prints::rules_print": lambda m: [[m.rule() for _ in range(m.c.randrange(3))]],
        "prints::config_print": one("text"),
        "prints::cookie_suffix": one("word"),
        "prints::offsite_target": lambda m: [m.c.choice(["s3", "webdav"]), "https://storage.invalid",
                                             m.c.choice(["", "made-up", "a|b"]), m.word()],
        "prints::export_ids": lambda m: [m.c.choice([1, 2, 0]), m.c.choice([keys_prints.CREATED, None]),
                                         (asked := [[m.c.choice(["Patient", "Coverage", "Coverage|a"]),
                                                     *(m.c.choice([None, True, 0, 1, 5.0, 1e16, "", "a", "a|2", "2",
                                                                   "\u03b2\u2082", ["x", "it's"], {"a": 1.5}])
                                                       for _ in range(m.c.randrange(3)))]
                                                    for _ in range(m.c.randrange(1, 4))]) + asked],
        "prints::export_party": lambda m: [m.c.choice([1, 2]), m.c.choice([keys_prints.CREATED, None]),
                                           m.c.choice(["Device", "Organization", "Location"]), m.value(), m.more()],
        "prints::export_bundle": lambda m: [m.c.choice([1, 12]), keys_prints.CREATED,
                                            m.c.choice(["", keys_prints.CREATED, m.word()])],
        # the other labels' texts are made by marks::point_key, lab_map, unit_choice and csv_map above
        "lookup::lookup": lambda m: m.c.choice([
            ["EditTarget", m.key()], ["CostMark", m.key()],
            ["SameResult", "\x1e".join(sorted(m.c.choice(["a", "b", m.text()]).replace("\x1e", "") for _ in "ab"))],
            ["Look", "\x1e".join([m.c.choice(["event", "unit"]), *(m.text().replace("\x1e", "") for _ in "ab")])]]),
        "lookup::SourceKeys::hash": one("key"),
        "lookup::SourceKeys::search": one("key"),
        "lookup::DocumentBytes::of": one("hexed"),
        "lookup::CalendarIds::uid": lambda m: [f"{m.c.choice([0, 1, 12, 10 ** 20])}|{m.word()}"],
        "lookup::CalendarIds::tag": one("key"),
        "lookup::payment_account_key": say(["1", "2", "10", "42", str(2 ** 63 - 1), str(10 ** 30)]),
        "lookup::file_name": lambda m: [m.c.choice([CURRENT, OLDER]).hex(), m.c.choice([m.word(), "1/labs/a.pdf"])],
        "medication::med_key": lambda m: [m.medication()],
    }
    for name in "name_norm even_header unit_plain unit_ident unit_norm unit_key unit_split".split():
        g[f"names::{name}"] = lambda m: [m.c.choice([m.word(), m.unit() or "", m.text(20)])]
    for name in FLOATS:
        g[f"source::{name} floats"] = g[f"source::{name}"]
    return g


# the source keys that take a number. A FHIR import reads one as it is written (Decimal); CareSpace and what a person
# types give a plain float, which a call whose name ends " floats" is read as, on both sides
FLOATS = ("hash_a hash_b hash_c manual_key build_key build_day_key rule_key payment_key claim_keys claim_key_id "
          "epic_component_series said_source").split()
# the calls with many branches get more rows than the rest, and the one-line ones fewer
MORE = ("source::payment_key source::said_source source::fhir_id source::fhir_identifier_id source::claim_keys "
        "source::unique names::unit_for names::unit_ident names::unit_norm names::unit_key names::unit_split "
        "names::name_norm medication::med_key marks::point_key timed::app_dose prints::row_print "
        "prints::export_ids lookup::lookup").split()
FEWER = ("source::ccda_stay_id source::epic_labday_id source::epic_document_id source::fhir_labday_id "
         "source::carespace_labday_id source::carespace_document_id source::pdf_labday_id source::csv_labday_id "
         "source::pdf_repeat_id source::claim_detail_id prints::config_print prints::cookie_suffix "
         "lookup::CalendarIds::tag lookup::payment_account_key").split()


def _weight(name):
    name = name.removesuffix(" floats")
    return 8 if name in MORE else 1 if name in FEWER else 3


def fixed():
    """(a call's name, its arguments): the edges, in every seed's input"""
    forms, _, under = medication_words()
    for unit in unit_spellings():
        for name in ("unit_ident", "unit_norm", "unit_key", "unit_split"):
            yield f"names::{name}", [unit]
    for canon in canons():
        for unit in ("mEq/L", "MEQ / L", "% meq/l", "seconds", "secs", "secsecs", "%", "g/dL"):
            yield "names::unit_for", [canon, unit]
    for word in under:
        yield "medication::med_key", [f"Albuterol 90 mcg/{word} 200"]
        yield "medication::med_key", [f"Made 5 mg/{word} other 10 mg"]
        yield "medication::med_key", [f"Made 5 mg-{word} 10"]
    for word in forms:
        yield "medication::med_key", [f"Made {word}"]
        yield "medication::med_key", [f"{word} Made {word} 5"]
    for server in ("a#b#c", "#a#b", " a #b", "a# #c", "##"):
        yield "source::said_source", [{"ver": {"server": server}}]
        yield "source::said_source", [{"ver": {"server": server, "source": "Made Up"}}]
    for key in ("a:b:c:d:h:", "a:b:h:0123456789abcdef", "x:y:z:hh:", "\x1c\x1d\x1e\x1f", "\x1c", "\x1f \x1d", ":h:"):
        for name in ("epic_last_id", "is_day_key", "is_record_key", "is_plain_key", "ccda_stay_id"):
            yield f"source::{name}", [key]
        yield "source::named_key", [key, "a#b"]
    for amount in AMOUNTS:
        yield "source::payment_key", [{"amount": amount}]
        yield "source::payment_key floats", [{"amount": amount}]
    for text in ("ab cd", "ab cd ef", "\U0001F600" * 6, "e\u0301" * 5, "  a  \x1c b ", "x" * 81):
        for most in (0, 1, 2, 3, 5, 80):
            yield "source::payment_text", [text, most]
    start = keys_timed.TIMES[0]
    for name in ("x" * 299, "x" * 300, "x" * 301, "x" * 299 + " y", "\U0001F600" * 301, "\u0130" * 300):
        yield "timed::app_dose", [name, None, start, None]
        yield "timed::app_dose", ["", name, start, None]
    for point in (None, 5, {}, [], [None], ["2026-01-02"]):
        yield "marks::point_key", [{}, point]


def written(value):
    """value as JSON, a Raw number as it is written"""
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)}: {written(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(map(written, value)) + "]"
    return json.dumps(value)


def generate(seed, count=CALLS):
    """count calls, (the call's name, its arguments as written), the same for the same seed: one of each call, then the
    edges of fixed(), then each call as often as its weight"""
    make, gens = Make(random.Random(seed)), _generators()
    names = sorted(gens)
    turns = [name for name in names for _ in range(_weight(name))]

    def said_as(name, args):
        text = written(args)
        if not name.startswith("source::"):
            text = json.dumps(json.loads(text))   # one spelling: only a source key prints a number as written
        return name, text

    out = [said_as(name, gens[name](make)) for name in names]
    out += [said_as(name, args) for name, args in fixed()]
    out += [said_as(name, gens[name](make)) for name in (turns[n % len(turns)] for n in range(count - len(out)))]
    return out[:count]


# ---------------------------------------------------------------- the two sides

def gave(value):
    return ("ok", json.dumps(value, sort_keys=True))


REFUSED = ("refused",)
UNREADABLE = ("unreadable",)
REFUSALS = (ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError)


def _ask(function, *args):
    try:
        return gave(function(*args))
    except REFUSALS:
        return REFUSED


def _direct():
    """call name -> the server's function, for those no table's maker has to be asked for"""
    from server import calendar, crossmatch, crypto, doc_sha, edits, jobs, lookmarks, medications, notify, oop, records
    from server import security, units
    from server.importers import common, csv_labs
    from pycompat_tables import keys_names

    def lookup(label, text):
        if label == "EditTarget":
            return edits.target_hash(text)
        if label == "CostMark":
            return oop.target_hash(text)
        if label == "SameResult":
            return crossmatch.pair_hash(*text.split("\x1e"))
        return lookmarks.ref(*text.split("\x1e"))

    def reading(function):
        """function, its last argument the names read as reported"""
        def call(*args):
            with common.as_reported(args[-1]):
                return function(*args[:-1])
        return call

    def file_name(key, text):
        held = crypto.keyring._handed
        crypto.keyring.hand_over([bytes.fromhex(key)])
        try:
            return crypto.keyed_name(text)
        finally:
            crypto.keyring.hand_over(held)

    return {
        "names::name_norm": common.name_norm, "names::unit_ident": common.unit_ident,
        "names::unit_norm": common.unit_norm, "names::unit_key": common.unit_key,
        "names::unit_split": common.unit_split, "names::unit_for": common.unit_for,
        "names::even_header": csv_labs.even_header, "names::unit_plain": csv_labs._unit_key,
        "names::test_of": lambda asked, name: units.test_of(keys_names.series(asked, name)),
        "medication::med_key": medications.med_key,
        "lookup::lookup": lookup,
        "lookup::SourceKeys::hash": lambda key: records._hash(records._key_secret(None), key),
        "lookup::SourceKeys::search": lambda key: records.key_hashes(None, [key]).get(key),
        "lookup::DocumentBytes::of": lambda hexed: doc_sha.of_bytes(None, bytes.fromhex(hexed)),
        "lookup::CalendarIds::uid": lambda text: calendar._uid(calendar._uid_secret(None), *text.split("|", 1)),
        "lookup::CalendarIds::tag": lambda key: notify._refill_tag(None, key),
        "lookup::payment_account_key": lambda pid: jobs._account_key(None, int(pid)),
        "lookup::file_name": file_name,
        "marks::keys_for": crossmatch.keys_for,
        "names::split_for": common._split_for,
        "names::LabNames::canonical": reading(common.canonical_lab),
        "names::LabNames::read": common.canonical_lab,
        "names::LabNames::loinc_of": reading(common.loinc_of),
        "names::LabNames::learned": lambda name: common.learned_alias().get(name),
        "names::LabNames::series": reading(
            lambda name, loinc, panels, specimen: common.series_name(name, loinc, *panels, specimen=specimen)),
        "names::LabNames::specimen_said": lambda name, panels, specimen:
            common.specimen_said(name, *panels, specimen=specimen),
        "names::LabNames::resolve": reading(
            lambda name, unit, org, series: common.resolve_name(name, unit, org, {n: {"unit": u} for n, u in series})),
        "names::SeriesUnits::unit": lambda series, name: dict(series).get(name),
        "units::is_unit": csv_labs._is_unit,
        "units::same_unit": csv_labs._same_unit,
        "units::after_number": csv_labs._after_number,
        "security": security,
    }


def _from_maker(module, calls):
    """The answers of a table's maker, given the calls as its rows"""
    wanted = [(name.split("::")[1], text) for name, text in calls]
    rows = module.rows
    module.rows = lambda chance: ((name, json.loads(text)) for name, text in wanted)
    try:
        said = {}
        for line in module.lines():
            name, args, result = line.split("\t")
            said[name, args] = REFUSED if result == "!" else gave(json.loads(result))
    finally:
        module.rows = rows
    return [said[one] for one in wanted]


def python_answers(calls):
    """What Python gives for each call, under the made-up pepper"""
    made = keys_source.functions(keys_source.server(), keys_source.Source())
    direct = _direct()
    security, decimal = direct.pop("security"), keys_source.server()["fhir"].Decimal
    out = [None] * len(calls)
    makers = {"marks": keys_marks, "timed": keys_timed, "prints": keys_prints}
    grouped = {}
    held = security._pepper
    try:
        security.set_pepper(PEPPER)
        for at, (name, text) in enumerate(calls):
            module = name.split("::")[0]
            if name in direct:
                out[at] = _ask(direct[name], *json.loads(text))
            elif module == "source":
                plain = name.endswith(" floats")
                out[at] = _ask(made[name.split("::")[1].removesuffix(" floats")],
                               *json.loads(text, parse_float=float if plain else decimal))
            else:
                grouped.setdefault(module, []).append(at)
    finally:
        security.set_pepper(held)
    for module, places in grouped.items():
        for at, answer in zip(places, _from_maker(makers[module], [calls[at] for at in places])):
            out[at] = answer
    return out


def build():
    """Builds the Rust example and gives where it is"""
    r = subprocess.run([run_tests.find_cargo(), "build", "--release", "--locked", "-p", "records", "--example",
                        "parity", "--message-format=json-render-diagnostics"],
                       cwd=os.path.join(ROOT, "crates"), stdout=subprocess.PIPE, text=True)
    if r.returncode:
        raise RuntimeError("the Rust example didn't build")
    for line in r.stdout.splitlines():
        message = json.loads(line)
        if message.get("reason") == "compiler-artifact" and message["target"]["name"] == "parity":
            return message["executable"]
    raise RuntimeError("cargo built no parity example")


def run_rust(exe, args=(), stdin=""):
    r = subprocess.run([exe, *args], input=stdin.encode("utf-8"), capture_output=True, timeout=600)
    if r.returncode:   # (what it printed isn't shown: it may hold what was asked)
        raise RuntimeError(f"the Rust side stopped, exit {r.returncode}")
    return r.stdout.decode("utf-8").split("\n")[:-1]


def rust_answers(exe, calls):
    """What Rust gives for each call"""
    lines = run_rust(exe, stdin="".join(f'{{"fn": {json.dumps(name)}, "args": {text}}}\n' for name, text in calls))
    if len(lines) != len(calls):
        raise RuntimeError(f"the Rust side answered {len(lines)} of {len(calls)} calls")
    out = []
    for line in lines:
        said = json.loads(line)
        out.append(gave(said["ok"]) if "ok" in said else REFUSED if said["error"] == "refused" else UNREADABLE)
    return out


def differences(calls, python, rust):
    """{call's name: the row numbers, counted from 1 within that name, where the two don't agree}. A line Rust can't
    read is a difference too."""
    seen, out = {}, {}
    for (name, _), one, other in zip(calls, python, rust, strict=True):
        seen[name] = row = seen.get(name, 0) + 1
        if one != other or other == UNREADABLE:
            out.setdefault(name, []).append(row)
    return out


def said(found):
    """differences() in words: the function and the row numbers, never a value"""
    return "; ".join(f"{name}: {len(rows)} differ, rows {', '.join(map(str, rows[:5]))}"
                     for name, rows in sorted(found.items()))


# ---------------------------------------------------------------- the sealed formats

def pattern(size):
    return (bytes(range(251)) * (size // 251 + 1))[:size]


def field_text(size):
    piece = "abc \"\\\n\0\u00e9\u03b2\u2082\u2028\U0001F600"
    return (piece * (size // len(piece) + 1))[:size]


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _kid(key):
    return hashlib.sha256(key).digest()[:4]


def _ids(keys):
    return ",".join(_kid(k).hex() for k in keys)


def _envelope_said(keys, writer, updated):
    return _sha(f"{_ids(keys)}|{writer}|{updated}".encode())


def _phone_said(file_key, keys, updated, password):
    return _sha(f"{_ids([file_key])}|{_ids(keys)}|{updated}|{password}".encode())


def contents(reseal):
    """{file name: the SHA-256 of what it holds, or for passwords.json each row's "matches, stale"}: what either side
    writes, with reseal the files one seals with the older key for the other to seal again"""
    out = {}
    for size in SIZES:
        sha = _sha(pattern(size))
        for kind in ("sge", "sgs", "file", "copy", "sgeold", "sgsold"):
            out[f"{kind}-{size}.bin"] = sha
        if reseal:
            out[f"reseal-sge-{size}.bin"] = out[f"reseal-sgs-{size}.bin"] = sha
    for size in FIELD_SIZES:
        out[f"field-{size}.txt"] = _sha(field_text(size).encode())
    out["envelope.bin"] = _envelope_said([CURRENT, OLDER], WRITER, WRITTEN)
    out["words.txt"] = _sha(PHRASE)
    out["phone-open.bin"] = _phone_said(FILE_KEY, [CURRENT, OLDER], WRITTEN, "")
    out["phone-locked.bin"] = _phone_said(FILE_KEY, [CURRENT, OLDER], WRITTEN, PHONE_PASSWORD)
    return out


class _Keys:
    """The keys handed to server.crypto, and the made-up pepper set, for as long as this lasts"""

    def __init__(self, keys):
        self.keys = keys

    def __enter__(self):
        from server import crypto, security
        self.held = crypto.keyring._handed, security._pepper
        crypto.keyring.hand_over(self.keys)
        security.set_pepper(PEPPER)
        return crypto

    def __exit__(self, *exc):
        from server import crypto, security
        crypto.keyring.hand_over(self.held[0])
        security.set_pepper(self.held[1])


def wordlist(folder):
    with open(os.path.join(ROOT, "server", "wordlist", "eff-large.txt"), "rb") as f:
        _put(folder, "wordlist", f.read())


def _put(folder, name, data):
    with open(os.path.join(folder, name), "wb") as f:
        f.write(data)


def _get(folder, name):
    with open(os.path.join(folder, name), "rb") as f:
        return f.read()


def write_sealed(folder):
    """Every format as Python writes it, into folder; passwords.json's rows are [stored, typed]"""
    from server import atrest, offsite, phone_backup, security
    wordlist(folder)
    with _Keys([CURRENT, OLDER]) as crypto:
        at = lambda name: os.path.join(folder, name)   # noqa: E731

        def stream(name, data, key):
            with crypto.StreamWriter(at(name), key=key) as w:
                w.write(data)

        for size in SIZES:
            data = pattern(size)
            _put(folder, f"sge-{size}.bin", crypto.seal(data))
            stream(f"sgs-{size}.bin", data, CURRENT)
            crypto.write_file(at(f"file-{size}.bin"), data)
            with tempfile.TemporaryDirectory() as tmp:
                source = os.path.join(tmp, "sanguity-backup-20261211-030000.tar.gz")
                _put(tmp, os.path.basename(source), data)
                offsite.seal_file(source, at(f"copy-{size}.bin"), CURRENT)
            # sealed with the older key: two sealed again here, two left for Rust to
            for prefix, again in (("", True), ("reseal-", False)):
                old = f"{prefix}sge{'old' if again else ''}-{size}.bin"
                _put(folder, old, crypto.seal(data, key=OLDER))
                streamed = f"{prefix}sgs{'old' if again else ''}-{size}.bin"
                stream(streamed, data, OLDER)
                if again:
                    atrest._reseal(at(old), False)
                    atrest._reseal(at(streamed), True)
        for size in FIELD_SIZES:
            _put(folder, f"field-{size}.txt", crypto.enc(field_text(size)).encode())
        _put(folder, "envelope.bin", offsite.seal_envelope(PHRASE, [CURRENT, OLDER], WRITER, WRITTEN))
        _put(folder, "words.txt", " ".join(offsite.words_of(PHRASE)).encode())
        for name, password in (("open", None), ("locked", True)):
            _put(folder, f"phone-{name}.bin",
                 phone_backup._keys_part(FILE_KEY, [CURRENT, OLDER], WRITTEN,
                                         password and phone_backup._form(PHONE_TYPED)))
        rows = []
        for typed in PASSWORDS:
            stored = security.hash_password(typed)
            rows += [[stored, typed], [stored, typed + "x"]]
        _put(folder, "passwords.json", json.dumps(rows).encode())


def read_resealed(folder, name):
    """What Python reads of a file that should now be sealed with the current key alone, or None"""
    try:
        with _Keys([CURRENT]) as crypto:
            data = _get(folder, name)
            if data[:4] == crypto.STREAM:
                return _sha(b"".join(crypto.iter_file(os.path.join(folder, name), keys={_kid(CURRENT): CURRENT})))
            return _sha(crypto.unseal(data, keys={_kid(CURRENT): CURRENT}))
    except (OSError, ValueError, crypto.KeyError_):
        return None


def _read(folder, name):
    from server import offsite, phone_backup
    from server import crypto
    path, current = os.path.join(folder, name), {_kid(CURRENT): CURRENT}
    kind = re.split(r"[-.]", name)[0]
    if kind in ("sge", "sgeold"):
        return _sha(crypto.unseal(_get(folder, name), keys=current))
    if kind in ("sgs", "sgsold"):
        return _sha(b"".join(crypto.iter_file(path, keys=current)))
    if kind == "file":
        # read_file gives back what was never sealed as it is, so the magic is looked for first
        assert _get(folder, name)[:4] == crypto.MAGIC
        return _sha(crypto.read_file(path))
    if kind == "field":
        text = _get(folder, name).decode("ascii")
        assert text.startswith(crypto.FIELD)
        return _sha(crypto.dec(text).encode())
    if kind == "copy":
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "opened")
            offsite.unseal_file(path, dest, [CURRENT])
            return _sha(_get(tmp, "opened"))
    if kind == "envelope":
        d = offsite.open_envelope(_get(folder, name), PHRASE)
        return _envelope_said(d["keys"], d["writer"], d["updated"])
    if kind == "words":
        return _sha(offsite.entropy_of(_get(folder, name).decode("utf-8")))
    held, form = phone_backup._open_part(_get(folder, name), PHONE_TYPED if name == "phone-locked.bin" else None)
    return _phone_said(held["file"], held["keys"], held["updated"], form or "")


def read_sealed(folder):
    """{file name: as contents() has it, or None where Python refuses it} of what Rust wrote into folder"""
    out = {}
    from server import offsite, phone_backup
    with _Keys([CURRENT]) as crypto:
        for name in sorted(os.listdir(folder)):
            if name in ("wordlist", "passwords.json"):
                continue
            try:
                out[name] = _read(folder, name)
            except (AssertionError, OSError, ValueError, crypto.KeyError_, offsite.Refused, offsite.WrongPhrase,
                    offsite.PhraseError, phone_backup.CannotRestore):
                out[name] = None
    return out


def check_passwords(folder):
    """For each password Rust hashed: whether Python takes it, refuses another, and would hash it again"""
    from server import security
    out = []
    with _Keys([CURRENT]):
        for stored, typed in json.loads(_get(folder, "passwords.json")):
            out.append((typed, security.verify_password(stored, typed), security.verify_password(stored, typed + "x"),
                        security.needs_rehash(stored)))
    return out


# ---------------------------------------------------------------- what isn't valid or current

UNKNOWN = hashlib.sha256(b"made-up key 2").digest()
# (words of a server's refusal, the kind it is)
KINDS = (("Not an encrypted", "!notsealed"), ("isn't", "!unknown"), ("integrity", "!damaged"))


def _kind(error, blob):
    """The kind of server.crypto's refusal of blob (whole-sealed bytes or a stream)"""
    from server import crypto
    # not in DIFFERENCES: one cut inside its head is damaged to the vault (stream.rs's refusal(), seal.rs), while Python
    # says an unknown key, or no stream. That much alone: both still refuse it
    if len(blob) < {crypto.MAGIC: 8, crypto.STREAM: 19}.get(blob[:4], 0):
        return "!damaged"
    return next((kind for words, kind in KINDS if words in str(error)), "!damaged")


def _altered(chance, data, marks=()):
    """data cut short at each mark and at places of the seed's, with a byte changed, and with one more"""
    cuts = {n for n in (*marks, 0, 3, 4, 8, len(data) - 1) if 0 <= n < len(data)}
    cuts |= {chance.randrange(len(data)) for _ in range(4)}
    yield data
    yield from (data[:n] for n in sorted(cuts))
    for at in sorted({0, 4, len(data) - 1, *(chance.randrange(len(data)) for _ in range(4))}):
        yield data[:at] + bytes([data[at] ^ 1]) + data[at + 1:]
    yield data + b"\0"


class _Cases:
    """The calls on sealed input and what Python says of each: its answer, as JSON, or a kind of refusal"""

    def __init__(self, folder):
        self.folder, self.calls, self.python = folder, [], []

    def add(self, name, args, said):
        self.calls.append((f"sealed::{name}", json.dumps(args)))
        self.python.append(gave(said))

    def file(self, data):
        """(Python's path, Rust's) of a file of these bytes, each side's own"""
        paths = [os.path.join(self.folder, f"{side}-{len(self.calls)}") for side in ("py", "rs")]
        for path in paths:
            with open(path, "wb") as f:
                f.write(data)
        return paths


def _sealed_data(c, chance, crypto):
    """Whole-sealed bytes, streams and fields: whole, damaged, of an unknown key, and plain"""
    from server import atrest
    keys = {_kid(k): k for k in (CURRENT, OLDER)}

    def said(function, blob):
        try:
            return function(blob)
        except crypto.KeyError_ as e:
            return _kind(e, blob)

    def stream(data, key, chunk=16):
        path = os.path.join(c.folder, "writing")
        with crypto.StreamWriter(path, chunk=chunk, key=key) as w:
            w.write(data)
        return _get(c.folder, "writing")

    data = chance.randbytes(chance.randrange(1, 60))
    plain = [b"", b"S", b"SGE", b"SGS", b"SGE2 made up", b"%PDF-1.4 made up", data]
    whole = [blob for key in (CURRENT, OLDER) for blob in _altered(chance, crypto.seal(data, key=key), (19, 20, 36))]
    whole += [crypto.seal(data, key=UNKNOWN), crypto.seal(b"", key=CURRENT)]
    long = chance.randbytes(chance.randrange(33, 80))
    streams = [blob for key in (CURRENT, OLDER) for blob in _altered(chance, stream(long, key), (18, 19, 35, 51))]
    streams += [stream(long, UNKNOWN), stream(b"", CURRENT), stream(long[:32], OLDER, 32), stream(long, CURRENT, 1)]
    for blob in whole + plain:
        answer = said(lambda b: _sha(crypto.unseal(b)), blob)
        c.add("unseal", [blob.hex()], answer if blob[:4] == crypto.MAGIC else "!notsealed")
        c.add("open", [blob.hex()], said(lambda b: _sha(crypto.unseal(b, keys=keys)), blob))
        c.add("needs", [blob.hex()], crypto.needs_resealing(blob))
    for blob in streams + plain + whole[:2]:
        c.add("stream", [c.file(blob)[1]], said(lambda b: _sha(b"".join(crypto._stream_chunks(io.BytesIO(b), keys))), blob))
    # what isn't sealed, the Rust refuses where Python takes it as it is, but for the person's own export files,
    # which alone go through "original": a sealed file is none of those
    sealed = lambda blob: blob[:4] in (crypto.MAGIC, crypto.STREAM)   # noqa: E731
    for blob in streams + whole + plain:
        ours, theirs = c.file(blob)
        answer = said(lambda _: _sha(crypto.read_file(ours)), blob)
        c.add("original", [theirs], "!Sealed" if sealed(blob) else answer)
        c.add("file", [theirs], answer if sealed(blob) else "!notsealed")
    for blob in streams + whole + plain:   # key rotation: sealed again, or left as it was
        ours, theirs = c.file(blob)
        if not sealed(blob):
            c.add("reseal", [theirs], f"!notsealed:{_sha(blob)}")
            continue
        try:
            atrest._reseal(ours, blob[:4] == crypto.STREAM)
            now = _get(c.folder, os.path.basename(ours))
            answer = f"{_sha(b''.join(crypto.iter_file(ours, keys={_kid(CURRENT): CURRENT})))}:{now[:4].decode()}"
        except crypto.KeyError_ as e:
            answer = f"{_kind(e, blob)}:{_sha(_get(c.folder, os.path.basename(ours)))}"
        c.add("reseal", [theirs], answer)

    text = "made-up \u00e9 " + str(chance.randrange(10 ** 9))
    good = crypto.FIELD + base64.b64encode(crypto._seal(text.encode(), CURRENT)).decode()
    body = good[len(crypto.FIELD):]
    fields = [good, crypto.FIELD + base64.b64encode(crypto._seal(b"older", OLDER)).decode(),
              crypto.FIELD + base64.b64encode(crypto._seal(b"unknown", UNKNOWN)).decode(),
              crypto.FIELD + base64.b64encode(crypto._seal(b"\xff\xfe", CURRENT)).decode(), crypto.FIELD,
              crypto.FIELD + "AAAA", crypto.FIELD + body[:-1], crypto.FIELD + body[:-4], crypto.FIELD + "\u00e9" + body,
              crypto.FIELD + body[:-6] + ("AAAA" if body[-6:-2] != "AAAA" else "BBBB") + body[-2:], text, "", "enc:1",
              "enc:2:" + body, " " + good]
    fields += [good[:chance.randrange(len(good))] for _ in range(6)]
    for field in fields:
        try:
            answer = _sha(crypto.dec(field).encode())
        except crypto.KeyError_ as e:
            answer = _kind(e, crypto.MAGIC + base64.b64decode(field[len(crypto.FIELD):]))
        except ValueError:   # not base64, or not text
            answer = "!damaged"
        c.add("field", [field], answer if field.startswith(crypto.FIELD) else "!notsealed")
        try:
            c.add("field_needs", [field], crypto.field_needs_resealing(field))
        except ValueError:   # DIFFERENCES "A damaged field asked whether it needs resealing": Rust says true
            c.add("field_needs", [field], True)


def _sealed_secrets(c, chance):
    """Password hashes of before and now, tokens, recovery codes and the second step"""
    from argon2 import low_level
    from server import security, twofactor

    def argon(secret, m, t, p):
        return low_level.hash_secret(secret.encode(), chance.randbytes(16), time_cost=t, memory_cost=m, parallelism=p,
                                     hash_len=32, type=low_level.Type.ID).decode("ascii")

    composed = f"made-up cr\u00e8me {chance.randrange(10 ** 9)}"
    apart = unicodedata.normalize("NFD", composed)
    today = security.hash_password(composed)
    stored = [today, argon(composed, 65536, 3, 4), argon(composed, 64, 1, 1),
              security.PEPPERED + argon(security._peppered(composed), 64, 1, 1),
              security.PEPPERED + argon(security._peppered(composed), 19456, 2, 1),
              today.removeprefix(security.PEPPERED), "", "plain", "pepper1:", "$argon2id$", "made-up password"]
    for hashed in stored:
        for typed in (composed, apart, composed + " ", "", chance.choice(["x", composed.upper()])):
            c.add("verify", [hashed, typed], f"{int(security.verify_password(hashed, typed))}"
                                             f"{int(security.needs_rehash(hashed))}")

    for n in range(12):
        token = base64.urlsafe_b64encode(chance.randbytes(chance.randrange(40))).decode()
        token += chance.choice(["", " ", "\u00f6\U0001F511"])
        c.add("token", [token], security.token_hash(token))

    for _ in range(4):
        code = "".join(chance.choice(twofactor._RECOVERY_ALPHABET) for _ in range(8))
        dashed = f"{code[:4]}-{code[4:]}"
        for hashed in (twofactor.recovery_hash(dashed), hashlib.sha256(code.encode()).hexdigest(),
                       "h1:" + "00" * 16, "h1:zz:00", ""):
            # DIFFERENCES "Passwords, recovery codes, second step": no letter outside ASCII is typed but the Kelvin sign
            for typed in (dashed, code, dashed.upper(), f" {code[:4]} \u3000{code[4:]}\n", "-".join(code), code[:-1],
                          code + "2", code.replace("k", "\u212a"), "", code[::-1]):
                try:
                    c.add("recovery", [hashed, typed], twofactor.recovery_matches(hashed, typed))
                except ValueError:   # DIFFERENCES, the same section: where Python raises, Rust says false
                    c.add("recovery", [hashed, typed], False)

    for _ in range(3):
        secret = base64.b32encode(chance.randbytes(chance.choice([10, 20, 32]))).decode().rstrip("=")
        now = chance.randrange(10 ** 9, 2 * 10 ** 9)
        step = now // 30
        for offset in (-2, -1, 0, 1, 2):
            code = twofactor._code(secret, step + offset)
            wide = "".join(chr(0xff10 + int(d)) for d in code)
            for typed, last in ((code, 0), (code, step + offset), (code, step + offset - 1), (wide, 0),
                                (f" {code[:3]}\u00a0{code[3:]}", 0), (code[:-1], 0), (code + "0", 0)):
                c.add("totp", [secret, typed, last, now], twofactor.verify(secret, typed, last, now))


def _sealed_files(c, chance, crypto):
    """Key files, the phone backup's keys' part and its last bytes"""
    from server import phone_backup
    first, second = (base64.b64encode(k).decode() for k in (CURRENT, OLDER))
    short = base64.b64encode(chance.randbytes(31)).decode()
    files = [f"{first}\n", f"{first}\n{second}\n", f"{second}\n{first}\n", f"# made up\n{first}\r\n\r\n{second}",
             f"  {first}  \n", f"{first}\n{first}\n", f"{first[:-3]}\n", f"{short}\n", f"{first}\nnot a key\n", "",
             "# only a comment\n", "\n \n", f" # {second}\n{first}\n", f"# \u00e9\n{first}\n"]
    paths = [c.file(f.encode("utf-8")) for f in files]
    paths.append([os.path.join(c.folder, f"{side}-none") for side in ("py", "rs")])
    for ours, theirs in paths:
        try:
            c.add("keyfile", [theirs], _ids(crypto.Keyring(ours)._read()))
        except crypto.KeyError_ as e:   # (two of Python's words for a file that is there are one kind here)
            c.add("keyfile", [theirs], "!missing" if "No encryption key" in str(e) else "!invalid")

    said = {phone_backup.NEEDS_SAID: "!needs", phone_backup.WRONG_SAID: "!wrong",
            phone_backup.DAMAGED_SAID: "!damaged", phone_backup.NEWER_SAID: "newer", phone_backup.TEST_SAID: "test",
            phone_backup.NOT_OURS_SAID: "notours"}
    form = phone_backup._form(PHONE_TYPED)
    locked = phone_backup._keys_part(FILE_KEY, [CURRENT, OLDER], WRITTEN, form)
    opened = phone_backup._keys_part(FILE_KEY, [OLDER], chance.randrange(10 ** 12), None)
    apart = unicodedata.normalize("NFD", PHONE_PASSWORD)
    tried = [(locked, typed) for typed in (form, PHONE_TYPED, apart, f"\n{apart} ", None, "", " \u3000 ", "short",
                                           "x" * 12, "x" * 257, form.upper(), form.replace("\xdf", "ss"))]
    tried += [(opened, None), (opened, "anything")]
    tried += [(part, form) for part in _altered(chance, locked, (1, 16, 17, 20, 52, 53))]
    tried += [(part, None) for part in _altered(chance, opened, (1, 2))]
    for part, typed in tried:
        try:
            held, password = phone_backup._open_part(part, typed)
            answer = "ok:" + _phone_said(held["file"], held["keys"], held["updated"], password or "")
        except phone_backup.CannotRestore as e:
            answer = said[e.said]
        c.add("phone", [part.hex(), typed], answer)

    magic = phone_backup.MAGIC
    ends = [n.to_bytes(4, "big") + magic for n in (0, 1, 8192, 8193, 0xFFFFFFFF, chance.randrange(2 ** 32))]
    ends += [(5).to_bytes(4, "big") + magic[:-1] + bytes([v]) for v in range(256)]
    ends += [magic, magic[:-1], magic + b"\0", magic.lower(), b"", b"made up, not ours", b"x" * 20 + magic,
             chance.randbytes(12)]
    for end in ends:
        try:
            phone_backup._open_file(io.BytesIO(end), None)
            raise AssertionError("a tail alone opened")
        except phone_backup.CannotRestore as e:
            answer = said[e.said]
            if answer not in ("newer", "test"):   # by the last bytes: the length it says, as _open_file reads it
                length = int.from_bytes(end[-phone_backup.TAIL:][:4], "big")
                answer = "notours"
                if end.endswith(magic):   # a length above the most is one _open_file refuses
                    answer = f"v2 {length}" if length <= phone_backup.KEYS_MOST else "!damaged"
        c.add("trailer", [end.hex()], answer)


def sealed_calls(folder, seed):
    """(calls, Python's answers): input that isn't all valid and current, the same for the same seed but for the nonces
    and salts. The files the Rust side is to read are written into folder."""
    chance, c = random.Random(f"sealed {seed}"), _Cases(folder)
    with _Keys([CURRENT, OLDER]) as crypto:
        _sealed_data(c, chance, crypto)
        _sealed_secrets(c, chance)
        _sealed_files(c, chance, crypto)
    return c.calls, c.python


# ---------------------------------------------------------------- a copy of a data folder

class Refused(Exception):
    """The folder isn't looked at. The message holds nothing of it."""


def _inside(root, path):
    real = os.path.realpath(path)
    return real if os.path.commonpath([root, real]) == root and os.path.isfile(real) else None


def _in_copy(root, stored):
    """Where a file the database names by its path in the install is in the copy, or None"""
    found = re.search(r"(?:^|/)((?:profiles/\d+|build)/.+)$", stored.replace(os.sep, "/"))
    return found and _inside(root, os.path.join(root, found.group(1)))


class _Copy:
    """The calls a copy's rows make: (what is counted, the call, its arguments, what Python gives, what is stored)"""

    def __init__(self, root, db, keys):
        self.root, self.db, self.keys = root, db, keys
        self.items, self.unreadable, self.outside, self.damaged, self.missing = [], 0, 0, 0, []

    def add(self, label, call, args, python, stored=None):
        answer = _ask(python)
        self.items.append((label, call, json.dumps(args), answer, stored))

    def each(self, table, columns, row):
        """row(*values) for every row of table; a row that can't be read is counted, not shown"""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            self.missing.append(table)
            return
        for values in self.db.execute(f"SELECT {columns} FROM {table}"):
            try:
                row(*values)
            except Exception:   # noqa: BLE001 (its words could name what the row holds)
                self.unreadable += 1


def _or_refused(value):
    if value is None:
        raise ValueError("refused")
    return value


def _rows(copy):
    from server import crossmatch, crypto, csvmap, doccat, doc_sha, ecg, edits, family, labmap, lookmarks
    from server import medications, oop, records, unitchoices, uploads
    from server.importers import common
    add, each = copy.add, copy.each

    def dec(value):
        """crypto.dec of a sealed value; a plain one isn't read, and its row is counted so"""
        if value is not None and not (isinstance(value, str) and value.startswith(crypto.FIELD)):
            raise ValueError("not sealed")
        return crypto.dec(value)

    def sealed_file(path):
        if not crypto.file_is_encrypted(path):
            raise ValueError("not sealed")
        return path
    open_ = lambda v: None if v is None else json.loads(dec(v))   # noqa: E731
    text = lambda v: str(v or "")   # noqa: E731
    secret = records._key_secret(None)

    def source_hash(label, key, stored):
        add(label, "lookup::SourceKeys::hash", [key if isinstance(key, str) else ""],
            lambda: records._hash(secret, key), stored)

    def target(label, call, key, stored, python):
        add(label, call, [key], lambda: python(key), stored)

    def med(label, name, stored=None):
        if isinstance(stored, str) and stored.startswith(medications.OWN):
            stored = None
        add(label, "medication::med_key", [text(name)], lambda: medications.med_key(name), stored)

    def event(body, key_hash):
        e = open_(body)
        source_hash("lookup::SourceKeys::hash (events.key_hash)", e.get("key"), key_hash)
        kind, when, title = e.get("k"), e.get("t"), e.get("title")
        add("source::build_key (events)", "source::build_key", [kind, when, title],
            lambda: edits.content_key(kind, when, title))
        add("source::build_day_key (events)", "source::build_day_key", [kind, when, title],
            lambda: edits.day_key(kind, when, title))
        if kind in ("med", "rx"):
            med("medication::med_key (events)", title)

    each("events", "body, key_hash", event)
    each("series", "body, key_hash",
         lambda body, key_hash: source_hash("lookup::SourceKeys::hash (series.key_hash)", open_(body).get("key"),
                                            key_hash))

    series = {}

    def result(series_id, body):
        if series_id not in series:
            row = copy.db.execute("SELECT body FROM series WHERE id=?", (series_id,)).fetchone()
            series[series_id] = open_(row[0])
        s, p = series[series_id], open_(body)
        add("marks::point_key (results)", "marks::point_key", [s, p], lambda: crossmatch.point_key(s, p))

    each("results", "series_id, body", result)

    def catalogue(key, key_hash):
        source_hash("lookup::SourceKeys::hash (doc_catalog.key_hash)", dec(key), key_hash)

    each("doc_catalog", "key, key_hash", catalogue)

    def link(body, doc_hash, rec_hash):
        d = open_(body)
        source_hash("lookup::SourceKeys::hash (doc_links.doc_hash)", d.get("doc"), doc_hash)
        ref = d.get("rec")
        add("lookup::SourceKeys::hash (doc_links.rec_hash)", "copy::rec_hash", [ref],
            lambda: doccat.rec_hash(None, ref), rec_hash)

    each("doc_links", "body, doc_hash, rec_hash", link)

    def edit(t, key, other, other_key):
        target("marks::edit_target (edits.target)", "marks::edit_target", dec(key), t, edits.target_hash)
        if other_key is not None:
            target("marks::edit_target (edits.other)", "marks::edit_target", dec(other_key), other,
                   edits.target_hash)

    each("edits", "target, target_key, other, other_key", edit)
    each("cost_marks", "target, target_key",
         lambda t, key: target("marks::cost_mark (cost_marks.target)", "marks::cost_mark", dec(key), t,
                               oop.target_hash))

    def pair(stored, a, b):
        a, b = dec(a), dec(b)
        add("marks::pair_hash (same_results.pair)", "marks::pair_hash", [a, b],
            lambda: crossmatch.pair_hash(a, b), stored)

    each("same_results", "pair, a_key, b_key", pair)

    def lab(stored, importer, source, pid):
        s = open_(source)
        name, unit, code = text(s.get("name")), text(s.get("unit")), text(s.get("loinc"))
        add("marks::lab_map (labmaps.lookup)", "marks::lab_map", [importer, name, unit, code, pid],
            lambda: labmap.lookup(importer, s.get("name"), s.get("unit"), s.get("loinc"), pid), stored)

    each("labmaps", "lookup, importer, source, profile_id", lab)

    def choice(stored, value):
        v = open_(value)
        test, code, unit = v.get("test"), v.get("loinc"), v.get("unit")
        add("marks::unit_choice (unit_choices.lookup)", "marks::unit_choice",
            [text(test), code if isinstance(code, str) else None, text(unit)],
            lambda: unitchoices.lookup(test, code, unit), stored)

    each("unit_choices", "lookup, value", choice)

    def layout(stored, mapping):
        headers = open_(mapping)["headers"]
        add("marks::csv_map (csv_maps.lookup)", "marks::csv_map", [headers], lambda: csvmap.lookup(headers), stored)

    each("csv_maps", "lookup, mapping", layout)

    def answered(stored, value):
        v = open_(value)
        of, key, other = v["of"], v["key"], v.get("other")
        add("marks::look (look_marks.target)", "copy::look_target", [lookmarks.OF[of], key, other],
            lambda: lookmarks.target(of, key, other), stored)

    each("look_marks", "target, value", answered)

    def document(path, sha):
        real = _in_copy(copy.root, dec(path))
        if not real:   # an install may name a file outside its data folder: nothing outside the copy is read
            copy.outside += 1
            return
        add("lookup::DocumentBytes::of (documents.sha)", "copy::document_sha", [sealed_file(real)],
            lambda: _or_refused(doc_sha.of_file(None, real)), sha or None)

    each("documents", "path, sha", document)

    def upload_file(upload, stored, path):
        rel = dec(path)
        # the data key that was current when the file came: any of the key file's
        def named(key):
            crypto.keyring.hand_over([key])
            try:
                return uploads._key(upload, rel)
            finally:
                crypto.keyring.hand_over(copy.keys)
        key = next((k for k in copy.keys if named(k) == stored), copy.keys[0])
        add("lookup::file_name (upload_files.name)", "copy::upload_name", [key.hex(), str(int(upload)), rel],
            lambda: named(key), stored)

    each("upload_files", "upload_id, name, path", upload_file)

    def profile_lists(meta):
        d = open_(meta) or {}
        pays = (d.get("outOfPocket") or {}).get("payments")
        for p in pays if isinstance(pays, list) else []:
            if isinstance(p, dict):
                bare = {k: v for k, v in p.items() if k != "key"}
                key = p.get("key")
                add("source::payment_key (payments)", "source::payment_key", [bare], lambda: oop.payment_key(bare),
                    re.sub(r":\d+$", "", key) if isinstance(key, str) and key.startswith("pay:h:") else None)
        for x in d.get("familyHistory") or []:
            if isinstance(x, dict):
                bare = {k: v for k, v in x.items() if k != "key"}
                key = x.get("key")
                add("prints::family_entry (familyHistory)", "prints::family_entry", [bare],
                    lambda: family.entry_key(bare), key if isinstance(key, str) and key.startswith("c:") else None)

    each("imports", "meta", profile_lists)

    def entry(body):
        b = open_(body)
        if not b.get("own") and b.get("name"):
            med("medication::med_key (med_entries)", b["name"], b.get("key"))

    each("med_entries", "body", entry)
    for table in ("med_reminders", "med_doses"):
        def line(body, table=table):
            b = open_(body)
            med(f"medication::med_key ({table})", b.get("name"), b.get("med"))
        each(table, "body", line)

    # recordings and notifications, in each profile's sealed watch summaries
    def recordings(value):
        if isinstance(value, dict):
            for name, inner in value.items():
                if name == "ecg" and isinstance(inner, list):
                    yield from (e for e in inner if isinstance(e, dict) and ecg.KEY_RE.match(str(e.get("key"))))
                else:
                    yield from recordings(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from recordings(inner)

    for folder, folders, files in os.walk(os.path.join(copy.root, "profiles")):
        folders.sort()
        if "watch" not in os.path.relpath(folder, copy.root).split(os.sep) or os.path.basename(folder) == "ecg":
            continue
        for name in sorted(files):
            path = _inside(copy.root, os.path.join(folder, name))
            if not path or not name.endswith((".json", ".json.gz")):
                continue
            try:
                data = crypto.read_file(sealed_file(path))
                found = list(recordings(json.loads(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)))
                for e in found:
                    kind = "ecg" if e.get("type") == "ecg" else "rhythm"
                    start = datetime.datetime.fromisoformat(e["start"])
                    add("timed::ecg (watch)", "timed::ecg", [kind, e["start"]], lambda: ecg.key(kind, start),
                        e.get("key"))
            except Exception:   # noqa: BLE001
                copy.unreadable += 1


def keys(folder, exe, key_file=None):
    """({what is counted: [rows, differences, not as stored]}, the _Copy, which counts what wasn't compared) of a
    stopped copy"""
    from server import atrest, crypto, security
    root = os.path.realpath(folder)
    database = os.path.join(root, "sanguity.db")
    if not os.path.isfile(database):
        raise Refused("there is no sanguity.db in it")
    if not _inside(root, database) or os.path.islink(database):   # a link could lead to a database in use
        raise Refused("its sanguity.db is a link, not a copy")
    if any(os.path.lexists(database + end) for end in ("-wal", "-shm", "-journal")):
        raise Refused("its database has a -wal, -shm or -journal file: the app is running on it, or didn't stop "
                      "cleanly. Give a copy made with the app stopped.")
    key_file = key_file or os.path.join(root, "data_key")
    try:
        held_keys = crypto.Keyring(key_file)._read()
    except crypto.KeyError_:
        raise Refused("its key file can't be read (--key-file)") from None
    if len(set(held_keys)) != len(held_keys):
        raise Refused("its key file holds a key twice: take one of the two lines out of a copy of it")
    held = crypto.keyring._handed, security._pepper
    db = sqlite3.connect(f"file:{urllib.parse.quote(database)}?mode=ro&immutable=1", uri=True)
    try:
        crypto.keyring.hand_over(held_keys)
        try:
            row = db.execute("SELECT v FROM meta WHERE k='pepper'").fetchone()
            pepper = atrest.read_pepper(row[0])
        except (crypto.KeyError_, ValueError, TypeError, sqlite3.Error):
            raise Refused("its pepper can't be read with that key file") from None
        security.set_pepper(pepper)
        copy = _Copy(root, db, held_keys)
        _rows(copy)
    finally:
        db.close()
        crypto.keyring.hand_over(held[0])
        security.set_pepper(held[1])
    # handed over on standard input, never as arguments, which others on the machine can list
    first = [("held::pepper", json.dumps([pepper.hex()])), ("held::keys", json.dumps([k.hex() for k in held_keys]))]
    answers = rust_answers(exe, first + [(call, args) for _, call, args, _, _ in copy.items])[len(first):]
    out = {}
    for (label, call, _, python, stored), rust in zip(copy.items, answers, strict=True):
        if call == "copy::document_sha" and python == rust == REFUSED:
            copy.damaged += 1
            continue
        counts = out.setdefault(label, [0, 0, 0])
        counts[0] += 1
        counts[1] += python != rust or rust == UNREADABLE
        counts[2] += stored is not None and python != gave(stored)
    return out, copy


def main(args):
    parser = argparse.ArgumentParser(prog="tools/parity.py", description="Python and Rust over a stopped copy")
    parser.add_argument("mode", choices=["keys"])
    parser.add_argument("copy", help="a stopped copy of a data folder, never one in use")
    parser.add_argument("--key-file", help="the copy's key file (default: COPY/data_key)")
    a = parser.parse_args(args)
    try:
        found, copy = keys(a.copy, build(), a.key_file)
    except Refused as e:
        print(f"parity: refused: {e}", file=sys.stderr)
        return 2
    except Exception as e:   # noqa: BLE001 (its words could name what a row holds)
        print(f"parity: failed ({type(e).__name__})", file=sys.stderr)
        return 2
    width = max([len(label) for label in found] + [8])
    print(f"{'function':{width}}  {'rows':>7}  {'differences':>11}  {'not as stored':>13}")
    for label, (rows, differ, unlike) in sorted(found.items()):
        print(f"{label:{width}}  {rows:7}  {differ:11}  {unlike:13}")
    print(f"rows that couldn't be read: {copy.unreadable}")
    print(f"documents with no file in the copy, not compared: {copy.outside}")
    print(f"damaged documents, refused by both: {copy.damaged}")
    print(f"tables not in the database: {', '.join(copy.missing) or 'none'}")
    short = [why for why, so in (("no row was compared", not any(rows for rows, _, _ in found.values())),
                                 (f"tables missing: {len(copy.missing)}", copy.missing),
                                 (f"documents not in the copy: {copy.outside}", copy.outside)) if so]
    if short:
        print(f"not a full comparison: {'; '.join(short)}")
    return 1 if short or copy.unreadable or any(differ for _, differ, _ in found.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
