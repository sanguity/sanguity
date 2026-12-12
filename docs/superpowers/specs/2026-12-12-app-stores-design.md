# App stores: ready to submit to TrueNAS, Unraid, CasaOS and Umbrel (design)

2026-12-12. Written on `claude/0.4.0-designs`; the deploy files were read from origin/dev, which holds the 0.3.7
release. The owner's task (2026-12-12): make Sanguity ready for four stores:

- the **TrueNAS Apps catalog** (truenas/apps, community train);
- **Unraid Community Applications** (CA);
- the **CasaOS AppStore** (IceWhaleTech/CasaOS-AppStore, which ZimaOS also uses);
- the **Umbrel App Store** (getumbrel/umbrel-apps).

**The owner's rule: we submit nothing.** Each store's issue, pull request or forum thread goes out from the owner's
account, in the owner's words. TrueNAS's maintainers have pushed back on LLM-written PR text and on long lists of
facts (PRs 6497 and 6560). So this design delivers *readiness*:

- every file, image, asset, check and test each store needs;
- a way to keep all of it in step with each release;
- a short checklist per store of what the owner does to submit (§8).

It drafts no PR prose beyond a 2-3 line factual summary per store.

Owner decisions are in §9. Everything else is decided here and marked "(designer's call)".

**Decided by the owner on 2026-12-12 (§9):** Umbrel is left out of 0.4.0 (decision 1: (b)), so slice 6, §8.4 and the
`umbrel` deployment kind wait until Umbrel's store takes new projects; decisions 3 and 4 are kept for that day (key in
Umbrel's backups accepted and said; `SANGUITY_SETUP_CODE` for Umbrel only). Decision 2: the release token writes only
`sanguity/unraid-templates`. Decision 5: submit with 0.4.0. 0.4.0 therefore makes TrueNAS, Unraid and CasaOS ready.

## 1. Sources

The store rules were read on 2026-12-12 from each store's own repository and pages.

**TrueNAS: truenas/apps** (default branch `master`, HEAD `ca83c6a5`, 2026-12-11)
- `CONTRIBUTIONS.md`
- `.github/PULL_REQUEST_TEMPLATE/app_addition.md`
- `.github/scripts/ci.py`, `generate_metadata.py`, `check_metadata.py`, `port_validation.py`
- `.github/workflows/app-test-suite.yaml`, `renovate-config.js`
- `library/hashes.yaml`: the newest library is **2.3.23**
- the newest health app, `ix-dev/community/healthsave-observatory/` (added 2026-12-11)
- merged PRs #5740, #5925, #6075, #6865 (review comments)

**Unraid CA**
- https://ca.unraid.net/submit/help, `…/help/builders`, `…/help/repository-info-xml`, `…/help/xml-field-reference`,
  `…/help/repository-xml`
- the starter repository github.com/unraid/unraid-community-apps-starter (README, `ca_profile.xml`,
  `templates/example-app.xml`)
- the CA policies thread: https://forums.unraid.net/topic/87144-ca-application-policies-notes/

**CasaOS: IceWhaleTech/CasaOS-AppStore** (HEAD `00d7a65`, 2026-12-11)
- `CONTRIBUTING.md`
- `docs/specs/compose-and-x-casaos.md`, `docs/specs/assets-and-i18n.md`, `docs/faq/overview.md`, `build-output.md`
- `docs/guides/third-party-store-guide.md`, `docs/resources/recommended-third-party-stores.md`
- `.github/workflows/validator.yml`, `.github/actions/validate-compose/scripts/validate_compose.py`
- `scripts/build_dist.sh`
- IceWhaleTech/build-appstore-action `scripts/build_appstore.py`
- PRs #1061, #1086 (Nametag), #1141

**Umbrel: getumbrel/umbrel-apps** (HEAD `4a5123e`, 2026-12-12)
- `README.md` ("Getting an App on Umbrel", "App Store Standard")
- `AGENTS.md`, `.agents/skills/umbrel-package-app/SKILL.md` (the packaging rules quoted below), and the
  `umbrel-test-app` and `umbrel-update-app` skills
