//! Corrections of the records: on what 0.4.2 recorded, step by step against its own routes, and each rule by itself

mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;
use std::path::Path;

use actions::fixes::{self, Alike, Brought, ResultDay, load_back};
use actions::{ActionError, By, Call, Denied, Desk, Done, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::{Edition, Limit, LogicError};
use store::raw::{self, Cell, Change};
use store::rows::people::{Role, memberships, role_of};
use store::rows::{ProfileId, UserId};
use store::tx::Read;
use vault::password::Pepper;

use common::Made;
use common::acts::fixes as recorded;
use common::desk::{AT, parts};
use common::held;
use common::replay::replay;
use common::rows::write;
use common::table::{json, object, written};

const P: ProfileId = ProfileId(1);
const EDITOR: UserId = UserId(2);
const VIEWER: UserId = UserId(3);
const STRANGER: UserId = UserId(4);

// ------------------------------------------------------------ values

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn field<'a>(of: &'a Value, key: &str) -> &'a Value {
    match of {
        Value::Object(of) => of.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn word<'a>(of: &'a Object, key: &str) -> Option<&'a str> {
    match of.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

fn number(of: &Value, key: &str) -> Option<i64> {
    match field(of, key) {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

// ------------------------------------------------------------ a desk with records in it

fn still(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct World {
    desk: Desk,
    zone: Zone,
    at: i64,
}

/// The tables whose rows a correction changes, and the rest of what a step is held to
const TABLES: [&str; 3] = ["edits", "documents", "activity"];

fn pepper() -> Pepper {
    Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }))
}

/// Made-up accounts and a profile, and the rows of `tables`
fn world(test: &str, edition: Edition, tables: &Object) -> Made<World> {
    let mut parts = parts(test, edition)?;
    // the recorder's, which the tables' hashes are made with
    parts.pepper = pepper();
    let desk = Desk::new(parts);
    let fixed = json(
        r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794000000},
                      {"id": 3, "username": "viewer", "pw_hash": "made-up", "created": 1794000000},
                      {"id": 4, "username": "stranger", "pw_hash": "made-up", "created": 1794000000}],
            "profiles": [{"id": 1, "name": "Made up", "created": 1794000000, "records_rev": 1}],
            "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"},
                            {"user_id": 3, "profile_id": 1, "role": "viewer"}]}"#,
    )?;
    held::clear(&desk, "meta")?;
    let world = World {
        desk,
        zone: Zone::utc(),
        at: AT,
    };
    world.insert(object(&fixed)?)?;
    world.insert(tables)?;
    Ok(world)
}

/// An entry of import 1 as its row is
fn event(id: i64, k: &str, t: &str, title: &str, detail: &str) -> String {
    of_import(1, id, k, t, title, detail)
}

fn of_import(import: i64, id: i64, k: &str, t: &str, title: &str, detail: &str) -> String {
    format!(
        r#"{{"id": {id}, "profile_id": 1, "import_id": {import}, "detail": {detail},
            "body": {{"k": "{k}", "t": "{t}", "title": "{title}", "key": "made:{id}"}}}}"#
    )
}

fn imports(ids: &[i64]) -> String {
    let one = |id: &i64| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "at": 1794000000, "origin": "upload", "format": "csv", "meta": {{}}}}"#
        )
    };
    ids.iter().map(one).collect::<Vec<_>>().join(",")
}

fn visit(id: i64) -> String {
    event(id, "visit", "2026-03-01T10:00:00", "Made visit", "null")
}

/// A server's profile of these events
fn of(test: &str, events: &[String]) -> Made<World> {
    with(test, events, "")
}

/// [`of`], with other tables
fn with(test: &str, events: &[String], more: &str) -> Made<World> {
    let rows = format!(
        r#"{{"imports": [{}], "events": [{}]{more}}}"#,
        imports(&[1, 2]),
        events.join(",")
    );
    world(test, Edition::Server, object(&json(&rows)?)?)
}

impl World {
    fn insert(&self, tables: &Object) -> Made<()> {
        let all: Vec<(&str, &[Value])> = tables
            .iter()
            .map(|(table, rows)| (table.as_str(), items(Some(rows))))
            .collect();
        held::insert(&self.desk, &all)
    }

