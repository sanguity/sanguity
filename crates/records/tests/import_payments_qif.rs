//! Payments from QIF files, against what 0.4.2 gives (`python3 tools/pycompat_data.py payments_qif`), and the rules
//! that keep a payment's date, amount and key, and what leaves the file

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Object, Options, Style, Value, write};
use records::Edition;
use records::import::payments::qif::IMPORTER;
use records::import::{
    Ask, Budget, Choice, Data, Files, Limits, Open, OpenError, Read, Refusal, Stop, Warning,
};
use records::keys::source::{Field, hash_a};

const TABLE: &str = include_str!("data/payments_qif.tsv");
const BANK: &str = "!Type:Bank\n";
const LAKESIDE: &str = r#"{"words":["lakeside"]}"#;

fn read_value(text: &str) -> Option<Value> {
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

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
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
    files(&[("pay.qif", text.as_bytes())])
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

fn choosing(choice: &str) -> Ask {
    let mut a = ask();
    a.choose = read_value(choice).map(Choice::new);
    a
}

fn parse_with(files: &Files, a: &Ask, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, a, &mut Budget::new(limits))
}

fn chosen(text: &str, choice: &str) -> Option<Read> {
    answer_to(text, &choosing(choice))
}

fn upload_answer(files: &Files, a: &Ask) -> Option<Read> {
    parse_with(files, a, Limits::default()).ok()
}

fn answer_to(text: &str, a: &Ask) -> Option<Read> {
    upload_answer(&one(text), a)
}

fn refused(files: &Files) -> Option<String> {
    match parse_with(files, &ask(), Limits::default()) {
        Err(Stop::Refused(refusal)) => Some(refusal.said(Edition::Server)),
        _ => None,
    }
}

/// A record of a bank section
fn record(date: &str, amount: &str, payee: &str, more: &str) -> String {
    format!("D{date}\nT{amount}\nP{payee}\n{more}^\n")
}

/// The payments of a read
fn payments(read: Option<&Read>) -> Vec<&Object> {
    let Some(Data::Value(data)) = read.map(|r| &r.data) else {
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

fn field<'a>(map: &'a Object, key: &str) -> &'a str {
    map.get(key).and_then(text).unwrap_or_default()
}

fn amounts(read: Option<&Read>) -> Vec<f64> {
    payments(read)
        .iter()
        .filter_map(|p| match p.get("amount") {
            Some(Value::Float(x)) => Some(*x),
            _ => None,
        })
        .collect()
}

fn days(read: Option<&Read>) -> Vec<&str> {
    payments(read).iter().map(|p| field(p, "d")).collect()
}

fn words_of(w: &Warning) -> &str {
    match w {
        Warning::Plain(text)
        | Warning::Check(text)
        | Warning::NotRead { text, .. }
        | Warning::LeftOut { text, .. } => text,
    }
}

fn said(read: Option<&Read>) -> Vec<&str> {
    read.map_or_else(Vec::new, |r| r.warnings.iter().map(words_of).collect())
}

fn offered(read: Option<&Read>) -> String {
    let choices = read.and_then(|r| r.choices.as_ref());
    choices.map(|c| json(c.value())).unwrap_or_default()
}

fn applied(read: Option<&Read>) -> String {
    let choice = read.and_then(|r| r.choice.as_ref());
    choice.map(|c| json(c.value())).unwrap_or_default()
}

// ------------------------------------------------------------------ against the server

fn warning(w: &Warning) -> Value {
    let of: Vec<&str> = match w {
        Warning::Plain(text) => vec!["plain", text],
        Warning::Check(text) => vec!["check", text],
        Warning::NotRead { text, file, .. } => vec!["notread", text, file],
        Warning::LeftOut { text, .. } => vec!["left out", text],
    };
    Value::Array(of.into_iter().map(string_of).collect())
}

