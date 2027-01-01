//! Observations measured at home, read into a watch summary instead of the records:
//!
//! - a home reading: one the Patient measured (their performer) of blood pressure, body temperature, blood oxygen or
//!   glucose. Its source is the device that took it, its app the one it came through, and one with no device was typed
//!   in;
//! - Sanguity's own export's codes: the phone's daily measures into `metrics`, an ECG into `ecg` with its waveform's
//!   samples, an irregular rhythm notification into `ecg`; its cycle records are left out, and counted.

use std::borrow::Cow;

use indexmap::IndexMap;
use pycompat::json::{Object, Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{first, lower};

use super::load::Hit;
use super::parse::{
    NULL, Parse, field, looped, object, objects, part, records, shape, size, str_or_empty, text,
};
use super::ranges::number;
use super::value::{at, codes, is_true, num, text_of};
use crate::import::ccda::heap;
use crate::import::limits::{RESULT_BYTES, SERIES_BYTES};
use crate::import::{Budget, Stop, Warning};
use crate::labs::number::whole;
use crate::labs::row::block;
use crate::watch::ecg::{self, MAX_SAMPLES, Number as Sample, Wave};

const LOINC: &str = "http://loinc.org";
const DOC: &str = "https://github.com/sanguity/sanguity/blob/main/docs/fhir-export.md";
/// The code system of Sanguity's own export for what no standard code says
fn measures() -> String {
    format!("{DOC}#measures")
}
/// The codes of ECGs from devices that follow IEEE 11073
const MDC: &str = "urn:oid:2.16.840.1.113883.6.24";
/// A home reading's LOINC code, by the order of the codes, and its list in the summary
const READINGS: [(&str, &str); 9] = [
    ("14743-9", "glucose_readings"),
    ("15074-8", "glucose_readings"),
    ("2339-0", "glucose_readings"),
    ("2708-6", "spo2_readings"),
    ("41653-7", "glucose_readings"),
    ("55284-4", "bp_readings"),
    ("59408-5", "spo2_readings"),
    ("8310-5", "temp_readings"),
    ("85354-9", "bp_readings"),
];
/// A reading with no device is the person's own
const TYPED_IN: &str = "Typed in";

struct Metric {
    name: Value,
    unit: Value,
    group: Value,
    /// By day, or by minute for a meter's
    points: std::collections::BTreeMap<String, Value>,
}

/// What was measured at home
#[derive(Default)]
pub(super) struct Home {
    metrics: IndexMap<String, Metric>,
    lists: IndexMap<&'static str, Vec<Vec<Value>>>,
    ecg: Vec<(String, Value)>,
    waves: IndexMap<String, Wave>,
    cycle: usize,
}

/// The code a concept gives in one of the export's systems
fn code<'a>(cc: &'a Value, system: &str) -> Result<Option<&'a Value>, Stop> {
    let Value::Object(cc) = cc else {
        return Ok(None);
    };
    Ok(objects(cc, "coding")?
        .filter(|c| matches!(field(c, "system"), Value::Str(s) if s == system))
        .find_map(|c| at(c, "code")))
}

/// [`code`] in the measures' system, as a text
fn measure(cc: &Value) -> Result<Option<&Value>, Stop> {
    code(cc, &measures())
}

/// Whether the Patient is one of a record's performers
fn by_patient<'s>(p: &Parse<'s>, o: &Object, hit: Hit<'s>) -> Result<bool, Stop> {
    let (performers, _) = looped(o, "performer")?;
    for performer in performers {
        if p.get_of(performer, hit, &["Patient"])?.is_some() {
            return Ok(true);
        }
        if let Value::Object(performer) = performer
            && str_or_empty(field(performer, "reference")).starts_with("Patient/")
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// The source and the app of a reading
fn device<'s>(
    p: &Parse<'s>,
    o: &Object,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<(Value, Value), Stop> {
    let Value::Object(reference) = field(o, "device") else {
        return Ok((Value::Null, text(TYPED_IN)));
    };
    let found = p.get(field(o, "device"), hit)?;
    let empty = Object::new();
    let device = match found {
        Some(found) => p.object(found)?,
        None => &empty,
    };
    // one device may be named by many readings
    b.cells(size(device))?;
    let names: Vec<&Object> = objects(device, "deviceName")?
        .filter(|n| at(n, "name").is_some())
        .collect();
    let mut source = names
        .iter()
        .find(|n| matches!(field(n, "type"), Value::Str(t) if t == "user-friendly-name"))
        .map(|n| field(n, "name").clone())
        .unwrap_or(Value::Null);
    let mut app = None;
    'props: for prop in objects(device, "property")? {
        if measure(field(prop, "type"))?.is_some_and(|c| c == &text("app")) {
            for value in objects(prop, "valueCode")? {
                if let Some(said) = at(value, "text") {
                    app = Some(said.clone());
                    break 'props;
                }
            }
        }
    }
    if names.is_empty() && app.is_none() {
        source = at(reference, "display").cloned().unwrap_or(Value::Null);
    }
    let app = app.unwrap_or_else(|| match names.first() {
        Some(head) if !is_true(&source) => field(head, "name").clone(),
        _ => text("FHIR"),
    });
    Ok((source, app))
}

