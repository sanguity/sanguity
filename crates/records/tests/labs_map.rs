//! Lab series filed, grouped, suggested and named, and results' keys, against what 0.4.2 makes of the same
//! (`python3 tools/pycompat_data.py records_lab_names`) and against the recorded steps

mod common;
#[path = "common/steps.rs"]
mod steps;

use common::recorded::{cases, is_summarised, parsed, rows, shelf, world};
use indexmap::IndexMap;
use pycompat::difflib::ratio;
use pycompat::json::{self, Int, Object, Style, Value};
use records::Edition;
use records::keys::marks;
use records::labs::map::{
    Have, Saved, Suggester, carried, even, fits, joined_names, lab_names, names_learned, own_code,
    profile_series, refiled, same_name, saved, series_body, suggest, told_apart, watch_charts,
};
use records::labs::names::LabNames;
use records::labs::panels;
use records::labs::points::{Field, at, key, linked, not_same};
use records::snapshot::ctx::Settings;
use records::snapshot::records::{Records, Series};
use records::snapshot::rows::{
    Bodies, ImportRow, LabmapChangeRow, LabmapRow, ResultRow, Rows, SameResultRow, SeriesBody,
    SeriesRow,
};
use records::snapshot::unread::Unread;
use vault::password::Pepper;

const TABLE: &str = include_str!("data/records_lab_names.tsv");

