//! HTML as text: its entities and tags

mod entities;

use entities::ENTITIES;

/// The code points a number stands for otherwise, from 0x80: Windows-1252's, as HTML reads them
const C1: [char; 32] = [
    '\u{20ac}', '\u{81}', '\u{201a}', '\u{192}', '\u{201e}', '\u{2026}', '\u{2020}', '\u{2021}',
    '\u{2c6}', '\u{2030}', '\u{160}', '\u{2039}', '\u{152}', '\u{8d}', '\u{17d}', '\u{8f}',
    '\u{90}', '\u{2018}', '\u{2019}', '\u{201c}', '\u{201d}', '\u{2022}', '\u{2013}', '\u{2014}',
    '\u{2dc}', '\u{2122}', '\u{161}', '\u{203a}', '\u{153}', '\u{9d}', '\u{17e}', '\u{178}',
];

/// The most characters of a name looked at
const NAME_CHARS: usize = 32;

/// Python's `html.unescape`. A number too long for Python to convert, which fails there, is past the last character
/// here, and U+FFFD as any such number is.
pub fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some((before, after)) = rest.split_once('&') {
        out.push_str(before);
        rest = match number(after, &mut out).or_else(|| name(after, &mut out)) {
            Some(rest) => rest,
            None => {
                out.push('&');
                after
            }
        };
    }
    out.push_str(rest);
    out
}

/// `#123;` or `#x7B;`, the `;` optional: its character is added, and what follows it returned
fn number<'a>(after: &'a str, out: &mut String) -> Option<&'a str> {
    let digits = after.strip_prefix('#')?;
    let (radix, digits) = match digits.strip_prefix(['x', 'X']) {
        Some(hex) => (16, hex),
        None => (10, digits),
    };
    let end = digits
        .find(|c: char| !c.is_digit(radix))
        .unwrap_or(digits.len());
    let (digits, rest) = digits.split_at_checked(end)?;
    if digits.is_empty() {
        return None;
    }
    let point = digits
        .chars()
        .filter_map(|c| c.to_digit(radix))
        .fold(0_u32, |n, digit| {
            n.saturating_mul(radix).saturating_add(digit)
        });
    match point {
        0 => out.push(char::REPLACEMENT_CHARACTER),
        0x80..=0x9f => out.extend(C1.get(usize::try_from(point - 0x80).ok()?)),
        // control characters and those no text is to hold: nothing
        0x01..=0x08 | 0x0b | 0x0e..=0x1f | 0x7f | 0xfdd0..=0xfdef => {}
        _ if point <= 0x10_ffff && point & 0xfffe == 0xfffe => {}
        _ => out.push(char::from_u32(point).unwrap_or(char::REPLACEMENT_CHARACTER)),
    }
    Some(rest.strip_prefix(';').unwrap_or(rest))
}

/// A named character, or the longest name its first characters spell: what it stands for is added, and what follows
/// the name, and its `;`, returned
fn name<'a>(after: &'a str, out: &mut String) -> Option<&'a str> {
    let end = after
        .char_indices()
        .take(NAME_CHARS)
        .find(|(_, c)| matches!(c, '\t' | '\n' | '\u{c}' | ' ' | '<' | '&' | '#' | ';'))
        .map_or_else(
            || {
                after
                    .char_indices()
                    .nth(NAME_CHARS)
                    .map_or(after.len(), |(at, _)| at)
            },
            |(at, _)| at,
        );
    if end == 0 {
        return None;
    }
    let semicolon = usize::from(after.get(end..)?.starts_with(';'));
    let (whole, rest) = after.split_at_checked(end + semicolon)?;
    if let Some(value) = stands_for(whole) {
        out.push_str(value);
        return Some(rest);
    }
    // a shorter name, of two characters at the least
    for (at, _) in whole.char_indices().rev() {
        if at < 2 {
            break;
        }
        let (start, left) = whole.split_at_checked(at)?;
        if let Some(value) = stands_for(start) {
            out.push_str(value);
            out.push_str(left);
            return Some(rest);
        }
    }
    None
}

fn stands_for(name: &str) -> Option<&'static str> {
    let at = ENTITIES
        .binary_search_by_key(&name, |(name, _)| name)
        .ok()?;
    ENTITIES.get(at).map(|(_, value)| *value)
}

/// A piece of a record's HTML as text, as 0.4.2's `strip_html` makes it: each tag a space, the entities read, and a
/// no-break space a space. A tag is a `<`, something holding no `<` or `>`, and a `>`.
pub fn strip(html: &str) -> String {
    let mut text = String::with_capacity(html.len());
    let mut rest = html;
    while let Some(open) = rest.find('<') {
        let (before, tag) = rest.split_at_checked(open).unwrap_or((rest, ""));
        text.push_str(before);
        let inside = tag.get(1..).unwrap_or("");
        match inside.find(['<', '>']) {
            Some(end) if end > 0 && inside.get(end..).is_some_and(|s| s.starts_with('>')) => {
                text.push(' ');
                rest = inside.get(end + 1..).unwrap_or("");
            }
            // no tag starts here: what was looked through holds no other `<`
            end => {
                let end = end.unwrap_or(inside.len());
                text.push('<');
                text.push_str(inside.get(..end).unwrap_or(""));
                rest = inside.get(end..).unwrap_or("");
            }
        }
    }
    text.push_str(rest);
    unescape(&text).replace('\u{a0}', " ")
}
