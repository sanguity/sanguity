//! Claims from a spreadsheet, against what 0.4.2 gives (`python3 tools/pycompat_data.py claims_csv`), and the rules
//! that keep a claim's money and dates as the file has them

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Key, Object, Options, Style, Value, write};
use records::Edition;
use records::import::claims::csv::IMPORTER;
use records::import::{
    Answers, Ask, Budget, Column, Data, Files, Limits, Open, OpenError, Read, Refusal, Stop,
    Warning,
};
use records::labs::dates::DayMonth;

const TABLE: &str = include_str!("data/claims_csv.tsv");
const HEAD: &str =
    "Date of service,Provider,Description,Code,Billed,Plan paid,You owe,Status,Claim number\n";
const PLAIN: &str = "Date of service,Provider,Billed,Plan paid,You owe\n";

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
    files(&[("eob.csv", text.as_bytes())])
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

/// A part of the data's list: "events" or "costs"
fn part<'a>(read: &'a Read, name: &str) -> Vec<&'a Object> {
    let Data::Value(data) = &read.data else {
        return Vec::new();
    };
    match object(data).and_then(|d| d.get(name)) {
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

fn string<'a>(map: &'a Object, key: &str) -> &'a str {
    map.get(key).and_then(text).unwrap_or_default()
}

/// (day, billed, paid, owe) of every Costs row, as the rows are
fn money(read: &Read) -> Vec<(String, f64, f64, f64)> {
    part(read, "costs")
        .iter()
        .map(|c| {
            let of = |key| float(c, key).unwrap_or(f64::NAN);
            (
                string(c, "d").to_owned(),
                of("billed"),
                of("paid"),
                of("owe"),
            )
        })
        .collect()
}

fn owes(read: &Read) -> Vec<f64> {
    money(read).into_iter().map(|m| m.3).collect()
}

fn days(read: &Read) -> Vec<String> {
    part(read, "events")
        .iter()
        .map(|e| string(e, "t").chars().take(10).collect())
        .collect()
}

fn warnings(read: &Read) -> Vec<&str> {
    read.warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(text)
            | Warning::Check(text)
            | Warning::NotRead { text, .. }
            | Warning::LeftOut { text, .. } => text.as_str(),
        })
        .collect()
}

// ------------------------------------------------------------------ against the server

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
    let [insurer, mapping, dates, prefer, uploaded] = args else {
        return None;
    };
    let mut a = ask();
    a.org = text(insurer).map(str::to_owned);
    for (name, column) in object(mapping).into_iter().flatten() {
        let column = match column {
            Value::Int(Int::Small(i)) => Column::At(usize::try_from(*i).ok()?),
            Value::Null => Column::Named(String::new()),
            other => Column::Named(text(other)?.to_owned()),
        };
        a.named.push((name.as_str().to_owned(), column));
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
    let got = match parse_with(&files, &a, Limits::default()) {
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
            if !out.dates.is_empty() {
                got.push(("dates", Value::Str(json(&questions(&out)))));
            }
            pairs(got)
        }
        // where Python fails with no words of its own, a row that is no spreadsheet row is said
        Err(Stop::Refused(Refusal::BrokenRow { .. })) if text(answer) == Some("crash") => {
            string_of("crash")
        }
        Err(Stop::Refused(refusal)) => {
            pairs(vec![("refused", Value::Str(refusal.said(Edition::Server)))])
        }
        Err(Stop::Unreadable) => return None,
    };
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

#[test]
fn recorded_eob() {
    let found = rows();
    let first = found.first();
    assert_eq!(
        first.and_then(|(args, expected)| answered(args, expected)),
        Some(true)
    );
    let eob = first.and_then(|(args, _)| asked(args));
    let read = eob.and_then(|(_, files)| parse(&files));
    assert_eq!(read.as_ref().map(|r| part(r, "costs").len()), Some(5));
}

