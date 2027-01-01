//! Diagnostic reports, read first so that their Observations are grouped under them: a labitem where one lists lab
//! results, else a study or an imaging event with its conclusion; and its attachments

use std::collections::BTreeSet;

use pycompat::json::{Object, Value};

use super::documents::{Attached, document};
use super::labs::{Labitem, labitem, time_of, time_unnoted};
use super::load::{Hit, weight};
use super::parse::{
    Event, Parse, field, joined, kind, looped, object, part, shape, size, start, str_or_empty,
    text, withdrawn,
};
use super::ranges::category;
use super::value::{at, cap, is_true, text_of};
use crate::import::{Budget, Stop};

/// The categories of a report on an image
const IMAGING: [&str; 4] = ["rad", "imaging", "radiology", "img"];

/// The Observations a report lists, each as often as it lists it
fn results<'s>(
    p: &Parse<'s>,
    o: &Object,
    hit: Hit<'s>,
    b: &mut Budget,
) -> Result<Vec<Hit<'s>>, Stop> {
    let (listed, _) = looped(o, "result")?;
    b.cells(listed.len())?;
    let mut out = Vec::new();
    for reference in listed {
        out.extend(p.get_of(reference, hit, &["Observation"])?);
    }
    Ok(out)
}

fn report<'s>(p: &mut Parse<'s>, hit: Hit<'s>, o: &'s Object, b: &mut Budget) -> Result<(), Stop> {
    b.cells(size(o))?;
    if withdrawn(o) {
        // its results are withdrawn with it, unless another report holds them too; one with none is counted itself
        let held = results(p, o, hit, b)?;
        p.reports_withdrawn += usize::from(held.is_empty());
        for held in held {
            p.used.insert(held);
            p.withdrawn.insert(held);
        }
        return Ok(());
    }
    let mut given = at(o, "effectiveDateTime");
    if given.is_none() {
        given = part(o, "effectivePeriod")?.and_then(|period| at(period, "start"));
    }
    let given = given.unwrap_or_else(|| field(o, "issued"));
    let mut t = p.iso(given, b)?;
    let coded = text_of(field(o, "code")).map_err(|_| shape())?;
    let order = if is_true(coded) {
        coded.clone()
    } else {
        text("Report")
    };
    let categories: BTreeSet<String> = category(o)?;
    let (org, provider) = (p.org_of(hit, b)?, p.who_of(hit, b)?);
    let status = cap(&str_or_empty(field(o, "status")));
    let (mut members, mut back) = (Vec::new(), 0);
    for result in results(p, o, hit, b)? {
        p.used.insert(result);
        let said = p.object(result)?;
        // its status is read again for each time it is listed
        b.cells(weight(field(said, "status")))?;
        if withdrawn(said) {
            p.withdrawn.insert(result);
            back += 1;
            continue;
        }
        members.push(result);
        p.kept.insert(result);
    }
    if t.is_none() {
        // its first member's date on the calendar; an impossible one is said once, where its member is read
        for &member in &members {
            t = time_unnoted(p, member, b)?;
            if t.is_some() {
                break;
            }
        }
        if t.is_none() {
            for &member in &members {
                time_of(p, member, b)?;
            }
            return Ok(());
        }
    }
    let t = t.unwrap_or_default();
    let mut report = Vec::new();
    if let Some(conclusion) = at(o, "conclusion") {
        b.cells(weight(conclusion))?;
        report.push(Value::Array(vec![
            text("impression"),
            conclusion.clone(),
            super::parse::count(0),
        ]));
    }
    let mut items = false;
    if !members.is_empty() {
        let item = Labitem {
            key: p.key(hit, b)?,
            t: &t,
            order: &order,
            report: Value::Array(report.clone()),
            provider: &provider,
            status: &status,
            lab: &org,
            specimen: text(""),
            panel: None,
        };
        items = labitem(p, item, &members, b)?;
    }
    if !items {
        let mut narrative = None;
        if report.is_empty() {
            narrative = part(o, "text")?.and_then(|said| at(said, "div"));
        }
        // a table of withdrawn results isn't its text
        if !report.is_empty() || (narrative.is_some() && back == 0) {
            if let Some(div) = narrative.filter(|_| report.is_empty()) {
                report.push(Value::Array(vec![
                    text("narrative"),
                    div.clone(),
                    super::parse::count(1),
                ]));
            }
            let imaging = IMAGING.iter().any(|kind| categories.contains(*kind));
            let sub = joined(&[&provider, &text(&status), &org])?;
            let issued = p.iso(field(o, "issued"), b)?;
            let resulted = issued.as_deref().unwrap_or(&t);
            let detail = object([
                ("type", text("result")),
                ("order", order.clone()),
                ("name", order.clone()),
                ("collected", text(&start(&t, 16).replace('T', " "))),
                ("resulted", text(start(resulted, 10))),
                ("provider", provider.clone()),
                ("status", text(&status)),
                ("lab", org.clone()),
                ("dx", Value::Array(Vec::new())),
                ("rows", Value::Array(Vec::new())),
                ("report", Value::Array(report.clone())),
                ("comments", Value::Array(Vec::new())),
            ]);
            let key = p.key(hit, b)?;
            let event = Event {
                t: &t,
                kind: if imaging { "imaging" } else { "study" },
                title: &order,
                sub,
                detail,
                end: None,
                extra: Vec::new(),
                key,
            };
            p.add(event, b)?;
        }
    }
    if !members.is_empty() || !report.is_empty() || at(o, "presentedForm").is_some() {
        // the study this report is, not an event of its own
        let (studies, _) = looped(o, "imagingStudy")?;
        for reference in studies {
            p.reported_studies.extend(p.get(reference, hit)?);
        }
    }
    // the report's plain key is on its result event, so each form adds its position, from 1
    let (forms, others) = looped(o, "presentedForm")?;
    if forms.len() + others > 0 {
        let mut key = super::labs::KeyOnce::new(hit);
        b.cells(forms.len() + others)?;
        for place in 0..forms.len() + others {
            let own = key.get(p, b)?;
            b.cells(own.len() / 16)?;
            let key = format!("{own}#presentedForm/{}", place + 1);
            let attached = Attached {
                key,
                t: Some(&t),
                title: &order,
                attachment: forms.get(place).unwrap_or(&super::parse::NULL),
                owner: hit,
                org: &org,
                kind: "document",
                doc_type: None,
            };
            document(p, attached, b)?;
        }
    }
    Ok(())
}

/// Every DiagnosticReport of the upload
pub(super) fn reports(p: &mut Parse, b: &mut Budget) -> Result<(), Stop> {
    let set = p.set;
    for (place, r) in set.resources.iter().enumerate() {
        if kind(&r.value) == "DiagnosticReport" {
            report(p, Hit::Listed(place), &r.value, b)?;
        }
    }
    Ok(())
}
