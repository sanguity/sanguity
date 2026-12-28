# The server's settings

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
template, a port to add on Unraid ([how](../deploy/unraid/README.md)), a few lines in `compose.override.yaml` on a release install ([how](../README.md#ports-and-other-changes-of-your-own)), a mapping to uncomment in CasaOS's file) once a certificate is set. It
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
