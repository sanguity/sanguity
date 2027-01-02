//! Journal entries, their photos and the spots they are of

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::io::{self, Read as _};
use std::sync::Arc;

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::{casefold, decimal, first, join_words, lower, strip};
use records::docs::links::own_reference;
use records::import::{Open, OpenError};
use records::meds::list::{HiddenMed, hidden_test};
use records::own::journal::listing;
use records::read::photo::{self, PhotoError, Removed};
use records::read::picture::{self, kind_of};
use records::snapshot::rows::{JournalPhotoRow, JournalRow, JournalSpotRow, Rows};
use records::wall::{Look, Looked, WallError};
use store::activity::Action;
use store::error::StoreError;
use store::files::{MOST_PHOTO, Name, open_sealed};
use store::rows::ProfileId;
use store::rows::entries::{Entry, journal as rows, journal_photos, journal_spots};
use store::rows::people::Role;
use store::sealed::Kept;
use store::tx::{Read, Write};
use vault::stream::Sealer;
use zeroize::Zeroizing;

use super::back::{Back, IdKind};
use super::{
    Checked, Here, Part, Stamps, act, at, int, left_out, links, listed, longer, object, parts,
    readable, refused, straight, text, unlink, unsaid, unstamped, warm, who, wrong,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind};
use crate::gate::{self, not_moved};
use crate::uploads::{Written, random_name};

/// What an entry is put together from: its own table, the photos' and the spots'
const TABLES: [&str; 3] = ["journal", "journal_photos", "journal_spots"];
const TITLE_MOST: usize = 200;
const NOTE_MOST: usize = 5000;
const MED_MOST: usize = 300;
const GROUP_MOST: usize = 80;
const WHERE_MOST: usize = 12;
const GROUP_SYMPTOMS_MOST: usize = 12;
const PHOTOS_MOST: usize = 6;
/// The photos that wait for their entry at once
const PENDING_MOST: usize = 30;
/// How long a photo waits for its entry, in seconds
const PENDING_FOR: i64 = 86_400;
const ALT_MOST: usize = 300;
const SPOT_MOST: usize = 80;
/// How much larger a picture may be without its notes: the block that says which way up it is, written anew
const TURNED: usize = 64;

/// Where on the body, by the page's own names, in its order
const REGIONS: [&str; 44] = [
    "head",
    "neck",
    "chest",
    "upper-abdomen",
    "lower-abdomen",
    "groin",
    "back-head",
    "back-neck",
    "upper-back",
    "lower-back",
    "r-shoulder",
    "r-upper-arm",
    "r-forearm",
    "r-hand",
    "r-thigh",
    "r-knee",
    "r-shin",
    "r-foot",
    "r-buttock",
    "r-shoulder-back",
    "r-upper-arm-back",
    "r-forearm-back",
    "r-hand-back",
    "r-thigh-back",
    "r-knee-back",
    "r-calf",
    "r-heel",
    "l-shoulder",
    "l-upper-arm",
    "l-forearm",
    "l-hand",
    "l-thigh",
    "l-knee",
    "l-shin",
    "l-foot",
    "l-buttock",
    "l-shoulder-back",
    "l-upper-arm-back",
    "l-forearm-back",
    "l-hand-back",
    "l-thigh-back",
    "l-knee-back",
    "l-calf",
    "l-heel",
];

const NO_ENTRY: &str = "No such journal entry.";
const NO_PHOTO: &str = "That photo isn't here.";
const PHOTO_GONE: &str = "A photo isn't here any more: attach it again.";
const PHOTO_BUSY: &str =
    "Sanguity is busy with something else, so that photo couldn't be taken. Try again.";
/// The least that a second or later copy of a photo counts as, in bytes
const COPY_LEAST: u64 = 4096;
const REPEATED: &str =
    "The export's journal names the same photos over and over, so it can't be loaded.";
const NO_SPOT: &str =
    "That spot isn't here any more: reload the page to see the spots as they are now.";
const MOOD_THERE: &str = "There's a mood entry for that day already: change that one instead.";
const CHANGED: &str = "This entry was changed since this page read it, in another tab or by someone else (a photo \
                       added, perhaps). Load it again to see it as it's saved now; what you typed here is kept.";
const CHANGED_KEPT: &str = "This entry was changed since this page read it, in another tab or by someone else, so it \
                            isn't deleted. Load it again to see it as it's saved now.";

// ------------------------------------------------------------ what was sent

/// A text without what would show it other than as typed
fn words(given: &Value, most: usize, what: &str) -> Checked<String> {
    let given = match given {
        Value::Null => return Ok(String::new()),
        Value::Str(given) => straight(given),
        _ => return Err(format!("The {what} must be text.")),
    };
    let given = strip(&given);
    match longer(given, most) {
        true => Err(format!(
            "The {what} is too long (at most {most} characters)."
        )),
        false => Ok(given.to_owned()),
    }
}

/// Whether `t` is written as a day, or a day and a time
fn day_written(t: &str) -> bool {
    let shape = |(at, c): (usize, char)| match at {
        4 | 7 => c == '-',
        10 => c == 'T',
        13 => c == ':',
        _ => decimal(c).is_some(),
    };
    matches!(t.chars().count(), 10 | 16) && t.chars().enumerate().all(shape)
}

/// Whether there is such a day and time, as `strptime` reads what [`day_written`] lets through: any script's digits
/// where its pattern takes them, and ASCII ones in the month and where a digit's value is bounded
fn day_there(t: &str) -> bool {
    let all: Vec<char> = t.chars().collect();
    let digit = |at: usize| all.get(at).and_then(|&c| decimal(c));
    let ascii = |at: usize| all.get(at).is_some_and(char::is_ascii_digit);
    let bounded = ascii(8) && (!matches!(digit(8), Some(0 | 3)) || ascii(9));
    let hour = all.len() == 10
        || (ascii(11)
            && ascii(14)
            && digit(14).is_some_and(|tens| tens < 6)
            && match digit(11) {
                Some(0 | 1) => true,
                Some(2) => ascii(12) && digit(12).is_some_and(|ones| ones < 4),
                _ => false,
            });
    let plain: String = (0..10)
        .map(|at| match digit(at) {
            Some(value) => char::from(b'0'.saturating_add(value)),
            None => '-',
        })
        .collect();
    bounded && hour && ascii(5) && ascii(6) && Date::parse(&plain).is_some()
}

