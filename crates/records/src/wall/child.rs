//! The reader: the process that reads an upload, under limits it puts on itself before it reads a byte of a file

use std::fs::{self, File};
use std::io::{self, BufReader, IoSliceMut, Read, Write};
use std::mem::MaybeUninit;
use std::ops::ControlFlow;
use std::os::fd::{AsFd, OwnedFd};
use std::os::unix::fs::FileExt;
use std::os::unix::net::UnixStream;
use std::panic::Location;
use std::process::ExitCode;
use std::sync::Arc;

use pycompat::json::{self, Key, Options, Style, Value};
use rustix::net::{RecvAncillaryBuffer, RecvAncillaryMessage, RecvFlags, ReturnFlags, recvmsg};
use rustix::process::{
    DumpableBehavior, Resource, Rlimit, Signal, getrlimit, set_dumpable_behavior,
    set_parent_process_death_signal, setrlimit,
};

use rustix::thread::set_no_new_privs;

use super::frame::{ANSWER, BATCH, Kind, MAX_BODY, WAY, Way, head, question};
use super::job::{Asked, Held, asked};
use super::{Job, Look, Looked, Piece, WallError, Work, look, only_me, unpack, without_cycle};
use crate::Edition;
use crate::import::apple::rewrite::RewriteError;
use crate::import::registry::{Answer, Done, read};
use crate::import::{
    Budget, Data, Files, Limits, Node, Open, OpenError, PartsCheck, Refusal, Stop,
};
use crate::labs::names::LabNames;

/// Holds the parts of an export of Sanguity's own that aren't records to their rules. Without one they are named as not
/// checked.
const PARTS: Option<PartsCheck> = None;
/// The longest job taken
const MAX_JOB: usize = 256 << 20;
/// Descriptors the reader opens beside its files and its first three
const OWN: usize = 4;
/// What is held of a file that is asked for in parts while it is read from its start
const HELD: usize = 1 << 16;

/// A file of the job as the reader has it
type Taken = Arc<dyn Open + Send + Sync>;

/// Why the reader gives no answer
enum Failed {
    /// A limit was reached
    Over,
    /// Something is not as it should be, noticed here
    At(&'static Location<'static>),
}

#[track_caller]
fn failed() -> Failed {
    Failed::At(Location::caller())
}

/// The socket to the parent, which is the standard input
fn socket() -> io::Result<UnixStream> {
    Ok(UnixStream::from(io::stdin().as_fd().try_clone_to_owned()?))
}

fn send(mut to: &UnixStream, kind: Kind, body: &[u8]) -> Result<(), Failed> {
    to.write_all(&head(kind, body.len()))
        .and_then(|()| to.write_all(body))
        .map_err(|_| failed())
}

/// A source file as a place names it: from its crate's folder
fn short(file: &str) -> String {
    let parts: Vec<&str> = file.split('/').collect();
    let from = if file.starts_with('/') {
        parts.len().saturating_sub(3)
    } else {
        0
    };
    parts.get(from..).unwrap_or_default().join("/")
}

fn place(at: &Location) -> String {
    format!("{}:{}", short(at.file()), at.line())
}

/// From here a panic sends where it happened to the parent, without its message, and ends the process
pub fn quiet_panics() {
    let to = socket();
    std::panic::set_hook(Box::new(move |info| {
        let at = info.location().map(place).unwrap_or_default();
        if let Ok(to) = &to {
            // nothing else can be done where this can't be said: the parent sees the reader end
            if send(to, Kind::Crashed, at.as_bytes()).is_err() {
                std::process::exit(102);
            }
        }
        std::process::exit(101);
    }));
}

/// Sets both limits of `resource` to `most`, or to what the process may have at all where that is less
fn limit(resource: Resource, most: u64) -> bool {
    let most = getrlimit(resource).maximum.map_or(most, |m| m.min(most));
    let both = Rlimit {
        current: Some(most),
        maximum: Some(most),
    };
    setrlimit(resource, both).is_ok()
}

/// Puts the limits on this process: its address space, its processor time in seconds, and `files` open files beside
/// its own three; no new process, file or core dump, and no rights it doesn't have now. False where one couldn't be set.
pub fn confine(memory: u64, seconds: u64, files: usize) -> bool {
    let open = u64::try_from(files).unwrap_or(u64::MAX).saturating_add(3);
    set_dumpable_behavior(DumpableBehavior::NotDumpable).is_ok()
        && [
            (Resource::As, memory),
            (Resource::Cpu, seconds),
            (Resource::Nofile, open),
            (Resource::Nproc, 0),
            (Resource::Fsize, 0),
            (Resource::Core, 0),
        ]
        .into_iter()
        .all(|(resource, most)| limit(resource, most))
        && set_no_new_privs(true).is_ok()
}

