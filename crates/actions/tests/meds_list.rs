//! A person's list of medications

mod common;

use std::path::Path;

use actions::desk::Desk;
use actions::meds::{follow, list};
use actions::{ActionError, By, Call, Done, Kind};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::meds::list as meds;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use common::Made;
use common::{desk, held};

const P: ProfileId = ProfileId(1);

// ------------------------------------------------------------ a profile made up of rows

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn said(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// As Python writes it: an object's keys in their order
fn written(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

/// A profile of an editor's, and when it is now
struct World {
    desk: Desk,
    at: i64,
    zone: Zone,
}

const TABLES: [&str; 6] = [
    "med_entries",
    "med_reminders",
    "med_doses",
    "journal",
    "med_supply",
    "edits",
];

fn nothing_ended(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

impl World {
    /// `rows`: the tables as a recording holds them
    fn new(test: &str, edition: Edition, at: i64, rows: &Value) -> Made<World> {
        World::over(desk::open(test, edition, false)?, at, rows)
    }

    fn over(desk: Desk, at: i64, rows: &Value) -> Made<World> {
        let own = r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794700000}],
            "profiles": [{"id": 1, "name": "Made up", "created": 1794700000, "records_rev": 1}],
            "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"}]}"#;
        for tables in [&held::parsed(own)?, rows] {
            let Value::Object(tables) = tables else {
                return Err("the rows".into());
            };
            let tables: Vec<(&str, &[Value])> = tables
                .iter()
                .map(|(table, rows)| (table.as_str(), items(rows)))
                .collect();
            held::insert(&desk, &tables)?;
        }
        let zone = Zone::utc();
        Ok(World { desk, at, zone })
    }

    fn call(&self) -> Made<Call<'_>> {
        let second = |n: i64| u8::try_from(n);
        let within = self.at.rem_euclid(86_400);
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163);
        Ok(Call {
            by: By::Person {
                user: UserId(2),
                name: "editor",
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &nothing_ended,
            now: DateTime {
                date: date.ok_or("a day")?,
                hour: second(within / 3600)?,
                minute: second(within / 60 % 60)?,
                second: second(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    /// What each table holds: of an entry its body, of a correction its value, of what hangs on a medication what it is
    /// kept by
    fn tables(&self) -> Made<Object> {
        let held = held::held(&self.desk)?;
        let tables = TABLES.iter().map(|&table| {
            let rows = held.tables.get(table).map_or(&[][..], Vec::as_slice);
            let rows = rows.iter().map(|row| {
                let body = field(row, "body");
                Value::Array(match table {
                    "edits" => ["id", "action", "target_key", "other_key", "value"]
                        .map(|key| field(row, key).clone())
                        .into(),
                    "med_entries" => vec![field(row, "id").clone(), body.clone()],
                    _ => vec![field(row, "id").clone(), field(body, "med").clone()],
                })
            });
            (table, Value::Array(rows.collect()))
        });
        Ok(tables.collect())
    }

    /// How many activity lines there are, and what the last says
    fn lines(&self) -> Made<(i64, Value)> {
        let held = held::held(&self.desk)?;
        let lines = held.tables.get("activity").ok_or("the lines")?;
        let last = lines.last().map(|line| field(line, "detail").clone());
        Ok((i64::try_from(lines.len())?, last.unwrap_or(Value::Null)))
    }

    fn rev(&self) -> Made<i64> {
        let held = held::held(&self.desk)?;
        let profile = held.tables.get("profiles").and_then(|rows| rows.first());
        Ok(whole(field(profile.ok_or("the profile")?, "records_rev")).ok_or("a revision")?)
    }

    fn meds(&self) -> Made<Vec<meds::Med>> {
        let records = self.desk.records(&self.call()?, P)?;
        Ok(records.map_or_else(Vec::new, |records| records.medications().to_vec()))
    }

    fn med(&self, key: &str) -> Made<meds::Med> {
        let found = self.meds()?.into_iter().find(|med| med.key == key);
        Ok(found.ok_or_else(|| format!("no {key}"))?)
    }
}

// ------------------------------------------------------------ rules of their own

/// 2026-11-15T12:00:00Z
const NOON: i64 = 1_794_744_000;

/// A table's rows, each `{{"id", "body"}}`, as the entries' tables hold them
fn rows(bodies: &[&str]) -> String {
    let rows = bodies.iter().zip(1..).map(|(body, id)| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "body": {body}, "created_by": 2, "created_name": "editor", "created": 1794700000}}"#
        )
    });
    format!("[{}]", rows.collect::<Vec<_>>().join(","))
}

/// The records' medications: each one's day, title, instructions and status
fn listings(all: &[(&str, &str, &str, &str)]) -> String {
    let events = all.iter().zip(1..).map(|((day, title, dose, status), id)| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "body": {{"t": "{day}T09:00:00", "k": "med", "title": "{title}"}},
                "detail": {{"type": "med", "instructions": "{dose}", "status": "{status}"}}, "key_hash": ""}}"#
        )
    });
    let events = events.collect::<Vec<_>>().join(",");
    format!(
        r#""imports": [{{"id": 1, "profile_id": 1, "at": 1794700000, "origin": "upload", "format": "sanguity-data", "meta": {{}}}}], "events": [{events}]"#
    )
}

const TWO: [(&str, &str, &str, &str); 2] = [
    ("2026-09-01", "Fictionol 10 mg", "One a day", "Active"),
    ("2026-09-02", "Madeupine 5 mg", "One at night", "Active"),
];

