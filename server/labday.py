"""A PDF of one day's lab results (#1258), made from the lab day's drawer: every result of that day, and a history chart
for each lab the person ticks or adds, over the span they choose up to that day.

build() reads what the visit summary reads (summary.py: records.assemble's records, every import's series of a name
and unit put together, each result judged against its own range by the one rule), takes the day's results and the
charted labs' results over the span, and returns a plain object; render() lays it out with the visit summary's pieces
(its layout, tables, charts with a stepped band, notes and footer) as a PDF (pdfdoc.py). The day is a date, so the
results of that day (the person's day: a time with an offset in their time zone, as the drawer
says it) from two imports are the day's once (the same result twice is one, summary._series). Values are in
the units this person sees them in (the "units" setting, units.choose: exact conversions only), the reported value
said beside a converted one, as the page does. The PDF is made in memory for each request: nothing of it is stored, and the route logs that one was
made (the day, the counts, the span: routes_summary.py).

opts: day (YYYY-MM-DD), charts (the day's labs ticked for a chart), more (other labs added), span (SPANS' id).
"""
import datetime

from . import pdfdoc, ranges, records, settings, summary, units
from .importers import common
from .summary import INK, MARGIN, MUTED, fmt_date, out_of_range, value_text

SPANS = [("6m", "6 months", 6), ("1y", "1 year", 12), ("2y", "2 years", 24), ("5y", "5 years", 60), ("all", "Everything", None)]
DEFAULT_SPAN = "2y"
MAX_CHARTS, MAX_MORE = 100, summary.MAX_PICKED
CHART_H, CHART_COLS = 88, 2


def stored(v):
    """A range's limit as it's stored (what the drawer and Labs print, ranges.js rangeWords): "0.699", not fmt_num's
    "0.7", so a value of 0.699 never sits beside a range that seems to leave it out."""
    return f"{v:.10g}"


class LabDayError(ValueError):
    pass


