//! Uploads: files on their way in, sealed as they are written

pub mod back;
mod clean;
mod finish;
mod ready;
mod room;
mod sealed;

use std::collections::HashSet;
use std::fs::{self, File};
use std::io;
use std::marker::PhantomData;
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, PoisonError};

use pycompat::json::{Int, Value};
use pycompat::text::casefold;
use records::Edition;
use records::read::zip::upload_path;
use records::wall::told;
use store::error::StoreError;
use store::files;
use store::rows::ProfileId;
use store::rows::install::{jobs, upload_files, upload_names, uploads};
use store::rows::people::Role;
use store::rows::records::documents;
use store::tx::{Read, Write};
use vault::key::Keyring;
use vault::stream::Sealer;
use zeroize::Zeroizing;

use room::{Coming, slack};

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, Said};
use crate::gate::{self, Need};

pub use crate::desk::UploadLimits;
pub use crate::done::UploadId;
pub use clean::{clean, sweep_stale};
pub use finish::finish;
pub(crate) use finish::finish_with;
pub(crate) use ready::{ReadyFile, ready_files};
pub(crate) use sealed::SealedFile;

const RECEIVING: &str = "receiving";
const READY: &str = "ready";
const DISCARDED: &str = "discarded";

/// A piece of a file as it arrives
const PIECE: usize = 64 * 1024;

const NO_UPLOAD: &str = "No such upload.";
const WAS_DISCARDED: &str = "This upload was discarded.";
const NOT_SAVED: &str = "There isn't room in the data folder for this file. Nothing was saved: free some space there, \
                         then add it again.";
const PHONE_NOT_SAVED: &str = "There isn't enough space on this phone for this file. Nothing was saved. Free some \
                               space, then add it again.";
const THEIRS: &str = "This upload was started by someone else: start your own.";
/// The most uploads an account has being sent on one profile
const MOST_OPEN: usize = 20;

/// Why a file had no room
fn not_saved(edition: Edition) -> &'static str {
    match edition {
        Edition::Server => NOT_SAVED,
        Edition::Phone => PHONE_NOT_SAVED,
    }
}

/// An upload as the page is told of it
#[derive(Debug)]
pub struct UploadInfo {
    pub id: UploadId,
    /// receiving, ready or discarded
    pub state: String,
    pub created: i64,
    pub files: u64,
    pub bytes: u64,
    /// The paths of its files
    pub paths: Vec<String>,
}

/// A file taken into an upload
#[derive(Debug)]
pub struct Added {
    /// Its path as it is kept
    pub path: String,
    pub bytes: u64,
}

/// The files one write makes: they stay once it is saved, and are removed, after it is rolled back, where it isn't
pub(crate) struct Written<'w> {
    made: Arc<Mutex<Made>>,
    // it can't outlive the write
    _write: PhantomData<&'w ()>,
}

/// Removes what it holds as it is dropped
#[derive(Default)]
struct Made(Vec<PathBuf>);

impl Drop for Made {
    fn drop(&mut self) {
        for file in &self.0 {
            fs::remove_file(file).ok(); // weakened: one that stays is named by no row, and a start removes it
        }
    }
}

impl<'w> Written<'w> {
    /// For the files of `w`. There is nothing to call once it is saved
    pub(crate) fn of(w: &'w Write<'_>) -> Written<'w> {
        let made = Arc::new(Mutex::new(Made::default()));
        let saved = Arc::clone(&made);
        // run only once the write is saved: otherwise it is dropped, and what is held goes with it
        w.after_commit(move || {
            saved
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .0
                .clear()
        });
        Written {
            made,
            _write: PhantomData,
        }
    }

    /// Makes a new private file at `path`, and the folders on the way to it. An error where something is there by that
    /// name, which stays as it is
    pub(crate) fn make(&mut self, path: &Path) -> Result<File, StoreError> {
        if let Some(folder) = path.parent() {
            files::make_folders(folder)?;
        }
        let file = files::new_private(path)?;
        let mut made = self.made.lock().unwrap_or_else(PoisonError::into_inner);
        made.0.push(path.to_owned());
        Ok(file)
    }

    /// Makes a new sealed file at `path` of what `fill` writes, as [`Written::make`] does
    pub(crate) fn seal<F>(&mut self, path: &Path, ring: &Keyring, fill: F) -> Result<(), StoreError>
    where
        F: FnOnce(&mut Sealer<File>) -> Result<(), StoreError>,
    {
        // the name is taken first, and what is sealed is put in its place
        drop(self.make(path)?);
        let sealed = files::writer_sealed(path, ring, fill);
        if sealed.is_err() {
            // nothing of it stays, whether the write goes on or not
            let mut made = self.made.lock().unwrap_or_else(PoisonError::into_inner);
            made.0.retain(|file| file != path);
            fs::remove_file(path).ok(); // weakened: the error that matters is the one returned
        }
        sealed
    }
}

