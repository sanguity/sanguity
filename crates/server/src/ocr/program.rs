//! Tesseract, run with limits of its own, and the word `limit`
//!
//! Tesseract is started as `sanguity limit MEMORY SECONDS TESSERACT ARGUMENTS...`: the program starts itself again, puts
//! the limits on itself and becomes Tesseract, so that they hold from Tesseract's first instruction. The picture goes to
//! its standard input and its answer comes from its standard output: nothing decrypted is written to disk. All it is
//! given besides is a folder of its own with a link to each language's file.

use std::ffi::{OsStr, OsString};
use std::fs::DirBuilder;
use std::io::{self, ErrorKind, Read, Write};
use std::net::Shutdown;
use std::os::fd::OwnedFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, symlink};
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use rustix::fs::{Access, access};
use rustix::process::{
    Pid, Resource, Rlimit, Signal, WaitId, WaitIdOptions, WaitIdStatus, getrlimit,
    kill_process_group, nice, set_parent_process_death_signal, setrlimit, waitid,
};

use super::languages::{Code, file_of};
use super::picture::{Page, Words};

/// The longest a run waits before it asks the time, and whether it is to go on
const TICK: Duration = Duration::from_millis(50);
/// A run isn't begun with less than this left
const LEAST: Duration = Duration::from_secs(1);
/// Of a page read as text, the bytes kept: four for each of the 200,000 characters kept of a document
const TEXT_BYTES: usize = 4 * 200_000;
/// Page segmentation for [`Tesseract::layout`]: one block of text, rows kept as rows
const LAYOUT_PSM: &str = "6";
/// How much lower than ours Tesseract's priority is
const NICE: i32 = 10;
/// Where programs are looked for when there is no `PATH`
const DEFAULT_PATH: &str = "/bin:/usr/bin";

/// No debug output, and no list of its settings, whatever a language file's own settings say: a second guard to the
/// languages' own
const NO_FILES: [&str; 4] = [
    "-c",
    "debug_file=/dev/null",
    "-c",
    "tessedit_write_params_to_file=",
];

/// The time that goes by, asked of no one else
pub type Ticks = Arc<dyn Fn() -> Instant + Send + Sync>;

/// What one run may take
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    /// Of its address space, in bytes
    pub memory: u64,
    /// Of processor time, in seconds
    pub processor: u64,
    /// From its start to its end
    pub time: Duration,
    /// Of its answer, in bytes
    pub answer: usize,
}

/// 0.4.2's: 1,536 MB, two minutes and 8 MB
impl Default for Limits {
    fn default() -> Limits {
        Limits {
            memory: 1536 << 20,
            processor: 120,
            time: Duration::from_secs(120),
            answer: 8 << 20,
        }
    }
}

/// Where everything is, as the start found it: nothing here looks at the environment
#[derive(Clone, Debug)]
pub struct Places {
    /// `SANGUITY_TESSERACT`, or "tesseract": a name to look for, a path, or "off"
    pub program: OsString,
    /// `PATH`, where there is one
    pub path: Option<OsString>,
    /// `SANGUITY_TESSDATA`: the folder with English's file
    pub english: PathBuf,
    /// The folder of the languages an admin added
    pub added: PathBuf,
    /// Where a run's folder is made
    pub temporary: PathBuf,
    /// This program itself
    pub own: PathBuf,
}

/// How long a caller waits
pub struct Turn<'a> {
    pub until: Instant,
    pub ticks: &'a Ticks,
    /// Asked at least every 50 ms while a run goes on: true ends it
    pub stop: &'a dyn Fn() -> bool,
}

impl Turn<'_> {
    fn left(&self) -> Duration {
        self.until.saturating_duration_since((self.ticks)())
    }

    /// Whether its time is over or its caller has given up
    pub fn over(&self) -> bool {
        self.left().is_zero() || (self.stop)()
    }
}

/// Why a page wasn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Failed {
    /// The time was over, its own or the turn's
    OutOfTime,
    /// No folder could be made for the run
    NoFolder,
    /// Tesseract couldn't be started, or failed: on the picture, on a language, for want of memory
    Unreadable,
    /// More words than are taken
    TooMuch,
    /// The caller gave up
    Stopped,
}

/// The program as it was found
#[derive(Clone, Debug)]
pub struct Tesseract {
    program: PathBuf,
    places: Places,
    limits: Limits,
}

