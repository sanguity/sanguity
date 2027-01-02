//! The duplicates of an upload under review and what the review page is told of them, against the recordings of 0.4.2's
//! reviews

mod common;

use common::canon;
use common::recorded::{World, cases, is_summarised, world};
use pycompat::json::{Object, Value};
use records::assemble::{Mode, assemble};
use records::error::Table;
use records::review::plan::{self, Dups, Store};
use records::review::{labs, units};
use records::snapshot::records::{Records, Series};
use records::snapshot::rows::{
    Bodies, EventBody, EventRow, ImportRow, ResultBody, ResultRow, Rows, SeriesBody, SeriesRow,
};
use records::snapshot::unread::Unread;
use records::{Limit, LogicError};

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

fn list(v: Option<&Value>) -> Vec<Value> {
    match v {
        Some(Value::Array(items)) => items.clone(),
        _ => Vec::new(),
    }
}

/// A recorded review: the rows as they were then, and what was given, answered and made
struct Review {
    at: String,
    layer: Value,
    parsed: Object,
    answers: Object,
    plan: Object,
}

impl Review {
    fn importer(&self) -> &str {
        text(self.parsed.get("importer"))
    }

    fn data(&self) -> Value {
        self.parsed.get("data").cloned().unwrap_or(Value::Null)
    }

    /// The upload has a watch's data, which is counted apart
    fn watched(&self) -> bool {
        !matches!(self.parsed.get("watch"), None | Some(Value::Null))
    }
}

/// Each recorded review of each case, given to `check`
fn reviews(mut check: impl FnMut(&World, &Review)) -> Result<(), String> {
    for case in cases("matching").map_err(|e| e.to_string())? {
        let layer = case.value("matching")?;
        if is_summarised(&layer) {
            continue;
        }
        let Value::Array(layer) = layer else { continue };
        let world = world(&case)?;
        for (n, held) in layer.into_iter().enumerate() {
            let held = object(Some(&held));
            let review = Review {
                at: format!("{} review {n}", case.id),
                layer: held.get("rows").cloned().unwrap_or(Value::Null),
                parsed: object(held.get("parsed")),
                answers: object(held.get("answers")),
                plan: object(held.get("plan")),
            };
            check(&world, &review);
        }
    }
    Ok(())
}

/// The profile's records as they stood when the review was made
fn assembled(world: &World, review: &Review) -> Result<Records, String> {
    let mut rows = Rows::read(review.layer.clone()).map_err(|e| e.to_string())?;
    let bodies = rows.take_bodies().map_err(|e| e.to_string())?;
    let rev = |table: Table, id: i64| format!("{}{id}", table.0);
    let put = assemble(bodies, &rows, &world.ctx(), Mode::Shown, &rev);
    let put = put.map_err(|e| e.to_string())?;
    Ok(put.map(|a| (**a.records()).clone()).unwrap_or_default())
}

fn composed(world: &World, review: &Review) -> Option<Result<plan::Composed, String>> {
    let names = review.plan.get("labs")?;
    let asked = review.plan.get("units").cloned().unwrap_or(Value::Null);
    let made = || {
        let rows = Rows::read(review.layer.clone()).map_err(|e| e.to_string())?;
        let ctx = world.ctx();
        let store = Store::new(&rows, &ctx).map_err(|e| e.to_string())?;
        let records = assembled(world, review)?;
        plan::compose(
            &store,
            &records,
            review.importer(),
            &review.data(),
            names,
            &asked,
        )
        .map_err(|e| e.to_string())
    };
    Some(made())
}

#[test]
fn matching_as_recorded() {
    let (mut compared, mut found, mut possible) = (0, 0, 0);
    reviews(|world, review| {
        let Some(held @ Value::Object(_)) = review.plan.get("find") else {
            return;
        };
        let Some(got) = composed(world, review) else {
            return;
        };
        let got = got.unwrap();
        assert_eq!(
            canon::dumps(&got.dups.value()),
            canon::dumps(held),
            "{}",
            review.at
        );
        if let Some(held @ Value::Array(items)) = review.plan.get("possible") {
            let mine = Value::Array(got.possible.clone());
            assert_eq!(canon::dumps(&mine), canon::dumps(held), "{}", review.at);
            possible += items.len();
        }
        compared += 1;
        found += got.dups.events.len();
    })
    .unwrap();
    assert!(
        compared > 50 && found > 0 && possible > 0,
        "{compared} {found} {possible}"
    );
}

