//! Vital signs: the readings of the Vital Signs sections, by their LOINC codes

use std::collections::btree_map::Entry;

use pycompat::number::round_to;

use super::doc::{first, kids, own_time, when};
use super::out::{charted, heap, hold_noted, text};
use super::results::value;
use super::{Coded, Out, Page, Section};
use crate::import::limits::RESULT_BYTES;
use crate::import::{Ask, Budget, Stop, clinical};
use crate::labs::number::Number;
use crate::labs::row::block;
use crate::read::xml::Element;
use pycompat::json::Value;

/// Body weight's LOINC code
pub(in crate::import) const WEIGHT_LOINC: &str = "29463-7";

/// One reading
pub enum Reading {
    Weight {
        t: String,
        pounds: f64,
    },
    /// A body weight in a unit that isn't known, with the value as reported
    UnknownWeight {
        t: String,
        unit: String,
        raw: String,
    },
    Vital {
        t: String,
        /// In the series' unit
        x: Number,
        name: &'static str,
        unit: String,
        loinc: String,
        /// The value as reported, with its unit
        raw: String,
    },
}

/// One observation's reading, None where it has no time or number, or its code is none of a vital sign's
fn reading(
    obs: Element,
    organized: Option<&str>,
    seen: &mut Vec<String>,
    b: &mut Budget,
) -> Result<Option<Reading>, Stop> {
    let noted = seen.len();
    let t = own_time(obs, organized, seen);
    hold_noted(seen, noted, b)?;
    let (x, raw, unit) = value(obs, b)?;
    let code = first(obs, &["code"]).and_then(|c| c.attr("code"));
    Ok(made(code, t, x, raw, unit))
}

/// The reading of those parts
fn made(
    code: Option<&str>,
    t: Option<String>,
    x: Option<Number>,
    mut raw: String,
    unit: String,
) -> Option<Reading> {
    let (t, x) = (t?, x?);
    let code = code.unwrap_or_default();
    if code == WEIGHT_LOINC {
        return match clinical::pounds(Some(x.value), &unit) {
            None => Some(Reading::UnknownWeight { t, unit, raw }),
            // from 1 lb: a baby's weight too
            Some(lb) => (1.0 < lb && lb < 600.0).then(|| Reading::Weight {
                t,
                pounds: round_to(lb, 1),
            }),
        };
    }
    let vital = clinical::vital(code, Some(x), &unit)?;
    if !unit.is_empty() {
        raw.push(' ');
        raw.push_str(&unit);
    }
    Some(Reading::Vital {
        t,
        x: vital.x?,
        name: vital.name,
        unit: vital.unit,
        loinc: code.to_owned(),
        raw,
    })
}

/// Each reading of a document's Vital Signs sections, to `each`
pub fn readings(
    page: &Page,
    seen: &mut Vec<String>,
    b: &mut Budget,
    mut each: impl FnMut(Reading, &mut Vec<String>, &mut Budget) -> Result<(), Stop>,
) -> Result<(), Stop> {
    for section in page.sections(Section::Vitals) {
        // an organizer usually has the time, and an observation in it sometimes none
        let mut pairs: Vec<(Element, Option<String>)> = Vec::new();
        for entry in kids(section, "entry") {
            for organizer in kids(entry, "organizer") {
                // read once, and any day of it that isn't on the calendar noted for each observation
                let mut noted = Vec::new();
                let time = when(organizer, "low", &mut noted);
                for obs in kids(organizer, "component").flat_map(|c| kids(c, "observation")) {
                    b.cells(1)?;
                    let had = seen.len();
                    seen.extend_from_slice(&noted);
                    hold_noted(seen, had, b)?;
                    pairs.push((obs, time.clone()));
                }
            }
            pairs.extend(kids(entry, "observation").map(|obs| (obs, None)));
        }
        b.cells(pairs.len())?;
        for (obs, organized) in pairs {
            if let Some(reading) = reading(obs, organized.as_deref(), seen, b)? {
                each(reading, seen, b)?;
            }
        }
    }
    Ok(())
}

/// The document's vital signs into `out`
pub fn vitals(page: &Page, out: &mut Out, a: &Ask, b: &mut Budget) -> Result<(), Stop> {
    let mut seen = std::mem::take(&mut out.notes.impossible);
    let done = readings(page, &mut seen, b, |reading, _, b| {
        match reading {
            Reading::Weight { t, pounds } => {
                let minute: String = t.chars().take(16).collect();
                if let Entry::Vacant(at) = out.weights.entry(minute) {
                    let src = page.src(b)?;
                    b.hold(
                        block(at.key().len())
                            + block(t.len())
                            + block(src.len())
                            + 2 * size_of::<(String, (String, f64, String))>(),
                    )?;
                    at.insert((t, pounds, src.to_owned()));
                }
            }
            Reading::UnknownWeight { t, unit, raw } => {
                let odd = ["weight".to_owned(), unit, t, raw];
                if !out.odd_units.contains(&odd) {
                    let texts: usize = odd.iter().map(|s| block(s.len())).sum();
                    b.hold(texts + 2 * size_of::<[String; 4]>())?;
                    out.odd_units.insert(odd);
                }
            }
            Reading::Vital {
                t,
                x,
                name,
                unit,
                loinc,
                raw,
            } => {
                let code = Coded::Loinc(loinc);
                let (_, series) = out.series(&a.names, name, &unit, Some(&code), "", b)?;
                let src = page.src(b)?;
                let point = Value::Array(vec![
                    text(&t),
                    charted(Some(x)),
                    Value::Null,
                    Value::Null,
                    text(""),
                    text(&raw),
                    text(src),
                ]);
                b.hold(heap(&point) + block(t.len()) + RESULT_BYTES)?;
                *series.panels.entry("Vitals".to_owned()).or_insert(0) += 1;
                series.points.push((t, point));
            }
        }
        Ok(())
    });
    out.notes.impossible = seen;
    done
}
