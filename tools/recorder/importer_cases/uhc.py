"""The calls of UHC claims (uhc) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/uhc/*",)
HAND = (
    ("not-json", {"claims.json": "{"}),
)


def cases():
    return calls.made("uhc", FIXTURES, HAND, seed=SEED, count=COUNT)
