//! The URL base the server is under

use http::HeaderMap;

use crate::http::reply::Reply;
use crate::http::req::M;

/// A path with the URL base taken off, where it has it: the base alone is the root
pub fn within<'a>(_base: &str, path: &'a str) -> &'a str {
    path
}

/// Where clients reach the server themselves: the answer that sends the base alone, and `/` unless a proxy in front
/// took the base off, to the base with a slash. `query` is as it was written
pub fn to_base(
    _base: &str,
    _method: M,
    _path: &str,
    _query: &str,
    _headers: &HeaderMap,
) -> Option<Reply> {
    None
}