- `.github/PULL_REQUEST_TEMPLATE.md`, `.github/workflows/lint-apps.yml` (`.tools/lint-apps.mjs --check-images`)
- new-app PRs closed on 2026-12-08/09 (#6469, #6442); new-app PRs merged #5957 and #6291
- github.com/getumbrel/umbrel-community-app-store

**Sanguity (origin/dev)**
- `deploy/` (`README.md`, `check.py`, `truenas/`, `unraid/`, `casaos/`), `compose.release.yaml`
- `docker/app.Dockerfile` (stage `release`, `HEALTHCHECK`, `CMD allinone.py`), `docker/allinone.py`
- `.github/workflows/release.yml`, `check.yml` (jobs `templates` and `release-image`), `deploy-test.yml`, `arm.yml`
- `server/general.py` (`KINDS` and `UPDATE`)
- `server/main.py:229-272` (the Origin check), `server/config.py:242` (`PUBLIC_ORIGINS`), `nginx.conf` (locations)
- `tools/screenshots.py`, `docs/logo/`, `docs/screenshots/`

## 2. Where each store stands

### Verdicts

| Store | Verdict | In one line |
|---|---|---|
| TrueNAS | **Small gaps, one real one** | The app is built and CI renders it. It must move to the catalog's port range, library and category, and their deploy test has never run. |
| Unraid CA | **Small gaps** | The template is complete. It needs a template repository of its own, a support thread, and a pass through CA's new submit and scan flow. |
| CasaOS | **Small gaps** | The compose file passes their checks. It needs store assets in their repository, the per-service descriptions their reviewers still expect, and a store PR for each release. |
| Umbrel | **Real work, and the official store is closed to new apps** | New-app submissions are paused (README, 2026-12). Packages for new projects go in a **community app store** the developer runs. The work: an Umbrel package, setup without reading logs, image digests, and paths that work without an Umbrel login. |

### What Sanguity already has (all stores)

- One public multi-arch image, `ghcr.io/sanguity/sanguity`, for linux/amd64, arm64 and arm/v7. `release.yml`'s
  `image` job builds it and checks that each platform starts.
- The four-service shape (setup, app, web, receiver) and the all-in-one container (`docker/allinone.py`), both
  tested in `check.yml`'s `release-image` job.
- Health checks on every long-running service. Setup's is turned off.
- Hardening on every service: read-only root filesystem, `cap_drop: [ALL]`, `no-new-privileges`.
- `deploy/check.py`, which checks:
  - each template against `compose.release.yaml`;
  - that the versions match the release (`--version`, run by `release.yml`);
  - that a TrueNAS render with their pinned library matches.
- `deploy-test.yml`: a clean install and an upgrade with the published image (compose only).
- `SANGUITY_DEPLOYMENT` for each kind of install. About and the update notice (#1597) name each store's own update
  button (`general.py:66-80`).

### Gaps, store by store

**TrueNAS** (`deploy/truenas/sanguity/`)

| Requirement (source) | Today | Gap |
|---|---|---|
| Default ports unique across the catalog, in 30000-40000; take the next free ones from `port_validation.py`; test values use a port other than the default (CONTRIBUTIONS) | 8730, 8731, 8443 | **Move to two free 30xxx ports**, plus a third for HTTPS. The test values use other ports. |
| `lib_version` = the newest library (`hashes.yaml`) | 2.3.19 | 2.3.23; bump the pinned library commit in `check.yml` with it |
| Exactly one category; `health` exists (healthsave-observatory, wger) | `productivity` | `health` |
| Icon and screenshots must be at `https://media.sys.truenas.net/apps/<name>/…`; anything else is a hard error. The reviewer uploads what the PR links to (CONTRIBUTIONS, "About icons and screenshots") | raw.githubusercontent URLs | Keep our URLs in the repo copy; the submission swaps them for the reviewer's. `check.py` allows either host. Ship a 1024 px PNG and an SVG icon to attach. |
| Generated metadata (`item.yaml`, `capabilities`, `run_as_context`, `risks`, `lib_version_hash`, `maintainers`, the `x-readme` block in `README.md`) must not be stale: `check_metadata.py` fails the PR | Hand-written `item.yaml`; no `risks` key; empty `lib_version_hash` | Generate these with their `generate_metadata.py` in the deploy test (§4.4) and commit the result. |
| One-shot helper container: `setup_as_helper()` (restart on-failure:1, health check off) | Sets the restart policy and health check by hand | Use `setup_as_helper()`. |
| Every container listed in `questions.yaml`'s labels and network container enums | Not checked | Add the enums, and have `check.py` check them. |
| An internal network for containers that talk to each other (#6075 review); in the earlier review notes (memory, 2026-11-30) | None | The library's internal network for the four services. |
| App `README.md` is "just a description", starting `# Title` with only simple inline tags (#5925, the metadata check) | A long operator README | Cut it to a short description. The operator notes stay in `deploy/truenas/README.md`. |
| No bundled scripts or extra files (#5740, #6865) | None | Met. |
| Optional settings belong in `additional_envs`, not as questions (#5925) | Two legacy questions, `public_origins` and `cookie_secure` (#1158) | **Remove them from the catalog copy.** They exist only to carry old custom-app installs into Settings, and a catalog install has none. |
| `tpl.notes.add_info` for first-run steps | Not used | Add a note: "The setup code is in the app container's logs and in `setup-code.txt` in the data folder." |
| The deploy test: their `ci.py` renders each test values file and runs `docker compose up --wait --wait-timeout 600` | Never run | **Run it in our CI** (§4.4). |
| Image digest-pinned, `"X.Y.Z@sha256:…"`; Renovate bumps tag and digest daily | Tag only | Filled in from the release's digest file (§4.2). |
| First an issue, then a draft PR; an "AI" disclosure checkbox; inclusion at the team's discretion | n/a | The owner's checklist (§8.1) |

**Unraid CA** (`deploy/unraid/sanguity.xml`)

| Requirement (source) | Today | Gap |
|---|---|---|
| Submit through ca.unraid.net (`/submit/new`, then Validate, then Scan, then Submit for review) from a **public repository** that has an OSI LICENSE at its root, a `ca_profile.xml` with a non-empty `<Profile>`, and `templates/<app>.xml` (submit help pages; starter repo) | The template is a subfolder of the main repository | **A templates repository of its own** (decision 2), e.g. `sanguity/unraid-templates`: LICENSE (AGPL-3.0, OSI-approved), `ca_profile.xml`, `templates/sanguity.xml`. Whether CA takes a subfolder is not documented, so we don't rely on it. |
| `<TemplateURL>` is the raw URL of that exact file | Points into the main repository | Point it at the templates repository. |
| `<Support>`: a forums.unraid.net thread is the norm (starter template); `<Forum>` in `ca_profile.xml` | GitHub issues | The owner opens the thread in Docker Containers (§8.2); the template gets its URL. `<Project>` stays the GitHub repository. |
| Overview is plain text; anything that looks like an HTML tag breaks policy | Plain text with `[br]` | Met. `check.py` refuses `<` and `>` in it. |
| `<Screenshot>` (repeatable), `<ReadMe>`, `<ExtraSearchTerms>`, `<Date>`, `<License>`, `<Requires>` | None | Add them. `<Requires>` names the first step ("the setup code is in the container's log") and the key folder. |
| ExtraParams: "security checks may rewrite or reject unsafe values" (field reference) | `--restart unless-stopped` plus the capability flags (#1643) | Keep them; Validate/Scan says whether any are refused. Settings' Restart now (#1121) needs the restart policy, so if Scan refuses it, the all-in-one supervisor must restart the app itself. That fallback is a slice of its own only if needed. |
| Two-factor authentication on the GitHub organisation that publishes the image (policy 4) | Unknown | The owner checks it (§8.2). |

**CasaOS** (`deploy/casaos/Sanguity/docker-compose.yml`)

| Requirement (source) | Today | Gap |
|---|---|---|
| Top-level `name`, reverse-domain `x-casaos.id`, `docker compose config -q`, and the v2 build passing (`validate_compose.py`, `validator.yml`) | Checked by `check.py` and `check.yml` | Met. Also run their build (§4.4). |
| The build pins each image to a digest for every architecture listed, and fails if one is missing (`build_appstore.py`) | `amd64`, `arm64`, `arm`, all built | Met once the image is public. |
| `version` is plain semver; anything else is dropped from `index.json` | `"0.3.7"` | Met. |
| Category from `category-list.json`; there is no Health category | `Productivity` | Met (designer's call: Productivity over Others). |
| Icon (SVG preferred), screenshots `screenshot-{n}`, optional thumbnail (Nametag's is 1200×630), all **inside `Apps/<Name>/`** and linked through `cdn.jsdelivr.net/gh/IceWhaleTech/CasaOS-AppStore@main/Apps/<Name>/…`; a missing file fails the build; raster images are converted to WebP and anything wider than 1280 px is shrunk | Links to raw.githubusercontent; no thumbnail of the right shape | The store bundle (§4.2) holds `icon.svg`, `thumbnail.png` (1200×630) and `screenshot-1..4.png` (1280×800), with the compose file linking them through jsDelivr. |
| Per-service `x-casaos` descriptions (envs, ports, volumes): the docs call them legacy, but 148 of 183 apps have them and the v1 zip still uses them | `check.py` *requires their absence* | Add them. `check.py` now requires them for every port, volume and variable. |
| ZimaOS reads the compose file twice, so `$`/`$$` in a `command` arrives empty (PR #1086) | No `$` in any command | Met. `check.py` keeps it that way. |
| A PR for each release (tag, `version`, `release_notes`); new-app review took 4-34 days; 211 PRs open | n/a | Release bundle (§4.2); owner's checklist (§8.3) |

**Umbrel** (nothing in `deploy/` yet)

| Requirement (source) | Sanguity today | Gap or conflict |
|---|---|---|
| **New apps aren't taken now.** "Built something new? For now, start with a community app store"; the official route is an app request, later (README) | n/a | **The route is a community app store we run** (decision 1): `sanguity/umbrel-app-store` from Umbrel's template. App IDs carry the store prefix (`sanguity-sanguity`); we host the icon and gallery ourselves; there is no review. |
| Layout: `<id>/umbrel-app.yml`, `docker-compose.yml`, `data/…/.gitkeep`; `storage: {dataRoot: data}`; mounts only directories under `${APP_DATA_DIR}/data/` (SKILL "Persistence") | n/a | New package (§6.4). |
| "App Store Standard": understood from the browser after install, "without SSH, CLI access, **log scraping**" (README); "do not use logs as the primary onboarding path" (SKILL) | **The setup code is in the log** and in `data/setup-code.txt` | **Conflict.** Fix: the setup code can come from the container (`SANGUITY_SETUP_CODE`), and Umbrel shows it with `deterministicPassword: true` (§6.4, decision 4). |
| `app_proxy`: Umbrel's login stays **on** for apps with their own sign-in; narrow `PROXY_AUTH_WHITELIST` for "companion apps, mobile clients, webhooks"; "treat whitelisted paths as public" (SKILL "app_proxy") | Share links (`/share.html`, `/api/share/view`) and the calendar feed (`/api/profiles/N/calendar.ics`) are opened by people and programs with no Umbrel login | Whitelist exactly those paths plus the static files they load (`/css/*`, `/js/*`, `/fonts/*`, `/icons/*`). Each is already protected by its own token (`nginx.conf:98,116`). Overlaps the sharing-only port (#1339, §7). |
| Extra raw ports allowed "for companion-client endpoints", explicit `"host:container"`, unique across the store (lint) | The phone receiver on 8731 | Allowed. It authenticates with per-profile secrets, as everywhere. Take a port the lint shows as free (§6.4). |
| Folders owned by 1000:1000; `user: "1000:1000"` is the norm; `cap_add` is a lint warning to justify | Setup runs as root with three capabilities in compose | Run setup as 1000:1000 with no capabilities, as the TrueNAS app does after its permissions container. |
| Umbrel backups include all app data, and "do not exclude … encryption keys" from `backupIgnore` | Key folder kept apart from data and backups (a hard line in every template, `check.py`) | **Conflict.** On Umbrel the key must sit in `data/key/` and goes into Umbrel's backups with the data (decision 3). |
| Images: `repo:tag@sha256:<index digest>`, public, amd64 and arm64 (lint `image.pinned`, `image.pullable`, `image.architecture`); no `build:` | Tag only | Digest from the release (§4.2). |
| Users open the app at any hostname or IP, over HTTP or HTTPS (umbrelOS 2.0 serves the port over both) | The Origin check accepts the host the request was sent to (Host or our nginx's X-Forwarded-Host, `main.py:229-272`); passkeys need HTTPS | Should work with no `PUBLIC_ORIGINS`; the Umbrel test confirms it. Don't set `requiresHttps` (designer's call): passwords work over HTTP, and passkeys work on Umbrel's HTTPS address. |
| No `health` category: ai, automation, bitcoin, crypto, developer, files, finance, media, networking, social | n/a | `files` (designer's call; wger and endurain sit under social or files) |
| Testing: install, open in the browser, restart, data kept, update path, on amd64 and arm64 (the test skill; PR template) | n/a | §4.4 and §8.4 |

## 3. Things about Sanguity that clash with a store, and the answer to each

| Sanguity trait | TrueNAS | Unraid | CasaOS | Umbrel |
|---|---|---|---|---|
| Encryption key folder apart from the data | Its own ix_volume; expect a reviewer to ask why: answer in one line | Its own appdata folder, already | Its own folder, already | Must be under `data/`, so it's in Umbrel's backups (decision 3) |
| Setup code from the log | `tpl.notes.add_info` | `<Requires>` and Overview | `tips.before_install`, already | `SANGUITY_SETUP_CODE` = `${APP_PASSWORD}`, shown by Umbrel |
| Phone receiver's second port | A second 30xxx port | Port field, already | Extra published port, already | Raw port, allowed for companion clients |
| HTTPS | The 8443 field, unpublished by default, with a 30xxx default. A reviewer may prefer the catalog's certificate pattern (actual-budget); if asked, that is a follow-up, not a blocker (designer's call). | Port field, already | Commented out, already | Umbrel serves HTTPS itself; no 8443 |
| PUID/PGID | 568 with the permissions container | 99:100, root supervisor | `$PUID:$PGID`, root setup | 1000:1000, no root |
| Several containers from one image | No rule against it; several `add_container` calls on one image key | All-in-one | Precedent: Nametag (4 services, a one-shot init) | Allowed ("one service per process") |
| ARM | amd64 only (TrueNAS) | amd64 | amd64, arm64, arm | amd64, arm64; extra arm/v7 is harmless |
| Registry ghcr.io | Preferred | Starter uses it | 36 apps use it | Allowed (Buzz) |
| Health checks | Required by the library; met | Image `HEALTHCHECK`; met | Met | Recommended; met |
| Versions by release | Renovate, daily, digest | `:latest`; Unraid compares digests | A store PR each release | We push to our own store each release |

## 4. Shared work

### 4.1 One source for the store metadata (`deploy/store.yaml`)

The words and pictures are spread across four formats today, and they already differ. For example:
- the CasaOS tagline is "Your medical records, claims and wearable data on one private timeline";
- TrueNAS's description is "Your medical records, insurance claims and wearable data on one private timeline, on
  your own server".

A new file, `deploy/store.yaml`, holds what is the same everywhere:
- the name, tagline, short and long description (plain-text paragraphs), keywords, and the "not medical advice"
  line;
- links (home, repo, support per store, changelog, docs);
- the first-run note;
- the key note;
- the icon source (`docs/logo/sanguity-mark.svg`);
- the screenshot list (names from `tools/screenshots.py`);
- per store: the category, ports and folder descriptions.

A new generator, `deploy/stores.py`, writes the **metadata parts** of each store's files from it:
- TrueNAS: `app.yaml`'s title, description, keywords, category and screenshots; `README.md`; the `questions.yaml`
  descriptions.
- Unraid: Name, Overview, Category, Icon, Screenshot, Requires, the Config descriptions.
- CasaOS: the `x-casaos` block and the per-service descriptions.
- Umbrel: `umbrel-app.yml`.

The **service shapes stay hand-written** in each template, because `check.py` already compares those with
`compose.release.yaml` (designer's call: generating Jinja for TrueNAS from a model would be harder to review than
the template, and their reviewer wants the catalog's own pattern).

`python3 deploy/stores.py --check` regenerates everything in memory and fails, naming the file and field, when a
committed file differs. The `templates` job in `check.yml` runs it, and `changes.py` already starts that job for
`deploy/*`.

### 4.2 Image digests and the store bundle at each release

The templates in the tagged tree can't hold the digest of an image built from that tree. So the digest goes into a
file attached to the release:

1. In `release.yml`'s `image` job, `docker/build-push-action` already returns the **index digest** of the
   multi-platform push (`steps.<id>.outputs.digest`). Give the step an `id` and output it.
2. Check it: `docker buildx imagetools inspect $IMAGE:$VERSION` lists linux/amd64, linux/arm64 and linux/arm/v7, and
   its index digest equals the output.
3. A new job, `stores`, runs after `release` (the package is public by then):
   `python3 deploy/stores.py bundle --version $VERSION --digest $DIGEST --out dist/`. It writes, ready to copy:
   - `truenas/sanguity/` (tag `"X.Y.Z@sha256:…"`);
   - `unraid/` (`ca_profile.xml`, `templates/sanguity.xml`, LICENSE);
   - `casaos/Sanguity/` (compose with jsDelivr links, plus `icon.svg`, `thumbnail.png`, `screenshot-N.png`);
   - `umbrel/` (the community store: `umbrel-app-store.yml`, `sanguity-sanguity/` with the digest pinned, icon and
     gallery URLs);
   - `image-digest.txt`.

   It uploads `store-files-X.Y.Z.tar.gz` and `image-digest.txt` to the release.
4. A prerelease gets no bundle; stores take releases only.

Keeping the two repositories of our own in step (Unraid templates, Umbrel community store) is decision 2. The pick:
the `stores` job pushes the bundle's folders to them with a fine-grained token that can write only those two
repositories. That is no submission to anyone: they are our repositories.

### 4.3 Assets (`tools/make_store_assets.py`, into `docs/stores/`)

Per the memory note on the logo, assets come from `tools/make_*.py`. A new script draws everything from the mark SVG
and the screenshots.

| Asset | Sizes | For |
|---|---|---|
| `icon.svg` | the mark, square, no rounded corners (Umbrel rounds them itself) | CasaOS (SVG preferred), Umbrel, attached to TrueNAS |
| `icon-1024.png`, `icon-512.png`, `icon-256.png` | transparent background, mark centred with a 10 % margin | TrueNAS attachment (high-resolution PNG), Unraid `<Icon>`, Umbrel |
| `thumbnail-1200x630.png` | the banner layout (`make_banner.py`) | CasaOS thumbnail |
| `screenshot-N-1280x800.png` | from `tools/screenshots.py` (1440×900, scaled) | CasaOS (wider than 1280 is shrunk anyway) |
| `gallery-N-2160x1350.png` | captured at a device scale of 1.5 | Umbrel gallery (same shape as Umbrel's own 2160×1350 WebP); TrueNAS attachments |

The screenshots are the README's: fictional demo data, no real records, fixed clock (`tools/screenshots.py`). Four
are picked for stores (designer's call): `overview`, `trends`, `timeline`, `costs`, plus Documents once DOC-1 lands.
They show what the release shows, so they are taken again in the release that changes those pages. The release
checklist gets one line: run `tools/make_store_assets.py` after `tools/screenshots.py`.

Hosting:
- TrueNAS rehosts the attachments on media.sys.truenas.net.
- CasaOS keeps them in its repository.
- Unraid and our Umbrel store link to raw.githubusercontent URLs on `main`.

`main` changes only at a release (branch model), so those links show the released version.

### 4.4 Deploy tests per store, in CI

`deploy-test.yml` gains a job per store. Each runs after a release with the published image, and by hand
(`workflow_dispatch`) for any version:

| Store | Test | Runnable in CI? |
|---|---|---|
| TrueNAS | Clone truenas/apps at a pinned commit and copy in the bundle's `ix-dev/community/sanguity`. Run `generate_metadata.py` and fail if it changes anything. Run `python3 .github/scripts/ci.py --app sanguity --train community --test-file basic-values.yaml`, which renders and runs `docker compose up --wait`, healthy within 600 s. Then the smoke test's sign-in through the published port. | Yes (Docker on the runner) |
| Unraid | Turn the XML into the exact `docker run` it would make: every Config as `-p` / `-v` / `-e`, plus ExtraParams; `deploy/stores.py unraid-run`. Run it, wait for healthy, run the smoke test. `release-image` already does this by hand-written flags; it should use the generated ones. | Yes. CA's Validate/Scan stays the owner's. |
| CasaOS | Copy `Apps/Sanguity/` from the bundle into a clone of the AppStore at a pinned commit and run their `scripts/build_dist.sh` (build-appstore-action v1.1.2), which pins digests per architecture and fails on a missing asset. Then `AppID=sanguity PUID=… PGID=… TZ=UTC docker compose up --wait` and the smoke test. | Yes |
| Umbrel | Clone umbrel-apps at a pinned commit, copy the package in under its official id, and run `npm run lint:apps -- sanguity --check-images` (lint only, no device). The full install test needs umbrelOS (`ghcr.io/getumbrel/umbrelos` in Docker, privileged). | The lint runs in CI. The install runs by hand: on the dev box, or the owner's machine (§8.4). |

A PR run of the `templates` job also runs:
- the TrueNAS render (already does);
- the CasaOS `docker compose config` (already does);
- the Umbrel lint *without* `--check-images`;
- `stores.py --check`.

So drift fails on the PR, not at the release.

### 4.5 `check.py` changes

- Store ports (TrueNAS 30xxx, Umbrel), read from `store.yaml`.
- TrueNAS:
  - the `health` category;
  - `lib_version` equals the library pinned in `check.yml`;
  - `setup_as_helper`;
  - the container enums;
  - the legacy questions gone;
  - icon and screenshot host allowed: raw.githubusercontent or media.sys.truenas.net.
- CasaOS: per-service `x-casaos` **required**, which replaces today's "has no legacy per-service x-casaos"; no `$`
  in commands.
- Umbrel: the same four services and mounts as `compose.release.yaml`, with Umbrel's allowed differences:
  - every mount under `${APP_DATA_DIR}/data/`, the key at `data/key`;
  - setup as `1000:1000` with no `cap_add`;
  - an `app_proxy` service with environment only;
  - the whitelist exactly the share and calendar paths;
  - `SANGUITY_DEPLOYMENT=umbrel`.
- `deployments()` gains `umbrel`.

## 5. Changes in Sanguity itself

1. **`SANGUITY_SETUP_CODE`** (a container variable in `config.CONTAINER`, with why). When set and no account exists,
   it is the setup code instead of a generated one. It is normalised the way a typed code is (#1428): letters and
   digits, upper case. It is never written to `setup-code.txt` or the log: the log says "The setup code is the one
   your app store shows". Once the first account exists it does nothing, as today's code. Only the Umbrel package
   sets it, to `${APP_PASSWORD}`, a 64-character hex value Umbrel derives per install and shows with
   `deterministicPassword: true`.
   - The setup page's hint (`general.where_code()`) names "Umbrel: the app's page, Default password" for that kind.
   - Tests: the code from the environment is accepted and the generated one isn't made; it is refused after the
     first account; it never appears in the log, the file or the diagnostic report.
2. **A new deployment kind, `umbrel`**, in `general.KINDS`:
   - name "Umbrel app";
   - settings: "the app's Settings in umbrelOS";
   - logs: "umbrelOS: the app's ⋯ menu, Troubleshoot";
   - mounts: `~/umbrel/app-data/sanguity-sanguity/data/…`.

   And in `UPDATE`: "back up, then in umbrelOS: App Store, Updates, Sanguity, Update". `tests/test_outside.py`
   compares these with README's Updating section, which gains an Umbrel paragraph.
3. **Unraid**, only if CA's Scan refuses `--restart`: the all-in-one supervisor restarts the app after Restart now
   (#1121) by itself. Decided when Scan answers; not built otherwise.

There are no schema steps.

## 6. Slices (one PR each, in order)

1. **Store metadata source and drift check.**
   - Adds `deploy/store.yaml` and `deploy/stores.py` (`--check`; writes the metadata parts).
   - Regenerates the TrueNAS, Unraid and CasaOS metadata from it. The texts become the same everywhere.
   - Adds `check.py`'s CasaOS per-service descriptions.
   - Wires the `templates` job.

   *Done when* the job fails on a hand edit to any generated field and passes after `stores.py`. CasaOS
   `docker compose config` still passes.

2. **Store assets.**
   - Adds `tools/make_store_assets.py` and `docs/stores/` (the icons, thumbnail, screenshots and gallery in §4.3) from
     the demo screenshots.

   *Done when* the files are at the stated sizes (a test reads the PNG headers), the icon has a transparent
   background, and the templates link them.

3. **TrueNAS catalog conventions.**
   - Ports 30xxx from `port_validation.py` (README, `general.KINDS`, and the defaults the update and Install pages
     name all follow).
   - Library 2.3.23 and the pinned commit; category `health`.
   - `setup_as_helper()`, an internal network, the container enums.
   - The legacy questions removed; `add_info` for the setup code.
   - The short app `README.md`, with the operator notes kept in `deploy/truenas/README.md`.
   - The generated metadata committed.
   - `check.py` updated.

   *Done when* `check.py --truenas-lib` passes at 2.3.23 and the metadata generator changes nothing.

4. **Release digest and store bundle.**
   - The `image` step outputs the index digest, checked against `imagetools inspect`.
   - The `stores` job writes and attaches `store-files-X.Y.Z.tar.gz` and `image-digest.txt`.
   - A test of `stores.py bundle` with a fake digest: every image is `X.Y.Z@sha256:…`, CasaOS links go through
     jsDelivr, and the Umbrel id carries the prefix.

   *Done when* a dry run (`workflow_dispatch` on a prerelease-style tag in a fork, or the job's script run locally)
   produces the bundle.

5. **Store deploy tests.** `deploy-test.yml` jobs for TrueNAS (`ci.py`), CasaOS (`build_dist.sh` + up) and Unraid
   (the generated `docker run`), each with the smoke test's sign-in.

   *Done when* all three pass against 0.3.7 run by hand. Run them against 0.3.7 first: TrueNAS still needs slice 3
   on top, so that run uses the bundle from slice 4 locally.

6. **Umbrel package and community store.**
   - Adds `deploy/umbrel/`: `umbrel-app-store.yml` and `sanguity-sanguity/`.
   - `umbrel-app.yml`: manifestVersion 1, `storage: {dataRoot: data}`, category files, `deterministicPassword: true`,
     `port` free in umbrel-apps, `path: ""`.
   - `docker-compose.yml`:
     - `app_proxy` with `APP_HOST: sanguity-sanguity_web_1`, `APP_PORT: 8080`, and the whitelist
       `/share.html,/api/share/view,/api/profiles/*/calendar.ics,/css/*,/js/*,/fonts/*,/icons/*`;
     - the receiver on a free raw port;
     - all mounts under `${APP_DATA_DIR}/data/` with `.gitkeep`;
     - setup as 1000:1000;
     - `restart: on-failure` per the packaging rules, except setup;
     - `SANGUITY_SETUP_CODE: ${APP_PASSWORD}`.
   - The Sanguity changes in §5 (1, 2).
   - The Umbrel lint in the `templates` job.

   *Done when*:
   - lint passes;
   - check.py's Umbrel checks pass;
   - the hand test in §8.4 passes on umbrelOS: install; open over HTTP and HTTPS; set up from the shown code without
     logs; a share link and the calendar feed open in a browser not signed in to Umbrel; phone upload on the raw
     port; restart; update from the previous bundle.

7. **Unraid templates repository and CasaOS submission copy.**
   - The `stores` job pushes the Unraid and Umbrel folders to `sanguity/unraid-templates` and
     `sanguity/umbrel-app-store`, if decision 2 is yes.
   - `<TemplateURL>` and `<Support>` updated.
   - `deploy/*/README.md` "Submitting" sections cut down to point at §8 (one place).

   *Done when* both repositories are filled by a release and Umbrel's "add community app store" URL lists Sanguity.

8. **Release checklist.**
   - CONTRIBUTING.md's "Making a release" gains: take the screenshots again if pages changed (slice 2's script).
   - Then, after the release: the CasaOS store PR (owner), and check the TrueNAS Renovate PR within two days.

   *Done when* the checklist names each store's step.

Slices 1-2 come before 3; 4 before 5-7. Slice 6 depends on §5. Slices 2 and 6 want the 0.4.0 pages in the
screenshots, so they run after the demo data of 0.4.0's features (demo-mode slice 5, overview F4).

## 7. Overlaps with other 0.4.0 work

- **Updater (#1598).** Its non-goals list TrueNAS, Unraid, CasaOS and the all-in-one container as having their own
  update buttons; **add Umbrel** (umbrelOS's own Update). The update notice (#1597) can show a release before a store
  has it:
  - TrueNAS's Renovate runs daily, then waits for review;
  - CasaOS needs our PR merged (4-34 days so far);
  - our own Umbrel and Unraid sources are the same day.

  So for the store kinds the notice adds one line: "Your app store may take a few days to offer it." (part of slice
  6's `UPDATE` text; designer's call). The updater container itself must never be in a store template:
  - it needs the Docker socket, which Umbrel forbids and TrueNAS refuses ("apps that touch the TrueNAS host");
  - `check.py` checks that no store template mounts `/var/run/docker.sock`.
- **Demo (#1176).** Store screenshots come from the same fictional demo data and `tools/screenshots.py`. Every 0.4.0
  feature adds its demo data (overview F4), so the store pictures can show 0.4.0's pages once those slices land. The
  public demo site, if it runs, is a better "Try it" link for every store's description than screenshots alone. When
  it exists, `store.yaml` gains a `demo` URL (designer's call, not a blocker).
- **Sharing-only port (#1339).** On Umbrel it is the cleaner answer to share links behind Umbrel's login: a raw port
  that serves only sharing, instead of whitelisting paths on the main port. When #1339 lands, the Umbrel package
  publishes it, and the whitelist shrinks to the calendar feed. Until then, the whitelist.
- **Off-site backups (#156).** On Umbrel the key sits in Umbrel's backups (decision 3). Sanguity's own off-site
  copies stay encrypted with their own passphrase, so nothing changes there.

## 8. The owner's submission checklists

Each list is what the owner does, in order. The "Summary" is the only text to paste or adapt; everything else is
a file to attach or a box to tick. All files come from the release's `store-files-X.Y.Z.tar.gz`.

### 8.1 TrueNAS (truenas/apps)

1. Open an issue on truenas/apps (their template asks for an issue before a PR) in your own words. Attach
   `docs/stores/icon.svg` and `icon-1024.png`, and two `gallery-N` images.
2. Fork truenas/apps and copy `truenas/sanguity/` from the bundle to `ix-dev/community/sanguity/`.
3. Open a **draft** PR linking the issue. Tick the template's boxes honestly, including the AI disclosure: the files
   were prepared with an AI assistant. Our CI already ran their `ci.py` on this exact folder (link the deploy-test
   run).
4. When the reviewer gives the media.sys.truenas.net URLs, replace the icon and screenshot URLs (the only change).
5. Afterwards: Renovate proposes each release; if it hasn't within two days, open an issue there (their rule).

Summary: "Sanguity: self-hosted medical records, claims and wearable data, encrypted at rest. AGPL-3.0, image
ghcr.io/sanguity/sanguity (amd64/arm64), four containers from one image, runs as 568. Tested with ci.py."

### 8.2 Unraid Community Applications

1. Confirm two-factor authentication is on for the GitHub organisation (CA policy 4).
2. Check that `sanguity/unraid-templates` is public and holds what the release put there: LICENSE, `ca_profile.xml`,
   `templates/sanguity.xml`.
3. Open a support thread in forums.unraid.net → Docker Containers, titled "[Support] Sanguity". Paste its URL into
   `store.yaml`'s Unraid support link; the next release (or a manual run of `stores`) puts it in the template.
4. At ca.unraid.net: Submit, give the repository, then Validate, Scan, and Submit for review once every scan check
   passes. Track it under Submissions.

Summary (the thread's first post and the profile): "Sanguity keeps your medical records, insurance claims and
wearable data on one private timeline on your server. Set-up code is in the container log. Keep a copy of the
Encryption key folder apart from your backups."

### 8.3 CasaOS AppStore

1. Fork IceWhaleTech/CasaOS-AppStore and copy `casaos/Sanguity/` from the bundle to `Apps/Sanguity/` (compose, icon,
   thumbnail, screenshots).
2. Optional: run `./scripts/build_dist.sh` locally. Our CI ran it on the same folder.
3. Open one PR for the one app. Their CONTRIBUTING asks you to say it's a new app, what it does, and how you
   validated it.
4. For each later release: a PR replacing `Apps/Sanguity/` with the new bundle's folder, titled as theirs are
   (`chore(sanguity): update to X.Y.Z`).

Summary: "New app: Sanguity, self-hosted medical records, claims and wearable data (AGPL-3.0, ghcr.io, amd64/arm64/arm).
Four services from one image. Validated with docker compose config, build_dist.sh and an install test."

### 8.4 Umbrel

There is nothing to submit to Umbrel itself today.

1. Check that `sanguity/umbrel-app-store` is public and that the release filled it.
2. Hand test on umbrelOS, amd64 and, if you have one, a Pi:
   - add the store by URL in umbrelOS (App Store → ⋯ → Community App Stores) and install Sanguity;
   - set up with the code Umbrel shows;
   - restart, and update from the previous release's store.
3. Link the store from the README's install section (slice 7 adds the line; you approve the wording).
4. Later, when Umbrel reopens submissions or Sanguity has users asking for it: open an **App request** on
   getumbrel/umbrel-apps saying you develop it. Umbrel then packages it, or invites a PR.

Summary for the app request: "Sanguity: self-hosted medical records, claims and wearable data, encrypted at rest.
I develop it. A community-store package exists at sanguity/umbrel-app-store (amd64/arm64, digest-pinned)."

## 9. Owner decisions

1. **Umbrel: run our own community app store now.** The official store is closed to new projects; staff closed new-app PRs on 2026-12-08/09.
   - (a) Run `sanguity/umbrel-app-store` now, and send an app request later.
   - (b) Skip Umbrel until submissions reopen.

   **Decided (owner 2026-12-12): (b), skip Umbrel until submissions reopen.** Designer's pick was (a): it costs one repository and the release pushes to it. Users get an install today, and later an app
   request has a working package to point at.

2. **Two repositories of our own, kept in step by the release.** These are `sanguity/unraid-templates` (CA needs a
   repository with LICENSE, `ca_profile.xml` and `templates/`) and `sanguity/umbrel-app-store`.
   - (a) The `stores` job pushes to both with a fine-grained token that can write only those two.
   - (b) The owner copies the bundle by hand each release.

   **Decided (owner 2026-12-12): (a), for `sanguity/unraid-templates` only while Umbrel waits.** Designer's reason: Umbrel needs a new digest every release, and a forgotten copy leaves Umbrel users a release behind.
   The token can't touch the main repository.

3. **On Umbrel, the encryption key is in Umbrel's own backups with the data.** Umbrel's rules forbid both mounting
   outside `data/` and excluding keys from its backups. Every other template keeps the key apart.
   - (a) Accept it on Umbrel, and say so in the package description and Install → Backups.
   - (b) Leave Umbrel out.

   **Decided (owner 2026-12-12): (a), for when Umbrel is taken up.** Designer's reason: it is the platform's norm for every app, Umbrel's backup is the user's own, and the description
   tells them to keep the key's copy elsewhere if their Umbrel backups leave the house.

4. **The setup code from the environment (`SANGUITY_SETUP_CODE`), used by Umbrel only.** This adds one container
   variable, a value only the Umbrel owner can see.
   - (a) Add it.
   - (b) Skip setup codes when `SANGUITY_DEPLOYMENT=umbrel` and rely on Umbrel's login.

   **Decided (owner 2026-12-12): (a), for when Umbrel is taken up.** Designer's reason: (b) breaks the moment an owner turns off "Require Umbrel login", and it would be a code path that
   skips a security step.

5. **When to submit.**
   - (a) With the next release after slices 1-5 (a 0.3.x).
   - (b) With 0.4.0.

   **Decided (owner 2026-12-12): (b).** Designer's reason: the screenshots and first impressions should show Documents. TrueNAS judges the app at review, and the
   release bar (memory) asks for a clean whole-app check before tagging anyway. Slices 1-5 still land early, so the
   tests run on every release before then.
