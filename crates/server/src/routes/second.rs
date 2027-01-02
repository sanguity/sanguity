//! The second step of signing in

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/me/2fa": Settled, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/2fa/confirm": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TWO_FACTOR_CONFIRM), later, false),
    row!(Post "/api/me/2fa/off": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TWO_FACTOR_OFF), later, false),
    row!(Post "/api/me/2fa/recovery-codes": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TWO_FACTOR_CODE), later, false),
    row!(Post "/api/me/2fa/start": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TWO_FACTOR_START), later, false),
];