/// When an entry is of: a day, with a time where it isn't `day_only`
fn when(given: &Value, day_only: bool, today: Date) -> Checked<String> {
    let t = words(given, 16, "date")?;
    if !day_written(&t) {
        return Err(
            "Give the date as YYYY-MM-DD, with a time as YYYY-MM-DDTHH:MM if you like.".to_owned(),
        );
    }
    if !day_there(&t) {
        return Err("That date doesn't exist.".to_owned());
    }
    let last = Date::from_ordinal(today.ordinal().saturating_add(366));
    if last.is_some_and(|last| first(&t, 10) > last.isoformat().as_str()) {
        return Err("That date is more than a year ahead: check the year.".to_owned());
    }
    if day_only && t.contains('T') {
        return Err("A mood entry is for a whole day: give the date without a time.".to_owned());
    }
    Ok(t)
}

/// A number from 0 to 10, or none; `why` says what else is refused
fn scale(given: &Value, why: &str) -> Checked<Value> {
    match given {
        Value::Null | Value::Int(Int::Small(0..=10)) => Ok(given.clone()),
        _ => Err(why.to_owned()),
    }
}

/// Where on the body, each place once and in the page's order
fn places(given: &Value) -> Checked<Vec<Value>> {
    let unlike = || "Pick where on the body from the outline or the list.".to_owned();
    let given = match given {
        Value::Null => return Ok(Vec::new()),
        Value::Array(given) => given,
        _ => return Err(unlike()),
    };
    let mut picked = BTreeSet::new();
    for place in given {
        let Value::Str(place) = place else {
            return Err(unlike());
        };
        let known = REGIONS.iter().position(|known| known == place);
        picked.insert(known.ok_or_else(unlike)?);
    }
    if picked.len() > WHERE_MOST {
        return Err(format!("Pick at most {WHERE_MOST} places on the body."));
    }
    let named = REGIONS.iter().enumerate();
    let named = named.filter(|(at, _)| picked.contains(at));
    Ok(named.map(|(_, place)| text(place)).collect())
}

/// The kinds of entry there are
#[derive(Clone, Copy, PartialEq, Eq)]
enum Of {
    Note,
    Symptom,
    SideEffect,
    Mood,
}

impl Of {
    fn read(given: &Value) -> Option<Of> {
        match given {
            Value::Str(kind) => match kind.as_str() {
                "note" => Some(Of::Note),
                "symptom" => Some(Of::Symptom),
                "side_effect" => Some(Of::SideEffect),
                "mood" => Some(Of::Mood),
                _ => None,
            },
            _ => None,
        }
    }

    fn rated(self) -> bool {
        matches!(self, Of::Symptom | Of::SideEffect)
    }
}

/// A photo an entry names, as it was sent
struct Named {
    id: i64,
    alt: String,
    /// The name of the spot it is of, "" for none
    spot: String,
}

/// An entry as it is to be kept
struct Ready {
    body: Object,
    photos: Vec<Named>,
}

/// What an entry is checked against
struct Against<'a> {
    /// The profile's photos
    rows: &'a Rows,
    today: Date,
    /// The medication the entry is linked to already, which it may stay linked to
    keep_med: String,
    /// The entry being changed
    entry: Option<i64>,
    /// The account that saves it
    by: Option<i64>,
}

fn spot_name(given: &Value) -> Checked<String> {
    let given = match given {
        Value::Null => return Ok(String::new()),
        Value::Str(given) => join_words(&straight(given)),
        _ => return Err("A spot's name must be text.".to_owned()),
    };
    match longer(&given, SPOT_MOST) {
        true => Err(format!(
            "A spot's name is too long (at most {SPOT_MOST} characters)."
        )),
        false => Ok(given),
    }
}

/// The photos an entry names: each the profile's, once, and this entry's own or waiting. A waiting one is its
/// sender's: to anyone else, and where no sender is kept, it is a number that isn't there
fn photos(given: &Value, against: &Against<'_>) -> Result<Vec<Named>, ActionError> {
    let given = match given {
        Value::Null => return Ok(Vec::new()),
        Value::Array(given) => given,
        _ => return Err(wrong("The photos must be a list.")),
    };
    if given.len() > PHOTOS_MOST {
        let words = format!("An entry can have at most {PHOTOS_MOST} photos.");
        return Err(wrong(words));
    }
    let none = Object::new();
    let mut out: Vec<Named> = Vec::with_capacity(given.len());
    for photo in given {
        let photo = match photo {
            Value::Object(photo) => photo,
            _ => &none,
        };
        let Value::Int(id) = at(photo, "id") else {
            return Err(wrong(
                "A photo is listed twice, or isn't one that was sent.",
            ));
        };
        // no row has a number past these
        let id = match id {
            Int::Small(id) => *id,
            _ => i64::MIN,
        };
        if out.iter().any(|other| other.id == id) {
            return Err(wrong(
                "A photo is listed twice, or isn't one that was sent.",
            ));
        }
        let alt = match at(photo, "alt") {
            Value::Str(alt) => join_words(&straight(alt)),
            _ => String::new(),
        };
        if longer(&alt, ALT_MOST) {
            return Err(wrong(format!(
                "A photo's description is too long (at most {ALT_MOST} characters)."
            )));
        }
        let row = against.rows.journal_photos.iter().find(|row| row.id == id);
        let sent = |by| against.by.is_some() && by == against.by;
        match row.filter(|row| row.entry_id.is_some() || sent(row.created_by)) {
            Some(row) if row.entry_id.is_none() || row.entry_id == against.entry => {}
            None if !read_whole(against.rows, "journal_photos") => {
                return Err(ActionError::Unreadable);
            }
            _ => return Err(wrong(PHOTO_GONE)),
        }
        let spot = spot_name(at(photo, "spot")).map_err(wrong)?;
        out.push(Named { id, alt, spot });
    }
    Ok(out)
}

