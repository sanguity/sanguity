//! A lab spreadsheet's columns matched by hand, and kept for the next one with the same header row (0.4.2's
//! `csvmap.py`).
//!
//! A person matches them while an import waits for it, and they are kept as that import is saved. A header row is found
//! by its names evened out; a file is read with kept columns only where its row is exactly the one kept

use pycompat::json::{Object, Value};
use pycompat::text::first;
use records::import::csv::mapper::check_columns;
use records::import::{Column, ColumnMap, Field, SavedLayout};
use records::keys::marks::csv_map;
use store::rows::ProfileId;
use store::rows::labs::{self, Hashed};
use store::rows::records::csv_maps;
use store::sealed::Kept;
use store::tx::{Read, Write};

use super::{Loaded, by, listed, object, opened, stamp, text, who, wrong};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;

/// The characters of a column's name, at most
const MAX_HEADER: usize = 200;

/// Columns kept for a header row
pub struct Layout {
    pub saved: SavedLayout,
    /// When they were last matched
    pub created: i64,
}

/// Columns a person matched in a header row, as the import that waited for them holds them
#[derive(Debug, Clone, Copy)]
pub struct Matched<'a> {
    /// The header row's names, a list of texts
    pub headers: &'a Value,
    /// `{"<index>": field}`
    pub columns: &'a Value,
    /// The kept columns they were offered from
    pub from: Option<i64>,
}

fn names(headers: &Value) -> Vec<&str> {
    fn name(name: &Value) -> Option<&str> {
        match name {
            Value::Str(name) => Some(name),
            _ => None,
        }
    }
    match headers {
        Value::Array(headers) => headers.iter().filter_map(name).collect(),
        _ => Vec::new(),
    }
}

fn hash(d: &Desk, c: &Call<'_>, headers: &Value) -> String {
    csv_map(d.ctx(c).pepper, &names(headers))
}

/// `{"<index>": field}`, in the columns' order
fn written(columns: &ColumnMap) -> Value {
    let place = |(field, column): &(Field, Column)| match column {
        Column::At(at) => Some((at.to_string(), text(field.name()))),
        Column::Named(_) => None,
    };
    Value::Object(columns.iter().filter_map(place).collect())
}

fn sealed(headers: &Value, columns: &ColumnMap, by: Option<&str>) -> Kept {
    let value = [
        ("headers", headers.clone()),
        ("columns", written(columns)),
        ("by", by.map_or(Value::Null, text)),
    ];
    Kept(Value::Object(value.into_iter().collect()))
}

fn layout(r: &Read<'_>, row: &csv_maps::Row) -> Result<Layout, ActionError> {
    let value = opened(r, &row.mapping)?;
    let of = |key: &str| value.get(key).unwrap_or(&Value::Null);
    // what was kept was checked: what no longer reads so can't be told
    let columns = check_columns(of("headers"), of("columns"));
    let columns = columns.map_err(|_| ActionError::Unreadable)?;
    Ok(Layout {
        saved: SavedLayout {
            id: row.id,
            headers: names(of("headers"))
                .into_iter()
                .map(str::to_owned)
                .collect(),
            columns,
        },
        created: row.created,
    })
}

/// Every layout kept for the profile, for its next spreadsheet to be read with
pub fn all(r: &Read<'_>, p: ProfileId) -> Result<Vec<Layout>, ActionError> {
    csv_maps::of_profile(r, p)?
        .map(|row| layout(r, &row?))
        .collect()
}

/// The columns kept for a header row, its names evened out
pub fn find(
    d: &Desk,
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    headers: &[&str],
) -> Result<Option<Layout>, ActionError> {
    let lookup = csv_map(d.ctx(c).pepper, headers);
    let Some(id) = labs::find(r, Hashed::CsvMaps, Some(p), &lookup)? else {
        return Ok(None);
    };
    let row = csv_maps::get(r, p, id)?;
    row.map(|row| layout(r, &row)).transpose()
}

/// Keeps the columns matched for `import`, in the write that saves it. The same as those they were offered from are
/// marked as used instead: the undo of the import that first had them matched leaves them
pub fn keep(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    matched: &Matched<'_>,
    import: i64,
) -> Result<i64, ActionError> {
    if let Some(from) = matched.from
        && let Some(row) = csv_maps::get(w, p, from)?
    {
        let kept = opened(w, &row.mapping)?;
        let columns = check_columns(matched.headers, matched.columns);
        let columns = columns.map_err(|error| wrong(error.said().to_owned()))?;
        if kept.get("headers") == Some(matched.headers)
            && kept.get("columns") == Some(&written(&columns))
        {
            used(w, c, p, &[from])?;
            return Ok(from);
        }
    }
    remember(d, w, c, p, matched, Some(import))
}

