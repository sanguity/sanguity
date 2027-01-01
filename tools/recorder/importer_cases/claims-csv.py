"""The calls of claims spreadsheets (claims-csv) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/claims-csv/*",)
HAND = (
    ("no-columns", {"claims.csv": "Claim,Note\n1,made up\n"}),
)


def cases():
    return calls.made("claims-csv", FIXTURES, HAND, seed=SEED, count=COUNT)