/// Holds this process to starting no other, writing no byte into a file and gaining no rights it doesn't have now, also
/// once it has become another program. False where one couldn't be set.
pub fn start_and_write_nothing() -> bool {
    limit(Resource::Nproc, 0) && limit(Resource::Fsize, 0) && set_no_new_privs(true).is_ok()
}

/// Whether the process has its first three descriptors and no other. To be asked before it opens one.
pub fn only_its_own() -> bool {
    let Ok(listed) = fs::read_dir("/proc/self/fd") else {
        return false;
    };
    let more: Vec<_> = listed
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| {
            !["0", "1", "2"]
                .iter()
                .any(|own| path.ends_with(std::path::Path::new(own)))
        })
        .collect();
    // the listing's own descriptor is closed by now
    more.iter().all(|path| fs::read_link(path).is_err())
}

/// A file handed over, read by places so that no reader moves another's
struct Handed(File);

/// A file read from its start, by places
struct From0<'a> {
    file: &'a dyn Open,
    at: u64,
}

impl Read for From0<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let got = self
            .file
            .read_at(self.at, buf)
            .map_err(|_| io::Error::from(io::ErrorKind::InvalidData))?;
        self.at = self.at.saturating_add(got as u64);
        Ok(got)
    }
}

impl Open for Handed {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(From0 { file: self, at: 0 }))
    }

    fn size(&self) -> Result<u64, OpenError> {
        let found = self.0.metadata().map_err(|_| OpenError::Unreadable)?;
        Ok(found.len())
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        self.0.read_at(buf, at).map_err(|_| OpenError::Unreadable)
    }
}

/// A file the parent keeps, asked for a part at a time
struct InParts {
    to: Arc<UnixStream>,
    number: u32,
    size: Result<u64, OpenError>,
}

impl InParts {
    /// Fills `into`, no longer than one answer may be, from `at`
    fn ask(&self, at: u64, into: &mut [u8]) -> Result<(), OpenError> {
        let failed = |_| OpenError::Unreadable;
        let length = u32::try_from(into.len()).map_err(|_| OpenError::Unreadable)?;
        let mut to: &UnixStream = &self.to;
        to.write_all(&question(self.number, at, length))
            .map_err(failed)?;
        let mut answer = [0; ANSWER];
        to.read_exact(&mut answer).map_err(failed)?;
        let [said, a, b, c, d] = answer;
        if said != 0 || u32::from_be_bytes([a, b, c, d]) != length {
            return Err(OpenError::Unreadable);
        }
        to.read_exact(into).map_err(failed)
    }
}

impl Open for InParts {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        self.size?;
        let from = From0 { file: self, at: 0 };
        Ok(Box::new(BufReader::with_capacity(HELD, from)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.size
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        let size = self.size?;
        let rest = usize::try_from(size.saturating_sub(at)).unwrap_or(usize::MAX);
        let most = buf.len().min(rest);
        let mut here = at;
        for piece in buf.get_mut(..most).unwrap_or_default().chunks_mut(MAX_BODY) {
            self.ask(here, piece)?;
            here = here.saturating_add(piece.len() as u64);
        }
        Ok(most)
    }
}

fn receive_job(mut from: &UnixStream) -> Result<zeroize::Zeroizing<Vec<u8>>, Failed> {
    let mut length = [0; 4];
    from.read_exact(&mut length).map_err(|_| failed())?;
    let length = usize::try_from(u32::from_be_bytes(length)).map_err(|_| failed())?;
    if length > MAX_JOB {
        return Err(failed());
    }
    let mut text = zeroize::Zeroizing::new(vec![0; length]);
    from.read_exact(&mut text).map_err(|_| failed())?;
    Ok(text)
}

fn receive_files(from: &UnixStream, count: usize) -> Result<Vec<File>, Failed> {
    let mut files = Vec::with_capacity(count);
    while files.len() < count {
        let mut space = [MaybeUninit::uninit(); rustix::cmsg_space!(ScmRights(BATCH))];
        let mut control = RecvAncillaryBuffer::new(&mut space);
        let mut byte = [0];
        let got = recvmsg(
            from,
            &mut [IoSliceMut::new(&mut byte)],
            &mut control,
            RecvFlags::CMSG_CLOEXEC,
        )
        .map_err(|_| failed())?;
        for message in control.drain() {
            if let RecvAncillaryMessage::ScmRights(fds) = message {
                files.extend(fds.map(File::from));
            }
        }
        // more descriptors than the process may hold
        if got.flags.contains(ReturnFlags::CTRUNC) {
            return Err(Failed::Over);
        }
        if got.bytes == 0 {
            return Err(failed());
        }
    }
    if files.len() == count {
        Ok(files)
    } else {
        Err(failed())
    }
}

/// The answer's text on its way, a frame whenever one is full
struct Text<'a> {
    to: &'a UnixStream,
    held: Vec<u8>,
    taken: usize,
    most: usize,
}

