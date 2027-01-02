//! How the reader is started, given its job, heard and stopped

use std::collections::HashSet;
use std::fs::File;
use std::io::{self, IoSlice, Read, Write};
use std::mem::MaybeUninit;
use std::ops::ControlFlow;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::panic::Location;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

use rustix::event::{PollFd, PollFlags, Timespec, poll};
use rustix::fs::{MemfdFlags, SealFlags, fcntl_add_seals, memfd_create};
use rustix::io::Errno;
use rustix::net::{SendAncillaryBuffer, SendAncillaryMessage, SendFlags, sendmsg};
use rustix::process::{Pid, Signal, kill_process_group};
use zeroize::Zeroizing;

use super::answer::{checked, items_read};
use super::frame::{
    ANSWER, BATCH, HEAD, Kind, MAX_BODY, MAX_KEY, QUESTION, Way, asked_for, parse_head,
};
use super::job::{encode, encode_work};
use super::{
    Answer, Job, Look, Looked, MAX_PICTURE, Message, Piece, Rewritten, Sent, Unpack, WallError,
    WallLimits, Work, WorkDone,
};
use crate::import::{IMPORTERS, Limits, Open, OpenError};
use crate::read::photo::Removed;
use crate::read::picture;
use crate::read::zip::{RATIO_FROM, clean_path};
use crate::watch::ecg::{MAX_UNPACKED, MAX_UPLOAD_SAMPLES, is_recording_key, unpack};

/// The most bytes of a file's path: one has at most 1,024 characters
const MAX_NAME: usize = 4096;
/// The longest a job waits for the child before the caller is asked again whether it goes on
const TICK: Duration = Duration::from_millis(50);
/// What the reader is given of this process's environment: where the time zones are
const KEPT: &str = "TZDIR";
/// Recordings of one upload, at most
const MAX_WAVES: usize = 100_000;
/// Characters of a place in the source, at most
const MAX_PLACE: usize = 80;
/// Bytes of a refusal's words, at most
const MAX_SAID: usize = 4 << 20;
/// Copies handed over, at most: as many as one message carries, so that an upload of many files isn't many descriptors
const MAX_COPIES: usize = BATCH;

/// A file as it is given to the parent
type Given = Arc<dyn Open + Send + Sync>;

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
    text: &[u8],
    ways: &[Way],
    fds: &[BorrowedFd],
    until: Instant,
) -> Result<(), WallError> {
    let length = u32::try_from(text.len()).map_err(|_| WallError::Refused)?;
    let ways: Vec<u8> = ways.iter().flat_map(|way| way.bytes()).collect();
    for bytes in [&length.to_be_bytes()[..], text, &ways] {
        if !put(to, bytes, &[], until)? {
            return Ok(());
        }
    }
    for batch in fds.chunks(BATCH) {
        if !put(to, &[0], batch, until)? {
            break;
        }
    }
    Ok(())
}

/// Asked between two things that take a while: whether the job goes on
type Watch<'w> = dyn FnMut() -> Result<(), WallError> + 'w;

/// Bytes of `file` from `at` into all of `into`, however many reads that takes, with `watch` asked and the time looked at before each. A
/// read that gives none before `into` is full is one of a file that can't be read.
fn fill(
    file: &dyn Open,
    at: u64,
    into: &mut [u8],
    until: Instant,
    watch: &mut Watch,
) -> Result<Result<(), OpenError>, WallError> {
    let mut have = 0;
    while let Some(rest) = into.get_mut(have..).filter(|rest| !rest.is_empty()) {
        watch()?;
        left(until)?;
        let here = at.saturating_add(u64::try_from(have).unwrap_or(u64::MAX));
        match file.read_at(here, rest) {
            Ok(n) if (1..=rest.len()).contains(&n) => have += n,
            Ok(_) => return Ok(Err(OpenError::Unreadable)),
            Err(why) => return Ok(Err(why)),
        }
    }
    Ok(Ok(()))
}

/// An empty file in memory from `make`, which can be sealed and, where the system knows how, never run; none where
/// the system makes none
fn memory_file(mut make: impl FnMut(MemfdFlags) -> rustix::io::Result<OwnedFd>) -> Option<OwnedFd> {
    let plain = MemfdFlags::CLOEXEC | MemfdFlags::ALLOW_SEALING;
    match make(plain | MemfdFlags::NOEXEC_SEAL) {
        // a system that doesn't know the flag
        Err(Errno::INVAL) => make(plain),
        made => made,
    }
    .ok()
}

