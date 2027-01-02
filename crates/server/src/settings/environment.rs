//! The environment, read here alone. It is given, as it was when the program started, and never asked for again

use std::collections::BTreeMap;
use std::ffi::OsString;
use std::fmt;
use std::fs::{File, OpenOptions};
use std::io::{self, ErrorKind, Read as _};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, PoisonError};

use jiff::tz::TimeZone;
use pycompat::json::{Object, Value, py_str};
use pycompat::number::{parse_float, round_to};
use pycompat::repr::repr;
use pycompat::text::{first, strip};
use pycompat::zone::Zone;
use rustix::fs::OFlags;
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

use crate::settings::checks::{self, Check, Plain, Values, with_commas};
use crate::settings::defs::{DEFS, Def, Kind, Name, proxy_default, whole_number};
use crate::settings::file::{clean, int, text};

/// What starts a line about the settings
pub(crate) const TAG: &str = "[settings] ";
/// The command line's own word for itself, in what is said to an admin
pub(crate) const MANAGE: &str = "python -m server.manage";
/// The most a file that holds one managed value may be
pub const MOST_MANAGED: u64 = 64 << 10;
/// The most a file of a time zone's rules may be
pub const MOST_ZONE: u64 = 128 << 10;
/// Where the app listens when `PORT` doesn't say
pub(crate) const APP_PORT: i64 = 8000;
/// How many days of activity are kept unless the environment says, and the fewest and the most
const ACTIVITY: (i64, i64, i64) = (365, 30, 3650);

/// The variables that named a data file which is part of the program now, each with the file
pub const BUILT_IN: [(&str, &str); 4] = [
    ("SANGUITY_EXPLANATIONS", "explanations.json"),
    ("SANGUITY_LAB_TEST_PAGES", "lab-test-pages.json"),
    ("SANGUITY_CONDITION_PRESETS", "condition-presets.json"),
    ("SANGUITY_LAB_ALIASES", "lab-aliases.json"),
];

/// Text nobody is shown: its `Debug` is the type's name, and it is wiped when it is let go of
#[derive(Clone, PartialEq, Eq)]
pub struct Secret(Zeroizing<String>);

impl Secret {
    pub fn new(text: String) -> Secret {
        Secret(Zeroizing::new(text))
    }

    /// The text itself, for what it is sent to
    pub fn reveal(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret")
    }
}

/// A setting that an install may keep in its environment, by `NAME` or by a file that `NAME_FILE` names. While one is
/// set it wins, and it is never taken into the settings file
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Managed {
    OidcIssuer,
    OidcClientId,
    OidcClientSecret,
    OidcScopes,
    OidcButton,
    OidcAcr,
    OidcOnly,
    NotifyToken,
    OutboundProxyPassword,
}

impl Managed {
    pub const ALL: [Managed; 9] = [
        Managed::OidcIssuer,
        Managed::OidcClientId,
        Managed::OidcClientSecret,
        Managed::OidcScopes,
        Managed::OidcButton,
        Managed::OidcAcr,
        Managed::OidcOnly,
        Managed::NotifyToken,
        Managed::OutboundProxyPassword,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            Managed::OidcIssuer => "OIDC_ISSUER",
            Managed::OidcClientId => "OIDC_CLIENT_ID",
            Managed::OidcClientSecret => "OIDC_CLIENT_SECRET",
            Managed::OidcScopes => "OIDC_SCOPES",
            Managed::OidcButton => "OIDC_BUTTON",
            Managed::OidcAcr => "OIDC_ACR",
            Managed::OidcOnly => "OIDC_ONLY",
            Managed::NotifyToken => "NOTIFY_TOKEN",
            Managed::OutboundProxyPassword => "OUTBOUND_PROXY_PASSWORD",
        }
    }

    pub fn is_secret(self) -> bool {
        matches!(
            self,
            Managed::OidcClientSecret | Managed::NotifyToken | Managed::OutboundProxyPassword
        )
    }

    /// Whether a file that can't be read or is empty must never count as unset: passwords alone would sign in again
    fn closes(self) -> bool {
        matches!(
            self,
            Managed::OidcOnly | Managed::OidcIssuer | Managed::OidcClientId
        )
    }
}

/// A managed value that can't be read now
#[derive(Clone, PartialEq, Eq)]
pub struct Unread {
    /// What holds meanwhile: `1` for [`Managed::OidcOnly`], the last text read for the provider's issuer and client ID
    pub meanwhile: Option<Secret>,
    /// "can't be read" or "is empty"
    pub why: &'static str,
    /// The whole of it, in words
    pub words: String,
}

