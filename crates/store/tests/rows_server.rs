//! What the server's routes, timers and command line read and write: share links, calendar feeds, notifications, runs,
//! contacts with other computers. Each step of a table that 0.4.2's own functions took on a database is taken here on
//! one like it, and gives the same

mod kit;

use std::io::Read as _;
use std::sync::Barrier;
use std::thread;

use flate2::read::GzDecoder;
use kit::*;
use pycompat::json::{self, Int, Object, Value};
use rusqlite::types::{Value as Cell, ValueRef};
use rusqlite::{Connection, TransactionBehavior, params_from_iter};
use store::activity::{self, Action, Actor, Clearing, Entry, System};
use store::error::StoreError;
use store::open::Store;
use store::rows::notices::{Kind, optins, sent, topics};
use store::rows::people::{Secret, profiles};
use store::rows::runs::{
    self, Ask, BackupKind, End, Note, OffsiteKind, Origin, Run, RunId, State, contacts,
};
use store::rows::sharing::{Found, Port, Unsound, feeds, links};
use store::rows::{ProfileId, UserId};
use store::sealed::{Body, Kept, KeptAscii, Sealed, Unread};
use store::tx::{Read, Write};

const A: ProfileId = ProfileId(1);
const B: ProfileId = ProfileId(2);
const U: UserId = UserId(1);
const V: UserId = UserId(2);

fn int(number: i64) -> Value {
    Value::Int(Int::Small(number))
}

fn text(of: &str) -> Value {
    Value::Str(of.to_owned())
}

fn or_null<T>(of: Option<T>, value: impl FnOnce(T) -> Value) -> Value {
    of.map_or(Value::Null, value)
}