/// A copy of `file`'s `size` bytes in memory that nothing can change any more; none where they can't all be read or no
/// such copy can be made
fn copy(
    file: &dyn Open,
    size: u64,
    until: Instant,
    watch: &mut Watch,
) -> Result<Option<File>, WallError> {
    let Some(made) = memory_file(|flags| memfd_create("upload", flags)) else {
        return Ok(None);
    };
    let mut out = File::from(made);
    let mut piece = Zeroizing::new(vec![0; MAX_BODY]);
    let mut at = 0;
    while at < size {
        let most = usize::try_from(size - at).map_or(MAX_BODY, |rest| rest.min(MAX_BODY));
        let part = piece.get_mut(..most).unwrap_or_default();
        if fill(file, at, part, until, watch)?.is_err() {
            return Ok(None);
        }
        if out.write_all(part).is_err() {
            return Ok(None);
        }
        at = at.saturating_add(u64::try_from(part.len()).map_err(|_| crashed())?);
    }
    let all = SealFlags::WRITE | SealFlags::GROW | SealFlags::SHRINK | SealFlags::SEAL;
    Ok(fcntl_add_seals(&out, all).is_ok().then_some(out))
}

/// How each file comes to the child, and the copies made of the small ones
fn hand_over(
    files: &[Given],
    limits: &WallLimits,
    until: Instant,
    watch: &mut dyn FnMut() -> Result<(), WallError>,
) -> Result<(Vec<Way>, Vec<File>), WallError> {
    let mut ways = Vec::with_capacity(files.len());
    let mut copies = Vec::new();
    let mut copied = 0_u64;
    for file in files {
        watch()?;
        left(until)?;
        let size = file.size();
        let fits = size.ok().filter(|&size| {
            size <= limits.copy_file
                && size <= limits.copy_all.saturating_sub(copied)
                && copies.len() < MAX_COPIES
        });
        let made = match fits {
            Some(size) => copy(file.as_ref(), size, until, watch)?.inspect(|_| copied += size),
            None => None,
        };
        ways.push(match made {
            Some(copy) => {
                copies.push(copy);
                Way::Copied
            }
            None => Way::Parts(size),
        });
    }
    Ok((ways, copies))
}

/// The parts of the files that aren't copies, as the child asks for them
struct Parts<'a> {
    to: UnixStream,
    files: &'a [Given],
    ways: Vec<Way>,
    question: [u8; QUESTION],
    had: usize,
    /// The answer on its way, and how much of it is sent
    answer: Zeroizing<Vec<u8>>,
    sent: usize,
    /// When the job must have ended
    until: Instant,
    /// Until the child closes its end
    open: bool,
}

impl Parts<'_> {
    /// What the socket is waited on for: room for the answer, or the next question
    fn wants(&self) -> PollFlags {
        if self.sent < self.answer.len() {
            PollFlags::OUT
        } else {
            PollFlags::IN
        }
    }

    /// Sends what it can of the answer, or takes what has come of the next question, without waiting for either
    fn step(&mut self, watch: &mut Watch) -> Result<(), WallError> {
        let sending = self.sent < self.answer.len();
        let done = if sending {
            (&self.to).write(self.answer.get(self.sent..).unwrap_or_default())
        } else {
            (&self.to).read(self.question.get_mut(self.had..).unwrap_or_default())
        };
        match done {
            Ok(0) => self.open = false,
            Ok(n) if sending => self.sent += n,
            Ok(n) => {
                self.had += n;
                if self.had == QUESTION {
                    self.had = 0;
                    self.answer(watch)?;
                }
            }
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted
                ) => {}
            Err(_) => self.open = false,
        }
        Ok(())
    }

    /// Reads the part the question asks for; a question for what this job doesn't have is refused
    fn answer(&mut self, watch: &mut Watch) -> Result<(), WallError> {
        let (number, at, length) = asked_for(self.question);
        let number = usize::try_from(number).map_err(|_| WallError::Refused)?;
        let (Some(&Way::Parts(Ok(size))), Some(file)) =
            (self.ways.get(number), self.files.get(number))
        else {
            return Err(WallError::Refused);
        };
        let end = at.checked_add(length.into());
        let length = usize::try_from(length).map_err(|_| WallError::Refused)?;
        if !(1..=MAX_BODY).contains(&length) || end.is_none_or(|end| end > size) {
            return Err(WallError::Refused);
        }
        self.answer.clear();
        self.answer.resize(ANSWER + length, 0);
        let read = fill(
            file.as_ref(),
            at,
            self.answer.get_mut(ANSWER..).unwrap_or_default(),
            self.until,
            watch,
        )?;
        let (said, length) = match read {
            Ok(()) => (0, length),
            Err(_) => (1, 0),
        };
        self.answer.truncate(ANSWER + length);
        let length = u32::try_from(length).map_err(|_| WallError::Refused)?;
        let head = std::iter::once(said).chain(length.to_be_bytes());
        self.answer.iter_mut().zip(head).for_each(|(to, b)| *to = b);
        self.sent = 0;
        Ok(())
    }
}

