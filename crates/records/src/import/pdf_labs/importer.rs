//! The lab report importer: which uploads are lab reports, and what an upload of them is read to (0.4.2's
//! `pdf_labs.py`).
//!
//! Files are read one after another, each with a budget of its own, as 0.4.2 holds each to a time and memory limit:
//! one that takes too much is left out and said, and the upload's budget is charged for the work. A file's bytes and
//! pages are given back once its results are read.

use std::collections::HashMap;
use std::io::Read as _;
use std::sync::LazyLock;

use pycompat::re::Regex;
use pycompat::text::{first, join_words, lower, split, strip};

use super::build::{Kept, build};
use super::labcorp::Labcorp;
use super::layout::{ANY_CASE, Layout, Pattern, pattern};
use super::quest::Quest;
use super::refusal::{PdfLabsRefusal, Why};
use super::report::{self, Report, lines, unreturned};
use crate::Edition;
use crate::import::ccda::head;
use crate::import::people;
use crate::import::{
    Ask, Budget, Files, Flags, Importer, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};
use crate::keys::source::pdf_file_id;
use crate::labs::names::LabNames;
use crate::labs::row::block;
use crate::read::pdf::{Pdf, PdfError};

pub const IMPORTER: Importer = Importer {
    name: "pdf-labs",
    label: "Lab report PDF (Quest, Labcorp)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags::NONE,
    brings: Some(&[]),
    kinds: Some(&["lab", "labitem", "document"]),
};

/// PDFs looked at to tell whether an upload is lab reports
const DETECT_PDFS: usize = 3;
/// Where a PDF says it is one
const HEAD_BYTES: u64 = 1024;

/// The layouts there are, in the order of their names
pub fn layouts() -> [&'static dyn Layout; 2] {
    [&Labcorp, &Quest]
}

/// The layouts that know a first page of these lines
pub(in crate::import) fn knowing(
    page: &str,
    b: &mut Budget,
) -> Result<Vec<&'static dyn Layout>, Stop> {
    let held = b.held();
    b.hold(block(page.len()))?;
    let page = unreturned(page);
    b.hold(page.split('\n').count() * size_of::<&str>())?;
    let lines = lines(&page);
    for line in &lines {
        b.cells(report::work(line))?;
    }
    let mut out = Vec::new();
    for lay in layouts() {
        if lay.known(&lines)? {
            out.push(lay);
        }
    }
    b.give_back(held);
    Ok(out)
}

// ---------------------------------------------------------------- the upload's files

/// What a computer leaves beside files
static BESIDE: Pattern = LazyLock::new(|| {
    Regex::new(
        r"(?:^|/)(?:__MACOSX/|\.[^/]*$|Thumbs\.db$|desktop\.ini$)",
        ANY_CASE,
    )
});

fn is_pdf_name(rel: &str) -> bool {
    let from = rel.char_indices().rev().nth(3).map_or(0, |(at, _)| at);
    lower(rel.get(from..).unwrap_or_default()).ends_with(".pdf")
}

/// A file of the upload with its path
type Listed<'a> = (&'a Rel, &'a dyn Open);

/// The upload's PDFs in the order of their paths; none where it holds anything else
fn pdfs(files: &Files) -> Result<Option<Vec<Listed<'_>>>, Stop> {
    let mut out = Vec::new();
    for (rel, file) in files.iter() {
        if pattern(&BESIDE)?
            .is_match(rel)
            .map_err(|_| Stop::from(Refusal::OverLimit))?
        {
            continue;
        }
        if !is_pdf_name(rel) {
            return Ok(None);
        }
        out.push((rel, file));
    }
    out.sort_by(|a, b| a.0.cmp(b.0));
    Ok(Some(out))
}

/// (phone) The files parse is given: the upload where it holds PDFs alone, else its PDFs
pub fn alone(files: &Files) -> Files {
    match pdfs(files) {
        Ok(Some(_)) => files.clone(),
        _ => files.that(|rel, _| is_pdf_name(rel)),
    }
}

