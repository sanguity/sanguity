//! Reading a backup, within its limits. A backup comes from someone else's hands: its members are read one by one,
//! nothing is unpacked here, and no name is used before it has passed.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs::OpenOptions;
use std::io::{self, BufReader, ErrorKind, Read};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use flate2::read::MultiGzDecoder;
use pycompat::json::{self, Int, Object, Value};
use sha2::{Digest, Sha256};
use tar::EntryType;
use vault::error::VaultError;
use vault::key::Keyring;
use vault::manifest::{Mark, holds};
use vault::seal::open_field;

use crate::backup::manifest::{FORMAT, hex, manifest_digest, mark_digest};
use crate::backup::names::{CONTENTS, DATABASE, MANIFEST, SERVER, WATCH, is_slot, within};
use crate::backup::{BackupError, Origin, Over, Shown};
use crate::restore::journal::{HANDED, HANDED_NEW};
use crate::schema::Strictness;

/// The most a header of its own for one member is: its name, and what a writer says beside it
const MOST_PAX: u64 = 64 << 10;
/// The most zeros after the archive's end: a tar is padded to 10,240 bytes
const MOST_PADDING: u64 = 64 << 10;
/// How large a backup may be that is read
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Limits {
    /// Files in it, the manifest among them
    pub members: u64,
    /// Bytes of all of them together
    pub unpacked: u64,
    /// Bytes of one
    pub member: u64,
    /// Bytes of the manifest
    pub manifest: u64,
    /// Bytes of their names, and of the folders' they are in, all of which are held while it is read
    pub names: u64,
    /// How its database is held to the schema
    pub strict: Strictness,
    /// The values a manifest holds, by its commas and opening brackets
    pub values: usize,
    /// How long a database of up to 64 MiB that isn't ours may be asked; each further 64 MiB begun adds as long again
    pub time: Duration,
    /// Bytes of a receiver's database that is read whole, to be counted
    pub watch_db: u64,
    /// How long all the receivers' databases of one backup may be asked, together
    pub watch_time: Duration,
}

impl Limits {
    /// Set so that reading a backup, whatever it holds, takes under 512 MB
    pub fn server() -> Self {
        Self {
            members: 600_000,
            unpacked: 1 << 40,
            // an upload of 4 GiB, sealed, and the database
            member: 5 << 30,
            // with names of 100 bytes the files are at their limit first
            manifest: 112 << 20,
            names: 80 << 20,
            strict: Strictness::Server,
            values: 1_300_000,
            time: Duration::from_secs(60),
            watch_db: 112 << 20,
            watch_time: Duration::from_secs(300),
        }
    }

    /// As [`Limits::server`], under 128 MB
    pub fn phone() -> Self {
        Self {
            members: 150_000,
            unpacked: 32 << 30,
            manifest: 28 << 20,
            names: 18 << 20,
            strict: Strictness::Phone,
            values: 400_000,
            watch_db: 24 << 20,
            ..Self::server()
        }
    }
}

/// A [`Tally`]'s numbers with one more member, and the folders that are new with it
struct Next<'n> {
    members: u64,
    manifest: u64,
    unpacked: u64,
    named: u64,
    folders: Vec<&'n str>,
}

/// What a backup has come to of its limits, member by member: a check counts this as it reads and [`create`] as it
/// writes, so that whatever is made can be taken
///
/// [`create`]: crate::backup::create::create
#[derive(Default, Clone)]
pub(crate) struct Tally {
    members: u64,
    unpacked: u64,
    largest: u64,
    manifest: u64,
    named: u64,
    /// Each folder on the way to a member, by its name
    folders: BTreeSet<String>,
}

impl Tally {
    /// Counts a member of `size` bytes, or says which limit it is over and counts nothing
    pub(crate) fn add(&mut self, limits: &Limits, name: &str, size: u64) -> Result<(), Over> {
        self.add_before(limits, name, size, None)
    }

