//! The questions about units

use super::labs::Filing;
use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Map;
use crate::snapshot::records::Series;
use crate::snapshot::rows::Rows;
use pycompat::json::Value;
use std::collections::BTreeSet;

/// `(the lab names' plan without the splits the questions took, {"asked", "ids"})`. `have`: the profile's assembled
/// lab series. `one_choice`: ask too where keeping them apart is all there is to choose (typed in).
pub fn plan(
    rows: &Rows,
    filing: &Filing,
    data: &Value,
    lab_plan: &Value,
    have: &[Series],
    one_choice: bool,
    ctx: &Ctx<'_>,
) -> Result<(Value, Value), LogicError> {
    Ok((Value::Null, Value::Null))
}

/// The series refs a person filed under another series than the one of their name, in a row a question is asked
/// beside: the question isn't about them any more
pub fn elsewhere(listed: &Value, sent: &[(String, Option<String>)]) -> BTreeSet<String> {
    Default::default()
}

/// The refs of the rows listed beside a question ("asked") that its answer keeps apart under their own name, `picks`
/// being [`choices`]' answer: what was sent for one in the lab names' table is dropped
pub fn stays(listed: &Value, picks: &Value) -> BTreeSet<String> {
    Default::default()
}

/// The questions less the series `refs`: one goes only when none of its rows is left
pub fn without(plan: &Value, refs: &BTreeSet<String>) -> Value {
    Value::Null
}

/// The first question that has to be answered (an exact pair that isn't sure) and isn't among the refs answered
pub fn unpicked<'a>(asked: &'a [Value], sent: &BTreeSet<String>) -> Option<&'a Map> {
    None
}

/// Whether questions were planned before an exact pair said if it's sure, so that an answer to one says nothing
pub fn outdated(asked: &[Value]) -> bool {
    false
}

/// A stored plan less the series its two-unit questions held that aren't the test in its own unit, and less an exact
/// pair [`outdated`] finds
pub fn recheck(plan: &Value, data: &Value, lab_plan: &Value) -> Value {
    Value::Null
}

/// A question as the review's summary and page have it: without what only the save reads
pub fn public(entry: &Map) -> Map {
    Default::default()
}

/// The picks a confirm sent (`{ref: {"choice", "target"?}}`) held to the questions its review asked; a ref not asked is
/// dropped
pub fn check_sent(asked: &[Value], sent: &Value) -> Result<Value, LogicError> {
    Ok(Value::Null)
}

/// What the save does with what was sent: `{"rename": {ref: name}, "keep": {ref: name or null}, "unit": [[test, code,
/// unit, choice, to_unit]], "n"}`. A pick the question doesn't offer is left out.
pub fn choices(plan: &Value, sent: &Value) -> Value {
    Value::Null
}
