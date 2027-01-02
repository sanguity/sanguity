//! What the rules are told besides the rows: the time, the reader and their settings, and how a file is opened

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::io::Read;
use std::sync::OnceLock;

use pycompat::date::{Date, DateTime};
use pycompat::json::{self, Options, Value};
use pycompat::zone::Zone;
use vault::password::Pepper;

use super::records::Map;
use super::rows::{Rows, SettingRow};
use super::shelf::Shelf;
use crate::Edition;

/// The time and place an answer is made at. `today` is the day it is in `zone`, the server's or the phone's own.
#[derive(Clone, Copy)]
pub struct Ctx<'a> {
    /// The instant, with its offset
    pub now: DateTime,
    pub today: Date,
    pub zone: &'a Zone,
    pub edition: Edition,
    pub shelf: &'a Shelf,
    pub pepper: &'a Pepper,
}

/// Who reads: their account, their effective settings on this profile and their own time zone
#[derive(Clone, Copy)]
pub struct Viewer<'a> {
    pub user: i64,
    pub settings: &'a Settings,
    pub zone: &'a Zone,
}

/// Every setting server/settings.py defines: key, scope, whether kept by profile, default, whether the install's own,
/// whether a phone takes only a value of the default's kind
/// (`python3 tools/pycompat_data.py records_settings`)
const DEFINED: &str = include_str!("../../tests/data/records_settings.tsv");

/// What the server's registry says of one setting
struct Defined {
    default: Value,
    by_profile: bool,
    /// One of the install's own that isn't private
    own: bool,
    /// A phone takes only a value of the default's kind
    lost: bool,
}

fn registry() -> &'static BTreeMap<&'static str, Defined> {
    static REGISTRY: OnceLock<BTreeMap<&'static str, Defined>> = OnceLock::new();
    REGISTRY.get_or_init(|| {
        let options = Options {
            max_depth: 8,
            keep_decimals: false,
        };
        let line = |line: &'static str| {
            let mut fields = line.split('\t');
            let (key, _scope, by_profile) = (fields.next()?, fields.next()?, fields.next()?);
            let default = json::read(fields.next()?, &options).ok()?.value;
            let defined = Defined {
                default,
                by_profile: by_profile == "1",
                own: fields.next()? == "1",
                lost: fields.next()? == "1",
            };
            Some((key, defined))
        };
        // the tests hold every line to being read
        DEFINED.lines().filter_map(line).collect()
    })
}

/// Each setting read through its effective value, with its default; one kept by profile has none (`of_profile`)
fn defaults() -> &'static Map {
    static DEFAULTS: OnceLock<Map> = OnceLock::new();
    DEFAULTS.get_or_init(|| {
        let effective = registry().iter().filter(|(_, d)| !d.by_profile);
        effective
            .map(|(&key, d)| (key.to_owned(), d.default.clone()))
            .collect()
    })
}

/// What a settings row holds: the sealed value where there is one
fn held(row: &SettingRow) -> Option<&Value> {
    row.sealed.as_ref().or(row.value.as_ref())
}

/// Where a setting is set
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Scope {
    Install,
    Profile(i64),
    User(i64),
}

/// The effective value of each setting for one person on one profile, by its dotted key
#[derive(Clone, Default)]
pub struct Settings {
    values: Map,
    /// The keys whose stored value a phone passed over, for being of another kind than the setting's
    passed: BTreeSet<Box<str>>,
}

impl Settings {
    /// Each setting's default, then what the rows hold for the server, the profile `profile` and the person `user`
    /// A stored value is taken as it is: where the server checks one again as it reads it (`tabs`, `visitWorkouts`), so
    /// does what reads it here. The server's settings that stand for a variable are the server's to give.
    pub fn resolve(
        rows: &Rows,
        profile: Option<i64>,
        user: Option<i64>,
        edition: Edition,
    ) -> Settings {
        let mut values = defaults().clone();
        let mut passed = BTreeSet::new();
        let scopes = [
            Some(Scope::Install),
            profile.map(Scope::Profile),
            user.map(Scope::User),
        ];
        for scope in scopes.into_iter().flatten() {
            for (key, value) in Settings::set_at(rows, scope, edition, &mut passed) {
                if let Some(slot) = values.get_mut(&key) {
                    *slot = value;
                }
            }
        }
        Settings { values, passed }
    }

    /// What is set at exactly this scope, in the rows' order, as `settings.stored` answers it: keys the registry doesn't
    /// hold, settings kept by profile and rows holding nothing left out, and at the install's scope its own settings
    /// read from their value alone, after the others
    pub fn stored(rows: &Rows, scope: Scope, edition: Edition) -> Vec<(Box<str>, Value)> {
        Settings::set_at(rows, scope, edition, &mut BTreeSet::new())
    }

