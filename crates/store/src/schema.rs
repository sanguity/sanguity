//! The tables, the final text of 0.4.2's schema, and what a database lacks or has besides

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::sync::OnceLock;

use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension, Transaction, TransactionBehavior, ffi, params};

use crate::error::{Missing, StoreError};
use crate::tx::Read;

/// The schema version of 0.4.2, the only one opened
pub const VERSION: i64 = 78;

/// The statements that make the tables, written by tools/store_schema.py
const SCHEMA: &str = include_str!("schema.sql");

/// Bytes of a CREATE statement read at most: the longest of the schema's own has a few thousand
const LONGEST: i64 = 1 << 16;

/// A version number, X.Y.Z
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version {
    major: u32,
    minor: u32,
    patch: u32,
}

impl Version {
    /// The first version that says a folder is settled
    pub const FIRST: Self = Self::new(0, 4, 2);

    pub const fn new(major: u32, minor: u32, patch: u32) -> Self {
        Self {
            major,
            minor,
            patch,
        }
    }

    /// X.Y.Z, each of one to nine ASCII digits, and nothing else
    pub fn parse(text: &str) -> Option<Self> {
        let mut parts = text.split('.').map(|part| {
            let digits = (1..=9).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit());
            part.parse().ok().filter(|_| digits)
        });
        let version = Self::new(parts.next()??, parts.next()??, parts.next()??);
        parts.next().is_none().then_some(version)
    }
}

impl fmt::Display for Version {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}.{}.{}", self.major, self.minor, self.patch)
    }
}

/// Who asks about a database: a phone also asks that nothing is lacking
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Strictness {
    Server,
    Phone,
}

/// How a database's tables, indexes, triggers and views differ from a new one's. The names are the schema's own:
/// what the database calls anything else is only counted
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Foreign {
    /// Objects a new database has none of
    pub added: u64,
    /// Objects of a new database's names that are written another way
    pub changed: Vec<&'static str>,
    /// Objects a new database has and this one has not: asked for on a phone alone
    pub lacking: Vec<&'static str>,
}

/// What a CREATE statement makes, however it is written: its words, signs and texts without the comments and spaces,
/// which SQLite keeps as they were typed. 0.4.2's `backup.layout`, over bytes: whatever isn't ASCII is part of a word
pub fn layout(sql: &[u8]) -> Vec<u8> {
    let mut words: Vec<Vec<u8>> = Vec::new();
    let mut rest = sql;
    // false once a `[` was searched to the end for its `]`: looked for from each `[`, that takes the square of
    // the length. A quote or comment left open is searched to the end a fixed number of times
    let mut bracket_closes = true;
    while let Some(&first) = rest.first() {
        let (length, kept) = next_word(first, rest, &mut bracket_closes);
        let (word, after) = rest.split_at_checked(length).unwrap_or((rest, &[]));
        rest = after;
        if !kept {
            continue;
        }
        // the quotes round a table's or an index's name, which SQLite writes itself as it renames one. 0.4.2 also
        // takes them off letters and digits outside ASCII; no name of the schema's has one, so no answer differs
        let names = words.last().is_some_and(|last| {
            matches!(last.as_slice(), b"table" | b"index" | b"references" | b"on")
        });
        let bare = word
            .strip_prefix(b"\"")
            .and_then(|w| w.strip_suffix(b"\""))
            .filter(|w| {
                names && !w.is_empty() && w.iter().all(|&b| b.is_ascii_alphanumeric() || b == b'_')
            });
        let word = bare.unwrap_or(word);
        let quoted = matches!(word.first(), Some(b'\'' | b'"' | b'`' | b'['));
        words.push(if word.is_ascii() && !quoted {
            word.to_ascii_lowercase()
        } else {
            word.to_vec()
        });
    }
    words.join(&b' ')
}

/// A byte of a word: what isn't ASCII is one, as SQLite tells words apart
fn is_word(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'$') || !byte.is_ascii()
}

