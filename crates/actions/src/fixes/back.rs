//! An export's corrections put back (0.4.2's `export._edit` and `export.restore`)

use std::collections::{BTreeSet, HashMap, HashSet};
use std::rc::Rc;

use pycompat::date::DateTime;
use pycompat::json::{Object, Value, py_str, truthy};
use pycompat::text::{decimal, first};
use records::Edition;
use records::base::identity::key_of;
use records::fixes::apply::MOVABLE;
use records::fixes::apply::shift::{result_shift, shifted};
use records::keys::marks::edit_target;
use records::snapshot::records::Event;
use records::snapshot::unread::Unread;
use store::rows::ProfileId;
use store::rows::records::{edits, newest_edit};
use store::sealed::Kept;
use store::tx::Write;

use super::put::held;
use super::{TITLE_MOST, array, int, text, value_of, was_a_med, was_of};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, later};
use crate::labs::{BY_MAX, Loaded, listed, object, stamp, within};
use crate::meds::list::{random, readable, wrong};

const RULE: &str = "kind_rule";
const ACTIONS: [&str; 8] = [
    "hide",
    "rename",
    "date",
    "not_stay",
    "merge",
    "kind",
    "result_day",
    RULE,
];
/// The characters of a key in an export, at most
const KEY_MAX: usize = 4000;

/// An entry a rule moved: its key, and what it was as it came in
type Moved = (String, Rc<Object>);

/// A correction of an export's, checked
struct One {
    action: &'static str,
    key: String,
    /// A merge's: the key of the one folded in
    other: Option<String>,
    value: Object,
    at: Option<i64>,
    by: Option<String>,
    /// A rule's: the entries it had moved that the export holds
    moved: Vec<Moved>,
}

/// An export's corrections, checked: this reads no rows
pub struct Brought(Vec<One>);

/// The text at `key`, of at most `most` characters, or why it isn't one
fn worded<'a>(
    value: Option<&'a Value>,
    most: usize,
    what: &str,
    empty: bool,
) -> Result<&'a str, String> {
    let held = match value {
        Some(Value::Str(held)) if empty && first(held, most) == held => Some(held.as_str()),
        value => within(value, most),
    };
    held.ok_or_else(|| format!("its {what} isn't text of at most {most} characters"))
}

fn movable(value: Option<&Value>) -> bool {
    matches!(value, Some(Value::Str(k)) if MOVABLE.contains(&k.as_str()))
}

/// Whether a text is a day, or one with a time to the minute or the second
fn is_time(value: Option<&Value>) -> bool {
    let Some(Value::Str(t)) = value else {
        return false;
    };
    let fits = |(at, c): (usize, char)| match at {
        4 | 7 => c == '-',
        10 => c == 'T',
        13 | 16 => c == ':',
        _ => decimal(c).is_some(),
    };
    matches!(t.chars().take(20).count(), 10 | 16 | 19)
        && t.chars().enumerate().all(fits)
        && DateTime::parse(t).is_some()
}

/// The events of an export by their keys, the first of each
type Keyed = HashMap<String, Rc<Object>>;

