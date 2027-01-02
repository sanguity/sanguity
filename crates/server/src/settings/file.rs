//! The settings file, which is the source of truth
//!
//! A bad value must never leave the server unable to start, so a change is never put in force at once. It is saved as
//! "pending", and what runs is unchanged. The next start tries the pending values, first writing "trying" into the
//! file. Once the server has run healthy with them for [`PROMOTE_SECONDS`] they are the "good" ones. Where it stops
//! before that, or isn't healthy within [`GIVE_UP_SECONDS`], the next start finds "trying" still there, falls back to
//! the good values, drops the pending ones and records why.

use std::fmt;
use std::fs;
use std::io::{self, ErrorKind, Write as _};
use std::os::unix::fs::{MetadataExt, fchown};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use pycompat::json::{self, Int, Kind, Object, Options, Style, Value, truthy};
use store::error::StoreError;

use crate::app::Places;
use crate::receiver_file;
use crate::settings::certificate::https_files;
use crate::settings::checks::{Plain, Refused, Values, host_of, listed, passing, trusts_everyone};
use crate::settings::defs::{DEFS, Kind as SettingKind, Name, Section};
use crate::settings::environment::{
    APP_PORT, Environment, MANAGE, Managed, ReadError, TAG, Took, or_empty, put, python_name,
    read_whole, reword, take, to_json,
};

/// The file's name in the data folder
pub const FILE_NAME: &str = "server-settings.json";
/// nginx' file, in the one folder of the data folder that its container is given
pub const WEB_FILE: &str = "web/web-settings.json";
/// Healthy this long with new values makes them the good ones
pub const PROMOTE_SECONDS: u32 = 30;
/// Not healthy by then, the server is stopped, and the next start falls back
pub const GIVE_UP_SECONDS: u32 = 180;
/// The most a settings file may be
pub const MOST_FILE: u64 = 1 << 20;
/// How deep a settings file's objects may lie inside each other
const DEEPEST: usize = 100;

/// Public demo mode needs its proxy named
const DEMO_PROXIES: &str = "Demo mode needs FORWARDED_ALLOW_IPS to name your proxy's own address, never * or a network of every \
     client: with those, anyone can claim any address in X-Forwarded-For, and the per-address limits would count \
     nothing. Set FORWARDED_ALLOW_IPS to the proxy's address in the environment (SANGUITY_DEPLOYMENT, as \
     compose.release.yaml sets it, makes * the default); where this install took a value in before, also run python -m \
     server.manage config set FORWARDED_ALLOW_IPS ADDRESS.";
const DEMO_SHARING: &str = "Demo mode doesn't run with a sharing port: the demo is a site of its own. Take SHARING_PORT out of the \
     environment; where this install took one in before, also run python -m server.manage config reset SHARING_PORT.";

/// Where a value is from
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    /// Changed on the page, and in force since the last start
    File,
    Default,
}

impl Source {
    pub fn as_str(self) -> &'static str {
        match self {
            Source::File => "file",
            Source::Default => "default",
        }
    }
}

/// A setting's value and where it is from
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Set {
    pub value: Plain,
    pub from: Source,
}

impl Set {
    /// The number it is; None for text, and for a port that is off
    pub fn number(&self) -> Option<i64> {
        match &self.value {
            Plain::Number(n) => Some(*n),
            Plain::Text(_) => None,
        }
    }

    /// The text it is; "" for a number
    pub fn text(&self) -> &str {
        match &self.value {
            Plain::Number(_) => "",
            Plain::Text(text) => text,
        }
    }
}

/// Why the settings do not let the server start
pub struct CannotStart {
    /// What the admin is told
    pub words: String,
    /// Lines for the log from before it
    pub said: Vec<String>,
}

impl fmt::Display for CannotStart {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.words)
    }
}

impl std::error::Error for CannotStart {}

impl fmt::Debug for CannotStart {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("CannotStart")
    }
}

/// Why a change was not saved
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum NotSaved {
    /// A value isn't taken, or the file can't be read
    Refused(Refused),
    /// There is no such setting
    NoSuch(String),
    /// The file could not be written
    NotWritten(ErrorKind),
}

impl fmt::Display for NotSaved {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            NotSaved::Refused(refused) => refused.fmt(f),
            NotSaved::NoSuch(name) => write!(f, "There's no setting called {name} here."),
            NotSaved::NotWritten(kind) => {
                write!(
                    f,
                    "The settings file couldn't be written ({}).",
                    python_name(*kind)
                )
            }
        }
    }
}

impl std::error::Error for NotSaved {}

impl From<Refused> for NotSaved {
    fn from(refused: Refused) -> NotSaved {
        NotSaved::Refused(refused)
    }
}

