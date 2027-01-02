//! Tesseract, run with limits of its own, and the word `limit`
//!
//! Tesseract is started as `sanguity limit MEMORY SECONDS SERVER HOLD TESSERACT ARGUMENTS...`: the program starts itself
//! again, puts the limits on itself and becomes Tesseract, so that they hold from Tesseract's first instruction. The
//! picture goes to its standard input and its answer comes from its standard output: nothing decrypted is written to
//! disk. All it is given besides is a folder of its own with a link to each language's file.
//!
//! A Tesseract built with libarchive is used with the built-in English alone.

use std::collections::BTreeMap;
use std::ffi::{OsStr, OsString};
use std::fs::{DirBuilder, Permissions};
use std::io::{self, ErrorKind, Read, Write};
use std::net::Shutdown;
use std::os::fd::OwnedFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant, SystemTime};

use records::wall::child::{only_its_own, start_and_write_nothing};
use rustix::fs::{Access, access};
use rustix::process::{
    Pid, Resource, Rlimit, Signal, WaitId, WaitIdOptions, WaitIdStatus, getppid, getrlimit,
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
/// What a run's folder is named, before its random part
pub(super) const FOLDER_PREFIX: &str = "sanguity-ocr-";
/// The words `limit` takes for [`Limits::held`]
const HELD: &str = "held";
const FREE: &str = "free";

/// A program as it was found: its path, size and time
type Stamp = (PathBuf, u64, Option<SystemTime>);

/// Whether each program asked is built with libarchive
static LIBARCHIVE: Mutex<BTreeMap<Stamp, bool>> = Mutex::new(BTreeMap::new());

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
    /// Whether it may start no process, write no byte into a file and gain no rights. Only a test's stand-in, a script
    /// that does those, is run otherwise
    pub held: bool,
}

