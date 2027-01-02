//! Accepts connections and holds how many there may be. The one place that listens

use crate::http::conn::BodyReader;
use crate::http::reply::Reply;
use crate::http::req::Req;

/// The addresses listened on
pub struct Places;

/// How long and how much a connection may
pub struct Limits;

/// Listeners that are running
pub struct Running;

/// What answers a request, on a thread that may block
pub trait Answer: Send + Sync {
    fn answer(&self, req: Req, body: &mut BodyReader) -> Reply;
}
