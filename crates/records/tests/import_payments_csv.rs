//! Payments from a spreadsheet, against what 0.4.2 gives (`python3 tools/pycompat_data.py payments_csv`), and the
//! rules that keep a payment's key, amount and what leaves the file

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Key, Object, Options, Style, Value, write};
use records::Edition;
use records::import::payments::csv::IMPORTER;
use records::import::{
    Answers, Ask, Budget, Choice, Column, Data, Files, Limits, MoneyOut, Open, OpenError, Read,
    Refusal, Stop, Warning,
};
use records::keys::source::{Field, hash_a};
use records::labs::dates::DayMonth;

const TABLE: &str = include_str!("data/payments_csv.tsv");
const HEAD: &str = "Date,Payee,Amount,Account,Memo,Category\n";
const PLAIN: &str = "Date,Payee,Amount\n";

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn text(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files(of: &[(&str, &[u8])]) -> Files {
    let each = of.iter().map(|(rel, bytes)| {
        let file: Arc<dyn Open> = Arc::new(Bytes(bytes.to_vec()));
        ((*rel).to_owned(), file)
    });
    Files::new(each.collect())
}

fn one(text: &str) -> Files {
    files(&[("pay.csv", text.as_bytes())])
}

fn ask() -> Ask {
    let now = DateTime {
        date: Date {
            year: 2026,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(Edition::Server, now)
}

fn parse_with(files: &Files, a: &Ask, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, a, &mut Budget::new(limits))
}

fn parse(files: &Files) -> Option<Read> {
    parse_with(files, &ask(), Limits::default()).ok()
}

fn parsed(text: &str) -> Option<Read> {
    parse(&one(text))
}

fn refused(files: &Files, a: &Ask) -> Option<String> {
    match parse_with(files, a, Limits::default()) {
        Err(Stop::Refused(refusal)) => Some(refusal.said(a.edition)),
        _ => None,
    }
}

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

fn read_value(text: &str) -> Option<Value> {
    read(text)
}

/// The payments of a read
fn payments(read: &Read) -> Vec<&Object> {
    let Data::Value(data) = &read.data else {
        return Vec::new();
    };
    let paid = object(data)
        .and_then(|d| d.get("outOfPocket"))
        .and_then(object);
    match paid.and_then(|p| p.get("payments")) {
        Some(Value::Array(items)) => items.iter().filter_map(object).collect(),
        _ => Vec::new(),
    }
}

fn float(map: &Object, key: &str) -> Option<f64> {
    match map.get(key) {
        Some(Value::Float(x)) => Some(*x),
        _ => None,
    }
}

fn field<'a>(map: &'a Object, key: &str) -> &'a str {
    map.get(key).and_then(text).unwrap_or_default()
}

