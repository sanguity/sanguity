//! Lab names

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/import/templates/lab-results.csv": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/lab-names": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/lab-test-pages": User, NOBODY, Of::Nothing, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/labmaps": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/labmaps/undo/{cid}": Admin, VIEWER, Of::Query("profile"), None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_THIS_PROFILE, None, later, false),
    row!(Patch "/api/labmaps/{mid}": Admin, VIEWER, Of::MaybeQuery("profile"), None;
        Hidden ReadOnly Hidden; Body::Json, shapes::BY_PROFILE, Some(&shapes::CHANGE), later, false),
    row!(Delete "/api/labmaps/{mid}": Admin, VIEWER, Of::MaybeQuery("profile"), None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_PROFILE, None, later, false),
    row!(Get "/api/profiles/{pid}/labmaps": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/labmaps": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, shapes::BY_RECORDS, Some(&shapes::NEW_MATCH), later, false),
    row!(Post "/api/profiles/{pid}/labmaps/undo/{cid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_RECORDS, None, later, false),
    row!(Patch "/api/profiles/{pid}/labmaps/{mid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, shapes::BY_RECORDS, Some(&shapes::OWN_CHANGE), later, false),
    row!(Delete "/api/profiles/{pid}/labmaps/{mid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, shapes::BY_RECORDS, None, later, false),
];
