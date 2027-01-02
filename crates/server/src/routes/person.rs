//! About a person: family history and cycle tracking

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/cycle": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/cycle": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TURN), later, false),
    row!(Post "/api/profiles/{pid}/cycle/delete": User, OWNER, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/family/hidden": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::HIDDEN), later, false),
    row!(Post "/api/profiles/{pid}/family/own": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FAMILY_FIELDS), later, false),
    row!(Put "/api/profiles/{pid}/family/own/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FAMILY_FIELDS), later, false),
    row!(Delete "/api/profiles/{pid}/family/own/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/person": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/person": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DETAILS_OF_PERSON), later, false),
    row!(Post "/api/profiles/{pid}/person/heights": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::HEIGHT), later, false),
    row!(Delete "/api/profiles/{pid}/person/heights/{day}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
