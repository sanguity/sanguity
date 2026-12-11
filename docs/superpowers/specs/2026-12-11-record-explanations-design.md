# Explain what records mean (#1520): design

Status: design for 0.4.0, waiting for the owner's decisions (section 9). No schema step (section 5.1).

## 1. Intent and why

**Who it's for.** The person whose records these are, and family members who look after them. They read "MCHC
33.1 g/dL", "eGFR >60", "CBC W/ AUTO DIFF", "◆ Flagged", "range from settings", "Plan paid", "Out-of-pocket max",
and they can't tell what the test is, why it was done, or what the words around it mean.

**What's there today.**

- #163 added a "What is this test?" link: a `?` beside a lab that opens a MedlinePlus page in a new tab.
  `lab-test-pages.json` has 57 reviewed pages covering 89 codes and names. `server/lab_pages.py` checks the file and
  builds the index. `GET /api/lab-test-pages` (`server/routes_manual.py:102`) serves it, and `www/js/test-pages.js`
  (`testPage`, `testLink`) draws the link. The link appears in:
  - Labs' list rows (`www/js/trends.js:58`) and chart header (`trends.js:215`)
  - the heatmap's HTML and SVG name cells (`www/js/heatmap.js:156-159, 349`)
  - the Overview's key-lab tiles (`www/js/overview.js:183-184`)
  - each row of the drawer's results table (`www/js/drawer.js:523`)
- The link sends people out of the app. It covers labs only, and only 76 of the 163 labs Sanguity names: the 74 in
  `lab-aliases.json` plus the codes that `condition-presets.json`'s conditions follow.
- The other words have no explanation anywhere:
  - panels: report names such as "CBC W/ AUTO DIFF", and `lab-aliases.json`'s `panels` ("Blood count",
    "Metabolic"…), shown as group headings by `util.js:604 labGroups` and `latest.js:218`
  - units such as `10*3/uL` and `mL/min/1.73m2`
  - flags: ▲ High, ▼ Low, ◆ Flagged, In range (`www/js/ranges.js:206-221`)
  - range wording: "range from settings", "(settings range)", "Reported ref …", "(from the other copy's report)"
    (`drawer.js:510-530`)
  - Costs and the claim drawer: Billed, Plan paid, Your share, Network, Denied, Deductible, Out-of-pocket max
    (`costs.js:241-261, 648-698`, `drawer.js:740-750`)
  - record kinds such as "Report / study" and "Hospital stay"
- The claim drawer already carries one hand-written explanation, for "Provider denied" (`drawer.js:750`). That shows
  the need, and shows that it is met piecemeal today.

**The line it must keep.** README:29: Sanguity "does not diagnose, interpret results or recommend treatment". An
explanation can say three things: what a test measures, why it's commonly done, and what a word on the page means.
It never says what a value, a flag or a change means for this person. Nothing is looked up at run time.

## 2. Goals, non-goals, anti-goals

**Goals**

- G1. A "What is this?" beside a lab opens a few plain sentences inside the app: what it measures, why it's commonly
  done, its unit in words, the source credit, and the MedlinePlus page kept as "Read more".
- G2. The same for panels (beside a panel heading), for flag and range wording (a "How to read these results" ⓘ),
  for Costs' and claims' words, and for record kinds.
- G3. All text lives in one file in the repository, `explanations.json`. It is reviewed like `lab-aliases.json` and
  checked by a test that enforces coverage, keys, length, the wording rules and the sources.
- G4. Every lab Sanguity names has an explanation: all 163 codes and names from `lab-aliases.json` and
  `condition-presets.json`, except a short, reasoned exception list.
- G5. WCAG AA, on a phone and with larger text, using the existing popover and phone-sheet pieces (`util.js`
  `aboutWire`, `menuWire`, `aboutSheet`).

**Non-goals**

- Explaining a value, a trend or a flag on this person's result.
- Explaining conditions, diagnoses, medicines or procedures. Medicines and conditions may come later, under the same
  rules.
- Translations: the app is English only.
- New panel groupings. #1017's thyroid panel stays a `lab-aliases.json` `panels` change. This feature explains the
  panels that exist and doesn't create any (designer's call).
- An editor in the app for the text. Changes come through pull requests only.

**Anti-goals: failures even if it works**

- Any sentence that tells this person what their result means. Examples: "a high value can mean anemia", "your
  result is normal", and anything shown beside the value that reads as a verdict on it.
- A reference range, cut-off or number that competes with the report's own range.
- Text copied from a copyrighted source, including the A.D.A.M. encyclopedia (`medlineplus.gov/ency`), Lab Tests
  Online or testing.com, Mayo, Cleveland Clinic and UpToDate. CC BY-SA text (Wikipedia) is out too, because of its
  share-alike and per-item attribution duties.
- Any run-time fetch, or text generated at run time (an LLM, MedlinePlus Connect).
- A popover that hides the value it's next to, traps focus, or can't be reached by keyboard or a screen reader.
- A wall of `?` icons that makes the tables harder to read than they are today.

