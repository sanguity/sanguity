"""Settings: the owner preferences that used to be a settings.json per profile, kept in the database (#35).

The registry (SETTINGS, filled by define()) says, for each setting, its key, where its value lives (scope), what it
holds and how a value is checked, its default, and which section of the Settings screen shows it. The API checks
every change against it, and the page reads the merged result (merged) exactly as it read settings.json.

  scope "profile"   one value per profile; owners and editors change it
        "user"      one value per account, the same on every profile; each person changes their own
        "install"   one value for the whole install; admins change it

A value is looked up from the broadest level to the narrowest, each overriding the one before: the default, then
the install's value, then the profile's, then the user's. A setting is changed only at its own scope; a broader
row (an install-wide value for a profile setting) acts as a default under it, which an import or a later issue may
use. Values are JSON; a setting that can hold health information (lab names, rules) has its value encrypted
(crypto.enc) in the "sealed" column, others are plain in "value".

Adding a setting (#36-#46): one define() call below, with its section (add one to SECTIONS if it's new), and an
editor for its kind on the Settings screen (www/js/settings.js; "labs", "tiles", "names", "rules", "tabs",
"theme", "units" and "paymentChoices" exist).

A server setting a variable stands for (#999): an install setting with env="NAME", a variable of config.VARS,
private=False and the variable's default. Where NAME is used, config.setting("NAME") gives the value in force: the one
saved here, else the default. The environment no longer sets it (#1158): on the first start of this version the
environment's value was taken in once (settings_import.py), and a later change to it is ignored with a warning. Its
value and where it comes from (in_force) are the same everywhere: the API, effective(), install_values() and the
server's own use.

settings.json, before schema version 18: each profile's copy (profiles/<id>/settings.json) is loaded into the
table once at start-up (migrate_files), then deleted (#934). A setup build's settings.json
only seeds a linked profile's settings the first time the build is loaded into it, filling what isn't set; after
that a rebuild never changes settings, and says so in the log when the build's settings.json differs from them.
"""
import collections, contextlib, copy, datetime, functools, hashlib, json, os, re, sqlite3, threading, time, urllib.parse

from . import clock, config, crypto, db as dbm, nesting, security
from .importers import common as _common   # (#1333: Sanguity's names for labs, rename)
from .net import local_address   # (#1554) the outbound proxy's own rule for the local network, one rule for both
from .server_settings import LOCAL_SUFFIXES, local_host   # (#1554, #1339) one rule for the local network: notify's and the sharing address's

SCOPES = ("install", "profile", "user")   # broadest first: the order values are layered in


class SettingError(ValueError):
    """A value the setting doesn't accept, said in plain language."""


class Setting:
    def __init__(self, key, section, label, default, check, scope="profile", private=True, kind=None, help="",
                 merge=False, reread=False, screen=True, env=None, confirm=None, records=False, readers=None, by_profile=False):
        self.key, self.section, self.label, self.default, self.check = key, section, label, default, check
        # (#998) an install setting whose change is confirmed first: confirm(db, before, after, request, session) ->
        # None when there's nothing to ask, else {"count", "message", "type", "title", "action"}; the change is made
        # only once the admin has typed "type" (the count unless it says) back (routes_settings._confirmed, one rule)
        self.confirm = confirm
        self.scope, self.private, self.kind, self.help, self.merge = scope, private, kind, help, merge
        self.env = env   # the variable of config.VARS it stands for (#999): taken in from the environment once (#1158)
        self.reread = reread   # a stored value is checked again when read: its check gives older values in today's terms
        # (or this function does it, when given one)
        self.screen = screen   # shown on the Settings screen (False: kept for a page of its own, like the guide's, #199)
        self.readers = readers   # "editor": left out of what a viewer is given (merged, role="viewer"): owners and editors read it
        self.records = records   # the records carry it (#1135: keyDocs): a change moves the profile's records' revision
        # (documents 5, #1402) a user's, kept by profile ({profile uid: value}): read as one profile's part (of_profile),
        # written by its own route alone, never opened by stored() for every read
        self.by_profile = by_profile

    def clean(self, value):
        return self.check(value)

    def public(self):
        help = self.help() if callable(self.help) else self.help   # a function: words with a limit read at each use
        lo, hi = getattr(self.check, "lo", None), getattr(self.check, "hi", None)   # (#1001) a number's bounds, when it has them
        return {"key": self.key, "section": self.section, "label": self.label, "help": help, "kind": self.kind,
                "scope": self.scope, "default": self.default, **({"choices": CHOICES[self.key]} if self.key in CHOICES else {}),
                **({"min": lo, "max": hi() if callable(hi) else hi} if lo is not None else {})}


SECTIONS = []      # [(id, title, help)], in screen order
SETTINGS = {}      # key -> Setting, in screen order


def section(sid, title, help=""):
    SECTIONS.append((sid, title, help))


def define(key, section, label, default, check, **kw):
    """Add a setting to the registry. key may be dotted ("overview.keyLabs"): it nests in the merged object."""
    if key in SETTINGS:
        raise ValueError(f"setting {key} is defined twice")
    if section not in {s for s, _, _ in SECTIONS}:
        raise ValueError(f"setting {key}: no section {section}")
    if kw.get("scope", "profile") not in SCOPES:
        raise ValueError(f"setting {key}: scope must be one of {SCOPES}")
    if (env := kw.get("env")):   # (#999) a variable's own: the install's, plain, with the variable's default
        v = config.VARS.get(env)
        if v is None or v.setting not in (None, key):
            raise ValueError(f"setting {key}: {env} isn't a variable of config.VARS, or another setting stands for it")
        if kw.get("scope") != "install" or kw.get("private", True):
            raise ValueError(f"setting {key}: a variable's setting is scope='install', private=False")
        if v.keep(check(default)) != v.default:
            raise ValueError(f"setting {key}: its default isn't {env}'s ({v.default!r})")
    if kw.get("by_profile") and (kw.get("scope") != "user" or not kw.get("private", True) or kw.get("screen", True)):
        raise ValueError(f"setting {key}: one kept by profile is scope='user', private (sealed) and screen=False")
    # (documents 5, #1402) one kept by profile: its default is one profile's part, as merged() gives a page it when none
    # is saved; its check cleans the whole map it's stored as
    s = SETTINGS[key] = Setting(key, section, label, default if kw.get("by_profile") else check(default), check, **kw)
    if s.env:
        config.VARS[s.env].setting = key
    return s


def get_def(key):
    s = SETTINGS.get(key)
    if s is None:
        raise SettingError(f"There's no setting called {key}.")
    return s


# ---------------------------------------------------------------- checks (each returns the cleaned value)

def _text(v, what, most=120):
    # blank as Python has it or as the page does (#1335, common._name_text: "﻿" alone is nothing on the page)
    if not isinstance(v, str) or not v.strip() or _common._name_text(v) is None:
        raise SettingError(f"{what} must be some text.")
    v = " ".join(v.split())
    if len(v) > most:
        raise SettingError(f"{what} is too long (at most {most} characters).")
    return v


def lab_list(most=50):
    def check(v):
        if not isinstance(v, list):
            raise SettingError("This must be a list of lab names.")
        if len(v) > 10 * most:   # (repeats are taken as one below; this many aren't gone through)
            raise SettingError(f"At most {most} labs.")
        out = []
        for x in v:
            x = _text(x, "A lab name")
            if x not in out:
                out.append(x)
        if len(out) > most:
            raise SettingError(f"At most {most} labs.")
        return out
    return check


def name_map(most=500):
    def check(v):
        if not isinstance(v, dict):
            raise SettingError("This must be a list of names, each with the name to show instead.")
        out = {}
        for k, x in v.items():
            out[_text(k, "A name")] = _text(x, f"The name shown for “{k}”")
        if len(out) > most:
            raise SettingError(f"At most {most} names.")
        return out
    return check


# ---------------------------------------------------------------- #43 visits counted as workouts: rule checks
# A rule matches visit titles either as plain text (anywhere in the title, ignoring case: the default) or, as an
# advanced option, as a regular expression. Only the server runs the pattern (visit_workouts, #1468: the page asks it
# which visits count). A regular expression is held to a small, safe subset (one that, until #1468, the page ran too,
# so it means the same in Python and JavaScript) that can't backtrack catastrophically: short; few quantifiers, and
# at most two that repeat more than once (*, +, {2,}...), since even side by side, as in a*a*a*b, each one more
# multiplies the work on a title that doesn't match; no quantifier that repeats more than once around something that
# is itself repeated, optional or has alternatives (the "(a+)+" shape, and #1221.11's "(a?){26}"); no more than
# REGEX_WAYS ways through its alternatives and optional parts together, since each choice side by side multiplies the
# work on a title that doesn't match ("(.|)" * 24 took seconds), and no more than REGEX_WAYS_WIDE with two repeats
# that match more than once, whose work each way runs again ("(.|)" * 8 + ".*.*!" took a second); all counted as
# written, as JavaScript ran it, not as Python simplifies it (_as_written); no backreferences, lookarounds or inline
# flags. And only a title's first TITLE_MAX characters are matched, which bounds what's left, with a time limit on
# them all together (MATCH_SECONDS).

PATTERN_MAX, REGEX_MAX, REGEX_REPEATS, REGEX_WIDE, REGEX_BOUND, TITLE_MAX = 200, 100, 8, 2, 100, 200
REGEX_WAYS = 2 ** REGEX_REPEATS   # as many as eight optional parts side by side make, as before
REGEX_WAYS_WIDE = 32              # ... and with two repeats that match more than once, whose work each way runs again
_REGEX_SIGNS = re.compile(r"[\\^$.|?*+()\[\]{}]")


def safe_regex(pattern):
    """Raise SettingError unless pattern is a valid regular expression of the safe subset described above."""
    from re import _constants as C, _parser as P
    if len(pattern) > REGEX_MAX:
        raise SettingError(f"A regular expression can be at most {REGEX_MAX} characters.")
    try:
        tree = P.parse(pattern)
    except re.error as e:
        raise SettingError(f"“{pattern}” isn't a valid regular expression ({e}).") from None
    if tree.state.groupdict or "(?#" in pattern:   # written differently in JavaScript, or not at all
        raise SettingError("Regular expressions here can't use named groups or (?#…) comments.")
    if tree.state.flags != P.parse("").state.flags:   # (?i) and the like at the start
        raise SettingError("Regular expressions here can't set flags; matching always ignores case.")
    BANNED = {C.GROUPREF, C.GROUPREF_EXISTS, C.ASSERT, C.ASSERT_NOT, C.ATOMIC_GROUP, C.POSSESSIVE_REPEAT}

    def banned(items):
        for op, av in items:
            if op in BANNED:
                raise SettingError("Regular expressions here can't use backreferences, lookarounds (?=…), atomic groups "
                                   "or possessive repeats (++).")
            if op == C.AT and av in (C.AT_BEGINNING_STRING, C.AT_END_STRING):
                raise SettingError("Use ^ and $ for the start and end of the title (\\A and \\Z aren't supported).")
            if op in (C.MAX_REPEAT, C.MIN_REPEAT):
                banned(av[2])
            elif op == C.SUBPATTERN:
                if av[1] or av[2]:
                    raise SettingError("Regular expressions here can't set flags; matching always ignores case.")
                banned(av[3])
            elif op == C.BRANCH:
                for b in av[1]:
                    banned(b)
    banned(tree)
    _regex_shape(_as_written(pattern))
    return pattern


# The shape of a pattern is judged as written, not from Python's parse: Python makes (\w|a) one set [\wa] and ab|ac
# a(?:b|c), but the page's JavaScript tries each alternative as written, so (\w|a) is two ways there (twelve of
# them before .*.*! took 16 seconds in node and a millisecond on the server). _as_written reads a pattern Python has
# already parsed, and the checks above have left only ( and (?: for groups.
_QUANT = re.compile(r"(?:[?*+]|\{([0-9]*)(,?)([0-9]*)\})\??")   # [0-9]: {١} is plain text to Python's parser and JavaScript


def _as_written(pattern):
    """[alternative, ...], each [(lo, hi, part), ...]: part None for one character, a class or ^ $, else a group's
    alternatives. hi None: no limit."""
    i, n = 0, len(pattern)

    def alternatives():
        nonlocal i
        alts, seq = [], []
        while i < n and pattern[i] != ")":
            c = pattern[i]
            if c == "|":
                alts.append(seq)
                seq, i = [], i + 1
                continue
            if c == "(":
                i += 3 if pattern.startswith("(?:", i) else 1
                part = alternatives()
                i += 1   # its )
            elif c == "[":
                i += 2 if pattern.startswith("[^", i) else 1
                if pattern[i] == "]":   # one of the set's characters in Python; in JavaScript [] matches nothing, [^] anything
                    raise SettingError("Write a ] that's one of the characters in […] as \\], as in [\\]a]: "
                                       "browsers read []…] and [^]…] differently.")
                while pattern[i] != "]":
                    i += 2 if pattern[i] == "\\" else 1
                part, i = None, i + 1
            else:
                part, i = None, i + (2 if c == "\\" else 1)
            lo = hi = 1
            q = _QUANT.match(pattern, i)
            if q and (q[0][0] != "{" or q[1] or q[2]):   # {} and {x} are plain characters, as in Python
                i = q.end()
                lo, hi = {"?": (0, 1), "*": (0, None), "+": (1, None)}.get(q[0][0], (None, None))
                if q[0][0] == "{":
                    lo = int(q[1] or 0)
                    hi = lo if not q[2] else int(q[3]) if q[3] else None
            seq.append((lo, hi, part))
        return alts + [seq]
    return alternatives()


def _regex_shape(alts):
    """Raise SettingError unless the pattern, as written (_as_written), is within the limits described above."""
    repeats = wide = 0

    def complex_(alts):   # does this part repeat at all (#1221.11: an optional ? or {0,1} too), or have alternatives, inside?
        return len(alts) > 1 or any((lo, hi) != (1, 1) or part and complex_(part) for seq in alts for lo, hi, part in seq)

    def walk(alts):   # the ways through alternatives and optional parts: side by side they multiply
        nonlocal repeats, wide
        total = 0
        for seq in alts:
            ways = 1
            for lo, hi, part in seq:
                inner = walk(part) if part else 1
                if (lo, hi) != (1, 1):
                    repeats += 1
                    if repeats > REGEX_REPEATS:
                        raise SettingError(f"A regular expression can repeat at most {REGEX_REPEATS} things (*, +, ? or {{…}}).")
                    if lo > REGEX_BOUND or hi is not None and hi > REGEX_BOUND:
                        raise SettingError(f"A repeat count can be at most {REGEX_BOUND}.")
                if hi is None or hi > 1:
                    wide += 1
                    if wide > REGEX_WIDE:
                        raise SettingError(f"A regular expression can have at most {REGEX_WIDE} repeats that match more "
                                           "than once (*, + or {…}): more can make matching very slow.")
                    if part and complex_(part):
                        raise SettingError("A repeat around something that itself repeats, is optional or has "
                                           "alternatives, like (a+)+, (a?){20} or (a|b)*, can make matching very slow, "
                                           "so it isn't allowed.")
                elif hi == 1:   # optional (? or {0,1}): skipped, or once
                    ways *= (lo == 0) + inner
                else:
                    ways *= inner
                if ways > REGEX_WAYS:
                    raise _too_many_ways(REGEX_WAYS)
            total += ways
        if total > REGEX_WAYS:
            raise _too_many_ways(REGEX_WAYS)
        return total

    ways = walk(alts)
    if wide == REGEX_WIDE and ways > REGEX_WAYS_WIDE:   # each way runs the two wide repeats' work again
        raise _too_many_ways(REGEX_WAYS_WIDE, f" with {REGEX_WIDE} repeats that match more than once")


