//! Uploads

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/profiles/{pid}/uploads": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/uploads/{upload_id}": User, EDITOR, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Delete "/api/profiles/{pid}/uploads/{upload_id}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/profiles/{pid}/uploads/{upload_id}/files": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::File { most: 4 << 30 }, shapes::BY_PATH, None, later, false),
    row!(Post "/api/profiles/{pid}/uploads/{upload_id}/finish": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/uploads/{upload_id}/import": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::START_IMPORT_OR_NONE), later, false),
    row!(Get "/api/uploads/limits": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
];
