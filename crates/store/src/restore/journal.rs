//! The note of a restore under way, `restore-under-way.json`, and putting back what it says was moved.
//!
//! It is in the data folder from before a restore's first move until all is in place, and while it is there neither
//! this program nor 0.4.2 starts. Its text is 0.4.2's (`backup.UNDER_WAY`), and what one program left the other puts
//! back: `backup`, `aside` (the folder today's data is moved to), `existed` (what was there to move), `moved` (what is
//! moved), `putting` (what is being moved back), `watch` (the phone data left in the data folder for this restore),
//! `staged` (0.4.2 was handing it to the receiver) and `done` (all is in place, and the note is to go).

use std::fmt;
use std::io::{ErrorKind, Read, Write};
use std::path::{Path, PathBuf};

use pycompat::json::{self, Object, Style, Value};

use crate::backup::Shown;
use crate::backup::names::{CONTENTS, DATABASE};
use crate::error::{Refusal, StoreError};
use crate::files::{self, Entry, Folder, Held, reached};
use crate::gate::{self, MOST, Passed};
use crate::lock::Lock;
use crate::restore::RestoreError;

pub(crate) const NOTE: &str = "restore-under-way.json";
pub(crate) const NOTE_NEW: &str = "restore-under-way.json.tmp";
/// The names a restore moves, and notes (`backup.REPLACES`)
pub(crate) const REPLACES: [&str; 6] = [
    "sanguity.db",
    "sanguity.db-wal",
    "sanguity.db-shm",
    "profiles",
    "build",
    "languages",
];
/// What SQLite would play back into the database beside it. No restore moves one
pub(crate) const JOURNAL: &str = "sanguity.db-journal";
/// The backup's database until it is put in place, in the folder today's data is moved to
pub(crate) const RESTORING: &str = ".restoring.db";
/// Where 0.4.2 leaves the receiver's data in the receiver's own folder
const STAGE: &str = "restore";
/// What says whose the data left for the receiver is, by which it takes it
pub(crate) const HANDED: &str = "restore.json";
/// That, until the restore is all but over
pub(crate) const HANDED_NEW: &str = "restore.json.tmp";

/// The name a restore gives the folder it moves today's data to, or leaves phone data in (`backup.REPLACED`)
pub(crate) fn set_aside(name: &str) -> bool {
    let Some(mut rest) = name
        .strip_prefix("before-restore-")
        .or_else(|| name.strip_prefix(WATCH_LEFT))
    else {
        return false;
    };
    while let Some(shorter) = rest.strip_suffix("-1") {
        rest = shorter;
    }
    rest.len() == 15
        && rest.bytes().enumerate().all(|(at, b)| {
            if at == 8 {
                b == b'-'
            } else {
                b.is_ascii_digit()
            }
        })
}

pub(crate) const WATCH_LEFT: &str = "watch-restored-";

/// What the note of a restore under way says
#[derive(Clone)]
pub struct Journal(Object);

impl fmt::Debug for Journal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Journal")
    }
}

impl Journal {
    /// The note a restore of the backup `backup` begins with
    pub(crate) fn new(backup: &str, aside: &str, existed: &[&str], watch: Option<&str>) -> Self {
        let mut note = Object::new();
        note.insert("backup", Value::Str(backup.to_owned()));
        note.insert("aside", Value::Str(aside.to_owned()));
        let mut note = Self(note);
        note.list("existed", existed);
        note.list("moved", &[]);
        let watch = watch.map_or(Value::Null, |name| Value::Str(name.to_owned()));
        note.0.insert("watch", watch);
        note
    }

    /// The note a text is, taken by the rule of `backup._under_way`; none where it isn't one, or says neither that the
    /// restore is done nor that it isn't
    pub(crate) fn parse(text: &str) -> Option<Self> {
        let Some(Value::Object(note)) = gate::parse(text) else {
            return None;
        };
        let known = |key| match note.get(key) {
            Some(Value::Array(names)) => names
                .iter()
                .all(|name| matches!(name, Value::Str(name) if REPLACES.contains(&name.as_str()))),
            _ => false,
        };
        let good = matches!(note.get("aside"), Some(Value::Str(aside)) if set_aside(aside))
            && known("existed")
            && known("moved")
            && matches!(note.get("done"), None | Some(Value::Null | Value::Bool(_)));
        good.then_some(Self(note))
    }

