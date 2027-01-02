//! The importer of scanned reports (0.4.2's `scan_labs.py`): one document's pages read again for a lab's results table.
//!
//! It is never picked by a look at an upload: it is named for a document whose results are asked for. It reads with the
//! lab report PDFs' layouts and builds with their records, so a report read from its PDF and from a scan of it gives the
//! same keys.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, LazyLock};

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value};
use pycompat::re::Regex;
use pycompat::text::strip;

use super::ScanRefusal;
use super::read::{self, CELL_CHARS, Page, Scan, list_of, object, text_of};
use crate::import::ccda::heap;
use crate::import::pdf_labs::build::{Kept, build, display};
use crate::import::pdf_labs::importer::{layouts, report_lines, text_pages};
use crate::import::pdf_labs::layout::{PLAIN, Pattern, pattern};
use crate::import::pdf_labs::report::{self, Found, Own};
use crate::import::{Ask, Budget, Data, Files, Flags, Importer, Read, Refusal, Stop, Warning};
use crate::labs::names::LabNames;
use crate::labs::row::block;

pub const IMPORTER: Importer = Importer {
    name: "scan-labs",
    label: "Lab results read from a scanned report",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        reads_scan: true,
        ..Flags::NONE
    },
    brings: Some(&[]),
    kinds: Some(&["lab", "labitem"]),
};

/// What its warnings call the document
const REL: &str = "The report";

static FILE: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^([A-Za-z0-9_-]{1,64})\.(pdf|png|jpg|jpeg|gif|tif|tiff|webp|bmp)$",
        PLAIN,
    )
});

/// 0.0 always
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn refused(why: ScanRefusal) -> Stop {
    Refusal::Scan(why).into()
}