/// The rows of `name`: their line numbers, arguments and what Python says
fn table(name: &str) -> Vec<(usize, Value, Value)> {
    let rows = TABLE.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = parsed(columns.next()?).ok()?;
        Some((at + 1, args, parsed(columns.next()?).ok()?))
    });
    rows.collect()
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn object(v: &Value) -> Object {
    match v {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn whole(v: &Value) -> i64 {
    match v {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

fn said(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn compact(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

/// The same value whatever order its objects' keys are in
fn sorted(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(v, style)
}

fn named(names: IndexMap<String, String>) -> Value {
    let entries = names.into_iter().map(|(k, v)| (k, Value::Str(v)));
    Value::Object(entries.collect())
}

fn names() -> Option<LabNames> {
    Some(shelf().ok()?.labs)
}

#[test]
fn a_watch_s_charts_are_0_4_2_s() {
    let rows = table("watch");
    let mut got = watch_charts();
    got.sort_unstable();
    got.dedup();
    assert_eq!(
        compact(&Value::Array(got.into_iter().map(said).collect())),
        compact(&rows[0].2)
    );
}

#[test]
fn suggestions_match() {
    let names = names().unwrap();
    let pairs = table("pair");
    assert_eq!(pairs.len(), 3002);
    let mut differ = Vec::new();
    for (line, args, python) in pairs {
        let [a, code, b, unit, series] = list(&args) else {
            panic!("line {line}")
        };
        let (a, code, b, unit) = (text(a), text(code), text(b), text(unit));
        let got = Value::Array(vec![
            said(&even(a)),
            Value::Bool(same_name(a, b)),
            Value::Bool(told_apart(a, b)),
            Value::Float(ratio(&even(a), &even(b))),
            Value::Bool(fits(a, code, Some(b), unit, &names)),
            said(&own_code(&object(series), &names)),
        ]);
        if compact(&got) != compact(&python) {
            differ.push(line);
        }
        assert!(fits(a, code, None, unit, &names));
    }
    differ.truncate(8);
    assert!(differ.is_empty(), "{differ:?}");
}

#[test]
fn series_are_offered_as_python_offers_them() {
    let names = names().unwrap();
    let rows = table("suggest");
    assert_eq!(rows.len(), 602);
    let mut differ = Vec::new();
    for (line, args, python) in rows {
        let [have, series] = list(&args) else {
            panic!("line {line}")
        };
        let have: IndexMap<String, Have> = object(have)
            .iter()
            .map(|(name, held)| {
                let have = Have {
                    unit: text(&list(held)[0]).to_owned(),
                    codes: list(&list(held)[1])
                        .iter()
                        .map(|c| text(c).to_owned())
                        .collect(),
                };
                (name.as_str().to_owned(), have)
            })
            .collect();
        let got = suggest(&object(series), &have, &names)
            .into_iter()
            .map(|s| {
                let entry = [
                    ("name", Value::Str(s.name)),
                    ("unit", Value::Str(s.unit)),
                    ("reason", said(s.reason)),
                    ("sure", Value::Bool(s.sure)),
                ];
                Value::Object(entry.into_iter().collect())
            });
        if compact(&Value::Array(got.collect())) != compact(&python) {
            differ.push(line);
        }
    }
    differ.truncate(8);
    assert!(differ.is_empty(), "{differ:?}");
}

#[test]
fn a_stored_series_is_read_as_python_reads_it() {
    let rows = table("body");
    assert_eq!(rows.len(), 154);
    for (line, args, python) in rows {
        let mut left = 0;
        let got = series_body(list(&args)[0].clone(), Edition::Server, &mut left);
        let got = got.map_or(Value::Null, Value::Object);
        assert_eq!(compact(&got), compact(&list(&python)[0]), "{line}");
        assert_eq!(
            left,
            usize::try_from(whole(&list(&python)[1])).unwrap(),
            "{line}"
        );
    }
}

#[test]
fn series_are_grouped_as_python_groups_them() {
    let names = names().unwrap();
    let rows = table("panels");
    assert_eq!(rows.len(), 300);
    for (line, args, python) in rows {
        let mut labs: Vec<Series> = list(&list(&args)[0])
            .iter()
            .map(|s| Series::read(object(s), &mut Unread::default()))
            .collect();
        let chosen = panels::of(&labs, &names);
        assert_eq!(chosen.len(), labs.len(), "{line}");
        panels::group(&mut labs, &names);
        let got = labs.into_iter().map(|s| Value::Object(s.write()));
        assert_eq!(
            compact(&Value::Array(got.collect())),
            compact(&python),
            "{line}"
        );
    }
}

#[test]
fn labs_are_named_as_python_names_them() {
    let names = names().unwrap();
    let rows = table("names");
    assert_eq!(rows.len(), 201);
    for (line, args, python) in rows {
        let records = Records::read(object(&list(&args)[0]), &mut Unread::default());
        let also: Vec<&str> = list(&args)
            .get(1)
            .map_or_else(Vec::new, |more| list(more).iter().map(text).collect());
        let got = named(lab_names(&records, &names, &also));
        assert_eq!(compact(&got), compact(&python), "{line}");
    }
}

/// A profile's rows from a "filed" line
fn filed_rows(args: &Value) -> Option<Rows> {
    let [series, imports, choices, changes, results] = list(args) else {
        return None;
    };
    let pepper = Pepper::from_bytes(std::array::from_fn(|i| u8::try_from(i + 32).unwrap_or(0)));
    let mut rows = Rows::default();
    let mut bodies = Bodies::default();
    for one in list(series) {
        let [id, import, body] = list(one) else {
            return None;
        };
        rows.series.push(SeriesRow {
            id: whole(id),
            profile_id: 1,
            import_id: whole(import),
            key_hash: None,
        });
        bodies.series.push(SeriesBody { body: body.clone() });
    }
    for one in list(imports) {
        rows.imports.push(ImportRow {
            id: whole(list(one).first()?),
            profile_id: 1,
            at: 0,
            origin: "upload".into(),
            format: text(list(one).get(1)?).into(),
            meta: Value::Null,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        });
    }
    for (id, one) in list(choices).iter().enumerate() {
        let [importer, name, unit, loinc, own, target, checked] = list(one) else {
            return None;
        };
        let profile = (whole(own) == 1).then_some(1);
        let lookup = marks::lab_map(
            &pepper,
            text(importer),
            text(name),
            text(unit),
            text(loinc),
            profile,
        );
        let source = [("name", name), ("unit", unit), ("loinc", loinc)];
        rows.labmaps.push(LabmapRow {
            id: i64::try_from(id).unwrap_or(0) + 1,
            lookup: lookup.into(),
            importer: text(importer).into(),
            source: Value::Object(source.into_iter().map(|(k, v)| (k, v.clone())).collect()),
            target: (*target != Value::Null).then(|| text(target).into()),
            created_by: None,
            created_name: "".into(),
            created: 0,
            changed_by: None,
            changed_name: None,
            changed: None,
            import_id: None,
            used: None,
            checked: (*checked != Value::Null).then(|| whole(checked)),
            profile_id: profile,
        });
    }
    for (id, one) in list(changes).iter().enumerate() {
        rows.labmap_changes.push(LabmapChangeRow {
            id: i64::try_from(id).unwrap_or(0) + 1,
            profile_id: 1,
            series: whole(list(one).first()?),
            value: list(one).get(1)?.clone(),
            created_by: None,
            at: 0,
        });
    }
    for (series, count) in object(results).iter() {
        for _ in 0..whole(count) {
            rows.results.push(ResultRow {
                id: 0,
                profile_id: 1,
                import_id: 1,
                series_id: series.as_str().parse().unwrap_or(0),
            });
        }
    }
    rows.bodies = Some(bodies);
    Some(rows)
}

#[test]
fn series_are_filed_as_python_files_them() {
    let names = names().unwrap();
    let pepper = Pepper::from_bytes(std::array::from_fn(|i| u8::try_from(i + 32).unwrap_or(0)));
    let rows = table("filed");
    assert_eq!(rows.len(), 300);
    let pairs = |map: &std::collections::BTreeMap<i64, String>| {
        let pairs = map
            .iter()
            .map(|(id, name)| Value::Array(vec![int(*id), said(name)]));
        Value::Array(pairs.collect())
    };
    let mut differ = Vec::new();
    for (line, args, python) in rows {
        let mut held = filed_rows(&args).unwrap();
        let bodies = held.take_bodies().unwrap();
        let saved: Vec<Saved> = saved(&held, bodies.series, Edition::Server, &mut 0);
        let filed = refiled(&held, &saved, &names, &pepper);
        let joined = joined_names(&held, &saved, &filed)
            .into_iter()
            .map(|(old, lab)| Value::Array(vec![Value::Str(old), Value::Str(lab)]));
        let have = profile_series(&saved, &filed, &names)
            .into_iter()
            .map(|(name, have)| {
                let mut codes = have.codes;
                codes.sort();
                let codes = Value::Array(codes.into_iter().map(Value::Str).collect());
                Value::Array(vec![Value::Str(name), Value::Str(have.unit), codes])
            });
        let got = Value::Array(vec![
            pairs(&filed.refiled),
            pairs(&filed.joined),
            Value::Array(joined.collect()),
            Value::Array(have.collect()),
        ]);
        if compact(&got) != compact(&python) {
            differ.push(line);
        }
        for (id, name) in &filed.refiled {
            assert!(
                filed
                    .shown(*id)
                    .is_some_and(|shown| filed.joined.contains_key(id) || shown == name)
            );
        }
    }
    let few: Vec<_> = differ.iter().take(8).collect();
    assert!(differ.is_empty(), "{} differ: {few:?}", differ.len());
}

#[test]
fn settings_saved_under_an_old_name_are_carried_to_its_lab() {
    let names = names().unwrap();
    let rows = table("carried");
    assert_eq!(rows.len(), 300);
    for (line, args, python) in rows {
        let [flat, joined] = list(&args) else {
            panic!("line {line}")
        };
        let mut settings = Settings::resolve(&Rows::default(), None, None, Edition::Server);
        for (key, value) in object(flat).iter() {
            settings = settings.with(key.as_str(), value.clone()).unwrap();
        }
        let joined: Vec<(String, String)> = object(joined)
            .iter()
            .map(|(old, lab)| (old.as_str().to_owned(), text(lab).to_owned()))
            .collect();
        let [learned, after] = list(&python) else {
            panic!("line {line}")
        };
        assert_eq!(
            Value::Bool(names_learned(&settings, &names)),
            *learned,
            "{line}"
        );
        let settings = carried(settings, &joined);
        for (key, value) in object(after).iter() {
            let got = settings.get(key.as_str()).unwrap_or(&Value::Null);
            assert_eq!(sorted(got), sorted(value), "{line} {}", key.as_str());
        }
    }
}

#[test]
fn a_lab_is_in_the_panel_the_list_names_for_any_spelling_of_it() {
    let names = names().unwrap();
    for (name, panel) in [
        ("ALT", "Liver"),
        (" alt (sgpt) ", "Liver"),
        ("Made Up Test", ""),
        ("  ", ""),
    ] {
        let mut held = Object::new();
        held.insert("name", said(name));
        let series = Series::read(held, &mut Unread::default());
        let got = panels::of(&[series], &names);
        assert_eq!(got, [Some(panel.into())], "{name}");
    }
}

#[test]
fn a_code_lent_by_the_name_without_its_bracket_is_kept_only_for_the_series_unit() {
    let names = names().unwrap();
    for (name, unit, code) in [
        ("Creatinine (umol/L)", "umol/L", "2160-0"),
        ("Creatinine (umol/L)", "mg/dL", ""),
        ("Creatinine ()", "", ""),
    ] {
        let mut held = Object::new();
        held.insert("name", said(name));
        held.insert("unit", said(unit));
        held.insert("key", said("loinc:2160-0"));
        assert_eq!(own_code(&held, &names), code, "{name} {unit}");
    }
}

#[test]
fn blood_before_cells_names_the_cells() {
    assert!(same_name("White blood cells", "White cells"));
}

#[test]
fn a_profile_s_own_choice_comes_before_the_one_for_every_profile() {
    let names = names().unwrap();
    let pepper = Pepper::from_bytes(std::array::from_fn(|i| u8::try_from(i + 32).unwrap_or(0)));
    // the choice for every profile, then the profile's own: 0.4.2 reads the profile's own first
    for (every, own, joined) in [("null", r#""ALT""#, 1), (r#""ALT""#, "null", 0)] {
        let args = parsed(&format!(
            r#"[[[1,1,{{"name":"SGPT","unit":"U/L"}}],[2,1,{{"name":"ALT","unit":"U/L"}}]],[[1,"test"]],
            [["test","SGPT","U/L","",0,{every},null],["test","SGPT","U/L","",1,{own},null]],[],{{}}]"#
        ))
        .unwrap();
        let mut held = filed_rows(&args).unwrap();
        let bodies = held.take_bodies().unwrap();
        let saved = saved(&held, bodies.series, Edition::Server, &mut 0);
        let filed = refiled(&held, &saved, &names, &pepper);
        assert_eq!(filed.joined.len(), joined, "{every} {own}");
    }
}

fn charted(tests: &[&str], code: &str) -> IndexMap<String, Have> {
    let have = |name: &&str| {
        let codes = vec![code.to_owned()];
        let unit = "mg".to_owned();
        ((*name).to_owned(), Have { unit, codes })
    };
    tests.iter().map(have).collect()
}

fn offered(name: &str, code: &str, have: &IndexMap<String, Have>) -> Option<Vec<String>> {
    let mut series = Object::new();
    series.insert("name", said(name));
    series.insert("unit", said("mg"));
    series.insert("loinc", said(code));
    let found = suggest(&series, have, &names()?);
    Some(found.into_iter().map(|s| s.name).collect())
}

#[test]
fn tests_of_one_code_are_offered_by_name() {
    let have = charted(&["Zorbine", "Aldrine"], "99999-9");
    let got = offered("Quux", "99999-9", &have).unwrap();
    assert_eq!(got, ["Aldrine", "Zorbine"]);
}

#[test]
fn a_very_long_name_is_not_compared_for_likeness() {
    for (times, count) in [(1, 1), (25, 0)] {
        let stem = "Qzvorbine ".repeat(times);
        let have = charted(&[&format!("{stem}Qzvorbinase")], "");
        let got = offered(&format!("{stem}Qzvorbinose"), "", &have).unwrap();
        assert_eq!(got.len(), count, "{times}");
    }
}

#[test]
fn a_row_filed_in_a_watch_s_chart_is_not_named_as_a_lab() {
    let events = parsed(r#"[{"id":1,"k":"labitem","t":"2026-03-02","title":"Made up"}]"#).unwrap();
    let details = parsed(
        r#"{"1":{"type":"result","rows":[["ZORBINE QUOTA"],["ALDRINE QUOTA"]],"series":["Pulse",null]}}"#,
    )
    .unwrap();
    let mut map = Object::new();
    map.insert("events", events);
    map.insert("details", details);
    map.insert(
        "labs",
        parsed(r#"[{"name":"Pulse","watch":true}]"#).unwrap(),
    );
    let records = Records::read(map, &mut Unread::default());
    let got = lab_names(&records, &names().unwrap(), &[]);
    assert!(
        got.contains_key("ALDRINE QUOTA") && !got.contains_key("ZORBINE QUOTA"),
        "{got:?}"
    );
}

#[test]
fn changes_are_taken_in_the_order_they_were_made() {
    let names = names().unwrap();
    let pepper = Pepper::from_bytes(std::array::from_fn(|i| u8::try_from(i + 32).unwrap_or(0)));
    let args = parsed(
        r#"[[[1,1,{"name":"Made Up"}]],[[1,"test"]],[],
        [[1,{"series":{"1":"First"}}],[1,{"series":{"1":"Last"}}]],{}]"#,
    )
    .unwrap();
    let mut held = filed_rows(&args).unwrap();
    held.labmap_changes.reverse();
    let bodies = held.take_bodies().unwrap();
    let saved = saved(&held, bodies.series, Edition::Server, &mut 0);
    let filed = refiled(&held, &saved, &names, &pepper);
    assert_eq!(filed.refiled.get(&1).map(String::as_str), Some("Last"));
}

/// A case's `step`, and the parts before and after it
fn recorded(step: &str) -> Option<Vec<(common::recorded::Case, Value, Object, Object)>> {
    let all = cases("steps").ok()?.into_iter().filter_map(|case| {
        let held = case.value("steps").ok()?;
        if held == Value::Null || is_summarised(&held) {
            return None;
        }
        object(&held).get(step)?;
        let before = steps::before(&held, step);
        let after = steps::after(&held, step);
        Some((case, held, before, after))
    });
    Some(all.collect())
}

fn canonical(v: &Value) -> String {
    common::canon::dumps(v)
}

#[test]
fn series_as_recorded() {
    let (mut compared, mut moved) = (0, 0);
    for (case, _, before, after) in recorded("series").unwrap() {
        let Some(mut held) = rows(&case).unwrap() else {
            continue;
        };
        let world = world(&case).unwrap();
        let bodies = held.take_bodies().unwrap();
        let saved = saved(&held, bodies.series, case.edition(), &mut 0);
        let got = saved.iter().map(|s| {
            let format = s.format.as_deref().map_or(Value::Null, said);
            Value::Array(vec![
                int(s.id),
                int(s.import),
                format,
                Value::Object(s.body.clone()),
            ])
        });
        let python = before.get("saved").unwrap();
        assert_eq!(
            canonical(&Value::Array(got.collect())),
            canonical(python),
            "{}",
            case.id
        );
        let filed = refiled(&held, &saved, &world.shelf.labs, &world.pepper);
        for (key, got) in [("refiled", &filed.refiled), ("joined", &filed.joined)] {
            let entries = got.iter().map(|(id, name)| (id.to_string(), said(name)));
            let got = Value::Object(entries.collect());
            assert_eq!(
                canonical(&got),
                canonical(after.get(key).unwrap()),
                "{} {key}",
                case.id
            );
            moved += usize::from(*after.get(key).unwrap() != Value::Object(Object::new()));
        }
        compared += 1;
    }
    assert!(compared > 60, "{compared} {moved}");
}

#[test]
fn panels_as_recorded() {
    let names = names().unwrap();
    let (mut compared, mut changed) = (0, 0);
    for (case, _, before, after) in recorded("panels").unwrap() {
        let mut labs: Vec<Series> = list(before.get("labs").unwrap())
            .iter()
            .map(|s| Series::read(object(s), &mut Unread::default()))
            .collect();
        panels::group(&mut labs, &names);
        let got = Value::Array(labs.into_iter().map(|s| Value::Object(s.write())).collect());
        let python = after.get("labs").unwrap();
        assert_eq!(canonical(&got), canonical(python), "{}", case.id);
        changed += usize::from(before.get("labs") != after.get("labs"));
        compared += 1;
    }
    assert!(compared > 60 && changed > 10, "{compared} {changed}");
}

#[test]
fn labnames_as_recorded() {
    let names = names().unwrap();
    let mut compared = 0;
    for (case, _, before, after) in recorded("labnames").unwrap() {
        let records = Records::read(before, &mut Unread::default());
        let got = named(lab_names(&records, &names, &[]));
        assert_eq!(
            canonical(&got),
            canonical(after.get("labNames").unwrap()),
            "{}",
            case.id
        );
        compared += 1;
    }
    assert!(compared > 60, "{compared}");
}

fn series(text: &str) -> Option<Series> {
    let held = object(&parsed(text).ok()?);
    Some(Series::read(held, &mut Unread::default()))
}

#[test]
fn a_result_is_keyed_by_the_time_it_was_imported_with() {
    let one = series(
        r#"{"name":" Made Up ","unit":"g/dL","pts":[["2026-03-05",12.1]],"txt":[["2026-03-06","seen"]],
        "editedDay":{"0":{"t":"2026-03-02"},"t0":{"t":""}}}"#,
    ).unwrap();
    let first = at(&one, 0, Field::Numbers).unwrap();
    assert_eq!(compact(&first), r#"["2026-03-02",12.1]"#);
    assert_eq!(
        compact(&at(&one, 0, Field::Texts).unwrap()),
        r#"["2026-03-06","seen"]"#
    );
    assert_eq!(at(&one, 1, Field::Numbers), None);
    assert_eq!(
        key(&one, &first).unwrap(),
        "pt\u{1f}n:made up\u{1f}g/dl\u{1f}2026-03-02\u{1f}12.1"
    );
    // a series named for its unit is still of the test it had, and a source key comes before both
    let asked =
        series(r#"{"name":"Made Up (g/L)","unitAsk":{"test":"Made Up"},"pts":[]}"#).unwrap();
    let point = parsed(r#"["2026-03-02",1,null,null,null,"<1"]"#).unwrap();
    assert_eq!(
        key(&asked, &point).unwrap(),
        "pt\u{1f}n:made up\u{1f}\u{1f}2026-03-02\u{1f}<1"
    );
    let keyed = series(r#"{"name":"a","key":"test:1","unit":5,"pts":[]}"#).unwrap();
    assert_eq!(key(&keyed, &point), Err(marks::MarkError::NotAUnit));
}

#[test]
fn what_a_person_said_of_two_results_is_read_by_its_answer() {
    let row = |same: i64, n: &str| SameResultRow {
        id: 1,
        profile_id: 1,
        pair: format!("pair{n}").into(),
        a_key: format!("a{n}").into(),
        b_key: format!("b{n}").into(),
        same,
        value: None,
        created_by: None,
        at: 0,
    };
    let rows = [row(1, "1"), row(0, "2"), row(-1, "3")];
    assert_eq!(linked(&rows).into_iter().collect::<Vec<_>>(), ["a1", "b1"]);
    assert_eq!(not_same(&rows).into_iter().collect::<Vec<_>>(), ["pair2"]);
}

#[test]
fn looking_takes_a_step_for_each_chart_and_spelling() {
    let names = names().unwrap();
    let series = object(&parsed(r#"{"name":"qqqq","unit":"mg/dL"}"#).unwrap());
    let taken = |charts: &[&str]| {
        let have: IndexMap<String, Have> = charts
            .iter()
            .map(|name| ((*name).to_owned(), Have::default()))
            .collect();
        let mut left = 1_000_000;
        let found = Suggester::new(&have, &names).suggest(&series, &mut left);
        assert!(found.is_some_and(|found| found.is_empty()));
        1_000_000 - left
    };
    assert_eq!(taken(&["Zorbin", "Made", "Vexin"]) - taken(&[]), 3);
    let mut none = 0;
    let found = Suggester::new(&IndexMap::new(), &names).suggest(&series, &mut none);
    assert!(found.is_none());
}
