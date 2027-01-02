//! Lab names matched, results said to be the same, units chosen and spreadsheet columns matched: on what 0.4.2 recorded,
//! step by step against its own routes, and each rule by itself

mod common;

use std::collections::BTreeMap;
use std::path::Path;

use actions::labs::names::{self, Change, New};
use actions::{ActionError, By, Call, Denied, Desk, Kind};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::raw;
use store::rows::people::Role;
use store::rows::records::labmap_changes;
use store::rows::{ProfileId, UserId};
use store::tx::Read;
use vault::password::Pepper;

use common::Made;
use common::acts::fixes;
use common::desk::{AT, parts};
use common::held;
use common::replay::replay;
use common::rows::{read, user};

/// The profile, its editor and an admin, as the table's rows name them
const P: ProfileId = ProfileId(1);
const EDITOR: UserId = UserId(2);
const ADMIN: UserId = UserId(3);

// ------------------------------------------------------------ values

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(value: &Value) -> Made<&Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn number(of: &Object, key: &str) -> Option<i64> {
    match of.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

// ------------------------------------------------------------ a desk with labs in it

fn still(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct World {
    desk: Desk,
    zone: Zone,
    at: i64,
}

/// Made-up accounts and two profiles, and the rows of `tables`
fn world(test: &str, edition: Edition, tables: &Object) -> Made<World> {
    let mut parts = parts(test, edition)?;
    // the recorder's, which the table's hashes are made with
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
    let desk = Desk::new(parts);
    let fixed = json(
        r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "is_admin": 0, "created": 1794000000},
                      {"id": 3, "username": "admin", "pw_hash": "made-up", "is_admin": 1, "created": 1794000000}],
            "profiles": [{"id": 1, "name": "Made up", "created": 1794000000, "records_rev": 1},
                         {"id": 2, "name": "Made up", "created": 1794000000, "records_rev": 1}],
            "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"},
                            {"user_id": 3, "profile_id": 1, "role": "viewer"}]}"#,
    )?;
    let all = object(&fixed)?.iter().chain(tables.iter());
    let all: Vec<(&str, &[Value])> = all
        .map(|(table, rows)| (table.as_str(), items(Some(rows))))
        .collect();
    held::clear(&desk, "meta")?;
    held::insert(&desk, &all)?;
    Ok(World {
        desk,
        zone: Zone::utc(),
        at: AT,
    })
}

/// A profile of three imports, each series of `labs`: its import, name, unit and code
fn with_labs(test: &str, labs: &[(i64, &str, &str, &str)]) -> Made<World> {
    with_labs_of(test, Edition::Server, labs, &[])
}

fn with_labs_of(
    test: &str,
    edition: Edition,
    labs: &[(i64, &str, &str, &str)],
    maps: &[Value],
) -> Made<World> {
    let owner = |import: i64| if import == 4 { 2 } else { 1 };
    let import = |id: i64| {
        Value::Object(Object::from([
            ("id", int(id)),
            ("profile_id", int(owner(id))),
            ("at", int(AT - 10 + id)),
            ("origin", text("upload")),
            ("format", text("csv")),
            ("meta", Value::Object(Object::new())),
        ]))
    };
    let (mut series, mut results) = (Vec::new(), Vec::new());
    for (n, (import, name, unit, code)) in (1_i64..).zip(labs) {
        let mut body = Object::from([("name", text(name)), ("unit", text(unit))]);
        if !code.is_empty() {
            body.insert("loinc", text(code));
        }
        let of = |id: i64, body: Value| {
            Object::from([
                ("id", int(id)),
                ("profile_id", int(owner(*import))),
                ("import_id", int(*import)),
                ("body", body),
            ])
        };
        series.push(Value::Object(of(n, Value::Object(body))));
        let point = json(r#"["2026-01-04T09:00:00", 5, null, null, "", "5", ""]"#)?;
        let mut result = of(n, point);
        result.insert("series_id", int(n));
        results.push(Value::Object(result));
    }
    let tables = Object::from([
        ("imports", Value::Array((1..=4).map(import).collect())),
        ("series", Value::Array(series)),
        ("results", Value::Array(results)),
        ("labmaps", Value::Array(maps.to_vec())),
    ]);
    world(test, edition, &tables)
}

impl World {
    fn call(&self, by: UserId) -> Made<Call<'_>> {
        let name = if by == ADMIN { "admin" } else { "editor" };
        let by = By::Person {
            user: by,
            name,
            session: None,
            ip: Some("127.0.0.1"),
        };
        Ok(Call {
            by,
            still: &still,
            now: self.now()?,
            zone: &self.zone,
        })
    }

    fn now(&self) -> Made<DateTime> {
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163).ok_or("a day")?;
        let within = self.at.rem_euclid(86_400);
        Ok(DateTime {
            date,
            hour: u8::try_from(within / 3600)?,
            minute: u8::try_from(within / 60 % 60)?,
            second: u8::try_from(within % 60)?,
            micro: 0,
            offset: Some(Offset(0, 0)),
        })
    }

    /// Every row of the tables of labs, as written
    fn rows(&self) -> Made<BTreeMap<(String, i64), String>> {
        let held = held::held(&self.desk)?;
        let mut out = BTreeMap::new();
        for table in TABLES {
            for row in held.tables.get(table).into_iter().flatten() {
                let id = number(object(row)?, "id").ok_or("an id")?;
                out.insert((table.to_owned(), id), written(row));
            }
        }
        Ok(out)
    }
}

const TABLES: [&str; 6] = [
    "labmaps",
    "labmap_changes",
    "same_results",
    "unit_choices",
    "csv_maps",
    "activity",
];

fn words<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

