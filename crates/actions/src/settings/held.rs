//! What is saved of the settings, layer by layer, and what of it can't be read

use std::collections::{BTreeMap, BTreeSet};

use pycompat::json::{self, Int, Options, Style, Value};
use records::Edition;
use store::rows::install::settings as rows_of;
use store::tx::Read;

use super::registry::{self, Scope, Setting};
use super::{Given, Whose, checks};
use crate::desk::Desk;
use crate::done::ActionError;

/// The settings of each person's whose install row is the default for new people
pub(super) const NEW_PEOPLE: [&str; 3] = ["dates.timeZone", "dates.format", "units"];

const ORIGINS: &str = "host.publicOrigins";
const BLOCKED: &str = "outside.blocked";
const NONE_AT_ALL: &str = "outside.none";
const HOSTS_UNKNOWN: &str =
    "it isn't a list of hosts, so No outside connections at all is on meanwhile";

/// What one owner's rows hold
#[derive(Default, Clone)]
pub(crate) struct Layer {
    pub values: BTreeMap<&'static str, Value>,
    /// The settings with a row that can't be read
    pub unread: BTreeSet<&'static str>,
    /// What the log says of each of the install's own that doesn't read back; what takes its place is in `values`
    pub said: BTreeMap<&'static str, String>,
    /// The install's own rows that hold a sealed value, which none of them takes
    pub sealed: BTreeSet<&'static str>,
    /// The install's own that don't read back and have nothing in force but their default
    pub unstood: BTreeSet<&'static str>,
    /// Where a row can't be read at all, so that its setting can't be told: whose rows they are
    damaged: Option<Scope>,
    /// How many such rows there are
    pub unnamed: usize,
    /// The settings kept by profile, whole
    pub by_profile: BTreeMap<&'static str, Value>,
}

impl Layer {
    /// Whether what this layer holds of a setting can't be told
    pub fn hides(&self, setting: &Setting) -> bool {
        let key = setting.key;
        // a row of no known setting is one of those its owner keeps; the install's own are read without it
        let could_be = self.damaged.is_some_and(|owner| match owner {
            Scope::Install => NEW_PEOPLE.contains(&key),
            owner => setting.scope == owner,
        });
        self.unread.contains(key)
            || could_be && !self.values.contains_key(key) && !self.by_profile.contains_key(key)
    }

    /// Whether there is a row of the setting, readable or not
    pub fn has(&self, key: &str) -> bool {
        self.values.contains_key(key)
            || self.by_profile.contains_key(key)
            || self.unread.contains(key)
    }
}

pub(super) fn read_value(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value) // weakened: kept as unread by who asks
}

/// As a row keeps a value
pub(super) fn written(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

/// One of the install's own settings, read as the server has it in force
fn own(setting: &Setting) -> bool {
    setting.scope == Scope::Install && !setting.private
}

fn limits(edition: Edition, given: &Given) -> checks::Limits {
    checks::Limits {
        // none of the checks made of a saved value looks at the day
        today: pycompat::date::Date {
            year: 9999,
            month: 12,
            day: 31,
        },
        phone: edition == Edition::Phone,
        ceiling: given.attach_ceiling_mb.max(1),
    }
}

fn accepted(key: &str, value: &Value, limits: &checks::Limits) -> Option<Value> {
    checks::clean(key, value, limits)?.ok() // weakened: one refused is read back by who asks
}

/// What is in force of a setting that guards something, where what is saved of it isn't known: never its default
pub(super) fn strictest() -> BTreeMap<&'static str, Value> {
    let admins = || Value::Str("admins".to_owned());
    let off = || Value::Bool(false);
    BTreeMap::from([
        ("security.profiles", admins()),
        ("security.passwordMin", int(64)),
        ("security.passwordMin2fa", int(64)),
        ("security.tempPasswordDays", int(1)),
        ("security.reauthMinutes", int(1)),
        ("security.triesHere", int(3)),
        ("security.triesAddress", int(10)),
        ("security.triesAccount", int(10)),
        // no shorter limit, which would end sign-ins
        ("security.sessionHours", int(0)),
        (NONE_AT_ALL, Value::Bool(true)),
        ("outside.healthLinks", off()),
        ("outside.signIn", off()),
        ("outside.notifications", off()),
        ("outside.directory", off()),
        ("outside.offsite", off()),
    ])
}

/// A saved row of one of the install's own that its check doesn't take: what is in force in its place, None for its
/// default, and what the log says, never a value
fn read_back(key: &str, text: Option<&str>, limits: &checks::Limits) -> (Option<Value>, String) {
    if key == BLOCKED {
        return blocked(text, limits);
    }
    let said = match key {
        "security.sessionHours" => {
            "no shorter limit is in force meanwhile, so no sign-in is ended by it"
        }
        "activity.days" => {
            "the daily clean-up of old activity deletes nothing until it's saved again"
        }
        _ if strictest().contains_key(key) => "its strictest value is in force meanwhile",
        _ => "its default is in force meanwhile",
    };
    (strictest().remove(key), said.to_owned())
}

/// The blocked hosts that still pass, one by one; None where it isn't a list at all
fn blocked(text: Option<&str>, limits: &checks::Limits) -> (Option<Value>, String) {
    let Some(Value::Array(saved)) = text.and_then(read_value) else {
        return (None, HOSTS_UNKNOWN.to_owned());
    };
    let (mut kept, mut gone): (Vec<Value>, usize) = (Vec::new(), 0);
    for host in saved {
        match accepted(BLOCKED, &Value::Array(vec![host]), limits) {
            Some(Value::Array(hosts)) => {
                let new: Vec<Value> = hosts.into_iter().filter(|h| !kept.contains(h)).collect();
                kept.extend(new);
            }
            _ => gone += 1,
        }
    }
    let (hosts, were) = match gone {
        1 => ("host", "was"),
        _ => ("hosts", "were"),
    };
    let said = format!(
        "{gone} {hosts} in it didn't pass and {were} dropped; the other {} stay blocked",
        kept.len()
    );
    (Some(Value::Array(kept)), said)
}

