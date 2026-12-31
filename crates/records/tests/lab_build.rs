//! The finished shape of a lab spreadsheet: against what 0.4.2 wrote (`python3 tools/pycompat_data.py lab_build`), and
//! the cases of it that a slip would get wrong, by hand.

mod keyed_table;

use keyed_table::{check, gave, list, read, text};
use pycompat::json::{Style, Value, write};
use records::import::limits::{DAY_BYTES, SERIES_BYTES};
use records::import::{Budget, Data, Limits, Node, RESULT_BYTES, Refusal, Stop};
use records::labs::build::{LabData, build, day_sub, day_title, dedupe, labitem_key};
use records::labs::names::LabNames;
use records::labs::number::{Comparator, Number};
use records::labs::ranges::Edge;
use records::labs::row::LabResult;

const TABLE: &str = include_str!("data/lab_build.tsv");

const NOON: &str = "2026-01-02T12:00:00";

fn result(test: &str) -> LabResult {
    LabResult {
        t: NOON.to_owned(),
        test: test.to_owned(),
        x: Some(Number {
            value: 5.0,
            whole: true,
        }),
        cmp: Comparator::None,
        reported: "5".to_owned(),
        unit: String::new(),
        range: String::new(),
        lo: None,
        hi: None,
        edge: Edge::None,
        flag: String::new(),
        kept: String::new(),
        panel: String::new(),
        lab: String::new(),
        loinc: String::new(),
        unread: Vec::new(),
    }
}

/// A whole number, reported as written
fn valued(test: &str, x: u8, unit: &str) -> LabResult {
    LabResult {
        x: Some(Number {
            value: f64::from(x),
            whole: true,
        }),
        reported: x.to_string(),
        unit: unit.to_owned(),
        ..result(test)
    }
}

fn words(test: &str, reported: &str) -> LabResult {
    LabResult {
        x: None,
        reported: reported.to_owned(),
        ..result(test)
    }
}

fn at_time(t: &str, r: LabResult) -> LabResult {
    LabResult {
        t: t.to_owned(),
        ..r
    }
}

fn built_data(rows: &[LabResult]) -> LabData {
    let mut budget = Budget::new(Limits::default());
    let names = LabNames::built_in();
    build(
        rows.to_vec(),
        "CSV",
        "Imported spreadsheet",
        &names,
        &mut budget,
    )
    .unwrap_or_default()
}

fn built(rows: &[LabResult]) -> Value {
    built_data(rows).node().into_value()
}

fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    let map = match v {
        Value::Object(map) => Some(map),
        _ => None,
    };
    map.and_then(|map| map.get(key)).unwrap_or(&Value::Null)
}

/// A value as compact JSON
fn json(v: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

/// One field of each of the answer's `part`, in order
fn each(v: &Value, part: &str, key: &str) -> Vec<String> {
    let items = list(get(v, part)).unwrap_or_default();
    items.iter().map(|item| json(get(item, key))).collect()
}

fn quoted(items: &[&str]) -> Vec<String> {
    items.iter().map(|s| format!("\"{s}\"")).collect()
}

/// The events of one kind
fn events<'a>(v: &'a Value, kind: &str) -> Vec<&'a Value> {
    let all = list(get(v, "events")).unwrap_or_default().iter();
    all.filter(|e| text(get(e, "k")) == Some(kind)).collect()
}

/// A number as the table writes it
fn number(v: &Value) -> Option<Option<Number>> {
    if *v == Value::Null {
        return Some(None);
    }
    let s = text(v)?;
    let (whole, digits) = match s.strip_prefix('i') {
        Some(digits) => (true, digits),
        None => (false, s.strip_prefix('f')?),
    };
    Some(Some(Number {
        value: digits.parse().ok()?,
        whole,
    }))
}

