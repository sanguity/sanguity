"""Where two recordings (README.md beside this file) differ. Exit 0: the same; 1: different; 2: can't compare.

    python3 -I -B compare.py A B [--case GLOB] [--layer NAME] [--all]

A is the reference: "missing" is in A only, "extra" in B only. "Same" means both hold every case and layer that either
made.json names, and every file's value is equal, in order, once one side's random values (case.json, "random") are
renamed one for one into the other's, across a whole case. A case that failed on either side is never the same: exit 2, whatever else differs. What
the server logged ("logged") differs like anything else where both made.json name the same code; where they name
different code it is only counted.

A recording is private when either made.json says so, or can't be read to say: then only counts per layer and kind come
out, and nothing of an error but its type."""
import argparse, collections, fnmatch, math, os, re, sys
from json.encoder import encode_basestring_ascii

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I leaves the script's own folder out
import canon

# left and right: the value as written, on one line; None where that side has none
Diff = collections.namedtuple("Diff", "case layer path kind left right")

# the layers in the order random values are matched up; a private comparison names no other (it's a file's name)
LAYERS = ("case", "read", "review", "matching", "choices", "rows", "raw", "assembled", "steps", "page", "summary",
          "export", "fhir", "plans", "reminders", "folder", "keys", "prep", "share", "home", "body", "texts", "charts",
          "search")
LABELS = ("a checkout", "0.4.2-dev")   # what --excuse-label leaves out the difference between
LAST_DIGITS = 4  # (units in the last place) how far apart two C libraries' erfc may be for --excuse-growth
SHOWN = 5        # lines per layer of a case, without --all
WIDTH = 80       # of a value in a line
_HEX = re.compile(r"[0-9a-f]+")
BITS = 4_000_000_000   # (500 MB) the most the search for a common run keeps: two lengths multiplied


class CantCompare(Exception):
    """Why, in fixed words and an exception's type; where, apart, since a case or layer name can be private."""

    def __init__(self, reason, cause=None, side=None, case=None, layer=None):
        super().__init__(reason if cause is None else f"{reason} ({type(cause).__name__})")
        self.where = [f"{name} {_name(value)}" for name, value in
                      (("side", side), ("case", case), ("layer", layer)) if value is not None]


# ---------------------------------------------------------------- reading

def _load(path, side, case=None, layer=None):
    try:
        if not os.path.isfile(path):
            raise FileNotFoundError
        with open(path, "rb") as f:
            text = f.read().decode("ascii")
        value = canon.loads(text)
        # so that equal values are equal text, and a writer that strays from the form is heard of
        if (whole := canon.dumps(value)) != text and canon.tight(whole) != text:   # (the acts' files)
            raise ValueError
        _marks_as_written(value)
    except Exception as e:
        raise CantCompare("a file can't be read as the canonical form", e, side, case, layer) from None
    return value


def _marks_as_written(v):
    """canon.dumps passes what it read back through as it is, so a set's order is checked here, and that a refusal is a
    type and words: no set is matched inside one."""
    if _mark(v) == "~set":
        items = v[0][1]
        if type(items) is not list:
            raise ValueError
        texts = [canon.dumps(x)[:-1] for x in items]
        if texts != sorted(texts):
            raise ValueError
    elif _mark(v) == "~refused":
        words = v[0][1]
        if type(words) is not list or len(words) != 2 or not all(type(x) is str for x in words):
            raise ValueError
    for x in (x for _, x in v) if type(v) is canon.Obj else v if type(v) is list else ():
        _marks_as_written(x)


def _values_of(obj, key):
    return [v for k, v in obj if k == key]


def _made_json(root, side):
    made = _load(os.path.join(root, "made.json"), side, layer="made")
    if type(made) is not canon.Obj:
        raise CantCompare("a made.json that is no object", side=side)
    return made