fn one(x: &Value, events: &Keyed) -> Result<One, String> {
    let no = |why: &str| Err(why.to_owned());
    let Some(x) = object(x) else {
        return no("it isn't an object");
    };
    let action = ACTIONS
        .into_iter()
        .find(|known| matches!(x.get("action"), Some(Value::Str(said)) if said == known));
    let Some(action) = action else {
        return no("it isn't a kind of correction Sanguity makes");
    };
    let key = worded(x.get("key"), KEY_MAX, "key", false)?.to_owned();
    let Some(mut value) = x.get("value").and_then(object).cloned() else {
        return no("it says nothing of what was changed");
    };
    // what a rename took along: rows of the install it was made on
    value.remove("moved");
    let other = match action {
        "merge" => Some(worded(x.get("other"), KEY_MAX, "other key", false)?.to_owned()),
        _ => None,
    };
    if other.as_ref() == Some(&key) {
        return no("it merges a record into itself");
    }
    match action {
        "rename" => {
            worded(value.get("title"), TITLE_MOST, "title", false)?;
        }
        "date" if !is_time(value.get("t")) => return no("its date isn't one"),
        "result_day" => {
            let (days, mins) = result_shift(&value).map_err(|why| why.0.to_owned())?;
            let was = value.get("was").and_then(object);
            let t = was.and_then(|was| was.get("t"));
            let t = t.map(|t| if truthy(t) { py_str(t) } else { String::new() });
            if t.and_then(|t| shifted(&t, days, mins)).is_none() {
                return no("it doesn't say when the result was");
            }
        }
        "kind" | RULE if !movable(value.get("k")) => {
            return no("it moves the record to a category Sanguity doesn't have");
        }
        _ => {}
    }
    if !matches!(
        value.get("was"),
        None | Some(Value::Null | Value::Object(_))
    ) {
        return no("what it changed can't be read");
    }
    let mut moved = Vec::new();
    if action == RULE {
        worded(value.get("source"), KEY_MAX, "source", false)?;
        worded(value.get("title"), TITLE_MOST, "title", true)?;
        if !movable(value.get("from")) {
            return no("it moves records from a category Sanguity doesn't have");
        }
        match x.get("moved") {
            None | Some(Value::Null) => {}
            Some(Value::Array(keys)) => {
                for key in keys {
                    let key = worded(Some(key), KEY_MAX, "entry's key", false)?;
                    let was = events.get(key);
                    moved.extend(was.map(|was| (key.to_owned(), Rc::clone(was))));
                }
            }
            Some(_) => return no("The export's moved isn't a list, so it can't be loaded"),
        }
    }
    let by = match x.get("by") {
        Some(Value::Str(by)) if !by.is_empty() => Some(first(by, BY_MAX).to_owned()),
        _ => None,
    };
    Ok(One {
        action,
        key,
        other,
        value,
        at: stamp(x.get("at")),
        by,
        moved,
    })
}

impl Brought {
    /// Refused whole where one of them can't be loaded, in the words that say which and why. `data`: an export's
    /// data.json
    pub fn read(data: &Value) -> Result<Brought, ActionError> {
        let all = listed(data, "edits")?;
        let rules = |x: &Value| {
            let action = object(x).and_then(|x| x.get("action"));
            matches!(action, Some(Value::Str(action)) if action == RULE)
        };
        let mut events = Keyed::new();
        // what an entry was is asked of those a rule moved alone
        if all.iter().any(rules) {
            let held = object(data).and_then(|data| data.get("events"));
            for event in array(held).iter().filter_map(object) {
                let event = Event::read(event.clone(), &mut Unread::default());
                let was = || Rc::new(was_of(&event));
                events.entry(key_of(&event)).or_insert_with(was);
            }
        }
        let mut out = Vec::with_capacity(all.len());
        for (n, x) in all.iter().enumerate() {
            let n = n + 1;
            out.push(one(x, &events).map_err(|why| {
                let why = why.trim_end_matches('.');
                wrong(format!(
                    "The export's correction {n} can't be loaded: {why}."
                ))
            })?);
        }
        Ok(Brought(out))
    }

    /// How many they are
    pub fn count(&self) -> usize {
        self.0.len()
    }
}

/// What the profile's corrections of one kind, of the records that share a key, say their records held
#[derive(Default)]
struct Here {
    /// Whether one of them doesn't say
    unsaid: bool,
    held: HashSet<String>,
}

/// The hashed key, the kind and the hashed other key
type Of = (String, &'static str, Option<String>);

/// A correction sent: its key, kind and other key, and what its record held
type Sent = (String, &'static str, Option<String>, Option<Vec<String>>);

/// Which of an export's corrections the profile has none like
struct New<'a> {
    d: &'a Desk,
    c: &'a Call<'a>,
    here: HashMap<Of, Here>,
    sent: HashSet<Sent>,
}

impl<'a> New<'a> {
    fn of(
        d: &'a Desk,
        w: &Write<'_>,
        c: &'a Call<'a>,
        p: ProfileId,
    ) -> Result<New<'a>, ActionError> {
        let mut here: HashMap<Of, Here> = HashMap::new();
        for row in edits::of_profile(w, p)? {
            let row = readable(row)?;
            let Some(action) = ACTIONS.into_iter().find(|known| *known == row.action) else {
                continue;
            };
            let here = here.entry((row.target, action, row.other)).or_default();
            // one that can't be read says nothing of its record, and stays in the way of any other of that
            let value = value_of(w, row.value.as_ref()).unwrap_or_default();
            match held(&value) {
                Some(held) => here.held.extend(held.into_iter().map(str::to_owned)),
                None => here.unsaid = true,
            }
        }
        Ok(New {
            d,
            c,
            here,
            sent: HashSet::new(),
        })
    }

    /// Whether the profile has none such, and the export hadn't before; it has one from then on
    fn is(&mut self, action: &'static str, key: &str, other: Option<&str>, value: &Object) -> bool {
        let held = held(value);
        let owned = |held: &BTreeSet<&str>| held.iter().map(|&one| one.to_owned()).collect();
        let sent = (
            key.to_owned(),
            action,
            other.map(str::to_owned),
            held.as_ref().map(owned),
        );
        let hash = |key: &str| edit_target(self.d.ctx(self.c).pepper, key);
        if let Some(here) = self.here.get(&(hash(key), action, other.map(hash)))
            && held
                .is_none_or(|held| here.unsaid || held.iter().any(|&one| here.held.contains(one)))
        {
            return false;
        }
        self.sent.insert(sent)
    }
}