    fn text(&self, key: &str) -> Option<&str> {
        match self.0.get(key) {
            Some(Value::Str(text)) => Some(text),
            _ => None,
        }
    }

    fn says(&self, key: &str) -> bool {
        matches!(self.0.get(key), Some(Value::Bool(true)))
    }

    fn names(&self, key: &str) -> Vec<&'static str> {
        let Some(Value::Array(names)) = self.0.get(key) else {
            return Vec::new();
        };
        let said = |of: &&str| {
            let mut names = names.iter();
            names.any(|name| matches!(name, Value::Str(name) if name == *of))
        };
        REPLACES.into_iter().filter(said).collect()
    }

    fn list(&mut self, key: &'static str, names: &[&str]) {
        let names = names.iter().map(|name| Value::Str((*name).to_owned()));
        self.0.insert(key, Value::Array(names.collect()));
    }

    /// The backup that was being restored, to be shown
    pub fn backup(&self) -> Option<Shown> {
        self.text("backup").map(Shown::new)
    }

    /// The name, in the data folder, of the folder that today's data is moved to
    pub fn aside(&self) -> &str {
        self.text("aside").unwrap_or_default()
    }

    /// Whether there was anything here before the restore
    pub fn had_data(&self) -> bool {
        !self.existed().is_empty()
    }

    /// Whether 0.4.2 was handing the receiver its data: [`put_back_with`] is needed
    pub fn staged(&self) -> bool {
        self.says("staged")
    }

    /// All is in place, and the note alone is left
    pub(crate) fn done(&self) -> bool {
        self.says("done")
    }

    pub(crate) fn existed(&self) -> Vec<&'static str> {
        self.names("existed")
    }

    pub(crate) fn set_existed(&mut self, names: &[&str]) {
        self.list("existed", names);
    }

    fn moved(&self) -> Vec<&'static str> {
        self.names("moved")
    }

    pub(crate) fn add_moved(&mut self, name: &str) {
        if let Some(Value::Array(moved)) = self.0.get_mut("moved") {
            moved.push(Value::Str(name.to_owned()));
        }
    }

    /// Names the folder that data for the receiver is left in, where that is known only after the note was begun
    pub(crate) fn set_watch(&mut self, name: &str) {
        self.0.insert("watch", Value::Str(name.to_owned()));
    }

    pub(crate) fn set_done(&mut self) {
        self.0.insert("done", Value::Bool(true));
    }

    /// The note as it is now in the data folder, on disk before anything goes on. `json.dump`'s text
    pub(crate) fn write(&self, data: &Held) -> Result<(), StoreError> {
        let style = Style {
            ascii: true,
            sort_keys: false,
            compact: false,
        };
        let text = json::write(&Value::Object(self.0.clone()), style);
        data.clear(NOTE_NEW)?;
        // where this fails the next one written clears it, and so does the end of the restore
        let mut file = data.new_file(NOTE_NEW)?;
        file.write_all(text.as_bytes())?;
        file.sync_all()?;
        data.rename(NOTE_NEW, NOTE)?;
        data.sync();
        Ok(())
    }
}

/// What [`tidy`] found and did
#[must_use]
#[derive(Clone)]
pub struct Tidied {
    pub said: Unfinished,
    /// Names in the data folder, of what a restore stopped before its note may have left, that couldn't be looked into
    /// or removed. They are in nobody's way
    pub stayed: Vec<String>,
}

/// What putting back did
#[must_use]
#[derive(Clone, Default, PartialEq, Eq)]
pub struct PutBack {
    /// Whether there was a restore to be put back
    pub was: bool,
    /// What was moved for the restore and is nowhere to be found any more, by its name in the data folder: the rest is
    /// back. Never the database or the profiles, without which nothing is put back
    pub missing: Vec<&'static str>,
    /// [`Tidied::stayed`]
    pub stayed: Vec<String>,
}

// the names that stayed are counted, not told
impl fmt::Debug for Tidied {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Tidied")
            .field("said", &self.said)
            .field("stayed", &self.stayed.len())
            .finish()
    }
}

impl fmt::Debug for PutBack {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PutBack")
            .field("was", &self.was)
            .field("missing", &self.missing)
            .field("stayed", &self.stayed.len())
            .finish()
    }
}