fn refused(kind: Kind, words: impl Into<String>) -> ActionError {
    Said::new(kind, words.into()).into()
}

/// A number as a column holds it
fn column(n: u64) -> i64 {
    i64::try_from(n).unwrap_or(i64::MAX)
}

fn count(n: i64) -> u64 {
    u64::try_from(n).unwrap_or(0)
}

/// A size in words
fn size(n: u64) -> String {
    for (unit, of) in [("GB", 1_u64 << 30), ("MB", 1 << 20), ("KB", 1 << 10)] {
        if n >= of {
            let v = n as f64 / of as f64;
            return if v >= 10.0 || n.is_multiple_of(of) {
                format!("{v:.0} {unit}")
            } else {
                format!("{v:.1} {unit}")
            };
        }
    }
    format!("{n} bytes")
}

fn too_many(limits: UploadLimits) -> ActionError {
    let most = limits.files;
    refused(
        Kind::TooBig,
        format!("An upload can hold at most {most} files."),
    )
}

fn file_too_big(limits: UploadLimits) -> ActionError {
    let most = size(limits.file_bytes);
    refused(Kind::TooBig, format!("A file can be at most {most}."))
}

fn total_too_big(limits: UploadLimits) -> ActionError {
    let most = size(limits.total_bytes);
    refused(
        Kind::TooBig,
        format!("An upload can hold at most {most} altogether."),
    )
}

/// `rel` as an upload keeps it, or why it takes it not
fn path(rel: &str) -> Result<String, ActionError> {
    upload_path(rel).map_err(|why| refused(Kind::Wrong, why.said(rel)))
}

/// The first of `paths` that is another's name, or names as a file what another names as a folder, whatever the case of
/// their letters
fn clash<'a>(paths: impl IntoIterator<Item = &'a str>) -> Option<&'a str> {
    let (mut names, mut folders) = (HashSet::new(), HashSet::new());
    for path in paths {
        let name = casefold(path);
        if names.contains(&name) || folders.contains(&name) {
            return Some(path);
        }
        let above: Vec<String> = name
            .match_indices('/')
            .filter_map(|(at, _)| name.get(..at).map(str::to_owned))
            .collect();
        if above.iter().any(|folder| names.contains(folder)) {
            return Some(path);
        }
        folders.extend(above);
        names.insert(name);
    }
    None
}

fn clashes(path: &str, edition: Edition) -> ActionError {
    let path = told(path, edition);
    refused(
        Kind::Conflict,
        format!(
            "{path} clashes with another file in this upload (the same name, or a file named like a folder)."
        ),
    )
}

/// The profile's upload `up`: one of another profile is as one that isn't there
fn row(r: &Read<'_>, p: ProfileId, up: UploadId) -> Result<uploads::Row, ActionError> {
    uploads::get(r, p, up.0)?.ok_or_else(|| refused(Kind::Gone, NO_UPLOAD))
}

/// [`row`], where it takes files still
fn receiving(r: &Read<'_>, p: ProfileId, up: UploadId) -> Result<uploads::Row, ActionError> {
    let row = row(r, p, up)?;
    match row.state.as_str() {
        RECEIVING => Ok(row),
        READY => Err(refused(Kind::Conflict, "This upload is finished already.")),
        _ => Err(refused(Kind::Conflict, WAS_DISCARDED)),
    }
}