    /// [`Tally::add`], with room left for a member still to come, by its name and size
    pub(crate) fn add_before(
        &mut self,
        limits: &Limits,
        name: &str,
        size: u64,
        to_come: Option<(&str, u64)>,
    ) -> Result<(), Over> {
        let next = self.next(limits, name, size, to_come)?;
        self.folders
            .extend(next.folders.into_iter().map(str::to_owned));
        (self.members, self.manifest, self.unpacked, self.named) =
            (next.members, next.manifest, next.unpacked, next.named);
        self.largest = self.largest.max(size);
        Ok(())
    }

    /// Whether [`Tally::add_before`] would count it
    pub(crate) fn fits(
        &self,
        limits: &Limits,
        name: &str,
        size: u64,
        to_come: Option<(&str, u64)>,
    ) -> bool {
        self.next(limits, name, size, to_come).is_ok()
    }

    /// What it comes to with one more member
    fn next<'n>(
        &self,
        limits: &Limits,
        name: &'n str,
        size: u64,
        to_come: Option<(&str, u64)>,
    ) -> Result<Next<'n>, Over> {
        let (more, later) = to_come.map_or((0, 0), |(name, size)| (name.len() as u64, size));
        let members = self.members + 1;
        if members + u64::from(to_come.is_some()) > limits.members {
            return Err(Over::Members);
        }
        let manifest = match name {
            MANIFEST => size,
            _ => self.manifest,
        };
        if manifest.max(later) > limits.manifest {
            return Err(Over::Manifest);
        }
        if size.max(later) > limits.member {
            return Err(Over::Member);
        }
        let unpacked = self.unpacked.saturating_add(size);
        if unpacked.saturating_add(later) > limits.unpacked {
            return Err(Over::Unpacked);
        }
        // the names are held until the end, and one archive can say very many long ones
        let folders = name
            .match_indices('/')
            .filter_map(|(at, _)| name.get(..at))
            .filter(|folder| !self.folders.contains(*folder));
        let new: Vec<&str> = folders.collect();
        let named = new.iter().fold(name.len() as u64, |sum, folder| {
            sum.saturating_add(folder.len() as u64)
        });
        let named = self.named.saturating_add(named);
        if named.saturating_add(more) > limits.names {
            return Err(Over::Members);
        }
        Ok(Next {
            members,
            manifest,
            unpacked,
            named,
            folders: new,
        })
    }

    /// How near the nearest limit is, in percent, with the `values` the manifest has
    pub(crate) fn percent(&self, limits: &Limits, values: usize) -> u8 {
        let of = |has: u64, limit: u64| u128::from(has) * 100 / u128::from(limit.max(1));
        let most = [
            of(self.members, limits.members),
            of(self.unpacked, limits.unpacked),
            of(self.largest, limits.member),
            of(self.manifest, limits.manifest),
            of(self.named, limits.names),
            of(values as u64, limits.values as u64),
        ];
        let most = most.into_iter().max().unwrap_or_default();
        u8::try_from(most.min(100)).unwrap_or(100)
    }
}

/// The values of a manifest, told by the commas and brackets that open them
pub(crate) fn values(manifest: &[u8]) -> usize {
    let opens = |byte: &&u8| matches!(byte, b',' | b'[' | b'{');
    manifest.iter().filter(opens).count()
}

/// The longest text out of a database that is parsed as JSON
pub(crate) const MOST_TEXT: usize = 16 << 20;

/// Whether a text out of a database is short enough to be parsed, and has no more than `most` values: what is parsed
/// takes many times its length
pub(crate) fn parsable(text: &str, most: usize) -> bool {
    text.len() <= MOST_TEXT && values(text.as_bytes()) <= most
}

/// A backup whose every member is there, unchanged, under a seal of this install's keys
pub struct Checked<'k> {
    pub(crate) path: PathBuf,
    pub(crate) keys: &'k Keyring,
    pub(crate) limits: Limits,
    /// Each file's SHA-256, by its name
    pub(crate) digests: BTreeMap<String, [u8; 32]>,
    pub(crate) manifest: Object,
    pub(crate) origin: Origin,
}

