//! What of an upload was chosen and not read

use pycompat::json::Value;

use super::OpenError;
use super::csv::mapper::sniff;
use super::pdf_labs;
use super::said::file;
use crate::Edition;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Arc;

use super::registry::{Left, PhoneLeft, detected};
use super::{Ask, Budget, Data, Files, IMPORTERS, Importer, Notes, Rel, Stop, Warning};

/// What becomes of a thing that wasn't read when it is added by itself
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum How {
    /// It is read
    Alone,
    /// It is read once its columns are matched
    Columns,
    /// The importer that takes it refuses it
    Unfit,
    /// It is a zip inside a zip, which nothing opens
    Zip,
}

impl How {
    /// 0.4.2's word for it
    pub(in crate::import) fn word(self) -> &'static str {
        match self {
            How::Alone => "alone",
            How::Columns => "columns",
            How::Unfit => "unfit",
            How::Zip => "zip",
        }
    }
}

/// Names said of one kind, the rest counted
pub const SAID_UNREAD: usize = 5;

/// 1001 as "1,001"
pub(in crate::import) fn grouped(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (at, c) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// The first names, and how many more
fn listed(names: &[&str]) -> String {
    let said: Vec<String> = names.iter().take(SAID_UNREAD).map(|n| file(n)).collect();
    let mut out = said.join(", ");
    let more = names.len().saturating_sub(SAID_UNREAD);
    if more > 0 {
        out.push_str(&format!(" and {} more", grouped(more)));
    }
    out
}

/// The warning that names what wasn't read, with what to do; "" with nothing to say. `unchecked`: there are files beside
/// these that weren't tried against the importers.
pub fn unread_said(things: &[(String, How)], unchecked: bool) -> String {
    let of = |hows: &[How]| -> Vec<&str> {
        let these = things.iter().filter(|(_, how)| hows.contains(how));
        these.map(|(name, _)| name.as_str()).collect()
    };
    let names = of(&[How::Alone, How::Columns]);
    let unfit = of(&[How::Unfit]);
    let inner = of(&[How::Zip]);
    let mut out = Vec::new();
    if !names.is_empty() {
        let mut said = listed(&names);
        if unchecked {
            said.push_str(if names.len() > SAID_UNREAD {
                ", and"
            } else {
                " and"
            });
            said.push_str(" other files that weren't checked");
        }
        let again = if names.len() == 1 && !unchecked {
            "it again by itself"
        } else {
            "them again by themselves"
        };
        out.push(format!(
            "Not read in this import: {said}. Sanguity reads one kind of file at a time: add {again}."
        ));
    } else if unchecked {
        out.push(
            "Some files weren't checked, so some may not have been read. Sanguity reads one kind of file at a time: \
             add any you're missing again by themselves."
                .to_owned(),
        );
    }
    if !unfit.is_empty() {
        let it = if unfit.len() == 1 { "it" } else { "them" };
        let head = if names.is_empty() {
            "Not read in this import"
        } else {
            "Also not read"
        };
        out.push(format!(
            "{head}: {}. Something about {it}, such as a missing column, keeps Sanguity from reading {it}.",
            listed(&unfit)
        ));
    }
    if !inner.is_empty() {
        let (are, they, add) = if inner.len() == 1 {
            ("is a zip", "it wasn", "it by itself if it holds")
        } else {
            ("are zips", "they weren", "them by themselves if they hold")
        };
        out.push(format!(
            "{} {are} inside a zip, so {they}'t opened: add {add} records.",
            listed(&inner)
        ));
    }
    out.join(" ")
}

/// A thing that was chosen and not read: a zip, a loose file or an export's folder
#[derive(Clone, PartialEq, Eq)]
pub struct Thing {
    pub name: String,
    pub paths: Vec<Rel>,
    pub how: How,
    /// The importer that read the upload is the one that would take it, and says itself what it lacks
    pub told: bool,
}

/// What becomes of it alone
impl std::fmt::Debug for Thing {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{:?}({})", self.how, self.paths.len())
    }
}

/// What was beside what `importer` read
pub struct Around<'a> {
    /// By file: the zip it was unpacked from
    pub zips: &'a BTreeMap<Rel, Rel>,
    /// Files read some other way
    pub done: &'a BTreeSet<Rel>,
    /// Files offered to be kept as documents already
    pub offered: &'a BTreeSet<Rel>,
    /// Files the importer left out with a note of why
    pub refused: &'a BTreeSet<Rel>,
}

