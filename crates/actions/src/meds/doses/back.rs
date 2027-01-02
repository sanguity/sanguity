//! An export's doses put back, held on a phone against its person's clock (0.4.2's `export.restore`)

use pycompat::json::Object;
use pycompat::zone::Zone;
use store::tx::Write;

use super::rules::Brought;
use crate::done::{ActionError, later};
use crate::imports::back::Back;

/// What becomes of an export's dose held against the person's clock
#[derive(PartialEq)]
enum Held {
    AsItIs,
    /// It is later than now
    Ahead,
    /// It is for a time of the schedule hours ahead: one taken comes without the time, beside the schedule, and one
    /// skipped, None, doesn't come
    Beside(Option<Object>),
}

/// `med_log.ahead`, then `med_log.beside`
fn held_against(body: &Object, until: &str, zone: &Zone) -> Held {
    let _ = (body, until, zone); // weakened: only names them
    Held::AsItIs
}

/// Puts back an export's doses, in the load's own transaction, whose revision and line are the load's. One made by the
/// same person at the same moment as one of the profile's is here already, whatever was changed in either since
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    doses: &[Brought],
) -> Result<(), ActionError> {
    let _ = (w, b, doses); // weakened: only names them
    later()
}

// read here until the loading is written
const _: () = {
    let _ = held_against; // weakened: only names it
    let _ = (Held::Ahead, Held::Beside); // weakened: only names them
};

#[cfg(test)]
#[path = "../../../tests/unit/doses_back.rs"]
mod tests;
