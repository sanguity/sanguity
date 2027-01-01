//! Cycle records, against what 0.4.2 gives (`python3 tools/pycompat_data.py watch_cycle`)

mod keyed_table;

use keyed_table::{Said, check, gave, list, read, text};
use pycompat::date::{DateTime, Offset};
use pycompat::json::{self, Int, Style, Value};
use records::watch::cycle::{
    Entry, HAE, HAE_NEVER, HC, HC_ALSO, HC_NEVER, Records, from_hae, records, strip, view,
};

const TABLE: &str = include_str!("data/watch_cycle.tsv");

fn written(v: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

fn said(v: &Value) -> Said {
    gave(written(v))
}

fn listed(records: &Records) -> Said {
    said(&Value::Array(records.list().to_vec()))
}

/// A copy of a value, to be changed
fn copy(v: &Value) -> Option<Value> {
    read(&written(v))
}

/// A record's time, as the Life Dashboard's are read
fn instant(s: &str) -> Option<DateTime> {
    let mut t = DateTime::parse(&s.replace('Z', "+00:00"))?;
    t.offset.get_or_insert(Offset(0, 0));
    (t.date.year != 1 && t.date.year != 9999).then_some(t)
}

fn entry(v: &Value) -> Option<Entry> {
    let [app, kind, id, src, day, end_day, value, detail] = list(v)? else {
        return None;
    };
    let word = |v: &Value| text(v).map(str::to_owned);
    Some(Entry {
        app: word(app)?,
        kind: word(kind)?,
        id: word(id)?,
        src: word(src)?,
        day: word(day)?,
        end_day: word(end_day),
        v: word(value),
        v2: word(detail),
    })
}

/// The rows of the "strip" table, from 0, where more goes than the table says, with how many go in all
const MORE: [(usize, i64); 15] = [
    (14, 43),
    (16, 9),
    (17, 4),
    (18, 8),
    (19, 2),
    (20, 8),
    (21, 3),
    (24, 9),
    (25, 2),
    (26, 7),
    (27, 3),
    (28, 9),
    (29, 1),
    (30, 7),
    (31, 2),
];

/// What goes there besides: a top-level list beside "data" (row 14), and sexual activity under another spelling
fn and_without(row: usize, payload: &mut Value) {
    let Value::Object(payload) = payload else {
        return;
    };
    if row == 14 {
        payload.remove("menstruation_flow");
        return;
    }
    payload.remove("Sexual_Activity");
    if let Some(Value::Array(deleted)) = payload.get_mut("deleted_records") {
        deleted.retain(|d| {
            !matches!(d, Value::Object(d)
                if d.get("type").and_then(text) == Some("Sexual_Activity"))
        });
    }
}

#[test]
fn stripping_an_upload_matches_python() {
    let rows: Vec<&str> = TABLE.lines().filter(|l| l.starts_with("strip\t")).collect();
    assert_eq!(rows.len(), 32);
    for (row, line) in rows.into_iter().enumerate() {
        let mut columns = line.split('\t').skip(1);
        let args = read(columns.next().unwrap()).unwrap();
        let args = list(&args).unwrap();
        let mut expected = read(text(&read(columns.next().unwrap()).unwrap()).unwrap()).unwrap();
        if let Some(&(_, count)) = MORE.iter().find(|(at, _)| *at == row) {
            let Value::Array(pair) = &mut expected else {
                panic!("row {row}");
            };
            pair[0] = Value::Int(Int::Small(count));
            and_without(row, &mut pair[1]);
        }
        let mut payload = copy(&args[0]).unwrap();
        let on = matches!(args[1], Value::Bool(true));
        let n = i64::try_from(strip(&mut payload, on)).unwrap();
        let got = Value::Array(vec![Value::Int(Int::Small(n)), payload]);
        assert_eq!(written(&got), written(&expected), "row {row}");
    }
}

/// `strip` of the text, as the count and what is left
fn stripped(upload: &str, on: bool) -> (usize, String) {
    let mut payload = read(upload).unwrap_or(Value::Null);
    let n = strip(&mut payload, on);
    (n, written(&payload))
}

/// A Health Auto Export upload as its page shows one, written out here
const EXPORTED: &str = r#"{"data":{
"cycleTracking":[
{"start":"2026-03-04 00:00:00 +0000","end":"2026-03-04 23:59:00 +0000","name":"Menstrual Flow","value":"Medium","isCycleStart":true},
{"start":"2026-03-05 00:00:00 +0000","end":"2026-03-05 23:59:00 +0000","name":"Sexual Activity","value":"Unspecified"}],
"symptoms":[
{"name":"Headache","severity":"Mild","cycleStart":true},
{"name":"Sexual Activity"},
{"name":"Persistent Menstrual Bleeding","severity":"Mild"}],
"metrics":[
{"name":"Infrequent Menstrual Cycle","data":[{"qty":1}]},
{"name":"Prolonged Menstrual Period","data":[{"qty":1}]},
{"name":"menstruation_period","data":[{"qty":1}]},
{"name":"step_count","isCycleStart":false,"data":[{"qty":5,"isCycleStart":true}]}]}}"#;