impl fmt::Display for Unread {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.words)
    }
}

impl std::error::Error for Unread {}

impl fmt::Debug for Unread {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Unread")
    }
}

/// What is remembered of the managed values' files
#[derive(Default)]
struct Seen {
    /// Those whose failure has been said, each with which it was: "can't be read" or "is empty"
    warned: BTreeMap<Managed, &'static str>,
    /// The text last read of those that must never count as unset
    last: BTreeMap<Managed, Secret>,
    /// Lines for the log
    said: Vec<String>,
}

/// The environment the program was started with
#[derive(Default)]
pub struct Environment {
    held: BTreeMap<String, OsString>,
    seen: Mutex<Seen>,
}

/// The type's name only: it holds secrets
impl fmt::Debug for Environment {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Environment")
    }
}

impl Environment {
    /// Of `std::env::vars_os()`, or of what a test gives
    pub fn of<N: Into<OsString>, T: Into<OsString>>(
        variables: impl IntoIterator<Item = (N, T)>,
    ) -> Environment {
        let held = variables
            .into_iter()
            .filter_map(|(name, text)| Some((name.into().into_string().ok()?, text.into())))
            .collect();
        Environment {
            held,
            seen: Mutex::default(),
        }
    }

    /// A variable's text without the spaces around it; None where it isn't set or is blank
    pub fn text(&self, name: &str) -> Option<String> {
        let text = self.held.get(name)?.to_string_lossy();
        let text = strip(&text);
        (!text.is_empty()).then(|| text.to_owned())
    }

    /// The folder of the receiver's secrets, which its settings stand beside
    pub fn receiver(&self) -> PathBuf {
        let secrets = self.held.get("SANGUITY_WATCH_KEYS").map(Path::new);
        let secrets = secrets.unwrap_or(Path::new("/srv/watch-keys/receiver-secrets.json"));
        secrets.parent().unwrap_or(Path::new("")).to_owned()
    }

    /// The port the app itself listens on
    pub fn port(&self) -> i64 {
        self.text("PORT")
            .and_then(|text| whole_number(&text))
            .map_or(APP_PORT, |port| port as i64)
    }

    /// A setting's default here
    pub fn default_of(&self, name: Name) -> Plain {
        match name {
            Name::ForwardedAllowIps => {
                proxy_default(&self.text("SANGUITY_DEPLOYMENT").unwrap_or_default())
            }
            name => name.def().default.clone(),
        }
    }

    /// How many days the activity log keeps its entries, and what is said where that isn't what the text says. This
    /// is what the environment says: a saved `activity.days` setting wins over it
    pub fn activity_days(&self) -> (i64, Option<String>) {
        let (default, lo, hi) = ACTIVITY;
        let Some(text) = self.text("ACTIVITY_DAYS") else {
            return (default, None);
        };
        let given = whole_number(&text).map(|n| n as i64);
        if let Some(days) = given.filter(|days| (lo..=hi).contains(days)) {
            return (days, None);
        }
        let shown = first(&text, 40);
        let (days, note) = match parse_float(&text).filter(|n| !n.is_nan()) {
            Some(n) => {
                let days = nearest(n, lo, hi);
                let note = format!(
                    "{days} is used: {shown} is past what it takes ({lo} to {hi}), and {days} is the nearest it does"
                );
                (days, note)
            }
            None => {
                let shown = repr(shown);
                let note = format!("not taken: {shown} isn't a value it takes, so it's {default}");
                (default, note)
            }
        };
        let line = format!(
            "{TAG}ACTIVITY_DAYS in the environment couldn't be taken in as it's set: {note}."
        );
        (days, Some(line))
    }

    /// A line for each variable that names a data file and is no longer read
    pub(crate) fn built_in(&self) -> Vec<String> {
        BUILT_IN
            .iter()
            .filter(|(name, _)| self.text(name).is_some())
            .map(|(name, file)| {
                format!(
                    "{TAG}{name} is set in the environment, but {file} is part of the program now: this is ignored. \
                     Take {name} out of the environment."
                )
            })
            .collect()
    }

    fn seen(&self) -> MutexGuard<'_, Seen> {
        // nothing is left half done where a holder panicked
        self.seen.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// What the log is to say of managed values since this was last asked
    pub fn said(&self) -> Vec<String> {
        std::mem::take(&mut self.seen().said)
    }

