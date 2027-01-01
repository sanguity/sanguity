//! What an export holds: where its data file is, which files are the export's, and its photos

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;
use std::ops::Bound;

use pycompat::text::is_space;

use super::OwnRefusal;
use crate::Edition;
use crate::import::ccda::head;
use crate::import::{Budget, Exports, Files, Open, OpenError, Refusal, Rel, Stop};
use crate::read::photo::{Taken, taken};

/// What a name kept of an upload's file takes beside its text
const NAME_COST: usize = 64;
const DATA: &str = "data.json";
const README: &str = "README.txt";
/// How a README of an export begins
const SAID: &[u8] = b"Sanguity export";
/// What the data file of Sanguity's records holds
const SIGNATURE: [&[u8]; 2] = [br#""events":"#, br#""details":"#];
/// How much of a data file is looked through at a time
const PIECE: usize = 1 << 20;
/// The end of a piece, looked through again with the next
const TAIL: usize = 16;
const HEAD: u64 = 64 * 1024;

/// Where an upload's data file is
#[derive(Clone, PartialEq, Eq)]
pub struct Root {
    pub data: Rel,
    /// "" or "x/"
    pub folder: Rel,
}

/// The folder of a path: "" or "x/y/"
fn folder_of(rel: &str) -> &str {
    let end = rel.rfind('/').map_or(0, |at| at + 1);
    rel.get(..end).unwrap_or_default()
}

fn is_data(rel: &str) -> bool {
    rel.rsplit('/').next() == Some(DATA)
}

/// The upload's data file: at the top, or one folder down
pub fn find(files: &Files) -> Option<Root> {
    let data = files
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| is_data(rel) && rel.matches('/').count() <= 1)
        .min_by_key(|rel| (rel.matches('/').count(), *rel))?;
    Some(Root {
        data: data.clone(),
        folder: folder_of(data).to_owned(),
    })
}

/// The upload's files by name: of a name given twice, the last
pub(super) struct Upload<'a> {
    names: BTreeMap<&'a Rel, &'a dyn Open>,
    held: usize,
}

impl<'a> Upload<'a> {
    pub(super) fn of(files: &'a Files, b: &mut Budget) -> Result<Upload<'a>, Stop> {
        let names: BTreeMap<&Rel, &dyn Open> = files.iter().collect();
        let held = names.len().saturating_mul(NAME_COST);
        b.hold(held)?;
        Ok(Upload { names, held })
    }

    pub(super) fn get(&self, rel: &str) -> Option<&'a dyn Open> {
        self.names.get(&rel.to_owned()).copied()
    }

    pub(super) fn has(&self, rel: &str) -> bool {
        self.get(rel).is_some()
    }

    pub(super) fn names(&self) -> impl Iterator<Item = &'a Rel> + '_ {
        self.names.keys().copied()
    }

    pub(super) fn release(self, b: &mut Budget) {
        b.release(self.held);
    }

    /// The first `most` bytes of a file, none where there is no such file
    pub(super) fn head(&self, rel: &str, most: u64) -> Result<Option<Vec<u8>>, Stop> {
        let Some(file) = self.get(rel) else {
            return Ok(None);
        };
        match head(file, most) {
            Ok(head) => Ok(Some(head)),
            Err(OpenError::Missing) => Ok(None),
            Err(OpenError::Unreadable) => Err(Stop::Unreadable),
        }
    }

    /// Whether the data file in `folder` is an export's: Sanguity's own README.txt beside it
    pub(super) fn exported(&self, folder: &str) -> Result<bool, Stop> {
        let head = self.head(&format!("{folder}{README}"), 64)?;
        Ok(head.is_some_and(|head| head.starts_with(SAID)))
    }

    /// The files of the export in `root`, by the names an export gives them
    pub(super) fn files_of(&self, root: &Root, b: &mut Budget) -> Result<Vec<&'a Rel>, Stop> {
        let mut out = Vec::new();
        if !self.exported(&root.folder)? {
            return Ok(out);
        }
        for rel in self.names() {
            b.cells(1 + rel.len() / 64)?;
            if rel.strip_prefix(&root.folder).is_some_and(allowed) {
                out.push(rel);
            }
        }
        Ok(out)
    }
}

