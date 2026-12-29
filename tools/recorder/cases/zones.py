"""Cases again in a time zone west of UTC and one far east of it, at an hour when it is still the 15th in New York, the
16th already in Auckland: what a day is (since the last visit, a supply's count, a dose's time, an export's offsets)
follows the zone."""
import importlib.util, os
from datetime import datetime, timezone

from record import Case

AT = datetime(2026, 11, 16, 2, 30, tzinfo=timezone.utc).timestamp()
ZONES = ("America/New_York", "Pacific/Auckland")
UPLOADS = ("epic-mychart/willowbrook-export", "fhir/portal-everything", "apple-health/health-records")


def _sibling(name):
    """Another file of cases/, whose way of loading is used here."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(f"recorder_zones_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cases(fixtures):
    uploads, demo = _sibling("uploads"), _sibling("demo")
    loads = {f"upload/{name}": uploads._load(os.path.join(fixtures, "importers", *name.split("/"))) for name in UPLOADS}
    loads["demo"] = demo.load
    return [Case(f"{name}@{zone}", zone, AT, load) for zone in ZONES for name, load in loads.items()]
