//! Settings

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/settings": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/settings/reset": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::SECTION), later, false),
    row!(Get "/api/profiles/{pid}/settings/sections": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/settings/{key}": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::VALUE), later, false),
    row!(Delete "/api/profiles/{pid}/settings/{key}": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::RESET_OR_NONE), later, false),
    row!(Put "/api/profiles/{pid}/settings/{key}/name": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::RENAME), later, false),
    row!(Get "/api/settings": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Patch "/api/settings": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SERVER_SETTINGS), later, false),
    row!(Get "/api/settings/install": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/install/reset": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SECTION), later, false),
    row!(Post "/api/settings/install/taken/seen": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/{key}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::VALUE), later, false),
    row!(Get "/api/settings/user": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/user/reset": User, NOBODY, Of::Nothing, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::SECTION), later, false),
    row!(Get "/api/settings/user/sections": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/user/{key}": User, NOBODY, Of::Nothing, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::USER_VALUE), later, false),
];
