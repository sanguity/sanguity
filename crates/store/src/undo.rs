//! The rows an undo needs

use pycompat::json::{Int, Object, Value};
use rusqlite::types::Value as Given;
use rusqlite::{Connection, ffi, params, params_from_iter};
use vault::seal::FIELD;

use crate::activity::named;
use crate::error::StoreError;
use crate::rows::install::sync_changes;
use crate::rows::records::{imports, sync_removed};
use crate::rows::{ProfileId, UserId, declared, seal_clear, sealed_columns};
use crate::sealed::Kept;
use crate::tx::{Read, Write};

/// What a row of `sync_removed` took out
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum What {
    Event,
    Series,
    Meta,
}

impl What {
    /// As the column holds it
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Event => "event",
            Self::Series => "series",
            Self::Meta => "meta",
        }
    }
}

// a removal's (`sync._put_back`), then an import's on a phone (`phone_undo.tables`)
named! {
    /// The tables a row goes back into: those 0.4.2 puts rows back into, and no other
    Table {
        Events = "events",
        Series = "series",
        Results = "results",
        ClaimAppeals = "claim_appeals",
        CostBills = "cost_bills",
        CostMarks = "cost_marks",
        CostPlans = "cost_plans",
        CsvMaps = "csv_maps",
        DocCatalog = "doc_catalog",
        DocLinks = "doc_links",
        DocRules = "doc_rules",
        DocTags = "doc_tags",
        Edits = "edits",
        FamilyEntries = "family_entries",
        Followups = "followups",
        InsurancePlans = "insurance_plans",
        Journal = "journal",
        JournalPhotos = "journal_photos",
        JournalSpots = "journal_spots",
        LabmapChanges = "labmap_changes",
        Labmaps = "labmaps",
        LookMarks = "look_marks",
        MedDoses = "med_doses",
        MedEntries = "med_entries",
        MedReminders = "med_reminders",
        MedSupply = "med_supply",
        RecordsRequests = "records_requests",
        SameResults = "same_results",
        Settings = "settings",
        UnitChoices = "unit_choices",
        VisitPrepItems = "visit_prep_items",
        VisitPreps = "visit_preps",
    }
}

/// A row to be put back. No `Debug`: it holds a record
pub struct TakeBack<'a> {
    pub table: Table,
    /// The profile it came from
    pub profile: ProfileId,
    /// Its columns by name
    pub row: &'a Object,
    /// A row of the profile's that goes as this one comes
    pub instead: Option<i64>,
    /// The phone's person, whose own setting of units an import can bring
    pub person: Option<UserId>,
}

/// Whose changes are asked for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// What an import changed
    ByImport(i64),
    /// What was changed of a record
    OfEvent(i64),
    /// What was changed of an import's own lists
    OfImport(i64),
}

/// The settings key of the receiver's secret, which is not put back
const RECEIVER: &str = "_watch.receiver";

const UNDONE: StoreError = StoreError::Body {
    table: "imports",
    column: "note",
};

/// Keeps with the profile's import what it brought and changed, for its undo; none takes that away. Says whether the
/// profile has that import
pub fn note(
    into: &Write<'_>,
    profile: ProfileId,
    import: i64,
    note: Option<&Kept>,
) -> Result<bool, StoreError> {
    imports::update(into, profile, import, &[imports::Change::Note(note)])
}

/// What [`note`] kept with an upload's import: none where it kept nothing, `Body` where that can't be read, which is
/// another thing
pub fn noted(of: &Read<'_>, profile: ProfileId, import: i64) -> Result<Option<Kept>, StoreError> {
    let Some(row) = imports::get(of, profile, import)? else {
        return Ok(None);
    };
    match row.note {
        Some(sealed) if row.origin == "upload" && sealed.stored() != Some("") => {
            of.open(&sealed).map(Some).map_err(|_| UNDONE)
        }
        _ => Ok(None),
    }
}

