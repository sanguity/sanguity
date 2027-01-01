//! The values and clinical words importers share, held to what 0.4.2 gives for the same arguments.

use pycompat::float_repr;
use pycompat::json::{self, Int, Object, Options, Style, Value};
use pycompat::text::upper;
use records::Edition;
use records::import::Warning;
use records::import::clinical::{
    Allergy, Condition, Immunization, NKA_CODES, NONE_CODES, ROLE_CODE, ROLE_OID, Relative, Stay,
    StayError, age_text, age_text_of, allergy, allergy_name, dated, dose_text, fahrenheit,
    family_member, immunization, inferred_stays, kinds, lab_day_title, last_listed, line,
    names_something, no_name, none_parts, only_none_said, partly, pounds, relation_code,
    relation_word, says_more, says_none_known, second_code, spelled, stay, text_results,
    text_results_by_time, units_not_known, value_number, value_number_of, vital, with_note,
};
use records::labs::number::{DecimalComma, Number};

const TABLE: &str = include_str!("data/clinical.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

/// The item at `i` of a list
fn at(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn texts(v: &Value) -> Vec<String> {
    list(v).iter().map(|v| text(v).to_owned()).collect()
}

fn float(v: &Value) -> Option<f64> {
    match v {
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

/// A number given as an argument: a JSON number, whole where Python's is an int
fn given(v: &Value) -> Option<Number> {
    float(v).map(|value| Number {
        value,
        whole: matches!(v, Value::Int(_)),
    })
}

/// A number as the tables write it: "i5" for one Python keeps whole, "f5.0" for a float
fn number(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(n) if n.whole => Value::Str(format!("i{:.0}", n.value)),
        Some(n) => Value::Str(format!("f{}", float_repr(n.value))),
    }
}

/// `pounds` of a whole number or a float is a float
fn weight(x: Option<f64>) -> Value {
    number(x.map(|value| Number {
        value,
        whole: false,
    }))
}

fn word(s: Option<impl Into<String>>) -> Value {
    s.map_or(Value::Null, |s| Value::Str(s.into()))
}

fn mode(v: &Value) -> DecimalComma {
    match v {
        Value::Bool(true) => DecimalComma::Yes,
        Value::Bool(false) => DecimalComma::No,
        _ => DecimalComma::Unknown,
    }
}

/// A stay as the fields of its event, in the server's order
fn event(stay: Stay) -> Value {
    Value::Object(Object::from([
        ("t", Value::Str(stay.t)),
        ("title", Value::Str(stay.title)),
        ("sub", Value::Str(stay.sub)),
        ("detail", Value::Object(stay.detail)),
        ("end", Value::Str(stay.end)),
    ]))
}

fn call(name: &str, args: &[Value]) -> Option<Value> {
    let a = |i: usize| args.get(i).unwrap_or(&Value::Null);
    Some(match name {
        "value_number" => number(value_number(a(0), mode(a(1)))),
        "pounds" => weight(pounds(float(a(0)), text(a(1)))),
        "fahrenheit" => number(fahrenheit(given(a(0)), text(a(1)))),
        "vital" => vital(text(a(0)), given(a(1)), text(a(2))).map_or(Value::Null, |v| {
            Value::Array(vec![
                Value::Str(v.name.to_owned()),
                number(v.x),
                Value::Str(v.unit),
            ])
        }),
        "units_not_known" => {
            let readings: Vec<(&str, &str)> = list(a(0))
                .iter()
                .map(|r| (text(at(r, 0)), text(at(r, 1))))
                .collect();
            match units_not_known(&readings) {
                Warning::Plain(said) => Value::Str(said),
                _ => return None,
            }
        }
        "last_listed" => word(last_listed(text(a(0)))),
        "lab_day_title" => Value::Str(lab_day_title(
            usize::try_from(float(a(0))? as i64).ok()?,
            text(a(1)),
        )),
        "stay" => {
            let exact = (list(a(5)).len() == 2).then(|| (text(at(a(5), 0)), text(at(a(5), 1))));
            stay(
                text(a(0)),
                text(a(1)),
                text(a(2)),
                text(a(3)),
                text(a(4)),
                exact,
            )
            .map_or(Value::Null, event)
        }
        "inferred_stays" => {
            let admissions: Vec<(String, Vec<String>)> = list(a(0))
                .iter()
                .map(|each| (text(at(each, 0)).to_owned(), texts(at(each, 1))))
                .collect();
            inferred_stays(&admissions, &texts(a(1)), text(a(2))).map_or(Value::Null, |stays| {
                Value::Array(stays.into_iter().map(event).collect())
            })
        }
        "partly" => word(partly(text(a(0)))),
        _ => return words(name, args),
    })
}

fn array(items: Vec<String>) -> Value {
    Value::Array(items.into_iter().map(Value::Str).collect())
}

fn object(v: &Value) -> Object {
    match v {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

/// The rows of allergies, family history and immunizations
fn words(name: &str, args: &[Value]) -> Option<Value> {
    let a = |i: usize| args.get(i).unwrap_or(&Value::Null);
    let s = |i: usize| text(a(i));
    let yes = Value::Bool;
    Some(match name {
        "none_parts" => array(none_parts(s(0))),
        "only_none_said" => array(only_none_said(s(0))),
        "says_more" => yes(says_more(s(0))),
        "no_name" => yes(no_name(s(0))),
        "spelled" => Value::Str(spelled(s(0))),
        "upper" => Value::Str(upper(s(0))),
        "allergy_name" => Value::Str(allergy_name(&object(a(0)))),
        "says_none_known" => yes(says_none_known(&object(a(0)))),
        "names_something" => yes(names_something(s(0), s(1))),
        "second_code" => Value::Str(second_code(s(0), s(1), s(2))),
        "allergy" => {
            let reactions = texts(a(1));
            let edition = if *a(10) == Value::Bool(true) {
                Edition::Phone
            } else {
                Edition::Server
            };
            let given = Allergy {
                substance: s(0),
                reactions: &reactions,
                severity: s(2),
                criticality: s(3),
                status: s(4),
                date: (*a(5) != Value::Null).then(|| s(5)),
                src: s(6),
                code: s(7),
                system: s(8),
                written: s(9),
            };
            Value::Object(allergy(&given, edition))
        }
        "with_note" => Value::Object(with_note(object(a(0)), texts(a(1)))),
        "relation_word" => Value::Str(relation_word(s(0), s(1))),
        "relation_code" => word(relation_code(s(0))),
        "age_text" => Value::Str(age_text(a(0), s(1))),
        "line" => Value::Str(line(a(0))),
        "kinds" => array(kinds(s(0)).into_iter().map(str::to_owned).collect()),
        "dose_text" => Value::Str(dose_text(s(0), s(1))),
        "immunization" => {
            let field = |name: &str| {
                let found = list(a(2)).iter().find(|f| text(at(f, 0)) == name);
                found.map_or("", |f| text(at(f, 1)))
            };
            let (title, sub, detail) = immunization(&Immunization {
                vaccine: s(0),
                src: s(1),
                code: field("code"),
                system: field("system"),
                dose: field("dose"),
                amount: field("amount"),
                route: field("route"),
                site: field("site"),
                lot: field("lot"),
                manufacturer: field("manufacturer"),
                performer: field("performer"),
                place: field("where"),
                status: field("status"),
                reason: field("reason"),
                note: field("note"),
            });
            Value::Array(vec![
                Value::Str(title),
                Value::Str(sub),
                Value::Object(detail),
            ])
        }
        "family_member" => {
            let (who, conditions) = (a(0), list(a(1)));
            let of = |key| text(field(who, key));
            let conditions: Vec<Condition> = conditions
                .iter()
                .map(|c| Condition {
                    name: text(field(c, "name")),
                    code: text(field(c, "code")),
                    system: text(field(c, "system")),
                    onset: text(field(c, "onset")),
                    note: text(field(c, "note")),
                    death: *field(c, "death") == Value::Bool(true),
                })
                .collect();
            let deceased = match field(who, "deceased") {
                Value::Bool(b) => Some(*b),
                _ => None,
            };
            Value::Object(family_member(&Relative {
                relation: of("relation"),
                conditions: &conditions,
                name: of("name"),
                deceased,
                death_age: of("death_age"),
                note: of("note"),
                date: (*field(who, "date") != Value::Null).then(|| of("date")),
                src: of("src"),
                code: of("code"),
            }))
        }
        _ => return None,
    })
}

#[test]
fn clinical_matches_python() {
    let mut differ = Vec::new();
    let mut names = std::collections::BTreeMap::new();
    for (at, line) in TABLE.lines().enumerate() {
        let mut columns = line.split('\t');
        let (name, args, gave) = (
            columns.next().unwrap(),
            read(columns.next().unwrap()),
            columns.next().unwrap(),
        );
        *names.entry(name).or_insert(0usize) += 1;
        match call(name, list(&args)) {
            Some(got) if json::write(&got, PYTHON) == gave => {}
            _ => differ.push((at + 1, name)),
        }
    }
    assert!(
        differ.is_empty(),
        "{} lines differ, first {:?}",
        differ.len(),
        differ.iter().take(5).collect::<Vec<_>>()
    );
    assert_eq!(names.len(), 30);
    assert!(names.values().sum::<usize>() > 10_000);
}

fn value(s: &str, comma: DecimalComma) -> Option<f64> {
    value_number(&Value::Str(s.to_owned()), comma).map(|n| n.value)
}

#[test]
fn value_number_matches() {
    assert_eq!(value("=<5", DecimalComma::Unknown), Some(5.0));
    assert_eq!(value("\u{2265} 60", DecimalComma::Unknown), Some(60.0));
    assert_eq!(value("1,250", DecimalComma::Unknown), None);
    assert_eq!(value("1,250", DecimalComma::No), Some(1250.0));
    // a bound written in words, as 0.4.2 reads it
    assert_eq!(value("> OR = 60", DecimalComma::Unknown), Some(60.0));
    assert!(value_number(&Value::Bool(true), DecimalComma::Unknown).is_none());
    assert!(value_number(&Value::Float(f64::INFINITY), DecimalComma::Unknown).is_none());
}

#[test]
fn units_by_value() {
    let pounds = pounds(Some(81.65), "kg").unwrap();
    assert_eq!(format!("{pounds:.1}"), "180.0");
    let height = vital("8302-2", given(&Value::Int(Int::Small(180))), "cm").unwrap();
    assert_eq!((height.name, height.unit.as_str()), ("Height", "in"));
    assert!(height.x.is_some_and(|x| x.value == 70.9 && !x.whole));
    // a unit that isn't known keeps the reading in its own
    let kelvin = vital("8310-5", given(&Value::Int(Int::Small(310))), " K ").unwrap();
    assert_eq!(kelvin.unit, "K");
    assert!(vital("29463-7", None, "kg").is_none());
}

#[test]
fn a_stays_fields_are_the_servers() {
    let stay = stay("2026-03-01", "2026-03-03", "ICU", "", "Visit list", None).unwrap();
    assert_eq!(
        json::write(&event(stay), PYTHON),
        "{\"t\": \"2026-03-01T00:00:00\", \"title\": \"Hospital stay\", \"sub\": \"ICU \\u00b7 2 nights\", \
         \"detail\": {\"type\": \"stay\", \"admit\": \"2026-03-01\", \"discharge\": \"2026-03-03\", \
         \"where\": \"ICU\", \"how\": \"Visit list\"}, \"end\": \"2026-03-03T23:59:00\"}"
    );
}

#[test]
fn a_stay_that_cant_be_worked_out_says_why() {
    let day = |text: &str| Some(StayError::Day(text.to_owned()));
    let at = |admit, discharge| stay(admit, discharge, "ICU", "", "Visit list", None).err();
    assert_eq!(at("2026-13-01", "2026-03-04"), day("2026-13-01"));
    assert_eq!(at("2026-03-01", "unknown"), day("unknown"));
    let times = |times: &[&str]| {
        let times: Vec<String> = times.iter().map(|t| (*t).to_owned()).collect();
        inferred_stays(&[], &times, "").err()
    };
    assert_eq!(times(&["2026-03-01T10:00:00", "soon"]), day("soon"));
    assert_eq!(
        times(&["2026-03-01T10:00Z", "2026-03-02T10:00:00"]),
        Some(StayError::Offsets)
    );
    // neither variant shows the record's text
    assert_eq!(
        format!("{:?}", StayError::Day("2026-13-01".to_owned())),
        "Day"
    );
    assert_eq!(format!("{:?}", StayError::Offsets), "Offsets");
}

#[test]
fn numbers_of_every_kind_are_values() {
    let read = |value: &Value| value_number(value, DecimalComma::Unknown);
    let big = Value::Int(Int::Big("100000000000000000000".into()));
    assert!(read(&big).is_some_and(|n| n.value == 1e20 && n.whole));
    assert!(read(&Value::Int(Int::Small(7))).is_some_and(|n| n.value == 7.0 && n.whole));
    let decimal = Value::Decimal(7.5, "7.50".into());
    assert!(read(&decimal).is_some_and(|n| n.value == 7.5 && !n.whole));
    assert_eq!(line(&decimal), "7.5");
    let text = value_number_of("=<5", DecimalComma::Unknown);
    assert!(text.is_some_and(|n| n.value == 5.0));
    assert_eq!(age_text_of(" 52 ", "a"), "52");
    assert_eq!(age_text_of("18", "mo"), "18 months");
    assert_eq!(age_text_of(" ", "mo"), "");
}

#[test]
fn text_results_are_all_kept_in_order() {
    let at = |t: &str, v: &str| (t.to_owned(), v.to_owned());
    let given = vec![at("b", "2"), at("a", "z"), at("a", "y")];
    assert_eq!(
        text_results(given.clone()),
        [at("a", "y"), at("a", "z"), at("b", "2")]
    );
    assert_eq!(
        text_results_by_time(given),
        [at("a", "z"), at("a", "y"), at("b", "2")]
    );
}

#[test]
fn a_date_without_its_day_is_said_on_a_phone_alone() {
    let on = |date, written| dated(date, written, Edition::Phone);
    assert_eq!(on(Some("2010-01-15"), "2010").as_deref(), Some("2010"));
    assert_eq!(on(None, "2010"), None);
    assert_eq!(on(Some(""), "2010"), None);
    assert_eq!(on(Some("2010-03-05"), "2010-03-05"), None);
    assert_eq!(dated(Some("2010-01-15"), "2010", Edition::Server), None);
}

#[test]
fn words_that_say_no_allergy_is_known() {
    for none in ["NKDA", "No known drug allergies", "N.K.D.A.", "NKA, NKDA"] {
        assert!(!none_parts(none).is_empty(), "{none}");
    }
    for more in [
        "Penicillin",
        "NKDA; latex",
        "Drug allergies: NKFA",
        "Denies allergies",
    ] {
        assert!(none_parts(more).is_empty(), "{more}");
    }
    let coded = Object::from([
        ("substance", Value::Str("Other".to_owned())),
        ("code", Value::Str("716186003".to_owned())),
    ]);
    assert!(says_none_known(&coded));
    assert!(NKA_CODES.iter().all(|(code, _)| NONE_CODES.contains(code)));
    assert!(NONE_CODES.contains(&"160244002"));
    assert_eq!(kinds("Food/drug allergies"), ["food", "drug"]);
    assert_eq!(ROLE_OID, "2.16.840.1.113883.5.111");
    assert!(ROLE_CODE.ends_with("v3-RoleCode"));
}

#[test]
fn words_beside_are_read_only_as_far_as_a_note_needs() {
    let mut read = 0;
    let said = (0..100).map(|i| {
        read += 1;
        format!("reaction {i} {}", "word ".repeat(40))
    });
    let record = Object::from([("substance", Value::Str("NKDA".to_owned()))]);
    let noted = with_note(record, said);
    assert!(noted.contains_key("note"));
    assert_eq!(read, 3);
}

#[test]
fn allergy_words_are_linear() {
    const N: usize = 100_000;
    let runs = [
        " ",
        "a",
        "A",
        "0",
        ".",
        ",",
        "-",
        "/",
        ":",
        "(",
        "[",
        "n.",
        "n. ",
        "n.k.",
        "nk",
        "no ",
        "no known ",
        "drug, ",
        "drug / ",
        "allergy ",
        "2.16.840.1.113883.",
        "snomed ",
        "patient reports ",
        "Allergies: ",
        "\n",
    ];
    let mut long: Vec<String> = runs.iter().map(|run| run.repeat(N / run.len())).collect();
    for (start, middle, end) in [
        ("no", " ", "x"),
        ("NKDA", " ", "!"),
        ("n", ". ", "x"),
        ("PR ", " ", "a"),
    ] {
        long.push(format!("{start}{}{end}", middle.repeat(N / middle.len())));
    }
    let start = std::time::Instant::now();
    for words in &long {
        assert!(none_parts(words).is_empty());
        let spelt = spelled(words);
        assert!(spelt.len() <= words.len());
        let record = Object::from([("substance", Value::Str(words.clone()))]);
        assert!(!says_none_known(&record));
        assert!(!no_name(words));
        let more = says_more(words);
        let named = names_something(words, words);
        let coded = second_code("", words, words);
        let listed = last_listed(words);
        let age = age_text(&Value::Str(words.clone()), words);
        std::hint::black_box((age_text_of(words, ""), kinds(words)));
        let entry = allergy(
            &Allergy {
                substance: words,
                severity: words,
                ..Allergy::default()
            },
            Edition::Server,
        );
        std::hint::black_box((more, named, coded, listed, age, with_note(entry, [words])));
    }
    // each is over at most a few hundred characters of patterns, whatever the length: 1 s each would be far too slow
    let each = start.elapsed() / u32::try_from(long.len()).unwrap();
    assert!(each.as_secs_f64() < 1.0, "{each:?}");
}
