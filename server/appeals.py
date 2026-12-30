"""Appeals of claims (#1673): a person's own record of appealing a claim in the profile's records, one record a level,
each counted to the one date its status looks to by the rule they picked (RULES), its letters linked to it as Documents
links any record ({"type": "appeal", "id"}). The app works dates out from RULES and nothing else: it never says whether
to appeal, at which level, or what the outcome may be; the page says "the rule you picked", never "the law says" (as
records requests, rec_requests.py).

A body (check()): of "claim"; claim, the claim event's key (edits.event_key: found again by it after an undo and a
re-import, annotate); rule, level, status, care, days (rule "other"), outcome (decided), denied / filed / decided
(YYYY-MM-DD), prev (the appeal of the level before, made with Next level...), amount, ref, note. (claim appeals 3) Or of
"bill": a dispute of a provider's bill, by its id (bill; null when an export didn't bring it), its rules BILL_RULES (no
dates, or the person's own days).

One row each in claim_appeals (schema version 75, db.py): the body encrypted; who added or changed it and when, plain.
The records list them as "appeals" (annotate, at assembly); Export everything carries them with each claim as its key.
Each person's own choice to show an appeal's words in their own calendar feed is its show_for (#1194, set_show), never
exported; the feed lists each open appeal on its next date (feed_events, calendar.build).
"""
import json, re
from datetime import date

from . import calendar, costplan, crypto, db as dbm, stale

STATUS = ("drafting", "sent", "decided", "withdrawn")
OUTCOMES = ("approved", "partly", "upheld")
FIELDS = ("of", "claim", "bill", "rule", "level", "status", "care", "days", "outcome", "denied", "filed", "decided", "prev",
          "amount", "ref", "note")
MOST, KEY_MAX, REF_MAX, NOTE_MAX, DAYS_MAX = 500, 4000, 100, 2000, 365
H72, OWN = "72h", "own"   # 72 hours (counted as 3 days on the calendar); the person's own days (rule "other")
RECEIPT = {"medicare": 5, "ma": 5, "partd": 5}   # Medicare's limits count from the day the notice was got: its date + 5
CARE = {"aca": ("before", "after", "urgent"), "medicare": (), "ma": ("before", "after", "drug", "urgent"),
        "partd": ("before", "after", "urgent"), "other": ()}
FIRST = {"aca": "internal", "other": "internal", "medicare": "redetermination", "ma": "plan", "partd": "redetermination"}
# (claim appeals 3) a dispute of a provider's bill (of "bill", design 5.1-5.2): no general rule to name, so no dates
# ("none") or the person's own days ("other"); with the billing office, then an independent dispute process. Apart
# from RULES (its sources' pin), as _rules() picks them
OF = ("claim", "bill")
BILL_RULES = {"none": {"provider": (None, None, "independent"), "independent": (None, None, None)},
              "other": {"provider": (OWN, OWN, "independent"), "independent": (OWN, OWN, None)}}