/// How long what `sql` starts with is, `first` being its first byte, and whether it says anything (a space or a
/// comment doesn't)
fn next_word(first: u8, sql: &[u8], bracket_closes: &mut bool) -> (usize, bool) {
    let space = |b: &u8| matches!(b, b' ' | b'\t' | b'\n' | b'\x0c' | b'\r');
    let after = |from: usize| sql.get(from..).unwrap_or_default();
    let run = |of: &dyn Fn(&u8) -> bool| sql.iter().take_while(|&b| of(b)).count();
    match (first, sql.get(1)) {
        (b'-', Some(b'-')) => (run(&|&b| b != b'\n'), false),
        (b'/', Some(b'*')) => {
            let end = after(2).windows(2).position(|two| two == b"*/");
            (end.map_or(sql.len(), |at| at + 4), false)
        }
        (b'\'' | b'"' | b'`', _) => (quoted(first, sql), true),
        (b'[', _) => {
            let end = bracket_closes
                .then(|| after(1).iter().position(|&b| b == b']'))
                .flatten();
            *bracket_closes = end.is_some();
            (end.map_or(1, |at| at + 2), true)
        }
        _ if space(&first) => (run(&space), false),
        _ if is_word(first) => (run(&|&b| is_word(b)), true),
        _ => (1, true),
    }
}

/// The length of the text or name in `quote`s that `sql` starts with, a doubled quote being part of it. One never
/// closed ends at the last quote that can end it, else is the one sign
fn quoted(quote: u8, sql: &[u8]) -> usize {
    let mut at = 1;
    let mut could_end = None;
    while let Some(found) = sql
        .get(at..)
        .and_then(|rest| rest.iter().position(|&b| b == quote))
    {
        let end = at + found + 1;
        if sql.get(end) != Some(&quote) {
            return end;
        }
        could_end = Some(end);
        at = end + 1;
    }
    could_end.unwrap_or(1)
}

/// Makes a new install's database in `db`, which is empty, in one transaction: the tables, and the marks in `meta`
/// that a first start of 0.4.2 leaves, so that neither program finds a repair to do. `now` is in seconds, `by` the
/// version that makes it
pub(crate) fn create(db: &Connection, now: i64, by: &Version) -> Result<(), StoreError> {
    // dropped before it is committed, it is rolled back
    let making = Transaction::new_unchecked(db, TransactionBehavior::Immediate)?;
    let version: i64 = making.query_row("PRAGMA user_version", [], |row| row.get(0))?;
    let held: i64 = making.query_row("SELECT COUNT(*) FROM sqlite_master", [], |row| row.get(0))?;
    if version != 0 || held != 0 {
        return Err(StoreError::Sql {
            code: ffi::SQLITE_ERROR,
        });
    }
    making.execute_batch(SCHEMA)?;
    // a version older than the first reads as not settled: 0.4.2 writes the first for one too
    let by = (*by).max(Version::FIRST);
    let taken =
        format!(r#"{{"at": {now}, "names": [], "shown": true, "adjusted": {{}}, "seen": {{}}}}"#);
    let ready = format!(
        r#"{{"schema": {VERSION}, "owed": [], "left": {{}}, "background": {{"documents": 0}}, "by": "{by}"}}"#
    );
    for (key, value) in [
        ("connected_sources.kept", "1"),
        ("labNicknames.kept", "1"),
        ("lab_edges_kept", "1"),
        ("labmaps_rev", "1"),
        ("med_keys_1191", "done"),
        ("milestones_migrated", now.to_string().as_str()),
        ("settings.taken_from_environment", taken.as_str()),
        ("uploads_health_stripped_3", "0:0"),
        ("watch.typed", "1"),
        ("ready_for_0.5.0", ready.as_str()),
    ] {
        making.execute("INSERT INTO meta(k, v) VALUES(?1, ?2)", params![key, value])?;
    }
    making.pragma_update(None, "user_version", VERSION)?;
    making.commit()?;
    Ok(())
}

/// One object of a new database
struct Object {
    kind: String,
    name: String,
    /// None for an index SQLite makes itself, which has no statement
    layout: Option<Vec<u8>>,
    /// The statement that makes it, as the schema has it
    sql: Option<String>,
    /// A table's columns, in their order
    columns: Vec<String>,
    /// A table's columns that hold the number of a row of a table whose numbers are never given twice
    refers: Vec<Refer>,
}

/// Columns that hold a number of another table's row and don't say so in the schema, each with that table: an import's
/// number stays there once the import was undone, as a mark, which a reference would clear. An import that came to have
/// the number would be taken for the one undone, seen or reviewed
const UNDECLARED: [(&str, &str, &str); 5] = [
    ("csv_maps", "import_id", "imports"),
    ("import_undos", "import_id", "imports"),
    ("latest_seen", "import_id", "imports"),
    ("news_seen", "import_id", "imports"),
    ("unit_choices", "import_id", "imports"),
];

/// A column of `from` that holds the `id` of a row of `to`
struct Refer {
    from: String,
    column: String,
    to: String,
}

/// The objects of a new database, in the order they are made: read once from one made in memory
fn fresh() -> Result<&'static [Object], StoreError> {
    static FRESH: OnceLock<Vec<Object>> = OnceLock::new();
    if let Some(objects) = FRESH.get() {
        return Ok(objects);
    }
    let db = Connection::open_in_memory()?;
    db.execute_batch(SCHEMA)?;
    let mut statement = db.prepare("SELECT type, name, sql FROM sqlite_master ORDER BY rowid")?;
    let mut rows = statement.query([])?;
    let mut objects = Vec::new();
    let mut columns = db.prepare("SELECT name FROM pragma_table_xinfo(?1) ORDER BY cid")?;
    let mut refers =
        db.prepare("SELECT \"from\", \"table\" FROM pragma_foreign_key_list(?1) ORDER BY id, seq")?;
    while let Some(row) = rows.next()? {
        let kind: String = row.get(0)?;
        let name: String = row.get(1)?;
        let sql: Option<String> = row.get(2)?;
        let columns = if kind == "table" {
            columns
                .query_map([&name], |column| column.get(0))?
                .collect::<Result<_, _>>()?
        } else {
            Vec::new()
        };
        let mut refers: Vec<Refer> = refers
            .query_map([&name], |column| {
                Ok(Refer {
                    from: name.clone(),
                    column: column.get(0)?,
                    to: column.get(1)?,
                })
            })?
            .collect::<Result<_, _>>()?;
        let undeclared = UNDECLARED.iter().filter(|(from, ..)| *from == name);
        refers.extend(undeclared.map(|(from, column, to)| Refer {
            from: (*from).to_owned(),
            column: (*column).to_owned(),
            to: (*to).to_owned(),
        }));
        objects.push(Object {
            layout: sql.as_ref().map(|sql| layout(sql.as_bytes())),
            sql,
            kind,
            name,
            columns,
            refers,
        });
    }
    // the others' ids are made by chance
    let counted: BTreeSet<String> = objects
        .iter()
        .filter(|object| {
            let layout = object.layout.as_deref().unwrap_or_default();
            layout.windows(13).any(|word| word == b"autoincrement")
        })
        .map(|object| object.name.clone())
        .collect();
    for object in &mut objects {
        object.refers.retain(|refer| counted.contains(&refer.to));
    }
    Ok(FRESH.get_or_init(|| objects))
}

