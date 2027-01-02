//! What the tests of the calendar feed and of what is due share: a profile made of rows as the recordings write them,
//! the tables' or written here

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::assemble::{Assembled, Mode, Passed, Rev, assemble_without};
use records::meds::doses::Medicines;
use records::meds::supply::Unread;
use records::snapshot::records::{Map, Records};
use records::snapshot::rows::{COLUMNS, Rows};
use vault::lookup::{CalendarIds, SourceKeys};
use vault::password::Pepper;

use crate::assembly::rev;
use records::snapshot::ctx::{Attached, FileRef};

use crate::common::recorded::{Case, World, files, parsed, shelf};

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

pub fn number(v: &Value) -> i64 {
    match v {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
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

pub fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// The rows of `name` in `table`: their line numbers, arguments and what Python says
pub fn lines(table: &str, name: &str) -> Vec<(usize, Value, Value)> {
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

/// Rows of these tables, every other table empty
pub fn rows(tables: &Value) -> Result<Rows, String> {
    let mut layer = Map::new();
    let Value::Object(held) = tables else {
        return Err("no tables".to_owned());
    };
    for (table, _) in COLUMNS {
        if !matches!(*table, "meta" | "sqlite_sequence") {
            let given = held.get(table).cloned();
            layer.insert(*table, given.unwrap_or_else(|| Value::Array(Vec::new())));
        }
    }
    layer.insert("cycle_owed", Value::Bool(false));
    Rows::read(Value::Object(layer)).map_err(|e| e.to_string())
}

/// A profile as its rules are told of it
pub struct Notices {
    pub rows: Rows,
    pub world: World,
    pub watch: Value,
    /// None for a profile with no records
    pub put: Option<Assembled>,
    pub none: Records,
}

/// The pepper of the recordings and the tables: bytes 32 to 63
fn pepper() -> Pepper {
    let mut bytes = [0; 32];
    for (byte, value) in bytes.iter_mut().zip(32..) {
        *byte = value;
    }
    Pepper::from_bytes(bytes)
}

pub fn ids() -> CalendarIds {
    CalendarIds::from(&SourceKeys::from(&pepper()))
}

/// The records put together, the rows keeping their bodies
pub fn together(rows: &Rows, world: &World) -> Result<Option<Assembled>, String> {
    together_without(rows, world, Passed::default())
}

/// [`together`], of rows from which `without` were taken
pub fn together_without(
    rows: &Rows,
    world: &World,
    without: Passed,
) -> Result<Option<Assembled>, String> {
    let bodies = rows.bodies().map_err(|e| e.to_string())?.clone();
    let rev: &Rev = &rev;
    let made = assemble_without(bodies, rows, &world.ctx(), Mode::Shown, rev, without);
    made.map_err(|e| e.to_string())
}

impl Notices {
    pub fn new(
        tables: &Value,
        watch: Value,
        now: &str,
        today: &str,
        zone: &str,
    ) -> Result<Notices, String> {
        let of = (Edition::Server, Passed::default());
        Notices::of(tables, watch, (now, today, zone), of)
    }

    /// [`Notices::new`] on either edition, of tables from which some rows were taken
    fn of(
        tables: &Value,
        watch: Value,
        (now, today, zone): (&str, &str, &str),
        (edition, without): (Edition, Passed),
    ) -> Result<Notices, String> {
        let rows = rows(tables)?;
        let world = World {
            now: DateTime::parse(now).ok_or("no instant")?,
            today: Date::parse(today).ok_or("no day")?,
            zone: Zone::named(zone).ok_or("no zone")?,
            edition,
            shelf: shelf()?,
            pepper: pepper(),
        };
        let put = together_without(&rows, &world, without)?;
        Ok(Notices {
            rows,
            world,
            watch,
            put,
            none: Records::default(),
        })
    }

    pub fn medicines(&self) -> Medicines<'_> {
        let put = self.put.as_ref();
        Medicines {
            records: put.map_or(&self.none, |p| p.records()),
            medications: put.map_or(&[][..], Assembled::medications),
            doses: put.map_or(&[][..], Assembled::doses),
            watch: &self.watch,
        }
    }

    /// What was left out of the records
    pub fn unread(&self) -> Unread<'_> {
        let put = self.put.as_ref();
        put.map_or_else(Unread::default, |put| put.uncounted(false))
    }

    /// Seconds from 1970 of the instant it is read at
    pub fn stamp(&self) -> i64 {
        seconds(&self.world.now)
    }
}

/// Seconds from 1970 of a time with an offset
pub fn seconds(time: &DateTime) -> i64 {
    let utc = time.to_utc().unwrap_or(*time);
    (utc.date.ordinal() - 719_163) * 86_400
        + i64::from(utc.hour) * 3600
        + i64::from(utc.minute) * 60
        + i64::from(utc.second)
}

/// The watch summary as the server reads it of a recording's files
pub fn recorded_watch(case: &Case, rows: &Rows) -> Result<Value, String> {
    let folder = files(case)?;
    let current = rows.profiles.first().and_then(|p| p.watch_file.clone());
    let mut out = Map::new();
    let files = [
        Some(FileRef::WatchSide),
        current.map(|path| FileRef::WatchFile { path }),
    ];
    for file in files.into_iter().flatten() {
        let Ok(mut opened) = folder.open(&file) else {
            continue;
        };
        let mut text = String::new();
        opened
            .read_to_string(&mut text)
            .map_err(|e| e.to_string())?;
        if let Value::Object(held) = parsed(&text)? {
            for (key, value) in held {
                out.insert(key.as_str().to_owned(), value);
            }
        }
    }
    Ok(Value::Object(out))
}

/// A row a person's own form saved, with `more` columns after those all such rows have
pub fn own(id: i64, body: &str, more: &str) -> String {
    format!(
        r#"{{"id":{id},"profile_id":1,"body":{body},"created_by":1,"created_name":"sample","created":1,"changed_by":null,"changed_name":null,"changed":null{more}}}"#
    )
}

/// A schedule line of medicine `med`, Remind me on
pub fn line(id: i64, med: &str, times: &str, tz: &str, more: &str) -> String {
    let body = format!(
        r#"{{"med":"{med}","name":"Examplol","times":{times},"days":["mo","tu","we","th","fr","sa","su"],"from":"2026-01-01","until":null,"tz":"{tz}"{more}}}"#
    );
    own(id, &body, r#","remind":1,"paused":0"#)
}

/// A profile of one person, who owns it, with these tables besides: medicine "own:1" is theirs
pub fn tables(more: &[(&'static str, Vec<String>)]) -> Value {
    let mut held = Map::new();
    let read = |text: String| parsed(&text).unwrap_or(Value::Null);
    held.insert(
        "profiles",
        read(r#"[{"id":1,"name":"Made Up","created":1,"linked_build":0,"build_mtime":null,"watch_file":null,"records_rev":1,"settings_seeded":0,"uid":"ab"}]"#.to_owned()),
    );
    held.insert(
        "users",
        read(r#"[{"id":1,"username":"one","is_admin":0,"disabled":0,"created":1}]"#.to_owned()),
    );
    held.insert(
        "memberships",
        read(r#"[{"user_id":1,"profile_id":1,"role":"owner"}]"#.to_owned()),
    );
    held.insert("imports", read(format!("[{}]", an_import("{}"))));
    let medicine = r#"{"key":"own:1","own":true,"name":"Examplol","start":"2026-01-01"}"#;
    held.insert("med_entries", read(format!("[{}]", own(1, medicine, ""))));
    for (table, rows) in more {
        held.insert(*table, read(format!("[{}]", rows.join(","))));
    }
    Value::Object(held)
}

pub fn an_import(meta: &str) -> String {
    format!(
        r#"{{"id":1,"profile_id":1,"at":1,"origin":"upload","format":"fhir","meta":{meta},"synced":null,"connection_id":null,"note":null,"name":null,"created_by":1}}"#
    )
}

/// Each way the second line of [`half_read`] is damaged
pub const DAMAGED: [&str; 21] = [
    r#","from":5"#,
    r#","from":"soon""#,
    r#","until":5"#,
    r#","days":"mo""#,
    r#","days":["xx"]"#,
    r#","times":"20:00""#,
    r#","times":[20]"#,
    r#","times":["8 pm"]"#,
    r#","times":[]"#,
    r#","times":"20:00","asneeded":true"#,
    r#","asneeded":true"#,
    r#","times":[],"amounts":[],"asneeded":"no""#,
    r#","amounts":5"#,
    r#","amounts":[{"amount":"3","unit":"tablet"}]"#,
    r#","amounts":[5]"#,
    r#","amounts":[{"amount":3,"unit":"tablet"},{"amount":3,"unit":"tablet"}]"#,
    r#","dose":5"#,
    r#","resumed":"often""#,
    r#","answered":5"#,
    r#","med":5"#,
    r#","med":null"#,
];

/// Medicine "own:1" with Remind me on and 28 tablets counted today, and two lines of it, of one tablet a day and of
/// three: what is left is seven days of both, and twenty-eight of the first. `second` stands over what the second says;
/// with none its body can't be read at all, and a server's records are put together without it. `more` are tables that
/// stand over these
pub fn half_read(
    edition: Edition,
    second: Option<&str>,
    more: &[(&'static str, Vec<String>)],
) -> Result<Notices, String> {
    let of = |id, time: &str, n: u8, more: &str| {
        let amounts = format!(r#","amounts":[{{"amount":{n},"unit":"tablet"}}]{more}"#);
        line(id, "own:1", &format!(r#"["{time}"]"#), "UTC", &amounts)
    };
    let damaged = own(2, r#""made-up damage""#, r#","remind":1,"paused":0"#);
    let second = match (second, edition) {
        (Some(second), _) => Some(of(2, "20:00", 3, second)),
        (None, Edition::Phone) => Some(damaged),
        (None, Edition::Server) => None,
    };
    let lines = [of(1, "08:00", 1, "")].into_iter().chain(second.clone());
    let counted = r#"{"med":"own:1","name":"Examplol","remind":true,"counts":[{"day":"2026-11-15","amount":28,"unit":"tablet"}]}"#;
    let opted = r#"{"user_id":1,"profile_id":1,"kind":"refills","created":1}"#;
    let mut all = vec![
        ("med_reminders", lines.collect()),
        ("med_supply", vec![own(1, counted, "")]),
        ("notify_optins", vec![opted.to_owned()]),
    ];
    all.extend(more.iter().cloned());
    let (now, today) = ("2026-11-15T14:05:00Z", "2026-11-15");
    let mut without = Passed::default();
    if second.is_none() {
        without.lines.push((2, None));
    }
    let of = (edition, without);
    Notices::of(&tables(&all), Value::Null, (now, today, "UTC"), of)
}
