//! The CareSpace importer

use pycompat::json::{Key, Object, Value};

use super::CarespaceRefusal;
use super::chart::{self, Chart};
use super::events::{Event, Events, Made, object, text};
use super::labs::{self, Charts, Panels};
use super::read::{PANELS, RESULTS, Roots, beside, organisation, refused, rows};
use crate::Edition;
use crate::import::ccda::{self, Doc, head, hold_noted, whole};
use crate::import::shared::{Left, LeftOut, Names};
use crate::import::{
    Ask, Budget, Data, Exports, Files, Flags, Importer, Notes, OpenError, Read, Rel, Stop, Warning,
};
use crate::labs::days::{impossible_said, iso};
use crate::labs::row::block;

/// How much of the lab results says whether they are JSON
const HEAD_BYTES: u64 = 4096;

/// What the records are labelled where the export names no clinic
const DEFAULT_ORG: &str = "CareSpace clinic";

pub const IMPORTER: Importer = Importer {
    name: "carespace",
    label: "CareSpace / OncoEMR portal export",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: Some(exports),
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

/// How sure: both JSON files, and more with a C-CDA beside them, above a C-CDA's own importer
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let roots = Roots::of(files);
    let Some(root) = roots.first() else {
        return Ok(0.0);
    };
    let Some(results) = files.get(&format!("{root}{RESULTS}")) else {
        return Ok(0.0);
    };
    let head = match head(results, HEAD_BYTES) {
        Ok(head) => head,
        Err(OpenError::Missing) => Vec::new(),
        Err(_) if a.edition == Edition::Server => Vec::new(),
        Err(_) => return Err(Stop::Unreadable),
    };
    b.cells(1 + head.len() / 64)?;
    // a byte order mark before the brace is no space
    if !String::from_utf8_lossy(&head)
        .trim_start_matches(pycompat::text::is_space)
        .starts_with('{')
    {
        return Ok(0.0);
    }
    Ok(if roots.ccd(root).is_some() { 1.0 } else { 0.97 })
}

/// The files parse reads: those of the one export it reads
fn reads(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let roots = Roots::of(files);
    match roots.first() {
        Some(root) => roots.reads(files, root, b),
        None => Ok(Vec::new()),
    }
}

/// Each export in the upload: its folder and its files
fn exports(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Exports, Stop> {
    Roots::of(files).exports(files, b)
}

/// A file's name as a document: its date, its type and its title ("2026-03-02_Pathology_Core biopsy report_2.pdf")
fn document_name(name: &str) -> Option<(&str, &str, &str)> {
    let date = name.get(..10)?;
    let dashed = date.bytes().enumerate().all(|(at, b)| match at {
        4 | 7 => b == b'-',
        _ => b.is_ascii_digit(),
    });
    let (kind, rest) = name.get(10..)?.strip_prefix('_')?.split_once('_')?;
    let body = rest
        .strip_suffix('\n')
        .unwrap_or(rest)
        .strip_suffix(".pdf")?;
    // a number at the end is the portal's, unless it is all there is
    let title = match body.rsplit_once('_') {
        Some((title, n))
            if !title.is_empty() && !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()) =>
        {
            title
        }
        _ => body,
    };
    (dashed && !kind.is_empty() && !title.is_empty() && !title.contains('\n'))
        .then_some((date, kind, title))
}

/// The PDF files in the export's folder of documents
fn documents(
    files: &Files,
    root: &str,
    org: &str,
    named: Option<&str>,
    made: &mut Made,
    b: &mut Budget,
) -> Result<(), Stop> {
    let folder = format!("{root}documents/");
    let mut paths: Vec<&Rel> = files
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| {
            rel.strip_prefix(&folder)
                .is_some_and(|name| !name.contains('/'))
        })
        .collect();
    paths.sort_unstable();
    for rel in paths {
        b.cells(1 + rel.len() / 64)?;
        let name = rel.strip_prefix(&folder).unwrap_or_default();
        let Some((date, kind, title)) = document_name(name) else {
            continue;
        };
        let noted = made.seen.len();
        let time = iso(date, Some(&mut made.seen));
        hold_noted(&made.seen, noted, b)?;
        let Some(time) = time else {
            continue;
        };
        b.cells(org.len() / 64)?;
        let detail = object(vec![
            ("type", text("file")),
            ("url", text(rel)),
            ("ext", text("pdf")),
        ]);
        let ver = named.map_or(Value::Null, |named| {
            Value::Object(object(vec![("source", text(named))]))
        });
        made.events.add(
            Event {
                t: &time,
                kind: "document",
                title,
                sub: &format!("{kind} · {org}"),
                detail: Some(detail),
                key: format!("carespace:document/{name}"),
                extra: vec![("ver", ver)],
            },
            b,
        )?;
    }
    Ok(())
}

