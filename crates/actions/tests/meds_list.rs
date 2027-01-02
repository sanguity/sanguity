//! A person's list of medications

mod common;

use std::path::Path;

use actions::desk::Desk;
use actions::fixes;
use actions::meds::{follow, list};
use actions::{ActionError, By, Call, Done, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::meds::list as meds;
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use common::Made;
use common::acts::meds as recorded;
use common::replay::replay;
use common::{desk, held};

const P: ProfileId = ProfileId(1);

#[test]
fn what_0_4_2_recorded_is_done_the_same() -> Made<()> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"));
    let folder = folder.join("../../tests/fixtures/recorded/acts/meds");
    let ran = replay(&recorded::area(), &folder, Edition::Server, "meds-replay")?;
    assert_eq!((ran.asked, ran.asked + ran.carried), (207, 379));
    Ok(())
}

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

    /// The version of an entry, "" for none
    fn version(&self, entry: impl Fn(&Value) -> bool) -> Made<String> {
        let held = held::held(&self.desk)?;
        let rows = held.tables.get("med_entries").ok_or("the entries")?;
        let id = rows
            .iter()
            .find(|row| entry(row))
            .map(|row| field(row, "id"));
        let Some(id) = id.and_then(whole) else {
            return Ok(String::new());
        };
        let read = |r: &Read<'_>| store::rows::versions::of_row(r, P, "med_entries", id);
        let versions = common::rows::read(&self.desk, read)?;
        Ok(versions
            .of("med_entries", id)
            .ok_or("a version")?
            .to_owned())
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

// ------------------------------------------------------------ held to Python

const STEPS: &str = include_str!("data/meds_list.tsv");

/// What a case keeps from one step to the next
struct Case {
    world: World,
    /// Python's random words, each with the one drawn here
    drawn: Vec<(String, String)>,
    /// The last stop or start: whose, and what it was before
    last: (String, Object),
}

fn kind(error: ActionError) -> Made<Value> {
    let (kind, words) = match error {
        ActionError::Said(Said { kind, words, .. }) => (kind, words),
        other => return Err(format!("{other:?}").into()),
    };
    let status = match kind {
        Kind::Wrong => 400,
        Kind::Gone => 404,
        Kind::Stale => 409,
        other => return Err(format!("{other:?}").into()),
    };
    Ok(Value::Array(vec![int(status), text(&words)]))
}

/// What was answered, or the refusal
fn answer<T>(done: Result<Done<T>, ActionError>, of: impl FnOnce(T) -> Object) -> Made<Value> {
    match done {
        Ok(done) => Ok(Value::Object(of(done.value))),
        Err(error) => kind(error),
    }
}

impl Case {
    fn ours(&self, python: &str) -> String {
        let all = self.drawn.iter();
        all.fold(python.to_owned(), |text, (theirs, ours)| {
            text.replace(theirs, ours)
        })
    }

    fn python_s(&self, ours: &Value) -> String {
        let all = self.drawn.iter();
        all.fold(written(ours), |text, (theirs, ours)| {
            text.replace(ours, theirs)
        })
    }

    fn step(&mut self, step: &Value) -> Made<Value> {
        let w = &self.world;
        let (d, c) = (&w.desk, w.call()?);
        let word = |key: &str| said(field(step, key)).unwrap_or_default();
        let given = |key: &str| Some(field(step, key)).filter(|value| **value != Value::Null);
        let number = |key: &str| whole(field(step, key)).unwrap_or_default();
        let Value::Object(fields) = step else {
            return Err("a step".into());
        };
        let was = |now: String| match said(field(step, "was")) {
            Some("now") => Some(now),
            Some("old") => Some("0".repeat(20)),
            was => was.map(str::to_owned),
        };
        let entry = |done: list::Entry| [("id", int(done.id)), ("key", text(&done.key))].into();
        let corrected = |done: list::Corrected| {
            let mut out = Object::from([("id", int(done.id))]);
            if let Some(ids) = done.ids {
                out.insert("ids", Value::Array(ids.into_iter().map(int).collect()));
                out.insert("rule", Value::Null);
            }
            out
        };
        let key = word("key");
        let before = |was: Object| [("key", text(key)), ("was", Value::Object(was))].into();
        match word("do") {
            "add" => {
                let new = list::New {
                    fields: fields.clone(),
                    key: said(field(step, "key")),
                    again: given("again"),
                    links: &[],
                };
                answer(list::add(d, &c, P, &new), entry)
            }
            "change" => {
                let id = number("id");
                let was = was(w.version(|row| *field(row, "id") == int(id))?);
                answer(list::change(d, &c, P, id, fields, was.as_deref()), entry)
            }
            "remove" => answer(list::remove(d, &c, P, number("id")), |done| {
                [
                    ("removed", Value::Object(done.was)),
                    ("key", text(&done.key)),
                    (
                        "links",
                        Value::Array(done.links.iter().map(|doc| text(doc)).collect()),
                    ),
                ]
                .into()
            }),
            "listed" => {
                let fields = match field(step, "fields") {
                    Value::Object(fields) => fields.clone(),
                    _ => {
                        let records = d.records(&c, P)?.ok_or("records")?;
                        let all = meds::history(records.records(), &d.ctx(&c))?;
                        let med = all.iter().find(|med| med.key == key);
                        med.map(meds::listed).unwrap_or_default()
                    }
                };
                let of = |row: &Value| {
                    let body = field(row, "body");
                    *field(body, "key") == text(key) && *field(body, "own") == Value::Null
                };
                let was = was(w.version(of)?);
                let again = given("again");
                let done = list::change_listed(d, &c, P, key, &fields, again, was.as_deref());
                answer(done, |done| {
                    [
                        ("id", done.id.map_or(Value::Null, int)),
                        ("key", text(key)),
                        ("was", done.was.map_or(Value::Null, Value::Object)),
                    ]
                    .into()
                })
            }
            "hide" => {
                let hidden = *field(step, "hidden") == Value::Bool(true);
                answer(list::hide(d, &c, P, key, hidden), |done| {
                    [("id", done.id.map_or(Value::Null, int)), ("key", text(key))].into()
                })
            }
            "stop" => {
                let stop = list::Stop {
                    key,
                    day: word("day"),
                    reason: word("reason"),
                    ahead: match field(step, "ahead") {
                        Value::Bool(ahead) => Some(*ahead),
                        _ => None,
                    },
                };
                let done = list::stop(d, &c, P, &stop);
                if let Ok(done) = &done {
                    self.last = (key.to_owned(), done.value.clone());
                }
                answer(done, before)
            }
            "start" => {
                let done = list::start(d, &c, P, key, word("day"));
                if let Ok(done) = &done {
                    self.last = (key.to_owned(), done.value.clone());
                }
                answer(done, before)
            }
            "back" => {
                let Value::Object(was) = field(step, "was") else {
                    return Err("what it was".into());
                };
                let done = list::put_taking(d, &c, P, key, was);
                answer(done, |()| [("key", text(key))].into())
            }
            "undo" => {
                let (key, was) = &self.last;
                let done = list::put_taking(d, &c, P, key, was);
                answer(done, |()| [("key", text(key))].into())
            }
            "rename" => {
                let also: Vec<i64> = items(field(step, "also"))
                    .iter()
                    .filter_map(whole)
                    .collect();
                let done = list::rename(d, &c, P, number("event"), word("title"), &also);
                answer(done, corrected)
            }
            "merge" => {
                let other = whole(field(step, "other"));
                answer(fixes::merge(d, &c, P, number("event"), other), |id| {
                    [("id", int(id))].into()
                })
            }
            "separate" => answer(list::separate(d, &c, P, number("id")), |n| {
                let n = i64::try_from(n).unwrap_or_default();
                [("ok", Value::Bool(true)), ("n", int(n))].into()
            }),
            other => Err(format!("{other}: no such step").into()),
        }
    }
}

/// Where a case's steps don't do as Python's did
fn differs(case: &str, folder: &str) -> Made<Option<String>> {
    let case = held::parsed(case)?;
    let [given, told] = items(&case) else {
        return Err("a case".into());
    };
    let edition = match field(given, "phone") {
        Value::Bool(true) => Edition::Phone,
        _ => Edition::Server,
    };
    let at = whole(field(given, "at")).ok_or("a time")?;
    let mut case = Case {
        world: World::new(folder, edition, at, field(given, "rows"))?,
        drawn: Vec::new(),
        last: ("nothing".to_owned(), Object::new()),
    };
    let mut theirs = case.world.tables()?;
    for (n, (step, told)) in items(field(given, "steps"))
        .iter()
        .zip(items(told))
        .enumerate()
    {
        case.world.at += 60;
        let [answered, changed, lines, last, rev] = items(told) else {
            return Err("what a step did".into());
        };
        let step = held::parsed(&case.ours(&written(step)))?;
        let here = case.step(&step);
        let here = here.map_err(|e| format!("step {n} {}: {e}", written(&step)))?;
        // what was drawn here stands for what Python counted
        let key = |answer: &Value| said(field(answer, "key")).map(str::to_owned);
        if let (Some(python), Some(ours)) = (key(answered), key(&here))
            && *field(&step, "do") == text("add")
            && *field(&step, "key") == Value::Null
        {
            case.drawn.push((python, ours));
        }
        if let Value::Object(changed) = changed {
            theirs.extend(
                changed
                    .iter()
                    .map(|(t, rows)| (t.as_str().to_owned(), rows.clone())),
            );
        }
        let ours = case.world.tables()?;
        let edits = |of: &Object| items(of.get("edits").unwrap_or(&Value::Null)).to_vec();
        for (python, ours) in edits(&theirs).iter().zip(edits(&ours)) {
            let batch = |row: &Value| said(field(items(row).last()?, "batch")).map(str::to_owned);
            if let (Some(python), Some(ours)) = (batch(python), batch(&ours))
                && !case.drawn.iter().any(|(had, _)| *had == python)
            {
                case.drawn.push((python, ours));
            }
        }
        let (count, detail) = case.world.lines()?;
        for (of, python, ours) in [
            ("answer", answered, here),
            ("rows", &Value::Object(theirs.clone()), Value::Object(ours)),
            ("lines", lines, int(count)),
            ("line", last, detail),
            ("rev", rev, int(case.world.rev()?)),
        ] {
            let (python, ours) = (written(python), case.python_s(&ours));
            if python != ours {
                let step = written(&step);
                return Ok(Some(format!(
                    "step {n} {step}\n{of}: {python}\n here: {ours}\n"
                )));
            }
        }
    }
    Ok(None)
}

#[test]
fn steps_match_python() -> Made<()> {
    let cases: Vec<(usize, &str)> = STEPS.lines().enumerate().collect();
    assert!(cases.len() >= 60);
    let of = |part: usize| {
        let folder = format!("meds-steps-{part}");
        let mut wrong = Vec::new();
        for (n, case) in cases.iter().filter(|(n, _)| n % 4 == part) {
            match differs(case, &folder) {
                Ok(None) => {}
                Ok(Some(said)) => wrong.push(format!("case {n} {said}")),
                Err(error) => wrong.push(format!("case {n}: {error}\n")),
            }
        }
        wrong
    };
    let wrong: Vec<String> = std::thread::scope(|scope| {
        let of = &of;
        let parts: Vec<_> = (0..4).map(|part| scope.spawn(move || of(part))).collect();
        let parts = parts.into_iter();
        parts.flat_map(|part| part.join().unwrap()).collect()
    });
    let shown: String = wrong.iter().take(4).cloned().collect();
    assert!(wrong.is_empty(), "{} differ\n{shown}", wrong.len());
    Ok(())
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

#[test]
fn all_five_follow_a_rename() -> Made<()> {
    let w = World::new("meds-all-five", Edition::Server, NOON, &hung("")?)?;
    let before = kept_by(&w)?;
    let done = list::rename(&w.desk, &w.call()?, P, 1, " Renamedol 10 mg ", &[])?;
    assert_eq!(
        kept_by(&w)?,
        of(&[
            ("med_reminders", "renamedol"),
            ("med_doses", "renamedol"),
            ("journal", "Renamedol 10 mg"),
            ("med_entries", "renamedol"),
            ("med_supply", "renamedol"),
        ])
    );
    // as either version stores it, and reads it
    let edits = w.tables()?.get("edits").cloned().ok_or("the corrections")?;
    let value = items(items(&edits).first().ok_or("a correction")?).last();
    let moved = field(value.ok_or("its value")?, "moved");
    assert_eq!(
        written(moved),
        r#"{"reminders":[[1,"fictionol","renamedol"]],"doses":[[1,"fictionol","renamedol"]],"journal":[[1,"Fictionol 10 mg","Renamedol 10 mg"]],"entries":[[1,"fictionol","renamedol"]],"supply":[[1,"fictionol","renamedol"]]}"#
    );
    assert_eq!(
        w.med("renamedol")?.spans.first().ok_or("a span")?.dose,
        "As I take it"
    );

    let gone = list::separate(&w.desk, &w.call()?, P, done.value.id)?;
    assert_eq!(gone.value, 1);
    assert_eq!(kept_by(&w)?, before);
    Ok(())
}

#[test]
fn the_other_s_own_settings_stay() -> Made<()> {
    let rows = hung(&supply("madeupine", 90))?;
    let w = World::new("meds-own-settings", Edition::Server, NOON, &rows)?;
    let supplies = || -> Made<Vec<(Value, Value)>> {
        let held = held::held(&w.desk)?;
        let rows = held.tables.get("med_supply").ok_or("the supplies")?;
        let of = |row| {
            let body = field(row, "body");
            (
                field(body, "med").clone(),
                field(body, "usual_days").clone(),
            )
        };
        Ok(rows.iter().map(of).collect())
    };
    let both = vec![(text("fictionol"), int(30)), (text("madeupine"), int(90))];
    assert_eq!(supplies()?, both);
    let done = list::rename(&w.desk, &w.call()?, P, 1, "Madeupine 10 mg", &[])?;
    // neither is lost, and what there can be more of went
    assert_eq!(supplies()?, both);
    let doses = kept_by(&w)?;
    assert!(doses.contains(&("med_doses".to_owned(), "madeupine".to_owned())));
    list::separate(&w.desk, &w.call()?, P, done.value.id)?;
    assert_eq!(supplies()?, both);
    assert!(kept_by(&w)?.contains(&("med_doses".to_owned(), "fictionol".to_owned())));
    Ok(())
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

#[test]
fn a_phone_corrects_the_records_its_own_way() -> Made<()> {
    // the list is the same on both editions, but for these
    let w = three_doses("meds-phone-list", Edition::Phone, ["fictionol"; 3])?;
    let c = w.call()?;
    list::stop(&w.desk, &c, P, &on("2026-11-10", "", None))?;
    assert_eq!(w.med("fictionol")?.stop.as_deref(), Some("2026-11-10"));
    let merged = refusal(fixes::merge(&w.desk, &c, P, 1, Some(2)))?;
    assert_eq!(merged, (Kind::Gone, "Not found.".to_owned()));
    let renamed = refusal(list::rename(&w.desk, &c, P, 1, "Renamedol", &[]))?;
    assert_eq!(renamed.0, Kind::Busy);
    let separated = refusal(list::separate(&w.desk, &c, P, 1))?;
    assert_eq!(separated.0, Kind::Busy);
    Ok(())
}

#[test]
fn only_a_medication_s_renames_and_merges_are_taken_back() -> Made<()> {
    let edit = |id: i64, action: &str, kind: &str| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "target": "{id}", "target_key": "{id}", "action": "{action}", "value": {{"was": {{"k": "{kind}", "t": "2026-08-01", "title": "x"}}}}, "created_by": 2, "at": 1794700000}}"#
        )
    };
    let edits = [
        edit(1, "hide", "med"),
        edit(2, "rename", "visit"),
        edit(3, "merge", "visit"),
        edit(4, "merge", "rx"),
        edit(5, "rename", "med"),
    ];
    let w = world("meds-others-edits", &TWO, &[])?;
    let edits = held::parsed(&format!("[{}]", edits.join(",")))?;
    held::insert(&w.desk, &[("edits", items(&edits))])?;
    let c = w.call()?;
    for (id, mine) in [
        (1, false),
        (2, false),
        (3, false),
        (4, true),
        (5, true),
        (6, false),
    ] {
        let done = list::separate(&w.desk, &c, P, id);
        match mine {
            true => assert_eq!(done?.value, 1, "{id}"),
            false => assert_eq!(
                refusal(done)?,
                (Kind::Gone, "No such edit.".to_owned()),
                "{id}"
            ),
        }
    }
    // nor is a record renamed or joined here that is no medication's
    let listed = held::parsed(
        r#"[{"id": 9, "profile_id": 1, "import_id": 1, "body": {"t": "2026-09-09T10:00:00", "k": "visit", "title": "A visit"}, "detail": null, "key_hash": ""}]"#,
    )?;
    held::insert(&w.desk, &[("events", items(&listed))])?;
    let none = (
        Kind::Wrong,
        "There's no such event in this profile's records.".to_owned(),
    );
    assert_eq!(refusal(list::rename(&w.desk, &c, P, 9, "x", &[]))?, none);
    // a merge is of any two records: one with a medication folded in is no medication's, and isn't taken back here
    let merged = fixes::merge(&w.desk, &c, P, 9, Some(1))?.value;
    let apart = refusal(list::separate(&w.desk, &c, P, merged))?;
    assert_eq!(apart, (Kind::Gone, "No such edit.".to_owned()));
    fixes::undo(&w.desk, &c, P, merged)?;
    let merged = fixes::merge(&w.desk, &c, P, 1, Some(9))?.value;
    assert_eq!(list::separate(&w.desk, &c, P, merged)?.value, 1);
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
    ("rename", |d, c| {
        list::rename(d, c, P, 1, "Renamedol", &[]).map(drop)
    }),
    ("merge", |d, c| fixes::merge(d, c, P, 1, Some(2)).map(drop)),
    ("separate", |d, c| list::separate(d, c, P, 1).map(drop)),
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
    let w = world(test, &listed, &[mine, own])?;
    let edit = r#"[{"id": 1, "profile_id": 1, "target": "made-up", "target_key": "made-up", "action": "rename", "value": {"was": {"k": "med", "t": "2026-08-01", "title": "Made up"}, "title": "Ended"}, "created_by": 2, "at": 1794700000}]"#;
    held::insert(&w.desk, &[("edits", items(&held::parsed(edit)?))])?;
    Ok(w)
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
            let entry = || -> Made<String> {
                let tables = store::raw::read(w.desk.store())?;
                let rows = tables.iter().find(|(table, _)| table == "med_entries");
                let (_, rows) = rows.ok_or("the entries")?;
                let row = usize::try_from(id - 1)?;
                Ok(format!("{:?}", rows.get(row).ok_or("the entry")?))
            };
            let (before, damaged) = (bodies()?, entry()?);
            let done = act(&w.desk, &w.call()?);
            // these ask for no entry but the one they are of
            if name == "add" || (id == 1 && matches!(name, "change" | "remove")) {
                done.map_err(|e| format!("{name} {id}: {e:?}"))?;
                assert!(entry()? == damaged, "{name} {id}");
                continue;
            }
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
fn two_thousand_are_renamed_at_once_and_no_more() -> Made<()> {
    let w = world("meds-renamed", &TWO, &[])?;
    let c = w.call()?;
    let also = |n: i64| (100..100 + n).collect::<Vec<i64>>();
    let rename = |also: &[i64]| refusal(list::rename(&w.desk, &c, P, 1, "Renamedol", also));
    assert_eq!(
        rename(&also(2000))?.1,
        "Some of those entries aren't like this one any more; open it again to see them."
    );
    assert_eq!(
        rename(&also(2001))?.1,
        "At most 2000 similar entries can be changed at once."
    );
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

// ------------------------------------------------------------ records that can't be read

/// Puts what can't be read in the place of one column of a row
fn damage_column(w: &World, table: &str, column: &str, id: i64) -> Made<()> {
    use store::raw::{Cell, Change, change};
    let update = Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![(column.to_owned(), Cell::Text("damaged".to_owned()))],
    };
    w.desk.forget_all();
    Ok(change(w.desk.store(), &[update])?)
}

