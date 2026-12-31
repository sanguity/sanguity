//! The lookups under the pepper against the hashes the Python server stores
//! (`python3 tools/pycompat_data.py lookups`), with two made-up peppers and data keys.

use std::io::{Error, ErrorKind, Read};
use std::str::Chars;

use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::lookup::{
    CalendarIds, DocumentBytes, Label, SourceKeys, file_name, lookup, payment_account_key,
};
use vault::password::Pepper;

const TABLE: &str = include_str!("data/lookups.tsv");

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

fn unhex32(text: &str) -> [u8; 32] {
    let bytes: Vec<u8> = (0..text.len() / 2)
        .filter_map(|at| u8::from_str_radix(text.get(at * 2..at * 2 + 2)?, 16).ok())
        .collect();
    let array = <[u8; 32]>::try_from(bytes);
    assert!(array.is_ok(), "not 32 bytes in hex: {text}");
    array.unwrap_or_default()
}

/// (line, the columns after the first) of every line that starts with `kind`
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

/// The 32 bytes of the pepper or data key that a line's first column numbers
fn secret(kind: &str, number: &str) -> [u8; 32] {
    let found = rows(kind, 2).into_iter().find(|(_, c)| col(c, 0) == number);
    assert!(found.is_some(), "no {kind} {number}");
    found.map(|(_, c)| unhex32(col(&c, 1))).unwrap_or_default()
}

fn pepper(number: &str) -> Pepper {
    Pepper::from_bytes(secret("pepper", number))
}

/// Byte n of a made-up document is (31 * n + 7) % 251
fn document(length: usize) -> Vec<u8> {
    (0..=250_u8)
        .cycle()
        .take(length)
        .map(|n| u8::try_from((31 * u32::from(n) + 7) % 251).unwrap_or_default())
        .collect()
}

/// Every line of `kind` against what `rust` makes of its pepper's number and its second column
fn held(
    kind: &str,
    count: usize,
    expected: fn(&str) -> String,
    rust: impl Fn(&str, &str) -> String,
) {
    let differ: Vec<String> = rows(kind, count)
        .into_iter()
        .filter_map(|(line, c)| {
            let ours = rust(col(&c, 0), col(&c, 1));
            let python = expected(col(&c, 2));
            (ours != python).then(|| format!("line {line}: Python {python:?}, Rust {ours:?}"))
        })
        .collect();
    check(&differ);
}

fn label(name: &str) -> Option<Label> {
    Some(match name {
        "EditTarget" => Label::EditTarget,
        "CostMark" => Label::CostMark,
        "SameResult" => Label::SameResult,
        "LabMap" => Label::LabMap,
        "UnitChoice" => Label::UnitChoice,
        "CsvMap" => Label::CsvMap,
        "Look" => Label::Look,
        _ => return None,
    })
}

#[test]
fn each_label_matches_python() {
    let mut counts = [0; 7];
    let differ: Vec<String> = rows("label", 366)
        .into_iter()
        .filter_map(|(line, c)| {
            let Some(label) = label(col(&c, 1)) else {
                return Some(format!("line {line}: no such label"));
            };
            if let Some(count) = counts.get_mut(label as usize) {
                *count += 1;
            }
            let ours = lookup(&pepper(col(&c, 0)), label, text(col(&c, 2)).as_bytes());
            let python = col(&c, 3);
            (ours != python).then(|| format!("line {line}: Python {python:?}, Rust {ours:?}"))
        })
        .collect();
    check(&differ);
    assert_eq!(counts, [56, 56, 16, 60, 58, 60, 60]);
}

#[test]
fn source_keys_match_python() {
    held("source", 56, text, |n, key| {
        SourceKeys::from(&pepper(n)).hash(&text(key))
    });
}

/// A key to look for hashes as a stored one does, and a blank one is none
#[test]
fn a_searched_key_is_the_stored_hash_or_none() {
    held("source", 56, text, |n, key| {
        let keys = SourceKeys::from(&pepper(n));
        let stored = keys.hash(&text(key));
        assert_eq!(
            keys.search(&text(key)),
            (!stored.is_empty()).then(|| stored.clone())
        );
        stored
    });
    let keys = SourceKeys::from(&pepper("0"));
    for blank in ["", " ", "\t\n\u{a0}\u{3000}"] {
        assert_eq!(keys.search(blank), None, "{blank:?}");
    }
}

