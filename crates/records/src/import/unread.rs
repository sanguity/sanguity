//! What of an upload was chosen and not read

use super::said::file;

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
