//! Corrections

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/edits": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/edits": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_EDIT), later, false),
    row!(Post "/api/profiles/{pid}/edits/result-day": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_RESULT_DAY), later, false),
    row!(Get "/api/profiles/{pid}/edits/similar": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, shapes::BY_EVENT, None, later, false),
    row!(Delete "/api/profiles/{pid}/edits/{edit_id}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/manual": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ROWS), later, false),
    row!(Post "/api/profiles/{pid}/same": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DECISION), later, false),
    row!(Delete "/api/profiles/{pid}/same/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
