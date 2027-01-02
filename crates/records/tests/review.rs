//! What an import's review shows, against the recordings of 0.4.2's reviews and against what 0.4.2 makes of made-up
//! ones (`python3 tools/pycompat_data.py records_review_labs`)

mod common;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use common::canon;
use common::recorded::{Case, World, cases, is_summarised, world};
use pycompat::json::{Int, Object, Value};
use records::assemble::{Mode, assemble};
use records::error::Table;
use records::keys::marks;
use records::review::{labs, units};
use records::snapshot::ctx::Ctx;
use records::snapshot::records::{Records, Series};
use records::snapshot::rows::{
    Bodies, ImportRow, LabmapChangeRow, LabmapRow, ProfileRow, Rows, SeriesBody, SeriesRow,
    UnitChoiceRow,
};
use records::snapshot::unread::Unread;
use records::{Limit, LogicError, Refusal};
use vault::password::Pepper;

fn object(v: Option<&Value>) -> Object {
    match v {
        Some(Value::Object(map)) => map.clone(),
        _ => Object::new(),
    }
}

fn text(v: Option<&Value>) -> &str {
    match v {
        Some(Value::Str(s)) => s,
        _ => "",
    }
}

/// `{ref: name or null}` as a choice was sent
fn picked(v: Option<&Value>) -> labs::Picked {
    let one = |(k, v): (&pycompat::json::Key, &Value)| {
        let target = match v {
            Value::Str(s) => Some(s.clone()),
            _ => None,
        };
        (k.as_str().to_owned(), target)
    };
    object(v).iter().map(one).collect()
}

fn as_object(picked: labs::Picked) -> Value {
    let one = |(k, v): (String, Option<String>)| (k, v.map_or(Value::Null, Value::Str));
    Value::Object(picked.into_iter().map(one).collect())
}

/// A review of a case: the rows as they were then, and what was given, answered and made
struct Review {
    at: String,
    rows: Rows,
    layer: Value,
    parsed: Object,
    answers: Object,
    plan: Object,
}

/// Each recorded review of each case, given to `check`
fn reviews(mut check: impl FnMut(&World, &Review)) -> Result<usize, String> {
    let mut count = 0;
    for case in cases("matching").map_err(|e| e.to_string())? {
        let layer = case.value("matching")?;
        if is_summarised(&layer) {
            continue;
        }
        let Value::Array(layer) = layer else { continue };
        let world = world(&case)?;
        for (n, held) in layer.into_iter().enumerate() {
            check(&world, &review(&case, n, held)?);
            count += 1;
        }
    }
    Ok(count)
}

fn review(case: &Case, n: usize, held: Value) -> Result<Review, String> {
    let held = object(Some(&held));
    let rows = held.get("rows").cloned().unwrap_or(Value::Null);
    Ok(Review {
        at: format!("{} review {n}", case.id),
        layer: rows.clone(),
        rows: Rows::read(rows).map_err(|e| format!("{}: {e}", case.id))?,
        parsed: object(held.get("parsed")),
        answers: object(held.get("answers")),
        plan: object(held.get("plan")),
    })
}

/// The profile's records as they stood when the review was made
fn assembled(world: &World, review: &Review) -> Result<Arc<Records>, String> {
    let mut rows = Rows::read(review.layer.clone()).map_err(|e| e.to_string())?;
    let bodies = rows.take_bodies().map_err(|e| e.to_string())?;
    let rev = |table: Table, id: i64| format!("{}{id}", table.0);
    let put = assemble(bodies, &rows, &world.ctx(), Mode::Shown, &rev);
    let put = put.map_err(|e| e.to_string())?;
    Ok(put.map(|a| a.records().clone()).unwrap_or_default())
}

fn lab_plan(world: &World, review: &Review, filing: &labs::Filing) -> Result<Value, LogicError> {
    let parsed = &review.parsed;
    let data = parsed.get("data").cloned().unwrap_or(Value::Null);
    let keep: Vec<&str> = match parsed.get("keep") {
        Some(Value::Array(refs)) => refs.iter().map(|r| text(Some(r))).collect(),
        _ => Vec::new(),
    };
    let importer = text(parsed.get("importer"));
    labs::plan(&review.rows, filing, importer, &data, &keep, &world.ctx())
}

#[test]
fn matching_as_recorded() {
    let (mut compared, mut listed) = (0, 0);
    reviews(|world, review| {
        let Some(held @ Value::Object(map)) = review.plan.get("labmap") else {
            return;
        };
        let got = lab_plan(world, review, &labs::Filing::default()).unwrap();
        assert_eq!(canon::dumps(&got), canon::dumps(held), "{}", review.at);
        compared += 1;
        if matches!(map.get("listed"), Some(Value::Array(l)) if !l.is_empty()) {
            listed += 1;
        }
    })
    .unwrap();
    assert!(compared > 50 && listed > 10, "{compared} {listed}");
}

#[test]
fn the_names_saved_are_as_recorded() {
    let mut compared = 0;
    reviews(|world, review| {
        let saved = object(review.plan.get("saved"));
        let (Some(held), Some(plan @ Value::Object(_))) =
            (saved.get("names"), review.plan.get("labmap"))
        else {
            return;
        };
        let sent = picked(review.answers.get("labs"));
        let got = as_object(labs::choices(plan, &sent, &world.ctx()));
        assert_eq!(canon::dumps(&got), canon::dumps(held), "{}", review.at);
        compared += 1;
    })
    .unwrap();
    assert!(compared > 50, "{compared}");
}