fn json(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

fn string_of(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs(of: Vec<(&str, Value)>) -> Value {
    Value::Object(of.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}

fn warning(w: &Warning) -> Value {
    let of: Vec<&str> = match w {
        Warning::Plain(text) => vec!["plain", text],
        Warning::Check(text) => vec!["check", text],
        Warning::NotRead { text, file, .. } => vec!["notread", text, file],
        Warning::LeftOut { text, .. } => vec!["left out", text],
    };
    Value::Array(of.into_iter().map(string_of).collect())
}

fn day_month(v: &Value) -> Option<DayMonth> {
    match text(v)? {
        "month first" => Some(DayMonth::MonthFirst),
        "day first" => Some(DayMonth::DayFirst),
        _ => None,
    }
}

fn said_of(d: DayMonth) -> &'static str {
    match d {
        DayMonth::MonthFirst => "month first",
        DayMonth::DayFirst => "day first",
    }
}

fn questions(read: &Read) -> Value {
    let by_file = read.dates.iter().map(|(rel, asked)| {
        let by_separator = asked.iter().map(|q| {
            let n = i64::try_from(q.n).unwrap_or(i64::MAX);
            let question = pairs(vec![
                ("sample", string_of(&q.sample)),
                (
                    "items",
                    Value::Array(q.items.iter().map(|i| string_of(i)).collect()),
                ),
                ("n", Value::Int(Int::Small(n))),
                ("as", string_of(said_of(q.read_as))),
                ("chosen", Value::Bool(q.chosen)),
            ]);
            (Key::from(q.sep.to_string()), question)
        });
        (
            Key::from(rel.clone()),
            Value::Object(by_separator.collect()),
        )
    });
    Value::Object(by_file.collect())
}

fn from_hex(hex: &str) -> Option<Vec<u8>> {
    let pairs = hex.as_bytes().chunks(2);
    pairs
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

/// The question of one row of the table, and the upload
fn asked(args: &[Value]) -> Option<(Ask, Files)> {
    let [mapping, money_out, choose, hints, dates, prefer, uploaded] = args else {
        return None;
    };
    let mut a = ask();
    for (name, column) in object(mapping).into_iter().flatten() {
        let column = match column {
            Value::Int(Int::Small(i)) => Column::At(usize::try_from(*i).ok()?),
            Value::Null => Column::Named(String::new()),
            other => Column::Named(text(other)?.to_owned()),
        };
        a.named.push((name.as_str().to_owned(), column));
    }
    a.money_out = (*money_out != Value::Null).then(|| MoneyOut::new(money_out.clone()));
    a.choose = (*choose != Value::Null).then(|| Choice::new(choose.clone()));
    for hint in list(hints)? {
        a.hints.push(text(hint)?.to_owned());
    }
    for (rel, by_separator) in object(dates).into_iter().flatten() {
        let answers: Answers = object(by_separator)?
            .iter()
            .filter_map(|(sep, v)| Some((sep.as_str().chars().next()?, day_month(v)?)))
            .collect();
        a.dates.insert(rel.as_str().to_owned(), answers);
    }
    a.prefer = day_month(prefer);
    // a file is its text, or {"hex": its bytes}
    let uploaded: Option<Vec<(&str, Vec<u8>)>> = object(uploaded)?
        .iter()
        .map(|(rel, v)| {
            let bytes = match object(v) {
                Some(of) => from_hex(text(of.get("hex")?)?)?,
                None => text(v)?.as_bytes().to_vec(),
            };
            Some((rel.as_str(), bytes))
        })
        .collect();
    let uploaded = uploaded?;
    let each: Vec<(&str, &[u8])> = uploaded.iter().map(|(r, b)| (*r, b.as_slice())).collect();
    Some((a, files(&each)))
}

/// What Rust answers, in the table's shape
fn got(a: &Ask, files: &Files, crashed: bool) -> Option<Value> {
    Some(match parse_with(files, a, Limits::default()) {
        Ok(out) => {
            let Data::Value(data) = &out.data else {
                return None;
            };
            let mut took = out.took.clone();
            took.sort();
            let mut got = vec![
                ("data", Value::Str(json(data))),
                (
                    "warnings",
                    Value::Array(out.warnings.iter().map(warning).collect()),
                ),
                (
                    "took",
                    Value::Array(took.into_iter().map(Value::Str).collect()),
                ),
            ];
            if let Some(signs) = &out.signs {
                got.push(("signs", Value::Str(json(signs.value()))));
            }
            if !out.dates.is_empty() {
                got.push(("dates", Value::Str(json(&questions(&out)))));
            }
            got.push(("choices", Value::Str(json(out.choices.as_ref()?.value()))));
            got.push(("choice", Value::Str(json(out.choice.as_ref()?.value()))));
            pairs(got)
        }
        // where Python fails with no words of its own, a row that is no spreadsheet row is said
        Err(Stop::Refused(Refusal::BrokenRow { .. })) if crashed => string_of("crash"),
        Err(Stop::Refused(refusal)) => {
            pairs(vec![("refused", Value::Str(refusal.said(Edition::Server)))])
        }
        Err(Stop::Unreadable) => return None,
    })
}

/// Whether Rust answers the row as Python did
fn answered(args: &[Value], expected: &Value) -> Option<bool> {
    let (a, files) = asked(args)?;
    let [score, reads, answer] = list(expected)? else {
        return None;
    };
    let mut b = Budget::new(Limits::default());
    let got_score = (IMPORTER.detect)(&files, &a, &mut b).unwrap_or(0.0);
    let mut got_reads = (IMPORTER.reads?)(&files, &a, &mut b).ok()?;
    got_reads.sort();
    let got_reads = Value::Array(got_reads.into_iter().map(Value::Str).collect());
    let got = got(&a, &files, text(answer) == Some("crash"))?;
    let reads_match = text(reads) == Some("crash") || json(&got_reads) == json(reads);
    Some(json(&Value::Float(got_score)) == json(score) && reads_match && json(&got) == json(answer))
}

/// The `csv` rows of the table, as (arguments, what Python gave)
fn rows() -> Vec<(Vec<Value>, Value)> {
    TABLE
        .lines()
        .filter_map(|line| {
            let mut columns = line.split('\t');
            if columns.next() != Some("csv") {
                return None;
            }
            let args = match read(columns.next()?)? {
                Value::Array(args) => args,
                _ => return None,
            };
            Some((args, read(columns.next()?)?))
        })
        .collect()
}

// ------------------------------------------------------------------ against the server

#[test]
fn recorded_payments_csv() {
    let found = rows();
    // the four recorded exports: a first read, and two with rows chosen
    let recorded = found.get(..12).unwrap_or_default();
    assert_eq!(recorded.len(), 12);
    for (at, (args, expected)) in recorded.iter().enumerate() {
        assert_eq!(answered(args, expected), Some(true), "row {at}");
    }
    let kept: Vec<usize> = recorded
        .iter()
        .filter_map(|(args, _)| asked(args))
        .filter_map(|(a, files)| parse_with(&files, &a, Limits::default()).ok())
        .map(|read| payments(&read).len())
        .collect();
    assert_eq!(kept.len(), 12);
    // a first read keeps rows of each export
    assert!(kept.iter().step_by(3).all(|&n| n > 0), "{kept:?}");
}

#[test]
fn uploads_are_read_as_the_server_reads_them() {
    let found = rows();
    assert!(found.len() > 1300, "{} rows", found.len());
    let differ: Vec<usize> = found
        .iter()
        .enumerate()
        .filter(|(_, (args, expected))| answered(args, expected) != Some(true))
        .map(|(at, _)| at)
        .collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first at {:?}",
        differ.len(),
        differ.iter().take(8).collect::<Vec<_>>()
    );
}

// ------------------------------------------------------------------ keys

#[test]
fn keys_are_of_the_masked_text() {
    let row =
        "2026-03-14,Clinic 123456789,-40.00,HSA card 99990921,ref 4111-1111-1111-1111,Medical\n";
    let read = parsed(&format!("{HEAD}{row}{row}"));
    let all = read.as_ref().map(payments).unwrap_or_default();
    let of = |fields: [&str; 5]| hash_a("payments-csv", &fields.map(Field::Text));
    let key = of([
        "2026-03-14",
        "Clinic \u{2026}6789",
        "40.00",
        "HSA card \u{2026}0921",
        "ref \u{2026}1111",
    ]);
    let before = of([
        "2026-03-14",
        "Clinic 123456789",
        "40.00",
        "HSA card 99990921",
        "ref 4111-1111-1111-1111",
    ]);
    let keys: Vec<(&str, &str)> = all
        .iter()
        .map(|p| (field(p, "key"), field(p, "before")))
        .collect();
    let second = (format!("{key}:2"), format!("{before}:2"));
    assert_eq!(
        keys,
        [
            (key.as_str(), before.as_str()),
            (second.0.as_str(), second.1.as_str())
        ]
    );
    let first = all.first().copied();
    assert_eq!(
        first.map(|p| field(p, "payee")),
        Some("Clinic \u{2026}6789")
    );
    assert_eq!(
        first.map(|p| field(p, "account")),
        Some("HSA card \u{2026}0921")
    );
    // a row that masking leaves as it was has one key
    let read = parsed(&format!("{PLAIN}2026-03-14,Clinic,-40\n"));
    let all = read.as_ref().map(payments).unwrap_or_default();
    assert_eq!(all.len(), 1);
    assert!(all.iter().all(|p| !p.contains_key("before")));
}

// ------------------------------------------------------------------ choosing

#[test]
fn nothing_unchosen_leaves_the_parse() {
    let mut text = "Date,Payee,Amount,Account,Memo,Category,IBAN,Status\n".to_owned();
    text.push_str("2026-01-02,Lakeside Clinic,-40,Checking,Copay,Medical,,\n");
    let secret = [
        "Maple Rentals",
        "unwanted note",
        "DE89370400440532013000",
        "Savings of Sam",
        // the unchosen rows' own dates, amounts and lines
        "2031-07-19",
        "73911",
        "73912",
        "undated-73913",
        "73914",
        "73915",
        "pay.csv line 3",
        "pay.csv line 4",
        "pay.csv line 5",
        "pay.csv line 6",
    ];
    // each unchosen row would be left out for another reason, or be offered
    for (date, amount, status) in [
        ("2031-07-19", "-73911", ""),
        ("undated-73913", "-73912", ""),
        ("2031-07-19", "73914x", ""),
        ("2031-07-19", "-73915", "declined"),
    ] {
        text.push_str(&format!(
            "{date},Maple Rentals,{amount},Savings of Sam,unwanted note,Rent,DE89370400440532013000,{status}\n"
        ));
    }
    let mut a = ask();
    a.choose = read_value(r#"{"all":false,"categories":["Medical"],"words":[]}"#).map(Choice::new);
    let out = parse_with(&one(&text), &a, Limits::default()).ok();
    let out = out.as_ref();
    let data = out.and_then(|r| match &r.data {
        Data::Value(v) => Some(json(v)),
        _ => None,
    });
    let mut all = data.unwrap_or_default();
    all.push_str(&format!("{out:?}"));
    assert!(all.contains("Lakeside Clinic"));
    for r in out.into_iter() {
        for w in &r.warnings {
            all.push_str(&json(&warning(w)));
        }
        all.extend(r.choice.as_ref().map(|c| json(c.value())));
        all.extend(r.signs.as_ref().map(|s| json(s.value())));
        // what is offered to choose from names categories and care words only
        let offered = r
            .choices
            .as_ref()
            .map(|c| json(c.value()))
            .unwrap_or_default();
        all.push_str(&offered.replace("\"to\":\"2031-07-19\"", ""));
    }
    for hidden in secret {
        assert!(!all.contains(hidden), "{hidden}");
    }
}

// ------------------------------------------------------------------ signs

#[test]
fn money_out_either_sign() {
    let amounts = |read: Option<&Read>| -> Vec<f64> {
        let all = read.map(payments).unwrap_or_default();
        all.iter().filter_map(|p| float(p, "amount")).collect()
    };
    for (written, expected) in [
        (["-40", "-10", "5"], [40.0, 10.0, -5.0]),
        (["40", "10", "-5"], [40.0, 10.0, -5.0]),
    ] {
        let rows: Vec<String> = written
            .iter()
            .enumerate()
            .map(|(at, x)| format!("2026-01-0{},Payee {at},{x}\n", at + 1))
            .collect();
        let text = format!("{PLAIN}{}", rows.concat());
        assert_eq!(amounts(parsed(&text).as_ref()), expected);
        // and the other way round where that is chosen
        let mut a = ask();
        let other = if written[0].starts_with('-') {
            "positive"
        } else {
            "negative"
        };
        a.money_out = Some(MoneyOut::new(string_of(other)));
        let turned = parse_with(&one(&text), &a, Limits::default()).ok();
        let turned: Vec<f64> = amounts(turned.as_ref());
        assert_eq!(turned, expected.map(|x| -x));
    }
}

// ------------------------------------------------------------------ limits and files

#[test]
fn fifty_thousand_rows_and_one_more() {
    // a spreadsheet holds to no number of rows of its own
    for n in [50_000, 50_001] {
        let text = format!("{PLAIN}{}", "2026-01-02,Clinic,-1\n".repeat(n));
        let read = parsed(&text);
        assert_eq!(read.as_ref().map(|r| payments(r).len()), Some(n));
    }
}

#[test]
fn rows_past_the_limit_on_rows_are_refused() {
    let limits = Limits {
        rows: 2,
        ..Limits::default()
    };
    let two = format!("{PLAIN}{}", "2026-01-02,Clinic,-1\n".repeat(2));
    assert!(parse_with(&one(&two), &ask(), limits).is_ok());
    // a blank line is no row
    let blank = format!("{two},,\n , ,\n");
    assert!(parse_with(&one(&blank), &ask(), limits).is_ok());
    let three = format!("{two}2026-01-02,Clinic,-1\n");
    let over = parse_with(&one(&three), &ask(), limits);
    assert!(matches!(over, Err(Stop::Refused(Refusal::OverLimit))));
}

struct Broken(bool);

impl Open for Broken {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        if self.0 {
            Ok(1)
        } else {
            Err(OpenError::Unreadable)
        }
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_cannot_be_read_stops_the_parse() {
    for sized in [false, true] {
        let file: Arc<dyn Open> = Arc::new(Broken(sized));
        let files = Files::new(vec![("pay.csv".to_owned(), file)]);
        for edition in [Edition::Server, Edition::Phone] {
            let mut a = ask();
            a.edition = edition;
            let parsed = parse_with(&files, &a, Limits::default());
            assert!(matches!(parsed, Err(Stop::Unreadable)));
            // the server passes over it when it only looks
            let mut b = Budget::new(Limits::default());
            let score = (IMPORTER.detect)(&files, &a, &mut b);
            let reads = IMPORTER.reads.map(|reads| reads(&files, &a, &mut b));
            if edition == Edition::Server {
                assert_eq!(score, Ok(0.0));
                assert_eq!(reads, Some(Ok(Vec::new())));
            } else {
                assert_eq!(score, Err(Stop::Unreadable));
                assert_eq!(reads, Some(Err(Stop::Unreadable)));
            }
        }
    }
}

#[test]
fn a_file_too_large_is_named() {
    let limits = Limits {
        file_bytes: 20,
        ..Limits::default()
    };
    let text = format!("{PLAIN}2026-01-02,Clinic,-1\n");
    let Err(Stop::Refused(refusal)) = parse_with(&one(&text), &ask(), limits) else {
        panic!("read");
    };
    assert_eq!(refusal.name(), "TooLarge");
}

#[test]
fn every_file_has_its_own_count_of_cells() {
    let text = format!("{PLAIN}{}", "2026-01-02,Clinic,-1\n".repeat(50));
    let both = files(&[("a.csv", text.as_bytes()), ("b.csv", text.as_bytes())]);
    // the fewest cells one file is read with
    let reads = |files: &Files, cells: u64| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let a = ask();
        let mut b = Budget::new(limits);
        (IMPORTER.parse)(files, &a, &mut b).is_ok()
    };
    let least = |files: &Files| (0..100_000).find(|&n| reads(files, n));
    let one = least(&one(&text));
    assert!(one.is_some());
    assert_eq!(least(&both), one);
    let looks = |files: &Files, cells: u64, detect: bool| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let a = ask();
        let mut b = Budget::new(limits);
        if detect {
            (IMPORTER.detect)(files, &a, &mut b).is_ok()
        } else {
            IMPORTER.reads.is_some_and(|r| r(files, &a, &mut b).is_ok())
        }
    };
    for detect in [true, false] {
        assert!(looks(&both, 3, detect));
        assert!(!looks(&both, 2, detect));
    }
}

#[test]
fn a_chosen_word_looked_for_in_a_row_is_counted() {
    let text = format!("{PLAIN}{}", "2026-01-02,Clinic,-1\n".repeat(50));
    let least = |words: usize| {
        let mut a = ask();
        let words: Vec<String> = (0..words).map(|n| format!("\"w{n}\"")).collect();
        let choice = format!("{{\"all\":false,\"words\":[{}]}}", words.join(","));
        a.choose = read_value(&choice).map(Choice::new);
        (0..10_000).find(|&cells| {
            let limits = Limits {
                cells,
                ..Limits::default()
            };
            parse_with(&one(&text), &a, limits).is_ok()
        })
    };
    let (none, many) = (least(0), least(60));
    assert_eq!(many, none.map(|n| n + 50 * 60));
}

#[test]
fn the_payments_answered_are_counted() {
    let text = format!("{PLAIN}{}", "2026-01-02,Clinic,-1\n".repeat(100));
    let limits = Limits {
        answer_bytes: 10_000,
        ..Limits::default()
    };
    let over = parse_with(&one(&text), &ask(), limits);
    assert!(matches!(over, Err(Stop::Refused(Refusal::OverLimit))));
    // rows of $0 are no payments
    let zeroes = format!("{PLAIN}{}", "2026-01-02,Clinic,0\n".repeat(100));
    assert!(parse_with(&one(&zeroes), &ask(), limits).is_ok());
}

#[test]
fn on_a_phone_the_columns_found_are_quoted() {
    let mut a = ask();
    a.edition = Edition::Phone;
    assert_eq!(
        refused(&one("Date,Pa\"id\n1,2\n"), &a),
        Some(
            "pay.csv has no column for who was paid and the amount. Name the columns Date, Paid to and Amount (Paid \
             with and Memo if it has them), or choose the columns by hand. Columns found: \u{201c}Date\u{201d}, \
             \u{201c}Paid\u{201d}."
                .to_owned()
        )
    );
}

#[test]
fn a_read_s_debug_has_no_text_of_the_file() {
    let read = parsed(&format!(
        "{HEAD}2026-01-02,Lakeside,-1,Checking,Copay,Medical\n"
    ));
    let said = format!("{read:?}");
    assert!(!said.contains("Lakeside"), "{said}");
    let mut a = ask();
    a.choose = read_value(r#"{"words":["Lakeside"]}"#).map(Choice::new);
    assert!(!format!("{:?}", a.choose).contains("Lakeside"));
}

#[test]
fn any_bytes_are_answered() {
    let good = b"Date,Payee,Amount,Inflow,Transaction Type,Memo,HSA\n2026-01-02,\"A\",-1.250,,debit,Refund,HSA\n";
    let mut uploads: Vec<Vec<u8>> = Vec::new();
    for at in 0..good.len() {
        uploads.push(good[..at].to_vec());
        for other in [b'"', b'\n', 0, 0xff, b',', b';'] {
            let mut changed = good.to_vec();
            changed[at] = other;
            uploads.push(changed);
        }
    }
    for bytes in uploads {
        let answered = std::panic::catch_unwind(|| {
            let files = files(&[("pay.csv", &bytes)]);
            parse(&files).is_some()
        });
        assert!(answered.is_ok());
    }
}
