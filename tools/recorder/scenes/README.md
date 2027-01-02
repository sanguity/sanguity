# Scenes: what the server answers over HTTP

`over_http.py` sends a scene's requests to the server and writes down each answer whole. A second server is held to
them: it is started on the same install, sent the same requests over a socket, and its answers compared.

```
python3 -I -B tools/recorder/over_http.py --code ROOT --fixtures tests/fixtures --out DIR [--scenes DIR] [--scene GLOB]
    [--installs DIR]    # a new or empty folder
    [--seed N]          # what each step's random values are made from (1); what is written is the same for any
python3 -I -B tools/recorder/over_http.py --differences A B
bash tools/recorder/in_image.sh IMAGE@sha256:DIGEST DIR --http
```

## A scene

`<name>.json`:

```
{"install": "people", "now": "2026-11-15T12:00:00Z", "apart": true, "forms": true, "steps": [
  {"as": "owner", "send": {"method": "POST", "path": "/api/…", "headers": {}, "json": {}}, "keep": {"id": "/id"}}]}
```

- `install`: what the server starts on (`over_http.INSTALLS`). `people`: the accounts of `acts.py` (`recorder` owns
  the one profile, `editor` and `viewer` have those roles, `none` and `admin` aren't members), a second admin
  `admin-two` with an authenticator app, and a few records. The password is `record.PASSWORD`. `gates`: `people`, and two
  accounts of no profile, signed in and then held: `must-change` with a password change pending, and `no-second-step`
  without a second step on a server that has since required two-factor sign-in.
- `now`: where the clock stands. The time zone is UTC.
- `as`: `nobody` (no cookie), `viewer`, `editor`, `owner` (`recorder`), `admin-one-step` (`admin`, no second step),
  `admin` (`admin-two`, with one); or `*`, each of those six in that order; or another account the install signed in, by
  its name. Each was signed in when the install was made.
- `send`: `method`; `path`, with `{pid}` for the profile's id; one of `json`, `text` (a JSON body as its characters) or
  `file` (a file under the fixtures, sent as its bytes). The request says `Host: localhost`, `X-Sanguity: 1`, and for a
  body its `Content-Type` and `Content-Length`. `headers` adds to these or replaces them; `null` takes one out.
- `keep`: `{name: JSON pointer}` into this answer; `{name}` in a later step's path or body is that value. In an `apart`
  scene no step follows another, so it does nothing there.
- `headers` is an object: a scene can't send one header twice.
- A path is sent as written: the server gets it percent-decoded, as from a socket.
- `apart`: each request (each one of `*`'s six) starts on the install as made, and what it writes, on disk or in
  memory, is gone for the next. Without it the steps run one after another.
- `forms`: after the steps, every value of a request in its wrong forms, sent as `admin` or `owner`: each body shape
  once, by the first route that reads it (each field, item, key and value inside it: missing, null, of the wrong type, a
  number as text, `true` as a number, text, a fraction, past or short of its limits, no match for its pattern, `NaN`;
  and the body with a field too many, a lone surrogate, cut short, 100 levels, which is taken, and 101, which isn't);
  each query value of each route; each shape of a path's value once. The label is `METHOD path [where form]`.
- A step of `ground.json` also says its `route`, the path's template.

`ground.json` asks every route as all six. A write's body there is empty, which the server turns down before it asks a
profile's role, so each such route has a second step, `(good shape)`: a request whose shape is right and whose ids
aren't there (`999999`, zeros). Where a refusal still doesn't show that the role was asked (connected sources are off;
an admin's route whose role is that of what is named), or an admin's gate, `tests/test_recorder_http.py` names the route
and why. `gates.json` asks one route of each sign-in gate (`any_user`, `settled`, `user`) as the two accounts held.

## Scenes that need others to answer

Five scenes have something on the other end. Each starts its fakes (`fakes.py`) in the scene's own process, on
127.0.0.1 alone, with Python's standard library, so they run inside the published image too (`--network none`). A
scene's process connects to this machine and looks no name up. The server reaches each fake by its own settings.

| Scene | What answers | How the server is pointed at it |
|---|---|---|
| `outside` | an outbound proxy (HTTP `CONNECT`, SOCKS5) that goes no further, or is the far host itself | the restart settings `OUTBOUND_PROXY…` |
| `provider` | an OpenID Connect provider | Install → Sign-in provider, with `CONNECT_ALLOW_HTTP=1` for its `http://` issuer |
| `notify` | an ntfy server (`tests/fakentfy.py`) | the setting `notify.url` (`http://` is taken for this machine) |
| `offsite` | S3 and WebDAV storage (`tests/fakes3.py`, `tests/fakewebdav.py`) | Off-site copies (`http://` is taken for this machine) |
| `receiver` | nothing: it is the phone receiver (`watch/receiver.py`) that is asked | |

- `fakes`: the names started (`proxy`, `provider`, `ntfy`, `s3`, `webdav`). In a step, `{ntfy}`, `{s3}`, `{webdav}`,
  `{provider}` (its issuer), `{proxy}` and `{socks}` are their addresses, and each name of `fakes.SECRETS` in braces
  that secret. `{cookie_owner}` (and so on for each account) is its session cookie.
- `env`: variables set for the server's process, over the recorder's own.
- `want`: the status this step has to be answered, else nothing is recorded.
- `keep_cookie`: `{name: cookie}`: `{name}` later is `cookie=value` as this answer set it.
- `secret`: names of `keep` that are secrets: `<name>` wherever one is sent back.
- `label` also names a step of `send`.
- `hash`: this answer's body as `{"sha256", "length"}`, as a long one is (a settings page's whole answer).
- `do` steps send nothing; what a server's own thread or the person would do:

| `do` | What happens |
|---|---|
| `clock` (`to`) | the clock stands at `to` from here on |
| `lose` | the backups folder's files are gone |
| `jobs`, `backup`, `offsite` | the queued background jobs, backup runs or off-site runs are run |
| `notify` | what the notifications' thread does each time it looks |
| `restart` | the settings saved for the next start are read, and have run healthy |
| `authorize` (`url`) | the person signs in at the provider's `url`: `{code}` and `{state}` are what it sends back |
| `fake` (`name`, `set`) | the fake behaves otherwise from here on (below) |

What `set` takes:

- `fault`: `{"kind", "method"?, "path"? (a part of it), "times"? (1)}`, answered in place of the fake to its next such
  requests; a scene with one left unused isn't recorded. `redirect` (302), `garbage` (200 that is neither JSON nor
  XML), `huge` (200 of 3 MiB), `nothttp`, `drop` (the connection closed), and for the proxy `pass`: the tunnel is
  opened and the proxy is `api.github.com` itself, with a certificate from an authority made for the run
  (`SSL_CERT_FILE`).
- `fail`: a storage's `fail()` arguments. Any other name is that attribute of the fake: the storages' `lock`,
  `doctype_next`, `truncate_next_get`, `drop_put_next`, `drop_move`, `refuse_move`, `faults`; ntfy's `status`; the
  proxy's `status`, `socks_sign_in`, `far` (a fault of the far host's); the provider's `claims`, `sign`, `person`,
  `down`, `auth_method`, `token_answer` (`[status, body]`), `discovery_changes`.

A scene with fakes writes `received.json` beside the other two: `[["N. label", [request, …]], …]`, step N's requests
as the fakes got them, in order; a step that sent none has no line. Each is `{"to", "method", "path", "headers":
[[name, value], …], "body", "answered"}` (a SOCKS5 request's `headers` are what it offered, `answered` its reply code).
A fake's address is `<ntfy-address>` and so on, a secret `<ntfy_token>` and so on (`Basic` credentials are written
decoded, their secret named), random values `<tN>` as in the answers. A signature is `Signature=<signature>`. A body
that is not text (a sealed backup or key file) is `{"sealed": its first four bytes}` with what it holds: `opens` (`by
the key file`, `by the phrase` or `false` with `why`), a copy's `files` (the names in its archive), a key envelope's
number of `keys` and whether `this_install's` is among them. The headers that say its length and hashes are `<length>`,
`<md5 of the body>`, `<sha256 of the body>` where they are right. A form body is its fields, each PKCE verifier
`<code-verifier-N>`, numbered by first appearance. `answered` is the status, or `dropped` or `not HTTP` where none
came. An install's own 12 hex digits in a storage's file names are `<install-N>`, and the recovery phrase's word that an
answer names by its place is `Word <n>`. With a storage, a backup's and its copy's sizes in the answers are
`<size>`: the packed size moves by a byte from run to run.

`--installs` writes `requests.json` with each step's `keep`, `keep_cookie` and `secret`. A `{name}` in `unfilled` is
a fake's address, a secret, an account's cookie (`cookies.json`), `{pid}`, `{code}`/`{state}` after `do authorize`, or
kept by an earlier entry.

A server under test runs the same scene against its own fakes: its `environment.json` has the scene's `env`, and
`requests.json` its `do` steps as they are.

## The receiver's scene

`receiver.json`: `profiles` (`{"profile", "slot", "key"}`; `key` names `fakes.SECRETS["receiver_<key>"]`), `cycle` (the
slots that record cycles), `settings` (`receiver-settings.json`, what the app copies for the receiver), and `steps`,
each `{"label", "send", "want"?, "after"?, "hold"?}` or `{"label", "do"}`. `send` is an upload: `json` (sent
with no space in it), `text` or `base64`; `sign` (the key whose HMAC goes in `X-Signature`) or `bearer` (the key sent as
it is); `method` (`POST`), `path` (`/ingest`), `headers`; `head_only`, the head alone (an upload refused before its body
is read); `repeat` (`head`, `item`, `times`, `tail`), a body too big to write out; `sign_of`, the signature of another
body. `after` is the seconds since the step before (60): the receiver's clock moves by it. After each upload what it
would fold in is folded in, as its worker does, but not after one with `hold`. `do`: `disk` (`free`, the bytes the
disk says it has; it has room otherwise) or `restart` (the receiver starts again on its folder: what was queued is gone,
the archive is caught up on, throttles are forgotten). Its answers are HTTP/1.0, each closing its connection.

It writes `answers.json`, `table.json` and `summaries.json`: `[["N. label", entry], …]`. `entry` has each opened file
that this upload changed (`public/…` and `keys/receiver-status.json`, by its path in the data folder; `null` for one
gone); `archived` and `removed`, the files that appeared in and left `raw/`; `kept`, what such a file holds where that
isn't the bytes sent, or what one was rewritten to; and `log`, the lines the receiver logged (a failure's ends with the
Python file, line and function: a server under test drops ` at …` from both before comparing). A restart has an entry
here and none in `table.json`. A
`daily.json` is whole the first time, and after that `{"~changed": {name: value}}`, its `metrics` as `{key: metric or
null}` with `~metrics` the keys' order where that changed.

