"""zones: what Python's zoneinfo says of fourteen zones, for the Rust's pycompat::zone. Only years whose clocks are past
changing are written (1970 to 2026, and before that year 1), so that a later tzdata writes the same table; the years
after are held by the Rust's own test of what must be true of any rules. Should a later tzdata correct a past year of
one of these zones, this table is no longer what the tool writes where that tzdata is: write it again with that release
and commit it. Tabs between, offsets in seconds:

- `z`, a zone's name, which the lines after it are about
- `c`, one change of clocks as server/med_reminders.transitions finds it (the instant as epoch seconds, the offset
  before and after, the name and 1 for summer time after, `-` in Europe/Dublin, whose summer is summer time in one form
  of the tzdata and its winter in the other); then the offset at a minute before, at and a minute after the
  instant; then at six wall clock times about the change (a minute before the earlier of the two clocks' readings of
  the instant, that reading, the middle, a minute before the later one, it, a minute after) the offset of fold 0 and 1
- `w`, a wall clock time, and its offset with fold 0 and 1
- `u`, an instant in UTC, what the zone's clock says then and its `tzname()`, both `!` where Python has no such year"""
import datetime, os, sys, zoneinfo

CRATE = "pycompat"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ZONES = ("America/New_York", "America/Los_Angeles", "America/Havana", "America/Santiago", "America/Sao_Paulo",
         "Europe/London", "Europe/Dublin", "Europe/Paris", "Australia/Sydney", "Australia/Lord_Howe", "Pacific/Apia",
         "Asia/Kolkata", "America/Phoenix", "Etc/GMT+5")
FIRST, LAST = 1970, 2026
UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1)


def seconds(delta):
    return str(int(delta.total_seconds()))


def folds(zone, wall):
    return [seconds(wall.replace(tzinfo=zone, fold=fold).utcoffset()) for fold in (0, 1)]


def local(zone, instant):
    """The zone's clock at an instant, and its name then"""
    try:
        there = instant.astimezone(zone)
    except OverflowError:
        return ["!", "!"]
    return [there.isoformat(), there.tzname()]


def change(zone, when, before, after, name, dst):
    t = int(when.timestamp())
    fields = ["c", str(t), seconds(before), seconds(after), name, "-" if zone.key == "Europe/Dublin" else "1" if dst else "0"]
    fields += [seconds((when + datetime.timedelta(seconds=by)).astimezone(zone).utcoffset()) for by in (-60, 0, 60)]
    low, high = sorted((t + int(before.total_seconds()), t + int(after.total_seconds())))
    for at in (low - 60, low, (low + high) // 2, high - 60, high, high + 60):
        fields.append("/".join(folds(zone, EPOCH + datetime.timedelta(seconds=at))))
    return "\t".join(fields)


def points(name, zone):
    """Fixed times: the first year there is, and where a zone has no summer time, the last"""
    walls = ["0001-01-01T00:00:00", "0001-06-15T12:00:00", "1970-01-01T00:00:00"]
    instants = ["0001-01-01T00:00:00+00:00", "0001-01-02T00:00:00+00:00", "1970-01-01T00:00:00+00:00",
                "2026-01-01T12:00:00+00:00", "2026-07-01T12:00:00+00:00"]
    if name == "Asia/Kolkata":
        walls += ["9999-06-15T12:00:00", "9999-12-31T23:59:59"]
        instants += ["9999-06-15T12:00:00+00:00", "9999-12-31T18:29:59+00:00", "9999-12-31T18:30:00+00:00"]
    for wall in walls:
        yield "\t".join(["w", wall, *folds(zone, datetime.datetime.fromisoformat(wall))])
    for instant in instants:
        yield "\t".join(["u", instant, *local(zone, datetime.datetime.fromisoformat(instant))])


def lines():
    from server import med_reminders
    for name in ZONES:
        zone = zoneinfo.ZoneInfo(name)
        yield "z\t" + name
        for found in med_reminders.transitions(zone, FIRST, LAST):
            yield change(zone, *found)
        yield from points(name, zone)
