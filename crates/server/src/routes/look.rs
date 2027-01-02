//! Waiting for you, and the import history

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/imports": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/imports/{iid}/name": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NAME), later, false),
    row!(Post "/api/profiles/{pid}/imports/{iid}/undo": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_AT, None, later, false),
    row!(Get "/api/profiles/{pid}/look": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/look/count": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/look/dates": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FIX_DATE), later, false),
    row!(Post "/api/profiles/{pid}/look/marks": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MARK), later, false),
    row!(Delete "/api/profiles/{pid}/look/marks/{mid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/look/units": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::UNIT_CHOICE), later, false),
    row!(Delete "/api/profiles/{pid}/look/units/{cid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
