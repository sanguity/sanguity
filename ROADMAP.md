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
- **A demo visitors can change** (after [#1176](https://github.com/sanguity/sanguity/issues/1176)). Each visitor
  gets a private, throwaway copy of the fictional profile, swept after a while idle, so saves work without anyone else
  seeing them. Turned down for 0.4.0 (2026-12-11): the app assumes one database per install, so routing each visitor
  to their own copy is the most invasive change for the demo alone; 0.4.0's demo is read-only.
- **More for Documents** (from [#1398](https://github.com/sanguity/sanguity/issues/1398)). A watched folder a scanner
  saves into, whose files wait in the Inbox (it needs an opt-in and a review of its own: a server folder); and pictures
  of the pages in the list, which would open and decrypt every file to draw it today.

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
- **Managed hosting** ([#157](https://github.com/sanguity/sanguity/issues/157)). One install per customer, its own key,
  and a clean exit to self-hosting at any time.
- **Paid setup help, support and an appliance** ([#158](https://github.com/sanguity/sanguity/issues/158)).
- **Sponsorship** ([#159](https://github.com/sanguity/sanguity/issues/159)): GitHub Sponsors or Open Collective, with no
  features behind it.
- **Push reminders that carry no health details** ([#160](https://github.com/sanguity/sanguity/issues/160)). An opt-in
  Web Push relay, for medications especially.
