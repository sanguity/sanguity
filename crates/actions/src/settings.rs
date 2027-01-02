//! Settings: a profile's, a person's, the install's, and what each one's check takes (0.4.2's `settings.py` and
//! `routes_settings.py`)

mod address;
mod checks;
mod held;
mod registry;
mod workouts;

use std::collections::BTreeMap;

use pycompat::json::{Int, Object, Value, py_str};
use pycompat::text::{join_words, strip};
use records::Edition;
use records::assemble::Mode;
use records::labs::{map as labs, shown};
use records::snapshot::ctx::{Ctx, Settings};
use records::snapshot::rows::Rows;
use store::activity::Action;
use store::rows::access;
use store::rows::install::settings as rows_of;
use store::rows::people::{Role, is_admin, profiles, role_of};
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};

use crate::access::apart;
use crate::call::{By, Call};
use crate::desk::{Desk, tell};
pub use crate::desk::{Given, InForce};
use crate::docs::catalogue;
pub use crate::done::Whose;
use crate::done::{ActionError, Denied, Done, Kind, Said};
use crate::ears::Heard;
use crate::gate::{self, Need};
use held::{Layer, NEW_PEOPLE, layer, written};
use registry::{Scope, Setting};

const OWN_PAGE: &str = "That setting is saved from its own page.";
/// The key documents' marks as they were kept once: a mark saved here is the documents' catalogue's
const KEY_DOCS: &str = "keyDocs";
const NO_SECTION: &str = "There's no such section.";
/// The settings that name labs, which may be saved under a spelling since charted as another
const CARRIED: [&str; 5] = [
    "labNicknames",
    "overview.keyLabs",
    "trends.defaultLabs",
    "trends.views",
    "ranges.overrides",
];

/// What the page read a value as, sent with a value made from it
#[derive(Debug, Default, Clone, Copy)]
pub struct Was<'a> {
    pub was: Option<&'a Value>,
    /// The value the one still on its way was made from
    pub was_before: Option<&'a Value>,
}

/// Settings as one person reads them
#[derive(Default)]
pub struct Merged {
    /// Nested by the keys' dots for a profile's, flat for a person's own
    pub values: Object,
    /// The settings with a saved value that can't be read: they aren't in `values`
    pub unread: Vec<String>,
}

/// What a section's reset did
#[derive(Debug, Default)]
pub struct Section {
    pub reset: Vec<String>,
    /// The section's settings the person may not change
    pub kept: Vec<String>,
    /// Rows removed whose setting couldn't be told
    pub unnamed: usize,
}

fn wrong(words: impl Into<String>) -> ActionError {
    Said::new(Kind::Wrong, words.into()).into()
}

fn gone(words: impl Into<String>) -> ActionError {
    Said::new(Kind::Gone, words.into()).into()
}

fn forbidden(words: impl Into<String>) -> ActionError {
    Said::new(Kind::Forbidden, words.into()).into()
}

fn known(key: &str) -> Result<&'static Setting, ActionError> {
    registry::get(key).ok_or_else(|| gone(format!("There's no setting called {key}.")))
}

/// A setting changed as a whole value: not one kept by profile
fn whole_value(key: &str) -> Result<&'static Setting, ActionError> {
    let setting = known(key)?;
    if setting.by_profile {
        return Err(gone(OWN_PAGE));
    }
    Ok(setting)
}

/// A setting of one page's own is changed nowhere else
fn elsewhere(setting: &Setting) -> Result<(), ActionError> {
    match &setting.own_page {
        Some(page) => Err(forbidden(format!(
            "“{}” is changed under {page}, not here.",
            setting.label
        ))),
        None => Ok(()),
    }
}

/// Python's `==` of two values read from JSON
pub(crate) fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(a, b)| same(a, b))
        }
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(k, a)| b.get(k.as_str()).is_some_and(|b| same(a, b)))
        }
        _ => match (whole(a), whole(b)) {
            (Some(a), Some(b)) => a == b,
            _ => match (a, b) {
                (
                    Value::Float(a) | Value::Decimal(a, _),
                    Value::Float(b) | Value::Decimal(b, _),
                ) => a == b,
                _ => a == b,
            },
        },
    }
}

/// A number or on/off that is a whole number, written in full, so that none is rounded to be compared
fn whole(v: &Value) -> Option<String> {
    match v {
        Value::Bool(b) => Some(u8::from(*b).to_string()),
        Value::Int(_) => Some(py_str(v)),
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            // -0.0 is 0
            Some(format!("{:.0}", x + 0.0))
        }
        _ => None,
    }
}

fn limits(d: &Desk, c: &Call<'_>) -> checks::Limits {
    checks::Limits {
        today: c.day_in(c.zone),
        phone: d.edition == Edition::Phone,
        ceiling: d.given().attach_ceiling_mb.max(1),
    }
}

fn checked(key: &str, v: &Value, limits: &checks::Limits) -> Result<Value, Said> {
    match checks::clean(key, v, limits) {
        Some(Ok(value)) => Ok(value),
        Some(Err(words)) => Err(Said::new(Kind::Wrong, words)),
        None => Err(Said::new(
            Kind::Gone,
            format!("There's no setting called {key}."),
        )),
    }
}

/// The value `key` keeps for the value sent, or the words it is refused in
pub fn check(key: &str, v: &Value, c: &Ctx<'_>, given: &Given) -> Result<Value, Said> {
    let limits = checks::Limits {
        today: c.today,
        phone: c.edition == Edition::Phone,
        ceiling: given.attach_ceiling_mb.max(1),
    };
    checked(key, v, &limits)
}

// ------------------------------------------------------------ who

/// The person's id; None for a program
fn user(c: &Call<'_>) -> Option<UserId> {
    match c.by {
        By::Person { user, .. } => Some(user),
        _ => None,
    }
}

/// The person's role on the profile and whether they are an admin
fn standing(
    d: &Desk,
    c: &Call<'_>,
    r: &Read<'_>,
    p: ProfileId,
) -> Result<(Option<Role>, bool), ActionError> {
    Ok(match user(c) {
        Some(user) if d.edition == Edition::Server => (role_of(r, user, p)?, is_admin(r, user)?),
        _ => (Some(Role::Owner), true),
    })
}

type Standing = (Option<Role>, bool);

/// The one look taken before anything is said of a key: who asks is settled first. A profile's page is also told the
/// role; None where `whose` is no profile
fn first_look(d: &Desk, c: &Call<'_>, whose: Whose) -> Result<Option<Standing>, ActionError> {
    let need = match whose {
        Whose::Profile(profile) => {
            let found = d.see(c, profile, Role::Viewer, |r| standing(d, c, r, profile))?;
            return Ok(Some(found));
        }
        Whose::Install => Need::Admin,
        Whose::Person(user) => Need::Own(user),
    };
    d.store().read(|r| gate::allowed(d, c, r, need))?;
    Ok(None)
}