def _made(root, side):
    """{case: its layers}: what this recording is meant to hold."""
    made = _made_json(root, side)
    if _values_of(made, "format") != [canon.Num(str(canon.FORMAT))]:
        raise CantCompare(f"not a recording of format {canon.FORMAT}", side=side)
    done = _values_of(made, "done")
    if len(done) != 1 or done[0] is not True:
        raise CantCompare("a recording that was never finished", side=side)
    cases = _values_of(made, "cases")
    if (len(cases) != 1 or type(cases[0]) is not canon.Obj or not cases[0] or len(dict(cases[0])) != len(cases[0])
            or not all(type(layers) is list and layers and all(type(x) is str for x in layers)
                       for _, layers in cases[0])):
        raise CantCompare("a made.json without its cases and their layers", side=side)
    # every case but the keys' also has its case.json
    return {case: set(layers) | ({"case"} if case != "keys" else set()) for case, layers in cases[0]}


def is_private(a, b):
    """Unless both made.json say otherwise, or leave it out."""
    try:
        return any(v is not False for root, side in ((a, "A"), (b, "B"))
                   for v in _values_of(_made_json(root, side), "private"))
    except Exception:
        return True


def _scan(root, side):
    """{case: {layer: path}}. Anything that isn't part of a recording stops it, so that nothing is passed over."""
    def stop(error):
        raise error
    cases = {}
    try:
        for folder, folders, files in os.walk(root, onerror=stop):
            if any(os.path.islink(os.path.join(folder, n)) for n in folders + files):
                raise CantCompare("a link in a recording", side=side)
            case = os.path.relpath(folder, root).replace(os.sep, "/")
            if case == ".":
                if files != ["made.json"]:
                    raise CantCompare("a file that isn't part of a recording", side=side)
            elif files or not folders:   # an empty folder is a case that was never written
                if not all(f.endswith(".json") for f in files):
                    raise CantCompare("a file that isn't part of a recording", side=side)
                cases[case] = {f[:-5]: os.path.join(folder, f) for f in files}
    except OSError as e:
        raise CantCompare("a folder can't be read", e, side) from None
    return cases


def _read(root, side):
    """(what it is meant to hold, what it holds). What it holds and doesn't name, nobody meant to be compared."""
    named, held = _made(root, side), _scan(root, side)
    for case, layers in held.items():
        if case not in named or not layers.keys() <= named[case]:
            raise CantCompare("a case or layer that made.json doesn't name", side=side, case=case)
    return named, held


# ---------------------------------------------------------------- comparing

def _mark(v):
    if type(v) is canon.Obj and len(v) == 1 and v[0][0].startswith("~") and not v[0][0].startswith("~~"):
        return v[0][0]
    return None


def _type(v):
    if v is None:
        return "null"
    if type(v) is canon.Num or _mark(v) in ("~float", "~decimal"):
        return "number"
    return _mark(v) or type(v).__name__


