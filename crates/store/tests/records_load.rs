//! A profile's rows and files as `snapshot::load` reads them from the store, held to the data folders recorded from
//! 0.4.2 (`crates/store/tests/data/recorded`)

use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::fs::{self, File};
use std::io::Read as _;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};

use flate2::read::GzDecoder;
use pycompat::date::Date;
use pycompat::json::{self, Int, Options, Value};
use pycompat::zone::Zone;
use records::Table;
use records::snapshot::ctx::{Attached, FileError, FileRef, Listing};
use records::snapshot::load::{
    Files, LoadError, MOST_BUILT, key, load, load_within, part as some_tables,
};
use records::snapshot::records::Map;
use records::snapshot::rows::{COLUMNS, FollowupRow, ResultBody, ResultRow, Rows, RowsError};
use rusqlite::{Connection, params};
use store::error::StoreError;
use store::files::Folder;
use store::gate::enter;
use store::open::{Options as Opened, Store};
use store::rows::ProfileId;
use store::rows::whole;
use store::schema::Version;
use vault::key::Keyring;
use vault::seal::seal_field;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

/// The folders but `full`, the one recorded row by row: these have each table's number of rows
const COUNTED: [&str; 6] = [
    "new",
    "old-0.2.0",
    "old-0.2.1",
    "old-0.3.0",
    "old-0.3.7",
    "old-0.4.0",
];

/// The tables only a phone's database has
const PHONES: [&str; 2] = ["meta", "sqlite_sequence"];

fn recorded() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded")
}

fn day() -> Made<Date> {
    Ok(Date::from_ordinal(739_000).ok_or("a day")?)
}

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("load")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder)
}

/// A recorded data folder unpacked and opened, its keys, and a connection of the test's own to its database
struct Case {
    data: PathBuf,
    ring: Keyring,
    store: Store,
    db: Connection,
}

fn case(test: &str, name: &str) -> Made<Case> {
    let out = scratch(test)?;
    let packed = File::open(recorded().join(name).join("folder.tar.gz"))?;
    tar::Archive::new(GzDecoder::new(packed)).unpack(&out)?;
    let key = match fs::read(out.join("key")) {
        Ok(key) => key,
        Err(_) => fs::read(recorded().join("key"))?,
    };
    let data = out.join("data");
    let passed = enter(&data, Some(&Keyring::parse(&key)?)).map_err(StoreError::from)?;
    let opened = Opened::server(0, Version::FIRST);
    let store = Store::open(passed, Keyring::parse(&key)?, opened)?;
    let db = Connection::open(data.join("sanguity.db"))?;
    // rows are damaged and moved here as damage would leave them
    db.execute_batch("PRAGMA foreign_keys = OFF")?;
    let ring = Keyring::parse(&key)?;
    Ok(Case {
        data,
        ring,
        store,
        db,
    })
}

impl Case {
    fn load(&self, profile: i64) -> Result<Rows, LoadError> {
        let today = Date::from_ordinal(739_000).ok_or(LoadError::Store(StoreError::Constraint))?;
        let found = self
            .store
            .read(|read| load(read, &self.ring, profile, today, &Zone::utc()))?;
        let (_, rows) = found.ok_or(LoadError::Store(StoreError::Constraint))?;
        Ok(rows)
    }

    fn sealed(&self, text: &str) -> Made<String> {
        Ok(seal_field(self.ring.current(), text)?)
    }