def _too_many_ways(most, wide=""):
    return SettingError(f"A regular expression can have at most {most} ways through its alternatives (a|b) and optional "
                        f"parts (?) together{wide}: more can make matching very slow.")


def workout_rules(most=50):
    def check(v):
        if not isinstance(v, list):
            raise SettingError("This must be a list of rules.")
        out = []
        for r in v:
            if not isinstance(r, dict):
                raise SettingError("Each rule needs the text visit titles match, a name and minutes.")
            match = r.get("match")
            if not isinstance(match, str) or not match.strip() or len(match) > PATTERN_MAX:
                raise SettingError(f"Each rule needs the text visit titles match (at most {PATTERN_MAX} characters).")
            # a rule from before #43 has no "regex": its pattern was always a regular expression (one without any
            # of their signs means the same as plain text, so it's shown as plain text)
            regex = r.get("regex")
            if regex is None:
                regex = bool(_REGEX_SIGNS.search(match))
            if not isinstance(regex, bool):
                raise SettingError("“Match a pattern” must be on or off.")
            if regex:
                safe_regex(match)
            else:
                match = " ".join(match.split())
            name = _text(r.get("name") or match, "A rule's name", 80)
            minutes = r.get("minutes", 30)
            if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 1 <= minutes <= 600 or minutes != int(minutes):
                raise SettingError(f"Minutes for “{name}” must be a whole number from 1 to 600.")
            out.append({"match": match, "regex": regex, "name": name, "minutes": int(minutes)})
        if len(out) > most:
            raise SettingError(f"At most {most} rules.")
        return out
    return check


def whole(lo, hi, what):
    """hi may be a function, read at each check (a limit of the server's that can change: ceiling_mb)."""
    def check(v):
        top = hi() if callable(hi) else hi
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and not v.is_integer()) or not lo <= v <= top:
            raise SettingError(f"{what} must be a whole number from {lo} to {top}.")
        return int(v)
    check.lo, check.hi = lo, hi   # (#1001) its bounds, for the page's field (Setting.public)
    return check


def yes_no(what):
    def check(v):
        if not isinstance(v, bool):
            raise SettingError(f"{what} must be on or off.")
        return v
    return check


def some_of(choices, what):
    """A list of some of choices ({id: label}), in their order (possibly none)."""
    def check(v):
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise SettingError(f"{what} must be a list.")
        bad = [x for x in v if x not in choices]
        if bad:
            raise SettingError(f"{what}: there's no choice called {bad[0]}.")
        return [c for c in choices if c in v]
    return check


def _head(title):
    """What of a visit's title a rule is matched against: its first TITLE_MAX characters, its spaces made single."""
    return " ".join((title or "").split())[:TITLE_MAX]


def rule_matches(rule, title):
    """Whether a visit title (its first TITLE_MAX characters) matches a rule."""
    title = _head(title)
    if rule.get("regex"):
        return re.search(rule["match"], title, re.I) is not None
    return rule["match"].casefold() in title.casefold()


# (#1468) Each of the safe subset's patterns runs in milliseconds at most on a title's first TITLE_MAX characters, but
# fifty of them over hundreds of visits would take minutes: the regular expressions share MATCH_SECONDS, each its
# share of what's left as it starts, and one still running at the end of its share is left out (and named, so the
# page can say so). Plain-text rules can't be slow, so they're all matched first.
MATCH_SECONDS = 0.5


def visit_workouts(rules, visits, seconds=MATCH_SECONDS):
    """(matches [[visit id, rule index], ...], slow [rule index, ...]: the rules left out as too slow) for the workout
    rules (visitWorkouts) over visits [(id, title)], each title matched as rule_matches does."""
    heads = {}   # each title once: visits of a series share theirs
    for vid, title in visits:
        heads.setdefault(_head(title), []).append(vid)
    folded = [(h.casefold(), ids) for h, ids in heads.items()]
    got, slow = {}, []
    for i, r in enumerate(rules):
        if not r.get("regex"):
            want = r["match"].casefold()
            got[i] = [vid for h, ids in folded if want in h for vid in ids]
    regex = [(i, re.compile(r["match"], re.I)) for i, r in enumerate(rules) if r.get("regex")]
    end = time.monotonic() + seconds
    for n, (i, rx) in enumerate(regex):
        now = time.monotonic()
        stop, found = now + (end - now) / (len(regex) - n), []
        for h, ids in heads.items():
            if time.monotonic() > stop:
                slow.append(i)
                break
            if rx.search(h):
                found += ids
        else:
            got[i] = found
    return [[vid, i] for i in sorted(got) for vid in sorted(got[i])], slow


def rules_print(rules):
    """A list of workout rules' fingerprint: the page's (www/js/health-data.js rulesPrint) is the same, so it can tell an
    answer of visit_workouts_kept is for the rules it has."""
    text = json.dumps([[r["match"], r["regex"], r["name"], r["minutes"]] for r in rules], separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# (#1468) visit_workouts' answers, kept for a profile's records revision and its rules, so asking again doesn't spend
# the time limit again (nor come out differently, a rule only just in time one time and too slow the next): ids and
# rule indexes only, never a title. Matched once at a time per profile, so two asking at once (the page and its offline
# copy) don't each spend it: the second waits for the first's answer.
VW_KEPT = 8
_vw_kept, _vw_lock, _vw_locks = collections.OrderedDict(), threading.Lock(), {}


def visit_workouts_kept(pid, rev, rules, visits):
    """(matches, slow, the rules' fingerprint) as visit_workouts answers them for profile pid's records at revision
    rev, kept; visits(): the visits [(id, title)], read only when they're matched."""
    key = (pid, rev, rules_print(rules))
    with _vw_lock:
        lock = _vw_locks.setdefault(pid, threading.Lock())
    with lock:
        with _vw_lock:
            if key in _vw_kept:
                _vw_kept.move_to_end(key)
                return (*_vw_kept[key], key[2])
        got = visit_workouts(rules, visits())
        with _vw_lock:
            _vw_kept[key] = got
            while len(_vw_kept) > VW_KEPT:
                _vw_kept.popitem(last=False)
    return (*got, key[2])


# ---------------------------------------------------------------- the registry: every key of settings.example.json

KEY_LABS = ["Hemoglobin", "Platelet Count", "WBC", "Automated Abs Neutrophil Cnt", "Lymphocytes Absolute", "Creatinine",
            "ALT", "AST", "Total Bilirubin", "Potassium, Blood", "Sodium, Blood", "Magnesium"]

section("overview", "Overview", "The tiles at the top of the Overview tab: key labs, and readings taken at home if you choose them.")
section("trends", "Labs", "What the Labs tab charts before you pick anything, and the views saved for it.")   # (#1165: named by its tab)
section("names", "Names", "Shorter or clearer names shown instead of the ones in the records.")
section("health", "Body and activity", "How the Body and activity tab counts workouts.")   # named by its tab, in Dashboard (#1165; Workouts, its own group, #409)

define("overview.keyLabs", "overview", "Key labs", KEY_LABS, lab_list(), kind="tiles",
       help="One tile each, in this order, for the labs this profile has results for.\nWhile this is the default list "
            "and few of its labs have results here, the most-measured labs fill the tiles instead.")
define("trends.defaultLabs", "trends", "Labs selected at first",
       ["Hemoglobin", "Platelet Count", "WBC", "Automated Abs Neutrophil Cnt", "Creatinine", "ALT"], lab_list(), kind="labs",
       help="Charted on Labs until you choose others on this device.")
define("labNicknames", "names", "Lab names", {
           "Automated Abs Neutrophil Cnt": "Neutrophils (absolute)", "Lymphocytes Absolute": "Lymphocytes (absolute)",
           "Platelet Count": "Platelets", "Potassium, Blood": "Potassium", "Sodium, Blood": "Sodium",
           "Total Bilirubin": "Bilirubin (total)"},   # (each as lab-aliases.json's display names it, #1332)
       name_map(), kind="names", merge=True, help="A lab's name in the records, and the name to show for it. A lab not listed here shows by Sanguity's name "
            "for it, if it has one. To show a lab as the records name it, give it that same name here. To chart two names "
            "as one test: Lab name matches, below.")   # (#1333)
define("sources", "names", "Result sources", {}, name_map(), kind="names", merge=True,
       help="The short source tag on lab results (like EXT), and the name to show for it.")
ATTACHMENT_TYPES = {"pdf": "PDF", "image": "Images", "text": "Text", "html": "Web pages (HTML)"}


def ceiling_mb():
    """SYNC_MAX_ATTACHMENT_MB, read at each use: no setting goes above it."""
    return max(1, config.setting("SYNC_MAX_ATTACHMENT_MB"))


section("sync", "Sync defaults", "Defaults for every connection on this server; each connection can change its own.\n"
        "Attachments are the files records point at: visit notes, scans, reports.")
define("sync.attachAuto", "sync", "Fetch attachments automatically", True, yes_no("Fetching attachments automatically"),
       scope="install", private=False, kind="toggle",
       help="Off: each sync lists the attachments it left out, and you fetch the ones you want.")
define("sync.attachMaxMB", "sync", "Largest attachment fetched (MB)", min(20, ceiling_mb()),
       whole(1, ceiling_mb, "The largest attachment"), scope="install", private=False, kind="number",
       # (#1008, #1158) where the ceiling is set: (#1173) this card's own server setting, below its own
       help=lambda: f"Bigger ones are left out and listed. At most {ceiling_mb()} MB, the server's limit: One attachment, "
                    "at most, below, which applies after a restart.")
define("sync.attachTypes", "sync", "Kinds of attachment fetched", list(ATTACHMENT_TYPES),
       some_of(ATTACHMENT_TYPES, "Kinds of attachment"), scope="install", private=False, kind="choices",
       help="Other kinds (and these, when unticked) are left out and listed, to fetch if you want them.")
define("sync.attachBudgetMB", "sync", "Attachments per connection, in all (MB)", 2048,
       whole(1, 1024 * 1024, "The total for attachments"), scope="install", private=False, kind="number",
       help="Once a connection's attachments add up to this, the rest are left out and listed.")
define("sync.staleDays", "sync", "Warn when a connection hasn't synced for (days)", 3,
       whole(1, 365, "The number of days"), scope="install", private=False, kind="number",
       help="The profile's main page and the admins' notices say so, with a link to the connection.")
CHOICES = {"sync.attachTypes": ATTACHMENT_TYPES}

# ---------------------------------------------------------------- General → Host (#1000)
# The addresses people open Sanguity at (PUBLIC_ORIGINS), read at each use: the cross-site check, the address the app
# gives out (share links, calendar feeds, connected sources' return, the phone upload address) and Find your
# provider's return addresses. A change is guarded (routes_host.py): its effects said first, typed confirmation, and a
# list this page's own address wouldn't pass refused.
_ORIGIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*|\[[0-9a-f:.]+\]")


def origin_list(most=20):
    """A list of addresses as a browser's Origin says them (https://health.example.com, a port only where it isn't
    the scheme's own), lower case, each once; text is split at commas, spaces and line breaks."""
    def check(v):
        if isinstance(v, str):
            v = [p for p in re.split(r"[\s,]+", v) if p]
        if not isinstance(v, list):
            raise SettingError("The public addresses must be a list of addresses.")
        out = []
        for o in v:
            o = _text(o, "An address", 300).lower().rstrip("/")
            u = urllib.parse.urlsplit(o)
            host, _, port = u.netloc.rpartition(":") if not u.netloc.endswith("]") else (u.netloc, "", "")
            host, port = (host, port) if host and port.isdigit() else (u.netloc, "")
            if (u.scheme not in ("http", "https") or u.path or u.query or u.fragment or "@" in u.netloc
                    or not _ORIGIN.fullmatch(host) or (port and not 0 < int(port) < 65536)):
                raise SettingError(f"“{o}” isn't an address like https://health.example.com: https:// or http://, then "
                                   "its name, with a port only if it needs one, and nothing after.")
            if port in {"https": ("443",), "http": ("80",)}[u.scheme]:
                port = ""   # (a browser leaves the scheme's own port out of Origin)
            o = f"{u.scheme}://{host}{':' + port if port else ''}"
            if o not in out:
                out.append(o)
        if len(out) > most:
            raise SettingError(f"At most {most} addresses.")
        return out
    return check


section("host", "Host", "The addresses people open Sanguity at, and how this page reached the server.")
define("host.publicOrigins", "host", "Public addresses", [], origin_list(), scope="install", private=False, kind="origins",
       env="PUBLIC_ORIGINS",
       help=lambda: "One a line, like https://health.example.com. The first https:// one is the address the app gives out: "
                    "share links, calendar feeds, " + ("connected sources' return and " if connected_sources() else "") +   # (#1096)
                    "the phone upload address. Needed behind a reverse proxy that changes the Host header and sends no "
                    "X-Forwarded-Host; empty, each page uses the address it was opened at.\nOnce any is set, the server "
                    "answers only at these addresses' names, an IP address, localhost, a name without a dot and names "
                    "ending .local, .lan, .home, .home.arpa or .internal: a page elsewhere can't point a name of its own at "
                    "it. Any other name is refused, a home-network name on a domain of your own (nas.example.com, by split "
                    "DNS) or a Tailscale name (nas.tailnet.ts.net) included.\nTo open Sanguity at one, add its address here, "
                    "as it's typed in the browser, with its port if it has one (https://nas.example.com:8443).")

# ---------------------------------------------------------------- General → Phone receiver (#1003)
# The upload address (WATCH_UPLOAD_URL), read at each use by Sources → Phone and watch (watch_keys.addresses). A change
# says first how many profiles' phones need the new one (routes_host.py's effects). The receiver's own settings are
# shown read-only beside it (#998's default).

def upload_url(v):
    """An http(s) address with a name, or "" (none: each public address's host, or the page's, on RECEIVER_PORT)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    v = _text(v, "The upload address", 300)
    u = urllib.parse.urlsplit(v)
    try:
        u.port
    except ValueError:
        u = None
    if u is None or u.scheme not in ("http", "https") or not u.hostname or " " in v or "@" in u.netloc:
        raise SettingError(f"“{v}” isn't an upload address like https://health.example.com/ingest: https:// or http://, "
                           "then its name and the path your reverse proxy sends to the receiver.")
    return v


section("phone", "Phone receiver", "Where phones send watch and scale data, and the receiver's own settings.")
define("phone.uploadUrl", "phone", "Upload address", "", upload_url, scope="install", private=False, kind="url",
       env="WATCH_UPLOAD_URL",
       help="Only when the receiver is behind your own reverse proxy, like https://health.example.com/ingest. Empty, "
            "phones are given each public address's name (or this page's) on the receiver's published port.")

# ---------------------------------------------------------------- General → Notifications (#1130, notify.py)
# The install's own notification server: a self-hosted ntfy server's address (each person's own topic goes after it,
# notify.py). https only, unless its host is on the
# local network: an address of a private range, or a name that is one word or ends in a local suffix (notify.py checks
# again, as it sends, that such a name's addresses are all on the local network). Its access token is a secret, kept
# apart (notify.py: encrypted in meta, never given to a page), as the sign-in provider's client secret is. The rule by
# how a host is written (local_host) is server_settings', shared with the sharing address (#1339).


def notify_url(v):
    """An ntfy server's address (each person's own topic goes after it), or "" for none (nothing is sent)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    v = _text(v, "The notification server", 300)
    u = urllib.parse.urlsplit(v)
    try:
        u.port
    except ValueError:
        u = None
    if (u is None or u.scheme not in ("http", "https") or not u.hostname or " " in v or "@" in u.netloc
            or u.query or u.fragment):
        raise SettingError(f"“{v}” isn't a server's address like https://ntfy.example.com: https://, then your server's "
                           "name (and a path, if it's served under one).")
    if u.scheme == "http" and not local_host(u.hostname):
        raise SettingError(f"“{v}” would send notifications unencrypted over the internet: use https://. http:// is "
                           "only for a server on your local network (like 192.168.1.20, or a name like ntfy.lan).")
    return v.rstrip("/")


