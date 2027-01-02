//! Calendar feeds

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/calendar": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/calendar": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::FEED_IN), later, false),
    row!(Patch "/api/profiles/{pid}/calendar": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::FEED_PATCH), later, false),
    row!(Delete "/api/profiles/{pid}/calendar": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/calendar.ics": None, NOBODY, Of::Nothing, None;
        Hidden Allow Allow; Body::None, shapes::BY_TOKEN, None, later, false),
    row!(Post "/api/profiles/{pid}/calendar/rotate": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::ROTATE_IN_OR_NONE), later, false),
    row!(Delete "/api/profiles/{pid}/calendar/{feed_id}": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::None, &[], None, later, false),
];
