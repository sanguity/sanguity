//! Corrections of the records: on what 0.4.2 recorded, step by step against its own routes, and each rule by itself

mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;
use std::path::Path;

use actions::fixes;
use actions::{ActionError, By, Call, Desk, Done, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::raw::{self, Cell, Change};
use store::rows::{ProfileId, UserId};
use store::tx::Read;
use vault::password::Pepper;

use common::Made;
use common::acts::fixes as recorded;
use common::desk::{AT, parts};
use common::held;
use common::rows::write;
use common::table::{json, object, written};

const P: ProfileId = ProfileId(1);
const EDITOR: UserId = UserId(2);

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

/// Made-up accounts and a profile, and the rows of `tables`
fn world(test: &str, edition: Edition, tables: &Object) -> Made<World> {
    let mut parts = parts(test, edition)?;
    // the recorder's, which the tables' hashes are made with
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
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
            _ => "another",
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

    /// A table's rows as they are stored, whether or not they open
    fn stored(&self, table: &str) -> Made<Vec<raw::Cells>> {
        let all = raw::read(self.desk.store())?;
        let found = all.into_iter().find(|(name, _)| name == table);
        Ok(found.ok_or("the table")?.1)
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
        "list" => fixes::listing(d, &c, P).map(|mut listed| {
            assert_eq!(listed.unread, 0);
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
