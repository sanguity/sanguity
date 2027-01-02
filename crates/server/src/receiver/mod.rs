//! What takes a phone's uploads: the word `receiver`

pub mod figures;
pub mod fold;
pub mod health_export;
pub mod intake;
pub mod life_dashboard;
pub mod put_back;
pub mod sweeps;

use std::collections::HashMap;
use std::ffi::OsString;
use std::fmt;
use std::fs;
use std::io::{self, Read};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use pycompat::json::{self, Object, Options, Value, py_str, truthy};
use store::files::Folder;
use store::watchdb::tables::Slot;
use vault::key::Keyring;
use zeroize::Zeroizing;

use crate::http::conn::BodyReader;
use crate::http::listen::{Answer, Limits};
use crate::http::reply::Reply;
use crate::http::req::Req;
use crate::signin::throttle::Throttle;

/// The most of the app's secrets file that is read
const MOST_SECRETS: u64 = 32 * 1024 * 1024;
/// The most of the install's single secret that is read
const MOST_SHARED: u64 = 1024 * 1024;
/// The connections served at once
const CONNECTIONS: usize = 256;
/// The longest a connection may send nothing
const SILENT: Duration = Duration::from_secs(30);

/// How the receiver's listener is set: connections of its own [`Pool`](crate::http::listen::Pool), each with a thread
/// that is there for it. Nothing is read before an upload's route, which times the body itself: 30 seconds with
/// nothing, and past 30 seconds an average of 16 KB a second. A runtime that runs them has to have
/// [`Limits::threads`] blocking threads
pub fn limits() -> Limits {
    Limits {
        head: Duration::from_secs(60),
        part: SILENT,
        idle: SILENT,
        send: SILENT,
        linger: Duration::ZERO,
        rate: 16 * 1024,
        arrived: Some(SILENT),
        connections: CONNECTIONS,
        threads: CONNECTIONS,
        // one for every connection, so that none waits for one: which uploads are read is the route's to say
        transfers: CONNECTIONS,
        transfer_wait: Duration::ZERO,
        whole: 0,
        ..Limits::default()
    }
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
            unchecked: 4,
            checked: 4,
            a_profile: 2,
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

impl KeyFiles {
    fn secrets_in(&self, folder: &Folder) -> PathBuf {
        match &self.secrets {
            Some(path) => path.clone(),
            None => folder.data().join("keys/receiver-secrets.json"),
        }
    }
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

/// One secret, and whose uploads are made with it
pub(crate) struct Secret {
    pub(crate) slot: String,
    pub(crate) text: Zeroizing<Vec<u8>>,
}

/// The secrets the app gave the receiver, and who has cycle tracking on. Its `Debug` prints only the type's name
#[derive(Default)]
pub struct Keys {
    profiles: Vec<Secret>,
    /// Whether the install's single secret is still taken
    legacy: bool,
    cycle: Vec<String>,
}

impl fmt::Debug for Keys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Keys")
    }
}

impl Keys {
    /// Reads the app's secrets file; None where there is none. One that is there and can't be read is an error, never
    /// none
    pub fn read(folder: &Folder, files: &KeyFiles, ring: &Keyring) -> Result<Option<Keys>, Unread> {
        let path = files.secrets_in(folder);
        match fs::metadata(&path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(Unread::File(error.kind())),
            // a pipe or the like would hold the read for good
            Ok(found) if !found.is_file() => return Err(Unread::File(io::ErrorKind::Other)),
            Ok(_) => {}
        }
        let plain = vault::stream::read_file(&path, ring, MOST_SECRETS)
            .map(Zeroizing::new)
            .map_err(|_| Unread::Sealed)?;
        let text = std::str::from_utf8(&plain).map_err(|_| Unread::Form)?;
        let options = Options {
            max_depth: 64,
            keep_decimals: false,
        };
        let read = json::read(text, &options).map_err(|_| Unread::Form)?;
        let Value::Object(document) = read.value else {
            return Err(Unread::Form);
        };
        Ok(Some(Keys::of(&document)))
    }

    fn of(document: &Object) -> Keys {
        let list = |name: &str| match document.get(name) {
            Some(Value::Array(items)) => items.as_slice(),
            _ => &[],
        };
        let profiles = list("profiles").iter().filter_map(|profile| {
            let Value::Object(profile) = profile else {
                return None;
            };
            let slot = profile.get("slot").map(py_str).unwrap_or_default();
            let Some(Value::Str(secret)) = profile.get("secret") else {
                return None;
            };
            let named = slot.bytes().all(|byte| byte.is_ascii_digit());
            (named && !secret.is_empty()).then(|| Secret {
                slot,
                text: Zeroizing::new(secret.as_bytes().to_vec()),
            })
        });
        Keys {
            profiles: profiles.collect(),
            legacy: document.get("legacy").is_none_or(truthy),
            cycle: list("cycle")
                .iter()
                .filter_map(|slot| match slot {
                    Value::Str(slot) => Some(slot.clone()),
                    _ => None,
                })
                .collect(),
        }
    }
}

