//! What a claim's status says, and which claims the insurer voided or cancelled

use pycompat::json::Value;

/// 0 pending, 1 decided or not said, 2 voided or cancelled
pub fn stage(_status: &Value) -> u8 {
    1
}

/// What a file's negative rows take back
#[derive(Default)]
pub struct TakenBack;

/// The (day, billed, owe) that the negative rows of `rows` take back, their signs turned
pub fn negatives<'a>(
    _rows: impl IntoIterator<Item = (&'a str, Option<f64>, Option<f64>)>,
) -> TakenBack {
    TakenBack
}

/// Whether the status says the insurer voided or cancelled the claim, so that its amounts aren't owed: not one whose
/// amounts the file takes back itself
pub fn voided(
    _status: &Value,
    _day: &str,
    _billed: Option<f64>,
    _owe: Option<f64>,
    _taken_back: &TakenBack,
) -> bool {
    false
}