Over a socket, `--installs` writes `data/`, `environment.json` and `requests.json` (`label`, `step`, `method`, `path`,
`headers`, `head_only`, `body` in base64), each secret in them `<receiver_…>`: a reader puts the value, signs the body
it then has, and counts its length.

## Not recorded

- A timeout: no setting makes one a second or less (`OIDC_TIMEOUT` is 5 or more, `NOTIFY_TIMEOUT` 3 or more).
- A multipart upload to S3 (no backup here is that big) and a copy's deletion held off by its lock.
- The receiver's 408 (a body too slow) and its 503 for too many uploads at once.
- The provider lists' download (connected sources are off), and text-recognition files fetched whole.
- Anything through SOCKS5 past the proxy's answer, and a proxy that passes a plain-HTTP request (0.4.2 sends none).

## What is written

The layout of the other recordings (`../README.md`), a scene as a case, so `compare.py` compares them. Beside
`case.json`:

- `answers.json`: `[[id, status, headers, body], …]`, each answer once, in the order of its id, the start of its own
  hash.
- `table.json`: a step to a line: `["METHOD path", id, …]`, one id for each account it was sent as.

`compare.py` says which items differ; `over_http.py --differences A B` says which requests, by route and account, and
both statuses.

Headers: all but `Date`, `Server` and those the API's answers nearly all carry (`acts.USUAL`: `Cache-Control:
no-store`, `Content-Disposition: attachment; filename="api.json"`, `Referrer-Policy: no-referrer`,
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-Robots-Tag: noindex, nofollow`); one of those that an
answer lacks is `null`.

