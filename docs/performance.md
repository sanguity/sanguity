# Performance budgets

The demo is two years of one person's records. A real install keeps much more: a ten-year Apple Health export, years
of portal records, thousands of claims. These budgets say how big and how slow Sanguity may get with records like
that, and [`tests/test_performance.py`](../tests/test_performance.py) fails when one is missed. CI runs it on every
pull request that can affect the app (#201).

## The big fixture

`python3 -I demo/generate.py <folder> --end 2026-11-15 --big` writes the demo with eight more years before its
story: routine care every couple of weeks with more tests than the story's, three prescriptions filled every month,
other care, portal messages and scanned documents; and readings from home (#180, #184): blood pressure a few
mornings a week, a thermometer during colds, a watch's blood oxygen each night for the last three years, with the
same taken at the clinic's visits. It is fictional and the same on every run, like the demo.

| | The demo | `--big` |
|---|---:|---:|
| Years | 2 | 10 |
| Events | 307 | 5,450 |
| Lab results (tests) | 442 (12) | 5,048 (47) |
| Claims | 96 | 2,000 |
| Documents (a small PDF each) | 1 | 1,001 |
| Payments | 96 | 1,333 |
| Watch and scale days | 20 months | 10 years |
| Blood glucose (#181) | none | 3 years of meter readings, 336 CGM days with their hours (#303) |
| Workouts | 115 | 1,026 |
| Home blood pressure and temperature readings (#1769: the demo's from the watch's first day) | 230 and 20 | 1,381 and 188 |

Blood glucose (#181) reaches the page as days, never as a CGM's five-minute readings, so the fixture has the days and
the meter's readings, in the receiver's shape: 77 KB of the watch data, 178 KB more for each CGM day's hours (#303:
each hour's count of readings and their percentiles, for the 24-hour profile), and about 850 elements on Body and
activity (a dot a meter reading, two paths a sensor's run of days, the profile's chart). The readings themselves stay
in the receiver's own database; what a year of them costs there is in
[docs/database.md](database.md#the-watch-receivers-own-database).

The test loads it as the setup build into a temporary data folder of its own and serves it with the real backend,
as `tests/browser_check.py` does with the demo. It also makes two more large inputs: a ten-year Apple Health
`export.xml` (17 MB, about 75,000 records, home blood pressure, glucose and temperature among them since #223) and a
patient on the fake SMART on FHIR server ([`tests/fakefhir`](../tests/fakefhir/README.md)) with 5,000 lab results on 500 days, 500 visits, 1,000 claims and
100 documents.

## The budgets

They are in one place, `BUDGETS` at the top of `tests/test_performance.py`; this table explains them. A budget that
changes changes in both.

Sizes and element counts are exact, so their budgets are close to what was measured: they catch the records page
sending something twice, or a list that stops being cut short. Times are the median of three runs (a drag's, the best
of five, below) and their budgets are about ten times what a developer's machine measures, so CI's slower, shared
machines pass while a regression like the one fixed below (seconds instead of a tenth of one) still fails. A cold
load's times (#1321, below) are the exception: absolute targets for a slow connection, whose throttling is the same on
every machine, the issue's where this slice reaches them and the median measured here +10% where it doesn't yet.

| Budget | What is measured | Measured | Budget |
|---|---|---:|---:|
| `records_bytes` | The records page's data, `GET /api/profiles/{id}/data`, as JSON: every record, its details apart (#217, below) | 2.29 MB | 2.6 MB |
| `records_gzip_bytes` | The same as nginx sends it (gzip at its default level) | 283 KB | 350 KB |
| `records_cold_s` | That request right after the records changed, put together from the database | 0.60 s | 2.5 s |
| `records_s` | That request again with nothing changed (the server keeps the answer) | 0.002 s | 0.25 s |
| `details_s` | A lab day's results as the drawer opens it, `GET /api/profiles/{id}/details?ids=…` (4.2 KB, #217) | 0.003 s | 0.25 s |
| `documents_s` | The Documents tab's list of the big profile's 1,000 documents, `GET /api/profiles/{id}/documents` (113 KB, documents 1): the records kept, one query, each file's 19-byte header for its size, no file read | 0.04 s | 0.25 s |
| `documents_cold_s` | That request right after the records changed, the records put together again first | 0.55 s | 2.5 s |
| `household_cold_s` | `GET /api/household` (#1669) with the big profile and three small ones, after the records changed: the big profile's records put together once, for its medications and what's waiting there (#1671) | 0.49 s | 2.5 s |
| `household_news_cold_s` | `household_cold_s` with an import new to the person on the big profile too (#1670): its records put together once for its doses, what the import flagged and what's waiting (#1671) | 0.55 s | 2.5 s |
| `household_waiting_s` | `GET /api/household` with six more profiles of five waiting imports each, all to be read again (#1671): `household.LOOK_SECONDS` (1.5 s) and the one being read then; the rest wait for the next load | 1.56 s | 3 s |
| `household_s` | `GET /api/household` with the big profile and three small ones again, nothing changed (each profile's digest kept) | 0.004 s | 0.25 s |
| `supply_cold_s` | `GET /api/profiles/{pid}/medications/supply` (#1667, refill 5) right after the records changed: the big profile's records put together once, then each current medication counted | 0.65 s | 2.5 s |
| `supply_s` | The same again, nothing changed: the kept records parsed (3.9 MB), the watch file read, each count worked out. The Overview asks once, after its records, while Today's doses shows, and never waits for it | 0.046 s | 0.5 s |
| `watch_bytes`, `watch_s` | `GET /api/profiles/{id}/watch`: ten years of watch and scale days, with the glucose and the home readings | 1.46 MB, 0.02 s | 1.5 MB, 0.5 s |
| `build_load_s` | The big build loaded into a profile (the first start, `setup rebuild`) | 0.23 s | 5 s |
| `export_s` | **Export everything** of the big profile: a 1.4 MB zip with its 1,000 documents | 0.38 s | 6 s |
| `fhir_export_s` | The same **as FHIR R4** (#205): a 3.7 MB zip, every record a resource, ten years of daily measures an Observation a day each | 1.4 s | 16 s |
| `import_s` | That zip imported into an empty profile through the background job: uploaded, previewed, saved | 1.7 s | 10 s |
| `apple_health_s` | The ten-year Apple Health `export.xml` imported the same way | 1.0 s | 10 s |
| `sync_s` | A connected source's first pull of the big FHIR patient (191 requests), its preview saved | 2.1 s | 15 s |
| `page_ready_ms` | The records page, loaded on each tab, from the request to its `sanguity:ready` mark (`www/js/app.js`) | 287 ms (the Timeline) | 1,500 ms |
| `tab_draw_ms` | A tab's first draw with the period **All**, the page loaded on another tab, to the next frame; and each **Show more** of the Timeline's list (#277, below) | 198 ms (Body and activity) | 1,000 ms |
| `tab_elements` | Elements in a tab with the period **All** | 10,476 (Body and activity, every card on Table) | 12,000 |
| `phone_page_ready_ms` | `page_ready_ms` at 375 px with the CPU four times slower, like a phone's | 748 ms (the Timeline) | 5,000 ms |
| `phone_tab_draw_ms` | `tab_draw_ms` the same way | 622 ms (Body and activity, every card on Table) | 3,000 ms |
| `pan_frame_ms` | A frame of dragging a tab's charts with the period **All** (Body and activity, Labs' charts and its heatmap, the Timeline), from the pointer's move to the frame after it, every chart drawn again (#292, #631, below) | 54 ms (Labs' heatmap) | 150 ms |
| `phone_pan_frame_ms` | `pan_frame_ms` at 375 px with the CPU four times slower | 91 ms (Body and activity; the heatmap 55 ms) | 250 ms |
| `share_page_px` | A share link's page with every section, of any date, at 1400 px (#491, below) | 11,347 px | 20,000 px |
| `static_bytes` | The app's stylesheets, fonts and SVG icons in `www/`, as nginx sends them (#253, below) | 250.2 KB | 320 KB |
| `cold_signin_paint_ms` | Sign-in's and setup's first contentful paint, loaded cold at 1.6 Mbps as the published image sends them (#1321, `ColdLoad`, below) | 400 ms (sign-in; setup 396 ms; #1321 slice 4) | 600 ms |
| `cold_paint_ms` | Every other page's the same way: the Overview, Settings, Sources, Sharing, the guide, Household and Help | 664 ms (Overview; Sharing 596 ms; #1321 slice 4) | 1,200 ms (the issue's) |
| `cold_ready_ms` | The Overview's `sanguity:ready` the same way | 3,284 ms (#1321, joined scripts; 3,972 ms just before) | 4,000 ms (the issue's) |
| `signin_sent_bytes` | The stylesheets and scripts sign-in's or setup's markup links, as the published image sends them, the larger (#1321) | 29.8 KB (sign-in; checkout 63.9 KB at level 1) | 38 KB |
| `records_sent_bytes` | The same for the records page | 390.7 KB (checkout 760.2 KB at level 1) | 489 KB |

Measured on 2026-12-04, with Redesign 8's shell, Overview and chart kit, on a 20-thread desktop (Intel Core Ultra 7
265K), Chromium headless, one run; the five #1321 rows on 2026-12-18, on the same processor with other work running
beside (load 2 to 5), the three lowered in slice 2b on 2026-12-19, and the #1321 rows on 2026-12-21 in slices 3a and 3b,
the higher median of two runs (load 2.0 to 4.7). The page's times are about twice the last measurement's (the records page ready on Body and
activity in 132 ms then, 285 ms now), all well within their budgets; the run wasn't repeated to tell how much of that
is the redesign and how much the machine. Each tab's own numbers, and the size of each part of the records data, are
printed at the end of the test's output; `PERF_REPORT=file.json` also writes
them to a file.

```sh
python3 tests/test_performance.py    # about 9 minutes, the cold load (#1321) 3 of them; needs Playwright's Chromium, like the browser check
```

## The static files (#253)

`static_bytes` doesn't depend on the records: it is what the redesign adds to the app's own files, so a new font,
stylesheet or icon set has to fit. It counts `www/css/*.css`, `www/fonts/*.woff2` and `www/icons/*.svg` (the icon
sprite and the app's icon) **as nginx sends them**: stylesheets and icons compressed (`gzip_types`, files of
1 KB and more; at level 1, so the stylesheets a little over what level 5 sends since #1321's slice 4), fonts as they are, since woff2 is compressed already. The install icons (PNG) are fetched only when the
app is installed.

Measured on 2026-12-04 (`static_parts_bytes` and `static_css_raw_bytes` in the test's output):

| | As sent | On disk | What a page fetches |
|---|---:|---:|---|
| Stylesheets (tokens, base, app, auth, summary, records, sources, settings, sharing, share) | 111.8 KB | 326.8 KB | sign-in and setup: tokens, base and auth; every other page: tokens, base and app, and its own sheet where it has one, or its own `<style>` |
| …of them app.css | 100.5 KB | 301.3 KB | |
| Inter, Latin | 48.3 KB | 48.3 KB | every page |
| Inter, Latin Extended | 85.1 KB | 85.1 KB | only a page with a character in its range (a name with ő or ł, say) |
| SVG icons: the sprite (#257, #354) and the app's icon | 4.7 and 0.4 KB | 15.6 and 0.4 KB | the sprite: every page with an icon, once; the app's icon: none (the browser's tab) |
| All | 250.2 KB | 476.1 KB | |

On 2026-12-18 (#1321) the stylesheets were 138.9 KB as sent and 406.6 KB on disk, and `static_bytes` 277.8 KB: the
features since, and `auth.css` (3.6 KB as sent, 9.1 KB on disk; `app.css` 0.6 KB less without the sign-in rules).
On 2026-12-19 (#1321 slice 2b) they are 148.3 KB as sent and 424.6 KB on disk, and `static_bytes` 287.2 KB: `app.css`'s
rules that only one page uses are in that page's own sheet, `records.css` 30.8 KB as sent, `sources.css` 6.6,
`share.css` 4.2, `sharing.css` 2.9 and `settings.css` 2.8, and `app.css` is 82.5 KB (121.7 before). The six files
compress apart, and each sheet has its own header and `@layer` statement, so together they are 8.0 KB more than one
`app.css` was; a page is sent less of them (below).

On 2026-12-21 (#1321 slice 3a), `static_bytes` stays on the checkout's commented files so its history stays comparable (290.7 KB: stylesheets 151.7 KB as sent, 435.7 KB on disk; fonts 133.3 KB; icons 5.6 KB). The published image's comment-free copies (`tools/slim.py`) are printed beside it as `static_slim_bytes`: **217.7 KB** (stylesheets 78.7 KB as sent, fonts 133.3 KB, icons 5.6 KB).

| | Checkout (as sent) | Image (comment-free, as sent) | On disk (checkout) |
|---|---:|---:|---:|
| Stylesheets (`www/css/*.css`) | 151.7 KB | 78.7 KB | 435.7 KB |
| Fonts (`www/fonts/*.woff2`) | 133.3 KB | 133.3 KB | 133.3 KB |
| Icons (`www/icons/*.svg`) | 5.6 KB | 5.6 KB | 16.0 KB |
| All (`static_bytes` / `static_slim_bytes`) | 290.7 KB | 217.7 KB | 585.0 KB |

The stylesheets are twice what they were before Redesigns 4 to 8 (51.7 KB as sent, 159 KB on disk): the shell's
sidebar, rail and phone bars, every tab's and page's rework, and the chart kit's marks. Source Serif's 93 KB going
(below) leaves the total lower than before them.

The font is variable, so one file holds every weight (Inter's weight axis). Source Serif 4, the titles' and headline
values' face until the refresh to one family, was 51 and 42 KB more (its Latin and Latin Extended files, without the
optical size axis that made the Latin one 122 KB, #328); its row is out of the table and its 93 KB out of the total.
The browser keeps the fonts for a year (`nginx.conf`, `/fonts/`) and the service worker keeps them for offline use, so they're fetched once
a device. The sprite holds only the Lucide icons the app uses: 16 in place of glyphs (#257), and 41 for the kinds of
record, the sidebars and the bar's menus (#354), chosen small and shared where one meaning covers two places. Each
icon added is about 150 to 250 bytes on disk (`tools/build_sprite.py`).

**How the budget came to count what's sent.** Until Redesign 3 it counted bytes on disk: 390 KB, raised to 400 KB once
Redesign 3's sprite and components had used the room left for them (393.6 KB, then 396.3 KB with its review's fixes).
That left 3.7 KB for Redesigns 4 to 7. The stylesheets are 159 KB on disk but 51.7 KB as sent, because they're
commented throughout, so a budget on disk measured comments as much as rules. Since Redesign 4, at the owner's choice,
it counts what a browser downloads: 281.9 KB, with the budget at 310 KB, room for Redesigns 4 to 7 (the shared shell
and phones, the data store, page layouts, the chart kit). In November 2026 the owner raised it to 320 KB, room for
0.2.0's new features' styles. nginx sends the SVG sprite compressed too (it didn't before).
A second font, a heavier cut, more icons or a large stylesheet still have to be argued for.

### A cold load on a slow connection (#328, #1321)

Nothing cached and no service worker, at 1.6 Mbps down, 750 kbps up and 150 ms latency, each load in a fresh browser
at 1400 px, the pages, stylesheets and scripts gzipped as nginx sends them. `ColdLoad` in `tests/test_performance.py`
measures it, with the rest of the test or on its own:

```sh
python3 tests/test_performance.py ColdLoad    # about 3 minutes
```

It serves the app behind a proxy that compresses as `nginx.conf` does (`NginxGzip`: its `gzip_types`, files of 1 KB
and more, each at its location's level (`gzip_comp_level`), and scripts by either name nginx may give them), for the cold load's own requests only, so the
other budgets measure what they did. Chromium's network throttling takes those three values as they are (a DevTools
preset's latency is another). Each page is loaded once first, not counted (the server then has its records kept, as a
running install has), then five times (three for Sources, Sharing, the guide, Household and Help, which #328 didn't
measure), and the median counts. The pages show the demo profile (`server/demo.py`, the records a new install first
shows), added for the test and removed after it. A page's paint is its first contentful paint, text on the screen
(its first paint is the same on every page here); the Overview's ready is its `sanguity:ready` mark.

**#328** was measured in November 2026 and **Now** with Redesign 8 on 2026-12-04 (#1319), each with a script of its
own; the second gave within 65 ms of the first's column on #328's commit, and `ColdLoad` within 3.3% of the second's
on #1319's (1,252, 2,216, 5,676 and 2,412 ms), so the columns can be compared. Between the two every page got 0.8 to
1.6 s slower to paint, for what was sent before it could: the records page's stylesheets had grown from 42 to 109 KB
as sent and its scripts from 221 to 578 KB (at 1.6 Mbps each 100 KB is half a second), and sign-in fetched `app.css`
(its buttons are the app's, #258) and a `util.js` grown from 17 to 107 KB on disk.

| | #328 | Now (#1319) | Before (dev, 2026-12-18) | auth.css | util.js split | defer | tab scripts | page sheets | comment-free (3a) | asked early (3b) | level 5 (4) | Budget |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Sign-in, first paint | 424 ms | 1,260 ms | 1,436 ms | 516 ms | 524 ms | 448 ms | 448 ms | 444 ms | 412 ms | 412 ms | 400 ms | 600 ms |
| Setup, first paint | | | 1,400 ms | 524 ms | 524 ms | 448 ms | 452 ms | 460 ms | 420 ms | 420 ms | 396 ms | 600 ms |
| Records (Overview), first paint | 832 ms | 2,188 ms | 2,756 ms | 2,740 ms | 2,752 ms | 1,248 ms | 1,256 ms | 1,124 ms | 708 ms | 776 ms | 664 ms | 1,200 ms |
| …ready (`sanguity:ready`) | 3,257 ms | 5,666 ms | 6,705 ms | 6,711 ms | 6,728 ms | 6,805 ms | 6,019 ms | 6,060 ms | 4,848 ms | 4,204 ms | 3,781 ms | 4,000 ms |
| Settings, first paint | 764 ms | 2,336 ms | 2,792 ms | 2,784 ms | 2,788 ms | 1,188 ms | 1,200 ms | 940 ms | 652 ms | 652 ms | 588 ms | 1,200 ms |
| Sources | | | 2,888 ms | 2,868 ms | 2,876 ms | 1,236 ms | 1,252 ms | 1,016 ms | 712 ms | 700 ms | 580 ms | 1,200 ms |
| Sharing | | | 2,732 ms | 2,688 ms | 2,640 ms | 1,208 ms | 1,224 ms | 960 ms | 668 ms | 664 ms | 596 ms | 1,200 ms |
| The guide | | | 2,316 ms | 2,316 ms | 2,324 ms | 1,244 ms | 1,252 ms | 976 ms | 676 ms | 680 ms | 572 ms | 1,200 ms |
| Household | | | 2,128 ms | 2,112 ms | 2,128 ms | 1,248 ms | 1,260 ms | 992 ms | 684 ms | 688 ms | 576 ms | 1,200 ms |
| Help | | | 1,760 ms | 1,752 ms | 1,776 ms | 1,244 ms | 1,252 ms | 992 ms | 688 ms | 692 ms | 584 ms | 1,200 ms |

**Before** and **defer** (the slice's end) were measured one after the other; each step's column was measured right
after the commit before it, so its own gain is the difference from its left neighbour. **tab scripts** (slice 2a, below)
was measured right after dev without it, on 2026-12-18 with other work running beside (load 1 to 2.5): dev's paints
within 8 ms of **defer**'s, its ready 6,926 ms. **page sheets** (slice 2b, below) was measured right after slice 2a's
head, on 2026-12-19 (load 1.8 to 3.6): its paints within 12 ms of **tab scripts**' (the Overview 1,252 ms, Settings
1,196 ms), its ready 6,014 ms. **comment-free** (slice 3a, below) was measured on 2026-12-21 right after its base
(Train 6, load 2.5 to 4.7; base Overview paint 1,136 ms, ready 6,345 ms; sign-in 448 ms, setup 452 ms; higher median of
two runs). **asked early** (slice 3b, below) was measured right after slice 3a on 2026-12-21 (load 2.0 to 2.7; higher
median of two runs). **level 5** (slice 4, below, with the last two asked early) was measured right after its base on
2026-12-22 (base Overview paint 788 ms, ready 4,238 ms; sign-in 412 ms, setup 416 ms).

- **auth.css.** Sign-in and setup loaded `app.css` (120.9 KB as sent) to draw one form. They load `tokens.css`,
  `base.css` and `auth.css` (3.6 KB as sent) now: the sign-in rules and word-for-word copies of the `app.css` rules
  the two pages use (`tests/test_css_tokens.py` keeps the copies equal to `app.css`'s).
- **util.js split.** `util.js` keeps what sign-in, setup, `pwa.js` and the moved pages use (25.9 KB as sent);
  `util-app.js` (28.0 KB) has the rest, for the app's pages. Sign-in already painted before its scripts arrived, so
  this shows in its load event, 120 ms sooner, and in its 48.3 KB of scripts where it was 75.1 KB.
- **defer.** Every page's scripts are deferred (`theme.js` aside, in the head), so a page paints once its
  stylesheets are in. The Overview's ready, which needs every script, moves by about 1.5% (6,705 → 6,805 ms), within
  its budget; unthrottled, the records page is ready as soon as before (`page_ready_ms`: the Overview 289 ms on both,
  every tab within 9%, the median of three runs each).
- **tab scripts** (slice 2a). Labs' scripts (its charts, heatmap, Compare and Latest), Body and activity's and Costs'
  aren't in the records page's markup now: `app.js` fetches a tab's (`TAB_FILES`, one list) when it's first opened,
  and all of them in the background once the page is ready, so a tab opened later is drawn at once. What the first
  load needs of them moved word for word into the scripts it loads (`core.js`, `charts.js`, `lab-ledger.js` and
  `health-data.js`, Body's reading of its data). The Overview is ready 13% sooner (6,926 → 6,019 ms, dev and this one
  after the other), sent 166 KB less script before it; a link straight to Labs' charts or to Costs is ready as soon as
  before or sooner (`cold_deep_ready_ms`: 6,914 → 6,870 ms and 6,928 → 6,368 ms). Unthrottled, every tab's ready and
  draw stay within 10% of dev's (`page_ready_ms`, `tab_draw_ms`, and the phone's; the Timeline's Show more, 11 ms, was
  past it in two runs of the two, within 2% in a third).
- **page sheets** (slice 2b). `app.css`'s pages-layer rules that only one page's files name are in that page's own
  stylesheet, linked right after `app.css` by that page alone: `records.css` (the records page), `sources.css`,
  `settings.css`, `sharing.css` and `share.css` (a share link's page). The rules moved word for word, in their order;
  a rule whose result could depend on its order against `app.css` stays there (`tests/test_css_tokens.py` checks
  both, and `page_sheets_check` in the browser check compares every element's computed style with `app.css` whole and
  with the sheets, on each page's states). Every other app page is sent 32.6 to 39.2 KB less stylesheet before its
  paint (the guide, Household and Help 133.7 → 94.5 KB as sent; Settings 97.3, Sources 101.1 and Sharing 100.4 KB with
  their own sheets) and paints 228 to 272 ms sooner; the records page 8.4 KB less (133.7 → 125.2 KB) and 128 ms
  sooner. The Overview's ready is within 1% (6,014 → 6,060 ms), its scripts and records unchanged; unthrottled,
  every tab's ready and draw within 10% of slice 2a's in at least one of two pairs of runs (`page_ready_ms`,
  `tab_draw_ms`, and the phone's; past it in one pair: Labs' heatmap ready 295 → 325 ms, then 320 → 325; the
  phone's Latest 631 → 699 ms, then 692 → 650; the phone's Documents 603 → 616 ms, then 566 → 647; Costs' draw
  27 → 30 ms, then 28 → 28).
- **comment-free copies** (slice 3a). In the published image's build (`docker/app.Dockerfile`, stage `pages`),
  `tools/slim.py` blanks every comment in `www/js/*.js` and `www/css/*.css`: each comment character becomes a space,
  line breaks are kept, and trailing spaces outside strings and templates are dropped. Nothing else moves, so every
  line and column in an install's console matches the source at that release, with no source maps. Only the published
  image serves these copies (`compose.yaml`, `python3 -m server` and the checkout's `www/` keep the commented files);
  the CSP is unchanged, and the `release-image` job checks every served script and stylesheet matches `tools/slim.py`.
  Before the Overview's ready, 302.8 KB less is sent (CSS 127.8 → 64.3 KB, JS 618.1 → 378.7 KB); its ready drops
  1,497 ms (6,345 → 4,848 ms), its paint 428 ms (1,136 → 708 ms), and deep links to Labs' charts (7,195 → 5,567 ms)
  and Costs (6,729 → 5,155 ms) drop with it.
- **asked early** (slice 3b). A small head script on `index.html` (`www/js/early.js`, before the stylesheets, not
  deferred) asks `me` and `settings/user` right away, and once `me` answers, for the profile the boot will open (under
  the same conditions as `app.js` and `nav.js`: not when changing a password, setting up two-factor, starting on
  Household, or opening a missing profile), asks `data`, `settings`, `watch`, `latest/seen`, `cycle` (owners and editors
  only), `explanations` and `lab-test-pages`. Each answer is handed once to the first plain `util.js` `api()` GET of
  that path (`me` once the requests it leads to are made, so a late answer doesn't ask for them twice, #2014), and
  `app.js` lets go of anything unused at the ready mark (`sgEarlyEnd()`), its download cancelled. It leaves out
  `visit-workouts` and `news` (slice 4 asks them), `connections/warnings`, documents, visit prep and the
  sidebar's Waiting-for-you count. The Overview's ready drops 644 ms (4,848 → 4,204 ms; deep links: Labs' charts
  5,567 → 4,895 ms, Costs 5,155 → 4,510 ms), because all nine requests now arrive while the scripts do (at 363–1,717 ms
  instead of after `scripts_end` at 3,413 ms). The Overview's first paint rises 68 ms (708 → 776 ms, still 424 ms under
  1,200 ms) because the early responses share the slow link with the stylesheets; the remaining gap to 4,000 ms is
  mostly the one round trip after `scripts_end` (3,975 ms) for `news` and `visit-workouts` (about 170 ms).
- **level 5, and the last two asked early** (slice 4, 2026-12-22, each measured on its own and together, seven loads of
  the Overview; its base, dev that day, 4,250 ms, and 4,243 ms on CI). `nginx.conf` compresses `/css/` and `/js/` at
  level 5 instead of 1 (`gzip_comp_level`; the API's answers stay at 1): before the Overview's ready its scripts are
  340 KB instead of 386 KB and its stylesheets 51 KB instead of 66 KB, for 6 ms more of the server's time for all of
  them: ready 3,918 ms, first paint 664 ms. `early.js` asks `news` as the records' answer arrives (it reads the records
  that answer put together, so never beside it) and `visit-workouts` once the settings have said there are workout rules
  too: ready 4,106 ms alone, 3,773 ms with both (3,781 ms measured again; deep links: Labs' charts 4,942 → 4,446 ms,
  Costs 4,535 → 4,058 ms). `nav.js`'s own `GET /api/me`, after the scripts, is waited for by
  nothing and stays.
- **joined scripts**. A browser asks for six files at a time over HTTP/1.1, so a page of 53 scripts waited for one round
  trip after another. The published image's build joins each app page's deferred scripts into four or five files, whole
  and in the page's order (`tools/join.py`, after `tools/slim.py`; not the share page, whose port serves an exact list of
  files). A script that can leave the page as it loads ends its file, so nothing runs after it, as before. Each file is
  named by a digest of its contents, so `nginx.conf` lets the browser keep it a year, where every other script is fetched
  anew at each visit; the pages themselves are never kept, so an update shows at once. The Overview's ready drops from
  3,972 to 3,284 ms (deep links: Labs' charts 3,980 ms, Costs 3,589 ms). Whole loads: Settings 2,479 → 2,279 ms,
  Sources 2,510 → 2,118, Sharing 2,642 → 2,345; the guide (1,753 ms), Household (1,578) and Help (1,581), with fewer
  scripts, within 2% of before. The first paints are the same. With the service worker installing meanwhile, everything
  over one such line, the big profile's Overview is ready in 8.0 s instead of 10.0 on a first visit and 4.3 s instead of
  6.4 on the next; the worker has more to keep (each page has files of its own) but is done no later, as it takes the
  page's own from the browser's copy (16.2 s, before 17.7). The `release-image` job compares every joined file, page and the worker's list with the tool's.

What a page is sent before its first paint (`cold_before_paint_by_page` in the test's output), as sent:

| | Before | After | Tab scripts | Page sheets | Comment-free (3a) |
|---|---:|---:|---:|---:|---:|
| Sign-in | 1.8 KB page, 132.9 KB CSS, 75.1 KB JS | 1.8 KB page, 15.6 KB CSS, 0.6 KB JS (`theme.js`) | the same | the same | 1.8 KB page, 6.1 KB CSS, 0.5 KB JS |
| Records (Overview) | 6.7 KB page, 132.9 KB CSS, 246.5 KB JS | 6.7 KB page, 132.3 KB CSS, 40.7 KB JS | 6.7 KB page, 133.7 KB CSS, 40.7 KB JS | 6.7 KB page, 125.2 KB CSS, 26.5 KB JS | 6.7 KB page, 64.3 KB CSS, 0.5 KB JS |
| Settings | 10.0 KB page, 132.9 KB CSS, 313.2 KB JS | 10.0 KB page, 132.3 KB CSS, 28.9 KB JS | the same | 10.0 KB page, 97.3 KB CSS, 3.0 KB JS | 10.2 KB page, 50.7 KB CSS, 1.6 KB JS |

The scripts that arrive before an app page's paint now are the first ones its markup lists, fetched beside the
stylesheets; nothing waits for them, so with less stylesheet fewer of them are in by the paint. Before the tab scripts the Overview was sent 748.9 KB of scripts before its
ready and its records (85.8 KB), which is what its ready waits for; now 583.1 KB of scripts
(`cold_before_ready_by_page`), the tabs' own coming after it.

How much of each file a page uses as it loads (`ColdLoad.test_what_each_page_uses`, report only: Chromium's
coverage of the rules matched and the code run, on disk):

| | Stylesheets used | Scripts run |
|---|---:|---:|
| Sign-in, before | `app.css` 4.2 of 363.7 KB | 79.9 of 179.6 KB |
| Sign-in, after | `auth.css` 3.8 of 9.1 KB | 44.7 of 118.1 KB |
| Records (Overview) | `app.css` 35.1 of 361.6 KB | 714.4 of 1,781.9 KB, in 60 scripts |
| Records (Overview), tab scripts | `app.css` 35.1 of 366.1 KB | 729.5 of 1,826.0 KB, in 62 scripts (the tabs' own among them, run as they load after the ready) |
| Settings | `app.css` 14.5 of 361.6 KB | 376.4 of 837.2 KB |
| Records (Overview), page sheets | `app.css` 27.3 of 245.2 KB, `records.css` 7.6 of 89.2 KB | 728.8 of 1,826.3 KB, in 62 scripts |
| Settings, page sheets | `app.css` 14.5 of 245.2 KB, `settings.css` under 0.1 of 6.9 KB | 343.3 of 842.7 KB |

(`tokens.css` counts 13.6 of its 18.2 KB used on every page: each custom property a rule reads counts.) Slice 2a
loaded each records tab's scripts when the tab is first opened (above: the Overview ready in 6,019 ms), and slice 2b
split `app.css`'s pages layer by page, so every app page paints within the issue's 1,200 ms; the budgets are lowered to
what the two measure. Slices 3a and 3b brought the Overview's ready from 6,345 ms (Train 6) to 4,204 ms: comment-free copies built into the
published image (`tools/slim.py`) cut 1,497 ms (4,848 ms), and starting the boot's first nine API requests in
`www/js/early.js` cut another 644 ms (4,204 ms). Every paint target is met (sign-in 412 ms, setup 420 ms, Overview
776 ms, every other app page 652–700 ms). Slice 4 took the last 204 ms and more
(3,781 ms): every target of the issue is met. The service worker's install fetches every file of the app; it begins once the page is ready (#2141), so on a first visit it no longer shares the connection with the records: on a 1.6 Mbps line, one busy machine, the Overview was ready in 6.6 s, as with no worker at all, against 7.8 s before. After an update the browser looks for the new worker by itself once the page is ready (6.3 s both ways).

nginx listens without HTTP/2 (`nginx.conf`), so a browser fetches over six HTTP/1.1 connections at most; a proxy in
front that speaks HTTP/2 to the browser shares one connection between the files differently, and its numbers can
differ from these.

The first paint was late because of Inter's preload, not the font's size: a preloaded font is fetched at the same
priority as the stylesheets, so on a slow connection it shares their bandwidth and the page paints when both have
arrived. No page preloads a font now, so a page paints in the fallback within 20 to 40 ms of what it did before the
fonts, and swaps to Inter when it arrives (0.8 s on sign-in; on the records page before its records are drawn). The
fallbacks are sized to the fonts (#329, `www/css/base.css`), so the swap hardly moves anything: a layout shift of 0.001
at most on the Overview, Settings, Costs and Body and activity, at 1400 and 375 px (`tests/browser_check.py` holds the
fonts back to check it). Until the refresh to one family the titles and headline values were in Source Serif 4,
which arrived 3.7 s into the records page's cold load and 1.7 s into Settings', and swapped in place.

### Refill running low (#1667, refill 5)

The Overview asks for `GET …/medications/supply` once Today's doses is drawn, after its records, and never waits for
it; the route reads the records the page's own request kept (nothing put together: `ServerBudgets.test_supply_api`
counts it). On the big profile, base (refill 4 and cold load 1, no page asking) → head (this slice): `supply_s` 0.044
→ 0.047 s, the Overview ready 337 → 324 ms (phone 668 → 744), the Medications tab 358 → 315 ms (phone 743 → 803),
`tab_elements` (Medications) 1,199 → 1,218, `cold_ready_ms` 6,914 → 6,991 ms, `records_sent_bytes` 882.3 → 893.9 KB. A
dose write updates the kept records in place after commit (`records.keep_doses`, #1959), so the next supply GET reads
them without putting them together again (`Routes.test_a_dose_write_keeps_the_records_warm_for_supply` counts it).

## What the budgets found, and what changed (#201)

| | Before | After |
|---|---:|---:|
| Body and activity, first draw with ten years of watch data | 1,988 ms | 110 ms |
| …on a phone (CPU four times slower) | 8,018 ms | 453 ms |
| The records page loaded on Body and activity | 1,955 ms | 132 ms |
| Costs, first draw with the period **All** | 146 ms | 35 ms |
| …on a phone | 634 ms | 171 ms |
| Timeline, first draw with the period **All** | 98 ms | 63 ms |
| Elements on Costs with the period **All** | 14,479 | 3,812 |
| The big profile's own export imported back | refused ("didn't recognise these files") | 0.86 s |

- **Body and activity** looked through every weight reading for each reading to find the ones within 90 days, and
  turned each sleep-stage list into a lookup once per night instead of once (`hData` in `www/js/health.js`). Both
  grew with the square of the days: about 3,650 nights made it seconds. The readings are now put in time order and
  the nearby ones found from there, and each lookup is made once.
- **Costs** lists the first 25 amounts under its out-of-pocket card, with **Show all N** for the rest, as its claims
  table does (#1304; 200 at a time before); a payment that is open stays listed. Ten years of claims and payments were 1,724 rows drawn on every
  change.
- **Dates** are formatted with one formatter per format, kept (`_fmt` in `www/js/dates.js`), instead of a new one
  for every date shown; the timeline and Costs show thousands.
- **A big export imports again.** The Sanguity importer looked for `"events":` in the first 64 KB of `data.json`,
  but an export lists the profile-wide parts first, and ten years of payments are more than 64 KB. It now reads the
  file a megabyte at a time until it finds it (`server/importers/sanguity.py`).
- **The fake FHIR server** copied every matching resource for each page it served; it copies only the page now, so
  a 5,000-result pull takes 1.7 s in the test instead of 6.8 s. This is the test tool only (`tests/fakefhir`).

No index was needed: every query the records page and the imports make on a profile already uses one, and the
server's time is mostly decrypting rows (each is encrypted on its own), which grows with the records and nothing
else.

## The Timeline, dragged (#300, #631)

The Timeline's lanes drew a mark for every record, 10,903 elements on **All** with ten years (the most of any tab),
and its own drag drew them again at about 50 ms a frame, moving the overview strip's window only when let go. On the
chart kit (`www/js/timeline.js`) a lane's marks within 6 px of a mark's first are one mark with how many it holds,
the watch's steps are one path of each pixel's tallest day (`ckDecimate`), and each lane's records come from one pass
over them. Its drag, pinch and wheel go through `panZoom` (`www/js/charts.js`), drawing the lanes and the strip's
window once a frame and its list once let go; it is in `PAN_TABS`, within `pan_frame_ms` and `phone_pan_frame_ms`.

| The big fixture, period **All** | Before | After |
|---|---:|---:|
| Elements on the Timeline (its lanes and its list's first page) | 10,903 | 5,551 |
| …in its chart | 6,908 | 1,562 |
| Timeline, a frame of a drag | 50 ms | 17 ms |
| …on a phone (CPU ×4) | | 46 ms |

## The Timeline's list, all of it (#277)

The Timeline's list of events stopped at 600 rows and said to narrow the dates, which ten years of records reach. It
draws 400 events at a time now, whole days, with **Show more** for the next 400; each month of it is
`content-visibility: auto`, so the browser skips laying out and painting the months off screen. Workouts (most of a
watch-wearer's events) are left out of the list unless asked for, their lane staying, and a day's several fold into
one row when they are listed. The test draws the big fixture's list with the period **All** and presses Show more
until every event is listed, the first new row focused each time (`check_timeline`), each press within `tab_draw_ms`:

| The big fixture, period **All** | Desktop | Phone (CPU ×4) |
|---|---:|---:|
| Events listed (workouts left out) | 1,878 | 1,878 |
| Drawn at first, and presses of Show more to list them all | 400, 4 | 400, 4 |
| The slowest press | 22 ms | 102 ms |
| Timeline, first draw | 75 ms | 290 ms |
| Elements on the Timeline at first, and with everything listed | 10,896, 24,825 | |

`tab_elements` counts a tab as first drawn; with the whole list shown the Timeline has more, which is what someone
asks for by pressing Show more, and the months off screen cost no layout or paint.

The Documents tab (documents 1) is in `page_ready_ms`, `tab_draw_ms` and `tab_elements` too: its first draw is timed to
its rows, its list asked for as it's drawn (74 ms; 141 ms on a phone), and it draws 25 of the 1,000 documents, then
Show 25 more.

## Body and activity's tables (#460)

A card's Table on Body and activity drew a row for every day of the period: on ten years Heart rate's had 3,493 rows,
and with every card on Table the tab had 63,709 elements, a redraw taking about 2 s on a phone. Each table shows its
latest 200 rows now, with **Show more** for the next 200, as Costs' list does. The test draws the tab again with every
card on Table ("health, every table" in `tab_draw_ms` and `tab_elements`):

| The big fixture, period **All**, every card on Table | Desktop | Phone (CPU ×4) |
|---|---:|---:|
| Elements | 10,260 | |
| First draw | 124 ms | 549 ms |

## A share link's page (#491)

A share link to ten years with every section the big profile offers (twelve, the four home measures among them) drew
every row: Costs and claims its 2,000 claims (58,717 px at 1400 px), each home measure 1,000 readings (about 29,500
px each), and the page was 162,286 px tall. Visits, procedures, costs and each home measure now show their latest
20 when there are more than 40, saying how many there are, with **Show all** (the first row it adds focused); Lab
results was already one table of the latest results, with each history on demand (#289). The page is 9,812 px.
`share_page_px` is that height at 1400 px; the test also presses Costs' Show all and finds every claim.

The server still sent every row, cut only on screen. Since #498 the view sends a long section's latest 20 and how many
there are, and Show all asks for that section in full (logged as a view of it): the ten-year link's view went from
877 KB to 460 KB, nearly all of it now Lab results' 5,432 results (each history is shown whole, and printed). The test
checks that the view holds no more than the latest 20 of each long section.

Printed with every history open (#509), a year's link to visits, lab results and medications is 8 Letter pages and ten
years of lab results 170; `test_share_printed` checks that no page before the last is more than a quarter empty and
that Latest results' column names head each page with its rows, never a page holding only a history.

## A record's details when it's opened (#217)

Of the 3.5 MB the records page read, 1.4 MB was each record's details (a result's rows, a claim's lines, a message,
a letter), mostly for records nobody opens. The page now asks for them when the drawer opens a record:
`GET /api/profiles/{id}/details?ids=…`, a lab day's results in one request, kept for as long as the page is open.

| The big fixture | Before | After |
|---|---:|---:|
| The records page's data, as JSON | 3.51 MB | 2.11 MB |
| …as nginx sends it | 443 KB | 256 KB |
| Its details | 1.39 MB | 15.5 KB (a lab day's list of results; of an immunization what the Overview lists) |
| Opening a lab day | nothing more | 3.8 KB, 0.002 s |

What the page reads of details without opening anything stays in its data (`LISTED` in `server/records.py`): a lab
day's list of results, which counts them, finds a day by its tests' names and lists them in the drawer, and of an
immunization the dose and where or by whom it was given, which the Overview lists. Everything else on the page that read
details did so inside the drawer: a result's rows in the chosen units (#41), the same result from another source
(#96), the sources of what was merged in (#100). The server's own readers (the visit summary and its measures,
share links, both exports, the medications' history) read the records with every record's details, as before
(`records.served`). The server keeps both, and each record's details apart, until the records change.

The offline copy (#56) keeps the details of the records opened on that device, with the revision of the records they
belong to (`X-Records-Rev`): a reload of the same records keeps them, a change starts again. A change made on the
page (#271) goes into the copy from its reply, which says the revision after it (#405): a dose, a journal entry, a
reminder or a Costs mark keeps the details kept so far, and an edit, whose reply carries the records whole, starts
them again. Keeping every record's
details instead would put back the 1.4 MB for each copy, and more than the person ever looked at on that device.

## Ten years, dragged (#292)

Dragging a chart draws every chart of the tab again in each frame, for the moved window. On ten years Body and
activity drew a mark for each day or reading, 16,408 elements: a frame took 75 ms on the desktop (about 13 frames a
second) and a third of a second on a phone. The test drags each tab's charts with the period **All** as a mouse would,
8 px a frame (`PAN_JS` in the test, in a page of its own), and times each frame to the one after it. Each tab is
dragged once first, not counted (that drag pays for compiling and layout caches), then five times; a tab's time is
the best of those five drags' median frames, so a slow moment on a shared runner raises one drag while a slower page
raises them all (#1601). `pan_frame_ms` and `phone_pan_frame_ms` are that time on the slowest tab.

- **Decimation** (`ckDecimate` in `www/js/chartkit.js`): a series with more points than its marks have room for is
  drawn with fewer. Its points are put in columns along the time axis and each column keeps what shows at that size:
  a line its first, lowest, highest and last point of each pixel, so its path is the same to the pixel; a band its
  lowest low and highest high; dots the lowest and highest in each half a dot's width, and every reading flagged ▲ or
  ▼; bars from zero the tallest of each pixel. Body and activity's charts (`hChart`), Labs' charts (`drawChart`) and
  the heatmap on a phone (a pixel's cell holding the result furthest outside its range, where ten years' draws are
  under a pixel each) draw through it. It is still SVG, so axe, forced colours and the keyboard work as before, and the
  tables, tooltips and the keyboard's steps read every point, never the decimated ones.
- **Bars of one colour are one path** on Body and activity (sleep's stages, steps): 1,566 rectangles were three paths
  that look the same.
- **A frame of a drag is drawn at the chart's width as it was**, not measured again: each chart read its box's width
  after the one before it was drawn, so the browser laid the tab out again for each of its charts. The
  heatmap's panel names, cut to fit their column, are measured once a width (they were measured in every frame, the
  whole grid laid out to do it), and its procedures are found by day once, not among every record for each column.

| The big fixture, period **All** | Before | After |
|---|---:|---:|
| Body and activity, a frame of a drag | 75 ms | 41 ms |
| …on a phone (CPU ×4) | 333 ms | 70 ms |
| Labs' heatmap, a frame of a drag | 49 ms | 41 ms |
| …on a phone | 337 ms | 154 ms |
| Labs' charts, a frame of a drag | 17 ms | 17 ms |
| Body and activity, first draw | 153 ms | 126 ms |
| …on a phone | 711 ms | 410 ms |
| Elements on Body and activity | 16,408 | 9,417 |

Before and after were measured on one machine, a slower one than the desktop above. Frames are counted to the next one the browser paints, so a desktop's are steps of about 17 ms. On a phone the heatmap
was the slowest: its ten years are 5,012 cells, each one a result to hover and open, and only on a phone are its
columns narrower than a pixel. The Timeline's lanes drew a mark a record (10,903 elements on **All**) until #300,
below.

The phone's budget was set for CI's runner, which takes about 2.2 times as long as the machine above (the heatmap's
phone frame was 332 ms there, so the budget was 450 ms for a while). On a phone at ten years most of the heatmap's
frame was the browser making and drawing about 10,000 one-pixel cells, each with its own style and four `data-*`.
Since #300 a row whose columns are under a pixel wide is one path per colour, a run of pixels of one colour one
rectangle in it, and the pointer's x finds the result under it; cells a pixel wide or more are each a rectangle as
before. The budget is back to 250 ms.

| The big fixture, period **All**, on a phone (CPU ×4) | Before #300 | After |
|---|---:|---:|
| Labs' heatmap, a frame of a drag | 170 ms | 51 ms |
| Labs' heatmap, first draw | 351 ms | 176 ms |

Measured on one machine, the slower one, with three other test runs on it; Body and activity's frame (117–128 ms
there) is now the slowest.
