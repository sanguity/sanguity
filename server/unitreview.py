"""The unit question at an import's review (needs-a-look 5, #1648):
- a test's results in a unit with no exact conversion to the profile's chart of that test (kind "chart"), asked
  before the import is saved with the same three choices as Waiting for you (keep them as their own chart, the same unit
  written another way where may_alias allows, or another test);
- a test in two units within one import ("Hemoglobin (g/L)" beside "Hemoglobin", kind "split"), taken out of the lab
  names table and asked here: Chart them together or Keep them as their own chart where the two convert exactly, else
  the three choices. Chart them together is picked only where nothing tells the two apart (owner, 2026-12-21): from
  different panels, with different codes of their source or with names in two letter cases, nothing is, and the import
  waits for an answer (two letter cases with two codes are two tests, not asked). Two whose names differ in letter case
  only are one test; the profile's chart so named, in another unit, is asked about too, as charting them together
  renames the import's ("renames"). So is one of the very name the profile charts, in a unit that converts exactly
  (joined without a question, #1540), where it may be another test (_may_be_another): apart renames it ("moves"). Only
  where the bracket is the series' own unit (_split_base): any other names another test ("Testosterone (Free)",
  "Creatinine (Urine)") or a source, which the lab names table asks about.

One rule (units.pair and units.holds), shared with the records (units.name_apart) and Waiting for you (look.unit_items).
Remembered answers are applied without asking (their ids marked used at the save); two questions on one stored key are
both written in list order, the later winning. Read by the import worker (jobs._plans) and as results are typed in
(routes_manual.py), never on a page load.
"""
import copy

from . import labmap, records, unitchoices, units
from .importers import common


class NotOffered(ValueError):
    """A pick the review didn't offer: 400, its words (unitchoices.NOT_OFFERED or NO_TARGET)."""


def _split_base(name, unit):
    """"Hemoglobin (g/L)" in g/L -> "Hemoglobin": the name before a last " (<unit>)", unit the series' own in any
    spelling of one form (common.unit_key; a unit may hold brackets, "mg/dL (calc)"), as importers name a test's results
    in a second unit within one import (csv_labs, pdf_labs, C-CDA, FHIR, MyChart); else None: any other bracket is part
    of what the test is ("Testosterone (Free)"), or a source's name (CareSpace, MyChart)."""
    n, uk = str(name or "").rstrip(), common.unit_key(unit)
    if not uk or not n.endswith(")"):
        return None
    i = n.find(" (", 1)
    while i > 0:
        if common.unit_key(n[i + 2:-1]) == uk:
            return n[:i].rstrip() or None
        i = n.find(" (", i + 1)
    return None


_CODED = ("fhir:", "ccda:", "epic-mychart:component|")   # a series' key by its source's own code of the test (the importers')


def _source_code(s):
    """The code a series' source gave its test: its LOINC code, else the local one its key holds ("fhir:<system>|<code>",
    "ccda:<system>|<code>", a MyChart component's), without the "|<unit>" and "|<name>" that keep keys apart; or None."""
    code, key = units._loinc(s), s.get("key")
    if code or not isinstance(key, str) or not key.startswith(_CODED):
        return f"loinc:{code}" if code else None
    for n in {str(s.get("reported") or s.get("name") or ""), str(s.get("name") or "")}:
        end = "|" + n.strip().lower()
        if n.strip() and key.lower().endswith(end):
            key = key[:-len(end)]
            break
    end = "|" + str(s.get("unit") or "")
    return key[:-len(end)] if len(end) > 1 and key.endswith(end) else key


def _panel(s):
    """(the panel a series came in, spelled one way; as reported), ("", "") for none."""
    p = s.get("panel")
    return (records._panel_key(p), " ".join(p.split())) if isinstance(p, str) and p.strip() else ("", "")


def _differs(s, others):
    """What tells s from others, the series it'd be charted with: {"panels": [s's, theirs]} where s's panel is none of
    theirs, one side naming none among them ("" for none; up to three of theirs, joined), "codes": True where both sides
    have a code from their source and s's is none of theirs}; {} where nothing does."""
    out, mine = {}, _panel(s)
    theirs = dict(_panel(o) for o in others)
    if mine[0] not in theirs or not mine[0] and len(theirs) > 1:
        out["panels"] = [mine[1], ", ".join([v for k, v in sorted(theirs.items()) if k][:3])]
    code, codes = _source_code(s), {_source_code(o) for o in others} - {None}
    if code and codes and code not in codes:
        out["codes"] = True
    return out