#[test]
fn the_documented_upload_with_tracking_off() {
    let left = r#"{"data":{"symptoms":[{"name":"Headache","severity":"Mild"}],"metrics":[{"name":"step_count","data":[{"qty":5}]}]}}"#;
    // cycleTracking, two symptoms and a mark, three metrics and two marks
    assert_eq!(stripped(EXPORTED, false), (9, left.to_owned()));
}

#[test]
fn the_documented_upload_with_tracking_on() {
    let (n, left) = stripped(EXPORTED, true);
    // sexual activity alone: one entry of cycleTracking and one symptom
    assert_eq!(n, 2);
    let expected = EXPORTED
        .replace(
            ",\n{\"start\":\"2026-03-05 00:00:00 +0000\",\"end\":\"2026-03-05 23:59:00 +0000\",\"name\":\"Sexual Activity\",\"value\":\"Unspecified\"}",
            "",
        )
        .replace("\n{\"name\":\"Sexual Activity\"},", "");
    assert_eq!(left, written(&read(&expected).unwrap()));
}

#[test]
fn both_forms_of_an_upload_are_stripped_together() {
    let both = r#"{"data":{"metrics":[{"name":"Menstrual Flow"}],"menstruation_flow":[],"Cycle Tracking":{"a":1}},
"cycleTracking":"x","ovulation_test":[],"Sexual-Activity":[],"symptoms":[{"name":"Spotting"}],
"deleted_records":[{"type":"Menstruation Flow"},{"type":"steps"}],"steps":[]}"#;
    let left =
        r#"{"data":{"metrics":[]},"symptoms":[],"deleted_records":[{"type":"steps"}],"steps":[]}"#;
    assert_eq!(stripped(both, false), (8, left.to_owned()));
    let (n, left) = stripped(both, true);
    assert_eq!(n, 1);
    assert!(!left.contains("Sexual"));
    let on = r#"{"cycleTracking":{"name":"sexual activity"},"data":{"cycle_tracking":[{"name":"SexualActivity"},{"name":"Spotting"}]}}"#;
    let left = r#"{"data":{"cycle_tracking":[{"name":"Spotting"}]}}"#;
    assert_eq!(stripped(on, true), (2, left.to_owned()));
}

#[test]
fn metrics_keyed_by_name_are_stripped_by_their_keys() {
    let upload = r#"{"data":{"metrics":{"Menstrual Flow":[],"step_count":{"data":[{"cycleStart":true,"qty":1}]},
"heart_rate":[{"is_cycle_start":1}],"Sexual Activity":[]}}}"#;
    let left = r#"{"data":{"metrics":{"step_count":{"data":[{"qty":1}]},"heart_rate":[{}]}}}"#;
    assert_eq!(stripped(upload, false), (4, left.to_owned()));
    let (n, left) = stripped(upload, true);
    assert_eq!(n, 1);
    assert!(left.contains("Menstrual Flow") && left.contains("cycleStart"));
}

#[test]
fn names_that_only_look_alike_stay() {
    let names = [
        "menstrual",
        "flow",
        "cycle",
        "cycling_distance",
        "HKQuantityTypeIdentifierDistanceCycling",
        "periods",
        "spotting_count",
        "sexual",
        "activity",
        "sexual_activity_score",
        "pregnancies",
        "ovulation_tests",
        "basal_energy_burned",
        "body_temperature",
        "lactate",
        "HKCategoryTypeIdentifierMindfulSession",
    ];
    for name in names {
        let upload = format!(
            r#"{{"data":{{"metrics":[{{"name":"{name}"}}],"{name}":[]}},"{name}":[{{"name":"{name}","start":"s"}}],"symptoms":[{{"name":"{name}","start":1}}],"deleted_records":[{{"type":"{name}"}}]}}"#
        );
        for on in [false, true] {
            assert_eq!(
                stripped(&upload, on),
                (0, written(&read(&upload).unwrap())),
                "{name}"
            );
        }
    }
}

