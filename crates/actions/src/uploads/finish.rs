//! Finishing an upload: its zips are unpacked, its exports of Apple Health written again without what isn't kept, the
//! whole is checked, and it is ready

use std::collections::{HashMap, HashSet};
use std::ops::ControlFlow;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

use pycompat::json::{self, Int, Object, Options, Style, Value};
use pycompat::text::lower;
use records::Edition;
use records::import::said::is_direction;
use records::import::{Open, OpenError};
use records::read::zip::{PathRefusal, upload_path};
use records::wall::{Sent, Unpack, WallError, told};
use store::activity::Action;
use store::error::StoreError;
use store::rows::ProfileId;
use store::rows::install::{settings, uploads};
use store::rows::people::Role;
use store::sealed::KeptAscii;
use store::tx::{Read, Write};
use vault::error::VaultError;
use zeroize::{Zeroize, Zeroizing};

use super::room::{Coming, slack};
use super::sealed::{SealedFile, SealedJob};
use super::{
    DISCARDED, Held, READY, Sealing, UploadId, UploadInfo, UploadLimits, clash, clashes, column,
    count, delete_files, folder, own, pending, private, receiving, refused, remove_folder, size,
    told_of, too_many, total_too_big,
};
use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind};
use crate::gate::{self, Need, log};
use crate::helper::Given;

const NOT_UNPACKED: &str = "There isn't room in the data folder to unpack this upload. Nothing was saved: free some \
                            space there, then finish the upload again.";
const NO_EXPORT: &[u8] = b"Sanguity export";
/// How much of an `.xml` file is looked at for what kind it is
const HEAD: usize = 1 << 20;
const MIB: u64 = 1024 * 1024;
/// The most zips, and the most Apple Health exports, one upload is finished with
const MOST_ZIPS: usize = 100;
const MOST_EXPORTS: u32 = 20;
/// How long a reader may go on waiting before it is asked again whether it still has anyone to read for
const ASK_EVERY: Duration = Duration::from_secs(2);
/// The most of a reader's words that are told
const MOST_SAID: usize = 500;

/// A file as a ready upload's manifest lists it
struct Entry {
    /// Its name on disk
    file: String,
    /// Its path in the upload
    path: String,
    bytes: u64,
    /// The zip it was unpacked from
    zip: Option<String>,
}

impl Entry {
    fn value(&self) -> Value {
        let text = |text: &str| Value::Str(text.to_owned());
        let mut listed = vec![
            ("f", text(&self.file)),
            ("p", text(&self.path)),
            ("n", Value::Int(Int::Small(column(self.bytes)))),
        ];
        if let Some(zip) = &self.zip {
            listed.push(("z", text(zip)));
        }
        Value::Object(listed.into_iter().collect())
    }
}

/// What the finish is of: who asked, and which upload
struct Of<'a> {
    d: &'a Desk,
    c: &'a Call<'a>,
    p: ProfileId,
    up: UploadId,
    limits: UploadLimits,
    /// When the time this finishing has is up
    until: Instant,
    /// What the activity line says beside the upload; None where there is no line
    line: Option<&'a Object>,
}

/// A file as it was sent
struct SentFile {
    rowid: i64,
    entry: Entry,
}

/// How cycle tracking stands: whether records of it are kept, whether the setting that says so can't be read, and what
/// tells one standing from another: the latest deletion asked for, what it covers, and when tracking was last turned
#[derive(PartialEq)]
struct Tracking {
    on: bool,
    unread: bool,
    purge: Value,
    changed: Value,
    /// The last upload a deletion covers, or else the instant it was asked
    upto: Option<i64>,
    at: Option<i64>,
}

impl Tracking {
    fn plain(on: bool, unread: bool) -> Tracking {
        Tracking {
            on,
            unread,
            purge: Value::Null,
            changed: Value::Null,
            upto: None,
            at: None,
        }
    }

    /// Whether the upload `up`, begun at `created`, keeps its cycle records: a deletion reaches what was begun before it
    fn keeps(&self, up: UploadId, created: i64) -> bool {
        let covered = match self.upto {
            Some(upto) => up.0 <= upto,
            None => self.at.is_some_and(|at| created <= at),
        };
        self.on && !(json::truthy(&self.purge) && covered)
    }
}

