//! The watch receiver's part of a backup: what it takes of each slot, within what the records leave of the limits. A
//! fault or an excess in it costs the records nothing: what can't be read, listed or fitted is left out and said

use std::cmp::Reverse;
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::fs::File;
use std::io::{ErrorKind, Read, Seek, Write};
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;

use pycompat::date::DateTime;
use pycompat::json::{Object, Value};
use rusqlite::types::Value as Cell;
use vault::key::Keyring;
use vault::seal;

use crate::backup::create::{Archive, Receiver, not_there, ordinary, walk};
use crate::backup::manifest::{self, Names, number};
use crate::backup::names::{MANIFEST, WATCH, is_slot, within};
use crate::backup::read::{Tally, values};
use crate::backup::{BackupError, Shortfall};
use crate::error::StoreError;
use crate::files::{self, Entry, Held, Work, reached};
use crate::open::Theirs;

/// The most of one upload that is taken. It is read into memory whole before it is written, so that one that can't be
/// read is left out whole. The receiver takes 32 MiB at most (`MAX_BODY` in `watch/receiver.py`), before it is sealed
const MOST_UPLOAD: u64 = 33 << 20;

/// An archived upload
struct Upload {
    name: String,
    /// Whether there is room for it
    taken: bool,
}

/// What a backup takes of one slot of the receiver's
pub(crate) struct Slot {
    slot: String,
    database: Option<String>,
    /// Oldest first
    raw: Vec<Upload>,
    short: Shortfall,
}

/// The receiver's folder, held where it can be, and what is in it of the slots asked for
pub(crate) struct Listed {
    top: Option<Held>,
    pub(crate) slots: Vec<Slot>,
}

/// A name in the archive as one below the receiver's folder
fn below(name: &str) -> &str {
    name.split_once('/').map_or("", |(_, below)| below)
}

/// The uploads of all the slots as they are listed: never many more than a backup takes
struct Uploads {
    /// Each with the place of its slot
    held: Vec<(usize, String)>,
    /// By the place of the slot, those not held: the oldest
    left_out: Vec<u64>,
    most: usize,
}

impl Uploads {
    fn add(&mut self, at: usize, name: String) {
        self.held.push((at, name));
        if self.held.len() > self.most.saturating_add(self.most / 4) {
            self.held
                .sort_by_cached_key(|(_, name)| Reverse(upload_stamp(name)));
            for (at, _) in self.held.drain(self.most..) {
                if let Some(left_out) = self.left_out.get_mut(at) {
                    *left_out += 1;
                }
            }
        }
    }
}

/// Each slot that holds anything, or has something that can't be listed, the receiver's own first and then by number.
/// Of the uploads, many more than the `most` members a backup takes are not held: the oldest are left out
pub(crate) fn list(receiver: Option<&Receiver>, most: u64) -> Listed {
    let mut listed = Listed {
        top: None,
        slots: Vec::new(),
    };
    let Some(receiver) = receiver else {
        return listed;
    };
    let mut given: Vec<&String> = receiver.slots.iter().filter(|slot| is_slot(slot)).collect();
    given.sort_by_key(|slot| (slot.len(), *slot));
    given.dedup();
    let (top, unopened) = match Held::open(&receiver.folder) {
        Ok(held) => (Some(held), 0),
        Err(error) => (None, u64::from(!not_there(&error))),
    };
    let mut uploads = Uploads {
        held: Vec::new(),
        left_out: vec![0; given.len()],
        most: usize::try_from(most).unwrap_or(usize::MAX),
    };
    for (at, slot) in given.into_iter().enumerate() {
        let mut found = Slot {
            slot: slot.clone(),
            database: None,
            raw: Vec::new(),
            short: Shortfall {
                folders: unopened,
                ..Shortfall::default()
            },
        };
        if let Some(top) = &top {
            found.list(top, &mut |name| uploads.add(at, name));
        }
        listed.slots.push(found);
    }
    for (slot, left_out) in listed.slots.iter_mut().zip(uploads.left_out) {
        slot.short.uploads += left_out;
    }
    for (at, name) in uploads.held {
        if let Some(slot) = listed.slots.get_mut(at) {
            slot.raw.push(Upload { name, taken: false });
        }
    }
    listed.slots.retain(|slot| {
        let empty = slot.database.is_none() && slot.raw.is_empty();
        !empty || slot.short != Shortfall::default()
    });
    for slot in &mut listed.slots {
        // by folder, then by name, as `sorted(os.walk)` gives them
        slot.raw
            .sort_by(|a, b| a.name.rsplit_once('/').cmp(&b.name.rsplit_once('/')));
    }
    listed.top = top;
    listed
}

impl Slot {
    /// The start of the names of its files in the archive
    fn prefix(&self) -> String {
        match self.slot.as_str() {
            "" => WATCH.to_owned(),
            slot => format!("{WATCH}/profiles/{slot}"),
        }
    }