impl Checked<'_> {
    /// The database's schema, as the manifest says it
    pub fn schema(&self) -> u64 {
        whole(self.manifest.get("schema")).unwrap_or_default()
    }

    /// Whether Sanguity can confirm that it made it: never [`Origin::Changed`], which is refused
    pub fn origin(&self) -> Origin {
        self.origin
    }

    /// Files in it, the manifest not among them
    pub fn files(&self) -> u64 {
        self.digests.len() as u64
    }

    /// When it was made, as the manifest says it
    pub fn created(&self) -> &str {
        match self.manifest.get("created") {
            Some(Value::Str(created)) => created,
            _ => "",
        }
    }
}

impl fmt::Debug for Checked<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Checked")
    }
}

pub(crate) fn unreadable(error: &io::Error) -> BackupError {
    BackupError::Unreadable(error.kind())
}

fn unexpected(name: &str) -> BackupError {
    BackupError::Unexpected(Shown(name.to_owned()))
}

/// Whether a name is one Sanguity gives a member (`backup._safe_name`), and stays in the folder it is put under
fn safe(name: &str) -> bool {
    if name == DATABASE || name == MANIFEST {
        return true;
    }
    let folders = [WATCH, SERVER];
    within(name)
        && name.split_once('/').is_some_and(|(top, below)| {
            CONTENTS.contains(&top)
                || folders.contains(&top) && !(top == WATCH && says_whose(below))
        })
}

/// Whether a name under `watch/` is, by any letter case, the one a restore leaves there last, by which the receiver takes
/// its data, or that one's while it is written. 0.4.2 takes the receiver's databases and uploads into a backup, never this
fn says_whose(below: &str) -> bool {
    let top = below.split('/').next().unwrap_or_default();
    // the one letter such a disk takes for an ASCII one that `lower` leaves
    let top = pycompat::text::lower(top).replace('\u{17f}', "s");
    [HANDED, HANDED_NEW].contains(&top.as_str())
}

/// A member's name as text, or that it isn't: a file's name on a disk need not be
fn text_name(name: Vec<u8>) -> Result<String, BackupError> {
    String::from_utf8(name).map_err(|error| {
        let shown = String::from_utf8_lossy(error.as_bytes()).into_owned();
        BackupError::NotText(Shown(shown))
    })
}

/// The `path` of a header of its own (`x`), if it says one; an error for what would change how the member is read
fn pax_path(records: &[u8]) -> Result<Option<String>, BackupError> {
    const HARMLESS: [&[u8]; 8] = [
        b"mtime", b"atime", b"ctime", b"uid", b"gid", b"uname", b"gname", b"comment",
    ];
    let refused = || unexpected("@PaxHeader");
    let mut rest = records;
    let mut path = None;
    if rest.is_empty() {
        return Err(refused());
    }
    while !rest.is_empty() {
        let space = rest.iter().position(|&b| b == b' ').ok_or_else(refused)?;
        let length: usize = rest
            .get(..space)
            .and_then(|digits| std::str::from_utf8(digits).ok())
            .and_then(|digits| digits.parse().ok())
            .ok_or_else(refused)?;
        // `<length> <key>=<value>\n`
        let record = rest.get(space + 1..length).ok_or_else(refused)?;
        let record = record.strip_suffix(b"\n").ok_or_else(refused)?;
        let equals = record.iter().position(|&b| b == b'=').ok_or_else(refused)?;
        let (key, value) = record.split_at_checked(equals).ok_or_else(refused)?;
        let value = value.get(1..).unwrap_or_default();
        // Python says so before a name that isn't text
        if key == b"path" {
            path = Some(text_name(value.to_vec())?);
        } else if !(HARMLESS.contains(&key) || key == b"hdrcharset" && value == b"BINARY") {
            return Err(refused());
        }
        rest = rest.get(length..).ok_or_else(refused)?;
    }
    Ok(path)
}

