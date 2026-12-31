//! Whether a phone's database is one that Sanguity made there and can open: asked of what came out of a backup, which
//! anyone can have written, before it takes the place of what is there

use std::fmt;
use std::io::Read as _;

use pycompat::json::{self, Int, Options, Value};
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension};
use vault::base;
use zeroize::Zeroizing;

use crate::backup::names::is_slot;
use crate::error::{Refusal, StoreError};
use crate::files::Name;
use crate::gate;
use crate::phone::mend::{LOST, faults};
use crate::phone::{FOLDER, PATH, PERSON, is_own, is_short, noted, parsed, placed};
use crate::profiles::given;
use crate::schema::{self, Strictness, VERSION};
use crate::sealed::{Place, Sealed, open_text};
use crate::tx::Read;

/// The most a number is: far past any that a phone could have reached, and far enough from SQLite's last, which it
/// gives no number after
const MOST: i64 = 1 << 53;

/// The longest list of an upload's files that is read. A phone's 0.4.2 takes 5,000 files in one, and with paths of 150
/// characters, each once more where it came in a zip, their list is about 1.7 MB. This is ten times that
const MOST_LIST: usize = 16 << 20;

/// Why a database is not a phone's own, or not one that would open. It names tables and columns of the schema's alone
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Unsound {
    /// It couldn't be read, or not in the time it is given
    Store(StoreError),
    /// Its folder would not be opened
    Refused(Refusal),
    /// It has something Sanguity never makes, or lacks something it always does
    Foreign,
    /// Only indexes don't match their tables: [`mend_indexes`](crate::phone::mend_indexes) makes them again
    Indexes,
    /// It is damaged
    Damaged,
    /// A column holds what isn't of its kind, or a number no phone could have reached
    Kind {
        table: &'static str,
        column: &'static str,
    },
    /// A row names a file outside the folder it belongs in, or in a way that can't be read
    File {
        table: &'static str,
        column: &'static str,
    },
    /// Its one account isn't the person whose phone it is
    Person,
    /// The pepper is missing, or can't be read
    Pepper,
    /// A setting or a mark, by the name it is kept under, would stop the person at a step a phone has no screen for, or
    /// can't be read
    Stops(&'static str),
}

impl Unsound {
    /// Whether it failed for want of room
    pub fn is_full(&self) -> bool {
        matches!(self, Self::Store(error) if error.is_full())
    }
}

impl fmt::Display for Unsound {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Store(error) => error.fmt(f),
            Self::Kind { table, column } | Self::File { table, column } => {
                write!(f, "a value isn't one a phone keeps ({table}.{column})")
            }
            _ => f.write_str("the data isn't a phone's own that would open"),
        }
    }
}

impl std::error::Error for Unsound {}

impl From<StoreError> for Unsound {
    fn from(error: StoreError) -> Self {
        match error {
            StoreError::Damaged => Self::Damaged,
            error => Self::Store(error),
        }
    }
}

impl From<rusqlite::Error> for Unsound {
    fn from(error: rusqlite::Error) -> Self {
        StoreError::from(error).into()
    }
}

/// Whether a database is a phone's own and nothing more, sound, with a value of its kind in each column, no number past
/// 2^53, no file named that is outside the folder it belongs in, and nothing that would keep its person from the first
/// screen (`phone_backup._check`). Where 0.4.2 passes over a mark or a list that no phone writes and it can't read, this
/// refuses it
pub fn sound(read: &Read<'_>) -> Result<(), Unsound> {
    known(read.db)?;
    holds(read)
}

/// Its schema is this one, and all that is in it is Sanguity's. First: nothing that was put into it is run by what
/// follows
pub(super) fn known(db: &Connection) -> Result<(), Unsound> {
    let version: i64 = db.pragma_query_value(None, "user_version", |row| row.get(0))?;
    if version > VERSION {
        return Err(Unsound::Refused(Refusal::Newer(version)));
    }
    if version < VERSION {
        return Err(Unsound::Refused(Refusal::Older(version)));
    }
    match schema::foreign(db, Strictness::Phone)? {
        Some(_) => Err(Unsound::Foreign),
        None => Ok(()),
    }
}

/// What the rows of a database that is [`known`] hold
pub(super) fn holds(read: &Read<'_>) -> Result<(), Unsound> {
    let faults = faults(read.db, None)?;
    if faults.damage() {
        return Err(Unsound::Damaged);
    }
    if !faults.none() {
        return Err(Unsound::Indexes);
    }
    kinds(read.db)?;
    marks(read.db)?;
    numbers(read)?;
    if let Some(table) = beyond_given(read.db)? {
        let column = "profile_id";
        return Err(Unsound::Kind { table, column });
    }
    files(read)?;
    person(read)?;
    opens(read)
}