    /// The variable that manages it now: `NAME`, else `NAME_FILE`
    pub fn managed_by(&self, name: Managed) -> Option<String> {
        if self.text(name.as_str()).is_some() {
            return Some(name.as_str().to_owned());
        }
        let found = self.managed(name);
        (!matches!(found, Ok(None))).then(|| format!("{}_FILE", name.as_str()))
    }

    /// The value the environment manages, read anew each time, so that one that is changed in its file applies; None
    /// where it manages none
    pub fn managed(&self, name: Managed) -> Result<Option<Secret>, Unread> {
        let word = name.as_str();
        if let Some(text) = self.text(word) {
            if name.is_secret()
                && self
                    .held
                    .get(word)
                    .is_some_and(|held| held.to_str().is_none())
            {
                let words = format!(
                    "{word} in the environment holds what isn't UTF-8 text: what needs it doesn't work until it does."
                );
                let mut seen = self.seen();
                if seen.warned.insert(name, "can't be read").is_none() {
                    seen.said.push(words.clone());
                }
                return Err(Unread {
                    meanwhile: None,
                    why: "can't be read",
                    words,
                });
            }
            return Ok(Some(Secret::new(text)));
        }
        let variable = format!("{word}_FILE");
        let Some(path) = self.text(&variable) else {
            return Ok(None);
        };
        // what was typed for a file's name may be the secret itself: only a whole path is repeated
        let whole = path.starts_with('/');
        let (why, kind) = match read_text(Path::new(&path), MOST_MANAGED) {
            Ok(text) => {
                // Python reads a line's end, however it is written, as one character
                let text = Zeroizing::new(text.replace("\r\n", "\n").replace('\r', "\n"));
                let text = strip(&text);
                if !text.is_empty() || !name.closes() {
                    let text = (!text.is_empty()).then(|| Secret::new(text.to_owned()));
                    let mut seen = self.seen();
                    if text.is_none() && name.is_secret() {
                        if seen.warned.insert(name, "is empty") != Some("is empty") {
                            let file = if whole {
                                format!("{path}, which")
                            } else {
                                "a file which".to_owned()
                            };
                            let line =
                                format!("{variable} names {file} is empty: it's as if unset.");
                            seen.said.push(line);
                        }
                        return Ok(None);
                    }
                    seen.warned.remove(&name);
                    if let Some(text) = text.as_ref().filter(|_| name.closes()) {
                        seen.last.insert(name, text.clone());
                    }
                    return Ok(text);
                }
                ("is empty", String::new())
            }
            Err(kind) => ("can't be read", format!(" ({kind})")),
        };
        let mut seen = self.seen();
        let meanwhile = match name {
            Managed::OidcOnly => Some(Secret::new("1".to_owned())),
            name => seen.last.get(&name).cloned(),
        };
        let found = match (whole, why) {
            (true, _) => format!("{variable} names {path}, which {why}{kind}"),
            (false, "is empty") => format!("{variable} names a file which is empty"),
            (false, _) => {
                format!("{variable} doesn't name a file by its whole path that can be read")
            }
        };
        let words = format!(
            "{found}: {}.",
            meanwhile_says(name, meanwhile.is_some(), why)
        );
        // a secret's two failures are each said; of the others, the first since the file was last read
        let before = seen.warned.insert(name, why);
        if before.is_none_or(|before| name.is_secret() && before != why) {
            seen.said.push(words.clone());
        }
        if name.closes() || name.is_secret() {
            return Err(Unread {
                meanwhile,
                why,
                words,
            });
        }
        Ok(None)
    }

    /// The server's own zone, which its clock is in: what `TZ` says, else the machine's, whose rules are at
    /// `localtime`
    pub fn here(&self, localtime: &Path) -> Here {
        let set = self.held.get("TZ").map(|text| text.to_string_lossy());
        let Some(typed) = set else {
            // nothing was asked for: a machine with no zone of its own is in UTC
            return of_file(localtime).unwrap_or_else(Here::utc);
        };
        let name = typed.strip_prefix(':').unwrap_or(&typed);
        if name.is_empty() {
            return Here::utc();
        }
        let found = if name.starts_with('/') {
            of_file(Path::new(name))
        } else {
            Zone::named(name).map(Here::named).or_else(|| {
                let rule = (!typed.starts_with(':')).then(|| TimeZone::posix(name));
                let rules = rule?.ok()?;
                Some(Here {
                    rules,
                    zone: None,
                    said: None,
                })
            })
        };
        found.unwrap_or_else(|| Here {
            said: Some(format!(
                "TZ is set to {} in the environment, which is no time zone this server knows: its clock is in UTC.",
                repr(first(&typed, 64))
            )),
            ..Here::utc()
        })
    }
}