const STYLE: Style = Style {
    ascii: false,
    sort_keys: false,
    compact: true,
};

impl Text<'_> {
    fn push(&mut self, s: &str) -> Result<(), Failed> {
        self.taken = self.taken.saturating_add(s.len());
        if self.taken > self.most {
            return Err(Failed::Over);
        }
        let mut rest = s.as_bytes();
        while !rest.is_empty() {
            let room = MAX_BODY.saturating_sub(self.held.len()).min(rest.len());
            let (now, later) = rest.split_at(room);
            self.held.extend_from_slice(now);
            rest = later;
            if self.held.len() == MAX_BODY {
                send(self.to, Kind::Text, &self.held)?;
                self.held.clear();
            }
        }
        Ok(())
    }

    /// Sends what is left, and what it was
    fn end(&mut self, kind: Kind) -> Result<(), Failed> {
        if !self.held.is_empty() {
            send(self.to, Kind::Text, &self.held)?;
        }
        send(self.to, kind, &[])
    }

    fn array<T>(
        &mut self,
        items: impl Iterator<Item = T>,
        mut each: impl FnMut(&mut Self, T) -> Result<(), Failed>,
    ) -> Result<(), Failed> {
        self.push("[")?;
        for (at, item) in items.enumerate() {
            if at > 0 {
                self.push(",")?;
            }
            each(self, item)?;
        }
        self.push("]")
    }

    fn object<K: AsRef<str>, T>(
        &mut self,
        entries: impl Iterator<Item = (K, T)>,
        mut each: impl FnMut(&mut Self, &str, T) -> Result<(), Failed>,
    ) -> Result<(), Failed> {
        self.push("{")?;
        for (at, (key, item)) in entries.enumerate() {
            if at > 0 {
                self.push(",")?;
            }
            let key = key.as_ref();
            self.push(&json::write(&Value::Str(key.to_owned()), STYLE))?;
            self.push(":")?;
            each(self, key, item)?;
        }
        self.push("}")
    }

    /// A value, a decimal by the text it was written as
    fn value(&mut self, v: &Value) -> Result<(), Failed> {
        match v {
            Value::Array(items) => self.array(items.iter(), Text::value),
            Value::Object(map) => {
                let entries = map.iter().map(|(k, v): (&Key, &Value)| (k.as_str(), v));
                self.object(entries, |out, _, v| out.value(v))
            }
            Value::Decimal(_, text) if is_number(text) => self.push(text),
            scalar => self.push(&json::write(scalar, STYLE)),
        }
    }

    /// A part of the data, each of its own parts let go once written
    fn node(&mut self, node: Node) -> Result<(), Failed> {
        match node {
            Node::Value(v) => self.value(&v),
            Node::List(items) => self.array(items, Text::node),
            Node::Map(entries) => self.object(entries, |out, _, v| out.node(v)),
        }
    }
}

/// Whether the text reads back as this decimal
fn is_number(text: &str) -> bool {
    let options = Options {
        max_depth: 1,
        keep_decimals: true,
    };
    json::read(text, &options)
        .is_ok_and(|read| matches!(read.value, Value::Decimal(_, ref same) if **same == *text))
}

fn send_waves(to: &UnixStream, waves: Vec<(String, Vec<u8>)>) -> Result<(), Failed> {
    for (key, packed) in waves {
        let length = u32::try_from(packed.len()).map_err(|_| Failed::Over)?;
        let mut body = length.to_be_bytes().to_vec();
        let named = u16::try_from(key.len()).map_err(|_| failed())?;
        body.extend_from_slice(&named.to_be_bytes());
        body.extend_from_slice(key.as_bytes());
        send(to, Kind::Wave, &body)?;
        for piece in packed.chunks(MAX_BODY) {
            send(to, Kind::WavePiece, piece)?;
        }
    }
    Ok(())
}