    fn call(&self, user: UserId) -> Made<Call<'_>> {
        let name = match user {
            EDITOR => "editor",
            VIEWER => "viewer",
            _ => "stranger",
        };
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163).ok_or("a day")?;
        let within = self.at.rem_euclid(86_400);
        Ok(Call {
            by: By::Person {
                user,
                name,
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &still,
            now: DateTime {
                date,
                hour: u8::try_from(within / 3600)?,
                minute: u8::try_from(within / 60 % 60)?,
                second: u8::try_from(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    fn editor(&self) -> Made<Call<'_>> {
        self.call(EDITOR)
    }

    /// Every row of [`TABLES`] as written, and the records' revision
    fn state(&self) -> Made<State> {
        let held = held::held(&self.desk)?;
        let mut out = State::new();
        for table in TABLES {
            for row in held.tables.get(table).into_iter().flatten() {
                let id = match field(row, "id") {
                    Value::Str(id) => text(id),
                    id => id.clone(),
                };
                out.insert((table.to_owned(), written(&id)), row.clone());
            }
        }
        let profile = held.tables.get("profiles").and_then(|rows| rows.first());
        let rev = field(profile.ok_or("the profile")?, "records_rev").clone();
        out.insert(("rev".to_owned(), "1".to_owned()), rev);
        Ok(out)
    }

    /// Each correction: its number, its kind and its value
    fn edits(&self) -> Made<Vec<(i64, String, Value)>> {
        let held = held::held(&self.desk)?;
        let rows = held.tables.get("edits").cloned().unwrap_or_default();
        let one = |row: &Value| -> Made<(i64, String, Value)> {
            let action = word(object(row)?, "action").unwrap_or_default().to_owned();
            let id = number(row, "id").ok_or("a number")?;
            Ok((id, action, field(row, "value").clone()))
        };
        rows.iter().map(one).collect()
    }

    /// The entries the page shows: each one's number, kind, day and time, and title
    fn shown(&self) -> Made<Vec<(i64, String, String, String)>> {
        let records = self.desk.records(&self.editor()?, P)?.ok_or("records")?;
        let events = records.records().events.iter().map(|event| {
            let said = |text: &Option<Box<str>>| text.as_deref().unwrap_or_default().to_owned();
            let (t, title) = (said(&event.t), said(&event.title));
            (event.id, event.kind.to_string(), t, title)
        });
        Ok(events.collect())
    }

    fn ids(&self) -> Made<Vec<i64>> {
        Ok(self.shown()?.into_iter().map(|one| one.0).collect())
    }

    /// The results' times as Labs has them
    fn times(&self) -> Made<Vec<String>> {
        let records = self.desk.records(&self.editor()?, P)?.ok_or("records")?;
        let labs = records.records().labs.iter();
        let times = labs.flat_map(|series| series.points.iter().map(|p| p.t.to_string()));
        Ok(times.collect())
    }

    /// A table's rows as they are stored, whether or not they open
    fn stored(&self, table: &str) -> Made<Vec<raw::Cells>> {
        let all = raw::read(self.desk.store())?;
        let found = all.into_iter().find(|(name, _)| name == table);
        Ok(found.ok_or("the table")?.1)
    }

    /// The last activity line
    fn said(&self) -> Made<String> {
        let held = held::held(&self.desk)?;
        let last = held.tables.get("activity").and_then(|rows| rows.last());
        Ok(last.map_or(String::new(), |row| written(field(row, "detail"))))
    }

    fn rename(&self, event: i64, title: &str) -> Made<i64> {
        let c = self.editor()?;
        let done = fixes::rename(&self.desk, &c, P, event, title, Alike::default())?;
        Ok(done.value.id)
    }

    /// A stored text that doesn't open any more
    fn garble(&self, table: &str, id: i64, column: &str) -> Made<()> {
        let change = Change::Update {
            table: table.to_owned(),
            key: [("id".to_owned(), Cell::Int(id))].into(),
            cells: [(column.to_owned(), Cell::Text("enc:1:AAAA".to_owned()))].into(),
        };
        Ok(raw::change(self.desk.store(), &[change])?)
    }

    fn load(&self, brought: &Brought) -> Made<Result<(i64, i64), ActionError>> {
        let c = self.editor()?;
        let store = self.desk.store();
        let saved = store.write(
            |_| Ok::<_, ActionError>(()),
            |w| load_back(&self.desk, w, &c, P, brought),
        );
        // the load moves the revision, and is then done with what was kept
        self.desk.forget(P);
        Ok(saved.map(|saved| (saved.value.added, saved.value.here)))
    }
}

/// What a case holds: each row by its table and number
type State = BTreeMap<(String, String), Value>;

fn words<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

fn unreadable<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
}

fn too_much<T>(done: Result<T, ActionError>) -> bool {
    let much = LogicError::TooMuch(Limit::Corrections);
    matches!(done, Err(ActionError::Logic(error)) if error == much)
}

// ------------------------------------------------------------ as recorded

#[test]
fn the_recorded_steps_are_done_the_same() -> Made<()> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"));
    let folder = folder.join("../../tests/fixtures/recorded/acts/fixes");
    let ran = replay(
        &recorded::area(),
        &folder,
        Edition::Server,
        "fixes-recorded",
    )?;
    assert!(ran.asked > 150, "{ran:?}");
    Ok(())
}

// ------------------------------------------------------------ held to Python

fn refusal(error: ActionError) -> Made<Value> {
    let (status, words) = match error {
        ActionError::Unreadable => (500, "unreadable".into()),
        ActionError::Said(Said { kind, words, .. }) => {
            let status = match kind {
                Kind::Wrong => 400,
                Kind::Gone => 404,
                Kind::Conflict => 409,
                other => return Err(format!("{other:?}").into()),
            };
            (status, words)
        }
        other => return Err(format!("{other:?}").into()),
    };
    Ok(Value::Array(vec![int(status), text(&words)]))
}

fn answer<T>(
    done: Result<Done<T>, ActionError>,
    of: impl FnOnce(T) -> Value,
) -> Made<Result<Value, ActionError>> {
    Ok(done.map(|done| of(done.value)))
}

fn step(w: &World, x: &Value) -> Made<Result<Value, ActionError>> {
    let (d, c) = (&w.desk, w.editor()?);
    let what = word(object(x)?, "do").ok_or("a step")?;
    Ok(match what {
        "edit" => {
            let body = object(field(x, "body"))?;
            answer(recorded::corrected(d, &c, P, body), Value::Object)?
        }
        "day" => {
            let body = object(field(x, "body"))?;
            let sent = recorded::result_day(body);
            answer(fixes::move_result(d, &c, P, &sent), |id| {
                let id = id.map_or(Value::Null, int);
                Value::Object([("id", id)].into())
            })?
        }
        "undo" => {
            let id = number(x, "id").ok_or("a number")?;
            answer(fixes::undo(d, &c, P, id), |n| {
                let n = int(i64::try_from(n).unwrap_or(i64::MAX));
                Value::Object([("ok", Value::Bool(true)), ("n", n)].into())
            })?
        }
        "list" => fixes::listing(d, &c, P).map(|mut listed| {
            assert_eq!(listed.unread, []);
            for one in &mut listed.edits {
                // the order of a date's is a set's in Python
                if let Value::Object(one) = one
                    && let Some(Value::Array(ids)) = one.get_mut("ids")
                {
                    ids.sort_by_key(|id| written(id).parse::<i64>().unwrap_or(0));
                }
            }
            Value::Object([("edits", Value::Array(listed.edits))].into())
        }),
        "similar" => {
            let event = number(x, "event").ok_or("an event")?;
            fixes::similar_entries(d, &c, P, event).map(Value::Object)
        }
        "arrive" => {
            w.insert(object(field(x, "rows"))?)?;
            write(d, |w| w.bump(P))?;
            Ok(Value::Null)
        }
        "load" => match Brought::read(field(x, "data")) {
            Err(error) => Err(error),
            Ok(brought) => w
                .load(&brought)?
                .map(|(added, here)| Value::Array(vec![int(added), int(here)])),
        },
        other => return Err(format!("{other}: no such step").into()),
    })
}

/// The words drawn for the corrections made at once, numbered as they are met, in the place of each
fn numbered(value: &mut Value, drawn: &mut Vec<String>) {
    match value {
        Value::Object(map) => {
            let keys: Vec<String> = map.keys().map(|key| key.as_str().to_owned()).collect();
            for key in keys {
                let Some(held) = map.get_mut(key.as_str()) else {
                    continue;
                };
                match held {
                    Value::Str(word) if key == "batch" && word.len() == 16 => {
                        let at = drawn.iter().position(|known| known == word);
                        let at = at.unwrap_or_else(|| {
                            drawn.push(word.clone());
                            drawn.len() - 1
                        });
                        *word = format!("batch {at}");
                    }
                    held => numbered(held, drawn),
                }
            }
        }
        Value::Array(all) => {
            for one in all {
                numbered(one, drawn);
            }
        }
        _ => {}
    }
}

/// How many steps of a case are answered and change what 0.4.2's do, and the first that isn't or doesn't
fn case(folder: &str, line: &str) -> Made<(usize, Option<String>)> {
    let line = json(line)?;
    let [given, said] = items(Some(&line)) else {
        return Err("a case".into());
    };
    let edition = match field(given, "phone") {
        Value::Bool(true) => Edition::Phone,
        _ => Edition::Server,
    };
    let mut w = world(folder, edition, object(field(given, "rows"))?)?;
    let (mut ours_drawn, mut theirs_drawn) = (Vec::new(), Vec::new());
    let mut before = w.state()?;
    let steps = items(Some(field(given, "steps")));
    for (n, (x, said)) in steps.iter().zip(items(Some(said))).enumerate() {
        w.at += 60;
        let answer = match step(&w, x)? {
            Ok(answer) => answer,
            Err(error) => refusal(error)?,
        };
        let now = w.state()?;
        let keys: BTreeSet<_> = before.keys().chain(now.keys()).collect();
        let changed = keys
            .into_iter()
            .filter(|key| before.get(*key) != now.get(*key));
        let changed = changed.map(|key| -> Made<Value> {
            let row = now.get(key).cloned().unwrap_or(Value::Null);
            Ok(Value::Array(vec![text(&key.0), json(&key.1)?, row]))
        });
        let mut changed = changed.collect::<Made<Vec<_>>>()?;
        // by the number, not by its letters
        changed.sort_by_key(|one| match items(Some(one)) {
            [table, Value::Int(Int::Small(id)), ..] => (written(table), *id, String::new()),
            [table, id, ..] => (written(table), 0, written(id)),
            _ => <_>::default(),
        });
        let mut ours = Value::Array(vec![answer, Value::Array(changed)]);
        let mut theirs = said.clone();
        numbered(&mut ours, &mut ours_drawn);
        numbered(&mut theirs, &mut theirs_drawn);
        if written(&ours) != written(&theirs) {
            let (x, ours, theirs) = (written(x), written(&ours), written(&theirs));
            let differs = format!("step {n} {x}\n  0.4.2 {theirs}\n  here  {ours}");
            return Ok((n, Some(differs)));
        }
        before = now;
    }
    Ok((steps.len(), None))
}

fn held_to(table: &str, at_least: usize) -> Made<()> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data")
        .join(table);
    let mut lines = String::new();
    flate2::read::GzDecoder::new(std::fs::File::open(path)?).read_to_string(&mut lines)?;
    let (mut steps, mut wrong) = (0, Vec::new());
    for (n, line) in lines.lines().enumerate() {
        let (right, differs) = case(table, line).map_err(|error| format!("case {n}: {error}"))?;
        steps += right;
        wrong.extend(differs.map(|differs| format!("case {n} {differs}")));
    }
    println!("{steps} steps agreed");
    let shown = wrong.get(..4).unwrap_or(&wrong).join("\n");
    assert!(wrong.is_empty(), "{} differ:\n{shown}", wrong.len());
    assert!(steps >= at_least, "{steps}");
    Ok(())
}

#[test]
fn what_is_made_as_0_4_2_makes_it() -> Made<()> {
    held_to("edits_made.tsv.gz", 700)
}

#[test]
fn what_is_merged_and_undone_as_0_4_2_does_it() -> Made<()> {
    held_to("edits_undone.tsv.gz", 700)
}

#[test]
fn what_day_a_result_is_on_as_0_4_2_has_it() -> Made<()> {
    held_to("edits_days.tsv.gz", 650)
}

#[test]
fn what_an_export_brings_as_0_4_2_loads_it() -> Made<()> {
    held_to("edits_back.tsv.gz", 900)
}

// ------------------------------------------------------------ each rule by itself

#[test]
fn what_looks_like_an_entry() -> Made<()> {
    let t = "2026-03-01T10:00:00";
    let of = |import, id, k, title| of_import(import, id, k, t, title, "null");
    let all = [
        of(1, 1, "visit", "Made visit"),
        of(2, 2, "visit", " MADE Visit"),
        of(1, 3, "contact", "Made visit"),
        of(1, 4, "visit", "Another"),
        of(3, 5, "visit", "Made visit"),
    ];
    let imports = imports(&[1, 2]) + "," + &imports(&[3]).replace("csv", "fhir");
    let rows = format!(
        r#"{{"imports": [{imports}], "events": [{}]}}"#,
        all.join(",")
    );
    let w = world("fixes-alike", Edition::Server, object(&json(&rows)?)?)?;
    let found = fixes::similar_entries(&w.desk, &w.editor()?, P, 1)?;
    assert_eq!(
        written(&Value::Object(found)),
        r#"{"event":{"k":"visit","title":"Made visit"},"source":"upload|csv","label":"Lab results spreadsheet (CSV)","items":[{"id":2,"t":"2026-03-01T10:00:00","title":" MADE Visit"}]}"#
    );
    Ok(())
}