/// The zone the server's clock is in
pub struct Here {
    pub rules: TimeZone,
    /// It by its name; None for a rule written out, or a file that is no named zone's
    pub zone: Option<Zone>,
    /// What the log is to say, where what was set is no zone
    pub said: Option<String>,
}

impl Here {
    fn utc() -> Here {
        Here::named(Zone::utc())
    }

    fn named(zone: Zone) -> Here {
        // `Zone` keeps its rules to itself; the database gives the same ones by the name
        let rules = match zone.name() {
            "UTC" => TimeZone::UTC,
            name => jiff::tz::db().get(name).unwrap_or(TimeZone::UTC),
        };
        Here {
            rules,
            zone: Some(zone),
            said: None,
        }
    }
}

/// The zone whose rules are in a file, by its name where the file is one of the time zone database's
fn of_file(path: &Path) -> Option<Here> {
    let real = path.canonicalize().ok()?;
    let named = real
        .to_str()
        .and_then(|path| path.rsplit_once("/zoneinfo/"))
        .and_then(|(_, name)| Zone::named(name));
    if let Some(zone) = named {
        return Some(Here::named(zone));
    }
    let bytes = read_whole(&real, MOST_ZONE).ok()?;
    Some(Here {
        rules: TimeZone::tzif("", &bytes).ok()?,
        zone: None,
        said: None,
    })
}

fn meanwhile_says(name: Managed, kept: bool, why: &str) -> &'static str {
    let empty = why == "is empty";
    match (name, kept) {
        (Managed::OidcOnly, _) if empty => {
            "Sign in with OIDC only stays on (passwords and passkeys on their own don't sign in) until it holds on or off"
        }
        (Managed::OidcOnly, _) => {
            "Sign in with OIDC only stays on (passwords and passkeys on their own don't sign in) until it can be read"
        }
        (name, _) if name.is_secret() => "what needs it doesn't work until it can be read",
        (name, _) if !name.closes() => "it's as if unset",
        (_, true) if empty => "the value last read from it is kept until it holds a value",
        (_, true) => "the value last read from it is kept until it can be read",
        (_, false) if empty => {
            "signing in with the provider is off until it holds a value, and with Sign in with OIDC only on, passwords \
             and passkeys on their own still don't sign in"
        }
        (_, false) => {
            "signing in with the provider is off until it can be read, and with Sign in with OIDC only on, passwords \
             and passkeys on their own still don't sign in"
        }
    }
}

// ---- files

/// What Python calls an error of a file
pub(crate) fn python_name(kind: ErrorKind) -> &'static str {
    match kind {
        ErrorKind::NotFound => "FileNotFoundError",
        ErrorKind::PermissionDenied => "PermissionError",
        ErrorKind::AlreadyExists => "FileExistsError",
        ErrorKind::NotADirectory => "NotADirectoryError",
        ErrorKind::IsADirectory => "IsADirectoryError",
        ErrorKind::InvalidData => "UnicodeDecodeError",
        _ => "OSError",
    }
}

/// The bytes of an ordinary file of at most `most` bytes. It is opened without waiting: a pipe is no such file
pub(crate) fn read_whole(path: &Path, most: u64) -> Result<Vec<u8>, ReadError> {
    let flags = (OFlags::NONBLOCK | OFlags::NOCTTY).bits();
    let file: File = OpenOptions::new()
        .read(true)
        .custom_flags(flags.cast_signed())
        .open(path)?;
    let about = file.metadata()?;
    if about.is_dir() {
        return Err(io::Error::from(ErrorKind::IsADirectory).into());
    }
    if !about.is_file() {
        return Err(ReadError::NoFile);
    }
    let mut bytes = Vec::new();
    file.take(most + 1).read_to_end(&mut bytes)?;
    if u64::try_from(bytes.len()).is_ok_and(|length| length > most) {
        return Err(ReadError::TooLarge);
    }
    Ok(bytes)
}

