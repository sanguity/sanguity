//! What has been opened and read

use std::path::Path;

use pycompat::json::{Object, Value};
use records::docs::list::listed;
use store::activity::{self, Action, Once, Session};
use store::rows::access::markers::{self, Marker};
use store::rows::people::Role;
use store::rows::records::documents;
use store::rows::{ProfileId, UserId};
use store::sealed::KeptAscii;
use store::tx::Write;

use crate::call::{By, Call};
use crate::desk::Desk;
use crate::done::{ActionError, Denied, DocId, Done, Kind, Said};
use crate::gate::{self, Need};

/// The most of a document's id that is looked for
const ID: usize = 64;

/// The activity line of a document's opening, once a session
pub fn document(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    doc: &DocId,
) -> Result<Done<()>, ActionError> {
    let By::Person {
        user,
        name,
        session,
        ip,
    } = c.by
    else {
        return Err(Denied::NoProfile.into());
    };
    let id: String = doc.0.chars().take(ID).collect();
    let session = Session {
        sid: session.unwrap_or(0),
        user,
        name,
    };
    let due = d.see(c, p, Role::Viewer, |r| {
        let there = documents::get(r, p, &id)?.is_some();
        let has = activity::logged(r, &session, p, &Action::Document, Some(&id))?;
        Ok(!d.demo && there && !has)
    })?;
    // the records, for the title: read only for a line that is to be written, and before the write, where a phone can't
    // read them
    let title = match due.then(|| d.records(c, p)) {
        Some(Err(ActionError::Denied(denied))) => return Err(denied.into()),
        Some(Ok(Some(records))) => {
            let listed = listed(records.records());
            listed.get(id.as_str()).and_then(|doc| doc.title.clone())
        }
        // records that can't be read stop no opening's line: it names the file
        Some(Ok(None) | Err(_)) | None => None,
    };
    gate::act(d, c, Need::Role(p, Role::Viewer), |w| {
        let row = documents::get(w, p, &id)?;
        let path = row.map(|row| w.open(&row.path)).transpose();
        let path = path.map_err(|_| ActionError::Unreadable)?;
        let path = path.as_deref().map(Path::new);
        let Some(path) = path.filter(|path| path.is_file()) else {
            return Err(Said::new(Kind::Gone, "Document not found.").into());
        };
        let once = Once {
            at: c.seconds(),
            profile: p,
            action: &Action::Document,
            ip,
            key: Some(&id),
            keep_days: gate::keep_days_given(w, &d.given())?,
            demo: d.demo,
        };
        activity::once(w, &session, &once, || {
            let (key, said) = match &title {
                Some(title) => ("title", title.to_string()),
                None => {
                    let file = path.file_name().unwrap_or_default();
                    ("name", file.to_string_lossy().into_owned())
                }
            };
            let mut detail = Object::new();
            detail.insert(key, Value::Str(said));
            Ok::<_, ActionError>(Some(KeptAscii(Value::Object(detail))))
        })?;
        Ok(())
    })
}

fn reach(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    marker: Marker,
    upto: i64,
) -> Result<Done<()>, ActionError> {
    let By::Person { user, .. } = c.by else {
        return Err(Denied::NoProfile.into());
    };
    gate::act(d, c, Need::Role(p, Role::Viewer), |w| {
        Ok(markers::reach(w, marker, user, p, upto, c.seconds())?)
    })
}

/// The records are seen up to the import `upto`
pub fn latest(d: &Desk, c: &Call<'_>, p: ProfileId, upto: i64) -> Result<Done<()>, ActionError> {
    reach(d, c, p, Marker::Records, upto)
}

/// What's new is read up to the import `upto`
pub fn news(d: &Desk, c: &Call<'_>, p: ProfileId, upto: i64) -> Result<Done<()>, ActionError> {
    reach(d, c, p, Marker::News, upto)
}

/// In the caller's transaction: a new member starts at the newest import
pub fn start_in(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    user: UserId,
) -> Result<(), ActionError> {
    Ok(markers::start(w, user, p, c.seconds())?)
}
