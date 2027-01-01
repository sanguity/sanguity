//! The lab series: each Observation's point in one, and the series as the data lists them

use super::keys::coding_keys;
use super::labs::{KeyOnce, LOINC, as_value, held};
use super::load::Hit;
use super::parse::{Parse, count, field, shape, str_or_empty, text};
use super::ranges::{flag, interpretation_codes, range};
use super::value::{self, at, codes, is_true, num, text_of};
use crate::import::ccda::heap;
use crate::import::limits::{RESULT_BYTES, SERIES_BYTES};
use crate::import::{Budget, Stop, clinical};
use crate::keys::names::unit_split;
use crate::keys::source::{Suffix, fhir_series, loinc_series, series_suffix};
use crate::labs::number::comparator;
use crate::labs::ranges::{Edge, interpretation_text};
use crate::labs::row::block;
use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Object, Value, py_str};
use pycompat::text::{lower, strip};
use std::collections::{BTreeMap, BTreeSet};

/// One lab or vital series as it is collected
pub(super) struct Series {
    pub(super) unit: Value,
    /// [`unit_split`] of `unit`, once it is asked for
    pub(super) split: Option<String>,
    pub(super) loinc: Value,
    /// The first coding of the first result that has one
    pub(super) code: Option<String>,
    /// What it was measured in, where its name doesn't say it is the listed test
    pub(super) apart: String,
    /// The results of a series told apart that way
    pub(super) ids: BTreeSet<String>,
    /// Each point with its time
    pub(super) points: Vec<(String, Value)>,
    pub(super) texts: Vec<(String, Value)>,
    /// How many results each panel has, by its place in [`Labs::panels`]
    pub(super) panels: IndexMap<usize, usize>,
}

/// The labitems of one day
#[derive(Default)]
pub(super) struct Day {
    pub(super) ids: Vec<usize>,
    pub(super) t: String,
    pub(super) abnormal: usize,
    pub(super) results: usize,
    pub(super) orders: BTreeSet<String>,
}

/// What the results give
#[derive(Default)]
pub(super) struct Labs<'s> {
    pub(super) series: IndexMap<String, Series>,
    /// The panels' names, each once
    pub(super) panels: IndexSet<String>,
    pub(super) days: BTreeMap<String, Day>,
    /// The time, the pounds and the source
    pub weights: Vec<(String, Value, Value)>,
    /// The units of the weights left out as their unit isn't known
    pub odd_units: Vec<String>,
    /// Results that no report lists, by day and organization
    pub(super) loose: IndexMap<(String, bool, String), (Value, Vec<Hit<'s>>)>,
}

/// What one Observation's rows are made with
pub(super) struct Obs<'a, 's> {
    pub(super) o: &'s Object,
    pub(super) hit: Hit<'s>,
    pub(super) key: KeyOnce<'s>,
    pub(super) patient: Option<&'s Object>,
    pub(super) t: &'a str,
    pub(super) panel: &'a str,
    pub(super) src: &'a Value,
    /// What a component costs to read beside itself
    pub(super) own: usize,
}

