//! An upload at the door: who sent it, how much, and in what order it is asked

use http::HeaderMap;

use crate::http::conn::BodyReader;
use crate::http::reply::{Reply, Sent};
use crate::http::req::Req;
use crate::receiver::Shared;

/// Takes one request of the receiver's. The connection closes after every answer
pub fn intake(_shared: &Shared, _req: Req, _body: &mut BodyReader) -> Reply {
    Reply {
        status: 404,
        headers: HeaderMap::new(),
        out: Sent::Nothing,
    }
}