/// What the data folder says of a restore
#[derive(Debug, Clone)]
pub enum Unfinished {
    /// None is under way, or all that is left of one is tidying ([`tidy`])
    None,
    /// One was stopped: today's data is to be put back
    PutBack(Journal),
    /// There is a note, and it can't be read as one
    Unreadable,
}

pub(crate) fn noted(data: &Held) -> Unfinished {
    let file = match data.file(NOTE) {
        Ok(file) => file,
        Err(error) if error.kind() == ErrorKind::NotFound => return Unfinished::None,
        Err(_) => return Unfinished::Unreadable,
    };
    if !file.metadata().is_ok_and(|found| found.is_file()) {
        return Unfinished::Unreadable;
    }
    let mut text = String::new();
    // cut short, or not text, it is not JSON
    match file.take(MOST.unsigned_abs()).read_to_string(&mut text) {
        Ok(_) => Journal::parse(&text).map_or(Unfinished::Unreadable, Unfinished::PutBack),
        Err(_) => Unfinished::Unreadable,
    }
}

pub(crate) fn is_folder(held: &Held, name: &str) -> bool {
    held.found(name).is_ok_and(|found| found.is_folder())
}

/// Whether the folder that today's data was moved to is gone. What can't be looked at isn't, nor is a link in its place:
/// today's data may be behind it
pub(crate) fn aside_gone(data: &Held, note: &Journal) -> bool {
    matches!(data.has(note.aside()), Ok(false))
}

/// Whether today's data is back whole though the note is there: its folder is gone, with a database in place or none
/// before the restore
pub(crate) fn is_back(data: &Held, note: &Journal) -> bool {
    aside_gone(data, note)
        && (!note.existed().contains(&DATABASE)
            || data.found(DATABASE).is_ok_and(|found| found.is_file()))
}

/// What the note in the folder says, nothing changed. For the words a person reads: the folder's lock isn't asked
pub fn unfinished(folder: &Folder) -> Unfinished {
    let data = match Held::open(folder.data()) {
        Ok(data) => data,
        Err(error) if error.kind() == ErrorKind::NotFound => return Unfinished::None,
        Err(_) => return Unfinished::Unreadable,
    };
    match noted(&data) {
        Unfinished::PutBack(note) if note.done() || is_back(&data, &note) => Unfinished::None,
        said => said,
    }
}

/// The data folder with the links in its path followed, held: refused where the lock is another folder's
pub(crate) fn held(lock: &Lock, folder: &Folder) -> Result<(PathBuf, Held), StoreError> {
    let path = std::fs::canonicalize(folder.data())?;
    let data = Held::open(&path)?;
    let same = data.found(".")?;
    let there = files::found_at(&path).is_some_and(|found| found.same(&same));
    if !there || !lock.is_of(&path) {
        return Err(Refusal::Busy.into());
    }
    Ok((path, data))
}

/// The note goes, once what was moved and written is on disk
pub(crate) fn over(data: &Held) -> Result<(), StoreError> {
    files::everything_on_disk();
    data.clear(NOTE_NEW).ok(); // weakened: one that can't be removed is in nobody's way, and the next start names it
    data.remove(NOTE)?;
    data.sync();
    Ok(())
}

/// The last of a restore that is all in place: an earlier one's data for the receiver, which it replaced, goes, then
/// the note
fn finished(data: &Held, receiver: Option<&Held>) -> Result<(), StoreError> {
    let earlier = format!("{STAGE}.old");
    if let Some(receiver) = receiver.filter(|receiver| is_folder(receiver, &earlier)) {
        receiver.clear(&earlier)?;
    }
    over(data)
}

/// What a restore that was stopped before its note was there had made: the backup's database in a folder for today's
/// data, with that folder where nothing else is in it, and data for the receiver without its `restore.json`, which is
/// written as the restore ends. Whatever else is in such a folder is today's of an earlier restore, and stays.
///
/// As best it can: what can't be looked into or removed is in nobody's way, and its name in the data folder is returned
fn left_before_a_note(data: &Held) -> Vec<String> {
    let mut stayed = Vec::new();
    // a note that never had its name
    if data.clear(NOTE_NEW).is_err() {
        stayed.push(NOTE_NEW.to_owned());
    }
    let Ok(entries) = data.entries() else {
        stayed.push(".".to_owned());
        return stayed;
    };
    for (name, kind) in entries {
        let name = name.into_string().unwrap_or_default();
        if kind == Entry::Folder && set_aside(&name) && swept(data, &name).is_err() {
            stayed.push(name);
        }
    }
    stayed
}