/// Every value of every table, read once: SQLite keeps bytes or a word where a number goes, a fraction in a whole
/// number's place, and text that is none
fn kinds(db: &Connection) -> Result<(), Unsound> {
    let mut kinds =
        db.prepare("SELECT type FROM pragma_table_xinfo(?1) WHERE name = ?2 COLLATE NOCASE")?;
    for (table, columns) in schema::tables()? {
        let mut each = Vec::with_capacity(columns.len());
        for column in columns {
            let kind: String = kinds.query_row([table, column], |row| row.get(0))?;
            each.push((column.as_str(), kind));
        }
        let names: Vec<String> = columns.iter().map(|one| format!("\"{one}\"")).collect();
        let mut rows = db.prepare(&format!(
            "SELECT {} FROM \"{table}\" NOT INDEXED",
            names.join(", ")
        ))?;
        let mut rows = rows.query([])?;
        while let Some(row) = rows.next()? {
            for (at, (column, kind)) in each.iter().enumerate() {
                let fits = match (row.get_ref(at)?, kind.as_str()) {
                    // where there has to be a value, the check of the whole database has asked
                    (ValueRef::Null, _) => true,
                    // a column of no kind has a value of any
                    (ValueRef::Integer(number), kind) => {
                        !matches!(kind, "TEXT" | "BLOB") && (-MOST..=MOST).contains(&number)
                    }
                    (value @ ValueRef::Text(_), kind) => {
                        !matches!(kind, "INTEGER" | "BLOB") && value.as_str().is_ok()
                    }
                    (ValueRef::Blob(_), kind) => !matches!(kind, "INTEGER" | "TEXT"),
                    (ValueRef::Real(_), kind) => !matches!(kind, "INTEGER" | "TEXT" | "BLOB"),
                };
                if !fits {
                    return Err(Unsound::Kind { table, column });
                }
            }
        }
    }
    Ok(())
}

/// Whether SQLite would write to a database, by the first bytes of its file: it reads one that says a later version wrote
/// it (bytes 18 and 19 of the header), and never changes it
pub(super) fn can_be_written(database: impl std::io::Read) -> Result<bool, StoreError> {
    let mut header = Vec::with_capacity(20);
    database.take(20).read_to_end(&mut header)?;
    let versions = header.get(18..20);
    Ok(versions.is_some_and(|both| both.iter().all(|version| matches!(version, 1 | 2))))
}

/// The first table with a row of a profile whose number was never given out: the next one made would find it as its own.
/// The rows of one that is gone may stay, as its number is given to no other. Asked once the counts are known to be
/// numbers
pub(super) fn beyond_given(db: &Connection) -> Result<Option<&'static str>, StoreError> {
    let given = given(db)?;
    for (table, columns) in schema::tables()? {
        if !columns.iter().any(|column| column == "profile_id") {
            continue;
        }
        let sql = format!("SELECT 1 FROM \"{table}\" NOT INDEXED WHERE profile_id > ?1 LIMIT 1");
        if db
            .query_row(&sql, [given], |_| Ok(()))
            .optional()?
            .is_some()
        {
            return Ok(Some(table));
        }
    }
    Ok(None)
}

/// The marks that are read here or by a start on a phone
const MARKS: &[&str] = &[
    FOLDER,
    PERSON,
    LOST,
    "watch_deleted",
    "pepper",
    "demo_profile",
    "oidc",
    "require_2fa",
];

/// None of the marks is longer than one is read at
fn marks(db: &Connection) -> Result<(), Unsound> {
    let mut long =
        db.prepare("SELECT 1 FROM meta NOT INDEXED WHERE k = ?1 AND octet_length(v) > ?2")?;
    for mark in MARKS {
        if long.exists((mark, gate::MOST))? {
            return Err(Unsound::Stops(mark));
        }
    }
    Ok(())
}

