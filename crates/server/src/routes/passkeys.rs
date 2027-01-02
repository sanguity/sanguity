//! Passkeys

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/login/passkey": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_FINISH), later, false),
    row!(Post "/api/login/passkey/options": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_START), later, false),
    row!(Get "/api/me/passkeys": Settled, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::BY_ORIGIN, None, later, false),
    row!(Post "/api/me/passkeys": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_REGISTER), later, false),
    row!(Post "/api/me/passkeys/options": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_ADD), later, false),
    row!(Patch "/api/me/passkeys/{pk}": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_RENAME), later, false),
    row!(Delete "/api/me/passkeys/{pk}": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASSKEY_REMOVE), later, false),
    row!(Post "/api/me/reauth/passkey": User, NOBODY, Of::Nothing, None;
        ReadOnly Allow Hidden; Body::Json, &[], Some(&shapes::PASSKEY_FINISH), later, false),
    row!(Post "/api/me/reauth/passkey/options": User, NOBODY, Of::Nothing, None;
        ReadOnly Allow Hidden; Body::None, &[], None, later, false),
];
