# Documents: a page of its own, adding papers, and a catalogue (design)

2026-12-11, on `dev` at 1597a641 (schema 63). Issues #1398 (proposal, with the owner's decisions of 2026-12-05) and
its slices #1399, #1400, #1401, #1402. The first copy of this design (sanguity-handoff/documents-design.md, on main at
867551b9) was checked line by line against today's code; what changed since is marked **(changed)**. Its schema
numbers 61-63 were taken by other work; this design needs three schema steps, called **DOC-1, DOC-2 and DOC-3**
here, each the next free step in `db.SCHEMA` when its PR merges; the landing order is in 2026-12-11-0.4.0-overview.md (reviewer: no fixed numbers).

Two other 0.4.0 designs build on this one: reading lab results from a scanned report
(2026-12-11-scanned-lab-results-design.md, the Kind "Lab report"'s action) and claim appeals
(2026-12-11-claim-appeals-design.md, the Kind "Appeal", its own step APL).

## 1. Intent and why

For the person who keeps their health papers in Sanguity: letters from clinics, insurance letters, scanned reports, a
photo of a discharge sheet, the advance directive. And for whoever helps them keep those papers in order (an editor on
the profile).

Today a document is a record like any other, reached the way records are:

- **Finding one** means the Timeline: pick a period, filter the kinds, scroll or search. There's no list of every
  document. Text recognition (#1129) reads every scanned document (`server/ocr.py`), but its text is reachable only
  through the Timeline's search and the palette (`POST /api/profiles/{pid}/documents/search`,
  `server/routes_ocr.py:103-108`, which answers event ids).
- **Adding one** means Add → Type records in → Letter or document (`www/js/import-records.js:64`,
  `server/manual_items.py:46`): a records form (date, time, title, kind, where) with the file as one field, one file at
  a time. Three pages of a letter photographed on a phone take three uploads and three records.
- **Keeping them in order** isn't possible: a document has its source's title and date and nothing of the person's. Key
  documents (#1135, `server/keydocs.py`) are the one exception, six kinds of legal paper kept as one profile setting
  (`keyDocs`, `server/settings.py:1153`).
- **Downloading** one saves it under the stored file's random hex name: `main._serve` names it
  `os.path.basename(path)` (`server/main.py:1827`), and the drawer's Download is `download=""`
  (`www/js/drawer.js:706`). This is #1227 item 1, moved to #1399.
- **Nothing stops the same file twice.** An upload of a letter already here makes a second document.

People who keep paper records run paperless-ngx for this. Sanguity already holds the files, encrypts them, reads their
text and knows the providers; it lacks the page and the catalogue.

## 2. Goals, non-goals, anti-goals

**Goals**

- One **Documents** tab that lists every document the Timeline shows, finds one by a word in its title, tags, From,
  note or its recognised text, and opens it in the drawer the Timeline uses.
- **Add documents** in one step: several files at once, one document of several pages, the phone's camera page by
  page; refuse a file that's already here.
- A **catalogue** that belongs to the person: Kind (fixed list), From, Tags, Note, Kept at, Filed; an **Inbox** for the
  documents added by hand until they're filed; bulk changes; a zip of several.
- **Suggestions and rules** so the same kind of letter is filed the same way; **saved views**.
- Downloads named from the date and title.

**Non-goals (0.4.0)**

- A **watched scanner folder** (owner: later), mail rules, webhooks, e-mail.
- Kinds of one's own (owner: the fixed list; tags carry everything personal).
- Documents in share links (owner: none).
- Splitting or merging a PDF's pages, custom fields, storage paths.
- Page thumbnails rendered on the server (no new dependency; see 5.3).
- Reading any value out of a document's text. The text stays for finding (ocr.py's promise). The one exception is the
  scanned-lab-results design's explicit, previewed "Read lab results from this", which re-reads the file and never
  uses the stored text for values.

**Anti-goals (a failure even if it works)**

- A document **lost**: a re-pull or an undo that drops a person's tags or note; a Delete that removes a portal's
  document, or leaves its file, its text or its raw upload behind.
- **Something applied unasked**: a suggestion or a rule's choice taking over what a person set.
- **A title, tag, note or From readable** in the database file, a backup's database, a log line or the activity log.
- A Documents page that loads every file to draw itself (a 1,000-document profile, `demo/generate.py --big`, must open
  as fast as the Timeline).
- A second way to rename a record that disagrees with the first (the catalogue's Title against the edits' rename).
- A route that lets a viewer change anything, or lets anyone see another profile's documents.

## 3. How it works today

- **Rows.** `documents(id TEXT random, profile_id, path encrypted, ext, import_id)` (`server/db.py:42-47`, `:173`). A
  document is made when an import's detail of `{"type": "file", "url": ...}` is indexed
  (`profiles.index_documents`, `server/profiles.py:252-281`); one event detail holds at most one file link, and the
  same stored file met again keeps its id (`known`). Deleting the import cascades to the document.
- **Text.** `document_text` (schema 58, `db.py`) holds each document's recognised text, encrypted; the `sanguity-ocr`
  thread reads every PDF and picture once (`ocr._next`, `ocr.read_one`, `server/ocr.py:581-650`). `ocr.search`
  (`:678-687`) scans every found text of the profile in memory for the query (lowercased, whitespace folded) and maps
  document ids to event ids by `records.document_events` (`server/records.py:1124`).
- **Titles and event links.** The records cache keeps `{doc id: title}` and `{doc id: [event ids]}` from the assembled
  details (`records._document_titles`, `_document_events`, `records.py:1103-1121`). The page's own data carries only
  some details (`records.page`, #217), so the browser can't tell which events hold a file without opening them.
- **Serving.** `GET /api/profiles/{pid}/documents/{doc}` (`main.py:1855`) checks viewer, logs the open once a session
  under the record's title (`main._opened`, `:1846`), and serves with `DOC_CSP` and `X-Frame-Options`; `HEAD` gives the
  size, unlogged (`:1862`).
- **Key documents.** `keyDocs` profile setting `{event key: {kind, kept}}`, keyed by `edits.key_of` and found by
  `edits.marked_keys` (`server/keydocs.py:52-67`, `server/edits.py:117-130`); the routes are
  `PUT/DELETE /api/profiles/{pid}/keydocs` (`server/routes_keydocs.py`), editor and up, logged as a settings change. The
  emergency card reads them through `keydocs.on_card` (`server/emergency.py:229`); the Overview lists them.
- **Tabs.** `settings.TABS` (`server/settings.py:805`) and `nav.js` `TABS` (`www/js/nav.js:382`); a tab added later is
  placed after a named tab in saved layouts by `NEW_TABS` (`settings.py:809`, `nav.js:450`). On a phone the bar has five
  places, the rest under More.
- **Add menu.** `nav.js:484-498`: Today (dose, medication, journal, reading, follow-up) and Records (waiting, upload,
  connect, type in, Health Link, records request). #1385 asks for a shorter one.
- **Export.** `export.plan` (`server/export.py`) writes `documents/<id>/<stored name>`; what people wrote rides in
  `data.json` by `PARTS` (`export.py:388`). Settings (keyDocs among them) ride in `settings.json`.
- **Bills and receipts.** A bill on Costs names its file by the event key of a document typed in
  (`costplan.lined_up`, `server/costplan.py:300-360`); a payment's receipt is a `document` event "Receipt: …"
  (`manual_items.py:481-486`). Both are documents and belong on the page.

## 4. Approaches considered

**Where the catalogue lives**

- **A. In the event (an import's rows).** Fails the anti-goal: a re-pull or an undo drops it.
- **B. As corrections (`edits` rows with new actions).** Edits find events by key and survive undo, but each edit is a
  single change with its own Undo and "not found" listing; tags, notes and filing state would flood the corrections
  list, and bulk tagging 200 documents would be 200 edits.
- **C. A profile-owned table keyed by the event's key hash, as `keyDocs`, cost marks and `med_entries` are (chosen).**
  One row per catalogued document, body encrypted, found again after a re-pull or an undo-and-redo, exported by key. Key
  documents move into it.

**Title and date of a document**

- **A. The catalogue keeps its own title and date.** Two names for one record: the Timeline shows the edit's, the page
  the catalogue's. Rejected (anti-goal).
- **B. Details' Title and Date write the existing corrections (`rename`, `date` edits, `server/edits.py`) (chosen).**
  One title everywhere, with the corrections' Undo and "as imported" kept.

**Listing documents to the page**

- **A. Ship every event's details with the page.** Breaks #217's small page.
- **B. A listing route answering `{doc id: events, ext, text state, pages}` from the records cache, joined in the
  browser with `DATA.events` (chosen).** Small, cached, no file read.

## 5. The design

### 5.1 Schema steps (each in docs/database.md, and `atrest.FIELDS` / `PLAIN` in step)

The steps are list positions in `db.SCHEMA`: each takes the next free position when its PR merges (0.3.x may still
add steps before them; the overview orders the 0.4.0 ones). A step is never a placeholder.

- **DOC-1 (slice 2):** `ALTER TABLE documents ADD COLUMN sha TEXT;` and `CREATE INDEX documents_sha ON documents(profile_id, sha);`.
  `sha` is `HMAC-SHA256(key derived from the pepper, file bytes)` hex, first 32 characters, as `records._key_secret`
  derives its key (label `b"sanguity document bytes\x00"`): it survives a key rotation (the pepper never changes) and
  says nothing about the file to someone holding only the database. NULL until worked out. Listed in `PLAIN` with why
  (a keyed hash).
- **DOC-2 (slice 3):**

  ```sql
  CREATE TABLE doc_catalog(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
      key_hash TEXT NOT NULL,          -- records.key_hashes of the event's key (edits.key_of)
      key TEXT NOT NULL,               -- the key itself, encrypted (export, follow_rebuild)
      body TEXT NOT NULL,              -- encrypted JSON: kind, keyKind, from, tags [tag ids], note, kept, filed, ruled
      created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
      changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, changed INTEGER,
      UNIQUE(profile_id, key_hash));
  CREATE TABLE doc_tags(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
      name TEXT NOT NULL,              -- encrypted
      colour INTEGER NOT NULL,         -- an index into the palette's tag set (0-11), plain
      created INTEGER NOT NULL);
  CREATE INDEX doc_tags_profile ON doc_tags(profile_id);
  CREATE TABLE doc_links(            -- (owner 2026-12-12) links between a document and other records, 5.9
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
      doc_hash TEXT NOT NULL,          -- records.key_hashes of the document's event key
      rec_hash TEXT NOT NULL,          -- keyed hash of the record's reference (5.9)
      body TEXT NOT NULL,              -- encrypted JSON: {doc: key, rec: reference}
      state TEXT NOT NULL CHECK(state IN ('linked','unlinked')),   -- 'unlinked' only hides a link the import made
      created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
      UNIQUE(profile_id, doc_hash, rec_hash));
  CREATE INDEX doc_links_rec ON doc_links(profile_id, rec_hash);
  ```

  The step also **moves Key documents**. SQL alone can't decrypt the setting, so the step inserts a one-off migration
  marker in `meta` (`k = 'keydocs_moved'`, as `labitem_keys` and `labNicknames.kept` are, docs/database.md), and at
  start-up (`main.py`'s start, and `server.manage` before any command that checks the key, as
  `settings.keep_record_names` runs, `main.py:144`, `manage.py:445`) `doccat.move_keydocs(db)` reads each profile's
  `keyDocs` setting, writes a `doc_catalog` row per mark (`kind: "key"`, `keyKind`, `kept`, `filed: true`), sets the
  setting to `{}` (not deleted: an older export's `settings.json` still names it, and restore maps it, 5.6) and clears
  the marker, all in one transaction, idempotent (a row for a key already there is left as it is). A restored backup
  from before step DOC-2 runs the step, and so the move, again. `FIELDS` gains `doc_catalog.key`, `doc_catalog.body`,
  `doc_tags.name`, `doc_links.body`; `PLAIN` gains `key_hash`, `colour`, `doc_hash`, `rec_hash` and `state` with why.
- **DOC-3 (slice 4):** `doc_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id … ON DELETE CASCADE, position INTEGER
  NOT NULL, body TEXT NOT NULL /* encrypted: match, words, field, add tags, kind, from, on */, created_by, created,
  changed_by, changed)`. `FIELDS` gains `doc_rules.body`.

Saved views (slice 5) need no step: a user-scope setting (5.8).

### 5.2 Kinds (the owner's fixed list)

Stored as a short code in the catalogue's body; the page names them:

| Code | Shown as | Default for an uncatalogued document | Its action (where one exists) |
|---|---|---|---|
| `letter` | Letter | event `k` letter or message | |
| `report` | Report | `k` procedure, visit, contact | |
| `imaging` | Imaging | `k` imaging, study | the study's details from its record |
| `lab` | Lab report | key `pdf-labs:file:*`; FHIR/C-CDA type LOINC 11502-2 | "Read lab results from this…" (scanned-lab-results design) |
| `referral` | Referral | type LOINC 57133-1 | "Add a follow-up" |
| `rx` | Prescription | type LOINC 57833-6 | a link to Medications |
| `bill` | Bill or statement | a bill's file (cost_bills), a receipt (`Receipt:` event of a payment) | "Open on Costs" |
| `insurance` | Insurance | | a link to Insurance cards |
| `appeal` | Appeal | | the appeal on Costs (claim-appeals design; added by that design's slice 1) |
| `form` | Form or consent | type LOINC 59284-0 | |
| `key` | Key document | a Key document mark | Key documents (#1135): legal kind, kept at, the emergency card's line |
| `other` | Other | anything else; every document added by hand | |

The default is worked out as the records are put together; no row is written for it. **(changed)** Importers don't
keep a document's type code today (`server/importers/fhir.py:1244-1258` uses `type` only for the title). Slice 3 has
the FHIR and C-CDA importers keep the first LOINC coding of `DocumentReference.type` (C-CDA: the document's `code`) as
`detail.docType`; a document imported before keeps its `k`-based default until its source is pulled or uploaded again.
(designer's call)

### 5.3 The Documents page (slice 1)

**Tab.** `documents`, after `timeline` (`settings.TABS`, `nav.js` `TABS`, `NEW_TABS = {..., "documents": "timeline"}`).
On a phone it goes under More by default; the bar's five places stay (owner). Edit tabs can move or hide it. Its icon:
`file-text` (the icons set has it; designer's call).

**Listing route.** `GET /api/profiles/{pid}/documents` (viewer): from the records cache, one entry per document id the
served records link to: `{doc, events: [ids], ext, pages, text: "found"|"none"|"failed"|"waiting"|"not_read"|"off",
size}` (`size` from the documents row's file, `os.path.getsize` of the sealed file less the stream overhead, as
`HEAD` works it out; cached with the records' revision). The browser joins it with `DATA.events` for title, date, kind
and source, and with the catalogue (slice 3, which the records carry as `doc` on each event, as `keyDoc` today). A
document whose every event is hidden isn't listed (the Timeline doesn't show it either). (owner 2026-12-12, with 5.9:
from slice 3 the list is of every stored document of the profile, so one whose links were all removed stays listed,
said "Not linked to any record".) Not logged (no document is
opened), like loading the Timeline.

**What a person sees (1400 px):**

```
Documents                                              [ Add documents ]   (slice 2; owners and editors)
[ All · 1y · 3y · … ]  (period bar, default All here)
┌ Filters ───────────┐  [ Search title, tags, notes and the text found in them…        ] [Sort: Date ▾]
│ Inbox (3)          │  ┌──────────────────────────────────────────────────────────────────────────────┐
│ All documents (214)│  │ ☐ 📄 Letter from Dr. Lin                Oct 26, 2026 · Letter · Dr. Lin  [Dental] │
│ Saved views …      │  │      in its text: "…your crown will be ready on…"                              │
│ Kind               │  │ ☐ 🖼 Discharge instructions             Mar 3, 2026 · Report · Mercy Hospital     │
│  Letter (41) …     │  └──────────────────────────────────────────────────────────────────────────────┘
│ Tags · From · Year │
│ Source · Key docs  │
└────────────────────┘
```

At 412 px: a Filter button opens the left column as a sheet (`menuSheet`); a row is the type icon, the title and one
line under it (date · kind). Rows are a `<ul>` of buttons-in-list, each opening the drawer; checkboxes (slice 3) are real
`<input type="checkbox">` with labels. Grid view is left out: a picture's grid tile would load and decrypt the whole
file and count as an open in the activity log for every tile; list rows show a type icon and page count instead
(designer's call; the proposal's "previews" are this).

**Search.** Client-side over title, From, tags and note (slice 3's), plus `POST …/documents/search` for the text
(existing route; `ocr.MIN_QUERY` letters). A row found by its text says "in its text" with a 120-character snippet
around the first match. **(changed)** The existing route answers event ids only; it gains `snippets: {doc id: text}`
for the page (the same text the drawer shows a viewer; a search isn't an open, so no log line, as today). The snippet is
cut on the server, never the whole text.

**Opening.** The Timeline's drawer (`openDrawer`), with **Open on the Timeline** (sets the period to the document's
year and scrolls to it). Everything the drawer does today stays: preview, Open in new tab, Download, the text panel, Key
document, Hide.

**Downloads named.** `GET …/documents/{doc}?download=1` answers `Content-Disposition: attachment` with
`filename="2026-10-26 Letter from Dr. Lin.pdf"` and `filename*=UTF-8''…`: the date (`YYYY-MM-DD` of the event) and the
title as shown, with every character outside letters, digits, space, `.,()&'-` replaced by a space, spaces folded, at
most 120 characters, never starting with a dot, the stored ext appended. Inline viewing keeps its current header. The
name is made on the server from the records cache (`records.document_title` and the event's date), never from the
request. The drawer's Download uses `?download=1`. Closes #1227 item 1.

**Empty states.**
- No documents: "No documents yet. Add a letter, a scan or a photo of a paper, or bring them in from a portal on
  Sources." with Add documents (owners and editors) or nothing (viewers: "Documents added to this profile show here.").
- No match: "Nothing matches “dental” in Kind: Letter." with **Clear filters**.
- Inbox empty (slice 3): "Nothing waiting. Documents you add wait here until you file them."

### 5.4 Adding documents (slice 2, step DOC-1)

**Entry points.** The page's **Add documents**; Add → Records → **Document** (`nav.js`, replacing nothing yet); files
dropped on the Documents page (`www/js/drop.js`). Type records in loses its "Letter or document" form
(`import-records.js:64`); the server's `document` kind stays, since Costs' bill form saves its file through it
(designer's call, so there's one way to add a document from the menu; #1385's shorter Add).

**The dialog.**

```
Add documents
  [ Choose files ]  or drop them here           (PDF, JPEG, PNG; up to the upload limits)
  3 files: letter-p1.jpg, letter-p2.jpg, letter-p3.jpg
  ( ) Each file a document of its own
  (•) One document of these pages, in this order    [↑][↓] per file
  [ Add ]  [ Cancel ]
On a phone, also: [ Scan pages ]  → camera, page after page, "Page 3 added · Take another · Done"
```

**Flow.** The browser creates an upload (`POST …/uploads`), sends each file (`PUT …/files`), finishes it, then calls
`POST /api/profiles/{pid}/documents/add {"upload": id, "files": [paths], "one": bool, "title"?}` (editor). The server,
in one transaction: checks each file (below); for `one`, writes one PDF from the pages; for each resulting document,
refuses it if its `sha` matches a document of the profile; stores the import with `records.store(origin="manual",
fmt="documents")` (a new format the import history names "Added on Documents"), one `document` event each
(title from the file name without its extension, or the given title; dated today in the person's time zone; key
`documents:<sha>`), indexed by `profiles.index_documents`; writes `documents.sha`; writes a `doc_catalog` row
`{kind: "other", filed: false}` per document (from slice 3; before slice 3 there's no Inbox); logs `documents` `{change:
"add", count}`. Text recognition wakes after commit, as today.

**Checks.** The upload limits as they are (`UPLOAD_MAX_FILE_MB`, `UPLOAD_MAX_TOTAL_MB`, no new setting). The type from
the bytes: `%PDF-` in the first 1024 bytes, JPEG SOI + a frame header (`ocr._jpeg`), PNG signature + IHDR
(`ocr.dimensions`); anything else refused naming the file. A picture's metadata is removed (`journal_photos.strip`) and
its size checked against `ocr.MAX_PIXELS`. A PDF is opened in the PDF reader's process (`ocr._pdf_pages`, `pdf_labs`'s
`_READER` pattern) only to count pages and refuse an encrypted or broken one with a plain message; nothing of it is
rendered. A zero-byte file is refused. Any refusal adds nothing: the whole Add is one transaction (designer's call:
partial adds confuse "three files became three documents").

**One document of pages.** Pages must be JPEG (a PNG is refused for this choice with "Pages for one document must be
photos (JPEG). Add PNGs as documents of their own."; PDFs can't be joined). The server writes a minimal PDF: one page per
JPEG, each an `/XObject /Image /Filter /DCTDecode` at its own pixel size, the page sized to it at 150 dpi, no metadata
(`server/pdfdoc.py` gains `from_jpegs(pages) -> bytes`; standard library only). Scan pages on a phone makes JPEGs in the
browser: `<input type="file" accept="image/*" capture="environment">`, each picture drawn to a canvas no larger than
2400 px on its long side and sent as `canvas.toBlob("image/jpeg", 0.85)`, which also drops the picture's metadata and
turns a HEIC into a JPEG wherever the browser can show it (designer's call).

**Already here.** Before storing, each document's `sha` is looked up in `documents(profile_id, sha)`. A match is
refused with "This is already here: Letter from Dr. Lin, Oct 26, 2026", naming the first event that links to it; the
other files in the Add go on only if the person chose "Skip the ones already here" in the refusal (a second request with
`skip_known: true`; designer's call). **Backfill:** a document without `sha` gets one when the OCR thread reads it (it
holds the bytes), and a once-pass after start-up works out the rest (HTML, XML, text) at most one file a second.
Until a document has one, it can't be matched; the dialog doesn't claim otherwise.

**Delete.** `DELETE /api/profiles/{pid}/documents/{doc}` (editor) is offered only for a document whose import is
`origin='manual'` and holds no event but this document's (an Add's document, or a "Letter or document" typed in on its
own before). It undoes that import (`history.undo`), which removes the event, the document row, its text (cascade), its
catalogue row (deleted in the same transaction by key hash) and its upload's raw files unless another import uses them
(#1533). Any other document shows, in the drawer's Details: "This came with an import from <source> that holds other
records, so it can't be deleted on its own. Hide keeps it out of sight." Logged `documents` `{change: "delete",
count: 1}`. A Delete is final; the drawer asks "Delete Letter from Dr. Lin? Its file and the text found in it go too."

### 5.5 The catalogue (slice 3, step DOC-2)

**Details in the drawer** (owners and editors edit in place; viewers read):

```
Details                                                     [Edit]
  Title        Letter from Dr. Lin            (a correction: rename)
  Date         Oct 26, 2026                   (a correction: date)
  Kind         Letter ▾
  From         Dr. Lin        (a provider of the records, or typed)
  Tags         [Dental ×] [Insurance ×] [+ Tag]
  Note         Crown appointment confirmed.
  Kept at      Blue folder, top drawer
  Filed        In the Inbox · [Mark filed]
  Set by rule  Tag Insurance by the rule “Blue Shield”  (slice 4)
```

- **Title and Date** call the existing corrections routes (`routes_edits.py`) so the Timeline agrees; Undo is the
  correction's.
- **Kind** `<select>` of 5.2. Choosing Key document shows the legal kind (`keydocs.KINDS`) and Kept at, which then feed
  the emergency card as before.
- **From**: a combobox of the providers the records name (the Timeline's provider list, `DATA` events' `sub`/`who`,
  worked out in the browser), or typed, at most 200 characters.
- **Tags**: the profile's tags as toggle chips plus "+ Tag" to make one. Tag management is in Settings → This person →
  **Document tags**: name (at most 60 characters, unique on the profile ignoring case), colour (a 12-colour tag set
  added to `www/js/palette.js`, each checked for 4.5:1 text contrast on its chip in light and dark; never a record
  kind's colour, #1263), rename, recolour, delete (removes it from every document, with Undo for 10 seconds, kept in the
  reply as the tag's former ids).
- **Note** (at most 2,000 characters) and **Kept at** (at most 200).
- **Filed**: a document added by hand starts unfiled; any change to Details or **Mark filed** files it. A portal's or
  an export's document has no Inbox state (owner): it's filed by its source.

**Routes** (all `need(db, s, pid, "editor")` but the reads; each with the session dependency; each in
`tests/test_security_refresh.py`'s route table and docs/security-review.md):

```
PUT    /api/profiles/{pid}/documents/{doc}/details   {kind?, keyKind?, from?, tags?, note?, kept?, filed?}  -> records
POST   /api/profiles/{pid}/documents/bulk            {docs: [ids ≤ 500], add_tags?, remove_tags?, kind?, from?, filed?}
GET    /api/profiles/{pid}/documents/zip?docs=a,b,c   viewer: a zip of up to 200 documents, streamed, never on disk
GET    /api/profiles/{pid}/doc-tags                  viewer
POST   /api/profiles/{pid}/doc-tags                  {name, colour}
PUT    /api/profiles/{pid}/doc-tags/{id}             {name?, colour?}
DELETE /api/profiles/{pid}/doc-tags/{id}             -> {undo: [catalogue ids that had it]}
POST   /api/profiles/{pid}/doc-tags/{id}/restore     {undo}
```

`/keydocs` routes stay and write the catalogue (the drawer's Key document action becomes the Kind select's, but the
routes keep working for an older page; designer's call). A `{doc}` names a document id; the server finds its first
event by `records.document_events`, the event's key by `edits.event_key`, and works on the catalogue row by that key's
hash. A document id of another profile is 404.

**How the records carry it.** `records._assemble` calls `doccat.annotate(db, pid, data)` where `keydocs.annotate` is
called today: each event that holds a file gets `doc: {kind, keyKind?, from?, tags: [ids], note?, kept?, filed?,
ruled?}` (kind always, the default when there's no row), and the data gets `docTags: [{id, name, colour}]`. A change
moves the records' revision (`records._bump`), as a key document mark does. `keydocs.on_card` reads `doc.kind == "key"`.
An unapplied row (its document gone) stays, as edits do, and comes back with its document.

**Inbox.** The left column's first item, with its count; a row in it has **Mark filed** at its end. A document added
by hand shows an "In the Inbox" chip in the Timeline too, until filed (designer's call: it's where people also look; reviewer: not "New", which Labs → Latest and What's new already use for "arrived since you
looked"). The Inbox is a filing state, not a question Sanguity can't settle, so it stays on Documents and is not a
section of Sources → Waiting for you (which 2026-12-11-needs-a-look-design.md owns); a documents import waiting at its
review is listed there as every import is (reviewer).

**Bulk edit.** Checking a row shows a bar above the list: "3 selected · Add tag ▾ · Remove tag ▾ · Kind ▾ · From… ·
Mark filed · Download · Clear". Shift+click and Shift+arrows extend the selection; the bar is a `role="toolbar"` with
its count in a polite live region. Download of one is the document; of several, the zip, each file named as 5.3 says,
two of one name numbered " (2)".

**Timeline.** Gains a Tags filter beside its kinds and shows a document row's tags as chips.

**Activity log.** `documents` action, sealed detail `{change: "details" | "bulk" | "tag" | "add" | "delete", count}`,
never a title, tag, From or note. Opening, downloading and a zip are logged as opening is today, once a session per
document (the zip logs each document in it).

### 5.6 Export, restore, backup, share links, demo, key rotation, deletion

- **Export everything:** `data.json` gains `docCatalog: [{key, kind, keyKind?, from?, tags: [names], note?, kept?,
  filed?, ruled?}]`, `docTags: [{name, colour}]`, `docRules: [...]` (slice 4); `PARTS` lists them. Each file is written as
  `documents/<id>/<YYYY-MM-DD title>.<ext>` (5.3's name; HTML records keep their folder and own name, since their pages
  link by it). The README.txt line names the new parts.
- **Restore / `server.manage import` / an export uploaded:** puts the catalogue and tags back by key and tag name (tags
  made where missing); an older export's `settings.json` `keyDocs` is turned into catalogue rows the same way the
  move does (`doccat.move_keydocs`). A row whose key matches no event stays, unapplied.
- **Backups** carry the tables (they're in the database). Restore keeps nothing of today's catalogue (it's the profile's
  data, not access).
- **Share links:** no documents, no catalogue (owner). `share_links._build` already sends none; a test pins that a
  link's view has no `doc`, `docTags` or document URL.
- **Sharing-only port (#1339):** none of these routes are on it.
- **Demo:** `demo/generate.py` gives the demo's documents kinds, tags (four: Dental, Insurance, Hospital stay, School
  forms), a From, a note on a few, two in the Inbox and one Key document, so screenshots and the public demo (#1176)
  show the page. In demo mode every write here is refused by #1176's route policy (`route_policy.DEMO`, owned by the demo-mode
design: each route here gets its verdict in the slice that adds it); the page shows no Add documents.
- **Key rotation:** the new encrypted columns are in `atrest.FIELDS`, so `rotate` re-encrypts them; `sha` and
  `key_hash` are pepper-keyed, unchanged by a rotation (pinned by a test).
- **Deletion:** a profile's deletion cascades the three tables. An import's undo leaves catalogue rows (they're the
  profile's), except Delete's own import (5.4). Docs/database.md's "What a deletion removes" gains them.
- **Diagnostic report (#1118):** counts documents, catalogue rows and tags; never names (the fields are in the
  diagnostic design's list, which owns them).

### 5.7 Suggestions and rules (slice 4, step DOC-3)

**Suggestions.** When a document added by hand has its text read (`ocr.read_one` finishes with `found`), the OCR
thread works out, from the text and file name, and keeps in the catalogue row's body as `suggest`: a **date** (the
first full date in the first 2,000 characters, `MM/DD/YYYY`, `Month D, YYYY`, `D Month YYYY` or ISO; never a date after
today), a **From** (the longest provider name of the profile's records found as whole words, case-insensitive), and a
**title** (the first line of 4 to 80 characters with at least two words, not a date, address or phone line). The Inbox
row shows "Suggested: Oct 26, 2026 · Dr. Lin · “Crown appointment” [Use these] [Not these]". Nothing applies without a
click. **(changed)** ocr.py's docstring promises the text is for finding only; suggestions are shown only to someone who
can open the document, never stored outside its catalogue row (encrypted), and never act alone, which the docstring and
README say.

**Rules.** Settings → This person → **Document rules** (owners and editors): "When the text or file name has [any of
these words | all of these words | this phrase] ___, add tags ___, set kind ___, set From ___." At most 100 rules, 20
words each, 200 characters a phrase. Matching is lowercase, whitespace-folded, whole words by a set lookup over the
text's tokens (any/all) and `str.find` for a phrase: linear in the text, no patterns (#1221 item 11's ReDoS). Rules run
when a document is added and again when its text is read, in order; each choice is recorded in `ruled` ({field: rule
id}); a field a person set (`set_by_person`) is never changed by a rule. **Apply to existing documents…** runs one rule
over every document, shows "Would tag 14 documents" first, then applies with Undo (the former bodies kept in the reply,
restored by `POST …/doc-rules/{id}/undo`). Rules apply to every document of the profile, the Inbox's or not
(designer's call: a rule tagging a portal's insurance letters is the point).

Routes: `GET/POST /api/profiles/{pid}/doc-rules`, `PUT/DELETE …/doc-rules/{id}`, `POST …/doc-rules/{id}/apply`
(`{"dry": true}` first), `POST …/doc-rules/{id}/undo`; editor; logged `documents` `{change: "rule", count}`.

### 5.8 Saved views (slice 5)

**Save this view** keeps the filters, search and sort under a name, for the account on that profile: a user-scope
setting `documents.views` (`{profile uid: [{name, filters, q, sort}]}`, at most 20 per profile, sealed), as
#1402 says ("the account's own"). A saved view can be pinned to the Overview as a card of its five newest documents
(the Overview's card kit, `overview.js`). Deleting a profile leaves its entry unread; it's cleaned at the account's next
settings write.

### 5.9 Linked records (owner, 2026-12-12; slice 3b, in step DOC-2)

A document links to any number of records, and a record to any number of documents.

- **What can be linked:** any record a drawer opens: events (visits, stays, lab draws, procedures, claims, messages,
  immunizations, letters), and the records Sanguity keeps itself: bills, plan years, appeals, follow-ups, records
  requests, medications on the person's own list, conditions, journal entries. A record's **reference** is
  `{type: "event", key: edits.key_of(...)}` for an event and `{type: "<kind>", id}` for the others (bill, appeal,
  followup, request, med, journal); `rec_hash` is the same keyed hash as `key_hash` over its canonical JSON, so a
  re-pull keeps an event's links as it keeps its catalogue.
- **Links an import made** (the file a record came with, today's only link) are shown as "From the import". People can
  **unlink** them: a `doc_links` row with `state = 'unlinked'` hides that link and survives re-imports; Undo deletes
  the row. Links people make are rows with `state = 'linked'`; Unlink deletes them, with Undo.
- **Never lost:** a document with no links left is still on the Documents page, said "Not linked to any record", and
  can be linked again or deleted (5.4).
- **A document's drawer:** "Linked records" under Details: each as its kind's icon, title and date, opening its drawer;
  "From the import" marked; Unlink on each (owners and editors). **+ Link a record** opens a picker: a search over the
  profile's records (title, provider, date, kind), the same day's and the same provider's offered first.
- **A record's drawer:** "Documents": each linked document's title, Kind and date, opening it in the document drawer;
  Unlink on each. **+ Attach a document**: pick one already here (the same search over documents, the record's day
  first) or **Add a new one**: the Add documents flow (5.4), saved, linked to this record and put in the **Inbox** as
  any hand-added document (owner's pick, 2026-12-12).
- **Roles:** viewers see links; owners and editors make and remove them (`need(editor)`), each logged in the
  activity log ("Linked <document> to <record>", "Unlinked …, from the import"), titles never in URLs or logs.
- **Routes:** `POST /api/profiles/{pid}/documents/{doc}/links` `{rec}`, `DELETE …/links/{rec_hash}`; the listing
  route and the records' `doc` field carry each document's links; a record's drawer reads them from the cache by
  `rec_hash`. A link to a record that no longer exists (an import undone, a bill deleted) is kept but shown as
  "A record that's no longer here", with Unlink.
- **Other designs use these links** rather than their own: claim appeals' letters (its `docs` list becomes links from
  each letter to the appeal) and scanned lab results (results read from a document are linked to it).
- **Export, restore, deletion:** `doc_links` rows go into Export everything beside the catalogue and come back with
  it; deleting a document or a record removes its rows; a profile's deletion cascades. Share links: unchanged (no
  documents). Demo data: a few links (a visit's letter, a bill's statement).
- **Tests:** link, unlink and Undo both ways; an import link unlinked stays unlinked after a re-pull; a document with
  no links stays listed; a viewer gets 403 on both routes; another profile's record can't be linked (404); export →
  import keeps links; an appeal's letters and a scan's results show as links; the picker at 375 px with axe.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A viewer changes the catalogue, adds or deletes | Every write route `need(…, "editor")`; the route table test fails on a new route without a role; a viewer's page has no controls (but the server is the check). |
| Another profile's document by id | Every lookup joins `profile_id`; a foreign id is 404, admins included (`need` is by membership). |
| A file name or title in a header injects or breaks it | Names made on the server from the cleaned title (5.3), quoted, `filename*` encoded; a test with quotes, slashes, `\r\n`, a leading dot, 2,000 characters and right-to-left marks. |
| A hostile PDF or picture | Bytes-typed, size-capped before reading, PDFs only opened in the limited child process, pictures stripped and pixel-capped; joining pages handles JPEG headers only, never decodes. |
| A zip bomb / huge zip download | The zip is of stored documents, at most 200 per request, streamed (`zipfile` over a generator, as Export everything), compressed only for non-compressed types (`export.STORED`). |
| A title, tag, note, From or rule word on disk in clear | Encrypted columns in `atrest.FIELDS`; the at-rest test greps the database file for a fixture's words. |
| "Already here" leaks that a file exists on another profile | The lookup is within the profile only; the hash is keyed by the install's pepper. |
| The activity log says what a document is about | Counts only; opens keep today's title line (#342), which owners already see. |
| ReDoS in rules | No patterns; matching linear by construction; a 10 MB text against 100 rules under a time bound in a test. |
| Delete removes too much | Only an import holding the document alone; the undo path is history.undo's, already tested for raw files (#1533). |
| A text snippet in search answers | Only for viewers and up of the profile, the same text the drawer shows; cut to 120 characters; POST body, never in a URL. |
| CSRF on the new routes | `main.guard`'s check covers every non-GET; the zip download is GET with no side effect beyond the open log. |

## 7. Testing

**Unit and server tests** (`tests/test_documents.py`, new):
- Listing: every document of a fixture profile the served records link to is listed; a hidden one isn't; another
  profile's 404; a viewer gets 200.
- Download name: table of titles → names (quotes, slashes, CR/LF, emoji, 300 characters, `.htaccess`, empty title →
  `2026-10-26 Document.pdf`).
- Add: three files → three events, three documents, one import; four JPEGs with `one` → one PDF of four pages that
  pypdf opens and `ocr.read` reads; a PNG with `one` refused; a renamed `.exe` as `.pdf`, a broken PDF, an encrypted
  PDF, a zero-byte file, a file over the cap: each a 400 with its plain message and no rows written (count rows before
  and after; property-style over random byte strings with Hypothesis if #1342 lands, else 200 seeded random blobs).
- Already here: the same bytes twice refused naming the first; same name, other bytes added; the backfill gives a
  pre-DOC-1 document its sha; a key rotation leaves sha and key_hash as they were.
- Delete: removes event, document row, file, `document_text`, catalogue row and the raw upload file (paths checked on
  disk); refused (409) for a portal's document; a viewer 403.
- Catalogue: a re-pull (fixture FHIR import, undo, import again) keeps kind, tags, note, From; Title edits a rename
  correction; viewer 403 on every write; tag delete removes from all and restore puts back; Key document marks of a
  schema-63 fixture database come through the move (5.1) unchanged and `emergency.card` says the same lines (golden).
- Export → import into a new profile gives the same catalogue and tags; an old export with `keyDocs` in settings.json
  gives the catalogue rows, as the move does.
- Rules: a rule tags a new insurance letter; a person's change survives the rule running again; `apply` dry run
  counts, apply changes, undo restores; 10 MB × 100 rules within 2 s on CI.
- Suggestions: none applied without Use these; a date after today never suggested.
- `tests/test_security_refresh.py`: the new routes' roles, `FIELDS`/`PLAIN` for every new column.

**browser_check parts** (one per slice, at 412 and 1400 px, light and dark, with the type tokens doubled, #1364; axe
clean): the Documents tab with the demo's documents; search finding a word only in a scan's text; the Filter sheet on a
phone; Add documents with three files and with Scan pages (a fake camera input in the check); the drawer's Details
editing and the Inbox; bulk bar keyboard use (Shift+arrows, the toolbar's live count); a viewer's page with no Add,
no checkboxes, no Edit. Failure cases: the Already here refusal is announced (`role="alert"`) and focus goes to it.

## 8. Slices (one PR each, in order)

1. **The page over what's there** (#1399, no schema): tab, listing route, list, facets (Kind from 5.2's defaults, Year,
   Source, Key documents), search with snippets, drawer with Open on the Timeline, named downloads, empty states.
   *Done when* every document the Timeline shows is listed and none it hides, a word only in a scan's text finds it, a
   download is named "2026-10-26 Letter from Dr. Lin.pdf" (server test with hostile titles), a viewer browses, and the
   browser checks pass.
2. **Adding** (#1400, step DOC-1): Add documents, one document of pages, Scan pages, drop, Add → Document, Already
   here, Delete, the sha backfill, Type records in's form removed. *Done when* the tests of 7 for Add, Already here
   and Delete pass and an editor can add and delete while a viewer gets 403.
3. **The catalogue** (#1401, step DOC-2): Details, Kind (with `docType` kept by the FHIR and C-CDA importers), From,
   Tags and their settings card, Note, Kept at, Inbox and Mark filed, bulk edit and zip, the Timeline's Tags filter, Key
   documents moved, export and restore. *Done when* a re-pull keeps the catalogue, a viewer can't change it, the
   emergency card says the same as before the upgrade, export → import round-trips, and every new column is in
   `FIELDS` or `PLAIN`. A closing check (ACC, ENC, IN, OUT, DATA in depth, plus the app test) follows this slice.
3b. **Linked records** (owner 2026-12-12; its table is in step DOC-2, so it lands with or right after slice 3): 5.9.
   *Done when* 5.9's tests pass and every document stays listed after its links are removed.
4. **Suggestions and rules** (#1402 part 1, step DOC-3). *Done when* 7's rule and suggestion tests pass.
5. **Saved views and the Overview card** (#1402 part 2). *Done when* a saved view is one account's alone (another
   account on the profile doesn't see it) and the card lists the view's five newest.

## 9. Owner decisions

The owner's decisions of 2026-12-05 stand (fixed Kind list, Inbox only for hand-added, no documents in share links,
slices 1-3 first, watched folder later); this design keeps them. One new question:

1. **Should a rule (slice 4) act on portal documents, or only on the ones added by hand?**
   - *All documents (recommended):* the point of rules is "every Blue Shield letter is Insurance", and most letters
     come from portals. A person's own choice still always wins, and Apply to existing is previewed with Undo.
   - *Only hand-added:* the Inbox's documents alone; quieter, but portal documents stay uncatalogued unless done by hand
     or in bulk.
   - Pick: all documents.

Everything else marked "(designer's call)" above is decided here.
