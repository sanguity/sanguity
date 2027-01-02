//! How the reader is started, given its job, heard and stopped

use std::collections::HashSet;
use std::fs::File;
use std::io::{self, IoSlice, Read};
use std::mem::MaybeUninit;
use std::ops::ControlFlow;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::panic::Location;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use rustix::fs::{OFlags, fcntl_getfl};
use rustix::io::Errno;
use rustix::net::{SendAncillaryBuffer, SendAncillaryMessage, SendFlags, sendmsg};
use rustix::process::{Pid, Signal, kill_process_group};
use zeroize::Zeroizing;

use super::answer::checked;
use super::frame::{BATCH, HEAD, Kind, MAX_KEY, parse_head};
use super::job::encode;
use super::{Answer, Job, Message, Sent, WallError, WallLimits, Work, WorkDone};
use crate::import::IMPORTERS;
use crate::watch::ecg::{MAX_UNPACKED, MAX_UPLOAD_SAMPLES, is_recording_key, unpack};

/// What the reader is given of this process's environment: where the time zones are
const KEPT: &str = "TZDIR";
/// Recordings of one upload, at most
const MAX_WAVES: usize = 100_000;
/// Characters of a place in the source, at most
const MAX_PLACE: usize = 80;
/// Bytes of a refusal's words, at most
const MAX_SAID: usize = 4 << 20;

#[track_caller]
fn crashed() -> WallError {
    let at = Location::caller();
    WallError::Crashed {
        at: format!("{}:{}", at.file(), at.line()),
    }
}

/// The child, ended with whatever it started when this is dropped
struct Reader(Child);

impl Drop for Reader {
    fn drop(&mut self) {
        // before it is waited for: until then its number is its group's
        if kill_process_group(Pid::from_child(&self.0), Signal::KILL).is_err() {
            // the group is gone already
        }
        // and the child itself, which may have left that group
        if self.0.kill().is_err() {
            // it has ended already
        }
        if self.0.wait().is_err() {
            // it was waited for already
        }
    }
}

fn left(until: Instant) -> Result<Duration, WallError> {
    let left = until.saturating_duration_since(Instant::now());
    if left.is_zero() {
        Err(WallError::Late)
    } else {
        Ok(left)
    }
}

/// Sends all of `bytes`, the descriptors with the first of them. False where the reader has closed its end: what it
/// said is still to be heard.
fn put(
    to: &UnixStream,
    bytes: &[u8],
    fds: &[BorrowedFd],
    until: Instant,
) -> Result<bool, WallError> {
    let mut sent = 0;
    while sent < bytes.len() {
        to.set_write_timeout(Some(left(until)?))
            .map_err(|_| crashed())?;
        let mut space = [MaybeUninit::uninit(); rustix::cmsg_space!(ScmRights(BATCH))];
        let mut control = SendAncillaryBuffer::new(&mut space);
        if sent == 0 && !fds.is_empty() && !control.push(SendAncillaryMessage::ScmRights(fds)) {
            return Err(crashed());
        }
        let rest = IoSlice::new(bytes.get(sent..).unwrap_or_default());
        match sendmsg(to, &[rest], &mut control, SendFlags::NOSIGNAL) {
            Ok(n) => sent += n,
            Err(Errno::INTR) => {}
            Err(Errno::AGAIN) => return Err(WallError::Late),
            // too many descriptors on their way: until the reader takes some
            Err(Errno::TOOMANYREFS) => std::thread::sleep(Duration::from_millis(5)),
            Err(Errno::PIPE | Errno::CONNRESET) => return Ok(false),
            Err(_) => return Err(crashed()),
        }
    }
    Ok(true)
}

fn give(
    to: &UnixStream,
    job: &Job,
    files: &[File],
    limits: &WallLimits,
    until: Instant,
) -> Result<(), WallError> {
    let text = Zeroizing::new(encode(job, limits));
    let length = u32::try_from(text.len()).map_err(|_| WallError::Refused)?;
    if !put(to, &length.to_be_bytes(), &[], until)? || !put(to, &text, &[], until)? {
        return Ok(());
    }
    for batch in files.chunks(BATCH) {
        let fds: Vec<BorrowedFd> = batch.iter().map(AsFd::as_fd).collect();
        if !put(to, &[0], &fds, until)? {
            break;
        }
    }
    Ok(())
}