/// The schema's own word for a `kind` of object named `name`: a name of a database's own goes no further
pub(crate) fn known(kind: &str, name: &str) -> Result<Option<&'static str>, StoreError> {
    let mut ours = fresh()?.iter();
    let found = ours.find(|object| object.kind == kind && object.name == name);
    Ok(found.map(|object| object.name.as_str()))
}

/// The schema's tables, but for SQLite's own, each with its columns in their order
pub(crate) fn tables() -> Result<impl Iterator<Item = (&'static str, &'static [String])>, StoreError>
{
    let ours = fresh()?.iter();
    let ours = ours.filter(|one| one.kind == "table" && !one.name.starts_with("sqlite_"));
    Ok(ours.map(|table| (table.name.as_str(), table.columns.as_slice())))
}

/// How many rows of the database name something by a number it never gave out, and that isn't there: a profile, an
/// account, an import. The next one added would be given that number, and the rows with it. Rows of something that is gone
/// are not among them: its number is at or under the count SQLite keeps. That count alone says what was given out, and
/// one that is no whole number, or is there twice, counts as a row.
///
/// With them, the row numbers and counts higher than `most`: [`MOST`], or [`MOST_BROUGHT`] of a database as a backup
/// brings it
///
/// `db` has all of the schema's tables, with nothing changed in them. A server's and a phone's are asked alike
pub(crate) fn never_given(db: &Connection, most: i64) -> Result<Numbers, StoreError> {
    let mut found = 0u64;
    let mut given: BTreeMap<&str, i64> = BTreeMap::new();
    let refers = || Ok::<_, StoreError>(fresh()?.iter().flat_map(|table| &table.refers));
    for refer in refers()? {
        if given.contains_key(refer.to.as_str()) {
            continue;
        }
        let mut counts = db.prepare("SELECT seq FROM sqlite_sequence WHERE name = ?1")?;
        let mut counts = counts.query([&refer.to])?;
        let mut count = None;
        while let Some(row) = counts.next()? {
            match row.get_ref(0)? {
                ValueRef::Integer(seq) if count.is_none() => count = Some(seq),
                _ => found = found.saturating_add(1),
            }
        }
        given.insert(&refer.to, count.unwrap_or(0));
    }
    for refer in refers()? {
        let Refer { from, column, to } = refer;
        let sql = format!(
            "SELECT COUNT(*) FROM \"{from}\" AS a NOT INDEXED WHERE a.\"{column}\" > ?1 \
             AND NOT EXISTS (SELECT 1 FROM \"{to}\" AS b NOT INDEXED WHERE b.id = a.\"{column}\")"
        );
        let rows: i64 = db.query_row(&sql, [given.get(to.as_str())], |row| row.get(0))?;
        found = found.saturating_add(rows.unsigned_abs());
    }
    Ok(Numbers {
        never_given: found,
        too_high: too_high(db, most)?,
    })
}