impl From<io::Error> for NotSaved {
    fn from(error: io::Error) -> NotSaved {
        NotSaved::NotWritten(error.kind())
    }
}

/// A change of what the next start takes
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Change {
    pub name: Name,
    pub before: Plain,
    pub after: Plain,
}

#[derive(Default)]
struct State {
    in_force: Values,
    /// Whether this process tries values that are not yet the good ones
    tried: bool,
    /// The fall back this start made, until the install log has it
    fell_back: Option<Object>,
    /// Why the file could not be read when it was last read for what is in force
    unreadable: Option<String>,
    said: Vec<String>,
}

/// The settings in force. What a test makes of `default()` has no file: every setting is at its default, and nothing is
/// saved
#[derive(Default)]
pub struct Settings {
    data: PathBuf,
    env: Arc<Environment>,
    state: Mutex<State>,
}

impl fmt::Debug for Settings {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Settings")
    }
}

impl Settings {
    /// As the server starts, before anything asks for a setting: the values this process uses. They are the pending
    /// ones where there are, marked first, and the good ones where the last start that tried pending ones didn't come
    /// up healthy or the mark can't be written. `now` is in seconds from 1970
    pub fn start(
        places: &Places,
        env: &Arc<Environment>,
        now: i64,
        demo: bool,
    ) -> Result<Settings, CannotStart> {
        let settings = Settings {
            data: places.data.clone(),
            env: Arc::clone(env),
            state: Mutex::default(),
        };
        let mut said = env.built_in();
        let started = settings.try_pending(now, demo, &mut said);
        match started {
            Ok(mut state) => {
                state.said = said;
                *settings.state() = state;
                // an empty or unreadable secret is said at the start, not only where it is first needed
                for name in Managed::ALL.into_iter().filter(|name| name.is_secret()) {
                    settings.env.managed(name).ok(); // weakened: what is wrong with it is said by `managed`
                }
                Ok(settings)
            }
            Err(words) => Err(CannotStart { words, said }),
        }
    }

    fn try_pending(&self, now: i64, demo: bool, said: &mut Vec<String>) -> Result<State, String> {
        let path = self.path();
        let mut doc = self.read().map_err(|why| {
            format!(
                "{why}, so the server won't start: without it, its settings would be the defaults, which could drop \
                 the outbound proxy and raise the upload limits an admin lowered. Make the file readable by the app's \
                 user again (with Docker, chown it to the PUID:PGID the app runs as) or restore it from a backup. Or \
                 start with the defaults: move it aside, or run docker compose run --rm app {MANAGE} config reset \
                 --all (which also puts back the defaults of the settings saved in the app), and set them again on \
                 Settings → Install."
            )
        })?;
        let took = take(&self.env, &mut doc, now, &self.data, &path, said);
        let was_trying = doc.get("trying").is_some_and(truthy);
        if demo {
            // before anything is written: a start that is refused takes nothing in, so that putting it right works
            let held = if was_trying { None } else { doc.get("pending") };
            let will = self.clean(held.or(doc.get("good")));
            if trusts_everyone(&self.of(&will, Name::ForwardedAllowIps).to_string()) {
                return Err(DEMO_PROXIES.to_owned());
            }
            if !self.of(&will, Name::SharingPort).is_empty() {
                return Err(DEMO_SHARING.to_owned());
            }
        }
        if took != Took::Nothing {
            let written = store::files::make_folders(&self.data)
                .map_err(io_error)
                .and_then(|()| write_whole(&path, &doc));
            if let Err(error) = written {
                let so = if took == Took::Notes {
                    "its notes of what the environment set stay as they were until a start can write it"
                } else {
                    "what the environment set is used this time only"
                };
                said.push(format!(
                    "{TAG}couldn't write {} ({}): {so}",
                    path.display(),
                    python_name(error.kind())
                ));
            }
        }
        let good = self.clean(doc.get("good"));
        let mut state = State::default();
        let mut from = "good";
        if was_trying {
            let trying = match doc.get("trying") {
                Some(Value::Object(trying)) => trying.clone(),
                _ => Object::new(),
            };
            let why = trying
                .get("why")
                .filter(|why| truthy(why))
                .map_or_else(
                    || {
                        format!(
                            "The server stopped before it had run healthy for {PROMOTE_SECONDS} seconds with them, so \
                             it started again with the last values that worked."
                        )
                    },
                    json::py_str,
                );
            let fell_back = Object::from([
                ("at", int(now)),
                ("tried_at", trying.get("at").cloned().unwrap_or(Value::Null)),
                ("why", text(why.clone())),
                ("values", to_json(&self.clean(doc.get("pending")))),
                ("kept", to_json(&good)),
            ]);
            doc.insert("fell_back", Value::Object(fell_back.clone()));
            doc.remove("pending");
            doc.remove("trying");
            if let Err(error) = write_whole(&path, &doc) {
                said.push(format!(
                    "{TAG}couldn't record the fall back in {}: {}",
                    path.display(),
                    python_name(error.kind())
                ));
            }
            state.fell_back = Some(fell_back);
            said.push(format!("{TAG}fell back to the last good settings: {why}"));
            state.in_force = good;
        } else if doc.contains_key("pending") {
            let pending = self.clean(doc.get("pending"));
            let mark = Object::from([("at", int(now))]);
            doc.insert("trying", Value::Object(mark));
            if let Err(error) = write_whole(&path, &doc) {
                // without the mark, a value that fails would be tried again and again
                said.push(format!(
                    "{TAG}couldn't write {} ({}): the new settings aren't tried; the last good ones are used",
                    path.display(),
                    python_name(error.kind())
                ));
                state.in_force = good;
            } else {
                let names: Vec<&str> = DEFS
                    .iter()
                    .filter(|def| pending.get(&def.name) != good.get(&def.name))
                    .map(|def| def.name.as_str())
                    .collect();
                let names = if names.is_empty() {
                    "none changed".to_owned()
                } else {
                    names.join(", ")
                };
                said.push(format!("{TAG}trying the new settings: {names}"));
                state.tried = true;
                state.in_force = pending;
                from = "pending";
            }
        } else {
            state.in_force = good;
        }
        self.say_left_out(doc.get(from), said);
        said.extend(self.hand_out(&state.in_force));
        Ok(state)
    }

