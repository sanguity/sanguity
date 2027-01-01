//! What `{:?}` prints of the types that can hold a file's text or a value: kinds and counts, neither of the two.

use std::borrow::Cow;

use pycompat::json::Value;
use records::import::csv::header::{Fields, Header};
use records::import::csv::mapper::{Guess, Sniffed, check_columns};
use records::import::{Budget, Data, Field, Limits, Question, Read, Refusal, Stop, Warning};
use records::labs::build::build;
use records::labs::dates::{DateParts, DayMonth};
use records::labs::names::LabNames;
use records::labs::number::{Comparator, Number, ValueParts};
use records::labs::ranges::{Bounds, Edge};
use records::labs::row::{LabResult, SkipWhy, Skipped};
use records::labs::units::After;

const TEXT: &str = "zzmarker";
const DIGITS: &str = "8675309";
const N: u32 = 8_675_309;
const NUMBER: Number = Number {
    value: 8_675_309.0,
    whole: true,
};

fn shows_nothing(what: &str, printed: String) {
    assert!(!printed.contains(TEXT), "{what}: a text is printed");
    assert!(!printed.contains(DIGITS), "{what}: a number is printed");
}

fn text() -> String {
    TEXT.to_owned()
}

#[test]
fn a_values_parts_and_what_follows_a_number_are_counted_only() {
    let parts = ValueParts {
        comparator: TEXT,
        number: DIGITS,
        rest: TEXT,
        touching: true,
    };
    shows_nothing("ValueParts", format!("{parts:?} {parts:#?}"));
    let after = After {
        unit: text(),
        flag: text(),
    };
    shows_nothing("After", format!("{after:?} {after:#?}"));
}

#[test]
fn a_dates_parts_show_their_kind_only() {
    let ymd = DateParts::Ymd {
        year: N,
        month: N,
        day: N,
        time: Cow::Borrowed(DIGITS),
    };
    let either = DateParts::Either {
        a: N,
        b: N,
        year: N,
        sep: '/',
        time: Cow::Borrowed(TEXT),
    };
    for (kind, parts) in [("Ymd", ymd), ("Either", either)] {
        let printed = format!("{parts:?} {parts:#?}");
        assert!(printed.contains(kind), "{kind}");
        shows_nothing(kind, printed);
    }
}

#[test]
fn a_number_and_its_limits_show_no_value() {
    shows_nothing("Number", format!("{NUMBER:?} {NUMBER:#?}"));
    let bounds = Bounds {
        lo: Some(NUMBER),
        hi: Some(NUMBER),
        edge: Edge::Below,
    };
    shows_nothing("Bounds", format!("{bounds:?} {bounds:#?}"));
}

#[test]
fn a_result_and_the_data_built_of_it_show_no_cell() {
    let result = LabResult {
        t: text(),
        test: text(),
        x: Some(NUMBER),
        cmp: Comparator::Below,
        reported: DIGITS.to_owned(),
        unit: text(),
        range: text(),
        lo: Some(NUMBER),
        hi: Some(NUMBER),
        edge: Edge::Above,
        flag: text(),
        kept: text(),
        panel: text(),
        lab: text(),
        loinc: text(),
        unread: Vec::new(),
    };
    shows_nothing("LabResult", format!("{result:?}"));
    let mut b = Budget::new(Limits::default());
    let data = build(vec![result], TEXT, TEXT, &LabNames::built_in(), &mut b).unwrap();
    shows_nothing("LabData", format!("{data:?}"));
    let read = Read {
        data: Data::Labs(data),
        warnings: vec![
            Warning::Plain(text()),
            Warning::Check(text()),
            Warning::NotRead {
                text: text(),
                file: text(),
                why: true,
            },
        ],
        dates: vec![(text(), vec![question()])],
        took: vec![text()],
        ..Read::default()
    };
    shows_nothing("Read", format!("{read:?} {read:#?}"));
    let value = Data::Value(Value::Str(text()));
    shows_nothing("Data", format!("{value:?}"));
}

fn question() -> Question {
    Question {
        sep: '/',
        sample: DIGITS.to_owned(),
        items: vec![text(), text()],
        n: 3,
        read_as: DayMonth::DayFirst,
        chosen: false,
    }
}

#[test]
fn what_is_found_and_said_of_a_file_shows_no_text() {
    shows_nothing("Question", format!("{:?}", question()));
    let header = Header {
        line: 0,
        end: 1,
        delimiter: ',',
        cells: vec![text(), DIGITS.to_owned()],
        columns: Fields::default(),
        unnamed: false,
    };
    shows_nothing("Header", format!("{header:?}"));
    let sniffed = Sniffed {
        files: vec![(text(), 0)],
        headers: vec![text()],
        lookup_headers: vec![text()],
        samples: vec![vec![DIGITS.to_owned()]],
        guesses: vec![Guess {
            column: 0,
            field: Field::Date,
            guessed: true,
        }],
    };
    shows_nothing("Sniffed", format!("{sniffed:?}"));
    let refusal = Refusal::NoColumn {
        rel: text(),
        missing: vec![Field::Date],
        cells: vec![text(), DIGITS.to_owned()],
        unnamed: false,
    };
    shows_nothing("Stop", format!("{:?}", Stop::from(refusal)));
    let skipped = Skipped {
        why: SkipWhy::NoDate,
        note: text(),
    };
    // it has no `Debug`; its reason does
    shows_nothing("SkipWhy", format!("{:?}", skipped.why));
    let columns = Value::Object([(text(), Value::Str(text()))].into_iter().collect());
    let headers = Value::Array(vec![Value::Str(text())]);
    let error = check_columns(&headers, &columns).err().unwrap();
    shows_nothing("ColumnsError", format!("{error:?}"));
}
