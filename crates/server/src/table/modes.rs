//! The mode a request is served in, and what it makes of a route

use super::{Route, Verdict};
use crate::http::req::Listener;

/// A way the server is being run for a request
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    /// As the app is
    Normal,
    /// The public demo: read-only, on made-up records
    Demo,
    /// Came in on the sharing-only port: share links and calendar feeds alone
    Sharing,
    /// An update's freeze is on
    Updating,
    /// One this table has no verdicts for: nothing is answered
    Unknown,
}

/// The mode of a request. The listener it came in on wins, then the demo, then an update's freeze
pub fn of(_listener: Listener, _demo: bool, _frozen: bool) -> Mode {
    Mode::Unknown
}

/// What the mode makes of a request for `route`; None where no route takes it
pub fn verdict(_mode: Mode, _route: Option<&Route>) -> Verdict {
    Verdict::Hidden
}

/// Whether the mode serves this path outside `/api/`: one of its pages, or a file in one of its folders, and never one
/// with a `..` segment or a backslash
pub fn serves(_mode: Mode, _path: &str) -> bool {
    false
}