fn object<const N: usize>(of: [(&'static str, Value); N]) -> Value {
    let mut made = Object::new();
    for (key, value) in of {
        made.insert(key, value);
    }
    Value::Object(made)
}

fn said(of: &Value) -> String {
    json::write(
        of,
        json::Style {
            ascii: true,
            sort_keys: true,
            compact: true,
        },
    )
}

/// A step's arguments, taken one after the other
struct Args(std::vec::IntoIter<Value>);

impl Args {
    fn next(&mut self) -> Made<Value> {
        Ok(self.0.next().ok_or("an argument is missing")?)
    }

    fn int(&mut self) -> Made<i64> {
        self.maybe_int()?.ok_or_else(|| "no number".into())
    }

    fn maybe_int(&mut self) -> Made<Option<i64>> {
        match self.next()? {
            Value::Int(Int::Small(number)) => Ok(Some(number)),
            Value::Null => Ok(None),
            _ => Err("no number".into()),
        }
    }

    fn text(&mut self) -> Made<String> {
        self.maybe_text()?.ok_or_else(|| "no text".into())
    }

    fn maybe_text(&mut self) -> Made<Option<String>> {
        match self.next()? {
            Value::Str(text) => Ok(Some(text)),
            Value::Null => Ok(None),
            _ => Err("no text".into()),
        }
    }

    fn flag(&mut self) -> Made<bool> {
        self.maybe_flag()?.ok_or_else(|| "no flag".into())
    }

    fn maybe_flag(&mut self) -> Made<Option<bool>> {
        match self.next()? {
            Value::Bool(flag) => Ok(Some(flag)),
            Value::Null => Ok(None),
            _ => Err("no flag".into()),
        }
    }

    fn profile(&mut self) -> Made<ProfileId> {
        self.int().map(ProfileId)
    }

    fn user(&mut self) -> Made<UserId> {
        self.int().map(UserId)
    }

    /// A token's hash, as 0.4.2 stores it
    fn hash(&mut self) -> Made<Secret> {
        Ok(hash_of(&self.text()?))
    }
}

fn hash_of(token: &str) -> Secret {
    use sha2::{Digest, Sha256};
    let digest = Sha256::digest(token.as_bytes());
    Secret::new(
        &digest
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>(),
    )
}

fn cell(of: Value) -> Made<Cell> {
    Ok(match of {
        Value::Null => Cell::Null,
        Value::Int(Int::Small(number)) => Cell::Integer(number),
        Value::Str(text) => Cell::Text(text),
        _ => return Err("not a value of a row's".into()),
    })
}

/// Each row of the table, what is sealed opened
fn rows(db: &Connection, table: &str) -> Made<Value> {
    let ring = keys()?;
    let mut statement = db.prepare(&format!("SELECT * FROM {table} ORDER BY rowid"))?;
    let columns = statement.column_count();
    let mut found = statement.query([])?;
    let mut out = Vec::new();
    while let Some(row) = found.next()? {
        let mut cells = Vec::new();
        for at in 0..columns {
            cells.push(match row.get_ref(at)? {
                ValueRef::Null => Value::Null,
                ValueRef::Integer(number) => int(number),
                ValueRef::Text(_) => {
                    let held: String = row.get(at)?;
                    if held.starts_with("enc:") {
                        let opened = vault::seal::open_field(&ring, &held)?;
                        Value::Array(vec![text("sealed"), Value::Str(opened)])
                    } else {
                        Value::Str(held)
                    }
                }
                _ => return Err("neither a number nor a text".into()),
            });
        }
        out.push(Value::Array(cells));
    }
    Ok(Value::Array(out))
}

fn array(of: Value) -> Made<Vec<Value>> {
    match of {
        Value::Array(values) => Ok(values),
        _ => Err("no list".into()),
    }
}

/// Puts rows as they were stored in the place of a table's own
fn put(db: &Connection, args: &mut Args) -> Done {
    let (table, columns, rows) = (args.text()?, array(args.next()?)?, array(args.next()?)?);
    db.execute(&format!("DELETE FROM {table}"), [])?;
    let marks = vec!["?"; columns.len()].join(", ");
    let mut statement = db.prepare(&format!("INSERT INTO {table} VALUES({marks})"))?;
    for row in rows {
        let cells = array(row)?.into_iter().map(cell);
        statement.execute(params_from_iter(cells.collect::<Made<Vec<_>>>()?))?;
    }
    Ok(())
}

/// What a step gives, or the store's own refusal
type Gave = Made<Result<Value, StoreError>>;

/// Takes each step of a table on a new store and holds what it gives to what 0.4.2's gave; `steps` is how many there
/// are
fn play(test: &str, table: &str, steps: usize, take: fn(&Store, &str, &mut Args) -> Gave) -> Done {
    let (_, store, db) = new_store(test)?;
    let mut taken = 0;
    for (at, line) in table.lines().enumerate() {
        let mut fields = line.split('\t');
        let mut next = || fields.next().ok_or("a field is missing");
        let (name, args, gave) = (next()?, next()?, parsed(next()?)?);
        let mut args = Args(array(parsed(args)?)?.into_iter());
        let ours = match name {
            "sql" => {
                db.execute(&args.text()?, [])?;
                Value::Null
            }
            "raw" => {
                put(&db, &mut args)?;
                Value::Null
            }
            "rows" => rows(&db, &args.text()?)?,
            name => match take(&store, name, &mut args)? {
                Ok(ours) => ours,
                Err(StoreError::Constraint) => text("constraint"),
                Err(StoreError::Full) => text("full"),
                Err(error) => return Err(error.into()),
            },
        };
        assert!(args.0.next().is_none(), "line {}: {name}", at + 1);
        assert_eq!(said(&ours), said(&gave), "line {}: {line}", at + 1);
        taken += 1;
    }
    assert_eq!(taken, steps);
    Ok(())
}

fn open<T: Body>(r: &Read<'_>, sealed: &Sealed<T>) -> Result<T, StoreError> {
    let refused = |_| StoreError::Body {
        table: "a table",
        column: "a sealed column",
    };
    r.open(sealed).map_err(refused)
}

fn all<R>(found: Vec<Result<R, Unsound>>) -> Result<Vec<R>, StoreError> {
    found
        .into_iter()
        .map(|row| row.map_err(|unsound| unsound.error))
        .collect()
}

fn listed<R>(
    found: Vec<Result<R, Unsound>>,
    value: impl FnMut(R) -> Result<Value, StoreError>,
) -> Result<Value, StoreError> {
    let values: Result<Vec<_>, _> = all(found)?.into_iter().map(value).collect();
    values.map(Value::Array)
}

fn many(count: usize) -> Value {
    int(i64::try_from(count).unwrap_or(i64::MAX))
}

fn user_of(user: UserId) -> Value {
    int(user.0)
}

// ---------------------------------------------------------------- share links and calendar feeds

const DAY: i64 = 86_400;

fn label(r: &Read<'_>, of: Option<&Sealed<String>>) -> Result<Value, StoreError> {
    of.map_or(Ok(text("")), |label| open(r, label).map(Value::Str))
}

/// As `share_links._out` has a link
fn link(r: &Read<'_>, of: &links::Link) -> Result<Value, StoreError> {
    let Kept(Value::Object(mut out)) = open(r, &of.scope)? else {
        return Err(StoreError::Full);
    };
    out.remove("labsAs");
    for (key, value) in [
        ("id", int(of.id)),
        ("label", label(r, of.label.as_ref())?),
        ("created", int(of.created)),
        ("created_by", text(&of.maker_name)),
        ("expires", int(of.expires)),
        ("revoked", or_null(of.revoked, int)),
        ("revoked_by", or_null(of.revoked_by.as_deref(), text)),
        ("views", int(of.views)),
        ("last_viewed", or_null(of.last_viewed, int)),
        ("state", text(of.state.as_str())),
        ("internet", Value::Bool(of.internet)),
    ] {
        out.insert(key, value);
    }
    Ok(Value::Object(out))
}

/// As `calendar._row` has a feed, with what `more` adds
fn feed(of: &feeds::Feed, more: &[(&'static str, &str)]) -> Value {
    let Value::Object(mut out) = object([
        ("id", int(of.id)),
        ("details", text(of.details.as_str())),
        ("labs", Value::Bool(of.labs)),
        ("meds", Value::Bool(of.meds)),
        ("tz", or_null(of.tz.as_deref(), text)),
        ("created", int(of.created)),
        ("rotated", or_null(of.rotated, int)),
        ("last_fetched", or_null(of.last_fetched, int)),
        ("internet", Value::Bool(of.internet)),
    ]) else {
        return Value::Null;
    };
    for (key, value) in more {
        out.insert(*key, text(value));
    }
    if !more.is_empty() {
        out.insert("user_id", int(of.user.0));
    }
    Value::Object(out)
}

/// A time zone as `calendar._tz` has it: those of the table are good, or empty
fn zone(of: &str) -> Option<&str> {
    Some(of).filter(|of| !of.is_empty())
}

fn details(of: &str) -> Made<feeds::Details> {
    Ok(feeds::Details::named(of).ok_or("no such details")?)
}

fn sharing(store: &Store, name: &str, args: &mut Args) -> Gave {
    Ok(match name {
        "link.make" => {
            let (now, profile, maker, maker_name) =
                (args.int()?, args.profile()?, args.user()?, args.text()?);
            let (hash, label, scope) = (args.hash()?, args.text()?, args.next()?);
            let (hours, internet) = (args.int()?, args.flag()?);
            let Value::Object(mut scope) = scope else {
                return Err("no scope".into());
            };
            scope.insert("labsAs", text("ticked"));
            let new = links::New {
                maker,
                maker_name: &maker_name,
                hash: &hash,
                label: Some(&label),
                scope: &Kept(Value::Object(scope)),
                created: now,
                expires: now + hours * 3600,
                internet,
            };
            write(store, |w| {
                // nothing of one that is refused is kept
                let made = links::make(w, profile, &new)?;
                made.map(int).ok_or(StoreError::Full)
            })
        }
        "link.list" => {
            let (now, profile) = (args.int()?, args.profile()?);
            write(store, |w| {
                links::stop_unowned(w, Some(profile), now)?;
                listed(links::of_profile(w, profile, now)?, |of| link(w, &of))
            })
        }
        "link.get" => {
            let (now, profile, id) = (args.int()?, args.profile()?, args.int()?);
            read(store, |r| {
                let found = links::get(r, profile, id, now)?;
                found.map_or(Ok(Value::Null), |of| link(r, &of))
            })
        }
        "link.working" => {
            let (now, profile) = (args.int()?, args.profile()?);
            read(store, |r| links::count_working(r, profile, now).map(int))
        }
        "link.find" => {
            let (now, hash) = (args.int()?, args.hash()?);
            let (found, lost) = match read(store, |r| {
                Ok(match links::find(r, &hash, now, Port::Own)? {
                    Found::Opens(links::Opened { link, profile_name }) => (
                        object([
                            ("id", int(link.id)),
                            ("profile", int(link.profile.0)),
                            ("maker", or_null(link.maker, user_of)),
                            ("label", label(r, link.label.as_ref())?),
                            ("name", text(&profile_name)),
                            ("scope", open(r, &link.scope)?.0),
                            ("internet", Value::Bool(link.internet)),
                        ]),
                        None,
                    ),
                    Found::Lost(profile) => (Value::Null, Some(profile)),
                    Found::None => (Value::Null, None),
                })
            }) {
                Ok(found) => found,
                Err(error) => return Ok(Err(error)),
            };
            if lost.is_some() {
                write(store, |w| links::stop_unowned(w, lost, now))?;
            }
            Ok(found)
        }
        "link.viewed" => {
            let (now, profile, id, again) =
                (args.int()?, args.profile()?, args.int()?, args.flag()?);
            write(store, |w| {
                links::viewed(w, profile, id, now, again).map(Value::Bool)
            })
        }
        "link.revoke" => {
            let (now, profile, id, name) =
                (args.int()?, args.profile()?, args.int()?, args.text()?);
            write(store, |w| {
                let ended = links::revoke(w, profile, id, now, &name)?;
                ended.map_or(Ok(Value::Null), |ended| {
                    Ok(text(&ended.label?.unwrap_or_default()))
                })
            })
        }
        "link.stop" => {
            let (now, profile) = (args.int()?, args.maybe_int()?.map(ProfileId));
            write(store, |w| links::stop_unowned(w, profile, now).map(many))
        }
        "feed.make" => {
            let (now, profile, user, hash) =
                (args.int()?, args.profile()?, args.user()?, args.hash()?);
            let (said, labs, meds) = (args.text()?, args.flag()?, args.flag()?);
            let (tz, internet) = (args.maybe_text()?, args.flag()?);
            let new = feeds::New {
                hash: &hash,
                details: details(&said)?,
                labs,
                meds,
                tz: tz.as_deref().and_then(zone),
                internet,
                created: now,
            };
            write(store, |w| {
                feeds::make(w, profile, user, &new)?;
                Ok(Value::Bool(true))
            })
        }
        "feed.rotate" => {
            let (now, profile, user, hash) =
                (args.int()?, args.profile()?, args.user()?, args.hash()?);
            let internet = args.maybe_flag()?;
            write(store, |w| {
                feeds::rotate(w, profile, user, &hash, now, internet).map(Value::Bool)
            })
        }
        "feed.change" => {
            let (profile, user, said) = (args.profile()?, args.user()?, args.maybe_text()?);
            let (labs, meds, tz) = (args.maybe_flag()?, args.maybe_flag()?, args.maybe_text()?);
            let changes = feeds::Changes {
                details: said.as_deref().map(details).transpose()?,
                labs,
                meds,
                tz: tz.as_deref().map(zone),
                internet: args.maybe_flag()?,
            };
            write(store, |w| {
                feeds::change(w, profile, user, &changes).map(Value::Bool)
            })
        }
        "feed.mine" => {
            let (profile, user) = (args.profile()?, args.user()?);
            read(store, |r| {
                Ok(or_null(feeds::mine(r, profile, user)?, |of| feed(&of, &[])))
            })
        }
        "feed.list" => {
            let profile = args.profile()?;
            read(store, |r| {
                listed(feeds::of_profile(r, profile)?, |of| {
                    Ok(feed(&of.feed, &[("username", &of.username)]))
                })
            })
        }
        "feed.find" => {
            let (profile, hash) = (args.profile()?, args.hash()?);
            let (found, lost) = match read(store, |r| {
                Ok(match feeds::find(r, profile, &hash, Port::Own)? {
                    Found::Opens(of) => (feed(&of.feed, &[("name", &of.profile_name)]), None),
                    Found::Lost(profile) => (Value::Null, Some(profile)),
                    Found::None => (Value::Null, None),
                })
            }) {
                Ok(found) => found,
                Err(error) => return Ok(Err(error)),
            };
            if let Some(profile) = lost {
                write(store, |w| feeds::drop_lost(w, profile, &hash))?;
            }
            Ok(found)
        }
        "feed.remove" => {
            let (profile, id) = (args.profile()?, args.int()?);
            write(store, |w| {
                feeds::remove(w, profile, id)?.map_or(Ok(Value::Null), |whose| {
                    Ok(object([
                        ("user_id", int(whose.user.0)),
                        ("username", text(&whose.username?)),
                    ]))
                })
            })
        }
        "feed.remove_own" => {
            let (profile, user) = (args.profile()?, args.user()?);
            write(store, |w| {
                feeds::remove_own(w, profile, user).map(Value::Bool)
            })
        }
        "feed.drop_of" => {
            let user = args.user()?;
            write(store, |w| feeds::drop_of(w, user).map(many))
        }
        "feed.drop_lost" => write(store, |w| feeds::drop_without_access(w, None).map(many)),
        "feed.owner" => {
            let (profile, id) = (args.profile()?, args.int()?);
            read(store, |r| {
                Ok(or_null(feeds::owner_of(r, profile, id)?, user_of))
            })
        }
        "feed.count" => {
            let user = args.user()?;
            read(store, |r| feeds::count_of(r, user).map(int))
        }
        "feed.fetched" => {
            let (now, profile, id) = (args.int()?, args.profile()?, args.int()?);
            write(store, |w| {
                feeds::fetched(w, profile, id, now).map(Value::Bool)
            })
        }
        _ => return Err(format!("no such step: {name}").into()),
    })
}

#[test]
fn links_and_feeds_are_pythons() -> Done {
    play(
        "rows_sharing",
        include_str!("data/rows_sharing.tsv"),
        985,
        sharing,
    )
}

/// A link of `profile` that `maker` made at 1,000 and that ends at 2,000, its token `token`
fn link_of(
    w: &Write<'_>,
    profile: ProfileId,
    maker: UserId,
    token: &str,
) -> Result<i64, StoreError> {
    let new = links::New {
        maker,
        maker_name: "maker then",
        hash: &hash_of(token),
        label: Some("a label of Zoë's"),
        scope: &Kept(object([("sections", Value::Array(vec![text("visits")]))])),
        created: 1000,
        expires: 2000,
        internet: false,
    };
    links::make(w, profile, &new)?.ok_or(StoreError::Full)
}

fn feed_of(
    w: &Write<'_>,
    profile: ProfileId,
    user: UserId,
    token: &str,
) -> Result<i64, StoreError> {
    let new = feeds::New {
        hash: &hash_of(token),
        details: feeds::Details::Full,
        labs: true,
        meds: false,
        tz: Some("Europe/Paris"),
        internet: false,
        created: 1000,
    };
    feeds::make(w, profile, user, &new)
}

fn opens<T>(found: &Found<T>) -> bool {
    matches!(found, Found::Opens(_))
}

fn lost<T>(found: &Found<T>) -> Option<ProfileId> {
    match found {
        Found::Lost(profile) => Some(*profile),
        _ => None,
    }
}

fn nothing<T>(found: &Found<T>) -> bool {
    matches!(found, Found::None)
}

/// What the link of that token gives on that port
fn link_found(
    store: &Store,
    token: &str,
    now: i64,
    port: Port,
) -> Result<Found<links::Opened>, StoreError> {
    read(store, |r| links::find(r, &hash_of(token), now, port))
}

fn feed_found(store: &Store, token: &str, port: Port) -> Result<Found<feeds::Opened>, StoreError> {
    read(store, |r| feeds::find(r, A, &hash_of(token), port))
}

/// Whether the link and the feed of these tokens open
fn open_now(store: &Store, now: i64) -> Made<(bool, bool)> {
    Ok((
        opens(&link_found(store, "a link", now, Port::Own)?),
        opens(&feed_found(store, "a feed", Port::Own)?),
    ))
}

/// A store where account 1 owns profile 1 and has a link and a feed of it
fn shared(test: &str) -> Made<(Store, Connection)> {
    let (_, store, db) = new_store(test)?;
    db.execute_batch(
        "INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner'), (2, 1, 'owner'), (2, 2, 'owner')",
    )?;
    write(&store, |w| {
        link_of(w, A, U, "a link")?;
        feed_of(w, A, U, "a feed")
    })?;
    assert_eq!(open_now(&store, 1999)?, (true, true));
    Ok((store, db))
}

/// Each way a maker loses access: what was made opens nothing at once, and nothing again when the access is given back
#[test]
fn a_link_whose_maker_lost_access_is_gone() -> Done {
    let give =
        "INSERT OR REPLACE INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner')";
    // (taken away, given back, whether the feed goes with it)
    let ways = [
        ("DELETE FROM memberships WHERE user_id = 1", give, true),
        (
            "UPDATE memberships SET role = 'editor' WHERE user_id = 1",
            give,
            false,
        ),
        (
            "UPDATE memberships SET role = 'viewer' WHERE user_id = 1",
            give,
            false,
        ),
        (
            "UPDATE memberships SET profile_id = 2 WHERE user_id = 1",
            give,
            true,
        ),
        (
            "UPDATE users SET disabled = 1 WHERE id = 1",
            "UPDATE users SET disabled = 0",
            true,
        ),
        (
            "DELETE FROM users WHERE id = 1",
            "INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0);
             INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner')",
            true,
        ),
        (
            "DELETE FROM profiles WHERE id = 1",
            "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0);
             INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'owner')",
            true,
        ),
    ];
    for (at, (taken, given, feed_too)) in ways.into_iter().enumerate() {
        let (store, db) = shared(&format!("lost_access_{at}"))?;
        db.execute_batch(taken)?;
        assert_eq!(open_now(&store, 1500)?, (false, !feed_too), "{taken}");
        assert_eq!(read(&store, |r| links::count_working(r, A, 1500))?, 0);
        for link in read(&store, |r| links::of_profile(r, A, 1500))? {
            assert!(link.map_err(|unsound| unsound.error)?.state == links::State::MakerNotOwner);
        }
        // what went with its profile is not there to be stopped
        let there = count(&db, "SELECT COUNT(*) FROM share_links")?;
        let found = link_found(&store, "a link", 1500, Port::Own)?;
        assert_eq!(lost(&found), (there > 0).then_some(A), "{taken}");
        let stopped = write(&store, |w| links::stop_unowned(w, Some(A), 1500))?;
        assert_eq!(i64::try_from(stopped)?, there, "{taken}");
        // and then there is nothing more to write
        assert!(nothing(&link_found(&store, "a link", 1500, Port::Own)?));
        let found = feed_found(&store, "a feed", Port::Own)?;
        let feed_there = count(&db, "SELECT COUNT(*) FROM calendar_feeds")? > 0;
        // one whose profile is gone went with it
        assert_eq!(
            lost(&found),
            (feed_too && feed_there).then_some(A),
            "{taken}"
        );
        let others = write(&store, |w| feeds::drop_lost(w, B, &hash_of("a feed")))?;
        assert!(!others, "{taken}");
        let dropped = write(&store, |w| feeds::drop_lost(w, A, &hash_of("a feed")))?;
        let gone = count(&db, "SELECT COUNT(*) FROM calendar_feeds")? == 0;
        assert_eq!(gone, feed_too, "{taken}");
        assert_eq!(
            dropped,
            feed_too && !taken.starts_with("DELETE FROM users") && !taken.contains("profiles")
        );
        if feed_too {
            assert!(nothing(&feed_found(&store, "a feed", Port::Own)?));
        }
        db.execute_batch(given)?;
        assert_eq!(open_now(&store, 1501)?, (false, !feed_too), "{given}");
    }
    Ok(())
}

/// A link opens until the second it ends at, and a token opens what is its own alone
#[test]
fn a_link_opens_for_its_token_and_its_time() -> Done {
    let (store, _db) = shared("its_time")?;
    assert!(!open_now(&store, 2000)?.0);
    read(&store, |r| {
        for token in ["", "a", "a feed", "A link", "a link "] {
            assert!(nothing(&links::find(r, &hash_of(token), 1500, Port::Own)?));
        }
        // a feed's address names its profile
        assert!(nothing(&feeds::find(r, B, &hash_of("a feed"), Port::Own)?));
        assert!(links::get(r, B, 1, 1500)?.is_none());
        assert!(feeds::owner_of(r, B, 1)?.is_none());
        Ok(())
    })?;
    write(&store, |w| {
        assert!(!links::viewed(w, B, 1, 1500, false)?);
        assert!(links::revoke(w, B, 1, 1500, "v")?.is_none());
        assert!(!feeds::fetched(w, B, 1, 1500)?);
        assert!(feeds::remove(w, B, 1)?.is_none());
        assert!(!feeds::drop_lost(w, B, &hash_of("a feed"))?);
        // one whose person still has access stays
        assert!(!feeds::drop_lost(w, A, &hash_of("a feed"))?);
        assert_eq!(links::stop_unowned(w, None, 1500)?, 0);
        assert!(links::revoke(w, A, 1, 1500, "v")?.is_some());
        assert!(links::revoke(w, A, 1, 1501, "u")?.is_none());
        Ok(())
    })?;
    assert_eq!(open_now(&store, 1500)?, (false, true));
    // a fetch is noted once a minute
    for (at, noted) in [
        (1500, true),
        (1500 + feeds::FETCH_NOTE - 1, false),
        (1560, true),
    ] {
        assert_eq!(
            write(&store, |w| feeds::fetched(w, A, 1, at))?,
            noted,
            "{at}"
        );
    }
    Ok(())
}

#[test]
fn a_profile_has_so_many_links_and_no_more() -> Done {
    let (store, db) = shared("most_links")?;
    let new = |w: &Write<'_>, token: &str, created: i64, expires: i64| {
        let new = links::New {
            maker: U,
            maker_name: "u",
            hash: &hash_of(token),
            label: None,
            scope: &Kept(Value::Null),
            created,
            expires,
            internet: true,
        };
        links::make(w, A, &new)
    };
    assert_eq!(
        (links::MOST_WORKING, links::LONGEST_LIFE, links::KEPT_ENDED),
        (20, 90 * DAY, 30 * DAY)
    );
    write(&store, |w| {
        for n in 2..=links::MOST_WORKING {
            assert_eq!(new(w, &format!("link {n}"), 1500, 2000)?, Some(n));
        }
        assert_eq!(new(w, "one more", 1500, 2000)?, None);
        // one that was ended makes room
        links::revoke(w, A, 1, 1500, "u")?;
        assert_eq!(new(w, "one more", 1500, 2000)?, Some(21));
        Ok(())
    })?;
    // it goes once it ended long enough ago, by when it was revoked and not by when it would have ended
    let there = "SELECT COUNT(*) FROM share_links WHERE id = 1";
    for (at, token, left) in [
        (1500 + links::KEPT_ENDED, "later", 1),
        (1501 + links::KEPT_ENDED, "later still", 0),
    ] {
        write(&store, |w| new(w, token, at, at + 1))?;
        assert_eq!(count(&db, there)?, left);
    }
    // a link lasts so long and no longer
    let long = 10_000_000;
    let longest = long + links::LONGEST_LIFE;
    assert!(write(&store, |w| new(w, "longest", long, longest))?.is_some());
    for (token, created, expires) in [
        ("longer", long, longest + 1),
        ("for ever", long, i64::MAX),
        ("before the start", i64::MIN, i64::MAX),
    ] {
        let refused = write(&store, |w| new(w, token, created, expires));
        assert!(matches!(refused, Err(StoreError::Constraint)), "{token}");
    }
    Ok(())
}

#[test]
fn a_link_says_how_it_stands() -> Done {
    use links::State;
    let (store, db) = shared("link_states")?;
    let state = |now| -> Made<State> {
        let link = read(&store, |r| links::get(r, A, 1, now))?.ok_or("no link")?;
        Ok(link.state)
    };
    assert_eq!(
        (state(1999)?, state(2000)?),
        (State::Active, State::Expired)
    );
    db.execute("UPDATE users SET disabled = 1 WHERE id = 1", [])?;
    assert_eq!(
        (state(1999)?, state(2000)?),
        (State::MakerNotOwner, State::Expired)
    );
    // stopped with its maker, and then it stays so
    write(&store, |w| links::stop_unowned(w, Some(A), 1999))?;
    assert_eq!(state(2000)?, State::MakerNotOwner);
    db.execute("UPDATE share_links SET revoked_name = 'u'", [])?;
    assert_eq!(state(2000)?, State::Revoked);
    // a time of 0 is none to 0.4.2, and opens nothing
    db.execute_batch("UPDATE users SET disabled = 0; UPDATE share_links SET revoked = 0")?;
    assert_eq!(
        (state(1999)?, state(2000)?),
        (State::MakerNotOwner, State::Expired)
    );
    assert!(!open_now(&store, 1999)?.0);
    Ok(())
}

/// The name of the column an error is about
fn column<T>(of: Result<T, StoreError>) -> Option<&'static str> {
    match of {
        Err(StoreError::Body { column, .. }) => Some(column),
        _ => None,
    }
}

/// A list's rows by number: read, or not for the column named
fn outline<R>(
    rows: Vec<Result<R, Unsound>>,
    id: impl Fn(&R) -> i64,
) -> Vec<(i64, Option<&'static str>)> {
    rows.into_iter()
        .map(|row| match row {
            Ok(row) => (id(&row), None),
            Err(Unsound { id, error }) => (id, column(Err::<(), _>(error))),
        })
        .collect()
}

/// Damage in any column of a row is said for that row, by its number, and the rows around it are still read
#[test]
fn a_row_that_cannot_be_read_is_said() -> Done {
    let (store, db) = shared("unread_sharing")?;
    write(&store, |w| {
        link_of(w, A, V, "b link")?;
        link_of(w, A, U, "c link")?;
        feed_of(w, A, V, "b feed")
    })?;
    let blob = || Cell::Blob(vec![1, 2]);
    for (name, value) in [
        ("created_name", blob()),
        ("created", Cell::Text("soon".to_owned())),
        ("expires", Cell::Text("never".to_owned())),
        ("expires", Cell::Real(5000.5)),
        ("revoked", blob()),
        ("revoked_name", blob()),
        ("views", blob()),
        ("last_viewed", blob()),
        ("internet", Cell::Integer(2)),
    ] {
        let was = stored(&db, "share_links", name, 2)?;
        set(&db, "share_links", name, 2, value)?;
        let found = read(&store, |r| links::of_profile(r, A, 1500))?;
        assert_eq!(
            outline(found, |l| l.id),
            [(3, None), (2, Some(name)), (1, None)]
        );
        assert_eq!(
            column(read(&store, |r| links::get(r, A, 2, 1500))),
            Some(name)
        );
        let opened = link_found(&store, "b link", 1500, Port::Own);
        if name == "revoked" {
            // whatever is there, it is no working link
            assert!(nothing(&opened?));
        } else {
            assert_eq!(column(opened), Some(name));
        }
        set(&db, "share_links", name, 2, was)?;
    }
    // what is sealed is read and says so when it is opened
    for (value, why) in spoilt() {
        let empty = value == Cell::Text(String::new());
        for name in ["label", "scope"] {
            let was = stored(&db, "share_links", name, 2)?;
            set(&db, "share_links", name, 2, value.clone())?;
            read(&store, |r| {
                let link = links::get(r, A, 2, 1500)?.ok_or(StoreError::Full)?;
                let found = match &link.label {
                    Some(label) if name == "label" => r.open(label).map(|_| ()),
                    // an empty label is none
                    None => Err(Unread::NotAsWritten),
                    _ => r.open(&link.scope).map(|_| ()),
                };
                assert_eq!(link.label.is_none(), empty && name == "label");
                assert!(found.is_err_and(|error| why(&error)), "{name}");
                Ok(())
            })?;
            set(&db, "share_links", name, 2, was)?;
        }
    }
    for (name, value) in [
        ("labs", blob()),
        ("meds", blob()),
        ("tz", blob()),
        ("created", blob()),
        ("rotated", blob()),
        ("last_fetched", blob()),
        ("internet", Cell::Integer(2)),
    ] {
        let was = stored(&db, "calendar_feeds", name, 2)?;
        set(&db, "calendar_feeds", name, 2, value)?;
        let mut found = outline(read(&store, |r| feeds::of_profile(r, A))?, |f| f.feed.id);
        found.sort();
        assert_eq!(found, [(1, None), (2, Some(name))]);
        assert_eq!(column(read(&store, |r| feeds::mine(r, A, V))), Some(name));
        let opened = feed_found(&store, "b feed", Port::Own);
        assert_eq!(column(opened), Some(name));
        set(&db, "calendar_feeds", name, 2, was)?;
    }
    // names of the other tables
    set(&db, "profiles", "name", 1, blob())?;
    set(&db, "users", "username", 2, blob())?;
    read(&store, |r| {
        assert_eq!(
            column(links::find(r, &hash_of("b link"), 1500, Port::Own)),
            Some("name")
        );
        let found = feeds::find(r, A, &hash_of("b feed"), Port::Own);
        assert_eq!(column(found), Some("name"));
        let mut found = outline(feeds::of_profile(r, A)?, |f| f.feed.id);
        found.sort();
        assert_eq!(found, [(1, None), (2, Some("username"))]);
        Ok(())
    })?;
    // it is removed all the same
    let whose = write(&store, |w| feeds::remove(w, A, 2))?.ok_or("no feed")?;
    assert_eq!((whose.user, column(whose.username)), (V, Some("username")));
    assert!(read(&store, |r| feeds::owner_of(r, A, 2))?.is_none());
    Ok(())
}

/// A link whose label can't be opened is ended all the same, and says so beside
#[test]
fn a_link_is_ended_whatever_its_label_holds() -> Done {
    let (store, db) = shared("label_unopened")?;
    for (n, (value, _)) in spoilt().into_iter().enumerate() {
        set(&db, "share_links", "label", 1, value.clone())?;
        db.execute("UPDATE share_links SET revoked = NULL", [])?;
        let ended = write(&store, |w| links::revoke(w, A, 1, 1500, "u"))?.ok_or("not ended")?;
        if value == Cell::Text(String::new()) {
            assert_eq!(ended.label?, None);
        } else {
            assert_eq!(column(ended.label), Some("label"), "{n}");
        }
        assert!(nothing(&link_found(&store, "a link", 1500, Port::Own)?));
    }
    Ok(())
}

/// On the sharing port a token finds what is marked for it and nothing else, whatever the mark holds
#[test]
fn the_sharing_port_finds_only_what_is_marked_for_it() -> Done {
    let (store, db) = shared("ports")?;
    let found = |port| -> Made<(Found<links::Opened>, Found<feeds::Opened>)> {
        Ok((
            link_found(&store, "a link", 1500, port)?,
            feed_found(&store, "a feed", port)?,
        ))
    };
    let mark = |value: Cell| -> Done {
        set(&db, "share_links", "internet", 1, value.clone())?;
        set(&db, "calendar_feeds", "internet", 1, value)
    };
    let (link, feed) = found(Port::Sharing)?;
    assert!(nothing(&link) && nothing(&feed));
    let (link, feed) = found(Port::Own)?;
    assert!(opens(&link) && opens(&feed));
    mark(Cell::Integer(1))?;
    for port in [Port::Own, Port::Sharing] {
        let (link, feed) = found(port)?;
        assert!(opens(&link) && opens(&feed), "{port:?}");
    }
    for value in [
        Cell::Integer(2),
        Cell::Integer(-1),
        Cell::Real(1.5),
        Cell::Text("yes".to_owned()),
        Cell::Blob(vec![b'1']),
    ] {
        mark(value.clone())?;
        let (link, feed) = found(Port::Sharing)?;
        assert!(nothing(&link) && nothing(&feed), "{value:?}");
        assert_eq!(
            column(link_found(&store, "a link", 1500, Port::Own)),
            Some("internet")
        );
        assert_eq!(
            column(feed_found(&store, "a feed", Port::Own)),
            Some("internet")
        );
    }
    // what lost its maker's access is the sharing port's to end only where it is marked
    db.execute("UPDATE users SET disabled = 1 WHERE id = 1", [])?;
    mark(Cell::Integer(0))?;
    let (link, feed) = found(Port::Sharing)?;
    assert!(nothing(&link) && nothing(&feed));
    mark(Cell::Integer(1))?;
    let (link, feed) = found(Port::Sharing)?;
    assert_eq!((lost(&link), lost(&feed)), (Some(A), Some(A)));
    Ok(())
}

/// One that was revoked or has run out is none, whoever made it: nothing is left to end
#[test]
fn only_a_link_that_would_open_is_lost() -> Done {
    let (store, db) = shared("lost_only_if_working")?;
    db.execute(
        "UPDATE memberships SET role = 'viewer' WHERE user_id = 1",
        [],
    )?;
    assert_eq!(
        lost(&link_found(&store, "a link", 1999, Port::Own)?),
        Some(A)
    );
    assert!(nothing(&link_found(&store, "a link", 2000, Port::Own)?));
    assert!(nothing(&link_found(&store, "no link", 1999, Port::Own)?));
    db.execute("UPDATE share_links SET revoked = 1500", [])?;
    assert!(nothing(&link_found(&store, "a link", 1999, Port::Own)?));
    Ok(())
}

/// What lost its maker's access is said lost, and ended, also where another column of it can't be read
#[test]
fn what_is_lost_is_ended_whatever_else_it_holds() -> Done {
    let (store, db) = shared("lost_and_unread")?;
    set(&db, "share_links", "views", 1, Cell::Blob(vec![1]))?;
    set(&db, "calendar_feeds", "labs", 1, Cell::Blob(vec![1]))?;
    db.execute(
        "UPDATE memberships SET role = 'viewer' WHERE user_id = 1",
        [],
    )?;
    db.execute("UPDATE users SET disabled = 1 WHERE id = 1", [])?;
    assert_eq!(
        lost(&link_found(&store, "a link", 1500, Port::Own)?),
        Some(A)
    );
    assert_eq!(lost(&feed_found(&store, "a feed", Port::Own)?), Some(A));
    write(&store, |w| {
        assert_eq!(links::stop_unowned(w, Some(A), 1500)?, 1);
        assert!(feeds::drop_lost(w, A, &hash_of("a feed"))?);
        Ok(())
    })?;
    assert!(nothing(&link_found(&store, "a link", 1500, Port::Own)?));
    assert!(nothing(&feed_found(&store, "a feed", Port::Own)?));
    Ok(())
}

/// Any mark on an account but 0 is no access, and what ends for it is ended for one profile or for all
#[test]
fn access_ends_by_one_condition() -> Done {
    let (store, db) = shared("one_condition")?;
    write(&store, |w| {
        feed_of(w, B, V, "v feed")?;
        link_of(w, B, V, "v link")?;
        optins::turn_on(w, U, A, Kind::Doses, 1)?;
        optins::turn_on(w, V, B, Kind::Doses, 1)
    })?;
    db.execute("UPDATE users SET disabled = 2", [])?;
    read(&store, |r| {
        assert!(!optins::wants(r, U, A, Kind::Doses)?);
        assert!(optins::wanting(r, A, Kind::Doses)?.is_empty());
        Ok(())
    })?;
    assert_eq!(
        lost(&link_found(&store, "a link", 1500, Port::Own)?),
        Some(A)
    );
    assert_eq!(lost(&feed_found(&store, "a feed", Port::Own)?), Some(A));
    let left = |table: &str| count(&db, &format!("SELECT SUM(profile_id) FROM {table}"));
    write(&store, |w| {
        assert_eq!(feeds::drop_without_access(w, Some(B))?, 1);
        assert_eq!(optins::drop_without_access(w, Some(B))?, 1);
        assert_eq!(links::stop_unowned(w, Some(B), 1500)?, 1);
        Ok(())
    })?;
    assert_eq!((left("calendar_feeds")?, left("notify_optins")?), (1, 1));
    assert!(write(&store, |w| feeds::drop_lost(
        w,
        A,
        &hash_of("a feed")
    ))?);
    write(&store, |w| {
        assert_eq!(optins::drop_without_access(w, None)?, 1);
        assert_eq!(links::stop_unowned(w, None, 1500)?, 1);
        assert_eq!(feeds::drop_without_access(w, None)?, 0);
        Ok(())
    })?;
    Ok(())
}

/// Nothing that is handed out shows a token's hash, a label or a name
#[test]
fn what_is_shared_is_in_no_debug() -> Done {
    let (store, _db) = shared("debug_sharing")?;
    let hash = hash_of("a link");
    let shown = read(&store, |r| {
        let (link, feed) = (
            links::find(r, &hash, 1500, Port::Own)?,
            feeds::find(r, A, &hash_of("a feed"), Port::Own)?,
        );
        let new = feeds::New {
            hash: &hash,
            details: feeds::Details::Full,
            labs: true,
            meds: true,
            tz: None,
            internet: false,
            created: 0,
        };
        Ok(format!(
            "{link:?} {feed:?} {:?} {:?} {new:?} {:?}",
            links::of_profile(r, A, 1500)?,
            feeds::of_profile(r, A)?,
            feeds::Changes::default()
        ))
    })?;
    assert_eq!(
        shown,
        "Opens(Opened) Opens(Opened) [Ok(Link)] [Ok(Theirs)] New Changes"
    );
    // a token that is another link's already
    let again =
        write(&store, |w| link_of(w, A, U, "a link")).map_err(|error| format!("{error:?} {error}"));
    assert!(again.is_err_and(|error| !error.contains(hash.expose()) && !error.contains("token")));
    Ok(())
}

/// Every link and feed that 0.4.2 left in the recorded database is read, and every sealed value opened
#[test]
fn the_recorded_links_and_feeds_are_read() -> Done {
    let (store, db) = recorded_store("server_sharing")?;
    let (made, fed) = read(&store, |r| {
        let (mut made, mut fed) = (0, 0);
        for profile in profiles::all(r)? {
            let profile = ProfileId(profile?.id);
            for link in all(links::of_profile(r, profile, 0)?)? {
                open(r, &link.scope)?;
                label(r, link.label.as_ref())?;
                made += 1;
            }
            fed += all(feeds::of_profile(r, profile)?)?.len();
        }
        Ok((made, fed))
    })?;
    assert!(made > 0 && made == count(&db, "SELECT COUNT(*) FROM share_links")?);
    assert!(fed > 0 && many(fed) == int(count(&db, "SELECT COUNT(*) FROM calendar_feeds")?));
    Ok(())
}

/// What is sealed of a link is the text that 0.4.2 sealed there, to the letter
#[test]
fn a_link_is_sealed_as_pythons_text() -> Done {
    let (_, store, db) = new_store("sealed_links")?;
    for (at, (_, scope)) in (1..).zip(recorded("share_links.scope")?) {
        let (kept, hash) = (Kept(parsed(&scope)?), hash_of(&scope));
        let new = links::New {
            maker: U,
            maker_name: "u",
            hash: &hash,
            label: Some(&scope),
            scope: &kept,
            created: 1,
            expires: 2,
            internet: false,
        };
        assert_eq!(write(&store, |w| links::make(w, A, &new))?, Some(at));
        assert_eq!(opened(&db, "share_links", "scope", at)?, scope);
        assert_eq!(opened(&db, "share_links", "label", at)?, scope);
    }
    Ok(())
}

// ---------------------------------------------------------------- notifications

fn kind(args: &mut Args) -> Made<Kind> {
    Ok(Kind::named(&args.text()?).ok_or("no such kind")?)
}

fn topic(args: &mut Args) -> Made<topics::Topic> {
    Ok(topics::Topic(Secret::new(&args.text()?)))
}

/// A look at what is due, as `notify.run_queued` takes one: what of it goes through is given. Each thing it says is
/// saved by itself: one is taken, and that saved, before it is sent, which no write waits for
fn look(store: &Store, now: i64, server: bool, goes: Vec<Value>) -> Result<Value, StoreError> {
    const TRIES: i64 = 4;
    let mut goes = goes.into_iter();
    let (mut through, mut told) = (0, Vec::new());
    if !server {
        write(store, sent::drop_all)?;
        return Ok(Value::Array(vec![int(0), Value::Array(told)]));
    }
    for waiting in all(read(store, |r| sent::due(r, now))?)? {
        let message = write(store, |w| {
            if !sent::take(w, &waiting, now + 300)? {
                return Ok(None);
            }
            let late = match waiting.kind {
                Kind::Doses => now - waiting.created > 3600,
                Kind::Refills => now - waiting.created > DAY,
                _ => false,
            };
            let (user, whose) = (waiting.user, waiting.profile.ok_or(StoreError::Full)?);
            if late || !optins::wants(w, user, whose, waiting.kind)? {
                assert!(sent::drop(w, waiting.id)?);
                return Ok(None);
            }
            let named =
                waiting.kind == Kind::Refills && optins::wants(w, user, whose, Kind::RefillsNamed)?;
            let kind = if named {
                Kind::RefillsNamed
            } else {
                waiting.kind
            };
            let name = profiles::get(w, whose)?.ok_or(StoreError::Full)?.name;
            Ok(Some(Value::Array(vec![
                text(kind.as_str()),
                user_of(user),
                text(&name),
            ])))
        })?;
        let Some(message) = message else { continue };
        told.push(message);
        let went = goes.next().ok_or(StoreError::Full)? == Value::Bool(true);
        let tries = waiting.tries + 1;
        write(store, |w| {
            if went {
                sent::went(w, waiting.id, now)
            } else if tries >= TRIES {
                sent::failed(w, waiting.id, tries)
            } else {
                let wait = match tries {
                    1 => 60,
                    2 => 300,
                    _ => 1800,
                };
                sent::retry(w, waiting.id, tries, now + wait)
            }
        })
        .map(|changed| assert!(changed))?;
        through += i64::from(went);
    }
    write(store, |w| sent::prune(w, now - 7 * DAY, now - 62 * DAY))?;
    Ok(Value::Array(vec![int(through), Value::Array(told)]))
}

fn notices(store: &Store, name: &str, args: &mut Args) -> Gave {
    Ok(match name {
        "topic.get" => {
            let user = args.user()?;
            read(store, |r| match topics::get(r, user)? {
                Some(sealed) => Ok(text(open(r, &sealed)?.0.expose())),
                None => Ok(Value::Null),
            })
        }
        "topic.put" => {
            let (now, user, topic, renewed) =
                (args.int()?, args.user()?, topic(args)?, args.maybe_int()?);
            write(store, |w| {
                topics::put(w, user, &topic, now, renewed)?;
                Ok(Value::Null)
            })
        }
        "topic.renew" => {
            let (now, user, topic) = (args.int()?, args.user()?, topic(args)?);
            write(store, |w| {
                let there = topics::is_there(w, user)?;
                if there {
                    topics::put(w, user, &topic, now, Some(now))?;
                }
                Ok(Value::Bool(there))
            })
        }
        "topic.renewed" => {
            let user = args.user()?;
            read(store, |r| {
                Ok(Value::Bool(topics::renewed(r, user)?.is_some()))
            })
        }
        "topic.seen" => {
            let user = args.user()?;
            write(store, |w| topics::seen(w, user).map(Value::Bool))
        }
        "topic.count" => read(store, |r| topics::count(r).map(int)),
        "topic.all_new" => {
            let (now, new) = (args.int()?, array(args.next()?)?);
            let mut new = Args(new.into_iter());
            for user in read(store, topics::people)? {
                let topic = topic(&mut new)?;
                write(store, |w| topics::put(w, user, &topic, now, Some(now)))?;
            }
            assert!(new.0.next().is_none());
            Ok(Value::Null)
        }
        "want.on" => {
            let (now, user, profile) = (args.int()?, args.user()?, args.profile()?);
            let (kind, topic) = (kind(args)?, topic(args)?);
            write(store, |w| {
                let turned = optins::turn_on(w, user, profile, kind, now)?;
                if turned == optins::Turned::NeedsKind {
                    return Ok(text("needs"));
                }
                if !topics::is_there(w, user)? {
                    topics::put(w, user, &topic, now, None)?;
                }
                Ok(Value::Bool(turned == optins::Turned::On))
            })
        }
        "want.off" => {
            let (user, profile, kind) = (args.user()?, args.profile()?, kind(args)?);
            write(store, |w| {
                optins::turn_off(w, user, profile, kind).map(Value::Bool)
            })
        }
        "want.people" => {
            let (profile, kind) = (args.profile()?, kind(args)?);
            read(store, |r| {
                listed(optins::wanting(r, profile, kind)?, |of| {
                    Ok(Value::Array(vec![user_of(of.user), int(of.since)]))
                })
            })
        }
        "want.first" => {
            let (profile, kind) = (args.profile()?, kind(args)?);
            read(store, |r| {
                Ok(or_null(optins::first_wanting(r, profile, kind)?, user_of))
            })
        }
        "want.wants" => {
            let (user, profile, kind) = (args.user()?, args.profile()?, kind(args)?);
            read(store, |r| {
                optins::wants(r, user, profile, kind).map(Value::Bool)
            })
        }
        "want.choices" => {
            let user = args.user()?;
            read(store, |r| {
                listed(optins::choices(r, user)?, |of| {
                    let has = |kind| Value::Bool(of.has(kind));
                    Ok(object([
                        ("id", int(of.profile.0)),
                        ("name", text(&of.name)),
                        ("results", has(Kind::Results)),
                        ("doses", has(Kind::Doses)),
                        ("refills", has(Kind::Refills)),
                        ("refills_named", has(Kind::RefillsNamed)),
                    ]))
                })
            })
        }
        "want.profiles" => {
            let kind = kind(args)?;
            read(store, |r| {
                let found = optins::profiles_with(r, kind)?;
                Ok(Value::Array(
                    found.into_iter().map(|of| int(of.0)).collect(),
                ))
            })
        }
        "want.count" => read(store, |r| optins::count_people(r).map(int)),
        "want.drop_lost" => write(store, |w| optins::drop_without_access(w, None).map(many)),
        "sent.results" => {
            let (now, profile, import) = (args.int()?, args.profile()?, args.int()?);
            let besides = array(args.next()?)?;
            write(store, |w| {
                let mut made = 0;
                for of in all(optins::wanting(w, profile, Kind::Results)?)? {
                    let key = format!("results:{import}:{}", of.user.0);
                    if !besides.contains(&user_of(of.user))
                        && !sent::has_recent_results(w, of.user, profile, now - 600)?
                        && sent::make(w, &key, of.user, profile, Kind::Results, now)?
                    {
                        made += 1;
                    }
                }
                Ok(int(made))
            })
        }
        "sent.make" => {
            let (now, key, user) = (args.int()?, args.text()?, args.user()?);
            let (profile, kind) = (args.profile()?, kind(args)?);
            write(store, |w| {
                sent::make(w, &key, user, profile, kind, now).map(Value::Bool)
            })
        }
        "sent.again" => {
            let (now, key, today) = (args.int()?, args.text()?, args.int()?);
            write(store, |w| sent::again(w, &key, now, today).map(Value::Bool))
        }
        "sent.made" => {
            let (key, since) = (args.text()?, args.maybe_int()?);
            read(store, |r| sent::is_made(r, &key, since).map(Value::Bool))
        }
        "sent.look" => {
            let (now, server, goes) = (args.int()?, args.flag()?, array(args.next()?)?);
            look(store, now, server, goes)
        }
        _ => return Err(format!("no such step: {name}").into()),
    })
}

#[test]
fn notifications_are_pythons() -> Done {
    play(
        "rows_notices",
        include_str!("data/rows_notices.tsv"),
        1130,
        notices,
    )
}

/// A store with account 1 a member of profile 1, who wants every kind of it, and account 2, who wants the doses
fn told(test: &str) -> Made<(Store, Connection)> {
    let (_, store, db) = new_store(test)?;
    db.execute_batch(
        "INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 1, 'viewer'), (2, 1, 'viewer'), (1, 2, 'viewer')",
    )?;
    write(&store, |w| {
        for kind in [
            Kind::Refills,
            Kind::RefillsNamed,
            Kind::Results,
            Kind::Doses,
        ] {
            assert_eq!(optins::turn_on(w, U, A, kind, 10)?, optins::Turned::On);
        }
        optins::turn_on(w, V, A, Kind::Doses, 9)?;
        topics::put(w, U, &topics::Topic(Secret::new("a topic")), 10, None)
    })?;
    Ok((store, db))
}

#[test]
fn who_lost_access_is_told_nothing() -> Done {
    for (at, taken) in [
        "DELETE FROM memberships WHERE user_id = 1 AND profile_id = 1",
        "UPDATE users SET disabled = 1 WHERE id = 1",
        "DELETE FROM users WHERE id = 1",
        "DELETE FROM profiles WHERE id = 1",
    ]
    .into_iter()
    .enumerate()
    {
        let (store, db) = told(&format!("told_{at}"))?;
        assert!(read(&store, |r| optins::wants(r, U, A, Kind::Doses))?);
        assert_eq!(
            read(&store, |r| optins::first_wanting(r, A, Kind::Doses))?,
            Some(V)
        );
        db.execute_batch(taken)?;
        read(&store, |r| {
            for kind in Kind::ALL {
                assert!(!optins::wants(r, U, A, *kind)?, "{taken}");
                let left = all(optins::wanting(r, A, *kind)?)?;
                assert!(left.iter().all(|of| of.user != U), "{taken}");
            }
            Ok(())
        })?;
        write(&store, |w| optins::drop_without_access(w, None))?;
        assert_eq!(
            count(&db, "SELECT COUNT(*) FROM notify_optins WHERE user_id = 1")?,
            0
        );
    }
    Ok(())
}

/// Two looks at once: each finds it due, and one of them has it
#[test]
fn one_notification_is_taken_by_one_look() -> Done {
    let (store, db) = told("taken_once")?;
    let due = write(&store, |w| {
        assert!(sent::make(w, "k", U, A, Kind::Results, 100)?);
        assert!(!sent::make(w, "k", V, A, Kind::Doses, 100)?);
        assert!(sent::due(w, 99)?.is_empty());
        all(sent::due(w, 100)?)
    })?;
    assert_eq!(due.len(), 1);
    let take = || write(&store, |w| sent::take(w, &due[0], 400));
    assert_eq!((take()?, take()?), (true, false));
    assert!(read(&store, |r| sent::due(r, 399))?.is_empty());
    // the one that has it says how it went, whatever another look made of it after
    write(&store, |w| {
        assert!(sent::drop(w, 1)?);
        assert!(!sent::drop(w, 1)?);
        assert!(!sent::retry(w, 1, 1, 500)?);
        assert!(!sent::failed(w, 1, 4)?);
        assert!(sent::went(w, 1, 401)?);
        // one that was sent is not dropped
        sent::drop(w, 1)
    })?;
    assert_eq!(
        stored(&db, "notify_sent", "state", 1)?,
        Cell::Text("sent".to_owned())
    );
    Ok(())
}

/// What is over goes once it is old enough, a supply running low later than the rest, and what waits never
#[test]
fn notifications_that_are_over_go_by_their_age() -> Done {
    let (store, db) = told("pruned_notices")?;
    write(&store, |w| {
        for (key, kind, at) in [
            ("results then", Kind::Results, 99),
            ("results", Kind::Results, 100),
            ("refills then", Kind::Refills, 49),
            ("refills", Kind::Refills, 50),
            ("doses", Kind::Doses, 99),
        ] {
            sent::make(w, key, U, A, kind, at)?;
        }
        assert_eq!(sent::prune(w, 1000, 1000)?, 0);
        assert_eq!(sent::drop_all(w)?, 5);
        assert_eq!(sent::prune(w, 100, 50)?, 3);
        Ok(())
    })?;
    let left = "SELECT COUNT(*) FROM notify_sent WHERE key IN ('results', 'refills')";
    assert_eq!(count(&db, left)?, 2);
    Ok(())
}

#[test]
fn only_one_that_never_went_is_queued_again() -> Done {
    let (store, _db) = told("queued_again")?;
    write(&store, |w| {
        sent::make(w, "k", U, A, Kind::Refills, 100)?;
        assert!(!sent::again(w, "k", 200, 150)?, "it waits");
        sent::failed(w, 1, 4)?;
        assert!(!sent::again(w, "k", 200, 100)?, "it failed today");
        assert!(sent::again(w, "k", 200, 101)?);
        sent::drop(w, 1)?;
        assert!(sent::again(w, "k", 300, 0)?, "a dropped one at once");
        sent::went(w, 1, 300)?;
        assert!(!sent::again(w, "k", 999, 999)?, "it was sent");
        assert!(!sent::again(w, "another", 999, 999)?);
        Ok(())
    })?;
    Ok(())
}

/// What holds new records back: the person's own, of that profile and kind, since then, and not one that never went
#[test]
fn new_records_are_told_of_once_in_a_while() -> Done {
    let (store, db) = told("recent_results")?;
    let recent =
        |w: &Write<'_>, user, profile, since| sent::has_recent_results(w, user, profile, since);
    write(&store, |w| {
        sent::make(w, "doses", U, A, Kind::Doses, 100)?;
        assert!(!recent(w, U, A, 0)?);
        sent::make(w, "results", U, A, Kind::Results, 100)?;
        assert!(recent(w, U, A, 99)? && !recent(w, U, A, 100)?);
        assert!(!recent(w, V, A, 0)? && !recent(w, U, B, 0)?);
        sent::went(w, 2, 101)?;
        assert!(recent(w, U, A, 99)?);
        sent::make(w, "more", U, B, Kind::Results, 100)?;
        sent::failed(w, 3, 4)?;
        assert!(!recent(w, U, B, 0)?);
        Ok(())
    })?;
    // only a whole number says when one was made
    for value in [
        Cell::Text("soon".to_owned()),
        Cell::Real(1000.5),
        Cell::Blob(vec![1]),
    ] {
        set(&db, "notify_sent", "created", 2, value.clone())?;
        assert!(
            !read(&store, |r| sent::has_recent_results(r, U, A, 0))?,
            "{value:?}"
        );
    }
    Ok(())
}

/// A state that is none of the four is said at each look, beside the fifty, until the row is dropped
#[test]
fn a_notification_of_an_unknown_state_is_said() -> Done {
    let (store, db) = told("unknown_state")?;
    write(&store, |w| {
        for n in 1..=55 {
            sent::make(w, &format!("k{n}"), U, A, Kind::Results, 100)?;
        }
        Ok(())
    })?;
    let states = [
        Cell::Text("queud".to_owned()),
        Cell::Text("QUEUED".to_owned()),
        Cell::Blob(b"queued".to_vec()),
        Cell::Integer(1),
        Cell::Text(String::new()),
    ];
    for (id, value) in (1..).zip(states.clone()) {
        set(&db, "notify_sent", "state", id, value)?;
    }
    // its time doesn't matter
    db.execute("UPDATE notify_sent SET next_at = 999 WHERE id = 1", [])?;
    let found = outline(read(&store, |r| sent::due(r, 100))?, |w| w.id);
    let bad: Vec<_> = (1..=5).map(|id| (id, Some("state"))).collect();
    assert_eq!(found[..5], bad);
    assert_eq!(
        found[5..],
        (6..=55).map(|id| (id, None)).collect::<Vec<_>>()
    );
    write(&store, |w| {
        assert!(!sent::again(w, "k1", 200, 150)?);
        assert!(sent::is_made(w, "k1", None)?);
        for (id, _) in (1..).zip(&states) {
            assert!(sent::drop(w, id)?);
            assert!(!sent::drop(w, id)?);
        }
        Ok(())
    })?;
    assert_eq!(read(&store, |r| sent::due(r, 100))?.len(), 50);
    Ok(())
}

/// What is sent is taken for longer than it is due, and a detail is no notification of its own
#[test]
fn a_notification_is_taken_and_made_as_one() -> Done {
    let (store, _db) = told("taken_for_a_while")?;
    let due = write(&store, |w| {
        sent::make(w, "k", U, A, Kind::Results, 100)?;
        all(sent::due(w, 100)?)
    })?;
    for until in [100, 99, i64::MIN] {
        let refused = write(&store, |w| sent::take(w, &due[0], until));
        assert!(matches!(refused, Err(StoreError::Constraint)), "{until}");
    }
    assert!(write(&store, |w| sent::take(w, &due[0], 101))?);
    let refused = write(&store, |w| {
        sent::make(w, "named", U, A, Kind::RefillsNamed, 100)
    });
    assert!(matches!(refused, Err(StoreError::Constraint)));
    Ok(())
}

#[test]
fn a_notification_that_cannot_be_read_is_said() -> Done {
    let (store, db) = told("unread_notices")?;
    write(&store, |w| {
        for n in 1..=60 {
            sent::make(w, &format!("k{n}"), U, A, Kind::Results, 100)?;
        }
        Ok(())
    })?;
    let blob = || Cell::Blob(vec![1]);
    for (id, name, value) in [
        (1, "key", blob()),
        (2, "kind", Cell::Text("made up".to_owned())),
        (3, "tries", blob()),
        // a time that can't be read is no later one
        (4, "next_at", blob()),
        (5, "created", blob()),
    ] {
        set(&db, "notify_sent", name, id, value)?;
    }
    let found = outline(read(&store, |r| sent::due(r, 100))?, |w| w.id);
    let bad = [
        (1, Some("key")),
        (2, Some("kind")),
        (3, Some("tries")),
        (4, Some("next_at")),
        (5, Some("created")),
    ];
    assert_eq!(found[..5], bad);
    // and they take no other's place among the 50
    assert_eq!(
        found[5..],
        (6..=55).map(|id| (id, None)).collect::<Vec<_>>()
    );
    write(&store, |w| {
        for (id, _) in bad {
            assert!(sent::drop(w, id)?);
        }
        Ok(())
    })?;
    assert_eq!(read(&store, |r| sent::due(r, 100))?.len(), 50);

    // what was asked for
    db.execute(
        "UPDATE notify_optins SET created = x'01' WHERE user_id = 1 AND kind = 'doses'",
        [],
    )?;
    let found = outline(
        read(&store, |r| optins::wanting(r, A, Kind::Doses))?,
        |of| of.user.0,
    );
    assert_eq!(found, [(1, Some("created")), (2, None)]);
    let choices = || -> Made<_> {
        Ok(outline(read(&store, |r| optins::choices(r, U))?, |of| {
            of.profile.0
        }))
    };
    assert_eq!(choices()?, [(1, None), (2, None)]);
    db.execute(
        "UPDATE notify_optins SET kind = x'01' WHERE user_id = 1 AND kind = 'results'",
        [],
    )?;
    assert_eq!(choices()?, [(1, Some("kind")), (2, None)]);
    db.execute("DELETE FROM notify_optins WHERE kind = x'01'", [])?;
    db.pragma_update(None, "foreign_keys", false)?;
    db.execute(
        "UPDATE notify_optins SET profile_id = 'x' WHERE user_id = 1 AND kind = 'refills'",
        [],
    )?;
    assert_eq!(choices()?, [(1, None), (2, None), (0, Some("profile_id"))]);
    set(&db, "profiles", "name", 2, blob())?;
    assert!(choices()?.contains(&(2, Some("name"))));

    // a topic
    db.execute("UPDATE notify_topics SET renewed = 'x'", [])?;
    assert_eq!(
        column(read(&store, |r| topics::renewed(r, U))),
        Some("renewed")
    );
    for (value, why) in spoilt() {
        set(&db, "notify_topics", "topic", 1, value)?;
        read(&store, |r| {
            let topic = topics::get(r, U)?.ok_or(StoreError::Full)?;
            assert!(topics::is_there(r, U)?);
            assert!(r.open(&topic).is_err_and(|error| why(&error)));
            assert_eq!(format!("{topic:?}"), "Sealed");
            Ok(())
        })?;
    }
    assert!(read(&store, |r| topics::get(r, V))?.is_none());
    Ok(())
}

/// Every topic that 0.4.2 left in the recorded database is read, and one is sealed as the text it sealed
#[test]
fn the_recorded_topics_are_read() -> Done {
    let (store, db) = recorded_store("server_notices")?;
    let people = read(&store, topics::people)?;
    assert!(!people.is_empty());
    assert_eq!(
        many(people.len()),
        int(count(&db, "SELECT COUNT(*) FROM notify_topics")?)
    );
    for user in people {
        let topic = read(&store, |r| {
            all(optins::choices(r, user)?)?;
            open(r, &topics::get(r, user)?.ok_or(StoreError::Full)?)
        })?;
        assert!(topic.0.expose().starts_with("sanguity-"));
        write(&store, |w| topics::put(w, user, &topic, 1, None))?;
        assert_eq!(
            opened(&db, "notify_topics", "topic", user.0)?,
            topic.0.expose()
        );
    }
    read(&store, |r| all(sent::due(r, i64::MAX)?))?;
    Ok(())
}

// ---------------------------------------------------------------- runs of backups and off-site copies

fn json_of(of: Option<&str>) -> Result<Value, StoreError> {
    of.map_or(Ok(Value::Null), |of| {
        parsed(of).map_err(|_| StoreError::Full)
    })
}

fn flag(of: Option<bool>) -> Value {
    or_null(of, Value::Bool)
}

fn run<K: runs::Kind>(of: &Run<K>, kind: fn(K) -> &'static str) -> Result<Value, StoreError> {
    Ok(object([
        ("id", int(of.id.number)),
        ("kind", text(kind(of.kind))),
        ("origin", text(of.origin.as_str())),
        ("state", text(of.state.as_str())),
        ("file", or_null(of.file.as_deref(), text)),
        ("size", or_null(of.size, int)),
        ("stage", or_null(of.stage.as_deref(), text)),
        ("done", or_null(of.done, int)),
        ("total", or_null(of.total, int)),
        ("ok", flag(of.ok)),
        ("message", or_null(of.message.as_deref(), text)),
        ("result", json_of(of.result.as_deref())?),
        ("created_by", or_null(of.by, user_of)),
        ("created_name", text(&of.by_name)),
        ("created", int(of.created)),
        ("started", or_null(of.started, int)),
        ("finished", or_null(of.finished, int)),
    ]))
}

fn backup(of: &Run<BackupKind>) -> Result<Value, StoreError> {
    run(of, BackupKind::as_str)
}

fn offsite(of: &Run<OffsiteKind>) -> Result<Value, StoreError> {
    run(of, OffsiteKind::as_str)
}

type Held<K> = Option<Result<Run<K>, Unsound>>;

fn sound<K>(of: Held<K>) -> Result<Option<Run<K>>, StoreError> {
    of.transpose().map_err(|unsound| unsound.error)
}

fn asked<K: runs::Kind>(store: &Store, args: &mut Args, named: fn(&str) -> Option<K>) -> Gave {
    let (now, kind, origin) = (args.int()?, args.text()?, args.text()?);
    let (file, by, by_name) = (args.maybe_text()?, args.maybe_int()?, args.text()?);
    let ask = Ask {
        kind: named(&kind).ok_or("no such kind")?,
        origin: Origin::named(&origin).ok_or("no such origin")?,
        file: file.as_deref(),
        by: by.map(UserId),
        by_name: &by_name,
    };
    Ok(write(store, |w| {
        Ok(runs::ask(w, &ask, now)?.map_or(text("busy"), |id| int(id.number)))
    }))
}

fn queued<K: runs::Kind>(store: &Store) -> Result<Value, StoreError> {
    let found = read(store, runs::queued::<K>)?;
    Ok(Value::Array(
        found.into_iter().map(|id| int(id.number)).collect(),
    ))
}

fn sizes(args: &mut Args) -> Made<Object> {
    match args.next()? {
        Value::Object(sizes) => Ok(sizes),
        _ => Err("no sizes".into()),
    }
}

fn size_of(sizes: &Object, name: &str) -> Option<i64> {
    match sizes.get(name)? {
        Value::Int(Int::Small(size)) => Some(*size),
        _ => None,
    }
}

/// A backup or a check as `backup_jobs.run` runs it, each thing it says saved by itself. False: it wasn't there to take
fn run_backup(store: &Store, args: &mut Args) -> Made<bool> {
    let (now, id, script, last) = (args.int()?, args.int()?, sizes(args)?, args.next()?);
    let id = RunId::<BackupKind>::new(id);
    let claimed = write(store, |w| runs::claim(w, id, now, "unread"))?;
    let Some(taken) = sound(claimed)? else {
        return Ok(false);
    };
    assert!(taken.state == State::Running && taken.started == Some(now));
    let Value::Str(how) = script.get("how").ok_or("no how")? else {
        return Err("no how".into());
    };
    let (message, result) = match last {
        Value::Array(said) => {
            let mut said = Args(said.into_iter());
            (said.maybe_text()?, said.maybe_text()?)
        }
        _ => (None, None),
    };
    let fails = |message: &str| write(store, |w| runs::fail::<BackupKind>(w, id, message, now));
    let at = Some((size_of(&script, "done").ok_or("no done")?, 9));
    let (stage, mut end) = match taken.kind {
        BackupKind::Backup => {
            let Some(Value::Str(file)) = script.get("file") else {
                return Err("no file".into());
            };
            write(store, |w| {
                runs::name_file::<BackupKind>(w, id, file, Some("archiving"))
            })?;
            if how == "crash" {
                return Ok(true);
            }
            let size = size_of(&script, "size");
            (
                "archiving",
                End {
                    size,
                    ..End::default()
                },
            )
        }
        BackupKind::Check if how == "gone" => {
            return Ok(fails(&message.ok_or("no message")?)?);
        }
        BackupKind::Check => {
            let ok = Some(how == "good");
            (
                "checking",
                End {
                    ok,
                    ..End::default()
                },
            )
        }
    };
    write(store, |w| runs::step::<BackupKind>(w, id, stage, at))?;
    if how.starts_with("crash") {
        return Ok(true);
    }
    if how == "wrong" || (how == "fail" && taken.kind == BackupKind::Backup) {
        return Ok(fails(&message.ok_or("no message")?)?);
    }
    (end.message, end.result) = (message.as_deref(), result.as_deref());
    Ok(write(store, |w| {
        runs::finish::<BackupKind>(w, id, &end, now)
    })?)
}

/// An off-site run as `offsite_jobs.run` runs it: what it does is the step's
fn run_offsite(store: &Store, args: &mut Args) -> Made<bool> {
    let (now, id, events) = (args.int()?, args.int()?, array(args.next()?)?);
    let id = RunId::<OffsiteKind>::new(id);
    if write(store, |w| runs::claim(w, id, now, "unread"))?.is_none() {
        return Ok(false);
    }
    for event in events {
        let mut of = Args(array(event)?.into_iter());
        let did = of.text()?;
        let (first, second, third) = (of.0.next(), of.0.next(), of.0.next());
        let word = match &first {
            Some(Value::Str(word)) => Some(word.as_str()),
            _ => None,
        };
        write(store, |w| match did.as_str() {
            "stage" => runs::step::<OffsiteKind>(w, id, word.unwrap_or(""), None),
            "say" => {
                let Some(Value::Int(Int::Small(done))) = second else {
                    return Err(StoreError::Full);
                };
                runs::step::<OffsiteKind>(w, id, word.unwrap_or(""), Some((done, 9)))
            }
            "file" => runs::name_file::<OffsiteKind>(w, id, word.unwrap_or(""), None),
            "note" => runs::note(w, id, word),
            "done" => {
                let end = End {
                    size: None,
                    ok: second.and_then(|ok| match ok {
                        Value::Bool(ok) => Some(ok),
                        _ => None,
                    }),
                    message: word,
                    result: match &third {
                        Some(Value::Str(result)) => Some(result),
                        _ => None,
                    },
                };
                runs::finish::<OffsiteKind>(w, id, &end, now)
            }
            "fail" => runs::fail::<OffsiteKind>(w, id, word.unwrap_or(""), now),
            "frozen" => runs::requeue(w, id),
            // the server stops here
            _ => Ok(true),
        })
        .map(|changed| assert!(changed, "{did}"))?;
    }
    Ok(true)
}

/// What `_warnings`, `_check_at`, `_half_sent` and `_retired` read of the runs
fn warned(r: &Read<'_>, unsaid: &[&str]) -> Result<Value, StoreError> {
    let list = Value::Array;
    let result = |of: &Run<OffsiteKind>| or_null(of.result.as_deref(), text);
    let off = unsaid.first().copied().unwrap_or("");
    let last = all(runs::ended(r, &[OffsiteKind::Upload], &[off])?)?;
    let last = last.first().map(|of| {
        list(vec![
            text(of.state.as_str()),
            or_null(of.message.as_deref(), text),
        ])
    });
    let ended = listed(
        runs::ended(r, &[OffsiteKind::List, OffsiteKind::Upload], unsaid)?,
        |of| {
            Ok(list(vec![
                text(of.kind.as_str()),
                text(of.state.as_str()),
                or_null(of.message.as_deref(), text),
                result(&of),
            ]))
        },
    )?;
    let number = |ok: Option<bool>| or_null(ok, |ok| int(ok.into()));
    let check = sound(runs::last_done(r, OffsiteKind::Check, None)?)?
        .map(|of| list(vec![or_null(of.file.as_deref(), text), number(of.ok)]));
    let tried = sound(runs::last_ended(r, OffsiteKind::Check, None)?)?.map(|of| {
        list(vec![
            text(of.state.as_str()),
            number(of.ok),
            int(of.created),
            or_null(of.finished, int),
        ])
    });
    let results = listed(runs::results(r)?, |of| Ok(list(vec![result(&of)])))?;
    let sent = listed(runs::noting(r, Note::Sent)?, |of| {
        Ok(list(vec![result(&of)]))
    })?;
    let retired = listed(runs::noting(r, Note::Retired)?, |of| {
        Ok(list(vec![
            result(&of),
            or_null(of.started, int),
            int(of.created),
        ]))
    })?;
    let null = || Value::Null;
    Ok(list(vec![
        last.unwrap_or_else(null),
        ended,
        check.unwrap_or_else(null),
        tried.unwrap_or_else(null),
        results,
        sent,
        retired,
    ]))
}

fn running(store: &Store, name: &str, args: &mut Args) -> Gave {
    Ok(match name {
        "b.ask" => return asked(store, args, BackupKind::named),
        "o.ask" => return asked(store, args, OffsiteKind::named),
        "b.run" => Ok(Value::Bool(run_backup(store, args)?)),
        "o.run" => Ok(Value::Bool(run_offsite(store, args)?)),
        "b.queued" => queued::<BackupKind>(store),
        "o.queued" => queued::<OffsiteKind>(store),
        "b.get" => {
            let id = RunId::new(args.int()?);
            read(store, |r| {
                runs::get(r, id)?.as_ref().map_or(Ok(Value::Null), backup)
            })
        }
        "o.get" => {
            let id = RunId::new(args.int()?);
            read(store, |r| {
                runs::get(r, id)?.as_ref().map_or(Ok(Value::Null), offsite)
            })
        }
        "b.status" => {
            let (sizes, newest) = (sizes(args)?, args.maybe_text()?);
            read(store, |r| {
                let mut checked = Object::new();
                for name in sizes.keys() {
                    checked.insert(name.clone(), Value::Null);
                }
                for check in all(runs::checks(r)?)? {
                    let file = check.file.unwrap_or_default();
                    if checked.contains_key(&file) {
                        let (ok, at) = (flag(check.ok), or_null(check.finished, int));
                        checked.insert(file, object([("ok", ok), ("at", at)]));
                    }
                }
                let lacks = match &newest {
                    Some(name) => sound(runs::last_done(r, BackupKind::Backup, Some(name))?)?,
                    None => None,
                };
                let busy = sound(runs::busy(r)?)?;
                assert_eq!(busy.is_some(), runs::is_busy::<BackupKind>(r)?);
                Ok(object([
                    ("runs", listed(runs::newest(r, 10)?, |of| backup(&of))?),
                    ("running", busy.as_ref().map_or(Ok(Value::Null), backup)?),
                    (
                        "lacks",
                        or_null(lacks.and_then(|of| of.message), Value::Str),
                    ),
                    ("checked", Value::Object(checked)),
                ]))
            })
        }
        "b.failing" => read(store, |r| {
            let last = sound(runs::last_ended(r, BackupKind::Backup, None)?)?;
            let failed = last.filter(|of| of.state == State::Failed);
            Ok(or_null(failed, |of| int(of.id.number)))
        }),
        "b.left" => {
            let (now, sizes) = (args.int()?, sizes(args)?);
            write(store, |w| {
                let left = runs::mark_left_backups(w, now, |name| size_of(&sizes, name))?;
                assert!(left.unread.is_empty());
                Ok(many(left.failed))
            })
        }
        "b.drop_update" => {
            let (now, message) = (args.int()?, args.text()?);
            write(store, |w| {
                runs::fail_queued::<BackupKind>(w, Some(Origin::Update), &message, now)?;
                Ok(Value::Null)
            })
        }
        "o.status" => read(store, |r| {
            let busy = sound(runs::busy(r)?)?;
            Ok(Value::Array(vec![
                busy.as_ref().map_or(Ok(Value::Null), offsite)?,
                listed(runs::newest(r, 10)?, |of| offsite(&of))?,
            ]))
        }),
        "o.warned" => {
            let said = [args.text()?, args.text()?, args.text()?];
            assert_eq!(said[1], runs::OFFSITE_INTERRUPTED);
            read(store, |r| warned(r, &said.each_ref().map(String::as_str)))
        }
        "o.retry_at" => {
            let (now, off, ahead) = (args.int()?, args.text()?, args.int()?);
            let waits = array(args.next()?)?;
            read(store, |r| {
                let (mut failed, mut last) = (0_usize, None);
                for of in all(runs::ended(r, &[OffsiteKind::Upload], &[])?)? {
                    if of.state == State::Done || of.created > now + ahead {
                        break;
                    }
                    if of.origin == Origin::Schedule && of.message.as_deref() != Some(&off) {
                        failed += 1;
                        last = last.or(of.finished).or(Some(of.created));
                    }
                }
                let Some(last) = last else {
                    return Ok(int(0));
                };
                let wait = waits.get(failed.min(waits.len()) - 1);
                let Some(Value::Int(Int::Small(wait))) = wait else {
                    return Err(StoreError::Full);
                };
                Ok(int(last + wait))
            })
        }
        "o.list_due" => {
            let since = args.int()?;
            read(store, |r| {
                Ok(Value::Bool(!runs::asked_since(
                    r,
                    OffsiteKind::List,
                    since,
                )?))
            })
        }
        "o.failing_before" => {
            let id = RunId::new(args.int()?);
            read(store, |r| {
                let last = sound(runs::last_ended(r, OffsiteKind::Upload, Some(id))?)?;
                Ok(Value::Bool(
                    last.is_some_and(|of| of.state == State::Failed),
                ))
            })
        }
        "o.left" => {
            let now = args.int()?;
            write(store, |w| runs::mark_left_offsite(w, now).map(many))
        }
        "o.off" => {
            let (now, message) = (args.int()?, args.text()?);
            write(store, |w| {
                runs::fail_queued::<OffsiteKind>(w, None, &message, now).map(many)
            })
        }
        _ => return Err(format!("no such step: {name}").into()),
    })
}

#[test]
fn runs_are_pythons() -> Done {
    let mut table = String::new();
    GzDecoder::new(&include_bytes!("data/rows_runs.tsv.gz")[..]).read_to_string(&mut table)?;
    play("rows_runs", &table, 2251, running)
}

fn ask_of<K>(kind: K) -> Ask<'static, K> {
    Ask {
        kind,
        origin: Origin::Manual,
        file: None,
        by: Some(U),
        by_name: "u",
    }
}

