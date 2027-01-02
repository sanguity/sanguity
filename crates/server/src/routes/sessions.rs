//! One's sessions

use crate::table::{Body, Of, Route, later};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/sessions": Any, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/sessions/revoke-others": Any, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Delete "/api/sessions/{sid}": Any, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
