//! Typed rows. [`table!`] declares a table once: its columns, their types, which are sealed and which may be null. Each
//! gives a module of its name with `Row`, `New`, `Change` and `get`, `of_profile` (`of_user` for an account's table),
//! `insert`, `update` and `delete`. The owner is given as a [`ProfileId`] or a [`UserId`].
//!
//! - A row is a profile's: by its own `profile_id`, or by that of the row it belongs to (or an account's, by its own
//!   `user_id`). Every function of such a table takes the owner, so no row of another is read, changed or removed by
//!   its number alone, and none is made to point into another's (`Constraint`). A table of the whole install says so
//!   (`install;`), and its functions take none.
//! - A table with rows one account keeps to itself names the column that says whose (`private column;`). Its functions
//!   take the reader after the owner and see, change and remove no row another keeps to itself.
//! - A sealed column of a row read is a [`Sealed`], opened when asked. What is written is given in the clear and sealed
//!   here, with the current key, for that column.
//! - `update` writes the columns named and no other. It and `delete` say whether there was such a row.
//! - A plain column that holds what its type can't is `Body`, naming it; a sealed one is read whatever it holds.

use std::fmt;

use rusqlite::types::{Value, ValueRef};
use rusqlite::{Connection, Statement, params, params_from_iter};
use vault::key::DataKey;

use crate::error::StoreError;
use crate::sealed::{Body, Place, Sealed, Style};
use crate::tx::Write;
use crate::undo::What;

pub mod access;
pub mod documents;
pub mod entries;
mod held;
/// The history's table, for its door (`crate::activity`) alone
pub(crate) use held::activity;
pub mod install;
pub mod labs;
pub mod login;
pub mod notices;
pub mod people;
pub mod provider;
mod purge;
pub use purge::past_damage;
pub mod records;
pub mod runs;
pub mod sharing;
pub mod versions;
pub mod whole;

/// An account's number, so that it is never taken for a profile's
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct UserId(pub i64);

/// A profile's number
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProfileId(pub i64);

/// An owner as the statements bind it
pub(crate) trait Number {
    fn number(self) -> Option<i64>;
}

macro_rules! number {
    ($($of:ident),+) => {
        $(
            impl Number for $of {
                fn number(self) -> Option<i64> {
                    Some(self.0)
                }
            }

            impl Number for Option<$of> {
                fn number(self) -> Option<i64> {
                    self.map(|of| of.0)
                }
            }
        )+
    };
}

number!(UserId, ProfileId);

/// The tables declared, group by group
const DECLARED: &[&[&Def]] = &[
    records::TABLES,
    entries::TABLES,
    people::TABLES,
    install::TABLES,
    held::TABLES,
];

/// Each declared table's name and its columns'
pub fn declared() -> Vec<(&'static str, Vec<&'static str>)> {
    let tables = DECLARED.iter().copied().flatten();
    tables.map(|def| (def.table, def.names())).collect()
}

/// Each sealed column of the declared tables, with how its text is written
pub fn sealed_columns() -> Vec<(&'static str, &'static str, Style)> {
    let tables = DECLARED.iter().copied().flatten();
    tables
        .flat_map(|def| {
            let sealed = |column: &Column| Some((def.table, column.name, column.style?));
            def.cols.iter().filter_map(sealed)
        })
        .collect()
}

/// Each column of the declared tables that is yes or no
pub(crate) fn flag_columns() -> Vec<(&'static str, &'static str)> {
    let tables = DECLARED.iter().copied().flatten();
    tables
        .flat_map(|def| {
            let flag = |column: &Column| column.flag.then_some((def.table, column.name));
            def.cols.iter().filter_map(flag)
        })
        .collect()
}

/// `text` sealed as it is for that column of a declared table: a row put back from the clear (`crate::undo`)
pub(crate) fn seal_clear(
    table: &str,
    column: &str,
    key: &DataKey,
    text: &str,
) -> Result<String, StoreError> {
    let declared = DECLARED.iter().copied().flatten();
    let place = declared
        .filter(|def| def.table == table)
        .flat_map(|def| def.cols.iter().map(|held| (def.table, held)))
        .find(|(_, held)| held.name == column && held.style.is_some())
        .map(|(table, held)| Place {
            table,
            column: held.name,
        })
        .ok_or(StoreError::Constraint)?;
    let sealed = Sealed::seal_at(place, key, &text.to_owned())?;
    sealed
        .stored()
        .map(str::to_owned)
        .ok_or(StoreError::Constraint)
}

