# Encrypted off-site backups (design)

2026-12-11. Issue #156 (now in ROADMAP.md, "Services around the app"). One schema step (OFF here: the next free step when it lands). Release 0.4.0.

## 1. Intent and why

**Who it's for.** The admin of any install: Compose, TrueNAS, Unraid, CasaOS or all-in-one. Backups live in the app,
so this feature works the same way on every kind of install. It is for the household whose records sit on one NAS
in one house.

**The problem today.** Backups are good, checked archives, but they land in `BACKUP_DIR` on the same machine
(`server/backup.py:489` `create()`, `server/backup_jobs.py:302-326`). On a default install `./backups` sits next to
`./data` on the same disk. The README says "keep copies off this machine" and "copy that folder off this machine
too" (README "Backup and restore"), then leaves the admin to work out how with rsync, rclone or TrueNAS Cloud Sync.
That leaves three gaps:

1. **Most people don't do it.** A dead disk, a fire or a theft takes the data and every backup with it.
2. **A copied archive is not fully encrypted.** The record fields, uploads, documents and the setup build inside it
   are sealed. Account names, profile names, the database's structure and its plain columns are not, and neither
   is `manifest.json`, which lists every file name and checksum in plain text (README "Encryption at rest",
   "Not covered"; `crypto.py:5-8`). Copying the backups folder to a cloud bucket hands the provider all of that.
3. **The key lives only on the server.** Every backup is useless without `auth/data_key`. The README asks the admin
   to keep the key apart ("a password manager, a USB stick in a drawer"), but nothing checks that they did. If the
   server dies and the key was never copied, the off-site copies are worthless.

## 2. Goals, non-goals, anti-goals

**Goals**
- An admin sets up an off-site target once, on the Backups page. From then on, each backup is encrypted again and
  sent there on a schedule, with retention, without the admin doing anything.
- Targets:
  - S3-compatible object storage (Backblaze B2, Cloudflare R2, Amazon S3, Wasabi, MinIO).
  - SFTP: any SSH server, a NAS, rsync.net or a Hetzner Storage Box.
  - WebDAV: Nextcloud, ownCloud, a NAS or a Storage Box.
- The storage provider sees only opaque blobs, their names (backup times), sizes and upload times.
- **A recovery story that works when the server is gone.** With the storage credentials plus either the key file or
  a recovery phrase, a new machine gets every record back. The setup flow makes sure the admin has saved one of them
  off the server before it starts sending.
- Restore from off-site: bring a copy back to this server as an ordinary local backup, check a copy, and run disaster
  recovery on a new machine.
- Integrity: every copy is verified on upload and checked periodically by downloading and test-restoring it. Missing
  or damaged copies are reported.
- It works through `net.py`: recorded under Outside connections, through the outbound proxy, and with no new way out.