/// Two at once, over and over: the store's own two threads, then the store and another program's connection with
/// 0.4.2's statements. A run is asked for by one of them, taken by one and ended by one
#[test]
fn one_run_is_claimed_by_one() -> Done {
    /// How many of the two did it
    fn both(
        one: impl FnOnce() -> Made<bool> + Send,
        two: impl FnOnce() -> Made<bool> + Send,
    ) -> Made<usize> {
        let barrier = Barrier::new(2);
        let went = |act: &mut dyn FnMut() -> Made<bool>| {
            barrier.wait();
            act().map_err(|error| error.to_string())
        };
        let (mut one, mut two) = (Some(one), Some(two));
        let (one, two) = thread::scope(|scope| {
            let one = scope.spawn(|| went(&mut || one.take().ok_or("once")?()));
            let two = scope.spawn(|| went(&mut || two.take().ok_or("once")?()));
            (one.join(), two.join())
        });
        let (one, two) = (one.map_err(|_| "a panic")??, two.map_err(|_| "a panic")??);
        Ok(usize::from(one) + usize::from(two))
    }

    fn once<K: runs::Kind + Sync>(test: &str, table: &str, kind: K) -> Done {
        let (_, store, mut db) = new_store(test)?;
        let ask = |at| Ok(write(&store, |w| runs::ask(w, &ask_of(kind), at))?.is_some());
        let run = RunId::<K>::new;
        let claim = |id| Ok(write(&store, |w| runs::claim(w, run(id), id, "unread"))?.is_some());
        let fail = |id| Ok(write(&store, |w| runs::fail(w, run(id), "no", id))?);
        for id in 1..=40 {
            // (`submit`, and `run`'s first statement)
            let theirs_asks = |db: &mut Connection| -> Made<bool> {
                let all = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
                let busy = count(
                    &all,
                    &format!("SELECT COUNT(*) FROM {table} WHERE state IN ('queued', 'running')"),
                )?;
                if busy == 0 {
                    all.execute(
                        &format!("INSERT INTO {table}(kind, origin, state, created_name, created) VALUES('check', 'manual', 'queued', 'u', 1)"),
                        [],
                    )?;
                    all.commit()?;
                }
                Ok(busy == 0)
            };
            let theirs_claims = |db: &mut Connection| -> Made<bool> {
                let sql = format!(
                    "UPDATE {table} SET state='running', started=? WHERE id=? AND state='queued'"
                );
                Ok(db.execute(&sql, [id, id])? == 1)
            };
            let db = &mut db;
            if id % 2 == 0 {
                assert_eq!(both(|| ask(id), || ask(id))?, 1);
                assert_eq!(both(|| claim(id), || claim(id))?, 1);
            } else {
                assert_eq!(both(|| ask(id), || theirs_asks(db))?, 1);
                assert_eq!(both(|| claim(id), || theirs_claims(db))?, 1);
            }
            // one under way keeps others from being asked for
            assert!(!ask(id)?);
            assert_eq!(both(|| fail(id), || fail(id))?, 1);
        }
        Ok(())
    }
    once("claimed_backup", "backup_runs", BackupKind::Backup)?;
    once("claimed_offsite", "offsite_runs", OffsiteKind::Upload)
}