class _Case:
    """One case's comparison: which of A's random values stands for which of B's, as far as it is known."""

    def __init__(self, a, b):
        self.sides = (canon.Randoms(a), canon.Randoms(b))
        self.known, self.taken = {}, {}
        self.sets = []   # (a, b, path, out) still to walk

    def same_text(self, a, b):
        p, q = self.sides[0].split(a), self.sides[1].split(b)
        if p[::2] != q[::2]:
            return False
        new, used = {}, set()
        for v, w in zip(p[1::2], q[1::2]):
            stands_for = self.known.get(v, new.get(v))
            if stands_for is None:
                # one for another of its own shape: as long, and hex for hex
                if len(v) != len(w) or bool(_HEX.fullmatch(v)) != bool(_HEX.fullmatch(w)):
                    return False
                if w in self.taken or w in used:
                    return False
                new[v] = w
                used.add(w)
            elif stands_for != w:
                return False
        for v, w in new.items():
            self.known[v], self.taken[w] = w, v
        return True

    # what two items are lined up by: the value with each random value as what it stands for, or as some random value

    def text_token(self, text, side):
        parts = self.sides[side].split(text)
        for i in range(1, len(parts), 2):
            w = self.known.get(parts[i]) if side == 0 else parts[i] if parts[i] in self.taken else None
            parts[i] = ("random", len(parts[i]), w)
        return tuple(parts)

    def token(self, v, side):
        if type(v) is str:
            return ("text", self.text_token(v, side))
        if type(v) is canon.Num:
            return ("number", v.text)
        if _mark(v) == "~set":   # as written, its order hangs on the random values themselves
            return ("set", tuple(sorted((self.token(x, side) for x in v[0][1]), key=repr)))
        if type(v) is canon.Obj:
            return ("object", tuple((self.text_token(k, side), self.token(x, side)) for k, x in v))
        if type(v) is list:
            return ("array", tuple(self.token(x, side) for x in v))
        return ("constant", v)

    def identity(self, text, side):
        """A key or id to pair by, or None for one that holds a random value not yet matched."""
        token = self.text_token(text, side)
        return None if any(part[0] == "random" and part[2] is None for part in token[1::2]) else token

    def record_identity(self, item, side):
        if type(item) is canon.Obj:
            for field in ("key", "id"):
                for v in _values_of(item, field)[:1]:
                    if type(v) is canon.Num:
                        return (field, v.text)
                    if type(v) is str and self.identity(v, side) is not None:
                        return (field, self.identity(v, side))
        return None

    def walk(self, a, b, path, out):
        """Adds (path, kind, left, right) to out."""
        kind_a, kind_b = _type(a), _type(b)

        def differs(kind):
            out.append((path, kind, _line(a), _line(b)))
        if "~refused" in (kind_a, kind_b):
            inside = []
            if kind_a == kind_b:
                self.walk(a[0][1], b[0][1], path, inside)   # its type and words (_load saw to it)
            if kind_a != kind_b or inside:
                differs("refusal")
        elif kind_a != kind_b:
            differs("type")
        elif kind_a == "str":
            if not self.same_text(a, b):
                differs("value")
        elif kind_a == "list":
            self.items(a, b, path, out)
        elif kind_a == "Obj":
            self.pairs(a, b, path, out)
        elif kind_a == "~set":
            self.sets.append((a[0][1], b[0][1], path, out))   # walk_sets, once all that links them has been walked
        elif kind_a in ("~check", "~notread"):
            self.walk(a[0][1], b[0][1], path, out)
        elif a != b:
            differs("number" if kind_a == "number" else "value")

    def walk_sets(self):
        for a, b, path, out in self.sets:   # (a set inside one is added as it goes)
            self.items(a, b, path, out, ordered=False)
        self.sets.clear()

    def date(self, item, side):
        if type(item) is canon.Obj:
            for v in _values_of(item, "date")[:1]:
                return self.token(v, side)
        return None

    def items(self, a, b, path, out, ordered=True):
        records = (self.record_identity if ordered else lambda item, side: None)
        pairs = _align([self.token(x, 0) for x in a], [self.token(x, 1) for x in b],
                       [records(x, 0) for x in a], [records(x, 1) for x in b],
                       *([self.date(x, n) if ordered else None for x in side] for n, side in enumerate((a, b))))
        if ordered:
            _order(pairs, path, out, lambda i: _record_name(a[i]))
        for i, item in enumerate(a):
            here = f"{path}[{i}{_record_name(item)}]"
            if i in pairs:
                self.walk(item, b[pairs[i]], here, out)
            else:
                out.append((here, "missing", _line(item), None))
        for j in sorted(set(range(len(b))) - set(pairs.values())):
            out.append((f"{path}[{j}{_record_name(b[j])}]", "extra", None, _line(b[j])))

    def pairs(self, a, b, path, out):
        def under(key):
            return f"{path}.{_name(key)}" if path else _name(key)
        pairs = _align([(self.text_token(k, 0), self.token(v, 0)) for k, v in a],
                       [(self.text_token(k, 1), self.token(v, 1)) for k, v in b],
                       [self.identity(k, 0) for k, v in a], [self.identity(k, 1) for k, v in b],
                       [None] * len(a), [None] * len(b))
        _order(pairs, path, out, lambda i: f" {_line(a[i][0])[:WIDTH]}")
        paired = set()
        for i, (key, value) in enumerate(a):
            j = pairs.get(i)
            if j is not None and self.same_text(key, b[j][0]):
                paired.add(j)
                self.walk(value, b[j][1], under(key), out)
            else:
                out.append((under(key), "missing", _line(value), None))
        for j, (key, value) in enumerate(b):
            if j not in paired:
                out.append((under(key), "extra", None, _line(value)))


