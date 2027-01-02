//! The environment, read here alone. It is given, as it was when the program started, and never asked for again

use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsString;
use std::fmt;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use jiff::tz::TimeZone;
use pycompat::zone::Zone;
use zeroize::Zeroizing;

use crate::settings::checks::Plain;
use crate::settings::defs::{Def, Name};

/// The most a file that holds one managed value may be
pub const MOST_MANAGED: u64 = 64 << 10;
/// The most a file of a time zone's rules may be
pub const MOST_ZONE: u64 = 128 << 10;
/// The variables that named a data file which is part of the program now, each with the file
pub const BUILT_IN: [(&str, &str); 4] = [
    ("SANGUITY_EXPLANATIONS", "explanations.json"),
    ("SANGUITY_LAB_TEST_PAGES", "lab-test-pages.json"),
    ("SANGUITY_CONDITION_PRESETS", "condition-presets.json"),
    ("SANGUITY_LAB_ALIASES", "lab-aliases.json"),
];

/// Text nobody is shown: its `Debug` is the type's name, and it is wiped when it is let go of
#[derive(Clone, PartialEq, Eq)]
pub struct Secret(Zeroizing<String>);

impl Secret {
    pub fn new(text: String) -> Secret {
        Secret(Zeroizing::new(text))
    }

    /// The text itself, for what it is sent to
    pub fn reveal(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret")
    }
}

/// A setting that an install may keep in its environment, by `NAME` or by a file that `NAME_FILE` names. While one is
/// set it wins, and it is never taken into the settings file
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Managed {
    OidcIssuer,
    OidcClientId,
    OidcClientSecret,
    OidcScopes,
    OidcButton,
    OidcAcr,
    OidcOnly,
    NotifyToken,
    OutboundProxyPassword,
}

impl Managed {
    pub const ALL: [Managed; 9] = [
        Managed::OidcIssuer,
        Managed::OidcClientId,
        Managed::OidcClientSecret,
        Managed::OidcScopes,
        Managed::OidcButton,
        Managed::OidcAcr,
        Managed::OidcOnly,
        Managed::NotifyToken,
        Managed::OutboundProxyPassword,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            Managed::OidcIssuer => "OIDC_ISSUER",
            Managed::OidcClientId => "OIDC_CLIENT_ID",
            Managed::OidcClientSecret => "OIDC_CLIENT_SECRET",
            Managed::OidcScopes => "OIDC_SCOPES",
            Managed::OidcButton => "OIDC_BUTTON",
            Managed::OidcAcr => "OIDC_ACR",
            Managed::OidcOnly => "OIDC_ONLY",
            Managed::NotifyToken => "NOTIFY_TOKEN",
            Managed::OutboundProxyPassword => "OUTBOUND_PROXY_PASSWORD",
        }
    }

    pub fn is_secret(self) -> bool {
        matches!(
            self,
            Managed::OidcClientSecret | Managed::NotifyToken | Managed::OutboundProxyPassword
        )
    }
}

/// A managed value that can't be read now
#[derive(Clone, PartialEq, Eq)]
pub struct Unread {
    /// What holds meanwhile: `1` for [`Managed::OidcOnly`], the last text read for the provider's issuer and client ID
    pub meanwhile: Option<Secret>,
    /// "can't be read" or "is empty"
    pub why: &'static str,
    /// The whole of it, in words
    pub words: String,
}

impl fmt::Display for Unread {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.words)
    }
}

impl std::error::Error for Unread {}

impl fmt::Debug for Unread {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unread")
    }
}

/// What is remembered of the managed values' files
#[derive(Default)]
struct Seen {
    /// The ones whose failure has been said
    warned: BTreeSet<Managed>,
    /// The text last read of those that must never count as unset
    last: BTreeMap<Managed, Secret>,
    /// Lines for the log
    said: Vec<String>,
}

/// The environment the program was started with
#[derive(Default)]
pub struct Environment {
    held: BTreeMap<String, OsString>,
    seen: Mutex<Seen>,
}

/// The type's name only: it holds secrets
impl fmt::Debug for Environment {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Environment")
    }
}

impl Environment {
    /// Of `std::env::vars_os()`, or of what a test gives
    pub fn of<N: Into<OsString>, T: Into<OsString>>(
        variables: impl IntoIterator<Item = (N, T)>,
    ) -> Environment {
        let _ = variables; // weakened: only names it
        Environment::default()
    }

    /// A variable's text without the spaces around it; None where it isn't set or is blank
    pub fn text(&self, _name: &str) -> Option<String> {
        None
    }

    /// The folder of the receiver's secrets, which its settings stand beside
    pub fn receiver(&self) -> PathBuf {
        PathBuf::new()
    }

    /// The port the app itself listens on
    pub fn port(&self) -> i64 {
        0
    }

    /// A setting's default here
    pub fn default_of(&self, _name: Name) -> Plain {
        Plain::text("")
    }

    /// How many days the activity log keeps its entries, and what is said where that isn't what the text says. This
    /// is what the environment says: a saved `activity.days` setting wins over it
    pub fn activity_days(&self) -> (i64, Option<String>) {
        (0, None)
    }

    /// What the log is to say of managed values since this was last asked
    pub fn said(&self) -> Vec<String> {
        Vec::new()
    }

    /// The variable that manages it now: `NAME`, else `NAME_FILE`
    pub fn managed_by(&self, _name: Managed) -> Option<String> {
        None
    }

    /// The value the environment manages, read anew each time, so that one that is changed in its file applies; None
    /// where it manages none
    pub fn managed(&self, _name: Managed) -> Result<Option<Secret>, Unread> {
        Ok(None)
    }

    /// The server's own zone, which its clock is in: what `TZ` says, else the machine's, whose rules are at
    /// `localtime`
    pub fn here(&self, _localtime: &Path) -> Here {
        Here {
            rules: TimeZone::UTC,
            zone: None,
            said: None,
        }
    }
}

/// The zone the server's clock is in
pub struct Here {
    pub rules: TimeZone,
    /// It by its name; None for a rule written out, or a file that is no named zone's
    pub zone: Option<Zone>,
    /// What the log is to say, where what was set is no zone
    pub said: Option<String>,
}

impl Here {}

// ---- files

/// What Python calls an error of a file
pub(crate) fn python_name(kind: ErrorKind) -> &'static str {
    let _ = kind; // weakened: only names it
    ""
}

// ---- what the environment sets, taken into the settings file once

/// What a setting takes of a variable's text, never weaker than the text: the value, and what is said where it isn't
/// as it was given. A number past its bounds is the nearest bound, but for a port; the trusted proxies keep the entries
/// that pass
pub fn salvage(
    _def: &Def,
    _typed: &str,
    _default: &Plain,
    _data: &Path,
) -> (Option<Plain>, Option<String>) {
    (None, None)
}
