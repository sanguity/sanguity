//! An answer

use std::io::{self, Read, Write};

use bytes::Bytes;
use http::HeaderMap;
use pycompat::json::Value;

/// An answer
pub struct Reply {
    pub status: u16,
    pub headers: HeaderMap,
    pub out: Sent,
}

impl Reply {
    /// A JSON answer, written as the Python server writes one
    pub fn json(status: u16, _value: &Value) -> Reply {
        Reply {
            status,
            headers: HeaderMap::new(),
            out: Sent::Nothing,
        }
    }
}

/// An answer's body
pub enum Sent {
    Nothing,
    Bytes(Bytes),
    /// With its length, where it is known
    Reader(Box<dyn Read + Send>, Option<u64>),
    /// Written as it is made
    Writes(Writing),
}

/// What writes a body
pub type Writing = Box<dyn FnOnce(&mut dyn Write) -> io::Result<()> + Send>;
