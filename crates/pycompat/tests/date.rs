//! Dates against the table Python wrote (`python3 tools/pycompat_data.py dates`), tab separated, a text being a JSON
//! string and `!` standing for refused:
//!
//! - `d`, a text, what `date.fromisoformat` of it writes
//! - `t`, a text, what `datetime.fromisoformat` of it writes, the same without microseconds, and in UTC
//! - `o`, an ordinal, the date `date.fromordinal` of it writes, its `weekday()`

use proptest::prelude::*;
use pycompat::date::{Date, DateTime, Offset};

const TABLE: &str = include_str!("data/dates.tsv");
const ROWS: usize = 5713;
const LAST_ORDINAL: i64 = 3_652_059;

/// Four hex digits
fn unit(chars: &mut std::str::Chars<'_>) -> Option<u32> {
    (0..4).try_fold(0, |unit, _| Some(unit * 16 + chars.next()?.to_digit(16)?))
}

/// A JSON string as `json.dumps` writes one. (The JSON reader, once there is one, replaces this.)
fn json(text: &str) -> Option<String> {
    let mut chars = text.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut found = String::new();
    while let Some(c) = chars.next() {
        if c != '\\' {
            found.push(c);
            continue;
        }
        found.push(match chars.next()? {
            'b' => '\u{8}',
            'f' => '\u{c}',
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'u' => {
                let mut code = unit(&mut chars)?;
                if (0xd800..0xdc00).contains(&code) {
                    (chars.next()? == '\\' && chars.next()? == 'u').then_some(())?;
                    let low = unit(&mut chars)?.checked_sub(0xdc00)?;
                    code = 0x10000 + ((code - 0xd800) << 10) + low;
                }
                char::from_u32(code)?
            }
            other @ ('"' | '\\' | '/') => other,
            _ => return None,
        });
    }
    Some(found)
}

/// Every line's number and fields, after checking that all were read
fn rows() -> Vec<(usize, Vec<&'static str>)> {
    let rows: Vec<_> = TABLE
        .lines()
        .enumerate()
        .map(|(at, line)| (at + 1, line.split('\t').collect::<Vec<_>>()))
        .filter(|(_, row)| {
            matches!(
                row.as_slice(),
                ["d", _, _] | ["t", _, _, _, _] | ["o", _, _, _]
            )
        })
        .collect();
    assert_eq!(rows.len(), ROWS, "lines read");
    assert_eq!(TABLE.lines().count(), ROWS, "lines in the table");
    rows
}

fn refused(value: Option<String>) -> String {
    value.unwrap_or_else(|| "!".to_owned())
}

fn none_differ(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

fn differs(at: usize, input: &str, python: &str, rust: &str) -> Option<String> {
    (rust != python).then(|| format!("row {at}, {input}: Python {python}, Rust {rust}"))
}

/// Which texts are taken, and what is read from them
#[test]
fn parse_matches_python() {
    let differ: Vec<String> = rows()
        .into_iter()
        .filter_map(|(at, row)| match row.as_slice() {
            ["d", input, python] => {
                let rust = json(input).map(|text| Date::parse(&text).map(|d| d.isoformat()));
                differs(at, input, python, &rust.map_or("?".to_owned(), refused))
            }
            ["t", input, python, _, _] => {
                let rust = json(input).map(|text| DateTime::parse(&text).map(|d| d.isoformat()));
                differs(at, input, python, &rust.map_or("?".to_owned(), refused))
            }
            _ => None,
        })
        .collect();
    none_differ(&differ);
}

/// What is written of what was read, with and without its microseconds, and the day numbers
#[test]
fn isoformat_matches_python() {
    let differ: Vec<String> = rows()
        .into_iter()
        .filter_map(|(at, row)| match row.as_slice() {
            ["t", input, python, bare, _] if *python != "!" => {
                let value = json(input).and_then(|text| DateTime::parse(&text));
                let rust = value.map(|v| (v.isoformat(), v.without_micros().isoformat()));
                let rust = rust.map_or("!".to_owned(), |(whole, cut)| format!("{whole} {cut}"));
                differs(at, input, &format!("{python} {bare}"), &rust)
            }
            ["o", ordinal, python, weekday] => {
                let day = ordinal.parse().ok().and_then(Date::from_ordinal);
                let rust =
                    day.map(|d| format!("{} {} {}", d.ordinal(), d.isoformat(), d.weekday()));
                differs(
                    at,
                    ordinal,
                    &format!("{ordinal} {python} {weekday}"),
                    &refused(rust),
                )
            }
            _ => None,
        })
        .collect();
    none_differ(&differ);
}

#[test]
fn utc_matches_python() {
    let differ: Vec<String> = rows()
        .into_iter()
        .filter_map(|(at, row)| match row.as_slice() {
            ["t", input, python, _, utc] if *python != "!" => {
                let value = json(input).and_then(|text| DateTime::parse(&text));
                let rust = value.map(|v| v.to_utc().map(|u| u.isoformat()));
                differs(at, input, utc, &rust.map_or("?".to_owned(), refused))
            }
            _ => None,
        })
        .collect();
    none_differ(&differ);
}

#[test]
fn ordinals_go_there_and_back() {
    let lost: Vec<String> = (1..=LAST_ORDINAL)
        .filter(|&ordinal| {
            let back = Date::from_ordinal(ordinal).map(|d| (d.ordinal(), d.weekday()));
            back.is_none_or(|(there, weekday)| {
                there != ordinal || i64::from(weekday) != (ordinal + 6) % 7
            })
        })
        .take(5)
        .map(|ordinal| ordinal.to_string())
        .collect();
    none_differ(&lost);
    for outside in [i64::MIN, -1, 0, LAST_ORDINAL + 1, i64::MAX] {
        assert!(Date::from_ordinal(outside).is_none(), "{outside}");
    }
}

/// The fields are public: what they hold that no date has is worked on without a panic
#[test]
fn any_fields_do_not_panic() {
    for (year, month, day, number) in [(0, 0, 0, 0), (u16::MAX, u8::MAX, u8::MAX, u32::MAX)] {
        let date = Date { year, month, day };
        let value = DateTime {
            date,
            hour: day,
            minute: day,
            second: day,
            micro: number,
            offset: Some(Offset(i32::MIN, i32::MAX)),
        };
        assert!(!date.isoformat().is_empty());
        assert!(date.weekday() < 7);
        assert!(!value.isoformat().is_empty());
        assert!(value.to_utc().is_none());
    }
}

#[test]
fn debug_writes_no_date() {
    let value = DateTime {
        date: Date {
            year: 1980,
            month: 7,
            day: 14,
        },
        hour: 9,
        minute: 41,
        second: 0,
        micro: 0,
        offset: Some(Offset(3600, 0)),
    };
    assert_eq!(
        format!("{value:?} {:?} {:?}", value.date, value.offset),
        "DateTime Date Some(Offset)"
    );
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(4000))]

    #[test]
    fn parse_never_panics(
        text in prop_oneof![
            ".*",
            "[0-9]{4}-?W?[0-9]{2}-?[0-9]{0,3}(.[0-9:.,+Z\\x00é-]{0,30})?",
        ]
    ) {
        if let Some(date) = Date::parse(&text) {
            prop_assert_eq!(Date::parse(&date.isoformat()).map(|d| d.ordinal()), Some(date.ordinal()));
        }
        if let Some(value) = DateTime::parse(&text) {
            // what is written reads back the same
            prop_assert!(DateTime::parse(&value.isoformat()) == Some(value));
            let _utc = value.to_utc();
        }
    }
}