section("notify", "Notifications", "Sent only to a notification server you run yourself, and only to the people who "
        "turn them on.\nA self-hosted ntfy server. Nothing is sent until it's set and someone turns them on for a profile, "
        "under Settings → You → Notifications: each person gets a topic of their own there, unguessable, that only they "
        "subscribe to, and only the profiles they can see. Each says only which profile and what kind (\u201cSanguity: "
        "new records for Ben\u201d, \u201cSanguity: a dose is due for Ben\u201d): never a result, a medication or "
        "anything else of the records. Tapping one opens Sanguity, where its person signs in to see what it is.")
define("notify.url", "notify", "Notification server", "", notify_url, scope="install", private=False, kind="url",
       help="Your ntfy server's address, like https://ntfy.example.com. https:// only, unless the server is on your "
            "local network (like http://192.168.1.20, or http://ntfy.lan). Empty: nothing is sent.\nChanging it to "
            "another server (another scheme, name or port) makes every person's topic new: each sees the new address "
            "under Settings → You → Notifications, and subscribes to it again.")


# ---------------------------------------------------------------- Accounts and sign-in → Sign-in rules (#1001)
# How people sign in, each applying at once where it's used (config.setting, or install_value for those no variable
# stands for), with the fresh check and logged old and new as every install setting's change (#1006). Each is bounded,
# and never more lenient than Sanguity's own default (#998): a value outside is refused (400). Requiring two-factor
# sign-in for everyone is the meta row require_2fa (accounts.two_factor_required, PATCH /api/settings), shown in this
# section too; the Secure cookie is chosen here (#1158), each way from automatic asked first (cookie_goes). Shortening a
# sign-in or turning on idle sign-out ends sign-ins: the change counts them and asks first (routes_settings.py).
IDLE_LEAST = 5   # minutes: a shorter idle sign-out would end a sign-in while its person reads a page


def idle_minutes(v):
    v = whole(0, 1440, "Signing out when unused")(v)
    if 0 < v < IDLE_LEAST:
        raise SettingError(f"Signing out when unused must be off (0) or from {IDLE_LEAST} to 1440 minutes.")
    return v


idle_minutes.lo, idle_minutes.hi = 0, 1440


def one_of(choices, what):
    """One of choices ({id: label})."""
    def check(v):
        if not isinstance(v, str) or v not in choices:
            raise SettingError(f"{what} must be one of: {', '.join(choices.values())}.")
        return v
    return check


section("security", "Sign-in rules", "How people sign in to this server, and for how long. The switch and the choice apply at once; "
        "the numbers, with Save.")   # (Accounts and sign-in's, General → Security before #1119)
define("security.sessionDays", "security", "A sign-in lasts, with a second factor (days)", 30,
       whole(1, 30, "A sign-in's length"), scope="install", private=False, kind="number", env="SESSION_DAYS",
       help="From signing in, with an authenticator app or a passkey. Shorter ends the sign-ins older than that; "
            "longer applies to new ones.")
define("security.sessionHours", "security", "…without one (hours)", 12,
       whole(0, 12, "A sign-in's length without a second factor"), scope="install", private=False, kind="number",
       env="SESSION_HOURS_WITHOUT_2FA", help="For an account with no second factor yet. 0: no shorter limit, so a sign-in "
       "without a second factor lasts as long as one with (the days above), as before Sanguity had this limit.")
define("security.idleMinutes", "security", "Sign out when unused for (minutes)", 0, idle_minutes, scope="install",
       private=False, kind="number", env="SESSION_IDLE_MINUTES",
       help=f"0 is off. Otherwise from {IDLE_LEAST} to 1440 (a day): a sign-in left unused that long ends, and its open pages leave. "
            "Reading a document inside its frame, without touching the page around it, counts as unused.")
PROFILE_MAKERS = {"everyone": "Everyone signed in", "admins": "Admins only"}
define("security.profiles", "security", "Who may create profiles", "everyone", one_of(PROFILE_MAKERS, "Who may create profiles"),
       scope="install", private=False, kind="choice",
       help="A new profile is its maker's, to share under Profile → Sharing → People. Admins only: others ask an admin, who makes "
            "it and shares it with them.")
CHOICES["security.profiles"] = PROFILE_MAKERS
define("security.passwordMin", "security", "Shortest password (characters)", 12, whole(12, 64, "The shortest password"),
       scope="install", private=False, kind="number", env="PASSWORD_MIN_LENGTH",
       help="While a password is an account's only factor; never below 12 (OWASP ASVS; NIST SP 800-63B-4 asks 15). Asked the next time a "
            "password is set: those set already keep working.")
define("security.passwordMin2fa", "security", "…with two-factor sign-in on (characters)", 8,
       whole(8, 64, "The shortest password with two-factor sign-in"), scope="install", private=False, kind="number",
       env="PASSWORD_MIN_LENGTH_2FA", help="Never below 8.")
define("security.tempPasswordDays", "security", "A one-time password works for (days)", 7,
       whole(1, 7, "A one-time password's days"), scope="install", private=False, kind="number", env="TEMP_PASSWORD_DAYS",
       help="The one an admin gives a new account, or with a password reset: those given after a change.")
define("security.reauthMinutes", "security", "The fresh check lasts (minutes)", 5,
       whole(1, 5, "The fresh check's minutes"), scope="install", private=False, kind="number", env="REAUTH_MINUTES",
       help="Before the most powerful changes, like these, Sanguity asks for the password, a code or a passkey again, "
            "unless one was given within this long.")
COOKIE_CHOICES = {"auto": "Automatic", "always": "Always", "never": "Never"}


def cookie_goes(db, before, after, request, s):
    """(#1158) The Secure cookie away from automatic, asked first (routes_settings._confirmed): Always over a page that
    came over plain HTTP signs everyone out here for good (the browser keeps no Secure cookie over HTTP); Never lets the
    sign-in cookie travel unencrypted."""
    https = request is not None and request.url.scheme == "https"
    if after == before or after == "auto" and (before != "always" or https):
        return None
    if after == "auto":   # (#1158's review) from Always, over a page that came over plain HTTP (a change or a reset)
        return {"count": 1, "type": "automatic", "title": "Mark the sign-in cookie Secure only over HTTPS?", "action": "Automatic",
                "message": "This page came over plain HTTP as the server sees it (a reverse proxy that doesn't say HTTPS looks "
                           "the same): with Automatic, the sign-in cookie of a request like this one is no longer marked "
                           "Secure, so a browser may send it unencrypted."}
    if after == "always":
        if https:
            return None
        return {"count": 1, "type": "always secure", "title": "Always mark the sign-in cookie Secure?", "action": "Always Secure",
                "message": "This page came over plain HTTP: with Always, browsers keep no sign-in here, so you and everyone "
                           "reaching Sanguity this way are signed out and can't sign in again until it's reached over "
                           "HTTPS (or python -m server.manage config reset COOKIE_SECURE is run)."}
    return {"count": 1, "type": "never secure", "title": "Never mark the sign-in cookie Secure?", "action": "Never Secure",
            "message": "Browsers will then send the sign-in cookie over plain HTTP too, where anyone on the network between "
                       "can read it and sign in as that person. Only for a server reached over plain HTTP alone, on a network "
                       "you trust."}


define("security.cookieSecure", "security", "Secure sign-in cookie", "auto", one_of(COOKIE_CHOICES, "The Secure cookie"),
       scope="install", private=False, kind="choice", env="COOKIE_SECURE", confirm=cookie_goes,
       help="Automatic marks it Secure (sent only over HTTPS) when the request came over HTTPS, as your reverse proxy "
            "says. Always and Never are for a proxy that doesn't say.")
CHOICES["security.cookieSecure"] = COOKIE_CHOICES
# failed sign-ins before each further try waits (security.Throttle's kinds), never more than its FREE
SIGN_IN_TRIES = {"pair": "security.triesHere", "ip": "security.triesAddress", "user": "security.triesAccount"}
define("security.triesHere", "security", "Wrong tries before a wait: one account, from one place", 5,
       whole(3, 5, "Wrong tries from one place"), scope="install", private=False, kind="number",
       help="Then each try waits longer, up to 15 minutes. A browser that signed in before counts on its own.")
define("security.triesAddress", "security", "…from one address, at any account", 20, whole(10, 20, "Wrong tries from one address"),
       scope="install", private=False, kind="number", help="At least 10: a household often shares one address.")
define("security.triesAccount", "security", "…at one account, from anywhere", 30, whole(10, 30, "Wrong tries at one account"),
       scope="install", private=False, kind="number",
       help="At least 10: fewer would let a stranger hold someone up from signing in more cheaply. "
            "Whatever this is, after 100 wrong tries at one account in an hour, new browsers wait for the hour to pass; "
            "one that signed in to it before still gets in.")

# Install → Connected sources' switch (#1096; General → Experimental before #1153): connected sources, off by default
# (a fresh install's), on for an install that had a registered app or a connection when it was upgraded
# (keep_sources_on). connected_sources() is the one rule every connections, sync and directory route, the sync and
# directory schedulers and the outside gateway read; /api/me gives every page its plain on or off. Off keeps every connection and what it pulled: on again, they sync again.
section("experimental", "Experimental", "Parts of Sanguity that work but aren't recommended yet. Each change applies at once.")
define("experimental.connectedSources", "experimental", "Connected sources (experimental, not recommended yet)", False,
       yes_no("Connected sources"), scope="install", private=False, kind="toggle", env="CONNECTED_SOURCES",
       help="Patient portals and health plans connected from Sources, synced on a schedule, and Find your provider. "
            "Each portal needs an app registered with its vendor first, under Set up a source. Off: none of it "
            "is shown, nothing is synced and nobody is contacted for it; connections and what they brought are kept, "
            "and sync again when it's turned back on.")
SOURCES_KEPT = "connected_sources.kept"   # meta: keep_sources_on has run


def connected_sources():
    """(#1096) Whether connected sources are on: the value in force of Install → Connected sources' switch (#1153)."""
    return bool(install_value("experimental.connectedSources"))


def keep_sources_on(db):
    """(#1096) Once, at start-up: an install from before the switch that has a registered app or a connection keeps
    connected sources on (nothing stops syncing unasked); any other starts off. True when it turned the switch on."""
    if dbm.meta_get(db, SOURCES_KEPT):
        return False
    had = db.execute("SELECT EXISTS(SELECT 1 FROM smart_clients) OR EXISTS(SELECT 1 FROM connections)").fetchone()[0]
    on = bool(had) and "experimental.connectedSources" not in stored(db, "install")
    with dbm.transaction(db):
        if on:
            put(db, "experimental.connectedSources", True)
        dbm.meta_set(db, SOURCES_KEPT, "1")
    return on


# #992: the provider directory's weekly update (directory/update.py), shown in Install → Provider directory, not General
section("directory", "Provider directory", "What Find your provider searches: Epic's and Oracle Health's lists, read by this server.")
define("directory.weekly", "directory", "Keep the lists up to date", False, yes_no("Keeping the lists up to date"),
       scope="install", private=False, kind="toggle",
       help="Once a week, this server reads Epic's and Oracle Health's lists again. A failed update keeps the lists it has.")

# #1129: text recognition (ocr.py), in Install → General → Text recognition (gen-ocr.js, its own card)
LANGUAGE_CODE = re.compile(r"^[a-z_]{3,16}$")   # a Tesseract language file's name, without .traineddata


def language_codes(v):
    """The languages text recognition reads besides English (built in, always used): Tesseract's codes, at most 8."""
    if not isinstance(v, list) or len(v) > 8 or not all(isinstance(c, str) and LANGUAGE_CODE.fullmatch(c) and c not in ("eng", "osd") for c in v):
        raise SettingError("Languages are at most 8 language files' names (like deu or chi_sim), English aside.")
    return sorted(set(v), key=v.index)


section("ocr", "Text recognition", "Scanned documents read on this server, so a search finds them by their words.")
define("ocr.languages", "ocr", "Languages in use", [], language_codes, scope="install", private=False, kind="languages",
       screen=False, help="English always; each other language a document may be in. More languages make reading slower.")
define("ocr.downloads", "ocr", "Download languages from the tesseract-ocr project", False, yes_no("Downloading languages"),
       scope="install", private=False, kind="toggle", screen=False,
       help="Lets an admin download a language file from the tesseract-ocr project on GitHub, when they ask for one. "
            "Off: nothing is downloaded; a language file you have can still be imported.")

# #225: readings taken at home (and at visits) as Overview tiles beside the key labs, each with its latest value
HOME_TILES = {"bp": "Blood pressure", "glucose": "Blood glucose", "temp": "Body temperature"}
define("overview.homeTiles", "overview", "Home readings", [], some_of(HOME_TILES, "Home readings"), kind="choices",
       help="A tile each, after the key labs, with the latest reading, its date and where it came from: a phone app at "
            "home, or a visit's records.")
CHOICES["overview.homeTiles"] = HOME_TILES

# #186: the phone's and watch's measures the visit summary ticks at first (server/measures.py's sections, otherwise
# unticked; tests/test_condition_presets.py keeps the two lists the same), chosen here or by a condition's preset
SUMMARY_TICKS = {"home_bp": "Blood pressure at home", "glucose": "Blood glucose at home",
                 "temperature": "Body temperature at home", "oxygen": "Blood oxygen at home",
                 "respiratory": "Respiratory rate from the watch", "vo2max": "Cardio fitness (VO2 max)",
                 "immunizations": "Immunizations", "ecg": "ECGs and irregular rhythm notifications", "bmi": "BMI and growth",
                 "targets": "Your targets for home readings", "medlog": "Medication log"}   # as measures.LABELS (#234, #235)
section("summary", "Visit summary", "What the visit summary (Profile → Sharing → Visit summary) ticks before you choose.")
define("summary.ticked", "summary", "Measures ticked at first", [], some_of(SUMMARY_TICKS, "Measures ticked at first"),
       kind="choices", help="Those this profile has some of are ticked in the visit summary at first; you can still "
                            "untick them there. The others start unticked.")
