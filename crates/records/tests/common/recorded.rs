//! The recordings of what 0.4.2 answers (tests/fixtures/recorded), as tests read them and compare with them

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

use pycompat::date::{Date, DateTime};
use pycompat::json::{self, Int, Options, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::labs::names::LabNames;
use records::snapshot::ctx::{Attached, Ctx, FileError, FileRef, Listing};
use records::snapshot::rows::{Rows, unmarked};
use records::snapshot::shelf::{Explanations, Presets, Shelf, TestPages};
use vault::password::Pepper;

use super::canon::{self, Randoms};

/// A case of a recording: `id` is its folder under tests/fixtures/recorded, as "server/made/person"
pub struct Case {
    pub id: String,
    pub folder: PathBuf,
}

pub fn repository() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

/// The recordings that are committed, large layers as hashes
fn committed() -> PathBuf {
    repository().join("tests/fixtures/recorded")
}

/// The recordings read: the folder `SANGUITY_RECORDED` names, which has to hold each committed case, whole; else the
/// committed ones
fn recorded() -> PathBuf {
    std::env::var_os("SANGUITY_RECORDED").map_or_else(committed, PathBuf::from)
}

fn walk(folder: &Path, id: &str, layer: &str, out: &mut Vec<Case>) -> io::Result<()> {
    if folder.join(layer).is_file() {
        out.push(Case {
            id: id.to_owned(),
            folder: folder.to_owned(),
        });
    }
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        if entry.file_type()?.is_dir() {
            let name = entry.file_name().to_string_lossy().into_owned();
            walk(&entry.path(), &format!("{id}/{name}"), layer, out)?;
        }
    }
    Ok(())
}

/// Every case of the server's and the phone's recordings that has the layer, by its id
pub fn cases(layer: &str) -> io::Result<Vec<Case>> {
    cases_from(layer, &recorded())
}

/// The same, read from `folder`: which cases there are is what the committed recordings say
pub fn cases_from(layer: &str, folder: &Path) -> io::Result<Vec<Case>> {
    let mut out = Vec::new();
    for root in ["server", "phone"] {
        walk(
            &committed().join(root),
            root,
            &format!("{layer}.json"),
            &mut out,
        )?;
    }
    for case in &mut out {
        case.folder = folder.join(&case.id);
    }
    out.sort_by(|a, b| a.id.cmp(&b.id));
    Ok(out)
}

pub fn case(id: &str) -> Case {
    Case {
        id: id.to_owned(),
        folder: recorded().join(id),
    }
}

/// A JSON text as Python reads it
pub fn parsed(text: &str) -> Result<Value, String> {
    let options = Options {
        max_depth: 512,
        keep_decimals: false,
    };
    match json::read(text, &options) {
        Ok(read) => Ok(read.value),
        Err(e) => Err(e.to_string()),
    }
}

/// A large layer is recorded as a count and a hash for each section
pub fn is_summarised(value: &Value) -> bool {
    matches!(value, Value::Object(map) if map.contains_key("summarised"))
}

impl Case {
    pub fn text(&self, layer: &str) -> Result<String, String> {
        let path = self.folder.join(format!("{layer}.json"));
        fs::read_to_string(path).map_err(|e| format!("{} {layer}: {e}", self.id))
    }

    /// A layer read. Only a committed one may be held as hashes.
    pub fn value(&self, layer: &str) -> Result<Value, String> {
        let value = parsed(&self.text(layer)?)?;
        if is_summarised(&value) && !self.folder.starts_with(committed()) {
            return Err(format!("{} {layer}: only hashes", self.id));
        }
        Ok(value)
    }

    /// `case.json`'s value of a key, as a text
    pub fn said(&self, key: &str) -> Result<String, String> {
        match self.value("case")? {
            Value::Object(about) => match about.get(key) {
                Some(Value::Str(text)) => Ok(text.clone()),
                _ => Err(format!("{}: case.json says no {key}", self.id)),
            },
            _ => Err(format!("{}: case.json", self.id)),
        }
    }

    /// The random values the case was given
    pub fn random(&self) -> Result<Vec<String>, String> {
        let about = self.value("case")?;
        let Value::Object(about) = about else {
            return Err(format!("{}: case.json", self.id));
        };
        let Some(Value::Array(given)) = about.get("random") else {
            return Ok(Vec::new());
        };
        let texts = given.iter().filter_map(|v| match v {
            Value::Str(text) => Some(text.clone()),
            _ => None,
        });
        Ok(texts.collect())
    }

