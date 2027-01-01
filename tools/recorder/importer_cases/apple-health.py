"""The calls of Apple Health's export (apple-health) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/apple-health/*", "apple_health")
HAND = (
    ("no-records", {"apple_health_export/export.xml": "<HealthData/>"}),
    ("cut-short", {"apple_health_export/export.xml": "<?xml version='1.0'?><HealthData><Record "}),
)


def cases():
    return calls.made("apple-health", FIXTURES, HAND, seed=SEED, count=COUNT)
