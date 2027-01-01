//! Payments from a Firefly III export, against what 0.4.2 gives (`python3 tools/pycompat_data.py payments_firefly`),
//! and the rules for which money is paid out, what of the file leaves it, and what a read may take

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Object, Options, Style, Value, write};
use records::Edition;
use records::import::payments::firefly::IMPORTER;
use records::import::{
    Ask, Budget, Choice, Data, Files, Limits, Open, OpenError, Read, Refusal, Stop, Warning,
};
use records::keys::source::{Field, hash_a};

const TABLE: &str = include_str!("data/payments_firefly.tsv");
const HEAD: &str = "journal_id,group_id,type,currency_code,amount,date,description,source_name,\
                    destination_name,category,tags,budget\n";
/// Every category, tag and budget the rows here have, and deposits counted
const MINE: &str =
    r#"{"categories":["Medical","Dental"],"tags":["HSA"],"budgets":[],"deposits":true}"#;

fn value(text: &str) -> Value {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn json(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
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

fn member<'a>(v: &'a Value, key: &str) -> &'a Value {
    object(v)
        .and_then(|map| map.get(key))
        .unwrap_or(&Value::Null)
}

/// A file's bytes, or one that can't be read
struct Bytes(Option<Vec<u8>>, u64);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        match &self.0 {
            Some(bytes) => Ok(Box::new(bytes.as_slice())),
            None => Err(OpenError::Unreadable),
        }
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.1)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn held(bytes: &[u8]) -> Arc<dyn Open> {
    let size = u64::try_from(bytes.len()).unwrap_or(u64::MAX);
    Arc::new(Bytes(Some(bytes.to_vec()), size))
}

fn files(of: &[(&str, &[u8])]) -> Files {
    let each = of
        .iter()
        .map(|(rel, bytes)| ((*rel).to_owned(), held(bytes)));
    Files::new(each.collect())
}

fn one(text: &str) -> Files {
    files(&[("ff.csv", text.as_bytes())])
}

fn ask(choose: Option<&str>) -> Ask {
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
    let mut a = Ask::new(Edition::Server, now);
    a.choose = choose.map(|c| Choice::new(value(c)));
    a
}

fn parse(files: &Files, choose: Option<&str>, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, &ask(choose), &mut Budget::new(limits))
}

fn read(text: &str, choose: Option<&str>) -> Option<Read> {
    parse(&one(text), choose, Limits::default()).ok()
}

fn refused(files: &Files) -> Option<String> {
    match parse(files, Some(MINE), Limits::default()) {
        Err(Stop::Refused(refusal)) => Some(refusal.said(Edition::Server)),
        _ => None,
    }
}

fn data(read: &Read) -> &Value {
    match &read.data {
        Data::Value(data) => data,
        _ => &Value::Null,
    }
}

fn payments(read: &Read) -> &[Value] {
    list(member(member(data(read), "outOfPocket"), "payments"))
}

fn amounts(read: &Read) -> Vec<f64> {
    payments(read)
        .iter()
        .filter_map(|p| match member(p, "amount") {
            Value::Float(x) => Some(*x),
            _ => None,
        })
        .collect()
}

fn choice_of(read: &Read) -> String {
    read.choice
        .as_ref()
        .map_or_else(String::new, |c| json(c.value()))
}