/// [`receiving`], where the upload is the caller's own: what an account began, it alone adds to and finishes
fn own(
    r: &Read<'_>,
    c: &Call<'_>,
    p: ProfileId,
    up: UploadId,
) -> Result<uploads::Row, ActionError> {
    let row = receiving(r, p, up)?;
    match c.by {
        By::Person { user, .. } if row.created_by != Some(user.0) => {
            Err(refused(Kind::Forbidden, THEIRS))
        }
        _ => Ok(row),
    }
}

fn folder(d: &Desk, p: ProfileId, up: UploadId) -> PathBuf {
    let uploads = d.store().folder().profile(p.0).join("uploads");
    uploads.join(up.0.to_string())
}

/// Sixteen random bytes, as a file's name
pub(crate) fn random_name() -> Result<String, StoreError> {
    let mut random = [0; 16];
    getrandom::fill(&mut random).map_err(|_| vault::error::VaultError::NoRandom)?;
    Ok(random.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// A sealed file being written into an upload's folder, which is there. Nothing of it stays unless it is finished
struct Sealing {
    to: Sealer<File>,
    temporary: Made,
    path: PathBuf,
    name: String,
    size: u64,
}

/// A file of an upload that no row names yet: it is removed as this is dropped, unless it is kept
struct Held {
    made: Made,
    name: String,
    size: u64,
}

impl Held {
    fn keep(mut self) {
        self.made.0.clear();
    }
}

impl Sealing {
    fn new(d: &Desk, p: ProfileId, up: UploadId) -> Result<Sealing, StoreError> {
        let name = random_name()?;
        let folder = folder(d, p, up);
        let temporary = folder.join(format!("{name}.tmp"));
        let file = files::new_private(&temporary)?;
        let temporary = Made(vec![temporary]);
        Ok(Sealing {
            to: Sealer::new(file, d.store().keys().current())?,
            temporary,
            path: folder.join(&name),
            name,
            size: 0,
        })
    }

    fn put(&mut self, bytes: &[u8]) -> Result<(), StoreError> {
        Sealer::write(&mut self.to, bytes)?;
        let more = u64::try_from(bytes.len()).unwrap_or(u64::MAX);
        self.size = self.size.saturating_add(more);
        Ok(())
    }

    /// The file whole and on disk, under its name
    fn finish(self) -> Result<Held, StoreError> {
        self.to.finish()?.sync_all()?;
        for temporary in &self.temporary.0 {
            files::rename_synced(temporary, &self.path)?;
        }
        Ok(Held {
            made: Made(vec![self.path]),
            name: self.name,
            size: self.size,
        })
    }
}

/// What the store failed of, said as `words` where it is that there is no room
fn no_room(error: StoreError, words: &'static str) -> ActionError {
    if error.is_full() {
        refused(Kind::NoRoom, words)
    } else {
        error.into()
    }
}

/// The rows of a receiving upload's files, in the order they came
fn pending(
    r: &Read<'_>,
    p: ProfileId,
    up: UploadId,
) -> Result<Vec<upload_files::Row>, ActionError> {
    let mut found = Vec::new();
    for rowid in upload_names::rows(r, p, up.0)? {
        found.extend(upload_files::get(r, p, rowid)?);
    }
    Ok(found)
}

fn delete_files(w: &Write<'_>, p: ProfileId, up: UploadId) -> Result<(), ActionError> {
    Ok(upload_names::delete(w, p, up.0)?)
}

/// A file's path and size, as a manifest lists them
fn listed(value: &Value) -> Option<(String, u64)> {
    let Value::Object(entry) = value else {
        return None;
    };
    match (entry.get("p"), entry.get("n")) {
        (Some(Value::Str(path)), Some(Value::Int(Int::Small(n)))) => {
            Some((path.clone(), count(*n)))
        }
        _ => None,
    }
}

/// Whether the file at `path` is told to who sent it alone
fn private(path: &str) -> bool {
    path == "prep/only-me.json" || path.ends_with("/prep/only-me.json")
}

/// What an upload holds at most, told to anyone signed in
pub fn limits(d: &Desk, c: &Call<'_>) -> Result<UploadLimits, ActionError> {
    d.store().read(|r| {
        gate::allowed(d, c, r, Need::Nobody)?;
        Ok(d.limits())
    })
}

/// Whether an upload of files of these paths and sizes, kept as they are, would be taken
pub fn fits(d: &Desk, files: &[(&str, u64)]) -> Result<(), ActionError> {
    let limits = d.limits();
    if u64::try_from(files.len()).unwrap_or(u64::MAX) > limits.files {
        return Err(too_many(limits));
    }
    let paths: Vec<String> = files
        .iter()
        .map(|(rel, _)| path(rel))
        .collect::<Result<_, _>>()?;
    if files.iter().any(|(_, bytes)| *bytes > limits.file_bytes) {
        return Err(file_too_big(limits));
    }
    let total = files
        .iter()
        .fold(0_u64, |sum, (_, bytes)| sum.saturating_add(*bytes));
    if total > limits.total_bytes {
        return Err(total_too_big(limits));
    }
    match clash(paths.iter().map(String::as_str)) {
        Some(path) => Err(clashes(path, d.edition)),
        None => Ok(()),
    }
}

pub fn create(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Done<UploadId>, ActionError> {
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let by = match c.by {
            By::Person { user, .. } => Some(user.0),
            By::Program(_) | By::Removed { .. } => None,
        };
        if let Some(by) = by {
            let all = uploads::of_profile(w, p)?;
            let open = all
                .filter_map(Result::ok) // weakened: one that can't be read takes no more files
                .filter(|one| one.state == RECEIVING && one.created_by == Some(by))
                .count();
            if open >= MOST_OPEN {
                return Err(refused(
                    Kind::TooMany,
                    format!(
                        "You have {MOST_OPEN} uploads still being sent on this profile: finish or discard one first."
                    ),
                ));
            }
        }
        let new = uploads::New {
            id: None,
            created: c.seconds(),
            created_by: by,
            state: RECEIVING,
            files: 0,
            bytes: 0,
            manifest: None,
            put_back: 0,
        };
        let id = UploadId(uploads::insert(w, p, &new)?);
        files::make_folders(&folder(d, p, id))?;
        Ok(id)
    })
}

/// Adds the file `rel` from `from`, which is read no further than a byte past what the upload can still take
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    up: UploadId,
    rel: &str,
    from: &mut dyn io::Read,
) -> Result<Done<Added>, ActionError> {
    let limits = d.limits();
    let already = |path: &str| {
        let path = told(path, d.edition);
        refused(Kind::Conflict, format!("{path} is in this upload already."))
    };
    // a clean-up leaves the upload's files alone while this goes on
    let _working = d.working(p.0, up.0);
    // asked before a byte is read, and again under the write lock
    let (rel, name, left) = d.see(c, p, Role::Editor, |r| {
        let rel = path(rel)?;
        let row = own(r, c, p, up)?;
        if count(row.files) >= limits.files {
            return Err(too_many(limits));
        }
        let keys: &Keyring = d.store().keys();
        let folded = format!("{}/{}", up.0, casefold(&rel));
        let name = vault::lookup::file_name(keys.current(), &folded);
        if upload_names::holds(r, p, up.0, &name)? {
            return Err(already(&rel));
        }
        let left = limits.total_bytes.saturating_sub(count(row.bytes));
        Ok((rel, name, left))
    })?;
    let mut coming = Coming::new(d, c, p, up);
    let held = match arrive(d, p, up, limits, left, &mut coming, from) {
        Ok(held) => held,
        Err(error) => {
            // one discarded or finished meanwhile says that
            d.see(c, p, Role::Editor, |r| receiving(r, p, up).map(drop))?;
            return Err(error);
        }
    };
    let bytes = held.size;
    let done = gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let row = own(w, c, p, up)?;
        if count(row.files) >= limits.files {
            return Err(too_many(limits));
        }
        let total = count(row.bytes).saturating_add(bytes);
        if total > limits.total_bytes {
            return Err(total_too_big(limits));
        }
        if upload_names::holds(w, p, up.0, &name)? {
            return Err(already(&rel));
        }
        let new = upload_files::New {
            rowid: None,
            upload_id: up.0,
            name: &name,
            file: &held.name,
            path: &rel,
            bytes: column(bytes),
        };
        upload_files::insert(w, p, &new)?;
        let changes = [
            uploads::Change::Files(row.files.saturating_add(1)),
            uploads::Change::Bytes(column(total)),
        ];
        uploads::update(w, p, up.0, &changes)?;
        Ok(())
    })?;
    held.keep();
    Ok(Done {
        value: Added { path: rel, bytes },
        rev: done.rev,
        changed: done.changed,
        hook_failed: done.hook_failed,
    })
}

