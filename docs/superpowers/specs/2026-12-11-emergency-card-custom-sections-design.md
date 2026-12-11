# Emergency card: custom sections (design, 2026-12-11)

Short design, agreed with the owner on 2026-12-11. One PR. No schema step.

## Intent

The emergency card (`server/ecard.py`, `server/emergency.py`, `www/js/emergency.js`) has eleven fixed sections. People
need to carry things that fit none of them, from what a responder must know ("Hearing aid in left ear") to what helps
later ("Pets at home", "Religious wishes"). A custom section gives them a heading of their own and lines under it.

- **Goals:** a person adds a section with their own heading, types its lines, places it, and chooses whether it is on
  the printed card and the lock-screen image, like any section.
- **Non-goals:** suggestions from the records into custom sections; custom fields inside Personal details; formatting.
- **Anti-goals:** a custom section crowding out medical sections on the wallet card or the QR code; anything on the
  card the person didn't put there.

## Approaches

1. **Custom sections in the card setting (chosen).** Same shape as fixed sections, own heading. Reuses the editor,
   order, print/lock choices and every file.
2. One fixed "Other" section: one heading for unrelated things; rejected.
3. A free-text notes box: prints as one block, can't go on the lock screen line by line; rejected.

## Design

- **Data** (`emergency.card`, sealed): `sections` gains entries with ids `custom-1` … `custom-5`, each
  `{heading, print, lock, lines: [{text, from: ""}]}`; `order` may hold those ids anywhere after `alerts`.
  `check()` accepts at most 5 (`MOST_CUSTOM = 5`), a heading 1-40 characters cleaned by `_text` (controls and bidi
  overrides removed, as #1561), lines with the existing `MOST_LINES`/`MOST_TEXT`; a custom id without a heading, past
  5, or not matching `custom-[1-5]` is dropped. An id missing from `order` goes at the end. `empty()` is unchanged, so
  a card saved before loads as it was.
- **Defaults:** a new custom section is on the printed card (`print: true`) and off the lock screen (`lock: false`),
  as the fixed sections other than the lock screen's five.
- **Editor** (Profile → About → Emergency card): "Add a section" under the last section, asking for the heading
  (Save disabled until it has one; at 5, the button says "Up to 5 sections of your own"). A custom section shows its
  heading with Rename and Remove (Remove asks first: "Remove “Pets at home” and its 3 lines?"), and the same line
  editing, Up/Down and "On the printed card" / "On the lock screen" switches as the others. Suggestions never target it.
- **View and files** (`emergency.view`): a custom part is `{id, heading, lines, print, lock, nouns: ("line", "lines")}`,
  so the wallet's overflow reads "and 2 more lines". The page and wallet PDF and the lock-screen image draw it like any
  part. `pdfLines` covers its heading and lines (characters the PDF fonts change are said, as today).
- **QR code** (`qr_text`): custom parts come after every fixed part, so they are left out first when the code is full;
  what's left out is said as today (`qr.left`, `qr.lockLeft`).
- **Roles and routes:** no new route; `PUT /api/profiles/{pid}/emergency` (owners and editors) carries it, its version
  check (409) unchanged. Viewers see it and can make the files.
- **Export, backup, demo:** in the profile's `settings.json` as the card already is. The demo card gains one custom
  section ("Pets at home") so the demo shows it.

## Tests

`tests/test_emergency.py`: a card with custom sections saved and read back; heading blank,
41 characters, controls and bidi characters; a 6th section dropped; a bad id dropped; order with a custom id before
`alerts` corrected; an older card unchanged; view nouns; QR order (a full code drops custom parts first and says so);
page and wallet PDFs hold the heading; the lock image's parts include a custom section only with `lock`. A browser
check: add, rename, reorder and remove a section in the editor at 375 px, with the axe check.

## Left to the builder

Exact editor layout within the existing card editor's pattern; the wording of the overflow and limit messages within
the style above.
