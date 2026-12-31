//! One row of a lab spreadsheet, what a comma is in a file, and a number that a comma split: against what 0.4.2 wrote
//! (`python3 tools/pycompat_data.py lab_row`), each scanner against its pattern matched as Python's `re` matches it,
//! and on long text.

mod keyed_table;

use keyed_table::{Said, check, gave, list, read, text};
use proptest::prelude::*;
use proptest::test_runner::{Config, TestRunner};
use std::time::{Duration, Instant};

use pycompat::float_repr;
use pycompat::json::Value;
use pycompat::re::{Flags, Regex};
use pycompat::text::strip;
use records::import::csv::commas::{Commas, Split, is_after_comma, is_unit_alone, is_whole};
use records::import::csv::header::table;
use records::import::csv::warnings::Kept;
use records::import::{Budget, Limits, Stop};
use records::labs::dates::{DayMonth, Order, Reads};
use records::labs::names::LabNames;
use records::labs::number::{DecimalComma, Number};
use records::labs::row::{
    LabResult, RowIn, SkipWhy, Skipped, cell_said, printed_numbers, quoted_decimal_commas,
    read_row, trailing_flag, unit_shaped, writes_decimal_commas,
};

const TABLE: &str = include_str!("data/lab_row.tsv");

const MODES: [DecimalComma; 3] = [DecimalComma::Unknown, DecimalComma::Yes, DecimalComma::No];

/// A number as the tables write it
fn said(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(n) if n.whole => Value::Str(format!("i{:.0}", n.value)),
        Some(n) => Value::Str(format!("f{}", float_repr(n.value))),
    }
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn mode(v: &Value) -> Option<DecimalComma> {
    match v {
        Value::Null => Some(DecimalComma::Unknown),
        Value::Bool(true) => Some(DecimalComma::Yes),
        Value::Bool(false) => Some(DecimalComma::No),
        _ => None,
    }
}

fn mode_said(c: DecimalComma) -> Value {
    match c {
        DecimalComma::Unknown => Value::Null,
        DecimalComma::Yes => Value::Bool(true),
        DecimalComma::No => Value::Bool(false),
    }
}

fn texts(v: &Value) -> Option<Vec<&str>> {
    list(v)?.iter().map(text).collect()
}

/// A table's row of cells, stripped as `get` gives them
fn row_in(v: &Value) -> Option<RowIn<'_>> {
    let cells = texts(v)?;
    let at = |i: usize| cells.get(i).copied().map(strip);
    Some(RowIn {
        date: at(0)?,
        time: at(1)?,
        test: at(2)?,
        value: at(3)?,
        unit: at(4)?,
        range: at(5)?,
        low: at(6)?,
        high: at(7)?,
        flag: at(8)?,
        panel: at(9)?,
        lab: at(10)?,
        loinc: at(11)?,
    })
}

fn order_of(v: &Value) -> Option<Order> {
    let Value::Object(map) = v else {
        return None;
    };
    map.iter()
        .map(|(sep, way)| {
            let reads = match way {
                Value::Bool(true) => Reads::As(DayMonth::DayFirst),
                Value::Bool(false) => Reads::As(DayMonth::MonthFirst),
                _ => Reads::Unclear,
            };
            Some((sep.chars().next()?, reads))
        })
        .collect()
}

fn part(k: Kept) -> &'static str {
    match k {
        Kept::Value => "value",
        Kept::Range => "range",
        Kept::Text => "text",
        Kept::Comma => "comma",
    }
}

