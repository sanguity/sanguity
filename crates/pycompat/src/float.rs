//! Python's `repr(float)`.

/// Exactly Python 3.12's `repr(value)`: the shortest digits that read back as `value` (of two as short, the nearer,
/// and halfway between them the one ending in an even digit), with an exponent below 1e-4 and from 1e16.
pub fn float_repr(value: f64) -> String {
    if value.is_nan() {
        return "nan".to_owned();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.to_owned();
    }
    // `{:e}` gives how many digits are needed, but of two candidates halfway it takes the higher. With that many
    // digits asked for, Rust rounds halfway to even, as Python does; next to a power of two the nearest such number
    // may read back as another float, and then `{:e}`'s is the only one.
    let shortest = format!("{value:e}");
    let digits = shortest
        .bytes()
        .take_while(|&byte| byte != b'e')
        .filter(u8::is_ascii_digit)
        .count();
    let nearest = format!("{value:.*e}", digits.saturating_sub(1));
    if nearest
        .parse::<f64>()
        .is_ok_and(|back| back.to_bits() == value.to_bits())
    {
        as_python(&nearest)
    } else {
        as_python(&shortest)
    }
}

/// A finite number as Rust's `{:e}` writes it ("-1.25e-7"), laid out by Python's rule
fn as_python(scientific: &str) -> String {
    // `{:e}` of a finite number always has both parts: otherwise it is given back as it came
    let Some((mantissa, exponent)) = scientific.split_once('e') else {
        return scientific.to_owned();
    };
    let Ok(exponent) = exponent.parse::<i32>() else {
        return scientific.to_owned();
    };
    if !(-4..16).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{mantissa}e{sign}{:02}", exponent.unsigned_abs());
    }
    let (minus, mantissa) = match mantissa.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", mantissa),
    };
    let digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
    let places = exponent.unsigned_abs() as usize;
    if exponent < 0 {
        return format!("{minus}0.{}{digits}", "0".repeat(places.saturating_sub(1)));
    }
    let point = places + 1;
    match digits.split_at_checked(point) {
        Some((whole, fraction)) if !fraction.is_empty() => format!("{minus}{whole}.{fraction}"),
        _ => format!(
            "{minus}{digits}{}.0",
            "0".repeat(point.saturating_sub(digits.len()))
        ),
    }
}