/// What a run is asked for
#[derive(Clone, Copy, PartialEq, Eq)]
enum Asked {
    Text,
    /// The words and their places, as TSV
    Places,
}

/// Python's `shutil.which`
fn which(named: &OsStr, path: Option<&OsStr>) -> Option<PathBuf> {
    let runs =
        |file: &Path| access(file, Access::EXISTS | Access::EXEC_OK).is_ok() && !file.is_dir();
    if named.as_bytes().contains(&b'/') {
        let file = PathBuf::from(named);
        return runs(&file).then_some(file);
    }
    let path = path.unwrap_or(OsStr::new(DEFAULT_PATH));
    if path.is_empty() {
        return None;
    }
    std::env::split_paths(path)
        .map(|folder| folder.join(named))
        .find(|file| runs(file))
}

impl Tesseract {
    /// The program, where there is one that isn't turned off and English's file is there. To be asked again each time:
    /// either may come or go while the server runs
    pub fn found(places: Places, limits: Limits) -> Option<Tesseract> {
        if places.program.is_empty() || places.program == "off" {
            return None;
        }
        let program = which(&places.program, places.path.as_deref())?;
        file_of(&places, &Code::ENGLISH)
            .is_file()
            .then_some(Tesseract {
                program,
                places,
                limits,
            })
    }

    pub fn places(&self) -> &Places {
        &self.places
    }

    /// The words of a page and where they are, its rows kept as rows
    pub fn layout(
        &self,
        page: &Page<'_>,
        languages: &[Code],
        turn: &Turn<'_>,
    ) -> Result<Words, Failed> {
        let links = self.links(languages);
        let answer = self.run(page, &links, Asked::Places, turn)?;
        Words::of(&answer).ok_or(Failed::TooMuch)
    }

    /// The text of a page, the first 800,000 bytes of it at most
    pub fn text(
        &self,
        page: &Page<'_>,
        languages: &[Code],
        turn: &Turn<'_>,
    ) -> Result<String, Failed> {
        self.text_with(page, &self.links(languages), turn)
    }

    /// As [`Tesseract::text`], each language with the file to read it from
    pub(super) fn text_with(
        &self,
        page: &Page<'_>,
        languages: &[(&Code, PathBuf)],
        turn: &Turn<'_>,
    ) -> Result<String, Failed> {
        let answer = self.run(page, languages, Asked::Text, turn)?;
        Ok(String::from_utf8_lossy(&answer).into_owned())
    }

