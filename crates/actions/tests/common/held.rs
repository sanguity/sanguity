//! A recording's rows and files put into a desk, and what a desk holds written as a recording writes it: sealed values
//! opened, JSON columns read, the data folder written `<data>`

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

use actions::Desk;
use pycompat::json::{self, Int, Options, Style, Value};
use store::gate::SEALED_COLUMNS;
use store::raw::{self, Cell, Cells, Change};
use vault::seal::{self, FIELD};

use super::Made;

/// (table, columns) holding JSON (tools/recorder/layers/rows.py)
const JSON: &str = "activity:detail claim_appeals:body connect_pending:kinds \
    connections:secret,report,cursor,pending_cursor,kinds,attach cost_bills:body cost_marks:value cost_plans:body \
    csv_maps:mapping doc_catalog:body doc_links:body doc_rules:body edits:value events:body,detail,cost \
    family_entries:body followups:body import_undos:entry imports:meta,note insurance_plans:body \
    jobs:warnings,summary,keep,labs,same,units journal:body labmap_changes:value labmaps:source look_marks:value \
    med_doses:body med_entries:body med_reminders:body med_supply:body records_requests:body results:body \
    same_results:value series:body settings:value,sealed share_links:scope sync_changes:previous sync_removed:row \
    sync_skipped:detail unit_choices:value uploads:manifest visit_prep_items:body visit_preps:body";

/// Tables a step's rows leave out; what changes there is only named
pub const LEFT_OUT: &[&str] = &[
    "sessions",
    "devices",
    "passkeys",
    "recovery_codes",
    "signin_failures",
    "oidc_identities",
    "smart_clients",
    "backup_runs",
    "offsite_copies",
    "offsite_runs",
    "update_runs",
];

/// The columns of `users` a recording holds
pub const USERS: &[&str] = &["id", "username", "is_admin", "disabled", "created"];

/// The lock of the folder's holder, there from the start here and made by 0.4.2's restore alone: it says nothing
pub const LOCK: &str = "app.lock";

/// The largest file read back
const MOST: u64 = 64 << 20;

fn json_column(table: &str, column: &str) -> bool {
    JSON.split_ascii_whitespace()
        .filter_map(|one| one.split_once(':'))
        .any(|(of, columns)| of == table && columns.split(',').any(|c| c == column))
}

pub fn parsed(text: &str) -> Made<Value> {
    let options = Options {
        max_depth: 128,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

/// A recorded value as the data it stands for: a key the canonical form wrote with a second `~` has one
pub fn plain(value: Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.into_iter().map(plain).collect()),
        Value::Object(map) => {
            let pairs = map.iter().map(|(key, item)| {
                let key = key.as_str();
                let key = match key.strip_prefix('~') {
                    Some(rest) if rest.starts_with('~') => rest,
                    _ => key,
                };
                (key.to_owned(), plain(item.clone()))
            });
            Value::Object(pairs.collect())
        }
        other => other,
    }
}

/// Every table's rows, and every file of the data folder by its path, as a recording holds them
#[derive(Clone, Default)]
pub struct Held {
    pub tables: BTreeMap<String, Vec<Value>>,
    pub files: BTreeMap<String, Value>,
}

fn data(desk: &Desk) -> Made<String> {
    let data = desk.store().folder().data();
    Ok(data.to_str().ok_or("a data folder's name")?.to_owned())
}

/// `value` with each sealed text in it opened, and the data folder written `<data>`
fn opened(desk: &Desk, data: &str, value: Value) -> Made<Value> {
    Ok(match value {
        Value::Str(text) if text.starts_with(FIELD) => {
            Value::Str(seal::open_field(desk.store().keys(), &text)?.replace(data, "<data>"))
        }
        Value::Str(text) => Value::Str(text.replace(data, "<data>")),
        Value::Array(items) => {
            let items = items.into_iter().map(|one| opened(desk, data, one));
            Value::Array(items.collect::<Made<_>>()?)
        }
        Value::Object(map) => {
            let mut out = Vec::new();
            for (key, item) in map.iter() {
                out.push((key.as_str().to_owned(), opened(desk, data, item.clone())?));
            }
            Value::Object(out.into_iter().collect())
        }
        other => other,
    })
}