    /// The file as it is, for a process that is not the server: the good values, and nothing is tried. Where the file
    /// can't be read every setting is at its default, and [`Settings::unreadable`] says so
    pub fn open(places: &Places, env: &Arc<Environment>) -> Settings {
        let settings = Settings {
            data: places.data.clone(),
            env: Arc::clone(env),
            state: Mutex::default(),
        };
        let read = settings.read();
        let mut state = State::default();
        match read {
            Ok(doc) => state.in_force = settings.clean(doc.get("good")),
            Err(why) => state.unreadable = Some(why),
        }
        *settings.state() = state;
        settings
    }

    fn state(&self) -> MutexGuard<'_, State> {
        // what is in force is replaced whole, so a panic leaves nothing half done
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The settings file
    pub fn path(&self) -> PathBuf {
        self.data.join(FILE_NAME)
    }

    pub fn environment(&self) -> &Environment {
        &self.env
    }

    /// What the log is to say, since this was last asked
    pub fn said(&self) -> Vec<String> {
        let mut said = std::mem::take(&mut self.state().said);
        said.extend(self.env.said());
        said
    }

    /// The value in force
    pub fn get(&self, name: Name) -> Set {
        match self.state().in_force.get(&name) {
            Some(value) => Set {
                value: value.clone(),
                from: Source::File,
            },
            None => Set {
                value: self.env.default_of(name),
                from: Source::Default,
            },
        }
    }

    /// Every value in force that is not its default
    pub fn in_force(&self) -> Values {
        self.state().in_force.clone()
    }

    /// The values the next start takes: the pending ones, else the good ones. While the file can't be read they are
    /// those in force
    pub fn next(&self) -> Values {
        match self.read() {
            Ok(doc) => self.next_of(&doc),
            Err(_) => self.in_force(),
        }
    }

    fn next_of(&self, doc: &Object) -> Values {
        self.clean(doc.get("pending").or(doc.get("good")))
    }

    /// A value among these, or its default
    pub fn of(&self, values: &Values, name: Name) -> Plain {
        values
            .get(&name)
            .cloned()
            .unwrap_or_else(|| self.env.default_of(name))
    }

    fn clean(&self, held: Option<&Value>) -> Values {
        clean(held, &self.env, &self.data)
    }

    /// The file's object, empty where there is no file; else why it can't be read
    fn read(&self) -> Result<Object, String> {
        let path = self.path();
        let why = match read_whole(&path, MOST_FILE) {
            Ok(bytes) => match parse(&bytes) {
                Ok(Value::Object(doc)) => return Ok(doc),
                Ok(_) => "it isn't a settings file".to_owned(),
                Err(why) => why.to_owned(),
            },
            Err(ReadError::Io(ErrorKind::NotFound)) => {
                return Ok(Object::new());
            }
            Err(error) => error.to_string(),
        };
        Err(format!("{} can't be read ({why})", path.display()))
    }