**Non-goals**
- A storage service run by the project (#156's "pricing by storage", ROADMAP "Services around the app"). That is
  owner decision 2. A hosted target would just be one more S3 endpoint in this design.
- rsync as a protocol. An encrypted archive changes completely each time, so rsync's deltas save nothing, and it
  would mean running an external binary outside `net.py`. SFTP covers rsync.net and the Storage Boxes.
- Sanguity-to-Sanguity "backup partner" servers. That would add a new inbound endpoint to every install. A friend's
  NAS with SFTP or WebDAV does the same job.
- Restoring into the live data from the web page. Restoring stays a command-line step with the app stopped
  (`server/routes_backups.py:1-5`, the owner's decision on #917).
- Incremental or deduplicated backups.
- Backing up `RECORDS_DIR`, `.env` or `auth/` themselves. The key is handled by the recovery phrase (§5.3).

**Anti-goals.** Any of these makes the feature a failure even if uploads work:
- A provider, or anyone who steals the bucket, can read a name, a record, a file name, a count or the manifest.
- Off-site copies that nobody can open after the server dies, which happens when the key was lost or never saved.
- The recovery secret is weak enough to guess: a person-chosen passphrase protecting a key stored at the provider.
- The server's credentials can quietly delete every off-site copy, with no option for storage that Sanguity can't
  delete from.
- Health data leaves the server without an admin having set up the target and confirmed it.
- A secret (storage key, password, phrase or data key) reaches a page, a log or the activity log.

## 3. How it works today

| Piece | Where | Notes |
|---|---|---|
| The archive | `server/backup.py:1-58`, `:489-612` `create()` | `sanguity-backup-YYYYMMDD-HHMMSS.tar.gz` holds `sanguity.db` (an online-backup copy), `profiles/`, `build/`, `languages/`, `server/`, `watch/` and `manifest.json`. Fields and files are sealed. The tar, its names and the manifest's file list and checksums are plain. |
| The name pattern | `backup.py:63` `NAME` | The off-site object names derive from it. |
| Verify and check | `backup.py:678` `verify()`, `:1529` `check()` | `check` restores into a temporary folder beside the archive and compares it with the manifest. |
| Prune | `backup.py:614` `prune()`; `backup_jobs.py:313-314` | Keeps the newest `keep` while scheduled. |
| The jobs thread | `backup_jobs.py:37-95`, `:215-326` | One thread, `backup_runs` (schema 28, `db.py:568-583`). `kind` CHECK is `('backup', 'check')`. One run at a time. `late()` drives the sidebar's "late" tag. |
| Routes | `server/routes_backups.py` | Admin only. Fresh check for turning things off or keeping fewer. Everything logged (`backup.*`). |
| Page | `www/js/admin-backups.js` (352 lines), `www/js/gen-backups.js` (Folder and key) | Settings → Install → Backups. |
| Keys | `server/crypto.py:1-30`, `:44-71` `Keyring` | The key file holds base64 keys, one per line. The first encrypts and any of them decrypts. File (`SGE1`), field (`enc:1:`) and stream (`SGS1`) formats all carry a 4-byte key id. `StreamWriter` (`:255`) and `iter_file` (`:325`) handle large files a chunk at a time. |
| Key rotation | README "Rotate the key"; `server/atrest.py:129-170` `seal_everything` | Meta secrets are resealed from a fixed list (`:162-167`). Old backups need the old key line, which the admin is told to delete. |
| Restore keeps today's settings | `backup.py:906-917` `ACCESS_META`, `INSTALL_META` | A restore of an older backup keeps today's install secrets. |
| Secrets in meta | e.g. `server/notify.py:62`, `:131-138` | `crypto.enc(json)` in meta, never given to a page, "can't be read with this install's keys; set it again" on `KeyError_`. |
| The network gateway | `server/net.py:1-35`; `server/outside.py:1-45` | A `Permit(purpose, hosts, record)`. `net.connection()` returns an `http.client` connection, and `net.open_socket()` returns a raw socket through the proxy. `tests/test_outside.py:60-85` fails if any other module imports a network library. |
| Install settings | `server/settings.py` `define(…, scope="install")`, e.g. `:1199`; `install_value()` `:1417` | |
| Recovery from scratch | `docker/setup.py:189-195` (`new-key`); README "Restoring on another machine" | Put the key in place, then `manage restore`. |

## 4. Approaches considered

### Key handling (the heart of it)

**K1. Do nothing new about the key.** Encrypt the outer layer with a key derived from the data key, and tell people
to keep the key file safe, as today.
- For: simplest. One secret.
- Against: it doesn't fix gap 3. The most common disaster, a dead server whose key was never copied, still loses
  everything.

**K2. A person-chosen passphrase encrypts the archives.**
- For: familiar.
- Against: it is weak against the provider's offline guessing. It is a second secret to keep, and the inner data
  still needs the data key, so losing either one loses everything.

**K3. The outer layer uses the data key, plus an optional key escrow under a generated recovery phrase (recommended).**
- Each copy's outer encryption is keyed from the data key (HKDF, domain-separated). The data key file alone always
  recovers everything, as the README already promises.
- Optionally, and on by default (owner decision 1), the install also stores a small "key envelope" at the target:
  every data key a stored copy needs, sealed with a key derived from a **recovery phrase** that Sanguity generates
  (10 words from the EFF large wordlist, 129 bits). The admin writes the phrase down once. With the phrase alone
  (plus storage access) a new machine recovers the key file, then the backups.
- For: two independent ways back, the key file or the phrase, and the phrase is short enough to write on paper. A
  generated 129-bit secret can't be guessed offline. Rotating the phrase rewrites one small object. Rotating the
  data key keeps old copies readable, because the envelope keeps the old key while a copy needs it.
- Against: the provider holds a sealed copy of the key. Someone who gets both the phrase and the storage can read
  everything, which is the same as someone who gets both the key file and a backup today.

**Recommendation: K3.**

### Transport

**T1. Shell out to rclone.**
- For: 50 backends.
- Against: a large external binary and a config file of secrets outside the settings model. It bypasses `net.py`
  (no permit, no Outside connections record, its own proxy handling), which breaks the hard line that nothing leaves
  without going through the gateway.

**T2. Build the three protocols on `net.py` (recommended).**
- S3: Signature V4 over `net.connection()` (`http.client`), about 300 lines.
- WebDAV: `PUT`, `PROPFIND`, `DELETE` and `MKCOL` over `net.connection()`.
- SFTP: `paramiko`, handed a socket from `net.open_socket()` so it never opens its own. This is the one new
  dependency (designer's call). `asyncssh` was considered: it is async-first, and the app's background threads are
  synchronous.

**T3. S3 only.**
- For: smallest.
- Against: it leaves out the SFTP/NAS household, which is the most likely "a friend's or a relative's machine" case.

**Recommendation: T2.**

## 5. The design

### 5.1 What goes off-site, and how it's sealed

For every local backup selected for sending:

1. **Seal.** The backup is streamed into a temp file in `BACKUP_DIR`
   (`.sanguity-offsite-<name>.sge`, removed when done; `clean_leftovers()` also removes stale ones) using the
   existing stream format `SGS1` (`crypto.py:22-26`, `StreamWriter`). The key is
   `K_out = HKDF-SHA256(data_key_current, salt=b"", info=b"sanguity offsite v1")`. The header's 4-byte key id is
   `_key_id(K_out)`, so a reader with a keyring derives `K_out` for each data key and picks the one that matches.
   Chunks are authenticated and can't be reordered, truncated or moved (the existing format guarantees this).
   The SHA-256 of the sealed file is computed as it is written.
2. **Name.** The object is named `<prefix>/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz.sge`. The name reveals only when
   the backup was made, which the provider sees anyway from upload times. On bringing a copy back, the manifest's
   `created` must match the name's time, so a provider can't pass one genuine copy off as another (designer's call).
3. **Upload** (§5.4), then record it in `offsite_copies`.
4. **Envelope.** After each successful upload, if escrow is on and what it would hold changed, Sanguity writes
   `<prefix>/sanguity-keys.sge`: a file in the `SGE1` format sealed with
   `K_phrase = scrypt(phrase_entropy, salt=b"sanguity recovery v1", n=2**15, r=8, p=1)`. It holds
   `{"format": 1, "keys": [b64 data keys, newest first], "writer": install_uid, "updated": t}`. Its key id lets the
   recovery command say "that phrase doesn't open these copies" at once, before any large download.
   - `keys` is every key in today's keyring, plus every older key that a copy still stored at the target was sealed
     with. Older keys are kept locally in meta `offsite.keys`, sealed with the current data key. When a rotation
     starts, the old line is still in the file, so the start-up hook `offsite.remember_keys(db)` captures it before
     the admin deletes the line.
   - A key no stored copy needs is dropped from both places.
5. **The writer lease.** The envelope's `writer` is this install's `uid`, which is random and kept in meta. If a
   different `writer` wrote the envelope within the last 7 days, this install stops pruning and warns: "Another
   Sanguity is sending copies to this folder (a recovered install, or the old server came back). Sanguity won't
   delete copies there until only one install uses it. Pick another folder (prefix) for one of them." This stops two
   installs from pruning each other's copies after a disaster recovery.

### 5.2 Targets

| Kind | Settings (on the page) | Secret (sealed in meta `offsite.secret`) | Integrity on upload | Notes |
|---|---|---|---|---|
| **S3** | endpoint (`https://s3.us-west-004.backblazeb2.com`), region, bucket, prefix, addressing (path or virtual-host) | access key id and secret key | SigV4 with the signed SHA-256 of each part (`x-amz-content-sha256`, never `UNSIGNED-PAYLOAD`), so the server refuses corrupt bytes. Multipart for over 64 MB, with 16 MB parts (a 160 GB limit). An incomplete multipart upload is aborted on failure. | `server/offsite_s3.py`. Optional object lock: `x-amz-object-lock-mode: COMPLIANCE` with `retain-until = now + lock_days`. Test connection detects whether the bucket supports it. |
| **SFTP** | host, port, user, folder | a password, or an Ed25519 private key that Sanguity generates (only the public key is shown, to paste into `authorized_keys`) | Written as `<name>.part`, the size checked with `stat`, then `posix-rename`. | `server/offsite_sftp.py`. The only module importing `paramiko`, always with `sock=net.open_socket(…)`. The host key is pinned: Test connection shows its `SHA256:` fingerprint, the admin presses **Trust this server**, and it is kept in meta `offsite.hostkey`. A changed host key stops sending, with a warning. |
| **WebDAV** | URL of the folder, user | password or app password | `PUT` streamed with Content-Length, then `PROPFIND` `getcontentlength` must match. | `server/offsite_webdav.py`. `https://` only, except to a local address (`net.local_address`, as `notify` allows). Big files are a single PUT. Nextcloud's chunked upload is a non-goal, and the page names the server's upload limit as the likely cause when a PUT of a large file fails. |

Every target implements `test()`, `put(name, path, sha256, progress)`, `list() -> [{name, size, at}]`,
`get(name, into, progress)` and `delete(name)`. The permit is
`net.Permit("Off-site backups", hosts=lambda: {target host:port} if configured else set(), record=…)`. It is read
again before each request, so turning off-site off stops a request mid-run (`outside.py` docstring gets a new
entry).

**Test connection** writes, lists, reads back and deletes `sanguity-test-<random>`, and reports each step in words.
In "storage deletes" mode the delete step is skipped, and the test file is named so lifecycle rules remove it. It
also checks the free-space hint where the target gives one (SFTP `statvfs`, WebDAV quota properties).

### 5.3 The recovery phrase and the key

- **Generated server-side:** 16 bytes from `secrets.token_bytes`, as a number written in base 7776 → 10 words from
  the EFF large wordlist (`server/wordlist-eff-large.txt`, CC BY 3.0; credited in `NOTICE`/README). The words are
  shown once in the setup response and stored as the 16 bytes, sealed in meta `offsite.recovery`, so the server can
  re-seal the envelope when keys change. The words are never shown again (designer's call, like every other secret
  in the app).
- **Confirmation before anything is sent:** the admin types words 3 and 8 back (the positions are random per setup)
  and ticks "I've written it down, or saved it, somewhere other than this server". The sheet can be printed (a print
  stylesheet) or downloaded as `sanguity-recovery.txt`, generated in the browser from the response. The phrase is
  never in a URL or browser storage.
- **Escrow off** (owner decision 1, if the admin turns it off): there is no envelope and no phrase. Setup instead asks
  the admin to tick "I have a copy of the key file (`auth/data_key`, path shown) somewhere other than this server",
  and shows the command that prints it (`docker compose exec app cat /run/secrets/sanguity/data_key`, worded for the
  deployment kind via `general.KINDS`). The page never shows the key itself.
- **A new recovery phrase** (admin, fresh check): generates new entropy, rewrites `sanguity-keys.sge`, and logs
  `offsite.phrase`. The old phrase stops working immediately, because only one envelope exists. With object lock on,
  the envelope is written as `sanguity-keys-<n>.sge` with a higher n, and recovery reads the highest one it can open.
- **Key rotation:** the next upload after `setup new-key` uses the new key. Older copies stay readable through the
  envelope and `offsite.keys`. The README's "Rotate the key" adds: "Off-site copies made before keep working: the
  key envelope keeps the old key while any of them needs it. If you rotated because the key leaked, consider
  deleting off-site copies made before the rotation (Backups → Off-site copies → Delete)."

### 5.4 When copies are sent, kept and checked

- **What is sent:** setting `offsite.send`:
  - `every` (default): every new local backup, whoever made it (the schedule, Back up now, cron's `manage backup`,
    or the updater's pre-update backup).
  - `daily` or `weekly`: the newest backup, once a day or once a week.

  A local backup becomes eligible once it has passed `verify()` (`create()` already verifies). After a failure, the
  next try is in 1 hour, with backoff to 6 hours.
- **A separate thread**, `sanguity-offsite` (`server/offsite_jobs.py`), with its own runs table. A long upload over
  home upload speeds never blocks Back up now or Check. If `prune()` deletes a local file while it is being sent, the
  upload carries on from the open file descriptor and completes (designer's call: simplest, and the copy is still a
  good backup).
- **Bandwidth limit:** an optional KB/s cap, applied in the upload loop with a token bucket, so a home connection
  isn't flooded.
- **Retention**, setting `offsite.keep`: grandfather-father-son by the backup's own time. Keep the newest copy for
  each of the last `daily` days (default 7), the last `weekly` ISO weeks (4) and the last `monthly` months (12).
  - The newest copy that has passed a check is never deleted.
  - Nothing is deleted after a failed upload, or while the writer lease warns.
- **Who deletes**, setting `offsite.deletes`:
  - `sanguity` (default): Sanguity applies retention and its credentials need delete permission.
  - `storage`: Sanguity never sends a DELETE. The admin sets a lifecycle rule, or object lock, at the provider. The
    page explains that this protects copies even from a compromised server, and gives the exact settings for B2
    (lifecycle "keep only the last version… days") and R2 and S3 (lifecycle expiration + object lock). It suggests a
    storage key without delete permission.
  - Sanguity lists what is there in either mode.
- **Checks**, setting `offsite.check` (`monthly` default, `weekly`, or `off`): the newest copy is downloaded into a
  temp folder in `BACKUP_DIR`. Then Sanguity:
  1. checks the SHA-256 against `offsite_copies`;
  2. unseals it, which authenticates every chunk;
  3. runs `backup.check()` on the result, which restores into a temp folder and compares with the manifest;
  4. deletes everything it wrote.

  This costs one download per check. The page says so; B2 and R2 egress is free or cheap at these sizes.
- **The listing:** each run lists the target. A copy in `offsite_copies` that has gone from the listing is marked
  `missing` and warned about. In `storage` mode, a copy that aged out by the storage's own rule is marked `expired`,
  not `missing`, when it is older than the newest kept copy that was sent before it.

### 5.5 Restoring

**From this server, while it runs** (Backups → Off-site copies, per copy):
- **Check**: as above, on that copy.
- **Bring back to this server**: download, check the SHA-256, unseal into `BACKUP_DIR/sanguity-backup-….tar.gz`,
  then `verify()`. If a local backup of that name exists with the same content, nothing is written. With different
  content, the download is refused: "A different backup of that name is already here." From then on it is an
  ordinary local backup, and the page shows the usual restore commands (`server/manage.py:364`). Fresh check, and
  logged.

**On a new machine (the server died).** This runs in the `setup` service, which can write `auth/` and `/backups`
and runs before the app (`docker/setup.py`, like `new-key`):

```sh
# 1. install the release as the README says, then before (or after) the first start:
docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite
```
It is interactive and asks for the following, one at a time:
1. The kind.
2. The endpoint, bucket, folder and prefix (as on the recovery sheet).
3. The access key, password or SSH key.
4. Either the 10 words or "I have the key file", in which case it reads `/run/secrets/sanguity/data_key`.

It then:
- **With a phrase:** fetches the newest `sanguity-keys*.sge` it can open, and refuses at once with "Those words don't
  open the key envelope at this target" when none opens.
- **Writes the key file:**
  - If `auth/data_key` doesn't exist, or the data folder has no database with records, it writes the recovered keys
    (newest first, mode 0600, owned by PUID). An existing file is kept as `data_key.before-recover`.
  - Otherwise it appends the recovered keys after the current lines, so the restore can read them and the app
    re-encrypts with the first key when it starts, as a rotation does. It says which it did.
- **Lists the copies:** names, sizes and times, newest first. It downloads the chosen one (default: newest), checks,
  unseals, `verify()`s, and writes it to `/backups`.
- **Prints the next commands:** the restore line from the README and `docker compose up -d`.

The setup service has the default network. An outbound proxy can be given with `--proxy` or `HTTPS_PROXY`, because
the app's proxy setting is in the database, which doesn't exist yet. Unraid and all-in-one: `docker exec`, or
`docker run --rm` with the same volumes and the same command. TrueNAS and CasaOS: the README gives the `docker run`
equivalent with the app's folders.

The restored database brings back the off-site settings as they were (disaster recovery takes all install settings
from the backup), so the recovered install carries on sending to the same target. The writer lease (§5.1) catches
the old server if it comes back.

The first-run setup page (`www/setup.html`) adds one line: "Recovering from an off-site copy? Stop here and see
README → Off-site copies → Recovering on a new machine." (designer's call: there is no web restore, per §2).

### 5.6 Data (step OFF)

```sql
-- version OFF (the next free step): off-site copies (#156): what was sent where, and the off-site thread's runs
CREATE TABLE offsite_copies(
    id INTEGER PRIMARY KEY,
    target TEXT NOT NULL,          -- sha256 hex of kind|endpoint|bucket-or-folder|prefix: a change of target starts afresh
    name TEXT NOT NULL,            -- the local backup's name (backup.NAME)
    size INTEGER NOT NULL,         -- bytes of the sealed object
    sha256 TEXT NOT NULL,          -- of the sealed object
    key_id TEXT NOT NULL,          -- hex of the 4-byte id of K_out (which data key it needs; an id, not a secret)
    uploaded INTEGER NOT NULL,
    checked INTEGER, check_ok INTEGER,
    state TEXT NOT NULL CHECK(state IN ('present', 'deleted', 'missing', 'expired')),
    gone INTEGER,                  -- when it was deleted or found missing
    UNIQUE(target, name));
CREATE TABLE offsite_runs(        -- as backup_runs (version 28)
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('upload', 'check', 'fetch', 'prune', 'rekey', 'list')),
    origin TEXT NOT NULL CHECK(origin IN ('manual', 'schedule')),
    state TEXT NOT NULL CHECK(state IN ('queued', 'running', 'done', 'failed')),
    file TEXT, stage TEXT, done INTEGER, total INTEGER, ok INTEGER, message TEXT, result TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created_name TEXT NOT NULL,
    created INTEGER NOT NULL, started INTEGER, finished INTEGER);
```
- **Meta** (no schema change; all sealed with `crypto.enc`):
  - `offsite.secret`: `{access_key_id, secret}`, `{password}`, or `{private_key}`.
  - `offsite.recovery`: the phrase's 16 bytes.
  - `offsite.keys`: older data keys still needed.
  - `offsite.hostkey`: the pinned SSH host key. Not secret, but sealed so it can't be changed by hand without the key.
  - `offsite.uid`: plain.
- **Install settings** (`settings.define(…, scope="install")`, section "offsite"):
  - `offsite.kind` (`off` | `s3` | `sftp` | `webdav`), `offsite.endpoint`, `offsite.region`, `offsite.bucket`,
    `offsite.prefix`, `offsite.addressing`, `offsite.user`;
  - `offsite.send`, `offsite.keep_daily`, `offsite.keep_weekly`, `offsite.keep_monthly`, `offsite.deletes`,
    `offsite.lock_days`, `offsite.check`, `offsite.limit_kbps`, `offsite.escrow`.

  They are on the page, per the config model. Nothing goes in `.env`.
- **`atrest.seal_everything`** (`atrest.py:162`) adds `offsite.secret`, `offsite.recovery`, `offsite.keys` and
  `offsite.hostkey` to its reseal list.
- **`backup.INSTALL_META`** (`backup.py:914`) adds all five `offsite.*` meta keys. A restore of an older backup then
  keeps today's target, credentials and phrase. That is essential: otherwise the server would go back to an older
  phrase than the envelope at the target. `offsite_copies` and `offsite_runs` are also kept as today's (copied into
  the restored database, as `_keep_access` copies today's activity, `backup.py:1076`), because they describe the
  target as it is now, not as it was.
- Independent of the updater's step UPD: whichever merges first takes the lower position (reviewer).
- `docs/database.md`: a section "Off-site copies (install-wide)", and the "What is encrypted" table gets the four
  meta keys.

### 5.7 Server routes and roles
`server/routes_offsite.py`. Every route requires `main.admin`, passes the CSRF guard, refuses in demo mode (#1176),
and is never on the sharing-only port (#1339). Secrets are accepted in bodies and never returned. A GET says only
`has_secret: true`.

| Route | Fresh | Logged | What it does |
|---|---|---|---|
| `GET /api/offsite` | | | Settings without secrets, state (`off`, `ok`, `late`, `failed`, `missing`, `lease`), the newest copy, the copies at the target, runs, next send, next check, and the SFTP public key. |
| `POST /api/offsite/test` `{kind, …, secret?}` | | `offsite.test` (host only) | Tests unsaved values. Returns step results and, for SFTP, the host key fingerprint to trust. |
| `PUT /api/offsite` `{kind, …, secret?, hostkey_fingerprint?}` | yes | `offsite.configure {kind, host, changed: [names]}` | Saves the target. A changed target, endpoint, bucket or prefix needs a passing test in the last 10 minutes (kept server-side by a hash of the values). |
| `POST /api/offsite/phrase` | yes | `offsite.phrase` | Makes a phrase and returns the 10 words and two positions to confirm. It is held unconfirmed for 15 minutes. |
| `POST /api/offsite/phrase/confirm` `{w1, w2}` | yes | | Confirms it, after which sending can start. |
| `PUT /api/offsite/policy` `{send, keep_*, deletes, lock_days, check, limit_kbps}` | yes, when it keeps fewer or turns checks off | `offsite.policy` | |
| `POST /api/offsite/send` | | `offsite.upload` when done | Sends the newest backup now (202). |
| `POST /api/offsite/check` `{name}` | | `offsite.check {name, ok}` | |
| `POST /api/offsite/fetch` `{name}` | yes | `offsite.fetch {name}` | Brings a copy back to this server. |
| `DELETE /api/offsite/copies/{name}` | yes | `offsite.delete {name}` | Only in `sanguity` deletes mode. |
| `POST /api/offsite/off` `{delete_copies: bool}` | yes | `offsite.off {deleted: n}` | With `delete_copies`, it also deletes every copy and the envelope at the target, then forgets the credentials and phrase. |

Names are always matched against `backup.NAME` + `.sge`, never treated as paths. The jobs thread logs
`offsite.upload {name, size}`, `offsite.prune {deleted: n}`, `offsite.fail {error}` (once per spell of failures, as
`backup.fail` is) and `offsite.missing {n}`, with actor "scheduled backup" or the admin. Activity details never hold
a host's path, a key or a phrase.

`manage.py` gets `offsite status|send|list|check NAME|fetch NAME` for operators (the command line needs no second
factor, as now).

### 5.8 What a person sees (Settings → Install → Backups, a new card under the schedule)

**Not set up:**
```
Off-site copies
  Not set up. A copy of every backup somewhere other than this server protects your records from a dead disk, a
  fire or a theft. Each copy is encrypted again before it leaves: the storage sees only file names (the backup's
  date and time), sizes and when they arrived.
  Works with: Backblaze B2, Cloudflare R2, Amazon S3, Wasabi, MinIO (S3), an SFTP server or NAS, or a WebDAV folder
  (Nextcloud, a NAS).
  [ Set up off-site copies ]
```

**Set up** (in the shared drawer, three steps, each a fieldset with a legend; Back and Next buttons; errors tied to
fields with `aria-describedby`):
```
1 of 3 · Where
  ( ) S3-compatible bucket   ( ) SFTP   ( ) WebDAV
  Endpoint [https://s3.us-west-004.backblazeb2.com]  Region [us-west-004]  Bucket [my-sanguity]  Folder [sanguity/]
  Access key ID [ … ]  Secret key [ •••• ]    ▸ What permissions the key needs (per provider)
  [ Test connection ]
    ✓ Reached s3.us-west-004.backblazeb2.com   ✓ Wrote a test file   ✓ Listed   ✓ Read it back   ✓ Deleted it
    Object lock: available on this bucket.
  (SFTP: "This server's key is SHA256:abc…. Check it with the server's owner, then [Trust this server]."
   With key sign-in: "Add this line to ~/.ssh/authorized_keys on the server: ssh-ed25519 AAAA… sanguity")

2 of 3 · Getting your records back if this server is lost
  Your backups can only be opened with this install's encryption key. If this server is lost, you need either the
  key file or this recovery phrase. Write it down and keep it somewhere other than this server.
   1 canyon   2 mustard  3 orbit   4 wobble   5 sequel
   6 hazard   7 primal   8 tulip   9 vortex  10 garnish
  [ Print recovery sheet ]  [ Download as text ]
  To check you have it: word 3 [      ]  word 8 [      ]
  [x] I've written it down or saved it somewhere other than this server.
  ▸ I'd rather keep the key file myself (no phrase): …
  (The printed sheet also lists the target, bucket and folder, and the one command that recovers, never the
   storage secret.)

3 of 3 · How often and how long
  Send   (•) every backup  ( ) the newest once a day  ( ) once a week
  Keep   [7] daily  [4] weekly  [12] monthly   (about 23 copies; about 28 GB at today's backup size)
  Who deletes old copies  (•) Sanguity  ( ) My storage does (a lifecycle rule; safer from a compromised server) ▸ how
  Lock each copy for [  ] days (object lock; S3 only, where the bucket allows it)
  Check a copy by downloading and test-restoring it  (•) monthly  ( ) weekly  ( ) never
  Upload speed limit [    ] KB/s (empty: no limit)
  [ Start sending ]   (Confirm it's you, then the newest backup is sent at once)
```

**Running:**
```
Off-site copies  · Backblaze B2 (S3): my-sanguity/sanguity/
  The newest copy was sent 3 hours ago (1.2 GB). 18 copies, 21 GB. Last checked 12 days ago: good.
  Next: after the next backup. Next check: in 18 days.
  ┌ Copy                      Size     Sent          Checked             ┐
  │ 2026-12-11 03:00          1.2 GB   3 hours ago   12 days ago, good   │ [Check] [Bring back]
  │ …                                                                    │
  └ Show all 18                                                          ┘
  [ Send the newest now ]  [ Change ]  [ New recovery phrase ]  [ Turn off ]
```
Warnings use the same states as local backups:
- "Off-site copies are late: the newest backup made 2 days ago hasn't been sent. The last try failed: the storage
  said the key isn't allowed to write (403)."
- "2 copies are missing at the target."
- "This server's SSH host key has changed. Nothing is sent until you check it."
- The writer-lease warning.

The Backups sidebar's "late" tag (`bkMark`, `admin-backups.js`) and the admin menu's mark (`backup_jobs.late`)
include off-site lateness: newest local backup unsent for more than 2 × its send interval (minimum 2 days), the last
attempt failed, or a copy is missing.

**Turn off:** "Stop sending copies? ( ) Keep the copies at the target (you can still recover from them with the key
file or the recovery phrase) ( ) Delete every copy and the key envelope there now. [Turn off]". This needs the fresh
check.

**Profile deletion** (`Delete this profile`, the existing confirmation): when off-site is on, add: "Its records stay
in backups, here and off-site, until those are deleted: off-site, by your settings, up to 12 months."

Accessibility: the phrase grid is an ordered list (`<ol>`) so a screen reader reads numbers and words. The print
sheet is a separate print stylesheet, not an image. The live progress of a send uses `role="status"`. Nothing relies
on colour.

### 5.9 Implications
- **Export everything:** unchanged. Off-site copies are install-level backups, not a person's export. Nothing per
  profile is added.
- **Deletion:** as above. "What a deletion removes" (`docs/database.md:1089`) gets a line about off-site copies. A
  backup can't be rewritten, so a deleted profile stays in off-site copies until retention removes them. That is the
  same rule as local backups (README), now stated with its longest time.
- **Share links:** none.
- **Demo mode (#1176):** off-site is off and its routes refuse. The card says "Not in the demo".
- **Key rotation:** §5.3. Reseal list (§5.6).
- **Restore:** today's off-site settings, secrets and history are kept (§5.6). The writer lease covers disaster
  recovery.
- **Updater (#1598):** its pre-update backup is sent like any other. The freeze pauses the off-site thread too.
- **Outside connections:** a new purpose, "Off-site backups", with its host, listed with first and last contact and
  a count, like the others. It is a new kind in `outside.KINDS`, `"offsite"`: ("Off-site backups", switch
  `outside.offsite`, on by default as `outside.notifications` is, "Copies of backups sent to the target an admin set
  up.", "Nothing is sent or checked; copies already there are kept."), (reviewer: this design now owns the outside-kinds
  pattern, overview F2: each feature's kind in `outside.KINDS` with its switch, its purposes mapped in `kind_of`,
  and, for an experimental feature, hidden while its switch is off as `CS_KINDS` are, outside.py:27; the slice that adds
  `offsite` also adds the pattern's test that every purpose maps to a kind). The diagnostic report lists the switch.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| The provider, or a thief of the bucket, reads data. | The outer AES-256-GCM `SGS1` layer under `K_out`. Nothing inside, including the manifest, names or counts, is visible. The object name shows only the backup time. |
| The provider tampers, truncates, swaps or replays copies. | Chunk authentication with the header as associated data (existing format), the SHA-256 in `offsite_copies`, and the manifest's `created` matched to the name on fetch and check. A swapped-in older genuine copy fails the name check. |
| The provider deletes copies. | Listing each run, `missing` warnings, and periodic checks. |
| A compromised server, or ransomware, deletes every copy. | The "storage deletes" mode with a key lacking delete permission, and S3 object lock. The page recommends both and explains why. |
| Guessing the phrase from the envelope. | A 129-bit generated secret plus scrypt. People never choose it. |
| Losing the key. | Two independent ways back (the key file, or the phrase), and confirmation before the first send. |
| Credentials stolen from the database. | Sealed with the data key, never sent to a page, never logged. A stolen database without the key gives nothing. |
| Credentials over the wire. | HTTPS only, with an exception for local addresses (WebDAV, S3 to MinIO on the LAN). SigV4 never sends the secret. SFTP pins the host key. |
| Misdirected traffic (SSRF-like). | Only the admin-set host, through a `net.Permit`. That host's addresses go through `net.py`'s usual checks. A change of target needs a fresh check and a recent passing test. |
| An admin taking every profile's data off-server. | The data is already the admin's to hold at rest (they run the server). The actions need an admin with a second factor and a fresh check, and are in Install activity: `offsite.configure`, `offsite.phrase`, `offsite.fetch`. Pages say plainly that off-site copies hold every profile. |
| Disk filling with temp files. | Sealed temp and check folders are in `BACKUP_DIR`, removed on completion, and removed at start by `clean_leftovers`. A free-space check before sealing needs 1.1 × the backup size. |
| Two installs on one prefix pruning each other. | The writer lease. |
| A paramiko supply chain or an extra listener. | It only ever gets a socket from `net.open_socket`. `tests/test_outside.py` allows the import in `offsite_sftp.py` only. Hashed pin in `requirements.txt`, as for every dependency. |

## 7. Testing

**Unit tests (`tests/test_offsite.py`)**, with in-process fakes reached through `net.py`, as `tests/fakefhir.py`
and `tests/fakeproxy.py` do. The fakes are a fake S3 (SigV4 checked, including parts' hashes, multipart, object
lock headers, 403s), a fake WebDAV and a fake SFTP (paramiko's server interface on a loopback socket).
- Sealing:
  - round trip;
  - a tampered byte, a truncated file or a swapped chunk is refused;
  - the name and `created` mismatch is refused;
  - the key id selects the right data key after a rotation.
- The envelope:
  - a phrase opens it and a wrong phrase is refused before any download;
  - it holds exactly the keys needed;
  - after `setup new-key` and the old line deleted, an old copy still opens through the envelope;
  - a key no copy needs is dropped;
  - a new phrase invalidates the old one;
  - with object lock, a higher-numbered envelope is written and read.
- Retention: GFS selection across months and years. The newest checked copy is kept. Nothing is deleted after a
  failure, in `storage` mode, or while the lease warns.
- The writer lease: another uid within 7 days stops pruning and warns.
- Upload: a retry with backoff, the bandwidth cap (timing with a fake clock), the local file pruned mid-upload still
  completes, a multipart abort on failure, the SFTP `.part` file renamed only after the size matches, a changed host
  key refused.
- Routes:
  - non-admins get 403;
  - an admin without fresh gets `reauth_required` on configure, phrase, fetch, delete, off, and on a policy that
    keeps fewer;
  - demo mode is refused;
  - secrets are never in any GET, any response but the phrase's one-time response, the activity log or the app log
    (a test greps the captured log for the secret and the words);
  - a target change without a recent test is refused.
- The outside contact is recorded with its host only. The permit is empty while off, so `net` refuses.
- Restore keeps today's `offsite.*` meta and tables. A disaster-recovery restore takes the backup's.
- `atrest.seal_everything` reseals the four meta keys.
- `recover-offsite` (`tests/test_setup.py`):
  - with a phrase, it writes the key file or appends to it, as the case requires;
  - with the key file, it fetches and writes the backup to `/backups`;
  - a wrong phrase stops early;
  - a damaged copy is refused.
- `check` on a copy: a good copy passes. A damaged one fails with a sentence, and its temp files are gone.

**Integration (`check.yml`, extend the smoke job):** a MinIO container. Configure S3 through the API, back up, wait
for the upload, check it, then on a fresh install folder run `setup.py recover-offsite` with the phrase, run the
restore, start the app, and compare `manage list` and event counts with the original.

**browser_check parts:**
- The card when not set up.
- The drawer's three steps:
  - Test connection shows step results, with a failing test's message tied to the field;
  - the phrase is shown, and a wrong confirmation word is refused with an error;
  - the "keep the key file myself" path.
- The fresh check before Start.
- The running card with copies, Check, and Bring back (a progress then "Now a backup on this server").
- Late, missing and host-key warnings, and the sidebar "late" tag.
- Turn off with delete.
- Print preview of the sheet (`emulate_media print`).
- axe clean in every state, and the phrase list read in order.

## 8. Slices (one PR each, in order)

1. **Sealing and the envelope core.**
   - Scope: `server/offsite.py`: `K_out` derivation, seal and unseal with `SGS1`, the envelope format, the phrase
     generation with the wordlist, `remember_keys`, and retention selection, all as pure functions.
   - Done when their unit tests pass. No routes and no network.
2. **Step OFF and settings.**
   - Scope: the tables, the install settings, the meta keys in `atrest` and `INSTALL_META`, restore keeping today's,
     and `docs/database.md`.
   - Done when the schema, restore and reseal tests pass.
3. **S3 target and the jobs thread.**
   - Scope: `offsite_s3.py` (SigV4, multipart, object lock), `offsite_jobs.py` (send, prune, list, check, fetch),
     the outside permit, the activity entries, and `manage offsite`.
   - Done when the fake-S3 tests and the jobs tests pass.
4. **Routes and the page.**
   - Scope: `routes_offsite.py`; the Backups card and drawer, the phrase step, the print sheet, the warnings and the
     sidebar; README "Off-site copies".
   - Done when the browser_check parts and axe pass on S3.
5. **Disaster recovery.**
   - Scope: `setup.py recover-offsite`; README "Recovering on a new machine"; the setup page hint.
   - Done when the recover tests and the MinIO integration path pass.
6. **SFTP target.**
   - Scope: `offsite_sftp.py` with the host key pin and generated SSH keys; paramiko in `requirements.in`;
     `test_outside` allowance.
   - Done when the fake-SFTP tests pass and the page's SFTP path is in browser_check.
7. **WebDAV target.**
   - Scope: `offsite_webdav.py`.
   - Done when the fake-WebDAV tests pass and the page's WebDAV path is in browser_check.
8. **Provider guides and polish.**
   - Scope: README per-provider key permissions (B2, R2, S3, Wasabi, MinIO, Hetzner, Nextcloud) and lifecycle rules
     for "storage deletes"; the ROADMAP entry removed; CHANGELOG.
   - Done when the docs are reviewed and `deploy/check.py` passes.

## 9. Owner decisions

1. **Store the phrase-sealed key at the target by default?** This changes whether the envelope, the phrase step and
   the phrase-based recovery get built and shown by default.
   - (a) Yes, on by default, with the admin able to turn it off and keep the key file themselves. **Recommended.**
     Losing the key is the likeliest way a household loses everything. A generated 129-bit phrase makes the stored
     copy safe from guessing, and a phrase on paper is easier to keep than a file.
   - (b) Offered but off by default.
   - (c) Not built: the key file is the only way back, and setup only asks the admin to confirm they copied it.

   The trade-off: with (a), someone with both the phrase and the storage can read everything. With (c), losing the
   key file loses everything.
2. **A storage target run by the project for 0.4.0 (#156's original "service")?**
   - (a) No: bring-your-own storage only. A project-run target can come later as one more S3 endpoint, with no change
     to this design. **Recommended.** A paid service, its accounts, billing and terms are their own project, and the
     ROADMAP rule is that nothing charges for a person's own data.
   - (b) Yes: a project-run S3-compatible endpoint offered in the target list.

Designer's calls taken above, listed for review:
- the outer key derived from the data key;
- the phrase shown only once, with only a new phrase after that;
- three protocols built on `net.py`, with paramiko for SFTP and no rclone or rsync;
- a separate off-site thread and tables;
- every-backup sending by default;
- GFS 7/4/12 retention;
- both "who deletes" modes;
- monthly download checks;
- a CLI-only disaster recovery in the setup service;
- the writer lease;
- object names showing backup times.