# words one panel's name has in one report and not in another; any other word may make it another panel
_PANEL_WORDS = frozenset("with w wo without and auto automated manual diff differential platelet platelets plt panel profile order "
                         "complete basic comprehensive reflex".split())


def _one_panel(a, b):
    """Whether two panels' names are one's: the same, or sharing a word and otherwise differing in _PANEL_WORDS only ("CBC",
    "CBC with differential/platelet"), so "Albumin/creatinine ratio" is never "Albumin", nor "Chemistry, U" "Chemistry"."""
    wa, wb = set(labmap.norm(a).split()), set(labmap.norm(b).split())
    return a == b or bool(wa & wb) and wa ^ wb <= _PANEL_WORDS


def _may_be_another(s, others):
    """Whether results of the very name the profile charts, in a unit that converts exactly, are asked about (else they
    join it, #1540): with another code of their source than any of others (the chart's series), or from a panel that is
    none of theirs. One side naming no panel isn't enough, as 131 g/L typed beside a chart in g/dL names none."""
    if _differs(s, others).get("codes"):
        return True
    mine, theirs = _panel(s)[0], {_panel(o)[0] for o in others} - {""}
    return bool(mine and theirs) and not any(_one_panel(mine, p) for p in theirs)


class _Stored:
    """The profile's series as its imports gave them (their panels and keys, not those the records work out), by the
    name they're charted under, read once and only when a question needs them."""

    def __init__(self, db, pid):
        self.db, self.pid, self.by = db, pid, None

    def of(self, f):
        """Those in chart f (a series as the records have it): of its name, in its unit or one that converts to it."""
        if self.by is None:
            self.by, rows = {}, labmap._series(self.db, self.pid)
            shown = labmap.charted(self.db, self.pid, rows)
            for sid, _, _, b in rows:
                if not b.get("watch"):
                    self.by.setdefault(shown.get(sid, b["name"]), []).append(b)
        canon = units._canon(f)
        return [b for b in self.by.get(f["name"], ()) if common.unit_key(b.get("unit")) == common.unit_key(f["unit"])
                or units.lab_factor(canon, str(b.get("unit") or ""), f["unit"]) is not None] or [f]


def _stays_apart(s, have):
    """Whether results of s, left under the very name of a series the profile has, are charted beside it: in a unit of
    another form that the chart doesn't convert (units.annotate's join: one code, an exact factor)."""
    mine = [h for h in have if h.get("name") == s["name"] and not h.get("watch")]
    first = next((h for h in mine if h.get("pts")), None)
    if not mine or any(common.unit_key(h.get("unit")) == common.unit_key(s.get("unit")) for h in mine):
        return False
    return not (first and units._code(first) == units._code(s)
                and units.lab_factor(units._canon(s), str(s.get("unit") or ""), str(first.get("unit") or "")) is not None)


def _by_name(series):
    """name -> the series of that name in series ({name: series}): in its own letter case, else the first in any."""
    folded = {}
    for n, s in series.items():
        folded.setdefault(n.casefold(), s)
    return lambda name: series.get(name) or folded.get(name.casefold())


def offers(e):
    """The choices a question offers: an exact pair Chart together or Keep apart; else Keep apart, the same unit (only
    with may_alias) and another test (only with targets)."""
    if e.get("exact"):
        return ("together", "apart")
    return ("apart",) + (("alias",) if e.get("may_alias") else ()) + (("other",) if e.get("targets") else ())


def _chart_ok(s):
    return (isinstance(s, dict) and not s.get("watch") and units.ASKED not in s
            and isinstance(s.get("name"), str) and isinstance(s.get("unit"), str) and bool(s.get("pts")))


def _count(s):
    return len(s.get("pts") or []) + len(s.get("txt") or [])


def _apart_name(have, test, unit, uk):
    for h in have:
        a = h.get(units.ASKED) if isinstance(h, dict) else None
        if isinstance(a, dict) and a.get("test") == test and common.unit_key(h.get("unit")) == uk:
            return h["name"]
    return f"{test} ({unit.strip()})"