/// An error where a value inside a column's JSON is sealed, which no column's is but a removed row's
fn sealed_inside(value: &Value) -> bool {
    match value {
        Value::Str(text) => text.starts_with(FIELD),
        Value::Array(items) => items.iter().any(sealed_inside),
        Value::Object(map) => map.iter().any(|(_, item)| sealed_inside(item)),
        _ => false,
    }
}

/// A stored value of a column as a recording holds it. As the recorder does, an error where a column that is sealed
/// holds what isn't, or another one what is
fn read_cell(desk: &Desk, data: &str, table: &str, column: &str, cell: &Cell) -> Made<Value> {
    let value = match cell {
        Cell::Null => return Ok(Value::Null),
        Cell::Int(n) => Value::Int(Int::Small(*n)),
        Cell::Real(x) => Value::Float(*x),
        Cell::Text(text) => Value::Str(text.clone()),
        Cell::Blob(_) => return Err(format!("{table}.{column}: bytes").into()),
    };
    // `meta` says of each of its values whether it is sealed
    let column_sealed = SEALED_COLUMNS.contains(&(table, column));
    let empty = matches!(cell, Cell::Text(text) if text.is_empty());
    let sealed = matches!(cell, Cell::Text(text) if text.starts_with(FIELD));
    if table != "meta" && !empty && sealed != column_sealed {
        let found = if sealed { "sealed" } else { "not sealed" };
        return Err(format!("{table}.{column}: a value that is {found}").into());
    }
    let value = opened(desk, data, value)?;
    match value {
        Value::Str(text) if json_column(table, column) => {
            let read = parsed(&text)?;
            if read == Value::Null {
                return Ok(Value::Object(
                    [("~null", Value::Str("json".to_owned()))]
                        .into_iter()
                        .collect(),
                ));
            }
            if (table, column) != ("sync_removed", "row") && table != "meta" && sealed_inside(&read)
            {
                return Err(format!("{table}.{column}: a sealed value inside it").into());
            }
            opened(desk, data, read)
        }
        value => Ok(value),
    }
}

fn row(desk: &Desk, data: &str, table: &str, cells: &Cells) -> Made<Value> {
    let mut out = Vec::new();
    for (column, cell) in cells {
        // the repairs and the pepper are sealed inside `meta`, which says so of each value
        if table == "meta" && column == "v" {
            let sealed = matches!(cell, Cell::Text(text) if text.starts_with(FIELD));
            out.push(("sealed".to_owned(), Value::Bool(sealed)));
        }
        out.push((column.clone(), read_cell(desk, data, table, column, cell)?));
    }
    Ok(Value::Object(out.into_iter().collect()))
}

/// The database's own files
const DATABASE: [&str; 4] = [
    "sanguity.db",
    "sanguity.db-wal",
    "sanguity.db-shm",
    "sanguity.db-journal",
];

/// Whether a file of the data folder is one a recording looks for: not the database's, the keys or what is passing
fn watched(top: &Path, path: &Path) -> bool {
    let inside = path.strip_prefix(top).ok();
    let first = inside.and_then(|p| p.components().next());
    let first = first.and_then(|c| c.as_os_str().to_str());
    let name = path.file_name().and_then(|name| name.to_str());
    !matches!(first, Some("keys" | "tmp"))
        && name.is_some_and(|name| !DATABASE.contains(&name) && name != LOCK)
}

fn walk(folder: &Path, out: &mut Vec<PathBuf>) -> Made<()> {
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() {
            walk(&entry.path(), out)?;
        } else {
            out.push(entry.path());
        }
    }
    Ok(())
}

fn file(desk: &Desk, path: &Path) -> Made<Value> {
    let bytes = fs::read(path)?;
    let sealed = bytes.starts_with(seal::MAGIC) || bytes.starts_with(vault::stream::MAGIC);
    let bytes = match sealed {
        true => vault::stream::read_file(path, desk.store().keys(), MOST)?,
        false => bytes,
    };
    let pairs = [
        ("sealed", Value::Bool(sealed)),
        ("base64", Value::Str(vault::base::encode(&bytes))),
    ];
    Ok(Value::Object(pairs.into_iter().collect()))
}

