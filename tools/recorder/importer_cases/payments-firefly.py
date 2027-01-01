"""The calls of Firefly III exports (payments-firefly) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/payments-firefly/*",)
HAND = (
    ("no-rows", {"firefly.csv": "type,amount\n"}),
)


def cases():
    return calls.made("payments-firefly", FIXTURES, HAND, seed=SEED, count=COUNT)
