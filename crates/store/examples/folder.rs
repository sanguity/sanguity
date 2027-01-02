//! The store over a data folder, for `tests/test_rust_store.py`, which passes one between the Python server and this.
//! Made-up data only; never shipped. Prints one JSON value; a failure is `{"error": ...}` and exit 1.
//!
//!   folder look DIR               what the gate says of the folder
//!   folder rows DIR               every table's rows, sealed values opened, in the order they were made
//!   folder touch DIR              changes one row of every table that has a way to, adds a file and removes one
//!   folder backup DIR TO          a backup of the folder, made into TO
//!   folder check DIR ARCHIVE      what a check says of the backup
//!   folder restore DIR ARCHIVE [swapped|finishing]    restores it, keeping today's access; stops the process there, as
//!                                 a killed one
//!   folder rollback DIR ARCHIVE [swapped|finishing]   goes back from an update to it, the same way
//!   folder put-back DIR           puts a stopped restore back
//!   folder reseal DIR             seals everything again with the current key
//!   folder hold DIR               opens the folder, says so, and keeps it until its input ends
//!
//! The key file is `SANGUITY_KEY_FILE`, the watch receiver's folder `SANGUITY_WATCH_STORE`.

use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use pycompat::json::{self, Int, Object, Style, Value};
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OpenFlags};
use store::activity::{self, Action, Actor, System};
use store::backup::Now;
use store::backup::check::check;
use store::backup::create::{Receiver, ServerFile, What, create};
use store::backup::read::{Limits, verify};
use store::error::StoreError;
use store::files::{self, Folder};
use store::gate::{self, Look};
use store::lock;
use store::open::{Options, Store};
use store::reseal::reseal;
use store::restore::journal::put_back_with;
use store::restore::swap::{How, prepare};
use store::rows::entries::{self, ItemChange, VisitPrepItem};
use store::rows::install::{
    backup_runs, import_undos, jobs, news_seen, notify_optins, notify_sent, notify_topics,
    offsite_copies, offsite_runs, outside_contacts, settings, sync_changes, sync_skipped,
    update_runs, upload_files, uploads,
};
use store::rows::people::{
    Role, devices, memberships, oidc_identities, own_failures, own_feeds, passkeys, profiles,
    recovery_codes, sessions, share_links, users,
};
use store::rows::records::{
    csv_maps, document_text, documents, edits, events, imports, labmap_changes, labmaps,
    latest_seen, look_marks, results, same_results, series, sync_removed, unit_choices,
};
use store::rows::{ProfileId, UserId};
use store::schema::Version;
use store::sealed::{Kept, KeptAscii};
use store::tx::{Read, Write};
use store::undo::What as Undone;
use vault::key::Keyring;
use vault::seal::open_field;

type Made<T> = Result<T, Box<dyn Error>>;

/// What is written into a column of text, with a letter outside ASCII
const SAID: &str = "Madé up by Rust";

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let (said, code) = match run(&args) {
        Ok(said) => (said, ExitCode::SUCCESS),
        Err(error) => (
            object([("error", text(&format!("{error:?}")))]),
            ExitCode::FAILURE,
        ),
    };
    match writeln!(io::stdout(), "{}", written(&said)) {
        Ok(()) => code,
        Err(_) => ExitCode::FAILURE,
    }
}

fn run(args: &[String]) -> Made<Value> {
    let words: Vec<&str> = args.iter().map(String::as_str).collect();
    let [command, dir, rest @ ..] = words.as_slice() else {
        return Err("usage: folder COMMAND DIR".into());
    };
    let dir = Path::new(dir);
    match (*command, rest) {
        ("look", []) => look(dir),
        ("rows", []) => rows(dir),
        ("touch", []) => touch(dir),
        ("backup", [to]) => backup(dir, Path::new(to)),
        ("check", [archive]) => checked(dir, Path::new(archive)),
        ("restore", [archive]) => restore(dir, Path::new(archive), How::KeepAccess, ""),
        ("restore", [archive, stop]) => restore(dir, Path::new(archive), How::KeepAccess, stop),
        ("rollback", [archive]) => restore(dir, Path::new(archive), How::Rollback, ""),
        ("rollback", [archive, stop]) => restore(dir, Path::new(archive), How::Rollback, stop),
        ("put-back", []) => put_back(dir),
        ("reseal", []) => resealed(dir),
        ("hold", []) => hold(dir),
        _ => Err("usage: folder COMMAND DIR".into()),
    }
}