/// Reads the archive at `path` through, giving each member to `each`, and returns what `each` made of each by its
/// name. Only ordinary files with names Sanguity gives are taken, none twice, within `limits`, and nothing after the
/// end but zeros
pub(crate) fn walk<T, E: From<BackupError>>(
    path: &Path,
    limits: &Limits,
    mut each: impl FnMut(&str, u64, &mut dyn Read) -> Result<T, E>,
) -> Result<BTreeMap<String, T>, E> {
    let file = OpenOptions::new()
        .read(true)
        // a pipe is not waited for
        .custom_flags(libc::O_NONBLOCK)
        .open(path)
        .map_err(|error| unreadable(&error))?;
    if !file
        .metadata()
        .map_err(|error| unreadable(&error))?
        .is_file()
    {
        return Err(BackupError::Unreadable(ErrorKind::InvalidInput).into());
    }
    let mut tar = tar::Archive::new(MultiGzDecoder::new(BufReader::new(file)));
    let mut found = BTreeMap::new();
    let mut tally = Tally::default();
    let mut long_name = None;
    let mut after_pax = false;
    // raw: a header of its own for a member is read here, within a limit
    for entry in tar.entries().map_err(|error| unreadable(&error))?.raw(true) {
        let mut entry = entry.map_err(|error| unreadable(&error))?;
        let kind = entry.header().entry_type();
        let size = entry.size();
        if kind == EntryType::XHeader {
            if after_pax || size > MOST_PAX {
                return Err(unexpected("@PaxHeader").into());
            }
            let mut records = Vec::new();
            entry
                .read_to_end(&mut records)
                .map_err(|error| unreadable(&error))?;
            if records.len() as u64 != size {
                return Err(BackupError::Unreadable(ErrorKind::UnexpectedEof).into());
            }
            long_name = pax_path(&records)?;
            after_pax = true;
            continue;
        }
        after_pax = false;
        let name = match long_name.take() {
            Some(name) => name,
            None => text_name(entry.path_bytes().into_owned())?,
        };
        if kind != EntryType::Regular || !safe(&name) {
            return Err(unexpected(&name).into());
        }
        // a file that is also a folder can't be put anywhere
        if tally.folders.contains(&name) {
            return Err(unexpected(&name).into());
        }
        let under = |folder: &str| found.contains_key(folder);
        if name
            .match_indices('/')
            .any(|(at, _)| name.get(..at).is_some_and(under))
        {
            return Err(unexpected(&name).into());
        }
        tally
            .add(limits, &name, size)
            .map_err(BackupError::TooLarge)?;
        if found.contains_key(&name) {
            return Err(BackupError::Twice(Shown(name)).into());
        }
        // one cut short is found by the reader as it goes on to the next header, or the end
        let made = each(&name, size, &mut entry)?;
        found.insert(name, made);
    }
    if after_pax {
        return Err(unexpected("@PaxHeader").into());
    }
    // reading to the end also checks gzip's own checksum and length
    let mut rest = tar.into_inner();
    let mut padding = 0;
    let mut buffer = [0; 4096];
    loop {
        let got = match rest.read(&mut buffer) {
            Ok(0) => return Ok(found),
            Ok(got) => got,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(error) => return Err(unreadable(&error).into()),
        };
        padding += got as u64;
        let zeros = buffer.iter().take(got).all(|&byte| byte == 0);
        if !zeros || padding > MOST_PADDING {
            return Err(BackupError::Trailing.into());
        }
    }
}

/// Reads a member to its end, giving each piece to `take`, and returns its SHA-256
pub(crate) fn hashed<E: From<BackupError>>(
    from: &mut dyn Read,
    mut take: impl FnMut(&[u8]) -> Result<(), E>,
) -> Result<[u8; 32], E> {
    let mut hash = Sha256::new();
    let mut buffer = vec![0; 1 << 16];
    loop {
        let got = match from.read(&mut buffer) {
            Ok(0) => break,
            Ok(got) => got,
            Err(error) if error.kind() == ErrorKind::Interrupted => continue,
            Err(error) => return Err(unreadable(&error).into()),
        };
        let piece = buffer.get(..got).unwrap_or_default();
        hash.update(piece);
        take(piece)?;
    }
    Ok(hash.finalize().into())
}

