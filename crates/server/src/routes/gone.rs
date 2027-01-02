//! Routes of what is not in this version

use pycompat::json::Value;

use crate::app::App;
use crate::fail::Fail;
use crate::http::reply::Reply;
use crate::table::{Ask, Body, Of, Route, shapes};
use crate::workers::Worker;

/// What this area holds while the server runs
#[derive(Default)]
pub struct State;

/// This area's timers
pub(crate) const WORKERS: &[Worker] = &[];

pub(crate) const ROUTES: &[Route] = &[
    row!(Post "/api/connect/return": User, EDITOR, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::RETURN_OF_CONNECT_RETURN), off_route, true),
    row!(Get "/api/connect/sources": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, off_route, true),
    row!(Post "/api/connect/sources": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SOURCE), off_route, true),
    row!(Patch "/api/connect/sources/{cid}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::SOURCE), off_route, true),
    row!(Delete "/api/connect/sources/{cid}": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, off_route, true),
    row!(Post "/api/connect/sources/{cid}/test": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, off_route, true),
    row!(Get "/api/directory": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::BY_Q, None, off_route, true),
    row!(Get "/api/directory/entry": User, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, shapes::BY_ID, None, off_route, true),
    row!(Post "/api/profiles/{pid}/connect/start": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::START), off_route, true),
    row!(Get "/api/profiles/{pid}/connections": User, VIEWER, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, off_route, true),
    row!(Get "/api/profiles/{pid}/connections/warnings": User, VIEWER, Of::Path, None;
        Hidden Allow Hidden; Body::None, &[], None, off_route, true),
    row!(Patch "/api/profiles/{pid}/connections/{cid}": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::ONLY_CONNECTIONS), off_route, true),
    row!(Post "/api/profiles/{pid}/connections/{cid}/attachments/{sid}/fetch": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, off_route, true),
    row!(Post "/api/profiles/{pid}/connections/{cid}/disconnect": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::DISCONNECT_OR_NONE), off_route, true),
    row!(Post "/api/profiles/{pid}/connections/{cid}/reconnect": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::CHOICE_OR_NONE), off_route, true),
    row!(Post "/api/profiles/{pid}/connections/{cid}/remove": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::REMOVE), off_route, true),
    row!(Post "/api/profiles/{pid}/connections/{cid}/sync": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, off_route, true),
    row!(Post "/api/profiles/{pid}/shl/import": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::FETCH), off_route, false),
    row!(Post "/api/profiles/{pid}/shl/inspect": User, EDITOR, Of::Path, None;
        Hidden ReadOnly Hidden; Body::Json, &[], Some(&shapes::PASTED), off_route, false),
    row!(Get "/api/provider-directory": Admin, NOBODY, Of::Nothing, None;
        Hidden Allow Hidden; Body::None, &[], None, off_route, true),
    row!(Post "/api/provider-directory/update": Admin, NOBODY, Of::Nothing, None;
        Hidden ReadOnly Hidden; Body::None, &[], None, off_route, true),
];

/// What a route of what is not in this version answers
pub fn off() -> Fail {
    Fail {
        status: 404,
        detail: Value::Str("Connected sources are turned off on this server.".to_owned()),
        more: None,
        code: None,
        retry: None,
    }
}

fn off_route(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Err(off())
}