/// (and a name starting with a dot) what a computer leaves beside files
const BESIDE: [&str; 2] = ["thumbs.db", "desktop.ini"];
/// What no importer reads, by its name: skipped before anything is counted
const NEVER: [&str; 30] = [
    ".jpg", ".jpeg", ".png", ".gif", ".heic", ".tif", ".tiff", ".bmp", ".webp", ".mp4", ".mov",
    ".avi", ".mp3", ".wav", ".m4a", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt",
    ".ods", ".xsl", ".xslt", ".css", ".js", ".gpx", ".dcm", ".htm",
];
const NEVER_MORE: [&str; 2] = [".html", ".rtf"];
/// Things not read that are tried against every importer, at most; past it, said not to be checked
const PROBE_MAX: usize = 300;
/// ...and those of PDFs alone
const PDF_PROBE_MAX: usize = 5;
/// PDFs of one thing that are looked at for a lab report
const DETECT_PDFS: usize = 3;

/// The last `n` characters in lower case, which is all an ending of `n` ASCII characters can be in
fn tail(rel: &str, n: usize) -> String {
    let from = rel.char_indices().rev().take(n).last();
    let from = from.map_or(rel.len(), |(at, _)| at);
    pycompat::text::lower(rel.get(from..).unwrap_or_default())
}

fn ends(rel: &str, end: &str) -> bool {
    tail(rel, end.len()).ends_with(end)
}

/// The longest ending of [`NEVER`] and [`NEVER_MORE`]
const LONGEST_NEVER: usize = 5;

fn never(rel: &str) -> bool {
    let low = tail(rel, LONGEST_NEVER);
    NEVER
        .iter()
        .chain(&NEVER_MORE)
        .any(|end| low.ends_with(end))
}

fn beside(rel: &str) -> bool {
    let name = rel.rsplit('/').next().unwrap_or_default();
    // no longer name lowers to one of the two
    name.starts_with('.')
        || (name.len() <= 32 && BESIDE.contains(&pycompat::text::lower(name).as_str()))
}

/// What's a picture or a paper by its name, and holds no table or measurement of its own
fn paper(rel: &str) -> bool {
    (never(rel) && !ends(rel, ".gpx"))
        || [".pdf", ".txt", ".pages"].iter().any(|end| ends(rel, end))
}

/// The folder a file is in: "" or "a/b/"
fn folder(rel: &str) -> &str {
    rel.rfind('/')
        .and_then(|at| rel.get(..=at))
        .unwrap_or_default()
}

fn last_name(rel: &str) -> &str {
    rel.rsplit('/').next().unwrap_or_default()
}

/// A call made to find out about a thing that wasn't read, with a budget of its own whose work `b` is charged for.
/// None where it was refused, or `b` has no more to give.
fn probe<T>(
    b: &mut Budget,
    files: usize,
    call: impl FnOnce(&mut Budget) -> Result<T, Stop>,
) -> Result<Option<T>, Stop> {
    let mut own = Budget::new(b.limits());
    let out = match call(&mut own) {
        Ok(out) => Some(out),
        Err(Stop::Unreadable) => return Err(Stop::Unreadable),
        Err(Stop::Refused(_)) => None,
    };
    Ok(b.charge(&own, files).is_ok().then_some(out).flatten())
}

/// A thing as it was chosen: its name, the folder it was in, and its files
struct Item {
    name: Arc<Rel>,
    /// The folder it was in: the start of a path, and how much of it
    at: (Arc<Rel>, usize),
    files: Files,
    rels: Vec<Arc<Rel>>,
}

impl Item {
    fn new(name: Arc<Rel>, at: (Arc<Rel>, usize), files: Files) -> Item {
        let rels = files.paths().cloned().collect();
        Item {
            name,
            at,
            files,
            rels,
        }
    }

    /// The files as they'd be uploaded by themselves: without the folder they were in
    fn alone(&self, b: &mut Budget) -> Result<(Files, usize), Stop> {
        let (path, end) = &self.at;
        alone(path.get(..*end).unwrap_or_default(), &self.files, b)
    }

    fn all(&self, end: &str) -> bool {
        self.rels.iter().all(|r| ends(r, end))
    }
}

/// The files without the folder `at`, and the bytes of the names that made, which are held until released
fn alone(at: &str, files: &Files, b: &mut Budget) -> Result<(Files, usize), Stop> {
    let (files, made) = files.renamed(|rel| match rel.strip_prefix(at) {
        Some(rest) if !at.is_empty() => Some(rest.to_owned()),
        _ => None,
    });
    b.hold(made)?;
    Ok((files, made))
}

