//! The rows, records and settings of a profile, held to what the recorder wrote down from 0.4.2

mod common;

use std::collections::BTreeMap;

use common::canon::{self, Randoms};
use common::recorded::{self, Case, case, cases, files, is_summarised, parsed, rows, same, world};
use pycompat::json::{Int, Value};
use records::snapshot::ctx::{Attached, FileError, FileRef, Listing, Scope, Settings};
use records::snapshot::key::Key;
use records::snapshot::records::{Event, Map, Point, Records, Series};
use records::snapshot::rows::{COLUMNS, Columns, Rows, RowsError, UNKNOWN, unmarked};
use records::snapshot::unread::Unread;
use records::{Edition, Limit, LogicError, Refusal, Table};

/// tests/odd_records.py's ODD: values of another kind than most fields hold
const ODD: [&str; 6] = ["5", r#"{"a": 1}"#, r#""x""#, "[1]", "true", r#"[{"a": 1}]"#];

/// A JSON text's value; one that isn't JSON is a text saying so, which no assertion takes for what it expects
fn json(text: &str) -> Value {
    parsed(text).unwrap_or_else(|e| Value::Str(format!("not JSON: {e}")))
}

/// An object's entries; none for anything else
fn object(value: Value) -> Map {
    match value {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

fn number(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// A rows layer with an empty list for each table it leaves out
fn whole(layer: &str) -> Value {
    let mut layer = object(json(layer));
    for &(table, _) in COLUMNS {
        if !layer.contains_key(table) {
            layer.insert(table, Value::Array(Vec::new()));
        }
    }
    Value::Object(layer)
}

fn read(layer: &str) -> Result<Rows, RowsError> {
    Rows::read(whole(layer))
}

/// How many rows each table of a rows layer holds, and that the rows read hold as many
fn held_as_many(layer: &Value) -> Result<(), String> {
    let Value::Object(layer) = layer else {
        return Err("not a rows layer".to_owned());
    };
    let rows = Rows::read(Value::Object(layer.clone())).map_err(|e| e.to_string())?;
    assert_eq!(rows.unread.total(), 0, "{:?}", rows.unread);
    let cells = |v: &Value| match v {
        Value::Array(items) => items.len(),
        _ => 0,
    };
    let read = [
        ("events", rows.events.len()),
        ("results", rows.results.len()),
        ("series", rows.series.len()),
        ("settings", rows.settings.len()),
        ("users", rows.users.len()),
        ("visit_preps", rows.visit_preps.len()),
    ];
    for (table, n) in read {
        assert_eq!(layer.get(table).map_or(0, cells), n, "{table}");
    }
    let bodies = rows.bodies().map_err(|e| e.to_string())?;
    let held = (
        bodies.events.len(),
        bodies.results.len(),
        bodies.series.len(),
    );
    assert_eq!(
        held,
        (rows.events.len(), rows.results.len(), rows.series.len())
    );
    Ok(())
}

#[test]
fn every_recorded_rows_file_reads() {
    let (mut read, mut hashed) = (0, 0);
    for case in cases("rows").unwrap() {
        let layer = case.value("rows").unwrap();
        if is_summarised(&layer) {
            hashed += 1;
            continue;
        }
        held_as_many(&layer).unwrap();
        assert!(rows(&case).unwrap().is_some(), "{}", case.id);
        read += 1;
    }
    assert!(read >= 180, "{read}");
    // ten years of records, the demo in three zones, and everything in one profile
    assert_eq!(hashed, 5);
    // the rows a review was made from
    let mut reviews = 0;
    for case in cases("matching").unwrap() {
        let Value::Array(each) = case.value("matching").unwrap() else {
            continue;
        };
        for review in each {
            let Value::Object(review) = review else {
                panic!("{}", case.id);
            };
            held_as_many(review.get("rows").unwrap()).unwrap();
            reviews += 1;
        }
    }
    assert!(reviews > 0);
}

#[test]
fn a_column_or_table_that_is_not_known_is_named() {
    let said = |text: &str| read(text).unwrap_err().to_string();
    let user = r#""id": 1, "username": "a", "is_admin": 0, "disabled": 0, "created": 0"#;
    assert_eq!(
        said(&format!(r#"{{"users": [{{{user}, "pw_hash": "x"}}]}}"#)),
        "a column that isn't known: users.pw_hash"
    );
    assert_eq!(
        said(r#"{"passkeys": []}"#),
        "a table that isn't known: passkeys"
    );
    assert_eq!(
        said(r#"{"users": [{"id": 1}]}"#),
        "a column is missing: users.username"
    );
    assert_eq!(said(r#"{"users": {}}"#), "users isn't a list of rows");
    assert_eq!(said(r#"{"users": [1]}"#), "users isn't a list of rows");
    let not_a_layer = Rows::read(json("[]")).unwrap_err();
    assert_eq!(not_a_layer.to_string(), "not an object of tables");
    let rows = read(r#"{"cycle_owed": true, "files": []}"#).unwrap();
    assert!(rows.cycle_owed && rows.users.is_empty() && rows.unread.total() == 0);
    // a value that says neither is taken as owed, and counted
    for odd in ["1", "null", r#""x""#] {
        let rows = read(&format!(r#"{{"cycle_owed": {odd}}}"#)).unwrap();
        assert!(rows.cycle_owed, "{odd}");
        assert_eq!(rows.unread.of("cycle_owed", "cycle_owed"), 1, "{odd}");
    }
}

#[test]
fn a_missing_table_is_named() {
    // the two only a phone's database has may be left out
    for &(table, _) in COLUMNS {
        let mut layer = object(whole("{}"));
        layer = layer
            .into_iter()
            .filter(|(key, _)| key.as_str() != table)
            .collect();
        let read = Rows::read(Value::Object(layer));
        if table == "meta" || table == "sqlite_sequence" {
            assert!(read.is_ok(), "{table}");
        } else {
            let said = read.err().map(|e| e.to_string());
            assert_eq!(said, Some(format!("a table is missing: {table}")));
        }
    }
}

#[test]
fn a_stored_null_a_number_json_cannot_hold_and_a_key_with_a_mark_are_read_back() {
    let layer = json(
        r#"{"settings": [{"id": 1, "key": "k", "profile_id": null, "user_id": null,
            "value": {"~~null": "json"}, "sealed": null, "changed": 0, "changed_by": null}],
            "events": [{"id": 1, "profile_id": 1, "import_id": 1, "body": {"~~a": {"~float": "inf"}, "b": [{"~float": "nan"}]},
            "detail": null, "cost": null, "cost_seq": null, "key_hash": null}]}"#,
    );
    let mut layer = object(layer);
    for &(table, _) in COLUMNS {
        if !layer.contains_key(table) {
            layer.insert(table, Value::Array(Vec::new()));
        }
    }
    let rows = Rows::read(Value::Object(layer)).unwrap();
    let setting = rows.settings.first().unwrap();
    assert!(setting.value == Some(Value::Null) && setting.sealed.is_none());
    let body = &rows.bodies().unwrap().events.first().unwrap().body;
    assert_eq!(
        canon::dumps(body),
        canon::dumps(&Value::Object(object(Value::Object(
            [
                ("~a", Value::Float(f64::INFINITY)),
                ("b", Value::Array(vec![Value::Float(f64::NAN)])),
            ]
            .into_iter()
            .collect()
        ))))
    );
}

/// A row of each table as a recording holds one
fn a_row_of_each() -> Vec<(&'static str, Map)> {
    let mut found: Vec<(&'static str, Map)> = Vec::new();
    // a file that can't be read leaves a table without a row, which the count below notices
    for case in cases("rows").into_iter().flatten() {
        let layer = case.value("rows").unwrap_or(Value::Null);
        if is_summarised(&layer) {
            continue;
        }
        let Value::Object(layer) = layer else {
            continue;
        };
        for &(table, _) in COLUMNS {
            if found.iter().any(|(t, _)| *t == table) {
                continue;
            }
            if let Some(Value::Array(rows)) = layer.get(table)
                && let Some(Value::Object(row)) = rows.first()
            {
                found.push((table, row.clone()));
            }
        }
    }
    found
}

#[test]
fn a_value_of_another_kind_is_counted_not_a_panic() {
    let rows_held = a_row_of_each();
    // connect_pending has a row in no recording
    assert!(rows_held.len() >= COLUMNS.len() - 1, "{}", rows_held.len());
    for (table, row) in &rows_held {
        for column in row.keys() {
            for odd in ODD {
                let mut row = row.clone();
                row.insert(column.as_str().to_owned(), json(odd));
                match Rows::read(one_row(table, row)) {
                    Ok(rows) => {
                        assert!(rows.unread.total() <= 1, "{table}.{}", column.as_str());
                    }
                    Err(e) => assert_eq!(e.to_string(), format!("a row of {table} can't be read")),
                }
            }
        }
    }
    let user = r#""id": "x", "username": 5, "is_admin": [1], "disabled": 0, "created": null"#;
    let setting = r#""id": 1, "key": "k", "profile_id": "x", "user_id": {"a": 1}, "value": [1], "sealed": 5,
        "changed": 0, "changed_by": null"#;
    let meta = r#""k": "a", "sealed": "x", "v": 5"#;
    let rows = read(&format!(
        r#"{{"users": [{{{user}}}], "settings": [{{{setting}}}], "meta": [{{{meta}}}]}}"#
    ))
    .unwrap();
    let counted: Vec<_> = rows.unread.iter().collect();
    assert_eq!(
        counted,
        [
            ("meta", "sealed", 1),
            ("meta", "v", 1),
            ("settings", "profile_id", 1),
            ("settings", "user_id", 1),
            ("users", "created", 1),
            ("users", "id", 1),
            ("users", "is_admin", 1),
            ("users", "username", 1),
        ]
    );
    // whose row it is can't be told, so the row is not there
    assert!(rows.users.is_empty() && rows.settings.is_empty());
    assert_eq!(rows.meta.len(), 1);
    // a column that only describes is as if it held nothing
    let user = r#""id": 1, "username": 5, "is_admin": 0, "disabled": 0, "created": "x""#;
    let rows = read(&format!(r#"{{"users": [{{{user}}}]}}"#)).unwrap();
    let held = rows.users.first().unwrap();
    assert!(held.id == 1 && held.username.is_empty() && held.created == 0);
}

/// A layer holding this one row
fn one_row(table: &str, row: Map) -> Value {
    let mut layer = object(whole("{}"));
    layer.insert(table.to_owned(), Value::Array(vec![Value::Object(row)]));
    Value::Object(layer)
}

/// The columns that say whose a row is, who may see it or what state it is in: the row is left out
const LEFT_OUT: &str = "
activity: id profile_id session_id action item
calendar_feeds: id profile_id user_id token_hash details labs meds internet
claim_appeals: id profile_id
connect_pending: state_hash session_id profile_id client_id connection_id expires
connections: id profile_id client_id state expires first_job disconnected
cost_bills: id profile_id
cost_plans: id profile_id
csv_maps: id profile_id
doc_catalog: id profile_id key
doc_rules: id profile_id
doc_tags: id profile_id
document_text: doc_id state
documents: id profile_id
events: id profile_id
followups: id profile_id
import_undos: id profile_id
imports: id profile_id connection_id
insurance_plans: id profile_id
jobs: id profile_id upload_id state aside
journal: id profile_id
journal_photos: id profile_id entry_id spot_id
journal_spots: id profile_id
labmap_changes: id profile_id series
labmaps: id profile_id
latest_seen: user_id profile_id import_id
med_doses: id profile_id
med_reminders: id profile_id remind paused
med_supply: id profile_id
memberships: user_id profile_id role
meta: k
news_seen: user_id profile_id import_id
notify_optins: user_id profile_id kind
notify_sent: id key user_id profile_id kind state
notify_topics: user_id topic
outside_contacts: id profile_id
profiles: id uid
records_requests: id profile_id
results: id profile_id series_id
series: id profile_id
settings: id key profile_id user_id
share_links: id profile_id created_by token_hash expires revoked internet
sync_changes: id event_id
sync_removed: id
sync_skipped: id connection_id profile_id
unit_choices: id profile_id
upload_files: upload_id
uploads: id profile_id state put_back
users: id is_admin disabled
visit_prep_items: id prep_id profile_id private_to
visit_preps: id profile_id
";

/// The same of rows that hide, end or take back something: nothing is read from the rows
const REFUSED: &str = "
cost_marks: id profile_id target target_key
doc_links: id profile_id doc_hash rec_hash state
edits: id profile_id target target_key action other other_key
family_entries: id profile_id
look_marks: id profile_id kind target
med_entries: id profile_id
same_results: id profile_id pair a_key b_key same
";

/// Who wrote a row and which import brought it: read as an id nothing has, which equals none and is not empty
const ANOTHER: &str = "
activity: actor_id
claim_appeals: created_by changed_by
connections: created_by
cost_bills: created_by changed_by
cost_marks: created_by
cost_plans: created_by changed_by
csv_maps: import_id created_by
doc_catalog: created_by changed_by
doc_links: created_by
doc_rules: created_by changed_by
documents: import_id
edits: created_by
events: import_id
family_entries: created_by changed_by
followups: created_by changed_by
import_undos: import_id by_id
imports: created_by
insurance_plans: created_by changed_by
jobs: created_by import_id confirmed_by
journal: created_by changed_by
journal_photos: created_by
journal_spots: created_by
labmap_changes: created_by
labmaps: created_by changed_by import_id
look_marks: created_by
med_doses: created_by changed_by
med_entries: created_by changed_by
med_reminders: created_by changed_by
med_supply: created_by changed_by
records_requests: import_id created_by changed_by
results: import_id
same_results: created_by
series: import_id
settings: changed_by
sync_changes: import_id meta_import
sync_removed: import_id home_import
sync_skipped: import_id
unit_choices: import_id created_by changed_by
uploads: created_by
visit_prep_items: created_by changed_by
visit_preps: created_by changed_by
";

fn marked(list: &str, table: &str, column: &str) -> bool {
    list.lines()
        .filter_map(|line| line.split_once(": "))
        .any(|(t, columns)| t == table && columns.split(' ').any(|c| c == column))
}

#[test]
fn a_row_of_whom_or_of_what_state_can_t_be_told_is_not_used() {
    let mut held = a_row_of_each();
    let pending = r#"{"state_hash": "h", "session_id": 1, "profile_id": 1, "client_id": 1, "connection_id": null,
        "verifier": "v", "redirect_uri": "u", "scopes": "s", "token_url": "t", "expires": 1, "kinds": null,
        "since": null}"#;
    held.push(("connect_pending", object(json(pending))));
    assert_eq!(held.len(), COLUMNS.len());
    for (table, row) in &held {
        for column in row.keys().map(|k| k.as_str()) {
            let mut row = row.clone();
            row.insert(column.to_owned(), json(r#"{"a": 1}"#));
            let read = Rows::read(one_row(table, row));
            let (left, refused, another) = (
                marked(LEFT_OUT, table, column),
                marked(REFUSED, table, column),
                marked(ANOTHER, table, column),
            );
            match read {
                Err(e) => {
                    assert!(refused, "{table}.{column}: {e}");
                    assert_eq!(e.to_string(), format!("a row of {table} can't be read"));
                }
                Ok(rows) => {
                    assert!(!refused, "{table}.{column}");
                    let kept = rows.columns(table).unwrap().len();
                    assert_eq!(kept, usize::from(!left), "{table}.{column}");
                    if another {
                        let columns = rows.columns(table).unwrap();
                        let held = columns[0].iter().find(|(name, _)| &**name == column);
                        assert!(held.unwrap().1 == Some(number(UNKNOWN)), "{table}.{column}");
                        assert_eq!(rows.unread.total(), 1, "{table}.{column}");
                    }
                }
            }
        }
    }
    // nothing at all, where something must be said
    let row = held.iter().find(|(t, _)| *t == "events").unwrap();
    let mut row = row.1.clone();
    row.insert("profile_id", Value::Null);
    let rows = Rows::read(one_row("events", row)).unwrap();
    assert!(rows.events.is_empty() && rows.bodies().unwrap().events.is_empty());
    assert_eq!(rows.unread.of("events", "profile_id"), 1);
    // an import that can't be told is none there is, and the record stays
    let mut row = held.iter().find(|(t, _)| *t == "events").unwrap().1.clone();
    row.insert("import_id", Value::Null);
    let rows = Rows::read(one_row("events", row)).unwrap();
    assert_eq!(rows.events.first().map(|e| e.import_id), Some(UNKNOWN));
}

/// Each table with no rows, as a database gives them
fn no_rows() -> BTreeMap<&'static str, Vec<Columns>> {
    COLUMNS
        .iter()
        .map(|&(table, _)| (table, Vec::new()))
        .collect()
}

#[test]
fn a_table_not_given_is_named() {
    for &(table, _) in COLUMNS {
        let mut tables = no_rows();
        tables.remove(table);
        let read = Rows::from_tables(tables, false);
        if table == "meta" || table == "sqlite_sequence" {
            assert!(read.is_ok(), "{table}");
        } else {
            assert!(
                matches!(&read, Err(RowsError::MissingTable(Table(t))) if *t == table),
                "{table}"
            );
        }
    }
    let mut tables = no_rows();
    tables.remove("edits");
    let said = Rows::from_tables(tables, false).unwrap_err().to_string();
    assert_eq!(said, "a table is missing: edits");
}

#[test]
fn a_kept_key_tells_a_profile_by_the_time_it_was_made() {
    let today = world(&case("server/made/person")).unwrap().today;
    let key = |created| Key {
        profile: 1,
        rev: 0,
        created,
        today,
        zone: "UTC".into(),
    };
    assert!(key(5) == key(5) && key(5) != key(6));
}

/// A row's columns as a database gives them
fn columns(row: &[(&str, Option<Value>)]) -> Columns {
    row.iter()
        .map(|(name, value)| (Box::from(*name), value.clone()))
        .collect()
}

#[test]
fn plain_values_are_read_as_they_are() {
    let marks = json(r#"{"~~a": {"~float": "inf"}, "b": {"~~null": "json"}}"#);
    let number = |n| Some(number(n));
    let row = columns(&[
        ("id", number(1)),
        ("profile_id", number(1)),
        ("import_id", number(1)),
        ("body", Some(marks.clone())),
        ("detail", None),
        ("cost", Some(Value::Null)),
        ("cost_seq", None),
        ("key_hash", None),
    ]);
    let mut tables = no_rows();
    tables.insert("events", vec![row]);
    let rows = Rows::from_tables(tables, true).unwrap();
    assert!(rows.cycle_owed && rows.events.len() == 1);
    let body = rows.bodies().unwrap().events.first().unwrap();
    assert!(body.body == marks && body.detail.is_none() && body.cost == Some(Value::Null));
    let mut tables = no_rows();
    tables.insert("passkeys", Vec::new());
    let unknown = Rows::from_tables(tables, false).unwrap_err();
    assert_eq!(unknown.to_string(), "a table that isn't known: passkeys");
    let mut tables = no_rows();
    tables.insert("users", vec![columns(&[("id", number(1))])]);
    let short = Rows::from_tables(tables, false).unwrap_err();
    assert_eq!(short.to_string(), "a column is missing: users.username");
}

#[test]
fn rows_give_their_columns_back() {
    let mut read = 0;
    for case in cases("rows").unwrap() {
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let mut tables = BTreeMap::new();
        for &(table, names) in COLUMNS {
            let back = rows.columns(table).unwrap();
            if let Some(row) = back.first() {
                let mut held: Vec<&str> = row.iter().map(|(name, _)| &**name).collect();
                let mut all = names.to_vec();
                held.sort_unstable();
                all.sort_unstable();
                assert_eq!(held, all, "{table}");
            }
            tables.insert(table, back);
        }
        let again = Rows::from_tables(tables, rows.cycle_owed).unwrap();
        assert!(again == rows, "{}", case.id);
        assert!(again.users == rows.users && again.bodies == rows.bodies);
        read += 1;
    }
    assert!(read >= 180, "{read}");
    assert!(Rows::default().columns("passkeys").is_err());
}

#[test]
fn bodies_are_taken_once() {
    let mut rows = crate::rows(&case("server/made/person")).unwrap().unwrap();
    let bodies = rows.take_bodies().unwrap();
    assert!(!bodies.events.is_empty() && !bodies.results.is_empty() && !bodies.series.is_empty());
    assert_eq!(bodies.events.len(), rows.events.len());
    // never an empty profile in their place
    assert_eq!(rows.bodies().err(), Some(LogicError::Taken));
    assert_eq!(rows.take_bodies().err(), Some(LogicError::Taken));
    assert!(rows.bodies.is_none());
    for table in ["events", "results", "series"] {
        let said = rows.columns(table).err();
        assert_eq!(said, Some(RowsError::Taken), "{table}");
    }
    assert!(rows.columns("users").is_ok());
    assert_eq!(
        LogicError::Taken.to_string(),
        "the records' bodies have been taken"
    );
}

#[test]
fn an_event_says_each_of_its_keys() {
    let mut unread = Unread::default();
    let text = r#"{"id": 7, "t": "2026-01-02", "k": "visit", "sub": "s", "title": "A", "imp": 1}"#;
    let mut event = Event::read(object(json(text)), &mut unread);
    for (key, value) in object(json(text)) {
        let got = event.get(key.as_str()).unwrap();
        assert!(*got == value, "{}", key.as_str());
    }
    assert!(event.get("none").is_none());
    (event.title, event.kind) = (None, "lab".into());
    assert!(*event.get("title").unwrap() == Value::Null);
    assert!(*event.get("k").unwrap() == Value::Str("lab".into()));
    // a field with no key in the object yet, and one that holds none
    let mut event = Event::read(object(json(r#"{"x": 1}"#)), &mut unread);
    for key in ["id", "imp", "k", "t", "title"] {
        assert!(event.get(key).is_none(), "{key}");
    }
    event.title = Some("T".into());
    assert!(*event.get("title").unwrap() == Value::Str("T".into()));
}

#[test]
fn many_events_are_taken_away_with_their_details() {
    let mut unread = Unread::default();
    let text = r#"{"events": [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}],
        "details": {"4": "d", "1": "a", "2": "b", "9": "z"}, "x": 1}"#;
    let mut records = Records::read(object(json(text)), &mut unread);
    records.remove_events(&[2, 4, 7].into_iter().collect());
    let written = canon::dumps(&Value::Object(records.write()));
    let expected = r#"{"events": [{"id": 1}, {"id": 3}], "details": {"1": "a", "9": "z"}, "x": 1}"#;
    assert_eq!(written, canon::dumps(&json(expected)));
}

#[test]
fn a_record_of_another_kind_keeps_what_it_holds() {
    for odd in ODD.into_iter().chain(["null"]) {
        let mut unread = Unread::default();
        let event =
            format!(r#"{{"id": {odd}, "imp": {odd}, "k": {odd}, "t": {odd}, "title": {odd}}}"#);
        let series = format!(r#"{{"name": {odd}, "unit": {odd}, "pts": {odd}}}"#);
        let event_read = Event::read(object(json(&event)), &mut unread).write();
        assert_eq!(
            canon::dumps(&Value::Object(event_read)),
            canon::dumps(&json(&event))
        );
        let series_read = Series::read(object(json(&series)), &mut unread).write();
        if !odd.starts_with('[') {
            assert_eq!(
                canon::dumps(&Value::Object(series_read)),
                canon::dumps(&json(&series))
            );
        }
        let records =
            format!(r#"{{"events": {odd}, "details": {odd}, "labs": {odd}, "costs": {odd}}}"#);
        Records::read(object(json(&records)), &mut unread).write();
    }
    let mut unread = Unread::default();
    let event = Event::read(
        object(json(
            r#"{"id": "x", "k": 5, "t": ["a"], "title": true, "imp": 2}"#,
        )),
        &mut unread,
    );
    assert!(event.id == 0 && event.kind.is_empty() && event.t.is_none() && event.title.is_none());
    assert_eq!(event.import, Some(2));
    assert_eq!(unread.total(), 4);
    assert_eq!(unread.of("events", "title"), 1);
    // a result with no time can't be shown
    let mut unread = Unread::default();
    for odd in ["5", "[]", "[5, 1]", r#"["2026-01-01"]"#, "null"] {
        assert!(Point::read(json(odd), &mut unread).is_none(), "{odd}");
    }
    assert_eq!(unread.of("results", "body"), 4);
    // nor one whose second place is no number, as kinds.py's NUMBER takes one
    let mut unread = Unread::default();
    for odd in [
        "null", "true", "false", r#""x""#, r#""inf""#, r#""""#, "[1]", "{}",
    ] {
        let point = format!(r#"["2026-01-01", {odd}, 1]"#);
        assert!(Point::read(json(&point), &mut unread).is_none(), "{odd}");
    }
    assert_eq!(unread.of("results", "body"), 8);
    // a number written as text is one, and stays one
    let point = Point::read(json(r#"["2026-01-01", " 12.5 "]"#), &mut unread).unwrap();
    assert_eq!(point.value, Some(12.5));
    let written = canon::dumps(&point.write());
    assert_eq!(written, canon::dumps(&json(r#"["2026-01-01", 12.5]"#)));
    let infinite = Value::Array(vec![
        Value::Str("2026-01-01".into()),
        Value::Float(f64::INFINITY),
    ]);
    let point = Point::read(infinite, &mut unread).unwrap();
    assert_eq!(point.value, Some(f64::INFINITY));
    assert_eq!(unread.total(), 8);
}

#[test]
fn typed_fields_are_written_at_their_places() {
    let mut unread = Unread::default();
    let text = r#"{"id": 7, "t": "2026-01-02", "k": "visit", "sub": "s", "title": "A", "imp": 1}"#;
    let mut event = Event::read(object(json(text)), &mut unread);
    assert_eq!(
        (event.id, event.kind.as_ref(), event.import),
        (7, "visit", Some(1))
    );
    assert_eq!(event.rest.get("title"), Some(&Value::Null));
    event.title = Some("B".into());
    event.t = None;
    let written = canon::dumps(&Value::Object(event.write()));
    let expected = r#"{"id": 7, "t": null, "k": "visit", "sub": "s", "title": "B", "imp": 1}"#;
    assert_eq!(written, canon::dumps(&json(expected)));
    // a field the object didn't have goes at its end
    let mut event = Event::read(object(json(r#"{"id": 1, "k": "visit"}"#)), &mut unread);
    event.title = Some("T".into());
    let written = canon::dumps(&Value::Object(event.write()));
    assert_eq!(
        written,
        canon::dumps(&json(r#"{"id": 1, "k": "visit", "title": "T"}"#))
    );
    // a number stays whole or not as it was written, until a rule changes it
    let read = |text: &str, unread: &mut Unread| Point::read(json(text), unread).unwrap();
    let mut point = read(r#"["2026-01-02", 82, null]"#, &mut unread);
    assert_eq!((point.t.as_ref(), point.value), ("2026-01-02", Some(82.0)));
    assert_eq!(
        canon::dumps(&point.clone().write()),
        canon::dumps(&json(r#"["2026-01-02", 82, null]"#))
    );
    point.value = Some(82.5);
    assert_eq!(
        canon::dumps(&point.clone().write()),
        canon::dumps(&json(r#"["2026-01-02", 82.5, null]"#))
    );
    point.value = None;
    assert_eq!(
        canon::dumps(&point.write()),
        canon::dumps(&json(r#"["2026-01-02", null, null]"#))
    );
    // none and empty are told apart, and so is a number that is 0
    for text in [
        r#"{"id": 0, "k": "", "t": "", "title": ""}"#,
        r#"{"name": "", "unit": "", "pts": []}"#,
    ] {
        let held = object(json(text));
        let written = if held.contains_key("pts") {
            Series::read(held, &mut unread).write()
        } else {
            Event::read(held, &mut unread).write()
        };
        assert_eq!(
            canon::dumps(&Value::Object(written)),
            canon::dumps(&json(text))
        );
    }
    // nothing is added to records that hold none of the four
    let records = Records::read(object(json(r#"{"a": 1}"#)), &mut unread).write();
    assert_eq!(
        canon::dumps(&Value::Object(records)),
        canon::dumps(&json(r#"{"a": 1}"#))
    );
    assert_eq!(unread.total(), 0);
    // what is no record in its list is left out and counted
    let text = r#"{"events": [5, {"id": 1}], "labs": ["x"], "details": 5, "costs": {}}"#;
    let records = Records::read(object(json(text)), &mut unread);
    assert_eq!((records.events.len(), records.labs.len()), (1, 0));
    for (key, n) in [("events", 1), ("labs", 1), ("details", 1), ("costs", 1)] {
        assert_eq!(unread.of("records", key), n, "{key}");
    }
}

#[test]
fn records_are_written_back_as_they_were_read() {
    let mut read = 0;
    for layer in ["raw", "assembled"] {
        for case in cases(layer).unwrap() {
            let Value::Object(value) = unmarked(case.value(layer).unwrap()) else {
                continue;
            };
            if value.contains_key("summarised") {
                continue;
            }
            let mut unread = Unread::default();
            let events = match value.get("events") {
                Some(Value::Array(events)) => events.len(),
                _ => 0,
            };
            let records = Records::read(value, &mut unread);
            assert_eq!(records.events.len(), events, "{}", case.id);
            let got = canon::dumps(&Value::Object(records.write()));
            assert!(got == case.text(layer).unwrap(), "{} {layer}", case.id);
            read += 1;
        }
    }
    assert!(read >= 150, "{read}");
}

/// The lines of a table: each field a JSON value
fn table(text: &str) -> Vec<Vec<Value>> {
    text.lines()
        .map(|line| line.split('\t').map(json).collect())
        .collect()
}

fn said(value: &Value) -> &str {
    match value {
        Value::Str(text) => text,
        _ => "not a text",
    }
}

#[test]
fn canon_agrees_with_the_recorder() {
    let mut values = 0;
    for line in table(include_str!("data/recorder_canon.tsv")) {
        let [kind, input, written] = line.as_slice() else {
            panic!("another form");
        };
        if said(kind) == "value" {
            // the table's input is Python's json.dumps, its floats and order as the recorder writes them
            assert_eq!(
                canon::dumps(&json(said(input))),
                said(written),
                "{}",
                said(input)
            );
            values += 1;
        }
    }
    assert!(values > 40);
    let hashes = table(include_str!("data/records_canon.tsv"));
    assert!(hashes.len() > 5);
    for line in hashes {
        let [Value::Array(random), input, written] = line.as_slice() else {
            panic!("another form");
        };
        let random: Vec<String> = random.iter().map(|v| said(v).to_owned()).collect();
        let value = json(said(input));
        let sections: Vec<(&str, &Value)> = match &value {
            Value::Object(map) => map.iter().map(|(k, v)| (k.as_str(), v)).collect(),
            other => vec![("value", other)],
        };
        let got = canon::dumps(&canon::summarised(&sections, &value, &random));
        assert_eq!(got, said(written), "{}", said(input));
    }
    let random = Randoms::new(&[
        "abcdefgh".to_owned(),
        "1234567890".to_owned(),
        "short".to_owned(),
    ]);
    assert_eq!(
        random.split("xabcdefghy 1234567890 short"),
        ["x", "abcdefgh", "y 1234567890 short"]
    );
}

#[test]
fn a_layer_is_compared_with_its_random_values_renamed_one_for_one() {
    let case = case("server/made/person");
    let held = case.value("assembled").unwrap();
    assert_eq!(same("assembled", &case, &unmarked(held.clone())), Ok(()));
    let Value::Object(mut other) = held else {
        panic!("not an object");
    };
    other.insert("unitConv", Value::Str("Zebra".into()));
    let found = same("assembled", &case, &Value::Object(other)).unwrap_err();
    assert_eq!(found, "server/made/person assembled: differs at .unitConv");
    // a random value may be another of the same length, the same one everywhere
    let random = case.random().unwrap();
    let page = case.text("page").unwrap();
    let hex = |v: &str| v.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    let given = random
        .iter()
        .find(|v| v.len() >= 8 && hex(v) && page.contains(v.as_str()))
        .unwrap();
    let renamed = case
        .text("page")
        .unwrap()
        .replace(given.as_str(), &"e".repeat(given.len()));
    assert_eq!(same("page", &case, &unmarked(json(&renamed))), Ok(()));
    let twice = case
        .text("page")
        .unwrap()
        .replacen(given.as_str(), &"e".repeat(given.len()), 1);
    if case.text("page").unwrap().matches(given.as_str()).count() > 1 {
        assert!(same("page", &case, &unmarked(json(&twice))).is_err());
    }
}

/// A case of one layer, in a folder of its own
fn made_case(name: &str, random: &str, layer: &str) -> std::io::Result<Case> {
    let folder = std::env::temp_dir().join(format!("records-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&folder)?;
    std::fs::write(folder.join("layer.json"), layer)?;
    std::fs::write(
        folder.join("case.json"),
        format!(r#"{{"random": {random}}}"#),
    )?;
    Ok(Case {
        id: "made".to_owned(),
        folder,
    })
}

#[test]
fn a_random_value_stands_for_one_other_of_its_length_and_kind() {
    let held = canon::dumps(&json(
        r#"{"a": "abcdef01", "b": ["abcdef02", "abcdef01"], "c": "xyzXYZ_-"}"#,
    ));
    let case = made_case("renamed", r#"["abcdef01", "abcdef02", "xyzXYZ_-"]"#, &held).unwrap();
    let got = |a: &str, b: &str, again: &str, c: &str| {
        same(
            "layer",
            &case,
            &json(&format!(
                r#"{{"a": "{a}", "b": ["{b}", "{again}"], "c": "{c}"}}"#
            )),
        )
    };
    assert_eq!(got("11111111", "22222222", "11111111", "ABCabc-_"), Ok(()));
    let refused = [
        got("11111111", "22222222", "33333333", "ABCabc-_"),
        got("11111111", "11111111", "11111111", "ABCabc-_"),
        got("1111111", "22222222", "1111111", "ABCabc-_"),
        got("zzzzzzzz", "22222222", "zzzzzzzz", "ABCabc-_"),
    ];
    for found in refused {
        assert!(found.is_err(), "{found:?}");
    }
    let shorter = same(
        "layer",
        &case,
        &json(r#"{"a": "abcdef01", "b": ["abcdef02"], "c": "xyzXYZ_-"}"#),
    );
    assert_eq!(shorter, Err("made layer: differs at .b".to_owned()));
    std::fs::remove_dir_all(&case.folder).unwrap();
}

#[test]
fn a_large_layer_is_compared_by_its_hashes() {
    let whole = json(r#"{"a": [1, 2], "b": {"c": "d"}}"#);
    let held = canon::summarised(
        &[("a", &json("[1, 2]")), ("b", &json(r#"{"c": "d"}"#))],
        &whole,
        &[],
    );
    let case = made_case("summary", "[]", &canon::dumps(&held)).unwrap();
    assert_eq!(same("layer", &case, &whole), Ok(()));
    let other = same("layer", &case, &json(r#"{"a": [1, 3], "b": {"c": "d"}}"#));
    assert_eq!(other, Err("made layer: section a differs".to_owned()));
    let other = same("layer", &case, &json(r#"{"b": {"c": "d"}, "a": [1, 2]}"#));
    assert_eq!(other, Err("made layer: other sections".to_owned()));
    // sections that agree, of a whole that doesn't
    let (a, b) = (json("[1, 2]"), json(r#"{"c": "d"}"#));
    let other = recorded::same_hashes("layer", &case, &[("a", &a), ("b", &b)], &a);
    assert_eq!(other, Err("made layer: the whole differs".to_owned()));
    std::fs::remove_dir_all(&case.folder).unwrap();
}

#[test]
fn errors_print_no_record_text() {
    const MARK: &str = "Zebra Marker 41";
    let mut printed = Vec::new();
    let layers = [
        format!(r#"{{"users": [{{"{MARK}": 1}}]}}"#),
        format!(r#"{{"{MARK}": []}}"#),
        format!(r#"{{"users": ["{MARK}"]}}"#),
        format!(r#""{MARK}""#),
    ];
    for layer in layers {
        let e = Rows::read(json(&layer)).unwrap_err();
        printed.push(format!("{e} {e:?}"));
    }
    let errors = [
        LogicError::TooMuch(Limit::Pairs),
        LogicError::Unreadable(Table("events")),
        LogicError::Refused(Refusal("Not that.")),
    ];
    assert_eq!(
        errors.map(|e| e.to_string()),
        [
            "too much to work out: Pairs",
            "a row of events can't be read",
            "Not that.",
        ]
    );
    let user = format!(
        r#"{{"users": [{{"id": 1, "username": "{MARK}", "is_admin": 0, "disabled": 0, "created": "{MARK}"}}]}}"#
    );
    let rows = read(&user).unwrap();
    assert_eq!(rows.users.first().map(|u| u.username.as_ref()), Some(MARK));
    printed.push(format!("{rows:?} {:?} {:?}", rows.users, rows.unread));
    let mut unread = Unread::default();
    let text = format!(
        r#"{{"events": [{{"title": "{MARK}"}}], "labs": [{{"name": "{MARK}", "pts": [["{MARK}", 1]]}}], "x": "{MARK}"}}"#
    );
    let records = Records::read(object(json(&text)), &mut unread);
    let series = records.labs.first().unwrap();
    printed.push(format!(
        "{records:?} {:?} {series:?} {:?}",
        records.events, series.points
    ));
    printed.push(format!(
        "{:?} {:?}",
        FileRef::JournalPhoto { file: MARK.into() },
        FileRef::Upload {
            upload: 1,
            file: MARK.into()
        }
    ));
    let event = format!(
        r#"{{"events": [{{"id": 1, "profile_id": 1, "import_id": 1, "body": "{MARK}", "detail": null,
            "cost": null, "cost_seq": null, "key_hash": null}}]}}"#
    );
    let rows = read(&event).unwrap();
    let bodies = rows.bodies().unwrap();
    printed.push(format!("{bodies:?} {:?}", bodies.events));
    let edit = format!(
        r#"{{"edits": [{{"id": "{MARK}", "profile_id": 1, "target": "{MARK}", "target_key": "k", "action": "a",
            "other": null, "other_key": null, "value": null, "created_by": null, "at": 1}}]}}"#
    );
    let e = read(&edit).unwrap_err();
    printed.push(format!("{e} {e:?}"));
    printed.push(format!(
        "{:?}",
        world(&case("server/made/person")).unwrap().zone
    ));
    for line in printed {
        assert!(
            !line.contains("Zebra") && !line.contains("Auckland"),
            "{line}"
        );
    }
}

#[test]
fn settings_resolve_as_recorded() {
    let mut compared = 0;
    for case in cases("charts").unwrap() {
        let (Value::Array(people), Some(rows)) =
            (case.value("charts").unwrap(), rows(&case).unwrap())
        else {
            continue;
        };
        let profile = rows.profiles.first().unwrap().id;
        let mut members: Vec<_> = rows
            .memberships
            .iter()
            .filter(|m| m.role.as_ref() != "viewer")
            .collect();
        members.sort_by_key(|m| (m.role.as_ref() != "owner", m.user_id));
        for (person, member) in people.iter().zip(members) {
            let Value::Object(person) = person else {
                panic!("{}", case.id);
            };
            if person.contains_key("summarised") {
                continue;
            }
            let settings =
                Settings::resolve(&rows, Some(profile), Some(member.user_id), case.edition());
            for (key, held) in person {
                let as_recorded = match key.as_str() {
                    "role" => said(held) == member.role.as_ref(),
                    "zone" => {
                        let zone = if *held == Value::Null { "" } else { said(held) };
                        settings.text("dates.timeZone") == zone
                    }
                    "units" => settings.get("units") == Some(held),
                    // drawn from the records, and another task's to compare
                    "series" => true,
                    _ => false,
                };
                assert!(as_recorded, "{} {}", case.id, key.as_str());
            }
            assert_eq!(person.len(), 4, "{}", case.id);
            compared += 1;
        }
    }
    assert!(compared >= 40, "{compared}");
}

#[test]
fn every_setting_starts_at_the_server_s_default() {
    let none = Settings::resolve(&Rows::default(), Some(1), Some(1), Edition::Server);
    let mut compared = 0;
    for line in include_str!("data/records_settings.tsv").lines() {
        let fields: Vec<&str> = line.split('\t').collect();
        let [key, _, by_profile, default, _, _] = fields.as_slice() else {
            panic!("another form");
        };
        let expected = (*by_profile == "0").then(|| json(default));
        assert!(none.get(key) == expected.as_ref(), "{key}");
        compared += 1;
    }
    assert!(compared > 80);
}

#[test]
fn settings_are_layered_default_server_profile_person() {
    let row = setting_row;
    let all = [
        row(1, "instance.name", "null", "null", r#""Server's""#, "null"),
        row(2, "theme", "null", "null", r#""light""#, "null"),
        row(3, "theme", "1", "null", r#""dark""#, "null"),
        row(4, "theme", "null", "2", r#""high""#, "null"),
        row(5, "tone", "2", "null", r#""cool""#, "null"),
        row(6, "guide", "null", "3", r#""other person's""#, "null"),
        row(
            7,
            "overview.keyLabs",
            "1",
            "null",
            r#""plain""#,
            r#"["Sealed"]"#,
        ),
        row(8, "no.such", "1", "null", "1", "null"),
        row(9, "textSize", "null", "2", "null", "null"),
        row(
            10,
            "household.left",
            "null",
            "2",
            r#"{"~~null": "json"}"#,
            "null",
        ),
        row(
            11,
            "documents.views",
            "null",
            "2",
            "null",
            r#"{"p1": ["a"], "p2": 5}"#,
        ),
    ];
    let rows = read(&format!(r#"{{"settings": [{}]}}"#, all.join(","))).unwrap();
    let on = |profile, user| Settings::resolve(&rows, profile, user, Edition::Server);
    let settings = on(Some(1), Some(2));
    assert_eq!(settings.text("instance.name"), "Server's");
    assert_eq!(settings.text("theme"), "high");
    assert_eq!(on(Some(1), None).text("theme"), "dark");
    assert_eq!(on(None, None).text("theme"), "light");
    // at their defaults: another profile's, another person's, a row that holds nothing
    assert_eq!(settings.text("tone"), "warm");
    assert_eq!(settings.text("guide"), "");
    assert_eq!(settings.text("textSize"), "normal");
    assert!(settings.get("overview.keyLabs") == Some(&json(r#"["Sealed"]"#)));
    assert!(settings.get("household.left") == Some(&Value::Null));
    assert!(settings.get("meds.refillLead") == Some(&number(7)));
    assert!(settings.get("no.such").is_none() && settings.get("documents.views").is_none());
    assert!(Settings::of_profile(&rows, "documents.views", 2, "p1") == [Value::Str("a".into())]);
    assert!(Settings::of_profile(&rows, "documents.views", 2, "p2").is_empty());
    assert!(Settings::of_profile(&rows, "documents.views", 3, "p1").is_empty());
}

/// A row of the settings table, each cell as JSON text
fn setting_row(id: i64, key: &str, profile: &str, user: &str, value: &str, sealed: &str) -> String {
    format!(
        r#"{{"id": {id}, "key": "{key}", "profile_id": {profile}, "user_id": {user}, "value": {value},
            "sealed": {sealed}, "changed": 0, "changed_by": null}}"#
    )
}

#[test]
fn what_one_scope_sets_is_given_in_the_rows_order() {
    let row = setting_row;
    let all = [
        row(1, "theme", "null", "2", r#""high""#, "null"),
        row(2, "tone", "1", "null", r#""cool""#, "null"),
        row(3, "documents.views", "null", "2", "null", r#"{"p": []}"#),
        row(4, "no.such", "null", "2", "1", "null"),
        row(5, "guide", "null", "2", "null", "null"),
        row(6, "textSize", "null", "2", r#""large""#, r#""larger""#),
        row(7, "sync.staleDays", "null", "null", "3", "4"),
        row(8, "units", "null", "2", r#""odd""#, "null"),
        row(9, "instance.name", "null", "null", "null", r#""sealed""#),
        row(10, "theme", "null", "null", r#""light""#, "null"),
    ];
    let rows = read(&format!(r#"{{"settings": [{}]}}"#, all.join(","))).unwrap();
    let stored = |scope, edition| {
        let stored = Settings::stored(&rows, scope, edition);
        let pairs = stored.into_iter().map(|(k, v)| {
            let value = canon::dumps(&v);
            format!("{k}={}", value.trim_end_matches('\n'))
        });
        pairs.collect::<Vec<_>>()
    };
    assert_eq!(
        stored(Scope::User(2), Edition::Server),
        [r#"theme="high""#, r#"textSize="larger""#, r#"units="odd""#]
    );
    // a phone takes only a value of the setting's kind where results read by it
    assert_eq!(
        stored(Scope::User(2), Edition::Phone),
        [r#"theme="high""#, r#"textSize="larger""#]
    );
    assert_eq!(
        stored(Scope::Profile(1), Edition::Server),
        [r#"tone="cool""#]
    );
    assert!(stored(Scope::Profile(2), Edition::Server).is_empty());
    // the install's own are read from their value alone, and come after the others
    assert_eq!(
        stored(Scope::Install, Edition::Server),
        [r#"theme="light""#, "sync.staleDays=3"]
    );
}

#[test]
fn a_phone_leaves_a_value_of_another_kind_at_the_default_or_the_lower_one() {
    let row = setting_row;
    let all = [
        row(
            1,
            "dates.timeZone",
            "null",
            "null",
            r#""Europe/London""#,
            "null",
        ),
        row(2, "dates.timeZone", "null", "2", "5", "null"),
        row(3, "person.sex", "1", "null", "[1]", "null"),
        row(4, "ranges.overrides", "1", "null", "{}", "null"),
        row(5, "theme", "null", "2", "5", "null"),
    ];
    let rows = read(&format!(r#"{{"settings": [{}]}}"#, all.join(","))).unwrap();
    let server = Settings::resolve(&rows, Some(1), Some(2), Edition::Server);
    assert!(server.get("dates.timeZone") == Some(&number(5)));
    let phone = Settings::resolve(&rows, Some(1), Some(2), Edition::Phone);
    assert!(phone.get("person.sex") == Some(&Value::Str(String::new())));
    assert!(phone.get("ranges.overrides") == Some(&json("[]")));
    assert!(phone.get("theme") == Some(&number(5)));
    let zone = phone.text("dates.timeZone");
    // the lower value stays in force
    assert_eq!(zone, "Europe/London");
}

#[test]
fn a_setting_can_be_given_another_value() {
    let none = Settings::resolve(&Rows::default(), None, None, Edition::Server);
    let changed = none.clone().with("theme", Value::Str("dark".into()));
    assert_eq!(changed.unwrap().text("theme"), "dark");
    assert!(none.clone().with("no.such", Value::Null).is_none());
    // one kept by profile has no effective value to change
    assert!(none.with("documents.views", Value::Null).is_none());
}

#[test]
fn a_case_tells_its_day_and_opens_its_files() {
    for case in cases("rows").unwrap() {
        let world = world(&case).unwrap();
        let there = match world.zone.name() {
            "UTC" => world.now.date.isoformat(),
            _ if case.said("instant").unwrap() == "2026-11-16T02:30:00Z" => {
                format!(
                    "2026-11-{}",
                    if world.zone.name() == "Pacific/Auckland" {
                        16
                    } else {
                        15
                    }
                )
            }
            _ => world.today.isoformat(),
        };
        assert_eq!(world.ctx().today.isoformat(), there, "{}", case.id);
        assert_eq!(
            world.edition == Edition::Phone,
            case.id.starts_with("phone/")
        );
    }
    let spring = world(&case("server/made/spring@America/New_York")).unwrap();
    assert_eq!(spring.today.isoformat(), "2026-03-08");
    let case = case("server/made/person");
    let folder = files(&case).unwrap();
    let rows = rows(&case).unwrap().unwrap();
    assert!(!rows.documents.is_empty());
    let document = |path: &str, part: Option<&str>| FileRef::Document {
        path: path.into(),
        part: part.map(Box::from),
    };
    let watch = rows.profiles.first().unwrap().watch_file.clone().unwrap();
    let mut held = vec![
        FileRef::WatchFile {
            path: watch.clone(),
        },
        FileRef::CycleReceived,
        FileRef::Ecg {
            name: "0123456789abcdef".into(),
            watch_file: Some(watch.clone()),
        },
    ];
    held.extend(rows.documents.iter().map(|d| document(&d.path, None)));
    let front = rows.insurance_plans.iter().filter_map(|p| p.front.clone());
    held.extend(front.map(|file| FileRef::InsurancePhoto { file }));
    let photos = rows.journal_photos.iter().map(|p| p.file.clone());
    held.extend(photos.map(|file| FileRef::JournalPhoto { file }));
    for upload in &rows.uploads {
        let Some(Value::Array(files)) = &upload.manifest else {
            continue;
        };
        for entry in files {
            let Value::Object(entry) = entry else {
                panic!("a manifest");
            };
            held.push(FileRef::Upload {
                upload: upload.id,
                file: said(entry.get("f").unwrap()).into(),
            });
        }
    }
    // documents, a card, a photo, an upload's file, the watch file, cycle records and an ECG
    assert!(held.len() >= 7, "{}", held.len());
    for file in &held {
        let mut bytes = Vec::new();
        folder.open(file).unwrap().read_to_end(&mut bytes).unwrap();
        assert!(!bytes.is_empty() && folder.exists(file));
    }
    let none = document("none", None);
    assert_eq!(folder.open(&none).err(), Some(FileError::Missing));
    assert!(!folder.exists(&none));
    assert!(folder.same(&none, &none) && !folder.same(&none, &FileRef::WatchOwn));
    let away = [
        document("<data>/records/made/letter.html", Some("../picture.png")),
        FileRef::JournalPhoto {
            file: "../x".into(),
        },
    ];
    for file in away {
        assert_eq!(folder.open(&file).err(), Some(FileError::Unreadable));
    }
    assert_eq!(folder.list(Listing::WatchImports), Ok(Vec::new()));
    assert!(recorded::repository().join("lab-aliases.json").is_file());
}

#[test]
fn a_named_recordings_folder_holds_every_case_whole() {
    let named = std::env::temp_dir().join(format!("records-named-{}", std::process::id()));
    let cases = recorded::cases_from("rows", &named).unwrap();
    assert_eq!(cases.len(), recorded::cases("rows").unwrap().len());
    // no file there
    assert!(cases.iter().all(|c| c.value("rows").is_err()));
    let one = cases.first().unwrap();
    std::fs::create_dir_all(&one.folder).unwrap();
    std::fs::write(one.folder.join("rows.json"), r#"{"summarised": {}}"#).unwrap();
    let refused = one.value("rows");
    std::fs::remove_dir_all(&named).unwrap();
    assert!(refused.is_err_and(|e| e.contains("only hashes")));
}