fn field<'a>(of: &'a Value, name: &str) -> &'a Value {
    match of {
        Value::Object(o) => o.get(name).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn list(v: &Value) -> &[Value] {
    list_of(v).unwrap_or_default()
}

fn str_of(v: &Value) -> &str {
    text_of(v).unwrap_or_default()
}

/// A count as a sentence says it
fn said(v: &Value) -> Option<String> {
    match v {
        Value::Int(Int::Small(n)) => Some(n.to_string()),
        Value::Int(Int::Big(digits)) => Some(digits.to_string()),
        _ => None,
    }
}

/// What is said of a page that has no lines
fn none_warning(n: usize, none: &str) -> String {
    match none {
        "no text" => format!("Page {n}: no words were found on it."),
        "words" => {
            format!("Page {n} holds more text than is read of one page, so it was left out.")
        }
        "off" => format!(
            "Page {n} is a scanned picture, and this server has no text recognition to read it."
        ),
        _ => format!("Page {n} couldn't be read, so it was left out."),
    }
}

/// The pages of the scan handed over, and what is said of those not read
fn handed<'a>(
    scan: &'a Value,
    warnings: &mut Vec<Warning>,
    b: &mut Budget,
) -> Result<Vec<Page<'a>>, Stop> {
    let mut pages = Vec::new();
    for (n, page) in (1..).zip(list(field(scan, "pages"))) {
        let source = match field(page, "source") {
            Value::Str(s) => Some(s.as_str()),
            _ => None,
        };
        let recognised = source == Some("ocr");
        let none = str_of(field(page, "none"));
        let lines = list(field(page, "lines"));
        b.cells(1 + lines.len())?;
        b.hold(lines.len() * size_of::<&str>() + size_of::<Page>() + 96)?;
        let lines = if !none.is_empty() {
            warnings.push(Warning::Plain(none_warning(n, none)));
            Vec::new()
        } else {
            lines.iter().map(str_of).collect()
        };
        pages.push(Page {
            lines,
            recognised,
            source,
            marks: recognised.then(|| field(page, "marks")),
        });
    }
    let k = pages.len();
    match str_of(field(scan, "capped")) {
        "pages" => warnings.push(Warning::Plain(match said(field(scan, "count")) {
            Some(count) => format!("Only the first {k} of its {count} pages were read."),
            None => format!("Only its first {k} pages were read."),
        })),
        "time" => {
            let minutes = said(field(scan, "minutes")).unwrap_or_else(|| "None".to_owned());
            warnings.push(Warning::Plain(format!(
                "Reading stopped after {minutes} minutes, with {k} of its pages read."
            )));
        }
        _ => {}
    }
    Ok(pages)
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let mut all = files.iter();
    let (Some((rel, file)), None) = (all.next(), all.next()) else {
        return Err(refused(ScanRefusal::Alone));
    };
    let Some(named) = pattern(&FILE)?
        .match_start(rel)
        .map_err(|_| Stop::from(Refusal::OverLimit))?
    else {
        return Err(refused(ScanRefusal::Alone));
    };
    let doc = named.group(1).unwrap_or_default();
    let ext = named.group(2).unwrap_or_default();
    let mut warnings = Vec::new();
    // the text of a PDF read here, page by page
    let texts: Vec<String>;
    let pages = match &a.scan {
        Some(scan) => handed(scan.value(), &mut warnings, b)?,
        None => {
            if ext != "pdf" {
                return Err(refused(ScanRefusal::PictureFirst));
            }
            let read =
                text_pages(file, b)?.map_err(|why| refused(ScanRefusal::Pdf(rel.clone(), why)))?;
            let mut held = Vec::with_capacity(read.len());
            for (n, page) in (1..).zip(read) {
                if page.is_none() {
                    warnings.push(Warning::Plain(none_warning(n, "unreadable")));
                }
                let page = page.unwrap_or_default();
                b.hold(block(page.len()) + size_of::<String>())?;
                held.push(report::unreturned(&page).into_owned());
            }
            texts = held;
            let mut pages = Vec::with_capacity(texts.len());
            for text in &texts {
                b.hold(text.split('\n').count() * size_of::<&str>() + size_of::<Page>())?;
                pages.push(Page {
                    lines: report::lines(text),
                    recognised: false,
                    source: Some("layer"),
                    marks: None,
                });
            }
            pages
        }
    };
    let words = pages
        .iter()
        .flat_map(|p| &p.lines)
        .any(|line| !strip(line).is_empty());
    if !words {
        let off = a.scan.as_ref().is_some_and(|scan| {
            list(field(scan.value(), "pages"))
                .iter()
                .any(|p| str_of(field(p, "none")) == "off")
        });
        let why = if off {
            ScanRefusal::Off
        } else {
            ScanRefusal::NoWords
        };
        return Err(refused(why));
    }
    let (front, recognised) = pages
        .first()
        .map_or((&[][..], false), |p| (&p.lines[..], p.recognised));
    let lay = match read::known(front, recognised, b)?[..] {
        [lay] => lay,
        [] => return Err(refused(ScanRefusal::Unknown)),
        ref several => {
            let labs = several.iter().map(|lay| lay.label()).collect();
            return Err(refused(ScanRefusal::Several(labs)));
        }
    };
    let got = read::read(&pages, lay, &a.names, b)?;
    for line in report_lines(REL, lay, &got.report, "the document") {
        b.hold(block(line.len()) + size_of::<Warning>())?;
        warnings.push(Warning::Plain(line));
    }
    if got.rows.is_empty() && got.unread.is_empty() {
        return Err(refused(ScanRefusal::NoResults(lay.label())));
    }
    // one longer than a cell is none read
    let meta = |said: &Arc<str>| {
        if said.chars().nth(CELL_CHARS).is_none() {
            Value::Str(said.to_string())
        } else {
            Value::Str(String::new())
        }
    };
    let head = object(vec![
        ("layout", Value::Str(lay.name().to_owned())),
        ("provider", meta(&got.report.provider)),
        ("specimen", meta(&got.report.specimen)),
    ]);
    b.hold(heap(&head))?;
    let mut held = object(vec![
        ("rows", Value::Array(got.rows)),
        ("unread", Value::Array(got.unread)),
        ("report", head),
        ("doc", Value::Str(doc.to_owned())),
    ]);
    // the server builds them again, the same way, from the scan alone
    let (data, built) = records(&held, &a.names, b)?;
    warnings.extend(built);
    if let Value::Object(held) = &mut held {
        held.remove("doc");
    }
    Ok(Read {
        data,
        warnings,
        scan: Some(Scan::made(held)),
        took: vec![rel.clone()],
        ..Read::default()
    })
}

