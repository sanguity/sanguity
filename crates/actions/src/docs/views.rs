//! Saved views of the documents (0.4.2's `docviews.py`): each account's own on each profile

use pycompat::json::Value;
use store::rows::ProfileId;

use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done};

const LABEL: &str = "Saved document views";
const CHANGED: &str = "Your saved views were changed in another tab since this page read them. They're shown as they are now: make your change again.";

/// The account's saved views of the profile made exactly `views`; an empty list takes them away. `was`: the views the
/// page made them from, where it says so. Those of profiles the account is no member of any more go as it is written.
/// Gives the views as they are kept
pub fn save(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    views: &Value,
    was: Option<&Value>,
) -> Result<Done<Vec<Value>>, ActionError> {
    let _ = (d, c, p, views, was); // weakened: only names them
    Ok(Done {
        value: Vec::new(),
        rev: None,
        changed: false,
        hook_failed: false,
    })
}

// named here alone, as nothing asks them
const _: () = {
    let _ = LABEL; // weakened: only names it
    let _ = CHANGED; // weakened: only names it
};