/// An entry's photos as its body keeps them: the spot of each is its own row's
fn kept(photos: &[Named]) -> Value {
    let one = |photo: &Named| {
        let kept = [("id", int(photo.id)), ("alt", text(&photo.alt))];
        Value::Object(kept.into())
    };
    Value::Array(photos.iter().map(one).collect())
}

/// The entry as it is kept, or why it isn't (`journal.check`)
fn check(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    e: &Object,
    against: &Against<'_>,
) -> Result<Ready, ActionError> {
    let kind = at(e, "kind");
    let Some(of) = Of::read(kind) else {
        return Err(wrong(
            "An entry is a note, a symptom, a side effect or a mood.",
        ));
    };
    let t = when(at(e, "t"), of == Of::Mood, against.today).map_err(wrong)?;
    let title = words(at(e, "title"), TITLE_MOST, "title").map_err(wrong)?;
    let note = words(at(e, "note"), NOTE_MOST, "note").map_err(wrong)?;
    let med = words(at(e, "med"), MED_MOST, "medication").map_err(wrong)?;
    let group = words(at(e, "group"), GROUP_MOST, "group's name").map_err(wrong)?;
    let group = join_words(&group);
    let places = places(at(e, "where")).map_err(wrong)?;
    if !of.rated() && (!places.is_empty() || !group.is_empty()) {
        return Err(wrong(
            "Only a symptom or side effect says where on the body, or belongs to a group.",
        ));
    }
    let (mood, energy) = (at(e, "mood"), at(e, "energy"));
    let severity = at(e, "severity");
    let mut body = Object::from([("kind", kind.clone()), ("t", text(&t))]);
    if of == Of::Mood {
        let mood = scale(mood, "Mood is a whole number from 0 to 10.").map_err(wrong)?;
        let energy = scale(energy, "Energy is a whole number from 0 to 10.").map_err(wrong)?;
        if mood == Value::Null && energy == Value::Null {
            return Err(wrong("Give a mood, an energy level, or both."));
        }
        if !title.is_empty()
            || !med.is_empty()
            || *severity != Value::Null
            || truthy(at(e, "photos"))
        {
            return Err(wrong(
                "A mood entry has a mood, an energy level and a note, nothing else.",
            ));
        }
        no_photos(against)?;
        only_mood(d, w, p, &t, against.entry)?;
        body.insert("mood", mood);
        body.insert("energy", energy);
        body.insert("note", Value::Str(note));
        let photos = Vec::new();
        return Ok(Ready { body, photos });
    }
    if *mood != Value::Null || *energy != Value::Null {
        return Err(wrong("Only a mood entry has a mood or energy level."));
    }
    let photos = photos(at(e, "photos"), against)?;
    body.insert("title", text(&title));
    if of == Of::Note {
        if note.is_empty() {
            return Err(wrong("Write something in the note."));
        }
        if *severity != Value::Null || !med.is_empty() {
            return Err(wrong(
                "A note has no severity or medication; make it a symptom or side effect instead.",
            ));
        }
        body.insert("note", Value::Str(note));
    } else {
        if title.is_empty() {
            let what = match of {
                Of::Symptom => "symptom",
                _ => "side effect",
            };
            return Err(wrong(format!("Say what the {what} was.")));
        }
        let why = "Severity is a whole number from 0 (none) to 10 (worst).";
        body.insert("severity", scale(severity, why).map_err(wrong)?);
        body.insert("note", Value::Str(note));
        if !med.is_empty() && med != against.keep_med {
            is_listed(d, w, c, p, &med)?;
        }
        let med = if med.is_empty() {
            Value::Null
        } else {
            Value::Str(med)
        };
        body.insert("med", med);
    }
    if !photos.is_empty() {
        body.insert("photos", kept(&photos));
    }
    if !places.is_empty() {
        body.insert("where", Value::Array(places));
    }
    if !group.is_empty() {
        body.insert("group", Value::Str(group));
    }
    Ok(Ready { body, photos })
}

/// Refuses to make an entry with photos a mood, which has none: they would be deleted unsaid
fn no_photos(against: &Against<'_>) -> Result<(), ActionError> {
    let all = against.rows.journal_photos.iter();
    let own = all.filter(|photo| against.entry.is_some() && photo.entry_id == against.entry);
    let n = own.count();
    if n == 0 {
        return Ok(());
    }
    let (s, them, its) = match n {
        1 => ("", "it", "its photo"),
        _ => ("s", "them", "its photos"),
    };
    Err(wrong(format!(
        "This entry has {n} photo{s}, and a mood entry has none: to keep {them}, add the mood as an entry of its own, \
         or remove {its} and save first."
    )))
}

/// Refuses a second mood of the day `t`, but to an entry that is one of that day's already
fn only_mood(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    t: &str,
    entry: Option<i64>,
) -> Result<(), ActionError> {
    let rows = d.rows_of(w, p, &["journal"])?;
    let (mut another, mut unread) = (false, false);
    for row in &rows.journal {
        match &row.body {
            Value::Object(body) if is_mood_of(body, t) => {
                if Some(row.id) == entry {
                    return Ok(());
                }
                another = true;
            }
            Value::Object(_) => {}
            // it may be that day's
            _ => unread = true,
        }
    }
    match (another, unread) {
        (true, _) => Err(wrong(MOOD_THERE)),
        (false, true) => Err(ActionError::Unreadable),
        (false, false) => Ok(()),
    }
}

fn is_mood_of(body: &Object, t: &str) -> bool {
    Of::read(at(body, "kind")) == Some(Of::Mood)
        && matches!(at(body, "t"), Value::Str(at) if at == t)
}

