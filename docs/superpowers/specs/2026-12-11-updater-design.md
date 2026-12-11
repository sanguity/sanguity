# One-click update for Docker installs, through an optional updater container (design)

2026-12-11. Issue #1598 (follows #1597, the update notice). One schema step (UPD here: the next free step when it lands). Release 0.4.0.

## 1. Intent and why

**Who it's for.** The admin of a release install run with Docker Compose (`compose.release.yaml`,
`SANGUITY_DEPLOYMENT=release`). Usually this is one person running Sanguity for their household on a NAS or a small
server. They may not be comfortable in a shell, and they are the only person who can update it.

**The problem today.** With **Check for new versions** on, #1597 made the update notice something to act on
(`server/updates.py:1-17`, `www/js/gen-instance.js:58-90`). It shows the Upgrade notes and **Back up now**, then lists
the commands for this kind of install (`server/general.py:77-90`, `UPDATE["release"]`). The admin still has to open a
shell on the host and type three commands, in the right folder:

```sh
docker compose exec app python -m server.manage backup
curl -fsSL -o compose.yaml https://github.com/sanguity/sanguity/releases/latest/download/compose.release.yaml
docker compose pull && docker compose up -d
```

If the admin edited `.env` to set `SANGUITY_VERSION`, they also have to change it, or the old image is pulled again
(README "Updating"). Updates are where self-hosted installs fall behind on security fixes. Each release image also
brings that day's Python and Alpine patches (README "Updating").

**Why it needs a second container.** A container can't replace itself. Pulling an image and recreating the stack
needs the host's Docker socket, which gives root on the host. The app holds every profile's records, so the web app
must never hold that socket. The app container is `read_only`, has `cap_drop: [ALL]` and runs as `PUID`
(`compose.release.yaml:39-84`), and it stays that way.

**What #1598 asks the design to settle:**

1. How the app and the updater talk.
2. What the updater may run.
3. How the updater itself is updated.
4. Whether a rollback needs the database's pre-update copy, given the newer-schema guard (#1215.6, `server/db.py:1502-1504`).

All four are answered in §5.

## 2. Goals, non-goals, anti-goals

**Goals**
- An admin with a fresh "Confirm it's you" presses **Update now** on the update notice. Sanguity then does the
  following:
  1. Downloads the new release.
  2. Takes a backup and checks it.
  3. Restarts on the new version.
  4. Confirms that the new version is healthy, or puts back the old version and the data exactly as it was.
  5. Reports the outcome on the page and in the install's activity log.
- No step needs a shell once the updater is installed. Installing it is one line in `.env` and one command.
- No data is lost and no data is silently changed. A failed update leaves the install as it was before.
- After a one-click update, the compose files on the host match the version that is running. A later plain
  `docker compose up -d` must not go back to the old version.
- The updater updates itself.

**Non-goals**
- TrueNAS, Unraid, CasaOS and the all-in-one container. Each has its own update button, and #1597 points to it.
- A checkout install (`compose.yaml`, `SANGUITY_DEPLOYMENT=compose`). Its update is `git pull` and a build of the
  source, and an updater that ran a build would run whatever code is on the branch. It keeps the manual steps.
- Unattended or scheduled updates (owner decision 1 below).
- Podman, Docker Swarm, Kubernetes, and rootless Docker set up in an unusual way. The socket path can be changed,
  and nothing else is promised.
- Updating to anything but a published release that is newer than the running one. There is no downgrade, no
  branch and no image from another registry.

**Anti-goals.** Any of these makes the feature a failure even if updates succeed:
- The app container gets the Docker socket, any way to the host, or any way to run a command in the updater.
- The updater listens on a network port, or has any network at all.
- A compromised app can make the updater run something other than "update this project to a newer official
  release".
- A failed update leaves the database migrated with the old app unable to start (the newer-schema guard), or loses
  writes made during the update.
- The update edits host files and leaves the stack running something other than what the files say.
- Off by default stops being true. The updater exists only when an admin adds it.

## 3. How it works today

