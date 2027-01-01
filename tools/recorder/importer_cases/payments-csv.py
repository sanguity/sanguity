"""The calls of payments spreadsheets (payments-csv) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/payments-csv/*", "payments-choose/*")
HAND = (
    ("no-columns", {"bank.csv": "Note\nmade up\n"}),
)


def cases():
    return calls.made("payments-csv", FIXTURES, HAND, seed=SEED, count=COUNT)