/// A whole number that isn't below 0
pub(crate) fn whole(value: Option<&Value>) -> Option<u64> {
    match value {
        Some(Value::Int(Int::Small(number))) => u64::try_from(*number).ok(),
        _ => None,
    }
}

/// The manifest's JSON, as an object
fn parsed(bytes: &[u8], limits: &Limits) -> Result<Object, BackupError> {
    if values(bytes) > limits.values {
        return Err(BackupError::TooLarge(Over::Manifest));
    }
    let options = json::Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let read = std::str::from_utf8(bytes)
        .ok()
        .and_then(|text| json::read(text, &options).ok())
        .filter(|read| !read.mended);
    match read.map(|read| read.value) {
        Some(Value::Object(manifest)) => Ok(manifest),
        _ => Err(BackupError::OddManifest),
    }
}

/// Whether what a manifest holds has the kinds of value Sanguity writes there (`backup._well_formed`): the files'
/// list of files is returned if it does
fn well_formed(manifest: &Object) -> Option<&Object> {
    fn each(value: Option<&Value>, good: impl Fn(&Value) -> bool) -> bool {
        match value {
            None => true,
            Some(Value::Object(all)) => all.values().all(good),
            Some(_) => false,
        }
    }
    let counts = |value: Option<&Value>| {
        matches!(
            value,
            None | Some(Value::Null | Value::Object(_) | Value::Str(_))
        )
    };
    let number = |value: &Value| whole(Some(value)).is_some();
    let slot = |value: &Value| {
        let Value::Object(slot) = value else {
            return false;
        };
        ["uploads", "after"]
            .iter()
            .all(|key| slot.get(key).is_none_or(number))
            && matches!(slot.get("saved"), None | Some(Value::Null | Value::Str(_)))
            && counts(slot.get("counts"))
    };
    let left_out = |value: &Value| {
        let Value::Object(left) = value else {
            return false;
        };
        ["uploads", "folders"]
            .iter()
            .all(|key| left.get(key).is_none_or(number))
            && matches!(left.get("database"), None | Some(Value::Bool(_)))
    };
    let good = whole(manifest.get("schema")).is_some()
        && matches!(manifest.get("created"), None | Some(Value::Str(_)))
        && match manifest.get("no_watch") {
            None | Some(Value::Null) => true,
            Some(Value::Str(why)) => why == "none" || why == "unseen",
            Some(_) => false,
        }
        && counts(manifest.get("counts"))
        && each(manifest.get("times"), number)
        && each(manifest.get("watch"), slot)
        && each(manifest.get("watch_left_out"), left_out)
        // a slot is the receiver's own ("") or a profile's number: it goes into a path and into what a check says
        && ["watch", "watch_left_out"]
            .iter()
            .all(|key| match manifest.get(key) {
                Some(Value::Object(slots)) => slots.keys().all(|slot| is_slot(slot.as_str())),
                _ => true,
            });
    let Some(Value::Object(files)) = manifest.get("files") else {
        return None;
    };
    let digests = files.values().all(|digest| matches!(digest, Value::Str(_)));
    (digests && good).then_some(files)
}

/// The manifest is under a seal these keys open, and matches it (`backup.seal_state`)
fn sealed(manifest: &Value, keys: &Keyring) -> Result<(), BackupError> {
    let Value::Object(all) = manifest else {
        return Err(BackupError::OddManifest);
    };
    let seal = match all.get("seal") {
        None | Some(Value::Null) => return Err(BackupError::Unsealed),
        Some(Value::Str(seal)) if seal.is_empty() => return Err(BackupError::Unsealed),
        Some(Value::Str(seal)) => seal,
        Some(_) => return Err(BackupError::SealBroken),
    };
    let digest = open_field(keys, seal).map_err(|error| match error {
        VaultError::UnknownKey => BackupError::OtherKey,
        _ => BackupError::SealBroken,
    })?;
    // a digest is what is sealed there; with anything else, none is worked out
    let hex = |byte: u8| matches!(byte, b'0'..=b'9' | b'a'..=b'f');
    if digest.len() != 64 || !digest.bytes().all(hex) {
        return Err(BackupError::SealBroken);
    }
    if digest != manifest_digest(manifest) {
        return Err(BackupError::SealMismatch);
    }
    Ok(())
}

