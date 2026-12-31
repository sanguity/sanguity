//! The start's check of a phone's database. An index that doesn't match its table hides rows, and what goes by it would
//! take a file that is someone's for nobody's: it is made again. What the table itself lost only its indexes still tell,
//! so that is noted first, and nothing is cleared away by a database that ever lost anything.

use std::collections::{BTreeMap, BTreeSet};

use pycompat::json::{self, Int, Object, Value};
use rusqlite::{Connection, OptionalExtension};

use crate::error::StoreError;
use crate::open::Store;
use crate::phone::{PERSON, SPACED, parsed};
use crate::schema;
use crate::tx::{Read, Write};

/// The mark that keeps what tables lost, in 0.4.2's words (`phone_damage.note`)
pub(super) const LOST: &str = "phone.lost";

/// Rows, by table
type Counts = Vec<(&'static str, u64)>;

/// What a start's check found and did
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Mended {
    /// Nothing is wrong in the database, or is any more. Never where it wasn't asked, as a server's
    pub sound: bool,
    /// The indexes that were made again
    pub made: Vec<&'static str>,
    /// Rows that a table's indexes had and the table has not, or not with the same values, by table
    pub lost: Counts,
    /// The tables that are damaged themselves. None of their indexes was made again
    pub damaged: Vec<&'static str>,
    /// Something is noted as lost, now or by an earlier start
    pub noted: bool,
    /// The folders that deletions of profiles left were cleared away. Never where the database isn't sound, or something
    /// is noted as lost: a profile it lacks may be one it lost
    pub cleared: bool,
}

/// What SQLite's check says of a database
#[derive(Debug, Default)]
pub(super) struct Faults {
    /// The indexes that don't match their tables
    pub(super) indexes: BTreeSet<&'static str>,
    /// The tables that hold what they may not
    pub(super) tables: BTreeSet<&'static str>,
    /// The pages themselves are wrong, or it says what is not known here
    pub(super) pages: bool,
}

impl Faults {
    pub(super) fn none(&self) -> bool {
        self.indexes.is_empty() && !self.damage()
    }

    /// Whether anything but an index is wrong
    pub(super) fn damage(&self) -> bool {
        self.pages || !self.tables.is_empty()
    }
}

/// The index that a line of the check is about, where all it says is that the index doesn't match its table
fn index_of(said: &str) -> Option<&str> {
    let (what, index) = said.split_once(" index ")?;
    let of_a_row = |what: &str| {
        let number = what
            .strip_prefix("row ")
            .and_then(|rest| rest.split_once(' '));
        number.is_some_and(|(number, rest)| {
            number.parse::<i64>().is_ok() && matches!(rest, "missing from" | "values differ from")
        })
    };
    let at_end = what
        .strip_prefix("rowid not at end-of-record for row ")
        .and_then(|rest| rest.strip_suffix(" of"));
    let matches = of_a_row(what)
        || matches!(what, "wrong # of entries in" | "non-unique entry in")
        || at_end.is_some_and(|number| number.parse::<i64>().is_ok());
    matches.then_some(index)
}

/// The table that a line of the check is about, where all it says is that a row holds what it may not
fn table_of(said: &str) -> Option<&str> {
    if let Some(table) = said.strip_prefix("CHECK constraint failed in ") {
        return Some(table);
    }
    let (_, column) = said.split_once(" value in ")?;
    Some(column.split_once('.')?.0)
}

/// Every line of `PRAGMA integrity_check`, of the whole database or of one table, each read and let go of: a wrong index
/// has one for each of its rows
pub(super) fn faults(db: &Connection, table: Option<&str>) -> Result<Faults, StoreError> {
    match checked(db, table) {
        // the check itself could not go on
        Err(StoreError::Damaged) => Ok(Faults {
            pages: true,
            ..Faults::default()
        }),
        found => found,
    }
}

fn checked(db: &Connection, table: Option<&str>) -> Result<Faults, StoreError> {
    let mut found = Faults::default();
    // the most SQLite counts to; without it, it stops at a hundred
    let of = table.map_or("2147483647".to_owned(), |table| format!("\"{table}\""));
    let mut check = db.prepare(&format!("PRAGMA integrity_check({of})"))?;
    let mut rows = check.query([])?;
    while let Some(row) = rows.next()? {
        let said = row.get_ref(0)?.as_str().unwrap_or_default();
        if said == "ok" {
            continue;
        }
        if let Some(index) = index_of(said)
            && let Some(index) = schema::known("index", index)?
        {
            found.indexes.insert(index);
        } else if let Some(table) = table_of(said)
            && let Some(table) = schema::known("table", table)?
        {
            found.tables.insert(table);
        } else {
            found.pages = true;
        }
    }
    Ok(found)
}

/// What tables lost
#[derive(Default)]
struct Lost {
    /// Of profiles' rows: the tables, by profile
    profiles: BTreeMap<i64, BTreeSet<String>>,
    /// The profiles that may have lost more
    unsure: BTreeSet<i64>,
    /// A profile itself may be lost
    person: bool,
    /// The tables that are no profile's
    others: BTreeSet<String>,
}

impl Lost {
    fn nothing(&self) -> bool {
        self.profiles.is_empty() && self.unsure.is_empty() && !self.person && self.others.is_empty()
    }
}

/// An index of a table: what it tells of each row it has
struct Index {
    name: &'static str,
    /// Its columns, for one of plain columns alone
    columns: Option<Vec<String>>,
}

/// The table's indexes that have every one of its rows
fn indexes(db: &Connection, table: &str) -> Result<Vec<Index>, StoreError> {
    let mut found = Vec::new();
    let mut list = db.prepare("SELECT name FROM pragma_index_list(?1) WHERE partial = 0")?;
    let mut columns = db.prepare("SELECT name FROM pragma_index_info(?1) ORDER BY seqno")?;
    for name in list.query_map([table], |row| row.get::<_, String>(0))? {
        let Some(name) = schema::known("index", &name?)? else {
            continue;
        };
        let columns = columns
            .query_map([name], |row| row.get(0))?
            .collect::<Result<Option<Vec<String>>, _>>()?;
        found.push(Index { name, columns });
    }
    Ok(found)
}

/// The rows that every index of the table has and the table has not, each with its profile where an index says it: an
/// index that alone has a row is the one that is wrong. Read from each index by itself
fn lacking(
    db: &Connection,
    table: &str,
    indexes: &[Index],
) -> Result<BTreeMap<i64, Option<i64>>, StoreError> {
    let mut lacking: Option<BTreeMap<i64, Option<i64>>> = None;
    for index in indexes {
        let whose = index
            .columns
            .iter()
            .flatten()
            .any(|one| one == "profile_id");
        let whose = if whose { "profile_id" } else { "NULL" };
        let sql = format!(
            "SELECT here.row, here.whose \
             FROM (SELECT rowid AS row, {whose} AS whose FROM \"{table}\" INDEXED BY \"{}\") AS here \
             WHERE NOT EXISTS (SELECT 1 FROM \"{table}\" NOT INDEXED WHERE rowid = here.row)",
            index.name
        );
        let mut rows = db.prepare(&sql)?;
        let mut these: BTreeMap<i64, Option<i64>> = rows
            .query_map([], |row| {
                Ok((
                    row.get(0)?,
                    row.get_ref(1)?.as_i64_or_null().unwrap_or(None),
                ))
            })?
            .collect::<Result<_, _>>()?;
        if let Some(before) = &lacking {
            these.retain(|row, _| before.contains_key(row));
            for (row, whose) in &mut these {
                *whose = whose.or(before.get(row).copied().flatten());
            }
        }
        lacking = Some(these);
    }
    Ok(lacking.unwrap_or_default())
}

/// The rows of a wrong index that the table has with other values, each with the profiles the two give it. A row that no
/// longer holds what an index has for it is taken as lost too: which of them is right can't be told
fn differing(
    db: &Connection,
    table: &str,
    index: &Index,
) -> Result<BTreeMap<i64, [Option<i64>; 2]>, StoreError> {
    let Some(columns) = &index.columns else {
        return Ok(BTreeMap::new());
    };
    let own = |make: &dyn Fn(usize, &String) -> String, between: &str| {
        let all = columns.iter().enumerate().map(|(at, name)| make(at, name));
        all.collect::<Vec<_>>().join(between)
    };
    let whose = columns.iter().position(|one| one == "profile_id");
    let whose = whose.map_or("NULL, NULL".to_owned(), |at| {
        format!("here.c{at}, there.\"profile_id\"")
    });
    let sql = format!(
        "SELECT here.row, {whose} \
         FROM (SELECT rowid AS row, {} FROM \"{table}\" INDEXED BY \"{}\") AS here \
         JOIN \"{table}\" AS there NOT INDEXED ON there.rowid = here.row WHERE NOT ({})",
        own(&|at, name| format!("\"{name}\" AS c{at}"), ", "),
        index.name,
        own(
            &|at, name| format!("here.c{at} IS there.\"{name}\""),
            " AND "
        ),
    );
    let mut rows = db.prepare(&sql)?;
    let rows = rows.query_map([], |row| {
        let whose =
            |at| Ok::<_, rusqlite::Error>(row.get_ref(at)?.as_i64_or_null().unwrap_or(None));
        Ok((row.get(0)?, [whose(1)?, whose(2)?]))
    })?;
    Ok(rows.collect::<Result<_, _>>()?)
}

fn profiles(db: &Connection) -> Result<BTreeSet<i64>, StoreError> {
    let mut rows = db.prepare("SELECT id FROM profiles NOT INDEXED")?;
    let rows = rows.query_map([], |row| row.get(0))?;
    Ok(rows.collect::<Result<_, _>>()?)
}

/// Whether `sql` finds a row
fn any(db: &Connection, sql: &str) -> Result<bool, StoreError> {
    Ok(db.query_row(sql, [], |_| Ok(())).optional()?.is_some())
}

/// The mark, as an object: an empty one where there is none, or one that isn't as it is written here
fn kept(read: &Read<'_>) -> Result<Object, StoreError> {
    Ok(match read.meta(LOST)?.as_deref().and_then(parsed) {
        Some(Value::Object(kept)) => kept,
        _ => Object::new(),
    })
}

fn array<T>(all: impl IntoIterator<Item = T>, make: impl Fn(T) -> Value) -> Value {
    Value::Array(all.into_iter().map(make).collect())
}

fn texts(value: Option<&Value>) -> BTreeSet<String> {
    let Some(Value::Array(all)) = value else {
        return BTreeSet::new();
    };
    let texts = all.iter().filter_map(|one| match one {
        Value::Str(text) => Some(text.clone()),
        _ => None,
    });
    texts.collect()
}

/// Keeps what was lost, with what was noted before: once the indexes are made again nothing else tells
fn note(write: &Write<'_>, lost: Lost) -> Result<(), StoreError> {
    if lost.nothing() {
        return Ok(());
    }
    let before = kept(write)?;
    let mut tables = lost.profiles;
    if let Some(Value::Object(was)) = before.get("tables") {
        for (profile, was) in was.iter() {
            if let Ok(profile) = profile.as_str().parse() {
                let held: &mut BTreeSet<String> = tables.entry(profile).or_default();
                held.extend(texts(Some(was)));
            }
        }
    }
    let mut unsure = lost.unsure;
    if let Some(Value::Array(was)) = before.get("unsure") {
        unsure.extend(was.iter().filter_map(|one| match one {
            Value::Int(Int::Small(profile)) => Some(*profile),
            _ => None,
        }));
    }
    let mut others = lost.others;
    others.extend(texts(before.get("others")));
    let tables = tables
        .into_iter()
        .map(|(profile, tables)| (profile.to_string(), array(tables, Value::Str)));
    let mut said = Object::new();
    said.insert("tables", Value::Object(tables.collect()));
    said.insert("unsure", array(unsure, |one| Value::Int(Int::Small(one))));
    if lost.person {
        said.insert("person", Value::Str("new".to_owned()));
    } else if let Some(person) = before.get("person") {
        said.insert("person", person.clone());
    }
    if !others.is_empty() {
        said.insert("others", array(others, Value::Str));
    }
    write.meta_set(LOST, Some(&json::write(&Value::Object(said), SPACED)))
}

/// What the tables of these wrong indexes lost, and how many rows of each
fn left_out(
    db: &Connection,
    wrong: &BTreeSet<&'static str>,
    damaged: &BTreeSet<&'static str>,
) -> Result<(Lost, Counts), StoreError> {
    let (mut lost, mut counts) = (Lost::default(), Counts::new());
    for (table, columns) in schema::tables()? {
        let indexes = indexes(db, table)?;
        let of_these = |name: &str| wrong.contains(name);
        if damaged.contains(table) || !indexes.iter().any(|one| of_these(one.name)) {
            continue;
        }
        let gone = lacking(db, table, &indexes)?;
        let mut rows: BTreeSet<i64> = gone.keys().copied().collect();
        let mut whose: BTreeSet<Option<i64>> = gone.into_values().collect();
        for index in indexes.iter().filter(|one| of_these(one.name)) {
            for (row, profiles) in differing(db, table, index)? {
                rows.insert(row);
                whose.extend(profiles);
            }
        }
        if rows.is_empty() {
            continue;
        }
        counts.push((table, rows.len() as u64));
        if table == "profiles" {
            lost.person = true;
        } else if !columns.iter().any(|one| one == "profile_id") {
            lost.others.insert(table.to_owned());
        } else {
            for one in whose {
                match one {
                    Some(profile) => {
                        let tables = lost.profiles.entry(profile).or_default();
                        tables.insert(table.to_owned());
                    }
                    None => lost.unsure.extend(profiles(db)?),
                }
            }
            // where no profile is left to be named, the table is
            if lost.nothing() {
                lost.others.insert(table.to_owned());
            }
        }
    }
    Ok((lost, counts))
}

/// Someone has access to a profile that isn't there, which its deletion takes along: its row was lost
const NOBODYS: &str = "SELECT 1 FROM memberships AS m NOT INDEXED WHERE NOT EXISTS \
     (SELECT 1 FROM profiles AS p NOT INDEXED WHERE p.id = m.profile_id) LIMIT 1";

/// Whether the person whose phone it is has no account, which nothing takes away
fn no_person(read: &Read<'_>) -> Result<bool, StoreError> {
    let Some(person) = read.meta(PERSON)? else {
        return Ok(false);
    };
    let Ok(person) = person.parse::<i64>() else {
        return Ok(false);
    };
    let sql = "SELECT 1 FROM users NOT INDEXED WHERE id = ?1";
    let found = read.db.query_row(sql, [person], |_| Ok(())).optional()?;
    Ok(found.is_none())
}

fn mend(write: &Write<'_>) -> Result<Mended, StoreError> {
    let db = write.db()?;
    let mut mended = Mended::default();
    let mut found = faults(db, None)?;
    if found.pages {
        // to make an index again is to give its pages back, and here one may be a table's: nothing is written
        for (table, _) in schema::tables()? {
            if faults(db, Some(table))?.damage() {
                found.tables.insert(table);
            }
        }
        mended.damaged = found.tables.into_iter().collect();
        mended.noted = write.meta(LOST)?.is_some();
        return Ok(mended);
    }
    let (mut lost, counts) = left_out(db, &found.indexes, &found.tables)?;
    let person_noted = kept(write)?.contains_key("person");
    lost.person |= any(db, NOBODYS)? && !person_noted;
    if no_person(write)? {
        lost.others.insert("users".to_owned());
    }
    let mut damaged = Vec::new();
    for table in &found.tables {
        damaged.extend(indexes_of(db, table)?);
    }
    for &name in found.indexes.iter().filter(|name| !damaged.contains(name)) {
        match db
            .execute_batch(&format!("REINDEX \"{name}\""))
            .map_err(StoreError::from)
        {
            Ok(()) => mended.made.push(name),
            // two rows alike where only one may be: this one stays as it is, and the others are made
            Err(StoreError::Constraint) => {}
            Err(error) => return Err(error),
        }
    }
    note(write, lost)?;
    if !mended.made.is_empty() {
        found = faults(db, None)?;
    }
    mended.sound = found.none();
    mended.lost = counts;
    mended.damaged = found.tables.into_iter().collect();
    mended.noted = write.meta(LOST)?.is_some();
    Ok(mended)
}

/// Every index of a table
fn indexes_of(db: &Connection, table: &str) -> Result<Vec<&'static str>, StoreError> {
    let mut found = Vec::new();
    let mut list = db.prepare("SELECT name FROM pragma_index_list(?1)")?;
    for name in list.query_map([table], |row| row.get::<_, String>(0))? {
        found.extend(schema::known("index", &name?)?);
    }
    Ok(found)
}

/// The start's check of a phone's database, and what it puts right (`phone.mend_indexes`), before anything goes by what
/// the database says: each index that doesn't match its table is made again, once what the table lost is noted, all in
/// one write. Where a table is damaged itself none of its indexes is made again, and where the pages are, none at all.
///
/// Then, where the database is sound and nothing was ever noted as lost, the folders that deletions of profiles left
/// are cleared away, which `Store::open` leaves on a phone. A server's is not asked, and nothing of it changed: its
/// start clears them itself
pub fn mend_indexes(store: &Store) -> Result<Mended, StoreError> {
    if !store.phone {
        return Ok(Mended::default());
    }
    let mut mended = match store.write(|_| Ok::<_, StoreError>(()), mend) {
        Ok(saved) => saved.value,
        // so damaged that it can't be read through. Nothing was written, and what can be read of it still opens
        Err(StoreError::Damaged) => return Ok(Mended::default()),
        Err(error) => return Err(error),
    };
    if mended.sound && !mended.noted {
        mended.cleared = !store.sweep(true)?;
    }
    Ok(mended)
}
