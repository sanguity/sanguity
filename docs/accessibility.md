# Accessibility: WCAG 2.2 AA

Sanguity aims to meet [WCAG 2.2](https://www.w3.org/TR/WCAG22/) at level AA on every page: the records (Overview,
Body and activity, Medications, Timeline, Labs, Costs), the event drawer, Sources, Sharing, Settings (its You and Install, the Account and Admin pages before #991), the
first-run guide, the provider finder, sign-in, setup and a shared page (`share.html`). This page lists each
criterion, how it was checked, what was fixed in the review (#202), and what's still open.

Two kinds of check keep it that way. **Automated**, on every pull request (`tests/browser_check.py`, in CI):

- **axe-core** (Deque's engine, version 4.12.1, MPL-2.0) runs its WCAG 2.0, 2.1 and 2.2 A and AA rules on about a
  hundred pages and states in light and dark: each records tab (Labs as charts and as a heatmap, both also as
  tables), the drawer for a lab result, a claim, a medication, a letter and a visit, the app's own dialog (with a
  box to type in), the More… period menu, a kind's ⋯ menu, the app's bar's two menus (Add and yours), every group of Sources,
  Sharing, Settings (with You and Install), the guide, the provider finder and the sign-in page; and, under the real
  Content-Security-Policy, the shared page, setup, and a fresh install's empty tabs. A serious or critical finding
  fails the check; moderate and minor ones are listed under a passing one. axe comes from the
  [`axe-playwright-python`](https://pypi.org/project/axe-playwright-python/) package, pinned and hash-checked in
  `requirements-dev.txt`; only its bundled `axe.min.js` is used, put into the page by Playwright's `evaluate`, which
  the CSP doesn't apply to. The app never loads it, and its CSP is unchanged.
- **The keyboard**: Tab from the top and Shift+Tab from the bottom of each records tab and a group of each page, at
  375 px where the top bar is tallest: every stop must look different when it has focus, and none may be wholly
  under the sticky top bar or a sticky header. (The app's bar is the top bar, with the tabs at a phone's foot, under
  701 px; an icon rail down the left from 701 to 1099 px; and the sidebar at 1100 px and wider. The rail and the
  sidebar are beside the page, over none of it.)
- **Reflow and spacing**: every records tab and every group of every page at 320 px (1280 px at 400% zoom), and at
  375 px with WCAG's text spacing applied (line height 1.5, letter spacing 0.12em, word spacing 0.16em, paragraph
  spacing 2em): nothing scrolls sideways, and no control is cut off or overlaps another.
- **Forced colours** (Windows' high contrast): the filled buttons keep an edge.
- **Sign-in** fields carry `autocomplete` (username, current-password, one-time-code) so a password manager fills
  them, and pasting isn't stopped.

The earlier checks still run too: the skip link, page titles and the shared status line (#209), the app's own
dialog (#210), charts with tables and out-of-range marks that aren't colour alone (#60), every page at 375 px (#61).

**By hand**, in Chromium (Playwright, light, dark and forced colours, 1400, 375 and 320 px): the list below.
What can't be done here is a pass with a real screen reader: see [Still open](#still-open).

## The criteria

| Criterion | How it was checked | What the review changed |
| --- | --- | --- |
| 1.1.1 Non-text content | axe; read the code | Nothing: icons (Lucide's, from one SVG sprite since #257, in place of Unicode glyphs) are `aria-hidden` in a button or link that is named (the ✕ "Remove …", the ✎ "Rename …"), or labelled; ▲ and ▼ stay text, the out-of-range marks; charts have a label and a table (#60). A document shown in a frame is named by its title now. An ECG recording's trace (#182) has no table of its 15,360 samples, which would say nothing a table can show: it takes focus with a summary of what it is (length, sample rate, lead, the device's classification), ← and → step through it saying the voltage, a table beside it sums it up, and Download as CSV gives every sample. |
| 1.3.1 Info and relationships | axe; read the code | Claims, paid amounts, prescriptions, a medication's listings and fills, and a result's components each open from a button in the row (below). A Costs column's sort is said with `aria-sort`. A field marked wrong when typing lab results in points to the message saying why (`aria-describedby`). |
| 1.3.2 Meaningful sequence, 1.3.3 Sensory characteristics | read the pages | Nothing found. |
| 1.3.4 Orientation | 375 and 320 px, a phone on its side | Nothing found: both orientations work. |
| 1.3.5 Identify input purpose | read the forms | Nothing found: sign-in, setup and the account page's fields have `autocomplete` (username, current-password, new-password, one-time-code). |
| 1.4.1 Use of colour | #60, #193; looked again; #250 | **Fixed** (#250): out of range is ▲/▼ as well as red, and a lab day on the Timeline with a result out of range has a red ▲ over it (it was a 2 px red dot). On the Labs charts, procedures and imaging were ▼ like a result below range, told apart only by colour: a procedure is a ● now and imaging a ■, in the legend too. Since #301 each kind drawn on or under a chart has a shape of its own (`KIND_SHAPE`, util-app.js: a procedure a plus, imaging a square, a symptom a star, a side effect a hexagon, a note a bar), so no shape means two things, and the Legend lists only the kinds drawn in the dates shown. On/off chips differ by a tick and tint. |
| 1.4.3 Contrast (minimum) | axe on every state, both themes | **Fixed.** The muted grey was 3.4:1 on the light theme (`--muted`, 5.2:1 on the page since #254); filled blue buttons with white text were 4.4:1 in light and 3.6:1 in dark (an `--accent-fill` token, navy since #254, ink since the refresh: 17.7:1 and 18.1:1); blue text on dark cards and red text in dark were under 4.5:1 (lighter there). The tokens are in `www/css/tokens.css`, one copy that every page loads, sign-in and setup included (#251), each a light and dark pair since #254, measured below ([The colours](#the-colours)). The Costs running totals' end labels were in their lines' orange and green (about 3.1:1 and 2.7:1 in light); they're in ink now, each after a short line in its colour (#250). |
| 1.4.4 Resize text | 200% zoom (700 px wide); the browser's text size at 200% (#1364) | **Fixed** (#1364): type was px and ignored the browser's text size; it's rem now. Otherwise nothing found beyond reflow, below. |
| 1.4.5 Images of text | read the pages | None used. |
| 1.4.10 Reflow | 320 px, every page and group | **Fixed.** The Overview's columns and the Costs charts were 9–23 px too wide at 320 px. The top bar stops sticking when the window is under 500 px tall (zoomed a long way in, or a phone on its side), so it doesn't take half the screen. At 1100 px and wider the bar is the sidebar, and from 701 to 1099 px a rail of icons with short names, which grows with the text so the names stay whole; at 320 px (400% zoom) it's the top bar again, so neither takes room from the page there. |
| 1.4.11 Non-text contrast | measured the tokens (`tools/contrast.py`) | **Fixed.** A text field's edge was about 1.3:1 against the page; it's 3:1 now (`--field-line`), keeping red for a field marked wrong. Focus rings are the accent, over 3:1 in both themes ([The colours](#the-colours)). |
| 1.4.12 Text spacing | the WCAG spacing at 375 px, every page | Nothing found. |
| 1.4.13 Content on hover or focus | read the code | **Fixed.** A chart's hover readout goes with Escape too, the pointer left where it is. It never covers what it's about, and moving onto it keeps it (it lets the pointer through). **Since #261** the app's own tooltips (`data-tip`, `util.js`) take the place of every `title` that said something the screen doesn't: shown on hover and on keyboard focus, above or below their element and never over it, kept while the pointer is on them, put away by Escape with the pointer and focus left where they are, and no timer; the browser check hovers, moves onto, escapes and tabs to one. A `title` stays only where it repeats what's said, on a disabled control and on a frame. **Since #358** a tip on something that can't take focus has its words where the keyboard and a screen reader get them as well (on the screen, in the element's name, or as a focusable control's tip and description), and a tip is no description where the name already says it; the browser check reads them in Chromium's accessibility tree. **Since #755** a chart's readout goes into a modal dialog as the status line does (`liveFollow`), so a lab panel's strip shows it over the drawer and a phone's sheet, not under them. |
| 2.1.1 Keyboard | Tab through every page; read every click handler | **Fixed.** The Overview's out-of-range and recent rows, the Costs bar lists, the Timeline's events, claims, paid amounts, prescriptions, a medication's listings and fills, a result's components and the Costs column headers opened or sorted by mouse only, or took focus without saying what they were. Each is a button now (`pressable()` in `util-app.js` for a row, `.cell-btn` in a table's cell). |
| 2.1.2 No keyboard trap | Tab and Shift+Tab walks; the drawer, dialog, menus and rename box | Nothing found: Escape closes each, and focus goes back. Since #262 the dialog and the drawer are one `<dialog>` (`openDialog`, `util.js`): modal wherever it's over the page (the browser keeps focus in it and the page inert, no script of ours; #725: from 700 to 1200 px it wasn't, and Tab went on to the controls under it), docked beside the page otherwise; the shared status line moves into a modal dialog while it's open, so what's said is heard. |
| 2.1.4 Character key shortcuts | read the code | None: every shortcut is on a focused control (arrows, Home, End, Escape). **Since #273** "/" opens the command palette (`palette.js`) when focus isn't in a field you type in: a key on its own, so the switch at the palette's foot turns it off (this browser remembers), Ctrl+K or ⌘K still opening it; the browser check turns it off and on. |
| 2.2.1 Timing adjustable | read the code | Nothing timed while someone works; a sign-in lasts 12 hours, or 30 days with a second factor, and with idle sign-out on ends when left unused. Two minutes before either end a dialog says so: with **Stay signed in** for idle sign-out, and for the sign-in's own end the time it ends and that what's written and not saved is kept, to save after signing in again in a new tab (#1593, `pwa.js` SgIdle). A toast with something to do (an Undo) stays until it's done or put away (#362: on a touch screen nothing could keep it before); one that only says something (#263) stays at least 10 seconds, waits while the pointer is on it or focus is in it, and has a ✕. |
| 2.2.2 Pause, stop, hide; 2.3.1 Three flashes | read the code | Nothing moves by itself; less motion when asked (#209). |
| 2.4.1 Bypass blocks, 2.4.2 Page titled | #209 | Nothing new. |
| 2.4.3 Focus order | Tab walks | Nothing found. |
| 2.4.4 Link purpose, 2.4.6 Headings and labels | read the pages; each page's heading outline | The two search boxes that had only a placeholder are named ("Search events", "Search claims"); the Costs type-of-care list is named. **Fixed** (#331): every page has one h1, its own title (the brand in the top bar is a paragraph, not a heading), the Overview's cards are h3s under a section's h2, and no level is skipped; the browser check lists each page's outline and runs axe's heading rules. |
| 2.4.5 Multiple ways | — | The tabs (in the sidebar at 1100 px and wider, the rail from 701 px, the top bar and a phone's foot under it), Search, the bar's menus, the pages' own sidebars and each view's own address. |
| 2.4.7 Focus visible | Tab walks, every stop compared focused and not | **Fixed.** A menu's item with focus was only tinted 4%; it's ringed. A date field reached by Shift+Tab (its calendar button has focus) showed nothing; it's ringed too. One rule in `base.css` (the base layer, #251), which every page loads, sign-in and setup too (#310), rings everything that takes focus by keyboard in the accent, 2 px out; a component sets its own only to differ (inset in a segmented control or a menu, an SVG mark's thicker stroke). |
| 2.4.11 Focus not obscured (minimum) | Tab and Shift+Tab walks at 375 px | **Fixed.** What gets focus is scrolled clear of the sticky top bar under 701 px (its height kept as `--bar-h` by `nav.js`; 0 where the bar is the sidebar or the rail, beside the page and over none of it), a scrolling table's header row, the lab list's own sticky header, Labs' event track while it stays under the top bar (#294: its height as `--track-h`, a chart's parts' scroll margin), and the foot of the screen as one layer (#544, `sgFoot` in `util.js`): a phone's tabs, a page's changes bar fixed there and the toasts above it, the stack at most 40% of what's above the bar and scrolling within itself with the newest in view; the page's scroll padding and its foot's room are that layer's measured height, and a review's bar in Sources sits above it in its card (#362; in the drawer they're in its flow, under its content, over nothing in it, taking at most a third of it and no more than leaves its body half, scrolling within themselves with the newest in view (#369); a question, `ask()`, leaves them behind it). |
| 2.5.1 Pointer gestures, 2.5.7 Dragging movements | read the code | Nothing to fix: a chart's drag and pinch have the period buttons and dates, ← → keys, and a table; the key-lab tiles and tabs reorder with ↑ ↓ buttons and a ⋯ menu as well as by drag. The drawer as a phone's sheet (#262) closes when swiped down, and by its ✕ or Escape. |
| 2.5.2 Pointer cancellation, 2.5.4 Motion actuation | read the code | Nothing found. |
| 2.5.3 Label in name | read the labels | Nothing found: labels start with the visible words. |
| 2.5.8 Target size (minimum) | axe's target-size rule | **Fixed.** The ✎ (rename) is a 24 px target, and a button in a table's cell is 24 px tall, without changing the rows' height. |
| 3.1.1 Language of page | axe | Nothing found. |
| 3.2.1 On focus, 3.2.2 On input | read the code | Nothing new: picking a profile in the profile menu switches whose records are shown, which is what it's for and what its group says (#264). |
| 3.2.3, 3.2.4 Consistent navigation and identification | looked at every page | The same bar on every page, in the same order (#264, #1271): the sidebar at 1100 px and wider, the rail from 701 to 1099 px, the top bar with the tabs at its foot on a phone; each with the profile menu, Search, the records tabs, Add and your menu, and the sidebar and rail with Manage (the profile's Sources and page, your Settings). |
| 3.2.6 Consistent help | looked at every page | Getting started is in the same menu on every page; a card's background is behind the ⓘ beside its heading, the same button in the same place on every page (#280). |
| 3.3.1 Error identification, 3.3.3 Error suggestion | read the forms | Errors are said in words beside the form and through the shared alert line (#209). Typed-in lab rows link the message to the field (above). |
| 3.3.2 Labels or instructions | axe | See 2.4.6. |
| 3.3.4 Error prevention | read the code | Removing, revoking and undoing ask first (#210); imports are previewed and can be undone. |
| 3.3.7 Redundant entry | read the forms | Nothing asked twice, except a new password, typed again to confirm it (allowed for security). Whose records a fresh install keeps is asked once, in setup: the guide counts that step done (#290; it asked again before). |
| 3.3.8 Accessible authentication (minimum) | automated (above) | Nothing to fix: password managers can fill the sign-in, paste works in every field, and passkeys need no typing at all. The setup code can be pasted. A password typed anywhere (sign-in, setup, Settings' You and Install, a Health Link's passcode) can be shown to check it (Show, #290, #492). |
| 4.1.2 Name, role, value | axe; read the code | **Fixed.** Rows that opened something on click are buttons (2.1.1). A paid amount's row said `aria-expanded` on a table row, which a row can't have; its date is the button that says it. The heatmap's row names were focusable inside a picture, so screen readers couldn't reach them; they're clicked there, and renamed by keyboard from the ✎ in the heatmap's table (or a chart). A chart's table that scrolls takes focus, named by its columns, so it can be scrolled by keyboard. |
| 4.1.3 Status messages | #209 | **Since #263** a save, an import or a removal that can be undone is said by a toast, in one polite live region inside a landmark named Notifications on every page with app.css, said once (the page's own line beside the control shows it without saying it again). Alt+N takes focus to the newest toast (not while typing in a field, where Option+N types ñ on a Mac, #361) and Escape gives it back; no toast takes focus by itself, except where a removal closed what had it, such as a medication's, a follow-up's, a records request's or an appeal's drawer: focus is on the toast's Undo then. Focus that went into a toast goes back where it came from when the toast goes, however it goes, and stays on a button while its action runs (#361). While a modal dialog is open, the status line is inside it, so it's heard, and so are the toasts while the drawer is open (a modal sheet on a phone), so they can be used; a question, `ask()`, leaves the toasts where they were, inert behind it, so one asked from a toast's Undo doesn't show that toast under its buttons and Tab from them doesn't reach it (#369). |

## The colours

The colours (#254, Direction A of #243, since refreshed) are warm neutrals, or cool zinc ones for a person who
chooses Cool in Settings → You → Display, under Appearance (#1316: the tone, `data-tone="cool"` on `<html>`, set before the page draws as the
theme is), with controls, links and the focus ring
in ink (`--accent`: near-black, near-white in dark, so no control is taken for data, the data's blue being `--c-lab`),
red for what's out of range or wrong, and green for what's in range or done. A filled button's text is `--on-accent`,
white on the ink in light and near-black on it in dark; on the red of something that can't be undone it's `--on-crit`,
white in both.
Nothing a chart draws is in the accent (#334): a milestone's rule and label are `--milestone`, a near-black (near-white
in dark) neutral, a chart's cursor `--cursor`, a grey, and the outline of a mark under the pointer or selected
`--mark-sel`, black in light and white in dark, one colour and width on every chart and 3:1 or more against every kind's
colour (#1266), since every hue already names a kind of record. Each
is one token in `www/css/tokens.css`, declared once as a `light-dark()` pair: the system's theme picks the colour
unless the person chose one (`data-theme` on `<html>`), and `tests/browser_check.py` checks that both ways give the
same colours. A card is white on the pale grey page in light; in dark each step up (page, card, a field or menu on a card)
is lighter. The app's bar (the sidebar and the icon rail, #1271) is the brand's wine in
both themes, its words and icons light on it (`--side-ink`, `--side-mut`), the tab shown on a lighter ground
(`--side-sel`). A share link's header uses the same pairs on the same wine (#1277), so the bar's rows below hold for it
too. On a phone the top bar (a share link's header too) and the tabs at the screen's foot are on the page's own grounds (#1316): the top bar on
`--page` and the tabs on `--surface`, each edged by a hairline (`--ring`), their names in `--muted` and the tab shown in
ink (`--accent`, semibold, its icon in a pill of the accent at 10%), Add filled in ink as everywhere else.

The wine's grounds are all its ink over it: a row under the pointer at 7% (`--side-hov`), the tab shown and the profile
at 12% (`--side-sel`), the profile with its menu open or under the pointer at 16%, and Add, the one filled control, at
100% (86% under the pointer). `--side-mut` is light enough to stay 4.5:1 on the 16% ground in light (#1317), so the
profile's role and caret keep their colour when its menu is open or the pointer is on it. The rules on the bar and Search's edge (`--side-line`, its ink at 18%) are
decorative, about 1.6:1: what they divide or edge is told by its words and icons, which are 4.5:1. The focus ring on the
bar is `--side-ink`, as the accent is too dark on the wine. A pressed chip, segment or toggle is its words in ink on
the accent at 15% over a field's ground, edged in the accent: a control's state in ink, never a data colour.

A reference range is `--range`, the labs' blue (`--c-lab`) at 10% (16% in dark, 14% in the warm tone's dark), as a band on a chart and on the range
strip beside a lab's value. It's a ground, not a mark: the lab's line and marks, and the strip's dot, are 3:1 or more on
it, the dot laid on the band over the strip's grey track; out of range, the dot is `--crit` on the track. The Labs
heatmap's cells in range are the same wash (#1300): a cell's ◆ and its ring under the pointer are 3:1 or more on it, as
the ▲ and ▼ are on each step of red, and a result with no range to judge it by is the heatmap's grey (`--div-mid`), told
apart from the wash.

This table is measured, not estimated: `python3 tools/contrast.py` resolves the tokens in Chromium in the system's
light and dark and in a chosen light and dark theme, each in the warm tone and the cool, lays a translucent token over the surface it's on, and prints
the WCAG contrast ratio of each pair, failing if one is under what it needs (4.5:1 for text, 3:1 for an edge or a
focus ring) or if the system's and the chosen theme disagree. A ground app.css mixes with `color-mix()` is resolved
the same way ("`--side-ink` at 16% on `--side`"). The rows needing "–" are decorative, shown for reference: a card
stands off the page by its white and its edge, not by contrast, and the bar's rules as above.

| Foreground | Background | What it is | Warm light | Warm dark | Cool light | Cool dark | Needs |
|---|---|---|---:|---:|---:|---:|---:|
| `--ink` | `--page` | text | 16.98 (#151213 on #f6f4f3) | 17.04 (#f2eeee on #0d0b0c) | 18.10 (#09090b on #f4f4f5) | 19.06 (#fafafa on #09090b) | 4.5:1 |
| `--ink` | `--surface` | text | 18.62 (#151213 on #ffffff) | 15.90 (#f2eeee on #171415) | 19.90 (#09090b on #ffffff) | 17.93 (#fafafa on #121214) | 4.5:1 |
| `--ink` | `--raised` | text | 18.62 (#151213 on #ffffff) | 14.65 (#f2eeee on #201c1d) | 19.90 (#09090b on #ffffff) | 16.45 (#fafafa on #1b1b1f) | 4.5:1 |
| `--ink` | `--hover` on `--surface` | text | 16.45 (#151213 on #f4f0ef) | 13.85 (#f2eeee on #242122) | 17.17 (#09090b on #eeeef0) | 15.60 (#fafafa on #202022) | 4.5:1 |
| `--ink` | `--hover` on `--raised` | text | 16.45 (#151213 on #f4f0ef) | 12.54 (#f2eeee on #2d292a) | 17.17 (#09090b on #eeeef0) | 14.00 (#fafafa on #28282c) | 4.5:1 |
| `--ink2` | `--page` | secondary text | 9.83 (#423c3e on #f6f4f3) | 12.80 (#d6cfd0 on #0d0b0c) | 9.50 (#3f3f46 on #f4f4f5) | 13.46 (#d4d4d8 on #09090b) | 4.5:1 |
| `--ink2` | `--surface` | secondary text | 10.78 (#423c3e on #ffffff) | 11.94 (#d6cfd0 on #171415) | 10.44 (#3f3f46 on #ffffff) | 12.66 (#d4d4d8 on #121214) | 4.5:1 |
| `--ink2` | `--raised` | secondary text | 10.78 (#423c3e on #ffffff) | 11.00 (#d6cfd0 on #201c1d) | 10.44 (#3f3f46 on #ffffff) | 11.62 (#d4d4d8 on #1b1b1f) | 4.5:1 |
| `--ink2` | `--hover` on `--surface` | secondary text | 9.53 (#423c3e on #f4f0ef) | 10.40 (#d6cfd0 on #242122) | 9.01 (#3f3f46 on #eeeef0) | 11.02 (#d4d4d8 on #202022) | 4.5:1 |
| `--ink2` | `--hover` on `--raised` | secondary text | 9.53 (#423c3e on #f4f0ef) | 9.42 (#d6cfd0 on #2d292a) | 9.01 (#3f3f46 on #eeeef0) | 9.89 (#d4d4d8 on #28282c) | 4.5:1 |
| `--muted` | `--page` | muted text | 4.67 (#736c6e on #f6f4f3) | 6.71 (#9d9597 on #0d0b0c) | 5.42 (#63636b on #f4f4f5) | 7.76 (#a1a1aa on #09090b) | 4.5:1 |
| `--muted` | `--surface` | muted text | 5.12 (#736c6e on #ffffff) | 6.26 (#9d9597 on #171415) | 5.95 (#63636b on #ffffff) | 7.30 (#a1a1aa on #121214) | 4.5:1 |
| `--muted` | `--raised` | muted text | 5.12 (#736c6e on #ffffff) | 5.77 (#9d9597 on #201c1d) | 5.95 (#63636b on #ffffff) | 6.70 (#a1a1aa on #1b1b1f) | 4.5:1 |
| `--muted` | `--hover` on `--surface` | muted text | 4.53 (#736c6e on #f4f0ef) | 5.45 (#9d9597 on #242122) | 5.14 (#63636b on #eeeef0) | 6.35 (#a1a1aa on #202022) | 4.5:1 |
| `--muted` | `--hover` on `--raised` | muted text | 4.53 (#736c6e on #f4f0ef) | 4.94 (#9d9597 on #2d292a) | 5.14 (#63636b on #eeeef0) | 5.70 (#a1a1aa on #28282c) | 4.5:1 |
| `--accent` | `--page` | a link, a selected control's text | 14.81 (#241f21 on #f6f4f3) | 16.14 (#ece8e8 on #0d0b0c) | 16.12 (#18181b on #f4f4f5) | 18.10 (#f4f4f5 on #09090b) | 4.5:1 |
| `--accent` | `--surface` | a link, a selected control's text | 16.24 (#241f21 on #ffffff) | 15.06 (#ece8e8 on #171415) | 17.72 (#18181b on #ffffff) | 17.02 (#f4f4f5 on #121214) | 4.5:1 |
| `--accent` | `--raised` | a link, a selected control's text | 16.24 (#241f21 on #ffffff) | 13.87 (#ece8e8 on #201c1d) | 17.72 (#18181b on #ffffff) | 15.62 (#f4f4f5 on #1b1b1f) | 4.5:1 |
| `--accent` | `--hover` on `--surface` | a link, a selected control's text | 14.35 (#241f21 on #f4f0ef) | 13.12 (#ece8e8 on #242122) | 15.29 (#18181b on #eeeef0) | 14.81 (#f4f4f5 on #202022) | 4.5:1 |
| `--accent` | `--hover` on `--raised` | a link, a selected control's text | 14.35 (#241f21 on #f4f0ef) | 11.88 (#ece8e8 on #2d292a) | 15.29 (#18181b on #eeeef0) | 13.30 (#f4f4f5 on #28282c) | 4.5:1 |
| `--crit` | `--page` | out of range, an error | 5.96 (#b3261e on #f6f4f3) | 7.97 (#f2877c on #0d0b0c) | 5.95 (#b3261e on #f4f4f5) | 8.08 (#f2877c on #09090b) | 4.5:1 |
| `--crit` | `--surface` | out of range, an error | 6.54 (#b3261e on #ffffff) | 7.44 (#f2877c on #171415) | 6.54 (#b3261e on #ffffff) | 7.60 (#f2877c on #121214) | 4.5:1 |
| `--crit` | `--raised` | out of range, an error | 6.54 (#b3261e on #ffffff) | 6.85 (#f2877c on #201c1d) | 6.54 (#b3261e on #ffffff) | 6.98 (#f2877c on #1b1b1f) | 4.5:1 |
| `--crit` | `--hover` on `--surface` | out of range, an error | 5.78 (#b3261e on #f4f0ef) | 6.48 (#f2877c on #242122) | 5.64 (#b3261e on #eeeef0) | 6.62 (#f2877c on #202022) | 4.5:1 |
| `--crit` | `--hover` on `--raised` | out of range, an error | 5.78 (#b3261e on #f4f0ef) | 5.87 (#f2877c on #2d292a) | 5.64 (#b3261e on #eeeef0) | 5.94 (#f2877c on #28282c) | 4.5:1 |
| `--good-text` | `--page` | in range, done | 5.97 (#1e6b34 on #f6f4f3) | 8.91 (#6bc08a on #0d0b0c) | 5.96 (#1e6b34 on #f4f4f5) | 9.03 (#6bc08a on #09090b) | 4.5:1 |
| `--good-text` | `--surface` | in range, done | 6.55 (#1e6b34 on #ffffff) | 8.31 (#6bc08a on #171415) | 6.55 (#1e6b34 on #ffffff) | 8.49 (#6bc08a on #121214) | 4.5:1 |
| `--good-text` | `--raised` | in range, done | 6.55 (#1e6b34 on #ffffff) | 7.65 (#6bc08a on #201c1d) | 6.55 (#1e6b34 on #ffffff) | 7.79 (#6bc08a on #1b1b1f) | 4.5:1 |
| `--good-text` | `--hover` on `--surface` | in range, done | 5.78 (#1e6b34 on #f4f0ef) | 7.24 (#6bc08a on #242122) | 5.65 (#1e6b34 on #eeeef0) | 7.39 (#6bc08a on #202022) | 4.5:1 |
| `--good-text` | `--hover` on `--raised` | in range, done | 5.78 (#1e6b34 on #f4f0ef) | 6.55 (#6bc08a on #2d292a) | 5.65 (#1e6b34 on #eeeef0) | 6.63 (#6bc08a on #28282c) | 4.5:1 |
| `--on-accent` | `--accent-fill` | a filled button's text | 16.24 (#ffffff on #241f21) | 16.14 (#0d0b0c on #ece8e8) | 17.72 (#ffffff on #18181b) | 18.10 (#09090b on #f4f4f5) | 4.5:1 |
| `--on-accent` | `--accent` | a count's badge, a picked source's label | 16.24 (#ffffff on #241f21) | 16.14 (#0d0b0c on #ece8e8) | 17.72 (#ffffff on #18181b) | 18.10 (#09090b on #f4f4f5) | 4.5:1 |
| `--on-crit` | `--crit-fill` | a filled button's text, for something that can't be undone | 6.54 (#ffffff on #b3261e) | 6.54 (#ffffff on #b3261e) | 6.54 (#ffffff on #b3261e) | 6.54 (#ffffff on #b3261e) | 4.5:1 |
| `--field-line` | `--raised` | a field's edge, against its inside | 3.81 (#888183 on #ffffff) | 3.48 (#767072 on #201c1d) | 3.71 (#84848c on #ffffff) | 3.55 (#71717a on #1b1b1f) | 3:1 |
| `--field-line` | `--surface` | a field's edge, a reference band's edge (#671), a document tag's chip's edge (#1401), against the card | 3.81 (#888183 on #ffffff) | 3.77 (#767072 on #171415) | 3.71 (#84848c on #ffffff) | 3.87 (#71717a on #121214) | 3:1 |
| `--field-line` | `--page` | a field's edge, against the page (sign-in, setup) | 3.47 (#888183 on #f6f4f3) | 4.05 (#767072 on #0d0b0c) | 3.38 (#84848c on #f4f4f5) | 4.12 (#71717a on #09090b) | 3:1 |
| `--accent` | `--page` | the focus ring | 14.81 (#241f21 on #f6f4f3) | 16.14 (#ece8e8 on #0d0b0c) | 16.12 (#18181b on #f4f4f5) | 18.10 (#f4f4f5 on #09090b) | 3:1 |
| `--accent` | `--surface` | the focus ring, a pressed chip's edge against the card | 16.24 (#241f21 on #ffffff) | 15.06 (#ece8e8 on #171415) | 17.72 (#18181b on #ffffff) | 17.02 (#f4f4f5 on #121214) | 3:1 |
| `--accent` | `--raised` | the focus ring, a pressed chip's edge against a menu or dialog | 16.24 (#241f21 on #ffffff) | 13.87 (#ece8e8 on #201c1d) | 17.72 (#18181b on #ffffff) | 15.62 (#f4f4f5 on #1b1b1f) | 3:1 |
| `--ink` | `--accent` at 15% on `--raised` | a pressed chip's, segment's or toggle's words, on its ground | 13.79 (#151213 on #deddde) | 9.65 (#f2eeee on #3f3b3b) | 14.56 (#09090b on #dcdcdd) | 10.60 (#fafafa on #3c3c3f) | 4.5:1 |
| `--crit` | `--raised` | a field marked wrong | 6.54 (#b3261e on #ffffff) | 6.85 (#f2877c on #201c1d) | 6.54 (#b3261e on #ffffff) | 6.98 (#f2877c on #1b1b1f) | 3:1 |
| `--warn` | `--page` | a warning's edge (#1263), the offline banner's on the page | 5.41 (#8a5a00 on #f6f4f3) | 11.83 (#f0c35a on #0d0b0c) | 5.39 (#8a5a00 on #f4f4f5) | 11.99 (#f0c35a on #09090b) | 3:1 |
| `--warn` | `--surface` | a warning's edge (#1263), a callout on a card | 5.93 (#8a5a00 on #ffffff) | 11.03 (#f0c35a on #171415) | 5.93 (#8a5a00 on #ffffff) | 11.28 (#f0c35a on #121214) | 3:1 |
| `--warn` | `--raised` | a warning's edge (#1263), a late backup's badge in a menu | 5.93 (#8a5a00 on #ffffff) | 10.17 (#f0c35a on #201c1d) | 5.93 (#8a5a00 on #ffffff) | 10.35 (#f0c35a on #1b1b1f) | 3:1 |
| `--warn` | `--page` | a warning's words: a settings page's header, two-factor sign-in off (#1311) | 5.41 (#8a5a00 on #f6f4f3) | 11.83 (#f0c35a on #0d0b0c) | 5.39 (#8a5a00 on #f4f4f5) | 11.99 (#f0c35a on #09090b) | 4.5:1 |
| `--seq1` | `--surface` | the import review's split on its card: what's new (#1307; already here --muted, possibly the same --warn) | 8.10 (#184f95 on #ffffff) | 10.24 (#9ec5f4 on #171415) | 8.10 (#184f95 on #ffffff) | 10.47 (#9ec5f4 on #121214) | 3:1 |
| `--tag-0-ink` | `--tag-0-bg` | a document tag's name on its chip, colour 0 (#1401) | 6.91 (#6a2910 on #ffc0ab) | 7.39 (#ffe5dc on #783720) | 6.91 (#6a2910 on #ffc0ab) | 7.39 (#ffe5dc on #783720) | 4.5:1 |
| `--tag-1-ink` | `--tag-1-bg` | a document tag's name on its chip, colour 1 (#1401) | 7.56 (#503d03 on #f8d88d) | 10.58 (#f8eaca on #413102) | 7.56 (#503d03 on #f8d88d) | 10.58 (#f8eaca on #413102) | 4.5:1 |
| `--tag-2-ink` | `--tag-2-bg` | a document tag's name on its chip, colour 2 (#1401) | 9.36 (#4b3f00 on #fdf3c6) | 7.08 (#f3ecca on #584d1d) | 9.36 (#4b3f00 on #fdf3c6) | 7.08 (#f3ecca on #584d1d) | 4.5:1 |
| `--tag-3-ink` | `--tag-3-bg` | a document tag's name on its chip, colour 3 (#1401) | 6.61 (#2c4a01 on #cad5c1) | 8.77 (#e1f2d3 on #2c4800) | 6.61 (#2c4a01 on #cad5c1) | 8.77 (#e1f2d3 on #2c4800) | 4.5:1 |
| `--tag-4-ink` | `--tag-4-bg` | a document tag's name on its chip, colour 4 (#1401) | 8.69 (#024d26 on #b7ffcb) | 11.27 (#d5f5dd on #07381c) | 8.69 (#024d26 on #b7ffcb) | 11.27 (#d5f5dd on #07381c) | 4.5:1 |
| `--tag-5-ink` | `--tag-5-bg` | a document tag's name on its chip, colour 5 (#1401) | 6.94 (#034c32 on #95e7be) | 6.87 (#d2f5e2 on #075c3d) | 6.94 (#034c32 on #95e7be) | 6.87 (#d2f5e2 on #075c3d) | 4.5:1 |
| `--tag-6-ink` | `--tag-6-bg` | a document tag's name on its chip, colour 6 (#1401) | 8.25 (#034950 on #b7f2fa) | 9.44 (#c9f4fa on #084249) | 8.25 (#034950 on #b7f2fa) | 9.44 (#c9f4fa on #084249) | 4.5:1 |
| `--tag-7-ink` | `--tag-7-bg` | a document tag's name on its chip, colour 7 (#1401) | 6.83 (#024857 on #80e1fe) | 7.09 (#cef2fe on #3b5158) | 6.83 (#024857 on #80e1fe) | 7.09 (#cef2fe on #3b5158) | 4.5:1 |
| `--tag-8-ink` | `--tag-8-bg` | a document tag's name on its chip, colour 8 (#1401) | 7.32 (#2b3b74 on #c7d6ff) | 11.68 (#e4ebfe on #1b285d) | 7.32 (#2b3b74 on #c7d6ff) | 11.68 (#e4ebfe on #1b285d) | 4.5:1 |
| `--tag-9-ink` | `--tag-9-bg` | a document tag's name on its chip, colour 9 (#1401) | 9.79 (#44326e on #f4f1ff) | 11.44 (#ece8fe on #2e2c38) | 9.79 (#44326e on #f4f1ff) | 11.44 (#ece8fe on #2e2c38) | 4.5:1 |
| `--tag-10-ink` | `--tag-10-bg` | a document tag's name on its chip, colour 10 (#1401) | 6.92 (#532c63 on #eabdfe) | 8.42 (#f6e3fe on #4f3958) | 6.92 (#532c63 on #eabdfe) | 8.42 (#f6e3fe on #4f3958) | 4.5:1 |
| `--tag-11-ink` | `--tag-11-bg` | a document tag's name on its chip, colour 11 (#1401) | 8.09 (#642648 on #fed1e6) | 11.78 (#fee2ef on #4f1236) | 8.09 (#642648 on #fed1e6) | 11.78 (#fee2ef on #4f1236) | 4.5:1 |
| `--c-visit` | `--raised` | an Add a record chip's icon (#1310): a visit's, an upcoming appointment's | 4.95 (#008300 on #ffffff) | 3.41 (#008300 on #201c1d) | 4.95 (#008300 on #ffffff) | 3.47 (#008300 on #1b1b1f) | 3:1 |
| `--c-lab` | `--raised` | an Add a record chip's icon (#1310): lab results' | 4.42 (#2a78d6 on #ffffff) | 5.18 (#4890ea on #201c1d) | 4.42 (#2a78d6 on #ffffff) | 5.28 (#4890ea on #1b1b1f) | 3:1 |
| `--c-imaging` | `--raised` | an Add a record chip's icon (#1310): imaging's | 3.20 (#eb6834 on #ffffff) | 4.34 (#d95926 on #201c1d) | 3.20 (#eb6834 on #ffffff) | 4.42 (#d95926 on #1b1b1f) | 3:1 |
| `--stay-line` | `--raised` | an Add a record chip's icon (#1310): a hospital stay's | 3.81 (#888183 on #ffffff) | 3.48 (#767072 on #201c1d) | 3.71 (#84848c on #ffffff) | 3.55 (#71717a on #1b1b1f) | 3:1 |
| `--other` | `--raised` | an Add a record chip's icon (#1310): the rest's, procedures' and reports' too (#1265) | 5.53 (#68686f on #ffffff) | 4.99 (#8b8b93 on #201c1d) | 5.53 (#68686f on #ffffff) | 5.08 (#8b8b93 on #1b1b1f) | 3:1 |
| `--other` | `--surface` | a kind's marks without a colour of its own (chart activity, letters...), Paid by insurance | 5.53 (#68686f on #ffffff) | 5.41 (#8b8b93 on #171415) | 5.53 (#68686f on #ffffff) | 5.53 (#8b8b93 on #121214) | 3:1 |
| `--other-mark` | `--surface` | a Medications bar's fill, dose, change and stop marks, on or by the bar in --other | 8.11 (#4f4f57 on #ffffff) | 9.60 (#bbbbc3 on #171415) | 8.11 (#4f4f57 on #ffffff) | 9.81 (#bbbbc3 on #121214) | 3:1 |
| `--series-2` | `--surface` | a second series: Bills paid, a reading at a visit, a second lab compared | 3.92 (#898335 on #ffffff) | 4.67 (#898335 on #171415) | 3.92 (#898335 on #ffffff) | 4.78 (#898335 on #121214) | 3:1 |
| `--series-3` | `--surface` | a third series: a third lab compared | 9.71 (#4e3680 on #ffffff) | 8.97 (#b0aff5 on #171415) | 9.71 (#4e3680 on #ffffff) | 9.17 (#b0aff5 on #121214) | 3:1 |
| `--milestone` | `--surface` | a milestone's label on a chart (its dashed rule needs 3) | 14.89 (#27272a on #ffffff) | 14.42 (#e4e4e7 on #171415) | 14.89 (#27272a on #ffffff) | 14.75 (#e4e4e7 on #121214) | 4.5:1 |
| `--cursor` | `--surface` | a chart's cursor, a crosshair or an ECG trace's | 5.95 (#63636b on #ffffff) | 7.14 (#a1a1aa on #171415) | 5.95 (#63636b on #ffffff) | 7.30 (#a1a1aa on #121214) | 3:1 |
| `--mark-sel` | `--surface` | a mark's outline under the pointer or selected (#1266) | 21.00 (#000000 on #ffffff) | 18.30 (#ffffff on #171415) | 21.00 (#000000 on #ffffff) | 18.71 (#ffffff on #121214) | 3:1 |
| `--range-edge` | `--surface` | the featured trend's dashed band edge, against the card (#671) | 3.28 (#5090dd on #ffffff) | 3.29 (#3069af on #171415) | 3.28 (#5090dd on #ffffff) | 3.33 (#2f69af on #121214) | 3:1 |
| `--c-lab` | `--range` on `--surface` | a lab's line and marks inside its reference band (--range) | 3.89 (#2a78d6 on #eaf2fb) | 4.79 (#4890ea on #1c2432) | 3.89 (#2a78d6 on #eaf2fb) | 4.77 (#4890ea on #182535) | 3:1 |
| `--c-lab` | `--range` on `--grid` | a range strip's dot in range, on its band over the track (chartkit.js ckPos) | 3.29 (#2a78d6 on #dadfe7) | 4.11 (#4890ea on #282f3d) | 3.19 (#2a78d6 on #d4dce8) | 3.92 (#4890ea on #273345) | 3:1 |
| `--crit` | `--grid` | a range strip's dot out of range, on the track | 5.47 (#b3261e on #eeeae9) | 6.47 (#f2877c on #252122) | 5.30 (#b3261e on #e7e7ea) | 6.36 (#f2877c on #232327) | 3:1 |
| `--mark-sel` | `--c-visit` | the same, on a mark in a visit's colour | 4.25 (#000000 on #008300) | 4.95 (#ffffff on #008300) | 4.25 (#000000 on #008300) | 4.95 (#ffffff on #008300) | 3:1 |
| `--mark-sel` | `--c-lab` | the same, on a mark in a lab's | 4.76 (#000000 on #2a78d6) | 3.25 (#ffffff on #4890ea) | 4.76 (#000000 on #2a78d6) | 3.25 (#ffffff on #4890ea) | 3:1 |
| `--mark-sel` | `--c-imaging` | the same, on a mark in imaging's | 6.56 (#000000 on #eb6834) | 3.88 (#ffffff on #d95926) | 6.56 (#000000 on #eb6834) | 3.88 (#ffffff on #d95926) | 3:1 |
| `--mark-sel` | `--c-procedure` | the same, on a mark in a procedure's | 7.46 (#000000 on #1baf7a) | 3.41 (#ffffff on #199e70) | 7.46 (#000000 on #1baf7a) | 3.41 (#ffffff on #199e70) | 3:1 |
| `--mark-sel` | `--c-study` | the same, on a mark in a study's | 9.70 (#000000 on #eda100) | 3.07 (#ffffff on #c98500) | 9.70 (#000000 on #eda100) | 3.07 (#ffffff on #c98500) | 3:1 |
| `--mark-sel` | `--c-message` | the same, on a mark in a message's | 3.64 (#000000 on #6250d6) | 3.13 (#ffffff on #9085e9) | 3.64 (#000000 on #6250d6) | 3.13 (#ffffff on #9085e9) | 3:1 |
| `--mark-sel` | `--c-journal` | the same, on a mark in the journal's | 3.13 (#000000 on #a02192) | 5.60 (#ffffff on #9840b7) | 3.13 (#000000 on #a02192) | 5.60 (#ffffff on #9840b7) | 3:1 |
| `--mark-sel` | `--c-cycle` | the same, on a mark in the cycle's | 5.70 (#000000 on #b26fa4) | 3.94 (#ffffff on #d55181) | 5.70 (#000000 on #b26fa4) | 3.94 (#ffffff on #d55181) | 3:1 |
| `--mark-sel` | `--measure` | the same, on a mark in a measure's | 5.07 (#000000 on #06899d) | 3.24 (#ffffff on #0b9db3) | 5.07 (#000000 on #06899d) | 3.24 (#ffffff on #0b9db3) | 3:1 |
| `--mark-sel` | `--other` | the same, on a mark in the data's neutral grey | 3.80 (#000000 on #68686f) | 3.38 (#ffffff on #8b8b93) | 3.80 (#000000 on #68686f) | 3.38 (#ffffff on #8b8b93) | 3:1 |
| `--ink2` | `--range` on `--surface` | the heatmap's ◆ on a cell in range, the reference band's wash | 9.51 (#423c3e on #eaf2fb) | 10.16 (#d6cfd0 on #1c2432) | 9.21 (#3f3f46 on #eaf2fb) | 10.50 (#d4d4d8 on #182535) | 3:1 |
| `--mark-sel` | `--range` on `--surface` | the heatmap's ring under the pointer, on a cell in range | 18.52 (#000000 on #eaf2fb) | 15.57 (#ffffff on #1c2432) | 18.52 (#000000 on #eaf2fb) | 15.52 (#ffffff on #182535) | 3:1 |
| `--ink2` | `--div-mid` | the heatmap's ◆ on a result with no range, its grey | 6.81 (#423c3e on #cdcdd2) | 5.73 (#d6cfd0 on #4a4a51) | 6.59 (#3f3f46 on #cdcdd2) | 5.95 (#d4d4d8 on #4a4a51) | 3:1 |
| `--mark-sel` | `--div-mid` | the heatmap's ring under the pointer, on that grey | 13.26 (#000000 on #cdcdd2) | 8.79 (#ffffff on #4a4a51) | 13.26 (#000000 on #cdcdd2) | 8.79 (#ffffff on #4a4a51) | 3:1 |
| `--ink2` | `--hm-out1` | the heatmap's ▲ or ▼ on its lightest red (40%) | 4.07 (#423c3e on #ca918b) | 3.36 (#d6cfd0 on #8b6363) | 3.94 (#3f3f46 on #ca918b) | 3.49 (#d4d4d8 on #8b6363) | 3:1 |
| `--mark-sel` | `--hm-out1` | the heatmap's ring under the pointer, on its lightest red | 7.93 (#000000 on #ca918b) | 5.15 (#ffffff on #8b6363) | 7.93 (#000000 on #ca918b) | 5.15 (#ffffff on #8b6363) | 3:1 |
| `--surface` | `--hm-out2` | the heatmap's ▲ or ▼ and its ring, in the card's colour, on its second (60%) red | 3.52 (#ffffff on #c57268) | 4.60 (#171415 on #ad6f6c) | 3.52 (#ffffff on #c57268) | 4.70 (#121214 on #ad6f6c) | 3:1 |
| `--surface` | `--hm-out3` | the heatmap's ▲ or ▼ and its ring, in the card's colour, on its third (80%) red | 4.76 (#ffffff on #bd5045) | 5.88 (#171415 on #cf7b74) | 4.76 (#ffffff on #bd5045) | 6.02 (#121214 on #cf7b74) | 3:1 |
| `--surface` | `--hm-out4` | the heatmap's ▲ or ▼ and its ring, in the card's colour, on its deepest (--crit) red | 6.54 (#ffffff on #b3261e) | 7.44 (#171415 on #f2877c) | 6.54 (#ffffff on #b3261e) | 7.60 (#121214 on #f2877c) | 3:1 |
| `--side-ink` | `--side` | the bar's words and icons, its focus ring | 14.07 (#f6e9ec on #3a0f1b) | 16.21 (#f6e9ec on #1b0a10) | 14.07 (#f6e9ec on #3a0f1b) | 16.21 (#f6e9ec on #1b0a10) | 4.5:1 |
| `--side-mut` | `--side` | the bar's quieter words and icons (Search, a group's name, the watch's sync) | 7.22 (#caa0ab on #3a0f1b) | 8.32 (#caa0ab on #1b0a10) | 7.22 (#caa0ab on #3a0f1b) | 8.32 (#caa0ab on #1b0a10) | 4.5:1 |
| `--side-dim` | `--side` | a tab not shown in the sidebar, its words and icon (#1316) | 10.97 (#e4ccd2 on #3a0f1b) | 12.63 (#e4ccd2 on #1b0a10) | 10.97 (#e4ccd2 on #3a0f1b) | 12.63 (#e4ccd2 on #1b0a10) | 4.5:1 |
| `--side` | `--side-avatar` | the profile's initials on their circle (#1316) | 9.65 (#3a0f1b on #e9b9c4) | 11.12 (#1b0a10 on #e9b9c4) | 9.65 (#3a0f1b on #e9b9c4) | 11.12 (#1b0a10 on #e9b9c4) | 4.5:1 |
| `--side-ink` | `--side-sel` on `--side` | the tab shown, and the profile's name, on their ground | 10.37 (#f6e9ec on #512934) | 12.28 (#f6e9ec on #35252a) | 10.37 (#f6e9ec on #512934) | 12.28 (#f6e9ec on #35252a) | 4.5:1 |
| `--side-mut` | `--side-sel` on `--side` | the profile's role and caret on its ground | 5.32 (#caa0ab on #512934) | 6.30 (#caa0ab on #35252a) | 5.32 (#caa0ab on #512934) | 6.30 (#caa0ab on #35252a) | 4.5:1 |
| `--side-ink` | `--side-hov` on `--side` | a tab or button under the pointer | 11.93 (#f6e9ec on #471e2a) | 14.07 (#f6e9ec on #2a1a1f) | 11.93 (#f6e9ec on #471e2a) | 14.07 (#f6e9ec on #2a1a1f) | 4.5:1 |
| `--side-mut` | `--side-hov` on `--side` | Search's icon under the pointer | 6.12 (#caa0ab on #471e2a) | 7.22 (#caa0ab on #2a1a1f) | 6.12 (#caa0ab on #471e2a) | 7.22 (#caa0ab on #2a1a1f) | 4.5:1 |
| `--side-ink` | `--side-ink` at 16% on `--side` | the profile's name with its menu open or under the pointer | 9.19 (#f6e9ec on #58323c) | 10.85 (#f6e9ec on #3e2e33) | 9.19 (#f6e9ec on #58323c) | 10.85 (#f6e9ec on #3e2e33) | 4.5:1 |
| `--side-mut` | `--side-ink` at 16% on `--side` | the profile's role and caret on that ground | 4.71 (#caa0ab on #58323c) | 5.57 (#caa0ab on #3e2e33) | 4.71 (#caa0ab on #58323c) | 5.57 (#caa0ab on #3e2e33) | 4.5:1 |
| `--side` | `--side-ink` | Add's words, the bar's one filled control | 14.07 (#3a0f1b on #f6e9ec) | 16.21 (#1b0a10 on #f6e9ec) | 14.07 (#3a0f1b on #f6e9ec) | 16.21 (#1b0a10 on #f6e9ec) | 4.5:1 |
| `--side` | `--side-ink` at 86% on `--side` | Add's words, under the pointer or open | 10.62 (#3a0f1b on #dccacf) | 12.04 (#1b0a10 on #d7cacd) | 10.62 (#3a0f1b on #dccacf) | 12.04 (#1b0a10 on #d7cacd) | 4.5:1 |
| `--side-line` | `--side` | a rule on the bar, Search's edge: decorative, Search named by its icon and word | 1.63 (#5c3641 on #3a0f1b) | 1.59 (#423238 on #1b0a10) | 1.63 (#5c3641 on #3a0f1b) | 1.59 (#423238 on #1b0a10) | – |
| `--surface` | `--page` | a card against the page | 1.10 (#ffffff on #f6f4f3) | 1.07 (#171415 on #0d0b0c) | 1.10 (#ffffff on #f4f4f5) | 1.06 (#121214 on #09090b) | – |
| `--ring` | `--page` | a card's edge against the page | 1.15 (#e9e4e3 on #f6f4f3) | 1.30 (#2a2526 on #0d0b0c) | 1.15 (#e4e4e7 on #f4f4f5) | 1.20 (#1f1f21 on #09090b) | – |
| `--grid` | `--surface` | a divider, a chart's grid | 1.19 (#eeeae9 on #ffffff) | 1.15 (#252122 on #171415) | 1.23 (#e7e7ea on #ffffff) | 1.19 (#232327 on #121214) | – |
| `--axis` | `--surface` | a chart's axis | 1.67 (#cdc7c6 on #ffffff) | 1.57 (#3d3739 on #171415) | 1.65 (#c9c9cf on #ffffff) | 1.66 (#3a3a40 on #121214) | – |

The kinds of record have eight colours at most (`--c-*`, #301), each light and dark pair run through the data-viz
palette checks as one palette in the Timeline's order: every colour in the lightness band and over the chroma floor,
neighbours at least 8.4 apart (OKLab ×100) for protanopia and deuteranopia and 15.9 for normal vision, and the four
that meet on a Labs chart (the lab's line, procedures, imaging, the journal) as far apart with every pair.
`python tests/test_palette.py` holds them to it. In dark each is 3:1 or more against the card; in light aqua
(procedures) and yellow (reports) are under it, so their marks have a shape, the lane's name, an icon and a list or
table beside them. Cycle tracking's lane stays 3:1 against the page in both (#183). The kinds without a colour of their own (chart
activity, immunizations, letters, medications, insurance claims, the watch's workouts and ECGs) are in the data's
neutral grey, `--other`, with their icons (#1265: they were in the text's `--ink2` and `--muted`, near the controls'
ink): 3:1 or more on the card (#612), 8 or more from a hospital stay's `--stay-line`, and at night no lighter (OKLab L)
than the lightest of the coloured kinds (it is still brighter by luminance than visits, labs and imaging at night).
A medication's bar is in `--other` too, as its chip, and what's drawn on or by it (a fill, a dose, a change, a stop)
in `--other-mark`, its other shade: 1.4:1 or more from the bar, 3:1 on the card, and kept off the text's inks. A measure that isn't a kind of record (weight, heart rate, money) is in `--measure`, a teal apart
from all eight, never in a kind's colour (and 8 or more from the labs' colour for colour-blind eyes, as the two meet on Body and activity). The steps calendar's levels, `--grid` then `--seq3` to `--seq1`, each sit further from the card than the one before, 15 apart in normal vision and 8 for colour-blind eyes; `tests/test_palette.py` checks both (#1318). A warning or a caution (a key to keep, a late backup, being offline, who a share shows) is in
`--warn`, an ochre that's status, not data (#1263): 3:1 or more on the card in both themes and 15 or more (OKLab ×100)
from every kind's colour, the reports' amber included, so a warning never reads as a record in normal vision (under deuteranopia it nears the visits' green and --crit; a warning always has its words). A mark in a colour is never the only way to tell what it is, and text about
it is in ink. Labs compared (#297) are all lab results, so only the first is the Labs blue: the second is
`--series-2`, an olive, dashed, with squares, and the third `--series-3`, an indigo (a periwinkle at night), dotted,
with rings (chartkit.js `CK_SERIES`; #1265: once `--ink2` and `--field-line`, near the controls' ink). The second
series' colour is also Costs' Bills paid, a reading at a visit beside a measure on Body and activity, a day's heart
rate and the glucose bar's time above range. Each is 3:1 or more on the card in both themes, 10 or more from every
kind's colour, 15 from `--crit` and the accent, and 15 or more apart (8 for colour-blind eyes) from what it's drawn
with: the three on Compare are 18 or more apart for every pair in normal vision and 14 or more with colour-blindness
simulated, and `--series-2` as far from `--measure` and the sequential steps. It isn't apart from imaging's and
procedures' colours for colour-blind eyes, an exemption: Trends' smoothed line in it is a line on the plot, their marks
shapes in the event track's own labelled rows. In forced colours the second and third
are the system's text, and the dash and the mark tell them apart there, as they do wherever colour doesn't.

## Still open

- **A real screen-reader pass.** The review was done in Chromium with axe-core and by reading the code and the
  accessibility tree; it couldn't run VoiceOver, NVDA, JAWS or TalkBack. Worth doing on: the charts (role
  `application` with arrow keys, #60, and an ECG's trace, #182), the Timeline's picture and its list, the drawer, the period menu and the
  kinds' ⋯ menus, the Settings reorderable lists, and the import preview.
- **Other browsers.** Firefox and Safari weren't checked here (CI runs Chromium). Their focus rings and date
  fields differ.
- **Charts' own marks in forced colours.** In Chromium the charts' lines and points keep their own colours in high
  contrast rather than the person's theme's; the text, the controls and the tables beside each chart follow it.
- **Documents from a portal** (letters, reports, HTML pages shown in the drawer) are shown as the portal made
  them; their own accessibility isn't Sanguity's to fix.
- **Enhanced (AAA) criteria** weren't targeted: 1.4.6 contrast 7:1, 2.4.13 focus appearance, 2.5.5 44 px targets.