// ---------------------------------------------------------------- what both sides read

fn text(text: &str) -> Value {
    Value::Str(text.to_owned())
}

fn number(of: impl Into<i64>) -> Value {
    Value::Int(Int::Small(of.into()))
}

fn counted(of: u64) -> Value {
    number(i64::try_from(of).unwrap_or(i64::MAX))
}

fn object<const N: usize>(members: [(&str, Value); N]) -> Value {
    let mut object = Object::new();
    for (name, value) in members {
        object.insert(name.to_owned(), value);
    }
    Value::Object(object)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

fn keys() -> Made<Keyring> {
    let path = env::var_os("SANGUITY_KEY_FILE").ok_or("no key file is named")?;
    Ok(Keyring::parse(&fs::read(path)?)?)
}

fn watch_store() -> Option<PathBuf> {
    env::var_os("SANGUITY_WATCH_STORE").map(PathBuf::from)
}

fn clock() -> Made<i64> {
    let since = SystemTime::now().duration_since(UNIX_EPOCH)?;
    Ok(i64::try_from(since.as_secs())?)
}

fn now() -> Made<Now> {
    Ok(Now {
        at: clock()?,
        offset: 0,
    })
}

fn open(dir: &Path) -> Made<Store> {
    let ring = keys()?;
    let passed = gate::enter(dir, Some(&ring)).map_err(StoreError::from)?;
    Ok(Store::open(
        passed,
        ring,
        Options::server(clock()?, Version::FIRST),
    )?)
}

fn look(dir: &Path) -> Made<Value> {
    let found = match gate::look(dir, Some(&keys()?)).map_err(StoreError::from)? {
        Look::New => "new",
        Look::Settled(_) => "settled",
        Look::Phone => "phone",
    };
    Ok(object([("look", text(found))]))
}

/// Every sealed text in `stored`, one inside another too, as what it opens to
fn opened(ring: &Keyring, stored: &str, depth: u8) -> Value {
    const MARK: &str = "enc:1:";
    let mut out = String::new();
    let mut left = stored;
    while let Some((before, after)) = left.split_once(MARK) {
        let end = after
            .find(|c: char| !(c.is_ascii_alphanumeric() || "+/=".contains(c)))
            .unwrap_or(after.len());
        let (body, rest) = after.split_at_checked(end).unwrap_or((after, ""));
        out.push_str(before);
        match open_field(ring, &format!("{MARK}{body}")) {
            Ok(inner) if depth < 3 => match opened(ring, &inner, depth + 1) {
                Value::Str(inner) => out.push_str(&inner),
                other => return other,
            },
            _ => return object([("unreadable", Value::Bool(true))]),
        }
        left = rest;
    }
    out.push_str(left);
    Value::Str(out)
}

fn rows(dir: &Path) -> Made<Value> {
    let ring = keys()?;
    // let in as the app is, and under its lock while the database is read
    let passed = gate::enter(dir, Some(&ring)).map_err(StoreError::from)?;
    let path = passed.folder().join("sanguity.db");
    if !path.exists() {
        return Ok(Value::Object(Object::new()));
    }
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.pragma_update(None, "query_only", true)?;
    let names = db
        .prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")?
        .query_map([], |row| row.get::<_, String>(0))?
        .collect::<Result<Vec<_>, _>>()?;
    let mut tables = Object::new();
    for name in names {
        let mut statement =
            db.prepare(&format!("SELECT rowid, * FROM \"{name}\" ORDER BY rowid"))?;
        let columns: Vec<String> = statement.column_names().map(str::to_owned).collect();
        let mut found = Vec::new();
        let mut query = statement.query([])?;
        while let Some(row) = query.next()? {
            let mut cells = Vec::new();
            for at in 0..columns.len() {
                cells.push(match row.get_ref(at)? {
                    ValueRef::Null => Value::Null,
                    ValueRef::Integer(value) => number(value),
                    ValueRef::Real(value) => Value::Float(value),
                    ValueRef::Text(value) => opened(&ring, std::str::from_utf8(value)?, 0),
                    ValueRef::Blob(value) => {
                        let hex: String = value.iter().map(|byte| format!("{byte:02x}")).collect();
                        object([("bytes", text(&hex))])
                    }
                });
            }
            found.push(Value::Array(cells));
        }
        let columns = columns.iter().map(|column| text(column)).collect();
        tables.insert(
            name,
            object([
                ("columns", Value::Array(columns)),
                ("rows", Value::Array(found)),
            ]),
        );
    }
    Ok(Value::Object(tables))
}

// ---------------------------------------------------------------- one row of every table

#[derive(Default)]
struct Touched {
    changed: Vec<Value>,
    /// Tables with no row to change
    empty: Vec<Value>,
}

impl Touched {
    fn note(&mut self, table: &str, column: &str, value: Value) {
        self.changed.push(object([
            ("table", text(table)),
            ("column", text(column)),
            ("value", value),
        ]));
    }
}

/// The first row `walk` gives for any of the owners
fn first<O: Copy, R, I>(
    owners: &[O],
    walk: impl Fn(O) -> Result<I, StoreError>,
) -> Result<Option<(O, R)>, StoreError>
where
    I: Iterator<Item = Result<R, StoreError>>,
{
    for &owner in owners {
        if let Some(row) = walk(owner)?.next() {
            return Ok(Some((owner, row?)));
        }
    }
    Ok(None)
}

/// Changes one column of the first row found, and writes its sealed column again where `again` names one
macro_rules! one {
    ($w:ident, $out:ident, $table:ident, $walk:ident, $owners:expr, |$row:ident| $key:expr,
     $change:ident($value:expr), $column:literal => $said:expr
     $(, again $sealed:ident($body:expr))?) => {
        match first($owners, |owner| $table::$walk($w, owner))? {
            Some((owner, $row)) => {
                $(let body = $w.open(&$body).map_err(|_| "a value that doesn't open")?;)?
                let changes = [$table::Change::$change($value) $(, $table::Change::$sealed(&body))?];
                if !$table::update($w, owner, $key, &changes)? {
                    return Err(stringify!($table).into());
                }
                $out.note(stringify!($table), $column, $said);
            }
            None => $out.empty.push(text(stringify!($table))),
        }
    };
}

/// As `one!`, for the tables of the install, which have no owner
macro_rules! whole {
    ($w:ident, $out:ident, $table:ident, $id:path, |$row:ident| $change:ident($value:expr), $column:literal => $said:expr) => {
        match $table::all($w)?.next() {
            Some($row) => {
                let $row = $row?;
                if !$table::update($w, $id($row.id), &[$table::Change::$change($value)])? {
                    return Err(stringify!($table).into());
                }
                $out.note(stringify!($table), $column, $said);
            }
            None => $out.empty.push(text(stringify!($table))),
        }
    };
}

/// `body` with a member of Rust's own added
fn added(body: Value) -> Made<Value> {
    match body {
        Value::Object(mut body) => {
            body.insert("by_rust".to_owned(), text(SAID));
            Ok(Value::Object(body))
        }
        Value::Array(mut body) => {
            body.push(text(SAID));
            Ok(Value::Array(body))
        }
        _ => Err("a body that is neither an object nor a list".into()),
    }
}

fn records(
    w: &Write<'_>,
    out: &mut Touched,
    mine: &[ProfileId],
    everyones: &[Option<ProfileId>],
    people: &[UserId],
    at: i64,
) -> Made<()> {
    one!(w, out, events, of_profile, mine, |row| row.id,
        CostSeq(Some(7777)), "cost_seq" => number(7777), again Body(row.body));
    one!(w, out, series, of_profile, mine, |row| row.id,
        KeyHash(Some("made-up-by-rust")), "key_hash" => text("made-up-by-rust"), again Body(row.body));
    // a body Python is to open and find changed
    match first(mine, |owner| results::of_profile(w, owner))? {
        Some((owner, row)) => {
            let body = added(
                w.open(&row.body)
                    .map_err(|_| "a value that doesn't open")?
                    .0,
            )?;
            let said = written(&body);
            if !results::update(w, owner, row.id, &[results::Change::Body(&Kept(body))])? {
                return Err("results".into());
            }
            out.note("results", "body", text(&said));
        }
        None => out.empty.push(text("results")),
    }
    one!(w, out, imports, of_profile, mine, |row| row.id,
        Origin(SAID), "origin" => text(SAID));
    one!(w, out, documents, of_profile, mine, |row| &row.id,
        RulesRun(99), "rules_run" => number(99), again Path(row.path));
    one!(w, out, document_text, of_profile, mine, |row| &row.doc_id,
        Why(Some(SAID)), "why" => text(SAID));
    one!(w, out, edits, of_profile, mine, |row| row.id,
        At(at), "at" => number(at), again TargetKey(row.target_key));
    one!(w, out, same_results, of_profile, mine, |row| row.id,
        At(at), "at" => number(at), again AKey(row.a_key));
    one!(w, out, labmaps, of_profile, everyones, |row| row.id,
        CreatedName(SAID), "created_name" => text(SAID), again Source(row.source));
    one!(w, out, labmap_changes, of_profile, mine, |row| row.id,
        At(at), "at" => number(at), again Value(row.value));
    one!(w, out, look_marks, of_profile, mine, |row| row.id,
        Created(at), "created" => number(at), again Value(row.value));
    one!(w, out, csv_maps, of_profile, mine, |row| row.id,
        Used(at), "used" => number(at), again Mapping(row.mapping));
    one!(w, out, unit_choices, of_profile, mine, |row| row.id,
        Used(at), "used" => number(at), again Value(row.value));
    // its row is one account's of one profile
    let mut seen = None;
    for &profile in mine {
        if let Some(row) = latest_seen::of_profile(w, profile)?.next() {
            seen = Some((profile, row?));
            break;
        }
    }
    match seen {
        Some((profile, row)) => {
            latest_seen::update(w, profile, row.user_id, &[latest_seen::Change::At(at)])?;
            out.note("latest_seen", "at", number(at));
        }
        None => out.empty.push(text("latest_seen")),
    }
    one!(w, out, sync_removed, of_profile, mine, |row| row.id,
        What(if row.what == Undone::Meta { Undone::Series } else { Undone::Meta }),
        "what" => text(if row.what == Undone::Meta { "series" } else { "meta" }), again Row(row.row));

    // those of people's own, by account
    one!(w, out, notify_topics, of_user, people, |row| row.rowid,
        Renewed(Some(at)), "renewed" => number(at), again Topic(row.topic));
    one!(w, out, notify_optins, of_user, people, |row| row.rowid,
        Created(at), "created" => number(at));
    one!(w, out, notify_sent, of_user, people, |row| row.id,
        Tries(7), "tries" => number(7));
    one!(w, out, news_seen, of_user, people, |row| row.profile_id,
        At(at), "at" => number(at));
    Ok(())
}

fn entered(
    w: &Write<'_>,
    out: &mut Touched,
    mine: &[ProfileId],
    people: &[UserId],
    at: i64,
) -> Made<()> {
    use entries::{
        claim_appeals, cost_bills, cost_marks, cost_plans, doc_catalog, doc_links, doc_rules,
        doc_tags, family_entries, followups, insurance_plans, journal, journal_photos,
        journal_spots, med_doses, med_entries, med_reminders, med_supply, records_requests,
        visit_preps,
    };

    macro_rules! entry {
        ($table:ident, $($entry:ident).+) => {
            one!(w, out, $table, of_profile, mine, |row| row.$($entry).+.id,
                ChangedName(Some(SAID)), "changed_name" => text(SAID), again Body(row.$($entry).+.body));
        };
    }
    macro_rules! plain_entry {
        ($table:ident) => {
            one!(w, out, $table, of_profile, mine, |row| row.id,
                ChangedName(Some(SAID)), "changed_name" => text(SAID), again Body(row.body));
        };
    }
    plain_entry!(journal);
    plain_entry!(med_entries);
    plain_entry!(med_doses);
    plain_entry!(med_supply);
    plain_entry!(family_entries);
    plain_entry!(followups);
    plain_entry!(cost_plans);
    plain_entry!(cost_bills);
    plain_entry!(claim_appeals);
    plain_entry!(visit_preps);
    entry!(med_reminders, entry);
    entry!(insurance_plans, entry);
    entry!(records_requests, entry);
    one!(w, out, journal_photos, of_profile, mine, |row| row.id,
        Bytes(4321), "bytes" => number(4321));
    one!(w, out, journal_spots, of_profile, mine, |row| row.id,
        Created(at), "created" => number(at), again Name(row.name));
    one!(w, out, cost_marks, of_profile, mine, |row| row.id,
        At(at), "at" => number(at), again Value(row.value));
    one!(w, out, doc_catalog, of_profile, mine, |row| row.id,
        Created(at), "created" => number(at), again Body(row.body));
    one!(w, out, doc_tags, of_profile, mine, |row| row.id,
        Colour(1 - row.colour.min(1)), "colour" => number(1 - row.colour.min(1)), again Name(row.name));
    one!(w, out, doc_links, of_profile, mine, |row| row.id,
        Created(at), "created" => number(at), again Body(row.body));
    one!(w, out, doc_rules, of_profile, mine, |row| row.id,
        Created(at), "created" => number(at), again Body(row.body));

    // an item of a visit prep is changed by whoever sees it
    let mut item = None;
    for &profile in mine {
        for &user in people {
            let items = VisitPrepItem::visible_to(user);
            if let Some(row) = items.of_profile(w, profile)?.next() {
                item = Some((items, profile, row?));
                break;
            }
        }
        if item.is_some() {
            break;
        }
    }
    match item {
        Some((items, profile, row)) => {
            if !items.update(
                w,
                profile,
                row.entry.id,
                &[ItemChange::ChangedName(Some(SAID))],
            )? {
                return Err("visit_prep_items".into());
            }
            out.note("visit_prep_items", "changed_name", text(SAID));
        }
        None => out.empty.push(text("visit_prep_items")),
    }
    Ok(())
}

fn install(
    w: &Write<'_>,
    out: &mut Touched,
    mine: &[ProfileId],
    everyones: &[Option<ProfileId>],
    people: &[UserId],
    at: i64,
) -> Made<()> {
    one!(w, out, outside_contacts, of_profile, everyones, |row| row.id,
        Count(7777), "count" => number(7777), again Host(row.host));
    whole!(w, out, backup_runs, std::convert::identity, |row| Message(Some(SAID)), "message" => text(SAID));
    whole!(w, out, offsite_runs, std::convert::identity, |row| Message(Some(SAID)), "message" => text(SAID));
    whole!(w, out, offsite_copies, std::convert::identity, |row| Checked(Some(at)), "checked" => number(at));
    // its state and the backup it names stay: they are the way back from an update
    whole!(w, out, update_runs, std::convert::identity, |row| Message(Some(SAID)), "message" => text(SAID));
    one!(w, out, uploads, of_profile, mine, |row| row.id,
        Bytes(4321), "bytes" => number(4321));
    one!(w, out, upload_files, of_profile, mine, |row| row.rowid,
        Bytes(4321), "bytes" => number(4321), again Path(row.path));
    one!(w, out, jobs, of_profile, mine, |row| row.id,
        Keep(Some(SAID)), "keep" => text(SAID));
    one!(w, out, import_undos, of_profile, mine, |row| row.id,
        ByName(SAID), "by_name" => text(SAID), again Entry(row.entry));
    // it has no plain column but numbers of other rows
    match first(mine, |owner| sync_changes::of_profile(w, owner))? {
        Some((owner, row)) => {
            let body = added(
                w.open(&row.previous)
                    .map_err(|_| "a value that doesn't open")?
                    .0,
            )?;
            let said = written(&body);
            let change = [sync_changes::Change::Previous(&Kept(body))];
            if !sync_changes::update(w, owner, row.id, &change)? {
                return Err("sync_changes".into());
            }
            out.note("sync_changes", "previous", text(&said));
        }
        None => out.empty.push(text("sync_changes")),
    }
    one!(w, out, sync_skipped, of_profile, mine, |row| row.id,
        Found(at), "found" => number(at), again Detail(row.detail));

    whole!(w, out, profiles, ProfileId, |row| Name(SAID), "name" => text(SAID));
    whole!(w, out, users, UserId, |row| PwShort(1 - row.pw_short.min(1)), "pw_short" => number(1 - row.pw_short.min(1)));
    let mut code = None;
    for &user in people {
        for row in recovery_codes::of_user(w, user)? {
            let row = row?;
            if code.is_none() && row.used_at.is_none() {
                code = Some((user, row));
            }
        }
    }
    match code {
        Some((user, row)) => {
            recovery_codes::spend(w, user, row.code_hash.expose(), at)?;
            out.note("recovery_codes", "used_at", number(at));
        }
        None => out.empty.push(text("recovery_codes")),
    }
    own_failures::add(w, people.first().copied(), at, Some("192.0.2.7"), None)?;
    out.note("signin_failures", "at", number(at));
    one!(w, out, share_links, of_profile, mine, |row| row.id,
        Views(7777), "views" => number(7777));
    let mut feed = None;
    for &profile in mine {
        if let Some(row) = store::rows::people::calendar_feeds::of_profile(w, profile)?.next() {
            feed = Some((profile, row?));
            break;
        }
    }
    match feed {
        Some((profile, row)) => {
            let change = [own_feeds::Change::LastFetched(Some(at))];
            if !own_feeds::change(w, profile, UserId(row.user_id), &change)? {
                return Err("calendar_feeds".into());
            }
            out.note("calendar_feeds", "last_fetched", number(at));
        }
        None => out.empty.push(text("calendar_feeds")),
    }
    membership(w, out, mine, people)?;
    one!(w, out, sessions, of_user, people, |row| row.id,
        Agent(Some(SAID)), "agent" => text(SAID));
    one!(w, out, devices, of_user, people, |row| row.token_hash.expose(),
        LastSeen(at), "last_seen" => number(at));
    one!(w, out, passkeys, of_user, people, |row| row.id,
        SignCount(7777), "sign_count" => number(7777));
    one!(w, out, oidc_identities, of_user, people, |row| row.id,
        LastUsed(Some(at)), "last_used" => number(at));

    let set = settings::Set {
        key: "made_up.by_rust",
        value: settings::Value::Plain(SAID),
        changed: at,
        changed_by: None,
    };
    settings::set_install(w, &set)?;
    out.note("settings", "value", text(SAID));
    w.meta_set("made_up_by_rust", Some(SAID))?;
    out.note("meta", "v", text(SAID));
    let mut detail = Object::new();
    detail.insert("name".to_owned(), text(SAID));
    activity::log(
        w,
        &activity::Entry {
            at,
            profile: None,
            action: &Action::BackupRestore,
            actor: Actor::System(System::CommandLine),
            detail: Some(&KeptAscii(Value::Object(detail))),
            ip: None,
            session: None,
            item: None,
            keep_days: None,
            demo: false,
        },
    )?;
    out.note("activity", "action", text("backup.restore"));
    Ok(())
}

/// A member who is no owner is given the other such role; else an account that is none of a profile's is made a viewer
/// of it. An owner is changed only where there is neither: what an owner made ends with the role, at 0.4.2's next start
fn membership(w: &Write<'_>, out: &mut Touched, mine: &[ProfileId], people: &[UserId]) -> Made<()> {
    let mut members = Vec::new();
    for &profile in mine {
        for row in memberships::of_profile(w, profile)? {
            members.push((profile, row?));
        }
    }
    let lower = members.iter().find(|(_, row)| row.role != Role::Owner);
    let free = mine.iter().find_map(|&profile| {
        let taken = |user: &&UserId| {
            !members
                .iter()
                .any(|(of, row)| of.0 == profile.0 && row.user_id == user.0)
        };
        people.iter().find(taken).map(|user| (profile, *user))
    });
    let (role, said) = match lower {
        Some((_, row)) if row.role == Role::Editor => (Role::Viewer, "viewer"),
        Some(_) => (Role::Editor, "editor"),
        None => (Role::Viewer, "viewer"),
    };
    match (lower, free, members.first()) {
        (Some((profile, row)), ..) | (None, None, Some((profile, row))) => {
            memberships::update(w, *profile, row.user_id, &[memberships::Change::Role(role)])?;
        }
        (None, Some((profile, user)), _) => {
            let new = memberships::New {
                user_id: user.0,
                role,
            };
            memberships::insert(w, profile, &new)?;
        }
        (None, None, None) => {
            out.empty.push(text("memberships"));
            return Ok(());
        }
    }
    out.note("memberships", "role", text(said));
    Ok(())
}

/// The numbers of the profiles and of the accounts
fn owners(read: &Read<'_>) -> Result<(Vec<ProfileId>, Vec<UserId>), StoreError> {
    let mine = profiles::all(read)?
        .map(|row| row.map(|row| ProfileId(row.id)))
        .collect::<Result<_, _>>()?;
    let people = users::all(read)?
        .map(|row| row.map(|row| UserId(row.id)))
        .collect::<Result<_, _>>()?;
    Ok((mine, people))
}

const ADDED: &str = "made-up-by-rust.bin";
const REMOVED: &str = "made-up-to-remove.bin";

fn touch(dir: &Path) -> Made<Value> {
    let ring = keys()?;
    let store = open(dir)?;
    let at = clock()?;
    let (mine, people) = store.read(owners)?;
    let everyones: Vec<Option<ProfileId>> = std::iter::once(None)
        .chain(mine.iter().copied().map(Some))
        .collect();
    let mut out = Touched::default();
    let mut failed = None;
    let saved = store.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            let done = records(w, &mut out, &mine, &everyones, &people, at)
                .and_then(|()| entered(w, &mut out, &mine, &people, at))
                .and_then(|()| install(w, &mut out, &mine, &everyones, &people, at));
            done.map_err(|error| {
                failed = Some(format!("{error:?}"));
                StoreError::Constraint
            })
        },
    );
    if let Some(failed) = failed {
        return Err(failed.into());
    }
    saved?;
    // beside the first profile's files, or the build's where there is no profile
    let folder = match mine.first() {
        Some(profile) => store.folder().profile(profile.0),
        None => store.folder().data().join("build"),
    };
    files::make_folders(&folder)?;
    let removed = folder.join(REMOVED).exists();
    store.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            files::write_sealed(&folder.join(ADDED), &ring, SAID.as_bytes())?;
            if removed {
                w.remove_after(folder.join(REMOVED));
            }
            Ok::<_, StoreError>(())
        },
    )?;
    let inside = folder.strip_prefix(store.folder().data())?;
    Ok(object([
        ("changed", Value::Array(out.changed)),
        ("empty", Value::Array(out.empty)),
        ("added", text(&inside.join(ADDED).to_string_lossy())),
        ("removed", Value::Bool(removed)),
    ]))
}