/// Counts the work of going over the upload's names
fn named(files: &Files, b: &mut Budget) -> Result<(), Stop> {
    for (rel, _) in files.iter() {
        b.cells(1 + rel.len() / 64)?;
    }
    Ok(())
}

/// The files parse reads
fn reads(files: &Files, _a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    named(files, b)?;
    let mut out = Vec::new();
    for (rel, _) in pdfs(files)?.unwrap_or_default() {
        b.hold(block(rel.len()) + size_of::<Rel>())?;
        out.push(rel.clone());
    }
    Ok(out)
}

// ---------------------------------------------------------------- one file

/// Whether a file starts as a PDF does; `look` where this is only a look, which on the server passes over a file that
/// can't be read
fn is_pdf(file: &dyn Open, look: bool, e: Edition, b: &mut Budget) -> Result<bool, Stop> {
    let head = match head(file, HEAD_BYTES) {
        Ok(head) => head,
        Err(OpenError::Missing) => return Ok(false),
        Err(OpenError::Unreadable) if look && e == Edition::Server => return Ok(false),
        Err(OpenError::Unreadable) => return Err(Stop::Unreadable),
    };
    b.cells(1 + head.len() / 64)?;
    Ok(head.windows(5).any(|at| at == b"%PDF-"))
}

/// A file's bytes, as the PDF reader takes a file
struct Held(Vec<u8>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let from = usize::try_from(at).map_or(self.0.len(), |at| at.min(self.0.len()));
        let mut rest = self.0.get(from..).unwrap_or_default();
        std::io::Read::read(&mut rest, buf).map_err(|_| OpenError::Unreadable)
    }
}

/// The whole of a file no larger than a report may be, held
fn bytes(file: &dyn Open, b: &mut Budget) -> Result<Result<Held, Why>, Stop> {
    let most = b.limits().pdf.report_bytes;
    let size = match file.size() {
        Ok(size) => size,
        Err(OpenError::Missing) => return Ok(Err(Why::CantOpen)),
        Err(OpenError::Unreadable) => return Err(Stop::Unreadable),
    };
    if size > most {
        return Ok(Err(Why::TooBig));
    }
    let opened = match file.open() {
        Ok(opened) => opened,
        Err(OpenError::Missing) => return Ok(Err(Why::CantOpen)),
        Err(OpenError::Unreadable) => return Err(Stop::Unreadable),
    };
    let room = usize::try_from(size).unwrap_or(usize::MAX);
    b.hold(room)?;
    let mut raw = Vec::with_capacity(room);
    // one byte past what a report may be tells a file that says less than it gives
    if opened.take(most + 1).read_to_end(&mut raw).is_err() {
        return Err(Stop::Unreadable);
    }
    if u64::try_from(raw.len()).unwrap_or(u64::MAX) > most {
        return Ok(Err(Why::TooBig));
    }
    b.hold(raw.len().saturating_sub(room))?;
    Ok(Ok(Held(raw)))
}

/// The text of each page read, None for one that couldn't be
pub(in crate::import) type Pages = Vec<Option<String>>;

/// The first `most` pages of a PDF, or why it can't be read at all. The pages' text is held in `b`.
fn pages(file: &Held, most: usize, b: &mut Budget) -> Result<Result<Pages, Why>, Stop> {
    let limits = b.limits();
    let mut left = limits;
    left.total_bytes = limits.total_bytes.saturating_sub(b.held());
    left.held_bytes = limits.held_bytes.saturating_sub(b.held());
    let mut own = Budget::new(left);
    let read = laid_out(file, most, &mut own);
    b.charge(&own, 1)?;
    if let Ok(pages) = &read {
        for page in pages.iter().flatten() {
            b.hold(block(page.len()))?;
        }
    }
    Ok(read)
}