#[test]
fn uploads_are_read_as_the_server_reads_them() {
    let found = rows();
    assert!(found.len() > 600, "{} rows", found.len());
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

// ------------------------------------------------------------------ money and dates

fn copays() -> String {
    let mut text = HEAD.to_owned();
    for day in 1..=20 {
        text.push_str(&format!(
            "2026-01-{day:02},Lab,Visit,99214,142.00,61.18,25.00,Processed,CP-{day}\n"
        ));
    }
    text
}

#[test]
fn twenty_copays_and_one_refund() {
    let refund = "2026-02-01,Lab,Visit,99214,-142.00,-61.18,-25.00,Processed,";
    let read = parsed(&format!("{}{refund}CP-R\n", copays()));
    let all = read.as_ref().map(owes).unwrap_or_default();
    assert_eq!(all.len(), 21);
    assert_eq!(all.iter().filter(|&&x| x == 25.0).count(), 20);
    assert_eq!(all.last(), Some(&-25.0));
    assert_eq!(all.iter().sum::<f64>(), 475.0);
    // the same refund under a copay's own number takes that claim to nothing
    let read = parsed(&format!("{}{refund}CP-3\n", copays()));
    let all = read.as_ref().map(owes).unwrap_or_default();
    assert_eq!(all.len(), 20);
    assert_eq!(all.get(2), Some(&0.0));
    assert_eq!(all.iter().sum::<f64>(), 475.0);
}

const VOIDED: &str = "2026-03-14,Lab,Visit,99214,142.00,61.18,12.35,Voided,EX-1\n";
const PAID: &str = "2026-03-14,Lab,Visit,99214,142.00,61.18,12.35,Processed,EX-1\n";

#[test]
fn a_claim_two_files_give_counts_once_and_a_voided_one_as_nothing() {
    let old = format!("{HEAD}{PAID}");
    let new = format!("{HEAD}{VOIDED}");
    let both = files(&[("b.csv", old.as_bytes()), ("a.csv", old.as_bytes())]);
    assert_eq!(parse(&both).as_ref().map(owes), Some(vec![12.35]));
    for names in [["a.csv", "b.csv"], ["b.csv", "a.csv"]] {
        let [first, second] = names;
        let both = files(&[(first, old.as_bytes()), (second, new.as_bytes())]);
        let read = parse(&both);
        assert_eq!(read.as_ref().map(owes), Some(vec![0.0]));
        assert!(read.is_some_and(|r| {
            warnings(&r)
                .iter()
                .any(|w| w.starts_with("1 claim the insurer marked voided"))
        }));
    }
}

#[test]
fn of_two_files_that_tie_the_same_row_is_kept_whatever_their_names() {
    let paid = format!("{HEAD}2026-03-14,Lab,Visit,99214,142.00,61.18,12.35,Paid,T\n");
    let processed = format!("{HEAD}{}", PAID.replace("EX-1", "T"));
    for (a, b) in [(&paid, &processed), (&processed, &paid)] {
        let read = parse(&files(&[("a.csv", a.as_bytes()), ("b.csv", b.as_bytes())]));
        let status = read
            .as_ref()
            .and_then(|r| part(r, "costs").first().map(|c| string(c, "status")));
        assert_eq!(status, Some("Processed"));
    }
}

#[test]
fn an_amount_an_earlier_release_read_otherwise_is_given_beside_it() {
    let semi = "Date of service;Provider;Billed;Plan paid;You owe;Deductible;Claim number\n";
    let read = parsed(&format!("{semi}2026-01-02;Lab;1.250;1,50;2,00;1.250;\n"));
    assert_eq!(
        read.as_ref().map(money),
        Some(vec![("2026-01-02".to_owned(), 1250.0, 1.5, 2.0)])
    );
    let events = read.as_ref().map(|r| part(r, "events")).unwrap_or_default();
    let reread = events.first().and_then(|e| e.get("reread")).map(json);
    assert_eq!(
        reread.as_deref(),
        Some(r#"{"billed":1.25,"ded":1.25,"deductible":1.25}"#)
    );
    // its key is made of the earlier reading, so a claim saved then is found
    let key = events.first().map(|e| string(e, "key").to_owned());
    let plain = parsed(&format!("{semi}2026-01-02;Lab;1,25;1,50;2,00;1,25;\n"));
    let was = plain.as_ref().and_then(|r| {
        part(r, "events")
            .first()
            .map(|e| string(e, "key").to_owned())
    });
    assert_eq!(key, was);
}

#[test]
fn dates_either_way_are_asked() {
    let upload = |dates: &[&str]| {
        let mut text = PLAIN.to_owned();
        for (i, d) in dates.iter().enumerate() {
            text.push_str(&format!("{d},Lab,{},1.00,1.00\n", 40 + i));
        }
        files(&[("a.csv", text.as_bytes())])
    };
    let read_with = |dates: &[&str], a: &Ask| {
        let read = parse_with(&upload(dates), a, Limits::default()).ok()?;
        let either = warnings(&read)
            .iter()
            .filter(|w| w.contains("could be read either way"))
            .count();
        let question = read
            .dates
            .first()
            .and_then(|(_, q)| q.first())
            .map(|q| (q.sample.clone(), q.n, q.read_as, q.chosen));
        Some((days(&read), either, question))
    };
    let (mf, df) = (DayMonth::MonthFirst, DayMonth::DayFirst);
    let month_first = vec!["2026-03-11".to_owned(), "2026-04-05".to_owned()];
    assert_eq!(
        read_with(&["3/11/2026", "04/05/2026"], &ask()),
        Some((month_first, 1, Some(("3/11/2026".to_owned(), 2, mf, false))))
    );
    for (sep, prefer, way) in [
        ('-', None, df),
        ('-', Some(mf), mf),
        ('/', Some(df), df),
        ('.', Some(mf), df),
    ] {
        let mut a = ask();
        a.prefer = prefer;
        let date = format!("03{sep}11{sep}2026");
        let day = if way == mf {
            "2026-03-11"
        } else {
            "2026-11-03"
        };
        assert_eq!(
            read_with(&[&date], &a),
            Some((vec![day.to_owned()], 1, Some((date.clone(), 1, way, false))))
        );
    }
    // a choice reads them that way, and the note goes
    for (answer, day) in [(mf, "2026-03-11"), (df, "2026-11-03")] {
        let mut a = ask();
        a.prefer = Some(mf);
        a.dates
            .insert("a.csv".to_owned(), Answers::from([('/', answer)]));
        assert_eq!(
            read_with(&["3/11/2026"], &a),
            Some((
                vec![day.to_owned()],
                0,
                Some(("3/11/2026".to_owned(), 1, answer, true))
            ))
        );
    }
    // a file that settles it is read as it says, and nothing is asked
    assert_eq!(
        read_with(&["3/11/2026", "14/3/2026"], &ask()),
        Some((
            vec!["2026-03-14".to_owned(), "2026-11-03".to_owned()],
            0,
            None
        ))
    );
}

// ------------------------------------------------------------------ columns

#[test]
fn mapping_is_kept() {
    let upload = one("When,Who,Charged,Covered,Mine\n2026-01-02,Lab,3,2,1\n");
    let named = [
        ("date", Column::Named("When".to_owned())),
        ("provider", Column::Named("who".to_owned())),
        ("billed", Column::At(2)),
        ("paid", Column::Named("Covered".to_owned())),
        ("owe", Column::At(4)),
    ];
    let mut a = ask();
    a.named = named.map(|(f, c)| (f.to_owned(), c)).to_vec();
    let read = parse_with(&upload, &a, Limits::default()).ok(); // weakened: what it gives is asserted below
    assert_eq!(
        read.as_ref().map(money),
        Some(vec![("2026-01-02".to_owned(), 3.0, 2.0, 1.0)])
    );
    a.named = vec![("date".to_owned(), Column::Named("Nope".to_owned()))];
    assert_eq!(
        refused(&upload, &a).as_deref(),
        Some("There's no column called 'Nope' in the file.")
    );
    a.named = vec![("owe".to_owned(), Column::At(5))];
    assert_eq!(
        refused(&upload, &a).as_deref(),
        Some("Column 6 for what you owe isn't in the file.")
    );
}

#[test]
fn columns_not_read_are_said() {
    let extra: Vec<String> = (1..=15).map(|i| format!("Extra {i}")).collect();
    let read = parsed(&format!(
        "{},{},Empty\n2026-01-02,Lab,1,1,1{},\n",
        PLAIN.trim_end_matches('\n'),
        extra.join(","),
        ",v".repeat(15)
    ));
    let named = extra
        .iter()
        .take(12)
        .cloned()
        .collect::<Vec<_>>()
        .join(", ");
    assert_eq!(
        read.as_ref().map(warnings),
        Some(vec![
            format!("eob.csv: columns not read: {named} and 3 more.").as_str()
        ])
    );
}

#[test]
fn a_phone_lists_a_file_s_columns_in_quotes() {
    let mut a = ask();
    a.edition = Edition::Phone;
    let said = refused(&one("Claim,No\"te\n1,made up\n"), &a).unwrap_or_default();
    assert!(said.ends_with("Columns found: “Claim”, “Note”."), "{said}");
}

// ------------------------------------------------------------------ limits

#[test]
fn a_read_past_what_may_be_held_is_refused() {
    let mut text = HEAD.to_owned();
    for i in 0..2000 {
        text.push_str(&format!("2026-01-02,Lab,Visit {i},99214,1,1,1,Paid,ONE\n"));
    }
    let small = Limits {
        total_bytes: 400_000,
        ..Limits::default()
    };
    assert_eq!(
        parse_with(&one(&text), &ask(), small).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
    assert!(parsed(&text).is_some());
    // a header row of more cells than may be looked at
    let few = Limits {
        cells: 1000,
        ..Limits::default()
    };
    let wide = format!("{}{}\n", PLAIN.trim_end_matches('\n'), ",".repeat(2000));
    assert_eq!(
        parse_with(&one(&wide), &ask(), few).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
    let rows = Limits {
        rows: 10,
        ..Limits::default()
    };
    assert_eq!(
        parse_with(&one(&text), &ask(), rows).err(),
        Some(Stop::Refused(Refusal::OverLimit))
    );
}

fn over(text: &str, cells: u64) -> bool {
    let limits = Limits {
        cells,
        ..Limits::default()
    };
    parse_with(&one(text), &ask(), limits).err() == Some(Stop::Refused(Refusal::OverLimit))
}

#[test]
fn every_pass_over_a_file_is_counted() {
    // the rows looked through for the column names
    let lines = format!("{}\n", ",".repeat(199)).repeat(10);
    assert!(over(&lines, 1000));
    // the rows
    let rows = format!("{PLAIN}{}", "1,2,3,4,5\n".repeat(300));
    assert!(over(&rows, 1000));
    // their text, gone over again
    let row = format!("2026-01-02,{},1,1,1\n", "a".repeat(1000));
    let long = format!("{PLAIN}{}", row.repeat(10));
    assert!(over(&long, 300));
    assert!(!over(&long, 2000));
}

/// A file that is there and can't be read: `sized`, whether its size can be told
struct Unread {
    sized: bool,
}

impl Open for Unread {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        if self.sized {
            Ok(10)
        } else {
            Err(OpenError::Unreadable)
        }
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_cannot_be_read_stops_the_read() {
    for sized in [true, false] {
        let good = format!("{PLAIN}2026-01-02,Lab,1,1,1\n").into_bytes();
        let good: Arc<dyn Open> = Arc::new(Bytes(good));
        let bad: Arc<dyn Open> = Arc::new(Unread { sized });
        let upload = Files::new(vec![("a.csv".to_owned(), good), ("b.csv".to_owned(), bad)]);
        for edition in [Edition::Server, Edition::Phone] {
            let mut a = ask();
            a.edition = edition;
            let mut b = Budget::new(Limits::default());
            let parsed = parse_with(&upload, &a, Limits::default());
            assert_eq!(parsed.err(), Some(Stop::Unreadable));
            let sure = (IMPORTER.detect)(&upload, &a, &mut b);
            let reads = IMPORTER.reads.map(|reads| reads(&upload, &a, &mut b));
            // the server passes over it to recognise the others
            if edition == Edition::Server {
                assert_eq!(sure, Ok(0.8));
                assert_eq!(reads, Some(Ok(vec!["a.csv".to_owned()])));
            } else {
                assert_eq!(sure, Err(Stop::Unreadable));
                assert_eq!(reads, Some(Err(Stop::Unreadable)));
            }
        }
    }
}

/// A file that opens and reads, whose size can't be told
struct NoSize(Bytes);

impl Open for NoSize {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        self.0.open()
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        self.0.read_at(at, buf)
    }
}

#[test]
fn a_file_whose_size_cannot_be_told_stops_the_read() {
    let good = format!("{PLAIN}2026-01-02,Lab,1,1,1\n").into_bytes();
    let file: Arc<dyn Open> = Arc::new(NoSize(Bytes(good)));
    let upload = Files::new(vec![("a.csv".to_owned(), file)]);
    let parsed = parse_with(&upload, &ask(), Limits::default());
    assert_eq!(parsed.err(), Some(Stop::Unreadable));
}

#[test]
fn each_file_has_its_own_count_of_cells() {
    // rows of empty cells are counted and keep nothing, so that little is counted once the files are read
    let text = format!("{PLAIN}2026-01-02,L,1,1,1\n{}", ",,,,\n".repeat(300));
    let two = files(&[("a.csv", text.as_bytes()), ("b.csv", text.as_bytes())]);
    let limits = |cells| Limits {
        cells,
        ..Limits::default()
    };
    let one = files(&[("a.csv", text.as_bytes())]);
    let enough = (1..100_000)
        .find(|cells| parse_with(&one, &ask(), limits(*cells)).is_ok())
        .unwrap_or_default();
    // (a little over, for the two rows the files give to be told apart)
    assert!(parse_with(&two, &ask(), limits(enough + enough / 4)).is_ok());
    let a = ask();
    let sure = (IMPORTER.detect)(&two, &a, &mut Budget::new(limits(8)));
    assert_eq!(sure, Ok(0.8));
    let mut b = Budget::new(limits(8));
    let reads = IMPORTER.reads.map(|reads| reads(&two, &a, &mut b));
    assert_eq!(reads.and_then(Result::ok).map(|r| r.len()), Some(2));
}

#[test]
fn each_name_looked_up_in_the_header_is_counted() {
    let more = ",x".repeat(995);
    let upload = one(&format!(
        "When,Who,Charged,Covered,Mine{more}\n2026-01-02,Lab,3,2,1\n"
    ));
    let named = [
        ("date", "When"),
        ("provider", "Who"),
        ("billed", "Charged"),
        ("paid", "Covered"),
        ("owe", "Mine"),
    ];
    let mut a = ask();
    a.named = named
        .map(|(f, c)| (f.to_owned(), Column::Named(c.to_owned())))
        .to_vec();
    let limits = |cells| Limits {
        cells,
        ..Limits::default()
    };
    let over = Some(Stop::Refused(Refusal::OverLimit));
    assert_eq!(parse_with(&upload, &a, limits(3000)).err(), over);
    assert!(parse_with(&upload, &a, limits(20_000)).is_ok());
}

/// The least that may be counted at once for the read not to be refused as too much
fn least(upload: &Files, a: &Ask) -> u64 {
    let (mut under, mut enough) = (0_u64, 256 << 20);
    while enough - under > 64 * 1024 {
        let total_bytes = under + (enough - under) / 2;
        let limits = Limits {
            total_bytes,
            ..Limits::default()
        };
        match parse_with(upload, a, limits) {
            Err(Stop::Refused(Refusal::OverLimit)) => under = total_bytes,
            _ => enough = total_bytes,
        }
    }
    enough
}

/// Whether two files read one after the other need no more than the larger of them alone: what the first held and gave
/// up is not counted against the second
fn given_up(first: &str, second: &str, a: &Ask) -> bool {
    let alone = |name, text: &str| least(&files(&[(name, text.as_bytes())]), a);
    let total_bytes = alone("a.csv", first).max(alone("b.csv", second)) + (1 << 20);
    let limits = Limits {
        total_bytes,
        ..Limits::default()
    };
    let both = files(&[("a.csv", first.as_bytes()), ("b.csv", second.as_bytes())]);
    parse_with(&both, a, limits).is_ok()
}

/// A spreadsheet that reads, of `rows` rows of 100,000 bytes in a column that isn't read, with `width` columns
fn large(rows: usize, width: usize) -> String {
    let more = ",x".repeat(width - 5);
    let row = format!("2026-01-02,L,1,1,1,{}\n", "n".repeat(100_000));
    format!(
        "{}{more}\n{}",
        PLAIN.trim_end_matches('\n'),
        row.repeat(rows)
    )
}

#[test]
fn what_a_broken_file_held_is_given_back() {
    // its dates are long, and a later row isn't a spreadsheet's
    let row = format!("{},L,1,1,1\n", "d".repeat(100_000));
    let long = "a".repeat(131_073);
    let first = format!("{PLAIN}{}2026-01-02,{long},1,1,1\n", row.repeat(50));
    assert!(given_up(&first, &large(150, 6), &ask()));
}

#[test]
fn a_refused_file_s_column_names_are_given_back() {
    let names = format!(",{}", "n".repeat(100_000)).repeat(60);
    let second = large(150, 72);
    // a row under the names that isn't a spreadsheet's
    let long = "a".repeat(131_073);
    let broken = format!(
        "{}{names}\n2026-01-02,{long},1,1,1\n",
        PLAIN.trim_end_matches('\n')
    );
    assert!(given_up(&broken, &second, &ask()));
    // a column chosen by a place the first file doesn't have
    let short = format!(
        "{}{names}\n2026-01-02,L,1,1,1\n",
        PLAIN.trim_end_matches('\n')
    );
    let mut a = ask();
    a.named = vec![("desc".to_owned(), Column::At(70))];
    assert!(given_up(&short, &second, &a));
}

#[test]
fn the_sentence_of_a_refused_file_is_held_before_it_is_made() {
    // ten files that lack columns, each with a megabyte of column names: the names are held, and then their sentences
    let names = vec!["n".repeat(100_000); 10].join(",");
    let lacking = format!("{names}\n");
    let good = format!("{PLAIN}2026-01-02,Lab,1,1,1\n");
    let mut upload: Vec<(String, &[u8])> = (0..10)
        .map(|i| (format!("{i}.csv"), lacking.as_bytes()))
        .collect();
    upload.push(("good.csv".to_owned(), good.as_bytes()));
    let upload: Vec<(&str, &[u8])> = upload.iter().map(|(r, b)| (r.as_str(), *b)).collect();
    let limits = |total_bytes| Limits {
        total_bytes,
        ..Limits::default()
    };
    let over = Some(Stop::Refused(Refusal::OverLimit));
    let upload = files(&upload);
    assert_eq!(parse_with(&upload, &ask(), limits(17 << 20)).err(), over);
    assert!(parse_with(&upload, &ask(), limits(40 << 20)).is_ok());
}

#[test]
fn a_file_over_the_size_of_a_file_is_named() {
    let small = Limits {
        file_bytes: 40,
        ..Limits::default()
    };
    let upload = files(&[("in/big.csv", HEAD.as_bytes())]);
    let said = match parse_with(&upload, &ask(), small) {
        Err(Stop::Refused(refusal)) => refusal.said(Edition::Server),
        _ => String::new(),
    };
    assert_eq!(said, "big.csv is larger than 0 MB.");
}

#[test]
fn any_bytes_are_answered() {
    let cases: [&[u8]; 8] = [
        b"",
        b"\xff\xfe\x00",
        b"\xfe\xff\xd8\x00",
        b"\x81\x8d\x8f,\x90\n",
        b"\"",
        b"date,provider,billed,paid,you owe\n\"\x00,\r\r\n",
        b"date,provider,billed,paid,you owe\n1/2/9999999999,,1e999,-1e999,nan\n",
        b",,,,\n,,,,\n",
    ];
    for bytes in cases {
        let upload = files(&[("x.csv", bytes)]);
        let a = ask();
        let mut b = Budget::new(Limits::default());
        let _score = (IMPORTER.detect)(&upload, &a, &mut b);
        let _out = parse_with(&upload, &a, Limits::default());
    }
}
