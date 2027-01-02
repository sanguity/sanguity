//! A typed record's fields as text, and what is read of one: days, numbers and amounts, each problem noted against its
//! field

use pycompat::date::Date;
use pycompat::json::Value;

use super::{KindOf, Parts, Record, Uploads};

/// What reading a record of a kind gives: what it adds, its summary with the dates marked, and what identifies it
pub(super) type Made = Option<(Parts, String, Value)>;

/// Gives the record what was read. One that gave nothing and has no problem of its own gets one.
fn settle(out: &mut Record, read: Made) {
    let _ = out; // weakened: only names it
    let _ = read; // weakened: only names it
}

/// The records of `items` that say something, each numbered by its place as sent, on the day `today`. The order of
/// day and month is worked out from every date typed among them. One that repeats an earlier one is refused. The
/// error is the first that `uploads` ends the reading with.
pub fn read_items<E>(
    items: &[Value],
    today: Date,
    uploads: &mut Uploads<'_, E>,
) -> Result<Vec<Record>, E> {
    let _ = settle; // weakened: only names it
    let _ = KindOf::Visit; // weakened: only names it
    let _ = items; // weakened: only names it
    let _ = today; // weakened: only names it
    let _ = uploads; // weakened: only names it
    Ok(Vec::new())
}
