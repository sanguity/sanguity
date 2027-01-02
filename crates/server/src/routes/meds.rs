//! Medications

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/profiles/{pid}/medications/again": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TAKING), later, false),
    row!(Get "/api/profiles/{pid}/medications/doses": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/medications/doses": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DOSE), later, false),
    row!(Put "/api/profiles/{pid}/medications/doses/{did}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DOSE), later, false),
    row!(Delete "/api/profiles/{pid}/medications/doses/{did}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/medications/entries": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/medications/hidden": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::HIDDEN), later, false),
    row!(Put "/api/profiles/{pid}/medications/listed": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MED_FIELDS), later, false),
    row!(Post "/api/profiles/{pid}/medications/own": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MED_FIELDS), later, false),
    row!(Put "/api/profiles/{pid}/medications/own/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MED_FIELDS), later, false),
    row!(Delete "/api/profiles/{pid}/medications/own/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/medications/reminders": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/medications/reminders": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::REMINDER), later, false),
    row!(Put "/api/profiles/{pid}/medications/reminders/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::REMINDER), later, false),
    row!(Patch "/api/profiles/{pid}/medications/reminders/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SWITCH), later, false),
    row!(Delete "/api/profiles/{pid}/medications/reminders/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/medications/stopped": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TAKING), later, false),
    row!(Get "/api/profiles/{pid}/medications/supply": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/medications/supply": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SUPPLY_SET), later, false),
    row!(Post "/api/profiles/{pid}/medications/supply/counts": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SUPPLY_COUNT), later, false),
    row!(Delete "/api/profiles/{pid}/medications/supply/counts/{i}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SUPPLY_WAS), later, false),
    row!(Put "/api/profiles/{pid}/medications/taking": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TAKING_BACK), later, false),
];
