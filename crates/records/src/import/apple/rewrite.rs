//! An export written again without some of its records

use std::cell::Cell;
use std::io::{self, Write};

use pycompat::text::is_space;

use super::AppleRefusal;
use super::stream::{Guarded, refuse, stopped};
use crate::import::{Budget, Open, Stop};
use crate::read::xml::{Attrs, Doctype, Event, Reader, Rules, XmlError};

/// This much of the file at most is kept back: a token, a record left out, blank text before one
const UNWRITTEN: u64 = 8 * 1024 * 1024;
/// What is ready is written this much at a time
const BLOCK: u64 = 64 * 1024;

/// Why an export wasn't written again
#[derive(Debug)]
pub enum RewriteError {
    /// The export itself: refused, or it can't be read
    Stop(Stop),
    /// The copy couldn't be written: its kind says whether there is no room, or no quota left
    Write(io::Error),
}

impl From<Stop> for RewriteError {
    fn from(stop: Stop) -> RewriteError {
        RewriteError::Stop(stop)
    }
}

/// The bytes the reader has taken that are not yet dealt with
#[derive(Default)]
struct Kept {
    bytes: Vec<u8>,
    /// The place in the file of the first of them
    at: u64,
    /// Up to here the file is written or left out
    done: u64,
}

/// Keeps what is read through it, until more waits than a token under [`UNWRITTEN`] and the reading ahead take
struct Keeping<'a, R> {
    from: R,
    kept: &'a Cell<Kept>,
    long: &'a Cell<bool>,
}

impl<R: io::Read> io::Read for Keeping<'_, R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = self.from.read(buf)?;
        let mut kept = self.kept.take();
        kept.bytes
            .extend_from_slice(buf.get(..n).unwrap_or_default());
        let long = kept.end().saturating_sub(kept.done) > 2 * UNWRITTEN + 2 * BLOCK;
        self.kept.set(kept);
        if long {
            self.long.set(true);
            return Err(io::Error::other("stopped"));
        }
        Ok(n)
    }
}

impl Kept {
    /// The place after the last byte
    fn end(&self) -> u64 {
        self.at
            .saturating_add(u64::try_from(self.bytes.len()).unwrap_or(u64::MAX))
    }

    fn index(&self, place: u64) -> usize {
        usize::try_from(place.saturating_sub(self.at))
            .map_or(self.bytes.len(), |i| i.min(self.bytes.len()))
    }

    /// Writes what stands before a place and isn't yet written
    fn write_to(&mut self, place: u64, w: &mut dyn Write) -> Result<(), RewriteError> {
        let some = self
            .bytes
            .get(self.index(self.done)..self.index(place))
            .unwrap_or_default();
        w.write_all(some).map_err(RewriteError::Write)?;
        self.pass_to(place);
        Ok(())
    }

    /// Is done with the bytes before a place, and lets go of them once they are much: each byte is then moved a bounded
    /// number of times
    fn pass_to(&mut self, place: u64) {
        self.done = place;
        let n = self.index(place);
        let passed = u64::try_from(n).unwrap_or(u64::MAX);
        if passed >= BLOCK && n >= self.bytes.len() / 2 {
            self.bytes.drain(..n);
            self.at = self.at.saturating_add(passed);
        }
    }
}

/// What the copy needs of an event
enum Seen {
    /// An element begins at `at`; `gone` where it is a record to leave out
    Start {
        at: u64,
        gone: bool,
    },
    /// Text at `at`, all of it blank or not
    Text {
        at: u64,
        blank: bool,
    },
    End,
}

/// Where the copy stands
#[derive(Default)]
struct Copy {
    /// Up to here the file may be written
    ready: u64,
    /// Where the blank text begins that may stand just before here, and so go with a record
    gap: Option<u64>,
    /// Where the record being left out begins
    cut: Option<u64>,
    depth: u32,
    left_out: u64,
}