/// Waits `most` for the child, and does what it can about a part it asked for. Whether `from` has something to be read.
fn wait(
    from: &UnixStream,
    parts: Option<&mut Parts>,
    most: Duration,
    watch: &mut Watch,
) -> Result<bool, WallError> {
    let most = Timespec::try_from(most).map_err(|_| crashed())?;
    let mut parts = parts.filter(|parts| parts.open);
    let mut on = vec![PollFd::new(from, PollFlags::IN)];
    if let Some(parts) = &parts {
        on.push(PollFd::new(&parts.to, parts.wants()));
    }
    match poll(&mut on, Some(&most)) {
        Ok(_) => {}
        Err(Errno::INTR) => return Ok(false),
        Err(_) => return Err(crashed()),
    }
    let mut ready = on.iter().map(|on| !on.revents().is_empty());
    let (said, asked) = (ready.next(), ready.next());
    drop(on);
    if asked == Some(true)
        && let Some(parts) = parts.as_mut()
    {
        parts.step(watch)?;
    }
    Ok(said == Some(true))
}

/// Fills `into`; a reader that ends before that, or fails to be read, is refused. The parts it asks for meanwhile are
/// given to it. `watch` is asked before each wait, none is longer than [`TICK`], and the time is looked at before each.
fn take(
    mut from: &UnixStream,
    parts: &mut Option<Parts>,
    into: &mut [u8],
    until: Instant,
    watch: &mut dyn FnMut() -> Result<(), WallError>,
) -> Result<(), WallError> {
    let mut got = 0;
    while got < into.len() {
        watch()?;
        if !wait(from, parts.as_mut(), left(until)?.min(TICK), watch)? {
            continue;
        }
        match from.read(into.get_mut(got..).unwrap_or_default()) {
            Ok(0) => return Err(WallError::Refused),
            Ok(n) => got += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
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
    mut parts: Option<Parts>,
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
        take(from, &mut parts, &mut head, by, &mut || Ok(()))?;
        let (kind, length) = parse_head(head).ok_or(WallError::Refused)?;
        if kind == Kind::Text && length > limits.answer_bytes.saturating_sub(text.len()) {
            return Err(WallError::Refused);
        }
        let mut body = vec![0; length];
        take(from, &mut parts, &mut body, by, &mut || Ok(()))?;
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

/// When a job begun now must have ended
fn deadline(limits: &WallLimits) -> Result<Instant, WallError> {
    Instant::now().checked_add(limits.time).ok_or_else(crashed)
}

/// When a reader started now must be up
fn up_by(limits: &WallLimits, until: Instant) -> Instant {
    Instant::now()
        .checked_add(limits.start)
        .map_or(until, |start| start.min(until))
}

/// A child process of `exe`, started as `exe read`, and the socket to it
fn spawn(exe: &Path) -> Result<(UnixStream, Reader), WallError> {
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
    Ok((ours, Reader(child)))
}

/// A child that has its job, and what the parent does for it while it works
struct Started<'a> {
    socket: UnixStream,
    parts: Option<Parts<'a>>,
    up_by: Instant,
    _reader: Reader,
}

/// Starts a child and hands it the job's text and the files, each as `ways` says it comes
fn start<'a>(
    exe: &Path,
    text: &[u8],
    files: &'a [Given],
    (ways, copies): (Vec<Way>, Vec<File>),
    limits: &WallLimits,
    until: Instant,
) -> Result<Started<'a>, WallError> {
    let in_parts = ways.iter().any(|way| matches!(way, Way::Parts(_)));
    let asking = match in_parts {
        true => {
            let (ours, theirs) = UnixStream::pair().map_err(|_| crashed())?;
            ours.set_nonblocking(true).map_err(|_| crashed())?;
            Some((ours, theirs))
        }
        false => None,
    };
    let up_by = up_by(limits, until);
    let (socket, reader) = spawn(exe)?;
    let mut fds: Vec<BorrowedFd> = copies.iter().map(AsFd::as_fd).collect();
    fds.extend(asking.iter().map(|(_, theirs)| theirs.as_fd()));
    give(&socket, text, &ways, &fds, up_by)?;
    // the child's end is closed here, so that its closing is seen
    let parts = asking.map(|(to, _)| Parts {
        to,
        files,
        ways,
        question: [0; QUESTION],
        had: 0,
        answer: Zeroizing::new(Vec::with_capacity(ANSWER + MAX_BODY)),
        sent: 0,
        until,
        open: true,
    });
    Ok(Started {
        socket,
        parts,
        up_by,
        _reader: reader,
    })
}

