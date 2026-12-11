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
- Tracking prior authorisations, grievances about care quality, or a Medicare appeal's later levels (ALJ, Council).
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
| `level` | claim: `internal` (first), `internal2` (second), `external` (external review); bill: `provider` (with the provider's billing office), `independent` (an independent dispute process) | one of these |
| `status` | `drafting`, `sent`, `decided`, `withdrawn` | |
| `outcome` | when decided: `approved`, `partly`, `upheld` (the denial stands) | |
| `denied` | the day of the denial notice (or the bill) | a day within `calendar.WITHIN` |
| `filed` | the day it was sent | |
| `decided` | the day of the decision | |
| `rule` | `aca` or `other` (owner decision 2) | |
| `care` | for `aca`: `before` (care not yet given), `after` (care given), `urgent` | |
| `days` | for `other`: days to file, days to decide (each optional, 1-365) | |
| `amount` | the amount in question (default: the claim's share, or the bill's amount) | `costplan.amount` |
| `ref` | the plan's or provider's reference for the appeal | ≤ 100 |
| `note` | the person's own words | ≤ 2000 |
| `docs` | `[document event key]`, the letters linked | ≤ 50 |
| `show` | `{user id: true}` whose calendar feed shows its words (as #1194) | |

At most 500 appeals a profile. The claim and bill are links, not copies: what Costs shows of them is read from the
records each time.

### 5.2 Dates worked out

`appeals.dates(body)` gives facts, each with the rule that gave it:

- **File by** (status `drafting`): for `aca`, `internal` → `denied` + 180 days; `external` → `denied` (of the final
  internal decision) + 4 months (`calendar.add_months`); `internal2` → none unless typed (plans differ); for `other`,
  `denied` + its days to file.
- **Decision due** (status `sent`): for `aca`, internal levels → `filed` + 30 days (`before`), 60 days (`after`), or 72
  hours (`urgent`, shown as a day and "72 hours"); `external` → `filed` + 45 days (72 hours urgent); for `other`,
  `filed` + its days to decide.
- **Next level by** (decided, `upheld`): for `aca`, an `internal` upheld → external review by decision + 4 months.
- For a bill dispute, only the `other` rule (the person's own days) or no dates: there's no general rule to name.

The page says each as "File by Aug 30 (180 days from the denial: the US plan rule you picked)" and, past it, "Past the
date the rule you picked gives". Where the rule is picked, once: "These are the usual US rules for plans under the
Affordable Care Act. Your plan's letter gives your own dates: if they differ, pick Your own days." No other wording
judges anything (designer's call: the same stance as records requests, `rec_requests.py:7-8`).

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
  Level          (•) First appeal  ( ) Second appeal  ( ) External review
  Status         Drafting ▾      Outcome (when decided) ▾
  Denial notice  [2026-03-03]    Sent [          ]    Decided [          ]
  Deadlines by   (•) US plan rules (Affordable Care Act)  ( ) Your own days: file within [ ] decide within [ ]
  The care       (•) Already given  ( ) Not yet given  ( ) Urgent
  In question    [$1,240.00]     Plan's reference [        ]
  Note           [                                      ]
  [Save]  [Cancel]  [Remove this appeal]
```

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
cases: a Sent date before the denial is refused with its message announced and focus moved to it.

## 8. Slices (one PR each, after Documents slice 3)

1. **Appeals of claims** (step APL): table, `appeals.py`, routes, records' `appeals`, the claim drawer's section and
   form, the Kind Appeal and document links, export and restore. *Done when* 7's server tests for claims pass, a viewer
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
   - Pick: ACA plus own days.

Everything else marked "(designer's call)" above is decided here.