fn answer(r: &RowIn, got: Result<LabResult, Skipped>) -> Value {
    Value::Array(match got {
        Err(s) => {
            let why = match s.why {
                SkipWhy::NoTest => "NoTest",
                SkipWhy::NoDate => "NoDate",
                SkipWhy::DateUnread => "DateUnread",
                SkipWhy::NoValue => "NoValue",
            };
            vec![string("skip"), string(why), Value::Str(s.note)]
        }
        Ok(x) => {
            let copied = [&x.test, &x.reported, &x.panel, &x.lab, &x.loinc];
            assert_eq!(copied, [r.test, r.value, r.panel, r.lab, r.loinc]);
            let cmp = match x.cmp {
                records::labs::number::Comparator::None => "",
                records::labs::number::Comparator::Below => "<",
                records::labs::number::Comparator::AtMost => "<=",
                records::labs::number::Comparator::Above => ">",
                records::labs::number::Comparator::AtLeast => ">=",
            };
            let unread = x
                .unread
                .iter()
                .map(|(k, s)| Value::Array(vec![string(part(*k)), string(s)]))
                .collect();
            vec![
                string("ok"),
                Value::Str(x.t),
                said(x.x),
                string(cmp),
                Value::Str(x.unit),
                Value::Str(x.range),
                said(x.lo),
                said(x.hi),
                string(x.edge.sign()),
                Value::Str(x.flag),
                Value::Str(x.kept),
                Value::Array(unread),
            ]
        }
    })
}

fn split_said(s: Option<Split>) -> Value {
    match s {
        None => Value::Null,
        Some(Split::Sure) => string("split"),
        Some(Split::Maybe) => string("maybe"),
    }
}

/// What [`Commas`] reads of each row, the file being the header's line and the rows'
fn commas_of(header: &str, rows: &[Vec<&str>]) -> Option<Vec<Option<Split>>> {
    let mut file = header.to_owned() + "\n";
    for row in rows {
        // a cell with a comma is one that had quote marks around it
        let cells: Vec<String> = row
            .iter()
            .map(|c| match c.contains(',') {
                true => format!("\"{c}\""),
                false => (*c).to_owned(),
            })
            .collect();
        file += &(cells.join(",") + "\n");
    }
    let mut b = Budget::new(Limits::default());
    let t = table(&"f.csv".to_owned(), &file, None, false, None, &mut b).ok()?;
    let all: Vec<usize> = (0..t.rows.len()).collect();
    let commas = Commas::new(&t, &all, &mut b).ok()?;
    Some(rows.iter().map(|row| commas.read(row)).collect())
}

#[test]
fn a_row_is_read_as_python_reads_it() {
    let names = LabNames::built_in();
    assert_eq!(TABLE.lines().count(), 2532);
    check(TABLE, "read_row", 1066, |args| {
        let r = row_in(args.first()?)?;
        let c = mode(args.get(1)?)?;
        let order = order_of(args.get(2)?)?;
        let bounds = *args.get(3)? == Value::Bool(true);
        Some(Some(answer(&r, read_row(&r, c, &order, bounds, &names))))
    });
    check(TABLE, "printed_numbers", 253, |args| {
        let cells = texts(args.first()?)?;
        let [printed, unit, test] = [1, 2, 3].map(|i| args.get(i).and_then(text));
        let found = printed_numbers(&cells, printed?, unit?, test?, &names);
        Some(Some(Value::Array(
            found.into_iter().map(Value::Str).collect(),
        )))
    });
}

#[test]
fn a_file_s_commas_are_told_as_python_tells_them() {
    let names = LabNames::built_in();
    check(TABLE, "writes_decimal_commas", 303, |args| {
        let rows = list(args.first()?)?
            .iter()
            .map(row_in)
            .collect::<Option<Vec<_>>>()?;
        Some(Some(mode_said(writes_decimal_commas(
            rows.into_iter(),
            &names,
        ))))
    });
    check(TABLE, "quoted_decimal_commas", 400, |args| {
        let values = texts(args.first()?)?;
        Some(Some(mode_said(quoted_decimal_commas(values.into_iter()))))
    });
}

