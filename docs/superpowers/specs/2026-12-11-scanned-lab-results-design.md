# Reading lab results from a scanned lab report (design)

2026-12-11, on `dev` at 1597a641 (schema 63). Builds on text recognition (#1129, `server/ocr.py`) and the PDF lab
report importer (#95, `server/importers/pdf_labs.py` and `pdf_layouts/`). Works on its own; with Documents
(2026-12-11-documents-design.md) it is the Kind "Lab report"'s action. **No schema step**.

## 1. Intent and why

For the person whose lab results exist only on paper or as a scan: a Quest or Labcorp report handed over at a visit,
photographed or scanned; a portal that attaches the lab report as a PDF document rather than as results; an old report
kept for years. Today:

- **The PDF importer refuses a scan.** `pdf_labs._refusal` (`server/importers/pdf_labs.py:290-297`): "has no text in it:
  it looks like a scan or a photo of a report. Sanguity can't read scanned reports yet … type the results in." Typing a
  CMP by hand is 14 results, each with its unit and range.
- **Text recognition already reads the scan**, but only to find it (`ocr.py`'s docstring, lines 1-4: "it is never read
  for lab values or anything else"), and its stored text has no columns: Tesseract's plain text output
  (`ocr._tesseract`, `ocr.py:161-191`) folds the gaps the layouts split cells on (`pdf_labs._read_report` splits a line
  at two or more spaces, `pdf_labs.py:236`).
- **A portal's attached lab report PDF** (a C-CDA's or FHIR bundle's attachment, now a `document`) can't be read either:
  `pdf_labs._pdfs` takes an upload of PDFs only (`pdf_labs.py:130-139`), and the document is already in the records,
  so uploading it again makes a second copy of the file.

So the results are in Sanguity, readable, and still not in Labs.

## 2. Goals, non-goals, anti-goals

**Goals**

- From a document's drawer, **Read lab results from this…** (owners and editors): the document is read for a known
  lab's results table (the same layouts Quest and Labcorp PDFs use), and the results come to the import **preview**,
  as every import does, before anything is saved.
- A **check of each value** in the preview, beside the place on the page it was read from, with every row that text
  recognition was unsure of left out until the person keeps it.
- Saved results behave as a PDF import's: same keys, so a report read twice (or once from its PDF and once from its
  scan) is a duplicate; Undo in Import history; flagged only against the report's printed range.
- Works for a scanned PDF, a photo or a TIFF, and for a text PDF that's already a document (the portal's attachment).

**Non-goals**

- Reports from other labs. Only the layouts in `pdf_layouts/` are read; a new layout (docs/importers.md "PDF lab
  reports: layouts") serves both paths. No generic table reader: it would guess.
- Reading results automatically when a document arrives. Always asked for, per document.
- Using the stored recognised text (`document_text.body`) for values. It stays for finding; this design recognises the
  file again, with word positions.
- Handwriting, faxes too poor to read, tables photographed at an angle beyond what Tesseract straightens.

**Anti-goals**

- **A wrong number saved as a result.** A dropped decimal point ("1.32" read as "132") becomes a value Labs charts and
  flags. Every safeguard below exists for this; a design that saves a misread silently has failed.
- A value "fixed" by the app: an O made a 0, an l made a 1. Never; what isn't read as printed is a warning, as
  `pdf_labs` never guesses (docs/importers.md).
- A flag that says what a value means: flags only against the report's printed range or its printed H/L (the README's
  line), as `common.report_flag` does today.
- A second copy of the document in the records, or a scan read twice making doubled results.

## 3. How it works today

- **OCR.** `ocr.read(path, ext, codes)` (`ocr.py:444-479`): a picture goes to Tesseract whole; a PDF goes through the
  reader child (`_PDF_READER`, `:278-398`), which sends each page's text layer (`page.extract_text()`, plain mode) when it
  has `LAYER_CHARS` letters, else its largest image (JPEG as is, others as PNM) for `_tesseract` (`:161-191`: stdin →
  stdout plain text, `-l` the languages in use, `NO_FILES`, a memory limit, `nice`, `RUN_TIMEOUT`). Limits: `MAX_PAGES`
  20, `MAX_SECONDS` 300, `MAX_PIXELS`. `read_picture` (`:600-620`) is the pattern for a read done now for a person, kept
  nowhere, one at a time (`_card` lock).
- **PDF lab layouts.** `pdf_labs.parse` (`:300-337`) → `_layout_for` (exactly one layout's `recognise(lines)` on page 1)
  → `_read_report(rel, pages, lay)` (`:205-249`): line by line, the layout's `COLLECTED`, `PROVIDER`, `SPECIMEN`,
  `HEADER`, `END`, `IGNORE`, `PANEL` and `row(cells)`; unmatched lines become warnings naming page and line →
  `_build(reports, warnings)` (`:348-464`): one `document` event per report, `labitem`s keyed
  `pdf-labs:<layout>:<specimen>|<panel>`, lab days `pdf-labs:labday:<day>`, series by LOINC or name and unit, each point's
  flag by `common.report_flag`.
- **Jobs.** `jobs.submit(db, pid, upload_id, uid, importer)` (`server/jobs.py:126-135`) → `_import` (`:193-245`): opens
  the upload decrypted, `_read` (`:723-752`) runs `importers.read` in the sandbox child (`server/sandbox.py`: 1.5 GB,
  600 s, plain values back), `labmap.plan`, writes the sealed preview, state `preview`. `confirm` (`:572-596`) saves;
  `reread` (`:599-621`) re-reads with options. The page lists jobs waiting under Sources → Waiting for you
  (`www/js/import-jobs.js`).
- **Duplicates** in the preview are found against the profile by key (`server/preview.py`), so the same results under
  the same keys are skipped unless kept.

## 4. Approaches considered

- **A. Parse the stored recognised text.** Cheapest, but the text has no columns, so the layouts can't split cells;
  and it breaks ocr.py's promise that the stored text is for finding only. Rejected.
- **B. Store a column-preserving text for every document at OCR time** (Tesseract with `preserve_interword_spaces` or
  TSV in the background pass). Doubles what's kept of every document's text, encrypted but still more health text at
  rest, for the few that are lab reports. Rejected.
- **C. Recognise again on request, with word positions (Tesseract TSV), rebuild the page's lines with their column
  gaps, and run the existing layouts on them, through the ordinary job and preview (chosen).** Nothing new is stored
  outside the job's sealed preview; the layouts and `_build` are reused as they are; the preview gets each row's
  confidence and place on the page for the check. A text PDF skips recognition and uses `pdf_labs`'s own layout-mode
  extraction.

## 5. The design

### 5.1 What a person does and sees

In a document's drawer (a PDF, PNG, JPEG, TIFF, GIF, WebP or BMP: `ocr.TYPES`), owners and editors get **Read lab
results from this…** among the document's actions; first among them when its Kind is Lab report (Documents slice 3).
Not offered when the server has no Tesseract and the document isn't a PDF with text of its own (the drawer then says
nothing about it). Viewers never see it.

```
Read lab results from this report?
  Sanguity reads Quest Diagnostics and Labcorp reports. It reads the page again for its results table and
  shows you every value beside where it was read, before anything is saved.
  [ Read the results ]  [ Cancel ]
```

Then the import's progress, as an upload's, with the stage "Reading the scanned page" (can take a few minutes; the
drawer says "You can leave this page: it waits for you under Sources → Waiting for you").

The preview is the ordinary import review (counts, date range, duplicates, lab names to match: `import-jobs.js`), with
one more card first, **Check each value against the report**:

```
Check each value against the report                                   12 of 14 kept
  These were read by text recognition. Compare each with the report; untick any that's wrong.
  Rows marked "Check this" were hard to read and are left out unless you keep them.

  ☑ GLUCOSE        88      mg/dL   65-99                  [Show on the page]
  ☐ CREATININE     132 H   mg/dL   0.50-1.05   Check this: the range has decimals and this value has none
                                                           [Show on the page]  [Fix…]
  ☐ ALT            3l      U/L     9-46        Not read as a number: left out (see warnings)
  ...
  [ Apply ]   (redraws the review: counts and duplicates as kept)
```

**Show on the page** opens a dialog with the page's picture, the row's box outlined (a `<canvas>` drawing of the page
picture with a 3 px outline in the focus colour, and the row's words as text beside it for screen readers). **Fix…**
(owner decision 1) lets the person type the value, unit, range or flag as printed; a fixed row is kept and marked.

Saved results show in Labs as any PDF import's. The lab event's drawer says "Read by text recognition from *Quest
Diagnostics lab report* (scanned) · Open the document"; a fixed value says "typed at import by *name*". Import history
names the import "Lab results read from a scanned report" with Undo.

### 5.2 Server: starting a read

`POST /api/profiles/{pid}/documents/{doc}/read-results` (editor; session dependency; CSRF by `main.guard`):

1. `_document(db, s, pid, doc)` (404 for another profile's); refuse 400 unless its ext is in `ocr.TYPES`; refuse 409 "Its
   results are being read already" when a job of this document is queued, running or in preview (found by the upload's
   file name, step 2).
2. Make an upload (`uploads.create`, `created_by` the caller) and add one file, `<doc id>.<ext>`, streamed from the sealed
   document (`crypto.read_file` → `uploads.add_file`), then `finish(unzip=False)`. The upload is the job's input and stays
   as the import's raw file, as every upload does; it's a copy, so the document itself is untouched by an undo.
   (designer's call: the job pipeline's undo, waiting list and cleanup all work by upload.)
3. `jobs.submit(..., importer="scan-labs")`, the request's ip kept as for an upload.
4. The document's open is logged as `main._opened` does (the person is reading its content).

Answer `202 {"job": id}`; the drawer polls `GET …/jobs/{id}` as the import page does.

### 5.3 Server: reading

**The importer.** `server/importers/scan_labs.py`, `NAME = "scan-labs"`, `LABEL = "Lab results read from a scanned
report"`. `detect()` returns 0.0 always, so `importers.match` never picks it; it runs only when named.
`parse(files, scan=None)`:
- The upload must hold exactly one file named `<id>.<ext>`.
- With `scan` (OCR pages, below): read those pages.
- Without (a PDF whose pages all have text of their own): `pdf_labs._pages(rel, path)` as the PDF importer reads it
  (layout mode, its own child, its caps).
- Then `pdf_labs._layout_for` on page 1's lines, `_read_report`, and `_build(reports, warnings, document=False)`.

**Refactor of `pdf_labs`** (no behaviour change for the PDF importer, pinned by its tests):
- `_read_report` also returns, for each result, its `(page, line)`; it already counts both for warnings.
- `_build` takes `document=True`; with False it adds no `document` event and the lab events' details gain
  `"scan": {"doc": <the document event's key>}` (given by the caller).
- The keys stay `pdf-labs:…` (designer's call): a scanned copy of a report already imported from its PDF, or one read
  twice, is found as a duplicate by the preview, as the anti-goal asks. Points keep `src` the layout's `SOURCE`.

**Recognition with positions.** `ocr.layout(path, ext, codes) -> {"pages": [{"lines": [{"text", "box": [x, y, w, h],
"conf"}], "size": [w, h], "picture": (mime, bytes) | None, "source": "ocr" | "layer"}], "capped"}` in `ocr.py`:
- Runs in the **job worker**, before the child (`jobs._import` calls it when `j["importer"] == "scan-labs"`), holding a
  new lock `_results` so one such read runs at a time (as `_card` does for insurance cards), with `ocr.MAX_PAGES`,
  `MAX_SECONDS`, `MAX_PIXELS` and the Tesseract run's memory limit as they are. Tesseract and pypdf already run in limited
  processes of their own; the sandbox child that parses gets only strings (designer's call).
- A PDF goes through the `_PDF_READER` child with a new argument asking for layout-mode text
  (`extract_text(extraction_mode="layout")`, as `pdf_labs` uses) for pages with text, and the page's picture otherwise.
  A picture or a TIFF page goes to Tesseract as today.
- Tesseract is run with `-c tessedit_create_tsv=1 -c tessedit_create_txt=0` (not the `tsv` config name: the run's
  tessdata folder holds only the language links, `_tessdata`, so a config file wouldn't be found) and `--psm 6` (a
  uniform block of text keeps a table's rows whole; designer's call, to be confirmed on the fixtures against `--psm 4`).
- **Lines from words.** Words (TSV level 5, `conf >= 0`, non-empty) are grouped into rows by their vertical centres: a
  word joins the row whose centre is within half the median word height, rows sorted top to bottom, words left to
  right. A character width is the median of `width / len(text)` over the page's words. Each row's text is its words with
  `max(1, round(gap / char_width))` spaces between them, and `round((left - page's leftmost) / char_width)` spaces before
  the first: so a column gap of two or more characters becomes the two-or-more spaces `_read_report` splits on, and a
  panel heading's indent is kept for `PANEL`'s test. A row's `box` is its words' union, its `conf` the lowest word
  confidence. Linear in the words (sorting aside). The page's picture is kept for the check when it's a JPEG or PNG; a
  PNM page is converted to PNG by a small standard-library encoder (`zlib`, 8-bit grey or RGB; `ocr._png`); a fax page
  (CCITT, JBIG2) has none, and the check offers Open the document instead.

**Through the job.** `jobs._import` for `scan-labs`: `ocr.layout(...)` on the upload's plain file → passes `scan=
{"pages": [[line text, ...], ...]}` (strings only) to `importers.read` in the child (a new `scan` argument beside
`money_out`, given only to an importer with `READS_SCAN = True`). After the child: each result row's `(page, line)`
is looked up in the layout for its `box`, `conf` and the checks below, and the preview's sealed JSON gains `scan: {doc,
rows: [{ref, page, box, conf, read: {name, value, flag, unit, range}, checks: [...], keep}], pages: [{size, has_picture}]}`;
the pictures are sealed beside it (`previews/<job>.p<n>`, `crypto.write_file`) and removed with the preview
(`jobs._remove`, every path that removes a preview: confirm, discard, failure, `recover`).

**Checks on each row** (reading checks only; none says what a value means):
- `unsure`: the row's lowest word confidence under 80 (Tesseract's 0-100; designer's call, tuned on the fixtures).
- `decimals`: the printed range has decimals and the value has none, or the value has more than two more decimals than
  the range. (A dropped or doubled decimal point.)
- `flag`: the printed flag says H or L and the value is inside the printed range, or the value is outside it and no
  flag is printed while the layout prints flags. (One of the three was misread.)
- A row with any check starts with `keep: false`; others `keep: true`. A row not read as a result at all is a warning,
  as today, never a row.

**The check's changes.** `POST /api/profiles/{pid}/jobs/{jid}/scan` (editor) `{"keep": [refs], "fix": {ref: {value?,
flag?, unit?, range?}}}`: under `jobs.preview_lock`, the sealed preview is read, the kept rows (fixes applied, each fix
checked as typed lab results are: `common.value_number`, `range_text`, at most 40 characters a field) are rebuilt by
`pdf_labs._build(..., document=False)` in the server (pure work on at most a few hundred short strings), checked by
`importers.check`, `labmap.plan` and `_report` run again, and the preview is rewritten (`jobs.rewrite_preview`). The
reply is the job as `GET …/jobs/{jid}` gives it. `GET /api/profiles/{pid}/jobs/{jid}/scan/page/{n}` (editor) serves a
page's sealed picture for Show on the page, only while that job of that profile is in preview (`Cache-Control:
no-store`, `main.DOC_CSP`); the job's summary (`jobs.summary`, encrypted, what `GET …/jobs/{jid}` serves to the profile's
members as today) gains `scan: [{ref, page, box, read, checks, keep, fixed?}]` for the check card. A fixed row's detail row gains `"fixed": {"by": username, "was":
<as read>}` and its point keeps the fixed value. Confirm then saves as any import.

### 5.4 Records, activity, export and the rest

- **Origin:** `upload`, format `scan-labs`, `created_by` the caller (so Labs → Latest doesn't call the person's own
  results new to them, `latest_seen`).
- **Activity log:** the open of the document (as today), the import's own lines (start, confirm, undo) as any upload's.
- **Export everything:** the import's records as any import's; its upload's file under `uploads/<id>/`; the `scan` and
  `fixed` marks ride in the details.
- **Backups, key rotation:** nothing new at rest beyond a job's sealed preview and pictures (sealed like every preview)
  and an upload (sealed). Key rotation already re-encrypts previews and uploads.
- **Share links:** results as any results (the "Lab results" section); never the document or the page picture.
- **Demo:** the demo's documents gain a fictional scanned Quest report (the test fixture's picture), Kind Lab report.
  In demo mode the POST is refused (#1176's middleware).
- **Deletion:** Undo of the import removes its results and its upload copy (#1533), never the document. Deleting the
  document leaves the results (they're an import of their own); the lab event's "Open the document" then says "The
  document is no longer here".
- **README and docs:** the Supported sources row for PDF lab reports adds "and scanned Quest or Labcorp reports already
  in Documents (experimental: each value checked against the page before saving)"; ocr.py's docstring and the README's
  text recognition line say the stored text is for finding, and that a person can ask for a report to be read again
  for its results; docs/importers.md's layout section says layouts serve both.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A viewer starts a read, or reads another profile's document | `need(…, "editor")`; the document looked up by profile id (404 otherwise); the job and its preview routes already check the profile. |
| A crafted scan stalls the server | Tesseract and the PDF reader run as today: own processes, memory limits, per-run and per-document time limits, pixel caps from the picture's own header; one read at a time (`_results`); the parse in the sandbox child. |
| A crafted TSV line (a word with tabs or newlines in it) | The TSV is parsed by splitting on tabs with a fixed column count; rows with the wrong count are dropped; word text is cut to 200 characters and control characters removed. |
| Quadratic work on a page of many words | Grouping by sorted centres is O(n log n); a page's words capped at 20,000 (more: the page is left out with a warning). |
| Page pictures left on disk | Sealed (`crypto.write_file`), beside the preview, removed on every path that removes the preview; `recover` removes strays; a test lists the previews folder after confirm, discard and failure. |
| The page picture served to someone else | `GET …/jobs/{jid}/scan/page/{n}` (editor) serves it only for a job of that profile in preview, `Cache-Control: no-store`, `DOC_CSP`. |
| A misread saved | The anti-goal's safeguards: rows with a check start unticked; every value shown beside its place on the page; fixes marked with who; Undo. |
| The stored recognised text used for values | Not read by this path at all; a test asserts `document_text` isn't selected (a query spy). |

## 7. Testing

**Unit tests** (`tests/test_scan_labs.py`):
- Lines from words: synthetic TSV for the Quest fixture's table (word boxes laid out at fixed character widths) gives
  lines `_read_report` reads to exactly the fixture's rows (`tests/fixtures/importers/pdf-labs/generate.py`'s tables are
  the truth), indents kept, panels found; skewed rows (±0.4 line height) still grouped; two columns 1 character apart
  not split.
- Checks: `1.32` read as `132` with range `0.50-1.05` → `decimals`; printed H inside range → `flag`; conf 60 →
  `unsure`; each starts unkept; a clean row starts kept.
- Never guess: `3l`, `O.5`, `1,2.3` are warnings, never rows.
- The PDF importer's tests unchanged (the refactor).
- `_build(document=False)` gives no document event and the same `pdf-labs:` keys as the PDF import of the same report:
  the preview of a scan of an already-imported report has every result as a duplicate.
- The check route: keep and fix rebuild the preview; a fixed value is checked (a fix of `abc` for a number refused 400);
  a viewer 403; a job not in preview 409; a job of another profile 404.
- Pictures: PNM to PNG round-trip (decoded back by the test's own reader); pictures removed after confirm, discard,
  failure and a simulated restart.

**Integration** (CI's Docker job, where Tesseract is: `python -m server.ocr check` runs there today): a fictional
scanned Quest report, `tests/fixtures/ocr/quest-scan.png` (made once from the fixture generator's PDF by rasterising
at 200 dpi with a slight rotation and noise, the command in the fixture's README; no new runtime dependency) and the same
picture inside a PDF: the job reaches preview with every fixture row read, values equal to the fixture's, at most the
expected rows marked; confirm saves; undo removes the results and the upload, the document stays.

**browser_check part** (412 and 1400 px, doubled type tokens, light and dark, axe): the drawer's Read lab results on
the demo's scanned report, the check card with a "Check this" row, Show on the page (the dialog's focus trap, Escape,
the outline visible in both themes, the row's words as text), Fix… with a refused value announced, Apply, then the
review's counts. A viewer's drawer has no Read lab results.

## 8. Slices (one PR each)

1. **Lines with positions** (`ocr.layout`, the TSV run, rows from words, PNM→PNG), unit-tested, unused by the app.
   *Done when* the synthetic and fixture tests read the fixture table exactly.
2. **The importer and the job** (`scan_labs.py`, the `pdf_labs` refactor, `jobs._import`'s step, the start route, the
   drawer action, the job's stage). Preview shows the ordinary review. *Done when* the Docker integration test reaches
   preview and saves, a text PDF document reads without Tesseract, and the PDF importer's tests pass unchanged.
3. **The check of each value** (checks, sealed pictures, the check card, Show on the page, Fix…, the check route).
   *Done when* 7's check and route tests pass, rows with checks start unkept, and the browser check passes.
4. **Kind Lab report** (after Documents slice 3): the action first for that Kind, the demo's scanned report, README
   and docs words. *Done when* the demo shows it and the README row says it.

## 9. Owner decisions

1. **May a person fix a misread value in the preview, or only leave it out?**
   - *Fix it, marked (recommended):* "Fix…" takes the value, unit, range or flag as printed; the row is kept with "typed
     at import by *name*" in its record. It's what typing the result in would give, one row instead of the whole
     report, and keeps the rest of the report together. Risk: a typo by the person, the same as typing in.
   - *Only leave it out:* the preview never holds anything the person typed; a misread row is typed in afterwards on
     Sources → Type records in. Purer, but turns one misread into a second import and a separate lab event for one
     test of a panel.
   - Pick: fix it, marked.

Everything else marked "(designer's call)" above is decided here.

## Linked records (owner, 2026-12-12)

The results saved from a document's read are linked to that document through Documents' linked records (documents
design 5.9): the lab draw event gets a link `From the import` to its document, so the document's drawer lists the draw
and the draw's drawer lists the document; either can be unlinked like any import link.
