//! The recorded requests of the area `own` that are for journal entries, family history, follow-ups and requests

use std::ops::ControlFlow;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use actions::done::{JobId, Rev};
use actions::helper::Given;
use actions::own::{Removed, family, followups, journal, requests};
use actions::{ActionError, By, Call, Desk, Done, Helper, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::read::photo::Taken;
use records::wall::{self, Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use store::raw::{self, Cell, Change};
use store::rows::entries::journal_photos;
use store::rows::people::{Role, profiles};
use store::rows::{ProfileId, UserId, versions};
use store::tx::Read;

use crate::common::Made;
use crate::common::desk;
use crate::common::held::{self, parsed};
use crate::common::helper::Refusing;
use crate::common::replay::{Answer as Answered, Area, At, Does, Reply};

/// What a helper gives back in place of the picture without its notes
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Gives {
    Clean,
    /// The picture as it was sent, said to be clean
    TheOriginal,
    /// Another kind than it says
    AnotherKind,
    /// A clean picture of another kind than the one sent
    AnotherPicture,
    /// The same, said to be of the kind sent
    AnotherAsSent,
    /// Clean, and longer than what was sent
    More,
    /// Clean, and longer than what was sent by this many bytes
    Longer(usize),
    /// It has no turn for the picture: a file is being read, or only a page is drawn
    Busy {
        imports: bool,
    },
    /// What it was reading made way
    GaveWay,
    /// What a PDF is answered with
    Pages,
    /// A refusal in words of its own
    Words,
    Nothing,
}

/// Looks at pictures in this process, and at nothing else
pub struct Looking {
    pub gives: Gives,
    /// How many pictures it was given
    pub asked: AtomicUsize,
}

impl Looking {
    pub fn new(gives: Gives) -> Looking {
        Looking {
            gives,
            asked: AtomicUsize::new(0),
        }
    }
}

impl Helper for Looking {
    fn read(
        &self,
        job: &Job,
        files: &[Given],
        on: &mut dyn FnMut(Message),
    ) -> Result<Answer, WallError> {
        Refusing.read(job, files, on)
    }

    fn scan(&self, file: Given, ext: &str) -> Result<Scan, WallError> {
        Refusing.scan(file, ext)
    }

    fn unpack(
        &self,
        zip: Given,
        rules: &Unpack,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Refusing.unpack(zip, rules, within, on)
    }

    fn without_cycle(
        &self,
        xml: Given,
        tracking: bool,
        within: Duration,
        on: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Refusing.without_cycle(xml, tracking, within, on)
    }

    fn look(&self, files: &[Given], ask: Look) -> Result<Looked, WallError> {
        self.asked.fetch_add(1, Ordering::SeqCst);
        let [file] = files else {
            return Err(WallError::Refused);
        };
        let unread = |_| WallError::Refused;
        let size = usize::try_from(file.size().map_err(unread)?).map_err(|_| WallError::Refused)?;
        // a byte more is asked for than there is, and from the middle too
        let mut data = vec![0; size + 1];
        let half = size / 2;
        let (start, end) = data.split_at_mut(half);
        let found = file.read_at(0, start).map_err(unread)?
            + file.read_at(half as u64, end).map_err(unread)?;
        assert_eq!(found, size);
        data.truncate(size);
        let clean = wall::look(&data, ask)?;
        let Looked::Picture {
            data: picture,
            kind,
            removed,
        } = clean
        else {
            return Err(WallError::Refused);
        };
        let taken = |data: Vec<u8>, of: &[u8]| {
            let kind = records::read::picture::kind_of(of).unwrap_or(kind);
            let Taken { removed, .. } = Taken {
                data: Vec::new(),
                kind,
                removed: removed.clone(),
            };
            Ok(Looked::Picture {
                data,
                kind,
                removed,
            })
        };
        let png: &[u8] = b"\x89PNG\r\n\x1a\n";
        let webp: &[u8] = b"RIFF\x12\0\0\0WEBPVP8L\x05\0\0\0\x2f\0\0\0\0\0";
        match self.gives {
            Gives::Clean => taken(picture, &data),
            Gives::TheOriginal => taken(data.clone(), &data),
            Gives::AnotherKind => taken(picture, png),
            Gives::AnotherPicture => taken(webp.to_vec(), webp),
            Gives::AnotherAsSent => taken(webp.to_vec(), &data),
            Gives::More => {
                // a colour profile is kept, so nothing of it tells this from a clean picture but its length
                let mut more = picture;
                let profile = [b"\xff\xe2\x04\x00ICC_PROFILE\0".as_slice(), &[1; 1010]].concat();
                more.splice(2..2, profile);
                let more = records::read::photo::taken(&more).map_err(|_| WallError::Refused)?;
                let more = more.data;
                assert!(more.len() > size + 64);
                taken(more, &data)
            }
            Gives::Longer(by) => {
                // a colour profile of just the length, before the rest
                let pad = (size + by).checked_sub(picture.len() + 16);
                let pad = pad.ok_or(WallError::Refused)?;
                let length = u16::try_from(pad + 14).map_err(|_| WallError::Refused)?;
                let profile = [
                    b"\xff\xe2".as_slice(),
                    &length.to_be_bytes(),
                    b"ICC_PROFILE\0",
                    &vec![1; pad],
                ]
                .concat();
                let mut more = picture;
                more.splice(2..2, profile);
                assert_eq!(more.len(), size + by);
                taken(more, &data)
            }
            Gives::Busy { imports } => Err(WallError::Busy { imports }),
            Gives::GaveWay => Err(WallError::GaveWay),
            Gives::Pages => Ok(Looked::Pages(1)),
            Gives::Words => Err(WallError::Said("Made-up words of a helper's".to_owned())),
            Gives::Nothing => Err(WallError::Crashed { at: String::new() }),
        }
    }

    fn stop(&self, job: JobId) -> bool {
        Refusing.stop(job)
    }
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn failed() -> ActionError {
    Said::new(Kind::Failed, "the step isn't as its request is").into()
}

/// What a request's body holds
fn sent(at: &At<'_>) -> Result<Object, ActionError> {
    match at.body() {
        Value::Object(body) => Ok(body),
        _ => Err(failed()),
    }
}

fn word<'a>(body: &'a Object, key: &str) -> Option<&'a str> {
    match body.get(key) {
        Some(Value::Str(text)) => Some(text),
        _ => None,
    }
}

fn whole(body: &Object, key: &str) -> Option<i64> {
    match body.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn id_of(at: &At<'_>) -> Result<i64, ActionError> {
    let part = at.parts.first().ok_or_else(failed)?;
    part.parse().map_err(|_| failed())
}

/// The profile's revision as an answer's header says it
fn revised<T>(at: &At<'_>, done: &Done<T>, mut reply: Reply) -> Result<Reply, ActionError> {
    let row = at.desk.see(&at.call, at.profile, Role::Viewer, |r| {
        Ok(profiles::get(r, at.profile)?)
    })?;
    let (Some(Rev(rev)), Some(row)) = (done.rev, row) else {
        return Err(failed());
    };
    let rev = format!("{rev}.{}", row.created);
    reply.headers.push(("x-records-rev", Some(rev)));
    Ok(reply)
}

/// The answer with the records as the page loads them
fn with_records<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    mut answer: Object,
) -> Result<Reply, ActionError> {
    let records = at.desk.records(&at.call, at.profile)?.ok_or_else(failed)?;
    let page = std::str::from_utf8(records.page()).map_err(|_| failed())?;
    answer.insert("records", parsed(page).map_err(|_| failed())?);
    revised(at, done, Reply::json(status, Value::Object(answer)))
}

/// The answer with the entries of these numbers as they are listed
fn with_entries<T>(
    at: &At<'_>,
    status: i64,
    done: &Done<T>,
    mut answer: Object,
    ids: &[i64],
) -> Result<Reply, ActionError> {
    let listed = journal::entries(at.desk, &at.call, at.profile, Some(ids))?;
    answer.insert("journal", Value::Array(listed));
    revised(at, done, Reply::json(status, Value::Object(answer)))
}

// ------------------------------------------------------------ the journal

fn add_entry(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = journal::add(at.desk, &at.call, at.profile, &sent(at)?)?;
    let id = done.value;
    with_entries(at, 201, &done, [("id", int(id))].into(), &[id])
}

fn add_group(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = journal::add_group(at.desk, &at.call, at.profile, &sent(at)?)?;
    let ids = Value::Array(done.value.iter().map(|&id| int(id)).collect());
    with_entries(at, 201, &done, [("ids", ids)].into(), &done.value)
}

fn change_entry(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at)?, id_of(at)?);
    let was = word(&body, "was");
    let done = journal::change(at.desk, &at.call, at.profile, id, &body, was)?;
    with_entries(at, 200, &done, [("ok", Value::Bool(true))].into(), &[id])
}

