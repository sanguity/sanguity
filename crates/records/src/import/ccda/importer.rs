//! The C-CDA importer

use std::io::Read as _;

use indexmap::IndexMap;
use pycompat::json::{Key, Object, Value};
use pycompat::text::lower;

use super::doc::{HEAD_BYTES, score};
use super::doc::{MAX_BYTES, when};
use super::family::family;
use super::medicines::{allergies, meds, undated_said};
use super::out::{heap, hold_noted, object, text};
use super::problems::problems;
use super::results::results;
use super::vaccines::immunizations;
use super::visits::visits;
use super::vitals::vitals;
use super::{CcdaRefusal, Out, Page, Section, Series, load, sections_said, unread_sections};
use crate::Edition;
use crate::import::clinical::{says_none_known, text_results, units_not_known};
use crate::import::shared::withdrawn_said;
use crate::import::{
    Ask, Budget, Data, Files, Flags, Importer, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};
use crate::keys::source::{Suffix, ccda_series, loinc_series, series_suffix};
use crate::labs::days::impossible_said;
use crate::labs::row::block;

pub const IMPORTER: Importer = Importer {
    name: "ccda",
    label: "C-CDA health summary (XML)",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags::NONE,
    brings: Some(&[
        "source",
        "upcoming",
        "problems",
        "milestones",
        "clinicWeights",
        "outOfPocket",
        "familyHistory",
    ]),
    kinds: None,
};

/// The first `most` bytes of a file
pub(in crate::import) fn head(file: &dyn Open, most: u64) -> Result<Vec<u8>, OpenError> {
    let mut head = Vec::new();
    let opened = file.open()?;
    match opened.take(most).read_to_end(&mut head) {
        Ok(_) => Ok(head),
        Err(_) => Err(OpenError::Unreadable),
    }
}

/// How sure we are that the upload holds a C-CDA, by the start of each file that may be one
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let mut best = 0.0_f64;
    for (rel, file) in files.iter() {
        let name = rel.rsplit('/').next().unwrap_or(rel);
        let lowered = lower(rel);
        let may_be = [".xml", ".cda", ".ccd", ".ccda", ".txt"]
            .iter()
            .any(|end| lowered.ends_with(end));
        if !may_be && name.contains('.') {
            continue;
        }
        let head = match head(file, HEAD_BYTES) {
            Ok(head) => head,
            Err(OpenError::Missing) => Vec::new(),
            Err(_) if a.edition == Edition::Server => Vec::new(),
            Err(_) => return Err(Stop::Unreadable),
        };
        b.cells(1 + head.len() / 64)?;
        best = best.max(score(&head));
    }
    Ok(best)
}

/// A file whole, or as far as shows it is too large
pub(in crate::import) fn whole(file: &dyn Open) -> Result<Vec<u8>, Stop> {
    let mut raw = Vec::new();
    let most = u64::try_from(MAX_BYTES)
        .unwrap_or(u64::MAX)
        .saturating_add(1);
    let opened = file.open().map_err(|_| Stop::Unreadable)?;
    match opened.take(most).read_to_end(&mut raw) {
        Ok(_) => Ok(raw),
        Err(_) => Err(Stop::Unreadable),
    }
}

