//! The URL base the server is under

use http::header::{CACHE_CONTROL, CONTENT_LENGTH, LOCATION, X_CONTENT_TYPE_OPTIONS};
use http::{HeaderMap, HeaderValue};

use crate::http::reply::{Reply, Sent};
use crate::http::req::M;

/// A path with the URL base taken off, where it has it: the base alone is the root
pub fn within<'a>(base: &str, path: &'a str) -> &'a str {
    match path.strip_prefix(base) {
        _ if base.is_empty() => path,
        Some("") => "/",
        Some(rest) if rest.starts_with('/') => rest,
        _ => path,
    }
}

/// Where clients reach the server themselves: the answer that sends the base alone, and `/` unless a proxy in front
/// took the base off, to the base with a slash. `query` is as it was written
pub fn to_base(
    base: &str,
    method: M,
    path: &str,
    query: &str,
    headers: &HeaderMap,
) -> Option<Reply> {
    let proxied =
        headers.contains_key("x-forwarded-for") || headers.contains_key("x-forwarded-prefix");
    if base.is_empty()
        || !matches!(method, M::Get | M::Head)
        || !(path == base || (path == "/" && !proxied))
    {
        return None;
    }
    let mut to = format!("{base}/");
    if !query.is_empty() {
        to = format!("{to}?{query}");
    }
    let mut out = HeaderMap::new();
    // a query is of what a request line takes, which a header takes too
    out.insert(LOCATION, HeaderValue::from_str(&to).ok()?);
    out.insert(CONTENT_LENGTH, HeaderValue::from_static("0"));
    out.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    out.insert(X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    Some(Reply {
        status: 302,
        headers: out,
        out: Sent::Nothing,
    })
}