/// What `from` gives, sealed into the upload's folder; `left` is what the upload can still take
fn arrive(
    d: &Desk,
    p: ProfileId,
    up: UploadId,
    limits: UploadLimits,
    left: u64,
    coming: &mut Coming<'_>,
    from: &mut dyn io::Read,
) -> Result<Held, ActionError> {
    let words = not_saved(d.edition);
    let failed = |error| no_room(error, words);
    let full = || refused(Kind::NoRoom, words);
    if slack(d).map_err(failed)? == 0 {
        return Err(full());
    }
    // the upload's own folder alone: where what holds it is gone, so is the profile
    files::make_folder(&folder(d, p, up)).map_err(failed)?;
    let mut to = Sealing::new(d, p, up).map_err(failed)?;
    let most = limits.file_bytes.min(left);
    let mut unread = most.saturating_add(1);
    let mut piece = Zeroizing::new(vec![0; PIECE]);
    while unread > 0 {
        let ask = usize::try_from(unread).unwrap_or(PIECE).min(PIECE);
        let into = piece.get_mut(..ask).unwrap_or_default();
        let given = match from.read(into) {
            Ok(0) => break,
            Ok(given) => given,
            Err(error) if error.kind() == io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(failed(error.into())),
        };
        let given = piece.get(..given).unwrap_or_default();
        let more = u64::try_from(given.len()).unwrap_or(u64::MAX);
        unread = unread.saturating_sub(more);
        if to.size.saturating_add(more) > most {
            return Err(if limits.file_bytes <= left {
                file_too_big(limits)
            } else {
                total_too_big(limits)
            });
        }
        if !coming.take(more).map_err(failed)? {
            return Err(full());
        }
        if coming.coming_to_its_upload() > left {
            return Err(total_too_big(limits));
        }
        to.put(given).map_err(failed)?;
    }
    to.finish().map_err(failed)
}

