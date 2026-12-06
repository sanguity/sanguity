# iPhone: Life Dashboard first Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The receiver takes Life Dashboard for iPhone's uploads as it takes Android's, and the setup screens lead
with it on iPhone, Health Auto Export kept as an optional extra for ECG and medication doses.

**Architecture:** Life Dashboard's iPhone payload is the Android one with `"source": "healthkit_ios"`. The receiver's
Health Connect path accepts it, stores which phone store each sample came from (a new `app` column), keeps an
iPhone's HRV on the SDNN line, and labels its readings "Apple Health". The Sources page's iPhone steps become
Android's, with Health Auto Export folded under an "Also want ECG recordings or medication doses?" section.

**Tech Stack:** Python 3.12 stdlib (watch/receiver.py, SQLite), plain JS pages built with `el()` (www/js).

**Spec:** `docs/superpowers/specs/2026-12-06-iphone-life-dashboard-design.md`

## Global Constraints

- App Store name: **Health Data for Home Assistant**; price: US$5.99 once; app link
  `https://apps.apple.com/app/id6824075761`.
- iPhone rule to say: plain `http://` works only to a home network address (an IP address, a `.local` name or a name
  without a dot); use `https://` otherwise.
- `source` values: `health_connect` (Android), `healthkit_ios` (iPhone). A payload without `source` stays Android.
- Labels: Android readings "Health Connect", iPhone readings (either app) "Apple Health" (`APP` values unchanged).
- Fictional data only in tests. No medical advice in any words. Pages build with `el()`/`textContent`.
- Every test file runs on its own as a script: `python3 tests/<file>.py`.

## Review Focus

1. A raw archive re-read (`--reprocess`) gives the same summary as live ingest for iPhone uploads, HRV split included.
2. An iPhone and Health Auto Export both sending a day's heart rate: Life Dashboard's value used, nothing summed twice.
3. An iPhone test ping (`"test": true`, `source: healthkit_ios`) is acknowledged and stored nowhere, as Android's.
4. A profile whose phone changes from Android to iPhone: older days keep RMSSD on `hrv`, newer days SDNN on `hrv_sdnn`,
   neither line relabelled wrongly.
5. iPhone-only keys (`activity_rings`, `walking_speed`, ...) in an upload are ignored without error, and `sexual_activity`
   is taken out before archiving as it is for Android.

---

### Task 1: Receiver takes Life Dashboard iPhone uploads

**Files:**
- Modify: `watch/receiver.py` (ingest source check ~449, glucose re-read ~682, samples schema ~390 and migration ~814,
  `_readings` ~843, `summary` HRV ~955-1020, module docstring)
- Create: `tests/test_receiver_ios.py`; add it to `.github/workflows/check.yml` beside the other receiver tests

**Interfaces:**
- Produces: `IOS = "healthkit_ios"`; `LD_SOURCES = ("health_connect", IOS, None)` in receiver.py, used by every check
  that today compares to `("health_connect", None)`. `samples` gains `app TEXT` (NULL means `health_connect`).
  An iPhone's HRV samples are stored with type `heart_rate_variability_sdnn` and summarised into `hrv_sdnn`.

- [ ] **Step 1: Write the failing tests** in `tests/test_receiver_ios.py` (set-up as `tests/test_receiver_vitals.py`:
  key file, `rx` loaded from watch/receiver.py, `Base` with a fresh `rx.Store()`). Helper `ios(**keys)` builds
  `{"source": "healthkit_ios", "timezone": "America/Chicago", "sequence": n, "timestamp": ..., **keys}`.
  - `test_iphone_upload_is_taken`: steps (bucketed), heart_rate, weight, sleep with stages, exercise → `ingest` returns
    neither `"skipped"` nor `"duplicate"`, and the summary's `hr_avg`, `weight`, `sleep_h`, `steps` and `exercise` equal
    the same records sent with `"source": "health_connect"` to another store.
  - `test_iphone_hrv_is_sdnn`: `heart_rate_variability` 42 ms → summary has `hrv_sdnn` {day: 42} and no `hrv`; its name
    is "HRV (SDNN)".
  - `test_android_then_iphone_hrv`: an Android upload's HRV on day 1 and an iPhone's on day 2 → `hrv` {day1}, `hrv_sdnn`
    {day2}, `hrv` named "HRV (RMSSD)".
  - `test_iphone_readings_say_apple_health`: blood pressure from an iPhone → `bp_readings` rows' app is "Apple Health".
  - `test_iphone_and_hae_same_day_counts_once`: the same day's heart rate from iPhone Life Dashboard (avg 70) and Health
    Auto Export (avg 90) → `hr_avg` for that day is 70.
  - `test_iphone_test_ping_is_skipped`: `{"source": "healthkit_ios", "test": true}` → `"skipped"`.
  - `test_iphone_only_keys_ignored`: an upload with `activity_rings` and `walking_speed` besides steps → no error, steps kept.
  - `test_reprocess_gives_the_same`: write the iPhone uploads through `rx.archive`'s path as `test_receiver_vitals.py`'s
    reprocess test does, `--reprocess` equivalent, summary equal to live.