fn send_answer(to: &UnixStream, out: &mut Text, answer: Answer) -> Result<(), Failed> {
    let Answer::Read(mut done) = answer else {
        out.value(&answer.to_value())?;
        return out.end(Kind::Answer);
    };
    send_waves(to, std::mem::take(&mut done.waves))?;
    // the records are written as they are walked, not made whole a second time
    let data = std::mem::replace(&mut done.data, Data::Value(Value::Null));
    let Value::Object(rest) = Answer::Read(done as Box<Done>).to_value() else {
        return Err(failed());
    };
    let entries = rest.iter().map(|(k, v)| (k.as_str(), v));
    out.object(entries, |out, key, v| {
        if key == "data" {
            out.node(data.node())
        } else {
            out.value(v)
        }
    })?;
    out.end(Kind::Answer)
}

/// The read itself, its answer sent
fn answer(to: &UnixStream, job: Job, files: Vec<Taken>, held: Held) -> Result<(), Failed> {
    let names = job.names.into_iter().zip(files);
    let files = Files::new(
        names
            .map(|(rel, file)| {
                let file: Arc<dyn Open> = file;
                (rel, file)
            })
            .collect(),
    );
    let mut ask = job.ask;
    ask.parts = PARTS;
    if let Some(list) = &job.lab_list {
        ask.names = LabNames::read(list).map_err(|_| failed())?;
    }
    let mut said = Ok(());
    let got = read(
        &files,
        job.chosen.as_deref(),
        &job.given,
        &ask,
        &mut Budget::new(job.limits),
        &mut |name| said = send(to, Kind::Found, name.as_bytes()),
    );
    said?;
    let mut out = Text {
        to,
        held: Vec::new(),
        taken: 0,
        most: held.answer_bytes,
    };
    match got {
        Ok(answer) => send_answer(to, &mut out, answer),
        Err(Stop::Refused(Refusal::OverLimit)) => Err(Failed::Over),
        Err(Stop::Refused(refusal)) => {
            out.push(&refusal.said(ask.edition))?;
            out.end(Kind::Refused)
        }
        Err(Stop::Unreadable) => Err(failed()),
    }
}

/// The bytes of a copy or a picture on their way, a frame whenever one is full
struct Bytes<'a> {
    to: &'a UnixStream,
    held: Vec<u8>,
}

impl Bytes<'_> {
    fn end(&mut self) -> io::Result<()> {
        if !self.held.is_empty() {
            send(self.to, Kind::Data, &self.held).map_err(|_| io::Error::other("not sent"))?;
            self.held.clear();
        }
        Ok(())
    }
}

impl Write for Bytes<'_> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        let n = data.len().min(MAX_BODY.saturating_sub(self.held.len()));
        self.held
            .extend_from_slice(data.get(..n).unwrap_or_default());
        if self.held.len() >= MAX_BODY {
            self.end()?;
        }
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Says how a job that didn't come through ended
fn refuse(out: &mut Text, why: WallError) -> Result<(), Failed> {
    let (words, kind) = match why {
        WallError::Said(words) => (words, Kind::Refused),
        WallError::TooBig(words) => (words, Kind::TooBig),
        WallError::Refused => return Err(Failed::Over),
        _ => return Err(failed()),
    };
    out.push(&words)?;
    out.end(kind)
}

/// A job's text at the end of it
fn done(out: &mut Text, text: &str) -> Result<(), Failed> {
    out.push(text)?;
    out.end(Kind::Answer)
}

/// A job on one file, what it makes sent as it is made
fn work(to: &UnixStream, work: &Work, file: Taken, held: Held) -> Result<(), Failed> {
    let mut out = Text {
        to,
        held: Vec::new(),
        taken: 0,
        most: held.answer_bytes,
    };
    let file: &dyn Open = file.as_ref();
    match work {
        Work::Unpack(rules) => {
            let (mut files, mut sent) = (0_u64, Ok(()));
            let end = unpack(file, rules, &mut |piece: Piece| {
                sent = if piece.starts {
                    files = files.saturating_add(1);
                    send(to, Kind::Begin, piece.name.as_bytes())
                } else {
                    send(to, Kind::Data, &piece.bytes)
                };
                match sent {
                    Ok(()) => ControlFlow::Continue(()),
                    Err(_) => ControlFlow::Break(()),
                }
            });
            sent?;
            match end {
                Ok(()) => done(&mut out, &files.to_string()),
                Err(why) => refuse(&mut out, why),
            }
        }
        Work::WithoutCycle { tracking } => {
            let mut data = Bytes {
                to,
                held: Vec::new(),
            };
            let budget = &mut Budget::new(Limits::default());
            match without_cycle(file, *tracking, &mut data, budget) {
                Ok(rewritten) => {
                    data.end().map_err(|_| failed())?;
                    done(&mut out, &rewritten.dropped.to_string())
                }
                Err(RewriteError::Stop(Stop::Refused(Refusal::OverLimit))) => Err(Failed::Over),
                Err(RewriteError::Stop(Stop::Refused(why))) => {
                    refuse(&mut out, WallError::Said(why.said(Edition::Server)))
                }
                Err(_) => Err(failed()),
            }
        }
        Work::Look(ask @ Look::Picture) => {
            let size = file.size().map_err(|_| failed())?;
            if size > super::MAX_PICTURE {
                return Err(Failed::Over);
            }
            let mut data = Vec::new();
            let whole = file.open().map_err(|_| failed())?;
            whole
                .take(super::MAX_PICTURE)
                .read_to_end(&mut data)
                .map_err(|_| failed())?;
            match look(&data, *ask) {
                Ok(Looked::Picture { data, removed, .. }) => {
                    for piece in data.chunks(MAX_BODY) {
                        send(to, Kind::Data, piece)?;
                    }
                    // its length, and then the name of each thing taken out
                    let mut said = data.len().to_string();
                    for gone in removed {
                        said.push(' ');
                        said.push_str(gone.name());
                    }
                    done(&mut out, &said)
                }
                Ok(Looked::Pages(_)) => Err(failed()),
                Err(why) => refuse(&mut out, why),
            }
        }
        Work::Look(Look::Pages) => Err(failed()),
        Work::OnlyMe => match only_me(file) {
            Ok(value) => {
                out.value(&value)?;
                out.end(Kind::Answer)
            }
            Err(why) => refuse(&mut out, why),
        },
    }
}