def months_back(day, n):
    """The day n months before day (the 31st to the month's last day where it has none)."""
    y, m = divmod(day.year * 12 + day.month - 1 - n, 12)
    m += 1
    if y < 1:   # (a lab day in the first years: nothing is earlier than the first day there is)
        return datetime.date.min
    last = (datetime.date(y + m // 12, m % 12 + 1, 1) - datetime.timedelta(days=1)).day
    return datetime.date(y, m, min(day.day, last))


def _convert(s, uc):
    """A series of summary._series in the unit this person chose (uc: units.choose's (unit, a, b)): each value, its text
    (its bound as printed), its range; what was reported kept as its "reported" text (www/js/units.js applyUnits)."""
    to, a, b = uc
    pts = []
    for p in s["pts"]:
        q = dict(p)
        if p["v"] is not None and not common.finite(p["v"] * a + b):   # (past the largest float, said in no unit)
            return s
        if p["v"] is not None:
            shown = p["text"] or summary.fmt_num(p["v"])
            q["reported"] = f"{shown} {units.said(s['unit'])}".strip()
            q["v"] = p["v"] * a + b
            if p["text"] and ranges.common.value_number(p["text"]) is not None:   # its bound as printed ("<", "=<")
                bound = ranges.common._BOUND.match(p["text"])
                q["text"] = (bound.group(0).strip() if bound else "") + units.fmt(q["v"], units.sig(shown))
        for k in ("lo", "hi"):
            if p[k] is not None:
                if not common.finite(p[k] * a + b):
                    return s
                q[k] = float(units.fmt(p[k] * a + b, units.sig(repr(p[k]))))
        pts.append(q)
    return {**s, "unit": to, "pts": pts}


def _in_units(series, data, prefs):
    """Every series in this person's units: a name's series that come to one unit are one (www/js/same.js joinSeries)."""
    conv = {(x.get("name"), x.get("unit") or ""): x.get("conv") for x in data.get("labs") or [] if isinstance(x, dict)}
    out = {}
    for name, first in series.items():
        by = {}
        for s in [first, *first["also"]]:
            uc = units.choose(conv.get((name, s["unit"])), prefs)
            s = _convert(s, uc) if uc else s
            if s["unit"] in by:
                by[s["unit"]]["pts"] = sorted(by[s["unit"]]["pts"] + s["pts"], key=lambda p: (str(p["t"]), bool(p["flag"])))
            else:
                by[s["unit"]] = {"name": name, "unit": s["unit"], "pts": list(s["pts"])}
        ss = sorted(by.values(), key=lambda s: str(s["pts"][-1]["t"]), reverse=True)
        out[name] = {**ss[0], "also": ss[1:]}
    return out


def _who(data, day, tz):
    """The lab or clinic and who ordered the day's results, where the records say (its results' details); an event's day
    the person's (summary.local_day)."""
    details, labs, by = data.get("details") or {}, [], []
    for e in data.get("events") or []:
        if e.get("hidden") or summary.local_day(e.get("t"), tz) != day or e.get("k") not in ("lab", "labitem"):
            continue
        d = details.get(str(e.get("id")))
        d = d if isinstance(d, dict) else {}
        ids = d.get("ids") if isinstance(d.get("ids"), list) else []
        got = [details.get(str(i)) for i in ids] if d.get("type") == "labday" else [d]
        for r in [r for r in got if isinstance(r, dict)]:
            labs.append(str(r.get("lab") or "").strip())
            by.append(str(r.get("provider") or "").strip())
    return [x for x in dict.fromkeys(labs) if x], [x for x in dict.fromkeys(by) if x]


def build(db, pid, uid, profile_name, opts):
    day = opts.get("day")
    if not isinstance(day, str) or not summary._day(day) or len(day) != 10:
        raise LabDayError("The day must be a date, like 2026-03-14.")
    try:
        the_day = datetime.date.fromisoformat(day)
    except ValueError:
        raise LabDayError("The day must be a date, like 2026-03-14.") from None
    span = opts.get("span") or DEFAULT_SPAN
    sp = next((x for x in SPANS if x[0] == span), None)
    if not sp:
        raise LabDayError("The span must be 6 months, 1 year, 2 years, 5 years or everything.")
    ticked, more = opts.get("charts") or [], opts.get("more") or []
    if not isinstance(ticked, list) or not isinstance(more, list) or len(ticked) > MAX_CHARTS or len(more) > MAX_MORE:
        raise LabDayError(f"Pick at most {MAX_MORE} other labs.")
    data = records.assemble(db, pid) or {"events": [], "labs": []}
    cfg = settings.merged(db, pid, uid)
    nick, shown = cfg.get("labNicknames") or {}, data.get("labNames")   # (#1332) the user's names, then Sanguity's
    label = lambda n: common.display_name(n, nick, shown)
    prefs = settings.effective(db, None, uid)["units"][0]
    series = _in_units(summary._series(data, ranges.config(cfg)), data, prefs)
    tz = summary.time_zone(db, uid)
    for s in summary.each(series):   # each result's day the person's, as the drawer's (dates.js isoDay)
        for p in s["pts"]:
            p["d"] = summary.local_day(p["t"], tz)
    names = list(dict.fromkeys(n for n in [*ticked, *more] if isinstance(n, str)))
    unknown = [n for n in names if n not in series]
    if unknown:
        raise LabDayError(f"There's no lab called “{unknown[0][:80]}” in these records.")

    rows = []
    for s in summary.each(series):
        for p in s["pts"]:
            if p["d"] == day and not p.get("unlisted"):   # (#950: a lab event hidden by hand is on no lab day's drawer)
                rows.append({"name": s["name"], "label": label(s["name"]), "value": value_text(p), "unit": s["unit"],
                             "reported": p.get("reported") or "", "flag": out_of_range(p), "range": summary.range_text(p, stored),
                             "own": summary.own_range(p, stored)[0], "source": p["src"]})
    if not rows:
        raise LabDayError("There are no lab results on that day.")
    rows.sort(key=lambda r: (r["label"].lower(), r["unit"]))
    start = None if sp[2] is None else months_back(the_day, sp[2]).isoformat()
    charts, missing = [], []
    for n in names:
        drawn = False
        for s in [series[n], *series[n]["also"]]:
            pts = [p for p in s["pts"] if p["v"] is not None and p["d"] <= day and (start is None or p["d"] >= start)]
            if pts:
                drawn = True
                charts.append({"name": n, "label": label(n), "unit": s["unit"], "added": n not in ticked,
                               "spark": [[p["d"], p["v"], out_of_range(p), p["lo"], p["hi"],
                                          ranges.SOURCE if p["rs"] == ranges.SOURCE else None, value_text(p), p["edge"]] for p in pts]})
        if not drawn:
            missing.append(label(n))
    lab, ordered = _who(data, day, tz)
    out = {"profile": profile_name, "born": ((cfg.get("person") or {}).get("birthDate") or ""),
           "prepared": summary.today(db, uid).isoformat(), "date_format": summary.date_format(db, uid), "day": day,
           "lab": lab, "ordered": ordered, "span": {"id": sp[0], "label": sp[1], "from": start}, "results": rows,
           "charts": charts, "missing": missing, "notice": summary.NOTICE}
    out["notes"] = notes(out)
    return out


def notes(s):
    """What the table's and the charts' flags are judged against, as the visit summary says it (summary.notes)."""
    rows, out = s["results"], {}
    sets = any(r["range"].endswith("(settings)") for r in rows)
    out["results"] = ("High or Low (in red): outside the range on that result's own report" +
                      (", or, where its report gives none, outside the range from settings, its Range marked “(settings)”" if sets else "")
                      + "." + (summary.FLAGGED_NOTE if any(ranges.says_neither(r["flag"]) for r in rows) else "")
                      + (summary.BOUND_NOTE if any(r["flag"] and ranges.comparator(r["value"]) for r in rows) else "")
                      + (" Reported: the value as its report gave it, where it's shown here in your units." if any(r["reported"] for r in rows) else ""))
    if s["charts"]:
        since = f"from {fmt_date(s['span']['from'])}" if s["span"]["from"] else "from the first"
        out["charts"] = (f"Charts: each result {since} to {fmt_date(s['day'])}, the dashed line that day; the "
                         + summary.band_note(s["charts"]))
    return out


def render(s):
    """The lab day as a PDF: bytes."""
    with summary.dated(s):
        doc = pdfdoc.Document(title=f"Lab results of {s['day']} for {s['profile']}")
        day = fmt_date(s["day"])
        lay = summary._Layout(doc, s, running=f"Lab results of {day} · {s['profile']}", most=None)
        p, W = lay.page, pdfdoc.WIDTH
        p.text(MARGIN, lay.y, "Lab results", 20, True, INK)
        p.text_right(W - MARGIN, lay.y + 4, f"Prepared {fmt_date(s['prepared'])}", 9, False, MUTED)
        p.text_right(W - MARGIN, lay.y - 8, "from the records in Sanguity", 9, False, MUTED)
        lay.y -= 20
        p.text(MARGIN, lay.y, s["profile"], 13, True, INK)
        if s["born"]:
            p.text(MARGIN + pdfdoc.width(s["profile"], 13, True) + 8, lay.y, f"born {fmt_date(s['born'])}", 10, False, INK)
        lay.y -= 15
        for line in [f"Day: {day}", *(["Lab: " + "; ".join(s["lab"])] if s["lab"] else []),
                     *(["Ordered by: " + "; ".join(s["ordered"])] if s["ordered"] else [])]:
            for part in pdfdoc.wrap(line, 10, W - 2 * MARGIN):
                p.text(MARGIN, lay.y, part, 10, False, INK)
                lay.y -= 13
        lay.y += 5
        rows, said = s["results"], s["notes"]
        lay.heading(f"Results of {day}", len(rows))
        lay.table("results", [("TEST", 150), ("RESULT", 120), ("FLAG", 46), ("RANGE", 110), ("SOURCE", None)], rows,
                  lambda r: [r["label"], f"{r['value']} {units.said(r['unit'])}".strip() + (f"\n(reported {r['reported']})" if r["reported"] else ""),
                             (r["flag"],) if r["flag"] else "", r["range"] or r["own"], r["source"]])
        lay.note(said["results"], 7.5)
        if any(r["range"].endswith("(settings)") for r in rows):
            lay.note(summary.SETTINGS_NOTE, 7.5)
        if s["charts"] or s["missing"]:
            lay.heading(f"History, {s['span']['label'].lower()} to {day}", len(s["charts"]))
            summary._charts(lay, s["charts"], said.get("charts"), cols=CHART_COLS, h=CHART_H, mark=s["day"], least=1, num=stored)
            for name in s["missing"]:
                lay.note(f"No results of {name} in this span.", 8.5, INK)
        summary.footer(doc)
        return doc.output()


def filename(profile_name, day):
    return f"lab-results-{summary.slug(profile_name)}-{day}.pdf"