/// A Quantity's value, in mg/dL for glucose or °C for temperature when it is in another unit
fn quantity(q: &Value, to: &str) -> Result<Value, Stop> {
    let Value::Object(q) = q else {
        return Ok(Value::Null);
    };
    let given = field(q, "value");
    let Some(v) = num(given) else {
        return Ok(Value::Null);
    };
    let unit = at(q, "code").or_else(|| at(q, "unit"));
    let unit = lower(&unit.map_or_else(String::new, py_str));
    Ok(match (to, unit.as_str()) {
        ("C", "[degf]" | "°f" | "degf" | "f") => {
            Value::Float(round_to((v.value - 32.0) * 5.0 / 9.0, 2))
        }
        ("mg/dL", "mmol/l" | "mmol/l{glucose}") => Value::Float(round_to(v.value * 18.0156, 1)),
        _ => number(given),
    })
}

/// The value of the first component of this LOINC code
fn component_value<'a>(components: &[(Vec<&Value>, &'a Object)], code: &str) -> &'a Value {
    // the last of those with a code stands for it
    let found = components
        .iter()
        .rev()
        .find(|(codes, _)| codes.iter().any(|c| *c == &text(code)));
    found.map_or(&NULL, |(_, c)| field(c, "valueQuantity"))
}

/// A reading of the Patient's, into its list; false to leave the record to the records
fn reading<'s>(
    p: &mut Parse<'s>,
    o: &'s Object,
    hit: Hit<'s>,
    raw: &Value,
    b: &mut Budget,
) -> Result<bool, Stop> {
    let mut loinc = codes(field(o, "code"), Some(LOINC)).map_err(|_| shape())?;
    loinc.retain(|c| !matches!(c, Value::Null));
    if loinc
        .iter()
        .any(|c| matches!(c, Value::Array(_) | Value::Object(_)))
    {
        return Err(shape());
    }
    // Python can't put a text and a number in order
    let texts = loinc.iter().filter(|c| matches!(c, Value::Str(_))).count();
    if texts > 0 && texts < loinc.len() {
        return Err(shape());
    }
    let list = READINGS
        .iter()
        .find(|(code, _)| loinc.iter().any(|c| *c == &text(code)))
        .map(|(_, list)| *list);
    let t = p.iso(raw, b)?;
    let (Some(list), Some(t)) = (list, t) else {
        return Ok(false);
    };
    let (source, app) = device(p, o, hit, b)?;
    let mut components = Vec::new();
    for c in objects(o, "component")? {
        let codes = codes(field(c, "code"), Some(LOINC)).map_err(|_| shape())?;
        if codes
            .iter()
            .any(|c| matches!(c, Value::Array(_) | Value::Object(_)))
        {
            return Err(shape());
        }
        components.push((codes, c));
    }
    let row = if list == "bp_readings" {
        let value = |code| quantity(component_value(&components, code), "");
        let (systolic, diastolic) = (value("8480-6")?, value("8462-4")?);
        if systolic == Value::Null || diastolic == Value::Null {
            return Ok(false);
        }
        vec![text(&t), systolic, diastolic, value("8867-4")?, source, app]
    } else {
        let to = match list {
            "temp_readings" => "C",
            "glucose_readings" => "mg/dL",
            _ => "",
        };
        let value = quantity(field(o, "valueQuantity"), to)?;
        if value == Value::Null {
            return Ok(false);
        }
        let mut row = vec![text(&t), value, source, app];
        if list == "glucose_readings" {
            let mut meal = Value::Null;
            for (_, c) in &components {
                if measure(field(c, "code"))?.is_some_and(|code| code == &text("meal")) {
                    meal = measure(field(c, "valueCodeableConcept"))?
                        .cloned()
                        .unwrap_or(Value::Null);
                    break;
                }
            }
            row.push(meal);
        }
        row
    };
    let bytes = block(row.len() * size_of::<Value>()) + row.iter().map(heap).sum::<usize>();
    b.hold(bytes + RESULT_BYTES)?;
    p.home.lists.entry(list).or_default().push(row);
    Ok(true)
}

