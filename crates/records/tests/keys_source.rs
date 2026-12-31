//! The source keys against the table the server's own code wrote (`python3 tools/pycompat_data.py keys_source`): a
//! function's name, its arguments as a JSON list, and what Python gives for them, or `!` where it refuses them.

use proptest::prelude::*;
use pycompat::json::{self, Int, Options, Value};
use records::keys::source::*;
use vault::lookup::DocumentBytes;
use vault::password::Pepper;

const TABLE: &str = include_str!("data/keys_source.tsv");
const ROWS: usize = 2431;
/// The rows of the hash rules
const RULES: [&str; 4] = ["hash_a", "hash_b", "hash_c", "csv_key"];
const RULE_ROWS: usize = 779;

/// What a call gave: a value, or a refusal
#[derive(PartialEq)]
enum Said {
    Gave(Value),
    Refused,
}

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: true,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn str_of(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn opt(v: &Value) -> Option<Option<&str>> {
    match v {
        Value::Null => Some(None),
        Value::Str(s) => Some(Some(s)),
        _ => None,
    }
}

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn number(v: &Value) -> Option<usize> {
    match v {
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok(),
        _ => None,
    }
}

fn fields(v: &Value) -> Option<Vec<Field<'_>>> {
    Some(
        list(v)?
            .iter()
            .map(|v| match v {
                Value::Null => Field::Null,
                Value::Str(s) => Field::Text(s),
                other => Field::Json(other),
            })
            .collect(),
    )
}