/// The names of the profile's medications as the page shows them, those hidden by hand left out
fn medications_of(now: &crate::desk::Opened) -> BTreeSet<String> {
    let records = now.records.records();
    let hidden = match records.rest.get("hiddenMeds") {
        Some(Value::Array(hidden)) => hidden.as_slice(),
        _ => &[],
    };
    let said = |med: &Object, key| match at(med, key) {
        Value::Str(said) => said.clone(),
        _ => String::new(),
    };
    let hidden = hidden.iter().filter_map(|med| match med {
        Value::Object(med) => Some(HiddenMed {
            key: said(med, "key"),
            name: said(med, "name"),
            id: 0,
            start: None,
            stop: None,
        }),
        _ => None,
    });
    let hides = hidden_test(&hidden.collect::<Vec<_>>());
    let events = records.events.iter();
    let listed = events
        .filter(|event| matches!(&*event.kind, "med" | "rx"))
        .filter_map(|event| event.title.as_deref())
        .filter(|title| !strip(title).is_empty() && !hides(title));
    let own = now.records.medications().iter();
    let own = own.filter(|med| med.own.is_some());
    let own = own.map(|med| med.name.as_str());
    listed.chain(own).map(str::to_owned).collect()
}

/// Refuses a medication the profile's list hasn't
fn is_listed(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    med: &str,
) -> Result<(), ActionError> {
    let now = d.within_unmarked(w, c, p)?;
    let all = now.as_ref().map(medications_of).unwrap_or_default();
    if all.iter().any(|listed| straight(listed) == med) {
        return Ok(());
    }
    // one that can't be read may be it
    Err(match left_out(now.as_ref()) {
        true => ActionError::Unreadable,
        false => wrong("Pick the medication from this profile's medication list."),
    })
}

// ------------------------------------------------------------ the entries

/// Whether every row of `table` could be read whole
fn read_whole(rows: &Rows, table: &str) -> bool {
    rows.unread.iter().all(|(unread, _, _)| unread != table)
}

/// An entry's row and its body
fn entry(
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
) -> Result<Option<(JournalRow, Object)>, ActionError> {
    let Some(row) = readable(rows::get(w, p, id))? else {
        return Ok(None);
    };
    let body = object(w, &row.body)?;
    let listed = as_listed(row, Value::Object(body.clone()));
    Ok(Some((listed, body)))
}

/// A row as a list is made of it
fn as_listed(row: Entry<Kept>, body: Value) -> JournalRow {
    let (changed_by, changed_name, changed) = match row.changed {
        Some(changed) => (changed.user, changed.name, changed.at),
        None => (None, None, None),
    };
    JournalRow {
        id: row.id,
        profile_id: row.profile,
        body,
        created_by: row.made.user,
        created_name: row.made.name.into(),
        created: row.made.at,
        changed_by,
        changed_name: changed_name.map(Into::into),
        changed,
    }
}

/// The journal rows of these numbers, each read by its own; None where one can't be read so, and the whole table says
/// what there is of it
fn rows_of(
    r: &Read<'_>,
    p: ProfileId,
    ids: &[i64],
) -> Result<Option<Vec<JournalRow>>, ActionError> {
    let ids: BTreeSet<i64> = ids.iter().copied().collect();
    let mut out = Vec::with_capacity(ids.len());
    for id in ids {
        let row = match rows::get(r, p, id) {
            Ok(Some(row)) => row,
            Ok(None) => continue,
            Err(StoreError::Body { .. }) => return Ok(None),
            Err(error) => return Err(error.into()),
        };
        // one that doesn't open says nothing of itself, as in the whole table
        let body = r.open(&row.body).map_or(Value::Null, |Kept(body)| body);
        out.push(as_listed(row, body));
    }
    Ok(Some(out))
}

/// The entry of this number with the profile's photos and spots, to be changed or removed: refused where it was
/// changed since the page that asks read it, and where what it says of a photo can't be read, which would then be
/// saved as if the photo weren't there
fn to_change(
    d: &Desk,
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    (was, moved): (Option<&str>, &'static str),
) -> Result<(Object, Rows), ActionError> {
    let (row, body) = entry(w, p, id)?.ok_or_else(|| refused(Kind::Gone, NO_ENTRY))?;
    let mut rows = d.rows_of(w, p, &["journal_photos", "journal_spots"])?;
    rows.journal = vec![row];
    let listed = listing(&rows)?;
    let rev = listed.first().map(|entry| match entry {
        Value::Object(entry) => at(entry, "rev"),
        _ => &Value::Null,
    });
    let Some(Value::Str(rev)) = rev else {
        return Err(ActionError::Unreadable);
    };
    not_moved(was, rev, moved)?;
    let named = match at(&body, "photos") {
        named if !truthy(named) => &[],
        Value::Array(named) => named.as_slice(),
        _ => return Err(ActionError::Unreadable),
    };
    for photo in named {
        let id = match photo {
            Value::Object(photo) => at(photo, "id"),
            _ => &Value::Null,
        };
        let Value::Int(Int::Small(id)) = id else {
            return Err(ActionError::Unreadable);
        };
        let there = rows.journal_photos.iter().any(|photo| photo.id == *id);
        if !there && !read_whole(&rows, "journal_photos") {
            return Err(ActionError::Unreadable);
        }
    }
    Ok((body, rows))
}

/// Refuses where the spot of one of the entry's photos can't be read: the page shows none, and would save it as none
fn spots_read(rows: &Rows, entry: i64) -> Result<(), ActionError> {
    if read_whole(rows, "journal_spots") {
        return Ok(());
    }
    let of = rows.journal_photos.iter();
    let of = of.filter(|photo| photo.entry_id == Some(entry));
    for spot in of.filter_map(|photo| photo.spot_id) {
        let named = rows.journal_spots.iter().find(|row| row.id == spot);
        if named.is_none_or(|row| row.name.is_empty()) {
            return Err(ActionError::Unreadable);
        }
    }
    Ok(())
}

fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: &str,
    kind: Option<&Value>,
) -> Result<(), ActionError> {
    let mut detail = Object::from([("action", text(action))]);
    if let Some(kind) = kind {
        detail.insert("kind", kind.clone());
    }
    gate::log(d, w, c, Some(p), Action::Journal, &Value::Object(detail))
}