/// A path as the answer names it, which is a copy that stays held
fn said_path(rel: &str, b: &mut Budget) -> Result<Rel, Stop> {
    b.hold(rel.len())?;
    Ok(rel.to_owned())
}

/// What was chosen: each export's own files, then each zip and each other file
fn items(
    files: &Files,
    importer: &Importer,
    zips: &BTreeMap<Rel, Rel>,
    a: &Ask,
    b: &mut Budget,
) -> Result<Vec<Item>, Stop> {
    let all: HashSet<&Rel> = files.iter().map(|(rel, _)| rel).collect();
    let mut from = zips.values();
    let one = from.next();
    let whole = zips.len() == all.len() && one.is_some() && from.all(|z| Some(z) == one);
    let chosen: HashSet<&Rel> = zips
        .iter()
        .filter(|(_, zip)| whole || !zip.contains('/'))
        .map(|(rel, _)| rel)
        .collect();
    let pool = files.that(|rel, _| !chosen.contains(rel) && !beside(rel));
    let mut out = Vec::new();
    let mut gone: HashSet<Arc<Rel>> = HashSet::new();
    let mut exporting: Vec<&Importer> = IMPORTERS.iter().filter(|m| m.exports.is_some()).collect();
    // an export of Sanguity's own first, which holds other formats' uploads, then the one that read
    exporting.sort_by_key(|m| (m.own.is_none(), m.name != importer.name, m.name));
    for m in exporting {
        let Some(exports) = m.exports else { continue };
        let left = pool.that(|rel, _| !gone.contains(rel));
        let count = left.iter().count();
        let found = probe(b, count, |own| exports(&left, a, own))?.unwrap_or_default();
        // by file: the export it is
        let mut of: HashMap<&Rel, usize> = HashMap::new();
        for (at, (root, held)) in found.iter().enumerate() {
            // an export found inside a dropped folder's zip is that zip's, which is what can be added again
            for rel in held {
                if zips.get(rel).is_none_or(|z| z.starts_with(root.as_str())) {
                    of.entry(rel).or_insert(at);
                }
            }
        }
        let mut each: Vec<Files> = found.iter().map(|_| Files::default()).collect();
        for (rel, one) in left.each() {
            if let Some(its) = of.get(rel).and_then(|&at| each.get_mut(at)) {
                its.append(one);
            }
        }
        for ((root, _), its) in found.iter().zip(each) {
            let first = its
                .paths()
                .min_by_key(|r| (r.matches('/').count(), r.as_str()));
            let Some(first) = first else { continue };
            let name = match root.trim_end_matches('/') {
                "" => first.clone(),
                folder => Arc::new(folder.to_owned()),
            };
            gone.extend(its.paths().cloned());
            let at = (Arc::new(root.clone()), root.len());
            b.hold(root.len().saturating_mul(2))?;
            out.push(Item::new(name, at, its));
        }
    }
    let pooled: HashSet<&Rel> = pool
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| !gone.contains(*rel))
        .collect();
    // each zip's files, in the order the zips are met
    let mut zipped: Vec<(&Rel, Files)> = Vec::new();
    let mut place: BTreeMap<&Rel, usize> = BTreeMap::new();
    // a zip left inside a zip is loose here too, to be said
    let mut loose = Vec::new();
    for (rel, one) in files.each() {
        let zip = zips
            .get(rel)
            .filter(|_| chosen.contains(rel) || pooled.contains(rel));
        if let Some(zip) = zip {
            let at = *place.entry(zip).or_insert_with(|| {
                zipped.push((zip, Files::default()));
                zipped.len() - 1
            });
            if let Some((_, its)) = zipped.get_mut(at) {
                its.append(one);
            }
        } else if pooled.contains(rel) {
            let folder = folder(rel).len();
            let path = one.paths().next().cloned();
            if let Some(path) = path {
                loose.push(Item::new(path.clone(), (path, folder), one));
            }
        }
    }
    for (zip, its) in zipped {
        // without the ".zip"
        let cut = zip.char_indices().rev().nth(3).map_or(0, |(at, _)| at);
        let at = format!("{}/", zip.get(..cut).unwrap_or_default());
        b.hold(at.len().saturating_add(zip.len()))?;
        let end = at.len();
        out.push(Item::new(Arc::new(zip.clone()), (Arc::new(at), end), its));
    }
    out.append(&mut loose);
    out.retain(|item| !item.rels.iter().all(|r| never(r)));
    Ok(out)
}