#[test]
fn a_split_number_is_told_as_python_tells_it() {
    check(TABLE, "commas", 510, |args| -> Option<Said> {
        let header = texts(args.first()?)?.join(",");
        let rows = list(args.get(1)?)?
            .iter()
            .map(texts)
            .collect::<Option<Vec<_>>>()?;
        let found = commas_of(&header, &rows)?;
        Some(Some(Value::Array(
            found.into_iter().map(split_said).collect(),
        )))
    });
    // (the table's reader and the helpers it shares are used whole)
    assert_eq!(read("\"a\""), gave("a".to_owned()));
}

/// A row with a test, a date and these, read with the built-in names
fn typed<'a>(value: &'a str, unit: &'a str, range: &'a str) -> RowIn<'a> {
    RowIn {
        date: "2025-01-01",
        test: "Probe",
        value,
        unit,
        range,
        ..RowIn::default()
    }
}

/// A row that is read; a macro, so that the unwrap stands in the test that asks
macro_rules! read_as {
    ($r:expr, $c:expr) => {
        read_row($r, $c, &Order::new(), true, &LabNames::built_in())
            .ok()
            .unwrap()
    };
}

fn number(x: Option<Number>) -> Option<f64> {
    x.map(|n| n.value)
}

/// (number, unit, flag) of a typed value, in a range of 3 to 500
fn three(value: &str, unit: &str) -> (Option<f64>, String, String) {
    let r = read_as!(&typed(value, unit, "3 - 500"), DecimalComma::No);
    (number(r.x), r.unit, r.flag)
}

#[test]
fn not_fully_understood_is_text() {
    for (value, unit) in [
        ("1l.9", "g/dL"),
        ("1O.2", "mmol/L"),
        ("9 or 90", "mg/dL"),
        ("0.9 to 1.1", "mg/dL"),
        ("4 repeat 14", "mmol/L"),
        ("13.8 see note 2", "g/dL"),
        ("1O", "g/dL"),
        ("1l", "L"),
        ("5.2 mmol/L", "mg/dL"),
        ("1.5 x10^3", "uL"),
        ("4.5x", "mmol/L"),
        ("1l.9", ""),
        ("1O.2 mmol/L", ""),
        ("1Og/dL", ""),
        ("1l g/dL", ""),
        ("1l/min", ""),
        ("9 or 90", ""),
        ("9 repeat/14", ""),
        ("4,5x", ""),
        ("1.5 x10^3", ""),
        ("2 fasting", ""),
    ] {
        let want = (None, unit.to_owned(), String::new());
        assert_eq!(three(value, unit), want, "{value:?} {unit:?}");
    }
    for (value, unit, x, u, flag) in [
        ("5.2 mg/dL", "", 5.2, "mg/dL", ""),
        ("5.2 mg/dl", "mg/dL", 5.2, "mg/dL", ""),
        ("180mg/dL", "", 180.0, "mg/dL", ""),
        ("250 10^3/uL", "K/uL", 250.0, "K/uL", ""),
        ("250 x10E3/uL", "", 250.0, "x10E3/uL", ""),
        ("6 10^9/L", "", 6.0, "10^9/L", ""),
        ("90 mL/min/1.73 m2", "", 90.0, "mL/min/1.73 m2", ""),
        ("5.4 % of total Hgb", "", 5.4, "% of total Hgb", ""),
        ("12 mg/g creat", "", 12.0, "mg/g creat", ""),
        ("4 /hpf", "", 4.0, "/hpf", ""),
        ("90 fL", "", 90.0, "fL", ""),
        ("15 mm/hr", "", 15.0, "mm/hr", ""),
        ("30 mg/24 h", "", 30.0, "mg/24 h", ""),
        ("6 mIU/mL", "", 6.0, "mIU/mL", ""),
        ("2 L", "g/dL", 2.0, "g/dL", "L"),
        ("600 mg/dL H", "mg/dL", 600.0, "mg/dL", "H"),
        ("5%", "", 5.0, "%", ""),
    ] {
        let want = (Some(x), u.to_owned(), flag.to_owned());
        assert_eq!(three(value, unit), want, "{value:?} {unit:?}");
    }
}

