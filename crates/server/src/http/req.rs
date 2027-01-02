//! A request as the table reads it

use std::net::IpAddr;

use http::HeaderMap;

/// A request's method
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum M {
    Get,
    Head,
    Post,
    Put,
    Patch,
    Delete,
    Options,
    Other,
}

/// The listener a request came in on: never read from what it carried
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Listener {
    Main,
    Https,
    Sharing,
    /// The phone receiver's
    Receiver,
}

/// The query's names and values, decoded, in their order
#[derive(Default)]
pub struct Query(pub Vec<(String, String)>);

/// A request, without its body
pub struct Req {
    pub method: M,
    /// Decoded, with the URL base taken off
    pub path: String,
    pub query: Query,
    pub headers: HeaderMap,
    /// The client's address, as a trusted proxy says it
    pub ip: IpAddr,
    /// The address the connection came from, before any proxy header
    pub peer: IpAddr,
    /// The name and port the request was sent to, as a trusted proxy says them
    pub host: String,
    pub https: bool,
    pub listener: Listener,
}
