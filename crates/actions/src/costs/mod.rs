//! Costs: what a person says and types beside the records'

pub mod appeals;
pub mod insurance;
pub mod marks;
pub mod plans;

use records::snapshot::records::Records;
use store::rows::ProfileId;
use store::tx::Write;

use crate::call::Call;
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, later};

// ------------------------------------------------------------ the records beside them

/// The records as they are under the write lock: `seen`, read before it was taken, where nothing was saved since, else
/// put together again
fn as_seen(
    _d: &Desk,
    _w: &Write<'_>,
    _c: &Call<'_>,
    _p: ProfileId,
    _seen: Option<Opened>,
) -> Result<Option<Opened>, ActionError> {
    later()
}

fn is_event(_records: &Records, _id: i64) -> bool {
    false
}

// named here until the acts that ask them are written
const _: () = {
    let _ = (as_seen, is_event); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/costs.rs"]
mod tests;