fn remove_entry(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (id, was) = (id_of(at)?, at.query("was"));
    let done = journal::remove(at.desk, &at.call, at.profile, id, was.as_deref())?;
    let answer = [
        ("ok", Value::Bool(true)),
        ("removed", Value::Array(vec![int(id)])),
    ];
    revised(at, &done, Reply::json(200, Value::Object(answer.into())))
}

fn add_photo(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let data = at.bytes().map_err(|_| failed())?;
    // one step sends no length, and is read up to the limit
    let told = at.step.get("headers").is_none();
    let length = u64::try_from(data.len()).ok().filter(|_| told);
    let from = &mut data.as_slice();
    let done = journal::add_photo(at.desk, &at.call, at.profile, length, from)?;
    let photo = done.value;
    let (profile, id) = (at.profile, photo.id);
    let row = at
        .desk
        .store()
        .read(|r| journal_photos::get(r, profile, id))?;
    let file = row.and_then(|row| row.file.strip_suffix(".img").map(str::to_owned));
    at.drawn.extend(file);
    let removed = photo.removed.iter().map(|words| text(words)).collect();
    let answer = [
        ("id", int(photo.id)),
        ("type", text(photo.kind)),
        ("bytes", int(photo.bytes)),
        ("removed", Value::Array(removed)),
    ];
    Ok(Reply::json(201, Value::Object(answer.into())))
}

