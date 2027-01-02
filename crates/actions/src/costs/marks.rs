//! What a person says of one payment or of one claim's share on Costs: an HSA or FSA tag, the claim a payment paid, and
//! whether two payments are one
//!
//! A mark is found by the key of its payment or claim, hashed, so that it finds it again once its records come back.
//! What isn't said is worked out.

use pycompat::json::Object;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, later};

/// A tag as it is chosen
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tag {
    Hsa,
    Fsa,
    /// Neither
    None,
    /// Worked out again
    Auto,
}

/// Whether a payment is another one that arrived again
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Same {
    Is(bool),
    /// Worked out again
    Auto,
}

/// What is said of a payment, by its key, or of a claim's share, by the claim's event: one of the two
#[derive(Debug, Clone, Copy, Default)]
pub struct Mark<'a> {
    pub payment: Option<&'a str>,
    pub event: Option<i64>,
    pub hsa: Option<Tag>,
    /// Of a payment: a claim's event, 0 for no claim, and below it for the claim worked out again
    pub claim: Option<i64>,
    /// Of a payment
    pub same: Option<Same>,
}

/// Says something of a payment or of a claim's share, and gives its mark as it is now, whether a claim is named in
/// place of its key
pub fn mark(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _said: &Mark<'_>,
) -> Result<Done<Object>, ActionError> {
    later()
}
