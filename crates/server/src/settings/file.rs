//! The settings file, which is the source of truth
//!
//! A bad value must never leave the server unable to start, so a change is never put in force at once. It is saved as
//! "pending", and what runs is unchanged. The next start tries the pending values, first writing "trying" into the
//! file. Once the server has run healthy with them for [`PROMOTE_SECONDS`] they are the "good" ones. Where it stops
//! before that, or isn't healthy within [`GIVE_UP_SECONDS`], the next start finds "trying" still there, falls back to
//! the good values, drops the pending ones and records why.

use std::fmt;
use std::io::{self, ErrorKind};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use pycompat::json::Object;

use crate::app::Places;
use crate::settings::checks::{Plain, Refused, Values};
use crate::settings::defs::Name;
use crate::settings::environment::{Environment, python_name};

/// The file's name in the data folder
pub const FILE_NAME: &str = "server-settings.json";
/// nginx' file, in the one folder of the data folder that its container is given
pub const WEB_FILE: &str = "web/web-settings.json";
/// Healthy this long with new values makes them the good ones
pub const PROMOTE_SECONDS: u32 = 30;
/// Not healthy by then, the server is stopped, and the next start falls back
pub const GIVE_UP_SECONDS: u32 = 180;
/// The most a settings file may be
pub const MOST_FILE: u64 = 1 << 20;
/// Where a value is from
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    /// Changed on the page, and in force since the last start
    File,
    Default,
}

impl Source {
    pub fn as_str(self) -> &'static str {
        ""
    }
}

/// A setting's value and where it is from
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Set {
    pub value: Plain,
    pub from: Source,
}

impl Set {
    /// The number it is; None for text, and for a port that is off
    pub fn number(&self) -> Option<i64> {
        match &self.value {
            Plain::Number(n) => Some(*n),
            Plain::Text(_) => None,
        }
    }

    /// The text it is; "" for a number
    pub fn text(&self) -> &str {
        match &self.value {
            Plain::Number(_) => "",
            Plain::Text(text) => text,
        }
    }
}

/// Why the settings do not let the server start
pub struct CannotStart {
    /// What the admin is told
    pub words: String,
    /// Lines for the log from before it
    pub said: Vec<String>,
}

impl fmt::Display for CannotStart {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.words)
    }
}

impl std::error::Error for CannotStart {}

impl fmt::Debug for CannotStart {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("CannotStart")
    }
}

/// Why a change was not saved
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum NotSaved {
    /// A value isn't taken, or the file can't be read
    Refused(Refused),
    /// There is no such setting
    NoSuch(String),
    /// The file could not be written
    NotWritten(ErrorKind),
}

impl fmt::Display for NotSaved {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            NotSaved::Refused(refused) => refused.fmt(f),
            NotSaved::NoSuch(name) => write!(f, "There's no setting called {name} here."),
            NotSaved::NotWritten(kind) => {
                write!(
                    f,
                    "The settings file couldn't be written ({}).",
                    python_name(*kind)
                )
            }
        }
    }
}

impl std::error::Error for NotSaved {}

impl From<Refused> for NotSaved {
    fn from(refused: Refused) -> NotSaved {
        NotSaved::Refused(refused)
    }
}

impl From<io::Error> for NotSaved {
    fn from(error: io::Error) -> NotSaved {
        NotSaved::NotWritten(error.kind())
    }
}

/// A change of what the next start takes
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Change {
    pub name: Name,
    pub before: Plain,
    pub after: Plain,
}

#[derive(Default)]
struct State {
    in_force: Values,
    /// Whether this process tries values that are not yet the good ones
    tried: bool,
    /// The fall back this start made, until the install log has it
    fell_back: Option<Object>,
    /// Why the file could not be read when it was last read for what is in force
    unreadable: Option<String>,
    said: Vec<String>,
}

/// The settings in force. What a test makes of `default()` has no file: every setting is at its default, and nothing is
/// saved
#[derive(Default)]
pub struct Settings {
    data: PathBuf,
    env: Arc<Environment>,
    state: Mutex<State>,
}

impl fmt::Debug for Settings {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Settings")
    }
}

impl Settings {
    /// As the server starts, before anything asks for a setting: the values this process uses. They are the pending
    /// ones where there are, marked first, and the good ones where the last start that tried pending ones didn't come
    /// up healthy or the mark can't be written. `now` is in seconds from 1970
    pub fn start(
        _places: &Places,
        _env: &Arc<Environment>,
        _now: i64,
        _demo: bool,
    ) -> Result<Settings, CannotStart> {
        Ok(Settings::default())
    }

    /// The file as it is, for a process that is not the server: the good values, and nothing is tried. Where the file
    /// can't be read every setting is at its default, and [`Settings::unreadable`] says so
    pub fn open(_places: &Places, _env: &Arc<Environment>) -> Settings {
        Settings::default()
    }

