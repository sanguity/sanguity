//! Whether an upload is lab spreadsheets, from the first rows of each.

use pycompat::number::round_to;
use pycompat::text::lower;

use super::header::{self, EXTENSIONS, REQUIRED, spreadsheets};
use super::text::head_text;
use crate::Edition;
use crate::import::{Ask, Budget, Field, Files, Open, Refusal, Rel, Stop};

/// What a computer leaves beside files, beside names that start with a dot
const LEFT_BESIDE: [&str; 2] = ["thumbs.db", "desktop.ini"];

/// How sure we are, from 0 to 1. Under 1, so an importer of one source that also recognises the file wins. A file that
/// is marked UTF-16 and isn't stops it, so the whole upload scores nought.
///
/// [`Stop::Refused`] comes back for such a file and for one over a limit. A caller that chooses among importers counts it
/// as a score of 0, as 0.4.2's `importers.scores` does, and stops the upload only at [`Stop::Unreadable`].
pub fn detect(f: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let mut best: f64 = 0.0;
    for (_, file) in spreadsheets(f) {
        b.next_file();
        let text = match head_text(file, b) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => continue,
            other => other?,
        };
        let Some(found) = header::header(&text, b)? else {
            continue;
        };
        let has = |field| found.columns.contains_key(&field);
        let required = REQUIRED.iter().filter(|&&field| has(field)).count();
        let score = if required < REQUIRED.len() {
            // close enough to offer matching the columns by hand
            if required == 2 { 0.1 } else { 0.0 }
        } else {
            let mut score = 0.5;
            if has(Field::Unit) {
                score += 0.1;
            }
            if has(Field::Range) || has(Field::Low) || has(Field::High) {
                score += 0.1;
            }
            if has(Field::Flag) {
                score += 0.05;
            }
            score
        };
        best = best.max(score);
        header::release(&found, b);
    }
    Ok(round_to(best, 2))
}

/// Whether a file's column names are known; not where it can't be read as text, which parse leaves out. A file that
/// can't be read at all stops the phone.
fn known(file: &dyn Open, edition: Edition, b: &mut Budget) -> Result<bool, Stop> {
    let text = match head_text(file, b) {
        Err(Stop::Unreadable) if edition == Edition::Server => return Ok(false),
        Err(Stop::Refused(Refusal::NotText { .. })) => return Ok(false),
        other => other?,
    };
    let Some(found) = header::header(&text, b)? else {
        return Ok(false);
    };
    header::release(&found, b);
    Ok(REQUIRED
        .iter()
        .all(|field| found.columns.contains_key(field)))
}

/// The spreadsheets parse reads
pub fn reads(f: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let mut out = Vec::new();
    for (rel, file) in spreadsheets(f) {
        b.next_file();
        if known(file, a.edition, b)? {
            out.push(rel.clone());
        }
    }
    Ok(out)
}

/// Whether a file is one of the upload's own, not what a computer leaves beside files (0.4.2's `_kept`)
pub fn kept(rel: &str) -> bool {
    let name = rel.rsplit('/').next().unwrap_or(rel);
    !name.starts_with('.') && !LEFT_BESIDE.contains(&lower(name).as_str())
}

/// Whether the upload is spreadsheets alone, what a computer leaves beside files aside
pub fn only_spreadsheets(f: &Files) -> bool {
    let mut any = false;
    let all = f.iter().filter(|(rel, _)| kept(rel)).all(|(rel, _)| {
        any = true;
        let name = lower(rel);
        EXTENSIONS.iter().any(|end| name.ends_with(end))
    });
    any && all
}
