# Install templates

One-click installs from the self-hosting app catalogs. Every template runs the published image,
`ghcr.io/sanguity/sanguity` (built by [`release.yml`](../.github/workflows/release.yml) from a version tag), and sets the
same things [`compose.release.yaml`](../compose.release.yaml) does: the data folder, the web port and the
phone-upload port (8730 and 8731; the TrueNAS app's defaults are 38730 and 38731, in its catalog's range), the optional
built-in HTTPS port (8443 inside; TrueNAS 38443) and sharing port (8444 inside, 8732 published; TrueNAS 38732; both off
until published), the time zone,
the user and group the app runs as, and a folder for the encryption key kept apart from the data and its backups.

| Folder | Catalog | Format | Runs |
|---|---|---|---|
| [`truenas/`](truenas/) | TrueNAS Apps (community train) | `ix-dev` app: `app.yaml`, `questions.yaml`, `templates/` | the four services |
| [`unraid/`](unraid/) | Unraid Community Applications | Docker template XML | one container (`docker/allinone.py`) |
| [`casaos/`](casaos/) | CasaOS / ZimaOS AppStore | `docker-compose.yml` with `x-casaos` | the four services |

Unraid templates describe a single container, so the Unraid one runs the image's default command, which starts
setup, the app, nginx and the receiver together in one container.