impl Copy {
    /// Takes an event, after which the reader stands at `here`. Markup that is no element is a text that isn't blank,
    /// so it parts the events on its two sides.
    fn take(
        &mut self,
        seen: &Seen,
        here: u64,
        kept: &mut Kept,
        w: &mut dyn Write,
    ) -> Result<(), RewriteError> {
        match *seen {
            Seen::Start { at, gone } => {
                self.depth = self.depth.saturating_add(1);
                let gap = self.gap.take();
                if gone {
                    let begin = gap.unwrap_or(at);
                    kept.write_to(begin, w)?;
                    self.cut = Some(begin);
                }
            }
            Seen::End => {
                if self.cut.is_some() && self.depth == 2 {
                    self.cut = None;
                    self.left_out += 1;
                    kept.pass_to(here);
                }
                self.depth = self.depth.saturating_sub(1);
            }
            Seen::Text { at, blank } => self.gap = blank.then(|| self.gap.unwrap_or(at)),
        }
        self.ready = self.cut.or(self.gap).unwrap_or(here);
        if self.cut.is_none() && self.ready.saturating_sub(kept.done) >= BLOCK {
            kept.write_to(self.ready, w)?;
        }
        Ok(())
    }

    /// Refuses what is kept back once it is more than [`UNWRITTEN`]
    fn bounded(&self, here: u64) -> Result<(), Stop> {
        if here.saturating_sub(self.ready) > UNWRITTEN {
            return Err(refuse(AppleRefusal::TooLongToRewrite));
        }
        Ok(())
    }
}

/// Writes the export `r` to `w` without the records `drop` picks by their attributes, and says how many those are. A
/// record is a `<Record>` that is a child of the root; it goes with what it holds and the blank text before it. Every
/// other byte is written as it is. After an error, what was written is no copy.
pub fn without(
    r: &dyn Open,
    w: &mut dyn Write,
    drop: &dyn Fn(&Attrs) -> bool,
    b: &mut Budget,
) -> Result<u64, RewriteError> {
    let (broke, long, kept) = (
        Cell::new(None),
        Cell::new(false),
        Cell::new(Kept::default()),
    );
    let keeping = Keeping {
        from: Guarded::new(r.open().map_err(|_| Stop::Unreadable)?, &broke),
        kept: &kept,
        long: &long,
    };
    let rules = Rules::new(Doctype::SubsetWithoutEntities, b.limits().xml);
    let mut reader = Reader::new(keeping, rules)
        .names_as_written()
        .watching("Record");
    // whether the run of text being read has held more than blanks
    let mut mixed = false;
    let mut copy = Copy::default();
    // what the reader holds and what is kept of the file
    let mut held = 0;
    let got = loop {
        let bytes = kept.take();
        let now = reader.held() + bytes.bytes.capacity();
        kept.set(bytes);
        if now > held {
            if let Err(stop) = b.hold(now - held) {
                break Err(stop.into());
            }
        } else {
            b.release(held - now);
        }
        held = now;
        let after_text = std::mem::take(&mut mixed);
        let seen = match reader.next() {
            Ok(Some(Event::Start { name, attrs, at })) => Seen::Start {
                at,
                gone: copy.depth == 1 && name.qualified() == "Record" && drop(&attrs),
            },
            Ok(Some(Event::Text { text, at })) => {
                // an empty text is markup; only blanks among the root's children, outside a CDATA section, go with a record
                let space = !text.is_empty() && text.chars().all(is_space);
                // a line end begins a piece of its own, however the text before it was cut
                let after_text = after_text && &*text != "\n";
                let blank = space && !after_text && copy.depth == 1 && !reader.in_cdata();
                mixed = reader.goes_on() && (after_text || !space);
                Seen::Text { at, blank }
            }
            Ok(Some(Event::End { .. })) => Seen::End,
            Ok(None) => break Ok(()),
            Err(XmlError::Io) if long.get() => {
                break Err(refuse(AppleRefusal::TooLongToRewrite).into());
            }
            Err(e) => break Err(stopped(e, broke.get()).into()),
        };
        if reader.attributes_declared() {
            break Err(refuse(AppleRefusal::AttributesDeclared).into());
        }
        let here = reader.offset();
        let mut bytes = kept.take();
        let taken = copy
            .bounded(here)
            .map_err(RewriteError::from)
            .and_then(|()| copy.take(&seen, here, &mut bytes, w));
        kept.set(bytes);
        if let Err(stop) = taken {
            break Err(stop);
        }
    };
    b.release(held);
    got?;
    // what stands after the last event
    let mut bytes = kept.take();
    let end = bytes.end();
    copy.bounded(end)?;
    bytes.write_to(end, w)?;
    w.flush().map_err(RewriteError::Write)?;
    Ok(copy.left_out)
}
