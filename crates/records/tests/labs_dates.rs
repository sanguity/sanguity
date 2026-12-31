//! How a spreadsheet's dates read: against what Python wrote (`python3 tools/pycompat_data.py lab_date`), a few cases by
//! hand, the hand-written scanners against 0.4.2's patterns on generated text, and text of great length.

use std::borrow::Cow;
use std::collections::BTreeMap;

use proptest::prelude::*;
use pycompat::json::{Int, Options, Value, read};
use pycompat::re::{Flags, Match, Regex};
use records::import::{Answers, Question};
use records::labs::dates::{
    DateParts, DayMonth, Order, Reads, date_order, date_parts, either_way, guessed_date,
    read_dates, timestamp,
};

const TABLE: &str = include_str!("data/lab_date.tsv");

use DayMonth::{DayFirst, MonthFirst};

// Reading the table. A helper gives None for a line that isn't as the table's maker writes one.

fn parsed(json: &str) -> Option<Value> {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    Some(read(json, &options).ok()?.value)
}

/// The fields after the first of every line of a kind
fn rows(kind: &str) -> Vec<Vec<Value>> {
    let tag = format!("\"{kind}\"");
    TABLE
        .lines()
        .map(|line| line.split('\t').collect::<Vec<_>>())
        .filter(|fields| fields.first() == Some(&tag.as_str()))
        .map(|fields| fields.into_iter().skip(1).filter_map(parsed).collect())
        .collect()
}

