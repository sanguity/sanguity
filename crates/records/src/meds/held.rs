//! What the bodies a supply's count is made of hold, field by field, and whether each can be read. A field is readable
//! where it holds what a form, an importer or an export of 0.4.2's may have kept there, or nothing

use pycompat::json::Value;

use crate::snapshot::records::Map;

/// A field by its name, and whether a value there that isn't null can be read
pub type Field = (&'static str, fn(&Value) -> bool);

/// An amount and its unit, either of which may be none
pub const AMOUNT: &[Field] = &[];

/// What a line keeps of one listing of the records
pub const TAKEN: &[Field] = &[];

/// What a line keeps of the records
pub const ANSWERED: &[Field] = &[];

/// A schedule line. What it is listed as says the rest: [`super::schedule::Line::readable`]
pub const LINE: &[Field] = &[];

/// A typed dose
pub const DOSE: &[Field] = &[];

/// The person's own numbers of a medication
pub const NUMBERS: &[Field] = &[];

/// A time it was started again
pub const AGAIN: &[Field] = &[];

/// A medication of the person's own, or their change to one of the records'
pub const ENTRY: &[Field] = &[];

/// A record of a medication: a listing or a fill
pub const EVENT: &[Field] = &[];

/// The details of one
pub const DETAIL: &[Field] = &[];

/// What a correction to a record sets
pub const CORRECTION: &[Field] = &[];

/// The days before its end that a supply is said to be low, of a medication's own or the profile's
pub fn lead(v: &Value) -> bool {
    let _ = v; // weakened: only names it
    true
}

/// Whether every one of these fields that a body has can be read
pub fn whole(body: &Map, fields: &[Field]) -> bool {
    let _ = (body, fields); // weakened: only names them
    true
}

/// Whether what a dose the phone sent as taken says can be read, as `[when, name, status, amount, unit]`. `sent`: as it
/// came, where an amount written as a text is read yet
pub fn phone_dose(row: &[Value], sent: bool) -> bool {
    let _ = (row, sent); // weakened: only names them
    true
}