/// The files left among what is passing
pub fn temporaries(desk: &Desk) -> Made<Vec<PathBuf>> {
    let folder = desk.store().folder().data().join("tmp");
    let mut out = Vec::new();
    if folder.exists() {
        walk(&folder, &mut out)?;
    }
    Ok(out)
}

/// What `desk` holds now
pub fn held(desk: &Desk) -> Made<Held> {
    let data = data(desk)?;
    let mut held = Held::default();
    for (table, rows) in raw::read(desk.store())? {
        let rows = rows.iter().map(|cells| row(desk, &data, &table, cells));
        let rows = rows.collect::<Made<Vec<_>>>()?;
        held.tables.insert(table, rows);
    }
    let top = desk.store().folder().data();
    let mut paths = Vec::new();
    walk(top, &mut paths)?;
    for path in paths.iter().filter(|path| watched(top, path)) {
        let name = path
            .to_str()
            .ok_or("a file's name")?
            .replacen(&data, "<data>", 1);
        held.files.insert(name, file(desk, path)?);
    }
    Ok(held)
}

/// A recorded value as the column stores it
fn cell(desk: &Desk, data: &str, table: &str, column: &str, value: &Value) -> Made<Cell> {
    let null = matches!(value, Value::Object(map) if map.len() == 1 && map.contains_key("~null"));
    let written = |value: &Value| {
        let style = Style {
            ascii: false,
            sort_keys: false,
            compact: true,
        };
        json::write(value, style).replace("<data>", data)
    };
    let stored = match value {
        Value::Null => Cell::Null,
        _ if null => Cell::Text("null".to_owned()),
        value if json_column(table, column) => Cell::Text(written(value)),
        Value::Bool(b) => Cell::Int(i64::from(*b)),
        Value::Int(Int::Small(n)) => Cell::Int(*n),
        Value::Float(x) => Cell::Real(*x),
        Value::Str(text) => Cell::Text(text.replace("<data>", data)),
        _ => return Err(format!("{table}.{column}: a value no column holds").into()),
    };
    match stored {
        Cell::Text(text) if !text.is_empty() && SEALED_COLUMNS.contains(&(table, column)) => {
            let key = desk.store().keys().current();
            Ok(Cell::Text(seal::seal_field(key, &text)?))
        }
        stored => Ok(stored),
    }
}

fn fields(value: &Value) -> Made<&json::Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("a row that is no object".into()),
    }
}

/// A recorded row as the table stores it; `meta` is sealed where the row says so
fn cells(desk: &Desk, table: &str, recorded: &Value) -> Made<Cells> {
    let data = data(desk)?;
    let map = fields(recorded)?;
    let mut out = Vec::new();
    for (column, value) in map.iter() {
        let column = column.as_str();
        if table == "meta" && column == "sealed" {
            continue;
        }
        let mut stored = cell(desk, &data, table, column, value)?;
        if table == "meta"
            && column == "v"
            && map.get("sealed") == Some(&Value::Bool(true))
            && let Cell::Text(text) = &stored
        {
            stored = Cell::Text(seal::seal_field(desk.store().keys().current(), text)?);
        }
        out.push((column.to_owned(), stored));
    }
    Ok(out)
}

/// Puts `row` in the place of the one whose `column` is `key`, or with none removes that
pub fn set(desk: &Desk, table: &str, column: &str, key: &Value, row: Option<&Value>) -> Made<()> {
    let tables = raw::read(desk.store())?;
    let rows = tables.into_iter().find(|(name, _)| name == table);
    let rows = rows.map_or_else(Vec::new, |(_, rows)| rows);
    let of = Value::Object([(column.to_owned(), key.clone())].into_iter().collect());
    let mut changes: Vec<Change> = removal(desk, table, &of, &rows)?.into_iter().collect();
    if let Some(row) = row {
        changes.push(Change::Insert {
            table: table.to_owned(),
            cells: cells(desk, table, row)?,
        });
    }
    Ok(raw::change(desk.store(), &changes)?)
}

/// Empties a table
pub fn clear(desk: &Desk, table: &str) -> Made<()> {
    let tables = raw::read(desk.store())?;
    let rows = tables.into_iter().find(|(name, _)| name == table);
    let changes: Vec<Change> = rows
        .map_or_else(Vec::new, |(_, rows)| rows)
        .into_iter()
        .map(|key| Change::Delete {
            table: table.to_owned(),
            key,
        })
        .collect();
    Ok(raw::change(desk.store(), &changes)?)
}