#[test]
fn so_many_runs_are_kept() -> Done {
    let (_, store, db) = new_store("kept_runs")?;
    for id in 1..=runs::KEPT + 2 {
        write(&store, |w| {
            let (backup, sent) = (RunId::new(id), RunId::new(id));
            assert_eq!(runs::ask(w, &ask_of(BackupKind::Check), id)?, Some(backup));
            assert_eq!(runs::ask(w, &ask_of(OffsiteKind::List), id)?, Some(sent));
            runs::mark_left_backups(w, id, |_| None)?;
            runs::mark_left_offsite(w, id)
        })?;
        for table in ["backup_runs", "offsite_runs"] {
            let sql = format!("SELECT COUNT(*) FROM {table} WHERE id > {id} - 100");
            assert_eq!(count(&db, &sql)?, id.min(runs::KEPT));
            assert_eq!(
                count(&db, &format!("SELECT COUNT(*) FROM {table}"))?,
                id.min(runs::KEPT)
            );
        }
    }
    // the update's runs are backups alone
    let ask = Ask {
        origin: Origin::Update,
        ..ask_of(OffsiteKind::Upload)
    };
    let refused = write(&store, |w| runs::ask(w, &ask, 1));
    assert!(matches!(refused, Err(StoreError::Constraint)));
    Ok(())
}

