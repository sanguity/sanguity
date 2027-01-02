//! Stand-ins for what a caller gives a desk

use std::cell::Cell;
use std::io::Read;
use std::ops::ControlFlow;
use std::sync::Mutex;
use std::time::Duration;

use actions::done::JobId;
use actions::{Ears, Given, Heard, Helper};
use records::import::{Budget, Limits, Scan};
use records::read::zip::{Archive, ZipError};
use records::wall::{
    Answer, Job, Look, Looked, Message, Piece, Rewritten, Sent, Unpack, WallError,
};

/// A helper that reads nothing
pub struct Refusing;

impl Helper for Refusing {
    fn read(
        &self,
        _job: &Job,
        _files: &[Given],
        _on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Err(WallError::Refused)
    }

    fn scan(&self, _file: Given, _ext: &str) -> Result<Scan, WallError> {
        Err(WallError::Refused)
    }

    fn unpack(
        &self,
        _zip: Given,
        _rules: &Unpack,
        _within: Duration,
        _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Err(WallError::Refused)
    }

    fn without_cycle(
        &self,
        _xml: Given,
        _tracking: bool,
        _within: Duration,
        _on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Err(WallError::Refused)
    }

    fn look(&self, _files: &[Given], _ask: Look) -> Result<Looked, WallError> {
        Err(WallError::Refused)
    }

    fn stop(&self, _job: JobId) -> bool {
        false
    }
}

/// Keeps what it was told
#[derive(Default)]
pub struct Listening(pub Mutex<Vec<Heard>>);

impl Ears for Listening {
    fn heard(&self, what: Heard) {
        if let Ok(mut heard) = self.0.lock() {
            heard.push(what);
        }
    }
}

thread_local! {
    /// The most entries a zip may list, where a test lowers it: the reader's own limit, which no rule of an upload's sets
    pub static MOST_ENTRIES: Cell<Option<u64>> = const { Cell::new(None) };
}

/// How [`Unzipping`] doesn't keep to its rules
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Lie {
    /// One file more than the upload can take
    TooMany,
    /// A file a byte over the most of one
    TooLong,
    /// Files within the most of one whose total is over what the upload can take
    TooMuch,
    /// A name outside the zip's folder
    Outside,
    /// A name no upload takes
    Unclean,
    /// Bytes of a file that never began
    NoStart,
    /// One file of more than a zip of this size may unpack to
    TooFar,
    /// A copy longer than the export it is of
    Longer,
    /// Half of the export as its copy, and no record said to be left out
    Shorter,
    /// The whole export as its copy, and a record said to be left out
    Same,
    /// Nothing but word that it is waiting, until told to stop
    Waits,
}

/// What a test does while a zip is unpacked
pub type Meanwhile = Box<dyn FnMut() + Send>;

/// A helper that unpacks zips and copies exports as the real one does, in the test's own process
#[derive(Default)]
pub struct Unzipping {
    pub lie: Option<Lie>,
    /// What is returned in place of doing anything
    pub fails: Option<WallError>,
    /// Run once, before the first file is sent
    pub meanwhile: Mutex<Option<Meanwhile>>,
    /// Run after each thing sent
    pub watch: Mutex<Option<Meanwhile>>,
    /// The time each job was given
    pub within: Mutex<Vec<Duration>>,
}

fn whole(file: &Given) -> Result<Vec<u8>, WallError> {
    let mut all = Vec::new();
    let mut from = file.open().map_err(|_| WallError::Refused)?;
    from.read_to_end(&mut all).map_err(|_| WallError::Refused)?;
    Ok(all)
}

impl Unzipping {
    fn given(&self, within: Duration) {
        if let Ok(mut given) = self.within.lock() {
            given.push(within);
        }
    }

    fn send(
        &self,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
        sent: Sent,
    ) -> Result<(), WallError> {
        let after = on(sent);
        if let Ok(mut watch) = self.watch.lock()
            && let Some(watch) = watch.as_mut()
        {
            watch();
        }
        match after {
            ControlFlow::Continue(()) => Ok(()),
            ControlFlow::Break(()) => Err(WallError::Stopped),
        }
    }

