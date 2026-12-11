# Costs: payments from your own finance app (Firefly III) or your bank through SimpleFIN, experimental (design)

2026-12-11. Issue #1164 (milestone 0.4.0). One schema step (FIN here: the next free step when it lands).

## 1. Intent and why

**Who it's for.** A person who already keeps track of their money somewhere other than Sanguity and wants Costs'
"what you paid for care" to fill itself in, without downloading a CSV every month.

**The problem today.** Payments reach Costs two ways: typed in one at a time (manual_items.py, kind "payment") or a
payments spreadsheet the person downloads and uploads (server/importers/payments_csv.py, #1163). Both are manual and
both are stale the day after. Costs then matches each payment to a claim and counts the money once (server/oop.py
`annotate`, :363). The matching is good; the input is the chore.

The owner's decision (2026-11-28, issue body):
- a connection to the person's **own self-hosted finance app**, Firefly III first (Actual Budget if its API allows),
  reading only transactions tagged or categorised as medical, with a personal access token;
- a **bank aggregator** (SimpleFIN Bridge, or Plaid), experimental and off by default, saying plainly where it's
  turned on that a third party sees all of the account's transactions and Sanguity keeps only those the person marks
  as medical;
- both experimental like connected sources (#1096), through net.py's permits, listed under Outside connections,
  tokens write-only, security-reviewed. "Proposal first: which aggregator, its cost and regions, how transactions are
  chosen as medical, and how they match claims." This document is that proposal.

## 2. Goals, non-goals, anti-goals

**Goals**
- A profile's owner connects **Firefly III** (their own server) with a personal access token, picks the Firefly
  tags and/or categories that mean "medical", and those transactions arrive in Costs as payments, daily, undoable.
- A profile's owner connects **their bank through SimpleFIN Bridge** with a setup token, picks which accounts to read
  (an HSA card alone, say), and Sanguity offers the likely medical transactions for the person to tick; only the
  ticked ones are kept.
- Payments from either are ordinary `outOfPocket.payments` entries: the claim matching, the same-payment check
  against a CSV or a typed one, HSA/FSA tags, premiums apart, plan years, bills and the tax-year report all work
  unchanged (oop.py).
- Each is labelled with its own source ("From your Firefly III", "From your bank, through SimpleFIN"), listed under
  Outside connections, switched off by an install setting (off by default), and every contact recorded.

**Non-goals**
- **Plaid** (recommended not built; owner decision 1).
- **Actual Budget.** Its API is a Node.js library (`@actual-app/api`) that downloads the whole budget file to the
  client; there is no HTTP API to ask for a few transactions. Sanguity's server is Python and must not hold a copy of
  someone's whole budget. People using Actual keep the CSV upload (Actual exports CSV). (designer's call)
- Paying bills, moving money, or writing anything back to Firefly or the bank. Read-only, always.
- Balances, net worth, budgets, non-medical spending: never read into Sanguity, never shown.
- Other aggregators (GoCardless/Nordigen for Europe, MX, Teller, Akoya): not now. Firefly III's own Data Importer
  already pulls from SimpleFIN, GoCardless and Spectre into Firefly, so a person outside the US reaches their bank
  through Firefly, and Sanguity talks only to Firefly.

**Anti-goals (a failure even if it works)**
- Sanguity stores, logs, backs up or exports a transaction the person didn't mark as medical (a grocery run, a
  salary, a rent payment), even sealed. Non-medical transactions live only in memory during a fetch.
- Another member of the profile (a caregiver who is an editor) sees the person's bank transactions that weren't kept.
- A bank's or Firefly's token can be read back from a page, an export, a log, the activity log or a diagnostic report.
- The server can be pointed by a non-admin at an arbitrary host (SSRF into the home network).
- Costs suggests what someone should pay, or judges a bill. Costs shows what was paid; that doesn't change.
- A third-party script loaded into a page that holds health records (what Plaid Link requires).

## 3. How it works today

- **Payments in.** `outOfPocket.payments` entries `{d, payee, group, amount, account, memo, est, key, hsa?}`
  (payments_csv.py:1-40). Keys `payments-csv:h:<hash>` make a re-upload add only what's new. Typed ones come from
  manual_items.py. Imports go through the upload → job → preview → save flow (server/jobs.py:1-35).
