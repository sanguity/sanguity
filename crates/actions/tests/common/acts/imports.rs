//! The recorded requests of the area `imports`

use std::io;
use std::path::Path;
use std::sync::Arc;

use actions::desk::{Space, UploadLimits};
use actions::done::UploadId;
use actions::imports::rename;
use actions::{ActionError, By, Call, uploads};
use pycompat::json::{Int, Value};
use records::Edition;
use store::error::StoreError;
use store::rows::install::uploads as rows;
use store::rows::people::profiles;

use super::fixes;
use crate::common::helper::{MOST_ENTRIES, Unzipping};
use crate::common::replay::{Answer, Area, At, Does, Reply};

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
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
    ("POST imports/{}/undo", "undo"),
    // other areas' actions
    ("POST documents/add", "documents"),
    ("PUT cycle", "cycle tracking"),
    ("GET cycle", "cycle tracking"),
    ("GET appeals", "appeals"),
    ("POST appeals", "appeals"),
    ("POST costs/bills", "costs"),
    ("DELETE costs/bills/{}", "costs"),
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
    ("ocr.layout", "the review of a scan"),
    ("left", "what a stop leaves"),
    ("review", "a review an earlier version kept"),
    ("temporary", "what a start does"),
    ("upload", "uploads"),
];

fn int(n: u64) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().collect())
}

/// The answer, or the server's own where the action failed on the disk
fn served(done: Result<Value, ActionError>) -> Result<Reply, ActionError> {
    match done {
        Ok(answer) => Ok(Reply::json(200, answer)),
        Err(ActionError::Store(_)) => Ok(Reply {
            status: 500,
            answer: Answer::Bytes(b"Internal Server Error".to_vec()),
            headers: [
                "cache-control",
                "content-disposition",
                "referrer-policy",
                "x-content-type-options",
                "x-frame-options",
                "x-robots-tag",
            ]
            .map(|name| (name, None))
            .into_iter()
            .chain([("content-type", Some("text/plain; charset=utf-8".to_owned()))])
            .collect(),
        }),
        Err(error) => Err(error),
    }
}

fn upload(at: &At<'_>) -> UploadId {
    let sent = at.parts.first().and_then(|part| part.parse().ok());
    UploadId(sent.unwrap_or(-1))
}

