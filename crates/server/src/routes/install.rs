//! The install's own pages

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/settings/install/about": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/settings/install/backups-logging": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/defaults/{key}": Admin, NOBODY, Of::Nothing, Some("change a server setting");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::VALUE), later, false),
    row!(Get "/api/settings/install/instance": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/settings/install/restart": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/install/restart": Admin, NOBODY, Of::Nothing, Some("restart the server");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/restart/values": Admin, NOBODY, Of::Nothing, Some("change a server setting");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RESTART_VALUES), later, false),
    row!(Post "/api/settings/install/{key}/effects": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::VALUE), later, false),
];