fn tracking(r: &Read<'_>, p: ProfileId) -> Result<Tracking, ActionError> {
    let untold = || Tracking::plain(true, true);
    let mut unread = false;
    for row in settings::of_profile(r, p)? {
        let Ok(row) = row else {
            unread = true;
            continue;
        };
        if row.key != "_cycle" {
            continue;
        }
        let text = match &row.sealed {
            Some(sealed) => r.open(sealed).ok(), // weakened: one that doesn't open can't be told
            None => row.value,
        };
        let options = Options {
            max_depth: 8,
            keep_decimals: false,
        };
        let read = text.and_then(|text| json::read(&text, &options).ok()); // weakened: as above
        let Some(Value::Object(mut set)) = read.map(|read| read.value) else {
            return Ok(untold());
        };
        let number = |value: Option<&Value>| match value {
            Some(Value::Int(Int::Small(n))) => Some(*n),
            _ => None,
        };
        let upto = match set.get("purge_upto") {
            Some(Value::Array(upto)) if upto.len() == 3 => number(upto.first()),
            _ => None,
        };
        return Ok(Tracking {
            on: set.get("on").is_some_and(json::truthy),
            unread: false,
            upto,
            at: number(set.get("purge_at")),
            purge: set.remove("purge").unwrap_or(Value::Null),
            changed: set.remove("changed").unwrap_or(Value::Null),
        });
    }
    Ok(if unread {
        untold()
    } else {
        Tracking::plain(false, false)
    })
}

/// The files sent so far
fn sent(r: &Read<'_>, p: ProfileId, up: UploadId) -> Result<Vec<SentFile>, ActionError> {
    pending(r, p, up)?
        .into_iter()
        .map(|file| {
            let path = r.open(&file.path).map_err(|_| ActionError::Unreadable)?;
            Ok(SentFile {
                rowid: file.rowid,
                entry: Entry {
                    file: file.file,
                    path,
                    bytes: count(file.bytes),
                    zip: None,
                },
            })
        })
        .collect()
}

/// The holder of one file that is read by itself
fn job(d: &Desk) -> Arc<SealedJob> {
    SealedJob::new(d.store().shared_keys())
}

/// The first `most` bytes of an opened file
fn start_of(file: &SealedFile, most: usize) -> Result<Zeroizing<Vec<u8>>, OpenError> {
    let most = usize::try_from(file.size()?).map_or(most, |size| size.min(most));
    let mut found = Zeroizing::new(vec![0; most]);
    let count = file.read_at(0, &mut found)?;
    found.truncate(count);
    Ok(found)
}

/// The first `most` bytes of what the sealed file at `path`, of `bytes`, holds
fn head(d: &Desk, path: &Path, bytes: u64, most: usize) -> Result<Zeroizing<Vec<u8>>, ActionError> {
    let file = SealedFile::open(&job(d), path, bytes)?;
    start_of(&file, most).map_err(|_| StoreError::from(VaultError::Damaged).into())
}

/// A reader's words as they are told: short, and with nothing that moves or hides text
fn plain_words(words: &str) -> String {
    let kept = words
        .chars()
        .filter(|&c| !c.is_control() && !is_direction(c));
    kept.take(MOST_SAID).collect()
}

/// A helper's failing in the words it is answered with
fn helper_said(edition: Edition, zip: &str, error: &WallError) -> ActionError {
    let kind = match error {
        WallError::Said(_) => Kind::Wrong,
        WallError::TooBig(_) => Kind::TooBig,
        WallError::Refused | WallError::Late => Kind::Unprocessable,
        WallError::Busy { .. } | WallError::GaveWay => Kind::Busy,
        WallError::Stopped => Kind::Conflict,
        WallError::Crashed { .. } => {
            let zip = told(zip, edition);
            return refused(
                Kind::Unprocessable,
                format!(
                    "{zip} can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved."
                ),
            );
        }
    };
    refused(kind, plain_words(&error.said(edition)))
}

/// The room asked for beforehand isn't there: the upload stays as it is
fn no_room_to_finish(edition: Edition) -> ActionError {
    let words = match edition {
        Edition::Server => {
            "There isn't room in the data folder to finish this upload. Nothing was saved: free some space there, then \
             finish the upload again."
        }
        Edition::Phone => {
            "There isn't enough space on this phone to finish this upload. Nothing was saved. Free some space, then \
             add it again."
        }
    };
    refused(Kind::NoRoom, words)
}

/// No room to unpack into, `written` bytes of it having been
fn unpack_full(d: &Desk, written: u64) -> ActionError {
    let words = match d.edition {
        Edition::Server => NOT_UNPACKED.to_owned(),
        // how much it needs in all nobody knows yet: more than what has been written and what is free
        Edition::Phone => {
            let free = d.room().map_or(0, |space| space.free);
            let need = size(written.saturating_add(free));
            format!(
                "There isn't enough space on this phone to unpack this: it needs more than {need} free. Nothing was \
                 saved. Free some space, then add it again."
            )
        }
    };
    refused(Kind::NoRoom, words)
}