/// (phone) Whether a lab report's layout knows one of the first PDFs among these files; none where the look was
/// refused or `b` has no more to give
fn known_report(
    files: &Files,
    a: &Ask,
    count: usize,
    b: &mut Budget,
) -> Result<Option<bool>, Stop> {
    probe(b, count, |own| {
        pdf_labs::any_known(files, a, DETECT_PDFS, own)
    })
}

/// The importer that would take these files uploaded by themselves, and what becomes of them there
fn hit(
    alone: &Files,
    a: &Ask,
    b: &mut Budget,
    pdf: bool,
) -> Result<Option<Option<(&'static Importer, How)>>, Stop> {
    let count = alone.iter().count();
    // (phone) a report is read beside whatever else is there
    if a.edition == Edition::Phone && !pdf {
        let Some(known) = known_report(alone, a, count, b)? else {
            return Ok(None);
        };
        if known {
            return Ok(Some(Some((&pdf_labs::IMPORTER, How::Alone))));
        }
    }
    let mut best: Option<(f64, &'static Importer)> = None;
    for m in IMPORTERS {
        let Some(score) = probe(b, count, |own| detected(m, alone, a, own))? else {
            return Ok(None);
        };
        if best.is_none_or(|(s, _)| score > s) {
            best = Some((score, m));
        }
    }
    // a PDF only when a lab report's layout is recognised: any PDF scores low, to be told why it can't be read
    let least = if pdf { 0.9 } else { super::registry::THRESHOLD };
    if let Some((score, m)) = best
        && score >= least
    {
        let reads = match m.reads {
            None => true,
            Some(reads) => match probe(b, count, |own| reads(alone, a, own))? {
                Some(read) => !read.is_empty(),
                None => return Ok(None),
            },
        };
        let how = if reads { How::Alone } else { How::Unfit };
        return Ok(Some(Some((m, how))));
    }
    let tables = alone
        .iter()
        .all(|(r, _)| ends(r, ".csv") || ends(r, ".tsv"));
    if tables {
        let Some(sniffed) = probe(b, count, |own| sniff(alone, a.edition, own))? else {
            return Ok(None);
        };
        if sniffed.is_some() {
            let csv = IMPORTERS.iter().find(|m| m.name == "csv");
            return Ok(Some(csv.map(|m| (m, How::Columns))));
        }
    }
    Ok(Some(None))
}

/// The files an importer reads, or none where that was refused
fn reads_of(
    importer: &Importer,
    files: &Files,
    a: &Ask,
    b: &mut Budget,
) -> Result<BTreeSet<Rel>, Stop> {
    let Some(reads) = importer.reads else {
        return Ok(BTreeSet::new());
    };
    let count = files.iter().count();
    let read = probe(b, count, |own| reads(files, a, own))?;
    Ok(read.unwrap_or_default().into_iter().collect())
}

/// Those of the files that are there: one whose size says it is missing is never named
fn there(files: &Files) -> Files {
    files.that(|_, file| file.size() != Err(OpenError::Missing))
}

/// What was chosen that the importer read nothing of and that some importer would take by itself, by name; and the files
/// that weren't checked
pub fn unread(
    files: &Files,
    importer: &Importer,
    around: &Around<'_>,
    a: &Ask,
    b: &mut Budget,
) -> Result<(Vec<Thing>, Vec<Rel>), Stop> {
    if importer.flags.reads_scan {
        return Ok((Vec::new(), Vec::new()));
    }
    let files = there(files);
    let count = files.iter().count();
    let read = reads_of(importer, &files, a, b)?;
    let named = |r: &Rel| read.contains(r) || around.done.contains(r);
    // what it took, and of what it named what it left out
    let ours = |r: &Rel| named(r) && !around.refused.contains(r);
    let refused = |r: &Rel| named(r) && around.refused.contains(r);
    let mut out = Vec::new();
    let mut unchecked = Vec::new();
    let mut left = Vec::new();
    let zips_in = |item: &Item, out: &mut Vec<Thing>, b: &mut Budget| {
        let inner = item.rels.iter().filter(|r| {
            ends(r, ".zip") && !ours(r) && !around.offered.contains(r.as_str()) && count > 1
        });
        for r in inner {
            out.push(Thing {
                name: said_path(last_name(r), b)?,
                paths: vec![said_path(r, b)?],
                how: How::Zip,
                told: false,
            });
        }
        Ok::<(), Stop>(())
    };
    let all = items(&files, importer, around.zips, a, b)?;
    let only = all.len() == 1;
    for item in all {
        if item
            .rels
            .iter()
            .all(|r| around.offered.contains(r.as_str()))
        {
            continue;
        }
        let mut its = only || item.rels.iter().any(|r| ours(r));
        if !its && importer.reads.is_none() {
            let (alone, made) = item.alone(b)?;
            let score = probe(b, item.rels.len(), |own| detected(importer, &alone, a, own))?;
            b.release(made);
            its = score.is_some_and(|s| s >= super::registry::THRESHOLD);
        }
        if its {
            let export = match importer.exports {
                Some(exports) if item.rels.iter().any(|r| ends(r, ".zip")) => {
                    let found = probe(b, item.rels.len(), |own| exports(&item.files, a, own))?;
                    found.is_some_and(|e| !e.is_empty())
                }
                _ => false,
            };
            if !export {
                zips_in(&item, &mut out, b)?;
            }
        } else if item.rels.iter().all(|r| refused(r)) {
            out.push(Thing {
                name: said_path(&item.name, b)?,
                paths: sorted(&item.rels, b)?,
                how: How::Unfit,
                told: true,
            });
        } else {
            left.push(item);
        }
    }
    // plain text last: what a cap leaves unchecked is then the least likely to be records
    left.sort_by(|x, y| (x.all(".txt"), &x.name).cmp(&(y.all(".txt"), &y.name)));
    let (mut probes, mut pdfs) = (0_usize, 0_usize);
    for item in left {
        if item.all(".zip") {
            zips_in(&item, &mut out, b)?;
            continue;
        }
        let pdf = item.all(".pdf");
        let spent = if pdf {
            pdfs >= PDF_PROBE_MAX
        } else {
            probes >= PROBE_MAX
        };
        if spent {
            unchecked.extend(item.rels);
            continue;
        }
        pdfs += usize::from(pdf);
        probes += usize::from(!pdf);
        let (alone, made) = item.alone(b)?;
        let found = hit(&alone, a, b, pdf)?;
        b.release(made);
        match found {
            None => unchecked.extend(item.rels),
            Some(Some((m, how))) => {
                let mine = m.name == importer.name;
                let how = if mine && item.rels.iter().any(|r| refused(r)) {
                    How::Unfit
                } else {
                    how
                };
                out.push(Thing {
                    name: said_path(&item.name, b)?,
                    paths: sorted(&item.rels, b)?,
                    how,
                    told: mine && how != How::Alone,
                });
            }
            // not all of them were looked at
            Some(None) if pdf && item.rels.len() > DETECT_PDFS => unchecked.extend(item.rels),
            Some(None) => zips_in(&item, &mut out, b)?,
        }
    }
    out.sort_by(|x, y| {
        (&x.name, &x.paths, x.how.word(), x.told).cmp(&(&y.name, &y.paths, y.how.word(), y.told))
    });
    Ok((out, sorted(&unchecked, b)?))
}

/// The paths as the answer names them, in order
fn sorted(rels: &[Arc<Rel>], b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let mut rels: Vec<&Rel> = rels.iter().map(Arc::as_ref).collect();
    rels.sort();
    rels.into_iter().map(|r| said_path(r, b)).collect()
}

/// The importer's notes of files it didn't read, put with what [`unread`] found, so nothing is said twice: the things,
/// the warnings to keep, and those of them to show open
pub fn noted(
    importer: &Importer,
    mut things: Vec<Thing>,
    warnings: Vec<Warning>,
) -> (Vec<Thing>, Vec<Warning>, Vec<String>) {
    let of: BTreeMap<&Rel, usize> = things
        .iter()
        .enumerate()
        .flat_map(|(at, thing)| thing.paths.iter().map(move |r| (r, at)))
        .collect();
    let mut kept = Vec::new();
    let mut shown = Vec::new();
    let mut said_of = BTreeSet::new();
    for warning in warnings {
        let found = match &warning {
            Warning::NotRead { text, file, why } => of
                .get(file)
                .and_then(|&at| things.get(at).map(|t| (at, t, *why, text))),
            _ => None,
        };
        if let Some((at, thing, why, text)) = found {
            if thing.how == How::Alone || !why || (importer.name == "csv" && !thing.told) {
                continue;
            }
            if (thing.told || thing.how == How::Unfit) && shown.len() < SAID_UNREAD {
                shown.push(text.clone());
                said_of.insert(at);
            }
        }
        kept.push(warning);
    }
    // two things of one name are both marked
    let names: BTreeSet<String> = said_of
        .iter()
        .filter_map(|&at| things.get(at).map(|t| t.name.clone()))
        .collect();
    for thing in &mut things {
        thing.told = names.contains(&thing.name);
    }
    (things, kept, shown)
}

/// What a health summary's zip has around it by the standard portals write it to (IHE XDM): how to open it, its list
/// and its looks. `rest` is what follows the folder, in lower case.
fn is_wrapping(rest: &str) -> bool {
    if matches!(rest, "readme.txt" | "index.htm" | "index.html") {
        return true;
    }
    let Some((set, name)) = rest
        .strip_prefix("ihe_xdm/")
        .and_then(|r| r.split_once('/'))
    else {
        return false;
    };
    !set.is_empty()
        && !name.contains('/')
        && (name == "metadata.xml"
            || [".xsl", ".css"]
                .iter()
                .any(|end| name.len() > end.len() && name.ends_with(end)))
}

/// Those of the files that are only an XDM zip's wrapping
fn wrapping(files: &Files) -> HashSet<&Rel> {
    const INSIDE: &[u8] = b"/ihe_xdm/";
    // where each's folder of it ends, and whether the XDM folder is what follows. In ASCII alone, so that the places
    // stay the file's own.
    let at: Vec<(&Rel, usize, bool)> = files
        .iter()
        .map(|(rel, _)| {
            let bytes = rel.as_bytes();
            let top = |from: usize| {
                let name = INSIDE.get(1..).unwrap_or_default();
                let start = bytes.get(from..from + name.len());
                start.is_some_and(|start| start.eq_ignore_ascii_case(name))
            };
            let inside = if top(0) {
                Some(0)
            } else {
                let mut windows = bytes.windows(INSIDE.len());
                let found = windows.position(|w| w.eq_ignore_ascii_case(INSIDE));
                found.map(|at| at + 1)
            };
            let from = inside.unwrap_or_else(|| folder(rel).len());
            (rel, from, top(from))
        })
        .collect();
    let roots: HashSet<&str> = at
        .iter()
        .filter(|(_, _, xdm)| *xdm)
        .filter_map(|(rel, from, _)| rel.get(..*from))
        .collect();
    at.iter()
        .filter(|(rel, from, _)| {
            rel.get(..*from).is_some_and(|root| roots.contains(root))
                && rel
                    .get(*from..)
                    .is_some_and(|rest| is_wrapping(&rest.to_ascii_lowercase()))
        })
        .map(|(rel, _, _)| *rel)
        .collect()
}

/// What was read and said of an upload, on a phone
pub(in crate::import) struct Reading<'a> {
    pub took: &'a [Rel],
    pub notes: &'a Notes,
    pub data: &'a Data,
}

