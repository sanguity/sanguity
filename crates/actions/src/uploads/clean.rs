//! What a start removes: the uploads nothing will finish, and the files no upload owns

use std::collections::{HashMap, HashSet};
use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};

use pycompat::date::DateTime;
use pycompat::json::Value;
use pycompat::zone::Zone;
use records::import::IMPORTERS;
use store::activity::System;
use store::profiles::id_of;
use store::rows::ProfileId;
use store::rows::install::{jobs, uploads};
use store::rows::people::profiles;
use store::tx::Read;

use super::{
    DISCARDED, READY, RECEIVING, UploadId, delete_files, documents_at, folder, open_job, pending,
    receiving, remove_folder, resolved,
};
use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::ActionError;
use crate::gate::{self, Need};

/// An upload nothing has taken for this long is left over, in seconds
const STALE: i64 = 86_400;

/// Whether an importer is one whose review chooses what of a file is saved: its import doesn't hold the file
fn chooses(importer: Option<&str>) -> bool {
    IMPORTERS
        .iter()
        .any(|one| one.flags.chooses.is_some() && Some(one.name) == importer)
}

/// The folders a profile's stored documents are in, each with the names there that lead to one: every folder above a
/// document, and what of it is on the way there
type Documents = HashMap<PathBuf, HashSet<OsString>>;

/// None where a document can't be told
fn documents_in(d: &Desk, r: &Read<'_>, p: ProfileId) -> Option<Documents> {
    let mut found = Documents::new();
    // weakened: where one can't be read or opened, nothing of the profile is removed
    for path in documents_at(d, r, p).ok()? {
        found.entry(path.clone()).or_default();
        let mut below = path.as_path();
        while let (Some(above), Some(name)) = (below.parent(), below.file_name()) {
            let names = found.entry(above.to_owned()).or_default();
            names.insert(name.to_owned());
            below = above;
        }
    }
    Some(found)
}

/// The ready uploads of `p` that nothing holds any more: read once and now used by no job, or never read and a day old;
/// none with a document stored in it
fn orphaned(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    before: i64,
    documents: &Documents,
) -> Result<Vec<UploadId>, ActionError> {
    let jobs = jobs::of_profile(r, p)?.collect::<Result<Vec<_>, _>>()?;
    let mut found = Vec::new();
    for upload in uploads::of_profile(r, p)? {
        let upload = upload?;
        // one without a list of its files can't be told
        if upload.state != READY || upload.manifest.is_none() {
            continue;
        }
        let read = jobs.iter().filter(|job| job.upload_id == upload.id);
        let never = read.clone().next().is_none();
        if never && (upload.put_back != 0 || upload.created >= before) {
            continue;
        }
        let mut held = jobs
            .iter()
            .any(|job| job.aside == Some(upload.id) && open_job(&job.state));
        for job in read {
            let saved = job.state == "done" && job.import_id.is_some();
            let chosen = chooses(job.importer.as_deref());
            // a file chosen from by an earlier version is kept with its import: its job doesn't name the files
            let names_files = || {
                let summary = job.summary.as_ref().and_then(|sealed| r.open(sealed).ok()); // weakened: as none
                matches!(summary.map(|kept| kept.0), Some(Value::Object(o)) if o.get("files").is_some())
            };
            held |= open_job(&job.state) || (saved && (!chosen || !names_files()));
        }
        let folder = resolved(&folder(d, p, UploadId(upload.id)));
        if !held && !documents.contains_key(&folder) {
            found.push(UploadId(upload.id));
        }
    }
    Ok(found)
}

/// The uploads still receiving since before `before`; one whose row can't be read stays
fn stale(r: &Read<'_>, p: ProfileId, before: i64) -> Result<Vec<UploadId>, ActionError> {
    let all = uploads::of_profile(r, p)?.filter_map(Result::ok); // weakened: one that can't be read stays
    let old = all.filter(|upload| upload.state == RECEIVING && upload.created < before);
    Ok(old.map(|upload| UploadId(upload.id)).collect())
}