/// A run's number, state, size, stage, end and message
type Marked = (
    i64,
    String,
    Option<i64>,
    Option<String>,
    Option<i64>,
    Option<String>,
);

/// What a stop left waiting or under way is failed, in 0.4.2's words, but a backup whose file is whole
#[test]
fn what_a_stop_left_is_marked() -> Done {
    let python = |file: &str, sentence: &str| -> Made<bool> {
        let source = std::fs::read_to_string(manifest().join("../../server").join(file))?;
        Ok(source.contains(&format!("INTERRUPTED = \"{sentence}\"")))
    };
    assert!(python("backup_jobs.py", runs::BACKUP_INTERRUPTED)?);
    assert!(python("offsite_jobs.py", runs::OFFSITE_INTERRUPTED)?);

    let (_, store, db) = new_store("left_runs")?;
    let rows = [
        "1, 'backup', 'manual', 'done', NULL, NULL, 5",
        "2, 'backup', 'manual', 'running', 'archiving', 'whole', NULL",
        "3, 'backup', 'schedule', 'running', 'archiving', 'whole', 7",
        "4, 'backup', 'update', 'running', 'archiving', 'not there', NULL",
        "5, 'backup', 'manual', 'queued', NULL, NULL, NULL",
        // a check's file is there and says nothing of the check
        "6, 'check', 'manual', 'running', 'checking', 'whole', NULL",
        "7, 'backup', 'manual', 'running', 'archiving', x'01', NULL",
        "8, 'check', 'manual', 'failed', 'checking', 'whole', 6",
    ];
    for row in rows {
        db.execute(
            &format!("INSERT INTO backup_runs(id, kind, origin, state, stage, file, finished, created_name, created) VALUES({row}, 'u', 1)"),
            [],
        )?;
    }
    db.execute_batch(
        "INSERT INTO offsite_runs(id, kind, origin, state, stage, file, result, created_name, created) VALUES
             (1, 'upload', 'manual', 'running', 'sending', 'whole', '{}', 'u', 1), (2, 'list', 'manual', 'done', NULL, NULL, NULL, 'u', 1),
             (3, 'list', 'manual', 'queued', NULL, NULL, NULL, 'u', 1)",
    )?;
    let mut asked = Vec::new();
    let left = write(&store, |w| {
        runs::mark_left_backups(w, 99, |file| {
            asked.push(file.to_owned());
            (file == "whole").then_some(1234)
        })
    })?;
    assert_eq!(asked, ["whole", "whole", "not there"]);
    assert_eq!((left.finished, left.failed), (2, 4));
    let bad = StoreError::Body {
        table: "backup_runs",
        column: "file",
    };
    assert_eq!(left.unread, [Unsound { id: 7, error: bad }]);
    assert_eq!(write(&store, |w| runs::mark_left_offsite(w, 98))?, 2);

    let all_of = |table: &str, size: &str| -> Made<Vec<Marked>> {
        let mut statement = db.prepare(&format!(
            "SELECT id, state, {size}, stage, finished, message FROM {table} ORDER BY id"
        ))?;
        let found = statement.query_map([], |row| {
            Ok((
                row.get(0)?,
                row.get(1)?,
                row.get(2)?,
                row.get(3)?,
                row.get(4)?,
                row.get(5)?,
            ))
        })?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    let failed = |id, at, said: &str| {
        (
            id,
            "failed".to_owned(),
            None,
            None,
            Some(at),
            Some(said.to_owned()),
        )
    };
    let done = |id, size, at| (id, "done".to_owned(), size, None, at, None);
    let said = runs::BACKUP_INTERRUPTED;
    assert_eq!(
        all_of("backup_runs", "size")?,
        [
            done(1, None, Some(5)),
            done(2, Some(1234), Some(99)),
            done(3, Some(1234), Some(7)),
            failed(4, 99, said),
            failed(5, 99, said),
            failed(6, 99, said),
            failed(7, 99, said),
            (
                8,
                "failed".to_owned(),
                None,
                Some("checking".to_owned()),
                Some(6),
                None
            ),
        ]
    );
    let said = runs::OFFSITE_INTERRUPTED;
    assert_eq!(
        all_of("offsite_runs", "NULL")?,
        [
            failed(1, 98, said),
            done(2, None, None),
            failed(3, 98, said)
        ]
    );
    // and nothing is left
    assert!(
        !read(&store, runs::is_busy::<BackupKind>)? && !read(&store, runs::is_busy::<OffsiteKind>)?
    );
    let left = write(&store, |w| runs::mark_left_backups(w, 100, |_| Some(1)))?;
    assert_eq!((left.finished, left.failed, left.unread.len()), (0, 0, 0));
    Ok(())
}

#[test]
fn a_run_is_found_by_what_it_notes_and_when_it_was_asked_for() -> Done {
    let (_, store, db) = new_store("noted_runs")?;
    write(&store, |w| {
        for (at, result) in [
            (1, "{\"target\": \"sent\"}"),
            (2, "{\"sent\": {}, \"target\": 1}"),
            (3, "{\"retired\": []}"),
        ] {
            runs::ask(w, &ask_of(OffsiteKind::List), at)?;
            runs::note(w, RunId::new(at), Some(result))?;
            runs::mark_left_offsite(w, at)?;
        }
        let found =
            |note| Ok::<_, StoreError>(outline(runs::noting(w, note)?, |run| run.id.number));
        // naming its file leaves the stage it is at
        let third = RunId::<OffsiteKind>::new(3);
        runs::step(w, third, "sealing", None)?;
        runs::name_file(w, third, "a backup", None)?;
        let named = runs::get(w, third)?.ok_or(StoreError::Full)?;
        assert_eq!(named.stage.as_deref(), Some("sealing"));
        assert_eq!(named.file.as_deref(), Some("a backup"));
        // the word as a key's name, or a whole text: who reads it looks where it is
        assert_eq!(found(Note::Sent)?, [(1, None), (2, None)]);
        assert_eq!(found(Note::Retired)?, [(3, None)]);
        assert!(runs::asked_since(w, OffsiteKind::List, 2)?);
        assert!(!runs::asked_since(w, OffsiteKind::List, 3)?);
        assert!(!runs::asked_since(w, OffsiteKind::Upload, 0)?);
        Ok(())
    })?;
    // only a whole number says when one was asked for
    for value in [
        Cell::Text("soon".to_owned()),
        Cell::Real(1000.5),
        Cell::Blob(vec![1]),
    ] {
        db.execute("UPDATE offsite_runs SET created = ?1", [&value])?;
        let asked = read(&store, |r| runs::asked_since(r, OffsiteKind::List, 0))?;
        assert!(!asked, "{value:?}");
    }
    Ok(())
}

#[test]
fn a_run_that_cannot_be_read_is_said() -> Done {
    let (_, store, db) = new_store("unread_runs")?;
    write(&store, |w| {
        for at in 1..=3 {
            runs::ask(w, &ask_of(OffsiteKind::Upload), at)?;
            let id = RunId::<OffsiteKind>::new(at);
            runs::claim(w, id, at, "unread")?;
            let end = End {
                result: Some("{\"sent\": 1}"),
                ..End::default()
            };
            runs::finish(w, id, &end, at)?;
        }
        Ok(())
    })?;
    for name in [
        "file",
        "stage",
        "done",
        "total",
        "ok",
        "message",
        "result",
        "created_name",
        "created",
        "started",
        "finished",
    ] {
        let was = stored(&db, "offsite_runs", name, 2)?;
        set(&db, "offsite_runs", name, 2, Cell::Blob(vec![1]))?;
        let listed = |found| outline::<Run<OffsiteKind>>(found, |run| run.id.number);
        read(&store, |r| {
            let bad = (2, Some(name));
            assert_eq!(listed(runs::newest(r, 10)?), [(3, None), bad, (1, None)]);
            assert_eq!(
                listed(runs::ended(r, &[OffsiteKind::Upload], &["x"])?),
                [(3, None), bad, (1, None)]
            );
            assert_eq!(listed(runs::results(r)?), [(3, None), bad, (1, None)]);
            assert_eq!(listed(runs::newest(r, 1)?), [(3, None)]);
            let last = runs::last_ended(r, OffsiteKind::Upload, Some(RunId::new(3)))?;
            assert_eq!(listed(last.into_iter().collect()), [bad]);
            let second = RunId::<OffsiteKind>::new(2);
            assert_eq!(column(runs::get(r, second)), Some(name));
            Ok(())
        })?;
        set(&db, "offsite_runs", name, 2, was)?;
    }
    // one that waits is still the only one, and who takes one that can't be read has failed it
    write(&store, |w| runs::ask(w, &ask_of(OffsiteKind::Check), 4))?;
    set(&db, "offsite_runs", "created", 4, Cell::Blob(vec![1]))?;
    assert!(read(&store, runs::is_busy::<OffsiteKind>)?);
    assert!(
        read(&store, runs::busy::<OffsiteKind>)?
            .is_some_and(|run| run.is_err_and(|unsound| unsound.id == 4))
    );
    assert_eq!(
        write(&store, |w| runs::ask(w, &ask_of(OffsiteKind::Check), 5))?,
        None
    );
    let fourth = RunId::<OffsiteKind>::new(4);
    let taken = write(&store, |w| runs::claim(w, fourth, 5, "could not be read"))?;
    assert!(taken.is_some_and(|run| run.is_err_and(|unsound| unsound.id == 4)));
    assert!(!read(&store, runs::is_busy::<OffsiteKind>)?);
    assert_eq!(
        stored(&db, "offsite_runs", "message", 4)?,
        Cell::Text("could not be read".to_owned())
    );
    assert_eq!(
        stored(&db, "offsite_runs", "finished", 4)?,
        Cell::Integer(5)
    );
    assert!(!write(&store, |w| runs::fail(w, fourth, "again", 6))?);
    let shown = read(&store, |r| {
        let third = RunId::<OffsiteKind>::new(3);
        Ok(format!("{:?}", runs::get(r, third)?))
    })?;
    assert_eq!(shown, "Some(Run)");
    Ok(())
}

/// Every run that 0.4.2 left in the recorded database is read
#[test]
fn the_recorded_runs_are_read() -> Done {
    let (store, db) = recorded_store("server_runs")?;
    let (backups, sent) = read(&store, |r| {
        let backups = all(runs::newest::<BackupKind>(r, 1000)?)?.len();
        Ok((backups, all(runs::newest::<OffsiteKind>(r, 1000)?)?.len()))
    })?;
    assert!(backups > 0 && many(backups) == int(count(&db, "SELECT COUNT(*) FROM backup_runs")?));
    assert!(sent > 0 && many(sent) == int(count(&db, "SELECT COUNT(*) FROM offsite_runs")?));
    Ok(())
}

// ---------------------------------------------------------------- contacts, and the lines about them

/// An account of the tables by its name, else a name of the server's own
fn actor(name: &str) -> Made<Actor<'_>> {
    Ok(match name {
        "u" => Actor::Account { user: U, name },
        "v" => Actor::Account { user: V, name },
        name => Actor::System(System::named(name).ok_or("nobody's name")?),
    })
}