fn text(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn items(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn texts(v: &Value) -> Option<Vec<&str>> {
    items(v)?.iter().map(text).collect()
}

fn number(v: &Value) -> Option<u32> {
    match v {
        Value::Int(Int::Small(n)) => u32::try_from(*n).ok(),
        _ => None,
    }
}

fn truth(v: &Value) -> Option<bool> {
    match v {
        Value::Bool(b) => Some(*b),
        _ => None,
    }
}

fn sep(v: &Value) -> Option<char> {
    text(v)?.chars().next()
}

fn seps(v: &Value) -> Option<Vec<char>> {
    items(v)?.iter().map(sep).collect()
}

fn order(v: &Value) -> Option<Order> {
    let Value::Object(map) = v else { return None };
    map.iter()
        .map(|(k, v)| {
            let reads = match v {
                Value::Null => Reads::Unclear,
                v if truth(v)? => Reads::As(DayFirst),
                _ => Reads::As(MonthFirst),
            };
            Some((k.chars().next()?, reads))
        })
        .collect()
}

/// null is no choice
fn day_month(v: &Value) -> Option<Option<DayMonth>> {
    match v {
        Value::Null => Some(None),
        v => match text(v)? {
            "day first" => Some(Some(DayFirst)),
            "month first" => Some(Some(MonthFirst)),
            _ => None,
        },
    }
}

fn wanted(v: &Value) -> Option<Option<DateParts<'_>>> {
    if *v == Value::Null {
        return Some(None);
    }
    Some(Some(match items(v)? {
        [kind, year, month, day, time] if text(kind)? == "ymd" => DateParts::Ymd {
            year: number(year)?,
            month: number(month)?,
            day: number(day)?,
            time: Cow::Borrowed(text(time)?),
        },
        [_, a, b, year, s, time] => DateParts::Either {
            a: number(a)?,
            b: number(b)?,
            year: number(year)?,
            sep: sep(s)?,
            time: Cow::Borrowed(text(time)?),
        },
        _ => return None,
    }))
}

fn check(differ: Vec<String>) {
    let first: Vec<&String> = differ.iter().take(10).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

// Against the table

/// What a line of the table says differently from Rust, if anything
type Differs = fn(&[Value]) -> Option<Option<String>>;

/// Every line of a kind, at least `least` of them
fn compare(kind: &str, least: usize, differs: Differs) {
    let found = rows(kind);
    assert!(found.len() >= least, "{kind}: {}", found.len());
    let differ = found.iter().filter_map(|row| {
        differs(row).unwrap_or_else(|| Some(format!("a line that can't be read: {row:?}")))
    });
    check(differ.collect());
}

#[test]
fn every_line_is_of_a_kind() {
    let counted: usize = ["p", "t", "o", "r", "g", "e"]
        .iter()
        .map(|kind| rows(kind).len())
        .sum();
    assert_eq!(counted, TABLE.lines().count());
}

#[test]
fn parts_are_pythons() {
    compare("p", 2500, |row| {
        let [input, python] = row else { return None };
        let rust = date_parts(text(input)?);
        Some((rust != wanted(python)?).then(|| format!("{input:?}: {rust:?}")))
    });
}

#[test]
fn timestamps_are_pythons() {
    compare("t", 2500, |row| {
        let [date, time, said, python] = row else {
            return None;
        };
        let rust = timestamp(text(date)?, text(time)?, &order(said)?);
        let python = match python {
            Value::Null => None,
            v => Some(text(v)?.to_owned()),
        };
        Some((rust != python).then(|| format!("{date:?} {time:?} {said:?}: {rust:?}")))
    });
}

#[test]
fn orders_are_pythons() {
    compare("o", 250, |row| {
        let [dates, said, guessed] = row else {
            return None;
        };
        let rust = date_order(texts(dates)?.into_iter());
        let same = rust == (order(said)?, seps(guessed)?);
        Some((!same).then(|| format!("{dates:?}: {rust:?}")))
    });
}

fn question(v: &Value) -> Option<Question> {
    let [s, sample, both, n, read_as, chosen] = items(v)? else {
        return None;
    };
    Some(Question {
        sep: sep(s)?,
        sample: text(sample)?.to_owned(),
        items: texts(both)?.into_iter().map(str::to_owned).collect(),
        n: usize::try_from(number(n)?).ok()?,
        read_as: day_month(read_as)??,
        chosen: truth(chosen)?,
    })
}

#[test]
fn a_files_dates_are_read_as_pythons() {
    compare("r", 250, |row| {
        let [dates, answers, prefer, said, unanswered, asked] = row else {
            return None;
        };
        let cells: Vec<Vec<&str>> = items(dates)?.iter().map(texts).collect::<Option<_>>()?;
        let chosen: Option<Answers> = match answers {
            Value::Object(map) => Some(
                map.iter()
                    .map(|(k, v)| Some((k.chars().next()?, day_month(v)??)))
                    .collect::<Option<_>>()?,
            ),
            _ => None,
        };
        let questions: Vec<Question> = items(asked)?.iter().map(question).collect::<Option<_>>()?;
        let rust = read_dates(&cells, chosen.as_ref(), day_month(prefer)?);
        let same = rust.order == order(said)?
            && rust.guessed == seps(unanswered)?
            && rust.questions == questions;
        Some((!same).then(|| {
            format!(
                "{cells:?} {chosen:?} {prefer:?}: {:?} {:?} {:?}",
                rust.order, rust.guessed, rust.questions
            )
        }))
    });
}

#[test]
fn guesses_are_pythons() {
    compare("g", 40, |row| {
        let [input, guessed, python] = row else {
            return None;
        };
        let rust = guessed_date(text(input)?, &seps(guessed)?);
        Some((rust != truth(python)?).then(|| format!("{input:?} {guessed:?}: {rust}")))
    });
}

#[test]
fn notes_are_pythons() {
    compare("e", 18, |row| {
        let [rel, s, day_first, python] = row else {
            return None;
        };
        let as_read = if truth(day_first)? {
            DayFirst
        } else {
            MonthFirst
        };
        let rust = either_way(&text(rel)?.to_owned(), sep(s)?, as_read);
        Some((rust != text(python)?).then_some(rust))
    });
}

// By hand

fn stamp(date: &str, time: &str) -> Option<String> {
    timestamp(date, time, &Order::new())
}

fn read_column(dates: &[&str], chosen: Option<&Answers>, prefer: Option<DayMonth>) -> Vec<String> {
    let cells: Vec<Vec<&str>> = dates.iter().map(|d| vec![*d]).collect();
    let read = read_dates(&cells, chosen, prefer);
    dates
        .iter()
        .map(|d| {
            let stamp = timestamp(d, "", &read.order).unwrap_or_default();
            stamp.chars().take(10).collect()
        })
        .collect()
}

#[test]
fn iso_forms() {
    for (date, python) in [
        ("2025-03-14", "2025-03-14T12:00:00"),
        ("2025/03/15 07:05", "2025-03-15T07:05:00"),
        ("20250316", "2025-03-16T12:00:00"),
        ("2025-03-17T08:00:00Z", "2025-03-17T08:00:00+00:00"),
        ("2025-03-18 08:00:00+0100", "2025-03-18T08:00:00+01:00"),
    ] {
        assert_eq!(stamp(date, "").as_deref(), Some(python), "{date}");
    }
    assert_eq!(
        stamp("14 March 2025", "2:30 PM").as_deref(),
        Some("2025-03-14T14:30:00")
    );
}

#[test]
fn a_compact_time_needs_a_compact_date() {
    assert_eq!(
        stamp("20250314 0830", "").as_deref(),
        Some("2025-03-14T08:30:00")
    );
    assert_eq!(stamp("2025-03-14 0830", ""), None);
}

#[test]
fn the_file_settles_it() {
    assert_eq!(
        read_column(&["03/04/2025", "03/14/2025"], None, None),
        ["2025-03-04", "2025-03-14"]
    );
    assert_eq!(
        read_column(&["03/04/2025", "14/03/2025"], None, Some(MonthFirst)),
        ["2025-04-03", "2025-03-14"]
    );
}

#[test]
fn a_mix_skips_the_unclear() {
    let dates = ["14/03/2025", "03/14/2025", "05/06/2025", "05/05/2025"];
    assert_eq!(
        read_column(&dates, None, Some(DayFirst)),
        ["2025-03-14", "2025-03-14", "", "2025-05-05"]
    );
    let (order, guessed) = date_order(dates.into_iter());
    assert_eq!(order, BTreeMap::from([('/', Reads::Unclear)]));
    assert_eq!(guessed, []);
}

#[test]
fn dots_stay_day_first_whatever_the_account_says() {
    for prefer in [None, Some(MonthFirst), Some(DayFirst)] {
        assert_eq!(
            read_column(&["03.04.2025"], None, prefer),
            ["2025-04-03"],
            "{prefer:?}"
        );
    }
    // the account does say how slashes and dashes read
    for date in ["03/04/2025", "03-04-2025"] {
        assert_eq!(read_column(&[date], None, Some(MonthFirst)), ["2025-03-04"]);
        assert_eq!(read_column(&[date], None, Some(DayFirst)), ["2025-04-03"]);
    }
}

#[test]
fn an_answer_wins_and_is_per_separator() {
    let answers = Answers::from([('.', MonthFirst)]);
    let dates = ["03.04.2025", "03/04/2025"];
    assert_eq!(
        read_column(&dates, Some(&answers), Some(DayFirst)),
        ["2025-03-04", "2025-04-03"]
    );
    let cells: Vec<Vec<&str>> = dates.iter().map(|d| vec![*d]).collect();
    let read = read_dates(&cells, Some(&answers), None);
    assert_eq!(read.guessed, ['/']);
    let asked: Vec<(char, bool)> = read.questions.iter().map(|q| (q.sep, q.chosen)).collect();
    assert_eq!(asked, [('.', true), ('/', false)]);
}

#[test]
fn a_date_with_a_zero_is_no_example() {
    let read = read_dates(&[vec!["0/5/2026"]], None, None);
    assert_eq!(read.guessed, ['/']);
    assert_eq!(read.questions, []);
    let read = read_dates(&[vec!["0/5/2026"], vec![" 3/4/26 9:00"]], None, None);
    let asked: Vec<(&str, usize)> = read
        .questions
        .iter()
        .map(|q| (q.sample.as_str(), q.n))
        .collect();
    assert_eq!(asked, [("3/4/26", 1)]);
}

// The scanners against the patterns they were written from

const ISO: &str = r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ]++(.*))?$";
const COMPACT: &str = r"(\d{4})(\d{2})(\d{2})(?:[T ]?(\d{2})(\d{2})(\d{2})?)?$";
const NUMERIC: &str = r"(\d{1,2})([-/.])(\d{1,2})\2(\d{2}|\d{4})(?:[T ,]++(.*))?$";
const TEXT_DMY: &str = r"(\d{1,2})[- ]([A-Za-z]{3,9})\.?[- ,]+(\d{2}|\d{4})(?:[T ,]++(.*))?$";
const TEXT_MDY: &str = r"([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})(?:[T ,]++(.*))?$";
const TIME: &str = r"(\d{1,2})[:.h](\d{2})(?:[:.](\d{2}))?(?:[.,]\d+)?\s*+([AaPp]\.?[Mm]\.?)?\s*+(Z|[+-]\d{2}:?\d{2})?\s*+$";