/// Fictionol listed twice, the second the newer, and Madeupine, with a dose and a reminder on Fictionol
fn two_listings(test: &str, second: &str, status: [&str; 2]) -> Made<World> {
    let listed = listings(&[
        ("2026-09-01", "Fictionol 10 mg", "One a day", status[0]),
        ("2026-09-02", second, "One a day", status[1]),
        ("2026-09-03", "Madeupine 5 mg", "One at night", "Active"),
    ]);
    let dose = r#"{"med": "fictionol", "name": "Fictionol 10 mg", "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": null, "amount": null, "unit": ""}"#;
    let reminder = r#"{"med": "fictionol", "name": "Fictionol 10 mg", "times": ["08:00"], "amounts": [{"amount": 1.0, "unit": "tablet"}], "days": ["mo"], "from": "2026-11-01", "until": null, "asneeded": false, "dose": null, "tz": "UTC"}"#;
    let all = format!(
        r#"{{{listed}, "med_doses": {}, "med_reminders": {}}}"#,
        rows(&[dose]),
        rows(&[reminder])
    );
    World::new(test, Edition::Server, NOON, &held::parsed(&all)?)
}

/// All that is saved
fn saved(w: &World) -> Made<String> {
    Ok(format!("{:?}", store::raw::read(w.desk.store())?))
}