/// The `id`s of the rows of `table` whose `column` is `number`, whoever's they are: each is then read as the profile's,
/// which leaves out another's
fn found(of: &Read<'_>, table: &str, column: &str, number: i64) -> Result<Vec<i64>, StoreError> {
    let sql = format!("SELECT id FROM {table} WHERE {column} = ?1 ORDER BY id");
    let mut statement = of.db.prepare(&sql)?;
    let found = statement.query_map([number], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// What rows were before they were changed, in the order they were changed. A row that can't be read is an error in its
/// place
pub fn previous(
    of: &Read<'_>,
    profile: ProfileId,
    changed: Changed,
) -> Result<Vec<Result<sync_changes::Row, StoreError>>, StoreError> {
    let (column, number) = match changed {
        Changed::ByImport(import) => ("import_id", import),
        Changed::OfEvent(event) => ("event_id", event),
        Changed::OfImport(import) => ("meta_import", import),
    };
    let ids = found(of, "sync_changes", column, number)?.into_iter();
    Ok(ids
        .filter_map(|id| sync_changes::get(of, profile, id).transpose())
        .collect())
}

/// What a removal took out, in the order it did
pub fn removed(
    of: &Read<'_>,
    profile: ProfileId,
    import: i64,
) -> Result<Vec<Result<sync_removed::Row, StoreError>>, StoreError> {
    let ids = found(of, "sync_removed", "import_id", import)?.into_iter();
    Ok(ids
        .filter_map(|id| sync_removed::get(of, profile, id).transpose())
        .collect())
}

/// A value of a row as SQLite takes it; none for what no column holds
fn plain(value: &Value) -> Option<Given> {
    Some(match value {
        Value::Null => Given::Null,
        Value::Bool(one) => Given::Integer(i64::from(*one)),
        Value::Int(Int::Small(number)) => Given::Integer(*number),
        Value::Float(number) | Value::Decimal(number, _) => Given::Real(*number),
        Value::Str(text) => Given::Text(text.clone()),
        Value::Int(Int::Big(_)) | Value::Array(_) | Value::Object(_) => return None,
    })
}

/// The row's `column`, where it holds a number
fn number(row: &Object, column: &str) -> Option<i64> {
    match row.get(column) {
        Some(Value::Int(Int::Small(number))) => Some(*number),
        _ => None,
    }
}

/// Whose a row that goes back is
#[derive(Clone, Copy)]
struct Owner {
    profile: Option<i64>,
    user: Option<i64>,
}

impl Owner {
    /// What holds a row of `table` to this owner `?2` (a profile) or `?3` (a person)
    fn holds(self) -> &'static str {
        match self.user {
            None => "profile_id = ?2 AND ?3 IS NULL",
            Some(_) => "profile_id IS NULL AND ?2 IS NULL AND user_id = ?3 AND key = 'units'",
        }
    }
}

/// The row's owner, or the refusal of a row that is not this profile's
fn owner(back: &TakeBack<'_>) -> Result<Owner, StoreError> {
    let ProfileId(profile) = back.profile;
    match back.row.get("profile_id") {
        None | Some(Value::Null) => {}
        Some(_) if number(back.row, "profile_id") == Some(profile) => {}
        Some(_) => return Err(StoreError::Constraint),
    }
    // an export can bring to a profile the units the person looks at, which are the person's own
    let units = back.table == Table::Settings
        && matches!(back.row.get("key"), Some(Value::Str(key)) if key == "units");
    if units {
        let UserId(person) = back.person.ok_or(StoreError::Constraint)?;
        return Ok(Owner {
            profile: None,
            user: Some(person),
        });
    }
    Ok(Owner {
        profile: Some(profile),
        user: None,
    })
}

/// The row's columns as they are to be written, each one of the table's. A removal's rows (`sync._put_back`) hold their
/// sealed columns as stored, to go back byte for byte whatever key sealed them; a phone's note holds the others' in the
/// clear, to be sealed here
fn columns(
    into: &Write<'_>,
    back: &TakeBack<'_>,
) -> Result<Vec<(&'static str, Option<Given>)>, StoreError> {
    let table = back.table.as_str();
    let there = declared()
        .into_iter()
        .find_map(|(name, columns)| (name == table).then_some(columns))
        .ok_or(StoreError::Constraint)?;
    let sealed: Vec<&str> = sealed_columns()
        .into_iter()
        .filter_map(|(of, column, _)| (of == table).then_some(column))
        .collect();
    let stored = matches!(back.table, Table::Events | Table::Series | Table::Results);
    let mut values = Vec::new();
    for (key, value) in back.row.iter() {
        let column = there
            .iter()
            .copied()
            .find(|column| *column == &**key)
            .ok_or(StoreError::Constraint)?;
        let value = if !sealed.contains(&column) {
            plain(value)
        } else {
            match value {
                Value::Null => Some(Given::Null),
                // the one taken for the other would be written in the clear, or sealed twice
                Value::Str(text) if text.starts_with(FIELD) != stored => {
                    return Err(StoreError::Constraint);
                }
                Value::Str(text) if stored => Some(Given::Text(text.clone())),
                Value::Str(text) => Some(Given::Text(seal_clear(
                    table,
                    column,
                    into.keys.current(),
                    text,
                )?)),
                _ => return Err(StoreError::Constraint),
            }
        };
        values.push((column, value));
    }
    Ok(values)
}

/// Whether the row of `table` numbered `id` is there, and where `profile` is given, is that one's
fn there(
    db: &Connection,
    table: &str,
    id: &Given,
    profile: Option<i64>,
) -> Result<bool, StoreError> {
    let sql = match profile {
        Some(_) => {
            format!("SELECT EXISTS(SELECT 1 FROM \"{table}\" WHERE id = ?1 AND profile_id IS ?2)")
        }
        None => format!("SELECT EXISTS(SELECT 1 FROM \"{table}\" WHERE id = ?1 AND ?2 IS NULL)"),
    };
    Ok(db.query_row(&sql, params![id, profile], |row| row.get(0))?)
}

/// The columns of `table` that name another row: the column, that row's table, and whether it goes empty as that goes
fn references(db: &Connection, table: &str) -> Result<Vec<(String, String, bool)>, StoreError> {
    let mut statement = db.prepare(
        "SELECT \"from\", \"table\", on_delete = 'SET NULL' FROM pragma_foreign_key_list(?1)",
    )?;
    let found = statement.query_map([table], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))?;
    Ok(found.collect::<Result<_, _>>()?)
}

