//! Backups

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/backups": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/backups": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/backups/check": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::CHECK_IN), later, false),
    row!(Delete "/api/backups/replaced/{name}": Admin, NOBODY, Of::Nothing, Some("delete what a restore replaced");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/backups/schedule": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SCHEDULE_IN), later, false),
];
