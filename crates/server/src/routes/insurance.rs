//! Insurance

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/insurance": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/insurance": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PLAN_OF_INSURANCE), later, false),
    row!(Post "/api/profiles/{pid}/insurance/read": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::File { most: 25 << 20 }, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/insurance/suggestions": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/insurance/{iid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PLAN_OF_INSURANCE), later, false),
    row!(Delete "/api/profiles/{pid}/insurance/{iid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/insurance/{iid}/{side}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::File { most: 25 << 20 }, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/insurance/{iid}/{side}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::File { most: 25 << 20 }, &[], None, later, false),
    row!(Delete "/api/profiles/{pid}/insurance/{iid}/{side}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::File { most: 25 << 20 }, &[], None, later, false),
];