fn laid_out(file: &Held, most: usize, b: &mut Budget) -> Result<Pages, Why> {
    let refused = |e| match e {
        PdfError::Password => Why::Password,
        PdfError::NotPdf | PdfError::Damaged => Why::Unreadable,
        PdfError::TooMuch => Why::TooSlow,
    };
    let limits = b.limits().pdf;
    let mut pdf = Pdf::open(file, &limits, b).map_err(refused)?;
    let n = pdf.pages();
    if n > usize::try_from(limits.report_pages).unwrap_or(usize::MAX) {
        return Err(Why::Pages(n));
    }
    let mut out = Vec::new();
    for page in 0..n.min(most) {
        out.push(match pdf.layout_text(page, b) {
            Ok(page) => Some(page.text),
            Err(PdfError::TooMuch) => return Err(Why::TooSlow),
            Err(_) => None,
        });
    }
    pdf.close(b);
    Ok(out)
}

/// The text of each page of a PDF read by itself, or why it can't be read
pub(in crate::import) fn text_pages(
    file: &dyn Open,
    b: &mut Budget,
) -> Result<Result<Pages, Why>, Stop> {
    let most = usize::try_from(b.limits().pdf.report_pages).unwrap_or(usize::MAX);
    match bytes(file, b)? {
        Ok(raw) => pages(&raw, most, b),
        Err(why) => Ok(Err(why)),
    }
}

// ---------------------------------------------------------------- telling what an upload is

/// Whether exactly one layout knows the first page of a PDF; false where it can't be read
fn known(file: &dyn Open, e: Edition, b: &mut Budget) -> Result<bool, Stop> {
    let held = b.held();
    let found = match bytes(file, b) {
        Ok(Ok(raw)) => match pages(&raw, 1, b)? {
            Ok(read) => {
                let page = read.into_iter().next().flatten().unwrap_or_default();
                knowing(&page, b)?.len() == 1
            }
            Err(_) => false,
        },
        Ok(Err(_)) => false,
        Err(Stop::Unreadable) if e == Edition::Server => false,
        Err(stop) => return Err(stop),
    };
    b.give_back(held);
    Ok(found)
}

/// 0.9 for PDFs a layout knows, 0.3 for any other upload of PDFs alone, so that a report that isn't known or is scanned
/// gets this importer's words, else 0
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    named(files, b)?;
    let pdfs = pdfs(files)?.unwrap_or_default();
    b.hold(pdfs.len() * size_of::<Listed>())?;
    if pdfs.is_empty() {
        return Ok(0.0);
    }
    for (_, file) in &pdfs {
        if !is_pdf(*file, true, a.edition, b)? {
            return Ok(0.0);
        }
    }
    for (_, file) in pdfs.iter().take(DETECT_PDFS) {
        if known(*file, a.edition, b)? {
            return Ok(0.9);
        }
    }
    Ok(0.3)
}

/// (phone) Whether a layout knows the first page of any of the first `most` PDFs, whatever else is among the files
pub fn any_known(files: &Files, a: &Ask, most: usize, b: &mut Budget) -> Result<bool, Stop> {
    named(files, b)?;
    let only = alone(files);
    for (_, file) in pdfs(&only)?.unwrap_or_default().into_iter().take(most) {
        if is_pdf(file, true, a.edition, b)? && known(file, a.edition, b)? {
            return Ok(true);
        }
    }
    Ok(false)
}

// ---------------------------------------------------------------- reading

/// Whose report a page says it is
static PATIENT: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^[ \t]*Patient(?: Name)?:[ \t]*(\S.*?)(?:\s{2,}|\s*\bDOB:|$)",
        pycompat::re::Flags {
            multiline: true,
            ..ANY_CASE
        },
    )
});
/// Quest's first page
static PATIENT_UNDER: Pattern = LazyLock::new(|| {
    Regex::new(
        r"^[ \t]*Patient Information\b[^\n]*\n[ \t]*(\S[^\n]*?)(?:\s{2,}|$)",
        pycompat::re::Flags {
            multiline: true,
            ..ANY_CASE
        },
    )
});
static BORN: Pattern = LazyLock::new(|| {
    Regex::new(
        r"\bDOB:\s*(\d{2})/(\d{2})/(\d{4})",
        pycompat::re::Flags {
            ascii: true,
            ..ANY_CASE
        },
    )
});

/// A name isn't one word nor starts small ("Patient: fasting")
fn is_name(said: &str) -> bool {
    split(said).nth(1).is_some() && !said.chars().next().is_some_and(char::is_lowercase)
}