#[test]
fn review_as_recorded() {
    let mut compared = 0;
    reviews(|world, review| {
        let Some(Value::Object(held)) = review.plan.get("report") else {
            return;
        };
        let Some(got) = composed(world, review) else {
            return;
        };
        let got = got.unwrap().report;
        let counted = ["counts", "range", "new", "duplicates"];
        for key in counted {
            assert!(got.get(key).is_some(), "{} {key}", review.at);
        }
        // Not compared, as `compose` leaves them to the caller: of a watched upload its counts, range, new and
        // duplicates; `restores`, `corrects`, `med_changes`, `schedules`, `phone`, `people` and the stamps, none of
        // which the report holds; and of an export `new`, as its corrections and journal make a review new of themselves
        let restores = held.get("restores").is_some();
        for (key, value) in got.iter() {
            let key = key.as_str();
            if review.watched() && counted.contains(&key) || restores && key == "new" {
                continue;
            }
            let wanted = held.get(key).cloned().unwrap_or(Value::Null);
            assert_eq!(
                canon::dumps(value),
                canon::dumps(&wanted),
                "{} {key}",
                review.at
            );
        }
        compared += 1;
    })
    .unwrap();
    assert!(compared > 50, "{compared}");
}

#[test]
fn what_is_ticked_is_as_recorded() {
    let mut compared = 0;
    reviews(|world, review| {
        let saved = object(review.plan.get("saved"));
        let (Some(held @ Value::Object(_)), Some(refs)) =
            (saved.get("find"), review.answers.get("keep"))
        else {
            return;
        };
        let refs = list(Some(refs));
        let refs: Vec<&str> = refs.iter().map(|r| text(Some(r))).collect();
        let Some(got) = composed(world, review) else {
            return;
        };
        let got = got.unwrap();
        let rows = Rows::read(review.layer.clone()).unwrap();
        let ctx = world.ctx();
        let store = Store::new(&rows, &ctx).unwrap();
        let kept = plan::keep(&store, &got.data, &got.dups, &refs);
        assert_eq!(
            canon::dumps(&kept.value()),
            canon::dumps(held),
            "{}",
            review.at
        );
        compared += 1;
    })
    .unwrap();
    assert!(compared > 0, "{compared}");
}

// ---------------------------------------------------------------- made profiles

fn a_world() -> Result<World, String> {
    world(&common::recorded::case("server/made/person"))
}

fn json(text: &str) -> Value {
    // a text that reads as none shows in what is made of it
    common::recorded::parsed(text).unwrap_or_else(|e| Value::Str(format!("not JSON: {e}")))
}

fn an_import(id: i64, meta: Object) -> ImportRow {
    ImportRow {
        id,
        profile_id: 1,
        at: 1_767_225_600,
        origin: "upload".into(),
        format: "fhir".into(),
        meta: Value::Object(meta),
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: None,
    }
}

fn an_event(id: i64, import_id: i64) -> EventRow {
    EventRow {
        id,
        profile_id: 1,
        import_id,
        cost_seq: None,
        key_hash: None,
    }
}

/// A result of its own series, both numbered `id`
fn a_result(
    rows: &mut Rows,
    bodies: &mut Bodies,
    (id, import_id): (i64, i64),
    header: &Value,
    point: &Value,
) {
    rows.series.push(SeriesRow {
        id,
        profile_id: 1,
        import_id,
        key_hash: None,
    });
    bodies.series.push(SeriesBody {
        body: header.clone(),
    });
    rows.results.push(ResultRow {
        id,
        profile_id: 1,
        import_id,
        series_id: id,
    });
    bodies.results.push(ResultBody {
        body: point.clone(),
    });
}