/// What a table's declaration says, for the statements on it
pub(crate) struct Def {
    pub(crate) table: &'static str,
    key: &'static str,
    /// The column that says whose a row is, where the table has one
    own: &'static [&'static str],
    /// Whether that column may hold NULL, by its declaration
    #[cfg(test)]
    own_null: &'static [bool],
    /// A table of the whole install: its rows are nobody's
    whole: bool,
    /// Where rows can be one account's own: the column that says whose, NULL where the row is shared
    private: &'static [&'static str],
    /// Where it has none: the table a row belongs to, and the column that says which of its rows
    through: &'static [(&'static str, &'static str)],
    cols: &'static [Column],
}

pub(crate) struct Column {
    name: &'static str,
    /// Its field of a row, and the name of its change: these and `null` are for the checks of every declaration
    #[cfg(test)]
    field: &'static str,
    #[cfg(test)]
    change: &'static str,
    /// Whether it may hold NULL, by its declaration
    #[cfg(test)]
    null: bool,
    /// Whether it is a whole number, by its declaration
    #[cfg(test)]
    integer: bool,
    /// The table whose row this one names, which is to be the same profile's
    parent: &'static [&'static str],
    style: Option<Style>,
    flag: bool,
}

impl Def {
    /// Every column, in the order a row is read in
    fn names(&self) -> Vec<&'static str> {
        let cols = self.cols.iter().map(|column| column.name);
        [self.key]
            .into_iter()
            .chain(self.own.iter().copied())
            .chain(cols)
            .collect()
    }
}

/// Whose rows a function is held to: a profile's, and of those one account may keep to itself, the reader's
#[derive(Clone, Copy)]
pub(crate) struct Owner {
    profile: Option<i64>,
    reader: Option<i64>,
}

impl Owner {
    fn of(profile: Option<i64>) -> Self {
        let reader = None;
        Self { profile, reader }
    }

    fn seen(profile: Option<i64>, reader: Option<i64>) -> Self {
        Self { profile, reader }
    }
}