/// The highest row number or count taken: what every reader holds exactly, and no app comes near. After its last number
/// SQLite gives no other
pub(crate) const MOST: i64 = 1 << 53;

/// The highest that a backup may bring, so that there is room to go on from it
pub(crate) const MOST_BROUGHT: i64 = (1 << 52) - 1;

/// What [`never_given`] found
pub(crate) struct Numbers {
    pub(crate) never_given: u64,
    pub(crate) too_high: u64,
}

fn too_high(db: &Connection, most: i64) -> Result<u64, StoreError> {
    let mut tables = db.prepare(
        "SELECT name FROM sqlite_master AS t NOT INDEXED WHERE type = 'table' \
         AND EXISTS(SELECT 1 FROM pragma_table_info(t.name) WHERE name = 'id')",
    )?;
    let tables: Vec<String> = tables
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    let past = |sql: &str| -> Result<u64, StoreError> {
        let rows: i64 = db.query_row(sql, [most], |row| row.get(0))?;
        Ok(rows.unsigned_abs())
    };
    let mut found = past(
        "SELECT COUNT(*) FROM sqlite_sequence NOT INDEXED WHERE typeof(seq) = 'integer' AND seq > ?1",
    )?;
    for table in tables {
        let sql = format!(
            "SELECT COUNT(*) FROM \"{table}\" NOT INDEXED WHERE typeof(id) = 'integer' AND id > ?1"
        );
        found = found.saturating_add(past(&sql)?);
    }
    Ok(found)
}

/// Raises the count of sessions given out to the highest that a line of the activity log names, as 0.4.2's schema step 39
/// did: going back from an update brings an older database newer lines, so none is refused for them. A number past what a
/// backup may bring ([`MOST_BROUGHT`]) is passed over, as no count comes to it. For the last of what changes the counts of a
/// database that is to be put in place
pub(crate) fn raise_sessions(db: &Connection) -> Result<(), StoreError> {
    let highest: Option<i64> = db.query_row(
        "SELECT MAX(session_id) FROM activity NOT INDEXED \
         WHERE typeof(session_id) = 'integer' AND session_id <= ?1",
        [MOST_BROUGHT],
        |row| row.get(0),
    )?;
    let Some(highest) = highest else {
        return Ok(());
    };
    let counted = db.execute(
        "UPDATE sqlite_sequence SET seq = MAX(seq, ?1) WHERE name = 'sessions'",
        [highest],
    )?;
    if counted == 0 {
        db.execute(
            "INSERT INTO sqlite_sequence(name, seq) VALUES('sessions', ?1)",
            [highest],
        )?;
    }
    Ok(())
}

