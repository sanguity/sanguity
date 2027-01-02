//! A profile's records, read

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/explanations": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/condition-presets": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/data": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/details": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, shapes::BY_IDS, None, later, false),
    row!(Get "/api/profiles/{pid}/export": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, shapes::EXPORT, None, later, false),
    row!(Get "/api/profiles/{pid}/visit-workouts": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/watch": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/watch/ecg/{name}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
];