fn line<'a>(
    at: i64,
    action: &'a Action,
    actor: Actor<'a>,
    detail: &'a KeptAscii,
    ip: Option<&'a str>,
) -> Entry<'a> {
    Entry {
        at,
        profile: None,
        action,
        actor,
        detail: Some(detail),
        ip,
        session: None,
        item: None,
        keep_days: Some(365),
        demo: false,
    }
}

fn outside(store: &Store, name: &str, args: &mut Args) -> Gave {
    Ok(match name {
        "contact.note" => {
            let (now, profile) = (args.int()?, args.maybe_int()?.map(ProfileId));
            let (host, purpose, name) = (args.text()?, args.text()?, args.text()?);
            let (actor, ip) = (actor(&name)?, args.maybe_text()?);
            let detail = KeptAscii(object([("host", text(&host)), ("purpose", text(&purpose))]));
            write(store, |w| {
                let entry = line(now, &Action::Outside, actor, &detail, ip.as_deref());
                activity::log(w, &Entry { profile, ..entry })?;
                let noted = contacts::note(w, profile, &purpose, &host, now)?;
                assert!(noted.unread.is_empty());
                Ok(Value::Null)
            })
        }
        "contact.list" => {
            let (admin, profiles) = (args.flag()?, array(args.next()?)?);
            let mut profiles = Args(profiles.into_iter());
            let mut whose = Vec::new();
            while let Ok(profile) = profiles.profile() {
                whose.push(profile);
            }
            read(store, |r| {
                let found = if admin {
                    contacts::all(r)?
                } else {
                    contacts::of_profiles(r, &whose)?
                };
                listed(found, |of| {
                    Ok(Value::Array(vec![
                        or_null(of.profile, |profile| int(profile.0)),
                        text(&of.purpose),
                        text(&open(r, &of.host)?),
                        int(of.first),
                        int(of.last),
                        int(of.count),
                    ]))
                })
            })
        }
        "contact.count" => read(store, |r| contacts::count(r).map(int)),
        "contact.clear" => {
            let (at, name, ip) = (args.int()?, args.text()?, args.maybe_text()?);
            let (actor, ip) = (actor(&name)?, ip.as_deref());
            let clearing = Clearing {
                at,
                actor,
                ip,
                keep_days: Some(365),
                demo: false,
            };
            write(store, |w| {
                let cleared = activity::clear_outside(w, &clearing)?;
                assert_eq!(contacts::count(w)?, 0);
                let of = |(profile, lines): (ProfileId, i64)| {
                    Value::Array(vec![int(profile.0), int(lines)])
                };
                let profiles = cleared.profiles.into_iter().map(of).collect();
                Ok(Value::Array(vec![
                    int(cleared.contacts),
                    Value::Array(profiles),
                ]))
            })
        }
        "log" => {
            let (at, action, user, ip) =
                (args.int()?, args.text()?, args.user()?, args.maybe_text()?);
            let (action, detail) = (
                Action::named(&action),
                KeptAscii(object([("wrong", int(100))])),
            );
            write(store, |w| {
                let actor = Actor::Account { user, name: "then" };
                activity::log(w, &line(at, &action, actor, &detail, ip.as_deref()))?;
                Ok(Value::Null)
            })
        }
        "stopped" => read(store, |r| {
            listed(activity::codes_stopped(r, 100)?, |of| {
                Ok(object([
                    ("username", text(&of.username)),
                    ("since", or_null(of.since, int)),
                ]))
            })
        }),
        _ => return Err(format!("no such step: {name}").into()),
    })
}

