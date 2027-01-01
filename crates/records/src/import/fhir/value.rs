//! A resource's values, as 0.4.2's `importers/fhir.py` reads them. A part that isn't shaped as FHIR's, where 0.4.2
//! fails on it, is [`FhirRefusal::Shape`].

use std::borrow::Cow;

use pycompat::json::{Object, Value, py_str};
use pycompat::text::{first, strip, upper};

use super::FhirRefusal;
use crate::calc::units::truthy;
use crate::keys::source::fhir_number_text;
use crate::labs::days::real;
use crate::labs::number::{Comparator, DecimalComma, Number, comparator, number_text};

/// The text of nothing
static EMPTY: Value = Value::Str(String::new());

/// Whether Python takes the value as true
pub(super) fn is_true(v: &Value) -> bool {
    truthy(Some(v))
}

/// The value at `key`, where it counts as true
pub(super) fn at<'a>(o: &'a Object, key: &str) -> Option<&'a Value> {
    o.get(key).filter(|v| is_true(v))
}

/// The value as an object, which is what a part that is looked into has to be
pub(super) fn object(v: &Value) -> Result<&Object, FhirRefusal> {
    match v {
        Value::Object(o) => Ok(o),
        _ => Err(FhirRefusal::Shape),
    }
}

/// The members of a list that is to hold objects, none where the value counts as false
pub(super) fn each(v: Option<&Value>) -> Result<&[Value], FhirRefusal> {
    match v {
        Some(Value::Array(items)) => Ok(items),
        Some(other) if is_true(other) => Err(FhirRefusal::Shape),
        _ => Ok(&[]),
    }
}

/// Readable text of a CodeableConcept, a bare Coding or a string: a value that counts as true in Python, or ""
pub fn text_of(cc: &Value) -> Result<&Value, FhirRefusal> {
    if !is_true(cc) {
        return Ok(&EMPTY);
    }
    match cc {
        Value::Str(_) => Ok(cc),
        Value::Array(items) => {
            for item in items {
                let said = text_of(item)?;
                if is_true(said) {
                    return Ok(said);
                }
            }
            Ok(&EMPTY)
        }
        _ => {
            let o = object(cc)?;
            if let Some(said) = at(o, "text").or_else(|| at(o, "display")) {
                return Ok(said);
            }
            let codings = each(o.get("coding"))?;
            for coding in codings {
                if let Some(said) = at(object(coding)?, "display") {
                    return Ok(said);
                }
            }
            for coding in codings {
                if let Some(code) = at(object(coding)?, "code") {
                    return Ok(code);
                }
            }
            Ok(&EMPTY)
        }
    }
}

/// [`text_of`] as text, "" where it isn't shaped as FHIR's concepts are
pub fn said(cc: &Value) -> String {
    text_of(cc).map_or_else(|_| String::new(), py_str)
}

/// The system of a coding, without a "/" at its end
pub(super) fn system_of(coding: &Object) -> Result<&str, FhirRefusal> {
    match at(coding, "system") {
        Some(Value::Str(system)) => Ok(system.trim_end_matches('/')),
        Some(_) => Err(FhirRefusal::Shape),
        None => Ok(""),
    }
}

/// The codes of a concept's codings, of one system where that is given
pub fn codes<'a>(cc: &'a Value, system: Option<&str>) -> Result<Vec<&'a Value>, FhirRefusal> {
    let Value::Object(o) = cc else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for coding in each(o.get("coding"))? {
        let coding = object(coding)?;
        if let Some(code) = at(coding, "code") {
            let wanted = match system {
                Some(system) => system_of(coding)? == system,
                None => true,
            };
            if wanted {
                out.push(code);
            }
        }
    }
    Ok(out)
}

/// A FHIR number: a JSON number, or one written as text
pub fn num(x: &Value) -> Option<Number> {
    match x {
        Value::Int(int) => int.to_f64().map(|value| Number { value, whole: true }),
        Value::Float(value) | Value::Decimal(value, _) => value.is_finite().then_some(Number {
            value: *value,
            whole: false,
        }),
        Value::Str(text) => number_text(text, DecimalComma::Unknown),
        _ => None,
    }
}