CHOICES["summary.ticked"] = SUMMARY_TICKS

def _rules_still_safe(v):
    """(reread) Rules stored under an older, weaker check: those today's check refuses are left out, the rest kept."""
    check = workout_rules()
    kept = []
    for r in v if isinstance(v, list) else []:
        try:
            kept += check([r])
        except SettingError:
            continue
    return check(kept[:50])


define("visitWorkouts", "health", "Visits that count as workouts", [], workout_rules(), kind="rules", reread=_rules_still_safe,
       help="Past visits whose title contains the text count as a workout of that many minutes, once a day per rule.\n"
            "The text is matched ignoring case. Tick “Match a pattern” to match a regular expression instead (an advanced option).")


# ---------------------------------------------------------------- #39 milestones
# Named dates (diagnosis, surgery, treatment start...): markers on every chart and "since" periods on Health and
# Costs. They were corrections.json's, carried into the setup build's data.json; since #39 they are this profile
# setting (encrypted, like every private one), moved in once at start-up (server/milestones.py).

def milestone_list(most=50):
    def check(v):
        if not isinstance(v, list):
            raise SettingError("This must be a list of milestones.")
        out = {}
        for m in v:
            if not isinstance(m, dict):
                raise SettingError("Each milestone needs a date and a name.")
            d = m.get("date")
            try:
                day = datetime.date.fromisoformat(d[:10]) if isinstance(d, str) else None
            except ValueError:
                day = None
            if day is None or not 1900 <= day.year <= 2100:
                raise SettingError(f"“{d}” isn't a date (year-month-day, like 2026-03-01).")
            label = _text(m.get("label") or "Milestone", "A milestone's name", 60)
            primary = m.get("primary", False)
            if not isinstance(primary, bool):
                raise SettingError("“Primary” must be on or off.")
            key = (day.isoformat(), label)
            out[key] = out.get(key, False) or primary   # the same date and name twice: one milestone
        if sum(out.values()) > 1:
            raise SettingError("Only one milestone can be the primary one.")
        if len(out) > most:
            raise SettingError(f"At most {most} milestones.")
        return [{"date": d, "label": n, **({"primary": True} if p else {})} for (d, n), p in sorted(out.items())]
    return check


section("milestones", "Milestones", "Named dates, like a diagnosis, a surgery or the start of a treatment, marked on "
        "every chart.\nPeriods on Body and activity and Costs count “since” each one.")
define("milestones", "milestones", "Milestones", [], milestone_list(), kind="milestones",
       help="The primary milestone is the one the Overview counts from, with its own “Since” button above the "
            "records (the first, if none is marked).")


# ---------------------------------------------------------------- tabs (#40) and theme (#45)

TABS = ("overview", "health", "medications", "timeline", "documents", "labs", "costs")   # the main tabs' ids ("health" is Body and activity)
TAB_NAMES = {"overview": "Overview", "health": "Body and activity", "medications": "Medications", "timeline": "Timeline",
             "documents": "Documents", "labs": "Labs", "costs": "Costs"}
OLD_TABS = {"heatmap": "labs", "trends": "labs"}   # #172: Trends ("labs") and Lab heatmap are the one Labs tab
NEW_TABS = {"medications": "health", "documents": "timeline"}   # #275, documents 1: a tab added since layouts were saved, and the tab it goes after in one
GONE_TABS = {"words"}   # (#1520) a tab only 0.4.0's own development had, now a section of Help: left out of a layout that names it


def tab_layout(v):
    """{"order": [tab ids], "hidden": [tab ids]}: every tab in order (one left out goes at the end, in the default
    order, so a tab added later shows up; Medications, added later still, goes after Body and activity wherever that
    is, NEW_TABS: #275, and Documents after the Timeline: documents 1), the hidden ones in that order. At least one tab stays shown.

    A layout from before #172 names Trends ("labs") and Lab heatmap ("heatmap"): Labs takes the place of the first of
    them, and is hidden only if both were (stored values are read through this too: reread)."""
    if not isinstance(v, dict) or set(v) - {"order", "hidden"}:
        raise SettingError("This must give the tabs' order and which are hidden.")
    lists = {}
    for part in ("order", "hidden"):
        x = v.get(part, [])
        if not isinstance(x, list) or not all(isinstance(t, str) for t in x):
            raise SettingError("The tabs must be a list of tab names.")
        for t in x:
            if t not in TABS and t not in OLD_TABS and t not in GONE_TABS:
                raise SettingError(f"There's no tab called “{t[:40]}”.")
        lists[part] = [t for t in x if t not in GONE_TABS]
    hidden = set(lists["hidden"])
    if (set(lists["order"]) | hidden) & set(OLD_TABS):   # from before #172: Labs hidden only if Trends and Lab heatmap were
        labs = "heatmap" in hidden and bool(hidden & {"labs", "trends"})
        hidden = {t for t in hidden if t not in ("labs", "trends", "heatmap")} | ({"labs"} if labs else set())
    order = list(dict.fromkeys(OLD_TABS.get(t, t) for t in lists["order"]))
    for t in TABS:
        if t not in order:
            after = NEW_TABS.get(t)
            order.insert(order.index(after) + 1 if after in order else len(order), t)
    hidden = [t for t in order if t in hidden]
    if len(hidden) == len(order):
        raise SettingError("At least one tab must stay shown.")
    return {"order": order, "hidden": hidden}


THEMES = ("system", "light", "dark")


def theme(v):
    if v not in THEMES:
        raise SettingError("The theme must be light, dark, or follow the system.")
    return v


section("tabs", "Tabs", "Which tabs this profile shows, and in what order.")
section("appearance", "Appearance", "How Sanguity looks for you, on every device you sign in on.")

define("tabs", "tabs", "Tabs", {"order": list(TABS), "hidden": []}, tab_layout, kind="tabs", private=False, reread=True,
       help="A hidden tab leaves the top bar and its More menu; a saved view or a link to it opens the first shown tab.")
define("theme", "appearance", "Theme", "system", theme, scope="user", kind="theme", private=False,
       help="On every device you sign in on. Dark mode or Light mode in your menu changes it too.")
# (#1688) the text's size, the person's own: data-text-size on <html> when not Normal (util.js applyTheme, theme.js before
# the page draws), the root's size a percentage of the browser's own (tokens.css). Its help says the words people search
# Settings for it by (Find in Settings reads a setting's own words): bigger, larger, zoom, font, text size.
TEXT_SIZES = {"normal": "Normal", "large": "Large", "larger": "Larger"}
define("textSize", "appearance", "Text size", "normal", one_of(TEXT_SIZES, "The text size"), scope="user", kind="choice",
       private=False, help="Makes all text bigger, on top of your browser's own text size (its zoom or font size).")
CHOICES["textSize"] = TEXT_SIZES
TONES = {"warm": "Warm", "cool": "Cool"}   # (#1316) the neutrals: data-tone on <html> when cool, util.js applyTheme; warm the default
define("tone", "appearance", "Tone", "warm", one_of(TONES, "The tone"), scope="user", kind="choice", private=False,
       help="The page's grays, warm or cool, in light and dark alike. The data's colors stay the same.")
CHOICES["tone"] = TONES
IN_RANGE = {"grey": "Blue", "green": "Green"}   # (#1108) the heatmap's in-range cells: data-inrange on <html>, util.js applyTheme;
# "grey" the reference band's blue wash since #1300 (the key kept, as people have it saved)
define("inRange", "appearance", "In-range results", "grey", one_of(IN_RANGE, "In-range results"), scope="user",
       kind="choice", private=False,
       help="How the Labs heatmap draws a result inside the range its report gave. Green says only that, not that it's "
            "good; out of range stays red with ▲ or ▼.")
CHOICES["inRange"] = IN_RANGE


# ---------------------------------------------------------------- the getting-started guide (#199): each person's own
# Whether this person has seen the guide (guide.html), finished it or skipped it: until it's been seen, an empty
# profile of their own opens it by itself, once ("shown": left by the menu, it isn't forced on them again). Not on the
# Settings screen; the guide stays a menu item away whatever this says.

GUIDE_STATES = ("", "shown", "skipped", "done")


def guide_state(v):
    if v not in GUIDE_STATES:
        raise SettingError("The guide is shown, done, skipped, or not yet any of them.")
    return v


section("guide", "Getting started", "The guide to a profile's first records.")
define("guide", "guide", "Getting started guide", "", guide_state, scope="user", kind="guide", private=False, screen=False)

# Labs → Latest's Show (#1259): each person's own. What Latest shows: every lab's latest result, only what's new since
# they last looked (latest_seen.py), or the latest draw day's. Kept for the account, on every device; chosen on Latest
# itself, not on the Settings screen.
LATEST_SHOW = {"all": "Everything", "new": "New since I last looked", "day": "The latest draw day"}
define("latest.show", "appearance", "Latest shows", "all", one_of(LATEST_SHOW, "What Latest shows"), scope="user", kind="choice",
       private=False, screen=False)
CHOICES["latest.show"] = LATEST_SHOW


# ---------------------------------------------------------------- dates and times (#42): each person's own

def time_zone(v):
    """An IANA time zone name ("America/Chicago"), or "" for not chosen yet (the page then sets the browser's own
    the first time it loads). Checked against the system's time zone database when it has one."""
    if v == "":
        return v
    if not isinstance(v, str) or len(v) > 64 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}", v):
        raise SettingError("A time zone is a name like America/Chicago or Europe/Paris.")
    known = _zones()
    if known and v not in known:
        raise SettingError(f"There's no time zone called {v}.")
    return v


@functools.lru_cache(maxsize=None)   # (read once: an export with many logged doses asks for each)
def _zones():
    try:
        import zoneinfo
        return zoneinfo.available_timezones()   # empty where there's no time zone database (Windows without tzdata)
    except Exception:
        return set()


DATE_FORMATS = {"mdy": "Nov 15, 2026", "dmy": "15 Nov 2026", "ymd": "2026-11-15"}


def date_format(v):
    if isinstance(v, str) and (v == "" or v in DATE_FORMATS):
        return v
    raise SettingError("The date format must be one of: " + ", ".join(DATE_FORMATS.values()) + ".")


def local_now(db, uid):
    """Now, as a naive wall-clock time in the person's own time zone (the server's, when theirs isn't set or the
    system has no time zone database): for dates the server writes for someone, like an export's file name."""
    from datetime import datetime
    zone = effective(db, None, uid)["dates.timeZone"][0]
    if zone:
        try:
            import zoneinfo
            return clock.now(zoneinfo.ZoneInfo(zone)).replace(tzinfo=None)
        except Exception:
            pass
    return clock.now()


section("dates", "Dates and times", "How dates are shown to you, and where your days begin and end.")
define("dates.timeZone", "dates", "Time zone", "", time_zone, scope="user", private=False, kind="timezone",
       help="Days on the Timeline, Body and activity, and Costs tabs start at midnight here, and times are shown in it. "
            "Set from this browser the first time you sign in.")
define("dates.format", "dates", "Date format", "", date_format, scope="user", private=False, kind="dateformat",
       help="How dates are written. Set from this browser's language the first time you sign in.")


# ---------------------------------------------------------------- Household (#1669)

def profile_ids(v, most=500):
    """None (not chosen) stays None; else a list of at most `most` profile numbers (whole numbers, not on/off, from 1
    to 2**53), each once, in their order. Ids of profiles one isn't on are kept here and ignored where read
    (household.build): a check can't see memberships."""
    if v is None:
        return None
    what = "Profiles left off Household are a list of profile numbers."
    if not isinstance(v, list) or len(v) > most:
        raise SettingError(what)
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= 2 ** 53:
            raise SettingError(what)
        if x not in out:
            out.append(x)
    return out


section("household", "Household",
        "Today across every profile you look after: which it lists, and whether Sanguity opens on it.")
# (#1669) each person's own, on Settings → You → Display (household 4)
define("household.left", "household", "Profiles on Household", None, profile_ids, scope="user", private=False, kind="profiles",
       help="Those ticked are listed on Household. The demo profile isn't, unless you tick it.")
define("household.start", "household", "Start on Household", False, yes_no("Start on Household"), scope="user",
       private=False, kind="toggle",
       help="Open Household, not the last profile, when you sign in or open Sanguity, while you look after two or more "
            "profiles (the demo profile doesn't count).")


# ---------------------------------------------------------------- saved Trends views (#37)

def trend_views(most=30):
    """[{"name", "labs": [lab names], "default": bool}]: named sets of labs for Trends, names unique (ignoring case),
    at most one the default (the labs Trends starts with, instead of trends.defaultLabs)."""
    labs = lab_list()
    def check(v):
        if not isinstance(v, list):
            raise SettingError("This must be a list of views.")
        out, seen = [], set()
        for x in v:
            if not isinstance(x, dict) or set(x) - {"name", "labs", "default"}:
                raise SettingError("Each view needs a name and its labs.")
            name = _text(x.get("name"), "A view's name", 60)
            if name.casefold() in seen:
                raise SettingError(f"There's more than one view called “{name}”.")
            seen.add(name.casefold())
            chosen = labs(x.get("labs"))
            if not chosen:
                raise SettingError(f"The view “{name}” needs at least one lab.")
            if not isinstance(x.get("default", False), bool):
                raise SettingError(f"Whether “{name}” is the default must be yes or no.")
            out.append({"name": name, "labs": chosen, "default": x.get("default", False)})
        if sum(x["default"] for x in out) > 1:
            raise SettingError("Only one view can be the default.")
        if len(out) > most:
            raise SettingError(f"At most {most} views.")
        return out
    return check


define("trends.views", "trends", "Saved views", [], trend_views(), kind="views",
       help="Named sets of labs to pick from on Labs (save one there from what's charted).\nThe default view is "
            "what Labs charts at first, instead of the labs above.")


# ---------------------------------------------------------------- unit preferences (#41)

UNIT_CHOICES = {   # part -> {choice: label}; the conversions themselves are units.py's, exact ones only
    "lab": {"reported": "As reported", "conventional": "mg/dL, g/dL (conventional)", "si": "mmol/L, g/L (SI)"},
    "weight": {"reported": "As reported", "lb": "lb", "kg": "kg"},
    "temperature": {"reported": "As reported", "F": "°F", "C": "°C"},
    "height": {"reported": "As reported", "cm": "cm", "ftin": "ft and in"},   # #194: heights, and lengths in cm or in
}


def unit_prefs(v):
    """{"lab": ..., "weight": ..., "temperature": ..., "height": ...}, each one of UNIT_CHOICES; a part left out is
    "reported"."""
    if not isinstance(v, dict) or set(v) - set(UNIT_CHOICES):
        raise SettingError("This must say which units to show lab values, weights, temperatures and heights in.")
    out = {}
    for part, choices in UNIT_CHOICES.items():
        x = v.get(part, "reported")
        if not isinstance(x, str) or x not in choices:
            raise SettingError(f"There's no {part} unit called “{str(x)[:20]}”.")
        out[part] = x
    return out


section("units", "Units", "The units you see values in, on every profile.\nOnly exact conversions are made; a test "
        "without one stays in the unit its lab reported, and the reported value is always shown beside a converted one.")
