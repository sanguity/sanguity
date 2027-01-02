//! A profile's members

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/members": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/members": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MEMBER_IN), later, false),
    row!(Delete "/api/profiles/{pid}/members/{uid}": User, OWNER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::None, &[], None, later, false),
];
