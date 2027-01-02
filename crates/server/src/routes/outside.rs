//! Contacts with other computers, versions and the diagnostic report

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/diagnostic": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, shapes::BY_ERRORS, None, later, false),
    row!(Get "/api/outside": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/outside/clear": Admin, NOBODY, Of::Nothing, Some("clear the history of outside contacts");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::CONFIRM_OF_OUTSIDE_CLEAR), later, false),
    row!(Get "/api/outside/log": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::OUTSIDE_LOG, None, later, false),
    row!(Put "/api/outside/proxy-password": Admin, NOBODY, Of::Nothing, Some("change a server setting");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SECRET), later, false),
    row!(Post "/api/outside/test": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::HOST), later, false),
    row!(Post "/api/settings/install/updates/check": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/install/updates/seen": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_UPDATE_SEEN), later, false),
];