/// One document's records into `out`
fn document(
    page: &Page,
    out: &mut Out,
    a: &Ask,
    b: &mut Budget,
    unread: &mut IndexMap<String, usize>,
) -> Result<(), Stop> {
    out.notes.whose.extend(page.doc.whose.clone());
    let had = (out.events.len(), out.problems.len(), out.family.len());
    // in 0.4.2's order, which the events' ids follow: visits, results, vitals, medicines, problems, allergies,
    // vaccines, what isn't read, family history
    visits(page, out, b)?;
    results(page, out, a, b)?;
    vitals(page, out, a, b)?;
    let undated = meds(page, out, b)?;
    if !undated.is_empty() {
        out.warn(undated_said(&page.doc.rel, &undated, false), b)?;
    }
    // the names were held while the note was made of them
    for name in undated {
        b.release(block(name.len()) + 2 * size_of::<String>());
    }
    problems(page, out, a, b)?;
    allergies(page, out, a, b)?;
    immunizations(page, out, b)?;
    for (title, n) in unread_sections(page, &Section::ALL, b)? {
        *unread.entry(title).or_insert(0) += n;
    }
    family(page, out, b)?;
    // each record keyed by its own id says whose it is, so another clinic's with the same id is told apart
    let org = &page.doc.org;
    let records = out
        .events
        .iter_mut()
        .skip(had.0)
        .chain(out.problems.iter_mut().skip(had.1))
        .chain(out.family.iter_mut().skip(had.2));
    for record in records {
        let lab = matches!(record.get("k"), Some(Value::Str(k)) if k == "lab");
        let by_id = matches!(record.get("key"), Some(Value::Str(key))
            if key.starts_with("ccda:") && !key.contains(":h:"));
        if !org.is_empty() && !lab && by_id {
            let ver = Value::Object(object(vec![("source", text(page.src(b)?))]));
            b.hold(heap(&ver) + 2 * size_of::<(Key, Value)>())?;
            record.insert(Key::from("ver"), ver);
        }
    }
    // the document's own date is the version of an allergy that says none is known
    let noted = out.notes.impossible.len();
    let made = when(page.root, "low", &mut out.notes.impossible);
    hold_noted(&out.notes.impossible, noted, b)?;
    if let Some(made) = made {
        for record in out.problems.iter_mut().skip(had.1) {
            let allergy = matches!(record.get("type"), Some(Value::Str(t)) if t == "Allergy");
            if !allergy || !says_none_known(record) {
                continue;
            }
            let mut ver = match record.get("ver") {
                Some(Value::Object(ver)) => ver.clone(),
                _ => Object::default(),
            };
            ver.insert(Key::from("at"), text(&made));
            let ver = Value::Object(ver);
            b.hold(heap(&ver) + 2 * size_of::<(Key, Value)>())?;
            record.insert(Key::from("ver"), ver);
        }
    }
    Ok(())
}

/// The series as the data lists them: the most results first, each with a key that no other has
fn series(labs: IndexMap<String, Series>) -> Vec<Value> {
    struct Listed {
        name: String,
        key: Option<String>,
        panel: String,
        series: Series,
    }
    let mut listed: Vec<Listed> = labs
        .into_iter()
        .map(|(name, mut series)| {
            series.points.sort_by(|a, b| a.0.cmp(&b.0));
            // the first of those that came most often
            let mut panel = ("", 0);
            for (said, &n) in &series.panels {
                if n > panel.1 {
                    panel = (said, n);
                }
            }
            let key = match (&series.loinc, &series.code) {
                (Some(loinc), _) => loinc_series(loinc),
                (None, Some((system, code))) => Some(ccda_series(system, code, &series.apart)),
                (None, None) => None,
            };
            Listed {
                name,
                key,
                panel: panel.0.to_owned(),
                series,
            }
        })
        .collect();
    // one code in several units: each of those series adds its unit
    let mut units: IndexMap<String, (usize, Vec<String>)> = IndexMap::new();
    for one in &listed {
        if let Some(key) = &one.key {
            let group = units.entry(key.clone()).or_default();
            group.0 += 1;
            if group.1.len() < 2 && !group.1.contains(&one.series.unit) {
                group.1.push(one.series.unit.clone());
            }
        }
    }
    for one in &mut listed {
        let several = one
            .key
            .as_ref()
            .and_then(|key| units.get(key))
            .is_some_and(|(n, units)| *n > 1 && units.len() > 1);
        if several && let Some(key) = &mut one.key {
            key.push_str(&series_suffix(
                Suffix::NameAsIs,
                Some(&one.series.unit),
                None,
            ));
        }
    }
    // still shared: two names of one code and unit; each adds its name
    let mut shared: IndexMap<String, usize> = IndexMap::new();
    for key in listed.iter().filter_map(|one| one.key.as_ref()) {
        *shared.entry(key.clone()).or_insert(0) += 1;
    }
    for one in &mut listed {
        if let Some(key) = &mut one.key
            && shared.get(key).is_some_and(|&n| n > 1)
        {
            key.push_str(&series_suffix(Suffix::NameAsIs, None, Some(&one.name)));
        }
    }
    listed.sort_by(|a, b| {
        let by_n = b.series.points.len().cmp(&a.series.points.len());
        by_n.then_with(|| a.name.cmp(&b.name))
    });
    listed
        .into_iter()
        .map(|one| {
            let series = one.series;
            let n = series.points.len();
            let mut fields = vec![
                ("name", text(&one.name)),
                ("unit", text(&series.unit)),
                ("panel", text(&one.panel)),
            ];
            fields.extend(series.loinc.as_deref().map(|loinc| ("loinc", text(loinc))));
            fields.extend(one.key.as_deref().map(|key| ("key", text(key))));
            let points = series.points.into_iter().map(|(_, point)| point).collect();
            let texts = text_results(series.texts)
                .into_iter()
                .map(|(t, said)| Value::Array(vec![text(&t), text(&said)]))
                .collect();
            let n = i64::try_from(n).unwrap_or(i64::MAX);
            fields.push(("n", Value::Int(pycompat::json::Int::Small(n))));
            fields.push(("pts", Value::Array(points)));
            fields.push(("txt", Value::Array(texts)));
            Value::Object(object(fields))
        })
        .collect()
}

