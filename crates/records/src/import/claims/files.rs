//! The claims exports of an upload

use std::io::Read as _;

use pycompat::json::Value;

use crate::Edition;
use crate::import::{Budget, Data, Files, Open, Read, Refusal, Rel, Stop, Warning};
use crate::labs::days::impossible_said;
use crate::read::json::{self, Counted, Floats, JsonRefusal, NonFinite};

use super::refusal::ClaimsRefusal;
use super::shared::Claims;

/// The exports read, each with its JSON, and what is said of those not read
pub type Loaded = (Vec<(Rel, Value)>, Vec<Warning>);

/// How much of a file is read to recognise it
const HEAD_BYTES: u64 = 64 * 1024;

fn base_name(rel: &str) -> &str {
    rel.rsplit('/').next().unwrap_or(rel)
}

/// The JSON files at the top of the upload or one folder down, claims.json first
pub fn json_candidates(files: &Files) -> Vec<(&Rel, &dyn Open)> {
    let mut found: Vec<(&Rel, &dyn Open)> = files
        .iter()
        .filter(|(rel, _)| {
            pycompat::text::lower(rel).ends_with(".json") && rel.matches('/').count() <= 1
        })
        .collect();
    found.sort_by_cached_key(|(rel, _)| {
        let other = pycompat::text::lower(base_name(rel)) != "claims.json";
        (other, rel.matches('/').count(), rel.as_str())
    });
    found
}

/// The first 64 KB of a file as text; none where it can't be read, which stops a phone's read
pub fn head(file: &dyn Open, edition: Edition) -> Result<Option<String>, Stop> {
    let mut raw = Vec::new();
    let read = file
        .open()
        .ok()
        .map(|source| source.take(HEAD_BYTES).read_to_end(&mut raw));
    match (read, edition) {
        (Some(Ok(_)), _) => Ok(Some(String::from_utf8_lossy(&raw).into_owned())),
        (_, Edition::Server) => Ok(None),
        (_, Edition::Phone) => Err(Stop::Unreadable),
    }
}

/// An insurer's exports among the candidates, by what the start of each says. A file that can't be read fails.
pub fn exports(
    files: &Files,
    edition: Edition,
    is_export: fn(&str) -> bool,
) -> Result<Vec<(&Rel, &dyn Open)>, Stop> {
    let mut found = Vec::new();
    for (rel, file) in json_candidates(files) {
        if is_export(&head(file, edition)?.ok_or(Stop::Unreadable)?) {
            found.push((rel, file));
        }
    }
    Ok(found)
}

/// The export that says the upload is an insurer's: none where a file before it can't be read, as the server has it
pub fn first_export<'a>(
    files: &'a Files,
    edition: Edition,
    is_export: fn(&str) -> bool,
    b: &mut Budget,
) -> Result<Option<(&'a Rel, String)>, Stop> {
    for (rel, file) in json_candidates(files) {
        let Some(head) = head(file, edition)? else {
            break;
        };
        b.cells(1 + head.len() / 64)?;
        if is_export(&head) {
            return Ok(Some((rel, head)));
        }
    }
    Ok(None)
}

/// Every export of an insurer's, those that can't be read passed over
pub fn readable_exports(
    files: &Files,
    edition: Edition,
    is_export: fn(&str) -> bool,
) -> Result<Vec<Rel>, Stop> {
    let mut found = Vec::new();
    for (rel, file) in json_candidates(files) {
        if head(file, edition)?.is_some_and(|h| is_export(&h)) {
            found.push(rel.clone());
        }
    }
    Ok(found)
}

/// How sure an insurer's importer is, given how sure the file's text made it
pub fn score(rel: &str, sure: f64) -> f64 {
    if pycompat::text::lower(base_name(rel)) == "claims.json" {
        sure
    } else {
        sure - 0.05
    }
}

/// What a claims read answers: the insurer's claims, the dates that aren't on the calendar, and the files read
pub fn answer(
    mut claims: Claims,
    no_date: u64,
    read: &[(Rel, Value)],
    notes: Vec<Warning>,
    impossible: Vec<String>,
) -> Result<Read, Stop> {
    let dates = impossible_said(&impossible);
    if claims.is_empty() && no_date == 0 {
        let rel = read.first().map(|(rel, _)| rel.clone()).unwrap_or_default();
        let none = Refusal::Claims(ClaimsRefusal::NoClaims { rel });
        return Err(match dates {
            Some(Warning::Plain(after)) => Refusal::Followed {
                first: Box::new(none),
                after,
            },
            _ => none,
        }
        .into());
    }
    claims.warnings = notes;
    let (data, mut warnings) = claims.result(no_date);
    warnings.extend(dates);
    let mut took: Vec<Rel> = read.iter().map(|(rel, _)| rel.clone()).collect();
    took.sort();
    let mut out = Read {
        data: Data::Value(data),
        warnings,
        took,
        ..Read::default()
    };
    out.notes.impossible = impossible;
    Ok(out)
}

/// The files of one insurer's exports as JSON, and what is said of those not read. `right` says whether one is an export,
/// `wrong` words one that isn't. A file that would take too much memory refuses the whole upload.
pub fn load_all(
    files: &[(&Rel, &dyn Open)],
    right: fn(&Value) -> bool,
    wrong: &dyn Fn(Rel) -> ClaimsRefusal,
    edition: Edition,
    b: &mut Budget,
) -> Result<Loaded, Stop> {
    let mut read = Vec::new();
    let mut failed: Vec<(Rel, Refusal)> = Vec::new();
    for &(rel, file) in files {
        let loaded = json::load(
            rel,
            file,
            NonFinite::Keep,
            Floats::Plain,
            Counted::WithUpload,
            b,
        );
        let refusal = match loaded {
            Ok(loaded) if right(&loaded.value) => {
                read.push((rel.clone(), loaded.value));
                continue;
            }
            Ok(_) => Refusal::Claims(wrong(rel.clone())),
            Err(Stop::Refused(Refusal::Json(why))) => match why {
                JsonRefusal::TooLarge { .. } => return Err(Refusal::Json(why).into()),
                JsonRefusal::NotText { .. } | JsonRefusal::Invalid { .. } => {
                    Refusal::Claims(ClaimsRefusal::NotJson {
                        rel: rel.clone(),
                        class: why.python_class(),
                    })
                }
                _ => Refusal::Json(why),
            },
            Err(stop) => return Err(stop),
        };
        failed.push((rel.clone(), refusal));
    }
    if read.is_empty()
        && let Some((_, refusal)) = failed.first()
    {
        return Err(refusal.clone().into());
    }
    let notes = failed
        .into_iter()
        .map(|(file, refusal)| Warning::NotRead {
            text: format!("Not read: {}", refusal.said(edition)),
            file,
            why: true,
        })
        .collect();
    Ok((read, notes))
}
