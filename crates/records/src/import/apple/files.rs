//! Which files of an upload are an export's

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;

use pycompat::text::lower;

use super::AppleRefusal;
use crate::Edition;
use crate::import::shared::under;
use crate::import::{Ask, Budget, Exports, Files, Open, Refusal, Rel, Stop};

/// Apple's DTD is some 10 KB, and the root element follows it
const HEAD_BYTES: u64 = 256 * 1024;
const ROOT: &[u8] = b"<HealthData";
/// The folders of an export beside its file
const HELD: [&str; 3] = [
    "electrocardiograms/",
    "workout-routes/",
    "clinical-records/",
];
const RECORDS_DIR: &str = "clinical-records";

/// The start of a file, at most `most` bytes. With `strict`, one that can't be read stops the read; else it has no
/// start.
pub(super) fn head(file: &dyn Open, most: u64, strict: bool) -> Result<Vec<u8>, Stop> {
    let mut head = Vec::new();
    let read = file
        .open()
        .map(|opened| opened.take(most).read_to_end(&mut head));
    match read {
        Ok(Ok(_)) => Ok(head),
        _ if strict => Err(Stop::Unreadable),
        _ => Ok(Vec::new()),
    }
}

fn contains(text: &[u8], word: &[u8]) -> bool {
    text.windows(word.len()).any(|w| w == word)
}

fn is_named_export(rel: &str) -> bool {
    lower(rel.rsplit('/').next().unwrap_or(rel)) == "export.xml"
}

/// Whether a file starts as an export does: its root element's name within its first `most` bytes. One that can't be
/// read stops.
pub(crate) fn starts_as_export(file: &dyn Open, most: u64) -> Result<bool, Stop> {
    Ok(contains(&head(file, most, true)?, ROOT))
}

/// The export.xml among the upload's files (not export_cda.xml, the clinical document beside it), else the first XML
/// file that starts as one.
/// `looked` is told the bytes of each start that is read to find it.
pub(super) fn export_file(
    files: &Files,
    strict: bool,
    looked: &mut dyn FnMut(usize) -> Result<(), Stop>,
) -> Result<Option<Rel>, Stop> {
    let mut named: Vec<&Rel> = files
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| is_named_export(rel))
        .collect();
    named.sort_by_key(|rel| (rel.matches('/').count(), *rel));
    let inside = named
        .iter()
        .find(|rel| format!("{}/", lower(rel)).contains("apple_health_export/"));
    if let Some(rel) = inside.or_else(|| named.first()) {
        return Ok(Some((*rel).clone()));
    }
    let mut all: Vec<(&Rel, &dyn Open)> = files.iter().collect();
    all.sort_by(|a, b| a.0.cmp(b.0));
    for (rel, file) in all {
        if !lower(rel).ends_with(".xml") {
            continue;
        }
        let head = head(file, HEAD_BYTES, strict)?;
        looked(head.len())?;
        if contains(&head, ROOT) {
            return Ok(Some(rel.clone()));
        }
    }
    Ok(None)
}

/// The folder a file is in: "" or "a/b/"
fn folder(rel: &str) -> &str {
    rel.rfind('/')
        .and_then(|at| rel.get(..=at))
        .unwrap_or_default()
}

/// Each export of the upload: its folder, its file and the clinical document beside it, and its own folders
fn grouped(
    files: &Files,
    strict: bool,
    b: &mut Budget,
) -> Result<BTreeMap<String, BTreeSet<Rel>>, Stop> {
    let mut all: Vec<(&Rel, &dyn Open)> = files.iter().collect();
    all.sort_by_cached_key(|(rel, _)| (!is_named_export(rel), *rel));
    // each export's folder, with the name of its file: only a file that starts as one makes its folder an export's
    let mut mains: BTreeMap<&str, &str> = BTreeMap::new();
    for (rel, file) in all {
        b.cells(1 + rel.len() / 64)?;
        b.hold(2 * size_of::<Rel>() + rel.len())?;
        let root = folder(rel);
        if lower(rel).ends_with(".xml")
            && !mains.contains_key(root)
            && contains(&head(file, HEAD_BYTES, strict)?, ROOT)
        {
            mains.insert(root, rel.get(root.len()..).unwrap_or_default());
        }
    }
    let roots = mains.keys().copied().collect();
    Ok(under(
        files.iter().map(|(rel, _)| rel),
        &roots,
        |root, below| {
            let Some(main) = mains.get(root) else {
                return false;
            };
            let stem = main.get(..main.len().saturating_sub(4)).unwrap_or_default();
            below == *main
                || HELD.iter().any(|held| below.starts_with(held))
                || lower(below) == format!("{}_cda.xml", lower(stem))
        },
    ))
}

