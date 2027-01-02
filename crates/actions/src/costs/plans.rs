//! Plan years and bills typed on Costs: a plan's deductible and out-of-pocket maximum from the day it starts, and what a
//! provider asks for a visit
//!
//! A plan year runs a year from its start, and two never overlap. A bill names its claim and its file by their keys, so
//! that it finds them again once their import comes back.

use std::collections::HashMap;

use pycompat::date::Date;
use pycompat::json::{self, Object, Style, Value, truthy};
use pycompat::number::round_to;
use pycompat::text::{first, join_words, strip};
use records::assemble::Mode;
use records::base::identity::key_of;
use records::costs::plans::end_of;
use records::import::claims::amount::typed;
use store::rows::ProfileId;
use store::rows::entries::cost_bills as bill_rows;
use store::rows::people::Role;
use store::tx::Write;

use super::{
    Checked, KEY_MOST, Made, NO_OBJECT, Stamps, WITHIN, checked, cost_bills, cost_plans, cost_rows,
    drop_links, gone, in_time, is_event, left_out, log, past, same, text,
};
use crate::call::Call;
use crate::desk::Desk;
use crate::done::{ActionError, Done, by_the_records, wrong};
use crate::gate::{self, Need, came, ready};
use crate::uploads::back::{Back, IdKind};

/// The plan years a profile keeps
pub(crate) const PLANS_MOST: usize = 100;
/// The bills a profile keeps
pub(crate) const BILLS_MOST: usize = 2000;
/// The largest amount typed here
const AMOUNT_MOST: f64 = 10_000_000.0;
const PROVIDER_MOST: usize = 300;
/// The characters of an amount that a refusal says again
const SAID_MOST: usize = 40;

const NO_PLAN: &str = "There's no such plan year in this profile.";
const NO_BILL: &str = "There's no such bill in this profile.";

// ------------------------------------------------------------ what was typed

/// A day as it is typed. `any`: an export's, which may be any there is
fn day(value: Option<&Value>, what: &str, any: bool) -> Result<Date, ActionError> {
    let typed = match value {
        Some(Value::Str(typed)) if typed.chars().count() == 10 => Date::parse(typed),
        _ => None,
    };
    let day = typed.ok_or_else(|| wrong(format!("The {what} isn't a date (YYYY-MM-DD).")))?;
    if !in_time(day, any) {
        return Err(wrong(format!("The {what} must be {WITHIN}.")));
    }
    Ok(day)
}

/// An amount as it is typed, a number or a text, rounded to cents; None for one that isn't given
pub(crate) fn amount(value: Option<&Value>, what: &str) -> Result<Option<f64>, ActionError> {
    let unlike = || wrong(format!("The {what} isn't an amount."));
    let read = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::Str(said)) if said.is_empty() => return Ok(None),
        Some(Value::Str(said)) => typed(said).map_err(|commas| {
            let said = first(strip(said), SAID_MOST);
            wrong(format!("The {what}, {said}, can't be read: {commas}."))
        })?,
        Some(Value::Int(n)) => n.to_f64(),
        Some(Value::Float(x) | Value::Decimal(x, _)) => Some(*x),
        Some(_) => None,
    };
    let read = read.filter(|x| x.is_finite()).ok_or_else(unlike)?;
    if !(0.0..=AMOUNT_MOST).contains(&read) {
        return Err(wrong(format!("The {what} is from $0 to $10,000,000.")));
    }
    Ok(Some(round_to(read, 2)))
}

/// [`amount`], where one is needed
fn needed(value: Option<&Value>, what: &str) -> Result<f64, ActionError> {
    amount(value, what)?.ok_or_else(|| wrong(format!("Type the {what}.")))
}

