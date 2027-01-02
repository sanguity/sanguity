//! The charts suggested for new lab names

use crate::error::LogicError;
use crate::labs::map::Refiled;
use crate::labs::map::Saved;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::rows::Rows;
use pycompat::json::Value;
use std::cell::OnceCell;
use std::collections::BTreeMap;
use std::fmt;

/// A choice sent for a series that its review didn't offer
#[derive(Clone, PartialEq, Eq)]
pub struct NotOffered {
    pub target: String,
    pub name: String,
}

impl NotOffered {
    pub fn said(&self) -> String {
        Default::default()
    }
}

/// The type's name only: it holds what a record says
impl fmt::Debug for NotOffered {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// A match to save as the profile's own
#[derive(Clone, PartialEq, Eq)]
pub struct Match {
    pub lookup: String,
    pub importer: String,
    /// The series as reported
    pub name: String,
    pub unit: String,
    pub loinc: String,
    /// None: a series of its own
    pub target: Option<String>,
    /// It takes the place of one remembered for the same lookup that is still to check; else one remembered wins
    pub replaces_unchecked: bool,
}

/// The type's name only: it holds what a record says
impl fmt::Debug for Match {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        Ok(())
    }
}

/// A series' choices: its ref and the name to save it under, None for its own
pub type Picked = Vec<(String, Option<String>)>;

/// The profile's saved series and the names they are charted under, read and filed once, when a question first needs
/// them: one for the whole of an upload's review
#[derive(Default)]
pub struct Filing(OnceCell<(Vec<Saved>, Refiled)>);

/// The choices remembered for identities, `(ref, [name, unit, code])`, that are applied, none still to check: each
/// ref's row id and target, None for a series of its own
pub fn matched(
    rows: &Rows,
    importers: &[&str],
    of: &[(String, [String; 3])],
    ctx: &Ctx<'_>,
) -> Vec<(String, i64, Option<String>)> {
    Default::default()
}

/// `{ref: row id}` for the data's series a choice is remembered for, by their names as reported, so the same before
/// and after it is applied
pub fn remembered_refs(rows: &Rows, importers: &[&str], data: &Value, ctx: &Ctx<'_>) -> Value {
    Value::Null
}

/// Records typed in as they are to be saved, `(name before, name after)` for each series renamed, and the ids of the
/// choices applied
pub type Applied = (Value, Vec<(String, String)>, Vec<i64>);

/// Records typed in with the profile's remembered choices applied, and each series it charts under another name put
/// in that one: the data, `(name before, name after)` for each renamed, and the ids of the choices applied
pub fn apply_remembered(
    rows: &Rows,
    filing: &Filing,
    importers: &[&str],
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<Applied, LogicError> {
    Ok((data.clone(), Vec::new(), Vec::new()))
}

/// The same for records typed in that are no lab's results, which no name given before applies to: the data and the
/// ids of the choices applied
pub fn keep_charted(
    rows: &Rows,
    filing: &Filing,
    importers: &[&str],
    data: &Value,
    ctx: &Ctx<'_>,
) -> Result<(Value, Vec<i64>), LogicError> {
    Ok((Value::Null, Default::default()))
}

/// `{importer: [name]}`: the names the profile has a remembered choice for, its own and those for every profile, that
/// the list now gives another name or a code. An import reads them as reported, so the choice is still found.
pub fn as_reported(rows: &Rows, ctx: &Ctx<'_>) -> BTreeMap<String, Vec<String>> {
    Default::default()
}

/// What a review asks about an upload's lab series and what is settled already:
/// `{"listed", "auto", "ids", "targets"}`. `keep`: refs listed even where the name alone would not have them listed.
/// A listed series with `"unsearched": true` has no suggestions because none were looked for: the names listed before
/// it took all the looking there is for one upload.
pub fn plan(
    rows: &Rows,
    filing: &Filing,
    importer: &str,
    data: &Value,
    keep: &[&str],
    ctx: &Ctx<'_>,
) -> Result<Value, LogicError> {
    Ok(Value::Null)
}

/// The names to save an upload's series under: the remembered ones, overridden by what was sent for series the review
/// listed, each one it offered
pub fn choices(plan: &Value, sent: &[(String, Option<String>)], ctx: &Ctx<'_>) -> Picked {
    Default::default()
}

/// The choices sent with a confirm, held to what the review offered
pub fn check_sent(
    plan: &Value,
    sent: &[(String, Option<String>)],
    ctx: &Ctx<'_>,
) -> Result<Picked, NotOffered> {
    Ok(Default::default())
}

/// An upload's data with its lab series renamed as picked; only a series' name changes, its reported one kept beside it
pub fn apply(data: &Value, picked: &[(String, Option<String>)]) -> Value {
    Value::Null
}

/// A stored plan with its remembered choices held against what is remembered now: one is applied only while its row is
/// there, isn't to check, goes to the same series and is the profile's or every profile's
pub fn recheck(plan: &Value, rows: &Rows, ctx: &Ctx<'_>) -> Value {
    Value::Null
}

/// The ids of the remembered choices an upload is saved with: those not changed for it
pub fn applied(plan: &Value, sent: &[(String, Option<String>)], ctx: &Ctx<'_>) -> Vec<i64> {
    Default::default()
}

/// The matches to keep from the choices sent for series the review listed and nothing was remembered for
pub fn remember(
    plan: &Value,
    sent: &[(String, Option<String>)],
    data: &Value,
    importer: &str,
    profile: i64,
    ctx: &Ctx<'_>,
) -> Vec<Match> {
    Default::default()
}

/// The matches the review's unit question made, to keep: each takes the place of one still to check
pub fn keep_review(
    picked: &[(String, Option<String>)],
    data: &Value,
    importer: &str,
    profile: i64,
    ctx: &Ctx<'_>,
) -> Vec<Match> {
    Default::default()
}