    pub fn edition(&self) -> Edition {
        if self.id.starts_with("phone/") {
            Edition::Phone
        } else {
            Edition::Server
        }
    }
}

/// The case's rows; None where the recording holds only their hashes
pub fn rows(case: &Case) -> Result<Option<Rows>, String> {
    let layer = case.value("rows")?;
    if is_summarised(&layer) {
        return Ok(None);
    }
    match Rows::read(layer) {
        Ok(rows) => Ok(Some(rows)),
        Err(e) => Err(format!("{}: {e}", case.id)),
    }
}

/// The profile's files as the rows layer holds them, by path, with where the profile's own lie
pub struct Folder {
    pub held: BTreeMap<String, Vec<u8>>,
    pub profile: i64,
}

/// A name that is one file's and no path
fn plain(name: &str) -> Result<&str, FileError> {
    match name {
        "" | "." | ".." => Err(FileError::Unreadable),
        _ if name.contains(['/', '\\']) => Err(FileError::Unreadable),
        _ => Ok(name),
    }
}

/// The folder a path's file is in
fn folder_of(path: &str) -> &str {
    path.rsplit_once('/').map_or("", |(folder, _)| folder)
}

impl Folder {
    fn own(&self, rest: &str) -> String {
        format!("<data>/profiles/{}/{rest}", self.profile)
    }

    /// Where a file lies, as the recordings write paths
    fn path(&self, file: &FileRef) -> Result<String, FileError> {
        Ok(match file {
            FileRef::Document { path, part: None } => path.to_string(),
            FileRef::Document {
                path,
                part: Some(part),
            } => {
                for name in part.split('/') {
                    plain(name)?;
                }
                format!("{}/{part}", folder_of(path))
            }
            FileRef::InsurancePhoto { file } => self.own(&format!("insurance/{}", plain(file)?)),
            FileRef::JournalPhoto { file } => self.own(&format!("journal/{}", plain(file)?)),
            FileRef::WatchFile { path } => path.to_string(),
            FileRef::WatchOwn => self.own("watch/daily.json"),
            FileRef::WatchSide => self.own("watch/apple-health.json"),
            FileRef::WatchImport { import: Some(n) } => {
                self.own(&format!("watch/imports/{n}.json"))
            }
            FileRef::WatchImport { import: None } => self.own("watch/imports/legacy.json"),
            FileRef::Ecg { name, watch_file } => {
                let name = format!("ecg/{}.json.gz", plain(name)?);
                let beside = watch_file
                    .as_deref()
                    .map(|w| format!("{}/{name}", folder_of(w)));
                match beside.filter(|path| self.held.contains_key(path)) {
                    Some(path) => path,
                    None => self.own(&format!("watch/{name}")),
                }
            }
            FileRef::CycleReceived => {
                format!("<data>/watch/profiles/{}/cycle.json", self.profile)
            }
            FileRef::CycleImport { import } => self.own(&format!("watch/cycle/{import}.json")),
            FileRef::Upload { upload, file } => {
                self.own(&format!("uploads/{upload}/{}", plain(file)?))
            }
        })
    }
}

impl Attached for Folder {
    fn open(&self, file: &FileRef) -> Result<Box<dyn Read + '_>, FileError> {
        match self.held.get(&self.path(file)?) {
            Some(bytes) => Ok(Box::new(bytes.as_slice())),
            None => Err(FileError::Missing),
        }
    }

    fn exists(&self, file: &FileRef) -> bool {
        self.path(file)
            .is_ok_and(|path| self.held.contains_key(&path))
    }

    fn list(&self, folder: Listing) -> Result<Vec<Box<str>>, FileError> {
        let folder = self.own(match folder {
            Listing::WatchImports => "watch/imports/",
            Listing::CycleImports => "watch/cycle/",
        });
        let names = self.held.keys().filter_map(|p| p.strip_prefix(&folder));
        Ok(names.filter(|n| !n.contains('/')).map(Box::from).collect())
    }

    fn same(&self, a: &FileRef, b: &FileRef) -> bool {
        matches!((self.path(a), self.path(b)), (Ok(a), Ok(b)) if a == b)
    }
}