fn photo(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let id = id_of(at)?;
    let shown = journal::photo(at.desk, &at.call, at.profile, id)?;
    let strict = "default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; \
                  media-src 'self'; script-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; \
                  frame-ancestors 'self'";
    let name = format!("inline; filename=\"photo-{id}\"");
    let headers = [
        ("content-disposition", name),
        ("content-security-policy", strict.to_owned()),
        ("x-frame-options", "SAMEORIGIN".to_owned()),
        ("content-type", shown.media.to_owned()),
    ];
    Ok(Reply {
        status: 200,
        answer: Answered::Bytes(shown.data),
        headers: headers.map(|(name, value)| (name, Some(value))).into(),
    })
}

fn spots(at: &At<'_>, done: &Done<Vec<i64>>) -> Result<Reply, ActionError> {
    with_entries(
        at,
        200,
        done,
        [("ok", Value::Bool(true))].into(),
        &done.value,
    )
}

fn rename_spot(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at)?;
    let name = word(&body, "name").ok_or_else(failed)?;
    let done = journal::rename_spot(at.desk, &at.call, at.profile, id_of(at)?, name)?;
    spots(at, &done)
}

fn merge_spots(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let into = whole(&sent(at)?, "into").ok_or_else(failed)?;
    let done = journal::merge_spots(at.desk, &at.call, at.profile, id_of(at)?, into)?;
    spots(at, &done)
}

fn untag(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = journal::untag(at.desk, &at.call, at.profile, id_of(at)?)?;
    spots(at, &done)
}

// ------------------------------------------------------------ family history

/// The version a change is sent with. A recording names one by what it was there, where its answers give the records by
/// their keys alone: the first time one is sent it stands for the row's as it is now, and from then on for that one
fn version(
    at: &mut At<'_>,
    body: &Object,
    table: &str,
    id: i64,
) -> Result<Option<String>, ActionError> {
    let Some(was) = word(body, "was") else {
        return Ok(None);
    };
    if was.len() != 20 || !was.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Ok(Some(was.to_owned()));
    }
    if let Some(Value::Str(ours)) = at.kept.values.get(was) {
        return Ok(Some(ours.clone()));
    }
    let profile = at.profile;
    let now = at
        .desk
        .store()
        .read(|r| versions::of_row(r, profile, table, id))?;
    let now = now.of(table, id).unwrap_or(was).to_owned();
    at.kept.values.insert(was.to_owned(), text(&now));
    Ok(Some(now))
}

