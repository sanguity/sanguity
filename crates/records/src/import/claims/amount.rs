//! Amounts of money and their currencies

use std::collections::BTreeSet;
use std::fmt;

use pycompat::json::Value;
use pycompat::number::round_to;
use pycompat::text::{is_space, is_word, lower, strip};

use crate::import::csv::header::norm;
use crate::labs::number::{DecimalComma, Number, grouped, number_text};

/// The largest amount of money a record holds: sums of millions of them stay finite
const MAX_MONEY: f64 = 1e12;

/// The signs that name a currency, with its code
const SIGNS: [(&str, &str); 5] = [
    ("US$", "USD"),
    ("$", "USD"),
    ("€", "EUR"),
    ("£", "GBP"),
    ("¥", "JPY"),
];

/// An amount typed with a comma or a space that is neither in thousands nor a decimal comma
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MoneyCommas;

impl fmt::Display for MoneyCommas {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(
            "write commas only between thousands and a point before the cents, such as 1,250.00 \
             or 12.50",
        )
    }
}

impl std::error::Error for MoneyCommas {}

/// The amount a value of a record says, from `12.5`, `"12.50"`, `"($5.00)"` or `{"value": 12.5}`, rounded to cents
/// (0.4.2's `money`): 0.0 where there is none or it can't be read, and none past the largest amount a record holds
pub fn of(value: &Value) -> Option<f64> {
    match amount(value).0 {
        Some(x) if x.is_finite() && too_much(x) => None,
        Some(x) if x.is_finite() => Some(round_to(x, 2)),
        _ => Some(0.0),
    }
}

/// Whether a value is a text that isn't an amount, which [`of`] takes for 0.0
pub fn unread(value: &Value) -> bool {
    amount(value).1
}

/// The number a value says, and whether it is a text that isn't one
fn amount(value: &Value) -> (Option<f64>, bool) {
    let value = match value {
        Value::Object(map) => map.get("value").unwrap_or(&Value::Null),
        _ => value,
    };
    let text = match value {
        Value::Int(n) => return (Some(n.to_f64().unwrap_or(f64::INFINITY)), false),
        Value::Float(x) | Value::Decimal(x, _) => return (Some(*x), false),
        Value::Str(text) => text,
        _ => return (None, false),
    };
    if let Some(n) = number_text(text, DecimalComma::Unknown) {
        return (Some(n.value), false);
    }
    let text = strip(text);
    if ["", "-", "—", "–", "n/a"].contains(&lower(text).as_str()) {
        return (None, false);
    }
    // as one typed: "$1,250.00", "($5.00)"
    let inside = text.strip_prefix('(').and_then(|t| t.strip_suffix(')'));
    // one typed with its commas out of place is no amount either
    let n = money_text(inside.unwrap_or(text)).ok().flatten();
    // a whole zero has no sign to turn
    let n = n.map(|n| match inside {
        Some(_) if !(n.whole && n.value == 0.0) => -n.value,
        _ => n.value,
    });
    (n, n.is_none())
}

/// Whether a text is ASCII digits alone, and at least one
fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

/// An amount of money as typed, once `$` and the spaces at its ends are gone (0.4.2's `money_text`). A space inside
/// stands only between groups of three digits ("1 250"); a comma before groups of three digits is in thousands
/// ("12,500.00"), one before one or two digits at the end is a decimal comma ("12,50"). Any other comma or space is
/// [`MoneyCommas`]. None for what isn't an amount; a leading "-" is kept.
pub fn typed(text: &str) -> Result<Option<f64>, MoneyCommas> {
    Ok(money_text(text)?.map(|n| n.value))
}

/// [`typed`], keeping whether the number is a whole one
fn money_text(text: &str) -> Result<Option<Number>, MoneyCommas> {
    let t = text.replace('$', "");
    let t = strip(&t);
    let (negative, t) = match t.strip_prefix('-') {
        Some(rest) => (true, rest.trim_start_matches(is_space)),
        None => (false, t),
    };
    let grouped_text;
    let t = if t.contains(|c| c == ',' || is_space(c)) {
        grouped_text = ungrouped(t)?;
        grouped_text.as_str()
    } else {
        t
    };
    let (whole, cents) = t.split_once('.').unwrap_or((t, ""));
    if (whole.is_empty() && cents.is_empty())
        || (!whole.is_empty() && !digits(whole))
        || (!cents.is_empty() && !digits(cents))
    {
        return Ok(None);
    }
    let point = if cents.is_empty() { "" } else { "." };
    let n = number_text(&format!("{whole}{point}{cents}"), DecimalComma::No);
    Ok(n.map(|n| Number {
        value: if negative && !(n.whole && n.value == 0.0) {
            -n.value
        } else {
            n.value
        },
        ..n
    }))
}