fn pattern(p: &str) -> Option<Regex> {
    let flags = Flags {
        ascii: true,
        ..Flags::default()
    };
    Regex::new(p, flags).ok()
}

fn group<'t>(m: &Match<'t>, i: usize) -> &'t str {
    m.group(i).unwrap_or("")
}

fn int(m: &Match<'_>, i: usize) -> Option<u32> {
    group(m, i).parse().ok()
}

fn full_year(m: &Match<'_>, i: usize) -> Option<u32> {
    Some(match int(m, i)? {
        y if y >= 100 => y,
        y if y < 70 => 2000 + y,
        y => 1900 + y,
    })
}

fn month(word: &str) -> Option<u32> {
    let first = word.get(..3)?.to_ascii_lowercase();
    let names = [
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    ];
    (1..).zip(names).find(|(_, n)| *n == first).map(|(i, _)| i)
}

fn ymd(year: u32, month: u32, day: u32, time: &str) -> DateParts<'_> {
    DateParts::Ymd {
        year,
        month,
        day,
        time: Cow::Borrowed(time),
    }
}

/// 0.4.2's `_date_parts`, by its patterns. The outer None is a pattern that couldn't be searched.
fn parts_by_pattern<'t>(patterns: &[Regex], s: &'t str) -> Option<Option<DateParts<'t>>> {
    let s = pycompat::text::strip(s);
    let [iso, compact, numeric, dmy, mdy] = patterns else {
        return None;
    };
    if let Some(m) = iso.match_start(s).ok()? {
        let day = ymd(int(&m, 1)?, int(&m, 2)?, int(&m, 3)?, group(&m, 4));
        return Some(Some(day));
    }
    if let Some(m) = compact.match_start(s).ok()? {
        let time = match m.group(4) {
            Some(h) => format!("{h}:{}:{}", group(&m, 5), m.group(6).unwrap_or("00")),
            None => String::new(),
        };
        return Some(Some(DateParts::Ymd {
            year: int(&m, 1)?,
            month: int(&m, 2)?,
            day: int(&m, 3)?,
            time: time.into(),
        }));
    }
    if let Some(m) = numeric.match_start(s).ok()? {
        return Some(Some(DateParts::Either {
            a: int(&m, 1)?,
            b: int(&m, 3)?,
            year: full_year(&m, 4)?,
            sep: group(&m, 2).chars().next()?,
            time: Cow::Borrowed(group(&m, 5)),
        }));
    }
    if let Some(m) = dmy.match_start(s).ok()?
        && let Some(mo) = month(group(&m, 2))
    {
        let day = ymd(full_year(&m, 3)?, mo, int(&m, 1)?, group(&m, 4));
        return Some(Some(day));
    }
    let Some(m) = mdy.match_start(s).ok()? else {
        return Some(None);
    };
    let Some(mo) = month(group(&m, 1)) else {
        return Some(None);
    };
    Some(Some(ymd(int(&m, 3)?, mo, int(&m, 2)?, group(&m, 4))))
}