/// The numbers that new rows are counted on from
fn numbers(read: &Read<'_>) -> Result<(), Unsound> {
    let refused = Unsound::Kind {
        table: "sqlite_sequence",
        column: "seq",
    };
    let mut rows = read.db.prepare("SELECT seq FROM sqlite_sequence")?;
    let mut rows = rows.query([])?;
    while let Some(row) = rows.next()? {
        if !matches!(row.get_ref(0)?, ValueRef::Integer(0..=MOST)) {
            return Err(refused);
        }
    }
    // the slots of deleted profiles, which a new one's number is past too
    if let Some(Value::Object(slots)) = read.meta("watch_deleted")?.as_deref().and_then(parsed) {
        for slot in slots.keys().map(|slot| slot.as_str()) {
            let number = !slot.is_empty() && slot.bytes().all(|byte| byte.is_ascii_digit());
            if number && !slot.parse().is_ok_and(|slot: i64| slot <= MOST) {
                return Err(Unsound::Stops("watch_deleted"));
            }
        }
    }
    Ok(())
}

/// The text of a column in a row: none for NULL, and an error for anything that isn't text
fn text<'r>(row: &'r rusqlite::Row<'_>, at: usize) -> Result<Option<&'r str>, StoreError> {
    let found = row.get_ref(at)?.as_str_or_null();
    Ok(found.map_err(rusqlite::Error::from)?)
}

/// Every file that a row names, as a file's own name or a path: whoever wrote the row could have any other file read or
/// deleted by it
fn files(read: &Read<'_>) -> Result<(), Unsound> {
    let db = read.db;
    for (table, column, sql) in [
        (
            "journal_photos",
            "file",
            "SELECT file FROM journal_photos NOT INDEXED",
        ),
        (
            "upload_files",
            "file",
            "SELECT file FROM upload_files NOT INDEXED",
        ),
        (
            "insurance_plans",
            "front",
            "SELECT front FROM insurance_plans NOT INDEXED",
        ),
        (
            "insurance_plans",
            "back",
            "SELECT back FROM insurance_plans NOT INDEXED",
        ),
    ] {
        let mut rows = db.prepare(sql)?;
        let mut rows = rows.query([])?;
        while let Some(row) = rows.next()? {
            if text(row, 0)?.is_some_and(|name| Name::parse(name).is_none()) {
                return Err(Unsound::File { table, column });
            }
        }
    }
    let opened = |place: Place, sealed: &str| -> Option<Zeroizing<String>> {
        // sealed, a text is a third longer: what is far longer isn't opened at all
        if sealed.len() / 2 > MOST_LIST {
            return None;
        }
        match open_text(place, read.keys, sealed) {
            Ok(text) => Some(Zeroizing::new(text)),
            Err(_) => None,
        }
    };
    let place = Place {
        table: "uploads",
        column: "manifest",
    };
    let mut rows = db.prepare("SELECT manifest FROM uploads NOT INDEXED")?;
    let mut rows = rows.query([])?;
    while let Some(row) = rows.next()? {
        let Some(sealed) = text(row, 0)?.filter(|sealed| !sealed.is_empty()) else {
            continue;
        };
        let good = matches!(opened(place, sealed).and_then(|text| listed(&text)), Some(Value::Array(all)) if all.iter().all(is_file));
        if !good {
            return Err(Unsound::File {
                table: "uploads",
                column: "manifest",
            });
        }
    }
    let place = Place {
        table: "settings",
        column: "sealed",
    };
    let mut rows = db.prepare(
        "SELECT sealed FROM settings NOT INDEXED WHERE key = '_watch.receiver' AND sealed IS NOT NULL",
    )?;
    let mut rows = rows.query([])?;
    while let Some(row) = rows.next()? {
        let held = text(row, 0)?.and_then(|sealed| opened(place, sealed));
        let held = held
            .filter(|text| is_short(text))
            .and_then(|text| listed(&text));
        let slot = match &held {
            Some(Value::Object(held)) => held.get("slot"),
            _ => None,
        };
        if !matches!(slot, Some(Value::Str(slot)) if is_slot(slot)) {
            return Err(Unsound::File {
                table: "settings",
                column: "sealed",
            });
        }
    }
    paths(read)
}

/// JSON that may be long, nested no deeper than a list of files is
fn listed(text: &str) -> Option<Value> {
    if text.len() > MOST_LIST {
        return None;
    }
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    match json::read(text, &options) {
        Ok(read) => Some(read.value),
        Err(_) => None,
    }
}

/// A file as an upload's list has it: its own name, its path in the upload, its size
fn is_file(value: &Value) -> bool {
    let Value::Object(file) = value else {
        return false;
    };
    matches!(file.get("f"), Some(Value::Str(name)) if Name::parse(name).is_some())
        && matches!(file.get("p"), Some(Value::Str(_)))
        && matches!(file.get("n"), Some(Value::Int(Int::Small(_))))
}