#[test]
fn text_after_a_number() {
    assert_eq!(three("1l", "").0, None);
    assert_eq!(three("1Og/dL", "").0, None);
    assert_eq!(three("45 %", ""), (Some(45.0), "%".into(), String::new()));
    let same = (Some(250.0), "K/mcL".into(), String::new());
    assert_eq!(three("250 x10E3/uL", "K/mcL"), same);
    assert_eq!(three("5 no", ""), (None, String::new(), String::new()));
    // text, with the flag it ends in
    assert_eq!(three("2+ casts H", "").2, "H");
}

fn marks(rows: &[(&str, &str, &str)]) -> DecimalComma {
    let rows = rows
        .iter()
        .map(|&(value, unit, range)| typed(value, unit, range));
    writes_decimal_commas(rows, &LabNames::built_in())
}

#[test]
fn a_comma_is_read_as_the_file_shows() {
    use DecimalComma::{No, Unknown, Yes};
    let b12 = ("1,250", "pg/mL", "200 - 1,100");
    let plain = ("1,250", "pg/mL", "");
    for (first, other, c, x, hi) in [
        (b12, ("14.2", "g/dL", ""), No, Some(1250.0), Some(1100.0)),
        (
            b12,
            ("4", "mmol/L", "3.5 - 5.1"),
            No,
            Some(1250.0),
            Some(1100.0),
        ),
        (
            b12,
            ("1,234.5", "ng/mL", ""),
            No,
            Some(1250.0),
            Some(1100.0),
        ),
        (
            ("1,250", "pg/mL", "0,2 - 1,1"),
            ("4", "mmol/L", ""),
            Yes,
            Some(1.25),
            Some(1.1),
        ),
        (plain, ("1.234,5", "ng/mL", ""), Yes, Some(1.25), None),
        (plain, ("<0,500", "mg/L", ""), Yes, Some(1.25), None),
        (plain, ("140", "mmol/L", ""), Unknown, None, None),
        (plain, ("2.345", "mU/L", ""), Unknown, None, None),
        (plain, ("14.2", "g/dL", "13,5 - 17,5"), Unknown, None, None),
    ] {
        assert_eq!(marks(&[first, other]), c, "{other:?}");
        let r = read_as!(&typed(first.0, first.1, first.2), c);
        assert_eq!((number(r.x), number(r.hi)), (x, hi), "{other:?}");
        let unread: Vec<Kept> = r.unread.iter().map(|u| u.0).collect();
        assert_eq!(unread.contains(&Kept::Value), x.is_none(), "{other:?}");
    }
}

#[test]
fn a_comment_doesnt_say_what_a_comma_is() {
    let tsh = ("2,345", "mU/l", "");
    for more in [
        [("4,1", "mmol/l", ""), ("12.03. nicht auswertbar", "", "")],
        [("4,1 mmol/l", "", ""), ("1.5 of 3", "", "")],
        [("4,1 H", "mmol/l", ""), ("2.5 siehe Text", "mg/l", "")],
    ] {
        assert_eq!(
            marks(&[tsh, more[0], more[1]]),
            DecimalComma::Yes,
            "{more:?}"
        );
    }
    assert_eq!(
        marks(&[tsh, ("4,1 siehe Text", "", "")]),
        DecimalComma::Unknown
    );
}

#[test]
fn no_thousands_after_a_leading_zero() {
    let values = ["0,500", "0,05", "1,250", "12,500"];
    let read = |c| {
        values.map(|v| {
            let r = read_as!(&typed(v, "", ""), c);
            (number(r.x), r.unread.len())
        })
    };
    let thousands = [
        (None, 1),
        (Some(0.05), 0),
        (Some(1250.0), 0),
        (Some(12500.0), 0),
    ];
    assert_eq!(read(DecimalComma::No), thousands);
    let decimals = [0.5, 0.05, 1.25, 12.5].map(|x| (Some(x), 0));
    assert_eq!(read(DecimalComma::Yes), decimals);
    let range = read_as!(&typed("5", "", "<0,500"), DecimalComma::No);
    assert_eq!(range.unread, [(Kept::Range, "<0,500".to_owned())]);
}