**Status:** nothing has been submitted to any catalog. Each folder's README says how. A catalog install can only
work once a version is tagged and its image published. The TrueNAS and CasaOS templates name the version being
released (CHANGELOG.md's newest, now `0.3.7`) and Unraid's `latest`. When cutting a release, set the TrueNAS and
CasaOS versions to the new one in the same change: `deploy/check.py` fails until they match, and release.yml runs it
with the tag's version before it builds anything (#1195).

**The packages must be public** before a release (CONTRIBUTING.md's Making a release), or no install or catalog
can pull them: `ghcr.io/sanguity/sanguity` and `ghcr.io/sanguity/sanguity-updater` (#1598). GHCR creates each as a
private package the first time the release workflow pushes it; change it under the organisation's Packages →
sanguity → Package settings → Change visibility. The release workflow's last job fails until GHCR lets anyone pull
both (#1195). The updater's package is first pushed by `v0.4.0-rc.1`, the first real run of those release steps.

## The words, links and pictures: `store.yaml`

Every store shows the same name, tagline, description, links and screenshots, and describes each folder, port and
variable in the same words. They live in one file, [`store.yaml`](store.yaml), and [`stores.py`](stores.py) writes
them into each store's files: the TrueNAS app's `app.yaml`, `item.yaml`, `README.md`, the descriptions in
`questions.yaml` and the note its template gives (`tpl.notes.add_info`; TrueNAS's pictures linked at its media host,
`stores.truenas.media`); the Unraid template's Overview, Requires, links, screenshots and each setting's
description; the CasaOS app's `x-casaos` and each service's own. Change the words in `store.yaml`, run
`python3 deploy/stores.py`, and commit both: `python3 deploy/stores.py --check`, run by the `templates` job, fails on
any field that isn't what `store.yaml` says, naming the file and the field. The services themselves (images, ports,
folders, users) stay written by hand in each template, and `check.py` compares them with `compose.release.yaml`.

The pictures are in [`docs/stores/`](../docs/stores/), and `python3 tools/make_store_assets.py` draws them: the icon
from the mark (`icon.svg`, and `icon-1024.png`, `icon-512.png` and `icon-256.png` on a transparent square), CasaOS's
thumbnail in the banner's layout (`thumbnail-1200x630.png`), and five screenshots of the fictional demo: Overview,
Documents, Labs, Timeline and Costs (`screenshot-N-1280x800.png`, and `gallery-N-2160x1350.png` at 1.5x to attach for
TrueNAS). `store.yaml` names the ones the stores link. Draw them again in a release that changes those pages or the
logo, and commit them.

## The release's store files: `store-files-X.Y.Z.tar.gz`

Each release (not a prerelease) carries the stores' files, ready to copy: `store-files-X.Y.Z.tar.gz`, and beside it
`image-digest.txt`, the image the release pushed (`ghcr.io/sanguity/sanguity:X.Y.Z@sha256:…`). Release.yml's `stores`
job writes them from the tag with `python3 deploy/stores.py bundle --version X.Y.Z --digest sha256:… --out dist` and
attaches them to the published release:

- `truenas/sanguity/`: the TrueNAS app, its image pinned to that digest (`"X.Y.Z@sha256:…"`) as the catalog's apps
  pin theirs. Nothing else differs from [`truenas/sanguity/`](truenas/sanguity/).
- `unraid/`: the layout of a templates repository, which Community Applications reads: `templates/sanguity.xml` (this
  template, on `latest`: Unraid compares the image's digest itself), `ca_profile.xml` (the repository's profile,
  from `store.yaml`) and `LICENSE`.
- `casaos/Sanguity/`: the CasaOS app with its icon, thumbnail and screenshots beside it, named as the AppStore's apps
  name theirs (`icon`, `thumbnail`, `screenshot-1`…), and linked where the AppStore serves them: its own
  `Apps/Sanguity/`, through jsDelivr. Its images stay on the version's tag: the AppStore's build pins each
  architecture's digest itself.

Nothing is sent to any store: each submission is made by hand, from these files (each folder's README says how). The
`templates` job runs the same command on every pull request and before every release, with a made-up digest.

Release.yml's last job, `unraid-templates`, copies `unraid/` into our own repository of the Unraid template,
[sanguity/unraid-templates](https://github.com/sanguity/unraid-templates) (#1759).

## Checks

`python3 deploy/check.py` (run by the `templates` job in [`check.yml`](../.github/workflows/check.yml)):

- every file parses (YAML, XML);
- every template uses the released image;
- (#1195) the TrueNAS app's `app_version` and image tag, and the CasaOS app's version and every image tag, are the
  version being released (`--version`; by default CHANGELOG.md's newest release);
- (#1195) compose.yaml's app has, mounted read-only at the same place, each file the released image copies into
  `/app` that the server reads (`lab-aliases.json`, `condition-presets.json`, `lab-test-pages.json`,
  `explanations.json`, `demo/generate.py`);
- TrueNAS and CasaOS run the same four services as `compose.release.yaml`, with the same mounts (read-only
  where it is), container ports, commands and read-only root filesystems. One difference is allowed: TrueNAS's
  app library mounts whole datasets, so its app container has the one watch folder writable, where compose mounts
  it read-only (its summaries, and its data for backups, #227) with only `keys/` writable; nor can it mount a
  dataset's subfolder, so the web container's folder (below) is a volume of its own there, over the app's `data/web`;
- (#1548) the web container (nginx, facing the network) mounts nothing but the data folder's `web/`, read-only, where
  the app writes the URL base for it, never the database or the profiles' files; every service drops every
  capability (`cap_drop: [ALL]`) and can't gain one (`no-new-privileges`), and only setup, which runs as root, adds
  back `CHOWN`, `DAC_OVERRIDE` and `FOWNER` (TrueNAS's app library drops them and sets `no-new-privileges` itself);
- the Unraid container mounts every folder those services do, publishes 8080→8730 and 8081→8731, and sets
  PUID, PGID and TZ;
- (#1158) the settings file is the source of truth for every server setting, as in Sonarr and Radarr: no template
  passes one, nor one an install may opt to manage in its environment (`server/config.py`'s `MANAGED`: the sign-in
  provider, the notification token); each service gets only the container's own variables (`CONTAINER`, each with
  why, and `TZ`, the containers' clock), the receiver's published port among them as `RECEIVER_PORT` for the phone
  upload address (#1007). The compose files hand `.env` to the app as it is (`env_file`, not required), so a setting
  still in it is taken in once on upgrade and a later change warned about. `.env.example` sets none and shows the
  opt-in ones only commented out; the all-in-one container and the released image set none;
- the key folder isn't inside the data folder;
- the catalogs' own rules: TrueNAS `app.yaml` fields and `questions.yaml` covering every value the template reads;
  CasaOS's validator rules (top-level `name`, reverse-domain `x-casaos.id`, `docker compose config`), its required
  `x-casaos` fields, and (#1757) each service's own `x-casaos` describing every variable, port and folder it has,
  with no `$` in a command (ZimaOS reads the file twice); and Unraid's Overview and Requires as plain text (no `<`
  or `>`);
- (#1758) the TrueNAS catalog's conventions: one category, `health`; default ports in 30000-40000, each its own, and
  test values on other ports; setup as the library's one-shot helper (`setup_as_helper`) on no network, the other
  three on an internal network of the app's and no other; the labels' container list naming exactly `app`, `web` and
  `receiver`; no legacy question; the first steps in the app's notes; `item.yaml` a copy of `app.yaml`'s fields;
  the icon and screenshots on TrueNAS's media host or this repository's.

With `--truenas-lib`, CI also renders the TrueNAS app with TrueNAS's own app library at the commit in
[`catalogs.env`](catalogs.env) (`lib_version` must be the newest library there, with its hash) and compares the rendered compose file. It then runs
TrueNAS's own `check_metadata.py` on a copy of the app at that commit (the metadata their script generates must be
what's committed) and `port_validation.py` (no other app's default port taken). The `release-image` job runs the
image both ways, as `compose.release.yaml`'s services and as the all-in-one container, through the same smoke test
as the Docker install.

After each release, [`deploy-test.yml`](../.github/workflows/deploy-test.yml) runs each store's files from
`store-files-X.Y.Z.tar.gz` with the published image, then a first run on each (setup, sign-in, records, uploads):

- TrueNAS: their own `ci.py`, at the commit in `catalogs.env`, starts the app with each of its test values;
- Unraid: the command Unraid makes of the template (`python3 deploy/stores.py unraid-run` prints it), which the
  `release-image` job also runs on every pull request that changes the image;
- CasaOS: the AppStore's own checks and `build_dist.sh`, every architecture's image pinned by digest, and what it built.

Before a release, run the stores' part by hand on `dev`, whose templates name X.Y.Z, with an image that's published
already: `gh workflow run deploy-test.yml --ref dev -f version=X.Y.Z -f image=X.Y.Z-rc.1`.

What only a real install can show: that each catalog's own pages accept the template.