fn denied<T>(done: Result<T, ActionError>) -> Made<Denied> {
    match done {
        Err(ActionError::Denied(denied)) => Ok(denied),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

// ------------------------------------------------------------ as recorded

#[test]
fn lab_actions_as_recorded() -> Made<()> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/fixes");
    let ran = replay(&fixes::area(), &folder, Edition::Server, "labs-recorded")?;
    assert!(ran.asked > 25, "{ran:?}");
    Ok(())
}

// ------------------------------------------------------------ who may

#[test]
fn a_viewer_and_a_stranger_change_nothing() -> Made<()> {
    let w = with_labs("labs-roles", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let stranger = user(d, "stranger", false)?;
    let before = w.rows()?;
    for (by, why) in [
        (ADMIN, Denied::NeedsRole(Role::Editor)),
        (stranger, Denied::NoProfile),
    ] {
        let c = w.call(by)?;
        let new = New {
            name: "Glucose",
            target: None,
            refile: true,
        };
        let to = Change {
            target: None,
            refile: true,
            keep: false,
        };
        let refused = [
            denied(names::add(d, &c, P, &new))?,
            denied(names::change(d, &c, P, 1, &to))?,
            denied(names::remove(d, &c, P, 1))?,
            denied(names::undo(d, &c, P, 1))?,
        ];
        assert_eq!(refused, [why; 4]);
    }
    assert_eq!(w.rows()?, before);
    Ok(())
}

/// A role taken between an act's first look and its write refuses it
#[test]
fn the_role_is_asked_again_where_it_is_written() -> Made<()> {
    let w = with_labs("labs-again", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let looks = std::cell::Cell::new(0);
    let ends = |_: &Read<'_>| {
        looks.set(looks.get() + 1);
        match looks.get() {
            1 => Ok(()),
            _ => Err(Denied::SignedOut.into()),
        }
    };
    let mut editor = w.call(EDITOR)?;
    editor.still = &ends;
    let new = New {
        name: "Glucose",
        target: None,
        refile: true,
    };
    assert_eq!(denied(names::add(d, &editor, P, &new))?, Denied::SignedOut);
    assert_eq!(looks.get(), 2);
    Ok(())
}

// ------------------------------------------------------------ columns

/// A series whose import isn't the profile's is no lab of it
#[test]
fn a_series_of_no_import_here_is_not_filed() -> Made<()> {
    let w = with_labs(
        "labs-no-import",
        &[(1, "Glucose", "mg/dL", ""), (2, "Made", "", "")],
    )?;
    let change = raw::Change::Update {
        table: "series".to_owned(),
        key: vec![("id".to_owned(), raw::Cell::Int(2))],
        cells: vec![("import_id".to_owned(), raw::Cell::Int(4))],
    };
    raw::change(w.desk.store(), &[change])?;
    let new = New {
        name: "Made",
        target: None,
        refile: true,
    };
    let (kind, _) = words(names::add(&w.desk, &w.call(EDITOR)?, P, &new))?;
    assert_eq!(kind, Kind::Gone);
    Ok(())
}

// ------------------------------------------------------------ what can't be read

/// Puts a text that doesn't open in a sealed column
fn spoil(w: &World, table: &str, id: i64, column: &str) -> Made<()> {
    let change = raw::Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), raw::Cell::Int(id))],
        cells: vec![(column.to_owned(), raw::Cell::Text("enc:1:AAAA".to_owned()))],
    };
    Ok(raw::change(w.desk.store(), &[change])?)
}

fn unreadable<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
}

#[test]
fn what_can_t_be_read_is_not_written_over() -> Made<()> {
    let labs = [
        (1, "Glucose", "mg/dL", ""),
        (2, "Made sugar", "mg/dL", ""),
        (2, "Made third", "mg/dL", ""),
    ];
    let to = Change {
        target: Some("Glucose"),
        refile: true,
        keep: false,
    };
    let add = New {
        name: "Made sugar",
        target: Some("Glucose"),
        refile: true,
    };
    let third = New {
        name: "Made third",
        ..add
    };
    // a match, by what it is for and where it goes
    for column in ["source", "target"] {
        let w = with_labs("labs-unread-match", &labs)?;
        let (d, c) = (&w.desk, w.call(EDITOR)?);
        names::add(d, &c, P, &add)?;
        spoil(&w, "labmaps", 1, column)?;
        let held = raw::read(d.store())?;
        assert!(unreadable(names::change(d, &c, P, 1, &to)), "{column}");
        assert!(unreadable(names::remove(d, &c, P, 1)), "{column}");
        assert!(unreadable(names::undo(d, &c, P, 1)), "{column}");
        // both labs are charted under the one now
        let both = New {
            name: "Glucose",
            target: Some("Made third"),
            refile: true,
        };
        assert!(unreadable(names::add(d, &c, P, &both)), "{column}");
        assert!(held == raw::read(d.store())?, "{column}");
    }
    // a change that filed a series anew: where that is now can't be told
    let w = with_labs("labs-unread-change", &labs)?;
    let (d, c) = (&w.desk, w.call(EDITOR)?);
    names::add(d, &c, P, &add)?;
    spoil(&w, "labmap_changes", 1, "value")?;
    assert!(unreadable(names::add(d, &c, P, &third)));
    assert!(unreadable(names::undo(d, &c, P, 1)));
    let rows = read(d, |r| Ok(labmap_changes::of_profile(r, P)?.count()))?;
    assert_eq!(rows, 1);
    // a series
    let w = with_labs("labs-unread-series", &labs)?;
    spoil(&w, "series", 3, "body")?;
    assert!(unreadable(names::add(&w.desk, &w.call(EDITOR)?, P, &add)));
    Ok(())
}
