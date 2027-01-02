//! Python and Rust on the same input, for `tools/parity.py` and its test. Made-up keys and input alone, but for
//! `parity.py keys`, which hands over a copy's own on standard input. Nothing is printed but what was asked.
//!
//!   parity            reads lines {"fn": name, "args": [...]} and prints {"ok": value} or {"error": kind} for each
//!   parity seal DIR   writes every sealed format into DIR, with the made-up keys
//!   parity open DIR   reads what Python wrote into DIR and prints what each file held
//!   parity zip DIR    writes two zips into DIR, for Python's `zipfile` to read

use std::fs::{self, File};
use std::io::{self, BufRead, Write};
use std::path::Path;

use pycompat::date::DateTime;
use pycompat::json::{self, Int, Options, Style, Value, py_str};
use pycompat::text::casefold;
use records::keys::medication::med_key;
use records::keys::source::*;
use records::keys::{marks, names, prints, timed};
use records::labs::names::{LabNames, SeriesUnits};
use records::labs::units::{after_number, is_unit, same_unit};
use records::write::zip::ZipOut;
use sha2::{Digest, Sha256};
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::lookup::{self, CalendarIds, DocumentBytes, Label, SourceKeys};
use vault::offsite::{self, Phrase, WordList};
use vault::password::{self, Checked, Passwords, Pepper};
use vault::phone::{self, PhoneError, Protection, Trailer};
use vault::{keyfile, seal, second, stream};

/// The sizes every format is sealed at, and a field's sizes in characters
const SIZES: [usize; 4] = [0, 1, 1 << 20, (2 << 20) + 1];
const FIELD_SIZES: [usize; 3] = [0, 1, 5000];
const PASSWORDS: [&str; 4] = [
    "correct horse battery staple",
    "caf\u{e9} au lait \u{1f600}",
    "cafe\u{301} \u{130}\u{df}\u{17f} \u{a0}",
    "",
];
/// A phone's password as typed, accent apart and spaces about it: both sides open with any way of typing it
const PHONE_TYPED: &str = "  zq7 made-up cre\u{300}me pa\u{df} words\u{3000}";
const WRITER: &str = "parity";
/// The files of the zips, and their sizes
const ZIPPED: [(&str, usize); 3] = [
    ("empty", 0),
    ("data.json", 200_000),
    ("documents/Blodpr\u{f8}ve \u{1f600}.pdf", 5000),
];
const WRITTEN: u64 = 1_767_000_000;

fn made_up(n: u8) -> [u8; 32] {
    let mut bytes = [0; 32];
    bytes.iter_mut().zip(n..).for_each(|(byte, n)| *byte = n);
    bytes
}

fn current() -> DataKey {
    DataKey::from_bytes(made_up(0))
}

fn older() -> DataKey {
    DataKey::from_bytes(Sha256::digest(b"made-up key 1").into())
}

fn phrase_bytes() -> [u8; 16] {
    let mut bytes = [0; 16];
    bytes.iter_mut().zip(0..).for_each(|(byte, n)| *byte = n);
    bytes
}

fn pattern(size: usize) -> Vec<u8> {
    (0..=250u8).cycle().take(size).collect()
}

fn field_text(size: usize) -> String {
    "abc \"\\\n\0\u{e9}\u{3b2}\u{2082}\u{2028}\u{1f600}"
        .chars()
        .cycle()
        .take(size)
        .collect()
}