/// Notes whose reports the pages say they are: each name printed as the patient's, with the birth date nearest after it
/// (the file's first, where it names one person alone)
fn whose(pages: &[Option<String>], read: &mut Read, b: &mut Budget) -> Result<(), Stop> {
    let held = b.held();
    let size: usize = pages.iter().flatten().map(String::len).sum();
    b.hold(4 * block(size))?;
    b.cells(size / 16)?;
    let mut whole = String::with_capacity(size);
    for page in pages.iter().flatten().filter(|page| !page.is_empty()) {
        if !whole.is_empty() {
            whole.push('\n');
        }
        let page = unreturned(page);
        b.hold(page.split('\n').count() * size_of::<&str>())?;
        whole.push_str(&lines(&page).join("\n"));
    }
    // where each match starts, and its name's place
    let mut found: Vec<(usize, usize, usize)> = Vec::new();
    for regex in [&PATIENT, &PATIENT_UNDER] {
        for hit in pattern(regex)?.find_iter(&whole) {
            let hit = hit.map_err(|_| Stop::from(Refusal::OverLimit))?;
            let (Some((at, _)), Some((from, to))) = (hit.span(0), hit.span(1)) else {
                continue;
            };
            if is_name(hit.group(1).unwrap_or_default()) {
                b.hold(2 * size_of::<(usize, usize, usize)>())?;
                found.push((at, from, to));
            }
        }
        if !found.is_empty() {
            break;
        }
    }
    let mut births: Vec<(usize, String)> = Vec::new();
    for hit in pattern(&BORN)?.find_iter(&whole) {
        let hit = hit.map_err(|_| Stop::from(Refusal::OverLimit))?;
        let group = |i| hit.group(i).unwrap_or_default();
        let date = format!("{}-{}-{}", group(3), group(1), group(2));
        b.hold(block(date.len()) + 2 * size_of::<(usize, String)>())?;
        births.push((hit.span(0).map_or(0, |span| span.0), date));
    }
    let first_born = births.first().map_or("", |born| born.1.as_str());
    let mut people = Vec::new();
    if found.is_empty() {
        people.extend(people::person("", first_born));
    }
    for (i, &(_, from, to)) in found.iter().enumerate() {
        let then = found.get(i + 1).map_or(usize::MAX, |next| next.0);
        let after = births.partition_point(|born| born.0 < to);
        let born = births
            .get(after)
            .filter(|born| born.0 < then)
            .map(|born| born.1.as_str());
        let alone = if found.len() == 1 { first_born } else { "" };
        let name = whole.get(from..to).unwrap_or_default();
        let person = people::person(name, born.unwrap_or(alone));
        if let Some(person) = person {
            b.hold(block(person.name.len()) + block(person.born.len()) + 2 * size_of_val(&person))?;
            people.push(person);
        }
    }
    let kept: usize = people
        .iter()
        .map(|p| block(p.name.len()) + block(p.born.len()) + 2 * size_of_val(p))
        .sum();
    read.notes.whose.extend(people);
    b.give_back(held.saturating_add(u64::try_from(kept).unwrap_or(u64::MAX)));
    Ok(())
}

/// The upload's reports as they are read, a file at a time
pub struct Reports {
    edition: Edition,
    kept: Vec<Kept>,
    refused: Vec<(Rel, Why)>,
    /// Each document's key, with the file that had it first
    seen: HashMap<String, Rel>,
    /// What is said of the files, and of whom they are
    read: Read,
}

impl Reports {
    pub fn new(edition: Edition) -> Reports {
        Reports {
            edition,
            kept: Vec::new(),
            refused: Vec::new(),
            seen: HashMap::new(),
            read: Read::default(),
        }
    }

    /// A file that couldn't be read
    pub fn refuse(&mut self, rel: &str, why: Why, b: &mut Budget) -> Result<(), Stop> {
        b.hold(block(rel.len()) + 2 * size_of::<(Rel, Why)>())?;
        self.refused.push((rel.to_owned(), why));
        Ok(())
    }

