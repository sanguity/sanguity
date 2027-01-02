//! What a person says of one payment or of one claim's share on Costs: an HSA or FSA tag, the claim a payment paid, and
//! whether two payments are one
//!
//! A mark is found by the key of its payment or claim, hashed, so that it finds it again once its records come back.
//! What isn't said is worked out.

use std::collections::HashMap;

use pycompat::json::{Object, Value, truthy};
use records::assemble::Part;
use records::base::identity::key_of;
use records::keys::marks::cost_mark;
use records::snapshot::records::Records;
use store::rows::ProfileId;
use store::rows::entries::cost_marks;
use store::rows::people::Role;
use store::sealed::KeptAscii;
use store::tx::Write;

use super::{Checked, as_seen, cost_rows, gone, is_event, left_out, log, text};
use crate::call::{Call, who};
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done, by_the_records, later, readable, wrong};
use crate::gate::{self, Need, came, ready};
use crate::uploads::back::Back;

/// A tag as it is chosen
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tag {
    Hsa,
    Fsa,
    /// Neither
    None,
    /// Worked out again
    Auto,
}

/// Whether a payment is another one that arrived again
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Same {
    Is(bool),
    /// Worked out again
    Auto,
}

/// What is said of a payment, by its key, or of a claim's share, by the claim's event: one of the two
#[derive(Debug, Clone, Copy, Default)]
pub struct Mark<'a> {
    pub payment: Option<&'a str>,
    pub event: Option<i64>,
    pub hsa: Option<Tag>,
    /// Of a payment: a claim's event, 0 for no claim, and below it for the claim worked out again
    pub claim: Option<i64>,
    /// Of a payment
    pub same: Option<Same>,
}

/// What a mark is to say: null for what is worked out again
type Changes = Vec<(&'static str, Value)>;

const WHICH: &str = "Say which payment or which claim this is about.";
const NO_PAYMENT: &str = "There's no such payment in this profile's records.";
const NO_CLAIM: &str = "There's no such claim in this profile's records.";
const NOT_A_CLAIM: &str = "Choose one of this profile's claims with a share for you to pay.";

/// Whether a claim's row has a share that is paid
fn owed(row: &Object) -> bool {
    match row.get("owe") {
        Some(Value::Int(n)) => n.to_f64().is_some_and(|n| n >= 0.01),
        Some(Value::Float(x) | Value::Decimal(x, _)) => *x >= 0.01,
        _ => false,
    }
}

fn has_share(now: &Opened, id: i64) -> bool {
    let records = now.records.records();
    is_event(records, id) && cost_rows(records, id).any(owed)
}

/// The payments as Costs lists them
fn payments(records: &Records) -> impl Iterator<Item = &Object> {
    let listed = match records.rest.get("oop") {
        Some(Value::Object(oop)) => match oop.get("payments") {
            Some(Value::Array(payments)) => payments.as_slice(),
            _ => &[],
        },
        _ => &[],
    };
    listed.iter().filter_map(|payment| match payment {
        Value::Object(payment) => Some(payment),
        _ => None,
    })
}

fn is_of(payment: &Object, key: &str) -> bool {
    matches!(payment.get("key"), Some(Value::Str(held)) if held == key)
}

/// The profile's marks as they are being changed: each row by the hash of what it is of
struct Marks<'a> {
    d: &'a Desk,
    w: &'a Write<'a>,
    c: &'a Call<'a>,
    p: ProfileId,
    rows: HashMap<String, i64>,
}

impl<'a> Marks<'a> {
    fn of(
        d: &'a Desk,
        w: &'a Write<'a>,
        c: &'a Call<'a>,
        p: ProfileId,
    ) -> Result<Marks<'a>, ActionError> {
        let rows = cost_marks::of_profile(w, p)?.map(|row| {
            let row = readable(row)?;
            Ok::<_, ActionError>((row.target, row.id))
        });
        let rows = rows.collect::<Result<_, _>>()?;
        Ok(Marks { d, w, c, p, rows })
    }

    /// Changes the mark of `key`, and gives it as it is now. One left with nothing goes, and one given another claim is
    /// the last linked: a claim's payments count in the order they were linked in
    fn set(&mut self, key: &str, said: &Changes) -> Result<Object, ActionError> {
        let (w, p) = (self.w, self.p);
        let target = cost_mark(self.d.ctx(self.c).pepper, key);
        let row = match self.rows.get(&target) {
            Some(&id) => readable(cost_marks::get(w, p, id))?,
            None => None,
        };
        let mut value = match &row {
            None => Object::new(),
            Some(row) => match w.open(&row.value) {
                Ok(KeptAscii(Value::Object(value))) => value,
                _ => return Err(ActionError::Unreadable),
            },
        };
        let claim = |value: &Object| {
            let claim = value.get("claim").filter(|claim| **claim != Value::Null);
            claim.cloned()
        };
        let was = claim(&value);
        for (field, said) in said {
            match said {
                Value::Null => drop(value.remove(field)),
                said => drop(value.insert(*field, said.clone())),
            }
        }
        let (by, at) = (who(self.c).0, self.c.seconds());
        let kept = KeptAscii(Value::Object(value.clone()));
        let stays = claim(&value) == was;
        match row {
            Some(row) if stays && !value.is_empty() => {
                let changes = [
                    cost_marks::Change::Value(&kept),
                    cost_marks::Change::CreatedBy(by),
                    cost_marks::Change::At(at),
                ];
                cost_marks::update(w, p, row.id, &changes)?;
            }
            row => {
                if let Some(row) = row {
                    cost_marks::delete(w, p, row.id)?;
                    self.rows.remove(&target);
                }
                if !value.is_empty() {
                    let new = cost_marks::New {
                        id: None,
                        target: &target,
                        target_key: &key.to_owned(),
                        value: &kept,
                        created_by: by,
                        at,
                    };
                    let id = cost_marks::insert(w, p, &new)?;
                    self.rows.insert(target, id);
                }
            }
        }
        w.bump(p)?;
        Ok(value)
    }
}