fn said(read: &Read) -> Vec<&str> {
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

/// A row: its id, type, currency, amount, day, description, source, destination, category and tags
fn row(id: u32, kind: &str, amount: &str) -> String {
    format!(
        "{id},{id},{kind},USD,{amount},2026-03-02,Visit,Checking,Lakeside Clinic,Medical,,Health\n"
    )
}

// ------------------------------------------------------------------ the table

fn strings(of: &[&str]) -> Value {
    Value::Array(of.iter().map(|s| Value::Str((*s).to_owned())).collect())
}

fn pairs(of: Vec<(&str, Value)>) -> Value {
    Value::Object(of.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}

fn warning(w: &Warning) -> Value {
    match w {
        Warning::Plain(text) => strings(&["plain", text]),
        Warning::Check(text) => strings(&["check", text]),
        Warning::NotRead { text, file, .. } => strings(&["notread", text, file]),
        Warning::LeftOut { text, .. } => strings(&["left out", text]),
    }
}

fn from_hex(hex: &str) -> Option<Vec<u8>> {
    let pairs = hex.as_bytes().chunks(2);
    pairs
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

/// What Rust answers, in the table's shape
fn answer(files: &Files, choose: Option<&str>) -> Option<Value> {
    let read = match parse(files, choose, Limits::default()) {
        Ok(read) => read,
        Err(Stop::Refused(refusal)) => {
            let words = refusal.said(Edition::Server);
            return Some(pairs(vec![("refused", Value::Str(words))]));
        }
        Err(Stop::Unreadable) => return None,
    };
    let mut took: Vec<&str> = read.took.iter().map(String::as_str).collect();
    took.sort_unstable();
    let mut got = vec![
        ("data", Value::Str(json(data(&read)))),
        (
            "warnings",
            Value::Array(read.warnings.iter().map(warning).collect()),
        ),
        ("took", strings(&took)),
        ("choices", Value::Str(json(read.choices.as_ref()?.value()))),
    ];
    if let Some(choice) = &read.choice {
        got.push(("choice", Value::Str(json(choice.value()))));
    }
    Some(pairs(got))
}

fn answered(args: &Value, expected: &Value) -> Option<bool> {
    let [choose, uploaded] = list(args) else {
        return None;
    };
    let [score, expected] = list(expected) else {
        return None;
    };
    let uploaded: Option<Vec<(&str, Vec<u8>)>> = object(uploaded)?
        .iter()
        .map(|(rel, v)| {
            let bytes = match object(v) {
                Some(of) => from_hex(text(of.get("hex")?))?,
                None => text(v).as_bytes().to_vec(),
            };
            Some((rel.as_str(), bytes))
        })
        .collect();
    let uploaded = uploaded?;
    let each: Vec<(&str, &[u8])> = uploaded.iter().map(|(r, b)| (*r, b.as_slice())).collect();
    let files = files(&each);
    let choose = (*choose != Value::Null).then(|| json(choose));
    let mut b = Budget::new(Limits::default());
    let got_score = (IMPORTER.detect)(&files, &ask(None), &mut b).ok()?;
    let got = answer(&files, choose.as_deref())?;
    Some(json(&Value::Float(got_score)) == json(score) && json(&got) == json(expected))
}

fn rows(name: &str) -> impl Iterator<Item = (Value, Value)> {
    TABLE.lines().filter_map(move |line| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        Some((value(columns.next()?), value(columns.next()?)))
    })
}

#[test]
fn recorded_firefly() {
    let mut read = 0;
    let mut differ = Vec::new();
    for (args, expected) in rows("ff") {
        read += 1;
        if answered(&args, &expected) != Some(true) {
            differ.push(json(&args).chars().take(300).collect::<String>());
        }
    }
    assert!(read > 700, "{read}");
    let first: Vec<&String> = differ.iter().take(3).collect();
    assert_eq!(differ.len(), 0, "of {read}, the first: {first:#?}");
}

#[test]
fn lists_match_the_settings_page() {
    let kinds: Vec<Value> = rows("kinds").map(|(_, kind)| kind).collect();
    let [kind] = &kinds[..] else {
        assert_eq!(kinds.len(), 1);
        return;
    };
    assert_eq!(IMPORTER.label, text(member(kind, "label")));
    assert_eq!(IMPORTER.brings, Some(&["outOfPocket"][..]));
    assert_eq!(IMPORTER.kinds, Some(&[][..]));
    assert_eq!(IMPORTER.flags.chooses, Some("firefly"));
    assert_eq!(IMPORTER.flags.remembers, None);
    let offered = read(HEAD, None).and_then(|r| r.choices);
    let offered = offered.map_or(Value::Null, |c| c.value().clone());
    let named = |part: &str| -> Value {
        let each = list(member(&offered, part)).iter();
        let each = each.map(|x| {
            (
                text(member(x, "key")).to_owned(),
                member(x, "label").clone(),
            )
        });
        Value::Object(each.map(|(k, v)| (Key::from(k), v)).collect())
    };
    assert_eq!(json(&named("lists")), json(member(kind, "lists")));
    assert_eq!(json(&named("flags")), json(member(kind, "flags")));
    assert_eq!(member(kind, "words"), &Value::Null);
    assert_eq!(member(&offered, "words"), &Value::Null);
}

// ------------------------------------------------------------------ money

#[test]
fn cents_round_half_up() {
    for (written, cents) in [
        ("-2.675", 2.68),
        ("-0.1", 0.1),
        ("+19.999999999999", 20.0),
        ("0.005", 0.01),
        ("1.0149999999", 1.01),
        ("1000000000000.004", 1e12),
    ] {
        let text = format!("{HEAD}{}", row(1, "Withdrawal", written));
        let got = read(&text, Some(MINE)).map(|r| amounts(&r));
        assert_eq!(got, Some(vec![cents]), "{written}");
    }
}

#[test]
fn an_amount_of_no_cent_or_past_the_largest_is_not_offered_or_paid() {
    for (written, why) in [
        ("0.004999999999", "with no amount"),
        ("-0.00", "with no amount"),
        (
            "1000000000000.005",
            "with an amount too large to be one (at most $1,000,000,000,000)",
        ),
        ("10000000000000", "with an amount that couldn't be read"),
        ("1.0000000000001", "with an amount that couldn't be read"),
        ("\"1,250.00\"", "with an amount that couldn't be read"),
        ("$5", "with an amount that couldn't be read"),
        ("1e3", "with an amount that couldn't be read"),
        (".5", "with an amount that couldn't be read"),
        ("5.", "with an amount that couldn't be read"),
    ] {
        let text = format!("{HEAD}{}", row(1, "Withdrawal", written));
        let got = read(&text, Some(MINE));
        let got = got.as_ref().map(|r| (amounts(r), said(r)));
        let warned = format!("Skipped 1 row {why}: ff.csv line 2.");
        assert_eq!(got, Some((vec![], vec![warned.as_str()])), "{written}");
    }
}

#[test]
fn the_type_says_which_way_the_money_went_and_not_the_sign() {
    for (written, sign) in [("40.00", 1.0), ("-40.00", 1.0), ("+40.00", 1.0)] {
        let text = format!(
            "{HEAD}{}{}",
            row(1, "Withdrawal", written),
            row(2, "Deposit", written)
        );
        let got = read(&text, Some(MINE)).map(|r| amounts(&r));
        assert_eq!(got, Some(vec![-40.0 * sign, 40.0 * sign]), "{written}");
    }
}

#[test]
fn only_withdrawals_and_counted_deposits_are_paid() {
    let mut text = HEAD.to_owned();
    let kinds = [
        "Withdrawal",
        "Deposit",
        "Transfer",
        "Opening balance",
        "Reconciliation",
        "Liability credit",
        "Invalid",
    ];
    for (id, kind) in (1..).zip(kinds) {
        text.push_str(&row(id, kind, "-40.00"));
    }
    let got = read(&text, Some(MINE));
    assert_eq!(got.as_ref().map(amounts), Some(vec![-40.0, 40.0]));
    let left = r#""read":7,"kept":2,"left_out":[{"n":1,"what":"transfers"},{"n":3,"what":"balance entries"},{"n":1,"what":"of another type"}]}"#;
    let got = got.as_ref().map(choice_of).unwrap_or_default();
    assert!(got.ends_with(left), "{got}");

    let without = MINE.replace("true", "false");
    let got = read(&text, Some(&without)).map(|r| amounts(&r));
    assert_eq!(got, Some(vec![40.0]));
    // a first read pays nothing
    let got = read(&text, None);
    let got = got.as_ref().map(|r| (amounts(r), r.choice.is_none()));
    assert_eq!(got, Some((vec![], true)));
}

// ------------------------------------------------------------------ what leaves the file

#[test]
fn long_numbers_are_masked_and_the_key_is_of_fireflys_ids() {
    let text = format!(
        "{HEAD}17,AB ,Withdrawal,USD,-40,2026-03-02,ref 000099990921,Checking 000123454471,\
         CLINIC ACCT 4111111111111111,Medical,,\n"
    );
    let got = read(&text, Some(MINE));
    let first = got.as_ref().and_then(|r| payments(r).first());
    let first = first.cloned().unwrap_or(Value::Null);
    let said = |key: &str| text_of(&first, key);
    assert_eq!(said("payee"), "CLINIC ACCT …1111");
    assert_eq!(said("memo"), "ref …0921");
    assert_eq!(said("account"), "Checking …4471");
    let key = hash_a(
        "payments-firefly",
        &[
            Field::Text("ab"),
            Field::Text("17"),
            Field::Text("2026-03-02"),
        ],
    );
    assert_eq!(said("key"), key);
    let whole = json(&first) + &got.as_ref().map(choice_of).unwrap_or_default();
    for number in ["4111111111111111", "000099990921", "000123454471"] {
        assert!(!whole.contains(number), "{whole}");
    }
}

fn text_of(v: &Value, key: &str) -> String {
    text(member(v, key)).to_owned()
}

#[test]
fn nothing_unchosen_leaves_the_parse() {
    let text = format!(
        "{HEAD}{}9,9,Withdrawal,USD,-1450,2026-02-01,Zebra rent,Quokka bank,Wombat homes,Rent,flat,Home\n\
         8,8,Transfer,USD,x,2026-02-30,Zebra move,Quokka bank,Wombat savings,Medical,HSA,\n",
        row(1, "Withdrawal", "-40")
    );
    let got = read(&text, Some(MINE));
    let Some(got) = got else {
        assert!(got.is_some());
        return;
    };
    assert_eq!(amounts(&got), vec![40.0]);
    let whole = format!(
        "{}{}{:?}{got:?}",
        json(data(&got)),
        choice_of(&got),
        said(&got)
    );
    for secret in ["Zebra", "Quokka", "Wombat", "1450"] {
        assert!(!whole.contains(secret), "{secret} in {whole}");
    }
    // what is shown of a read for debugging has no text of the file at all
    let debug = format!("{got:?}");
    assert!(!debug.contains("Lakeside"), "{debug}");
}

// ------------------------------------------------------------------ limits

fn rows_of(from: u32, n: u32) -> String {
    let mut text = HEAD.to_owned();
    for id in from..from + n {
        text.push_str(&row(id, "Withdrawal", "-1"));
    }
    text
}

#[test]
fn fifty_thousand_transactions_are_read_and_one_more_is_refused() {
    let whole = rows_of(0, 50_000);
    let got = read(&whole, Some(MINE)).map(|r| payments(&r).len());
    assert_eq!(got, Some(50_000));
    let more = rows_of(0, 50_001);
    let words = "ff.csv has more than 50,000 transactions. Export a shorter span of dates from Firefly III and upload \
                 that.";
    assert_eq!(refused(&one(&more)).as_deref(), Some(words));
    // the count is of the whole upload, and the file that passes it is named
    let (a, b) = (rows_of(0, 25_000), rows_of(25_000, 25_001));
    let two = files(&[("b.csv", b.as_bytes()), ("a.csv", a.as_bytes())]);
    let words = words.replace("ff.csv", "b.csv");
    assert_eq!(refused(&two), Some(words));
}

#[test]
fn a_row_the_reader_fails_on_refuses_the_upload_by_its_line() {
    let long = "x".repeat(131_073);
    let text = format!("{}2,2,Withdrawal,USD,-1,2026-03-02,{long}\n", rows_of(1, 1));
    let words = "ff.csv couldn't be read as a Firefly III export near line 3: field larger than field limit (131072).";
    assert_eq!(refused(&one(&text)).as_deref(), Some(words));
}

#[test]
fn a_file_past_the_largest_is_refused_by_its_name() {
    let head: Arc<dyn Open> = Arc::new(Bytes(Some(HEAD.as_bytes().to_vec()), 51 * 1024 * 1024));
    let big = Files::new(vec![("x/big.csv".to_owned(), head)]);
    assert_eq!(
        refused(&big).as_deref(),
        Some("big.csv is larger than 50 MB.")
    );
}

#[test]
fn a_file_that_cant_be_read_is_passed_over_to_recognise_one_on_the_server_only() {
    let gone: Arc<dyn Open> = Arc::new(Bytes(None, 10));
    let two = Files::new(vec![
        ("a.csv".to_owned(), gone),
        ("ff.csv".to_owned(), held(HEAD.as_bytes())),
    ]);
    let mut a = ask(None);
    let mut b = Budget::new(Limits::default());
    assert_eq!((IMPORTER.detect)(&two, &a, &mut b), Ok(0.95));
    a.edition = Edition::Phone;
    assert_eq!((IMPORTER.detect)(&two, &a, &mut b), Err(Stop::Unreadable));
    assert_eq!(
        (IMPORTER.parse)(&two, &a, &mut b).err(),
        Some(Stop::Unreadable)
    );
}

#[test]
fn an_impossible_date_is_noted_and_said_once() {
    let text = format!(
        "{HEAD}{}",
        row(1, "Withdrawal", "-1").replace("2026-03-02", "2026-02-30")
    );
    let got = read(&text, None);
    let got = got.map(|r| (r.notes.impossible.clone(), said(&r).len()));
    assert_eq!(got, Some((vec!["2026-02-30".to_owned()], 1)));
}

fn over(text: &str, choose: &str, limits: Limits) -> bool {
    let got = parse(&one(text), Some(choose), limits);
    matches!(got, Err(Stop::Refused(Refusal::OverLimit)))
}

#[test]
fn reading_a_long_text_again_is_counted_as_work() {
    let limits = Limits {
        cells: 5_000,
        ..Limits::default()
    };
    let short = rows_of(0, 20);
    assert!(!over(&short, MINE, limits));
    // each column that is gone over again for a row
    let long = "x".repeat(100_000);
    for (from, to) in [
        (",Visit,", format!(",{long},")),
        (",Checking,", format!(",{long},")),
        (",Lakeside Clinic,", format!(",{long},")),
        (",Medical,", format!(",{long},")),
        (",Withdrawal,", format!(",{long},")),
        ("0,0,", format!("{long},0,")),
        (",USD,", format!(",{long},")),
    ] {
        let text = short.replacen(from, &to, 1);
        assert!(over(&text, MINE, limits), "{from}");
    }
    // a cell of many tags, each one a name
    let tags = format!(",\"{}\",", "a,".repeat(20_000));
    let text = short.replacen(",,", &tags, 1);
    assert!(over(&text, MINE, limits));
}

#[test]
fn what_is_held_for_many_names_and_payments_is_counted() {
    let limits = |total: u64| Limits {
        total_bytes: total,
        ..Limits::default()
    };
    let mut names = HEAD.to_owned();
    for id in 0..2_000 {
        let one = row(id, "Withdrawal", "-1");
        names.push_str(&one.replace(",Medical,", &format!(",Kind {id},")));
    }
    let none = r#"{"deposits":true}"#;
    assert!(over(&names, none, limits(600_000)));
    assert!(!over(&names, none, limits(20_000_000)));
    let paid = rows_of(0, 2_000);
    assert!(over(&paid, MINE, limits(600_000)));
    assert!(!over(&paid, MINE, limits(20_000_000)));
    // the answer's own limit
    let answer = Limits {
        answer_bytes: 10_000,
        ..Limits::default()
    };
    assert!(over(&paid, MINE, answer));
    assert!(!over(&paid, none, answer));
}

/// The least of a limit with which the read isn't over it
fn least(text: &str, choose: Option<&str>, limits: impl Fn(u64) -> Limits) -> u64 {
    let (mut low, mut high) = (0, 1 << 30);
    while low < high {
        let middle = (low + high) / 2;
        let got = parse(&one(text), choose, limits(middle));
        if matches!(got, Err(Stop::Refused(Refusal::OverLimit))) {
            low = middle + 1;
        } else {
            high = middle;
        }
    }
    low
}

fn least_cells(text: &str) -> u64 {
    least(text, Some(MINE), |cells| Limits {
        cells,
        ..Limits::default()
    })
}

fn least_bytes(text: &str, choose: &str) -> u64 {
    least(text, Some(choose), |total_bytes| Limits {
        total_bytes,
        ..Limits::default()
    })
}

#[test]
fn each_time_a_cell_is_gone_over_is_counted() {
    let names = HEAD.trim_end_matches('\n').split(',');
    let row = row(1, "Withdrawal", "-1").replace(",,", ",HSA,");
    let long = "x".repeat(100_000);
    // how often each column's cell is gone over: once as part of the text, and again for each thing made of it
    let times = [2, 2, 2, 3, 2, 2, 2, 2, 2, 3, 2, 2];
    for ((at, name), times) in names.enumerate().zip(times) {
        let cells = row.trim_end_matches('\n').split(',').enumerate();
        let cells: Vec<&str> = cells
            .map(|(i, cell)| if i == at { long.as_str() } else { cell })
            .collect();
        let text = format!("{HEAD}{}\n", cells.join(","));
        let got = least_cells(&text);
        let once = 100_000 / 16;
        assert!(
            (times * once..times * once + 1_000).contains(&got),
            "{name}: {got}"
        );
    }
    // a column that isn't read is gone over to name it, by each pass, and with the text
    let head = format!("{},{}\n", HEAD.trim_end_matches('\n'), long);
    let got = least_cells(&format!("{head}{row}"));
    assert!(got >= 3 * (100_000 / 16), "{got}");
    // each tag, and each cell of a row by each pass
    let tags = row.replace(",HSA,", &format!(",\"{}\",", "a,".repeat(20_000)));
    let got = least_cells(&format!("{HEAD}{tags}"));
    assert!(got >= 20_000 + 2 * (40_000 / 16), "{got}");
}

#[test]
fn a_cell_and_a_blank_line_are_counted_once_as_cells() {
    let row = row(1, "Withdrawal", "-1");
    let wide = format!(
        "{HEAD}{}{}\n",
        row.trim_end_matches('\n'),
        ",".repeat(20_000)
    );
    let got = least_cells(&wide);
    assert!((20_000..25_000).contains(&got), "{got}");
    let blank = format!("{HEAD}{}{row}", "\n".repeat(20_000));
    let got = least_cells(&blank);
    assert!((20_000..25_000).contains(&got), "{got}");
}

fn over_files(of: &[(String, String)], choose: Option<&str>, limits: Limits) -> bool {
    let each: Vec<(&str, &[u8])> = of
        .iter()
        .map(|(rel, text)| (rel.as_str(), text.as_bytes()))
        .collect();
    let got = parse(&files(&each), choose, limits);
    matches!(got, Err(Stop::Refused(Refusal::OverLimit)))
}

fn cells_of(cells: u64) -> Limits {
    Limits {
        cells,
        ..Limits::default()
    }
}

fn bytes_of(total_bytes: u64) -> Limits {
    Limits {
        total_bytes,
        ..Limits::default()
    }
}

fn least_of(of: &[(String, String)], choose: Option<&str>, limits: impl Fn(u64) -> Limits) -> u64 {
    let (mut low, mut high) = (0, 1 << 30);
    while low < high {
        let middle = (low + high) / 2;
        if over_files(of, choose, limits(middle)) {
            low = middle + 1;
        } else {
            high = middle;
        }
    }
    low
}

/// `n` files, each the text `of` its number
fn several(n: u32, of: impl Fn(u32) -> String) -> Vec<(String, String)> {
    (0..n).map(|i| (format!("f{i:05}.csv"), of(i))).collect()
}

#[test]
fn each_file_has_its_own_count_of_cells() {
    let export = |i| rows_of(i, 20);
    let one = least_of(&several(1, export), Some(MINE), cells_of);
    let ten = least_of(&several(10, export), Some(MINE), cells_of);
    assert!(ten < 2 * one, "{one} {ten}");
    // files that aren't exports are each looked at, and none adds to the next
    let header = "a,b,c,d,e,f,g,h,i,j,k,l,m,n,o,p\n".to_owned();
    let mut of = several(100, |_| header.clone());
    of.push(("ff.csv".to_owned(), rows_of(0, 1)));
    assert!(!over_files(&of, Some(MINE), cells_of(100)));
    let each: Vec<(&str, &[u8])> = of
        .iter()
        .map(|(rel, text)| (rel.as_str(), text.as_bytes()))
        .collect();
    let mut b = Budget::new(cells_of(100));
    let got = (IMPORTER.detect)(&files(&each[..100]), &ask(None), &mut b);
    assert_eq!(got, Ok(0.0));
}

#[test]
fn what_a_file_needs_while_it_is_read_is_given_back_after_it() {
    // one long cell a file: its text and the room for its row
    let long = |i| row(i, "Transfer", "-1").replace("Visit", &"x".repeat(100_000));
    // many codes a file, while the file's own is looked for
    let codes = |i: u32| {
        many(200, |id| {
            let id = i * 1_000 + id;
            row(id, "Transfer", "-1").replace("USD", &format!("{id:01000}"))
        })
    };
    let cases: [&dyn Fn(u32) -> String; 2] = [&|i| format!("{HEAD}{}", long(i)), &codes];
    for of in cases {
        let one = least_of(&several(1, of), Some(MINE), bytes_of);
        let ten = least_of(&several(10, of), Some(MINE), bytes_of);
        assert!(ten < one + one / 2, "{one} {ten}");
    }
    // many rows with many tags: a row's are given back before the next
    let tags: String = (0..1_000).map(|n| format!("{n:x},")).collect();
    let rows = |n| {
        many(n, |id| {
            row(id, "Withdrawal", "-1").replace(",,", &format!(",\"{tags}\","))
        })
    };
    let first = r#"{"deposits":true}"#;
    let (one, many) = (rows(1), rows(200));
    let more = least_bytes(&many, first) - least_bytes(&one, first);
    assert!(more < 3 * (size(&many) - size(&one)), "{more}");
}

#[test]
fn a_tag_is_counted_while_its_row_is_read_and_among_the_names() {
    // 1,200 tags of 100 characters, all different or all one, in cells of one length
    let of = |own: bool| {
        let tags: String = (0..1_200)
            .map(|n| format!("{:0100},", if own { n } else { 0 }))
            .collect();
        many(1, |id| {
            row(id, "Withdrawal", "-1").replace(",,", &format!(",\"{tags}\","))
        })
    };
    let first = r#"{"deposits":true}"#;
    let more = least_bytes(&of(true), first) - least_bytes(&of(false), first);
    assert_eq!(more, 1_199 * 600);
}

#[test]
fn each_cell_of_the_header_row_is_counted() {
    let row = row(1, "Withdrawal", "-1");
    let text = format!(
        "{}{}\n{row}",
        HEAD.trim_end_matches('\n'),
        ",".repeat(20_000)
    );
    let got = least_cells(&text);
    assert!(got >= 40_000, "{got}");
}

#[test]
fn a_long_cell_is_counted_with_the_copies_made_of_it() {
    let long = "x".repeat(100_000);
    let first = r#"{"deposits":true}"#;
    // the key's ids and the type; the names offered; what a payment is made of
    for (kind, from, to, choose, times) in [
        ("Transfer", "1,1,", format!("1,{long},"), first, 4),
        ("Withdrawal", ",Health", format!(",{long}"), first, 4),
        ("Withdrawal", ",Visit,", format!(",{long},"), MINE, 8),
    ] {
        let text = format!("{HEAD}{}", row(1, kind, "-1").replacen(from, &to, 1));
        let got = least_bytes(&text, choose);
        assert!(got >= times * 100_000 + 50_000, "{from}: {got}");
    }
}

#[test]
fn each_row_is_counted_against_the_most_there_may_be() {
    let limits = |rows| Limits {
        rows,
        ..Limits::default()
    };
    let text = rows_of(0, 4);
    assert!(over(&text, MINE, limits(3)));
    assert!(!over(&text, MINE, limits(4)));
}

#[test]
fn what_is_said_and_listed_of_many_files_is_counted() {
    // each file that isn't an export is said, by its name twice
    let name = "n".repeat(200);
    let others = |n: u32| {
        let mut of: Vec<(String, String)> = (0..n)
            .map(|i| (format!("{name}{i:05}.pdf"), String::new()))
            .collect();
        of.push(("ff.csv".to_owned(), HEAD.to_owned()));
        of
    };
    let got = least_of(&others(1_000), Some(MINE), bytes_of);
    assert!(got >= 1_000 * 450, "{got}");
    // each export read is kept by its name
    let long: Vec<(String, String)> = (0..1_000)
        .map(|i| (format!("{}{i:05}.csv", "n".repeat(1_000)), HEAD.to_owned()))
        .collect();
    let got = least_of(&long, Some(MINE), bytes_of);
    assert!(got >= 1_000 * 1_000, "{got}");
    // each currency what is chosen is in
    let paid = |own: bool| {
        several(2_000, move |i| {
            let code = |n: u32| char::from(b'A' + u8::try_from(n % 26).unwrap_or_default());
            let n = if own { i } else { 0 };
            let code: String = [code(n / 676), code(n / 26), code(n)].iter().collect();
            format!("{HEAD}{}", row(i, "Withdrawal", "-1").replace("USD", &code))
        })
    };
    let more =
        least_of(&paid(true), Some(MINE), bytes_of) - least_of(&paid(false), Some(MINE), bytes_of);
    assert!(more >= 2_000 * 80, "{more}");
}

#[test]
fn other_files_are_said_in_the_order_of_their_paths() {
    let other = b"Date,Payee,Amount\n";
    let of = files(&[
        ("z.pdf", other),
        ("ff.csv", HEAD.as_bytes()),
        ("b.csv", other),
    ]);
    let got = parse(&of, None, Limits::default()).ok();
    let not_read = |rel: &str| Warning::NotRead {
        text: format!("Not read: {rel} isn't a Firefly III transactions export."),
        file: rel.to_owned(),
        why: false,
    };
    let got = got.map(|r| r.warnings == [not_read("b.csv"), not_read("z.pdf")]);
    assert_eq!(got, Some(true));
}

fn many(n: u32, row: impl Fn(u32) -> String) -> String {
    let mut text = HEAD.to_owned();
    (0..n).for_each(|id| text.push_str(&row(id)));
    text
}

fn size(text: &str) -> u64 {
    u64::try_from(text.len()).unwrap_or(u64::MAX)
}

#[test]
fn what_stays_of_each_row_is_counted() {
    let none = r#"{"deposits":true}"#;
    // a key for each row, whether or not it is paid
    let text = many(10_000, |id| {
        format!("{id},,Transfer,,-1,2026-03-02,,,,,,\n")
    });
    let got = least_bytes(&text, none);
    assert!(got >= size(&text) + 10_000 * 100, "{got}");
    // each date that isn't on the calendar: the rows are short, so that what is held of them stands over the file
    let text = many(5_000, |_| "1,1,,,,2026-02-30,,,,,,\n".to_owned());
    let got = least_bytes(&text, none);
    assert!(got >= size(&text) + 5_000 * 55, "{got}");
    // each currency, while the file's own is looked for: a code in capitals can take three times its room
    let text = many(1_000, |id| {
        let code = "\u{390}".repeat(500);
        format!("{id},,Transfer,{code}{id},x,2026-03-02,,,,,,\n")
    });
    let got = least_bytes(&text, none);
    assert!(got >= size(&text) * 7 / 2, "{got}");
    // the tags of one row, beside the names they are counted under
    let tags: String = (0..20_000).map(|n| format!("{n:x},")).collect();
    let text = many(1, |id| {
        row(id, "Withdrawal", "-1").replace(",,", &format!(",\"{tags}\","))
    });
    let got = least_bytes(&text, none);
    assert!(got >= 20_000 * 340, "{got}");
}

#[test]
fn each_payment_is_counted_in_the_answer_and_while_it_is_put_in_order() {
    let paid = |payee: &str| {
        many(2_000, |id| {
            row(id, "Withdrawal", "-1").replace("Lakeside Clinic", payee)
        })
    };
    let (short, long) = (paid("A"), paid(&"a".repeat(200)));
    let more = least_bytes(&long, MINE) - least_bytes(&short, MINE);
    // in the text, in the answer and in what it is put in order by
    assert!(more >= size(&long) - size(&short) + 2_000 * 350, "{more}");
    // the list of payments grows past its room, and both are held while it does
    let of = |n| least_bytes(&many(n, |id| row(id, "Withdrawal", "-1")), MINE);
    let more = of(2_049) - of(2_048);
    assert!(more >= 100_000, "{more}");
}

#[test]
fn the_first_of_two_columns_of_one_name_is_read() {
    let text = format!(
        "{},Category,AMOUNT\n{},Rent,-9\n",
        HEAD.trim_end_matches('\n'),
        row(1, "Withdrawal", "-1").trim_end_matches('\n')
    );
    let got = read(&text, Some(MINE)).map(|r| amounts(&r));
    assert_eq!(got, Some(vec![1.0]));
}

#[test]
fn a_choice_of_nothing_at_all_is_a_first_read() {
    let text = format!("{HEAD}{}", row(1, "Withdrawal", "-1"));
    let got = read(&text, Some("null"));
    let got = got.map(|r| (payments(&r).len(), r.choice.is_none()));
    assert_eq!(got, Some((0, true)));
}

#[test]
fn any_bytes_are_answered() {
    let whole = format!(
        "{HEAD}{}{}",
        row(1, "Withdrawal", "-1"),
        row(2, "Deposit", "2")
    )
    .into_bytes();
    for at in 0..whole.len() {
        for byte in [b'"', b',', b'\n', b'\r', 0, 0xff] {
            let mut bytes = whole.clone();
            if let Some(b) = bytes.get_mut(at) {
                *b = byte;
            }
            let files = files(&[("ff.csv", &bytes)]);
            for choose in [None, Some(MINE), Some("[1]"), Some("{}")] {
                let got = parse(&files, choose, Limits::default());
                assert_ne!(got.err(), Some(Stop::Unreadable));
            }
        }
    }
}