#[test]
fn a_comparator_counts_toward_the_decimal_comma() {
    let c = quoted_decimal_commas(["<4,5", "1,250"].into_iter());
    assert_eq!(c, DecimalComma::Yes);
    assert_eq!(number(read_as!(&typed("1,250", "", ""), c).x), Some(1.25));
    // a number with a point says no
    let c = quoted_decimal_commas(["<4,5", "4.5"].into_iter());
    assert_eq!(c, DecimalComma::No);
}

#[test]
fn millions_as_the_only_evidence() {
    assert_eq!(marks(&[("1,250,000", "", "")]), DecimalComma::No);
    let c = quoted_decimal_commas(["1,250,000"].into_iter());
    assert_eq!(c, DecimalComma::No);
    assert_eq!(
        number(read_as!(&typed("1,250,000", "", ""), c).x),
        Some(1_250_000.0)
    );
}

#[test]
fn a_grouping_that_is_none_is_kept_as_text() {
    assert_eq!(marks(&[("12,34.5", "", "")]), DecimalComma::No);
    for c in MODES {
        let r = read_as!(&typed("12,34.5", "", ""), c);
        assert_eq!(number(r.x), None);
        assert_eq!(r.unread, [(Kept::Value, "12,34.5".to_owned())]);
    }
}

#[test]
fn groups_by_apostrophe_no_break_and_narrow_space() {
    for (value, x) in [
        ("1'234", 1234.0),
        ("1\u{a0}234,5", 1234.5),
        ("1\u{202f}234", 1234.0),
    ] {
        let r = read_as!(&typed(value, "", ""), DecimalComma::Unknown);
        assert_eq!(number(r.x), Some(x), "{value:?}");
    }
    assert_eq!(marks(&[("1\u{202f}234,5", "", "")]), DecimalComma::Yes);
}

#[test]
fn low_and_high_make_the_range() {
    let r = RowIn {
        low: "13.5",
        high: "17.5",
        ..typed("14.2", "g/dL", "")
    };
    let read = read_as!(&r, DecimalComma::No);
    assert_eq!(read.range, "13.5 - 17.5");
    assert_eq!((number(read.lo), number(read.hi)), (Some(13.5), Some(17.5)));
    let low = read_as!(&RowIn { high: "", ..r }, DecimalComma::No);
    assert_eq!(low.range, ">=13.5");
    let high = read_as!(&RowIn { low: "", ..r }, DecimalComma::No);
    assert_eq!(high.range, "<=17.5");
    // a file without the two columns
    let none = read_row(
        &r,
        DecimalComma::No,
        &Order::new(),
        false,
        &LabNames::built_in(),
    );
    assert_eq!(none.ok().unwrap().range, "");
}

#[test]
fn a_row_left_out_says_why_and_quotes_little() {
    let names = LabNames::built_in();
    let why = |r: RowIn| {
        let s = read_row(&r, DecimalComma::No, &Order::new(), true, &names)
            .err()
            .unwrap();
        (s.why, s.note)
    };
    let row = typed("5", "", "");
    assert_eq!(
        why(RowIn { test: "", ..row }),
        (SkipWhy::NoTest, String::new())
    );
    assert_eq!(
        why(RowIn { date: "", ..row }),
        (SkipWhy::NoDate, String::new())
    );
    assert_eq!(
        why(RowIn { value: "", ..row }),
        (SkipWhy::NoValue, String::new())
    );
    let unread = why(RowIn {
        date: "31/31/2025",
        ..row
    });
    assert_eq!(unread, (SkipWhy::DateUnread, " ('31/31/2025')".to_owned()));
    let long = "é".repeat(131_072);
    let cut = format!("'{}…'", "é".repeat(79));
    assert_eq!(cell_said(&long), cut);
    assert_eq!(cell_said("a'b"), "\"a'b\"");
    assert_eq!(cell_said(&"x".repeat(80)), format!("'{}'", "x".repeat(80)));
}