/// A query's value as the server reads it
fn decoded(sent: &str) -> String {
    let mut bytes = sent.bytes();
    let mut out = Vec::new();
    while let Some(byte) = bytes.next() {
        out.push(match byte {
            b'+' => b' ',
            b'%' => {
                let hex: String = bytes.by_ref().take(2).map(char::from).collect();
                u8::from_str_radix(&hex, 16).unwrap_or(b'%')
            }
            other => other,
        });
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn limits_of(limits: UploadLimits) -> Value {
    object([
        ("file_bytes", int(limits.file_bytes)),
        ("total_bytes", int(limits.total_bytes)),
        ("files", int(limits.files)),
    ])
}

fn limits(at: &mut At<'_>) -> Result<Reply, ActionError> {
    served(uploads::limits(at.desk, &at.call).map(limits_of))
}

fn create(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = uploads::create(at.desk, &at.call, at.profile).and_then(|made| {
        let limits = uploads::limits(at.desk, &at.call)?;
        let id = u64::try_from(made.value.0).unwrap_or(0);
        Ok(object([("id", int(id)), ("limits", limits_of(limits))]))
    });
    served(done)
}

fn info(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = uploads::info(at.desk, &at.call, at.profile, upload(at));
    served(done.map(|info| {
        let paths = info.paths.into_iter().map(Value::Str).collect();
        object([
            ("id", int(u64::try_from(info.id.0).unwrap_or(0))),
            ("state", Value::Str(info.state)),
            ("created", Value::Int(Int::Small(info.created))),
            ("files", int(info.files)),
            ("bytes", int(info.bytes)),
            ("paths", Value::Array(paths)),
        ])
    }))
}

fn add(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let path = decoded(&at.query("path").unwrap_or_default());
    let body = at.bytes().map_err(|_| ActionError::Unreadable)?;
    let mut from = body.as_slice();
    let up = upload(at);
    let done = uploads::add(at.desk, &at.call, at.profile, up, &path, &mut from);
    served(done.map(|added| {
        let added = added.value;
        object([
            ("path", Value::Str(added.path)),
            ("bytes", int(added.bytes)),
        ])
    }))
}

/// The names the upload's manifest lists its files by: some are drawn as it is finished, and no row holds them
fn listed(at: &At<'_>, up: UploadId) -> Vec<String> {
    let profile = at.profile;
    let read = at.desk.store().read(|r| {
        let sealed = rows::get(r, profile, up.0)?.and_then(|row| row.manifest);
        let opened = sealed.and_then(|sealed| r.open(&sealed).ok()); // weakened: as none
        Ok::<_, StoreError>(opened)
    });
    let Ok(Some(manifest)) = read else {
        return Vec::new();
    };
    let Value::Array(entries) = manifest.0 else {
        return Vec::new();
    };
    entries
        .iter()
        .filter_map(|entry| match entry {
            Value::Object(entry) => match entry.get("f") {
                Some(Value::Str(file)) => Some(file.clone()),
                _ => None,
            },
            _ => None,
        })
        .collect()
}

fn finish(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let up = upload(at);
    let done = uploads::finish(at.desk, &at.call, at.profile, up, true);
    let named = listed(at, up);
    at.drawn.extend(named);
    served(done.map(|done| {
        let info = done.value;
        object([("files", int(info.files)), ("bytes", int(info.bytes))])
    }))
}

fn discard(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = uploads::discard(at.desk, &at.call, at.profile, upload(at));
    served(done.map(|_| object([("ok", Value::Bool(true))])))
}

/// The limits the server's settings are changed to, or back from
fn set_limits(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let Some(Value::Object(set)) = at.step.get("limits") else {
        return Err(ActionError::Unreadable);
    };
    let number = |name| match set.get(name) {
        Some(Value::Int(Int::Small(n))) => u64::try_from(*n).ok(),
        _ => None,
    };
    let unit = number("MB").unwrap_or(1 << 20);
    let default = UploadLimits::of(Edition::Server);
    let bytes = |name, mib| number(name).map_or(mib, |n| n * unit);
    // the entries a zip may list are the reader's own limit
    MOST_ENTRIES.set(number("MAX_ZIP_ENTRIES"));
    at.desk.set_limits(UploadLimits {
        file_bytes: bytes("UPLOAD_MAX_FILE_MB", default.file_bytes),
        total_bytes: bytes("UPLOAD_MAX_TOTAL_MB", default.total_bytes),
        files: number("UPLOAD_MAX_FILES").unwrap_or(default.files),
        zip_ratio: number("UPLOAD_MAX_ZIP_RATIO").unwrap_or(default.zip_ratio),
    });
    Ok(Reply::json(200, Value::Null))
}

fn plenty(_: &Path) -> io::Result<Space> {
    Ok(Space {
        free: u64::MAX,
        total: 0,
    })
}

fn untold(_: &Path) -> io::Result<Space> {
    Err(io::Error::from(io::ErrorKind::Other))
}

fn full(_: &Path) -> io::Result<Space> {
    Ok(Space { free: 0, total: 0 })
}

/// A disk that fails or is full, as the recording made one be. The other faults are of actions not written yet
fn fault(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let name = match at.step.get("fault") {
        Some(Value::Str(name)) => name.as_str(),
        _ => "",
    };
    let on = at.step.get("on") == Some(&Value::Bool(true));
    let rooms = match name {
        "disk.unzip.io" | "disk.unpack.io" => untold,
        "disk.upload" | "disk.unpack" | "disk.rewrite" | "disk.unzip" | "disk.no-room" => full,
        _ => return Ok(Reply::json(200, Value::Null)),
    };
    at.desk.set_room(if on { rooms } else { plenty });
    Ok(Reply::json(200, Value::Null))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

/// `PUT imports/{}/name`, as the route answers it
fn name(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let import = at.parts.first().and_then(|part| part.parse().ok());
    let import: i64 = import.ok_or(ActionError::Unreadable)?;
    let sent = match at.body() {
        Value::Object(body) => body.get("name").cloned().unwrap_or(Value::Null),
        _ => Value::Null,
    };
    let sent = match sent {
        Value::Null => String::new(),
        Value::Str(name) => name,
        // the route takes a text alone, before the action is asked
        _ => {
            let detail = object([
                ("type", text("string_type")),
                ("loc", Value::Array(vec![text("body"), text("name")])),
                ("msg", text("Input should be a valid string")),
            ]);
            let answer = object([("detail", Value::Array(vec![detail]))]);
            return Ok(Reply::json(422, answer));
        }
    };
    // ALLOWED DIFFERENCE, to be taken out with this block: 0.4.2 names a session only on a line written once per session,
    // and the actions' log names the caller's on every line, so the call here has none
    let by = match at.call.by {
        By::Person { user, name, ip, .. } => By::Person {
            user,
            name,
            session: None,
            ip,
        },
        other => other,
    };
    let call = Call {
        by,
        still: at.call.still,
        now: at.call.now,
        zone: at.call.zone,
    };
    let done = rename(at.desk, &call, at.profile, import, &sent)?;
    let answer = object([
        ("id", Value::Int(Int::Small(import))),
        ("label", text(&done.value.label)),
        ("name", done.value.name.as_deref().map_or(Value::Null, text)),
    ]);
    let profile = at.profile;
    let created = at
        .desk
        .store()
        .read(|r| Ok::<_, ActionError>(profiles::get(r, profile)?.map(|row| row.created)))?;
    let rev = done.rev.zip(created);
    let mut reply = Reply::json(200, answer);
    reply.headers = vec![(
        "x-records-rev",
        rev.map(|(rev, created)| format!("{}.{created}", rev.0)),
    )];
    Ok(reply)
}

const DOES: &[(&str, Does)] = &[
    ("PUT imports/{}/name", name),
    ("GET /api/uploads/limits", limits),
    ("POST uploads", create),
    ("GET uploads/{}", info),
    ("PUT uploads/{}/files", add),
    ("POST uploads/{}/finish", finish),
    ("DELETE uploads/{}", discard),
    ("POST edits", fixes::correct),
    ("DELETE edits/{}", fixes::take_back),
    ("limits", set_limits),
    ("fault", fault),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        // not looked at: which upload the fault is of is said by the cycle action that has it, and a request's headers
        // are the route's
        reads: &[
            ("fault", "on"),
            ("fault", "upload"),
            ("PUT uploads/{}/files", "headers"),
        ],
        // a zip is read where it is, and a server's answer names the temporary folder 0.4.2 copied it to
        carried: &[
            (
                "acts/disk step 2",
                "a full disk is said as no room, where 0.4.2 answers that something failed",
            ),
            (
                "acts/disk step 6",
                "what has no room is said of the data folder, not of a temporary folder",
            ),
            ("acts/disk step 26", "the same"),
            (
                "acts/disk step 39",
                "without room for an export's new copy the finish is refused and the upload kept, where 0.4.2 discards it",
            ),
        ],
        ..Area::new(|| Arc::new(Unzipping::default()))
    }
}