/// One Observation (or component) into its lab series: its detail row, and whether it is abnormal
pub(super) fn point<'s>(
    p: &mut Parse<'s>,
    obs: &mut Obs<'_, 's>,
    name: &Value,
    code: &Value,
    from: &Object,
    b: &mut Budget,
) -> Result<(Value, bool), Stop> {
    let o = obs.o;
    let amount = value::value(from).map_err(|_| shape())?;
    let v = held(from, &amount);
    let unit = amount.unit.clone();
    let mut said = amount.reported.into_owned();
    let ranged = if at(from, "referenceRange").is_some() {
        from
    } else {
        o
    };
    let noted = p.seen.len();
    let found = range(ranged, obs.patient, obs.t, &mut p.seen, b);
    if p.seen.len() > noted {
        p.hold_seen(b)?;
    }
    let found = found?;
    let interpretation = at(from, "interpretation").unwrap_or_else(|| field(o, "interpretation"));
    let compared = comparator(&str_or_empty(&said));
    let flag = flag(interpretation, &v, &found.bounds(), compared)?;
    // no value of its own: "positive" or "detected" is its text, never a flag
    if v == Value::Null && !is_true(&said) {
        said = text(interpretation_text(&interpretation_codes(interpretation)?));
    }
    let loincs = codes(code, Some(LOINC)).map_err(|_| shape())?;
    let mut vital_code = None;
    for c in &loincs {
        match c {
            Value::Array(_) | Value::Object(_) => return Err(shape()),
            Value::Str(s) if clinical::VITALS.iter().any(|(code, ..)| code == s) => {
                vital_code = Some(s.as_str());
                break;
            }
            _ => {}
        }
    }
    let loinc: Value = match vital_code {
        Some(code) => text(code),
        None => loincs.first().map_or(Value::Null, |c| (*c).clone()),
    };
    let row = |said: Value, flag: &str| {
        Value::Array(vec![
            name.clone(),
            said,
            unit.clone(),
            found.shown.clone(),
            text(flag),
        ])
    };
    let abnormal = !flag.is_empty();
    // a result with no value: its row, but nothing for a series
    if v == Value::Null && !is_true(&said) {
        return Ok((row(said, &flag), abnormal));
    }
    let mut x = v.clone();
    let mut charted_unit = unit.clone();
    let mut charted = said.clone();
    let mut bounds = Some(&found);
    let mut apart = String::new();
    // the report's name, which every result of its reads again
    b.cells(obs.panel.len() / 16)?;
    let base = if let Some(code) = vital_code {
        // a vital sign by its LOINC code first, named and in the unit every importer gives it
        let given = match &v {
            Value::Int(_) | Value::Float(_) | Value::Decimal(..) => num(&v),
            _ => None,
        };
        let vital = clinical::vital(code, given, &str_or_empty(&unit)).ok_or_else(shape)?;
        if let (Some(given), Some(converted)) = (given, vital.x)
            && (converted.value != given.value || converted.whole != given.whole)
        {
            x = as_value(converted);
            if converted.value != given.value {
                // its value as reported keeps its unit, and its range in that unit is left out
                let both = format!("{} {}", py_str(&said), py_str(&unit));
                charted = text(strip(&both));
                bounds = None;
            }
        }
        charted_unit = text(&vital.unit);
        vital.name.to_owned()
    } else {
        let specimen = match field(o, "specimen") {
            Value::Object(specimen) => match specimen.get("reference") {
                None | Some(Value::Str(_)) => Some(specimen),
                Some(_) => None,
            },
            _ => None,
        };
        let mut of = Value::Null;
        if let Some(specimen) = specimen {
            let reference = field(o, "specimen");
            if let Some(found) = p.get(reference, obs.hit)? {
                of = text_of(field(p.object(found)?, "type"))
                    .map_err(|_| shape())?
                    .clone();
            }
            if !is_true(&of) {
                of = field(specimen, "display").clone();
            }
        }
        let of = match &of {
            Value::Str(s) => Some(s.as_str()),
            _ => None,
        };
        // and the specimen's
        b.cells(of.map_or(0, str::len) / 16)?;
        let listed = loincs
            .iter()
            .map(|c| py_str(c))
            .find(|c| {
                p.a.names
                    .canonical("", c)
                    .is_some_and(|canon| !canon.is_empty())
            })
            .unwrap_or_else(|| str_or_empty(&loinc));
        let base = match name {
            Value::Str(name) => p.a.names.series(name, &listed, &[obs.panel], of),
            // one that is no text is named by its code alone
            _ => {
                p.a.names
                    .canonical("", &listed)
                    .ok_or_else(shape)?
                    .to_owned()
            }
        };
        if p.a.names.told_by_specimen(&base)
            && let Value::Str(name) = name
        {
            apart = p.a.names.specimen_said(name, &[obs.panel], of);
        }
        base
    };
    let told = p.a.names.told_by_specimen(&base);
    let id = if told {
        Some(obs.key.get(p, b)?.to_owned())
    } else {
        None
    };

    let mut key = base.clone();
    if let Some(series) = p.labs.series.get_mut(&key)
        && is_true(&series.unit)
        && is_true(&charted_unit)
    {
        let (Value::Str(had), Value::Str(new)) = (&series.unit, &charted_unit) else {
            return Err(shape());
        };
        let had = series.split.get_or_insert_with(|| unit_split(had));
        b.cells(had.len() / 64)?;
        // the same name in another unit is kept apart
        if *had != unit_split(new) {
            key = format!("{base} ({new})");
        }
    }
    if !p.labs.series.contains_key(&key) {
        // its name is kept beside it and in what the data lists
        b.hold(SERIES_BYTES + 2 * block(key.len()) + heap(&charted_unit) + heap(&loinc))?;
    }
    let series = p.labs.series.entry(key).or_insert_with(|| Series {
        unit: charted_unit.clone(),
        split: None,
        loinc: loinc.clone(),
        code: None,
        apart,
        ids: BTreeSet::new(),
        points: Vec::new(),
        texts: Vec::new(),
        panels: IndexMap::new(),
    });
    if !is_true(&series.loinc) {
        series.loinc = loinc;
    }
    if series.code.is_none()
        && let Some(code) = coding_keys(code).map_err(|_| shape())?.into_iter().next()
    {
        b.hold(block(code.len()))?;
        series.code = Some(code);
    }
    if !is_true(&series.unit) {
        series.unit = charted_unit;
        series.split = None;
    }
    if let Some(id) = id
        && !series.ids.contains(&id)
    {
        b.hold(2 * block(id.len()) + RESULT_BYTES)?;
        series.ids.insert(id);
    }
    if !obs.panel.is_empty() {
        let place = match p.labs.panels.get_index_of(obs.panel) {
            Some(place) => place,
            None => {
                b.hold(2 * block(obs.panel.len()) + RESULT_BYTES)?;
                p.labs.panels.insert_full(obs.panel.to_owned()).0
            }
        };
        *series.panels.entry(place).or_insert(0) += 1;
    }
    let t = obs.t;
    if v != Value::Null {
        let (lo, hi, edge) = bounds.map_or((Value::Null, Value::Null, Edge::None), |r| {
            (r.lo.clone(), r.hi.clone(), r.edge)
        });
        let mut point = vec![text(t), x, lo, hi, text(&flag), charted, obs.src.clone()];
        if edge != Edge::None {
            point.push(text(edge.sign()));
        }
        let point = Value::Array(point);
        b.hold(heap(&point) + block(t.len()) + RESULT_BYTES)?;
        series.points.push((t.to_owned(), point));
    } else if is_true(&said) {
        b.hold(block(t.len()) + heap(&said) + RESULT_BYTES)?;
        series.texts.push((t.to_owned(), said.clone()));
    }
    Ok((row(said, &flag), abnormal))
}