/// The folders of `p`'s uploads that have a file to keep; None where that can't be told
fn live(r: &Read<'_>, p: ProfileId) -> Option<HashSet<i64>> {
    let mut found = HashSet::new();
    for upload in uploads::of_profile(r, p).ok()? {
        // weakened: where a row can't be read, no folder of the profile is removed
        let upload = upload.ok()?; // weakened: as above
        if upload.state != DISCARDED {
            found.insert(upload.id);
        }
    }
    Some(found)
}

/// The names of the files an upload's folder is to keep: those its rows have, those its manifest lists and those a
/// stored document is in. None where any of that can't be told
fn named(
    d: &Desk,
    r: &Read<'_>,
    p: ProfileId,
    up: UploadId,
    documents: &Documents,
) -> Option<HashSet<OsString>> {
    let mut found = HashSet::new();
    for file in pending(r, p, up).ok()? {
        // weakened: where a file's row can't be read, no file of the folder is removed
        found.insert(file.file.into());
    }
    let row = uploads::get(r, p, up.0).ok()??; // weakened: as above
    match &row.manifest {
        Some(sealed) => {
            let Value::Array(entries) = r.open(sealed).ok()?.0 else {
                // weakened: as above
                return None;
            };
            for entry in &entries {
                let Value::Object(entry) = entry else {
                    return None;
                };
                let Some(Value::Str(file)) = entry.get("f") else {
                    return None;
                };
                found.insert(file.into());
            }
        }
        None if row.state == READY => return None,
        None => {}
    }
    if let Some(names) = documents.get(&resolved(&folder(d, p, up))) {
        found.extend(names.iter().cloned());
    }
    Some(found)
}

/// Whether `path` is a folder itself, not a link to one
fn own_folder(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|found| found.is_dir())
}

/// Removes what no upload owns in the folder of a profile's uploads: the folders that are no live upload's, and in a
/// live one's the ordinary files nothing names. No link is followed or removed, and an upload being added to or
/// finished is passed over
fn tidy(d: &Desk, p: ProfileId, uploads: &Path, documents: &Documents) -> Result<(), ActionError> {
    if !own_folder(uploads) {
        return Ok(());
    }
    let (Some(live), Ok(entries)) = (
        d.store().read(|r| Ok::<_, ActionError>(live(r, p)))?,
        fs::read_dir(uploads),
    ) else {
        return Ok(());
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let path = entry.path();
        if !own_folder(&path) {
            continue;
        }
        if name.to_string_lossy().starts_with(".discarding-") {
            fs::remove_dir_all(&path).ok(); // weakened: tried again at the next start
            continue;
        }
        let Some(id) = name.to_str().and_then(id_of) else {
            remove_folder(&path);
            continue;
        };
        let done = d.unless_working(p.0, id, || {
            if !live.contains(&id) {
                remove_folder(&path);
                return Ok(());
            }
            tidy_files(d, p, UploadId(id), &path, documents)
        });
        done.transpose()?;
    }
    Ok(())
}

/// [`tidy`] within one live upload's folder
fn tidy_files(
    d: &Desk,
    p: ProfileId,
    up: UploadId,
    path: &Path,
    documents: &Documents,
) -> Result<(), ActionError> {
    let named = d
        .store()
        .read(|r| Ok::<_, ActionError>(named(d, r, p, up, documents)))?;
    let (Some(named), Ok(files)) = (named, fs::read_dir(path)) else {
        return Ok(());
    };
    for file in files.flatten() {
        let ordinary = file.file_type().is_ok_and(|kind| kind.is_file());
        if ordinary && !named.contains(&file.file_name()) {
            fs::remove_file(file.path()).ok(); // weakened: tried again at the next start
        }
    }
    Ok(())
}