/// Clears what a stop before the note left in one folder of a restore's
fn swept(data: &Held, name: &str) -> Result<(), StoreError> {
    let folder = data.folder(name)?;
    if name.starts_with(WATCH_LEFT) {
        return match folder.has(HANDED)? {
            true => Ok(()),
            false => data.clear(name),
        };
    }
    let mut found = false;
    for (part, _) in folder.entries()? {
        if let Some(part) = part.to_str().filter(|part| unfinished_part(part)) {
            folder.clear(part)?;
            found = true;
        }
    }
    if found && folder.entries()?.is_empty() {
        data.remove_empty(name)?;
    }
    Ok(())
}

/// The folder of the receiver's keys, held: none where there is none
pub(crate) fn receivers(folder: Option<&Path>) -> Result<Option<Held>, StoreError> {
    match folder.map(Held::open).transpose() {
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(None),
        held => Ok(held?),
    }
}

pub(crate) fn tidied(data: &Held, receiver: Option<&Held>) -> Result<Tidied, StoreError> {
    let mut stayed = Vec::new();
    match noted(data) {
        Unfinished::None => stayed = left_before_a_note(data),
        Unfinished::PutBack(note) if note.done() => finished(data, receiver)?,
        Unfinished::PutBack(note) if is_back(data, &note) => over(data)?,
        said => return Ok(Tidied { said, stayed }),
    }
    let said = Unfinished::None;
    Ok(Tidied { said, stayed })
}

/// [`unfinished`], and where all that is left of a restore is tidying, that is done (`backup.unfinished`), as is what one
/// left that was stopped before it had a note. For a start, after the gate and before `Store::open`, so that a folder
/// the gate refuses is left as it was. `receiver` is the folder of the watch receiver's keys, where 0.4.2 leaves it data
pub fn tidy(passed: &Passed, receiver: Option<&Path>) -> Result<Tidied, RestoreError> {
    tidy_locked(passed.lock(), &Folder::new(passed.folder()), receiver)
}

/// [`tidy`] by the lock alone, for what has looked at the folder already
pub(crate) fn tidy_locked(
    lock: &Lock,
    folder: &Folder,
    receiver: Option<&Path>,
) -> Result<Tidied, RestoreError> {
    let (_, data) = held(lock, folder)?;
    let receiver = receivers(receiver)?;
    Ok(tidied(&data, receiver.as_ref())?)
}

/// The folders in the data folder that hold what restores replaced, and phone data they left, by name: but for one a
/// restore that isn't finished needs. What a stop left there is there too, and nothing here deletes them
pub fn kept(folder: &Folder) -> Result<Vec<String>, RestoreError> {
    let data = Held::open(folder.data())?;
    let note = match noted(&data) {
        Unfinished::None => None,
        Unfinished::PutBack(note) => Some(note).filter(|note| !note.done()),
        Unfinished::Unreadable => return Ok(Vec::new()),
    };
    let needed = |name: &str| {
        let note = note.as_ref();
        note.is_some_and(|note| note.aside() == name || note.text("watch") == Some(name))
    };
    let mut found: Vec<String> = data
        .entries()?
        .into_iter()
        .filter(|(_, kind)| *kind == Entry::Folder)
        .filter_map(|(name, _)| name.into_string().ok())
        .filter(|name| set_aside(name) && !needed(name))
        .collect();
    found.sort();
    Ok(found)
}

/// Undoes a restore that was stopped: what it wrote goes, and what it moved is moved back, a name at a time, so that a
/// stop in here is taken up again. Says what it did. An error leaves the note, and nothing of today's is lost
pub fn put_back(lock: &Lock, folder: &Folder) -> Result<PutBack, RestoreError> {
    put_back_with(lock, folder, None)
}

