//! Signing in with a provider, and its settings

use crate::table::{Body, Of, Route, later, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Get "/api/login/oidc": None, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/login/oidc/return": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RETURN), later, false),
    row!(Post "/api/login/oidc/start": None, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/me/oidc": Settled, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/oidc/start": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PROOF), later, false),
    row!(Delete "/api/me/oidc/{iid}": Settled, NOBODY, Of::Nothing, Some("unlink a sign-in provider");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/me/reauth/oidc/start": Settled, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Get "/api/settings/install/oidc": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, later, false),
    row!(Put "/api/settings/install/oidc": Admin, NOBODY, Of::Nothing, Some("change the sign-in provider");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PROVIDER), later, false),
    row!(Post "/api/settings/install/oidc/test": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
    row!(Post "/api/users/{uid}/oidc": Admin, NOBODY, Of::Nothing, Some("link a sign-in provider");
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SUBJECT), later, false),
    row!(Delete "/api/users/{uid}/oidc/{iid}": Admin, NOBODY, Of::Nothing, Some("unlink a sign-in provider");
        Hidden ReadOnly Hidden; Body::None, &[], None, later, false),
];