- **Where it came from.** `oop.source()` (server/oop.py:129) says "typed", "file" or "records"; the labels are
  `oop.SRC_LABELS` (:81) and `costs.js OOP_SRC` (www/js/costs.js:343), and the tax-year CSV repeats them.
- **Same payment twice.** `_same_payments` (oop.py:315): same amount within `DUP_DAYS` (3) to a payee sharing a word,
  plus evidence: came different ways, same day, or the same reference. A payment from Firefly and the same one from
  an earlier CSV "came different ways", so the earlier one is counted and the later listed beside it. No change needed.
- **Matching to claims.** oop.py:417-440: linked by a person's mark first, then `_nearest`: a claim whose patient
  share is the same amount, 3 days before to 180 days after, payee sharing a word with the provider, nearest in time.
  Premiums (`group` says premium) and refunds are never matched. Unchanged.
- **HSA/FSA.** Read from `account` ("HSA", "Health savings", "FSA"…) by `_account_tag` (oop.py:271). A Firefly source
  account named "HSA – Fidelity" or a SimpleFIN account named "Health Savings" therefore tags itself.
- **Marks.** PUT `/api/profiles/{pid}/costs/mark` (server/routes_costs.py:56), owners and editors; keyed by payment
  key, so marks survive a re-fetch.
- **The empty state** says "Sanguity doesn't connect to banks, cards or HSA accounts" (costs.js:199), and the #1163
  wording test checks no Costs text says "bank", "account" or "export" except there.
- **Outside contact.** One gateway, net.py (`Permit`, `connection`, `open_socket` with the outbound proxy, :324;
  `local_address`, :242). Permits are made in outside.py; each kind has a switch in `outside.KINDS` (outside.py:356),
  refused by `outside.refusal` (:435) when off, when "No outside connections at all" is on, or when the host is
  blocked. Every contact is recorded first (`outside.record`, :63) in the profile's activity and `outside_contacts`.
- **Connected sources** (connections.py, sync.py) are the model for a profile's link to an outside server: an admin
  sets up the server (smart_clients), a profile connects with its own credentials (connections, `secret` encrypted),
  a background thread pulls, a pull is an undoable import (`imports.connection_id`), Disconnect deletes the
  credentials and keeps or removes what came. Experimental and hidden while `experimental.connectedSources` is off
  (settings.py:672, `settings.connected_sources()`).
- **Notifications' token** (notify.py:40-58) is the model for a write-only secret: encrypted in the database, never
  given to a page (only whether there is one), sent only to the origin it was saved for.

## 4. Approaches considered

**A. Firefly III only.** Self-hosted, the person's own server; filtering by tag/category happens in Firefly, so only
medical transactions ever cross the wire. Least privacy cost. Leaves out people who don't run Firefly.

**B. Firefly III + SimpleFIN Bridge (recommended).**
SimpleFIN Bridge (bridge.simplefin.org) is a small paid service (US$1.50 a month or US$15 a year, up to 25
institutions and 25 apps; US and Canada banks, through MX Technologies). The person makes a setup token on the
Bridge's site and pastes it; Sanguity claims it once for an **access URL** (with HTTP Basic credentials in it) and then
`GET /accounts?start-date&end-date` (protocol version 2). Plain HTTPS from the server, no SDK, no script in the browser,
no developer account. Limits: at most 24 requests a day per token (going far past it disables the token), 90 days per
request; the Bridge asks apps to fetch at a random minute and overlap windows by about 5 days. Privacy cost: the
Bridge and MX see every transaction of every account the person links there, and SimpleFIN can't filter by category,
so all transactions of the chosen accounts reach Sanguity's server in memory. Sanguity keeps only those the person
ticks.

**C. Firefly III + Plaid.** Plaid covers more banks (US, Canada, UK, EU) and gives a `personal_finance_category`
(MEDICAL) to filter on. But: each install needs its own Plaid developer account (client ID and secret), and new
US/Canada sign-ups get a Trial plan of 10 production Items, beyond which Plaid's pricing comes only after applying
for production; connecting a bank requires **Plaid Link**, Plaid's JavaScript loaded from cdn.plaid.com into the page
(or Hosted Link), which breaks the app's strict CSP and puts a third party's script beside health records; and Plaid
keeps the transactions itself, under its own terms, with a history of a privacy settlement (2022). The cost to the
person's privacy and to the app's security model is high for a feature that is a convenience.