/// That `done` is refused for what can't be read, and saves nothing
fn unread<T>(
    w: &World,
    what: &str,
    done: impl FnOnce() -> Result<Done<T>, ActionError>,
) -> Made<()> {
    let before = saved(w)?;
    let done = done().map(drop);
    assert!(
        matches!(done, Err(ActionError::Unreadable)),
        "{what}: {done:?}"
    );
    assert!(saved(w)? == before, "{what}: saved");
    Ok(())
}

#[test]
fn a_rename_is_refused_where_a_record_can_t_be_read() -> Made<()> {
    for column in ["body", "detail"] {
        let w = two_listings(
            &format!("meds-unread-rename-{column}"),
            "Fictionol 10 mg",
            ["Active"; 2],
        )?;
        damage_column(&w, "events", column, 2)?;
        let c = w.call()?;
        unread(&w, column, || {
            list::rename(&w.desk, &c, P, 1, "Madeupine 10 mg", &[])
        })?;
    }
    Ok(())
}

#[test]
fn a_rename_is_refused_where_a_correction_can_t_be_read() -> Made<()> {
    // the second listing is Fictionol by a correction alone
    let w = two_listings("meds-unread-edit", "Otherol 10 mg", ["Active"; 2])?;
    let c = w.call()?;
    list::rename(&w.desk, &c, P, 2, "Fictionol 20 mg", &[])?;
    damage_column(&w, "edits", "value", 1)?;
    unread(&w, "a correction", || {
        list::rename(&w.desk, &c, P, 1, "Madeupine 10 mg", &[])
    })
}