/// A plan year as it is kept, of what was typed: `start`, `deductible`, `oop`, and for the family `familyDeductible` and
/// `familyOop`
fn check_plan(fields: &Object, any: bool) -> Result<Object, ActionError> {
    let start = day(fields.get("start"), "plan year's start", any)?;
    let deductible = needed(fields.get("deductible"), "deductible")?;
    let most = needed(fields.get("oop"), "out-of-pocket maximum")?;
    if most < deductible {
        return Err(wrong(
            "The out-of-pocket maximum is at least the deductible.",
        ));
    }
    let family = amount(fields.get("familyDeductible"), "family deductible")?;
    let family_most = amount(fields.get("familyOop"), "family out-of-pocket maximum")?;
    if family
        .zip(family_most)
        .is_some_and(|(family, most)| most < family)
    {
        return Err(wrong(
            "The family out-of-pocket maximum is at least the family deductible.",
        ));
    }
    let mut body = Object::from([
        ("start", text(&start.isoformat())),
        ("deductible", Value::Float(deductible)),
        ("oop", Value::Float(most)),
    ]);
    for (key, amount) in [("familyDeductible", family), ("familyOop", family_most)] {
        if let Some(amount) = amount {
            body.insert(key, Value::Float(amount));
        }
    }
    Ok(body)
}

/// A bill as it is kept, of what was typed: `service`, `provider`, `amount` and `due`, and `claim` and `file` by their
/// keys, "" for no claim yet
fn check_bill(fields: &Object, any: bool) -> Result<Object, ActionError> {
    let service = day(fields.get("service"), "date of service", any)?;
    let provider = match fields.get("provider") {
        Some(Value::Str(provider)) => join_words(provider),
        _ => String::new(),
    };
    if provider.is_empty() {
        return Err(wrong("Type who the bill is from."));
    }
    if provider.chars().count() > PROVIDER_MOST {
        return Err(wrong(format!(
            "The provider's name is at most {PROVIDER_MOST} characters."
        )));
    }
    let billed = needed(fields.get("amount"), "amount billed")?;
    let mut body = Object::from([
        ("service", text(&service.isoformat())),
        ("provider", Value::Str(provider)),
        ("amount", Value::Float(billed)),
    ]);
    if let Some(due) = fields.get("due").filter(|due| truthy(due)) {
        let due = day(Some(due), "due date", any)?;
        body.insert("due", text(&due.isoformat()));
    }
    for key in ["claim", "file"] {
        match fields.get(key) {
            None | Some(Value::Null) => {}
            Some(Value::Str(held))
                if held.chars().count() <= KEY_MOST && (key == "claim" || !held.is_empty()) =>
            {
                body.insert(key, text(held));
            }
            Some(_) => {
                return Err(wrong(format!("The bill's {key} isn't one Sanguity keeps.")));
            }
        }
    }
    Ok(body)
}

/// The first and the last day of a plan year kept
fn span(body: &Object) -> Result<(Date, Date), ActionError> {
    let start = match body.get("start") {
        Some(Value::Str(start)) => Date::parse(start),
        _ => None,
    };
    let start = start.ok_or(ActionError::Unreadable)?;
    Ok((start, end_of(start).ok_or(ActionError::Unreadable)?))
}

/// The first of `others` that the plan year has a day in common with
fn overlapped(body: &Object, others: &[(Date, Date)]) -> Result<Option<(Date, Date)>, ActionError> {
    let (from, to) = span(body)?;
    let (from, to) = (from.ordinal(), to.ordinal());
    let mut others = others.iter();
    let meets = |(start, end): &&(Date, Date)| from <= end.ordinal() && start.ordinal() <= to;
    Ok(others.find(meets).copied())
}

// ------------------------------------------------------------ plan years

/// A plan year checked against the others, and saved: as a new one where `id` is none
fn save_plan(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    id: Option<i64>,
    fields: &Object,
) -> Result<i64, ActionError> {
    let body = check_plan(fields, false)?;
    let mut others = cost_plans::all(w, p)?;
    others.retain(|(other, _)| Some(*other) != id);
    if id.is_none() && others.len() >= PLANS_MOST {
        return Err(wrong(format!(
            "A profile keeps at most {PLANS_MOST} plan years."
        )));
    }
    let others = others.iter().map(|(_, other)| span(other));
    let others = others.collect::<Result<Vec<_>, _>>()?;
    if let Some((start, end)) = overlapped(&body, &others)? {
        return Err(wrong(format!(
            "It overlaps the plan year from {} to {}: plan years can't overlap.",
            start.isoformat(),
            end.isoformat()
        )));
    }
    let id = match id {
        None => cost_plans::add(w, p, body, &Made::now(c))?,
        Some(id) if cost_plans::change(w, c, p, id, body)? => id,
        Some(_) => return Err(gone(NO_PLAN)),
    };
    w.bump(p)?;
    Ok(id)
}