fn own(at: &At<'_>, status: i64, done: &Done<family::Own>) -> Result<Reply, ActionError> {
    let answer = [("id", int(done.value.id)), ("key", text(&done.value.key))];
    with_records(at, status, done, answer.into())
}

fn add_relative(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at)?;
    let done = family::add(at.desk, &at.call, at.profile, &body, word(&body, "key"))?;
    let drawn = done.value.key.strip_prefix("own:");
    at.drawn.extend(drawn.map(str::to_owned));
    own(at, 201, &done)
}

fn change_relative(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at)?, id_of(at)?);
    let was = version(at, &body, "family_entries", id)?;
    let done = family::change(at.desk, &at.call, at.profile, id, &body, was.as_deref())?;
    own(at, 200, &done)
}

fn remove_relative(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = family::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    let answer = [
        ("removed", Value::Object(done.value.was.clone())),
        ("key", text(&done.value.key)),
    ];
    with_records(at, 200, &done, answer.into())
}

fn hide(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at)?;
    let key = word(&body, "key").ok_or_else(failed)?;
    let hidden = body.get("hidden") == Some(&Value::Bool(true));
    let done = family::hide(at.desk, &at.call, at.profile, key, hidden)?;
    let id = done.value.map_or(Value::Null, int);
    with_records(at, 200, &done, [("id", id), ("key", text(key))].into())
}

// ------------------------------------------------------------ follow-ups and requests

/// The documents an undo names
fn links(body: &Object) -> Vec<String> {
    let links = match body.get("links") {
        Some(Value::Array(links)) => links.as_slice(),
        _ => &[],
    };
    let doc = |one: &Value| match one {
        Value::Object(one) => word(one, "doc").map(str::to_owned),
        _ => None,
    };
    links.iter().filter_map(doc).collect()
}

fn removed(at: &At<'_>, done: &Done<Removed>) -> Result<Reply, ActionError> {
    let doc = |doc: &String| Value::Object([("doc", text(doc))].into());
    let links = done.value.links.iter().map(doc).collect();
    let answer = [
        ("removed", Value::Object(done.value.was.clone())),
        ("links", Value::Array(links)),
    ];
    with_records(at, 200, done, answer.into())
}

fn add_followup(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at)?;
    let done = followups::add(at.desk, &at.call, at.profile, &body, &links(&body))?;
    with_records(at, 201, &done, [("id", int(done.value))].into())
}

fn change_followup(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at)?, id_of(at)?);
    let was = version(at, &body, "followups", id)?;
    let done = followups::change(at.desk, &at.call, at.profile, id, &body, was.as_deref())?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

fn mark_followup(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at)?, id_of(at)?);
    let is_done = body.get("done") == Some(&Value::Bool(true));
    let done = followups::mark(at.desk, &at.call, at.profile, id, is_done)?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

fn remove_followup(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = followups::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    removed(at, &done)
}

fn add_request(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let body = sent(at)?;
    let done = requests::add(at.desk, &at.call, at.profile, &body, &links(&body))?;
    with_records(at, 201, &done, [("id", int(done.value))].into())
}