    /// The file, to be written over: one that can't be read is not, as that would replace every value in it
    fn read_to_change(&self) -> Result<Object, Refused> {
        self.read().map_err(|why| {
            format!(
                "Not saved: {why}, and saving now would replace every value in it with the defaults. Make it readable \
                 again (or restore it from a backup) first."
            )
            .into()
        })
    }

    /// A line for each saved value that its check refuses: a rule made stricter since it was saved. It is at its
    /// default, or has the entries that pass
    fn say_left_out(&self, held: Option<&Value>, said: &mut Vec<String>) {
        let Some(Value::Object(held)) = held else {
            return;
        };
        for (word, value) in held {
            let word = word.as_str();
            let Some(name) = Name::parse(word) else {
                continue;
            };
            let check = &name.def().check;
            let Err(why) = check.check(value, &self.data) else {
                continue;
            };
            let (used, left) = in_part(name, value, &self.data);
            // what was typed for a text setting isn't repeated, nor is the refusal, which quotes it
            let typed = name.def().kind == SettingKind::Text;
            let taken = match left.len() {
                0 => "isn't taken any more".to_owned(),
                1 if typed => "isn't all taken any more: 1 entry is left out".to_owned(),
                n if typed => format!("isn't all taken any more: {n} entries are left out"),
                1 => format!("isn't all taken any more: {} is left out", left.concat()),
                _ => format!("isn't all taken any more: {} are left out", left.join(", ")),
            };
            let why = if typed {
                String::new()
            } else {
                format!(" {why}")
            };
            let used = used.unwrap_or_else(|| self.env.default_of(name));
            said.push(format!(
                "{TAG}{word}'s saved value {taken}, so it's {} until it's set again on {}.{why}",
                or_empty(&used),
                name.def().place()
            ));
        }
    }

    /// Writes the receiver's and nginx' files, and gives a line for each that could not be
    fn hand_out(&self, values: &Values) -> Vec<String> {
        let receiver = receiver_file::write_settings(&self.env.receiver(), values);
        let web = write_web(&self.data, values);
        [receiver, web]
            .into_iter()
            .filter_map(Result::err)
            .collect()
    }

    /// Writes the receiver's file with what the next start takes, for Restart now: false where it has no folder. An
    /// error is the line for the log
    pub fn tell_receiver(&self) -> Result<bool, String> {
        receiver_file::write_settings(&self.env.receiver(), &self.next())
    }

    /// Saves these values to be tried at the next start, each by its name; a null or "" is the setting's default. All
    /// are saved or none. What is given back is what the next start takes otherwise than before
    pub fn try_next(
        &self,
        values: &Object,
        by: Option<&str>,
        now: i64,
    ) -> Result<Vec<Change>, NotSaved> {
        let state = self.state();
        let mut doc = self.read_to_change()?;
        let base = self.next_of(&doc);
        let mut new = base.clone();
        let mut touched = Vec::new();
        for (word, value) in values {
            let Some(name) = Name::parse(word.as_str()) else {
                return Err(NotSaved::NoSuch(word.as_str().to_owned()));
            };
            let default = self.env.default_of(name);
            let is_default = match value {
                Value::Null => true,
                Value::Str(text) => text.is_empty(),
                _ => false,
            };
            let value = if is_default {
                default.clone()
            } else {
                name.def().check.check(value, &self.data)?
            };
            put(&mut new, name, value, &default);
            touched.push(name);
        }
        self.sharing_check(&new, &touched)?;
        let changed: Vec<Change> = DEFS
            .iter()
            .filter(|def| base.get(&def.name) != new.get(&def.name))
            .map(|def| Change {
                name: def.name,
                before: self.of(&base, def.name),
                after: self.of(&new, def.name),
            })
            .collect();
        if changed.is_empty() {
            return Ok(changed);
        }
        if new == state.in_force && !doc.get("trying").is_some_and(truthy) {
            // back to what runs: nothing waits for a restart
            doc.remove("pending");
        } else {
            doc.insert("pending", to_json(&new));
        }
        doc.remove("fell_back");
        let mut change = Object::from([("at", int(now))]);
        if let Some(by) = by.filter(|by| !by.is_empty()) {
            change.insert("by", text(by));
        }
        doc.insert("changed", Value::Object(change));
        if !doc.contains_key("good") {
            doc.insert("good", Value::Object(Object::new()));
        }
        write_whole(&self.path(), &doc)?;
        Ok(changed)
    }