    fn links<'c>(&self, languages: &'c [Code]) -> Vec<(&'c Code, PathBuf)> {
        languages
            .iter()
            .map(|code| (code, file_of(&self.places, code)))
            .collect()
    }

    fn command(
        &self,
        page: &Page<'_>,
        languages: &[(&Code, PathBuf)],
        folder: &Path,
        asked: Asked,
    ) -> Command {
        let codes: Vec<&str> = languages.iter().map(|(code, _)| code.as_str()).collect();
        let mut command = Command::new(&self.places.own);
        command
            .arg("limit")
            .arg(self.limits.memory.to_string())
            .arg(self.limits.processor.to_string())
            .arg(&self.program)
            .args(["stdin", "stdout", "--tessdata-dir"])
            .arg(folder)
            .args(["-l", &codes.join("+")])
            .args(NO_FILES);
        if asked == Asked::Places {
            command.args(["--psm", LAYOUT_PSM]).args([
                "-c",
                "tessedit_create_tsv=1",
                "-c",
                "tessedit_create_txt=0",
            ]);
        }
        if let Some(dpi) = page.dpi() {
            command.args(["--dpi", &dpi.to_string()]);
        }
        if let Some(number) = page.number() {
            command.args(["-c", &format!("tessedit_page_number={number}")]);
        }
        // one core (it's a background job), the C locale it wants for its numbers, and nothing else of ours
        let path = self.places.path.as_deref();
        command
            .env_clear()
            .env("PATH", path.unwrap_or(OsStr::new("/usr/bin:/bin")))
            .env("OMP_THREAD_LIMIT", "1")
            .env("LC_ALL", "C")
            .current_dir(folder)
            .stderr(Stdio::null())
            .process_group(0);
        command
    }

    /// Tesseract's answer to one page: all of it where the words' places are asked for, else what is kept of it
    fn run(
        &self,
        page: &Page<'_>,
        languages: &[(&Code, PathBuf)],
        asked: Asked,
        turn: &Turn<'_>,
    ) -> Result<Vec<u8>, Failed> {
        let now = (turn.ticks)();
        let left = turn.until.saturating_duration_since(now);
        if left < LEAST {
            return Err(Failed::OutOfTime);
        }
        let until = now.checked_add(self.limits.time.min(left));
        let turn = Turn {
            until: until.unwrap_or(turn.until),
            ..*turn
        };
        go_on(&turn)?;
        let folder =
            Folder::with(&self.places.temporary, languages).map_err(|_| Failed::NoFolder)?;
        let command = self.command(page, languages, &folder.0, asked);
        let (input, given) = UnixStream::pair().map_err(|_| Failed::Unreadable)?;
        let over = AtomicBool::new(false);
        std::thread::scope(|scope| {
            // dropped as this ends, however it ends: the program is gone by then, and the thread that feeds it goes
            let mut running =
                Running::start(command, given, &input, &over).map_err(|_| Failed::Unreadable)?;
            std::thread::Builder::new()
                .name("sanguity-ocr-feed".to_owned())
                .spawn_scoped(scope, || feed(&input, page.image(), &over))
                .map_err(|_| Failed::Unreadable)?;
            self.hear(&mut running, asked, &turn)
        })
    }

    /// What it says, up to its end and no longer than it may be
    fn hear(
        &self,
        running: &mut Running<'_>,
        asked: Asked,
        turn: &Turn<'_>,
    ) -> Result<Vec<u8>, Failed> {
        let most = self.limits.answer;
        let kept = match asked {
            Asked::Text => most.min(TEXT_BYTES),
            Asked::Places => most,
        };
        let mut answer = Vec::new();
        let mut said = 0_usize;
        let mut piece = vec![0; 64 * 1024];
        loop {
            go_on(turn)?;
            let got = match running.output.read(&mut piece) {
                Ok(0) => break,
                Ok(got) => got,
                Err(error) if not_yet(&error) => continue,
                Err(_) => return Err(Failed::Unreadable),
            };
            said = said.saturating_add(got);
            let room = kept.saturating_sub(answer.len()).min(got);
            answer.extend_from_slice(piece.get(..room).unwrap_or_default());
            if said > most {
                // a text that long is cut in any case; words cut would be the bottom rows lost without a word
                return match asked {
                    Asked::Text => Ok(answer),
                    Asked::Places => Err(Failed::TooMuch),
                };
            }
        }
        let status = running.ended(turn)?;
        if status.exit_status() == Some(0) {
            Ok(answer)
        } else if status.terminating_signal() == Some(Signal::XCPU.as_raw()) {
            Err(Failed::OutOfTime)
        } else {
            Err(Failed::Unreadable)
        }
    }
}

fn go_on(turn: &Turn<'_>) -> Result<(), Failed> {
    if (turn.stop)() {
        Err(Failed::Stopped)
    } else if turn.left().is_zero() {
        Err(Failed::OutOfTime)
    } else {
        Ok(())
    }
}

/// Whether a read or a write only waited its [`TICK`], or was interrupted
fn not_yet(error: &io::Error) -> bool {
    matches!(
        error.kind(),
        ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted
    )
}

/// Writes the picture and closes the way to the program. A program that stops reading, or ends, is no failure: what it
/// says counts
fn feed(mut to: &UnixStream, image: &[u8], over: &AtomicBool) {
    let mut rest = image;
    while !rest.is_empty() && !over.load(Ordering::Relaxed) {
        match to.write(rest) {
            Ok(0) => break,
            Ok(sent) => rest = rest.get(sent..).unwrap_or_default(),
            Err(error) if not_yet(&error) => {}
            Err(_) => break,
        }
    }
    if to.shutdown(Shutdown::Write).is_err() {
        // it is closed already
    }
}

/// A run's folder, mode 700, with a link to each language's file. It goes as this is dropped
struct Folder(PathBuf);

impl Folder {
    fn with(temporary: &Path, languages: &[(&Code, PathBuf)]) -> io::Result<Folder> {
        let folder = Folder::new(&std::path::absolute(temporary)?)?;
        for (code, file) in languages {
            symlink(std::path::absolute(file)?, folder.0.join(code.file()))?;
        }
        Ok(folder)
    }

