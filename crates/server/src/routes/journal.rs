//! The journal

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/journal": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/journal": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ENTRY), later, false),
    row!(Post "/api/profiles/{pid}/journal/group": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::GROUP), later, false),
    row!(Put "/api/profiles/{pid}/journal/photos": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::File { most: 25 << 20 }, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/journal/photos/{photo_id}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Delete "/api/profiles/{pid}/journal/spots/photos/{photo_id}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/journal/spots/{sid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SPOT_NAME), later, false),
    row!(Post "/api/profiles/{pid}/journal/spots/{sid}/merge": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SPOT_MERGE), later, false),
    row!(Put "/api/profiles/{pid}/journal/{jid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ENTRY), later, false),
    row!(Delete "/api/profiles/{pid}/journal/{jid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_WAS, None, later, false),
];