/// The setting `key` names, where it is changed through `whose` by who asks
fn through(
    whose: Whose,
    stood: Option<Standing>,
    key: &str,
) -> Result<&'static Setting, ActionError> {
    if whose == Whose::Install {
        let setting = known(key)?;
        if setting.scope != Scope::Install {
            return Err(not_through(whose));
        }
        elsewhere(setting)?;
        return Ok(setting);
    }
    let setting = whole_value(key)?;
    match (stood, setting.scope) {
        (None, Scope::Profile | Scope::Install) => Err(not_through(whose)),
        (Some((role, admin)), Scope::Install) => {
            may_change(setting, role, admin)?;
            elsewhere(setting)?;
            Ok(setting)
        }
        _ => Ok(setting),
    }
}

/// `may_change`, in the words a profile's page is refused in
fn may_change(setting: &Setting, role: Option<Role>, admin: bool) -> Result<(), ActionError> {
    let (may, words) = match setting.scope {
        Scope::Profile => (
            matches!(role, Some(Role::Owner | Role::Editor)),
            "Only the profile's owners and editors can change this.",
        ),
        Scope::Person => (role.is_some(), "You can't change this."),
        Scope::Install => (admin, "Only an admin can change this."),
    };
    may.then_some(()).ok_or_else(|| forbidden(words))
}

// ------------------------------------------------------------ what is saved and in force

/// The layers a setting is read through, narrowest last: the install's, then a profile's and a person's where asked
fn layers(
    d: &Desk,
    r: &Read<'_>,
    profile: Option<ProfileId>,
    person: Option<UserId>,
) -> Result<[Layer; 3], ActionError> {
    let of = |whose: Option<Whose>| match whose {
        Some(whose) => layer(d, r, whose),
        None => Ok(Layer::default()),
    };
    let mut install = layer(d, r, Whose::Install)?;
    held::recall_origins(d, &mut install);
    Ok([
        install,
        of(profile.map(Whose::Profile))?,
        of(person.map(Whose::Person))?,
    ])
}

/// The value in force, from the narrowest layer out; None where one that can't be read comes before a value
fn in_force(setting: &Setting, layers: &[Layer; 3], given: &Given) -> Option<Value> {
    // one of the server's environment, whose saved values are left out
    if setting.variable && given.saved_ignored {
        return Some(held::default_of(setting, given));
    }
    for layer in layers.iter().rev() {
        if let Some(value) = layer.values.get(setting.key) {
            return Some(value.clone());
        }
        if layer.hides(setting) {
            return None;
        }
    }
    Some(held::default_of(setting, given))
}

// ------------------------------------------------------------ the spellings since charted as another

/// `value` of one setting read with the lab names joined since, or None where it names no such spelling
fn joined(
    d: &Desk,
    c: &Call<'_>,
    w: &Write<'_>,
    p: ProfileId,
    key: &str,
    value: &Value,
) -> Result<Vec<(String, String)>, ActionError> {
    let Some(settings) = as_settings(d.edition, [(key, value)]) else {
        return Ok(Vec::new());
    };
    if !labs::names_learned(&settings, &d.ctx(c).shelf.labs) {
        return Ok(Vec::new());
    }
    let opened = d.within(w, c, p, Mode::Shown)?;
    Ok(opened.map_or_else(Vec::new, |o| o.records.joined_names().to_vec()))
}

/// The records' settings with these values among the defaults
fn as_settings<'a>(
    edition: Edition,
    values: impl IntoIterator<Item = (&'a str, &'a Value)>,
) -> Option<Settings> {
    let mut out = Settings::resolve(&Rows::default(), None, None, edition);
    for (key, value) in values {
        out = out.with(key, value.clone())?;
    }
    Some(out)
}

/// `carried_one`: the value as the pages read it
fn carried_one(edition: Edition, key: &str, value: &Value, joined: &[(String, String)]) -> Value {
    let read = as_settings(edition, [(key, value)]).map(|s| labs::carried(s, joined));
    let read = read.and_then(|s| s.get(key).cloned());
    read.unwrap_or_else(|| value.clone())
}

/// `settled`: the value to save for one of [`CARRIED`] changed from a page, as the lab's own, without what is under
/// the names now charted as it. `as_read`: made from the value as the pages read it
fn settled(
    edition: Edition,
    key: &str,
    value: Value,
    as_read: bool,
    joined: &[(String, String)],
) -> Value {
    if joined.is_empty() {
        return value;
    }
    let value = match as_read {
        true => value,
        false => carried_one(edition, key, &value, joined),
    };
    let old = |name: &Value| matches!(name, Value::Str(n) if joined.iter().any(|(o, _)| o == n));
    let without = |list: &Value| match list {
        Value::Array(items) => Value::Array(items.iter().filter(|x| !old(x)).cloned().collect()),
        other => other.clone(),
    };
    match (key, &value) {
        ("labNicknames", Value::Object(names)) => {
            let kept = names
                .iter()
                .filter(|(n, _)| !joined.iter().any(|(o, _)| o == n.as_str()));
            Value::Object(
                kept.map(|(n, v)| (n.as_str().to_owned(), v.clone()))
                    .collect(),
            )
        }
        ("overview.keyLabs" | "trends.defaultLabs", list) => without(list),
        ("trends.views", Value::Array(views)) => {
            let views = views.iter().map(|view| match view {
                Value::Object(view) => {
                    let mut view = view.clone();
                    if let Some(labs) = view.get("labs").map(without) {
                        view.insert("labs".to_owned(), labs);
                    }
                    Value::Object(view)
                }
                other => other.clone(),
            });
            Value::Array(views.collect())
        }
        ("ranges.overrides", Value::Array(rows)) => {
            use records::calc::ranges::norm_name;
            let olds: Vec<String> = joined.iter().map(|(o, _)| norm_name(o)).collect();
            let kept = rows.iter().filter(|row| match row {
                Value::Object(row) => match row.get("lab") {
                    Some(Value::Str(lab)) => !olds.contains(&norm_name(lab)),
                    _ => true,
                },
                _ => true,
            });
            Value::Array(kept.cloned().collect())
        }
        _ => value,
    }
}

// ------------------------------------------------------------ writing