/// The limits put on and then the files taken: how each of the `count` comes, and the descriptors
fn take_files(mut socket: &UnixStream, held: Held, count: usize) -> Result<Vec<Taken>, Failed> {
    // no more descriptors come than there are files: one stands for all that are asked for in parts
    if !confine(held.memory, held.seconds, count.saturating_add(OWN)) {
        return Err(failed());
    }
    let mut said = vec![0; count.checked_mul(WAY).ok_or_else(failed)?];
    socket.read_exact(&mut said).map_err(|_| failed())?;
    let ways = said
        .as_chunks::<WAY>()
        .0
        .iter()
        .map(|way| Way::read(*way))
        .collect::<Option<Vec<_>>>()
        .ok_or_else(failed)?;
    let copies = ways.iter().filter(|way| **way == Way::Copied).count();
    let asking = usize::from(copies < count);
    let mut descriptors = receive_files(socket, copies + asking)?;
    let to = match asking {
        0 => None,
        _ => {
            let last = descriptors.pop().ok_or_else(failed)?;
            Some(Arc::new(UnixStream::from(OwnedFd::from(last))))
        }
    };
    let mut copies = descriptors.into_iter();
    let mut files: Vec<Taken> = Vec::with_capacity(count);
    for (number, way) in ways.into_iter().enumerate() {
        files.push(match way {
            Way::Copied => Arc::new(Handed(copies.next().ok_or_else(failed)?)),
            Way::Parts(size) => Arc::new(InParts {
                to: to.clone().ok_or_else(failed)?,
                number: u32::try_from(number).map_err(|_| failed())?,
                size,
            }),
        });
    }
    send(socket, Kind::Up, &[])?;
    Ok(files)
}

fn serve(socket: &UnixStream, alone: bool) -> Result<(), Failed> {
    set_parent_process_death_signal(Some(Signal::KILL)).map_err(|_| failed())?;
    if !alone {
        return Err(failed());
    }
    let text = receive_job(socket)?;
    let (asked, held) = asked(&text).ok_or_else(failed)?;
    drop(text);
    match asked {
        Asked::Work(asked) => {
            let file = take_files(socket, held, 1)?.pop().ok_or_else(failed)?;
            work(socket, &asked, file, held)
        }
        Asked::Read(job) => {
            let files = take_files(socket, held, job.names.len())?;
            answer(socket, *job, files, held)
        }
    }
}

/// Reads the job its standard input gives, a socket to its parent, and answers over it. What `sanguity read` calls.
/// Nothing may be open in the process but its first three descriptors.
pub fn serve_child() -> ExitCode {
    let alone = only_its_own();
    quiet_panics();
    let Ok(socket) = socket() else {
        return ExitCode::FAILURE;
    };
    let Err(why) = serve(&socket, alone) else {
        return ExitCode::SUCCESS;
    };
    let said = match why {
        Failed::Over => send(&socket, Kind::Over, &[]),
        Failed::At(at) => send(&socket, Kind::Crashed, place(at).as_bytes()),
    };
    // where nothing can be said, the parent sees the reader end
    if said.is_err() {
        return ExitCode::from(2);
    }
    ExitCode::FAILURE
}