    /// The settings file
    pub fn path(&self) -> PathBuf {
        PathBuf::new()
    }

    pub fn environment(&self) -> &Environment {
        &self.env
    }

    /// What the log is to say, since this was last asked
    pub fn said(&self) -> Vec<String> {
        Vec::new()
    }

    /// The value in force
    pub fn get(&self, _name: Name) -> Set {
        Set {
            value: Plain::text(""),
            from: Source::Default,
        }
    }

    /// Every value in force that is not its default
    pub fn in_force(&self) -> Values {
        Values::new()
    }

    /// The values the next start takes: the pending ones, else the good ones. While the file can't be read they are
    /// those in force
    pub fn next(&self) -> Values {
        Values::new()
    }

    /// A value among these, or its default
    pub fn of(&self, _values: &Values, _name: Name) -> Plain {
        Plain::text("")
    }

    /// Writes the receiver's file with what the next start takes, for Restart now: false where it has no folder. An
    /// error is the line for the log
    pub fn tell_receiver(&self) -> Result<bool, String> {
        Ok(false)
    }

    /// Saves these values to be tried at the next start, each by its name; a null or "" is the setting's default. All
    /// are saved or none. What is given back is what the next start takes otherwise than before
    pub fn try_next(
        &self,
        _values: &Object,
        _by: Option<&str>,
        _now: i64,
    ) -> Result<Vec<Change>, NotSaved> {
        Ok(Vec::new())
    }

    /// The sharing port's rules between settings, where one of those that were touched is a rule's: the port needs its
    /// address, it is neither the app's own port nor built-in HTTPS's, and the built-in certificate needs there to be
    /// one
    pub fn sharing_check(&self, _values: &Values, _touched: &[Name]) -> Result<(), Refused> {
        Ok(())
    }

    /// The sharing address while the sharing port is in force and opens: with its address, and with built-in HTTPS's
    /// certificate and key where it uses them. Only then may a link or a feed be marked for the internet
    pub fn sharing_address(&self) -> Option<String> {
        None
    }

    /// The host of the sharing address while the port opens
    pub fn sharing_host(&self) -> Option<String> {
        None
    }

    /// Built-in HTTPS's certificate and key in force, by their whole paths; None while it is off
    pub fn https_files(&self) -> Option<(PathBuf, PathBuf)> {
        None
    }

    /// The values this process tried have run healthy: they are the good ones now. False where it tried none
    pub fn promote(&self) -> Result<bool, NotSaved> {
        Ok(false)
    }

    /// Not healthy with the values tried: says why in the file, for the next start's fall back
    pub fn give_up(&self, _why: &str) {}

    /// What holds the values being tried to their time, from `at` on, a reading of any clock that only goes forward.
    /// None where this process tries none
    pub fn watch(&self, _at: Duration) -> Option<Watch> {
        None
    }

    /// The file's values back to their defaults, the next start's among them, with nothing left to try: all of them, or
    /// only those named. What is given back is what each held, the pending value before the good one. A file that can't
    /// be read is replaced only where all are reset
    pub fn reset(&self, _names: Option<&[Name]>) -> Result<Values, NotSaved> {
        Ok(Values::new())
    }

    /// What the first start took from the environment: when, which settings, and which it couldn't take as they were.
    /// None where there has been none
    pub fn taken(&self) -> Option<Object> {
        None
    }

    /// Why the settings file can't be read, in words, and what happens meanwhile; None where it can be
    pub fn unreadable(&self) -> Option<String> {
        None
    }

    /// What the page is told: each setting's value in force, where it is from, and the value the next start takes where
    /// that is another; whether a restart is waited for, whether the values in force are still being tried, and the
    /// last fall back. Connected sources' settings are not among them
    pub fn told(&self) -> Object {
        Object::new()
    }

    /// The fall back this start made, for the install log, once: why, and each setting that isn't as it was tried
    pub fn fell_back(&self) -> Option<Object> {
        None
    }
}

/// How long values have been tried
pub struct Watch {
    began: Duration,
    healthy: Option<Duration>,
}

/// What a look at the values being tried came to
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    /// Look again a little later
    Wait,
    /// Nothing is left to watch: they are the good ones, or the log says why they are not
    Done,
    /// The server is to be stopped, so that the next start falls back
    Stop,
}

impl Watch {
    /// One look: whether the server is healthy at `at`. Healthy for 30 seconds in a row, the values are kept; not by
    /// 180 seconds, they are given up
    pub fn look(&mut self, _settings: &Settings, _healthy: bool, _at: Duration) -> Step {
        Step::Wait
    }
}

// ---- values from the file

// ---- files
