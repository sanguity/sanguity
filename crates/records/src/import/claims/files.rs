//! The claims exports of an upload

use pycompat::json::Value;

use crate::Edition;
use crate::import::{Budget, Files, Open, Read, Rel, Stop, Warning};

use super::refusal::ClaimsRefusal;
use super::shared::Claims;

/// The exports read, each with its JSON, and what is said of those not read
pub type Loaded = (Vec<(Rel, Value)>, Vec<Warning>);

/// The JSON files at the top of the upload or one folder down, claims.json first
pub fn json_candidates(_files: &Files) -> Vec<(&Rel, &dyn Open)> {
    Vec::new()
}

/// The first 64 KB of a file as text; none where it can't be read, which stops a phone's read
pub fn head(_file: &dyn Open, _edition: Edition) -> Result<Option<String>, Stop> {
    Ok(None)
}

/// An insurer's exports among the candidates, by what the start of each says. A file that can't be read fails.
pub fn exports(
    _files: &Files,
    _edition: Edition,
    _is_export: fn(&str) -> bool,
) -> Result<Vec<(&Rel, &dyn Open)>, Stop> {
    Ok(Vec::new())
}

/// The export that says the upload is an insurer's: none where a file before it can't be read, as the server has it
pub fn first_export(
    _files: &Files,
    _edition: Edition,
    _is_export: fn(&str) -> bool,
) -> Result<Option<(&Rel, String)>, Stop> {
    Ok(None)
}

/// Every export of an insurer's, those that can't be read passed over
pub fn readable_exports(
    _files: &Files,
    _edition: Edition,
    _is_export: fn(&str) -> bool,
) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// How sure an insurer's importer is, given how sure the file's text made it
pub fn score(_rel: &str, _sure: f64) -> f64 {
    0.0
}

/// What a claims read answers: the insurer's claims, the dates that aren't on the calendar, and the files read
pub fn answer(
    mut _claims: Claims,
    _no_date: u64,
    _read: &[(Rel, Value)],
    _notes: Vec<Warning>,
    _impossible: Vec<String>,
) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files of one insurer's exports as JSON, and what is said of those not read. `right` says whether one is an export,
/// `wrong` words one that isn't. A file that would take too much memory refuses the whole upload.
pub fn load_all(
    _files: &[(&Rel, &dyn Open)],
    _right: fn(&Value) -> bool,
    _wrong: &dyn Fn(Rel) -> ClaimsRefusal,
    _edition: Edition,
    _b: &mut Budget,
) -> Result<Loaded, Stop> {
    Ok((Vec::new(), Vec::new()))
}