/// [`unpack_full`] where the store failed for want of room
fn unwritten(d: &Desk, error: StoreError, written: u64) -> ActionError {
    if error.is_full() {
        unpack_full(d, written)
    } else {
        error.into()
    }
}

/// A zip being unpacked: what the helper sends is held to its rules as it comes
struct Unpacking<'a, 'd> {
    of: &'a Of<'a>,
    rules: &'a Unpack,
    zip_bytes: u64,
    current: Option<(String, Sealing)>,
    files: u64,
    bytes: u64,
    done: Vec<(Entry, Held)>,
    coming: &'a mut Coming<'d>,
    /// When the reader was last asked whether it still has anyone to read for
    asked: Instant,
}

impl Unpacking<'_, '_> {
    /// The file being written is whole
    fn close(&mut self) -> Result<(), ActionError> {
        if let Some((path, to)) = self.current.take() {
            let held = to
                .finish()
                .map_err(|error| unwritten(self.of.d, error, self.bytes))?;
            let entry = Entry {
                file: held.name.clone(),
                path,
                bytes: held.size,
                zip: Some(self.rules.name.clone()),
            };
            self.done.push((entry, held));
        }
        Ok(())
    }

    fn take(&mut self, sent: Sent) -> Result<(), ActionError> {
        let edition = self.of.d.edition;
        let over = || helper_said(edition, &self.rules.name, &WallError::Refused);
        self.of.in_time()?;
        let mut piece = match sent {
            Sent::Waiting => {
                let gone = !folder(self.of.d, self.of.p, self.of.up).exists();
                if gone || self.asked.elapsed() >= ASK_EVERY {
                    self.asked = Instant::now();
                    self.of.still()?;
                }
                return Ok(());
            }
            Sent::Piece(piece) => piece,
            Sent::Copy(_) => return Err(over()),
        };
        if piece.starts {
            self.of.still()?;
            self.asked = Instant::now();
            self.close()?;
            self.files = self.files.saturating_add(1);
            let taken = upload_path(&piece.name).is_ok_and(|path| path == piece.name);
            if !taken
                || !piece.name.starts_with(&within_of(&self.rules.into))
                || !piece.bytes.is_empty()
                || self.files > self.rules.most_files
            {
                return Err(helper_said(edition, &self.rules.name, &WallError::Refused));
            }
            let to = Sealing::new(self.of.d, self.of.p, self.of.up)
                .map_err(|error| unwritten(self.of.d, error, self.bytes))?;
            self.current = Some((piece.name, to));
            return Ok(());
        }
        let more = u64::try_from(piece.bytes.len()).unwrap_or(u64::MAX);
        // what a zip of this size may unpack to, small files aside
        let of_size = u64::from(self.rules.most_ratio)
            .saturating_mul(self.zip_bytes)
            .saturating_add(self.files.saturating_mul(MIB));
        self.bytes = self.bytes.saturating_add(more);
        let within = self.bytes <= self.rules.most_bytes.min(of_size);
        let most_file = self.rules.most_file;
        match &mut self.current {
            Some((path, to))
                if *path == piece.name && within && to.size.saturating_add(more) <= most_file =>
            {
                let (d, written) = (self.of.d, self.bytes);
                let put = match self.coming.take(more) {
                    Ok(true) => to
                        .put(&piece.bytes)
                        .map_err(|error| unwritten(d, error, written)),
                    Ok(false) => Err(unpack_full(d, written)),
                    Err(error) => Err(error.into()),
                };
                piece.bytes.zeroize();
                put
            }
            _ => Err(over()),
        }
    }
}

/// The folder a zip's files are in, as their cleaned names begin: "" for the top
fn within_of(into: &str) -> String {
    match upload_path(into) {
        Ok(folder) => format!("{folder}/"),
        Err(PathRefusal::NoName) => String::new(),
        // none of its files has a name that is taken
        Err(_) => into.to_owned(),
    }
}

