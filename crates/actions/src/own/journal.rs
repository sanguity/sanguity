//! Journal entries, their photos and the spots they are of

use std::io::{self, Read as _};
use std::sync::Arc;

use pycompat::json::{Object, Value};
use records::import::{Open, OpenError};
use records::read::photo::{self, PhotoError, Removed};
use records::read::picture::{self, kind_of};
use records::snapshot::rows::{JournalPhotoRow, Rows};
use records::wall::{Look, Looked, WallError};
use store::files::{MOST_PHOTO, Name, open_sealed};
use store::rows::ProfileId;
use store::rows::entries::journal_photos;
use store::rows::people::Role;
use store::tx::{Read, Write};
use vault::stream::Sealer;
use zeroize::Zeroizing;

use super::{act, readable, refused, unsaid, who, wrong};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, later};
use crate::uploads::{Written, random_name};

/// The photos that wait for their entry at once
const PENDING_MOST: usize = 30;
/// How long a photo waits for its entry, in seconds
const PENDING_FOR: i64 = 86_400;
/// How much larger a picture may be without its notes: the block that says which way up it is, written anew
const TURNED: usize = 64;

const NO_PHOTO: &str = "That photo isn't here.";
// ------------------------------------------------------------ the entries

/// Whether every row of `table` could be read whole
fn read_whole(rows: &Rows, table: &str) -> bool {
    rows.unread.iter().all(|(unread, _, _)| unread != table)
}

/// Adds an entry. `fields` are the form's, as they are sent: `kind`, `t`, `title`, `severity`, `note`, `med`, `where`,
/// `group`, `photos` (each `id`, `alt` and the name of its `spot`), `mood` and `energy`
pub fn add(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _fields: &Object,
) -> Result<Done<i64>, ActionError> {
    later()
}

/// Replaces an entry with `fields`, all of them, as [`add`] takes them. The photos it names no more are deleted. `was`:
/// the version the page showed; with none it isn't held to one
pub fn change(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _fields: &Object,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// Removes an entry with its photos, whose files go once that is saved, and its links to documents. `was`: as for
/// [`change`]
pub fn remove(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _id: i64,
    _was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    later()
}

/// The entries as they are listed, oldest first, each with its version; those of `ids` alone where some are given
pub fn entries(
    _d: &Desk,
    _c: &Call<'_>,
    _p: ProfileId,
    _ids: Option<&[i64]>,
) -> Result<Vec<Value>, ActionError> {
    later()
}

/// The medications an entry can be linked to, by name
pub fn medications(_d: &Desk, _c: &Call<'_>, _p: ProfileId) -> Result<Vec<String>, ActionError> {
    later()
}

// ------------------------------------------------------------ its photos

/// Removes a photo's row, and its file once that is saved
fn drop_photo(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    photo: &JournalPhotoRow,
) -> Result<(), ActionError> {
    journal_photos::delete(w, p, photo.id)?;
    // one whose name can't be read stays, and a start that finds it named by no row removes it
    if let Some(file) = Name::parse(&photo.file) {
        w.remove_after(d.store().folder().photo(p.0, &file));
    }
    Ok(())
}

/// Removes the photos that wait for an entry since over a day: their form was closed. Nothing goes where a photo's row
/// couldn't be read, nor on a phone, whose database may say so of one that is saved
fn sweep(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    rows: &mut Rows,
) -> Result<(), ActionError> {
    if w.of_a_phone() || !read_whole(rows, "journal_photos") {
        return Ok(());
    }
    let before = c.seconds().saturating_sub(PENDING_FOR);
    let old = |photo: &JournalPhotoRow| photo.entry_id.is_none() && photo.created < before;
    for photo in rows.journal_photos.iter().filter(|photo| old(photo)) {
        drop_photo(d, w, p, photo)?;
    }
    rows.journal_photos.retain(|photo| !old(photo));
    Ok(())
}

/// A photo that waits for its entry
pub struct Photo {
    pub id: i64,
    /// `jpeg`, `png` or `webp`
    pub kind: &'static str,
    pub bytes: i64,
    /// What was taken out of it, in words
    pub removed: Vec<&'static str>,
}

/// A photo an entry lists, and its media type
pub struct Shown {
    pub data: Vec<u8>,
    pub media: &'static str,
}

unsaid!(Photo, Shown);

fn too_big(most: u64) -> ActionError {
    let most = most / (1 << 20);
    refused(
        Kind::TooBig,
        format!("That photo is too big: a photo can be at most {most} MB."),
    )
}

fn kind_name(kind: picture::Kind) -> Option<&'static str> {
    match kind {
        picture::Kind::Jpeg => Some("jpeg"),
        picture::Kind::Png => Some("png"),
        picture::Kind::Webp => Some("webp"),
        _ => None,
    }
}