/// The job read by a child process of `exe`, started as `exe read`. `files` are the upload's, in the order of the job's
/// names: a small one the child is handed as a sealed copy in memory, and of any other it asks for a part at a time,
/// which is read here as it is asked for. `on` is told what the child says while it reads: what it has told is to be
/// dropped where no answer comes. The child ends with the thread that calls this. Whoever made a file's [`Open`] asks it
/// afterwards whether it found a part damaged, before the answer is taken: a file handed over as a copy is read whole, so
/// any damaged part of it is found, and of one asked for in parts only what is asked for is read.
///
/// The server makes itself non-dumpable before its first job.
pub fn run(
    exe: &Path,
    job: &Job,
    files: &[Arc<dyn Open + Send + Sync>],
    limits: &WallLimits,
    on: &mut dyn FnMut(Message),
) -> Result<Answer, WallError> {
    if files.len() != job.names.len() {
        return Err(crashed());
    }
    let until = deadline(limits)?;
    let handed = hand_over(files, limits, until, &mut || Ok(()))?;
    let text = Zeroizing::new(encode(job, limits));
    let child = start(exe, &text, files, handed, limits, until)?;
    hear(
        &child.socket,
        child.parts,
        job,
        limits,
        child.up_by,
        until,
        on,
    )
}

/// The files a child says it unpacks, counted by the parent itself against what it asked for
struct Tally<'a> {
    rules: &'a Unpack,
    /// The folder every name begins with, in its plain form: "" for the top
    folder: String,
    /// Of all the files together, whatever the child says of them
    ratio_bytes: u64,
    files: u64,
    bytes: u64,
    /// The file the next pieces are of, and its bytes so far
    file: Option<(String, u64)>,
}

impl Tally<'_> {
    fn begin(&mut self, body: &[u8]) -> Option<Piece> {
        self.files = self.files.saturating_add(1);
        if body.len() > MAX_NAME || self.files > self.rules.most_files {
            return None;
        }
        let name = std::str::from_utf8(body).ok()?;
        let asked =
            name.starts_with(&self.folder) && clean_path(name).is_some_and(|clean| clean == name);
        if !asked {
            return None;
        }
        self.file = Some((name.to_owned(), 0));
        Some(Piece {
            name: name.to_owned(),
            starts: true,
            bytes: Vec::new(),
        })
    }

    fn piece(&mut self, bytes: Vec<u8>) -> Option<Piece> {
        let (name, size) = self.file.as_mut()?;
        let n = u64::try_from(bytes.len()).ok()?;
        *size = size.saturating_add(n);
        self.bytes = self.bytes.saturating_add(n);
        // what no zip of this size unpacks to: its ratio of itself, and for each file what is never held to it
        let far = self
            .ratio_bytes
            .saturating_add(self.files.saturating_mul(RATIO_FROM));
        let fits = *size <= self.rules.most_file && self.bytes <= self.rules.most_bytes.min(far);
        fits.then(|| Piece {
            name: name.clone(),
            starts: false,
            bytes,
        })
    }
}

/// What the parent holds of one job's output
enum Taking<'a> {
    Files(Tally<'a>),
    /// The bytes of a copy so far
    Copy(u64),
    Picture(Vec<u8>),
    Items,
}

/// A count as the child writes one
fn count(text: &[u8]) -> Option<u64> {
    let text = std::str::from_utf8(text).ok()?;
    text.bytes().all(|b| b.is_ascii_digit()).then_some(())?;
    text.parse().ok()
}

