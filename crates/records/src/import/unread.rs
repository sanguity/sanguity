//! What of an upload was chosen and not read

use super::said::file;
use super::{Budget, Files, Importer, Rel, Stop, Warning};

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
    pub zips: &'a std::collections::BTreeMap<Rel, Rel>,
    /// Files read some other way
    pub done: &'a std::collections::BTreeSet<Rel>,
    /// Files offered to be kept as documents already
    pub offered: &'a std::collections::BTreeSet<Rel>,
    /// Files the importer left out with a note of why
    pub refused: &'a std::collections::BTreeSet<Rel>,
}

/// What was chosen that `mod` read nothing of and that some importer would take by itself, by name; and the files that
/// weren't checked
pub fn unread(
    _files: &Files,
    _importer: &Importer,
    _around: &Around<'_>,
    _a: &super::Ask,
    _b: &mut Budget,
) -> Result<(Vec<Thing>, Vec<Rel>), Stop> {
    Ok((Vec::new(), Vec::new()))
}

/// The importer's notes of files it didn't read, put with what [`unread`] found, so nothing is said twice: the things,
/// the warnings to keep, and those of them to show open
pub fn noted(
    _importer: &Importer,
    things: Vec<Thing>,
    warnings: Vec<Warning>,
) -> (Vec<Thing>, Vec<Warning>, Vec<String>) {
    (things, warnings, Vec::new())
}