#[test]
fn a_hidden_record_can_be_shown_again() -> Made<()> {
    let days = r#"{"type": "labday", "ids": [2]}"#;
    let rows = r#"{"type": "lab", "rows": [["ALT", "5", "", "", ""]]}"#;
    let w = of(
        "fixes-hidden",
        &[
            visit(1),
            event(2, "labitem", "2026-03-02T09:00:00", "Panel", rows),
            event(3, "lab", "2026-03-02T09:00:00", "1 lab result", days),
        ],
    )?;
    let (d, c) = (&w.desk, w.editor()?);
    let before = w.shown()?;
    assert_eq!(before.len(), 3);
    let first = fixes::hide(d, &c, P, 1)?.value;
    // a lab day takes the lab events on it with it
    let day = fixes::hide(d, &c, P, 3)?.value;
    assert_eq!(w.ids()?, []);
    assert_eq!(w.said()?, r#"{"action":"hide","title":"1 lab result"}"#);
    assert_eq!(fixes::undo(d, &c, P, day)?.value, 1);
    assert_eq!(w.ids()?, [2, 3]);
    assert_eq!(fixes::undo(d, &c, P, first)?.value, 1);
    assert_eq!(
        w.said()?,
        r#"{"action":"hide","title":"Made visit","undone":true}"#
    );
    assert_eq!(w.shown()?, before);
    // it is undone once
    let again = words(fixes::undo(d, &c, P, first))?;
    assert_eq!(again, (Kind::Gone, "No such edit.".to_owned()));
    Ok(())
}

#[test]
fn a_batch_is_undone_whole() -> Made<()> {
    for which in 0..4 {
        let w = of("fixes-batch", &(1..=5).map(visit).collect::<Vec<_>>())?;
        let (d, c) = (&w.desk, w.editor()?);
        let before = w.shown()?;
        let own = fixes::hide(d, &c, P, 5)?.value;
        let others = Alike {
            also: &[2, 3],
            rule: true,
        };
        let made = fixes::kind(d, &c, P, 1, "contact", others)?.value;
        let ids = made.ids.ok_or("the corrections")?;
        let rule = made.rule.ok_or("the rule")?;
        assert_eq!((made.id, ids.len()), (*ids.first().ok_or("one")?, 3));
        // the rule moves the fourth, which looks like them too
        let kinds: Vec<String> = w.shown()?.into_iter().map(|one| one.1).collect();
        assert_eq!(kinds, ["contact"; 4]);
        let all = [ids, vec![rule]].concat();
        let one = *all.get(which).ok_or("one of them")?;
        assert_eq!(fixes::undo(d, &c, P, one)?.value, 4);
        let left: Vec<i64> = w.edits()?.into_iter().map(|one| one.0).collect();
        assert_eq!(left, [own]);
        fixes::undo(d, &c, P, own)?;
        assert_eq!(w.shown()?, before);
    }
    Ok(())
}

/// A medication with a schedule and a dose of it, by the medication's name
fn a_medication(test: &str) -> Made<World> {
    let med = |id, title| {
        event(
            id,
            "med",
            "2026-09-01T09:00:00",
            title,
            r#"{"type": "med"}"#,
        )
    };
    let row = |body: &str| {
        format!(
            r#"{{"id": 1, "profile_id": 1, "created": 1794000000, "created_name": "editor", "body": {body}}}"#
        )
    };
    let dose = row(
        r#"{"med": "fictionol", "t": "2026-11-15T08:00", "status": "taken", "name": "Fictionol"}"#,
    );
    let line = row(r#"{"med": "fictionol", "times": ["08:00"], "start": "2026-11-01"}"#);
    let more = format!(r#", "med_doses": [{dose}], "med_reminders": [{line}]"#);
    let all = [
        med(1, "Fictionol 10 mg tablet"),
        med(2, "Madeupine 5 mg capsule"),
        visit(3),
    ];
    with(test, &all, &more)
}

/// The medication each schedule and dose is kept by
fn kept_by(w: &World) -> Made<Vec<String>> {
    let held = held::held(&w.desk)?;
    let rows = ["med_reminders", "med_doses"].into_iter();
    let rows = rows.flat_map(|table| held.tables.get(table).into_iter().flatten());
    let med = |row: &Value| {
        word(object(field(row, "body"))?, "med")
            .map(str::to_owned)
            .ok_or("med".into())
    };
    rows.map(med).collect()
}

#[test]
fn a_rename_s_undo_takes_back_what_followed() -> Made<()> {
    let w = a_medication("fixes-followed")?;
    let (d, c) = (&w.desk, w.editor()?);
    let first = w.rename(1, "Renamedol 10 mg tablet")?;
    assert_eq!(kept_by(&w)?, ["renamedol"; 2]);
    // a rename of a rename is one: its undo takes back what both moved
    let second = w.rename(1, "Thirdol 10 mg tablet")?;
    assert!(second > first);
    assert_eq!(kept_by(&w)?, ["thirdol"; 2]);
    assert_eq!(fixes::undo(d, &c, P, second)?.value, 1);
    assert_eq!(kept_by(&w)?, ["fictionol"; 2]);
    assert!(w.edits()?.is_empty());

    // a medication's hide leaves them where they are, and so does a merge, as it is undone too
    let hidden = fixes::hide(d, &c, P, 1)?.value;
    assert_eq!(w.ids()?, [3, 2]);
    fixes::undo(d, &c, P, hidden)?;
    let merged = fixes::merge(d, &c, P, 1, Some(2))?.value;
    assert_eq!(w.ids()?, [3, 1]);
    assert_eq!(fixes::undo(d, &c, P, merged)?.value, 1);
    assert_eq!(w.ids()?, [3, 1, 2]);
    assert_eq!(kept_by(&w)?, ["fictionol"; 2]);
    Ok(())
}

/// Two lab events of one draw, in two imports' charts: 8 and 9 in the morning, as their reports have it
fn a_lab_day(test: &str) -> Made<World> {
    let rows = |names: &[&str]| {
        let rows = names
            .iter()
            .map(|name| format!(r#"["{name}", "5", "U/L", "", ""]"#));
        let rows = rows.collect::<Vec<_>>().join(",");
        format!(r#"{{"type": "lab", "rows": [{rows}]}}"#)
    };
    let (one, two) = ("2026-03-02T08:00:00", "2026-03-02T09:00:00");
    let of = |id: i64, name: &str| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "body": {{"name": "{name}", "unit": "U/L"}}}}"#
        )
    };
    let result = |id: i64, series: i64, t: &str| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "series_id": {series},
                "body": ["{t}", 5.0, null, null, "", "5", ""]}}"#
        )
    };
    let more = format!(
        r#", "series": [{}, {}], "results": [{}, {}, {}]"#,
        of(1, "ALT"),
        of(2, "AST"),
        result(1, 1, one),
        result(2, 2, two),
        result(3, 1, "2026-02-01T08:00:00"),
    );
    let all = [
        event(1, "labitem", one, "Liver", &rows(&["ALT"])),
        event(2, "labitem", two, "Liver", &rows(&["AST"])),
        event(
            3,
            "lab",
            one,
            "2 lab results",
            r#"{"type": "labday", "ids": [1, 2]}"#,
        ),
    ];
    with(test, &all, &more)
}

#[test]
fn a_moved_lab_day_moves_all_of_it() -> Made<()> {
    let w = a_lab_day("fixes-lab-day")?;
    let (d, c) = (&w.desk, w.editor()?);
    let (shown, times) = (w.shown()?, w.times()?);
    let id = fixes::date(d, &c, P, 3, "2026-03-05")?.value;
    let days = |w: &World| -> Made<Vec<String>> {
        let all = w.shown()?.into_iter();
        Ok(all.map(|one| one.2.chars().take(10).collect()).collect())
    };
    assert_eq!(days(&w)?, ["2026-03-05"; 3]);
    let moved = w.times()?;
    let on = |day: &str, times: &[String]| times.iter().filter(|t| t.starts_with(day)).count();
    // what was on no other day than this one moves, and the result of February stays
    assert_eq!((on("2026-03-05", &moved), on("2026-02-01", &moved)), (2, 1));
    assert_eq!(fixes::undo(d, &c, P, id)?.value, 1);
    assert_eq!((w.shown()?, w.times()?), (shown, times));
    Ok(())
}

fn delete(w: &World, table: &str, id: i64) -> Made<()> {
    let gone = Change::Delete {
        table: table.to_owned(),
        key: [("id".to_owned(), Cell::Int(id))].into(),
    };
    Ok(raw::change(w.desk.store(), &[gone])?)
}