/// A daily measure of the export's, or a meter's reading
fn metric(p: &mut Parse, o: &Object, k: &str, raw: &Value, b: &mut Budget) -> Result<(), Stop> {
    let Value::Object(q) = field(o, "valueQuantity") else {
        return Ok(());
    };
    let given = field(q, "value");
    if num(given).is_none() || !is_true(raw) {
        return Ok(());
    }
    let mut group = text("");
    let (categories, _) = looped(o, "category")?;
    let groups = format!("{DOC}#measure-groups");
    for category in categories {
        if let Some(code) = code(category, &groups)? {
            group = code.clone();
            break;
        }
    }
    let mut name = None;
    if let Value::Object(cc) = field(o, "code") {
        let system = measures();
        for coding in records(cc, "coding")? {
            let Value::Object(coding) = coding else {
                return Err(shape());
            };
            if matches!(field(coding, "system"), Value::Str(s) if *s == system)
                && let Some(display) = at(coding, "display")
            {
                name = Some(display.clone());
                break;
            }
        }
    }
    let name = match name {
        Some(name) => name,
        None => {
            let said = text_of(field(o, "code")).map_err(|_| shape())?;
            if is_true(said) { said.clone() } else { text(k) }
        }
    };
    let Value::Str(raw) = raw else {
        return Err(shape());
    };
    let day = first(raw, if k == "glucose_meter" { 16 } else { 10 });
    let unit = at(q, "unit").or_else(|| at(q, "code"));
    if !p.home.metrics.contains_key(k) {
        let bytes = heap(&name) + heap(&group) + 2 * block(k.len());
        b.hold(bytes + unit.map_or(0, heap) + RESULT_BYTES)?;
    }
    let metric = p
        .home
        .metrics
        .entry(k.to_owned())
        .or_insert_with(|| Metric {
            name,
            unit: unit.cloned().unwrap_or_else(|| text("")),
            group,
            points: std::collections::BTreeMap::new(),
        });
    // its place in the map, and in the list made of the map while that still stands
    let listed = size_of::<Value>() + block(2 * size_of::<Value>());
    b.hold(block(day.len()) + listed + RESULT_BYTES)?;
    metric.points.insert(day.to_owned(), number(given));
    Ok(())
}

/// A sampled waveform's numbers, none where one of them is no number or there are none
fn samples(data: &str) -> Option<Vec<Sample>> {
    let mut out = Vec::new();
    for x in data
        .split(pycompat::text::is_space)
        .filter(|x| !x.is_empty())
        .take(MAX_SAMPLES)
    {
        let n = num(&text(x))?;
        out.push(if n.whole && n.value.abs() < 9e15 {
            Sample::Int(n.value as i64)
        } else {
            Sample::Float(n.value)
        });
    }
    (!out.is_empty()).then_some(out)
}

/// The first of a Device's versions
fn software(device: Option<&Object>) -> Result<Value, Stop> {
    let Some(device) = device else {
        return Ok(Value::Null);
    };
    let found = objects(device, "version")?.find_map(|v| at(v, "value"));
    Ok(found.cloned().unwrap_or(Value::Null))
}

