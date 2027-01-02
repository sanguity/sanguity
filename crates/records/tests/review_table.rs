//! The review of an upload against made-up profiles, held to what 0.4.2's preview.py makes of them
//! (tools/pycompat_tables/records_review.py)

mod common;

use std::collections::BTreeMap;
use std::io::Read;

use common::canon;
use common::recorded::{World, case, parsed, world};
use flate2::read::GzDecoder;
use pycompat::json::{Int, Object, Value};
use records::assemble::{Mode, assemble};
use records::error::Table;
use records::review::plan::{self, Dups, Store};
use records::snapshot::records::Records;
use records::snapshot::rows::Rows;

const LINES: usize = 442;

/// A profile's tables, which a reader asks for whether or not they hold any
const TABLES: &str = "activity calendar_feeds claim_appeals connect_pending connections cost_bills cost_marks \
cost_plans csv_maps doc_catalog doc_links doc_rules doc_tags document_text documents edits events family_entries \
followups import_undos imports insurance_plans jobs journal journal_photos journal_spots labmap_changes labmaps \
latest_seen look_marks med_doses med_entries med_reminders med_supply memberships news_seen notify_optins notify_sent \
notify_topics outside_contacts profiles records_requests results same_results series settings share_links sync_changes \
sync_removed sync_skipped unit_choices upload_files uploads users visit_prep_items visit_preps";

fn object(v: Option<&Value>) -> Object {
    match v {
        Some(Value::Object(o)) => o.clone(),
        _ => Object::new(),
    }
}

fn list(v: Option<&Value>) -> Vec<Value> {
    match v {
        Some(Value::Array(a)) => a.clone(),
        _ => Vec::new(),
    }
}

fn text(v: Option<&Value>) -> Option<&str> {
    match v {
        Some(Value::Str(s)) => Some(s),
        _ => None,
    }
}