    /// The sharing port's rules between settings, where one of those that were touched is a rule's: the port needs its
    /// address, it is neither the app's own port nor built-in HTTPS's, and the built-in certificate needs there to be
    /// one
    pub fn sharing_check(&self, values: &Values, touched: &[Name]) -> Result<(), Refused> {
        let touches = |names: &[Name]| touched.iter().any(|name| names.contains(name));
        if let Plain::Number(port) = self.of(values, Name::SharingPort) {
            if touches(&[Name::SharingPort, Name::SharingAddress])
                && self.of(values, Name::SharingAddress).is_empty()
            {
                return Err(
                    "The sharing port needs a sharing address: the https:// address people will open links at, such as \
                     https://share.example.org."
                        .into(),
                );
            }
            if touches(&[Name::SharingPort, Name::HttpsPort]) {
                if port == APP_PORT || port == self.env.port() {
                    return Err(format!(
                        "The sharing port can't be {port}: the app itself listens there. Pick another, such as 8444."
                    )
                    .into());
                }
                if self.of(values, Name::HttpsPort) == Plain::Number(port) {
                    return Err(format!(
                        "The sharing port and built-in HTTPS's port can't both be {port}: pick another for one of them."
                    )
                    .into());
                }
            }
        }
        if self.of(values, Name::SharingTls).to_string() == "builtin"
            && touches(&[Name::SharingTls, Name::HttpsCert, Name::HttpsKey])
            && https_files(values, &self.data).is_none()
        {
            return Err(
                "The sharing port's Built-in certificate is built-in HTTPS's own: it needs that certificate and key, \
                 under Host. Set them, or choose Off for the sharing port's HTTPS."
                    .into(),
            );
        }
        Ok(())
    }

    /// The sharing address while the sharing port is in force and opens: with its address, and with built-in HTTPS's
    /// certificate and key where it uses them. Only then may a link or a feed be marked for the internet
    pub fn sharing_address(&self) -> Option<String> {
        let values = self.in_force();
        let address = self.of(&values, Name::SharingAddress);
        let opens = !self.of(&values, Name::SharingPort).is_empty()
            && !address.is_empty()
            && (self.of(&values, Name::SharingTls).to_string() != "builtin"
                || https_files(&values, &self.data).is_some());
        opens.then(|| address.to_string())
    }

    /// The host of the sharing address while the port opens
    pub fn sharing_host(&self) -> Option<String> {
        self.sharing_address().map(|address| host_of(&address))
    }

    /// Built-in HTTPS's certificate and key in force, by their whole paths; None while it is off
    pub fn https_files(&self) -> Option<(PathBuf, PathBuf)> {
        https_files(&self.in_force(), &self.data)
    }

    /// The values this process tried have run healthy: they are the good ones now. False where it tried none
    pub fn promote(&self) -> Result<bool, NotSaved> {
        let mut state = self.state();
        let mut doc = match self.read() {
            Ok(doc) => doc,
            Err(why) => {
                if state.tried {
                    let line = format!("{TAG}the new settings work, but aren't kept: {why}");
                    state.said.push(line);
                }
                return Ok(false);
            }
        };
        if !doc.get("trying").is_some_and(truthy) {
            return Ok(false);
        }
        doc.insert("good", to_json(&state.in_force));
        doc.remove("trying");
        doc.remove("fell_back");
        if self.clean(doc.get("pending")) == state.in_force {
            doc.remove("pending");
        }
        write_whole(&self.path(), &doc)?;
        state.tried = false;
        state
            .said
            .push(format!("{TAG}the new settings work: kept as the good ones"));
        Ok(true)
    }

    /// Not healthy with the values tried: says why in the file, for the next start's fall back
    pub fn give_up(&self, why: &str) {
        let mut state = self.state();
        if let Ok(mut doc) = self.read()
            && let Some(trying) = doc.get("trying").filter(|trying| truthy(trying))
        {
            let mut trying = match trying {
                Value::Object(trying) => trying.clone(),
                _ => Object::new(),
            };
            trying.insert("why", text(why));
            doc.insert("trying", Value::Object(trying));
            // the mark is there either way, so the next start falls back, in words that say less
            write_whole(&self.path(), &doc).ok(); // weakened: the next start falls back with or without the reason
        }
        state.said.push(format!("{TAG}{why}"));
    }

    /// What holds the values being tried to their time, from `at` on, a reading of any clock that only goes forward.
    /// None where this process tries none
    pub fn watch(&self, at: Duration) -> Option<Watch> {
        self.state().tried.then_some(Watch {
            began: at,
            healthy: None,
        })
    }