/// Puts recorded rows into a table
pub fn insert(desk: &Desk, tables: &[(&str, &[Value])]) -> Made<()> {
    let mut changes = Vec::new();
    for (table, rows) in tables {
        for row in *rows {
            changes.push(Change::Insert {
                table: (*table).to_owned(),
                cells: cells(desk, table, row)?,
            });
        }
    }
    Ok(raw::change(desk.store(), &changes)?)
}

/// `n` copies of row `id` of `table`, each with an id of its own, its sealed values as they are
pub fn fill(desk: &Desk, table: &str, id: i64, times: i64) -> Made<()> {
    let tables = raw::read(desk.store())?;
    let of = tables.into_iter().find(|(name, _)| name == table);
    let row = of.and_then(|(_, rows)| {
        rows.into_iter()
            .find(|row| row.contains(&("id".to_owned(), Cell::Int(id))))
    });
    let mut row = row.ok_or("the row to copy")?;
    row.retain(|(column, _)| column != "id");
    let changes: Vec<Change> = (0..times)
        .map(|_| Change::Insert {
            table: table.to_owned(),
            cells: row.clone(),
        })
        .collect();
    Ok(raw::change(desk.store(), &changes)?)
}

/// What picks out one row of a table without ids, where the recorded row is whole
fn key_of(table: &str) -> &'static [&'static str] {
    match table {
        "meta" => &["k"],
        "sqlite_sequence" => &["name"],
        _ => &[],
    }
}

/// The stored row `recorded` is, to be removed
fn removal(desk: &Desk, table: &str, recorded: &Value, stored: &[Cells]) -> Made<Option<Change>> {
    let data = data(desk)?;
    let map = fields(recorded)?;
    let named: &[&str] = match key_of(table) {
        [] if map.contains_key("id") => &["id"],
        named => named,
    };
    for cells_of in stored {
        let read = row(desk, &data, table, cells_of)?;
        let read = fields(&read)?;
        let same = match named {
            [] => map.iter().all(|(c, v)| read.get(c) == Some(v)),
            named => named.iter().all(|c| read.get(c) == map.get(c)),
        };
        if same {
            // by what names it alone: removing another row first may have changed the rest
            let names = |c: &str| named.is_empty() || named.contains(&c);
            let key = cells_of.iter().filter(|(c, _)| names(c)).cloned();
            return Ok(Some(Change::Delete {
                table: table.to_owned(),
                key: key.collect(),
            }));
        }
    }
    Ok(None)
}

fn named<'a>(row: &'a Value, column: &str) -> Option<&'a Value> {
    match row {
        Value::Object(map) => map.get(column),
        _ => None,
    }
}

/// A list of a step's rows; None where it is written short
fn listed<'a>(rows: &'a json::Object, which: &str) -> Option<&'a [Value]> {
    match rows.get(which) {
        None => Some(&[]),
        Some(Value::Array(rows)) => Some(rows),
        Some(_) => None,
    }
}