/// Whether the owner's rows may be written over at this key: none may where what is there can't be told
fn readable(
    d: &Desk,
    w: &Write<'_>,
    whose: Whose,
    setting: &Setting,
) -> Result<Layer, ActionError> {
    let layer = layer(d, w, whose)?;
    match layer.hides(setting) {
        true => Err(ActionError::Unreadable),
        false => Ok(layer),
    }
}

/// Whether the value is one the documents' catalogue takes: the marks of a profile's key documents
fn marks(setting: &Setting, value: &Value) -> bool {
    setting.key == KEY_DOCS && matches!(value, Value::Object(marks) if !marks.is_empty())
}

/// Writes a checked value, and what is done with it
fn put(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    whose: Whose,
    setting: &Setting,
    value: &Value,
    by: Option<UserId>,
) -> Result<(), ActionError> {
    let text = written(value);
    let saved = match setting.private {
        true => rows_of::Value::Sealed(&text),
        false => rows_of::Value::Plain(&text),
    };
    // an install's row that was left sealed is replaced, as no sealed row is saved again in the clear
    if whose == Whose::Install && layer(d, w, whose)?.sealed.contains(setting.key) {
        rows_of::clear_install(w, setting.key)?;
    }
    let set = rows_of::Set {
        key: setting.key,
        value: saved,
        changed: c.seconds(),
        changed_by: by.map(|user| user.0),
    };
    match whose {
        Whose::Install => rows_of::set_install(w, &set)?,
        Whose::Profile(profile) => rows_of::set_profile(w, profile, &set)?,
        Whose::Person(user) => rows_of::set_user(w, user, &set)?,
    }
    wrote(d, w, whose, setting)?;
    match whose {
        Whose::Profile(profile) if marks(setting, value) => move_marks(d, w, c, profile),
        _ => Ok(()),
    }
}

/// The marks of key documents that are saved as the setting made rows of the documents' catalogue, and the setting
/// emptied: as they are saved, and of a setting that held them before. Marks that can't be read stay where they are, and
/// on a server end the write
pub(crate) fn move_marks(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    profile: ProfileId,
) -> Result<(), ActionError> {
    let (whose, setting) = (Whose::Profile(profile), known(KEY_DOCS)?);
    let saved = layer(d, w, whose)?;
    if d.edition == Edition::Server && saved.hides(setting) {
        return Err(ActionError::Unreadable);
    }
    match saved.values.get(setting.key) {
        Some(Value::Object(marks)) if !marks.is_empty() => {
            catalogue::keep_marks(d, w, c, profile, marks)?;
            put(d, w, c, whose, setting, &Value::Object(Object::new()), None)
        }
        _ => Ok(()),
    }
}

/// Removes the owner's row, and says whether there was one
fn clear(d: &Desk, w: &Write<'_>, whose: Whose, setting: &Setting) -> Result<bool, ActionError> {
    let cleared = match whose {
        Whose::Install => rows_of::clear_install(w, setting.key)?,
        Whose::Profile(profile) => rows_of::clear_profile(w, profile, setting.key)?,
        Whose::Person(user) => rows_of::clear_user(w, user, setting.key)?,
    };
    if cleared {
        wrote(d, w, whose, setting)?;
    }
    Ok(cleared)
}

fn wrote(d: &Desk, w: &Write<'_>, whose: Whose, setting: &Setting) -> Result<(), ActionError> {
    // the records carry a document's marks
    if let (Whose::Profile(profile), KEY_DOCS) = (whose, setting.key)
        && let Some(rev) = profiles::records_rev(w, profile)?
    {
        let next = profiles::Change::RecordsRev(rev.saturating_add(1));
        profiles::update(w, profile, &[next])?;
    }
    tell(d, w, Heard::SettingsChanged(whose));
    Ok(())
}

/// What is kept of records made with the settings before is dropped, once the change is saved
fn forget(d: &Desk, whose: Whose, keys: &[&str]) {
    if keys.contains(&"dates.timeZone") {
        d.forget_all();
    } else if let Whose::Profile(profile) = whose {
        d.forget(profile);
    }
}

/// Where a setting changed through `whose` is saved; None where it isn't changed that way
fn owner(whose: Whose, setting: &Setting, person: Option<UserId>) -> Option<Whose> {
    match (whose, setting.scope) {
        (Whose::Profile(_), Scope::Profile) => Some(whose),
        (Whose::Profile(_), Scope::Person) => person.map(Whose::Person),
        (Whose::Profile(_) | Whose::Install, Scope::Install) => Some(Whose::Install),
        (Whose::Person(_), Scope::Person) => Some(whose),
        _ => None,
    }
}

/// Why a setting isn't changed through `whose`
fn not_through(whose: Whose) -> ActionError {
    match whose {
        Whose::Install => gone("That setting isn't one of the server's."),
        _ => gone("That setting belongs to a profile."),
    }
}

/// The log line of a change, in the words of the scope it was made at; `more` follows the setting and its name
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    at: Whose,
    detail: Vec<(&str, Value)>,
) -> Result<(), ActionError> {
    let detail = detail.into_iter().map(|(k, v)| (k.to_owned(), v));
    let detail = Value::Object(detail.collect());
    let (profile, action) = match at {
        Whose::Profile(profile) => (Some(profile), Action::Settings),
        Whose::Person(_) => (None, Action::SettingsUser),
        Whose::Install => (None, Action::SettingsInstall),
    };
    gate::log(d, w, c, profile, action, &detail)
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn named(setting: &Setting) -> Vec<(&'static str, Value)> {
    vec![
        ("setting", string(setting.key)),
        ("label", string(&setting.label)),
    ]
}

/// What an install setting holds: its saved value, else what is in force where there is none
fn held_value(layer: &Layer, setting: &Setting, given: &Given) -> Value {
    let saved = layer.values.get(setting.key).cloned();
    saved.unwrap_or_else(|| held::default_of(setting, given))
}

/// What a reset logs an install setting as having held: null where its row doesn't read back and nothing but the
/// default stands in for it
fn reset_from(layer: &Layer, setting: &Setting, given: &Given) -> Value {
    match layer.unstood.contains(setting.key) {
        true => Value::Null,
        false => held_value(layer, setting, given),
    }
}

/// One setting's change, asked of who may and saved with its line
struct One<'a> {
    setting: &'static Setting,
    /// None: back to what is under it
    value: Option<&'a Value>,
    was: Was<'a>,
}

/// Whether the value saved is the one the change was made from; gives back the one read
fn unchanged(one: &One<'_>, now: &Value, shown: Option<&Value>) -> Result<Value, ActionError> {
    let Some(was) = one.was.was else {
        return Ok(now.clone());
    };
    for read in [Some(was), one.was.was_before].into_iter().flatten() {
        if same(read, now) || shown.is_some_and(|shown| same(read, shown)) {
            return Ok(read.clone());
        }
    }
    let words = format!(
        "“{}” was changed since this page read it, in another tab or by someone else. It's shown as it is now: make \
         your change again.",
        one.setting.label
    );
    Err(Said::new(Kind::Conflict, words).into())
}

