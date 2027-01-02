//! What takes a phone's uploads: the word `receiver`

pub mod figures;
pub mod fold;
pub mod health_export;
pub mod intake;
pub mod life_dashboard;
pub mod put_back;
pub mod sweeps;

use std::ffi::OsString;
use std::fmt;
use std::io;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use store::files::Folder;
use store::watchdb::tables::Slot;
use vault::key::Keyring;

use crate::http::conn::BodyReader;
use crate::http::listen::{Answer, Limits};
use crate::http::reply::Reply;
use crate::http::req::Req;

/// How the receiver's listener is set: connections of its own [`Pool`](crate::http::listen::Pool), each with a thread
/// that is there for it. Nothing is read before an upload's route, which times the body itself: 30 seconds with
/// nothing, and past 30 seconds an average of 16 KB a second. A runtime that runs them has to have
/// [`Limits::threads`] blocking threads
pub fn limits() -> Limits {
    Limits::default()
}

/// How many uploads are read at once
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Places {
    /// Signed ones, before their signature is checked
    pub unchecked: usize,
    /// Those whose secret is right
    pub checked: usize,
    /// Of those, one profile's
    pub a_profile: usize,
}

impl Default for Places {
    fn default() -> Places {
        Places {
            unchecked: 0,
            checked: 0,
            a_profile: 0,
        }
    }
}

/// Where the secrets are
pub struct KeyFiles {
    /// The app's file of every profile's secret (`KEYS_FILE`); None for `keys/receiver-secrets.json` in the
    /// receiver's folder
    pub secrets: Option<PathBuf>,
    /// The install's single secret from before there was one a profile (`SECRET_FILE`)
    pub shared: PathBuf,
}

/// Why a secret can't be read
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unread {
    /// The secrets file can't be looked at or read
    File(io::ErrorKind),
    /// It isn't sealed with a key there is, or it is damaged
    Sealed,
    /// What it holds is no secrets file
    Form,
    /// The install's single secret can't be read
    Shared(io::ErrorKind),
}

impl fmt::Display for Unread {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Unread::File(kind) | Unread::Shared(kind) => write!(f, "{kind:?}"),
            Unread::Sealed => f.write_str("no key there is opens it"),
            Unread::Form => f.write_str("not a secrets file"),
        }
    }
}

impl std::error::Error for Unread {}

/// The secrets the app gave the receiver, and who has cycle tracking on. Its `Debug` prints only the type's name
#[derive(Default)]
pub struct Keys;

impl fmt::Debug for Keys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Keys")
    }
}

impl Keys {
    /// Reads the app's secrets file; None where there is none. One that is there and can't be read is an error, never
    /// none
    pub fn read(
        _folder: &Folder,
        _files: &KeyFiles,
        _ring: &Keyring,
    ) -> Result<Option<Keys>, Unread> {
        Ok(None)
    }
}

/// Which way an upload proved who sent it
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Sent {
    /// Signed, as the Life Dashboard Protocol sends
    Signed,
    /// With the secret itself, unsigned, as Health Auto Export sends
    Bearer,
}

/// What became of an upload that was let in
pub enum Kept {
    /// The profile really has it: it is kept, and folded in or sure to be. Nothing is kept again
    Had,
    /// The same upload is being kept and that isn't settled: nothing is kept, and the sender is to come again
    Busy,
    /// It is kept, and not yet to be folded in
    New(Box<dyn Waiting>),
    /// It could not be kept
    Failed,
}

/// An upload that is kept and not yet settled: one of the two is then done with it. One dropped without either counts
/// as taken back, so an implementation's `Drop` takes it out
pub trait Waiting: Send {
    /// It is folded in, in its turn
    fn fold_in(self: Box<Self>);
    /// It is taken out again, as though it had not come
    fn take_back(self: Box<Self>);
}

/// Keeps an upload that was let in
pub trait Keeps: Send + Sync {
    /// `body` is what is to be kept, with nothing in it that the profile doesn't keep. A second upload of the same
    /// bytes, while the first isn't settled, waits for what becomes of it or is [`Kept::Busy`]. A call that ends in a
    /// panic leaves nothing noted as had
    fn keep(&self, slot: &Slot, body: &[u8], sent: Sent) -> Kept;
}

/// Seconds on a clock that never goes back, counted from any moment
pub type Seconds = Box<dyn Fn() -> f64 + Send + Sync>;
/// The bytes free on the disk the receiver's folder is on
pub type Free = Box<dyn Fn() -> io::Result<u64> + Send + Sync>;
/// A line of the log
pub type Say = Box<dyn Fn(&str) + Send + Sync>;

/// What the receiver is made of
pub struct Parts {
    /// The receiver's own folder
    pub folder: Folder,
    pub files: KeyFiles,
    pub ring: Arc<Keyring>,
    pub keeps: Arc<dyn Keeps>,
    pub places: Places,
    pub now: Seconds,
    pub free: Free,
    pub say: Say,
}

/// What every upload is taken with
pub struct Shared {
    parts: Parts,
}

impl Shared {
    pub fn new(parts: Parts) -> Shared {
        Shared { parts }
    }

    /// How many uploads are being read now: the signed ones not yet checked, and those whose secret is right
    pub fn being_read(&self) -> (usize, usize) {
        (0, 0)
    }
}

impl Answer for Shared {
    fn answer(&self, req: Req, body: &mut BodyReader) -> Reply {
        intake::intake(self, req, body)
    }
}

/// `sanguity receiver`
pub fn main(_arguments: &[OsString]) -> ExitCode {
    ExitCode::FAILURE
}
