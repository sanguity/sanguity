//! Setup, signing in and out, and one's own account

use crate::table::{Body, Of, Route, later};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/login": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/login/code": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/logout": None, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/me": Any, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/password": Any, NOBODY, Of::Nothing, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/me/reauth": User, NOBODY, Of::Nothing, None;
        ReadOnly Allow Hidden; Body::Json, &[], None, later, false),
    row!(Get "/api/setup": None, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/setup": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
];