/// Saves one change inside the act; gives back what the owner's row now holds, None where nothing was done
fn apply(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    through: Whose,
    one: &One<'_>,
) -> Result<Option<Value>, ActionError> {
    let setting = one.setting;
    let at = owner(through, setting, user(c)).ok_or_else(|| not_through(through))?;
    let given = d.given();
    let Some(sent) = one.value else {
        let had = layer(d, w, at)?;
        // one kept by profile is reset only while it can't be read, as it was found before the write
        if setting.by_profile && !had.unread.contains(setting.key) {
            return Err(gone(OWN_PAGE));
        }
        if !clear(d, w, at, setting)? {
            return Ok(None);
        }
        let mut detail = named(setting);
        if at == Whose::Install {
            detail.push(("from", reset_from(&had, setting, &given)));
            detail.push(("to", held::default_of(setting, &given)));
        }
        detail.push(("reset", Value::Bool(true)));
        log(d, w, c, at, detail)?;
        return Ok(Some(Value::Null));
    };
    let limits = limits(d, c);
    if at == Whose::Install {
        let value = checked(setting.key, sent, &limits)?;
        // the install's own are written over where they don't read back
        let mut had = layer(d, w, at)?;
        let now = held_value(&had, setting, &given);
        // nothing to do where it holds that one already, and its row reads back
        if same(&value, &now) && !had.unread.contains(setting.key) {
            return Ok(None);
        }
        held::recall_origins(d, &mut had);
        let shown = in_force(setting, &[had, Layer::default(), Layer::default()], &given);
        unchanged(one, shown.as_ref().unwrap_or(&now), None)?;
        put(d, w, c, at, setting, &value, user(c))?;
        let mut detail = named(setting);
        detail.push(("from", now));
        detail.push(("to", value.clone()));
        log(d, w, c, at, detail)?;
        return Ok(Some(value));
    }
    readable(d, w, at, setting)?;
    let profile = match through {
        Whose::Profile(profile) => Some(profile),
        _ => None,
    };
    let carried = profile.filter(|_| CARRIED.contains(&setting.key));
    let mut value = sent.clone();
    if one.was.was.is_some() || carried.is_some() {
        let person = match at {
            Whose::Person(user) => Some(user),
            _ => user(c),
        };
        let layers = layers(d, w, profile, person)?;
        let now = in_force(setting, &layers, &given);
        // without a "was" nothing is derived from what is there
        let now = match (now, one.was.was) {
            (Some(now), _) => now,
            (None, None) => Value::Null,
            (None, Some(_)) => return Err(ActionError::Unreadable),
        };
        match carried {
            Some(profile) => {
                let mut pairs = joined(d, c, w, profile, setting.key, &now)?;
                if pairs.is_empty() {
                    pairs = joined(d, c, w, profile, setting.key, &value)?;
                }
                let shown = carried_one(d.edition, setting.key, &now, &pairs);
                let read = unchanged(one, &now, Some(&shown))?;
                // made from the value as read or as stored: saved as the lab's own either way
                let as_read = one.was.was.is_some() && same(&read, &shown) && !same(&shown, &now);
                value = settled(d.edition, setting.key, value, as_read, &pairs);
            }
            None => {
                unchanged(one, &now, None)?;
            }
        }
    }
    let value = checked(setting.key, &value, &limits)?;
    put(d, w, c, at, setting, &value, user(c))?;
    log(d, w, c, at, named(setting))?;
    // marks are in the catalogue by now, and the setting holds none
    Ok(Some(match marks(setting, &value) {
        true => Value::Object(Object::new()),
        false => value,
    }))
}

/// Asks who may of every change, then makes them all in one write
fn changes(
    d: &Desk,
    c: &Call<'_>,
    through: Whose,
    stood: Option<Standing>,
    ones: &[One<'_>],
) -> Result<Done<Object>, ActionError> {
    let installs = ones.iter().any(|one| one.setting.scope == Scope::Install);
    let need = match through {
        Whose::Install => Need::Admin,
        Whose::Person(user) => Need::Own(user),
        Whose::Profile(profile) => {
            let (role, admin) = stood.ok_or(Denied::NoProfile)?;
            for one in ones {
                may_change(one.setting, role, admin)?;
            }
            let edits = ones.iter().any(|one| one.setting.scope == Scope::Profile);
            let role = if edits { Role::Editor } else { Role::Viewer };
            Need::Role(profile, role)
        }
    };
    let done = gate::act(d, c, need, |w| {
        if installs {
            gate::allowed(d, c, w, Need::Admin)?;
        }
        let mut out = Object::new();
        for one in ones {
            if let Some(value) = apply(d, w, c, through, one)? {
                out.insert(one.setting.key.to_owned(), value);
            }
        }
        Ok(out)
    })?;
    if done.changed {
        let keys: Vec<&str> = done.value.keys().map(|k| k.as_str()).collect();
        forget(d, through, &keys);
    }
    Ok(done)
}

/// The settings `sent` names, nested by the keys' dots
fn flattened<'a>(
    prefix: &str,
    sent: &'a Object,
    out: &mut Vec<(&'static Setting, &'a Value)>,
) -> Result<(), ActionError> {
    for (name, value) in sent.iter() {
        let key = format!("{prefix}{}", name.as_str());
        let group = format!("{key}.");
        match (registry::get(&key), value) {
            (Some(setting), value) => out.push((setting, value)),
            (None, Value::Object(inner))
                if registry::all().iter().any(|s| s.key.starts_with(&group)) =>
            {
                flattened(&group, inner, out)?;
            }
            _ => return Err(gone(format!("There's no setting called {key}."))),
        }
    }
    Ok(())
}

/// Several settings at once, `sent` nested as the page sends them; null removes what is saved. Gives back what each
/// changed one now holds, by its key, null for one removed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    whose: Whose,
    sent: &Object,
) -> Result<Done<Object>, ActionError> {
    let stood = first_look(d, c, whose)?;
    let mut named = Vec::new();
    flattened("", sent, &mut named)?;
    // in the registry's order, whatever the order sent
    let order = |key: &str| registry::all().iter().position(|s| s.key == key);
    named.sort_by_key(|(setting, _)| order(setting.key));
    let mut ones = Vec::new();
    for (setting, value) in named {
        let setting = through(whose, stood, setting.key)?;
        ones.push(One {
            setting,
            value: Some(value).filter(|v| **v != Value::Null),
            was: Was::default(),
        });
    }
    changes(d, c, whose, stood, &ones)
}