def plan(db, pid, importer, data, lab_plan, have=None, one_choice=False):
    """(lab_plan without the splits it took, {"asked": [{"ref": "u:<i>", "of": [i, …], "kind": "chart" | "split",
    "test", "name", "unit", "to_unit", "loinc", "n", "exact", "sure", "may_alias", "targets", "apart"[, "same",
    "panels", "codes", "cased"]}], "ids": [unit choice ids that applied]}): Rulings 2-4. A row listed as a series of this
    name ("same": one saved since the review was first read, #497) is asked about too, as a fresh upload would, and stays in
    lab_plan marked "asked", so what's typed there isn't lost; or "kept_apart" where an answer given before keeps it apart,
    or "own_chart" where, with no question, it's charted beside the series of its very name (_stays_apart). sure: an exact pair nothing
    tells apart, so Chart them together is picked; one that isn't (its panels, _differs; its source's codes; its
    name's letter case, "cased") has nothing picked and has to be answered (unpicked). same: a split in its chart's
    own unit, that of the "profile" or of this "import". one_choice: ask too where keeping them apart is all there is
    to choose (typed in). have: the profile's assembled lab series when the caller already has them (cached from
    records.page, routes_manual.py); else records.assemble."""
    named = labmap.apply(data, lab_plan["auto"])["labs"]
    pending = {e["ref"] for e in lab_plan["listed"] if not e.get("before") and not e.get("same")}
    remembered = set(lab_plan["ids"])
    if have is None:
        have = (records.assemble(db, pid) or {}).get("labs") or []
    charts, mine = {}, {}
    for s in have:
        if _chart_ok(s):
            charts.setdefault(s["name"], s)
    for s in named:
        if _chart_ok(s):
            mine.setdefault(s["name"], s)
    chart_of = _by_name(charts)   # (letter case alone doesn't make two tests)
    first_of = {}   # a name in any letter case -> the import's first series of it, the one with the most results
    for n, s in mine.items():
        first_of.setdefault(n.casefold(), s)
    stored, chosen = _Stored(db, pid), None
    groups, ids, taken, apart_before, alias_before = {}, set(), set(), set(), set()
    for i, s in enumerate(named):
        if (not isinstance(s, dict) or s.get("watch") or not isinstance(s.get("name"), str)
                or not isinstance(s.get("unit"), str) or not (s.get("pts") or s.get("txt"))):
            continue
        ref, uk = f"s:{i}", common.unit_key(s["unit"])
        name = _split_base(s["name"], s["unit"])
        main = (mine.get(name) or first_of.get(name.casefold())) if name else None
        if main is None and s["name"] not in charts:   # "QUIXOTIN" in mg/L beside "Quixotin" in ng/mL
            name, main = s["name"], first_of.get(s["name"].casefold())
            if main is not None and common.unit_key(main["unit"]) == uk:
                main = None
        if main is not None and main["name"] != name and _differs(s, [main]).get("codes"):
            main = None   # (names in two letter cases that their source codes apart: two tests)
        if main is not None and main is not s and units._code({**s, "name": name}) == units._code(main):
            kind, f = "split", charts.get(name) or charts.get(main["name"]) or chart_of(name)
            if f is not None and f["name"] != name and _differs(s, stored.of(f)).get("codes"):
                f = None
            f = f or main
        else:
            if ref in pending:
                continue
            kind, name, main, f = "chart", s["name"], None, chart_of(s["name"])
            if f is not None and f["name"] != name and _differs(s, stored.of(f)).get("codes"):
                f = None
        if f is None or f is s:
            continue
        test = f["name"]
        renames = kind == "chart" and test != name   # the profile charts it in another letter case
        cased = test != name
        if (kind == "split" or renames) and ref in remembered:
            continue
        t = {**s, "name": test}
        same = kind == "split" and uk and uk == common.unit_key(f["unit"]) and units._code(t) == units._code(f)
        p = (units._code(t), 1) if same else units.pair(t, f)   # (a split in its chart's own unit: a factor of 1)
        if p is None:
            continue
        code, factor = p
        exact = factor is not None
        moves = kind == "chart" and not renames and exact   # its chart's by its name: apart, it's given a name of its own
        if moves and (ref in remembered or not _may_be_another(s, stored.of(f))):
            continue
        if kind == "chart" and not exact:
            if chosen is None:
                chosen = unitchoices.chosen(db, pid)
            c = chosen.get(unitchoices.lookup(test, code, s["unit"]))
            said = units.holds(c, units._canon(t), s["unit"], f["unit"])
            if said == "apart" or said and not renames:   # (the same unit, in another letter case: asked, to be renamed)
                ids.add(c["id"])
                (apart_before if said == "apart" else alias_before).add(ref)
                continue
        differs = {}
        # (one in its chart's own unit is that chart's or not, whatever the import has beside it in another)
        beside = [main] if main is not None and (not same or f is main) else []
        for others in (beside, stored.of(f) if f is not main else []):
            for k, v in _differs(s, others).items() if others else ():
                differs.setdefault(k, v)
        if cased:
            differs["cased"] = True
        # (an exact pair's answer charts results as converted: those from another panel or code are a question of their own)
        key = (kind, test, uk, renames) + ((_panel(s)[0], _source_code(s)) if exact else ())
        if key in groups:
            e = groups[key]
            e["of"].append(i)
            e["n"] += _count(s)
            e["sure"] = e["sure"] and not differs
            for k, v in differs.items():
                e.setdefault(k, v)
            if kind == "split" and ref in pending:
                taken.add(ref)
            continue
        may_alias = (not exact) and units.may_alias(units._canon(t), s["unit"], f["unit"])
        targets = [] if exact else units.unit_targets(have + named, test, s["unit"], units.TARGETS_MOST,
                                                      skip=(s["name"], main["name"] if main is not None else test))
        if kind == "split" and not exact and not may_alias and not targets and not one_choice:
            continue
        if kind == "split" and ref in pending:
            taken.add(ref)
        apart = _apart_name(have, test, s["unit"], uk) if kind == "chart" and not renames else s["name"]
        if exact and (own := chart_of(apart)) is not None and own["name"] != test and common.unit_key(own["unit"]) == uk:
            apart = own["name"]   # (kept apart before, as "Protein (mg/dl)": that chart, not a second in another letter case)
        groups[key] = {"ref": f"u:{i}", "of": [i], "kind": kind, "test": test, "name": s["name"],
                       "unit": s["unit"].strip(), "to_unit": f["unit"], "loinc": code, "n": _count(s),
                       "exact": exact, "sure": exact and not differs, "may_alias": may_alias, "targets": targets, "apart": apart,
                       "new_chart": kind == "split" and test not in charts,   # its chart comes with this import
                       "renames": renames, "moves": moves, **({"same": "import" if f is main else "profile"} if same else {}), **differs}
    if taken:
        listed = [copy.deepcopy(e) for e in lab_plan["listed"] if e["ref"] not in taken]
        lab_plan = {**lab_plan, "listed": listed, "targets": lab_plan["targets"] if listed else []}
    in_question = {f"s:{i}" for e in groups.values() for i in e["of"]}
    def mark(e):
        if e["ref"] in in_question:
            return "asked"
        if e["ref"] in apart_before:
            return "kept_apart"
        own = e["same"] == e["name"] and e["ref"] not in alias_before and _stays_apart(named[int(e["ref"][2:])], have)
        return "own_chart" if own else None
    lab_plan = {**lab_plan, "listed": [{**e, mark(e): True} if e.get("same") and mark(e) else e for e in lab_plan["listed"]]}
    asked = sorted(groups.values(), key=lambda e: (e["test"].casefold(), e["unit"].casefold()))
    return lab_plan, {"asked": asked, "ids": sorted(ids)}