/// A profile with two medications, and a row of each kind that hangs on the first
fn hung(more: &str) -> Made<Value> {
    let (reminder, dose, entry) = (
        r#"{"med": "fictionol", "name": "Fictionol 10 mg", "times": ["08:00"], "amounts": [{"amount": 1.0, "unit": "tablet"}], "days": ["mo"], "from": "2026-11-01", "until": null, "asneeded": false, "dose": null, "tz": "UTC"}"#,
        r#"{"med": "fictionol", "name": "Fictionol 10 mg", "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": null, "amount": null, "unit": ""}"#,
        r#"{"key": "fictionol", "dose": "As I take it"}"#,
    );
    let ache = r#"{"kind": "side_effect", "t": "2026-11-02", "title": "Made-up ache", "severity": null, "note": "", "med": "Fictionol 10 mg"}"#;
    let mut supply = vec![supply("fictionol", 30)];
    if !more.is_empty() {
        supply.push(more.to_owned());
    }
    let supply: Vec<&str> = supply.iter().map(String::as_str).collect();
    held::parsed(&format!(
        r#"{{{}, "med_reminders": {}, "med_doses": {}, "med_entries": {}, "journal": {}, "med_supply": {}}}"#,
        listings(&TWO),
        rows(&[reminder]),
        rows(&[dose]),
        rows(&[entry]),
        rows(&[ache]),
        rows(&supply)
    ))
}

fn supply(med: &str, days: i64) -> String {
    format!(
        r#"{{"med": "{med}", "name": "{med}", "usual_days": {days}, "usual_qty": null, "counts": [], "lead": null, "remind": false, "off": false}}"#
    )
}

/// What each thing that hangs on a medication is kept by, by its table: the ids with their keys
fn kept_by(w: &World) -> Made<Vec<(String, String)>> {
    let tables = w.tables()?;
    let mut out = Vec::new();
    for table in [
        "med_reminders",
        "med_doses",
        "journal",
        "med_entries",
        "med_supply",
    ] {
        for row in items(tables.get(table).unwrap_or(&Value::Null)) {
            let held = items(row).get(1).ok_or("what it holds")?;
            let by = match held {
                Value::Object(body) => body.get("key").and_then(said),
                held => said(held),
            };
            out.push((table.to_owned(), by.unwrap_or_default().to_owned()));
        }
    }
    Ok(out)
}

fn of(all: &[(&str, &str)]) -> Vec<(String, String)> {
    let all = all.iter();
    all.map(|(table, by)| ((*table).to_owned(), (*by).to_owned()))
        .collect()
}

fn a_move(id: i64, from: &str, to: &str) -> follow::Move {
    follow::Move {
        id,
        from: from.to_owned(),
        to: to.to_owned(),
    }
}

