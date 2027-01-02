//! Import jobs

use crate::table::{Body, Of, Route, later};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/profiles/{pid}/documents/{doc}/read-results": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/jobs": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/jobs/{jid}": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/jobs/{jid}/confirm": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/jobs/{jid}/discard": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/jobs/{jid}/reread": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/jobs/{jid}/scan": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/jobs/{jid}/scan/page/{n}": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
];