/// The full paths, each of which has to be in its own profile's folder, wherever the data folder was: a start moves it
/// from there ([`moved`](crate::phone::moved)). A document's that no key opens leads nowhere, and may stay
fn paths(read: &Read<'_>) -> Result<(), Unsound> {
    let folders = noted(read)?;
    let own = |path: &str, profile: i64| {
        placed(path, &folders).is_some_and(|place| is_own(place, profile))
    };
    let mut rows = read
        .db
        .prepare("SELECT profile_id, path FROM documents NOT INDEXED")?;
    let mut rows = rows.query([])?;
    while let Some(row) = rows.next()? {
        let stored = text(row, 1)?.map(str::to_owned);
        let sealed = Sealed::<String>::stored_at(PATH, stored);
        let inside = match read.open(&sealed) {
            Ok(path) => own(&path, row.get(0)?),
            Err(_) => !sealed.is_plain(),
        };
        if !inside {
            return Err(Unsound::File {
                table: "documents",
                column: "path",
            });
        }
    }
    let mut rows = read
        .db
        .prepare("SELECT id, watch_file FROM profiles NOT INDEXED WHERE watch_file IS NOT NULL")?;
    let mut rows = rows.query([])?;
    while let Some(row) = rows.next()? {
        let profile = row.get(0)?;
        if !text(row, 1)?.is_some_and(|path| own(path, profile)) {
            return Err(Unsound::File {
                table: "profiles",
                column: "watch_file",
            });
        }
    }
    Ok(())
}

/// One account, the person's, which can be used and has no rights over others
fn person(read: &Read<'_>) -> Result<(), Unsound> {
    let digits = |text: &String| text.bytes().all(|byte| byte.is_ascii_digit());
    let id = read.meta(PERSON)?.filter(digits);
    let id: i64 = id
        .ok_or(Unsound::Person)?
        .parse()
        .map_err(|_| Unsound::Person)?;
    let mut rows = read
        .db
        .prepare("SELECT id, disabled OR is_admin, must_change_pw FROM users NOT INDEXED")?;
    let mut rows = rows.query([])?;
    let mut there = false;
    while let Some(row) = rows.next()? {
        if row.get::<_, i64>(0)? != id || row.get::<_, bool>(1)? {
            return Err(Unsound::Person);
        }
        if row.get::<_, bool>(2)? {
            return Err(Unsound::Stops("must_change_pw"));
        }
        there = true;
    }
    if !there {
        return Err(Unsound::Person);
    }
    let pepper = read.meta("pepper")?.ok_or(Unsound::Pepper)?;
    let place = Place {
        table: "meta",
        column: "v",
    };
    let pepper = open_text(place, read.keys, &pepper).map_err(|_| Unsound::Pepper)?;
    let pepper = base::decode_lenient(Zeroizing::new(pepper).as_bytes()).map(Zeroizing::new);
    if pepper.is_none_or(|pepper| pepper.len() != 32) {
        return Err(Unsound::Pepper);
    }
    Ok(())
}

/// Nothing in the way of the first screen: the demo's mark can be read, no sign-in provider, no second step asked of
/// everyone, no copies sent off-site
fn opens(read: &Read<'_>) -> Result<(), Unsound> {
    let digits = |text: &String| {
        (1..=16).contains(&text.len()) && text.bytes().all(|byte| byte.is_ascii_digit())
    };
    if read.meta("demo_profile")?.is_some_and(|id| !digits(&id)) {
        return Err(Unsound::Stops("demo_profile"));
    }
    if let Some(provider) = read.meta("oidc")? {
        let Some(Value::Object(provider)) = parsed(&provider) else {
            return Err(Unsound::Stops("oidc"));
        };
        let unset = ["issuer", "client_id"].map(|name| match provider.get(name) {
            None => Some(true),
            Some(Value::Str(text)) => Some(text.is_empty()),
            Some(_) => None,
        });
        if unset.contains(&None) || !unset.contains(&Some(true)) {
            return Err(Unsound::Stops("oidc"));
        }
    }
    if read.meta("require_2fa")?.as_deref() == Some("1") {
        return Err(Unsound::Stops("require_2fa"));
    }
    let kind = read
        .db
        .query_row(
            "SELECT 1 FROM settings NOT INDEXED WHERE key = 'offsite.kind' AND value IS NOT '\"off\"' LIMIT 1",
            [],
            |_| Ok(()),
        )
        .optional()?;
    match kind {
        Some(()) => Err(Unsound::Stops("offsite.kind")),
        None => Ok(()),
    }
}
