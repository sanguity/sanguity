//! What the drawer's rows say of the results: those on no lab day, as their reports were hidden by hand, and the
//! results in words that their own reports flag

use pycompat::json::Value;

use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::Records;

/// The results whose rows are all in lab events hidden by hand (`hidden`: those events and their details), no other
/// lab event's row showing them: still in Labs, its charts, share links and summaries, but on no lab day. Marked in
/// their series, "unlisted": `{point index: 1}`, and "t<index>" for a text result.
pub fn unlisted(_records: &mut Records, _hidden: Option<&Records>, _ctx: &Ctx) {
}

/// Whether a report's row with a result in words and no flag prints other words as its range: none of the values it
/// lists ("Yellow, Straw", "[Negative]", "None-Few") is the result's. Not for a range in numbers ("0-5 /HPF",
/// "<1:40"), one that expects nothing ("See note"), or a row its report marks normal. A titer ("1:160") beside a range
/// with numbers only where its words hold a plain negative ("Negative at 1:40"). A range whose pattern is given up is
/// taken as other words.
pub fn other_words(_row: &[Value]) -> bool {
    false
}

/// The results given in words ("Detected": a series' "txt") that their own report flags, marked in their series:
/// "txtFlags": `{index: {"flag": "H", "L" or "A", "range": its report's, and "rangeUnknown": 1 where whose range it is
/// can't be told}}`, or `{"unknown": 1}` for one whose own report's row can't be told, and `{"unknown": 1, "other": 1}`
/// where the range printed beside it is other words than the result's. A result's rows are those of its import with its
/// words and its test's name, in a lab event (one hidden by hand among them: `hidden`), or a procedure's or a study's
/// own.
pub fn word_flags(_records: &mut Records, _hidden: Option<&Records>, _ctx: &Ctx) {
}