/// The files of a rows layer. A watch file, which the layer holds parsed, is written as JSON again.
pub fn files(case: &Case) -> Result<Folder, String> {
    let mut out = BTreeMap::new();
    let Value::Object(layer) = case.value("rows")? else {
        return Err(format!("{}: rows", case.id));
    };
    let profile = match layer.get("profiles") {
        Some(Value::Array(rows)) => match rows.first() {
            Some(Value::Object(row)) => match row.get("id") {
                Some(Value::Int(Int::Small(id))) => *id,
                _ => return Err(format!("{}: a profile", case.id)),
            },
            _ => return Err(format!("{}: a profile", case.id)),
        },
        _ => return Err(format!("{}: profiles", case.id)),
    };
    let Some(Value::Array(files)) = layer.get("files") else {
        return Ok(Folder { held: out, profile });
    };
    for file in files {
        let (Value::Object(file), unread) = (file, format!("{}: a file", case.id)) else {
            return Err(format!("{}: a file", case.id));
        };
        let (Some(Value::Str(path)), Some(content)) = (file.get("path"), file.get("content"))
        else {
            return Err(unread);
        };
        let bytes = match content {
            Value::Object(held) if held.len() == 1 && held.contains_key("base64") => {
                let Some(Value::Str(text)) = held.get("base64") else {
                    return Err(unread);
                };
                vault::base::decode_strict(text.as_bytes()).ok_or(unread)?
            }
            parsed => {
                let style = json::Style {
                    ascii: false,
                    sort_keys: false,
                    compact: false,
                };
                json::write(&unmarked(parsed.clone()), style).into_bytes()
            }
        };
        out.insert(path.clone(), bytes);
    }
    Ok(Folder { held: out, profile })
}

/// What a case's rules are told: its instant, its zone and day, its edition, and what comes with Sanguity
pub struct World {
    pub now: DateTime,
    pub today: Date,
    pub zone: Zone,
    pub edition: Edition,
    pub shelf: Shelf,
    pub pepper: Pepper,
}

/// The day an instant falls on in the zones and at the times the recordings use
fn day_there(now: &DateTime, zone: &str) -> Result<Date, String> {
    let hours: i64 = match zone {
        "UTC" => 0,
        // clocks there go forward on 2026-03-08 and back on 2026-11-01
        "America/New_York" if (3, 8) <= (now.date.month, now.date.day) && now.date.month < 11 => -4,
        "America/New_York" => -5,
        "Pacific/Auckland" => 13,
        _ => return Err(format!("no offset written down for {zone}")),
    };
    let day = now.date.ordinal() + (i64::from(now.hour) + hours).div_euclid(24);
    Date::from_ordinal(day).ok_or_else(|| "no such day".to_owned())
}

fn bundled(name: &str) -> Result<String, String> {
    fs::read_to_string(repository().join(name)).map_err(|e| format!("{name}: {e}"))
}

/// The tables and texts at the top of the repository; no growth tables
pub fn shelf() -> Result<Shelf, String> {
    let labs = LabNames::read(&bundled("lab-aliases.json")?).map_err(|_| "lab-aliases.json")?;
    Ok(Shelf {
        labs,
        test_pages: TestPages(parsed(&bundled("lab-test-pages.json")?)?),
        explanations: Explanations(parsed(&bundled("explanations.json")?)?),
        presets: Presets(parsed(&bundled("condition-presets.json")?)?),
        growth: None,
    })
}

pub fn world(case: &Case) -> Result<World, String> {
    let (instant, zone) = (case.said("instant")?, case.said("zone")?);
    let now = DateTime::parse(&instant).ok_or("an instant that can't be read")?;
    let mut pepper = [0; 32];
    // tools/recorder/record.py's: bytes 32 to 63
    for (byte, value) in pepper.iter_mut().zip(32..) {
        *byte = value;
    }
    Ok(World {
        now,
        today: day_there(&now, &zone)?,
        zone: Zone::named(&zone).ok_or("a zone that isn't known")?,
        edition: case.edition(),
        shelf: shelf()?,
        pepper: Pepper::from_bytes(pepper),
    })
}

impl World {
    pub fn ctx(&self) -> Ctx<'_> {
        Ctx {
            now: self.now,
            today: self.today,
            zone: &self.zone,
            edition: self.edition,
            shelf: &self.shelf,
            pepper: &self.pepper,
        }
    }
}

/// Which recorded random value each one of ours stands for, one for one
#[derive(Default)]
struct Renamed {
    theirs: BTreeMap<String, String>,
    ours: BTreeMap<String, String>,
}