/// An ECG, or an irregular rhythm notification
fn recording<'s>(
    p: &mut Parse<'s>,
    o: &'s Object,
    hit: Hit<'s>,
    rhythm: bool,
    b: &mut Budget,
) -> Result<(), Stop> {
    let period = part(o, "effectivePeriod")?;
    let within = |key| period.map_or(&NULL, |period| field(period, key));
    let when = |v: &Value| match v {
        Value::Str(s) => ecg::when(s),
        _ => None,
    };
    let from = match period.and_then(|period| at(period, "start")) {
        Some(from) => from,
        None => field(o, "effectiveDateTime"),
    };
    let Some(from) = when(from) else {
        return Ok(());
    };
    let to = Some(within("end")).filter(|v| is_true(v)).and_then(when);
    let device_of = match field(o, "device") {
        Value::Object(_) => p.get(field(o, "device"), hit)?,
        _ => None,
    };
    let device_of = match device_of {
        Some(found) => Some(p.object(found)?),
        None => None,
    };
    let (source, app) = device(p, o, hit, b)?;
    let kind = if rhythm { "rhythm" } else { "ecg" };
    let (Some(key), Some(start)) = (ecg::key(kind, &from), from.to_utc()) else {
        return Err(shape());
    };
    let mut e = object([
        ("key", text(&key)),
        (
            "type",
            text(if rhythm { "irregular_rhythm" } else { "ecg" }),
        ),
        ("start", text(&start.isoformat())),
    ]);
    if let Some(to) = to {
        let to = to.to_utc().ok_or_else(shape)?;
        e.insert("end", text(&to.isoformat()));
    }
    if !rhythm {
        let mut heart = Value::Null;
        for c in objects(o, "component")? {
            let loinc = codes(field(c, "code"), Some(LOINC)).map_err(|_| shape())?;
            if loinc.iter().any(|code| *code == &text("8867-4")) {
                let q = part(c, "valueQuantity")?;
                heart = q.map_or(Value::Null, |q| number(field(q, "value")));
                break;
            }
        }
        let wave = objects(o, "component")?.find_map(|c| match field(c, "valueSampledData") {
            Value::Object(sampled) => Some((c, sampled)),
            _ => None,
        });
        let said = text_of(field(o, "valueCodeableConcept")).map_err(|_| shape())?;
        let classification = if is_true(said) {
            said.clone()
        } else {
            at(o, "valueString").cloned().unwrap_or(Value::Null)
        };
        let symptoms = objects(o, "note")?.find_map(|n| match field(n, "text") {
            Value::Str(t) => t.strip_prefix("Symptoms: ").map(text),
            _ => None,
        });
        e.insert("classification", classification);
        e.insert("avg_hr", heart);
        e.insert("symptoms", symptoms.unwrap_or(Value::Null));
        e.insert("software", software(device_of)?);
        if let Some((component, sampled)) = wave {
            let data = match field(sampled, "data") {
                Value::Str(data) => Cow::Borrowed(data.as_str()),
                other => Cow::Owned(str_or_empty(other)),
            };
            b.cells(data.len() / 16)?;
            // what the samples take while they are read
            let reading = data.len().min(MAX_SAMPLES * 32) / 2 * size_of::<Sample>();
            b.hold(reading)?;
            let samples = samples(&data);
            let period = num(field(sampled, "period")).filter(|p| p.value != 0.0);
            if let (Some(samples), Some(period)) = (samples, period) {
                let rate = round_to(1000.0 / period.value, 3);
                if !rate.is_finite() {
                    return Err(shape());
                }
                let rate = if rate == rate.trunc() && rate.abs() < 9e15 {
                    (Sample::Int(rate as i64), whole(rate))
                } else {
                    (Sample::Float(rate), Value::Float(rate))
                };
                let lead = text_of(field(component, "code")).map_err(|_| shape())?;
                let lead = is_true(lead).then(|| lead.clone());
                e.insert("lead", lead.clone().unwrap_or(Value::Null));
                e.insert("rate", rate.1);
                e.insert("samples", super::parse::count(samples.len()));
                e.insert("unit", text("µV"));
                e.insert("wave", Value::Bool(true));
                let lead = lead.as_ref().map(py_str);
                let words = lead.as_ref().map_or(0, |lead| block(lead.len()));
                let wave = Wave::new(key.clone(), Some(rate.0), Some(lead), samples);
                b.hold(wave.bytes() + words + 2 * block(key.len()) + SERIES_BYTES)?;
                p.home.waves.insert(key.clone(), wave);
            }
            b.release(reading);
        }
    }
    e.insert("device", source);
    let named = !matches!(&app, Value::Str(a) if a == TYPED_IN || a == "FHIR");
    e.insert("via", if named { app } else { Value::Null });
    let e: Object = e
        .iter()
        .filter(|(_, v)| !matches!(v, Value::Null))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    let e = Value::Object(e);
    b.hold(heap(&e) + RESULT_BYTES)?;
    p.home.ecg.push((start.isoformat(), e));
    Ok(())
}