fn insert(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    ready: Ready,
    pictures: &mut Rows,
) -> Result<i64, ActionError> {
    let (by, name) = who(c);
    let kind = at(&ready.body, "kind").clone();
    let new = rows::New {
        id: None,
        body: &Kept(Value::Object(ready.body)),
        created_by: by,
        created_name: name,
        created: c.seconds(),
        changed_by: None,
        changed_name: None,
        changed: None,
    };
    let id = rows::insert(w, p, &new)?;
    attach(d, w, c, p, id, &ready.photos, pictures)?;
    w.bump(p)?;
    log(d, w, c, p, "add", Some(&kind))?;
    Ok(id)
}

/// Whether an entry names a medication, which is then looked for in the records
fn names_med(e: &Object) -> bool {
    matches!(at(e, "med"), Value::Str(med) if !med.is_empty())
}

/// Adds an entry. `fields` are the form's, as they are sent: `kind`, `t`, `title`, `severity`, `note`, `med`, `where`,
/// `group`, `photos` (each `id`, `alt` and the name of its `spot`), `mood` and `energy`
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<i64>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    if names_med(fields) {
        warm(d, c, p);
    }
    act(d, c, p, |w| {
        let mut pictures = d.rows_of(w, p, &["journal_photos", "journal_spots"])?;
        let against = Against {
            rows: &pictures,
            today: c.day_in(c.zone),
            keep_med: String::new(),
            entry: None,
            by: who(c).0,
        };
        let ready = check(d, w, c, p, fields, &against)?;
        insert(d, w, c, p, ready, &mut pictures)
    })
}

/// Adds the symptoms of a group logged at once, each an entry of its own, all of them or none. `fields`: `group`, `t`,
/// `note` and `items`, each with a `title`, a `severity` and `where`
pub fn add_group(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<Vec<i64>>, ActionError> {
    act(d, c, p, |w| {
        let items = match at(fields, "items") {
            Value::Array(items) if !items.is_empty() => items,
            _ => return Err(wrong("Give at least one symptom of the group a severity.")),
        };
        if items.len() > GROUP_SYMPTOMS_MOST {
            return Err(wrong(format!(
                "A group can have at most {GROUP_SYMPTOMS_MOST} symptoms."
            )));
        }
        let group = at(fields, "group");
        if !matches!(group, Value::Str(group) if !strip(&straight(group)).is_empty()) {
            return Err(wrong("Say which group this is."));
        }
        let mut pictures = d.rows_of(w, p, &["journal_photos", "journal_spots"])?;
        let against = Against {
            rows: &pictures,
            today: c.day_in(c.zone),
            keep_med: String::new(),
            entry: None,
            by: who(c).0,
        };
        let mut all = Vec::with_capacity(items.len());
        for item in items {
            let Value::Object(item) = item else {
                return Err(wrong("Each symptom of the group has a name."));
            };
            let shared = ["t", "note", "group"].map(|key| (key, at(fields, key).clone()));
            let own = ["title", "severity", "where"].map(|key| (key, at(item, key).clone()));
            let mut entry = Object::from([("kind", text("symptom"))]);
            entry.extend(shared.into_iter().chain(own));
            all.push(check(d, w, c, p, &entry, &against)?);
        }
        let all = all.into_iter();
        all.map(|ready| insert(d, w, c, p, ready, &mut pictures))
            .collect()
    })
}

/// Replaces an entry with `fields`, all of them, as [`add`] takes them. The photos it names no more are deleted. `was`:
/// the version the page showed; with none it isn't held to one
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Editor, |_| Ok(()))?;
    if names_med(fields) {
        warm(d, c, p);
    }
    act(d, c, p, |w| {
        let (before, mut pictures) = to_change(d, w, p, id, (was, CHANGED))?;
        spots_read(&pictures, id)?;
        let against = Against {
            rows: &pictures,
            today: c.day_in(c.zone),
            keep_med: match at(&before, "med") {
                Value::Str(med) => straight(med),
                _ => String::new(),
            },
            entry: Some(id),
            by: who(c).0,
        };
        let ready = check(d, w, c, p, fields, &against)?;
        let (by, name) = who(c);
        let kind = at(&ready.body, "kind").clone();
        let body = Kept(Value::Object(ready.body));
        let changes = [
            rows::Change::Body(&body),
            rows::Change::ChangedBy(by),
            rows::Change::ChangedName(Some(name)),
            rows::Change::Changed(Some(c.seconds())),
        ];
        rows::update(w, p, id, &changes)?;
        attach(d, w, c, p, id, &ready.photos, &mut pictures)?;
        w.bump(p)?;
        log(d, w, c, p, "change", Some(&kind))
    })
}

/// Removes an entry with its photos, whose files go once that is saved, and its links to documents. `was`: as for
/// [`change`]
pub fn remove(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    act(d, c, p, |w| {
        let (before, mut pictures) = to_change(d, w, p, id, (was, CHANGED_KEPT))?;
        attach(d, w, c, p, id, &[], &mut pictures)?;
        rows::delete(w, p, id)?;
        let reference = own_reference("journal", &int(id));
        unlink(w, p, &links::links_of(d, w, c, p, &reference)?)?;
        w.bump(p)?;
        log(d, w, c, p, "delete", Some(at(&before, "kind")))
    })
}