fn given(v: &Value) -> Option<LabResult> {
    let [
        t,
        test,
        x,
        cmp,
        reported,
        unit,
        range,
        lo,
        hi,
        edge,
        flag,
        kept,
        panel,
        lab,
        loinc,
    ] = list(v)?
    else {
        return None;
    };
    let s = |v: &Value| text(v).map(str::to_owned);
    Some(LabResult {
        t: s(t)?,
        test: s(test)?,
        x: number(x)?,
        cmp: match text(cmp)? {
            "" => Comparator::None,
            "<" => Comparator::Below,
            "<=" => Comparator::AtMost,
            ">" => Comparator::Above,
            ">=" => Comparator::AtLeast,
            _ => return None,
        },
        reported: s(reported)?,
        unit: s(unit)?,
        range: s(range)?,
        lo: number(lo)?,
        hi: number(hi)?,
        edge: match text(edge)? {
            "" => Edge::None,
            "<" => Edge::Below,
            ">" => Edge::Above,
            _ => return None,
        },
        flag: s(flag)?,
        kept: s(kept)?,
        panel: s(panel)?,
        lab: s(lab)?,
        loinc: s(loinc)?,
        unread: Vec::new(),
    })
}

fn results(v: &Value) -> Option<Vec<LabResult>> {
    list(v)?.iter().map(given).collect()
}

#[test]
fn the_keys_titles_and_repeats_are_python_s() {
    assert_eq!(TABLE.lines().count(), 568);
    check(TABLE, "labitem_key", 149, |args| {
        let [t, test, reported, unit] = args else {
            return None;
        };
        let r = LabResult {
            reported: text(reported)?.to_owned(),
            unit: text(unit)?.to_owned(),
            ..at_time(text(t)?, result(text(test)?))
        };
        Some(gave(labitem_key(&r)))
    });
    check(TABLE, "day_title", 9, |args| {
        let [Value::Int(n)] = args else {
            return None;
        };
        let n = format!("{:.0}", n.to_f64()?).parse().ok()?;
        Some(gave(day_title(n)))
    });
    check(TABLE, "day_sub", 160, |args| {
        let [orders] = args else {
            return None;
        };
        let orders: Option<Vec<&str>> = list(orders)?.iter().map(text).collect();
        Some(gave(day_sub(&orders?)))
    });
    check(TABLE, "dedupe", 125, |args| {
        let [rows] = args else {
            return None;
        };
        let (kept, gone) = dedupe(results(rows)?);
        let said = list(&read(&format!("[{gone}]"))?)?.first()?.clone();
        // each kept result is the first row of its identity, as Python's is
        let all = list(rows)?;
        let as_written = |r: &LabResult| all.iter().find(|row| given(row).as_ref() == Some(r));
        let kept: Option<Vec<Value>> = kept.iter().map(|r| as_written(r).cloned()).collect();
        Some(Some(Value::Array(vec![Value::Array(kept?), said])))
    });
}

/// Whether each event, detail and series had by itself is the one the whole answer has
fn same_parts(data: &LabData) -> bool {
    let answer = data.node().into_value();
    let details: Vec<(usize, Value)> = data.details().collect();
    let found = details
        .iter()
        .all(|(id, detail)| data.detail(*id).as_ref() == Some(detail));
    let keyed = details.into_iter().map(|(id, d)| (id.to_string(), d));
    found
        && data.detail(0).is_none()
        && data.detail(data.details().len() + 1).is_none()
        && *get(&answer, "events") == Value::Array(data.events().collect())
        && *get(&answer, "details") == Value::Object(keyed.collect())
        && *get(&answer, "labs") == Value::Array(data.series().collect())
}

