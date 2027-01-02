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

impl M {
    /// The method of this name, as it is written on the wire
    pub fn named(name: &str) -> M {
        match name {
            "GET" => M::Get,
            "HEAD" => M::Head,
            "POST" => M::Post,
            "PUT" => M::Put,
            "PATCH" => M::Patch,
            "DELETE" => M::Delete,
            "OPTIONS" => M::Options,
            _ => M::Other,
        }
    }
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

impl Query {
    /// A query as it is written after `?`, read as the Python server reads it: a name without `=` has an empty value,
    /// `+` is a space, and a byte that is no UTF-8 becomes the replacement character
    pub fn read(written: &str) -> Query {
        let part = |text: &str| unquote(&text.replace('+', " "));
        Query(
            written
                .split('&')
                .filter(|pair| !pair.is_empty())
                .map(|pair| {
                    let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
                    (part(name), part(value))
                })
                .collect(),
        )
    }
}

/// `%XX` undone, as Python's `unquote` undoes it: what is no such pair stays as it is
pub fn unquote(written: &str) -> String {
    let hex = |byte: Option<&u8>| char::from(*byte?).to_digit(16);
    let mut bytes = written.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    while let Some((&first, rest)) = bytes.split_first() {
        bytes = rest;
        let mut byte = first;
        if first == b'%'
            && let (Some(high), Some(low)) = (hex(rest.first()), hex(rest.get(1)))
        {
            byte = u8::try_from(high * 16 + low).unwrap_or(first);
            bytes = rest.get(2..).unwrap_or_default();
        }
        out.push(byte);
    }
    String::from_utf8_lossy(&out).into_owned()
}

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
    /// The name and port the request was sent to: on the main listener what `X-Forwarded-Host` says, where it says
    /// anything, else `Host`. On the others `Host`
    pub host: String,
    pub https: bool,
    pub listener: Listener,
}