def _align(a, b, ids_a, ids_b, dates_a, dates_b):
    """{index in a: index in b} from each item's token, identity and date (None: it has none). Items with an identity
    pair by it: equal ones first, then of the same date, then any. The others pair when equal, then by date, then by
    position between those. So one taken out is one missing, also beside a change to all the rest."""
    numbers = {}
    a, b = ([numbers.setdefault(token, len(numbers)) for token in side] for side in (a, b))   # hashed once
    named = [[i for i, name in enumerate(ids) if name is not None] for ids in (ids_a, ids_b)]
    rest = [[i for i, name in enumerate(ids) if name is None] for ids in (ids_a, ids_b)]

    def dated(ids, dates):
        return [None if date is None else (name, date) for name, date in zip(ids, dates)]
    pairs = _pair(*named, [(list(zip(ids_a, a)), list(zip(ids_b, b))), (dated(ids_a, dates_a), dated(ids_b, dates_b)),
                           (ids_a, ids_b)])[0]
    others, anchors = _pair(*rest, [(a, b), (dates_a, dates_b)])
    for left, right in _gaps(*rest, anchors, others):
        others.update(zip(left, right))
    return {**pairs, **others}


def _pair(left, right, passes):
    """(pairs, anchors) of the items `left` of a with `right` of b, by each pass's (keys of a, keys of b) in turn. A pass
    pairs first what keeps its order between the anchors (those pairs become anchors), then what moved."""
    pairs, anchors = {}, {}
    for keys_a, keys_b in passes:
        for mine, theirs in _gaps(left, right, anchors, pairs):
            found = _common(mine, theirs, keys_a, keys_b)
            pairs.update(found)
            anchors.update(found)
        waiting = collections.defaultdict(collections.deque)
        used = set(pairs.values())
        for j in right:
            if j not in used and keys_b[j] is not None:
                waiting[keys_b[j]].append(j)
        for i in left:
            if i not in pairs and waiting.get(keys_a[i]):
                pairs[i] = waiting[keys_a[i]].popleft()
    return pairs, anchors


def _gaps(left, right, anchors, pairs):
    """([unpaired of left], [unpaired of right]) between one anchor and the next; the anchors are in order in both."""
    used = set(pairs.values())
    at = {j: n for n, j in enumerate(sorted(anchors.values()), 1)}
    gaps = [([], []) for _ in range(len(anchors) + 1)]
    n = 0
    for i in left:
        if i in anchors:
            n = at[anchors[i]]
        elif i not in pairs:
            gaps[n][0].append(i)
    n = 0
    for j in right:
        if j in at:
            n = at[j]
        elif j not in used:
            gaps[n][1].append(j)
    return gaps


def _common(left, right, keys_a, keys_b):
    """The longest run of pairs with equal keys that is in order on both sides (not difflib's, which can miss it and so
    make one thing taken out look like two moved). A row of bits for each item of `left`, a bit for each of `right`;
    past BITS of them, only the equal start and end are paired here."""
    theirs = {keys_b[j] for j in right} - {None}
    left = [i for i in left if keys_a[i] in theirs]
    mine = {keys_a[i] for i in left}
    right = [j for j in right if keys_b[j] in mine]
    pairs = {}
    start = 0
    while start < min(len(left), len(right)) and keys_a[left[start]] == keys_b[right[start]]:
        pairs[left[start]] = right[start]
        start += 1
    left, right = left[start:], right[start:]
    while left and right and keys_a[left[-1]] == keys_b[right[-1]]:
        pairs[left.pop()] = right.pop()
    if len(left) * len(right) > BITS:
        return pairs
    where = collections.defaultdict(int)
    for n, j in enumerate(right):
        where[keys_b[j]] |= 1 << n
    full = (1 << len(right)) - 1
    rows = [full]   # a 0 at bit n: the longest run grows with right[n]
    for i in left:
        both = rows[-1] & where.get(keys_a[i], 0)
        rows.append(((rows[-1] + both) | (rows[-1] - both)) & full)
    m, n = len(left), len(right)
    while m and n:
        bit = 1 << (n - 1)
        if rows[m] & bit:
            n -= 1
        elif not rows[m - 1] & bit:
            m -= 1
        else:
            m, n = m - 1, n - 1
            pairs[left[m]] = right[n]
    return pairs


