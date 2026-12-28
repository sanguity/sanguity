"""One place where a lab is keyed (#1520, from lab_pages.py, #163): a LOINC code with a correct check digit, else a
name in lab-aliases.json. "What is this test?" links (lab_pages.py, lab-test-pages.json) and explanations
(explanations.py, explanations.json) both key their entries here, so a series finds its link and its explanation the
same way: by its code alone when it has one, else by any of its spellings. A code with no entry may be another
test's (urine glucose's 2350-7 beside blood glucose's 2345-7), so a coded series' name is never read
(www/js/explain.js, #1951): a test coded otherwise than its entry lists finds nothing until the entry lists that code
too.

spellings(lab) gives a lab's name and lower-case spellings from lab-aliases.json or condition-presets.json's labs
table. Keys is the one duplicate check a file's entries go through: each lab on one entry only, a known name listed by
its code, and no spelling on two entries or belonging to another test. Its sentences are plain, for a contributor.
"""
from . import presets
from .importers import common


def spellings(lab):
    """(the lab's name, its lower-case spellings) for a code or a lab-aliases.json name, or None if neither file knows it
    (a code may be one neither file names: then only the code itself, and the entry's aka, match)."""
    if presets.loinc_ok(lab):
        d = presets.lab(presets.load(), lab)
        return (d["name"], d["spellings"]) if d else (None, set())
    if lab in common.lab_defs():
        return lab, {s.lower() for s in [lab, *common.lab_defs()[lab].get("aliases", [])]}
    return None


class Keys:
    """The labs and spellings a file's entries have taken so far: codes and names map each to the entry ("where")
    that holds it."""

    def __init__(self):
        self.codes, self.names = {}, {}

    def add(self, where, labs, aka):
        """Take an entry's labs and aka spellings; what's wrong with them, as plain sentences (empty: nothing)."""
        bad, mine = [], set()
        for lab in labs:
            sp = spellings(lab)
            if sp is None:
                bad.append(f"{where}: {lab} isn't a LOINC code (its form or check digit) or a name in lab-aliases.json.")
                continue
            if not presets.loinc_ok(lab) and common.loinc_of(lab):
                bad.append(f"{where}: list {lab} by its code, {common.loinc_of(lab)}.")
            if lab in self.codes:
                bad.append(f"{where}: {lab} is also on {self.codes[lab]}.")
            self.codes[lab] = where
            mine |= sp[1]
        own = {sp[0] for sp in map(spellings, labs) if sp}
        for a in aka:
            other = common.canonical_lab(a)
            if other and other not in own:
                bad.append(f"{where}: “{a}” is {other} in lab-aliases.json, another test.")
            mine.add(a.lower())
        for s in mine:
            if self.names.setdefault(s, where) != where:
                bad.append(f"{where}: “{s}” also spells a lab on {self.names[s]}.")
        return bad