    fn lie(
        &self,
        lie: Lie,
        rules: &Unpack,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        let into = &rules.into;
        let bytes = |n: u64| vec![b'x'; usize::try_from(n).unwrap_or(0)];
        // it goes on whatever it is told
        let mut told = |sent| {
            on(sent).is_break();
        };
        let mut file = |name: String, starts: bool, held: Vec<u8>| {
            if starts {
                told(Sent::Piece(Piece {
                    name: name.clone(),
                    starts: true,
                    bytes: Vec::new(),
                }));
            }
            told(Sent::Piece(Piece {
                name,
                starts: false,
                bytes: held,
            }));
        };
        match lie {
            Lie::TooMany => {
                for n in 0..=rules.most_files {
                    file(format!("{into}{n}.txt"), true, bytes(1));
                }
            }
            Lie::TooLong => file(format!("{into}a.txt"), true, bytes(rules.most_file + 1)),
            Lie::TooMuch => {
                let each = rules.most_file;
                for n in 0..=rules.most_bytes / each.max(1) {
                    file(format!("{into}{n}.txt"), true, bytes(each));
                }
            }
            Lie::Outside => file("elsewhere.txt".to_owned(), true, bytes(1)),
            Lie::Unclean => file(format!("{into}../a.txt"), true, bytes(1)),
            Lie::NoStart => file(format!("{into}a.txt"), false, bytes(1)),
            Lie::TooFar => file(format!("{into}a.txt"), true, bytes(3 << 20)),
            Lie::Waits => {
                for _ in 0..50 {
                    self.send(on, Sent::Waiting)?;
                }
            }
            Lie::Longer | Lie::Shorter | Lie::Same => {}
        }
        Ok(())
    }
}

impl Helper for Unzipping {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Refusing.read(job, files, on)
    }

    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError> {
        Refusing.scan(file, ext)
    }

    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        self.given(within);
        let meanwhile = self.meanwhile.lock().ok().and_then(|mut held| held.take());
        if let Some(mut meanwhile) = meanwhile {
            meanwhile();
        }
        if let Some(error) = &self.fails {
            return Err(error.clone());
        }
        if let Some(lie) = self.lie {
            return self.lie(lie, rules, on);
        }
        if let Some(most) = MOST_ENTRIES.get() {
            let mut limits = Limits::of(rules.edition).zip;
            limits.entries = most;
            let mut budget = Budget::new(Limits::of(rules.edition));
            if let Err(ZipError::ListsTooMuch) = Archive::open(&*zip, &limits, &mut budget) {
                let named = &rules.name;
                return Err(WallError::TooBig(format!(
                    "{named} lists far more files than an upload can hold, so it was refused."
                )));
            }
        }
        records::wall::unpack(
            &*zip,
            rules,
            &mut |piece| match self.send(on, Sent::Piece(piece)) {
                Ok(()) => ControlFlow::Continue(()),
                Err(_) => ControlFlow::Break(()),
            },
        )
    }

    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        self.given(within);
        if let Some(error) = &self.fails {
            return Err(error.clone());
        }
        if self.lie == Some(Lie::Waits) {
            for _ in 0..50 {
                self.send(on, Sent::Waiting)?;
            }
        }
        let text = String::from_utf8(whole(&xml)?).map_err(|_| WallError::Refused)?;
        if self.lie == Some(Lie::Longer) {
            // it goes on whatever it is told
            on(Sent::Copy(text.clone().into_bytes())).is_break();
            on(Sent::Copy(b"more".to_vec())).is_break();
            return Ok(Rewritten { dropped: 1 });
        }
        if let Some(lie @ (Lie::Shorter | Lie::Same)) = self.lie {
            let half = lie == Lie::Shorter;
            let end = if half { text.len() / 2 } else { text.len() };
            let copy = text.as_bytes().get(..end).unwrap_or_default();
            self.send(on, Sent::Copy(copy.to_vec()))?;
            return Ok(Rewritten {
                dropped: u64::from(!half),
            });
        }
        let mut dropped = 0;
        for line in text.split_inclusive('\n') {
            if line.contains("SexualActivity") || (!tracking && line.contains("Menstrual")) {
                dropped += 1;
            } else {
                self.send(on, Sent::Copy(line.as_bytes().to_vec()))?;
            }
        }
        Ok(Rewritten { dropped })
    }

    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError> {
        Refusing.look(files, ask)
    }

    fn stop(&self, job: JobId) -> bool {
        Refusing.stop(job)
    }
}