    /// [`Settings::stored`]; `passed` takes each key a phone passes over, and loses each this scope sets
    fn set_at(
        rows: &Rows,
        scope: Scope,
        edition: Edition,
        passed: &mut BTreeSet<Box<str>>,
    ) -> Vec<(Box<str>, Value)> {
        let at = match scope {
            Scope::Install => (None, None),
            Scope::Profile(profile) => (Some(profile), None),
            Scope::User(user) => (None, Some(user)),
        };
        let (mut out, mut own) = (Vec::new(), Vec::new());
        for row in &rows.settings {
            let Some(defined) = registry().get(&*row.key) else {
                continue;
            };
            if (row.profile_id, row.user_id) != at {
                continue;
            }
            if scope == Scope::Install && defined.own {
                own.extend(row.value.as_ref().map(|v| (row.key.clone(), v.clone())));
                continue;
            }
            let Some(value) = held(row).filter(|_| !defined.by_profile) else {
                continue;
            };
            let kind = std::mem::discriminant(&defined.default);
            if edition == Edition::Phone && defined.lost && std::mem::discriminant(value) != kind {
                passed.insert(row.key.clone());
                continue;
            }
            passed.remove(&row.key);
            out.push((row.key.clone(), value.clone()));
        }
        out.extend(own);
        out
    }

    /// How many settings hold a stored value a phone passed over
    pub fn passed_over(&self) -> usize {
        self.passed.len()
    }

    /// These settings with one value changed; None for a key that isn't a setting with an effective value
    pub fn with(mut self, key: &str, value: Value) -> Option<Settings> {
        *self.values.get_mut(key)? = value;
        Some(self)
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.values.get(key)
    }

    /// The setting's text, "" where it holds none
    pub fn text(&self, key: &str) -> &str {
        match self.get(key) {
            Some(Value::Str(text)) => text,
            _ => "",
        }
    }

    /// The part for the profile with uid `profile_uid` of a setting a person keeps by profile; empty for none
    pub fn of_profile(rows: &Rows, key: &str, user: i64, profile_uid: &str) -> Vec<Value> {
        let row = rows
            .settings
            .iter()
            .find(|r| &*r.key == key && (r.profile_id, r.user_id) == (None, Some(user)));
        match row.and_then(held) {
            Some(Value::Object(whole)) => match whole.get(profile_uid) {
                Some(Value::Array(part)) => part.clone(),
                _ => Vec::new(),
            },
            _ => Vec::new(),
        }
    }
}

/// The type's name only: settings hold what a person typed
impl fmt::Debug for Settings {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Settings")
    }
}

/// A file of the profile's, by what it is and what its row holds. Where it lies on disk is [`Attached`]'s to say.
#[derive(Clone, PartialEq, Eq)]
pub enum FileRef {
    /// documents.path; `part` is a picture or stylesheet an HTML record links to, relative to its folder
    Document {
        path: Box<str>,
        part: Option<Box<str>>,
    },
    /// insurance_plans.front or .back
    InsurancePhoto { file: Box<str> },
    /// journal_photos.file
    JournalPhoto { file: Box<str> },
    /// profiles.watch_file
    WatchFile { path: Box<str> },
    /// The profile's own daily watch summary
    WatchOwn,
    /// The import kept beside the watch file
    WatchSide,
    /// The summary one watch import made; None for the one from before summaries were kept by import
    WatchImport { import: Option<i64> },
    /// One ECG's wave, by its name, kept beside the watch file where there is one
    Ecg {
        name: Box<str>,
        watch_file: Option<Box<str>>,
    },
    /// The cycle records a connected phone or watch sent
    CycleReceived,
    /// The cycle records of one import
    CycleImport { import: i64 },
    /// A file of an upload, by the name its manifest holds
    Upload { upload: i64, file: Box<str> },
}

impl fmt::Debug for FileRef {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("FileRef")
    }
}

/// A folder of the profile's whose files are listed
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Listing {
    WatchImports,
    CycleImports,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FileError {
    Missing,
    Unreadable,
}

/// The profile's files. What a row holds of a name or a path is checked here before it is used.
pub trait Attached {
    /// Plain bytes, in pieces
    fn open(&self, file: &FileRef) -> Result<Box<dyn Read + '_>, FileError>;
    /// Whether there is such a file, whether or not it reads
    fn exists(&self, file: &FileRef) -> bool;
    /// The names of the files in a folder, none where there is no folder
    fn list(&self, folder: Listing) -> Result<Vec<Box<str>>, FileError>;
    /// Whether the two are one file
    fn same(&self, a: &FileRef, b: &FileRef) -> bool;
    /// How many plain bytes a file has, without reading it where that can be told; None where it can't be read
    fn size(&self, file: &FileRef) -> Option<u64> {
        let mut file = self.open(file).ok()?;
        std::io::copy(&mut file, &mut std::io::sink()).ok()
    }
}
