//! What the server's routes, timers and command line read and write: share links, calendar feeds, notifications, runs,
//! contacts with other computers. Each step of a table that 0.4.2's own functions took on a database is taken here on
//! one like it, and gives the same

mod kit;

use kit::*;
use pycompat::json::{self, Int, Object, Value};
use rusqlite::types::{Value as Cell, ValueRef};
use rusqlite::{Connection, params_from_iter};
use store::error::StoreError;
use store::open::Store;
use store::rows::people::{Secret, profiles};
use store::rows::sharing::{Unsound, feeds, links};
use store::rows::{ProfileId, UserId};
use store::sealed::{Body, Kept, Sealed, Unread};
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
                links::prune(w, profile, now - 30 * DAY)?;
                // nothing of one that is refused is kept
                let made = links::make(w, profile, &new, 4)?;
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
            let (found, whose) = match read(store, |r| {
                let found = links::find(r, &hash, now)?;
                let found = found.map(|links::Opened { link, profile_name }| {
                    Ok::<_, StoreError>(object([
                        ("id", int(link.id)),
                        ("profile", int(link.profile.0)),
                        ("maker", or_null(link.maker, user_of)),
                        ("label", label(r, link.label.as_ref())?),
                        ("name", text(&profile_name)),
                        ("scope", open(r, &link.scope)?.0),
                        ("internet", Value::Bool(link.internet)),
                    ]))
                });
                Ok((found.transpose()?, links::profile_of(r, &hash)?))
            }) {
                Ok(found) => found,
                Err(error) => return Ok(Err(error)),
            };
            if found.is_none() && whose.is_some() {
                write(store, |w| links::stop_unowned(w, whose, now))?;
            }
            Ok(found.unwrap_or(Value::Null))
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
                ended.map_or(Ok(Value::Null), |ended| label(w, ended.label.as_ref()))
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
            let (found, there) = match read(store, |r| {
                Ok((
                    feeds::find(r, profile, &hash)?,
                    feeds::is_there(r, profile, &hash)?,
                ))
            }) {
                Ok(found) => found,
                Err(error) => return Ok(Err(error)),
            };
            if found.is_none() && there {
                write(store, |w| feeds::drop_lost(w, profile, &hash))?;
            }
            Ok(or_null(found, |of| {
                feed(&of.feed, &[("name", &of.profile_name)])
            }))
        }
        "feed.remove" => {
            let (profile, id) = (args.profile()?, args.int()?);
            write(store, |w| {
                Ok(or_null(feeds::remove(w, profile, id)?, |whose| {
                    object([
                        ("user_id", int(whose.user.0)),
                        ("username", text(&whose.username)),
                    ])
                }))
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
        "feed.drop_lost" => write(store, |w| feeds::drop_without_access(w).map(many)),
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
        964,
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
    links::make(w, profile, &new, 100)?.ok_or(StoreError::Full)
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

/// Whether the link and the feed of these tokens open
fn open_now(store: &Store, now: i64) -> Made<(bool, bool)> {
    Ok(read(store, |r| {
        Ok((
            links::find(r, &hash_of("a link"), now)?.is_some(),
            feeds::find(r, A, &hash_of("a feed"))?.is_some(),
        ))
    })?)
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
        // the one whose token was asked for, and its profile's alone
        let whose = read(&store, |r| links::profile_of(r, &hash_of("a link")))?;
        let stopped = write(&store, |w| links::stop_unowned(w, whose, 1500))?;
        // what went with its account or its profile is not there to be stopped
        let there = count(&db, "SELECT COUNT(*) FROM share_links")?;
        assert_eq!(i64::try_from(stopped)?, there, "{taken}");
        let others = write(&store, |w| feeds::drop_lost(w, B, &hash_of("a feed")))?;
        assert!(!others, "{taken}");
        let dropped = write(&store, |w| feeds::drop_lost(w, A, &hash_of("a feed")))?;
        let gone = count(&db, "SELECT COUNT(*) FROM calendar_feeds")? == 0;
        assert_eq!(gone, feed_too, "{taken}");
        assert_eq!(
            dropped,
            feed_too && !taken.starts_with("DELETE FROM users") && !taken.contains("profiles")
        );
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
            assert!(links::find(r, &hash_of(token), 1500)?.is_none());
            assert!(links::profile_of(r, &hash_of(token))?.is_none());
        }
        // a feed's address names its profile
        assert!(feeds::find(r, B, &hash_of("a feed"))?.is_none());
        assert!(!feeds::is_there(r, B, &hash_of("a feed"))?);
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
    let new = |token: &'static str, w: &Write<'_>, most| {
        let new = links::New {
            maker: U,
            maker_name: "u",
            hash: &hash_of(token),
            label: None,
            scope: &Kept(Value::Null),
            created: 1500,
            expires: 2000,
            internet: true,
        };
        links::make(w, A, &new, most)
    };
    write(&store, |w| {
        assert_eq!(new("second", w, 1)?, None);
        assert_eq!(new("second", w, 2)?, Some(2));
        assert_eq!(new("third", w, 2)?, None);
        // one that was ended makes room
        links::revoke(w, A, 1, 1500, "u")?;
        assert_eq!(new("third", w, 2)?, Some(3));
        // and goes once it ended long enough ago, by when it was revoked and not by when it would have ended
        assert_eq!(links::prune(w, A, 1500)?, 0);
        assert_eq!(links::prune(w, B, 1501)?, 0);
        assert_eq!(links::prune(w, A, 1501)?, 1);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT SUM(id) FROM share_links")?, 5);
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
        let opened = read(&store, |r| links::find(r, &hash_of("b link"), 1500));
        if name == "revoked" {
            // whatever is there, it is no working link
            assert!(opened?.is_none());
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
        let opened = read(&store, |r| feeds::find(r, A, &hash_of("b feed")));
        assert_eq!(column(opened), Some(name));
        set(&db, "calendar_feeds", name, 2, was)?;
    }
    // names of the other tables
    set(&db, "profiles", "name", 1, blob())?;
    set(&db, "users", "username", 2, blob())?;
    read(&store, |r| {
        assert_eq!(
            column(links::find(r, &hash_of("b link"), 1500)),
            Some("name")
        );
        assert_eq!(column(feeds::find(r, A, &hash_of("b feed"))), Some("name"));
        let mut found = outline(feeds::of_profile(r, A)?, |f| f.feed.id);
        found.sort();
        assert_eq!(found, [(1, None), (2, Some("username"))]);
        Ok(())
    })?;
    assert_eq!(
        column(write(&store, |w| feeds::remove(w, A, 2))),
        Some("username")
    );
    Ok(())
}

/// Nothing that is handed out shows a token's hash, a label or a name
#[test]
fn what_is_shared_is_in_no_debug() -> Done {
    let (store, _db) = shared("debug_sharing")?;
    let hash = hash_of("a link");
    let shown = read(&store, |r| {
        let (link, feed) = (
            links::find(r, &hash, 1500)?,
            feeds::find(r, A, &hash_of("a feed"))?,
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
        "Some(Opened) Some(Opened) [Ok(Link)] [Ok(Theirs)] New Changes"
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
        assert_eq!(write(&store, |w| links::make(w, A, &new, 1))?, Some(at));
        assert_eq!(opened(&db, "share_links", "scope", at)?, scope);
        assert_eq!(opened(&db, "share_links", "label", at)?, scope);
    }
    Ok(())
}
