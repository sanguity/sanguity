"""The calls of FHIR (fhir) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/fhir/*", "fhir/*/*", "family/family-fhir.json", "fakefhir/*.json", "fakefhir/payer/*.json")
HAND = (
    ("not-json", {"bundle.json": "{"}),
    ("a-broken-line", {"a.ndjson": "{\"resourceType\":\"Patient\"}\n{"}),
)


def cases():
    return calls.made("fhir", FIXTURES, HAND, seed=SEED, count=COUNT)