    /// As Python's `mkdtemp`: of a name nobody can guess, and not there before
    fn new(temporary: &Path) -> io::Result<Folder> {
        let mut random = [0; 8];
        getrandom::fill(&mut random).map_err(|_| ErrorKind::Other)?;
        let path = temporary.join(format!("sanguity-ocr-{:016x}", u64::from_ne_bytes(random)));
        DirBuilder::new().mode(0o700).create(&path)?;
        Ok(Folder(path))
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        if std::fs::remove_dir_all(&self.0).is_err() {
            // as 0.4.2: it holds links alone, and there is no one to tell
        }
    }
}

/// Tesseract while it runs, a group of its own. It and all of its group end as this is dropped
struct Running<'a> {
    child: Child,
    output: UnixStream,
    /// Tells the thread that feeds it to end
    over: &'a AtomicBool,
}

impl<'a> Running<'a> {
    /// `given` is the other end of `input`
    fn start(
        mut command: Command,
        given: UnixStream,
        input: &UnixStream,
        over: &'a AtomicBool,
    ) -> io::Result<Running<'a>> {
        let (output, answers) = UnixStream::pair()?;
        output.set_read_timeout(Some(TICK))?;
        input.set_write_timeout(Some(TICK))?;
        // the command holds their ends until it is dropped, here: then only the program has them
        let child = command
            .stdin(Stdio::from(OwnedFd::from(given)))
            .stdout(Stdio::from(OwnedFd::from(answers)))
            .spawn()?;
        Ok(Running {
            child,
            output,
            over,
        })
    }

    /// How it ended. It isn't waited for yet, so that its number stays its group's until that is ended
    fn ended(&self, turn: &Turn<'_>) -> Result<WaitIdStatus, Failed> {
        let id = WaitId::Pid(Pid::from_child(&self.child));
        let look = WaitIdOptions::EXITED | WaitIdOptions::NOHANG | WaitIdOptions::NOWAIT;
        let mut wait = Duration::from_millis(1);
        loop {
            match waitid(id.clone(), look) {
                Ok(Some(status)) => return Ok(status),
                Ok(None) | Err(rustix::io::Errno::INTR) => {}
                Err(_) => return Err(Failed::Unreadable),
            }
            go_on(turn)?;
            std::thread::sleep(wait);
            wait = (wait * 2).min(TICK);
        }
    }
}

impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.over.store(true, Ordering::Relaxed);
        if kill_process_group(Pid::from_child(&self.child), Signal::KILL).is_err() {
            // the group is gone already
        }
        // and the program itself, which may have left that group
        if self.child.kill().is_err() {
            // it has ended already
        }
        if self.child.wait().is_err() {
            // it was waited for already
        }
    }
}

/// Sets what this process may have of `resource`, or what it may have at all where that is less. Past `most` it is
/// told, where there is something to tell, and past `end` it ends
fn set(resource: Resource, most: u64, end: u64) -> bool {
    let end = getrlimit(resource).maximum.map_or(end, |now| now.min(end));
    let limit = Rlimit {
        current: Some(most.min(end)),
        maximum: Some(end),
    };
    setrlimit(resource, limit).is_ok()
}

/// `sanguity limit MEMORY SECONDS PROGRAM ARGUMENTS...`: puts the limits on itself, then becomes the program. Where a
/// limit can't be set nothing is run
pub fn limit(arguments: &[OsString]) -> ExitCode {
    let count = |text: &OsString| text.to_str()?.parse::<u64>().ok(); // weakened: None is refused, below
    let [memory, seconds, program, rest @ ..] = arguments else {
        return ExitCode::from(2);
    };
    let (Some(memory), Some(seconds)) = (count(memory), count(seconds)) else {
        return ExitCode::from(2);
    };
    let mut command = Command::new(program);
    command.args(rest);
    if nice(NICE).is_err() {
        // it runs all the same, as 0.4.2's does where there is no `nice`
    }
    // it ends with the server; then the limits, the memory's last, as what is done after it has that much alone.
    // At its seconds of processor time it is ended by a signal of its own, which says why, and a second later in any case
    let held = set_parent_process_death_signal(Some(Signal::KILL)).is_ok()
        && set(Resource::Core, 0, 0)
        && set(Resource::Cpu, seconds, seconds.saturating_add(1))
        && set(Resource::As, memory, memory);
    if !held {
        return ExitCode::from(126);
    }
    // it comes back only where it couldn't become the program, and there is no one to tell why
    drop(command.exec());
    ExitCode::from(127)
}