define("units", "units", "Units", {p: "reported" for p in UNIT_CHOICES}, unit_prefs, scope="user", kind="units",
       private=False, help="Lab tests: glucose, creatinine, urea nitrogen (BUN), calcium and magnesium convert between "
       "mg/dL and mmol/L (creatinine in µmol/L); hemoglobin, MCHC, albumin and total protein between g/dL and g/L. "
       "Heights and other lengths between cm and inches (feet and inches in About this person).")
CHOICES["units"] = UNIT_CHOICES


# ---------------------------------------------------------------- #44 reference ranges from settings (server/ranges.py)

from . import ranges as _ranges


def _range_check(f):
    def check(v):
        try:
            return f(v)
        except _ranges.RangeError as e:
            raise SettingError(str(e)) from None
    return check


section("ranges", "Reference ranges", "Your own ranges, used only for results whose report gives none.\nEach is "
        "labeled “range from settings” wherever it colors a result; a range printed on a report is always the one used.")
define("ranges.overrides", "ranges", "Ranges for results without one", [], _range_check(_ranges.check_overrides),
       kind="ranges", help="By the lab's name in the records and its unit. Leave the age empty for every age.\n"
                           "A result in another unit gets none, and nothing is converted. A row for female or male wins over "
                           "one for anyone. The age and sex are those set under About this person.")


# ---------------------------------------------------------------- #194 about this person (server/person.py)
# Not on the Settings screen: Settings → About this person (routes_person.py) changes them. Before #194 the birth date
# and sex were ranges.birthDate and ranges.sex; schema step 30 renamed them, and LEGACY reads a file that has the old names.

from . import person as _person


def _person_check(f):
    def check(v):
        try:
            return f(v)
        except _person.PersonError as e:
            raise SettingError(str(e)) from None
    return check


section("person", "About this person", "Details some views depend on: the age on each result's day, ranges of your "
        "own by sex and age, and what is built on height. Each is optional.")
define("person.birthDate", "person", "Birth date", "", _person_check(_person.check_birth), kind="birthdate", screen=False,
       help="For the age on the day of each result (ranges of your own by age band) and what depends on age.")
define("person.sex", "person", "Sex used for reference ranges", "", _person_check(_person.check_sex), kind="rangesex",
       screen=False, help="What labs base their reference ranges on: female, male, or not set. Not gender identity.")
define("person.heights", "person", "Height", [], _person_check(_person.check_heights), kind="heights", screen=False,
       help="Dated heights, in centimeters, each with the unit it was typed in.")
from . import hrzones as _hrzones   # #197: a measured maximum heart rate, for heart rate zones on workouts


def _max_hr_check(v):
    try:
        return _hrzones.check_max(v)
    except _hrzones.ZoneError as e:
        raise SettingError(str(e)) from None


define("person.maxHr", "person", "Maximum heart rate", 0, _max_hr_check, kind="maxhr", screen=False,
       help="A maximum heart rate measured (in an exercise test, say), in beats a minute; 0 when not set. Heart rate "
            "zones on workouts use it, else the common estimate of 220 minus the age.")

define("person.dueDate", "person", "Due date, if born early", "", _person_check(_person.check_due), kind="duedate", screen=False,
       help="For a baby born early, the day they were due: growth charts use the corrected age before 2 years (#196).")
define("person.bloodType", "person", "Blood type", "", _person_check(_person.check_blood), kind="bloodtype", screen=False,
       help="As typed, for the emergency card; a blood type lab result in the records is used instead (#1126).")
define("person.contacts", "person", "Emergency contacts", [], _person_check(_person.check_contacts), kind="contacts", screen=False,
       help="Name, relationship and phone of each, in order, for the emergency card (#1126).")
from . import ecard as _ecard   # #1162: the emergency card as the person made it


def _ecard_check(v):
    try:
        return _ecard.check(v)
    except ValueError as e:
        raise SettingError(str(e)) from None


define("emergency.card", "person", "Emergency card", _ecard.empty(), _ecard_check, kind="emergencycard", screen=False,
       help="What's on the emergency card, as added in its editor (Profile → Emergency card), and where (#1162).")
from . import targets as _targets   # #234: targets of your own for home readings, as the care team gave them


def _targets_check(v):
    try:
        return _targets.check(v)
    except _targets.TargetError as e:
        raise SettingError(str(e)) from None


define("person.targets", "person", "Targets of your own", {}, _targets_check, kind="targets", screen=False,
       help="For readings taken at home: a target each, as your care team gave it, with who set it and when (#234).")
LEGACY = {"ranges.birthDate": "person.birthDate", "ranges.sex": "person.sex"}   # old name in a settings.json -> now


# ---------------------------------------------------------------- #161 the journal's symptom groups (server/journal.py)
# Not on the Settings screen: the journal's card on the Timeline tab changes them (journal.js). Sealed: symptom names
# are health information.
from . import journal as _journal
from .importers import _payments   # (#1164) the choice a payments file is read with


def _groups_check(v):
    try:
        return _journal.check_groups(v)
    except _journal.JournalError as e:
        raise SettingError(str(e)) from None


section("costs", "Costs", "The month a tax year starts in, for Costs' tax-year report, and what counts as care in the payments files you upload.")
# (#1165) on Settings → Dashboard too, as Costs' own (taxreport.py, #1136)
define("costs.taxStart", "costs", "Tax year starts in", 1, whole(1, 12, "The tax year's first month"), kind="month",
       private=False, help="The tax-year report on Costs sums the payments from this month. January is the calendar year.")


def payment_choices(v):
    """(#1164) What counts as care in each kind of payments file, as the last import of it chose."""
    if not isinstance(v, dict) or not set(v) <= set(_payments.FORMATS):
        raise SettingError("Payments files' choices are one per kind of file: firefly, actual, ofx, qif or csv.")
    try:
        return {k: _payments.clean_choice(x) for k, x in v.items()}
    except ValueError as e:
        raise SettingError(str(e)) from None


define("costs.paymentChoices", "costs", "Payments files: what counts as care", {}, payment_choices,
       kind="paymentChoices", screen=True, readers="editor",
       help="What counts as care in each kind of payments file, as you last chose it: only those payments are kept. "
            "Change it here, or forget it and the next file of that kind asks again.")
CHOICES["costs.paymentChoices"] = _payments.KINDS
section("journal", "Journal", "Symptom groups: your own named sets of symptoms, logged in one go.")
define("journal.groups", "journal", "Symptom groups", [], _groups_check, kind="groups", screen=False,
       help="Named sets of symptoms, such as “Migraine day”: headache, nausea, light sensitivity. Each is logged with "
            "its own severity.")


# ---------------------------------------------------------------- refill running low (#1667, refill 3)
# How many days before a supply ends its count says it's running low (supply.py; a medication's own lead, med_supply,
# wins). Its default is supply.LEAD. Sealed, as every private one is. On Profile → Dashboard → Medications since refill
# 5, where the Medications page shows supplies.
section("meds", "Medications", "When a medication's supply is said to be running low.")
define("meds.refillLead", "meds", "Days before a supply ends to say it's running low", 7,
       whole(1, 60, "The days before a supply ends"), kind="number",
       help="From 1 to 60. A medication with its own number of days uses that instead.")


# ---------------------------------------------------------------- #1135 key documents (server/keydocs.py)
# Not on the Settings screen: a document's drawer marks it. Sealed: what a document is, and where it's kept, are health
# information. Since DOC-2 (documents 3, #1401) a mark is a row of the documents' catalogue (doccat.py): this setting is
# read only to move it there (doccat.move_keydocs, once; put() moves a value stored since at once), and is {} after.
from . import keydocs as _keydocs


def _keydocs_check(v):
    try:
        return _keydocs.check(v)
    except _keydocs.KeyDocError as e:
        raise SettingError(str(e)) from None


section("keydocs", "Key documents", "Documents marked as key ones: an advance directive, a power of attorney, a POLST.")
define("keyDocs", "keydocs", "Key documents", {}, _keydocs_check, kind="keydocs", screen=False, records=True,
       help="Each marked document's kind and where it's kept, by its record (#1135).")


# ---------------------------------------------------------------- saved views of Documents (documents 5, #1402; docviews.py)
# Each account's own, on each profile, by the profile's uid (version 59): sealed, as a view's names and filters can be
# health information. Not on the Settings screen: the Documents tab saves them (PUT …/doc-views).
from . import docviews as _docviews


def _docviews_check(v):
    try:
        return _docviews.check_map(v)
    except _docviews.ViewError as e:
        raise SettingError(str(e)) from None


section("documents", "Documents", "Your own saved views of the Documents tab, on each profile.")
define(_docviews.KEY, "documents", _docviews.LABEL, [], _docviews_check, scope="user", kind="docviews", screen=False,
       by_profile=True, help="Saved from the Documents tab (Save this view…): each one's filters, search and sort, seen only by you.")


# ---------------------------------------------------------------- Logs and activity → Logging (#1002; General's before #1153)
section("logging", "Logging", "What the server keeps of who did what.")
_entries = lambda k: f"{k:,} {'entry' if k == 1 else 'entries'}"   # noqa: E731


def _activity_goes(db, before, after, request=None, s=None):
    """(#1002) Fewer days of activity kept: the entries the next daily clean-up then deletes (activity.py), every
    profile's and the install's own, counted."""
    if after >= before:
        return None
    profiles, install = db.execute("SELECT IFNULL(SUM(profile_id IS NOT NULL), 0), IFNULL(SUM(profile_id IS NULL), 0) "
                                   "FROM activity WHERE at < ?", (dbm.now() - after * 86400,)).fetchone()
    if not profiles + install:
        return None
    n = profiles + install
    return {"count": n, "title": f"Delete {n:,} activity {'entry' if n == 1 else 'entries'}?", "action": "Keep fewer days",
            "message": f"Keeping {after} days of activity instead of {before} deletes {_entries(profiles + install)} older "
                       f"than {after} days at the next daily clean-up: {_entries(profiles)} of the profiles' activity "
                       f"and {_entries(install)} of the install's own. They can't be brought back."}


define("activity.days", "logging", "Activity kept for (days)", 365, whole(30, 3650, "The days of activity kept"),
       scope="install", private=False, kind="number", env="ACTIVITY_DAYS", confirm=_activity_goes,
       help="Each profile's activity and the install's own: older entries are deleted once a day.")


# ---------------------------------------------------------------- (#1159) Install → General → This server
section("instance", "This server", "Its name, whether it looks for new versions, and what new people start with.")


def instance_name(v):
    """"" (none) or a short name shown in the browser's title and the top bar, to tell installs apart."""
    if not isinstance(v, str):
        raise SettingError("The server's name must be some text.")
    v = " ".join(v.split())
    if len(v) > 40 or any(ord(c) < 0x20 or 0x7f <= ord(c) < 0xa0 for c in v):
        raise SettingError("The server's name is at most 40 characters, on one line.")
    return v


define("instance.name", "instance", "Name of this server", "", instance_name, scope="install", private=False, kind="text",
       screen=False, help="Shown in the browser's title and the top bar, to tell installs apart (Home, Test). Empty: none.")
define("updates.check", "instance", "Check for new versions", False, yes_no("Checking for new versions"), scope="install",
       private=False, kind="toggle", screen=False,
       help="Once a day, this server asks GitHub for Sanguity's latest release (api.github.com, listed under Outside "
            "connections) and tells admins when there's a newer one. Nothing about this server or anyone is sent. Off: "
            "nobody is asked.")
# the defaults for new people: the install's own rows of these settings of each person's (a broader row is the
# default under a narrower one), which each person can still change for themselves
NEW_PEOPLE = ("dates.timeZone", "dates.format", "units")


# ---------------------------------------------------------------- (#1167) Install → Outside connections
# Each kind of outside connection's switch, "No outside connections at all" over them all, and the hosts blocked:
# outside.refusal() reads them, and net.py asks it before anything is sent (the one way out). Connected sources',
# text-recognition downloads' and the update check's switches are their own settings, shown here and in their place.
section("outside", "Outside connections", "Who this server may contact, and what it did.")
define("outside.none", "outside", "No outside connections at all", False, yes_no("No outside connections at all"),
       scope="install", private=False, kind="toggle", screen=False)
for _key, _what in (("outside.healthLinks", "Health Link fetching"), ("outside.signIn", "The sign-in provider"),
                    ("outside.notifications", "Notifications"), ("outside.directory", "Provider directory updates"),
                    ("outside.offsite", "Off-site backups")):   # (#156)
    define(_key, "outside", _what, True, yes_no(_what), scope="install", private=False, kind="toggle", screen=False)
HOST_ENTRY = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*(?::\d{1,5})?|\[[0-9a-f:.]+\](?::\d{1,5})?")
BLOCKED_MOST = 100


def host_list(v):
    """Hosts as Outside connections lists them (host[:port], lowercased, without :443 or :80), at most BLOCKED_MOST."""
    if not isinstance(v, list) or len(v) > BLOCKED_MOST:
        raise SettingError(f"Blocked hosts are a list of at most {BLOCKED_MOST}.")
    out = []
    for h in v:
        h = str(h).strip().lower().rstrip(".")
        for p in (":443", ":80"):
            h = h[:-len(p)] if h.endswith(p) else h
        if not h or len(h) > 255 or not HOST_ENTRY.fullmatch(h):
            raise SettingError(f"“{str(h)[:60]}” isn't a host (like fhir.example.org or 10.0.0.5:8443).")
        if h not in out:
            out.append(h)
    return out


define("outside.blocked", "outside", "Blocked hosts", [], host_list, scope="install", private=False, kind="hosts", screen=False)


# ---------------------------------------------------------------- (#156) Install → Backups → Off-site copies
# Where each backup goes once sealed again (offsite.py), and how copies are sent, kept and checked: read by the off-site
# thread (slice 3). Changed only on their own page (OWN_PAGES: slice 4's routes, which ask for a passing test of a new
# target and the recovery phrase's own steps first), never through the generic routes or the command line (elsewhere).
# None holds a sign-in: the address refuses one, and the storage's sign-in is kept apart, sealed (meta offsite.secret).
# No check's message repeats what was typed: a secret typed into the wrong box never comes back in an error.
OWN_PAGES = {"offsite": "Settings → Install → Backups → Off-site copies"}   # section -> the only page that changes it


def elsewhere(d):
    """(#156) The sentence refusing a change to d through the generic routes and the command line, or None: a section of
    OWN_PAGES is saved only by its page's own routes (Off-site copies: a passing test and the recovery phrase first)."""
    where = OWN_PAGES.get(d.section)
    return f"“{d.label}” is changed under {where}, not here." if where else None


OFFSITE_KINDS = {"off": "Off", "s3": "S3-compatible storage", "sftp": "SFTP", "webdav": "WebDAV"}
OFFSITE_ADDRESSING = {"path": "Path (address/bucket)", "virtual": "Virtual host (bucket.address)"}
OFFSITE_SEND = {"every": "Every backup", "daily": "The newest, once a day", "weekly": "The newest, once a week"}
OFFSITE_DELETES = {"sanguity": "Sanguity", "storage": "My storage does"}
OFFSITE_CHECKS = {"monthly": "Monthly", "weekly": "Weekly", "off": "Never"}
OFFSITE_ADDRESS = "The off-site address must be like https://s3.example.com."
OFFSITE_ADDRESS_WEBDAV = "The off-site address must be a folder's, like https://cloud.example.com/remote.php/dav/files/alice."
OFFSITE_SIGN_IN = ("The off-site address can't hold a user name or password: they're asked for on their own, and kept "
                   "sealed.")