/// Makes the changes a step recorded, its `rows` and `files`. False where they can't be: a list written short, or a
/// row to remove that the recording never showed being put in
pub fn carry(desk: &Desk, rows: &Value, files: &[Value]) -> Made<bool> {
    let stored: BTreeMap<String, Vec<Cells>> = raw::read(desk.store())?.into_iter().collect();
    let mut changes = Vec::new();
    let mut later = Vec::new();
    for (table, of) in fields(rows)?.iter() {
        let table = table.as_str();
        let of = fields(of)?;
        let (Some(new), Some(gone), Some(changed)) =
            (listed(of, "new"), listed(of, "gone"), listed(of, "changed"))
        else {
            return Ok(false);
        };
        let before = stored.get(table).map_or(&[][..], Vec::as_slice);
        for row in gone {
            let set_anew = table == "sqlite_sequence"
                && new
                    .iter()
                    .any(|one| named(one, "name") == named(row, "name"));
            if !set_anew {
                let Some(removed) = removal(desk, table, row, before)? else {
                    return Ok(false);
                };
                changes.push(removed);
            }
        }
        for row in changed {
            let mut set = cells(desk, table, row)?;
            let key: Cells = set.iter().filter(|(c, _)| c == "id").cloned().collect();
            set.retain(|(c, _)| c != "id");
            if !set.is_empty() {
                changes.push(Change::Update {
                    table: table.to_owned(),
                    key,
                    cells: set,
                });
            }
        }
        for row in new {
            let insert = Change::Insert {
                table: table.to_owned(),
                cells: cells(desk, table, row)?,
            };
            // SQLite counts ids as rows go in, so its counts are put right once they are in
            if table == "sqlite_sequence" {
                later.push(row.clone());
            } else {
                changes.push(insert);
            }
        }
    }
    raw::change(desk.store(), &changes).map_err(|e| format!("{e}: {changes:?}"))?;
    let stored: BTreeMap<String, Vec<Cells>> = raw::read(desk.store())?.into_iter().collect();
    let before = stored.get("sqlite_sequence").map_or(&[][..], Vec::as_slice);
    let mut counts = Vec::new();
    for row in &later {
        // a count that rows already moved on is set, not put in beside
        let table = "sqlite_sequence".to_owned();
        let cells = cells(desk, &table, row)?;
        counts.push(match removal(desk, &table, row, before)? {
            Some(Change::Delete { key, .. }) => {
                let key = key.into_iter().filter(|(c, _)| c == "name").collect();
                Change::Update { table, key, cells }
            }
            _ => Change::Insert { table, cells },
        });
    }
    raw::change(desk.store(), &counts)?;
    carry_files(desk, files)?;
    Ok(true)
}

/// Writes or removes each file as recorded: `sealed` as it says, or as the rows layer holds one of `rows.json`
pub fn carry_files(desk: &Desk, files: &[Value]) -> Made<()> {
    let data = data(desk)?;
    for recorded in files {
        let recorded = fields(recorded)?;
        let Some(Value::Str(path)) = recorded.get("path") else {
            return Err("a file with no path".into());
        };
        let inside = path.starts_with("<data>/profiles/");
        let path = PathBuf::from(path.replacen("<data>", &data, 1));
        if recorded.get("gone").is_some() {
            fs::remove_file(path)?;
            continue;
        }
        let content = match recorded.get("content") {
            Some(content) => fields(content)?,
            None => recorded,
        };
        let bytes = match content.get("base64") {
            Some(Value::Str(text)) => {
                vault::base::decode_strict(text.as_bytes()).ok_or("a file's bytes")?
            }
            _ => {
                let style = Style {
                    ascii: false,
                    sort_keys: false,
                    compact: false,
                };
                let content = recorded.get("content").ok_or("a file's content")?;
                json::write(content, style).into_bytes()
            }
        };
        let sealed = match recorded.get("sealed") {
            Some(sealed) => *sealed == Value::Bool(true),
            None => inside,
        };
        if let Some(folder) = path.parent() {
            store::files::make_folders(folder)?;
        }
        match sealed {
            true => store::files::write_sealed(&path, desk.store().keys(), &bytes)?,
            false => store::files::write_private(&path, &bytes)?,
        }
    }
    Ok(())
}

/// The values of the rows' columns that are drawn at random: files' names, documents' ids and each listed row's version
pub fn drawn(desk: &Desk, held: &Held) -> Made<BTreeSet<String>> {
    let mut out = BTreeSet::new();
    let mut versions = Vec::new();
    for profile in held.tables.get("profiles").map_or(&[][..], Vec::as_slice) {
        if let Some(Value::Int(Int::Small(id))) = fields(profile)?.get("id") {
            let profile = store::rows::ProfileId(*id);
            let read = |r: &store::tx::Read<'_>| store::rows::versions::of_profile(r, profile);
            versions.push(desk.store().read(read)?);
        }
    }
    for (table, rows) in &held.tables {
        for row in rows {
            let row = fields(row)?;
            let named: &[&str] = match table.as_str() {
                "upload_files" => &["name", "file"],
                "documents" => &["id"],
                _ => &[],
            };
            for column in named {
                if let Some(Value::Str(value)) = row.get(column) {
                    out.insert(value.clone());
                }
            }
            if let Some(Value::Int(Int::Small(id))) = row.get("id") {
                let of = versions.iter().filter_map(|v| v.of(table, *id));
                out.extend(of.map(str::to_owned));
            }
        }
    }
    Ok(out)
}