#[test]
fn an_undo_is_refused_where_a_record_can_t_be_read() -> Made<()> {
    let w = two_listings("meds-unread-undo", "Fictionol 10 mg", ["Active"; 2])?;
    let c = w.call()?;
    let renamed = list::rename(&w.desk, &c, P, 2, "Madeupine 10 mg", &[])?;
    damage_column(&w, "events", "body", 1)?;
    unread(&w, "undo", || {
        list::separate(&w.desk, &c, P, renamed.value.id)
    })
}

#[test]
fn a_result_or_a_cost_that_can_t_be_read_refuses_no_rename() -> Made<()> {
    let w = two_listings("meds-unread-other", "Fictionol 10 mg", ["Active"; 2])?;
    let more = held::parsed(
        r#"{"series": [{"id": 1, "profile_id": 1, "import_id": 1, "body": {"name": "Made up", "unit": "u"}, "key_hash": ""}],
            "results": [{"id": 1, "profile_id": 1, "import_id": 1, "series_id": 1, "body": ["2026-09-01", 1.0]}]}"#,
    )?;
    let Value::Object(more) = more else {
        return Err("the rows".into());
    };
    for (table, rows) in &more {
        held::insert(&w.desk, &[(table.as_str(), items(rows))])?;
    }
    let day = r#"[{"id": 1, "profile_id": 1, "target": "made-up", "target_key": "made-up", "action": "result_day", "value": {"day": "2026-09-01"}, "created_by": 2, "at": 1794700000}]"#;
    held::insert(&w.desk, &[("edits", items(&held::parsed(day)?))])?;
    damage_column(&w, "results", "body", 1)?;
    damage_column(&w, "events", "cost", 3)?;
    // a result's day says nothing of a medication either
    damage_column(&w, "edits", "value", 1)?;
    list::rename(&w.desk, &w.call()?, P, 1, "Renamedol", &[])?;
    Ok(())
}