    /// Finds its database, and gives each of its uploads' names to `upload`. What is left out for its name is counted
    fn list(&mut self, top: &Held, upload: &mut dyn FnMut(String)) {
        let prefix = self.prefix();
        let name = format!("{prefix}/watch.db");
        match top.found(below(&name)) {
            Ok(found) if found.is_file() => self.database = Some(name),
            Ok(_) => {}
            Err(error) if not_there(&error) => {}
            Err(_) => self.short.database = true,
        }
        let prefix = format!("{prefix}/raw");
        // longer or deeper than a backup takes, or not text
        let (mut long, mut odd_uploads) = (0, 0);
        let (mut unlisted_folders, mut odd_folders) = (0, 0);
        let mut take = |name: String, _: String| {
            if !name.ends_with(".json.gz") {
            } else if within(&name) {
                upload(name);
            } else {
                long += 1;
            }
        };
        let mut unlisted = |_| {
            unlisted_folders += 1;
            Ok(())
        };
        let mut unnamed = |part: &OsStr, kind| match kind {
            Entry::Folder => odd_folders += 1,
            Entry::File if part.as_bytes().ends_with(b".json.gz") => odd_uploads += 1,
            Entry::File | Entry::Other => {}
        };
        // the walk says no error where `unlisted` says none
        let walked = walk(
            top,
            below(&prefix),
            &prefix,
            &mut take,
            &mut unlisted,
            &mut unnamed,
        );
        self.short.uploads += long + odd_uploads;
        self.short.folders += unlisted_folders + odd_folders + u64::from(walked.is_err());
    }
}

impl Listed {
    /// The bytes of all of it, for what is told of how far it is
    pub(crate) fn bytes(&self) -> u64 {
        let Some(top) = &self.top else {
            return 0;
        };
        self.slots
            .iter()
            .flat_map(|slot| {
                let raw = slot.raw.iter().map(|upload| &upload.name);
                slot.database.iter().chain(raw)
            })
            .filter_map(|name| top.found(below(name)).ok())
            .map(|found| found.len())
            .sum()
    }
}

/// What the manifest has come to, which has to stay within its limits with each file that is taken
#[derive(Clone, Copy)]
pub(crate) struct Manifest {
    pub(crate) bytes: u64,
    pub(crate) values: usize,
}

impl Manifest {
    /// With the file `name` of `size` bytes counted in `tally` too, where both stay within the limits
    fn take(&mut self, tally: &mut Tally, archive: &Archive<'_>, name: &str, size: u64) -> bool {
        // `\n  "<name>": "<64 hex>",`
        let with = Manifest {
            bytes: self
                .bytes
                .saturating_add(manifest::quoted(name).len() as u64 + 72),
            values: self.values.saturating_add(1 + values(name.as_bytes())),
        };
        let limits = &archive.limits;
        let fits = with.values <= limits.values
            && tally
                .add_before(limits, name, size, Some((MANIFEST, with.bytes)))
                .is_ok();
        if fits {
            *self = with;
        }
        fits
    }
}

/// Settles what there is room for, after the records: the databases, then the uploads, the newest first. `manifest`
/// is what the manifest comes to without any of them, and then with what was settled on
pub(crate) fn fit(listed: &mut Listed, archive: &Archive<'_>, manifest: &mut Manifest) {
    let Some(top) = &listed.top else {
        return;
    };
    // one whose size can't be asked is found out as it is read
    let size = |name: &str| top.found(below(name)).map_or(0, |found| found.len());
    let mut tally = archive.tally.clone();
    for slot in &mut listed.slots {
        if let Some(name) = &slot.database
            && !manifest.take(&mut tally, archive, name, size(name))
        {
            slot.database = None;
            slot.short.database = true;
        }
    }
    let slots = listed.slots.iter_mut();
    let mut uploads: Vec<&mut Upload> = slots.flat_map(|slot| &mut slot.raw).collect();
    uploads.sort_by_cached_key(|upload| Reverse(upload_stamp(&upload.name)));
    for upload in uploads {
        let size = size(&upload.name);
        upload.taken =
            size <= MOST_UPLOAD && manifest.take(&mut tally, archive, &upload.name, size);
    }
}

/// All of `file`, which was of `size` bytes when it was asked; none where it can't all be read, or has more than `most`
fn whole(file: File, size: u64, most: u64) -> Option<Vec<u8>> {
    // one byte more, so that the end is found without the room being made larger
    let room = usize::try_from(size.min(most).saturating_add(1)).ok()?;
    let mut bytes = Vec::with_capacity(room);
    file.take(most.saturating_add(1))
        .read_to_end(&mut bytes)
        .ok()?;
    (size..=most)
        .contains(&(bytes.len() as u64))
        .then_some(bytes)
}

