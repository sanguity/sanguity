//! What Python's `json` says of a text it refuses

use pycompat::json::{JsonError, Kind};

/// A message and the byte it places it at
type Fault = (&'static str, usize);

/// `str()` of the exception Python raises on `text`, which [`pycompat::json::read`] refused with `error`
pub fn error_words(error: &JsonError, text: &str) -> String {
    match error.kind {
        Kind::Syntax | Kind::Mark => placed(error, text).0,
        Kind::TooDeep => "This is nested more than 100 levels deep, so it wasn't read.".to_owned(),
        Kind::LongInteger => {
            let digits = text
                .chars()
                .skip(error.at)
                .skip_while(|c| *c == '-')
                .take_while(char::is_ascii_digit)
                .count();
            format!(
                "Exceeds the limit (4300 digits) for integer string conversion: value has {digits} digits; use \
                 sys.set_int_max_str_digits() to increase the limit"
            )
        }
        // Python reads the number
        Kind::LongNumber => "A number is written with more than 10,000 characters".to_owned(),
    }
}

/// `JSONDecodeError`'s words for a text that isn't JSON, its line and its column
pub(super) fn placed(error: &JsonError, text: &str) -> (String, u32, u32) {
    let (message, at) = if error.kind == Kind::Mark {
        ("Unexpected UTF-8 BOM (decode using utf-8-sig)", 0)
    } else {
        fault(text.as_bytes())
    };
    let before = text.get(..at).unwrap_or(text);
    let line = before.bytes().filter(|byte| *byte == b'\n').count() + 1;
    let last = before.rsplit('\n').next().unwrap_or(before);
    let column = last.chars().count() + 1;
    let position = before.chars().count();
    let words = format!("{message}: line {line} column {column} (char {position})");
    let number = |n| u32::try_from(n).unwrap_or(u32::MAX);
    (words, number(line), number(column))
}

/// The first place where CPython's decoder (`Modules/_json.c`, 3.12) gives up on `text`, which isn't JSON
fn fault(text: &[u8]) -> Fault {
    match scan(text) {
        Err(fault) => fault,
        Ok(end) => ("Extra data", end),
    }
}

/// The end of the one value and the spaces after it. The arrays and objects that are open are kept in a list.
fn scan(text: &[u8]) -> Result<usize, Fault> {
    // whether each is an object
    let mut open: Vec<bool> = Vec::new();
    let mut at = space(text, 0);
    'value: loop {
        at = match text.get(at) {
            Some(b'[') => {
                at = space(text, at + 1);
                if text.get(at) != Some(&b']') {
                    open.push(false);
                    continue;
                }
                at + 1
            }
            Some(b'{') => {
                at = space(text, at + 1);
                if text.get(at) != Some(&b'}') {
                    open.push(true);
                    at = key(text, at)?;
                    continue;
                }
                at + 1
            }
            Some(b'"') => string(text, at)?,
            _ => word_or_number(text, at).ok_or(("Expecting value", at))?,
        };
        loop {
            at = space(text, at);
            let Some(&object) = open.last() else {
                return Ok(at);
            };
            if text.get(at) == Some(if object { &b'}' } else { &b']' }) {
                open.pop();
                at += 1;
                continue;
            }
            if text.get(at) != Some(&b',') {
                return Err(("Expecting ',' delimiter", at));
            }
            at = space(text, at + 1);
            if object {
                at = key(text, at)?;
            }
            continue 'value;
        }
    }
}

fn space(text: &[u8], mut at: usize) -> usize {
    while matches!(text.get(at), Some(b' ' | b'\t' | b'\n' | b'\r')) {
        at += 1;
    }
    at
}

/// A key and its colon, and where its value starts
fn key(text: &[u8], at: usize) -> Result<usize, Fault> {
    if text.get(at) != Some(&b'"') {
        return Err(("Expecting property name enclosed in double quotes", at));
    }
    let at = space(text, string(text, at)?);
    if text.get(at) != Some(&b':') {
        return Err(("Expecting ':' delimiter", at));
    }
    Ok(space(text, at + 1))
}

/// The end of the string whose opening quote is at `begin`
fn string(text: &[u8], begin: usize) -> Result<usize, Fault> {
    let unterminated = ("Unterminated string starting at", begin);
    let mut at = begin + 1;
    loop {
        match *text.get(at).ok_or(unterminated)? {
            b'"' => return Ok(at + 1),
            0..=0x1f => return Err(("Invalid control character at", at)),
            b'\\' => match *text.get(at + 1).ok_or(unterminated)? {
                b'"' | b'\\' | b'/' | b'b' | b'f' | b'n' | b'r' | b't' => at += 2,
                b'u' => {
                    let digits = text.get(at + 2..at + 6);
                    // CPython also asks for a character after the four
                    let whole = at + 6 < text.len()
                        && digits.is_some_and(|d| d.iter().all(u8::is_ascii_hexdigit));
                    if !whole {
                        return Err(("Invalid \\uXXXX escape", at + 1));
                    }
                    at += 6;
                }
                _ => return Err(("Invalid \\escape", at)),
            },
            _ => at += 1,
        }
    }
}

/// The end of the word or number at `at`, if one is there
fn word_or_number(text: &[u8], at: usize) -> Option<usize> {
    let rest = text.get(at..)?;
    for word in ["null", "true", "false", "NaN", "Infinity", "-Infinity"] {
        if rest.starts_with(word.as_bytes()) {
            return Some(at + word.len());
        }
    }
    let digits = |from: usize| {
        rest.iter()
            .skip(from)
            .take_while(|byte| byte.is_ascii_digit())
            .count()
    };
    let sign = usize::from(rest.first() == Some(&b'-'));
    let mut end = match rest.get(sign)? {
        b'0' => sign + 1,
        b'1'..=b'9' => sign + digits(sign),
        _ => return None,
    };
    if rest.get(end) == Some(&b'.') && digits(end + 1) > 0 {
        end += 1 + digits(end + 1);
    }
    if matches!(rest.get(end), Some(b'e' | b'E')) {
        let signed = usize::from(matches!(rest.get(end + 1), Some(b'+' | b'-')));
        let exponent = digits(end + 1 + signed);
        if exponent > 0 {
            end += 1 + signed + exponent;
        }
    }
    Some(at + end)
}