/// Makes the indexes and triggers of the schema that `db` lacks, and says which, in the schema's own order. `Constraint`
/// where a table holds twice what such an index lets it hold once. What is there by those names is the schema's
/// ([`foreign`])
pub(crate) fn made_again(db: &Connection) -> Result<Vec<&'static str>, StoreError> {
    let mut made = Vec::new();
    for object in fresh()?.iter().filter(|object| object.kind != "table") {
        let Some(sql) = &object.sql else {
            continue;
        };
        let there: bool = db.query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type = ?1 AND name = ?2)",
            [&object.kind, &object.name],
            |row| row.get(0),
        )?;
        if !there {
            db.execute_batch(sql)?;
            made.push(object.name.as_str());
        }
    }
    Ok(made)
}

/// The first table or column of the schema that `db` lacks. Writes nothing
pub(crate) fn missing(db: &Connection) -> Result<Option<Missing>, StoreError> {
    // SQLite doesn't tell names apart by their case
    let mut table = db.prepare(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?1 COLLATE NOCASE",
    )?;
    let mut column =
        db.prepare("SELECT 1 FROM pragma_table_xinfo(?1) WHERE name = ?2 COLLATE NOCASE")?;
    for object in fresh()?.iter().filter(|object| object.kind == "table") {
        let found: Option<String> = table
            .query_row([&object.name], |row| row.get(0))
            .optional()?;
        let Some(found) = found else {
            return Ok(Some(Missing {
                table: &object.name,
                column: None,
            }));
        };
        for name in &object.columns {
            if !column.exists([&found, name])? {
                return Ok(Some(Missing {
                    table: &object.name,
                    column: Some(name),
                }));
            }
        }
    }
    Ok(None)
}

/// SQLite's tables of statistics, by name and the statement it makes each with
const STATISTICS: [(&[u8], &[u8]); 2] = [
    (b"sqlite_stat1", b"CREATE TABLE sqlite_stat1(tbl,idx,stat)"),
    (
        b"sqlite_stat4",
        b"CREATE TABLE sqlite_stat4(tbl,idx,neq,nlt,ndlt,sample)",
    ),
];

/// Whether this is a table of statistics as SQLite itself writes it
fn statistics(name: Option<&[u8]>, sql: Option<&[u8]>) -> bool {
    STATISTICS
        .iter()
        .any(|&(ours, made)| name == Some(ours) && sql == Some(made))
}

/// Drops the tables of statistics. Neither 0.4.2 nor this program makes them, and SQLite holds all their rows in memory
/// for each connection
pub(crate) fn drop_statistics(db: &Connection) -> Result<(), StoreError> {
    db.execute_batch(
        "DROP TABLE IF EXISTS main.sqlite_stat1; DROP TABLE IF EXISTS main.sqlite_stat4",
    )?;
    Ok(())
}

/// Whether nothing in a receiver's database is worked out or run as it is read: the receiver makes no view, trigger or
/// virtual table, no computed column or `CHECK` rule, and no index of a part of a table or of anything but its columns
pub(crate) fn only_stores(db: &Connection) -> Result<bool, StoreError> {
    let mut statement = db.prepare("SELECT type, name, sql FROM sqlite_master")?;
    let mut rows = statement.query([])?;
    let mut tables = Vec::new();
    while let Some(row) = rows.next()? {
        let kind: String = row.get(0)?;
        let sql: Option<String> = row.get(2)?;
        match kind.as_str() {
            "index" => {}
            "table" => {
                let sql = sql.unwrap_or_default();
                if words(&sql).any(|word| word.eq_ignore_ascii_case(b"check"))
                    || words(&sql)
                        .nth(1)
                        .is_some_and(|word| word.eq_ignore_ascii_case(b"virtual"))
                {
                    return Ok(false);
                }
                tables.push(row.get::<_, String>(1)?);
            }
            _ => return Ok(false),
        }
    }
    let mut columns = db.prepare("SELECT 1 FROM pragma_table_xinfo(?1) WHERE hidden <> 0")?;
    let mut indexes = db.prepare(
        "SELECT 1 FROM pragma_index_list(?1) AS i WHERE i.partial <> 0 \
         OR EXISTS (SELECT 1 FROM pragma_index_xinfo(i.name) WHERE cid = -2)",
    )?;
    for table in tables {
        if columns.exists([&table])? || indexes.exists([&table])? {
            return Ok(false);
        }
    }
    Ok(true)
}

