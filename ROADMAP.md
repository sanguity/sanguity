# Ideas for later

These are ideas that aren't planned yet. Planned work is on the [milestones](https://github.com/sanguity/sanguity/milestones).
Each idea was once its own issue; its number is linked, and its full write-up is there. When one is picked up, it
becomes an issue again, with a proposal to agree first.

## The app

- **Optional summaries by a language model on your own server** ([#164](https://github.com/sanguity/sanguity/issues/164)).
  Off by default, pointed at a model the admin runs (Ollama, llama.cpp); nothing goes to a hosted service. It would be the
  first feature that writes new text about someone's health, so it needs a design decision before any code.
- **Daily water and nutrition totals** ([#185](https://github.com/sanguity/sanguity/issues/185)). Daily totals only, from
  apps that write to Health Connect or Apple Health; an optional panel on Body and activity, off unless turned on.
- **Translations** ([#206](https://github.com/sanguity/sanguity/issues/206)). The interface's words moved into message
  catalogues, a language setting per person, other languages contributed through pull requests. Medical terms stay as
  the records say them.
- **Hospital records from an iPhone** ([#1248](https://github.com/sanguity/sanguity/issues/1248)). A companion app that
  sends Apple Health Records to the phone receiver, so people needn't register their own app with Epic.
- **A "sharing only" port** ([#1339](https://github.com/sanguity/sanguity/issues/1339)). A second listener that serves
  only share-link pages and calendar feeds, so those can reach the internet without the sign-in page, Settings or the
  API.

## Testing and releases

- **Anonymised sample exports from early testers** ([#34](https://github.com/sanguity/sanguity/issues/34)), as importer
  fixtures from portals and insurers the original owner doesn't use.
- **Property-based tests for the importers and normalisers** ([#1342](https://github.com/sanguity/sanguity/issues/1342)),
  with Hypothesis as a development dependency.
- **A 1.0 release checklist** ([#204](https://github.com/sanguity/sanguity/issues/204)): upgrades tested from every
  schema version, the install docs checked on a fresh machine, and the version shown in Admin.

## Services around the app

The rule for every service here: the app stays free and whole, and nothing charges for access to a person's own data.

- **Connection relay** ([#154](https://github.com/sanguity/sanguity/issues/154)). One app registered once by the
  project with each portal and health plan, so an install can connect without registering its own.
- **Easy remote access** ([#155](https://github.com/sanguity/sanguity/issues/155)). An optional HTTPS tunnel that only
  carries ciphertext.
- **Encrypted off-site backups** ([#156](https://github.com/sanguity/sanguity/issues/156)). The install pushes its
  already-encrypted backups to an off-site target on a schedule.
- **Managed hosting** ([#157](https://github.com/sanguity/sanguity/issues/157)). One install per customer, its own key,
  and a clean exit to self-hosting at any time.
- **Paid setup help, support and an appliance** ([#158](https://github.com/sanguity/sanguity/issues/158)).
- **Sponsorship** ([#159](https://github.com/sanguity/sanguity/issues/159)): GitHub Sponsors or Open Collective, with no
  features behind it.
- **Push reminders that carry no health details** ([#160](https://github.com/sanguity/sanguity/issues/160)). An opt-in
  Web Push relay, for medications especially.