impl Renamed {
    /// Whether `got` is `held` once its random values are renamed
    fn same(&mut self, random: &Randoms, held: &str, got: &str) -> bool {
        let mut rest = got;
        for (i, part) in random.split(held).into_iter().enumerate() {
            let Some((piece, after)) = rest.split_at_checked(part.len()) else {
                return false;
            };
            rest = after;
            if i % 2 == 0 {
                if piece != part {
                    return false;
                }
                continue;
            }
            let hex = |s: &str| s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
            if hex(part) != hex(piece)
                || self
                    .theirs
                    .entry(part.to_owned())
                    .or_insert_with(|| piece.to_owned())
                    != piece
                || self
                    .ours
                    .entry(piece.to_owned())
                    .or_insert_with(|| part.to_owned())
                    != part
            {
                return false;
            }
        }
        rest.is_empty()
    }

    /// The path of the first difference, never a value
    fn differs(
        &mut self,
        random: &Randoms,
        held: &Value,
        got: &Value,
        path: &str,
    ) -> Option<String> {
        let here = || {
            Some(
                if path.is_empty() {
                    "the whole value"
                } else {
                    path
                }
                .to_owned(),
            )
        };
        match (held, got) {
            (Value::Str(a), Value::Str(b)) => (!self.same(random, a, b)).then(here).flatten(),
            (Value::Array(a), Value::Array(b)) => {
                let items = a.iter().zip(b).enumerate();
                let inside = items
                    .map(|(i, (a, b))| self.differs(random, a, b, &format!("{path}[{i}]")))
                    .find_map(|d| d);
                inside.or_else(|| (a.len() != b.len()).then(here).flatten())
            }
            (Value::Object(a), Value::Object(b)) => {
                for (i, ((key, a), (other, b))) in a.iter().zip(b.iter()).enumerate() {
                    if !self.same(random, key, other) {
                        return Some(format!("{path}.(key {i})"));
                    }
                    let at = format!("{path}.{}", key.as_str());
                    if let Some(found) = self.differs(random, a, b, &at) {
                        return Some(found);
                    }
                }
                (a.len() != b.len()).then(here).flatten()
            }
            // 1 and 1.0, 0.0 and -0.0 are written apart
            (a, b) => (canon::dumps(a) != canon::dumps(b)).then(here).flatten(),
        }
    }
}

/// Whether `got` in the canonical form is what the case's layer holds, its random values renamed one for one. A layer
/// held as hashes is compared section by section, by its top keys.
pub fn same(layer: &str, case: &Case, got: &Value) -> Result<(), String> {
    let text = canon::dumps(got);
    let held = case.text(layer)?;
    if text == held {
        return Ok(());
    }
    let held = parsed(&held)?;
    if is_summarised(&held) {
        let sections: Vec<(&str, &Value)> = match got {
            Value::Object(map) => map.iter().map(|(key, v)| (key.as_str(), v)).collect(),
            other => vec![("value", other)],
        };
        return same_hashes(layer, case, &sections, got);
    }
    let random = Randoms::new(&case.random()?);
    match Renamed::default().differs(&random, &held, &parsed(&text)?, "") {
        None => Ok(()),
        Some(path) => Err(format!("{} {layer}: differs at {path}", case.id)),
    }
}

/// The same for a layer held as hashes that names its own sections
pub fn same_hashes(
    layer: &str,
    case: &Case,
    sections: &[(&str, &Value)],
    whole: &Value,
) -> Result<(), String> {
    let Value::Object(held) = parsed(&case.text(layer)?)? else {
        return Err(format!("{} {layer}: not summarised", case.id));
    };
    let Value::Object(got) = canon::summarised(sections, whole, &case.random()?) else {
        return Err("no summary".to_owned());
    };
    let (Some(Value::Object(a)), Some(Value::Object(b))) =
        (held.get("summarised"), got.get("summarised"))
    else {
        return Err(format!("{} {layer}: not summarised", case.id));
    };
    let names = |map: &records::snapshot::records::Map| -> Vec<String> {
        map.keys().map(|k| k.as_str().to_owned()).collect()
    };
    if names(a) != names(b) {
        return Err(format!("{} {layer}: other sections", case.id));
    }
    if let Some((name, _)) = a.iter().find(|(name, v)| b.get(name) != Some(v)) {
        return Err(format!(
            "{} {layer}: section {} differs",
            case.id,
            name.as_str()
        ));
    }
    if held.get("sha256") != got.get("sha256") {
        return Err(format!("{} {layer}: the whole differs", case.id));
    }
    Ok(())
}