/// 0.4.2's `_timestamp` of 2025-01-02 with a time beside it, by `_TIME`. The outer None as above.
fn time_by_pattern(time: &Regex, said: &str) -> Option<Option<String>> {
    let s = pycompat::text::strip(said);
    if s.is_empty() {
        return Some(Some("2025-01-02T12:00:00".to_owned()));
    }
    let Some(m) = time.match_start(s).ok()? else {
        return Some(None);
    };
    let (mut h, minute) = (int(&m, 1)?, int(&m, 2)?);
    let second = match m.group(3) {
        Some(_) => int(&m, 3)?,
        None => 0,
    };
    let half = group(&m, 4).to_ascii_lowercase().replace('.', "");
    if !half.is_empty() {
        if !(1..=12).contains(&h) {
            return Some(None);
        }
        h = h % 12 + if half == "pm" { 12 } else { 0 };
    }
    if h > 23 || minute > 59 || second > 59 {
        return Some(None);
    }
    let mut offset = group(&m, 5).to_owned();
    if offset == "Z" {
        offset = "+00:00".to_owned();
    } else if !offset.is_empty() && !offset.contains(':') {
        offset.insert(3, ':');
    }
    Some(Some(format!(
        "2025-01-02T{h:02}:{minute:02}:{second:02}{offset}"
    )))
}

