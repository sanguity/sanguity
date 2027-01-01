//! What an upload holds: the exports in it, their JSON files, and the values in those as an export writes them

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;

use pycompat::json::{Int, NonFinite, Object, Value};

use super::EpicRefusal;
use crate::Edition;
use crate::import::shared::under;
use crate::import::{Ask, Budget, Files, Open, OpenError, Refusal, Rel, Stop};
use crate::labs::names::truthy;
use crate::read::json::{self, Counted, Floats, JsonRefusal};

/// How much of a file says whether it is JSON
const HEAD_BYTES: u64 = 4096;

/// The refusal of a value of another kind than an export writes
pub(super) fn shape() -> Stop {
    Refusal::Epic(EpicRefusal::Shape).into()
}

/// A value, where it says something
pub(super) fn said(v: Option<&Value>) -> Option<&Value> {
    v.filter(|v| truthy(v))
}

/// The value of a field
pub(super) fn get<'a>(o: Option<&'a Object>, name: &str) -> Option<&'a Value> {
    o.and_then(|o| o.get(name))
}

/// An object, none where nothing is said
pub(super) fn dict(v: Option<&Value>) -> Result<Option<&Object>, Stop> {
    match said(v) {
        None => Ok(None),
        Some(Value::Object(o)) => Ok(Some(o)),
        Some(_) => Err(shape()),
    }
}

/// A value that has to be an object
pub(super) fn object(v: &Value) -> Result<&Object, Stop> {
    match v {
        Value::Object(o) => Ok(o),
        _ => Err(shape()),
    }
}

/// A list, empty where nothing is said
pub(super) fn list(v: Option<&Value>) -> Result<&[Value], Stop> {
    match said(v) {
        None => Ok(&[]),
        Some(Value::Array(items)) => Ok(items),
        Some(_) => Err(shape()),
    }
}

/// What going over a value meets: a list's items, a text's characters or an object's names
pub(super) fn over<'a>(
    v: Option<&'a Value>,
) -> Result<Box<dyn Iterator<Item = std::borrow::Cow<'a, Value>> + 'a>, Stop> {
    use std::borrow::Cow;
    Ok(match said(v) {
        None => Box::new(std::iter::empty()),
        Some(Value::Array(items)) => Box::new(items.iter().map(Cow::Borrowed)),
        Some(Value::Str(s)) => Box::new(s.chars().map(|c| Cow::Owned(Value::Str(c.to_string())))),
        Some(Value::Object(o)) => Box::new(
            o.keys()
                .map(|k| Cow::Owned(Value::Str(k.as_str().to_owned()))),
        ),
        Some(_) => return Err(shape()),
    })
}

/// A text, "" where nothing is said
pub(super) fn text(v: Option<&Value>) -> Result<&str, Stop> {
    match said(v) {
        None => Ok(""),
        Some(Value::Str(s)) => Ok(s),
        Some(_) => Err(shape()),
    }
}

/// A text or nothing, as a record keeps it
pub(super) fn kept(v: Option<&Value>) -> Result<Option<&str>, Stop> {
    match v {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Str(s)) => Ok(Some(s)),
        Some(_) => Err(shape()),
    }
}

/// Whether a value is the whole number `n`
pub(super) fn is_number(v: &Value, n: i32) -> bool {
    match v {
        Value::Int(Int::Small(x)) => *x == i64::from(n),
        Value::Float(x) => *x == f64::from(n),
        _ => false,
    }
}

// ---------------------------------------------------------------- the exports

/// What marks an export's folder: a folder in it, and how the name of the file there ends
const PARTS: [(&str, &str); 4] = [
    ("test-results", "test_results_raw.json"),
    ("messages", "messages.json"),
    ("messages", "messages_long_conversations_full.json"),
    ("letters", "letters.json"),
];

/// The first file of each kind in one export's folder
#[derive(Default)]
pub(super) struct Parts<'a> {
    pub results: Option<&'a Rel>,
    pub messages: Option<&'a Rel>,
    pub long: Option<&'a Rel>,
    pub letters: Option<&'a Rel>,
}