/// A profile that has saved `data` from one import of the importer "fhir"
fn saved(data: &Value) -> Rows {
    let data = object(Some(data));
    let details = object(data.get("details"));
    let mut rows = Rows::default();
    let mut bodies = rows.take_bodies().unwrap_or_default();
    let mut meta = Object::new();
    for (key, value) in data.iter() {
        if !["events", "details", "labs", "costs"].contains(&key.as_str()) {
            meta.insert(key.as_str().to_owned(), value.clone());
        }
    }
    rows.imports.push(an_import(1, meta));
    for (id, event) in (100..).zip(list(data.get("events"))) {
        let event = object(Some(&event));
        let detail = details.get(text(event.get("id"))).cloned();
        rows.events.push(an_event(id, 1));
        bodies.events.push(EventBody {
            body: Value::Object(event),
            detail,
            cost: None,
        });
    }
    let mut result = 1000;
    for (id, series) in (500..).zip(list(data.get("labs"))) {
        let mut series = object(Some(&series));
        for point in list(series.remove("pts").as_ref()) {
            result += 1;
            rows.results.push(ResultRow {
                id: result,
                profile_id: 1,
                import_id: 1,
                series_id: id,
            });
            bodies.results.push(ResultBody { body: point });
        }
        rows.series.push(SeriesRow {
            id,
            profile_id: 1,
            import_id: 1,
            key_hash: None,
        });
        bodies.series.push(SeriesBody {
            body: Value::Object(series),
        });
    }
    rows.bodies = Some(bodies);
    rows
}

fn found(rows: &Rows, data: &Value) -> Result<(Value, Dups), LogicError> {
    let world = a_world().map_err(|_| LogicError::Taken)?;
    let ctx = world.ctx();
    let store = Store::new(rows, &ctx)?;
    let mut data = data.clone();
    let dups = plan::find(&store, "fhir", &mut data, None, None)?;
    Ok((data, dups))
}

const FILE: &str = r#"{
  "events": [
    {"id":"m1","k":"med","t":"2026-01-02","title":"Madeofin","key":"fhir:MedicationStatement/a"},
    {"id":"v1","k":"visit","t":"2026-01-03","title":"Check"},
    {"id":"i1","k":"labitem","t":"2026-01-04","title":"Madeium","key":"fhir:Observation/b"},
    {"id":"d1","k":"lab","t":"2026-01-04","title":"1 lab result · Madeium","key":"fhir:labday:2026-01-04"}
  ],
  "details": {
    "i1": {"type":"result","rows":[["Madeium","5","mmol/L","3-6",""]]},
    "d1": {"type":"labday","ids":["i1"]}
  },
  "labs": [{"name":"Madeium","unit":"mmol/L","key":"name:madeium",
            "pts":[["2026-01-04",5,3,6,"","5"]],"txt":[["2026-01-05","Trace"]]}],
  "problems": [{"name":"Made cough","type":"Problem"}]
}"#;

#[test]
fn the_same_file_again_brings_nothing() {
    let file = json(FILE);
    let (data, dups) = found(&saved(&file), &file).unwrap();
    assert_eq!(dups.events.len(), 4);
    assert_eq!(plan::updates(&dups) + plan::changes(&dups), 0);
    let trimmed = plan::trim(&data, &dups);
    assert!(!plan::adds_anything(&trimmed), "{}", canon::dumps(&trimmed));
    // a profile with nothing yet takes it whole
    let (data, dups) = found(&saved(&json("{}")), &file).unwrap();
    assert!(dups.events.is_empty() && plan::adds_anything(&plan::trim(&data, &dups)));
}