/// A text with a comma or a space in it, written with a point alone
fn ungrouped(t: &str) -> Result<String, MoneyCommas> {
    if let Some((head, tail)) = t.split_once(',')
        && digits(head)
        && digits(tail)
        && tail.len() <= 2
    {
        return Ok(format!("{head}.{tail}"));
    }
    let (whole, cents) = match t.split_once('.') {
        Some((whole, cents)) => (whole, Some(cents)),
        None => (t, None),
    };
    let separator = if whole.contains(',') { ',' } else { ' ' };
    let mut groups = whole.split(separator);
    let first = groups.next().unwrap_or_default();
    let mut rest = groups.peekable();
    let thousands = digits(first)
        && first.len() <= 3
        && !first.starts_with('0')
        && rest.peek().is_some()
        && rest.all(|g| g.len() == 3 && digits(g))
        && cents.is_none_or(|c| c.is_empty() || digits(c));
    if !thousands {
        return Err(MoneyCommas);
    }
    let whole = whole.replace(separator, "");
    Ok(match cents {
        Some(cents) => format!("{whole}.{cents}"),
        None => whole,
    })
}

/// Whether a number is past the largest amount a record holds, either way
pub fn too_much(amount: f64) -> bool {
    amount.abs() > MAX_MONEY
}

/// A spreadsheet's cell without its currency signs, its codes in either case, and its spaces
fn bare(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(c) = rest.chars().next() {
        if let Some(after) = ["USD", "EUR", "GBP"]
            .iter()
            .find_map(|code| after_code(rest, code))
        {
            rest = after;
            continue;
        }
        if !(matches!(c, '$' | '€' | '£' | '¥') || is_space(c)) {
            out.push(c);
        }
        rest = rest.get(c.len_utf8()..).unwrap_or_default();
    }
    out
}

/// What follows `code` where `text` starts with it in any case, as Python's `re.I` matches it: "ſ" is an "s"
fn after_code<'a>(text: &'a str, code: &str) -> Option<&'a str> {
    let mut chars = text.chars();
    for want in code.chars() {
        let c = chars.next()?;
        if !(c.eq_ignore_ascii_case(&want) || (want == 'S' && c == 'ſ')) {
            return None;
        }
    }
    Some(chars.as_str())
}

/// An amount from a spreadsheet's cell, "$1,234.56", "1.234,56", "(12.00)" or "-12" (0.4.2's `claims_csv._money`):
/// 0.0 for an empty one or a dash, none for one that can't be read. Beside decimal commas "1.250" is in thousands;
/// `before` reads it as 1.25, as releases up to 0.4.0 did, whose stored keys are made of that reading.
pub fn cell(text: &str, decimal_comma: DecimalComma, before: bool) -> Option<f64> {
    let s = bare(text);
    let negative = s.starts_with('(') && s.ends_with(')');
    let mut s = s.trim_matches(['(', ')']).to_owned();
    if ["", "-", "—", "–", "n/a", "N/A"].contains(&s.as_str()) {
        return Some(0.0);
    }
    let unsigned = s.strip_prefix(['-', '+']).unwrap_or(&s);
    // money has two decimals, so three digits after each point are thousands (one grouped by commas has no point)
    if decimal_comma == DecimalComma::Yes && !before && grouped(unsigned) {
        s = s.replace('.', "");
    }
    let x = number_text(&s, decimal_comma)?.value;
    Some(round_to(if negative { -x } else { x }, 2))
}