fn unhex(hex: &str) -> Option<Vec<u8>> {
    hex.as_bytes()
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

fn gave(s: String) -> Option<Said> {
    Some(Said::Gave(Value::Str(s)))
}

fn optional(s: Option<String>) -> Option<Said> {
    Some(Said::Gave(maybe(s)))
}

fn truth(b: bool) -> Option<Said> {
    Some(Said::Gave(Value::Bool(b)))
}

fn maybe(s: Option<String>) -> Value {
    s.map_or(Value::Null, Value::Str)
}

fn texts(items: Vec<String>) -> Option<Said> {
    Some(Said::Gave(Value::Array(
        items.into_iter().map(Value::Str).collect(),
    )))
}

fn or_refused<E>(said: Result<String, E>) -> Option<Said> {
    said.map_or(Some(Said::Refused), gave)
}

/// The call a row names; None for a row that can't be read
fn run(name: &str, args: &[Value]) -> Option<Said> {
    let text = |at: usize| args.get(at).and_then(str_of);
    let any = |at: usize| args.get(at);
    let field = |at: usize| {
        args.get(at).map(|v| match v {
            Value::Null => Field::Null,
            Value::Str(s) => Field::Text(s),
            other => Field::Json(other),
        })
    };
    let many = |at: usize| args.get(at).and_then(list);
    match name {
        "hash_a" => gave(hash_a(text(0)?, &fields(any(1)?)?)),
        "hash_b" => gave(hash_b(text(0)?, &fields(any(1)?)?)),
        "hash_c" => gave(hash_c(text(0)?, &fields(any(1)?)?)),
        "fhir_hash" => gave(hash_a("fhir", &fields(any(0)?)?)),
        "pdf_hash" => gave(hash_a("pdf-labs", &fields(any(0)?)?)),
        "epic_hash" => gave(hash_c("epic-mychart", &fields(any(0)?)?)),
        "csv_key" => gave(csv_key(text(0)?, text(1)?, text(2)?, text(3)?)),
        "manual_key" => gave(manual_key(&fields(any(0)?)?)),
        "build_key" => gave(build_key(&field(0)?, &field(1)?, &field(2)?)),
        "build_day_key" => gave(build_day_key(&field(0)?, &field(1)?, &field(2)?)),
        "rule_key" => gave(rule_key(&field(0)?, &field(1)?, &field(2)?)),
        "payment_key" => or_refused(payment_key(any(0)?)),
        "payment_text" => gave(payment_text(text(0)?, number(any(1)?)?)),
        "repeats" => {
            let mut repeats = Repeats::default();
            let importer = text(0)?;
            let keys: Option<Vec<String>> = many(1)?
                .iter()
                .map(|row| Some(repeats.next(hash_a(importer, &fields(row)?))))
                .collect();
            texts(keys?)
        }
        "unique" => {
            let importer = match text(0)? {
                "ccda" => "ccda",
                _ => "epic-mychart",
            };
            let mut unique = Unique::default();
            let keys: Option<Vec<String>> = many(1)?
                .iter()
                .map(|row| {
                    let row = list(row)?;
                    let key = str_of(row.first()?)?.to_owned();
                    let hash = hash_c(importer, &fields(row.get(1)?)?);
                    Some(unique.take(key, Some(&hash)).key)
                })
                .collect();
            texts(keys?)
        }
        "renumbered" => {
            let mut unique = Unique::default();
            for key in many(0)? {
                unique.hold(str_of(key)?.to_owned());
            }
            let keys: Option<Vec<String>> = many(1)?
                .iter()
                .map(|key| Some(unique.take(str_of(key)?.to_owned(), None).key))
                .collect();
            texts(keys?)
        }
        "first_unused" => {
            let mut first = FirstUnused::default();
            let keys: Vec<Value> = many(0)?
                .iter()
                .map(|row| {
                    let candidates: Vec<Option<String>> = list(row)
                        .unwrap_or_default()
                        .iter()
                        .map(|c| str_of(c).map(str::to_owned))
                        .collect();
                    maybe(first.take(&candidates))
                })
                .collect();
            Some(Said::Gave(Value::Array(keys)))
        }
        "claim_keys" => {
            let pairs: Option<Vec<(&Value, &str)>> = many(1)?
                .iter()
                .map(|pair| {
                    let pair = list(pair)?;
                    Some((pair.first()?, str_of(pair.get(1)?)?))
                })
                .collect();
            let Ok(claims) = ClaimKeys::new(text(0)?, &pairs?) else {
                return Some(Said::Refused);
            };
            let mut keys = Vec::new();
            for asked in many(2)? {
                let asked = list(asked)?;
                let Ok(key) = claims.key(asked.first()?, str_of(asked.get(1)?)?) else {
                    return Some(Said::Refused);
                };
                keys.push(maybe(key));
            }
            Some(Said::Gave(Value::Array(keys)))
        }
        "claim_id" => optional(claim_id(text(0)?, text(1)?)),
        "claim_dated_id" => optional(claim_dated_id(text(0)?, text(1)?, text(2)?)),
        "claim_detail_id" => gave(claim_detail_id(text(0)?, text(1)?)),
        "claim_key_id" => claim_key_id(text(0)?, any(1)?).map_or(Some(Said::Refused), optional),
        "unique_shared" => {
            let mut unique = Unique::default();
            let mut shared = Vec::new();
            for row in many(0)? {
                let row = list(row)?;
                let key = str_of(row.first()?)?.to_owned();
                let hash = hash_c("ccda", &fields(row.get(1)?)?);
                if unique.take(key.clone(), Some(&hash)).held {
                    shared.push(key);
                }
            }
            shared.sort();
            shared.dedup();
            texts(shared)
        }
        "document_key" => {
            // the made-up pepper the table is made under: the bytes 0 to 31
            let mut pepper = [0; 32];
            pepper.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
            let hashes = DocumentBytes::from(&Pepper::from_bytes(pepper));
            or_refused(document_key(&hashes, unhex(text(0)?)?.as_slice()))
        }
        "ofx_account" => optional(ofx_account(text(0)?, text(1)?, text(2)?)),
        "series_suffix" => {
            let style = match text(0)? {
                "as is" => Suffix::NameAsIs,
                _ => Suffix::NameLower,
            };
            gave(series_suffix(style, opt(any(1)?)?, opt(any(2)?)?))
        }
        "loinc_series" => optional(loinc_series(text(0)?)),
        "pdf_loinc_series" => optional(pdf_loinc_series(text(0)?, opt(any(1)?)?)),
        "name_unit_series pdf" => gave(name_unit_series("pdf-labs", text(0)?, text(1)?)),
        "name_unit_series csv" => gave(name_unit_series("csv", text(0)?, text(1)?)),
        "file_print" => gave(file_print(unhex(text(0)?)?.as_slice()).ok()?),
        "pdf_file_id" => gave(pdf_file_id(unhex(text(0)?)?.as_slice()).ok()?),
        "fhir_id" => optional(fhir_id(text(0)?, text(1)?, any(2)?)),
        "fhir_identifier_id" => optional(fhir_identifier_id(text(0)?, any(1)?, any(2)?)),
        "fhir_labitem_id" => gave(fhir_labitem_id(text(0)?, opt(any(1)?)?)),
        "fhir_labday_id" => gave(fhir_labday_id(text(0)?)),
        "fhir_content_id" => gave(fhir_content_id(text(0)?, number(any(1)?)?)),
        "fhir_presented_id" => gave(fhir_presented_id(text(0)?, number(any(1)?)?)),
        "fhir_series" => optional(fhir_series(text(0)?, text(1)?)),
        "fhir_number_text" => gave(fhir_number_text(any(0)?)),
        "ccda_id" => optional(ccda_id(text(0)?, text(1)?, text(2)?)),
        "ccda_stay_id" => gave(ccda_stay_id(text(0)?)),
        "ccda_series" => gave(ccda_series(text(0)?, text(1)?, text(2)?)),
        "epic_visit_id" => gave(epic_visit_id(text(0)?, text(1)?)),
        "epic_last_id" => gave(epic_last_id(text(0)?)),
        "epic_labday_id" => gave(epic_labday_id(text(0)?, text(1)?)),
        "epic_document_id" => gave(epic_document_id(text(0)?)),
        "epic_component_series" => optional(epic_component_series(any(0)?)),
        "epic_name_series" => gave(epic_name_series(text(0)?)),
        "carespace_labitem_id" => gave(carespace_labitem_id(text(0)?, text(1)?)),
        "carespace_labday_id" => gave(carespace_labday_id(text(0)?)),
        "carespace_document_id" => gave(carespace_document_id(text(0)?)),
        "carespace_series" => {
            let vital = *any(0)? == Value::Bool(true);
            gave(carespace_series(vital, text(1)?))
        }
        "pdf_result_id" => optional(pdf_result_id(text(0)?, text(1)?, text(2)?)),
        "pdf_repeat_id" => gave(pdf_repeat_id(text(0)?, text(1)?, text(2)?)),
        "pdf_labday_id" => gave(pdf_labday_id(text(0)?)),
        "csv_labday_id" => gave(csv_labday_id(text(0)?)),
        // only text is a key: anything else is none
        "is_day_key" => truth(text(0).is_some_and(is_day_key)),
        "is_record_key" => truth(text(0).is_some_and(is_record_key)),
        "is_plain_key" => truth(text(0).is_some_and(is_plain_key)),
        // None only for a key with no colon, which Python refuses
        "named_key" => Some(
            named_key(text(0)?, text(1)?).map_or(Said::Refused, |key| Said::Gave(Value::Str(key))),
        ),
        "said_source" => gave(said_source(any(0)?)),
        _ => None,
    }
}

/// Whether the row is read and Rust gives what Python gave
fn agrees(name: &str, args: &str, said: &str) -> Option<bool> {
    let args = read(args)?;
    let python = match said {
        "!" => Said::Refused,
        said => Said::Gave(read(said)?),
    };
    Some(run(name, list(&args)?)? == python)
}

/// Checks the rows whose function `chosen` takes, and that there are `count` of them
fn check(chosen: impl Fn(&str) -> bool, count: usize) {
    assert_eq!(TABLE.lines().count(), ROWS);
    let mut read = 0;
    let mut differ = Vec::new();
    for (at, line) in TABLE.lines().enumerate() {
        let mut columns = line.split('\t');
        let (Some(name), Some(args), Some(said)) = (columns.next(), columns.next(), columns.next())
        else {
            differ.push(format!("row {} can't be read", at + 1));
            continue;
        };
        if chosen(name) {
            read += 1;
            if agrees(name, args, said) != Some(true) {
                differ.push(format!("row {}: {name} {args} gives {said}", at + 1));
            }
        }
    }
    assert_eq!(read, count);
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

#[test]
fn rules_match_python() {
    check(|name| RULES.contains(&name), RULE_ROWS);
}

#[test]
fn ids_match_python() {
    check(|name| !RULES.contains(&name), ROWS - RULE_ROWS);
}

#[test]
fn the_three_hashes_of_one_row_differ() {
    let list = Value::Array(vec![Value::Str("x".into()), Value::Str("it's".into())]);
    let map = read(r#"{"a": 1.5}"#).unwrap();
    let zero = Value::Int(Int::Small(0));
    let (float_zero, five, yes) = (Value::Float(0.0), Value::Float(5.0), Value::Bool(true));
    let row = [
        Field::Text("a"),
        Field::Null,
        Field::Json(&zero),
        Field::Json(&float_zero),
        Field::Json(&five),
        Field::Json(&yes),
        Field::Json(&list),
        Field::Json(&map),
    ];
    assert_eq!(hash_a("x", &row), "x:h:ae7d4353332c71ea");
    assert_eq!(hash_b("x", &row), "x:h:0d33fa3e2aa0b323");
    assert_eq!(hash_c("x", &row), "x:h:d515ec4f716d8332");
}

#[test]
fn an_account_key_that_is_none_gives_no_lookup() {
    assert_eq!(ofx_account("not-a-key", "bank", "account"), None);
}

#[test]
fn a_plain_key_is_named_by_its_source() {
    assert!(is_plain_key("ccda:1.2^3"));
    let named = named_key("ccda:1.2^3", "Made Up Hospital");
    assert_eq!(named.as_deref(), Some("ccda:Made Up Hospital|1.2^3"));
    assert!(!is_plain_key("ccda:Made Up Hospital|1.2^3"));
}

#[test]
fn repeats_count_in_file_order() {
    let mut repeats = Repeats::default();
    let keys: Vec<String> = ["a", "b", "a", "a", "b"]
        .into_iter()
        .map(|base| repeats.next(base.to_owned()))
        .collect();
    assert_eq!(keys, ["a", "b", "a:2", "a:3", "b:2"]);
}

/// A file may hold one record over and over: each takes the next number without trying those before it again
#[test]
fn one_key_many_times_is_quick() {
    let mut unique = Unique::default();
    let started = std::time::Instant::now();
    let mut last = String::new();
    for _ in 0..100_000 {
        last = unique.take("a".to_owned(), Some("h")).key;
    }
    assert_eq!(last, "h:99999");
    assert!(started.elapsed().as_secs() < 20, "{:?}", started.elapsed());
}

#[test]
fn an_error_shows_none_of_what_was_refused() {
    assert_eq!(KeyError::NotAPayment.to_string(), "no key: NotAPayment");
    assert_eq!(
        payment_key(&Value::Str("made up".into())),
        Err(KeyError::NotAPayment)
    );
}

proptest! {
    /// Fields parted by U+001F inside one field and as two fields hash alike where Python joins them alike: rules A
    /// and B keep it, rule C makes a space of it
    #[test]
    fn where_the_separator_falls(x in "[a-z]{1,4}", y in "[a-z]{1,4}") {
        let joined = format!("{x}\u{1f}{y}");
        let one = [Field::Text(&joined)];
        let two = [Field::Text(&x), Field::Text(&y)];
        prop_assert_eq!(hash_a("n", &one), hash_a("n", &two));
        prop_assert_eq!(hash_b("n", &one), hash_b("n", &two));
        prop_assert_ne!(hash_c("n", &one), hash_c("n", &two));
        let spaced = format!("{x} {y}");
        prop_assert_eq!(hash_c("n", &one), hash_c("n", &[Field::Text(&spaced)]));
        // at a field's end it is a space, and stripped
        let ending = format!("{x}\u{1f}");
        let starting = format!("\u{1f}{y}");
        for moved in [[Field::Text(&ending), Field::Text(&y)], [Field::Text(&x), Field::Text(&starting)]] {
            prop_assert_eq!(hash_a("n", &moved), hash_a("n", &two));
            prop_assert_eq!(hash_b("n", &moved), hash_b("n", &two));
            prop_assert_eq!(hash_c("n", &moved), hash_c("n", &two));
        }
    }

    #[test]
    fn no_text_panics(a in any::<String>(), b in any::<String>(), most in 0usize..50) {
        let _day = is_day_key(&a);
        prop_assert!(payment_text(&a, most).chars().count() <= most);
        let _account = ofx_account(&a, &b, &a);
        let _ids = (epic_visit_id(&a, &b), ccda_id(&a, &b, ""), name_unit_series(&a, &b, &a));
    }
}
