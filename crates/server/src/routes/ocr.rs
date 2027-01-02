//! Text recognition

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/settings/install/ocr": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/install/ocr/download": Admin, NOBODY, Of::Nothing, Some("download a text recognition language");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::CODE), later, false),
    row!(Delete "/api/settings/install/ocr/languages/{code}": Admin, NOBODY, Of::Nothing, Some("remove a text recognition language");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/ocr/languages/{name}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::File { most: 65 << 20 }, &[], None, later, false),
];