def elsewhere(listed, sent):
    """The series refs a person filed under another series than the one of their name, in a row the unit question is
    asked beside ("asked", plan): the question isn't about them any more."""
    return {e["ref"] for e in listed or [] if isinstance(e, dict) and e.get("asked")
            and (sent or {}).get(e["ref"]) and sent[e["ref"]].casefold() != e["same"].casefold()}


def without(unit_plan, refs):
    """unit_plan's questions less the series refs (elsewhere): one goes only when none of its rows is left. A question as
    the review has it says its rows ("of") only where it has more than the one its ref names."""
    if not refs:
        return unit_plan
    kept = [{**e, "of": [i for i in e.get("of") or [int(e["ref"][2:])] if f"s:{i}" not in refs]} for e in (unit_plan or {}).get("asked") or []]
    return {**unit_plan, "asked": [e for e in kept if e["of"]]}


def unpicked(asked, sent):
    """The first question that has to be answered (an exact pair that isn't sure) and isn't in sent, or None."""
    return next((e for e in asked or [] if isinstance(e, dict) and e.get("exact") and not e.get("sure") and e.get("ref") not in (sent or {})), None)


def outdated(asked):
    """Whether questions were planned before an exact pair said if it's sure: they had "together" picked whatever the
    two were, so an answer to one says nothing."""
    return any(isinstance(e, dict) and e.get("exact") and "sure" not in e for e in asked or [])


