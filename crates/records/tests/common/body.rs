//! The table records_body and what its scenes are made of: files by name, and rows made here

use std::collections::BTreeMap;
use std::fs;
use std::io::Read;

use pycompat::json::{self, Int, Style, Value};
use records::snapshot::ctx::{Attached, FileError, FileRef, Listing};
use records::snapshot::records::Map;
use records::snapshot::rows::{COLUMNS, Rows};

use crate::common::recorded::{parsed, repository};

/// A profile's watch and cycle files by the names the table gives them: "own", "side", "receiver", "cycle",
/// "import:<n>" (watch, or cycle where the scene is one of cycle records), "import:legacy" and "dir:<name>" for a mark
pub struct Files {
    pub held: BTreeMap<String, String>,
    pub cycle: bool,
}

impl Files {
    fn name(&self, file: &FileRef) -> Option<String> {
        Some(match file {
            FileRef::WatchOwn => "own".to_owned(),
            FileRef::WatchSide => "side".to_owned(),
            FileRef::WatchFile { path } => path.to_string(),
            FileRef::CycleReceived => "cycle".to_owned(),
            FileRef::WatchImport { import: Some(n) } if !self.cycle => format!("import:{n}"),
            FileRef::WatchImport { import: None } if !self.cycle => "import:legacy".to_owned(),
            FileRef::CycleImport { import } if self.cycle => format!("import:{import}"),
            _ => return None,
        })
    }
}

impl Attached for Files {
    fn open(&self, file: &FileRef) -> Result<Box<dyn Read + '_>, FileError> {
        match self.name(file).and_then(|name| self.held.get(&name)) {
            Some(text) => Ok(Box::new(text.as_bytes())),
            None => Err(FileError::Missing),
        }
    }

    fn exists(&self, file: &FileRef) -> bool {
        self.name(file)
            .is_some_and(|name| self.held.contains_key(&name))
    }

    fn list(&self, _: Listing) -> Result<Vec<Box<str>>, FileError> {
        let names = self.held.keys().filter_map(|name| {
            if let Some(n) = name.strip_prefix("import:") {
                Some(format!("{n}.json"))
            } else {
                name.strip_prefix("dir:").map(str::to_owned)
            }
        });
        Ok(names.map(String::into_boxed_str).collect())
    }

    fn same(&self, a: &FileRef, b: &FileRef) -> bool {
        matches!((self.name(a), self.name(b)), (Some(a), Some(b)) if a == b)
    }
}

/// The table's lines of one function, each its arguments and what 0.4.2 gives. `SANGUITY_BODY_TABLE` names another
/// file than the committed one, for a wider comparison.
pub fn table(function: &str) -> Result<Vec<(Map, Value)>, String> {
    let committed = repository().join("crates/records/tests/data/records_body.tsv");
    let path = std::env::var_os("SANGUITY_BODY_TABLE").map_or(committed, Into::into);
    let text = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    for line in text.lines() {
        let mut fields = line.split('\t');
        let (Some(name), Some(args), Some(said)) = (fields.next(), fields.next(), fields.next())
        else {
            return Err("a line with too few fields".to_owned());
        };
        if name != function {
            continue;
        }
        let args = match parsed(args)? {
            Value::Object(args) => args,
            other => {
                let mut held = Map::new();
                held.insert("args", other);
                held
            }
        };
        out.push((args, parsed(said)?));
    }
    if out.is_empty() {
        return Err(format!("no line of {function}"));
    }
    Ok(out)
}

/// As JSON writes it, keys in their order
pub fn written(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

pub fn get<'a>(map: &'a Map, key: &str) -> &'a Value {
    map.get(key).unwrap_or(&Value::Null)
}

pub fn text<'a>(map: &'a Map, key: &str) -> &'a str {
    match map.get(key) {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

pub fn flag(map: &Map, key: &str) -> bool {
    matches!(map.get(key), Some(Value::Bool(true)))
}

pub fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

pub fn small(v: &Value) -> i64 {
    match v {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

pub fn object<const N: usize>(entries: [(&str, Value); N]) -> Map {
    let mut out = Map::new();
    for (key, value) in entries {
        out.insert(key.to_owned(), value);
    }
    out
}

pub fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

pub fn said(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// Rows of these tables, every column not named left empty
pub fn rows(tables: Vec<(&str, Vec<Map>)>, owed: bool) -> Result<Rows, String> {
    let mut layer = Map::new();
    for &(table, columns) in COLUMNS {
        let mut held = Vec::new();
        for (name, rows) in &tables {
            if *name != table {
                continue;
            }
            for row in rows {
                let mut whole = Map::new();
                for &column in columns {
                    let value = row.get(column).cloned().unwrap_or(Value::Null);
                    whole.insert(column.to_owned(), value);
                }
                held.push(Value::Object(whole));
            }
        }
        layer.insert(table.to_owned(), Value::Array(held));
    }
    layer.insert("cycle_owed".to_owned(), Value::Bool(owed));
    Rows::read(Value::Object(layer)).map_err(|e| e.to_string())
}

/// The profile's own row, its watch file the one named
pub fn profile(watch_file: Value) -> Map {
    object([
        ("id", int(1)),
        ("name", said("Made")),
        ("created", int(1)),
        ("watch_file", watch_file),
    ])
}