/// The row `instead` where it is this owner's and has the number the row itself goes by
fn itself(db: &Connection, back: &TakeBack<'_>, owner: Owner) -> Result<Option<i64>, StoreError> {
    let Some(instead) = back.instead else {
        return Ok(None);
    };
    if number(back.row, "id") != Some(instead) {
        return Ok(None);
    }
    let (table, holds) = (back.table.as_str(), owner.holds());
    let there: bool = db.query_row(
        &format!("SELECT EXISTS(SELECT 1 FROM \"{table}\" WHERE id = ?1 AND {holds})"),
        params![instead, owner.profile, owner.user],
        |row| row.get(0),
    )?;
    Ok(there.then_some(instead))
}

/// The row `id` given these columns, where it is: what hangs on it stays
fn change(
    db: &Connection,
    table: &str,
    owner: Owner,
    id: i64,
    row: Vec<(&str, Given)>,
) -> Result<Option<i64>, StoreError> {
    let (names, values): (Vec<&str>, Vec<Given>) = row
        .into_iter()
        .filter(|(column, _)| *column != "id")
        .unzip();
    let set: Vec<String> = names
        .iter()
        .zip(4..)
        .map(|(column, at)| format!("\"{column}\" = ?{at}"))
        .collect();
    let first = [
        Given::Integer(id),
        owner.profile.map_or(Given::Null, Given::Integer),
        owner.user.map_or(Given::Null, Given::Integer),
    ];
    let sql = format!(
        "UPDATE \"{table}\" SET {} WHERE id = ?1 AND {}",
        set.join(", "),
        owner.holds()
    );
    db.execute(&sql, params_from_iter(first.into_iter().chain(values)))?;
    Ok(Some(id))
}

