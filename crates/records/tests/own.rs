//! The lists people write themselves, against what 0.4.2 makes of the same rows
//! (`python3 tools/pycompat_data.py records_own`) and against the recorded steps and answers

mod common;
#[path = "common/steps.rs"]
mod steps;

use std::collections::BTreeMap;

use common::recorded::{case, cases, is_summarised, parsed, rows};
use pycompat::json::{self, Int, Object, Style, Value};
use records::own::{conditions, family, followups, journal, requests};
use records::snapshot::records::Records;
use records::snapshot::rows::{
    EventRow, FamilyEntryRow, FollowupRow, ImportRow, JournalPhotoRow, JournalRow, JournalSpotRow,
    RecordsRequestRow, Rows, UNKNOWN,
};
use records::{Limit, LogicError};

const TABLE: &str = include_str!("data/records_own.tsv");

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

fn read(text: &str) -> Value {
    let value = parsed(text);
    assert!(value.is_ok(), "{value:?}");
    value.unwrap_or(Value::Null)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn at(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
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
        Value::Str(text) => text,
        _ => "",
    }
}

fn whole(v: &Value) -> i64 {
    number(v).unwrap_or_default()
}

fn number(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

fn named(v: &Value) -> Option<Box<str>> {
    (*v != Value::Null).then(|| text(v).into())
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn written(v: &Value) -> String {
    json::write(
        v,
        Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

#[track_caller]
fn same(got: Vec<Value>, said: &Value, line: usize) {
    assert_eq!(
        written(&Value::Array(got)),
        written(said),
        "line {line} of the table"
    );
}

/// A row's version as the table writes it
fn rev(id: i64) -> String {
    format!("r{id}")
}

/// The version each item of a recorded list has, by its id
fn revs(said: &Value) -> BTreeMap<i64, String> {
    list(said)
        .iter()
        .map(|item| {
            (
                whole(field(item, "id")),
                text(field(item, "rev")).to_owned(),
            )
        })
        .collect()
}

macro_rules! written_by {
    ($row:ident, $given:expr) => {{
        let who = $given;
        $row {
            id: 0,
            profile_id: 1,
            body: Value::Null,
            created_by: number(at(who, 0)),
            created_name: text(at(who, 1)).into(),
            created: whole(at(who, 2)),
            changed_by: number(at(who, 3)),
            changed_name: named(at(who, 4)),
            changed: number(at(who, 5)),
        }
    }};
}

fn journal_row(id: i64, body: Value) -> JournalRow {
    JournalRow {
        id,
        profile_id: 1,
        body,
        created_by: Some(1),
        created_name: "sam".into(),
        created: 1_794_744_000,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn followup_row(id: i64, body: Value) -> FollowupRow {
    FollowupRow {
        id,
        profile_id: 1,
        body,
        created_by: Some(1),
        created_name: "sam".into(),
        created: 1_794_744_000,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn request_row(id: i64, body: Value, import_id: Option<i64>) -> RecordsRequestRow {
    RecordsRequestRow {
        id,
        profile_id: 1,
        body,
        import_id,
        created_by: Some(1),
        created_name: "sam".into(),
        created: 1_794_744_000,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn family_row(id: i64, body: Value) -> FamilyEntryRow {
    FamilyEntryRow {
        id,
        profile_id: 1,
        body,
        created_by: Some(1),
        created_name: "sam".into(),
        created: 1_794_744_000,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

fn photo(id: i64, entry: Option<i64>, kind: &str, spot: Option<i64>) -> JournalPhotoRow {
    JournalPhotoRow {
        id,
        profile_id: 1,
        entry_id: entry,
        file: "made-up.img".into(),
        r#type: kind.into(),
        bytes: 60 + id,
        created: 0,
        created_by: None,
        spot_id: spot,
    }
}

fn spot(id: i64, name: &str) -> JournalSpotRow {
    JournalSpotRow {
        id,
        profile_id: 1,
        name: name.into(),
        created: 0,
        created_by: None,
    }
}

fn records_of(problems: Value) -> Records {
    let mut records = Records::default();
    records.rest.insert("problems", problems);
    records
}

#[test]
fn the_problem_list_matches_python() {
    let cases = table("problems");
    assert!(cases.len() > 300);
    for (line, args, said) in cases {
        let given = at(&args, 0);
        let rows = list(given);
        let records = records_of(given.clone());
        same(conditions::marked(rows), at(&said, 0), line);
        same(conditions::all(&records), at(&said, 1), line);
        let allergies = conditions::allergies(&records);
        let got = vec![
            Value::Array(allergies.listed),
            Value::Str(allergies.none),
            Value::Str(allergies.source),
        ];
        same(got, at(&said, 2), line);
        let none = conditions::none_known(&records)
            .into_iter()
            .map(|(words, sources)| {
                let sources = sources.into_iter().map(Value::Str).collect();
                Value::Array(vec![Value::Str(words), Value::Array(sources)])
            });
        same(none.collect(), at(&said, 3), line);
        assert_eq!(
            Value::Bool(conditions::has_allergy(&records)),
            *at(&said, 4),
            "line {line}"
        );
        let codes = rows
            .iter()
            .map(|p| conditions::none_code(&object(p)).map_or(Value::Null, string));
        same(codes.collect(), at(&said, 5), line);
        let listed = rows
            .iter()
            .map(|p| Value::Bool(conditions::listed_though_none_known(&object(p))));
        same(listed.collect(), at(&said, 6), line);
    }
}

#[test]
fn how_bad_words_say_it_is_matches_python() {
    let cases = table("words");
    assert!(cases.len() > 30);
    for (line, args, said) in cases {
        let words = text(at(&args, 0));
        let got = vec![
            Value::Str(conditions::plain(words)),
            Value::Bool(conditions::grave(words)),
            Value::Bool(conditions::high(words)),
            Value::Bool(conditions::graded(words)),
            Value::Bool(conditions::unranked(words)),
        ];
        same(got, &said, line);
    }
}

#[test]
fn family_history_matches_python() {
    let cases = table("family");
    assert!(cases.len() > 300);
    for (line, args, said) in cases {
        let together = family::with_entries(Some(at(&args, 0)), list(at(&args, 1)));
        assert!(together.is_ok(), "line {line}");
        let Ok(together) = together else { continue };
        let summary = family::summary_rows(&together.shown);
        same(together.shown, at(&said, 0), line);
        same(together.hidden, at(&said, 1), line);
        same(summary.unwrap_or_default(), at(&said, 2), line);
    }
}

#[test]
fn the_journal_matches_python() {
    let cases = table("journal");
    assert!(cases.len() > 80);
    for (line, args, said) in cases {
        let mut rows = Rows::default();
        for r in list(at(&args, 0)) {
            let mut row = written_by!(JournalRow, at(r, 2));
            (row.id, row.body) = (whole(at(r, 0)), at(r, 1).clone());
            rows.journal.push(row);
        }
        for p in list(at(&args, 1)) {
            let kind = text(at(p, 2));
            let mut row = photo(whole(at(p, 0)), number(at(p, 1)), kind, number(at(p, 4)));
            row.bytes = whole(at(p, 3));
            rows.journal_photos.push(row);
        }
        for s in list(at(&args, 2)) {
            rows.journal_spots
                .push(spot(whole(at(s, 0)), text(at(s, 1))));
        }
        same(journal::listing(&rows).unwrap_or_default(), &said, line);
    }
}

#[test]
fn follow_ups_match_python() {
    let cases = table("followups");
    assert!(cases.len() > 80);
    for (line, args, said) in cases {
        let mut rows = Rows::default();
        for r in list(at(&args, 0)) {
            let mut row = written_by!(FollowupRow, at(r, 2));
            (row.id, row.body) = (whole(at(r, 0)), at(r, 1).clone());
            rows.followups.push(row);
        }
        same(followups::listing(&rows, &rev), &said, line);
    }
}

#[test]
fn records_requests_match_python() {
    let cases = table("requests");
    assert!(cases.len() > 130);
    for (line, args, said) in cases {
        let mut rows = Rows::default();
        for r in list(at(&args, 0)) {
            let who = written_by!(FollowupRow, at(r, 2));
            let mut row = request_row(whole(at(r, 0)), at(r, 1).clone(), number(at(r, 3)));
            (row.created_by, row.created_name, row.created) =
                (who.created_by, who.created_name, who.created);
            (row.changed_by, row.changed_name, row.changed) =
                (who.changed_by, who.changed_name, who.changed);
            rows.records_requests.push(row);
        }
        let mut events = 0;
        for i in list(at(&args, 1)) {
            rows.imports.push(ImportRow {
                id: whole(at(i, 0)),
                profile_id: 1,
                at: whole(at(i, 1)),
                origin: "upload".into(),
                format: "ccda".into(),
                meta: Value::Null,
                synced: None,
                connection_id: None,
                note: None,
                name: None,
                created_by: None,
            });
            for _ in 0..whole(at(i, 2)) {
                events += 1;
                rows.events.push(EventRow {
                    id: events,
                    profile_id: 1,
                    import_id: whole(at(i, 0)),
                    cost_seq: None,
                    key_hash: None,
                });
            }
        }
        same(requests::listing(&rows, &rev), at(&said, 0), line);
        same(requests::kept(&rows), at(&said, 1), line);
    }
}

#[test]
fn a_condition_s_newest_status_is_as_recorded() {
    let records = records_of(read(
        r#"[{"name": "Asthma", "type": "Diagnosis", "status": "Resolved", "src": "B", "date": "2019-05-01"},
            {"name": "asthma", "type": "Problem", "status": "Active", "src": "A", "date": "2020"},
            {"name": "Migraine", "status": "In remission (as noted)", "date": "2021-01-01"}]"#,
    ));
    same(
        conditions::all(&records),
        &read(
            r#"[{"name": "Asthma", "status": "Active (A), Resolved (B)", "since": "2019-05-01", "source": "B, A", "active": true},
                {"name": "Migraine", "status": "In remission (as noted)", "since": "2021-01-01", "source": "", "active": false}]"#,
        ),
        0,
    );
}

#[test]
fn an_allergy_keeps_its_source() {
    let records = records_of(read(
        r#"[{"type": "Allergy", "name": "Allergy: Penicillin", "substance": "Penicillin", "severity": "Severe", "src": "A", "date": "2010-01-01"},
            {"type": "Allergy", "name": "Allergy: penicillin", "substance": "penicillin", "date": "2026-01-01"}]"#,
    ));
    let allergies = conditions::allergies(&records);
    let first = allergies.listed.first().unwrap_or(&Value::Null);
    assert_eq!(text(field(first, "src")), "A");
    assert_eq!(text(field(first, "date")), "2026-01-01");
}

#[test]
fn an_entry_no_longer_valid_reads_as_python_reads_it() {
    let mut rows = Rows::default();
    rows.followups.push(followup_row(
        1,
        read(r#"{"text": "Old", "done": false, "due": "9999-12-31", "show": true}"#),
    ));
    rows.records_requests.push(request_row(
        1,
        read(r#"{"to": "Made Clinic", "rule": "hipaa", "status": "waiting", "sent": "9999-12-15", "extended": false}"#),
        Some(9),
    ));
    let followed = followups::listing(&rows, &rev);
    let first = followed.first().unwrap_or(&Value::Null);
    assert_eq!(
        written(field(first, "show_for")),
        r#"[{"id":1,"name":"sam"}]"#
    );
    let asked = requests::listing(&rows, &rev);
    let first = asked.first().unwrap_or(&Value::Null);
    for key in ["due", "due_first", "due_ext"] {
        assert_eq!(text(field(first, key)), "9999-12-31", "{key}");
    }
    assert_eq!(*field(first, "import"), Value::Null);
}

#[test]
fn words_of_a_writer_that_cannot_be_read_show_in_no_feed() {
    let body = object(&read(r#"{"text": "Made up", "show": true}"#));
    let shown = |by, changed| followups::words_for(&body, by, "sam", changed).len();
    assert_eq!(shown(Some(1), None), 1);
    assert_eq!(shown(Some(1), Some(1)), 1);
    assert_eq!(shown(Some(1), Some(2)), 0);
    assert_eq!(shown(Some(1), Some(UNKNOWN)), 0);
    assert_eq!(shown(Some(UNKNOWN), Some(UNKNOWN)), 0);
    assert_eq!(shown(Some(UNKNOWN), None), 0);
    assert_eq!(shown(None, None), 0);
}

#[test]
fn a_body_that_is_no_object_is_still_listed() {
    let mut rows = Rows::default();
    for (id, body) in [
        (1, string("Made-up words")),
        (2, read("[1, 2]")),
        (3, Value::Null),
    ] {
        rows.journal.push(journal_row(id, body.clone()));
        rows.followups.push(followup_row(id, body.clone()));
        rows.records_requests
            .push(request_row(id, body.clone(), None));
        rows.family_entries.push(family_row(id, body));
    }
    let texts = |items: &[Value], key: &str| -> Vec<String> {
        items
            .iter()
            .map(|i| text(field(i, key)).to_owned())
            .collect()
    };
    let listed = journal::listing(&rows).unwrap_or_default();
    assert_eq!(texts(&listed, "note"), ["Made-up words", "[1, 2]", ""]);
    let listed = followups::listing(&rows, &rev);
    assert_eq!(texts(&listed, "text"), ["Made-up words", "[1, 2]", ""]);
    assert_eq!(
        texts(&requests::kept(&rows), "note"),
        ["Made-up words", "[1, 2]", ""]
    );
    let asked = requests::listing(&rows, &rev);
    assert_eq!(texts(&asked, "note"), ["Made-up words", "[1, 2]", ""]);
    assert_eq!(texts(&asked, "due"), ["", "", ""]);
    let entries = family::listing(&rows, &rev);
    assert_eq!(texts(&entries, "note"), ["Made-up words", "[1, 2]", ""]);
    let together = family::assembled(&Records::default(), &rows, &rev).unwrap_or_default();
    assert_eq!(texts(&together.shown, "key"), ["own:1", "own:2", "own:3"]);
    assert_eq!(
        texts(&together.shown, "note"),
        ["Made-up words", "[1, 2]", ""]
    );
}

#[test]
fn a_request_with_parts_that_cannot_be_read_keeps_the_rest() {
    let mut rows = Rows::default();
    let bodies = [
        r#"{"to": "A", "sent": "soon", "rule": "hipaa"}"#,
        r#"{"to": "B", "sent": "2026-01-01", "rule": "made up", "days": 10, "extended": true, "ext_days": 5}"#,
        r#"{"to": "C", "sent": "2026-01-01", "rule": "other"}"#,
        r#"{"to": "D", "sent": "2026-01-01", "rule": "other", "days": 1e300}"#,
        r#"{"to": "E", "sent": "2026-01-10", "rule": "other", "days": -1.5, "ext_days": "x"}"#,
        r#"{"to": "F", "sent": "2026-01-10", "rule": "other", "days": null}"#,
        r#"{"to": "G", "sent": "2026-01-10", "rule": "other", "days": "10"}"#,
    ];
    for (id, body) in (1..).zip(bodies) {
        rows.records_requests
            .push(request_row(id, read(body), None));
    }
    let got: Vec<[String; 5]> = requests::listing(&rows, &rev)
        .iter()
        .map(|r| {
            ["to", "due_first", "due_ext", "due", "rule_words"]
                .map(|k| text(field(r, k)).to_owned())
        })
        .collect();
    assert_eq!(
        got,
        [
            ["A", "", "", "", "US HIPAA, 30 days"],
            ["B", "2026-01-11", "2026-01-16", "2026-01-16", ""],
            ["C", "", "", "", ""],
            [
                "D",
                "9999-12-31",
                "",
                "9999-12-31",
                "Your own rule, 1e+300 days"
            ],
            [
                "E",
                "2026-01-08",
                "",
                "2026-01-08",
                "Your own rule, -1.5 days"
            ],
            ["F", "", "", "", ""],
            ["G", "", "", "", ""],
        ]
    );
}

#[test]
fn photos_that_cannot_be_read_give_the_entry_s_own() {
    let mut rows = Rows::default();
    for (id, photos) in [
        (1, r#"{"id": 1}"#),
        (2, r#"["x", {"id": 2, "alt": "kept"}, {"id": []}]"#),
        (
            3,
            r#"[{"id": true, "alt": "one"}, {"id": 2.0}, {"id": 2.5}, {"id": "3"}]"#,
        ),
    ] {
        let body = format!(r#"{{"kind": "note", "note": "n", "photos": {photos}}}"#);
        rows.journal.push(journal_row(id, read(&body)));
    }
    rows.journal_photos = vec![
        photo(1, Some(1), "png", None),
        photo(2, Some(2), "png", None),
        photo(3, Some(2), "jpeg", None),
        photo(4, None, "png", None),
    ];
    let got: Vec<String> = journal::listing(&rows)
        .unwrap_or_default()
        .iter()
        .map(|e| {
            let photos = list(field(e, "photos")).iter();
            photos
                .map(|p| format!("{}{};", written(field(p, "id")), text(field(p, "alt"))))
                .collect()
        })
        .collect();
    assert_eq!(got, ["1;", "2kept;3;", "trueone;2.0;"]);
}

#[test]
fn a_relative_s_entry_with_conditions_of_another_kind_is_shown() {
    let entries = read(
        r#"[{"relation": "mother", "conditions": "Stroke", "key": "a"},
            {"relation": "father", "conditions": {"name": "Gout"}, "key": "b"},
            {"relation": "aunt", "conditions": 5, "key": "c"},
            {"relation": "uncle", "conditions": null, "key": "d"},
            {"relation": "son", "conditions": " ", "key": "e"}]"#,
    );
    let together = family::with_entries(Some(&entries), &[]).unwrap_or_default();
    let got: Vec<String> = together
        .shown
        .iter()
        .map(|x| written(field(x, "conditions")))
        .collect();
    assert_eq!(
        got,
        [
            r#"[{"name":"Stroke"}]"#,
            r#"[{"name":"Gout"}]"#,
            "null",
            "null",
            "null"
        ]
    );
    assert_eq!(together.shown.len(), 5);
}

#[test]
fn conditions_that_cannot_be_read_never_replace_ones_already_held() {
    let good = r#"{"relation": "mother", "key": "k", "conditions": [{"name": "Gout"}]}"#;
    let bad = r#"{"relation": "mother", "key": "k", "conditions": null}"#;
    let shown = |entries: String| -> Vec<String> {
        let entries = read(&entries);
        let together = family::with_entries(Some(&entries), &[]).unwrap_or_default();
        together
            .shown
            .iter()
            .map(|x| written(field(x, "conditions")))
            .collect()
    };
    let held = [r#"[{"name":"Gout"}]"#];
    assert_eq!(shown(format!("[{good}, {bad}]")), held);
    assert_eq!(shown(format!("[{bad}, {good}]")), held);
    assert_eq!(shown(format!("[{bad}]")), ["null"]);
    assert_eq!(shown(format!("[{bad}, {bad}]")), ["null"]);
}

/// `n` entries that name one photo, whose spot has a name of a mebibyte
fn named_again(n: usize, extra: usize) -> Rows {
    let mut rows = Rows::default();
    let body = read(r#"{"kind": "note", "photos": [{"id": 1}]}"#);
    rows.journal = (0..n as i64)
        .map(|id| journal_row(id, body.clone()))
        .collect();
    rows.journal_photos = vec![photo(1, Some(0), "png", Some(1))];
    let name = "a".repeat((1 << 20) - 3 + extra);
    rows.journal_spots = vec![spot(1, &name)];
    rows
}

#[test]
fn a_spot_s_name_is_copied_only_so_often() {
    assert_eq!(journal::COPIED_MOST, 16 << 20);
    let within = journal::listing(&named_again(16, 0));
    assert_eq!(within.map(|l| l.len()), Ok(16));
    let over = journal::listing(&named_again(16, 1));
    assert_eq!(
        over.map(|l| l.len()),
        Err(LogicError::TooMuch(Limit::Copies))
    );
}

/// Entries that say the same of a relative with no name, each from a source of its own, so each is taken as one person
/// with the first, whose key is a mebibyte long
fn one_key_for_many(n: usize) -> Value {
    let entry = |i: usize| {
        let key = if i == 0 {
            "k".repeat(1 << 20)
        } else {
            format!("k{i}")
        };
        let mut x = object(&read(r#"{"relation": "aunt"}"#));
        x.insert("key", Value::Str(key));
        x.insert("src", Value::Str(format!("source {i}")));
        Value::Object(x)
    };
    Value::Array((0..n).map(entry).collect())
}

#[test]
fn a_relative_s_key_is_copied_only_so_often() {
    let within = family::with_entries(Some(&one_key_for_many(16)), &[]);
    assert_eq!(within.map(|f| f.shown.len()).ok(), Some(16));
    let over = family::with_entries(Some(&one_key_for_many(17)), &[]);
    assert_eq!(
        over.map(|f| f.shown.len()),
        Err(LogicError::TooMuch(Limit::Copies))
    );
}

/// One source's entry of a relative with no name, whose key is a mebibyte, and `n` sources' entries that say one other
/// thing of one: these are one person, and that one is taken as the first
fn two_people(n: usize) -> Value {
    let mut first = object(&read(r#"{"relation": "aunt", "src": "A"}"#));
    first.insert("key", Value::Str("k".repeat(1 << 20)));
    let mut entries = vec![Value::Object(first)];
    for i in 0..n {
        let mut x = object(&read(r#"{"relation": "aunt", "deceased": true}"#));
        x.insert("key", Value::Str(format!("b{i}")));
        x.insert("src", Value::Str(format!("source {i}")));
        entries.push(Value::Object(x));
    }
    Value::Array(entries)
}

#[test]
fn a_key_taken_over_by_another_source_s_entries_is_counted() {
    let within = family::with_entries(Some(&two_people(14)), &[]).unwrap_or_default();
    let taken = within
        .shown
        .iter()
        .filter(|x| text(field(x, "apart")).len() == 1 << 20);
    assert_eq!(taken.count(), 15);
    let over = family::with_entries(Some(&two_people(16)), &[]);
    assert_eq!(
        over.map(|f| f.shown.len()),
        Err(LogicError::TooMuch(Limit::Copies))
    );
}

#[test]
fn the_recorded_steps_are_matched() {
    let mut compared = 0;
    let mut families = 0;
    for found in cases("steps").unwrap_or_default() {
        let Ok(recorded) = found.value("steps") else {
            panic!("{}", found.id);
        };
        if is_summarised(&recorded) {
            continue;
        }
        let given = steps::before(&recorded, "conditions");
        let left = steps::after(&recorded, "conditions");
        if let Some(Value::Array(problems)) = given.get("problems") {
            compared += 1;
            let said = left.get("problems").unwrap_or(&Value::Null);
            assert_eq!(
                written(&Value::Array(conditions::marked(problems))),
                written(said),
                "{}",
                found.id
            );
        }
        let Ok(Some(rows)) = rows(&found) else {
            continue;
        };
        let given = steps::before(&recorded, "family");
        let left = steps::after(&recorded, "family");
        let said = |key: &str| left.get(key).cloned().unwrap_or(Value::Null);
        // each version is the recording's own: it is made from the sealed row
        let shown = said("familyHistory");
        let hidden = said("hiddenFamily");
        let revs: BTreeMap<i64, String> = list(&shown)
            .iter()
            .map(|x| field(x, "own"))
            .map(|own| (whole(field(own, "id")), text(field(own, "rev")).to_owned()))
            .collect();
        let mut imported = Records::default();
        if let Some(entries) = given.get("familyHistory") {
            imported.rest.insert("familyHistory", entries.clone());
        }
        let together = family::assembled(&imported, &rows, &|id| {
            revs.get(&id).cloned().unwrap_or_default()
        });
        let together = together.unwrap_or_default();
        families += together.shown.len() + together.hidden.len();
        for (got, said) in [(together.shown, shown), (together.hidden, hidden)] {
            let said = match said {
                Value::Null => Value::Array(Vec::new()),
                said => said,
            };
            assert_eq!(written(&Value::Array(got)), written(&said), "{}", found.id);
        }
    }
    assert!(compared > 5 && families > 2, "{compared} {families}");
}

#[test]
fn the_recorded_lists_are_matched() {
    let mut compared = BTreeMap::new();
    for layer in ["assembled", "raw"] {
        for found in cases(layer).unwrap_or_default() {
            let found = case(&found.id);
            let (Ok(Some(rows)), Ok(answer)) = (rows(&found), found.value(layer)) else {
                continue;
            };
            if is_summarised(&answer) {
                continue;
            }
            let mut held = |key: &str, got: &dyn Fn(&Value) -> Vec<Value>| {
                let Value::Object(answer) = &answer else {
                    return;
                };
                let Some(said) = answer.get(key) else { return };
                *compared.entry((layer, key.to_owned())).or_insert(0) += 1;
                let got = Value::Array(got(said));
                assert_eq!(written(&got), written(said), "{} {key}", found.id);
            };
            let version = |said: &Value| {
                let revs = revs(said);
                move |id| revs.get(&id).cloned().unwrap_or_default()
            };
            held("journal", &|_| journal::listing(&rows).unwrap_or_default());
            held("followups", &|said| {
                followups::listing(&rows, &version(said))
            });
            if layer == "raw" {
                held("requests", &|_| requests::kept(&rows));
                held("familyEntries", &|said| {
                    family::listing(&rows, &version(said))
                });
            } else {
                held("requests", &|said| requests::listing(&rows, &version(said)));
            }
        }
    }
    let of = |layer, key: &str| compared.get(&(layer, key.to_owned())).copied().unwrap_or(0);
    for (layer, key) in [
        ("assembled", "journal"),
        ("assembled", "followups"),
        ("assembled", "requests"),
        ("raw", "journal"),
        ("raw", "followups"),
        ("raw", "requests"),
        ("raw", "familyEntries"),
    ] {
        assert!(of(layer, key) > 0, "{layer} {key}: {compared:?}");
    }
}