/// Adds a plan year, and gives its number
pub fn add_plan(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<i64>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let id = save_plan(w, c, p, None, fields)?;
        log(d, w, c, p, "plan", [("change", text("add"))])?;
        Ok(id)
    })
}

/// Replaces a plan year. `was`: the version the page showed; a page that sends none is taken, as in 0.4.2
pub fn change_plan(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        if was.is_some() && cost_plans::get(w, p, id)?.is_some() {
            same(w, p, "cost_plans", id, was)?;
        }
        save_plan(w, c, p, Some(id), fields)?;
        log(d, w, c, p, "plan", [("change", text("change"))])
    })
}

pub fn remove_plan(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        if !cost_plans::remove(w, p, id)? {
            return Err(gone(NO_PLAN));
        }
        drop_links(d, w, c, p, ("plan", id))?;
        w.bump(p)?;
        log(d, w, c, p, "plan", [("change", text("remove"))])
    })
}

// ------------------------------------------------------------ bills

/// A bill as it is sent
#[derive(Default)]
pub struct Bill {
    /// `service`, `provider`, `amount` and `due`, as they are typed
    pub fields: Object,
    /// The event of its claim; 0 for no claim yet, and below it or none for the claim worked out
    pub claim: Option<i64>,
    /// The import that holds its file, a document added just before
    pub file_import: Option<i64>,
    /// Whether it is to have no file; otherwise the one it had stays
    pub drop_file: bool,
}

impl Bill {
    /// Whether the records are asked for its claim or its file
    fn asks(&self) -> bool {
        self.claim.is_some_and(|claim| claim > 0) || self.file_import.is_some()
    }
}

/// The bill as it is kept, its claim and its file named by their keys. `had`: what it was
fn kept_bill(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    bill: &Bill,
    had: &Object,
) -> Result<Object, ActionError> {
    let now = match bill.asks() {
        true => d.within(w, c, p, Mode::Shown)?,
        false => None,
    };
    let doubt = left_out(now.as_ref());
    let records = now.as_ref().map(|now| now.records.records());
    let keys = ["service", "provider", "amount", "due"];
    let typed = keys
        .iter()
        .filter_map(|&key| Some((key, bill.fields.get(key)?.clone())));
    let mut fields: Object = typed.collect();
    match bill.claim {
        Some(id @ 1..) => {
            let is = records.is_some_and(|records| {
                is_event(records, id) && cost_rows(records, id).next().is_some()
            });
            if !is {
                let refusal = wrong("Choose one of this profile's claims.");
                return Err(by_the_records(doubt, refusal));
            }
            fields.insert("claim", Value::Str(key_of(&came(w, p, id)?.event)));
        }
        Some(0) => {
            fields.insert("claim", text(""));
        }
        _ => {}
    }
    if let Some(import) = bill.file_import {
        let file = records.and_then(|records| {
            let mut events = records.events.iter();
            let file = events.find(|event| {
                event.import == Some(import) && matches!(&*event.kind, "document" | "letter")
            });
            file.map(|event| event.id)
        });
        let Some(id) = file else {
            let refusal = wrong("The bill's file wasn't saved: choose it again.");
            return Err(by_the_records(doubt, refusal));
        };
        fields.insert("file", Value::Str(key_of(&came(w, p, id)?.event)));
    } else if let Some(file) = had
        .get("file")
        .filter(|file| truthy(file) && !bill.drop_file)
    {
        fields.insert("file", file.clone());
    }
    check_bill(&fields, false)
}