fn from_hex(hex: &str) -> Option<Vec<u8>> {
    let pairs = hex.as_bytes().chunks(2);
    pairs
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

/// The question of one row of the table, and the upload
fn asked(args: &[Value]) -> Option<(Ask, Files)> {
    let [choose, hints, uploaded] = args else {
        return None;
    };
    let mut a = ask();
    a.choose = (*choose != Value::Null).then(|| Choice::new(choose.clone()));
    for hint in list(hints)? {
        a.hints.push(text(hint)?.to_owned());
    }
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
fn got(a: &Ask, files: &Files) -> Option<Value> {
    let pairs = |of: Vec<(&str, Value)>| {
        Value::Object(of.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
    };
    Some(match parse_with(files, a, Limits::default()) {
        Ok(out) => {
            let Data::Value(data) = &out.data else {
                return None;
            };
            let mut got = vec![
                ("data", Value::Str(json(data))),
                (
                    "warnings",
                    Value::Array(out.warnings.iter().map(warning).collect()),
                ),
                (
                    "took",
                    Value::Array(out.took.iter().map(|r| string_of(r)).collect()),
                ),
                ("choices", Value::Str(json(out.choices.as_ref()?.value()))),
            ];
            if let Some(choice) = &out.choice {
                got.push(("choice", Value::Str(json(choice.value()))));
            }
            pairs(got)
        }
        Err(Stop::Refused(refusal)) => {
            pairs(vec![("refused", Value::Str(refusal.said(Edition::Server)))])
        }
        Err(Stop::Unreadable) => return None,
    })
}

/// Whether Rust answers the row as Python did
fn answered(args: &[Value], expected: &Value) -> Option<bool> {
    let (a, files) = asked(args)?;
    let [score, answer] = list(expected)? else {
        return None;
    };
    let got_score = (IMPORTER.detect)(&files, &a, &mut Budget::new(Limits::default())).ok()?;
    let got = got(&a, &files)?;
    Some(json(&Value::Float(got_score)) == json(score) && json(&got) == json(answer))
}

/// The rows of the table, as (arguments, what Python gave)
fn rows() -> Vec<(Vec<Value>, Value)> {
    TABLE
        .lines()
        .filter_map(|line| {
            let mut columns = line.split('\t');
            if columns.next() != Some("qif") {
                return None;
            }
            let args = match read_value(columns.next()?)? {
                Value::Array(args) => args,
                _ => return None,
            };
            Some((args, read_value(columns.next()?)?))
        })
        .collect()
}

#[test]
fn recorded_qif() {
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
        .map(|read| payments(Some(&read)).len())
        .collect();
    assert_eq!(kept.len(), 12);
    // each export has a choice that keeps rows of it
    assert!(
        kept.chunks(3).all(|of| of.iter().any(|&n| n > 0)),
        "{kept:?}"
    );
}

#[test]
fn uploads_are_read_as_the_server_reads_them() {
    let found = rows();
    assert!(found.len() > 1700, "{} rows", found.len());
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

// ------------------------------------------------------------------ dates

#[test]
fn dates() {
    let two = |first: &str, second: &str| {
        format!(
            "{BANK}{}{}",
            record(first, "-1", "Lakeside A", ""),
            record(second, "-2", "Lakeside B", "")
        )
    };
    let read = chosen(&two("3/ 2'26", "3/13'26"), LAKESIDE);
    assert_eq!(days(read.as_ref()), ["2026-03-02", "2026-03-13"]);
    assert!(!offered(read.as_ref()).contains("\"dates\""));

    // neither number over 12 anywhere in the file: asked, and never guessed
    let unsure = two("2/3/2026", "4/5/2026");
    let read = answer_to(&unsure, &ask());
    let asked = offered(read.as_ref());
    assert!(asked.contains("Dates such as 2/3/2026 mean"), "{asked}");
    assert!(asked.contains("3 February 2026, month first"), "{asked}");
    assert!(asked.contains("2 March 2026, day first"), "{asked}");
    assert!(asked.contains("\"from\":null,\"to\":null"), "{asked}");
    assert!(payments(read.as_ref()).is_empty());
    let read = chosen(&unsure, LAKESIDE);
    assert!(payments(read.as_ref()).is_empty());
    assert_eq!(
        said(read.as_ref()),
        [
            "Dates such as 2/3/2026 could be month first or day first, and nothing in their file settles it. \
             Choose which under Change to read those rows.",
            "Skipped 2 rows with a date that could be month first or day first: pay.qif transaction 1, pay.qif \
             transaction 2."
        ]
    );
    let read = chosen(&unsure, r#"{"words":["lakeside"],"dates":["month first"]}"#);
    assert_eq!(days(read.as_ref()), ["2026-02-03", "2026-04-05"]);
    let read = chosen(&unsure, r#"{"words":["lakeside"],"dates":["day first"]}"#);
    assert_eq!(days(read.as_ref()), ["2026-03-02", "2026-05-04"]);
    let read = chosen(
        &unsure,
        r#"{"words":["lakeside"],"dates":["day first","month first"]}"#,
    );
    assert!(payments(read.as_ref()).is_empty());

    // a number over 12 settles the file, over any answer
    let read = chosen(
        &two("2/3/2026", "13/5/2026"),
        r#"{"words":["lakeside"],"dates":["month first"]}"#,
    );
    assert_eq!(days(read.as_ref()), ["2026-03-02", "2026-05-13"]);

    // years: two digits after a slash pivot at 70; written below 1000 is no date
    let read = chosen(&two("1/13/69", "1/13/70"), LAKESIDE);
    assert_eq!(days(read.as_ref()), ["1970-01-13", "2069-01-13"]);
    let read = chosen(&two("1/13'99", "4/13/0026"), LAKESIDE);
    assert_eq!(days(read.as_ref()), ["2099-01-13"]);
    assert_eq!(
        said(read.as_ref()),
        ["Skipped 1 row with a date that couldn't be read: pay.qif transaction 2."]
    );

    // a day that isn't on the calendar is left out and named
    let read = chosen(&two("2/30/2026", "2/13/2026"), LAKESIDE);
    assert_eq!(days(read.as_ref()), ["2026-02-13"]);
    let warned = said(read.as_ref());
    assert!(
        warned.iter().any(|w| w.contains("(like 2026-02-30)")),
        "{warned:?}"
    );
    let noted = read.map(|r| r.notes.impossible);
    assert_eq!(noted, Some(vec!["2026-02-30".to_owned()]));
}

// ------------------------------------------------------------------ splits, amounts, transfers

#[test]
fn splits() {
    for (parts, kept) in [(250, true), (251, false)] {
        let parts = "SMedical\n$-1.00\n".repeat(parts);
        let text = format!("{BANK}{}", record("3/14/2026", "-1", "Lab", &parts));
        let read = chosen(&text, r#"{"categories":["Medical"]}"#);
        assert_eq!(amounts(read.as_ref()) == [250.0], kept);
        assert_eq!(payments(read.as_ref()).is_empty(), !kept);
        let warned = said(read.as_ref());
        let past = "Skipped 1 row with more than 250 split lines: pay.qif transaction 1.";
        assert_eq!(warned.contains(&past), !kept, "{warned:?}");
    }
}

#[test]
fn a_split_counts_only_its_parts_under_a_chosen_category() {
    let parts =
        "SMedical:Doctor\nEvisit\n$-30.00\nSFood\nElunch\n$-5.00\nSMedical:Pharmacy\n$-10.00\n";
    let text = format!("{BANK}{}", record("3/14/2026", "-45", "Lab", parts));
    let read = chosen(&text, r#"{"categories":["Medical"]}"#);
    assert_eq!(amounts(read.as_ref()), [40.0]);
    let all = payments(read.as_ref());
    assert_eq!(all.first().map(|p| field(p, "memo")), Some("visit"));
}

#[test]
fn money_out_is_paid_and_money_in_a_refund() {
    let text = format!(
        "{BANK}{}{}",
        record("3/13/2026", "-40.00", "Lakeside", "LMedical\n"),
        record("3/14/2026", "15.00", "Lakeside", "LMedical\n")
    );
    let read = chosen(&text, r#"{"categories":["Medical"]}"#);
    assert_eq!(amounts(read.as_ref()), [40.0, -15.0]);
    // in an account ticked as all care, money in is never kept
    let text = text.replace("LMedical\n", "");
    let read = chosen(&text, r#"{"whole":["pay.qif"],"words":["lakeside"]}"#);
    assert_eq!(amounts(read.as_ref()), [40.0]);
    let read = chosen(&text, LAKESIDE);
    assert_eq!(amounts(read.as_ref()), [40.0, -15.0]);
}

#[test]
fn decimal_comma_is_settled_by_the_file() {
    let of = |first: &str, second: &str| {
        let text = format!(
            "{BANK}{}{}",
            record("3/13/2026", first, "Lakeside A", ""),
            record("3/14/2026", second, "Lakeside B", "")
        );
        let read = chosen(&text, LAKESIDE);
        amounts(read.as_ref())
    };
    assert_eq!(of("-1.250", "-3,5"), [1250.0, 3.5]);
    assert_eq!(of("-1,250", "-3.5"), [1250.0, 3.5]);
    // one value with a point and one or two digits: points, and the comma one doesn't read
    assert_eq!(of("-3,50", "-1.50"), [1.5]);
    // nothing settles it: points
    assert_eq!(of("-1,250", "-1.250"), [1250.0, 1.25]);
    // half a cent goes away from zero, exactly
    assert_eq!(of("-2.675", "2.665"), [2.68, -2.67]);
}

#[test]
fn transfers_are_left_out_and_counted() {
    let text = format!(
        "{BANK}{}{}{}{}",
        record("3/11/2026", "-1", "Lakeside", "L[Savings]\n"),
        record("x", "nothing", "Lakeside", "L[Card]/Class\n"),
        record(
            "3/13/2026",
            "-3",
            "Lakeside",
            "S[Savings]\n$-1\nS[Card]\n$-2\n"
        ),
        record("3/14/2026", "-4", "Lakeside", "")
    );
    let read = chosen(&text, LAKESIDE);
    assert_eq!(amounts(read.as_ref()), [4.0]);
    assert!(said(read.as_ref()).is_empty());
    let done = applied(read.as_ref());
    assert!(
        done.ends_with(r#""read":4,"kept":1,"left_out":[{"n":3,"what":"transfers"}]}"#),
        "{done}"
    );
}

#[test]
fn windows_1252_text() {
    let mut raw = format!("{BANK}D3/14/2026\nT-1\nPRen").into_bytes();
    raw.extend_from_slice(b"\xe9e \x80 \x81\nLM\xe9dical\n^\n");
    let a = choosing("{\"categories\":[\"M\u{e9}dical\"]}");
    let read = upload_answer(&files(&[("pay.qif", &raw)]), &a);
    let all = payments(read.as_ref());
    assert_eq!(
        all.first().map(|p| field(p, "payee")),
        Some("Ren\u{e9}e \u{20ac} \u{fffd}")
    );
}

// ------------------------------------------------------------------ what is kept of a file

#[test]
fn numbers_are_masked_and_keys_are_of_the_masked_text() {
    let account = "!Account\nNGiro 000123454471\nTBank\n^\n";
    let row = record(
        "3/14/2026",
        "-40",
        "Clinic 123456789",
        "Mref 4111 - 1111 - 1111 - 1111\n",
    );
    let text = format!("{account}{BANK}{row}{row}");
    let read = chosen(&text, r#"{"words":["clinic"]}"#);
    let key = hash_a(
        "payments-qif",
        &[
            "2026-03-14",
            "Clinic \u{2026}6789",
            "40.00",
            "Giro \u{2026}4471",
            "ref \u{2026}1111",
        ]
        .map(Field::Text),
    );
    let all = payments(read.as_ref());
    let keys: Vec<&str> = all.iter().map(|p| field(p, "key")).collect();
    assert_eq!(keys, [key.clone(), format!("{key}:2")]);
    let first = all.first().map(|p| json(&Value::Object((*p).clone())));
    let whole = format!("{first:?}{}", offered(read.as_ref()));
    for number in ["123456789", "000123454471", "4111 - 1111"] {
        assert!(!whole.contains(number), "{whole}");
    }
    // a check's number stands in for a memo
    let text = format!("{BANK}{}", record("3/14/2026", "-1", "Lakeside", "N1042\n"));
    let read = chosen(&text, LAKESIDE);
    let all = payments(read.as_ref());
    assert_eq!(all.first().map(|p| field(p, "memo")), Some("Check 1042"));
}

#[test]
fn a_row_of_two_files_is_paid_once() {
    let text = format!("{BANK}{}", record("3/14/2026", "-1", "Lakeside", ""));
    let both = files(&[("a.qif", text.as_bytes()), ("b.qif", text.as_bytes())]);
    let read = upload_answer(&both, &choosing(LAKESIDE));
    assert_eq!(amounts(read.as_ref()), [1.0]);
    let done = applied(read.as_ref());
    assert!(done.contains("listed twice in the upload"), "{done}");
}

#[test]
fn nothing_unchosen_leaves_the_parse() {
    let text = format!(
        "!Account\nNSavings of Sam\nDaccount note\n^\n{BANK}{}{}{}",
        record("3/14/2026", "-40", "Lakeside Clinic", "LMedical\n"),
        record(
            "7/19/2031",
            "-73911",
            "Maple Rentals",
            "Munwanted note\nA12 Hidden Road\nLRent\n"
        ),
        record(
            "3/15/2026",
            "-50",
            "Lakeside Two",
            "SMedical\nEkept part\n$-2\nSRent:Garage\nEhidden part\n$-48\n"
        )
    );
    let first = answer_to(&text, &ask());
    let read = chosen(&text, r#"{"categories":["Medical"]}"#);
    let paid = payments(read.as_ref());
    assert_eq!(amounts(read.as_ref()), [40.0, 2.0]);
    let mut all: String = paid
        .iter()
        .map(|p| json(&Value::Object((*p).clone())))
        .collect();
    all.push_str(&format!("{read:?}{}", said(read.as_ref()).concat()));
    all.push_str(&applied(read.as_ref()));
    assert!(payments(first.as_ref()).is_empty());
    for hidden in [
        "Maple Rentals",
        "unwanted note",
        "Hidden Road",
        "account note",
        "73911",
        "2031-07-19",
        "hidden part",
        "Garage",
        "-48",
    ] {
        assert!(!all.contains(hidden), "{hidden}: {all}");
    }
    // what is offered names categories and their levels only
    let offer = offered(first.as_ref());
    for hidden in ["Maple", "note", "Sam", "73911", "hidden"] {
        assert!(!offer.contains(hidden), "{hidden}: {offer}");
    }
    let said = format!("{read:?}{first:?}");
    assert!(!said.contains("Lakeside"), "{said}");
}

// ------------------------------------------------------------------ limits and files

#[test]
fn fifty_thousand_records_and_one_more() {
    let half = format!("{BANK}{}", "D3/14/2026\n^\n".repeat(25_000));
    let more = format!("{half}D3/14/2026\n^\n");
    let both = files(&[("a.qif", half.as_bytes()), ("b.qif", half.as_bytes())]);
    assert!(parse_with(&both, &ask(), Limits::default()).is_ok());
    let both = files(&[("a.qif", half.as_bytes()), ("b.qif", more.as_bytes())]);
    assert_eq!(
        refused(&both).as_deref(),
        Some(
            "b.qif has more than 50,000 transactions. Export or download a shorter span of dates and upload that."
        )
    );
}

#[test]
fn split_lines_past_the_number_are_refused() {
    let of = |n: usize| format!("{BANK}D3/14/2026\n{}^\n", "S\n".repeat(n));
    assert!(parse_with(&one(&of(250_000)), &ask(), Limits::default()).is_ok());
    assert_eq!(
        refused(&one(&of(250_001))).as_deref(),
        Some(
            "pay.qif holds more than 250,000 split lines, far more than a QIF file of payments does, so it was not \
             read."
        )
    );
    // counted across the upload's files
    let half = of(125_000);
    let more = of(125_001);
    let both = files(&[("a.qif", half.as_bytes()), ("b.qif", more.as_bytes())]);
    assert!(refused(&both).is_some_and(|w| w.starts_with("b.qif holds more than")));
}

#[test]
fn categories_are_counted_by_level_across_the_upload() {
    let of = |name: &str, n: usize| {
        let each: String = (0..n).map(|i| format!("L{name}:{i}\n^\n")).collect();
        format!("{BANK}{each}")
    };
    // 2,499 and the level above them, twice: 5,000
    let (a, b) = (of("A", 2499), of("B", 2499));
    let both = files(&[("a.qif", a.as_bytes()), ("b.qif", b.as_bytes())]);
    assert!(parse_with(&both, &ask(), Limits::default()).is_ok());
    let b = of("B", 2500);
    let both = files(&[("a.qif", a.as_bytes()), ("b.qif", b.as_bytes())]);
    assert!(refused(&both).is_some_and(|w| w.contains("more than 5,000 categories")));
}

#[test]
fn a_qif_file_too_large_is_named_and_another_is_only_left_out() {
    let limits = Limits {
        file_bytes: 60,
        ..Limits::default()
    };
    let small = format!("{BANK}{}", record("3/14/2026", "-1", "Lab", ""));
    let big = format!("{small}{}", "x\n".repeat(40));
    let other = "y".repeat(100);
    let both = files(&[("a.csv", other.as_bytes()), ("b.qif", small.as_bytes())]);
    assert!(parse_with(&both, &ask(), limits).is_ok());
    let Err(Stop::Refused(refusal)) = parse_with(&one(&big), &ask(), limits) else {
        panic!("read");
    };
    assert_eq!(
        (refusal.name(), refusal.said(Edition::Server)),
        (
            "TooBig",
            "pay.qif is larger than 50 MB, too large for a QIF file of payments, so it was not read.".to_owned()
        )
    );
}

struct Broken;

impl Open for Broken {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(1)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_cannot_be_read_stops_the_parse() {
    let file: Arc<dyn Open> = Arc::new(Broken);
    let files = Files::new(vec![("pay.qif".to_owned(), file)]);
    for edition in [Edition::Server, Edition::Phone] {
        let mut a = ask();
        a.edition = edition;
        let parsed = parse_with(&files, &a, Limits::default());
        assert!(matches!(parsed, Err(Stop::Unreadable)));
        // the server passes over it when it only looks
        let score = (IMPORTER.detect)(&files, &a, &mut Budget::new(Limits::default()));
        if edition == Edition::Server {
            assert_eq!(score, Ok(0.0));
        } else {
            assert_eq!(score, Err(Stop::Unreadable));
        }
    }
}

/// The fewest of something `reads` is content with
fn least(reads: impl Fn(u64) -> bool) -> u64 {
    let (mut low, mut high) = (0, 100_000_000);
    while low < high {
        let mid = u64::midpoint(low, high);
        if reads(mid) {
            high = mid;
        } else {
            low = mid + 1;
        }
    }
    low
}

fn cells(text: &str, a: &Ask) -> u64 {
    least(|cells| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        parse_with(&one(text), a, limits).is_ok()
    })
}

#[test]
fn work_is_counted() {
    let rows = |n: usize, account: &str| {
        let each = record("3/14/2026", "-1", "Lab", "").repeat(n);
        format!("!Account\nN{account}\n^\n{BANK}{each}")
    };
    // a chosen word is looked for in every row
    let text = rows(50, "a");
    let words = |n: usize| {
        let words: Vec<String> = (0..n).map(|n| format!("\"w{n}\"")).collect();
        cells(
            &text,
            &choosing(&format!("{{\"words\":[{}]}}", words.join(","))),
        )
    };
    assert_eq!(words(2000), words(1000) + 50 * 1000);
    // an account's name is cleaned once, however many rows are under it
    let long = "n".repeat(4000);
    let (with, without) = (
        cells(&rows(100, &long), &ask()),
        cells(&rows(100, "a"), &ask()),
    );
    assert!(with < without + 1000, "{with} {without}");
    // a second file's cells are counted on their own
    let text = rows(100, "a");
    let both = files(&[("a.qif", text.as_bytes()), ("b.qif", text.as_bytes())]);
    let alone = cells(&text, &ask());
    let limits = Limits {
        cells: alone,
        ..Limits::default()
    };
    assert!(parse_with(&both, &ask(), limits).is_ok());
    // in every pass over the rows
    let category = format!("PLab\nLMedical:{}\n", "c".repeat(100));
    let text = rows(100, "a").replace("PLab\n", &category);
    // no row of the second is one of the first
    let other = text.replace("T-1", "T-2");
    let both = files(&[("a.qif", text.as_bytes()), ("b.qif", other.as_bytes())]);
    for a in [ask(), choosing(r#"{"categories":["Medical"]}"#)] {
        let limits = Limits {
            cells: cells(&text, &a),
            ..Limits::default()
        };
        assert!(parse_with(&both, &a, limits).is_ok());
    }
}

#[test]
fn a_file_left_out_is_said_without_what_it_lacks() {
    let text = format!("{BANK}{}", record("3/14/2026", "-1", "Lakeside", ""));
    let both = files(&[("a.csv", b"Date"), ("b.qif", text.as_bytes())]);
    let read = upload_answer(&both, &ask());
    let warning = read.and_then(|r| r.warnings.into_iter().next());
    let expected = Warning::NotRead {
        text: "Not read: a.csv isn't a QIF file.".to_owned(),
        file: "a.csv".to_owned(),
        why: false,
    };
    assert!(warning == Some(expected));
}

#[test]
fn rows_and_answers_past_their_limits_are_refused() {
    let row = record("3/14/2026", "-1", "Lakeside", "");
    let limits = Limits {
        rows: 2,
        ..Limits::default()
    };
    let two = format!("{BANK}{row}{row}");
    assert!(parse_with(&one(&two), &ask(), limits).is_ok());
    let over = parse_with(&one(&format!("{two}{row}")), &ask(), limits);
    assert!(matches!(over, Err(Stop::Refused(Refusal::OverLimit))));

    let many = format!("{BANK}{}", row.repeat(100));
    let limits = Limits {
        answer_bytes: 10_000,
        ..Limits::default()
    };
    assert!(parse_with(&one(&many), &ask(), limits).is_ok());
    let over = parse_with(&one(&many), &choosing(LAKESIDE), limits);
    assert!(matches!(over, Err(Stop::Refused(Refusal::OverLimit))));
}

#[test]
fn any_bytes_are_answered() {
    let pieces: [&[u8]; 24] = [
        b"!Type:Bank\n",
        b"!Account\n",
        b"^\n",
        b"D",
        b"T",
        b"P",
        b"L",
        b"S",
        b"E",
        b"$",
        b"N",
        b"\n",
        b"'",
        b"/",
        b"[",
        b"]",
        b":",
        b"-",
        b".",
        b",",
        b"12",
        b"\xff\xfe",
        b"\x00",
        "\u{2019}".as_bytes(),
    ];
    let mut state = 1_u64;
    for _ in 0..3000 {
        let mut raw = b"!Type:Bank\n".to_vec();
        for _ in 0..state % 80 {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1);
            let at = usize::try_from(state >> 40).unwrap_or(0) % pieces.len();
            raw.extend_from_slice(
                pieces[at % pieces.len()..]
                    .first()
                    .copied()
                    .unwrap_or_default(),
            );
        }
        state = state
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1);
        let choice =
            r#"{"words":["12"],"whole":["pay.qif"],"categories":["12"],"dates":["day first"]}"#;
        let out = parse_with(
            &files(&[("pay.qif", &raw)]),
            &choosing(choice),
            Limits::default(),
        );
        assert!(!matches!(out, Err(Stop::Unreadable)));
    }
}
