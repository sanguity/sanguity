"""The calls of OFX and QFX (payments-ofx) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/payments-ofx/*",)
HAND = (
    ("no-statement", {"bank.ofx": "OFXHEADER:100\n\n<OFX></OFX>\n"}),
)


def cases():
    return calls.made("payments-ofx", FIXTURES, HAND, seed=SEED, count=COUNT)