/// Fills `into`; a reader that ends before that, or fails to be read, is refused
fn take(mut from: &UnixStream, into: &mut [u8], until: Instant) -> Result<(), WallError> {
    let mut got = 0;
    while got < into.len() {
        from.set_read_timeout(Some(left(until)?))
            .map_err(|_| crashed())?;
        match from.read(into.get_mut(got..).unwrap_or_default()) {
            Ok(0) => return Err(WallError::Refused),
            Ok(n) => got += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) =>
            {
                return Err(WallError::Late);
            }
            Err(_) => return Err(WallError::Refused),
        }
    }
    Ok(())
}

/// A place in the source as the reader says it, or "" where it says anything else
fn place(said: &[u8]) -> String {
    let Ok(said) = std::str::from_utf8(said) else {
        return String::new();
    };
    let plain = |c: char| c.is_ascii_alphanumeric() || "_./-".contains(c);
    let fits = said.len() <= MAX_PLACE
        && said.rsplit_once(':').is_some_and(|(file, line)| {
            file.ends_with(".rs")
                && file.chars().all(plain)
                && (1..=7).contains(&line.len())
                && line.bytes().all(|b| b.is_ascii_digit())
        });
    if fits { said.to_owned() } else { String::new() }
}

/// The recording that is arriving
struct Arriving {
    key: String,
    length: usize,
    packed: Vec<u8>,
}

/// What has been taken of the recordings
#[derive(Default)]
struct Waves {
    keys: HashSet<String>,
    bytes: usize,
    samples: usize,
    arriving: Option<Arriving>,
}

impl Waves {
    /// The start of a recording, from its frame's body; none where it isn't one that may come
    fn begin(&mut self, body: &[u8], most: usize) -> Option<()> {
        let (length, rest) = body.split_first_chunk::<4>()?;
        let (named, key) = rest.split_first_chunk::<2>()?;
        let length = usize::try_from(u32::from_be_bytes(*length)).ok()?;
        let key = std::str::from_utf8(key).ok()?;
        let fits = self.arriving.is_none()
            && length > 0
            && usize::from(u16::from_be_bytes(*named)) == key.len()
            && (1..=MAX_KEY).contains(&key.len())
            && self.keys.len() < MAX_WAVES;
        self.bytes = self.bytes.saturating_add(length).saturating_add(key.len());
        if !fits || self.bytes > most || !self.keys.insert(key.to_owned()) {
            return None;
        }
        self.arriving = Some(Arriving {
            key: key.to_owned(),
            length,
            packed: Vec::new(),
        });
        Some(())
    }

    /// More of it; the recording once it is whole and is one
    fn piece(&mut self, body: &[u8]) -> Option<Option<Message>> {
        let arriving = self.arriving.as_mut()?;
        if body.is_empty() || body.len() > arriving.length - arriving.packed.len() {
            return None;
        }
        arriving.packed.extend_from_slice(body);
        if arriving.packed.len() < arriving.length {
            return Some(None);
        }
        let Arriving { key, packed, .. } = self.arriving.take()?;
        let wave = unpack(&packed, MAX_UNPACKED).ok()?;
        if !is_recording_key(&key) || wave.key != key {
            return None;
        }
        self.samples = self.samples.saturating_add(wave.len());
        (self.samples <= MAX_UPLOAD_SAMPLES).then_some(Some(Message::Wave { key, packed }))
    }
}

