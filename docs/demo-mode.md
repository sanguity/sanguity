# Public demo mode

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