/// A text as Python's `upper()` leaves it, as far as a search for a currency goes: every letter that becomes an ASCII
/// one, and every character whose first or last is then a word character where it wasn't, or the other way round.
/// Other characters stay as they are, which the search takes alike.
fn upper(text: &str) -> Vec<char> {
    let mut out = Vec::with_capacity(text.len());
    for c in text.chars() {
        let more = match c {
            'ß' => "SS",
            'ı' => "I",
            'ŉ' => "ʼN",
            'ſ' => "S",
            'ǰ' => "J\u{30c}",
            '\u{345}' => "Ι",
            'ẖ' => "H\u{331}",
            'ẗ' => "T\u{308}",
            'ẘ' => "W\u{30a}",
            'ẙ' => "Y\u{30a}",
            'ẚ' => "Aʾ",
            // Greek letters that become a capital and a mark after it
            'ΐ' | 'ΰ' | 'ὐ' | 'ὒ' | 'ὔ' | 'ὖ' | 'ᾶ' | 'ῆ' | 'ῒ' | '\u{1fd3}' | 'ῖ' | 'ῗ' | 'ῢ'
            | '\u{1fe3}' | 'ῤ' | 'ῦ' | 'ῧ' | 'ῶ' => "Α\u{342}",
            'ﬀ' => "FF",
            'ﬁ' => "FI",
            'ﬂ' => "FL",
            'ﬃ' => "FFI",
            'ﬄ' => "FFL",
            'ﬅ' | 'ﬆ' => "ST",
            _ => {
                out.push(c.to_ascii_uppercase());
                continue;
            }
        };
        out.extend(more.chars());
    }
    out
}

fn code_of(written: &str) -> String {
    SIGNS
        .iter()
        .find(|(sign, _)| *sign == written)
        .map_or(written, |(_, code)| code)
        .to_owned()
}

fn is_code(chars: &[char]) -> bool {
    chars.len() == 3 && chars.iter().all(char::is_ascii_uppercase)
}

/// The currency code a Currency column's cell is, as a code ("eur") or a sign ("€"); none for words
pub fn currency_cell(text: &str) -> Option<String> {
    let t = upper(strip(text));
    let written: String = t.iter().collect();
    (SIGNS.iter().any(|(sign, _)| *sign == written) || is_code(&t)).then(|| code_of(&written))
}

/// The currency code an amount as written ("€12.50", "12.50 GBP") names; none where it says none
pub fn currency_of(text: &str) -> Option<String> {
    let t = upper(text);
    let word = |i: Option<usize>| i.and_then(|i| t.get(i)).is_some_and(|&c| is_word(c));
    (0..t.len()).find_map(|at| {
        let rest = t.get(at..)?;
        if rest.starts_with(&['U', 'S', '$']) {
            return Some(code_of("US$"));
        }
        if let Some(c @ ('$' | '€' | '£' | '¥')) = rest.first() {
            return Some(code_of(&c.to_string()));
        }
        let code = rest.get(..3)?;
        (is_code(code) && !word(at.checked_sub(1)) && !word(at.checked_add(3)))
            .then(|| code.iter().collect())
    })
}

/// The index of a spreadsheet's Currency column: one headed so that none of the columns already `taken` is
pub fn currency_column(header: &[String], taken: &[usize]) -> Option<usize> {
    header
        .iter()
        .enumerate()
        .find(|(i, h)| !taken.contains(i) && ["currency", "currency code"].contains(&&*norm(h)))
        .map(|(i, _)| i)
}

/// The Currency column's index where each of its filled cells is a code or a sign, else none: the column is then named
/// among those not read
pub fn currency_read<'a>(
    column: Option<usize>,
    rows: impl IntoIterator<Item = &'a [String]>,
) -> Option<usize> {
    let column = column?;
    let other = rows.into_iter().any(|row| {
        row.get(column)
            .is_some_and(|c| !strip(c).is_empty() && currency_cell(c).is_none())
    });
    (!other).then_some(column)
}

/// The currencies a row names: in its Currency column (`column`), else by its amounts' own signs and codes
pub fn row_currencies(
    cells: &[String],
    column: Option<usize>,
    amounts: &[&str],
) -> BTreeSet<String> {
    match column
        .and_then(|i| cells.get(i))
        .and_then(|c| currency_cell(c))
    {
        Some(said) => BTreeSet::from([said]),
        None => amounts.iter().filter_map(|a| currency_of(a)).collect(),
    }
}