/// The whole answer as text, so that the keys' order and whole numbers are held too
#[test]
fn the_answers_are_python_s() {
    let base = LabNames::built_in();
    let mut found = 0;
    let mut differ = Vec::new();
    for (at, line) in TABLE.lines().enumerate() {
        let Some(line) = line.strip_prefix("build\t") else {
            continue;
        };
        found += 1;
        let (args, said) = line.split_once('\t').expect("two columns");
        let args = read(args).expect("arguments");
        let args = list(&args).unwrap_or_default();
        let [rows, source, sub, reported] = args else {
            differ.push(at + 1);
            continue;
        };
        let reported = list(reported).expect("names").iter();
        let names = base.clone().as_reported(
            reported
                .map(|n| text(n).expect("a name").to_owned())
                .collect(),
        );
        let mut budget = Budget::new(Limits::default());
        let rows = results(rows).expect("results");
        let (source, sub) = (
            text(source).expect("a source"),
            text(sub).expect("a subtitle"),
        );
        let got = build(rows, source, sub, &names, &mut budget).expect("an answer");
        let parts_differ = !same_parts(&got);
        let got = got.node().into_value();
        let style = Style {
            ascii: true,
            sort_keys: false,
            compact: false,
        };
        if parts_differ || write(&got, style) != said {
            differ.push(at + 1);
        }
    }
    assert_eq!(found, 125);
    assert!(
        differ.is_empty(),
        "{} answers differ from Python's, the first at {:?}",
        differ.len(),
        differ.iter().take(5).collect::<Vec<_>>()
    );
}

#[test]
fn the_key_ignores_file_and_order() {
    let one = valued("Zorb  Ratio", 5, "mg");
    let again = LabResult {
        test: " zorb ratio ".to_owned(),
        reported: " 5 ".to_owned(),
        unit: "mg ".to_owned(),
        panel: "CBC".to_owned(),
        lab: "Northfield Lab".to_owned(),
        loinc: "9999-9".to_owned(),
        ..one.clone()
    };
    assert_eq!(labitem_key(&one), labitem_key(&again));
    let other = valued("Quux", 1, "mg");
    let rows = vec![one.clone(), other.clone(), again];
    let (kept, gone) = dedupe(rows);
    assert_eq!((kept, gone), (vec![one.clone(), other.clone()], 1));
    let keys = |rows: &[LabResult]| {
        let answer = built(rows);
        let mut keys: Vec<String> = events(&answer, "labitem")
            .iter()
            .map(|e| json(get(e, "key")))
            .collect();
        keys.sort();
        keys
    };
    assert_eq!(keys(&[one.clone(), other.clone()]), keys(&[other, one]));
}

#[test]
fn a_changed_value_is_a_new_key() {
    let one = valued("Zorb", 5, "mg");
    let key = labitem_key(&one);
    for changed in [
        valued("Zorb", 6, "mg"),
        valued("Zorb", 5, "g"),
        valued("Zorbo", 5, "mg"),
        at_time("2026-01-02T12:00:00+99:99", one.clone()),
        at_time("2026-01-02T12:00:00Z", one.clone()),
    ] {
        assert_ne!(labitem_key(&changed), key);
    }
}

#[test]
fn a_stored_offset_passes_as_text() {
    let answer = built(&[at_time("2026-01-02T12:00:00+99:99", result("Zorb"))]);
    let details = get(get(&answer, "details"), "1");
    assert_eq!(json(get(details, "collected")), "\"2026-01-02 12:00\"");
    assert_eq!(
        each(&answer, "events", "t"),
        quoted(&["2026-01-02T12:00:00+99:99", "2026-01-02T12:00:00+99:99"])
    );
}

#[test]
fn a_days_subtitle_is_cut_at_its_limit() {
    let rows: Vec<LabResult> = (0..12)
        .map(|i| result(&format!("Zorb quantitative assay {i:02}")))
        .collect();
    let answer = built(&rows);
    let days = events(&answer, "lab");
    let day = days.first().expect("a day");
    let named: Vec<String> = (0..5)
        .map(|i| format!("Zorb quantitative assay {i:02}"))
        .collect();
    let expected = format!("{}, \u{2026}", named.join(", "));
    assert_eq!(text(get(day, "sub")), Some(expected.as_str()));
    assert_eq!(text(get(day, "title")), Some("12 lab results"));
}