/// What one export holds
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let roots = Roots::of(files);
    let root = roots
        .first()
        .ok_or_else(|| refused(CarespaceRefusal::NotExport))?;
    let (results_rel, panels_rel) = (format!("{root}{RESULTS}"), format!("{root}{PANELS}"));
    let (results, results_held) = rows(files, &results_rel, b)?;
    let (panel_rows, _) = rows(files, &panels_rel, b)?;
    let panels = Panels::of(&panel_rows, &panels_rel, b)?;

    let ccd_rel = roots.ccd(root);
    let mut doc = None;
    if let Some(rel) = &ccd_rel {
        let file = files.get(rel).ok_or(Stop::Unreadable)?;
        let raw = whole(file)?;
        b.hold(raw.len())?;
        let loaded = ccda::load(rel, &raw, a, b);
        b.release(raw.len());
        doc = Some(loaded?);
    }

    let mut notes = Notes::default();
    for rel in roots.reads(files, root, b)? {
        if beside(&rel, root) {
            b.hold(block(rel.len()) + 2 * size_of::<Rel>())?;
            notes.passed_over.insert(rel);
        }
    }
    let mut took = vec![results_rel.clone(), panels_rel];
    took.extend(ccd_rel);
    let mut made = Made {
        events: Events::default(),
        warnings: Vec::new(),
        left: LeftOut::default(),
        seen: Vec::new(),
    };
    let named = match &doc {
        Some(doc) => {
            notes.whose.extend(doc.whose.clone());
            match doc.page() {
                Some(page) => organisation(&page, b)?,
                None => None,
            }
        }
        None => None,
    };
    let chosen = a.org.as_deref().filter(|org| !org.is_empty());
    let org = match chosen.or(named.as_deref()) {
        Some(org) => org,
        None => {
            made.warnings.push(Warning::Plain(format!(
                "The export doesn't name the clinic, so its records are labelled \"{DEFAULT_ORG}\". Rename the source \
                 to the clinic's name."
            )));
            DEFAULT_ORG
        }
    };
    let tag = a
        .tag
        .as_deref()
        .filter(|tag| !tag.is_empty())
        .unwrap_or(org);

    // the entries of the C-CDA name as their source what the other records do
    let mut renamed = 0;
    if let Some(doc) = &mut doc {
        renamed = block(org.len());
        b.hold(renamed)?;
        org.clone_into(&mut doc.org);
    }
    let page = doc.as_ref().and_then(Doc::page);

    let source = labs::Source {
        panels,
        rel: &results_rel,
        org,
        tag,
    };
    let mut charts = labs::read(&results, &source, a, &mut made, b)?;
    drop(source);
    drop(results);
    b.release(results_held);

    let mut chart = Chart::default();
    match &page {
        Some(page) => {
            let source = chart::Source {
                page,
                a,
                org,
                named: named.as_deref(),
                tag,
            };
            chart::read(&source, &mut made, &mut charts, &mut chart, b)?;
        }
        None => made.warnings.push(Warning::Plain(
            "The export has no carespace_ccd.xml, so only its lab results and documents were read (no visits, \
             medications, problems or vitals)."
                .to_owned(),
        )),
    }
    if let Some(page) = page {
        page.release(b);
    }
    if let Some(doc) = doc.take() {
        b.release(doc.tree.held() + renamed);
    }
    b.copies_done();

    documents(files, root, org, named.as_deref(), &mut made, b)?;
    let (data, warnings, seen) = data(org, made, charts, chart, &mut notes, a, b)?;
    notes.impossible = seen;
    Ok(Read {
        data: Data::Value(data),
        warnings,
        took,
        notes,
        ..Read::default()
    })
}

/// When an event says it was
fn time_of(event: &Object) -> &str {
    match event.get("t") {
        Some(Value::Str(t)) => t,
        _ => "",
    }
}

/// [`time_of`] a record that is an object
fn moment_of(record: &Value) -> &str {
    match record {
        Value::Object(record) => time_of(record),
        _ => "",
    }
}

/// The data as the app loads it, every warning, and the days noted
fn data(
    org: &str,
    made: Made,
    charts: Charts,
    mut chart: Chart,
    notes: &mut Notes,
    a: &Ask,
    b: &mut Budget,
) -> Result<(Value, Vec<Warning>, Vec<String>), Stop> {
    let Made {
        events,
        mut warnings,
        mut left,
        seen,
    } = made;
    let Events {
        mut events,
        details,
        repeated,
        ..
    } = events;
    chart
        .upcoming
        .sort_by(|a, b| moment_of(a).cmp(moment_of(b)));
    let labs = charts.listed(a, b)?;
    if repeated > 0 {
        let (y, were) = if repeated == 1 {
            ("y", "was")
        } else {
            ("ies", "were")
        };
        let said = format!("{repeated} entr{y} repeated another exactly and {were} left out.");
        let repeats = Left {
            said: Some(said),
            n: repeated,
            one: "entry repeats another exactly",
            many: "entries repeat others exactly",
            so: ["it's added once", "each is added once"],
            names: Names::None,
        };
        left.add(a.edition, &mut warnings, repeats, b)?;
    }
    left.say(&mut warnings, notes, b)?;
    events.sort_by(|a, b| time_of(a).cmp(time_of(b)));
    warnings.extend(impossible_said(&seen));
    let events = events.into_iter().map(Value::Object).collect();
    let details = details
        .into_iter()
        .map(|(id, detail)| (Key::from(id.to_string()), Value::Object(detail)))
        .collect();
    let mut fields = vec![
        ("source", text(&format!("CareSpace export · {org}"))),
        ("events", Value::Array(events)),
        ("details", Value::Object(details)),
        ("labs", Value::Array(labs)),
        (
            "upcoming",
            Value::Array(std::mem::take(&mut chart.upcoming)),
        ),
        (
            "problems",
            Value::Array(std::mem::take(&mut chart.problems)),
        ),
        ("costs", Value::Array(Vec::new())),
        ("clinicWeights", Value::Array(chart.weights())),
    ];
    if !chart.family.is_empty() {
        let family = std::mem::take(&mut chart.family);
        fields.push((
            "familyHistory",
            Value::Array(family.into_iter().map(Value::Object).collect()),
        ));
    }
    Ok((Value::Object(object(fields)), warnings, seen))
}