/// A date typed as MM/DD/YYYY, of 1900 or later, as YYYY-MM-DD
fn us_date(text: &Value) -> Option<String> {
    let mut parts = str_of(text).split('/');
    let (month, day, year) = (parts.next()?, parts.next()?, parts.next()?);
    let digits = |s: &str, n| s.len() == n && s.bytes().all(|c| c.is_ascii_digit());
    let shaped = parts.next().is_none() && digits(month, 2) && digits(day, 2) && digits(year, 4);
    let date = format!("{year}-{month}-{day}");
    (shaped && year >= "1900" && Date::parse(&date).is_some()).then_some(date)
}

/// A result of a held read with its place, and for one typed in or changed who did and what was read
struct Item {
    at: (i64, i64),
    found: Found,
    /// Whether it was a row as read, not a line typed in
    row: bool,
    /// (its turn, who, what was read): rows are noted before the lines typed in, and a later note of a name stands
    fixed: Option<(usize, Value, Value)>,
}

/// A held read's text, which is there and is one
fn held_text<'a>(of: &'a Value, name: &str) -> Result<&'a str, Stop> {
    match field(of, name) {
        Value::Str(s) => Ok(s),
        _ => Err(refused(ScanRefusal::Held)),
    }
}

fn place(of: &Value) -> Result<(i64, i64), Stop> {
    match (field(of, "page"), field(of, "line")) {
        (Value::Int(Int::Small(page)), Value::Int(Int::Small(line))) => Ok((*page, *line)),
        _ => Err(refused(ScanRefusal::Held)),
    }
}

/// A held read's list, empty where there is none
fn held_list<'a>(of: &'a Value, name: &str) -> Result<&'a [Value], Stop> {
    match field(of, name) {
        Value::Null => Ok(&[]),
        Value::Array(items) => Ok(items),
        _ => Err(refused(ScanRefusal::Held)),
    }
}