impl<'a> Parts<'a> {
    fn slot(&mut self, part: usize) -> Option<&mut Option<&'a Rel>> {
        [
            &mut self.results,
            &mut self.messages,
            &mut self.long,
            &mut self.letters,
        ]
        .into_iter()
        .nth(part)
    }
}

/// The folder a file is of and its kind, by its place in [`PARTS`]
fn marks(rel: &str) -> Option<(&str, usize)> {
    let path = rel.strip_suffix('\n').unwrap_or(rel);
    let (dir, name) = path.rsplit_once('/')?;
    let (root, folder) = match dir.rfind('/') {
        Some(at) => dir.split_at_checked(at + 1)?,
        None => ("", dir),
    };
    if root.starts_with('/') || root.contains("//") {
        return None;
    }
    let part = PARTS
        .iter()
        .position(|(in_folder, ends)| folder == *in_folder && name.ends_with(ends))?;
    Some((root, part))
}

/// The upload's files by name, so that a folder's are found without going over all of them
pub(super) struct Upload<'a>(Vec<(&'a Rel, &'a dyn Open)>);

impl<'a> Upload<'a> {
    pub(super) fn new(files: &'a Files, b: &mut Budget) -> Result<Upload<'a>, Stop> {
        let mut all = Vec::new();
        for (rel, file) in files.iter() {
            b.cells(1 + rel.len() / 64)?;
            b.hold(size_of::<(&Rel, &dyn Open)>())?;
            all.push((rel, file));
        }
        // of a name given twice, the first stays first
        all.sort_by(|a, b| a.0.cmp(b.0));
        Ok(Upload(all))
    }

    pub(super) fn all(&self) -> impl Iterator<Item = (&'a Rel, &'a dyn Open)> {
        self.0.iter().copied()
    }

    /// Where the names that are not before `name` begin
    fn from(&self, name: &str) -> impl Iterator<Item = (&'a Rel, &'a dyn Open)> {
        let at = self.0.partition_point(|(rel, _)| rel.as_str() < name);
        self.0.get(at..).unwrap_or_default().iter().copied()
    }

    pub(super) fn get(&self, name: &str) -> Option<&'a dyn Open> {
        let (rel, file) = self.from(name).next()?;
        (rel == name).then_some(file)
    }

    /// The files in a folder, given with its "/"
    pub(super) fn under(&self, folder: &str) -> impl Iterator<Item = (&'a Rel, &'a dyn Open)> {
        self.from(folder)
            .take_while(move |(rel, _)| rel.starts_with(folder))
    }
}

/// The exports in an upload, by their folder ("" or "path/")
pub(super) fn roots<'a>(
    upload: &Upload<'a>,
    b: &mut Budget,
) -> Result<BTreeMap<&'a str, Parts<'a>>, Stop> {
    let mut roots: BTreeMap<&str, Parts> = BTreeMap::new();
    for (rel, _) in upload.all() {
        b.cells(1 + rel.len() / 64)?;
        let Some((root, part)) = marks(rel) else {
            continue;
        };
        if !roots.contains_key(root) {
            b.hold(2 * size_of::<(&str, Parts)>())?;
        }
        if let Some(slot) = roots.entry(root).or_default().slot(part) {
            slot.get_or_insert(rel);
        }
    }
    // long conversations alone mark none
    roots.retain(|_, p| p.results.is_some() || p.messages.is_some() || p.letters.is_some());
    Ok(roots)
}

/// The files of a kind an export is read for one of, past that one
pub(super) fn more<'a>(upload: &Upload<'a>, roots: &BTreeMap<&str, Parts>) -> Vec<&'a Rel> {
    let past = |rel: &&Rel| {
        marks(rel).is_some_and(|(root, part)| {
            let Some(p) = roots.get(root) else {
                return false;
            };
            let chosen = [p.results, p.messages, p.long, p.letters];
            chosen
                .get(part)
                .copied()
                .flatten()
                .is_some_and(|c| c != *rel)
        })
    };
    upload.all().map(|(rel, _)| rel).filter(past).collect()
}

