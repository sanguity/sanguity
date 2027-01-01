#!/usr/bin/env python3
"""Tests for how C-CDA documents and a MyChart export's visits (server/importers/ccda.py) read an allergy entry that says
someone isn't allergic, on made-up entries.

  python3 -m pytest tests/test_importer_ccda_negated.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_importer_ccda, test_importer_epic_mychart   # noqa: E402
import visit_records as V   # noqa: E402
from test_importer_ccda import VALUE   # noqa: E402


class Negated(unittest.TestCase):
    none_known = test_importer_ccda.Immunizations.none_known

    NOT_SAID = '<code nullFlavor="NA"/>'

    def in_words(self, words):
        return f'<code nullFlavor="OTH"><originalText>{words}</originalText></code>'

    def places(self, words):
        """A negated entry's substance said in words, each place it may be: (the code, the observation's value)."""
        return ((self.in_words(words), VALUE), (f'<code nullFlavor="OTH" displayName="{words}"/>', VALUE), (f"{self.NOT_SAID}<name>{words}</name>", VALUE),
                (f"{self.NOT_SAID}<desc>{words}</desc>", VALUE))

    def test_a_negated_entry_whose_words_all_say_none_is_known(self):
        for words in ("No known allergies", "NKA", "NKDA", "N.K.D.A.", "NKDA per patient", "No known drug allergies", "No Known Medication Allergies",
                      "No known food allergies", "NKDA (No known drug allergies)", "Allergies: none known", "Allergies NKDA", "No Known Drug Allergies Onset: Not Indicated",
                      "No allergies reported", "No current allergies", "No active allergies", "No documented drug allergies", "No recorded allergies",
                      "No known allergies on file", "Nil", "Nil known", "Nil known allergies", "Denies allergies", "Denies any known allergies",
                      "Patient denies any allergies", "Denies allergies to any foods or drugs", "Not allergic to anything", "No food allergy",
                      "No known allergies to medications", "No known allergies to Drug or medicament (substance)", "No known allergies to pharmaceutical / biologic product",
                      "No known allergies to meds", "No known allergies to environmental agents", "No allergies to our knowledge", "No allergies to report",
                      "No known food or drug allergies", "Allergies", "Allergy to substance", "Allergy to substance (disorder)", "Allergen", "Substance",
                      "Substance (substance)", "Drug", "Drugs", "Food", "Foods", "Medication", "Medications", "meds", "Drug or medicament (substance)",
                      "Pharmaceutical / biologic product", "Environmental agents", "Drug allergy", "Food allergy (disorder)", "Drug intolerance", "Food intolerance",
                      "Allergy to drug (finding)", "Allergy to food", "Propensity to adverse reactions to drug", "Environmental allergy", "Allergic disposition (finding)",
                      # (0.4.2's common.says_more reads these as saying nothing more)
                      "None", "Unknown", "Not on file", "Not specified", "N/A", "Other", "No Known Latex Allergy"):
            for agent, value in self.places(words):
                with self.subTest(words=words, agent=agent):
                    self.assertEqual(self.none_known((agent, "", "", True, value)), [("No known allergies", None, False)])
        for agent in (self.NOT_SAID, ""):
            with self.subTest(agent=agent):
                self.assertEqual(self.none_known((agent, "", "", True)), [("No known allergies", None, False)])

    def test_a_negated_entry_with_any_other_words_is_listed_with_them(self):
        """Nothing is taken as withdrawn: "No known allergies" is listed, with the words as its note, for a person to read."""
        for words in ("Latex", "Penicillin G", "Food coloring", "Sulfonamide antibiotics", "Not allergic to latex", "Not allergic to: penicillin",
                      "No penicillin allergy", "Denies latex", "Denies allergy to latex", "No known allergy to Sulfa drugs",
                      "Avoid penicillin", "See comment", "Not asked", "Not assessed", "Unable to assess", "No information", "Information not available",
                      "Not available", "Not recorded", "None recorded", "Undetermined", "Unspecified", "No new allergies", "No additional allergies",
                      "No further allergies", "No severe allergies", "No significant allergies", "NKDA, allergic to peanuts", "NKDA except penicillin",
                      "Penicillin (reaction unknown)", "Penicillin - no longer allergic", "Penicillin: denied", "No allergies other than latex",
                      "Penicillin and sulfa", "Allergy to penicillin", "Patient is allergic to peanuts", "Peanut anaphylaxis", "Keine bekannten Allergien",
                      "Ninguna alergia conocida", "Nessuna allergia nota", "Penicilina negada", "Keine Medikamente"):
            for agent, value in self.places(words):
                with self.subTest(words=words, agent=agent):
                    self.assertEqual(self.none_known((agent, "", "", True, value)), [("No known allergies", words, True)])

    def test_each_of_a_negated_entrys_words_is_in_its_note(self):
        value = lambda words: f'<value xsi:type="CD" nullFlavor="OTH"><originalText>{words}</originalText></value>'   # noqa: E731
        comment = '<entryRelationship><act><code code="48767-8"/><text>rash with sulfa</text></act></entryRelationship>'
        for agent, inside, said, note in (
                (self.in_words("Unknown") + "<name>Penicillin</name>", "", VALUE, "Unknown; Penicillin"),
                (self.in_words("NKA") + "<name>Penicillin</name>", "", VALUE, "NKA; Penicillin"),
                (self.in_words("Sulfa") + "<name>Penicillin</name>", "", VALUE, "Sulfa; Penicillin"),
                ('<code nullFlavor="OTH" displayName="NKDA"><originalText>allergic to peanuts</originalText></code>', "", VALUE, "NKDA; allergic to peanuts"),
                (self.in_words("Latex"), comment, VALUE, "Latex; rash with sulfa"),
                (self.NOT_SAID, "", '<value xsi:type="CD" code="91936005" displayName="Allergy to penicillin"/>', "Allergy to penicillin"),
                ("", "", value("NKDA, allergic to peanuts"), "NKDA, allergic to peanuts"),
                (self.NOT_SAID, "<text>Allergic to peanuts</text>", VALUE, "Allergic to peanuts"),
                (self.in_words("Drug"), "", value("Allergy to penicillin"), "Allergy to penicillin")):
            with self.subTest(note=note):
                self.assertEqual(self.none_known((agent, inside, "", True, said)), [("No known allergies", note, True)])


class Visits(test_importer_epic_mychart.Tmp):
    with_records, lists = test_importer_epic_mychart.Parse.with_records, test_importer_epic_mychart.Parse.lists

    def test_a_negated_allergy_in_words_leaves_an_earlier_one_listed(self):
        """Also where both have one entry id: the newer one, listed with its words, isn't the older one said again."""
        before = V.visit("20260314", V.allergies(V.allergy("Peanuts", "20200101", i="1")))

        def after(words, i):
            said = V.visit("20260614", V.allergies(V.allergy(None, "20260614", i=i, never=True)))
            return said.replace('<code nullFlavor="NA"/>', f'<code nullFlavor="NA"><originalText>{words}</originalText></code>')
        for words in ("Peanuts", "Not allergic to peanuts", "NKDA, allergic to peanuts", "Peanuts: denied", "Keine bekannten Allergien"):
            for i in ("1", "2"):
                with self.subTest(words=words, id=i):
                    self.assertEqual([n for n, _ in self.lists(before, after(words, i))[1]], ["Allergy: No known allergies", "Allergy: Peanuts"])


if __name__ == "__main__":
    unittest.main()