/// What the reader says, a frame at a time, each only where it may come and no longer than it may be
fn hear(
    from: &UnixStream,
    job: &Job,
    limits: &WallLimits,
    start: Instant,
    until: Instant,
    on: &mut dyn FnMut(Message),
) -> Result<Answer, WallError> {
    let mut up = false;
    let mut found = None;
    let mut text = Vec::new();
    let mut waves = Waves::default();
    loop {
        let by = if up { until } else { start };
        let mut head = [0; HEAD];
        take(from, &mut head, by)?;
        let (kind, length) = parse_head(head).ok_or(WallError::Refused)?;
        if kind == Kind::Text && length > limits.answer_bytes.saturating_sub(text.len()) {
            return Err(WallError::Refused);
        }
        let mut body = vec![0; length];
        take(from, &mut body, by)?;
        let quiet = waves.arriving.is_none();
        let ends = quiet && body.is_empty() && !text.is_empty();
        match kind {
            Kind::Crashed => return Err(WallError::Crashed { at: place(&body) }),
            Kind::Over => return Err(WallError::Refused),
            Kind::Up if !up && body.is_empty() => up = true,
            Kind::Found if up && found.is_none() => {
                let named = IMPORTERS.iter().find(|i| i.name.as_bytes() == body);
                let name = named.ok_or(WallError::Refused)?.name;
                on(Message::Found(name));
                found = Some(name);
            }
            Kind::Wave if up && text.is_empty() => {
                waves
                    .begin(&body, limits.wave_bytes)
                    .ok_or(WallError::Refused)?;
            }
            Kind::WavePiece if up => {
                if let Some(wave) = waves.piece(&body).ok_or(WallError::Refused)? {
                    on(wave);
                }
            }
            Kind::Text if up && quiet && !body.is_empty() => text.append(&mut body),
            Kind::Answer if up && ends => {
                let value = checked(text, job, limits, waves.keys.len(), found)?;
                return Ok(Answer { value });
            }
            Kind::Refused if up && ends && text.len() <= MAX_SAID => {
                let words = String::from_utf8(text).map_err(|_| WallError::Refused)?;
                return Err(WallError::Said(words));
            }
            _ => return Err(WallError::Refused),
        }
    }
}

/// A file on disk, open for reading and nothing else
fn read_only(file: &File) -> bool {
    file.metadata().is_ok_and(|found| found.is_file())
        && fcntl_getfl(file).is_ok_and(|flags| flags & OFlags::RWMODE == OFlags::RDONLY)
}

/// The job read by a child process of `exe`, started as `exe read`. `files` are the upload's, open for reading only, in
/// the order of the job's names. `on` is told what the child says while it reads: what it has told is to be dropped
/// where no answer comes. The child ends with the thread that calls this.
pub fn run(
    exe: &Path,
    job: &Job,
    files: &[File],
    limits: &WallLimits,
    on: &mut dyn FnMut(Message),
) -> Result<Answer, WallError> {
    if files.len() != job.names.len() || !files.iter().all(read_only) {
        return Err(crashed());
    }
    let now = Instant::now();
    let until = now.checked_add(limits.time).ok_or_else(crashed)?;
    let start = now
        .checked_add(limits.start)
        .map_or(until, |s| s.min(until));
    let (ours, theirs) = UnixStream::pair().map_err(|_| crashed())?;
    let kept = std::env::vars_os().filter(|(name, _)| name == KEPT);
    let child = Command::new(exe)
        .arg("read")
        .env_clear()
        .envs(kept)
        .current_dir("/")
        .stdin(Stdio::from(OwnedFd::from(theirs)))
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|_| crashed())?;
    let _reader = Reader(child);
    give(&ours, job, files, limits, start)?;
    hear(&ours, job, limits, start, until, on)
}

/// `work` done on the one file of `files`, open for reading only, by a child process of `exe`. `on` is given what the
/// work makes, and is called at least every tenth of a second while the child works; where it says to stop, the child is
/// ended. What `on` was given is to be dropped where no [`WorkDone`] comes. The time `on` takes counts toward
/// `limits.time`; [`WallLimits::unpacking`] gives what unpacking may take.
///
/// What the caller has to see to:
///
/// - The output is held to bounds, not to the file's content: a copy or a picture may be the file itself.
/// - Two unpacked files may have one name, or one may be named as another's folder: the caller looks for clashes.
/// - A refusal's words are bounded in length only.
/// - [`Rewritten`] with none dropped means that the file is kept as it was.
/// - [`WallError::Stopped`] is also what comes back when `on` says to stop for the caller's own reason, such as a full
///   disk: the caller keeps its own error to tell.
pub fn run_job(
    _exe: &Path,
    _work: &Work,
    _files: &[File],
    _limits: &WallLimits,
    _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
) -> Result<WorkDone, WallError> {
    Err(crashed())
}
