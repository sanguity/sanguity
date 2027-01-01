"""The calls of lab report PDFs (pdf-labs) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/pdf-labs/*",)
HAND = (
    ("not-a-pdf", {"report.pdf": "%PDF-1.4 made up"}),
)


def cases():
    return calls.made("pdf-labs", FIXTURES, HAND, seed=SEED, count=COUNT)