pub(super) fn exports_of(files: &Files, strict: bool, b: &mut Budget) -> Result<Exports, Stop> {
    Ok(grouped(files, strict, b)?
        .into_iter()
        .map(|(root, its)| (root, its.into_iter().collect()))
        .collect())
}

/// Whether the upload's export is an Apple Health one, by its start
pub(super) fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let strict = a.edition == Edition::Phone;
    let mut looked = |bytes: usize| b.cells(1 + bytes / 64);
    let found = export_file(files, strict, &mut looked)?;
    let Some(file) = found.and_then(|rel| files.get(&rel)) else {
        return Ok(0.0);
    };
    let head = head(file, HEAD_BYTES, strict)?;
    looked(head.len())?;
    Ok(if !contains(&head, ROOT) {
        0.0
    } else if [
        &b"HKQuantityTypeIdentifier"[..],
        b"HKCategoryTypeIdentifier",
        b"<ExportDate",
    ]
    .iter()
    .any(|word| contains(&head, word))
    {
        1.0
    } else {
        0.9
    })
}

/// The export parse reads, with what lies beside it
pub(super) fn reads(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let strict = a.edition == Edition::Phone;
    let Some(rel) = export_file(files, strict, &mut |_| Ok(()))? else {
        return Ok(Vec::new());
    };
    let mut out = grouped(files, strict, b)?
        .remove(folder(&rel))
        .unwrap_or_default();
    out.insert(rel);
    Ok(out.into_iter().collect())
}

pub(super) fn exports(files: &Files, a: &Ask, b: &mut Budget) -> Result<Exports, Stop> {
    exports_of(files, a.edition == Edition::Phone, b)
}

/// The upload's Health Records: the files in a clinical-records folder
pub(super) fn health_records(files: &Files) -> Vec<Rel> {
    files
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| {
            let mut folders = lower(rel);
            folders.truncate(folders.rfind('/').unwrap_or(0));
            folders.split('/').any(|part| part == RECORDS_DIR)
        })
        .cloned()
        .collect()
}

/// `\s` of a pattern over bytes
fn space(b: &u8) -> bool {
    matches!(b, b' ' | b'\t'..=b'\r')
}

fn after_spaces(s: &[u8]) -> &[u8] {
    let at = s.iter().position(|b| !space(b)).unwrap_or(s.len());
    s.get(at..).unwrap_or_default()
}

/// The encoding named where `s` starts with `encoding = "..."`
fn named(s: &[u8]) -> Option<&[u8]> {
    let s = after_spaces(s.strip_prefix(b"encoding")?);
    let s = after_spaces(s.strip_prefix(b"=")?);
    let (quote, s) = s.split_first()?;
    let end = s
        .iter()
        .position(|b| !(b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-')))
        .unwrap_or(s.len());
    (matches!(quote, b'"' | b'\'') && end > 0)
        .then(|| s.get(..end))
        .flatten()
}

/// Refuses what isn't UTF-8 by the file's first bytes. Only the bytes before a first `>` are looked through for the
/// declaration, and each is looked at a bounded number of times.
pub(super) fn check_encoding(head: &[u8]) -> Result<(), Stop> {
    let refuse = |why| Err(Stop::from(Refusal::Apple(why)));
    if head.starts_with(&[0xff, 0xfe])
        || head.starts_with(&[0xfe, 0xff])
        || head.iter().take(4).any(|&b| b == 0)
    {
        return refuse(AppleRefusal::NotUtf8);
    }
    let Some(declared) = head.strip_prefix(b"<?xml") else {
        return Ok(());
    };
    let found = declared
        .iter()
        .enumerate()
        .take_while(|&(_, &b)| b != b'>')
        .find_map(|(at, _)| declared.get(at..).and_then(named));
    let Some(found) = found else {
        return Ok(());
    };
    let plain: Vec<u8> = found
        .iter()
        .filter(|&&b| b != b'-' && b != b'_')
        .map(u8::to_ascii_lowercase)
        .collect();
    if matches!(plain.as_slice(), b"utf8" | b"usascii" | b"ascii") {
        Ok(())
    } else {
        refuse(AppleRefusal::OtherEncoding)
    }
}
