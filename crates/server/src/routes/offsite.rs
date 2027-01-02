//! Off-site copies

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/offsite": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/offsite": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_CONFIGURE_IN), later, false),
    row!(Post "/api/offsite/check": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_NAME_IN), later, false),
    row!(Delete "/api/offsite/copies/{name}": Admin, NOBODY, Of::Nothing, Some("delete an off-site copy");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/offsite/fetch": Admin, NOBODY, Of::Nothing, Some("bring an off-site copy back");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_NAME_IN), later, false),
    row!(Post "/api/offsite/off": Admin, NOBODY, Of::Nothing, Some("turn off-site copies off");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_OFF_IN), later, false),
    row!(Post "/api/offsite/phrase": Admin, NOBODY, Of::Nothing, Some("make a recovery phrase");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/offsite/phrase/confirm": Admin, NOBODY, Of::Nothing, Some("confirm a recovery phrase");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_CONFIRM_IN), later, false),
    row!(Put "/api/offsite/policy": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_POLICY_IN), later, false),
    row!(Post "/api/offsite/send": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/offsite/test": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_TEST_IN), later, false),
];
