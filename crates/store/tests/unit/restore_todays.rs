//! Today's folder made up from a recorded restore: the backup's own database, changed, in the place of the data
//! folder's, and the rows of a database read as the recorder reads them

use std::collections::BTreeMap;
use std::fs;
use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};

use flate2::Compression;
use flate2::read::MultiGzDecoder;
use flate2::write::GzEncoder;
use pycompat::json::{self, Key, Object, Style, Value};
use rusqlite::types::{FromSql, Value as Cell};
use rusqlite::{Connection, params_from_iter};
use sha2::{Digest, Sha256};
use vault::key::Keyring;
use vault::manifest::mark;
use vault::seal::{FIELD, open_field, seal_field};

use crate::backup::Now;
use crate::backup::manifest::manifest_digest;
use crate::backup::read::{Limits, verify};
use crate::error::StoreError;
use crate::files::Folder;
use crate::lock;
use crate::restore::RestoreError;
use crate::restore::kit::{Done, Made, empty, recorded, unpacked};
use crate::restore::swap::{How, Prepared, Restored, prepare};

const NAME: &str = "sanguity-backup-20261115-120000.tar.gz";
const DB: &str = "sanguity.db";
pub const NOW: Now = Now {
    at: 1_794_744_000,
    offset: 0,
};

fn parsed(text: &str) -> Made<Value> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

type Members = Vec<(String, Vec<u8>)>;

fn members(path: &Path) -> Made<Members> {
    let mut found = Members::new();
    let mut tar = tar::Archive::new(MultiGzDecoder::new(fs::File::open(path)?));
    for entry in tar.entries()? {
        let mut entry = entry?;
        let name = String::from_utf8(entry.path_bytes().into_owned())?;
        let mut bytes = Vec::new();
        entry.read_to_end(&mut bytes)?;
        found.push((name, bytes));
    }
    Ok(found)
}

fn member<'a>(files: &'a mut Members, name: &str) -> Made<&'a mut Vec<u8>> {
    let found = files.iter_mut().find(|one| one.0 == name);
    Ok(&mut found.ok_or("no such member")?.1)
}

fn packed(path: &Path, files: &Members) -> Done {
    let mut tar = tar::Builder::new(GzEncoder::new(fs::File::create(path)?, Compression::fast()));
    for (name, bytes) in files {
        let mut header = tar::Header::new_gnu();
        header.set_size(bytes.len() as u64);
        header.set_mode(0o600);
        tar.append_data(&mut header, name, bytes.as_slice())?;
    }
    tar.into_inner()?.finish()?.flush()?;
    Ok(())
}

pub struct Case {
    pub root: PathBuf,
    ring: Keyring,
}

pub fn count(db: &Connection, sql: &str) -> Made<i64> {
    one(db, sql)
}