/// One setting. Through a profile, a setting of the person's own or of the install's is changed too
pub fn set(
    d: &Desk,
    c: &Call<'_>,
    whose: Whose,
    key: &str,
    value: &Value,
    was: Was<'_>,
) -> Result<Done<Object>, ActionError> {
    let stood = first_look(d, c, whose)?;
    let setting = through(whose, stood, key)?;
    let one = One {
        setting,
        value: Some(value),
        was,
    };
    changes(d, c, whose, stood, &[one])
}

/// A person's own setting as their browser has it, saved only where they have none, and not logged
pub fn set_if_unset(
    d: &Desk,
    c: &Call<'_>,
    key: &str,
    value: &Value,
) -> Result<Done<bool>, ActionError> {
    let setting = whole_value(key)?;
    if setting.scope != Scope::Person {
        return Err(gone("That setting belongs to a profile."));
    }
    let person = user(c).ok_or(Denied::NoProfile)?;
    gate::act(d, c, Need::Own(person), |w| {
        // checked all the same
        let value = checked(key, value, &limits(d, c))?;
        let whose = Whose::Person(person);
        if layer(d, w, whose)?.has(key) {
            return Ok(false);
        }
        readable(d, w, whose, setting)?;
        put(d, w, c, whose, setting, &value, Some(person))?;
        Ok(true)
    })
    .inspect(|done| {
        if done.value {
            forget(d, Whose::Person(person), &[key]);
        }
    })
}

/// A setting kept by profile is reset here only where the person's own row of it can't be read
fn unread_of_own(
    d: &Desk,
    c: &Call<'_>,
    whose: Whose,
    setting: &'static Setting,
) -> Result<&'static Setting, ActionError> {
    let person = match whose {
        Whose::Person(user) => user,
        _ => user(c).ok_or(Denied::NoProfile)?,
    };
    d.store().read(|r| {
        gate::allowed(d, c, r, Need::Own(person))?;
        match layer(d, r, Whose::Person(person))?
            .unread
            .contains(setting.key)
        {
            true => Ok(setting),
            false => Err(gone(OWN_PAGE)),
        }
    })
}

/// Removes what is saved of `keys`; gives back those that had a value
pub fn reset(
    d: &Desk,
    c: &Call<'_>,
    whose: Whose,
    keys: &[&str],
) -> Result<Done<Vec<String>>, ActionError> {
    let stood = first_look(d, c, whose)?;
    let mut ones = Vec::new();
    for key in keys {
        let setting = known(key)?;
        let setting = match setting.by_profile && whose != Whose::Install {
            true => unread_of_own(d, c, whose, setting)?,
            false => through(whose, stood, key)?,
        };
        ones.push(One {
            setting,
            value: None,
            was: Was::default(),
        });
    }
    let done = changes(d, c, whose, stood, &ones)?;
    Ok(Done {
        value: done.value.keys().map(|k| k.as_str().to_owned()).collect(),
        rev: done.rev,
        changed: done.changed,
        hook_failed: done.hook_failed,
    })
}

/// The settings of `wanted` the owner has a row of, which are removed, in the order the rows were made
fn cleared(
    d: &Desk,
    w: &Write<'_>,
    whose: Whose,
    wanted: &[&'static Setting],
) -> Result<Vec<&'static Setting>, ActionError> {
    let rows = match whose {
        Whose::Install => rows_of::keyed_of_install(w)?,
        Whose::Profile(profile) => rows_of::keyed_of_profile(w, profile)?,
        Whose::Person(user) => rows_of::keyed_of_user(w, user)?,
    };
    let mut out = Vec::new();
    for key in rows.into_iter().filter_map(|(key, _)| key) {
        if let Some(setting) = wanted.iter().find(|s| s.key == key)
            && clear(d, w, whose, setting)?
        {
            out.push(*setting);
        }
    }
    Ok(out)
}

/// Removes the owner's rows whose setting can't be told, and says how many
fn clear_unnamed(d: &Desk, w: &Write<'_>, whose: Whose) -> Result<usize, ActionError> {
    let cleared = match whose {
        Whose::Install => rows_of::clear_unnamed_install(w)?,
        Whose::Profile(profile) => rows_of::clear_unnamed_profile(w, profile)?,
        Whose::Person(user) => rows_of::clear_unnamed_user(w, user)?,
    };
    if cleared > 0 {
        tell(d, w, Heard::SettingsChanged(whose));
    }
    Ok(cleared)
}

/// The line of a section's reset: `unnamed` counts the rows removed whose setting can't be told
fn section_line(
    section: (&str, &str),
    gone: &[&Setting],
    unnamed: usize,
) -> Vec<(&'static str, Value)> {
    let mut detail = vec![
        ("section", string(section.0)),
        ("label", string(section.1)),
        ("settings", listed(gone)),
    ];
    if let Ok(unnamed) = i64::try_from(unnamed)
        && unnamed > 0
    {
        detail.push(("unnamed", Value::Int(Int::Small(unnamed))));
    }
    detail.push(("reset", Value::Bool(true)));
    detail
}

fn names(settings: &[&Setting]) -> Vec<String> {
    settings.iter().map(|s| s.key.to_owned()).collect()
}

fn listed(settings: &[&Setting]) -> Value {
    Value::Array(settings.iter().map(|s| string(s.key)).collect())
}