BILL_FIRST = "provider"
_ACA = {"before": 30, "after": 60, "urgent": H72}
_MA = {"before": 30, "after": 60, "drug": 7, "urgent": H72}
_PD = {"before": 7, "after": 14, "urgent": H72}
_PD_ALJ = {"before": 90, "after": 90, "urgent": 10}
# rule -> level -> (file by: (n, "days" | "months"), OWN or None; decision due: n days, {care: n | H72}, OWN or None;
# the level after it, or None). Each row's source on its line (design 5.2, read 2026-12-11; eCFR title 42 as of
# 2026-12-07). A change is a RULES edit with its new source and test_the_rules_are_pinned_with_their_sources changed.
RULES = {
    "aca": {
        "internal": ((180, "days"), _ACA, "external"),   # 45 CFR 147.136(b)(2)(i): 29 CFR 2560.503-1(h)(3)(i), (i)(2)(i)-(iii)
        "internal2": (None, _ACA, "external"),           # plans differ: no file-by of the rule's own
        "external": ((4, "months"), {"before": 45, "after": 45, "urgent": H72}, None),   # 45 CFR 147.136(c), (d)
    },
    "medicare": {
        "redetermination": ((120, "days"), 60, "reconsideration"),   # 42 CFR 405.942(a), 405.950(a)
        "reconsideration": ((180, "days"), 60, "alj"),               # 42 CFR 405.962(a), 405.970(a)
        "alj": ((60, "days"), 90, "council"),                        # 42 CFR 405.1002(a), 405.1014(c), 405.1016(a)
        "council": ((60, "days"), 90, "court"),                      # 42 CFR 405.1102(a), 405.1100(c)
        "court": ((60, "days"), None, None),                         # 42 CFR 405.1130, 405.1136(c)
    },
    "ma": {
        "plan": ((60, "days"), _MA, "ire"),        # 42 CFR 422.582(b), 422.590(a)-(c), (e)
        "ire": (None, _MA, "alj"),                 # 42 CFR 422.590(a)(2), (b)(2), (c)(2), 422.592(a); Medicare.gov, Medicare health plans
        "alj": ((60, "days"), None, "council"),    # 42 CFR 422.602(b)
        "council": ((60, "days"), None, "court"),  # 42 CFR 422.608 (applies 405.1102)
        "court": ((60, "days"), None, None),       # 42 CFR 422.612 (applies 405.1130-405.1136); Medicare.gov
    },
    "partd": {
        "redetermination": ((60, "days"), _PD, "ire"),   # 42 CFR 423.582(b), 423.590(a), (b), (d)
        "ire": ((60, "days"), _PD, "alj"),               # 42 CFR 423.600(a), (d)
        "alj": ((60, "days"), _PD_ALJ, "council"),       # 42 CFR 423.2002(a), (d), 423.2016(a), (b)
        "council": ((60, "days"), _PD_ALJ, "court"),     # 42 CFR 423.2102(a), 423.2100(c), (d)
        "court": ((60, "days"), None, None),             # Medicare.gov, Medicare drug plans
    },
    "other": {"internal": (OWN, OWN, "external"), "internal2": (OWN, OWN, "external"), "external": (OWN, OWN, None)},
}
RULE_SAID = {"aca": "the US plan rule you picked", "medicare": "the Original Medicare rule you picked",
             "ma": "the Medicare Advantage rule you picked", "partd": "the Medicare drug plan rule you picked",
             "other": "your own days"}
NEXT_LEAD = {"external": "Ask for external review by", "reconsideration": "Ask for a reconsideration by",
             "ire": "Ask for independent review by", "alj": "Ask for a hearing by",
             "council": "Ask the Appeals Council to review it by", "court": "Ask a federal court to review it by",
             "independent": "Ask for an independent dispute review by"}   # (claim appeals 3) a bill's dispute
FILE_BY, DUE_BY = "File by", "Decision due by"
PLAN_SENDS = "Your plan sends this on to independent review"
# (claim appeals 2) the calendar feed: each open appeal on its next date, "Sanguity appeal" unless the feed's own person
# chose its words (#1194, show_for), and only in a full feed (#1570)
GENERIC = "Sanguity appeal"
FEED_SAID = {"file": "Appeal file-by date", "decide": "Appeal decision due", "next": "Appeal next-level date"}
FEED_DESC = "A date from the rule picked for an appeal of a claim or a dispute of a bill. Details are in Sanguity."
NO_CLAIM = "There's no such claim in this profile's records."
NO_APPEAL = "There's no such appeal in this profile."
NO_PREV = "The appeal before this one isn't one Sanguity keeps."
SAY_CLAIM = "Say which claim this appeal is of."
RULE_WORDS = "Pick the rules for the dates: US plan, Original Medicare, Medicare Advantage, Medicare drug plan or your own days."
MOST_SAID = f"A profile keeps at most {MOST} appeals."
LOAD_PAST = (f"A profile keeps at most {MOST} appeals, and this export would bring it past that. Remove some appeals here or "
             "in the profile it came from, then load it again.")   # (export.restore, as costplan's plan years and bills)