/// The layer `whose` owns, as `read` has it. The install's own settings are read as the server has them in force: one
/// that doesn't read back has what takes its place, and is named
pub(super) fn layer(d: &Desk, read: &Read<'_>, whose: Whose) -> Result<Layer, ActionError> {
    let (edition, given) = (d.edition, d.given());
    let limits = limits(edition, &given);
    let (rows, owner) = match whose {
        Whose::Install => (rows_of::keyed_of_install(read)?, Scope::Install),
        Whose::Profile(profile) => (rows_of::keyed_of_profile(read, profile)?, Scope::Profile),
        Whose::Person(user) => (rows_of::keyed_of_user(read, user)?, Scope::Person),
    };
    let mut out = Layer::default();
    for (key, row) in rows {
        let Some(key) = key else {
            out.damaged = Some(owner);
            out.unnamed += 1;
            continue;
        };
        let Some(setting) = registry::get(&key) else {
            continue;
        };
        let installs = owner == Scope::Install && own(setting);
        let mut sealed = false;
        let text = match &row {
            Ok(row) => match &row.sealed {
                Some(kept) => {
                    sealed = true;
                    read.open(kept).ok() // weakened: named as unread below
                }
                None => row.value.clone(),
            },
            Err(_) => None,
        };
        if installs {
            if sealed {
                out.sealed.insert(setting.key);
            }
            // one of the install's is never sealed, and doesn't read back where it is
            let text = text.filter(|_| !sealed);
            let saved = text.as_deref().and_then(read_value);
            match saved.and_then(|value| accepted(setting.key, &value, &limits)) {
                Some(value) => {
                    out.values.insert(setting.key, value);
                }
                None => {
                    let (value, said) = read_back(setting.key, text.as_deref(), &limits);
                    if value.is_none() && setting.key != BLOCKED {
                        out.unstood.insert(setting.key);
                    }
                    let value = value.unwrap_or_else(|| default_of(setting, &given));
                    out.values.insert(setting.key, value);
                    out.unread.insert(setting.key);
                    out.said.insert(setting.key, said);
                }
            }
            continue;
        }
        let Some(value) = text.as_deref().and_then(read_value) else {
            out.unread.insert(setting.key);
            continue;
        };
        if edition == Edition::Phone
            && setting.of_its_kind
            && std::mem::discriminant(&value) != std::mem::discriminant(&setting.default)
        {
            out.unread.insert(setting.key);
            continue;
        }
        if setting.by_profile {
            out.by_profile.insert(setting.key, value);
        } else if let Some(value) = as_read(setting, value, &limits) {
            out.values.insert(setting.key, value);
        } else {
            out.unread.insert(setting.key);
        }
    }
    // which hosts were blocked isn't known: no outside connection at all
    if out
        .said
        .get(BLOCKED)
        .is_some_and(|said| said == HOSTS_UNKNOWN)
    {
        out.values.insert(BLOCKED, Value::Array(Vec::new()));
        out.values.insert(NONE_AT_ALL, Value::Bool(true));
    }
    Ok(out)
}

/// Keeps the public addresses of a read that holds them as saved, for when their row doesn't read back. Never of a read
/// inside a write, which may not be saved
pub(super) fn remember_origins(d: &Desk, layer: &Layer) {
    if !layer.said.contains_key(ORIGINS) {
        let none = || Value::Array(Vec::new());
        let now = layer.values.get(ORIGINS).cloned().unwrap_or_else(none);
        d.last_read(|last| last.origins = Some(now));
    }
}

/// The public addresses, where their row doesn't read back: the ones last read stay in force, and with none, the answer
/// is true: only this network's own names are to be answered
pub(super) fn recall_origins(d: &Desk, layer: &mut Layer) -> bool {
    if !layer.said.contains_key(ORIGINS) {
        return false;
    }
    let last = d.last_read(|last| last.origins.clone());
    let last = last.filter(|v| !matches!(v, Value::Array(list) if list.is_empty()));
    let (said, unknown) = match &last {
        Some(_) => (
            "the public addresses last read stay in force meanwhile",
            false,
        ),
        None => (
            "no public addresses were read before it, so until it's saved again only localhost, an IP address and \
             this network's own names are answered",
            true,
        ),
    };
    if let Some(last) = last {
        layer.values.insert(ORIGINS, last);
    }
    layer.said.insert(ORIGINS, said.to_owned());
    unknown
}

/// The value as it is read: a layout and workout rules are checked again, as older ones give them in today's terms.
/// None where today's check takes none of it
fn as_read(setting: &Setting, value: Value, limits: &checks::Limits) -> Option<Value> {
    match setting.key {
        "visitWorkouts" => Some(checks::rules_still_taken(&value)),
        "tabs" => accepted(setting.key, &value, limits),
        _ => Some(value),
    }
}

fn int(n: u32) -> Value {
    Value::Int(Int::Small(n.into()))
}

/// What is in force where nothing is saved
pub(super) fn default_of(setting: &Setting, given: &Given) -> Value {
    match setting.key {
        "sync.attachMaxMB" => int(20.min(given.attach_ceiling_mb.max(1))),
        "activity.days" => int(given.days_unsaved()),
        _ => setting.default.clone(),
    }
}
