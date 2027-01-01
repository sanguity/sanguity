#!/usr/bin/env python3
"""The emergency card (#1126, #1162; server/ecard.py, server/emergency.py, server/routes_emergency.py).

- Nothing on it by itself: a card never saved is empty whatever the records hold; the records only suggest (allergies
  with their reactions, "No known allergies" only when a record says so, the blood type from a lab result and the one
  typed, the contacts, the current medications with their dose from Sanguity's own list, the current conditions, the
  care team from the visits, insurance plans, key documents on file, the birth date and the latest weight), and a
  suggestion on the card (added from it, or in its words) isn't offered again.
- The "changed since" note: a suggestion there wasn't when the card was saved is new, counted, and the card unchanged.
- What goes where: sections in the person's order, Critical alerts always first, each on the printed card, the lock
  screen, both or neither (the lock screen's at first: alerts, allergies, blood type, contacts); the legal name over
  the profile's; Personal details as fields; "Card last updated".
- The QR code: off at first; its text the card's own words, at most 800 bytes, alerts, allergies, blood type, contacts
  and medications kept first, what's left out said; made by www/js/qr.js, it reads back (tests/test_qr.py's reader)
  to that text, and the PDF draws it.
- The PDF, full page and wallet card, on Letter and A4, its information dictionary the title alone; a full page too
  long goes on to a second, never cut; the wallet card says "and N more"; a heading stays with its first line and a
  line stays whole at a fold or a page's end (#1174).
- Stored sealed per profile, in the export's settings; owners and editors change it, viewers make its files, strangers
  can't, and each file made or save is logged without what's on it.
- Sections of one's own (#1697): custom-1 to custom-5, a heading of 1 to 40 characters cleaned as any text, anything
  else dropped; an older card unchanged; in the QR code after every built-in section, cut first on the wallet card and
  the lock-screen image.
Fictional data only.

  python3 tests/test_emergency.py
"""
import datetime, io, json, os, re, shutil, subprocess, sys, tempfile, time, unittest, zipfile, zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-emergency-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config", "profiles"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, ecard, emergency, main, medications, pdfdoc, person, problems, profiles as prof, records, summary  # noqa: E402
import test_qr   # noqa: E402  (its reader: the QR code read back)
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
TODAY = datetime.date.today()


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat()


ALLERGY = {"type": "Allergy", "status": "Active", "src": "Maple Street Clinic"}
COND = {"type": "Diagnosis"}
DATA = {
    "built": day(0), "source": "fictional", "costs": [], "upcoming": [],
    "events": [
        {"id": 1, "t": day(-200), "k": "med", "title": "Lisinopril 10 mg tablet", "sub": "Take 1 tablet every morning · Active"},
        {"id": 2, "t": day(-100), "k": "med", "title": "Metformin 500 mg tablet", "sub": "Take 1 tablet twice a day · Active"},
        {"id": 3, "t": day(-90), "k": "med", "title": "Amoxicillin 500 mg capsule", "sub": "Completed"},
        {"id": 4, "t": day(-20), "k": "visit", "title": "Transplant follow-up", "sub": "Dr Rivera"},
        {"id": 5, "t": day(-60), "k": "visit", "title": "Lab visit", "sub": "Fictional Lab"},
    ],
    "clinicWeights": [[day(-400), 160.0], [day(-30), 155.0]],
    "details": {"1": {"type": "med", "instructions": "Take 1 tablet every morning", "status": "Active"},
                "2": {"type": "med", "instructions": "Take 1 tablet twice a day", "status": "Active"},
                "3": {"type": "med", "instructions": "Take 1 capsule 3 times a day", "status": "Completed"},
                "4": {"type": "visit", "who": "Dr Rivera", "where": "Fictional Transplant Center"},
                "5": {"type": "visit", "who": "", "where": "Fictional Lab"}},
    "problems": [
        {**ALLERGY, "name": "Allergy: Penicillin (Hives)", "substance": "Penicillin", "reactions": ["Hives"], "severity": "Severe", "date": "2015-04-02"},
        {**ALLERGY, "name": "Allergy: Penicillin (Wheezing)", "substance": "Penicillin", "reactions": ["Wheezing"], "date": "2018-01-09"},
        {**ALLERGY, "name": "Allergy: Latex", "substance": "Latex", "status": "Resolved"},
        {"type": "Problem", "name": "Asthma", "status": "Active", "date": "2010-06-01"},
        {"type": "Problem", "name": "Ankle sprain", "status": "Resolved", "date": "2019-06-01"},
    ],
    "labs": [{"name": "ABO Group", "loinc": "883-9", "unit": "", "panel": "Blood bank", "n": 0, "pts": [],
              "txt": [["2021-03-02T08:00:00", "O"]]},
             {"name": "Rh Type", "loinc": "10331-7", "unit": "", "panel": "Blood bank", "n": 0, "pts": [],
              "txt": [["2021-03-02T08:00:00", "Negative"]]}],
}
# (#1697) a section of one's own (no parentheses: the PDF tests read drawn text)
OWN = {"heading": "Pets at home", "lines": [{"text": "Two cats, indoors only"}, {"text": "A neighbour has a key"}]}


