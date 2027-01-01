//! Stored values as they are read, visits tidied, the keys events are found by and what is kept of each import, against
//! what 0.4.2 makes of the same (`python3 tools/pycompat_data.py records_kinds`) and against the recorded steps

mod common;
#[path = "common/steps.rs"]
mod steps;

use common::recorded::{cases, is_summarised, parsed, rows};
use pycompat::json::{self, Object, Style, Value};
use records::Edition;
use records::base::identity::{key_of, keys_of, marked_keys, merge, unversioned};
use records::base::kinds::{Part, RECORDS, body_of, listable, listed, meta_of, read, shown};
use records::base::links::document_of;
use records::base::names::{SERVED, folded, listed_ids, rows_from};
use records::base::visits::tidy;
use records::import::kinds::{EVENT, Kind};
use records::snapshot::records::{Event, Records};
use records::snapshot::unread::Unread;
use sha2::{Digest, Sha256};

const TABLE: &str = include_str!("data/records_kinds.tsv");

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

fn number(v: &Value) -> Option<usize> {
    match v {
        Value::Int(json::Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

/// `json.dumps(v, separators=(",", ":"))`
fn compact(v: &Value) -> String {
    json::write(
        v,
        Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

fn part(name: &str) -> Option<Part> {
    Some(match name {
        "event" => Part::Event,
        "detail" => Part::Detail,
        "series" => Part::Series,
        "point" => Part::Point,
        "text point" => Part::TextPoint,
        "cost" => Part::Cost,
        "watch" => Part::Watch,
        "meta" => Part::Meta,
        _ => return None,
    })
}

/// `record` with `value` at `path`
fn put(record: &Value, path: &[Value], value: &Value) -> Option<Value> {
    let Some((step, rest)) = path.split_first() else {
        return Some(value.clone());
    };
    let mut out = record.clone();
    let inner = match (&mut out, step) {
        (Value::Object(map), Value::Str(key)) => map.get_mut(key)?,
        (Value::Array(items), at) => items.get_mut(number(at)?)?,
        _ => return None,
    };
    *inner = put(inner, rest, value)?;
    Some(out)
}

fn said(part: Part, value: Value, edition: Edition) -> Value {
    let mut left = 0;
    let got = read(part, value, edition, &mut left).unwrap_or(Value::Null);
    let hash = Sha256::digest(compact(&got));
    let hash: String = hash.iter().take(6).map(|b| format!("{b:02x}")).collect();
    Value::Array(vec![
        Value::Str(hash),
        Value::Int(json::Int::Small(i64::try_from(left).unwrap_or(-1))),
    ])
}

#[test]
fn odd_values_show_as_python_shows_them() {
    let values: Vec<Value> = table("value").into_iter().map(|(_, _, v)| v).collect();
    let records: Vec<(Part, Value)> = table("record")
        .iter()
        .map(|(_, _, said)| {
            let [Value::Str(name), record] = list(said) else {
                panic!("a record")
            };
            (part(name).unwrap(), record.clone())
        })
        .collect();
    let mut differ = Vec::new();
    let mut count = 0;
    for (at, args, python) in table("read") {
        let [record, path, picked] = list(&args) else {
            panic!("line {at}")
        };
        let (part, record) = records.get(number(record).unwrap()).unwrap();
        let [server, phone] = list(&python) else {
            panic!("line {at}")
        };
        let phone = if *phone == Value::Null { server } else { phone };
        for (n, value) in list(picked).iter().enumerate() {
            let value = match value {
                Value::Null => record.clone(),
                at => {
                    let value = values.get(number(at).unwrap()).unwrap();
                    put(record, list(path), value).unwrap()
                }
            };
            count += 1;
            for (edition, python) in [(Edition::Server, server), (Edition::Phone, phone)] {
                if said(*part, value.clone(), edition) != list(python)[n] {
                    differ.push((at, n));
                }
            }
        }
    }
    assert!(count > 7000, "{count}");
    let few: Vec<_> = differ.iter().take(8).collect();
    assert!(differ.is_empty(), "{} differ: {few:?}", differ.len());
}

#[test]
fn an_import_s_lists_are_read_as_python_reads_them() {
    let rows = table("meta");
    assert_eq!(rows.len(), 6);
    for (at, args, said) in rows {
        let mut left = 0;
        let got = meta_of(list(&args)[0].clone(), Edition::Server, &mut left);
        assert_eq!(
            compact(&Value::Object(got)),
            compact(&list(&said)[0]),
            "{at}"
        );
        assert_eq!(left, number(&list(&said)[1]).unwrap(), "{at}");
    }
}

#[test]
fn a_body_that_is_no_object_says_nothing() {
    let mut left = 0;
    let body = body_of(Value::Int(json::Int::Small(5)), Edition::Server, &mut left);
    assert_eq!(
        compact(&Value::Object(body)),
        r#"{"t":"","k":"","title":""}"#
    );
    assert_eq!(left, 1);
    let read = shown(EVENT, parsed(r#"{"sub": 5}"#).unwrap(), Edition::Server).unwrap();
    assert_eq!(compact(&read), r#"{"sub":"5","t":"","k":"","title":""}"#);
    assert_eq!(shown(EVENT, Value::Null, Edition::Server), None);
}

fn event(map: &Value) -> Event {
    Event::read(object(map), &mut Unread::default())
}

#[test]
fn an_event_a_page_can_t_list_is_made_one_it_can() {
    let rows = table("shown");
    assert!(rows.len() > 20);
    for (at, args, said) in rows {
        let mut one = event(&list(&args)[0]);
        let mut detail = Some(list(&args)[1].clone()).filter(|d| *d != Value::Null);
        listable(&mut one, detail.as_mut());
        let got = Value::Array(vec![
            Value::Object(one.write()),
            detail.unwrap_or(Value::Null),
        ]);
        assert_eq!(compact(&got), compact(&said), "{at}");
    }
    assert_eq!(RECORDS.len(), 17);
}

#[test]
fn a_result_is_listed_only_under_its_lab_day() {
    let events = [
        r#"{"id":1,"k":"labitem","t":"","title":"a"}"#,
        r#"{"id":2,"k":"labitem","t":"","title":"b","hidden":0}"#,
        r#"{"id":3,"k":"labitem","t":"","title":"c","hidden":true}"#,
        r#"{"id":4,"k":"lab","t":"","title":"d"}"#,
    ];
    let events: Vec<Event> = events.iter().map(|e| event(&parsed(e).unwrap())).collect();
    let got: Vec<String> = listed(&events)
        .into_iter()
        .map(|e| compact(&Value::Object(e.write())))
        .collect();
    assert_eq!(
        got,
        [
            r#"{"id":1,"k":"labitem","t":"","title":"a","hidden":1}"#,
            r#"{"id":2,"k":"labitem","t":"","title":"b","hidden":1}"#,
            r#"{"id":3,"k":"labitem","t":"","title":"c","hidden":true}"#,
            r#"{"id":4,"k":"lab","t":"","title":"d"}"#,
        ]
    );
}

fn records(events: &Value, details: &Value) -> Records {
    let mut map = Object::new();
    map.insert("events", events.clone());
    map.insert("details", details.clone());
    Records::read(map, &mut Unread::default())
}

fn written(records: Records) -> (Value, Value) {
    let mut map = records.write();
    let mut take = |key: &str| {
        map.get_mut(key)
            .map_or(Value::Null, |v| std::mem::replace(v, Value::Null))
    };
    (take("events"), take("details"))
}

#[test]
fn visits_are_tidied_as_python_tidies_them() {
    let rows = table("tidy");
    assert_eq!(rows.len(), 60);
    for (at, args, said) in rows {
        let [events, details] = list(&args) else {
            panic!("line {at}")
        };
        let mut held = records(events, details);
        let changed = tidy(&mut held);
        let (events, details) = written(held);
        let [python_changed, python_events, python_details] = list(&said) else {
            panic!("line {at}")
        };
        for (n, (got, python)) in list(&events).iter().zip(list(python_events)).enumerate() {
            assert_eq!(compact(got), compact(python), "line {at}, event {n}");
        }
        assert_eq!(compact(&details), compact(python_details), "line {at}");
        assert_eq!(changed, number(python_changed).unwrap(), "line {at}");
    }
}

#[test]
fn a_title_up_to_the_longest_is_tidied_and_the_first_original_stays() {
    let orig = parsed(r#"{"k":"note","title":"first"}"#).unwrap();
    for (long, kind) in [(300, "contact"), (301, "visit")] {
        let mut one = Object::new();
        one.insert("id", parsed("1").unwrap());
        one.insert("k", Value::Str("visit".to_owned()));
        one.insert("title", Value::Str(format!("{:x<long$}", "Chart review ")));
        one.insert("orig", orig.clone());
        let events = Value::Array(vec![Value::Object(one)]);
        let mut held = records(&events, &parsed("{}").unwrap());
        tidy(&mut held);
        assert_eq!(&*held.events[0].kind, kind, "{long}");
        assert_eq!(
            held.events[0].rest.get("orig").map(compact),
            Some(compact(&orig))
        );
    }
}

#[test]
fn a_stored_original_that_is_null_stays() {
    let events = parsed(r#"[{"id":1,"k":"visit","title":"Chart review","orig":null}]"#).unwrap();
    let mut held = records(&events, &parsed("{}").unwrap());
    assert_eq!(tidy(&mut held), 1);
    assert_eq!(held.events[0].rest.get("orig"), Some(&Value::Null));
}

#[test]
fn a_zero_with_a_sign_is_the_zero_said_before() {
    let ids = parsed("[0,-0.0,1]").unwrap();
    let got = shown(Kind::Once(&Kind::Shown), ids, Edition::Server);
    assert_eq!(got.as_ref().map(compact).as_deref(), Some("[0,1]"));
}

#[test]
fn imports_lists_are_put_together_as_python_puts_them() {
    let rows = table("merge");
    assert_eq!(rows.len(), 300);
    for (at, args, said) in rows {
        let mut into = Object::new();
        for meta in list(&list(&args)[0]) {
            merge(&mut into, unversioned(object(meta)));
        }
        assert_eq!(compact(&Value::Object(into)), compact(&said), "{at}");
    }
}

#[test]
fn merged_as_recorded() {
    let mut compared = 0;
    for case in cases("steps").unwrap() {
        let steps = case.value("steps").unwrap();
        if steps == Value::Null || is_summarised(&steps) {
            continue;
        }
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let merged = object(&steps);
        let Some(merged) = merged.get("merged") else {
            continue;
        };
        let merged = object(merged);
        let (mut metas, mut out) = (Vec::new(), Object::new());
        for import in &rows.imports {
            let mut meta = meta_of(import.meta.clone(), case.edition(), &mut 0);
            let kept = std::mem::take(&mut meta)
                .into_iter()
                .filter(|(k, _)| k.as_str() != "costs" && !SERVED.contains(&k.as_str()));
            let meta = unversioned(kept.map(|(k, v)| (k.as_str().to_owned(), v)).collect());
            metas.push(Value::Object(meta.clone()));
            merge(&mut out, meta);
        }
        let python = object(merged.get("in").unwrap());
        assert_eq!(
            common::canon::dumps(&Value::Array(metas)),
            common::canon::dumps(python.get("metas").unwrap()),
            "{}",
            case.id
        );
        assert_eq!(
            common::canon::dumps(&Value::Object(out)),
            common::canon::dumps(merged.get("out").unwrap()),
            "{}",
            case.id
        );
        compared += 1;
    }
    assert!(compared > 60, "{compared}");
}

#[test]
fn visits_as_recorded() {
    let (mut compared, mut changed) = (0, 0);
    for case in cases("steps").unwrap() {
        let steps = case.value("steps").unwrap();
        if steps == Value::Null || is_summarised(&steps) {
            continue;
        }
        let state = steps::before(&steps, "visits");
        let Some(events) = state.get("events") else {
            continue;
        };
        let mut held = records(events, state.get("details").unwrap());
        changed += tidy(&mut held);
        let after = steps::after(&steps, "visits");
        let (events, details) = written(held);
        for (key, got) in [("events", events), ("details", details)] {
            let python = after.get(key).unwrap();
            assert_eq!(
                common::canon::dumps(&got),
                common::canon::dumps(python),
                "{} {key}",
                case.id
            );
        }
        compared += 1;
    }
    assert!(compared > 60 && changed > 0, "{compared} {changed}");
}

#[test]
fn an_event_is_found_by_its_keys_as_imported() {
    let one = |text: &str| event(&parsed(text).unwrap());
    let plain = one(r#"{"id":1,"k":"visit","t":"2026-03-02T09:00:00","title":" Made Up "}"#);
    let keys = keys_of(&plain);
    assert_eq!(keys.len(), 2);
    assert!(keys[0].starts_with("build:h:") && keys[1].starts_with("build:d:"));
    assert_eq!(key_of(&plain), keys[0]);
    assert_eq!(marked_keys(&plain), keys);
    // what tidying changed is asked as it was, and a mark made on the title shown is found too
    let tidied = one(
        r#"{"id":1,"k":"contact","t":"2026-03-02T09:00:00","title":"New","orig":{"k":"visit","title":" made up"}}"#,
    );
    assert_eq!(keys_of(&tidied), keys);
    assert_eq!(marked_keys(&tidied).len(), 3);
    let keyed = one(r#"{"id":1,"k":"visit","t":"","title":"a","key":"test:1"}"#);
    assert_eq!(
        (keys_of(&keyed), marked_keys(&keyed)),
        (vec!["test:1".to_owned()], vec!["test:1".to_owned()])
    );
    let held =
        one(r#"{"id":1,"k":"visit","t":"","title":"a","key":"test:2","_keys":["test:1","b"]}"#);
    assert_eq!(keys_of(&held), ["test:1", "b"]);
    assert_eq!(marked_keys(&held), ["test:1", "b"]);
    let blank = one(r#"{"id":1,"k":"visit","t":"","title":"a","key":"  "}"#);
    assert!(key_of(&blank).starts_with("build:h:"));
}

#[test]
fn an_address_names_its_document() {
    for (url, named) in [
        ("/api/profiles/1/documents/ab12", Some("ab12")),
        ("documents/ab12", None),
        ("/documents//documents/c?d=1", Some("c")),
        ("/documents/a#b", Some("a")),
        ("/documents/", None),
    ] {
        assert_eq!(document_of(url), named, "{url}");
    }
}

#[test]
fn what_merges_wrote_is_read_by_edition() {
    let one = event(&parsed(r#"{"id":1,"imp":2,"k":"labitem","t":"x","title":"a","folded":[[1,"t"],[1],[{},"t"],[true,null,5]]}"#).unwrap());
    let all = |e| compact(&Value::Array(folded(&one, e)));
    assert_eq!(
        all(Edition::Server),
        r#"[[1,"t"],[1],[{},"t"],[true,null,5]]"#
    );
    assert_eq!(all(Edition::Phone), r#"[[1,"t"],[true,null,5]]"#);
    let details =
        parsed(r#"{"ids":[1,"2",1,true,2.0,{}],"rows":[[],[],[]],"rowsFrom":[[3,"u"],[3]]}"#)
            .unwrap();
    let ids = |e| compact(&Value::Array(listed_ids(&details, e)));
    assert_eq!(ids(Edition::Server), r#"[1,"2",1,true,2.0,{}]"#);
    assert_eq!(ids(Edition::Phone), r#"[1,"2"]"#);
    let came: Vec<String> = rows_from(&one, &details)
        .into_iter()
        .map(|(a, b)| compact(&Value::Array(vec![a, b])))
        .collect();
    assert_eq!(came, [r#"[3,"u"]"#, r#"[2,"x"]"#, r#"[2,"x"]"#]);
    // a pair holding what is no text or whole number says nothing
    let odd = parsed(r#"{"rows":[[],[]],"rowsFrom":[[3.5,"u"],[3,[]]]}"#).unwrap();
    let came: Vec<String> = rows_from(&one, &odd)
        .into_iter()
        .map(|(a, b)| compact(&Value::Array(vec![a, b])))
        .collect();
    assert_eq!(came, [r#"[2,"x"]"#, r#"[2,"x"]"#]);
}
