# Connected sources (experimental, hidden)

Connected sources are a patient portal's or a health plan's FHIR API (SMART on FHIR, Epic first) that a profile signs in
to once, so new records come in on a schedule; **Find your provider** and its directory help find the right one. They are
experimental and not ready for a release, so while they are off nothing in the app or the README shows or names them.
An install upgraded with a source set up or a connection keeps them on (#1096), and what was connected before is kept
and syncs again once they're on. This page is for developers; the rest of this page is the description that was in the
README.

## Turning them on

```
python -m server.manage config set CONNECTED_SOURCES 1
```

In Docker: `docker compose exec app python -m server.manage config set CONNECTED_SOURCES 1`. It is in force within
seconds. Then **Settings → Install → Connected sources (experimental)** appears; its **On or off** switch turns them off
again, and so does `… config set CONNECTED_SOURCES 0`. Setting `CONNECTED_SOURCES` in the environment alone does
nothing after the first start (#1158).

On, the profile's Sources has **Portals and health plans**, the connect step has Find your provider, **Settings →
Notifications** offers **New results**, and **Settings → Install → Outside connections** lists the connected sources and
provider directory switches. Off, the server refuses every connections, sync and directory route and contacts nobody for
them.

## Connected sources

Instead of downloading exports, a profile can be connected to a patient portal's FHIR API (SMART on FHIR, Epic's
first) under **Sources → Portals and health plans**. Each install registers its own app
with each vendor ([why](connected-sources-oauth.md)), so an admin sets each source up once, under **Settings → Install →
Connected sources → Set up a source**:

1. Set the public address (**Settings → Install → General → Host**) to the address you
   open Sanguity at; the return address is that plus
   `/connect/return`. The setup screen shows it, and warns when it's plain HTTP or only on your own network, which
   vendors are unlikely to accept in production.
2. Register an app on the vendor's developer site with that return address, and paste its client ID (and secret,
   for a confidential client) into Sanguity. The screen walks you through it step by step for each kind of vendor
   (Epic, Oracle Health, health plans, other SMART on FHIR servers), with the values to paste and Copy buttons. For
   Epic, "dynamic registration" makes this install generate its own key for long-lived access.
3. **Test this connection**, the walk-through's last step, reads the vendor's discovery and lists the hosts Sanguity
   will contact for it.

While a vendor reviews the app (Epic's production review, a health plan's approval), tick **Waiting for the vendor's
review**: the client ID can wait, nobody can connect the source yet, and Portals and health plans says it's coming and
to upload the portal's export meanwhile.

Then owners and editors connect a profile by signing in at the vendor. The first pull is previewed like an upload
(duplicates, lab names, Save or Cancel); after that Sanguity pulls what's new every `SYNC_HOURS` (12), updating
records in place by their source key, and each pull is an import you can undo from the history. When the vendor ends
access, the page asks you to sign in again; "vendor unavailable" is retried with backoff instead. Disconnecting
revokes the token where the vendor supports it, deletes the stored tokens and key, and keeps or removes the records,
as you choose. The count of connections per source is shown to admins and never sent anywhere. Other settings, under
**Settings → Install → Connected sources → Sync defaults** (each applies after a restart): `SYNC_MAX_RESOURCES` (20000 per pull), `SYNC_MAX_ATTACHMENT_MB` (50, the most any attachment can be),
`CONNECT_TIMEOUT` (30 seconds).

When connecting, you choose what to pull: lab results, vital signs, visits and stays, appointments, problems,
allergies, medications, pharmacy fills, immunizations, documents (with imaging studies), and claims where the source
offers them, and how far back. Sanguity asks the vendor only for the scopes that choice needs, and the records come in
with the same source keys as the portal's export file would give them, so a file and a sync of the same records count
once. A source set up before appointments, allergies, fills and immunizations were pulled needs their scopes added
(the setup screen says which it leaves out); its connections ask to sign in again only when someone turns one on. **What it pulls…** on a connection changes the choice for future pulls; a kind turned off keeps
what it brought unless you remove it, which is an entry in the import history that undoing puts back. Attachments
(visit notes, scans, reports) follow rules set for the whole server under Settings → Install → Connected sources → Sync defaults (fetched automatically or
only when asked, which kinds of file, the largest, and a total per connection), which each connection can change;
the ones left out are listed with **Fetch anyway**. When a connection stops syncing (several failures in a row,
access ended, or no successful sync for `Warn when a connection hasn't synced` days, 3 by default), the profile's
main page says so with a link, the profile's activity log notes it once, and admins see it in Settings' Install.

## Settings that need a restart

Under **Settings → Install → Connected sources → Sync defaults**, each applies after a restart: `SYNC_HOURS` (12),
`SYNC_MAX_RESOURCES` (20000 per pull), `SYNC_MAX_ATTACHMENT_MB` (50) and `CONNECT_TIMEOUT` (30 seconds). Each is checked against its bounds and saved for the next start.

## Finding your provider

**Find your hospital, clinic or insurer**, in the connect step of **Sources → Portals and health plans**, searches a
directory of FHIR endpoints by name, location, city or state, and says whether it can be connected here: one set up on
this server connects from there; otherwise an admin is taken to **Settings → Install → Connected sources** with its FHIR base
filled in (each vendor's setup steps are there, in one place), and everyone else is told what to ask their admin
for. Epic's and Oracle Health's lists can't be shipped with Sanguity, so each server reads its own copy: an admin
presses **Add the lists** in **Settings → Install → Connected sources → Provider directory**, which names the two hosts it contacts first,
and the server downloads them in the background (about 100 MB; the copy it keeps is about 1 MB). The next search uses
them. **Keep them up to date** reads them again weekly; it's off until an admin turns it on, and a failed update keeps
the lists the server has. A server that can't reach those hosts can build the same copy on the host with
`python3 tools/build_directory.py` (see [provider-directory.md](provider-directory.md)). Searching never
looks anything up.

## Notifications

With a notification server set up ([Notifications](../README.md#notifications)), each person can turn on **New results**
under **Settings → Notifications**, for each profile they can see: a connected portal's sync brought new records. A
notification says only which profile and what kind.

## Privacy

The server talks to a connected source's vendor only, through an app your install registers with it (see
[connected-sources-oauth.md](connected-sources-oauth.md)). The provider directory's two lists come from open.epic.com and
raw.githubusercontent.com, only when an admin presses Add the lists or Update now, or weekly once an admin turns that on.

## A restore

A restore keeps the connected sources' sign-ins as they are now: a source disconnected after the backup was made stays
so. A source still connected pulls again what it brought since, and one connected since pulls from the start, with its
review.