class Rules(unittest.TestCase):
    def test_checks(self):
        self.assertEqual((person.check_blood(""), person.check_blood("AB-")), ("", "AB-"))
        for bad in ("AB", "o+", "A positive", 1):
            with self.assertRaises(person.PersonError):
                person.check_blood(bad)
        self.assertEqual(person.check_contacts([{"name": " Sam  Example ", "phone": "+1 (555) 010-0100"}]),
                         [{"name": "Sam Example", "relationship": "", "phone": "+1 (555) 010-0100"}])
        for bad, says in [([{"name": "Sam"}], "phone"), ([{"phone": "555 0100"}], "name"), ([{"name": "Sam", "phone": "call me"}], "digits"),
                          ([{"name": "Sam", "phone": "555 0100", "relationship": 3}], "text"), ([{"name": "x" * 81, "phone": "5550100"}], "at most 80"),
                          ([{"name": "Sam", "phone": "5550100"}] * 6, "At most 5"), ("Sam", "list")]:
            with self.assertRaises(person.PersonError, msg=says) as e:
                person.check_contacts(bad)
            self.assertIn(says, str(e.exception))

    def test_blood_types_that_disagree_or_are_dated_ahead(self):
        """Results of different blood types: the latest, and the others said. One dated ahead of today (a year typed wrong), of a
        blood type or a weight, isn't the latest while one up to today is."""
        lab = lambda *txt: {"labs": [{"name": "ABO/Rh", "loinc": "882-1", "txt": list(txt)}]}   # noqa: E731
        got = emergency.blood_from_labs(lab(["2019-01-01", "A POS"], ["2020-01-01", "A Rh(D) positive"], ["2022-05-05", "O POS"]))
        self.assertEqual((got["said"], got["others"]), ("O positive", [("A positive", "2020-01-01")]))
        self.assertEqual(emergency.blood_line({}, got), "O positive (from a lab result of May 5, 2022; a result of Jan 1, 2020 says A positive)")
        self.assertEqual(emergency.blood_line({}, emergency.blood_from_labs(DATA)), "O negative (from a lab result of Mar 2, 2021)")
        split = {"labs": [*DATA["labs"], {"name": "Rh Type", "loinc": "10331-7", "txt": [["2020-01-01", "Positive"]]}]}
        self.assertEqual(emergency.blood_from_labs(split)["others"], [("Rh positive", "2020-01-01")])
        ahead = lab(["2019-01-01", "A POS"], ["2062-01-01", "O POS"])
        self.assertEqual([emergency.blood_from_labs(ahead, "2026-11-29")[k] for k in ("said", "others")], ["A positive", [("O positive", "2062-01-01")]])
        self.assertEqual(emergency.blood_from_labs(lab(["2062-01-01", "O POS"]), "2026-11-29")["date"], "2062-01-01", "the only one: said with its date")
        w = {"clinicWeights": [["2026-01-01", 150.0], ["2062-01-01", 90.0]]}
        self.assertEqual((emergency._weight(w, "2026-11-29")[1], emergency._weight({"clinicWeights": w["clinicWeights"][1:]}, "2026-11-29")[1]), ("2026-01-01", "2062-01-01"))

    def test_blood_from_labs(self):
        got = emergency.blood_from_labs(DATA)
        self.assertEqual((got["type"], got["said"], got["date"]), ("O-", "O negative", "2021-03-02"), "ABO with Rh, from the same draw")
        both = {"labs": [{"name": "ABO/Rh", "loinc": "882-1", "txt": [["2019-01-01", "A POS"], ["2022-05-05T09:00:00", "AB Rh(D) positive"]]}]}
        self.assertEqual(emergency.blood_from_labs(both)["said"], "AB positive", "the latest")
        self.assertEqual(emergency.blood_from_labs({"labs": [{"name": "Blood type", "txt": [["2020-01-01", "B neg"]]}]})["said"], "B negative",
                         "a series named so, with no code")
        self.assertEqual(emergency.blood_from_labs({"labs": [{"name": "ABO Group", "loinc": "883-9", "txt": [["2020-01-01", "A"]]}]})["said"],
                         "A (Rh not in the result)", "nothing guessed")
        self.assertEqual(emergency.blood_from_labs({"labs": [{"name": "ABO/Rh", "loinc": "882-1", "txt": [["2020-01-01", "See note"]]}]})["said"],
                         "See note (as reported)")
        self.assertIsNone(emergency.blood_from_labs({"labs": [{"name": "Antibody screen", "txt": [["2020-01-01", "Negative"]]},
                                                              {"name": "Hemoglobin", "loinc": "718-7", "pts": [["2020-01-01", 13, 12, 16, "", "13"]]}]}))

    def test_blood_type_wordings(self):   # #1192: never a blood type the result doesn't say
        said = {"O Rh-positive": "O+", "O Rh positive": "O+", "O POS": "O+", "O+": "O+", "O +": "O+", "O Pos": "O+",
                "O POSITIVE": "O+", "O +ve": "O+", "A Rh-positive": "A+", "A RhD positive": "A+", "A Rh(D)+": "A+",
                "Blood group O Rh(D) positive (finding)": "O+", "ABO: B  Rh: POS": "B+", "B RHPOS": "B+",
                "A NEG": "A-", "A neg": "A-", "AB Rh(D) negative": "AB-", "A Rh-negative": "A-", "B Rh-": "B-",
                "AB-": "AB-", "AB \u2212": "AB-", "O -ve": "O-", "Group A, Rh(D) Negative": "A-", "O Rh negative": "O-"}
        unsure = ("O POS, antibody screen NEG", "A POSITIVE -", "O Rh-positive / Rh-negative", "A or B, Rh positive",
                  "Rh positive", "See note", "Pending", "A1B negative")
        for code in ("882-1", ""):
            for words, typ in said.items():
                got = emergency.blood_from_labs({"labs": [{"name": "Blood type", "loinc": code, "txt": [["2026-03-04", words]]}]})
                self.assertEqual((got["type"], got["said"]), (typ, person.BLOOD_TYPES[typ]), words)
            for words in unsure:
                got = emergency.blood_from_labs({"labs": [{"name": "Blood type", "loinc": code, "txt": [["2026-03-04", words]]}]})
                self.assertEqual((got["type"], got["said"]), (None, f"{words} (as reported)"), words)
        for rh, typ in (("Rh-positive", "B+"), ("Negative", "B-"), ("POS", "B+"), ("Rh(D) neg", "B-")):
            got = emergency.blood_from_labs({"labs": [{"name": "ABO group", "loinc": "883-9", "txt": [["2026-03-04", "B"]]},
                                                      {"name": "Rh type", "loinc": "10331-7", "txt": [["2026-03-04", rh]]}]})
            self.assertEqual(got["type"], typ, rh)
        got = emergency.blood_from_labs({"labs": [{"name": "ABO group", "loinc": "883-9", "txt": [["2026-03-04", "B"]]},
                                                  {"name": "Rh type", "loinc": "10331-7", "txt": [["2026-03-04", "POS, then NEG"]]}]})
        self.assertEqual((got["type"], got["said"]), (None, "B, Rh POS, then NEG (as reported)"), "Rh both ways: not guessed")

    def test_card_checked(self):
        c = ecard.check({"name": "  Robin  Q. Example ", "order": ["medications", "alerts", "nope", "medications"],
                         "sections": {"alerts": {"lines": [{"text": " Irradiated  blood products only "}, {"text": ""}, "DNR"]},
                                      "medications": {"print": False, "lock": 1}, "nope": {}},
                         "details": {"donor": "Yes", "x": "y"}, "qr": {"lock": True}, "seen": ["ab12", "not hex!"], "saved": "soon"})
        self.assertEqual(c["name"], "Robin Q. Example")
        self.assertEqual(c["order"][:2], ["alerts", "medications"], "critical alerts always first")
        self.assertEqual(sorted(c["order"]), sorted(ecard.IDS), "every section, once")
        self.assertEqual([x["text"] for x in c["sections"]["alerts"]["lines"]], ["Irradiated blood products only", "DNR"])
        self.assertEqual((c["sections"]["medications"]["print"], c["sections"]["medications"]["lock"]), (False, True))
        self.assertEqual((c["details"]["donor"], "x" in c["details"], c["qr"], c["seen"], c["saved"]), ("Yes", False, {"on": False, "lock": False}, ["ab12"], ""))
        e = ecard.empty()
        self.assertEqual([i for i in ecard.IDS if e["sections"][i]["lock"]], ["alerts", "allergies", "blood", "contacts"],
                         "the lock screen at first: alerts, allergies, blood type, contacts (and the name)")
        self.assertTrue(all(s["print"] for s in e["sections"].values()))
        for bad, says in [({"sections": {"devices": {"lines": ["x"] * 41}}}, "at most 40"), ({"name": "x" * 121}, "at most 120"),
                          ({"sections": {"alerts": {"lines": [{"text": 3}]}}}, "text"), ([], "object")]:
            with self.assertRaises(ValueError, msg=says) as err:
                ecard.check(bad)
            self.assertIn(says, str(err.exception))

    @staticmethod
    def _drawn(pdf):
        """[(page, x, y, size, bold, text)] of each text the PDF draws, in order (pdfdoc's own operators)"""
        out = []
        for n, m in enumerate(re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)):
            for f, size, x, y, t in re.findall(rb"BT /(F[12]) ([\d.]+) Tf [\d. ]+ rg ([\d.-]+) ([\d.-]+) Td \((.*?)\) Tj ET", zlib.decompress(m)):
                out.append((n, float(x), float(y), float(size), f == b"F2", t.decode("cp1252")))
        return out

    def test_characters_the_pdf_has_no_glyph_for(self):   # #1192
        """A character outside the fonts' Windows-1252 is printed as what it says (⅓ "1/3", never "13"; μg "µg", never
        "?g"; ≠ "!=", never "="), or "?" when nothing says it; and the editor is told each one printed otherwise."""
        from server import pdfdoc
        for text, printed in (("Prednisone 5 mg: ⅓ tablet each morning", "Prednisone 5 mg: 1/3 tablet each morning"),
                              ("Warfarin: ⅔ of a 5 mg tablet", "Warfarin: 2/3 of a 5 mg tablet"), ("2⅛ tablets", "2 1/8 tablets"),
                              ("⅐ ⅑ ⅒ ⅕ ⅖ ⅗ ⅘ ⅙ ⅚ ⅜ ⅝ ⅞", "1/7 1/9 1/10 1/5 2/5 3/5 4/5 1/6 5/6 3/8 5/8 7/8"),
                              ("Levothyroxine 50 μg daily", "Levothyroxine 50 µg daily"), ("10 ㎍, 5 ㎕", "10 µg, 5 µl"),
                              ("INR ≠ 3", "INR != 3"), ("a ≮ b ≯ c", "a ? b ? c"), ("½ ¼ ¾ µ ≤ ≥ °", "½ ¼ ¾ µ <= >= °"),
                              ("10⁹/L", "10^9/L"), ("Łukasz", "?ukasz"),
                              ("1⁄3 tablet", "1/3 tablet"), ("5 1⁄3", "5 1/3")):
            self.assertEqual(pdfdoc.plain(text), printed, text)
        self.assertEqual(pdfdoc.changed("1⁄3 tablet, ⅓ tablet"), [], "a typed fraction slash prints as a slash, as ⅓ does: nothing to say")
        card = ecard.check({"name": "Łukasz Example", "sections": {
            "alerts": {"lines": ["INR ≠ 3: call the clinic"]}, "medications": {"lines": ["Prednisone 5 mg: ⅓ tablet each morning",
                                                                                         "Levothyroxine 50 μg daily"]},
            "conditions": {"print": False, "lock": True, "lines": ["Lock screen only: ≮"]}}})
        v = emergency.view(card, "Robin")
        self.assertEqual(v["pdfChanged"], [{"char": "Ł", "prints": "?"}, {"char": "≠", "prints": "!="}],
                         "said in the editor: what the printed card shows otherwise (not what says the same, nor a line not printed)")
        # #1220: and each line the PDF prints otherwise, named with its part and as it prints ('Łukasz Żółć' and
        # 'Алексей (брат)' printed '?ukasz Zó?c' and '??????? (????)', with nothing in the editor naming them); a line
        # that says the same (⅓ as "1/3", μg as "µg") or isn't printed isn't named
        self.assertEqual(v["pdfLines"], [{"part": "Name", "text": "Łukasz Example", "prints": "?ukasz Example"},
                                         {"part": "Critical alerts", "text": "INR ≠ 3: call the clinic", "prints": "INR != 3: call the clinic"}])
        card2 = ecard.check({"name": "Łukasz Żółć", "sections": {"contacts": {"lines": ["Алексей (брат) 555-0100", "José Núñez (sister) 555-0101"]},
                                                                "medications": {"lines": ["Levothyroxine 50 μg daily"]}}})
        self.assertEqual(emergency.view(card2, "Robin")["pdfLines"],
                         [{"part": "Name", "text": "Łukasz Żółć", "prints": "?ukasz Zó?c"},
                          {"part": "Emergency contacts", "text": "Алексей (брат) 555-0100", "prints": "??????? (????) 555-0100"}])
        for form in ("page", "wallet"):
            drawn = re.sub(r"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]).decode("cp1252"),
                           " ".join(r[5] for r in self._drawn(emergency.render_pdf(v, "letter", form))))
            for words in ("1/3 tablet each morning", "50 µg daily", "INR != 3"):
                self.assertIn(words, drawn, form)
            self.assertNotIn(" 13 tablet", drawn)

    # #1557: the wallet PDF at the editor's limits in a second or two
    @staticmethod
    def _old_wrap(text, size, room, bold=False):
        """pdfdoc.wrap as it was: a word longer than a line cut by re-measuring every prefix."""
        w = lambda t: pdfdoc.width(t, size, bold)   # noqa: E731
        lines = []
        for para in str(text).split("\n"):
            if w(para) <= room:
                lines.append(pdfdoc.plain(para))
                continue
            line = ""
            for word in pdfdoc.plain(para).split(" "):
                if not word:
                    continue
                trial = f"{line} {word}" if line else word
                if w(trial) <= room:
                    line = trial
                    continue
                if line:
                    lines.append(line)
                while w(word) > room and len(word) > 1:
                    n = len(word) - 1
                    while n > 1 and w(word[:n]) > room:
                        n -= 1
                    lines.append(word[:n])
                    word = word[n:]
                line = word
            lines.append(line)
        return lines

    def test_wrap_gives_the_lines_it_always_did(self):
        corpus = [t for t in re.findall(r"\"([^\"\n]{8,})\"", open(__file__, encoding="utf-8").read())]
        corpus += ["W" * 300, "i" * 300, "a " + "Wi" * 150 + " b", "one  two   three\nfour " + "x" * 90, "", " ", "Łukasz Żółć " * 20,
                   "Алексей (брат) 555-0100 " * 8]
        self.assertGreater(len(corpus), 100)
        for size, room, bold in ((9, 100, False), (6, 60, True), (10.5, 227, False), (18, 515, True), (8, 8, False)):
            for t in corpus:
                t = t[:60] if room == 8 else t   # (a line a character long: the old wrap is slow on long words)
                self.assertEqual(list(pdfdoc.wrap(t, size, room, bold)), self._old_wrap(t, size, room, bold), (t, size, room))

    def test_a_card_at_the_editors_limits_makes_its_pdfs_in_seconds(self):
        import time
        sections = {i: {"print": True, "lines": [{"text": f"{n:02d} " + ("W" * 296 if n % 2 else ("word " * 58).strip() + " " + "m" * 5)}
                                                  for n in range(ecard.MOST_LINES)]} for i in ecard.IDS}
        sections["alerts"]["lines"] = [{"text": "Q" * ecard.MOST_TEXT} for _ in range(ecard.MOST_LINES)]
        v = emergency.view(ecard.check({"name": "N" * ecard.MOST_NAME, "sections": sections}), "Robin")
        for form in ("wallet", "page"):
            t = time.time()
            pdf = emergency.render_pdf(v, "letter", form)
            took = time.time() - t
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertLess(took, 2, f"{form}: {took:.1f} s")

    def test_an_ordinary_cards_pdf_bytes_are_as_they_were(self):
        import hashlib
        words = "Fictional words that go on long enough to wrap onto a second row of the card and then a few more so it wraps twice at least"
        card = ecard.check({"name": "Robin Quinn Example", "sections": {i: {"lines": [
            {"text": f"{i} {n} " + (words if n % 3 == 0 else "short line " + "Supercalifragilisticexpialidocious" * (n % 4))}
            for n in range(14)]} for i in ecard.IDS}})
        v = emergency.view(card, "Robin")
        want = {("letter", "page"): "f99b94ed9ab5a258bdbc707bc55dda1c0d1786bb038134e546215a9da3123955",
                ("letter", "wallet"): "f82e39089e40f6855c3890f0c0f29f6c9b085a9d1812f7447b4e5b6445d5d0f4",   # (owner OK 2026-12-24)
                ("a4", "page"): "46d3f84a71c4f758da8f79c2a9b48e815cec7e1806d6cac73dcf17256df6a576",
                ("a4", "wallet"): "ab12000835b1ca143868f8f988272efbb4d8026c492fe6e3d6d421e053267731"}   # (owner OK 2026-12-24)
        for (paper, form), h in want.items():
            self.assertEqual(hashlib.sha256(emergency.render_pdf(v, paper, form)).hexdigest(), h, (paper, form))

    def test_a_crowded_wallet_card_keeps_the_allergies(self):
        """More than the wallet card holds in its smallest type: care team, documents and insurance give way first, then the
        longest of the rest, allergies and alerts last, each saying how many more. A line no longer than "and 1 more" stays."""
        def drawn(qr=None, **secs):
            v = emergency.view(ecard.check({"sections": {i: {"lines": x} for i, x in secs.items()}, "qr": {"on": bool(qr)}}), "Robin")
            return [r[5] for r in self._drawn(emergency.render_pdf(v, "letter", "wallet", qr))]
        many = lambda word, n: [f"{word} {k}, some words more" for k in range(n)]   # noqa: E731
        shown = lambda texts, word: len([t for t in texts if t.startswith(word + " ")])   # noqa: E731
        rest = {"blood": ["O positive"], "contacts": ["Sam Example 555 0100", "Kim Example 555 0101"]}
        texts = drawn(allergies=many("Allergy", 25), medications=many("Medication", 24), conditions=many("Condition", 18), careteam=many("Doctor", 10),
                      insurance=many("Plan", 3), documents=many("Document", 4), **rest)
        self.assertEqual([shown(texts, w) for w in ("Allergy", "O", "Sam", "Kim", "Doctor", "Plan", "Document")], [25, 1, 1, 1, 1, 1, 1])
        left = 24 - shown(texts, "Medication"), 18 - shown(texts, "Condition"), 9, 2, 3
        self.assertEqual([t for t in texts if t.startswith("and ")], [f"and {n} more: see the full-page card" for n in left])
        # more allergies than it holds beside a QR code: said how many, and the blood type isn't given up for nothing
        texts = drawn(["1" * 21] * 21, alerts=many("Alert", 14), allergies=many("Allergy", 40), medications=many("Medication", 10), **rest)
        n = shown(texts, "Allergy")
        self.assertTrue(25 < n < 40, n)
        self.assertIn(f"and {40 - n} more: see the full-page card", texts)
        self.assertIn("O positive", texts)

    def test_headings_and_lines_kept_together_at_a_fold(self):   # #1174
        """Cards whose sections land at each place by a wallet card's folds and a full page's end (every count of lines
        before them, so some exactly at one), Letter and A4: no heading ends a panel or a page apart from its first
        line, no line is parted across one, and "and N more" counts what moved out."""
        heads = [h.upper() for h in ecard.HEADING.values()]
        words = "Fictional words that go on long enough to wrap onto a second row of the card"
        first = re.compile(r"^x\d+y\d+ ")

        def card(lead, n_lead, rest):
            parts = [{"id": i, "heading": ecard.HEADING[i], "print": True, "lock": False, "nouns": list(emergency.NOUNS[i]),
                      "lines": [f"x{k}y{n} " + (words if (n + k) % 3 == 0 else "short") for n in range(rest)]}
                     for k, i in enumerate(ecard.IDS)]
            parts[0]["lines"] = [f"x0y{n} " + "w " * lead for n in range(n_lead)]
            return {"name": "Robin Quinn Example", "profile": "Robin", "saved": "", "updated": "Card not saved yet", "parts": parts,
                    "qr": {"on": False, "lock": False, "text": "", "left": [], "most": 800}}

        seen = 0
        for paper in ("letter", "a4"):
            H = emergency.PAPER[paper][1]
            for form, qr in (("wallet", None), ("wallet", ["1" * 21] * 21), ("page", None)):
                cases = ([(lead, n, 1) for lead in (0, 40) for n in range(1, 16)] if form == "wallet"
                         else [(0, n, rest) for rest in (3, 6) for n in range(1, 41)])
                for lead, n_lead, rest in cases:
                    v = card(lead, n_lead, rest)
                    v["qr"]["on"] = bool(qr)
                    drawn = self._drawn(emergency.render_pdf(v, paper, form, qr))
                    if form == "wallet":
                        top = H - emergency.MARGIN - 20
                        col = [r for r in drawn if r[1] in (emergency.MARGIN + 4, emergency.MARGIN + 12)]   # (the column: 8 in, less 4)
                        where = lambda r: int((top - r[2]) // emergency.WALLET_H)   # noqa: E731  (its panel)
                    else:
                        col = [r for r in drawn if r[3] <= 13 and not r[5].startswith("EMERGENCY CARD")]
                        where = lambda r: r[0]   # noqa: E731  (its page)
                    with self.subTest(paper=paper, form=form, qr=bool(qr), lead=lead, n_lead=n_lead, rest=rest):
                        shown, more, k = [0] * len(heads), [0] * len(heads), -1
                        for a, b in zip(col, col[1:] + [None]):
                            if a[4] and a[5] in heads:
                                seen, k = seen + 1, heads.index(a[5])
                                self.assertTrue(b and where(a) == where(b), f"{a[5]} apart from its first line: {a} then {b}")
                            elif first.match(a[5]):
                                shown[k] += a[5].startswith(f"x{k}y")
                            elif a[5].startswith("and "):
                                more[k] = int(re.match(r"and (\d+) more", a[5]).group(1))
                            if b and not first.match(b[5]) and b[5] not in heads and not b[5].startswith("and "):
                                self.assertEqual(where(a), where(b), f"a line parted: {a[5]!r} / {b[5]!r}")
                        for p, s, m in zip(v["parts"], shown, more):
                            self.assertEqual(s + m, len(p["lines"]), f"{p['heading']}: drawn and \"and N more\" count every line")
                        said = re.search(r"(\d+) lines? didn't fit", " ".join(r[5] for r in drawn))
                        self.assertEqual(int(said.group(1)) if said else 0, sum(more))
                        if form == "page":
                            self.assertEqual(sum(more), 0, "the full page has everything")
        self.assertGreater(seen, 500)

    def test_qr_text(self):
        card = ecard.empty()
        card["sections"]["alerts"]["lines"] = [{"text": "Irradiated blood products only", "from": ""}]
        card["sections"]["devices"]["lines"] = [{"text": f"Fictional device {i} " + "x" * 40, "from": ""} for i in range(8)]
        card["sections"]["medications"]["lines"] = [{"text": f"Fictional medication {i}: 10 mg daily " + "y" * 30, "from": ""} for i in range(12)]
        card["sections"]["allergies"]["lines"] = [{"text": "Penicillin (hives), severe", "from": ""}]
        card["order"] = ["alerts", "devices", "medications", "allergies"] + [i for i in ecard.IDS if i not in ("alerts", "devices", "medications", "allergies")]
        card["qr"]["on"], card["saved"] = True, "2026-11-28"
        v = emergency.view(card, "Robin (fictional)")
        text, left = v["qr"]["text"], v["qr"]["left"]
        self.assertLessEqual(len(text.encode()), emergency.QR_MOST)
        self.assertTrue(text.startswith("EMERGENCY CARD\nRobin (fictional)\nCRITICAL ALERTS\n- Irradiated blood products only\n"), text[:120])
        self.assertTrue(text.endswith("\nCard last updated Nov 28, 2026"))
        self.assertIn("- Penicillin (hives), severe", text, "allergies before devices, though the card puts devices first")
        self.assertLess(text.index("CURRENT MEDICATIONS"), text.index("ALLERGIES"), "the card's order kept in the text")
        self.assertEqual([(x["id"], x["of"]) for x in left], [("devices", 8), ("medications", 12)], "in the card's order")
        self.assertEqual(left[0]["left"], 8, "medications come before the other parts: no room left for devices")
        self.assertGreater(12 - left[1]["left"], 0, "some medications kept")
        self.assertEqual(emergency._qr_note(v), f"Not in the QR code (too long for one): devices and implants, {left[1]['left']} of 12 current medications.")
        card["qr"]["on"] = False
        self.assertEqual(emergency.view(card, "Robin")["qr"]["text"], "", "off at first: no QR code")

    def test_qr_text_each_files_own_sections(self):
        """(release security pass) each file's QR code holds that file's sections alone: the lock-screen image's never
        the date of birth, conditions or an insurance member ID kept off the lock screen, the printed card's never a
        section kept off paper; each says what it left out"""
        card = ecard.empty()
        card["details"]["dob"] = "Mar 3, 1980"
        lines = {"alerts": "Irradiated blood products only", "allergies": "Penicillin (hives), severe", "blood": "O negative",
                 "contacts": "Sam Example (Spouse): +1 555 0100", "medications": "Fictional medication 10 mg daily",
                 "conditions": "Fictional condition", "careteam": "Dr Example, Fictional Clinic: +1 555 0101",
                 "insurance": "Fictional Health Plan · Member ID FX123456", "documents": "Fictional advance directive",
                 "devices": "Port, right chest"}
        for i, t in lines.items():
            card["sections"][i]["lines"] = [{"text": t, "from": ""}]
        card["sections"]["devices"].update({"print": False, "lock": True})   # on the lock screen alone
        card["qr"], card["saved"] = {"on": True, "lock": True}, "2026-11-28"
        q = emergency.view(card, "Robin (fictional)")["qr"]
        lock, paper = q.get("lockText", ""), q["text"]
        for t in ("Irradiated blood", "Penicillin", "O negative", "Sam Example", "Port, right chest"):
            self.assertIn(t, lock)
        for t in ("1980", "DATE OF BIRTH", "PERSONAL DETAILS", "Fictional medication", "Fictional condition", "Dr Example", "FX123456",
                  "advance directive"):
            self.assertNotIn(t, lock, "kept off the lock screen: not in its QR code")
        for t in ("1980", "Fictional medication", "Fictional condition", "FX123456", "Irradiated blood", "Sam Example"):
            self.assertIn(t, paper)
        self.assertNotIn("Port, right chest", paper, "kept off the printed card: not in its QR code")
        self.assertTrue(lock.startswith("EMERGENCY CARD\nRobin (fictional)\n") and lock.endswith("\nCard last updated Nov 28, 2026"))
        self.assertEqual((q["left"], q["lockLeft"]), ([], []))
        # the other way round: the date of birth on the lock screen too, allergies on it alone, both QR codes follow
        card["sections"]["details"]["lock"] = True
        card["sections"]["allergies"].update({"print": False, "lock": True})
        q = emergency.view(card, "Robin (fictional)")["qr"]
        self.assertIn("Date of birth: Mar 3, 1980", q["lockText"])
        self.assertIn("Penicillin", q["lockText"])
        self.assertNotIn("Penicillin", q["text"], "on the lock screen alone: not in the printed card's QR code")
        # what each one left out, as long as it is, said of that one
        card["sections"]["devices"]["lines"] = [{"text": f"Fictional device {n} " + "x" * 60, "from": ""} for n in range(14)]
        card["sections"]["medications"]["lines"] = [{"text": f"Fictional medication {n} " + "y" * 60, "from": ""} for n in range(14)]
        q = emergency.view(card, "Robin (fictional)")["qr"]
        self.assertEqual([x["id"] for x in q["lockLeft"]], ["devices"], "the lock screen's: its devices, never medications")
        self.assertNotIn("devices", [x["id"] for x in q["left"]], "the printed card's: never devices")
        self.assertLessEqual(len(q["lockText"].encode()), emergency.QR_MOST)
        # the lock screen's QR code off: no lock text
        card["qr"]["lock"] = False
        q = emergency.view(card, "Robin (fictional)")["qr"]
        self.assertEqual((q["lockText"], q["lockLeft"]), ("", []))
        self.assertIn("1980", q["text"])

    def test_lock_screen_image_keeps_a_line_of_each_section(self):   # #1580
        """The lock-screen image made on a laptop (900x1400) with the QR code on: no section is ever cut below its first
        line, so the one allergy and the blood type are on it; when that still doesn't fit, the QR code is left off the
        image first; "and N more" says each section's own noun ("more blood types", never "more lines"). ecCanvas runs in
        node with a stand-in canvas (each character 0.52 of the type's size wide)."""
        card = ecard.empty()
        lines = {"alerts": ["Type 1 diabetes with an insulin pump fitted on the left side of the abdomen", "Pacemaker fitted 2019"],
                 "allergies": ["Penicillin (hives), severe"], "blood": ["O negative"],
                 "contacts": ["Sam Example (partner): +1 555 010 0100", "Alex Example (sister): +1 555 010 0101"],
                 "medications": ["Fictional medication 5 mg daily", "Fictional insulin"]}
        for i, ls in lines.items():
            card["sections"][i]["lines"] = [{"text": t, "from": ""} for t in ls]
        card["sections"]["medications"]["lock"] = True
        card["qr"], card["saved"] = {"on": True, "lock": True}, "2026-11-28"
        v = emergency.view(card, "Robin Alexandra Example-Longname (fictional)")
        self.assertTrue(v["qr"]["lockText"])
        got = ec_canvas(v)
        self.assertIn("Penicillin (hives), severe", got["lines"])
        self.assertIn("O negative", got["lines"])
        self.assertFalse([t for t in got["lines"] if re.fullmatch(r"and \d+ more lines?", t)], got["lines"])
        for id_ in lines:   # every section keeps its first line
            self.assertIn(lines[id_][0], got["lines"], id_)
        self.assertLessEqual(got["end"], got["h"] * 0.95, "never off the bottom")
        self.assertFalse(got["qr"], "the QR code left off the image to make room")
        # a card too long even without its QR code: the blood type's lines cut short say "and 2 more blood types"
        card = ecard.empty()
        for i, ls in {"alerts": [f"Fictional alert {n}, kept short" for n in range(6)], "allergies": ["Penicillin (hives), severe"],
                      "blood": ["O negative", "Rh negative, typed 2021", "Antibody screen negative"],
                      "contacts": [f"Contact {n} Example (sibling): +1 555 010 010{n}" for n in range(5)],
                      "medications": [f"Fictional medication {n} 5 mg daily" for n in range(8)]}.items():
            card["sections"][i]["lines"] = [{"text": t, "from": ""} for t in ls]
        card["sections"]["medications"]["lock"] = True
        card["qr"], card["saved"] = {"on": True, "lock": True}, "2026-11-28"
        got = ec_canvas(emergency.view(card, "Robin (fictional)"))
        for t in ("Penicillin (hives), severe", "O negative", "and 2 more blood types", "Contact 0 Example (sibling): +1 555 010 0100"):
            self.assertIn(t, got["lines"])
        self.assertLessEqual(got["end"], got["h"] * 0.95, "never off the bottom")
        # a short card keeps its QR code, everything on it
        card = ecard.empty()
        for i, t in (("allergies", "Penicillin (hives), severe"), ("blood", "O negative"), ("contacts", "Sam Example (partner): +1 555 010 0100")):
            card["sections"][i]["lines"] = [{"text": t, "from": ""}]
        card["qr"], card["saved"] = {"on": True, "lock": True}, "2026-11-28"
        got = ec_canvas(emergency.view(card, "Robin (fictional)"))
        self.assertTrue(got["qr"])
        self.assertEqual(got["cut"], [])
        for t in ("Penicillin (hives), severe", "O negative", "Sam Example (partner): +1 555 010 0100"):
            self.assertIn(t, got["lines"])

    def test_lock_screen_image_on_a_phone_when_a_line_each_doesnt_fit(self):   # #1580
        """Every section on the lock screen, three long lines each: on a phone (412x915 and 360x640) a line each doesn't
        fit even without the QR code, so the type goes below EC_MIN, to the largest size whose lines fit from below the
        clock (0.12 of the height), not down to one that fits under 0.36: the next size up (0.94 smaller a step) wouldn't
        fit, so the lines fill at least 90% of their room"""
        card = ecard.empty()
        for i in ecard.IDS:
            if i != "details":
                card["sections"][i]["lines"] = [{"text": f"Fictional {i} line {n}, long enough to wrap onto a second row on a phone", "from": ""}
                                                for n in range(3)]
                card["sections"][i]["lock"] = True
        card["qr"], card["saved"] = {"on": True, "lock": True}, "2026-11-28"
        v = emergency.view(card, "Robin Alexandra Example-Longname (fictional)")
        for w, h in ((412, 915), (360, 640)):
            got = ec_canvas(v, w, h)
            for i in ecard.IDS:   # a line each, the rest said as "and 2 more"
                if i != "details":
                    self.assertIn(f"Fictional {i} line 0, long enough to wrap onto a second row on a phone", got["lines"], (w, i))
            self.assertFalse(got["qr"], w)
            self.assertLess(got["size"], got["least"], (w, "smaller than EC_MIN: a line each doesn't fit at it"))
            self.assertLess(got["top"], h * 0.36, w)
            self.assertGreaterEqual(got["top"], h * 0.12 - 0.01, w)
            self.assertLessEqual(got["end"], h * 0.95 + 0.01, (w, "never off the bottom"))
            self.assertGreater(got["end"] - got["top"], 0.9 * (h * 0.95 - h * 0.12), (w, "the largest type that fits", got["size"]))


def ec_canvas(view, width=900, height=1400):
    """ecCanvas (www/js/emergency.js) on a screen of width x height at 1 device pixel to the CSS pixel, in node: qr.js and
    emergency.js loaded as the page loads them, the canvas a stand-in whose text is 0.52 of its type size a character"""
    js = ("const vm = require('vm'), fs = require('fs');"
          "const g = {font: '', fillStyle: '', textBaseline: '', fillRect() {}, fillText() {},"
          "  measureText(t) { return {width: t.length * +(/(\\d+)px/.exec(this.font) || [0, 16])[1] * 0.52}; }};"
          "const ctx = vm.createContext({TextEncoder, window: {devicePixelRatio: 1}, screen: JSON.parse(process.argv[3]),"
          "  document: {body: {}, documentElement: {}}, getComputedStyle: () => ({fontFamily: 'sans-serif', getPropertyValue: () => '#000'}),"
          "  el: (tag, attrs) => ({...attrs, getContext: () => g})});"
          "for (const f of ['qr.js', 'emergency.js']) vm.runInContext(fs.readFileSync(process.argv[1] + f, 'utf8'), ctx, {filename: f});"
          "ctx.V = JSON.parse(process.argv[2]);"
          "console.log(JSON.stringify(vm.runInContext('(() => { const cv = ecCanvas(V, false);"
          "  return {lines: cv.lines, cut: cv.cut, end: cv.end, top: cv.top, h: cv.height, qr: cv.qr, size: cv.size, least: cv.width * EC_MIN}; })()', ctx)));")
    r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", ""), json.dumps(view), json.dumps({"width": width, "height": height})],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class OwnSections(unittest.TestCase):
    """(#1697) Sections of one's own: custom-1 to custom-5, each with a heading the person types."""

    def test_sections_of_ones_own_checked(self):
        c = ecard.check({"order": ["custom-2", "alerts", "medications", "custom-1", "custom-6", "custom-0", "Custom-4", "custom-1"],
                         "sections": {"custom-1": {"heading": "  Pets   at home ", "lines": [{"text": " Two cats, indoors only ", "from": "ab12"}, {"text": ""}, "A neighbour has a key"]},
                                      "custom-2": {"heading": "Religious wishes", "print": False, "lock": 1},
                                      "custom-3": {"heading": " ‮ ", "lines": ["dropped with its section"]},
                                      "custom-4": {"heading": "Hearing‮ aid\x07 in left ear\ud800", "lines": ["Speak to my right side"]},
                                      "custom-6": {"heading": "Sixth"}, "custom-0": {"heading": "Zeroth"}, "Custom-5": {"heading": "Case"},
                                      "custom-01": {"heading": "Padded"}, "allergies": {"heading": "Not a built-in's", "lines": ["Latex"]}}})
        self.assertEqual(c["order"], ["alerts", "custom-2", "medications", "custom-1"] + [i for i in ecard.IDS if i not in ("alerts", "medications")] + ["custom-4"])
        self.assertEqual(set(c["sections"]), set(ecard.IDS) | {"custom-1", "custom-2", "custom-4"})
        self.assertEqual(c["sections"]["custom-1"], {"heading": "Pets at home", "print": True, "lock": False,
                         "lines": [{"text": "Two cats, indoors only", "from": ""}, {"text": "A neighbour has a key", "from": ""}]})
        self.assertEqual(c["sections"]["custom-2"], {"heading": "Religious wishes", "print": False, "lock": True, "lines": []})
        self.assertEqual(c["sections"]["custom-4"]["heading"], "Hearing aid in left ear")
        self.assertNotIn("heading", c["sections"]["allergies"])
        self.assertEqual(ecard.check(c), c, "checked again: the same")
        self.assertEqual((ecard.heading(c, "custom-1"), ecard.heading(c, "allergies")), ("Pets at home", "Allergies"))

    def test_a_heading_is_1_to_40_characters_of_text(self):
        self.assertEqual(ecard.check({"sections": {"custom-1": {"heading": "x" * 40}}})["sections"]["custom-1"]["heading"], "x" * 40)
        for own, says in [({"heading": "x" * 41}, "The card's section heading is at most 40 characters."),
                          ({"heading": 3}, "The card's section heading must be text."),
                          ({**OWN, "lines": ["x"] * 41}, "Pets at home: at most 40 lines."),
                          ({**OWN, "lines": "x"}, "Pets at home: its lines must be a list."),
                          ({**OWN, "lines": ["y" * 301]}, "The card's line under Pets at home is at most 300 characters.")]:
            with self.assertRaises(ValueError, msg=says) as err:
                ecard.check({"sections": {"custom-1": own}})
            self.assertEqual(str(err.exception), says)
        self.assertNotIn("custom-1", ecard.check({"sections": {"custom-1": {"heading": "", "lines": ["x"]}}})["sections"],
                         "no heading: dropped with its lines")

    def test_a_card_saved_before_is_as_it_was(self):
        old = {"name": "Robin Q. Example", "order": ["medications", "alerts"], "sections": {"alerts": {"lines": ["DNR (fictional)"]}}, "qr": {"on": True}}
        self.assertEqual((set(ecard.empty()["sections"]), ecard.empty()["order"]), (set(ecard.IDS), list(ecard.IDS)))
        self.assertEqual((ecard.version(ecard.empty()), ecard.version(old)), ("8532d2350e581ccf10fb", "5f0786d5faf82fb73317"),
                         "dev's versions (1083ff0b): a card saved before is the version it was")

    def test_view_says_a_section_of_ones_own_as_any(self):
        card = ecard.check({"order": ["alerts", "custom-1"], "sections": {"alerts": {"lines": ["DNR"]}, "custom-1": OWN,
                            "custom-2": {"heading": "Nothing under it"}, "custom-3": {**OWN, "heading": "On neither", "print": False},
                            "custom-4": {**OWN, "heading": "Lock screen too", "lock": True}}})
        v = emergency.view(card, "Robin")
        self.assertEqual(v["parts"][1], {"id": "custom-1", "heading": "Pets at home", "lines": ["Two cats, indoors only", "A neighbour has a key"],
                                         "print": True, "lock": False, "nouns": ["line", "lines"]})
        self.assertEqual([p["id"] for p in v["parts"]], ["alerts", "custom-1", "custom-4"], "none under it, or on neither file: left out")
        self.assertEqual([p["id"] for p in emergency.lock_parts(v)], ["alerts", "custom-4"])

    def test_qr_code_leaves_sections_of_ones_own_out_first(self):
        card = ecard.empty()
        card["sections"]["alerts"]["lines"] = [{"text": "Irradiated blood products only", "from": ""}]
        card["sections"]["devices"]["lines"] = [{"text": f"Fictional device {i} " + "x" * 40, "from": ""} for i in range(8)]
        card["sections"]["medications"]["lines"] = [{"text": f"Fictional medication {i}: 10 mg daily " + "y" * 30, "from": ""} for i in range(12)]
        card["sections"]["allergies"]["lines"] = [{"text": "Penicillin (hives), severe", "from": ""}]
        card["sections"]["custom-1"] = {"heading": "Pets at home", "lines": [f"Own line {i} " + "z" * 52 for i in range(2)]}
        card["order"] = ["alerts", "custom-1", "devices", "medications", "allergies"] + [i for i in ecard.IDS if i not in ("alerts", "devices", "medications", "allergies")]
        card["qr"]["on"], card["saved"] = True, "2026-11-28"
        v = emergency.view(ecard.check(card), "Robin (fictional)")
        text, left = v["qr"]["text"], v["qr"]["left"]
        self.assertLessEqual(len(text.encode()), emergency.QR_MOST)
        self.assertEqual([(x["id"], x["left"], x["of"]) for x in left][0], ("custom-1", 2, 2), "right after the alerts, yet left out first")
        self.assertEqual([x["id"] for x in left], ["custom-1", "devices", "medications"], "in the card's order")
        self.assertNotIn("PETS AT HOME", text)
        self.assertIn("- Penicillin (hives), severe", text)
        self.assertEqual(emergency._qr_note(v), f"Not in the QR code (too long for one): Pets at home, devices and implants, {left[2]['left']} of 12 current medications.")
        short = ecard.check({"order": ["alerts", "custom-1", "allergies"], "qr": {"on": True},
                             "sections": {"alerts": {"lines": ["DNR"]}, "custom-1": OWN, "allergies": {"lines": ["Latex"]}}})
        self.assertIn("CRITICAL ALERTS\n- DNR\nPETS AT HOME\n- Two cats, indoors only\n- A neighbour has a key\nALLERGIES",
                      emergency.view(short, "Robin")["qr"]["text"], "when it fits: in the card's order")
        self.assertEqual(emergency._left_said({"id": "custom-1", "heading": "Pets at home", "left": 2, "of": 5}), "2 of 5 lines of Pets at home")
        self.assertEqual(emergency._left_said({"id": "devices", "heading": "Devices and implants", "left": 8, "of": 8}), "devices and implants")

    def test_pdf_lines_cover_a_headings_characters(self):
        v = emergency.view(ecard.check({"sections": {"custom-1": {"heading": "Łódź contacts", "lines": ["Ana: 555 0100"]},
                                                     "custom-2": {"heading": "Žiga lock only", "print": False, "lock": True, "lines": ["x"]}}}), "Robin")
        self.assertIn({"part": "Section heading", "text": "ŁÓDŹ CONTACTS", "prints": pdfdoc.plain("ŁÓDŹ CONTACTS")}, v["pdfLines"],
                      "a heading of one's own, as it prints (in capitals)")
        self.assertIn("Ł", [x["char"] for x in v["pdfChanged"]])
        self.assertFalse([x for x in v["pdfLines"] if "ŽIGA" in x["text"]], "not printed: not said")
        self.assertEqual(emergency.view(ecard.check({"sections": {"custom-1": OWN}}), "Robin")["pdfLines"], [])

    def test_pdfs_print_a_section_of_ones_own(self):
        v = emergency.view(ecard.check({"order": ["alerts", "custom-1"], "sections": {
            "alerts": {"lines": ["DNR"]}, "custom-1": OWN, "custom-2": {**OWN, "heading": "Lock screen alone", "print": False, "lock": True},
            "custom-3": {"heading": "W" * 40, "lines": ["Wide heading"]}}}), "Robin")
        for paper in ("letter", "a4"):
            for form in ("page", "wallet"):
                with self.subTest(paper=paper, form=form):
                    drawn = Rules._drawn(emergency.render_pdf(v, paper, form))
                    texts = [r[5] for r in drawn]
                    for t in ("PETS AT HOME", "Two cats, indoors only", "A neighbour has a key"):
                        self.assertIn(t, texts)
                    self.assertLess(texts.index("CRITICAL ALERTS"), texts.index("PETS AT HOME"), "in the card's order")
                    self.assertNotIn("LOCK SCREEN ALONE", texts, "on the lock screen alone: not printed")
                    wide = [r for r in drawn if r[4] and r[5].startswith("W")]
                    self.assertEqual("".join(r[5] for r in wide), "W" * 40, "a long heading wrapped, every letter kept")
                    room = emergency.WALLET_W - 12 if form == "wallet" else emergency.PAPER[paper][0] - 2 * emergency.MARGIN
                    for r in wide:
                        self.assertLessEqual(pdfdoc.width(r[5], r[3], True), room, (r[5], r[3]))

    def test_the_wallet_card_cuts_sections_of_ones_own_first(self):   # Owner question 1 (b)
        """Two sections of one's own right after the alerts and a longer list of medications: too much for the wallet card
        even in its smallest type. Cutting the longest first (as before #1697) cut the medications; one's own give way
        first now, every medication kept."""
        long = lambda n, w: [f"{w} {k}, a line long enough to wrap onto a second row" for k in range(n)]   # noqa: E731
        card = ecard.check({"order": ["alerts", "custom-1", "custom-2", "medications"], "sections": {
            "alerts": {"lines": ["DNR"]}, "custom-1": {"heading": "Pets at home", "lines": long(16, "Pet note")},
            "custom-2": {"heading": "Religious wishes", "lines": long(16, "Wish")}, "medications": {"lines": long(32, "Fictional medication")}}})
        drawn = Rules._drawn(emergency.render_pdf(emergency.view(card, "Robin"), "letter", "wallet"))
        under, head = {}, None
        for r in drawn:
            if r[1] in (emergency.MARGIN + 4, emergency.MARGIN + 12):   # (the column)
                if r[4] and r[5] in ("CRITICAL ALERTS", "PETS AT HOME", "RELIGIOUS WISHES", "CURRENT MEDICATIONS"):
                    head = r[5]
                elif head:
                    under.setdefault(head, []).append(r[5])
        self.assertFalse([t for t in under.get("CURRENT MEDICATIONS", []) if t.startswith("and ")], under.get("CURRENT MEDICATIONS"))
        self.assertEqual(len([t for t in under["CURRENT MEDICATIONS"] if t.startswith("Fictional medication ")]), 32, "every medication kept")
        for h in ("PETS AT HOME", "RELIGIOUS WISHES"):
            self.assertTrue([t for t in under[h] if t.startswith("and ")], (h, under[h]))
        # (review M4) past their floor: one's own at none (heading and "and 4 more" each), then the others as before
        # #1697, the longest first, in the smallest type
        card = ecard.check({"order": ["alerts", "custom-1", "custom-2", "medications", "conditions"], "sections": {
            "alerts": {"lines": ["DNR"]}, "custom-1": {"heading": "Pets at home", "lines": long(4, "Pet note")},
            "custom-2": {"heading": "Religious wishes", "lines": long(4, "Wish")}, "medications": {"lines": long(40, "Fictional medication")},
            "conditions": {"lines": long(30, "Fictional condition")}}})
        drawn = Rules._drawn(emergency.render_pdf(emergency.view(card, "Robin"), "letter", "wallet"))
        texts = [r[5] for r in drawn]
        for h in ("PETS AT HOME", "RELIGIOUS WISHES"):
            self.assertEqual(texts[texts.index(h) + 1], "and 4 more: see the full-page card", h)
        self.assertEqual([len([t for t in texts if t.startswith(f"Fictional {w} ")]) for w in ("medication", "condition")], [28, 28],
                         "then the longest first: 40 and 30 lines, 28 of each shown")
        self.assertIn("and 12 more: see the full-page card", texts)
        self.assertEqual(sorted({r[3] for r in drawn if r[5].startswith("Fictional ")}), [5.5])

    def test_the_wallet_card_cuts_ones_own_before_its_type_gets_smaller(self):   # Owner question 1 (b), review I1
        """35 medications fit the Letter wallet card in its largest type (8 pt); a 2-line "Pets at home" after them made
        the whole card, medications too, print at 7.5 pt to keep its 2 lines. At each size one's own give way first: the
        medications stay at 8 pt, and Pets at home says "and 2 more". (With 36, even none of its lines fits at 8 pt, its
        heading and "and 2 more" two rows still: then, and only then, the type gets smaller.)"""
        def drawn(pets):
            secs = {"alerts": {"lines": ["DNR"]}, "allergies": {"lines": ["Penicillin, hives", "Latex"]},
                    "contacts": {"lines": ["Sam Example, spouse: 555 0100"]},
                    "medications": {"lines": [f"Fictional medication {k}, 10 mg daily" for k in range(35)]}}
            order = ["alerts", "allergies", "contacts", "medications"]
            if pets:
                secs["custom-1"], order = {"heading": "Pets at home", "lines": ["Two cats, indoors only", "Neighbour with a key"]}, order + ["custom-1"]
            return Rules._drawn(emergency.render_pdf(emergency.view(ecard.check({"order": order, "sections": secs}), "Robin"), "letter", "wallet"))
        meds = lambda d: [r for r in d if r[5].startswith("Fictional medication ")]   # noqa: E731
        self.assertEqual(sorted({r[3] for r in meds(drawn(False))}), [8.0], "without it: the largest type")
        d = drawn(True)
        self.assertEqual((sorted({r[3] for r in meds(d)}), len(meds(d))), ([8.0], 35), "every medication, in the type it has without Pets at home")
        texts = [r[5] for r in d]
        self.assertEqual(texts[texts.index("PETS AT HOME") + 1:texts.index("PETS AT HOME") + 2], ["and 2 more: see the full-page card"],
                         "Pets at home gives way, to none")

    def test_a_card_at_the_editors_limits_with_five_of_ones_own_makes_its_pdfs_in_seconds(self):
        import time
        sections = {i: {"print": True, "lines": [{"text": f"{n:02d} " + ("W" * 296 if n % 2 else ("word " * 58).strip() + " " + "m" * 5)}
                                                  for n in range(ecard.MOST_LINES)]} for i in ecard.IDS + ecard.CUSTOM}
        sections["alerts"]["lines"] = [{"text": "Q" * ecard.MOST_TEXT} for _ in range(ecard.MOST_LINES)]
        for i in ecard.CUSTOM:
            sections[i]["heading"] = "W" * ecard.MOST_HEADING
        v = emergency.view(ecard.check({"name": "N" * ecard.MOST_NAME, "sections": sections}), "Robin")
        self.assertEqual([p["id"] for p in v["parts"]][-ecard.MOST_CUSTOM:], list(ecard.CUSTOM))
        for form in ("wallet", "page"):
            t = time.time()
            pdf = emergency.render_pdf(v, "letter", form)
            took = time.time() - t
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertLess(took, 2, f"{form}: {took:.1f} s")

    def test_lock_screen_image_has_one_only_when_ticked_and_cuts_it_first(self):   # Owner question 1 (b)
        sections = {"alerts": {"lines": ["DNR"]}, "allergies": {"lines": ["Penicillin, hives"]}, "blood": {"lines": ["O negative"]},
                    "contacts": {"lines": ["Sam Example: 555 0100", "Alex Example: 555 0101"]},
                    "medications": {"lock": True, "lines": [f"Fictional medication {k} 5 mg" for k in range(5)]},
                    "custom-1": {"heading": "Pets at home", "lock": True, "lines": [f"Pet note {k}, short" for k in range(6)]}}
        card = ecard.check({"order": ["alerts", "custom-1"], "sections": sections, "qr": {"on": False}})
        got = ec_canvas(emergency.view(card, "Robin (fictional)"))   # (cut by the others first, as before #1697: "and 4 more medications")
        self.assertIn("and 5 more lines", got["lines"], "its own noun, and cut first: down to its first line")
        for k in range(5):
            self.assertIn(f"Fictional medication {k} 5 mg", got["lines"], "every medication kept")
        self.assertEqual([(x["id"], x["left"], x["of"]) for x in got["cut"]], [("custom-1", 5, 6)])
        # (review M4) a sixth medication: one's own at its first line isn't room enough, then the medications are cut
        sections["medications"]["lines"].append("Fictional medication 5 5 mg")
        got = ec_canvas(emergency.view(ecard.check({"order": ["alerts", "custom-1"], "sections": sections}), "Robin (fictional)"))
        self.assertEqual([(x["id"], x["left"], x["of"]) for x in got["cut"]], [("custom-1", 5, 6), ("medications", 2, 6)])
        sections["custom-1"]["lock"] = False
        got = ec_canvas(emergency.view(ecard.check({"order": ["alerts", "custom-1"], "sections": sections}), "Robin (fictional)"))
        self.assertFalse([t for t in got["lines"] if t.startswith("Pet note") or t == "PETS AT HOME"], "not ticked: not on the image")

    def test_lock_screen_image_cuts_ones_own_before_its_type_gets_smaller(self):   # Owner question 1 (b), review I1
        """An 8-line "Pets at home" on the lock screen beside the alerts, an allergy and a contact made the type smaller
        and smaller (to 36.57 px from 53 on 900x1400) to keep its lines. At each size it gives way first, to its first
        line ("and 7 more lines": two rows, as a section of two lines is), so the type is the size a 2-line one has."""
        def canvas(n):
            secs = {"alerts": {"lines": ["DNR"]}, "allergies": {"lines": ["Penicillin, hives"]}, "contacts": {"lines": ["Sam Example: 555 0100"]},
                    "custom-1": {"heading": "Pets at home", "lock": True, "lines": [f"Pet note {k}, short" for k in range(n)]}}
            return ec_canvas(emergency.view(ecard.check({"sections": secs}), "Robin (fictional)"))
        two, eight = canvas(2), canvas(8)
        self.assertEqual(two["cut"], [], "two lines fit whole")
        self.assertEqual([(x["id"], x["left"], x["of"]) for x in eight["cut"]], [("custom-1", 7, 8)])
        self.assertIn("and 7 more lines", eight["lines"])
        self.assertEqual(eight["size"], two["size"], "the type no smaller than with two lines")
        for t in ("DNR", "Penicillin, hives", "Sam Example: 555 0100"):
            self.assertIn(t, eight["lines"])

    def test_the_pages_limits_and_words_match_the_servers(self):
        from pagejs import page_js
        got = page_js("[EC_OWN_MOST, EC_HEAD_MOST, EC_OWN, ecLeftSaid({id: 'custom-1', heading: 'Pets at home', left: 2, of: 5}), "
                      "ecLeftSaid({id: 'custom-2', heading: 'Pets at home', left: 5, of: 5}), ecLeftSaid({id: 'devices', heading: 'Devices and implants', left: 3, of: 8})]",
                      ["emergency.js"])
        self.assertEqual(got, [ecard.MOST_CUSTOM, ecard.MOST_HEADING, list(ecard.CUSTOM), "2 of 5 lines of Pets at home", "Pets at home", "3 of 8 devices and implants"])


class Problems(unittest.TestCase):
    def test_allergies(self):
        allergies, nka, nka_src = problems.allergies(DATA)
        self.assertEqual([(a["name"], a["reactions"], a["severity"]) for a in allergies], [("Penicillin", ["Hives", "Wheezing"], "Severe")],
                         "one per substance, its reactions together; a resolved one left out")
        self.assertEqual((nka, nka_src), ("", ""))
        none = {"problems": [{**ALLERGY, "name": "Allergy: No known allergies", "substance": "No known allergies", "code": "716186003"}]}
        self.assertEqual(problems.allergies(none), ([], "No known allergies", "Maple Street Clinic"), "a record that says so, in its words, and who")
        self.assertEqual(problems.allergies({"problems": [{**ALLERGY, "name": "Allergy: NKDA", "substance": "NKDA"}]}), ([], "NKDA", "Maple Street Clinic"))

    def test_allergies_newer_record_without_source_keeps_known_source(self):
        rows, _, _ = problems.allergies({"problems": [
            {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2016-01-01", "src": "Clinic A"},
            {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2021-01-01", "src": ""}]})
        self.assertEqual([(r["date"], r["src"]) for r in rows], [("2021-01-01", "Clinic A")], "a newer record with no source keeps the known one")

    def test_allergies_criticality_and_newest_source(self):
        rows, _, _ = problems.allergies({"problems": [
            {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2016-01-01", "src": "Clinic A"},
            {**ALLERGY, "name": "Allergy: peanut", "substance": "peanut", "date": "2021-05-05", "src": "Clinic B", "criticality": "High"},
            {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2019-01-01", "src": "Clinic C", "criticality": "Low"}]})
        self.assertEqual([(r["name"], r["criticality"], r["src"], r["date"]) for r in rows], [("Peanut", "High", "Clinic B", "2021-05-05")],
                         "merged; the first criticality given, as severity; the newest record's source")

    def test_allergies_whose_records_disagree(self):
        """The worst severity and criticality any record gives, with that record's source; the others said, each with its own."""
        rec = lambda src, date, **k: {**ALLERGY, "name": "Allergy: Penicillin", "substance": "Penicillin", "src": src, "date": date, **k}   # noqa: E731
        a = rec("Clinic A", "2015-01-01", severity="Mild", criticality="Low", reactions=["Rash"])
        b = rec("Hospital B", "2023-01-01", severity="severe", criticality="high", reactions=["Anaphylaxis"])
        for rows in ([a, b], [b, a], [a, {**b, "date": "2010-01-01"}]):
            ((r,), _, _) = problems.allergies({"problems": rows})
            self.assertEqual((r["severity"].lower(), r["criticality"].lower(), r["src"]), ("severe", "high", "Hospital B"))
            self.assertEqual(summary.allergy_level(r), "severe (Hospital B), Mild (Clinic A) · Criticality: high (Hospital B), Low (Clinic A)")
            self.assertIn("severe (also recorded as mild)", emergency.allergy_line(r))
        # the severity from one, the criticality from another: both sources; words that aren't a grade are kept, never above one
        ((r,), _, _) = problems.allergies({"problems": [rec("Clinic A", "2015-01-01", severity="Moderate"), rec("Clinic B", "2016-01-01", severity="Unknown"),
                                                        rec("Clinic C", "2017-01-01", criticality="Unable to assess"), rec("Clinic D", "2018-01-01", criticality="High")]})
        self.assertEqual((r["severity"], r["criticality"], r["src"]), ("Moderate", "High", "Clinic A, Clinic D"))
        self.assertEqual(summary.allergy_level(r), "Moderate (Clinic A), Unknown (Clinic B) · Criticality: High (Clinic D), Unable to assess (Clinic C)")
        ((r,), _, _) = problems.allergies({"problems": [a, {**a, "src": "Clinic C", "date": "2020-01-01"}]})
        self.assertEqual((summary.allergy_level(r), r["src"]), ("Mild · Criticality: Low", "Clinic C"), "records that agree: said once")

    def test_severities_in_the_records_own_wordings(self):
        """C-CDA's and SNOMED's names for a severity, and other words for one, are graded as the plain ones; a word that
        can't be graded is said to be so, with its source, never put under a mild one as if it were less."""
        rec = lambda src, date, **k: {**ALLERGY, "name": "Allergy: Penicillin", "substance": "Penicillin", "reactions": [], "src": src, "date": date, **k}   # noqa: E731
        one = lambda *rows: problems.allergies({"problems": list(rows)})[0][0]   # noqa: E731
        mild = rec("Clinic A", "2024-01-01", severity="Mild")
        for words, said in (("Life threatening severity", "life threatening"), ("Life-threatening", "life-threatening"), ("Fatal", "fatal"), ("Fatal reaction", "fatal"),
                            ("Severe (severity modifier)", "severe"), ("Severe reaction", "severe"), ("High", "high"), ("Very severe", "very severe"),
                            ("Moderate (severity modifier)", "moderate"), ("Medium", "medium"), ("Mild to moderate", "mild to moderate"), ("Moderate to severe", "moderate to severe")):
            for b in (rec("Hospital B", "2010-01-01", severity=words), rec("Hospital B", "2025-01-01", severity=words)):
                r = one(mild, b)
                self.assertEqual((r["severity"], r["src"], emergency.allergy_line(r)), (words, "Hospital B", f"Penicillin, {said} (also recorded as mild)"))
        for words, level in (("Life threatening severity", True), ("Severe (severity modifier)", True), ("High", True), ("Fatal", True), ("Moderate to severe", False),
                             ("Mild (qualifier value)", False), ("Not severe", False), ("Non-severe", False), ("", False)):
            self.assertEqual(problems.grave(words), level, words)
        r = one(rec("Hospital B", "2025-01-01", severity="Mild (qualifier value)"), rec("Clinic A", "2010-01-01", severity="Severe"))
        self.assertEqual((r["severity"], r["src"]), ("Severe", "Clinic A"), "the older one, being the worse")
        r = one(rec("Clinic A", "2010-01-01", severity="Severe"), rec("Hospital B", "2020-01-01", severity="Severe (severity modifier)"))
        self.assertNotIn("said", r, "one severity in two wordings: said once")
        for words in ("Brisk", "Non-severe", "3"):
            r = one(mild, rec("Hospital B", "2010-01-01", severity=words))
            self.assertEqual(emergency.allergy_line(r), f"Penicillin, mild (also recorded as “{words.lower()}”, not ranked here)")
            self.assertEqual((summary.allergy_level(r), r["src"]), (f"Mild (Clinic A), “{words}” (Hospital B, not ranked here)", "Clinic A, Hospital B"))
        r = one(mild, rec("Hospital B", "2025-01-01", severity="Unknown"))
        self.assertEqual((emergency.allergy_line(r), r["src"]), ("Penicillin, mild (also recorded as unknown)", "Clinic A"), "no information isn't a grade")
        for words in ("High", "High criticality", "High risk", "CRITH"):
            self.assertEqual(emergency.allergy_line(one(rec("Clinic A", "2020-01-01", criticality=words), rec("Clinic B", "2021-01-01", criticality="Low risk"))),
                             f"Penicillin, criticality {'high risk' if 'risk' in words else 'high'} (also recorded as low risk)")

    def test_an_allergy_active_in_one_record_and_resolved_in_another(self):
        """The resolved record's severity and reactions are kept beside the active one's, and it's said; one that is
        resolved everywhere, refuted or entered in error stays out."""
        rec = lambda src, **k: {**ALLERGY, "name": "Allergy: Penicillin", "substance": "Penicillin", "src": src, **k}   # noqa: E731
        a = rec("Clinic A", date="2015-01-01", status="Active", severity="Mild", reactions=["Rash"])
        b = rec("Hospital B", date="2023-01-01", status="Resolved", severity="Severe", reactions=["Anaphylaxis"])
        for rows in ([a, b], [b, a]):
            ((r,), _, _) = problems.allergies({"problems": rows})
            self.assertEqual((r["severity"], r["reactions"], r["src"], r["date"]), ("Severe", ["Rash", "Anaphylaxis"], "Hospital B", "2015-01-01"))
            self.assertEqual(emergency.allergy_line(r), "Penicillin (Rash, Anaphylaxis), severe (also recorded as mild), also recorded as resolved (Hospital B)")
            self.assertEqual(summary.allergy_level(r), "Severe (Hospital B), Mild (Clinic A) · Also recorded as resolved (Hospital B)")
        ((r,), _, _) = problems.allergies({"problems": [rec("Clinic A", reactions=[], severity=""), rec("", status="inactive", reactions=[], severity="")]})
        self.assertEqual((emergency.allergy_line(r), summary.allergy_level(r)), ("Penicillin, also recorded as inactive", "Also recorded as inactive"))
        for status in ("refuted", "entered-in-error", "Entered in error"):
            ((r,), _, _) = problems.allergies({"problems": [a, {**b, "status": status}]})
            self.assertEqual(emergency.allergy_line(r), "Penicillin (Rash), mild", status)
        self.assertEqual(problems.allergies({"problems": [b, {**b, "src": "Clinic C"}]})[0], [])

    def test_none_known_says_what_of(self):
        """A record of no known food (drug, environmental) allergies says that, never "No known allergies"; every one kept; and
        the Overview's count leaves them out."""
        rows = [{**ALLERGY, "name": "Allergy: NKFA", "substance": "NKFA", "code": "429625007", "src": "Clinic A"},
                {**ALLERGY, "name": "Allergy: No known drug allergy", "substance": "No known drug allergy", "src": "Clinic B"},
                {**ALLERGY, "name": "Allergy: No known drug allergy", "substance": "no known drug allergy", "src": "Clinic B"}]
        self.assertEqual(problems.allergies({"problems": rows}), ([], "No known food allergies (as recorded by Clinic A); No known drug allergy", "Clinic B"))
        for code, words in (("716186003", "No known allergies"), ("409137002", "No known drug allergies"), ("428607008", "No known environmental allergies")):
            self.assertEqual(problems.allergies({"problems": [{**ALLERGY, "name": "Allergy: None", "substance": "None", "code": code}]})[1], words)
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            peanut = {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut"}
            js = open(os.path.join(ROOT, "www", "js", "overview.js"), encoding="utf-8").read()
            self.assertIn("allergies.length - allergies.filter(ovNoneKnown).length", js)
            line = next(x for x in js.splitlines() if x.startswith("const ovNoneKnown = "))
            self.assertEqual(page_js(f"{json.dumps([*rows, peanut])}.map(ovNoneKnown)", [], line.replace("const ", "var ", 1)), [True, True, True, False])

    def test_a_status_ruled_out_or_entered_by_mistake_however_it_is_joined(self):
        """A stored "refuted" or "entered in error", however its words are joined and also with more words after it, is neither an
        allergy nor a condition; "Not refuted" and other words are."""
        wrong = ("refuted", "Refuted by test", "RefutedByTest", "Refuted (disorder)", "entered-in-error", "entered_in_error", "Entered in error",
                 "EnteredInError", "enteredinerror", "ENTERED-IN-ERROR", "Entered in error by the clinic", "Refuted (inactive)")
        kept = ("Not refuted", "not entered in error", "Active", "Unrefuted", "Refutedness", "", "Refuted, then confirmed", "Refuted - active again",
                "Refuted? No longer", "entered_in_error_not", "Entered in error; confirmed since")
        for status in (*wrong, *kept):
            with self.subTest(status):
                a = {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "status": status}
                c = {"type": "Diagnosis", "name": "Asthma", "status": status}
                want = 0 if status in wrong else 1
                self.assertEqual(len(problems.allergies({"problems": [a]})[0]), want)
                self.assertEqual(len(problems.conditions({"problems": [c]})), want)
                self.assertEqual(problems.has_allergy({"problems": [a]}), bool(want))
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            js = open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8").read()
            line = next(x for x in js.splitlines() if x.startswith("const wrongStatus = "))
            self.assertEqual(page_js(f"{json.dumps([*wrong, *kept])}.map(wrongStatus)", [], line.replace("const ", "var ", 1)),
                             [True] * len(wrong) + [False] * len(kept))

    def test_none_known_one_line_for_each_kind(self):
        """The general ones are one line with all their sources; no known food (drug, ...) allergies each its own, with its own."""
        rec = lambda words, src, **k: {**ALLERGY, "name": f"Allergy: {words}", "substance": words, "src": src, **k}   # noqa: E731
        said = lambda *rows: summary.allergy_none(dict(zip(("rows", "nka", "nka_src"), problems.allergies({"problems": list(rows)}))))   # noqa: E731
        general = [rec("No Known Allergies", "Clinic A"), rec("NKA", "Clinic B"), rec("No known allergy", "Clinic C"), rec("No allergies", "Clinic A")]
        self.assertEqual(said(*general), "No Known Allergies (as recorded by Clinic A, Clinic B, Clinic C)")
        food, drug = rec("No known food allergies", "Clinic A"), rec("NKDA", "Clinic B")
        self.assertEqual(said(food, drug, rec("No known drug allergies", "Clinic C")),
                         "No known food allergies (as recorded by Clinic A); NKDA (as recorded by Clinic B, Clinic C)")
        self.assertEqual(said({**food, "src": ""}, *general[:2]), "No known food allergies (as recorded); No Known Allergies (as recorded by Clinic A, Clinic B)")
        self.assertEqual(said(rec("No known latex allergy", "Clinic A"), rec("No known allergies", "Clinic B")),
                         "No known latex allergy (as recorded by Clinic A); No known allergies (as recorded by Clinic B)")
        self.assertEqual(said(rec("No known food or drug allergies", "Clinic A"), food), "No known food or drug allergies (as recorded by Clinic A); No known food allergies (as recorded by Clinic A)")
        self.assertEqual([w for w, _ in problems.none_known({"problems": [*general, food, drug]})], ["No Known Allergies", "No known food allergies", "NKDA"])

    def test_none_known_but_one_is_never_left_out(self):
        """"No known drug allergies except penicillin" names an allergy: said in its own words, in either order beside a record that
        only says none is known, beside another allergy, and with none known's code."""
        rec = lambda words, src, **k: {**ALLERGY, "name": f"Allergy: {words}", "substance": words, "src": src, **k}   # noqa: E731
        names = lambda *rows: [a["name"] for a in problems.allergies({"problems": list(rows)})[0]]   # noqa: E731
        plain, peanut = rec("No known drug allergies", "Clinic A"), rec("Peanut", "Clinic C")
        for words in ("No known drug allergies except penicillin", "NKDA except sulfa", "No known allergies other than latex", "NKDA; reacts to latex", "No known drug allergies, but penicillin gave a rash",
                      "NKDA (penicillin rash as a child)", "No allergies apart from penicillin", "No known drug or penicillin-free food allergies: see note",
                      "NKDA, latex", "NKDA. Latex allergy", "No known drug, latex allergy", "No known allergies to drugs, latex", "No known drug allergies, food: peanut", "No known drug allergies [penicillin]",
                      "No known drug allergies \u2014 penicillin", "No known drug allergies\nPenicillin", "No known drug allergies\u00a0/ penicillin"):
            more = rec(words, "Clinic B")
            with self.subTest(words):
                got = " ".join(words.split())
                self.assertEqual([[" ".join(x.split()) for x in xs] for xs in (names(plain, more), names(more, plain), names(more), names({**more, "code": "409137002"}))], [[got]] * 4)
                self.assertEqual(len(names(plain, more, peanut)), 2)
                self.assertEqual(problems.allergies({"problems": [plain, more]})[0][0]["src"], "Clinic B")
        for words in ("No known drug allergies.", "NKDA", "nka", "NKA, NKDA", "NKDA/NKFA", "No known allergies (NKA)", "NKDA (No Known Drug Allergies)", "NKDA - No known drug allergies", "No known food or drug allergies",
                      "No known food, drug, or environmental allergies", "No known latex allergy", "No known allergies to medications", "No known allergies to any food or drug", "No known allergies on file", "No Known Medication Allergies", "No known allergy (situation)", "No Known Allergies [NKA]", "No known drug allergies \u2014 NKDA",
                      "No known allergies/intolerances", "No known allergies & intolerances", "No known allergies (confirmed)",
                      "No known drug allergies or intolerances", "No allergies recorded", "No known allergy", "No known active allergies"):
            with self.subTest(words):
                self.assertEqual((names(rec(words, "Clinic B"), peanut), problems.allergies({"problems": [rec(words, "Clinic B")]})), (["Peanut"], ([], words, "Clinic B")))

        # the code alone speaks only where the words don't; and a reaction is never dropped with the words beside it
        for words in ("Penicillin", "Patient has no known drug allergies except penicillin", "Allergies: none except penicillin"):
            self.assertEqual(names(plain, rec(words, "Clinic B", code="409137002")), [words])
        for words in ("", "None", "None known", "Allergies", "Not on file"):
            self.assertEqual(problems.allergies({"problems": [rec(words, "Clinic B", code="409137002")]}), ([], "No known drug allergies", "Clinic B"))
        (a,), nka, _ = problems.allergies({"problems": [plain, rec("NKDA", "Clinic B", reactions=["Hives from penicillin"])]})
        self.assertEqual((a["name"], a["reactions"], nka), ("NKDA", ["Hives from penicillin"], "No known drug allergies"))
        self.assertEqual(names(rec("NKDA", "Clinic B", reactions=["None"])), [])
        # a very long text, as a file may carry, is an allergy's and read at once (it took 13 seconds)
        long, start = "-" * 60000 + "x", time.monotonic()
        for p in (rec(long, "Clinic B"), rec("NKDA", "Clinic B", reactions=[long])):
            self.assertEqual((len(problems.allergies({"problems": [p]})[0]), problems.has_allergy({"problems": [p]})), (1, True))
        self.assertLess(time.monotonic() - start, 2)
        self.assertTrue(problems.has_allergy({"problems": [rec("No known drug allergies except penicillin", "Clinic B", code="409137002")]}))
        self.assertFalse(problems.has_allergy({"problems": [rec("No known food allergies", "Clinic B", code="429625007")]}))

    NONE_KNOWN = ("NKFA (no known food allergies)", "NKFA", "N.K.D.A.", "N.K.A.", "n.k.d.a", "N. K. D. A.", "NKDA.", "none known", "Allergies: none known", "Allergies: NKDA",
                  "Food allergies: none known", "Allergies: no known allergies.", "No drug allergies", "No food allergies", "No medication allergies", "No known allergies.",
                  "No known drug allergies.", "NO KNOWN ALLERGIES", "  No  known allergies ", "NKDA; NKFA", "Drug allergies: NKDA", "Food allergies: NKFA",
                  "Medication allergies: no known drug allergies", "Drug allergies: none known; NKFA", "Allergies: no known allergies (confirmed)", "NKDA; verified", "No drug allergy",
                  "No food or drug allergies", "No drug allergies (NKDA)", "Food allergies: none known; NKDA", "No known history of drug allergy (situation)",
                  "No known animal allergy (situation)", "No known insect allergy (situation)", "No known latex allergy (situation)", "No known Hevea brasiliensis latex allergy (situation)",
                  "No known environmental allergy (situation)", "No known allergy (situation)")
    # (some only say that nobody wrote or said one: what stood beside them may be lost)
    STILL_LISTED = ("No known drug allergies except penicillin", "NKDA; latex", "None reported for food, peanuts cause hives", "Denies allergies to penicillin but reports rash with sulfa",
                    "Denies allergies to penicillin", "Denies allergies except sulfa", "Denies allergies; penicillin gave a rash", "Denies drug allergies, latex", "Denies penicillin allergy",
                    "Denies", "N.K.D.A. except sulfa", "N.K.D.A., latex", "N.K.D.A. Penicillin", "N.K.D.A. (penicillin)", "None recorded except latex", "None recorded: penicillin",
                    "None reported; peanuts", "None known (penicillin rash)", "None known, latex", "None recorded. Latex", "None but penicillin", "None other than aspirin",
                    "Allergies: none known except penicillin", "Allergies: penicillin", "Allergies: none, latex", "Allergies: none known; latex", "Allergies: latex. None other known",
                    "Latex allergy. None known", "Latex allergy: none known before 2020", "Latex: none known", "Penicillin: none reported", "Food allergy. None known.",
                    "Drug allergies: none. Food allergies: peanut", "Other allergies: none", "No drug allergies, peanuts", "No drug allergies but latex", "No food allergies (shellfish)",
                    "No drug allergies: see penicillin", "NKFA (peanut)", "NKFA, peanut", "NKFA - shellfish", "NKFA (no known food allergies except egg)", "No penicillin",
                    "No longer allergic to eggs", "No known allergies. Bee stings", "No known allergies?", "NKDAlin", "None", "Unknown", "Not on file", "Allergies", "Confirmed", "Penicillin",
                    "Drug allergy: confirmed. No known food allergies", "Allergies: confirmed; no known food allergies", "Confirmed. No known food allergies", "Drug allergy: NKFA",
                    "Food allergies: NKDA", "Allergy: finding (no known allergies)", "Verified: NKDA", "Drug allergies: no known allergies", "Drug allergies: no known latex allergy",
                    "Food allergies: none known; confirmed drug allergy", "Drug allergies: NKDA, food: confirmed", "NKDA; confirmed; confirmed", "Drug or food allergies: NKDA",
                    "Drug allergies: confirmed", "None recorded", "None reported", "None documented", "None recorded.", "None on file", "Denies allergies", "Denies allergies.",
                    "Patient denies allergies", "Denies any known drug allergies", "Denies food or drug allergies", "Denies allergies to medications", "Allergies: None",
                    "Drug allergies: none reported", "No reported allergies", "No recorded allergies", "No documented drug allergies", "No current allergies", "No active allergies",
                    "No drug allergies recorded", "No drug allergies reported", "No drug allergies on file", "None at this time", "None noted", "None stated", "Reports no allergies",
                    "Patient reports no known allergies", "No latex allergy", "No adverse reactions", "No sensitivities", "No history of allergies", "No known history of penicillin allergy",
                    "No known animal allergy except cats", "No allergy information", "Allergies not on file", "Not asked", "Unable to obtain", "Allergies: none recorded; NKFA",
                    "Allergies: no allergies recorded", "Allergies: No known allergies reported", "NKFA; no allergies reported", "None known; no reported allergies", "Allergies: no known intolerances",
                    "Intolerances: none known", "Allergies: no adverse reactions")

    def test_none_known_in_other_words(self):   # #2140
        """Each phrase that says only that none is known is read as that, in its own words, on the Overview, the card and the summary; anything more, or
        words nobody wrote down here, stay an allergy, listed and counted, in their own words."""
        rec = lambda words, **k: {**ALLERGY, "name": f"Allergy: {words}", "substance": words, **k}   # noqa: E731
        for listed, table in ((False, self.NONE_KNOWN), (True, self.STILL_LISTED)):
            for words in table:
                with self.subTest(words):
                    said, p = " ".join(words.split()), rec(words)
                    rows, nka, _ = problems.allergies({"problems": [p]})
                    self.assertEqual(([r["name"] for r in rows], nka), ([said], "") if listed else ([], said))
                    self.assertEqual(problems.has_allergy({"problems": [p]}), listed)
                    self.assertEqual([bool(x.get("noneKnown")) for x in problems.marked([p])], [not listed])
                    self.assertEqual(summary.allergy_none({"rows": rows, "nka": nka, "nka_src": ""}), "" if listed else said + " (as recorded)")
                    # beside a real one, that one is always listed
                    self.assertEqual({r["name"] for r in problems.allergies({"problems": [p, rec("Peanut")]})[0]}, {"Peanut", said} if listed else {"Peanut"})

    def test_none_known_with_a_reaction_or_a_severity_is_listed(self):   # #2140
        for words in ("None known", "NKFA (no known food allergies)", "Allergies: none known", "NKDA"):
            for more in ({"reactions": ["Hives from penicillin"]}, {"reactions": "Rash with sulfa"}, {"severity": "Severe"}, {"severity": "Mild"}, {"severity": "Zzyzx"}, {"criticality": "High"}):
                with self.subTest(words, more=more):
                    p = {**ALLERGY, "name": f"Allergy: {words}", "substance": words, "code": "716186003", **more}
                    self.assertEqual([r["name"] for r in problems.allergies({"problems": [p]})[0]], [words])
                    self.assertTrue(problems.has_allergy({"problems": [p]}))
                    self.assertEqual(problems.marked([p])[0]["noneKnown"], False)
            for more in ({"reactions": ["None"]}, {"severity": "Unknown"}, {"severity": ""}, {"criticality": "Unable to assess"}):
                self.assertEqual(problems.allergies({"problems": [{**ALLERGY, "name": f"Allergy: {words}", "substance": words, **more}]})[0], [], more)

    def test_none_known_with_another_substances_code_is_listed(self):   # #2140
        """A code of a drug, food or substance system that doesn't itself say none is known names something; a portal's own id says nothing."""
        rec = lambda words, code, system: {**ALLERGY, "name": f"Allergy: {words}", "substance": words, "code": code, "system": system}   # noqa: E731
        for words in ("None known", "NKDA", "No known allergies", "None"):
            for code, system in (("7980", "RxNorm"), ("91936005", "SNOMED CT"), ("00093-1", "NDC"), ("J01CE", "ATC"), ("Q42T66VG0C", "http://fdasis.nlm.nih.gov"), ("207", "CVX"), ("Z88.0", "ICD-10-CM"),
                                 ("7980", "http://www.nlm.nih.gov/research/umls/rxnorm"), ("N0000", "2.16.840.1.113883.3.26.1.5"), ("1", "urn:oid:2.16.840.1.113883.6.345"), ("409137002", "RxNorm")):
                with self.subTest(words, code=code, system=system):
                    p = rec(words, code, system)
                    self.assertEqual((bool(problems.marked([p])[0].get("noneKnown")), problems.none_known({"problems": [p]}), problems.none_code(p)), (False, [], None))
                    self.assertEqual([r["name"] for r in problems.allergies({"problems": [p]})[0]], [words])
                    self.assertTrue(problems.has_allergy({"problems": [p]}))
        for code, system in (("716186003", "SNOMED CT"), ("409137002", "SNOMED CT"), ("429625007", "SNOMED CT"), ("428607008", "http://snomed.info/sct"), ("160244002", "SNOMED CT"), ("716184000", "SNOMED CT"),
                             ("NKA", "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"), ("NA", "http://terminology.hl7.org/CodeSystem/v3-NullFlavor"),
                             ("no-known-allergies", "http://hl7.org/fhir/uv/ips/CodeSystem/absent-unknown-uv-ips"), ("12345", "urn:oid:1.2.840.114350.1.13.0.1.7.2.1"),
                             ("987", "https://fhir.cerner.com/00000000-0000-0000-0000-000000000000/codeSet/963"), ("4711", None), ("4711", "")):
            with self.subTest(code=code, system=system):
                self.assertEqual(problems.allergies({"problems": [rec("NKDA", code, system)]})[0], [])
        # one of the codes with its own display
        for code, shown in (("716186003", "No known allergy (situation)"), ("409137002", "No known history of drug allergy (situation)"), ("409137002", "No known drug allergy (situation)"),
                            ("429625007", "No known food allergy (situation)"), ("428607008", "No known environmental allergy (situation)"), ("160244002", "No known allergies"),
                            ("716220001", "No known animal allergy (situation)"), ("428197003", "No known insect allergy (situation)"), ("716184000", "No known latex allergy (situation)"),
                            ("1003774007", "No known Hevea brasiliensis latex allergy (situation)")):
            with self.subTest(shown, code=code):
                for more in ({}, {"note": shown}):
                    self.assertEqual(problems.allergies({"problems": [{**rec(shown, code, "SNOMED CT"), **more}]})[:2], ([], shown))

    def test_none_known_beside_a_note_or_another_name_is_listed(self):   # #2140
        rec = lambda **k: {**ALLERGY, "name": "Allergy: No known allergies", "substance": "No known allergies", **k}   # noqa: E731
        for more in ({"note": "rash with sulfa"}, {"notes": ["Rash with sulfa"]}, {"comment": "Rash with sulfa"}, {"description": "Rash"}, {"reaction": "Hives"}, {"reaction": [{"substance": "Sulfa"}]},
                     {"reactions": {"0": "Hives"}}, {"note": ["None", "Hives"]}, {"note": "x" * 5000}, {"name": "Allergy: Penicillin"}, {"name": "Penicillin (Hives)"}, {"name": "Allergy: No known allergies (Hives)"}):
            with self.subTest(more):
                p = rec(**more)
                self.assertEqual((len(problems.allergies({"problems": [p]})[0]), problems.has_allergy({"problems": [p]}), problems.marked([p])[0]["noneKnown"], problems.none_code(p)), (1, True, False, None))
        for more in ({"note": ""}, {"note": None}, {"note": "None"}, {"note": "No known allergies"}, {"notes": []}, {"reaction": "None"}, {"name": ""}, {"name": "No known allergies"}, {"name": "Allergy: NKA"}):
            with self.subTest(more):
                self.assertEqual(problems.allergies({"problems": [rec(**more)]})[0], [])

    def test_no_known_food_allergies_says_nothing_of_drugs(self):   # #2140
        rec = lambda words, src: {**ALLERGY, "name": f"Allergy: {words}", "substance": words, "src": src}   # noqa: E731
        got = problems.none_known({"problems": [rec("No known allergies", "Clinic A"), rec("NKFA (no known food allergies)", "Clinic B"), rec("N.K.D.A.", "Clinic C"),
                                                rec("No known food allergies", "Clinic D"), rec("Allergies: none known", "Clinic E"), rec("N.K.A.", "Clinic F")]})
        self.assertEqual(got, [("No known allergies", ["Clinic A", "Clinic F"]), ("NKFA (no known food allergies)", ["Clinic B", "Clinic D"]), ("N.K.D.A.", ["Clinic C"]),
                               ("Allergies: none known", ["Clinic E"])])
        self.assertEqual(problems.none_known({"problems": [{**rec("NKFA", "Clinic B"), "code": "716186003"}]}), [("NKFA", ["Clinic B"])], "a general code beside it doesn't widen it")

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skips only outside CI where node is absent; CI fails without it
    def test_the_overview_counts_what_the_server_does(self):   # #2140
        """By the server's mark; in a copy kept from before it, only the plainest words said alone are none known."""
        from pagejs import page_js
        with open(os.path.join(ROOT, "www", "js", "overview.js"), encoding="utf-8") as f:
            line = next(x for x in f if x.startswith("const ovNoneKnown = ")).replace("const ", "var ", 1)
        rows = [{**ALLERGY, "name": f"Allergy: {w}", "substance": w} for w in (*self.NONE_KNOWN, *self.STILL_LISTED)]
        rows += [{**ALLERGY, "name": "Allergy: Penicillin", "substance": "Penicillin", "code": "409137002"}, {**ALLERGY, "name": "Allergy: NKDA", "substance": "NKDA", "severity": "Severe"},
                 *({**ALLERGY, "name": "Allergy: NKDA", "substance": "NKDA", **more} for more in (
                     {"reactions": ["Hives from penicillin"]}, {"reactions": "Hives"}, {"reactions": {"0": "Hives"}}, {"criticality": "High"}, {"note": "rash with sulfa"}, {"name": "Allergy: Penicillin"},
                     {"code": "7980", "system": "RxNorm"}))]
        n = len(self.NONE_KNOWN)
        got = page_js(f"{json.dumps(problems.marked(rows))}.map(ovNoneKnown)", [], line)
        self.assertEqual(got, [True] * n + [False] * (len(rows) - n))
        old = page_js(f"{json.dumps(rows)}.map(ovNoneKnown)", [], line)
        self.assertEqual(old[n:], [False] * (len(rows) - n))

    def test_only_the_note_of_a_suggested_line_is_cut(self):   # #2140
        """An allergy's line is whole, however long; one that says none is known has its note cut so that the line fits the card."""
        line = lambda **k: emergency.allergy_line(problems.allergies({"problems": [{**ALLERGY, **k}]})[0][0])   # noqa: E731
        long = ["Hives " * 30, "Wheezing " * 30]
        said = ", ".join(x.strip() for x in long)
        self.assertEqual(line(name="Allergy: Penicillin", substance="Penicillin", reactions=long, severity="Severe"), f"Penicillin ({said}), severe")
        none = {"name": "Allergy: No known allergies", "substance": "No known allergies", "note": "word " * 100}
        for reactions in ([], ["Hives " * 30]):
            got = line(**none, reactions=reactions)
            self.assertLessEqual(len(got), emergency.ecard.MOST_TEXT)
            self.assertIn("…)", got)
        self.assertTrue(line(**none, reactions=long, severity="Severe").endswith(f"({said}), severe"), "what isn't the note stays whole")

    def test_a_high_criticality_is_on_the_card(self):
        line = lambda **k: emergency.allergy_line(problems.allergies({"problems": [{**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", **x} for x in k["rows"]]})[0][0])   # noqa: E731
        self.assertEqual(line(rows=[{"criticality": "High"}]), "Peanut, criticality high")
        self.assertEqual(line(rows=[{"criticality": "High", "severity": "Mild"}]), "Peanut, mild, criticality high")
        self.assertEqual(line(rows=[{"criticality": "High"}, {"criticality": "Low"}]), "Peanut, criticality high (also recorded as low)")
        self.assertEqual([line(rows=[x]) for x in ({"criticality": "Low"}, {"criticality": "High", "severity": "Severe"})], ["Peanut", "Peanut, severe"])

    def test_an_allergy_said_in_fuller_words_is_still_in_the_records(self):
        """A card's line added from an allergy whose suggestion says more now (criticality, another record's severity)
        isn't "Not in the records now" while the records have that allergy; the fuller words are still suggested."""
        found = [{"key": "new", "section": "allergies", "text": "Penicillin (Hives), moderate, criticality high", "from": "records", "called": "Penicillin"},
                 {"key": "ins", "section": "insurance", "text": "Example Plan", "from": "insurance"}]
        def gone(text, section="allergies"):   # noqa: E306
            card = emergency.ecard.check({"sections": {section: {"lines": [{"text": text, "from": "0" * 16}]}}})
            card = {**card, "saved": "2026-11-01T00:00:00+00:00", "seen": ["0" * 16], "detailsFrom": {}}
            out, left = emergency.offered(card, found)
            self.assertEqual([(x["text"], x["new"], "called" in x) for x in out], [(f["text"], True, False) for f in found])
            return left == ["0" * 16]
        for text in ("Penicillin (Hives), moderate", "penicillin, severe", "Penicillin", "Penicillin: hives as a child"):
            self.assertFalse(gone(text), text)
        for text in ("Penicillin V (Hives)", "Penicillin-benzathine", "Penicillin / tazobactam", "Latex", "Hives with Penicillin"):
            self.assertTrue(gone(text), text)
        self.assertTrue(gone("Penicillin", "medications"), "another section's line isn't the allergy")

    def test_conditions(self):
        got = problems.conditions({"problems": [
            {**COND, "name": "Hodgkin lymphoma", "status": "Active", "date": "2015-04-02", "src": "Clinic A"},
            {**COND, "name": "hodgkin  lymphoma", "status": "In remission", "date": "2019-06-01", "src": "Clinic B"},
            {**COND, "name": "Hypothyroidism", "status": None, "date": "2018", "src": "Clinic A"},
            {**COND, "name": "Asthma", "status": "Recurrence", "src": "Clinic A"},
            {**COND, "name": "Gout", "status": "Entered-in-error", "src": "Clinic A"},
            {**COND, "name": "Lupus", "status": "REFUTED", "src": "Clinic A"},
            {**ALLERGY, "name": "Allergy: Latex", "substance": "Latex"},
            "not a row", {**COND, "name": "   ", "status": "Active"}]})
        self.assertEqual([(c["name"], c["status"], c["since"], c["source"], c["active"]) for c in got], [
            # (owner OK 2026-12-23: records that disagree show each status with its source, current where any says so)
            ("Asthma", "Recurrence", "", "Clinic A", True),
            ("Hodgkin lymphoma", "Active (Clinic A), In remission (Clinic B)", "2015-04-02", "Clinic A, Clinic B", True),
            ("Hypothyroidism", "", "2018", "Clinic A", True)],
            "merged by name; each status with its source where they differ; since the earliest; entered in error, refuted, allergies and junk out; current first")

    def test_conditions_status_ties_and_dates(self):
        got = problems.conditions({"problems": [
            {**COND, "name": "Anemia", "status": "Resolved", "date": "2020-01-01", "src": "Clinic A"},
            {**COND, "name": "Anemia", "status": " active ", "date": "2020-01-01", "src": "clinic a"},
            {**COND, "name": "Migraine", "status": "Active", "src": "Clinic A"},
            {**COND, "name": "Migraine", "status": "Resolved", "date": "2010", "src": "Clinic B"}]})
        # (owner OK 2026-12-23: was Migraine not current, its dated record's status alone)
        self.assertEqual([(c["name"], c["active"], c["source"]) for c in got], [("Anemia", True, "Clinic A"), ("Migraine", True, "Clinic A, Clinic B")],
                         "current where any record says so, whatever its date; a source once, case aside")
        self.assertEqual(problems.conditions(None), [])
        self.assertEqual(problems.conditions({"problems": None}), [])

    def test_conditions_whose_records_disagree_say_each_status_and_whose(self):   # (#1373) a date is when it began, not when it was recorded
        def one(*rows):
            c, = problems.conditions({"problems": [{**COND, "name": "Asthma", "src": "", **r} for r in rows]})
            return c["status"], c["active"]
        old, new = {"status": "Resolved", "date": "2021-05-01", "src": "Clinic B"}, {"status": "Active", "date": "2010-06-01", "src": "Clinic A"}
        for rows in ((old, new), (new, old)):
            self.assertEqual(one(*rows), ("Active (Clinic A), Resolved (Clinic B)", True), "current first, whichever came first or began later")
        self.assertEqual(one({"status": "Active", "src": "Clinic A"}, {"status": "active", "src": "Clinic B"}), ("Active", True), "the same status is said once, as before")
        self.assertEqual(one({"status": "Resolved"}, {"status": "Active", "src": "Clinic A"}), ("Active (Clinic A), Resolved", True), "no source given: none made up")
        self.assertEqual(one({"status": "Resolved", "src": "Clinic A"}, {"status": "Inactive", "src": "Clinic B"}, {"status": "resolved", "src": "Clinic C"}),
                         ("Resolved (Clinic A, Clinic C), Inactive (Clinic B)", False), "none says it's current")
        self.assertEqual(one({"status": "", "src": "Clinic A"}, {"status": "Resolved", "src": "Clinic B"}), ("Resolved", False), "a record with no status says nothing of it")
        self.assertEqual(one({"status": "", "src": "Clinic A"}, {"status": None}), ("", True))
        self.assertEqual(one({"status": "Active", "src": "Clinic A"}, {"status": "Resolved", "src": "Clinic A"}), ("Active (Clinic A), Resolved (Clinic A)", True), "one source's two records")

    def test_card_suggests_the_current_conditions(self):
        data = {"problems": [{**COND, "name": "Hodgkin lymphoma", "status": "Relapse", "date": "2024-02-01"},
                             {**COND, "name": "Hypothyroidism", "status": ""},
                             {**COND, "name": "Asthma", "status": "Active", "date": "2010-06-01"},
                             {**COND, "name": "Asthma", "status": "Resolved", "date": "2022-03-01"}]}
        # (owner OK 2026-12-23: was without Asthma)
        self.assertEqual(emergency.condition_lines(data), ["Asthma", "Hodgkin lymphoma", "Hypothyroidism"],
                         "relapse and no status are current; asthma too, as one record says so")
        self.assertEqual(emergency.condition_lines(DATA), ["Asthma"], "the card's fixture as before")


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbm.init()
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        cls.uid = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uid["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["lee"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "upload", fmt="fhir")
        db.close()
        cls.c = {}
        for n in PW:
            c = TestClient(main.app, base_url="http://testserver")
            assert c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
            cls.c[n] = c

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def url(self, rest=""):
        return f"/api/profiles/{self.pid}{rest}"

    def get(self, who="lee"):
        r = self.c[who].get(self.url("/emergency"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def said(self, got, section):
        return [x["text"] for x in got["suggestions"] if x["section"] == section]

    def pdf(self, who="kim", **body):
        r = self.c[who].post(self.url("/emergency/pdf"), json=body, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def test_about_this_person_reads_the_blood_type_up_to_today(self):   # #2033: as the card does, one dated ahead isn't the latest
        db = dbm.connect()
        pid = prof.create_profile(db, "Blood type ahead (fictional)", owner_id=self.uid["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "labs": [{"name": "ABO/Rh", "loinc": "882-1", "unit": "", "panel": "", "pts": [],
                                                            "txt": [["2019-01-01", "A POS"], ["2099-01-01", "O POS"]]}]}, "upload", fmt="fhir")
        db.close()
        self.assertEqual(self.c["robin"].get(f"/api/profiles/{pid}/person").json()["bloodLab"]["said"], "A positive")

    def test_1_about_fields(self):
        a = self.c["kim"].get(self.url("/person")).json()
        self.assertEqual((a["bloodType"], a["contacts"], a["bloodLab"]["said"]), ("", [], "O negative"), "the lab's, shown beside")
        self.assertEqual(self.c["kim"].put(self.url("/person"), json={"bloodType": "A+"}, headers=H).status_code, 403, "a viewer can't change them")
        r = self.c["lee"].put(self.url("/person"), json={"bloodType": "A+", "birthDate": "1980-01-02", "contacts": [
            {"name": "Sam Example", "relationship": "Spouse", "phone": "+1 555 0100"}, {"name": "Dr Lee", "phone": "555-0199"}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(([c["name"] for c in r.json()["contacts"]], r.json()["bloodType"]), (["Sam Example", "Dr Lee"], "A+"))
        self.assertEqual(self.c["lee"].put(self.url("/person"), json={"contacts": [{"name": "Sam"}]}, headers=H).status_code, 400)
        self.assertEqual(self.c["lee"].put(self.url("/person"), json={"bloodType": "Z"}, headers=H).status_code, 400)
        db = dbm.connect()
        row = db.execute("SELECT value, sealed FROM settings WHERE key='person.contacts' AND profile_id=?", (self.pid,)).fetchone()
        db.close()
        self.assertIsNone(row["value"], "sealed, as every About field")
        self.assertNotIn(b"Sam Example", (row["sealed"] or "").encode() if isinstance(row["sealed"], str) else row["sealed"])

    def test_2_nothing_automatic_the_records_suggest(self):
        robin = self.c["robin"]
        key = medications.med_key("Metformin 500 mg tablet")
        self.assertEqual(robin.put(self.url("/medications/hidden"), json={"key": key, "hidden": True}, headers=H).status_code, 200)
        self.assertEqual(robin.post(self.url("/medications/own"), json={"name": "Vitamin D3", "strength": "25 mcg capsule", "dose": "1000 IU daily", "start": day(-10)}, headers=H).status_code, 201)
        got = self.get()
        self.assertEqual((got["view"]["parts"], got["view"]["name"], got["view"]["updated"], got["newSince"]),
                         ([], "Robin (fictional)", "Card not saved yet", 0), "never saved: nothing on it, whatever the records hold")
        self.assertNotIn(b"Penicillin", zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", self.pdf().content, re.S).group(1)))
        self.assertEqual(self.said(got, "allergies"), ["Penicillin (Hives, Wheezing), severe"], "one per substance, its reactions; a resolved one out")
        self.assertEqual(self.said(got, "medications"), ["Lisinopril 10 mg tablet: Take 1 tablet every morning", "Vitamin D3 25 mcg capsule: 1000 IU daily"],
                         "Sanguity's own list with the dose: your own in with the strength typed, an imported one's in its name; hidden and completed ones out")
        self.assertEqual(self.said(got, "conditions"), ["Asthma"])
        self.assertEqual(self.said(got, "blood"), ["O negative (from a lab result of Mar 2, 2021)", "A positive"], "the lab's, and the one typed")
        self.assertEqual(self.said(got, "contacts"), ["Sam Example (Spouse): +1 555 0100", "Dr Lee: 555-0199"], "in order")
        self.assertEqual(self.said(got, "careteam"), ["Dr Rivera, Fictional Transplant Center", "Fictional Lab"], "the visits' providers, newest first")
        self.assertEqual([(x["field"], x["text"]) for x in got["suggestions"] if x["section"] == "details"],
                         [("dob", "Jan 2, 1980"), ("weight", "70.3 kg (155 lb) on " + emergency._date({}, day(-30)))])
        self.assertEqual(self.said(got, "insurance") + self.said(got, "documents"), [])
        self.assertEqual(self.get("kim").get("suggestions"), None, "a viewer isn't offered anything: they don't change it")

    def test_3_saved_placed_and_changed_since(self):
        got = self.get()
        pen = next(x for x in got["suggestions"] if x["section"] == "allergies")
        card = got["card"]
        card["name"] = "Robin Quinn Example"
        card["sections"]["alerts"]["lines"] = [{"text": "Irradiated blood products only"}, {"text": "Allogeneic stem cell transplant recipient"}]
        card["sections"]["allergies"]["lines"] = [{"text": "Penicillin (hives, wheezing): anaphylaxis risk", "from": pen["key"]}]   # reworded
        card["sections"]["conditions"]["lines"] = [{"text": "asthma"}]   # the suggestion's words, typed
        card["sections"]["contacts"]["lines"] = [{"text": "Sam Example (Spouse): +1 555 0100"}]
        card["sections"]["medications"]["lines"] = [{"text": "Lisinopril 10 mg tablet"}]
        card["sections"]["medications"]["lock"] = True
        card["sections"]["devices"]["lines"] = [{"text": "Port, right chest"}]
        card["sections"]["devices"]["print"], card["sections"]["devices"]["lock"] = False, True
        card["sections"]["documents"]["lines"] = [{"text": "Fictional directive: on file"}]
        card["sections"]["documents"]["print"] = False   # and not on the lock screen: on neither
        card["details"]["language"], card["details"]["donor"] = "English", "Yes"
        card["order"] = ["devices", "medications"] + [i for i in card["order"] if i not in ("devices", "medications")]
        self.assertEqual(self.c["kim"].put(self.url("/emergency"), json={"card": card}, headers=H).status_code, 403, "a viewer can't change it")
        pv = self.c["kim"].post(self.url("/emergency/preview"), json={"card": card}, headers=H).json()
        self.assertEqual(pv["updated"], "Card not saved yet", "a preview keeps nothing")
        self.assertEqual(self.get()["view"]["parts"], [])
        r = self.c["lee"].put(self.url("/emergency"), json={"card": card}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        v = got["view"]
        self.assertEqual((v["name"], v["updated"]), ("Robin Quinn Example", "Card last updated " + emergency._date({}, day(0))))
        self.assertEqual([(p["id"], p["print"], p["lock"]) for p in v["parts"]],
                         [("alerts", True, True), ("devices", False, True), ("medications", True, True), ("details", True, False),
                          ("allergies", True, True), ("contacts", True, True), ("conditions", True, False)],
                         "in the person's order, alerts first; key documents on neither file left out; empty sections left out")
        self.assertEqual(next(p for p in v["parts"] if p["id"] == "details")["lines"], ["Preferred language: English", "Organ donor: Yes"])
        self.assertEqual(self.said(got, "allergies") + self.said(got, "conditions") + self.said(got, "contacts"), ["Dr Lee: 555-0199"],
                         "on the card (added and reworded, or in its words): not offered again")
        self.assertEqual((got["newSince"], got["gone"]), (0, []))
        self.assertIn("Lisinopril 10 mg tablet: Take 1 tablet every morning", self.said(got, "medications"), "other words: still offered")
        db = dbm.connect()
        row = db.execute("SELECT value, sealed FROM settings WHERE key='emergency.card' AND profile_id=?", (self.pid,)).fetchone()
        db.close()
        self.assertIsNone(row["value"], "sealed")
        self.assertNotIn("Irradiated", row["sealed"])
        exported = self.c["robin"].get(self.url("/export"))
        self.assertEqual(exported.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as z:
            name = next(n for n in z.namelist() if n.endswith("settings.json"))
            self.assertEqual(json.loads(z.read(name))["emergency"]["card"]["sections"]["alerts"]["lines"][0]["text"],
                             "Irradiated blood products only", "in the export")
        # the records change: a new medication is a new suggestion, counted; the card itself unchanged
        self.assertEqual(self.c["robin"].post(self.url("/medications/own"), json={"name": "Tacrolimus", "dose": "1 mg twice a day", "start": day(-1)},
                                              headers=H).status_code, 201)
        later = self.get()
        self.assertEqual(later["newSince"], 1)
        self.assertEqual([x["text"] for x in later["suggestions"] if x["new"]], ["Tacrolimus: 1 mg twice a day"])
        self.assertEqual(later["view"], v, "the card unchanged")
        self.assertEqual(self.get("kim")["view"], v, "a viewer sees the saved card")
        acts = self.c["robin"].get(self.url("/activity?action=emergency")).json()
        acts = acts.get("entries", acts) if isinstance(acts, dict) else acts
        self.assertIn({"saved": True}, [e["detail"] for e in acts])
        self.assertFalse(any("Irradiated" in str(e) for e in acts), "never what's on it")

    def test_4_files_every_format_and_paper(self):
        for form in ("page", "wallet"):
            for paper, box in (("letter", b"/MediaBox [0 0 612 792]"), ("a4", b"/MediaBox [0 0 595.28 841.89]")):
                with self.subTest(form=form, paper=paper):
                    r = self.pdf(paper=paper, form=form)
                    pdf = r.content
                    self.assertTrue(pdf.startswith(b"%PDF-") and box in pdf and pdf.count(b"/Type /Page ") == 1)
                    self.assertIn(f'filename="emergency-card-Robin-fictional{"-wallet" if form == "wallet" else ""}-{day(0)}.pdf"',
                                  r.headers["content-disposition"])
                    self.assertEqual(r.headers["cache-control"], "no-store")
                    info = re.search(rb"/Info (\d+) 0 R", pdf).group(1)
                    self.assertEqual(re.search(rb"\n" + info + rb" 0 obj\n(.*?)\nendobj", pdf, re.S).group(1),
                                     b"<< /Title (Emergency card for Robin Quinn Example) >>", "the title, and nothing else about it")
                    ops = zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", pdf, re.S).group(1))
                    for words in (b"(Irradiated blood products only) Tj", b"(CRITICAL ALERTS) Tj", b"Lisinopril 10 mg tablet", b"Robin Quinn Example",
                                  b"Card last updated", b"Organ donor: Yes", b"Sam Example \\(Spouse\\): +1 555 0100"):
                        self.assertIn(words, ops)
                    self.assertIn(b"/F2 ", ops.split(b"(Irradiated blood products only) Tj")[0][-80:], "a critical alert in bold")
                    self.assertNotIn(b"Port, right chest", ops, "on the lock screen alone: not printed")
                    self.assertNotIn(b"Fictional directive", ops, "on neither file")
                    self.assertNotIn(b"Vitamin D3", ops, "a suggestion not added: not printed")
                    self.assertNotIn(b" rg", ops.replace(b"0.000 0.000 0.000 rg", b"").replace(b"0.350 0.350 0.350 rg", b""), "black and grey only")
                    self.assertNotIn(b" re f", ops, "no QR code: it's off")
        self.assertEqual(self.c["kim"].post(self.url("/emergency/pdf"), json={"paper": "legal"}, headers=H).status_code, 422)
        self.assertEqual(self.c["kim"].post(self.url("/emergency/pdf"), json={"form": "poster"}, headers=H).status_code, 422)
        r = self.c["kim"].post(self.url("/emergency/image"), json={"wallet": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["filename"]), (200, f"emergency-card-Robin-fictional-{day(0)}.png"))
        self.assertEqual([p["id"] for p in emergency.lock_parts(r.json())], ["alerts", "devices", "medications", "allergies", "contacts"])
        acts = self.c["robin"].get(self.url("/activity?action=emergency")).json()
        acts = acts.get("entries", acts) if isinstance(acts, dict) else acts
        self.assertEqual(sorted(e["detail"].get("file", "") for e in acts if "file" in e["detail"])[-5:], ["pdf"] * 4 + ["png"], "each file made, logged")

    def test_4b_control_characters_are_dropped_from_the_card(self):   # #1561
        card = self.get()["card"]
        card["name"] = "Robin\ud800 \x00Example\u202e\u200f"
        card["sections"]["allergies"]["lines"] = [{"text": "Peanut\x07 \udfff\u2066\u2069 \u200d(ZWJ kept)"}]
        card["qr"] = {"on": True, "lock": False}
        r = self.c["lee"].put(self.url("/emergency"), content=json.dumps(card_body := {"card": card}).encode(),
                              headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual(got["card"]["name"], "Robin Example")
        self.assertEqual(got["card"]["sections"]["allergies"]["lines"][0]["text"], "Peanut \u200d(ZWJ kept)")
        for ch in "\ud800\x00\u202e\u200f\x07\udfff\u2066\u2069":
            self.assertNotIn(ch, got["view"]["qr"]["text"])
        self.assertIn("Peanut", got["view"]["qr"]["text"])

    def test_4c_a_lone_surrogate_in_any_text_is_a_400_not_a_500(self):   # #1561
        r = self.c["lee"].post(self.url("/journal"), content=b'{"kind": "note", "t": "2026-11-20", "note": "a\\ud800b"}',
                               headers={**H, "Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "The text has a character that can't be saved."), r.text)

    def test_5_qr_code_reads_back_to_the_cards_text(self):
        card = self.get()["card"]
        card["qr"] = {"on": True, "lock": True}
        card["sections"]["careteam"]["lines"] = [{"text": f"Fictional clinic {i}: +1 555 01{i:02d} (24-hour line) " + "z" * 30} for i in range(14)]
        got = self.c["lee"].put(self.url("/emergency"), json={"card": card}, headers=H).json()
        q = got["view"]["qr"]
        self.assertLessEqual(len(q["text"].encode()), 800)
        self.assertEqual([(x["heading"], x["of"]) for x in q["left"]], [("Care team", 14)], "what didn't fit, said")
        for p in got["view"]["parts"]:
            if p["id"] != "careteam":
                for line in p["lines"]:   # (release security pass) each QR code holds its own file's sections alone
                    self.assertEqual(f"\n- {line}\n" in q["text"] + "\n", p["print"], line)
                    self.assertEqual(f"\n- {line}\n" in q.get("lockText", "") + "\n", p["lock"], line)
        self.assertIn("Port, right chest", q.get("lockText", ""), "on the lock screen alone")
        self.assertNotIn("Fictional clinic", q.get("lockText", ""), "the care team, kept off the lock screen")
        img = self.c["kim"].post(self.url("/emergency/image"), json={}, headers=H).json()["qr"]
        self.assertEqual((img.get("lockText"), img["text"]), (q.get("lockText"), q["text"]), "the image's, from the saved card")
        mods = test_qr.qr_js("qrCode(DATA, {most: 23}).modules.map(r => r.join(''))", q["text"])
        self.assertEqual(test_qr.read_qr([[int(b) for b in r] for r in mods]).decode(), q["text"], "the code holds the card's text")
        self.assertLessEqual(len(mods), 17 + 4 * 23)
        for form in ("page", "wallet"):
            ops = zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", self.pdf(form=form, qr=mods, qrText=q["text"]).content, re.S).group(1))
            runs = sum(len(re.findall("1+", r)) for r in mods)
            self.assertEqual(ops.count(b" re f"), runs, "each run of dark modules drawn")
            self.assertIn(b"(Scan with a", ops)
            self.assertIn(b"Not in the QR code", ops)
        for bad in (["01"] * 2, ["0" * 21] * 20, ["2" * 21] * 21):
            self.assertEqual(self.c["kim"].post(self.url("/emergency/pdf"), json={"qr": bad}, headers=H).status_code, 400)

    def test_6_a_long_card(self):
        """a full page too long goes on to the next, nothing cut; the wallet card says what didn't fit"""
        card = self.get()["card"]
        card["qr"] = {"on": False, "lock": False}
        for i in ecard.IDS:
            if i != "details":
                card["sections"][i]["lines"] = [{"text": f"Fictional {i} line {n} that goes on for a while to wrap on the wallet card"} for n in range(30)]
        self.assertEqual(self.c["lee"].put(self.url("/emergency"), json={"card": card}, headers=H).status_code, 200)
        for paper in ("letter", "a4"):
            pdf = self.pdf(paper=paper).content
            ops = b"".join(zlib.decompress(m) for m in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S))
            self.assertGreater(pdf.count(b"/Type /Page "), 1)
            self.assertEqual([i for i in ecard.IDS if i != "details" and card["sections"][i]["print"] and f"(Fictional {i} line 29 ".encode() not in ops], [],
                             "nothing printed is cut")
            wallet = zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", self.pdf(paper=paper, form="wallet").content, re.S).group(1))
            self.assertRegex(wallet, rb"\(and \d+ more: see the full-page card\) Tj")
            self.assertRegex(wallet, rb"lines didn't fit the wallet card")

    def test_7_only_signed_in(self):
        self.assertIn(TestClient(main.app, base_url="http://testserver").get(self.url("/emergency")).status_code, (401, 403))
        db = dbm.connect()
        accounts.create(db, "ada", password="a stranger to every record")
        db.close()
        c = TestClient(main.app, base_url="http://testserver")
        c.post("/api/login", json={"username": "ada", "password": "a stranger to every record"}, headers=H)
        self.assertEqual(c.get(self.url("/emergency")).status_code, 404, "not shared: not found")
        self.assertEqual(c.post(self.url("/emergency/pdf"), json={}, headers=H).status_code, 404)
        self.assertEqual(c.put(self.url("/emergency"), json={"card": {}}, headers=H).status_code, 404)

    def test_8_insurance(self):
        """(#1137) each insurance plan suggested in one line (insurance.card_lines): its name, member ID and group
        number, never its phone numbers"""
        robin = self.c["robin"]
        r = robin.post(self.url("/insurance"), json={"name": "Fictional Health Plan", "member": "FX123456", "group": "G-77",
                                                     "phones": [{"label": "Member services", "number": "+1 555 0142"}]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(robin.post(self.url("/insurance"), json={"name": "Fictional Dental"}, headers=H).status_code, 201)
        try:
            got = self.get()
            self.assertEqual(self.said(got, "insurance"), ["Fictional Health Plan · Member ID FX123456 · Group G-77", "Fictional Dental"])
            self.assertEqual({x["from"] for x in got["suggestions"] if x["section"] == "insurance"}, {"insurance"})
            self.assertNotIn("555 0142", str(got["suggestions"]), "no phone numbers")
        finally:
            for p in robin.get(self.url("/insurance")).json()["plans"]:
                robin.delete(self.url(f"/insurance/{p['id']}"), headers=H)
        self.assertEqual(self.said(self.get(), "insurance"), [])


    def test_9_changed_since(self):   # #1192
        """A page sends the version it read: a save or a PDF from a card since changed elsewhere is refused (409), the
        newer card kept; a PDF's QR code is drawn only when it encodes the saved card's text."""
        put = lambda who, card, **kw: self.c[who].put(self.url("/emergency"), json={"card": card, **kw}, headers=H)   # noqa: E731
        laptop = self.get("lee")
        phone = self.get("robin")
        self.assertEqual(laptop["version"], phone["version"])
        card = phone["card"]
        card["sections"]["alerts"]["lines"].append({"text": "Added on the phone: on warfarin"})
        card["qr"] = {"on": True, "lock": False}
        r = put("robin", card, was=phone["version"])
        self.assertEqual(r.status_code, 200, r.text)
        newer = r.json()
        self.assertNotEqual(newer["version"], laptop["version"])
        old = laptop["card"]
        old["sections"]["contacts"]["lines"].append({"text": "Sam Example (Spouse): +1 555 0100"})
        for was in (laptop["version"], "nonsense"):
            r = put("lee", old, was=was)
            self.assertEqual(r.status_code, 409, was)
            self.assertIn("changed since this page read it", r.json()["detail"])
        self.assertEqual(self.get()["card"], newer["card"], "the newer card kept")
        self.assertIn("Added on the phone: on warfarin", [x["text"] for x in self.get()["card"]["sections"]["alerts"]["lines"]])

        text = newer["view"]["qr"]["text"]
        mods = test_qr.qr_js("qrCode(DATA, {most: 23}).modules.map(r => r.join(''))", text)
        self.pdf(qr=mods, qrText=text, was=newer["version"])
        stale = newer["card"]
        stale["sections"]["alerts"]["lines"] = [{"text": "NEW: irradiated blood products only"}]
        now = put("robin", stale, was=newer["version"]).json()
        pdf = lambda **body: self.c["kim"].post(self.url("/emergency/pdf"), json=body, headers=H).status_code   # noqa: E731
        self.assertEqual(pdf(qr=mods, qrText=text), 409, "a code of the card as it was: not drawn beside the card as it is")
        self.assertEqual(pdf(qr=mods), 409, "a code whose text isn't said: not drawn")
        self.assertEqual(pdf(was=newer["version"]), 409, "a page that read an older card")
        mods = test_qr.qr_js("qrCode(DATA, {most: 23}).modules.map(r => r.join(''))", now["view"]["qr"]["text"])
        self.pdf(qr=mods, qrText=now["view"]["qr"]["text"], was=now["version"])
        r = put("lee", self.get()["card"], was=now["version"])
        self.assertEqual(r.status_code, 200, "read again, saved")

    def test_9z_sections_of_ones_own_saved_read_back_and_exported(self):   # #1697
        from server import settings
        card = self.get()["card"]
        for i in ecard.IDS:   # (a short card: the earlier tests' long one would put them past the first page and the wallet's room)
            card["sections"][i]["lines"] = []
        card["sections"]["alerts"]["lines"] = [{"text": "Irradiated blood products only"}]
        card["sections"]["custom-1"] = OWN
        card["sections"]["custom-2"] = {"heading": "Religious wishes", "print": False, "lock": True, "lines": [{"text": "Ask for a chaplain"}]}
        card["order"] = ["alerts", "custom-2"] + [i for i in card["order"] if i != "alerts"]   # (custom-1 left out of it)
        self.assertEqual(self.c["kim"].put(self.url("/emergency"), json={"card": card}, headers=H).status_code, 403, "a viewer can't change it")
        r = self.c["lee"].put(self.url("/emergency"), json={"card": card}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()
        self.assertEqual(got["card"]["sections"]["custom-1"], {"heading": "Pets at home", "print": True, "lock": False,
                         "lines": [{"text": "Two cats, indoors only", "from": ""}, {"text": "A neighbour has a key", "from": ""}]})
        self.assertEqual(got["card"]["order"], card["order"] + ["custom-1"], "one missing from the order: at the end")
        self.assertEqual(next(p for p in got["view"]["parts"] if p["id"] == "custom-1")["nouns"], ["line", "lines"])
        self.assertEqual(self.get("kim")["card"], got["card"], "a viewer reads it")
        pv = self.c["kim"].post(self.url("/emergency/preview"), json={"card": got["card"]}, headers=H)
        self.assertEqual(pv.status_code, 200, pv.text)
        self.assertIn("custom-1", [p["id"] for p in pv.json()["parts"]])
        for form in ("page", "wallet"):
            ops = zlib.decompress(re.search(rb"stream\n(.*?)\nendstream", self.pdf(form=form).content, re.S).group(1))
            self.assertIn(b"(PETS AT HOME) Tj", ops, form)
            self.assertIn(b"Two cats, indoors only", ops, form)
            self.assertNotIn(b"Ask for a chaplain", ops, (form, "on the lock screen alone: not printed"))
        img = self.c["kim"].post(self.url("/emergency/image"), json={}, headers=H)
        self.assertEqual(img.status_code, 200, img.text)
        ids = [p["id"] for p in emergency.lock_parts(img.json())]
        self.assertIn("custom-2", ids)
        self.assertNotIn("custom-1", ids)
        db = dbm.connect()
        row = db.execute("SELECT value, sealed FROM settings WHERE key='emergency.card' AND profile_id=?", (self.pid,)).fetchone()
        db.close()
        self.assertIsNone(row["value"], "sealed")
        self.assertNotIn("Pets at home", row["sealed"])
        exported = self.c["robin"].get(self.url("/export"))
        self.assertEqual(exported.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as z:
            values = json.loads(z.read(next(n for n in z.namelist() if n.endswith("settings.json"))))
        self.assertEqual(values["emergency"]["card"]["sections"]["custom-1"]["heading"], "Pets at home", "in the export")
        self.assertEqual(settings.from_file(values)["emergency.card"], got["card"], "and loaded back as it was")
        acts = self.c["robin"].get(self.url("/activity?action=emergency")).json()
        acts = acts.get("entries", acts) if isinstance(acts, dict) else acts
        self.assertIn({"saved": True}, [e["detail"] for e in acts], "(review M6) the save logged, so the line below reads entries")
        self.assertFalse(any("Pets" in json.dumps(e) for e in acts), "never what's on it")
        card["sections"]["custom-1"] = {**OWN, "heading": "x" * 41}
        r = self.c["lee"].put(self.url("/emergency"), json={"card": card}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "The card's section heading is at most 40 characters."))

if __name__ == "__main__":
    unittest.main(verbosity=1)