/// A value as it is shown: a decimal as the file wrote it, but for an exponent
pub fn fmt(x: &Value) -> String {
    fhir_number_text(x)
}

/// The first letter upper case, and "-" a space
pub fn cap(s: &str) -> String {
    let head = first(s, 1);
    let tail = s.get(head.len()..).unwrap_or_default();
    format!("{}{tail}", upper(head)).replace('-', " ")
}

/// A resource's Annotations' texts, one paragraph each
pub(super) fn notes(notes: &[Value]) -> String {
    let texts = notes.iter().filter_map(|n| match n {
        Value::Object(n) => match n.get("text") {
            Some(Value::Str(text)) => Some(strip(text)).filter(|text| !text.is_empty()),
            _ => None,
        },
        _ => None,
    });
    texts.collect::<Vec<_>>().join("\n\n")
}

/// A clinicalStatus or verificationStatus: a concept, or a plain string
pub fn status_of(x: &Value) -> Result<String, FhirRefusal> {
    let said = match x {
        Value::Str(_) => x,
        _ => text_of(x)?,
    };
    match said {
        Value::Str(said) => Ok(cap(said)),
        other if is_true(other) => Err(FhirRefusal::Shape),
        _ => Ok(String::new()),
    }
}

/// Whether `s` starts as `pattern` is written, where "0" stands for any ASCII digit
pub(super) fn starts_as(s: &str, pattern: &str) -> bool {
    s.len() >= pattern.len()
        && s.bytes().zip(pattern.bytes()).all(|(c, p)| match p {
            b'0' => c.is_ascii_digit(),
            _ => c == p,
        })
}

/// Seconds given to each "T08:30" that has none: one followed by an offset or by nothing
fn with_seconds(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 3);
    let mut taken = 0;
    for (t, _) in s.match_indices('T') {
        let end = t + "T00:00".len();
        let here = s.get(t..).is_some_and(|rest| starts_as(rest, "T00:00"));
        if here && matches!(s.as_bytes().get(end), None | Some(b'+' | b'-')) {
            out.push_str(s.get(taken..end).unwrap_or_default());
            out.push_str(":00");
            taken = end;
        }
    }
    out.push_str(s.get(taken..).unwrap_or_default());
    out
}

/// A date, dateTime or instant in the form `data.json` uses; none, and noted in `seen`, for one that isn't on the
/// calendar
pub fn iso(s: &Value, seen: &mut Vec<String>) -> Option<String> {
    let Value::Str(s) = s else {
        return None;
    };
    if s.is_empty() {
        return None;
    }
    let s = strip(s);
    let whole = |pattern: &str| s.len() == pattern.len() && starts_as(s, pattern);
    if whole("0000") {
        Some(format!("{s}-07-01T12:00:00"))
    } else if whole("0000-00") {
        real(&format!("{s}-15T12:00:00"), Some(seen))
    } else if whole("0000-00-00") {
        real(&format!("{s}T12:00:00"), Some(seen))
    } else if starts_as(s, "0000-00-00T00:00") {
        real(&with_seconds(&s.replace('Z', "+00:00")), Some(seen))
    } else {
        None
    }
}

/// The texts at `key`, one or a list of them, those that aren't empty
fn texts<'a>(o: &'a Object, key: &str) -> impl Iterator<Item = &'a str> {
    let given = match o.get(key) {
        Some(Value::Array(items)) => items.as_slice(),
        Some(one) => std::slice::from_ref(one),
        None => &[],
    };
    given.iter().filter_map(|x| match x {
        Value::Str(text) if !text.is_empty() => Some(text.as_str()),
        _ => None,
    })
}

/// A resource's name: a text, or the first of its HumanNames; "" without one
pub fn human(n: &Value) -> String {
    let n = match n {
        Value::Array(items) => items
            .iter()
            .find(|x| matches!(x, Value::Object(_) | Value::Str(_)))
            .unwrap_or(&EMPTY),
        _ => n,
    };
    match n {
        Value::Str(text) => text.clone(),
        Value::Object(o) => match o.get("text") {
            Some(Value::Str(text)) if !text.is_empty() => text.clone(),
            _ => {
                let parts = ["prefix", "given", "family"];
                let words: Vec<&str> = parts.iter().flat_map(|key| texts(o, key)).collect();
                words.join(" ")
            }
        },
        _ => String::new(),
    }
}