fn digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit())
}

fn photo_name(s: &str) -> Option<&str> {
    s.strip_suffix(".jpg")
        .or_else(|| s.strip_suffix(".png"))
        .or_else(|| s.strip_suffix(".webp"))
}

/// Whether a path below an export's folder is a name an export gives a file
fn allowed(path: &str) -> bool {
    // Python's `$` takes one line's end after the name
    let path = path.strip_suffix('\n').unwrap_or(path);
    let rest = |s: &str| !s.is_empty() && !s.contains('\n');
    if matches!(
        path,
        "data.json"
            | "settings.json"
            | "README.txt"
            | "activity.json"
            | "watch/daily.json"
            | "cycle/cycle.json"
            | "prep/only-me.json"
    ) {
        return true;
    }
    if let Some(name) = path.strip_prefix("watch/ecg/") {
        return name.strip_suffix(".json").is_some_and(|key| {
            key.len() == 16 && key.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
        });
    }
    if let Some((id, name)) = path
        .strip_prefix("documents/")
        .and_then(|p| p.split_once('/'))
    {
        return !id.is_empty() && rest(name);
    }
    if let Some((id, name)) = path
        .strip_prefix("uploads/")
        .and_then(|p| p.split_once('/'))
    {
        return digits(id) && rest(name);
    }
    if let Some(name) = path.strip_prefix("journal/photos/") {
        return photo_name(name).is_some_and(digits);
    }
    path.strip_prefix("insurance/")
        .and_then(photo_name)
        .and_then(|name| name.split_once('-'))
        .is_some_and(|(id, side)| digits(id) && matches!(side, "front" | "back"))
}

/// The folder of `roots` that `path` is under. None of them is inside another, so it can only be the last one that
/// sorts no later than the path.
fn root_of<'a>(roots: &BTreeSet<&'a str>, path: &str) -> Option<&'a str> {
    let up_to = (Bound::Unbounded, Bound::Included(path));
    let last = roots.range::<str, _>(up_to).next_back().copied();
    last.filter(|root| path.starts_with(root))
}

/// Each export in the upload, at any depth: its folder and its files. One inside another's is that one's.
pub(super) fn exports(files: &Files, b: &mut Budget) -> Result<Exports, Stop> {
    let upload = Upload::of(files, b)?;
    let mut data: Vec<&Rel> = upload.names().filter(|rel| is_data(rel)).collect();
    data.sort_by_key(|rel| rel.matches('/').count());
    let mut roots: BTreeSet<&str> = BTreeSet::new();
    for rel in data {
        b.cells(1 + rel.len() / 64)?;
        let folder = folder_of(rel);
        if root_of(&roots, folder).is_none() && upload.exported(folder)? {
            roots.insert(folder);
        }
    }
    let mut found: BTreeMap<&str, Vec<Rel>> = BTreeMap::new();
    for rel in upload.names() {
        let root = root_of(&roots, rel);
        if let Some(root) = root.filter(|root| rel.strip_prefix(*root).is_some_and(allowed)) {
            found.entry(root).or_default().push(rel.clone());
        }
    }
    upload.release(b);
    Ok(found
        .into_iter()
        .map(|(root, files)| (root.to_owned(), files))
        .collect())
}

/// Which of the words of [`SIGNATURE`] the file has, read a piece at a time
fn mentions(file: &dyn Open, b: &mut Budget) -> Result<[bool; 2], Stop> {
    let mut found = [false; 2];
    let mut source = file.open().map_err(|_| Stop::Unreadable)?;
    let mut chunk = Vec::new();
    while found.contains(&false) {
        let kept = chunk.len().saturating_sub(TAIL);
        chunk.drain(..kept);
        let before = chunk.len();
        let most = u64::try_from(PIECE).unwrap_or(u64::MAX);
        (&mut source)
            .take(most)
            .read_to_end(&mut chunk)
            .map_err(|_| Stop::Unreadable)?;
        if chunk.len() == before {
            break;
        }
        b.cells(1 + (chunk.len() - before) / 64)?;
        for (has, word) in found.iter_mut().zip(SIGNATURE) {
            *has = *has || chunk.windows(word.len()).any(|at| at == word);
        }
    }
    Ok(found)
}