/// Why a file was not read
pub(crate) enum ReadError {
    Io(ErrorKind),
    TooLarge,
    NoFile,
}

impl From<io::Error> for ReadError {
    fn from(error: io::Error) -> ReadError {
        ReadError::Io(error.kind())
    }
}

impl fmt::Display for ReadError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            ReadError::Io(kind) => python_name(*kind),
            ReadError::TooLarge => "it's too large",
            ReadError::NoFile => "it isn't a file",
        })
    }
}

fn read_text(path: &Path, most: u64) -> Result<String, ReadError> {
    let bytes = Zeroizing::new(read_whole(path, most)?);
    let text = std::str::from_utf8(&bytes).map_err(|_| ReadError::Io(ErrorKind::InvalidData))?;
    Ok(text.to_owned())
}

// ---- what the environment sets, taken into the settings file once

/// What is kept of a variable's text once it has been taken in: enough to tell that it changed, never the text
pub(crate) fn fingerprint(text: &str) -> String {
    let digest = Sha256::digest(strip(text).as_bytes());
    let digits: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
    first(&digits, 24).to_owned()
}

/// Half to even, within the bounds
fn nearest(n: f64, lo: i64, hi: i64) -> i64 {
    (round_to(n, 0) as i64).clamp(lo, hi)
}

/// What a setting takes of a variable's text, never weaker than the text: the value, and what is said where it isn't
/// as it was given. A number past its bounds is the nearest bound, but for a port; the trusted proxies keep the entries
/// that pass
pub fn salvage(
    def: &Def,
    typed: &str,
    default: &Plain,
    data: &Path,
) -> (Option<Plain>, Option<String>) {
    let typed = strip(typed);
    if let Some(value) = def.taken_from(typed, data) {
        return (Some(value), None);
    }
    if let (Kind::Number, Check::Whole { lo, hi, .. }) = (def.kind, &def.check)
        && let Some(n) = parse_float(typed).filter(|n| !n.is_nan())
    {
        let value = nearest(n, *lo, *hi);
        let bounds = format!("{} to {}", with_commas(*lo), with_commas(*hi));
        let note = format!(
            "{value} is used: {} is past what it takes ({bounds}), and {value} is the nearest it does",
            first(typed, 40)
        );
        return (Some(Plain::Number(value)), Some(note));
    }
    if def.name == Name::ForwardedAllowIps {
        let value = checks::proxies_kept(typed);
        let note = proxies_note(&value, def.kind, typed);
        return (Some(value), Some(note));
    }
    let what = match def.kind {
        Kind::Text => UNSHOWN.to_owned(),
        _ => repr(first(typed, 40)),
    };
    (None, Some(not_taken(&what, default)))
}

/// What a note has in place of a text setting's text, which is never repeated: it may hold a password
const UNSHOWN: &str = "what's given";
const PARTLY: &str = " is used: what it didn't take of ";

fn not_taken(what: &str, default: &Plain) -> String {
    format!(
        "not taken: {what} isn't a value it takes, so it's {}",
        or_empty(default)
    )
}

fn proxies_note(used: &Plain, kind: Kind, typed: &str) -> String {
    let of = match kind {
        Kind::Text => "it".to_owned(),
        _ => repr(first(typed, 60)),
    };
    format!("{used}{PARTLY}{of} is left out, never widened")
}

/// Writes anew each note of a text setting in what was taken from the environment, so that none repeats what was
/// typed. True where one changed
pub(crate) fn reword(env: &Environment, taken: &mut Object, data: &Path) -> bool {
    let Some(Value::Object(adjusted)) = taken.get("adjusted") else {
        return false;
    };
    let mut adjusted = adjusted.clone();
    let mut changed = false;
    for def in DEFS.iter().filter(|def| def.kind == Kind::Text) {
        let name = def.name.as_str();
        let Some(note) = adjusted.get(name).cloned() else {
            continue;
        };
        // of trusted proxies, what is used is kept where it is nothing but that
        let used = match &note {
            Value::Str(note) if def.name == Name::ForwardedAllowIps => note
                .split_once(PARTLY)
                .map(|(used, _)| Plain::text(used))
                .filter(|used| def.check.check(&used.to_json(), data).as_ref() == Ok(used)),
            _ => None,
        };
        let anew = match used {
            Some(used) => proxies_note(&used, def.kind, ""),
            None => not_taken(UNSHOWN, &env.default_of(def.name)),
        };
        let anew = text(anew);
        if note != anew {
            adjusted.insert(name, anew);
            changed = true;
        }
    }
    if changed {
        taken.insert("adjusted", Value::Object(adjusted));
    }
    changed
}