/// An Observation's value, or a component's
pub struct Amount<'a> {
    /// The value, where it is a number
    pub number: Option<Number>,
    /// A `valueInteger` that is no number, which 0.4.2 keeps as the value
    pub other: Option<&'a Value>,
    /// The value as reported: a text, but for a concept that holds something else, on which 0.4.2 fails once it
    /// reads it as a text
    pub reported: Cow<'a, Value>,
    /// The unit, "" for none
    pub unit: &'a Value,
}

impl<'a> Amount<'a> {
    fn text(reported: String) -> Amount<'a> {
        Amount {
            number: None,
            other: None,
            reported: Cow::Owned(Value::Str(reported)),
            unit: &EMPTY,
        }
    }
}

/// The object at `key`, none where what is there counts as false
fn part<'a>(o: &'a Object, key: &str) -> Result<Option<&'a Object>, FhirRefusal> {
    at(o, key).map(object).transpose()
}

/// A range's or a ratio's two quantities as they are shown, with `between` them
fn pair(o: &Object, keys: [&str; 2], between: &str) -> Result<String, FhirRefusal> {
    let mut out = Vec::new();
    for key in keys {
        let quantity = part(o, key)?;
        out.push(
            quantity
                .and_then(|q| q.get("value"))
                .map_or_else(String::new, fmt),
        );
    }
    Ok(out.join(between))
}

/// `valueQuantity`, where it gives a value
fn quantity(q: &Object, value: &Value) -> Result<(Option<Number>, String), FhirRefusal> {
    let sign = match at(q, "comparator") {
        Some(Value::Str(sign)) => sign,
        Some(_) => return Err(FhirRefusal::Shape),
        None => "",
    };
    let reported = format!("{sign}{}", fmt(value));
    let unread = !sign.is_empty() && comparator(&reported) == Comparator::None;
    Ok((num(value).filter(|_| !unread), reported))
}

pub fn value(o: &Object) -> Result<Amount<'_>, FhirRefusal> {
    if let Some(Value::Object(q)) = o.get("valueQuantity")
        && let Some(given) = q.get("value").filter(|v| **v != Value::Null)
    {
        let (number, reported) = quantity(q, given)?;
        return Ok(Amount {
            number,
            unit: at(q, "unit").or_else(|| at(q, "code")).unwrap_or(&EMPTY),
            ..Amount::text(reported)
        });
    }
    let plain = [
        "valueString",
        "valueInteger",
        "valueBoolean",
        "valueDateTime",
        "valueTime",
    ];
    for key in plain {
        if let Some(v) = o.get(key) {
            let mut amount = Amount::text(py_str(v));
            if key == "valueInteger" {
                match v {
                    Value::Null => {}
                    Value::Int(_) | Value::Float(_) | Value::Decimal(..) => amount.number = num(v),
                    _ => amount.other = Some(v),
                }
            } else if key == "valueBoolean" {
                amount = Amount::text(pycompat::text::lower(&py_str(v)));
            }
            return Ok(amount);
        }
    }
    if let Some(concept) = o.get("valueCodeableConcept") {
        return Ok(Amount {
            reported: Cow::Borrowed(text_of(concept)?),
            ..Amount::text(String::new())
        });
    }
    if let Some(Value::Object(range)) = o.get("valueRange") {
        let mut amount = Amount::text(pair(range, ["low", "high"], "-")?);
        for end in ["low", "high"] {
            if let Some(unit) = part(range, end)?.and_then(|q| at(q, "unit")) {
                amount.unit = unit;
                break;
            }
        }
        return Ok(amount);
    }
    if let Some(Value::Object(ratio)) = o.get("valueRatio") {
        return Ok(Amount::text(pair(
            ratio,
            ["numerator", "denominator"],
            ":",
        )?));
    }
    Ok(Amount::text(String::new()))
}