#[test]
fn a_repeat_inside_one_file_is_counted_in_its_order() {
    let here = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"Madeofin","key":"fhir:MedicationStatement/a"}]}"#,
    );
    // two records of one key: the one that says what the one here does is it, the other is added beside it
    for order in [["same", "other"], ["other", "same"]] {
        let events: Vec<String> = order
            .iter()
            .map(|id| {
                let title = if *id == "same" { "Madeofin" } else { "Otherin" };
                format!(
                    r#"{{"id":"{id}","k":"med","t":"2026-01-02","title":"{title}","key":"fhir:MedicationStatement/a"}}"#
                )
            })
            .collect();
        let file = json(&format!(r#"{{"events":[{}]}}"#, events.join(",")));
        let (_, dups) = found(&saved(&here), &file).unwrap();
        assert_eq!(dups.events.iter().collect::<Vec<_>>(), ["same"]);
        assert!(dups.changed.events.is_empty());
    }
    // the same one twice, saying the same, is here twice over, and is one change
    let file = json(
        r#"{"events":[{"id":"x","k":"med","t":"2026-01-02","title":"Madeofin","sub":"New","key":"ccda:1^a"},
                      {"id":"y","k":"med","t":"2026-01-02","title":"Madeofin","sub":"New","key":"ccda:1^a"}]}"#,
    );
    let here = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"Madeofin","key":"ccda:1^a"}]}"#,
    );
    let (_, dups) = found(&saved(&here), &file).unwrap();
    assert_eq!(dups.events.len(), 2);
    assert_eq!(dups.changed.events.iter().collect::<Vec<_>>(), ["x"]);
}

#[test]
fn a_corrected_record_keeps_its_correction() {
    let world = a_world().unwrap();
    let file = json(FILE);
    let mut rows = saved(&file);
    // the title here was corrected by hand: corrections are kept apart from what was imported
    rows.edits.push(records::snapshot::rows::EditRow {
        id: 1,
        profile_id: 1,
        target: "event".into(),
        target_key: "fhir:MedicationStatement/a".into(),
        action: "edit".into(),
        other: None,
        other_key: None,
        value: Some(json(r#"{"title":"Madeofin forte"}"#)),
        created_by: None,
        at: 1,
    });
    let ctx = world.ctx();
    let store = Store::new(&rows, &ctx).unwrap();
    let mut data = file.clone();
    let dups = plan::find(&store, "fhir", &mut data, None, None).unwrap();
    assert!(dups.events.contains("m1") && dups.changed.events.is_empty());
    // and one its source changed is said, and can be left as it is
    let Value::Object(mut changed) = file else {
        return;
    };
    let mut events = list(changed.get("events"));
    if let Some(Value::Object(med)) = events.first_mut() {
        med.insert("title", Value::Str("Madeofin XR".to_owned()));
        med.insert("ver", json(r#"{"at":"2027-01-01"}"#));
    }
    changed.insert("events", Value::Array(events));
    let mut data = Value::Object(changed);
    let dups = plan::find(&store, "fhir", &mut data, None, None).unwrap();
    assert_eq!(plan::changes(&dups), 0, "a plain id no server names");
}

#[test]
fn a_record_its_source_changes_is_updated_unless_left_out() {
    let here = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"Madeofin","sub":"Active",
             "key":"fhir:MedicationStatement/a","ver":{"server":"http://made.test/r4"}}],
            "problems":[{"key":"ccda:1^2","name":"Made cough","status":"Active","note":"dry"}]}"#,
    );
    let file = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"Madeofin","sub":"Stopped",
             "key":"fhir:MedicationStatement/a","ver":{"server":"http://made.test/r4/"}}],
            "problems":[{"key":"ccda:1^2","name":"Made cough","status":"Resolved","note":""}]}"#,
    );
    let rows = saved(&here);
    let (data, dups) = found(&rows, &file).unwrap();
    assert_eq!(plan::changes(&dups), 2);
    let entry = dups.changed.entries.get(&("problems".to_owned(), 0));
    let entry = object(entry.map(|e| &e.entry));
    // a field the upload sends empty keeps what's here
    assert_eq!(text(entry.get("note")), "dry");
    let world = a_world().unwrap();
    let ctx = world.ctx();
    let store = Store::new(&rows, &ctx).unwrap();
    let kept = plan::keep(&store, &data, &dups, &["x:a", "x:problems#0"]);
    assert_eq!(plan::changes(&kept), 0);
    assert!(kept.events.contains("a"));
    // what is held here by that one import
    let held = plan::held_by(&store, &data, &kept);
    let of = held.get(&1).unwrap();
    assert_eq!(
        (of.get("records"), of.get("problems")),
        (Some(&1), Some(&1))
    );
    // the note on what an upload withdraws
    let gone = json(
        r#"[{"key":"fhir:MedicationStatement/a","what":["madeofin"]},{"key":"fhir:MedicationStatement/z"},7]"#,
    );
    let note = plan::withdrawn(&store, &gone).unwrap().unwrap();
    assert!(
        note.starts_with("1 record already here is marked")
            && note.contains("Madeofin (2026-01-02)"),
        "{note}"
    );
    assert_eq!(plan::withdrawn(&store, &Value::Null).unwrap(), None);
}