- [ ] **Step 2: Run** `python3 tests/test_receiver_ios.py` — expected: FAIL (uploads `"skipped"`).

- [ ] **Step 3: Implement.** `LD_SOURCES` at both source checks. In `ingest`, `app = IOS if p.get("source") == IOS else None`;
  `samples` INSERT carries `app`; for `heart_rate_variability` from IOS, the type stored is
  `heart_rate_variability_sdnn`. Migration: `ALTER TABLE samples ADD COLUMN app TEXT` when missing (as v3 at ~814).
  `summary`: add `("heart_rate_variability_sdnn", "hrv_sdnn", None, None)` to the measured series; the HAE merge keeps
  `setdefault` so Life Dashboard's day wins; `hrv` keeps its RMSSD label whenever `hrv` came from Health Connect.
  `_readings`: app from the row (`"health_auto_export"` label for IOS rows, since `APP` maps it to "Apple Health").
  Cycle and glucose: pass the app through where they label (`cycle.from_health_connect`, `glucose.from_health_connect`)
  only if their label reads "Health Connect" for an iPhone; otherwise leave them.

- [ ] **Step 4: Run** `python3 tests/test_receiver_ios.py`, `tests/test_receiver_vitals.py`, `tests/test_receiver_hae.py`,
  `tests/test_receiver_activity.py`, `tests/test_glucose.py`, `tests/test_cycle.py`, `tests/test_ecg.py` — all OK.

- [ ] **Step 5: Commit** "Receiver: Life Dashboard uploads from an iPhone, HRV on the SDNN line".

### Task 2: Setup screens and words lead with Life Dashboard on iPhone

**Files:**
- Modify: `www/js/sources-watch.js` (`STEPS.iphone`, card hint and about text ~220), `www/guide.html:86`,
  `README.md` (73-74, 392-393, 422-427, 462-481, 1175), `docs/importers.md` where it names the iPhone app,
  `CHANGELOG.md` (Unreleased → Changed), `tests/browser_check.py` (~28966-29050)

**Interfaces:**
- Consumes: Task 1 (an iPhone's signed upload is taken; nothing in the page depends on its names).

- [ ] **Step 1: Update the browser check first** (~28974): iPhone steps are
  `["Get Life Dashboard", "The secret", "Give it the address and the secret", "Send a test upload"]`; the iPhone's store
  link (`#watchStore`) is the App Store link above, text "App Store"; the steps say "Health Data for Home Assistant",
  "US$5.99" and "home network"; a closed `details#watchHae` with summary "Also want ECG recordings or medication doses?"
  holds the Health Auto Export steps (the existing checks at ~29024-29050 move inside it: open it first); the card's
  hint reads "Life Dashboard sends watch, sleep and scale readings here, from an iPhone or an Android phone."

- [ ] **Step 2: Run** `python3 tests/browser_check.py --part pages-3` in a detached worktree at the commit — expected:
  the watch card checks FAIL.

- [ ] **Step 3: Implement.** `STEPS.iphone` builds Android's four steps with the App Store name, price, link and the
  `http://` rule; then `details#watchHae` with Health Auto Export's steps reduced to ECG, heart rate notifications and
  medications automations (address, the Bearer header). Guide's phone step: "Life Dashboard, on iPhone or Android."
  README/docs/CHANGELOG: Life Dashboard for both phones; Health Auto Export for ECG and medication doses; existing
  Health Auto Export setups keep working.

- [ ] **Step 4: Run** `tests/browser_check.py --part pages-3` and `--part pages-6` (detached worktree) — 0 failed;
  `python3 tests/test_doc_places.py` OK.

- [ ] **Step 5: Commit** "iPhone: Life Dashboard for iPhone in place of Health Auto Export, which stays for ECG and doses".