/// The install's settings of a section back to their defaults, with one line saying what each held
fn reset_install(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    section: (&str, &str),
    wanted: &[&'static Setting],
) -> Result<(Vec<String>, usize), ActionError> {
    let had = layer(d, w, Whose::Install)?;
    let gone = cleared(d, w, Whose::Install, wanted)?;
    let unnamed = clear_unnamed(d, w, Whose::Install)?;
    if gone.is_empty() && unnamed == 0 {
        return Ok((Vec::new(), 0));
    }
    let given = d.given();
    let changes = wanted
        .iter()
        .filter(|s| gone.iter().any(|g| g.key == s.key));
    let changes = changes.map(|s| {
        let mut one = named(s);
        one.push(("from", reset_from(&had, s, &given)));
        one.push(("to", held::default_of(s, &given)));
        let one = one.into_iter().map(|(k, v)| (k.to_owned(), v));
        Value::Object(one.collect())
    });
    let mut detail = section_line(section, &gone, unnamed);
    detail.push(("changes", Value::Array(changes.collect())));
    log(d, w, c, Whose::Install, detail)?;
    Ok((names(&gone), unnamed))
}

/// Every setting of a section that the person may change
pub fn reset_section(
    d: &Desk,
    c: &Call<'_>,
    whose: Whose,
    section: &str,
) -> Result<Done<Section>, ActionError> {
    let stood = first_look(d, c, whose)?;
    let title = registry::title(section).ok_or_else(|| gone(NO_SECTION))?;
    let mine: Vec<&'static Setting> = registry::all()
        .iter()
        .filter(|s| s.section == section && !s.by_profile)
        .filter(|s| match whose {
            Whose::Profile(_) => true,
            Whose::Person(_) => s.scope == Scope::Person,
            Whose::Install => s.scope == Scope::Install,
        })
        .collect();
    if mine.is_empty() {
        return Err(gone(NO_SECTION));
    }
    let may = |s: &Setting| stood.is_none_or(|(role, admin)| may_change(s, role, admin).is_ok());
    let (allowed, kept): (Vec<&Setting>, Vec<&Setting>) = mine.into_iter().partition(|s| may(s));
    if allowed.is_empty() {
        return Err(forbidden("You can't change the settings in this section."));
    }
    let of = |scope| {
        let of = allowed.iter().copied().filter(|s| s.scope == scope);
        of.collect::<Vec<_>>()
    };
    let (installs, profile_s, person_s) =
        (of(Scope::Install), of(Scope::Profile), of(Scope::Person));
    for setting in &installs {
        elsewhere(setting)?;
    }
    let need = match whose {
        Whose::Install => Need::Admin,
        Whose::Person(user) => Need::Own(user),
        Whose::Profile(profile) if profile_s.is_empty() => Need::Role(profile, Role::Viewer),
        Whose::Profile(profile) => Need::Role(profile, Role::Editor),
    };
    let done = gate::act(d, c, need, |w| {
        let (mut reset, mut unnamed) = (Vec::new(), 0);
        if !installs.is_empty() {
            gate::allowed(d, c, w, Need::Admin)?;
            (reset, unnamed) = reset_install(d, w, c, (section, title), &installs)?;
        }
        for wanted in [&profile_s, &person_s] {
            let Some(first) = wanted.first() else {
                continue;
            };
            let at = owner(whose, first, user(c)).ok_or(Denied::NoProfile)?;
            let gone = cleared(d, w, at, wanted)?;
            let unread = clear_unnamed(d, w, at)?;
            if !gone.is_empty() || unread > 0 {
                let detail = section_line((section, title), &gone, unread);
                log(d, w, c, at, detail)?;
                reset.extend(names(&gone));
                unnamed += unread;
            }
        }
        Ok(Section {
            unnamed,
            reset,
            kept: names(&kept),
        })
    })?;
    if done.changed {
        // one whose setting can't be told may have been a time zone
        match done.value.unnamed {
            0 => {
                let keys: Vec<&str> = done.value.reset.iter().map(String::as_str).collect();
                forget(d, whose, &keys);
            }
            _ => d.forget_all(),
        }
    }
    Ok(done)
}

/// One name of a list of names, shown as `to`, or as itself again; gives back the list saved
pub fn rename(
    d: &Desk,
    c: &Call<'_>,
    profile: ProfileId,
    key: &str,
    name: &str,
    to: &Value,
) -> Result<Done<Object>, ActionError> {
    let (role, admin) = d.see(c, profile, Role::Viewer, |r| standing(d, c, r, profile))?;
    let setting = whole_value(key)?;
    may_change(setting, role, admin)?;
    if !matches!(key, "labNicknames" | "sources") {
        return Err(wrong(format!("{} isn't a list of names.", setting.label)));
    }
    let name = checks::text_of(&string(name), "The name", 120).map_err(wrong)?;
    let to = match to {
        Value::Str(to) => join_words(strip(to)),
        _ => String::new(),
    };
    let done = gate::act(d, c, Need::Role(profile, Role::Editor), |w| {
        let at = Whose::Profile(profile);
        readable(d, w, at, setting)?;
        let layers = layers(d, w, Some(profile), user(c))?;
        let have = in_force(setting, &layers, &d.given()).ok_or(ActionError::Unreadable)?;
        let mut pairs = Vec::new();
        if key == "labNicknames" {
            pairs = joined(d, c, w, profile, key, &have)?;
        }
        // a name carried over to its lab is the lab's own from now on
        let have = match settled(d.edition, key, have, false, &pairs) {
            Value::Object(have) => have,
            _ => Object::new(),
        };
        let own = !to.is_empty() && to != name;
        let recorded = !to.is_empty()
            && key == "labNicknames"
            && shown::sanguity(&name, &d.ctx(c).shelf.labs).is_some();
        let kept = match (own, recorded) {
            (true, _) => Some(to.clone()),
            (false, true) => Some(name.clone()),
            (false, false) => None,
        };
        let mut out = Object::new();
        for (k, v) in have.iter() {
            if k.as_str() != name || kept.is_some() {
                out.insert(k.as_str().to_owned(), v.clone());
            }
        }
        if let Some(kept) = kept {
            out.insert(name.clone(), Value::Str(kept));
        }
        let value = checked(key, &Value::Object(out), &limits(d, c))?;
        put(d, w, c, at, setting, &value, user(c))?;
        log(d, w, c, at, named(setting))?;
        Ok(match value {
            Value::Object(saved) => saved,
            _ => Object::new(),
        })
    })?;
    forget(d, Whose::Profile(profile), &[key]);
    Ok(done)
}

/// In the caller's own transaction, with no role asked and no line logged. `whose` is the setting's own scope, or the
/// install's for one of the defaults for new people; the call's person is saved as who changed it. A time zone saved so
/// is the caller's to drop the kept records for
pub fn put_in(
    d: &Desk,
    w: &Write<'_>,
    whose: Whose,
    key: &str,
    v: &Value,
    c: &Call<'_>,
) -> Result<(), ActionError> {
    let setting = known(key)?;
    let fits = match whose {
        Whose::Install => setting.scope == Scope::Install || NEW_PEOPLE.contains(&key),
        Whose::Profile(_) => setting.scope == Scope::Profile,
        Whose::Person(_) => setting.scope == Scope::Person,
    };
    if !fits {
        return Err(not_through(whose));
    }
    let value = checked(key, v, &limits(d, c))?;
    // the install's rows are written over where they don't read back
    if whose != Whose::Install {
        readable(d, w, whose, setting)?;
    }
    put(d, w, c, whose, setting, &value, user(c))
}

// ------------------------------------------------------------ the install's own

/// The install's own settings as the server enforces them: each saved value, or what takes its place where it doesn't
/// read back. Where they can't be read at all: the ones last read, and with none, the strictest. With saved values
/// left out, the rows are read and what is said of them is the same, and the values are the defaults
pub fn install_in_force(d: &Desk) -> InForce {
    enforced(d, d.store().read(|r| layer(d, r, Whose::Install)))
}

/// [`install_in_force`] of the saved values as a read of them came out
fn enforced(d: &Desk, read: Result<Layer, ActionError>) -> InForce {
    let given = d.given();
    let own = || {
        let own = registry::all().iter();
        own.filter(|s| s.scope == Scope::Install && !s.private)
    };
    let defaults = || own().map(|s| (s.key, held::default_of(s, &given)));
    let mut out = match read {
        Ok(mut saved) => {
            held::remember_origins(d, &saved);
            let origins_unread = held::recall_origins(d, &mut saved);
            let mut values: BTreeMap<_, _> = defaults().collect();
            for setting in own() {
                if let Some(value) = saved.values.remove(setting.key) {
                    values.insert(setting.key, value);
                }
            }
            let read = InForce {
                values,
                unread: saved.said,
                origins_unread,
                unreadable: false,
                unnamed: saved.unnamed,
                older: false,
            };
            d.last_read(|last| last.in_force = Some(read.clone()));
            read
        }
        Err(_) => d
            .last_read(|last| last.in_force.clone())
            .map(|read| InForce {
                older: true,
                ..read
            })
            .unwrap_or_else(|| {
                let mut values: BTreeMap<_, _> = defaults().collect();
                values.extend(held::strictest());
                InForce {
                    values,
                    origins_unread: true,
                    unreadable: true,
                    ..InForce::default()
                }
            }),
    };
    if given.saved_ignored {
        out.values = defaults().collect();
    }
    out
}

/// The value in force of one of the install's settings, as the write that asks it has it
pub(crate) fn install_value(d: &Desk, w: &Write<'_>, key: &str) -> Option<Value> {
    enforced(d, layer(d, w, Whose::Install)).values.remove(key)
}

/// A person's saved views of a profile's documents, by the profile's uid
const VIEWS: &str = "documents.views";

/// The saved views a row holds; None where they don't read
fn views_of(w: &Write<'_>, id: i64) -> Option<Object> {
    let row = rows_of::by_number(w, id).ok().flatten()?; // weakened: a row that doesn't read is left as it is
    let text = match &row.sealed {
        Some(sealed) => w.open(sealed).ok().map(|text| text.to_string()), // weakened: as above
        None => row.value,
    };
    match text.as_deref().and_then(held::read_value) {
        Some(Value::Object(views)) => Some(views),
        _ => None,
    }
}

/// Takes from every account's saved views those of a profile it has no access to any more, and the row where none are
/// left (`docviews.drop_without_access`). On a phone, whose one person has every profile, only those of `removed`, the
/// uid of one being deleted. Of two rows of an account's alike neither is taken for what was saved, and both go
pub(crate) fn drop_views(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    removed: Option<&str>,
) -> Result<(), ActionError> {
    let phone = d.edition == Edition::Phone;
    let Some(setting) = registry::get(VIEWS) else {
        return Ok(());
    };
    let members = access::member_uids(w)?;
    for (user, ids) in rows_of::of_each_user(w, VIEWS)? {
        let whose = Whose::Person(user);
        let on = members.get(&user);
        apart(w, &["settings"], "person's saved views", || {
            let [id] = ids.as_slice() else {
                for &id in &ids {
                    rows_of::remove_by_number(w, id)?;
                }
                wrote(d, w, whose, setting)?;
                w.after_commit(|| {
                    eprintln!("Sanguity: saved views kept twice for one person were removed.");
                });
                return Ok(());
            };
            let Some(have) = views_of(w, *id) else {
                return Ok(());
            };
            let kept: Object = have
                .iter()
                .filter(|(uid, _)| match phone {
                    true => removed != Some(uid.as_str()),
                    false => on.is_some_and(|on| on.contains(uid.as_str())),
                })
                .map(|(uid, views)| (uid.clone(), views.clone()))
                .collect();
            if kept.len() == have.len() {
                return Ok(());
            }
            if kept.is_empty() {
                rows_of::remove_by_number(w, *id)?;
            } else {
                let text = written(&Value::Object(kept));
                let set = rows_of::Set {
                    key: setting.key,
                    value: match setting.private {
                        true => rows_of::Value::Sealed(&text),
                        false => rows_of::Value::Plain(&text),
                    },
                    changed: c.seconds(),
                    changed_by: Some(user.0),
                };
                rows_of::change_by_number(w, *id, &set)?;
            }
            wrote(d, w, whose, setting)
        })?;
    }
    Ok(())
}

/// The values in force of what guards something, where the saved settings can't be read at all
pub fn strictest() -> BTreeMap<&'static str, Value> {
    held::strictest()
}