    /// The file's values back to their defaults, the next start's among them, with nothing left to try: all of them, or
    /// only those named. What is given back is what each held, the pending value before the good one. A file that can't
    /// be read is replaced only where all are reset
    pub fn reset(&self, names: Option<&[Name]>) -> Result<Values, NotSaved> {
        let mut state = self.state();
        let (doc, unreadable) = match names {
            Some(_) => (self.read_to_change()?, false),
            None => match self.read() {
                Ok(doc) => (doc, false),
                Err(_) => (Object::new(), true),
            },
        };
        let named = |name: &Name| names.is_none_or(|names| names.contains(name));
        let mut good = self.clean(doc.get("good"));
        let mut pending = self.clean(doc.get("pending"));
        let mut had = good.clone();
        had.extend(pending.clone());
        had.retain(|name, _| named(name));
        if had.is_empty() && !unreadable && !doc.get("trying").is_some_and(truthy) {
            return Ok(had);
        }
        good.retain(|name, _| !named(name));
        pending.retain(|name, _| !named(name));
        let mut new = Object::from([("good", to_json(&good))]);
        if doc.contains_key("pending") && pending != good {
            new.insert("pending", to_json(&pending));
        }
        if let Some(taken) = doc.get("taken") {
            // never taken in again
            let mut taken = taken.clone();
            if let Value::Object(held) = &mut taken {
                reword(&self.env, held, &self.data);
            }
            new.insert("taken", taken);
        }
        write_whole(&self.path(), &new)?;
        let said = self.hand_out(&good);
        *state = State {
            in_force: good,
            said: std::mem::take(&mut state.said),
            ..State::default()
        };
        state.said.extend(said);
        Ok(had)
    }

    /// What the first start took from the environment: when, which settings, and which it couldn't take as they were.
    /// None where there has been none
    pub fn taken(&self) -> Option<Object> {
        let doc = self.read().unwrap_or_default(); // weakened: [`Settings::unreadable`] says what is wrong with it
        let Some(Value::Object(taken)) = doc.get("taken") else {
            return None;
        };
        let mut taken = taken.clone();
        // a file no start has written anew yet
        reword(&self.env, &mut taken, &self.data);
        let names = match taken.get("names") {
            Some(Value::Array(names)) => names
                .iter()
                .filter(|name| matches!(name, Value::Str(name) if Name::parse(name).is_some()))
                .cloned()
                .collect(),
            _ => Vec::new(),
        };
        let adjusted = match taken.get("adjusted") {
            Some(Value::Object(adjusted)) => adjusted
                .iter()
                .filter(|(name, _)| Name::parse(name.as_str()).is_some())
                .map(|(name, note)| (name.clone(), note.clone()))
                .collect(),
            _ => Object::new(),
        };
        Some(Object::from([
            ("at", taken.get("at").cloned().unwrap_or(Value::Null)),
            ("names", Value::Array(names)),
            ("adjusted", Value::Object(adjusted)),
        ]))
    }

    /// Why the settings file can't be read, in words, and what happens meanwhile; None where it can be
    pub fn unreadable(&self) -> Option<String> {
        if let Err(why) = self.read() {
            return Some(format!(
                "{why}: the values in force are kept, and changes and Restart now are refused until it can be read \
                 again. Make it readable by the app's user, or restore it from a backup."
            ));
        }
        let before = self.state().unreadable.clone()?;
        Some(format!(
            "{before} when it was last read: the values in force are the ones kept from before. It can be read now; the \
             next start reads it again."
        ))
    }

    /// What the page is told: each setting's value in force, where it is from, and the value the next start takes where
    /// that is another; whether a restart is waited for, whether the values in force are still being tried, and the
    /// last fall back. Connected sources' settings are not among them
    pub fn told(&self) -> Object {
        let doc = self.read().unwrap_or_default(); // weakened: what is wrong with it is told beside
        let pending = doc.get("pending").map(|held| self.clean(Some(held)));
        let now = self.in_force();
        let rows = DEFS
            .iter()
            .filter(|def| !matches!(def.section, Section::SecSync | Section::Directory))
            .map(|def| {
                let set = self.get(def.name);
                let mut row = def.public(&self.env.default_of(def.name));
                row.insert("value", set.value.to_json());
                row.insert("from", text(set.from.as_str()));
                row.insert("can_change", Value::Bool(true));
                let next = pending.as_ref().map(|held| self.of(held, def.name));
                if let Some(next) = next.filter(|next| *next != set.value) {
                    row.insert("next", next.to_json());
                }
                Value::Object(row)
            })
            .collect();
        let waits = pending.is_some_and(|pending| pending != now);
        Object::from([
            ("settings", Value::Array(rows)),
            ("restart_needed", Value::Bool(waits)),
            ("trying", Value::Bool(doc.get("trying").is_some_and(truthy))),
            (
                "fell_back",
                doc.get("fell_back").cloned().unwrap_or(Value::Null),
            ),
            ("unreadable", self.unreadable().map_or(Value::Null, text)),
            ("promote_seconds", int(PROMOTE_SECONDS.into())),
        ])
    }