def _order(pairs, path, out, name):
    """Adds the one order difference of a list or object: the first of a's that isn't where the others' order puts it,
    and the positions in a and b."""
    for i, j in zip(sorted(pairs), sorted(pairs.values())):
        if pairs[i] != j:
            out.append((path, "order", f"[{i}{name(i)}]", f"[{pairs[i]}]"))
            return


def _case_json(path, side, case):
    """case.json's value without the random values, and those."""
    value = _load(path, side, case, "case")
    random = _values_of(value, "random") if type(value) is canon.Obj else []
    if len(random) != 1 or type(random[0]) is not list or not all(type(v) is str for v in random[0]):
        raise CantCompare("a case.json without its list of random values", side=side, case=case, layer="case")
    return canon.Obj((k, v) for k, v in value if k != "random"), random[0]


def _code_differs(a, b):
    """Whether both made.json name their code, and not the same."""
    codes = [_values_of(_made_json(root, side), "code") for root, side in ((a, "A"), (b, "B"))]
    return all(len(c) == 1 and type(c[0]) is canon.Obj and c[0] for c in codes) and codes[0] != codes[1]


def _unpaired_summaries(values):
    """A large layer's two summaries (record.written) without their lists of random values, where their hashes of the
    whole text differ: the lists can't be paired by position then, and a wrong pairing would show as differences in
    every later layer."""
    if all(type(v) is canon.Obj and [k for k, _ in v] == ["summarised", "sha256", "random"] for v in values) \
            and values[0][1] != values[1][1]:
        return [canon.Obj(v[:2]) for v in values]
    return values


def _failed_cases(names, held):
    """{case: {what failed: None}} of the cases of `names` that say, on either side, that they failed: what such a case
    holds is not what the files make, so it is never the same."""
    failed = {}
    for name in names:
        for side, cases in zip("AB", held):
            path = cases.get(name, {}).get("case")
            value = _load(path, side, name, "case") if path else None
            for said in _values_of(value, "failed") if type(value) is canon.Obj else []:
                what = [k for k, _ in said] if type(said) is canon.Obj else ["?"]
                failed.setdefault(name, {}).update(dict.fromkeys(what))
    return failed


def _failure(failed):
    error = CantCompare(f"{len(failed)} case{'s' * (len(failed) != 1)} failed")
    error.where = [f"case {_name(name)}: {', '.join(map(_name, what))}" for name, what in failed.items()]
    return error


def differences(a, b, case=None, layer=None, uncounted=None, failed=None):
    """The Diffs of recording b against a, only the cases matching the glob `case` and the layer `layer`. CantCompare
    where they can't be compared, or nothing was. uncounted: a Counter, given "logged" for each case whose log
    differs between two different codes, which is no Diff. failed: a dict, given _failed_cases(), whose cases are then
    compared with the rest; a caller that gives none is stopped by them, so that no Diffs never means the same.

    A Diff holds names and values out of the recordings, and so can a CantCompare's `where`: of a private recording,
    ask counts() instead."""
    if os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b):
        raise CantCompare("one recording given twice")
    (named_a, in_a), (named_b, in_b) = _read(a, "A"), _read(b, "B")
    other_code = _code_differs(a, b)
    names = [name for name in sorted(named_a.keys() | named_b.keys())
             if case is None or fnmatch.fnmatchcase(name, case)]
    if said := _failed_cases(names, (in_a, in_b)):
        if failed is None:
            raise _failure(said)
        failed.update(said)
    compared = False
    for name in names:
        here = (in_a.get(name), in_b.get(name))
        if None in here:   # a side without the case's folder, even both
            compared = True
            yield Diff(name, "", "", "case", *("present" if layers is not None else None for layers in here))
            continue
        fed, random = [None, None], [[], []]
        for n, (side, layers) in enumerate(zip("AB", here)):
            if "case" in layers:
                fed[n], random[n] = _case_json(layers["case"], side, name)
        if other_code and None not in fed:
            if _values_of(fed[0], "logged") != _values_of(fed[1], "logged"):
                if uncounted is not None and layer in (None, "case"):
                    uncounted["logged"] += 1
            fed = [canon.Obj((k, v) for k, v in side if k != "logged") for side in fed]
        walker = _Case(*random)
        results = []   # (layer, chosen, (path, kind, left, right)s, or None where a side lacks the layer)
        # every layer is walked, chosen or not: a random value links what one holds to what another does
        for lay in sorted(named_a.get(name, set()) | named_b.get(name, set()),
                          key=lambda x: (LAYERS.index(x) if x in LAYERS else len(LAYERS), x)):
            chosen = layer is None or lay == layer
            compared = compared or chosen
            if lay not in here[0] or lay not in here[1]:
                results.append((lay, chosen, None))
                continue
            if lay == "case":
                values = fed
            else:
                values = _unpaired_summaries([_load(layers[lay], side, name, lay) for side, layers in zip("AB", here)])
            found = []
            walker.walk(*values, "", found)
            results.append((lay, chosen, found))
        walker.walk_sets()
        for lay, chosen, found in results:
            if not chosen:
                continue
            if found is None:
                yield Diff(name, lay, "", "layer", *("present" if lay in layers else None for layers in here))
                continue
            for path, kind, left, right in found:
                yield Diff(name, lay, path, kind, left, right)
    if not compared:
        raise CantCompare("nothing to compare: no case or layer matches")