/// An Observation that is measured at home or is one of the export's own, into the summary; false to leave it to the
/// records
pub(super) fn add<'s>(p: &mut Parse<'s>, hit: Hit<'s>, b: &mut Budget) -> Result<bool, Stop> {
    let o = p.object(hit)?;
    let coded = field(o, "code");
    let k = measure(coded)?;
    let mut raw = at(o, "effectiveDateTime");
    if raw.is_none() {
        raw = part(o, "effectivePeriod")?.and_then(|period| at(period, "start"));
    }
    let raw = raw.unwrap_or(&NULL);
    let k = match k {
        Some(Value::Str(k)) => Some(k.as_str()),
        Some(_) => return Err(shape()),
        None => None,
    };
    if k.is_some_and(|k| k.starts_with("cycle_")) {
        p.home.cycle += 1;
        return Ok(true);
    }
    let mut from_device = false;
    let rhythm = k == Some("irregular_rhythm");
    if !(k == Some("ecg") || rhythm) {
        let codings = match at_part(coded)? {
            Some(cc) => objects(cc, "coding")?.collect(),
            None => Vec::new(),
        };
        if codings
            .iter()
            .any(|c| matches!(field(c, "system"), Value::Array(_) | Value::Object(_)))
        {
            return Err(shape());
        }
        from_device = codings
            .iter()
            .any(|c| matches!(field(c, "system"), Value::Str(s) if s == MDC))
            && by_patient(p, o, hit)?;
    }
    if k == Some("ecg") || rhythm || from_device {
        recording(p, o, hit, rhythm, b)?;
        return Ok(true);
    }
    if let Some(k) = k.filter(|k| !k.is_empty() && *k != "app" && *k != "meal") {
        metric(p, o, k, raw, b)?;
        return Ok(true);
    }
    if !by_patient(p, o, hit)? {
        return Ok(false);
    }
    reading(p, o, hit, raw, b)
}

/// What `(r.get("code") or {})` is looked into
fn at_part(v: &Value) -> Result<Option<&Object>, Stop> {
    match v {
        Value::Object(o) => Ok(Some(o)),
        other if is_true(other) => Err(shape()),
        _ => Ok(None),
    }
}

/// `str(value)`
fn as_text(v: Option<&Value>) -> Cow<'_, str> {
    match v {
        Some(Value::Str(s)) => Cow::Borrowed(s.as_str()),
        Some(other) => Cow::Owned(py_str(other)),
        None => Cow::Borrowed(""),
    }
}

/// What rows are put in order by: their time, and their last two as text
fn ordered(row: &[Value]) -> [Cow<'_, str>; 3] {
    let mut last = row.iter().rev();
    let (b, a) = (last.next(), last.next());
    [as_text(row.first()), as_text(a), as_text(b)]
}

impl Home {
    pub(super) fn said(&self) -> Option<Warning> {
        let s = if self.cycle == 1 { "" } else { "s" };
        (self.cycle > 0).then(|| {
            Warning::Plain(format!(
                "Left out {} cycle record{s}: cycle tracking is turned on for each profile, and its records come only \
                 from the phone apps.",
                self.cycle
            ))
        })
    }

    /// The watch summary of what was taken, none where nothing was, and the waveforms' samples
    pub(super) fn summary(&mut self, b: &mut Budget) -> Result<(Option<Value>, Vec<Wave>), Stop> {
        let waves = std::mem::take(&mut self.waves).into_values().collect();
        let mut latest: Option<String> = None;
        let mut day = |t: &str| {
            let t = first(t, 10);
            if latest.as_deref().is_none_or(|had| had < t) {
                latest = Some(t.to_owned());
            }
        };
        let mut metrics = Vec::new();
        for (key, m) in std::mem::take(&mut self.metrics) {
            let points = m
                .points
                .into_iter()
                .map(|(d, v)| {
                    day(&d);
                    Value::Array(vec![Value::Str(d), v])
                })
                .collect();
            metrics.push(Value::Object(object([
                ("key", Value::Str(key)),
                ("name", m.name),
                ("unit", m.unit),
                ("group", m.group),
                ("pts", Value::Array(points)),
            ])));
        }
        if metrics.is_empty() && self.lists.is_empty() && self.ecg.is_empty() {
            return Ok((None, waves));
        }
        let mut out = object([
            ("metrics", Value::Array(metrics)),
            ("exercise", Value::Array(Vec::new())),
        ]);
        for (list, mut rows) in std::mem::take(&mut self.lists) {
            // what a sort of them takes beside them: they are compared where they are
            let sorting = rows.len().saturating_mul(size_of::<Vec<Value>>());
            b.hold(sorting)?;
            rows.sort_by(|a, z| ordered(a).cmp(&ordered(z)));
            b.release(sorting);
            for row in &rows {
                day(&row.first().map(py_str).unwrap_or_default());
            }
            let rows = rows.into_iter().map(Value::Array).collect();
            out.insert(list, Value::Array(rows));
        }
        let mut events = std::mem::take(&mut self.ecg);
        events.sort_by(|a, b| a.0.cmp(&b.0));
        for (start, _) in &events {
            day(start);
        }
        if !events.is_empty() {
            let events = events.into_iter().map(|(_, e)| e).collect();
            out.insert("ecg", Value::Array(events));
        }
        let updated = format!("{}T00:00:00+00:00", latest.unwrap_or_default());
        out.insert("updated", Value::Str(updated));
        Ok((Some(Value::Object(out)), waves))
    }
}