#[test]
fn nothing_is_said_to_be_missing_where_a_record_can_t_be_read() -> Made<()> {
    let w = world("meds-unread-only", &TWO[..1], &[])?;
    damage_column(&w, "events", "body", 1)?;
    let c = w.call()?;
    let fields = Object::from([("note", text("Made-up words"))]);
    let was = Object::from([("stop", text("2026-11-10"))]);
    unread(&w, "stop", || {
        list::stop(&w.desk, &c, P, &on("2026-11-15", "", None))
    })?;
    unread(&w, "start", || {
        list::start(&w.desk, &c, P, "fictionol", "2026-11-15")
    })?;
    unread(&w, "undo", || {
        list::put_taking(&w.desk, &c, P, "fictionol", &was)
    })?;
    unread(&w, "hide", || list::hide(&w.desk, &c, P, "fictionol", true))?;
    unread(&w, "change", || {
        list::change_listed(&w.desk, &c, P, "fictionol", &fields, None, Some(""))
    })?;
    unread(&w, "merge", || fixes::merge(&w.desk, &c, P, 1, Some(1)))?;
    // one of the person's own is asked of the entries alone
    let own = on("2026-11-15", "", None);
    let own = list::Stop {
        key: "own:00000000000000aa",
        ..own
    };
    assert_eq!(
        refusal(list::stop(&w.desk, &c, P, &own))?,
        (Kind::Gone, "No such medication.".to_owned())
    );
    Ok(())
}