#[test]
fn blank_source_key_is_empty() {
    let keys = SourceKeys::from(&pepper("0"));
    // every character Python's isspace() takes, and all of them together
    let spaces: Vec<char> = ('\t'..='\r')
        .chain('\u{1c}'..=' ')
        .chain([
            '\u{85}', '\u{a0}', '\u{1680}', '\u{2028}', '\u{2029}', '\u{202f}', '\u{205f}',
        ])
        .chain('\u{2000}'..='\u{200a}')
        .chain(['\u{3000}'])
        .collect();
    assert_eq!(spaces.len(), 29);
    assert_eq!(keys.hash(""), "");
    assert_eq!(keys.hash(&spaces.iter().collect::<String>()), "");
    for c in spaces {
        assert_eq!(keys.hash(&c.to_string()), "", "{c:?}");
        // a key that is more than blank is hashed with its spaces
        assert_ne!(keys.hash(&format!("a{c}")), keys.hash("a"), "{c:?}");
    }
    assert_eq!(keys.hash("\u{200b}").len(), 32);
}

/// Gives a byte or so at a time, saying it was interrupted before each, and fails at the end if told to
struct Slow<'a> {
    left: &'a [u8],
    interrupted: bool,
    fails: bool,
}

impl Read for Slow<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        self.interrupted = !self.interrupted;
        if self.interrupted {
            return Err(Error::from(ErrorKind::Interrupted));
        }
        if self.left.is_empty() && self.fails {
            return Err(Error::from(ErrorKind::PermissionDenied));
        }
        let at_most = buffer.len().min(7);
        buffer
            .get_mut(..at_most)
            .map_or(Ok(0), |to| self.left.read(to))
    }
}

#[test]
fn document_bytes_match_python() {
    held("document", 18, str::to_owned, |n, length| {
        let data = document(length.parse().unwrap_or(usize::MAX));
        let hash = DocumentBytes::from(&pepper(n)).of(data.as_slice());
        hash.unwrap_or_else(|error| error.to_string())
    });
}

#[test]
fn a_document_is_read_to_its_end_or_not_hashed() {
    let hasher = DocumentBytes::from(&pepper("0"));
    let data = document(1000);
    let slow = |fails| Slow {
        left: &data,
        interrupted: false,
        fails,
    };
    let whole = hasher.of(data.as_slice());
    assert_eq!(whole.as_ref().map(String::len), Ok(32));
    assert_eq!(hasher.of(slow(false)), whole);
    assert_eq!(
        hasher.of(slow(true)),
        Err(VaultError::Io(ErrorKind::PermissionDenied))
    );
}

#[test]
fn calendar_uids_match_python() {
    held("uid", 64, text, |n, ident| {
        CalendarIds::from(&SourceKeys::from(&pepper(n))).uid(&text(ident))
    });
}

#[test]
fn calendar_tags_match_python() {
    held("tag", 56, str::to_owned, |n, key| {
        CalendarIds::from(&SourceKeys::from(&pepper(n))).tag(&text(key))
    });
}

#[test]
fn payment_account_keys_match_python() {
    held("account", 12, str::to_owned, |n, pid| {
        payment_account_key(&pepper(n), pid).as_str().to_owned()
    });
}

#[test]
fn file_names_match_python() {
    held("name", 62, str::to_owned, |n, name| {
        file_name(&DataKey::from_bytes(secret("key", n)), &text(name))
    });
}

#[test]
fn file_name_uses_the_current_key() {
    let ring = |first, second| {
        Keyring::handed_over(vec![
            DataKey::from_bytes(secret("key", first)),
            DataKey::from_bytes(secret("key", second)),
        ])
    };
    let made = |ring: Result<Keyring, VaultError>| {
        ring.map(|ring| file_name(ring.current(), "1/export.xml"))
    };
    let alone = |n| {
        Ok(file_name(
            &DataKey::from_bytes(secret("key", n)),
            "1/export.xml",
        ))
    };
    assert_eq!(made(ring("0", "1")), alone("0"));
    assert_eq!(made(ring("1", "0")), alone("1"));
    assert_ne!(made(ring("0", "1")), made(ring("1", "0")));
}

#[test]
fn debug_prints_the_name_alone() {
    let pepper = pepper("0");
    let keys = SourceKeys::from(&pepper);
    assert_eq!(format!("{keys:?}"), "SourceKeys");
    assert_eq!(
        format!("{:?}", DocumentBytes::from(&pepper)),
        "DocumentBytes"
    );
    assert_eq!(format!("{:?}", CalendarIds::from(&keys)), "CalendarIds");
    assert_eq!(format!("{:?}", payment_account_key(&pepper, "1")), "Secret");
}
