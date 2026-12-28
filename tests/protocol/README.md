# The Life Dashboard Protocol's checker (#1701)

`check_receiver.py` and `payloads.json` are the Life Dashboard Protocol's conformance checker and its test uploads,
copied here unchanged from release 1.4.0, so CI never downloads them. `receiver_harness.py` is ours: it starts
`watch/receiver.py` as the checker asks and prints what it kept. `tests/test_receiver_protocol.py` runs the checker on
every MUST case of status and storage, in the tests job of `.github/workflows/check.yml`.

| File | SHA-256 |
|---|---|
| `check_receiver.py` | `4fb86a181b5b3b1f9eee3f2447d2ce504bfac19ef223c212db8f52a41197b258` |
| `payloads.json` | `b0e07a1258244a28fa11abd1dcf0a5e27248946b2e3abef2d8a29de2c8a4a58e` |

| | |
|---|---|
| Source | [the Life Dashboard Protocol](https://github.com/owen282000/life-dashboard-protocol), tag `1.4.0` (commit `c9f6e35131da99b321c93a56a3a5264b347b27b3`) |
| Upstream paths | `vectors/check_receiver.py`, `vectors/payloads.json` |
| Fetched | 2026-12-18, once, by hand (release 1.3.0 was here first, the same day) |
| Licence | MIT, © 2026 Owen Vogelaar: [life-dashboard-protocol-LICENSE.txt](life-dashboard-protocol-LICENSE.txt), the repository's `LICENSE` at the tag, which covers `vectors/` |

Check them: the tag's own `vectors/SHA256SUMS` lists both SHA-256 above, and
`gh api -H "Accept: application/vnd.github.raw" "repos/owen282000/life-dashboard-protocol/contents/vectors/check_receiver.py?ref=1.4.0" | sha256sum`,
and the same for `vectors/payloads.json`, give them too. The test `Vendored` checks the files here against them.

The test uploads are the protocol's own, written by its `vectors/generate.py` from the apps' documentation: fictional,
not captured from a phone.

## Run it

`python tests/test_receiver_protocol.py`, or by hand from the repository's root:

```sh
python3 -I tests/protocol/check_receiver.py http://127.0.0.1:{port}/ingest --vectors tests/protocol/payloads.json \
  --start "python3 -I tests/protocol/receiver_harness.py --port {port} --db {dir}/db" \
  --state-command "python3 -I tests/protocol/receiver_harness.py --db {dir}/db --dump"
```

The checker starts the receiver fresh for every case, with `LIFE_DASHBOARD_SECRET` set to the case's secret, posts the
case's uploads to `/ingest` (the receiver's one upload path), and then compares what `--dump` prints with the case's
`state`. `--level should` adds the SHOULD cases; the 19 that need the receiver's clock set (`needs_clock`, R41) are
skipped, as the receiver takes no clock from a header. It runs with `-I`: it is downloaded code, so no `PYTHONPATH`, no user
site and its own folder not on `sys.path`. It talks to `127.0.0.1` only, and writes only in the temporary folders it
makes.

## A new release

Copy both files from the new tag unchanged, check them against its `vectors/SHA256SUMS`, put the tag, its commit and
both SHA-256 here, and run the test. The pull request's diff shows what changed. Nothing downloads them in CI.

## What the checker is given

- One profile, slot `1` (a fresh install's first profile), with `$LIFE_DASHBOARD_SECRET` as its secret, sealed into
  `keys/receiver-secrets.json` in the document `server/watch_keys.publish` writes. `"legacy": false`, and `SECRET_FILE`
  names a file that is never made, so there's no install-wide secret from before #46. An empty secret is no secret:
  every upload is refused, as on an install where none was made. Unset, the harness doesn't start.
- Cycle tracking on for that profile (`"cycle": ["1"]`). With it off, cycle records are taken out of every upload before
  it's archived (`server/cycle.py` `keep`), a deliberate "not kept"; with it on, the checker sees the path where they're
  kept. Sexual activity is never kept either way.
- A throwaway key file, `keys/data_key`, made in the checker's folder for the case, and kept if the receiver is started
  again on it.
- The receiver's settings as an install has them by default (no `receiver-settings.json`): its time zone is UTC unless
  the upload gives one.
- The uploads are posted to `/ingest`, the receiver's one upload path (the checker's URL argument).
- The receiver runs as Docker runs it: `receiver_harness.py` sets its environment and runs `watch/receiver.py`'s own
  `__main__` (`runpy`), so the per-profile secrets, signature checks, pacing, throttle, archive and worker are all on
  the tested path.

## What the receiver stores, as the checker reads it