const DAY: &str = "2025-03-14";

fn splits_of(header: &str, rows: &[&str]) -> Option<Vec<Option<Split>>> {
    let rows: Vec<String> = rows.iter().map(|r| r.replace('@', DAY)).collect();
    let rows: Vec<Vec<&str>> = rows.iter().map(|r| r.split(',').collect()).collect();
    commas_of(header, &rows)
}

macro_rules! splits {
    ($header:expr, $rows:expr $(,)?) => {
        splits_of($header, $rows).unwrap()
    };
}

#[test]
fn a_split_value_isnt_saved_as_half() {
    use Split::{Maybe, Sure};
    for (header, bad, good) in [
        ("Date,Test,Value", "@,Kalium,4,1", "@,Natrium,140"),
        (
            "Date,Test,Value,Unit",
            "@,Kalium,4,1,mmol/L",
            "@,Natrium,140,mmol/L",
        ),
        ("Date,Test,Value,Unit", "@,INR,2,5", "@,Natrium,140,mmol/L"),
        (
            "Date,Test,Value,Low,High",
            "@,Kalium,4,1,3,5,5,1",
            "@,Natrium,140,135,145",
        ),
        (
            "Date,Test,Value,Range",
            "@,Kalium,4,1,3-5",
            "@,Natrium,140,135-145",
        ),
    ] {
        assert_eq!(
            splits!(header, &[bad, good]),
            [Some(Sure), None],
            "{header} {bad}"
        );
    }
    // a column without a name: read as 140, and said
    let found = splits!(
        "Date,Test,Value",
        &["@,Natrium,140,12", "@,Kalium,5,fasting"],
    );
    assert_eq!(found, [Some(Maybe), None]);
    let r = read_as!(&typed("140", "", ""), DecimalComma::No);
    assert_eq!(number(r.x), Some(140.0));
}

#[test]
fn a_split_number_with_decimals_or_a_percent_is_left_out() {
    for bad in ["@,A,1,234.5", "@,A,4,1 %"] {
        let found = splits!("Date,Test,Value", &[bad, "@,B,140"]);
        assert_eq!(found, [Some(Split::Sure), None], "{bad}");
    }
}

#[test]
fn a_unit_column_holding_digits_is_two_reasons_to_doubt() {
    let header = "Date,Test,Value,Unit";
    let of = |rows: &[&str]| splits!(header, rows).first().copied().flatten();
    // what follows is no unit: any digits but "1"
    assert_eq!(of(&["@,INR,2,5", "@,K,5,mmol/L"]), Some(Split::Sure));
    // "1" is a ratio's unit, unless the rest shows the row is one cell longer
    assert_eq!(of(&["@,K,2,1,mmol/L", "@,K,5,mmol/L"]), Some(Split::Sure));
    assert_eq!(of(&["@,INR,2,1", "@,K,5,mmol/L"]), Some(Split::Maybe));
    assert_eq!(of(&["@,INR,2,1", "@,K,5.2,mmol/L"]), None);
}

#[test]
fn a_date_column_right_of_the_value_holds_the_check() {
    let header = "Test,Value,Date";
    let found = splits!(header, &["K,4,1,@", "K,5,@"]);
    assert_eq!(found, [Some(Split::Sure), None]);
    // moved back by one, no date would stand where the date is read
    let found = splits!(header, &["K,5,12,fasting", "K,5,@"]);
    assert_eq!(found, [None, None]);
}

#[test]
fn a_file_of_semicolons_has_no_split_numbers() {
    let mut b = Budget::new(Limits::default());
    let file = format!("Date;Test;Value\n{DAY};Natrium;140;12\n");
    let t = table(&"f.csv".to_owned(), &file, None, false, None, &mut b)
        .ok()
        .unwrap();
    let commas = Commas::new(&t, &[0], &mut b).unwrap();
    assert_eq!(commas.read(&[DAY, "Natrium", "140", "12"]), None);
}