impl Of<'_> {
    /// That the caller may still have it done, and that it is still to be done
    fn still(&self) -> Result<(), ActionError> {
        self.d.see(self.c, self.p, Role::Editor, |r| {
            receiving(r, self.p, self.up).map(drop)
        })
    }

    /// The time left to this finishing
    fn left(&self) -> Duration {
        self.until.saturating_duration_since(Instant::now())
    }

    fn late(&self) -> ActionError {
        let words = WallError::Late.said(self.d.edition);
        refused(Kind::Unprocessable, words)
    }

    fn in_time(&self) -> Result<(), ActionError> {
        if self.left().is_zero() {
            return Err(self.late());
        }
        Ok(())
    }

    /// The files of the zip sent as `zip`, sealed into the upload's folder
    fn unpack(
        &self,
        zip: &Entry,
        rules: &Unpack,
        coming: &mut Coming<'_>,
    ) -> Result<Vec<(Entry, Held)>, ActionError> {
        self.still()?;
        self.in_time()?;
        if slack(self.d)? == 0 {
            return Err(unpack_full(self.d, 0));
        }
        let path = folder(self.d, self.p, self.up).join(&zip.file);
        let file = Arc::new(SealedFile::open(&job(self.d), &path, zip.bytes)?);
        let mut to = Unpacking {
            of: self,
            rules,
            zip_bytes: zip.bytes,
            current: None,
            files: 0,
            bytes: 0,
            done: Vec::new(),
            coming,
            asked: Instant::now(),
        };
        // why this side said stop: it is what is told, whatever the helper then says
        let mut own = None;
        let ended = self
            .d
            .helper()
            .unpack(file, rules, self.left(), &mut |sent| {
                if own.is_none() {
                    own = to.take(sent).err();
                }
                match own {
                    Some(_) => ControlFlow::Break(()),
                    None => ControlFlow::Continue(()),
                }
            });
        if let Some(error) = own {
            return Err(error);
        }
        if ended.is_err() {
            self.in_time()?;
        }
        ended.map_err(|error| helper_said(self.d.edition, &rules.name, &error))?;
        to.close()?;
        Ok(to.done)
    }

    /// The Apple Health export `entry` written again without what isn't kept; `exports` counts those of this upload
    fn rewrite(
        &self,
        entry: &Entry,
        keeps: bool,
        exports: &mut u32,
    ) -> Result<Rewrite, ActionError> {
        if !lower(&entry.path).ends_with(".xml") {
            return Ok(Rewrite::Kept);
        }
        let path = folder(self.d, self.p, self.up).join(&entry.file);
        // one found damaged isn't kept, as it can't be written again
        let damaged = Ok(Rewrite::Failed("KeyError_"));
        let file = match SealedFile::open(&job(self.d), &path, entry.bytes) {
            Ok(file) => Arc::new(file),
            Err(StoreError::Vault(VaultError::Damaged)) => return damaged,
            Err(error) => return Err(error.into()),
        };
        let Ok(start) = start_of(&file, HEAD) else {
            return damaged;
        };
        if !start.windows(11).any(|at| at == b"<HealthData") {
            return Ok(Rewrite::Kept);
        }
        drop(start);
        *exports = exports.saturating_add(1);
        if *exports > MOST_EXPORTS {
            return Err(refused(
                Kind::TooBig,
                format!("An upload can hold at most {MOST_EXPORTS} Apple Health exports."),
            ));
        }
        self.still()?;
        self.in_time()?;
        if slack(self.d)? < entry.bytes {
            return Err(no_room_to_finish(self.d.edition));
        }
        let failed = |error: StoreError| match error {
            error if error.is_full() => Ok(Rewrite::Failed("OSError")),
            StoreError::Io(_) => Ok(Rewrite::Failed("OSError")),
            other => Err(ActionError::from(other)),
        };
        let mut to = match Sealing::new(self.d, self.p, self.up) {
            Ok(to) => to,
            Err(error) => return failed(error),
        };
        let mut own = None;
        let given: Given = Arc::clone(&file) as Given;
        let ended = self
            .d
            .helper()
            .without_cycle(given, keeps, self.left(), &mut |sent| {
                // one who is out, or an upload discarded meanwhile, ends it here
                if own.is_none() {
                    own = self.still().err().map(Err);
                }
                if own.is_none()
                    && let Sent::Copy(mut bytes) = sent
                {
                    let more = u64::try_from(bytes.len()).unwrap_or(u64::MAX);
                    // a copy with records left out is no longer than what it was made of
                    own = if to.size.saturating_add(more) > entry.bytes {
                        Some(Ok(Rewrite::Failed("Refused")))
                    } else {
                        to.put(&bytes).err().map(failed)
                    };
                    bytes.zeroize();
                }
                match own {
                    Some(_) => ControlFlow::Break(()),
                    None => ControlFlow::Continue(()),
                }
            });
        if let Some(own) = own {
            return own;
        }
        if file.damaged() {
            return damaged;
        }
        if ended.is_err() {
            self.in_time()?;
        }
        match ended {
            // what is said to be left out, and the copy's length, are to agree
            Ok(rewritten) if (rewritten.dropped == 0) != (to.size == entry.bytes) => {
                Ok(Rewrite::Failed("Refused"))
            }
            Ok(rewritten) if rewritten.dropped == 0 => Ok(Rewrite::Kept),
            Ok(_) => match to.finish() {
                Ok(held) => Ok(Rewrite::New(held)),
                Err(error) => failed(error),
            },
            // not one that can be read: where cycle records are kept, its import refuses it; where they aren't, it may
            // hold some, and isn't kept
            Err(WallError::Said(_)) if keeps => Ok(Rewrite::Kept),
            Err(WallError::Said(words)) => Ok(Rewrite::Unread(format!(
                "{}: {} The upload wasn't kept.",
                told(&entry.path, self.d.edition),
                plain_words(&words)
            ))),
            Err(WallError::Refused | WallError::Late | WallError::TooBig(_))
            | Err(WallError::Crashed { .. }) => Ok(Rewrite::Failed("Refused")),
            Err(error) => Err(helper_said(self.d.edition, &entry.path, &error)),
        }
    }
}