def recheck(unit_plan, data, lab_plan):
    """A stored plan (a review's, planned when it was read) less the series its two-unit questions held that aren't the
    test in its own unit by _split_base, as a plan made before that rule held "Testosterone (Free)" for Testosterone:
    no answer then charts them with it; and less an exact pair outdated() finds. data: the import as read, lab_plan its lab names' (their matches applied, as
    plan's)."""
    asked = (unit_plan or {}).get("asked") or []
    if not any(e.get("kind") == "split" or outdated([e]) for e in asked):
        return unit_plan
    labs = labmap.apply(data, (lab_plan or {}).get("auto") or {}).get("labs") or []

    def own(i, test):
        s = labs[i] if isinstance(i, int) and 0 <= i < len(labs) else None
        if not isinstance(s, dict) or not isinstance(s.get("name"), str):
            return False
        return test.casefold() in (s["name"].casefold(), (_split_base(s["name"], s.get("unit")) or "").casefold())
    kept = [{**e, "of": [i for i in e["of"] if own(i, e["test"])]} if e.get("kind") == "split" else e for e in asked]
    return {**unit_plan, "asked": [e for e in kept if e["of"] and not outdated([e])]}


def public(e):
    """A question as the review's summary and page have it: without what only the save reads."""
    return {k: v for k, v in e.items() if k not in ("of", "new_chart", "renames", "moves")}


def _target_map(e):
    return {labmap.clean_target(t["name"]): t["name"] for t in e.get("targets") or [] if isinstance(t, dict) and t.get("name")}


def check_sent(asked, sent):
    """The picks a confirm sent ({ref: {"choice", "target"?}}) checked against the questions its review asked (the job's
    summary's units): {ref: {"choice"} or {"choice": "other", "target": name as offered}}. A ref not asked is dropped.
    Raises NotOffered."""
    by_ref = {e["ref"]: e for e in asked or [] if isinstance(e, dict) and "ref" in e}
    out = {}
    for ref, v in (sent or {}).items():
        e = by_ref.get(ref)
        if not e:
            continue
        ch = v.get("choice") if isinstance(v, dict) else None
        if ch not in offers(e):
            raise NotOffered(unitchoices.NOT_OFFERED)
        if ch == "other":
            t = labmap.clean_target(v.get("target"))
            offered = _target_map(e)
            if not t or t not in offered:
                raise NotOffered(unitchoices.NO_TARGET)
            out[ref] = {"choice": "other", "target": offered[t]}
        else:
            out[ref] = {"choice": ch}
    return out


def choices(unit_plan, sent):
    """What the save does with sent for the questions held (plan's): {"rename": {series ref: name}, "keep": {series ref:
    name or None}, "unit": [(test, code, unit, choice, to_unit)], "n": questions answered}: Ruling 5's table. A pick
    the question doesn't offer is left out."""
    rename, keep, unit, n = {}, {}, [], 0
    for e in (unit_plan or {}).get("asked") or []:
        v = (sent or {}).get(e["ref"])
        if not isinstance(v, dict):
            continue
        ch = v.get("choice")
        if ch not in offers(e):
            continue
        if ch == "other":
            t = labmap.clean_target(v.get("target"))
            offered = _target_map(e)
            if not t or t not in offered:
                continue
            target = offered[t]
            for i in e["of"]:
                rename[f"s:{i}"] = target
                keep[f"s:{i}"] = target
        elif e["kind"] == "chart" and not e.get("renames") and not e.get("moves"):
            unit.append((e["test"], e.get("loinc"), e["unit"], ch, e["to_unit"]))
        else:
            if ch in ("together", "alias"):
                for i in e["of"]:
                    rename[f"s:{i}"] = e["test"]
                    keep[f"s:{i}"] = e["test"]
            else:
                own = e["apart"] if e.get("apart") not in (None, e["name"]) else None
                for i in e["of"]:
                    keep[f"s:{i}"] = own   # (None: under the name it has)
                    rename[f"s:{i}"] = e.get("apart") or e["name"]   # (over a series typed in the names table)
            if ch == "alias":
                unit.append((e["test"], e.get("loinc"), e["unit"], "alias", e["to_unit"]))
                if e.get("new_chart"):   # either may be the chart's first series once saved (the most results first)
                    unit.append((e["test"], e.get("loinc"), e["to_unit"], "alias", e["unit"]))
        n += 1
    return {"rename": rename, "keep": keep, "unit": unit, "n": n}