**Recommendation: B.** Firefly first and recommended in the words on the page; SimpleFIN as the experimental
aggregator, with its trade-off said where it's turned on. Plaid not built (owner decision 1). Both reuse the
connected-sources pattern (admin-set server, profile link, scheduled pull, undoable import, disconnect) rather than a
new one, and the payments-CSV shape, so oop.py needs only a new source label.

## 5. The design

### 5.1 Words

- Install switch: **Payments from finance apps (experimental, not recommended yet)**, under Settings → Install →
  Experimental, beside Connected sources. Help: "Lets a profile's owner connect their own Firefly III, or their bank
  through SimpleFIN Bridge, so payments for care arrive in Costs. Off: none of it is shown and nobody is contacted;
  connections and the payments they brought are kept."
- Source labels (oop.SRC_LABELS and costs.js OOP_SRC): `"firefly": "From your Firefly III"`,
  `"bank": "From your bank, through SimpleFIN"`.
- Costs' empty-state line (costs.js:199) while the switch is off stays as it is. While it's on: "Sanguity connects to
  a bank only through SimpleFIN, and to a finance app only to your own Firefly III, when a profile's owner sets one up
  (experimental)." The #1163 wording test keeps its rule and gains these two sentences as the allowed exceptions.

### 5.2 Data (schema steps)

**Step FIN** (`finance_servers` and `finance_links`, with the imports column and its index):

```sql
CREATE TABLE finance_servers(                -- what an admin set up, install-wide
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('firefly', 'simplefin')),
    name TEXT NOT NULL,                      -- encrypted: "Our Firefly", "SimpleFIN Bridge"
    address TEXT NOT NULL,                   -- encrypted: Firefly's base URL; SimpleFIN: the Bridge's origin
    tested INTEGER,                          -- when its last Test worked
    detail TEXT,                             -- encrypted JSON: what the test read (Firefly's version, API version)
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL);
CREATE TABLE finance_links(                  -- one profile's link to one server, made by one account
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    server_id INTEGER REFERENCES finance_servers(id) ON DELETE SET NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,   -- who connected it: the only one who reviews
    uid TEXT NOT NULL UNIQUE,                -- random; the payments' keys name it, never the row id
    state TEXT NOT NULL CHECK(state IN ('active', 'needs reconnect', 'disconnected')),
    secret TEXT,                             -- encrypted JSON: {"token"} (Firefly) | {"access_url"} (SimpleFIN); NULL once disconnected
    origin TEXT,                             -- encrypted: the origin the secret was saved for (sent nowhere else)
    choice TEXT NOT NULL,                    -- encrypted JSON: see below
    cursor TEXT,                             -- encrypted: the day fetched up to
    declined TEXT,                           -- encrypted JSON: keyed hashes of transactions the person said aren't medical
    last_pull INTEGER, last_error TEXT,      -- last_error encrypted
    warned INTEGER,                          -- when "stopped fetching" went in the activity log (once, as connections.warned)
    created_at INTEGER NOT NULL);
CREATE INDEX finance_links_profile ON finance_links(profile_id);
ALTER TABLE imports ADD COLUMN finance_link_id INTEGER REFERENCES finance_links(id) ON DELETE SET NULL;
CREATE INDEX imports_finance ON imports(finance_link_id);
```

(reviewer) The second step this design had, only `CREATE INDEX imports_finance ON imports(finance_link_id)`, is
folded into FIN: an index costs nothing on a fresh install, and a step of its own was one more position to order.

