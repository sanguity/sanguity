# Costs: payments from finance-app and bank exports (design)

2026-12-11. Issue #1164 (milestone 0.4.0). No schema step (the remembered choices are a profile setting, §5.2).

Rewritten 2026-12-11 after the owner's decision not to connect to finance apps or bank aggregators: no Firefly III
API, no SimpleFIN, no Plaid. Costs' existing payments upload learns to read the files those apps and banks already
let a person download. Nothing in this design contacts anything outside the server.

## 1. Intent and why

**Who it's for.** A person who keeps track of their money in Firefly III, Actual Budget, Quicken-style software or
just their bank's and HSA provider's websites, and wants Costs' "what you paid for care" filled in from what they
already have, without retyping it or trimming a spreadsheet by hand first.

**The problem today.** Payments reach Costs typed in (server/manual_items.py, kind "payment") or as a payments
spreadsheet (server/importers/payments_csv.py, #1163). The spreadsheet reader matches common column spellings
(payments_csv.py:50-65) and reads a whole file: every row becomes a payment (payments_csv.py:257-333). So a
budgeting app's full export, with groceries, rent and salary, either goes in whole or the person cuts it down in a
spreadsheet program first. OFX, QFX and QIF, the formats nearly every US bank, card and HSA site offers, aren't read
at all. And the uploaded file itself stays, sealed, as the import's raw file, in Export everything and in backups
(server/uploads.py:1-10), with every non-medical row in it.

The owner's decision (2026-12-11), which replaces the issue body's proposal of a Firefly connection and a bank
aggregator:
- the payments upload recognises **Firefly III's** and **Actual Budget's** transaction CSV exports, maps their columns
  automatically, and the person picks which categories or tags count (Medical, Health, HSA…); only those rows are
  kept, the rest dropped before anything is stored;
- it reads **OFX/QFX and QIF** files from banks, cards, HSA providers and other apps, OFX parsed safely (SGML 1.x and
  XML 2.x; XML through the hardened readers the repo requires);
- the existing preview, undo and claim matching stay as they are.

## 2. Goals, non-goals, anti-goals

**Goals**
- A Firefly III or Actual Budget transaction export dropped on Upload is recognised as such, its columns mapped with
  no questions, and the review asks only which categories (and, for Firefly, tags and budgets) are care.
- An OFX, QFX or QIF file is recognised and read; the review asks which accounts in it are wholly for care (an HSA or
  FSA card) and which payee words pick out care in the others; a QIF with categories is chosen by category instead.
- The choice is remembered per profile and format, applied at the next upload's first read, shown in the review with
  "Change", and editable on Settings → This person → Costs.
- Only the chosen rows reach the preview, the database, the activity log or an export. The uploaded file itself is
  dropped once the import is saved.
- Payments arrive as ordinary `outOfPocket.payments` entries, so the claim matching (oop.py:417-440), the same-payment
  check (oop.py:315), HSA/FSA tags (oop.py:270), premiums apart, bills and the tax-year report work unchanged.
- Each format has its own source label ("From a Firefly III file you uploaded"…), said the same in Costs, its editor
  and the tax-year CSV.

**Non-goals**
- Any connection to a finance app, a bank or an aggregator (owner, 2026-12-11). The README line "Sanguity doesn't
  connect to banks, cards or HSA accounts" stays true and stays on the page.
- Other apps' native formats (GnuCash's book, YNAB's export, Monarch's, Quicken's .qdf, Moneydance's): their CSVs go
  through the plain payments-CSV reader as today, and most of them also write QIF or OFX.
- OFX investment, loan or bill-pay messages (INVSTMTRS, LOANSTMTRS, BILLPAY): only bank and card statements
  (STMTRS, CCSTMTRS) carry payments. Balances in a file are never read.
- Guessing what's medical by machine (a classifier, merchant lookups). The person's own categories, accounts and
  words decide; the only built-in hints are a list of payee words and OFX's merchant codes, both shown and editable.

**Anti-goals (a failure even if it works)**
- A transaction the person didn't choose (a grocery run, a salary, rent) is in the database, a preview file, the
  activity log, a log line, Export everything or the diagnostic report, even sealed. Its only stay is the uploaded
  file while its review waits (§5.4), and in memory while it's read.