#[test]
fn order_within_a_panel_ignores_case() {
    let in_panel = |test| LabResult {
        panel: "Urinalysis".to_owned(),
        ..result(test)
    };
    let answer = built(&[in_panel("Protein"), in_panel("pH")]);
    let titles: Vec<String> = events(&answer, "labitem")
        .iter()
        .map(|e| json(get(e, "title")))
        .collect();
    assert_eq!(titles, quoted(&["pH", "Protein"]));
}

/// The first series
fn lab(answer: &Value) -> &Value {
    let labs = list(get(answer, "labs")).unwrap_or_default();
    labs.first().unwrap_or(&Value::Null)
}

fn points(answer: &Value) -> String {
    json(get(lab(answer), "pts"))
}

#[test]
fn two_results_of_one_time_sort_by_value() {
    let answer = built(&[valued("Zorb", 7, ""), valued("Zorb", 5, "")]);
    assert_eq!(
        points(&answer),
        format!(r#"[["{NOON}",5,null,null,"","5","CSV"],["{NOON}",7,null,null,"","7","CSV"]]"#)
    );
}

#[test]
fn a_series_takes_the_commoner_loinc_code() {
    let coded = |x, code: &str| LabResult {
        loinc: code.to_owned(),
        ..valued("Zorb", x, "")
    };
    let answer = built(&[coded(1, "1111-1"), coded(2, "2222-2"), coded(3, "2222-2")]);
    assert_eq!(each(&answer, "labs", "key"), quoted(&["loinc:2222-2"]));
}

#[test]
fn both_micro_signs_are_one_series() {
    let later = at_time("2026-01-03T12:00:00", valued("Zorb", 6, "\u{3bc}g/L"));
    let answer = built(&[valued("Zorb", 5, "\u{b5}g/L"), later]);
    assert_eq!(each(&answer, "labs", "name"), quoted(&["Zorb"]));
    assert_eq!(each(&answer, "labs", "unit"), quoted(&["\u{b5}g/L"]));
    assert_eq!(each(&answer, "labs", "n"), ["2"]);
}

#[test]
fn the_series_unit_is_the_plain_one() {
    let answer = built(&[
        valued("Zorb", 5, "X10E3 / \u{b5}L"),
        valued("Zorb", 6, "X10E3 / \u{3bc}L"),
        valued("Zorb", 7, "x10e3/ul"),
    ]);
    assert_eq!(each(&answer, "labs", "name"), quoted(&["Zorb"]));
    // one unit to the unit keys, two to a series' name
    let answer = built(&[valued("Zorb", 5, "10*3/uL"), valued("Zorb", 6, "K/uL")]);
    assert_eq!(
        each(&answer, "labs", "name"),
        quoted(&["Zorb", "Zorb (k/ul)"])
    );
    assert_eq!(
        each(&answer, "labs", "key"),
        quoted(&["csv:zorb|10*3/uL", "csv:zorb (k/ul)|K/uL"])
    );
}

#[test]
fn one_test_in_two_units() {
    let text_in = |unit: &str| LabResult {
        unit: unit.to_owned(),
        ..words("HGB", &format!("trace {unit}"))
    };
    let answer = built(&[
        valued("Hemoglobin", 14, "g/dL"),
        valued("HGB", 15, "g/dL"),
        valued("Hemoglobin", 9, "mmol/L"),
        text_in("mmol/L"),
        text_in(""),
    ]);
    assert_eq!(
        each(&answer, "labs", "name"),
        quoted(&["Hemoglobin", "Hemoglobin (mmol/l)"])
    );
    assert_eq!(
        each(&answer, "labs", "key"),
        quoted(&["loinc:718-7", "csv:hemoglobin (mmol/l)|mmol/L"])
    );
    // the text of a unit no number has goes with the main one
    assert_eq!(
        each(&answer, "labs", "txt"),
        [
            format!(r#"[["{NOON}","trace "]]"#),
            format!(r#"[["{NOON}","trace mmol/L"]]"#)
        ]
    );
}

#[test]
fn series_of_one_code_have_keys_of_their_own() {
    let coded = |test, x, unit| LabResult {
        loinc: "9999-9".to_owned(),
        ..valued(test, x, unit)
    };
    let answer = built(&[
        coded("Zorb", 1, "mg"),
        coded("Quux", 2, "mg"),
        coded("Frob", 3, "g"),
    ]);
    assert_eq!(
        each(&answer, "labs", "key"),
        quoted(&[
            "loinc:9999-9|g",
            "loinc:9999-9|mg|Quux",
            "loinc:9999-9|mg|Zorb"
        ])
    );
}

#[test]
fn one_name_in_two_specimens_is_two_series() {
    let in_panel = |x, panel: &str| LabResult {
        panel: panel.to_owned(),
        ..valued("Glucose", x, "mg/dL")
    };
    let answer = built(&[in_panel(90, "CMP"), in_panel(5, "Urinalysis")]);
    assert_eq!(
        each(&answer, "labs", "name"),
        quoted(&["Glucose (urine)", "Glucose, Blood"])
    );
    assert_eq!(
        each(&answer, "labs", "key"),
        quoted(&["csv:glucose (urine)|mg/dL", "loinc:2345-7"])
    );
}

#[test]
fn units_under_one_code_are_compared_as_printed() {
    let coded = |test, unit| LabResult {
        loinc: "9999-9".to_owned(),
        ..valued(test, 5, unit)
    };
    let answer = built(&[coded("Zorb", "mg"), coded("Quux", "mg ")]);
    assert_eq!(
        each(&answer, "labs", "key"),
        quoted(&["loinc:9999-9|mg ", "loinc:9999-9|mg"])
    );
}

#[test]
fn the_first_of_equals_names_it() {
    let in_panel = |x, unit, panel: &str| LabResult {
        panel: panel.to_owned(),
        ..valued("Zorb", x, unit)
    };
    let answer = built(&[in_panel(5, "g", "CMP"), in_panel(6, "mg", "CBC")]);
    assert_eq!(
        each(&answer, "labs", "name"),
        quoted(&["Zorb", "Zorb (mg)"])
    );
    let answer = built(&[in_panel(5, "g", "CMP"), in_panel(6, "g", "CBC")]);
    assert_eq!(each(&answer, "labs", "panel"), quoted(&["CMP"]));
}

#[test]
fn more_than_fifty_text_results_are_all_kept() {
    let rows: Vec<LabResult> = (0..60)
        .map(|i| words("Zorb", &format!("note {:02}", 59 - i)))
        .collect();
    let answer = built(&rows);
    let txt = list(get(lab(&answer), "txt")).expect("texts");
    assert_eq!(txt.len(), 60);
    assert_eq!(
        json(txt.first().expect("a text")),
        format!(r#"["{NOON}","note 00"]"#)
    );
}

#[test]
fn points_sort_by_time_then_value() {
    let float = LabResult {
        x: Some(Number {
            value: 2.0,
            whole: false,
        }),
        reported: "2.0".to_owned(),
        ..result("Zorb")
    };
    let answer = built(&[
        at_time("2026-01-03T12:00:00", valued("Zorb", 1, "")),
        valued("Zorb", 9, ""),
        valued("Zorb", 2, ""),
        float,
    ]);
    assert_eq!(
        points(&answer),
        format!(
            concat!(
                r#"[["{n}",2,null,null,"","2","CSV"],["{n}",2.0,null,null,"","2.0","CSV"],"#,
                r#"["{n}",9,null,null,"","9","CSV"],["2026-01-03T12:00:00",1,null,null,"","1","CSV"]]"#
            ),
            n = NOON
        )
    );
}

#[test]
fn whole_numbers_print_whole() {
    let limit = |value, whole| Some(Number { value, whole });
    let row = LabResult {
        lo: limit(5.0, false),
        hi: limit(1e20, true),
        edge: Edge::Above,
        ..result("Zorb")
    };
    assert_eq!(
        points(&built(&[row])),
        format!(r#"[["{NOON}",5,5.0,100000000000000000000,"","5","CSV",">"]]"#)
    );
}

#[test]
fn every_text_of_the_answer_counts() {
    let row = result(&"z".repeat(1000));
    let names = LabNames::built_in();
    let with = |answer_bytes| {
        let mut budget = Budget::new(Limits {
            answer_bytes,
            ..Limits::default()
        });
        build(vec![row.clone()], "CSV", "", &names, &mut budget)
    };
    // the name is held six times over, in the key of its series too: any five of them would pass
    assert_eq!(with(6000), Err(Stop::Refused(Refusal::OverLimit)));
    assert!(with(100_000).is_ok());
}

#[test]
fn the_answer_is_counted_to_the_byte() {
    let flagged = LabResult {
        flag: "H".to_owned(),
        kept: "H".to_owned(),
        edge: Edge::Above,
        lab: "Lab".to_owned(),
        ..valued("Zorb", 5, "mg")
    };
    let rows = [
        flagged,
        LabResult {
            unit: "mg".to_owned(),
            ..words("Zorb", "neg")
        },
    ];
    // each text's block, as often as the answer holds it
    let block = |n: usize| {
        if n == 0 {
            0
        } else {
            ((n + 8 + 15) & !15).max(32)
        }
    };
    let labitems = [
        // the row's five, order, name, collected, lab, src, key, then the event's t, title and sub
        [4, 1, 2, 0, 1, 4, 4, 10, 3, 3, 22, 19, 4, 3],
        [4, 3, 2, 0, 0, 4, 4, 10, 0, 3, 22, 19, 4, 3],
    ];
    // key, src, t, title, sub
    let day = [21, 3, 19, 13, 4];
    // name, key, unit, the point (t, kept, reported, source, edge), the text (t, reported)
    let series = [4, 11, 2, 19, 1, 1, 3, 1, 19, 3];
    let texts: usize = labitems
        .as_flattened()
        .iter()
        .chain(&day)
        .chain(&series)
        .map(|&n| block(n))
        .sum();
    let exact = texts + 2 * RESULT_BYTES + DAY_BYTES + SERIES_BYTES;
    let names = LabNames::built_in();
    let with = |most: usize| {
        let mut budget = Budget::new(Limits {
            answer_bytes: u64::try_from(most).unwrap_or_default(),
            ..Limits::default()
        });
        build(rows.to_vec(), "CSV", "sub", &names, &mut budget)
    };
    assert!(with(exact).is_ok());
    assert_eq!(with(exact - 1), Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn what_is_printed_of_the_data_holds_no_text() {
    let data = built_data(&[LabResult {
        panel: "Quux".to_owned(),
        lab: "Northfield".to_owned(),
        ..words("Zorb", "Frob")
    }]);
    assert!(same_parts(&data));
    for printed in [format!("{data:?}"), format!("{:?}", Data::Labs(data))] {
        assert_eq!(printed, "Labs { results: 1, events: 2, series: 1 }");
    }
}

/// Its lists and objects are given as such, so that a writer never holds the whole of one
#[test]
fn the_data_is_given_out_a_part_at_a_time() {
    let data = built_data(&[result("Zorb"), words("Zorb", "neg")]);
    let Node::Map(parts) = data.node() else {
        panic!("not an object");
    };
    let mut series = 0;
    for (name, part) in parts {
        match (name.as_ref(), part) {
            ("events", Node::List(events)) => assert_eq!(events.len(), 3),
            ("details", Node::Map(details)) => assert_eq!(details.len(), 3),
            ("costs", Node::Value(_)) => {}
            ("labs", Node::List(labs)) => {
                for lab in labs {
                    let Node::Map(fields) = lab else {
                        panic!("a series held whole");
                    };
                    series += 1;
                    for (field, value) in fields {
                        let points = matches!(field.as_ref(), "pts" | "txt");
                        assert_eq!(matches!(value, Node::List(_)), points, "{field}");
                    }
                }
            }
            (name, _) => panic!("{name} held whole"),
        }
    }
    assert_eq!(series, 1);
}
