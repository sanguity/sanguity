//! An answer

use std::io::{self, Read, Write};

use bytes::Bytes;
use http::header::CONTENT_TYPE;
use http::{HeaderMap, HeaderValue};
use pycompat::json::{Style, Value, write};

/// An answer
pub struct Reply {
    pub status: u16,
    pub headers: HeaderMap,
    pub out: Sent,
}

impl Reply {
    /// A JSON answer, written as the Python server writes one
    pub fn json(status: u16, value: &Value) -> Reply {
        let style = Style {
            ascii: false,
            sort_keys: false,
            compact: true,
        };
        let mut headers = HeaderMap::new();
        headers.insert(CONTENT_TYPE, HeaderValue::from_static("application/json"));
        Reply {
            status,
            headers,
            out: Sent::Bytes(write(value, style).into()),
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
