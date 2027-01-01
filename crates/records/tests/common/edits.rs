//! A made-up scene of records and corrections (tools/pycompat_tables/_edits.py), read as the rules take it, and what
//! the rules make of it written as the tables hold it

use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::fixes::apply::{Applied, apply, corrections};
use records::snapshot::records::{Event, Records};
use records::snapshot::rows::{DocumentRow, EditRow, Rows, SameResultRow, SettingRow, UserRow};
use records::snapshot::unread::Unread;

use crate::common::recorded::World;

/// tools/pycompat_tables/_edits.py's
const USERS: [(i64, &str); 3] = [(1, "made-up"), (2, ""), (3, "another")];
const ZONES: [(i64, &str); 3] = [(1, "America/New_York"), (2, ""), (3, "Pacific/Auckland")];
const DOCUMENTS: [(&str, Option<&str>); 6] = [
    ("1", Some("aa")),
    ("2", Some("aa")),
    ("3", Some("bb")),
    ("4", None),
    ("5", Some("")),
    ("6", Some("cc")),
];

pub fn object(v: &Value) -> Object {
    match v {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

pub fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

pub fn field(v: &Value, key: &str) -> Value {
    object(v).get(key).cloned().unwrap_or(Value::Null)
}

pub fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

pub fn int(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

pub struct Scene {
    pub records: Records,
    pub rows: Rows,
    pub zone: Zone,
    pub edition: Edition,
}

/// A correction's row: [id, target key, action, other key, value, created by, at]
pub fn edit(row: &Value) -> EditRow {
    let at = |n: usize| list(row).get(n).cloned().unwrap_or(Value::Null);
    let optional = |n: usize| Some(at(n)).filter(|v| *v != Value::Null);
    EditRow {
        id: int(&at(0)).unwrap_or_default(),
        profile_id: 1,
        target: "".into(),
        target_key: text(&at(1)).into(),
        action: text(&at(2)).into(),
        other: None,
        other_key: optional(3).map(|v| text(&v).into()),
        value: optional(4),
        created_by: int(&at(5)),
        at: int(&at(6)).unwrap_or_default(),
    }
}

/// The rows every scene has: the accounts, their time zones and the documents
pub fn rows() -> Rows {
    let users = USERS
        .iter()
        .map(|&(id, username)| UserRow {
            id,
            username: username.into(),
            is_admin: 0,
            disabled: 0,
            created: 0,
        })
        .collect();
    let settings = ZONES
        .iter()
        .map(|&(user, zone)| SettingRow {
            id: user,
            key: "dates.timeZone".into(),
            profile_id: None,
            user_id: Some(user),
            value: Some(Value::Str(zone.to_owned())),
            sealed: None,
            changed: 0,
            changed_by: None,
        })
        .collect();
    let documents = DOCUMENTS
        .iter()
        .map(|&(id, sha)| DocumentRow {
            id: id.into(),
            profile_id: 1,
            path: "made up".into(),
            ext: "pdf".into(),
            import_id: None,
            sha: sha.map(Into::into),
            rules_run: 0,
        })
        .collect();
    Rows {
        users,
        settings,
        documents,
        ..Rows::default()
    }
}

pub fn scene(value: &Value) -> Scene {
    let mut rows = rows();
    rows.edits = list(&field(value, "edits")).iter().map(edit).collect();
    rows.same_results = list(&field(value, "same"))
        .iter()
        .zip(1..)
        .map(|(same, id)| {
            let at = |n: usize| list(same).get(n).cloned().unwrap_or(Value::Null);
            SameResultRow {
                id,
                profile_id: 1,
                pair: text(&at(0)).into(),
                a_key: text(&at(1)).into(),
                b_key: text(&at(2)).into(),
                same: int(&at(3)).unwrap_or_default(),
                value: None,
                created_by: None,
                at: 0,
            }
        })
        .collect();
    let phone = field(value, "phone") == Value::Bool(true);
    Scene {
        records: Records::read(object(&field(value, "data")), &mut Unread::default()),
        rows,
        zone: Zone::named(text(&field(value, "zone"))).unwrap_or_else(Zone::utc),
        edition: if phone {
            Edition::Phone
        } else {
            Edition::Server
        },
    }
}

/// What came of a scene, as `_edits.run` writes it
pub fn written(
    records: &Records,
    applied: Applied,
    rows: &Rows,
    imported: &[Event],
) -> Result<String, String> {
    let listed = match records.rest.get("edits") {
        Some(Value::Array(listed)) => listed.clone(),
        _ => Vec::new(),
    };
    let mut out = Object::new();
    out.insert("data", Value::Object(records.clone().write()));
    let hidden = applied.hidden_keys.into_iter().map(Value::Str);
    out.insert("hidden", Value::Array(hidden.collect()));
    out.insert(
        "unlisted",
        applied
            .unlisted
            .map_or(Value::Null, |u| Value::Object(u.write())),
    );
    let files = applied
        .files
        .into_iter()
        .map(|(event, url)| Value::Array(vec![Value::Int(Int::Small(event.id)), Value::Str(url)]));
    out.insert("files", Value::Array(files.collect()));
    let export = corrections(rows, &listed, imported).map_err(|e| e.to_string())?;
    out.insert("export", Value::Array(export));
    Ok(style(&Value::Object(out)))
}

/// As Python's `json.dumps` writes a value
pub fn style(value: &Value) -> String {
    json::write(
        value,
        Style {
            ascii: true,
            sort_keys: false,
            compact: false,
        },
    )
}

/// Apply a scene's corrections and write what came of them; `world` gives what else the rules are told
pub fn run(value: &Value, world: &mut World) -> Result<String, String> {
    let scene = scene(value);
    world.zone = scene.zone;
    world.edition = scene.edition;
    let imported = scene.records.events.clone();
    let mut records = scene.records;
    let applied =
        apply(&mut records, &scene.rows, None, &world.ctx()).map_err(|e| e.to_string())?;
    written(&records, applied, &scene.rows, &imported)
}
