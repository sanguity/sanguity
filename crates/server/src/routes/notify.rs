//! Notifications

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/me/notify": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/me/notify": User, VIEWER, Of::Sent("profile"), None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::CHOICE_OF_ME_NOTIFY), later, false),
    row!(Delete "/api/me/notify/renewed": User, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/notify/test": User, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/notify/topic": User, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/settings/install/notify": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/settings/install/notify/test": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/notify/token": Admin, NOBODY, Of::Nothing, Some("change the notification server's access token");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::TOKEN), later, false),
];