/// The install's single secret, without the white space around it; None where there is none
fn shared_secret(path: &Path) -> Result<Option<Zeroizing<Vec<u8>>>, Unread> {
    let unread = |error: io::Error| Unread::Shared(error.kind());
    match fs::metadata(path) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(unread(error)),
        Ok(found) if !found.is_file() => return Err(Unread::Shared(io::ErrorKind::Other)),
        Ok(_) => {}
    }
    let mut text = Zeroizing::new(Vec::new());
    fs::File::open(path)
        .map_err(unread)?
        .take(MOST_SHARED)
        .read_to_end(&mut text)
        .map_err(unread)?;
    let space = |byte: &u8| byte.is_ascii_whitespace() || *byte == 0x0b;
    let from = text.iter().position(|byte| !space(byte));
    let to = text.iter().rposition(|byte| !space(byte));
    Ok(match (from, to) {
        (Some(from), Some(to)) => text
            .get(from..=to)
            .map(|kept| Zeroizing::new(kept.to_vec())),
        _ => None,
    })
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

/// The secrets file as it was last read
#[derive(Default)]
struct Last {
    /// The file's own marks when it was read; None before it was
    stamp: Option<Option<(u64, i64, i64, u64)>>,
    keys: Option<Arc<Keys>>,
    /// Why it can't be read, as the log was last told
    said: Option<Unread>,
}

/// The uploads being read
#[derive(Default)]
struct Reading {
    unchecked: usize,
    checked: HashMap<String, usize>,
}

/// What every upload is taken with
pub struct Shared {
    parts: Parts,
    throttle: Throttle,
    last: Mutex<Last>,
    reading: Mutex<Reading>,
}

fn held<T>(lock: &Mutex<T>) -> MutexGuard<'_, T> {
    // nothing here can stop half way through a change
    lock.lock().unwrap_or_else(PoisonError::into_inner)
}

impl Shared {
    pub fn new(parts: Parts) -> Shared {
        Shared {
            parts,
            throttle: Throttle::default(),
            last: Mutex::default(),
            reading: Mutex::default(),
        }
    }

    /// How many uploads are being read now: the signed ones not yet checked, and those whose secret is right
    pub fn being_read(&self) -> (usize, usize) {
        let reading = held(&self.reading);
        (reading.unchecked, reading.checked.values().sum())
    }

    /// The app's secrets file, read again when it has changed. One that can't be read, or is gone, leaves what was read
    /// of it last; with nothing read yet, one that can't be read is an error and none is none
    fn keys(&self) -> Result<Option<Arc<Keys>>, Unread> {
        let path = self.parts.files.secrets_in(&self.parts.folder);
        let mut last = held(&self.last);
        let stamp = match fs::metadata(&path) {
            Ok(found) => Ok(Some((
                found.ino(),
                found.mtime(),
                found.mtime_nsec(),
                found.len(),
            ))),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(Unread::File(error.kind())),
        };
        let read = match stamp {
            Ok(stamp) if last.stamp == Some(stamp) => {
                last.said = None;
                return Ok(last.keys.clone());
            }
            Ok(stamp) => Keys::read(&self.parts.folder, &self.parts.files, &self.parts.ring)
                .map(|keys| (stamp, keys)),
            Err(unread) => Err(unread),
        };
        // one that was read and is gone, or is gone between the look and the reading, is as one that can't be read
        let read = match read {
            Ok((stamp, None)) if last.keys.is_some() || stamp.is_some() => {
                Err(Unread::File(io::ErrorKind::NotFound))
            }
            read => read,
        };
        match read {
            Ok((stamp, keys)) => {
                last.stamp = Some(stamp);
                last.keys = keys.map(Arc::new);
                last.said = None;
                Ok(last.keys.clone())
            }
            Err(unread) => {
                if last.said != Some(unread) {
                    last.said = Some(unread);
                    let then = match last.keys {
                        Some(_) => "keeping the secrets read from it last until it can be read",
                        None => "refusing every upload until it can be read",
                    };
                    let path = path.display();
                    (self.parts.say)(&format!(
                        "can't read the secrets file {path} ({unread}): {then}"
                    ));
                }
                match &last.keys {
                    Some(keys) => Ok(Some(keys.clone())),
                    None => Err(unread),
                }
            }
        }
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