/// A default for new people (a time zone, a date format, the units): the install's own row of it; None, null or ""
/// takes it away
pub fn new_people_default(
    d: &Desk,
    c: &Call<'_>,
    key: &str,
    value: Option<&Value>,
) -> Result<Done<()>, ActionError> {
    first_look(d, c, Whose::Install)?;
    if !NEW_PEOPLE.contains(&key) {
        return Err(gone("That isn't one of the defaults for new people."));
    }
    let setting = known(key)?;
    let value = value.filter(|v| !matches!(v, Value::Null) && **v != string(""));
    let value = match value {
        Some(value) => Some(checked(key, value, &limits(d, c))?),
        None => None,
    };
    let at = Whose::Install;
    let done = gate::act(d, c, Need::Admin, |w| {
        let had = layer(d, w, at)?;
        let have = had.values.get(key);
        let nothing = match &value {
            Some(value) => have.is_some_and(|have| same(have, value)),
            None => !had.has(key),
        };
        if nothing {
            return Ok(());
        }
        match &value {
            Some(value) => put(d, w, c, at, setting, value, user(c))?,
            None => {
                clear(d, w, at, setting)?;
            }
        }
        let label = format!("{}, for new people", setting.label);
        let detail = vec![
            ("setting", string(setting.key)),
            ("label", string(&label)),
            ("from", have.cloned().unwrap_or(Value::Null)),
            ("to", value.clone().unwrap_or(Value::Null)),
        ];
        log(d, w, c, at, detail)
    })?;
    if done.changed {
        forget(d, at, &[key]);
    }
    Ok(done)
}

// ------------------------------------------------------------ for the documents

