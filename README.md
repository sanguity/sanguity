<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/sanguity-wordmark-dark.svg">
    <img src="docs/logo/sanguity-wordmark.svg" alt="Sanguity" width="300">
  </picture>
</h1>

**Your medical records, insurance claims and wearable data on one private timeline, on your own server.**

## What beta means

- Public beta. A few people now use and test it day to day.
- The newest features (Documents and its rules, off-site copies, the sharing port, one-click updates, appeals and
  disputes, reading lab results from a scan) have had the least use.
- Check your emergency card against your records before relying on it.
- Keep your original exports: Sanguity shouldn't be your only copy.
- The sample anonymiser (`tools/anonymise.py`) is a first pass, not a guarantee: read its copy through before you
  post it anywhere.
- Take a backup before upgrading; things may change between versions.
- Found a problem? Report it on [GitHub Issues](https://github.com/sanguity/sanguity/issues), and attach a diagnostic
  report from **Settings → You → Report a problem**: it says how your server and browser are set up, never what your
  records say. A security problem, as [SECURITY.md](SECURITY.md) says.

Sanguity brings together what your patient portals, insurers, phone and watch know about you: lab trends, visits,
hospital stays, medications, documents and what your care actually cost. Upload the exports you can download, type
records in, and let your phone send its readings. It runs on hardware you control, encrypts what it keeps, and talks
to no one you haven't connected.

![Overview: a headline sentence with the latest lab draw's finding and the next appointment, a featured lab trend against its reference range with the milestones over it, and beside it today's medication doses and what's up next](docs/screenshots/overview.png)

> **Not medical advice.** Sanguity shows what your records say. It does not diagnose, interpret results or
> recommend treatment. Highlighted values are flagged against the reference ranges in your own lab reports
> (or, for a result whose report gives none, a range you set yourself, labelled "range from settings"); your care
> team interprets them in context.

All screenshots use the built-in **fictional demo data** (`python3 tools/screenshots.py` takes them again). No real
person's records appear in this repository.

## What you get

| Tab | What it shows |
|---|---|
| Overview | A headline sentence with what the latest lab draw found and the next appointment; a featured trend of one key lab with the milestones over it; key labs as a ledger, each latest value with its place in its reference range, its last 6 months and its change; the watch's, the scale's and home readings as tiles with trend lines, and a year of steps as a calendar; today's medication doses and what's up next; active problems, allergies, immunizations, family history, what's recent and costs since a milestone; what's new since you last looked: what others' imports brought and the results their report flags, until you say Done |
| Body and activity | Watch, sleep and smart-scale data: weight and body composition, sleep stages, steps and workouts (with heart rate zones from the age or a measured maximum), heart rate and HRV; blood pressure, body temperature, blood oxygen and respiratory rate taken at home beside the readings taken at visits; cardio fitness (VO2 max) as the watch estimates it; blood glucose from a meter or a continuous glucose monitor (CGM), with time in the standard ranges; BMI over time; a child's growth charts (WHO and CDC percentiles) |
| Timeline | Every visit, stay, lab draw, report, immunization, message, document and claim on one zoomable timeline, with a searchable list; each medication as spans from its start through dose changes to its stop, with pharmacy fills marked |
| Documents | Every document in the records (letters, scans, reports), by kind, year and source, found by a word in its title or in the text read from a scan; each opens beside the list and downloads named by its date and title; add your own (Add → Document): several files at once, or photos of a paper letter as one PDF, and a file that's already here is refused; and keep them in order: a Kind, who they're from, tags, a note and where the paper is kept; new ones wait in an Inbox until filed; and link them to the visits, bills and other records they're about; the page says while a new document is still being read and then shows what was found; the text read from a document is used only to find it and, for one you added, to suggest its date, who it's from and a title (used only when you choose Use these); and Document rules (linked from the Documents page) that add tags and set a Kind and who it's from by the words in a document's text or file name (a rule never marks a document filed: one waiting in the Inbox stays there); and saved views of your own (Save this view…), seen only by you, up to three of them pinned to the Overview as a card of their five newest documents |
| Words in your records | Every built-in explanation on one page to search: the words beside results, panels, labs (this profile's, or every one with Show all labs), units, U.S. health insurance's words in Costs, and the Timeline's record kinds; each about the word in general, never about a result in the records |
| Medications | Every medication in the records and those you add yourself, current and past, with its doses, dose changes and pharmacy fills; Stopped taking (a day and, if you like, why) moves one to Past with its history and ends its schedule, and Started again takes it up again; a schedule for each (times and amounts on the days you choose, or as needed), Today's doses to log, a log of the doses taken, taken late or skipped, and Supply, which counts fills, schedules and logged doses to estimate when each current medication's supply ends (not a prescription or refills remaining) |
| Labs | Lab results against reference ranges: first each lab's latest result (Latest, where Labs opens till you pick another view; its Show picks Everything, with results new since you last looked tagged New, only what's new since you last looked, or the latest draw day with a link to that day's results, kept for your account); as charts over time (each with a table of its values), with procedures, imaging and your milestones marked, and saved views of the labs you chart together; or as a heatmap of every draw, one row per lab; a name filter beside the list of labs narrows either; built-in explanations cover labs, panels, units and the marks and words beside a result (a "?" beside a lab opens what the test measures, why it's done and its unit in words, with a "Read more" link to MedlinePlus where there is one, or links straight to MedlinePlus) — they explain terms in general, never anyone's individual results, and never contact outside services |
| Costs | A summary of one plan or calendar year (your share of claims, what you paid for care, premiums on a line of their own, what's not yet paid, the deductible and out-of-pocket max, HSA and FSA totals); insurance claims by month or year, type of care and provider; payments and bills, matched to claims and counted once, with a tax-year report; your own records of appealing a claim or disputing a provider's bill, each date only from the rule you picked or the days you gave, never advice. Payments are typed in or uploaded: a spreadsheet (an Actual Budget export reads as one), a Firefly III export, or an OFX, QFX or QIF file, keeping only what you choose as care. Sanguity doesn't connect to banks, cards or HSA accounts |
| Household | One screen for caregivers, for an account that looks after two or more profiles: for each profile it can see, today's doses to log and the next appointments and follow-ups, what's new there since you last looked, and how many things are waiting for you; an optional start page |

![Labs: blood counts dipping through treatment cycles, with milestone markers](docs/screenshots/trends.png)

One period, in the bar above the records, holds on every tab with time: All, the last 5 years down to 30 days, since
a milestone, a calendar year (under **More…**), or dates of your own (**More… → Custom dates…**). Under it on Labs, Body
and activity and the Timeline, an overview strip shows every year's records with the period as a window to drag,
stretch or step with the keyboard, and **Reset** goes back to the period chosen before; the charts move with it, and can
themselves be dragged, scrolled or pinched. Every chart can be shown as a table instead (Chart | Table
beside it; the Timeline's list is its table), the Labs and Body and activity charts can be stepped through with the
arrow keys, and an out-of-range result is marked ▲ or ▼ as well as coloured. **Milestones** (diagnosis, surgery, treatment start…), added
on the profile's page, appear on every chart and as "since" periods.

| Body and activity | Timeline | Costs |
|---|---|---|
| ![Body and activity tab](docs/screenshots/health.png) | ![Timeline tab](docs/screenshots/timeline.png) | ![Costs tab](docs/screenshots/costs.png) |

**Getting records in**

- **Upload** a portal's or app's export under **Sources** (a zip, a folder or single files): Epic MyChart,
  C-CDA, FHIR (Apple Health, Blue Button, portals), lab spreadsheets and Quest or Labcorp PDFs (experimental), insurers' claims, and
  more ([sources below](#supported-sources-today)). Each import is previewed before it's saved, can be undone from
  the import history, and records the same result from two sources once.
- **Type records in** by hand, paste a SMART Health Link (experimental), and **correct** anything an import got wrong; corrections
  survive re-imports.
- **Phones:** watch and smart-scale data through the Life Dashboard app, from Android (Health Connect) or iPhone (Apple
  Health; Health Auto Export too for ECGs and medication doses), which covers Garmin, Fitbit, Withings and most others
  ([Connecting a phone](#connecting-a-phone-watch-and-scale-data)).

**Making it yours**

- **The profile's page** and **Settings**: the Overview's key labs and home readings, the tabs shown and their order, saved Labs views, lab
  and source nicknames (rename anything with the pencil where it's shown; a lab you haven't renamed shows by Sanguity's
  plainer name for it where it has one, like "Neutrophils (absolute)" or "Glucose", and its pencil offers that name or
  the one in the records; one its list doesn't know is tidied, "Hepatitis C antibody" for "HEPATITIS C ANTIBODY"),
  milestones, visits counted as workouts, your own reference ranges for results without one, and, per person, units
  (exact conversions only), time zone, date format and a light or dark theme.
- A **journal** of symptoms, side effects and notes, on the timeline and the charts, listed on the Timeline tab:
  your own symptom groups logged in one go, where on the body (a front and back outline, or a list), photos with
  their location data taken out, a day's mood and energy in a lane of their own, and a body map of where symptoms
  have been.
- A **medication log** (#235): doses taken, taken late or skipped, logged from a medication's details, the
  Medications tab's Today or the Overview's "Today's medication doses", on the medication's span on the timeline and,
  when ticked, under the Labs charts. A medication's **schedule** (#162, #1095) lists each dose it gives on Today, and
  its weekly count is of the doses scheduled so far ("9 of 14 scheduled doses taken"); without one, of the doses
  logged. **Remind me** puts a schedule's times in your calendar app through a calendar feed. Apple Health's
  Medications doses come in through Health Auto Export. It records what you say happened, and never says a dose
  should be taken. **Supply** (#1667) sits beside Today on Medications and counts each current medication from its
  pharmacy fills (denied or replaced claims are left out, and a dispense and its claim within 3 days count as one),
  its schedule and the doses logged, plus any usual supply or hand count you enter. Where days' supply and quantity
  disagree it shows the earlier end (a hand count on or after the latest fill wins), and names what the count came
  from. It is a count from the records, never a prescription, refills remaining, pharmacy status or advice on doses.

**Finding your way.** The same bar on every page: a sidebar down the left on a wide screen (1100 px and wider), a rail of
its icons from 701 to 1099 px, and on a phone a row across the top with the tabs at the screen's foot. It holds the **profile menu** (the profile shown, by name and
your role; its own page, "<name>'s profile"; its Sources; switch profile; New profile), your records' tabs (on a phone, those that don't fit
under **More**, which ends with Edit tabs…), **Add** (today: log a dose, a journal entry, a home reading; records: upload
files, type records in, paste a Health Link) and your menu (**Settings**, getting started,
light or dark, log out). The sidebar and rail also have **Search**, and under **Manage** the profile's Sources, its page
and Settings, which a phone's **More** lists after its tabs. The tab shown and its view are in the address (`#timeline`, `#labs`, `#labs-heatmap`, `#costs-paid`...), so Back moves between tabs and views and a
copied link opens the same one. **Settings** is one page with a sidebar in two parts, one group shown at a time, with
**Find in Settings** to search them all (finding nothing, it offers to search everywhere):
- **You:** sign-in and security (password, two-factor sign-in, passkeys, where you're signed in), this device
  (install as an app, offline records) and display. Your menu's Settings opens here;
- **Install**, for admins only: General (the server's own settings), accounts, the install's activity, backups,
  outside connections,
  with the admins' notices over them.

The old Account and Admin pages' addresses (`account.html`, `admin.html` and their `#sections`) open their part of
Settings. The profile's page and Sources have the same sidebar, each with a search of its own.
**The profile's page** ("<name>'s profile", first in the profile menu) has everything about the profile shown, in three
parts: **About** (About this person: birth date, sex for reference ranges, height, and its targets; insurance cards;
the emergency card; milestones; renaming or deleting it, for owners), **Dashboard and labs** (the dashboard, by tab,
and labs and ranges) and **Sharing** (below). Over the profile's settings it says they're this profile's, for
everyone it's shared with; someone who can only view it sees them as they are. Settings' This person and the
Sharing page's old addresses (`settings.html#about`, `#dashboard`...) open the same groups there.
**Sources** (in the profile menu) has everything about records coming in, in a sidebar the same way: an overview of every
way records reach the profile and when each last brought something; **Waiting for you**, what Sanguity can't settle on its own (imports to review, results in a unit Sanguity can't convert, possibly the same result, payment or visit, dates that can't be right (answered there: **Fix the date…** for lab results, **The date is right**, and **Your answers** to ask again)), for owners and editors; what stays connected (the phone and watch); one-off ways in (upload, add documents and scan pages, type in, paste a Health Link); and the import history.
Its **Sharing** part gathers everything about who sees the profile and how its records go out: its people and their
roles, share links, your calendar feed, the visit summary, Export everything and its activity; New profile is the
profile menu's.
Switching the **profile** in its menu switches it on every page.

**Sharing and taking it with you**

- **Several people, one install.** Each person who signs in has their own account, and each person whose health is
  tracked has a **profile**. One account can look after several profiles (a parent and a child), and a profile can
  be shared with several accounts (a caregiver), each as **owner**, **editor** or **viewer**.
- **Household**: one screen for caregivers, with today's doses, the next appointments and follow-ups, what's new
  since you last looked, and how many things are waiting for you (for owners and editors), for each profile the account can see. Doses can be logged and follow-ups marked done there (by owners and editors), you
  choose which profiles it lists, and it can optionally be your start page.
- **Share links**: a read-only, expiring link to chosen parts of a profile for a clinician or relative, revocable
  any time, every view logged ([Share links](#share-links)).
- A printable **visit summary** (PDF) to bring to an appointment: your allergies and conditions as the records list
  them, what's out of range since the last visit, trends with a chart each, current medications, upcoming
  appointments and your questions and notes for the visit.
- A **PDF of one day's lab results** from that day's drawer, with history charts for the labs you choose.
- **Calendar reminders**: upcoming appointments and expected lab draws in your own calendar app.
- **Install as a phone app** from the browser, with offline reading if you turn it on.

| Visit summary | Import | On a phone |
|---|---|---|
| ![Visit summary: the visit and what to include, beside the preview of results and trends since the last visit](docs/screenshots/summary.png) | ![Sources: upload a zip, a folder or files, with the phone and watch, type records in, Health Links and the import history beside it](docs/screenshots/import.png) | ![The Overview on a phone: the headline sentence, then today's medication doses, with the tab bar at the bottom](docs/screenshots/phone.png) |

![The profile's page, Dashboard: the Overview's key labs by panel, ordered by drag, keyboard or buttons](docs/screenshots/settings.png)

## Install (Docker)

You need [Docker](https://docs.docker.com/engine/install/) with [Docker Compose](https://docs.docker.com/compose/install/)
2.24 or later (`docker compose version` says which you have). TrueNAS, Unraid and CasaOS bring their own Docker: see
[`deploy/`](deploy/) for each.

There are two ways to run it, with the same folders and ports (`.env`; every other setting is changed in the app):

- **From a release** (`compose.release.yaml`): every service runs the published image,
  `ghcr.io/sanguity/sanguity`, built for x86-64, 64-bit ARM and 32-bit ARM. Nothing to build and no git
  checkout; you upgrade by choosing a newer version. For most installs.
- **From a git checkout** (`compose.yaml`): the image is built on your machine and the code is mounted from the
  checkout, so `git pull` updates it. `main` is the latest release; `dev` is the next one, unreleased. For following
  `dev` or trying a branch (see also
  [Testing a branch](#testing-a-branch-beside-your-real-install)).

They're two compose files rather than one with an image setting because a checkout install mounts `server/`,
`www/` and the other code from the checkout over whatever is in the image. Pointing it at a released image would
run that release's Python packages with the checkout's code. A released install has no checkout to mount
from, so `compose.release.yaml` mounts only your data folders. The TrueNAS, Unraid and CasaOS templates in
[`deploy/`](deploy/) run the same image.

From 0.4.0, each release's images have build attestations. To check that an image was built by this repository's release
workflow: `gh attestation verify oci://ghcr.io/sanguity/sanguity:X.Y.Z --owner sanguity` (#1598).

Every release is on the [releases page](https://github.com/sanguity/sanguity/releases).

**From a release**, in an empty folder:

```sh
curl -fsSL -o compose.yaml https://github.com/sanguity/sanguity/releases/latest/download/compose.release.yaml
curl -fsSL -o .env https://raw.githubusercontent.com/sanguity/sanguity/main/.env.example   # optional: ports, folders, time zone, your user id
docker compose up -d
docker compose logs app         # shows the one-time setup code
```

The downloaded file starts the version it came from; `SANGUITY_VERSION` in `.env` picks another. Your
`sources.json`, `settings.json` and `corrections.json` go in `./config` (`CONFIG_DIR`), and the encryption key is
kept in `./auth` (`AUTH_DIR`), apart from the data.

**From a git checkout:**

```sh
git clone https://github.com/sanguity/sanguity.git && cd sanguity
cp .env.example .env            # optional: ports (default 8730 web, 8731 phone uploads), folders, time zone, your user id
docker compose up -d --build
docker compose logs app         # shows the one-time setup code
```

**Platforms:** x86-64 and 64-bit ARM (a Raspberry Pi 3, 4 or 5 on 64-bit Raspberry Pi OS) install prebuilt
packages, so the first build takes a minute or two. 32-bit ARM (a Pi on a 32-bit OS) works too, and CI checks it
every week, but the first build compiles several packages, including `cryptography` with Rust, which can take an
hour or more on the Pi itself (a Pi with 1 GB of memory may need swap). Later builds reuse it until
`requirements.txt` changes. The released image is already built for all three.

Open `http://<this machine>:8730` and enter the setup code to create the first account, and whose records you'll
keep. It becomes the admin and owns the records already on the server. A fresh install starts empty: with no records
on the server yet, the **Getting started** guide opens next, at its first records:
it brings them in (an upload, or typed in) and, if you like, connects a phone; each step is ticked as it's done, every
one can be skipped, and the guide stays in your menu. To look around first, tick **Also add a demo profile** as you
create the account (or, any time, **Settings → Install → General → Demo profile**): a separate profile, **Demo
(fictional)**, with two years of made-up records, beside yours and never in it, named so in the profile menu and
under its records; **Remove demo** there (for its owner) deletes it and everything in it, and no other profile. Add accounts for
other people under **Settings → Install → Accounts and sign-in** (for admins), then share profiles with them under **Profile → Sharing → People**.

**Your records:** put each export in its own folder under `RECORDS_DIR` (default `./records`), copy
`sources.example.json` to `sources.json` and describe them, then `docker compose run --rm setup` (setup rebuilds the data each time it runs); the first profile picks up the rebuild automatically.
Dashboard preferences (key labs, lab nicknames, visits counted as workouts, milestones...) are changed on the
profile's page, per profile; a `settings.json` (on a checkout install next to `compose.yaml`, on a release
install in `./config`; see
`settings.example.json`) only gives a new profile linked to the build its first settings, and a rebuild never
changes settings made in the app (the log says when the file differs from them). Corrections to events are made in
the app (see [Correcting records](#correcting-records)). `corrections.json` is no longer needed: an older one's
`not_hospital_stays` and milestones are moved into the app once, at the first start of a version that has them,
and aren't read from the file after that (see `corrections.example.json`).

| Command | What it does |
|---|---|
| `docker compose run --rm setup` | Rebuild the data after adding or updating exports |
| `docker compose exec app python -m server.manage reset-password NAME` | One-time password for a locked-out account |
| `docker compose exec app python -m server.manage list` | Accounts, profiles and who has which role |
| `docker compose exec app python -m server.manage remove-user NAME --hand-to OTHER` | Delete an account for good (also under **Settings → Install → Accounts and sign-in**); profiles only it owned go to OTHER |
| `docker compose exec app python -m server.manage disable-2fa NAME` | Turn off two-factor sign-in for someone who lost their phone and recovery codes |
| `docker compose exec app python -m server.manage version` | The version this server runs, as your menu says it (a checkout: its last release, `-dev` and the commit where the server can read the checkout's CHANGELOG.md and `.git`, else "a checkout"; a compose checkout install's app container can't); read-only |
| `docker compose exec app python -m server.manage lab-names [--profile ID] [--names] [--json]` | Each lab name in the records with its units, LOINC codes, result count and the test Labs charts it as, then names that are likely one test, then the names not in Sanguity's list with the name Labs shows each by; names only (no values, dates or sources), read-only, safe while the app runs |
| `git pull && docker compose pull --ignore-buildable && docker compose build --pull && docker compose up -d` | Update a checkout install, and the images it runs on |

### Running a command on each kind of install

The commands here start with `docker compose exec app python -m server.manage`, which is for Docker Compose, in the
install's folder. On the others, put this in place of that, in a terminal on the server (with `sudo` if you aren't root):

| Install | Instead of `docker compose exec app python -m server.manage` |
|---|---|
| Docker Compose | `docker compose exec app python -m server.manage`, as it is |
| CasaOS | `docker exec -it sanguity-app python3 -m server.manage` |
| TrueNAS (System → Shell) | `docker exec -it NAME python3 -m server.manage`, NAME the app container's, usually `ix-sanguity-app-1` (`docker ps` lists them) |
| Unraid | `docker exec -it -u 99:100 Sanguity python3 -m server.manage` |
| The all-in-one container, run by itself | `docker exec -it NAME python3 -m server.manage`, with the name you gave the container |

So a locked-out admin on CasaOS runs `docker exec -it sanguity-app python3 -m server.manage reset-password NAME`.
**Restoring** a backup needs the app stopped, so it has steps of its own ([Backup and restore](#backup-and-restore)).

### The server's settings

Sanguity is configured the way Sonarr and Radarr are (#1158): **every server setting is changed in the app**, under
**Settings → Install**, and kept in the data folder (the database, and `server-settings.json` for those that need a
restart). That's the public addresses, the phone upload address, sign-in lengths and idle sign-out, the shortest
passwords and the other sign-in limits, the Secure sign-in cookie, how long the activity log keeps entries, the upload and Health Link limits, the password checks at once, the trusted proxies, the
URL base, built-in HTTPS, the sharing port, the log level, the outbound proxy, the phone receiver's time zone and days, and how long it
waits for other servers (each with its feature: a Health Link's server, the sign-in
provider, the notification server and text-recognition downloads). Each one's value
is the one saved in the app, else its default.

`.env` (and the templates' variables) holds only what the container itself needs: the user and group IDs (`PUID`,
`PGID`), the folders, the published ports (`WEB_PORT`, `RECEIVER_PORT`, for a release's built-in HTTPS
`HTTPS_PUBLISHED_PORT`, and for the sharing port `SHARING_PUBLISHED_PORT`), the containers' clock (`TZ`) and, for a release, the image's tag (`SANGUITY_VERSION`, which
picks the image; About shows the version the image itself carries).
For this release the Unraid template keeps its Public Origins and Secure Cookie fields, marked legacy: an
upgraded app carries them into the one-time import below; clear them afterwards. Settings → Install shows those as facts, with where they're set. `tests/test_env_audit.py`
lists every variable the server reads and why each that isn't a setting can't be one.

**Upgrading from a version that read them from `.env`:** on the first start of this version, each setting still set
in the environment is copied into the app once. Install activity says which, and Settings → Install → General says so
once. It reads the app's own environment, whatever put a value there: `.env` (the compose files hand it to the app as
it is), `docker run -e`, the TrueNAS app's fields or an Unraid variable. From then on a change to it there is ignored,
with a warning in the app's log naming it; take those lines out at your leisure.

**Opt-in: managed by the environment.** The sign-in provider's fields (`OIDC_ISSUER`, `OIDC_CLIENT_ID`,
`OIDC_CLIENT_SECRET`, `OIDC_SCOPES`, `OIDC_BUTTON`, `OIDC_ACR`, `OIDC_ONLY`) and the notification token
(`NOTIFY_TOKEN`) and the outbound proxy's password (`OUTBOUND_PROXY_PASSWORD`) may be kept in the environment on purpose, as an install that manages its identity provider as code
or rotates secrets in a secret manager would. While one is set it wins and the app shows its row locked, **Managed by
the environment**; each may instead be `NAME_FILE`, the path of a file holding it (a Docker secret), read at each use.
A sign-in file that can't be read never lets passwords back in: `OIDC_ONLY_FILE` (or an `OIDC_ONLY` value it doesn't
take, like a typo) keeps Sign in with OIDC only on, and `OIDC_ISSUER_FILE` or `OIDC_CLIENT_ID_FILE` keeps the value last
read from it (none read yet, signing in with the provider is off); an empty file is one that can't be read, and an
issuer or client ID it doesn't take is none, never the page's; the app's log says which variable.
Take it out and the app's own value is used again. See `.env.example`. The environment's client secret and proxy
password go only to the issuer or proxy (its scheme, host and port) they were first sent to, whatever their value later,
so an admin who points the app elsewhere doesn't receive them: after moving the provider or the proxy on purpose, run
`python -m server.manage secrets-rebind`, which clears both, and each goes to the one in force at its next use.

**A URL base, built-in HTTPS and an outbound proxy** (#1159; Settings → Install → General → Host, and Outside
connections for the proxy) are tried at the next start and kept once the server runs healthy with them. With a URL base (Sanguity at
`https://example.com/sanguity`), what your reverse proxy forwards depends on the install (#1178): to the released image
(`compose.release.yaml`, TrueNAS, Unraid, CasaOS), whose nginx serves under the base, forward the path as it is, or
with the base taken off (a proxy that does sends `X-Forwarded-For` or `X-Forwarded-Prefix`, and most do); to a
checkout install (`compose.yaml`, whose nginx is the repo's `nginx.conf` as it is), take the base off, or every page
is a 404; built-in HTTPS (below) serves under the base itself. Still, **one app per host name is recommended**: pages
of other apps on the same host share Sanguity's origin, so a host name of its own (`health.example.com`) keeps them apart. Its cookies are named for the
base, so changing it signs everyone out. Built-in HTTPS is the app's own port 8443: publish it (a field in the TrueNAS
template, a port to add on Unraid ([how](deploy/unraid/README.md)), a few lines in `compose.override.yaml` on a release install ([how](#ports-and-other-changes-of-your-own)), a mapping to uncomment in CasaOS's file) once a certificate is set. It
keeps nginx's limits (#1519, #1640): a connection's TLS handshake must finish within 60 seconds (Python's own limit),
a request's head must all arrive within 60 seconds, and its body may not stop arriving for 60 seconds, or the
connection is closed; and it holds at most 1,024 connections at once, closing any more without an answer as soon as
its handshake is done (until then it holds a file descriptor, for those 60 seconds at most). Its
**HSTS** setting (off by default, #1177) makes that port send `Strict-Transport-Security: max-age=31536000`: a browser
that has seen it then uses only HTTPS for the whole host name for a year, whatever the port, so the plain-http
`WEB_PORT` on that name (and anything else served over plain http on it) stops working there, and turning it off
doesn't undo that. Only the built-in HTTPS port sends it, never the plain-http one. With an
outbound proxy, Outside connections' host blocks still apply to names, but a block of an address can't apply to a
name the proxy looks up for itself. Health Links are the exception: the server looks up a link's host itself, to check
it's a public address, then connects to that address through the proxy, so that name reaches the server's own DNS.

Every change to one in the app asks the admin to confirm it's them (the password, a code or a passkey, unless they did
within the last few minutes), and goes in the install's activity log with who made it and its old and new value.

**When a value saved in the app locks everyone out** (public addresses that leave out the one people open it at, a sign-in
that ends at once), there are two ways back in without the page:

| Command | What it does |
|---|---|
| `docker compose exec app python -m server.manage config show` | Each setting's value, and whether it was saved in the app or it's the default |
| `docker compose exec app python -m server.manage config reset SETTING` | Takes away the value saved in the app for one (its variable, like `PUBLIC_ORIGINS`, or a key like `security.sessionDays`); the running app uses the default within seconds |
| `docker compose exec app python -m server.manage config reset --all` | The same for every one |
| `docker compose exec app python -m server.manage config set SETTING VALUE` | Saves a value for one, checked as the page checks it (one that needs a restart: at the next start) |

Or start the app with `SANGUITY_SAVED_SETTINGS=off` in `.env` (TrueNAS: Additional Environment Variables; Unraid: add
the variable): every value saved in the app is left out, each setting its default, until it's
taken out again. Sign in, put the setting right in the app, then take the line out and `docker compose up -d`.

**Settings that need a restart.** Some are read only as the server starts: the upload limits (`UPLOAD_MAX_FILE_MB`,
`UPLOAD_MAX_TOTAL_MB`, `UPLOAD_MAX_FILES`, `UPLOAD_MAX_ZIP_RATIO`, `JOURNAL_PHOTO_MAX_MB`) and Health Links' (`SHL_MAX_MB`, `SHL_MAX_FILES`,
`SHL_TIMEOUT`) limits, the password checks at once (`HASH_PARALLEL`), the trusted proxies (`FORWARDED_ALLOW_IPS`:
addresses or networks, or `*`; `*` by default under Sanguity's templates, where only nginx can reach the app, else
`127.0.0.1`), the phone receiver's time zone (`TZ`), unclaimed data's days (`SLOT_GRACE_DAYS`) and its own trusted
proxies (`RECEIVER_TRUSTED_PROXIES`: none by default),
and how long what a restore replaced is kept (`RESTORE_KEEP_DAYS`), with the URL base, built-in HTTPS, the log level
(`LOG_LEVEL`) and the outbound proxy. Ports and the bind address stay Docker's. An admin changes each where it belongs
on Settings → Install (#1173): the upload and Health Link limits under General → Uploads and Health Links, the trusted
proxies, URL base and built-in HTTPS under General → Host, the receiver's under General → Phone receiver, the password
checks at once under Accounts and sign-in → Sign-in rules, the log level under Logs and activity → Logging, what a
restore replaced under Backups, and each wait for another
server with its feature. Each row says **Applies after a restart**. Each is checked against its bounds and saved to
`server-settings.json` in the data folder (readable only by the app's user); saving asks whether to **Restart now** or
**Later**, and while changes wait a bar over Install says which, with **Restart now** (the same confirmation as any
server setting; logged), which stops the app; Docker's restart policy (`unless-stopped`, in every template) starts it
again. The receiver restarts itself when its own settings change.

A new value never leaves the server unable to start: it's tried at the next start and kept once the server has
been up and serving for 30 seconds. If the server stops before that, or isn't healthy within 3 minutes (then it
stops itself), the next start goes back to the last values that worked, drops the new ones, and the bar over Install
says why.
`docker compose exec app python -m server.manage config show` lists them too (with the value after a restart), and
`config reset NAME` (or `--all`) puts the default back for the next start: then `docker compose restart app`.

If `server-settings.json` can't be read (damaged, or not readable by the app's user), a running server keeps the values
it has and refuses changes and **Restart now** until it can; a server starting without a good copy refuses to start and
says so in its log, rather than drop the outbound proxy or raise the upload limits. Give the file back to the app's
user (`chown` it to `PUID:PGID`) or restore it from a backup; or start with the defaults by moving it aside, or with
`docker compose run --rm app python -m server.manage config reset --all` (which also resets the settings saved in the
app).

### Public demo mode

Public demo mode (#1176) runs the real app on fictional records only, for a public "try it" site, never for an install
with real records. A visitor is signed in as a viewer with no account and no cookie, nothing they do is saved, and the
records are made again every night.

To run one, use a compose file of your own (not `compose.release.yaml` as it is: its `app` service waits for `setup`,
which writes a setup build into the data folder, and a setup build makes demo mode refuse to start; it also publishes
no plain port). Run only the app: no `setup`, no `web` (nginx serves `setup.html` and `admin.html` by name, around the
app's rules) and no `receiver`. A sketch, with the image and folders of `compose.release.yaml`; don't copy its
`SANGUITY_DEPLOYMENT` (it makes `FORWARDED_ALLOW_IPS` default to `*`, every address), or copy it only with
`FORWARDED_ALLOW_IPS` set as below:

```yaml
services:
  app:
    image: ghcr.io/sanguity/sanguity:latest
    user: "1000:1000"
    command: ["python3", "-m", "server"]
    restart: unless-stopped
    environment:
      SANGUITY_DEMO: "1"
      SANGUITY_SERVE_STATIC: "1"
      FORWARDED_ALLOW_IPS: "172.18.0.1"   # the proxy's own address as the app sees it (see below), never "*"
      TZ: UTC
    ports:
      - "127.0.0.1:8000:8000"   # the app's plain port, for a proxy on the same host only
    volumes:
      - ./auth:/run/secrets/sanguity   # the app makes its key here on the first start
      - ./data:/data                   # empty to begin with
```

Make both folders before the first start, owned by the app's user (`mkdir auth data && sudo chown 1000:1000 auth data`):
a folder Docker makes for you is root's, and the app can't write to it.

`SANGUITY_DEMO=1` turns demo mode on, and `SANGUITY_SERVE_STATIC=1` makes the app serve its own pages (built-in HTTPS
does too, but see the proxy note below).
The start log says "Demo mode: read-only, fictional records only."

On a data folder that holds anything but the demo, without the app serving its own pages, or with `FORWARDED_ALLOW_IPS`
trusting every address (`*`), the app refuses to start and says why. `python -m server` exits with 1 then; uvicorn run directly exits with 3. A refused start may have
written the settings file (it holds no health data).

Every day the records are made again at 00:05 in the server's time zone (`TZ`), and after a start on a later day.
`docker compose exec app python -m server.manage demo reset` does it by hand while the app runs. A failed reset keeps
yesterday's records and logs the generator's last line.

Each visitor address gets 600 API requests in 5 minutes and 6 renders a minute (the summary's preview, PDF and lab day,
the emergency card's preview, PDF and image, and the documents' text search), and at most 2 renders run at once across
the whole server (a third waits up to 5 seconds, then gets "busy"). Past a limit the answer is "The demo is busy for
this address. Try again in a minute." Addresses are kept in no log and not in the database, only as a salted hash in
memory, and an IPv6 address counts by its /64 network. Behind a proxy (Cloudflare, a tunnel), use the plain port with
`SANGUITY_SERVE_STATIC=1`, set `FORWARDED_ALLOW_IPS` to the proxy's own address before the first start, and have the
proxy pass the visitor's address in `X-Forwarded-For` (from `CF-Connecting-IP` behind Cloudflare). Never `*`: then any
visitor could send a made-up address in `X-Forwarded-For` with each request and never reach a limit, so demo mode
refuses to start with it, as it does with a network of every client (`::ffff:0:0/96`, every IPv4 client of a server
bound to `::`, or one as wide as `2000::/3`). A refused start takes nothing in, so setting `FORWARDED_ALLOW_IPS` in the
environment and starting again is enough; where an earlier start took a value in, change it with
`docker compose run --rm app python -m server.manage config set FORWARDED_ALLOW_IPS ADDRESS`. The address to trust is the one the proxy's connections come from as the app sees them: for a
proxy on the same host reaching the published `127.0.0.1` port, that is usually the gateway of the app's Docker
network; read it with `docker network inspect` (the network's `Gateway`), don't assume `172.18.0.1`. Publish the port on
`127.0.0.1` only, as in the sketch: published on every interface, outside clients can arrive from that same gateway
address and claim any address too. `FORWARDED_ALLOW_IPS` applies to the plain port only: on built-in HTTPS proxy
headers are off, so behind a proxy every visitor would be one address and the demo would answer "busy" to all of them
(never unlimited). The same happens if the proxy isn't the trusted address.

The demo makes no outside contact (every connection is refused; only the import, text-recognition and reset workers
run), keeps no visitor's browser, session or action and no address in any log or the database, and reaches no admin, sign-in or setup page. Manage it
with `python -m server.manage`.

To turn it off, stop the container and delete its data folder. A data folder that was a demo, started without
`SANGUITY_DEMO`, has only the two built-in accounts, which can't sign in, so no setup code is made: make an admin with
`python -m server.manage create-user NAME --admin`; that admin also owns the leftover fictional demo profile, so for a
clean start use an empty folder instead.

### Ports and other changes of your own

`.env` picks the web and phone-upload ports and the folders. Anything else you'd change in the compose file goes in a file
of your own beside it, `compose.override.yaml`, which `docker compose` reads after `compose.yaml`. Don't edit
`compose.yaml` itself: upgrading a release install replaces it, and a checkout's `git pull` refuses to update a file you
changed. An upgrade leaves `compose.override.yaml` as it is.

To publish built-in HTTPS's port and the sharing port, for example (leave out the line you don't use):

```yaml
services:
  app:
    ports:
      - "${HTTPS_PUBLISHED_PORT:-8443}:8443"     # built-in HTTPS (a release install)
      - "${SHARING_PUBLISHED_PORT:-8732}:8444"   # the sharing port
```

Then run `docker compose up -d --force-recreate`: starting every container again tells the optional
[updater](#one-click-updates-optional) about the file too. A command with `-f compose.yaml` leaves the file out: run
`docker compose` without `-f`.

**To change a port that's already published**, rather than add one, write `ports: !override` (Docker Compose 2.24.4 or
later). Without it Compose adds your line to `compose.yaml`'s, and both ports are published. The list then replaces the
service's whole list, so give every port it should have. For example, the web page for a reverse proxy on this machine only:

```yaml
services:
  web:
    ports: !override
      - "127.0.0.1:${WEB_PORT:-8730}:8080"
```

**If you uncommented those lines in `compose.yaml`**, as earlier versions said to, put them in `compose.override.yaml` before
you upgrade, or the ports are no longer published afterwards and those addresses stop answering.

### Updating

**Database migrations run at start-up.** Each time the app starts, it upgrades its database to the version it
needs (`server/db.py`): every schema step not yet applied runs in order, each in a transaction. Other changes a
release makes to stored data (such as records moving into the database, below) happen the same way. There is no
separate migrate command. Going back to an older version isn't supported, and one (0.3.0 and later) that finds a newer database stops, writing nothing, saying so; 0.2.x doesn't check. Restore the backup you took before
upgrading instead. [`CHANGELOG.md`](CHANGELOG.md) lists what each release changes and anything to do when
upgrading to it. CI checks every change by upgrading the previous release's data with it.

**A release install:** back up, then pick the new version and start it (if `.env` sets `SANGUITY_VERSION`, change it
to the new version, or the old one is pulled again). The new `compose.yaml` replaces yours: first move any change you made
in it, such as uncommented ports, to `compose.override.yaml` (for a port you changed rather than added, with
`ports: !override`):

```sh
docker compose exec app python -m server.manage backup
curl -fsSL -o compose.yaml https://github.com/sanguity/sanguity/releases/latest/download/compose.release.yaml   # or set SANGUITY_VERSION in .env
docker compose pull && docker compose up -d
```

[Ports and other changes of your own](#ports-and-other-changes-of-your-own) shows what goes in `compose.override.yaml`.

Read the **Upgrade notes** in `CHANGELOG.md` for every release since yours first. Each release image is built on
the Python and Alpine images of its day, so upgrading also brings their security patches.

**One-click, a release install with the optional updater:** an admin presses **Update now** in the app instead; see [One-click updates](#one-click-updates-optional).

**A checkout install:** back up, then run the update command in the checkout's folder:

```sh
git pull && docker compose pull --ignore-buildable && docker compose build --pull && docker compose up -d
```

Run it at least once a month, and soon after a
security fix is announced (watch the repository's releases). Besides the code, it pulls the newest nginx image and
rebuilds the app on the newest Python base image, so the operating system and Python get their security patches;
`docker compose up -d --build` alone keeps the images of the day you installed. Dependency updates are proposed weekly in this repository by Dependabot
(`.github/dependabot.yml`) and reach `main` with each release. `main` is the latest release; to follow the next one
as it's built, `git checkout dev`; to pin a release, check out its tag: `git fetch --tags && git checkout v1.2.0`.

**The TrueNAS app:** back up, then in TrueNAS: Apps, Sanguity, then Update. Installed as a custom app, it stays on the
version its YAML names: in its Application Info, press Edit instead, and put the new version in place of the old in every
image line.

**Unraid:** back up, then on Unraid's Docker tab: Check for Updates, then apply update beside Sanguity.

**CasaOS:** back up, then in CasaOS: Sanguity's menu on the dashboard, then Check then update. Installed by importing
its file, it stays on the version the file names: in the app's settings, change the image's tag to the new version on
each of its four services instead.

**The all-in-one container, run by itself:** back up, then pull the new image, and remove the container and run it
again with the same docker run options:

```sh
docker pull ghcr.io/sanguity/sanguity:latest
```

**In the app** (#1597): with **Check for new versions** on (Settings → Install → General → This server), an admin
sees there when a newer release is out, and what to do: its **Upgrade notes**, read from the same answer as the
check (shown as plain text; the notes of any release between yours and it are on the releases page), **Back up now**
(the same backup as Settings → Install → Backups) with when the last one was taken, and the steps above for the way
this server runs, or all of them where it can't tell. After an update, an admin's next page says **Updated to**
the new version once, with a link to its notes, until an admin dismisses it; this asks nobody, so it's there with
the check off too. A fresh install says nothing. With the optional updater, a release install also offers **Update now** there (#1598).

### One-click updates (optional)

On a release install, an admin can update Sanguity from the app, with no shell: **Update now** on the update
notice (Settings → Install → General → This server) downloads the new release, makes a backup and checks it,
restarts on the new version and checks that it started. If it doesn't start properly, Sanguity goes back to the
version before, with the data as it was just before the update. A person always presses the button: nothing
updates on its own. **Check for new versions** must be on.

It needs the optional **updater**, a small second container (`ghcr.io/sanguity/sanguity-updater`, built with each
release). It's the only container given the Docker socket, which is root on this machine, so it's off unless you
add it. It has no network and no ports, reads and writes only `DATA_DIR/updater`, and only installs images
from Sanguity's own repository (`SANGUITY_IMAGE`) whose version is newer than the one running and isn't a prerelease. Sanguity
tells it which, by the image digests the release's notes list. The app never gets the socket. To add it, put
this line in `.env`, then run `docker compose up -d`:

```sh
COMPOSE_PROFILES=updater
```

If the Docker socket isn't at `/var/run/docker.sock` (rootless Docker, say), set `DOCKER_SOCKET` in `.env` to its
path. Settings → Install → General → This server then says the updater is answering.

When an admin presses **Update now** (and confirms it's them):

1. The updater downloads the new release's two images and checks their digests and versions. Sanguity works as
   usual meanwhile.
2. Sanguity holds every change (each page says so, and saving waits), makes a backup and checks it.
3. The updater stops Sanguity, keeps copies of `.env` and `compose.yaml` (ending `.before-update-` and the
   version), sets `SANGUITY_VERSION` in `.env` to the new version, replaces `compose.yaml` with the new release's
   when that changed and yours wasn't edited by hand, and starts it. The database is upgraded as at any start.
4. It checks the new version is healthy and runs, then updates itself, last.

Sanguity is unavailable for a few minutes; the page comes back by itself. Install activity lists each update and
its backup.

If the new version doesn't start properly, the updater puts back `.env` and `compose.yaml`, restores the backup
made just before (when the new version had started: everyone is then signed out), starts the version before and
checks it; an admin's next page says why. An update interrupted by a restart of the machine or of Docker is
finished, or gone back from, when the updater starts again. If going back fails too, Sanguity is stopped where it
can be, and the page and `DATA_DIR/updater/WHAT-HAPPENED.txt` give the commands to finish by hand.
`docker compose logs updater` shows where an update is, and the new version's last lines when it went back.

**Update now** isn't offered when your `compose.yaml` was edited by hand and the new release changes it (keep your own
changes in [`compose.override.yaml`](#ports-and-other-changes-of-your-own) instead), when the
release's upgrade notes ask for something by hand, on an install built from a checkout, or while a backup, a check
or an import runs: the page says why, and the steps by hand above still work. To take the updater out, remove the
line from `.env`, then run `docker compose --profile updater rm -sf updater`.

Where the install's folder may be: the updater runs `compose.yaml` and `.env` with the Docker socket, so they must be in
a folder Sanguity itself can't write. **Don't keep them inside `DATA_DIR`, `BACKUP_DIR` or `WATCH_DIR`, and don't point
one of those at the install's own folder** (`DATA_DIR=.`, for example, or a folder above the install's with the data
in it). When they are, the updater says it isn't ready and why, and **Update now** isn't offered. An absolute
`DATA_DIR` elsewhere, or the default `./data` beside `compose.yaml`, is fine. TrueNAS, Unraid and CasaOS don't use the
updater, so this doesn't apply there; they update from their own pages.

### Upgrading to a release

To move a checkout install onto the published image, keeping its data, key and settings:

1. Back up: `docker compose exec app python -m server.manage backup`.
2. Stop it: `docker compose down`.
3. In the checkout folder, move your configuration into `./config`:
   `mkdir -p config && for f in sources.json settings.json corrections.json; do [ -f "$f" ] && mv "$f" config/; done`.
   `auth/`, `data/`, `backups/`, `watch-data/` and `records/` stay where they are (or wherever `.env` points).
4. Download the release's compose file into the same folder and start it:
   `curl -fsSL -O https://github.com/sanguity/sanguity/releases/latest/download/compose.release.yaml`, then make it
   the folder's compose file, so every plain `docker compose` command after this (restore, updating, the steps
   below) uses the release and not the checkout's build:
   `mv compose.yaml compose.checkout.yaml && mv compose.release.yaml compose.yaml`, and
   `docker compose up -d`. The old file is kept as `compose.checkout.yaml`. `.env` is read as before. The project
   name is the same, so the new containers replace the old ones.
   The folder is a release install's from here: `compose.yaml` is no longer the checkout's file, so update it as
   [Updating](#updating) says for a release, not with `git pull`; to keep a checkout too, use a separate folder.

Documents kept in an older install's `www/files*/` (sources.json `"files"`) are only served by a checkout install;
stay on the checkout's `compose.yaml` (skip step 4) until they're imported.

**Upgrading from a version without accounts:**

- The old single login (`auth/htpasswd`) no longer works. After updating, `docker compose logs app` shows a setup
  code; the account you create with it owns your existing records.
- The default ports changed from 8080 and 8081 (often taken by other apps) to **8730** for the web app and **8731**
  for the phone app's uploads. If you relied on the old defaults, either keep them by adding `WEB_PORT=8080` and
  `RECEIVER_PORT=8081` to `.env`, or update your bookmarks, reverse proxy and the upload address in the phone app.
  Otherwise watch data quietly stops arriving.

**Records move into the database:** each profile's records used to be one file, `DATA_DIR/profiles/<id>/data.json`.
On the first start after updating they are loaded into the database, with nothing to do and nothing that looks
different, and the file is then deleted (a version before #934 kept it as `data-before-v10.json`, which the next
start deletes too).

### Supported sources today

| Source | What is read |
|---|---|
| Epic MyChart exports (one primary, any number of others) | Lab and test results, imaging and procedure reports, messages, letters, documents, C-CDA visit records with their medicines, problems, allergies, vaccines and family history |
| CareSpace / OncoEMR patient portal | Lab results, visits, medications, problems, allergies, immunizations, family history, vitals, documents |
| C-CDA health summaries (XML), from most portals' "download my record" | Labs, visits, problems, medications, allergies (with their reactions and severity), immunizations, vitals, documents |
| FHIR R4 (bundles and Blue Button / patient-access NDJSON), from portals, Apple Health's clinical records or insurers | Labs and vitals, visits and stays, upcoming appointments, conditions, allergies, immunizations, procedures, medications and pharmacy fills, reports and imaging studies, documents; claims as CARIN Blue Button ExplanationOfBenefit |
| SMART Health Links and Cards (pasted under Sources → Paste a Health Link). Experimental: few providers issue them yet, and fetching one contacts its host | The FHIR records the link holds, read as above: a vaccination card's immunizations, for one |
| Lab results spreadsheets (CSV) and Quest or Labcorp lab report PDFs (PDFs experimental: check each value against the PDF before adding), and scanned Quest or Labcorp reports already in Documents (experimental: every value read from a picture is confirmed or changed by you against the page before saving) | Lab results with units, ranges and flags |
| Insurance claims exports (`uhc`, `bcbs` formats, or an EOB spreadsheet (CSV)) | Claims, billed / paid / your share, denials |
| Payments files you download yourself: a spreadsheet (CSV) from a bank, card, HSA provider or budgeting app (Actual Budget's transactions export among them), a Firefly III transactions export, or an OFX, QFX or QIF file from a bank's, card's or HSA provider's website | Payments for care and premiums, with HSA and FSA tags from what they were paid with. Only the categories, accounts or payee words you choose as care are kept, a long number in a payee or memo keeps only its last four digits, and the file is deleted once the import is saved |
| Health Connect on Android or Apple Health on iPhone, via the Life Dashboard phone app | Steps, heart rate, HRV, sleep stages, workouts, weight and body composition, blood pressure (each reading, with its pulse when the cuff gives one), body temperature, blood oxygen, respiratory rate, cardio fitness (VO2 max), blood glucose (meter and CGM); from an iPhone, HRV is Apple's SDNN, named so, and on a line of its own beside an Android phone's RMSSD |
| Apple Health on iPhone, via the Health Auto Export app (or an uploaded `export.xml`) | The same, with HRV as Apple's SDNN; and a watch's ECG recordings and irregular rhythm notifications (#182), and Medications doses (#235) |
| Apple Health's whole export zip (Export All Health Data) | The above, read the same way (#223: home blood pressure, body temperature and glucose too; heights offered for About this person; cycle records only while cycle tracking is on), ECGs from its `electrocardiograms/` folder, and the Health app's Health Records from hospitals and clinics (FHIR files in `clinical-records/`): visits, labs, medications, problems, allergies, immunizations, procedures |
| Typed in by hand (**Sources → Type records in**) | Lab results, visits, hospital stays, procedures, imaging and reports, medications and pharmacy fills, problems and diagnoses, immunizations, insurance claims, out-of-pocket payments, upcoming appointments, vitals, home blood pressure, glucose, temperature, blood oxygen, weight and steps, heights, workouts, letters and documents with a PDF or picture |

If your portal's export doesn't import, please open an issue with an anonymised sample (`tools/anonymise.py` makes
one: see [docs/anonymising-exports.md](docs/anonymising-exports.md)), or write an importer for it:
[docs/importers.md](docs/importers.md) explains how (one Python file and a fictional test fixture).

### Connecting a phone (watch and scale data)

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
(`RESTORE_KEEP_DAYS`, on the receiver and on the app for its own, see [Backup and restore](#backup-and-restore)). Backups keep what they hold until they're deleted.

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
`watch.db` and 3 MB to `raw/` in `WATCH_DIR` (both in the app's backups, see [Backup and restore](#backup-and-restore)),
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

### Uploading records in the app

**Add → Upload files** (on every page, or through **Getting started** on an empty profile; **Sources → Upload files**) uploads a portal's or app's export to a profile you own or edit:
a zip as you downloaded it, a folder you've unpacked (its folders are kept), or single files, chosen or dropped, and
dropped anywhere on a signed-in page too. Viewers can't upload. It starts as soon as they're chosen, and one
card follows it from Sending to Saved. Each file streams to the server on its own, with progress, and is kept in the profile's folder encrypted, as the
import's original files: they're included in **Export everything** and in backups, and go when the profile is
deleted. A payments file is the exception (#1164): only the payments you choose as care are kept, and the file itself is deleted once the import is saved; while its review waits it's kept encrypted, left out of **Export everything**, and discarded after 7 days. A payments file imported with 0.3.7, which kept it, stays until its import is undone. What you chose is remembered for the next file of that kind and shown on **Profile → Dashboard → Costs**, where you can change or forget it. A zip is unpacked on the server, never in the browser; zips inside it stay zips. The upload is then read in
the background: its format is detected, a preview shows what's new and what's already in the profile, and nothing
is saved until you confirm. One upload is read as one kind of file: any zip or file it read nothing of that could be read by itself (lab spreadsheets chosen with a portal's XML, say) is named at the review and in Import history, to be added again by itself; one that couldn't be read by itself either is named without that advice. A lab spreadsheet whose column names Sanguity doesn't know asks which column holds the date,
the test, the value and the rest; your choices are remembered for spreadsheets with exactly the same column names, whose
review offers **Match again**. The review also says every row that wasn't read as a result, and why. A spreadsheet that
can't be matched (fewer than three columns, no row of column names, or nothing under it) is refused saying which columns
it lacks and which it has, with a template to download (lab-results.csv) and the way to **Sources → Type records in**,
where rows copied from a spreadsheet can be pasted (#1383). When an import has a lab result in a unit Sanguity can't
convert to the profile's chart for that test (or a test in two units within one file), the review asks how to handle it
before anything is saved (#1648; see Units below).

Limits, under **Settings → Install → General → Uploads and Health Links** (each applies after a restart):
`UPLOAD_MAX_FILE_MB` (each file, sent or unpacked; 4096), `UPLOAD_MAX_TOTAL_MB` (one upload
altogether, after unpacking; 16384) and `UPLOAD_MAX_FILES` (20000). nginx lets a file through up to 4 GB; to go
higher, raise `client_max_body_size` in `nginx.conf` too (a checkout install edits the file; a release install
mounts its own copy over the image's, see [Changing nginx's settings on a release install](#changing-nginxs-settings-on-a-release-install)). Refused: paths that are absolute or go up a folder
(`..`), and zips holding links, such paths, more files or bytes than the limits, or a file that unpacks to more
than `UPLOAD_MAX_ZIP_RATIO` (200) times its compressed size (a zip bomb). A photo attached to a journal entry
may be at most `JOURNAL_PHOTO_MAX_MB` (20; nginx lets one through up to 25 MB). An upload left unfinished for a day is
removed when the app next starts. While an import reads an upload, a decrypted copy sits in the app container's
`/tmp`, which is in memory, and is removed straight after (or at the next start, if the app was stopped hard). So
`/tmp` needs room for the largest upload you import (an Apple Health export unpacks to several times its zip): with
compose it's Docker's default, up to half the machine's memory; in the TrueNAS app it's half the app's memory limit
(1 GiB of the 2 GiB default), so raise **Memory** under Resources for a larger one. An upload that won't fit is
refused, saying how much it needs, before anything is decrypted.

### Typing records in

For records on paper, or from a portal that has no export, **Sources → Type records in** takes every kind of
record Sanguity can import. Lab results go one per row, as in a spreadsheet (and rows copied from one can be pasted
in); everything else has a form of its own. Under **Add a record** each kind is a button, in groups (results and visits,
medications, home readings, money, documents), adding its form below the ones before: a visit, a hospital stay, a procedure, an
imaging scan or a report, a medication or a pharmacy fill with its cost, a problem or diagnosis, an immunization, an insurance claim,
an out-of-pocket payment (with its receipt, and whether an HSA or FSA paid it), an upcoming appointment, vitals taken at a visit (blood pressure, heart rate, temperature,
height, SpO2, breathing rate, weight), a blood pressure, glucose, temperature or blood oxygen reading taken at home
(shown beside the phone's on Body and activity, as typed in; typed again for the same time, it replaces the one
before), a weight or step count measured at home, or a workout. A letter or other document is added with **Add → Document**, which
opens Add documents on the Documents page. A height goes in Profile → About this person, with its history. Dates and times are picked with the
browser's own date and time pickers; lab rows pasted from a spreadsheet keep the dates it has (`2026-03-04`,
`4 Mar 2026`, and `03/04/2026` when the other dates settle which is the day), shown in the pickers once read.

Each entry is checked as you type and says what it will become, or which field is wrong and why; one the profile has
already is pointed out and left out of the save unless you tick **Save again what's already there**. **Save** stores
everything as one import, which shows wherever imported records do (the timeline and its panel, Labs, Body and activity
and Costs) and can be undone from the import history as a whole, the attached files and the home measurements included.
Owners and editors only. An attached file is sent as an upload, so the upload limits above apply to it; it is kept
encrypted like any other. One whose record is never saved (the page closed, or **Leave** chosen) is removed when the
app next starts a day on, as is an upload whose import was never started.

### Follow-ups, records requests, family history, key documents and plan years

- **Follow-ups:** your own list of things you were told to do after a visit, each with an optional date, the record it
  is about, and done or not; added from a record's drawer or Add, and listed on the Overview and in the visit's drawer.
- **Visit prep:** an appointment's questions, notes and records to mention, under **Prepare for this visit** in its
  drawer from Up next, each shared with everyone the profile is shared with or **Only me**; printed on the visit
  summary, and after the visit, each question ticked asked or not, answered, made a follow-up or carried to the next.
- **Records requests:** a log of each request for your own records (who it went to, when and how), counted down to the
  response date of the rule you pick, with the letter drafted on the page.
- **Family history:** relatives and their conditions, read from FHIR and C-CDA exports or typed in, listed by relative
  on the Overview's Health record; owners and editors add, change and hide entries.
- **Key documents:** a document's drawer marks it as an advance directive, a power of attorney, a POLST, a DNR order or
  organ donation, with where it's kept; the Overview lists them and the emergency card says each is on file.
- **Plan years:** typed in on Costs (start, deductible, out-of-pocket maximum), each claim's share is summed against
  them, with the claims counted.

### Correcting records

Portals get things wrong: an outpatient scan coded as a hospital stay, a visit filed on the wrong day, the same
appointment twice. Sources → Waiting for you lists two visits from two imports that start the same minute with the
same title, with **Merge…**, which opens the older one's panel with Merge with… and the other chosen, and **Not the
same**. Owners and editors fix them in the event's panel (click it on the timeline): **Hide**,
**Rename**, **Fix date**, **Not a hospital stay** (for stays) or **Merge with…** another event within a week, which
folds that event into the open one: the open one keeps its own title, date and details, gains the details it was
missing, and takes over the other's cost row. A lab draw merges only with another lab draw, and a lab result only
with another lab result (#1023). A lab result's date can also be corrected (**Fix the date…** in the result's drawer,
or **Fix a result's date…** in the drawer of a lab day with several, or from **Sources → Waiting for you** for all results of an import's day at once, `result_day`): it moves the result's
day (keeping its time of day) and its row on the lab day as an undoable edit in **All edits** (#1671). An edited event
says **Edited**, with what changed and who changed
it, to everyone who can see the profile; owners and editors can undo it there, and **All edits** lists every edit,
including those whose event is no longer in the records ("not found in the current records": its import was
undone, or the source changed it). A fixed result date goes with the result's time and value as imported: when its
source sends the result again with a corrected value, that one is on the source's date and **All edits** says the fix
isn't found, so its date is to be fixed again. Each edit and undo is in the profile's activity log.

Edits belong to the profile, not to an import: undoing an import, importing the same records again, or rebuilding
the setup build keeps them, and they apply again to the same events. Those a Sanguity export you uploaded brought go
when its import is undone, unless you changed them since (an export loaded with `server.manage import` leaves them). They find an event by its source key (see
[docs/importers.md](docs/importers.md#source-keys)) or, for the setup build's events, which have none, by its kind,
start time and title. Like the records, they are encrypted at rest. Milestones are on the profile's page
(#39), so `corrections.json` isn't needed any more.

### Calendar reminders

**Profile → Sharing → Calendar feed** gives you a private address for your own calendar app (iPhone or Mac Calendar, Google
Calendar, Outlook) to subscribe to. It lists the profile's upcoming appointments, imported or typed in, and, where
a lab panel has been drawn at a steady rhythm, the next expected draw as a tentative all-day event marked
"expected, not scheduled". Nothing is sent unless you set up notifications to your own server
([Notifications](#notifications)): your calendar app fetches the feed every few hours.
Events say only "Appointment" or "Labs expected" unless you choose full details (title, place, panels, source),
since calendars often sync to a phone maker's or email provider's cloud; results and diagnoses are never included.
A follow-up says only "Sanguity follow-up", a records request "Sanguity records request" and an appeal of a claim or a dispute of a bill (on
its next date: file by, decision due, the next level's) "Sanguity appeal" unless you tick Show its words (or who it went
to) on it: then your own feed alone shows them, and only while it has full details, never another member's.
**Medication reminders** (#162) are set on a current medication's details on the Timeline (owners and editors): times
of day, which days, from and until. The feed lists them as repeating events in the time zone they were set in, saying
only "Medication" unless you choose full details; they end on their until day, or on the day the records say the
medication stopped, and each can be turned off. For medications with **Remind me** on under **Supply** (#1667),
the feed also lists an all-day event some days before the counted supply ends (the profile's **Days before a supply
ends to say it's running low** under **Profile → Dashboard → Medications**, 7 by default, or the medication's own
number): it says only "Sanguity refill" unless you choose full details, which gives "Supply: <name>, counted to
<day>". It is a count from fills, schedules and logged doses, not a prescription or pharmacy refill remaining, and
never holds a dose, amount or instruction. Your calendar app does the reminding.
Anyone who can view a profile can make a feed of it for themself. The address is the only credential, so it's
shown once; get a new one or turn the feed off there any time. A feed is deleted when its person's access ends, and
when they sign out all other devices, sign in with a recovery code or have their password reset by an admin.
Google Calendar and Outlook on the web fetch from their own servers, so they need Sanguity reachable over HTTPS
from the internet; a phone on your home network or tailnet works without that. For Google and Outlook, use the
[sharing port](#sharing-links-and-feeds-from-the-internet): it opens only the links and feeds you mark, not the rest
of Sanguity.

### Notifications

Off by default: nothing is sent unless you set up notifications to your own server. An admin sets the server under
**Settings → Install → General → Notifications**: a self-hosted [ntfy](https://ntfy.sh) server's address, like
`https://ntfy.example.com` (https only, unless the server is on your local network), its access token if it needs
one (saved encrypted and never shown again, or `NOTIFY_TOKEN` in the server's environment; either is sent only to the
scheme and host it's for, the environment's to the first one it's used with), and **Send a test**. Then each person
turns them on under **Settings → You → Notifications**, for each profile they can see: **New records** (when someone else's import brings records into the profile: an upload, records typed in, a document added, a Health Link or the command line's import; never to whoever brought it, and at most one for a profile every 10 minutes), **Dose reminders** (at the times of the medication schedules with Remind me
on, in the time zone they were set in; paused ones don't remind), and **Running low** (once, from 9 in the morning, on the first of the days before a medication's supply count ends, for each medication with Remind me on under its Supply; again only when its count's end day changes — a count from fills, schedules and logged doses, never a prescription or refills remaining). Each person has a topic of their own on that
server, made for them, that can't be guessed: subscribe to the address shown there in the ntfy app, and **Make a new
topic** if it's been seen by someone else. It's made new for you, as your calendar feeds end, when you change your
password, remove a passkey or sign out all other devices (a lost phone's ntfy app holds the old one): the page says
so, and you subscribe to the new one. A profile's notifications go only to the topics of the people who turned
them on and can still see it. A notification says only which profile and what kind, "Sanguity: new records for Ben", "Sanguity: a dose is due for Ben" or "Sanguity: a supply is running low for Ben", never a result, a medication or anything else of the records, with one exception you choose: under Running low, **Say which medication** (off unless you tick it, for that profile, for you alone) makes yours say "Sanguity: <the medication> is running low for Ben", so the name shows on your lock screen and passes through the notification server; nobody else's notifications change, and the notification's record on the server here never holds the name; tapping it opens
Sanguity, where you sign in to see what it is. Each is sent once, in the background, tried again a few times if the
server doesn't answer; one that never goes through is in Install activity, without its words.

### Share links

**Profile → Sharing → Share links** (owners) makes a read-only link to part of a profile for someone without an
account, such as a clinician or a relative. You choose the sections (visits and stays, lab results, medications,
procedures and imaging, upcoming appointments, the journal and, ticked on its own, its photos, costs), which labs, and a date range, and the form says
plainly what anyone holding the link will see: the profile's name and those records, nothing else (no documents,
report text, settings or other profiles, and nothing can be changed). Its page lists each lab's latest result, in the unit shown,
by the names you give labs, with its history (a chart of it over a table) a click away, has a bar to go to each
section, and prints cleanly. A result dated ahead of today (a year typed wrong) is marked so and doesn't stand as its
test's latest. A test with results in two units that can't be converted is ticked for each unit, and a
link shows only what you ticked: if a test on a link has results in another unit, your list of links says so, and the
link doesn't.
A link stops working when it expires (an hour to 90 days), when any owner revokes it, or when the owner who made it stops being one (for good: it doesn't open again if they're made an owner again). Every time it's opened is
logged in the profile's activity, with the address it came from. The link is shown once; Sanguity keeps only a hash
of its token, which sits after the `#` so it never reaches a server log. The person you send it to needs to reach
your Sanguity, so outside your home network or tailnet that means HTTPS from the internet. Use the
[sharing port](#sharing-links-and-feeds-from-the-internet) for that: it opens only the links and feeds you mark, not
the rest of Sanguity.

**The address links are given at.** With a public address set (`PUBLIC_ORIGINS`), share links, calendar feed addresses
and their QR codes are made from it, its first `https://` address (by name; else its first), whatever address you
opened Sanguity at: a link made on the server's home-network address still opens for the clinician you send it to.
Without one, they're made from the address you opened it at. The link back in each calendar event comes from the same public address.

**The names it answers at.** With a public address set, Sanguity answers only at its names, so a web page elsewhere
can't point a name of its own at your server and sign-in guess from your browser (DNS rebinding): an IP address (any
port), `localhost`, a name without a dot, names ending `.local`, `.lan`, `.home`, `.home.arpa` or `.internal`, and the
public addresses' names. Any other name is refused with "This address isn't one of this server's" and logged
(`host.refused`): a home-network name on a domain of your own (split DNS, `nas.example.com`) and a Tailscale
`*.ts.net` name included. To open Sanguity at one, add its address, as you type it in the browser
(`https://nas.example.com:8443`), to the public addresses: **Settings → Install → General → Host**. A reverse proxy that sends on another name than the browser's must have that name listed
too. With none set, every name works, as before.

### Sharing links and feeds from the internet

To open share links or fetch calendar feeds from outside your home network (for example Google Calendar or Outlook on
the web) without putting the sign-in page, Settings or the API on the internet, turn on the **sharing port** (#1339)
under **Settings → Install → General → Sharing port**. It is off by default. This is the recommended way; don't put
the whole app on the internet for it. Point its tunnel or reverse proxy at the sharing port only, never at
Sanguity's other ports, whatever host ports they're published at: nginx's `8080` (`8730` on the host in Compose), the
app's own `8000`, or built-in HTTPS's `8443`. Each of those answers with the whole app.

- **What answers there:** only `share.html` and the static files it loads, `POST /api/share/view`,
  `GET`/`HEAD /api/profiles/{pid}/calendar.ics`, and `robots.txt` (`Disallow: /`), and only for share links and calendar
  feeds you mark **Can be opened from the internet** (**Can be fetched from the internet** on a feed); ones made before
  turning it on don't answer there.
  Everything else — `/`, `/login.html`, `/api/me`, `/api/healthz`, Settings, and WebSockets — returns a bare `Not found.`
  404. A non-matching `Host` returns 400, a foreign `Origin` returns 403, and requests over the per-address limit return
  429. No cookie is read or set.
- **Ports and templates:** nothing listens until you enter a port as **Sharing port** (`SHARING_PORT`, empty by default; in a
  container use `8444`, the port every template can publish) and the **Sharing address** (`SHARING_ADDRESS`, e.g. `https://share.example.org`, required when the
  port is set; it drives the listener's `Host` and `Origin` checks). Port `8444` is unpublished by default: with Docker
  Compose, publish it in `compose.override.yaml` ([how](#ports-and-other-changes-of-your-own); `SHARING_PUBLISHED_PORT`,
  default `8732`); otherwise uncomment its lines in CasaOS's `deploy/casaos/Sanguity/docker-compose.yml`, enable the optional **Sharing port** field in the TrueNAS template (default
  host port `38732`, off until published), or add the port to the Unraid container
  ([how](deploy/unraid/README.md)). With **Sharing port's HTTPS** off, that
  port serves plain HTTP: when your tunnel or reverse proxy runs on the same host, bind
  `127.0.0.1:${SHARING_PUBLISHED_PORT:-8732}:8444` (or restrict the port with a firewall) rather than exposing plain HTTP
  to the network.
- **Cloudflare Tunnel example:** set **Sharing address** to `https://share.example.org`, then point that public hostname
  at the sharing port only — `http://app:8444` on the compose network or `http://127.0.0.1:8732` on the host (on
  TrueNAS, `38732` by default) — never at one of the other ports above.
- **Caddy example** (with **Sharing address** set to `https://share.example.org`; replace `8732` with `38732` on TrueNAS
  if you keep its default):
  ```caddyfile
  share.example.org {
      reverse_proxy 127.0.0.1:8732
  }
  ```
- **Trusted proxies:** set **Sharing port's trusted proxies** (`SHARING_TRUSTED_PROXIES`) to the address or network of
  your tunnel or reverse proxy as the app container sees it (never every address). On a Linux Docker bridge network, a
  proxy running on the host (such as Caddy) arrives from the bridge gateway address rather than `127.0.0.1`. Without a
  matching trusted proxy, `X-Forwarded-For` is ignored and everyone behind the proxy shares one rate-limit and
  wrong-token count. Leave **Sharing port's HTTPS** off when the tunnel or proxy terminates TLS; choose **Built-in
  certificate** only if clients connect directly to the sharing port with built-in HTTPS's certificate configured.

## Privacy and security

- **Self-hosted only.** Your data is kept on your server. Sanguity has no telemetry, and makes no outside requests unless
  someone here turns them on or asks for them. With [off-site copies](#off-site-copies) on, an encrypted copy of the
  backups, every profile's records in it, goes to the storage an admin chose; that storage can't read what's in it.
  (A "?" beside a lab opens a short explanation of the test inside the app. Its "Read more" link, and a lab's "What is
  this test?" link, are opened by your browser, in a new tab, only when you follow them, and are the page's own address
  alone: nothing about the result or the person goes with them.)
  What makes outside contact: importing a pasted SMART Health Link (experimental) fetches it from its host
  (and, for a Health Card, the issuer's public keys) after you confirm, HTTPS only, and any other server the link
  names (its files elsewhere, a card's issuer) only once the page has named it and you've confirmed that too (#919);
  and, once an
  admin sets up a sign-in provider ([Sign in with OIDC](#sign-in-with-oidc)), that provider, as someone signs in with it
  or an admin tests it; once an admin sets a notification server ([Notifications](#notifications)), that server,
  for the notifications people turn on; and, once an admin turns on downloading text recognition languages,
  raw.githubusercontent.com for a language file an admin asks for there (#1129); and, once an admin turns on **Check
  for new versions** (Settings → Install → General → This server; off by default), api.github.com once a day for
  Sanguity's latest release, with nothing about the server or anyone on it sent; and, when an admin presses **Update now** with the optional updater ([One-click updates](#one-click-updates-optional)), the Docker daemon pulls that release's two images from ghcr.io (listed as One-click update); and, once an admin sets up off-site
  copies (Settings → Install → Backups → Off-site copies), that storage's address. **Settings → Install →
  Outside connections** (`settings.html#outside` on your install, for admins) lists every host the install
  may contact, grouped by purpose, with the scopes asked for and granted and when each was last contacted, for
  the whole install. There an admin turns each kind of outside contact off with its switch, or every one at once
  with **No outside connections at all** (then every feature that would contact a host says why it doesn't); blocks
  a host; checks one with **Test** (it looks up the name, connects and checks the HTTPS certificate, sending nothing
  more); sets an outbound proxy; and reads and clears the history of contacts (#1167). Every outbound request goes through one gateway
  (`server/net.py`) that refuses any host not listed there, and disconnecting a source stops all contact with it.
  Each host contacted is also in the profile's activity log; clearing the history takes those entries too, and leaves
  each such profile an entry saying who cleared how many of its (#1556).
- **Accounts with Argon2id-hashed passwords** (at least 12 characters, or 8 with two-factor sign-in on; passwords found in
  public breaches are refused, checked against a bundled list on your server, see `server/passwords/`). Password and
  recovery-code hashes are peppered with a server secret that only the encryption key unlocks, so a copied database
  alone can't be used to guess them. Sign-in throttling,
  and server-side sessions you can see and sign out under **Settings → You → Sign-in and security**. A sign-in lasts 30 days on an account with
  a second factor and 12 hours on one without (`SESSION_DAYS`, `SESSION_HOURS_WITHOUT_2FA`); optionally
  sign people out after a period of inactivity too (`SESSION_IDLE_MINUTES`). Admins can shorten these, raise the
  shortest password, shorten the fresh check and a one-time password's days, lower the sign-in throttle's free tries,
  and let only admins create profiles, under **Settings → Install → Accounts and sign-in → Sign-in rules**: never more lenient than
  these defaults, and a change that would end sign-ins says how many first.
- **Two-factor sign-in** with an authenticator app (codes that can't be reused) and one-time recovery codes, under
  **Settings → You → Sign-in and security**; admins can require it for everyone (**Settings → Install → Accounts and sign-in → Sign-in rules**). With it on, a password may be as short as 8 characters.
- **Passkeys** (Face ID, Touch ID, Windows Hello, a phone or a security key), under **Settings → You → Sign-in and security**: sign in with one on
  its own, or use it as the step after the password. They need HTTPS; see [Passkeys](#passkeys).
- **Sign in with OIDC** (Authentik, Keycloak, Authelia, Google…): one provider for the install, each person linking
  their own identity there; optionally the only way in. See [Sign in with OIDC](#sign-in-with-oidc).
- **Every request for records or documents checks the account's role on that profile.** Documents are served
  only through that check, read-only, with scripts blocked; no folder of health data is served directly.
- **Admins manage accounts, not records:** being an admin doesn't show anyone's records. But
  an admin looks after the accounts, so one could give themselves access, for example by resetting someone's password or
  by owning a profile that has no owner left (which the profile's activity says). Use a server whose admins you trust.
- **Admins need a second factor:** once the server has more than one account, an admin needs an authenticator app
  or a passkey on their own account to use any admin action under **Settings → Install**; until then the page says to set one
  up. A one-person install (one admin, no other accounts) is exempt. Resetting someone's password, turning off their
  two-factor sign-in or making someone an admin also asks the admin to confirm it's them (password, code or passkey)
  unless they did so, or signed in, within the last 5 minutes (`REAUTH_MINUTES`). The command line
  (`server.manage`) needs neither, so it stays the way back in, for example after an admin loses their phone.
- **The diagnostic report** (**Settings → You → Report a problem**, #1118): anyone signed in can make one to attach to
  an issue on GitHub. It holds only versions, switches, numbers and counts: the version, schema and kind of install;
  this browser's family, system, screen size and display preferences (never its user agent, language or time zone);
  for an admin, the install's switches and the settings that aren't secret; and counts of records by kind only for
  the profiles you're on, each unnamed (an admin's report too), and for those you own or edit whether a payments file's choice is remembered for each kind (never what it is). Never names, record text, values, addresses, account
  names, secrets or IP addresses, and nothing about cycle tracking, condition presets or key labs. An admin can tick
  **Include recent errors**: the last 20 errors the server logged since it started, kept in memory only, each where in
  Sanguity's code it happened, never a message. The report is shown whole before you download or copy it, and nothing
  is sent from the server: you attach it yourself. Its **Open an issue on GitHub** fills in only the version and the
  browser.
- **Export everything:** owners and editors can download a profile as one zip (records as imported with the
  corrections made to them, the journal and its photos, the medication log and reminders, visit prep's shared
  questions and notes and your own Only me ones, documents, settings, watch data and uploaded files; the activity log
  only in an owner's, #589) under **Profile → Sharing → Export everything**, and load
  it into another install with `server.manage create-profile` and `import`, or upload it on a profile's import page:
  the corrections come back undoable, and an upload's review names those that change records only the profile has.
  Uploaded, its settings, watch data and home readings aren't added (the command
  brings them), and it's kept without its activity log, and without its cycle records
  unless cycle tracking is on there (#918). Visit prep comes back shared as it was, and your own Only me items only for
  the account that uploads it, on the import page (the command line leaves them out). Or, there, as **FHIR R4** (#205): a standard bundle other health apps can
  read, of the kinds of records ticked, as the app shows them (every correction made, #916), with the documents' files
  beside it; Sanguity's own import reads it back into the same records
  ([docs/fhir-export.md](docs/fhir-export.md) says what each record becomes, and what a bundle has no place for).
- **Settings:** each profile's dashboard preferences (key labs, the labs Labs starts with, saved Labs views, lab and source
  nicknames, visits counted as workouts, milestones) are changed on the profile's page by its owners and
  editors. A simple preference (the theme, units, the date format, a tick) is saved as it's changed, with an Undo;
  lists and values wait for the group's bar ("3 changes · Discard · Save"); "Reset to defaults" shows on a section
  that isn't at them (#272), asking first, with what it removes, where it would remove entries of your own (milestones,
  lab names, ranges: #1357). A lab, a result's source tag or an import can also be renamed right
  where it's shown (the pencil beside it on Labs' charts and heatmap and the details); a lab Sanguity has a plainer name
  for says so there, with **Use Sanguity's name** and **Use the original name**, and Names lists a lab kept as the
  records name it with that same name (#1333). The name in the records is said beside a lab's name for your own rename
  (on a chart, a tile, the heatmap, Settings' lists), and beside Sanguity's name only in the lab's panel, the rename
  form, the drawer (each result named by its chart, the report's own name beside it), the command palette when a
  search matched it, and the lab suggestions of Settings' "Find or add a lab" and of the visit summary (#1335). A workout rule says "visits titled X count as workouts of N
  minutes": X is plain text found anywhere in the title, or, as an advanced option, a regular expression, which is
  checked before it's saved and refused if it could make matching slow. The server matches the rules, within a time
  limit: a rule that still takes too long is left out, and Body and activity says so (#1468). Milestones are named dates, one of them
  primary (the one the Overview counts from); they are encrypted like the records. They live in the database (backed up and exported with the profile); a
  `settings.json` from before is moved in once at the upgrade, then deleted (a `settings-before-v18.json` an earlier
  version kept is deleted too).
- **Start from a condition** (Profile → Dashboard, #186): pick one or more of 79 conditions (type 2 diabetes,
  chronic kidney disease, atrial fibrillation, hepatitis C, sickle cell disease, myeloma, lupus, HIV, pregnancy, on
  lithium or warfarin, and more, #187) to preview and fill in the key labs and home readings commonly followed for them,
  as a published guideline lists them (named and linked), and if you like a Labs view per condition and the visit
  summary's ticks. Filled in once, then yours to change; Discard and Reset to defaults undo it. Labs with no
  results here are named, never suggested; a child's profile leaves adult measures out. The conditions the problem
  list names are ticked at the top of the picker, by their codes first and the most specific each (never from
  allergies or a family history; one in remission or a history of one only where a preset is for after it, #1831).
  [docs/condition-presets.md](docs/condition-presets.md) lists them by body system,
  the ones left out and why, and how to add one.
- **Units:** each person picks, for themself, mg/dL or mmol/L for lab tests, lb or kg, °F or °C, and cm or feet and
  inches for heights (**Settings → You → Display → Units**). A value is converted only when the conversion is exact for that test (`server/units.py` lists them:
  glucose, creatinine, BUN, calcium and magnesium by their molar mass; hemoglobin, MCHC, albumin and total protein by a
  power of ten); every other test stays in the unit its lab reported. Reference ranges convert with the values, and
  the value as reported is shown beside every converted one. A test's results in a unit with no exact conversion to its
  chart's are charted apart, named for their unit ("Vitamin D, 25-OH (nmol/L)"), and **Sources → Waiting for you** asks
  what they are: their own chart, the same unit written another way (offered only where Sanguity can't tell the two
  units apart; charted together as reported, nothing converted), or another test. An import's review asks the same before anything is saved, and about a test in two units within one file ("Hemoglobin (g/L)" beside "Hemoglobin"): charted together where Sanguity converts them exactly, else the same choices. Where the two come from different panels, have different codes or differ in letter case, it says so and waits for you to choose; each answer is used for later imports and goes with the import's Undo.
- **About this person:** under **Profile → About this person**, a profile's birth date, the sex labs base reference
  ranges on (female, male or not set; not gender identity, which Sanguity doesn't ask for) and a dated height history,
  typed in cm or in feet and inches and shown in your units. Heights a clinic recorded in the records are shown beside
  it, and added to it only when you say. Each is optional and encrypted; owners and editors change them, everyone the
  profile is shared with sees them, and a share link shows them only if its owner ticks them. They're for the age on
  each result's day and ranges of your own by age and sex, never to judge a result. With a height, Body and activity
  shows each weight's BMI, worked out with the height in effect on its day: the number only, with the WHO's
  categories for adults if you turn them on (never under 20). For a child (a birth date and a sex set), a Growth charts
  card shows each weight, length or height, BMI and head circumference over the published percentile curves for age
  and sex (the WHO's to 2 years, the CDC's from 2 to 20), with each measurement's percentile; a due date, for a baby
  born early, gives the corrected age before 2. Where the tables come from and their licences:
  [docs/growth-charts.md](docs/growth-charts.md).
- **Targets of your own (#234):** under **Profile → About this person**, owners and editors can type in a target for
  each reading taken at home (blood pressure, glucose meter readings, CGM time in range, body temperature, blood
  oxygen, weight), as the person's care team gave it, with who set it and when. Body and activity draws it on the
  measure's chart, marks readings at home outside it ▲ or ▼ with words, and says how many in the period were; CGM days
  show the time in the person's own range beside the standard published one. A visit summary or share link includes
  them only when ticked. Sanguity never suggests a target; with none entered nothing changes.
- **Reference ranges from settings:** some results come without a range (typed in, a spreadsheet, some portals).
  Under **Profile → Labs and ranges → Reference ranges** you can give a lab, in a stated unit, a low and high of your own, for anyone
  or for female or male, and for an age band (by the birth date in About this person; the age on each result's day is used). They're used
  only for a result with no range and no flag on its report, never instead of one, and only in the same unit
  (nothing is converted). Wherever one colours a result (Labs' charts and heatmap, the Overview, the visit summary,
  where it's printed with "(settings)"), it says "range from settings". It's your choice, not medical advice.
- **Lab name matches:** one test from two sources under two names ("Hemoglobin", "Hgb Lvl") is charted as two until
  they're matched: on Labs, a chart's **Same test as…**, or **Profile → Labs and ranges → Lab name matches**. To find
  them all at once, `python -m server.manage lab-names` lists each name with its unit and count and groups the likely
  pairs (names only: send those for Sanguity's own list, `lab-aliases.json`, so every install matches them). Its
  **Not in Sanguity's list** names the labs that list doesn't know yet and you haven't renamed, most results first,
  each with the name Labs shows it by (tidied, or "-" for the name as charted).
- **Each result against its own range:** every result is judged against the range on its own report (or one from
  settings), never one range across labs. When the results on a Labs chart have different ranges (two labs, or a lab
  that changed its range), the chart's shaded band steps with each result's range and a line under its name says so
  ("Reference range differs between results: 0.7–1.3 and 0.6–1.2 mg/dL"), compared in the units shown; its table
  gives each row its own range. The band is drawn only beside results that have a range, each step said with where it
  came from ("3.5–5.1 on report", "5–20 from settings"), on Labs, share links and the visit summary alike. A value
  given as a bound is flagged only where every value it stands for is outside the range: "<15" against a low of 15 is
  low, "<15" against a low of 10 isn't. A one-sided range keeps its edge as printed: 5 is high against "<5" and in
  range against "<=5", 60 low against ">60", each said that way ("< 5", "≤ 5"), and the FHIR export gives "<5" as
  its text (#780). One rule works a flag out everywhere: the importers, Labs, the Overview, Compare, share links and
  the visit summary (#752).
- **Visit summary:** one or two printable pages to bring to an appointment (**Profile → Sharing → Visit summary**, from the profile menu, top left):
  allergies and conditions as recorded (each condition can be left out of a summary; nothing about that is kept),
  results out of range since the last visit, each against the range on its own report (or a range from settings
  when the report gives none), trends of the key labs and
  any others picked (a result dated ahead of today is never a trend's latest; a note under the table names it), current medications, upcoming appointments and the visit's questions and notes (the chosen
  appointment's, as in its details on the Overview; each shared with the profile or only yours, and yours print only
  on your summary, #1668). Anyone the profile is shared with can make one, viewers included; it's made on
  request, never stored, and each one is in the activity log. The phone's and watch's measures are sections of their own, offered when the
  profile has some and unticked until you tick them, unless they're among its measures ticked at first, set there too
  (#225, #402): blood pressure and temperature taken at home (the count,
  average, highest and the readings), glucose by day (a CGM's time in the standard published ranges, labelled as
  such; each reading typed in at home with its meal note, #232), blood oxygen (the watch's days and each reading
  typed in), respiratory rate, VO2 max, immunizations, ECGs and BMI (for a child, the growth charts'
  percentiles). A share link offers the same, unticked; never cycle tracking. **Profile → Dashboard → Overview → Home
  readings** adds blood pressure, glucose and temperature tiles to the Overview's Readings, each the latest reading with its
  date and where it came from.
- **PDF of one day's lab results** (#1258): a lab day's drawer (opened from the Timeline, Labs or a chart's point) has
  **PDF of this day's results**. Its form lists every lab drawn that day with a box for a history chart, the flagged
  ones ticked; **Chart other labs too** adds labs not drawn that day by name; the charts span 6 months, 1 year, 2 years
  (the default), 5 years or everything, always up to that day. The PDF has your name and birth date (About this
  person), the day, the lab and who ordered it where the records say; every result of that day, from every import,
  with its value and unit (in your units, the reported value beside a converted one), the range it's judged against
  (its report's, or one from settings, saying so) and its flag in words; and a chart per lab, its band stepping with
  each result's range, the day a dashed line, flagged results marked by shape as well as colour. Viewers can make it
  too; it's made on request and nothing of it is kept, though the profile's activity log says who made one, for
  which day (never a lab's name or a value).
- **Delete profile:** an owner can delete a profile and everything in it under **Profile → Rename or delete**, after
  typing its name and confirming it's them (their password, a code or a passkey, or signing in again at the sign-in
  provider where only that may be used), the watch receiver's copy of its phone data included; the original exports and older backups are
  left alone.
- **Activity log:** each profile's owners can see who opened its records and documents, and who shared, renamed or
  changed it, and when (**Profile → Sharing → Activity**); admins see account changes (**Settings → Install → Logs and activity**). Entries are kept for a year, or
  what an admin sets there, under **Logging** (30 days to 10 years; fewer days asks first,
  with the count of entries the next daily clean-up deletes).
- **Encrypted at rest** (AES-256-GCM): records, documents, settings that can hold health information and the
  sensitive database fields are unreadable without the key in `auth/data_key`. A copied data folder or backup still
  shows account and profile names and the other settings. See [Encryption at rest](#encryption-at-rest).
- **Secrets are generated on first start** (encryption key, watch-receiver key, a one-time setup code).
- Records, built data, watch data, logins and secrets are never committed (see `.gitignore`).
- **Failed sign-ins:** they're throttled and logged, and admins see a notice over **Settings → Install** when one address or
  account fails 10 times in a day, or 30 failures pile up in all. Nothing is sent outside the server.
- **Logs hold no health data:** neither nginx nor the app keeps an access log, so the names of uploaded files,
  searches and links aren't written anywhere; an error is logged with where it happened, not with what it was
  reading. Sign-ins and refusals are in `docker compose logs app`, and who viewed what is in each profile's activity.
- **Reviewed against OWASP ASVS** (Level 2, 17 November 2026; later features are added to it as they're reviewed): [docs/security-review.md](docs/security-review.md) has every
  requirement, who can reach what, and the accepted deviations. Report a vulnerability privately ([SECURITY.md](SECURITY.md)).
- **Put Sanguity behind HTTPS** (a reverse proxy, Tailscale or similar) before using it outside your home network;
  Sanguity itself serves plain HTTP on `WEB_PORT`, and the sign-in and Settings pages warn when they're opened that
  way from outside the home network or a tailnet. Behind your proxy:
  - set the Secure sign-in cookie to Always (**Settings → Install → Accounts and sign-in → Sign-in rules**), so the
    sign-in cookie is never sent over plain HTTP (the default, Automatic, relies on the proxy sending
    `X-Forwarded-Proto: https`);
  - turn on HSTS at the proxy (`Strict-Transport-Security: max-age=31536000`), so browsers refuse plain HTTP to that
    name: the proxy sends it, since Sanguity never sees that HTTPS connection (its own HSTS setting is for built-in
    HTTPS only, off by default);
  - if sign-in says "Request refused (cross-site check)", add the address you open it at to the public addresses
    (**Settings → Install → General → Host**); to see visitors' real addresses on the device list, trust your proxy in `nginx.conf` (see the comment there; on a release install, [override it](#changing-nginxs-settings-on-a-release-install)).

### Passkeys

A passkey belongs to the name you open Sanguity at, so it works only:

- **over HTTPS** (or at `http://localhost`): browsers don't offer passkeys to a plain-HTTP address;
- **at a name, not an IP address**: `https://health.example.com` or a Tailscale name works, `http://192.168.1.20:8730`
  doesn't. Put Sanguity behind a reverse proxy with a certificate (Caddy, Nginx Proxy Manager, Traefik, Tailscale
  Serve) and add that address to the public addresses (Settings → Install → General → Host);
- **at the name it was added at**: one added at `https://health.example.com` isn't offered at another name for the
  same server. **Settings → You → Sign-in and security**, under Passkeys, shows where each one works.

Your password keeps working alongside passkeys. Where an admin requires two-factor sign-in, your last second step
(the only passkey, with no authenticator app) can't be removed, so nobody locks themselves out. An admin's
**Turn off 2FA** (or `server.manage disable-2fa NAME`) removes the authenticator app and every passkey, for someone
who lost the phone holding them.

### Sign in with OIDC

An install can have one OpenID Connect provider, set up by an admin under **Settings → Install → Accounts and sign-in → Sign-in
provider**; the sign-in page then offers **Sign in with** it (the button's name is yours to choose). Nobody is
contacted until it's set up.

1. At the provider, make an app (a client) for Sanguity: OpenID Connect, the authorization code flow, confidential
   (with a client secret) or public (PKCE alone; Sanguity always uses PKCE with S256), ID tokens signed with RS256 or
   ES256. Its **redirect URI** is your Sanguity's sign-in page, exactly as Accounts and sign-in → Sign-in provider shows it:
   `https://health.example.com/login.html` (made from the first address under General → Host, `PUBLIC_ORIGINS`).
2. In Sanguity, give the **issuer** (exactly as the provider shows it), the **client ID** and the **client secret**,
   and press **Test connection**. The secret is kept encrypted and never shown again. Or keep the provider in the
   environment on purpose (`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` or `OIDC_CLIENT_SECRET_FILE`...: see
   The server's settings), which then wins, shown locked.
3. Each person links their identity under **Settings → You → Sign-in and security → Sign-in provider** (with their
   password, as for adding a passkey), or an admin links one for an account under **Settings → Install →
   Accounts and sign-in**, by its subject (the provider's ID for the person, the `sub` of its ID tokens). No account is made
   automatically: an identity linked to no account is refused.

The provider's sign-in counts as two-factor sign-in when its ID token says so: `amr` saying `mfa`, or naming
methods of two factors (a password and a code or key, say: `pwd` and `otp`; a code sent by email alone, or a password with
a risk check, is one factor), or an `acr` you set under
Sign-in provider. Otherwise Sanguity asks for the account's
own code or passkey after it, where the account has one, as after a password. A sign-in with the provider counts as
having just confirmed it's you (for changes that ask again) only while its ID token's `auth_time` says the provider
signed you in within the last few minutes; a provider that sends no `auth_time` never counts, so there a code or a
passkey confirms it's you.

Logging out of Sanguity doesn't log you out of the provider: its own sign-in stays until you log out there. So that
the next person on a shared browser isn't sent straight back as you, once a browser has signed in to Sanguity (any
way, with a provider set up), every **Sign in with** in it asks the provider to sign its person in again
(`prompt=login`), however the last sign-in ended: **Log out**, expired, signed out for being idle, or signed out by a
change elsewhere. The browser keeps that mark (a cookie, nothing on the server) for the sign-in's length and 30 days
more; a browser's first sign-in here uses the provider's own sign-in as it is. The sign-in page says logging out
doesn't log out of the provider. On a shared device, log out at the provider as well.

**Sign in with OIDC only** turns off passwords and passkeys on their own for every account: everyone signs in with the
provider. It's offered only once your own identity there has signed in, and, unless you have a code or a passkey,
once its ID tokens carry `auth_time` (until they do, your last code or passkey can't be removed while it's on); while it's on the provider's settings can't be changed. Where Sanguity would ask for the password (to confirm it's you, to turn on two-factor sign-in, to
add a passkey), it asks for a code, a passkey or signing in again at the provider instead, and nobody is held at a
password change. If the provider stops working, turn it back on the server:
`docker compose exec app python -m server.manage oidc-only off`.

Examples (`health.example.com` is your Sanguity's address):

- **Authentik:** Applications → Providers → Create → OAuth2/OpenID Provider: client type Confidential, redirect URI
  `https://health.example.com/login.html` (strict), signing key your certificate (RS256). Its issuer is
  `https://auth.example.com/application/o/<application slug>/`, with the last slash. With an MFA stage in its flow,
  its ID tokens say `amr: ["pwd", "mfa"]`.
- **Keycloak:** your realm → Clients → Create client: OpenID Connect, Client authentication on, Standard flow,
  valid redirect URI `https://health.example.com/login.html`; under Advanced, PKCE method S256. The issuer is
  `https://auth.example.com/realms/<realm>`; the secret is under Credentials. Keycloak says two factors with `acr`
  (set up under Authentication → Flows and the realm's ACR to LoA mapping): put that acr value under Sign-in provider.
- **Authelia:** under `identity_providers.oidc.clients` in its configuration:

  ```yaml
  - client_id: sanguity
    client_name: Sanguity
    client_secret: '$pbkdf2-sha512$...'   # the hashed secret; give Sanguity the plain one
    authorization_policy: two_factor
    redirect_uris: ['https://health.example.com/login.html']
    scopes: [openid, email, profile]
    require_pkce: true
    pkce_challenge_method: S256
    token_endpoint_auth_method: client_secret_basic
  ```

  The issuer is Authelia's own address, like `https://auth.example.com`; with `two_factor` its ID tokens say
  `amr` with `mfa`.
- **Google:** Google Cloud console → APIs & Services → Credentials → Create credentials → OAuth client ID, type Web
  application, authorized redirect URI `https://health.example.com/login.html`. The issuer is
  `https://accounts.google.com`; its token endpoint and signing keys are on other hosts (`oauth2.googleapis.com`,
  `www.googleapis.com`), which Sanguity contacts because Google's own discovery document names them, as listed under
  Outside connections. Google's ID tokens don't say whether two factors were used, so the account's own code or
  passkey follows, where it has one; and where they don't say when it signed you in (`auth_time`), its sign-in
  never counts as having just confirmed it's you.

### Changing nginx's settings on a release install

A release install's web server is the one in the image, with the repo's `nginx.conf` at
`/etc/sanguity/nginx.d/default.conf`, so editing the `nginx.conf` in a checkout changes nothing there. To raise
`client_max_body_size` or to trust your proxy's addresses, take that release's `nginx.conf` (from the repo at the
release's tag), edit your copy, and mount it over the image's in `compose.override.yaml`
([why there](#ports-and-other-changes-of-your-own)), under the same `services:` as anything it already has:

```yaml
services:
  web:
    volumes:
      - ./nginx.conf:/etc/sanguity/nginx.d/default.conf:ro
```

then `docker compose up -d --force-recreate`. Keep every `location` as it is, and the lines `server_tokens off;` and
`location = / { try_files /index.html =404; }` as they are, which the URL base setting rewrites; change only the
values you mean to. Your copy is not updated when Sanguity is: compare it with the new release's `nginx.conf` after each
update. A page that's new since your copy isn't in its list, so it answers 404 until you add it. The web server of the other
installs (TrueNAS, CasaOS, Unraid and the all-in-one container) is the same file, at the same path.

### Install as a phone app

Sanguity installs to a phone's home screen with its own icon: **Add to Home Screen** in Safari's share menu on
iPhone, or **Install app** in Chrome's menu on Android. Like passkeys, this needs **HTTPS** (or `http://localhost`):
browsers don't install from, or run the offline part at, a plain-HTTP address. The app offers it too: an
**Install app** button in the header when the browser can install it (Chrome, Edge, Samsung Internet), and an
**Install on this device** card under **Settings → You → This device** with the steps for iPhone and iPad, or a link to your HTTPS
address (from `PUBLIC_ORIGINS`) when the page was opened over plain HTTP.

Installed, it opens without a connection, but by default shows no records then: the app's pages are kept on the
phone, its records aren't. **Settings → You → This device → Offline records on this device** keeps a copy of the last profile you opened,
read-only offline with the time it was loaded; a record's details (a result's values, a claim's lines) are in it once
you've opened that record on the phone. That copy is outside Sanguity's encryption at rest, so anyone who can
use the phone unlocked could read it. It never includes documents or other profiles, and it's deleted when you sign
out, when your sign-in ends (even if the phone stays offline), and when you turn the option off. Leave it off on a
shared phone.

## Backup and restore

Health records are worth more than uptime: keep copies off this machine.

**What to back up**

| What | Where | How |
|---|---|---|
| Accounts, profiles, records as loaded, the server's settings (those saved in the app and `server-settings.json`, with built-in HTTPS's certificate and key), and the phone and watch data | `DATA_DIR` (default `./data`) and `WATCH_DIR` (default `./watch-data`) | `docker compose exec app python -m server.manage backup` writes one checked archive to `BACKUP_DIR` (default `./backups`), safe while the app runs and phones upload; `--keep 14` keeps the newest 14 |
| Your original exports | `RECORDS_DIR` | copy them; Sanguity only reads them |
| Secrets and configuration | `auth/`, `.env`, `sources.json`, `corrections.json` (the app's own settings are in the backup) | copy them; keep `auth/data_key` somewhere other than the backups (see below) |

**In the app** (**Settings → Install → Backups**, for admins): when the newest backup was made, its size and the folder it went to, with a
warning when it's late (on every Install group, beside Backups in the sidebar and beside Settings in your menu). **Back up now** makes one in the
background. The schedule (off, daily or weekly) has the app make one when the newest is a day or a week old, and
keeps the newest N, deleting older `sanguity-backup-*.tar.gz` files from the folder and nothing else. **Check a
backup** restores one into a temporary folder beside it, compares it with what its manifest says it holds (every
file's checksum, the database's row counts, that this install's key opens it, that every journal photo, uploaded file
and document the database names is in it), says whether it's good, and deletes
the copy; the live data isn't touched. The backups go to `BACKUP_DIR`, so copy that folder off this machine too. The
row counts are sealed with the encryption key: a backup made where the key file can't be read (a cron job without it)
is written without them and without its seal, says so, and Check a backup reports it as not good.
A backup is sealed with the encryption key, so Check a backup and a restore notice when it isn't as it was made. A backup
made by 0.3.7 or an earlier version has no seal: Check says it can't tell whether it was changed, and a restore asks you to
type yes (`--unsealed` answers it in a script). A backup a later version made without one (the key couldn't be read, or a
development copy made it before backups were sealed) is not good: Check says so, a restore says so before it asks, and the
way to put it right is a new backup. The one-click update's own way back takes only a sealed backup, as every backup the
update makes is.

**The phone and watch data** (#227) is in every backup: for each profile, the watch receiver's database (`watch.db`,
copied as the receiver last saved it, still encrypted) and every upload it archived (`raw/`), so readings that came
after its last save are there too, and folded in when it starts after a restore. Its summaries (`public/`) and
`keys/` aren't copied: they're made again from the database and the app's. The app reads `WATCH_DIR` read-only for
this and never writes it, except `keys/`; **Settings → Install → Backups** says what the next backup takes, and when the receiver
last saved. An install whose compose file is older doesn't show the app the receiver's folder: add the read-only
line to the `app` service (`- ${WATCH_DIR:-./watch-data}:/srv/watch-store:ro` and `SANGUITY_WATCH_STORE: /srv/watch-store`
in `compose.yaml`; `- ${WATCH_DIR:-./watch-data}:/watch:ro` in place of the `/watch/public` line in `compose.release.yaml`),
or copy `WATCH_DIR`'s `watch.db`, `profiles/` and `raw/` yourself. Installs without a phone have nothing there and
nothing changes. A backup can't be rewritten: what's deleted later, cycle records included (#183), stays in the
backups made before until they're deleted.

Or run the backup from cron on the host (on TrueNAS: **System > Advanced > Cron Jobs**); Settings → Install → Backups shows these
too, and warns when the newest is over a week old:

```sh
0 3 * * * cd /path/to/sanguity && docker compose exec -T app python -m server.manage backup --keep 14
```

ZFS snapshots of these folders are fine too: SQLite recovers from a snapshot as from a power cut. The archive is
still worth having, since it can be checked (`python -m server.manage verify FILE`, or `check FILE` to restore it
into a temporary folder as Settings → Install → Backups does) and copied anywhere.

**Restore** with the app stopped; the data it replaces is moved to `DATA_DIR/before-restore-<time>/` (none is made when there was nothing to replace), and a backup
from an older version is upgraded when the app starts. That folder may hold profiles deleted since, so the app deletes
it 30 days after the restore (`RESTORE_KEEP_DAYS` on the app), and **Settings → Install → Backups** lists it with a **Delete now**;
no backup includes it:

```sh
docker compose stop app web receiver
docker compose run --rm --no-deps app python -m server.manage restore /backups/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz
docker compose up -d
```

**A restore brings back records only.** Who may get in stays as it is now, taken from the database being replaced:
accounts and their passwords, passkeys and two-factor sign-in, who may see each profile, share links, calendar feeds
and phone upload secrets, so a link revoked, a member removed or a password changed after the backup was made stays so.
Each profile's cycle tracking stays as it is now too,
on or off: where it's off now, or its cycle records were deleted after the backup was made, the cycle records the
backup holds aren't brought back (the watch receiver deletes its copy when it starts). So do the server's own
settings saved in the app: those on **Settings → Install → General**, any other install-wide setting, the
backup schedule and how many backups it keeps, and those that need a restart (`server-settings.json`) with built-in
HTTPS's certificate and key (the backup holds them, the key sealed with the data key, but leaves today's in place). Everyone is signed out. A profile deleted since comes back with nobody given access to it (an admin gives it an
owner under **Settings → Install → Accounts and sign-in**, Profiles without an owner), and one made since isn't in the backup (its records are
in the `before-restore-<time>/` folder); the restore names both. With no database to replace (a new machine, disaster
recovery), one that can't be read (damaged: it's kept with what was replaced) or one of another install, all of it
comes from the backup as it was then (the server's settings saved in the app too, which the restore names), and the restore says so: check the accounts and each profile's sharing before
you share the address again. With no database to replace, the backup's `server-settings.json`, certificate and key
are put back too, each where the data folder has none (one that's there is kept), and the restore names them.

The phone and watch data goes to `WATCH_DIR/keys/restore/` (the one folder of the receiver's the app may write), and
the receiver puts it back when it starts, moving what it had to `WATCH_DIR/before-restore-<time>/`, which it deletes
30 days later (`RESTORE_KEEP_DAYS` on the receiver; it may hold a profile deleted since); if the receiver
was left running, `docker compose restart receiver`. On the all-in-one container (Unraid), stop it, run the restore
in a container of its own with the same folders, and start it again (Unraid's default folders here; the backup must be
readable by the app's user, as its own backups are):

```sh
docker stop Sanguity
docker run --rm -it -v /mnt/user/appdata/sanguity/data:/data -v /mnt/user/appdata/sanguity-key:/run/secrets/sanguity \
  -v /mnt/user/appdata/sanguity/backups:/backups -v /mnt/user/appdata/sanguity/watch:/watch ghcr.io/sanguity/sanguity \
  python3 -m server.manage restore /backups/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz
docker start Sanguity
```

**Restoring on CasaOS:** stop Sanguity from its menu on the dashboard, then in a terminal on the server, as root, with the
version the app runs in place of `X.Y.Z`:

```sh
docker run --rm -it -v /DATA/AppData/sanguity/data:/data -v /DATA/AppData/sanguity/key:/run/secrets/sanguity \
  -v /DATA/AppData/sanguity/backups:/backups -v /DATA/AppData/sanguity/watch:/watch ghcr.io/sanguity/sanguity:X.Y.Z \
  python3 -m server.manage restore /backups/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz
```

Then start it from the same menu.

**Restoring on TrueNAS:** the same command in System → Shell (with `sudo`), with the app's own folders in place of CasaOS's:
the Data, Encryption Key, Backups and Watch Data storage. To see where those are, run this while the app is running (the
name as in [Running a command](#running-a-command-on-each-kind-of-install)):

```sh
sudo docker inspect --format '{{range .Mounts}}{{.Destination}} is {{.Source}}{{println}}{{end}}' ix-sanguity-app-1
```

Then stop Sanguity under Apps, run the restore, and start it again.

The image starts as root; a `server.manage` command run as root becomes the data folder's owner (`PUID:PGID`) first,
and says so, so what it writes is the app's to open (#1538). On a new machine, start the container once before the
restore (its setup makes the folders and hands them to `PUID:PGID`), then stop it: with a data folder that's root's or
not there yet, the restore runs as root, says so, and leaves files the app can't open.
A backup from before #227 has no phone and watch data, and the receiver's
is left as it is, but for a profile today's data and the backup give the same number to while they are two people: the
receiver moves today's one's phone and watch data to `before-restore-<time>/` as it starts (a second restore before
then still asks it to). Where the app can't write `WATCH_DIR/keys/`, the restore leaves the phone and watch data in
`DATA_DIR/watch-restored-<time>/` and says how to move it in by hand; **Settings → Install → Backups** lists it beside the
`before-restore-<time>/` folders, and the app deletes it 30 days after the restore too, or sooner with **Delete now**
(the backup still has it).

**If a restore is cut off** (the power, a full disk, a closed terminal), Sanguity doesn't start on what is left, which may
be only part of the data: its log says so and names the `before-restore-<time>/` folder that holds what was here, which
nothing deletes meanwhile. With the app stopped, run the same restore again, which first puts back what was here, or only
go back to how it was before:

```sh
docker compose stop app web receiver
docker compose run --rm --no-deps app python -m server.manage restore --put-back
docker compose up -d
```

On Unraid:

```sh
docker stop Sanguity
docker run --rm -it -v /mnt/user/appdata/sanguity/data:/data -v /mnt/user/appdata/sanguity-key:/run/secrets/sanguity \
  -v /mnt/user/appdata/sanguity/backups:/backups -v /mnt/user/appdata/sanguity/watch:/watch ghcr.io/sanguity/sanguity \
  python3 -m server.manage restore --put-back
docker start Sanguity
```

On TrueNAS, stop Sanguity under Apps, run that `docker run` command in System → Shell (with `sudo`) with the app's own Data,
Encryption Key, Backups and Watch Data folders and the version it runs (`ghcr.io/sanguity/sanguity:X.Y.Z`), then start it again.

**Loading an export into a profile** (`server.manage import`, with the zip in the backups folder and the profile's number
from `server.manage list`) can't be undone, so make a backup first (`server.manage backup`).

- **Replaced:** every record imported, synced or typed in on the import page, with its documents (those added on
  Documents too) and, at the app's next start, the files uploaded for them; and the profile's settings, when the import has a `settings.json`,
  as an export does.
- **Kept, with the export's added:** the journal, the medication log, reminders and medicines you added, corrections, and
  what you entered on Costs, in family history, insurance, follow-ups, records requests, appeals and visit prep.
- **Not touched:** who has access, share links, and what the phone and watch receiver holds.

When the profile has records, documents or settings of its own, the command says so and asks for a typed yes; `--yes`
answers for it in a script, where nobody can type:

```sh
docker compose exec app python -m server.manage import N /backups/EXPORT.zip
docker exec -it -u 99:100 Sanguity python3 -m server.manage import N /backups/EXPORT.zip   # Unraid
sudo docker exec -it ix-sanguity-app-1 python3 -m server.manage import N /backups/EXPORT.zip   # TrueNAS (docker ps has the name)
```

**Restoring on another machine** needs the `auth/data_key` the backup was made with: put it in place first. With off-site copies, `recover-offsite` puts the key in place (Off-site copies → Recovering on a new machine).
A restore checks the key opens the backup, by a sealed file in it or, when it has none, by its database, and refuses before replacing anything if it doesn't.

### Off-site copies

**Settings → Install → Backups → Off-site copies** (admins) sends a copy of every backup to storage you choose:
S3-compatible storage (Backblaze B2, Cloudflare R2, Amazon S3, Wasabi or MinIO), or a WebDAV folder (Nextcloud,
ownCloud, a NAS; [below](#a-webdav-folder)). Each copy is encrypted again before it leaves, with a
key made from this install's own, so the storage sees only file names (the backup's date and time), sizes and when
they arrived. Off-site copies hold every profile on the server. The storage's address is the one host this contacts,
listed under Outside connections, Off-site backups, whose switch turns it off.

- **Setting up** takes three steps. *Where:* for S3, the storage's address alone (like `https://s3.us-west-004.backblazeb2.com`;
  `auto` as the region for Cloudflare R2), the bucket, a folder within it, and an access key. **Test connection**
  writes, lists and reads a small test file, deletes it too (unless “My storage does” is chosen), and says whether
  the bucket has object lock, or that it couldn't tell (Sanguity then won't lock copies there); nothing is saved
  until a test of those values has passed (a test with "My storage does" counts only for saving that). For WebDAV,
  the folder's URL, a folder within it, a user name and a password. An S3
  key needs permission to write, list, read and delete in that folder, or no
  permission to delete with "My storage does" (below). *The recovery phrase:* ten words that get the key back
  if this server is lost (or keep the key file yourself instead, below). *How often and how long:* below. **Start
  sending** asks you to confirm it's you, then sends the newest backup at once.
- **The recovery phrase or the key file.** Your backups open only with this install's key. With the phrase (the
  default), the key is kept at the storage in a key envelope that only the phrase opens; write the words down, or
  print or download the recovery sheet, and keep them somewhere other than this server. The page asks for two of
  them back before it keeps the phrase, and never shows it again. **New recovery phrase** makes another; once it's
  confirmed, the key envelope is written under it and this server keeps only the new one. Envelopes the storage still
  holds under the old phrase (still locked, older versions the storage keeps, or any with “My storage does”) open with
  the old phrase until they're deleted. Choosing to keep the key file yourself first deletes this server's key
  envelopes from the storage, then forgets the phrase. Until the deleting has finished the phrase stays kept, the card
  says so, and it's tried again every hour; any envelope that is still locked, or left because the storage deletes
  old copies itself, is named on the card with the reason, tried again at each look, and still opens with the old phrase
  until it is gone. Once none is left, the key file is the only way to open the copies. If the storage can't be reached
  any more, **Change where** is allowed after that, and the card says the envelopes stay at the earlier place. If someone may hold both an envelope and the words, rotate the key (below, Rotate the key).
- **How often and how long.** Every backup, or the newest once a day or once a week; the newest of each of the last
  7 days, 4 weeks and 12 months are kept (each count can be changed). **Who deletes old copies:** Sanguity, or "My
  storage does", where Sanguity never deletes a copy there: set a lifecycle rule at the storage and give Sanguity a
  key without permission to delete in a bucket that keeps older versions (such a key can still write over a copy),
  which keeps copies safe even from someone who takes over this server (S3; for WebDAV, below). **Lock each
  copy for (days):** object lock, on a bucket made with it on (S3 only); a locked copy can't be deleted by anyone
  until its lock ends.
- **Checks.** Monthly by default (or weekly, or never), the newest copy is downloaded and test-restored into a
  temporary folder; **Check** beside a copy does it now. **Bring back** puts a copy back as a backup on this server.
  The card says when a send failed, a check found a copy not good, or a copy has gone from the storage, and
  "late" shows beside Backups in the sidebar.
- **Turning off** keeps the copies, the storage's sign-in and the phrase, so turning on again carries on (the copies stay at that
  storage, named in the dialog, and Sanguity no longer deletes old ones there); or deletes
  every copy and this server's key envelopes there, except what's still locked, and forgets both (not offered with "My
  storage does"). Locked copies and envelopes stay until their lock ends, and the card says how many are left. **Change where** doesn't delete what is at the
  earlier place either: the page says how many copies are still there, and the delete-a-profile dialog says records stay in them
  until they're deleted at that storage. Where the storage keeps older
  versions of files (Backblaze B2 does unless told not to), a deleted copy or key envelope stays there as an older version
  until the storage's own rule removes it.

#### Settings by provider

[docs/off-site-storage.md](docs/off-site-storage.md) has the address, the permissions and the deletion rule for Amazon S3,
Backblaze B2, Cloudflare R2, Hetzner Storage Box, Nextcloud and Wasabi, taken from the provider's own pages.
Sanguity's tests recover a server from copies in MinIO; none of the providers has been tried yet. So after setting up,
press **Check** on the first copy, which downloads it and test-restores it.
They're listed because people use them. Sanguity has no tie to any of them.

#### A WebDAV folder

- **Address:** the folder's own URL, like `https://cloud.example.com/remote.php/dav/files/alice` (Nextcloud: Files →
  Files settings shows it as WebDAV), and a folder within it (`sanguity`), made if it isn't there. `http://` works only for a
  server on your local network. Give Sanguity a folder of its own: one with thousands of other
  files can't be listed.
- **Sign-in:** a user name and a password. On Nextcloud and ownCloud make an app password for it (in its own security settings),
  so it can be revoked on its own and works with two-factor sign-in.
- **What the server must allow:** creating, listing, reading, renaming and deleting files, and saying when each was last
  changed. Each file goes up under a temporary name (`sanguity-sending-….sge`), its size is checked, and it's renamed
  once it's whole, so an upload cut short never replaces a good copy. **Test connection** tries each of these, but with a
  small file.
- **Upload size limit:** each copy is sent as one upload. The server, and any reverse proxy before it, must take a file as
  large as your largest backup, and wait long enough for it (nginx: `client_max_body_size` and its timeouts; for
  Nextcloud, PHP's and the web server's time limits). A refused or broken upload is said on the card.
- **No object lock:** WebDAV has none, so copies can't be locked. With "My storage does" the server needs a rule of its own
  that deletes old copies, and old key envelopes with them. An account that can rename files can usually delete them too, so
  unlike an S3 key without permission to delete in a bucket that keeps older versions, this doesn't protect copies from someone who takes over this server.
- **The trash bin:** what Sanguity deletes on Nextcloud or ownCloud goes to the account's trash bin and counts toward its
  space until it's emptied. That includes key envelopes under an old recovery phrase, which the old phrase still opens:
  after changing the phrase because someone else may have it, empty the trash bin too.
- **A stopped upload:** if this server stops in the middle of one, the temporary file stays there until the next copy
  is sent.

#### Recovering on a new machine

If this server is lost, the off-site copies get your records back on a new machine. You need the storage's sign-in (its
access key ID and secret key, or for WebDAV the password), where the copies are (the recovery sheet: for S3 the address,
region, bucket, folder and addressing; for WebDAV the folder URL, the folder within it and the user name), and either the
recovery phrase or a copy of the key file.

1. Install Sanguity on the new machine as above, but don't create an account. It's fine if it has started once: stop it
   (`docker compose stop app web receiver`).
2. With the key file instead of the phrase, put it at `auth/data_key` first.
3. Run:

   ```sh
   docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite
   ```

4. It asks its questions one at a time: first the kind of storage, `s3` or `webdav`, then what the recovery sheet says for
   it. The secret key or password and the phrase aren't shown as you type. With the phrase, it gets
   the encryption key back from the storage and writes `auth/data_key`: when the data folder holds no records yet, any
   key file there is kept as `auth/data_key.before-recover`; otherwise the keys are added after its own. Then it lists
   the copies, newest first, and brings the one you choose (Enter for the newest) to the backups folder, checked: every
   part is authenticated, and the backup must be the one its name says.
5. Then the restore, as printed:

   ```sh
   docker compose stop app web receiver
   docker compose run --rm --no-deps app python -m server.manage restore /backups/<name>
   docker compose up -d
   ```

**On a release install** the commands are the same; the key file is in `AUTH_DIR` (`./auth` by default).

**Unraid and the all-in-one container**, and **TrueNAS** (its setup step has no network) **and CasaOS**: from the host's
shell, with the app's own folders:

```sh
docker run --rm -it -e PUID=99 -e PGID=100 -v /mnt/user/appdata/sanguity/data:/data \
  -v /mnt/user/appdata/sanguity-key:/run/secrets/sanguity -v /mnt/user/appdata/sanguity/backups:/backups \
  ghcr.io/sanguity/sanguity python3 -I /app/docker/setup.py recover-offsite
```

(Unraid's default folders and user. On CasaOS they're `/DATA/AppData/sanguity/data`, `…/key` and `…/backups`; on TrueNAS,
the Data, Key and Backups storage set in the app, and its user and group.) Then restore as **Restore** above says for
that install.

**Behind an outbound proxy:** add `-e HTTPS_PROXY=http://proxy.lan:3128` (or `--proxy …` after the command). The app's
own proxy setting is in the database, which isn't there yet.

**Afterwards.** The restore brings back the off-site settings, so the new server carries on sending to the same storage.
It counts as another install there: with the recovery phrase, nothing is sent until you make a new one (**Settings →
Install → Backups → Off-site copies → New recovery phrase**), and until the old server's last key envelope is 7 days old
the card says another Sanguity uses the folder and deletes nothing there. If the old server comes back, give one of
them another folder. If the copy was made before off-site copies were set up, set them up again: they're off.

### Encryption at rest

The setup service makes a key on first start, `auth/data_key`, and the app encrypts with it everything it keeps in
`DATA_DIR`: each profile's documents and uploaded files, the setup build, and the database fields that hold the records
themselves, settings that name labs, document names, activity details and two-factor secrets, and the pepper that password and recovery-code hashes are
made with. The watch receiver encrypts what it keeps in `WATCH_DIR`
with the same key: its archive of uploads (`raw/`), its database (`watch.db`, a sealed snapshot of the copy it keeps
in memory) and the daily summary the app shows. An existing install is encrypted on its first start after
updating. The key is mounted read-only into the app and the receiver, and is never in `DATA_DIR`, `WATCH_DIR` or a
backup.

- **Back up the key file on its own** (a password manager, a USB stick in a drawer). Without it the data and every
  backup are unreadable, and nobody can recover them, or sign in: passwords are checked with the pepper it unlocks. With it, a stolen backup is as readable as without encryption,
  so keep the two apart.
- **Keeping the key elsewhere:** the app and the receiver read whatever file `SANGUITY_KEY_FILE` names, so it can be
  a Docker or Podman secret (`/run/secrets/<name>`), a systemd credential (`$CREDENTIALS_DIRECTORY/<name>`) or a
  file on another encrypted disk. Make the key once with the setup service, move it there, and point
  `SANGUITY_KEY_FILE` at it for both services in a `compose.override.yaml`. The key is still read into the app's
  memory while it runs; Sanguity doesn't use a hardware security module.
- **Not covered:** account and profile names; your original exports in `RECORDS_DIR` (only read, never copied in
  plaintext); downloads from **Export everything** (portable on purpose); the clock time a dose reminder is due, kept for a week to send each reminder once (`notify_sent`), and who asked for reminders, kept until they turn them off or lose access to the profile (taken off it, or their account disabled) (`notify_optins`). A backup's `manifest.json` lists its files
  and their checksums in plain text, and keeps how many rows each table holds sealed.
- **On the host,** what the app keeps in `DATA_DIR` is readable only by the user it runs as (`PUID`): the database
  0600, the folders 0700, an older install's made so at its first start.
- **For a stolen disk or server,** also encrypt the disk, which covers those too: an encrypted ZFS dataset (TrueNAS),
  LUKS (Linux), FileVault (macOS) or BitLocker (Windows). The key file sits in the Sanguity folder, so on a disk that
  isn't encrypted it is next to the data.
- **Rotate the key** (for example after a copy of `auth/` may have leaked):

  ```sh
  docker compose run --rm setup python3 -I /app/docker/setup.py new-key   # adds a new key line to auth/data_key, after its two comment lines and before the old one
  docker compose restart app receiver   # each re-encrypts its files with the new key as it starts
  ```

  When `docker compose logs app receiver` shows both have started, delete the old key (the second key line, after the two comment lines at the top) from `auth/data_key`. Backups made before then still need the old key.
  Off-site copies made before keep working: the key envelope keeps the old key while any of them needs it. If you
  rotated because the key leaked, consider deleting off-site copies made before the rotation (Backups → Off-site
  copies → Delete).
  Passwords and recovery codes keep working: the pepper is re-encrypted with the new key, never changed.
  A backup mirror of the data folder (rsync, rclone, TrueNAS Cloud Sync) should compare files by content for its next
  run (for example `rsync --checksum`): the setup build's files are re-encrypted with their times kept, so their size
  and time don't change.

## Testing a branch beside your real install

`docker/dev-stack.sh` runs a separate test copy from any branch on the same machine: its own compose project
(`sanguity-dev`), ports (8740 and 8741 by default) and folders, so the real install is never touched. Your record
exports and watch summary can be shown read-only; without them it starts empty, as an install does, and offers the
demo profile (a copy set up before that change keeps the demo it started with).

```sh
curl -fsSLO https://raw.githubusercontent.com/sanguity/sanguity/main/docker/dev-stack.sh
sudo bash dev-stack.sh --dir /mnt/POOL/apps/sanguity-dev                       # main, empty (add the demo profile)
sudo bash dev-stack.sh --dir /mnt/POOL/apps/sanguity-dev --branch my-feature   # switch to a branch (also: update)
sudo bash dev-stack.sh --dir /mnt/POOL/apps/sanguity-dev --records /path/to/exports     --watch-public /path/to/watch-data/public --watch-key /path/to/auth/data_key --puid UID --pgid GID   # your data, read-only
```

`--watch-key` is the real install's key file: the watch summary is encrypted with it, so the test copy adds it to
its own key file, after its own key, only to read the summary. With `--watch-public`, the test copy's own receiver
writes where its app doesn't read, so a phone set up with the copy's own secret isn't shown: Phone and watch says the
receiver got an upload this app can't see. With `--records`, put your `sources.json` (and `corrections.json` / `settings.json` if you use them) in the
test copy's `config/` folder. `--down` stops it, `--logs` follows its logs, `--reset` starts it over; `--help`
lists everything.

A branch replaces the code in `--dir/src`, including its `compose.yaml`, so whoever can push that branch decides
what the test copy mounts, publishes and runs. To let a branch supply only code, keep a reviewed copy of
`compose.yaml` outside `--dir/src` and pass `--compose /path/to/compose.yaml`: it is copied over the branch's own
after every checkout, and the script says when the branch's version differs so you can update your copy on
purpose. Either way `--branch` fetches only a branch (or else a tag) of that name, never another ref such as a
pull request's, the script writes its own `compose.override.yaml` in place of any the branch has, and it refuses
to start when a link in the code points outside `src/` (Docker follows links when it mounts those paths).

On TrueNAS the script works without sudo: when Docker isn't reachable it deploys the test copy as a custom app
(it appears on the Apps page and starts with the server), and the setup code is in its `data/setup-code.txt`.
Each run writes the app's definition again, from `--compose`'s file (or the branch's `compose.yaml`) and the
script's options, so a change made in the TrueNAS app editor (such as a different watch folder for one service) is
replaced at the next run: make it in that file instead.
Keep `--dir` private (for example mode 750) when it holds a copy of your records.

## Development

New here? [CONTRIBUTING.md](CONTRIBUTING.md) covers setting up with the demo data, running every test suite as CI
does, writing an importer, the rules the project keeps, and how changes are reviewed.
What's planned is on the [milestones](https://github.com/sanguity/sanguity/milestones); ideas not planned yet are in
[ROADMAP.md](ROADMAP.md).

```sh
pip install --require-hashes -r requirements-dev.txt && playwright install chromium   # exact, hash-checked versions
python3 -I demo/generate.py dev-data/build --watch dev-data/watch    # fictional demo data
SANGUITY_DATA=dev-data SANGUITY_KEY_FILE=dev-keys/data_key SANGUITY_RECORDS=dev-data/records SANGUITY_WATCH_FILE=dev-data/watch/daily.json   SANGUITY_SERVE_STATIC=1 HOST=127.0.0.1 PORT=8000 python3 -m server               # then open http://127.0.0.1:8000/ (setup code in the output)
python3 tests/test_api.py                      # API tests: sign-in, sessions, roles, sharing, documents
python3 tests/test_uploads.py                  # upload tests: roles, refused paths and zips, limits, encryption
python3 -m unittest discover -s tests -p "test_importer*.py"   # importers and their fixtures, build.py output
python3 tests/browser_check.py                 # the same browser check CI runs on every pull request
python3 tests/test_performance.py              # performance budgets on ten years of records (docs/performance.md)
docker compose up -d --build && python3 tests/docker_smoke.py --code <setup code from docker compose logs app>
                                               # the whole install through nginx, as CI does too
```

```
compose.yaml        setup (one-shot), app (the API), web (nginx) and receiver services, built from this checkout
compose.release.yaml The same services on the published image, ghcr.io/sanguity/sanguity (no checkout needed)
CHANGELOG.md        What each release changes, with upgrade notes; release.yml publishes a release from a v* tag
changelog.d/        The next release's changelog entries, a file per change, folded into CHANGELOG.md at the release
docs/release-notes/ A release's overview (X.Y.Z.md): its GitHub release's notes, with the upgrade notes and a link to
                    CHANGELOG.md, when its section is too long for a release page (.github/scripts/changelog.py)
deploy/             Install templates for the TrueNAS, Unraid and CasaOS app catalogs, and deploy/check.py
server/             The API (FastAPI + SQLite): accounts, sessions, profiles, roles, records and documents;
                    its database design, with diagrams, is in docs/database.md
server/importers/   One module per record format, the registry that picks one, shared helpers (docs/importers.md)
requirements.in     The API's dependencies; requirements.txt and requirements-dev.txt are their pinned,
                    hash-checked lock files (regenerate with uv, as requirements.in says; Dependabot proposes
                    updates weekly, and CI checks the locks match)
docker/setup.py     First-run secrets and folders, data rebuilds
docker/allinone.py  The published image's default command: every service in one container (the Unraid template)
docker/dev-stack.sh A test copy from any branch beside a real install (see above)
build.py            Builds a profile's data.json from the exports listed in sources.json (standard-library Python 3)
lab-aliases.json    Canonical lab names, LOINC codes, other spellings that map onto them, the panel each is shown in
                    and Sanguity's name shown for a lab (its "display", #1332; CONTRIBUTING.md says how to add one)
lab-test-pages.json "What is this test?": a plain-language page about each lab, by LOINC code or name (CONTRIBUTING.md
                    says how to add one)
explanations.json   What a lab, panel, unit or word on the page means, in plain words, never what a result means
                    (server/explanations.py checks it; CONTRIBUTING.md says how to add one)
condition-presets.json  Profile → Dashboard's presets by condition: labs by LOINC code, home readings, a guideline
                    each (docs/condition-presets.md says how to add one)
nginx.conf          Web server: the app's pages and security headers; passes /api/ to the app
watch/receiver.py   phone uploads (Life Dashboard / Health Connect or Apple Health, Health Auto Export / Apple Health): archives, folds into SQLite, writes public/daily.json
www/                index.html (markup), css/tokens.css (the font and colour tokens, light and dark, loaded by every page),
                    css/base.css (the fonts, the reset and the one focus ring, loaded by every page next),
                    fonts/ (Inter, with its licence),
                    css/app.css (in cascade layers, its head says which), js/*.js (one plain script per tab, loaded in order),
                    login.html, setup.html (first account), guide.html (getting started: a new profile's first records),
                    help.html (Help, from your menu: what Sanguity is, records in, is my data safe, who to ask),
                    settings.html (Settings: yours, and the install's for admins; account.html and
                    admin.html open their part of it), sharing.html (the profile's page: about it, its settings, its people and how it's shared),
                    sources.html (records coming in: uploads, typing in, the phone, the import history;
                    import.html, connect.html and providers.html open its sections); manifest.webmanifest, icons/ and sw.js (install as a
                    phone app; tools/make_icons.py draws the icons), icons/sprite.svg (the interface's icons, from Lucide:
                    tools/build_sprite.py)
demo/               Fictional demo dataset generator (--big: ten years of records, for the performance budgets)
tools/              anonymise.py (an anonymised copy of an export, to share as a sample: docs/anonymising-exports.md),
                    make_samples.py (the sample imports pack for testers, one zip per importer fixture, into dist/),
                    screenshots.py, make_banner.py (the repository's social preview, with the app beside the wordmark),
                    make_store_assets.py (the app stores' icons, thumbnail and screenshots, into docs/stores/),
                    make_icons.py, build_sprite.py, contrast.py (the colour tokens' contrast: docs/accessibility.md),
                    build_directory.py (the provider directory's lists, on the host), fhir_schema_subset.py (the FHIR R4 schema the FHIR export is checked against:
                    docs/fhir-export.md)
tests/              API and upload tests, a headless browser check (with WCAG 2.2 AA checks: docs/accessibility.md),
                    the performance budgets (docs/performance.md) and a smoke test of the Docker install (all run in CI)
*.example.json      Templates for sources.json and settings.json (a new build-linked profile's first settings;
                    settings are changed in the app); .env.example for .env. corrections.example.json only says
                    what became of corrections.json
```

## License

Sanguity is free software under the [GNU Affero General Public License v3.0](LICENSE). If you run a modified
version for other people, for example as a hosted service, you must offer them its source code.
An [exception](LICENSE-EXCEPTION.md) lets it be published in app stores, with its full source still free to everyone.

The growth charts' tables bundled in `www/js/growth-lms.json` are not Sanguity's own: the CDC's are public domain,
and the WHO's come from the WHO's `anthro` package under the GNU General Public License v3, © World Health
Organization ([docs/growth-charts.md](docs/growth-charts.md)).

The fonts in `www/fonts/` and `tools/fonts/` are not Sanguity's own either, and are under the SIL Open Font License
1.1, each with its licence beside it: [Inter](https://rsms.me/inter/) © 2016 The Inter Project Authors, the app's one
family, and [Source Serif 4](https://github.com/adobe-fonts/source-serif) © 2014–2021 Adobe, with Reserved Font Name
"Source", used only by the tools that draw the wordmark, the banner and the social preview (`tools/fonts/`, not served).
They're the Latin and Latin Extended files of Inter's variable font and the Latin file of Source Serif 4's as
[Fontsource](https://fontsource.org) publishes them (`@fontsource-variable/inter` 5.3.0, and
`@fontsource-variable/source-serif-4` 5.3.1's file with the weight axis only, `wght`), unchanged.

The released image holds [Tesseract](https://github.com/tesseract-ocr/tesseract) and its English data
([tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast)), which read the words in scans, under the Apache License 2.0
(`docker/licenses/tesseract-LICENSE.txt`), and the library Tesseract uses, [Leptonica](http://www.leptonica.org), under a
BSD 2-clause licence. The image's `/app/licenses` has Sanguity's own licence and Tesseract's.

The list of passwords found in public breaches (`server/passwords/common.txt.gz`) is made from
[SecLists](https://github.com/danielmiessler/SecLists), under the MIT License ([its text](server/passwords/README.md)).

The recovery phrase's words in `server/wordlist/eff-large.txt` are the [Electronic Frontier
Foundation](https://www.eff.org/dice)'s large wordlist, unchanged, under the Creative Commons Attribution 3.0 licence.

The interface's icons in `www/icons/sprite.svg` are [Lucide](https://lucide.dev)'s (`lucide-static` 1.67.0), unchanged,
under the ISC License, © 2026 Lucide Icons and Contributors; some of them derive from
[Feather](https://feathericons.com), under the MIT License, © 2013 Cole Bemis. Both licences are in
`www/icons/lucide-LICENSE.txt`, beside the sprite.