/// The first `size` bytes of `from` in a new file of the work folder, open to be read from its start, and its name; none
/// where they can't all be read. A fault in the writing is an error
fn copied(
    mut from: File,
    size: u64,
    work: &Work<'_>,
) -> Result<Option<(String, File)>, StoreError> {
    let name = format!("watch-{}.db", files::unguessable()?);
    let mut to = work.held.new_file(&name)?;
    let mut buffer = vec![0; 1 << 20];
    let mut left = size;
    while left > 0 {
        let most = usize::try_from(left)
            .unwrap_or(usize::MAX)
            .min(buffer.len());
        let room = buffer.get_mut(..most).unwrap_or_default();
        let got = match from.read(room) {
            Ok(0) => break,
            Ok(got) => got,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(_) => break,
        };
        to.write_all(buffer.get(..got).unwrap_or_default())?;
        left = left.saturating_sub(got as u64);
    }
    if left > 0 {
        work.held.remove(&name)?;
        return Ok(None);
    }
    to.rewind()?;
    Ok(Some((name, to)))
}

/// The rows of each table of a receiver's database and when it was last saved
type Counted = (BTreeMap<String, u64>, Option<String>);

/// What a receiver's database says it holds, where this install's keys open it; an error where it was asked for too
/// long
fn counts_of(
    sealed: Vec<u8>,
    ring: &Keyring,
    theirs: &mut Theirs,
) -> Result<Option<Counted>, StoreError> {
    let Ok(plain) = seal::open(ring, &sealed) else {
        return Ok(None);
    };
    // one copy at a time beside SQLite's own
    drop(sealed);
    let counted = theirs.ask(plain, |db| {
        let counts = manifest::tables(db)?;
        let mut saved = None;
        let sql = "SELECT v FROM meta NOT INDEXED WHERE k = 'saved' LIMIT 1";
        let asked = manifest::each_row(db, sql, |row| {
            if let [Cell::Text(mark)] = row {
                saved = Some(mark.clone());
            }
        });
        match asked {
            Err(StoreError::TookTooLong) => Err(StoreError::TookTooLong),
            // one without the table says no time
            _ => Ok((counts, saved)),
        }
    });
    match counted {
        Ok(counted) => Ok(Some(counted)),
        Err(StoreError::TookTooLong) => Err(StoreError::TookTooLong),
        Err(_) => Ok(None),
    }
}

/// The receiver's `saved` mark (`%Y%m%d%H%M%S%f`, UTC) as `isoformat(timespec="seconds")`
fn saved_at(stamp: &str) -> Option<String> {
    let digits: Vec<char> = stamp.chars().collect();
    if !(15..=20).contains(&digits.len()) || !digits.iter().all(char::is_ascii_digit) {
        return None;
    }
    let part =
        |from: usize, count: usize| -> String { digits.iter().skip(from).take(count).collect() };
    let text = format!(
        "{}-{}-{}T{}:{}:{}",
        part(0, 4),
        part(4, 2),
        part(6, 2),
        part(8, 2),
        part(10, 2),
        part(12, 2)
    );
    Some(format!("{}+00:00", DateTime::parse(&text)?.isoformat()))
}

/// An archived upload's time as the receiver's mark has it, from its name (`.../raw/YYYY/MM/DD/HHMMSSffffff-...`)
fn upload_stamp(name: &str) -> String {
    let mut parts: Vec<&str> = name.rsplit('/').take(4).collect();
    parts.reverse();
    let file = parts.pop().unwrap_or_default();
    let mut stamp = parts.concat();
    stamp.extend(file.chars().take(12));
    stamp
}

/// What the manifest says of one slot
fn entry(saved: Value, counts: Value, uploads: u64, after: u64) -> Value {
    let mut entry = Object::new();
    entry.insert("saved", saved);
    entry.insert("counts", counts);
    entry.insert("uploads", number(uploads));
    entry.insert("after", number(after));
    Value::Object(entry)
}

/// What the manifest says of what was left out of one slot
fn left(short: Shortfall) -> Value {
    let mut left = Object::new();
    left.insert("database", Value::Bool(short.database));
    left.insert("uploads", number(short.uploads));
    left.insert("folders", number(short.folders));
    Value::Object(left)
}

/// The manifest's `watch` and `watch_left_out` at their longest for these slots, to keep their room
pub(crate) fn at_most(listed: &Listed) -> (Value, Value) {
    let (mut watch, mut left_out) = (Object::new(), Object::new());
    for slot in &listed.slots {
        let saved = Value::Str("0000-00-00T00:00:00.000000+00:00".to_owned());
        let most = u64::MAX;
        watch.insert(slot.slot.clone(), entry(saved, Value::Null, most, most));
        let short = Shortfall {
            uploads: most,
            folders: most,
            ..Shortfall::default()
        };
        left_out.insert(slot.slot.clone(), left(short));
    }
    (Value::Object(watch), Value::Object(left_out))
}