/// The whole of a person's setting that is kept by profile; `Unreadable` where it can't be told
pub(crate) fn whole_of(
    d: &Desk,
    r: &Read<'_>,
    person: UserId,
    key: &str,
) -> Result<Object, ActionError> {
    let saved = layer(d, r, Whose::Person(person))?;
    if saved.hides(known(key)?) {
        return Err(ActionError::Unreadable);
    }
    match saved.by_profile.get(key) {
        Some(Value::Object(whole)) => Ok(whole.clone()),
        Some(_) => Err(ActionError::Unreadable),
        None => Ok(Object::new()),
    }
}

/// [`put_in`] of nothing: the owner's row goes
pub(crate) fn clear_in(
    d: &Desk,
    w: &Write<'_>,
    whose: Whose,
    key: &str,
) -> Result<bool, ActionError> {
    clear(d, w, whose, known(key)?)
}

// ------------------------------------------------------------ for a person's details

/// The values of `keys` saved for the profile, each one's default where none is; `Unreadable` where one can't be told
pub(crate) fn of_profile(
    d: &Desk,
    r: &Read<'_>,
    profile: ProfileId,
    keys: &[&str],
) -> Result<Vec<Value>, ActionError> {
    let saved = layer(d, r, Whose::Profile(profile))?;
    let given = d.given();
    keys.iter()
        .map(|key| {
            let setting = known(key)?;
            if saved.hides(setting) {
                return Err(ActionError::Unreadable);
            }
            Ok(held_value(&saved, setting, &given))
        })
        .collect()
}

/// The values in force of `keys` for the person who asks, with no profile; None for one that can't be told
pub(crate) fn of_person(
    d: &Desk,
    c: &Call<'_>,
    r: &Read<'_>,
    keys: &[&str],
) -> Result<Vec<Option<Value>>, ActionError> {
    let layers = layers(d, r, None, user(c))?;
    let given = d.given();
    keys.iter()
        .map(|key| Ok(in_force(known(key)?, &layers, &given)))
        .collect()
}

/// Whether `value` is a time zone's name, as the setting takes one
pub(crate) fn is_zone(value: &Value) -> bool {
    checks::time_zone(value).is_ok()
}

/// Saves a checked value of the profile's with its line, which `how` adds what was done to
pub(crate) fn save_logged(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    profile: ProfileId,
    key: &str,
    value: &Value,
    how: Option<&str>,
) -> Result<(), ActionError> {
    let setting = known(key)?;
    let at = Whose::Profile(profile);
    put(d, w, c, at, setting, value, user(c))?;
    let mut detail = named(setting);
    if let Some(how) = how {
        detail.push(("change", string(how)));
    }
    log(d, w, c, at, detail)
}

pub(crate) fn agree(birth: &Value, heights: &Value, due: &Value) -> Result<(), String> {
    checks::agree(birth, heights, due)
}

pub(crate) fn typed_target(
    measure: &str,
    sent: &Value,
    today: pycompat::date::Date,
) -> Result<Value, String> {
    checks::typed_target(measure, sent, today)
}

// ------------------------------------------------------------ reading

/// Puts `value` under the key's dots
fn nest(out: &mut Object, key: &str, value: Value) {
    match key.split_once('.') {
        None => {
            out.insert(key.to_owned(), value);
        }
        Some((group, rest)) => {
            if !out.contains_key(group) {
                out.insert(group.to_owned(), Value::Object(Object::new()));
            }
            if let Some(Value::Object(inner)) = out.get_mut(group) {
                nest(inner, rest, value);
            }
        }
    }
}

/// Every setting's value for the person on a profile
pub fn merged(d: &Desk, c: &Call<'_>, profile: ProfileId) -> Result<Merged, ActionError> {
    let given = d.given();
    let person = user(c);
    let (values, unread) = d.see(c, profile, Role::Viewer, |r| {
        let (role, admin) = standing(d, c, r, profile)?;
        let layers = layers(d, r, Some(profile), person)?;
        let uid = profiles::get(r, profile)?.and_then(|row| row.uid);
        let (mut values, mut unread) = (Vec::new(), Vec::new());
        for setting in registry::all() {
            // the install's are an admin's to read, and the sync defaults everyone's
            let hidden = setting.scope == Scope::Install && setting.section != "sync" && !admin
                || setting.editors_only && role == Some(Role::Viewer);
            if hidden {
                continue;
            }
            let value = match setting.by_profile {
                // this account's part for this profile, and no other's
                true => {
                    let [_, _, own] = &layers;
                    let whole = own.by_profile.get(setting.key);
                    let part = match (whole, &uid) {
                        (Some(Value::Object(whole)), Some(uid)) => whole.get(uid).cloned(),
                        _ => None,
                    };
                    let part = part.filter(|p| matches!(p, Value::Array(_)));
                    (!own.hides(setting)).then(|| part.unwrap_or_else(|| Value::Array(Vec::new())))
                }
                false => in_force(setting, &layers, &given),
            };
            // one of the install's own that doesn't read back has a value in force, and is named all the same
            let [install, _, _] = &layers;
            if value.is_none() || install.said.contains_key(setting.key) {
                unread.push(setting.key.to_owned());
            }
            if let Some(value) = value {
                values.push((setting.key, value));
            }
        }
        Ok((values, unread))
    })?;
    let named = values.iter().filter(|(k, _)| CARRIED.contains(k));
    let mut carried = None;
    if let Some(settings) = as_settings(d.edition, named.map(|(k, v)| (*k, v)))
        && labs::names_learned(&settings, &d.ctx(c).shelf.labs)
        && let Some(records) = d.records(c, profile)?
    {
        carried = Some(labs::carried(settings, records.joined_names()));
    }
    let mut out = Object::new();
    for (key, value) in values {
        let carried = carried.as_ref().filter(|_| CARRIED.contains(&key));
        let value = carried.and_then(|s| s.get(key).cloned()).unwrap_or(value);
        nest(&mut out, key, value);
    }
    Ok(Merged {
        values: out,
        unread,
    })
}

/// The person's own settings
pub fn own(d: &Desk, c: &Call<'_>) -> Result<Merged, ActionError> {
    let person = user(c).ok_or(Denied::NoProfile)?;
    let given = d.given();
    d.store().read(|r| {
        gate::allowed(d, c, r, Need::Own(person))?;
        let layers = layers(d, r, None, Some(person))?;
        let mut out = Merged::default();
        let own = registry::all()
            .iter()
            .filter(|s| s.scope == Scope::Person && !s.by_profile);
        for setting in own {
            match in_force(setting, &layers, &given) {
                Some(value) => {
                    out.values.insert(setting.key.to_owned(), value);
                }
                None => out.unread.push(setting.key.to_owned()),
            }
        }
        Ok(out)
    })
}

#[cfg(test)]
#[path = "../tests/unit/settings.rs"]
mod tests;