/// [`put_back`], with the folder of the watch receiver's keys: what 0.4.2 staged there for the restore goes too, and an
/// earlier restore's that the receiver hasn't taken is there again
pub fn put_back_with(
    lock: &Lock,
    folder: &Folder,
    receiver: Option<&Path>,
) -> Result<PutBack, RestoreError> {
    let (_, data) = held(lock, folder)?;
    let receiver = receivers(receiver)?;
    let Tidied { said, stayed } = tidied(&data, receiver.as_ref())?;
    match said {
        Unfinished::None => Ok(PutBack {
            stayed,
            ..PutBack::default()
        }),
        Unfinished::Unreadable => Err(RestoreError::Unreadable),
        Unfinished::PutBack(mut note) => {
            let missing = back(&data, &mut note, receiver.as_ref())?;
            Ok(PutBack {
                was: true,
                missing,
                stayed,
            })
        }
    }
}

#[cfg(test)]
thread_local!(pub(crate) static CROSSES: std::cell::Cell<bool> = const { std::cell::Cell::new(false) });

/// Moves a name between the data folder and the folder beside. False where it is on another file system and so has to
/// be copied, which the database's files never are
pub(crate) fn renamed(from: &Held, to: &Held, name: &str) -> std::io::Result<bool> {
    // set by a test to stand in for a folder on another file system
    #[cfg(test)]
    if CROSSES.get() && CONTENTS.contains(&name) {
        return Ok(false);
    }
    match from.rename_into(name, to, name) {
        Err(error) if error.kind() == ErrorKind::CrossesDevices && CONTENTS.contains(&name) => {
            Ok(false)
        }
        moved => moved.map(|()| true),
    }
}

/// Whether a file in the folder beside is one that is cleared wherever it is found: the backup's database as it is
/// made ready, and what has an [`unfinished_name`], as the copy of today's database has, with what SQLite puts by it
fn unfinished_part(name: &str) -> bool {
    name.starts_with(RESTORING) || name.starts_with(".checking-") && name.contains(".tmp")
}

/// A name in the folder beside for what is not whole yet, or no longer needed: both programs clear these
pub(crate) fn unfinished_name() -> Result<String, StoreError> {
    Ok(format!(".checking-{}.tmp", files::unguessable()?))
}

/// One restore being put back
struct Back<'a> {
    data: &'a Held,
    aside: Held,
    /// A folder in the data folder that what has to be copied back is copied to first. 0.4.2 sweeps one of this name
    through: String,
}

impl Back<'_> {
    /// Whether what the data folder has of a name is a folder without a file, as the setup makes an empty `build/`
    fn bare(&self, name: &str) -> std::io::Result<bool> {
        Ok(self.data.found(name)?.is_folder() && self.data.folder(name)?.bare()?)
    }

    /// Whether a name is in both places, and neither is known to be whole: its move wasn't noted, or it was being moved
    /// back. A move that can't rename copies and then deletes, and may have been stopped between the two
    fn split(&self, note: &Journal, name: &str) -> std::io::Result<bool> {
        Ok(
            (!note.moved().contains(&name) || note.text("putting") == Some(name))
                && self.data.has(name)?
                && self.aside.has(name)?
                && !self.bare(name)?,
        )
    }

    /// Removes what the restore wrote under a name
    fn clear(&self, name: &str) -> Result<(), StoreError> {
        // first, or a stop would leave it beside today's database, for SQLite to play into it
        if name == DATABASE && self.data.has(DATABASE)? {
            self.data.clear(JOURNAL)?;
        }
        self.data.clear(name)
    }

    /// Moves a name of today's back, the restore's own cleared
    fn take(&self, note: &mut Journal, name: &'static str) -> Result<(), StoreError> {
        self.clear(name)?;
        reached("back_cleared");
        if renamed(&self.aside, self.data, name)? {
            self.data.sync();
            return Ok(());
        }
        // 0.4.2 notes the name it copies and then deletes, as a stop between the two may leave half of it in each
        // place. Here the folder beside has all of it until the data folder does: it is one that was moved, and no more
        let moved = note.moved().contains(&name);
        if note.0.remove("putting").is_some() || !moved {
            if !moved {
                note.add_moved(name);
            }
            note.write(self.data)?;
        }
        self.data.clear(&self.through)?;
        let through = self.data.new_folder(&self.through)?;
        self.aside.copy_into(name, &through, name)?;
        through.sync();
        reached("back_copied");
        through.rename_into(name, self.data, name)?;
        self.data.sync();
        reached("back_named");
        // out of its name first: a stop while it is deleted leaves no half of it to be taken for today's
        let old = unfinished_name()?;
        self.aside.rename(name, &old)?;
        self.aside.sync();
        reached("back_set_aside");
        self.aside.clear(&old)
    }
}