/// The first of `names`: a column's name in SQL where one is given, else its field's
const fn first(names: &[&'static str]) -> &'static str {
    match names {
        [first, ..] => first,
        [] => "",
    }
}

mod private {
    pub trait Held {}
}

/// A column's type, as [`table!`] names it
pub trait Cell: private::Held {
    /// What is given to write one
    type Given<'g>: Copy;
}

/// [`Cell`], on SQLite's side: nothing of it leaves the crate
pub(crate) trait Stored: Cell + Sized {
    const STYLE: Option<Style> = None;
    /// Whether it is yes or no, held as 1 or 0
    const FLAG: bool = false;
    /// Whether NULL is one of the type's values
    #[cfg(test)]
    const NULLABLE: bool = false;
    /// Whether it is a whole number, so that its column is to be INTEGER. A key that is one is the row's own number
    const INTEGER: bool = false;

    /// What the column holds, or None where it is not of this type
    fn take(found: ValueRef<'_>, place: Place) -> Option<Self>;

    fn give(given: Self::Given<'_>, key: &DataKey, place: Place) -> Result<Value, StoreError>;
}

/// A column stored as it is
pub(crate) trait Plain: Stored {
    fn value(given: Self::Given<'_>) -> Value;
}

macro_rules! plain {
    ($type:ty, $given:ty, $null:literal, $integer:literal, $take:expr, $value:expr $(, $flag:ident)?) => {
        impl private::Held for $type {}

        impl Cell for $type {
            type Given<'g> = $given;
        }

        impl Stored for $type {
            $(const $flag: bool = true;)?
            #[cfg(test)]
            const NULLABLE: bool = $null;
            const INTEGER: bool = $integer;

            fn take(found: ValueRef<'_>, _place: Place) -> Option<Self> {
                let take: fn(ValueRef<'_>) -> Option<Self> = $take;
                take(found)
            }

            fn give(
                given: Self::Given<'_>,
                _key: &DataKey,
                _place: Place,
            ) -> Result<Value, StoreError> {
                Ok(Self::value(given))
            }
        }

        impl Plain for $type {
            fn value(given: Self::Given<'_>) -> Value {
                let value: fn(Self::Given<'_>) -> Value = $value;
                value(given)
            }
        }
    };
}

pub(crate) fn integer(found: ValueRef<'_>) -> Option<i64> {
    match found {
        ValueRef::Integer(number) => Some(number),
        _ => None,
    }
}

pub(crate) fn text(found: ValueRef<'_>) -> Option<String> {
    match found {
        ValueRef::Text(_) => found.as_str().ok().map(str::to_owned),
        _ => None,
    }
}

/// A column's text, None where it doesn't read: it isn't text, or its bytes aren't UTF-8
pub(crate) fn readable(row: &rusqlite::Row<'_>, at: usize) -> rusqlite::Result<Option<String>> {
    Ok(text(row.get_ref(at)?))
}

/// None for NULL, and the reader's answer for anything else
pub(crate) fn or_null<T>(
    found: ValueRef<'_>,
    take: fn(ValueRef<'_>) -> Option<T>,
) -> Option<Option<T>> {
    match found {
        ValueRef::Null => Some(None),
        found => take(found).map(Some),
    }
}

plain!(i64, i64, false, true, integer, Value::Integer);
plain!(
    Option<i64>,
    Option<i64>,
    true,
    true,
    |found| or_null(found, integer),
    |given| { given.map_or(Value::Null, Value::Integer) }
);
plain!(
    bool,
    bool,
    false,
    true,
    |found| match integer(found)? {
        0 => Some(false),
        1 => Some(true),
        _ => None,
    },
    |given| Value::Integer(i64::from(given)),
    FLAG
);
plain!(String, &'g str, false, false, text, |given| Value::Text(
    given.to_owned()
));
plain!(
    Option<String>,
    Option<&'g str>,
    true,
    false,
    |found| or_null(found, text),
    |given| { given.map_or(Value::Null, |given| Value::Text(given.to_owned())) }
);
plain!(
    What,
    What,
    false,
    false,
    |found| {
        let all = [What::Event, What::Series, What::Meta];
        let held = text(found)?;
        all.into_iter().find(|what| what.as_str() == held)
    },
    |given| Value::Text(given.as_str().to_owned())
);

/// A sealed column that holds anything, to be opened or not
fn sealed<T: Body>(found: ValueRef<'_>, place: Place) -> Sealed<T> {
    Sealed::stored_at(place, text(found))
}

fn seal<T: Body>(value: &T, key: &DataKey, place: Place) -> Result<Value, StoreError> {
    let sealed = Sealed::seal_at(place, key, value)?;
    Ok(sealed
        .stored()
        .map_or(Value::Null, |stored| Value::Text(stored.to_owned())))
}

impl<T> private::Held for Sealed<T> {}
impl<T> private::Held for Option<Sealed<T>> {}

impl<T: Body + 'static> Cell for Sealed<T> {
    type Given<'g> = &'g T;
}

impl<T: Body + 'static> Stored for Sealed<T> {
    const STYLE: Option<Style> = Some(T::STYLE);

    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        Some(sealed(found, place))
    }

    fn give(given: &T, key: &DataKey, place: Place) -> Result<Value, StoreError> {
        seal(given, key, place)
    }
}

impl<T: Body + 'static> Cell for Option<Sealed<T>> {
    type Given<'g> = Option<&'g T>;
}

impl<T: Body + 'static> Stored for Option<Sealed<T>> {
    const STYLE: Option<Style> = Some(T::STYLE);
    #[cfg(test)]
    const NULLABLE: bool = true;

    fn take(found: ValueRef<'_>, place: Place) -> Option<Self> {
        match found {
            ValueRef::Null => Some(None),
            found => Some(Some(sealed(found, place))),
        }
    }

    fn give(given: Option<&T>, key: &DataKey, place: Place) -> Result<Value, StoreError> {
        given.map_or(Ok(Value::Null), |value| seal(value, key, place))
    }
}

/// A row's columns, taken one after the other in the order of [`Def::names`]
pub(crate) struct Cells<'r, 's> {
    row: &'r rusqlite::Row<'s>,
    table: &'static str,
    at: usize,
}

impl<'r, 's> Cells<'r, 's> {
    fn new(table: &'static str, row: &'r rusqlite::Row<'s>) -> Self {
        Self { row, table, at: 0 }
    }

    fn next<T: Stored>(&mut self, column: &'static str) -> Result<T, StoreError> {
        let table = self.table;
        let found = self.row.get_ref(self.at)?;
        self.at += 1;
        T::take(found, Place { table, column }).ok_or(StoreError::Body { table, column })
    }
}

/// How a row is made of what a statement found
type Reader<R> = fn(&rusqlite::Row<'_>) -> Result<R, StoreError>;

/// What holds a row of `t` to its owner `?1`; every row, for a table of the whole install
fn owned(def: &Def) -> String {
    if def.whole {
        // `?1` is bound all the same, with nothing
        return "?1 IS NULL".to_owned();
    }
    if let Some(own) = def.own.first() {
        return format!("t.\"{own}\" IS ?1");
    }
    match def.through.first() {
        Some((parent, via)) => format!(
            "EXISTS(SELECT 1 FROM \"{parent}\" AS p WHERE p.\"id\" = t.\"{via}\" AND p.\"profile_id\" IS ?1)"
        ),
        None => "0".to_owned(),
    }
}

/// What holds a row of `t` to those `reader` sees: the shared ones and its own, the shared ones alone for no reader.
/// Nothing, for a table whose rows are all shared. The reader is a number, so it can stand in the statement
fn seen(def: &Def, reader: Option<i64>) -> String {
    let Some(column) = def.private.first() else {
        return String::new();
    };
    match reader {
        Some(reader) => format!(" AND (t.\"{column}\" IS NULL OR t.\"{column}\" IS {reader})"),
        None => format!(" AND t.\"{column}\" IS NULL"),
    }
}

/// The row of the key `?2` that is the profile `?1`'s
fn one(def: &Def, of: Owner) -> String {
    let (owned, seen) = (owned(def), seen(def, of.reader));
    format!("{owned} AND t.\"{}\" IS ?2{seen}", def.key)
}

/// A profile's rows
fn select(def: &Def) -> String {
    let columns: Vec<String> = def
        .names()
        .iter()
        .map(|name| format!("t.\"{name}\""))
        .collect();
    let (columns, table, owned) = (columns.join(", "), def.table, owned(def));
    format!("SELECT {columns} FROM \"{table}\" AS t WHERE {owned}")
}

/// The `rowid`s of a profile's rows, in order
fn numbers(def: &Def, of: Owner) -> String {
    let (table, owned, seen) = (def.table, owned(def), seen(def, of.reader));
    format!("SELECT t.rowid FROM \"{table}\" AS t WHERE {owned}{seen} ORDER BY t.rowid")
}

/// The row of the `rowid` `?2`, if it is still the profile's
fn numbered(def: &Def) -> String {
    format!("{} AND t.rowid = ?2", select(def))
}

fn get<R>(
    def: &Def,
    db: &Connection,
    of: Owner,
    key: Value,
    read: Reader<R>,
) -> Result<Option<R>, StoreError> {
    let (select, seen) = (select(def), seen(def, of.reader));
    let mut statement = db.prepare(&format!("{select} AND t.\"{}\" IS ?2{seen}", def.key))?;
    let mut rows = statement.query(params![of.profile, key])?;
    rows.next()?.map(read).transpose()
}

/// A profile's rows, read one at a time as they are asked for: those it had when this was made, but for any removed
/// since. A row that can't be read is an error in its place, and those after it still come
pub struct OfProfile<'a, R> {
    one: Statement<'a>,
    profile: Option<i64>,
    /// The `rowid`s still to come: 8 bytes a row, and no more of the table than that
    left: std::vec::IntoIter<i64>,
    read: Reader<R>,
}

impl<R> fmt::Debug for OfProfile<'_, R> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("OfProfile")
    }
}

