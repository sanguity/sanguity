//! A correction written, in place of the one before it

use std::collections::hash_map::Entry;
use std::collections::{BTreeMap, BTreeSet, HashMap};

use pycompat::json::{Object, Value};
use store::rows::ProfileId;
use store::rows::records::{edits, edits_of_target};
use store::sealed::Kept;
use store::tx::Write;
use vault::lookup::{Label, lookup};

use super::{array, moved_of, value_of};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::ActionError;
use crate::meds::follow;
use crate::meds::list::{readable, who};

/// What a correction keeps of what its record held, None for nothing
pub(super) fn held(value: &Object) -> Option<BTreeSet<&str>> {
    let texts = array(value.get("holds"))
        .iter()
        .filter_map(|one| match one {
            Value::Str(one) => Some(one.as_str()),
            _ => None,
        });
    Some(texts.collect::<BTreeSet<_>>()).filter(|held| !held.is_empty())
}

/// The corrections of one kind of the records that share a key. A profile can have thousands that do, each with its own:
/// the ones a new correction takes the place of are found by what they held, not by a look at every other
#[derive(Default)]
pub(super) struct Same {
    /// Each one's, by its number: what a rename moved
    all: BTreeMap<i64, Option<Object>>,
    /// Those that don't say what their record held
    unsaid: BTreeSet<i64>,
    by_text: HashMap<String, Vec<i64>>,
}

impl Same {
    pub(super) fn add(&mut self, id: i64, held: Option<BTreeSet<&str>>, moved: Option<Object>) {
        self.all.insert(id, moved);
        match held {
            None => {
                self.unsaid.insert(id);
            }
            Some(held) => {
                for one in held {
                    self.by_text.entry(one.to_owned()).or_default().push(id);
                }
            }
        }
    }

    /// Takes out those that a correction of a record that held `mine` takes the place of: all that held some of it, and
    /// all that don't say; every one, where it holds nothing itself
    pub(super) fn replaced(&mut self, mine: Option<&BTreeSet<&str>>) -> Vec<(i64, Option<Object>)> {
        let Some(mine) = mine else {
            self.unsaid.clear();
            self.by_text.clear();
            return std::mem::take(&mut self.all).into_iter().collect();
        };
        let mut ids = std::mem::take(&mut self.unsaid);
        for one in mine {
            ids.extend(self.by_text.remove(*one).into_iter().flatten());
        }
        let gone = ids.into_iter();
        gone.filter_map(|id| Some((id, self.all.remove(&id)?)))
            .collect()
    }
}

/// The corrections of a hashed key, of one kind and, a merge's, with another
type Of = (String, String, Option<String>);

/// What one act read of the corrections that are there, and has written since
#[derive(Default)]
pub(super) struct Others(HashMap<Of, Same>);

impl Others {
    fn of(&mut self, w: &Write<'_>, p: ProfileId, of: Of) -> Result<&mut Same, ActionError> {
        match self.0.entry(of) {
            Entry::Occupied(same) => Ok(same.into_mut()),
            Entry::Vacant(free) => {
                let (target, action, other) = free.key();
                let mut same = Same::default();
                // by the index of its target: a rename of many records asks this once for each
                for id in edits_of_target(w, p, target)? {
                    let Some(row) = readable(edits::get(w, p, id))? else {
                        continue;
                    };
                    if row.action != *action || (other.is_some() && row.other != *other) {
                        continue;
                    }
                    let value = value_of(w, row.value.as_ref())?;
                    same.add(id, held(&value), moved_of(&value)?.cloned());
                }
                Ok(free.insert(same))
            }
        }
    }
}

/// Writes a correction in place of any other of the same kind of the same record. What a rename before it moved goes
/// back when this one is undone
pub(crate) fn correct(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    action: &str,
    keys: (&str, Option<&str>),
    value: Object,
) -> Result<i64, ActionError> {
    let of = (action, keys.0, keys.1);
    let id = put((d, w, c, p), &mut Others::default(), of, value)?;
    w.bump(p)?;
    Ok(id)
}

/// [`correct`], which leaves the records' revision to its caller. Of records that share a key, one that held something
/// else keeps its own correction. One that can't be read is not written over
pub(super) fn put(
    (d, w, c, p): (&Desk, &Write<'_>, &Call<'_>, ProfileId),
    others: &mut Others,
    (action, key, other): (&str, &str, Option<&str>),
    mut value: Object,
) -> Result<i64, ActionError> {
    let pepper = d.ctx(c).pepper;
    let hash = |key: &str| lookup(pepper, Label::EditTarget, key.as_bytes());
    let (target, other_target) = (hash(key), other.map(hash));
    let of = (target.clone(), action.to_owned(), other_target.clone());
    let same = others.of(w, p, of)?;
    let mine = held(&value);
    let mut moved = Vec::new();
    for (id, had) in same.replaced(mine.as_ref()) {
        edits::delete(w, p, id)?;
        moved.extend(had);
    }
    for moved in moved {
        let had = moved_of(&value)?.cloned().unwrap_or_default();
        let both = follow::merged(&had, &moved, w.of_a_phone())?;
        value.insert("moved", Value::Object(both));
    }
    let other_key = other.map(str::to_owned);
    let value = Kept(Value::Object(value));
    let new = edits::New {
        id: None,
        target: &target,
        target_key: &key.to_owned(),
        action,
        other: other_target.as_deref(),
        other_key: other_key.as_ref(),
        value: Some(&value),
        created_by: who(c).0,
        at: c.seconds(),
    };
    let id = edits::insert(w, p, &new)?;
    if let Kept(Value::Object(value)) = &value {
        same.add(id, held(value), moved_of(value)?.cloned());
    }
    Ok(id)
}