OWN_DAYS = f"Give your own days as whole numbers from 1 to {DAYS_MAX}."
# (claim appeals 3) a dispute of a provider's bill
OF_WORDS = "An appeal is of a claim or a bill."
BILL_NO_CLAIM = "A dispute of a bill names no claim."
CLAIM_NO_BILL = "An appeal of a claim names no bill."
SAY_BILL = "Say which bill this dispute is of."
NO_BILL = "There's no such bill in this profile."
BILL_RULE_WORDS = "Pick the dates for a dispute of a bill: none, or your own days."
NO_PREV_BILL = "The dispute before this one is of another bill."
FEED_SAID_BILL = {"file": "Bill dispute file-by date", "decide": "Bill dispute decision due", "next": "Bill dispute next-level date"}
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class AppealError(ValueError):
    """Refused, in words a person reads (400). field: the appeal's form's field they're about, where they name one
    (appeals.js; the answer's code is then appeal_field)."""

    def __init__(self, words, field=None):
        super().__init__(words)
        self.field = field


class NotHere(AppealError):
    """What it names isn't this profile's (404)."""


def _day(v, what, field):
    if v is None or v == "":
        return None
    if not isinstance(v, str) or not _DAY.match(v):
        raise AppealError(f"Give the {what} as a date (YYYY-MM-DD).", field)
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise AppealError(f"The {what} isn't a day on the calendar.", field) from None
    if not calendar.within(d):
        raise AppealError(f"Give the {what} as a day {calendar.WITHIN}.", field)
    return d


def _text(v, limit, what, field):
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise AppealError(f"The {what} is text.", field)
    v = v.strip()
    if len(v) > limit:
        raise AppealError(f"The {what} is at most {limit:,} characters.", field)
    return v or None


def _days(v):
    if v is None:
        return {"file": None, "decide": None}
    if not isinstance(v, dict) or set(v) - {"file", "decide"}:
        raise AppealError(OWN_DAYS, "days_file")
    out = {}
    for k in ("file", "decide"):
        n = v.get(k)
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= DAYS_MAX):
            raise AppealError(OWN_DAYS, "days_file")
        out[k] = n
    return out


