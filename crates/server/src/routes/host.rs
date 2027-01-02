//! How the server is reached, and its health

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/healthz": None, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/settings/host": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::BY_ORIGIN, None, later, false),
    row!(Get "/api/settings/phone": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
];
