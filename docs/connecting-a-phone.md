# Connecting a phone (watch and scale data)

Each profile has its own receiver secret, so each person's phone uploads to their own profile. Under **Sources →
Phone and watch**, a profile's owners and editors see the upload address to give the phone app (each
`PUBLIC_ORIGINS` host on `RECEIVER_PORT`, else the host the page was opened at, behind a reverse proxy the one it says
it served; or the upload address under Settings → Install → General → Phone receiver, `WATCH_UPLOAD_URL`, if the
receiver is behind your own HTTPS proxy: name that proxy there too, under Receiver's trusted proxies, so the receiver
counts bad uploads by the address the proxy names and a stranger's hold up only the stranger) and
**Make a secret**, and when the phone last sent something (the receiver notes when each upload came beside the
summary, `received.json`, so a summary written again without one, after a restore say, doesn't move it). The secret is shown once, to copy into the app; **Make a new secret** replaces it (the old one
stops working). A secret goes when the person who made it can no longer change the profile (removed, made a viewer, or
their account disabled), so their phone stops uploading; Sharing's Remove says so first, and someone who can change the
profile makes a new one. An install from before kept working: `auth/watch_secret` stays the first profile's secret until that
profile makes one here. The app hands the secrets to the receiver, encrypted, in `WATCH_DIR/keys/`. If the receiver
can't read that file (damaged, or sealed with a key it doesn't have), it keeps the secrets it read last, or with none
read yet refuses every upload, `auth/watch_secret`'s too, and says so in its log until it can.

**"The receiver got an upload, but this app can't see it."** The receiver notes in `WATCH_DIR/keys/` when it last
wrote each profile's summary (`receiver-status.json`: only the profile's number and a time). When it wrote one more
recently than the summary the app reads, or the app has none, **Phone and watch** says so, with when, in place of
*Waiting for the first upload* or an old time: the app and the receiver use different watch folders, so the phone's
uploads are taken but never shown. Give both the same `WATCH_DIR`: with compose, the app's watch volumes
(`WATCH_DIR/public`, `WATCH_DIR/keys`, and `WATCH_DIR` itself) and the receiver's (`WATCH_DIR`) must come from the one
folder; on TrueNAS, Unraid or CasaOS, the same Watch Data folder. Then restart them.