// ---------------------------------------------------------------- backups, restores and keys

fn what(dir: &Path, store: &Store) -> Made<What> {
    let settings = dir.join("server-settings.json");
    let server = if settings.is_file() {
        vec![ServerFile {
            name: "server-settings.json".to_owned(),
            path: settings,
            sealed: false,
        }]
    } else {
        Vec::new()
    };
    let (mine, _) = store.read(owners)?;
    let slots = std::iter::once(String::new())
        .chain(mine.iter().map(|profile| profile.0.to_string()))
        .collect();
    let watch = watch_store()
        .filter(|folder| folder.is_dir())
        .map(|folder| Receiver { folder, slots });
    Ok(What {
        server,
        watch_seen: watch.is_some(),
        watch,
    })
}

fn backup(dir: &Path, to: &Path) -> Made<Value> {
    let store = open(dir)?;
    let what = what(dir, &store)?;
    let made = create(&store, to, &what, now()?, &Limits::server(), &mut |_, _| {})?;
    Ok(object([
        ("name", text(&made.name)),
        ("left_out", counted(made.left_out)),
        ("plain", counted(made.plain)),
        ("lacks", text(&format!("{:?}", made.lacks))),
    ]))
}

fn checked(dir: &Path, archive: &Path) -> Made<Value> {
    let ring = keys()?;
    let backup = verify(archive, &ring, &Limits::server())?;
    let report = check(&backup, &Folder::new(dir));
    Ok(object([
        ("ok", Value::Bool(report.ok)),
        ("origin", text(&format!("{:?}", report.origin))),
        ("report", text(&format!("{report:?}"))),
    ]))
}