`choice` JSON:
- Firefly: `{"tags": [names], "categories": [{id, name}], "since": "YYYY-MM-DD", "review": false}`.
- SimpleFIN: `{"accounts": [{id, name, org}], "rules": {"whole": [account ids], "payees": [words]}, "since": "YYYY-MM-DD"}`.
  `whole`: every transaction of that account is offered (an HSA card's); `payees`: transactions of the other chosen
  accounts whose description contains one of these words are offered. Pre-filled (shown, editable) with words from the
  profile's own claims' providers and pharmacies, worked out locally (`oop.words` of each claim's `prov`), plus
  "pharmacy", "dental", "medical", "clinic", "hospital", "optometr", "urgent care", "lab".

All encrypted columns go in `atrest.FIELDS` (server/atrest.py:38) and docs/database.md's "What is encrypted";
`kind`, `state`, `uid`, times and ids go in `PLAIN` in tests/test_security_refresh.py with why. docs/database.md gains a
"Finance links" section and rows in "What a deletion removes".

**Payments' keys.** `firefly:<link uid>:<transaction_journal_id>` and `bank:<link uid>:<sha256(account id + txn id)[:16]>`.
Stable across fetches, so a window fetched twice adds nothing twice (as payments-csv's keys do) and marks (cost_marks)
find their payment again. `oop.source()` returns "firefly" / "bank" for these prefixes.

**Declined.** A transaction offered and not ticked is remembered only as `HMAC(link secret salt, key)`, pruned once
older than the window that could bring it again (cursor − 10 days), so the next fetch doesn't offer it again. No
amount, payee or date of it is kept.

**Pending review (SimpleFIN).** The offered-but-not-yet-decided transactions are kept sealed in
`profiles/<id>/finance/<link uid>/pending` (crypto.write_file), each `{key, d, payee (description), amount, account
name, memo}`; at most 500; removed when reviewed, when the link is disconnected, and after 30 days unreviewed (then
the next fetch offers them again). Transactions that matched no rule are never written anywhere.

### 5.3 Fetching

New module `server/finance.py` (Firefly and SimpleFIN clients, the review, the import) and `server/finance_jobs.py`
(the thread), or one module if small. (designer's call)

**Permits.** `outside.for_finance(db, link_id, who, ip)`: the host of the link's server address while the link is
active and the switch is on, else none (read before each request, so Disconnect or switching off stops a fetch
mid-way). Purpose `"Finance app: Firefly III"` / `"Finance app: SimpleFIN"`; `outside.kind_of` maps the prefix to a new
kind `"finance"` in `outside.KINDS`: ("Payments from finance apps", "experimental.financeApps", "A profile owner's
Firefly III or SimpleFIN Bridge: the payments for care they chose.", "Nothing is fetched; links and the payments they
brought are kept."). Hidden from the switches while the experimental switch is off, like CS_KINDS (outside.py:376).
`outside.view` gains a `finance` group (admins: every server and the profiles linked to each; owners: their own links).

**Firefly III client.** Every request is `GET`, to a path from a fixed allow-list, with `Authorization: Bearer
<token>` and `Accept: application/vnd.api+json`, through `net.connection` under the permit:
- `/api/v1/about` (Test, and checks the token on connect)
- `/api/v1/tags`, `/api/v1/categories` (the setup form's choices; names only, held in the reply, not stored beyond `choice`)
- `/api/v1/tags/{tag}/transactions?start&end&page` and `/api/v1/categories/{id}/transactions?start&end&page`
Transfers are skipped (money between the person's own accounts, an HSA contribution, isn't a payment); withdrawals
become payments, deposits with a chosen tag/category become refunds (negative), as payments_csv treats refunds. Each
split maps to `{d: date, payee: destination_name (withdrawal) or source_name (deposit), amount, account: source_name,
memo: description, group: payments_csv.group_of(category_name, description, payee), key}`; a foreign currency split
uses `foreign_amount` only if `currency_code` matches the profile's (else it is skipped and counted in the report:
"2 in another currency weren't brought"). Pages: at most 50 per fetch. The exact parameters are checked against the
Firefly instance's own OpenAPI document at build (slice 2's "done when").
HTTPS required, except a server on the local network (`net.local_address` of every address the name resolves to,
connected to at the address checked, as notify.py does for http), which is Firefly's usual place. Local addresses
skip the outbound proxy (net.py already does this).

**SimpleFIN client.**
- Connect: the setup token is base64 of a claim URL. Its origin must be the admin-set Bridge's (the
  finance_servers address the admin typed, pre-filled with `https://bridge.simplefin.org`), else it is refused before
  anything is sent: "This setup token is for another server than the one set up here." `POST` the claim URL once; the answer is the access URL. Its origin must
  be the same Bridge's; it's stored encrypted and never shown again. A 403 on claim: "This setup token was used
  already. If you didn't use it, someone else may have: make a new one on SimpleFIN and disconnect the old one there."
  (the protocol's own warning).
- Accounts: `GET /accounts?balances-only=1&version=2` for the form (account name and institution, nothing else kept).
- Fetch: `GET /accounts?account=<id>...&start-date&end-date&version=2`, 90-day windows from `since` (first fetch) or
  `cursor − 5 days`, at most 3 requests per fetch, one fetch a day at a random minute per link, Fetch now limited to 4
  a day per link (well under the Bridge's 24). Balances in the answer are dropped unread. The Bridge's `errors` array
  is shown to the person as it says (the Bridge asks apps to), on the link's card.
- Each transaction of the chosen accounts is tested against the rules in memory: `whole` accounts → offered;
  `payees` words found in description/payee → offered; else dropped. Offered ones not already in the profile (by key)
  and not declined go to pending. The fetch's report keeps counts only: "37 transactions read, 4 offered".

**Firefly saves without a review; SimpleFIN always asks.** A Firefly tag is the person's own mark of "medical", so
its payments are saved at once as an import (origin `"finance"`, format `"firefly"`, `finance_link_id` set), like a
connected source's later pulls (sync.py), undoable from the import history; `choice.review: true` makes them wait in
the same review as SimpleFIN's instead. SimpleFIN's offered transactions always wait for the person who made the link
to tick them; the ticked ones are saved as an import (format `"simplefin"`). (designer's call)

The first fetch of either goes through the import job flow's preview (jobs.py), so the person sees what arrives and
the duplicates against existing typed or CSV payments before anything is saved.

**Thread.** One `sanguity-finance` thread beside sync.py's, waking hourly, fetching each active link due (24 h since
its last, at its own random minute), one at a time, network outside any transaction, saving in one transaction that
first re-checks the link is still active (as sync.py does, #591). Three failures in a row: the link's card says so and
one "stopped fetching" activity entry is logged (`warned`). A 401/403 from Firefly or SimpleFIN: state `needs
reconnect`, the secret kept until the person replaces it or disconnects.

### 5.4 Routes and roles

Install (admin, second factor and fresh check as every Install action, `main.admin`):
- `GET /api/finance/servers` · `POST /api/finance/servers` `{kind, name, address}` · `PUT /api/finance/servers/{id}`
  · `DELETE /api/finance/servers/{id}` (refused while a profile is linked to it: "Disconnect its N links first", as
  smart_clients) · `POST /api/finance/servers/{id}/test` (Firefly: `/api/v1/about` without a token, which answers 401,
  proving it's Firefly at that address and the certificate is good; SimpleFIN: a GET of the origin). Each logged in
  Install activity (`finance.server`: add/change/remove/test, never the address's path).
- Address rules: https (or http to a local address for Firefly), no user info, no query; changing the address of a
  server with links is refused (the tokens belong to the server they were given to, as #926).

Profile (owner only, `need(db, s, pid, "owner")`; owner decision 2):
- `GET /api/profiles/{pid}/finance` — the links: server name, kind, state, last fetch, choice (names of tags,
  categories, accounts, rules), `has_secret` (never the secret), counts of its imports; for the link's maker also
  `pending` count. Owners and editors may read this list without `pending` (so an editor sees "Payments come from
  Firefly III, connected by Alex") (designer's call); viewers don't.
- `POST /api/profiles/{pid}/finance/options` `{server, token | setup_token}` → the tags and categories, or the accounts;
  for SimpleFIN this claims the setup token and holds the access URL encrypted in a 10-minute pending row of
  `finance_links` (state 'needs reconnect' until saved; removed if never saved). Write-only: the token comes in a
  POST body and never goes back out.
- `POST /api/profiles/{pid}/finance` `{server, choice}` → the link, first fetch queued as a job (preview).
- `PUT /api/profiles/{pid}/finance/{id}` `{choice}` or `{token | setup_token}` (replace the secret: reconnect).
- `POST /api/profiles/{pid}/finance/{id}/fetch` (Fetch now; 4 a day for SimpleFIN).
- `GET /api/profiles/{pid}/finance/{id}/pending` and `POST .../pending` `{keep: [keys], decline: [keys]}` — **only
  the account that made the link** (`user_id = s.id`), owner role still checked. Kept ones are saved as an import;
  declined ones become hashes in `declined`.
- `DELETE /api/profiles/{pid}/finance/{id}?remove=0|1` — Disconnect: secret, pending file and declined list deleted;
  with remove=1 each of its imports undone (history.py), else kept; the row kept as `disconnected` for the history's
  name. Its host leaves "may contact".
All changes: CSRF via main.guard, activity entries `finance` with `{"action": connect|change|reconnect|fetch|review|
disconnect, "server kind", "kept": n, "declined": n}` (counts, never a payee or amount); every contact recorded by the
permit as `outside`.

### 5.5 What a person sees

**Settings → Install → Outside connections → Finance apps** (admins, only while the switch is on):
```
Finance apps (experimental)
  Our Firefly          firefly.lan:8080       Tested 3 Dec  · 2 profiles linked     [Test] [Change] [Remove]
  SimpleFIN Bridge     bridge.simplefin.org   Tested 3 Dec  · 1 profile linked      [Test] [Change] [Remove]
  [Add a finance app]  kind: ( ) Firefly III — your own server   ( ) SimpleFIN Bridge — a paid service that reads your bank
  SimpleFIN Bridge reads every transaction of the bank accounts you link there, through MX Technologies.
  Sanguity keeps only the payments a person ticks as care. Firefly III is your own server: nothing else sees it.
```

**Sources → What stays connected → Finance apps** (profile owners; new card under the phone and watch):
```
Payments for care from your finance app (experimental)
  Firefly III (Our Firefly) · tags: Medical, HSA · since 1 Jan 2026 · last fetched today 06:17 · 41 payments
     [Fetch now] [Change what it reads] [Disconnect…]
  Your bank, through SimpleFIN · HSA card (whole account), Checking (payees: Lakeside, CVS, dental…)
     4 payments to look at  [Look at them]
  [Connect a finance app]
```
Connect, Firefly: choose the server → "Make a personal access token in Firefly III (Options → Profile → OAuth →
Personal access tokens) and paste it. Firefly's tokens can read and change everything in Firefly; Sanguity only ever
reads, and only the tags and categories you pick." → token field (password type, autocomplete off) → tags and
categories as checkboxes → "Bring payments from" date (default 1 January of last year) → Preview.
Connect, SimpleFIN: the plain trade-off first, in a callout, with a tick to go on: "SimpleFIN Bridge and the company
it uses (MX) see every transaction of each account you link there, not only medical ones. Sanguity reads the accounts
you pick here, keeps only the payments you tick, and forgets the rest as it reads them. SimpleFIN costs US$15 a year
and covers banks in the US and Canada." [ ] I understand → setup-token field → accounts with "Every transaction of
this account is for care (an HSA or FSA card)" / "Only payees with these words" → Preview.

**Look at them** (dialog, the shared drawer; only the link's maker):
```
4 payments from your bank to look at
  [x] 12 Nov  LAKESIDE CLINIC 0423     $60.00   Checking
  [x] 14 Nov  CVS/PHARMACY #1123       $12.49   HSA card
  [ ] 15 Nov  CVS/PHARMACY #1123       $43.10   Checking
  [x] 20 Nov  BRIGHT SMILES DENTAL     $95.00   Checking
  [Keep the 3 ticked]  The others are forgotten and won't be offered again.
```
A table with a checkbox column (`<th scope="col">`), keyboard and screen reader as Labs' tables; at 320 px each row
stacks.

**Costs → Payments and bills**: each payment's source says "From your Firefly III" or "From your bank, through
SimpleFIN"; a line over the list while there are payments to look at: "4 payments from your bank to look at" (for
the link's maker only), linking to the dialog. Everything else as today.

### 5.6 Notifications, activity, export, backup, share links, demo, key rotation, deletion

- **Notifications:** none new in 0.4.0 (a "payments to look at" kind could join notify.py's kinds later; noted for
  #1130's list). (designer's call)
- **Activity:** as 5.4; Install activity for servers; `outside` per contact.
- **Export everything:** the payments are in `outOfPocket.payments` already, with their keys and VIA stamps
  (oop.stamp), so loaded elsewhere they are counted once. Never the link, its secret, its choice, pending or declined.
- **Backup:** the tables are in the database (encrypted columns); the pending file is in the profile's folder,
  sealed. A restored install's links keep working (same key); after a restore to another server the admin re-tests.
- **Share links / visit summary:** unchanged: a payment is a payment whatever its source; the source label is shown
  where Costs' share section shows sources today.
- **Demo (#1176):** the demo has no finance links; the demo profile's payments stay a CSV upload. In demo mode the
  Finance apps card and routes are off (demo mode is read-only).
- **Key rotation:** the new encrypted columns are in `atrest.FIELDS`; the pending file is re-sealed with the
  profile's other files (crypto's rotation walks the profile folder).
- **Deleting a profile** cascades `finance_links` and its folder (pending). **Deleting an account** sets
  `finance_links.user_id` NULL: its pending review is deleted then (no one else may see it), the link keeps fetching
  Firefly (saved without review) and SimpleFIN's offered ones wait for "a profile owner to reconnect". **Removing a
  server** is refused while linked.
- **"No outside connections at all"**, a host block, or the kind's switch: fetching stops with the reason on the
  card, as other kinds say.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| SSRF: a profile owner makes the server contact an internal host | Only admins add servers; a link uses only its server's address; the setup token's and access URL's origins must equal the admin-set Bridge's; Firefly paths from a fixed allow-list, GET only |
| Token theft from a page, log, export or report | Write-only (POST body in, `has_secret` out); encrypted (`finance_links.secret`); never logged (permit records host only); not in Export everything, the diagnostic report (#1118), or the activity detail |
| Token sent to a different server after an admin edits the address | `origin` saved with the secret; a request to any other origin sends no token and the link goes `needs reconnect`; address change refused while linked |
| Firefly PAT is full-access (read/write) | Client sends GET only to allow-listed paths; the page says so; recommend a token made for Sanguity, revocable in Firefly |
| Non-medical transactions retained | Filtered in memory; only offered ones written (sealed, 30 days max); declined as keyed hashes; tests assert nothing else lands in the DB, files or logs |
| A caregiver (editor) sees the person's bank transactions | Pending review only for the link's maker; editors see only the link exists and the payments kept |
| Hostile Firefly/Bridge answers (huge, slow, odd) | Size cap per answer (2 MB), page cap (50), deadline per request (net.py `deadline`), amounts through `common.too_much_money`, text through payments_csv's cleaning (control/direction characters removed), at most 500 pending |
| Bridge rate limit disables the token | One scheduled fetch a day, Fetch now 4/day, ≤3 requests per fetch |
| Setup token replay | Claimed once; a 403 says it may have been used by someone else, per protocol |
| Plaintext http to Firefly | Allowed only when every address is local, connected at the checked address (notify.py's rule) |
| Proxy | Non-local hosts go through the outbound proxy (net.open_socket); Bridge traffic is HTTPS end to end |

Add the routes to docs/security-review.md (ASVS V5 input, V8 data protection, V10 SSRF/outbound, V13 API) in slice 6.

## 7. Testing

Unit (tests/test_finance.py, a local fake Firefly and fake Bridge served on 127.0.0.1 in the test, through net.py
with a test permit):
- Firefly mapping: withdrawal → payment, tagged deposit → refund, transfer skipped, split per journal, foreign
  currency skipped and counted, category → group (premium recognised and never matched to a claim).
- Keys stable across two fetches of overlapping windows; nothing doubled; a mark survives a re-fetch.
- A Firefly payment and the same payment from an earlier CSV: one counted (oop dup), the other listed beside it.
- Claim matching works unchanged on a Firefly payment (amount = claim share, payee shares a word).
- SimpleFIN: setup token for another origin refused before any request (fake Bridge sees nothing); access URL for
  another origin refused; claim 403's words; rules (`whole`, `payees`) choose exactly the expected; balances never
  stored; 4th Fetch now in a day refused.
- **Nothing else kept:** after a fetch of 200 transactions of which 3 are offered, grep the DB (decrypted), the
  profile folder (decrypted files), the activity log and captured logs for each non-offered payee and amount: none.
  Declined: only keyed hashes are stored, and a declined transaction isn't offered again on the next fetch.
- Roles: viewer 403 on every route; editor 403 on connect/review/disconnect, 200 on the list without `pending`;
  another owner 403 on someone else's pending; admin without membership 403 on profile routes.
- Secret: never in any GET reply, export zip, activity detail, log line; `has_secret` true.
- Switch off: routes 404 (as connected sources'), permits empty, scheduled fetch does nothing; "No outside
  connections" and a host block refuse with their reason.
- Disconnect keep/remove: secret, pending, declined gone; imports kept or undone; history names it.
- Step FIN's upgrade from the step before, on a copy with data; atrest FIELDS/PLAIN test passes; key rotation re-seals pending.
- Wording test (#1163) updated: the two allowed sentences, and no other Costs text says bank/account/export.

browser_check parts (with the fake servers):
- Outside connections → Finance apps: add Firefly, Test, see it listed; the trade-off text for SimpleFIN present.
- Sources → connect Firefly, pick a tag, preview, save; Costs → Payments shows "From your Firefly III", matched to a
  claim; Undo from the import history removes them.
- SimpleFIN connect with the tick required; Look at them: keyboard-only tick and Keep; screen-reader names of the
  checkboxes ("Keep: 12 Nov, LAKESIDE CLINIC 0423, $60.00"); 320 px and 200 % text; light, dark, forced colours.
- An editor's view: no "to look at" line, no dialog.
- Failure: the fake Firefly answers 401 → card says "Firefly III refused the token: paste a new one" and state needs
  reconnect.

## 8. Slices (one PR each, in order)

1. **Switch, servers, outside kind.** Step FIN; `experimental.financeApps`; `outside.KINDS["finance"]`, permit,
   view group; admin routes and the Finance apps panel with Test. *Done when:* an admin adds and tests a Firefly and
   a Bridge address; switching off hides it all; tests for roles, address rules, refusal reasons pass.
2. **Firefly client and first fetch.** finance.py Firefly client (allow-listed GETs), owner routes options/connect,
   first fetch through jobs' preview, import format "firefly", `oop.source` "firefly" + labels in oop/costs.js/tax CSV.
   *Done when:* a fake Firefly's tagged transactions arrive in Costs matched to a claim, undoable; secret never read back.
3. **Scheduled fetch, reconnect, disconnect.** The thread, cursor/overlap, warnings, needs reconnect, Disconnect
   keep/remove, Sources card. *Done when:* a second day's fetch adds only new ones; 401 → needs reconnect;
   disconnect removes the secret and (when chosen) the payments.
4. **SimpleFIN connect and rules.** Claim, origin checks, accounts, rules, fetch with rate limits, pending sealed file.
   *Done when:* only rule-matched transactions are written; the "nothing else kept" test passes.
5. **Review.** Pending routes (maker only), the dialog, Costs' "to look at" line, declined hashes. *Done when:*
   keyboard/screen-reader browser_check passes; declined ones aren't offered again; editor sees nothing pending.
6. **Words and docs.** Empty-state sentences and the wording test; README (Costs row, Privacy and security's outside
   list, a "Payments from finance apps" section with the trade-off and costs), docs/database.md, docs/security-review.md,
   CHANGELOG. *Done when:* the whole-app browser_check passes with the switch on and off.

## 9. Owner decisions

1. **Which aggregator.**
   - (a) SimpleFIN Bridge only — no SDK, no developer account, US$15/yr paid by the person, US/Canada; the Bridge and
     MX see all transactions of linked accounts.
   - (b) SimpleFIN and Plaid — wider coverage and a medical category, but Plaid Link's script in the page (CSP change),
     a developer account per install (Trial: 10 Items), Plaid keeps all transactions.
   - (c) Neither: Firefly only; people reach their bank through Firefly's own Data Importer.
   **Recommended: (a).** Plaid's script-in-page and developer-account cost cross the security line for a convenience.
2. **Who can connect a profile to a finance app.**
   - (a) Owners only (recommended): money is more personal than records; a caregiver-editor shouldn't link a bank.
   - (b) Owners and editors, as connected sources allow — consistent, but an editor could link their own bank to
     someone else's profile.
   **Recommended: (a).**

## Overlaps with other 0.4.0 work

- (reviewer) **This design owns the outside-kinds pattern** (§5.3): each feature's kind in `outside.KINDS` with its
  switch, its purposes mapped in `kind_of`, hidden while an experimental switch is off (`_hidden_kinds`). Off-site
  backups add `offsite` (switch `outside.offsite`); the updater adds none (its pull is recorded under `updates`).
- (reviewer) **Records that need a look** owns Sources → Waiting for you: the review queue shows there as a section
  "Payments from your bank to look at (4)" for the link's maker only, opening the same dialog; `look.count` counts it
  for the maker only. Costs' line (5.5) stays.
- **Claim appeals**: payments matched to a claim feed what was paid on it; no conflict.
- **Diagnostic report (#1118)**: must list the finance switch and link counts, never servers' addresses or secrets.
- **Demo (#1176)**: finance routes off in demo mode.