/// A picture as the helper is given it
struct Sent(Zeroizing<Vec<u8>>);

impl Open for Sent {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, buf: &mut [u8]) -> Result<usize, OpenError> {
        // a place past what an address can say is past the end
        let at = usize::try_from(at).unwrap_or(usize::MAX);
        let from = self.0.get(at..).unwrap_or_default();
        let count = from.len().min(buf.len());
        buf.iter_mut().zip(from).for_each(|(to, from)| *to = *from);
        Ok(count)
    }
}

/// Reads a picture, no further than a byte past `most`, which is refused. `length`: as the request says it, refused
/// before anything is read
pub(crate) fn read_picture(
    length: Option<u64>,
    from: &mut dyn io::Read,
    most: u64,
) -> Result<Zeroizing<Vec<u8>>, ActionError> {
    if length.is_some_and(|length| length > most) {
        return Err(too_big(most));
    }
    let mut data = Zeroizing::new(Vec::new());
    let read = from.take(most.saturating_add(1)).read_to_end(&mut data);
    let read = read.map_err(store::error::StoreError::from)?;
    if u64::try_from(read).unwrap_or(u64::MAX) > most {
        return Err(too_big(most));
    }
    if data.is_empty() {
        return Err(wrong("That file is empty."));
    }
    Ok(data)
}

/// A picture without where it was taken and its other notes, as the program's helper gives it. What it gives is looked
/// at again here: a picture of another kind, or one with anything left to take out, is refused. Never under the write
/// lock
pub(crate) fn without_notes(
    d: &Desk,
    data: Zeroizing<Vec<u8>>,
) -> Result<photo::Taken, ActionError> {
    let kind = match kind_of(&data) {
        Some(kind) if kind_name(kind).is_some() => kind,
        Some(picture::Kind::Heic) => return Err(wrong(PhotoError::Heic.said())),
        Some(picture::Kind::Gif) => return Err(wrong(PhotoError::Gif.said())),
        _ => return Err(wrong(PhotoError::NotAPhoto.said())),
    };
    let most = data.len().saturating_add(TURNED);
    let failed = |error: &WallError| {
        let kind = match error {
            // a file of this kind is refused in these words alone
            WallError::Said(_) => return wrong(PhotoError::NotAPhoto.said()),
            WallError::TooBig(_) => Kind::TooBig,
            WallError::Busy { .. } | WallError::GaveWay => Kind::Busy,
            WallError::Stopped => Kind::Conflict,
            // what one says as it breaks is of an import
            WallError::Refused | WallError::Late | WallError::Crashed { .. } => {
                let words = WallError::Refused.said(d.edition);
                return refused(Kind::Unprocessable, words);
            }
        };
        refused(kind, error.said(d.edition))
    };
    let looked = d.helper().look(&[Arc::new(Sent(data))], Look::Picture);
    let looked = looked.map_err(|error| failed(&error))?;
    let Looked::Picture {
        data,
        kind: said,
        removed,
    } = looked
    else {
        return Err(failed(&WallError::Refused));
    };
    let again = photo::taken(&data).ok(); // weakened: one that is no picture is refused with the rest, below
    let clean = again.is_some_and(|again| again.data == data && again.kind == kind);
    if !clean || said != kind || data.len() > most {
        return Err(failed(&WallError::Refused));
    }
    Ok(photo::Taken {
        data,
        kind,
        removed,
    })
}

