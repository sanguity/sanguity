"""The calls of QIF (payments-qif) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/payments-qif/*",)
HAND = (
    ("no-rows", {"bank.qif": "!Type:Bank\n"}),
)


def cases():
    return calls.made("payments-qif", FIXTURES, HAND, seed=SEED, count=COUNT)
