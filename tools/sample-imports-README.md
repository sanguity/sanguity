# Sanguity sample imports

Fictional files for trying Sanguity's imports. Every person, provider, clinic, insurer and value in them is made up;
none of it is anyone's real health record. They are the importers' own test samples, from Sanguity 0.3.7
(`tests/fixtures/importers/` in the repository), one zip per kind of export.

Each was imported end to end on 0.2.0 (upload, review, save), and the counts below are what that gave.

## How to import one

1. Make a profile to test in: profile menu → **New profile** (any name). Samples are different made-up people, so a
   profile each keeps them apart. Several in one profile also works, to see how sources sit together.
2. **Sources → Upload files**: drop a zip on the page, or pick it. There's no need to unzip it first; a phone can upload
   the zip as it is.
3. Sanguity recognises the kind of file and shows a review: what's new, what's already there, and any notes about what
   it left out. Save it from the review.
4. Look where the list below says. Undo is in the toast after saving, and in **Sources → Import history**.

Some samples are messy on purpose (a row with a date that can't be read, a document with no date). The review says
what it skipped; those notes are listed below so you know they're expected.

## The samples

| Zip | What it is | What lands | Expected notes in the review |
|---|---|---|---|
| 01-epic-mychart-export | An Epic MyChart "download my record" export (Willowbrook): visits, results, admissions, messages, letters, documents | 15 records, 5 lab series, 2 clinic weights | One result and one letter with no date left out; one file in documents/ not named like Epic's |
| 02-apple-health-with-health-records | An Apple Health export with Health Records (clinical records from a hospital) | 5 records, 2 lab series, 2 conditions, a medication, a little phone data | — |
| 03-apple-health-ecg | An Apple Health export with Apple Watch ECG recordings | 3 ECG recordings (each with its waveform) and 2 irregular rhythm notifications, on the **Timeline** (ECG & rhythm); a day of steps in **Body and activity** | — |
| 04-ccda-health-summary | A C-CDA health summary (XML), as many portals export | 10 records, 10 lab series, 3 conditions, 2 medications | One medication with no start date skipped |
| 05-ccda-er-visit | A C-CDA summary of one emergency visit | 4 records, 3 lab series (troponin among them) | — |
| 06-ccda-short-summary | A short C-CDA summary | 2 records, a condition | — |
| 07-carespace-oncoemr-export | A CareSpace / OncoEMR portal export, with a pathology PDF | 17 records, 17 lab series, an upcoming appointment, 2 conditions, 2 medications | — |
| 08-carespace-export-no-clinic-name | The same kind of export without the clinic's name | 10 records, 10 lab series | The clinic isn't named: rename the source |
| 09-fhir-patient-everything | A FHIR "patient everything" bundle | 10 records, 6 lab series, an appointment, 2 conditions | A smoking note and an attachment inside the records skipped |
| 10-fhir-portal-download | A portal's FHIR download (one bundle) | 7 records, an appointment, 2 conditions, a medication | — |
| 11-fhir-ndjson | FHIR as NDJSON files (one resource type per file) | 5 records, 3 lab series (kidney function) | — |
| 12-fhir-apple-health-records | Apple Health's clinical records as FHIR | 6 records, a lab series, 2 conditions | — |
| 13-fhir-one-test-two-units | One test reported in two units (mg/dL and mmol/L) | 4 records, 3 lab series | — |
| 14-fhir-blue-button-claims | Medicare Blue Button claims (FHIR) | 6 claims in **Costs → Claims**, a prescription | One cancelled claim skipped; one claim replaced by its adjustment |
| 15-bcbs-claims | Blue Cross Blue Shield member claims (claims.json) | 5 claims in **Costs → Claims** | — |
| 16-uhc-claims | UnitedHealthcare member claims (claims.json) | 6 claims in **Costs → Claims** | — |
| 17-claims-spreadsheet | An insurer's claims spreadsheet (EOB CSV) | 5 claims in **Costs → Claims** | — |
| 18-payments-spreadsheet | Payments from a bank or budgeting app (CSV) | 5 payments, in **Costs → Payments and bills** | Amounts are negative, so read as money paid out; one row with no date skipped |
| 19-lab-spreadsheet-us | A lab results spreadsheet, US style (comma, month/day) | 9 records, 6 lab series | Three bad rows skipped (no test name, 04/31/2025, no value) |
| 20-lab-spreadsheet-european | The same, European style (semicolons, decimal commas, German names) | 7 records, 4 lab series | — |
| 21-lab-spreadsheet-tab-separated | The same, tab-separated with ISO dates | 6 records, 3 lab series | One row dated "yesterday" skipped |
| 22-lab-spreadsheet-excel-utf16 | The same, saved by Excel as UTF-16 text | 4 records, a lab series | — |
| 23-lab-spreadsheet-ambiguous-dates | Dates like 03/04/2025 that could be read either way | 4 records, a lab series | Read as month/day: check the dates |
| 24-quest-lab-report-pdf | A Quest lab report (PDF); PDF reports are experimental | 27 lab series from one draw | — |
| 25-labcorp-lab-report-pdf | A Labcorp lab report (PDF); experimental | 21 lab series from one draw | — |
| 26-sanguity-export | An export from Sanguity itself (**Export everything**, on the profile's page) | 5 records, 2 lab series, a claim, a milestone | One linked document isn't in the export |
| 27-sanguity-data-folder | A Sanguity data folder from an older install | 2 records, an appointment | One document link points outside the upload |
| 28-firefly-iii-export | A Firefly III transactions export (CSV), from Firefly III 6.2 or later: 12 transactions | The review offers 6 categories, 2 tags and 2 budgets; with the categories Medical, Pharmacy and Dental chosen and deposits counted as refunds, 5 payments (4 paid, 1 refund) in **Costs → Payments and bills**; the other 4 withdrawals and deposits aren't kept | 1 transfer, 1 balance entry (the opening balance) and 1 in another currency (a payment in euros) left out |
| 29-firefly-iii-export-6-1 | The same 12 transactions, exported by Firefly III 6.1 (another column order, amounts as stored) | The same as 28 (the same 5 payments for the same choice); uploaded after it, nothing new, since the keys are the same | The same as 28 |
| 30-ofx-bank-and-card-statement | An OFX 1.02 (SGML) download with a checking account and a card: 15 transactions | The review offers the 2 accounts and the words clinic, dental and pharmacy. With the card ticked as all care and those words, 6 payments (5 paid, 1 refund) land in **Costs → Payments and bills**; the other 9 aren't kept | 1 transfer and 3 fees and interest left out |
| 31-ofx-2-xml-statement | The same checking account as an OFX 2.1.1 (XML) download, 2 Oct to 3 Dec: 6 transactions | With the same choice, 4 payments. Uploaded after 30, only the 3 Dec visit is new, since the keys are the same | 1 fees and interest left out |
| 32-qfx-card-statement | A Quicken (QFX) card download with merchant codes: 7 transactions | The review offers the card, the words clinic and lab, and "Merchants whose code says health care (2)". With the codes and those words, 3 payments | — |
| 33-ofx-without-transaction-ids | An OFX download whose transactions carry no ids: 3 transactions, two of them alike | With the savings account ticked as all care, 3 payments (both alike kept) | — |
| 34-qif-quicken-export-with-categories | A Quicken export (QIF) of a checking account and a card, with categories, subcategories, a split and transfers: 13 transactions | The review offers 10 categories, "Medical and its subcategories (6)" first. With Medical ticked, 6 payments (5 paid, 1 refund) land in **Costs → Payments and bills**, one of them the pharmacy part of a split; the other 7 aren't kept | 3 transfers and 1 with no category left out |
| 35-qif-bank-download | A bank's QIF download with no categories, its dates written 3/ 2'26: 8 transactions | The review offers the file as all care and the words clinic and pharmacy. With those words, 3 payments (2 paid, 1 refund) | — |
| 36-qif-card-dates-either-way | A card's QIF download whose dates (04/01/2026 to 04/11/2026) could be month first or day first: 8 transactions | The review asks how dates such as 4/1/2026 read. With "1 April 2026, month first" and the words clinic and lab, 2 payments | — |
| 37-qif-decimal-commas | A QIF with day-first dates (02.03.2026) and decimal commas (-1.234,56), with categories: 5 transactions | With Health ticked, 2 payments | 1 transfer left out |
| 38-payments-bank-download | A bank's spreadsheet (CSV) download, Date, Description and Amount: 8 transactions, a card's and an account's number among the descriptions | Read whole first: 8 payments (6 paid, 2 refunds), each long number kept as its last four. Under Change, with Every row is care unticked and the words clinic, dental and pharmacy, 4 payments (3 paid, 1 refund) | — |
| 39-actual-budget-export | An Actual Budget export (CSV) of every account, with categories and a transfer: 8 transactions | Read whole first: 8 payments. Under Change, the review offers 5 categories; with Medical and Pharmacy ticked, 3 payments (2 paid, 1 refund), the HSA card's number kept as its last four | — |
| 40-actual-budget-account-export | An Actual Budget export (CSV) of one account's view, with a split | Read whole first: the split's two parts and 2 other payments, 4 in all; under Change, its 4 categories | 1 with an amount of zero (the split's own row) left out |

"Records" are the Timeline's entries (visits, results, procedures and so on). "Lab series" are the tests in **Labs**.

## Worth trying

- Upload the same zip twice: the second review says it's all already there.
- Undo an import from its toast or **Sources → Import history**, then upload it again.
- 19 to 23 in one profile: the same kind of file in five shapes.
- 01 and 26 in a profile with the demo data (**Settings → Install → General → Demo profile** adds one) to see sources
  side by side.

Found something wrong? Report it on GitHub Issues: https://github.com/sanguity/sanguity/issues
