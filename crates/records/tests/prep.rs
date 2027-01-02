//! Visit prep against what 0.4.2 answers, and what is said where something can't be read

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use assembly::{held, import, json, put_together, rev};
use common::canon::dumps;
use common::recorded::{self, World, case, cases, same};
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::LogicError;
use records::assemble::{Assembled, Mode};
use records::error::{Limit, Table};
use records::reports::prep::{
    self, Answer, GONE, GONE_JOURNAL, MATCH_MOST, MOVED, Prep, for_export, ref_line,
};
use records::reports::summary::{self, Assembly, Beside, NOT_ALL, Watched};
use records::snapshot::ctx::{Settings, Viewer};
use records::snapshot::records::Map;
use records::snapshot::rows::{
    EventBody, EventRow, FollowupRow, JournalRow, ResultBody, ResultRow, Rows, SeriesBody,
    SeriesRow, VisitPrepItemRow, VisitPrepRow,
};

const OWNER: i64 = 1;
const OTHER: i64 = 2;

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    match field(value, key) {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text<'a>(value: &'a Value, key: &str) -> &'a str {
    match field(value, key) {
        Value::Str(text) => text,
        _ => "",
    }
}

fn number(value: &Value, key: &str) -> i64 {
    match field(value, key) {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

fn object(pairs: impl IntoIterator<Item = (&'static str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in pairs {
        map.insert(key, value);
    }
    Value::Object(map)
}

fn said(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// Rows put together, with the world they are read in
struct Held {
    rows: Rows,
    world: World,
    assembled: Option<Assembled>,
}

impl Held {
    fn of(mut rows: Rows, world: World) -> Result<Held, String> {
        let assembled =
            put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
        Ok(Held {
            rows,
            world,
            assembled,
        })
    }

    /// Reads as the person `user`
    fn read<T>(&self, user: i64, then: impl FnOnce(&Prep<'_>) -> T) -> T {
        let profile = self.rows.profiles.first().map(|p| p.id);
        let settings = Settings::resolve(&self.rows, profile, Some(user), self.world.edition);
        let named = Zone::named(settings.text("dates.timeZone"));
        let zone = named.unwrap_or_else(|| self.world.zone.clone());
        let ctx = self.world.ctx();
        let records = match &self.assembled {
            Some(assembled) => Assembly::Records(assembled),
            None => Assembly::NoRecords,
        };
        then(&Prep {
            records,
            rows: &self.rows,
            viewer: Viewer {
                user,
                settings: &settings,
                zone: &zone,
            },
            ctx: &ctx,
            rev: &rev,
        })
    }

    fn view(&self, user: i64) -> Result<Answer<Value>, LogicError> {
        let answer = self.read(user, |prep| prep.view("owner", true))?;
        Ok(Answer {
            body: Value::Object(answer.body),
            left_out: answer.left_out,
        })
    }

    /// The items of the general prep, or of the prep with this id
    fn items(&self, user: i64, prep: Option<i64>) -> Result<Vec<Value>, LogicError> {
        let view = self.view(user)?.body;
        let of = match prep {
            None => field(&view, "general"),
            Some(id) => list(&view, "preps")
                .iter()
                .find(|p| number(p, "id") == id)
                .unwrap_or(&Value::Null),
        };
        Ok(list(of, "items").to_vec())
    }

    /// Every answer there is for a person, as one text
    fn everything(&self, user: i64) -> Result<String, String> {
        let told = |e: LogicError| e.to_string();
        let mut out = String::new();
        let mut put = |value: Value, left_out: u64| {
            out.push_str(&dumps(&value));
            out.push_str(&format!("left out {left_out}\n"));
        };
        let view = self.view(user).map_err(told)?;
        put(view.body.clone(), view.left_out);
        self.read(user, |prep| {
            let light = prep.view("editor", false).map_err(told)?;
            put(Value::Object(light.body), light.left_out);
            let ids = list(&view.body, "preps").iter().map(|p| number(p, "id"));
            for id in std::iter::once(None).chain(ids.map(Some)) {
                if let Some(got) = prep.candidates(id).map_err(told)? {
                    put(Value::Object(got.body), got.left_out);
                }
                if let Some(id) = id
                    && let Some(got) = prep.offers(id).map_err(told)?
                {
                    put(Value::Array(got.body), got.left_out);
                }
            }
            let appointments = list(&view.body, "preps")
                .iter()
                .map(|p| Some(text(field(p, "appt"), "ident")));
            for appointment in std::iter::once(None).chain(appointments) {
                let printed = prep.print_rows(appointment).map_err(told)?;
                put(printed.rows, printed.left_out);
            }
            let beside = Beside {
                cycle: None,
                prep: &|appointment| prep.print_rows(appointment),
            };
            let choices = summary::check(&json(r#"{"sections": ["prep"]}"#))
                .map_err(|refusal| refusal.0.to_owned())?;
            let built = summary::build(
                prep.records,
                prep.rows,
                &Watched::default(),
                &beside,
                &choices,
                &prep.viewer,
                prep.ctx,
            )
            .map_err(told)?;
            put(Value::Object(built.summary.0), built.left_out.values);
            put(
                Value::Int(Int::Small(
                    i64::try_from(prep::count_items(prep.rows, user)).unwrap_or(-1),
                )),
                0,
            );
            Ok::<_, String>(())
        })?;
        let export = for_export(&self.rows, Some(user));
        put(Value::Array(export.body.0), export.left_out);
        put(Value::Array(export.body.1), export.left_out);
        Ok(out)
    }
}

#[test]
fn prep_as_recorded() -> Result<(), String> {
    let (mut compared, mut people) = (0, 0);
    for case in cases("prep").map_err(|e| e.to_string())? {
        let recorded = case.value("prep")?;
        if recorded == Value::Null {
            continue;
        }
        let Some((rows, world)) = held(&case)? else {
            println!("skipped, its rows are recorded as hashes: {}", case.id);
            continue;
        };
        let held = Held::of(rows, world)?;
        let owner = held.rows.users.first().map_or(0, |u| u.id);
        let editors = held
            .rows
            .memberships
            .iter()
            .filter(|m| &*m.role == "editor");
        let editor = editors.map(|m| m.user_id).min();
        let mut got = Vec::new();
        for (place, user) in std::iter::once(owner).chain(editor).enumerate() {
            let theirs = list(&recorded, "people").get(place).ok_or("a person")?;
            let role = text(theirs, "role").to_owned();
            let one = held.read(user, |prep| {
                let told = |e: LogicError| format!("{}: {e}", case.id);
                let view = prep.view(&role, true).map_err(told)?;
                assert_eq!(view.left_out, 0, "{}", case.id);
                let view = Value::Object(view.body);
                let today = prep.viewer.zone.local(&prep.ctx.now).ok_or("today")?;
                let ids: Vec<i64> = list(&view, "preps")
                    .iter()
                    .map(|p| number(p, "id"))
                    .collect();
                let mut candidates = Map::new();
                for id in std::iter::once(None).chain(ids.iter().copied().map(Some)) {
                    let answer = prep.candidates(id).map_err(told)?.ok_or("the prep")?;
                    assert_eq!(answer.left_out, 0, "{}", case.id);
                    let name = id.map_or_else(|| "general".to_owned(), |n| format!("prep {n}"));
                    candidates.insert(name, Value::Object(answer.body));
                }
                let mut offers = Map::new();
                for &id in &ids {
                    let answer = prep.offers(id).map_err(told)?.ok_or("the prep")?;
                    assert_eq!(answer.left_out, 0, "{}", case.id);
                    offers.insert(format!("prep {id}"), Value::Array(answer.body));
                }
                let mut print = Vec::new();
                for one in list(theirs, "print") {
                    let appointment = field(one, "appointment");
                    let named = match appointment {
                        Value::Str(ident) => Some(ident.as_str()),
                        _ => None,
                    };
                    let printed = prep.print_rows(named).map_err(told)?;
                    assert_eq!(printed.left_out, 0, "{}", case.id);
                    print.push(object([
                        ("appointment", appointment.clone()),
                        ("rows", printed.rows),
                    ]));
                }
                Ok::<_, String>(object([
                    ("role", said(&role)),
                    ("today", said(&today.date.isoformat())),
                    ("view", view),
                    ("candidates", Value::Object(candidates)),
                    ("offers", Value::Object(offers)),
                    ("print", Value::Array(print)),
                ]))
            })?;
            got.push(one);
            people += 1;
        }
        same("prep", &case, &object([("people", Value::Array(got))]))?;
        compared += 1;
    }
    assert!(compared >= 70 && people > compared, "{compared} {people}");
    Ok(())
}

/// The export's "prep" and its reader's own items, as the recorded exports hold them
#[test]
fn export_as_recorded() -> Result<(), String> {
    let (mut compared, mut filled) = (0, 0);
    for case in cases("export").map_err(|e| e.to_string())? {
        // a large case's export is held as hashes, which the copy with those cases whole keeps
        let recorded = recorded::parsed(&case.text("export")?)?;
        if recorded == Value::Null {
            continue;
        }
        if recorded::is_summarised(&recorded) {
            println!("skipped, its export is recorded as hashes: {}", case.id);
            continue;
        }
        let entries = list(field(&recorded, "zip"), "entries");
        let entry = |name: &str| {
            entries.iter().find_map(|e| match e {
                Value::Array(parts) => match parts.as_slice() {
                    [Value::Str(n), content, ..] if n == name => Some(match content {
                        Value::Str(text) => json(text),
                        other => other.clone(),
                    }),
                    _ => None,
                },
                _ => None,
            })
        };
        let Some(data) = entry("data.json") else {
            continue;
        };
        let Some((rows, _)) = held(&case)? else {
            println!("skipped, its rows are recorded as hashes: {}", case.id);
            continue;
        };
        let owner = rows.users.first().map(|u| u.id);
        let got = for_export(&rows, owner);
        assert_eq!(got.left_out, 0, "{}", case.id);
        let shared = match field(&data, "prep") {
            Value::Null => Value::Array(Vec::new()),
            held => held.clone(),
        };
        let own = entry("prep/only-me.json").unwrap_or_else(|| Value::Array(Vec::new()));
        filled += usize::from(!list(&data, "prep").is_empty() && own != Value::Array(Vec::new()));
        assert_eq!(
            dumps(&Value::Array(got.body.0)),
            dumps(&shared),
            "{}",
            case.id
        );
        assert_eq!(dumps(&Value::Array(got.body.1)), dumps(&own), "{}", case.id);
        compared += 1;
    }
    assert!(compared >= 50 && filled >= 1, "{compared} {filled}");
    Ok(())
}

fn table() -> Result<Vec<(String, Value, Value)>, String> {
    let path = recorded::repository().join("crates/records/tests/data/records_prep.tsv");
    let table = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let line = |line: &str| {
        let mut parts = line.split('\t');
        let (Some(name), Some(given), Some(out)) = (parts.next(), parts.next(), parts.next())
        else {
            return Err("a line of three".to_owned());
        };
        Ok((
            name.to_owned(),
            recorded::parsed(given)?,
            recorded::parsed(out)?,
        ))
    };
    table.lines().map(line).collect()
}

#[test]
fn prep_idents_match_python() -> Result<(), String> {
    let mut compared = 0;
    for (name, given, out) in table()? {
        if let ("ident", Value::Object(upcoming)) = (name.as_str(), &given) {
            assert_eq!(said(&prep::ident(upcoming)), out, "{}", dumps(&given));
            compared += 1;
        }
    }
    assert!(compared > 300, "{compared}");
    Ok(())
}

#[test]
fn reference_lines_match_python() -> Result<(), String> {
    let mut compared = 0;
    for (name, given, out) in table()? {
        if name == "ref" {
            let line = ref_line(&given, &|day| format!("<{day}>"));
            assert_eq!(said(&line), out, "{}", dumps(&given));
            compared += 1;
        }
    }
    assert!(compared > 300, "{compared}");
    Ok(())
}

// ---------------------------------------------------------------- rows made here

fn nothing() -> Result<(Rows, World), String> {
    let world = recorded::world(&case("server/made/person"))?;
    let mut rows = Rows::default();
    import(&mut rows, 1, json("{}"));
    Ok((rows, world))
}

fn upcoming(rows: &mut Rows, list: &str) {
    if let Some(first) = rows.imports.first_mut() {
        first.meta = json(&format!(r#"{{"upcoming": {list}}}"#));
    }
}

fn event(rows: &mut Rows, id: i64, body: &str, detail: &str) {
    rows.events.push(EventRow {
        id,
        profile_id: 1,
        import_id: 1,
        cost_seq: None,
        key_hash: None,
    });
    if let Some(bodies) = rows.bodies.as_mut() {
        bodies.events.push(EventBody {
            body: json(body),
            detail: Some(json(detail)),
            cost: None,
        });
    }
}

/// A test with its results, `(day, number, flag)`, and what it has in words, as JSON
fn series(rows: &mut Rows, id: i64, name: &str, results: &[(&str, i64, &str)], words: &str) {
    rows.series.push(SeriesRow {
        id,
        profile_id: 1,
        import_id: 1,
        key_hash: None,
    });
    let first = rows.results.len();
    for (n, _) in results.iter().enumerate() {
        rows.results.push(ResultRow {
            id: i64::try_from(first + n + 1).unwrap_or(0),
            profile_id: 1,
            import_id: 1,
            series_id: id,
        });
    }
    if let Some(bodies) = rows.bodies.as_mut() {
        bodies.series.push(SeriesBody {
            body: json(&format!(
                r#"{{"name": "{name}", "unit": "mg/L", "key": "made:{id}", "txt": {words}}}"#
            )),
        });
        for (day, value, flag) in results {
            bodies.results.push(ResultBody {
                body: json(&format!(
                    r#"["{day}", {value}, 1, 2, "{flag}", "{value}", ""]"#
                )),
            });
        }
    }
}

fn journal(rows: &mut Rows, id: i64, body: Value) {
    rows.journal.push(JournalRow {
        id,
        profile_id: 1,
        body,
        created_by: Some(OWNER),
        created_name: "robin".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    });
}

fn followup(rows: &mut Rows, id: i64, body: Value) {
    rows.followups.push(FollowupRow {
        id,
        profile_id: 1,
        body,
        created_by: Some(OWNER),
        created_name: "robin".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    });
}

fn visit_prep(rows: &mut Rows, id: i64, body: &str) {
    rows.visit_preps.push(VisitPrepRow {
        id,
        profile_id: 1,
        body: json(body),
        created_by: Some(OWNER),
        created_name: "robin".into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    });
}

/// An item last in its prep; `private` says whose alone it is
fn item(rows: &mut Rows, id: i64, prep: Option<i64>, private: Option<i64>, body: Value) {
    let by = private.unwrap_or(OWNER);
    rows.visit_prep_items.push(VisitPrepItemRow {
        id,
        prep_id: prep,
        profile_id: 1,
        private_to: private,
        position: id,
        body,
        created_by: Some(by),
        created_name: format!("person {by}").into(),
        created: 100,
        changed_by: None,
        changed_name: None,
        changed: None,
    });
}

fn question(words: &str) -> Value {
    object([("kind", said("question")), ("text", said(words))])
}

fn reference(kind: &str, to: &str) -> Value {
    json(&format!(r#"{{"kind": "{kind}", "ref": {to}}}"#))
}

const SOON: &str =
    r#"{"appt": {"ident": "upcoming|a", "t": "2026-12-01T09:00:00", "title": "Check-up"}}"#;
const BEFORE: &str = r#"{"appt": {"ident": "upcoming|b", "t": "2026-11-10T09:00:00", "title": "Eye visit", "where": "Made Clinic"}}"#;

/// Two preps, records and lists of the profile's, and items of the owner's and shared ones
fn shared() -> Result<(Rows, World), String> {
    let (mut rows, world) = nothing()?;
    upcoming(
        &mut rows,
        r#"[{"key": "a", "t": "2026-12-01T09:00:00", "title": "Check-up"}]"#,
    );
    event(
        &mut rows,
        1,
        r#"{"t": "2026-11-10T09:00:00", "k": "visit", "title": "Eye visit"}"#,
        "{}",
    );
    series(
        &mut rows,
        1,
        "Made test",
        &[("2026-11-12", 9, "H")],
        r#"[["2026-11-13", "Growth"]]"#,
    );
    journal(
        &mut rows,
        1,
        json(r#"{"kind": "note", "t": "2026-11-12T09:00", "title": "Headache"}"#),
    );
    followup(&mut rows, 1, json(r#"{"text": "Ask again"}"#));
    visit_prep(&mut rows, 1, SOON);
    visit_prep(&mut rows, 2, BEFORE);
    item(&mut rows, 1, Some(1), None, question("shared words"));
    item(&mut rows, 2, Some(1), Some(OWNER), question("owner words"));
    item(
        &mut rows,
        3,
        None,
        Some(OWNER),
        question("owner general words"),
    );
    Ok((rows, world))
}

/// Items of the other person's own, whole and not, in every place an item can be, counted as a load counts what it
/// can't read of them
fn add_others(rows: &mut Rows) {
    for column in ["body", "position", "created", "changed_name"] {
        rows.unread.add("visit_prep_items", column);
    }
    let result = r#"{"name": "Made test", "unit": "mg/L", "d": "2026-11-12"}"#;
    let bodies = [
        question("theirs alone"),
        reference("result", result),
        reference("journal", r#"{"id": 1}"#),
        reference("followup", r#"{"id": 1}"#),
        reference("result", r#""theirs alone""#),
        said("theirs alone\nand theirs alone again"),
        Value::Null,
        Value::Int(Int::Small(7)),
        question("theirs alone").clone(),
        object([("kind", said("theirs alone"))]),
    ];
    for (n, body) in (0..).zip(bodies) {
        for (k, prep) in (0..).zip([None, Some(1), Some(2), Some(9)]) {
            let id = 100 + n * 10 + k;
            item(rows, id, prep, Some(OTHER), body.clone());
            // between the reader's own in every order
            if let Some(last) = rows.visit_prep_items.last_mut() {
                last.position = n % 3;
            }
        }
    }
}

#[test]
fn another_s_only_me_item_is_in_no_answer() -> Result<(), String> {
    let (rows, world) = shared()?;
    let without = Held::of(rows, world)?.everything(OWNER)?;
    assert!(without.contains("owner words") && without.contains("shared words"));
    let (mut rows, world) = shared()?;
    add_others(&mut rows);
    let held = Held::of(rows, world)?;
    let with = held.everything(OWNER)?;
    assert!(!with.contains("theirs alone"));
    assert_eq!(with, without);
    // the other sees them, and none of the owner's
    let theirs = held.everything(OTHER)?;
    assert!(theirs.contains("theirs alone") && theirs.contains("shared words"));
    assert!(!theirs.contains("owner words") && !theirs.contains("owner general words"));
    let nobody = for_export(&held.rows, None);
    let nobody = dumps(&Value::Array(nobody.body.0)) + &dumps(&Value::Array(nobody.body.1));
    assert!(nobody.contains("shared words"));
    assert!(!nobody.contains("owner words") && !nobody.contains("theirs alone"));
    Ok(())
}

#[test]
fn the_default_visibility_is_the_reader_s_own() -> Result<(), String> {
    let (rows, world) = shared()?;
    let held = Held::of(rows, world)?;
    let only_me = |user, role: &str| {
        held.read(user, |prep| {
            let view = prep.view(role, false).map_err(|e| e.to_string())?;
            Ok::<_, String>(view.body.get("only_me").cloned())
        })
    };
    // the owner's newest item is their own
    assert_eq!(only_me(OWNER, "owner")?, Some(Value::Bool(true)));
    assert_eq!(only_me(OTHER, "editor")?, Some(Value::Bool(false)));
    assert_eq!(only_me(OTHER, "viewer")?, Some(Value::Bool(true)));
    Ok(())
}

#[test]
fn caps_are_python_s() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    for n in 1..=53 {
        let t = format!(r#"{{"kind": "note", "t": "2026-11-12T09:00", "title": "Entry {n}"}}"#);
        journal(&mut rows, n, json(&t));
        series(
            &mut rows,
            n,
            &format!("Test {n:02}"),
            &[("2026-11-12", 9, "H")],
            "[]",
        );
    }
    for n in 1..=7 {
        let t = format!(r#"{{"t": "2026-11-10T0{n}:00:00", "k": "visit", "title": "Visit {n}"}}"#);
        event(&mut rows, n, &t, "{}");
    }
    visit_prep(&mut rows, 1, BEFORE);
    let held = Held::of(rows, world)?;
    held.read(OWNER, |prep| {
        let told = |e: LogicError| e.to_string();
        let got = prep.candidates(None).map_err(told)?.ok_or("candidates")?;
        let got = Value::Object(got.body);
        // the entries and results are of after the visits
        assert_eq!(list(&got, "journal").len(), 50);
        assert_eq!(number(&got, "journal_more"), 3);
        assert_eq!(list(&got, "results").len(), 50);
        assert_eq!(number(&got, "results_more"), 3);
        let offers = prep.offers(1).map_err(told)?.ok_or("offers")?.body;
        assert_eq!((offers.len(), MATCH_MOST), (5, 5));
        assert_eq!(prep.offers(2).map_err(told)?, None);
        assert_eq!(prep.candidates(Some(2)).map_err(told)?, None);
        Ok::<_, String>(())
    })
}

fn printed(held: &Held, appointment: Option<&str>) -> Result<(Value, u64), String> {
    let printed = held.read(OWNER, |prep| prep.print_rows(appointment));
    let printed = printed.map_err(|e| e.to_string())?;
    Ok((printed.rows, printed.left_out))
}

/// What a reference in the general prep says, and how much couldn't be read
fn gone(body: Value, more: impl FnOnce(&mut Rows)) -> Result<(String, u64), String> {
    let (mut rows, world) = shared()?;
    item(&mut rows, 50, None, None, body);
    more(&mut rows);
    let held = Held::of(rows, world)?;
    let items = held.items(OWNER, None).map_err(|e| e.to_string())?;
    let last = items.last().ok_or("an item")?;
    assert_eq!(field(last, "target"), &Value::Null);
    let left_out = held.view(OWNER).map_err(|e| e.to_string())?.left_out;
    Ok((text(last, "gone").to_owned(), left_out))
}

#[test]
fn a_record_that_is_gone_is_said_to_be_only_where_all_could_be_read() -> Result<(), String> {
    let result = |name: &str, d: &str| {
        reference(
            "result",
            &format!(r#"{{"name": "{name}", "unit": "mg/L", "d": "{d}"}}"#),
        )
    };
    let kinds = [
        (reference("journal", r#"{"id": 9}"#), GONE_JOURNAL),
        (reference("followup", r#"{"id": 9}"#), GONE),
        (result("Other test", "2026-11-12"), GONE),
        (reference("journal", "null"), GONE_JOURNAL),
    ];
    for (body, expected) in kinds {
        assert_eq!(gone(body.clone(), |_| ())?, (expected.to_owned(), 0));
        let (said, left_out) = gone(body, |rows| rows.unread.add("imports", "meta"))?;
        assert_eq!(said, NOT_ALL);
        assert!(left_out > 0);
    }
    // a result that was there on a day it is no longer on
    let (mut rows, world) = shared()?;
    let moved = reference(
        "result",
        r#"{"name": "Made test", "unit": "mg/L", "d": "2026-11-01", "was": "2026-11-12"}"#,
    );
    item(&mut rows, 50, None, None, moved);
    // the day it was added with alone says so too
    let no_day = reference(
        "result",
        r#"{"name": "Made test", "unit": "mg/L", "was": "2026-11-12"}"#,
    );
    item(&mut rows, 51, None, None, no_day);
    let items = Held::of(rows, world)?
        .items(OWNER, None)
        .map_err(|e| e.to_string())?;
    let said: Vec<&str> = items
        .iter()
        .rev()
        .take(2)
        .map(|i| text(i, "gone"))
        .collect();
    assert_eq!(said, [MOVED, MOVED]);
    Ok(())
}

#[test]
fn a_referenced_entry_that_cant_be_read_is_not_taken_for_gone_or_blank() -> Result<(), String> {
    for (kind, body) in [
        ("journal", Value::Null),
        ("journal", said("x")),
        ("followup", Value::Null),
    ] {
        let (said, left_out) = gone(reference(kind, r#"{"id": 7}"#), |rows| match kind {
            "journal" => journal(rows, 7, body.clone()),
            _ => followup(rows, 7, body.clone()),
        })?;
        assert_eq!(said, NOT_ALL, "{kind}");
        assert!(left_out > 0);
    }
    Ok(())
}

/// What is left out of each answer of the owner's
fn left_out(change: impl FnOnce(&mut Rows)) -> Result<Vec<u64>, String> {
    let (mut rows, world) = shared()?;
    change(&mut rows);
    let held = Held::of(rows, world)?;
    held.read(OWNER, |prep| {
        let told = |e: LogicError| e.to_string();
        Ok(vec![
            prep.view("owner", true).map_err(told)?.left_out,
            prep.view("owner", false).map_err(told)?.left_out,
            prep.candidates(None)
                .map_err(told)?
                .ok_or("candidates")?
                .left_out,
            prep.offers(1).map_err(told)?.ok_or("offers")?.left_out,
            prep.print_rows(None).map_err(told)?.left_out,
            prep.print_rows(Some("upcoming|gone"))
                .map_err(told)?
                .left_out,
        ])
    })
}

type Change = fn(&mut Rows);

#[test]
fn what_cant_be_read_is_counted_in_every_answer() -> Result<(), String> {
    assert_eq!(left_out(|_| ())?, [0; 6]);
    let changes: [(&str, Change); 16] = [
        ("an item's body", |r| item(r, 60, None, None, Value::Null)),
        ("a body of another kind", |r| {
            item(r, 60, Some(1), Some(OWNER), Value::Int(Int::Small(3)))
        }),
        ("a draft out of place", |r| {
            item(r, 60, Some(1), None, said("a line"))
        }),
        ("a kind there isn't", |r| {
            item(r, 60, None, None, object([("kind", said("sketch"))]))
        }),
        ("a reference of another shape", |r| {
            item(r, 60, None, None, reference("journal", "3"))
        }),
        ("an item of no one known", |r| {
            r.unread.add("visit_prep_items", "private_to")
        }),
        ("an item of no prep known", |r| {
            r.unread.add("visit_prep_items", "prep_id")
        }),
        ("a prep's body", |r| visit_prep(r, 7, "null")),
        ("a prep's body of another kind", |r| visit_prep(r, 7, "[]")),
        ("a prep's appointment", |r| {
            visit_prep(r, 7, r#"{"appt": 4}"#)
        }),
        ("an upcoming item with no day", |r| {
            upcoming(r, r#"[{"key": "c", "title": "Scan"}]"#)
        }),
        ("an import's lists", |r| r.unread.add("imports", "meta")),
        ("a journal entry", |r| journal(r, 8, said("x"))),
        ("a follow-up", |r| followup(r, 8, Value::Int(Int::Small(1)))),
        ("a result", |r| r.unread.add("results", "body")),
        ("a prep's mark", |r| r.unread.add("visit_preps", "id")),
    ];
    for (name, change) in changes {
        let counts = left_out(change)?;
        assert!(counts.iter().all(|&n| n > 0), "{name}: {counts:?}");
    }
    // a visit with no day
    let (mut rows, world) = shared()?;
    event(&mut rows, 5, r#"{"k": "visit", "title": "Undated"}"#, "{}");
    assert!(
        Held::of(rows, world)?
            .view(OWNER)
            .map_err(|e| e.to_string())?
            .left_out
            > 0
    );
    Ok(())
}

#[test]
fn an_item_of_no_one_known_is_seen_by_no_one_and_counted() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    rows.unread.add("visit_prep_items", "private_to");
    let held = Held::of(rows, world)?;
    let export = for_export(&held.rows, Some(OWNER));
    assert_eq!(export.left_out, 1);
    assert_eq!(for_export(&held.rows, None).left_out, 1);
    // what can't be read of one's own items and of the preps is counted; another's is not
    let (mut rows, world) = shared()?;
    item(&mut rows, 60, None, Some(OTHER), Value::Null);
    item(&mut rows, 61, None, Some(OWNER), Value::Null);
    visit_prep(&mut rows, 7, "null");
    let held = Held::of(rows, world)?;
    assert_eq!(for_export(&held.rows, Some(OWNER)).left_out, 2);
    assert_eq!(for_export(&held.rows, None).left_out, 1);
    assert_eq!(for_export(&held.rows, Some(OTHER)).left_out, 2);
    Ok(())
}

#[test]
fn a_prep_whose_body_cant_be_read_is_not_said_to_be_gone() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    visit_prep(&mut rows, 7, "null");
    let held = Held::of(rows, world)?;
    let unreadable = Err(LogicError::Unreadable(Table("visit_preps")));
    held.read(OWNER, |prep| {
        assert_eq!(prep.candidates(Some(7)).map(|_| ()), unreadable);
        assert_eq!(prep.offers(7).map(|_| ()), unreadable);
        assert_eq!(prep.candidates(Some(8)), Ok(None));
    });
    Ok(())
}

#[test]
fn a_printed_item_says_what_was_asked_and_answered() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    item(
        &mut rows,
        50,
        Some(1),
        None,
        json(r#"{"kind": "question", "text": "asked", "state": "asked", "answer": "yes"}"#),
    );
    let held = Held::of(rows, world)?;
    let (rows, _) = printed(&held, Some("upcoming|a"))?;
    let questions = list(&rows, "questions");
    assert_eq!(questions.len(), 3);
    assert_eq!(questions.last().map(|q| text(q, "answer")), Some("yes"));
    assert_eq!(list(&rows, "notes").len() + list(&rows, "mention").len(), 0);
    let (rows, _) = printed(&held, None)?;
    assert_eq!(list(&rows, "questions").len(), 1);
    Ok(())
}

#[test]
fn a_text_many_items_point_at_is_not_copied_without_end() -> Result<(), String> {
    let long = "x".repeat(1 << 20);
    let words = format!(r#"[["2026-11-13", "{long}"]]"#);
    let made = |items: i64| -> Result<Held, String> {
        let (mut rows, world) = nothing()?;
        series(&mut rows, 1, "Made culture", &[], &words);
        for id in 1..=items {
            let to = r#"{"name": "Made culture", "unit": "", "d": "2026-11-13", "words": true}"#;
            item(&mut rows, id, None, None, reference("result", to));
        }
        Held::of(rows, world)
    };
    let told = |e: LogicError| e.to_string();
    assert_eq!(made(3)?.items(OWNER, None).map_err(told)?.len(), 3);
    assert_eq!(
        made(70)?.view(OWNER),
        Err(LogicError::TooMuch(Limit::Copies))
    );
    Ok(())
}

// ---------------------------------------------------------------- order and choice, as 0.4.2's

fn titles(values: &[Value], key: &str) -> Vec<String> {
    values.iter().map(|v| text(v, key).to_owned()).collect()
}

fn candidates(held: &Held, prep: Option<i64>) -> Result<Value, String> {
    let got = held.read(OWNER, |p| p.candidates(prep));
    let got = got.map_err(|e| e.to_string())?.ok_or("candidates")?;
    Ok(Value::Object(got.body))
}

fn offered(held: &Held, prep: i64) -> Result<Vec<String>, String> {
    let got = held.read(OWNER, |p| p.offers(prep));
    let got = got.map_err(|e| e.to_string())?.ok_or("offers")?;
    Ok(titles(&got.body, "title"))
}

#[test]
fn items_are_by_place_then_by_number() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    for (id, place) in [(5, 1), (6, 0), (4, 0)] {
        item(&mut rows, id, None, None, question(&format!("q{id}")));
        if let Some(row) = rows.visit_prep_items.last_mut() {
            row.position = place;
        }
    }
    let items = Held::of(rows, world)?
        .items(OWNER, None)
        .map_err(|e| e.to_string())?;
    assert_eq!(titles(&items, "text"), ["q4", "q6", "q5"]);
    let places: Vec<i64> = items.iter().map(|i| number(i, "position")).collect();
    assert_eq!(places, [0, 1, 2]);
    Ok(())
}

/// A prep whose appointment the records don't list, kept with this time
fn kept(rows: &mut Rows, id: i64, ident: &str, t: &str) {
    let body = format!(r#"{{"appt": {{"ident": "{ident}", "t": "{t}"}}}}"#);
    visit_prep(rows, id, &body);
}

#[test]
fn an_appointment_is_as_the_first_import_lists_it_from_today_on() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    upcoming(
        &mut rows,
        r#"[{"key": "a", "t": "2026-11-15", "title": "First"}]"#,
    );
    import(
        &mut rows,
        2,
        json(r#"{"upcoming": [{"key": "a", "t": "2026-11-20", "title": "Second"}]}"#),
    );
    rows.imports.reverse();
    kept(&mut rows, 1, "upcoming|a", "2026-01-01");
    kept(&mut rows, 2, "upcoming|today", "2026-11-15");
    kept(&mut rows, 3, "upcoming|yesterday", "2026-11-14");
    kept(&mut rows, 4, "upcoming|no day", "");
    let view = Held::of(rows, world)?
        .view(OWNER)
        .map_err(|e| e.to_string())?
        .body;
    // by the time shown, then the number
    let got: Vec<(i64, &str, &str)> = list(&view, "preps")
        .iter()
        .map(|p| {
            (
                number(p, "id"),
                text(p, "status"),
                text(field(p, "appt"), "title"),
            )
        })
        .collect();
    assert_eq!(
        got,
        [
            (4, "missing", ""),
            (3, "past", ""),
            (1, "upcoming", "First"),
            (2, "missing", "")
        ]
    );
    Ok(())
}

#[test]
fn the_printed_prep_of_an_appointment_is_the_soonest_of_it() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    kept(&mut rows, 1, "upcoming|x", "2026-12-09");
    kept(&mut rows, 2, "upcoming|x", "2026-12-01");
    item(&mut rows, 1, Some(1), None, question("later"));
    item(&mut rows, 2, Some(2), None, question("sooner"));
    let (rows, _) = printed(&Held::of(rows, world)?, Some("upcoming|x"))?;
    assert_eq!(titles(list(&rows, "questions"), "text"), ["sooner"]);
    Ok(())
}

/// Adds a test of these results, `(time, number)`, with the other keys of its series as JSON
fn timed(rows: &mut Rows, id: i64, name: &str, results: &[(&str, i64)], more: &str) {
    let results: Vec<(&str, i64, &str)> = results.iter().map(|r| (r.0, r.1, "")).collect();
    series(rows, id, name, &results, more);
}

/// A report of this time whose row flags the word "Growth" of the test "Culture"
fn report(rows: &mut Rows, id: i64, t: &str) {
    let body = format!(r#"{{"t": "{t}", "k": "procedure", "title": "Made report"}}"#);
    let detail = r#"{"rows": [["Culture", "Growth", "", "No growth", "A"]]}"#;
    event(rows, id, &body, detail);
}

#[test]
fn a_reference_reads_the_newest_of_its_day_and_finds_a_moved_one() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    let day = [("2026-11-12T08:00", 3), ("2026-11-12T09:00", 4)];
    timed(&mut rows, 1, "Twice", &day, "[]");
    timed(&mut rows, 2, "Today", &[("2026-11-15", 5)], "[]");
    let was = r#"[], "editedDay": {"0": {"was": "2026-11-01"}}"#;
    timed(&mut rows, 3, "Moved", &[("2026-11-10", 6)], was);
    let words = r#"[["2026-11-13T08:00", "Growth"], ["2026-11-13T09:00", "Nothing"]]"#;
    timed(&mut rows, 4, "Culture", &[], words);
    report(&mut rows, 1, "2026-11-13T08:00");
    for (id, name, unit, d, more) in [
        (1, "Twice", "mg/L", "2026-11-12", ""),
        (2, "Today", "mg/L", "2026-11-15", ""),
        (3, "Moved", "mg/L", "2026-11-01", ""),
        (4, "Culture", "", "2026-11-13", r#", "words": true"#),
    ] {
        let to = format!(r#"{{"name": "{name}", "unit": "{unit}", "d": "{d}"{more}}}"#);
        item(&mut rows, id, None, None, reference("result", &to));
    }
    let held = Held::of(rows, world)?;
    let items = held.items(OWNER, None).map_err(|e| e.to_string())?;
    let targets: Vec<&Value> = items.iter().map(|i| field(i, "target")).collect();
    assert_eq!(titles_of(&targets, "value"), ["4", "5", "6", "Growth"]);
    assert_eq!(
        targets.get(1).map(|t| field(t, "ahead")),
        Some(&Value::Null)
    );
    assert_eq!(targets.get(2).map(|t| text(t, "on")), Some("2026-11-10"));
    // left unread, a result's says nothing either way
    let light = held.read(OWNER, |p| p.view("owner", false));
    let light = Value::Object(light.map_err(|e| e.to_string())?.body);
    let unread = list(field(&light, "general"), "items");
    assert!(unread.iter().all(|i| field(i, "target") == &Value::Null));
    assert_eq!(field(&light, "light"), &Value::Bool(true));
    // and it is in the prep under the day it was added with
    let got = candidates(&held, None)?;
    let marked: Vec<(&str, &Value)> = list(&got, "results")
        .iter()
        .map(|r| (text(r, "name"), field(r, "in")))
        .collect();
    assert!(
        marked.iter().all(|(_, held)| *held == &Value::Bool(true)),
        "{marked:?}"
    );
    assert_eq!(marked.len(), 4);
    Ok(())
}

fn titles_of(values: &[&Value], key: &str) -> Vec<String> {
    values.iter().map(|v| text(v, key).to_owned()).collect()
}

#[test]
fn a_reference_with_no_day_marks_a_result_never_moved_as_the_server_does() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    timed(&mut rows, 1, "Made test", &[("2026-11-12", 3)], "[]");
    let to = r#"{"name": "Made test", "unit": "mg/L"}"#;
    item(&mut rows, 1, None, None, reference("result", to));
    let got = candidates(&Held::of(rows, world)?, None)?;
    let marked = list(&got, "results").first().map(|r| field(r, "in"));
    assert_eq!(marked, Some(&Value::Bool(true)));
    Ok(())
}

#[test]
fn results_are_chosen_and_ordered_as_the_server_does() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    // the visit since which they are listed, and one still to come
    for (id, day) in [(1, "2026-11-10"), (2, "2026-11-14T00:00:00")] {
        let body = format!(r#"{{"t": "{day}", "k": "note", "title": "Made"}}"#);
        event(&mut rows, id, &body, "{}");
    }
    for (id, day) in [(3, "2026-11-10"), (4, "2026-11-20")] {
        let body = format!(r#"{{"t": "{day}", "k": "visit", "title": "Made"}}"#);
        event(&mut rows, id, &body, "{}");
    }
    visit_prep(&mut rows, 1, SOON);
    series(
        &mut rows,
        1,
        "Flagged before",
        &[("2026-11-11", 9, "H"), ("2026-11-12", 1, "")],
        "[]",
    );
    series(&mut rows, 2, "made b", &[("2026-11-11", 1, "")], "[]");
    series(&mut rows, 3, "Made C", &[("2026-11-11", 1, "")], "[]");
    series(&mut rows, 4, "Made a ahead", &[("2027-01-01", 1, "")], "[]");
    series(&mut rows, 5, "On the day", &[("2026-11-10", 9, "H")], "[]");
    let words = r#"[["2026-11-12T08:00", "Growth"], ["2026-11-12T09:00", "Nothing"]]"#;
    series(&mut rows, 6, "Culture", &[], words);
    report(&mut rows, 9, "2026-11-12T08:00");
    let held = Held::of(rows, world)?;
    for prep in [None, Some(1)] {
        let got = candidates(&held, prep)?;
        assert_eq!(text(field(&got, "since"), "date"), "2026-11-10");
        assert_eq!(
            titles(list(&got, "results"), "name"),
            [
                "Culture",
                "Flagged before",
                "made b",
                "Made C",
                "Made a ahead"
            ]
        );
        let values = titles(list(&got, "results"), "value");
        assert_eq!(
            values.get(..2),
            Some(&["Growth".to_owned(), "9".to_owned()][..])
        );
    }
    Ok(())
}

#[test]
fn entries_and_follow_ups_are_those_still_to_be_raised() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    event(
        &mut rows,
        1,
        r#"{"t": "2026-11-10", "k": "visit", "title": "Made"}"#,
        "{}",
    );
    for (id, t) in [
        (1, "2026-11-10T09:00"),
        (2, "2026-11-11T09:00"),
        (3, "2026-11-12T09:00"),
    ] {
        let body = format!(r#"{{"kind": "note", "t": "{t}", "title": "entry {id}"}}"#);
        journal(&mut rows, id, json(&body));
    }
    followup(&mut rows, 1, json(r#"{"text": "no day"}"#));
    followup(
        &mut rows,
        2,
        json(r#"{"text": "later", "due": "2026-12-01"}"#),
    );
    followup(&mut rows, 3, json(r#"{"text": "done", "done": true}"#));
    followup(
        &mut rows,
        4,
        json(r#"{"text": "sooner", "due": "2026-11-20"}"#),
    );
    let got = candidates(&Held::of(rows, world)?, None)?;
    assert_eq!(
        titles(list(&got, "journal"), "title"),
        ["entry 3", "entry 2"]
    );
    assert_eq!(
        titles(list(&got, "followups"), "text"),
        ["sooner", "later", "no day"]
    );
    Ok(())
}

#[test]
fn the_visits_offered_are_on_the_day_or_a_day_off_with_the_same_provider_or_place()
-> Result<(), String> {
    let (mut rows, world) = nothing()?;
    let visits = [
        (
            "2026-11-09T09:00:00",
            "same provider",
            r#"{"who": "dr.  MADE"}"#,
        ),
        ("2026-11-10T09:00:00", "on the day", "{}"),
        (
            "2026-11-11T09:00:00",
            "another provider",
            r#"{"who": "Dr. Other"}"#,
        ),
        (
            "2026-11-11T10:00:00",
            "same place",
            r#"{"where": "made clinic"}"#,
        ),
        ("2026-11-12T09:00:00", "too far", r#"{"who": "Dr. Made"}"#),
    ];
    for (id, (t, title, detail)) in (1..).zip(visits) {
        let body = format!(r#"{{"t": "{t}", "k": "visit", "title": "{title}"}}"#);
        event(&mut rows, id, &body, detail);
    }
    event(
        &mut rows,
        9,
        r#"{"t": "2026-11-10", "k": "visit", "title": "hidden", "hidden": true}"#,
        "{}",
    );
    let appt =
        |t: &str, more: &str| format!(r#"{{"appt": {{"ident": "upcoming|g", "t": "{t}"{more}}}}}"#);
    let who = r#", "who": "Dr. Made", "where": "Made Clinic""#;
    visit_prep(&mut rows, 1, &appt("2026-11-10T09:00:00", who));
    visit_prep(&mut rows, 2, &appt("2026-11-10T09:00:00", ""));
    // a day still to come has no visit to be matched
    visit_prep(&mut rows, 3, &appt("2026-12-10T09:00:00", who));
    event(
        &mut rows,
        10,
        r#"{"t": "2026-12-10", "k": "visit", "title": "to come"}"#,
        "{}",
    );
    let held = Held::of(rows, world)?;
    assert_eq!(
        offered(&held, 1)?,
        ["on the day", "same provider", "same place"]
    );
    // neither naming anyone isn't the same provider
    assert_eq!(offered(&held, 2)?, ["on the day"]);
    assert_eq!(offered(&held, 3)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_title_many_preps_show_is_not_copied_without_end() -> Result<(), String> {
    let long = "x".repeat(1 << 20);
    let listed = format!(r#"[{{"key": "a", "t": "2026-12-01", "title": "{long}"}}]"#);
    let made = |preps: i64| -> Result<Result<Answer<Value>, LogicError>, String> {
        let (mut rows, world) = nothing()?;
        upcoming(&mut rows, &listed);
        for id in 1..=preps {
            kept(&mut rows, id, "upcoming|a", "2026-12-01");
        }
        Ok(Held::of(rows, world)?.view(OWNER))
    };
    assert!(made(3)?.is_ok());
    assert_eq!(made(70)?, Err(LogicError::TooMuch(Limit::Copies)));
    Ok(())
}

#[test]
fn an_answer_is_printed_once_asked_and_the_export_puts_the_general_prep_first() -> Result<(), String>
{
    let (mut rows, world) = nothing()?;
    visit_prep(&mut rows, 1, SOON);
    let open = r#"{"kind": "question", "text": "open", "state": "open", "answer": "kept"}"#;
    item(&mut rows, 1, Some(1), Some(OWNER), json(open));
    item(&mut rows, 2, None, Some(OWNER), question("general"));
    // a draft that no one alone holds isn't anyone's own
    item(&mut rows, 3, None, None, said("1. of no one"));
    let held = Held::of(rows, world)?;
    let (rows, _) = printed(&held, Some("upcoming|a"))?;
    assert_eq!(
        list(&rows, "questions").first(),
        Some(&object([("text", said("open"))]))
    );
    let own = for_export(&held.rows, Some(OWNER)).body.1;
    let groups: Vec<&Value> = own.iter().map(|g| field(g, "appt_ident")).collect();
    assert_eq!(groups, [&Value::Null, &said("upcoming|a")]);
    let general = own.first().map(|g| titles(list(g, "items"), "text"));
    assert_eq!(general, Some(vec!["general".to_owned()]));
    Ok(())
}

/// A stored body a load couldn't read is `null`, and counted by the load: it is one value here too
#[test]
fn a_body_a_load_couldnt_read_is_counted_once() -> Result<(), String> {
    let changes: [(&str, Change); 4] = [
        ("visit_preps", |r| visit_prep(r, 7, "null")),
        ("journal", |r| journal(r, 8, Value::Null)),
        ("followups", |r| followup(r, 8, Value::Null)),
        ("visit_prep_items", |r| item(r, 60, None, None, Value::Null)),
    ];
    for (table, change) in changes {
        let counts = left_out(|rows| {
            change(rows);
            rows.unread.add(table, "body");
        })?;
        assert_eq!(counts, [1; 6], "{table}");
    }
    Ok(())
}

#[test]
fn an_empty_match_is_exported_as_none() -> Result<(), String> {
    let (mut rows, _) = nothing()?;
    visit_prep(
        &mut rows,
        1,
        r#"{"appt": {"ident": "upcoming|a"}, "visit": {}}"#,
    );
    let shared = for_export(&rows, Some(OWNER)).body.0;
    assert_eq!(
        shared.first().map(|p| field(p, "visit")),
        Some(&Value::Null)
    );
    Ok(())
}

#[test]
fn a_draft_reads_as_its_lines_and_a_prep_without_a_number_is_counted() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    item(&mut rows, 3, None, Some(OWNER), said("1. one\n\n- two"));
    rows.unread.add("visit_preps", "id");
    let held = Held::of(rows, world)?;
    let items = held.items(OWNER, None).map_err(|e| e.to_string())?;
    assert_eq!(titles(&items, "text"), ["one", "two"]);
    // below 0, never a row's number: the row's, ten thousand times, and the line's place
    let ids: Vec<i64> = items.iter().map(|i| number(i, "id")).collect();
    assert_eq!(ids, [-30_001, -30_002]);
    assert_eq!(for_export(&held.rows, Some(OWNER)).left_out, 1);
    Ok(())
}

#[test]
fn where_an_item_s_marks_cant_be_read_a_new_one_is_only_me() -> Result<(), String> {
    let (mut rows, _) = nothing()?;
    item(&mut rows, 1, None, None, question("shared words"));
    assert!(!prep::only_me(&rows, OWNER, "owner"));
    assert!(prep::only_me(&rows, OWNER, "viewer"));
    // a row a load drops for a mark it can't read
    for column in ["id", "prep_id", "profile_id", "private_to"] {
        let (mut rows, world) = shared()?;
        rows.visit_prep_items.retain(|r| r.private_to.is_none());
        assert!(!prep::only_me(&rows, OWNER, "owner"), "{column}");
        rows.unread.add("visit_prep_items", column);
        assert!(prep::only_me(&rows, OWNER, "owner"), "{column}");
        let view = Held::of(rows, world)?.view(OWNER);
        let view = view.map_err(|e| e.to_string())?.body;
        assert_eq!(field(&view, "only_me"), &Value::Bool(true), "{column}");
    }
    Ok(())
}

#[test]
fn an_only_me_item_whose_writer_cant_be_read_is_still_its_reader_s_newest() -> Result<(), String> {
    let (mut rows, world) = nothing()?;
    item(&mut rows, 1, None, None, question("shared words"));
    item(&mut rows, 2, None, Some(OWNER), question("owner words"));
    if let Some(last) = rows.visit_prep_items.last_mut() {
        last.created_by = Some(records::snapshot::rows::UNKNOWN);
    }
    assert!(prep::only_me(&rows, OWNER, "owner"));
    assert!(!prep::only_me(&rows, OTHER, "editor"));
    let view = Held::of(rows, world)?.view(OWNER);
    let view = view.map_err(|e| e.to_string())?.body;
    assert_eq!(field(&view, "only_me"), &Value::Bool(true));
    Ok(())
}

#[test]
fn the_newest_item_is_the_newest_by_number() -> Result<(), String> {
    for (older, newer, expected) in [(Some(OWNER), None, false), (None, Some(OWNER), true)] {
        let (mut rows, _) = nothing()?;
        item(&mut rows, 5, None, older, question("older"));
        item(&mut rows, 6, None, newer, question("newer"));
        // listed the other way round by place
        if let Some(last) = rows.visit_prep_items.last_mut() {
            last.position = 0;
        }
        assert_eq!(prep::only_me(&rows, OWNER, "owner"), expected);
    }
    Ok(())
}

#[test]
fn an_entry_whose_time_cant_be_read_is_counted() -> Result<(), String> {
    let before = left_out(|_| ())?;
    let one_more: Vec<u64> = before.iter().map(|n| n + 1).collect();
    for body in [
        r#"{"kind": "note", "title": "No time"}"#,
        r#"{"kind": "note", "t": "2026-11-99", "title": "No such day"}"#,
        r#"{"kind": "note", "t": 5, "title": "A number"}"#,
    ] {
        assert_eq!(
            left_out(|rows| journal(rows, 2, json(body)))?,
            one_more,
            "{body}"
        );
    }
    Ok(())
}

#[test]
fn an_item_of_a_prep_that_isn_t_there_is_counted() -> Result<(), String> {
    let before = left_out(|_| ())?;
    let one_more: Vec<u64> = before.iter().map(|n| n + 1).collect();
    for private in [None, Some(OWNER)] {
        let orphan = |rows: &mut Rows| item(rows, 50, Some(9), private, question("orphan words"));
        assert_eq!(left_out(orphan)?, one_more, "{private:?}");
        let (mut rows, _) = shared()?;
        let unchanged = for_export(&rows, Some(OWNER));
        orphan(&mut rows);
        let export = for_export(&rows, Some(OWNER));
        assert_eq!(export.left_out, unchanged.left_out + 1, "{private:?}");
        // in no list of the export, the general prep's among them
        assert_eq!(export.body, unchanged.body, "{private:?}");
    }
    // another's own stays unsaid
    let theirs = |rows: &mut Rows| item(rows, 50, Some(9), Some(OTHER), question("theirs alone"));
    assert_eq!(left_out(theirs)?, before);
    Ok(())
}

#[test]
fn a_reference_that_names_nothing_readable_is_not_said_to_be_gone() -> Result<(), String> {
    for (kind, to) in [
        ("journal", r#"{"id": "1"}"#),
        ("journal", "{}"),
        ("followup", r#"{"id": 1.5}"#),
        ("followup", "{}"),
        ("result", "{}"),
        ("result", r#"{"d": 5}"#),
        (
            "result",
            r#"{"name": 5, "unit": "mg/L", "d": "2026-11-12"}"#,
        ),
        (
            "result",
            r#"{"name": "Made test", "unit": 5, "d": "2026-11-12"}"#,
        ),
        (
            "result",
            r#"{"name": "Made test", "unit": "mg/L", "d": 5, "was": "2026-11-12"}"#,
        ),
        ("result", r#"{"name": "Made test", "unit": "mg/L"}"#),
    ] {
        let (said, left_out) = gone(reference(kind, to), |_| ())?;
        assert_eq!((said.as_str(), left_out), (NOT_ALL, 1), "{kind} {to}");
    }
    Ok(())
}

#[test]
fn entries_of_one_time_are_listed_newest_number_first() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    for id in [3, 2] {
        let body = r#"{"kind": "note", "t": "2026-11-12T09:00", "title": "Same time"}"#;
        journal(&mut rows, id, json(body));
    }
    let got = candidates(&Held::of(rows, world)?, None)?;
    let ids: Vec<i64> = list(&got, "journal")
        .iter()
        .map(|e| number(e, "id"))
        .collect();
    assert_eq!(ids, [3, 2, 1]);
    Ok(())
}

#[test]
fn visits_as_far_off_are_offered_by_time_then_number() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    let visit = |hour: &str, title: &str| {
        format!(r#"{{"t": "2026-11-10T{hour}:00:00", "k": "visit", "title": "{title}"}}"#)
    };
    event(&mut rows, 3, &visit("08", "Early"), "{}");
    event(&mut rows, 2, &visit("09", "Second"), "{}");
    // listed the other way round from their numbers
    event(&mut rows, 5, &visit("09", "Fourth"), "{}");
    event(&mut rows, 4, &visit("09", "Third"), "{}");
    assert_eq!(
        offered(&Held::of(rows, world)?, 2)?,
        ["Early", "Eye visit", "Second", "Third", "Fourth"]
    );
    Ok(())
}

#[test]
fn the_count_of_items_is_of_the_shared_ones_and_the_reader_s_own() -> Result<(), String> {
    let (rows, _) = shared()?;
    assert_eq!(prep::count_items(&rows, OWNER), 3);
    assert_eq!(prep::count_items(&rows, OTHER), 1);
    Ok(())
}

#[test]
fn a_prep_marked_done_still_prints_its_items() -> Result<(), String> {
    let (mut rows, world) = shared()?;
    if let Some(soon) = rows.visit_preps.first_mut() {
        soon.body =
            json(r#"{"appt": {"ident": "upcoming|a", "t": "2026-12-01T09:00:00"}, "done": true}"#);
    }
    let (rows, _) = printed(&Held::of(rows, world)?, Some("upcoming|a"))?;
    assert_eq!(list(&rows, "questions").len(), 2);
    Ok(())
}