/// What the manifest says of the receiver's data, and what of it isn't as it is there
#[derive(Default)]
pub(crate) struct Taken {
    pub(crate) watch: Object,
    pub(crate) left_out: Object,
    pub(crate) short: BTreeMap<String, Shortfall>,
}

/// Where the receiver's part is written
struct Out<'a, 'p> {
    archive: &'a mut Archive<'p>,
    names: &'a mut Names,
    /// What the manifest comes to at most, with all that was settled on
    manifest: Manifest,
}

impl Out<'_, '_> {
    /// Writes a file that is ready, where there is still room for it: it may have grown since there was
    fn put(&mut self, name: String, size: u64, from: &mut dyn Read) -> Result<bool, BackupError> {
        if !self.archive.fits(&name, size, self.manifest.bytes) {
            return Ok(false);
        }
        self.archive.put_member(self.names, name, size, from, 0)?;
        Ok(true)
    }
}

/// Writes what was settled on into the archive. Only a fault in the writing is an error
pub(crate) fn add(
    listed: Listed,
    archive: &mut Archive<'_>,
    names: &mut Names,
    manifest: Manifest,
    ring: &Keyring,
    database: &[PathBuf],
    work: &Work<'_>,
) -> Result<Taken, BackupError> {
    let mut taken = Taken::default();
    let limits = archive.limits;
    let mut theirs = Theirs::new(limits.time, limits.watch_time);
    let mut into = Out {
        archive,
        names,
        manifest,
    };
    for mut slot in listed.slots {
        let (mut counts, mut saved) = (Value::Null, None);
        if let Some(name) = slot.database.take()
            && let Some(top) = &listed.top
        {
            // replaced whole by the receiver, so what is read is one moment of it
            match ordinary(top, below(&name), database) {
                Ok(None) => {}
                Err(_) => slot.short.database = true,
                Ok(Some((file, found))) if found.len() > limits.watch_db => {
                    reached("reading");
                    let size = found.len();
                    if let Some((copy, mut from)) = copied(file, size, work)? {
                        slot.short.database = !into.put(name, size, &mut from)?;
                        work.held.remove(copy)?;
                    } else {
                        slot.short.database = true;
                    }
                }
                Ok(Some((file, found))) => {
                    reached("reading");
                    match whole(file, found.len(), limits.watch_db) {
                        None => slot.short.database = true,
                        Some(bytes) => {
                            let size = bytes.len() as u64;
                            if !into.put(name, size, &mut bytes.as_slice())? {
                                slot.short.database = true;
                            } else {
                                match counts_of(bytes, ring, &mut theirs) {
                                    Err(_) => slot.short.uncounted = true,
                                    Ok(None) => {}
                                    Ok(Some((rows, mark))) => {
                                        counts = manifest::sealed_counts(&rows, ring)?;
                                        saved = mark;
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        // counts there is no room for are not said
        if let Value::Str(sealed) = &counts {
            let bytes = into.manifest.bytes.saturating_add(sealed.len() as u64);
            if into.archive.fits_manifest(bytes) {
                into.manifest.bytes = bytes;
            } else {
                counts = Value::Null;
            }
        }
        let (mut uploads, mut after) = (0, 0);
        for upload in slot.raw {
            let (true, Some(top)) = (upload.taken, &listed.top) else {
                slot.short.uploads += 1;
                continue;
            };
            let name = upload.name;
            // one that came after the last save is folded in when the receiver starts
            let came_after = saved
                .as_ref()
                .is_none_or(|mark| upload_stamp(&name) > *mark);
            let written = match ordinary(top, below(&name), database) {
                // gone since it was listed
                Ok(None) => continue,
                Ok(Some((file, found))) => {
                    reached("reading");
                    match whole(file, found.len(), MOST_UPLOAD) {
                        Some(bytes) => into.put(name, bytes.len() as u64, &mut bytes.as_slice())?,
                        None => false,
                    }
                }
                Err(_) => false,
            };
            if written {
                uploads += 1;
                after += u64::from(came_after);
            } else {
                slot.short.uploads += 1;
            }
        }
        let saved = saved.as_deref().and_then(saved_at);
        let saved = saved.map_or(Value::Null, Value::Str);
        let key = slot.slot.clone();
        taken
            .watch
            .insert(key.clone(), entry(saved, counts, uploads, after));
        let short = slot.short;
        if short.database || short.uploads > 0 || short.folders > 0 {
            taken.left_out.insert(key.clone(), left(short));
        }
        if short != Shortfall::default() {
            taken.short.insert(key, short);
        }
    }
    Ok(taken)
}