#[test]
fn a_key_another_source_has_names_its_source() {
    let here = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"A","key":"fhir:Medication/1","ver":{"server":"http://one.test"}}]}"#,
    );
    let file = json(
        r#"{"events":[{"id":"b","k":"med","t":"2026-01-02","title":"A","key":"fhir:Medication/1","ver":{"server":"http://two.test"}}]}"#,
    );
    let (data, dups) = found(&saved(&here), &file).unwrap();
    assert!(dups.events.is_empty());
    let first = list(object(Some(&data)).get("events"));
    let first = object(first.first());
    assert_eq!(text(first.get("key")), "fhir:http://two.test|Medication/1");
}

#[test]
fn records_say_when_the_export_was_made() {
    let mut data =
        json(r#"{"events":[{"key":"x:1"},{"key":"x:labday:2026-01-01"},{"k":"lab","key":"x:2"}]}"#);
    plan::dated(&mut data, Some("2026-02-03"));
    let wanted = json(
        r#"{"events":[{"key":"x:1","ver":{"of":"2026-02-03"}},{"key":"x:labday:2026-01-01"},{"k":"lab","key":"x:2"}]}"#,
    );
    assert_eq!(canon::dumps(&data), canon::dumps(&wanted));
}

#[test]
fn many_records_of_one_day_and_name_are_held_to_a_limit() {
    // 2,100 results of one report and time, each amended and each from another source than any here: every one would
    // be looked at against every one here, more looks than are taken
    let file = |server: &str, from: usize| {
        let mut events = Vec::new();
        let mut details = Vec::new();
        let mut points = Vec::new();
        for i in 0..2100 {
            let value = from + i;
            events.push(format!(
                r#"{{"id":"i{i}","k":"labitem","t":"2026-01-04","key":"x:s|report","ver":{{"server":"{server}{i}"}}}}"#
            ));
            details.push(format!(
                r#""i{i}":{{"type":"result","rows":[["Madeium","{value}","","",""]]}}"#
            ));
            points.push(format!(r#"["2026-01-04",{value},null,null,"","{value}"]"#));
        }
        json(&format!(
            r#"{{"events":[{}],"details":{{{}}},"labs":[{{"name":"Madeium","key":"name:madeium","pts":[{}]}}]}}"#,
            events.join(","),
            details.join(","),
            points.join(",")
        ))
    };
    let rows = saved(&file("http://here.test/", 0));
    let got = found(&rows, &file("http://there.test/", 10_000));
    assert_eq!(got.map(|_| ()), Err(LogicError::TooMuch(Limit::Review)));
}

#[test]
fn a_record_held_under_a_key_naming_its_source_is_that_record() {
    let here = json(
        r#"{"events":[{"id":"a","k":"med","t":"2026-01-02","title":"A","key":"fhir:http://one.test|Medication/1"}]}"#,
    );
    let file = json(
        r#"{"events":[{"id":"b","k":"med","t":"2026-01-02","title":"A","key":"fhir:Medication/1","ver":{"server":"http://one.test"}}]}"#,
    );
    let rows = saved(&here);
    let (_, dups) = found(&rows, &file).unwrap();
    assert!(dups.events.contains("b"));
    // the keys given are given to the same records of another set of them
    let world = a_world().unwrap();
    let ctx = world.ctx();
    let store = Store::new(&rows, &ctx).unwrap();
    let mut whole = file.clone();
    let keys = plan::own_keys(&store, &mut whole, None).unwrap();
    let mut some = file.clone();
    plan::named(&mut some, &keys);
    assert_eq!(canon::dumps(&some), canon::dumps(&whole));
    assert_ne!(canon::dumps(&some), canon::dumps(&file));
    // rows held against a whole set keep the keys they came with
    let mut data = file.clone();
    plan::find(&store, "fhir", &mut data, Some(&file), None).unwrap();
    assert_eq!(canon::dumps(&data), canon::dumps(&file));
}

#[test]
fn a_series_with_nothing_in_it_is_here_already() {
    let file =
        json(r#"{"labs":[{"name":"Madeium","unit":"mmol/L","key":"name:madeium","pts":[]}]}"#);
    let (data, dups) = found(&saved(&file), &file).unwrap();
    assert!(dups.series.contains(&0));
    assert!(!plan::adds_anything(&plan::trim(&data, &dups)));
}

#[test]
fn a_copy_with_no_row_is_kept_for_a_vital_only() {
    for (panel, kept) in [("Vitals", true), ("Blood", false)] {
        let file = |range: &str| {
            json(&format!(
                r#"{{"labs":[{{"name":"Madeium","unit":"bpm","panel":"{panel}","key":"name:madeium",
                    "pts":[["2026-01-04",70,{range},"","70"]]}}]}}"#
            ))
        };
        let (_, dups) = found(&saved(&file("null,null")), &file("60,90")).unwrap();
        let copies = dups.copies.get(&0).map_or(0, |c| c.len());
        assert_eq!(copies, usize::from(kept), "{panel}");
    }
}