pub(crate) fn or_empty(value: &Plain) -> String {
    if value.is_empty() {
        "empty (its default)".to_owned()
    } else {
        value.to_string()
    }
}

/// Once, on the first start: each setting the environment sets is copied into the file's object, and the object says
/// when, which, which couldn't be as they were set, and a fingerprint of each other one's text. From then on the
/// environment sets none: one it sets that has changed since is said, and ignored. What is given back says why the
/// object needs writing, where it does
pub(crate) fn take(
    env: &Environment,
    doc: &mut Object,
    now: i64,
    data: &Path,
    file: &Path,
    said: &mut Vec<String>,
) -> Took {
    let set: Vec<(&Def, String)> = DEFS
        .iter()
        .filter_map(|def| Some((def, env.text(def.name.as_str())?)))
        .collect();
    if let Some(Value::Object(taken)) = doc.get("taken") {
        let mut taken = taken.clone();
        let reworded = reword(env, &mut taken, data);
        let held = |key: &str, name: &str| match taken.get(key) {
            Some(Value::Object(held)) => held.get(name).map(py_str),
            _ => None,
        };
        for (def, typed) in &set {
            let name = def.name.as_str();
            let place = def.place();
            if let Some(note) = held("adjusted", name) {
                said.push(format!(
                    "{TAG}{name} in the environment couldn't be taken in as it's set: {note}. Put it right on {place} \
                     and take {name} out of the environment."
                ));
            } else if held("seen", name) != Some(fingerprint(typed)) {
                said.push(format!(
                    "{TAG}{name} is set in the environment, but the settings file is where it's kept since it was \
                     taken in once: this change is ignored. Change it on {place}, or with {MANAGE} config set {name} \
                     VALUE; then take {name} out of the environment (.env, or the app's settings where it's deployed)."
                ));
            }
        }
        if !reworded {
            return Took::Nothing;
        }
        doc.insert("taken", Value::Object(taken));
        return Took::Notes;
    }
    let mut good = clean(doc.get("good"), env, data);
    let mut pending = doc.get("pending").map(|held| clean(Some(held), env, data));
    let (mut names, mut adjusted, mut seen) = (Vec::new(), Object::new(), Object::new());
    for (def, typed) in &set {
        let name = def.name.as_str();
        let default = env.default_of(def.name);
        let (value, note) = salvage(def, typed, &default, data);
        match note {
            Some(note) => {
                said.push(format!(
                    "{TAG}{name} in the environment couldn't be taken in as it's set: {note}. Put it right on {}.",
                    def.place()
                ));
                adjusted.insert(name, text(note));
            }
            None => {
                seen.insert(name, text(fingerprint(typed)));
            }
        }
        let Some(value) = value else { continue };
        for values in std::iter::once(&mut good).chain(&mut pending) {
            put(values, def.name, value.clone(), &default);
        }
        if value != default {
            names.push(name);
        }
    }
    doc.insert("good", to_json(&good));
    if let Some(pending) = pending {
        doc.insert("pending", to_json(&pending));
    }
    let listed = names.iter().map(|name| text(*name)).collect();
    let taken = Object::from([
        ("at", int(now)),
        ("names", Value::Array(listed)),
        ("adjusted", Value::Object(adjusted)),
        ("seen", Value::Object(seen)),
    ]);
    doc.insert("taken", Value::Object(taken));
    if !names.is_empty() {
        said.push(format!(
            "{TAG}taken from the environment into {}, once: {}. From now on they're changed on Settings → Install, each \
             in its section (or with {MANAGE} config set), not in the environment.",
            file.display(),
            names.join(", ")
        ));
    }
    Took::Environment
}

/// What [`take`] changed in the file's object
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Took {
    Nothing,
    /// The environment's settings, the first time
    Environment,
    /// Old notes, written anew
    Notes,
}

/// Puts a value among those not at their default
pub(crate) fn put(values: &mut Values, name: Name, value: Plain, default: &Plain) {
    if value == *default {
        values.remove(&name);
    } else {
        values.insert(name, value);
    }
}

pub(crate) fn to_json(values: &Values) -> Value {
    let held = values
        .iter()
        .map(|(name, value)| (name.as_str(), value.to_json()));
    Value::Object(held.collect())
}