## 3. How it works today (code references)

| Piece | Where | What it does |
|---|---|---|
| Pages table | `lab-test-pages.json` | `_about`, `_review`, `sites`, then `pages: [{url, title, labs, aka}]`. 53 lab-test pages and 4 encyclopedia pages |
| Checker and index | `server/lab_pages.py:52 spellings`, `:65 check`, `:117 load`, `:127 index` | Labs are keyed by LOINC code (check digit via `presets.loinc_ok`) or by a `lab-aliases.json` name. Spellings come from `lab-aliases.json` and `condition-presets.json`. `url_ok` allows https on `HOSTS` only, with no query, fragment or port |
| Route | `server/routes_manual.py:102` | `GET /api/lab-test-pages`, with `Depends(user)`: any signed-in role. No personal data. `no-store` via `main.py:358` |
| Page | `www/js/test-pages.js` | `testPagesLoad()` is called once (`app.js:307, 377`). `testPage(name)` matches by series code, then name, then name without "(unit)". Watch series get none. `testLink(name, compact)` draws an `<a>` with an aria-label naming the page and the site |
| Popovers | `www/js/util.js:169 aboutWords`, `:1183 aboutWire`, `:1259 aboutSheet` | ⓘ buttons with a text popover on wide screens and one shared bottom sheet on phones. Escape and focus return are handled by `menuWire` (nav.js) |
| Flags and ranges | `www/js/ranges.js:10 RANGE_FROM_SETTINGS`, `:144 RANGE_NOTE_SETTINGS`, `:206 FLAG_SAYS`, `:217 statusOf` | The one set of flag words |
| Panels | `server/importers/common.py:551 _panels`, `:564 lab_panel`, `:719 panel_name`; `www/js/util.js:604 labGroups` | A series' panel is either the report's name (tidied) or `lab-aliases.json`'s `panels` |
| Units | `server/units.py` (`_unit`, `_key`, `common.unit_for`); `www/js/units.js` | Normalises unit spellings. Converted values keep "Reported …" |
| Claims | `drawer.js:740-750`; `costs.js:241-261, 648-760` | Claim facts and the plan-year card |
| Review precedent | `condition-presets.json` `reviewed` and `docs/condition-presets.md:130-145`; `www/js/presets.js:183` | "Not reviewed by a clinician yet." shown in the app until a clinician sets `reviewed: true` |
| Tests | `tests/test_lab_test_pages.py` (`NO_PAGE`, coverage of demo, starter conditions, aliases); `tests/browser_check.py:21539` (link names and targets), `:20545, :20586` (header layout on a phone) | |
| Share page | `www/js/share.js` | Doesn't load `test-pages.js`: share links have no "What is this test?" today |

## 4. Approaches considered

**A. Add an `about` text to each page in `lab-test-pages.json`.**

- Pros: one table and one matcher. Every lab with a link gets text at once.
- Cons:
  - The page is the wrong grain. "Blood differential" covers 13 codes, so "Basophils (%)" and "Neutrophils
    (absolute)" would share one paragraph.
  - The 87 labs with no page get no explanation.
  - Panels, units, flags and Costs words have nowhere to go.
  - It mixes two reviews: whether a link is right, and whether the text is right.

**B. A new `explanations.json` with labs, panels, units and terms, written here in plain words and adapted from
public-domain sources with credit. Recommended.**

- Labs are keyed exactly as `lab-test-pages.json` is: LOINC code first, else a `lab-aliases.json` name, with `aka`
  for others. The matcher is shared with `lab_pages.py`.
- "Read more" still comes from `lab-test-pages.json`, so link review is unchanged.
- Pros: per-lab grain, one place for every kind of word, its own checker and wording lint, and a per-entry
  `reviewed` flag.
- Con: a lot of writing (about 163 labs, about 15 panels, about 30 units, about 35 terms), split into reviewable
  slices.

**C. Generate text at build time from MedlinePlus (copy "What is it used for?" verbatim with a tool).**

