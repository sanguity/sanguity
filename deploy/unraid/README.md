# Unraid template

[`sanguity.xml`](sanguity.xml) is an Unraid Docker template for Community Applications (CA). An Unraid template
describes one container, so it runs the published image's default command, `docker/allinone.py`. That starts
setup, then the app, nginx and the watch receiver in the one container. The container starts as root so setup
can hand its files to `PUID:PGID` (99:100, Unraid's `nobody:users`, by default), then runs everything else as
that user. The root filesystem is read-only (`--read-only --tmpfs /tmp`), and it restarts unless stopped (`--restart unless-stopped`: Restart now, in Settings → Install, stops it to apply a setting).
It drops every capability and can't gain one (`--cap-drop ALL`, `--security-opt no-new-privileges`, #1643), adding back
only what the root start-up needs: `CHOWN`, `DAC_OVERRIDE` and `FOWNER` to hand setup's files to `PUID:PGID`, `SETUID`
and `SETGID` to run the rest as that user, and `KILL` to stop them (root without it can't signal another user's
process).

| Setting | Container | Default on the server |
|---|---|---|
| Web UI port | 8080 | 8730 |
| Watch receiver port | 8081 | 8731 |
| Watch receiver port, for the upload address (the same number again: the app gives it in the phone's upload address, #1007) | `RECEIVER_PORT` | 8731 |
| Data | `/data` | `/mnt/user/appdata/sanguity/data` |
| Encryption key | `/run/secrets/sanguity` | `/mnt/user/appdata/sanguity-key` |
| Backups (Sanguity writes them on the schedule set under **Settings → Install → Backups**; copy them off the server too) | `/backups` | `/mnt/user/appdata/sanguity/backups` |
| Watch data | `/watch` | `/mnt/user/appdata/sanguity/watch` |
| Record exports (advanced, read-only) | `/srv/records` | `/mnt/user/appdata/sanguity/records` |
| Config files (advanced, read-only) | `/config` | `/mnt/user/appdata/sanguity/config` |
| Time zone | `TZ` | `UTC` |
| PUID / PGID (advanced) | | 99 / 100 |

**Built-in HTTPS and the sharing port** (#1159, #1339) aren't published, and have no field in the template: Unraid hands
Docker every port field, and one left empty is published on a port Docker picks (#2019). To publish one:

1. In Sanguity, turn it on under **Settings → Install → General**: Built-in HTTPS under Host, or the sharing port, with the
   number 8444.
2. In Unraid: Docker → Sanguity's icon → Edit → **Add another Path, Port, Variable, Label or Device**.
3. **Config Type** Port, **Container Port** 8443 (built-in HTTPS) or 8444 (the sharing port), **Host Port** a free port of
   the server, **Connection Type** TCP. Click Save, then Apply.

To stop publishing it, remove that port and click Apply. A container made from an earlier template keeps its own copy of the
fields: if its **Built-in HTTPS port** or **Sharing port** is empty, remove it the same way (Edit, Show more settings,
Remove, Apply).

The key has its own appdata folder, `sanguity-key`, not one inside `sanguity/`. A backup of `appdata/sanguity`
(for example with the Appdata Backup plugin) then doesn't carry the key along with the data. Keep a copy of
the key somewhere else.

Commands from the README run with `docker exec` as the app's user, for example
`docker exec -u 99:100 Sanguity python3 -m server.manage list`. A rebuild of `sources.json` data runs as root:
`docker exec Sanguity python3 -I /app/docker/setup.py rebuild`. The setup code is in the container's log, and in
`data/setup-code.txt`.

A command run as root (`docker exec Sanguity python3 -m server.manage ...` without `-u`) becomes the data folder's
owner first, and says so, so what it writes stays the app's to open (#1538). To restore a backup, stop the container,
run the restore in one of its own with the same folders (the backup must be readable by the app's user, as its own
backups are), and start it again. On a new server, start the container once first, so its setup makes the folders
and hands them to `PUID:PGID`: with a data folder that's root's or not there yet, the restore runs as root, says so,
and leaves files the app can't open.

```sh
docker stop Sanguity
docker run --rm -it -v /mnt/user/appdata/sanguity/data:/data -v /mnt/user/appdata/sanguity-key:/run/secrets/sanguity \
  -v /mnt/user/appdata/sanguity/backups:/backups -v /mnt/user/appdata/sanguity/watch:/watch ghcr.io/sanguity/sanguity \
  python3 -m server.manage restore /backups/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz
docker start Sanguity
```

## Before CA: install it from the template

Copy `sanguity.xml` to `/boot/config/plugins/dockerMan/templates-user/my-Sanguity.xml` on the server. Then go to
Docker → Add Container, pick **Sanguity** under Template, check the paths and click Apply.

## Submitting it to Community Applications

Community Applications (CA) reads the template from a repository that holds nothing else,
[sanguity/unraid-templates](https://github.com/sanguity/unraid-templates): `LICENSE`, `ca_profile.xml` and
`templates/sanguity.xml`, which `<TemplateURL>` names. Release.yml's `unraid-templates` job copies the release's `unraid/`
folder there (see [`../README.md`](../README.md)), with the `UNRAID_TEMPLATES_TOKEN` secret, a token that can write only
that repository. Without the secret, the job says so and changes nothing; with one that has expired, the
job fails and the release stands: renew it and re-run the job. Change the template here, never there.

The secret is in this repository's `unraid-templates` environment on GitHub, not among the repository's
own secrets: the environment's **Deployment branches and tags** allow tags matching `v*` only, so a workflow on a branch or
a pull request can't read it. The first release that finds no such environment makes an empty one with no rules: add the
`v*` rule before the secret. That rule looks only at the tag's name, so the tag ruleset (step 2 below) comes before the
secret too: with it, only repository admins can make or move a `v*` tag, and they are who can start a run that uses the
token.

The owner does this once, in their own words: nothing in this repository posts to Unraid.

1. Turn on two-factor authentication for the GitHub organisation (CA's policy).
2. On GitHub, in this repository's settings, add a tag ruleset, active, for `v*`: restrict creations, updates and
   deletions, with repository admins on its bypass list.
3. Then the `unraid-templates` environment: its rule for `v*` tags first, the `UNRAID_TEMPLATES_TOKEN` secret last.
4. Open a support thread for Sanguity in the forums' Docker Containers section, and put its address in
   [`../store.yaml`](../store.yaml) as `stores.unraid.support`: `python3 deploy/stores.py` writes it as `<Support>`, and
   the next release puts it in the templates repository, in `ca_profile.xml`'s `<Forum>` too.
5. After a release has filled the templates repository: at [ca.unraid.net/submit](https://ca.unraid.net/submit), give that
   repository, run Validate, then Scan, and submit it for review once every scan check passes.