/// Text put together from the pieces dates and times are made of, so that much of it nearly is one
fn pieces(of: &'static [&'static str], most: usize) -> impl Strategy<Value = String> {
    prop::collection::vec(prop::sample::select(of), 0..most).prop_map(|parts| parts.concat())
}

const DATE_PIECES: &[&str] = &[
    "1", "2", "03", "14", "2025", "0", "-", "/", ".", " ", "T", ",", ":", "Mar", "march", "xyz",
    "st", "th", "08", "30", "\n", "\t", "a", "\u{a0}", "é", "٣",
];

const TIME_PIECES: &[&str] = &[
    "1", "0", "08", "30", "59", "99", ":", ".", ",", "h", " ", "\n", "\u{b}", "\u{1c}", "a", "p",
    "A", "M", "m", "Z", "+", "-", "x", "é",
];

/// One of each place's choices, so that most of the text is a form or one character from it
fn places(of: &'static [&'static [&'static str]]) -> impl Strategy<Value = String> {
    let chosen: Vec<_> = of
        .iter()
        .map(|choices| prop::sample::select(*choices))
        .collect();
    chosen.prop_map(|parts| parts.concat())
}

const GAPS: &[&str] = &["-", "/", ".", " ", ", ", "", "T", "- ", ". "];
const NUMBERS: &[&str] = &[
    "0", "3", "04", "12", "13", "31", "99", "123", "2025", "0069", "",
];
const WORDS: &[&str] = &[
    "Mar",
    "march",
    "September",
    "Septembers",
    "Ma",
    "Foo",
    "DEC",
    "Mayday",
    "Mär",
];
const ENDS: &[&str] = &[
    "", "", "st", "th", "x", " 08:30", "T", "  ", ", 8", " a\nb", "Z",
];

const NUMERIC_PLACES: &[&[&str]] = &[NUMBERS, GAPS, NUMBERS, GAPS, NUMBERS, ENDS];
const DMY_PLACES: &[&[&str]] = &[NUMBERS, GAPS, WORDS, GAPS, NUMBERS, ENDS];
const MDY_PLACES: &[&[&str]] = &[WORDS, GAPS, NUMBERS, ENDS, GAPS, NUMBERS, ENDS];
const COMPACT_PLACES: &[&[&str]] = &[
    &["2025", "0000", "202"],
    &["03", "13", "3"],
    &["14", "00"],
    &["", "", "T", " ", "  ", "-"],
    &["", "0830", "083015", "08301", "24", "08:30"],
    ENDS,
];
const TIME_PLACES: &[&[&str]] = &[
    &["0", "1", "08", "12", "13", "23", "24", "123"],
    &[":", ".", "h", "", " "],
    &["00", "30", "59", "60", "5"],
    &["", "", ":15", ".15", ".456", ":456", ":60", ".4"],
    &["", "", ".5", ",123", ".", ","],
    &["", " ", "\t\n", "\u{a0}"],
    &["", "", "am", "PM", "a.m.", "p.M", "a..m", "p", "xm"],
    &["", " ", "  "],
    &[
        "", "", "Z", "z", "+01:00", "-0530", "+99:99", "+01", "+1:00", "+01:0",
    ],
    &["", "", "", " ", "x", "Z"],
];

proptest! {
    #![proptest_config(ProptestConfig::with_cases(20_000))]

    #[test]
    fn the_date_scanner_is_the_patterns(
        s in prop_oneof![
            pieces(DATE_PIECES, 12),
            places(NUMERIC_PLACES),
            places(DMY_PLACES),
            places(MDY_PLACES),
            places(COMPACT_PLACES),
        ]
    ) {
        thread_local! {
            static BY_PATTERN: Vec<Regex> =
                [ISO, COMPACT, NUMERIC, TEXT_DMY, TEXT_MDY].into_iter().filter_map(pattern).collect();
        }
        let by_pattern = BY_PATTERN.with(|p| parts_by_pattern(p, &s));
        prop_assert_eq!(Some(date_parts(&s)), by_pattern);
    }

    #[test]
    fn the_time_scanner_is_the_pattern(
        s in prop_oneof![pieces(TIME_PIECES, 10), places(TIME_PLACES)]
    ) {
        thread_local! {
            static BY_PATTERN: Option<Regex> = pattern(TIME);
        }
        let by_pattern = BY_PATTERN.with(|p| p.as_ref().and_then(|p| time_by_pattern(p, &s)));
        prop_assert_eq!(Some(stamp("2025-01-02", &s)), by_pattern);
    }
}

// Length

/// Nothing cuts what follows a date. A reader that went over it again for each of its characters wouldn't finish here.
#[test]
fn long_text_is_linear() {
    const LONG: usize = 1 << 21;
    for unit in [" ", "1", ".", ",", "T ", "1:", "am", "+01:00 "] {
        let long = unit.repeat(LONG / unit.len());
        for date in ["2025-03-14 ", "3/4/2025 ", "14 Mar 2025 ", "Mar 14 2025 "] {
            let text = format!("{date}{long}x");
            assert!(date_parts(&text).is_some(), "{date}{unit:?}");
            assert_eq!(stamp(&text, ""), None, "{date}{unit:?}");
        }
        for time in ["8:30", "8:30.", "8:30 PM "] {
            assert_eq!(stamp("2025-03-14", &format!("{time}{long}x")), None);
        }
        assert_eq!(date_parts(&long), None);
    }
    // the gap before the year has no longest length either
    for unit in [" ", "-", ","] {
        let gap = unit.repeat(LONG);
        assert!(
            date_parts(&format!("14 Mar{gap}2025")).is_some(),
            "{unit:?}"
        );
        assert_eq!(date_parts(&format!("14 Mar{gap}x")), None, "{unit:?}");
    }
    let spaces = " ".repeat(LONG);
    assert_eq!(
        stamp("2025-03-14", &format!("8:30{spaces}PM{spaces}Z")).as_deref(),
        Some("2025-03-14T20:30:00+00:00")
    );
}