#[test]
fn what_the_check_holds_is_counted_and_given_back() {
    let mut b = Budget::new(Limits::default());
    let file = format!("Date,Test,Value,Unit\n{DAY},K,5,mmol/L\n{DAY},K,5,mg/dL\n");
    let t = table(&"f.csv".to_owned(), &file, None, false, None, &mut b)
        .ok()
        .unwrap();
    let limits = Limits {
        held_bytes: 4,
        ..Limits::default()
    };
    let small = Commas::new(&t, &[0, 1], &mut Budget::new(limits));
    assert!(matches!(small, Err(Stop::Refused(_))));
    let mut own = Budget::new(Limits {
        held_bytes: 1_000,
        ..Limits::default()
    });
    Commas::new(&t, &[0, 1], &mut own)
        .unwrap()
        .release(&mut own);
    own.hold(1_000).unwrap();
}

#[test]
fn a_result_s_debug_quotes_nothing() {
    let r = read_as!(&typed("5", "mg/dL", "3 - 9"), DecimalComma::No);
    assert_eq!(format!("{r:?}"), "LabResult");
}

/// Whether [`Commas::new`] can be made of these cells after the value, in a budget of `held` bytes
fn held_in(after: &[String], held: u64) -> Option<bool> {
    let mut file = "Date,Test,Value,Unit\n".to_owned();
    for cell in after {
        file += &format!("{DAY},K,5,{cell}\n");
    }
    let mut b = Budget::new(Limits::default());
    let t = table(&"f.csv".to_owned(), &file, None, false, None, &mut b).ok()?;
    let all: Vec<usize> = (0..t.rows.len()).collect();
    let limits = Limits {
        held_bytes: held,
        ..Limits::default()
    };
    Some(Commas::new(&t, &all, &mut Budget::new(limits)).is_ok())
}

#[test]
fn the_words_after_a_value_are_borrowed_and_the_map_of_them_counted() {
    // nothing of a long word is copied
    assert_eq!(held_in(&["w".repeat(100_000)], 500), Some(true));
    // and a hundred words take the map a reference each, at the least
    let words: Vec<String> = (0..100).map(|i| format!("u{i}")).collect();
    let least = u64::try_from(100 * size_of::<&str>()).ok();
    assert_eq!(least.and_then(|n| held_in(&words, n)), Some(false));
    assert_eq!(held_in(&words, 10_000), Some(true));
}

/// Made-up text out of what the patterns look for
fn any_text() -> impl Strategy<Value = String> {
    let piece = prop_oneof![
        prop::sample::select(vec![
            "0", "1", "5", "34", "567", ".", ",", " ", " ", "\n", "\t", "\u{a0}", "\u{1c}", "+",
            "-", "<", ">", "=", "≤", "≥", "or", "OR", "\u{663}", "x", "*", "%",
        ]),
        prop::sample::select(vec![
            "H",
            "HH",
            "L",
            "LL",
            "high",
            "HIGH",
            "Low",
            "h\u{130}gh",
            "h\u{131}gh",
            "/",
            "^",
            "µ",
            "μ",
            "m",
            "g",
            "dL",
            "(",
            ")",
            "\u{17f}",
        ]),
    ];
    prop::collection::vec(piece, 0..10).prop_map(|pieces| pieces.concat())
}