enum Rewrite {
    Kept,
    New(Held),
    Failed(&'static str),
    /// An export that couldn't be read and isn't to be kept, in the words it is refused with
    Unread(String),
}

/// What has been made of the files sent, before it is saved
#[derive(Default)]
struct Looked {
    /// The rows of the files looked at
    seen: HashSet<i64>,
    /// The files that stand for ones sent or unpacked, by the name of the file each stands for
    written: HashMap<String, Held>,
    failed: Vec<&'static str>,
    unread: Option<String>,
    exports: u32,
    /// The paths of the READMEs that say their folder is an export of Sanguity's
    readmes: HashSet<String>,
}

impl Looked {
    fn look(&mut self, of: &Of<'_>, entry: &Entry, keeps: bool) -> Result<(), ActionError> {
        if split(&entry.path).1 == "README.txt" {
            let path = folder(of.d, of.p, of.up).join(&entry.file);
            if *head(of.d, &path, entry.bytes, NO_EXPORT.len())? == NO_EXPORT {
                self.readmes.insert(entry.path.clone());
            }
        }
        match of.rewrite(entry, keeps, &mut self.exports)? {
            Rewrite::Kept => {}
            Rewrite::New(held) => {
                self.written.insert(entry.file.clone(), held);
            }
            Rewrite::Failed(why) => self.failed.push(why),
            Rewrite::Unread(words) => {
                self.unread.get_or_insert(words);
            }
        }
        Ok(())
    }