/// 0.4.2's 1,536 MB, two minutes and 8 MB; and held
impl Default for Limits {
    fn default() -> Limits {
        Limits {
            memory: 1536 << 20,
            processor: 120,
            time: Duration::from_secs(120),
            answer: 8 << 20,
            held: true,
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
    /// Tesseract failed: on the picture, on a language, for want of memory
    Unreadable,
    /// Tesseract couldn't be run: it says nothing of the page, which may be tried again
    NotRun,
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
        let links = self.links(self.used(languages, turn)?);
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
        self.text_with(page, &self.links(self.used(languages, turn)?), turn)
    }

    /// Those of `languages` that are read with: where added ones aren't taken, English alone
    fn used<'c>(&self, languages: &'c [Code], turn: &Turn<'_>) -> Result<&'c [Code], Failed> {
        const ENGLISH: &[Code] = &[Code::ENGLISH];
        let english = languages.iter().all(|code| *code == Code::ENGLISH);
        Ok(if english || self.takes_added(turn)? {
            languages
        } else {
            ENGLISH
        })
    }

    /// Whether languages an admin added are used with this program: not with one built with libarchive. It is asked its
    /// version once, until its file changes
    pub fn takes_added(&self, turn: &Turn<'_>) -> Result<bool, Failed> {
        let about = std::fs::metadata(&self.program).map_err(|_| Failed::NotRun)?;
        let stamp = (self.program.clone(), about.len(), about.modified().ok()); // weakened: a file with no time is held to its size
        let asked = || LIBARCHIVE.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(&built) = asked().get(&stamp) {
            return Ok(!built);
        }
        let turn = self.bounded(turn)?;
        let mut command = self.limited();
        command.arg("--version");
        // Tesseract 4 writes it where it writes its errors
        let said = self
            .hear_from(command, &[], true, Asked::Text, &turn)
            .map_err(|failed| match failed {
                Failed::Unreadable => Failed::NotRun,
                other => other,
            })?;
        let built = String::from_utf8_lossy(&said).contains("libarchive");
        asked().insert(stamp, built);
        Ok(!built)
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
        let mut command = self.limited();
        command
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
        command.current_dir(folder);
        command
    }

    /// `sanguity limit` up to the program it becomes: a group of its own, and an environment of its own
    fn limited(&self) -> Command {
        let mut command = Command::new(&self.places.own);
        command
            .arg("limit")
            .arg(self.limits.memory.to_string())
            .arg(self.limits.processor.to_string())
            .arg(std::process::id().to_string())
            .arg(if self.limits.held { HELD } else { FREE })
            .arg(&self.program);
        // one core (it's a background job), the C locale it wants for its numbers, and nothing else of ours
        let path = self.places.path.as_deref();
        command
            .env_clear()
            .env("PATH", path.unwrap_or(OsStr::new("/usr/bin:/bin")))
            .env("OMP_THREAD_LIMIT", "1")
            .env("LC_ALL", "C")
            .stderr(Stdio::null())
            .process_group(0);
        command
    }

    /// The turn of one run: its own time, and no more than the caller has
    fn bounded<'a>(&self, turn: &Turn<'a>) -> Result<Turn<'a>, Failed> {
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
        Ok(turn)
    }

    /// Tesseract's answer to one page: all of it where the words' places are asked for, else what is kept of it
    fn run(
        &self,
        page: &Page<'_>,
        languages: &[(&Code, PathBuf)],
        asked: Asked,
        turn: &Turn<'_>,
    ) -> Result<Vec<u8>, Failed> {
        let turn = self.bounded(turn)?;
        let folder =
            Folder::with(&self.places.temporary, languages).map_err(|_| Failed::NoFolder)?;
        let command = self.command(page, languages, &folder.0, asked);
        self.hear_from(command, page.image(), false, asked, &turn)
    }

    /// Runs `command`, gives it `given_in`, and hears it out; `errors` takes what it says of errors too
    fn hear_from(
        &self,
        command: Command,
        given_in: &[u8],
        errors: bool,
        asked: Asked,
        turn: &Turn<'_>,
    ) -> Result<Vec<u8>, Failed> {
        let (input, given) = UnixStream::pair().map_err(|_| Failed::NotRun)?;
        let over = AtomicBool::new(false);
        std::thread::scope(|scope| {
            // dropped as this ends, however it ends: the program is gone by then, and the thread that feeds it goes
            let mut running = Running::start(command, given, &input, errors, &over)
                .map_err(|_| Failed::NotRun)?;
            std::thread::Builder::new()
                .name("sanguity-ocr-feed".to_owned())
                .spawn_scoped(scope, || feed(&input, given_in, &over))
                .map_err(|_| Failed::NotRun)?;
            self.hear(&mut running, asked, turn)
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
        } else if matches!(status.exit_status(), Some(126 | 127)) {
            // `limit` ran nothing, or the program couldn't be loaded
            Err(Failed::NotRun)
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
        let name = format!("{FOLDER_PREFIX}{:016x}", u64::from_ne_bytes(random));
        let path = temporary.join(name);
        DirBuilder::new().mode(0o700).create(&path)?;
        // made first, so that it goes where its mode can't be set
        let folder = Folder(path);
        // some file systems don't take the mode at creation
        std::fs::set_permissions(&folder.0, Permissions::from_mode(0o700))?;
        Ok(folder)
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
        errors: bool,
        over: &'a AtomicBool,
    ) -> io::Result<Running<'a>> {
        let (output, answers) = UnixStream::pair()?;
        output.set_read_timeout(Some(TICK))?;
        input.set_write_timeout(Some(TICK))?;
        if errors {
            command.stderr(Stdio::from(OwnedFd::from(answers.try_clone()?)));
        }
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

/// `sanguity limit MEMORY SECONDS SERVER HOLD PROGRAM ARGUMENTS...`: puts the limits on itself, then becomes the
/// program. SERVER is the process that starts it, and HOLD is "held" or "free" ([`Limits::held`]). Nothing is run where a
/// limit can't be set, where more is open than the first three descriptors, or where SERVER isn't what started it.
///
/// A core limit of 1 byte, not 0: where the kernel hands a dump to a program, 0 doesn't keep it from doing so, and 1
/// does. A hard limit that is lower already, 0, can't be raised, and stays. So a dump is also told to hold no memory
/// (`coredump_filter`), where that can be written; where it can't, the program runs all the same
pub fn limit(arguments: &[OsString]) -> ExitCode {
    // asked before anything is opened
    let alone = only_its_own();
    let count = |text: &OsString| text.to_str()?.parse::<u64>().ok(); // weakened: None is refused, below
    // 126 throughout: nothing was run, which says nothing of the page
    let [memory, seconds, server, hold, program, rest @ ..] = arguments else {
        return ExitCode::from(126);
    };
    let (Some(memory), Some(seconds), Some(server)) =
        (count(memory), count(seconds), count(server))
    else {
        return ExitCode::from(126);
    };
    let hold = match hold.to_str() {
        Some(HELD) => true,
        Some(FREE) => false,
        _ => return ExitCode::from(126),
    };
    let mut command = Command::new(program);
    command.args(rest);
    if nice(NICE).is_err() {
        // it runs all the same, as 0.4.2's does where there is no `nice`
    }
    // it ends with the server, which is still there once that is asked; then the limits, the memory's last, as what is
    // done after it has that much alone.
    // At its seconds of processor time it is ended by a signal of its own, which says why, and a second later in any case
    // it stays as this process becomes the program
    if std::fs::write("/proc/self/coredump_filter", "0").is_err() {
        // it runs all the same
    }
    let started_by = |parent: Pid| u64::try_from(parent.as_raw_nonzero().get()) == Ok(server);
    let held = alone
        && set_parent_process_death_signal(Some(Signal::KILL)).is_ok()
        && getppid().is_some_and(started_by)
        && set(Resource::Core, 1, 1)
        && set(Resource::Cpu, seconds, seconds.saturating_add(1))
        && (!hold || start_and_write_nothing())
        && set(Resource::As, memory, memory);
    if !held {
        return ExitCode::from(126);
    }
    // it comes back only where it couldn't become the program, and there is no one to tell why
    drop(command.exec());
    ExitCode::from(127)
}