#[test]
fn the_scanners_read_as_the_patterns_do() {
    let regex = |p: &str, ascii: bool| {
        let flags = Flags {
            ascii,
            ..Flags::default()
        };
        Regex::new(p, flags).ok().unwrap()
    };
    let unit = regex(r"(?=.*[A-Za-z%µμ])[A-Za-zµμ%/^*0-9.\s]+", false);
    let flag = regex(r"(?<!\S)(HH|LL|H|L|(?i:high|low))\s*+\*?$", false);
    let comma = regex(r"\s*+[<>≤≥=]*+\s*+-?(?:\d+,\d{1,2}|0,\d+)\s*", false);
    let point = regex(r"\s*+[<>≤≥=]*+\s*+-?\d+\.\d+\s*", false);
    let bounds = r"<\s*(?:(?i:or)\s*)?=|>\s*(?:(?i:or)\s*)?=|=\s*<|=\s*>|<|>|≤|≥";
    let whole = regex(&format!(r"\s*+(?:{bounds})?\s*+[-+]?\d++\s*+"), true);
    let after = regex(
        r"(?:\d{3}\.\d++|\d{1,4})(?:\s*+%|\s*+[A-Za-zµμ][A-Za-z0-9µμ^.]*+/[A-Za-z0-9µμ^.]++)?(?:\s*+(?:HH|LL|H|L|(?i:high|low)))?\s*+\*?",
        true,
    );
    let alone = regex(r"%|[A-Za-zµμ][A-Za-z0-9µμ^.]*+/[A-Za-z0-9µμ^.]++", true);
    let config = Config {
        cases: 20_000,
        failure_persistence: None,
        ..Config::default()
    };
    TestRunner::new(config)
        .run(&any_text(), |s| {
            let full = |r: &Regex| r.fullmatch(&s).unwrap().is_some();
            prop_assert_eq!(unit_shaped(&s), full(&unit), "{:?}", s);
            let found = flag.search(&s).unwrap();
            prop_assert_eq!(trailing_flag(&s), found.and_then(|m| m.group(1)), "{:?}", s);
            prop_assert_eq!(is_whole(&s), full(&whole), "{:?}", s);
            prop_assert_eq!(is_after_comma(&s), full(&after), "{:?}", s);
            prop_assert_eq!(is_unit_alone(&s), full(&alone), "{:?}", s);
            // the two patterns of a file of commas, through what they decide
            let yes = quoted_decimal_commas([s.as_str()].into_iter()) == DecimalComma::Yes;
            prop_assert_eq!(yes, full(&comma), "{:?}", s);
            let kept = quoted_decimal_commas(["0,5", s.as_str()].into_iter()) == DecimalComma::Yes;
            prop_assert_eq!(!kept, full(&point), "{:?}", s);
            Ok(())
        })
        .unwrap();
}

/// Everything here that reads a cell, on one: the shortest of three times
fn time_of(s: &str, names: &LabNames) -> Duration {
    let ended = ["", "x", "*"].map(|end| format!("{s}{end}"));
    let once = || {
        let start = Instant::now();
        let r = RowIn {
            low: s,
            ..typed(s, s, s)
        };
        let row = read_row(&r, DecimalComma::Unknown, &Order::new(), true, names);
        assert!(row.is_ok() || strip(s).is_empty());
        writes_decimal_commas([r].into_iter(), names);
        quoted_decimal_commas([s].into_iter());
        for s in &ended {
            unit_shaped(s);
            trailing_flag(s);
            is_whole(s);
            is_after_comma(s);
            is_unit_alone(s);
        }
        start.elapsed()
    };
    once().min(once()).min(once())
}

#[test]
fn long_text_is_linear() {
    // a cell four times as long may take eight times as long: a scanner that reads it again from every place takes
    // sixteen. The slack is for a busy machine and the shortest times.
    const SHORT: usize = 8 << 10;
    let names = LabNames::built_in();
    for piece in [
        " ", "1", "1 ", "H ", "a", "* ", "< ", "1,", ".", "%", "/", "m/",
    ] {
        for start in ["", "5 ", "<", "1,"] {
            let of =
                |n: usize| time_of(&format!("{start}{}", piece.repeat(n / piece.len())), &names);
            let (short, long) = (of(SHORT), of(SHORT * 4));
            let most = short * 8 + Duration::from_millis(100);
            assert!(long <= most, "{start:?} {piece:?}: {short:?} then {long:?}");
        }
    }
}