#[test]
fn an_exports_records_match_python() {
    check(TABLE, "from_hae", 55, |args| {
        let found = from_hae(text(args.first()?)?, list(args.get(1)?)?, instant);
        Some(listed(&records(&found)))
    });
}

#[test]
fn kept_records_match_python() {
    check(TABLE, "records", 150, |args| {
        let rows: Option<Vec<Entry>> = list(args.first()?)?.iter().map(entry).collect();
        Some(listed(&records(&rows?)))
    });
}

#[test]
fn the_view_matches_python() {
    check(TABLE, "view", 157, |args| {
        let recs = list(args.first()?)?
            .iter()
            .map(copy)
            .collect::<Option<Vec<_>>>()?;
        Some(said(&view(&Records::new(recs))))
    });
}

const WORDS: [&str; 14] = [
    "menstrua",
    "ovulation",
    "cervical",
    "mucus",
    "spotting",
    "bleeding",
    "sexual",
    "basal",
    "pregnan",
    "contracepti",
    "lactation",
    "progesterone",
    "flow",
    "period",
];

#[test]
fn cycle_off_leaves_no_trace() {
    let more = [
        "Menstrual Flow",
        "sexual-activity",
        "basal_body_temperature",
        "HKQuantityTypeIdentifierBasalBodyTemperature",
        "HKCategoryTypeIdentifierPregnancyTestResult",
        "pregnancy",
        "contraceptive",
        "lactation",
        "progesterone_test_result",
        "irregular_menstrual_cycles",
        "bleeding_after_pregnancy",
        "HKCategoryTypeIdentifierProlongedMenstrualPeriods",
    ];
    let metrics: Vec<String> = HAE
        .iter()
        .map(|(name, _)| *name)
        .chain(HAE_NEVER)
        .chain(more)
        .map(|name| format!(r#"{{"name":"{name}","data":[{{"value":1}}]}}"#))
        .collect();
    let types: Vec<&str> = HC
        .iter()
        .map(|(name, _)| *name)
        .chain(HC_NEVER)
        .chain(HC_ALSO)
        .collect();
    let lists: Vec<String> = types.iter().map(|t| format!(r#""{t}":[{{}}]"#)).collect();
    let deleted: Vec<String> = types
        .iter()
        .map(|t| format!(r#"{{"type":"{t}","uuid":"u"}}"#))
        .collect();
    let uploads = [
        format!(
            r#"{{"data":{{"metrics":[{},{{"name":"steps"}}]}}}}"#,
            metrics.join(",")
        ),
        format!(
            r#"{{{},"steps":[],"deleted_records":[{},{{"type":"steps"}}]}}"#,
            lists.join(","),
            deleted.join(",")
        ),
    ];
    for upload in uploads {
        let mut payload = read(&upload).unwrap();
        assert!(
            WORDS
                .iter()
                .any(|w| written(&payload).to_ascii_lowercase().contains(w))
        );
        assert!(strip(&mut payload, false) > 10);
        let left = written(&payload).to_ascii_lowercase();
        for word in WORDS {
            assert!(!left.contains(word), "{word}");
        }
        assert!(left.contains("steps"));
        // sexual activity goes with tracking on too
        let mut payload = read(&upload).unwrap();
        strip(&mut payload, true);
        assert!(!written(&payload).to_ascii_lowercase().contains("sexual"));
    }
    assert!(records(&[]).is_empty());
    assert_eq!(
        written(&view(&Records::default())),
        r#"{"spans":[],"marks":[]}"#
    );
}

#[test]
fn debug_shows_no_record() {
    let entry = Entry {
        app: "hc".to_owned(),
        kind: "flow".to_owned(),
        id: "1".to_owned(),
        src: "App".to_owned(),
        day: "2026-03-04".to_owned(),
        end_day: None,
        v: Some("light".to_owned()),
        v2: None,
    };
    assert_eq!(format!("{entry:?}"), "Entry");
    assert_eq!(format!("{:?}", records(&[entry])), "Records");
}