impl<R> OfProfile<'_, R> {
    fn row(&mut self, rowid: i64) -> Result<Option<R>, StoreError> {
        let mut rows = self.one.query(params![self.profile, rowid])?;
        rows.next()?.map(self.read).transpose()
    }
}

impl<R> Iterator for OfProfile<'_, R> {
    type Item = Result<R, StoreError>;

    fn next(&mut self) -> Option<Self::Item> {
        loop {
            let rowid = self.left.next()?;
            if let Some(row) = self.row(rowid).transpose() {
                return Some(row);
            }
        }
    }
}

fn of_profile<'a, R>(
    def: &Def,
    db: &'a Connection,
    of: Owner,
    read: Reader<R>,
) -> Result<OfProfile<'a, R>, StoreError> {
    let profile = of.profile;
    let left = db
        .prepare(&numbers(def, of))?
        .query_map([profile], |row| row.get(0))?
        .collect::<Result<Vec<i64>, _>>()?;
    Ok(OfProfile {
        one: db.prepare(&(numbered(def) + &seen(def, of.reader)))?,
        profile,
        left: left.into_iter(),
        read,
    })
}

/// Refuses a value that names a row of another profile, or none
fn same_profile(
    def: &Def,
    db: &Connection,
    profile: Option<i64>,
    values: &[(&'static str, Value)],
) -> Result<(), StoreError> {
    // A row of no profile in a table with its own `profile_id` is an admin's, for every profile: a lab map an admin
    // changed keeps the import it was made from, whoever's that is (`db.py` step 41), and its undo makes it again with it
    // (`labmap.undo`). So it need only name a row that is there. A row that belongs through another never does.
    let anyones = profile.is_none() && !def.own.is_empty();
    for (name, value) in values {
        if *value == Value::Null {
            continue;
        }
        let owner = def.through.iter().filter(|(_, via)| via == name);
        let named = def.cols.iter().filter(|column| column.name == *name);
        let parents = owner
            .map(|(parent, _)| parent)
            .chain(named.flat_map(|column| column.parent));
        for parent in parents {
            // kept prepared, as the insert is: an import asks this once and more for each of its rows
            let mut asked = db.prepare_cached(&format!(
                "SELECT EXISTS(SELECT 1 FROM \"{parent}\" WHERE \"id\" IS ?1 AND (?3 OR \"profile_id\" IS ?2))"
            ))?;
            let there: bool =
                asked.query_row(params![value, profile, anyones], |row| row.get(0))?;
            if !there {
                return Err(StoreError::Constraint);
            }
        }
    }
    Ok(())
}

/// Makes a row of `values`, the profile added where the table has a column for it, and returns its key. A key that is a
/// whole number is the one given, or with none given the row's own number: neither needs the row asked back, which costs
/// more than half of what an insert does
fn insert<K: Stored>(
    def: &Def,
    write: &Write<'_>,
    of: Owner,
    mut values: Vec<(&'static str, Value)>,
) -> Result<K, StoreError> {
    let db = write.db()?;
    let profile = of.profile;
    same_profile(def, db, profile, &values)?;
    if let Some(own) = def.own.first() {
        values.push((own, profile.map_or(Value::Null, Value::Integer)));
    }
    let names: Vec<String> = values
        .iter()
        .map(|(name, _)| format!("\"{name}\""))
        .collect();
    let marks = vec!["?"; values.len()].join(", ");
    let mut sql = format!(
        "INSERT INTO \"{}\"({}) VALUES({marks})",
        def.table,
        names.join(", ")
    );
    let given = params_from_iter(values.iter().map(|(_, value)| value));
    if K::INTEGER {
        let named = values.iter().find(|(name, _)| *name == def.key);
        let named = match named {
            Some((_, Value::Integer(key))) => Some(*key),
            _ => None,
        };
        if db.prepare_cached(&sql)?.execute(given)? == 0 {
            return Err(StoreError::Constraint);
        }
        let place = Place {
            table: def.table,
            column: def.key,
        };
        let key = named.unwrap_or_else(|| db.last_insert_rowid());
        let key = K::take(ValueRef::Integer(key), place);
        return key.ok_or(StoreError::Body {
            table: def.table,
            column: def.key,
        });
    }
    sql.push_str(&format!(" RETURNING \"{}\"", def.key));
    let mut statement = db.prepare_cached(&sql)?;
    let mut rows = statement.query(given)?;
    let row = rows.next()?.ok_or(StoreError::Constraint)?;
    Cells::new(def.table, row).next(def.key)
}

fn update(
    def: &Def,
    write: &Write<'_>,
    of: Owner,
    key: Value,
    changes: Vec<(&'static str, Value)>,
) -> Result<bool, StoreError> {
    let db = write.db()?;
    let profile = of.profile;
    same_profile(def, db, profile, &changes)?;
    let (table, one) = (def.table, one(def, of));
    if changes.is_empty() {
        return Ok(db.query_row(
            &format!("SELECT EXISTS(SELECT 1 FROM \"{table}\" AS t WHERE {one})"),
            params![profile, key],
            |row| row.get(0),
        )?);
    }
    let set: Vec<String> = changes
        .iter()
        .zip(3..)
        .map(|((name, _), at)| format!("\"{name}\" = ?{at}"))
        .collect();
    let first = [profile.map_or(Value::Null, Value::Integer), key];
    let values = first.iter().chain(changes.iter().map(|(_, value)| value));
    let changed = db.execute(
        &format!("UPDATE \"{table}\" AS t SET {} WHERE {one}", set.join(", ")),
        params_from_iter(values),
    )?;
    Ok(changed > 0)
}

fn delete(def: &Def, write: &Write<'_>, of: Owner, key: Value) -> Result<bool, StoreError> {
    let (table, one) = (def.table, one(def, of));
    let changed = write.db()?.execute(
        &format!("DELETE FROM \"{table}\" AS t WHERE {one}"),
        params![of.profile, key],
    )?;
    Ok(changed > 0)
}

/// Declares a group of tables, listed under the name given first.
///
/// A table is its name in SQL, then:
/// - `key column: type = new;`: the column a row is named by, its type, and the type given for a new row
///   (`Option<i64>`: SQLite gives the id where there is none; `rowid` for a table with no column that names one row).
///   With no `= new`, a new row has no field for it: the id is always SQLite's.
/// - whose a row is, one of: `profile column: type;`, its own column (`profile_id`, `Option<i64>` where a row may be
///   nobody's; `user_id` for an account's); `through table(column);`, the table a row belongs to, which has a
///   `profile_id`, and the column that names it; `install;`, nobody's, and the functions take no owner and `all`
///   stands for `of_profile`.
/// - after a `profile` clause, as needed: `private column;`, the column that says which account a row is kept to
///   (the functions take the reader after the owner, and are for the group's own file to hand out); `guarded delete;`,
///   a `delete` for that file alone, where the schema would remove with a row what is not the caller's to remove;
///   `gives Type;`, what a row is handed out as, made of its `Row` by `From`.
/// - `cols { Change field: type, }`: the other columns, each with the name of its change. `field as "name"` where the
///   column's name in SQL can't be a field's. `=> table` after the type says the column names a row there, which is to
///   be the same profile's: for a profile's table alone.
/// - `fixed { Change field: type, }`, if any: columns a new row is given and `update` has no change for. One of these
///   has neither `as "name"` nor `=> table`.
///
/// The owner is given as a [`ProfileId`] or a [`UserId`], by the owner column, and the list of an account's table is
/// `of_user` where another's is `of_profile`.
macro_rules! table {
    (
        @table $list:ident [$($about:tt)*] $module:ident
        key $key:ident: $kty:ty $(= $new:ty)?;
        profile $own:ident: $pty:ident $(<$inner:ident>)?;
        $(gives $gives:ty;)?
        cols { $($cols:tt)* }
        $(fixed { $($fixed:tt)* })?
    ) => {
        table! {
            @module $list [$($about)*] $module ($key, $kty, [$($new)?]) own [$own: $pty $(<$inner>)?] through [] whole [false]
            private [] gives [$($gives)?] vis [pub] delete [pub]
            walk [$own] owner [owner: table!(@arg $own $pty $($inner)?),] [Owner::of(crate::rows::Number::number(owner))]
            cols { $($cols)* } fixed [$($($fixed)*)?]
        }
    };
    (
        @table $list:ident [$($about:tt)*] $module:ident
        key $key:ident: $kty:ty $(= $new:ty)?;
        profile $own:ident: $pty:ident $(<$inner:ident>)?;
        private $private:ident;
        $(gives $gives:ty;)?
        cols { $($cols:tt)* }
        $(fixed { $($fixed:tt)* })?
    ) => {
        table! {
            @module $list [$($about)*] $module ($key, $kty, [$($new)?]) own [$own: $pty $(<$inner>)?] through [] whole [false]
            private [$private] gives [$($gives)?] vis [pub(super)] delete [pub(super)]
            walk [$own]
            owner [owner: table!(@arg $own $pty $($inner)?), reader: Option<crate::rows::UserId>,]
            [Owner::seen(crate::rows::Number::number(owner), crate::rows::Number::number(reader))]
            cols { $($cols)* } fixed [$($($fixed)*)?]
        }
    };
    (
        @table $list:ident [$($about:tt)*] $module:ident
        key $key:ident: $kty:ty $(= $new:ty)?;
        profile $own:ident: $pty:ident $(<$inner:ident>)?;
        guarded delete;
        $(gives $gives:ty;)?
        cols { $($cols:tt)* }
        $(fixed { $($fixed:tt)* })?
    ) => {
        table! {
            @module $list [$($about)*] $module ($key, $kty, [$($new)?]) own [$own: $pty $(<$inner>)?] through [] whole [false]
            private [] gives [$($gives)?] vis [pub] delete [pub(super)]
            walk [$own] owner [owner: table!(@arg $own $pty $($inner)?),] [Owner::of(crate::rows::Number::number(owner))]
            cols { $($cols)* } fixed [$($($fixed)*)?]
        }
    };
    (
        @table $list:ident [$($about:tt)*] $module:ident
        key $key:ident: $kty:ty $(= $new:ty)?;
        through $parent:ident($via:ident);
        cols { $($cols:tt)* }
        $(fixed { $($fixed:tt)* })?
    ) => {
        table! {
            @module $list [$($about)*] $module ($key, $kty, [$($new)?]) own [] through [$parent $via] whole [false]
            private [] gives [] vis [pub] delete [pub]
            walk [profile_id] owner [owner: crate::rows::ProfileId,] [Owner::of(crate::rows::Number::number(owner))]
            cols { $($cols)* } fixed [$($($fixed)*)?]
        }
    };
    (
        @table $list:ident [$($about:tt)*] $module:ident
        key $key:ident: $kty:ty $(= $new:ty)?;
        install;
        cols { $($cols:tt)* }
        $(fixed { $($fixed:tt)* })?
    ) => {
        table! {
            @module $list [$($about)*] $module ($key, $kty, [$($new)?]) own [] through [] whole [true]
            private [] gives [] vis [pub] delete [pub]
            walk [install] owner [] [Owner::of(None)] cols { $($cols)* } fixed [$($($fixed)*)?]
        }
    };
    (@arg profile_id i64) => {
        crate::rows::ProfileId
    };
    (@arg profile_id Option i64) => {
        Option<crate::rows::ProfileId>
    };
    (@arg user_id i64) => {
        crate::rows::UserId
    };
    (@arg user_id Option i64) => {
        Option<crate::rows::UserId>
    };
    (@walk profile_id $($rest:tt)*) => {
        table!(@walker of_profile $($rest)*);
    };
    (@walk user_id $($rest:tt)*) => {
        table!(@walker of_user $($rest)*);
    };
    (@walk install $($rest:tt)*) => {
        table!(@walker all $($rest)*);
    };
    (@walker $name:ident [$($vis:tt)*] [$($param:tt)*] [$($owner:tt)*]) => {
        const _: () = {
            let _ = $name;
        };

        /// The owner's rows. `owner`: as for `get`
        $($vis)* fn $name<'a>(
            of: &Read<'a>,
            $($param)*
        ) -> Result<OfProfile<'a, Out>, StoreError> {
            rows::of_profile(&DEF, of.db, $($owner)*, out)
        }
    };
    (@gives []) => {
        /// What a row is handed out as
        pub type Out = Row;
    };
    (@gives [$gives:ty]) => {
        /// What a row is handed out as
        pub type Out = $gives;
    };
    (
        @module $list:ident [$($about:tt)*] $module:ident ($key:ident, $kty:ty, [$($new:ty)?])
        own [$($own:ident: $pty:ty)?] through [$($parent:ident $via:ident)?] whole [$whole:literal]
        private [$($private:ident)?] gives $gives:tt vis [$($vis:tt)*] delete [$($dvis:tt)*]
        walk [$walk:ident] owner [$($param:tt)*] [$($owner:tt)*]
        cols {
            $($change:ident $col:ident $(as $sql:literal)?: $ty:ty $(=> $names:ident)?,)+
        }
        fixed [$($fchange:ident $fcol:ident: $fty:ty,)*]
    ) => {
            $($about)*
            pub mod $module {
                use super::*;
                use crate::rows::{self, Cell, Cells, Column, Def, OfProfile, Owner, Plain, Stored};
                use crate::error::StoreError;
                use crate::sealed::Place;
                use crate::tx::{Read, Write};

                const TABLE: &str = stringify!($module);

                // the tables of a group bring the types of their columns in with this
                const _: fn() -> usize = || $list.len();

                pub(crate) const DEF: Def = Def {
                    table: TABLE,
                    key: stringify!($key),
                    own: &[$(stringify!($own))?],
                    #[cfg(test)]
                    own_null: &[$(<$pty as Stored>::NULLABLE)?],
                    whole: $whole,
                    private: &[$(stringify!($private))?],
                    through: &[$((stringify!($parent), stringify!($via)))?],
                    cols: &[$(Column {
                        name: rows::first(&[$($sql,)? stringify!($col)]),
                        #[cfg(test)]
                        field: stringify!($col),
                        #[cfg(test)]
                        change: stringify!($change),
                        #[cfg(test)]
                        null: <$ty as Stored>::NULLABLE,
                        #[cfg(test)]
                        integer: <$ty as Stored>::INTEGER,
                        parent: &[$(stringify!($names))?],
                        style: <$ty as Stored>::STYLE,
                        flag: <$ty as Stored>::FLAG,
                    }),+, $(Column {
                        name: stringify!($fcol),
                        #[cfg(test)]
                        field: stringify!($fcol),
                        #[cfg(test)]
                        change: stringify!($fchange),
                        #[cfg(test)]
                        null: <$fty as Stored>::NULLABLE,
                        #[cfg(test)]
                        integer: <$fty as Stored>::INTEGER,
                        parent: &[],
                        style: <$fty as Stored>::STYLE,
                        flag: <$fty as Stored>::FLAG,
                    }),*],
                };

                const _: () = assert!(
                    DEF.whole || !DEF.own.is_empty() || !DEF.through.is_empty(),
                    "a table needs `profile`, `through` or `install`"
                );

                /// A row as it is stored
                pub struct Row {
                    pub $key: $kty,
                    $(pub $own: $pty,)?
                    $(pub $col: $ty,)+
                    $(pub $fcol: $fty,)*
                }

                impl std::fmt::Debug for Row {
                    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                        f.write_str("Row")
                    }
                }

                /// What a new row holds
                pub struct New<'g> {
                    $(pub $key: <$new as Cell>::Given<'g>,)?
                    $(pub $col: <$ty as Cell>::Given<'g>,)+
                    $(pub $fcol: <$fty as Cell>::Given<'g>,)*
                }

                /// A column of a row, and what it is to hold
                pub enum Change<'g> {
                    $($change(<$ty as Cell>::Given<'g>),)+
                }

                fn read(row: &rusqlite::Row<'_>) -> Result<Row, StoreError> {
                    let mut cells = Cells::new(TABLE, row);
                    Ok(Row {
                        $key: cells.next(stringify!($key))?,
                        $($own: cells.next(stringify!($own))?,)?
                        $($col: cells.next(rows::first(&[$($sql,)? stringify!($col)]))?,)+
                        $($fcol: cells.next(stringify!($fcol))?,)*
                    })
                }

                table!(@gives $gives);

                fn out(row: &rusqlite::Row<'_>) -> Result<Out, StoreError> {
                    read(row).map(Out::from)
                }

                /// The row of that key, if it is the owner's. Where a table has an owner, `owner` is the number in its own
                /// column (a [`rows::ProfileId`] or a [`rows::UserId`]), or the profile's for a table that is `through`
                /// another
                $($vis)* fn get(
                    of: &Read<'_>,
                    $($param)*
                    key: <$kty as Cell>::Given<'_>,
                ) -> Result<Option<Out>, StoreError> {
                    let key = <$kty as Plain>::value(key);
                    rows::get(&DEF, of.db, $($owner)*, key, out)
                }

                table!(@walk $walk [$($vis)*] [$($param)*] [$($owner)*]);

                /// Makes a row of the owner's and returns its key. `owner`: as for `get`
                $($vis)* fn insert(
                    into: &Write<'_>,
                    $($param)*
                    new: &New<'_>,
                ) -> Result<$kty, StoreError> {
                    let key = into.keys.current();
                    let values = vec![
                        $((stringify!($key), <$new as Plain>::value(new.$key)),)?
                        $({
                            let column = rows::first(&[$($sql,)? stringify!($col)]);
                            let place = Place { table: TABLE, column };
                            (place.column, <$ty as Stored>::give(new.$col, key, place)?)
                        },)+
                        $({
                            let column = stringify!($fcol);
                            let place = Place { table: TABLE, column };
                            (place.column, <$fty as Stored>::give(new.$fcol, key, place)?)
                        },)*
                    ];
                    rows::insert(&DEF, into, $($owner)*, values)
                }

                /// Writes the columns named, and says whether the owner has such a row. `owner`: as for `get`
                $($vis)* fn update(
                    into: &Write<'_>,
                    $($param)*
                    key: <$kty as Cell>::Given<'_>,
                    changes: &[Change<'_>],
                ) -> Result<bool, StoreError> {
                    let sealing = into.keys.current();
                    let changes = changes
                        .iter()
                        .map(|change| match change {
                            $(Change::$change(given) => {
                                let column = rows::first(&[$($sql,)? stringify!($col)]);
                                let place = Place { table: TABLE, column };
                                let value = <$ty as Stored>::give(*given, sealing, place)?;
                                Ok((place.column, value))
                            })+
                        })
                        .collect::<Result<Vec<_>, StoreError>>()?;
                    let key = <$kty as Plain>::value(key);
                    rows::update(&DEF, into, $($owner)*, key, changes)
                }

                // a group may hand on only part of a table's module (`held`): naming the whole keeps the rest, which its
                // checks use, from being dead code
                const _: () = {
                    let _ = (get, insert, update, delete);
                    $(let _ = Change::$change;)+
                    const fn whole(row: &Row) {
                        let _ = (&row.$key, $(&row.$own,)? $(&row.$col,)+ $(&row.$fcol,)*);
                    }
                    let _ = whole;
                };

                /// Removes the row, and what the schema removes with it; says whether the owner had one. `owner`: as for `get`
                $($dvis)* fn delete(
                    from: &Write<'_>,
                    $($param)*
                    key: <$kty as Cell>::Given<'_>,
                ) -> Result<bool, StoreError> {
                    let key = <$kty as Plain>::value(key);
                    rows::delete(&DEF, from, $($owner)*, key)
                }
            }
    };
    (
        $list:ident:
        $(
            $(#[$about:meta])*
            $module:ident { $($body:tt)* }
        )+
    ) => {
        $(
            table!(@table $list [$(#[$about])*] $module $($body)*);
        )+

        /// The tables of this group
        pub(crate) const $list: &[&crate::rows::Def] = &[$(&$module::DEF),+];
    };
}
pub(crate) use table;

#[cfg(test)]
#[path = "../../tests/unit/rows.rs"]
mod tests;