/// What is said of payment `key`
fn of_payment(
    w: &Write<'_>,
    p: ProfileId,
    now: Option<&Opened>,
    key: &str,
    said: &Mark<'_>,
) -> Result<Changes, ActionError> {
    let lost = now.is_some_and(|now| now.records.left_out().contains(&Part::Costs));
    let doubt = left_out(now);
    let listed = |now: &Opened| payments(now.records.records()).any(|one| is_of(one, key));
    if !now.is_some_and(listed) {
        return Err(by_the_records(doubt || lost, gone(NO_PAYMENT)));
    }
    let mut out = Changes::new();
    if let Some(claim) = said.claim {
        let claim = match claim {
            ..0 => Value::Null,
            0 => text(""),
            id if now.is_some_and(|now| has_share(now, id)) => {
                Value::Str(key_of(&came(w, p, id)?.event))
            }
            _ => return Err(by_the_records(doubt, wrong(NOT_A_CLAIM))),
        };
        out.push(("claim", claim));
    }
    if let Some(same) = said.same {
        let same = match same {
            Same::Is(same) => Value::Bool(same),
            Same::Auto => Value::Null,
        };
        out.push(("same", same));
    }
    Ok(out)
}

/// Says something of a payment or of a claim's share, and gives its mark as it is now, whether a claim is named in
/// place of its key
pub fn mark(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    said: &Mark<'_>,
) -> Result<Done<Object>, ActionError> {
    ready(d, c, p, false, || match (said.payment, said.event) {
        (Some(_), None) | (None, Some(_)) => Ok(()),
        _ => Err(wrong(WHICH)),
    })?;
    // put together before the write lock is taken
    let seen = d.opened(c, p)?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let now = as_seen(d, w, c, p, seen)?;
        let now = now.as_ref();
        let (key, what, mut changes) = match (said.payment, said.event) {
            (Some(key), _) => (key.to_owned(), "payment", of_payment(w, p, now, key, said)?),
            (None, Some(id)) => {
                if !now.is_some_and(|now| has_share(now, id)) {
                    return Err(by_the_records(left_out(now), gone(NO_CLAIM)));
                }
                if said.claim.is_some() || said.same.is_some() {
                    return Err(wrong("A claim's share can only be tagged HSA or FSA."));
                }
                (key_of(&came(w, p, id)?.event), "claim", Changes::new())
            }
            (None, None) => return Err(wrong(WHICH)),
        };
        if let Some(tag) = said.hsa {
            let tag = match tag {
                Tag::Hsa => text("HSA"),
                Tag::Fsa => text("FSA"),
                Tag::None => text(""),
                Tag::Auto => Value::Null,
            };
            changes.push(("hsa", tag));
        }
        if changes.is_empty() {
            return Err(wrong("Nothing to change."));
        }
        let mut marks = Marks::of(d, w, c, p)?;
        let mut held = marks.set(&key, &changes)?;
        if changes.contains(&("claim", Value::Null)) {
            // nor by what was said of a copy of it, which it takes
            for copy in now.map_or_else(|| Ok(Vec::new()), |now| copies(now, &key))? {
                marks.set(&copy, &vec![("claim", Value::Null)])?;
            }
        }
        if let Some(claim) = held.get_mut("claim") {
            *claim = Value::Bool(truthy(claim));
        }
        // never a claim's key
        let logged = changes
            .into_iter()
            .map(|(field, value)| match (field, value) {
                ("claim", Value::Null) => (field, text("auto")),
                ("claim", key) => (field, text(if truthy(&key) { "claim" } else { "none" })),
                other => other,
            });
        log(d, w, c, p, what, logged)?;
        Ok(held)
    })
}

/// The marked payments that are `key`'s, arrived again
fn copies(now: &Opened, key: &str) -> Result<Vec<String>, ActionError> {
    let records = now.records.records();
    let ids = payments(records).filter(|one| is_of(one, key));
    let ids: Vec<&Value> = ids.filter_map(|one| one.get("i")).collect();
    let copy = |one: &&Object| {
        one.get("dup").is_some_and(|dup| ids.contains(&dup))
            && one.get("marked").is_some_and(truthy)
    };
    let keys = payments(records)
        .filter(copy)
        .map(|one| match one.get("key") {
            Some(Value::Str(key)) => Ok(key.clone()),
            _ => Err(ActionError::Unreadable),
        });
    keys.collect()
}

// ------------------------------------------------------------ an export's

/// An export's marks, checked before anything of it is written
pub(crate) fn check_back(_entries: &[Value]) -> Result<Checked<'_, (String, Object)>, ActionError> {
    later()
}

/// Puts an export's marks back: one of a payment or a claim marked here is left as it is here. That the records changed
/// is for the load to say, once
pub(crate) fn load_back(
    _w: &Write<'_>,
    _b: &mut Back<'_>,
    _marks: &Checked<'_, (String, Object)>,
) -> Result<(), ActionError> {
    later()
}
