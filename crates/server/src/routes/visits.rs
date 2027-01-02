//! Visits: follow-ups, requests, preparation, the summary and the emergency card

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/emergency": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/emergency": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SAVE), later, false),
    row!(Post "/api/profiles/{pid}/emergency/image": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::IMAGE), later, false),
    row!(Post "/api/profiles/{pid}/emergency/pdf": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::PDF), later, false),
    row!(Post "/api/profiles/{pid}/emergency/preview": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::CARD), later, false),
    row!(Post "/api/profiles/{pid}/followups": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_FOLLOW_UP), later, false),
    row!(Put "/api/profiles/{pid}/followups/{fid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FOLLOW_UP), later, false),
    row!(Patch "/api/profiles/{pid}/followups/{fid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DONE), later, false),
    row!(Delete "/api/profiles/{pid}/followups/{fid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/prep": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, shapes::BY_RESULTS, None, later, false),
    row!(Post "/api/profiles/{pid}/prep": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::APPT), later, false),
    row!(Put "/api/profiles/{pid}/prep/{prep_id}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PREP_CHANGE), later, false),
    row!(Delete "/api/profiles/{pid}/prep/{prep_id}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/prep/{prep_id}/candidates": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/prep/{prep_id}/carry": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::CARRY), later, false),
    row!(Post "/api/profiles/{pid}/prep/{prep_id}/items": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_ITEM), later, false),
    row!(Put "/api/profiles/{pid}/prep/{prep_id}/items/{iid}": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::ITEM_CHANGE), later, false),
    row!(Delete "/api/profiles/{pid}/prep/{prep_id}/items/{iid}": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/prep/{prep_id}/items/{iid}/followup": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FOLLOW_UP), later, false),
    row!(Get "/api/profiles/{pid}/prep/{prep_id}/match": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/requests": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/requests": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_REQUEST), later, false),
    row!(Put "/api/profiles/{pid}/requests/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RECORDS_REQUEST), later, false),
    row!(Delete "/api/profiles/{pid}/requests/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/requests/{rid}/import": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::LINK), later, false),
    row!(Get "/api/profiles/{pid}/summary": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/summary/lab-day": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::LAB_DAY), later, false),
    row!(Post "/api/profiles/{pid}/summary/pdf": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::OPTIONS), later, false),
    row!(Post "/api/profiles/{pid}/summary/preview": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], Some(&shapes::OPTIONS), later, false),
];
