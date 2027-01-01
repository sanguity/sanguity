//! The lines of a claim

use super::super::parse::{
    NULL, Parse, field, looped, object, objects, shape, str_or_empty, text, words,
};
use super::super::value::{at, is_true};
use super::amounts::Sums;
use super::{denials, served};
use crate::import::ccda::heap;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop};
use pycompat::json::{Object, Value, py_str};
use pycompat::text::{decimal, first};

/// The codings of a concept, each of which is to be an object, as far as they are looked at
fn codings(cc: &Value) -> Result<impl Iterator<Item = Result<&Object, Stop>>, Stop> {
    let (items, others) = match cc {
        Value::Object(cc) => looped(cc, "coding")?,
        _ => (&[][..], 0),
    };
    if others > 0 {
        return Err(shape());
    }
    Ok(items.iter().map(|coding| match coding {
        Value::Object(coding) => Ok(coding),
        _ => Err(shape()),
    }))
}

/// A revenue code as the claims importers carry it: five digits, 0-padded; "" for none
fn revenue(cc: &Value) -> Result<String, Stop> {
    for coding in codings(cc)? {
        let code = str_or_empty(field(coding?, "code"));
        let digits = code.chars().take(6).count();
        if (3..=5).contains(&digits) && code.chars().all(|c| decimal(c).is_some()) {
            return Ok(format!("{}{code}", "0".repeat(5 - digits)));
        }
    }
    Ok(String::new())
}

/// The first code of a concept, "" for none
pub(super) fn code_of(cc: &Value) -> Result<String, Stop> {
    for coding in codings(cc)? {
        if let Some(code) = at(coding?, "code") {
            return Ok(py_str(code));
        }
    }
    Ok(String::new())
}

/// A concept's text or a coding's display, not a bare code
fn display(cc: &Value) -> Result<&Value, Stop> {
    let Value::Object(cc) = cc else {
        return Ok(&NULL);
    };
    if let Some(said) = at(cc, "text") {
        return Ok(said);
    }
    let mut codings = objects(cc, "coding")?;
    Ok(codings
        .find_map(|coding| at(coding, "display"))
        .unwrap_or(&NULL))
}

/// The lines of a claim, and what is held for them
pub(super) fn lines(
    parse: &mut Parse<'_>,
    items: &[&Object],
    institutional: bool,
    date: &str,
    b: &mut Budget,
) -> Result<(Vec<Value>, usize), Stop> {
    let (mut out, mut held) = (Vec::new(), 0);
    for item in items {
        let product = field(item, "productOrService");
        let billed_by = field(item, "revenue");
        let mut code = if institutional {
            revenue(billed_by)?
        } else {
            String::new()
        };
        if code.is_empty() {
            code = code_of(product)?;
        }
        if code.is_empty() {
            code = revenue(billed_by)?;
        }
        let mut said = display(product)?;
        if !is_true(said) {
            said = display(billed_by)?;
        }
        if !is_true(said) {
            said = words(product)?;
        }
        let desc = match said {
            Value::Str(s) => text(first(s, 140)),
            Value::Array(parts) => Value::Array(parts.iter().take(140).cloned().collect()),
            other if is_true(other) => return Err(shape()),
            _ => text(""),
        };
        let mut sums = Sums::default();
        // a currency and an amount too large are told by the claim's own sums
        sums.add(item, "adjudication", &mut 0, None, b)?;
        let billed = sums.0.get("submitted").copied().unwrap_or(0.0);
        let mut on = served(parse, Some(item), "start", b)?;
        if on.is_empty() {
            on = date;
        }
        let line = Value::Object(object([
            ("date", text(on)),
            ("desc", desc),
            ("code", Value::Str(code)),
            ("billed", Value::Float(billed)),
            ("denied", Value::Array(denials(item)?)),
        ]));
        let bytes = heap(&line) + RESULT_BYTES;
        b.hold(bytes)?;
        held += bytes;
        out.push(line);
    }
    Ok((out, held))
}

/// Whether a line says why it was denied
pub(super) fn denied_line(line: &Value) -> bool {
    matches!(line, Value::Object(line) if line.get("denied").is_some_and(is_true))
}