/// What the child says of a picture it sent: its length, and what was taken out, each one of the four once at the most
/// and in their order
fn picture_said(text: &[u8]) -> Option<(u64, Vec<Removed>)> {
    let mut words = std::str::from_utf8(text).ok()?.split(' ');
    let length = count(words.next()?.as_bytes())?;
    let mut known = [
        Removed::Location,
        Removed::Camera,
        Removed::Time,
        Removed::Other,
    ]
    .into_iter();
    let removed = words
        .map(|word| known.by_ref().find(|gone| gone.name() == word))
        .collect::<Option<_>>()?;
    Some((length, removed))
}

/// The kind a picture is by its first bytes, where it is one a photo is kept as
fn photo_kind(head: &[u8]) -> Option<picture::Kind> {
    use picture::Kind::{Jpeg, Png, Webp};
    picture::kind_of(head).filter(|kind| matches!(kind, Jpeg | Png | Webp))
}

impl Taking<'_> {
    /// A frame of bytes: what to tell the caller of it; None where it isn't one that may come
    fn data(&mut self, body: Vec<u8>, size: u64) -> Option<Option<Sent>> {
        if body.is_empty() {
            return None;
        }
        let n = u64::try_from(body.len()).ok()?;
        match self {
            Taking::Files(tally) => tally.piece(body).map(|piece| Some(Sent::Piece(piece))),
            // a copy is its export without some records
            Taking::Copy(copied) => {
                *copied = copied.saturating_add(n);
                (*copied <= size).then_some(Some(Sent::Copy(body)))
            }
            Taking::Picture(out) => {
                let whole = u64::try_from(out.len()).ok()?.saturating_add(n);
                // taking the notes out adds no more than which way up the picture is
                (whole <= size.saturating_add(64)).then(|| {
                    out.extend(body);
                    None
                })
            }
            Taking::Items => None,
        }
    }

    /// The job's result, from the text that ends it
    fn done(
        self,
        text: &[u8],
        file: &dyn Open,
        size: u64,
        limits: &WallLimits,
        until: Instant,
    ) -> Option<WorkDone> {
        match self {
            Taking::Files(tally) => (count(text)? == tally.files).then_some(WorkDone::Unpacked),
            Taking::Copy(copied) => {
                let dropped = count(text)?;
                // "<Record/>" is the shortest record there is
                let gone = size.checked_sub(copied)?;
                let fits = (dropped == 0) == (gone == 0) && dropped.checked_mul(9)? <= gone;
                fits.then_some(WorkDone::Rewritten(Rewritten { dropped }))
            }
            Taking::Picture(out) => {
                let mut head = [0; 32];
                let had = usize::try_from(size).map_or(head.len(), |size| size.min(head.len()));
                let read = fill(file, 0, head.get_mut(..had)?, until, &mut || Ok(()));
                matches!(read, Ok(Ok(()))).then_some(())?;
                let kind = photo_kind(head.get(..had)?)?;
                let (length, removed) = picture_said(text)?;
                let fits =
                    length == u64::try_from(out.len()).ok()? && photo_kind(&out) == Some(kind);
                fits.then_some(WorkDone::Looked(Looked::Picture {
                    data: out,
                    kind,
                    removed,
                }))
            }
            Taking::Items => {
                items_read(text, limits, Limits::default().json_depth).map(WorkDone::OnlyMe)
            }
        }
    }
}

/// The most bytes of the text that ends `work` on a file of `size` bytes: a count or a refusal's words, and for an
/// export's items what writing them again can make of the file
fn text_most(work: &Work, size: u64, limits: &WallLimits) -> usize {
    let most = match work {
        Work::OnlyMe => usize::try_from(size.saturating_mul(8))
            .map_or(usize::MAX, |items| items.saturating_add(MAX_SAID)),
        _ => MAX_SAID,
    };
    most.min(limits.answer_bytes)
}

/// Tells the caller, and ends the job where it says so
fn tell(on: &mut dyn FnMut(Sent) -> ControlFlow<()>, sent: Sent) -> Result<(), WallError> {
    match on(sent) {
        ControlFlow::Continue(()) => Ok(()),
        ControlFlow::Break(()) => Err(WallError::Stopped),
    }
}

/// Asks the caller whether the job goes on, where it wasn't asked for a while
fn waiting(
    on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    told: &mut Instant,
) -> Result<(), WallError> {
    if told.elapsed() < TICK {
        return Ok(());
    }
    *told = Instant::now();
    tell(on, Sent::Waiting)
}