fn change_request(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (body, id) = (sent(at)?, id_of(at)?);
    let was = version(at, &body, "records_requests", id)?;
    let done = requests::change(at.desk, &at.call, at.profile, id, &body, was.as_deref())?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

fn link_request(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let (import, id) = (whole(&sent(at)?, "import_id"), id_of(at)?);
    let done = requests::link(at.desk, &at.call, at.profile, id, import)?;
    with_records(at, 200, &done, [("id", int(id))].into())
}

fn remove_request(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let done = requests::remove(at.desk, &at.call, at.profile, id_of(at)?)?;
    removed(at, &done)
}

const DOES: &[(&str, Does)] = &[
    ("POST journal", add_entry),
    ("POST journal/group", add_group),
    ("PUT journal/photos", add_photo),
    ("GET journal/photos/{}", photo),
    ("PUT journal/spots/{}", rename_spot),
    ("POST journal/spots/{}/merge", merge_spots),
    ("DELETE journal/spots/photos/{}", untag),
    ("PUT journal/{}", change_entry),
    ("DELETE journal/{}", remove_entry),
    ("POST family/own", add_relative),
    ("PUT family/own/{}", change_relative),
    ("DELETE family/own/{}", remove_relative),
    ("PUT family/hidden", hide),
    ("POST followups", add_followup),
    ("PUT followups/{}", change_followup),
    ("PATCH followups/{}", mark_followup),
    ("DELETE followups/{}", remove_followup),
    ("POST requests", add_request),
    ("PUT requests/{}", change_request),
    ("PUT requests/{}/import", link_request),
    ("DELETE requests/{}", remove_request),
];

/// What is put in as recorded until its action is written, and why
const NOT_YET: &[(&str, &str)] = &[
    ("POST appeals", "appeals"),
    ("PUT appeals/{}", "appeals"),
    ("PUT appeals/{}/show", "appeals"),
    ("DELETE appeals/{}", "appeals"),
    ("POST costs/bills", "costs"),
    ("PUT costs/bills/{}", "costs"),
    ("DELETE costs/bills/{}", "costs"),
    ("POST costs/plans", "costs"),
    ("PUT costs/plans/{}", "costs"),
    ("DELETE costs/plans/{}", "costs"),
    ("PUT costs/mark", "costs"),
    ("GET costs/tax-report", "costs"),
    ("POST insurance", "insurance"),
    ("PUT insurance/{}", "insurance"),
    ("DELETE insurance/{}", "insurance"),
    ("PUT insurance/{}/front", "insurance"),
    ("PUT insurance/{}/back", "insurance"),
    ("GET insurance/{}/front", "insurance"),
    ("DELETE insurance/{}/front", "insurance"),
    ("DELETE insurance/{}/back", "insurance"),
    ("POST insurance/read", "insurance"),
    ("POST documents/{}/links", "documents"),
    (
        "PUT settings/journal.groups",
        "a profile's setting, of the area settings",
    ),
    (
        "PUT settings/dates.timeZone",
        "a person's setting, of the area settings",
    ),
];

pub fn area() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        // one says a length that is none, which its route refuses; the others are the guard's to read
        reads: &[
            ("POST journal", "headers"),
            ("PUT journal/photos", "headers"),
        ],
        routes: &[(
            "acts/journal-photos step 26",
            "a length that isn't a number is refused as the request is read",
        )],
        carried: &[
            (
                "acts/journal step 51",
                "a create sent again is answered by the guard as before, and asks no action",
            ),
            (
                "acts/journal-photos step 27",
                "names a waiting photo of another sender: the rule for those has its own test",
            ),
            (
                "acts/journal-photos step 39",
                "names a waiting photo of another sender: the rule for those has its own test",
            ),
            (
                "acts/journal-spots step 28",
                "names a waiting photo of another sender: the rule for those has its own test",
            ),
        ],
        ..Area::new(|| Arc::new(Looking::new(Gives::Clean)))
    }
}

// ------------------------------------------------------------ a profile made up of rows

/// 2026-11-15T12:00:00Z
pub const NOON: i64 = 1_794_744_000;
pub const P: ProfileId = ProfileId(1);

/// The people of the profile: an owner, two editors, an editor whose account is disabled by some, and one who left
const PEOPLE: &str = r#"{"users": [
    {"id": 1, "username": "recorder", "pw_hash": "made-up", "created": 1794700000},
    {"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794700000},
    {"id": 3, "username": "another", "pw_hash": "made-up", "created": 1794700000},
    {"id": 4, "username": "gone", "pw_hash": "made-up", "created": 1794700000},
    {"id": 5, "username": "left", "pw_hash": "made-up", "created": 1794700000}],
    "profiles": [{"id": 1, "name": "Made up", "created": 1794700000, "records_rev": 1}],
    "memberships": [{"user_id": 1, "profile_id": 1, "role": "owner"}, {"user_id": 2, "profile_id": 1, "role": "editor"},
    {"user_id": 3, "profile_id": 1, "role": "editor"}, {"user_id": 4, "profile_id": 1, "role": "editor"}]}"#;

/// A profile, and when it is now
pub struct World {
    pub desk: Desk,
    pub at: i64,
    zone: Zone,
    pub helper: Arc<Looking>,
}