fn hex_of(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(hex: &str) -> Option<Vec<u8>> {
    hex.as_bytes()
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

fn key32(hex: &str) -> Option<[u8; 32]> {
    unhex(hex)?.try_into().ok()
}

fn sha(bytes: &[u8]) -> String {
    hex_of(&Sha256::digest(bytes))
}

// ---------------------------------------------------------------- the calls

/// What a call gave
enum Said {
    Gave(Value),
    Refused,
}

/// What the caller handed over, else the made-up ones
struct Held {
    pepper: Pepper,
    ring: Option<Keyring>,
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

fn field(v: &Value) -> Field<'_> {
    match v {
        Value::Null => Field::Null,
        Value::Str(s) => Field::Text(s),
        other => Field::Json(other),
    }
}

fn fields(v: &Value) -> Option<Vec<Field<'_>>> {
    Some(list(v)?.iter().map(field).collect())
}

fn gave(s: String) -> Option<Said> {
    Some(Said::Gave(Value::Str(s)))
}

fn maybe(s: Option<String>) -> Value {
    s.map_or(Value::Null, Value::Str)
}

fn optional(s: Option<String>) -> Option<Said> {
    Some(Said::Gave(maybe(s)))
}

fn truth(b: bool) -> Option<Said> {
    Some(Said::Gave(Value::Bool(b)))
}

fn texts(items: Vec<String>) -> Option<Said> {
    Some(Said::Gave(Value::Array(
        items.into_iter().map(Value::Str).collect(),
    )))
}

fn or_refused<E>(said: Result<String, E>) -> Option<Said> {
    said.map_or(Some(Said::Refused), gave)
}

/// The call a line names; None for one that can't be read
fn run(held: &mut Held, name: &str, args: &[Value]) -> Option<Said> {
    let any = |at: usize| args.get(at);
    let text = |at: usize| args.get(at).and_then(str_of);
    let many = |at: usize| args.get(at).and_then(list);
    let one = |at: usize| args.get(at).map(field);
    let time = |at: usize| args.get(at).and_then(str_of).and_then(DateTime::parse);
    match name {
        // what `parity.py keys` hands over
        "held::pepper" => {
            held.pepper = Pepper::from_bytes(key32(text(0)?)?);
            truth(true)
        }
        "held::keys" => {
            let keys: Option<Vec<DataKey>> = args
                .iter()
                .map(|v| Some(DataKey::from_bytes(key32(str_of(v)?)?)))
                .collect();
            held.ring = Some(Keyring::handed_over(keys?).ok()?);
            truth(true)
        }
        "copy::document_sha" => {
            // a damaged file is refused, as Python gives no hash of one
            let Ok(bytes) = stream::read_file(Path::new(text(0)?), held.ring.as_ref()?, u64::MAX)
            else {
                return Some(Said::Refused);
            };
            or_refused(DocumentBytes::from(&held.pepper).of(bytes.as_slice()))
        }
        "copy::upload_name" => {
            let key = DataKey::from_bytes(key32(text(0)?)?);
            let path = format!("{}/{}", text(1)?, casefold(text(2)?));
            gave(lookup::file_name(&key, &path))
        }
        "copy::rec_hash" => {
            // `json.dumps(ref, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
            let style = Style {
                ascii: false,
                sort_keys: true,
                compact: true,
            };
            gave(SourceKeys::from(&held.pepper).hash(&json::write(any(0)?, style)))
        }
        "copy::look_target" => {
            let mut keys = vec![text(1)?];
            if let Some(other) = opt(any(2)?)? {
                keys.push(other);
                keys.sort_unstable();
            }
            let parts: Vec<Field> = keys.into_iter().map(Field::Text).collect();
            gave(marks::look(&held.pepper, text(0)?, &parts))
        }

        _ if name.starts_with("sealed::") => sealed(&held.pepper, name, args),

        // vault::lookup
        "lookup::lookup" => {
            let label = match text(0)? {
                "EditTarget" => Label::EditTarget,
                "CostMark" => Label::CostMark,
                "SameResult" => Label::SameResult,
                "LabMap" => Label::LabMap,
                "UnitChoice" => Label::UnitChoice,
                "CsvMap" => Label::CsvMap,
                "Look" => Label::Look,
                _ => return None,
            };
            gave(lookup::lookup(&held.pepper, label, text(1)?.as_bytes()))
        }
        "lookup::SourceKeys::hash" => gave(SourceKeys::from(&held.pepper).hash(text(0)?)),
        "lookup::SourceKeys::search" => optional(SourceKeys::from(&held.pepper).search(text(0)?)),
        "lookup::DocumentBytes::of" => {
            let bytes = unhex(text(0)?)?;
            or_refused(DocumentBytes::from(&held.pepper).of(bytes.as_slice()))
        }
        "lookup::CalendarIds::uid" => {
            let ids = CalendarIds::from(&SourceKeys::from(&held.pepper));
            gave(ids.uid(text(0)?))
        }
        "lookup::CalendarIds::tag" => {
            let ids = CalendarIds::from(&SourceKeys::from(&held.pepper));
            gave(ids.tag(text(0)?))
        }
        "lookup::payment_account_key" => gave(
            lookup::payment_account_key(&held.pepper, text(0)?)
                .as_str()
                .to_owned(),
        ),
        "lookup::file_name" => {
            let key = DataKey::from_bytes(key32(text(0)?)?);
            gave(lookup::file_name(&key, text(1)?))
        }

        // records::keys::source
        "source::hash_a" => gave(hash_a(text(0)?, &fields(any(1)?)?)),
        "source::hash_b" => gave(hash_b(text(0)?, &fields(any(1)?)?)),
        "source::hash_c" => gave(hash_c(text(0)?, &fields(any(1)?)?)),
        "source::csv_key" => gave(csv_key(text(0)?, text(1)?, text(2)?, text(3)?)),
        "source::manual_key" => gave(manual_key(&fields(any(0)?)?)),
        "source::build_key" => gave(build_key(&one(0)?, &one(1)?, &one(2)?)),
        "source::build_day_key" => gave(build_day_key(&one(0)?, &one(1)?, &one(2)?)),
        "source::rule_key" => gave(rule_key(&one(0)?, &one(1)?, &one(2)?)),
        "source::payment_key" => or_refused(payment_key(any(0)?)),
        "source::payment_text" => gave(payment_text(text(0)?, number(any(1)?)?)),
        "source::repeats" => {
            let mut repeats = Repeats::default();
            let importer = text(0)?;
            let keys: Option<Vec<String>> = many(1)?
                .iter()
                .map(|row| Some(repeats.next(hash_a(importer, &fields(row)?))))
                .collect();
            texts(keys?)
        }
        "source::unique" => {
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
        "source::renumbered" => {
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
        "source::first_unused" => {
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
        "source::claim_keys" => {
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
        "source::claim_id" => optional(claim_id(text(0)?, text(1)?)),
        "source::claim_dated_id" => optional(claim_dated_id(text(0)?, text(1)?, text(2)?)),
        "source::claim_detail_id" => gave(claim_detail_id(text(0)?, text(1)?)),
        "source::claim_key_id" => {
            claim_key_id(text(0)?, any(1)?).map_or(Some(Said::Refused), optional)
        }
        "source::document_key" => {
            let bytes = unhex(text(0)?)?;
            or_refused(document_key(
                &DocumentBytes::from(&held.pepper),
                bytes.as_slice(),
            ))
        }
        "source::ofx_account" => optional(ofx_account(text(0)?, text(1)?, text(2)?)),
        "source::series_suffix" => {
            let style = match text(0)? {
                "as is" => Suffix::NameAsIs,
                _ => Suffix::NameLower,
            };
            gave(series_suffix(style, opt(any(1)?)?, opt(any(2)?)?))
        }
        "source::loinc_series" => optional(loinc_series(text(0)?)),
        "source::pdf_loinc_series" => optional(pdf_loinc_series(text(0)?, opt(any(1)?)?)),
        "source::name_unit_series pdf" => gave(name_unit_series("pdf-labs", text(0)?, text(1)?)),
        "source::name_unit_series csv" => gave(name_unit_series("csv", text(0)?, text(1)?)),
        "source::file_print" => gave(file_print(unhex(text(0)?)?.as_slice()).ok()?),
        "source::pdf_file_id" => gave(pdf_file_id(unhex(text(0)?)?.as_slice()).ok()?),
        "source::fhir_id" => optional(fhir_id(text(0)?, text(1)?, any(2)?)),
        "source::fhir_identifier_id" => optional(fhir_identifier_id(text(0)?, any(1)?, any(2)?)),
        "source::fhir_labitem_id" => gave(fhir_labitem_id(text(0)?, opt(any(1)?)?)),
        "source::fhir_labday_id" => gave(fhir_labday_id(text(0)?)),
        "source::fhir_content_id" => gave(fhir_content_id(text(0)?, number(any(1)?)?)),
        "source::fhir_presented_id" => gave(fhir_presented_id(text(0)?, number(any(1)?)?)),
        "source::fhir_series" => optional(fhir_series(text(0)?, text(1)?)),
        "source::fhir_number_text" => gave(fhir_number_text(any(0)?)),
        "source::ccda_id" => optional(ccda_id(text(0)?, text(1)?, text(2)?)),
        "source::ccda_stay_id" => gave(ccda_stay_id(text(0)?)),
        "source::ccda_series" => gave(ccda_series(text(0)?, text(1)?, text(2)?)),
        "source::epic_visit_id" => gave(epic_visit_id(text(0)?, text(1)?)),
        "source::epic_last_id" => gave(epic_last_id(text(0)?)),
        "source::epic_labday_id" => gave(epic_labday_id(text(0)?, text(1)?)),
        "source::epic_document_id" => gave(epic_document_id(text(0)?)),
        "source::epic_component_series" => optional(epic_component_series(any(0)?)),
        "source::epic_name_series" => gave(epic_name_series(text(0)?)),
        "source::carespace_labitem_id" => gave(carespace_labitem_id(text(0)?, text(1)?)),
        "source::carespace_labday_id" => gave(carespace_labday_id(text(0)?)),
        "source::carespace_document_id" => gave(carespace_document_id(text(0)?)),
        "source::carespace_series" => {
            let vital = *any(0)? == Value::Bool(true);
            gave(carespace_series(vital, text(1)?))
        }
        "source::pdf_result_id" => optional(pdf_result_id(text(0)?, text(1)?, text(2)?)),
        "source::pdf_repeat_id" => gave(pdf_repeat_id(text(0)?, text(1)?, text(2)?)),
        "source::pdf_labday_id" => gave(pdf_labday_id(text(0)?)),
        "source::csv_labday_id" => gave(csv_labday_id(text(0)?)),
        // only text is a key: anything else is none
        "source::is_day_key" => truth(text(0).is_some_and(is_day_key)),
        "source::is_record_key" => truth(text(0).is_some_and(is_record_key)),
        "source::is_plain_key" => truth(text(0).is_some_and(is_plain_key)),
        // None only for a key with no colon, which Python refuses
        "source::named_key" => Some(
            named_key(text(0)?, text(1)?).map_or(Said::Refused, |key| Said::Gave(Value::Str(key))),
        ),
        "source::said_source" => gave(said_source(any(0)?)),

        // records::keys::names and medication
        "names::name_norm" => gave(names::name_norm(text(0)?)),
        "names::even_header" => gave(names::even_header(text(0)?)),
        "names::unit_plain" => gave(names::unit_plain(text(0)?)),
        "names::unit_ident" => gave(names::unit_ident(text(0)?)),
        "names::unit_norm" => gave(names::unit_norm(text(0)?)),
        "names::unit_key" => gave(names::unit_key(text(0)?)),
        "names::unit_split" => gave(names::unit_split(text(0)?)),
        "names::unit_for" => gave(names::unit_for(text(0)?, text(1)?)),
        "names::test_of" => gave(names::test_of(opt(any(0)?)?, text(1)?)),
        "medication::med_key" => gave(med_key(text(0)?)),
        "names::split_for" => gave(names::split_for(text(0)?, text(1)?)),

        _ if name.starts_with("names::LabNames::") => lab_names(name, args),
        "names::SeriesUnits::unit" => maybe_said(series_units(any(0)?)?.unit(text(1)?)),

        // records::labs::units
        "units::is_unit" => truth(is_unit(text(0)?, *any(1)? == Value::Bool(true))),
        "units::same_unit" => truth(same_unit(
            text(0)?,
            text(1)?,
            text(2)?,
            &LabNames::built_in(),
        )),
        "units::after_number" => {
            let touching = *any(2)? == Value::Bool(true);
            let names = LabNames::built_in();
            let found = after_number(text(0)?, text(1)?, touching, text(3)?, &names);
            Some(Said::Gave(found.map_or(Value::Null, |after| {
                Value::Array(vec![Value::Str(after.unit), Value::Str(after.flag)])
            })))
        }

        // records::keys::marks
        "marks::edit_target" => gave(marks::edit_target(&held.pepper, text(0)?)),
        "marks::cost_mark" => gave(marks::cost_mark(&held.pepper, text(0)?)),
        "marks::point_key" => or_refused(marks::point_key(any(0)?, any(1)?)),
        "marks::pair_hash" => gave(marks::pair_hash(&held.pepper, text(0)?, text(1)?)),
        "marks::keys_for" => {
            let import = |at| match any(at)? {
                Value::Null => Some(None),
                Value::Int(Int::Small(n)) => Some(Some(*n)),
                _ => None,
            };
            let (a, b) = marks::keys_for(text(0)?, import(1)?, text(2)?, import(3)?);
            Some(Said::Gave(Value::Array(vec![Value::Str(a), Value::Str(b)])))
        }
        "marks::lab_map" => {
            let pid = match any(4)? {
                Value::Null => None,
                Value::Int(Int::Small(n)) => Some(*n),
                _ => return None,
            };
            let (importer, name, unit, loinc) = (text(0)?, text(1)?, text(2)?, text(3)?);
            gave(marks::lab_map(
                &held.pepper,
                importer,
                name,
                unit,
                loinc,
                pid,
            ))
        }
        "marks::unit_choice" => {
            let (test, code, unit) = (text(0)?, opt(any(1)?)?, text(2)?);
            gave(marks::unit_choice(&held.pepper, test, code, unit))
        }
        "marks::csv_map" => {
            let headers: Option<Vec<&str>> = many(0)?.iter().map(str_of).collect();
            gave(marks::csv_map(&held.pepper, &headers?))
        }
        "marks::look" => gave(marks::look(&held.pepper, text(0)?, &fields(any(1)?)?)),

        "marks::shown" => gave(marks::shown(many(0)?)),
        "marks::rows_held" => texts(marks::rows_held(any(0)?).into_iter().collect()),

        // records::keys::timed
        "timed::workout" => or_refused(timed::workout(&time(0)?, &time(1)?, text(2)?)),
        "timed::ecg" => {
            let kind = match text(0)? {
                "ecg" => timed::Recording::Ecg,
                "rhythm" => timed::Recording::Rhythm,
                _ => return None,
            };
            or_refused(timed::ecg(kind, &time(1)?))
        }
        "timed::app_dose" => timed::app_dose(any(0)?, any(1)?, &time(2)?, any(3)?)
            .map_or(Some(Said::Refused), optional),
        "timed::dose_holds_replacement" => {
            truth(timed::dose_holds_replacement(any(0)?, any(1)?, any(2)?))
        }
        "timed::record_id" => optional(timed::record_id(text(0)?, any(1)?, any(2)?)),
        "timed::receiver_id" => {
            timed::receiver_id(text(0)?, any(1)?, text(2)?).map_or(Some(Said::Refused), optional)
        }
        "timed::glucose_hae_id" => or_refused(timed::glucose_hae_id(&time(0)?)),
        "timed::hae_time_id" => gave(timed::hae_time_id(any(0)?, &time(1)?)),
        "timed::hae_night_id" => {
            let day = pycompat::date::Date::parse(text(2)?)?;
            gave(timed::hae_night_id(any(0)?, any(1)?, &day))
        }

        // records::keys::prints
        "prints::family_entry" => or_refused(prints::family_entry(any(0)?)),
        "prints::emergency_item" => gave(prints::emergency_item(text(0)?, text(1)?)),
        "prints::row_print" => {
            let loose: Vec<&str> = many(1)?.iter().filter_map(str_of).collect();
            or_refused(prints::row_print(any(0)?, &loose))
        }
        "prints::rules_print" => or_refused(prints::rules_print(many(0)?)),
        "prints::config_print" => gave(prints::config_print(text(0)?)),
        "prints::cookie_suffix" => gave(prints::cookie_suffix(text(0)?)),
        "prints::offsite_target" => gave(prints::offsite_target(
            text(0)?,
            text(1)?,
            text(2)?,
            text(3)?,
        )),
        "prints::export_named" => {
            let kind = match text(0)? {
                "record" => prints::Named::Record,
                "appointment" => prints::Named::Appointment,
                "problem" => prints::Named::Problem,
                "relative" => prints::Named::Relative,
                "series" => prints::Named::Series,
                "ecg" => prints::Named::Ecg,
                _ => return None,
            };
            or_refused(prints::export_named(kind, any(1)?))
        }
        "prints::export_ids" => {
            let mut export = prints::Export::new(&py_str(any(0)?), &py_str(any(1)?));
            let mut ids = vec![Value::Str(export.patient().to_owned())];
            for asked in many(2)? {
                let (resource, key) = list(asked)?.split_first()?;
                let key: Vec<Field> = key.iter().map(field).collect();
                ids.push(Value::Str(export.export_id(str_of(resource)?, &key)));
            }
            Some(Said::Gave(Value::Array(ids)))
        }
        "prints::export_party" => {
            let export = prints::Export::new(&py_str(any(0)?), &py_str(any(1)?));
            let Value::Object(more) = any(4)? else {
                return None;
            };
            optional(export.export_party(text(2)?, any(3)?, more))
        }
        "prints::export_bundle" => {
            let export = prints::Export::new(&py_str(any(0)?), &py_str(any(1)?));
            gave(export.export_bundle(text(2)?))
        }
        _ => None,
    }
}

// ---------------------------------------------------------------- lab names

fn series_units(series: &Value) -> Option<SeriesUnits> {
    let mut units = SeriesUnits::default();
    for pair in list(series)? {
        let pair = list(pair)?;
        units.add(str_of(pair.first()?)?, str_of(pair.get(1)?)?);
    }
    Some(units)
}

fn maybe_said(s: Option<&str>) -> Option<Said> {
    Some(Said::Gave(
        s.map_or(Value::Null, |s| Value::Str(s.to_owned())),
    ))
}

/// The list, with the names at `reported` read as reported
fn reading(reported: &Value) -> Option<LabNames> {
    let names = list(reported)?
        .iter()
        .map(|name| str_of(name).map(str::to_owned))
        .collect::<Option<_>>()?;
    Some(LabNames::built_in().as_reported(names))
}

fn lab_names(name: &str, args: &[Value]) -> Option<Said> {
    let any = |at: usize| args.get(at);
    let text = |at: usize| args.get(at).and_then(str_of);
    let texts = |at: usize| -> Option<Vec<&str>> { list(any(at)?)?.iter().map(str_of).collect() };
    let specimen = |at: usize| -> Option<Option<&str>> { opt(any(at)?) };
    match name {
        "names::LabNames::canonical" => maybe_said(reading(any(2)?)?.canonical(text(0)?, text(1)?)),
        "names::LabNames::read" => {
            let names = LabNames::read(include_str!("../../../lab-aliases.json")).ok()?;
            maybe_said(names.canonical(text(0)?, text(1)?))
        }
        "names::LabNames::loinc_of" => maybe_said(reading(any(1)?)?.loinc_of(text(0)?)),
        "names::LabNames::learned" => maybe_said(LabNames::built_in().learned(text(0)?)),
        "names::LabNames::series" => {
            gave(reading(any(4)?)?.series(text(0)?, text(1)?, &texts(2)?, specimen(3)?))
        }
        "names::LabNames::specimen_said" => {
            gave(LabNames::built_in().specimen_said(text(0)?, &texts(1)?, specimen(2)?))
        }
        "names::LabNames::resolve" => {
            let units = series_units(any(3)?)?;
            gave(reading(any(4)?)?.resolve(text(0)?, text(1)?, text(2)?, &units))
        }
        _ => None,
    }
}

// ---------------------------------------------------------------- input that isn't all valid and current

/// The kind of a refusal, as `tools/parity.py` names what Python says
fn kind(error: VaultError) -> String {
    match error {
        VaultError::UnknownKey => "!unknown".to_owned(),
        VaultError::Damaged => "!damaged".to_owned(),
        VaultError::NotSealed => "!notsealed".to_owned(),
        VaultError::NoKeyFile => "!missing".to_owned(),
        VaultError::KeyFileInvalid => "!invalid".to_owned(),
        other => format!("!{other:?}"),
    }
}

fn hashed(opened: Result<impl AsRef<[u8]>, VaultError>) -> Option<Said> {
    gave(opened.map_or_else(kind, |bytes| sha(bytes.as_ref())))
}

fn streamed_from(path: &Path, ring: &Keyring) -> Result<Vec<u8>, VaultError> {
    let file = File::open(path).map_err(|error| VaultError::Io(error.kind()))?;
    let mut opener = stream::Opener::new(file, ring)?;
    let mut out = Vec::new();
    while let Some(chunk) = opener.next_chunk()? {
        out.extend_from_slice(chunk);
    }
    Ok(out)
}

/// The keys' part of a phone's backup, opened: what it holds, hashed, or why not
fn phone_part(part: &[u8], typed: Option<&str>) -> String {
    match phone::open_keys(part, typed) {
        Ok(held) => {
            let said = format!(
                "{}|{}|{}|{}",
                ids(std::slice::from_ref(&held.file)),
                ids(&held.keys),
                int(&held.updated),
                held.password.as_ref().map_or("", |p| p.as_str())
            );
            format!("ok:{}", sha(said.as_bytes()))
        }
        Err(PhoneError::NeedsPassword) => "!needs".to_owned(),
        Err(PhoneError::WrongPassword) => "!wrong".to_owned(),
        Err(PhoneError::Damaged) => "!damaged".to_owned(),
        Err(other) => format!("!{other:?}"),
    }
}

fn sealed(pepper: &Pepper, name: &str, args: &[Value]) -> Option<Said> {
    let text = |at: usize| args.get(at).and_then(str_of);
    let bytes = |at: usize| text(at).and_then(unhex);
    let whole = |at: usize| match args.get(at) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    };
    let both = ring(vec![current(), older()]).ok()?;
    let only = ring(vec![current()]).ok()?;
    match name.strip_prefix("sealed::")? {
        "unseal" => hashed(seal::open(&both, &bytes(0)?)),
        "open" => hashed(seal::open(&both, &bytes(0)?)),
        "needs" => truth(seal::needs_resealing(&both, &bytes(0)?)),
        "field" => hashed(seal::open_field(&both, text(0)?)),
        "field_needs" => truth(seal::field_needs_resealing(&both, text(0)?)),
        "stream" => hashed(streamed_from(Path::new(text(0)?), &both)),
        "file" => hashed(stream::read_file(Path::new(text(0)?), &both, u64::MAX)),
        "original" => hashed(stream::read_original(Path::new(text(0)?), u64::MAX)),
        "reseal" => {
            let path = Path::new(text(0)?);
            let resealed = stream::reseal_file(path, &both, u64::MAX, false, |swap| swap());
            gave(match resealed {
                Ok(()) => {
                    let now = fs::read(path).ok()?;
                    let magic = String::from_utf8_lossy(now.get(..4)?).into_owned();
                    format!(
                        "{}:{magic}",
                        sha(&stream::read_file(path, &only, u64::MAX).ok()?)
                    )
                }
                // with what the file holds after it: it is left as it was
                Err(stream::ResealError::Reading(error)) => {
                    format!("{}:{}", kind(error), sha(&fs::read(path).ok()?))
                }
                Err(_) => return None,
            })
        }
        "verify" => {
            let passwords = Passwords::new(Pepper::from_bytes(made_up(0)), 1);
            let checked = passwords.check(Some(text(0)?), text(1)?).ok()?;
            let stale = password::needs_rehash(text(0)?);
            let matches = u8::from(checked == Checked::Yes);
            gave(format!("{matches}{}", u8::from(stale)))
        }
        "token" => gave(password::token_hash(text(0)?)),
        "recovery" => truth(password::recovery_matches(pepper, text(0)?, text(1)?)),
        "totp" => {
            let step = second::verify_code(text(0)?, text(1)?, whole(2)?, whole(3)?);
            Some(Said::Gave(
                step.map_or(Value::Null, |step| Value::Int(Int::Small(step))),
            ))
        }
        "keyfile" => {
            let loaded = keyfile::load(Path::new(text(0)?));
            gave(loaded.map_or_else(kind, |ring| {
                // every line's key, one that is there twice too, as Python reads them
                let ids: Vec<String> = ring.keys().map(|key| hex_of(&key.id().0)).collect();
                ids.join(",")
            }))
        }
        "phone" => gave(phone_part(&bytes(0)?, opt(args.get(1)?)?)),
        "trailer" => gave(match phone::trailer(&bytes(0)?) {
            Ok(Trailer::Version2 { keys_len }) => format!("v2 {keys_len}"),
            Ok(Trailer::TestFile) => "test".to_owned(),
            Ok(Trailer::Newer) => "newer".to_owned(),
            Ok(Trailer::NotOurs) => "notours".to_owned(),
            Err(PhoneError::Damaged) => "!damaged".to_owned(),
            Err(other) => format!("!{other:?}"),
        }),
        _ => None,
    }
}

fn object(entries: &[(&str, Value)]) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    let map = entries
        .iter()
        .map(|(name, value)| ((*name).to_owned(), value.clone()))
        .collect();
    json::write(&Value::Object(map), style)
}

fn parsed(line: &str, keep_decimals: bool) -> Option<(String, Vec<Value>)> {
    let options = Options {
        max_depth: 64,
        keep_decimals,
    };
    let read = json::read(line, &options).ok()?;
    let (false, Value::Object(mut call)) = (read.mended, read.value) else {
        return None;
    };
    let (Value::Str(name), Value::Array(args)) = (call.remove("fn")?, call.remove("args")?) else {
        return None;
    };
    Some((name, args))
}

/// One line's answer
fn answer(held: &mut Held, line: &str) -> String {
    let said = parsed(line, false).and_then(|(name, args)| {
        // the source keys print a number as the file wrote it, as the FHIR importer reads one
        if let Some(plain) = name.strip_suffix(" floats") {
            run(held, plain, &args)
        } else if name.starts_with("source::") {
            let (name, args) = parsed(line, true)?;
            run(held, &name, &args)
        } else {
            run(held, &name, &args)
        }
    });
    match said {
        Some(Said::Gave(value)) => object(&[("ok", value)]),
        Some(Said::Refused) => object(&[("error", Value::Str("refused".to_owned()))]),
        None => object(&[("error", Value::Str("unreadable".to_owned()))]),
    }
}

fn calls() -> io::Result<()> {
    let mut held = Held {
        pepper: Pepper::from_bytes(made_up(0)),
        ring: None,
    };
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines() {
        writeln!(out, "{}", answer(&mut held, &line?))?;
    }
    out.flush()
}

// ---------------------------------------------------------------- the sealed formats

fn failed<E>(_: E) -> io::Error {
    io::Error::other("a sealed format failed")
}

fn ring(keys: Vec<DataKey>) -> io::Result<Keyring> {
    Keyring::handed_over(keys).map_err(failed)
}

/// The stream of `data` under `key`, written to a file in `dir` that is taken away again
fn streamed(dir: &Path, data: &[u8], key: DataKey) -> io::Result<Vec<u8>> {
    let path = dir.join("streamed.bin");
    stream::write_stream(&path, &ring(vec![key])?, |to| {
        // in pieces that don't fall on the chunks' ends
        data.chunks(100_003).try_for_each(|piece| to.write(piece))
    })
    .map_err(|error: VaultError| failed(error))?;
    let stream = fs::read(&path)?;
    fs::remove_file(&path)?;
    Ok(stream)
}

fn seal_all(dir: &Path) -> io::Result<()> {
    let put = |name: String, bytes: &[u8]| fs::write(dir.join(name), bytes);
    let both = ring(vec![current(), older()])?;
    for size in SIZES {
        let data = pattern(size);
        put(
            format!("sge-{size}.bin"),
            &seal::seal(&current(), &data).map_err(failed)?,
        )?;
        put(format!("sgs-{size}.bin"), &streamed(dir, &data, current())?)?;
        stream::write_file(&dir.join(format!("file-{size}.bin")), &both, &data).map_err(failed)?;
        // made from a source that is taken away again: Python reads every file left here
        let source = dir.join(format!("source-{size}.bin"));
        fs::write(&source, &data)?;
        let copy = dir.join(format!("copy-{size}.bin"));
        offsite::seal_copy(&source, &copy, &current()).map_err(failed)?;
        fs::remove_file(&source)?;
        // sealed with the older key and then again with the current one
        for (name, sealed) in [
            (
                format!("sgeold-{size}.bin"),
                seal::seal(&older(), &data).map_err(failed)?,
            ),
            (format!("sgsold-{size}.bin"), streamed(dir, &data, older())?),
        ] {
            let path = dir.join(&name);
            put(name, &sealed)?;
            stream::reseal_file(&path, &both, u64::MAX, false, |swap| swap()).map_err(failed)?;
        }
    }
    for size in FIELD_SIZES {
        let sealed = seal::seal_field(&current(), &field_text(size)).map_err(failed)?;
        put(format!("field-{size}.txt"), sealed.as_bytes())?;
    }
    let (first, second) = (current(), older());
    let envelope = offsite::seal_envelope(
        &Phrase::from_bytes(phrase_bytes()),
        &[&first, &second],
        WRITER,
        WRITTEN,
    )
    .map_err(failed)?;
    put("envelope.bin".to_owned(), &envelope)?;
    let words = WordList::from_text(&fs::read_to_string(dir.join("wordlist"))?).map_err(failed)?;
    let said = Phrase::from_bytes(phrase_bytes()).words(&words).join(" ");
    put("words.txt".to_owned(), said.as_bytes())?;
    let file = DataKey::from_bytes(made_up(64));
    let locked = Protection::Password(PHONE_TYPED);
    for (name, protection) in [("open", Protection::Readable), ("locked", locked)] {
        let part =
            phone::seal_keys(&file, &[&first, &second], WRITTEN, protection).map_err(failed)?;
        put(format!("phone-{name}.bin"), &part)?;
    }
    let passwords = Passwords::new(Pepper::from_bytes(made_up(0)), 1);
    let mut hashes = Vec::new();
    for typed in PASSWORDS {
        let stored = passwords.hash(typed).map_err(failed)?;
        hashes.push(Value::Array(vec![
            Value::Str(stored),
            Value::Str(typed.to_owned()),
        ]));
    }
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    put(
        "passwords.json".to_owned(),
        json::write(&Value::Array(hashes), style).as_bytes(),
    )
}

fn ids(keys: &[DataKey]) -> String {
    let ids: Vec<String> = keys.iter().map(|key| hex_of(&key.id().0)).collect();
    ids.join(",")
}

fn int(v: &Int) -> String {
    match v {
        Int::Small(n) => n.to_string(),
        Int::Big(digits) => digits.to_string(),
    }
}

/// What a file Python wrote holds, as the hex SHA-256 of it; None where Rust refuses it. A name starting `reseal` is
/// sealed again with the current key, for Python to open.
fn opened(dir: &Path, name: &str) -> Option<String> {
    let path = dir.join(name);
    let kind = name.split(['-', '.']).next()?;
    // what was sealed again opens with the current key alone
    let only = ring(vec![current()]).ok()?;
    let both = ring(vec![current(), older()]).ok()?;
    let phrase = Phrase::from_bytes(phrase_bytes());
    Some(match kind {
        "sge" | "sgeold" => sha(&seal::open(&only, &fs::read(&path).ok()?).ok()?),
        "sgs" | "sgsold" => {
            let mut opener = stream::Opener::new(File::open(&path).ok()?, &only).ok()?;
            let mut hash = Sha256::new();
            while let Some(chunk) = opener.next_chunk().ok()? {
                hash.update(chunk);
            }
            hex_of(&hash.finalize())
        }
        "file" => sha(&stream::read_file(&path, &only, u64::MAX).ok()?),
        "reseal" => {
            stream::reseal_file(&path, &both, u64::MAX, false, |swap| swap()).ok()?;
            sha(&stream::read_file(&path, &only, u64::MAX).ok()?)
        }
        "field" => {
            let text = fs::read_to_string(&path).ok()?;
            sha(seal::open_field(&only, &text).ok()?.as_bytes())
        }
        "copy" => {
            let dest = dir.join(format!("{name}.opened"));
            offsite::open_copy(&path, &dest, &[&current()]).ok()?;
            sha(&fs::read(&dest).ok()?)
        }
        "envelope" => {
            let envelope = offsite::open_envelope(&fs::read(&path).ok()?, &phrase).ok()?;
            let said = format!(
                "{}|{}|{}",
                ids(&envelope.keys),
                envelope.writer,
                int(&envelope.updated)
            );
            sha(said.as_bytes())
        }
        "words" => {
            let list = fs::read_to_string(dir.join("wordlist")).ok()?;
            let list = WordList::from_text(&list).ok()?;
            let typed = fs::read_to_string(&path).ok()?;
            sha(Phrase::parse(&typed, &list).ok()?.as_bytes())
        }
        "phone" => {
            let typed = (name == "phone-locked.bin").then_some(PHONE_TYPED);
            let held = phone::open_keys(&fs::read(&path).ok()?, typed).ok()?;
            let said = format!(
                "{}|{}|{}|{}",
                ids(std::slice::from_ref(&held.file)),
                ids(&held.keys),
                int(&held.updated),
                held.password.as_ref().map_or("", |p| p.as_str())
            );
            sha(said.as_bytes())
        }
        "passwords" => {
            // [stored, typed] rows: whether each matches, and whether it wants hashing again
            let options = Options {
                max_depth: 4,
                keep_decimals: false,
            };
            let rows = json::read(&fs::read_to_string(&path).ok()?, &options).ok()?;
            let passwords = Passwords::new(Pepper::from_bytes(made_up(0)), 1);
            let said: Option<Vec<String>> = list(&rows.value)?
                .iter()
                .map(|row| {
                    let row = list(row)?;
                    let (stored, typed) = (str_of(row.first()?)?, str_of(row.get(1)?)?);
                    let checked = passwords.check(Some(stored), typed).ok()?;
                    let stale = password::needs_rehash(stored);
                    let matches = u8::from(checked == Checked::Yes);
                    Some(format!("{matches}{}", u8::from(stale)))
                })
                .collect();
            said?.join(",")
        }
        _ => return None,
    })
}

fn open_all(dir: &Path) -> io::Result<()> {
    let mut names = Vec::new();
    for entry in fs::read_dir(dir)? {
        if let Ok(name) = entry?.file_name().into_string()
            && name != "wordlist"
        {
            names.push(name);
        }
    }
    names.sort();
    let mut out = io::stdout().lock();
    for name in names {
        let said = opened(dir, &name).map_or_else(
            || ("error", Value::Str("refused".to_owned())),
            |held| ("ok", Value::Str(held)),
        );
        writeln!(out, "{}", object(&[("name", Value::Str(name)), said]))?;
    }
    out.flush()
}

/// `stored.zip`, of files stored as they are, and `packed.zip`, of deflated ones: what `tests/test_rust_parity.py`
/// writes with `zipfile`
fn zips(dir: &Path) -> io::Result<()> {
    let stamp = DateTime::parse("2026-03-04T05:06:07")
        .ok_or_else(|| io::Error::other("the made-up time"))?;
    for (name, packed) in [("stored.zip", false), ("packed.zip", true)] {
        let mut zip = ZipOut::new(File::create(dir.join(name))?, stamp);
        for (file, size) in ZIPPED {
            let data = pattern(size);
            let held = format!("held/{file}");
            if packed {
                zip.bytes(&held, &data).map_err(io::Error::other)?;
            } else {
                zip.stored(&held, &data).map_err(io::Error::other)?;
            }
            zip.file(file, packed, &mut data.as_slice())
                .map_err(io::Error::other)?;
        }
        zip.finish().map_err(io::Error::other)?;
    }
    Ok(())
}

fn main() -> io::Result<()> {
    let mut args = std::env::args_os().skip(1);
    match (args.next(), args.next()) {
        (None, _) => calls(),
        (Some(mode), Some(dir)) if mode == "seal" => seal_all(Path::new(&dir)),
        (Some(mode), Some(dir)) if mode == "open" => open_all(Path::new(&dir)),
        (Some(mode), Some(dir)) if mode == "zip" => zips(Path::new(&dir)),
        _ => Err(io::Error::other(
            "usage: parity [seal DIR | open DIR | zip DIR]",
        )),
    }
}