/// The files the data's documents link to
fn linked(data: &Data) -> Vec<Rel> {
    let Data::Value(Value::Object(data)) = data else {
        return Vec::new();
    };
    let Some(Value::Object(details)) = data.get("details") else {
        return Vec::new();
    };
    let links = details.values().filter_map(|detail| match detail {
        Value::Object(d) if matches!(d.get("type"), Some(Value::Str(t)) if t == "file") => {
            match d.get("url") {
                Some(Value::Str(url)) => url.split('#').next().map(str::to_owned),
                _ => None,
            }
        }
        _ => None,
    });
    links.collect()
}

/// What would take some of the files by themselves, and how
type Taker = Option<(&'static Importer, How)>;

/// (phone) What `importer` left of an upload, by what it said as it read and what its records link; never by looking at
/// its files again. Only what would become of a file that wasn't read, added by itself, is looked at. One that said
/// nothing of its reading leaves nothing: it isn't known. The warnings that are left come back beside it.
pub(in crate::import) fn left_by(
    files: &Files,
    importer: &Importer,
    reading: &Reading<'_>,
    warnings: Vec<Warning>,
    zips: &BTreeMap<Rel, Rel>,
    a: &Ask,
    b: &mut Budget,
) -> Result<(Vec<Thing>, PhoneLeft, Vec<Warning>), Stop> {
    let files = there(files);
    let present: HashSet<&Rel> = files.iter().map(|(rel, _)| rel).collect();
    // by file: the note that says what it lacks
    let why: BTreeMap<&Rel, &String> = warnings
        .iter()
        .filter_map(|w| match w {
            Warning::NotRead {
                file,
                why: true,
                text,
            } => Some((file, text)),
            _ => None,
        })
        .collect();
    let said_as: BTreeMap<&Rel, Option<&String>> = reading
        .notes
        .told
        .iter()
        .map(|(rel, words)| (rel, words.as_ref()))
        .collect();
    let told: BTreeSet<&Rel> = said_as
        .keys()
        .chain(why.keys())
        .copied()
        .filter(|r| present.contains(r))
        .collect();
    // the pictures and PDFs a note of several names: what can be done with each is said too
    let many: BTreeSet<&Rel> = said_as
        .iter()
        .filter(|(rel, words)| {
            words.is_none()
                && !why.contains_key(*rel)
                && [".pdf", ".jpg", ".jpeg", ".png"]
                    .iter()
                    .any(|end| ends(rel, end))
        })
        .map(|(rel, _)| *rel)
        .collect();
    let links = linked(reading.data);
    let read: BTreeSet<&Rel> = reading
        .took
        .iter()
        .chain(&links)
        .filter(|r| !told.contains(r))
        .collect();
    if read.is_empty() {
        return Ok((Vec::new(), PhoneLeft::default(), warnings));
    }
    let mut around: HashSet<&Rel> = wrapping(&files);
    around.extend(reading.notes.passed_over.iter().filter(|r| !paper(r)));
    // a PDF its reader looked at and took nothing from holds no lab report, and nothing else reads one
    let mut empty: HashSet<Arc<Rel>> = files
        .paths()
        .filter(|rel| {
            importer.name == "pdf-labs" && !read.contains(rel.as_ref()) && ends(rel, ".pdf")
        })
        .cloned()
        .collect();
    let mut probed = [0_usize; 2];
    // what would take these by themselves and how: (None, "none") or (None, "late") where nothing would
    let mut becomes = |at: &str,
                       its: &Files,
                       empty: &mut HashSet<Arc<Rel>>,
                       b: &mut Budget|
     -> Result<(Taker, Left), Stop> {
        let its = its.that(|rel, _| !empty.contains(rel));
        if its
            .iter()
            .all(|(r, _)| beside(r) || never(r) || ends(r, ".zip"))
        {
            return Ok((None, Left::None));
        }
        let pdf = its.iter().all(|(r, _)| ends(r, ".pdf"));
        let most = if pdf { PDF_PROBE_MAX } else { PROBE_MAX };
        let Some(count) = probed.get_mut(usize::from(pdf)) else {
            return Ok((None, Left::Late));
        };
        if *count >= most {
            return Ok((None, Left::Late));
        }
        *count += 1;
        let pdfs = its.iter().filter(|(r, _)| ends(r, ".pdf")).count();
        let (alone, made) = alone(at, &its, b)?;
        // a lab report's layout is what a PDF is looked at for
        let found = if pdf {
            let known = known_report(&alone, a, alone.iter().count(), b)?;
            known.map(|known| known.then_some((&pdf_labs::IMPORTER, How::Alone)))
        } else {
            hit(&alone, a, b, false)?
        };
        b.release(made);
        Ok(match found {
            None => (None, Left::Late),
            Some(Some((m, how))) => {
                let left = match how {
                    How::Alone | How::Columns => Left::Alone,
                    How::Unfit | How::Zip => Left::None,
                };
                (Some((m, how)), left)
            }
            Some(None) if pdfs > DETECT_PDFS => (None, Left::Late),
            Some(None) => {
                empty.extend(its.paths().filter(|r| ends(r, ".pdf")).cloned());
                (None, Left::None)
            }
        })
    };
    // what was picked, each zip or loose file, in the order met
    let mut picked: Vec<(&Rel, Files)> = Vec::new();
    let mut place: BTreeMap<&Rel, usize> = BTreeMap::new();
    for (rel, one) in files.each() {
        let name = zips.get(rel).unwrap_or(rel);
        let at = *place.entry(name).or_insert_with(|| {
            picked.push((name, Files::default()));
            picked.len() - 1
        });
        if let Some((_, its)) = picked.get_mut(at) {
            its.append(one);
        }
    }
    // plain text last: what a cap leaves unchecked is then the least likely to be records
    picked.sort_by_cached_key(|(name, its)| {
        (its.iter().all(|(r, _)| ends(r, ".txt")), (*name).clone())
    });
    let mut things = Vec::new();
    let mut left: Vec<(Rel, Left)> = Vec::new();
    // those a note is of that another importer would take
    let mut taken: BTreeSet<&Rel> = BTreeSet::new();
    let mut unsure: BTreeSet<Rel> = reading.notes.unsure.clone();
    for (name, its) in &picked {
        let rels: Vec<&Rel> = its.iter().map(|(r, _)| r).collect();
        let some = rels.iter().any(|r| read.contains(r));
        let itself = rels.contains(name);
        if !some && !rels.iter().any(|r| told.contains(r)) {
            // nothing of it was read, nor said
            let at = if itself {
                folder(name).to_owned()
            } else {
                let cut = name.char_indices().rev().nth(3).map_or(0, |(at, _)| at);
                format!("{}/", name.get(..cut).unwrap_or_default())
            };
            let (found, how) = becomes(&at, its, &mut empty, b)?;
            if let Some((m, what)) = found {
                let pdfs = rels.iter().filter(|r| ends(r, ".pdf"));
                let most = if m.name == "pdf-labs" { 1 } else { DETECT_PDFS };
                // the look ends at the first report it knows
                if pdfs.clone().count() > most {
                    unsure.extend(pdfs.map(|r| (*r).clone()));
                }
                things.push(Thing {
                    name: said_path(name, b)?,
                    paths: rels
                        .iter()
                        .collect::<BTreeSet<_>>()
                        .into_iter()
                        .map(|r| said_path(r, b))
                        .collect::<Result<_, _>>()?,
                    how: what,
                    told: m.name == importer.name && what != How::Alone,
                });
                continue;
            }
            let lone = rels.len() == 1 && !rels.iter().any(|r| ends(r, ".zip"));
            if itself || how == Left::Late || lone {
                for r in &rels {
                    left.push((said_path(r, b)?, how));
                }
                continue;
            }
        }
        let mut inside: Vec<(&Rel, Files)> = its.each().collect();
        inside.sort_by(|x, y| x.0.cmp(y.0));
        for (rel, one) in inside {
            if read.contains(rel) || (some && around.contains(rel)) {
                continue;
            }
            let quiet = told.contains(rel) && !many.contains(rel);
            // what's said of it stands
            if quiet && !why.contains_key(rel) {
                continue;
            }
            if ends(rel, ".zip") {
                things.push(Thing {
                    name: said_path(last_name(rel), b)?,
                    paths: vec![said_path(rel, b)?],
                    how: How::Zip,
                    told: false,
                });
                continue;
            }
            let (found, how) = becomes(folder(rel), &one, &mut empty, b)?;
            let unfit = found.is_some_and(|(_, what)| what == How::Unfit);
            if quiet && (found.is_none_or(|(m, _)| m.name == importer.name) || unfit) {
                continue;
            }
            taken.insert(rel);
            match found {
                Some((_, what)) if rel == *name => things.push(Thing {
                    name: said_path(name, b)?,
                    paths: vec![said_path(rel, b)?],
                    how: what,
                    told: false,
                }),
                _ => left.push((said_path(rel, b)?, how)),
            }
        }
    }
    things.sort_by(|x, y| {
        (&x.name, &x.paths, x.how.word(), x.told).cmp(&(&y.name, &y.paths, y.how.word(), y.told))
    });
    let mut all_left: HashSet<&Rel> = left.iter().map(|(r, _)| r).collect();
    all_left.extend(told.iter().filter(|r| !taken.contains(*r)));
    all_left.extend(things.iter().flat_map(|t| &t.paths));
    let unsure: Vec<Rel> = unsure
        .into_iter()
        .filter(|r| all_left.contains(r))
        .collect();
    let stated: Vec<Rel> = told
        .iter()
        .filter(|r| !taken.contains(*r) || many.contains(*r))
        .map(|r| (*r).clone())
        .collect();
    let words: HashSet<&String> = said_as.values().filter_map(|w| *w).collect();
    let mut reasons = Vec::new();
    let mut kept = Vec::new();
    for warning in &warnings {
        let keep = match warning {
            Warning::NotRead { file, why, .. } => *why && !taken.contains(file),
            _ => true,
        };
        if !keep {
            continue;
        }
        match warning {
            Warning::NotRead { text, .. } => reasons.push(text.clone()),
            Warning::Plain(text) | Warning::Check(text) | Warning::LeftOut { text, .. } => {
                if words.contains(text) {
                    reasons.push(text.clone());
                }
            }
        }
        kept.push(warning.clone());
    }
    let phone = PhoneLeft {
        left,
        told: stated,
        unsure,
        reasons,
    };
    Ok((things, phone, kept))
}