/// The entries as they are listed, oldest first, each with its version; those of `ids` alone where some are given
pub fn entries(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    ids: Option<&[i64]>,
) -> Result<Vec<Value>, ActionError> {
    let rows = d.see(c, p, Role::Viewer, |r| {
        let Some(ids) = ids else {
            return d.rows_of(r, p, &TABLES);
        };
        let Some(of) = rows_of(r, p, ids)? else {
            let mut all = d.rows_of(r, p, &TABLES)?;
            all.journal.retain(|row| ids.contains(&row.id));
            return Ok(all);
        };
        let mut rows = d.rows_of(r, p, &["journal_photos", "journal_spots"])?;
        rows.journal = of;
        Ok(rows)
    })?;
    Ok(listing(&rows)?)
}

/// The medications an entry can be linked to, by name
pub fn medications(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Vec<String>, ActionError> {
    let now = d.opened(c, p)?;
    let mut all: Vec<String> = now
        .as_ref()
        .map(medications_of)
        .unwrap_or_default()
        .into_iter()
        .collect();
    all.sort_by_cached_key(|name| lower(name));
    Ok(all)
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

/// Removes the photos that wait for an entry since over a day: their form was closed. Those `named` by the entry being
/// saved stay. Nothing goes where a photo's row couldn't be read, nor on a phone, whose database may say so of one that
/// is saved
fn sweep(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    rows: &mut Rows,
    named: &[Named],
) -> Result<(), ActionError> {
    if w.of_a_phone() || !read_whole(rows, "journal_photos") {
        return Ok(());
    }
    let before = c.seconds().saturating_sub(PENDING_FOR);
    let old = |photo: &JournalPhotoRow| {
        photo.entry_id.is_none()
            && photo.created < before
            && !named.iter().any(|named| named.id == photo.id)
    };
    for photo in rows.journal_photos.iter().filter(|photo| old(photo)) {
        drop_photo(d, w, p, photo)?;
    }
    rows.journal_photos.retain(|photo| !old(photo));
    Ok(())
}

/// Removes the spots no photo is of any more, but where a photo's couldn't be read, or on a phone: as [`sweep`]
fn tidy(w: &Write<'_>, p: ProfileId, rows: &mut Rows) -> Result<(), ActionError> {
    if w.of_a_phone() || !read_whole(rows, "journal_photos") {
        return Ok(());
    }
    let of = rows.journal_photos.iter().filter_map(|photo| photo.spot_id);
    let of: BTreeSet<i64> = of.collect();
    for spot in rows
        .journal_spots
        .iter()
        .filter(|spot| !of.contains(&spot.id))
    {
        journal_spots::delete(w, p, spot.id)?;
    }
    rows.journal_spots.retain(|spot| of.contains(&spot.id));
    Ok(())
}

fn new_spot(
    w: &Write<'_>,
    p: ProfileId,
    name: &str,
    (by, now): (Option<i64>, i64),
) -> Result<i64, ActionError> {
    let new = journal_spots::New {
        id: None,
        name: &name.to_owned(),
        created: now,
        created_by: by,
    };
    Ok(journal_spots::insert(w, p, &new)?)
}

/// The spot of this name, in any letter case, made where there is none
fn spot_named(
    w: &Write<'_>,
    p: ProfileId,
    name: &str,
    (by, now): (Option<i64>, i64),
    rows: &mut Rows,
) -> Result<i64, ActionError> {
    let wanted = casefold(name);
    let found = rows
        .journal_spots
        .iter()
        .find(|spot| casefold(&spot.name) == wanted);
    if let Some(spot) = found {
        return Ok(spot.id);
    }
    // one that can't be read may be it
    if !read_whole(rows, "journal_spots") {
        return Err(ActionError::Unreadable);
    }
    let id = new_spot(w, p, name, (by, now))?;
    rows.journal_spots.push(JournalSpotRow {
        id,
        profile_id: p.0,
        name: name.into(),
        created: now,
        created_by: by,
    });
    Ok(id)
}

/// Makes the entry's photos exactly these, each of the spot it names or of none; the ones it names no more go
fn attach(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    entry: i64,
    photos: &[Named],
    rows: &mut Rows,
) -> Result<(), ActionError> {
    let gone = |photo: &JournalPhotoRow| {
        photo.entry_id == Some(entry) && !photos.iter().any(|named| named.id == photo.id)
    };
    for photo in rows.journal_photos.iter().filter(|photo| gone(photo)) {
        drop_photo(d, w, p, photo)?;
    }
    rows.journal_photos.retain(|photo| !gone(photo));
    sweep(d, w, c, p, rows, photos)?;
    for named in photos {
        let spot = match named.spot.is_empty() {
            true => None,
            false => {
                let made = (who(c).0, c.seconds());
                Some(spot_named(w, p, &named.spot, made, rows)?)
            }
        };
        let changes = [
            journal_photos::Change::EntryId(Some(entry)),
            journal_photos::Change::SpotId(spot),
        ];
        journal_photos::update(w, p, named.id, &changes)?;
        let row = rows.journal_photos.iter_mut();
        for row in row.filter(|row| row.id == named.id) {
            (row.entry_id, row.spot_id) = (Some(entry), spot);
        }
    }
    tidy(w, p, rows)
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
            WallError::Busy { .. } | WallError::GaveWay => {
                return refused(Kind::Busy, PHOTO_BUSY);
            }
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
        let mut rows = d.rows_of(w, p, &["journal_photos"])?;
        sweep(d, w, c, p, &mut rows, &[])?;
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

// ------------------------------------------------------------ the spots

/// A change of the spots, which gives the entries whose photos it changed
fn spot_act(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    action: &str,
    f: impl FnOnce(&Write<'_>, &mut Rows) -> Result<Vec<i64>, ActionError>,
) -> Result<Done<Vec<i64>>, ActionError> {
    act(d, c, p, |w| {
        let mut rows = d.rows_of(w, p, &["journal_photos", "journal_spots"])?;
        let entries = f(w, &mut rows)?;
        w.bump(p)?;
        log(d, w, c, p, action, None)?;
        Ok(entries)
    })
}

/// Refuses where one of these is no spot of the profile's, or where a spot's name can't be read: whether another is
/// called the same can't be told then
fn are_spots(rows: &Rows, ids: &[i64]) -> Result<(), ActionError> {
    if !read_whole(rows, "journal_spots") {
        return Err(ActionError::Unreadable);
    }
    let there = |id: &i64| rows.journal_spots.iter().any(|spot| spot.id == *id);
    match ids.iter().all(there) {
        true => Ok(()),
        false => Err(refused(Kind::Gone, NO_SPOT)),
    }
}

/// The entries with a photo of this spot
fn entries_of(rows: &Rows, spot: i64) -> Vec<i64> {
    let of = rows.journal_photos.iter();
    let of = of.filter(|photo| photo.spot_id == Some(spot));
    let of: BTreeSet<i64> = of.filter_map(|photo| photo.entry_id).collect();
    of.into_iter().collect()
}

/// Calls a spot something else, never what another is called. Gives the entries whose photos are of it
pub fn rename_spot(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    spot: i64,
    name: &str,
) -> Result<Done<Vec<i64>>, ActionError> {
    spot_act(d, c, p, "spot.rename", |w, rows| {
        are_spots(rows, &[spot])?;
        let name = spot_name(&text(name)).map_err(wrong)?;
        if name.is_empty() {
            return Err(wrong("Give the spot a name."));
        }
        let wanted = casefold(&name);
        let mut others = rows.journal_spots.iter().filter(|other| other.id != spot);
        if let Some(other) = others.find(|other| casefold(&other.name) == wanted) {
            let words = format!(
                "There's a spot called “{}” already: merge the two instead.",
                other.name
            );
            return Err(refused(Kind::Conflict, words));
        }
        journal_spots::update(w, p, spot, &[journal_spots::Change::Name(&name)])?;
        Ok(entries_of(rows, spot))
    })
}

/// Makes every photo of a spot one of `into`, which keeps its name; the spot goes. Gives the entries changed
pub fn merge_spots(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    spot: i64,
    into: i64,
) -> Result<Done<Vec<i64>>, ActionError> {
    spot_act(d, c, p, "spot.merge", |w, rows| {
        are_spots(rows, &[spot, into])?;
        if spot == into {
            return Err(wrong("Pick another spot to merge it with."));
        }
        let changed = entries_of(rows, spot);
        let of = rows.journal_photos.iter_mut();
        for photo in of.filter(|photo| photo.spot_id == Some(spot)) {
            let change = journal_photos::Change::SpotId(Some(into));
            journal_photos::update(w, p, photo.id, &[change])?;
            photo.spot_id = Some(into);
        }
        tidy(w, p, rows)?;
        Ok(changed)
    })
}

/// Takes a photo off its spot; it stays with its entry, which is given
pub fn untag(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    photo: i64,
) -> Result<Done<Vec<i64>>, ActionError> {
    spot_act(d, c, p, "spot.untag", |w, rows| {
        let whole = read_whole(rows, "journal_photos");
        let row = rows.journal_photos.iter_mut().find(|row| row.id == photo);
        let found = row.and_then(|row| {
            row.spot_id?;
            Some((row.entry_id?, row))
        });
        let Some((entry, row)) = found else {
            return Err(match whole {
                true => refused(Kind::Gone, "That photo isn't of a spot any more."),
                false => ActionError::Unreadable,
            });
        };
        journal_photos::update(w, p, photo, &[journal_photos::Change::SpotId(None)])?;
        row.spot_id = None;
        tidy(w, p, rows)?;
        Ok(vec![entry])
    })
}

// ------------------------------------------------------------ an export loaded back

/// An entry an export lists, as it is kept, without its photos (`export._entry`)
fn from_export(x: &Value, today: Date) -> Checked<Object> {
    let Value::Object(e) = x else {
        return Err("it isn't an object".to_owned());
    };
    if listed(e, "photos")?.len() > PHOTOS_MOST {
        return Err(format!("it has more than {PHOTOS_MOST} photos"));
    }
    let kind = at(e, "kind");
    let Some(of) = Of::read(kind) else {
        return Err("it isn't a note, a symptom, a side effect or a mood".to_owned());
    };
    let t = when(at(e, "t"), of == Of::Mood, today)?;
    let note = words(at(e, "note"), NOTE_MOST, "note")?;
    let mut body = Object::from([("kind", kind.clone()), ("t", Value::Str(t))]);
    if of == Of::Mood {
        let mood = scale(at(e, "mood"), "Mood is a whole number from 0 to 10.")?;
        let energy = scale(at(e, "energy"), "Energy is a whole number from 0 to 10.")?;
        if mood == Value::Null && energy == Value::Null {
            return Err("a mood entry with no mood or energy level".to_owned());
        }
        body.insert("mood", mood);
        body.insert("energy", energy);
        body.insert("note", Value::Str(note));
        return Ok(body);
    }
    let title = words(at(e, "title"), TITLE_MOST, "title")?;
    body.insert("title", text(&title));
    if of == Of::Note {
        if note.is_empty() {
            return Err("a note with nothing written in it".to_owned());
        }
        body.insert("note", Value::Str(note));
        return Ok(body);
    }
    if title.is_empty() {
        return Err("it doesn't say what the symptom or side effect was".to_owned());
    }
    let why = "its severity isn't a whole number from 0 to 10";
    body.insert("severity", scale(at(e, "severity"), why)?);
    body.insert("note", Value::Str(note));
    let med = words(at(e, "med"), MED_MOST, "medication")?;
    let med = if med.is_empty() {
        Value::Null
    } else {
        Value::Str(med)
    };
    body.insert("med", med);
    let places = places(at(e, "where"))?;
    if !places.is_empty() {
        body.insert("where", Value::Array(places));
    }
    let group = words(at(e, "group"), GROUP_MOST, "group's name")?;
    let group = join_words(&group);
    if !group.is_empty() {
        body.insert("group", Value::Str(group));
    }
    Ok(body)
}

/// The journal of an export's data, each entry as it is kept. Needs no database: for an upload before its review too
pub(crate) fn check_back<'a>(c: &Call<'_>, data: &'a Object) -> Result<Vec<Part<'a>>, ActionError> {
    let today = c.day_in(c.zone);
    parts(data, "journal", "journal entry", |x| from_export(x, today))
}

/// A photo an export names, looked at: whoever gives its bytes has had the helper take its notes out before the write
/// lock was taken, and what is still in it is taken out here
fn photo_back(d: &Desk, data: &[u8], file: &str) -> Result<photo::Taken, ActionError> {
    let refused = |why: &str| wrong(format!("A photo in the export's journal ({file}) {why}"));
    if u64::try_from(data.len()).unwrap_or(u64::MAX) > d.photo_most() {
        return Err(refused("is larger than this server keeps."));
    }
    photo::taken(data).map_err(|why| refused(&format!("can't be kept: {}", why.said())))
}

/// Puts back an export's journal with its photos: an entry made by the same person at the same moment is here already,
/// and so is a second mood for a day. Where a row of the profile's can't say whether it is that one, what may be it is
/// left out and counted as here
pub(crate) fn load_back(
    w: &Write<'_>,
    back: &mut Back<'_>,
    given: &[Part<'_>],
) -> Result<(), ActionError> {
    let (d, p, now) = (back.d, back.p, back.c.seconds());
    let held = d.rows_of(w, p, &TABLES)?;
    // one whose body can't be read may be any day's mood
    let mood_untold = held
        .journal
        .iter()
        .any(|row| !matches!(row.body, Value::Object(_)));
    let moment_untold = unstamped(&held, "journal");
    let mut spots = HashMap::new();
    for spot in &held.journal_spots {
        spots.entry(casefold(&spot.name)).or_insert(spot.id);
    }
    let spot_untold = !read_whole(&held, "journal_spots");
    // the photos of the export that a copy was made of
    let mut copied = HashSet::new();
    let had = held.journal.iter();
    let mut here = Here::of(had.map(|row| (row.created, &*row.created_name, row.id)));
    let mut moods = BTreeMap::new();
    for row in &held.journal {
        if let Value::Object(body) = &row.body
            && Of::read(at(body, "kind")) == Some(Of::Mood)
            && let Value::Str(t) = at(body, "t")
        {
            moods.insert(t.clone(), row.id);
        }
    }
    for part in given {
        let stamps = Stamps::of(part.given);
        let mood = match (Of::read(at(&part.body, "kind")), at(&part.body, "t")) {
            (Some(Of::Mood), Value::Str(t)) => Some(t),
            _ => None,
        };
        let found = here.take(&stamps);
        let found = found.or_else(|| moods.get(mood?).copied());
        if let Some(row) = found {
            back.ids.mapped(IdKind::Journal, part.given, row);
            back.counts.add("here", 1);
            continue;
        }
        if (mood.is_some() && mood_untold) || (stamps.at.is_some() && moment_untold) {
            back.counts.add("here", 1);
            continue;
        }
        let made = stamps.made(now);
        let new = rows::New {
            id: None,
            body: &Kept(Value::Object(part.body.clone())),
            created_by: None,
            created_name: &stamps.by,
            created: made,
            changed_by: None,
            changed_name: stamps.changed_by.as_deref(),
            changed: stamps.changed,
        };
        let id = rows::insert(w, p, &new)?;
        if let Some(t) = mood {
            moods.insert(t.clone(), id);
        }
        back.ids.mapped(IdKind::Journal, part.given, id);
        back.counts.add("journal", 1);
        let photos = match part.given {
            Value::Object(x) if mood.is_none() => at(x, "photos"),
            _ => &Value::Null,
        };
        let photos = match photos {
            Value::Array(photos) => photos.as_slice(),
            _ => &[],
        };
        let mut pictures = Vec::with_capacity(photos.len());
        for photo in photos {
            let found = match photo {
                Value::Object(photo) => match at(photo, "file") {
                    Value::Str(file) => (back.photo)(file).map(|data| (photo, file, data)),
                    _ => None,
                },
                _ => None,
            };
            let Some((photo, file, data)) = found else {
                back.counts.add("photos_missing", 1);
                continue;
            };
            let taken = photo_back(d, &data, file)?;
            if !copied.insert(file.as_str()) {
                let size = u64::try_from(taken.data.len()).unwrap_or(u64::MAX);
                // a file takes room on the disk however little it holds
                let size = size.max(COPY_LEAST);
                back.again = back
                    .again
                    .checked_sub(size)
                    .ok_or_else(|| wrong(REPEATED))?;
            }
            let line = |given: &Value, most: usize| match given {
                Value::Str(given) => first(&join_words(&straight(given)), most).to_owned(),
                _ => String::new(),
            };
            let spot = match at(photo, "spot") {
                Value::Object(spot) => at(spot, "name"),
                spot => spot,
            };
            let spot = line(spot, SPOT_MOST);
            let wanted = casefold(&spot);
            let spot = match spots.get(&wanted) {
                _ if spot.is_empty() => None,
                Some(&id) => Some(id),
                // one that can't be read may be it
                None if spot_untold => {
                    back.counts.add("here", 1);
                    None
                }
                None => {
                    let id = new_spot(w, p, &spot, (None, now))?;
                    spots.insert(wanted, id);
                    Some(id)
                }
            };
            let of = (Some(id), spot);
            let kept = keep_photo(d, w, p, &taken, back.files, of, (None, made))?;
            let alt = line(at(photo, "alt"), ALT_MOST);
            pictures.push(Named {
                id: kept.id,
                alt,
                spot: String::new(),
            });
            back.counts.add("photos", 1);
        }
        if !pictures.is_empty() {
            let mut body = part.body.clone();
            body.insert("photos", kept(&pictures));
            let body = Kept(Value::Object(body));
            rows::update(w, p, id, &[rows::Change::Body(&body)])?;
        }
    }
    Ok(())
}
