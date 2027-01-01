"""The calls of MyChart's export (epic-mychart) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/epic-mychart/*",)
HAND = (
    ("not-json", {"messages/a_messages.json": "{"}),
)


def cases():
    return calls.made("epic-mychart", FIXTURES, HAND, seed=SEED, count=COUNT)