    fn took(&mut self, rel: &str, b: &mut Budget) -> Result<(), Stop> {
        b.hold(block(rel.len()) + 2 * size_of::<Rel>())?;
        self.read.took.push(rel.to_owned());
        Ok(())
    }

    fn warn(&mut self, warning: Warning, said: usize, b: &mut Budget) -> Result<(), Stop> {
        b.hold(block(said) + 2 * size_of::<Warning>())?;
        self.read.warnings.push(warning);
        Ok(())
    }

    /// A file's pages as text, None for a page that couldn't be read; `key` is its document's
    pub fn add(
        &mut self,
        rel: &str,
        pages: &[Option<String>],
        key: &str,
        names: &LabNames,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let front = pages.first().and_then(Option::as_deref).unwrap_or_default();
        let found = knowing(front, b)?;
        let lay = match found.as_slice() {
            [lay] => *lay,
            [] => {
                let blank = pages.iter().flatten().all(|page| strip(page).is_empty());
                let why = if blank { Why::Scan } else { Why::Unknown };
                return self.refuse(rel, why, b);
            }
            several => {
                let labs = several.iter().map(|lay| lay.label()).collect();
                return self.refuse(rel, Why::Several(labs), b);
            }
        };
        if let Some(before) = self.seen.get(key) {
            let said = format!("{rel} is the same file as {before} and was read once.");
            let size = said.len();
            self.warn(Warning::Plain(said), size, b)?;
            return self.took(rel, b);
        }
        b.hold(block(key.len()) + block(rel.len()) + 2 * size_of::<(String, Rel)>())?;
        self.seen.insert(key.to_owned(), rel.to_owned());
        let report = report::read(lay, pages, names, None, b)?;
        self.said(rel, lay, &report, b)?;
        if report.results.is_empty() {
            let why = Why::NoResults {
                label: lay.label(),
                bare: report.unmatched == 0 && report.undated == 0,
            };
            return self.refuse(rel, why, b);
        }
        whose(pages, &mut self.read, b)?;
        b.hold(
            block(rel.len())
                + block(key.len())
                + block(report.provider.len())
                + block(report.specimen.len())
                + 2 * size_of::<Kept>(),
        )?;
        self.kept.push(Kept {
            rel: rel.to_owned(),
            lay,
            key: key.to_owned(),
            provider: report.provider,
            specimen: report.specimen,
            results: report.results,
        });
        self.took(rel, b)
    }

    /// The notes on what of a file's pages wasn't read
    fn said(
        &mut self,
        rel: &str,
        lay: &dyn Layout,
        report: &Report,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let lines = report_lines(rel, lay, report, "the PDF");
        for line in lines {
            let size = line.len();
            self.warn(Warning::Plain(line), size, b)?;
        }
        if report.results.is_empty() {
            return Ok(());
        }
        for may in [true, false] {
            let pages: Vec<String> = report
                .untabled
                .iter()
                .filter(|(_, m)| *m == may)
                .map(|(page, _)| page.to_string())
                .collect();
            let Some((last, before)) = pages.split_last() else {
                continue;
            };
            let many = !before.is_empty();
            let s = if many { "s" } else { "" };
            let and = if many {
                format!("{} and ", before.join(", "))
            } else {
                String::new()
            };
            let them = if many { "them" } else { "it" };
            let said = format!("{rel}: page{s} {and}{last}: no results table was read on {them}");
            let warning = if may {
                Warning::Check(format!(
                    "{said}, so any results there were left out. Check {them} in the PDF."
                ))
            } else {
                Warning::Plain(format!("{said}."))
            };
            let size = said.len() + 80;
            self.warn(warning, size, b)?;
        }
        Ok(())
    }