pub fn one<T: FromSql>(db: &Connection, sql: &str) -> Made<T> {
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

impl Case {
    /// The folder the recorded restores began with, its key and the backup they put over it, with the backup's own
    /// database as today's
    pub fn new(test: &str) -> Made<Self> {
        let root = empty(&format!("access/{test}"))?;
        unpacked(&root, "restores/folder.tar.gz")?;
        fs::copy(recorded("key"), root.join("key"))?;
        fs::copy(
            recorded(&format!("restores/backup/{NAME}")),
            root.join(NAME),
        )?;
        let ring = Keyring::parse(&fs::read(root.join("key"))?)?;
        let case = Self { root, ring };
        // 0.4.2's, with the mark that this program would have given it
        case.remade(|_, _| Ok(()))?;
        case.todays_from_backup()?;
        Ok(case)
    }

    /// Puts the database of the backup as it is now in the place of today's
    fn todays_from_backup(&self) -> Done {
        let mut found = members(&self.root.join(NAME))?;
        for name in ["sanguity.db-wal", "sanguity.db-shm"] {
            let path = self.root.join("data").join(name);
            if path.exists() {
                fs::remove_file(path)?;
            }
        }
        let database = member(&mut found, DB)?;
        fs::write(self.root.join("data").join(DB), &database)?;
        fs::write(self.root.join("backed.db"), &database)?;
        Ok(())
    }

    /// The backup made over, and sealed again
    fn remade(&self, change: impl FnOnce(&mut Members, &mut Object) -> Done) -> Done {
        self.written_again(true, change)
    }

    /// The backup without its mark, sealed again
    pub fn unmarked(&self) -> Done {
        self.written_again(false, |_, _| Ok(()))
    }

    fn written_again(
        &self,
        marked: bool,
        change: impl FnOnce(&mut Members, &mut Object) -> Done,
    ) -> Done {
        let path = self.root.join(NAME);
        let mut files = members(&path)?;
        let said = member(&mut files, "manifest.json")?.clone();
        files.retain(|one| one.0 != "manifest.json");
        let Value::Object(mut said) = parsed(std::str::from_utf8(&said)?)? else {
            return Err("no manifest".into());
        };
        change(&mut files, &mut said)?;
        let digests = files.iter().map(|(name, bytes)| {
            let sha = Sha256::digest(bytes);
            let sha: String = sha.iter().map(|byte| format!("{byte:02x}")).collect();
            (Key::from(name.clone()), Value::Str(sha))
        });
        said.insert("files", Value::Object(digests.collect()));
        said.remove("seal");
        said.remove("mark");
        if marked {
            let digest = manifest_digest(&Value::Object(said.clone()));
            let mut bytes = [0; 32];
            for (at, byte) in bytes.iter_mut().enumerate() {
                let pair = digest.get(2 * at..2 * at + 2).ok_or("short")?;
                *byte = u8::from_str_radix(pair, 16)?;
            }
            said.insert("mark", Value::Str(mark(&self.ring, &bytes)));
        }
        let digest = manifest_digest(&Value::Object(said.clone()));
        said.insert("seal", Value::Str(self.sealed(&digest)?));
        files.push((
            "manifest.json".to_owned(),
            written(Value::Object(said)).into_bytes(),
        ));
        packed(&path, &files)
    }

    pub fn ring(&self) -> &Keyring {
        &self.ring
    }

    pub fn backed(&self) -> Made<Connection> {
        Ok(Connection::open(self.root.join("backed.db"))?)
    }

    /// Changes today's database, as the app would: what a row takes with it goes too
    pub fn today(&self, sql: &str) -> Done {
        let db = Connection::open(self.root.join("data").join(DB))?;
        db.execute_batch("PRAGMA foreign_keys = ON")?;
        db.execute_batch(sql)?;
        Ok(())
    }

    /// Puts a file of its own in the backup
    pub fn backup_with(&self, name: &str, bytes: &[u8]) -> Done {
        self.remade(|files, _| {
            files.insert(0, (name.to_owned(), bytes.to_vec()));
            Ok(())
        })
    }

    /// Changes the backup's database, and so today's
    pub fn backup_changed(&self, sql: &str) -> Done {
        let inside = self.root.join("inside.db");
        self.remade(|files, _| {
            fs::write(&inside, member(files, DB)?.as_slice())?;
            Connection::open(&inside)?.execute_batch(sql)?;
            *member(files, DB)? = fs::read(&inside)?;
            Ok(())
        })?;
        self.todays_from_backup()
    }

    /// Makes the restore ready and does `then` with it
    pub fn ready<T>(
        &self,
        how: How,
        then: impl FnOnce(Prepared<'_>) -> T,
    ) -> Made<Result<T, RestoreError>> {
        let data = self.root.join("data");
        let lock = lock::take(&data).map_err(StoreError::from)?;
        let backup = verify(&self.root.join(NAME), &self.ring, &Limits::server())?;
        let ready = prepare(&lock, &Folder::new(&data), None, backup, how, NOW);
        Ok(ready.map(then))
    }

    /// Makes the restore ready, does `between`, and restores
    pub fn restore_after(
        &self,
        how: How,
        between: impl FnOnce() -> Done,
    ) -> Made<Result<Restored, RestoreError>> {
        let done = self.ready(how, |ready| -> Made<Result<Restored, RestoreError>> {
            between()?;
            Ok(ready
                .told()
                .swap()
                .and_then(|swapped| swapped.finish(|_, _| Ok(()))))
        })?;
        done?
    }

    /// Gives the keys an older one besides, which is returned to seal with
    pub fn older_key(&mut self) -> Made<Keyring> {
        let old = "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE=\n";
        let mut keys = fs::read_to_string(self.root.join("key"))?;
        keys.push_str(old);
        self.ring = Keyring::parse(keys.as_bytes())?;
        Ok(Keyring::parse(old.as_bytes())?)
    }

    /// The backup made by an update that is under way, in its database and in today's
    pub fn updating(&self) -> Done {
        self.backup_changed(&format!(
            "UPDATE update_runs SET state = 'backing_up', finished = NULL, backup = '{NAME}'"
        ))
    }

    /// Takes what the backup has of the receiver's out of it
    pub fn backup_without_watch(&self) -> Done {
        self.remade(|files, said| {
            files.retain(|one| !one.0.starts_with("watch/"));
            said.insert("watch", Value::Object(Object::new()));
            Ok(())
        })
    }

    pub fn no_database(&self) -> Done {
        fs::remove_file(self.root.join("data").join(DB))?;
        Ok(())
    }

    pub fn sealed(&self, text: &str) -> Made<String> {
        Ok(seal_field(self.ring.current(), text)?)
    }

    pub fn opened(&self, stored: &str) -> Made<String> {
        Ok(open_field(&self.ring, stored)?.to_string())
    }

    pub fn run(&self) -> Result<Restored, RestoreError> {
        self.restore(How::KeepAccess)
    }

    pub fn restore(&self, how: How) -> Result<Restored, RestoreError> {
        let data = self.root.join("data");
        let lock = lock::take(&data).map_err(StoreError::from)?;
        let backup = verify(&self.root.join(NAME), &self.ring, &Limits::server())?;
        let ready = prepare(&lock, &Folder::new(&data), None, backup, how, NOW)?;
        // the way back takes a backup that is confirmed, which needs no telling
        let ready = match how {
            How::Rollback => ready,
            How::KeepAccess => ready.told(),
        };
        ready.swap()?.finish(|_, _| Ok(()))
    }

    /// Restores, and gives the database that is there afterwards
    pub fn restored(&self) -> Made<(Connection, Restored)> {
        let done = self.run()?;
        let db = Connection::open(self.root.join("data").join(DB))?;
        Ok((db, done))
    }

    /// The receiver's note of the last restore
    pub fn handed(&self) -> Made<String> {
        let data = self.root.join("data");
        let folder = fs::read_dir(&data)?
            .filter_map(Result::ok)
            .map(|entry| entry.path())
            .find(|path| path.to_string_lossy().contains("watch-restored-"))
            .ok_or("nothing for the receiver")?;
        Ok(fs::read_to_string(folder.join("restore.json"))?)
    }
}

// ---------------------------------------------------------------- the recorder's rows

/// A table's rows by the recorder's key, each its columns' values as canonical JSON
type Rows = BTreeMap<String, BTreeMap<String, String>>;
type Tables = BTreeMap<String, Rows>;

fn written(value: Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(&value, style)
}

/// A value with the JSON its texts hold read out of them
fn opened(value: Value) -> Value {
    match value {
        Value::Str(text) => match parsed(text.as_str()) {
            Ok(inner @ (Value::Object(_) | Value::Array(_)))
                if text.as_str().starts_with(['{', '[']) =>
            {
                opened(inner)
            }
            _ => Value::Str(text),
        },
        Value::Array(all) => Value::Array(all.into_iter().map(opened).collect()),
        Value::Object(all) => {
            let mut to = Object::new();
            for (key, value) in all.iter() {
                to.insert(key.clone(), opened(value.clone()));
            }
            Value::Object(to)
        }
        other => other,
    }
}

fn canonical(case: &Case, cell: Cell) -> Made<String> {
    let value = match cell {
        Cell::Null => Value::Null,
        Cell::Integer(number) => return Ok(number.to_string()),
        Cell::Real(number) => return Ok(number.to_string()),
        Cell::Blob(_) => return Ok("bytes".to_owned()),
        Cell::Text(text) if text.starts_with(FIELD) => Value::Str(case.opened(&text)?),
        Cell::Text(text) => Value::Str(text),
    };
    Ok(written(opened(value)))
}

/// The columns a table's rows are keyed by, in their order
fn keys_of(db: &Connection, table: &str) -> Made<Vec<String>> {
    let mut found: Vec<(i64, String)> = db
        .prepare(&format!("PRAGMA table_info(\"{table}\")"))?
        .query_map([], |row| Ok((row.get(5)?, row.get(1)?)))?
        .collect::<Result<_, _>>()?;
    found.retain(|(at, _)| *at > 0);
    found.sort();
    Ok(found.into_iter().map(|(_, name)| name).collect())
}

fn read(case: &Case, db: &Connection) -> Made<Tables> {
    let names: Vec<String> = db
        .prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")?
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    let mut tables = Tables::new();
    for table in names {
        let keys = keys_of(db, &table)?;
        let mut statement = db.prepare(&format!("SELECT * FROM \"{table}\" ORDER BY rowid"))?;
        let columns: Vec<String> = statement.column_names().map(str::to_owned).collect();
        let mut found = statement.query([])?;
        let mut rows = Rows::new();
        while let Some(row) = found.next()? {
            let mut values = BTreeMap::new();
            for (at, column) in columns.iter().enumerate() {
                values.insert(column.clone(), canonical(case, row.get(at)?)?);
            }
            let said: Vec<String> = keys
                .iter()
                .map(|key| row.get(key.as_str()).map(|cell| plain(&cell)))
                .collect::<Result<_, _>>()?;
            let key = match said.is_empty() {
                true => (rows.len() + 1).to_string(),
                false => said.join("|"),
            };
            rows.insert(key, values);
        }
        tables.insert(table, rows);
    }
    Ok(tables)
}

fn plain(cell: &Cell) -> String {
    match cell {
        Cell::Integer(number) => number.to_string(),
        Cell::Text(text) => text.clone(),
        _ => String::new(),
    }
}

fn object(value: Option<&Value>) -> Made<&Object> {
    match value {
        Some(Value::Object(object)) => Ok(object),
        _ => Err("not an object".into()),
    }
}

fn list(value: Option<&Value>) -> Made<&[Value]> {
    match value {
        Some(Value::Array(all)) => Ok(all),
        _ => Err("not a list".into()),
    }
}

fn said(value: &Value) -> Made<&str> {
    match value {
        Value::Str(text) => Ok(text.as_str()),
        _ => Err("not a text".into()),
    }
}

/// A recorded change of the tables
fn patched(mut tables: Tables, changes: &Object) -> Made<Tables> {
    for (table, change) in changes.iter() {
        let table = table.as_str();
        let rows = tables.entry(table.to_owned()).or_default();
        let change = object(Some(change))?;
        for key in list(change.get("removed"))? {
            rows.remove(said(key)?);
        }
        for row in list(change.get("rows"))? {
            let row = object(Some(row))?;
            let key = said(row.get("key").ok_or("no key")?)?.to_owned();
            let mut values = BTreeMap::new();
            for (column, value) in object(row.get("values"))?.iter() {
                let value = match value {
                    // the record holds what this column's JSON says, the database the text of it
                    Value::Str(_) if table == "settings" && column.as_str() == "value" => {
                        written(Value::Str(written(value.clone())))
                    }
                    Value::Str(_) | Value::Array(_) | Value::Object(_) | Value::Null => {
                        written(opened(value.clone()))
                    }
                    other => written(other.clone()),
                };
                values.insert(column.as_str().to_owned(), value);
            }
            rows.insert(key, values);
        }
    }
    Ok(tables)
}

/// Makes a database hold the rows of `change`, sealing what the record says is sealed
fn apply(case: &Case, db: &Connection, changes: &Object) -> Done {
    db.execute_batch("PRAGMA foreign_keys = OFF")?;
    for (table, change) in changes.iter() {
        let table = table.as_str();
        let keys = keys_of(db, table)?;
        let change = object(Some(change))?;
        let find = |key: &str| -> Made<Option<i64>> {
            if keys.is_empty() {
                let at = key.parse::<i64>()? - 1;
                let sql =
                    format!("SELECT rowid FROM \"{table}\" ORDER BY rowid LIMIT 1 OFFSET {at}");
                return Ok(db.query_row(&sql, [], |row| row.get(0)).ok());
            }
            let held: Vec<String> = keys.iter().map(|key| format!("\"{key}\"")).collect();
            let held = held.join(" || '|' || ");
            let sql = format!("SELECT rowid FROM \"{table}\" WHERE CAST({held} AS TEXT) = ?1");
            Ok(db.query_row(&sql, [key], |row| row.get(0)).ok())
        };
        // found before any goes, so that a place counts the rows there were
        let gone: Vec<Option<i64>> = list(change.get("removed"))?
            .iter()
            .map(|key| find(said(key)?))
            .collect::<Made<_>>()?;
        for row in list(change.get("rows"))? {
            let row = object(Some(row))?;
            let at = find(said(row.get("key").ok_or("no key")?)?)?;
            let sealed: Vec<&str> = list(row.get("sealed"))?
                .iter()
                .map(said)
                .collect::<Made<_>>()?;
            let (mut columns, mut values) = (Vec::new(), Vec::new());
            for (column, value) in object(row.get("values"))?.iter() {
                let column = column.as_str();
                let text = |value: &Value| match value {
                    Value::Str(text) => text.as_str().to_owned(),
                    other => written(other.clone()),
                };
                let cell = match value {
                    Value::Null => Cell::Null,
                    value if sealed.contains(&column) => Cell::Text(case.sealed(&text(value))?),
                    Value::Str(_) | Value::Array(_) | Value::Object(_) => Cell::Text(text(value)),
                    other => Cell::Integer(written(other.clone()).parse()?),
                };
                columns.push(format!("\"{column}\""));
                values.push(cell);
            }
            let marks = vec!["?"; values.len()].join(", ");
            let columns = columns.join(", ");
            let sql = match at {
                Some(at) => {
                    format!("UPDATE \"{table}\" SET ({columns}) = ({marks}) WHERE rowid = {at}")
                }
                None => format!("INSERT INTO \"{table}\"({columns}) VALUES ({marks})"),
            };
            db.execute(&sql, params_from_iter(values))?;
        }
        for at in gone.into_iter().flatten() {
            db.execute(&format!("DELETE FROM \"{table}\" WHERE rowid = ?1"), [at])?;
        }
    }
    Ok(())
}

/// `sqlite_sequence` by its names, as its rows have no order that matters
fn counted(mut tables: Tables) -> Tables {
    if let Some(rows) = tables.remove("sqlite_sequence") {
        let rows = rows
            .into_values()
            .map(|values| (values.get("name").cloned().unwrap_or_default(), values))
            .collect();
        tables.insert("sqlite_sequence".to_owned(), rows);
    }
    tables.retain(|_, rows| !rows.is_empty());
    tables
}

/// What is recorded of a restore
pub fn record(name: &str) -> Made<Object> {
    let text = fs::read_to_string(recorded("restores.json"))?;
    let whole = parsed(&text)?;
    let cases = object(object(Some(&whole))?.get("restores"))?;
    Ok(object(cases.get(name))?.clone())
}

/// The recorded restore `name`, over today's folder made as it was recorded: the same rows, but for what is Rust's own
pub fn recorded_case(name: &str) -> Done {
    let case = Case::new(&format!("recorded_{name}"))?;
    let record = record(name)?;
    let back = name == "rollback";
    if back {
        case.updating()?;
    }
    let backed = read(&case, &case.backed()?)?;
    let today = match record.get("today") {
        Some(Value::Object(changes)) => Some(changes.clone()),
        _ => None,
    };
    match (name, &today) {
        ("none" | "unreadable", _) => {
            case.no_database()?;
            if name == "unreadable" {
                fs::write(
                    case.root.join("data").join(DB),
                    b"not a database\n".repeat(64),
                )?;
            }
        }
        (_, Some(changes)) => {
            let db = Connection::open(case.root.join("data").join(DB))?;
            apply(&case, &db, changes)?;
            let want = patched(backed.clone(), changes)?;
            same(
                &counted(read(&case, &db)?),
                &counted(want),
                "today's as made",
            )?;
        }
        _ => return Err("nothing recorded of today".into()),
    }
    let done = case.restore(match back {
        true => How::Rollback,
        false => How::KeepAccess,
    })?;
    let left_out = match name {
        // today's lines can't be counted
        "unreadable" | "other" => None,
        // after a profile was deleted, today's line of that has a number the backup gave another line
        "deleted" => Some(1),
        _ => Some(0),
    };
    assert_eq!(done.facts.left_out, left_out);
    let carried = match record.get("access") {
        Some(access) => object(Some(access))?
            .get("carried")
            .map(|v| written(v.clone())),
        None => None,
    };
    assert_eq!(
        done.facts.carried.to_string(),
        carried.unwrap_or("0".to_owned())
    );
    let run = match record.get("rollback") {
        Some(Value::Str(run)) => Some(run.as_str()),
        _ => None,
    };
    assert_eq!(done.facts.run.as_ref().map(|run| run.as_str()), run);
    let db = Connection::open(case.root.join("data").join(DB))?;
    let mut got = counted(read(&case, &db)?);

    let mut want = patched(backed.clone(), object(record.get("result"))?)?;
    // 0.4.2 writes its line of the restore into the database, which here is the caller's to write
    if let Some(activity) = want.get_mut("activity") {
        activity.retain(|_, row| {
            !(row
                .get("action")
                .is_some_and(|action| action == "\"backup.restore\"")
                && row
                    .get("actor")
                    .is_some_and(|actor| actor == "\"command line\""))
        });
    }
    // Rust keeps the row that says the database needs nothing more done to it
    if let Some(ready) = backed
        .get("meta")
        .and_then(|meta| meta.get("ready_for_0.5.0"))
    {
        want.entry("meta".to_owned())
            .or_default()
            .insert("ready_for_0.5.0".to_owned(), ready.clone());
    }
    let want = counted(want);
    // the note of the cycle records to go is deleted by 0.4.2 once they are, and here by the caller
    if let Some(meta) = got.get_mut("meta")
        && !done.facts.cycle.is_empty()
    {
        meta.remove("cycle_restored");
    }
    same(&got, &want, name)?;

    let access = object(record.get("access"))?;
    let facts = &done.facts;
    assert_eq!(Some(&Value::Bool(facts.kept)), access.get("kept"));
    let why = match access.get("why") {
        Some(Value::Null) => None,
        Some(value) => Some(said(value)?),
        None => return Err("no why".into()),
    };
    let ours = facts.why.map(|why| match why {
        crate::restore::access::Why::NoDatabase => "none",
        crate::restore::access::Why::Unreadable => "unreadable",
        crate::restore::access::Why::AnotherInstall => "other",
    });
    assert_eq!(ours, why);
    let number = |value: Option<&Value>| value.map(|v| written(v.clone()));
    assert_eq!(
        Some(facts.sessions.to_string()),
        number(access.get("sessions"))
    );
    assert_eq!(
        Some(&Value::Bool(facts.offsite_phrase)),
        access.get("offsite_phrase")
    );
    let named = |all: &[crate::restore::access::Profile]| -> String {
        let all = all.iter().map(|profile| {
            Value::Array(vec![
                parsed(&profile.id.to_string()).unwrap_or(Value::Null),
                Value::Str(profile.name.as_str().into()),
            ])
        });
        written(Value::Array(all.collect()))
    };
    assert_eq!(Some(named(&facts.back)), number(access.get("back")));
    assert_eq!(Some(named(&facts.gone)), number(access.get("gone")));
    let others = list(access.get("other"))?;
    assert_eq!(facts.other.len(), others.len());
    for ((was, is), recorded) in facts.other.iter().zip(others) {
        let ids = parsed(&was.id.to_string())?;
        let want = Value::Array(vec![
            ids,
            Value::Str(was.name.as_str().into()),
            Value::Str(is.name.as_str().into()),
        ]);
        assert_eq!(written(want), written(recorded.clone()));
    }
    assert_eq!(
        list(access.get("settings"))?.is_empty(),
        facts.taken.settings.is_empty()
    );
    Ok(())
}

fn same(got: &Tables, want: &Tables, what: &str) -> Done {
    let mut wrong = Vec::new();
    let tables: std::collections::BTreeSet<&String> = got.keys().chain(want.keys()).collect();
    let none = Rows::new();
    for table in tables {
        let (got, want) = (
            got.get(table).unwrap_or(&none),
            want.get(table).unwrap_or(&none),
        );
        let keys: std::collections::BTreeSet<&String> = got.keys().chain(want.keys()).collect();
        for key in keys {
            if got.get(key) != want.get(key) {
                wrong.push(format!(
                    "{table} {key}: {:?} not {:?}",
                    got.get(key),
                    want.get(key)
                ));
            }
        }
    }
    if wrong.is_empty() {
        return Ok(());
    }
    Err(format!("{what}: {}", wrong.join("\n")).into())
}

#[test]
fn a_change_of_todays_leaves_the_backups_database() -> Done {
    let case = Case::new("todays")?;
    let ask = "select count(*) from profiles";
    let todays = || count(&Connection::open(case.root.join("data").join(DB))?, ask);
    let before = todays()?;
    assert!(before > 0);
    assert_eq!(count(&case.backed()?, ask)?, before);
    case.today("delete from profiles")?;
    assert_eq!(todays()?, 0);
    assert_eq!(count(&case.backed()?, ask)?, before);
    Ok(())
}
