//! How the reader is started, given its job, heard and stopped

use std::collections::HashSet;
use std::fs::File;
use std::io::{self, IoSlice, Read};
use std::mem::MaybeUninit;
use std::ops::ControlFlow;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};
use std::os::unix::fs::FileExt;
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

use super::answer::{checked, items_read};
use super::frame::{BATCH, HEAD, Kind, MAX_KEY, parse_head};
use super::job::{encode, encode_work};
use super::{
    Answer, Job, Look, Looked, MAX_PICTURE, Message, Piece, Rewritten, Sent, Unpack, WallError,
    WallLimits, Work, WorkDone,
};
use crate::import::{IMPORTERS, Limits};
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

fn give(to: &UnixStream, text: &[u8], files: &[File], until: Instant) -> Result<(), WallError> {
    let length = u32::try_from(text.len()).map_err(|_| WallError::Refused)?;
    if !put(to, &length.to_be_bytes(), &[], until)? || !put(to, text, &[], until)? {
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

/// Fills `into`; a reader that ends before that, or fails to be read, is refused. `watch` is asked before each read,
/// and no read waits longer than [`TICK`].
fn take(
    mut from: &UnixStream,
    into: &mut [u8],
    until: Instant,
    watch: &mut dyn FnMut() -> Result<(), WallError>,
) -> Result<(), WallError> {
    let mut got = 0;
    while got < into.len() {
        watch()?;
        from.set_read_timeout(Some(left(until)?.min(TICK)))
            .map_err(|_| crashed())?;
        match from.read(into.get_mut(got..).unwrap_or_default()) {
            Ok(0) => return Err(WallError::Refused),
            Ok(n) => got += n,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) => {}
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
        take(from, &mut head, by, &mut || Ok(()))?;
        let (kind, length) = parse_head(head).ok_or(WallError::Refused)?;
        if kind == Kind::Text && length > limits.answer_bytes.saturating_sub(text.len()) {
            return Err(WallError::Refused);
        }
        let mut body = vec![0; length];
        take(from, &mut body, by, &mut || Ok(()))?;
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

/// When a reader started now must have ended, and when it must be up
fn deadlines(limits: &WallLimits) -> Result<(Instant, Instant), WallError> {
    let now = Instant::now();
    let until = now.checked_add(limits.time).ok_or_else(crashed)?;
    let start = now
        .checked_add(limits.start)
        .map_or(until, |s| s.min(until));
    Ok((until, start))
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
    let (until, start) = deadlines(limits)?;
    let (ours, _reader) = spawn(exe)?;
    let text = Zeroizing::new(encode(job, limits));
    give(&ours, &text, files, start)?;
    hear(&ours, job, limits, start, until, on)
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
    fn done(self, text: &[u8], file: &File, size: u64, limits: &WallLimits) -> Option<WorkDone> {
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
                let had = file.read_at(&mut head, 0).ok()?; // weakened: a file that can't be read has no kind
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
    exe: &Path,
    work: &Work,
    files: &[File],
    limits: &WallLimits,
    on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
) -> Result<WorkDone, WallError> {
    let [file] = files else {
        return Err(crashed());
    };
    if !read_only(file) || matches!(work, Work::Look(Look::Pages)) {
        return Err(crashed());
    }
    let size = file.metadata().map_err(|_| crashed())?.len();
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
    let (until, start) = deadlines(limits)?;
    let (ours, _reader) = spawn(exe)?;
    give(&ours, &encode_work(work, limits), files, start)?;
    let most = text_most(work, size, limits);
    let mut up = false;
    let mut text = Vec::new();
    let mut told = Instant::now();
    loop {
        let by = if up { until } else { start };
        let mut watch = || {
            if told.elapsed() < TICK {
                return Ok(());
            }
            told = Instant::now();
            tell(on, Sent::Waiting)
        };
        let mut head = [0; HEAD];
        take(&ours, &mut head, by, &mut watch)?;
        let (kind, length) = parse_head(head).ok_or(WallError::Refused)?;
        if kind == Kind::Text && length > most.saturating_sub(text.len()) {
            return Err(WallError::Refused);
        }
        let mut body = vec![0; length];
        take(&ours, &mut body, by, &mut watch)?;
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
                    .done(&text, file, size, limits)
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
