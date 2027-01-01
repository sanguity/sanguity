"""The calls of C-CDA (ccda) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/ccda/*", "ccda/*", "family/family-ccda.xml")
HAND = (
    ("nothing", {"a.xml": ""}),
    ("not-a-document", {"a.xml": "<a/>"}),
)


def cases():
    return calls.made("ccda", FIXTURES, HAND, seed=SEED, count=COUNT)