fn restore(dir: &Path, archive: &Path, how: How, stop: &str) -> Made<Value> {
    let ring = keys()?;
    let lock = lock::take(dir).map_err(StoreError::from)?;
    let backup = verify(archive, &ring, &Limits::server())?;
    let receiver = env::var_os("SANGUITY_WATCH_KEYS")
        .map(PathBuf::from)
        .and_then(|path| path.parent().map(Path::to_path_buf));
    let ready = prepare(
        &lock,
        &Folder::new(dir),
        receiver.as_deref(),
        backup,
        how,
        now()?,
    )?;
    // 0.4.2's backups have no mark
    let swapped = ready.told().swap()?;
    if stop == "swapped" {
        std::process::exit(0);
    }
    let done = swapped.finish(|_, _| {
        if stop == "finishing" {
            std::process::exit(0);
        }
        Ok(())
    })?;
    Ok(object([
        ("kept", Value::Bool(done.facts.kept)),
        ("aside", done.aside.as_deref().map_or(Value::Null, text)),
        ("watch", done.watch.as_deref().map_or(Value::Null, text)),
        ("untidy", counted(done.untidy.len() as u64)),
        ("carried", counted(done.facts.carried)),
        ("left_out", done.facts.left_out.map_or(Value::Null, counted)),
    ]))
}

fn put_back(dir: &Path) -> Made<Value> {
    let lock = lock::take(dir).map_err(StoreError::from)?;
    let receiver = env::var_os("SANGUITY_WATCH_KEYS")
        .map(PathBuf::from)
        .and_then(|path| path.parent().map(Path::to_path_buf))
        .filter(|path| path.is_dir());
    let put = put_back_with(&lock, &Folder::new(dir), receiver.as_deref())?;
    Ok(object([
        ("was", Value::Bool(put.was)),
        ("missing", text(&format!("{:?}", put.missing))),
    ]))
}

fn resealed(dir: &Path) -> Made<Value> {
    let store = open(dir)?;
    let build = store.folder().data().join("build");
    let done = reseal(&store, &build, |_| {})?;
    Ok(object([("resealed", text(&format!("{done:?}")))]))
}

fn hold(dir: &Path) -> Made<Value> {
    let store = open(dir)?;
    let mut out = io::stdout();
    writeln!(
        out,
        "{}",
        written(&object([("holding", Value::Bool(true))]))
    )?;
    out.flush()?;
    io::stdin().read_to_end(&mut Vec::new())?;
    drop(store);
    Ok(object([("held", Value::Bool(true))]))
}