    fn numbers(&self, sql: &str) -> Made<Vec<i64>> {
        let mut statement = self.db.prepare(sql)?;
        let found = statement.query_map([], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    }

    /// The accounts the rows of `held` name, by the schema's own references
    fn named(&self, held: &BTreeMap<String, Vec<Map>>) -> Made<BTreeSet<i64>> {
        let mut out = BTreeSet::new();
        for (table, rows) in held {
            let mut statement = self.db.prepare(
                "SELECT \"from\" FROM pragma_foreign_key_list(?1) WHERE \"table\" = 'users'",
            )?;
            let columns = statement
                .query_map([table], |row| row.get::<_, String>(0))?
                .collect::<Result<Vec<_>, _>>()?;
            for column in columns {
                out.extend(rows.iter().filter_map(|row| int(row, &column)));
            }
        }
        Ok(out)
    }
}

fn int(row: &Map, column: &str) -> Option<i64> {
    match row.get(column) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn parsed(text: &str) -> Made<Value> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

/// The paths of the recording as the folder's rows hold them
fn installed(value: Value) -> Value {
    match value {
        Value::Str(text) => Value::Str(text.replace("<install>", "/data")),
        Value::Array(items) => Value::Array(items.into_iter().map(installed).collect()),
        Value::Object(map) => Value::Object(
            map.into_iter()
                .map(|(key, item)| (key.as_str().to_owned(), installed(item)))
                .collect::<Map>(),
        ),
        other => other,
    }
}

/// A row set aside by a sync holds values of its own, sealed in the database and parsed in the rows layer
fn inner(value: &mut Value) -> Done {
    if let Value::Str(text) = value {
        *value = parsed(text)?;
    }
    Ok(())
}

fn set_aside(row: &mut Value) -> Done {
    let Value::Object(map) = row else {
        return Ok(());
    };
    for column in ["body", "detail", "cost"] {
        if let Some(value) = map.get_mut(column) {
            inner(value)?;
        }
    }
    if let Some(Value::Array(changes)) = map.get_mut("_changes") {
        for change in changes {
            if let Value::Array(pair) = change
                && let Some(value) = pair.get_mut(1)
            {
                inner(value)?;
            }
        }
    }
    Ok(())
}

/// Every table of the folder's recording, its rows as maps
fn tables(name: &str) -> Made<BTreeMap<String, Vec<Map>>> {
    let text = fs::read_to_string(recorded().join(format!("{name}.json")))?;
    let Value::Object(all) = parsed(&text)? else {
        return Err("no recording".into());
    };
    let Some(Value::Object(tables)) = all.get("tables") else {
        return Err("no tables".into());
    };
    let mut out = BTreeMap::new();
    for (table, held) in tables.iter() {
        let found = match held {
            Value::Object(held) => held.get("rows"),
            _ => None,
        };
        let Some(Value::Array(rows)) = found else {
            return Err("no rows".into());
        };
        let rows = rows.iter().map(|row| match installed(row.clone()) {
            Value::Object(row) => Ok(row),
            _ => Err("no row"),
        });
        out.insert(
            table.as_str().to_owned(),
            rows.collect::<Result<Vec<_>, _>>()?,
        );
    }
    Ok(out)
}

/// The rows layer of one profile, made of the recording of the whole database as `tools/recorder/layers/rows.py` picks
/// and orders it
fn expected(case: &Case, name: &str, profile: i64) -> Made<Rows> {
    let all = tables(name)?;
    let of = |table: &str| all.get(table).cloned().unwrap_or_default();
    let ids = |table: &str, column: &str| -> BTreeSet<i64> {
        let mine = of(table)
            .into_iter()
            .filter(|row| int(row, "profile_id") == Some(profile));
        mine.filter_map(|row| int(&row, column)).collect()
    };
    let members = ids("memberships", "user_id");
    let editors = ids("edits", "created_by");
    let imports = ids("imports", "id");
    let uploads = ids("uploads", "id");
    let documents: Vec<String> = {
        let mut statement = case
            .db
            .prepare("SELECT id FROM documents WHERE profile_id = ?1 ORDER BY rowid")?;
        let found = statement.query_map([profile], |row| row.get(0))?;
        found.collect::<Result<_, _>>()?
    };
    let text = |row: &Map, column: &str| match row.get(column) {
        Some(Value::Str(text)) => text.clone(),
        _ => String::new(),
    };
    let place = |row: &Map, column: &str| documents.iter().position(|d| *d == text(row, column));
    let within = |set: &BTreeSet<i64>, n: Option<i64>| n.is_some_and(|n| set.contains(&n));

    let mut held: BTreeMap<String, Vec<Map>> = BTreeMap::new();
    for &(table, _) in COLUMNS {
        if PHONES.contains(&table) || table == "users" {
            continue;
        }
        let mine = |row: &Map| {
            let own = int(row, "profile_id") == Some(profile);
            let nobody = row.get("profile_id") == Some(&Value::Null);
            match table {
                "profiles" => int(row, "id") == Some(profile),
                "notify_topics" => within(&members, int(row, "user_id")),
                "settings" => {
                    // the time zone of whoever corrected something of the profile, a member or not
                    let corrected = row.get("key") == Some(&Value::Str("dates.timeZone".into()))
                        && within(&editors, int(row, "user_id"));
                    let user = row.get("user_id") == Some(&Value::Null)
                        || within(&members, int(row, "user_id"));
                    own || nobody && (user || corrected)
                }
                "labmaps" => own || nobody,
                "document_text" => place(row, "doc_id").is_some(),
                "upload_files" => within(&uploads, int(row, "upload_id")),
                "sync_changes" => within(&imports, int(row, "import_id")),
                "sync_removed" => {
                    within(&imports, int(row, "import_id"))
                        || within(&imports, int(row, "home_import"))
                }
                _ => own,
            }
        };
        let mut rows: Vec<Map> = of(table).into_iter().filter(mine).collect();
        match table {
            "documents" => rows.sort_by_key(|row| place(row, "id")),
            "document_text" => rows.sort_by_key(|row| place(row, "doc_id")),
            // by primary key, which this recording doesn't order a text in
            "upload_files" => rows.sort_by_key(|row| (int(row, "upload_id"), text(row, "name"))),
            "notify_optins" => rows.sort_by_key(|row| {
                let (user, profile) = (int(row, "user_id"), int(row, "profile_id"));
                (user, profile, text(row, "kind"))
            }),
            _ => {}
        }
        for row in &mut rows {
            // what 0.4.2 kept of connected sources is never opened
            let never: &[&str] = match table {
                "connections" => &["patient", "secret", "last_error", "report"],
                _ => &[],
            };
            for column in never {
                if let Some(value) = row.get_mut(column) {
                    *value = Value::Null;
                }
            }
            if table == "connect_pending"
                && let Some(value) = row.get_mut("verifier")
            {
                *value = Value::Str(String::new());
            }
            // a time the recording leaves out, as the schema step that wrote it stamps it by its own clock
            if table == "news_seen" && row.get("at") == Some(&Value::Str("<now>".to_owned())) {
                let at = case.db.query_row(
                    "SELECT at FROM news_seen WHERE user_id = ?1 AND profile_id = ?2",
                    [int(row, "user_id"), int(row, "profile_id")],
                    |found| found.get(0),
                )?;
                if let Some(value) = row.get_mut("at") {
                    *value = Value::Int(Int::Small(at));
                }
            }
            if table == "sync_removed"
                && let Some(value) = row.get_mut("row")
            {
                set_aside(value)?;
            }
        }
        held.insert(table.to_owned(), rows);
    }
    let mut accounts = case.named(&held)?;
    accounts.extend(&members);
    let users = of("users")
        .into_iter()
        .filter(|row| within(&accounts, int(row, "id")));
    held.insert("users".to_owned(), users.collect());

    let mut layer = Map::new();
    for (table, rows) in held {
        let columns = COLUMNS.iter().find(|(known, _)| *known == table);
        let (_, columns) = columns.ok_or("a table")?;
        let rows = rows.into_iter().map(|row| {
            let kept = columns.iter().filter_map(|&column| {
                let value = row.get(column)?.clone();
                Some((column.to_owned(), value))
            });
            Value::Object(kept.collect())
        });
        layer.insert(table, Value::Array(rows.collect()));
    }
    layer.insert("cycle_owed".to_owned(), Value::Bool(false));
    Ok(Rows::read(Value::Object(layer))?)
}

/// The names of the tables in which the two differ
fn differ(a: &Rows, b: &Rows) -> Made<Vec<&'static str>> {
    let mut out = Vec::new();
    for &(table, _) in COLUMNS {
        if a.columns(table)? != b.columns(table)? {
            out.push(table);
        }
    }
    Ok(out)
}

/// The tables in which every row is some one profile's
const PROFILES_OWN: [&str; 12] = [
    "profiles",
    "memberships",
    "imports",
    "events",
    "series",
    "results",
    "documents",
    "journal",
    "med_entries",
    "insurance_plans",
    "doc_catalog",
    "cost_bills",
];

#[test]
fn every_recorded_folder_loads_with_nothing_left_out() -> Done {
    for name in COUNTED {
        let case = case("counted", name)?;
        let text = fs::read_to_string(recorded().join(format!("{name}.json")))?;
        let Value::Object(all) = parsed(&text)? else {
            return Err("no recording".into());
        };
        let Some(Value::Object(counts)) = all.get("rows") else {
            return Err("no counts".into());
        };
        let mut loaded: BTreeMap<&str, i64> = BTreeMap::new();
        for profile in case.numbers("SELECT id FROM profiles ORDER BY id")? {
            let rows = case.load(profile)?;
            assert_eq!(rows.unread.total(), 0, "{name}");
            for table in PROFILES_OWN {
                let n = i64::try_from(rows.columns(table)?.len())?;
                *loaded.entry(table).or_default() += n;
            }
        }
        for table in PROFILES_OWN {
            let recorded = match counts.get(table) {
                Some(Value::Int(Int::Small(n))) => *n,
                _ => return Err("no count".into()),
            };
            let loaded = loaded.get(table).copied().unwrap_or_default();
            assert_eq!(loaded, recorded, "{name} {table}");
        }
    }
    Ok(())
}

#[test]
fn loaded_rows_are_the_recorded_rows() -> Done {
    let mut seen = BTreeSet::new();
    {
        let name = "full";
        let case = case("recorded", name)?;
        let profiles = case.numbers("SELECT id FROM profiles ORDER BY id")?;
        assert_eq!(profiles.len(), 3);
        for profile in profiles {
            let today = day()?;
            let found = case
                .store
                .read(|read| load(read, &case.ring, profile, today, &Zone::utc()))?;
            let (key, got) = found.ok_or("no profile")?;
            let held: (i64, i64) = case.db.query_row(
                "SELECT records_rev, created FROM profiles WHERE id = ?1",
                [profile],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )?;
            assert!(
                (key.profile, key.rev, key.created) == (profile, held.0, held.1),
                "{name}"
            );
            assert!(key.today == today);
            let want = expected(&case, name, profile)?;
            let none: Vec<&str> = Vec::new();
            assert_eq!(differ(&got, &want)?, none, "{name}, profile {profile}");
            assert_eq!(got.unread, want.unread, "{name}, profile {profile}");
            assert_eq!(got.cycle_owed, want.cycle_owed, "{name}");
            for &(table, _) in COLUMNS {
                if !got.columns(table)?.is_empty() {
                    seen.insert(table);
                }
            }
        }
    }
    let every = COLUMNS.iter().map(|&(table, _)| table);
    let missing: Vec<&str> = every
        .filter(|table| !PHONES.contains(table) && !seen.contains(table))
        .collect();
    assert_eq!(missing, Vec::<&str>::new(), "tables no folder has a row of");
    Ok(())
}

#[test]
fn a_profile_that_isnt_there_is_none() -> Done {
    let case = case("none", "full")?;
    let today = day()?;
    for profile in [0, 99, -1] {
        let found = case
            .store
            .read(|read| load(read, &case.ring, profile, today, &Zone::utc()))?;
        assert!(found.is_none(), "{profile}");
    }
    Ok(())
}

#[test]
fn the_key_read_alone_is_the_load_s() -> Done {
    let case = case("key-alone", "full")?;
    let today = day()?;
    for profile in [1, 2, 99] {
        let both = case.store.read(|read| {
            let alone = key(read, &case.ring, profile, today, &Zone::utc())?;
            let loaded = load(read, &case.ring, profile, today, &Zone::utc())?.map(|(key, _)| key);
            Ok::<_, LoadError>((alone, loaded))
        })?;
        assert!(both.0 == both.1, "{profile}");
        assert!(both.0.as_ref().is_none_or(|key| &*key.zone == "UTC"));
        assert_eq!(both.0.is_some(), profile < 99, "{profile}");
    }
    Ok(())
}

/// Some tables alone are as the whole load has them, and the rest are empty
#[test]
fn some_tables_alone_are_the_load_s() -> Done {
    let case = case("some", "full")?;
    let whole = case.load(1)?;
    let names = ["imports", "labmaps", "series"];
    let some = |most| {
        let ring = &case.ring;
        case.store
            .read(|read| some_tables(read, ring, 1, &names, most))
    };
    let rows = some(MOST_BUILT)?;
    assert!(!rows.series.is_empty() && !rows.labmaps.is_empty());
    assert!(rows.imports == whole.imports && rows.labmaps == whole.labmaps);
    assert!(rows.series == whole.series && rows.bodies()?.series == whole.bodies()?.series);
    assert!(rows.events.is_empty() && rows.results.is_empty() && rows.profiles.is_empty());
    assert_eq!(some(1000).err(), Some(LoadError::TooLarge));
    Ok(())
}

#[test]
fn a_write_between_two_tables_isnt_seen() -> Done {
    let case = case("snapshot", "full")?;
    let before = case.load(1)?;
    let today = day()?;
    case.store.read(|read| {
        // the snapshot is taken as the transaction first reads
        let first = load(read, &case.ring, 1, today, &Zone::utc())?.ok_or("no profile")?;
        case.db.execute_batch(
            "UPDATE profiles SET records_rev = records_rev + 1 WHERE id = 1;
             DELETE FROM results; DELETE FROM visit_prep_items; DELETE FROM users;",
        )?;
        let again = load(read, &case.ring, 1, today, &Zone::utc())?.ok_or("no profile")?;
        assert!(first.0 == again.0, "the key");
        assert_eq!(differ(&first.1, &again.1)?, Vec::<&str>::new());
        Ok::<_, Box<dyn Error>>(())
    })?;
    let after = case.load(1)?;
    assert_eq!(
        differ(&before, &after)?,
        ["profiles", "results", "users", "visit_prep_items"]
    );
    Ok(())
}

#[test]
fn a_damaged_value_is_counted_and_the_rest_comes() -> Done {
    let case = case("damaged", "full")?;
    let before = case.load(1)?;
    assert_eq!(before.unread.total(), 0);
    let first = |table: &str| -> Made<i64> {
        let sql = format!("SELECT min(rowid) FROM {table} WHERE profile_id = 1");
        Ok(case.db.query_row(&sql, [], |row| row.get(0))?)
    };
    let set = |table: &str, column: &str, value: rusqlite::types::Value| -> Done {
        let sql = format!("UPDATE {table} SET \"{column}\" = ?1 WHERE rowid = ?2");
        assert_eq!(case.db.execute(&sql, params![value, first(table)?])?, 1);
        Ok(())
    };
    let words = |text: &str| rusqlite::types::Value::Text(text.to_owned());
    // cut short, never sealed, sealed text that isn't JSON, a string that isn't sealed, and bytes where a number is
    set("events", "body", words("enc:1:AAAA"))?;
    set("results", "body", words("{\"v\": 5}"))?;
    set("series", "body", words(&case.sealed("not JSON")?))?;
    set("documents", "path", words("/data/plain"))?;
    set("imports", "name", rusqlite::types::Value::Blob(vec![1, 2]))?;
    let got = case.load(1)?;
    let counted: Vec<_> = got.unread.iter().collect();
    assert_eq!(
        counted,
        [
            ("documents", "path", 1),
            ("events", "body", 1),
            ("imports", "name", 1),
            ("results", "body", 1),
            ("series", "body", 1),
        ]
    );
    assert_eq!(
        differ(&before, &got)?,
        // the name held nothing before either
        ["documents", "events", "results", "series"]
    );
    let bodies = got.bodies()?;
    let was = before.bodies()?;
    assert_eq!(bodies.events.len(), was.events.len());
    assert!(bodies.events.first().is_some_and(|b| b.body == Value::Null));
    assert!(
        bodies
            .results
            .first()
            .is_some_and(|b| b.body == Value::Null)
    );
    assert!(bodies.series.first().is_some_and(|b| b.body == Value::Null));
    assert!(bodies.events.iter().skip(1).eq(was.events.iter().skip(1)));
    assert!(got.documents.first().is_some_and(|d| d.path.is_empty()));
    assert!(got.imports.first().is_some_and(|i| i.name.is_none()));

    // a row that hides or takes back something: the profile's records aren't made without it
    set("edits", "other_key", words("enc:1:AAAA"))?;
    let refused = case.load(1);
    let unreadable = LoadError::Rows(RowsError::Unreadable(Table("edits")));
    assert_eq!(refused.as_ref().err(), Some(&unreadable));
    let said = format!("{unreadable} {unreadable:?}");
    assert!(!said.contains("AAAA"), "{said}");
    Ok(())
}

#[test]
fn a_profile_whose_own_row_can_t_all_be_read_is_not_loaded() -> Done {
    let case = case("key", "full")?;
    // among them one whose damage leaves the row out, which is no profile that isn't there
    for column in ["records_rev", "created", "linked_build", "uid", "name"] {
        let was: rusqlite::types::Value = case.db.query_row(
            &format!("SELECT {column} FROM profiles WHERE id = 1"),
            [],
            |row| row.get(0),
        )?;
        let sql = format!("UPDATE profiles SET {column} = x'00ff' WHERE id = 1");
        assert_eq!(case.db.execute(&sql, [])?, 1);
        let body = LoadError::Store(StoreError::Body {
            table: "profiles",
            column,
        });
        assert_eq!(case.load(1).err(), Some(body), "{column}");
        case.db.execute(
            &format!("UPDATE profiles SET {column} = ?1 WHERE id = 1"),
            [was],
        )?;
        case.load(1)?;
    }
    Ok(())
}

#[test]
fn a_notification_that_can_t_be_read_is_left_out_and_counted() -> Done {
    let case = case("notify", "full")?;
    case.db.execute_batch(
        "DELETE FROM notify_sent;
         INSERT INTO notify_sent(key, user_id, profile_id, kind, state, next_at, created)
             VALUES('one', 1, 1, 'dose', 'sent', 0, 0), ('two', 1, 1, 'dose', 'sent', 0, 0);",
    )?;
    let before = case.load(1)?;
    assert_eq!(before.notify_sent.len(), 2);
    for column in ["key", "kind", "state"] {
        for value in ["x'00ff'", "CAST(x'ff61' AS TEXT)"] {
            // `state` is one of a few words, which only damage changes
            case.db
                .execute_batch("PRAGMA ignore_check_constraints = ON")?;
            let was: String = case.db.query_row(
                &format!(
                    "SELECT {column} FROM notify_sent WHERE key = 'one' OR kind = 'dose' LIMIT 1"
                ),
                [],
                |row| row.get(0),
            )?;
            let first = "(SELECT min(id) FROM notify_sent)";
            case.db.execute_batch(&format!(
                "UPDATE notify_sent SET {column} = {value} WHERE id = {first}"
            ))?;
            let got = case.load(1)?;
            assert_eq!(got.notify_sent.len(), 1, "{column} {value}");
            assert_eq!(
                got.unread.iter().collect::<Vec<_>>(),
                [("notify_sent", column, 1)]
            );
            case.db.execute(
                &format!("UPDATE notify_sent SET {column} = ?1 WHERE id = {first}"),
                [was],
            )?;
        }
    }
    Ok(())
}

#[test]
fn a_former_member_s_time_zone_comes_where_they_corrected_something_and_nothing_else_of_theirs()
-> Done {
    let case = case("former", "full")?;
    case.db.execute_batch(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(901, 'gone', 'x', 1), (902, 'passed', 'x', 1);",
    )?;
    case.db.execute(
        "INSERT INTO edits(profile_id, target, target_key, action, created_by, at)
             VALUES(1, 'made up', ?1, 'hide', 901, 1)",
        [case.sealed("made up")?],
    )?;
    // one who corrected something of another profile only
    case.db.execute_batch(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(903, 'other', 'x', 1)",
    )?;
    case.db.execute(
        "INSERT INTO edits(profile_id, target, target_key, action, created_by, at)
             VALUES(2, 'made up', ?1, 'hide', 903, 1)",
        [case.sealed("made up")?],
    )?;
    for (key, user) in [
        ("dates.timeZone", 901),
        ("overview.keyLabs", 901),
        ("dates.timeZone", 902),
        ("dates.timeZone", 903),
    ] {
        case.db.execute(
            "INSERT INTO settings(key, user_id, value, changed) VALUES(?1, ?2, '\"Europe/London\"', 0)",
            params![key, user],
        )?;
    }
    let got = case.load(1)?;
    let theirs: Vec<_> = got
        .settings
        .iter()
        .filter(|s| s.user_id.is_some_and(|user| user > 900))
        .map(|s| (&*s.key, s.user_id))
        .collect();
    assert_eq!(theirs, [("dates.timeZone", Some(901))]);
    Ok(())
}

/// The least a load of the profile can be given to build and still load
fn least(case: &Case, profile: i64) -> Made<usize> {
    let today = day()?;
    let loads = |most: usize| -> Made<bool> {
        let got = case.store.read(|read| {
            Ok::<_, StoreError>(load_within(
                read,
                &case.ring,
                profile,
                today,
                &Zone::utc(),
                most,
            ))
        })?;
        match got {
            Ok(found) => Ok(found.is_some()),
            Err(LoadError::TooLarge) => Ok(false),
            Err(error) => Err(error.into()),
        }
    };
    let (mut low, mut high) = (0, MOST_BUILT);
    assert!(loads(high)?);
    while low < high {
        let middle = low + (high - low) / 2;
        if loads(middle)? {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    Ok(low)
}

#[test]
fn a_load_builds_no_more_than_it_may() -> Done {
    let case = case("much", "full")?;
    case.db.execute_batch(
        "INSERT INTO profiles(id, name, created) VALUES(77, 'Made up', 1), (78, 'Made up too', 1);",
    )?;
    let [none, other] = [least(&case, 77)?, least(&case, 78)?];
    let add = |sql: &str, text: &str| -> Done {
        assert_eq!(case.db.execute(sql, [case.sealed(text)?])?, 1);
        Ok(())
    };
    let followup =
        "INSERT INTO followups(profile_id, body, created_name, created) VALUES(77, ?1, 'x', 1)";
    // each row at its size, and its text
    add(followup, "\"\"")?;
    let one = least(&case, 77)?;
    assert!(one - none >= size_of::<FollowupRow>(), "{one} {none}");
    let words = "a".repeat(100_000);
    add(followup, &format!("\"{words}\""))?;
    let two = least(&case, 77)?;
    assert!(
        two - one >= size_of::<FollowupRow>() + words.len(),
        "{two} {one}"
    );
    // one total for every table, and each load has its own
    add(
        "INSERT INTO journal(profile_id, body, created_name, created) VALUES(77, ?1, 'x', 1)",
        &format!("\"{words}\""),
    )?;
    assert!(least(&case, 77)? - two >= words.len());
    assert_eq!(least(&case, 78)?, other);

    let today = day()?;
    let within = |most: usize| {
        case.store.read(|read| {
            Ok::<_, StoreError>(load_within(read, &case.ring, 77, today, &Zone::utc(), most))
        })
    };
    let refused = within(two)?.err();
    assert_eq!(refused, Some(LoadError::TooLarge));
    let said = format!("{0} {0:?}", LoadError::TooLarge);
    assert!(!said.contains("aaa"), "{said}");

    // counted as it is read: one that is no JSON at its end is too large before it is found to be none
    case.db
        .execute_batch("DELETE FROM followups; DELETE FROM journal;")?;
    add(followup, &format!("[{}", "0,".repeat(100_000)))?;
    assert_eq!(within(none + 200_000)?.err(), Some(LoadError::TooLarge));
    let got = within(MOST_BUILT)??;
    let (_, rows) = got.ok_or("no profile")?;
    assert_eq!(rows.unread.of("followups", "body"), 1);

    // a column that isn't JSON, and a mark of the app's own
    case.db.execute_batch("DELETE FROM followups")?;
    case.db.execute(
        "INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(77, ?1, 1, 1)",
        [case.sealed(&words)?],
    )?;
    assert!(least(&case, 77)? - none >= words.len());
    case.db
        .execute_batch("DELETE FROM doc_tags; DELETE FROM meta WHERE k = 'cycle_restored'")?;
    let marked = case.sealed(&format!("[{}0]", "0,".repeat(100_000)))?;
    case.db.execute(
        "INSERT INTO meta(k, v) VALUES('cycle_restored', ?1)",
        [marked],
    )?;
    assert!(least(&case, 77)? - none >= 100_000 * size_of::<Value>());
    Ok(())
}

#[test]
fn what_each_row_and_value_takes_is_in_the_total() -> Done {
    let case = case("sizes", "full")?;
    case.db
        .execute_batch("INSERT INTO profiles(id, name, created) VALUES(77, 'Made up', 1);")?;
    let none = least(&case, 77)?;
    // a column as it is gathered, before its row is made
    let column = size_of::<(Box<str>, Option<Value>)>();
    let followup =
        "INSERT INTO followups(profile_id, body, created_name, created) VALUES(77, ?1, 'x', 1)";
    let row = size_of::<FollowupRow>() + 9 * column;
    let result = "INSERT INTO results(profile_id, import_id, series_id, body) VALUES(77, 1, 1, ?1)";
    let held = size_of::<ResultRow>() + size_of::<ResultBody>() + 5 * column;
    let entry = size_of::<json::Key>() + size_of::<Value>();
    let items = format!("[{}0]", "0,".repeat(999));
    let keys: Vec<String> = (0..1000).map(|n| format!("\"{n:04}\":0")).collect();
    let long: Vec<String> = (0..100).map(|n| format!("\"{n:0100}\":0")).collect();
    // what each of 20 rows takes at the least
    let cases = [
        (followup, "\"\"".to_owned(), row),
        (result, "\"\"".to_owned(), held),
        (followup, items, row + 1000 * size_of::<Value>()),
        (
            followup,
            format!("{{{}}}", keys.join(",")),
            row + 1000 * entry,
        ),
        (
            followup,
            format!("{{{}}}", long.join(",")),
            row + 100 * (100 + entry),
        ),
        (followup, "9".repeat(4000), row + 4000),
    ];
    for (n, (sql, body, each)) in cases.into_iter().enumerate() {
        let body = case.sealed(&body)?;
        for _ in 0..20 {
            assert_eq!(case.db.execute(sql, [&body])?, 1);
        }
        let got = least(&case, 77)? - none;
        assert!(got >= 20 * each, "case {n}: {got}, {each}");
        case.db
            .execute_batch("DELETE FROM followups; DELETE FROM results WHERE profile_id = 77")?;
    }
    Ok(())
}

#[test]
fn a_lone_surrogate_is_counted_and_the_row_kept() -> Done {
    let case = case("mended", "full")?;
    let first = "(SELECT min(rowid) FROM events WHERE profile_id = 1)";
    case.db.execute(
        &format!("UPDATE events SET body = ?1 WHERE rowid = {first}"),
        [case.sealed(r#"{"title": "a \ud800 b"}"#)?],
    )?;
    // and in a text sealed inside a row set aside
    let inner = case.sealed(r#""\udc00""#)?;
    let first = "(SELECT min(rowid) FROM sync_removed)";
    case.db.execute_batch(&format!(
        "UPDATE sync_removed SET home_import = 1 WHERE rowid = {first}"
    ))?;
    let before_events = case.load(1)?.events.len();
    let row = case.sealed(&format!(r#"{{"body": "{inner}"}}"#))?;
    case.db.execute(
        &format!("UPDATE sync_removed SET \"row\" = ?1 WHERE rowid = {first}"),
        [row],
    )?;
    let got = case.load(1)?;
    assert_eq!(
        got.unread.iter().collect::<Vec<_>>(),
        [("events", "body", 1), ("sync_removed", "row", 1)]
    );
    assert_eq!(got.events.len(), before_events);
    let bodies = got.bodies()?;
    let body = &bodies.events.first().ok_or("no event")?.body;
    let title = match body {
        Value::Object(body) => body.get("title"),
        _ => None,
    };
    assert_eq!(title, Some(&Value::Str("a \u{fffd} b".into())));
    Ok(())
}

#[test]
fn a_stored_record_that_is_no_object_is_counted() -> Done {
    let case = case("no-object", "full")?;
    let events = "SELECT rowid FROM events WHERE profile_id = 1 ORDER BY rowid";
    let mut events = case.db.prepare(events)?;
    let ids = events.query_map([], |row| row.get::<_, i64>(0))?;
    let ids = ids.collect::<Result<Vec<_>, _>>()?;
    // one already counted for its mended text is counted once
    let bodies = ["[1]", "null", r#""x""#, "7", r#""\ud800""#, "{}"];
    assert!(ids.len() >= bodies.len());
    for (id, body) in ids.iter().zip(bodies) {
        case.db.execute(
            "UPDATE events SET body = ?1 WHERE rowid = ?2",
            params![case.sealed(body)?, id],
        )?;
    }
    let got = case.load(1)?;
    assert_eq!(
        got.unread.iter().collect::<Vec<_>>(),
        [("events", "body", 5)]
    );
    assert_eq!(got.events.len(), ids.len());
    Ok(())
}

#[test]
fn no_other_profile_s_row_is_read() -> Done {
    let case = case("others", "full")?;
    case.db
        .execute_batch("INSERT INTO profiles(id, name, created) VALUES(77, 'Made up', 1);")?;
    let nobodys = case.load(77)?;
    for &(table, _) in COLUMNS {
        let rows = nobodys.columns(table)?;
        match table {
            "profiles" => assert_eq!(rows.len(), 1),
            "settings" => assert!(
                nobodys
                    .settings
                    .iter()
                    .all(|s| s.profile_id.is_none() && s.user_id.is_none())
            ),
            "labmaps" => assert!(nobodys.labmaps.iter().all(|m| m.profile_id.is_none())),
            _ => assert!(rows.is_empty(), "{table}"),
        }
    }
    let (one, two) = (case.load(1)?, case.load(2)?);
    for (rows, own) in [(&one, 1), (&two, 2)] {
        for &(table, columns) in COLUMNS {
            if !columns.contains(&"profile_id") {
                continue;
            }
            for row in rows.columns(table)? {
                let of = row.iter().find(|(name, _)| &**name == "profile_id");
                let of = of.and_then(|(_, value)| value.clone());
                let shared = of.is_none() && matches!(table, "labmaps" | "settings");
                assert!(shared || of == Some(Value::Int(Int::Small(own))), "{table}");
            }
        }
    }
    // tables whose rows belong through another's
    let mine = case.numbers("SELECT id FROM uploads WHERE profile_id = 2")?;
    assert!(two.upload_files.iter().all(|f| mine.contains(&f.upload_id)));
    let mine = case.numbers("SELECT id FROM imports WHERE profile_id = 1")?;
    assert!(one.sync_changes.iter().all(|c| mine.contains(&c.import_id)));
    assert!(
        two.sync_changes
            .iter()
            .all(|c| !mine.contains(&c.import_id))
    );
    assert!(
        two.document_text
            .iter()
            .all(|t| { two.documents.iter().any(|d| d.id == t.doc_id) })
    );
    Ok(())
}

#[test]
fn rows_that_are_the_profile_s_by_another_way_come_too() -> Done {
    let case = case("another-way", "full")?;
    // an account that is no member and wrote a row, a map of no profile, a row set aside from another profile's import
    // that came from one of this one's, and a sealed column that holds an empty text
    case.db.execute_batch(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(41, 'made-up', 'x', 0), (42, 'another', 'x', 0),
             (43, 'member', 'x', 0);
         INSERT INTO memberships(user_id, profile_id, role) VALUES(43, 1, 'viewer');
         UPDATE journal SET created_by = 41 WHERE profile_id = 1;
         INSERT INTO labmaps(id, lookup, importer, source, created_name, created)
             VALUES(91, 'made up', '', '', '', 0);
         UPDATE imports SET note = '' WHERE profile_id = 1;",
    )?;
    case.db.execute(
        "INSERT INTO sync_removed(id, import_id, home_import, what, row)
             SELECT 92, (SELECT min(id) FROM imports WHERE profile_id = 2),
                    (SELECT min(id) FROM imports WHERE profile_id = 1), 'meta', ?1",
        [case.sealed("{}")?],
    )?;
    let rows = case.load(1)?;
    let users: Vec<i64> = rows.users.iter().map(|user| user.id).collect();
    assert!(users.contains(&41) && !users.contains(&42), "{users:?}");
    // a member who wrote nothing
    assert!(users.contains(&43), "{users:?}");
    assert!(rows.labmaps.iter().any(|map| map.id == 91));
    assert!(rows.sync_removed.iter().any(|row| row.id == 92));
    assert!(!rows.imports.is_empty());
    assert!(rows.imports.iter().all(|import| import.note.is_none()));
    assert_eq!(rows.unread.of("imports", "note"), 0);
    Ok(())
}

#[test]
fn only_a_profile_s_tables_are_given_and_no_secret_of_an_account() -> Done {
    let case = case("tables", "full")?;
    case.store.read(|read| {
        for table in [
            "sessions",
            "devices",
            "passkeys",
            "recovery_codes",
            "signin_failures",
            "oidc_identities",
            "meta",
            "smart_clients",
            "backup_runs",
            "offsite_copies",
            "offsite_runs",
            "update_runs",
            "sqlite_master",
            "nothing",
        ] {
            let asked = whole::of_profile(read, &case.ring, ProfileId(1), table, |_, _| {});
            assert_eq!(asked.err(), Some(StoreError::Constraint), "{table}");
        }
        let mut names = Vec::new();
        whole::of_profile(read, &case.ring, ProfileId(1), "users", |columns, _| {
            names = columns.to_vec();
        })?;
        assert_eq!(names, ["id", "username", "is_admin", "disabled", "created"]);
        let mut said = String::new();
        whole::of_profile(read, &case.ring, ProfileId(1), "events", |_, row| {
            said = format!("{row:?}");
        })?;
        assert!(said.starts_with("[Held, Held"), "{said}");
        Ok::<_, Box<dyn Error>>(())
    })
}

#[test]
fn a_cycle_deletion_still_owed_is_said_as_0_4_2_says_it() -> Done {
    let case = case("owed", "full")?;
    let note = |name: &str, value: Option<&str>| -> Done {
        case.db.execute("DELETE FROM meta WHERE k = ?1", [name])?;
        if let Some(value) = value {
            case.db.execute(
                "INSERT INTO meta(k, v) VALUES(?1, ?2)",
                params![name, value],
            )?;
        }
        Ok(())
    };
    let setting = |value: Option<&str>| -> Done {
        case.db
            .execute("DELETE FROM settings WHERE key = '_cycle'", [])?;
        if let Some(value) = value {
            case.db.execute(
                "INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_cycle', 1, ?1, 0)",
                [value],
            )?;
        }
        Ok(())
    };
    let owed = || -> Made<bool> { Ok(case.load(1)?.cycle_owed) };
    let sealed = |text: &str| case.sealed(text);
    let purge = sealed("{\"on\": false, \"purge\": true}")?;
    let kept = sealed("{\"on\": false, \"purge\": false}")?;
    assert!(!owed()?);

    for (held, says) in [
        ("[1, 2]", true),
        ("[2]", false),
        ("[\"1\"]", true),
        ("{\"1\": null}", true),
        ("{\"1\": [1, 2, 3], \"2\": null}", true),
        ("{\"2\": null}", false),
        ("{}", false),
    ] {
        note("cycle_owed", Some(&sealed(held)?))?;
        setting(Some(&purge))?;
        assert_eq!(owed()?, says, "{held}");
    }
    note("cycle_owed", None)?;
    for (held, says) in [("[1]", true), ("[2]", false)] {
        note("cycle_restored", Some(&sealed(held)?))?;
        assert_eq!(owed()?, says, "{held}");
    }
    note("cycle_restored", None)?;

    // a deletion's mark that covers no ids isn't one
    note("cycle_owed", Some(&sealed("{\"1\": 5}")?))?;
    setting(Some(&kept))?;
    assert!(!owed()?);
    note("cycle_owed", None)?;

    // the restore's note names its profiles by its keys, whatever they hold
    note("cycle_restored", Some(&sealed("{\"1\": 5}")?))?;
    setting(Some(&kept))?;
    assert!(owed()?);
    note("cycle_restored", None)?;

    // a note that holds nothing is as none
    note("cycle_owed", Some(""))?;
    setting(Some(&purge))?;
    assert!(!owed()?);
    note("cycle_owed", None)?;

    // a note that can't be read: what the profile's setting asks for is owed
    for name in ["cycle_owed", "cycle_restored"] {
        for broken in ["enc:1:AAAA", "not sealed", &sealed("5")?, &sealed("x")?] {
            note(name, Some(broken))?;
            setting(Some(&purge))?;
            assert!(owed()?, "{name} {broken}");
            setting(Some(&kept))?;
            assert!(!owed()?, "{name} {broken}");
            setting(None)?;
            assert!(!owed()?, "{name} {broken}");
            // a setting that can't be read is not taken as asking for nothing
            setting(Some("enc:1:AAAA"))?;
            assert!(owed()?, "{name} {broken}");
        }
        note(name, None)?;
    }
    Ok(())
}

fn read_all(files: &dyn Attached, file: &FileRef) -> Result<Vec<u8>, FileError> {
    let mut out = Vec::new();
    let read = files.open(file)?.read_to_end(&mut out);
    read.map_err(|_| FileError::Unreadable)?;
    Ok(out)
}

/// [`read_all`], its failure as a test's
fn bytes(files: &dyn Attached, file: &FileRef) -> Made<Vec<u8>> {
    read_all(files, file).map_err(|error| format!("{error:?}").into())
}

fn document(path: &Path) -> FileRef {
    FileRef::Document {
        path: path.to_string_lossy().into_owned().into(),
        part: None,
    }
}

#[test]
fn the_profile_s_files_open_and_no_others() -> Done {
    let case = case("files", "full")?;
    let data = &case.data;
    let own = data.join("profiles/1");
    let records = scratch("files-records")?;
    let sealed = |path: &Path, bytes: &[u8]| -> Done {
        if let Some(folder) = path.parent() {
            fs::create_dir_all(folder)?;
        }
        vault::stream::write_file(path, &case.ring, bytes)?;
        Ok(())
    };
    let plain = |path: &Path, bytes: &[u8]| -> Done {
        if let Some(folder) = path.parent() {
            fs::create_dir_all(folder)?;
        }
        fs::write(path, bytes)?;
        Ok(())
    };
    // longer than one piece
    let long: Vec<u8> = (0..3_000_000_u32).map(|n| n.to_le_bytes()[0]).collect();
    let outside = vec![records.clone(), data.join("absent")];
    let files = Files::new(Folder::new(data), &case.ring, 1, outside)
        .watch(data.join("watch/profiles/1/daily.json"));

    let upload = own.join("uploads/9/made");
    sealed(&upload, &long)?;
    let named = FileRef::Upload {
        upload: 9,
        file: "made".into(),
    };
    assert!(bytes(&files, &named)? == long);
    assert!(bytes(&files, &document(&upload))? == long);
    assert!(files.exists(&named) && files.same(&named, &document(&upload)));

    // the person's own export files are kept as they came, and an HTML one's parts beside it
    plain(&records.join("a/letter.html"), b"<p>made up</p>")?;
    plain(&records.join("a/pictures/x.png"), b"png")?;
    let letter = document(&records.join("a/letter.html"));
    assert_eq!(bytes(&files, &letter)?, b"<p>made up</p>");
    let part = FileRef::Document {
        path: records.join("a/letter.html").to_string_lossy().into(),
        part: Some("pictures/x.png".into()),
    };
    assert_eq!(bytes(&files, &part)?, b"png");
    assert!(!files.same(&letter, &part));

    // each kind of the app's own, at its place
    let places = [
        (
            FileRef::InsurancePhoto { file: "i".into() },
            own.join("insurance/i"),
        ),
        (
            FileRef::JournalPhoto { file: "j".into() },
            own.join("journal/j"),
        ),
        (FileRef::WatchOwn, own.join("watch/daily.json")),
        (FileRef::WatchSide, own.join("watch/apple-health.json")),
        (
            FileRef::WatchImport { import: Some(4) },
            own.join("watch/imports/4.json"),
        ),
        (
            FileRef::WatchImport { import: None },
            own.join("watch/imports/legacy.json"),
        ),
        (
            FileRef::CycleImport { import: 4 },
            own.join("watch/cycle/4.json"),
        ),
        (
            FileRef::CycleReceived,
            data.join("watch/profiles/1/cycle.json"),
        ),
        (
            FileRef::WatchFile {
                path: data
                    .join("watch/profiles/1/daily.json")
                    .to_string_lossy()
                    .into(),
            },
            data.join("watch/profiles/1/daily.json"),
        ),
    ];
    for (file, path) in &places {
        sealed(path, path.to_string_lossy().as_bytes())?;
        assert_eq!(
            bytes(&files, file)?,
            path.to_string_lossy().as_bytes(),
            "{}",
            path.display()
        );
        assert!(files.exists(file));
    }
    assert_eq!(files.list(Listing::CycleImports), Ok(vec!["4.json".into()]));
    fs::create_dir(own.join("watch/imports/folder"))?;
    let mut listed = files
        .list(Listing::WatchImports)
        .map_err(|_| "not listed")?;
    listed.sort();
    assert_eq!(listed, ["4.json".into(), Box::<str>::from("legacy.json")]);
    let empty = Files::new(Folder::new(data), &case.ring, 3, Vec::new());
    assert_eq!(empty.list(Listing::WatchImports), Ok(Vec::new()));
    assert_eq!(
        empty.open(&FileRef::CycleReceived).err(),
        Some(FileError::Missing)
    );

    // an ECG's wave beside the watch file where there is one, else in the profile's folder
    let watch_file: Box<str> = data
        .join("watch/profiles/1/daily.json")
        .to_string_lossy()
        .into();
    sealed(&own.join("watch/ecg/w.json.gz"), b"own")?;
    let wave = FileRef::Ecg {
        name: "w".into(),
        watch_file: Some(watch_file),
    };
    assert_eq!(bytes(&files, &wave)?, b"own");
    sealed(&data.join("watch/profiles/1/ecg/w.json.gz"), b"beside")?;
    assert_eq!(bytes(&files, &wave)?, b"beside");
    let wave = FileRef::Ecg {
        name: "w".into(),
        watch_file: None,
    };
    assert_eq!(bytes(&files, &wave)?, b"own");

    // not there
    let absent = document(&records.join("none"));
    assert_eq!(files.open(&absent).err(), Some(FileError::Missing));
    assert!(!files.exists(&absent));

    // what is not the profile's to open
    let elsewhere = scratch("files-elsewhere")?;
    plain(&elsewhere.join("secret"), b"secret")?;
    sealed(&data.join("profiles/2/uploads/9/theirs"), b"theirs")?;
    symlink(elsewhere.join("secret"), records.join("link"))?;
    symlink(data.join("profiles/2"), records.join("two"))?;
    symlink(data.join("profiles/2/uploads/9/theirs"), own.join("theirs"))?;
    // the app's own files are sealed
    plain(&own.join("journal/plain"), b"plain")?;
    let through = |path: PathBuf| document(&path);
    let mut refused = vec![
        through(elsewhere.join("secret")),
        through(records.join("link")),
        through(records.join("two/uploads/9/theirs")),
        through(data.join("profiles/2/uploads/9/theirs")),
        through(own.join("../2/uploads/9/theirs")),
        through(own.join("theirs")),
        through(data.join("sanguity.db")),
        through(records.clone()),
        through(own.join("journal/plain")),
        FileRef::Document {
            path: "a/letter.html".into(),
            part: None,
        },
        FileRef::JournalPhoto {
            file: "plain".into(),
        },
    ];
    for name in ["", ".", "..", "../../2/uploads/9/theirs", "a/b"] {
        refused.push(FileRef::JournalPhoto { file: name.into() });
        refused.push(FileRef::InsurancePhoto { file: name.into() });
        refused.push(FileRef::Upload {
            upload: 9,
            file: name.into(),
        });
        refused.push(FileRef::Ecg {
            name: format!("{name}/x").into(),
            watch_file: None,
        });
    }
    for part in ["../../x", "..", "", "a//b", "/etc/hostname"] {
        refused.push(FileRef::Document {
            path: records.join("a/letter.html").to_string_lossy().into(),
            part: Some(part.into()),
        });
    }
    for (n, file) in refused.iter().enumerate() {
        assert!(read_all(&files, file).is_err(), "case {n}");
    }
    // a folder is no file
    assert!(!files.exists(&document(&records.join("a"))));
    // a name with the other system's separator is none of a record's
    plain(&records.join("a/x\\y"), b"made up")?;
    let part = FileRef::Document {
        path: records.join("a/letter.html").to_string_lossy().into(),
        part: Some("x\\y".into()),
    };
    assert!(!files.exists(&part));
    // a row's path is a whole one, whatever folder the program runs in
    let up = "../".repeat(std::env::current_dir()?.components().count());
    let relative = format!("{up}{}", records.join("a/letter.html").display());
    assert!(Path::new(&relative).is_file());
    assert!(!files.exists(&document(Path::new(&relative))));
    // another profile's folder is not opened through a folder outside that holds the profiles
    let wide = Files::new(Folder::new(data), &case.ring, 1, vec![data.clone()]);
    let theirs = document(&data.join("profiles/2/uploads/9/theirs"));
    assert!(!wide.exists(&theirs));
    assert!(wide.exists(&named));

    // a damaged sealed file is not given as the bytes it holds
    let mut cut = fs::read(&upload)?;
    cut.truncate(cut.len() / 2);
    fs::write(&upload, cut)?;
    assert_eq!(read_all(&files, &named), Err(FileError::Unreadable));
    assert_eq!(format!("{files:?}"), "Files");
    Ok(())
}

#[test]
fn only_the_profile_s_own_receiver_files_open() -> Done {
    let case = case("receiver", "full")?;
    let data = &case.data;
    let folder = data.join("watch");
    // the first profile's summary is at the top of the receiver's folder, the others' below it
    let first = folder.join("daily.json");
    let second = folder.join("profiles/2/daily.json");
    let kept = |summary: &Path| -> Vec<PathBuf> {
        let beside = summary.parent().unwrap_or(summary);
        vec![
            summary.to_path_buf(),
            beside.join("cycle.json"),
            beside.join("ecg/w.json.gz"),
        ]
    };
    for path in kept(&first).iter().chain(&kept(&second)) {
        fs::create_dir_all(path.parent().ok_or("a folder")?)?;
        vault::stream::write_file(path, &case.ring, path.to_string_lossy().as_bytes())?;
    }
    let asked = |summary: &Path| -> Vec<FileRef> {
        let path: Box<str> = summary.to_string_lossy().into();
        vec![
            FileRef::WatchFile { path: path.clone() },
            FileRef::CycleReceived,
            FileRef::Ecg {
                name: "w".into(),
                watch_file: Some(path),
            },
        ]
    };
    for (profile, summary) in [(1, &first), (2, &second)] {
        let files = Files::new(Folder::new(data), &case.ring, profile, Vec::new())
            .watch(summary.to_path_buf());
        for (file, path) in asked(summary).iter().zip(kept(summary)) {
            assert_eq!(bytes(&files, file)?, path.to_string_lossy().as_bytes());
        }
        // no other kind of reference opens one
        for path in kept(summary) {
            assert!(!files.exists(&document(&path)), "{profile}");
            let part = FileRef::Document {
                path: path.to_string_lossy().into(),
                part: None,
            };
            assert!(!files.exists(&part));
        }
    }
    // a row that holds another profile's path
    let files = Files::new(Folder::new(data), &case.ring, 1, Vec::new()).watch(first.clone());
    let theirs = asked(&second);
    let [watch, _, wave] = theirs.as_slice() else {
        return Err("three".into());
    };
    assert_eq!(read_all(&files, watch), Err(FileError::Unreadable));
    assert_eq!(read_all(&files, wave), Err(FileError::Unreadable));
    for path in kept(&second) {
        assert!(!files.exists(&document(&path)));
        assert!(!files.exists(&FileRef::WatchFile {
            path: path.to_string_lossy().into()
        }));
    }
    // nor by a link among its own recordings
    symlink(
        folder.join("profiles/2/ecg/w.json.gz"),
        folder.join("ecg/link.json.gz"),
    )?;
    let link = FileRef::Ecg {
        name: "link".into(),
        watch_file: Some(first.to_string_lossy().into()),
    };
    assert_eq!(read_all(&files, &link), Err(FileError::Unreadable));
    // with no summary named, nothing of the receiver's is read
    let none = Files::new(Folder::new(data), &case.ring, 1, Vec::new());
    for file in asked(&first) {
        assert!(!none.exists(&file));
    }
    Ok(())
}