/// What was taken out, in words and in their order
fn taken_out(removed: &[Removed]) -> Vec<&'static str> {
    [
        (Removed::Location, "where it was taken (GPS location)"),
        (Removed::Camera, "the camera or phone it was taken with"),
        (Removed::Time, "when it was taken"),
        (Removed::Other, "other details saved in the file"),
    ]
    .into_iter()
    .filter(|(of, _)| removed.contains(of))
    .map(|(_, words)| words)
    .collect()
}

/// A picture's file, sealed under a name of its own in the profile's folder, and the row that names it
fn keep_photo(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    taken: &photo::Taken,
    files: &mut Written<'_>,
    (entry, spot): (Option<i64>, Option<i64>),
    (by, at): (Option<i64>, i64),
) -> Result<Photo, ActionError> {
    let kind = kind_name(taken.kind).ok_or(ActionError::Unreadable)?;
    let file = format!("{}.img", random_name()?);
    let name = Name::parse(&file).ok_or(ActionError::Unreadable)?;
    let path = d.store().folder().photo(p.0, &name);
    files.seal(&path, d.store().keys(), |to| {
        Ok(Sealer::write(to, &taken.data)?)
    })?;
    let bytes = i64::try_from(taken.data.len()).unwrap_or(i64::MAX);
    let new = journal_photos::New {
        id: None,
        entry_id: entry,
        file: &file,
        kind,
        bytes,
        created: at,
        created_by: by,
        spot_id: spot,
    };
    Ok(Photo {
        id: journal_photos::insert(w, p, &new)?,
        kind,
        bytes,
        removed: taken_out(&taken.removed),
    })
}

/// Takes a photo for an entry about to be saved, which then names it. `from` is read no further than a byte past the
/// most a photo may be ([`Desk::set_photo_most`]); `length` is what the request says it is
pub fn add_photo(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    length: Option<u64>,
    from: &mut dyn io::Read,
) -> Result<Done<Photo>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    let data = read_picture(length, from, d.photo_most())?;
    let taken = without_notes(d, data)?;
    act(d, c, p, |w| {
        let mut rows = d.only(w, p, &["journal_photos"])?;
        sweep(d, w, c, p, &mut rows)?;
        let waiting = rows.journal_photos.iter();
        let waiting = waiting.filter(|photo| photo.entry_id.is_none()).count();
        if waiting >= PENDING_MOST {
            return Err(refused(
                Kind::Conflict,
                "Too many photos are waiting for their entry to be saved. Save or cancel that entry first.",
            ));
        }
        let made = (who(c).0, c.seconds());
        keep_photo(d, w, p, &taken, &mut Written::of(w), (None, None), made)
    })
}

/// A photo an entry lists
pub fn photo(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Shown, ActionError> {
    d.see(c, p, Role::Viewer, |r: &Read<'_>| {
        let none = || refused(Kind::Gone, NO_PHOTO);
        let row = readable(journal_photos::get(r, p, id))?;
        let row = row.filter(|row| row.entry_id.is_some()).ok_or_else(none)?;
        let name = Name::parse(&row.file).ok_or(ActionError::Unreadable)?;
        let path = d.store().folder().photo(p.0, &name);
        if !path.is_file() {
            return Err(none());
        }
        Ok(Shown {
            data: open_sealed(&path, d.store().keys(), MOST_PHOTO)?,
            media: match row.kind.as_str() {
                "jpeg" => "image/jpeg",
                "png" => "image/png",
                "webp" => "image/webp",
                _ => "application/octet-stream",
            },
        })
    })
}