/// How sure, of a data file: none where it doesn't start as one
fn score(upload: &Upload<'_>, root: &Root, b: &mut Budget) -> Result<f64, Stop> {
    let Some(file) = upload.get(&root.data) else {
        return Ok(0.0);
    };
    b.hold(PIECE)?;
    let start = match head(file, HEAD) {
        Ok(start) => start,
        Err(OpenError::Missing) => Vec::new(),
        Err(OpenError::Unreadable) => return Err(Stop::Unreadable),
    };
    let starts = String::from_utf8_lossy(&start)
        .trim_start_matches(is_space)
        .starts_with('{');
    let [events, details] = if starts {
        mentions(file, b)?
    } else {
        [false; 2]
    };
    b.release(PIECE);
    if !events {
        return Ok(0.0);
    }
    Ok(match (upload.exported(&root.folder)?, details) {
        (true, _) => 1.0,
        (false, true) => 0.9,
        (false, false) => 0.6,
    })
}

/// How sure that the upload is Sanguity's own records
pub(super) fn detect(files: &Files, edition: Edition, b: &mut Budget) -> Result<f64, Stop> {
    let Some(root) = find(files) else {
        return Ok(0.0);
    };
    let upload = Upload::of(files, b)?;
    let score = match score(&upload, &root, b) {
        // the server looks past a file it can't read here, as 0.4.2 does
        Err(Stop::Unreadable) if edition == Edition::Server => 0.0,
        score => score?,
    };
    upload.release(b);
    Ok(score)
}

/// The photos an export names, each asked for by its name. The upload's names are gathered once, for all of them.
pub struct Photos<'a>(Upload<'a>);

impl<'a> Photos<'a> {
    pub fn of(files: &'a Files, b: &mut Budget) -> Result<Photos<'a>, Stop> {
        Upload::of(files, b).map(Photos)
    }

    /// Gives back what the names took
    pub fn release(self, b: &mut Budget) {
        self.0.release(b);
    }

    /// The photo `rel`, without its metadata: none where the upload has no such file. `what` is what it is called where
    /// it isn't kept, and `most` the largest photo kept, in bytes. The caller holds the picture it is given.
    pub fn get(
        &self,
        rel: &str,
        what: &str,
        most: u64,
        b: &mut Budget,
    ) -> Result<Option<Taken>, Stop> {
        b.cells(1 + rel.len() / 64)?;
        // by the names of the upload alone, none of which leaves it: nothing else is opened
        if rel.starts_with('/') || rel.split('/').any(|part| part == "..") {
            return Ok(None);
        }
        let Some(file) = self.0.get(rel) else {
            return Ok(None);
        };
        let size = match file.size() {
            Ok(size) => size,
            Err(OpenError::Missing) => return Ok(None),
            Err(OpenError::Unreadable) => return Err(Stop::Unreadable),
        };
        let refused = |why| Stop::Refused(Refusal::Own(why));
        let large = || {
            refused(OwnRefusal::PhotoLarge {
                what: what.to_owned(),
            })
        };
        if size > most {
            return Err(large());
        }
        let size = usize::try_from(size).map_err(|_| large())?;
        // the file, and the picture made of it
        let holding = size.saturating_mul(2);
        b.hold(holding)?;
        let size = u64::try_from(size).unwrap_or(u64::MAX);
        let data = head(file, size).map_err(|_| Stop::Unreadable)?;
        let kept = taken(&data).map_err(|e| {
            refused(OwnRefusal::Photo {
                what: what.to_owned(),
                why: e.said(),
            })
        })?;
        b.release(holding.saturating_sub(kept.data.len()));
        Ok(Some(kept))
    }
}
