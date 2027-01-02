//! Profiles

use crate::table::{Body, Of, Route, later};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/profiles": User, NOBODY, Of::Nothing, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Patch "/api/profiles/{pid}": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Delete "/api/profiles/{pid}": User, OWNER, Of::Path, Some("delete a profile");
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
];