def check(f):
    """The appeal as kept, checked, every field there (None where not given), or AppealError saying what's wrong. Its
    claim is a key here (the route makes it from the event id the page sends)."""
    if not isinstance(f, dict):
        raise AppealError("There's nothing to save.")
    for k in f:
        if k not in FIELDS:
            raise AppealError(f"An appeal keeps no “{k}”.")
    of = f.get("of") or "claim"
    if not isinstance(of, str) or of not in OF:
        raise AppealError(OF_WORDS)
    claim = bill = None
    if of == "bill":   # (claim appeals 3) a dispute of a provider's bill: its id (the route holds it to the profile's), no claim, no care
        if f.get("claim") is not None:
            raise AppealError(BILL_NO_CLAIM)
        bill = f.get("bill")
        if bill is not None and (isinstance(bill, bool) or not isinstance(bill, int) or not 1 <= bill < 2 ** 63):
            raise AppealError(SAY_BILL)
        rule = f.get("rule") or "none"
        if not isinstance(rule, str) or rule not in BILL_RULES:
            raise AppealError(BILL_RULE_WORDS)
        level = f.get("level") or BILL_FIRST
        if not isinstance(level, str) or level not in BILL_RULES[rule]:
            raise AppealError("Pick a level the rule you picked has.", "level")
        if f.get("care") is not None:
            raise AppealError("The rule you picked has no choice of care.", "care")
        care, notice = None, "bill's date"
    else:
        if f.get("bill") is not None:
            raise AppealError(CLAIM_NO_BILL)
        claim = f.get("claim")
        if not isinstance(claim, str) or not claim.strip() or len(claim) > KEY_MAX:
            raise AppealError(SAY_CLAIM)
        rule = f.get("rule") or "aca"
        if not isinstance(rule, str) or rule not in RULES:
            raise AppealError(RULE_WORDS, "rule")
        level = f.get("level") or FIRST[rule]
        if not isinstance(level, str) or level not in RULES[rule]:
            raise AppealError("Pick a level the rule you picked has.", "level")
    status = f.get("status") or "drafting"
    if not isinstance(status, str) or status not in STATUS:
        raise AppealError("The status is drafting, sent, decided or withdrawn.", "status")
    if of == "claim":
        care = f.get("care") or None
        if CARE[rule] and care is None:
            raise AppealError("Pick what the care is.", "care")
        if care is not None and not CARE[rule]:
            raise AppealError("The rule you picked has no choice of care.", "care")
        if care is not None and (not isinstance(care, str) or care not in CARE[rule]):
            raise AppealError("Pick a choice of care the rule you picked has.", "care")
        notice = "denial notice's date"
    denied = _day(f.get("denied"), notice, "denied")
    filed = _day(f.get("filed"), "day it was sent", "filed")
    decided = _day(f.get("decided"), "decision's date", "decided")
    if status in ("sent", "decided") and filed is None:
        raise AppealError("Give the day it was sent.", "filed")
    if filed and denied and filed < denied:
        raise AppealError(f"The day it was sent is before the {notice}.", "filed")
    if status == "decided" and decided is None:
        raise AppealError("Give the decision's date.", "decided")
    if decided and filed and decided < filed:
        raise AppealError("The decision's date is before the day it was sent.", "decided")
    outcome = None
    if status == "decided":
        outcome = f.get("outcome")
        if not outcome:
            raise AppealError("Say what was decided.", "outcome")
        if not isinstance(outcome, str) or outcome not in OUTCOMES:
            raise AppealError("The outcome is approved, partly approved or upheld.", "outcome")
    prev = f.get("prev")
    if prev is not None and (isinstance(prev, bool) or not isinstance(prev, int) or prev < 1):
        raise AppealError(NO_PREV)
    try:
        amount = costplan.amount(f.get("amount"), "amount in question", optional=True)
    except costplan.PlanError as x:
        raise AppealError(str(x), "amount") from None
    ref, note = _text(f.get("ref"), REF_MAX, "plan's reference", "ref"), _text(f.get("note"), NOTE_MAX, "note", "note")
    days = _days(f.get("days")) if rule == "other" else None
    iso = lambda d: d.isoformat() if d else None   # noqa: E731
    head = {"of": "bill", "bill": bill} if of == "bill" else {"of": "claim", "claim": claim}
    return {**head, "rule": rule, "level": level, "status": status, "care": care, "days": days,
            "outcome": outcome, "denied": iso(denied), "filed": iso(filed), "decided": iso(decided), "prev": prev,
            "amount": amount, "ref": ref, "note": note}


def _rules(b):
    return BILL_RULES if b.get("of") == "bill" else RULES


def _first(b):
    return BILL_FIRST if b.get("of") == "bill" else FIRST[b["rule"]]


def next_level(b):
    """The level after a decided appeal whose outcome is upheld or partly, where its rule has one, else None."""
    if b["status"] != "decided" or b.get("outcome") not in ("upheld", "partly"):
        return None
    return _rules(b)[b["rule"]][b["level"]][2]


def _file_by(b, level, frm, src):
    rule = b["rule"]
    spec = _rules(b)[rule][level][0]
    if spec == OWN:
        n = (b.get("days") or {}).get("file")
        spec = (n, "days") if n else None
    if spec is None:
        return None
    n, unit = spec
    if rule in RECEIPT:
        return (calendar.capped(calendar.add, frm, n + RECEIPT[rule], "days"),
                f"{n} days after you got the {src}, taken as {RECEIPT[rule]} days after its date: {RULE_SAID[rule]}")
    return calendar.capped(calendar.add, frm, n, unit), f"{n} {unit} from the {src}: {RULE_SAID[rule]}"