#[test]
fn contacts_and_their_lines_are_pythons() -> Done {
    play(
        "rows_outside",
        include_str!("data/rows_outside.tsv"),
        559,
        outside,
    )
}

/// A store with five contacts: three for profile 1, one for profile 2 and one of the install's
fn contacted(test: &str) -> Made<(Store, Connection)> {
    let (_, store, db) = new_store(test)?;
    write(&store, |w| {
        for (profile, host, at) in [
            (Some(A), "a", 5),
            (Some(A), "b", 9),
            (Some(A), "c", 7),
            (Some(B), "a", 8),
            (None, "a", 9),
        ] {
            let noted = contacts::note(w, profile, "for this", host, at)?;
            assert!(noted.unread.is_empty());
            let host = KeptAscii(object([("host", text(host))]));
            let entry = line(
                at,
                &Action::Outside,
                Actor::System(System::ScheduledSync),
                &host,
                None,
            );
            activity::log(w, &Entry { profile, ..entry })?;
        }
        Ok(())
    })?;
    Ok((store, db))
}

#[test]
fn a_contact_that_cannot_be_read_is_said() -> Done {
    let (store, db) = contacted("unread_contacts")?;
    let ours = |r: &Read<'_>| Ok(outline(contacts::of_profiles(r, &[A, B])?, |of| of.id));
    let everyones = |r: &Read<'_>| Ok(outline(contacts::all(r)?, |of| of.id));
    let sound = [(2, None), (4, None), (3, None), (1, None)];
    assert_eq!(read(&store, ours)?, sound);
    assert_eq!(
        read(&store, everyones)?,
        [(2, None), (5, None), (4, None), (3, None), (1, None)]
    );
    assert!(read(&store, |r| contacts::of_profiles(r, &[]))?.is_empty());
    for name in ["purpose", "first", "count", "last"] {
        let was = stored(&db, "outside_contacts", name, 4)?;
        set(&db, "outside_contacts", name, 4, Cell::Blob(vec![1]))?;
        let mut bad = vec![(2, None), (4, Some(name)), (3, None), (1, None)];
        if name == "last" {
            // when is not known: before the others
            bad.swap(0, 1);
        }
        assert_eq!(read(&store, ours)?, bad);
        assert_eq!(read(&store, everyones)?.len(), 5);
        set(&db, "outside_contacts", name, 4, was)?;
    }
    // a host that can't be opened: it is listed, and the next contact is noted beside it and says so
    for (value, why) in spoilt() {
        set(&db, "outside_contacts", "host", 1, value)?;
        let listed = read(&store, |r| {
            let found = all(contacts::of_profiles(r, &[A])?)?;
            let bad = found.iter().find(|of| of.id == 1).ok_or(StoreError::Full)?;
            assert!(r.open(&bad.host).is_err_and(|error| why(&error)));
            Ok(format!("{found:?}"))
        })?;
        assert_eq!(listed, "[Contact, Contact, Contact]");
        let noted = write(&store, |w| contacts::note(w, Some(A), "for this", "c", 20))?;
        let error = StoreError::Body {
            table: "outside_contacts",
            column: "host",
        };
        assert_eq!(
            noted,
            contacts::Noted {
                id: 3,
                unread: vec![Unsound { id: 1, error }]
            }
        );
    }
    let noted = write(&store, |w| contacts::note(w, Some(A), "for this", "a", 21))?;
    assert_eq!((noted.id, noted.unread.len()), (6, 1));
    assert_eq!(
        stored(&db, "outside_contacts", "count", 3)?,
        Cell::Integer(1 + i64::try_from(spoilt().len())?)
    );
    // another purpose's is another contact
    assert_eq!(
        write(&store, |w| contacts::note(w, Some(A), "for that", "b", 22))?.id,
        7
    );
    Ok(())
}