fn nothing_ended(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

impl World {
    /// `rows`: the tables as a recording holds them
    pub fn new(test: &str, edition: Edition, rows: &Value) -> Made<World> {
        World::with(test, edition, rows, Gives::Clean)
    }

    pub fn with(test: &str, edition: Edition, rows: &Value, gives: Gives) -> Made<World> {
        let mut parts = desk::parts(test, edition)?;
        if edition == Edition::Phone {
            let key = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
            let key = std::fs::read(key.join("../store/tests/data/recorded/key"))?;
            let data = desk::scratch(&format!("{test}-phone"))?;
            let passed = store::gate::enter(&data, None).map_err(store::error::StoreError::from)?;
            let options = store::open::Options::phone(NOON, store::schema::Version::FIRST);
            let keys = vault::key::Keyring::parse(&key)?;
            parts.store = store::open::Store::open(passed, keys, options)?;
        }
        let helper = Arc::new(Looking::new(gives));
        parts.helper = Arc::clone(&helper) as Arc<dyn Helper>;
        let world = World {
            desk: Desk::new(parts),
            at: NOON,
            zone: Zone::utc(),
            helper,
        };
        for tables in [&parsed(PEOPLE)?, rows] {
            world.put(tables)?;
        }
        Ok(world)
    }

    /// Puts rows in beside those there
    pub fn put(&self, tables: &Value) -> Made<()> {
        let Value::Object(tables) = tables else {
            return Err("the rows".into());
        };
        let mut rows: Vec<(&str, &[Value])> = Vec::new();
        for (table, of) in tables.iter() {
            let Value::Array(of) = of else {
                return Err("a table's rows".into());
            };
            rows.push((table.as_str(), of));
        }
        self.desk.forget_all();
        held::insert(&self.desk, &rows)
    }

    /// The account of this number asks
    pub fn call(&self, user: i64) -> Made<Call<'_>> {
        let part = |n: i64| u8::try_from(n);
        let within = self.at.rem_euclid(86_400);
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163);
        Ok(Call {
            by: By::Person {
                user: UserId(user),
                name: match user {
                    1 => "recorder",
                    2 => "editor",
                    3 => "another",
                    4 => "gone",
                    _ => "left",
                },
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &nothing_ended,
            now: DateTime {
                date: date.ok_or("a day")?,
                hour: part(within / 3600)?,
                minute: part(within / 60 % 60)?,
                second: part(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    /// A table's rows as they are opened
    pub fn rows(&self, table: &str) -> Made<Vec<Value>> {
        let mut held = held::held(&self.desk)?;
        Ok(held.tables.remove(table).unwrap_or_default())
    }

    /// Everything that is stored, as it is stored, and the files there are
    pub fn all(&self) -> Made<String> {
        let files = self.files()?;
        Ok(format!("{:?} {files:?}", raw::read(self.desk.store())?))
    }

    /// A table's rows as they are stored, one that can't be opened too
    pub fn stored(&self, table: &str) -> Made<Vec<String>> {
        let all = raw::read(self.desk.store())?;
        let rows = all.into_iter().find(|(name, _)| name == table);
        let (_, rows) = rows.ok_or("the table")?;
        Ok(rows.iter().map(|row| format!("{row:?}")).collect())
    }

    /// The files of the profile's journal
    pub fn files(&self) -> Made<Vec<std::path::PathBuf>> {
        let folder = self.desk.store().folder().profile(P.0).join("journal");
        let mut files = Vec::new();
        if folder.exists() {
            for file in std::fs::read_dir(folder)? {
                files.push(file?.path());
            }
        }
        files.sort();
        Ok(files)
    }

    /// Changes one column of a row, past everything that checks it
    pub fn set(&self, table: &str, column: &str, id: i64, to: Cell) -> Made<()> {
        let update = Change::Update {
            table: table.to_owned(),
            key: vec![("id".to_owned(), Cell::Int(id))],
            cells: vec![(column.to_owned(), to)],
        };
        self.desk.forget_all();
        Ok(raw::change(self.desk.store(), &[update])?)
    }

    /// Puts what can't be read in the place of one column of a row
    pub fn damage(&self, table: &str, column: &str, id: i64) -> Made<()> {
        self.set(table, column, id, Cell::Text("damaged".to_owned()))
    }

    /// The version of a row of a table whose rows have one
    pub fn version(&self, table: &str, id: i64) -> Made<Option<String>> {
        let read = |r: &Read<'_>| versions::of_row(r, P, table, id);
        let found = self.desk.store().read(read)?;
        Ok(found.of(table, id).map(str::to_owned))
    }
}
