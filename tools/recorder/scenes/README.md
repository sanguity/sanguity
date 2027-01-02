# Scenes: what the server answers over HTTP

`over_http.py` sends a scene's requests to the server and writes down each answer whole. A second server is held to
them: it is started on the same install, sent the same requests over a socket, and its answers compared.

```
python3 -I -B tools/recorder/over_http.py --code ROOT --fixtures tests/fixtures --out DIR [--scenes DIR] [--scene GLOB]
    [--installs DIR]    # a new or empty folder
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
| `<word>`, `<n>` | a recovery phrase, the places asked back, its end; its `content-length` is `*` | the reader puts them |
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
again. A new or empty `DIR` is taken, no other.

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
