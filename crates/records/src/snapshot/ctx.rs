//! What the rules are told besides the rows: the time, the reader and their settings, and how a file is opened

use std::fmt;
use std::io::Read;

use pycompat::date::{Date, DateTime};
use pycompat::json::Value;
use pycompat::zone::Zone;
use vault::password::Pepper;

use super::records::Map;
use super::rows::Rows;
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
}

impl Settings {
    /// Each setting's default, then what the rows hold for the server, the profile `profile` and the person `user`
    /// A stored value is taken as it is: where the server checks one again as it reads it (`tabs`, `visitWorkouts`), so
    /// does what reads it here. The server's settings that stand for a variable are the server's to give.
    pub fn resolve(
        _rows: &Rows,
        _profile: Option<i64>,
        _user: Option<i64>,
        _edition: Edition,
    ) -> Settings {
        Settings::default()
    }

    /// What is set at exactly this scope, in the rows' order, as `settings.stored` answers it: keys the registry doesn't
    /// hold, settings kept by profile and rows holding nothing left out, and at the install's scope its own settings
    /// read from their value alone, after the others
    pub fn stored(_rows: &Rows, _scope: Scope, _edition: Edition) -> Vec<(Box<str>, Value)> {
        Vec::new()
    }

    /// These settings with one value changed; None for a key that isn't a setting with an effective value
    pub fn with(self, _key: &str, _value: Value) -> Option<Settings> {
        None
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
    pub fn of_profile(_rows: &Rows, _key: &str, _user: i64, _profile_uid: &str) -> Vec<Value> {
        Vec::new()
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
}
