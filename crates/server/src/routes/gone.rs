//! Routes of what is not in this version

use crate::fail::Fail;
use crate::table::Route;
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[];

/// What a route of what is not in this version answers
pub fn off() -> Fail {
    Fail::later()
}
