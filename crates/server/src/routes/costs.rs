//! Costs and claim appeals

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/appeals": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/appeals": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_NEW_APPEAL), later, false),
    row!(Put "/api/profiles/{pid}/appeals/{aid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_APPEAL), later, false),
    row!(Delete "/api/profiles/{pid}/appeals/{aid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/appeals/{aid}/show": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_SHOW), later, false),
    row!(Post "/api/profiles/{pid}/costs/bills": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::BILL), later, false),
    row!(Put "/api/profiles/{pid}/costs/bills/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::BILL), later, false),
    row!(Delete "/api/profiles/{pid}/costs/bills/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/costs/mark": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MARK_OF_COSTS_MARK), later, false),
    row!(Post "/api/profiles/{pid}/costs/plans": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PLAN), later, false),
    row!(Put "/api/profiles/{pid}/costs/plans/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PLAN), later, false),
    row!(Delete "/api/profiles/{pid}/costs/plans/{eid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/costs/tax-report": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, shapes::BY_YEAR_AND_PREVIEW, None, later, false),
];