    /// `entry` as it is to be listed
    fn listed(&self, entry: &Entry) -> Entry {
        let (file, bytes) = match self.written.get(&entry.file) {
            Some(held) => (held.name.clone(), held.size),
            None => (entry.file.clone(), entry.bytes),
        };
        Entry {
            file,
            path: entry.path.clone(),
            bytes,
            zip: entry.zip.clone(),
        }
    }
}

/// Why the upload isn't kept: its exports couldn't be written again
fn not_rewritten(edition: Edition, failed: &[&'static str]) -> (Kind, String) {
    let on = match edition {
        Edition::Server => "server",
        Edition::Phone => "phone",
    };
    let mut names = failed.to_vec();
    names.sort_unstable();
    names.dedup();
    let mut why = Vec::new();
    let full = names.iter().any(|name| *name != "Refused");
    if full {
        why.push(format!(
            "most often there isn't room on the {on}'s disk for the copy"
        ));
    }
    if names.contains(&"Refused") {
        why.push(format!(
            "the file needed more time or memory than this {on} allows"
        ));
    }
    let again = if full {
        ": try again once there's room"
    } else {
        ""
    };
    let words = format!(
        "{} uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep ({}): {}. \
         The upload wasn't kept{again}.",
        failed.len(),
        names.join(", "),
        why.join(", or ")
    );
    let kind = if full {
        Kind::NoRoom
    } else {
        Kind::Unprocessable
    };
    (kind, words)
}

/// The folder a path is in, "" at the top, and its last part
fn split(path: &str) -> (&str, &str) {
    path.rsplit_once('/').unwrap_or(("", path))
}

fn within(folder: &str, rest: &str) -> String {
    if folder.is_empty() {
        rest.to_owned()
    } else {
        format!("{folder}/{rest}")
    }
}

/// An export of Sanguity's among the files keeps only what is brought in from it: the paths to leave out
fn left_out(listed: &[Entry], readmes: &HashSet<String>, keeps: bool) -> HashSet<String> {
    let mut gone = HashSet::new();
    for entry in listed {
        let (base, name) = split(&entry.path);
        if name != "data.json" || !readmes.contains(&within(base, "README.txt")) {
            continue;
        }
        gone.insert(within(base, "activity.json"));
        if !keeps {
            gone.insert(within(base, "cycle/cycle.json"));
        }
    }
    gone
}

/// The whole is checked: how many files, how much, that there is something to read, and that no two clash
fn check(
    limits: UploadLimits,
    edition: Edition,
    listed: &[Entry],
    zips: &[Entry],
) -> Result<(), ActionError> {
    if u64::try_from(listed.len()).unwrap_or(u64::MAX) > limits.files {
        return Err(too_many(limits));
    }
    let total = listed
        .iter()
        .fold(0_u64, |sum, e| sum.saturating_add(e.bytes));
    if total == 0 {
        let mut sent: Vec<&str> = listed.iter().map(|e| e.path.as_str()).collect();
        if sent.is_empty() {
            sent = zips.iter().map(|e| e.path.as_str()).collect();
        }
        let words = match sent.as_slice() {
            [one] => format!(
                "{} is empty: there's nothing in it to read.",
                told(one, edition)
            ),
            _ => "These files are empty: there's nothing in them to read.".to_owned(),
        };
        return Err(refused(Kind::Wrong, words));
    }
    if total > limits.total_bytes {
        return Err(total_too_big(limits));
    }
    match clash(listed.iter().map(|e| e.path.as_str())) {
        Some(path) => Err(clashes(path, edition)),
        None => Ok(()),
    }
}

/// Notes an upload whose cycle setting couldn't be read, for a start that can read it
fn note_untold(w: &Write<'_>, up: UploadId) -> Result<(), ActionError> {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let held = w.meta_sealed("cycle_refused")?;
    let read = held.and_then(|text| json::read(&text, &options).ok()); // weakened: one that isn't a list is begun anew
    let mut noted = match read.map(|read| read.value) {
        Some(Value::Object(noted)) => noted,
        _ => Object::new(),
    };
    noted.insert(format!("u{}", up.0), Value::Int(Int::Small(1)));
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    let text = json::write(&Value::Object(noted), style);
    w.meta_sealed_set("cycle_refused", Some(&text))?;
    Ok(())
}

/// How saving went
enum Saved {
    Done(UploadInfo, Vec<String>),
    /// More files were sent meanwhile: they are looked at first
    More(Vec<SentFile>),
    /// The cycle setting changed meanwhile: all is made again
    Again,
    /// The upload is discarded, for this
    Discarded(Kind, String),
}

impl Of<'_> {
    /// Saves what was made, as one write. The files that the manifest names are told, to be kept
    fn save(
        &self,
        zips: &[Entry],
        unpacked: &[(Entry, Held)],
        made: &Looked,
        used: &Tracking,
    ) -> Result<Done<Saved>, ActionError> {
        let (d, c, p, up) = (self.d, self.c, self.p, self.up);
        gate::act(d, c, Need::Role(p, Role::Editor), |w| {
            let row = own(w, c, p, up)?;
            let zipped: HashSet<&str> = zips.iter().map(|e| e.file.as_str()).collect();
            let fresh: Vec<SentFile> = sent(w, p, up)?
                .into_iter()
                .filter(|file| !zipped.contains(file.entry.file.as_str()))
                .collect();
            if fresh.iter().any(|file| !made.seen.contains(&file.rowid)) {
                let more = fresh
                    .into_iter()
                    .filter(|file| !made.seen.contains(&file.rowid));
                return Ok(Saved::More(more.collect()));
            }
            if tracking(w, p)? != *used {
                return Ok(Saved::Again);
            }
            let all = || {
                let sent = fresh.iter().map(|file| &file.entry);
                sent.chain(unpacked.iter().map(|(entry, _)| entry))
            };
            let mut listed: Vec<Entry> = all().map(|entry| made.listed(entry)).collect();
            // checked as they were sent and unpacked
            let as_sent: Vec<Entry> = all()
                .map(|entry| Entry {
                    file: entry.file.clone(),
                    path: entry.path.clone(),
                    bytes: entry.bytes,
                    zip: None,
                })
                .collect();
            check(self.limits, d.edition, &as_sent, zips)?;
            let total = |listed: &[Entry]| {
                listed
                    .iter()
                    .fold(0_u64, |sum, e| sum.saturating_add(e.bytes))
            };
            let number = |n: usize| i64::try_from(n).unwrap_or(i64::MAX);
            if !made.failed.is_empty() || made.unread.is_some() {
                let changes = [
                    uploads::Change::State(DISCARDED),
                    uploads::Change::Files(number(listed.len())),
                    uploads::Change::Bytes(column(total(&listed))),
                    uploads::Change::Manifest(None),
                ];
                uploads::update(w, p, up.0, &changes)?;
                delete_files(w, p, up)?;
                let folder = folder(d, p, up);
                w.after_commit(move || remove_folder(&folder));
                let (kind, words) = match &made.unread {
                    Some(words) if made.failed.is_empty() => (Kind::Unprocessable, words.clone()),
                    _ => not_rewritten(d.edition, &made.failed),
                };
                return Ok(Saved::Discarded(kind, words));
            }
            let gone = left_out(&listed, &made.readmes, used.keeps(up, row.created));
            let mut removed: Vec<String> = zips.iter().map(|e| e.file.clone()).collect();
            removed.extend(made.written.keys().cloned());
            removed.extend(
                listed
                    .iter()
                    .filter(|e| gone.contains(&e.path))
                    .map(|e| e.file.clone()),
            );
            listed.retain(|e| !gone.contains(&e.path));
            let manifest = KeptAscii(Value::Array(listed.iter().map(Entry::value).collect()));
            let changes = [
                uploads::Change::State(READY),
                uploads::Change::Files(number(listed.len())),
                uploads::Change::Bytes(column(total(&listed))),
                uploads::Change::Manifest(Some(&manifest)),
            ];
            uploads::update(w, p, up.0, &changes)?;
            delete_files(w, p, up)?;
            let folder = folder(d, p, up);
            for file in removed {
                w.remove_after(folder.join(file));
            }
            if used.unread {
                note_untold(w, up)?;
            }
            let open: Vec<&Entry> = listed.iter().filter(|e| !private(&e.path)).collect();
            let shown = open
                .iter()
                .fold(0_u64, |sum, e| sum.saturating_add(e.bytes));
            let mut detail = Object::new();
            detail.insert("upload", Value::Int(Int::Small(up.0)));
            detail.insert("files", Value::Int(Int::Small(number(open.len()))));
            detail.insert("bytes", Value::Int(Int::Small(column(shown))));
            if let Some(extra) = self.line {
                for (key, value) in extra.iter() {
                    detail.insert(key.clone(), value.clone());
                }
            }
            // the line names the account and where from, not the session
            let by = match c.by {
                By::Person { user, name, ip, .. } => By::Person {
                    user,
                    name,
                    session: None,
                    ip,
                },
                other => other,
            };
            let line = Call {
                by,
                still: c.still,
                now: c.now,
                zone: c.zone,
            };
            if self.line.is_some() {
                log(d, w, &line, Some(p), Action::Upload, &Value::Object(detail))?;
            }
            // counted as it was sent, but where an export of Sanguity's lost what isn't brought in
            let counted = if gone.is_empty() { &as_sent } else { &listed };
            let all = UploadInfo {
                id: up,
                state: READY.to_owned(),
                created: row.created,
                files: u64::try_from(counted.len()).unwrap_or(u64::MAX),
                bytes: total(counted),
                paths: Vec::new(),
            };
            let paths = listed.iter().map(|e| (e.path.clone(), e.bytes));
            let info = told_of(c, row.created_by, all, paths.collect());
            Ok(Saved::Done(
                info,
                listed.into_iter().map(|e| e.file).collect(),
            ))
        })
    }

    /// One going over the files; None where it is to be begun again
    fn go(&self, unzip: bool, coming: &mut Coming<'_>) -> Result<Outcome, ActionError> {
        let (d, c, p, up) = (self.d, self.c, self.p, self.up);
        let (mut pending, used, created) = d.see(c, p, Role::Editor, |r| {
            let row = own(r, c, p, up)?;
            Ok((sent(r, p, up)?, tracking(r, p)?, row.created))
        })?;
        if pending.is_empty() {
            return Err(refused(Kind::Wrong, "Nothing was uploaded."));
        }
        let alone = pending.len() == 1;
        let folder = folder(d, p, up);
        let mut zips = Vec::new();
        let mut kept = Vec::new();
        for file in pending.drain(..) {
            if unzip && lower(&file.entry.path).ends_with(".zip") {
                let path = folder.join(&file.entry.file);
                let start = head(d, &path, file.entry.bytes, 4)?;
                if *start == b"PK\x03\x04" || *start == b"PK\x05\x06" {
                    zips.push(file.entry);
                    continue;
                }
                if file.entry.bytes > 0 {
                    let name = told(&file.entry.path, d.edition);
                    return Err(refused(
                        Kind::Wrong,
                        format!(
                            "{name} isn't a zip file, or it's damaged: it can't be unpacked. Download it again, or \
                             upload the files that were in it."
                        ),
                    ));
                }
            }
            kept.push(file);
        }
        if zips.len() > MOST_ZIPS {
            return Err(refused(
                Kind::TooBig,
                format!("An upload can hold at most {MOST_ZIPS} zips."),
            ));
        }
        let mut files_left = self
            .limits
            .files
            .saturating_sub(u64::try_from(kept.len()).unwrap_or(u64::MAX));
        let mut bytes_left = kept.iter().fold(self.limits.total_bytes, |left, file| {
            left.saturating_sub(file.entry.bytes)
        });
        let mut unpacked = Vec::new();
        for zip in &zips {
            let stem = zip.path.chars().count().saturating_sub(4);
            let into = if alone {
                String::new()
            } else {
                format!("{}/", zip.path.chars().take(stem).collect::<String>())
            };
            let rules = Unpack {
                name: zip.path.clone(),
                into,
                edition: d.edition,
                most_files: files_left,
                most_bytes: bytes_left,
                most_file: self.limits.file_bytes,
                most_ratio: u32::try_from(self.limits.zip_ratio).unwrap_or(u32::MAX),
                files_allowed: self.limits.files,
                bytes_allowed: self.limits.total_bytes,
            };
            let found = self.unpack(zip, &rules, coming)?;
            files_left = files_left.saturating_sub(u64::try_from(found.len()).unwrap_or(u64::MAX));
            bytes_left = found
                .iter()
                .fold(bytes_left, |left, (e, _)| left.saturating_sub(e.bytes));
            unpacked.extend(found);
        }
        let mut made = Looked::default();
        let keeps = used.keeps(up, created);
        for (entry, _) in &unpacked {
            made.look(self, entry, keeps)?;
        }
        let mut more = kept;
        loop {
            for file in more {
                made.seen.insert(file.rowid);
                made.look(self, &file.entry, keeps)?;
            }
            let saved = self.save(&zips, &unpacked, &made, &used)?;
            match saved.value {
                Saved::More(found) => more = found,
                Saved::Again => return Ok(Outcome::Again),
                Saved::Discarded(kind, words) => return Ok(Outcome::Discarded(kind, words)),
                Saved::Done(info, named) => {
                    let named: HashSet<String> = named.into_iter().collect();
                    let held = unpacked.into_iter().map(|(_, held)| held);
                    for held in held.chain(made.written.into_values()) {
                        // what the manifest doesn't name is removed
                        if named.contains(&held.name) {
                            held.keep();
                        }
                    }
                    return Ok(Outcome::Done(Done {
                        value: info,
                        rev: saved.rev,
                        changed: saved.changed,
                        hook_failed: saved.hook_failed,
                    }));
                }
            }
        }
    }
}

/// How one going over the files ended
enum Outcome {
    Done(Done<UploadInfo>),
    /// What it went by changed: it is gone over again
    Again,
    /// The upload was discarded, and this is why
    Discarded(Kind, String),
}

/// No more files: each zip that was sent is unpacked, into a folder named after it, or at the top where it is the only
/// file; the exports of Apple Health are written again without what isn't kept; the whole is checked; and the upload is
/// ready. A refusal leaves it as it was, but where an export couldn't be written again: then it is discarded.
///
/// Only the account that began the upload finishes it, one of its uploads at a time, within a time for the whole
pub fn finish(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    up: UploadId,
    unzip: bool,
) -> Result<Done<UploadInfo>, ActionError> {
    finish_with(d, c, p, up, unzip, Some(&Object::new()))
}

/// [`finish`] for an action that brings the files itself: `line` is what its activity line says beside the upload, or
/// None for no line
pub(crate) fn finish_with(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    up: UploadId,
    unzip: bool,
    line: Option<&Object>,
) -> Result<Done<UploadInfo>, ActionError> {
    d.see(c, p, Role::Editor, |r| own(r, c, p, up).map(drop))?;
    let _turn = match c.by {
        By::Person { user, .. } => Some(d.turn(user.0).ok_or_else(|| {
            refused(
                Kind::Busy,
                "Another of your uploads is still being finished. Try again in a moment.",
            )
        })?),
        By::Program(_) | By::Removed { .. } => None,
    };
    // a clean-up leaves the upload's files alone while this goes on
    let _working = d.working(p.0, up.0);
    let now = Instant::now();
    let of = Of {
        d,
        c,
        p,
        up,
        limits: d.limits(),
        // a time past what a clock holds is no time at all
        until: now.checked_add(d.finish_times().budget).unwrap_or(now),
        line,
    };
    loop {
        let mut coming = Coming::new(d, c, p, up);
        match of.go(unzip, &mut coming) {
            Ok(Outcome::Done(done)) => return Ok(done),
            Ok(Outcome::Again) => {}
            Ok(Outcome::Discarded(kind, words)) => return Err(refused(kind, words)),
            Err(error) => {
                // one who is out, and an upload finished or discarded meanwhile, are told that before anything
                of.still()?;
                return Err(error);
            }
        }
    }
}
