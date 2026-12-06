# iPhone: Life Dashboard for iPhone in place of Health Auto Export (design)

2026-12-06. Owner's choice: option B.

## Why

A first user's feedback on setting up Sanguity. On iPhone, Sanguity points people at Health Auto Export: a
subscription (its Premium, for sending to a server), a REST API automation per data type, and the secret typed into
a header by hand. The Android app Sanguity already uses, Life Dashboard, has an iPhone version from the same
developer (github.com/owen282000/life-dashboard-companion-app-ios; on the App Store as **Health Data for Home
Assistant**, US$5.99 once). It sends the Android app's payload: the same keys, fields, units and HMAC-SHA256
`X-Signature` signing, with `"source": "healthkit_ios"`. So an iPhone can be set up the way an Android phone is.

## Goals

- The iPhone setup on Sources → Phone and watch, the guide's phone step, and the README lead with Life Dashboard for
  iPhone, set up like Android: the upload address and the secret, one signed upload carrying every type.
- The receiver takes Life Dashboard uploads from an iPhone as it takes them from Android: today it skips any upload
  whose `source` isn't `health_connect`.
- What an iPhone sends shows the same as from Android: steps, heart rate, HRV, sleep with stages, workouts, weight and
  body composition, blood pressure, body temperature, blood oxygen, respiratory rate, VO2 max, glucose, cycle
  tracking (opt-in, as now), deletions, daily totals and backfill.

## Non-goals

- Removing Health Auto Export. It stays, as an optional extra on iPhone for what only it sends: ECG recordings,
  irregular rhythm notifications, and Apple Health's medication doses. People already using it keep working.
- The iPhone-only keys Life Dashboard adds (Activity rings, walking metrics, wrist temperature, breathing
  disturbances, body mass index, waist circumference, time in daylight): not shown yet; they're kept in the raw
  archive like every upload, so they can be read later.
- QR pairing with the app's own pairing protocol.

## Anti-goals

- HRV mixed up: Apple Health's HRV is SDNN, Health Connect's is RMSSD; Life Dashboard sends both in the same field.
  An iPhone's must go on the SDNN line, never the RMSSD one.
- Readings counted twice when someone runs both Life Dashboard and Health Auto Export on one iPhone.

## Approaches

- **A: replace Health Auto Export outright.** Simplest, but iPhone users lose ECG and medication doses. Turned down.
- **B (chosen): Life Dashboard first, Health Auto Export optional.** Life Dashboard is the iPhone setup; Health Auto
  Export moves under "Also want ECG recordings or medication doses?", with only those automations.
- **C: keep both as equals and let people choose.** More words on a first-run page that a first user already found
  hard. Turned down.

## Design

- **Receiver (watch/receiver.py):** take `healthkit_ios` uploads on the Health Connect path, wherever it now checks
  for `health_connect` (ingest, the glucose re-read, the vitals' app column). An iPhone's `heart_rate_variability`
  goes on the SDNN line. Where Life Dashboard (from an iPhone) and Health Auto Export both give a metric for a day,
  Life Dashboard's value is used, as Health Connect's is today; Health Auto Export still fills in ECG, notifications
  and doses. The app label says which phone app sent a reading (Life Dashboard on iPhone, on Android, Health Auto
  Export).
- **Sources → Phone and watch (www/js/sources-watch.js):** the iPhone steps become Android's, with the App Store
  name and price, and the iPhone's rule that plain `http://` works only to a home network address. Under them,
  folded: "Also want ECG recordings or medication doses?" with the Health Auto Export steps for those only.
- **Words:** the card's hint and about text, the guide's phone step, README and docs/importers.md name Life Dashboard
  for both phones; the CHANGELOG says what changed and that existing Health Auto Export setups keep working.

## Left to the builder

- Where the SDNN split is made (on ingest, by a key of its own, or in the summary by the payload's source), as long as
  re-reading the raw archive gives the same result.
- Test payloads: built from the iPhone app's documented payload (its docs/webhook.md), fictional values.
