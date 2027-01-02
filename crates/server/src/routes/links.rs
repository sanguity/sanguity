//! Share links

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/links": User, OWNER, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/links": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::LINK_IN), later, false),
    row!(Delete "/api/profiles/{pid}/links/{lid}": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/share/view": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Allow; Body::File { most: 1 << 10 }, &[], None, later, false),
];