/// The numbers of the corrections there are, whether or not they can be read
fn numbers(w: &World) -> Made<Vec<i64>> {
    let id = |row: raw::Cells| row.into_iter().find(|(name, _)| name == "id");
    let mut out = Vec::new();
    for row in w.stored("edits")? {
        match id(row) {
            Some((_, Cell::Int(id))) => out.push(id),
            _ => return Err("a number".into()),
        }
    }
    Ok(out)
}

/// Corrections whose column holds what can't be read from now on
fn damage(w: &World, ids: &[i64], column: &str) -> Made<()> {
    for &id in ids {
        w.garble("edits", id, column)?;
    }
    write(&w.desk, |w| w.bump(P))?;
    Ok(())
}

#[test]
fn a_damaged_correction_stays_and_is_said() -> Made<()> {
    let mut w = of("fixes-damaged", &(1..=4).map(visit).collect::<Vec<_>>())?;
    let renamed = w.rename(1, "Renamed")?;
    w.at += 1;
    let (d, c) = (&w.desk, w.editor()?);
    let others = Alike {
        also: &[3],
        rule: false,
    };
    let batch = fixes::kind(d, &c, P, 2, "letter", others)?.value.id;
    let alone = fixes::hide(d, &c, P, 4)?.value;
    damage(&w, &[renamed], "value")?;
    let before = w.stored("edits")?;

    // it is listed, and named among those that can't be read
    let listed = fixes::listing(d, &c, P)?;
    assert_eq!((listed.edits.len(), listed.unread), (4, vec![renamed]));
    // it is not written over
    let none = Alike::default();
    assert!(unreadable(fixes::rename(d, &c, P, 1, "Again", none)));
    assert!(w.stored("edits")? == before);
    // what isn't the same kind of the same record is as ever, what was made at once with others too
    fixes::hide(d, &c, P, 1)?;
    fixes::undo(d, &c, P, alone)?;
    w.rename(2, "Another")?;
    assert_eq!(fixes::undo(d, &c, P, batch)?.value, 2);

    // an export's of the same record is as one of a record corrected already
    let edits = r#"{"corrections": {"edits": [
        {"action": "rename", "key": "made:1", "value": {"title": "Theirs"}},
        {"action": "rename", "key": "made:3", "value": {"title": "Theirs"}}]}}"#;
    let brought = Brought::read(&json(edits)?)?;
    assert_eq!(w.load(&brought)??, (1, 1));

    // and it goes by its own number
    let left = numbers(&w)?.len();
    assert_eq!(fixes::undo(d, &c, P, renamed)?.value, 1);
    assert_eq!(
        w.said()?,
        r#"{"action":"rename","title":null,"undone":true}"#
    );
    assert_eq!(numbers(&w)?.len(), left - 1);
    w.rename(1, "Again")?;
    Ok(())
}

/// Every kind of correction goes by its own number where its value can't be read, or is no object
#[test]
fn a_damaged_correction_is_undone_by_its_number() -> Made<()> {
    let edit = |id: i64, action: &str, value: &str| {
        let hash = |key: &str| records::keys::marks::edit_target(&pepper(), key);
        let other = match action {
            "merge" => format!(r#""{}", "other_key": "made:2""#, hash("made:2")),
            _ => r#"null, "other_key": null"#.to_owned(),
        };
        format!(
            r#"{{"id": {id}, "profile_id": 1, "target": "{}", "target_key": "made:1", "action": "{action}",
                "other": {other}, "value": {value}, "created_by": 2, "at": 1}}"#,
            hash("made:1")
        )
    };
    let actions = [
        "hide",
        "rename",
        "date",
        "not_stay",
        "merge",
        "kind",
        "kind_rule",
        "result_day",
    ];
    for value in ["{}", r#""x""#, "5", "[1]"] {
        let all = (1..).zip(actions).map(|(id, one)| edit(id, one, value));
        let all = all.collect::<Vec<_>>().join(",");
        let more = format!(r#", "edits": [{all}]"#);
        let w = with("fixes-damaged-each", &[visit(1), visit(2)], &more)?;
        if value == "{}" {
            damage(&w, &(1..=8).collect::<Vec<_>>(), "value")?;
        }
        let c = w.editor()?;
        let listed = fixes::listing(&w.desk, &c, P)?;
        assert_eq!(listed.unread, (1..=8).collect::<Vec<_>>());
        for id in 1..=8 {
            assert_eq!(fixes::undo(&w.desk, &c, P, id)?.value, 1, "{id} {value}");
        }
        assert_eq!(numbers(&w)?, []);
        assert_eq!(w.shown()?.len(), 2);
    }
    Ok(())
}

#[test]
fn a_damaged_one_of_a_batch_keeps_its_batch_alone() -> Made<()> {
    let mut w = of(
        "fixes-damaged-batch",
        &(1..=6).map(visit).collect::<Vec<_>>(),
    )?;
    let mut made = Vec::new();
    for (first, also) in [(1, [2, 3]), (4, [5, 6])] {
        w.at += 1;
        let (d, c) = (&w.desk, w.editor()?);
        let others = Alike {
            also: &also,
            rule: false,
        };
        let done = fixes::kind(d, &c, P, first, "letter", others)?.value;
        made.push(done.ids.ok_or("the corrections")?);
    }
    let [one, two] = &*made else {
        return Err("two batches".into());
    };
    let ([a, b, x], &[y, ..]) = (&**one, &**two) else {
        return Err("their corrections".into());
    };
    let (d, c) = (&w.desk, w.editor()?);
    damage(&w, &[*b], "value")?;
    // it may be one of those made then
    for id in [a, x] {
        assert!(unreadable(fixes::undo(d, &c, P, *id)));
    }
    assert_eq!(fixes::undo(d, &c, P, y)?.value, 3);
    assert_eq!(numbers(&w)?, *one);
    // it goes alone, and then the others as they were made
    assert_eq!(fixes::undo(d, &c, P, *b)?.value, 1);
    assert_eq!(fixes::undo(d, &c, P, *a)?.value, 2);
    assert_eq!(numbers(&w)?, []);

    // another person's of the same second is none of them
    let others = Alike {
        also: &[2],
        rule: false,
    };
    let batch = fixes::kind(d, &c, P, 1, "letter", others)?.value.id;
    let theirs = fixes::hide(d, &c, P, 3)?.value;
    damage(&w, &[theirs], "value")?;
    assert!(unreadable(fixes::undo(d, &c, P, batch)));
    let by = Change::Update {
        table: "edits".to_owned(),
        key: [("id".to_owned(), Cell::Int(theirs))].into(),
        cells: [("created_by".to_owned(), Cell::Int(4))].into(),
    };
    raw::change(d.store(), &[by])?;
    assert_eq!(fixes::undo(d, &c, P, batch)?.value, 2);
    Ok(())
}

