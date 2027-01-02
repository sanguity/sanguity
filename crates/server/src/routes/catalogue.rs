//! The documents' catalogue and the key documents

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/doc-rules": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/doc-rules": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RULE_IN), later, false),
    row!(Put "/api/profiles/{pid}/doc-rules/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RULE_CHANGE), later, false),
    row!(Delete "/api/profiles/{pid}/doc-rules/{rid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/doc-rules/{rid}/apply": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::APPLY), later, false),
    row!(Post "/api/profiles/{pid}/doc-rules/{rid}/undo": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::UNDO), later, false),
    row!(Get "/api/profiles/{pid}/doc-tags": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/doc-tags": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::NEW_TAG), later, false),
    row!(Put "/api/profiles/{pid}/doc-tags/{tid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TAG_CHANGE), later, false),
    row!(Delete "/api/profiles/{pid}/doc-tags/{tid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/doc-tags/{tid}/restore": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TAG_RESTORE), later, false),
    row!(Put "/api/profiles/{pid}/doc-views": User, VIEWER, Of::Path, None;
        ReadOnly ReadOnly Hidden; Body::Json, &[], Some(&shapes::DOC_VIEWS), later, false),
    row!(Post "/api/profiles/{pid}/documents/bulk": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::BULK), later, false),
    row!(Put "/api/profiles/{pid}/documents/{doc}/details": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DETAILS), later, false),
    row!(Post "/api/profiles/{pid}/documents/{doc}/links": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::LINK_BODY), later, false),
    row!(Delete "/api/profiles/{pid}/documents/{doc}/links/{rec_hash}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/keydocs": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::MARK_OF_KEYDOCS), later, false),
    row!(Delete "/api/profiles/{pid}/keydocs/{event}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