#[test]
fn a_result_here_is_kept_with_its_row_in_a_new_report() {
    let here = json(
        r#"{"labs":[{"name":"Madeium","unit":"mmol/L","key":"name:madeium","pts":[["2026-01-04",5,null,null,"","5"]]}]}"#,
    );
    let file = json(
        r#"{"events":[{"id":"i1","k":"labitem","t":"2026-01-04","title":"Panel","key":"fhir:Observation/n"}],
            "details":{"i1":{"type":"result","rows":[["Madeium","5","mmol/L","",""],["Otherium","6","mmol/L","",""]]}},
            "labs":[{"name":"Madeium","unit":"mmol/L","key":"name:madeium","pts":[["2026-01-04",5,null,null,"","5"]]},
                    {"name":"Otherium","unit":"mmol/L","key":"name:otherium","pts":[["2026-01-04",6,null,null,"","6"]]}]}"#,
    );
    let (_, dups) = found(&saved(&here), &file).unwrap();
    assert!(dups.copies.get(&0).is_some_and(|c| c.contains(&0)));
    let brings = dups.brings.get(&0).and_then(|b| b.get(&0));
    assert_eq!(brings, Some(&"row"));
}

#[test]
fn what_is_saved_keeps_the_rows_and_days_that_are_left() {
    let file = json(
        r#"{"events":[{"id":"i1","k":"labitem","t":"2026-01-04","title":"Madeium"},
                      {"id":"i2","k":"labitem","t":"2026-01-04","title":"Otherium"},
                      {"id":"i3","k":"labitem","t":"2026-01-04","title":"Panel"},
                      {"id":"d1","k":"lab","t":"2026-01-04","title":"3 lab results"}],
            "details":{"i1":{"type":"result","rows":[["Madeium","5","","",""]]},
                       "i2":{"type":"result","rows":[["Otherium","6","","",""]]},
                       "i3":{"type":"result","rows":[["A","1","","",""],["B","2","","",""]]},
                       "d1":{"type":"labday","ids":["i1","i2","i3"]}}}"#,
    );
    let mut dups = Dups::default();
    dups.events.insert("i1".to_owned());
    dups.rows.insert("i3".to_owned(), [1].into_iter().collect());
    let trimmed = object(Some(&plan::trim(&file, &dups)));
    let details = object(trimmed.get("details"));
    let rows = list(object(details.get("i3")).get("rows"));
    assert_eq!(rows.len(), 1);
    assert_eq!(text(list(rows.first()).first()), "B");
    assert_eq!(list(object(details.get("d1")).get("ids")).len(), 2);
    let events = list(trimmed.get("events"));
    let day = object(events.last());
    assert!(
        text(day.get("title")).starts_with("2 lab results"),
        "{}",
        text(day.get("title"))
    );
}

