# Claim appeals and bill disputes (design)

2026-12-11, on `dev` at 1597a641 (schema 63). Builds on Costs (claims, bills #1128, plan years #1127) and on Documents
(2026-12-11-documents-design.md: the catalogue and its fixed Kind list, which gains **Appeal**). One schema step, called
**APL** here: the next free step when it lands, after Documents' DOC-2 (reviewer: no fixed number; order in 2026-12-11-0.4.0-overview.md).

## 1. Intent and why

For the person, or the family member helping them, who is fighting a denied claim or a wrong bill. A denial is common
(the claims importers mark "Denied", "Provider denied", and denied lines: `server/importers/_fhir_claims.py:20-22`,
`:72-80`), and an appeal runs for months: the denial letter, the appeal letter sent, a deadline to file, the plan's
deadline to decide, a decision letter, perhaps a second level or an external review. Today Sanguity shows the denial
and nothing after it:

- The Claims view flags denied claims (`www/js/costs.js:174`, `isDenied`; "Denied only", `:295-310`) and the claim's
  drawer shows the status and denied lines with a general note (`www/js/drawer.js:740-748`). There's nowhere to say
  "I appealed this on April 2", nor any date to keep.
- The letters are documents with no link to the claim they're about. Bills link to a claim and a file
  (`server/costplan.py:258-360`, `cost_bills`), but a bill can't say it's disputed.
- Records requests (#1133, `server/rec_requests.py`) already do the same job for a different letter: who, when, a rule
  picked, a due date worked out, a calendar feed entry, a status. Appeals follow that pattern.

## 2. Goals, non-goals, anti-goals

**Goals**

- An **appeal** of a claim (to the insurer) or a **dispute** of a provider's bill, kept on the profile: its level, its
  status, its dates (denial, filed, decision due, decided, next-level deadline), the amount in question, a note, and
  its documents.
- A Documents **Kind "Appeal"** for the letters, each linked to its appeal (and so to the claim it disputes).
- Shown in **Costs**: on the claim's row and drawer, on the bill's row, and as an **Appeals** card listing open ones
  with the next date; in the calendar feed on the dates that matter.
- Deadlines counted from a rule the person picked (as records requests do), always "the rule you picked", never "the
  law says".

**Non-goals**

- Sending anything: no e-mail, fax or portal submission. Nothing leaves the server.
- Reading a denial reason or a decision out of a letter's text.
- Tracking prior authorisations or grievances about care quality. (A Medicare appeal's later levels, ALJ to court,
  are in: their filing dates come from the Medicare rules, 5.2; owner 2026-12-11.)
- Medicare's fast appeals run by a Quality Improvement Organization when a hospital stay or covered services end
  (42 CFR 405.1200-405.1206, 422.620-422.626): their clocks run in hours from a notice given at discharge, so there's no
  date for the app to work out; Your own days covers them (owner 2026-12-11).
- Amount-in-controversy minimums: the app neither checks nor shows a figure (5.2).
- Changing a claim's amounts or status: an approved appeal shows up when the insurer's corrected claim is imported
  (a FHIR EOB's replacement, status "Replaced", `_fhir_claims.py:24-27`).

**Anti-goals**

- **Advice.** No "you should appeal", no chance of winning, no reason suggested, no reading of what the plan "must"
  cover. The page says facts and the dates of the rule the person picked.
- A deadline shown as certain when it's only a rule's default: every worked-out date names its rule; the plan's own
  letter is what counts and the page says so once, where the rule is picked.
- An appeal lost when its claim's import is undone or pulled again (it's the profile's, found by the claim's key).
- An appeal's words (the provider, the note, the reason) on disk in clear, in the activity log or in a calendar
  feed's default text.

## 3. How it works today

- **Claims** are `claim` events with a `claim` detail (insurer, kind, provider, claimId, billed, paid, owe, status,
  lines with `denied`, network) and a Costs row `{d, billed, paid, owe, ded, status, cat, prov, title}`
  (`_fhir_claims.py` docstring, `_claims.py`). Found by key: `edits.marked_keys` (`server/edits.py:122-130`).
- **Bills** (`cost_bills`, schema 52, `db.py:1287-1297`; `costplan.check_bill`, `:277`; `lined_up`, `:322`) name their
  claim and file by keys, body encrypted, `created_by/created_name/created/changed_*` plain; routes in
  `server/routes_costs.py` (editor writes, logged as `edit` action `cost` with `{"of", "change"}`).
- **Costs page** (`www/js/costs.js`): three views (`COST_VIEWS`, `:12`: Summary, Claims, Payments and bills), each with
  its figures, a main column and side cards (`.cost-grid`, `:116-127`).
- **Records requests** (`server/rec_requests.py`): `RULES` (`:31`), `due()`, `STATUS`, `feed_events` (`:259-271`, generic
  "Sanguity records request" unless the person shows its words, #1194), listed in the records as `requests`, exported,
  restored; the calendar feed lists them (`server/calendar.py:544-556`).
- **Export** carries what people wrote by `PARTS` (`server/export.py:388`) and puts it back in `restore` (`:629`).

## 4. Approaches considered

- **A. An appeal is the Appeal document's catalogue fields** (claim key, status, dates in `doc_catalog`'s body). Fewest
  parts, but an appeal often has no document yet (drafting, or done by phone), has several (the appeal letter, the
  plan's acknowledgement, the decision), and has levels; and a dispute of a bill isn't a document's property. The
  claim's drawer would have to search documents to find its appeal.
- **B. An appeal is its own record on the profile, linked to its claim or bill and to its documents; the Kind
  "Appeal" marks the letters (recommended, owner decision 1).** One appeal, many letters, no letter needed; Costs reads
  appeals directly; Documents shows each Appeal document's appeal.
- **C. An appeal is a correction (edit) on the claim.** Edits are single changes with Undo, not a record with dates
  and a status over months. Rejected.

## 5. The design

### 5.1 Data (step APL)

```sql
CREATE TABLE claim_appeals(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    body TEXT NOT NULL,                        -- encrypted JSON, below
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_name TEXT NOT NULL,
    created INTEGER NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_name TEXT,
    changed INTEGER);
CREATE INDEX claim_appeals_profile ON claim_appeals(profile_id);
```

As `cost_bills`. Step APL lands after Documents' DOC-2 (whose Kind list it extends); docs/database.md gets its paragraph, its row in
"What is encrypted" and "What a deletion removes"; `atrest.FIELDS` gains `claim_appeals.body`; `PLAIN` the names and
times with why (as `cost_bills`'). The body (`server/appeals.py`, `check(fields)` as `costplan.check_bill`):

| Field | What | Limits |
|---|---|---|
| `of` | `"claim"` or `"bill"` | |
| `claim` | the claim event's key (`edits.key_of`), for `of: claim` | ≤ 4000 characters, as a bill's |
| `bill` | the bill's id, for `of: bill` | an id of this profile's `cost_bills` |
| `level` | claim, by `rule` (owner 2026-12-11): `aca` and `other`: `internal` (first), `internal2` (second), `external` (external review); `medicare`: `redetermination`, `reconsideration` (QIC), `alj`, `council`, `court`; `ma`: `plan` (the plan's reconsideration), `ire`, `alj`, `council`, `court`; `partd`: `redetermination`, `ire`, `alj`, `council`, `court`. Bill: `provider` (with the provider's billing office), `independent` (an independent dispute process) | one of the rule's levels |
| `status` | `drafting`, `sent`, `decided`, `withdrawn` | |
| `outcome` | when decided: `approved`, `partly`, `upheld` (the denial stands) | |
| `denied` | the day on the notice this level appeals: the denial (or the bill) at the first level, the previous level's decision after it (owner 2026-12-11) | a day within `calendar.WITHIN` |
| `prev` | the appeal id of the level before, when this one was made with **Next level…** (owner 2026-12-11) | an id of this profile's `claim_appeals` with the same claim, or none |
| `filed` | the day it was sent | |
| `decided` | the day of the decision | |
| `rule` | `aca` (US plan, ACA), `medicare` (Original Medicare, Parts A and B), `ma` (Medicare Advantage, Part C), `partd` (Medicare drug plan, Part D) or `other` (Your own days) (owner decision 2, owner 2026-12-11) | |
| `care` | `aca`: `before` (care not yet given), `after` (care given), `urgent`; `ma`: `before`, `after`, `drug` (a Part B drug), `urgent`; `partd`: `before` (a drug not yet covered), `after` (paying back for a drug bought), `urgent`; none for `medicare` (owner 2026-12-11) | |
| `days` | for `other`: days to file, days to decide (each optional, 1-365) | |
| `amount` | the amount in question (default: the claim's share, or the bill's amount) | `costplan.amount` |
| `ref` | the plan's or provider's reference for the appeal | ≤ 100 |
| `note` | the person's own words | ≤ 2000 |
| `docs` | (owner 2026-12-12: replaced by Documents' linked records, documents design 5.9: each letter is linked to the appeal, reference `{type: "appeal", id}`; this field is dropped) | |
| `show` | `{user id: true}` whose calendar feed shows its words (as #1194) | |

At most 500 appeals a profile. The claim and bill are links, not copies: what Costs shows of them is read from the
records each time.

### 5.2 Dates worked out

`appeals.dates(body)` gives facts, each with the rule that gave it. The rules are a table in `appeals.py` (`RULES`,
as `rec_requests.RULES`): for each rule and level, the days to file, the days to decide for each care choice, and the
level after it. The app works out dates from them and nothing else: it never says whether to appeal, at which level,
or what the outcome may be.

**US plan rules (ACA), `aca`:**

- **File by** (status `drafting`): `internal` → `denied` + 180 days; `external` → `denied` (of the final
  internal decision) + 4 months (`calendar.add_months`); `internal2` → none unless typed (plans differ); for `other`,
  `denied` + its days to file.
- **Decision due** (status `sent`): internal levels → `filed` + 30 days (`before`), 60 days (`after`), or 72
  hours (`urgent`, shown as a day and "72 hours"); `external` → `filed` + 45 days (72 hours urgent); for `other`,
  `filed` + its days to decide.
- **Next level by** (decided, `upheld`): an `internal` upheld → external review by decision + 4 months.
- For a bill dispute, only the `other` rule (the person's own days) or no dates: there's no general rule to name.

**Medicare rules (owner 2026-12-11).** Researched 2026-12-11 from the regulations as of 2026-12-07 (eCFR, title 42)
and Medicare.gov; each row names its source, and the code's `RULES` entry carries the same citation as a comment.
Every Medicare filing limit counts from the day the person *got* the notice, which the rules take to be 5 days after
the notice's date unless shown otherwise; so the app's File by is the notice's date + 5 + the days (an MA plan's
"60 days after receipt" is the "65 days from the date on the notice" Medicare.gov gives). Every decision limit counts
from the day the deciding office *gets* the request; the app counts from `filed` (the day sent), and says so.

*Original Medicare (Parts A and B), `medicare`* (no care choice: the fast appeals at a hospital discharge or when
services end are a non-goal, section 2):

| Level | Who decides | File by | Decision due | Source |
|---|---|---|---|---|
| `redetermination` | the Medicare Administrative Contractor | `denied` (the Medicare Summary Notice or the contractor's letter) + 5 + 120 days | `filed` + 60 days | 42 CFR 405.942(a), 405.950(a) |
| `reconsideration` | a Qualified Independent Contractor (QIC) | redetermination decision + 5 + 180 days | `filed` + 60 days | 405.962(a), 405.970(a) |
| `alj` | an Administrative Law Judge, Office of Medicare Hearings and Appeals | QIC decision + 5 + 60 days | `filed` + 90 days | 405.1002(a), 405.1014(c), 405.1016(a) |
| `council` | the Medicare Appeals Council | ALJ decision + 5 + 60 days | `filed` + 90 days | 405.1102(a), 405.1100(c) |
| `court` | Federal district court | Council decision + 5 + 60 days | none | 405.1130, 405.1136(c) |

*Medicare Advantage (Part C), `ma`* (care: `before` a service or item, `after` it (payment), `drug` a Part B drug,
`urgent`):

| Level | Who decides | File by | Decision due | Source |
|---|---|---|---|---|
| `plan` | the plan (its reconsideration) | `denied` (the plan's organization determination) + 5 + 60 days | `filed` + 30 days (`before`), 60 (`after`), 7 (`drug`), 72 hours (`urgent`) | 42 CFR 422.582(b), 422.590(a)-(c), (e) |
| `ire` | the Independent Review Entity | none: when the plan upholds its denial in whole or in part it sends the case on itself; the page says "Your plan sends this on to independent review" | `filed` (the day the plan's letter says it sent the case) + the same days as `plan` | 422.590(a)(2), (b)(2), (c)(2), 422.592(a); times: Medicare.gov, Medicare health plans |
| `alj` | an Administrative Law Judge | IRE decision + 5 + 60 days | none (designer's call: no fixed number to cite for Part C) | 422.602(b) |
| `council` | the Medicare Appeals Council | ALJ decision + 5 + 60 days | none | 422.608 (applies 405.1102) |
| `court` | Federal district court | Council decision + 5 + 60 days | none | 422.612 (applies 405.1130-405.1136); Medicare.gov |

A plan may take up to 14 more days on a service or item (not a Part B drug, 422.590(f)); the page says "Your plan's
letter says if it takes longer" once, under the date.

*Medicare drug plans (Part D), `partd`* (care: `before` a drug not yet covered, `after` paying back for one bought,
`urgent`; an urgent appeal can't be only about paying back, so `urgent` with `after` is refused):

| Level | Who decides | File by | Decision due | Source |
|---|---|---|---|---|
| `redetermination` | the plan | `denied` (the plan's coverage determination) + 5 + 60 days | `filed` + 7 days (`before`), 14 (`after`), 72 hours (`urgent`) | 42 CFR 423.582(b), 423.590(a), (b), (d) |
| `ire` | the Independent Review Entity | redetermination decision + 5 + 60 days | the same as `redetermination` | 423.600(a), (d) |
| `alj` | an Administrative Law Judge | IRE decision + 5 + 60 days | `filed` + 90 days (10 days `urgent`) | 423.2002(a), (d), 423.2016(a), (b) |
| `council` | the Medicare Appeals Council | ALJ decision + 5 + 60 days | `filed` + 90 days (10 days `urgent`) | 423.2102(a), 423.2100(c), (d) |
| `court` | Federal district court | Council decision + 5 + 60 days | none | Medicare.gov, Medicare drug plans |

(Medicare.gov's drug-plan page says 60 days to ask the IRE; the regulation's 60 days after receipt is what the app
counts, the same as the other levels.)

**Amount in controversy.** An ALJ hearing and a court review need a minimum amount still in question, changed each
year by the medical-care consumer price index (42 CFR 405.1006(b)-(c) for Parts A and B, 422.600 for C, 423.2006 for
D) and published in the Federal Register: for 2026, $200 for an ALJ hearing and $1,960 for court (CMS-4209-N, 90 FR,
2025-12-04, document 2025-21879); for 2027, $200 and $2,000 (CMS-4213-N, 2026-09-16, document 2026-19016). The app
keeps no figure and checks nothing against it: at an `alj` or `court` level the form says once "A hearing and a court
review need a minimum amount in question, set each year; your decision letter gives it." (owner 2026-12-11).

**How levels chain (owner 2026-12-11).** Each level is its own appeal (`level`, `prev`). A decided appeal whose
outcome is `upheld` or `partly`, at a level its rule has a next one for, gives **Next level by**: its `decided` day +
the next level's file-by days (the receipt days included for Medicare), named with the next level ("Ask for a hearing
by Oct 9"). **Next level…** (5.4) makes that next appeal with `denied` = this one's `decided`, so the new appeal's File
by is the same date. The next level's deadline always counts from the previous decision's date, never from the first
denial. Medicare Advantage's `plan` → `ire` has no Next level by (the plan sends it on). `approved` and `withdrawn`
end the chain: no Next level by.

**How a person picks the rule (owner 2026-12-11).** On the appeal, the **Deadlines by** menu (5.4), first in the
form. Its default comes from the insurance card: insurance cards (`insurance.py`, #1137) gain **Appeal rules**
(`appeals` in the plan's body, one of `aca`, `medicare`, `ma`, `partd` or "", no schema step, as #1168's fields; the
card form's menu "US plan (Affordable Care Act) · Original Medicare · Medicare Advantage · Medicare drug plan (Part
D) · Not set"). The appeal form picks the card whose `payers` names the claim's insurer, else the profile's only
current medical card (or pharmacy card, for `partd`); it shows "(from the <card> card)" and the person can change it.
With no card set, the default is US plan (ACA), as before. A bill dispute offers only Your own days or none. Changing
an appeal's rule keeps its dates and refuses a level or care choice the new rule hasn't (the form clears them).

**What the page says.** Each date as "File by Aug 30 (180 days from the denial: the US plan rule you picked)",
"Ask for a reconsideration by Feb 2 (180 days after you got the decision, taken as 5 days after its date: the
Original Medicare rule you picked)", "Decision due by Jun 1 (60 days from when you sent it: the Original Medicare rule
you picked; their count starts when they get it)", and, past it, "Past the date the rule you picked gives". Where the
rule is picked, once: for ACA "These are the usual US rules for plans under the Affordable Care Act. Your plan's
letter gives your own dates: if they differ, pick Your own days."; for a Medicare rule "These are Medicare's rules for
<Original Medicare | Medicare Advantage | drug plans>. The date on your notice is what counts: if it differs, pick
Your own days." No other wording judges anything (designer's call: the same stance as records requests,
`rec_requests.py:7-8`).

**Sources** (read 2026-12-11):

- eCFR, title 42, as of 2026-12-07 (https://www.ecfr.gov/current/title-42): part 405 subpart I (405.942, 405.950,
  405.962, 405.970, 405.1002, 405.1006, 405.1014, 405.1016, 405.1100, 405.1102, 405.1130, 405.1136); part 422
  subpart M (422.582, 422.590, 422.592, 422.602, 422.608, 422.612); part 423 subparts M and U (423.582, 423.590,
  423.600, 423.2002, 423.2006, 423.2016, 423.2100, 423.2102).
- Medicare.gov, Appeals in Original Medicare:
  https://www.medicare.gov/providers-services/claims-appeals-complaints/appeals/original-medicare
- Medicare.gov, Appeals in Medicare health plans:
  https://www.medicare.gov/providers-services/claims-appeals-complaints/appeals/medicare-health-plans
- Medicare.gov, Appeals in Medicare drug plans:
  https://www.medicare.gov/providers-services/claims-appeals-complaints/appeals/drug-plans
- CMS, Original Medicare (fee-for-service) appeals: https://www.cms.gov/medicare/appeals-grievances/fee-for-service
- Federal Register, CY 2026 amount in controversy (2025-21879):
  https://www.federalregister.gov/documents/2025/12/04/2025-21879/medicare-program-medicare-appeals-adjustment-to-the-amount-in-controversy-threshold-amounts-for;
  CY 2027 (2026-19016): https://www.govinfo.gov/content/pkg/FR-2026-09-16/pdf/2026-19016.pdf

When a rule changes, the change is a `RULES` edit with its new citation and a test; the dates of appeals already
saved are worked out again at read, as records requests' are.

### 5.3 Routes

`server/routes_appeals.py`, each with the session dependency and `need()`; each in `tests/test_security_refresh.py`'s
table and docs/security-review.md:

```
GET    /api/profiles/{pid}/appeals              viewer: the appeals as listed (5.4); also in the records as "appeals"
POST   /api/profiles/{pid}/appeals              editor: {of, claim (event id) | bill, level, status, ...} -> 201
PUT    /api/profiles/{pid}/appeals/{id}         editor: the same, changed
DELETE /api/profiles/{pid}/appeals/{id}         editor: removed (its documents stay; their Kind stays Appeal)
PUT    /api/profiles/{pid}/appeals/{id}/docs    editor: {add: [doc ids], remove: [doc ids]}; an added one whose Kind is
                                                the default or Other becomes Appeal (a catalogue change, Documents 5.5)
PUT    /api/profiles/{pid}/appeals/{id}/show    any member: show its words in my own calendar feed, or not (as #1194)
```

The client sends a claim as its event id; the server stores the key (`edits.event_key`), 404 for an event of another
profile or one that isn't a claim. A bill id must be this profile's. Each change moves the records' revision and
answers with `oop` as the bills' routes do (`records.page_reply` where the records change). Logged as `edit` with
action `cost`, `{"of": "appeal", "change": "add" | "change" | "remove" | "docs"}`, never a provider, amount or note.

### 5.4 What a person sees

**The claim's drawer** (`drawer.js`, the claim branch) gains an **Appeal** section under the status:

```
Appeal                                                          [Change…]
  First appeal · Sent Apr 2, 2026 · Decision due by Jun 1, 2026
  (60 days from when you sent it: the US plan rule you picked)
  In question: $1,240.00 · Plan's reference: AP-55120
  Letters: Appeal letter to Blue Shield (Apr 2) · Denial letter (Mar 3)   [+ Link a document]
  Note: Called on Apr 20, they have it.
```

With none: **Appeal this claim…** for owners and editors, on every claim (designer's call: a paid claim's share can be
appealed too), first on a denied one; viewers see the section only when there is one. The general "Provider denied"
note stays.

**The appeal form** (a drawer form, as the bill form on Costs):

```
Appeal of Mercy Hospital · Mar 3, 2026 · $1,240.00 your share
  Deadlines by   [US plan (Affordable Care Act) ▾]   (from the Blue Shield PPO card)
                 US plan (Affordable Care Act) · Original Medicare (Parts A and B) ·
                 Medicare Advantage (Part C) · Medicare drug plan (Part D) · Your own days
                 Your own days: file within [ ] decide within [ ]
  Level          (•) First appeal  ( ) Second appeal  ( ) External review     (the chosen rule's levels)
  Status         Drafting ▾      Outcome (when decided) ▾
  Denial notice  [2026-03-03]    Sent [          ]    Decided [          ]
  The care       (•) Already given  ( ) Not yet given  ( ) Urgent              (the chosen rule's choices)
  In question    [$1,240.00]     Plan's reference [        ]
  Note           [                                      ]
  [Save]  [Cancel]  [Remove this appeal]
```

The rule comes first, since it sets the levels and the care choices below it (owner 2026-12-11). With Original
Medicare the care row is gone; the levels read "Redetermination · Reconsideration (QIC) · Hearing (ALJ) · Appeals
Council · Federal court" (Medicare Advantage: "Plan reconsideration · Independent review · ...", Part D:
"Redetermination · Independent review · ..."). On the Denial notice label at a later level: "Decision you're appealing,
dated". The Denial notice and the other dates are what the person types from the letter; nothing is guessed.

**Next level…** (owner 2026-12-11): a decided appeal whose outcome is `upheld` or `partly`, at a level its rule has a
next one for, offers **Next level…** in the drawer: a new appeal of the same claim, rule and care, its level the next
one, its `denied` the decided day, `prev` this one's id, status Drafting. The drawer lists a claim's appeals oldest
level first, each with its own dates, so the chain reads top to bottom.

**Claims view.** A claim with an appeal shows a chip after its status ("Appeal: sent", "Appeal: approved"), text not
colour alone; "Denied only" becomes a filter menu: All · Denied · Appealed · Denied, not appealed (designer's call).
The side column gains an **Appeals** card when there are any open: each line "Mercy Hospital, Mar 3 · Sent · decision
due by Jun 1", newest date first, each opening its claim's drawer; decided ones under "Decided (4)" folded.

**Payments and bills view.** A bill with a dispute shows its chip, and the bill's form gains **Dispute this bill…**
(the same form, levels `provider` and `independent`, rule Your own days or none).

**Summary view.** The headline counts nothing new. Its figures get one more under More figures: "Open appeals: 2 · $3,100
in question" (arithmetic only).

**Documents.** The Kind list gains **Appeal** (between Insurance and Form or consent). An Appeal document's Details
show "Appeal: First appeal of Mercy Hospital, Mar 3 · Sent" opening the claim's drawer, and offer **Link to an
appeal…** (pick one, or **New appeal for a claim…**, which opens the claim picker: the Claims list as a searchable
`listbox`). Choosing Kind Appeal without an appeal leaves it unlinked, saying "Not linked to an appeal yet".

**Calendar feed** (`calendar.py`): each open appeal on its next date (File by, Decision due, Next level by), all day,
"Sanguity appeal" unless that person ticked Show its words ("Appeal decision due: Mercy Hospital"), as records
requests do (`rec_requests.feed_events`).

**A letter draft** (designer's call, as records requests draft theirs): from the form, **Draft a letter** shows a
plain text the person copies, with the facts only and a blank for their reasons:

```
<name>, member ID <from Insurance cards, if one>
<date>
To: <insurer from the claim>
Re: Appeal of claim <claimId> for services on <date> by <provider>

I am asking for a review of your decision on the claim above, dated <denial day>.
[Your reasons]
Enclosed: <the linked documents' titles>
```

Nothing is kept of the draft; it's made in the browser from what the page has.

### 5.5 Records, export, backup and the rest

- **Records** list them as `appeals: [{id, of, claim (event id, or null when its claim isn't in the records now),
  bill, level, status, outcome, dates..., docs: [event ids found], ...body, by, at, changed, changed_by}]`, worked out
  at assembly as `requests` are; `oop` (`oop.annotate`) adds `appealOpen` counts for the Summary figure.
- **Undo or re-pull:** an appeal finds its claim by key, so a re-pull keeps it; an undone claim leaves it listed with
  "Its claim isn't in the records now" until the claim comes back. A replaced claim (`status: "Replaced"`): the appeal
  follows the claim that replaced it when the replacement names the original (`_fhir_claims`' `related`), else stays on
  the original, shown with "This claim was replaced by a later one" (designer's call).
- **Export everything:** `data.json` `appeals` (`PARTS`), each with `claim` as its key, `bill` as the exported bill's
  `id`, `docs` as keys; `restore` puts them back after `costBills`, mapping exported bill ids to the new ones
  (`restore` already keeps that order for bills and their files). `show` isn't exported (it names this install's
  accounts), as records requests' isn't.
- **Backups** carry the table; **key rotation** re-encrypts `body` (`FIELDS`).
- **Share links:** appeals aren't in any section (the Costs sections show claims; an appeal holds the person's own
  words). A test pins that a link's view has no `appeals`.
- **Demo:** the demo gains one open appeal (sent, decision due within the demo's month) and one decided, with a
  fictional appeal letter document, so Costs and Documents show them; writes refused in demo mode (#1176).
- **Deletion:** a profile's deletion cascades; a bill's removal leaves its dispute listed with "Its bill was removed"
  (designer's call: the dispute's dates and letters are still the person's); an account's deletion sets `created_by`
  NULL as bills do.
- **Household view, diagnostic report:** counts only, never a provider or a note.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A viewer changes an appeal | Writes `need(…, "editor")`; `show` is the caller's own feed choice, as #1194 (any member, only their own entry). |
| An appeal linked to another profile's claim, bill or document | Ids resolved within the profile (event, bill, document), 404 otherwise; stored as keys, so a later id reuse can't move it (ids never reused anyway, schema 39). |
| The note, provider or reference on disk | Body encrypted, in `FIELDS`; the at-rest test greps for a fixture's note. |
| The activity log or a calendar feed says what it's about | Log: action and change only. Feed: "Sanguity appeal" unless the person opted in for their own feed. |
| Advice creeping in | Wording reviewed against the README's line in the browser check's text snapshot; no free text from the app beyond fixed sentences naming the rule. |
| A crafted date or amount | `calendar.within`, `costplan.amount` (finite, ≤ `MAX_AMOUNT`), every text field capped; `check` refuses unknown fields. |
| CSRF | `main.guard` on every non-GET as today. |

## 7. Testing

**Server tests** (`tests/test_appeals.py`):
- `check`: every field's limits; unknown level, status or rule refused; `of: bill` with a claim refused.
- `dates`: ACA internal before/after/urgent, external after an upheld internal, other with and without days; a denial
  on Jan 31 + 4 months; dates past `calendar.WITHIN` refused at save, never a 500 at read (#1214's lesson).
- Medicare `dates` (owner 2026-12-11), one case per table row in 5.2, each asserting the date and the rule named:
  Original Medicare redetermination file by = notice + 125 days, decision due = filed + 60; reconsideration file by =
  decision + 185; ALJ and Council file by = decision + 65, decision due + 90; court file by + 65, no decision due.
  Medicare Advantage `plan` file by = notice + 65; decision due 30 / 60 / 7 days and 72 hours by care; `ire` has no
  file by and the same decision days from `filed`; `alj`, `council`, `court` file by + 65, no decision due. Part D
  redetermination file by = notice + 65, decision due 7 / 14 days and 72 hours; `ire` file by = decision + 65; `alj`
  and `council` + 90 days (10 urgent). A date across a month end and a leap day (notice 2028-02-01 + 125 days).
- Chaining: an `upheld` and a `partly` decision each give Next level by = `decided` + the next level's days and name
  the next level; `approved` and `withdrawn` give none; the last level (`court`) gives none; MA `plan` → `ire` gives
  none; Next level… makes an appeal whose `denied` is the decided day, `prev` the first's id, same rule and care, and
  whose File by equals the first's Next level by.
- `check` per rule: a level or care the rule hasn't refused (`ire` under `medicare`, `drug` under `partd`, any care
  under `medicare`); `partd` `urgent` with `after` refused; `prev` of another claim's or another profile's appeal
  refused (404 for another profile).
- `RULES` pinned: a test lists every rule, level and number with its citation, so a change to a number fails it and
  must change the test with the new source (as records requests' `RULES` test).
- The insurance card's `appeals`: an unknown value refused; kept, exported and restored; the appeal form's default
  from the card whose `payers` names the claim's insurer, else the only medical card, else ACA; old cards without it
  read as "" (`DEFAULTS`).
- Wording: no page text for any rule says "should", "must", "deadline" as a legal fact, or a dollar figure (the
  amount-in-controversy line names none); checked in the browser check's text snapshot.
- Keys: an appeal survives undo and re-import of its claim's import (a FHIR fixture); listed with `claim: null` while
  undone; follows a replacement EOB that names the original.
- Roles: viewer 403 on writes, 200 on GET; another profile 404; `show` changes only the caller's.
- Docs: linking sets Kind Appeal on a default-kind document and leaves a Kind the person set; unlinking leaves the
  Kind.
- Export → import into a new profile: same appeals, bills remapped, docs found by key; `show` not carried.
- Feed: generic summary by default, words only in the opted-in person's feed.
- `test_security_refresh.py`: routes, `FIELDS`, `PLAIN`.

**browser_check part** (412 and 1400 px, doubled type tokens, light and dark, axe): the demo's claim drawer with its
appeal; Appeal this claim… form filled and saved, its deadline line; the Claims view chip and filter; the Appeals card;
a bill's Dispute; Documents' Appeal Details with Link to an appeal; a viewer sees the appeal and no controls. Failure
cases: a Sent date before the denial is refused with its message announced and focus moved to it. With a Medicare
rule (owner 2026-12-11): the form's levels and care choices change with Deadlines by (announced, focus kept on the
menu); a decided Original Medicare redetermination shows Next level by and Next level… makes the reconsideration;
the insurance card form's Appeal rules menu.

## 8. Slices (one PR each, after Documents slice 3)

1. **Appeals of claims** (step APL): table, `appeals.py`, routes, records' `appeals`, the claim drawer's section and
   form, the Kind Appeal and document links, export and restore; `RULES` with ACA and the Medicare rules, Next
   level…, and the insurance card's Appeal rules (owner 2026-12-11). *Done when* 7's server tests for claims pass, a viewer
   can't change one, and the drawer shows the demo's appeal.
2. **Costs views**: the Claims chip and filter, the Appeals card, the Summary figure, the calendar feed, the letter
   draft. *Done when* the browser check passes and the feed test does.
3. **Bill disputes**: Dispute this bill…, the bill's chip, remapping on restore. *Done when* a dispute round-trips export
   and a removed bill leaves its dispute listed.

## 9. Owner decisions

1. **An appeal: its own record linked to its letters, or the fields of an Appeal document?**
   - *Its own record (recommended):* an appeal with no letter yet, or with three, or with levels, is one thing; Costs
     reads it directly; Kind Appeal marks the letters and links them. One table (step APL).
   - *Fields of the Appeal document:* no new table; but an appeal needs a document to exist, several letters make
     several appeals, and a bill dispute can't be expressed.
   - Pick: its own record.
2. **Which deadline rules are built in?**
   - *US plan rules under the Affordable Care Act, plus Your own days (recommended):* the rules most US members' plans
     follow (180 days to appeal; 30/60 days or 72 hours to decide; 4 months to ask for external review), named as "the
     rule you picked", with the plan's letter said to be what counts. Mirrors records requests' HIPAA rule.
   - *Also Medicare's and Medicare Advantage's:* different numbers per level (120 or 65 days to appeal, 60-day
     decisions); more to keep right, for fewer people.
   - *No built-in rules, only dates typed:* no risk of a rule being out of date; the person works each date out.
   - **Pick (owner 2026-12-11): the ACA plan rules plus Medicare's (Original Medicare, Medicare Advantage, Part D),
     plus Your own days.** The Medicare rules are in 5.2 with their sources; the person picks one on the appeal, or
     it comes from the insurance card's Appeal rules (5.2).

Everything else marked "(designer's call)" above is decided here.