def _decide_by(b):
    rule, level = b["rule"], b["level"]
    spec = _rules(b)[rule][level][1]
    if spec == OWN:
        spec = (b.get("days") or {}).get("decide")
    if isinstance(spec, dict):
        spec = spec.get(b.get("care"))
    if not spec:
        return None
    n = 3 if spec == H72 else spec
    sent = "from when your plan sent it on" if (rule, level) == ("ma", "ire") else "from when you sent it"
    why = f"{'72 hours' if spec == H72 else f'{n} days'} {sent}: {RULE_SAID[rule]}"
    if rule in RECEIPT:
        why += "; their count starts when they get it"
    return calendar.capped(calendar.add, date.fromisoformat(b["filed"]), n, "days"), why


def due(b):
    """The one date the appeal's status looks to, with the rule that gave it, or None: drafting, File by (from the
    notice's date); sent, Decision due by (from the day sent); decided upheld or partly at a level with a next one, the
    next level's file-by (from the decision's date), led by what that step is. Worked out from RULES at each read; a
    day past the calendar reads as its last day (calendar.capped), never an error.
    -> {"what": "file" | "decide" | "next", "day": "YYYY-MM-DD" | None, "lead", "why"}"""
    status, rule, level = b["status"], b["rule"], b["level"]
    if status == "drafting":
        if (rule, level) == ("ma", "ire"):
            return {"what": "file", "day": None, "lead": PLAN_SENDS, "why": ""}
        got = b.get("denied") and _file_by(b, level, date.fromisoformat(b["denied"]),
                                            ("bill" if b.get("of") == "bill" else "denial") if level == _first(b) else "decision")
        what, lead = "file", FILE_BY
    elif status == "sent":
        got, what, lead = b.get("filed") and _decide_by(b), "decide", DUE_BY
    elif (nxt := next_level(b)):
        if (rule, level) == ("ma", "plan"):
            return {"what": "next", "day": None, "lead": PLAN_SENDS, "why": ""}
        got, what, lead = _file_by(b, nxt, date.fromisoformat(b["decided"]), "decision"), "next", NEXT_LEAD[nxt]
    else:
        return None
    return {"what": what, "day": got[0].isoformat(), "lead": lead, "why": got[1]} if got else None


# ---------------------------------------------------------------- kept

def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _rows(db, pid):
    return [(r, json.loads(crypto.dec(r["body"]))) for r in db.execute(
        "SELECT id, body, created_name, created, changed_name, changed FROM claim_appeals WHERE profile_id=? ORDER BY id", (pid,))]


def get(db, pid, aid):
    """The profile's appeal aid as kept (check()'s body), or None."""
    r = db.execute("SELECT body FROM claim_appeals WHERE id=? AND profile_id=?", (aid, pid)).fetchone()
    return json.loads(crypto.dec(r["body"])) if r else None


def count(db, pid):
    return db.execute("SELECT COUNT(*) FROM claim_appeals WHERE profile_id=?", (pid,)).fetchone()[0]


def any_(db, pid):
    return db.execute("SELECT 1 FROM claim_appeals WHERE profile_id=? LIMIT 1", (pid,)).fetchone() is not None