OFFSITE_HTTP = ("The off-site address must start with https://. http:// is only for a server on your local network (like "
                "192.168.1.20, or a name like nas.lan).")
OFFSITE_SFTP = "An SFTP address is sftp:// and the server's name (and :port): put the folder under the bucket or folder."
OFFSITE_REGION = "The off-site region is a name like us-west-004 or auto: small letters, digits and hyphens."
OFFSITE_BUCKET = ("The off-site bucket or folder must be a name like my-backups or a folder like /srv/backups: one line, at "
                  "most 255 characters, with no .. in it.")
OFFSITE_PREFIX = ("The off-site folder within it is letters, digits, dots, hyphens and underscores, in parts split by /, "
                  "like sanguity or home/sanguity.")
OFFSITE_USER = "The off-site user name must be one line of at most 200 characters, without a colon."
_REGION = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
_PREFIX_PART = re.compile(r"[A-Za-z0-9._-]+")


def _one_line(v):
    """A str with no control character (below 32, or 127): one line, no tab."""
    return isinstance(v, str) and not any(ord(c) < 32 or ord(c) == 127 for c in v)


def _blank(v):
    return v is None or (isinstance(v, str) and not v.strip())


def offsite_endpoint(v):
    """The storage's address: https://, http:// to a host on the local network, or sftp:// and a host (and :port) only;
    never a user name or password in it, a query or a fragment. "" when none. Kept as typed, without a trailing /."""
    if _blank(v):
        return ""
    if not isinstance(v, str):
        raise SettingError(OFFSITE_ADDRESS)
    v = v.strip()
    if not _one_line(v) or len(v) > 300 or " " in v or "?" in v or "#" in v:   # (urlsplit drops tabs and line breaks)
        raise SettingError(OFFSITE_ADDRESS)
    u = None   # the refusal is raised after the except block: a ValueError's words can quote the port as typed
    try:
        u = urllib.parse.urlsplit(v)
        u.port
    except ValueError:
        u = None
    if u is None:
        raise SettingError(OFFSITE_ADDRESS)
    if "@" in u.netloc:
        raise SettingError(OFFSITE_SIGN_IN)
    host = u.netloc.lower()
    host = host.rsplit(":", 1)[0] if u.port is not None else host
    if u.scheme not in ("https", "http", "sftp") or not u.hostname or not _ORIGIN.fullmatch(host):
        raise SettingError(OFFSITE_ADDRESS)
    if u.scheme == "sftp" and u.path not in ("", "/"):
        raise SettingError(OFFSITE_SFTP)
    if u.scheme == "http" and not local_host(u.hostname):
        raise SettingError(OFFSITE_HTTP)
    return v.rstrip("/")


def offsite_region(v):
    """A storage region's name (us-west-004, auto), or "" for none."""
    if _blank(v):
        return ""
    if not isinstance(v, str) or not _REGION.fullmatch(v.strip()):
        raise SettingError(OFFSITE_REGION)
    return v.strip()


def offsite_bucket(v):
    """A bucket's name, or a folder on an SFTP or WebDAV server, without a trailing / (the top folder, "/"); "" for none."""
    if _blank(v):
        return ""
    if not isinstance(v, str):
        raise SettingError(OFFSITE_BUCKET)
    v = v.strip()
    if not _one_line(v) or len(v) > 255 or "\\" in v or ".." in v:
        raise SettingError(OFFSITE_BUCKET)
    return v.rstrip("/") or "/"