A body is its JSON, names in the server's order (but the `names` of `/api/lab-test-pages` and `/api/explanations`,
which come in no fixed order and are written sorted), or the text, or `{"~bytes": [length, sha256]}`; a zip or a PDF as
its entries (`canon.py`). A body past 40,000 characters is `{"sha256", "length"}` of its canonical text (`canon.dumps`,
after the replacements below).

## What a second server can't repeat, and what to do

| Written as | What it was | A server under test, or the reader |
|---|---|---|
| `<t1>`, `<t2>` | a token, an id drawn, a one-time password, by first appearance: within one answer where the scene is `apart`, across the scene otherwise | the reader names its server's own in the same way |
| `<data>` | the data folder's path; `content-length` is that of the body with `<data>` in it | the reader puts `<data>` for its own folder, in the body, then counts |
| `expires=<date>` | a cleared cookie's date, by the machine's clock | the reader puts it |
| `<tail>` | the last four of a secret, masked by the server | the reader puts it |
| `<word>`, `<n>`, `Word <n>` | a recovery phrase, the places asked back, its end; its `content-length` is `*` | the reader puts them |
| `<install-1>` | an install's own 12 hex in a storage's file names | the reader names its own by first appearance |
| `content-length: *` | a zip's or a PDF's packed length, zlib's own | the reader puts it |
| the time, `now` | the clock stands still | a hook for the clock |
| `53687091200` free of `107374182400` | the disk | a hook |
| `x86_64` | the processor | run on x86_64, or a hook |
| `3.0.0` | SQLite's version | a hook |
| `3.12` (the diagnostic report) | Python's version | the reader |
| `a checkout` | the version's label | a hook |
| `1000`, `1000` | the user and group the server runs as (`/api/settings/install/about`) | run as 1000:1000, or a hook |
| `Ready for 0.5.0: not known: start this version once` (`about`'s `ready`) | the app's start-up never ran, so its repairs noted nothing | a started server says how it stands: the reader puts it, or a hook |
| `8000`, `0.0.0.0` (`about`'s `server.port` and `bind`) | `PORT` and `HOST` weren't set: the defaults | the reader puts them for the server's own |
| `<data>/…` folders (`about`'s `folders`, `GET /api/backups`) | the folders the recorder's variables name | set every variable of `environment.json` |

## Over a socket

`--installs DIR` writes, for each scene, `DIR/<scene>/`: `data/`, the install's data folder as made; `cookies.json`, the
profile's id and each account's cookie; `environment.json`, the variables the recorder set for the server, `<data>` for
the copy of `data/` it runs on (make `<data>/tmp`; `HOST` and `PORT` are the reader's own); `requests.json`, every
request in the table's order, so that a second server needs nothing of the generator. The app's start-up never ran in the
recording (no lifespan): a server under test does its own, on the copy. The keys are the
recorder's (`data/keys/data_key`, `record.PEPPER`) and public: nothing of it is committed, and the same command makes it
again. A new or empty `DIR` is taken, no other, and not `--out` itself.

Each of `requests.json`'s entries: `label`, `step` (its number in the scene), `apart`, `as`, `method`; `path`, `headers`
and `body` (base64) as the recorder sent them; `keep`, the step's; and `unfilled`, its `path`, `headers` and `body` with
each `{name}` still there. A reader sends `unfilled`: it puts `{pid}` from `cookies.json`, and each other `{name}` from
what its OWN answer to the entry that has that `keep` gave at the pointer (a random value is another on another server;
in a JSON body, written as JSON writes it inside a string), then counts `content-length`, for a request that has a
`content-type`. Where `apart` is true, each entry is sent to the install as made, with nothing kept from another.

The requests hold nothing only an in-process client can send. Over a socket a server also adds `Date` (and uvicorn
`Server`), an answer without a `content-length` (an export) is sent chunked, with `transfer-encoding`, a `HEAD` answer
has no body where the recording (made without a server in between) may have one, and header names arrive in whatever
case the server writes them: compare them in lower case. The order of an answer's headers isn't to be compared
(`compare.py` counts it between two recordings of this server, not for a server under test).

## shapes.tsv

`shapes.py --out FILE`: each route's path values, query values and body, from pydantic's core schema of the types FastAPI
reads them with. Tab-separated: `method`, `path`, `in` (`path`, `query` or `body`), `field` (`""` is the body itself;
`a.b` a field inside, `a[]` a list's item, `a{key}` and `a{}` a dict's key and value, `a|0` a union's choice), `type`
(`|null` where `null` is taken), `needed`, `default` and `limits` (`strict`: no text for a number; `extra=forbid`: no
field too many; `validator`: a check with words of its own). A route that reads its body itself (an upload, a share
link's view) has no `body` line.