def add(db, pid, who, body):
    """A new appeal (check()'d; call inside a transaction), within MOST. who: the session's row. -> its id"""
    from . import records
    if count(db, pid) >= MOST:
        raise AppealError(MOST_SAID)
    aid = db.execute("INSERT INTO claim_appeals(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                     (pid, _enc(body), who["id"], who["username"], dbm.now())).lastrowid
    records._bump(db, pid)
    return aid


def change(db, pid, who, aid, body):
    """Appeal aid's body replaced by body (check()'d; call inside a transaction)."""
    from . import records
    was = get(db, pid, aid)
    if was and was.get("show_for"):   # (claim appeals 2) each person's feed choice is their own (set_show): a change keeps it
        body = {**body, "show_for": was["show_for"]}
    db.execute("UPDATE claim_appeals SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_enc(body), who["id"], who["username"], dbm.now(), aid, pid))
    records._bump(db, pid)


def with_choice(db, pid, who, body, show, others=None, was=None):
    """(#1194) body with show_for as who's choice for their own feed leaves it (calendar.keep_words_choice): show
    True or False, who's own; others False, an owner's end of everyone else's. None left: no show_for at all."""
    b = calendar.keep_words_choice(db, pid, who, {**body, "show": show, **({} if others is None else {"show_others": others})}, was)
    if not b["show_for"]:
        b.pop("show_for")
    return b


def set_show(db, pid, who, aid, show, others=None):
    """(claim appeals 2) who's own choice of whether appeal aid's words show in their own calendar feed (call inside a
    transaction). Who changed the appeal and when stay as they were. -> "others" when an owner's others False ended
    someone else's choice, True when it changed anything else (written, the records' revision moved), False when it
    was so already; NotHere with no such appeal."""
    from . import records
    was = get(db, pid, aid)
    if was is None:
        raise NotHere(NO_APPEAL)
    b = with_choice(db, pid, who, was, show, others, was)
    if b.get("show_for") == was.get("show_for"):
        return False
    db.execute("UPDATE claim_appeals SET body=? WHERE id=? AND profile_id=?", (_enc(b), aid, pid))
    records._bump(db, pid)
    if others is False:   # (the log's words) anyone's choice that would have stayed but for this
        theirs = lambda x: [p for p in x.get("show_for") or [] if p["id"] != who["id"]]   # noqa: E731
        if theirs(with_choice(db, pid, who, was, show, None, was)) and not theirs(b):
            return "others"
    return True


def feed_events(db, pid, uid):
    """(claim appeals 2) The appeals the calendar feed of person uid lists (as rec_requests.feed_events): each one's
    next date (due(): File by, Decision due by, the next level's), all day; none with no date, and not a decided one
    whose next level is here (that one has its own date). [{ident, day (a date), words, summary}]: what the date is
    and who the claim or the bill was from only when uid chose them (#1194; uid None, no one's: never), else GENERIC. Never its
    note, reference, amount, rule or level. Who the claims were from is read (records' entry) only for words."""
    rows = _rows(db, pid)
    after = {b.get("prev") for _, b in rows}
    provs, out = None, []
    for r, b in rows:
        d = due(b)
        if not d or not d["day"] or (b["status"] == "decided" and r["id"] in after):
            continue
        words = uid is not None and any(p.get("id") == uid for p in calendar.words_for(b))
        if words and provs is None:
            from . import records
            provs = records.appeal_providers(db, pid)
        prov = (provs or {}).get(r["id"]) if words else None
        out.append({"ident": f"appeal|{r['id']}", "day": date.fromisoformat(d["day"]), "words": words,
                    "summary": ((FEED_SAID_BILL if b.get("of") == "bill" else FEED_SAID)[d["what"]] + (f": {prov}" if prov else ""))
                    if words else GENERIC})   # (claim appeals 3) a dispute's own words
    return out


def remove(db, pid, aid):
    """-> what it was, or None. Its links to documents go with it; the documents and their Kind stay."""
    from . import doccat, records
    was = get(db, pid, aid)
    if was is not None:
        db.execute("DELETE FROM claim_appeals WHERE id=? AND profile_id=?", (aid, pid))
        doccat.drop_links(db, pid, ref={"type": "appeal", "id": aid})
        records._bump(db, pid)
    return was


def move_keys(db, pid, moves, left=None):
    """The profile's appeals whose claim is a key of moves ({old key: new key}, as edits.follow_rebuild and
    records.rekey_stamped move corrections) kept under the new key, so each finds its claim again. Who changed it and
    when stay as they were. With `left` (a list), a row that can't be read or moved is named there and the rest go on;
    else the error is raised. Call inside the transaction that moves the corrections. -> how many moved"""
    from . import records
    moves = {k: v for k, v in (moves or {}).items() if isinstance(k, str) and isinstance(v, str) and v.strip() and k != v}
    if not moves:
        return 0
    n = 0
    for r in db.execute("SELECT id, body FROM claim_appeals WHERE profile_id=?", (pid,)).fetchall():
        try:
            b = json.loads(crypto.dec(r["body"]))
            if isinstance(b, dict) and isinstance(b.get("claim"), str) and b["claim"] in moves:
                db.execute("UPDATE claim_appeals SET body=? WHERE id=?", (_enc({**b, "claim": moves[b["claim"]]}), r["id"]))
                n += 1
        except Exception:   # weakened: re-raised unless a re-key collects it in `left`, as corrections are
            if left is None:
                raise
            left.append(f"appeal {r['id']}")
    if n:
        records._bump(db, pid)
    return n


def check_prev(db, pid, b, aid=None):
    """b's prev (the appeal of the level before): this profile's, of the same claim (a dispute: of the same bill), not
    itself (aid: the appeal b is of, for a change)."""
    p = b.get("prev")
    if p is None:
        return
    if p == aid:
        raise AppealError("An appeal can't come before itself.")
    was = get(db, pid, p) if p < 2 ** 63 else None
    if was is None:
        raise NotHere(NO_PREV)
    if subject(was) != subject(b):
        raise AppealError(NO_PREV_BILL if b.get("of") == "bill" else "The appeal before this one is of another claim.")


def rejoin(db, pid, old, aid, body):
    """(a Remove's Undo) The level after an appeal that was removed names it as the one before again: old, the id it had,
    which no other gets, now aid. Only of the same claim or bill, and never away from one still here. Who changed that one
    and when stay as they were. Call inside the add's transaction."""
    if not 1 <= old < 2 ** 63 or get(db, pid, old) is not None:
        return
    for r, b in _rows(db, pid):
        if b.get("prev") == old and r["id"] != aid and subject(b) == subject(body):
            db.execute("UPDATE claim_appeals SET body=? WHERE id=? AND profile_id=?", (_enc({**b, "prev": aid}), r["id"], pid))


def claim_key(db, pid, eid):
    """The key of the profile's claim event eid (one with a cost row), as kept; NotHere when it isn't one."""
    from . import edits
    if isinstance(eid, bool) or not isinstance(eid, int) or not 1 <= eid < 2 ** 63 or db.execute(
            "SELECT 1 FROM events WHERE id=? AND profile_id=? AND cost IS NOT NULL", (eid, pid)).fetchone() is None:
        raise NotHere(NO_CLAIM)
    return edits.event_key(db, pid, eid)


def subject(b):
    """(claim appeals 3) What an appeal is of: ("claim", its key) or ("bill", its id; None when an export didn't bring it)."""
    return ("bill", b.get("bill")) if b.get("of") == "bill" else ("claim", b.get("claim"))


def bill_here(db, pid, bid):
    """(claim appeals 3) NotHere unless bid is one of the profile's bills (cost_bills)."""
    if isinstance(bid, bool) or not isinstance(bid, int) or not 1 <= bid < 2 ** 63 or db.execute(
            "SELECT 1 FROM cost_bills WHERE id=? AND profile_id=?", (bid, pid)).fetchone() is None:
        raise NotHere(NO_BILL)


def _shown(r, b, eid, flags, listed):
    return {"id": r["id"], **{k: v for k, v in b.items() if k != "claim"}, "claim": eid, **flags,
            "prev": b.get("prev") if b.get("prev") in listed else None, "due": due(b), "next_level": next_level(b),
            "by": r["created_name"], "at": r["created"], "changed": r["changed"], "changed_by": r["changed_name"],
            "rev": stale.rev(r)}   # (#1563) its version, sent back with a change


def annotate(db, pid, data):
    """(records._assemble, before IDENT goes) The profile's appeals as data["appeals"], each with claim, the event id of
    the claim found by the key kept (edits.marked_keys: as imported, whatever changed it since), or None while no claim
    in the records has it (an undo, say); a claim the import marks Replaced followed to the claim that replaced it
    (followed) when that one is here, else said (replaced). (claim appeals 3) A dispute of a bill with bill, the id it
    names while that bill is here (data["oop"]["bills"], oop.annotate ran first), else None and billGone (a removed
    bill: its id kept, never another's). No appeals: nothing more is read."""
    rows = _rows(db, pid)
    if not rows:
        return
    from . import edits
    costed = {r[0] for r in db.execute("SELECT id FROM events WHERE profile_id=? AND cost IS NOT NULL", (pid,))}
    details, by_key, live = data.get("details") or {}, {}, {}
    for e in data.get("events") or []:
        eid = e.get("id") if isinstance(e, dict) else None
        if not isinstance(eid, int):
            continue
        d = details.get(str(eid))
        d = d if isinstance(d, dict) else {}
        if eid not in costed and d.get("type") != "claim":
            continue
        for k in edits.marked_keys(e):
            by_key.setdefault(k, eid)
        if isinstance(d.get("claimId"), str) and d["claimId"] and d.get("status") != "Replaced":
            live.setdefault(d["claimId"], eid)
    listed, out = {r["id"] for r, _ in rows}, []
    bills = {x.get("id") for x in ((data.get("oop") or {}).get("bills") or []) if isinstance(x, dict)}   # (claim appeals 3) the bills here (oop.annotate ran first)
    for r, b in rows:
        if b.get("of") == "bill":   # (claim appeals 3) a dispute: its bill by its id, or none now (removed: the id kept, never reused)
            here = b.get("bill") in bills
            out.append({**_shown(r, b, None, {} if here else {"billGone": True}, listed), "bill": b.get("bill") if here else None})
            continue
        eid, flags = by_key.get(b.get("claim")), {}
        d = details.get(str(eid)) if eid is not None else None
        if isinstance(d, dict) and d.get("status") == "Replaced":
            later = live.get(d.get("replacedBy")) if isinstance(d.get("replacedBy"), str) else None
            eid, flags = (later, {"followed": True}) if later is not None else (eid, {"replaced": True})
        out.append(_shown(r, b, eid, flags, listed))
    data["appeals"] = out


def claim_providers(data):
    """(claim appeals 2, records._entry) {appeal id: who its claim was from}, as the page says it (appeals.js
    aplProvider): the claim's Costs row's provider, else its details'; none for an appeal whose claim isn't in the
    records now. (claim appeals 3) Or a dispute's bill's provider (appeals.js aplWho), none once its bill is removed.
    Of annotate's data["appeals"]."""
    costs = {c.get("id"): c for c in data.get("costs") or [] if isinstance(c, dict)}
    bills = {x.get("id"): x for x in ((data.get("oop") or {}).get("bills") or []) if isinstance(x, dict)}
    details, out = data.get("details") or {}, {}
    for a in data.get("appeals") or []:
        if a.get("of") == "bill":
            p = str((bills.get(a.get("bill")) or {}).get("provider") or "").strip() if a.get("bill") is not None else ""
            out.update({a["id"]: p} if p else {})
            continue
        eid = a.get("claim")
        if eid is None:
            continue
        d = details.get(str(eid))
        p = str((costs.get(eid) or {}).get("prov") or (d.get("provider") if isinstance(d, dict) else "") or "").strip()
        if p:
            out[a["id"]] = p
    return out


def for_export(db, pid):
    """The appeals as kept, for Export everything (the records' raw "appeals"): each body with its claim's key, its id
    (what a document link and a later level's prev name it by) and who wrote it when; never who chose its words for
    their feed (show_for: this install's accounts)."""
    return [{"id": r["id"], **{k: v for k, v in b.items() if k != "show_for"}, "by": r["created_name"], "at": r["created"], "changed": r["changed"],
             "changed_by": r["changed_name"]} for r, b in _rows(db, pid)]


def from_export(x):
    """An appeal an export lists (for_export's), as kept here, or ValueError (AppealError is one)."""
    if not isinstance(x, dict):
        raise ValueError("it isn't an object")
    return check({k: v for k, v in x.items() if k not in ("id", "by", "at", "changed", "changed_by", "show_for")})