/// The row changed where it is, or `instead` removed and the row made. None: a value no column holds, or a row it names
/// that is another profile's
fn put(
    db: &Connection,
    back: &TakeBack<'_>,
    owner: Owner,
    values: Vec<(&'static str, Option<Given>)>,
) -> Result<Option<i64>, StoreError> {
    let table = back.table.as_str();
    let holds = owner.holds();
    let in_place = itself(db, back, owner)?;
    if let Some(instead) = back.instead
        && in_place.is_none()
    {
        db.execute(
            &format!("DELETE FROM \"{table}\" WHERE id = ?1 AND {holds}"),
            params![instead, owner.profile, owner.user],
        )?;
    }
    let mut row: Vec<(&str, Given)> = Vec::new();
    for (column, value) in values {
        let Some(value) = value else {
            return Ok(None);
        };
        row.push((column, value));
    }
    row.retain(|(column, _)| *column != "profile_id");
    row.push((
        "profile_id",
        owner.profile.map_or(Given::Null, Given::Integer),
    ));
    if back.table == Table::Settings {
        row.retain(|(column, _)| *column != "user_id");
        row.push(("user_id", owner.user.map_or(Given::Null, Given::Integer)));
    }
    // its own number, unless another row has that by now
    if let Some(at) = row.iter().position(|(column, _)| *column == "id")
        && let Some((_, id)) = row.get(at)
        && there(db, table, id, None)?
    {
        row.remove(at);
    }
    // what it names: a profile's row is to be this profile's, and one that goes empty is left empty where it is gone
    let of_profiles: Vec<&str> = declared()
        .into_iter()
        .filter_map(|(name, columns)| columns.contains(&"profile_id").then_some(name))
        .collect();
    for (from, parent, set_null) in references(db, table)? {
        if parent == "profiles" {
            continue;
        }
        let Some((_, value)) = row.iter_mut().find(|(column, _)| *column == from) else {
            continue;
        };
        if *value == Given::Null {
            continue;
        }
        let scope = of_profiles
            .contains(&parent.as_str())
            .then_some(back.profile.0);
        if !there(db, &parent, value, scope)? {
            if !set_null {
                return Ok(None);
            }
            *value = Given::Null;
        }
    }
    if let Some(id) = in_place {
        return change(db, table, owner, id, row);
    }
    let names: Vec<String> = row
        .iter()
        .map(|(column, _)| format!("\"{column}\""))
        .collect();
    let marks = vec!["?"; row.len()].join(", ");
    let sql = format!(
        "INSERT INTO \"{table}\"({}) VALUES({marks}) RETURNING id",
        names.join(", ")
    );
    let mut statement = db.prepare(&sql)?;
    let mut made = statement.query(params_from_iter(row.iter().map(|(_, value)| value)))?;
    let id = made.next()?.ok_or(StoreError::Constraint)?.get(0)?;
    Ok(Some(id))
}

/// Whether the failure is of the row itself, which is then left out
fn refused(error: &StoreError) -> bool {
    match error {
        StoreError::Constraint => true,
        // a text for a number that is the key
        StoreError::Sql { code } => *code & 0xff == ffi::SQLITE_MISMATCH,
        _ => false,
    }
}

/// [`take_back_row`] for an undo, which a row that is refused ends: `Constraint` for one the table won't take as for
/// one it may not write, so that the write the undo is in saves nothing. None: the receiver's secret alone, which is
/// passed over.
///
/// The refusal doesn't say which row it was, and the undo can't go on until the person has changed what stands in its
/// way: the caller names the row to them from its own [`TakeBack`]
pub fn put_back(into: &Write<'_>, back: &TakeBack<'_>) -> Result<Option<i64>, StoreError> {
    match take_back_row(into, back)? {
        None if !receivers_secret(back) => Err(StoreError::Constraint),
        made => Ok(made),
    }
}

/// Whether the row is the setting that holds the receiver's secret
fn receivers_secret(back: &TakeBack<'_>) -> bool {
    back.table == Table::Settings
        && matches!(back.row.get("key"), Some(Value::Str(key)) if key == RECEIVER)
}

/// Puts a whole row back (`phone_undo._put`, `sync._put_back`) and returns its number: its own, unless another row has
/// that by now. Where `instead` is the row's own number that row is changed where it is, so that nothing that hangs on it
/// goes. None where the table won't take it, or the row is the receiver's secret, and then `instead` stays as it was
///
/// `Constraint`, with nothing changed: a column the table hasn't, a row of another profile, a sealed column that is no
/// text, sealed text where the clear is held or the other way round, or a sealed setting that would come back in the clear
pub fn take_back_row(into: &Write<'_>, back: &TakeBack<'_>) -> Result<Option<i64>, StoreError> {
    let owner = owner(back)?;
    if receivers_secret(back) {
        return Ok(None);
    }
    let values = columns(into, back)?;
    let db = into.db()?;
    // a setting that is sealed stays so
    let plain_setting = back.table == Table::Settings
        && matches!(back.row.get("value"), Some(value) if *value != Value::Null);
    if plain_setting
        && let Some(instead) = back.instead
        && db.query_row(
            &format!(
                "SELECT EXISTS(SELECT 1 FROM settings WHERE id = ?1 AND {} AND sealed IS NOT NULL)",
                owner.holds()
            ),
            params![instead, owner.profile, owner.user],
            |row| row.get(0),
        )?
    {
        return Err(StoreError::Constraint);
    }
    db.execute_batch("SAVEPOINT put_back")?;
    let made = match put(db, back, owner, values) {
        Err(error) if refused(&error) => Ok(None),
        made => made,
    };
    if !matches!(made, Ok(Some(_))) {
        // where SQLite has ended the transaction by itself there is nothing to go back to, and the error says so
        let undone = db.execute_batch("ROLLBACK TO put_back");
        if made.is_ok() {
            undone?;
        }
    }
    if !db.is_autocommit() {
        db.execute_batch("RELEASE put_back")?;
    }
    made
}