def _count(found, private):
    """{(layer, kind): how many}; "-" for a whole case. Private: a layer not in LAYERS is a file's name, so "other"."""
    return collections.Counter(("-" if not d.layer else d.layer if not private or d.layer in LAYERS else "other",
                                d.kind) for d in found)


def counts(a, b, case=None, layer=None, uncounted=None, failed=None):
    """differences() as {(layer, kind): how many}, with nothing out of either recording: for private ones. Its
    CantCompare says no more than why."""
    try:
        return _count(differences(a, b, case, layer, uncounted, failed), private=True)
    except CantCompare as e:
        raise CantCompare(str(e)) from None
    except Exception as e:
        raise CantCompare("the comparison failed", e) from None


# ---------------------------------------------------------------- printing

def _name(text):
    """A name of the recording's own, in ASCII with control characters escaped."""
    return encode_basestring_ascii(text)[1:-1]


def _line(v):
    """A value as written, on one line."""
    if type(v) is str:
        return encode_basestring_ascii(v)
    if type(v) is canon.Num:
        return v.text
    if type(v) is canon.Obj:
        return "{" + ", ".join(f"{_line(k)}: {_line(x)}" for k, x in v) + "}"
    if type(v) is list:
        return "[" + ", ".join(map(_line, v)) + "]"
    return {None: "null", True: "true", False: "false"}[v]


def _record_name(item):
    if type(item) is canon.Obj:
        for field in ("key", "id", "date"):
            for v in _values_of(item, field)[:1]:
                if type(v) in (str, canon.Num):
                    return f" {field}={_line(v)[:WIDTH]}"
    return ""


def _clip(left, right):
    """The two values cut to WIDTH, around where they first differ."""
    texts, start = ["-" if t is None else t for t in (left, right)], 0
    if left is not None and right is not None and max(map(len, texts)) > WIDTH:
        start = max(0, len(os.path.commonprefix(texts)) - 20)
    return " | ".join(("..." if start else "") + t[start:start + WIDTH] + ("..." if len(t) > start + WIDTH else "")
                      for t in texts)


class _Arguments(argparse.ArgumentParser):
    def error(self, message):   # (argparse's message repeats what was typed)
        self.print_usage(sys.stderr)
        self.exit(2, "can't compare: bad arguments\n")