| Piece | Where | What it does now |
|---|---|---|
| The version check | `server/updates.py:79-118` `check()` | Sends one GET to `api.github.com/repos/sanguity/sanguity/releases/latest` through `net.py`, under a permit (`updates.permit`, `:58-59`). It keeps `{latest, url, notes}` in meta `updates.latest`. Off by default (`updates.check`, `server/settings.py:1199`). |
| What the page shows | `server/updates.py:129-136` `state()` | `newer`, the notes, and `how` (`general.update_ways()`). |
| The version this server runs | `server/general.py:163-169` `version()` | Reads `SANGUITY_IMAGE_VERSION` from the image (`docker/app.Dockerfile:59`). |
| How it's deployed | `server/general.py:105-107` | `SANGUITY_DEPLOYMENT`. Set to `release` in `compose.release.yaml:59`. |
| The update notice | `www/js/gen-instance.js:58-90` `giUpdate()` | Shows the notes, "1. Back up" (`bkBackUpNow`), and "2. Update" with the commands. |
| "Updated to X" | `server/updates.py:139-157` | `updated()` and `seen()` (meta `updates.seen`). |
| Backups | `server/backup_jobs.py:215-242` `submit()`, `:302-326` `_backup()`; `server/backup.py:489` `create()`, `:1529` `check()` | One background thread runs one backup or check at a time. |
| Restore | `server/backup.py:1239` `restore()`; `server/manage.py:364-375` | Command line only, with the app stopped. Today's data is moved to `before-restore-<time>/`. With no database to replace, everything comes from the backup (`_ready`, `:1114`). |
| The newer-schema guard | `server/db.py:1502-1504` | An older app stops, writing nothing, on a database that a newer one migrated. |
| Fresh check | `server/main.py:509-514` `fresh()` | A re-confirmation within `REAUTH_MINUTES` is needed for the most powerful admin actions. |
| Admin gate | `server/main.py:489-498` `admin()` | An admin with their own second factor. |
| Health | `server/main.py:2136-2138` `/api/healthz`; the compose healthchecks (`compose.release.yaml:79-84`, `106-111`, `135-140`) | |
| The compose file a release ships | `.github/workflows/release.yml:83-103` | `compose.release.yaml` with `${SANGUITY_VERSION:-X.Y.Z}` written in. It isn't in the image (`docker/app.Dockerfile:51-57` doesn't copy it). |
| The Docker deploy test | `.github/workflows/deploy-test.yml` | (1) A clean install. (2) An upgrade from the previous release with the published compose file: same accounts, schema ≥ before, sign-in works. |
| Images | `release.yml:147-152` | `ghcr.io/sanguity/sanguity` for amd64, arm64 and arm/v7. Nothing is signed. The digest isn't published anywhere. |

The restart path (`Restart now`) stops the app process and lets Docker's `unless-stopped` start it again (README
"Settings that need a restart"). That restarts the same image, so it can't update anything.

## 4. Approaches considered

### A. Watchtower-style: the updater recreates containers through the Engine API
The updater inspects each running container, pulls the new image, then stops, renames and recreates each container
with the same config and the new image. Rollback starts the old container again.
- **For:** it needs no files. It's a well-known pattern.
- **Against:** it doesn't touch `compose.yaml` or `.env`. The files still say the old version (the release compose
  file pins `${SANGUITY_VERSION:-0.4.0}`), so the next `docker compose up -d` the admin runs, or a reboot that
  recreates the stack, starts the old image on a migrated database. The newer-schema guard then stops the app.
  It also can't apply a release's compose changes: new volumes, new environment, a new service.
- **Rejected.** It breaks the "files match what runs" goal, and that failure leaves the app down.

### B. The updater runs `docker compose` against the project's own files, using a one-shot runner container (recommended)
A small updater container watches a mailbox folder. On a valid request it starts a short-lived runner container from
its own image. The runner has the project's folder mounted at the same host path, so the compose file's relative
paths resolve to the right host paths. The runner edits `.env`, and `compose.yaml` if needed, with copies of both kept.
It then runs `docker compose pull`, `docker compose up -d --wait`, and the rollback if that fails. It updates the
updater service last.
- **For:** the files always match what runs, because compose does the work exactly as the README's manual steps
  do. A release's compose changes apply. The runner outlives the updater's own recreation, which answers how the
  updater updates itself. Rollback is the same commands with the old files.
- **Against:** more moving parts: an updater, a runner and a mailbox. Compose's own labels must name the project
  folder, which Compose v2 does (`com.docker.compose.project.working_dir`, `…config_files`, `…environment_file`).

### C. Run the updater on the host (a systemd unit or cron script) instead of in a container
- **For:** no Docker socket in any container.
- **Against:** a host install step per OS, outside Docker, which the target admin can't do on a NAS. It can't be
  shipped in the image or updated with it. It also isn't "one click".
- **Rejected.**

**Recommendation: B.** It is the only approach that keeps the compose files true and gives a rollback that is
exactly the manual one.

### How the app and the updater talk (open question 1)
| Option | For | Against |
|---|---|---|
| A local port on the compose network | Familiar. | The updater would need a network. `web` (internet-facing nginx) and `receiver` (takes phone uploads) are on that network too, so one compromised neighbour could reach it. It needs authentication. A request can't outlive the app being recreated mid-update. |
| A Unix socket in a shared volume | No network. | The app is recreated during the update, so the conversation breaks halfway. Socket permissions across PUID and root are fiddly. |
| **A mailbox folder of small JSON files** (recommended) | No listener and no network: the updater runs with `network_mode: none`. The state survives the app, the updater and the runner being restarted, and that matters because the update restarts all three. Only `app` and `updater` mount it. Easy to test. | Polling, but a 2-second poll is fine for an action taken a few times a year. |

**The mailbox:** `DATA_DIR/updater/`. It follows the precedent of `web` mounting only `DATA_DIR/web` read-only
(`compose.release.yaml`, web volumes). The app sees it as `/data/updater`. The updater mounts only that subfolder,
as `/mailbox`. Backups take only `sanguity.db`, `profiles/`, `build/`, `languages/` and the server's own files
(`backup.py:64`, `CONTENTS`), so the mailbox is never in a backup, and a restore leaves it alone.