#[test]
fn the_unit_questions_are_as_recorded() {
    let (mut compared, mut asked) = (0, 0);
    reviews(|world, review| {
        let (Some(held @ Value::Object(map)), Some(labs_held)) =
            (review.plan.get("units"), review.plan.get("labs"))
        else {
            return;
        };
        let have = assembled(world, review).unwrap();
        let data = review.parsed.get("data").cloned().unwrap_or(Value::Null);
        let (filing, ctx) = (labs::Filing::default(), world.ctx());
        let lab = lab_plan(world, review, &filing).unwrap();
        let importer = text(review.parsed.get("importer"));
        let planned = units::plan(&review.rows, &filing, &data, &lab, &have.labs, false, &ctx);
        let (lab, got) = planned.unwrap();
        assert_eq!(
            canon::dumps(&got),
            canon::dumps(held),
            "{} {importer}",
            review.at
        );
        assert_eq!(canon::dumps(&lab), canon::dumps(labs_held), "{}", review.at);
        compared += 1;
        if matches!(map.get("asked"), Some(Value::Array(a)) if !a.is_empty()) {
            asked += 1;
        }
    })
    .unwrap();
    assert!(compared > 50 && asked > 0, "{compared} {asked}");
}

#[test]
fn the_units_saved_are_as_recorded() {
    let mut compared = 0;
    reviews(|_, review| {
        let saved = object(review.plan.get("saved"));
        let (Some(held), Some(plan @ Value::Object(_))) =
            (saved.get("units"), review.plan.get("units"))
        else {
            return;
        };
        let sent = review.answers.get("units").cloned().unwrap_or(Value::Null);
        let got = units::choices(plan, &sent);
        assert_eq!(canon::dumps(&got), canon::dumps(held), "{}", review.at);
        compared += 1;
    })
    .unwrap();
    assert!(compared > 50, "{compared}");
}

fn json(text: &str) -> Value {
    // a text that reads as none shows in what is made of it
    common::recorded::parsed(text).unwrap_or_else(|e| Value::Str(format!("not JSON: {e}")))
}

fn said(value: &Value) -> String {
    canon::dumps(value)
}

fn sent(list: &[(&str, Option<&str>)]) -> labs::Picked {
    let one = |(r, t): &(&str, Option<&str>)| ((*r).to_owned(), t.map(str::to_owned));
    list.iter().map(one).collect()
}

/// A lab names' plan with one series to ask about, one matched before and one to check
const PLAN: &str = r#"{"listed":[
  {"ref":"s:0","name":"Alpha  made","suggestions":[{"name":"Beta Made"}],"before":null},
  {"ref":"s:1","name":"Gamma","suggestions":[],"before":{"target":"Delta"}},
  {"ref":"s:2","name":"Eta","suggestions":[],"before":null,"check":{"target":"Theta"}}],
  "auto":{"s:1":"Delta","s:3":null},"ids":{"s:1":7,"s:3":8},"targets":[{"name":"Epsilon"},{"name":"epsilon"}]}"#;

fn a_world() -> Result<World, String> {
    world(&common::recorded::case("server/made/person"))
}

#[test]
fn a_choice_the_review_offered_is_taken_in_its_own_spelling() {
    let world = a_world().unwrap();
    let (ctx, plan) = (world.ctx(), json(PLAN));
    let ok = |target| labs::check_sent(&plan, &sent(&[("s:0", target)]), &ctx).unwrap();
    assert_eq!(
        ok(Some(" beta   made ")),
        sent(&[("s:0", Some("Beta Made"))])
    );
    // of two that differ in letter case only, the one spelled as sent
    assert_eq!(ok(Some("epsilon")), sent(&[("s:0", Some("epsilon"))]));
    assert_eq!(ok(Some("EPSILON")), sent(&[("s:0", Some("Epsilon"))]));
    assert_eq!(ok(Some("  ")), sent(&[("s:0", None)]));
    assert_eq!(ok(None), sent(&[("s:0", None)]));
    // a test the list knows, charted or not
    assert_eq!(ok(Some("hemoglobin")), sent(&[("s:0", Some("Hemoglobin"))]));
    let refused = labs::check_sent(&plan, &sent(&[("s:0", Some("Zeta"))]), &ctx).unwrap_err();
    assert_eq!(
        refused.said(),
        "“Zeta” isn't a series this review offered for Alpha  made. Pick one from its list, or leave it empty to keep \
         it a series of its own."
    );
    // a ref the review didn't list keeps what was sent, evened out
    let other = labs::check_sent(&plan, &sent(&[("s:9", Some(" Any  name "))]), &ctx).unwrap();
    assert_eq!(other, sent(&[("s:9", Some("Any name"))]));
    let long = "n".repeat(200);
    let cut = labs::check_sent(&plan, &sent(&[("s:9", Some(&long))]), &ctx).unwrap();
    assert_eq!(cut, sent(&[("s:9", Some(&"n".repeat(120)))]));
}

#[test]
fn what_is_sent_overrides_what_is_remembered() {
    let world = a_world().unwrap();
    let (ctx, plan) = (world.ctx(), json(PLAN));
    let answers = sent(&[
        ("s:1", Some("Epsilon")),
        ("s:0", Some("Zeta")),
        ("s:9", Some("Delta")),
    ]);
    assert_eq!(
        labs::choices(&plan, &answers, &ctx),
        sent(&[("s:1", Some("Epsilon")), ("s:3", None)])
    );
    assert_eq!(labs::applied(&plan, &[], &ctx), [7, 8]);
    assert_eq!(labs::applied(&plan, &answers, &ctx), [8]);
}