def _run(argv):
    parser = _Arguments(prog="compare.py", description="Where two recordings differ.", allow_abbrev=False)
    parser.add_argument("a", metavar="A")
    parser.add_argument("b", metavar="B")
    parser.add_argument("--case", metavar="GLOB", help="only these cases")
    parser.add_argument("--layer", metavar="NAME", help="only this layer")
    parser.add_argument("--all", action="store_true", help=f"every difference, not {SHOWN} a layer")
    parser.add_argument("--excuse-label", action="store_true",
                        help="not an image's label against a checkout's in /api/me's answers: where the code runs from")
    parser.add_argument("--excuse-growth", action="store_true",
                        help="not the last digits of a growth percentile: an image's C library isn't a checkout's")
    args = parser.parse_args(argv)
    private = is_private(args.a, args.b)
    found, uncounted, failed, excused, digits = [], collections.Counter(), {}, 0, 0
    try:
        if private:
            totals = counts(args.a, args.b, args.case, args.layer, uncounted, failed)
        else:
            found = list(differences(args.a, args.b, args.case, args.layer, uncounted, failed))
            if args.excuse_label:
                found, excused = _without_label(args.a, found)
            if args.excuse_growth:
                kept = [d for d in found if not _last_digits(d)]
                found, digits = kept, len(found) - len(kept)
            totals = _count(found, private=False)
    except CantCompare as e:
        _cannot(e, private)
        return 2
    try:
        _print(found, args.all)
        if excused:
            print(f"excused: the label of /api/me, {excused} time{'s' * (excused != 1)}")
        if digits:
            print(f"excused: the last digits of {digits} growth percentile{'s' * (digits != 1)}")
        for (layer, kind), n in sorted(totals.items()):
            print(f"{_name(layer)}  {kind}  {n}")
        if n := uncounted["logged"]:
            print(f"logged differs in {n} case{'s' * (n != 1)}, not counted: the code differs")
        if not totals and not failed:
            print("same")
        sys.stdout.flush()
    except BrokenPipeError:   # (| head): what is left goes nowhere, also at exit
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    if failed:
        _cannot(_failure(failed), private)
        return 2
    return 1 if totals else 0


def _without_label(a, found):
    """(found without the differences at a GET /api/me answer's own label between "a checkout" and "0.4.2-dev", how many
    those were). The server says there where its code runs from: the first is what the published 0.4.2 image says, the
    second a checkout of v0.4.2. Any other difference there stays one."""
    pair = {_line(label) for label in LABELS}
    kept, requests = [], {}
    for d in found:
        step = re.fullmatch(r"\[(\d+)\]\.answer\.label", d.path or "")
        if step and d.layer == "requests" and d.kind == "value" and {d.left, d.right} == pair:
            if d.case not in requests:
                requests[d.case] = _load(os.path.join(a, *d.case.split("/"), "requests.json"), "A", d.case, d.layer)
            item = requests[d.case][int(step[1])]
            # the answer's key "label", not a key that reads "answer.label", which the path alone doesn't tell apart
            if (_values_of(item, "method") == ["GET"] and _values_of(item, "path") == ["/api/me"]
                    and not _values_of(item, "answer.label")):
                continue
        kept.append(d)
    return kept, len(found) - len(kept)


def _last_digits(d):
    """Whether a difference is only in the last digits of a growth percentile (server/growth.py), which are those of the
    C library's erfc."""
    if d.layer != "body" or d.kind != "number" or not re.fullmatch(r"growth\.rows\[\d+\]\.pct", d.path or ""):
        return False
    try:
        a, b = float(d.left), float(d.right)
    except (TypeError, ValueError):
        return False
    return abs(a - b) <= LAST_DIGITS * math.ulp(max(abs(a), abs(b)))


def _cannot(error, private):
    where = "" if private or not error.where else f" [{', '.join(error.where)}]"
    print(f"can't compare: {error}{where}", file=sys.stderr)


def _print(found, everything):
    shown = collections.Counter()
    for d in found:
        shown[d.case, d.layer] += 1
        if everything or shown[d.case, d.layer] <= SHOWN:
            path = d.path or ("-" if d.kind in ("case", "layer") else "value")
            print(f"{_name(d.case)}  {_name(d.layer or '-')}  {path}  {d.kind}  {_clip(d.left, d.right)}")


def main(argv=None):
    try:
        return _run(argv)
    except Exception as e:   # its text and traceback can hold what is in a recording
        print(f"can't compare ({type(e).__name__})", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 2


if __name__ == "__main__":
    sys.exit(main())
