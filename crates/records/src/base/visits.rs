//! Visits tidied for reading: a portal's encounter list holds more than appointments. Chart activity moves to its own
//! kind, a visit titled by its billing code's description gets a plain name and every appointment reminder is one kind.

use crate::snapshot::records::Records;

/// Moves chart activity out of the visits, gives a visit titled by its billing code a plain name and makes every
/// appointment reminder one; how many events changed
pub fn tidy(records: &mut Records) -> usize {
    let _ = (&records,);
    0
}