/// Each word of a statement that is outside its quotes and comments
fn words(sql: &str) -> impl Iterator<Item = &[u8]> {
    fn after<'a>(rest: &'a [u8], end: &[u8]) -> &'a [u8] {
        let at = rest.windows(end.len()).position(|some| some == end);
        at.and_then(|at| rest.get(at + end.len()..))
            .unwrap_or_default()
    }
    let part = |byte: &u8| byte.is_ascii_alphanumeric() || b"_$".contains(byte) || !byte.is_ascii();
    let mut rest = sql.as_bytes();
    std::iter::from_fn(move || {
        while let Some((&byte, more)) = rest.split_first() {
            rest = match (byte, more.first()) {
                (b'\'' | b'"' | b'`', _) => after(more, &[byte]),
                (b'[', _) => after(more, b"]"),
                (b'-', Some(b'-')) => after(more, b"\n"),
                (b'/', Some(b'*')) => after(more.get(1..).unwrap_or_default(), b"*/"),
                _ if part(&byte) => {
                    let end = rest.iter().position(|byte| !part(byte));
                    let (word, left) = rest.split_at_checked(end.unwrap_or(rest.len()))?;
                    rest = left;
                    return Some(word);
                }
                _ => more,
            };
        }
        None
    })
}

/// Whether each table of statistics `db` has is as SQLite writes it
pub(crate) fn plain_statistics(db: &Connection) -> Result<bool, StoreError> {
    let mut statement = db.prepare(
        "SELECT name, sql FROM sqlite_master WHERE name IN ('sqlite_stat1', 'sqlite_stat4')",
    )?;
    let mut rows = statement.query([])?;
    while let Some(row) = rows.next()? {
        if !statistics(bytes(row.get_ref(0)?), bytes(row.get_ref(1)?)) {
            return Ok(false);
        }
    }
    Ok(true)
}

/// The bytes of a text or a blob; none for anything else
fn bytes(value: ValueRef<'_>) -> Option<&[u8]> {
    match value {
        ValueRef::Text(bytes) | ValueRef::Blob(bytes) => Some(bytes),
        _ => None,
    }
}

/// What `db` has that a new database lacks, or has written another way: a table, an index, a trigger or a view that
/// would run or answer inside data that is restored. SQLite's statistics tables don't count. A phone also asks what is
/// lacking. A table's statement is compared whole, so a changed check, default or column is found. Writes nothing
pub(crate) fn foreign(db: &Connection, how: Strictness) -> Result<Option<Foreign>, StoreError> {
    let ours = fresh()?;
    let mut here = vec![false; ours.len()];
    let mut found = Foreign {
        added: 0,
        changed: Vec::new(),
        lacking: Vec::new(),
    };
    // what a file says of itself may be any length and any bytes
    let mut statement = db.prepare(
        // `length` would stop at a NUL
        "SELECT type, name, sql, ifnull(octet_length(sql), 0) <= ?1 FROM sqlite_master ORDER BY rowid",
    )?;
    let mut rows = statement.query([LONGEST])?;
    while let Some(row) = rows.next()? {
        let kind = bytes(row.get_ref(0)?);
        let name = bytes(row.get_ref(1)?);
        let known = ours.iter().zip(here.iter_mut()).find(|(object, _)| {
            kind == Some(object.kind.as_bytes()) && name == Some(object.name.as_bytes())
        });
        let Some((object, seen)) = known else {
            let sql = bytes(row.get_ref(2)?);
            if !(kind == Some(b"table".as_slice()) && statistics(name, sql)) {
                found.added += 1;
            }
            continue;
        };
        *seen = true;
        let short: bool = row.get(3)?;
        let same = short && bytes(row.get_ref(2)?).map(layout) == object.layout;
        if !same && !found.changed.contains(&object.name.as_str()) {
            found.changed.push(&object.name);
        }
    }
    if how == Strictness::Phone {
        found.lacking = ours
            .iter()
            .zip(&here)
            .filter(|(_, seen)| !**seen)
            .map(|(object, _)| object.name.as_str())
            .collect();
    }
    let none = found.added == 0 && found.changed.is_empty() && found.lacking.is_empty();
    Ok((!none).then_some(found))
}

impl Read<'_> {
    /// How the database differs from a new one, as [`Foreign`] tells it
    pub fn foreign(&self, how: Strictness) -> Result<Option<Foreign>, StoreError> {
        foreign(self.db, how)
    }
}

#[cfg(test)]
#[path = "../tests/unit/schema.rs"]
mod tests;