/// The data as the app loads it
fn data(mut out: Out) -> Value {
    out.events.sort_by(|a, b| match (a.get("t"), b.get("t")) {
        (Some(Value::Str(a)), Some(Value::Str(b))) => a.cmp(b),
        _ => std::cmp::Ordering::Equal,
    });
    let objects =
        |records: Vec<Object>| Value::Array(records.into_iter().map(Value::Object).collect());
    let details = out
        .details
        .into_iter()
        .map(|(id, detail)| (Key::from(id.to_string()), Value::Object(detail)))
        .collect();
    let weights = out
        .weights
        .into_values()
        .map(|(t, pounds, src)| Value::Array(vec![text(&t), Value::Float(pounds), text(&src)]))
        .collect();
    let mut fields = vec![
        ("events", objects(out.events)),
        ("details", Value::Object(details)),
        ("labs", Value::Array(series(out.labs))),
        ("costs", Value::Array(Vec::new())),
        ("problems", objects(out.problems)),
        ("clinicWeights", Value::Array(weights)),
    ];
    if !out.family.is_empty() {
        fields.push(("familyHistory", objects(out.family)));
    }
    Value::Object(object(fields))
}

/// The documents of an upload as records
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let mut picked: Vec<(&Rel, &dyn Open)> = Vec::new();
    for (rel, file) in files.iter() {
        if file.size() == Err(OpenError::Missing) {
            continue;
        }
        let head = head(file, HEAD_BYTES).map_err(|_| Stop::Unreadable)?;
        if score(&head) > 0.0 {
            picked.push((rel, file));
        }
    }
    picked.sort_by_key(|(rel, _)| *rel);
    let refused = |refusal| Stop::Refused(Refusal::Ccda(refusal));
    if picked.is_empty() {
        return Err(refused(CcdaRefusal::NoDocument));
    }
    let mut out = Out::default();
    let mut took = Vec::new();
    let mut errors = Vec::new();
    let mut unread = IndexMap::new();
    for &(rel, file) in &picked {
        // the copies of the document before are gone
        b.copies_done();
        let raw = whole(file)?;
        b.hold(raw.len())?;
        let loaded = load(rel, &raw, a, b);
        b.release(raw.len());
        drop(raw);
        let doc = match loaded {
            Ok(doc) => doc,
            Err(Stop::Refused(refusal)) if picked.len() > 1 && refusal != Refusal::OverLimit => {
                let said = refusal.said(a.edition);
                out.notes.told.push((rel.clone(), Some(said.clone())));
                errors.push(said);
                continue;
            }
            Err(stop) => return Err(stop),
        };
        took.push(rel.clone());
        if let Some(page) = doc.page() {
            document(&page, &mut out, a, b, &mut unread)?;
            page.release(b);
        }
        b.release(doc.tree.held());
    }
    if took.is_empty() {
        return Err(refused(CcdaRefusal::NoneRead { said: errors }));
    }
    let mut warnings: Vec<Warning> = errors.into_iter().map(Warning::Plain).collect();
    warnings.append(&mut out.warnings);
    warnings.extend(withdrawn_said(out.left_out, 0));
    if !out.odd_units.is_empty() {
        let readings: Vec<(&str, &str)> = out
            .odd_units
            .iter()
            .map(|[what, unit, ..]| (what.as_str(), unit.as_str()))
            .collect();
        warnings.push(units_not_known(&readings));
    }
    if !unread.is_empty() {
        warnings.push(Warning::Plain(format!(
            "Skipped sections Sanguity doesn't import yet: {}.",
            sections_said(&unread)
        )));
    }
    let held = !out.events.is_empty()
        || !out.labs.is_empty()
        || !out.problems.is_empty()
        || !out.weights.is_empty()
        || !out.family.is_empty();
    if !held {
        warnings.push(Warning::Plain(
            "The C-CDA document was read but held no visits, results, vitals, medications, problems, immunizations \
             or family history."
                .to_owned(),
        ));
    }
    let notes = std::mem::take(&mut out.notes);
    warnings.extend(impossible_said(&notes.impossible));
    Ok(Read {
        data: Data::Value(data(out)),
        warnings,
        took,
        notes,
        ..Read::default()
    })
}
