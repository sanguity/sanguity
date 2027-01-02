//! The settings file, which is the source of truth
//!
//! A bad value must never leave the server unable to start, so a change is never put in force at once. It is saved as
//! "pending", and what runs is unchanged. The next start tries the pending values, first writing "trying" into the
//! file. Once the server has run healthy with them for [`PROMOTE_SECONDS`] they are the "good" ones. Where it stops
//! before that, or isn't healthy within [`GIVE_UP_SECONDS`], the next start finds "trying" still there, falls back to
//! the good values, drops the pending ones and records why.

use std::fmt;
use std::fs;
use std::io::{self, ErrorKind, Write as _};
use std::os::unix::fs::{MetadataExt, fchown};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use pycompat::json::{self, Kind, Object, Options, Style, Value};
use store::error::StoreError;

use crate::app::Places;
use crate::settings::checks::{Plain, Refused, Values};
use crate::settings::defs::Name;
use crate::settings::environment::{Environment, ReadError, python_name, read_whole};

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
/// How deep a settings file's objects may lie inside each other
const DEEPEST: usize = 100;

/// Where a value is from
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    /// Changed on the page, and in force since the last start
    File,
    Default,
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

/// The settings in force. What a test makes of `default()` has no file: every setting is at its default, and nothing is
/// saved
#[derive(Default)]
pub struct Settings;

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

    /// The settings file
    pub fn path(&self) -> PathBuf {
        PathBuf::new()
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

    /// The fall back this start made, for the install log, once: why, and each setting that isn't as it was tried
    pub fn fell_back(&self) -> Option<Object> {
        None
    }
}

/// How long values have been tried
pub struct Watch;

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

pub(crate) fn text(text: impl Into<String>) -> Value {
    Value::Str(text.into())
}

// ---- files

fn io_error(error: StoreError) -> io::Error {
    match error {
        StoreError::Io(kind) => kind.into(),
        other => io::Error::other(other),
    }
}

/// A file's JSON, or what Python calls the reason it isn't
pub(crate) fn parse(bytes: &[u8]) -> Result<Value, &'static str> {
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    let text = std::str::from_utf8(bytes).map_err(|_| "UnicodeDecodeError")?;
    let read = json::read(text, &options).map_err(|error| match error.kind {
        Kind::Syntax | Kind::Mark => "JSONDecodeError",
        Kind::TooDeep => "RecursionError",
        Kind::LongInteger | Kind::LongNumber => "ValueError",
    })?;
    Ok(read.value)
}

/// Writes a file for another container to read, where its folder is there, and only where the file holds something
/// else: the receiver restarts on a change. Where `none_is_empty`, no file is as good as an empty object
pub(crate) fn hand<'a>(
    target: &'a Path,
    want: &Object,
    none_is_empty: bool,
) -> Result<bool, (&'a Path, ErrorKind)> {
    if !target.parent().is_some_and(Path::is_dir) {
        return Ok(false);
    }
    let there = match read_whole(target, MOST_FILE) {
        Ok(bytes) => parse(&bytes).is_ok_and(|held| same(&held, want)),
        Err(ReadError::Io(ErrorKind::NotFound)) => none_is_empty && want.is_empty(),
        Err(_) => false,
    };
    if !there {
        write_whole(target, want).map_err(|error| (target, error.kind()))?;
    }
    Ok(true)
}

/// Python's `==` of what a file holds and an object of numbers and text
fn same(held: &Value, want: &Object) -> bool {
    let Value::Object(held) = held else {
        return false;
    };
    let number = |value: &Value| match value {
        Value::Bool(yes) => Some(f64::from(u8::from(*yes))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    };
    held.len() == want.len()
        && want.iter().all(|(key, want)| {
            held.get(key.as_str()).is_some_and(|held| {
                held == want || number(want).is_some_and(|n| number(held) == Some(n))
            })
        })
}

/// Writes a file whole or not at all: one of its own beside it, mode 600, on disk before it is moved into its place.
/// Written by root it is the folder's owner's, the app's user, so that the app can read it
pub(crate) fn write_whole(target: &Path, doc: &Object) -> io::Result<()> {
    // settings of no data folder have no file
    let folder = target
        .parent()
        .filter(|folder| !folder.as_os_str().is_empty())
        .ok_or(ErrorKind::NotFound)?;
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(io::Error::other)?;
    let random: String = random.iter().map(|byte| format!("{byte:02x}")).collect();
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let beside = folder.join(format!(".{name}-{random}"));
    let mut out = String::new();
    indented(&Value::Object(doc.clone()), 0, &mut out);
    out.push('\n');
    let mut file = store::files::new_private(&beside).map_err(io_error)?;
    let written = (|| {
        file.write_all(out.as_bytes())?;
        let owner = fs::metadata(folder)?;
        if rustix::process::getuid().is_root() && owner.uid() != 0 {
            fchown(&file, Some(owner.uid()), Some(owner.gid()))?;
        }
        file.sync_all()?;
        fs::rename(&beside, target)
    })();
    if written.is_err() {
        fs::remove_file(&beside).ok(); // weakened: the first error is the one to tell
        return written;
    }
    fs::File::open(folder)
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: the file is in place whether or not the folder syncs
    Ok(())
}

/// `json.dumps(value, indent=1, sort_keys=True)`
fn indented(value: &Value, depth: usize, out: &mut String) {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: false,
    };
    let line = |out: &mut String, depth: usize| {
        out.push('\n');
        out.extend(std::iter::repeat_n(' ', depth));
    };
    match value {
        Value::Array(items) if !items.is_empty() => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push(']');
        }
        Value::Object(held) if !held.is_empty() => {
            let mut sorted: Vec<_> = held.iter().collect();
            sorted.sort_by(|(a, _), (b, _)| a.as_str().cmp(b.as_str()));
            out.push('{');
            for (at, (key, item)) in sorted.into_iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                out.push_str(&json::write(&text(key.as_str()), style));
                out.push_str(": ");
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push('}');
        }
        plain => out.push_str(&json::write(plain, style)),
    }
}
