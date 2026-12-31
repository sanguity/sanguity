//! Python's numbers as text, rounding and `float()`

use crate::float_repr;
use crate::text::{decimal, is_space};

/// The places after the point that the smallest float has: with more, `round()` gives the number back
const MOST_PLACES: i32 = 323;
/// With fewer, every float rounds to zero
const FEWEST_PLACES: i32 = -308;
/// The most significant digits a float's exact value has, less the one before the point
const EXACT: usize = 766;
/// The longest number `parse_float` reads, in characters
const LONGEST: usize = 10_000;

/// Python's `format(x, ".{digits}g")`, and with 6 digits its `:g`: `digits` significant digits (0 is taken as 1),
/// without the zeros at the end, with an exponent below 1e-4 and from 10 to the `digits`.
pub fn format_g(x: f64, digits: u8) -> String {
    if !x.is_finite() {
        return float_repr(x);
    }
    let digits = digits.max(1);
    // the exponent is the one after rounding: 999999.5 is 1e+06
    let scientific = format!("{x:.*e}", usize::from(digits - 1));
    let Some((mantissa, exponent)) = parts(&scientific) else {
        return scientific;
    };
    if (-4..i32::from(digits)).contains(&exponent) {
        let places = usize::try_from(i32::from(digits) - 1 - exponent).unwrap_or_default();
        without_zeros(&format!("{x:.places$}")).to_owned()
    } else {
        let sign = if exponent < 0 { '-' } else { '+' };
        let mantissa = without_zeros(mantissa);
        format!("{mantissa}e{sign}{:02}", exponent.unsigned_abs())
    }
}

/// Python's `format(x, ".{places}f")`: the exact value rounded, halfway to even, and zero keeps its sign.
pub fn format_fixed(x: f64, places: u8) -> String {
    if !x.is_finite() {
        return float_repr(x);
    }
    format!("{x:.*}", usize::from(places))
}

/// Python's `round(x, places)`: the exact value rounded at `places` after the point (before it, when negative),
/// halfway to even. Where the result is too large for a float, Python raises `OverflowError` and this gives infinity.
pub fn round_to(x: f64, places: i32) -> f64 {
    if !x.is_finite() || places > MOST_PLACES {
        return x;
    }
    if places < FEWEST_PLACES {
        return 0.0 * x;
    }
    match usize::try_from(places) {
        Ok(places) => read(&format!("{x:.places$}"), x),
        Err(_) => round_before_point(x, places.unsigned_abs()),
    }
}

/// `x` rounded to a multiple of 10 to the `zeros`, which is 1 to 308
fn round_before_point(x: f64, zeros: u32) -> f64 {
    let exact = format!("{x:.EXACT$e}");
    let Some((mantissa, exponent)) = parts(&exact) else {
        return x;
    };
    // how many of x's digits stand at or above 10 to the `zeros`
    let kept = exponent + 1 - zeros.cast_signed();
    match usize::try_from(kept) {
        Ok(0) => {
            // below 10 to the `zeros` and at least a tenth of it: up only when above half, as zero is the even one
            let mut digits = mantissa.bytes().filter(u8::is_ascii_digit);
            let first = digits.next().unwrap_or(b'0');
            let up = first > b'5' || first == b'5' && digits.any(|digit| digit != b'0');
            let rounded = if up {
                read(&format!("1e{zeros}"), x)
            } else {
                0.0
            };
            rounded.copysign(x)
        }
        Ok(kept) => read(&format!("{x:.*e}", kept - 1), x),
        Err(_) => 0.0_f64.copysign(x),
    }
}

/// The float a text written here reads back as; it always reads, so `otherwise` is never taken
fn read(written: &str, otherwise: f64) -> f64 {
    written.parse().unwrap_or(otherwise)
}

/// The mantissa and exponent of what `{:e}` writes for a finite number
fn parts(scientific: &str) -> Option<(&str, i32)> {
    let (mantissa, exponent) = scientific.split_once('e')?;
    Some((mantissa, exponent.parse().ok()?))
}

/// The number's text without the zeros ending its decimals, and without a point left bare
fn without_zeros(number: &str) -> &str {
    if number.contains('.') {
        number.trim_end_matches('0').trim_end_matches('.')
    } else {
        number
    }
}

/// Python's `float(s)`, or None where it raises `ValueError`. Of the spaces around the number it takes those of
/// `strip()` but U+001C to U+001F, which only `strip()` does.
///
/// Also None, where Python reads it, for a number over 10,000 characters without those spaces: Rust's own parse stops
/// counting an exponent's digits at about 65,535, so a far longer text would be silently read wrong.
pub fn parse_float(s: &str) -> Option<f64> {
    // as CPython: beyond ASCII, a space becomes ' ' and any script's decimal its digit; ASCII stays as it is
    let ascii = s
        .chars()
        .map(|c| match c {
            _ if c.is_ascii() => Some(c),
            _ if is_space(c) => Some(' '),
            _ => decimal(c).and_then(|digit| char::from_digit(u32::from(digit), 10)),
        })
        .collect::<Option<String>>()?;
    let number = ascii.trim_matches(|c| matches!(c, '\t'..='\r' | ' '));
    // all ASCII by now, so its bytes are its characters
    if number.len() > LONGEST {
        return None;
    }
    // `_` only between two digits
    let mut before = ' ';
    let mut chars = number.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '_' && !(before.is_ascii_digit() && chars.peek().is_some_and(char::is_ascii_digit))
        {
            return None;
        }
        before = c;
    }
    // Rust's own takes the same numbers, `inf`, `infinity` and `nan` in any case, and rounds alike
    number.replace('_', "").parse().ok()
}
