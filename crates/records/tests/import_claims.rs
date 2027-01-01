//! The insurer claims importers and the rules claims share, against what 0.4.2 gives
//! (`python3 tools/pycompat_data.py claims`)

mod keyed_table;

use std::collections::BTreeSet;
use std::sync::Arc;
use std::time::{Duration, Instant};

use keyed_table::{gave, list, read, text};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Style, Value, py_str, write};
use pycompat::text::{capitalize, title};
use records::Edition;
use records::import::claims::shared::{
    Claims, Cost, Row, care_category, code_category, code_start, currency_said, deductible,
    is_facility, negatives, nice_drug, stage, sum, too_large_left_out, voided, voided_as_zero,
};
use records::import::claims::{bcbs, uhc};
use records::import::{
    Ask, Budget, Data, Files, Importer, Limits, Open, OpenError, Read, Stop, Warning,
};

const TABLE: &str = include_str!("data/claims.tsv");

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).map_err(|_| OpenError::Unreadable)?;
        let rest = self.0.get(from..).unwrap_or_default();
        let n = rest.len().min(buf.len());
        if let (Some(to), Some(from)) = (buf.get_mut(..n), rest.get(..n)) {
            to.copy_from_slice(from);
        }
        Ok(n)
    }
}

fn files<S: AsRef<str>>(of: &[(S, S)]) -> Files {
    let each = of.iter().map(|(rel, text)| {
        let bytes: Arc<dyn Open> = Arc::new(Bytes(text.as_ref().as_bytes().to_vec()));
        (rel.as_ref().to_owned(), bytes)
    });
    Files::new(each.collect())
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

fn parse(importer: &Importer, files: &Files, a: &Ask) -> Result<Read, Stop> {
    (importer.parse)(files, a, &mut Budget::new(Limits::default()))
}

fn json(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

fn string(s: &str) -> Value {
    gave(s.to_owned()).unwrap_or(Value::Null)
}

fn strings(of: &[&str]) -> Value {
    Value::Array(of.iter().map(|s| string(s)).collect())
}

fn warning(w: &Warning) -> Value {
    match w {
        Warning::Plain(text) => strings(&["plain", text]),
        Warning::Check(text) => strings(&["check", text]),
        Warning::NotRead { text, file, .. } => strings(&["notread", text, file]),
        Warning::LeftOut { text, .. } => strings(&["left out", text]),
    }
}

fn said(warnings: &[Warning]) -> Vec<String> {
    warnings
        .iter()
        .map(|w| json(&warning(w)))
        .collect::<Vec<_>>()
}

/// [score, reads, answer] as the table has it, each as JSON; none where the row or the call is no such thing
fn answered(importer: &Importer, insurer: &Value, uploaded: &Value) -> Option<[String; 3]> {
    let Value::Object(uploaded) = uploaded else {
        return None;
    };
    let pairs: Option<Vec<(&str, &str)>> = uploaded
        .iter()
        .map(|(rel, v)| Some((rel.as_str(), text(v)?)))
        .collect();
    let files = files(&pairs?);
    let mut a = ask();
    a.org = text(insurer).map(str::to_owned);
    let mut b = Budget::new(Limits::default());
    let score = (importer.detect)(&files, &a, &mut b).ok()?;
    let mut reads = (importer.reads?)(&files, &a, &mut b).ok()?;
    reads.sort();
    let reads = Value::Array(reads.into_iter().map(Value::Str).collect());
    let answer = match parse(importer, &files, &a) {
        Ok(out) => {
            let Data::Value(data) = &out.data else {
                return None;
            };
            let mut took = out.took.clone();
            took.sort();
            let pairs = [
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
            Value::Object(pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
        }
        Err(Stop::Refused(refusal)) => {
            let words = refusal.said(Edition::Server);
            if words.starts_with("A part of a claim") {
                string("crash")
            } else {
                let pair = ("refused".to_owned(), Value::Str(words));
                Value::Object([pair].into_iter().collect())
            }
        }
        Err(Stop::Unreadable) => return None,
    };
    Some([json(&Value::Float(score)), json(&reads), json(&answer)])
}

/// The rows of `name`, as (arguments, what Python gave)
fn rows(name: &str) -> Vec<(Vec<Value>, Value)> {
    let found: Vec<_> = TABLE
        .lines()
        .filter_map(|line| {
            let mut columns = line.split('\t');
            if columns.next() != Some(name) {
                return None;
            }
            let args = match read(columns.next()?)? {
                Value::Array(args) => args,
                _ => return None,
            };
            Some((args, read(columns.next()?)?))
        })
        .collect();
    assert!(!found.is_empty(), "{name}");
    found
}

fn recorded(name: &str, importer: &Importer, count: usize) {
    let found = rows(name);
    assert_eq!(found.len(), count);
    let mut differ = Vec::new();
    for (at, (args, expected)) in found.iter().enumerate() {
        let got = match args.as_slice() {
            [insurer, uploaded] => answered(importer, insurer, uploaded),
            _ => None,
        };
        let expected = list(expected).and_then(|e| match e {
            [a, b, c] => Some([json(a), json(b), json(c)]),
            _ => None,
        });
        if got.is_none() || got != expected {
            differ.push((at, got, expected));
        }
    }
    assert!(
        differ.is_empty(),
        "{} differ, the first: {:?}",
        differ.len(),
        differ.first()
    );
}

#[test]
fn recorded_uhc() {
    recorded("uhc", &uhc::IMPORTER, 131);
}

#[test]
fn recorded_bcbs() {
    recorded("bcbs", &bcbs::IMPORTER, 131);
}

fn check(name: &str, count: usize, call: impl Fn(&[Value]) -> Value) {
    keyed_table::check(TABLE, name, count, |args| Some(Some(call(args))));
}

fn float(v: &Value) -> Option<f64> {
    match v {
        Value::Float(x) => Some(*x),
        _ => None,
    }
}

fn count(v: &Value) -> u64 {
    match v {
        Value::Int(Int::Small(n)) => u64::try_from(*n).unwrap_or(u64::MAX),
        _ => u64::MAX,
    }
}

fn whole(n: u8) -> Value {
    Value::Int(Int::Small(i64::from(n)))
}

fn pairs(v: &Value) -> Option<Vec<(String, String)>> {
    list(v)?
        .iter()
        .map(|p| match list(p)? {
            [from, to] => Some((text(from)?.to_owned(), text(to)?.to_owned())),
            _ => None,
        })
        .collect()
}

fn text_of(v: &Value) -> &str {
    text(v).unwrap_or_default()
}

fn or_crash(said: Option<Value>) -> Value {
    said.unwrap_or_else(|| string("crash"))
}

/// The rows of a call's table as (day, billed, owe)
fn taken(v: &Value) -> Vec<(&str, Option<f64>, Option<f64>)> {
    let rows = list(v).unwrap_or_default().iter();
    rows.filter_map(|r| match list(r)? {
        [day, billed, owe] => Some((text_of(day), float(billed), float(owe))),
        _ => None,
    })
    .collect()
}

#[test]
fn shared_rules_match_python() {
    check("stage", 57, |a| match a {
        [status] => whole(stage(status)),
        _ => Value::Null,
    });
    check("category", 300, |a| match a {
        [code, desc] => string(code_category(text_of(code), text_of(desc))),
        _ => Value::Null,
    });
    check("care", 200, |a| match a {
        [kind, title, lines, provider, date, stays] => {
            let said = care_category(
                text_of(kind),
                title,
                list(lines).unwrap_or_default(),
                provider,
                text_of(date),
                &pairs(stays).unwrap_or_default(),
            );
            or_crash(said.ok().map(string))
        }
        _ => Value::Null,
    });
    check("facility", 200, |a| match a {
        [lines] => or_crash(
            is_facility(list(lines).unwrap_or_default())
                .ok()
                .map(Value::Bool),
        ),
        _ => Value::Null,
    });
    check("drug", 269, |a| match a {
        [name] => string(&nice_drug(text_of(name))),
        _ => Value::Null,
    });
    check("voided", 300, |a| match a {
        [status, day, billed, owe, rows] => {
            let back = negatives(taken(rows));
            let (billed, owe) = (float(billed), float(owe));
            Value::Bool(voided(status, text_of(day), billed, owe, &back))
        }
        _ => Value::Null,
    });
    check("title", 502, |a| match a {
        [said] => strings(&[&title(text_of(said)), &capitalize(text_of(said))]),
        _ => Value::Null,
    });
}

/// A row of [file, day, status, billed, paid, share, words, code, denied]
fn settled_row(v: &Value) -> Option<(&str, Row)> {
    let [file, values @ ..] = list(v)? else {
        return None;
    };
    let [t, status, billed, paid, owe, desc, code, denied] = values else {
        return None;
    };
    let row = Row {
        t: text(t)?.to_owned(),
        status: string(text(status)?),
        billed: float(billed),
        paid: float(paid),
        owe: float(owe),
        desc: text(desc)?.to_owned(),
        code: text(code)?.to_owned(),
        denied: matches!(denied, Value::Bool(true)),
        written: py_str(&Value::Array(values.to_vec())),
    };
    Some((text(file)?, row))
}

#[test]
fn rows_that_are_lines_are_settled_as_python_settles_them() {
    check("settled", 402, |a| {
        let rows: Option<Vec<(&str, Row)>> = a
            .first()
            .and_then(list)
            .unwrap_or_default()
            .iter()
            .map(settled_row)
            .collect();
        let rows = rows.unwrap_or_default();
        let came: Vec<(&str, &Row)> = rows.iter().map(|(file, row)| (*file, row)).collect();
        let mut claims = Claims::new("uhc", ("entry", "entries"));
        claims.over(&came);
        let mut b = Budget::new(Limits::default());
        let kept = claims.settled(&came, false, &mut b).unwrap_or_default();
        let kept = kept
            .into_iter()
            .map(|at| Value::Int(Int::Small(i64::try_from(at).unwrap_or(-1))));
        Value::Array(vec![
            Value::Array(kept.collect()),
            Value::Array(
                claims
                    .left_out()
                    .iter()
                    .map(|w| match w {
                        Warning::Plain(text) => strings(&["plain", text]),
                        Warning::Check(text) => strings(&["check", text]),
                        _ => Value::Null,
                    })
                    .collect(),
            ),
        ])
    });
}

#[test]
fn the_notes_are_pythons() {
    let words = |w: Warning| match w {
        Warning::Plain(text) | Warning::Check(text) => string(&text),
        _ => Value::Null,
    };
    check("voided_note", 3, |a| {
        words(voided_as_zero(a.first().map_or(0, count)))
    });
    check("too_large", 3, |a| {
        words(too_large_left_out(a.first().map_or(0, count)))
    });
}

#[test]
fn another_currency_is_said() {
    check("currency", 8, |a| {
        let codes: BTreeSet<String> = a
            .first()
            .and_then(list)
            .unwrap_or_default()
            .iter()
            .map(|c| text_of(c).to_owned())
            .collect();
        match currency_said(&codes) {
            Some(Warning::Check(text)) => Value::Str(text),
            Some(_) => string("not a check"),
            None => Value::Null,
        }
    });
}

fn uhc_of(claims: &str) -> Option<Read> {
    let export = format!("{{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{claims}]}}");
    let files = files(&[("claims.json", export.as_str())]);
    parse(&uhc::IMPORTER, &files, &ask()).ok()
}

fn claim(id: &str, status: &str, billed: &str) -> String {
    format!(
        "{{\"claimId\":\"{id}\",\"serviceDate\":\"2026-01-05\",\"claimStatus\":\"{status}\",\
         \"balance\":{{\"totalBilledAmount\":{billed},\"patientResponsibility\":{billed}}}}}"
    )
}

fn costs(read: &Read) -> String {
    match &read.data {
        Data::Value(Value::Object(data)) => data.get("costs").map(json).unwrap_or_default(),
        _ => String::new(),
    }
}

#[test]
fn voided_is_not_counted() {
    let read = uhc_of(&claim("A", "Voided", "40")).unwrap();
    assert!(costs(&read).contains("\"billed\":0.0,\"paid\":0.0,\"owe\":0.0"));
    assert_eq!(
        said(&read.warnings),
        ["[\"plain\",\"1 claim the insurer marked voided or cancelled is counted as $0.\"]"]
    );
}

#[test]
fn negatives_are_said() {
    // the file takes the voided claim's amounts back itself, so they stay, and both are said as written
    let read =
        uhc_of(&[claim("A", "Voided", "40"), claim("B", "Processed", "-40")].join(",")).unwrap();
    assert!(costs(&read).contains("\"billed\":40.0"));
    assert!(costs(&read).contains("\"billed\":-40.0"));
    assert!(read.warnings.is_empty());
}

#[test]
fn an_amount_over_a_trillion_is_left_out() {
    let read = uhc_of(&claim("A", "Processed", "1000000000001")).unwrap();
    assert!(costs(&read).contains("\"billed\":null,\"paid\":0.0,\"owe\":null"));
    assert_eq!(
        said(&read.warnings),
        [
            "[\"plain\",\"Left out 2 amounts too large to be one (over $1,000,000,000,000): they are shown as not \
          given.\"]"
        ]
    );
}

#[test]
fn ten_thousand_rows_of_one_number() {
    let row = |at: usize| Row {
        t: "2026-01-05".to_owned(),
        status: string(if at.is_multiple_of(7) {
            "Voided"
        } else {
            "Processed"
        }),
        billed: Some(f64::from(u32::try_from(at % 5000).unwrap())),
        paid: Some(0.0),
        owe: Some(1.0),
        desc: String::new(),
        code: String::new(),
        denied: false,
        written: at.to_string(),
    };
    let made: Vec<Row> = (0..10_000).map(row).collect();
    // two files of half each, then a file for each row
    let names: Vec<String> = (0..made.len()).map(|at| format!("{at}.json")).collect();
    for own in [false, true] {
        let came: Vec<(&str, &Row)> = made
            .iter()
            .enumerate()
            .map(|(at, r)| {
                (
                    names.get(if own { at } else { at % 2 }).unwrap().as_str(),
                    r,
                )
            })
            .collect();
        let start = Instant::now();
        let mut claims = Claims::new("uhc", ("entry", "entries"));
        claims.over(&came);
        let mut b = Budget::new(Limits::default());
        let kept = claims.settled(&came, false, &mut b).unwrap();
        assert!(!kept.is_empty());
        assert!(
            start.elapsed() < Duration::from_secs(10),
            "{:?}",
            start.elapsed()
        );
    }
}

#[test]
fn lines_shared_by_many_claims_stop_at_the_budget() {
    let claims: Vec<String> = (0..2000)
        .map(|n| format!("{{\"claimId\":{n},\"claimKey\":\"k\",\"serviceDate\":\"2026-01-05\"}}"))
        .collect();
    let line = "{\"serviceAdjudication\":{\"chargedAmount\":1}}";
    let lines = vec![line; 2000].join(",");
    let export = format!(
        "{{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{}],\"details\":{{\"k\":{{\"x\":\
         {{\"healthCareClaimDetails\":{{\"serviceLines\":[{lines}]}}}}}}}}}}",
        claims.join(",")
    );
    let files = files(&[("claims.json", export.as_str())]);
    let limits = Limits {
        answer_bytes: 4 * 1024 * 1024,
        ..Limits::default()
    };
    let mut b = Budget::new(limits);
    let out = (uhc::IMPORTER.parse)(&files, &ask(), &mut b);
    assert!(matches!(
        out,
        Err(Stop::Refused(records::import::Refusal::OverLimit))
    ));
}

#[test]
fn a_line_deductible_is_added_to_the_cent() {
    let lines = "{\"serviceAdjudication\":{\"deductible\":0.1}},{\"serviceAdjudication\":{\"deductible\":0.2}}";
    let read = within(&sharing(1, "RX", lines), Limits::default()).unwrap();
    assert!(costs(&read).contains("\"ded\":0.3,") || costs(&read).contains("\"ded\":0.3}"));
}

#[test]
fn the_deductible_is_the_first_name_in_order() {
    let names = [
        "deductible",
        "deductibleAmount",
        "appliedToDeductible",
        "amountAppliedToDeductible",
        "memberDeductible",
        "memberDeductibleAmount",
        "deductibleApplied",
    ];
    for from in 0..names.len() {
        let pairs = names.iter().enumerate().skip(from).rev();
        let place = Value::Object(
            pairs
                .map(|(at, name)| ((*name).to_owned(), Value::Int(Int::Small(at as i64 + 1))))
                .collect(),
        );
        assert_eq!(deductible(&[&place]), Some(from as f64 + 1.0));
    }
}

#[test]
fn a_denied_mark_tells_two_files_rows_apart() {
    let export = |denied: bool| {
        format!(
            "{{\"details\":{{\"a\":{{\"claimId\":1,\"serviceFromDate\":\"2026-01-05\",\"isClaimDenied\":{denied},\
             \"memberPayableAmount\":1,\"billedChargeAmount\":2}}}}}}"
        )
    };
    let (one, other) = (export(false), export(true));
    let files = files(&[("claims.json", one.as_str()), ("b.json", other.as_str())]);
    let read = parse(&bcbs::IMPORTER, &files, &ask()).unwrap();
    assert!(
        said(&read.warnings)
            .iter()
            .any(|w| w.contains("1 claim number has other amounts"))
    );
}

#[test]
fn a_decided_row_takes_out_a_pending_one_with_no_amount() {
    let row = |status: &str, billed: f64| Row {
        t: "2026-01-05".to_owned(),
        status: string(status),
        billed: Some(billed),
        paid: Some(0.0),
        owe: Some(0.0),
        desc: String::new(),
        code: String::new(),
        denied: false,
        written: status.to_owned(),
    };
    let (pending, paid) = (row("Pending", 0.0), row("Paid", 50.0));
    let came = [("a", &pending), ("b", &paid)];
    let mut claims = Claims::new("uhc", ("entry", "entries"));
    claims.over(&came);
    let mut b = Budget::new(Limits::default());
    assert_eq!(claims.settled(&came, false, &mut b), Ok(vec![1]));
}

#[test]
fn an_export_is_recognised_by_its_first_64_kb() {
    for (space, known) in [(60_000, true), (70_000, false)] {
        let export = format!(
            "{{{}\"claimKey\":0,\"healthPlanPays\":0,\"list\":[]}}",
            " ".repeat(space)
        );
        let files = files(&[("claims.json", export.as_str())]);
        let mut b = Budget::new(Limits::default());
        let score = (uhc::IMPORTER.detect)(&files, &ask(), &mut b).unwrap();
        assert_eq!(score > 0.0, known, "{space}");
    }
}

#[test]
fn a_costs_row_is_counted_in_the_answer() {
    let limits = Limits {
        answer_bytes: 100,
        ..Limits::default()
    };
    let title = string("t");
    let cost = Cost {
        id: 1,
        date: "2026-01-05",
        insurer: "Northfield",
        billed: Some(1.0),
        paid: Some(0.0),
        owe: Some(1.0),
        status: &title,
        kind: "medical",
        category: "Other medical",
        provider: "",
        title: &title,
        ded: None,
    };
    let mut claims = Claims::new("uhc", ("entry", "entries"));
    let out = claims.cost(cost, &mut Budget::new(limits));
    assert!(matches!(
        out,
        Err(Stop::Refused(records::import::Refusal::OverLimit))
    ));
}

#[test]
fn a_part_not_written_as_a_claim_is_refused_without_its_text() {
    let export =
        "{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{\"claimKey\":[\"private words\"]}]}";
    let files = files(&[("claims.json", export)]);
    let stop = parse(&uhc::IMPORTER, &files, &ask()).unwrap_err();
    assert!(!format!("{stop:?}").contains("private"));
    let Stop::Refused(refusal) = stop else {
        panic!("not refused")
    };
    assert!(!refusal.said(Edition::Server).contains("private"));
}

#[test]
fn any_bytes_are_answered() {
    let seed = "{\"claimKey\":0,\"healthPlanPays\":1,\"details\":{\"d\":{\"claimId\":1,\"serviceFromDate\":\"2026-01-05\",\
                \"memberPayableAmount\":1,\"billedChargeAmount\":2}},\"list\":[{\"claimId\":1,\"serviceDate\":\"2026-01-05\"}]}";
    let put = [
        '[', ']', '{', '}', '"', ':', ',', '0', 'n', '\u{e9}', ' ', '-', '9',
    ];
    let mut state: u64 = 7;
    let mut next = |below: usize| {
        state = state
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1);
        usize::try_from(state >> 33).unwrap_or_default() % below
    };
    for _ in 0..3000 {
        let mut made: Vec<char> = seed.chars().collect();
        for _ in 0..=next(4) {
            let at = next(made.len());
            match next(3) {
                0 => {
                    made.remove(at);
                }
                1 => made.insert(at, put.get(next(put.len())).copied().unwrap_or(' ')),
                _ => {
                    if let Some(c) = made.get_mut(at) {
                        *c = put.get(next(put.len())).copied().unwrap_or(' ');
                    }
                }
            }
        }
        let made: String = made.into_iter().collect();
        let files = files(&[("claims.json", made.as_str())]);
        for importer in [&uhc::IMPORTER, &bcbs::IMPORTER] {
            let mut b = Budget::new(Limits::default());
            drop((importer.detect)(&files, &ask(), &mut b));
            drop((importer.parse)(&files, &ask(), &mut b));
        }
    }
}

/// An export of `claims` claims of `kind` that share one detail of the lines given
fn sharing(claims: usize, kind: &str, lines: &str) -> String {
    let claims: Vec<String> = (0..claims)
        .map(|n| format!("{{\"claimId\":{n},\"claimKey\":\"k\",\"serviceDate\":\"2026-01-05\",\"claimType\":\"{kind}\"}}"))
        .collect();
    format!(
        "{{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{}],\"details\":{{\"k\":{{\"x\":\
         {{\"healthCareClaimDetails\":{{\"serviceLines\":[{lines}]}}}}}}}}}}",
        claims.join(",")
    )
}

fn within(export: &str, limits: Limits) -> Result<Read, Stop> {
    let files = files(&[("claims.json", export)]);
    (uhc::IMPORTER.parse)(&files, &ask(), &mut Budget::new(limits))
}

fn over_limit(out: Result<Read, Stop>) -> bool {
    matches!(out, Err(Stop::Refused(records::import::Refusal::OverLimit)))
}

#[test]
fn the_deductible_of_a_shared_detail_is_looked_for_once() {
    let line = "{\"serviceAdjudication\":{\"deductible\":1}}";
    let export = sharing(7400, "RX", &vec![line; 7000].join(","));
    let limits = Limits {
        cells: 100_000,
        ..Limits::default()
    };
    let read = within(&export, limits).unwrap();
    assert_eq!(costs(&read).matches("\"ded\":7000.0").count(), 7400);

    let long = "1".repeat(100_000);
    for part in ["deductible", "deductibleAmount"] {
        let line = format!("{{\"serviceAdjudication\":{{\"{part}\":\"x{long}\"}}}}");
        let read = within(&sharing(2000, "RX", &line), limits).unwrap();
        // a text that can't be read as an amount is $0
        assert_eq!(costs(&read).matches("\"ded\":0.0").count(), 2000);
    }
}

#[test]
fn each_files_detail_gives_its_own_claims_deductible() {
    let export = |id: u8| {
        format!(
            "{{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{{\"claimId\":{id},\"claimKey\":\"k\",\"claimType\":\"RX\",\
             \"serviceDate\":\"2026-01-05\"}}],\"details\":{{\"k\":{{\"x\":{{\"healthCareClaimDetails\":{{\"serviceLines\":\
             [{{\"serviceAdjudication\":{{\"deductible\":{id}}}}}]}}}}}}}}}}"
        )
    };
    let (one, two) = (export(1), export(2));
    let files = files(&[("claims.json", one.as_str()), ("b.json", two.as_str())]);
    let read = parse(&uhc::IMPORTER, &files, &ask()).unwrap();
    assert!(costs(&read).contains("\"ded\":1.0"));
    assert!(costs(&read).contains("\"ded\":2.0"));
}

#[test]
fn a_code_shared_by_many_claims_is_counted_for_each() {
    let code = format!("97{}", "a".repeat(100_000));
    let line = format!("{{\"procedures\":[{{\"code\":\"{code}\",\"description\":\"x\"}}]}}");
    let export = sharing(2000, "M", &line);
    let limits = Limits {
        answer_bytes: 50 * 1024 * 1024,
        ..Limits::default()
    };
    assert_eq!(code_start(&code, 5), "97AAA");
    assert!(over_limit(within(&export, limits)));
    let read = within(&export, Limits::default()).unwrap();
    assert_eq!(costs(&read).matches("Physical therapy").count(), 2000);
}

#[test]
fn floats_are_added_as_python_adds_them() {
    assert_eq!(sum([0.1; 10]).to_bits(), 1.0_f64.to_bits());
    assert_eq!(sum([1.0, 1e100, 1.0, -1e100]).to_bits(), 2.0_f64.to_bits());
}

#[test]
fn every_way_of_writing_pending_is_pending() {
    let ways = [
        "pend",
        "pending",
        "pended",
        "processing",
        "inprocess",
        "in process",
        "in-process",
        "inprogress",
        "in progress",
        "in-progress",
        "inreview",
        "in review",
        "in-review",
        "under review",
        "received",
        "submitted",
        "open",
        "not processed",
        "not yet processed",
    ];
    for way in ways {
        assert_eq!(stage(&string(way)), 0, "{way}");
        assert_eq!(stage(&string(&format!("{way}s"))), 1, "{way}s");
    }
}

#[test]
fn a_title_is_a_line_under_seventy_characters() {
    for (length, titled) in [(69, true), (70, false)] {
        let words = "w".repeat(length);
        let export = format!(
            "{{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{{\"claimKey\":\"k\",\"serviceDate\":\"2026-01-05\",\
             \"providerName\":\"ward\"}}],\"details\":{{\"k\":{{\"x\":{{\"healthCareClaimDetails\":\
             {{\"serviceLines\":[{{\"providedServiceInfo\":{{\"description\":\"{words}\"}}}}]}}}}}}}}}}"
        );
        let files = files(&[("claims.json", export.as_str())]);
        let read = parse(&uhc::IMPORTER, &files, &ask()).unwrap();
        let title = if titled { words.as_str() } else { "Ward" };
        assert!(costs(&read).contains(&format!("\"title\":\"{title}\"")));
    }
}

#[test]
fn one_sign_of_an_export_is_not_enough() {
    let files = files(&[("claims.json", "{\"details\":{},\"serviceFromDate\":1}")]);
    let mut b = Budget::new(Limits::default());
    let score = (bcbs::IMPORTER.detect)(&files, &ask(), &mut b).unwrap();
    assert_eq!(score.to_bits(), 0.0_f64.to_bits());
}

#[test]
fn a_file_too_large_for_the_upload_refuses_it_whole() {
    let export = "{\"claimKey\":0,\"healthPlanPays\":0,\"list\":[{\"claimId\":1,\"serviceDate\":\"2026-01-05\"}]}";
    let second = format!("{export}{}", " ".repeat(2000));
    let files = files(&[("claims.json", export), ("z.json", second.as_str())]);
    let limits = Limits {
        json_estimate: 3000,
        ..Limits::default()
    };
    let out = (uhc::IMPORTER.parse)(&files, &ask(), &mut Budget::new(limits));
    let Err(Stop::Refused(refusal)) = out else {
        panic!("not refused")
    };
    assert!(
        refusal
            .said(Edition::Server)
            .starts_with("z.json would take")
    );
}

/// A file that is there and can't be read
struct Locked;

impl Open for Locked {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_cannot_be_read_stops_a_phone_and_scores_nothing_on_a_server() {
    let locked: Arc<dyn Open> = Arc::new(Locked);
    let files = Files::new(vec![("claims.json".to_owned(), locked)]);
    let mut b = Budget::new(Limits::default());
    let score = (uhc::IMPORTER.detect)(&files, &ask(), &mut b);
    assert_eq!(score, Ok(0.0));
    assert_eq!(
        parse(&uhc::IMPORTER, &files, &ask()).unwrap_err(),
        Stop::Unreadable
    );
    let mut phone = ask();
    phone.edition = Edition::Phone;
    let score = (uhc::IMPORTER.detect)(&files, &phone, &mut b);
    assert_eq!(score, Err(Stop::Unreadable));
}