/// Each export's files: those in its own folders, and its list of visits
pub(super) fn files_of(
    files: &Files,
    b: &mut Budget,
) -> Result<BTreeMap<String, BTreeSet<Rel>>, Stop> {
    const HELD: [&str; 6] = [
        "test-results/",
        "messages/",
        "letters/",
        "documents/",
        "visit-records/",
        "admissions.json",
    ];
    let roots: BTreeSet<&str> = roots(&Upload::new(files, b)?, b)?.into_keys().collect();
    for (rel, _) in files.iter() {
        b.cells(1 + rel.len() / 64)?;
        b.hold(2 * size_of::<Rel>() + rel.len())?;
    }
    Ok(under(
        files.iter().map(|(rel, _)| rel),
        &roots,
        |_, below| HELD.iter().any(|h| below.starts_with(h)),
    ))
}

/// Whether a file starts as a JSON object does. One that can't be opened is taken to on the server, so that reading it
/// stops the import.
fn looks_json(file: Option<&dyn Open>, a: &Ask) -> Result<bool, Stop> {
    let mut head = Vec::new();
    let read = file.ok_or(OpenError::Missing).and_then(|f| {
        let read = f.open()?.take(HEAD_BYTES).read_to_end(&mut head);
        read.map_err(|_| OpenError::Unreadable)
    });
    if read.is_err() {
        return match a.edition {
            Edition::Server => Ok(true),
            Edition::Phone => Err(Stop::Unreadable),
        };
    }
    let first = head.iter().find(|c| !b"\xef\xbb\xbf \t\r\n".contains(c));
    Ok(first == Some(&b'{'))
}

/// How sure the upload is a MyChart export
pub(super) fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let mut best = 0.0_f64;
    let upload = Upload::new(files, b)?;
    let looks = |rel: Option<&Rel>| looks_json(rel.and_then(|rel| upload.get(rel)), a);
    for parts in roots(&upload, b)?.into_values() {
        let score = if parts.results.is_some() {
            if looks(parts.results)? { 1.0 } else { 0.3 }
        } else if parts.messages.is_some() && parts.letters.is_some() {
            if looks(parts.messages)? { 0.97 } else { 0.3 }
        } else if looks(parts.messages.or(parts.letters))? {
            0.6
        } else {
            0.0
        };
        best = best.max(score);
    }
    Ok(best)
}

// ---------------------------------------------------------------- JSON

/// A JSON object read, and what it takes
pub(super) struct Json {
    pub object: Object,
    held: u64,
}

impl Json {
    pub(super) fn done(self, b: &mut Budget) {
        drop(self.object);
        b.release(usize::try_from(self.held).unwrap_or(usize::MAX));
    }
}

/// Why a JSON file of an export isn't used, or how many numbers no browser reads it held
pub(super) enum Loaded {
    Object(Json, u32),
    /// The words a note says, the file left out, and the numbers left out of it where it was read
    Not(String, u32),
}

pub(super) fn load(rel: &Rel, file: &dyn Open, a: &Ask, b: &mut Budget) -> Result<Loaded, Stop> {
    let before = b.held();
    let read = json::load(
        rel,
        file,
        NonFinite::LeaveOut,
        Floats::Plain,
        Counted::WithUpload,
        b,
    );
    let loaded = match read {
        Ok(loaded) => loaded,
        Err(Stop::Refused(Refusal::Json(why))) => {
            return match &why {
                JsonRefusal::TooLarge { .. } => Err(Refusal::Json(why).into()),
                JsonRefusal::TooDeep { .. } => Ok(Loaded::Not(why.said(a.edition), 0)),
                _ => {
                    let words = why.said(a.edition);
                    let words = pycompat::text::first(&words, 80);
                    let said = format!(
                        "{rel} couldn't be read ({}: {words}) and was left out.",
                        why.python_class()
                    );
                    Ok(Loaded::Not(said, 0))
                }
            };
        }
        Err(stop) => return Err(stop),
    };
    let held = b.held().saturating_sub(before);
    match loaded.value {
        Value::Object(object) => Ok(Loaded::Object(Json { object, held }, loaded.left_out)),
        _ => {
            b.release(usize::try_from(held).unwrap_or(usize::MAX));
            let said =
                format!("{rel} isn't the JSON object an Epic export writes, so it was left out.");
            Ok(Loaded::Not(said, loaded.left_out))
        }
    }
}