/// The records of a scanned read built from what is held of it alone, with each decision on it applied (0.4.2's
/// `scan_labs.rebuild`): {"rows", "unread", "report": {"layout", "provider", "specimen"}, "doc"}, each item with its
/// "state" where it has one.
///
/// Every row but one "left out", as read, or with its "typed" value, flag, unit and range when "changed"; every line not
/// read that was "added", with its typed name and the rest, collected on its typed "date" (MM/DD/YYYY, at noon) or else
/// on the one time the rows were read with, in the section of the row printed before it on its page. The report's header
/// "changed": its typed provider and specimen, and each day read moved to the one typed for it. No character of a value
/// is made here: each is one read or one typed.
pub fn records(
    held: &Value,
    names: &LabNames,
    b: &mut Budget,
) -> Result<(Data, Vec<Warning>), Stop> {
    let rep = field(held, "report");
    let lay = layouts()
        .into_iter()
        .find(|l| l.name() == str_of(field(rep, "layout")))
        .ok_or_else(|| refused(ScanRefusal::Layout))?;
    let head = if str_of(field(rep, "state")) == "changed" {
        field(rep, "typed")
    } else {
        &Value::Null
    };
    let moved = field(head, "dates");
    if !matches!(moved, Value::Null | Value::Object(_)) {
        return Err(refused(ScanRefusal::Held));
    }
    let when = |t: &str| {
        let day = t.get(..10).and_then(|day| us_date(field(moved, day)));
        match (day, t.get(10..)) {
            (Some(day), Some(rest)) => day + rest,
            _ => t.to_owned(),
        }
    };
    let meta = |name: &str| -> Result<Arc<str>, Stop> {
        let said = match head {
            Value::Object(o) if o.get(name).is_some() => field(head, name),
            _ => field(rep, name),
        };
        match said {
            Value::Null => Ok("".into()),
            Value::Str(said) => Ok(said.as_str().into()),
            _ => Err(refused(ScanRefusal::Held)),
        }
    };
    let (provider, specimen) = (meta("provider")?, meta("specimen")?);
    b.hold(block(provider.len()) + block(specimen.len()))?;
    let own = Own {
        provider: provider.clone(),
        specimen: specimen.clone(),
        ..Own::default()
    };
    let (rows, unread) = (held_list(held, "rows")?, held_list(held, "unread")?);
    b.cells(rows.len() + unread.len())?;
    let mut read_at = BTreeSet::new();
    let mut items = Vec::new();
    // by page: the sections of its rows by their lines
    let mut on_page: HashMap<i64, Vec<(i64, &str)>> = HashMap::new();
    for r in rows {
        let at = place(r)?;
        let t = when(held_text(r, "t")?);
        let panel = held_text(r, "panel")?;
        on_page.entry(at.0).or_default().push((at.1, panel));
        b.hold(2 * block(t.len()) + size_of::<(i64, &str)>() + 96)?;
        read_at.insert(t.clone());
        let state = str_of(field(r, "state"));
        if state == "left out" {
            continue;
        }
        let got = if state == "changed" {
            field(r, "typed")
        } else {
            r
        };
        let found = Found {
            name: held_text(r, "name")?.to_owned(),
            value: held_text(got, "value")?.to_owned(),
            flag: held_text(got, "flag")?.to_owned(),
            unit: held_text(got, "unit")?.to_owned(),
            range: held_text(got, "range")?.to_owned(),
            t,
            panel: panel.to_owned(),
            own: own.clone(),
        };
        let fixed = (state == "changed").then(|| {
            let was = ["value", "flag", "unit", "range"].map(|k| field(r, k).clone());
            (
                items.len(),
                field(r, "by").clone(),
                Value::Array(was.into()),
            )
        });
        items.push(Item {
            at,
            found,
            row: true,
            fixed,
        });
        keep(items.last(), b)?;
    }
    for lines in on_page.values_mut() {
        // in the order given where two rows share a line
        lines.sort_by_key(|l| l.0);
    }
    for u in unread {
        if !matches!(u, Value::Object(_)) {
            return Err(refused(ScanRefusal::Held));
        }
        if str_of(field(u, "state")) != "added" {
            continue;
        }
        let typed = field(u, "typed");
        let at = place(u)?;
        let t = match us_date(field(typed, "date")) {
            Some(day) => format!("{day}T12:00:00"),
            None => match (read_at.first(), read_at.len()) {
                (Some(t), 1) => t.clone(),
                _ => return Err(refused(ScanRefusal::DateNeeded)),
            },
        };
        let lines = on_page.get(&at.0).map_or(&[][..], Vec::as_slice);
        // the row printed before it on its page
        let before = lines.partition_point(|l| l.0 < at.1);
        let panel = before.checked_sub(1).and_then(|k| lines.get(k));
        let found = Found {
            name: held_text(typed, "name")?.to_owned(),
            value: held_text(typed, "value")?.to_owned(),
            flag: held_text(typed, "flag")?.to_owned(),
            unit: held_text(typed, "unit")?.to_owned(),
            range: held_text(typed, "range")?.to_owned(),
            t,
            panel: panel.map_or("", |l| l.1).to_owned(),
            own: own.clone(),
        };
        items.push(Item {
            at,
            found,
            row: false,
            fixed: Some((items.len(), field(u, "by").clone(), Value::Null)),
        });
        keep(items.last(), b)?;
    }
    // in the report's order, a line typed in at its own place
    items.sort_by_key(|item| item.at);

    // a specimen is one collection: the results of another time are a report without it
    let any_row = items.iter().any(|item| item.row);
    let mut times: BTreeMap<&str, usize> = BTreeMap::new();
    for item in items.iter().filter(|item| item.row || !any_row) {
        *times.entry(&item.found.t).or_default() += 1;
    }
    let mut main: Option<(&str, usize)> = None;
    for (t, n) in times {
        if main.is_none_or(|(_, most)| n > most) {
            main = Some((t, n));
        }
    }
    let main = main.map(|(t, _)| t.to_owned());
    let mut reports = Vec::new();
    let mut second = Vec::new();
    let mut first = Vec::new();
    // what was typed of each result that was, as its detail's row lists it
    let mut fixes = Vec::new();
    for item in items {
        let r = item.found;
        if let Some((turn, by, was)) = item.fixed {
            let order = if r.panel.is_empty() {
                &r.name
            } else {
                &r.panel
            };
            let row = [&r.name, &r.value, &r.unit, &r.range, &r.flag].map(|s| s.clone());
            let bytes: usize = row.iter().map(|s| 2 * block(s.len())).sum();
            b.hold(bytes + heap(&by) + heap(&was) + 256)?;
            fixes.push((turn, ((order.clone(), display(&r.t)), row, by, was)));
        }
        if specimen.is_empty() || Some(&r.t) == main.as_ref() {
            first.push(r);
        } else {
            second.push(r);
        }
    }
    fixes.sort_by_key(|fix| fix.0);
    let fixes: Vec<Fix> = fixes.into_iter().map(|fix| fix.1).collect();
    let kept = |results, specimen: Arc<str>| Kept {
        rel: REL.to_owned(),
        lay,
        key: String::new(),
        provider: provider.clone(),
        specimen,
        results,
    };
    let other = !second.is_empty();
    reports.push(kept(first, specimen.clone()));
    if other {
        for r in &mut second {
            r.own.specimen = Arc::default();
        }
        reports.push(kept(second, Arc::default()));
    }
    let mut warnings = Vec::new();
    let doc = field(held, "doc").clone();
    b.hold(heap(&doc))?;
    let scan = object(vec![("doc", doc)]);
    let mut data = build(&reports, names, Some(&scan), &mut warnings, b)?;
    if !fixes.is_empty() {
        mark(&mut data, fixes, b)?;
    }
    Ok((data, warnings))
}