## 5. The design

### 5.1 The pieces

```
compose project "sanguity"
  app        (unchanged: no socket)  ── writes request.json, reads status.json ──┐
  web, receiver, setup (unchanged)                                               │  DATA_DIR/updater/
  updater    (profile "updater", off by default)                                 │  (the mailbox)
     network_mode: none, read_only, cap_drop ALL, the Docker socket ─────────────┘
     on a valid request, starts:
  runner     (one-shot, from the updater's own image, auto-removed, network_mode: none,
              the socket + the project folder at its host path + the mailbox)
```

**The updater image.** `ghcr.io/sanguity/sanguity-updater`, with the same tags as the app image. It's built in
`release.yml` from a new `docker/updater.Dockerfile`: pinned `python:3.x-alpine`, plus Alpine's `docker-cli` and
`docker-cli-compose` packages, plus `docker/updater.py` (stdlib only). It's a separate image so the app image never
carries a Docker client (designer's call). It is built for the same three platforms.

**The service in `compose.release.yaml`:**
```yaml
  # (#1598) optional one-click updates: off unless .env sets COMPOSE_PROFILES=updater. The only service given the
  # Docker socket (root on this machine); it has no network and no ports, and only reads and writes DATA_DIR/updater
  updater:
    image: ${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}-updater:${SANGUITY_VERSION:-latest}
    profiles: ["updater"]
    restart: unless-stopped
    user: "0:0"                 # the socket is root's; it hands what it writes in the mailbox to PUID:PGID
    network_mode: none
    read_only: true
    cap_drop: [ALL]
    cap_add: [CHOWN]
    security_opt: ["no-new-privileges:true"]
    tmpfs: [/tmp]
    environment:
      PUID: ${PUID:-1000}
      PGID: ${PGID:-1000}
      SANGUITY_IMAGE: ${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}   # the only repository it will update to
    volumes:
      - ${DOCKER_SOCKET:-/var/run/docker.sock}:/var/run/docker.sock
      - ${DATA_DIR:-./data}/updater:/mailbox
    healthcheck:
      test: ["CMD", "python3", "-I", "/app/updater.py", "alive"]   # its heartbeat file is under 3 minutes old
      interval: 60s
```
Turning it on is container-level, so it belongs in `.env` under the config model. Add
`COMPOSE_PROFILES=updater` to `.env`, then run `docker compose up -d`. `setup` creates `DATA_DIR/updater`, mode
0700, owned by PUID (`docker/setup.py`). `.env.example` documents the line. Settings → Install → General → This
server says whether an updater is answering and, when none is, how to add one.

### 5.2 What the updater may run (open question 2)

The updater has no command channel. It runs one fixed program, and a request can only fill in these values:

| Request field | How it's checked |
|---|---|
| `id` | A UUID. The same id is never run twice. A request more than 10 minutes old is ignored. |
| `to` | Matches `^\d+\.\d+\.\d+$` (no pre-releases) and is strictly newer than the version the running `app` container's image says it is (its label `org.opencontainers.image.version`). Never a downgrade. |
| `digest`, `updater_digest` | `sha256:[0-9a-f]{64}`. Each pulled image's `RepoDigests` must hold it for `$SANGUITY_IMAGE` and `$SANGUITY_IMAGE-updater`, and its version label must equal `to`. Otherwise nothing is changed. |

- The repository comes from the updater's own environment, never from the request.
- The project, its folder, its files and its env file come from the compose labels on the updater's own container
  (`HOSTNAME` → `docker inspect`), never from the request.
- The commands are fixed: `docker compose -p P --project-directory D -f F… --env-file E` followed by one of `pull`,
  `stop app web receiver`, `up -d --wait --wait-timeout 1200`, `up -d --no-deps updater`, `run --rm --no-deps app …`
  (the rollback restore, and reading the schema version), or `exec -T app printenv SANGUITY_IMAGE_VERSION`. The
  runner is started with `docker run --rm --network none` from the updater's own image digest.
- So a compromised app can at most ask for an update to a genuine, newer, official release, which a person could do
  anyway, and only one at a time.

### 5.3 The update, step by step

States are kept in `status.json` (written by the updater and runner) and mirrored to `update_runs` by the app. The
app is the only writer of the database and the activity log.

0. **Ready check.** Every 60 seconds, and at once on a request, the updater writes `heartbeat.json`:
   `{protocol: 1, updater: version, at, project, ready, why_not}`. `ready` is true only when all of these hold:
   - the compose labels name a project folder;
   - that folder's compose file and env file can be read and written;
   - the compose file is the release's;
   - the running app's version can be read.

   `why_not` says, in words, what failed. Examples: "The compose file was changed by hand, so updates are made by
   the steps below." "This install was built from a checkout." "Can't write .env: check its owner."
1. **Request (app).** An admin presses **Update now**. `POST /api/settings/install/updates/apply` checks all of the
   following:
   - the caller is an admin with a fresh check;
   - `deployment() == "release"`;
   - checking for new versions is on and the last check found a newer release, with its digests;
   - the body's `version` equals that newer release;
   - the heartbeat is under 3 minutes old and `ready`;
   - no backup, check or import job is queued or running;
   - no other update run is open;
   - the install isn't in demo mode (#1176).

   If all pass, the app inserts an `update_runs` row (`requested`), logs `update.request`, writes `request.json`
   atomically (temp file and `os.replace`), and returns 202.
2. **Prepare (runner).** The updater starts the runner. The runner:
   - reads the compose labels;
   - pulls both images (the app stays fully usable during the download, which is the long step);
   - checks the digests and version labels;
   - reads `/app/docker/update.json` from the new image (§5.6) and stops with its reason if the release can't be
     one-click updated from this version;
   - reads the new image's `/app/compose.release.yaml` and decides what changes in the files (§5.4).

   It writes `ready_for_backup`. A failure here changes nothing and ends as `failed` with the reason.
3. **Freeze and back up (app).** When the app sees `ready_for_backup`, it sets meta `update.freeze` (the run id and
   time) and queues a backup through `backup_jobs.submit(kind="backup", origin="update")`. Then:
   - **While the freeze is on,** the `guard` middleware (`server/main.py:330`), through the route-policy hook the demo-mode design owns
     (`route_policy`, mode `"updating"`, checked after the sharing listener's mark and demo mode; reviewer), answers every non-GET `/api/` request
     with 503 "Sanguity is updating to 0.4.1. Try again in a few minutes." (`Retry-After: 60`). Only the update's
     own status and cancel routes are let through. Sign-ins wait too, because they write a session.
   - **The background loops pause:** the backup schedule (`run_due`), sync pulls, import jobs and notification
     sends, and every writer thread 0.4.0 adds: the off-site thread (#156), finance fetches (#1164), the OCR
     thread's text and Documents' `sha` backfill, and the refill check (reviewer: one `updater.frozen()` check each,
     tested with the freeze).
   - **After the backup** finishes, the app runs `backup.check()` on it.
   - **If the check is good,** the app writes `backup.json` `{id, name, schema, ok: true}`.
   - **If it isn't,** the app ends the run as `failed` ("The backup before updating didn't check out: …"), lifts the
     freeze, and the runner stops without changing anything.

   The freeze is what makes the rollback lossless: nothing is written between the backup and the stop.
4. **Apply (runner).** The runner:
   - writes `applying`, then runs `docker compose stop app web receiver`;
   - copies `.env` to `.env.before-update-<from>` and `compose.yaml` to `compose.yaml.before-update-<from>` (same
     owner and mode, fsynced);
   - edits the files (§5.4), each written to a temp file, fsynced, then renamed;
   - runs `docker compose up -d --wait --wait-timeout 1200`, which recreates `setup`, `app`, `web` and `receiver`
     on the new image (`setup` runs first, as always), and the app migrates its database as it starts.

   On start the new app reads `status.json`. When the run is its own version, it writes `started.json`
   `{id, version, schema}`.
5. **Verify (runner).** All of these must hold:
   - `--wait` succeeded, so every service is healthy;
   - `exec app printenv SANGUITY_IMAGE_VERSION` equals `to`;
   - `started.json` names `to`.

   The runner then writes `done`.
6. **Self-update (runner).** The runner runs `docker compose up -d --no-deps updater`, which recreates the updater on
   its new tag, and exits. This answers open question 3: the runner is a separate container, so it isn't stopped
   when the updater is recreated, and the updater goes last so that a broken new updater can't break the app's
   update. If the new updater doesn't send a heartbeat within 5 minutes, the page says "The updater isn't
   answering: `docker compose logs updater`". The app is updated either way.
7. **Finish (app).** At start-up and on every status poll, the app reads `status.json` and:
   - ends the `update_runs` row;
   - logs `update.done {from, to, backup}` (actor "updater");
   - lifts any freeze left in the restored or migrated database;
   - shows "Updated to 0.4.1" (`updates.seen` flow).

   The mailbox's run files are deleted 7 days after a run ends. `status.json` keeps only the last run.

**Cancel.** Until step 4 begins, an admin can press **Cancel** (fresh check). The app writes `cancel.json`, the
runner stops before the stop step, and the freeze lifts. After step 4 begins, Cancel is gone and the page says why.

**Timeouts.**
- No heartbeat or status change for 15 minutes before `applying`: the app lifts the freeze and fails the run ("The
  updater stopped answering. Nothing was changed.").
- After `applying`, the app is down, and the runner owns the outcome.

### 5.4 The files on the host

- **`.env`.** The runner sets `SANGUITY_VERSION=<to>`: it replaces the existing line in place, or appends one with a
  comment. Every other byte stays as it was, including comments, order, CRLF, mode and owner. The line is added
  even when it was absent, so the version doesn't depend on the compose file's default.
- **`compose.yaml`** (the file the labels name). The runner normalizes the old image's `/app/compose.release.yaml`
  and the host file by turning `${SANGUITY_VERSION:-X}` into a placeholder and line endings into LF. Then:
  - The host file equals the old release's and the new release's compose differs: the host file is replaced by the
    new release's, with `${SANGUITY_VERSION:-<to>}` written in, as the release asset is.
  - The new release's compose is unchanged: the file is left alone.
  - The host file was edited by hand and the new release changes the compose file: refused at step 0 (`why_not`)
    with the manual steps shown. A blind merge could undo the admin's own edits, such as the HTTPS port lines.
    (Designer's call.)
- `compose.override.yaml` and any other files the labels list are never touched. Compose applies them as before.

### 5.5 Rollback, and the newer-schema guard (open question 4)

**Yes, a rollback needs the pre-update copy whenever the new app has started.** The old app stops on a database the
new one migrated (`server/db.py:1502-1504`), and a release can also change stored data at start-up without a schema
step (README "Updating"). So:

- **A failure before step 4** (pull, digests, policy, backup): nothing changed. The run is `failed`, the freeze is
  lifted, and the old containers were never stopped.
- **A failure at or after step 4:** the runner runs the rollback, which writes `rolling_back`:
  1. Stop `app web receiver`.
  2. Put back `.env` and `compose.yaml` from the `before-update` copies.
  3. Check whether any new container was created. If so, restore the pre-update backup with the old image:
     `docker compose run --rm --no-deps app python -m server.manage restore --rollback /backups/<name> --yes`.
  4. Run `docker compose up -d --wait`.
  5. Verify the old version, as in step 5.
  6. Write `rolled_back` with the reason: which step failed, and the last 20 lines of the failing service's log with
     every line passed through a filter that drops anything that isn't the app's own log format, so no secret or
     environment is copied.

  The old app, on start, finishes the run as in step 7 and logs `update.rollback {from, to, why}`.
- **`restore --rollback`** (new in `server/manage.py` and `backup.restore`; it ships in 0.4.0, the first version that
  can be updated this way). Unlike a normal restore:
  - It moves the whole of today's (newer) data aside to `before-restore-<time>/`, as now (kept 30 days).
  - It then restores the backup as disaster recovery does (`_ready`, no database to keep access from). That is
    correct here because the freeze guaranteed nothing changed since the backup, and it avoids merging access tables
    from a database at a newer schema than the code doing the restore.
  - It refuses unless the backup's name matches the `update_runs` row in the backup's own database, which is in
    state `requested` or later with that backup recorded, so it can't be used as a general restore that skips the
    access merge.
  - It logs one `backup.restore` entry with `{rollback: run}`, as every restore does (`backup.py:1349-1353`).
- **Everyone is signed out** after a rollback, as after any restore, and the message says so. A rollback that
  happens before any new container started doesn't restore, so nobody is signed out.
- **If the rollback itself fails:** the runner writes `stuck` with the exact commands to finish by hand: the restore
  line and `up -d` with the old files. It also writes `DATA_DIR/updater/WHAT-HAPPENED.txt`, because the page may be
  down, and prints the same to `docker compose logs updater`. It never retries in a loop.

**Interrupted runs** (a host reboot or Docker restarting mid-update). When the updater starts and finds a run in
`applying` or `rolling_back` with no runner alive, it starts a runner in recovery mode:
- If the stack is healthy and runs `to`, the run is `done`.
- If the stack is healthy and runs `from` with the old files in place, the run is `rolled_back`.
- Otherwise it rolls back, as above.

This is deterministic, because the state and the file copies are on disk.

### 5.6 Release plumbing
- **The app image also carries** `/app/compose.release.yaml` (with the version written in, as the release asset is)
  and `/app/docker/update.json`, a release's policy: `{"one_click_from": "0.4.0", "manual_steps": false}`.
  `manual_steps: true` is set when a release's Upgrade notes ask for something by hand. `deploy/check.py` checks
  that the file exists and that `manual_steps` is true whenever the release's notes have an Upgrade notes section
  with an imperative step. To keep it simple, the release author sets it, and `changelog.py check` fails when Upgrade
  notes exist and `update.json` wasn't touched in that release (designer's call).
- **`release.yml`** builds and pushes `sanguity-updater` next to the app image. After both are pushed, and before the
  draft is published, it appends this to the release body:
  ```
  Image digests (one-click update): app sha256:…  updater sha256:…
  ```
  A digest is that of the multi-platform index.
- **`updates.check()`** reads both digests from the body, which it already fetches, with a strict regex, and keeps
  them in `updates.latest`. There is no new host and no new request. A release without them shows no **Update now**,
  only the manual steps.
- **The packages.** `ghcr.io/sanguity/sanguity-updater` must be made public, like the app's package (deploy/README).

### 5.7 Data (step UPD)

```sql
-- version UPD (the next free step): one-click updates through the updater (#1598): one row per update asked for, and how it went
CREATE TABLE update_runs(
    id INTEGER PRIMARY KEY,
    run TEXT NOT NULL UNIQUE,                 -- the mailbox request's id (a UUID)
    from_version TEXT NOT NULL, to_version TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('requested', 'preparing', 'backing_up', 'applying', 'rolling_back',
                                        'done', 'rolled_back', 'failed', 'cancelled', 'stuck')),
    stage TEXT,                               -- in words, for the page
    backup TEXT,                              -- the pre-update backup's file name in BACKUP_DIR
    message TEXT,                             -- why it failed or rolled back (no secrets, no environment)
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_name TEXT NOT NULL,
    created INTEGER NOT NULL, finished INTEGER);
```
- Meta `update.freeze` holds `{run, at}` while the freeze is on. `backup_runs.origin` needs `'update'`. That is a
  table rebuild of `backup_runs` in the same step UPD, copying every row, with `origin` CHECK `('manual', 'schedule',
  'update')`.
- Nothing here is health information, so nothing is sealed. The newest 50 rows are kept.
- `docs/database.md` gets a section "Updates (install-wide)".
- A normal restore of an older backup copies today's `update_runs` rows into the restored database, so the update
  history isn't lost. It is done the same way `_keep_access` copies today's activity entries (`backup.py:1076`,
  #1522). A `--rollback` restore doesn't need this, because the backup already holds the run's row.

### 5.8 Server routes and roles
Every route is admin only (`main.admin`), passes the CSRF guard, and is never on the sharing-only port (#1339).

| Route | Fresh? | What it does |
|---|---|---|
| `GET /api/settings/install/updates/oneclick` | no | `{available, why_not, updater: {version, seen, ready} or null, run: latest update_runs row, freeze}`. Also included in `GET …/instance` so the page needs one call. |
| `POST /api/settings/install/updates/apply` `{"version"}` | yes | As in §5.3 step 1. 202 `{"run"}`. 409 while another run, backup or import is open. 400 when the version isn't the newer one found. 403 `reauth_required`. |
| `POST /api/settings/install/updates/cancel` | yes | Only before `applying`. |
| `GET /api/settings/install/updates/run` | no | The run's state. Passes the freeze. |

The app side is `server/updater.py`: reading the mailbox, the request, the freeze, finishing runs at start-up, and
pruning. It has no Docker and no network. `tests/test_outside.py`'s import check stays as it is: the app module
reads and writes files only.

### 5.9 What a person sees

**Install → General → This server, update notice, "2. Update"** (release install, updater ready):
```
2. Update
  [ Update now ]   Sanguity downloads 0.4.1, backs up and checks the backup, restarts on 0.4.1, and checks it
                   started. If it doesn't, it goes back to 0.4.0 and your data as it was before.
                   Sanguity is unavailable for a few minutes. Anything being typed elsewhere won't be saved.
  ▸ Or update by hand (the steps for a release install)
```
**Update now** asks for "Confirm it's you" if the check isn't fresh, then shows a dialog:
"Update to Sanguity 0.4.1? Everyone using Sanguity will see 'Updating' for a few minutes. [Update] [Not now]".

**Progress** (a list with each step's state, in an `aria-live="polite"` region; focus moves to its heading):
```
Updating to Sanguity 0.4.1
  ✓ Downloaded 0.4.1
  ✓ Backed up and checked (sanguity-backup-20261211-031500.tar.gz)
  … Restarting on 0.4.1. This page comes back by itself.          [Cancel] (only before this step)
```
While the app is down, the page polls `/api/healthz` every 5 seconds and says "Waiting for Sanguity to start
again…", and after 20 minutes "This is taking longer than expected. `docker compose logs updater` says where it is."
When it is back, the page reloads, and the existing "Updated to 0.4.1" notice appears.

**Rolled back** (a `.msg bad` box at the top of This server, shown to admins until dismissed):
"The update to 0.4.1 didn't start properly, so Sanguity went back to 0.4.0 and your data as it was just before the
update. Everyone was signed out. What went wrong: the app didn't answer its health check within 20 minutes. The
backup from before the update is kept: sanguity-backup-20261211-031500.tar.gz."

**Stuck:** "The update to 0.4.1 failed and so did going back. Sanguity may not be running as it should. What to do:
<the commands>." The same text is in `WHAT-HAPPENED.txt`.

**No updater, release install:** under the manual steps, a hint: "Or update from here with one click: add the
optional updater (README, One-click updates)."

**Updater not ready:** "One-click update isn't available: <why_not>."

**Everyone else during the freeze:** each page's top bar shows "Sanguity is updating and will be back in a few
minutes. Changes can't be saved until then." (from `/api/me`'s `updating`). Save buttons show the 503 message via
`say()`.

Accessibility: the buttons are real buttons, the progress is a list with text states (not colour or icons alone),
the live region is polite, the dialog is the shared `ask()`, and focus returns to **Update now** on cancel.

### 5.10 Activity log and notifications
- Install activity (account-level), each entry `{from, to}` plus the following:
  - `update.request`, `update.cancel`: by the admin.
  - `update.done` `{backup}`, `update.rollback` `{why}`, `update.fail` `{stage, why}`, `update.stuck`: by actor
    "updater".
- The backup is logged as `backup.create` with origin `update`.
- No push notification. The person who pressed the button is watching. Admins see the result on their next page,
  through the "Updated to" or rolled-back notice.
- Outside connections: the Docker daemon pulls from `ghcr.io`, not Sanguity, but the install should list it.
  `outside.record(db, None, "ghcr.io", "One-click update")` is called when the request is written. `outside.kind_of`
  maps that purpose to the existing `updates` kind (its switch is the update check, which Update now needs anyway),
  so there is no new kind (reviewer: the outside-kinds pattern is owned by the finance design, §5.3).

### 5.11 Implications
- **Backups:** each update makes one backup with origin `update`. It counts against `keep` like any backup, and is
  never pruned while its run is open. Off-site copies (#156) pick it up like any backup.
- **Export everything, deletion, share links:** none. No profile data is involved.
- **Demo mode (#1176):** apply and cancel refuse, and the notice shows the manual steps only.
- **Key rotation:** none. The backup and restore use the key file as they do now. A rotation started but not
  finished (two key lines) is fine.
- **Restore:** `update_runs` is kept as today's. A restore never touches the mailbox.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| The Docker socket is root on the host. | Only `updater` and its one-shot runner mount it. Both run with `network_mode: none`, `read_only`, `cap_drop: [ALL]` (+CHOWN) and `no-new-privileges`. Neither has ports, and both are off unless the admin adds the profile. The app never mounts it, and a test reads `compose.release.yaml` to assert that only `updater` mounts the socket and that `updater` has `network_mode: none`. |
| A compromised app, `web` or `receiver`. | `web` and `receiver` can't reach the mailbox: it isn't mounted in them, and the updater has no network. A compromised app can only write a request whose every field is checked (§5.2): an update to a genuine, newer, official release with a matching digest. It can't name commands, images, mounts, paths or repositories, and it can't downgrade. |
| A tag swapped at the registry. | The digests come from the release body the opt-in check already fetched over TLS. A pull whose digest doesn't match stops before anything is changed. Compose then uses the local tag the runner just checked, with no second pull (`pull_policy` default). |
| A compromised GitHub account or CI. | Out of reach of this design, as for a manual update. Owner decision 2 is whether to also verify build attestations. |
| A malformed mailbox file. | Size cap (16 KB), strict JSON schema, and unknown keys refused. Files are opened with `O_NOFOLLOW` and must be regular files owned by PUID or root. |
| Secrets in `.env` (a notification token, the sign-in provider's secret). | The runner reads `.env` only to edit one line. Copies keep mode and owner. `.env` contents never go to logs, status or the page. |
| Data loss on rollback. | The freeze from backup to stop, a checked backup, and the `restore --rollback` guard. Today's data moved aside is kept 30 days. |
| Partial host-file edits. | Each file is written to a temp file, fsynced and renamed. The copies are made first. Recovery mode is deterministic. |
| Denial of service by repeated requests. | One run at a time. A run needs an admin with a fresh check. The updater ignores a new id within 10 minutes of the last run's end unless that run ended `done`. |
| Privacy. | Nothing about the install is sent anywhere new. The pull is the Docker daemon's, the same as a manual update. |

## 7. Testing

**Unit tests (`tests/test_updater.py`, app side)**
- Roles: viewer, editor and non-admin get 403. An admin without a second factor (multi-account) gets 403. An admin
  whose check isn't fresh gets 403 `reauth_required`. Demo mode is refused.
- Apply is refused with:
  - a non-release deployment;
  - the check off;
  - no newer release;
  - a version that isn't the newer one;
  - no digests;
  - a stale or not-ready heartbeat;
  - a backup or import running;
  - an open run.

  Each case is a 4xx with words, and no `request.json` is written.
- The freeze: with `update.freeze` set, POST, PUT and DELETE to many routes get 503 with `Retry-After`. GETs work.
  The run's status and cancel routes work. The scheduler, sync and job loops skip.
- The backup step: `ready_for_backup` leads to a backup with origin `update`, then a check, then `backup.json`. A
  failed check fails the run, lifts the freeze, and writes no `backup.json`.
- Finishing at start-up: each of `done`, `rolled_back`, `failed`, `stuck` and `cancelled` in `status.json` gives the
  right row, the right activity entry and the freeze lifted. Each is idempotent at a second start.
- The 15-minute timeout lifts the freeze.
- `restore --rollback`: it works with the matching run and backup, and restores everything with today's data moved
  aside. It refuses for another backup, a run that isn't open, or a backup without the row.
- `updates.check` parses both digests and ignores malformed ones.

**Unit tests (`tests/test_updater_container.py`, updater side)** with a fake `docker` on `PATH`. The fake records
argv, returns scripted inspect JSON, labels, RepoDigests and exit codes, and runs against a temp project folder.
- Request validation: a downgrade, a pre-release, a bad digest, a stale request, a repeated id, unknown keys, an
  oversized file, a symlink.
- The command list is exactly as expected for success, failure at each step, rollback, and recovery mode.
- `.env` editing: a line replaced, a line added, comments kept, CRLF kept, mode kept, fsync called (mocked).
- Compose detection: pristine and changed (replaced), pristine and unchanged (left), edited and unchanged (left),
  edited and changed (not ready, with `why_not`).
- `update.json` with `manual_steps` or `one_click_from` above the current version is refused before anything changes.
- A digest mismatch is refused before stop.
- Rollback restores when a new container was created and doesn't when the failure came before `up`.
- Self-update is the last command. A failure there still leaves the run `done`.
- The log filter drops anything that isn't the app's own log format.
- A compose test reads `compose.release.yaml` and asserts that only `updater` mounts a `docker.sock`, with
  `network_mode: none` and `profiles: [updater]`.

**Integration (`check.yml`, a new job `updater`, about 6 minutes)**
- Setup: a local `registry:2`. The release stage is built twice: version 9.0.0 and 9.0.1. `SANGUITY_IMAGE=localhost:5000/sanguity`.
- **Path 1, success:** start 9.0.0 with the updater profile, create an account and a profile, write a request with
  9.0.1's digests into the mailbox, and wait. Expect:
  - version 9.0.1;
  - `.env` saying 9.0.1;
  - the same `manage list`;
  - sign-in works;
  - the updater itself on 9.0.1.
- **Path 2, rollback:** 9.0.2 is built with a schema step whose app exits at start after migrating. Expect:
  - back on 9.0.1 with the original files;
  - the schema number as before;
  - `manage list` the same;
  - `rolled_back` in `status.json`, and `update.rollback` in the activity log.

**deploy-test.yml, step 3** (from 0.4.1 on, when the previous release has an updater): an install of the previous
release with `COMPOSE_PROFILES=updater` is updated by a mailbox request to this release, with the same assertions as
step 2.

**browser_check parts** (with a fixture that writes `heartbeat.json` and scripted `status.json` files):
- The notice shows **Update now** only when ready.
- It shows `why_not` when not ready.
- It shows the "add the updater" hint when there is none.
- **Update now** asks for the fresh check and then the dialog.
- The progress list moves through its states and the live region announces each.
- During the freeze, another account's page shows the top-bar message and a Save shows the 503 text.
- The rolled-back box shows and dismisses.
- axe has no violations on This server in each state.

## 8. Slices (one PR each, in order)

1. **Release plumbing.**
   - Scope: the image carries `compose.release.yaml` and `docker/update.json`. `docker/updater.Dockerfile` with a
     stub `updater.py`. `release.yml` builds and pushes the updater image and writes both digests into the body.
     `updates.check` parses them. `changelog.py` checks `update.json`.
   - Done when the release job's dry run (`act` or a `workflow_dispatch` test tag in a fork) shows both digests in
     the body, and unit tests parse them.
2. **Step UPD and the app side.**
   - Scope: `update_runs` and the `backup_runs.origin` rebuild. `server/updater.py` (mailbox, freeze, finishing
     runs). The routes. The activity entries. `restore --rollback`.
   - Done when the app-side unit tests pass against hand-written mailbox files.
3. **The updater and runner, the success path.**
   - Scope: heartbeat and ready check, request validation, prepare, apply, verify, self-update. The compose service
     in `compose.release.yaml`. `setup.py` makes `DATA_DIR/updater`.
   - Done when the fake-docker tests pass and path 1 of the integration job passes.
4. **Rollback, recovery mode and stuck.**
   - Done when the rollback and recovery fake-docker tests pass and path 2 of the integration job passes.
5. **The page.**
   - Scope: Install → General: Update now, the progress list, rolled back and stuck, the top bar during the freeze,
     the hints. README "One-click updates (optional)". `.env.example`. `docs/database.md`. CHANGELOG.
   - Done when the browser_check parts and axe pass.
6. **deploy-test step 3** (it activates once a released version has the updater).
   - Done when `gh workflow run deploy-test.yml` for the next release passes step 3.

## 9. Owner decisions

1. **Unattended updates?** This changes whether a schedule and a policy UI get built.
   - (a) No: a person always presses the button. **Recommended.** Health data, and the person who reads the Upgrade
     notes should be the one who decides. Patch releases can carry manual steps too.
   - (b) Patch releases on a schedule the admin picks, never minors.
   - (c) Any release on a schedule.

   (b) and (c) add a schedule, an "update window", and notification of the outcome.
2. **How much to trust the image.** This changes CI and the updater.
   - (a) Digests from the release body only (this design). **Recommended for 0.4.0.** It closes tag swaps at the
     registry, adds no dependency, and is the same trust a manual update has.
   - (b) Also publish GitHub build-provenance attestations (`actions/attest-build-provenance`, about 3 lines in
     `release.yml`). People can verify by hand, and the updater doesn't. This is cheap and worth doing either way.
   - (c) Also have the updater verify the attestations (sigstore verification in the updater image, about 15 MB of
     dependencies, plus an online check against GitHub's or Sigstore's transparency log, so the updater would need
     network).

   Pick: (a) + (b).

Designer's calls taken above, listed for review: the separate updater image; the mailbox instead of a socket or port;
edited compose files refused rather than merged; checkout installs excluded; always restoring on a rollback after the
new containers started; the freeze covering sign-ins; `update.json` set by the release author; no push notification.