#[test]
fn what_the_older_record_says_is_not_held_to_where_the_newer_can_t_be_read() -> Made<()> {
    let stop = on("2026-11-15", "", None);
    let since = on("2026-08-01", "", None);
    // as the older has it, it is over
    let w = two_listings("meds-unread-over", "Fictionol 10 mg", ["Stopped", "Active"])?;
    damage_column(&w, "events", "body", 2)?;
    let c = w.call()?;
    unread(&w, "stopped already", || list::stop(&w.desk, &c, P, &stop))?;
    // as the older has it, it is taken
    let w = two_listings(
        "meds-unread-taken",
        "Fictionol 10 mg",
        ["Active", "Stopped"],
    )?;
    damage_column(&w, "events", "body", 2)?;
    let c = w.call()?;
    unread(&w, "taken now", || {
        list::start(&w.desk, &c, P, "fictionol", "2026-11-15")
    })?;
    unread(&w, "taken from", || list::stop(&w.desk, &c, P, &since))?;
    let was = held::parsed(r#"{"again": [{"from": "2026-11-01", "to": "", "reason": ""}]}"#)?;
    let Value::Object(was) = was else {
        return Err("what it had".into());
    };
    unread(&w, "no stop before it", || {
        list::put_taking(&w.desk, &c, P, "fictionol", &was)
    })?;
    let again = was.get("again");
    unread(&w, "no stop before it, changed", || {
        list::change_listed(&w.desk, &c, P, "fictionol", &Object::new(), again, Some(""))
    })?;
    // what the person says of it is still saved
    list::stop(&w.desk, &c, P, &stop)?;
    list::hide(&w.desk, &c, P, "madeupine", true)?;
    Ok(())
}

#[test]
fn a_damaged_dose_or_supply_row_keeps_no_one_from_their_list() -> Made<()> {
    for edition in [Edition::Server, Edition::Phone] {
        for table in ["med_doses", "med_supply", "med_reminders", "journal"] {
            let listed = listings(&TWO);
            let dose = r#"{"med": "fictionol", "name": "Fictionol 10 mg", "t": "2026-11-14T08:00", "status": "taken", "note": "", "slot": null, "amount": null, "unit": ""}"#;
            let reminder = r#"{"med": "fictionol", "name": "Fictionol 10 mg", "times": ["08:00"], "amounts": [{"amount": 1.0, "unit": "tablet"}], "days": ["mo"], "from": "2026-11-01", "until": null, "asneeded": false, "dose": null, "tz": "UTC"}"#;
            let settled = supply("fictionol", 30);
            let ache = r#"{"kind": "side_effect", "t": "2026-11-02", "title": "Made-up ache", "severity": null, "note": "", "med": "Fictionol 10 mg"}"#;
            let all = format!(
                r#"{{{listed}, "med_doses": {}, "med_reminders": {}, "med_supply": {}, "journal": {}}}"#,
                rows(&[dose]),
                rows(&[reminder]),
                rows(&[&settled]),
                rows(&[ache])
            );
            let name = format!("meds-unmarked-{table}-{edition:?}");
            let rows = held::parsed(&all)?;
            let w = match edition {
                Edition::Server => World::new(&name, edition, NOON, &rows)?,
                Edition::Phone => World::over(phone(&name)?, NOON, &rows)?,
            };
            damage_column(&w, table, "body", 1)?;
            let c = w.call()?;
            let fields = Object::from([("name", text("Homemade")), ("start", text("2026-10-01"))]);
            let new = list::New {
                fields: fields.clone(),
                ..list::New::default()
            };
            let own = list::add(&w.desk, &c, P, &new).map_err(|e| format!("{name}: {e:?}"))?;
            let was = versions(&w.desk, own.value.id)?.ok_or("a version")?;
            list::change(&w.desk, &c, P, own.value.id, &fields, Some(&was))?;
            if edition == Edition::Phone {
                let was = versions(&w.desk, own.value.id)?.ok_or("a version")?;
                let mut named = fields.clone();
                named.insert("name", text("Homebrew"));
                let done = list::change(&w.desk, &c, P, own.value.id, &named, Some(&was));
                done.map_err(|e| format!("{name}: {e:?}"))?;
            }
            let stop = on("2026-11-15", "", None);
            let had = list::stop(&w.desk, &c, P, &stop).map_err(|e| format!("{name}: {e:?}"))?;
            list::put_taking(&w.desk, &c, P, "fictionol", &had.value)?;
            list::stop(&w.desk, &c, P, &stop)?;
            list::start(&w.desk, &c, P, "fictionol", "2026-11-15")?;
            let hidden = list::hide(&w.desk, &c, P, "madeupine", true)?;
            let id = hidden.value.id.ok_or("a change")?;
            let was = versions(&w.desk, id)?.ok_or("a version")?;
            let made = Object::from([("note", text("Made-up words"))]);
            list::change_listed(&w.desk, &c, P, "madeupine", &made, None, Some(&was))?;
        }
    }
    Ok(())
}

#[test]
fn a_column_that_can_t_be_read_is_said_so() -> Made<()> {
    let w = ready("meds-column")?;
    damage_column(&w, "med_entries", "created", 1)?;
    let c = w.call()?;
    unread(&w, "an entry", || {
        list::hide(&w.desk, &c, P, "fictionol", true)
    })?;
    unread(&w, "its own entry", || list::remove(&w.desk, &c, P, 1))?;
    let w = two_listings("meds-column-edit", "Fictionol 10 mg", ["Active"; 2])?;
    let c = w.call()?;
    let renamed = list::rename(&w.desk, &c, P, 1, "Renamedol", &[])?;
    damage_column(&w, "edits", "at", renamed.value.id)?;
    unread(&w, "a correction", || {
        list::rename(&w.desk, &c, P, 1, "Otherol", &[])
    })?;
    unread(&w, "an undo", || {
        list::separate(&w.desk, &c, P, renamed.value.id)
    })
}

// ------------------------------------------------------------ rules of their own, further

#[test]
fn an_earlier_start_keeps_the_later_of_its_two_ends() -> Made<()> {
    let mine = r#"{"key":"own:00000000000000aa","own":true,"name":"Homemade","start":"2026-11-10","stop":"2026-11-05","status":"Stopped","again":[{"from":"2026-11-10","to":""}]}"#;
    let w = world("meds-start-ends", &TWO, &[mine])?;
    list::start(&w.desk, &w.call()?, P, "own:00000000000000aa", "2026-11-12")?;
    let entry = entry(&w)?;
    assert!(
        entry.contains(r#"{"from":"2026-11-10","to":"2026-11-10"}"#),
        "{entry}"
    );
    Ok(())
}

fn zone_rows(w: &World, user: &str, zone: &str) -> Made<()> {
    let row = format!(
        r#"[{{"id": 1, "key": "dates.timeZone", "profile_id": null, "user_id": {user}, "value": "{zone}", "sealed": null, "changed": 1794700000, "changed_by": null}}]"#
    );
    held::insert(&w.desk, &[("settings", items(&held::parsed(&row)?))])
}

#[test]
fn whether_it_is_taken_goes_by_the_server_s_day() -> Made<()> {
    let listed = [("2026-09-01", "Examplol 10 mg", "One a day", "Active")];
    let mine = r#"{"key":"examplol","stop":"2026-11-15","status":"Stopped"}"#;
    let mut w = world("meds-server-day", &listed, &[mine])?;
    // 03:00 on the 15th here, and still the 14th where the person is
    w.at = NOON - 9 * 3600;
    zone_rows(&w, "2", "America/Los_Angeles")?;
    let stop = list::Stop {
        key: "examplol",
        ..on("2026-11-14", "", None)
    };
    assert_eq!(
        refusal(list::stop(&w.desk, &w.call()?, P, &stop))?.1,
        "It's listed as stopped already."
    );
    Ok(())
}

#[test]
fn a_day_to_come_goes_by_the_install_s_zone() -> Made<()> {
    for (zone, ahead) in [("Pacific/Kiritimati", false), ("Pacific/Pago_Pago", true)] {
        let name = format!("meds-install-zone-{ahead}");
        let w = world(&name, &TWO, &[])?;
        zone_rows(&w, "null", zone)?;
        list::stop(&w.desk, &w.call()?, P, &on("2026-11-16", "", None))?;
        let entry = entry(&w)?;
        assert_eq!(entry.contains(r#""ahead":true"#), ahead, "{zone}: {entry}");
    }
    Ok(())
}

// ------------------------------------------------------------ the documents of records merged

/// Records that each hold the document of their number, whose hash is the one given
fn filed(test: &str, hashes: &[Option<&str>]) -> Made<World> {
    let mut events = Vec::new();
    let mut documents = Vec::new();
    for (n, sha) in (1..).zip(hashes) {
        let doc = format!("{n:032x}");
        events.push(format!(
            r#"{{"id": {n}, "profile_id": 1, "import_id": 1, "body": {{"t": "2026-09-0{n}T09:00:00", "k": "med", "title": "Fictionol {n} mg"}},
                "detail": {{"type": "file", "url": "/api/profiles/1/documents/{doc}"}}, "key_hash": ""}}"#
        ));
        let sha = sha.map_or("null".to_owned(), |sha| format!(r#""{}""#, sha.repeat(64)));
        documents.push(format!(
            r#"{{"id": "{doc}", "profile_id": 1, "path": "/made/up/{n}.pdf", "ext": "pdf", "import_id": 1, "sha": {sha}, "rules_run": 0}}"#
        ));
    }
    let all = format!(
        r#"{{"imports": [{{"id": 1, "profile_id": 1, "at": 1794700000, "origin": "upload", "format": "sanguity-data", "meta": {{}}}}], "events": [{}], "documents": [{}]}}"#,
        events.join(","),
        documents.join(",")
    );
    World::new(test, Edition::Server, NOON, &held::parsed(&all)?)
}

#[test]
fn a_record_folded_in_already_is_merged_by_the_file_it_holds() -> Made<()> {
    // 2 is a copy of 1's file, and 3 another of it
    let w = filed("meds-folded-same", &[Some("a"), Some("a"), Some("a")])?;
    let c = w.call()?;
    fixes::merge(&w.desk, &c, P, 3, Some(2))?;
    fixes::merge(&w.desk, &c, P, 1, Some(2))?;
    // 2 holds another file than 1
    let w = filed("meds-folded-other", &[Some("a"), Some("b"), Some("b")])?;
    let c = w.call()?;
    fixes::merge(&w.desk, &c, P, 3, Some(2))?;
    assert_eq!(
        refusal(fixes::merge(&w.desk, &c, P, 1, Some(2)))?.1,
        "Each of these records holds a document, and a record can hold only one, so they weren't merged. To keep them together, open the document and use Link a record."
    );
    Ok(())
}

#[test]
fn files_that_can_t_be_compared_are_not_merged() -> Made<()> {
    for (test, hashes) in [
        ("meds-unhashed-first", [None, Some("a")]),
        ("meds-unhashed-second", [Some("a"), None]),
        ("meds-unhashed-both", [None, None]),
    ] {
        let w = filed(test, &hashes)?;
        assert_eq!(
            refusal(fixes::merge(&w.desk, &w.call()?, P, 1, Some(2)))?.1,
            "Each of these records holds a document, and a record can hold only one, so they weren't merged. To keep them together, open the document and use Link a record.",
            "{test}"
        );
    }
    Ok(())
}

/// Otherol stopped in August, and a later record of it renamed to Fictionol by a correction that can't be read, so that
/// it is listed as Otherol again; and Madeupine. `alone`: with no record of Otherol but the renamed one
fn renamed_unread(test: &str, later: &str, alone: bool) -> Made<World> {
    let mut listed = vec![
        ("2026-10-01", "Otherol 10 mg", "One a day", later),
        ("2026-09-02", "Madeupine 5 mg", "One at night", "Active"),
    ];
    if !alone {
        listed.push(("2026-08-20", "Otherol 5 mg", "One a day", "Stopped"));
    }
    let w = world(test, &listed, &[])?;
    let renamed = list::rename(&w.desk, &w.call()?, P, 1, "Fictionol 10 mg", &[])?;
    damage_column(&w, "edits", "value", renamed.value.id)?;
    Ok(w)
}

#[test]
fn a_medication_whose_rename_can_t_be_read_is_left_as_it_is() -> Made<()> {
    for alone in [false, true] {
        for later in ["Active", "Stopped"] {
            let w = renamed_unread(
                &format!("meds-renamed-unread-{later}-{alone}"),
                later,
                alone,
            )?;
            let c = w.call()?;
            let stop = list::Stop {
                key: "otherol",
                day: "2026-11-15",
                reason: "",
                ahead: None,
            };
            unread(&w, "stop", || list::stop(&w.desk, &c, P, &stop))?;
            unread(&w, "start", || {
                list::start(&w.desk, &c, P, "otherol", "2026-11-15")
            })?;
            unread(&w, "hide", || list::hide(&w.desk, &c, P, "otherol", true))?;
            let note = Object::from([("note", text("Made-up words"))]);
            unread(&w, "change", || {
                list::change_listed(&w.desk, &c, P, "otherol", &note, None, Some(""))
            })?;
            let other = list::Stop {
                key: "madeupine",
                ..stop
            };
            list::stop(&w.desk, &c, P, &other)?;
            list::start(&w.desk, &c, P, "madeupine", "2026-11-15")?;
            list::hide(&w.desk, &c, P, "madeupine", true)?;
        }
    }
    Ok(())
}

#[test]
fn a_change_is_refused_where_a_listing_can_t_be_read() -> Made<()> {
    let listed = listings(&[
        ("2026-09-01", "Fictionol 10 mg", "One a day", "Active"),
        ("2026-10-01", "Fictionol 10 mg", "Two a day", "Active"),
    ]);
    let all = held::parsed(&format!("{{{listed}}}"))?;
    for edition in [Edition::Server, Edition::Phone] {
        let name = format!("meds-change-unread-{edition:?}");
        let w = match edition {
            Edition::Server => World::new(&name, edition, NOON, &all)?,
            Edition::Phone => World::over(phone(&name)?, NOON, &all)?,
        };
        let c = w.call()?;
        let dose = Object::from([("dose", text("One a day"))]);
        let made = list::change_listed(&w.desk, &c, P, "fictionol", &dose, None, Some(""))?;
        let id = made.value.id.ok_or("a change")?;
        damage(&w, "events", 2)?;
        let was = versions(&w.desk, id)?.ok_or("a version")?;
        let mut sent = dose.clone();
        sent.insert("note", text("Made-up words"));
        unread(&w, &name, || {
            list::change_listed(&w.desk, &c, P, "fictionol", &sent, None, Some(&was))
        })?;
    }
    Ok(())
}

#[test]
fn a_rename_is_refused_where_a_record_is_no_object() -> Made<()> {
    for (n, body) in ["[1]", r#""made up""#, "7"].into_iter().enumerate() {
        let listed = listings(&TWO);
        let odd = format!(
            r#"{{"id": 3, "profile_id": 1, "import_id": 1, "body": {body}, "detail": null, "key_hash": ""}}"#
        );
        let all = format!("{{{listed}}}").replace("}]}", &format!("}}, {odd}]}}"));
        let name = format!("meds-no-object-{n}");
        let w = World::new(&name, Edition::Server, NOON, &held::parsed(&all)?)?;
        let c = w.call()?;
        unread(&w, body, || {
            list::rename(&w.desk, &c, P, 1, "Renamedol", &[])
        })?;
    }
    Ok(())
}

#[test]
fn a_merge_that_can_t_be_read_leaves_its_medication_to_be_stopped() -> Made<()> {
    let w = two_listings("meds-merge-unread", "Otherol 10 mg", ["Active"; 2])?;
    let c = w.call()?;
    let merged = fixes::merge(&w.desk, &c, P, 1, Some(2))?;
    damage_column(&w, "edits", "value", merged.value)?;
    list::stop(&w.desk, &c, P, &on("2026-11-15", "", None))?;
    Ok(())
}