    /// The fall back this start made, for the install log, once: why, and each setting that isn't as it was tried
    pub fn fell_back(&self) -> Option<Object> {
        let fell_back = self.state().fell_back.take()?;
        let tried = self.clean(fell_back.get("values"));
        let kept = self.clean(fell_back.get("kept"));
        let changes = DEFS
            .iter()
            .filter(|def| self.of(&tried, def.name) != self.of(&kept, def.name))
            .map(|def| {
                Value::Object(Object::from([
                    ("setting", text(def.name.as_str())),
                    ("label", text(format!("{} ({})", def.label, def.group))),
                    ("from", self.of(&tried, def.name).to_json()),
                    ("to", self.of(&kept, def.name).to_json()),
                ]))
            })
            .collect();
        Some(Object::from([
            (
                "fell_back",
                fell_back.get("why").cloned().unwrap_or(Value::Null),
            ),
            ("changes", Value::Array(changes)),
        ]))
    }
}

/// How long values have been tried
pub struct Watch {
    began: Duration,
    healthy: Option<Duration>,
}

/// What a look at the values being tried came to
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    /// Look again a little later
    Wait,
    /// Nothing is left to watch: they are the good ones, or the log says why they are not
    Done,
    /// The server is to be stopped, so that the next start falls back
    Stop,
}

impl Watch {
    /// One look: whether the server is healthy at `at`. Healthy for 30 seconds in a row, the values are kept; not by
    /// 180 seconds, they are given up
    pub fn look(&mut self, settings: &Settings, healthy: bool, at: Duration) -> Step {
        self.healthy = healthy.then_some(self.healthy.unwrap_or(at));
        let since = |then: Duration| at.saturating_sub(then);
        if self
            .healthy
            .is_some_and(|first| since(first) >= Duration::from_secs(PROMOTE_SECONDS.into()))
        {
            if let Err(error) = settings.promote() {
                let line = format!("{TAG}the new settings work, but aren't kept: {error}");
                settings.state().said.push(line);
            }
            return Step::Done;
        }
        if since(self.began) >= Duration::from_secs(GIVE_UP_SECONDS.into()) {
            settings.give_up(&format!(
                "The server wasn't up and serving for {PROMOTE_SECONDS} seconds within {GIVE_UP_SECONDS} seconds of \
                 starting with them, so it was stopped and started again with the last values that worked."
            ));
            return Step::Stop;
        }
        Step::Wait
    }
}

// ---- values from the file

/// The values of these that pass their check; the rest are left out, at their default. Of a list of a published port's
/// proxies the entries that pass are kept: never more than it held
pub(crate) fn clean(held: Option<&Value>, env: &Environment, data: &Path) -> Values {
    let mut values = Values::new();
    let Some(Value::Object(held)) = held else {
        return values;
    };
    for (word, value) in held {
        let Some(name) = Name::parse(word.as_str()) else {
            continue;
        };
        let taken = match name.def().check.check(value, data) {
            Ok(value) => Some(value),
            // the start says why
            Err(_) => in_part(name, value, data).0,
        };
        if let Some(value) = taken {
            put(&mut values, name, value, &env.default_of(name));
        }
    }
    values
}

/// Of a value its check refuses, what is taken all the same, and the entries that are left out of it
fn in_part(name: Name, value: &Value, data: &Path) -> (Option<Plain>, Vec<String>) {
    if !matches!(
        name,
        Name::ReceiverTrustedProxies | Name::SharingTrustedProxies
    ) {
        return (None, Vec::new());
    }
    let check = &name.def().check;
    let (kept, left) = passing(check, value, data);
    if kept.is_empty() {
        return (None, Vec::new());
    }
    (check.check(&listed(&kept), data).ok(), left)
}

pub(crate) fn text(text: impl Into<String>) -> Value {
    Value::Str(text.into())
}

pub(crate) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

// ---- files

fn io_error(error: StoreError) -> io::Error {
    match error {
        StoreError::Io(kind) => kind.into(),
        other => io::Error::other(other),
    }
}

/// A file's JSON, or what Python calls the reason it isn't
pub(crate) fn parse(bytes: &[u8]) -> Result<Value, &'static str> {
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    let text = std::str::from_utf8(bytes).map_err(|_| "UnicodeDecodeError")?;
    let read = json::read(text, &options).map_err(|error| match error.kind {
        Kind::Syntax | Kind::Mark => "JSONDecodeError",
        Kind::TooDeep => "RecursionError",
        Kind::LongInteger | Kind::LongNumber => "ValueError",
    })?;
    Ok(read.value)
}