    /// The records of all the reports, or why none was read
    pub fn finish(self, names: &LabNames, b: &mut Budget) -> Result<Read, Stop> {
        let Reports {
            edition,
            kept,
            refused,
            mut read,
            ..
        } = self;
        if kept.is_empty() {
            return Err(Refusal::PdfLabs(PdfLabsRefusal::NoneRead(refused)).into());
        }
        let mut warnings = Vec::new();
        for (rel, why) in refused {
            let text = format!("Not read: {}", why.said(&rel, edition));
            b.hold(block(text.len()) + block(rel.len()) + 2 * size_of::<Warning>())?;
            warnings.push(if edition == Edition::Phone {
                // one that holds no results lacks nothing a person could name
                let why = !matches!(why, Why::Scan | Why::Unknown);
                Warning::NotRead {
                    text,
                    file: rel,
                    why,
                }
            } else {
                Warning::Plain(text)
            });
        }
        warnings.append(&mut read.warnings);
        read.data = build(&kept, names, None, &mut warnings, b)?;
        read.warnings = warnings;
        Ok(read)
    }
}

/// What is said of the lines and pages of a report that weren't read; `within` is where to check a line
pub(in crate::import) fn report_lines(
    rel: &str,
    lay: &dyn Layout,
    report: &Report,
    within: &str,
) -> Vec<String> {
    let mut lines = Vec::new();
    let n = report.unmatched;
    if n > 0 {
        let shown: Vec<String> = report
            .quoted
            .iter()
            .map(|(page, line, text)| format!("page {page} line {line} ({})", quote(text)))
            .collect();
        let mut shown = shown.join(", ");
        let more = n.saturating_sub(report::QUOTED);
        if more > 0 {
            shown.push_str(&format!(" and {more} more"));
        }
        let (s, were) = if n == 1 { ("", "was") } else { ("s", "were") };
        lines.push(format!(
            "{rel}: {n} line{s} in the results table didn't match the {} layout and {were} left out: {shown}. \
             Check them in {within}.",
            lay.label()
        ));
    }
    let n = report.undated;
    if n > 0 {
        let (s, were) = if n == 1 { ("", "was") } else { ("s", "were") };
        lines.push(format!(
            "{rel}: {n} result{s} came before any collection date and {were} left out."
        ));
    }
    let pages: Vec<String> = report.unreadable.iter().map(usize::to_string).collect();
    if !pages.is_empty() {
        let (s, were) = if pages.len() == 1 {
            ("", "was")
        } else {
            ("s", "were")
        };
        lines.push(format!(
            "{rel}: page{s} {} couldn't be read and {were} left out.",
            pages.join(", ")
        ));
    }
    lines
}

/// A line as a note quotes it: its words, cut where long
fn quote(line: &str) -> String {
    let line = join_words(line);
    if line.chars().nth(60).is_none() {
        format!("\"{line}\"")
    } else {
        format!("\"{}...\"", first(&line, 57))
    }
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    named(files, b)?;
    let Some(pdfs) = pdfs(files)? else {
        return Err(Refusal::PdfLabs(PdfLabsRefusal::Alongside).into());
    };
    if pdfs.is_empty() {
        return Err(Refusal::PdfLabs(PdfLabsRefusal::NoPdf).into());
    }
    b.hold(pdfs.len() * size_of::<Listed>())?;
    let most = usize::try_from(b.limits().pdf.report_pages).unwrap_or(usize::MAX);
    let mut reports = Reports::new(a.edition);
    for (rel, file) in pdfs {
        b.next_file();
        if !is_pdf(file, false, a.edition, b)? {
            reports.refuse(rel, Why::NotPdf, b)?;
            continue;
        }
        let held = b.held();
        let read = match bytes(file, b)? {
            Ok(raw) => pages(&raw, most, b)?.map(|pages| (raw, pages)),
            Err(why) => Err(why),
        };
        let (raw, pages) = match read {
            Ok(read) => read,
            Err(why) => {
                b.give_back(held);
                reports.refuse(rel, why, b)?;
                continue;
            }
        };
        let key = pdf_file_id(raw.0.as_slice()).map_err(|_| Stop::Unreadable)?;
        // the file's bytes are given back before its pages are read, and its pages after
        let size = raw.0.len();
        drop(raw);
        b.release(size);
        let before = b.held();
        reports.add(rel, &pages, &key, &a.names, b)?;
        let kept = b.held().saturating_sub(before);
        b.give_back(held.saturating_add(kept));
    }
    reports.finish(&a.names, b)
}