/// An upload as `c` is told of it, whoever asks: `all` with the paths of `listed`. A file that is its sender's alone
/// is told to the account that began the upload, and left out of the counts for another
fn told_of(
    c: &Call<'_>,
    began: Option<i64>,
    mut all: UploadInfo,
    listed: Vec<(String, u64)>,
) -> UploadInfo {
    let theirs = matches!(c.by, By::Person { user, .. } if began != Some(user.0));
    for (path, size) in listed {
        if theirs && private(&path) {
            all.files = all.files.saturating_sub(1);
            all.bytes = all.bytes.saturating_sub(size);
        } else {
            all.paths.push(path);
        }
    }
    all
}

pub fn info(d: &Desk, c: &Call<'_>, p: ProfileId, up: UploadId) -> Result<UploadInfo, ActionError> {
    d.see(c, p, Role::Editor, |r| {
        let row = row(r, p, up)?;
        let listed: Vec<(String, u64)> = match row.state.as_str() {
            RECEIVING => pending(r, p, up)?
                .into_iter()
                .map(|file| {
                    let path = r.open(&file.path).map_err(|_| ActionError::Unreadable)?;
                    Ok((path, count(file.bytes)))
                })
                .collect::<Result<_, ActionError>>()?,
            READY => {
                let sealed = row.manifest.as_ref().ok_or(ActionError::Unreadable)?;
                let manifest = r.open(sealed).map_err(|_| ActionError::Unreadable)?;
                let Value::Array(entries) = manifest.0 else {
                    return Err(ActionError::Unreadable);
                };
                entries
                    .iter()
                    .map(|entry| listed(entry).ok_or(ActionError::Unreadable))
                    .collect::<Result<_, _>>()?
            }
            _ => Vec::new(),
        };
        let sizes = (count(row.files), count(row.bytes));
        Ok(told_of(
            c,
            row.created_by,
            UploadInfo {
                id: up,
                state: row.state,
                created: row.created,
                files: sizes.0,
                bytes: sizes.1,
                paths: Vec::new(),
            },
            listed,
        ))
    })
}