/// `work` done on the one file of `files`, handed over as [`run`] does, by a child process of `exe`. `on` is given what
/// the work makes, and is called at least every tenth of a second while the child works; where it says to stop, the child
/// is ended. What `on` was given is to be dropped where no [`WorkDone`] comes. The time `on` takes and the time it takes
/// to read the file's parts count toward `limits.time`; [`WallLimits::unpacking`] gives what unpacking may take.
///
/// What the caller has to see to:
///
/// - The output is held to bounds, not to the file's content: a copy or a picture may be the file itself.
/// - Two unpacked files may have one name, or one may be named as another's folder: the caller looks for clashes.
/// - A refusal's words are bounded in length only.
/// - [`Rewritten`] with none dropped means that the file is kept as it was.
/// - [`WallError::Stopped`] is also what comes back when `on` says to stop for the caller's own reason, such as a full
///   disk: the caller keeps its own error to tell.
/// - A read of a part that never returns is not interrupted: the time is looked at before and after it.
pub fn run_job(
    exe: &Path,
    work: &Work,
    files: &[Arc<dyn Open + Send + Sync>],
    limits: &WallLimits,
    on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
) -> Result<WorkDone, WallError> {
    let [file] = files else {
        return Err(crashed());
    };
    if matches!(work, Work::Look(Look::Pages)) {
        return Err(crashed());
    }
    let size = file.size().map_err(|_| crashed())?;
    if matches!(work, Work::Look(Look::Picture)) && size > MAX_PICTURE {
        return Err(WallError::Refused);
    }
    tell(on, Sent::Waiting)?;
    let mut taking = match work {
        Work::Unpack(rules) => Taking::Files(Tally {
            rules,
            folder: clean_path(&rules.into).map_or_else(String::new, |f| f + "/"),
            ratio_bytes: u64::from(rules.most_ratio).saturating_mul(size),
            files: 0,
            bytes: 0,
            file: None,
        }),
        Work::WithoutCycle { .. } => Taking::Copy(0),
        Work::Look(_) => Taking::Picture(Vec::new()),
        Work::OnlyMe => Taking::Items,
    };
    let until = deadline(limits)?;
    let mut told = Instant::now();
    let handed = hand_over(files, limits, until, &mut || waiting(on, &mut told))?;
    let text = encode_work(work, limits);
    let mut child = start(exe, &text, files, handed, limits, until)?;
    let most = text_most(work, size, limits);
    let mut up = false;
    let mut text = Vec::new();
    loop {
        let by = if up { until } else { child.up_by };
        let mut watch = || waiting(on, &mut told);
        let mut head = [0; HEAD];
        take(&child.socket, &mut child.parts, &mut head, by, &mut watch)?;
        let (kind, length) = parse_head(head).ok_or(WallError::Refused)?;
        if kind == Kind::Text && length > most.saturating_sub(text.len()) {
            return Err(WallError::Refused);
        }
        let mut body = vec![0; length];
        take(&child.socket, &mut child.parts, &mut body, by, &mut watch)?;
        match kind {
            Kind::Crashed => return Err(WallError::Crashed { at: place(&body) }),
            Kind::Over => return Err(WallError::Refused),
            Kind::Up if !up && body.is_empty() => up = true,
            Kind::Begin if up && text.is_empty() => {
                let Taking::Files(tally) = &mut taking else {
                    return Err(WallError::Refused);
                };
                let piece = tally.begin(&body).ok_or(WallError::Refused)?;
                tell(on, Sent::Piece(piece))?;
            }
            Kind::Data if up && text.is_empty() => {
                if let Some(sent) = taking.data(body, size).ok_or(WallError::Refused)? {
                    tell(on, sent)?;
                }
            }
            Kind::Text if up && !body.is_empty() => text.append(&mut body),
            Kind::Answer if up && body.is_empty() && !text.is_empty() => {
                return taking
                    .done(&text, file.as_ref(), size, limits, until)
                    .ok_or(WallError::Refused);
            }
            Kind::Refused | Kind::TooBig
                if up && body.is_empty() && !text.is_empty() && text.len() <= MAX_SAID =>
            {
                let words = String::from_utf8(text).map_err(|_| WallError::Refused)?;
                return Err(match kind {
                    Kind::TooBig => WallError::TooBig(words),
                    _ => WallError::Said(words),
                });
            }
            _ => return Err(WallError::Refused),
        }
    }
}

#[cfg(test)]
#[path = "../../tests/unit/wall_copy.rs"]
mod tests;