/// Counts what an item holds
fn keep(item: Option<&Item>, b: &mut Budget) -> Result<(), Stop> {
    let Some(item) = item else { return Ok(()) };
    let r = &item.found;
    let texts = [
        &r.name, &r.value, &r.flag, &r.unit, &r.range, &r.t, &r.panel,
    ];
    let bytes: usize = texts.iter().map(|s| block(s.len())).sum();
    b.row()?;
    b.hold(bytes + 2 * size_of::<Item>())
}

/// A result typed in or changed: its detail's order and time, its row, who, and what was read
type Fix = ((String, String), [String; 5], Value, Value);

/// Notes in each lab detail that lists a result that was typed who typed it and what was read
fn mark(data: &mut Data, fixes: Vec<Fix>, b: &mut Budget) -> Result<(), Stop> {
    let Data::Value(Value::Object(data)) = data else {
        return Ok(());
    };
    let Some(Value::Object(details)) = data.get_mut("details") else {
        return Ok(());
    };
    // the details that list each row, found once
    let mut listing: HashMap<(&str, &str, [&str; 5]), Vec<String>> = HashMap::new();
    let wanted: BTreeSet<(&str, &str)> = fixes
        .iter()
        .map(|f| (f.0.0.as_str(), f.0.1.as_str()))
        .collect();
    for (id, detail) in details.iter() {
        let at = (
            str_of(field(detail, "order")),
            str_of(field(detail, "collected")),
        );
        if str_of(field(detail, "type")) != "result" || !wanted.contains(&at) {
            continue;
        }
        for row in list(field(detail, "rows")) {
            let Some(row) = <&[Value; 5]>::try_from(list(row)).ok() else {
                continue;
            };
            let row = row.each_ref().map(str_of);
            b.hold(2 * size_of::<((&str, &str, [&str; 5]), Vec<String>)>() + 48)?;
            let ids = listing.entry((at.0, at.1, row)).or_default();
            if ids.last().map(String::as_str) != Some(id.as_str()) {
                ids.push(id.as_str().to_owned());
            }
        }
    }
    let mut marks: HashMap<String, Object> = HashMap::new();
    for ((order, collected), row, by, was) in &fixes {
        let row = row.each_ref().map(String::as_str);
        let Some(ids) = listing.get(&(order.as_str(), collected.as_str(), row)) else {
            continue;
        };
        for id in ids {
            let one = object(vec![("by", by.clone()), ("was", was.clone())]);
            b.hold(heap(&one) + block(row[0].len()) + 96)?;
            let mark = marks.entry(id.clone()).or_default();
            mark.insert(row[0].to_owned(), one);
        }
    }
    drop(listing);
    for (id, mark) in marks {
        if let Some(Value::Object(detail)) = details.get_mut(&id) {
            detail.insert("fixed", Value::Object(mark));
        }
    }
    Ok(())
}
