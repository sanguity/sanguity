//! A person's list of medications

mod common;

use std::path::Path;

use actions::desk::Desk;
use actions::meds::follow;
use actions::{ActionError, By, Call};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::meds::list as meds;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use common::Made;
use common::{desk, held};

const P: ProfileId = ProfileId(1);

// ------------------------------------------------------------ a profile made up of rows

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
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

    fn rev(&self) -> Made<i64> {
        let held = held::held(&self.desk)?;
        let profile = held.tables.get("profiles").and_then(|rows| rows.first());
        Ok(whole(field(profile.ok_or("the profile")?, "records_rev")).ok_or("a revision")?)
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
