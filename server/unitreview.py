"""The unit question at an import's review (needs-a-look 5, #1648):
- a test's results in a unit with no exact conversion to the profile's chart of that test (kind "chart"), asked
  before the import is saved with the same three choices as Waiting for you (keep them as their own chart, the same unit
  written another way where may_alias allows, or another test);
- a test in two units within one import ("Hemoglobin (g/L)" beside "Hemoglobin", kind "split"), taken out of the lab
  names table and asked here: Chart them together or Keep them as their own chart where the two convert exactly, else
  the three choices.

One rule (units.pair and units.holds), shared with the records (units.name_apart) and Waiting for you (look.unit_items).
Remembered answers are applied without asking (their ids marked used at the save); two questions on one stored key are
both written in list order, the later winning. Read in the import worker only (jobs._plans), never on a page load.
"""
import copy

from . import labmap, records, unitchoices, units
from .importers import common


class NotOffered(ValueError):
    """A pick the review didn't offer: 400, its words (unitchoices.NOT_OFFERED or NO_TARGET)."""


def _split_base(name):
    """"Hemoglobin (g/L)" -> "Hemoglobin": the name before a last " (…)", which importers give a test's results in a
    second unit or from a second lab within one import (csv_labs, pdf_labs, C-CDA, FHIR, MyChart, CareSpace); else None."""
    n = str(name or "").rstrip()
    i = n.rfind(" (")
    return n[:i].rstrip() or None if n.endswith(")") and i > 0 else None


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


def plan(db, pid, importer, data, lab_plan, have=None):
    """(lab_plan without the splits it took, {"asked": [{"ref": "u:<i>", "of": [i, …], "kind": "chart" | "split",
    "test", "name", "unit", "to_unit", "loinc", "n", "exact", "may_alias", "targets", "apart"}], "ids": [unit choice
    ids that applied]}): Rulings 2-4. have: the profile's assembled lab series when the caller already has them (cached
    from records.page, routes_manual.py); else records.assemble."""
    named = labmap.apply(data, lab_plan["auto"])["labs"]
    pending = {e["ref"] for e in lab_plan["listed"] if not e.get("before")}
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
    chosen = None
    groups, ids, taken = {}, set(), set()
    for i, s in enumerate(named):
        if (not isinstance(s, dict) or s.get("watch") or not isinstance(s.get("name"), str)
                or not isinstance(s.get("unit"), str) or not (s.get("pts") or s.get("txt"))):
            continue
        ref = f"s:{i}"
        base = _split_base(s["name"])
        other = mine.get(base) if base else None
        is_split = other is not None and other is not s and units._code({**s, "name": base}) == units._code(other)
        if is_split:
            if ref in remembered:
                continue
            test, kind = base, "split"
            t = {**s, "name": test}
            f = charts.get(test) or other
        else:
            if ref in pending:
                continue
            test, kind = s["name"], "chart"
            t = s
            f = charts.get(test)
        if f is None or f is s:
            continue
        p = units.pair(t, f)
        if p is None:
            continue
        code, factor = p
        if kind == "chart":
            if factor is not None:
                continue
            if chosen is None:
                chosen = unitchoices.chosen(db, pid)
            c = chosen.get(unitchoices.lookup(test, code, s["unit"]))
            if units.holds(c, units._canon(t), s["unit"], f["unit"]) is not None:
                ids.add(c["id"])
                continue
            exact = False
        else:
            exact = factor is not None
        uk = common.unit_key(s["unit"])
        key = (kind, test, uk)
        if key in groups:
            groups[key]["of"].append(i)
            groups[key]["n"] += _count(s)
            if kind == "split" and ref in pending:
                taken.add(ref)
            continue
        may_alias = (not exact) and units.may_alias(units._canon(t), s["unit"], f["unit"])
        targets = [] if exact else units.unit_targets(have + named, test, s["unit"], units.TARGETS_MOST, skip=(s["name"],))
        if kind == "split" and not exact and not may_alias and not targets:
            continue
        if kind == "split" and ref in pending:
            taken.add(ref)
        apart = _apart_name(have, test, s["unit"], uk) if kind == "chart" else s["name"]
        groups[key] = {"ref": f"u:{i}", "of": [i], "kind": kind, "test": test, "name": s["name"],
                       "unit": s["unit"].strip(), "to_unit": f["unit"], "loinc": code, "n": _count(s),
                       "exact": exact, "may_alias": may_alias, "targets": targets, "apart": apart}
    if taken:
        listed = [copy.deepcopy(e) for e in lab_plan["listed"] if e["ref"] not in taken]
        lab_plan = {**lab_plan, "listed": listed, "targets": lab_plan["targets"] if listed else []}
    asked = sorted(groups.values(), key=lambda e: (e["test"].casefold(), e["unit"].casefold()))
    return lab_plan, {"asked": asked, "ids": sorted(ids)}


def public(e):
    """A question as the review's summary and page have it: without its series indexes."""
    return {k: v for k, v in e.items() if k != "of"}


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
        elif e["kind"] == "chart":
            unit.append((e["test"], e.get("loinc"), e["unit"], ch, e["to_unit"]))
        else:
            if ch in ("together", "alias"):
                for i in e["of"]:
                    rename[f"s:{i}"] = e["test"]
                    keep[f"s:{i}"] = e["test"]
            else:
                for i in e["of"]:
                    keep[f"s:{i}"] = None
            if ch == "alias":
                unit.append((e["test"], e.get("loinc"), e["unit"], "alias", e["to_unit"]))
        n += 1
    return {"rename": rename, "keep": keep, "unit": unit, "n": n}
