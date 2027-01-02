//! Documents

use crate::table::{Body, Of, Route, later};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/profiles/{pid}/doc-zip": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/document-text/{doc}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/documents": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/documents/add": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Post "/api/profiles/{pid}/documents/search": User, VIEWER, Of::Path, None;
        Preview ReadOnly Hidden; Body::Json, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/documents/{doc}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Head "/api/profiles/{pid}/documents/{doc}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
    row!(Delete "/api/profiles/{pid}/documents/{doc}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/profiles/{pid}/documents/{doc}/{part:path}": User, VIEWER, Of::Path, None;
        Allow Allow Hidden; Body::None, &[], None, later, false),
];
