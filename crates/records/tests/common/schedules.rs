//! What the tests of schedules and supply share: the tables' rows, and a made-up profile's medications of them

use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::meds::doses::{Dose, doses};
use records::meds::list::{Med, entries, list};
use records::snapshot::records::{Map, Records};
use records::snapshot::rows::{MedDoseRow, MedEntryRow};
use records::snapshot::unread::Unread;

use crate::common::canon::dumps;
use crate::common::recorded::{World, case, parsed, world};

/// The rows of `name` in `table`: their line numbers, arguments and what Python says
pub fn table(table: &str, name: &str) -> Vec<(usize, Value, Value)> {
    let rows = table.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = parsed(columns.next()?).ok()?;
        Some((at + 1, args, parsed(columns.next()?).ok()?))
    });
    rows.collect()
}

pub fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

pub fn at(v: &Value, i: usize) -> &Value {
    items(v).get(i).unwrap_or(&Value::Null)
}

pub fn text(v: &Value) -> &str {
    match v {
        Value::Str(text) => text,
        _ => "",
    }
}

pub fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

pub fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

pub fn maybe(s: Option<&str>) -> Value {
    s.map_or(Value::Null, string)
}

pub fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

pub fn object(map: Map) -> Value {
    Value::Object(map)
}

/// Whether two are written alike
pub fn alike(got: &Value, theirs: &Value) -> bool {
    dumps(got) == dumps(theirs)
}

/// The made-up person's world, on the day and in the edition given
pub fn dated(today: &str, phone: bool) -> Result<World, String> {
    let mut world = world(&case("server/made/person"))?;
    world.today = pycompat::date::Date::parse(today).ok_or("no day")?;
    world.edition = if phone {
        Edition::Phone
    } else {
        Edition::Server
    };
    Ok(world)
}

pub fn zone(name: &str) -> Result<Zone, String> {
    Zone::named(name).ok_or_else(|| "a zone that isn't known".to_owned())
}

fn number(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

fn name(v: &Value) -> Option<Box<str>> {
    match v {
        Value::Str(s) => Some(s.as_str().into()),
        _ => None,
    }
}

/// A table's `med_entries` or `med_doses` row
macro_rules! row {
    ($of:ident, $v:expr) => {
        $of {
            id: number(field($v, "id")).unwrap_or_default(),
            profile_id: 1,
            body: field($v, "body").clone(),
            created_by: number(field($v, "created_by")),
            created_name: name(field($v, "created_name")).unwrap_or_default(),
            created: number(field($v, "created")).unwrap_or_default(),
            changed_by: None,
            changed_name: name(field($v, "changed_name")),
            changed: number(field($v, "changed")),
        }
    };
}

fn rev(id: i64) -> String {
    format!("r{id}")
}

/// The medications of made-up records and the profile's entry rows
pub fn medications(
    events: &Value,
    details: &Value,
    rows: &Value,
    world: &World,
) -> Result<Vec<Med>, String> {
    let mut map = Map::new();
    map.insert("events", events.clone());
    map.insert("details", details.clone());
    let records = Records::read(map, &mut Unread::default());
    let rows: Vec<MedEntryRow> = items(rows).iter().map(|v| row!(MedEntryRow, v)).collect();
    let entries = entries(&rows, &rev).map_err(|e| e.to_string())?;
    let meds = list(&records, &entries, &world.ctx()).map_err(|e| e.to_string())?;
    Ok(meds.medications)
}

pub fn typed(rows: &Value, world: &World) -> Result<Vec<Dose>, String> {
    let rows: Vec<MedDoseRow> = items(rows).iter().map(|v| row!(MedDoseRow, v)).collect();
    doses(&rows, &rev, &world.ctx()).map_err(|e| e.to_string())
}