/// On a phone what is set on a medication follows its rename, which is the phone's own to do and isn't done here: an
/// export that renames what may be one isn't loaded
fn renames_a_phone_s_med(d: &Desk, brought: &Brought) -> bool {
    let med = |one: &One| one.action == "rename" && was_a_med(&one.value) != Some(false);
    d.edition == Edition::Phone && brought.0.iter().any(med)
}

/// Puts an export's corrections back, in the write that loads it: each finds its record by the record's key, so it is of
/// what is loaded with it, and can be undone as one made here. What the profile has of the same kind of the same record
/// stays, and is counted as here. A rule's entries come back from another source than the rule's, so each is moved by
/// itself and goes with the rule's undo; they are counted with it.
///
/// No correction names an entry of the export's own by its number, but for a result's the first of those written in
/// place of each other, which is found here among them. The load moves the records' revision
pub fn load_back(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    brought: &Brought,
) -> Result<Loaded, ActionError> {
    if renames_a_phone_s_med(d, brought) {
        return later();
    }
    let mut loaded = Loaded::default();
    let mut new = New::of(d, w, c, p)?;
    let pepper = d.ctx(c).pepper;
    let insert = |(action, key, other): (&str, &str, Option<&str>), value: Object, at| {
        let other_key = other.map(str::to_owned);
        let hashed = other.map(|other| edit_target(pepper, other));
        let row = edits::New {
            id: None,
            target: &edit_target(pepper, key),
            target_key: &key.to_owned(),
            action,
            other: hashed.as_deref(),
            other_key: other_key.as_ref(),
            value: Some(&Kept(Value::Object(value))),
            created_by: None,
            at,
        };
        edits::insert(w, p, &row)
    };
    let mut last = newest_edit(w)?;
    // the newest correction's number before each of them
    let mut before = Vec::with_capacity(brought.0.len());
    for one in &brought.0 {
        before.push(last.filter(|last| *last != 0).unwrap_or(-1));
        let mut value = one.value.clone();
        if value.contains_key("first") {
            let n = stamp(value.get("first")).unwrap_or_default();
            let n = usize::try_from(n).unwrap_or(usize::MAX);
            let first = before.get(n).or(before.last());
            value.insert("first", first.copied().map_or(Value::Null, int));
        }
        if let Some(by) = &one.by {
            value.insert("by", text(by));
        }
        // the undo of a rule undoes what it moved with it
        if one.action == RULE && !value.contains_key("batch") {
            value.insert("batch", text(&random()?));
        }
        let at = one.at.unwrap_or_else(|| c.seconds());
        let other = one.other.as_deref();
        if !new.is(one.action, &one.key, other, &value) {
            loaded.here += 1;
            continue;
        }
        loaded.added += 1;
        let said = |key: &str| value.get(key).cloned().unwrap_or(Value::Null);
        let (k, batch, by) = (said("k"), said("batch"), said("by"));
        last = Some(insert((one.action, &one.key, other), value, at)?);
        for (key, was) in &one.moved {
            let mut value = Object::from([
                ("was", Value::Object((**was).clone())),
                ("k", k.clone()),
                ("batch", batch.clone()),
            ]);
            if truthy(&by) {
                value.insert("by", by.clone());
            }
            if !new.is("kind", key, None, &value) {
                loaded.here += 1;
                continue;
            }
            last = Some(insert(("kind", key, None), value, at)?);
        }
    }
    Ok(loaded)
}
