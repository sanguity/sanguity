//! The Documents logic: the list, the catalogue, links between documents and records, the filing rules, what is
//! suggested, saved views and search, against the tables of what 0.4.2 answers (`records_doc_search`,
//! `records_doc_links`, `records_doc_rules` and `records_doc_suggest`), the recorded steps and layers, and by value.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs;

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Int, Value};
use records::docs::held::Work;
use records::docs::{catalogue, links, list, rules, search, suggest, views};
use records::error::{Limit, LogicError};
use records::snapshot::records::{Map, Records};
use records::snapshot::rows::{
    DocCatalogRow, DocLinkRow, DocRuleRow, DocTagRow, DocumentRow, DocumentTextRow, EventBody,
    EventRow, ImportRow, Rows,
};
use records::snapshot::unread::Unread;
use vault::lookup::SourceKeys;

use crate::common::canon::dumps;
use crate::common::recorded::{Case, cases, files, is_summarised, parsed, repository, rows, world};

mod common;
#[path = "common/steps.rs"]
mod steps;

// ---------------------------------------------------------------- values

fn text(t: &str) -> Value {
    Value::Str(t.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn array(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

fn texts_of(items: impl IntoIterator<Item = impl AsRef<str>>) -> Value {
    array(items.into_iter().map(|t| text(t.as_ref())))
}

fn ints(items: impl IntoIterator<Item = i64>) -> Value {
    array(items.into_iter().map(int))
}

fn objects(items: impl IntoIterator<Item = Map>) -> Value {
    array(items.into_iter().map(Value::Object))
}

fn object(pairs: impl IntoIterator<Item = (&'static str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in pairs {
        map.insert(key, value);
    }
    Value::Object(map)
}

fn json(source: &str) -> Value {
    let read = parsed(source);
    assert!(read.is_ok(), "{source}");
    read.unwrap_or(Value::Null)
}

fn map(source: &str) -> Map {
    match json(source) {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

fn at(value: &Value, i: usize) -> &Value {
    match value {
        Value::Array(items) => items.get(i).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn of<'a>(value: &'a Value, key: &str) -> &'a Value {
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

fn str_of(value: &Value) -> &str {
    match value {
        Value::Str(s) => s,
        _ => "",
    }
}

fn maybe_str(value: &Value) -> Option<&str> {
    match value {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn number(value: &Value) -> i64 {
    match value {
        Value::Int(Int::Small(n)) => *n,
        _ => 0,
    }
}

fn or_null(value: Option<String>) -> Value {
    value.map_or(Value::Null, Value::Str)
}

fn answered(result: Result<Value, LogicError>) -> Value {
    match result {
        Ok(value) => array([text("ok"), value]),
        Err(LogicError::Refused(refusal)) => array([text("no"), text(refusal.0)]),
        Err(e) => array([text("error"), text(&format!("{e:?}"))]),
    }
}

// ---------------------------------------------------------------- the tables

/// A table's lines: a name, its arguments and 0.4.2's answer
fn table(name: &str) -> Vec<(String, Value, Value)> {
    let path = repository().join(format!("crates/records/tests/data/{name}"));
    let read = fs::read_to_string(path).unwrap_or_default();
    read.lines()
        .filter_map(|line| {
            let mut parts = line.splitn(3, '\t');
            let (name, args, said) = (parts.next()?, parts.next()?, parts.next()?);
            Some((name.to_owned(), json(args), json(said)))
        })
        .collect()
}

/// Each line of the table named one of `names` answered as 0.4.2 answers it
fn compare(
    name: &str,
    names: &[&str],
    ours: impl Fn(&str, &Value) -> Value,
) -> BTreeMap<String, usize> {
    let mut counts = BTreeMap::new();
    for (line, (op, args, said)) in table(name).into_iter().enumerate() {
        if !names.contains(&op.as_str()) {
            continue;
        }
        let got = ours(&op, &args);
        assert!(
            dumps(&got) == dumps(&said),
            "{name} line {}: {op}\n got {}\n want {}",
            line + 1,
            dumps(&got),
            dumps(&said)
        );
        *counts.entry(op).or_default() += 1;
    }
    for wanted in names {
        assert!(counts.contains_key(*wanted), "{name}: no {wanted}");
    }
    counts
}

fn view_said(result: Result<Value, views::ViewError>) -> Value {
    match result {
        Ok(value) => array([text("ok"), value]),
        Err(e) => array([text("no"), text(&e.sentence())]),
    }
}

fn reads(phone: bool, available: bool) -> list::Reads {
    let edition = if phone {
        records::Edition::Phone
    } else {
        records::Edition::Server
    };
    list::Reads { edition, available }
}

#[test]
fn words_are_found_as_python_finds_them() {
    compare("records_doc_search.tsv", &["flat"], |_, args| {
        text(&search::flat(str_of(at(args, 0))))
    });
}

#[test]
fn snippets_match_python() {
    let counts = compare("records_doc_search.tsv", &["snippet"], |_, args| {
        let width = usize::try_from(number(at(args, 2))).unwrap_or(0);
        text(&search::snippet(
            str_of(at(args, 0)),
            str_of(at(args, 1)),
            width,
        ))
    });
    assert!(counts.values().sum::<usize>() > 150);
    let long = format!("start {} end", "word ".repeat(60));
    let near_start = search::snippet(&long, "start", search::WIDTH);
    assert!(near_start.starts_with("start") && near_start.ends_with('…'));
    assert_eq!(near_start.chars().count(), search::WIDTH + 1);
    let near_end = search::snippet(&long, "end", search::WIDTH);
    assert!(near_end.starts_with('…') && near_end.ends_with("end"));
    assert_eq!(near_end.chars().count(), search::WIDTH + 1);
}

#[test]
fn file_names_states_and_views_match_python() {
    compare(
        "records_doc_search.tsv",
        &["file", "state", "views", "map"],
        |op, args| match op {
            "file" => {
                let name = list::file_name(
                    maybe_str(at(args, 0)),
                    maybe_str(at(args, 1)),
                    maybe_str(at(args, 2)),
                );
                let header = list::disposition(&name);
                array([text(&name), text(&header)])
            }
            "state" => {
                let tries = match at(args, 2) {
                    Value::Int(Int::Small(n)) => Some(*n),
                    _ => None,
                };
                let reads = reads(
                    *at(args, 3) == Value::Bool(true),
                    *at(args, 4) == Value::Bool(true),
                );
                text(reads.text_state(str_of(at(args, 0)), maybe_str(at(args, 1)), tries))
            }
            "views" => view_said(views::check(at(args, 0)).map(Value::Array)),
            _ => view_said(views::check_map(at(args, 0)).map(Value::Object)),
        },
    );
}

#[test]
fn canon_matches_python() {
    let world = world(&crate::common::recorded::case("server/made/person"));
    assert!(world.is_ok());
    let Ok(world) = world else { return };
    let keys = SourceKeys::from(&world.pepper);
    let (mut canons, mut hashed) = (0, 0);
    for (line, (_, args, said)) in table("records_doc_links.tsv").into_iter().enumerate() {
        let reference = at(&args, 0);
        let canon = links::canon(reference);
        assert_eq!(canon, str_of(at(&said, 0)), "line {}", line + 1);
        canons += 1;
        // a key with half a surrogate pair has no hash in 0.4.2
        if let Value::Str(hash) = at(&said, 1) {
            assert_eq!(
                &links::rec_hash(&keys, reference),
                hash,
                "line {}",
                line + 1
            );
            hashed += 1;
        }
    }
    assert!(canons > 1000 && hashed > 1000, "{canons}, {hashed}");
    for (reference, canon) in [
        (
            r#"{"type": "event", "key": "Zoë's \"visit\" 👩"}"#,
            "{\"key\":\"Zoë's \\\"visit\\\" 👩\",\"type\":\"event\"}",
        ),
        (r#"{"type": "bill", "id": 7}"#, r#"{"id":7,"type":"bill"}"#),
    ] {
        assert_eq!(links::canon(&json(reference)), canon);
    }
    assert_eq!(
        links::canon(&links::event_reference("k")),
        r#"{"key":"k","type":"event"}"#
    );
    assert_eq!(
        links::canon(&links::own_reference("med", &int(3))),
        r#"{"id":3,"type":"med"}"#
    );
}

fn known(value: &Value) -> HashSet<i64> {
    items(value).iter().map(number).collect()
}

fn run_line(args: &Value) -> Value {
    let mut held: Vec<rules::Rule> = items(at(args, 0))
        .iter()
        .map(|r| rules::Rule::new(at(r, 2), number(at(r, 0)), number(at(r, 1))))
        .collect();
    held.sort_by_key(|r| (r.position, r.id));
    let mut work = Work::default();
    let doc = rules::prepared(str_of(at(args, 2)), maybe_str(at(args, 3)), &mut work);
    let row = match at(args, 1) {
        Value::Object(row) => row.clone(),
        _ => Map::new(),
    };
    let only = match at(args, 5) {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    };
    let ran = doc.and_then(|doc| {
        let doc = rules::Matched::Doc(&doc);
        rules::run(&held, &row, doc, &known(at(args, 4)), only, &mut work)
    });
    match ran {
        Ok((out, did)) => array([
            Value::Object(out),
            object([
                ("kind", Value::Bool(did.kind)),
                ("from", Value::Bool(did.from)),
                ("tags", ints(did.tags)),
            ]),
        ]),
        Err(e) => text(&format!("{e:?}")),
    }
}

fn matched(body: &Value, name: &str, doc: Option<&str>) -> Result<bool, LogicError> {
    let mut work = Work::default();
    let doc = rules::prepared(name, doc, &mut work)?;
    rules::matches(&rules::Rule::new(body, 1, 1), &doc, &mut work)
}

#[test]
fn rules_match_python() {
    let counts = compare(
        "records_doc_rules.tsv",
        &["tokens", "match", "run", "ruled", "label"],
        |op, args| match op {
            "tokens" => texts_of(rules::tokens(str_of(at(args, 0)))),
            "match" => matched(at(args, 0), str_of(at(args, 1)), maybe_str(at(args, 2)))
                .map_or(Value::Null, Value::Bool),
            "run" => run_line(args),
            "ruled" => {
                let Value::Object(body) = at(args, 0) else {
                    return Value::Null;
                };
                rules::served_ruled(body, &known(at(args, 1)), &known(at(args, 2)))
                    .map_or(Value::Null, Value::Object)
            }
            _ => match at(args, 0) {
                Value::Object(body) => text(&rules::label(body)),
                _ => Value::Null,
            },
        },
    );
    assert!(counts.values().sum::<usize>() > 600);
    // the caps of a profile: 100 rules of 20 words each, over a long text
    let body = |i: usize| {
        let words: Vec<String> = (0..rules::WORDS_MOST)
            .map(|w| format!("w{i}x{w}"))
            .collect();
        object([("words", text(&words.join(" "))), ("match", text("all"))])
    };
    let every: String = (0..rules::MOST)
        .flat_map(|i| (0..rules::WORDS_MOST).map(move |w| format!("w{i}x{w} ")))
        .collect();
    let mut work = Work::default();
    let doc = rules::prepared("made up", Some(&every), &mut work);
    assert!(doc.is_ok());
    let Ok(doc) = doc else { return };
    for i in 0..rules::MOST {
        let rule = rules::Rule::new(&body(i), 1, 1);
        assert_eq!(rules::matches(&rule, &doc, &mut work), Ok(true), "{i}");
    }
    let absent = rules::Rule::new(&body(rules::MOST), 1, 1);
    assert_eq!(rules::matches(&absent, &doc, &mut work), Ok(false));
}

#[test]
fn changes_and_exports_take_what_python_takes() {
    let counts = compare(
        "records_doc_rules.tsv",
        &[
            "folded",
            "check",
            "clean",
            "rule",
            "entry",
            "tag",
            "link",
            "suggestion",
            "keydocs",
        ],
        |op, args| {
            let first = at(args, 0);
            let was = |v: &Value| match v {
                Value::Object(was) => Some(was.clone()),
                _ => None,
            };
            match op {
                "folded" => array([
                    text(&catalogue::folded(str_of(first))),
                    text(&catalogue::note(str_of(first))),
                ]),
                "check" => {
                    let was = was(at(args, 2));
                    let named = usize::try_from(number(at(args, 3))).unwrap_or(0);
                    let tags = known(at(args, 1));
                    answered(rules::check(first, &tags, was.as_ref(), named).map(Value::Object))
                }
                "clean" => {
                    let was = was(at(args, 2));
                    let tags = known(at(args, 1));
                    answered(catalogue::clean(first, &tags, was.as_ref()).map(Value::Object))
                }
                "rule" => answered(rules::from_export(first).map(Value::Object)),
                "entry" => answered(catalogue::from_export(first).map(Value::Object)),
                "tag" => answered(catalogue::tag_from_export(first).map(Value::Object)),
                "link" => answered(links::from_export(first).map(Value::Object)),
                "suggestion" => answered(catalogue::suggest_from_export(first)),
                _ => answered(catalogue::check_key_docs(first).map(Value::Object)),
            }
        },
    );
    assert!(counts.values().sum::<usize>() > 800);
}

fn strings(value: &Value) -> Vec<String> {
    items(value).iter().map(|v| str_of(v).to_owned()).collect()
}

#[test]
fn suggestions_match_python() {
    let counts = compare(
        "records_doc_suggest.tsv",
        &["date", "provider", "title", "suggest", "names"],
        |op, args| {
            let first = str_of(at(args, 0));
            let day = |v: &Value| Date::parse(str_of(v));
            match op {
                "date" => day(at(args, 1))
                    .and_then(|today| suggest::date(first, today).ok())
                    .map_or_else(|| text("error"), or_null),
                "provider" => {
                    let names = strings(at(args, 1));
                    let mut work = Work::default();
                    match suggest::provider(first, &names, &mut work) {
                        Ok(found) => found.map_or(Value::Null, text),
                        Err(e) => text(&format!("{e:?}")),
                    }
                }
                "title" => {
                    let names = strings(at(args, 1));
                    match suggest::title(first, &names, str_of(at(args, 2))) {
                        Ok(found) => or_null(found),
                        Err(e) => text(&format!("{e:?}")),
                    }
                }
                "suggest" => {
                    let names = strings(at(args, 1));
                    let have = at(args, 3);
                    let have = suggest::Have {
                        date: maybe_str(of(have, "date")),
                        from: Some(of(have, "from")),
                        title: maybe_str(of(have, "title")),
                    };
                    let person = str_of(at(args, 4));
                    let mut work = Work::default();
                    let found = day(at(args, 2))
                        .map(|today| suggest::of(first, &names, today, have, person, &mut work));
                    match found {
                        Some(Ok(found)) => Value::Object(found),
                        _ => text("error"),
                    }
                }
                _ => {
                    let mut held = Map::new();
                    held.insert("events", at(args, 0).clone());
                    let records = Records::read(held, &mut Unread::default());
                    texts_of(suggest::names_of(&records))
                }
            }
        },
    );
    assert!(counts.values().sum::<usize>() > 2000);
}

// ---------------------------------------------------------------- the recorded steps and layers

fn full() -> bool {
    std::env::var_os("SANGUITY_RECORDED").is_some()
}

/// What the catalogue step makes of a case: its records, and what it leaves besides
struct Catalogued {
    records: Records,
    filed: links::Filed,
    found: Map,
}

fn catalogued(case: &Case, steps: &Value, held: &Rows) -> Result<Catalogued, String> {
    let found = steps::before(steps, "catalogue");
    let mut records = Records::read(found.clone(), &mut Unread::default());
    let hidden: BTreeSet<String> = match found.get("_hiddenKeys") {
        Some(keys) => strings(keys).into_iter().collect(),
        None => BTreeSet::new(),
    };
    let left = catalogue::Left {
        files: &[],
        hidden_keys: &hidden,
    };
    let world = world(case)?;
    let mut work = Work::default();
    let filed = catalogue::annotate(&mut records, held, left, &world.ctx(), &mut work)
        .map_err(|e| format!("{}: {e:?}", case.id))?;
    Ok(Catalogued {
        records,
        filed,
        found,
    })
}

/// The cases that have steps and rows recorded in full, with both
fn stepped() -> Result<Vec<(Case, Value, Rows)>, String> {
    let mut out = Vec::new();
    for case in cases("steps").map_err(|e| e.to_string())? {
        let value = case.value("steps")?;
        if is_summarised(&value) || value == Value::Null {
            continue;
        }
        let Some(held) = rows(&case)? else { continue };
        out.push((case, value, held));
    }
    Ok(out)
}

fn links_written(links: &[list::Link]) -> Value {
    objects(links.iter().map(list::Link::write))
}

/// The parts of the catalogue step, ours or recorded, as one value
fn catalogue_parts(part: impl Fn(&str) -> Value) -> Value {
    let keys = part("_docKeys");
    let order: Vec<String> = match &keys {
        Value::Object(map) => map.keys().map(|k| k.as_str().to_owned()).collect(),
        _ => Vec::new(),
    };
    let ordered = |name: &str| {
        let value = part(name);
        let mut out = Map::new();
        for doc in &order {
            if let Value::Object(map) = &value
                && let Some(held) = map.get(doc)
            {
                out.insert(doc.clone(), held.clone());
            }
        }
        Value::Object(out)
    };
    let (made, linked) = (ordered("_docMade"), ordered("_docLinks"));
    object([
        ("events", part("events")),
        ("details", part("details")),
        ("_docKeys", keys.clone()),
        ("docTags", part("docTags")),
        ("docRules", part("docRules")),
        ("_docMade", made),
        ("_docLinks", linked),
    ])
}

#[test]
fn the_recorded_step_catalogue_as_recorded() -> Result<(), String> {
    let (mut compared, mut linked, mut ruled) = (0, 0, 0);
    for (case, steps, held) in stepped()? {
        let run = catalogued(&case, &steps, &held)?;
        let after = steps::after(&steps, "catalogue");
        let theirs = catalogue_parts(|name| {
            let absent = if name.starts_with('_') {
                Value::Object(Map::new())
            } else {
                Value::Null
            };
            after.get(name).cloned().unwrap_or(absent)
        });
        let written = run.records.write();
        let mut keys = Map::new();
        for (doc, key) in &run.filed.keys {
            keys.insert(doc.to_string(), text(key));
        }
        let mut made = Map::new();
        for (doc, hashes) in &run.filed.made {
            made.insert(doc.to_string(), texts_of(hashes));
        }
        let mut with_links = Map::new();
        for (doc, links) in &run.filed.links {
            linked += links.len();
            with_links.insert(doc.to_string(), links_written(links));
        }
        let ours = catalogue_parts(|name| match name {
            "_docKeys" => Value::Object(keys.clone()),
            "_docMade" => Value::Object(made.clone()),
            "_docLinks" => Value::Object(with_links.clone()),
            _ => written.get(name).cloned().unwrap_or(Value::Null),
        });
        for part in [
            "events",
            "details",
            "_docKeys",
            "docTags",
            "docRules",
            "_docMade",
            "_docLinks",
        ] {
            assert!(
                dumps(of(&ours, part)) == dumps(of(&theirs, part)),
                "{}: {part} differs",
                case.id
            );
        }
        ruled += items(of(&ours, "docRules")).len();
        compared += 1;
    }
    assert!(
        compared > 10 && linked > 0 && ruled > 0,
        "{compared} cases, {linked} links, {ruled} rules"
    );
    Ok(())
}

/// A case whose records are recorded as put together, with its rows, and what the catalogue step left
struct Assembled {
    case: Case,
    records: Records,
    rows: Rows,
    keys: IndexMap<Box<str>, String>,
    links: list::Links,
}

fn assembled() -> Result<Vec<Assembled>, String> {
    let mut out = Vec::new();
    for (case, steps, held) in stepped()? {
        let value = case.value("assembled")?;
        let (Value::Object(value), false) = (&value, is_summarised(&value)) else {
            continue;
        };
        let run = catalogued(&case, &steps, &held)?;
        let records = Records::read(value.clone(), &mut Unread::default());
        let mut links = run.filed.links;
        links::settle(&records, &mut links);
        assert!(run.found.contains_key("events"), "{}", case.id);
        out.push(Assembled {
            case,
            records,
            rows: held,
            keys: run.filed.keys,
            links,
        });
    }
    Ok(out)
}

#[test]
fn the_documents_list_as_recorded() -> Result<(), String> {
    let mut compared = 0;
    for held in assembled()? {
        let page = held.case.value("page")?;
        if is_summarised(&page) {
            continue;
        }
        let theirs = of(of(&page, "documents"), "docs");
        let case = &held.case;
        let listed = list::listed(&held.records);
        let bodies = held.rows.bodies.as_ref().map(|b| b.events.as_slice());
        let typed = list::typed_alone(&held.rows, bodies.unwrap_or_default());
        let folder = files(case)?;
        let bills = list::bills(&held.records);
        let why = list::why_not(&held.rows, &listed, &bills, &typed, &folder);
        let size = |path: &str| folder.held.get(path).map(|b| b.len() as u64);
        let what = list::Listing {
            records: &held.records,
            listed: &listed,
            links: &held.links,
            why: &why,
            // a recording made where nothing reads text says "off"
            reads: list::Reads {
                edition: case.edition(),
                available: !items(theirs).iter().any(|d| str_of(of(d, "text")) == "off"),
            },
            size: &size,
        };
        let mut ours = list::listing(&held.rows, &what);
        // those of one day are served by their id, which is random, and recorded by their first record
        assert_eq!(
            str_of(of(of(&page, "documents"), "ties")),
            if ours.is_empty() { "" } else { "by id" }
        );
        let day = |d: &Map| {
            let doc = d.get("doc").map_or("", str_of);
            listed
                .get(doc)
                .and_then(|x| x.t.clone())
                .unwrap_or_default()
        };
        ours.sort_by_key(|d| number(at(d.get("events").unwrap_or(&Value::Null), 0)));
        ours.sort_by_key(|d| std::cmp::Reverse(day(d)));
        let ours = objects(ours);
        for (i, entry) in items(theirs).iter().enumerate() {
            assert!(
                dumps(at(&ours, i)) == dumps(entry),
                "{} entry {i}\n{}\n{}",
                case.id,
                dumps(at(&ours, i)),
                dumps(entry)
            );
        }
        assert_eq!(items(&ours).len(), items(theirs).len(), "{}", case.id);
        compared += items(theirs).len();
    }
    assert!(compared > 10, "{compared} documents");
    Ok(())
}

/// The list ordered by each entry's document
fn by_doc(value: &Value) -> Value {
    let mut entries = items(value).to_vec();
    entries.sort_by(|a, b| str_of(of(a, "doc")).cmp(str_of(of(b, "doc"))));
    Value::Array(entries)
}

const WORDS: [&str; 3] = ["made", "resume", "pharmacy visit"];

fn searched(held: &Assembled, theirs: &Value) -> Result<(usize, usize), String> {
    let (case, rows_held) = (&held.case, &held.rows);
    let same = |what: &str, ours: &Value, theirs: &Value| {
        assert!(
            dumps(ours) == dumps(theirs),
            "{}: {what}\n{}\n{}",
            case.id,
            dumps(ours),
            dumps(theirs)
        );
    };
    let error = |e: LogicError| format!("{}: {e:?}", case.id);
    let world = world(case)?;
    let listed = list::listed(&held.records);
    let read = search::texts(rows_held);
    let mut hits = 0;
    let mut work = Work::default();
    for query in items(of(theirs, "queries")) {
        let q = str_of(of(query, "q"));
        let found = search::found(&read, q, &mut work).map_err(error)?;
        let events = ints(list::events_of(&listed, found.iter().copied()));
        same(q, &events, of(query, "events"));
        let snippets = objects(found.iter().map(|doc| {
            let text_held = read.iter().find(|t| t.doc == *doc).map_or("", |t| t.text);
            let mut map = Map::new();
            map.insert("doc", text(doc));
            map.insert(
                "snippet",
                text(&search::snippet(text_held, q, search::WIDTH)),
            );
            map.insert("short", text(&search::snippet(text_held, q, 20)));
            map
        }));
        same(q, &by_doc(&snippets), &by_doc(of(query, "texts")));
        let words = search::words_found(&read, &listed, q, &mut work).map_err(error)?;
        let words_of = of(query, "words");
        same(q, &ints(words.events), of(words_of, "events"));
        hits += words.documents.len();
        let documents = objects(words.documents.iter().map(|hit| {
            let mut map = Map::new();
            map.insert("doc", text(&hit.doc));
            map.insert("words", texts_of(&hit.words));
            map.insert("snippet", text(&hit.snippet));
            map
        }));
        same(q, &by_doc(&documents), &by_doc(of(words_of, "documents")));
    }
    let names = suggest::names_of(&held.records);
    same("names", &texts_of(&names), of(theirs, "names"));

    let kept = rules::load(rows_held);
    let mut made = Vec::new();
    for how in ["any", "all", "phrase"] {
        for field in ["name", "text", "either"] {
            for words in WORDS {
                let body = object([
                    ("match", text(how)),
                    ("field", text(field)),
                    ("words", text(words)),
                ]);
                made.push(rules::Rule::new(&body, 0, 0));
            }
        }
    }
    let known: HashSet<i64> = rows_held.doc_tags.iter().map(|t| t.id).collect();
    let person = rows_held.profiles.first().map_or("", |p| &*p.name);
    let hashes = SourceKeys::from(&world.pepper);
    let (mut matches, mut suggested) = (Vec::new(), Vec::new());
    for (doc, entry) in &listed {
        let title = entry.title.as_deref().unwrap_or_default();
        let found = read.iter().find(|t| t.doc == &**doc).map(|t| t.text);
        let prepared = rules::prepared(title, found, &mut work).map_err(error)?;
        let mut each = Vec::new();
        for rule in kept.iter().chain(&made) {
            let found = rules::matches(rule, &prepared, &mut work).map_err(error)?;
            each.push(Value::Bool(found));
        }
        matches.push(object([
            ("doc", text(doc)),
            ("matches", Value::Array(each)),
        ]));
        let Some(found) = found else { continue };
        let hash = held.keys.get(doc).and_then(|key| hashes.search(key));
        let body = rows_held
            .doc_catalog
            .iter()
            .find(|r| Some(&*r.key_hash) == hash.as_deref())
            .and_then(|r| match &r.body {
                Value::Object(body) => Some(body.clone()),
                _ => None,
            })
            .unwrap_or_default();
        let doc_found = rules::Matched::Doc(&prepared);
        let (ruled, _) =
            rules::run(&kept, &body, doc_found, &known, None, &mut work).map_err(error)?;
        let have = suggest::Have {
            date: entry.t.as_deref(),
            from: ruled.get("from"),
            title: entry.title.as_deref(),
        };
        let suggestion =
            suggest::of(found, &names, world.today, have, person, &mut work).map_err(error)?;
        suggested.push(object([
            ("doc", text(doc)),
            ("suggest", Value::Object(suggestion)),
        ]));
    }
    let matches = Value::Array(matches);
    same("rules", &by_doc(&matches), &by_doc(of(theirs, "rules")));
    let count = suggested.len();
    let suggested = Value::Array(suggested);
    same(
        "suggested",
        &by_doc(&suggested),
        &by_doc(of(theirs, "suggested")),
    );

    let mut ours = Vec::new();
    for rule in &kept {
        let ctx = world.ctx();
        let found = rules::matching(rows_held, rule.id, &listed, &held.keys, &ctx, &mut work)
            .map_err(error)?;
        let mut titles = Map::new();
        for (key, title) in found.keys.iter().zip(&found.titles) {
            titles.insert(key.clone(), text(title));
        }
        ours.push(array([
            Value::Object(rule.body.clone()),
            texts_of(&found.keys),
            Value::Object(titles),
        ]));
    }
    same("kept", &Value::Array(ours), of(theirs, "kept"));
    Ok((hits, count))
}

#[test]
fn the_searches_as_recorded() -> Result<(), String> {
    let (mut compared, mut hits, mut suggested) = (0, 0, 0);
    for held in assembled()? {
        let theirs = held.case.value("search")?;
        if is_summarised(&theirs) || theirs == Value::Null {
            continue;
        }
        let (found, given) = searched(&held, &theirs)?;
        hits += found;
        suggested += given;
        compared += 1;
    }
    let most = if full() { 5 } else { 3 };
    assert!(
        compared >= most && hits > 0 && suggested > 0,
        "{compared} cases, {hits} hits, {suggested} suggested"
    );
    Ok(())
}

// ---------------------------------------------------------------- by value

#[test]
fn words_are_found_without_accents() {
    let texts = [
        search::Text {
            doc: "a",
            text: "The Résumé of Zoë\n\n  from Łódź",
        },
        search::Text {
            doc: "b",
            text: "a re\u{301}sume\u{301}, İSTANBUL",
        },
    ];
    let mut work = Work::default();
    let found = |q: &str, work: &mut Work| search::found(&texts, q, work).unwrap_or_default();
    assert_eq!(found("resume", &mut work), ["a", "b"]);
    assert_eq!(found("RE\u{301}SUME", &mut work), ["a", "b"]);
    assert_eq!(found("zoe from", &mut work), ["a"]);
    assert_eq!(found("istanbul", &mut work), ["b"]);
    assert!(found("zo", &mut work).is_empty() && found("absent", &mut work).is_empty());
    assert_eq!(list::unaccented("é e\u{301} ł"), "e e ł");
}

#[test]
fn a_search_and_a_run_stop_at_their_limit() {
    let over = LogicError::TooMuch(Limit::Documents);
    let texts = [search::Text {
        doc: "a",
        text: "made up words",
    }];
    // the query, then the one text
    let mut work = Work::within(4 + 13, 0);
    assert_eq!(search::found(&texts, "made", &mut work), Ok(vec!["a"]));
    for short in [3, 4 + 12] {
        let mut work = Work::within(short, 0);
        assert_eq!(
            search::found(&texts, "made", &mut work),
            Err(over),
            "{short}"
        );
    }
    // words_found looks through a text once for each word
    let listed = IndexMap::new();
    let mut work = Work::within(7 + 2 * 13, 0);
    assert!(search::words_found(&texts, &listed, "made up", &mut work).is_ok());
    for short in [6, 7 + 2 * 13 - 1] {
        let mut work = Work::within(short, 0);
        let found = search::words_found(&texts, &listed, "made up", &mut work);
        assert!(found.err() == Some(over), "{short}");
    }
    let mut listed = IndexMap::new();
    listed.insert(Box::from("a"), doc_of(vec![1]));
    let mut work = Work::within(100, 13);
    assert!(search::words_found(&texts, &listed, "made", &mut work).is_ok());
    let mut work = Work::within(100, 12);
    assert!(search::words_found(&texts, &listed, "made", &mut work).is_err());

    // the name and the text are made into words, then each rule's words looked up
    let mut work = Work::within(4 + 13, 0);
    assert!(rules::prepared("name", Some("made up words"), &mut work).is_ok());
    for short in [3, 4 + 12] {
        let mut work = Work::within(short, 0);
        let made = rules::prepared("name", Some("made up words"), &mut work);
        assert!(made.err() == Some(over), "{short}");
    }
    for how in ["any", "phrase"] {
        let body = object([("words", text("made up")), ("match", text(how))]);
        let rule = rules::Rule::new(&body, 1, 1);
        let mut work = Work::within(100, 0);
        let doc = rules::prepared("", Some("made up"), &mut work);
        let Ok(doc) = doc else { return };
        assert_eq!(rules::matches(&rule, &doc, &mut work), Ok(true));
        let mut none = Work::within(0, 0);
        assert_eq!(rules::matches(&rule, &doc, &mut none), Err(over), "{how}");
    }
    // a run copies the row it starts from
    let row = map(r#"{"note": "0123456789"}"#);
    let mut work = Work::within(0, 0);
    let found = HashSet::new();
    let doc = rules::Matched::Found(&found);
    let ran = rules::run(&[], &row, doc, &HashSet::new(), None, &mut work);
    assert!(ran.err() == Some(over));
    let mut work = Work::default();
    let names = vec!["Maple Grove Clinic".to_owned()];
    assert!(suggest::provider("at Maple Grove Clinic", &names, &mut work).is_ok());
    // the text, then its words for each name
    let mut work = Work::within(21 + 23, 0);
    assert!(suggest::provider("at Maple Grove Clinic", &names, &mut work).is_ok());
    let mut work = Work::within(21 + 22, 0);
    assert_eq!(
        suggest::provider("at Maple Grove Clinic", &names, &mut work),
        Err(over)
    );
}

fn doc_of(events: Vec<i64>) -> list::Doc {
    list::Doc {
        events,
        title: None,
        t: None,
        kind: "other",
    }
}

/// Records of `(id, kind, title, document)`, each dated by its id's day of March 2026
fn records_of(events: &[(i64, &str, &str, &str)]) -> Records {
    let mut details = Map::new();
    let list = events.iter().map(|&(id, kind, title, doc)| {
        if !doc.is_empty() {
            let url = format!("/api/documents/{doc}");
            let file = object([("type", text("file")), ("url", text(&url))]);
            details.insert(id.to_string(), file);
        }
        let day = format!("2026-03-{:02}", id % 28 + 1);
        let mut event = Map::new();
        event.insert("id", int(id));
        event.insert("k", text(kind));
        event.insert("t", text(&day));
        if !title.is_empty() {
            event.insert("title", text(title));
        }
        Value::Object(event)
    });
    let list = array(list);
    let mut held = Map::new();
    held.insert("events", list);
    held.insert("details", Value::Object(details));
    Records::read(held, &mut Unread::default())
}

fn document(id: &str, ext: &str, import: Option<i64>) -> DocumentRow {
    DocumentRow {
        id: id.into(),
        profile_id: 1,
        path: format!("<data>/documents/{id}.{ext}").into(),
        ext: ext.into(),
        import_id: import,
        sha: None,
        rules_run: 2,
    }
}

fn import(id: i64, format: &str, meta: &str) -> ImportRow {
    ImportRow {
        id,
        profile_id: 1,
        at: 0,
        origin: "manual".into(),
        format: format.into(),
        meta: json(meta),
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: None,
    }
}

fn event_row(id: i64, import: i64) -> EventRow {
    EventRow {
        id,
        profile_id: 1,
        import_id: import,
        cost_seq: None,
        key_hash: None,
    }
}

fn read_text(doc: &str, state: &str, body: Option<&str>, tries: i64) -> DocumentTextRow {
    DocumentTextRow {
        doc_id: doc.into(),
        state: state.into(),
        source: Some("ocr".into()),
        why: None,
        pages: Some(2),
        read: Some(1),
        capped: Some(text("pages")),
        langs: None,
        tries,
        at: 0,
        body: body.map(Into::into),
    }
}

fn catalogue_row(id: i64, key: &str, body: Value) -> DocCatalogRow {
    let pepper = world(&crate::common::recorded::case("server/made/person"));
    let hash = pepper
        .ok()
        .and_then(|w| SourceKeys::from(&w.pepper).search(key));
    DocCatalogRow {
        id,
        profile_id: 1,
        key_hash: hash.unwrap_or_default().into(),
        key: key.into(),
        body,
        created_by: None,
        created: 0,
        changed_by: None,
        changed: None,
    }
}

fn tag_row(id: i64, name: &str) -> DocTagRow {
    DocTagRow {
        id,
        profile_id: 1,
        name: name.into(),
        colour: 2,
        created: 0,
    }
}

fn rule_row(id: i64, position: i64, body: &str) -> DocRuleRow {
    DocRuleRow {
        id,
        profile_id: 1,
        position,
        body: json(body),
        created_by: None,
        created: 0,
        changed_by: None,
        changed: None,
    }
}

fn link_row(id: i64, doc_hash: &str, rec_hash: &str, body: &str, state: &str) -> DocLinkRow {
    DocLinkRow {
        id,
        profile_id: 1,
        doc_hash: doc_hash.into(),
        rec_hash: rec_hash.into(),
        body: json(body),
        state: state.into(),
        created_by: None,
        created: 10 - id,
    }
}

/// Holds no files
struct NoFiles;

impl records::snapshot::ctx::Attached for NoFiles {
    fn open(
        &self,
        _: &records::snapshot::ctx::FileRef,
    ) -> Result<Box<dyn std::io::Read + '_>, records::snapshot::ctx::FileError> {
        Err(records::snapshot::ctx::FileError::Missing)
    }

    fn exists(&self, file: &records::snapshot::ctx::FileRef) -> bool {
        matches!(
            file,
            records::snapshot::ctx::FileRef::WatchImport { import: Some(9) }
        )
    }

    fn list(
        &self,
        _: records::snapshot::ctx::Listing,
    ) -> Result<Vec<Box<str>>, records::snapshot::ctx::FileError> {
        Ok(Vec::new())
    }

    fn same(
        &self,
        _: &records::snapshot::ctx::FileRef,
        _: &records::snapshot::ctx::FileRef,
    ) -> bool {
        false
    }
}

#[test]
fn a_bill_keeps_its_file_whatever_its_kind() {
    let mut records = records_of(&[(1, "letter", "Statement", "a"), (2, "letter", "Note", "b")]);
    records.rest.insert(
        "oop",
        json(r#"{"bills": [{"id": 5, "file": 1.0}, "x"], "payments": [{"receipt": 7}]}"#),
    );
    assert_eq!(list::bills(&records), BTreeSet::from([1, 7]));
    if let Some(event) = records.events.first_mut() {
        event.rest.insert("doc", json(r#"{"kind": "letter"}"#));
    }
    let listed = list::listed(&records);
    let kinds: Vec<&str> = listed.values().map(|d| d.kind).collect();
    assert_eq!(kinds, ["letter", "letter"]);
    let held = Rows {
        documents: vec![document("a", "pdf", Some(1)), document("b", "pdf", Some(2))],
        imports: vec![import(1, "documents", "{}"), import(2, "documents", "{}")],
        events: vec![event_row(1, 1), event_row(2, 2)],
        ..Rows::default()
    };
    let bills = list::bills(&records);
    let why = list::why_not(&held, &listed, &bills, &BTreeMap::new(), &NoFiles);
    assert_eq!(why, HashMap::from([("a", "bill"), ("b", "ok")]));
    // with no row's Kind, a bill's file is a bill
    if let Some(event) = records.events.first_mut() {
        event.rest.remove("doc");
    }
    let listed = list::listed(&records);
    assert_eq!(listed.get("a").map(|d| d.kind), Some("bill"));
}

#[test]
fn a_document_typed_in_alone_can_be_deleted() {
    let mut held = Rows::default();
    held.imports.extend([
        import(1, "manual", "{}"),
        import(2, "manual", r#"{"problems": ["x"]}"#),
        import(3, "manual", r#"{"upcoming": []}"#),
        import(4, "other", "{}"),
        import(5, "manual", "[]"),
        import(6, "manual", "{}"),
        import(7, "manual", "{}"),
        import(8, "manual", "{}"),
        import(9, "manual", "{}"),
    ]);
    held.events.extend([
        event_row(1, 1),
        event_row(2, 2),
        event_row(3, 3),
        event_row(4, 4),
        event_row(5, 5),
        event_row(6, 6),
        event_row(7, 7),
        event_row(8, 7),
        event_row(9, 8),
        event_row(10, 9),
        event_row(11, 1000),
    ]);
    let body = |kind: &str| EventBody {
        body: object([("k", text(kind))]),
        detail: None,
        cost: None,
    };
    let kinds = [
        "document", "letter", "letter", "letter", "letter", "visit", "document", "document",
        "letter", "letter", "letter",
    ];
    let bodies: Vec<EventBody> = kinds.iter().map(|k| body(k)).collect();
    let typed = list::typed_alone(&held, &bodies);
    assert_eq!(
        typed,
        BTreeMap::from([(1, 1), (3, 3), (7, 7), (8, 9), (9, 10)])
    );
    held.series.extend([records::snapshot::rows::SeriesRow {
        id: 1,
        profile_id: 1,
        import_id: 8,
        key_hash: None,
    }]);
    // a: its import's one record; b: two records; c: with a series; d: with a watch file; e: linked by another
    // import's record; f: no import; g: a connection's
    held.documents.extend([
        document("a", "pdf", Some(1)),
        document("b", "pdf", Some(7)),
        document("c", "pdf", Some(8)),
        document("d", "pdf", Some(9)),
        document("e", "pdf", Some(3)),
        document("f", "pdf", None),
        document("g", "pdf", Some(4)),
    ]);
    if let Some(connection) = held.imports.get_mut(3) {
        connection.origin = "upload".into();
    }
    let listed: IndexMap<Box<str>, list::Doc> = [
        ("a", vec![1]),
        ("b", vec![7]),
        ("c", vec![9]),
        ("d", vec![10]),
        ("e", vec![3, 4]),
        ("f", vec![1]),
        ("g", vec![4]),
    ]
    .into_iter()
    .map(|(doc, events)| (Box::from(doc), doc_of(events)))
    .collect();
    let why = list::why_not(&held, &listed, &BTreeSet::new(), &typed, &NoFiles);
    let mut why: Vec<(&str, &str)> = why.into_iter().collect();
    why.sort_unstable();
    assert_eq!(
        why,
        [
            ("a", "ok"),
            ("b", "import"),
            ("c", "import"),
            ("d", "import"),
            ("e", "linked"),
            ("f", "import"),
            ("g", "import"),
        ]
    );
}

#[test]
fn an_import_with_no_meta_brought_no_lists() {
    let mut held = Rows {
        imports: vec![import(1, "manual", "null")],
        events: vec![event_row(1, 1)],
        ..Rows::default()
    };
    let bodies = [EventBody {
        body: object([("k", text("document"))]),
        detail: None,
        cost: None,
    }];
    assert_eq!(list::typed_alone(&held, &bodies), BTreeMap::from([(1, 1)]));
    // one that holds something else brought who knows what
    held.imports = vec![import(1, "manual", "[]")];
    assert!(list::typed_alone(&held, &bodies).is_empty());
}

#[test]
fn the_list_takes_its_title_date_and_kind_from_the_records() {
    let records = records_of(&[
        (3, "visit", "", "a"),
        (2, "imaging", "  ", "a"),
        (4, "procedure", "Scan of the day", "a"),
        (5, "note", "", "b"),
        (1, "note", "", "b"),
    ]);
    let listed = list::listed(&records);
    let shown: Vec<_> = listed
        .iter()
        .map(|(doc, d)| {
            (
                &**doc,
                d.events.clone(),
                d.title.as_deref(),
                d.t.as_deref(),
                d.kind,
            )
        })
        .collect();
    assert_eq!(
        shown,
        [
            (
                "a",
                vec![2, 3, 4],
                Some("Scan of the day"),
                Some("2026-03-05"),
                "report"
            ),
            // untitled: dated by the first in the details' order
            ("b", vec![1, 5], None, Some("2026-03-06"), "other"),
        ]
    );
    assert_eq!(
        list::events_of(&listed, ["b", "a", "nothing"]),
        [1, 2, 3, 4, 5]
    );
    let mut held = Rows::default();
    held.documents
        .extend([document("b", "txt", None), document("a", "pdf", None)]);
    held.document_text
        .extend([read_text("a", "reading", None, 2)]);
    if let Some(row) = held.documents.first_mut() {
        row.rules_run = 1;
    }
    let links = list::Links::new();
    let why = HashMap::new();
    let size = |path: &str| path.ends_with(".pdf").then_some(12);
    let what = list::Listing {
        records: &records,
        listed: &listed,
        links: &links,
        why: &why,
        reads: reads(false, true),
        size: &size,
    };
    let got = objects(list::listing(&held, &what));
    let want = r#"[
        {"doc": "b", "events": [1, 5], "kind": "other", "cat": null, "ext": "txt", "pages": null,
         "text": "not_read", "size": null, "delete": "import", "links": [], "reading": true},
        {"doc": "a", "events": [2, 3, 4], "kind": "report", "cat": null, "ext": "pdf", "pages": 2,
         "text": "failed", "size": 12, "delete": "import", "links": [], "reading": false}]"#;
    assert_eq!(dumps(&got), dumps(&json(want)));
}

#[test]
fn what_a_document_s_page_says_of_its_text() {
    let mut held = Rows::default();
    held.documents.extend([
        document("a", "pdf", None),
        document("b", "pdf", None),
        document("c", "txt", None),
        document("d", "png", None),
    ]);
    held.document_text.extend([
        read_text("a", "found", Some("made up"), 1),
        read_text("c", "found", Some("not shown"), 1),
        read_text("d", "reading", None, 2),
        read_text("gone", "found", Some("no document"), 1),
    ]);
    let told =
        |doc: &str, reads| search::text_of(&held, doc, reads).map(|m| dumps(&Value::Object(m)));
    let said = |source: &str| Some(dumps(&json(source)));
    assert_eq!(
        told("a", reads(false, true)),
        said(
            r#"{"state": "found", "pages": 2, "read": 1, "capped": "pages", "max_pages": 20,
                "max_minutes": 5, "source": "ocr", "text": "made up"}"#
        )
    );
    assert_eq!(
        told("b", reads(false, true)),
        said(r#"{"state": "waiting"}"#)
    );
    assert_eq!(told("b", reads(false, false)), said(r#"{"state": "off"}"#));
    assert_eq!(
        told("c", reads(false, true)),
        said(r#"{"state": "not_read"}"#)
    );
    assert_eq!(
        told("d", reads(true, true)),
        said(r#"{"state": "waiting"}"#)
    );
    assert_eq!(
        told("d", reads(false, true)),
        said(
            r#"{"state": "failed", "pages": 2, "read": 1, "capped": "pages", "max_pages": 20,
                "max_minutes": 5}"#
        )
    );
    assert_eq!(told("gone", reads(false, true)), None);
    let found: Vec<&str> = search::texts(&held).iter().map(|t| t.doc).collect();
    assert_eq!(found, ["a", "c"]);
    // "b" is still to be read
    assert!(search::still_reading(&held, reads(false, true)));
    assert!(!search::still_reading(&held, reads(false, false)));
    held.documents.remove(1);
    assert!(!search::still_reading(&held, reads(false, true)));
    // "d" was started twice: the phone goes on with it
    assert!(search::still_reading(&held, reads(true, true)));
}

#[test]
fn saved_views_are_the_account_s_on_the_profile() {
    let mut held = Rows::default();
    held.settings.extend([records::snapshot::rows::SettingRow {
        id: 1,
        key: views::KEY.into(),
        profile_id: None,
        user_id: Some(2),
        value: Some(json(r#"{"u1": [{"name": "Mine"}], "u2": "x"}"#)),
        sealed: None,
        changed: 0,
        changed_by: None,
    }]);
    let mine = views::of_profile(&held, 2, "u1");
    assert_eq!(
        dumps(&Value::Array(mine)),
        dumps(&json(r#"[{"name": "Mine"}]"#))
    );
    assert!(views::of_profile(&held, 2, "u2").is_empty());
    assert!(views::of_profile(&held, 3, "u1").is_empty());
    // what an error shows without its words has no name of a view
    let twice = views::check(&json(r#"[{"name": "Private"}, {"name": "private"}]"#));
    let Err(twice) = twice else {
        assert!(twice.is_err());
        return;
    };
    assert!(twice.sentence().contains("private"));
    assert!(!format!("{twice:?}").contains("rivate"));
    let shown = format!("{:?}", LogicError::from(twice));
    assert!(!shown.contains("rivate"), "{shown}");
    let long = views::check(&json(r#"{"name": "x"}"#));
    assert_eq!(
        long.map_err(LogicError::from),
        Err(LogicError::Refused(records::error::Refusal(
            "Saved views are a list."
        )))
    );
}

#[test]
fn a_damaged_row_is_passed_over() -> Result<(), String> {
    let mut records = records_of(&[(1, "letter", "One", "a"), (2, "letter", "Two", "b")]);
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let keys = SourceKeys::from(&world.pepper);
    let key_of = |records: &Records, i: usize| {
        records
            .events
            .get(i)
            .map(records::base::identity::key_of)
            .unwrap_or_default()
    };
    let (one, two) = (key_of(&records, 0), key_of(&records, 1));
    let hash = |key: &str| keys.search(key).unwrap_or_default();
    let mut held = Rows::default();
    held.doc_catalog.extend([
        catalogue_row(1, &one, json(r#"["not an object"]"#)),
        catalogue_row(
            2,
            &two,
            json(
                r#"{"kind": ["x"], "from": 4, "tags": "x", "ruled": 7, "suggest": [1], "filed": false,
                    "odd": true}"#,
            ),
        ),
    ]);
    held.doc_tags.extend([tag_row(3, "tax")]);
    held.doc_rules.extend([
        rule_row(1, 1, r#""not an object""#),
        rule_row(
            2,
            2,
            r#"{"words": 5, "match": ["any"], "tags": "x", "odd": 1}"#,
        ),
    ]);
    // a body that is no object, a reference that is none, and a record that is gone
    held.doc_links.extend([
        link_row(1, &hash(&one), "h1", "5", "linked"),
        link_row(2, &hash(&one), "h2", r#"{"doc": "x", "rec": 5}"#, "linked"),
        link_row(
            3,
            &hash(&one),
            "h3",
            r#"{"doc": "x", "rec": {"type": "event", "key": "nowhere"}}"#,
            "linked",
        ),
        link_row(
            4,
            &hash(&one),
            "h4",
            r#"{"doc": "x", "rec": {"type": "bill", "id": "7"}}"#,
            "linked",
        ),
        link_row(
            5,
            &hash(&one),
            "h5",
            r#"{"doc": "x", "rec": {"type": "lab", "id": 7}}"#,
            "linked",
        ),
        link_row(
            6,
            &hash(&one),
            "h6",
            r#"{"doc": "x", "rec": {"type": "event", "key": "hidden one"}}"#,
            "linked",
        ),
        link_row(
            7,
            &hash(&one),
            "h7",
            r#"{"doc": "x", "rec": {"type": "med", "id": 7}}"#,
            "linked",
        ),
    ]);
    let hidden = BTreeSet::from(["hidden one".to_owned()]);
    let left = catalogue::Left {
        files: &[],
        hidden_keys: &hidden,
    };
    let mut work = Work::default();
    let filed = catalogue::annotate(&mut records, &held, left, &world.ctx(), &mut work)
        .map_err(|e| format!("{e:?}"))?;
    let doc = |i: usize| {
        let mark = records.events.get(i).and_then(|e| e.rest.get("doc"));
        dumps(mark.unwrap_or(&Value::Null))
    };
    assert_eq!(doc(0), dumps(&json(r#"{"kind": "letter", "tags": []}"#)));
    assert_eq!(
        doc(1),
        dumps(&json(
            r#"{"kind": ["x"], "from": 4, "tags": [], "filed": false, "odd": true}"#
        ))
    );
    let links = filed.links.get("a").map(Vec::as_slice).unwrap_or_default();
    let shown = dumps(&links_written(links.get(1..).unwrap_or_default()));
    // oldest first: the rows were written newest last
    assert_eq!(
        shown,
        dumps(&json(
            r#"[{"h": "h7", "type": "med", "id": 7},
                {"h": "h6", "type": "event", "hidden": true},
                {"h": "h3", "type": "event", "gone": true}]"#
        ))
    );
    let mut links = filed.links;
    links::settle(&records, &mut links);
    let gone = |links: &list::Links| {
        links
            .values()
            .flatten()
            .map(|l| (l.hash.to_string(), l.gone))
            .skip(1)
            .take(3)
            .collect::<Vec<_>>()
    };
    let want = [("h7", true), ("h6", false), ("h3", true)];
    assert_eq!(gone(&links), want.map(|(h, g)| (h.to_owned(), g)));
    // the rows go out as they are, the ones no export could take left out or bare
    let (listed, places) = rules::for_export(&held);
    assert!(listed.is_empty() && places.is_empty());
    let (catalogued, tags) = catalogue::for_export(&held, &places);
    assert_eq!(
        dumps(&objects(catalogued.into_iter().take(1))),
        dumps(&array([object([("key", text(&one))])]))
    );
    assert_eq!(
        dumps(&objects(tags)),
        dumps(&json(r#"[{"name": "tax", "colour": 2}]"#))
    );
    let exported = links::for_export(&held);
    assert_eq!(exported.len(), 5);
    assert_eq!(rules::listing(&held).len(), 2);
    assert_eq!(catalogue::tag_counts(&held), HashMap::new());
    Ok(())
}

#[test]
fn a_record_that_is_there_is_not_gone() {
    let mut records = Records::default();
    for (part, source) in [
        ("oop", r#"{"bills": [{"id": 1}], "plans": [{"id": 2}]}"#),
        ("followups", r#"[{"id": 3}]"#),
        ("requests", r#"[{"id": 4}]"#),
        ("journal", r#"[{"id": 5}]"#),
        ("appeals", r#"[{"id": 6}]"#),
        ("medications", r#"[{"own": {"id": 7}}, {"id": 8}]"#),
    ] {
        records.rest.insert(part, json(source));
    }
    let link = |kind: &str, id: i64| list::Link {
        hash: "h".into(),
        kind: kind.into(),
        id: Some(int(id)),
        import: false,
        gone: false,
        hidden: false,
    };
    let kinds = [
        "bill", "plan", "followup", "request", "journal", "appeal", "med", "event",
    ];
    let mut links = list::Links::new();
    let there: Vec<list::Link> = kinds.iter().zip(1..).map(|(k, id)| link(k, id)).collect();
    let absent: Vec<list::Link> = kinds.iter().map(|k| link(k, 8)).collect();
    links.insert("there".into(), there);
    links.insert("absent".into(), absent);
    links::settle(&records, &mut links);
    let gone = |doc: &str| -> Vec<bool> {
        let held = links.get(doc).map(Vec::as_slice).unwrap_or_default();
        held.iter().map(|l| l.gone).collect()
    };
    assert_eq!(gone("there"), [false; 8]);
    assert_eq!(
        gone("absent"),
        [true, true, true, true, true, true, true, false]
    );
}

#[test]
fn key_documents_on_the_card() {
    let mut records = records_of(&[
        (1, "document", "a", ""),
        (2, "document", "b", ""),
        (3, "document", "c", ""),
        (4, "document", "d", ""),
        (5, "document", "e", ""),
        (6, "document", "f", ""),
    ]);
    let marks = [
        r#"{"kind": "dnr"}"#,
        r#"{"kind": "dnr", "kept": "the desk"}"#,
        r#"{"kind": "other", "kept": ""}"#,
        r#"{"kind": "nothing", "kept": "x"}"#,
        r#"{"kind": "poa", "kept": "x"}"#,
        r#"{"kind": "dnr", "kept": ""}"#,
    ];
    for (event, mark) in records.events.iter_mut().zip(marks) {
        event.rest.insert("keyDoc", json(mark));
    }
    if let Some(event) = records.events.get_mut(4) {
        event.rest.insert("hidden", Value::Bool(true));
    }
    let want = r#"[
        {"kind": "dnr", "kept": "the desk", "line": "DNR order: on file (kept at the desk)"},
        {"kind": "other", "kept": "", "line": "Key document: on file"}]"#;
    assert_eq!(
        dumps(&objects(catalogue::on_card(&records))),
        dumps(&json(want))
    );
}

#[test]
fn a_rule_applied_says_what_it_would_change() -> Result<(), String> {
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let mut held = Rows::default();
    held.doc_rules.extend([rule_row(
        4,
        1,
        r#"{"words": "scan", "match": "any", "kind": "imaging", "tags": [3]}"#,
    )]);
    held.doc_tags.extend([tag_row(3, "tax")]);
    held.doc_catalog.extend([
        catalogue_row(1, "k2", json(r#"{"kind": "imaging", "tags": [3]}"#)),
        catalogue_row(2, "k3", json(r#"{"from": "Dr. Lin"}"#)),
    ]);
    held.document_text
        .extend([read_text("b", "found", Some("a scan"), 1)]);
    let mut listed = IndexMap::new();
    let mut keys = IndexMap::new();
    for (doc, title, key) in [
        ("a", "Scan one", "k1"),
        ("b", "", "k2"),
        ("c", "Scan three", "k3"),
        ("d", "Scan one again", "k1"),
        ("e", "Other", "k4"),
    ] {
        let entry = list::Doc {
            title: Some(title).filter(|t| !t.is_empty()).map(Box::from),
            ..doc_of(vec![1])
        };
        listed.insert(Box::from(doc), entry);
        keys.insert(Box::from(doc), key.to_owned());
    }
    let ctx = world.ctx();
    let mut work = Work::default();
    let missing = rules::matching(&held, 5, &listed, &keys, &ctx, &mut work);
    assert!(matches!(missing.err(), Some(LogicError::Refused(_))));
    let found =
        rules::matching(&held, 4, &listed, &keys, &ctx, &mut work).map_err(|e| format!("{e:?}"))?;
    assert_eq!(found.keys, ["k1", "k2", "k3"]);
    assert_eq!(found.titles, ["Scan one", "Document", "Scan three"]);
    let changes =
        rules::changes(&held, 4, &found, &ctx, &mut work).map_err(|e| format!("{e:?}"))?;
    let said: Vec<_> = changes
        .iter()
        .map(|c| (c.key.as_str(), c.title.as_str(), c.existed))
        .collect();
    assert_eq!(
        said,
        [("k1", "Scan one", false), ("k3", "Scan three", true)]
    );
    assert_eq!(
        changes.last().map(|c| dumps(&Value::Object(c.was.clone()))),
        Some(dumps(&json(r#"{"from": "Dr. Lin"}"#)))
    );
    assert_eq!(
        changes.last().map(|c| dumps(&Value::Object(c.now.clone()))),
        Some(dumps(&json(
            r#"{"from": "Dr. Lin", "kind": "imaging", "tags": [3],
                "ruled": {"kind": [4, "imaging"], "tags": {"3": 4}}}"#
        )))
    );
    let would = Value::Object(rules::would(&changes, false));
    assert_eq!(
        dumps(&would),
        dumps(&json(
            r#"{"would": {"docs": 2, "tags": 2, "kind": 2, "from": 0}}"#
        ))
    );
    let many: Vec<rules::Change> = (0..rules::NAMED_MOST + 2)
        .map(|i| rules::Change {
            key: String::new(),
            title: i.to_string(),
            existed: false,
            was: Map::new(),
            now: Map::new(),
            did: rules::Did::default(),
        })
        .collect();
    let named = Value::Object(rules::would(&many, true));
    assert_eq!(items(of(&named, "titles")).len(), rules::NAMED_MOST);
    // the rules, as an export carries them
    held.doc_rules
        .push(rule_row(6, 0, r#"{"words": "w", "tags": [9]}"#));
    held.doc_rules.push(rule_row(
        7,
        2,
        r#"{"words": "w", "from": "x", "on": false}"#,
    ));
    let (listed, places) = rules::for_export(&held);
    assert_eq!(places, HashMap::from([(4, 1), (7, 2)]));
    let want = r#"[
        {"match": "any", "field": "either", "words": "scan", "tags": ["tax"], "kind": "imaging", "on": true},
        {"match": "any", "field": "either", "words": "w", "tags": [], "from": "x", "on": false}]"#;
    assert_eq!(dumps(&objects(listed)), dumps(&json(want)));
    held.doc_catalog.clear();
    held.doc_catalog.extend([catalogue_row(
        1,
        "k1",
        json(
            r#"{"tags": [3, 9], "ruled": {"kind": [4, "imaging"], "from": [6, "x"], "tags": {"3": 7, "9": 4}}}"#,
        ),
    )]);
    let (catalogued, _) = catalogue::for_export(&held, &places);
    assert_eq!(
        dumps(&objects(catalogued)),
        dumps(&json(
            r#"[{"key": "k1", "tags": ["tax"],
                 "ruled": {"kind": [1, "imaging"], "from": [0, "x"], "tags": [["tax", 2]]}}]"#
        ))
    );
    Ok(())
}

/// Twenty records holding one file with a long note
#[test]
fn past_the_limit_the_note_is_left_off_the_records_it_is_repeated_on() -> Result<(), String> {
    let events: Vec<(i64, &str, &str, &str)> =
        (1..=20).map(|id| (id, "letter", "t", "a")).collect();
    let records = records_of(&events);
    let key = key_at(&records, 0);
    let note = "n".repeat(1000);
    let held = Rows {
        doc_catalog: vec![catalogue_row(1, &key, object([("note", text(&note))]))],
        ..Rows::default()
    };
    let noted = |records: &Records| -> Vec<bool> {
        let of = |e: &records::snapshot::records::Event| match e.rest.get("doc") {
            Some(Value::Object(doc)) => doc.contains_key("note"),
            _ => false,
        };
        records.events.iter().map(of).collect()
    };
    // room for none of the repeats, and for all of them
    for (most, whole) in [(0, 1), (40_000, 20)] {
        let (after, filed) = annotated_within(records.clone(), &held, Work::within(0, most))?;
        assert_eq!(
            noted(&after).iter().filter(|n| **n).count(),
            whole,
            "{most}"
        );
        assert_eq!(noted(&after).first(), Some(&true), "{most}");
        let left: Vec<i64> = (1..=20).skip(whole).collect();
        assert_eq!(filed.left_off, left, "{most}");
        let last = mark(&after, 19, "doc");
        assert!(
            last.contains("\"kind\"") && last.contains("\"tags\""),
            "{last}"
        );
    }
    // room for some of them
    let (after, filed) = annotated_within(records, &held, Work::within(0, 10_000))?;
    let whole = noted(&after).iter().filter(|n| **n).count();
    assert!(
        (2..20).contains(&whole) && filed.left_off.len() == 20 - whole,
        "{whole}"
    );
    Ok(())
}

#[test]
fn a_record_s_kind_and_title_give_a_document_its_own() {
    let mut records = records_of(&[
        (3, "contact", "", "a"),
        (1, "study", "First in the records", "b"),
        (2, "note", "Second", "b"),
        (4, "note", "", "c"),
        (5, "note", "", "d"),
        (6, "note", "", "e"),
    ]);
    // the details' order is the one a title is looked for in
    let second = records.details.get("2").cloned().unwrap_or(Value::Null);
    let first = records.details.get("1").cloned().unwrap_or(Value::Null);
    records.details.remove("1");
    records.details.insert("1", first);
    if let Some(Value::Object(scan)) = records.details.get_mut("4") {
        scan.insert("docType", text("57133-1"));
    }
    // neither a details key written with a sign nor details that are no file's name a document
    records.details.insert("+5", second);
    records
        .details
        .insert("6", json(r#"{"type": "note", "url": "/api/documents/f"}"#));
    if let Some(event) = records.events.get_mut(4) {
        event.rest.insert("keyDoc", json(r#"{"kind": "dnr"}"#));
        event.t = Some("sometime".into());
    }
    let listed = list::listed(&records);
    let shown: Vec<_> = listed
        .iter()
        .map(|(doc, d)| (&**doc, d.title.as_deref(), d.t.is_some(), d.kind))
        .collect();
    assert_eq!(
        shown,
        [
            ("a", None, true, "report"),
            ("b", Some("Second"), true, "other"),
            ("c", None, true, "referral"),
            ("d", None, false, "key"),
        ]
    );
    assert_eq!(listed.get("b").map(|d| d.events.clone()), Some(vec![1, 2]));
    let study = records_of(&[(1, "study", "", "a")]);
    let kind = list::listed(&study).get("a").map(|d| d.kind);
    assert_eq!(kind, Some("imaging"));
    // `true` names the record 1
    let mut costs = Records::default();
    costs
        .rest
        .insert("oop", json(r#"{"bills": [{"file": true}]}"#));
    assert_eq!(list::bills(&costs), BTreeSet::from([1]));
}

#[test]
fn only_a_typed_document_is_deleted_on_its_own_and_one_day_s_are_by_id() {
    let held = Rows {
        documents: vec![document("h", "pdf", Some(6))],
        imports: vec![import(6, "manual", "{}")],
        events: vec![event_row(6, 6)],
        ..Rows::default()
    };
    let listed: IndexMap<Box<str>, list::Doc> = [(Box::from("h"), doc_of(vec![6]))].into();
    let why = list::why_not(&held, &listed, &BTreeSet::new(), &BTreeMap::new(), &NoFiles);
    assert_eq!(why, HashMap::from([("h", "import")]));

    let records = records_of(&[(1, "note", "", "z"), (29, "note", "", "a")]);
    let listed = list::listed(&records);
    let held = Rows {
        documents: vec![document("a", "pdf", None), document("z", "pdf", None)],
        ..Rows::default()
    };
    let what = list::Listing {
        records: &records,
        listed: &listed,
        links: &list::Links::new(),
        why: &HashMap::new(),
        reads: reads(false, true),
        size: &|_| None,
    };
    let order: Vec<Value> = list::listing(&held, &what)
        .iter()
        .filter_map(|d| d.get("doc").cloned())
        .collect();
    assert_eq!(dumps(&Value::Array(order)), dumps(&texts_of(["a", "z"])));
}

#[test]
fn a_snippet_is_around_the_first_of_the_longest_words() {
    let text_held = format!("alpha {} gamma", "word ".repeat(40));
    let texts = [search::Text {
        doc: "a",
        text: &text_held,
    }];
    let listed: IndexMap<Box<str>, list::Doc> = [(Box::from("a"), doc_of(vec![1]))].into();
    let mut work = Work::default();
    let found = search::words_found(&texts, &listed, "alpha gamma", &mut work);
    let snippet = found.ok().and_then(|f| f.documents.into_iter().next());
    assert!(snippet.is_some_and(|hit| hit.snippet.starts_with("alpha")));
}

#[test]
fn a_rule_leaves_an_appeal_s_letter_and_runs_in_its_place() {
    let body = json(r#"{"words": "made", "match": "any", "kind": "letter"}"#);
    let rules = [rules::Rule::new(&body, 1, 1)];
    let mut work = Work::default();
    let found = HashSet::from([1]);
    for row in [
        r#"{"kind": "appeal", "filed": false}"#,
        r#"{"kind": "key", "filed": false}"#,
    ] {
        let doc = rules::Matched::Found(&found);
        let ran = rules::run(&rules, &map(row), doc, &HashSet::new(), None, &mut work);
        assert!(
            ran.is_ok_and(|(out, did)| !did.anything() && out == map(row)),
            "{row}"
        );
    }
    // one a rule set may be set again
    let row = map(r#"{"kind": "appeal", "ruled": {"kind": [1, "appeal"]}}"#);
    let doc = rules::Matched::Found(&found);
    let ran = rules::run(&rules, &row, doc, &HashSet::new(), None, &mut work);
    assert!(ran.is_ok_and(|(_, did)| did.kind));
    // a value a list long is not the shorter one recorded
    let body = map(r#"{"kind": ["a", "b"], "ruled": {"kind": [1, ["a"]]}}"#);
    let live = HashSet::from([1]);
    assert_eq!(rules::served_ruled(&body, &live, &HashSet::new()), None);

    let held = Rows {
        doc_rules: vec![
            rule_row(1, 2, r#"{"words": "second"}"#),
            rule_row(2, 1, r#"{"words": "first"}"#),
        ],
        doc_tags: vec![tag_row(1, "b"), tag_row(2, "A")],
        doc_catalog: vec![catalogue_row(1, "k", json(r#"{"tags": [1, 1.0, 2]}"#))],
        ..Rows::default()
    };
    let order: Vec<i64> = rules::load(&held).iter().map(|r| r.id).collect();
    assert_eq!(order, [2, 1]);
    let names: Vec<Box<str>> = catalogue::tags(&held).into_iter().map(|t| t.name).collect();
    assert_eq!(names, [Box::from("A"), Box::from("b")]);
    assert_eq!(
        catalogue::tag_counts(&held),
        HashMap::from([(1, 1), (2, 1)])
    );
}

/// The records annotated with these rows, and what is left besides
fn annotated(
    mut records: Records,
    held: &Rows,
    files_kept: &[(records::snapshot::records::Event, String)],
) -> Result<(Records, links::Filed), String> {
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let hidden = BTreeSet::new();
    let left = catalogue::Left {
        files: files_kept,
        hidden_keys: &hidden,
    };
    let mut work = Work::default();
    let filed = catalogue::annotate(&mut records, held, left, &world.ctx(), &mut work)
        .map_err(|e| format!("{e:?}"))?;
    Ok((records, filed))
}

fn key_at(records: &Records, i: usize) -> String {
    records
        .events
        .get(i)
        .map(records::base::identity::key_of)
        .unwrap_or_default()
}

fn mark(records: &Records, i: usize, part: &str) -> String {
    let mark = records.events.get(i).and_then(|e| e.rest.get(part));
    dumps(mark.unwrap_or(&Value::Null))
}

#[test]
fn a_document_s_row_is_its_first_record_s() -> Result<(), String> {
    let records = records_of(&[(2, "letter", "Two", "a"), (1, "letter", "One", "a")]);
    let (two, one) = (key_at(&records, 0), key_at(&records, 1));
    let held = Rows {
        doc_catalog: vec![
            catalogue_row(1, &two, json(r#"{"note": "two's"}"#)),
            catalogue_row(
                2,
                &one,
                json(r#"{"note": "one's", "suggest": {"title": "x"}}"#),
            ),
        ],
        ..Rows::default()
    };
    let (records, filed) = annotated(records, &held, &[])?;
    assert_eq!(filed.keys.get("a"), Some(&one));
    // a suggestion shows only in the Inbox
    let want = json(r#"{"note": "one's", "kind": "letter", "tags": []}"#);
    assert_eq!(mark(&records, 0, "doc"), dumps(&want));
    Ok(())
}

#[test]
fn a_row_kept_under_a_record_that_is_hidden_still_counts() -> Result<(), String> {
    let mut all = records_of(&[(1, "letter", "Hidden", "a"), (2, "letter", "Shown", "a")]);
    let (hidden, shown) = (key_at(&all, 0), key_at(&all, 1));
    let away = all.events.remove(0);
    let files_kept = [(away, "/api/documents/a".to_owned())];
    let row = |key: &str, note: &str| catalogue_row(1, key, object([("note", text(note))]));
    let note = |rows_held: Vec<DocCatalogRow>| -> Result<(Option<String>, String), String> {
        let held = Rows {
            doc_catalog: rows_held,
            ..Rows::default()
        };
        let (records, filed) = annotated(all.clone(), &held, &files_kept)?;
        let key = filed.keys.get("a").cloned();
        Ok((key, mark(&records, 0, "doc")))
    };
    let said = |note: &str| {
        let want = object([
            ("note", text(note)),
            ("kind", text("letter")),
            ("tags", array([])),
        ]);
        dumps(&want)
    };
    // the hidden record is the first: its row, where it has one or neither has
    let (key, got) = note(vec![row(&hidden, "first")])?;
    assert_eq!((key.as_ref(), got), (Some(&hidden), said("first")));
    assert_eq!(note(Vec::new())?.0.as_ref(), Some(&hidden));
    // only the record shown has a row: that one
    let (key, got) = note(vec![row(&shown, "shown")])?;
    assert_eq!((key.as_ref(), got), (Some(&shown), said("shown")));
    Ok(())
}

/// What Sanguity read in a file, pointing at the document read
fn scan_of(records: &mut Records, id: i64, source: &str) {
    let details = object([("scan", json(source))]);
    records.details.insert(id.to_string(), details);
}

#[test]
fn a_result_read_from_a_document_links_to_it() -> Result<(), String> {
    let mut records = records_of(&[
        (1, "letter", "One", "a"),
        (2, "lab", "Read from it", ""),
        (3, "letter", "Other", "b"),
    ]);
    let key = key_at(&records, 0);
    let source = format!(r#"{{"doc": "gone", "key": {}}}"#, dumps(&text(&key)));
    scan_of(&mut records, 2, &source);
    let (after, filed) = annotated(records, &Rows::default(), &[])?;
    let scanned = after.details.get("2").map(dumps);
    let want = object([("doc", text("a")), ("key", text(&key))]);
    assert_eq!(scanned, Some(dumps(&object([("scan", want)]))));
    let linked = |doc: &str, filed: &links::Filed| filed.links.get(doc).map_or(0, Vec::len);
    assert_eq!((linked("a", &filed), linked("b", &filed)), (2, 1));

    // a key two records of other files have names neither
    let mut records = records_of(&[
        (1, "letter", "Same", "a"),
        (3, "letter", "Same", "b"),
        (2, "lab", "Read from it", ""),
    ]);
    for i in 0..2 {
        if let Some(event) = records.events.get_mut(i) {
            event.t = Some("2026-03-01".into());
            event.rest.insert("key", text("one"));
        }
    }
    let key = key_at(&records, 0);
    assert_eq!(key, key_at(&records, 1));
    let source = format!(r#"{{"doc": "gone", "key": {}}}"#, dumps(&text(&key)));
    scan_of(&mut records, 2, &source);
    let (_, filed) = annotated(records, &Rows::default(), &[])?;
    assert_eq!((linked("a", &filed), linked("b", &filed)), (1, 1));
    Ok(())
}

#[test]
fn a_person_s_link_is_taken_away_only_where_sanguity_made_it() -> Result<(), String> {
    let records = records_of(&[(1, "letter", "One", "a")]);
    let key = key_at(&records, 0);
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let keys = SourceKeys::from(&world.pepper);
    let doc = keys.search(&key).unwrap_or_default();
    let bill = r#"{"doc": "x", "rec": {"type": "bill", "id": 7}}"#;
    let none = r#"{"doc": "x", "rec": {"type": "bill", "id": 0}}"#;
    let held = Rows {
        doc_links: vec![
            // the larger id is the older row here
            link_row(2, &doc, "mine", bill, "linked"),
            link_row(1, &doc, "mine", bill, "unlinked"),
            link_row(3, &doc, "zero", none, "linked"),
        ],
        ..Rows::default()
    };
    let (_, filed) = annotated(records, &held, &[])?;
    let shown: Vec<&str> = filed
        .links
        .get("a")
        .map(Vec::as_slice)
        .unwrap_or_default()
        .iter()
        .map(|l| &*l.kind)
        .collect();
    assert_eq!(shown, ["event", "bill"]);
    Ok(())
}

/// Records of one key, each with a file of its own, all given the one row
#[test]
fn a_row_given_to_many_files_is_repeated_only_within_the_limit() -> Result<(), String> {
    let events: Vec<(i64, &str, &str, &str)> =
        (1..=20).map(|id| (id, "letter", "t", "a")).collect();
    let mut records = records_of(&events);
    for event in &mut records.events {
        event.rest.insert("key", text("one"));
    }
    for id in 1..=20 {
        let url = format!("elsewhere/{id}");
        let file = object([("type", text("file")), ("url", text(&url))]);
        records.details.insert(id.to_string(), file);
    }
    let key = key_at(&records, 0);
    let note = "n".repeat(1000);
    let held = Rows {
        doc_catalog: vec![catalogue_row(1, &key, object([("note", text(&note))]))],
        ..Rows::default()
    };
    // the row and the record's copy of it are counted for each file after the first
    for (most, all) in [(0, false), (30_000, false), (60_000, true)] {
        let (after, filed) = annotated_within(records.clone(), &held, Work::within(0, most))?;
        assert_eq!(filed.left_off.is_empty(), all, "{most}");
        assert!(mark(&after, 0, "doc").contains("nnn"), "{most}");
        assert_eq!(mark(&after, 19, "doc").contains("nnn"), all, "{most}");
    }
    Ok(())
}

fn annotated_within(
    mut records: Records,
    held: &Rows,
    mut work: Work,
) -> Result<(Records, links::Filed), String> {
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let hidden = BTreeSet::new();
    let left = catalogue::Left {
        files: &[],
        hidden_keys: &hidden,
    };
    let filed = catalogue::annotate(&mut records, held, left, &world.ctx(), &mut work)
        .map_err(|e| format!("{e:?}"))?;
    Ok((records, filed))
}

/// A long document id copied into the details of each result read from it, and counted there
#[test]
fn a_document_s_id_is_counted_before_it_is_put_in_the_details() -> Result<(), String> {
    let doc = "d".repeat(1000);
    let mut records = records_of(&[
        (1, "letter", "One", &doc),
        (2, "lab", "Read from it", ""),
        (3, "lab", "Also read from it", ""),
    ]);
    let key = key_at(&records, 0);
    let source = format!(r#"{{"doc": "gone", "key": {}}}"#, dumps(&text(&key)));
    scan_of(&mut records, 2, &source);
    scan_of(&mut records, 3, &source);
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let hidden = BTreeSet::new();
    let left = catalogue::Left {
        files: &[],
        hidden_keys: &hidden,
    };
    // the id as it is found, and as it is written, for each of the two
    for (most, fits) in [(3999, false), (4000, true)] {
        let mut work = Work::within(0, most);
        let mut records = records.clone();
        let filed = catalogue::annotate(
            &mut records,
            &Rows::default(),
            left,
            &world.ctx(),
            &mut work,
        );
        assert_eq!(filed.is_ok(), fits, "{most}");
    }
    Ok(())
}

#[test]
fn a_person_s_links_reach_a_document_and_an_event_by_any_of_their_keys() -> Result<(), String> {
    let mut records = records_of(&[(1, "letter", "As shown", "a"), (2, "note", "Tidied", "")]);
    for event in &mut records.events {
        event
            .rest
            .insert("orig", json(r#"{"title": "As imported"}"#));
    }
    let marked = |i: usize| {
        records
            .events
            .get(i)
            .map(records::base::identity::marked_keys)
            .unwrap_or_default()
    };
    let (doc_keys, event_keys) = (marked(0), marked(1));
    assert!(doc_keys.len() > 1 && event_keys.len() > 1);
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let keys = SourceKeys::from(&world.pepper);
    let hash = |key: Option<&String>| key.and_then(|k| keys.search(k)).unwrap_or_default();
    let (first, last) = (hash(doc_keys.first()), hash(doc_keys.last()));
    // the link Sanguity makes, and one to an event by the key it is shown with
    let made = links::event_reference(doc_keys.first().map_or("", String::as_str));
    let other = links::event_reference(event_keys.last().map_or("", String::as_str));
    let body = |reference: &Value| dumps(&object([("doc", text("x")), ("rec", reference.clone())]));
    let made_hash = links::rec_hash(&keys, &made);
    let other_hash = links::rec_hash(&keys, &other);
    let shown = |rows_held: Vec<DocLinkRow>| -> Result<String, String> {
        let held = Rows {
            doc_links: rows_held,
            ..Rows::default()
        };
        let (_, filed) = annotated(records.clone(), &held, &[])?;
        let links = filed.links.get("a").map(Vec::as_slice).unwrap_or_default();
        Ok(dumps(&links_written(links)))
    };
    let ours = format!(r#"{{"h": "{made_hash}", "type": "event", "id": 1, "from": "import"}}"#);
    // one equal to Sanguity's own is listed once
    let got = shown(vec![link_row(
        1,
        &first,
        &made_hash,
        &body(&made),
        "linked",
    )])?;
    assert_eq!(got, dumps(&json(&format!("[{ours}]"))));
    let got = shown(vec![link_row(
        1,
        &last,
        &other_hash,
        &body(&other),
        "linked",
    )])?;
    let want = format!(r#"[{ours}, {{"h": "{other_hash}", "type": "event", "id": 2}}]"#);
    assert_eq!(got, dumps(&json(&want)));
    // taken away under one key, and linked again under another
    let got = shown(vec![
        link_row(2, &first, &made_hash, &body(&made), "unlinked"),
        link_row(1, &last, &made_hash, &body(&made), "linked"),
    ])?;
    let want = format!(r#"[{{"h": "{made_hash}", "type": "event", "id": 1}}]"#);
    assert_eq!(got, dumps(&json(&want)));
    Ok(())
}

#[test]
fn a_link_alone_keeps_a_document_under_the_record_shown() -> Result<(), String> {
    let mut all = records_of(&[(1, "letter", "Hidden", "a"), (2, "letter", "Shown", "a")]);
    let shown = key_at(&all, 1);
    let away = all.events.remove(0);
    let files_kept = [(away, "/api/documents/a".to_owned())];
    let world = world(&crate::common::recorded::case("server/made/person"))?;
    let keys = SourceKeys::from(&world.pepper);
    let hash = keys.search(&shown).unwrap_or_default();
    let held = Rows {
        doc_links: vec![link_row(1, &hash, "h", "{}", "unlinked")],
        ..Rows::default()
    };
    let (_, filed) = annotated(all, &held, &files_kept)?;
    assert_eq!(filed.keys.get("a"), Some(&shown));
    Ok(())
}

#[test]
fn a_message_carries_a_key_document_and_tags_go_by_name_without_capitals() -> Result<(), String> {
    let mut records = records_of(&[(1, "message", "Sent", "")]);
    let key = key_at(&records, 0);
    let row = json(r#"{"kind": "key", "keyKind": "dnr", "kept": "the desk"}"#);
    let held = Rows {
        doc_catalog: vec![catalogue_row(1, &key, row)],
        doc_tags: vec![tag_row(1, "B"), tag_row(2, "a")],
        ..Rows::default()
    };
    (records, _) = annotated(records, &held, &[])?;
    let want = json(r#"{"kind": "dnr", "kept": "the desk"}"#);
    assert_eq!(mark(&records, 0, "keyDoc"), dumps(&want));
    let names: Vec<Box<str>> = catalogue::tags(&held).into_iter().map(|t| t.name).collect();
    assert_eq!(names, [Box::from("a"), Box::from("B")]);
    Ok(())
}

#[test]
fn a_phrase_counts_the_place_it_is_looked_for_in() {
    let body = json(r#"{"words": "made up", "match": "phrase", "field": "text"}"#);
    let rule = rules::Rule::new(&body, 1, 1);
    let mut work = Work::default();
    let doc = rules::prepared("", Some("some made up words"), &mut work);
    let Ok(doc) = doc else {
        assert!(doc.is_ok());
        return;
    };
    // " made up " and " some made up words "
    let mut work = Work::within(9 + 20, 0);
    assert_eq!(rules::matches(&rule, &doc, &mut work), Ok(true));
    let mut work = Work::within(9 + 19, 0);
    assert!(rules::matches(&rule, &doc, &mut work).is_err());
}

#[test]
fn of_two_rules_at_one_position_the_lower_id_is_the_earlier() {
    let body = json(r#"{"words": "made", "match": "any", "kind": "letter"}"#);
    let mut work = Work::default();
    let found = HashSet::from([2]);
    let doc = rules::Matched::Found(&found);
    for (holder, set) in [(1, false), (3, true)] {
        let row = map(&format!(
            r#"{{"kind": "bill", "ruled": {{"kind": [{holder}, "bill"]}}}}"#
        ));
        // the holder, which doesn't match now, at the same position
        let all = [
            rules::Rule::new(&Value::Null, holder, 1),
            rules::Rule::new(&body, 2, 1),
        ];
        let ran = rules::run(&all, &row, doc, &HashSet::new(), None, &mut work);
        assert_eq!(ran.map(|(_, did)| did.kind), Ok(set), "{holder}");
    }
}

#[test]
fn the_phone_reads_more_pages_and_the_limits_are_these() {
    let held = Rows {
        documents: vec![document("a", "pdf", None)],
        document_text: vec![read_text("a", "found", Some("made up"), 1)],
        ..Rows::default()
    };
    for (phone, pages) in [(true, 100), (false, 20)] {
        let told = search::text_of(&held, "a", reads(phone, true));
        let max = told.and_then(|t| t.get("max_pages").cloned());
        assert_eq!(max, Some(int(pages)));
    }
    let over = Err(LogicError::TooMuch(Limit::Documents));
    // 8 GiB looked through, in pieces a 32-bit length holds, and 64 MiB copied
    let mut work = Work::default();
    for _ in 0..8 {
        assert_eq!(work.look(1 << 30), Ok(()));
    }
    assert_eq!(work.look(1), over);
    assert_eq!(work.copy(64 << 20), Ok(()));
    assert_eq!(work.copy(1), over);
}

#[test]
fn a_name_past_200_characters_is_passed_over() {
    for (length, found) in [(200, true), (201, false)] {
        let name = format!("{} Clinic", "a".repeat(length - 7));
        let names = vec![name.clone()];
        let mut work = Work::default();
        let got = suggest::provider(&format!("at {name} today"), &names, &mut work);
        assert_eq!(got.map(|g| g.is_some()), Ok(found), "{length}");
    }
}

#[test]
fn each_stored_document_of_one_row_keeps_its_own_entry_whole() -> Result<(), String> {
    let mut records = records_of(&[
        (1, "letter", "One", "a"),
        (2, "letter", "Two", "b"),
        (3, "letter", "Again", "b"),
    ]);
    for event in &mut records.events {
        event.rest.insert("key", text("one"));
    }
    let key = key_at(&records, 0);
    let held = Rows {
        doc_catalog: vec![catalogue_row(1, &key, json(r#"{"note": "kept"}"#))],
        ..Rows::default()
    };
    let (after, filed) = annotated_within(records, &held, Work::within(0, 0))?;
    let noted: Vec<bool> = (0..3)
        .map(|i| mark(&after, i, "doc").contains("kept"))
        .collect();
    assert_eq!(noted, [true, true, false]);
    assert_eq!(filed.left_off, [3]);
    Ok(())
}

/// A damaged row's values too large for the catalogue, and what it doesn't keep, are left off with the note
#[test]
fn a_repeated_entry_holds_only_what_the_catalogue_keeps() -> Result<(), String> {
    let records = records_of(&[(1, "letter", "One", "a"), (2, "letter", "Two", "a")]);
    let long = "f".repeat(17_000);
    let key = key_at(&records, 0);
    let row = object([
        ("from", text(&long)),
        ("odd", int(1)),
        ("kept", text("here")),
    ]);
    let held = Rows {
        doc_catalog: vec![catalogue_row(1, &key, row)],
        ..Rows::default()
    };
    let (after, filed) = annotated_within(records.clone(), &held, Work::within(0, 0))?;
    let first = mark(&after, 0, "doc");
    assert!(first.contains("odd") && first.contains("fff"));
    let want = json(r#"{"kept": "here", "kind": "letter", "tags": []}"#);
    assert_eq!(mark(&after, 1, "doc"), dumps(&want));
    assert_eq!(filed.left_off, [2]);
    // nothing to leave off: not said to be
    let (_, filed) = annotated_within(records, &Rows::default(), Work::within(0, 0))?;
    assert!(filed.left_off.is_empty());
    Ok(())
}