#[test]
fn a_series_keeps_the_name_it_was_reported_under() {
    let data = json(r#"{"labs":[{"name":"A"},{"name":"B","reported":"First"},{"name":"C"},7]}"#);
    let got = labs::apply(
        &data,
        &sent(&[
            ("s:0", Some("X")),
            ("s:1", Some("Y")),
            ("s:2", Some("C")),
            ("s:3", Some("Z")),
        ]),
    );
    let wanted = json(
        r#"{"labs":[{"name":"X","reported":"A"},{"name":"Y","reported":"First"},{"name":"C"},7]}"#,
    );
    assert_eq!(said(&got), said(&wanted));
    assert_eq!(
        said(&labs::apply(&data, &sent(&[("s:0", None)]))),
        said(&data)
    );
}

#[test]
fn the_matches_kept_are_the_ones_the_review_asked() {
    let world = a_world().unwrap();
    let (ctx, plan) = (world.ctx(), json(PLAN));
    let data = json(
        r#"{"labs":[{"name":"Alpha made","unit":"mg/dL","key":"loinc:1-2"},{"name":"Gamma"},{"name":"Eta"}]}"#,
    );
    let answers = sent(&[
        ("s:0", Some("beta made")),
        ("s:1", Some("Delta")),
        ("s:2", None),
        ("s:9", Some("Delta")),
    ]);
    let kept = labs::remember(&plan, &answers, &data, "csv", 1, &ctx);
    let told: Vec<_> = kept
        .iter()
        .map(|m| {
            (
                m.name.as_str(),
                m.unit.as_str(),
                m.loinc.as_str(),
                m.target.as_deref(),
                m.replaces_unchecked,
            )
        })
        .collect();
    assert_eq!(
        told,
        [
            ("Alpha made", "mg/dL", "1-2", Some("Beta Made"), false),
            ("Eta", "", "", None, true),
        ]
    );
    assert!(
        kept.iter()
            .all(|m| m.lookup.len() == 32 && m.importer == "csv")
    );
    let asked = labs::keep_review(
        &sent(&[("s:1", Some("  Own   name ")), ("s:7", None), ("x", None)]),
        &data,
        "csv",
        1,
        &ctx,
    );
    assert_eq!(asked.len(), 1);
    assert!(
        asked
            .iter()
            .all(|m| m.target.as_deref() == Some("Own name") && m.replaces_unchecked)
    );
}

#[test]
fn a_stored_plan_is_held_to_what_is_remembered_now() {
    let mut review_rows = None;
    reviews(|_, review| {
        if review.at.starts_with("server/matching/names") && review.rows.labmaps.len() == 2 {
            review_rows = Some((review.layer.clone(), review.plan.get("labmap").cloned()));
        }
    })
    .unwrap();
    let (layer, plan) = review_rows.expect("the names case");
    let plan = plan.unwrap();
    let world = a_world().unwrap();
    let ctx = world.ctx();
    let rows = Rows::read(layer).unwrap();
    // as it was planned, nothing changes
    assert_eq!(said(&labs::recheck(&plan, &rows, &ctx)), said(&plan));
    let mut forgotten = rows.clone();
    forgotten.labmaps.clear();
    let got = object(Some(&labs::recheck(&plan, &forgotten, &ctx)));
    assert_eq!(said(&got.get("auto").cloned().unwrap()), said(&json("{}")));
    assert_eq!(said(&got.get("ids").cloned().unwrap()), said(&json("{}")));
    // one now to check is offered rather than applied
    let mut unchecked = rows.clone();
    unchecked.labmaps.iter_mut().for_each(|m| m.checked = None);
    let got = object(Some(&labs::recheck(&plan, &unchecked, &ctx)));
    assert_eq!(said(&got.get("auto").cloned().unwrap()), said(&json("{}")));
    let Some(Value::Array(listed)) = got.get("listed") else {
        panic!("no list");
    };
    let first = object(listed.first());
    assert_eq!(
        said(first.get("check").unwrap()),
        said(&json(r#"{"target":"Vexin"}"#))
    );
    assert_eq!(said(first.get("before").unwrap()), said(&Value::Null));
}

const QUESTIONS: &str = r#"{"asked":[
  {"ref":"u:0","of":[0,2],"kind":"split","test":"Hemoglobin","name":"Hemoglobin (g/L)","unit":"g/L","to_unit":"g/dL",
   "loinc":"718-7","exact":true,"sure":false,"may_alias":false,"targets":[],"apart":"Hemoglobin (g/L)",
   "new_chart":false,"renames":false,"moves":false},
  {"ref":"u:1","of":[1],"kind":"split","test":"Made","name":"Made","unit":"mg per dL","to_unit":"mg/dL","loinc":null,
   "exact":false,"sure":false,"may_alias":true,"targets":[{"name":"Other  test","unit":"mg per dL"}],
   "apart":"Made (mg per dL)","new_chart":true,"renames":false,"moves":false}],"ids":[]}"#;

#[test]
fn a_pick_the_question_does_not_offer_is_refused() {
    let plan = object(Some(&json(QUESTIONS)));
    let Some(Value::Array(asked)) = plan.get("asked") else {
        panic!("no questions");
    };
    let check = |sent: &str| units::check_sent(asked, &json(sent));
    let refused = |words| Err::<Value, _>(LogicError::Refused(Refusal(words)));
    let not_offered = "That choice isn't offered for these results. Reload the page.";
    let got = check(r#"{"u:0":{"choice":"alias"}}"#);
    assert_eq!(
        got.map(|v| said(&v)),
        refused(not_offered).map(|v| said(&v))
    );
    let got = check(r#"{"u:1":{"choice":"other","target":"Nothing"}}"#);
    assert_eq!(
        got.map(|v| said(&v)),
        refused("Pick one of the tests offered.").map(|v| said(&v))
    );
    let got =
        check(r#"{"u:9":{"choice":"alias"},"u:1":{"choice":"other","target":" Other test "}}"#)
            .unwrap();
    assert_eq!(
        said(&got),
        said(&json(
            r#"{"u:1":{"choice":"other","target":"Other  test"}}"#
        ))
    );
}

#[test]
fn an_unanswered_question_blocks_only_itself() {
    let plan = json(QUESTIONS);
    let Some(Value::Array(asked)) = object(Some(&plan)).get("asked").cloned() else {
        panic!("no questions");
    };
    let first = units::unpicked(&asked, &BTreeSet::new()).unwrap();
    assert_eq!(text(first.get("ref")), "u:0");
    assert!(units::unpicked(&asked, &BTreeSet::from(["u:0".to_owned()])).is_none());
    // the other question's answer is saved without it
    let got = units::choices(&plan, &json(r#"{"u:1":{"choice":"alias"}}"#));
    let wanted = json(
        r#"{"rename":{"s:1":"Made"},"keep":{"s:1":"Made"},
            "unit":[["Made",null,"mg per dL","alias","mg/dL"],["Made",null,"mg/dL","alias","mg per dL"]],"n":1}"#,
    );
    assert_eq!(said(&got), said(&wanted));
    let got = units::choices(
        &plan,
        &json(r#"{"u:0":{"choice":"apart"},"u:1":{"choice":"other","target":"Other test"}}"#),
    );
    let wanted = json(
        r#"{"rename":{"s:1":"Other  test"},"keep":{"s:0":null,"s:2":null,"s:1":"Other  test"},"unit":[],"n":2}"#,
    );
    assert_eq!(said(&got), said(&wanted));
}

#[test]
fn a_row_filed_elsewhere_leaves_its_question() {
    let listed = json(
        r#"[{"ref":"s:0","asked":true,"same":"Hemoglobin"},{"ref":"s:1","asked":true,"same":"Made"},
            {"ref":"s:2","same":"Hemoglobin"}]"#,
    );
    let refs = units::elsewhere(
        &listed,
        &sent(&[
            ("s:0", Some("hemoglobin")),
            ("s:1", Some("Another")),
            ("s:2", Some("Another")),
        ]),
    );
    assert_eq!(refs, BTreeSet::from(["s:1".to_owned()]));
    let plan = units::without(
        &json(QUESTIONS),
        &BTreeSet::from(["s:0".to_owned(), "s:1".to_owned()]),
    );
    let Some(Value::Array(asked)) = object(Some(&plan)).get("asked").cloned() else {
        panic!("no questions");
    };
    assert_eq!(asked.len(), 1);
    assert_eq!(
        said(&object(asked.first()).get("of").cloned().unwrap()),
        said(&json("[2]"))
    );
    let public = units::public(&object(asked.first()));
    let kept: Vec<&str> = public.iter().map(|(k, _)| k.as_str()).collect();
    assert!(kept.contains(&"apart") && !kept.contains(&"of") && !kept.contains(&"moves"));
}

#[test]
fn a_plan_made_before_a_rule_is_held_to_it() {
    let data = json(
        r#"{"labs":[{"name":"Hemoglobin (g/L)","unit":"g/L"},{"name":"Made","unit":"mg per dL"},
            {"name":"Hemoglobin (urine)","unit":"g/L"}]}"#,
    );
    let got = units::recheck(&json(QUESTIONS), &data, &json(r#"{"auto":{}}"#));
    let Some(Value::Array(asked)) = object(Some(&got)).get("asked").cloned() else {
        panic!("no questions");
    };
    let of: Vec<String> = asked
        .iter()
        .map(|e| said(&object(Some(e)).get("of").cloned().unwrap()))
        .collect();
    assert_eq!(of, [said(&json("[0]")), said(&json("[1]"))]);
    let before =
        json(r#"{"asked":[{"ref":"u:0","of":[0],"kind":"chart","test":"A","exact":true}]}"#);
    let Some(Value::Array(asked)) = object(Some(&before)).get("asked").cloned() else {
        panic!("no questions");
    };
    assert!(units::outdated(&asked));
    assert_eq!(
        said(&units::recheck(&before, &data, &Value::Null)),
        said(&json(r#"{"asked":[]}"#))
    );
}

/// A series of one result
fn one(name: &str, unit: &str) -> String {
    format!(r#"{{"name":"{name}","unit":"{unit}","pts":[["2026-01-01",1]]}}"#)
}

fn upload(series: impl IntoIterator<Item = String>) -> Value {
    let series: Vec<String> = series.into_iter().collect();
    json(&format!(r#"{{"labs":[{}]}}"#, series.join(",")))
}

/// A profile that charts `series`, each saved by one import
fn charting(series: impl IntoIterator<Item = String>) -> Rows {
    let bodies = series.into_iter().map(|s| SeriesBody { body: json(&s) });
    let bodies = Bodies {
        series: bodies.collect(),
        ..Bodies::default()
    };
    let rows = (1..).zip(&bodies.series).map(|(id, _)| SeriesRow {
        id,
        profile_id: 1,
        import_id: 1,
        key_hash: None,
    });
    Rows {
        series: rows.collect(),
        bodies: Some(bodies),
        ..Rows::default()
    }
}

fn planned(rows: &Rows, data: &Value) -> Result<Vec<Object>, String> {
    let world = a_world()?;
    let filing = labs::Filing::default();
    let plan = labs::plan(rows, &filing, "csv", data, &[], &world.ctx());
    let plan = plan.map_err(|e| e.to_string())?;
    let listed = array(object(Some(&plan)).get("listed"));
    Ok(listed.iter().map(|e| object(Some(e))).collect())
}

/// A long name beside others of the same letters
fn long(at: usize) -> String {
    format!("{} {at:03}", "Zorbin quixotin ".repeat(11))
}

#[test]
fn names_past_what_is_looked_for_are_listed_without_a_suggestion() {
    let rows = charting((0..200).map(|i| one(&long(i), "mg/dL")));
    let data = upload((200..300).map(|i| one(&long(i), "mg/dL")));
    let listed = planned(&rows, &data).unwrap();
    assert_eq!(listed.len(), 100);
    let suggested = |e: &Object| !array(e.get("suggestions")).is_empty();
    let unsearched = |e: &Object| e.get("unsearched") == Some(&Value::Bool(true));
    let looked = listed.iter().take_while(|e| suggested(e)).count();
    assert!(looked > 30 && looked < 90, "{looked}");
    assert!(listed.iter().take(looked).all(|e| !unsearched(e)));
    let past = listed.iter().skip(looked);
    assert!(past.clone().all(|e| unsearched(e) && !suggested(e)));
}

#[test]
fn an_export_uploaded_again_is_planned_however_much_it_holds() {
    let series = || (0..1_400).map(|i| one(&format!("Made {i}"), "mg/dL"));
    let listed = planned(&charting(series()), &upload(series())).unwrap();
    assert!(listed.is_empty(), "{}", listed.len());
}

/// What a profile holds after `imports` of each of `tests`, a series an import, and its own export sent back
fn exported(imports: usize, tests: &[&str]) -> (Rows, Value, Vec<String>) {
    let header = |(j, test): (usize, &&str)| {
        format!(r#"{{"name":"{test}","unit":"mg/dL","key":"name:test{j}""#)
    };
    let headers: Vec<String> = tests.iter().enumerate().map(header).collect();
    let stored = (0..imports).flat_map(|_| headers.iter().map(|h| format!("{h}}}")));
    let mut rows = charting(stored);
    let width = tests.len().max(1);
    for (at, series) in rows.series.iter_mut().enumerate() {
        series.import_id = i64::try_from(at / width + 1).unwrap_or_default();
    }
    let result = r#""pts":[["2026-01-04",5,null,null,"","5"]]}"#;
    let sent = (0..imports).flat_map(|_| headers.iter().map(|h| format!("{h},{result}")));
    let have = headers.iter().map(|h| format!("{h},{result}")).collect();
    (rows, upload(sent), have)
}

#[test]
fn a_profiles_own_export_sent_back_is_answered() {
    let thirty: Vec<String> = (0..28).map(|j| format!("Madeium {j}")).collect();
    let mut thirty: Vec<&str> = thirty.iter().map(String::as_str).collect();
    // two that only their specimen tells apart
    thirty.extend(["Glucose", "Glucose (urine)"]);
    for (imports, tests) in [(1_000, vec!["Madeium"]), (2_000, thirty)] {
        let (rows, data, have) = exported(imports, &tests);
        let listed = planned(&rows, &data).unwrap();
        assert!(listed.is_empty(), "{imports}: {}", listed.len());
        let world = a_world().unwrap();
        assert_eq!(asked_of(&world, &rows, &data, &have), Ok(0), "{imports}");
    }
}

#[test]
fn a_name_an_upload_repeats_is_looked_for_once() {
    let rows = charting((0..200).map(|i| one(&long(i), "mg/dL")));
    let data = upload((0..1_000).map(|_| one(&long(500), "mg/dL")));
    let listed = planned(&rows, &data).unwrap();
    assert_eq!(listed.len(), 1_000);
    let first = listed[0].get("suggestions").cloned().unwrap();
    assert!(!array(Some(&first)).is_empty());
    assert!(listed.iter().all(|e| {
        e.get("unsearched").is_none() && e.get("suggestions").map(said) == Some(said(&first))
    }));
}

fn asked_of(
    world: &World,
    rows: &Rows,
    data: &Value,
    have: &[String],
) -> Result<usize, LogicError> {
    let read = |s: &String| Series::read(object(Some(&json(s))), &mut Unread::default());
    let have: Vec<Series> = have.iter().map(read).collect();
    let plan = json(r#"{"listed":[],"auto":{},"ids":{},"targets":[]}"#);
    let filing = labs::Filing::default();
    let (_, unit) = units::plan(rows, &filing, data, &plan, &have, false, &world.ctx())?;
    Ok(array(object(Some(&unit)).get("asked")).len())
}

/// `count` tests charted in mg/dL and uploaded in another unit, each offered the hundred long names in that unit
fn offered(world: &World, count: usize) -> Result<usize, LogicError> {
    let name = "Made ".repeat(700);
    let others = (0..100).map(|i| one(&format!("{name}{i}"), "zz"));
    let charts = (0..count).map(|i| one(&format!("Test {i}"), "mg/dL"));
    let have: Vec<String> = charts.chain(others).collect();
    let data = upload((0..count).map(|i| one(&format!("Test {i}"), "zz")));
    asked_of(world, &Rows::default(), &data, &have)
}

#[test]
fn questions_offering_more_than_a_review_can_hold_are_refused() {
    let world = a_world().unwrap();
    assert_eq!(offered(&world, 5), Ok(5));
    assert_eq!(offered(&world, 90), Err(LogicError::TooMuch(Limit::Review)));
}

/// `count` series named with many brackets
fn bracketed(world: &World, count: usize) -> Result<usize, LogicError> {
    let brackets = " (".repeat(8_000);
    let data = upload((0..count).map(|i| one(&format!("Made {i}{brackets})"), "mg/dL")));
    asked_of(world, &Rows::default(), &data, &[])
}

#[test]
fn brackets_read_past_what_a_review_can_take_are_refused() {
    let world = a_world().unwrap();
    assert_eq!(bracketed(&world, 2), Ok(0));
    assert_eq!(
        bracketed(&world, 7),
        Err(LogicError::TooMuch(Limit::Review))
    );
}

#[test]
fn a_choice_held_for_another_profile_is_not_used() {
    let world = a_world().unwrap();
    let pepper = world.ctx().pepper;
    let case = object(Some(&json(
        r#"{"maps":[["csv","Made name","mg/dL","",null,"Hemoglobin",5]]}"#,
    )));
    let mut rows = rows_of(&case, "maps", pepper);
    let data = upload([one("Made name", "mg/dL")]);
    let matched = |rows: &Rows| planned(rows, &data).unwrap()[0].get("before").cloned();
    assert_ne!(matched(&rows), Some(Value::Null));
    rows.labmaps.iter_mut().for_each(|m| m.profile_id = Some(2));
    assert_eq!(matched(&rows), Some(Value::Null));
}

#[test]
fn data_without_series_gets_an_empty_list_with_something_picked() {
    let data = json(r#"{"events":[]}"#);
    let got = labs::apply(&data, &sent(&[("s:0", Some("X"))]));
    assert_eq!(said(&got), said(&json(r#"{"events":[],"labs":[]}"#)));
}

#[test]
fn a_row_kept_apart_under_its_own_name_takes_no_name_from_the_table() {
    let listed = json(
        r#"[{"ref":"s:0","asked":true},{"ref":"s:1","asked":true},{"ref":"s:2","asked":true},{"ref":"s:3"}]"#,
    );
    let picks = json(
        r#"{"keep":{"s:0":null,"s:1":"Made","s:3":null},"rename":{"s:1":"Made"},"unit":[],"n":2}"#,
    );
    assert_eq!(
        units::stays(&listed, &picks),
        BTreeSet::from(["s:0".to_owned()])
    );
}

const TABLE: &str = include_str!("data/records_review_labs.tsv");

fn array(v: Option<&Value>) -> Vec<Value> {
    match v {
        Some(Value::Array(items)) => items.clone(),
        _ => Vec::new(),
    }
}

fn whole(v: Option<&Value>) -> Option<i64> {
    match v {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn optional(v: Option<&Value>) -> Option<&str> {
    match v {
        Some(Value::Str(s)) => Some(s),
        _ => None,
    }
}

/// A case's rows: profile 1's, and its lab names' matches as `maps` has them
fn rows_of(case: &Object, maps: &str, pepper: &Pepper) -> Rows {
    let mut rows = Rows::default();
    rows.profiles.push(ProfileRow {
        id: 1,
        name: "".into(),
        created: 0,
        linked_build: 0,
        build_mtime: None,
        watch_file: None,
        records_rev: 0,
        settings_seeded: 0,
        uid: None,
    });
    for one in array(case.get("imports")) {
        let one = array(Some(&one));
        rows.imports.push(ImportRow {
            id: whole(one.first()).unwrap_or_default(),
            profile_id: 1,
            at: 0,
            origin: "upload".into(),
            format: text(one.get(1)).into(),
            meta: Value::Null,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        });
    }
    let mut bodies = Bodies::default();
    for one in array(case.get("series")) {
        let one = array(Some(&one));
        rows.series.push(SeriesRow {
            id: whole(one.first()).unwrap_or_default(),
            profile_id: 1,
            import_id: whole(one.get(1)).unwrap_or_default(),
            key_hash: None,
        });
        bodies.series.push(SeriesBody {
            body: one.get(2).cloned().unwrap_or(Value::Null),
        });
    }
    rows.bodies = Some(bodies);
    let mut seen = BTreeSet::new();
    for (at, one) in (1..).zip(array(case.get(maps))) {
        let one = array(Some(&one));
        let [importer, name, unit, code] = [0, 1, 2, 3].map(|i| text(one.get(i)));
        let profile = whole(one.get(4));
        let lookup = marks::lab_map(pepper, importer, name, unit, code, profile);
        if !seen.insert(lookup.clone()) {
            continue;
        }
        let source = [("name", name), ("unit", unit), ("loinc", code)];
        rows.labmaps.push(LabmapRow {
            id: at,
            lookup: lookup.into(),
            importer: importer.into(),
            source: Value::Object(
                source
                    .into_iter()
                    .map(|(k, v)| (k, Value::Str(v.to_owned())))
                    .collect(),
            ),
            target: optional(one.get(5)).map(Into::into),
            created_by: None,
            created_name: "made".into(),
            created: 1,
            changed_by: None,
            changed_name: None,
            changed: None,
            import_id: None,
            used: None,
            checked: whole(one.get(6)),
            profile_id: profile,
        });
    }
    for (at, value) in (1..).zip(array(case.get("changes"))) {
        rows.labmap_changes.push(LabmapChangeRow {
            id: at,
            profile_id: 1,
            series: 1,
            value,
            created_by: None,
            at: 0,
        });
    }
    for (at, one) in (1..).zip(array(case.get("units"))) {
        let one = array(Some(&one));
        let lookup = marks::unit_choice(
            pepper,
            text(one.first()),
            optional(one.get(1)),
            text(one.get(2)),
        );
        let value = [("choice", one.get(3)), ("to_unit", one.get(4))];
        rows.unit_choices.push(UnitChoiceRow {
            id: at,
            profile_id: 1,
            lookup: lookup.into(),
            value: Value::Object(
                value
                    .into_iter()
                    .map(|(k, v)| (k, v.cloned().unwrap_or(Value::Null)))
                    .collect(),
            ),
            import_id: None,
            used: 0,
            created: 1,
            created_by: None,
            changed: None,
            changed_by: None,
        });
    }
    rows
}

/// A lab names' plan with the list's own tests in its targets, the ones with no unit, as their number
fn brief(plan: &Value) -> Value {
    let mut out = object(Some(plan));
    let every = array(out.get("targets"));
    let mut held: Vec<Value> = every
        .iter()
        .filter(|t| !text(object(Some(t)).get("unit")).is_empty())
        .cloned()
        .collect();
    let rest = i64::try_from(every.len() - held.len()).unwrap_or_default();
    held.push(Value::Int(Int::Small(rest)));
    out.insert("targets", Value::Array(held));
    Value::Object(out)
}

/// The matches by their lookups, each `[lookup, importer, source, target, checked]`
fn held(list: Option<&Value>) -> BTreeMap<String, Value> {
    let one = |m: &Value| {
        let m = array(Some(m));
        (text(m.first()).to_owned(), Value::Array(m))
    };
    array(list).iter().map(one).collect()
}

/// A save of `new` over `held`: one remembered wins, but one to check that the new one replaces
fn save(held: &mut BTreeMap<String, Value>, new: Vec<labs::Match>) {
    for m in new {
        let before = held.get(&m.lookup).map(|h| array(Some(h)));
        let checked = before
            .as_ref()
            .map(|h| h.get(4) == Some(&Value::Bool(true)));
        if checked.is_some_and(|checked| checked || !m.replaces_unchecked) {
            continue;
        }
        let source = [("name", m.name), ("unit", m.unit), ("loinc", m.loinc)];
        let row = vec![
            Value::Str(m.lookup.clone()),
            Value::Str(m.importer),
            Value::Object(
                source
                    .into_iter()
                    .map(|(k, v)| (k, Value::Str(v)))
                    .collect(),
            ),
            m.target.map_or(Value::Null, Value::Str),
            Value::Bool(true),
        ];
        held.insert(m.lookup, Value::Array(row));
    }
}

fn strings(set: BTreeSet<String>) -> Value {
    Value::Array(set.into_iter().map(Value::Str).collect())
}

/// What records typed in outside a review are given, by the names the table has for each part
fn typed(
    rows: &Rows,
    filing: &labs::Filing,
    importer: &str,
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<Vec<(&'static str, Value)>, LogicError> {
    let importers = [importer, "fhir"];
    let texts = |items: Vec<Value>| Value::Array(items);
    let whole = |n: i64| Value::Int(Int::Small(n));
    let known: Vec<(String, [String; 3])> = array(object(Some(data)).get("labs"))
        .iter()
        .enumerate()
        .map(|(i, s)| {
            let s = object(Some(s));
            let of = |key| text(s.get(key)).to_owned();
            let code = match of("loinc") {
                code if !code.is_empty() => code,
                _ => of("key")
                    .strip_prefix("loinc:")
                    .unwrap_or_default()
                    .to_owned(),
            };
            let code = pycompat::text::strip(&code).to_owned();
            (format!("s:{i}"), [of("name"), of("unit"), code])
        })
        .collect();
    let matched = labs::matched(rows, &importers, &known, ctx)
        .into_iter()
        .map(|(reference, id, target)| {
            let target = target.map_or(Value::Null, Value::Str);
            texts(vec![Value::Str(reference), whole(id), target])
        })
        .collect();
    let (applied, renamed, ids) = labs::apply_remembered(rows, filing, &importers, data, ctx)?;
    let renamed = renamed
        .into_iter()
        .map(|(a, b)| texts(vec![Value::Str(a), Value::Str(b)]))
        .collect();
    let (kept, kept_ids) = labs::keep_charted(rows, filing, &importers, data, ctx)?;
    let listed = |ids: Vec<i64>| texts(ids.into_iter().map(whole).collect());
    let reported = labs::as_reported(rows, ctx)
        .into_iter()
        .map(|(importer, names)| (importer, texts(names.into_iter().map(Value::Str).collect())))
        .collect();
    Ok(vec![
        ("matched", texts(matched)),
        ("refs", labs::remembered_refs(rows, &importers, data, ctx)),
        (
            "apply_remembered",
            texts(vec![applied, texts(renamed), listed(ids)]),
        ),
        ("keep_charted", texts(vec![kept, listed(kept_ids)])),
        ("as_reported", Value::Object(reported)),
    ])
}

/// What the review makes of a case: each part by the name the table has for it, then the matches remembered and those
/// its unit questions made
type Made = (
    Vec<(&'static str, Value)>,
    Vec<labs::Match>,
    Vec<labs::Match>,
);

fn made(ctx: &Ctx<'_>, case: &Object) -> Result<Made, LogicError> {
    let rows = rows_of(case, "maps", ctx.pepper);
    let data = case.get("data").cloned().unwrap_or(Value::Null);
    let importer = text(case.get("importer"));
    let keep: Vec<String> = array(case.get("keep"))
        .iter()
        .map(|r| text(Some(r)).to_owned())
        .collect();
    let keep: Vec<&str> = keep.iter().map(String::as_str).collect();
    let have: Vec<Series> = array(case.get("have"))
        .iter()
        .map(|s| Series::read(object(Some(s)), &mut Unread::default()))
        .collect();
    let one = case.get("one") == Some(&Value::Bool(true));
    let filing = labs::Filing::default();
    let lab = labs::plan(&rows, &filing, importer, &data, &keep, ctx)?;
    let mut out = typed(&rows, &filing, importer, &data, ctx)?;
    out.push(("lab", brief(&lab)));
    let (lab, unit) = units::plan(&rows, &filing, &data, &lab, &have, one, ctx)?;
    let sent = picked(case.get("sent"));
    let usent = case.get("usent").cloned().unwrap_or(Value::Null);
    let refused =
        |words: String| Value::Object([("refused", Value::Str(words))].into_iter().collect());
    let checked = labs::check_sent(&lab, &sent, ctx);
    let applied = labs::applied(&lab, &sent, ctx);
    let listed = object(Some(&lab))
        .get("listed")
        .cloned()
        .unwrap_or(Value::Null);
    let refs = array(case.get("refs"))
        .iter()
        .map(|r| text(Some(r)).to_owned())
        .collect();
    let public: Vec<Value> = array(object(Some(&unit)).get("asked"))
        .iter()
        .map(|e| {
            let e = object(Some(e));
            let mut p = units::public(&e);
            let of = array(e.get("of"));
            if of.len() > 1 {
                p.insert("of", Value::Array(of));
            }
            Value::Object(p)
        })
        .collect();
    let asked_only = [("asked", Value::Array(public.clone()))];
    let asked_only = Value::Object(asked_only.into_iter().collect());
    let ucheck = units::check_sent(&public, &usent);
    let picks = units::choices(&unit, &usent);
    let remembered = labs::remember(&lab, &sent, &data, importer, 1, ctx);
    let keep = picked(object(Some(&picks)).get("keep"));
    let asked = labs::keep_review(&keep, &data, importer, 1, ctx);
    let answered: BTreeSet<String> = object(Some(&usent))
        .keys()
        .map(|k| k.as_str().to_owned())
        .collect();
    let first = units::unpicked(&public, &answered);
    let first = first.and_then(|e| e.get("ref").cloned());
    let old = case.get("old").cloned().unwrap_or(Value::Null);
    let asked_before = array(object(Some(&old)).get("asked"));
    let mut names: BTreeMap<String, Option<String>> =
        labs::choices(&lab, &sent, ctx).into_iter().collect();
    names.extend(picked(object(Some(&picks)).get("rename")));
    let names: labs::Picked = names.into_iter().collect();
    out.extend([
        ("unit_lab", brief(&lab)),
        (
            "check_sent",
            checked.map_or_else(|e| refused(e.said()), as_object),
        ),
        ("choices", as_object(labs::choices(&lab, &sent, ctx))),
        (
            "applied",
            Value::Array(
                applied
                    .into_iter()
                    .map(|n| Value::Int(Int::Small(n)))
                    .collect(),
            ),
        ),
        ("elsewhere", strings(units::elsewhere(&listed, &sent))),
        ("without", units::without(&unit, &refs)),
        ("public", Value::Array(public.clone())),
        ("without_public", units::without(&asked_only, &refs)),
        ("ucheck", ucheck.unwrap_or_else(|e| refused(e.to_string()))),
        ("unpicked", first.unwrap_or(Value::Null)),
        ("stays", strings(units::stays(&listed, &picks))),
        ("outdated", Value::Bool(units::outdated(&asked_before))),
        ("urecheck", units::recheck(&old, &data, &lab)),
        ("named", labs::apply(&data, &names)),
        ("uchoices", picks),
        ("unit", unit),
    ]);
    let later = rows_of(case, "maps2", ctx.pepper);
    out.push(("recheck", brief(&labs::recheck(&lab, &later, ctx))));
    Ok((out, remembered, asked))
}

#[test]
fn the_review_is_as_python_makes_it() {
    let world = a_world().unwrap();
    let ctx = world.ctx();
    let (mut cases, mut asked) = (0, 0);
    for line in TABLE.lines() {
        let mut parts = line.split('\t').skip(1);
        let case = object(Some(&json(parts.next().unwrap_or_default())));
        let python = object(Some(&json(parts.next().unwrap_or_default())));
        let (got, remembered, unit_made) = made(&ctx, &case).unwrap();
        for (what, got) in &got {
            let want = python.get(what).cloned().unwrap_or(Value::Null);
            assert_eq!(said(got), said(&want), "case {cases}: {what}");
        }
        // the matches saved, from those held before
        let saved = array(python.get("saved"));
        let mut after = held(saved.first());
        save(&mut after, remembered);
        save(&mut after, unit_made);
        let want = held(saved.get(1));
        assert_eq!(
            said(&Value::Array(after.into_values().collect())),
            said(&Value::Array(want.into_values().collect())),
            "case {cases}: saved"
        );
        if !array(object(python.get("unit")).get("asked")).is_empty() {
            asked += 1;
        }
        cases += 1;
    }
    assert!(cases > 25 && asked > 15, "{cases} {asked}");
}