/// A start, and its sweeps, as the program that makes them
fn start<'a>(now: DateTime, zone: &'a Zone) -> Call<'a> {
    Call {
        by: By::Program(System::StartUp),
        still: &|_| Ok(()),
        now,
        zone,
    }
}

/// Every profile whose row can be read
fn every_profile(d: &Desk) -> Result<Vec<ProfileId>, ActionError> {
    d.store().read(|r| {
        let all = profiles::all(r)?.filter_map(Result::ok); // weakened: one that can't be read is left
        Ok::<_, ActionError>(all.map(|profile| ProfileId(profile.id)).collect())
    })
}

/// The uploads still receiving a day after they were begun go, rows, files and all, and are counted: one still being
/// sent to then is refused from there on. Each is its own write. This alone of [`clean`] may run while the app does, as
/// 0.4.2 runs it every hour
pub fn sweep_stale(d: &Desk, now: DateTime) -> Result<u64, ActionError> {
    let zone = Zone::utc();
    let call = start(now, &zone);
    let before = call.seconds().saturating_sub(STALE);
    let mut gone = 0;
    for p in every_profile(d)? {
        for up in d.store().read(|r| stale(r, p, before))? {
            let swept = gate::act(d, &call, Need::Nobody, |w| {
                // it may have been finished or discarded since it was listed
                if receiving(w, p, up).is_err() {
                    return Ok(false);
                }
                delete_files(w, p, up)?;
                uploads::delete(w, p, up.0)?;
                let folder = folder(d, p, up);
                w.after_commit(move || remove_folder(&folder));
                Ok(true)
            })?;
            gone += u64::from(swept.value);
        }
    }
    Ok(gone)
}

/// For a start, once, before anything writes; on a phone after what was moved has been placed again, and only where
/// 0.4.2's `may_clear` would say that what the database says may be gone by to remove anything.
///
/// The uploads left over from a day ago go ([`sweep_stale`]), and are counted; those nothing holds are discarded; and
/// every folder and file that no upload owns is removed. Where a profile's stored documents can't be told, nothing of
/// it but what the sweep takes goes
pub fn clean(d: &Desk, now: DateTime) -> Result<u64, ActionError> {
    let gone = sweep_stale(d, now)?;
    let zone = Zone::utc();
    let call = start(now, &zone);
    let before = call.seconds().saturating_sub(STALE);
    // read once a profile, for what is held and for what is named
    let read = |p: ProfileId| {
        d.store()
            .read(|r| Ok::<_, ActionError>(documents_in(d, r, p)))
    };
    let mut told = HashMap::new();
    for p in every_profile(d)? {
        let Some(documents) = read(p)? else {
            told.insert(p.0, None);
            continue;
        };
        // where a row of the profile can't be told, what may be held is not guessed at
        let held_by_none = d.store().read(|r| {
            Ok::<_, ActionError>(orphaned(d, r, p, before, &documents).unwrap_or_default())
        })?;
        for up in held_by_none {
            gate::act(d, &call, Need::Nobody, |w| {
                let changes = [
                    uploads::Change::State(DISCARDED),
                    uploads::Change::Manifest(None),
                ];
                uploads::update(w, p, up.0, &changes)?;
                delete_files(w, p, up)
            })?;
        }
        told.insert(p.0, Some(documents));
    }
    let profiles = d.store().folder().data().join("profiles");
    let Ok(entries) = fs::read_dir(profiles) else {
        return Ok(gone);
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        // weakened: a folder that is no profile's number is none of this module's
        let Some(id) = name.to_str().and_then(id_of) else {
            continue;
        };
        let documents = match told.remove(&id) {
            Some(documents) => documents,
            None => read(ProfileId(id))?,
        };
        if let Some(documents) = documents
            && own_folder(&entry.path())
        {
            tidy(d, ProfileId(id), &entry.path().join("uploads"), &documents)?;
        }
    }
    Ok(gone)
}