/// The lines go all together, or none does
#[test]
fn clearing_says_how_many_lines_went() -> Done {
    let (store, db) = contacted("cleared")?;
    let clearing = |demo| Clearing {
        at: 100,
        actor: Actor::Account { user: V, name: "v" },
        ip: Some("192.0.2.1"),
        keep_days: None,
        demo,
    };
    let lines = "SELECT COUNT(*) FROM activity WHERE action = 'outside'";
    assert_eq!(read(&store, activity::count_outside)?, 5);
    // a write that isn't saved clears nothing
    let refused = write(&store, |w| {
        activity::clear_outside(w, &clearing(false))?;
        Err::<(), _>(StoreError::Full)
    });
    assert!(refused.is_err() && count(&db, lines)? == 5);
    assert_eq!(read(&store, contacts::count)?, 5);
    let cleared = write(&store, |w| activity::clear_outside(w, &clearing(false)))?;
    assert_eq!(
        (cleared.contacts, cleared.profiles),
        (5, vec![(A, 3), (B, 1)])
    );
    assert_eq!(count(&db, lines)?, 0);
    assert_eq!(read(&store, contacts::count)?, 0);
    assert_eq!(read(&store, activity::count_outside)?, 0);
    read(&store, |r| {
        let first = |found: Vec<activity::Listed>| {
            let line = found.into_iter().next().ok_or(StoreError::Full)?.line?;
            assert!(
                line.action == Action::OutsideCleared && line.actor_id == Some(V) && line.at == 100
            );
            Ok::<_, StoreError>((said(&Value::Object(line.detail)), line.ip))
        };
        let ip = Some("192.0.2.1".to_owned());
        assert_eq!(
            first(activity::for_accounts(r, None, 9)?)?,
            ("{\"contacts\":5}".to_owned(), ip.clone())
        );
        for (profile, went) in [(A, 3), (B, 1)] {
            let found =
                activity::for_profile(r, profile, U, &activity::Filter::default(), None, 9)?;
            assert_eq!(found.len(), 1);
            // the address is the admin's: not for the profile's owners
            assert_eq!(first(found)?, (format!("{{\"contacts\":{went}}}"), None));
        }
        Ok(())
    })?;
    // with nothing there nothing is written
    let again = write(&store, |w| activity::clear_outside(w, &clearing(false)))?;
    assert_eq!(again, activity::Cleared::default());
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 3);
    // lines whose contacts are gone already are cleared, and that is said
    write(&store, |w| {
        let host = KeptAscii(object([("host", text("a"))]));
        let system = Actor::System(System::ScheduledSync);
        activity::log(w, &line(101, &Action::Outside, system, &host, None))?;
        activity::clear_outside(w, &clearing(false))
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 4);
    // contacts whose lines are gone already are still cleared, and that is said; a demo says nothing
    for (demo, written) in [(false, 5), (true, 5)] {
        write(&store, |w| contacts::note(w, Some(A), "for this", "a", 101))?;
        write(&store, |w| activity::clear_outside(w, &clearing(demo)))?;
        assert_eq!(read(&store, contacts::count)?, 0);
        assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, written);
    }
    Ok(())
}

#[test]
fn codes_that_stopped_are_told_by_their_newest_line() -> Done {
    let (_, store, db) = new_store("codes_stopped")?;
    db.execute_batch(
        "UPDATE users SET totp_secret = 'enc:1:x', totp_fails = 100;
         INSERT INTO users(id, username, pw_hash, created, totp_secret, totp_fails) VALUES
             (3, 'below', 'x', 0, 'enc:1:x', 99), (4, 'none', 'x', 0, NULL, 100), (5, 'B', 'x', 0, 'enc:1:x', 100);
         INSERT INTO activity(at, profile_id, actor_id, actor, action) VALUES
             (30, NULL, 1, 'u', '2fa.stopped'), (20, NULL, 1, 'u', '2fa.stopped'), (90, NULL, 1, 'u', '2fa.off'),
             (95, 1, 1, 'u', '2fa.stopped'), (40, NULL, NULL, 'u', '2fa.stopped'), (50, NULL, 5, 'B', '2fa.stopped')",
    )?;
    let stopped = |r: &Read<'_>| {
        let found = activity::codes_stopped(r, 100)?;
        assert!(format!("{found:?}").matches("Stopped").count() <= 3);
        Ok(found
            .into_iter()
            .map(|of| match of {
                Ok(of) => (of.user.0, Ok(of.since)),
                Err(Unsound { id, error }) => (id, Err(column(Err::<(), _>(error)))),
            })
            .collect::<Vec<_>>())
    };
    assert_eq!(
        read(&store, stopped)?,
        [(5, Ok(Some(50))), (1, Ok(Some(30))), (2, Ok(None))]
    );
    db.execute("UPDATE activity SET at = 'then' WHERE at = 30", [])?;
    assert_eq!(
        read(&store, stopped)?,
        [(5, Ok(Some(50))), (1, Err(Some("at"))), (2, Ok(None))]
    );
    set(&db, "users", "totp_fails", 2, Cell::Text("many".to_owned()))?;
    set(&db, "users", "username", 5, Cell::Blob(vec![1]))?;
    let found = read(&store, stopped)?;
    assert!(
        found.contains(&(2, Err(Some("totp_fails"))))
            && found.contains(&(5, Err(Some("username"))))
    );
    Ok(())
}

/// Every contact that 0.4.2 left in the recorded database is read, and a host is sealed as the text it sealed
#[test]
fn the_recorded_contacts_are_read() -> Done {
    let (store, db) = recorded_store("server_contacts")?;
    let hosts = read(&store, |r| {
        let found = all(contacts::all(r)?)?;
        let hosts = found.iter().map(|of| open(r, &of.host));
        hosts.collect::<Result<Vec<_>, _>>()
    })?;
    assert!(!hosts.is_empty());
    assert_eq!(
        many(hosts.len()),
        int(count(&db, "SELECT COUNT(*) FROM outside_contacts")?)
    );
    for host in hosts {
        let noted = write(&store, |w| contacts::note(w, None, "another", &host, 1))?;
        assert_eq!(opened(&db, "outside_contacts", "host", noted.id)?, host);
    }
    Ok(())
}