/// `path` with its links followed as far as it is there
fn resolved(path: &Path) -> PathBuf {
    if let Ok(found) = fs::canonicalize(path) {
        return found;
    }
    match (path.parent(), path.file_name()) {
        (Some(parent), Some(name)) => resolved(parent).join(name),
        _ => path.to_owned(),
    }
}

/// Where the profile's stored documents are
fn documents_at(d: &Desk, r: &Read<'_>, p: ProfileId) -> Result<Vec<PathBuf>, ActionError> {
    d.documents_read.fetch_add(1, Ordering::Relaxed);
    let mut found = Vec::new();
    for document in documents::of_profile(r, p)? {
        let path = r
            .open(&document?.path)
            .map_err(|_| ActionError::Unreadable)?;
        found.push(resolved(Path::new(&path)));
    }
    Ok(found)
}

/// Whether a job of `state` is still to read or be answered
fn open_job(state: &str) -> bool {
    matches!(state, "queued" | "running" | "preview")
}

/// Why a person can't remove the upload, where they can't
fn in_use(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    up: UploadId,
) -> Result<Option<&'static str>, ActionError> {
    for job in jobs::of_profile(r, p)? {
        let job = job?;
        if job.upload_id == up.0 && open_job(&job.state) {
            return Ok(Some(
                "An import is reading this upload, or waiting in review: cancel it first.",
            ));
        }
    }
    let folder = resolved(&folder(d, p, up));
    let stored = documents_at(d, r, p)?
        .iter()
        .any(|path| path.starts_with(&folder) && *path != folder);
    Ok(stored
        .then_some("A saved record's document is stored in this upload: remove the record first."))
}

/// Removes an upload's folder: moved aside first, so that it is there whole or not at all. What stays is removed at a
/// start
fn remove_folder(folder: &Path) {
    let name = folder.file_name().unwrap_or_default().to_string_lossy();
    let end = random_name().unwrap_or_default();
    let end = end.get(..8).unwrap_or_default();
    let aside = folder.with_file_name(format!(".discarding-{name}-{end}"));
    let gone = match fs::rename(folder, &aside) {
        Ok(()) => aside,
        Err(_) => folder.to_owned(),
    };
    fs::remove_dir_all(gone).ok(); // weakened: one that stays is removed at a start
}

pub fn discard(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    up: UploadId,
) -> Result<Done<()>, ActionError> {
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        row(w, p, up)?;
        if let Some(why) = in_use(d, w, p, up)? {
            return Err(refused(Kind::Conflict, why));
        }
        let changes = [
            uploads::Change::State(DISCARDED),
            uploads::Change::Manifest(None),
        ];
        uploads::update(w, p, up.0, &changes)?;
        delete_files(w, p, up)?;
        let folder = folder(d, p, up);
        w.after_commit(move || remove_folder(&folder));
        Ok(())
    })
}

// read here until the actions that use them are written
const _: () = {
    let _ = finish_with; // weakened: only names it
    let _ = (ready_files, ReadyFile::open, SealedFile::damaged); // weakened: only names them
    const _: fn(&ReadyFile) -> (usize, bool) = |file| (file.path.len(), file.zip.is_some());
    let _ = Written::of; // weakened: only names it
    let _ = Written::make; // weakened: only names it
    let _ = Written::seal::<fn(&mut Sealer<File>) -> Result<(), StoreError>>; // weakened: only names it
};

#[cfg(test)]
#[path = "../tests/unit/uploads.rs"]
mod tests;