/// Writes nginx' file, the URL base alone, where its folder is there and the file isn't so already: false where there
/// is no folder. An error is the line for the log
fn write_web(data: &Path, values: &Values) -> Result<bool, String> {
    let base = values.get(&Name::UrlBase).map(Plain::to_json);
    let want = Object::from([("URL_BASE", base.unwrap_or(text("")))]);
    hand(&data.join(WEB_FILE), &want, false).map_err(|(target, kind)| {
        format!(
            "{TAG}couldn't write nginx's URL base to {}: {}",
            target.display(),
            python_name(kind)
        )
    })
}

/// Writes a file for another container to read, where its folder is there, and only where the file holds something
/// else: the receiver restarts on a change. Where `none_is_empty`, no file is as good as an empty object
pub(crate) fn hand<'a>(
    target: &'a Path,
    want: &Object,
    none_is_empty: bool,
) -> Result<bool, (&'a Path, ErrorKind)> {
    if !target.parent().is_some_and(Path::is_dir) {
        return Ok(false);
    }
    let there = match read_whole(target, MOST_FILE) {
        Ok(bytes) => parse(&bytes).is_ok_and(|held| same(&held, want)),
        Err(ReadError::Io(ErrorKind::NotFound)) => none_is_empty && want.is_empty(),
        Err(_) => false,
    };
    if !there {
        write_whole(target, want).map_err(|error| (target, error.kind()))?;
    }
    Ok(true)
}

/// Python's `==` of what a file holds and an object of numbers and text
fn same(held: &Value, want: &Object) -> bool {
    let Value::Object(held) = held else {
        return false;
    };
    let number = |value: &Value| match value {
        Value::Bool(yes) => Some(f64::from(u8::from(*yes))),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) => Some(*x),
        _ => None,
    };
    held.len() == want.len()
        && want.iter().all(|(key, want)| {
            held.get(key.as_str()).is_some_and(|held| {
                held == want || number(want).is_some_and(|n| number(held) == Some(n))
            })
        })
}

/// Writes a file whole or not at all: one of its own beside it, mode 600, on disk before it is moved into its place.
/// Written by root it is the folder's owner's, the app's user, so that the app can read it. None larger than is read
/// back is written
pub(crate) fn write_whole(target: &Path, doc: &Object) -> io::Result<()> {
    // settings of no data folder have no file
    let folder = target
        .parent()
        .filter(|folder| !folder.as_os_str().is_empty())
        .ok_or(ErrorKind::NotFound)?;
    let mut random = [0; 6];
    getrandom::fill(&mut random).map_err(io::Error::other)?;
    let random: String = random.iter().map(|byte| format!("{byte:02x}")).collect();
    let name = target.file_name().unwrap_or_default().to_string_lossy();
    let beside = folder.join(format!(".{name}-{random}"));
    let mut out = String::new();
    indented(&Value::Object(doc.clone()), 0, &mut out);
    out.push('\n');
    if u64::try_from(out.len()).map_or(true, |length| length > MOST_FILE) {
        return Err(ErrorKind::FileTooLarge.into());
    }
    let mut file = store::files::new_private(&beside).map_err(io_error)?;
    let written = (|| {
        file.write_all(out.as_bytes())?;
        let owner = fs::metadata(folder)?;
        if rustix::process::getuid().is_root() && owner.uid() != 0 {
            fchown(&file, Some(owner.uid()), Some(owner.gid()))?;
        }
        file.sync_all()?;
        fs::rename(&beside, target)
    })();
    if written.is_err() {
        fs::remove_file(&beside).ok(); // weakened: the first error is the one to tell
        return written;
    }
    fs::File::open(folder)
        .and_then(|folder| folder.sync_all())
        .ok(); // weakened: the file is in place whether or not the folder syncs
    Ok(())
}

/// `json.dumps(value, indent=1, sort_keys=True)`
fn indented(value: &Value, depth: usize, out: &mut String) {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: false,
    };
    let line = |out: &mut String, depth: usize| {
        out.push('\n');
        out.extend(std::iter::repeat_n(' ', depth));
    };
    match value {
        Value::Array(items) if !items.is_empty() => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push(']');
        }
        Value::Object(held) if !held.is_empty() => {
            let mut sorted: Vec<_> = held.iter().collect();
            sorted.sort_by(|(a, _), (b, _)| a.as_str().cmp(b.as_str()));
            out.push('{');
            for (at, (key, item)) in sorted.into_iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                line(out, depth + 1);
                out.push_str(&json::write(&text(key.as_str()), style));
                out.push_str(": ");
                indented(item, depth + 1, out);
            }
            line(out, depth);
            out.push('}');
        }
        plain => out.push_str(&json::write(plain, style)),
    }
}