/// What the manifest's mark says. A mark under a key this install lacks is refused, as a seal under one is
pub fn origin(manifest: &Value, keys: &Keyring) -> Result<Origin, BackupError> {
    let Value::Object(all) = manifest else {
        return Err(BackupError::OddManifest);
    };
    let mark = match all.get("mark") {
        None => return Ok(Origin::Unconfirmed),
        Some(Value::Str(mark)) => mark,
        Some(_) => return Ok(Origin::Changed),
    };
    match holds(keys, mark, &mark_digest(manifest)) {
        Mark::Holds => Ok(Origin::Made),
        Mark::Other => Ok(Origin::Changed),
        Mark::NoKey => Err(BackupError::OtherKey),
    }
}

/// Reads the backup at `path` through: every file is there, unchanged, and nothing else is, and the manifest is under a
/// seal of these keys. Nothing is written.
///
/// With a phone's limits it never says [`Origin::Made`]: a phone has its own words for what it asks before a restore
pub fn verify<'k>(
    path: &Path,
    keys: &'k Keyring,
    limits: &Limits,
) -> Result<Checked<'k>, BackupError> {
    let mut manifest = None;
    let mut found = walk(path, limits, |name, size, from| {
        if name != MANIFEST {
            return hashed(from, |_| Ok::<_, BackupError>(()));
        }
        // within its limit, so it is room there is
        let mut bytes = Vec::with_capacity(usize::try_from(size).unwrap_or_default());
        hashed(from, |piece| {
            bytes.extend_from_slice(piece);
            Ok::<_, BackupError>(())
        })?;
        manifest = Some(bytes);
        Ok([0; 32])
    })?;
    found.remove(MANIFEST);
    let manifest = parsed(&manifest.ok_or(BackupError::NotABackup)?, limits)?;
    if whole(manifest.get("format")) != Some(FORMAT.unsigned_abs()) {
        return Err(BackupError::Format);
    }
    let files = well_formed(&manifest).ok_or(BackupError::OddManifest)?;
    let shown = |name: &str| Shown(name.to_owned());
    if let Some(name) = found.keys().find(|name| files.get(name).is_none()) {
        return Err(BackupError::Unlisted(shown(name)));
    }
    for (name, digest) in files.iter() {
        match found.get(name.as_str()) {
            None => return Err(BackupError::Missing(shown(name.as_str()))),
            Some(read) if !matches!(digest, Value::Str(digest) if hex(read) == *digest) => {
                return Err(BackupError::Changed(shown(name.as_str())));
            }
            Some(_) => {}
        }
    }
    if !found.contains_key(DATABASE) {
        return Err(BackupError::NoDatabase);
    }
    let mut manifest = Value::Object(manifest);
    sealed(&manifest, keys)?;
    let origin = match origin(&manifest, keys)? {
        Origin::Changed => return Err(BackupError::SealBroken),
        // a phone's keys come inside the file, so that whoever wrote it could have marked it
        Origin::Made if limits.strict == Strictness::Phone => Origin::Unconfirmed,
        origin => origin,
    };
    let Value::Object(manifest) = &mut manifest else {
        return Err(BackupError::OddManifest);
    };
    // the same as what was read, which is kept
    manifest.remove("files");
    let manifest = std::mem::take(manifest);
    Ok(Checked {
        path: path.to_path_buf(),
        keys,
        limits: *limits,
        digests: found,
        manifest,
        origin,
    })
}
