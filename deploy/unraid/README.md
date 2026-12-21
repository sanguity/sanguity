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
| Built-in HTTPS port (advanced, off until set) | 8443 | (empty) |
| Sharing port (advanced, off until set, #1339) | 8444 | (empty) |
| Watch receiver port, for the upload address (the same number again: the app gives it in the phone's upload address, #1007) | `RECEIVER_PORT` | 8731 |
| Data | `/data` | `/mnt/user/appdata/sanguity/data` |
| Encryption key | `/run/secrets/sanguity` | `/mnt/user/appdata/sanguity-key` |
| Backups (Sanguity writes them on the schedule set under **Settings → Install → Backups**; copy them off the server too) | `/backups` | `/mnt/user/appdata/sanguity/backups` |
| Watch data | `/watch` | `/mnt/user/appdata/sanguity/watch` |
| Record exports (advanced, read-only) | `/srv/records` | `/mnt/user/appdata/sanguity/records` |
| Config files (advanced, read-only) | `/config` | `/mnt/user/appdata/sanguity/config` |
| Time zone | `TZ` | `UTC` |
| PUID / PGID (advanced) | | 99 / 100 |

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

1. Tag a release first (the image must exist), and make the GHCR package public (see [`../README.md`](../README.md)).
   The template uses `:latest`, so it follows releases. If you change that to a version tag, bump it with each
   release.
2. CA reads templates from a GitHub repository that holds only templates. Either point CA at this repository's
   `deploy/unraid/` folder, if its maintainers accept a subfolder, or copy `sanguity.xml` to a templates
   repository of its own (e.g. `sanguity/unraid-templates`). Then update `<TemplateURL>`, which Unraid uses for
   template updates, to the file's raw URL there. The release's `store-files-X.Y.Z.tar.gz` (see
   [`../README.md`](../README.md)) holds `unraid/`, that repository's layout: `LICENSE`, `ca_profile.xml` and
   `templates/sanguity.xml`.
3. Open a support thread for Sanguity in the Docker Containers section of the Unraid forums and set `<Support>`
   to it. CA expects one per application.
4. Submit the repository to CA as its current policy describes (the "Community Applications" policies and
   submission thread on the Unraid forums). CA's maintainers check templates themselves; there is no lint to run
   beforehand beyond the XML parsing and the checks in `deploy/check.py`.