impl Labs<'_> {
    /// The series as the data lists them: the most results first, each with a key that no other has
    pub(super) fn series(&mut self, b: &mut Budget) -> Result<Vec<Value>, Stop> {
        // names differing only in letter case (or outer spaces) under one code and unit are one series
        let mut folded: Vec<(String, Option<String>, Series)> = Vec::new();
        let mut slots: IndexMap<(String, String, String), usize> = IndexMap::new();
        for (name, mut s) in std::mem::take(&mut self.series) {
            let key = if is_true(&s.loinc) {
                loinc_series(&py_str(&s.loinc))
            } else {
                s.code.as_ref().and_then(|code| fhir_series(code, &s.apart))
            };
            if let Some(key) = &key {
                if matches!(s.unit, Value::Array(_) | Value::Object(_)) {
                    return Err(shape());
                }
                let slot = (key.clone(), py_str(&s.unit), lower(strip(&name)));
                b.cells((slot.0.len() + slot.1.len() + slot.2.len()) / 64)?;
                if let Some((_, _, keep)) = slots.get(&slot).and_then(|&at| folded.get_mut(at)) {
                    keep.points.append(&mut s.points);
                    keep.texts.append(&mut s.texts);
                    for (panel, n) in s.panels {
                        *keep.panels.entry(panel).or_insert(0) += n;
                    }
                    keep.ids.append(&mut s.ids);
                    continue;
                }
                slots.insert(slot, folded.len());
            }
            folded.push((name, key, s));
        }
        // one code split by unit: each of those series adds its unit; and, still shared, its name
        for by_name in [false, true] {
            let mut seen: IndexMap<String, usize> = IndexMap::new();
            for key in folded.iter().filter_map(|(_, key, _)| key.as_ref()) {
                *seen.entry(key.clone()).or_insert(0) += 1;
            }
            for (name, key, s) in &mut folded {
                if let Some(key) = key
                    && seen.get(key).is_some_and(|&n| n > 1)
                {
                    let unit = (!by_name).then(|| py_str(&s.unit));
                    let name = by_name.then_some(name.as_str());
                    key.push_str(&series_suffix(Suffix::NameLower, unit.as_deref(), name));
                    b.hold(block(key.len()))?;
                }
            }
        }
        folded.sort_by(|a, b| {
            let by_n = b.2.points.len().cmp(&a.2.points.len());
            by_n.then_with(|| a.0.cmp(&b.0))
        });
        let mut out = Vec::with_capacity(folded.len());
        for (name, key, mut s) in folded {
            s.points.sort_by(|a, b| a.0.cmp(&b.0));
            s.texts.sort_by(|a, b| a.0.cmp(&b.0));
            // the first of those that came most often
            let mut panel = (None, 0);
            for (&place, &n) in &s.panels {
                if n > panel.1 {
                    panel = (self.panels.get_index(place), n);
                }
            }
            let panel = panel.0.map_or("", String::as_str);
            let n = s.points.len();
            let mut fields = Object::new();
            fields.insert("name", Value::Str(name));
            fields.insert("unit", s.unit);
            fields.insert("panel", text(panel));
            fields.insert("n", count(n));
            if is_true(&s.loinc) {
                fields.insert("loinc", s.loinc);
            }
            if let Some(key) = key {
                fields.insert("key", Value::Str(key));
            }
            if !s.ids.is_empty() {
                let ids = s.ids.into_iter().map(Value::Str).collect();
                fields.insert("records", Value::Array(ids));
            }
            let points = s.points.into_iter().map(|(_, point)| point).collect();
            let texts = s
                .texts
                .into_iter()
                .map(|(t, said)| Value::Array(vec![Value::Str(t), said]))
                .collect();
            fields.insert("pts", Value::Array(points));
            fields.insert("txt", Value::Array(texts));
            out.push(Value::Object(fields));
        }
        Ok(out)
    }
}
