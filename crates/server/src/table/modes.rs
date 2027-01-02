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
pub fn of(listener: Listener, demo: bool, frozen: bool) -> Mode {
    match listener {
        Listener::Receiver => Mode::Unknown,
        Listener::Sharing => Mode::Sharing,
        Listener::Main | Listener::Https if demo => Mode::Demo,
        Listener::Main | Listener::Https if frozen => Mode::Updating,
        Listener::Main | Listener::Https => Mode::Normal,
    }
}

/// What the mode makes of a request for `route`; None where no route takes it
pub fn verdict(mode: Mode, route: Option<&Route>) -> Verdict {
    match (mode, route) {
        (Mode::Normal, _) => Verdict::Allow,
        (Mode::Demo, Some(route)) => route.demo,
        (Mode::Updating, Some(route)) => route.updating,
        (Mode::Sharing, Some(route)) => route.sharing,
        // what no route takes, by any method
        (Mode::Demo | Mode::Updating | Mode::Sharing, None) | (Mode::Unknown, _) => Verdict::Hidden,
    }
}

const DEMO_PAGES: &[&str] = &[
    "index.html",
    "account.html",
    "settings.html",
    "summary.html",
    "guide.html",
    "providers.html",
    "sharing.html",
    "household.html",
    "help.html",
    "login.html",
    "manifest.webmanifest",
    "sw.js",
];
const DEMO_FOLDERS: &[&str] = &["css/", "js/", "fonts/", "icons/"];

const SHARING_PAGES: &[&str] = &[
    "share.html",
    "css/tokens.css",
    "css/base.css",
    "css/app.css",
    "css/share.css",
    "fonts/inter-v4.001-latin.woff2",
    "fonts/inter-v4.001-latin-ext.woff2",
    "js/theme.js",
    "js/util.js",
    "js/util-app.js",
    "js/dates.js",
    "js/ranges.js",
    "js/chartkit.js",
    "js/units.js",
    "js/lab-ledger.js",
    "js/share.js",
    "icons/sprite.svg",
    "icons/apple-touch-icon.png",
];

/// Whether the mode serves this path outside `/api/`: one of its pages, or a file in one of its folders, and never one
/// with a `..` segment or a backslash
pub fn serves(mode: Mode, path: &str) -> bool {
    let (pages, folders) = match mode {
        Mode::Normal | Mode::Updating => return true,
        Mode::Demo => (DEMO_PAGES, DEMO_FOLDERS),
        Mode::Sharing => (SHARING_PAGES, &[][..]),
        Mode::Unknown => return false,
    };
    if path.contains('\\') || path.split('/').any(|part| part == "..") {
        return false;
    }
    let file = match path {
        "" | "/" => "index.html",
        path => path.trim_start_matches('/'),
    };
    pages.contains(&file) || folders.iter().any(|folder| file.starts_with(folder))
}
