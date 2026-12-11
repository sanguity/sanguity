# A "sharing only" port (#1339): design

Status: design for 0.4.0. One schema step (SHR here: the next free step when it lands; owner decision 1's pick). ROADMAP.md lists the idea under "ideas not planned yet"; the issue's write-up is the ROADMAP line: "A second
listener that serves only share-link pages and calendar feeds, so those can reach the internet without the sign-in
page, Settings or the API."

Shares a mechanism with demo mode (#1176, `2026-12-11-demo-mode-design.md`): **route allow-lists by mode** in
`server/route_policy.py` and one exhaustive route test. See the last section.

## 1. Intent and why

Two of Sanguity's features are meant for people and programs outside the household:

- a **share link** (#47) for a clinician or relative without an account: `share.html#<token>` plus
  `POST /api/share/view` (`routes_share_links.py:112`);
- a **calendar feed** (#51) for the person's own calendar app: `GET /api/profiles/{pid}/calendar.ics?token=`
  (`routes_calendar.py:138`). Google Calendar and Outlook.com fetch it from their own servers, so for most people a
  feed only works if the install is reachable from the internet.

Today the only way to make them reachable is to put the whole app on the internet (reverse proxy, tunnel), which
also exposes the sign-in page, setup, Settings and ~250 API routes. Most self-hosters keep Sanguity on the home
network or a VPN for good reason, so their share links don't open for the clinician they were sent to and their
calendar feeds never update in a cloud calendar. Some write their own proxy allow-lists by hand, which is easy to
get wrong (a missing `limit_except`, a forgotten `/api/` catch-all).

The sharing port gives them a listener that can serve **only** those two things, so they can expose that port (a
tunnel, a port forward, a proxy location) and keep everything else private.

## 2. Goals, non-goals, anti-goals

Goals
- A second listener in the app, off by default, that answers only: the share page and the static files it loads,
  `POST /api/share/view`, `GET|HEAD /api/profiles/{pid}/calendar.ics`, and `/robots.txt`. Everything else is a bare
  404, before routing.
- It reads no cookie and sets none; it has no session, no sign-in, no setup, no Settings, no admin.
- Share links and feeds that should open from the internet use a configured **sharing address** (an https:// origin),
  and the owner chooses which links and feeds may be opened through the sharing port (owner decision 1).
- The same allow-list in every deployment (compose, release compose, all-in-one, TrueNAS, Unraid, CasaOS, plain
  `python -m server`), because the app enforces it itself, not nginx.
- Settings on the page (Settings → Install → General → Sharing port), in the settings file, as every other.

Non-goals
- TLS certificates for the sharing address (Let's Encrypt etc.). It uses built-in HTTPS's certificate, or a TLS
  terminator in front (Cloudflare Tunnel, Caddy, Tailscale Funnel).
- Making the main app reachable from the internet, or anything that needs a session on the sharing port (emergency
  card, visit summary).
- SMART Health Links hosting (we only import those).

Anti-goals
- A route reachable on the sharing port because someone added it to the app (allow-by-default).
- Turning the port on silently exposes links and feeds made earlier for the home network.
- The sharing port giving away whether a token, profile or link exists (it must keep today's bare 404s).
- The sharing port believing a forwarded header from anyone (so anyone could claim any address and dodge the
  throttles).
- A second, hand-kept nginx allow-list that drifts from the app's.

## 3. How it works today (verified against dev, 2026-12-11)

- **Share view**: `routes_share_links.py:112-151`. No session; the token is in a ≤1 KB JSON body (`_ask`, :93); a
  wrong/expired/revoked token gets the same bare 404 (`_bare`, :85); throttled per address for wrong tokens and per
  link for every view (`share_links.ShareThrottle`, `share_links.py:96`: bad 10, link 60, photo 60); each view logged
  on the profile's activity with the viewer's address (`share_links.viewed`, :253). Subrequests (a journal photo, an
  insurance card side, a section's Show all) are the same route with other body keys.
- **Share page**: `www/share.html` loads `css/tokens.css`, `css/base.css`, `css/app.css`, `js/theme.js`, `js/util.js`,
  `js/dates.js`, `js/ranges.js`, `js/chartkit.js`, `js/units.js`, `js/lab-ledger.js`, `js/share.js`; the fonts the
  CSS names; `icons/sprite.svg`; it links `manifest.webmanifest` and `icons/apple-touch-icon.png`. No pwa.js (#1590).
  `share.js:90,339,414` posts with `credentials: "omit"` and `X-Sanguity: 1`. The token stays in the fragment.
- **Calendar feed**: `routes_calendar.py:138-159`; `calendar.FeedThrottle` (`calendar.py:64`: bad 10, feed 30);
  no cookie; `Cache-Control: private`. Each event links back to the app at `_base_url(request)` (`routes_calendar.py:24`:
  the public address, else this request's host) `+ "/?profile=<pid>"` (`calendar.py:472`).
- **Addresses given out**: `config.public_address()` / `given_base()` (`config.py:346-359`): the first https:// of
  `PUBLIC_ORIGINS`. Share links: `routes_share_links.py:69`; feeds: `routes_calendar.py:75,87`. The token is shown
  once; the base address isn't stored with a link or feed.
- **Front ends**:
  - nginx (`nginx.conf`): the share page, `location = /api/share/view` (POST only, cookies dropped, 1 KB) and the
    feed's location (GET only, cookies dropped, no logs), and `/api/` for everything else, on one port (8080 in the
    container, published as `WEB_PORT`, 8730).
  - Built-in HTTPS (#1159): a second uvicorn server in `python -m server` (`server/__main__.py:81` `https_server`,
    :90 `serve_once_started`), wrapped by `https_guard.https_app` (`https_guard.py:156`): `Limits` (nginx's per-route
    methods and sizes, `RULES` :23), `ToBase`, `NginxHeaders`, optional `Hsts`, `HeadInTime` and a connection cap,
    no forwarded header believed. `tests/test_server_settings.py` `test_b3` keeps its limits equal to nginx's.
  - Ports: web 8730 (nginx 8080), receiver 8731 (8081), HTTPS 8443 (app, unpublished by default:
    `compose.release.yaml` commented mapping; `deploy/check.py:148` `OPTIONAL_PORTS`; TrueNAS and Unraid have an
    empty field).
- **Host guard and CSRF**: `main.guard` (`main.py:330`): `_foreign_host` (:261) refuses a Host not among
  `PUBLIC_ORIGINS` names once those are set; POSTs to `/api/` need `X-Sanguity: 1` and a same-site Origin
  (`_same_site`, :227).
- **Trusted proxies**: the app's `FORWARDED_ALLOW_IPS` (Host settings), and the receiver's own
  `RECEIVER_TRUSTED_PROXIES` (`server_settings.py:255-280`), which refuses "every address" because its port is
  published. The sharing port is the same case.

## 4. Approaches considered

A. **Documentation only**: a reverse-proxy recipe per proxy (nginx, Caddy, Traefik, NPM, Cloudflare) listing the
   locations to expose. No code. But the allow-list lives in each person's proxy config, unchecked, and a mistake
   exposes everything. Fails "deny by default".
B. **A second nginx server block** (port 8082 in the web container) with only the share locations. Strong front, but
   nginx isn't in every deployment path the same way (built-in HTTPS serves directly; `python -m server` has none),
   so it needs a third copy of the rules in `https_guard` too; and the app can't tell which port a request came
   through without trusting a header nginx sets.
C. **A sharing listener in the app (recommended)**: a third uvicorn server in `python -m server`, as built-in HTTPS
   already is, whose ASGI wrapper marks each request `scope["sanguity.listener"] = "sharing"` (set by the listener,
   not a header, so nothing outside can claim it), serves the share page's files itself and refuses everything not
   in `route_policy.SHARING` before the app routes it. One implementation for every deployment; the same tests;
   reuses `https_guard`'s Limits, headers, head timeout and connection cap.

C is recommended: deny-by-default lives in the app, so a route added later is not reachable there unless someone adds
it to a two-entry table and the test.

## 5. The design

### 5.1 Settings (server_settings, restart settings; group "Sharing port", Settings → Install → General)
| Name | Kind | Default | Rule |
|---|---|---|---|
| `SHARING_PORT` | whole 1024-65535, or empty | empty (off) | Not the app's port, `HTTPS_PORT` or 8000 |
| `SHARING_ADDRESS` | origin | empty | `https://name[:port]` only, no path, no user info; a local name (`.lan`, `.local`, an RFC 1918 address) may be `http://` (as notify does, `net.local_address`). Required when `SHARING_PORT` is set |
| `SHARING_TLS` | choice: `off`, `builtin` | `off` | `builtin` needs built-in HTTPS's certificate set; warns if the certificate's names (`server_settings.certificate`) don't include the address's host |
| `SHARING_TRUSTED_PROXIES` | addresses/networks | empty | As `RECEIVER_TRUSTED_PROXIES`: never every address |

Restart settings (`server_settings.define`, tried then kept once healthy, #1121); `SHARING_PORT` is in `RISKY`
(confirmed first, as `HTTPS_CERT`). Help text says what it exposes in one sentence: "Only share links and calendar
feeds you mark for the internet answer on this port; the sign-in page, Settings and the rest of the app don't."
The published port is the container's: `.env` `SHARING_PUBLISHED_PORT` in the compose files (commented mapping,
like HTTPS), a port field in TrueNAS/Unraid/CasaOS, empty by default. Inside the container the default is 8444.
(designer's call: port numbers; published default 8732, after web 8730 and receiver 8731.)

### 5.2 Data (step SHR)
One step, SHR (the next free step when it lands):
```sql
ALTER TABLE share_links ADD COLUMN internet INTEGER NOT NULL DEFAULT 0;     -- 1: may be opened through the sharing port
ALTER TABLE calendar_feeds ADD COLUMN internet INTEGER NOT NULL DEFAULT 0;  -- 1: may be fetched through the sharing port
```
Existing links and feeds are 0: turning the port on exposes nothing made before. Plain integers, not secrets, so no
encryption and nothing for key rotation. docs/database.md: both columns in the share-link and calendar-feed sections.
(If owner decision 1 picks (a), no schema step.)

### 5.3 The listener
- `server/__main__.py`: when `SHARING_PORT` is set, `sharing_server(app, port, tls_files)` builds a uvicorn server
  like `https_server` (`proxy_headers=False`, `lifespan="off"`, `access_log=False`, `server_header=False`,
  `http=HeadInTime`, `limit_concurrency=MOST_CONNECTIONS`), with the built-in certificate when `SHARING_TLS=builtin`;
  started by `serve_once_started` after the main server; `healthy()` also needs it started. Refused at start (and by
  the page before saving) without a valid `SHARING_ADDRESS`, or in demo mode.
- `server/sharing.py` `sharing_app(app)`, outermost first:
  1. `Peer`: the client address is the connection's, unless the peer is in `SHARING_TRUSTED_PROXIES`, then the last
     untrusted address of `X-Forwarded-For` (as uvicorn's ProxyHeadersMiddleware). Every `X-Forwarded-*` header is
     then dropped (as `https_guard.ToBase`, #1518).
  2. `NginxHeaders(PAGE_HEADERS)` and, with `SHARING_TLS=builtin` and HSTS on, `Hsts`.
  3. `Only`: sets `scope["sanguity.listener"] = "sharing"`; strips the `Cookie` request header and any `Set-Cookie`
     response header; a per-address limit (120 requests a minute, all paths, in memory; 429 after) (designer's call);
     then:
     - `GET|HEAD /robots.txt`: `User-agent: *\nDisallow: /\n`;
     - `GET|HEAD` of a path in `route_policy.pages("sharing")`: the file from `WWW`, with `STATIC_TYPES`. The list is
       `share.html` and exactly the files it loads (section 3) plus the `fonts/*.woff2` its CSS names; `/` is a
       404 too (designer's call: no landing page that says what this is);
     - an API path whose `route_policy.verdict("sharing", ...)` is ALLOW: passed on, under `https_guard.Limits`;
     - anything else: the share route's bare `Not found.` 404 (`text/plain`, `no-store`), with no security-log line
       (scanners would flood it; DEBUG level logs the method and "(not served)").
  4. the app (`main.app`), whose `guard` sees the listener mark (5.4).
- No URL base on the sharing listener: it serves at the root of the sharing address (designer's call; the sharing
  address has no path).

### 5.4 Inside the app
- `main.guard`: the mode is `"sharing"` when `scope.get("sanguity.listener") == "sharing"`; `route_policy` refuses
  anything outside `SHARING` again (defence in depth if `Only` is ever bypassed). The host check uses
  `[SHARING_ADDRESS]` in place of `PUBLIC_ORIGINS` (an IP address still passes), and the cross-site check accepts an
  Origin equal to `SHARING_ADDRESS`.
- `_session` returns None on the sharing listener without reading the cookie (there is none; belt and braces).
- `routes_share_links.view`: on the sharing listener, a link with `internet=0` is treated as not found: the same bare
  404 and the same throttle count as a wrong token, so the port gives nothing away about LAN-only links.
- `routes_calendar.feed`: same for a feed with `internet=0`. The link back in each event is
  `config.public_address()` when set, else left out (a sharing-address link would 404) (`calendar.build` takes
  `base_url=None`).
- `share_links.viewed` adds `"via": "internet"` to the activity detail on the sharing listener, so the owner sees a
  link was opened from outside. Calendar fetches aren't logged (as today); `last_fetched` still updates.

### 5.5 Making links and feeds
- `POST /api/profiles/{pid}/links` takes `internet: bool` (owner, as today). Refused (400) when no sharing port is
  set. The answer's base is `SHARING_ADDRESS + "/"` when `internet`, else `given_base()` as today. Logged in the
  `link` create detail (`"internet": true`).
- Calendar `POST`, `rotate` and `PATCH` take `internet` (the feed's own person, as today); `PATCH` can turn it on or
  off later (it's the person's own feed); create/rotate answers give the sharing address as base when on. Logged in
  the `calendar` entries.
- Share links can't change after making (as today): to change internet reach, make a new link and revoke the old.
- GET listings include `internet` per link/feed and `sharing: {"address": ...} | null`.

### 5.6 What the owner sees
Sharing page, New share link (the existing dialog, one more control, shown only while a sharing port is set):
```
 Who is it for?   [Dr. Rivera            ]
 What it shows    [x] Labs  [ ] Journal ...
 For how long     [7 days ▾]
 [x] Can be opened from the internet
     at https://share.example.org. Without it, the link opens only on your home network.
 [Make the link]
```
Share link list: each link "From the internet" or "Home network only" in its meta line (text, not colour only).
Calendar feed card: the same checkbox in its settings; the address shown once uses the matching base.
Settings → Install → General → Sharing port:
```
 Sharing port
 Lets share links and calendar feeds you choose open from the internet, without the rest of Sanguity.
 Port              [8444   ]   (publish it from the container; then point your tunnel or proxy at it)
 Sharing address   [https://share.example.org]
 HTTPS             (•) Off: a tunnel or proxy in front serves HTTPS   ( ) Built-in certificate
 Trusted proxies   [172.18.0.0/16]
 Check: https://share.example.org/robots.txt answers from this server  [Check now]
```
"Check now" opens the sharing address's `/robots.txt` in a new tab, a link the admin follows (reviewer: a fetch from
the page to another origin is blocked by the CSP's `default-src 'self'`, and the server contacts nothing).
Accessibility: the checkbox has its explanation as `aria-describedby`; the badge is text; WCAG AA contrast.

### 5.7 Export, backup, deletion, demo, key rotation
- Export everything: unchanged (links and feeds aren't exported; they're tokens). Backups and restore carry the new
  columns with their tables (restore keeps today's share links and feeds per `backup.py`'s rules).
- Deleting a profile or account deletes its links/feeds as today.
- Demo mode refuses to start with `SHARING_PORT` set.
- Key rotation: nothing new (integer columns; tokens are hashes).
- Diagnostic report (#1118): names whether the sharing port is on, its TLS mode and whether trusted proxies are set,
  never the address.

### 5.8 Docs
README "Sharing links and feeds from the internet": what's exposed, Cloudflare Tunnel and Caddy examples pointing at
the sharing port only, the trusted-proxies note. docs/security-review.md: the access table gains a column-note "via
the sharing port: only links/feeds marked for the internet"; a section "The sharing port (#1339)". deploy/README.md
and each template: the optional port. `docker/allinone.py` docstring lists the port; the Dockerfile EXPOSEs it.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| Any app route reachable from the internet | `Only` refuses before routing (allow-list of 2 routes + named files); `guard` refuses again by `route_policy`; exhaustive test over every route |
| Session theft / login brute force | No sign-in routes; Cookie stripped in, Set-Cookie stripped out; `_session` returns None there |
| Token enumeration | Same bare 404 for wrong, expired, revoked and LAN-only tokens; existing throttles per address and per link/feed; extra per-address limit |
| Forged client address to dodge throttles | No forwarded header believed unless the peer is a trusted proxy; trusted proxies can't be "every address" |
| Links made for home use exposed when the port is turned on | Per-link/feed `internet` flag, default 0 for existing rows (decision 1) |
| DNS rebinding / foreign hosts | Host must be the sharing address's or an IP |
| Token in logs | No access log; uvicorn's off; DEBUG logs no path or query |
| Plain HTTP on the internet | Address must be https:// unless local; listener plain only for a TLS terminator in front |
| Slowloris / connection floods | `HeadInTime`, `MOST_CONNECTIONS`, `Limits` body caps (1 KB) |
| Search engines indexing | `robots.txt` disallow; `X-Robots-Tag: noindex` on every answer |
| The calendar link back revealing the LAN address | Uses `PUBLIC_ORIGINS` only if the admin set one (as today); otherwise omitted |
| Activity privacy | View logs keep the viewer's address as today (the owner's own records of who opened their link) |

## 7. Testing

Unit (`tests/test_sharing_port.py`, the sharing app built with `sharing.sharing_app(main.app)` in a TestClient):
- `test_only_the_listed_routes`: for every route in `api_routes()` × its methods, a request on the sharing app is the
  bare 404, except the two ALLOW ones; every page in `PAGES` other than `share.html` is 404; `/`, `/api/healthz`,
  `/api/me`, `/login.html`, `/sw.js` 404.
- `test_share_page_files_match_share_html`: parse `www/share.html`'s `src`/`href` and the fonts its CSS names: equal
  to `route_policy.pages("sharing")` (so a script added to the share page is served, and nothing else is).
- `test_internet_flag`: a link with `internet=0` is 404 on the sharing app and 200 on the main app; with
  `internet=1`, 200 on both; the 404 is byte-identical to a wrong token's; same for a feed.
- `test_no_cookies`: a request with a valid session cookie to the sharing app gets no session (the share view still
  works, `/api/me` 404); no answer has Set-Cookie.
- `test_forwarded_headers`: X-Forwarded-For from an untrusted peer is ignored (throttle keyed by the peer); from a
  trusted one, used; `*` refused as a setting.
- `test_host_and_origin`: a foreign Host 400; an Origin of the sharing address passes the CSRF check; another
  Origin 403.
- `test_settings`: address must be https (local http allowed); port collisions refused; `builtin` without a
  certificate refused; demo mode with a sharing port refuses to start.
- `test_making`: `internet` refused without a sharing port; answers' base is the sharing address; activity details.
- `test_calendar_link_back`: on the sharing listener without `PUBLIC_ORIGINS`, events have no URL.
- `test_schema_sharing`: an upgrade from the step before leaves existing links/feeds at 0.
- `test_b3`-style: `https_guard.Limits` on the sharing app caps the two routes as nginx does.
- `__main__`: `healthy()` false until the sharing server has started; it isn't started without `SHARING_PORT`.
- `deploy/check.py`: each template's optional port field, empty by default; compose's commented mapping.

Browser (`tests/browser_check.py` part `sharing`, app started with a sharing port): make a link with the internet
box ticked, open its address on the sharing port: the page draws its sections, a journal photo loads, Show all works;
the same link with the box unticked shows the share page's "not found" message there and opens on the main port;
`login.html` on the sharing port is 404; the Settings group saves and shows "Needs a restart"; axe clean on the
dialog and Settings group in both themes.

## 8. Slices (one PR each, in order)

1. **The sharing table** (after demo's slice 1, which builds `route_policy.py`, the `guard` hook and the exhaustive
   test helper: overview foundation F1): the `SHARING` table, `pages("sharing")` and the listener mark's mode. Done when: a test scope marked "sharing" gets 404 on every route but
   the two.
2. **Settings and step SHR**: the four settings with their checks, `RISKY`, the columns. Done when: settings tests
   and the upgrade test pass; the page shows the group.
3. **The listener**: `sharing.py` (Peer, headers, Only, static files, robots), `__main__` start and health, demo
   refusal. Done when: the only-listed-routes, files, cookies, forwarded and host tests pass.
4. **Links and feeds**: `internet` on make/rotate/patch, the views' checks, `via` in activity, the calendar link
   back. Done when: the flag, making and link-back tests pass.
5. **Pages**: the checkbox and badges on Sharing, the feed card, the Settings group with Check now. Done when: the
   `sharing` browser_check part passes, axe clean.
6. **Deployment and docs**: compose files, all-in-one, Dockerfile EXPOSE, TrueNAS/Unraid/CasaOS fields,
   `deploy/check.py`, README, security review, database.md. Done when: `deploy/check.py` passes.

## 9. Owner decisions

1. **Which links and feeds answer on the sharing port.** (a) All of them: a token is the credential on either port;
   no schema, simplest; but turning the port on exposes every link and feed already handed out for home use.
   (b) Only those marked "Can be opened from the internet" (step SHR; existing ones unmarked); the box ticked by
   default on new links while a sharing port is set, since that's why it was set up. (c) As (b) but unticked by
   default. **Pick: (b).**

Designer's calls: the listener lives in the app (4 C), not nginx; port numbers 8444 inside / 8732 published; plain
HTTP listener allowed only behind an https:// address; no URL base on the sharing listener; no landing page;
`robots.txt` disallow-all; no security-log line per refused path; share links stay unchangeable after making.

## Shared with demo mode (#1176)

Both are "a mode in which only listed routes and pages answer", so both use `server/route_policy.py`:
`route_of(scope)` (matched against `main.app`'s routes, so templates equal `tests/test_security_refresh.py` `ROUTES`
keys), `Verdict`, a table per mode (`SHARING` has two ALLOW entries, everything else HIDDEN; `DEMO` lists every
route), `pages(mode)`, and one test helper asserting a mode's table against `api_routes()`. The mode is chosen in
`main.guard`: the listener's mark first, then `config.DEMO`. Demo mode refuses a sharing port, so the two never
combine. (reviewer) The demo-mode design owns the module and its slice 1 lands first (overview F1); this design adds
its table and pages. Routes other 0.4.0 designs add (Household, Documents, What's new...) are not on the sharing
listener by construction: nothing to add for them.