#[test]
fn a_result_goes_back_to_its_own_day_beside_a_damaged_date() -> Made<()> {
    let w = a_lab_day("fixes-damaged-date")?;
    let (d, c) = (&w.desk, w.editor()?);
    w.insert(object(&json(&format!(r#"{{"events": [{}]}}"#, visit(4)))?)?)?;
    let sent = |day, edit| ResultDay {
        day,
        edit,
        import: Some(1),
        test: Some("ALT"),
        t: Some("2026-03-02T08:00:00"),
        value: Some("5"),
        ..ResultDay::default()
    };
    let times = || -> Made<Vec<String>> {
        let mut times = w.times()?;
        times.sort_unstable();
        Ok(times)
    };
    let before = times()?;
    let moved = fixes::move_result(d, &c, P, &sent("2026-03-04", None))?.value;
    assert!(times()? != before);
    let dated = fixes::date(d, &c, P, 4, "2026-03-05")?.value;
    damage(&w, &[dated], "value")?;
    // it may be of a lab draw, so the result's own day is kept as a correction too
    let back = fixes::move_result(d, &c, P, &sent("2026-03-02", moved))?;
    let back = back.value.ok_or("a correction")?;
    assert_eq!(times()?, before);
    fixes::undo(d, &c, P, dated)?;
    let kept = w.edits()?;
    let days = kept.iter().map(|one| number(&one.2, "days"));
    assert_eq!(days.collect::<Vec<_>>(), [Some(0)]);
    fixes::undo(d, &c, P, back)?;
    assert_eq!(times()?, before);
    Ok(())
}

/// Each kind of correction whose value can't be read, of a visit, of a medication and of a record that isn't there,
/// and whether a medication is renamed beside it, and a rename before it undone
#[test]
fn a_medication_is_renamed_beside_what_isn_t_one_s() -> Made<()> {
    let hash = |key: &str| records::keys::marks::edit_target(&pepper(), key);
    let edit = |action: &str, key: &str, other: Option<&str>| {
        let other = match other {
            Some(key) => format!(r#""{}", "other_key": "{key}""#, hash(key)),
            None => r#"null, "other_key": null"#.to_owned(),
        };
        format!(
            r#"{{"edits": [{{"id": 90, "profile_id": 1, "target": "{}", "target_key": "{key}", "action": "{action}",
                "other": {other}, "value": 5, "created_by": 2, "at": 1}}]}}"#,
            hash(key)
        )
    };
    let (visit, med, gone) = ("made:3", "made:2", "made:99");
    let cases = [
        ("rename", visit, None, true),
        ("date", visit, None, true),
        ("hide", visit, None, true),
        ("merge", visit, Some("made:4"), true),
        ("kind", gone, None, true),
        ("kind_rule", gone, None, true),
        ("not_stay", gone, None, true),
        ("result_day", gone, None, true),
        ("rename", med, None, false),
        ("date", med, None, false),
        ("hide", med, None, false),
        ("merge", med, Some(visit), false),
        ("merge", visit, Some(med), false),
        ("rename", gone, None, false),
        ("hide", gone, None, false),
        ("merge", visit, Some(gone), false),
        ("merge", gone, Some(visit), false),
        ("merge", visit, None, false),
    ];
    for (action, key, other, apart) in cases {
        let what = format!("{action} {key} {other:?}");
        let w = a_medication("fixes-damaged-meds")?;
        let another = event(4, "visit", "2026-03-04T10:00:00", "Another", "null");
        w.insert(object(&json(&format!(r#"{{"events": [{another}]}}"#))?)?)?;
        let (d, c) = (&w.desk, w.editor()?);
        let before = w.rename(1, "Renamedol 10 mg tablet")?;
        w.insert(object(&json(&edit(action, key, other))?)?)?;
        write(d, |w| w.bump(P))?;
        let none = Alike::default();
        if apart {
            let again = fixes::rename(d, &c, P, 1, "Thirdol 10 mg tablet", none);
            let again = again.map_err(|e| format!("{what}: {e:?}"))?.value.id;
            assert_eq!(kept_by(&w)?, ["thirdol"; 2], "{what}");
            fixes::undo(d, &c, P, again).map_err(|e| format!("{what}: {e:?}"))?;
            assert_eq!(kept_by(&w)?, ["fictionol"; 2], "{what}");
            assert_eq!(fixes::undo(d, &c, P, 90)?.value, 1, "{what}");
            continue;
        }
        let saved = w.stored("edits")?;
        assert!(
            unreadable(fixes::rename(d, &c, P, 1, "Thirdol", none)),
            "{what}"
        );
        assert!(unreadable(fixes::undo(d, &c, P, before)), "{what}");
        // a rename or a merge that may be a medication's stays, and what moves nothing goes
        let moves = ["rename", "merge"].contains(&action);
        let undone = fixes::undo(d, &c, P, 90);
        match moves {
            true => {
                assert!(unreadable(undone), "{what}");
                assert!(w.stored("edits")? == saved, "{what}");
            }
            false => {
                assert_eq!(undone?.value, 1, "{what}");
                fixes::undo(d, &c, P, before)?;
                assert_eq!(kept_by(&w)?, ["fictionol"; 2], "{what}");
            }
        }
    }
    Ok(())
}

/// A record that can't be read may be the medication a correction is of
#[test]
fn a_damaged_rename_stays_beside_a_record_that_can_t_be_read() -> Made<()> {
    let w = of("fixes-damaged-both", &[visit(1), visit(2)])?;
    let (d, c) = (&w.desk, w.editor()?);
    let (renamed, hidden) = (w.rename(1, "x")?, fixes::hide(d, &c, P, 1)?.value);
    damage(&w, &[renamed, hidden], "value")?;
    w.garble("events", 2, "body")?;
    assert!(unreadable(fixes::undo(d, &c, P, renamed)));
    fixes::undo(d, &c, P, hidden)?;
    assert_eq!(numbers(&w)?, [renamed]);
    Ok(())
}

#[test]
fn corrections_whose_keys_can_t_be_read_are_listed_and_undone() -> Made<()> {
    for column in ["target_key", "other_key"] {
        let w = of(
            "fixes-damaged-keys",
            &(1..=4).map(visit).collect::<Vec<_>>(),
        )?;
        let (d, c) = (&w.desk, w.editor()?);
        let hidden = fixes::hide(d, &c, P, 1)?.value;
        let merged = fixes::merge(d, &c, P, 2, Some(3))?.value;
        damage(&w, &[merged], column)?;
        // one that is hidden isn't shown again for it
        assert!(unreadable(d.records(&c, P)));
        let listed = fixes::listing(d, &c, P)?;
        let was = |n: i64| {
            format!(
                r#"{{"k":"visit","t":"2026-03-01T10:00:00","title":"Made visit"}},"by":"editor","at":{n}"#
            )
        };
        // the other record's words are in its value, which is read still
        let said = format!(
            r#"[{{"id":{hidden},"action":"hide","found":false,"ids":[],"value":{{}},"was":{}}},{{"id":{merged},"action":"merge","found":false,"ids":[],"value":{{"other":{{"k":"visit","t":"2026-03-01T10:00:00","title":"Made visit"}}}},"was":{}}}]"#,
            was(AT),
            was(AT)
        );
        assert_eq!(written(&Value::Array(listed.edits)), said);
        assert_eq!(listed.unread, [merged]);
        // what its value says can't be read either
        damage(&w, &[merged], "value")?;
        let listed = fixes::listing(d, &c, P)?;
        let bare = format!(
            r#"{{"id":{merged},"action":"merge","found":false,"ids":[],"value":{{}},"was":null,"by":"editor","at":{AT}}}"#
        );
        assert_eq!(listed.edits.last().map(written), Some(bare));
        assert_eq!(listed.unread, [merged]);
        assert_eq!(fixes::undo(d, &c, P, merged)?.value, 1);
        assert_eq!(w.ids()?, [2, 3, 4]);
    }

    // a medication's rename takes back what it moved by the records, and so stays; a merge moves nothing
    let w = a_medication("fixes-damaged-keys-med")?;
    let (d, c) = (&w.desk, w.editor()?);
    let merged = fixes::merge(d, &c, P, 2, Some(3))?.value;
    let renamed = w.rename(1, "Renamedol")?;
    damage(&w, &[merged, renamed], "target_key")?;
    assert!(unreadable(fixes::undo(d, &c, P, renamed)));
    assert_eq!(fixes::undo(d, &c, P, merged)?.value, 1);
    assert_eq!(fixes::listing(d, &c, P)?.unread, [renamed]);
    Ok(())
}

/// More corrections than can be worked out, and each is listed and undone still
#[test]
fn past_the_work_there_can_be_the_corrections_are_listed() -> Made<()> {
    let one = |id: i64| visit(id).replace(&format!("made:{id}"), "made:0");
    let edit = |id: i64| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "target": "x", "target_key": "made:0", "action": "rename", "other": null,
                "other_key": null, "value": {{"title": "x", "was": {{"k": "visit"}}}}, "created_by": 2, "at": 1}}"#
        )
    };
    let edits = (1..=3700).map(edit).collect::<Vec<_>>().join(",");
    let more = format!(r#", "edits": [{edits}]"#);
    let w = with(
        "fixes-too-much",
        &(1..=1000).map(one).collect::<Vec<_>>(),
        &more,
    )?;
    let (d, c) = (&w.desk, w.editor()?);
    assert!(too_much(d.records(&c, P)));
    let listed = fixes::listing(d, &c, P)?;
    assert_eq!((listed.edits.len(), listed.unread), (3700, vec![]));
    let found = |one: &Value| *field(one, "found") == Value::Bool(true);
    assert!(!listed.edits.iter().any(found));
    assert_eq!(fixes::undo(d, &c, P, 3700)?.value, 1);
    Ok(())
}

/// An act whose corrections are more than can be worked out is refused, and none of them is made
#[test]
fn more_similar_entries_than_can_be_worked_out_are_refused() -> Made<()> {
    let n = 1500;
    let item = |id: i64| {
        let rows = (0..20).map(|row| format!(r#"["Test {id} {row}", "5", "", "", ""]"#));
        let rows = rows.collect::<Vec<_>>().join(",");
        let rows = format!(r#"{{"type": "lab", "rows": [{rows}]}}"#);
        event(id, "labitem", "2026-03-02T09:00:00", "Panel", &rows)
            .replace(&format!("made:{id}"), "day:1")
    };
    let w = of("fixes-refused-many", &(1..=n).map(item).collect::<Vec<_>>())?;
    let (d, c) = (&w.desk, w.editor()?);
    let before = w.state()?;
    let all: Vec<i64> = (2..=n).collect();
    let others = |also| Alike { also, rule: false };
    let refused = fixes::rename(d, &c, P, 1, "Anew", others(&all));
    assert!(too_much(refused));
    assert!(w.state()? == before);
    // as many as can be are made
    let few = all.get(..300).ok_or("300")?;
    let made = fixes::rename(d, &c, P, 1, "Anew", others(few))?.value;
    assert_eq!(made.ids.ok_or("the corrections")?.len(), 301);
    assert!(d.records(&c, P).is_ok());
    Ok(())
}

#[test]
fn a_damaged_day_of_a_result_is_not_written_over() -> Made<()> {
    let w = a_lab_day("fixes-damaged-day")?;
    let (d, c) = (&w.desk, w.editor()?);
    let sent = ResultDay {
        day: "2026-03-04",
        import: Some(1),
        test: Some("ALT"),
        t: Some("2026-03-02T08:00:00"),
        value: Some("5"),
        ..ResultDay::default()
    };
    let id = fixes::move_result(d, &c, P, &sent)?
        .value
        .ok_or("a number")?;
    w.garble("edits", id, "value")?;
    write(d, |w| w.bump(P))?;
    let before = w.stored("edits")?;
    assert!(unreadable(fixes::move_result(d, &c, P, &sent)));
    let by_it = ResultDay {
        day: "2026-03-05",
        edit: Some(id),
        ..ResultDay::default()
    };
    assert!(unreadable(fixes::move_result(d, &c, P, &by_it)));
    assert!(w.stored("edits")? == before);
    Ok(())
}

/// What an entry's details hold is asked of a lab day or a lab event alone
#[test]
fn details_that_can_t_be_read_stop_only_what_reads_them() -> Made<()> {
    let w = a_lab_day("fixes-damaged-details")?;
    let (d, c) = (&w.desk, w.editor()?);
    w.insert(object(&json(&format!(
        r#"{{"events": [{}]}}"#,
        event(
            4,
            "visit",
            "2026-03-01",
            "Made visit",
            r#"{"type": "visit"}"#
        )
    ))?)?)?;
    for id in [2, 4] {
        w.garble("events", id, "detail")?;
    }
    fixes::hide(d, &c, P, 4)?;
    fixes::hide(d, &c, P, 1)?;
    // what these two held can't be said, by which each would be found again
    assert!(unreadable(fixes::hide(d, &c, P, 2)));
    assert!(unreadable(fixes::hide(d, &c, P, 3)));
    assert_eq!(w.stored("edits")?.len(), 2);
    Ok(())
}

#[test]
fn of_two_records_with_one_key_the_right_one() -> Made<()> {
    // one day's lab event of two imports: each answers to the day's key, and is told by what it holds
    let item = |import: i64, id: i64, name: &str| {
        of_import(
            import,
            id,
            "labitem",
            "2026-03-02T09:00:00",
            "Panel",
            &format!(r#"{{"type": "lab", "rows": [["{name}", "5", "", "", ""]]}}"#),
        )
        .replace(&format!("made:{id}"), "day:2026-03-02")
    };
    let w = of("fixes-one-key", &[item(1, 1, "ALT"), item(2, 2, "Glucose")])?;
    let (d, c) = (&w.desk, w.editor()?);
    let titles =
        |w: &World| -> Made<Vec<String>> { Ok(w.shown()?.into_iter().map(|one| one.3).collect()) };
    w.rename(2, "Sugar")?;
    assert_eq!(titles(&w)?, ["Panel", "Sugar"]);
    // the other's own stands beside it, and a second of one takes its own place alone
    let liver = w.rename(1, "Liver")?;
    w.rename(2, "Sugar again")?;
    assert_eq!(titles(&w)?, ["Liver", "Sugar again"]);
    let made = w.edits()?;
    let held = made.iter().map(|one| written(field(&one.2, "holds")));
    assert_eq!(
        held.collect::<Vec<_>>(),
        [r#"["test:alt"]"#, r#"["test:glucose"]"#]
    );
    fixes::undo(d, &c, P, liver)?;
    assert_eq!(titles(&w)?, ["Panel", "Sugar again"]);
    let hidden = fixes::hide(d, &c, P, 1)?.value;
    assert_eq!(w.ids()?, [2]);
    fixes::undo(d, &c, P, hidden)?;
    assert_eq!(w.ids()?, [1, 2]);
    Ok(())
}

/// Many entries that look alike, each by its own key
fn alike(test: &str, n: i64) -> Made<World> {
    of(test, &(1..=n).map(visit).collect::<Vec<_>>())
}

#[test]
fn as_many_similar_entries_as_0_4_2_changes_and_one_more() -> Made<()> {
    let w = alike("fixes-many", 2002)?;
    let (d, c) = (&w.desk, w.editor()?);
    let similar = fixes::similar_entries(d, &c, P, 1)?;
    assert_eq!(items(similar.get("items")).len(), 2001);
    let all: Vec<i64> = (2..=2002).collect();
    let others = |also| Alike { also, rule: false };
    let refused = words(fixes::rename(d, &c, P, 1, "Yearly", others(&all)))?;
    let most = "At most 2000 similar entries can be changed at once.";
    assert_eq!(refused, (Kind::Wrong, most.to_owned()));
    assert!(w.edits()?.is_empty());
    // the open one and one said twice aren't counted
    let mut also = all.get(..2000).ok_or("2,000")?.to_vec();
    also.extend([1, 2]);
    let made = fixes::rename(d, &c, P, 1, "Yearly", others(&also))?.value;
    assert_eq!(made.ids.ok_or("the corrections")?.len(), 2001);
    let titles = w.shown()?.into_iter().filter(|one| one.3 == "Yearly");
    assert_eq!(titles.count(), 2001);
    assert_eq!(
        w.said()?,
        r#"{"action":"rename","title":"Made visit","to":"Yearly","similar":2000}"#
    );
    assert_eq!(fixes::undo(d, &c, P, made.id)?.value, 2001);
    assert!(w.edits()?.is_empty());
    Ok(())
}

#[test]
fn a_rule_is_applied_by_a_later_import() -> Made<()> {
    let w = of("fixes-rule", &[visit(1), visit(2)])?;
    let (d, c) = (&w.desk, w.editor()?);
    let others = Alike {
        also: &[2],
        rule: true,
    };
    let made = fixes::kind(d, &c, P, 1, "message", others)?.value;
    let source = made.rule.ok_or("the rule")?;
    let arrive = |import: i64, id: i64, format: &str, title: &str| -> Made<()> {
        let one = of_import(import, id, "visit", "2026-04-01T10:00:00", title, "null");
        let import = imports(&[import]).replace("csv", format);
        let rows = format!(r#"{{"imports": [{import}], "events": [{one}]}}"#);
        w.insert(object(&json(&rows)?)?)?;
        write(d, |w| w.bump(P))?;
        Ok(())
    };
    arrive(3, 3, "csv", " MADE visit")?;
    arrive(4, 4, "fhir", "Made visit")?;
    arrive(5, 5, "csv", "Another visit")?;
    let kind = |w: &World| -> Made<Vec<(i64, String)>> {
        let mut all: Vec<_> = w.shown()?.into_iter().map(|one| (one.0, one.1)).collect();
        all.sort_unstable();
        Ok(all)
    };
    let (moved, left) = ("message".to_owned(), "visit".to_owned());
    let all = [
        (1, &moved),
        (2, &moved),
        (3, &moved),
        (4, &left),
        (5, &left),
    ];
    assert_eq!(kind(&w)?, all.map(|(id, kind)| (id, kind.clone())));
    // one moved by itself stays where it was put
    fixes::kind(d, &c, P, 3, "letter", Alike::default())?;
    assert_eq!(kind(&w)?.get(2), Some(&(3, "letter".to_owned())));
    assert_eq!(fixes::undo(d, &c, P, source)?.value, 3);
    assert_eq!(kind(&w)?.first(), Some(&(1, left)));
    Ok(())
}

/// How many steps SQLite takes isn't seen here, so the time is: of four times as many corrections it is to take about
/// four times as long, where one look at all the others for each would take sixteen
#[test]
fn two_thousand_corrections_don_t_take_time_by_their_square() -> Made<()> {
    let timed = |n: i64, one_key: bool| -> Made<f64> {
        let item = |id: i64| {
            let rows = format!(r#"{{"type": "lab", "rows": [["Test {id}", "5", "", "", ""]]}}"#);
            let one = event(id, "labitem", "2026-03-02T09:00:00", "Panel", &rows);
            match one_key {
                true => one.replace(&format!("made:{id}"), "day:1"),
                false => one,
            }
        };
        let w = of("fixes-square", &(1..=n).map(item).collect::<Vec<_>>())?;
        let (d, c) = (&w.desk, w.editor()?);
        let also: Vec<i64> = (2..=n).collect();
        let others = Alike {
            also: &also,
            rule: false,
        };
        // what is put together before is not of the corrections
        d.records(&c, P)?;
        let start = std::time::Instant::now();
        let made = fixes::rename(d, &c, P, 1, "Anew", others)?.value;
        // a second time each takes the place of the first
        d.records(&c, P)?;
        fixes::rename(d, &c, P, 1, "Anew again", others)?;
        let time = start.elapsed().as_secs_f64();
        assert_eq!(
            made.ids.ok_or("the corrections")?.len(),
            usize::try_from(n)?
        );
        let left = w.edits()?;
        assert_eq!(left.len(), usize::try_from(n)?);
        let first = left.first().ok_or("one")?.0;
        assert_eq!(fixes::undo(d, &c, P, first)?.value, usize::try_from(n)?);
        Ok(time)
    };
    // (of records that share a key, putting them together looks at every one for each, which is another matter)
    for (one_key, few) in [(false, 500), (true, 250)] {
        let mut said = Vec::new();
        // a machine with other work to do may be slow once
        while said.len() < 3 && !said.iter().any(|(few, many)| *many < few * 8.0) {
            said.push((timed(few, one_key)?, timed(few * 4, one_key)?));
        }
        let linear = said.iter().any(|(few, many)| *many < few * 8.0);
        assert!(linear, "{said:?} {one_key}");
    }
    Ok(())
}

#[test]
fn who_may() -> Made<()> {
    let w = a_lab_day("fixes-who")?;
    let d = &w.desk;
    let before = w.state()?;
    let needs = [
        (VIEWER, Denied::NeedsRole(Role::Editor)),
        (STRANGER, Denied::NoProfile),
    ];
    for (user, why) in needs {
        let c = w.call(user)?;
        let none = Alike::default();
        let sent = ResultDay::default();
        // whatever else is wrong with what was sent
        let refused = [
            fixes::hide(d, &c, P, 99).err(),
            fixes::rename(d, &c, P, 99, "", none).err(),
            fixes::date(d, &c, P, 99, "").err(),
            fixes::not_stay(d, &c, P, 99).err(),
            fixes::kind(d, &c, P, 99, "", none).err(),
            fixes::merge(d, &c, P, 99, None).err(),
            fixes::move_result(d, &c, P, &sent).err(),
            fixes::undo(d, &c, P, 99).err(),
            fixes::listing(d, &c, P).err(),
            fixes::similar_entries(d, &c, P, 99).err(),
        ];
        for error in refused {
            assert!(
                matches!(error, Some(ActionError::Denied(denied)) if denied == why),
                "{error:?}"
            );
        }
    }
    assert!(w.state()? == before);
    Ok(())
}

type Act = fn(&Desk, &Call<'_>) -> Result<(), ActionError>;

/// Every change, as it is asked where it can be made
const ACTS: [(&str, Act); 9] = [
    ("hide", |d, c| fixes::hide(d, c, P, 1).map(drop)),
    ("rename", |d, c| {
        fixes::rename(d, c, P, 1, "Anew", Alike::default()).map(drop)
    }),
    ("rename a medication", |d, c| {
        fixes::rename(d, c, P, 4, "Renamedol", Alike::default()).map(drop)
    }),
    ("kind", |d, c| {
        let others = Alike {
            also: &[2],
            rule: true,
        };
        fixes::kind(d, c, P, 1, "letter", others).map(drop)
    }),
    ("date", |d, c| {
        fixes::date(d, c, P, 1, "2026-03-05").map(drop)
    }),
    ("not a stay", |d, c| fixes::not_stay(d, c, P, 3).map(drop)),
    ("merge", |d, c| fixes::merge(d, c, P, 1, Some(2)).map(drop)),
    ("a result's day", |d, c| {
        let sent = ResultDay {
            day: "2026-03-08",
            edit: Some(1),
            ..ResultDay::default()
        };
        fixes::move_result(d, c, P, &sent).map(drop)
    }),
    ("undo", |d, c| fixes::undo(d, c, P, 1).map(drop)),
];

/// Where each of [`ACTS`] can be done
fn all_can_be(test: &str) -> Made<World> {
    let day = r#", "edits": [{"id": 1, "profile_id": 1, "target": "x", "target_key": "x", "action": "result_day",
        "other": null, "other_key": null, "created_by": 2, "at": 1,
        "value": {"day": "2026-03-06", "days": 1, "was": {"t": "2026-03-05", "name": "ALT"}}}]"#;
    let all = [
        visit(1),
        visit(2),
        event(3, "stay", "2026-03-02", "Made stay", "null"),
        event(4, "med", "2026-09-01", "Fictionol", "null"),
    ];
    with(test, &all, day)
}

/// A role taken away between two looks at it: what is changed is what the writing transaction lets be
#[test]
fn a_role_is_asked_where_it_is_written() -> Made<()> {
    for (name, act) in ACTS {
        let asked = std::cell::Cell::new(0);
        let w = all_can_be("fixes-role")?;
        let still = |_: &Read<'_>| {
            asked.set(asked.get() + 1);
            Ok(())
        };
        let c = Call {
            still: &still,
            ..w.editor()?
        };
        act(&w.desk, &c).map_err(|e| format!("{name}: {e:?}"))?;
        let times = asked.get();
        assert!(times > 1, "{name}");
        // the last look is the one under the lock: after each before it the editor is a viewer
        for after in 1..times {
            let w = all_can_be("fixes-role")?;
            let before = w.state()?;
            asked.set(0);
            let still = |r: &Read<'_>| {
                asked.set(asked.get() + 1);
                if asked.get() == after {
                    // this look has the role as it was
                    role_of(r, EDITOR, P)?;
                    let role = memberships::Change::Role(Role::Viewer);
                    let store = w.desk.store();
                    store.write(
                        |_| Ok::<_, ActionError>(()),
                        |w| Ok(memberships::update(w, P, EDITOR.0, &[role])?),
                    )?;
                }
                Ok(())
            };
            let c = Call {
                still: &still,
                ..w.editor()?
            };
            let refused = act(&w.desk, &c);
            let needs = Denied::NeedsRole(Role::Editor);
            assert!(
                matches!(refused, Err(ActionError::Denied(denied)) if denied == needs),
                "{name} {after}: {refused:?}"
            );
            assert!(w.state()? == before, "{name} {after}");
        }
    }
    Ok(())
}

/// A lab date keeps the zone it was typed in: the person's, and the install's where that can't be read
#[test]
fn a_lab_date_keeps_the_zone_in_force() -> Made<()> {
    let row = |id: i64, user: &str, zone: &str| {
        format!(
            r#"{{"id": {id}, "key": "dates.timeZone", "profile_id": null, "user_id": {user}, "value": {zone},
                "sealed": null, "changed": 1, "changed_by": null}}"#
        )
    };
    let (ours, theirs) = (r#""America/New_York""#, r#""Pacific/Auckland""#);
    let install = row(1, "null", ours);
    let cases = [
        (vec![install.clone(), row(2, "2", theirs)], false, theirs),
        (vec![install.clone(), row(2, "2", theirs)], true, ours),
        (
            // no zone's name is kept as it is saved
            vec![install.clone(), row(2, "2", r#""No/Such""#)],
            false,
            r#""No/Such""#,
        ),
        // one that is empty is the server's, whatever the install's is
        (vec![install.clone(), row(2, "2", r#""""#)], false, "null"),
        (vec![install], false, ours),
        (vec![row(2, "2", theirs)], true, "null"),
    ];
    for (n, (rows, damaged, kept)) in cases.into_iter().enumerate() {
        let w = a_lab_day("fixes-zone")?;
        let rows = format!(r#"{{"settings": [{}]}}"#, rows.join(","));
        w.insert(object(&json(&rows)?)?)?;
        if damaged {
            w.garble("settings", 2, "value")?;
        }
        fixes::date(&w.desk, &w.editor()?, P, 1, "2026-03-05")?;
        if damaged {
            // what can't be read isn't looked at beside the correction
            delete(&w, "settings", 2)?;
        }
        let edits = w.edits()?;
        let zone = field(&edits.first().ok_or("the correction")?.2, "tz");
        assert_eq!(written(zone), kept, "{n}");
    }
    Ok(())
}

/// A file as the app keeps a document's, and its row, whose hash isn't worked out yet
fn document(w: &World, id: &str, bytes: &[u8]) -> Made<()> {
    let name = format!("{id:0>32}");
    let path = w
        .desk
        .store()
        .folder()
        .profile(1)
        .join("uploads/1")
        .join(name);
    store::files::make_folders(path.parent().ok_or("a folder")?)?;
    store::files::write_sealed(&path, w.desk.store().keys(), bytes)?;
    let row = Object::from([
        ("id", text(id)),
        ("profile_id", int(1)),
        ("path", text(path.to_str().ok_or("a path")?)),
        ("ext", text("pdf")),
        ("import_id", Value::Null),
        ("sha", Value::Null),
        ("rules_run", int(0)),
    ]);
    w.insert(&Object::from([(
        "documents",
        Value::Array(vec![Value::Object(row)]),
    )]))
}

#[test]
fn two_copies_of_one_file_are_merged_and_their_hash_kept() -> Made<()> {
    let holds = |id: i64, document: &str| {
        let detail = format!(r#"{{"type": "file", "url": "/documents/{document}"}}"#);
        event(id, "letter", "2026-03-01", "Made letter", &detail)
    };
    let w = of(
        "fixes-copies",
        &[holds(1, "a"), holds(2, "b"), holds(3, "c"), holds(4, "d")],
    )?;
    let (d, c) = (&w.desk, w.editor()?);
    for (id, bytes) in [("a", b"made up"), ("b", b"made up"), ("c", b"another")] {
        document(&w, id, bytes)?;
    }
    let shas = |w: &World| -> Made<Vec<Value>> {
        let held = held::held(&w.desk)?;
        let rows = held.tables.get("documents").ok_or("the documents")?;
        Ok(rows.iter().map(|row| field(row, "sha").clone()).collect())
    };
    let why = "Each of these records holds a document, and a record can hold only one, so they weren't merged. \
               To keep them together, open the document and use Link a record.";
    for other in [3, 4] {
        let refused = words(fixes::merge(d, &c, P, 1, Some(other)))?;
        assert_eq!(refused, (Kind::Wrong, why.to_owned()));
    }
    // a refusal keeps nothing of what it worked out
    assert_eq!(shas(&w)?, [Value::Null, Value::Null, Value::Null]);
    fixes::merge(d, &c, P, 1, Some(2))?;
    assert_eq!(w.ids()?, [1, 3, 4]);
    // as 0.4.2 makes it of the bytes, with the pepper's key
    let sha = text("793afa87d76325b8d8aff7927429cd18");
    assert_eq!(shas(&w)?, [sha.clone(), sha, Value::Null]);
    Ok(())
}

/// A phone's medications are corrected with what is set on them, which is its own to do: nothing is done here
#[test]
fn a_phone_s_medication_is_left_to_it() -> Made<()> {
    let med = event(1, "med", "2026-09-01", "Fictionol", "null");
    let rows = format!(
        r#"{{"imports": [{}], "events": [{med}, {}, {}]}}"#,
        imports(&[1]),
        visit(2),
        visit(3)
    );
    let w = world("fixes-phone-med", Edition::Phone, object(&json(&rows)?)?)?;
    let (d, c) = (&w.desk, w.editor()?);
    let none = Alike::default();
    let of_med = [
        fixes::hide(d, &c, P, 1).err(),
        fixes::rename(d, &c, P, 1, "Renamedol", none).err(),
        fixes::date(d, &c, P, 1, "2026-09-02").err(),
    ];
    for error in of_med {
        assert!(
            matches!(&error, Some(ActionError::Said(said)) if said.kind == Kind::Busy),
            "{error:?}"
        );
    }
    let edit = |id: i64, action: &str, k: &str| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "target": "{id}", "target_key": "made:{id}", "action": "{action}",
                "other": null, "other_key": null, "value": {{"was": {{"k": "{k}"}}}}, "at": 1}}"#
        )
    };
    let together = |edit: String| edit.replace("\"was\"", "\"batch\": \"b\", \"was\"");
    let edits = [
        edit(1, "rename", "med"),
        edit(2, "hide", "rx"),
        edit(3, "kind", "visit"),
        // one that goes with a medication's, and one that doesn't say what its record was
        together(edit(4, "kind", "visit")),
        together(edit(5, "date", "med")),
        edit(6, "rename", "").replace("\"k\"", "\"t\""),
    ];
    let edits = format!(r#"{{"edits": [{}]}}"#, edits.join(","));
    w.insert(object(&json(&edits)?)?)?;
    for id in [1, 2, 4, 6] {
        assert_eq!(words(fixes::undo(d, &c, P, id))?.0, Kind::Busy, "{id}");
    }
    let own = fixes::hide(d, &c, P, 2)?.value;
    // one merged with another may be a medication's too: while either was one, or nothing says what it was
    let merge = |other: &str| {
        let merge = edit(9, "merge", "visit").replace("\"was\"", &format!("{other}\"was\""));
        w.insert(object(&json(&format!(r#"{{"edits": [{merge}]}}"#))?)?)
    };
    for other in ["", r#""other": {"k": "med"}, "#, r#""other": {"t": "x"}, "#] {
        merge(other)?;
        for refused in [
            fixes::hide(d, &c, P, 3).err(),
            fixes::rename(d, &c, P, 3, "x", none).err(),
            fixes::date(d, &c, P, 3, "2026-03-02").err(),
            fixes::undo(d, &c, P, own).err(),
            fixes::undo(d, &c, P, 9).err(),
        ] {
            assert!(
                matches!(&refused, Some(ActionError::Said(said)) if said.kind == Kind::Busy),
                "{other}: {refused:?}"
            );
        }
        delete(&w, "edits", 9)?;
    }
    assert_eq!(fixes::undo(d, &c, P, 3)?.value, 1);
    // one of two visits changes nothing of a medication
    merge(r#""other": {"k": "visit"}, "#)?;
    fixes::date(d, &c, P, 3, "2026-03-02")?;
    fixes::undo(d, &c, P, own)?;
    fixes::undo(d, &c, P, 9)?;
    // and one that can't be read may be a medication's
    merge(r#""other": {"k": "visit"}, "#)?;
    w.garble("edits", 9, "value")?;
    assert_eq!(words(fixes::hide(d, &c, P, 3))?.0, Kind::Busy);

    let renames = |k: &str| {
        let value = format!(r#"{{"title": "Anew"{k}}}"#);
        let edit = format!(r#"{{"action": "rename", "key": "made:x", "value": {value}}}"#);
        json(&format!(r#"{{"corrections": {{"edits": [{edit}]}}}}"#))
    };
    for k in ["", r#", "was": {"k": "med"}"#] {
        let refused = w.load(&Brought::read(&renames(k)?)?)?;
        assert_eq!(words(refused)?.0, Kind::Busy);
    }
    let visit = Brought::read(&renames(r#", "was": {"k": "visit"}"#)?)?;
    assert_eq!(visit.count(), 1);
    assert_eq!(w.load(&visit)??, (1, 0));
    Ok(())
}

/// What isn't a phone's route is none there
#[test]
fn what_a_phone_doesn_t_ask() -> Made<()> {
    let rows = format!(
        r#"{{"imports": [{}], "events": [{}]}}"#,
        imports(&[1]),
        visit(1)
    );
    let w = world("fixes-phone-none", Edition::Phone, object(&json(&rows)?)?)?;
    let (d, c) = (&w.desk, w.editor()?);
    let rule = Alike {
        also: &[],
        rule: true,
    };
    let sent = ResultDay {
        day: "2026-03-04",
        ..ResultDay::default()
    };
    let refused = [
        words(fixes::kind(d, &c, P, 1, "letter", Alike::default()))?,
        words(fixes::not_stay(d, &c, P, 1))?,
        words(fixes::merge(d, &c, P, 1, Some(1)))?,
        words(fixes::rename(d, &c, P, 1, "x", rule))?,
        words(fixes::move_result(d, &c, P, &sent))?,
        words(fixes::listing(d, &c, P).map(|_| ()))?,
        words(fixes::similar_entries(d, &c, P, 1))?,
    ];
    for one in refused {
        assert_eq!(one, (Kind::Gone, "Not found.".to_owned()));
    }
    Ok(())
}

#[test]
fn with_no_records_the_corrections_are_listed_still() -> Made<()> {
    let edit = r#"{"edits": [{"id": 1, "profile_id": 1, "target": "x", "target_key": "made:1", "action": "hide",
        "other": null, "other_key": null, "value": {"was": {"k": "visit"}}, "created_by": 2, "at": 5}]}"#;
    let w = world("fixes-no-records", Edition::Server, object(&json(edit)?)?)?;
    let listed = fixes::listing(&w.desk, &w.editor()?, P)?;
    let said = r#"[{"id":1,"action":"hide","found":false,"ids":[],"value":{},"was":{"k":"visit"},"by":"editor","at":5}]"#;
    assert_eq!(written(&Value::Array(listed.edits)), said);
    let none = words(fixes::similar_entries(&w.desk, &w.editor()?, P, 1))?;
    let words = "There's no such event in this profile's records.";
    assert_eq!(none, (Kind::Gone, words.to_owned()));
    Ok(())
}

/// What a correction takes and answers is printed without a title, a test or a value
#[test]
fn nothing_of_a_record_is_printed() {
    let marked = "zzmarker";
    let sent = ResultDay {
        day: marked,
        test: Some(marked),
        t: Some(marked),
        value: Some(marked),
        unit: Some(marked),
        ..ResultDay::default()
    };
    let printed = format!("{sent:?} {:?}", Alike::default());
    assert!(!printed.contains(marked) && printed.contains("ResultDay"));
}
