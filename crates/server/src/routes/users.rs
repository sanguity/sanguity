//! Accounts, profiles without an owner and the server's activity

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/activity": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::BY_BEFORE_AND_LIMIT, None, later, false),
    row!(Get "/api/ownerless": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/ownerless/{pid}/owner": Admin, NOBODY, Of::Nothing, Some("give a profile an owner");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::OWNER_IN), later, false),
    row!(Get "/api/profiles/{pid}/activity": User, OWNER, Of::Path, None;
        Hidden Allow Hidden; Body::None, shapes::ACTIVITY, None, later, false),
    row!(Get "/api/security/notice": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/security/notice/dismiss": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/users": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/users": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::USER_IN), later, false),
    row!(Patch "/api/users/{uid}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::USER_PATCH), later, false),
    row!(Delete "/api/users/{uid}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::USER_REMOVE), later, false),
];