/// What was moved and is neither in the data folder nor in the folder beside. The `-shm` has nothing that isn't made anew
fn nowhere(
    data: &Held,
    aside: Option<&Held>,
    note: &Journal,
) -> std::io::Result<Vec<&'static str>> {
    let existed = note.existed();
    let mut nowhere = Vec::new();
    for name in note.moved() {
        let beside = aside.map_or(Ok(false), |aside| aside.has(name))?;
        if name != REPLACES[2] && existed.contains(&name) && !beside && !data.has(name)? {
            nowhere.push(name);
        }
    }
    Ok(nowhere)
}

/// Puts back what `note` says was moved, and removes the note. Returns what of it is nowhere to be found any more
pub(crate) fn back(
    data: &Held,
    note: &mut Journal,
    receiver: Option<&Held>,
) -> Result<Vec<&'static str>, RestoreError> {
    if !is_folder(data, note.aside()) {
        let nowhere = nowhere(data, None, note)?;
        return Err(RestoreError::AsideGone(nowhere));
    }
    if note.staged() && receiver.is_none() {
        return Err(RestoreError::Staged);
    }
    let back = Back {
        data,
        aside: data.folder(note.aside())?,
        through: format!(".deleting-{}", note.aside()),
    };
    let existed = note.existed();
    // without these the folder of that name is not the one they were moved to, or no longer today's data. A person may
    // have deleted another to make room
    let missing = nowhere(data, Some(&back.aside), note)?;
    if [DATABASE, "profiles"]
        .iter()
        .any(|name| missing.contains(name))
    {
        return Err(RestoreError::AsideGone(missing));
    }
    let mut split = Vec::new();
    for &name in &existed {
        if back.split(note, name)? {
            split.push(name);
        }
    }
    if !split.is_empty() {
        return Err(RestoreError::Split(split));
    }
    reached("back_begun");
    // a database in both places: the one here was begun while today's was away, and the `-wal` and `-shm` beside it are
    // its own, whatever the note lists: SQLite would play them into today's. They go while it is still here, or a stop
    // would leave nothing to tell them by. An empty one has none yet, as SQLite writes a database's first page before it
    // makes them: what is here then is today's
    if back.aside.has(DATABASE)? && data.has(DATABASE)? && data.found(DATABASE)?.len() > 0 {
        data.clear(REPLACES[1])?;
        data.clear(REPLACES[2])?;
    }
    // the restore writes nothing by any of the names before it has moved the database. What is there by then of a name
    // that wasn't is a command's, which opened the database since
    let written = !existed.contains(&DATABASE) || note.moved().contains(&DATABASE);
    for name in REPLACES {
        if !existed.contains(&name) {
            if written {
                back.clear(name)?;
            }
        } else if back.aside.has(name)? {
            back.take(note, name)?;
        }
        reached("back_moved");
    }
    if let Some(receiver) = receiver {
        let (part, earlier) = (format!("{STAGE}.part"), format!("{STAGE}.old"));
        if note.staged() {
            if !receiver.has(&part)? {
                receiver.clear(STAGE)?;
                receiver.sync();
            }
            // before the earlier one has that name again: stopped after that, the next try would take it for this one's
            note.0.remove("staged");
            note.write(data)?;
        }
        receiver.clear(&part)?;
        if is_folder(receiver, &earlier) && !receiver.has(STAGE)? {
            receiver.rename(&earlier, STAGE)?;
        }
        receiver.sync();
    }
    reached("back_receiver");
    if let Some(left) = note.text("watch")
        && left.starts_with(WATCH_LEFT)
        && set_aside(left)
    {
        data.clear(left)?;
    }
    data.clear(&back.through)?;
    for (name, _) in back.aside.entries()? {
        let Ok(name) = name.into_string() else {
            continue;
        };
        if unfinished_part(&name) {
            back.aside.clear(&name)?;
        }
    }
    reached("back_swept");
    files::everything_on_disk();
    // one that holds something still stays, and `kept` names it
    if back.aside.entries()?.is_empty() {
        data.remove_empty(note.aside())?;
    }
    data.sync();
    reached("back_emptied");
    over(data)?;
    reached("back_over");
    Ok(missing)
}

#[cfg(test)]
#[path = "../../tests/unit/restore_back.rs"]
mod tests;