/// Keys in order, as the answers are written
fn sorted(v: &Value) -> Value {
    match v {
        Value::Object(o) => {
            let by: BTreeMap<&str, Value> =
                o.iter().map(|(k, v)| (k.as_str(), sorted(v))).collect();
            Value::Object(by.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
        }
        Value::Array(a) => Value::Array(a.iter().map(sorted).collect()),
        v => v.clone(),
    }
}

fn int(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn rows_of(layer: Option<&Value>) -> Result<Rows, String> {
    let mut layer = object(layer);
    for table in pycompat::text::split(TABLES) {
        if layer.get(table).is_none() {
            layer.insert(table, Value::Array(Vec::new()));
        }
    }
    Rows::read(Value::Object(layer)).map_err(|e| e.to_string())
}

fn assembled(world: &World, rows: &Rows) -> Result<Records, String> {
    let mut rows = rows.clone();
    let bodies = rows.take_bodies().map_err(|e| e.to_string())?;
    let rev = |table: Table, id: i64| format!("{}{id}", table.0);
    let put = assemble(bodies, &rows, &world.ctx(), Mode::Shown, &rev);
    let put = put.map_err(|e| e.to_string())?;
    Ok(put.map(|a| (**a.records()).clone()).unwrap_or_default())
}

fn keys(data: &Value) -> Value {
    let data = object(Some(data));
    let key = |x: &Value| object(Some(x)).get("key").cloned().unwrap_or(Value::Null);
    let events = list(data.get("events")).iter().map(key).collect();
    let mut lists = Object::new();
    let named = data.iter().map(|(k, v)| (k.as_str(), v));
    for (name, value) in named.collect::<Vec<_>>() {
        match value {
            Value::Array(entries) if !["events", "details", "labs", "costs"].contains(&name) => {
                lists.insert(
                    name.to_owned(),
                    Value::Array(entries.iter().map(key).collect()),
                );
            }
            Value::Object(inner) if name == "outOfPocket" => {
                let payments = list(inner.get("payments")).iter().map(key).collect();
                lists.insert("outOfPocket.payments", Value::Array(payments));
            }
            _ => {}
        }
    }
    Value::Array(vec![Value::Array(events), Value::Object(lists)])
}

fn held(of: &BTreeMap<i64, BTreeMap<&'static str, usize>>) -> Value {
    let kinds = |of: &BTreeMap<&str, usize>| {
        Value::Object(of.iter().map(|(k, n)| ((*k).to_owned(), int(*n))).collect())
    };
    Value::Object(of.iter().map(|(i, v)| (i.to_string(), kinds(v))).collect())
}

/// What is made here of one line, by the name of each answer
fn made(world: &World, asked: &Object) -> Result<Vec<(&'static str, Value)>, String> {
    let err = |e: records::LogicError| e.to_string();
    let rows = rows_of(asked.get("rows"))?;
    let ctx = world.ctx();
    let store = Store::new(&rows, &ctx).map_err(err)?;
    let fmt = text(asked.get("fmt")).unwrap_or_default();
    let mut data = asked.get("data").cloned().unwrap_or(Value::Null);
    let mut out = Vec::new();
    let day = text(asked.get("day"));
    if day.is_some() {
        plan::dated(&mut data, day);
        out.push(("dated", data.clone()));
    }
    let whole = asked.get("whole").filter(|w| **w != Value::Null);
    let source = text(asked.get("source"));
    let sent = data.clone();
    let dups = plan::find(&store, fmt, &mut data, whole, source).map_err(err)?;
    out.push(("keys", keys(&data)));
    out.push(("find", dups.value()));
    let none = Value::Null;
    if whole.is_none() {
        let records = assembled(world, &rows)?;
        let c = plan::compose(&store, &records, fmt, &sent, &none, &none).map_err(err)?;
        out.push(("possible", Value::Array(c.possible)));
        out.push(("report", Value::Object(c.report)));
    } else {
        out.push(("report", Value::Object(plan::report(&data, &dups))));
    }
    out.push(("held", held(&plan::held_by(&store, &data, &dups))));
    out.push(("updates", int(plan::updates(&dups))));
    out.push(("changes", int(plan::changes(&dups))));
    let adds = |dups: &Dups| Value::Bool(plan::adds_anything(&plan::trim(&data, dups)));
    out.push(("adds", adds(&dups)));
    let gone = asked.get("gone").cloned().unwrap_or(Value::Null);
    let note = plan::withdrawn(&store, &gone).map_err(err)?;
    out.push(("withdrawn", note.map_or(Value::Null, Value::Str)));
    let ticks = list(asked.get("ticks"));
    let ticks: Vec<&str> = ticks.iter().filter_map(|t| text(Some(t))).collect();
    let kept = plan::keep(&store, &data, &dups, &ticks);
    out.push(("keep", kept.value()));
    out.push(("trim", plan::trim(&data, &kept)));
    out.push(("kept_updates", int(plan::updates(&kept))));
    out.push(("kept_changes", int(plan::changes(&kept))));
    out.push(("kept_adds", adds(&kept)));
    out.push(("kept_held", held(&plan::held_by(&store, &data, &kept))));
    Ok(out)
}

/// The answer as compared: a report only in the parts 0.4.2 gives
fn compared(name: &str, mine: &Value, theirs: &Value) -> Value {
    match name {
        // 0.4.2 has no "placed" for a pull's, which places none
        "find" | "keep" if object(Some(theirs)).get("placed").is_none() => {
            let mine = object(Some(mine));
            let held = mine
                .iter()
                .filter(|(k, v)| k.as_str() != "placed" || **v != Value::Object(Object::new()));
            Value::Object(
                held.map(|(k, v)| (k.as_str().to_owned(), v.clone()))
                    .collect(),
            )
        }
        "report" => {
            let mine = object(Some(mine));
            let part = |(k, _): (&pycompat::json::Key, &Value)| {
                let k = k.as_str();
                (k.to_owned(), mine.get(k).cloned().unwrap_or(Value::Null))
            };
            Value::Object(object(Some(theirs)).iter().map(part).collect())
        }
        _ => mine.clone(),
    }
}

#[test]
fn reviews_are_as_the_server_makes_them() -> Result<(), String> {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/records_review.tsv.gz"
    );
    let mut table = String::new();
    let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    GzDecoder::new(file)
        .read_to_string(&mut table)
        .map_err(|e| e.to_string())?;
    let world = world(&case("server/made/person"))?;
    let mut differ = Vec::new();
    let mut lines = 0;
    for (n, line) in table.lines().enumerate() {
        let mut cells = line.split('\t').skip(1);
        let (Some(asked), Some(said)) = (cells.next(), cells.next()) else {
            return Err(format!("line {n}: not three cells"));
        };
        let asked = object(list(Some(&parsed(asked)?)).first());
        let said = object(Some(&parsed(said)?));
        lines += 1;
        let mine = match made(&world, &asked) {
            Ok(mine) => mine,
            Err(e) => {
                differ.push(format!("line {n}: {e}"));
                continue;
            }
        };
        for (name, mine) in mine {
            let theirs = said.get(name).cloned().unwrap_or(Value::Null);
            let mine = canon::dumps(&sorted(&compared(name, &mine, &theirs)));
            let theirs = canon::dumps(&sorted(&theirs));
            if mine != theirs {
                let same = mine.bytes().zip(theirs.bytes());
                let at = same.take_while(|(a, b)| a == b).count();
                let cut = |s: &str| -> String {
                    let from = at.saturating_sub(200);
                    s.chars().skip(from).take(300).collect()
                };
                differ.push(format!(
                    "line {n} {name}\n  here  {}\n  there {}",
                    cut(&mine),
                    cut(&theirs)
                ));
            }
        }
    }
    assert_eq!(lines, LINES);
    assert!(
        differ.is_empty(),
        "{} differ\n{}",
        differ.len(),
        differ
            .iter()
            .take(12)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
    Ok(())
}