/// Three doses, each kept by what it is given
fn three_doses(test: &str, edition: Edition, by: [&str; 3]) -> Made<World> {
    let bodies = by.map(|med| {
        format!(r#"{{"med": "{med}", "name": "", "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": null, "amount": null, "unit": ""}}"#)
    });
    let bodies: Vec<&str> = bodies.iter().map(String::as_str).collect();
    let rows = format!(r#"{{{}, "med_doses": {}}}"#, listings(&TWO), rows(&bodies));
    let rows = held::parsed(&rows)?;
    match edition {
        Edition::Server => World::new(test, edition, NOON, &rows),
        Edition::Phone => World::over(phone(test)?, NOON, &rows),
    }
}

/// Runs `f` in a write of its own
fn writing<T>(
    w: &World,
    f: impl FnOnce(&store::tx::Write<'_>) -> Result<T, ActionError>,
) -> Result<T, ActionError> {
    Ok(w.desk.store().write(|_| Ok(()), f)?.value)
}

#[test]
fn back_takes_only_what_it_moved() -> Made<()> {
    // the first was moved, the second logged since, the third moved and corrected since to another medication
    let w = three_doses(
        "meds-back",
        Edition::Server,
        ["renamedol", "renamedol", "madeupine"],
    )?;
    let moved = follow::Moved {
        doses: vec![
            a_move(1, "fictionol", "renamedol"),
            a_move(3, "fictionol", "renamedol"),
            a_move(9, "fictionol", "renamedol"),
        ],
        ..follow::Moved::default()
    };
    let rev = w.rev()?;
    assert_eq!(writing(&w, |write| follow::back(write, P, &moved))?, 1);
    assert_eq!(
        kept_by(&w)?,
        of(&[
            ("med_doses", "fictionol"),
            ("med_doses", "renamedol"),
            ("med_doses", "madeupine"),
        ])
    );
    assert_eq!(w.rev()?, rev + 1);
    // once more there is nothing to take, and nothing changed
    assert_eq!(writing(&w, |write| follow::back(write, P, &moved))?, 0);
    assert_eq!(w.rev()?, rev + 1);
    Ok(())
}

#[test]
fn rekeyed() -> Made<()> {
    // a rename moved all three, and the first was given the key its medication has in a later version since
    let w = three_doses(
        "meds-rekeyed",
        Edition::Server,
        ["vitamin b6", "vitamin b", "vitamin b"],
    )?;
    let stored = held::parsed(
        r#"{"doses": [[1, "pills", "vitamin b"], [2, "pills", "vitamin b"], [3, "pills", "vitamin b"]]}"#,
    )?;
    let Value::Object(stored) = stored else {
        return Err("a record".into());
    };
    let moved = follow::Moved::read(&stored, false)?;
    assert_eq!(writing(&w, |write| follow::back(write, P, &moved))?, 2);
    assert_eq!(
        kept_by(&w)?,
        of(&[
            ("med_doses", "vitamin b6"),
            ("med_doses", "pills"),
            ("med_doses", "pills"),
        ])
    );
    Ok(())
}

/// A phone's desk, over a phone's store
fn phone(test: &str) -> Made<Desk> {
    let parts = desk::parts(test, Edition::Phone)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = vault::key::Keyring::parse(&std::fs::read(key)?)?;
    let data = desk::scratch(&format!("{test}-phone"))?;
    let passed = store::gate::enter(&data, None).map_err(store::error::StoreError::from)?;
    let options = store::open::Options::phone(NOON, store::schema::Version::FIRST);
    let store = store::open::Store::open(passed, keys, options)?;
    Ok(Desk::new(actions::Parts { store, ..parts }))
}

/// Puts what can't be opened in the place of a row's body
fn damage(w: &World, table: &str, id: i64) -> Made<()> {
    use store::raw::{Cell, Change, change};
    let update = Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![("body".to_owned(), Cell::Text("damaged".to_owned()))],
    };
    Ok(change(w.desk.store(), &[update])?)
}

/// A medication of one pharmacy fill
fn named(key: &str, name: &str, id: i64) -> meds::Med {
    let mut med = meds::Med::default();
    key.clone_into(&mut med.key);
    name.clone_into(&mut med.name);
    med.fills.push(meds::Fill {
        t: "2026-09-01".to_owned(),
        id,
        title: name.to_owned(),
        pharmacy: None,
        supply: None,
        quantity: None,
        void: None,
    });
    med
}

#[test]
fn both_editions() -> Made<()> {
    let was = [named("fictionol", "Fictionol", 1)];
    let now = [named("renamedol", "Renamedol", 1)];
    let first = ["fictionol"; 3];
    let doses = |w: &World| -> Made<Vec<Value>> {
        let held = store::raw::read(w.desk.store())?;
        let rows = held.into_iter().find(|(table, _)| table == "med_doses");
        let bodies = rows.into_iter().flat_map(|(_, rows)| rows).flatten();
        let bodies = bodies.filter(|(column, _)| column == "body");
        let read = |(_, cell)| match cell {
            store::raw::Cell::Text(text) => {
                match vault::seal::open_field(w.desk.store().keys(), &text) {
                    Ok(body) => held::parsed(&body).map(|body| field(&body, "med").clone()),
                    Err(_) => Ok(Value::Str(text)),
                }
            }
            _ => Err("a body".into()),
        };
        bodies.map(read).collect()
    };

    // a server refuses, and nothing of it is saved
    let w = three_doses("meds-editions-server", Edition::Server, first)?;
    damage(&w, "med_doses", 2)?;
    let follow = |w: &World| {
        writing(w, |write| {
            assert_eq!(
                write.of_a_phone(),
                w.desk.ctx(&w.call().unwrap()).edition == Edition::Phone
            );
            follow::follow(write, P, &was, &now, None)
        })
    };
    assert!(matches!(follow(&w), Err(ActionError::Unreadable)));
    assert_eq!(
        doses(&w)?,
        [text("fictionol"), text("damaged"), text("fictionol")]
    );
    let moved = follow::Moved {
        doses: vec![
            a_move(1, "pills", "fictionol"),
            a_move(2, "pills", "fictionol"),
        ],
        ..follow::Moved::default()
    };
    let back = |w: &World| writing(w, |write| follow::back(write, P, &moved));
    assert!(matches!(back(&w), Err(ActionError::Unreadable)));
    assert_eq!(doses(&w)?.first(), Some(&text("fictionol")));

    // a phone passes over it, and it stays as it is
    let w = three_doses("meds-editions", Edition::Phone, first)?;
    damage(&w, "med_doses", 2)?;
    assert_eq!(back(&w)?, 1);
    assert_eq!(
        doses(&w)?,
        [text("pills"), text("damaged"), text("fictionol")]
    );
    assert_eq!(
        written(&Value::Object(follow(&w)?.stored())),
        r#"{"doses":[[3,"fictionol","renamedol"]]}"#
    );

    // what a correction keeps that isn't of its form
    let stored = held::parsed(
        r#"{"doses": [[1, "a", "b"], [true, "a", "b"], ["1", "a", "b"], [2, "a"], [3, 4, "b"], 5], "journal": "x", "paused": [[1, [2], "c"], [2, "x", "c"]]}"#,
    )?;
    let Value::Object(stored) = stored else {
        return Err("a record".into());
    };
    assert!(follow::Moved::read(&stored, false).is_err());
    assert!(follow::merged(&stored, &Object::new(), false).is_err());
    let read = follow::Moved::read(&stored, true)?;
    assert!(read.doses == [a_move(1, "a", "b")] && read.journal.is_empty());
    let more = held::parsed(r#"{"paused": [], "doses": [[7, "c", "d"], [1, "b", "e"]]}"#)?;
    let Value::Object(more) = more else {
        return Err("a record".into());
    };
    assert_eq!(
        written(&Value::Object(follow::merged(&stored, &more, true)?)),
        r#"{"doses":[[1,"a","e"],[7,"c","d"]],"paused":[[1,[2],"c"]]}"#
    );
    Ok(())
}

#[test]
fn what_is_left_stays() -> Made<()> {
    let was = [named("fictionol", "Fictionol", 1), named("old", "Old", 2)];
    let now = [
        named("renamedol", "Renamedol", 1),
        named("madeupine", "Madeupine", 2),
        named("old", "Old", 3),
    ];
    let w = three_doses(
        "meds-left",
        Edition::Server,
        ["fictionol", "fictionol", "old"],
    )?;
    let only = follow::Left {
        still_there: true,
        doses: [2].into(),
        ..follow::Left::default()
    };
    let moved = writing(&w, |write| {
        follow::follow(write, P, &was, &now, Some(&only))
    })?;
    assert!(moved.doses == [a_move(1, "fictionol", "renamedol")]);
    let moved = writing(&w, |write| follow::follow(write, P, &was, &now, None))?;
    assert!(
        moved.doses
            == [
                a_move(2, "fictionol", "renamedol"),
                a_move(3, "old", "madeupine")
            ]
    );

    // a journal entry that has the name already is no move, and an entry of the person's own is nobody's to move
    let ache = r#"{"kind": "side_effect", "t": "2026-11-02", "title": "", "severity": null, "note": "", "med": "Renamedol"}"#;
    let bodies = [
        r#"{"key": "fictionol", "own": true}"#,
        r#"{"key": "old", "again": [{"from": "2026-01-01", "to": ""}, {"from": "2026-02-01", "to": ""}]}"#,
    ];
    let all = format!(
        r#"{{{}, "med_entries": {}, "journal": {}}}"#,
        listings(&TWO),
        rows(&bodies),
        rows(&[ache])
    );
    let w = World::new("meds-left-own", Edition::Server, NOON, &held::parsed(&all)?)?;
    let before = [
        named("renamedol", "Old name", 1),
        named("fictionol", "Fictionol", 1),
        named("old", "Old", 2),
    ];
    let after = [
        named("new", "Renamedol", 1),
        named("madeupine", "Madeupine", 2),
    ];
    let moved = writing(&w, |write| follow::follow(write, P, &before, &after, None))?;
    assert!(moved.journal.is_empty() && moved.entries == [a_move(2, "old", "madeupine")]);
    // what was kept overlapping by an older version is put in order as it is written
    let entries = w
        .tables()?
        .get("med_entries")
        .map(written)
        .unwrap_or_default();
    assert!(
        entries.contains(
            r#""again":[{"from":"2026-01-01","to":"2026-02-01"},{"from":"2026-02-01","to":""}]"#
        ),
        "{entries}"
    );
    let moved = follow::Moved {
        entries: vec![
            a_move(1, "x", "fictionol"),
            a_move(2, "first", "madeupine"),
            a_move(2, "second", "madeupine"),
        ],
        ..follow::Moved::default()
    };
    assert_eq!(writing(&w, |write| follow::back(write, P, &moved))?, 1);
    let same = follow::Moved {
        entries: vec![a_move(2, "first", "first")],
        ..follow::Moved::default()
    };
    assert_eq!(writing(&w, |write| follow::back(write, P, &same))?, 0);
    let keys: Vec<String> = kept_by(&w)?.into_iter().map(|(_, key)| key).collect();
    assert_eq!(keys, ["Renamedol", "fictionol", "first"]);

    // each kind's own list of what stays
    let w = World::new("meds-left-each", Edition::Server, NOON, &hung("")?)?;
    let only = follow::Left {
        still_there: false,
        reminders: [1].into(),
        doses: [1].into(),
        journal: [1].into(),
        entries: [1].into(),
        supply: [1].into(),
    };
    let (before, rev) = (kept_by(&w)?, w.rev()?);
    let moved = writing(&w, |write| {
        follow::follow(write, P, &was, &now, Some(&only))
    })?;
    assert!(moved.is_empty());
    assert_eq!((kept_by(&w)?, w.rev()?), (before, rev));
    Ok(())
}

#[test]
fn no_two_are_kept_by_one_key() -> Made<()> {
    // a goes to b, b to c and c to d, whose own stays: none of them can move; e to f can
    let key = |key: &str| format!(r#"{{"key": "{key}", "dose": "{key}"}}"#);
    let bodies = ["a", "b", "c", "d", "e"].map(key);
    let bodies: Vec<&str> = bodies.iter().map(String::as_str).collect();
    let all = format!(
        r#"{{{}, "med_entries": {}}}"#,
        listings(&TWO),
        rows(&bodies)
    );
    let w = World::new("meds-chain", Edition::Server, NOON, &held::parsed(&all)?)?;
    let was = ["a", "b", "c", "e"].into_iter().zip(1..);
    let was: Vec<_> = was.map(|(key, id)| named(key, key, id)).collect();
    let now = ["b", "c", "d", "f"].into_iter().zip(1..);
    let now: Vec<_> = now.map(|(key, id)| named(key, key, id)).collect();
    let moved = writing(&w, |write| follow::follow(write, P, &was, &now, None))?;
    assert!(moved.entries == [a_move(5, "e", "f")]);
    // and back they go unless another has the place since
    let moved = follow::Moved {
        entries: vec![a_move(5, "a", "f"), a_move(4, "g", "d")],
        ..follow::Moved::default()
    };
    assert_eq!(writing(&w, |write| follow::back(write, P, &moved))?, 1);
    let keys: Vec<String> = kept_by(&w)?.into_iter().map(|(_, key)| key).collect();
    assert_eq!(keys, ["a", "b", "c", "g", "f"]);
    Ok(())
}

// ------------------------------------------------------------ stops and starts

/// A profile with these listings, and these entries
fn world(test: &str, all: &[(&str, &str, &str, &str)], entries: &[&str]) -> Made<World> {
    let all = format!(r#"{{{}, "med_entries": {}}}"#, listings(all), rows(entries));
    World::new(test, Edition::Server, NOON, &held::parsed(&all)?)
}

/// The body of the only entry
fn entry(w: &World) -> Made<String> {
    let tables = w.tables()?;
    let rows = items(tables.get("med_entries").ok_or("the entries")?);
    let [row] = rows else {
        return Err(format!("{} entries", rows.len()).into());
    };
    Ok(written(items(row).get(1).ok_or("its body")?))
}

#[test]
fn with_50_stops_and_one_more() -> Made<()> {
    for n in [50_u32, 51] {
        let day = |at: u32| format!("2026-{:02}-{:02}", 2 + at / 28, 1 + at % 28);
        let made: Vec<(String, String, String)> = (0..n)
            .map(|at| {
                (
                    day(at),
                    format!("Fictionol {} mg", 20 + at),
                    format!("{at} a day"),
                )
            })
            .collect();
        let mut all = vec![("2026-01-01", "Fictionol 10 mg", "One a day", "Active")];
        all.extend(
            made.iter()
                .map(|(day, title, dose)| (day.as_str(), title.as_str(), dose.as_str(), "Stopped")),
        );
        let w = world(&format!("meds-stops-{n}"), &all, &[])?;
        let med = w.med("fictionol")?;
        let ended = med.ended.ok_or("what ended")?;
        let records: Vec<String> = ended.by.iter().map(|stop| stop.record.clone()).collect();
        // the latest fifty, the latest first
        let latest: Vec<String> = (0..n).rev().take(50).map(day).collect();
        assert_eq!(records, latest, "{n}");
        assert!(ended.later);
        list::stop(&w.desk, &w.call()?, P, &on("2026-11-10", "", None))?;
        let med = w.med("fictionol")?;
        assert_eq!(med.stop.as_deref(), Some("2026-11-10"));
        assert_eq!(med.ended.map(|ended| ended.by.len()), Some(50));
    }
    Ok(())
}

#[test]
fn a_hundred_times_started_again_and_one_more() -> Made<()> {
    let w = world("meds-hundred", &TWO, &[])?;
    let day = |at: u32| {
        format!(
            "{}-{:02}-{:02}",
            2100 + at / 300,
            1 + at % 300 / 25,
            1 + at % 25
        )
    };
    let times = |n: u32| {
        let one = |at| {
            let day = text(&day(at));
            Value::Object([("from", day.clone()), ("to", day), ("reason", text(""))].into())
        };
        let again = Value::Array((0..n).map(one).collect());
        Object::from([("stop", text("2026-11-10")), ("again", again)])
    };
    let put = |n| list::put_taking(&w.desk, &w.call().unwrap(), P, "fictionol", &times(n));
    let many = put(101).unwrap_err();
    assert!(
        matches!(&many, ActionError::Said(said) if said.words == "The times it was started again aren't a list.")
    );
    put(100)?;
    let more = list::start(&w.desk, &w.call()?, P, "fictionol", "2150-01-01").unwrap_err();
    assert!(
        matches!(&more, ActionError::Said(said) if said.words == "It has been started again too many times to keep another.")
    );
    put(99)?;
    list::start(&w.desk, &w.call()?, P, "fictionol", "2150-01-01")?;
    Ok(())
}

fn refusal<T>(done: Result<Done<T>, ActionError>) -> Made<(Kind, String)> {
    match done {
        Ok(_) => Err("it was done".into()),
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(other.into()),
    }
}

/// A stop of the medication of the tests, in words or none
fn on<'a>(day: &'a str, reason: &'a str, ahead: Option<bool>) -> list::Stop<'a> {
    list::Stop {
        key: "fictionol",
        day,
        reason,
        ahead,
    }
}

#[test]
fn a_start_to_come_gives_way_to_a_stop() -> Made<()> {
    // known by what the records list, and to be taken again from the 16th
    let listed = [
        ("2026-11-05", "Fictionol 20 mg", "One a day", "Active"),
        (
            "2026-11-25",
            "Fictionol 20 mg",
            "Two a day",
            "Last on a visit's list 2026-10-01",
        ),
    ];
    let mine =
        r#"{"key":"fictionol","again":[{"from":"2026-11-16","to":"2026-11-20","reason":""}]}"#;
    let w = world("meds-stop-to-come", &listed, &[mine])?;
    let had = list::stop(&w.desk, &w.call()?, P, &on("2026-11-12", "", None))?;
    assert_eq!(
        entry(&w)?,
        r#"{"key":"fictionol","stop":"2026-11-12","status":"Stopped","marked":{"day":"2026-11-12","at":1794744000}}"#
    );
    // (its undo would have the start with no stop before it, which 0.4.2 refuses)
    let undone = list::put_taking(&w.desk, &w.call()?, P, "fictionol", &had.value);
    assert_eq!(
        refusal(undone)?.1,
        "It was started again on 2026-11-16: give a stop date on that day or before it."
    );
    assert_eq!(
        written(&Value::Object(had.value)),
        r#"{"again":[{"from":"2026-11-16","to":"2026-11-20","reason":""}]}"#
    );

    // one on that day or after it ends the time that began then, and one before it is no day it was taken
    let mine = r#"{"key":"fictionol","again":[{"from":"2026-11-20","to":"","reason":""}]}"#;
    let w = world("meds-stop-after", &TWO, &[mine])?;
    assert_eq!(
        refusal(list::stop(
            &w.desk,
            &w.call()?,
            P,
            &on("2026-11-16", "", None)
        ))?
        .1,
        "It was taken from 2026-11-20: give that day or a later one."
    );
    assert_eq!(entry(&w)?, mine);
    let stop = on("2026-11-20", " Made-up words ", None);
    list::stop(&w.desk, &w.call()?, P, &stop)?;
    assert_eq!(
        entry(&w)?,
        r#"{"key":"fictionol","again":[{"from":"2026-11-20","to":"2026-11-20","reason":"Made-up words"}],"marked":{"day":"2026-11-20","at":1794744000,"ahead":true}}"#
    );
    Ok(())
}

#[test]
fn a_start_to_come_gives_way_to_one_before_it() -> Made<()> {
    let mine = |again: &str| {
        format!(r#"{{"key":"fictionol","stop":"2026-11-10","status":"Stopped","again":[{again}]}}"#)
    };
    // one to come counts as taken now, and one that is to end is over on its last day: neither is written over
    let later = r#"{"from":"2026-11-20","to":"","reason":""}"#;
    let w = world("meds-start-open", &TWO, &[&mine(later)])?;
    let start =
        |w: &World, day: &str| list::start(&w.desk, &w.call().unwrap(), P, "fictionol", day);
    assert_eq!(
        refusal(start(&w, "2026-11-18"))?.1,
        "It's listed as taken now."
    );
    let ends = r#"{"from":"2026-11-20","to":"2026-11-25","reason":""}"#;
    let w = world("meds-start-ended", &TWO, &[&mine(ends)])?;
    assert_eq!(
        refusal(start(&w, "2026-11-18"))?.1,
        "It stopped on 2026-11-25: give that day or a later one."
    );
    assert_eq!(entry(&w)?, mine(ends));
    start(&w, "2026-11-25")?;
    assert_eq!(
        entry(&w)?,
        mine(&format!(
            r#"{ends},{{"from":"2026-11-25","to":"","reason":""}}"#
        ))
    );
    Ok(())
}

// ------------------------------------------------------------ the records' own layout

#[test]
fn the_list_is_laid_out_as_the_records_have_it() -> Made<()> {
    let listed = [
        ("2026-08-01", "Fictionol 10 mg", "One a day", "Active"),
        ("2026-10-01", "Fictionol 20 mg", "Two a day", "Active"),
    ];
    let w = world("meds-layout", &listed, &[])?;
    let c = w.call()?;
    let day = |day: &str| Date::parse(day).ok_or("a day");
    let strength = |med: &meds::Med, day| -> Vec<String> {
        let runs = med.spans.iter().filter(|span| span.runs(day));
        runs.map(|span| meds::strength::strengths(&span.title).said())
            .collect()
    };
    // both strengths are current, and the change between them is said
    let med = w.med("fictionol")?;
    assert_eq!(strength(&med, c.now.date), ["10mg", "20mg"]);
    assert_eq!(med.changes.len(), 1);
    assert!(meds::strength_current(
        &med,
        "Fictionol 10 mg tablet",
        c.now.date
    ));

    // stopped here: the records' history stays beside the person's, every strength ending that day
    list::stop(&w.desk, &c, P, &on("2026-11-10", "Made-up words", None))?;
    let med = w.med("fictionol")?;
    assert_eq!(
        meds::periods(&med),
        [("2026-08-01".to_owned(), Some("2026-11-10".to_owned()))]
    );
    assert_eq!(strength(&med, c.now.date), [""; 0]);
    assert!(!meds::strength_current(
        &med,
        "Fictionol 10 mg tablet",
        c.now.date
    ));
    let says = med.listed.as_ref().ok_or("what the records say")?;
    assert!(says.spans.iter().all(|span| span.runs(c.now.date)));
    let records = w.desk.records(&c, P)?.ok_or("records")?;
    let history = meds::history(records.records(), &w.desk.ctx(&c))?;
    assert_eq!(history.len(), 1);
    assert!(
        history
            .iter()
            .all(|med| med.stop.is_none() && med.spans.len() == 2)
    );

    // as it was on a day before the second listing, and on one between that and the stop
    let all = meds::Meds {
        medications: records.medications().to_vec(),
        hidden: Vec::new(),
    };
    let then = |on: Date| -> Made<Vec<String>> {
        let known = meds::as_known(records.records(), &all, on, &w.zone, &w.desk.ctx(&c))?;
        let med = known.medications.first().ok_or("none was known")?;
        assert_eq!(med.stop, None);
        Ok(strength(med, on))
    };
    assert_eq!(then(day("2026-09-01")?)?, ["10mg"]);
    assert_eq!(then(day("2026-11-09")?)?, ["10mg", "20mg"]);
    Ok(())
}

// ------------------------------------------------------------ what every one of them keeps to

/// Each thing a person does, done once to a profile where each can be
type Act = (
    &'static str,
    fn(&Desk, &Call<'_>) -> Result<(), ActionError>,
);

const ACTS: &[Act] = &[
    ("add", |d, c| {
        let fields = [("name", text("Homemade")), ("start", text("2026-10-01"))];
        let new = list::New {
            fields: fields.into(),
            ..list::New::default()
        };
        list::add(d, c, P, &new).map(drop)
    }),
    ("change", |d, c| {
        let fields = [("name", text("Homebrew")), ("start", text("2026-10-01"))];
        let was = versions(d, 2)?;
        list::change(d, c, P, 2, &fields.into(), was.as_deref()).map(drop)
    }),
    ("remove", |d, c| list::remove(d, c, P, 2).map(drop)),
    ("change_listed", |d, c| {
        let (fields, was) = ([("dose", text("Two a day"))], versions(d, 1)?);
        list::change_listed(d, c, P, "fictionol", &fields.into(), None, was.as_deref()).map(drop)
    }),
    ("hide", |d, c| {
        list::hide(d, c, P, "fictionol", true).map(drop)
    }),
    ("stop", |d, c| {
        list::stop(d, c, P, &on("2026-11-10", "", None)).map(drop)
    }),
    ("start", |d, c| {
        list::start(d, c, P, "ended", "2026-11-12").map(drop)
    }),
    ("put_taking", |d, c| {
        list::put_taking(d, c, P, "madeupine", &Object::new()).map(drop)
    }),
];

/// An entry's version now
fn versions(d: &Desk, id: i64) -> Result<Option<String>, ActionError> {
    let found = d
        .store()
        .read(|r| store::rows::versions::of_row(r, P, "med_entries", id))?;
    Ok(found.of("med_entries", id).map(str::to_owned))
}

/// Where each of [`ACTS`] can be done
fn ready(test: &str) -> Made<World> {
    let listed = [
        TWO[0],
        TWO[1],
        ("2026-08-01", "Ended 1 mg", "One a day", "Stopped"),
    ];
    let mine = r#"{"key": "fictionol", "dose": "As I take it"}"#;
    let own = r#"{"key": "own:00000000000000aa", "own": true, "name": "Homemade", "start": "2026-10-01"}"#;
    world(test, &listed, &[mine, own])
}

#[test]
fn whether_they_may_is_asked_where_it_is_written() -> Made<()> {
    use std::cell::Cell;
    for &(name, act) in ACTS {
        let w = ready("meds-may")?;
        let (asked, allowed, under) = (Cell::new(0), Cell::new(i32::MAX), Cell::new(false));
        let still = |_: &Read<'_>| {
            asked.set(asked.get() + 1);
            // a write from inside one is refused at once
            let busy = w
                .desk
                .store()
                .write(|_| Ok(()), |_| Ok::<_, ActionError>(()));
            under.set(matches!(
                busy,
                Err(ActionError::Store(store::error::StoreError::Busy))
            ));
            match asked.get() > allowed.get() {
                true => Err(actions::Denied::SignedOut.into()),
                false => Ok(()),
            }
        };
        let c = Call {
            still: &still,
            ..w.call()?
        };
        act(&w.desk, &c).map_err(|e| format!("{name}: {e:?}"))?;
        assert!(under.get(), "{name}: asked last before the write lock");
        let times = asked.get();

        // whoever's access ends before the last time it is asked changes nothing
        let w = ready("meds-may")?;
        for allow in 0..times {
            asked.set(0);
            allowed.set(allow);
            let still = |_: &Read<'_>| {
                asked.set(asked.get() + 1);
                match asked.get() > allowed.get() {
                    true => Err(actions::Denied::SignedOut.into()),
                    false => Ok(()),
                }
            };
            let c = Call {
                still: &still,
                ..w.call()?
            };
            let before = (w.tables()?, w.rev()?, w.lines()?.0);
            // (what is kept is asked for again, as it was the first time)
            w.desk.forget_all();
            let refused = act(&w.desk, &c);
            assert!(
                matches!(refused, Err(ActionError::Denied(_))),
                "{name} {allow}"
            );
            assert!(
                (w.tables()?, w.rev()?, w.lines()?.0) == before,
                "{name} {allow}"
            );
        }
    }
    Ok(())
}

#[test]
fn a_viewer_is_told_so_before_what_they_sent_is_read() -> Made<()> {
    let w = ready("meds-viewer")?;
    let role = store::rows::people::memberships::Change::Role(Role::Viewer);
    common::rows::write(&w.desk, |w| {
        store::rows::people::memberships::update(w, P, 2, &[role])
    })?;
    let c = w.call()?;
    let empty = Object::new();
    let refused = [
        list::add(&w.desk, &c, P, &list::New::default()).map(drop),
        list::change(&w.desk, &c, P, 2, &empty, None).map(drop),
        list::stop(&w.desk, &c, P, &on("soon", "", None)).map(drop),
    ];
    for refused in refused {
        let needs = actions::Denied::NeedsRole(Role::Editor);
        assert!(matches!(refused, Err(ActionError::Denied(said)) if said == needs));
    }
    Ok(())
}

#[test]
fn an_entry_that_can_t_be_read_is_never_saved_over() -> Made<()> {
    for &(name, act) in ACTS {
        for id in [1, 2] {
            let w = ready("meds-damaged")?;
            damage(&w, "med_entries", id)?;
            let bodies = || -> Made<String> {
                let tables = store::raw::read(w.desk.store())?;
                Ok(format!("{tables:?}"))
            };
            let before = bodies()?;
            let done = act(&w.desk, &w.call()?);
            let unread = matches!(done, Err(ActionError::Unreadable | ActionError::Logic(_)));
            assert!(unread, "{name} {id}");
            assert!(bodies()? == before, "{name} {id}");
        }
    }
    Ok(())
}

#[test]
fn what_is_logged_names_no_medication() -> Made<()> {
    for &(name, act) in ACTS {
        let w = ready("meds-logged")?;
        act(&w.desk, &w.call()?)?;
        let (n, said) = w.lines()?;
        assert_eq!(n, 1, "{name}");
        let line = written(&said).to_ascii_lowercase();
        // (a correction's line has the record's title, as every correction's has)
        let corrects = ["rename", "merge", "separate"].contains(&name);
        let named = ["fictionol", "ended", "home", "madeupine", "own:"];
        assert!(
            corrects || !named.iter().any(|one| line.contains(one)),
            "{name}: {line}"
        );
    }
    Ok(())
}

#[test]
fn what_is_sent_is_held_to_its_limits() -> Made<()> {
    let w = world("meds-limits", &TWO, &[])?;
    let c = w.call()?;
    let fields = || Object::from([("name", text("Homemade")), ("start", text("2026-10-01"))]);
    let links = |n: usize| vec!["x".repeat(32); n];
    let add = |links: &[String]| {
        let new = list::New {
            fields: fields(),
            links,
            ..list::New::default()
        };
        list::add(&w.desk, &c, P, &new)
    };
    add(&links(500))?;
    assert_eq!(refusal(add(&links(501)))?.0, Kind::Unprocessable);
    Ok(())
}

#[test]
fn a_document_s_links_come_back_within_their_limits() -> Made<()> {
    // the recorded profile that has a document
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR"));
    let recorded = recorded.join("../../tests/fixtures/recorded/acts/meds/acts/own/rows.json");
    let Value::Object(mut all) = held::parsed(&std::fs::read_to_string(recorded)?)? else {
        return Err("the rows".into());
    };
    all = ["imports", "events", "documents"]
        .into_iter()
        .filter_map(|table| Some((table, all.remove(table)?)))
        .collect();
    let document = all.get("documents").and_then(|rows| items(rows).first());
    let document = document.and_then(|row| said(field(row, "id")));
    let links = [document.ok_or("a document")?.to_owned()];
    let links = [&links[..], &links, &["gone".to_owned()]].concat();
    let w = World::new("meds-links", Edition::Server, NOON, &Value::Object(all))?;
    let c = w.call()?;
    let add = || {
        let fields = [("name", text("Homemade")), ("start", text("2026-10-01"))];
        let new = list::New {
            fields: fields.into(),
            links: &links,
            ..list::New::default()
        };
        list::add(&w.desk, &c, P, &new)
    };
    let rows = || -> Made<Vec<Value>> {
        let held = held::held(&w.desk)?;
        Ok(held.tables.get("doc_links").ok_or("the links")?.clone())
    };
    // named twice and linked once, and one that is no document any more is left out
    let first = add()?.value;
    assert_eq!(rows()?.len(), 1);
    assert_eq!(w.lines()?.0, 2);
    let gone = list::remove(&w.desk, &c, P, first.id)?.value;
    assert!(gone.links.as_slice() == &links[..1] && gone.key == first.key);
    assert!(rows()?.is_empty());

    // a row of the record's to come, as a database put together by hand can hold: linked is linked, hidden is shown
    let keys = vault::lookup::SourceKeys::from(&vault::password::Pepper::from_bytes([7; 32]));
    for (state, lines) in [("linked", 1), ("unlinked", 2)] {
        let reference = records::docs::links::own_reference("med", &int(add()?.value.id + 1));
        let Some(Value::Object(mut row)) = rows()?.pop() else {
            return Err("a link".into());
        };
        row.insert("id", int(900));
        row.insert("state", text(state));
        row.insert(
            "rec_hash",
            text(&records::docs::links::rec_hash(&keys, &reference)),
        );
        held::insert(&w.desk, &[("doc_links", &[Value::Object(row)])])?;
        let before = w.lines()?.0;
        let kept = add()?.value;
        let of = rows()?;
        let states: Vec<_> = of.iter().map(|row| field(row, "state").clone()).collect();
        assert_eq!(states, [text("linked"), text("linked")]);
        assert_eq!(w.lines()?.0 - before, lines, "{state}");
        list::remove(&w.desk, &c, P, kept.id)?;
        list::remove(&w.desk, &c, P, kept.id - 1)?;
        assert!(rows()?.is_empty());
    }

    let kept = add()?.value;
    let more = |document: bool, n: usize, from: usize| -> Made<()> {
        let like = rows()?.first().ok_or("a link")?.clone();
        let Value::Object(like) = like else {
            return Err("a link".into());
        };
        let new = (from..from + n).map(|at| {
            let mut row = like.clone();
            row.insert("id", int(i64::try_from(at).unwrap()));
            row.insert("rec_hash", text(&format!("made-up-{at}")));
            if !document {
                row.insert("doc_hash", text(&format!("made-up-{at}")));
            }
            Value::Object(row)
        });
        held::insert(&w.desk, &[("doc_links", &new.collect::<Vec<_>>())])
    };
    more(true, 198, 1000)?;
    let last = add()?.value;
    let before = (w.tables()?, w.rev()?);
    assert_eq!(
        refusal(add())?,
        (
            Kind::Wrong,
            "A document links to at most 200 records.".to_owned()
        )
    );
    assert!((w.tables()?, w.rev()?) == before);
    list::remove(&w.desk, &c, P, last.id)?;
    more(false, 20_000 - 200, 2000)?;
    add()?;
    list::remove(&w.desk, &c, P, kept.id)?;
    more(false, 1, 50_000)?;
    assert_eq!(
        refusal(add())?.1,
        "A profile keeps at most 20,000 links between documents and records."
    );
    Ok(())
}

#[test]
fn a_removal_names_500_documents_and_no_more() -> Made<()> {
    let id = |n: i64| format!("{n:032x}");
    let of = |rows: Vec<String>| format!("[{}]", rows.join(","));
    let events = (1..=501).map(|n| {
        format!(
            r#"{{"id": {n}, "profile_id": 1, "import_id": 1, "body": {{"t": "2026-09-01T09:00:00", "k": "document", "title": "Made up {n}"}},
                "detail": {{"type": "file", "url": "/api/profiles/1/documents/{}"}}, "key_hash": ""}}"#,
            id(n)
        )
    });
    let documents = (1..=501).map(|n| {
        format!(
            r#"{{"id": "{}", "profile_id": 1, "path": "/made/up/{n}.pdf", "ext": "pdf", "import_id": 1}}"#,
            id(n)
        )
    });
    let all = format!(
        r#"{{"imports": [{{"id": 1, "profile_id": 1, "at": 1794700000, "origin": "upload", "format": "sanguity-data", "meta": {{}}}}], "events": {}, "documents": {}}}"#,
        of(events.collect()),
        of(documents.collect())
    );
    let w = World::new(
        "meds-500-documents",
        Edition::Server,
        NOON,
        &held::parsed(&all)?,
    )?;
    let c = w.call()?;
    let links: Vec<String> = (1..=501).map(id).collect();
    let new = list::New {
        fields: [("name", text("Homemade")), ("start", text("2026-10-01"))].into(),
        links: &links[..500],
        ..list::New::default()
    };
    let made = list::add(&w.desk, &c, P, &new)?.value;
    let held = held::held(&w.desk)?;
    let rows = held.tables.get("doc_links").ok_or("the links")?;
    assert_eq!(rows.len(), 500);
    // one more, linked by another way
    let keys = vault::lookup::SourceKeys::from(&vault::password::Pepper::from_bytes([7; 32]));
    let other = list::add(
        &w.desk,
        &c,
        P,
        &list::New {
            links: &links[500..],
            ..new
        },
    )?
    .value;
    let held = held::held(&w.desk)?;
    let last = held.tables.get("doc_links").and_then(|rows| rows.last());
    let Some(Value::Object(mut last)) = last.cloned() else {
        return Err("a link".into());
    };
    let reference = records::docs::links::own_reference("med", &int(made.id));
    last.insert("id", int(9000));
    last.insert(
        "rec_hash",
        text(&records::docs::links::rec_hash(&keys, &reference)),
    );
    let doc = field(last.get("body").unwrap_or(&Value::Null), "doc").clone();
    last.insert(
        "body",
        Value::Object([("doc", doc), ("rec", reference)].into()),
    );
    held::insert(&w.desk, &[("doc_links", &[Value::Object(last)])])?;
    let gone = list::remove(&w.desk, &c, P, made.id)?.value;
    assert_eq!(gone.links, links[..500]);
    assert_ne!(other.id, made.id);
    let held = held::held(&w.desk)?;
    assert_eq!(held.tables.get("doc_links").map(Vec::len), Some(1));
    Ok(())
}
