//! The second sign-in step against what `server/twofactor.py` makes and takes
//! (`python3 tools/pycompat_data.py second_step`).

use std::collections::{HashMap, HashSet};
use std::str::Chars;

use vault::base::decode32;
use vault::second::{looks_like_code, new_secret, verify_code};

const TABLE: &str = include_str!("data/second_step.tsv");
/// RFC 6238's secret
const RFC: &str = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";

fn four_hex(chars: &mut Chars) -> Option<u32> {
    (0..4).try_fold(0, |n, _| Some(n * 16 + chars.next()?.to_digit(16)?))
}

/// The text a JSON string holds, as `json.dumps` writes one
fn json_text(json: &str) -> Option<String> {
    let mut chars = json.strip_prefix('"')?.strip_suffix('"')?.chars();
    let mut out = String::new();
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        out.push(match chars.next()? {
            'b' => '\u{8}',
            'f' => '\u{c}',
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'u' => {
                let mut code = four_hex(&mut chars)?;
                if (0xd800..0xdc00).contains(&code) {
                    (chars.next()? == '\\' && chars.next()? == 'u').then_some(())?;
                    let low = four_hex(&mut chars)?.checked_sub(0xdc00)?;
                    code = 0x10000 + ((code - 0xd800) << 10) + low;
                }
                char::from_u32(code)?
            }
            other @ ('"' | '\\' | '/') => other,
            _ => return None,
        });
    }
    Some(out)
}

fn text(json: &str) -> String {
    let text = json_text(json);
    assert!(text.is_some(), "not a JSON string: {json}");
    text.unwrap_or_default()
}

/// The columns after the first of every line that starts with `kind`, with the line's number
fn rows(kind: &str, count: usize) -> Vec<(usize, Vec<&'static str>)> {
    let found: Vec<_> = TABLE
        .lines()
        .enumerate()
        .filter_map(|(at, line)| {
            let mut columns = line.split('\t');
            (columns.next() == Some(kind)).then(|| (at + 1, columns.collect()))
        })
        .collect();
    assert_eq!(found.len(), count, "rows of {kind}");
    found
}

/// A line's column, counted from the one after its first
fn col(columns: &[&'static str], at: usize) -> &'static str {
    let column = columns.get(at).copied();
    assert!(column.is_some(), "no column {at}: {columns:?}");
    column.unwrap_or_default()
}

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// (secret, step, code)
fn codes() -> Vec<(String, i64, &'static str)> {
    rows("code", 63)
        .into_iter()
        .filter_map(|(_, c)| Some((text(col(&c, 0)), col(&c, 1).parse().ok()?, col(&c, 2))))
        .collect()
}

#[test]
fn code_steps_match_python() {
    let mut differ = Vec::new();
    let codes = codes();
    assert_eq!(codes.len(), 63);
    for (secret, step, code) in codes {
        let found = verify_code(&secret, code, step - 1, step * 30);
        if found != Some(step) {
            differ.push(format!("{secret} at step {step}: {found:?}"));
        }
    }
    for (line, c) in rows("verify", 238) {
        let found = verify_code(
            &text(col(&c, 0)),
            &text(col(&c, 1)),
            col(&c, 2).parse().unwrap(),
            col(&c, 3).parse().unwrap(),
        );
        // "-" none, "!" Python raises
        if found != col(&c, 4).parse().ok() {
            differ.push(format!("row {line}: Python {}, Rust {found:?}", col(&c, 4)));
        }
    }
    check(&differ);
}

#[test]
fn a_used_step_is_refused() {
    let (now, step) = (1_111_111_109, 1_111_111_109 / 30);
    assert_eq!(verify_code(RFC, "081804", 0, now), Some(step));
    assert_eq!(verify_code(RFC, "081804", step - 1, now), Some(step));
    for used in [step, step + 1, i64::MAX] {
        assert_eq!(verify_code(RFC, "081804", used, now), None, "{used}");
    }
}

#[test]
fn the_ends_of_time_do_not_panic() {
    for now in [i64::MIN, -31, -1, 0, i64::MAX] {
        for last in [i64::MIN, 0, i64::MAX] {
            assert_eq!(verify_code(RFC, "000000", last, now), None, "{now} {last}");
        }
    }
    assert_eq!(verify_code(RFC, &"1".repeat(1_000_000), 0, 59), None);
}

/// Every character there is, as Python 3.12 reads it: a digit, passed over, or neither
#[test]
fn digits_and_spaces_are_pythons() {
    let digits: HashMap<char, u32> = rows("digit", 680)
        .into_iter()
        .filter_map(|(_, c)| {
            let point = char::from_u32(u32::from_str_radix(col(&c, 0), 16).ok()?)?;
            Some((point, col(&c, 1).parse().ok()?))
        })
        .collect();
    let spaces: HashSet<char> = rows("space", 29)
        .into_iter()
        .filter_map(|(_, c)| char::from_u32(u32::from_str_radix(col(&c, 0), 16).ok()?))
        .collect();
    assert_eq!((digits.len(), spaces.len()), (680, 29));
    let mut differ = Vec::new();
    for c in '\0'..=char::MAX {
        if looks_like_code(&format!("00000{c}")) != digits.contains_key(&c) {
            differ.push(format!("U+{:04X} as a digit", u32::from(c)));
        }
        if looks_like_code(&format!("000000{c}")) != spaces.contains(&c) {
            differ.push(format!("U+{:04X} as a space", u32::from(c)));
        }
    }
    check(&differ);
}

/// A code written in each script's digits, over codes that between them hold all ten
#[test]
fn a_digit_of_any_script_has_its_value() {
    let zeros: Vec<u32> = rows("digit", 680)
        .into_iter()
        .filter(|(_, c)| col(c, 1) == "0")
        .filter_map(|(_, c)| u32::from_str_radix(col(&c, 0), 16).ok())
        .collect();
    assert_eq!(zeros.len(), 68);
    let codes: Vec<_> = codes().into_iter().take(27).collect();
    let held: HashSet<char> = codes.iter().flat_map(|c| c.2.chars()).collect();
    assert_eq!(held.len(), 10);
    for zero in zeros {
        for (secret, step, code) in &codes {
            let typed: String = code
                .chars()
                .filter_map(|d| char::from_u32(zero + d.to_digit(10)?))
                .collect();
            assert_eq!(
                verify_code(secret, &typed, step - 1, step * 30),
                Some(*step),
                "zero U+{zero:04X}"
            );
        }
    }
}

#[test]
fn a_new_secret_is_20_bytes_in_base32() {
    let (secret, other) = (new_secret().unwrap(), new_secret().unwrap());
    assert_eq!(secret.as_str().len(), 32);
    assert_eq!(
        decode32(secret.as_str().as_bytes()).map(|key| key.len()),
        Some(20)
    );
    assert_ne!(secret.as_str(), other.as_str());
    assert_eq!(format!("{secret:?}"), "Secret");
}