def offsite_prefix(v):
    """The folder within the bucket or folder that copies go in, its parts split by / (none at either end); "" for none."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise SettingError(OFFSITE_PREFIX)
    v = v.strip().strip("/")
    if not v:
        return ""
    if len(v) > 200 or not all(_PREFIX_PART.fullmatch(p) and p not in (".", "..") for p in v.split("/")):
        raise SettingError(OFFSITE_PREFIX)
    return v


def offsite_user(v):
    """The user name at the storage (SFTP, WebDAV), or "" for none: its password or key is kept apart, sealed."""
    if _blank(v):
        return ""
    if not isinstance(v, str):
        raise SettingError(OFFSITE_USER)
    v = v.strip()
    if not _one_line(v) or len(v) > 200 or ":" in v:
        raise SettingError(OFFSITE_USER)
    return v


section("offsite", "Off-site copies", "Each backup sealed again and sent to storage you choose, away from this server.")
_OFFSITE = dict(scope="install", private=False, screen=False)
define("offsite.kind", "offsite", "Off-site copies", "off", one_of(OFFSITE_KINDS, "Off-site copies"), kind="choice", **_OFFSITE)
define("offsite.endpoint", "offsite", "Off-site address", "", offsite_endpoint, kind="url", **_OFFSITE)
define("offsite.region", "offsite", "Off-site region", "", offsite_region, kind="text", **_OFFSITE)
define("offsite.bucket", "offsite", "Off-site bucket or folder", "", offsite_bucket, kind="text", **_OFFSITE)
define("offsite.prefix", "offsite", "Off-site folder within it", "sanguity", offsite_prefix, kind="text", **_OFFSITE)
define("offsite.addressing", "offsite", "Off-site bucket addressing", "path",
       one_of(OFFSITE_ADDRESSING, "Off-site bucket addressing"), kind="choice", **_OFFSITE)
define("offsite.user", "offsite", "Off-site user name", "", offsite_user, kind="text", **_OFFSITE)
define("offsite.send", "offsite", "Off-site copies sent", "every", one_of(OFFSITE_SEND, "Off-site copies sent"), kind="choice",
       **_OFFSITE)
define("offsite.keepDaily", "offsite", "Off-site daily copies kept", 7, whole(0, 90, "Off-site daily copies kept"),
       kind="number", **_OFFSITE)
define("offsite.keepWeekly", "offsite", "Off-site weekly copies kept", 4, whole(0, 104, "Off-site weekly copies kept"),
       kind="number", **_OFFSITE)
define("offsite.keepMonthly", "offsite", "Off-site monthly copies kept", 12, whole(0, 120, "Off-site monthly copies kept"),
       kind="number", **_OFFSITE)
define("offsite.deletes", "offsite", "Who deletes old off-site copies", "sanguity",
       one_of(OFFSITE_DELETES, "Who deletes old off-site copies"), kind="choice", **_OFFSITE)
define("offsite.lockDays", "offsite", "Days each off-site copy is locked", 0, whole(0, 365, "Days each off-site copy is locked"),
       kind="number", **_OFFSITE)
define("offsite.check", "offsite", "Off-site copies checked", "monthly", one_of(OFFSITE_CHECKS, "Off-site copies checked"),
       kind="choice", **_OFFSITE)
define("offsite.limitKbps", "offsite", "Off-site upload speed limit (KB/s)", 0,
       whole(0, 1000000, "Off-site upload speed limit (KB/s)"), kind="number", **_OFFSITE)
define("offsite.escrow", "offsite", "Off-site key kept under a recovery phrase", True,
       yes_no("Off-site key kept under a recovery phrase"), kind="toggle", **_OFFSITE)
CHOICES.update({"offsite.kind": OFFSITE_KINDS, "offsite.addressing": OFFSITE_ADDRESSING, "offsite.send": OFFSITE_SEND,
                "offsite.deletes": OFFSITE_DELETES, "offsite.check": OFFSITE_CHECKS})


# ---------------------------------------------------------------- storage
INSTALL_ROWS = "profile_id IS NULL AND user_id IS NULL"   # the install's own values: a restore keeps today's (#1005)


def _where(scope, pid, uid):
    if scope == "install":
        return INSTALL_ROWS, ()
    if scope == "profile":
        return "profile_id=? AND user_id IS NULL", (pid,)
    return "profile_id IS NULL AND user_id=?", (uid,)


def _owner(scope, pid, uid):
    return (pid if scope == "profile" else None), (uid if scope == "user" else None)


def _load(row):
    return json.loads(crypto.dec(row["sealed"]) if row["sealed"] is not None else row["value"])


def put(db, key, value, scope=None, pid=None, uid=None, by=None):
    """Store a value (checked and cleaned first; raises SettingError) at scope, by default the setting's own.
    Returns the cleaned value."""
    s = get_def(key)
    scope = scope or s.scope
    value = s.clean(value)
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    p, u = _owner(scope, pid, uid)
    db.execute("""INSERT INTO settings(key, profile_id, user_id, value, sealed, changed, changed_by) VALUES(?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(key, IFNULL(profile_id, 0), IFNULL(user_id, 0))
                  DO UPDATE SET value=excluded.value, sealed=excluded.sealed, changed=excluded.changed, changed_by=excluded.changed_by""",
               (key, p, u, None if s.private else text, crypto.enc(text) if s.private else None, dbm.now(), by))
    if scope == "install":
        _changed(db)
    if s.records and p is not None:
        from . import records as _records
        _records._bump(db, p)
    if key == "keyDocs" and p is not None and value:   # (#1401, lead ruling F18) a mark is the catalogue's since DOC-2:
        from . import doccat                           # one stored here (an old page, a settings import, a restore, the
        try:                                           # demo) moves at once; the move puts {} back, which moves nothing
            doccat.move_profile(db, p, value)
        except doccat.CatalogError as e:
            raise SettingError(str(e)) from None
        return {}
    return value


def clear(db, keys, scope, pid=None, uid=None):
    """Remove the values of keys at scope (back to what's under them). Returns the keys that had one."""
    where, args = _where(scope, pid, uid)
    gone = [r["key"] for r in db.execute(f"SELECT key FROM settings WHERE {where} AND key IN (SELECT value FROM json_each(?))",
                                         (*args, json.dumps(list(keys))))]
    db.execute(f"DELETE FROM settings WHERE {where} AND key IN (SELECT value FROM json_each(?))", (*args, json.dumps(gone)))
    if scope == "install" and gone:
        _changed(db)
    if pid is not None and any(SETTINGS[k].records for k in gone if k in SETTINGS):
        from . import records as _records
        _records._bump(db, pid)
    return gone


def _unread():
    """What a kept value that doesn't read back raises (SettingError is a ValueError). On a phone one that can't be decrypted too:
    with the wrong key it doesn't start, so that's one damaged value, never all of them."""
    return (ValueError, TypeError, crypto.KeyError_, RecursionError) if config.PHONE else (ValueError, TypeError)


def _value(s, r):
    """The value of setting s in row r, or what _unread() names. On a phone one of another kind than the setting's isn't one."""
    v = _load(r)
    if config.PHONE and s.key in LOST and not isinstance(v, type(s.default)):
        raise SettingError("not a value of this setting")
    return s.reread(v) if callable(s.reread) else s.clean(v) if s.reread else v


# (phone mode) the settings that change how results read, as they're said when one's value is damaged; any other is at its
# default unsaid. A profile's has its name with it
LOST = {"units": "the units", "dates.timeZone": "the time zone", "ranges.overrides": "your own ranges", "person.birthDate": "the birth date",
        "person.sex": "the sex used for ranges"}
LOST_SAID = ("A setting is damaged and can't be read: {}. It's at its default until it's set again, so results may read differently.",
             "Some settings are damaged and can't be read: {}. They're at their defaults until they're set again, so results may read differently.")


def lost_said(db, uid):
    """Which of LOST's are damaged for a phone's person uid and the profiles on it, in words, or ""."""
    from . import phone_damage
    out, names = [], {None: "", **{pid: name for pid, name, _ in phone_damage.people(db)[0]}}
    for r in db.execute(f"""SELECT key, value, sealed, profile_id FROM settings WHERE key IN ({','.join('?' * len(LOST))})
                            AND (user_id=? OR profile_id IS NOT NULL) ORDER BY profile_id, id""", (*LOST, uid)):
        if r["profile_id"] not in names:
            continue
        try:
            _value(SETTINGS[r["key"]], r)
        except _unread():
            name = names[r["profile_id"]]
            out.append(LOST[r["key"]] + (f" ({' '.join(name.split())})" if name else ""))
    return LOST_SAID[len(out) > 1].format(" and ".join(x for x in (", ".join(out[:-1]), out[-1]) if x)) if out else ""


def stored(db, scope, pid=None, uid=None):
    """{key: value} set at exactly this scope (keys no longer in the registry, or unreadable, left out)."""
    where, args = _where(scope, pid, uid)
    out, own = {}, []
    for r in db.execute(f"SELECT key, value, sealed FROM settings WHERE {where}", args):
        s = SETTINGS.get(r["key"])
        if s and scope == "install" and _own(s):   # (#1735) the install's own: as in force (_read_rows), never two readings
            own.append((r["key"], r["value"]))
        elif s and s.by_profile:   # (documents 5, #1402) opened by of_profile and its route alone, never for every read
            continue
        elif s:
            try:
                out[r["key"]] = _value(s, r)
            except _unread():   # SettingError is one: a value no longer accepted is left at its default
                continue
    return {**out, **_read_rows(own)[0]}


def read_install(db):
    """(#1735) ({key: value in force}, {keys whose saved row doesn't read back}) of the install's own saved settings, read
    from db now (never the values held for SAVED_SECONDS)."""
    out, failed = _read_rows(db.execute(f"SELECT key, value FROM settings WHERE {INSTALL_ROWS}").fetchall())
    return out, set(failed)


def unread_rows(db):
    """(#1735) The install settings whose saved row doesn't read back as it is (not JSON, or not passing its check)."""
    return read_install(db)[1]


def effective(db, pid, uid):
    """{key: (value, where it came from: "default" or a scope)} for every setting, as seen by user uid
    on profile pid."""
    out = {k: (s.default, "default") for k, s in SETTINGS.items()}
    for scope in SCOPES:
        for k, v in stored(db, scope, pid, uid).items():
            out[k] = (v, scope)
    for k, s in SETTINGS.items():
        if s.env:
            out[k] = in_force(k)
    return out


def whole_of(db, key, uid):
    """(documents 5, #1402) Account uid's whole value of a setting kept by profile, {profile uid: value}: its one
    row, opened; {} for none, or for a row that doesn't read back."""
    row = db.execute("SELECT value, sealed FROM settings WHERE key=? AND profile_id IS NULL AND user_id=?", (key, uid)).fetchone()
    try:
        got = _load(row) if row else {}
    except _unread():
        return {}
    return got if isinstance(got, dict) else {}


def of_profile(db, key, pid, uid):
    """The part of account uid's setting key (kept by profile) that is profile pid's, by the profile's uid (which no
    page is given); [] for none."""
    have = whole_of(db, key, uid) if uid is not None else {}
    if not have:
        return []
    p = db.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()
    part = have.get(p["uid"]) if p else None
    return part if isinstance(part, list) else []


# ---------------------------------------------------------------- the server's own settings, as config.setting reads them (#999)
# config.setting(NAME) asks here for the values saved in the app (config.saved), on every use: they are read from
# the database at most every SAVED_SECONDS, and at once after a change made in this process (put, clear). A change
# made by another (python -m server.manage config reset) applies within SAVED_SECONDS. Read over a connection of
# their own, read-only, so a process with no database (the watch receiver, which imports config) never makes one.

SAVED_SECONDS = 2
_saved = {"values": None, "at": 0.0, "db": None, "good": None,   # good: the values last read, for a read that fails
          "unreadable": None,   # (#1718) why the values in force are STRICTEST's, while they are
          "origins": None, "origins_unread": False}   # (#1748) the public addresses last read; whether none were and their row doesn't read back
_saved_lock = threading.RLock()   # (#1748's review) reentrant: origins_snapshot reads saved_values while holding it
# (#1046) a read that fails (busy past its timeout, the database briefly missing) keeps the values last read: it
# fails closed. With none read yet, Security's permissions and limits are at their strictest (only admins create
# profiles, the longest passwords, the fewest tries, the shortest fresh check and one-time password). Never the
# sign-ins' lengths or idle sign-out: those end no sign-in (ENDS_NONE), so a failed first read signs no one out. (#1718)
# And no outside connection at all: the blocked hosts and "No outside connections at all" an admin saved aren't known
# yet. (#1735) And each kind of outside connection off, so a saved "off" whose row doesn't read back stays off
STRICTEST = {"security.profiles": "admins", "security.passwordMin": "hi", "security.passwordMin2fa": "hi",
             "security.tempPasswordDays": "lo", "security.reauthMinutes": "lo", "security.triesHere": "lo",
             "security.triesAddress": "lo", "security.triesAccount": "lo", "outside.none": True,
             "outside.healthLinks": False, "outside.signIn": False, "outside.notifications": False,
             "outside.directory": False, "outside.offsite": False}
# (#1735) The sign-ins' lengths while what's saved isn't known (none read yet, or a row that doesn't read back): none
# ends a sign-in. Without a second factor, no shorter limit (the default, 12 hours, would end the older password-only
# sign-ins an admin's 0 kept); a sign-in's days and idle sign-out are at their defaults, already the longest and off.
# The Secure cookie is the exception, taken as it is: saved as Always behind a proxy that doesn't say HTTPS, its row
# unreadable (or not read yet) puts auto in force, and the sign-ins' cookies aren't found until it reads again. A bad
# row needs write access to the database, a failed first read clears itself, and taking both cookies' names would
# give up what __Host- protects.
ENDS_NONE = {"security.sessionHours": 0}
# (#1735) What the log says of a row that doesn't read back where it isn't just its default in force
UNREAD_SAID = {"activity.days": "the daily clean-up of old activity deletes nothing until it's saved again"}


def strictest():
    """{key: value}: STRICTEST, each number's bound as its check has it."""
    out = {}
    for k, v in STRICTEST.items():
        bound = getattr(SETTINGS[k].check, v, None) if v in ("lo", "hi") else v
        out[k] = bound() if callable(bound) else bound
    return out


def _read_saved(why=None):
    """The saved values, or None where they couldn't be read (a database there that can't be, now), its reason added to
    the list why (#1718: the error's type alone, never its text, which can name the database's path)."""
    why = [] if why is None else why
    keys = [k for k, s in SETTINGS.items() if _own(s)]   # (#1001: install_value's too)
    if not keys:
        return {}
    if not os.path.exists(config.DB_PATH):
        why.append("the database is missing")
        return None
    try:
        db = sqlite3.connect(f"file:{urllib.parse.quote(config.DB_PATH)}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as e:
        why.append(type(e).__name__)
        return None
    try:
        rows = db.execute("SELECT key, value FROM settings WHERE profile_id IS NULL AND user_id IS NULL AND key IN "
                          "(SELECT value FROM json_each(?))", (json.dumps(keys),)).fetchall()
    except sqlite3.Error as e:   # busy past the timeout, or not made yet (a database before schema version 18)
        why.append(type(e).__name__)
        return None
    finally:
        db.close()
    out, failed = _read_rows(rows)
    _origins_read(out, failed)
    for key, said in failed.items():
        if key not in _row_said:
            _row_said.add(key)
            print(f"[settings] The saved {key} can't be read back as it is: {said}. Save it again (on its "
                  f"page, or python -m server.manage config set {key} VALUE).", flush=True)
    _row_said.intersection_update(failed)   # read well again: said again should it fail again
    return out


_row_said = set()   # (#1718's review) the keys whose saved row was said not to read back, once each

ORIGINS = "host.publicOrigins"


def _origins_read(out, failed):
    """(#1748) The public addresses, as _read_saved reads them: a row that doesn't read back is never read as none set
    (which switches the Host check off, main._foreign_host): the addresses last read stay in force; with none read yet
    (or none set before), _saved["origins_unread"] says so, and only localhost, an IP address and this network's own
    names are answered until it's saved again. A row simply absent: none set, as before."""
    if ORIGINS not in failed:
        _saved["origins"], _saved["origins_unread"] = list(out.get(ORIGINS, SETTINGS[ORIGINS].default)), False
    elif _saved["origins"]:
        out[ORIGINS], _saved["origins_unread"] = list(_saved["origins"]), False
        failed[ORIGINS] = "the public addresses last read stay in force meanwhile"
    else:
        _saved["origins_unread"] = True
        failed[ORIGINS] = ("no public addresses were read before it, so until it's saved again only localhost, an IP "
                           "address and this network's own names are answered")


def _own(s):
    """Whether s is one of the install's own settings, read as the server has them in force (_read_saved, stored)."""
    return s.scope == "install" and not s.private


def _read_rows(rows):
    """[(key, text)] of the install's own saved rows -> ({key: value in force}, {key that doesn't read back: what the
    log says}): each through its check; one that doesn't pass (or isn't JSON) is left at its default, except
    (#1718's review) one that guards something, which never falls to its default: it fails closed (_read_back). Read
    so by the server (_read_saved) and by what shows or compares with it (stored, #1735): never two readings."""
    out, failed = {}, {}
    for key, value in rows:
        s = SETTINGS.get(key)
        if s is None or not _own(s):
            continue
        try:
            out[key] = s.clean(json.loads(value))
        except (ValueError, TypeError, RecursionError):
            failed[key] = UNREAD_SAID.get(key, "its default is in force meanwhile")   # (#1735) said too: not in force
            if key in STRICTEST or key == "outside.blocked":
                out[key], failed[key] = _read_back(key, value)
            elif key in ENDS_NONE:
                out[key], failed[key] = ENDS_NONE[key], "no shorter limit is in force meanwhile, so no sign-in is ended by it"
    if out.get("outside.blocked") is None and "outside.blocked" in failed:   # which hosts were blocked isn't known
        out["outside.blocked"], out["outside.none"] = [], True
    return out, failed


def _read_back(key, text):
    """(#1718's review) A saved row of a setting that guards something, which doesn't pass its check (or isn't JSON):
    (the value in force, what the log says, never a value). One of STRICTEST's: its strictest. Blocked hosts: the hosts
    that still pass, one by one; None where it isn't a list at all."""
    if key in STRICTEST:
        return strictest()[key], "its strictest value is in force meanwhile"
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raw = None
    if not isinstance(raw, list):   # (_read_saved turns "No outside connections at all" on: its strictest)
        return None, "it isn't a list of hosts, so No outside connections at all is on meanwhile"
    kept, gone = [], 0
    for h in raw:
        try:
            kept += [x for x in host_list([h]) if x not in kept]
        except (ValueError, TypeError, RecursionError):
            gone += 1
    return kept, (f"{gone} host{'' if gone == 1 else 's'} in it didn't pass and {'was' if gone == 1 else 'were'} "
                  f"dropped; the other {len(kept)} stay blocked")


def saved_values():
    """{key: value} of the plain install settings saved in the app: those a variable's setting stands for (config.saved),
    and the rest install_value reads (#1001)."""
    with _saved_lock:
        c = _saved
        if c["values"] is None or c["db"] != config.DB_PATH or time.monotonic() - c["at"] > SAVED_SECONDS:
            if c["db"] != config.DB_PATH:
                c["good"] = c["origins"] = None
                c["origins_unread"] = False
            why = []
            got = _read_saved(why)
            strict = None
            if got is None:   # (#1046) unreadable now: the last good values; none yet, the strictest (no database: none saved)
                if c["good"] is not None:
                    got = c["good"]
                elif os.path.exists(config.DB_PATH):
                    got, strict = {**strictest(), **ENDS_NONE}, (why or ["unknown"])[0]
                    c["origins_unread"] = True   # (#1748's review) the public addresses aren't known either
                else:
                    got = {}
            else:
                c["good"] = got
            if strict and not c["unreadable"]:   # (#1718) said once, as it starts; by the error's type alone
                print(f"[settings] The saved settings can't be read ({strict}): until they can, Security's limits are "
                      "at their strictest and no outside connections are made.", flush=True)
            c.update(values=got, at=time.monotonic(), db=config.DB_PATH, unreadable=strict)
        return c["values"]


def saved_unreadable():
    """(#1718) Why the saved settings in force are STRICTEST's (they can't be read and none were read before: no
    outside connection is made meanwhile), else None. As the latest read had it."""
    saved_values()
    return _saved["unreadable"]


def origins_snapshot():
    """(#1748's review) (config.saved(), origins_unread()) from one read of the saved settings: never a read between."""
    with _saved_lock:
        return config.saved(), _saved["origins_unread"]


def origins_unread():
    """(#1748) Whether the saved public addresses' row doesn't read back (or the saved settings can't be read at all) and
    none were read before it: names other than localhost, an IP address and this network's own are refused meanwhile.
    As the latest read had it."""
    saved_values()
    return _saved["origins_unread"]


def forget_saved():
    with _saved_lock:
        _saved["values"] = None


def _changed(db):
    """An install value changed: read again from now (a read meanwhile may still see the one before), and once it's
    committed."""
    forget_saved()
    dbm.after_commit(db, forget_saved)


config.saved = saved_values


def in_force(key):
    """(value, where it comes from) of an install setting that stands for a variable: "install" when saved here (and
    not left out: SANGUITY_SAVED_SETTINGS=off, #1006), else "default"."""
    src, value = config.lookup(SETTINGS[key].env)
    return (list(value) if isinstance(value, tuple) else value), src


def install_value(key):
    """(#1001) The value in force of an install setting, for the server's own use where no database is at hand (a sign-in's
    throttle): a variable's as config.setting has it; else the one saved in the app (read as config.setting reads
    them, and left out with SANGUITY_SAVED_SETTINGS=off), else the default."""
    s = SETTINGS[key]
    if s.env:
        return in_force(key)[0]
    have = {} if config.saved_ignored() else saved_values()
    return have.get(key, s.default)


security.throttle.limit = lambda kind: install_value(SIGN_IN_TRIES[kind]) if kind in SIGN_IN_TRIES else None


def nest(flat):
    """{"overview.keyLabs": [...]} -> {"overview": {"keyLabs": [...]}}"""
    out = {}
    for k, v in flat.items():
        *path, last = k.split(".")
        d = out
        for p in path:
            d = d.setdefault(p, {})
        d[last] = v
    return out


def install_values(db, prefix=""):
    """{key: value} of the install-wide settings (the install's value, else the default; a variable's, its value in
    force)."""
    have = stored(db, "install")
    return {k: in_force(k)[0] if s.env else have.get(k, s.default)
            for k, s in SETTINGS.items() if s.scope == "install" and k.startswith(prefix)}


# (#998) the install's settings a member's page reads, given to everyone signed in: the sync defaults, which each
# connection's own rules start from. The rest of the install's (the public addresses, the upload address, sign-in's
# limits, the provider directory's, the activity kept) are an admin's alone: a member's page is told how long a
# sign-in lasts by /api/me's session.
MEMBER_SECTIONS = {"sync"}


def shown_to(key, is_admin):
    """Whether a setting's value is given to this person (the merged object, the Settings screen's sections)."""
    d = SETTINGS[key]
    return is_admin or d.scope != "install" or d.section in MEMBER_SECTIONS


def merged(db, pid, uid, is_admin=True, role="viewer"):
    """What GET /api/profiles/{pid}/settings returns: the object settings.json used to be, every key filled in (for
    someone who isn't an admin, the install's only where shown_to; for a viewer, which is the role when none is given,
    not what's read by editors only; a setting kept by profile, documents.views, as this profile's part)."""
    flat = {k: v for k, (v, _) in effective(db, pid, uid).items() if shown_to(k, is_admin)
            and not (role == "viewer" and SETTINGS[k].readers == "editor")}
    for k, d in SETTINGS.items():
        if d.by_profile:   # (documents 5, #1402) this account's on this profile alone: no other profile's, no uid, leaves
            flat[k] = of_profile(db, k, pid, uid)
    return carried(db, pid, nest(flat))


def _lab_lists(cfg):
    """The lists of lab names in merged settings (key labs, Labs' first labs, each saved view's), as (holder, key)."""
    out = [(cfg.get("overview") or {}, "keyLabs"), (cfg.get("trends") or {}, "defaultLabs")]
    views = (cfg.get("trends") or {}).get("views")
    out += [(v, "labs") for v in views if isinstance(v, dict)] if isinstance(views, list) else []
    return [(h, k) for h, k in out if isinstance(h, dict) and isinstance(h.get(k), list)]


CARRIED = ("labNicknames", "overview.keyLabs", "trends.defaultLabs", "trends.views", "ranges.overrides")   # (#1695)


def _overrides(cfg):
    rows = (cfg.get("ranges") or {}).get("overrides") if isinstance(cfg.get("ranges"), dict) else None
    return rows if isinstance(rows, list) else []


def _joined_for(db, pid, cfg):
    """(#1695) labmap.joined_names for profile pid ({"ALT (SGPT)": "ALT"}, most results first), where cfg (nested
    settings, whole or in part) names a spelling lab-aliases.json learned; else {}, the records not read."""
    from .importers import common
    learned = common.learned_alias()
    nick = cfg.get("labNicknames") if isinstance(cfg.get("labNicknames"), dict) else {}
    names = [*nick, *(x for h, k in _lab_lists(cfg) for x in h[k]), *(r.get("lab") for r in _overrides(cfg) if isinstance(r, dict))]
    if pid is None or not any(isinstance(n, str) and " ".join(n.split()).lower() in learned for n in names):
        return {}
    from . import labmap
    return labmap.joined_names(db, pid)


def _carry(cfg, joined):
    """cfg (a copy, changed in place) with what's saved under each name of joined applied to its lab where the lab has
    none of its own: of two names charted as one lab, the one with the more results (joined's order) only, once."""
    from . import ranges
    nick = cfg.get("labNicknames") if isinstance(cfg.get("labNicknames"), dict) else {}
    for old, new in joined.items():
        if old in nick and new not in nick:
            nick[new] = nick[old]
    for h, k in _lab_lists(cfg):
        out = []
        for x in h[k]:
            new = joined.get(x) if isinstance(x, str) else None
            if new is None:
                out.append(x)
            elif new not in h[k] and new not in out:
                out.append(new)
        h[k] = out
    rows = _overrides(cfg)
    have = {ranges.norm_name(r.get("lab")) for r in rows if isinstance(r, dict)}
    for old, new in joined.items():
        if ranges.norm_name(new) in have:
            continue
        mine = [{**r, "lab": new} for r in rows if isinstance(r, dict) and ranges.norm_name(r.get("lab")) == ranges.norm_name(old)]
        if mine:
            rows.extend(mine)
            have.add(ranges.norm_name(new))
    return cfg


def carried(db, pid, cfg):
    """(#1695) Merged settings with those saved under a name profile pid's labs are charted under no more, as a
    spelling lab-aliases.json learned since ("ALT (SGPT)", charted as ALT: labmap.joined_names), applied to the lab
    where it has none of its own (its own wins): a name (labNicknames), a range for results without one (its rows
    copied to it, where it has no row), and its place in the key labs, Labs' first labs and each saved view (taken by
    it, or left out where the lab is listed itself); of two such names of one lab, the one with the more results. So
    nothing set under the old name disappears. Worked out as they're read; saved as the lab's own only once it's
    changed (settled). The profile's records are read only where a setting names a learned spelling."""
    joined = _joined_for(db, pid, cfg)
    return _carry(copy.deepcopy(cfg), joined) if joined else cfg   # (a copy: its values are the defaults and what's stored)


def carried_one(db, pid, key, value):
    """(#1695) The value of setting key as merged() gives it (carried), for a change sent with the value it read."""
    if key not in CARRIED or pid is None:
        return value
    return _dig(carried(db, pid, nest({key: value})), key)[0]


def settled(db, pid, key, value, as_read):
    """(#1695) The value to save for setting key of profile pid, changed from a page: as the lab's own, without the
    entries under the names now charted as it (so one cleared or renamed stays so, never carried back). as_read: made
    from the value merged() gave (carried already); else from the value as stored (the Settings screen's), carried
    first, so what it showed is kept."""
    if key not in CARRIED or pid is None:
        return value
    cfg = nest({key: copy.deepcopy(value)})
    joined = _joined_for(db, pid, cfg)
    if not joined:
        return value
    if not as_read:
        _carry(cfg, joined)
    from . import ranges
    nick = cfg.get("labNicknames") if isinstance(cfg.get("labNicknames"), dict) else {}
    for old in joined:
        nick.pop(old, None)
    for h, k in _lab_lists(cfg):
        h[k] = [x for x in h[k] if not (isinstance(x, str) and x in joined)]
    rows, olds = _overrides(cfg), {ranges.norm_name(o) for o in joined}
    rows[:] = [r for r in rows if not (isinstance(r, dict) and ranges.norm_name(r.get("lab")) in olds)]
    return _dig(cfg, key)[0]


def may_change(scope, role, is_admin):
    """Whether someone with role on the profile (and the admin flag) may change a setting of this scope."""
    return {"profile": role in ("owner", "editor"), "user": role is not None, "install": bool(is_admin)}[scope]


# ---------------------------------------------------------------- settings.json files (migration, setup build, exports)

def _dig(obj, key):
    for p in key.split("."):
        if not isinstance(obj, dict) or p not in obj:
            return None, False
        obj = obj[p]
    return obj, True


FORMAT = "sanguity-settings/3"   # "_format" in an export's settings.json: its name maps are whole, not additions
# (#1333) /2's are whole too, from before labs had Sanguity's names: a lab one left out of its labNicknames, of those the
# default named then (OLD_LAB_NAMES), showed as the records name it, as it does after keep_record_names' fill
WHOLE = ("sanguity-settings/2", FORMAT)


def from_file(obj, scope="profile", where="", left=None):
    """The values a settings.json (the shape of settings.example.json) holds for settings of this scope, cleaned.
    In a file written by hand (or before #35) a name map adds to the default names, as it did when the page read
    the file; in an export's (to_file, marked with _format) it is the whole map, and one from before #1332's names
    (sanguity-settings/2) keeps the labs it took a default name off as the records name them (#1333). A value the
    registry refuses is left out, with a line in the log; or with left (a list), its key goes in that instead, whatever
    its check makes of it (a phone's, of a file anyone could have written: phone_move.py)."""
    out, refused = {}, SettingError if left is None else (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError)
    if not isinstance(obj, dict):
        print(f"{where or 'settings.json'} isn't a JSON object; its settings are left out.", flush=True)
        return out
    whole = obj.get("_format") in WHOLE
    old_names = {now: was for was, now in LEGACY.items()}   # #194: a file from before says ranges.birthDate, ranges.sex
    for k, s in SETTINGS.items():
        if s.scope != scope:
            continue
        v, there = _dig(obj, k)
        if not there and k in old_names:
            v, there = _dig(obj, old_names[k])
        if not there:
            continue
        if s.merge and not whole and isinstance(v, dict):
            v = {**s.default, **v}
        elif k == "labNicknames" and obj.get("_format") == WHOLE[0] and isinstance(v, dict):
            v = record_names_kept(v)   # (#1333) as keep_record_names fills a stored one
        try:
            out[k] = s.reread(v) if callable(s.reread) else s.clean(v)   # (visitWorkouts) only the rules refused left out
            if left is not None and callable(s.reread) and not (isinstance(v, list) and len(out[k]) == len(v)):
                left.append(k)
        except refused:
            if left is not None:
                left.append(k)
                continue
            print(f"{where or 'settings.json'}: {k} left at its default: not a value it takes", flush=True)   # (#1065: not
            # the refusal's words, which can quote the value)
    return out


def read_file(path):
    return nesting.loads(crypto.read_file(path), os.path.basename(path))


def to_file(db, pid, reader=None):
    """A profile's own values, nested like settings.json, for "Export everything" (only _format when it has none). reader: the
    account making it, whose units, where any were chosen, go beside them as "_display", which from_file passes over: the
    phone app takes them (phone_move.py)."""
    seen = stored(db, "user", uid=reader).get("units") if reader is not None else None
    return {"_format": FORMAT, **({"_display": {"units": seen}} if seen and seen != SETTINGS["units"].default else {}), **nest(stored(db, "profile", pid))}


def replace_profile(db, pid, values, by=None):
    """Make the profile's own values exactly these (an export loaded back in): the rest go back to the defaults."""
    clear(db, [k for k, s in SETTINGS.items() if s.scope == "profile"], "profile", pid)
    for k, v in values.items():
        put(db, k, v, "profile", pid, by=by)


def fill_profile(db, pid, values):
    """Set the values the profile doesn't have one for yet. Returns the keys set."""
    have = stored(db, "profile", pid)
    new = [k for k in values if k not in have]
    for k in new:
        put(db, k, values[k], "profile", pid)
    return new


MIGRATED = "settings-before-v18.json"   # the file as versions before #934 kept it once it was loaded


def migrate_files(db, profile_dir):
    """At start-up: load each profile's settings.json, from before schema version 18, into the table (only what isn't
    set, so a start that stopped half way does no harm), then delete the file (#934: kept, it outlived the settings
    and every import undone since; versions before kept it as settings-before-v18.json, deleted here too).
    profile_dir(pid) is the profile's folder. Returns the number of profiles whose file was loaded."""
    from . import repairs
    n, left = 0, []
    for r in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        pid = r["id"]
        with contextlib.suppress(FileNotFoundError):   # loaded by an older version, which kept it
            os.remove(os.path.join(profile_dir(pid), MIGRATED))
        path = os.path.join(profile_dir(pid), "settings.json")
        if not os.path.isfile(path):
            continue
        try:
            obj = read_file(path)
        except Exception as e:   # left where it is, for someone to look at; the app still starts
            print(f"Couldn't move profile {pid}'s settings.json into the database ({type(e).__name__}); "
                  f"{path} is left as it was.", flush=True)
            left.append(f"profile {pid}")
            continue
        with dbm.transaction(db):
            fill_profile(db, pid, from_file(obj, where=f"profile {pid}'s settings.json"))
            db.execute("UPDATE profiles SET settings_seeded=1 WHERE id=?", (pid,))
        os.remove(path)
        n += 1
    repairs.tried(db, "settings.files", left)
    return n


def repair_state(db):
    """migrate_files' (repairs.py)."""
    from . import profiles, repairs
    return repairs.state(db, {"settings.files": lambda: any(
        os.path.isfile(os.path.join(profiles.profile_dir(r[0]), "settings.json"))
        for r in db.execute("SELECT id FROM profiles"))})


def from_build(db, pid, path):
    """The setup build was just loaded into linked profile pid (inside import_dataset's transaction). The first time,
    its settings.json (if any) fills the profile's unset settings; later, it changes nothing, but a settings.json that
    differs from the profile's settings is reported, so a rebuild never overrides the app's settings silently: of a
    hand-written file's name map, only the names it gives (_same_names, #1332)."""
    seeded = db.execute("SELECT settings_seeded FROM profiles WHERE id=?", (pid,)).fetchone()["settings_seeded"]
    obj = values = None
    if os.path.isfile(path):
        try:
            obj = read_file(path)
            values = from_file(obj, where="the setup build's settings.json")
        except (ValueError, OSError) as e:
            print(f"The setup build's settings.json can't be read ({type(e).__name__}); settings unchanged.", flush=True)
    if not seeded:
        if values:
            fill_profile(db, pid, values)
        db.execute("UPDATE profiles SET settings_seeded=1 WHERE id=?", (pid,))
        return
    if values is not None:
        have = {k: v for k, (v, _) in effective(db, pid, None).items() if SETTINGS[k].scope == "profile"}
        differ = sorted(k for k, v in values.items() if have.get(k) != v and not _same_names(obj, k, have.get(k), v))
        if differ:
            print(f"The setup build's settings.json differs from profile {pid}'s settings ({', '.join(differ)}) and "
                  "wasn't applied: settings are changed in the app now (Settings page). Remove settings.json from the "
                  "setup, or change them there.", flush=True)


def _same_names(obj, k, have, values):
    """(#1332) Whether a name map of a hand-written settings.json (one with no export's _format, whose map adds to the
    default) says what the profile has for each name it gives itself: the default's other names are the default's, not
    the file's, so a default changed since the profile was seeded from it ("Total Bilirubin": "Bilirubin, total" before
    #1332), or one the user changed in the app, is no difference between the file and the profile."""
    s = SETTINGS[k]
    if not s.merge or not isinstance(obj, dict) or obj.get("_format") in WHOLE or not isinstance(have, dict):
        return False
    raw, there = _dig(obj, k)
    try:
        own = s.clean(raw) if there and isinstance(raw, dict) else None
    except SettingError:
        return False
    return own is not None and all(have.get(n) == values.get(n) for n in own)


# ---------------------------------------------------------------- one name at a time (#38)

def rename(db, key, name, to, pid=None, uid=None, by=None):
    """Change one entry of a name map ("names" kind: labNicknames, sources) where the name is shown: name is shown as
    to from now on, or as itself again when to is empty or the same. The rest of the map is kept as it is (whoever
    changed another name meanwhile keeps theirs). Call inside a transaction. Returns the map stored.
    (#1333) A lab Sanguity has a name for (common.sanguity_name) has three: to empty takes the entry away, and the lab
    shows by Sanguity's name where nothing else it charts or is named reads as it (common.lab_names' guard); to the name
    in the records keeps {name: name}, so it shows as the records name it, the guard or not (with no Sanguity name, the
    entry goes, as before); any other to, Sanguity's name included, is stored as it is: only the page knows whether the
    guard lets Sanguity's name be shown, so it sends an empty to for "Use Sanguity's name" (rename.js), and a name typed
    where it wouldn't be is kept as the user's. A result source's tag, as before."""
    s = get_def(key)
    if s.kind != "names":
        raise SettingError(f"{s.label} isn't a list of names.")
    name = _text(name, "The name")
    to = " ".join(to.split()) if isinstance(to, str) else ""
    have = dict(effective(db, pid, uid)[key][0])
    have = dict(settled(db, pid, key, have, False))   # (#1695) a name carried over to its lab: the lab's own from now on
    if to and to != name:
        have[name] = to
    elif to and key == "labNicknames" and _common.sanguity_name(name):
        have[name] = name
    else:
        have.pop(name, None)
    return put(db, key, have, pid=pid, uid=uid, by=by)


# ---------------------------------------------------------------- the name in the records, kept (#1333)
# Before #1332 a lab no name map listed showed as the records name it, and labNicknames' default named six (OLD_LAB_NAMES)
# that a profile could take off (its stored map, the whole map, without them). Now a lab not listed shows by Sanguity's
# name: those six would come back as "Platelets" and the rest, against what their owner chose. So once, at start-up,
# each stored labNicknames map lacking one gets {name: name} for it (the name in the records, kept as a name of the
# user's); an export's settings.json from before (sanguity-settings/2) the same, as it's loaded (from_file).

OLD_LAB_NAMES = ("Automated Abs Neutrophil Cnt", "Lymphocytes Absolute", "Platelet Count", "Potassium, Blood",
                 "Sodium, Blood", "Total Bilirubin")   # labNicknames' default's names before #1332
NAMES_KEPT = "labNicknames.kept"   # meta: keep_record_names has run
NAMES_REPAIR = "settings.lab_names"   # (repairs.py's name)


def record_names_kept(names):
    """A labNicknames map from before #1332, each of OLD_LAB_NAMES it lacks kept as the name in the records."""
    return {**names, **{n: n for n in OLD_LAB_NAMES if n not in names}}


def keep_record_names(db):
    """(#1333) Once, at start-up (after the key is checked: the maps are sealed): every stored labNicknames map (a
    profile's, or any other scope's) lacking one of OLD_LAB_NAMES gets {name: name} for it. A map it can't read, or that
    would then hold more names than it takes, is left as it is (said in the log, without the names). Returns the number
    of maps changed. The app's start runs it, and so does every python -m server.manage command that checks the key,
    before it does anything else: a map stored before it runs (an export's, sanguity-settings/3, by manage import before
    the app's first start on this version) is already in today's terms, and must not be filled."""
    from . import repairs
    if dbm.meta_get(db, NAMES_KEPT):
        repairs.tried(db, NAMES_REPAIR)
        return 0
    s, n, left = SETTINGS["labNicknames"], 0, []
    with dbm.transaction(db):
        for r in db.execute("SELECT id, key, profile_id, user_id, value, sealed FROM settings WHERE key=?", (s.key,)).fetchall():
            scope = "profile" if r["profile_id"] is not None else "user" if r["user_id"] is not None else "install"
            try:
                have = _load(r)
                if not isinstance(have, dict) or record_names_kept(have) == have:
                    continue
                put(db, s.key, record_names_kept(have), scope, r["profile_id"], r["user_id"])
                n += 1
            except (ValueError, TypeError, crypto.KeyError_) as e:   # SettingError is one; KeyError_: a sealed row that fails its check
                left.append(f"setting {r['id']}")
                print(f"Lab names at scope {scope} ({r['profile_id'] or r['user_id'] or 'the install'}) left as they are: "
                      f"{type(e).__name__}", flush=True)
        dbm.meta_set(db, NAMES_KEPT, "1")
    repairs.tried(db, NAMES_REPAIR, left)
    return n


def kept_record_names_said(kept):
    """What the log says when keep_record_names changed kept maps."""
    return (f"Kept the name in the records for the labs whose default name had been taken off, in {kept} list(s) of lab "
            "names, now that a lab no one renamed shows by Sanguity's name for it.")