`--dump` opens slot `1` with the receiver's own `Store` and `catch_up()`: its sealed snapshot, then every upload archived
since, folded in by the same `ingest`, as the receiver reads them when it starts. Uploads already in the snapshot are
skipped by their digest, so nothing counts twice, and the dump doesn't depend on the receiver having written its
snapshot yet. It writes nothing. Its JSON is the protocol's state, by the payload's own field names. Every type the
receiver keeps is printed, `{}` when it holds none of it, since the checker compares the types and fields printed and
nothing else ("A receiver that keeps less" in the protocol's `vectors/README.md`):

| Table | State |
|---|---|
| `samples` (a type in `SAMPLE_TYPES`) | `records[type][uuid] = {"uuid", "time", <its value field>, <blood pressure's diastolic>, "source"}` |
| `sleep` | `records["sleep"][uuid] = {"uuid", "session_end_time", "duration_seconds", "stages": [{"stage", "duration_seconds"}], "source"}` |
| `exercise` (not Health Auto Export's) | `records["exercise"][uuid] = {"uuid", "start_time", "end_time", "type", "name", "title", "duration_seconds", "source"}` |
| `glucose` (Life Dashboard's) | `records["blood_glucose"][uuid] = {"uuid", "time", "milligrams_per_deciliter", "source"}` |
| `cycle` (Life Dashboard's) | `records[<its payload key>][uuid] = {"uuid", "source"}` |
| `totals` (a row per day and sender, #1944) | `days["daily_totals"][date] = {"date", "steps", "distance_meters", "active_calories", "total_calories"}`, each total the one the summary takes (`Store.day_totals`: the Android app's, else the iPhone's, else another sender's) |
| `buckets` | `buckets[type][bucket_start] = {"bucket_start", "bucket_end", "sample_count", "avg", "min", "max", "total"}` |

- Times are written `YYYY-MM-DDTHH:MM:SSZ`, from the Unix second the receiver keeps.
- A field the receiver holds as NULL or `""` is left out.
- `hrv` is how the receiver reads each heart rate variability record and bucket (R28): by its `method`, `rmssd` or
  `sdnn`; without one, `sdnn` when an iPhone sent it (`"source": "healthkit_ios"`), `rmssd` when Health Connect did
  (`health_connect`, or no `source`), and `unknown` when another sender did (any other `source`). A record keeps it in
  `samples.method` (rows from before #1701 have none, and are read by `app`: which phone sent them). Buckets of SDNN and
  of an unknown method are kept apart, as `heart_rate_variability_sdnn` and `heart_rate_variability_unknown`, and listed
  under the protocol's type, `heart_rate_variability`. The summary draws RMSSD on `hrv` and SDNN on its own line;
  an unknown method on none.
- A record sent without a `uuid` is kept by its time, under a key of the receiver's own (`<type>@<time>`); the
  protocol's state holds only records with a `uuid`, so it isn't listed.
- Health Auto Export's tables (`hae_*`, `ecg`, `hae_doses`, and its workouts in `exercise`) aren't listed: they aren't
  the protocol's.

## What the receiver doesn't keep, and why

The receiver keeps what Sanguity's pages read, in its own form; every upload is kept whole too, sealed, in the
profile's `raw/`, its source of truth. So these are in the archived upload only. The protocol lets a receiver leave out
record types and fields it has no use for (R4, clarified in 1.4.0), and the checker compares only the types and fields
the dump prints; so none of these is printed, and none is made up. (Release 1.3.0's checker compared `records`, `days`
and `buckets` whole, so it counted each of these as a difference.)

- Each reading's time as sent: kept as its instant to the second, so fractions of a second and the offset aren't kept.
- Sleep: each stage's `start_time` and `end_time`, and on an iPhone its `uuid` and `source`. The `sleep` table keeps the
  session's end and length and each stage's name and length: all the summary uses.
- Exercise: `kcal` and `meters`.
- Heart rate variability: `method` as sent. It is kept as how the record or bucket is read, which the dump prints as
  `hrv`, not as the record's field; one that isn't `rmssd` or `sdnn` is read as if there were none.
- A blood pressure's pulse is kept, but read from any of four names (`pulse_of`), so it isn't listed under one.
- Blood glucose: kept in mg/dL (`server/glucose.py` `to_mgdl`), so `millimoles_per_liter` isn't kept as sent;
  `specimen_source` is kept as `cgm` or `meter`; glucose buckets aren't kept (a CGM's day is made from single readings).
- Cycle records: their local day and a word, not their time and code. `sexual_activity` is never kept, and
  `basal_body_temperature` isn't folded in.
- Buckets: `complete` (it decides how a bucket is merged, then isn't kept) and `sources`.
- `daily_totals`: only `steps`, `distance_meters`, `active_calories` and `total_calories`; `floors_climbed`,
  `time_in_daylight_minutes` and the rest aren't kept.
- Steps, distance and calories as single records: kept as buckets and daily totals only.
- The record types the receiver doesn't read (`nutrition`, `time_in_daylight`, `walking_steadiness`,
  `sleeping_wrist_temperature`, `breathing_disturbances` and the others), and the days of `activity_rings` and
  `screen_time`.
- Uploads with `"test": true`, and Screen Time payloads (`"source": "screen_time"`, the Android app's; not health data,
  and Sanguity keeps no screen time): archived, answered `ok`, not folded in. An upload from another sender, with any
  other `source`, is folded in as the Android app's is (R4; the owner, 2026-12-18); only `healthkit_ios` gets the
  iPhone's rules.
- Heart rate variability buckets of two methods starting at the same second (from two senders) show as one: SDNN's or
  the unknown method's, listed last.