- Pros: authoritative, and the licence is clean: MedlinePlus says its "Medical test information" is public domain
  ("You may reproduce, redistribute, and link freely to non-copyrighted content",
  <https://medlineplus.gov/about/using/usingcontent/>).
- Cons:
  - The sections are long, written in "you" with lists of symptoms, and US-centric.
  - The "What do the results mean?" section sits next to the text we'd copy, and a scraper error could pull it in.
  - It covers only the 76 labs with a page.
  - It drifts as NLM edits the pages, and people would still have to review and trim every entry.
  - A build-time tool is another fetcher to maintain.

**Recommendation: B.** It's the only approach that reaches every kind of word the issue names. It keeps the
link-review and text-review separate, and it lets a mechanical lint enforce the line in section 1. MedlinePlus
stays the main reference, and contributors may adapt its public-domain wording closely, with credit.

## 5. The design

### 5.1 Data: `explanations.json` (repository root, beside `lab-aliases.json`). No schema steps.

The design stores nothing per person and adds no settings, so it needs no schema step. There is no setting to hide the `?`: today's link has none, and the `?` doesn't grow (designer's call).

```json
{
 "_about": "What a lab, panel, unit or word on the page is, in plain words (#1520) ...",
 "_review": "Each entry was written or adapted by a contributor and checked by a second against the pages in its 'checked' list ...",
 "_style": "Plain English, sentence case, no 'you should', no numbers that read as a range, never what a result means ...",
 "sources": {
  "medlineplus": {"credit": "Adapted from MedlinePlus, U.S. National Library of Medicine", "licence": "public domain (U.S. government work)"},
  "nci":         {"credit": "Adapted from the National Cancer Institute", "licence": "free of copyright unless noted"},
  "cdc":         {"credit": "Adapted from the U.S. Centers for Disease Control and Prevention", "licence": "public domain"},
  "sanguity":    {"credit": "Written for Sanguity", "licence": "AGPL-3.0, with the app"}
 },
 "labs": [
  {"labs": ["718-7"],
   "measures": "Hemoglobin is the protein in red blood cells that carries oxygen from the lungs to the rest of the body. This test measures how much of it is in the blood.",
   "why": "It's part of a complete blood count, often done at a checkup and to follow a condition or treatment that affects blood cells.",
   "source": "medlineplus", "checked": ["https://medlineplus.gov/lab-tests/hemoglobin-test/"], "reviewed": false}
 ],
 "panels": [
  {"id": "cbc", "names": ["Blood count"], "aka": ["CBC", "CBC W/ AUTO DIFF", "CBC with differential", "Complete blood count"],
   "text": "A complete blood count is a group of tests on the cells in blood: red cells, which carry oxygen, white cells, which fight infection, and platelets, which help blood clot.",
   "source": "medlineplus", "checked": ["https://medlineplus.gov/lab-tests/complete-blood-count-cbc/"], "page": "https://medlineplus.gov/lab-tests/complete-blood-count-cbc/", "reviewed": false}
 ],
 "units": [
  {"units": ["g/dL"], "says": "grams per decilitre", "text": "Grams in each decilitre, a tenth of a litre, of the blood or fluid tested.", "source": "sanguity"}
 ],
 "terms": [
  {"id": "flag-high", "group": "results", "term": "▲ High", "where": ["lab-results"],
   "text": "The lab's report marked this result above the range it printed. Sanguity shows the report's own mark.", "source": "sanguity"},
  {"id": "plan-paid", "group": "costs", "term": "Plan paid", "where": ["claim", "costs-claims"],
   "text": "What the insurance plan paid the provider for this claim, as the claims file says.", "source": "sanguity",
   "checked": ["https://www.healthcare.gov/glossary/"]}
 ]
}
```

Field rules, enforced by `server/explanations.py check()`:

- **labs**
  - `labs` follows `lab-test-pages.json`'s rules: a LOINC code with a correct check digit, or a `lab-aliases.json`
    name that has no code.
  - `aka` covers spellings neither file knows. Each lab and each spelling sits in one entry only, and an `aka` can't
    be another lab's spelling. These are the same checks as `lab_pages.check`.
  - `measures` is at most 3 sentences and 350 characters. `why` is at most 2 sentences and 250 characters.
  - `source` names a key in `sources`.
  - `checked` is 1 to 3 https addresses on `CHECK_HOSTS` (medlineplus.gov, cancer.gov, cdc.gov, nih.gov,
    healthcare.gov, cms.gov), with no query or fragment. These record what a reviewer read. They are never shown as
    links.
  - `reviewed` is a boolean.
- **panels**
  - `names` are `lab-aliases.json` `panels` keys. `aka` holds report panel spellings, matched case-insensitively
    after `common.panel_name` tidying.
  - `text` is at most 3 sentences.
  - `page` is optional. It's the panel's "Read more", must pass `lab_pages.url_ok`, and goes on medlineplus.gov only.
- **units**
  - `units` are compared after `common.unit_for` (the key `units.py` uses).
  - `says` is how the unit is read aloud and is also used in the lab popover. `text` is one sentence.
- **terms**
  - `id` is stable. `group` is one of `results`, `costs`, `records`. `term` is the exact words the page shows.
  - `where` uses the place ids in section 5.3. The browser check fails if a term listed for a place doesn't appear
    on that place, so the glossary never explains words the page doesn't show.
- **Text**
  - No markup: no `<`, `>`, `&`, "http" or "www.".
  - No doubled spaces, no leading or trailing spaces, plain punctuation, sentence case.
- **Wording lint** (labs, panels and units; terms in `results` are exempt only from the flag words they define):
  - Refuse, case-insensitively: `normal`, `abnormal`, `high`, `low`, `elevated`, `raised`, `decreased`,
    `increased`, `above`, `below`, `means`, `indicates`, `sign of`, `you should`, `your result`, `if your`,
    `you have`, `risk of`.
  - Refuse a number range such as `3.5-5`, `3.5 to 5`, `<5` or `>60`.
  - Refuse a digit followed by a unit.
  - An entry may list `"allow": ["high-density"]` to pass a reviewed phrase. Each allowed phrase must occur in the
    entry. The lint is there to make a reviewer look twice; the reviewer still decides (designer's call).
- **Size check.** The whole file must stay under 250 KB, and the check says so.

**Coverage, enforced by the test.**

- Every `lab-aliases.json` lab and every lab a `condition-presets.json` condition follows (163 today) has an entry,
  except those in `NO_EXPLANATION`, each with a reason. Examples are the rare differential cells, and labs that
  MedlinePlus and NCI don't describe as a test on its own.
- The demo's labs and vitals all have an entry.
- Every `lab-aliases.json` panel has a panel entry, except "Other", "Vitals" and single-lab panels.

**The matcher** moves out of `lab_pages.py` into `server/lab_keys.py`: `spellings(code_or_name)` and the
duplicate-spelling check. Both files use it, so a lab or spelling resolves the same way in both (designer's call).

### 5.2 Server

- `server/explanations.py`
  - `EXPLANATIONS_FILE` comes from `SANGUITY_EXPLANATIONS` (tests only) or `<root>/explanations.json`.
  - `check(doc)` returns a list of plain sentences.
  - `load()` is cached and raises `ExplanationsError`.
  - `index()` returns:
    - `labs: [{measures, why, credit, reviewed}]`
    - `codes: {code: n}`
    - `names: {lower name: n}`
    - `panels: [{text, credit, reviewed, page}]`
    - `panelNames: {lower: n}`
    - `units: {unit key: {says, text}}`
    - `terms: {id: {group, term, text, credit, where}}`
    - `places: {place: [term ids]}`
- **Route** `GET /api/explanations` in `routes_manual.py`, beside `lab-test-pages`.
  - `Depends(user)`: any signed-in account, owner, editor, viewer or admin. Without a session it returns 401. A
    share-link token can't open it, because the share page gets what it needs in its own answer (section 5.4).
  - The response carries no profile and nothing of anyone's. It is the same for every account, and stays `no-store`
    like every API answer.
  - No activity-log entry: reading the app's own text is not a sensitive action, the same as `lab-test-pages`.
- **Start-up.** The route's first call loads the file. `tests/test_explanations.py` runs `check()`, so a bad file
  fails CI and never reaches a release. If loading does fail at run time, the route answers 500 and the page carries
  on without explanations (section 5.3, the fallback).
- **No outside contact.** The module imports no network code. A test asserts that `explanations.py` and the route
  open no sockets (it patches `socket.socket` to raise, as other "contacts nothing" tests do).

### 5.3 Pages and what a person sees

**One shared piece: `www/js/explain.js`.**

- It replaces `test-pages.js` and keeps its name list in `index.html` and `sw.js`. `explainLoad()` fetches
  `explanations` and `lab-test-pages` together, once.
- `explainLab(name)` matches the same way as `testPage`: series code, then name, then name without the unit in
  brackets. Watch series have none.
- `explainButton(name, compact)` returns:
  - **an explanation (with or without a page):** a `<button class="test-page tq">` with the same `?` icon in a
    24 px circle, named "What is Hemoglobin?" (aria-label and data-tip), with `aria-expanded` and `aria-controls`.
    It opens the one shared popover.
  - **a page but no explanation:** today's `<a>` link, unchanged.
  - **neither:** null. No "no explanation yet" placeholder, as #163 decided for links (designer's call).
- **One popover for the whole page.**
  - It is `#explainPop`, a `popover="auto"` element filled on open and anchored to the button that opened it, using
    the same `menuWire({text: true})` behaviour as the ⓘ popovers. That means Escape, a click elsewhere or the button
    again closes it, and focus returns to the button.
  - On a phone (700 px or narrower), it opens in `aboutSheet`'s bottom sheet.
  - One element instead of one per row keeps a 100-row heatmap light (designer's call).
- The heatmap's SVG `?` (`heatmap.js:156-159`) opens it from its existing click target. Its `<title>` becomes "What
  is Hemoglobin?".
- **What is never in it:** the person's value, flag, date, range or any data from the record. The popover is built
  only from `explanations.json`, the series' unit and the page link. It is the same for everyone.

**The lab popover** (Labs list row, chart header, heatmap, Overview tile, drawer results row, Latest row):

```
┌ What is hemoglobin? ─────────────────────────── ✕ ┐
│ What it measures                                   │
│ Hemoglobin is the protein in red blood cells that  │
│ carries oxygen from the lungs to the rest of the   │
│ body. This test measures how much of it is in the  │
│ blood.                                             │
│ Why it's done                                      │
│ It's part of a complete blood count, often done at │
│ a checkup and to follow a condition or treatment   │
│ that affects blood cells.                          │
│ Unit: g/dL, grams per decilitre.                   │
│   (converted: "Shown in mmol/L, millimoles per     │
│    litre; reported in mg/dL, milligrams per        │
│    decilitre.")                                    │
│ ─────────────────────────────────────────────────  │
│ This is about the test in general, not your result.│
│ Your care team reads results in context.           │
│ Adapted from MedlinePlus, U.S. National Library of │
│ Medicine. Not reviewed by a clinician yet.         │
│ [? Read more on MedlinePlus ↗] (new tab, no        │
│  referrer, as #163)                                │
└────────────────────────────────────────────────────┘
```

- The heading is `What is <nice(name)>?`, using the name the person sees (display name or their own rename). The
  heading is the popover's accessible name: role group, aria-label, as `aboutWire`.
- The unit line appears only when the units table knows the unit. It is left out otherwise.
- The "not your result" line and the credit are fixed text, always shown.

**The lab's own panel** (`www/js/lab-panel.js`, opened by a lab's name) shows the same text inline, not in a
popover. It goes under the heading in a `<details>` section, "About this test", closed by default. Its summary
carries the same words, and "Read more" sits at its foot.

**Panels.**

- An ⓘ (`aboutWords`, `aboutWire`) goes beside each panel heading when the panel has an entry. The places are:
  - Latest's `h3.ov-panel`
  - Labs' list group headings
  - the heatmap's `th[scope=rowgroup]`
  - the drawer's heading for a lab day or panel
- Its name is "About Blood count". It shows the text, the credit, the review line and "Read more" if `page` is set.
- Matching is by the panel name the group shows (lower-case, after `panelName`), then by `aka`.

**How to read these results** (the `results` group: ▲ High, ▼ Low, ◆ Flagged, In range, range from settings,
settings range, Reported, Reported ref, from the other copy's report, Results given in words).

- It is an ⓘ with `aboutWords` in four places (`where` ids):
  - `lab-results`: the drawer's Results table heading
  - `labs-legend`: Labs' Legend, which `aboutWire` already names
  - `latest`: Latest's line over the list
  - `overview-keylabs`: the Overview's key-labs card
- Each place lists only the terms whose `where` names it.
- Sketch:

  ```
  About these results
  ▲ High: The lab's report marked this result above the range it printed.
  ▼ Low: … below the range it printed.
  ◆ Flagged: The report flagged this result without saying high or low.
  In range: Inside the range the report printed.
  Range from settings: The report printed no range, so the result is coloured against a range set in
    Profile → Labs and ranges.
  Ranges are each lab's own. Sanguity shows the report's marks; it doesn't judge results.
  ```

- `RANGE_NOTE_SETTINGS` (`ranges.js:144`) stays as it is. The term's text is written to agree with it, and a test
  compares the key words.

**Costs and claims words** (`costs` group).

- Places:
  - `claim`: the claim drawer, an ⓘ "About these words" beside the facts
  - `costs-claims`: the Claims card
  - `costs-plan`: the "Deductible and out-of-pocket max" card
- Terms, each listed only where the page shows it: Billed, Plan paid, Insurance paid, Your share, Network (in and
  out of network), Denied, Provider denied, Deductible, Toward the deductible, Out-of-pocket max, Family deductible,
  Plan year, Claim #, EOB, Services billed.
- The "Provider denied" note at `drawer.js:750` moves into the `provider-denied` term. The drawer keeps showing it
  inline for a denied claim, now read from the file so it has one source (designer's call).
- These are US insurance words, which match the importers. They are written here, in our own words. They are checked
  against HealthCare.gov's glossary (<https://www.healthcare.gov/glossary/>) and CMS's uniform glossary, but not
  copied. No public statement confirms that HealthCare.gov's text is in the public domain, and its contractors may
  hold rights, so the credit is "Written for Sanguity" (designer's call).

**Record kinds** (`records` group): Visit, Hospital stay, Procedure, Imaging, Report / study, Note, Claim,
Immunization, Document, Symptom, Side effect. The place is `timeline-kinds`, an ⓘ beside the Timeline's kind
filter.

**The fallback.** If `GET explanations` fails, through an offline copy, a 500 or an old server:
- `explainButton` falls back to today's link where a page exists, and draws nothing otherwise.
- The ⓘs for panels, results and Costs are not drawn.
- No error toast is shown. The records still work. This mirrors `testPagesLoad`'s `.catch(() => {})`.

**Words in your records page: owner decision 3.** If chosen, it is one page, `#words` in the records page's More
overflow:
- a search box
- sections in this order: Results, Panels, Labs (A-Z by the name the person sees, only labs this profile has, with
  "Show all labs"), Units, Costs, Record kinds
- each entry's text, credit and review line

It is rendered entirely from the same index. It doubles as the surface where reviewers read every entry in context.

### 5.4 Visit summary, share links, export, backup, demo, key rotation, deletion

- **Visit summary** (`summary.js`, printed for a care team): no explanations, because a clinician doesn't need them
  and they'd lengthen the print. This is owner decision 4.
- **Share links** (`share.js`): today they carry no "What is this test?". The recommendation is unchanged: none.
  If the owner chooses to include them, the share view's answer (`api/share/view`) would carry the subset of the
  index for the labs it shows. The share page doesn't load `/api/explanations`, so a share token still opens nothing
  else. This is owner decision 4.
- **Export everything, deletion, backups, key rotation:** nothing changes. The explanations are the app's own
  content, like `lab-aliases.json`. None of it is stored per person or encrypted, none of it is in an export, and
  there's nothing to delete or re-encrypt.
- **FHIR export:** unchanged.
- **Demo mode (#1176):** works as it is. The route is read-only and the same for everyone.
- **Notifications and activity log:** none.
- **Diagnostic report (#1118):** may record the file's entry counts and a hash, so a bug report says which text a
  person saw. That's optional and belongs to #1118's design (designer's call).

### 5.5 Files a build touches

- New:
  - `explanations.json`
  - `server/explanations.py`
  - `server/lab_keys.py`, holding the matcher moved out of `lab_pages.py`
  - `www/js/explain.js`, replacing `test-pages.js`
  - `tests/test_explanations.py`
- Changed:
  - `routes_manual.py`
  - `trends.js`, `heatmap.js`, `overview.js`, `drawer.js`, `latest.js`, `lab-panel.js`
  - `costs.js`, `timeline.js`
  - `app.js`, `index.html`, `sw.js`, `app.css` for the popover's body styles; reuse `.pop-text` where possible
  - `tests/browser_check.py`
  - `CONTRIBUTING.md`, with "Adding an explanation" beside "Adding a 'What is this test?' page"
  - `README.md`, the Labs line
  - `docs/security-review.md`: a row for `GET /api/explanations`, allowed for all four roles, not for a share link
    or feed
  - `CHANGELOG.md`

## 6. Security and privacy review of the design

| Threat | Mitigation |
|---|---|
| Text that reads as an interpretation, a medical-safety harm | Wording lint (5.1). Fixed "not your result" line. The popover never contains the value, flag or range. A second reviewer checks each entry against its `checked` sources. The `reviewed` flag and "Not reviewed by a clinician yet" are shown, as condition presets do. Owner decision 2 sets the bar |
| The wrong text on a lab: a code mapped to another test | Keyed by LOINC code with a check digit, through the same matcher as the links. Duplicate keys and spellings are refused. The reviewer opens the `checked` page for that code. Coverage tests list each code's entry |
| Copyright breach | `sources` holds only public-domain or our own text. CONTRIBUTING names the sources never to copy (encyclopedia, Lab Tests Online/testing.com, Mayo, Cleveland Clinic, UpToDate, Wikipedia). `checked` hosts are limited to government sites. MedlinePlus credit is shown, as NLM asks ("Please acknowledge MedlinePlus as the source") |
| Data leaving the server | Nothing is fetched at run time. Tests patch out sockets. "Read more" links stay `lab-test-pages.json`'s, which `url_ok` already checks (path only: no query, fragment or port, so no value or name can ride along). Panel `page` goes through the same check. `checked` addresses are never shown as links. `rel="noopener noreferrer"` |
| Markup injection through the file | The checker refuses `<`, `>`, `&` and URLs in text. The page builds every string with `el(..., {text})`, never `innerHTML` |
| Information disclosure through the route | Static app content only. Signed-in accounts only. No profile parameter. Same answer for every account. 401 without a session or with a share token |
| Fingerprinting or tracking | None. The `?` opens a local popover. Only "Read more", a deliberate click, opens an outside site, and only after the person chooses it, as #163 already does |
| Accessibility harm: a popover hiding values or trapping focus | `popover="auto"`, light-dismiss, Escape, focus back. Phone sheet. Never covers the button that opened it. browser_check checks names, expanded state and focus |
| A supply-chain edit slipping bad text in | The file changes only by pull request with review. `_review` and CONTRIBUTING require a second person. The test runs on every PR |

## 7. Testing

**`tests/test_explanations.py`** (unit tests, fictional data only)

- The file as shipped passes `check()`. `index()` resolves every lab key through `lab_keys`.
- Each fault is caught, one case each:
  - unknown code, bad check digit, a name that has a code (list it by code)
  - a lab in two entries, an `aka` that is another lab's spelling
  - over-long or too many sentences
  - each forbidden word, a number range, a digit plus a unit
  - an `allow` phrase not in the text
  - markup or a URL in text
  - an unknown `source`, a `checked` host not allowed, a `checked` with a query
  - a panel name not in `panels`, a panel `page` failing `url_ok`
  - an unknown unit key, a duplicate unit
  - a term with an unknown `group` or `where`, a duplicate `id`
  - a file over the size limit
- Coverage:
  - every `lab-aliases.json` lab and condition-preset lab, minus `NO_EXPLANATION`
  - every entry in `NO_EXPLANATION` really has no entry, so the list can't go stale
  - the demo's labs, vitals and panels
  - every multi-lab `lab-aliases.json` panel
  - every unit in the demo, and in `units.TESTS`' conventional and SI units
- Agreement:
  - the `results` terms use the same flag words as `ranges.js FLAG_SAYS`, read from the file by regex, as other
    tests read JS constants
  - `range-from-settings` contains "range from settings"
- Route:
  - owner, editor, viewer and admin each get 200 with identical bodies
  - no session gets 401, and a share-link token gets 401
  - `Cache-Control: no-store`
  - no profile field in the body
  - no socket is opened, with `socket.socket` patched to raise
- `tests/test_lab_test_pages.py` keeps passing after the matcher moves to `lab_keys.py`.

**`tests/browser_check.py`** (a new part, `explain`, in `views-2` beside #163's at :21539)

- On Labs' list, chart header, heatmap (HTML and SVG), Overview tile, drawer results row and Latest row, a demo lab
  with an entry has a button named "What is <lab>?".
  - Activating it opens the popover with its heading, both sections, the unit line and the credit.
  - "Read more" has the MedlinePlus address with no query, opens in a new tab and has `rel` noopener noreferrer.
  - Escape closes the popover and focus is back on the button.
  - A second `?` replaces the first popover's content.
- **The popover never shows the person's data.** For each row opened, its text doesn't contain the row's value
  string, flag word, range text or date. The popover's text is also identical for the same lab across two demo
  profiles with different values.
- A lab with a page but no entry: in a test build with a trimmed file (`SANGUITY_EXPLANATIONS`), the `?` is still an
  `<a>` to the page. A lab with neither has no `?`. A watch series has none.
- Phone width (390 px) and larger text: the sheet opens with the heading, scrolls, and its close button returns focus.
  Nothing scrolls sideways.
- Panels: an ⓘ named "About Blood count" sits beside the group heading in Latest, Labs and the heatmap. A panel with
  no entry has no ⓘ.
- "About these results" in the drawer and Legend lists ▲ High, ▼ Low, ◆ Flagged and In range. In a profile with a
  range from settings it lists that term too.
- Every term listed for a place appears as words on that place (the `where` check). The claim drawer's ⓘ lists
  "Plan paid" and "Your share", and a denied claim still shows the "Provider denied" note.
- Failure case: with `/api/explanations` answering 500 (route patched in the check's server), the page loads with no
  console error, the `?` falls back to links, and there are no panel or results ⓘs.
- Contrast and names: the existing axe-style checks run over the open popover in light and dark themes.
- Words page (if decided): search filters, sections are present, only this profile's labs are shown until "Show all
  labs", and there's a heading structure.

## 8. Slices (one PR each, in order)

1. **Matcher and file skeleton.**
   - Move `spellings` and the duplicate check to `server/lab_keys.py`. Add `explanations.json` with `sources`, the
     style text and 5 lab entries. Add `server/explanations.py` with `check`, `load` and `index`, and the route.
   - Add `tests/test_explanations.py` with every fault case and the route tests. Coverage starts as a "known missing"
     list that later slices shrink. Add the security-review row.
   - Done when: both table tests pass, the route's role tests pass, and `test_lab_test_pages.py` is unchanged and
     green.
2. **The lab popover.**
   - `explain.js` replaces `test-pages.js` across all six places, with the one popover, the phone sheet, the fallback
     and the lab panel's "About this test".
   - Done when: the browser_check `explain` part passes for the 5 entries, including the never-the-person's-data
     check, the fallback, and phone and larger text.
3. **Lab text, blood count** (about 33 `lab-aliases.json` "Blood count" labs).
   - Done when: each entry is checked against its sources by a second reviewer named in the PR, and coverage for that
     panel is complete.
4. **Lab text, metabolic, liver, pancreas, coagulation, inflammation, lipids, viral, hepatitis and urine** (the rest
   of `lab-aliases.json`).
   - Done when: coverage of `lab-aliases.json` is complete, apart from the reasoned `NO_EXPLANATION` entries.
5. **Lab text, condition presets' labs A to M.** Grouped by `condition-presets.json` `systems`, so it can split
   further if a PR goes over about 25 entries.
6. **Lab text, condition presets' labs N to Z, plus vitals.**
   - Done when: the coverage test has no "known missing" list left, only `NO_EXPLANATION`.
7. **Units.** Unit entries, and the unit line in the popover, including the converted wording.
   - Done when: the demo's and `units.TESTS`' units are covered, and the browser check shows a converted lab's two
     units.
8. **Panels.** Panel entries, with `aka` from the fixtures' report panel names, and ⓘs beside group headings in four
   places.
   - Done when: every multi-lab panel and the common report spellings in `tests/fixtures` are matched, and the
     browser check finds the panel ⓘs.
9. **Results words.** The `results` terms and the four results ⓘs.
   - Done when: the agreement tests with `ranges.js` pass and the browser check lists the right terms per place.
10. **Costs words and record kinds.** The `costs` and `records` terms, the ⓘs, and the "Provider denied" note moved
    into the file.
    - Done when: the `where` check passes for `claim`, `costs-claims`, `costs-plan` and `timeline-kinds`.
11. **Words page** (if owner decision 3 is yes).
    - Done when: its browser-check part passes.
12. **Share-link subset** (only if owner decision 4 chooses it).
    - Done when: the share answer carries only the shown labs' entries, and the share-token tests still show 401 on
      `/api/explanations`.
13. **Docs.** CONTRIBUTING "Adding an explanation" (sources allowed and forbidden, the style rules, the second
    reviewer, `reviewed`), README's Labs line and the CHANGELOG. This can ride with slice 1 if preferred.

The text slices (3-10) are each reviewed by someone other than the writer, against the `checked` pages. A clinician
pass, whenever one is available, flips `reviewed` per entry in its own PR.

## 9. Owner decisions

1. **What's covered in 0.4.0.**
   - (a) Labs only.
   - (b) Labs, panels and results words.
   - (c) Everything in the issue: labs, panels, units, results words, Costs words and record kinds.
   - Trade-off: (c) is about 240 entries of writing and review, but it is the only option that answers the whole
     problem, and the owner has said not to cut scope for effort.
   - **Pick: (c).** (reviewer: answered by the owner on 2026-12-11, everything in these designs ships in 0.4.0, so
     this is (c) and no longer a question.)
2. **The review bar before an entry ships.**
   - (a) Ship with a second contributor's review against the cited public-domain sources, with `reviewed: false` and
     "Not reviewed by a clinician yet." shown, exactly as condition presets do.
   - (b) Ship nothing until a clinician has reviewed it.
   - Trade-off: (b) is safest, but with no clinician named it may hold the whole feature indefinitely. (a) keeps an
     honest label, and the wording lint and the "not your result" line limit the harm.
   - **Pick: (a)**, and name a clinician reviewer if one can be found.
3. **A "Words in your records" page as well as the in-place explanations.**
   - (a) Yes, in More.
   - (b) No, in place only.
   - Trade-off: the page adds one view and its browser check. It gives screen-reader and keyboard users one place to
     read everything, and it gives reviewers one place to read the text in context.
   - **Pick: (a).** (reviewer: answered by the owner's 2026-12-11 decision that everything designed here ships, so
     the Words page is built, slice 11; it is a tab in `settings.TABS` after Documents' `documents`, under More by
     default, as Documents' tab is.)
4. **Share links and the visit summary.**
   - (a) Neither.
   - (b) Share links only, the shown labs' entries.
   - (c) Both.
   - Trade-off: a share link is usually for a clinician, who doesn't need them. A family member might. The summary is
     printed for a care team and would only get longer. (b) adds a subset to the share answer, and the share token
     still reaches nothing else.
   - **Pick: (a)** for 0.4.0. Revisit if someone asks.
5. **Text source policy.**
   - (a) Written here in plain words, closely adapting public-domain MedlinePlus, NCI and CDC text with credit, and
     checked against HealthCare.gov for Costs words.
   - (b) Verbatim MedlinePlus excerpts.
   - (c) Also allow CC BY-SA material such as Wikipedia.
   - Trade-off: (b) is long, US "you"-voice text that sits next to results interpretation. (c) brings share-alike
     and per-entry attribution duties alongside AGPL-3.0, and uneven accuracy.
   - **Pick: (a).** LOINC stays as keys only. Its Consumer Names are names, not explanations, and copying them would
     add Regenstrief's notice duty for no gain.

**Designer's calls** (not owner decisions): no schema steps; no setting to hide the `?`;
nothing shown where no entry and no page exist; one shared popover; the matcher moved into `lab_keys.py`; no
explanations for medicines or conditions; #1017-style groupings stay in `lab-aliases.json`; Costs words credited
"Written for Sanguity".

## Sources consulted for licences

- MedlinePlus, "Using MedlinePlus content": Medical test information is public domain, and NLM asks for
  acknowledgement. A.D.A.M. encyclopedia and drug monographs are copyrighted and may not be built into health IT.
  <https://medlineplus.gov/about/using/usingcontent/>
- MedlinePlus, CBC page structure, including the "What do the results mean?" section that must not be used:
  <https://medlineplus.gov/lab-tests/complete-blood-count-cbc/>
- MedlinePlus Connect, which is a run-time web service and so is not used: <https://medlineplus.gov/medlineplus-connect/technical-information/>
- NCI copyright and reuse: text is free of copyright unless noted, credit NCI. <https://www.cancer.gov/policies/copyright-reuse>
- LOINC licence 5.0: free use, with a copyright notice when LOINC content is incorporated (summary via HL7
  terminology). <https://build.fhir.org/ig/HL7/UTG/en/LOINC.html>
- Lab Tests Online: copyright the AACC (US) and the Association for Laboratory Medicine (UK), no reproduction
  without consent. <https://labtestsonline.org.uk/terms-of-use>
- HealthCare.gov glossary, used as a reference only because no public-domain statement was found:
  <https://www.healthcare.gov/glossary/>, <https://www.healthcare.gov/developers/>
