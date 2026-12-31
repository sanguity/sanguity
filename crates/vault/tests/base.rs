//! Base64 and base32 against the table Python wrote (`python3 tools/pycompat_data.py base64_lenient`).

use std::str::Chars;

use vault::base::{decode_lenient, decode_strict, decode32, encode, encode_url, encode32};

const TABLE: &str = include_str!("data/base64_lenient.tsv");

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

/// A JSON string whose characters are bytes
fn json_bytes(json: &str) -> Option<Vec<u8>> {
    json_text(json)?
        .chars()
        .map(|c| u8::try_from(c).ok())
        .collect()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(text: &str) -> Option<Vec<u8>> {
    if !text.len().is_multiple_of(2) {
        return None;
    }
    text.as_bytes()
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

fn answer(decoded: Option<Vec<u8>>) -> String {
    decoded.map_or_else(|| "!".to_owned(), |bytes| hex(&bytes))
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

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

#[test]
fn lenient_base64_matches_python() {
    let mut differ = Vec::new();
    for (line, columns) in rows("b64", 2815) {
        let [text, lenient, strict] = columns[..] else {
            panic!("line {line}: not three columns")
        };
        let input = json_bytes(text).unwrap();
        let got = (
            answer(decode_lenient(&input)),
            answer(decode_strict(&input)),
        );
        if (got.0.as_str(), got.1.as_str()) != (lenient, strict) {
            differ.push(format!(
                "line {line} {text}: Python {lenient} {strict}, Rust {got:?}"
            ));
        }
    }
    check(&differ);
}

#[test]
fn base32_matches_python() {
    let mut differ = Vec::new();
    for (line, columns) in rows("b32", 620) {
        let [text, python] = columns[..] else {
            panic!("line {line}: not two columns")
        };
        let got = answer(decode32(&json_bytes(text).unwrap()));
        if got != python {
            differ.push(format!("line {line} {text}: Python {python}, Rust {got}"));
        }
    }
    check(&differ);
}

#[test]
fn encoding_matches_python() {
    let mut differ = Vec::new();
    for (line, columns) in rows("enc", 122) {
        let [data, standard, url, base32] = columns[..] else {
            panic!("line {line}: not four columns")
        };
        let data = unhex(data).unwrap();
        let got = [encode(&data), encode_url(&data), encode32(&data)];
        if got != [standard, url, base32] {
            differ.push(format!("line {line}: Rust {got:?}"));
        }
    }
    check(&differ);
}

#[test]
fn what_is_written_reads_back() {
    for length in 0..200u8 {
        let data: Vec<u8> = (0..length).map(|n| n.wrapping_mul(151)).collect();
        assert_eq!(
            decode_strict(encode(&data).as_bytes()),
            Some(data.clone()),
            "{length}"
        );
        assert_eq!(
            decode_lenient(encode(&data).as_bytes()),
            Some(data.clone()),
            "{length}"
        );
        assert_eq!(decode32(encode32(&data).as_bytes()), Some(data), "{length}");
    }
}