/// Keeps the columns matched in a header row; one matched before is changed in place, noting this import and used by
/// none since
pub fn remember(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    matched: &Matched<'_>,
    import: Option<i64>,
) -> Result<i64, ActionError> {
    let cut = |name: &Value| match name {
        Value::Str(name) => text(first(name, MAX_HEADER)),
        other => other.clone(),
    };
    let headers = match matched.headers {
        Value::Array(headers) => Value::Array(headers.iter().map(cut).collect()),
        other => other.clone(),
    };
    let columns = check_columns(&headers, matched.columns);
    let columns = columns.map_err(|error| wrong(error.said().to_owned()))?;
    let (now, (user, name)) = (c.seconds(), who(c));
    let mapping = &sealed(&headers, &columns, name);
    let lookup = &hash(d, c, &headers);
    if let Some(id) = labs::find(w, Hashed::CsvMaps, Some(p), lookup)? {
        let changes = [
            csv_maps::Change::Mapping(mapping),
            csv_maps::Change::ImportId(import),
            csv_maps::Change::Used(0),
            csv_maps::Change::Created(now),
            csv_maps::Change::CreatedBy(user),
        ];
        csv_maps::update(w, p, id, &changes)?;
        labs::pass_number(w, Hashed::CsvMaps)?;
        return Ok(id);
    }
    let new = csv_maps::New {
        id: None,
        lookup,
        mapping,
        import_id: import,
        used: 0,
        created: now,
        created_by: user,
    };
    Ok(csv_maps::insert(w, p, &new)?)
}

/// Marks layouts as used by another import: the undo of the one that made them leaves them
pub fn used(w: &Write<'_>, c: &Call<'_>, p: ProfileId, ids: &[i64]) -> Result<(), ActionError> {
    for &id in ids {
        csv_maps::update(w, p, id, &[csv_maps::Change::Used(c.seconds())])?;
    }
    Ok(())
}

/// In the undo of an import: forgets the layouts its review made that no other import has used. Says how many
pub fn forget(w: &Write<'_>, p: ProfileId, import: i64) -> Result<usize, ActionError> {
    Ok(labs::forget_made_by(w, Hashed::CsvMaps, p, import)?)
}

// ---------------------------------------------------------------- an export's

/// A layout of an export's, checked
pub(super) struct Brought {
    headers: Value,
    columns: ColumnMap,
    at: Option<i64>,
    by: Option<String>,
}

fn entry(entry: &Value) -> Result<Brought, String> {
    let none = Object::new();
    let entry = object(entry).unwrap_or(&none);
    let headers = entry.get("headers").unwrap_or(&Value::Null);
    let columns = entry.get("columns").unwrap_or(&Value::Null);
    let columns = check_columns(headers, columns).map_err(|error| error.said().to_owned())?;
    Ok(Brought {
        headers: headers.clone(),
        columns,
        at: stamp(entry.get("at")),
        by: by(entry).map(str::to_owned),
    })
}

/// An export's layouts, checked
pub(super) fn brought(data: &Value) -> Result<Vec<Brought>, ActionError> {
    let one = |(n, item): (usize, &Value)| {
        entry(item).map_err(|why| {
            let n = n + 1;
            wrong(format!(
                "The export's spreadsheet column match {n} can't be loaded: {why}."
            ))
        })
    };
    listed(data, "columns")?
        .iter()
        .enumerate()
        .map(one)
        .collect()
}

/// Puts an export's layouts back, noting no import; one for a header row the profile has a layout of stays as the
/// profile has it
pub(super) fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &[Brought],
) -> Result<Loaded, ActionError> {
    let mut loaded = Loaded::default();
    for entry in brought {
        let lookup = hash(d, c, &entry.headers);
        if labs::find(w, Hashed::CsvMaps, Some(p), &lookup)?.is_some() {
            labs::pass_number(w, Hashed::CsvMaps)?;
            loaded.count(false);
            continue;
        }
        let new = csv_maps::New {
            id: None,
            lookup: &lookup,
            mapping: &sealed(&entry.headers, &entry.columns, entry.by.as_deref()),
            import_id: None,
            used: 0,
            created: entry.at.unwrap_or_else(|| c.seconds()),
            created_by: None,
        };
        csv_maps::insert(w, p, &new)?;
        loaded.count(true);
    }
    Ok(loaded)
}
