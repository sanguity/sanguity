//! The recorded requests of the area `imports`

use std::sync::Arc;

use crate::common::helper::Refusing;
use crate::common::replay::Area;

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    // uploads
    ("GET /api/uploads/limits", "uploads"),
    ("POST uploads", "uploads"),
    ("GET uploads/{}", "uploads"),
    ("PUT uploads/{}/files", "uploads"),
    ("POST uploads/{}/finish", "uploads"),
    ("DELETE uploads/{}", "uploads"),
    // the queue, the review and its answers
    ("POST uploads/{}/import", "the queue"),
    ("GET jobs", "the queue"),
    ("GET jobs/{}", "the review"),
    ("GET jobs/{}/scan/page/{}", "the review of a scan"),
    ("POST jobs/{}/scan", "the review of a scan"),
    ("POST jobs/{}/confirm", "the review's answers"),
    ("POST jobs/{}/discard", "the review's answers"),
    ("POST jobs/{}/reread", "the review's answers"),
    (
        "POST documents/{}/read-results",
        "reading a stored document",
    ),
    // saved imports
    ("GET imports", "the history of imports"),
    ("PUT imports/{}/name", "the history of imports"),
    ("POST imports/{}/undo", "undo"),
    // other areas' actions
    ("POST documents/add", "documents"),
    ("PUT cycle", "cycle tracking"),
    ("GET cycle", "cycle tracking"),
    ("GET appeals", "appeals"),
    ("POST appeals", "appeals"),
    ("POST costs/bills", "costs"),
    ("DELETE costs/bills/{}", "costs"),
    ("POST edits", "corrections"),
    ("DELETE edits/{}", "corrections"),
    ("POST manual", "typed records"),
    ("POST medications/reminders", "medications"),
    ("PUT /api/settings/user/dates.format", "settings"),
    // what is done beside the requests
    ("do jobs", "the queue"),
    ("do start", "what a start does"),
    ("do halfway", "what a stop leaves"),
    ("do stop.reading", "a stop while a job runs"),
    ("do stop.preview-written", "a stop while a job runs"),
    ("do stop.saving", "a stop while a job runs"),
    ("do stop.saving-last", "a stop while a job runs"),
    ("do stop.saved", "a stop while a job runs"),
    ("do upload", "uploads"),
    ("do upload.queued", "uploads and the queue"),
    ("do read_results", "reading a stored document"),
    ("do review.earlier", "a review an earlier version kept"),
    ("do load_build", "a setup build"),
    ("do setup.build", "a setup build"),
    ("do manage.import", "loading an export"),
    ("do profile.create", "loading an export"),
    // what a case changes of the world the next steps run in
    ("archive", "loading an export"),
    ("refused", "loading an export"),
    ("fault", "a full disk, a page's picture that can't be had"),
    ("limits", "uploads"),
    ("ocr.layout", "the review of a scan"),
    ("left", "what a stop leaves"),
    ("review", "a review an earlier version kept"),
    ("temporary", "what a start does"),
    ("upload", "uploads"),
];

pub fn area() -> Area<'static> {
    Area {
        not_yet: NOT_YET,
        ..Area::new(|| Arc::new(Refusing))
    }
}