**What the receiver keeps, and how long.** A profile's phone data (its database, every upload, its summary and ECG
samples) stays in `WATCH_DIR` while the profile is there, and goes when the profile is deleted. Phone data no profile
reads and no secret uploads to (left behind by a profile deleted with an older version) is deleted a week after the
receiver first finds it so (`SLOT_GRACE_DAYS` on the receiver, 7); what a restore replaced, 30 days after the restore
(`RESTORE_KEEP_DAYS`, on the receiver and on the app for its own, see [Backup and restore](../README.md#backup-and-restore)). Backups keep what they hold until they're deleted.

One phone app, Life Dashboard, uploads to that address from either phone; give it the upload address and the secret,
and it signs each upload with the secret. Right after a secret is made, the **Phone and watch** section also shows a
pairing code to scan with Life Dashboard's own QR scanner, which takes both.
The section's live check asks the server for a new upload every 5 seconds while its setup steps are open (and while it
waits for the first upload with a secret), every 30 seconds with them closed, and only while the section is in view
and the tab is visible.

- **Android:** Life Dashboard, on [Google Play](https://play.google.com/store/apps/details?id=com.owen282000.lifedashboard)
  as **Health Data for Home Assistant** (a one-time fee) or free from
  [F-Droid](https://f-droid.org/packages/com.owen282000.lifedashboard/) (Home Assistant isn't needed), reads
  Health Connect.
- **iPhone:** Life Dashboard for iPhone, listed on the [App Store](https://apps.apple.com/app/id6824075761) as
  **Health Data for Home Assistant** (US$5.99 once; Home Assistant isn't needed: add a webhook destination), reads
  Apple Health. An iPhone sends to a plain `http://` address only on the home network (an IP address or a `.local`
  name); anywhere else the address needs `https://`.
- **iPhone, optional: Health Auto Export**, for what Life Dashboard doesn't send: a watch's ECG recordings, irregular
  rhythm notifications and Apple Health's Medications doses (its REST API automations need the app's Premium
  subscription or trial). Add a REST API automation for each, with the upload address as its URL and a header
  `Authorization` with the value `Bearer <the secret>`, synced daily since the last sync (an ECG recording is about
  1 MB as the app sends it). Health Auto Export setups from before, with Health Metrics and Workouts, keep working;
  where both apps send a day's reading, Life Dashboard's is used.

The steps are on the **Phone and watch** section too. Repeated and overlapping uploads count once, and the days are made the same way as
  for an uploaded Apple Health export, so both phones give the same Body and activity tab.

The receiver is checked on every change against the
[Life Dashboard Protocol](https://github.com/owen282000/life-dashboard-protocol)'s own checker, release 1.4.0
(tests/protocol/README.md says what it checks).

Garmin Connect, Fitbit, Withings and most other watches and scales reach Sanguity this way, with no integration of
their own: turn on their app's sync to Health Connect (Android) or Apple Health (iPhone), and the phone app above
passes the readings on.

Blood glucose (#181) comes the same way, from a meter or a continuous glucose monitor (CGM: Dexcom, Libre and others
write to Health Connect and Apple Health). Body and activity shows a meter's readings as they are and a CGM's days
summarised: the average, the lowest and highest reading, the hours with readings (a gap in a sensor's readings shows
as fewer), and the share of readings below 54, below 70, 70–180 and above 180 mg/dL, the standard published ranges
(not advice), in mg/dL or mmol/L as chosen under **Settings → You → Display → Units**. A reading is a CGM's when it says so (Health
Connect's specimen, interstitial fluid) or when its source sends readings minutes apart (`server/glucose.py`). The
receiver keeps every reading, encrypted, so a reading sent twice counts once: a CGM adds about 10 MB a year to its
`watch.db` and 3 MB to `raw/` in `WATCH_DIR` (both in the app's backups, see [Backup and restore](../README.md#backup-and-restore)),
and only the days reach the page. An uploaded Apple Health `export.xml` brings its glucose in too (#223), read by the
same rules, so a reading both brought counts once.

Menstrual cycle tracking (#183) is off for every profile until one of its owners turns it on under **Sources → Phone
and watch → Cycle tracking**: periods, flow, ovulation tests, cervical mucus and spotting from either phone app. Off,
the receiver takes them out of each upload before keeping anything, so they're never stored, not even in `raw/`;
sexual activity is never kept, on or off. On, owners and editors (not viewers) see them as a Timeline lane and, when
ticked, under the Labs charts; they're never in a share link, and in an export or the visit summary only when ticked
each time. **Delete all cycle data** (or turning it off) deletes the receiver's copy and every archived upload's; the
card says what it can't reach (backups made before, files already downloaded, the phone). An uploaded Apple Health
export's cycle records (#223) are read only while it's on, kept as that import's own (undoing the import removes
them) and deleted with the rest; the uploaded file itself is written again without them then (#555), and one uploaded
while it's off is kept without them, sexual activity never (one an older version kept is written so at the first
start after updating). Nothing predicts periods or fertile days.
ECG recordings and irregular rhythm notifications (#182) from an Apple Watch come through Health Auto Export, or in
an uploaded Apple Health export (its `electrocardiograms/` folder and `export.xml`); Health Connect has no ECG type,
so Android watches' ECGs don't reach it. Each is an event on the Timeline ("ECG & rhythm"), and the same recording
sent both ways is one. Its drawer shows what the watch said, word for word: the classification ("Sinus Rhythm",
"Atrial Fibrillation", "Inconclusive"...), the average heart rate (only Health Auto Export sends it), symptoms, the
device, lead and software version; Sanguity doesn't read or judge the trace. The trace is drawn small with a time and
mV scale, its 15,360 samples (30 seconds at 512 Hz) loaded only when the drawer opens and downloadable as CSV. The
samples are kept apart from the summary, one sealed file per recording: about 50 KB each, beside the receiver's
`daily.json` in `WATCH_DIR` (`ecg/`) or in the profile's folder for an import. ECGs are in a share link or the visit
summary only when ticked there (#225): the date and what the watch said, never the trace; Export everything carries
each recording's samples as `watch/ecg/<key>.json`. The name and birth date at the top of each of Apple's ECG files are read past and never kept.
Heart rate zones on workouts (#197) are the commonly published five (50–60%, 60–70%, 70–80%, 80–90% and 90% and
above of a maximum heart rate), from a maximum measured and typed in **About this person** (on the profile's page), or
else estimated by the common formula, 220 minus the age on the workout's day; without a birth date or a maximum
there are none. Health Auto Export sends each workout's heart rate minute by minute, and Health Connect keeps the
watch's heart rate samples during it, so both give the time in each zone; an uploaded Apple Health export gives only
each workout's average and highest. The receiver keeps a workout's readings as seconds at each heart rate, so a birth
date or maximum entered later applies to every workout; the page gets the minutes in each zone, never the readings.
A convention, labelled so, not advice.
Medication doses (#235) logged in Apple Health's Medications (iOS 26 and later) come through Health Auto Export's
medications automation: the receiver keeps those marked Taken or Skipped, once each, and drops one later marked
otherwise (Not Logged, Snoozed...); they join the doses typed in on the medication's log, said to be from Apple Health,
and can't be changed in Sanguity. Health Connect has no dose events, so from Android doses are typed in only.