/// Adds a bill, and gives its number
pub fn add_bill(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    bill: &Bill,
) -> Result<Done<i64>, ActionError> {
    ready(d, c, p, bill.asks(), || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let body = kept_bill(d, w, c, p, bill, &Object::new())?;
        if bill_rows::of_profile(w, p)?.count() >= BILLS_MOST {
            return Err(wrong(format!(
                "A profile keeps at most {BILLS_MOST} bills."
            )));
        }
        let id = cost_bills::add(w, p, body, &Made::now(c))?;
        w.bump(p)?;
        log(d, w, c, p, "bill", [("change", text("add"))])?;
        Ok(id)
    })
}

/// Replaces a bill. `was`: the version the page showed
pub fn change_bill(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    bill: &Bill,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    ready(d, c, p, bill.asks(), || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let had = cost_bills::get(w, p, id)?.ok_or_else(|| gone(NO_BILL))?;
        same(w, p, "cost_bills", id, was)?;
        let body = kept_bill(d, w, c, p, bill, &had)?;
        cost_bills::change(w, c, p, id, body)?;
        w.bump(p)?;
        log(d, w, c, p, "bill", [("change", text("change"))])
    })
}

/// Removes a bill. Its file, a document of the records, stays
pub fn remove_bill(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        if !cost_bills::remove(w, p, id)? {
            return Err(gone(NO_BILL));
        }
        drop_links(d, w, c, p, ("bill", id))?;
        w.bump(p)?;
        log(d, w, c, p, "bill", [("change", text("remove"))])
    })
}

// ------------------------------------------------------------ an export's

/// An export's plan years, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    checked(entries, ("plan year", NO_OBJECT), |entry| {
        check_plan(entry, true)
    })
}

/// An export's bills, checked before anything of it is written
pub(crate) fn check_bills_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    checked(entries, ("bill", NO_OBJECT), |entry| {
        check_bill(entry, true)
    })
}

/// What an entry holds, whatever the order of its fields
fn print(body: &Object) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    json::write(&Value::Object(body.clone()), style)
}

/// Puts an export's plan years back: one the same as one here is that one, and one that overlaps another is left out and
/// counted. That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    plans: &Checked<'_>,
) -> Result<(), ActionError> {
    let here = cost_plans::all(w, b.p)?;
    let mut all = here.len();
    let spans = here.iter().map(|(_, body)| span(body));
    let mut spans = spans.collect::<Result<Vec<_>, _>>()?;
    let mut held = HashMap::new();
    for (id, body) in &here {
        held.entry(print(body)).or_insert(*id);
    }
    for (entry, body) in plans {
        let print = print(body);
        if let Some(&id) = held.get(&print) {
            b.ids.mapped(IdKind::Plan, entry, id);
            b.counts.add("here", 1);
            continue;
        }
        if overlapped(body, &spans)?.is_some() {
            b.counts.add("costPlansLeft", 1);
            continue;
        }
        spans.push(span(body)?);
        if all >= PLANS_MOST {
            return Err(past(PLANS_MOST, "plan years"));
        }
        let id = cost_plans::add(w, b.p, body.clone(), &Stamps::of(entry).made(b.c))?;
        b.ids.mapped(IdKind::Plan, entry, id);
        b.counts.add("costPlans", 1);
        held.insert(print, id);
        all += 1;
    }
    Ok(())
}

/// [`load_back`] of an export's bills
pub(crate) fn load_bills_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    bills: &Checked<'_>,
) -> Result<(), ActionError> {
    let mut held = HashMap::new();
    let mut all = 0;
    for (id, body) in cost_bills::all(w, b.p)? {
        held.entry(print(&body)).or_insert(id);
        all += 1;
    }
    for (entry, body) in bills {
        let print = print(body);
        if let Some(&id) = held.get(&print) {
            b.ids.mapped(IdKind::Bill, entry, id);
            b.counts.add("here", 1);
            continue;
        }
        if all >= BILLS_MOST {
            return Err(past(BILLS_MOST, "bills"));
        }
        let id = cost_bills::add(w, b.p, body.clone(), &Stamps::of(entry).made(b.c))?;
        b.ids.mapped(IdKind::Bill, entry, id);
        b.counts.add("costBills", 1);
        held.insert(print, id);
        all += 1;
    }
    Ok(())
}
