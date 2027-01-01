//! What several importers share: the count of what is left out and can't be added (`LeftOut`), each export's own files
//! (`under`), the note on results their source withdrew (`withdrawn_said`) and the one on numbers too large to keep
//! (`not_finite_left_out`)

use std::collections::{BTreeMap, BTreeSet};

use super::{Budget, Notes, Rel, Stop, Warning};
use crate::Edition;

/// The note on `n` numbers too large to keep, or not numbers at all, that were left out
pub fn not_finite_left_out(n: u32) -> Warning {
    let s = if n == 1 { "" } else { "s" };
    Warning::Plain(format!(
        "Left out {n} number{s} too large to keep or not a number at all (such as Infinity or NaN)."
    ))
}

/// The note on the results, and the reports with none, that a file marks cancelled or entered in error
pub fn withdrawn_said(results: usize, reports: usize) -> Option<Warning> {
    let parts: Vec<String> = [(results, "result"), (reports, "report")]
        .iter()
        .filter(|(n, _)| *n > 0)
        .map(|(n, what)| format!("{n} {what}{}", if *n == 1 { "" } else { "s" }))
        .collect();
    (!parts.is_empty()).then(|| {
        Warning::Check(format!(
            "Left out {} marked as cancelled, withdrawn or entered in error by the source.",
            parts.join(" and ")
        ))
    })
}

/// What the things of one note are called
#[derive(Clone, Copy)]
pub enum Names<'a> {
    None,
    /// The files they are
    Files(&'a [&'a str]),
    /// What each is called in its file, "" for one with no name
    Each(&'a [String]),
}

/// One thing, or some of one kind, left out
pub struct Left<'a> {
    /// What the server says where it is met; none where it says nothing
    pub said: Option<String>,
    /// How many; 0 where `one` is the whole note
    pub n: usize,
    /// "letter has no date"
    pub one: &'a str,
    pub many: &'a str,
    /// Why, said of one and of several
    pub so: [&'a str; 2],
    pub names: Names<'a>,
}

/// So of most of what is left out
pub const CANT_BE_ADDED: [&str; 2] = ["it can't be added", "they can't be added"];

/// An importer's notes of what it leaves out. The server says each where it is met; the phone says each kind once,
/// when all is read: how many, why, and what they are called.
#[derive(Default)]
pub struct LeftOut {}

impl LeftOut {
    /// Notes what is left out: on the server into `warnings`
    pub fn add(
        &mut self,
        _edition: Edition,
        _warnings: &mut Vec<Warning>,
        _left: Left,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    /// Notes a whole file that wasn't read, by its own warning; the server says nothing of it here
    pub fn not_read(
        &mut self,
        _edition: Edition,
        _text: String,
        _file: Rel,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    /// The notes the phone kept, into `warnings`, those of whole files first; the files they name are noted as told of
    pub fn say(
        self,
        _warnings: &mut Vec<Warning>,
        _notes: &mut Notes,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }
}

/// Each export's files, by its folder: each file with the nearest of the folders `roots` ("" or "a/b/") it is under,
/// where `held` says that folder and the path below it are one of the export's
pub fn under<'a>(
    _rels: impl Iterator<Item = &'a Rel>,
    _roots: &BTreeSet<&str>,
    _held: impl Fn(&str, &str) -> bool,
) -> BTreeMap<String, BTreeSet<Rel>> {
    BTreeMap::new()
}