/// Import `i`'s day
fn day_of(i: usize) -> String {
    format!(
        "{:04}-{:02}-{:02}",
        2010 + i / 336,
        i / 28 % 12 + 1,
        i % 28 + 1
    )
}

/// A profile of `imports` imports, each with one result of each of `tests`, and its own export: a series for each
/// import of each test, with the result events and their lab days
fn history(imports: usize, tests: &[&str]) -> (Rows, Value) {
    let mut rows = Rows::default();
    let mut bodies = rows.take_bodies().unwrap_or_default();
    let (mut events, mut details, mut labs) = (Vec::new(), Object::new(), Vec::new());
    let mut number = 0;
    for i in 0..imports {
        let import = i64::try_from(i + 1).unwrap_or_default();
        rows.imports.push(an_import(import, Object::new()));
        let day = day_of(i);
        let mut ids = Vec::new();
        for (j, test) in tests.iter().enumerate() {
            number += 1;
            let id = i64::from(number);
            let value = 3 + (i + j) % 7;
            let event = json(&format!(
                r#"{{"id":{number},"k":"labitem","t":"{day}","title":"{test}","key":"fhir:Observation/{number}"}}"#
            ));
            let detail = json(&format!(
                r#"{{"type":"result","rows":[["{test}","{value}","mg/dL","",""]]}}"#
            ));
            let header = json(&format!(
                r#"{{"name":"{test}","unit":"mg/dL","key":"name:test{j}"}}"#
            ));
            let point = json(&format!(r#"["{day}",{value},null,null,"","{value}"]"#));
            a_result(&mut rows, &mut bodies, (id, import), &header, &point);
            rows.events.push(an_event(id, import));
            bodies.events.push(EventBody {
                body: event.clone(),
                detail: Some(detail.clone()),
                cost: None,
            });
            events.push(event);
            details.insert(number.to_string(), detail);
            let mut series = object(Some(&header));
            series.insert("pts", Value::Array(vec![point]));
            labs.push(Value::Object(series));
            ids.push(number.to_string());
        }
        number += 1;
        let id = i64::from(number);
        let event = json(&format!(
            r#"{{"id":{number},"k":"lab","t":"{day}","title":"Lab results","key":"fhir:labday:{day}"}}"#
        ));
        let detail = json(&format!(r#"{{"type":"labday","ids":[{}]}}"#, ids.join(",")));
        rows.events.push(an_event(id, import));
        bodies.events.push(EventBody {
            body: event.clone(),
            detail: Some(detail.clone()),
            cost: None,
        });
        events.push(event);
        details.insert(number.to_string(), detail);
    }
    rows.bodies = Some(bodies);
    let mut data = Object::new();
    data.insert("events", Value::Array(events));
    data.insert("details", Value::Object(details));
    data.insert("labs", Value::Array(labs));
    (rows, Value::Object(data))
}

#[test]
fn a_profiles_own_export_sent_again_adds_nothing() {
    let thirty: Vec<String> = (0..28).map(|j| format!("Madeium {j}")).collect();
    let mut thirty: Vec<&str> = thirty.iter().map(String::as_str).collect();
    // two that only their specimen tells apart
    thirty.extend(["Glucose", "Glucose (urine)"]);
    for (imports, tests) in [(1000, vec!["Madeium"]), (2000, thirty)] {
        let (rows, file) = history(imports, &tests);
        let world = a_world().unwrap();
        let ctx = world.ctx();
        let store = Store::new(&rows, &ctx).unwrap();
        // the lab names and the units first, with the saved series read once for both
        let filing = labs::Filing::default();
        let names = labs::plan(&rows, &filing, "sanguity", &file, &[], &ctx).unwrap();
        let have: Vec<Series> = list(object(Some(&file)).get("labs"))
            .iter()
            .map(|s| Series::read(object(Some(s)), &mut Unread::default()))
            .collect();
        let (names, units) =
            units::plan(&rows, &filing, &file, &names, &have, false, &ctx).unwrap();
        assert_eq!(list(object(Some(&names)).get("listed")), [], "{imports}");
        assert_eq!(list(object(Some(&units)).get("asked")), [], "{imports}");
        let mut data = file.clone();
        let dups = plan::find(&store, "sanguity", &mut data, None, None).unwrap();
        assert_eq!(dups.points.len(), imports * tests.len(), "{imports}");
        assert!(dups.points.values().all(|p| p.len() == 1), "{imports}");
        assert!(!plan::adds_anything(&plan::trim(&data, &dups)), "{imports}");
    }
}

#[test]
fn a_profile_with_a_series_that_cannot_be_read_has_one_all_the_same() {
    // lab names are shown closed only to a profile with no series of its own
    let file = json(r#"{"labs":[{"name":"Madeium","pts":[["2026-01-04",5]]}]}"#);
    let names = json(r#"{"listed":[{"ref":"s:0"}]}"#);
    let world = a_world().unwrap();
    let ctx = world.ctx();
    let first = |body: Option<&str>| {
        let mut rows = Rows::default();
        let mut bodies = rows.take_bodies().unwrap_or_default();
        if let Some(body) = body {
            rows.series.push(SeriesRow {
                id: 1,
                profile_id: 1,
                import_id: 1,
                key_hash: None,
            });
            bodies.series.push(SeriesBody { body: json(body) });
        }
        rows.bodies = Some(bodies);
        let store = Store::new(&rows, &ctx).unwrap();
        let records = Records::default();
        let null = Value::Null;
        let made = plan::compose(&store, &records, "fhir", &file, &names, &null).unwrap();
        made.report.get("labs_first").cloned()
    };
    assert_eq!(first(None), Some(Value::Bool(true)));
    assert_eq!(first(Some("7")), Some(Value::Bool(false)));
}

#[test]
fn a_list_whose_own_name_has_a_dot_is_a_list_like_any_other() {
    let mut data = json(
        r#"{"made.list":[{"key":"x:1"}],"made":{"list":[{"key":"x:2"}],"o":[{"key":"x:3"}]}}"#,
    );
    plan::dated(&mut data, Some("2026-02-03"));
    let made = object(Some(&data));
    let dot = list(made.get("made.list"));
    assert!(object(dot.first()).get("ver").is_some());
    let under = list(object(made.get("made")).get("o"));
    assert!(object(under.first()).get("ver").is_some());
}

#[test]
fn a_copy_left_out_after_all_is_a_duplicate_with_no_row() {
    let file = json(
        r#"{"events":[{"id":"i1","k":"labitem","t":"2026-01-04","title":"Madeium","key":"fhir:Observation/n"}],
            "details":{"i1":{"type":"result","rows":[["Madeium","5","mmol/L","",""]]}},
            "labs":[{"name":"Madeium","unit":"mmol/L","key":"name:madeium","pts":[["2026-01-04",5,3,6,"","5"]]}]}"#,
    );
    let here = json(
        r#"{"labs":[{"name":"Madeium","unit":"mmol/L","key":"name:madeium","pts":[["2026-01-04",5,null,null,"","5"]]}]}"#,
    );
    let (_, mut dups) = found(&saved(&here), &file).unwrap();
    assert!(dups.at.get(&0).is_some_and(|at| at.contains_key(&0)));
    plan::leave_out(&mut dups, 0, 0);
    assert!(!dups.at.get(&0).is_some_and(|at| at.contains_key(&0)));
    assert!(!dups.copies.get(&0).is_some_and(|c| c.contains(&0)));
    assert!(dups.points.get(&0).is_some_and(|p| p.contains(&0)));
}