- Category names or counts of non-medical spending shown to anyone but the person reviewing that upload.
- A parser that can be made to expand entities, fetch anything, or hold the server's memory or time (#1186).
- Costs suggesting what to pay or judging a bill.
- A source label in Costs that says "bank", "account" or "export" (the #1163 wording check, browser_check.py:10437).

## 3. How it works today

- **Upload → job → preview → save** (server/jobs.py:1-35). The browser sends the files (uploads.py), a job reads them
  in a sandboxed child (`registry.in_child("server.importers:read", …)`, jobs.py:736), `importers.read`
  (server/importers/__init__.py:251) picks the importer by `detect` scores (`match`, :104; THRESHOLD 0.2) and calls
  `parse`; the preview is sealed in `profiles/<id>/previews/<job id>`; confirm saves it as one import, undone from
  the import history (server/history.py).
- **Read again from the review.** `jobs.reread` (jobs.py:599) puts a previewed job back in the queue with options in
  `_opts[jid]` (today only `money_out`, the sign flip of #1199, for importers with `MONEY_OUT = True`); the child gets
  them through `read(found, name, files, cycle, money_out, reported)`. Route `POST /api/profiles/{pid}/jobs/{jid}/reread`
  (server/routes_jobs.py:92), editor role. The review card shows the signs and a flip (www/js/import-jobs.js:565-582).
- **The payments reader.** payments_csv.py: header found among the first lines (`_header`, :101), columns by
  spelling (`FIELDS`, :50), `detect` 0.85 for date + payee + amount (:118), signs per file (`_out_sign`, :208),
  `group_of` (:183) for what it was for, keys `payments-csv:h:<hash>` with `:2`… for repeats (:326), so an overlapping
  upload adds only what's new. Reuses csv_labs' reading of text, delimiters and dates (`_read_text`, `_date_order`,
  `_timestamp`).
- **Raw files kept.** A saved import's upload stays as its raw files (uploads.py:1-10); `uploads.drop_files`
  (uploads.py:716) takes files out of a ready upload, used today to strip an export's activity log (#918,
  export.py:355).
- **Sources.** `oop.source` (oop.py:129) gives "typed", "file" (format `payments-csv` or key `payments-csv:`) or
  "records"; labels in `oop.SRC_LABELS` (:81), `costs.js OOP_SRC` (www/js/costs.js:343, with a fallback regex at :351)
  and the tax-year CSV (server/taxreport.py:23). "Came different ways" (a different `src`) is evidence two payments
  are one (oop.py:336).
- **XML safety.** ccda.py refuses any `<!DOCTYPE`/`<!ENTITY` before parsing, caps bytes and tags, and parses with
  `xml.etree.ElementTree.XMLParser` under a memory budget (ccda.py:120-214); apple_health.py streams expat with
  parameter entities off and entity declarations refused (:187-280). docs/importers.md "Rules": standard library,
  ElementTree/expat only, every upload hostile, `@says_impossible_dates`. tests/test_importer_redos.py times every
  importer regex on hostile text.
- **Profile settings.** settings.py `define(…, scope="profile")`, sealed when `private` (the default; settings.py:15,
  :47), shown on Settings → This person; section "costs" (:1129) holds `costs.taxStart`.
- **Words.** Costs' empty state (costs.js:199) and sources.html:85 say Sanguity doesn't connect to banks, cards or
  HSA accounts.

## 4. Approaches considered

**A. Teach payments_csv.py more spellings.** Firefly's `destination_name` as payee, Actual's `Payee`. Smallest change,
but the reader still keeps every row, can't tell a Firefly withdrawal from a transfer, and has nowhere to ask about
categories. Doesn't meet the owner's "only those rows are kept".

**B. One importer per format, sharing a choosing step (recommended).** `payments_firefly`, `payments_actual`,
`payments_ofx` (OFX and QFX) and `payments_qif`, each with its own exact `detect` and field rules, over a shared
`_payments.py` (the choice, the filter, keys, signs, `group_of`, the row cleaning). The job reads twice when needed:
first for the choices (names and counts, no payments), then, with the choice, for the chosen rows. Precise detection,
each format tested against its own fixtures, and payments_csv untouched.

**C. A general "finance file" importer** that sniffs the format inside one module. Fewer registry entries, but one
large module with four parsers, and the import history and source labels lose which app the file came from.

**Recommendation: B.** It reuses the job, preview and reread machinery; the only cross-cutting change is a second
reread option (`choose`) beside `money_out`.

## 5. The design

### 5.1 The formats and how each is read

All four are standard library only, read in the sandboxed child like every import (#1186), decorated
`@says_impossible_dates`, and clean every text cell as payments_csv does (control and direction characters out,
length caps). Amount checks through `common.too_much_money`. Each returns at most `MAX_ROWS` (50,000) rows read;
past it the file is refused in plain words.

**Firefly III transaction export (CSV)** — `payments_firefly`, format `payments-firefly`.
Header, confirmed from Firefly III's source, `app/Support/Export/ExportDataGenerator.php` `exportTransactions()`:
- 6.2 and later (main): `user_id, group_id, journal_id, created_at, updated_at, group_title, type, currency_code,
  amount, foreign_currency_code, foreign_amount, primary_currency_code, pc_amount, pc_foreign_amount, description,
  date, source_name, source_iban, source_type, destination_name, destination_iban, destination_type, reconciled,
  category, budget, bill, tags, notes`, then the journal meta fields from Firefly's config
  ([main](https://github.com/firefly-iii/firefly-iii/blob/main/app/Support/Export/ExportDataGenerator.php));
- 6.1.x: `user_id, group_id, journal_id, created_at, updated_at, group_title, type, amount, foreign_amount,
  currency_code, foreign_currency_code, description, date, source_name, source_iban, source_type, destination_name,
  destination_iban, destination_type, reconciled, category, budget, bill, tags, notes`
  ([v6.1.25](https://github.com/firefly-iii/firefly-iii/blob/v6.1.25/app/Support/Export/ExportDataGenerator.php)).
- `detect`: 0.95 when the header holds `journal_id`, `group_id`, `type`, `amount`, `date`, `description`,
  `source_name`, `destination_name`, `category`, `tags` (by name, any order, extra columns allowed), above
  payments-csv's 0.85 (which a Firefly file also scores, through `description`/`amount`/`date`).
- Dates are ATOM timestamps (`2026-03-02T00:00:00+01:00`): the day is the first ten characters, the person's own
  calendar day, never converted to the server's zone. Withdrawals are written negative, everything else positive.
  Tags are joined with a comma and no space.
- Rows: `type` Withdrawal → a payment (amount made positive); Deposit → a refund (negative) when it carries a chosen
  category, tag or budget; Transfer, Opening balance, Reconciliation, Liability credit → skipped (money between the
  person's own accounts, an HSA contribution, isn't a payment) and counted in the report. Payee: `destination_name`
  for a withdrawal, `source_name` for a deposit. Paid with (`account`): the asset side (`source_name` for a
  withdrawal, `destination_name` for a deposit), so "HSA – Fidelity" tags itself HSA (oop.py:270). Memo:
  `description`; `notes` not kept (free text, often long). For: `group_of(category, description, payee)`. IBANs never
  kept. A split transaction is one row per journal, each with its own category and tags, so splits filter naturally.
- Currency: the file's most common `currency_code` is read; rows in another are skipped and counted ("2 in another
  currency weren't brought"). (designer's call: Costs shows dollars, and a converted amount wouldn't match a claim.)
- Key: `payments-firefly:` + `hkey(group_id, journal_id, date)`. Stable across overlapping exports, so a second
  export adds only what's new. Firefly's ids are per install; the date in the key keeps two installs' journal 17 apart.
- Choices: its categories, tags and budgets, each with how many rows carry it.

**Actual Budget transaction export (CSV)** — `payments_actual`, format `payments-actual`.
Header, confirmed from Actual's source, `packages/loot-core/src/server/transactions/export/export-to-csv.ts`
([master](https://github.com/actualbudget/actual/blob/master/packages/loot-core/src/server/transactions/export/export-to-csv.ts)):
- `exportToCSV`: `Account, Date, Payee, Notes, Category, Amount, Cleared, Reconciled`;
- `exportQueryToCSV` (the account page's Export, the transactions as shown): `Account, Date, Payee, Notes,
  Category_Group, Category, Amount, Split_Amount, Cleared`, with a UTF-8 BOM. A split's parent row has `Amount` 0,
  its total in `Split_Amount` and Notes starting "(SPLIT INTO n)"; each child's Notes start "(SPLIT k OF n)".
- Text cells starting `=`, `+`, `-`, `@`, tab or CR are written with a leading apostrophe (formula-injection guard):
  one leading `'` before one of those is taken off.
- Amounts are written as stored (`integerToAmount`, outflows negative). The date is passed through unformatted; it is
  Actual's `YYYY-MM-DD` as its queries give dates, **to be confirmed with a fixture captured from a real install**
  (slice 3's "done when"); the reader also takes the other date shapes csv_labs reads, in case.
- `detect`: 0.95 for a header beginning `Account, Date, Payee, Notes` that has `Category` and `Amount` and either
  `Cleared` or `Split_Amount` (BOM ignored).
- Rows: negative → payment; positive with a chosen category → refund; a split parent (Amount 0 with Split_Amount) →
  skipped, its children carry the categories; rows with no category can't be chosen (transfers between on-budget
  accounts have none). Payee: `Payee`; paid with: `Account`; memo: `Notes` without the "(SPLIT …)" prefix; for:
  `group_of(Category, Notes, Payee)`.
- Key: as payments-csv's, `payments-actual:h:` + hash of date, account, payee, amount, notes, `:2`… for repeats
  (Actual's export carries no id).
- Choices: categories, grouped under `Category_Group` where the file has it; ticking a group ticks its categories.

**OFX and QFX** — `payments_ofx`, format `payments-ofx`.
- `detect`: 0.98 when the first 4 KB hold `OFXHEADER:` (1.x), or `<?OFX` (2.x), or `<OFX>`; also by extension
  `.ofx`, `.qfx`, `.qbo` with `<OFX>` anywhere in the first 64 KB. QFX is OFX with Intuit's `<INTU.BID>`, ignored.
- **OFX 1.x (SGML).** Header lines (`OFXHEADER:100`, `DATA:OFXSGML`, `ENCODING`, `CHARSET`) then an SGML body whose
  leaf elements aren't closed (`<TRNAMT>-40.00`). Read by a small tokenizer of our own, no SGML library and no DTD:
  it scans `<` to `>` (a tag) and text up to the next `<`, linear, no regex that can backtrack; aggregates are the
  fixed set it needs (OFX, BANKMSGSRSV1, CREDITCARDMSGSRSV1, STMTTRNRS, CCSTMTTRNRS, STMTRS, CCSTMTRS, BANKACCTFROM,
  CCACCTFROM, BANKTRANLIST, STMTTRN); any other tag is a leaf whose text is ignored unless it's one of the fields
  below; an unclosed or stray aggregate end is tolerated as SGML allows. Text is decoded per `ENCODING`/`CHARSET`
  (USASCII, UTF-8, 1252, else Latin-1); only `&amp; &lt; &gt; &quot; &apos;` and numeric character references are
  decoded; nothing else is an entity.
- **OFX 2.x (XML).** Refused before parsing if it declares a `DOCTYPE` or `ENTITY` (ccda's `DECL`/`DECL16` check,
  moved into `common.refuse_xml_decls` and used by both), capped in bytes (25 MB) and tags (ccda's `MAX_TAGS` rule),
  then parsed with `xml.etree.ElementTree.XMLParser` and a target that keeps only STMTTRN fields and account ids,
  under a memory budget as ccda's `_Budget` (docs/importers.md: "Parse XML with xml.etree.ElementTree … never with
  anything that does" fetch entities). The `<?OFX …?>` processing instruction is read for the version only.
- Fields read from each STMTTRN: `TRNTYPE`, `DTPOSTED` (first 8 digits as the day; a timezone suffix ignored),
  `TRNAMT` (signed: negative is money out), `FITID`, `NAME` or `PAYEE/NAME`, `MEMO`, `CHECKNUM`, `SIC` when present.
  From the account: `BANKID`, `ACCTID`, `ACCTTYPE` (or "card" for CCACCTFROM). Balances (LEDGERBAL, AVAILBAL) are
  never read.
- Rows: negative → payment; positive → refund only when it matches a payee-word rule (a clinic's refund), never under
  a whole-account rule (an HSA's deposits are contributions). Payee: NAME (+ PAYEE/NAME); paid with: the account's
  label (below); memo: MEMO, or "Check 1042" from CHECKNUM.
- Key: `payments-ofx:` + `hkey(BANKID, ACCTID, FITID)` (one hash over all three, so no key reveals an account number); FITID is unique per account by the OFX spec, so
  overlapping downloads add only what's new. Where FITID is missing (some banks), the payments-csv hash of date,
  payee, amount, memo with repeats counted.
- Account label: account type and the last four characters of ACCTID ("Checking …4471", "Card …0921"); the full
  number is never kept or shown.

**QIF** — `payments_qif`, format `payments-qif`.
- `detect`: 0.98 when the first non-blank line starts `!Type:` (Bank, CCard, Cash, Oth A, Oth L) or `!Account` or
  `!Option:`; `!Type:Invst` and memorised lists are skipped.
- Records end at `^`; fields by first letter: `D` date, `T`/`U` amount, `P` payee, `M` memo, `N` number, `L`
  category or `[Transfer account]`, `S`/`E`/`$` split category, memo, amount. Dates: `3/ 2'26` (an apostrophe year is
  2000s), `03/02/2026`, `2026-03-02`, `02.03.2026`; the month/day order is settled per file by csv_labs'
  `_date_order`, with its warning when nothing settles it. A `!Account` block names the account (`N`), used as paid
  with.
- Rows: `[Transfer]` categories skipped; negative → payment; positive with a chosen category → refund. A split record
  counts only its chosen splits' amounts, as one payment (memo: the split memos). Category hierarchy: `Medical:Doctor`;
  choosing `Medical` includes its subcategories.
- When the file has no `L` lines at all (most banks' QIF), it's chosen as OFX is: whole file or payee words.
- Key: `payments-qif:h:` + hash of date, account, payee, amount, memo, with repeats counted.

### 5.2 Choosing what counts

**The choice** (JSON, per format):
- Firefly: `{"categories": [names], "tags": [names], "budgets": [names], "deposits": true}`. A row counts if it
  carries any one chosen. `deposits`: deposits with a chosen one are refunds (default true).
- Actual: `{"categories": [names], "groups": [names]}`.
- QIF with categories: `{"categories": [names]}` (a parent includes its subcategories).
- OFX, and QIF without categories: `{"whole": [account lookups], "words": [words], "codes": true}`. `whole`: every
  money-out row of that account counts (an HSA or FSA card). `words`: in the other accounts, a row counts if its payee
  or memo contains one of these words (case and spacing evened, whole-word start match). `codes`: a row whose `SIC`
  is one of the care merchant codes counts (MCC/SIC 4119 ambulance, 5047 medical equipment, 5122 drugs, 5912 drug
  stores and pharmacies, 5975 hearing aids, 5976 orthopedic goods, 8011 doctors, 8021 dentists, 8031 osteopaths,
  8041 chiropractors, 8042 optometrists, 8043 opticians, 8049 podiatrists and other practitioners, 8050 nursing
  care, 8062 hospitals, 8071 medical and dental labs, 8099 health services). (designer's call)
- The words start as a suggestion, shown and editable: the profile's own claims' providers and pharmacies, worked out
  locally (`oop.words` of each claim's `prov`, the 30 most frequent), plus "pharmacy", "dental", "dentist",
  "medical", "clinic", "hospital", "optometr", "urgent care", "lab", "physical therapy", "orthodont".
  (designer's call)

**The two reads.** Each of the four importers sets `CHOOSES = True`. `importers.read` passes `choose` (the choice, or
None) to a `CHOOSES` importer's `parse(files, choose=…)`:
1. **No choice yet** (first upload of that format to the profile): `parse` returns no payments and `"choices"`:
   the category/tag/budget/group names with row counts (Firefly, Actual, QIF), or the accounts (label, a keyed
   lookup, rows) and the suggested words with how many rows each would pick (OFX, QIF without categories), plus totals
   ("412 transactions from 1 Jan to 30 Nov 2026"). The job waits in `preview` with `summary.choices` (sealed, as the
   summary is today) and a preview file holding nothing.
2. **With a choice**: `parse` filters in the child, before returning, and returns only the chosen rows as payments,
   plus counts ("412 read, 23 kept; 3 transfers and 2 in another currency left out") and `"choice"` (what was
   applied). Non-chosen rows never leave the child process.

**Where the choice comes from.**
- The review sends one: `POST …/jobs/{jid}/reread {"choose": {...}}`. `jobs.reread` (jobs.py:599) is widened: for a
  `CHOOSES` importer, `choose` is checked against what the review offered (every name in `summary.choices` or
  `summary.choice`'s offered list, every account lookup offered, words at most 60 of at most 40 characters each, no
  other keys) and passed as `_opts[jid]["choose"]`; `money_out` still works beside it. 400 for anything else, never
  echoing the text.
- **Remembered:** a profile setting `costs.paymentChoices` (settings.py, section "costs", `scope="profile"`, private so
  sealed, owners and editors change it as every profile setting): `{"firefly": {…}, "actual": {…}, "qif": {…},
  "ofx": {…}}`. Saved from the choice of each import as it's confirmed (not at reread: a choice tried and discarded
  isn't remembered). At the next upload, `jobs._read` passes the profile's remembered choice for that format, so the
  first read already filters and the review shows the result with the choice above it and "Change".
- OFX `whole` remembers each account by `HMAC(salt, BANKID+ACCTID)` with its label, the salt a random value kept
  inside the same sealed setting (`"ofx": {"salt", "whole", "words", "codes"}`); the account number itself is never
  stored.

No schema step: the choice is one sealed setting row per profile (settings table, version 18's). (designer's call;
F9 in the overview is updated: this design no longer takes FIN.)

### 5.3 Data

- **Payments:** ordinary `outOfPocket.payments` entries `{d, payee, group, amount, account, memo, est: false, key,
  hsa?}`, keyed as in 5.1. No new tables.
- **Sources:** `oop.source(fmt, key)` gains `"firefly"`, `"actual"`, `"ofx"`, `"qif"` by format or key prefix
  (`payments-firefly:` …). `oop.SRC_LABELS`, `costs.js OOP_SRC` (and its fallback regex at :351) and taxreport gain:
  "From a Firefly III file you uploaded", "From an Actual Budget file you uploaded", "From an OFX or QFX file you
  uploaded", "From a QIF file you uploaded". None says "bank", "account" or "export" (the #1163 check). A payment from
  one of these and the same one from a plain CSV or another format "came different ways", which oop counts once
  (oop.py:336), no change.
- **Import history:** the import's format names the app ("Firefly III transactions", the importer's LABEL); its
  summary keeps the file names (`summary.files`), because the file itself goes (5.4) and history.py's `_names`
  (:95) reads the manifest: it falls back to `summary.files` when the upload is gone. (designer's call)

### 5.4 The uploaded file

- While the review waits, the upload is kept sealed as any upload (the reread needs it).
- **At save**, the upload's files read by a `CHOOSES` importer are dropped (`uploads.drop_files`, in the save's
  transaction's aftermath as `_drop_upload` is, jobs.py:551) and the upload removed when empty. The import keeps only
  its chosen payments.
- **At discard** it goes as today.
- **Left waiting:** a `CHOOSES` job in `preview` for 7 days is discarded by the job sweep at start and daily
  (jobs.py:96's pass gains it), with an activity entry "Discarded after 7 days waiting" (designer's call). Waiting for
  you lists it meanwhile as an import to review (needs-a-look F3).
- **Export everything** leaves out the files of an upload whose job is waiting in preview under a `CHOOSES` importer
  (export.py's upload listing filters by job state and importer). A backup made in that window holds it sealed, as it
  holds every other upload; it ages out with the backup. Said in the review: "The file is kept, encrypted, only until
  you save or discard this, then deleted."

### 5.5 Routes and roles

No new routes. Uploading and reviewing are today's: `POST …/uploads…`, jobs routes, `…/jobs/{jid}/reread` (editor,
routes_jobs.py:96), confirm and discard (editor), undo (editor). The setting goes through `PUT …/settings` with its
scope's rule (owners and editors). Viewers see the payments in Costs as today, never the choices or a review.

DEMO verdicts (overview F1): nothing new; the reread and settings routes are READ_ONLY in demo already.

### 5.6 What a person sees

**Sources → Upload files**, the About words (sources.html:85) become: "Payments for care: a spreadsheet (CSV) with a
date, who was paid and the amount; a Firefly III or Actual Budget transactions export; or an OFX, QFX or QIF file
from your bank, card or HSA provider's website. You choose which categories or accounts are care, and only those
payments are kept. Sanguity doesn't connect to any of them." The upload input's accept list gains `.ofx,.qfx,.qbo,.qif`.

**The review, first time (no choice remembered):**
```
Firefly III transactions · firefly-export-2026-12-01.csv
412 transactions, 2 Jan – 30 Nov 2026. Which are care? Only those are kept; the rest aren't saved.
  Categories   [x] Medical (31)  [x] Pharmacy (12)  [ ] Groceries (88)  [ ] Rent (11)  … Show all 24
  Tags         [x] HSA (9)  [ ] Vacation (14)  … Show all 7
  Budgets      [ ] Health (40)  [ ] Household (120)
  [x] Count deposits in these as refunds
  [Read with these]   [Discard]
The file is kept, encrypted, only until you save or discard this, then deleted.
```
OFX / QIF without categories:
```
OFX file · statement-1130.qfx
186 transactions in 2 accounts, 1 Oct – 30 Nov 2026. Which are care? Only those are kept.
  Every payment from this account is care:   [x] HSA card …0921 (14)   [ ] Checking …4471 (172)
  In the others, payees with these words:    [Lakeside] [CVS] [dental] [pharmacy] [clinic] … [+ Add a word]
                                             would pick 9 of 172
  [x] Merchants whose code says health care (6)
  [Read with these]   [Discard]
```
Checkboxes in fieldsets with legends, counts in the label text; the word list is a chip input with each chip's
remove button named ("Remove dental"); the "would pick" line is a live region updated from counts the first read
returned per word (no reread per keystroke; a word typed new shows "counted when read"). At 320 px each group stacks.

**The review, with a choice:** today's payments preview (samples, duplicates, signs), headed by:
```
Read with your choice for Firefly III files: categories Medical, Pharmacy; tag HSA.   [Change]
412 transactions read, 52 kept. 3 transfers and 2 in another currency left out.
```
Change reopens the first-time form with the choice ticked; Read with these rereads.

**Costs → Payments and bills:** each payment's source line says its label (5.3). Costs' empty state (costs.js:197)
says "Upload a payments file: a CSV of what you paid (date, payee, amount), or a file from Firefly III, Actual Budget,
or an OFX, QFX or QIF download, made yourself from where you keep track." The hint sentence "Sanguity doesn't connect
to banks, cards or HSA accounts: payments are what you type in or upload." stays.

**Settings → This person → Costs → Payments files: what counts as care** (`costs.paymentChoices`): per format
remembered, a line "Firefly III: categories Medical, Pharmacy; tag HSA [Change] [Forget]"; OFX's accounts by label,
words as chips. Change opens the same form, without counts (no file). Forget removes that format's choice; the next
upload asks again.

### 5.7 Notifications, activity, export, backup, share links, demo, key rotation, deletion

- **Notifications:** none.
- **Activity:** the import's entries as today (counts by kind; the importer name). The reread logs
  `{"action": "choose", "importer", "kept": n, "read": n}`: counts only, never a category, word, payee or amount.
  The setting's change is logged as settings changes are (its key; the value is sealed and not logged).
- **Export everything:** the payments in `outOfPocket.payments` with their keys and VIA stamps (oop.stamp), so loaded
  elsewhere they are counted once; `costs.paymentChoices` with the profile's settings (sealed setting exported as the
  others are). Never the dropped files (5.4).
- **Backup:** nothing new; the setting row is in the database.
- **Share links / visit summary:** unchanged; a share link showing Costs' payments shows the source label.
- **Demo (#1176):** uploads are refused in demo; demo/generate.py gives the demo profile a few payments keyed
  `payments-firefly:` and `payments-ofx:` (fictional, one matched to a claim, one HSA card), so the labels show
  (overview F4; finance slice 6).
- **Key rotation:** the setting is sealed in `settings.sealed`, which rotation already re-seals; the OFX lookups use
  the salt inside it, so nothing else changes.
- **Deletion:** the payments go with the import's Undo and the profile's deletion; the setting cascades with the
  profile. Undo doesn't forget the remembered choice (it's the person's, not the import's).
- **Diagnostic report (#1118):** the four import formats join its fixed list of formats; `costs.paymentChoices` is in
  `SETTINGS_OUT` (sealed, personal); per profile, whether a choice is remembered per format (bools). Never names,
  words or counts of rows read.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| XML entity expansion or external entities in an OFX 2.x file | `DOCTYPE`/`ENTITY` refused before parsing (shared `common.refuse_xml_decls`, ccda's check, both UTF-8 and UTF-16); ElementTree/expat only; bytes and tag caps; memory budget in the target |
| An SGML OFX that makes the tokenizer slow or large | Linear scan, no backtracking regex; text runs capped (4 KB per leaf); at most `MAX_ROWS` STMTTRN; nesting capped (64); test_importer_redos covers every new pattern; the sandboxed child's time and memory limits (#1186) |
| A crafted QIF or CSV (huge lines, endless splits) | csv_labs' reading limits; splits per record capped (250); rows capped |
| Non-medical transactions retained | Filtered in the child; only chosen rows returned; the raw file dropped at save, discard or after 7 days; left out of Export everything while waiting; tests grep the DB, previews, activity and logs for non-chosen payees and amounts |
| Category names of spending shown to others | `summary.choices` sealed, returned only by the job's own GET to owners and editors (as every review); never in the activity log, history or diagnostic report |
| Account numbers kept | Only a label with the last four characters and an HMAC lookup; IBANs (Firefly) and BANKID/ACCTID never stored |
| Formula injection when the tax-year CSV is opened in a spreadsheet | taxreport already guards cells; payee and memo text from these files go through it unchanged |
| A reread naming categories the review didn't offer (probing) | Refused 400 unless every name was in the offered list, without echoing text |
| Wrong sign or a transfer counted as a payment | Format rules per type (Firefly `type`, Actual split parents, QIF `[Transfer]`, OFX whole-account credits not refunds); counts of what was left out shown in the review |

docs/security-review.md: the V5.5 deserialization row gains OFX 2.x beside C-CDA, and a line on the SGML tokenizer.

## 7. Testing

Fixtures (all fictional, under tests/fixtures/importers/): `payments-firefly/` (6.2+ header and 6.1 header, a
withdrawal, a tagged deposit, a transfer, a split, another currency, groceries and rent rows), `payments-actual/`
(both export shapes, a split parent and children, an apostrophe-guarded payee, a BOM), `payments-ofx/` (OFX 1.02
SGML with two accounts, OFX 2.1.1 XML, a QFX with INTU.BID, one without FITIDs, one with SIC codes), `payments-qif/`
(Quicken-style with `!Account`, categories, subcategories, splits and transfers; a bank's QIF without categories,
`'26` dates). Each with its `.expected.json`. A fixture captured from a real Firefly III and a real Actual install
(anonymised with tools/anonymise.py and by hand) replaces or joins the hand-made ones in slices 2 and 3.

Unit (tests/test_importers.py, tests/test_payments_formats.py):
- Detection: each fixture picks its importer above payments-csv; a plain payments CSV still picks payments-csv; a
  claims or lab spreadsheet picks none of these.
- First read without a choice: no payments, choices with counts; the preview file holds no records.
- With a choice: exactly the expected rows; Firefly transfer and opening balance skipped; deposit as refund only when
  chosen and `deposits`; Actual split parent skipped and children kept; QIF parent category includes children,
  splits counted by chosen parts; OFX whole-account credits not refunds, payee-word credits refunds, SIC codes.
- Keys: the same export twice, and two overlapping exports, add each payment once; an OFX without FITID falls back.
- Dates: Firefly ATOM with a +14:00 zone keeps its own day; QIF `3/ 2'26`; an ambiguous file warns.
- **Nothing else kept:** after an upload of 200 rows with 5 chosen and the save: the database (decrypted), the
  profile folder (decrypted files), the activity log, captured logs and an Export everything zip hold none of the
  other 195 payees or amounts; the upload's file is gone; history still names the file.
- Waiting 7 days: the sweep discards the job and its upload; Export everything made while waiting leaves the file out.
- Reread: a name not offered, an unknown key, 61 words, a 41-character word → 400 without echo; `money_out` still
  works with `choose`.
- Remembered: a confirmed import saves the setting; a reread alone doesn't; the next upload of that format is read
  with it; Forget makes the next ask again; an OFX account remembered by lookup, the number not stored.
- XML: an OFX 2 with `<!DOCTYPE` or `<!ENTITY` (UTF-8 and UTF-16) refused with the plain message; 3,000,001 tags
  refused; SGML nesting 65 deep refused; a 4 MB single leaf capped.
- ReDoS: test_importer_redos picks up every new pattern.
- Costs: a Firefly payment matches a claim (amount = patient share, payee shares a word); the same payment from a
  plain CSV and an OFX counted once; HSA card account tags HSA; source labels in oop, costs.js and the tax CSV agree.
- Roles: a viewer can't reread or confirm (403), can't change the setting.

browser_check parts:
- Upload a Firefly fixture: the choose form (fieldsets, counts), tick Medical, Read with these, preview, save; Costs
  shows "From a Firefly III file you uploaded", matched to a claim; undo removes them.
- Upload the OFX fixture: whole-account tick, a word chip added and removed by keyboard; screen-reader names
  ("Remove dental"); the live "would pick" line; 320 px, 200 % text, light, dark, forced colours.
- A second Firefly upload: "Read with your choice…" with Change.
- Settings → This person → Costs: the remembered line, Forget.
- The #1163 wording check (browser_check.py:10437) still passes: no Costs text says bank, account or export except
  the empty page's sentence.

## 8. Slices (one PR each, in order)

1. **Shared choosing.** `_payments.py` (filter, keys, cleaning, the care codes and words), `CHOOSES` in
   `importers.read`, `jobs.reread` widened with `choose`, `costs.paymentChoices` setting, the raw-file drop at save,
   the 7-day sweep, Export everything's filter, history's `summary.files` fallback, the review's choose form (generic,
   driven by `summary.choices`). *Done when:* a test importer with `CHOOSES` goes through both reads, its file is gone
   after save, and the reread refusals pass.
2. **Firefly III.** `payments_firefly.py`, fixtures for both headers, source label in oop/costs.js/taxreport.
   *Done when:* the Firefly unit tests and the "nothing else kept" test pass, and a captured real-install export reads.
3. **Actual Budget.** `payments_actual.py`, fixtures for both export shapes. *Done when:* its tests pass and a
   captured real-install export reads (confirms the date shape).
4. **OFX and QFX.** `common.refuse_xml_decls` (ccda moved onto it, its tests unchanged), the SGML tokenizer, the XML
   target, `payments_ofx.py`, whole-account and words choices, SIC codes, account lookups. *Done when:* the XML and
   SGML safety tests and the OFX fixtures pass.
5. **QIF.** `payments_qif.py`, categories with hierarchy, splits, the no-category path. *Done when:* its fixtures pass.
6. **Words, settings page, demo, docs.** Sources' and Costs' words, the Settings → Costs line, the accept list,
   demo/generate.py's payments, README (Costs row: "Payments are typed in or uploaded: a spreadsheet, a Firefly III or
   Actual Budget export, or an OFX, QFX or QIF file"), docs/importers.md (the four importers), docs/security-review.md,
   the diagnostic fields, CHANGELOG. *Done when:* the browser_check parts pass.

No schema step; any order after slice 1 for 2-5.

## 9. Owner decisions

1. **The plain payments CSV (#1163): same choosing and file drop?** Today it keeps every row of a bank's CSV and the
   file itself.
   - (a) Yes, both: its review also offers "Every row is care" (default, as a hand-made file is) or payee words, and
     its file is dropped at save. Consistent; a person who uploaded a whole bank CSV is protected the same way.
   - (b) The file drop only; every row still kept.
   - (c) Leave it as it is.
   **Recommended: (a)**, as a seventh slice after slice 1. It changes #1163's behaviour, so it's asked.
   **Decided (owner 2026-12-11): (a).**

## Overlaps with other 0.4.0 work

- **Records that need a look (F3):** a payments file waiting for its choice is an import to review, listed as any; no
  section of its own.
- **needs-a-look's column matching** also widens `jobs.reread` (with `columns`); both add a key beside `money_out`.
  Whichever lands second rebases; the checks are per importer flag (`CHOOSES` here, its `columns` summary there).
- **Diagnostic report (#1118):** the four formats and the `SETTINGS_OUT` entry (F6).
- **Demo (#1176):** fictional payments under the new keys (F4); no routes.
- **Claim appeals:** payments matched to a claim feed what was paid on it; no conflict.
- **Outside kinds (F2):** none added: nothing here contacts anything. The pattern's owner is now the off-site backups
  design.
