//! Appeals of claims and disputes of bills: a person's own record of each level, and the dates given to it
//!
//! An appeal is of a claim, kept by its key, or of one of the bills typed here, by its number. The dates that follow
//! are worked out from the rule picked as the records are read.

use std::collections::{HashMap, VecDeque};

use pycompat::date::Date;
use pycompat::json::{Int, Object, Value, truthy};
use pycompat::text::strip;
use records::base::identity::key_of;
use records::costs::appeals::{first_level, has_level};
use records::docs::links::own_reference;
use records::own::followups::words_for;
use store::rows::entries::{claim_appeals as table, cost_bills as bill_rows, doc_catalog};
use store::rows::people::{Role, memberships, users};
use store::rows::records::events;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::{Read, Write};
use vault::lookup::SourceKeys;

use super::{
    Checked, KEY_MOST, Made, NO_OBJECT, Stamps, WITHIN, checked, claim_appeals, dashed, gone,
    in_time, int, log, past, plans, same, text,
};
use crate::call::{By, Call, who};
use crate::desk::Desk;
use crate::docs::links::{few_links, linked, linked_documents, relink, unlink};
use crate::done::{ActionError, Denied, Done, Kind, Said, readable, wrong};
use crate::gate::{self, Need, came, object, ready};
use crate::uploads::back::{Back, IdKind};

/// The appeals a profile keeps
pub(crate) const MOST: usize = 500;
const REF_MOST: usize = 100;
const NOTE_MOST: usize = 2000;
const DAYS_MOST: i64 = 365;
/// What an appeal keeps
const FIELDS: [&str; 16] = [
    "of", "claim", "bill", "rule", "level", "status", "care", "days", "outcome", "denied", "filed",
    "decided", "prev", "amount", "ref", "note",
];

const NO_CLAIM: &str = "There's no such claim in this profile's records.";
const NO_APPEAL: &str = "There's no such appeal in this profile.";
const NO_PREV: &str = "The appeal before this one isn't one Sanguity keeps.";
const NO_BILL: &str = "There's no such bill in this profile.";
const SAY_CLAIM: &str = "Say which claim this appeal is of.";
const SAY_BILL: &str = "Say which bill this dispute is of.";
const BILL_NO_CLAIM: &str = "A dispute of a bill names no claim.";
const CLAIM_NO_BILL: &str = "An appeal of a claim names no bill.";
const OWN_DAYS: &str = "Give your own days as whole numbers from 1 to 365.";
const NO_CARE: &str = "The rule you picked has no choice of care.";
const NO_LEVEL: &str = "Pick a level the rule you picked has.";

// ------------------------------------------------------------ what was typed

/// A refusal about one field of the form, which the answer names
fn about(field: &str, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    let more = Object::from([("code", text("appeal_field")), ("field", text(field))]);
    let mut said = Said::new(Kind::Wrong, words);
    said.more = Some(Box::new(Value::Object(more)));
    said.into()
}

/// The cares a rule tells apart
fn cares(rule: &str) -> &'static [&'static str] {
    match rule {
        "aca" | "partd" => &["before", "after", "urgent"],
        "ma" => &["before", "after", "drug", "urgent"],
        _ => &[],
    }
}

/// A field as it was given, or none where it is empty
fn given<'a>(fields: &'a Object, key: &str) -> Option<&'a Value> {
    fields.get(key).filter(|value| truthy(value))
}

/// A field that isn't null
fn said<'a>(fields: &'a Object, key: &str) -> Option<&'a Value> {
    fields.get(key).filter(|value| **value != Value::Null)
}

/// A field's text, or `else_` where it is empty; None where it is another kind of value
fn word<'a>(fields: &'a Object, key: &str, else_: &'a str) -> Option<&'a str> {
    match given(fields, key) {
        None => Some(else_),
        Some(Value::Str(word)) => Some(word),
        Some(_) => None,
    }
}

/// A field that is a day
fn day(fields: &Object, key: &str, what: &str, any: bool) -> Result<Option<Date>, ActionError> {
    let typed = match said(fields, key) {
        None => return Ok(None),
        Some(Value::Str(typed)) if typed.is_empty() => return Ok(None),
        Some(Value::Str(typed)) if dashed(typed) => typed,
        Some(_) => {
            let words = format!("Give the {what} as a date (YYYY-MM-DD).");
            return Err(about(key, words));
        }
    };
    let Some(day) = Date::parse(typed) else {
        let words = format!("The {what} isn't a day on the calendar.");
        return Err(about(key, words));
    };
    if !in_time(day, any) {
        let words = format!("Give the {what} as a day {WITHIN}.");
        return Err(about(key, words));
    }
    Ok(Some(day))
}

/// A field that is the person's words
fn words(fields: &Object, key: &str, most: usize, what: &str) -> Result<Value, ActionError> {
    let typed = match said(fields, key) {
        None => return Ok(Value::Null),
        Some(Value::Str(typed)) => strip(typed),
        Some(_) => return Err(about(key, format!("The {what} is text."))),
    };
    if typed.chars().count() > most {
        let most = super::thousands(most);
        return Err(about(
            key,
            format!("The {what} is at most {most} characters."),
        ));
    }
    Ok(match typed {
        "" => Value::Null,
        typed => text(typed),
    })
}

/// The person's own days to file by and to a decision
fn own_days(given: Option<&Value>) -> Result<Value, ActionError> {
    let mut out = Object::from([("file", Value::Null), ("decide", Value::Null)]);
    let days = match given {
        None => return Ok(Value::Object(out)),
        Some(Value::Object(days)) => days,
        Some(_) => return Err(about("days_file", OWN_DAYS)),
    };
    for (key, n) in days.iter() {
        let fits = match n {
            Value::Null => true,
            Value::Int(Int::Small(n)) => (1..=DAYS_MOST).contains(n),
            _ => false,
        };
        if !fits || !out.contains_key(key.as_str()) {
            return Err(about("days_file", OWN_DAYS));
        }
        out.insert(key.as_str().to_owned(), n.clone());
    }
    Ok(Value::Object(out))
}

/// What an appeal is of, its rule and its level, and for a claim its care
struct Of {
    /// `of`, and its `claim` or its `bill`
    head: Object,
    rule: String,
    level: String,
    /// What the form calls the notice it answers
    notice: &'static str,
}

fn of_bill(fields: &Object) -> Result<Of, ActionError> {
    if said(fields, "claim").is_some() {
        return Err(wrong(BILL_NO_CLAIM));
    }
    let bill = match said(fields, "bill") {
        None => Value::Null,
        Some(Value::Int(Int::Small(id @ 1..))) => int(*id),
        Some(_) => return Err(wrong(SAY_BILL)),
    };
    let rule = word(fields, "rule", "none").filter(|rule| matches!(*rule, "none" | "other"));
    let rule = rule
        .ok_or_else(|| wrong("Pick the dates for a dispute of a bill: none, or your own days."))?;
    let level = word(fields, "level", "provider").filter(|level| has_level(true, rule, level));
    let level = level.ok_or_else(|| about("level", NO_LEVEL))?;
    if said(fields, "care").is_some() {
        return Err(about("care", NO_CARE));
    }
    Ok(Of {
        head: [("of", text("bill")), ("bill", bill)].into(),
        rule: rule.to_owned(),
        level: level.to_owned(),
        notice: "bill's date",
    })
}

fn of_claim(fields: &Object) -> Result<Of, ActionError> {
    if said(fields, "bill").is_some() {
        return Err(wrong(CLAIM_NO_BILL));
    }
    let claim = match fields.get("claim") {
        Some(Value::Str(claim))
            if !strip(claim).is_empty() && claim.chars().count() <= KEY_MOST =>
        {
            claim
        }
        _ => return Err(wrong(SAY_CLAIM)),
    };
    let rule = word(fields, "rule", "aca");
    let found = rule.and_then(|rule| Some((rule, first_level(rule)?)));
    let (rule, first) = found.ok_or_else(|| {
        about(
            "rule",
            "Pick the rules for the dates: US plan, Original Medicare, Medicare Advantage, Medicare drug plan or your own \
             days.",
        )
    })?;
    let level = word(fields, "level", first).filter(|level| has_level(false, rule, level));
    let level = level.ok_or_else(|| about("level", NO_LEVEL))?;
    Ok(Of {
        head: [("of", text("claim")), ("claim", text(claim))].into(),
        rule: rule.to_owned(),
        level: level.to_owned(),
        notice: "denial notice's date",
    })
}

/// The care picked, among those of an appeal's rule
fn care(fields: &Object, rule: &str) -> Result<Value, ActionError> {
    let cares = cares(rule);
    match given(fields, "care") {
        None if cares.is_empty() => Ok(Value::Null),
        None => Err(about("care", "Pick what the care is.")),
        Some(_) if cares.is_empty() => Err(about("care", NO_CARE)),
        Some(Value::Str(care)) if cares.contains(&care.as_str()) => Ok(text(care)),
        Some(_) => Err(about(
            "care",
            "Pick a choice of care the rule you picked has.",
        )),
    }
}

/// An appeal as it is kept, of what was typed, every field there. Its claim is the claim's key. `any`: an export's,
/// whose days may be any there are
fn check(fields: &Object, any: bool) -> Result<Object, ActionError> {
    if let Some(key) = fields.keys().find(|key| !FIELDS.contains(&key.as_str())) {
        return Err(wrong(format!("An appeal keeps no “{}”.", key.as_str())));
    }
    let bill = match word(fields, "of", "claim") {
        Some("bill") => true,
        Some("claim") => false,
        _ => return Err(wrong("An appeal is of a claim or a bill.")),
    };
    let of = if bill {
        of_bill(fields)?
    } else {
        of_claim(fields)?
    };
    let status = word(fields, "status", "drafting")
        .filter(|status| matches!(*status, "drafting" | "sent" | "decided" | "withdrawn"));
    let status = status.ok_or_else(|| {
        about(
            "status",
            "The status is drafting, sent, decided or withdrawn.",
        )
    })?;
    let care = match bill {
        true => Value::Null,
        false => care(fields, &of.rule)?,
    };
    let notice = of.notice;
    let denied = day(fields, "denied", notice, any)?;
    let filed = day(fields, "filed", "day it was sent", any)?;
    let decided = day(fields, "decided", "decision's date", any)?;
    let before =
        |a: Option<Date>, b: Option<Date>| a.zip(b).is_some_and(|(a, b)| a.ordinal() < b.ordinal());
    if matches!(status, "sent" | "decided") && filed.is_none() {
        return Err(about("filed", "Give the day it was sent."));
    }
    if before(filed, denied) {
        let words = format!("The day it was sent is before the {notice}.");
        return Err(about("filed", words));
    }
    if status == "decided" && decided.is_none() {
        return Err(about("decided", "Give the decision's date."));
    }
    if before(decided, filed) {
        return Err(about(
            "decided",
            "The decision's date is before the day it was sent.",
        ));
    }
    let outcome = match given(fields, "outcome") {
        _ if status != "decided" => Value::Null,
        None => return Err(about("outcome", "Say what was decided.")),
        Some(Value::Str(one)) if matches!(one.as_str(), "approved" | "partly" | "upheld") => {
            text(one)
        }
        Some(_) => {
            return Err(about(
                "outcome",
                "The outcome is approved, partly approved or upheld.",
            ));
        }
    };
    let prev = match said(fields, "prev") {
        None => Value::Null,
        Some(Value::Int(Int::Small(..=0))) => return Err(wrong(NO_PREV)),
        Some(Value::Int(Int::Big(digits))) if digits.starts_with('-') => {
            return Err(wrong(NO_PREV));
        }
        Some(prev @ Value::Int(_)) => prev.clone(),
        Some(_) => return Err(wrong(NO_PREV)),
    };
    let amount = plans::amount(fields.get("amount"), "amount in question");
    let amount = amount.map_err(|error| match error {
        ActionError::Said(said) => about("amount", said.words),
        other => other,
    })?;
    let reference = words(fields, "ref", REF_MOST, "plan's reference")?;
    let note = words(fields, "note", NOTE_MOST, "note")?;
    let days = match of.rule.as_str() {
        "other" => own_days(said(fields, "days"))?,
        _ => Value::Null,
    };
    let iso = |day: Option<Date>| day.map_or(Value::Null, |day| text(&day.isoformat()));
    let mut body = of.head;
    body.extend([
        ("rule", Value::Str(of.rule)),
        ("level", Value::Str(of.level)),
        ("status", text(status)),
        ("care", care),
        ("days", days),
        ("outcome", outcome),
        ("denied", iso(denied)),
        ("filed", iso(filed)),
        ("decided", iso(decided)),
        ("prev", prev),
        ("amount", amount.map_or(Value::Null, Value::Float)),
        ("ref", reference),
        ("note", note),
    ]);
    Ok(body)
}

// ------------------------------------------------------------ what is kept

fn is_dispute(body: &Object) -> bool {
    matches!(body.get("of"), Some(Value::Str(of)) if of == "bill")
}

/// What it is called on an activity line
fn kind(body: &Object) -> &'static str {
    match is_dispute(body) {
        true => "dispute",
        false => "appeal",
    }
}

/// What an appeal is of: whether a bill, and its number or the claim's key; None for a bill an export didn't bring
fn subject(body: &Object) -> (bool, Option<&Value>) {
    let dispute = is_dispute(body);
    let of = said(body, if dispute { "bill" } else { "claim" });
    (dispute, of)
}

fn prev_of(body: &Object) -> Option<i64> {
    match body.get("prev") {
        Some(Value::Int(Int::Small(prev))) => Some(*prev),
        _ => None,
    }
}

/// Holds the level before to an appeal of the same claim or bill here, and not to appeal `id` itself
fn check_prev(
    w: &Write<'_>,
    p: ProfileId,
    body: &Object,
    id: Option<i64>,
) -> Result<(), ActionError> {
    if said(body, "prev").is_none() {
        return Ok(());
    }
    // a number past the largest row's is no row's
    let prev = prev_of(body).ok_or_else(|| gone(NO_PREV))?;
    if Some(prev) == id {
        return Err(wrong("An appeal can't come before itself."));
    }
    let before = claim_appeals::get(w, p, prev)?.ok_or_else(|| gone(NO_PREV))?;
    if subject(&before) != subject(body) {
        return Err(wrong(match is_dispute(body) {
            true => "The dispute before this one is of another bill.",
            false => "The appeal before this one is of another claim.",
        }));
    }
    Ok(())
}

/// Puts `body` in the place of an appeal's without a word of who changed it
fn rewrite(w: &Write<'_>, p: ProfileId, id: i64, body: Object) -> Result<(), ActionError> {
    let body = Kept(Value::Object(body));
    table::update(w, p, id, &[table::Change::Body(&body)])?;
    Ok(())
}

/// The key of a claim's event, one that has amounts
fn claim_key(w: &Write<'_>, p: ProfileId, id: i64) -> Result<String, ActionError> {
    let row = readable(events::get(w, p, id))?;
    if row.is_none_or(|row| row.cost.is_none()) {
        return Err(gone(NO_CLAIM));
    }
    Ok(key_of(&came(w, p, id)?.event))
}

// ------------------------------------------------------------ whose feed shows its words

/// Who asks, where that is a person
fn person<'a>(c: &Call<'a>) -> Result<(UserId, &'a str), ActionError> {
    match c.by {
        By::Person { user, name, .. } => Ok((user, name)),
        By::Program(_) | By::Removed { .. } => Err(Denied::NoProfile.into()),
    }
}

fn id_of(person: &Value) -> Option<&Value> {
    match person {
        Value::Object(person) => person.get("id"),
        _ => None,
    }
}

/// Who chose the words of the appeal for their own feed
fn chosen(body: &Object) -> Vec<Value> {
    words_for(body, None, "", None)
}

fn is_member(r: &Read<'_>, p: ProfileId, person: &Value) -> Result<bool, ActionError> {
    let Some(Value::Int(Int::Small(id))) = id_of(person) else {
        return Ok(false);
    };
    let member = readable(memberships::get(r, p, *id))?.is_some();
    let account = match member {
        true => readable(users::get(r, UserId(*id)))?,
        false => None,
    };
    Ok(account.is_some_and(|account| !account.disabled))
}

/// The appeal with who asks choosing its words for their own feed, or not. Another's choice stays while they can still
/// see the profile; `others` false from an owner ends it
fn with_choice(
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    was: &Object,
    show: bool,
    others: Option<bool>,
) -> Result<Object, ActionError> {
    let (user, name) = person(c)?;
    let mut people = Vec::new();
    for one in chosen(was) {
        if id_of(&one) != Some(&int(user.0)) && is_member(w, p, &one)? {
            people.push(one);
        }
    }
    if !people.is_empty() && others == Some(false) {
        let role = readable(memberships::get(w, p, user.0))?.map(|row| row.role);
        if role == Some(Role::Owner) {
            people.clear();
        }
    }
    if show {
        let mine = Object::from([("id", int(user.0)), ("name", text(name))]);
        people.push(Value::Object(mine));
    }
    let mut body = was.clone();
    // what one person's choice was kept in before it was a list
    for key in ["show", "show_by", "show_name"] {
        body.remove(key);
    }
    if people.is_empty() {
        body.remove("show_for");
    } else {
        body.insert("show_for", Value::Array(people));
    }
    Ok(body)
}

// ------------------------------------------------------------ what a person does

/// A new appeal of a claim or dispute of a bill, or one that was removed put back
#[derive(Default)]
pub struct New<'a> {
    /// The form's fields: `of`, `rule`, `level`, `status`, `care`, `days`, `outcome`, `denied`, `filed`, `decided`,
    /// `prev`, `amount`, `ref` and `note`
    pub fields: Object,
    /// The claim's event, for an appeal of a claim
    pub claim: Option<i64>,
    /// The bill's number, for a dispute of a bill
    pub bill: Option<i64>,
    /// The documents one put back was linked to, by their ids
    pub links: &'a [String],
    /// The number one put back had: the level after it names it again
    pub again: Option<i64>,
    /// Whether its words show in the person's own calendar feed, as they did before it was removed
    pub show: bool,
}

/// An appeal removed: what it was, for its undo ([`add`])
pub struct Removed {
    /// Its fields but its claim, and never who chose its words for a feed
    pub was: Object,
    /// Whether who removed it had chosen its words for their own feed
    pub show: bool,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

/// Adds an appeal of a claim or a dispute of a bill, and gives its number
pub fn add(d: &Desk, c: &Call<'_>, p: ProfileId, new: &New<'_>) -> Result<Done<i64>, ActionError> {
    let dispute = is_dispute(&new.fields);
    ready(d, c, p, !new.links.is_empty(), || {
        few_links(new.links)?;
        match (dispute, new.claim, new.bill) {
            (true, Some(_), _) => Err(wrong(BILL_NO_CLAIM)),
            (true, None, None) => Err(wrong(SAY_BILL)),
            (false, _, Some(_)) => Err(wrong(CLAIM_NO_BILL)),
            (false, None, None) => Err(wrong(SAY_CLAIM)),
            (true, None, Some(_)) | (false, Some(_), None) => Ok(()),
        }
    })?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let mut fields = new.fields.clone();
        if let Some(claim) = new.claim {
            fields.insert("claim", Value::Str(claim_key(w, p, claim)?));
        }
        if let Some(bill) = new.bill {
            fields.insert("bill", int(bill));
        }
        let mut body = check(&fields, false)?;
        if let Some(bill) = new.bill
            && readable(bill_rows::get(w, p, bill))?.is_none()
        {
            return Err(gone(NO_BILL));
        }
        let documents = linked_documents(d, w, c, p, new.links)?;
        check_prev(w, p, &body, None)?;
        if new.show {
            body = with_choice(w, c, p, &body, true, None)?;
        }
        if table::of_profile(w, p)?.count() >= MOST {
            return Err(wrong(format!("A profile keeps at most {MOST} appeals.")));
        }
        let of = kind(&body);
        let id = claim_appeals::add(w, p, body.clone(), &Made::now(c))?;
        w.bump(p)?;
        if let Some(old) = new.again {
            rejoin(w, p, old, id, &body)?;
        }
        let named = own_reference("appeal", &int(id));
        relink(d, w, c, p, &named, documents.clone())?;
        file_as_appeals(d, w, c, p, documents)?;
        log(d, w, c, p, of, [("change", text("add"))])?;
        Ok(id)
    })
}

/// Files each document linked to an appeal as an Appeal, unless a person gave it another Kind
fn file_as_appeals(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    documents: Vec<String>,
) -> Result<(), ActionError> {
    if documents.is_empty() {
        return Ok(());
    }
    let keys = SourceKeys::from(d.ctx(c).pepper);
    let mut rows = HashMap::new();
    for row in doc_catalog::of_profile(w, p)? {
        let row = readable(row)?;
        rows.insert(row.key_hash, (row.id, row.body));
    }
    let by = who(c).0;
    for key in documents {
        let hash = keys.hash(&key);
        let row = rows.remove(&hash);
        let mut body = match &row {
            Some((_, body)) => object(w, body)?,
            None => Object::new(),
        };
        match said(&body, "kind") {
            None => {}
            Some(Value::Str(kind)) if kind == "other" => {}
            Some(_) => continue,
        }
        body.insert("kind", text("appeal"));
        body.remove("keyKind");
        let body = Kept(Value::Object(body));
        match row {
            Some((id, _)) => {
                let changes = [
                    doc_catalog::Change::Body(&body),
                    doc_catalog::Change::ChangedBy(by),
                    doc_catalog::Change::Changed(Some(c.seconds())),
                ];
                doc_catalog::update(w, p, id, &changes)?;
            }
            None => {
                let new = doc_catalog::New {
                    id: None,
                    key_hash: &hash,
                    key: &key,
                    body: &body,
                    created_by: by,
                    created: c.seconds(),
                    changed_by: None,
                    changed: None,
                };
                doc_catalog::insert(w, p, &new)?;
            }
        }
        w.bump(p)?;
    }
    Ok(())
}

/// The level after an appeal that was removed names it as the one before again: `old` is the number it had, which no
/// other gets. Never away from one still here
fn rejoin(
    w: &Write<'_>,
    p: ProfileId,
    old: i64,
    id: i64,
    body: &Object,
) -> Result<(), ActionError> {
    if old < 1 || readable(table::get(w, p, old))?.is_some() {
        return Ok(());
    }
    for (after, mut held) in claim_appeals::all(w, p)? {
        if prev_of(&held) == Some(old) && after != id && subject(&held) == subject(body) {
            held.insert("prev", int(id));
            rewrite(w, p, after, held)?;
        }
    }
    Ok(())
}

/// Replaces the fields of an appeal; its claim or its bill stays, and whose feeds show its words. `was`: the version
/// the page showed
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    ready(d, c, p, false, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let had = claim_appeals::get(w, p, id)?.ok_or_else(|| gone(NO_APPEAL))?;
        let mut fields = fields.clone();
        let held = |key: &str| had.get(key).cloned().unwrap_or(Value::Null);
        fields.insert("of", text(if is_dispute(&had) { "bill" } else { "claim" }));
        fields.insert("claim", held("claim"));
        fields.insert("bill", held("bill"));
        let mut body = check(&fields, false)?;
        same(w, p, "claim_appeals", id, was)?;
        check_prev(w, p, &body, Some(id))?;
        if let Some(people) = given(&had, "show_for") {
            body.insert("show_for", people.clone());
        }
        claim_appeals::change(w, c, p, id, body)?;
        w.bump(p)?;
        log(d, w, c, p, kind(&had), [("change", text("change"))])
    })
}

/// Removes an appeal and its links to documents, which stay
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<Removed>, ActionError> {
    ready(d, c, p, true, || Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Editor), |w| {
        let mut was = claim_appeals::get(w, p, id)?.ok_or_else(|| gone(NO_APPEAL))?;
        let named = own_reference("appeal", &int(id));
        let (rows, links) = linked(d, w, c, p, &named)?;
        claim_appeals::remove(w, p, id)?;
        unlink(w, p, &rows)?;
        w.bump(p)?;
        log(d, w, c, p, kind(&was), [("change", text("remove"))])?;
        let mine = person(c).ok().map(|(user, _)| int(user.0)); // weakened: a program has no feed
        let show = mine.is_some_and(|me| chosen(&was).iter().any(|one| id_of(one) == Some(&me)));
        was.remove("claim");
        was.remove("show_for");
        Ok(Removed { was, show, links })
    })
}

/// Shows the words of an appeal in the person's own calendar feed, or doesn't; whoever sees the profile chooses their
/// own. `others` false from an owner ends everyone else's choice
pub fn show(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    show: bool,
    others: Option<bool>,
) -> Result<Done<()>, ActionError> {
    d.see(c, p, Role::Viewer, |_| Ok(()))?;
    gate::act(d, c, Need::Role(p, Role::Viewer), |w| {
        let was = claim_appeals::get(w, p, id)?.ok_or_else(|| gone(NO_APPEAL))?;
        let body = with_choice(w, c, p, &was, show, others)?;
        if body.get("show_for") == was.get("show_for") {
            return Ok(());
        }
        let mut ended = false;
        if others == Some(false) {
            // a choice that would have stayed but for this
            let me = int(person(c)?.0.0);
            let theirs = |body: &Object| chosen(body).iter().any(|one| id_of(one) != Some(&me));
            ended = theirs(&with_choice(w, c, p, &was, show, None)?) && !theirs(&body);
        }
        rewrite(w, p, id, body)?;
        w.bump(p)?;
        let others = ended.then_some(("others", Value::Bool(true)));
        let detail = [("change", text("show"))].into_iter().chain(others);
        log(d, w, c, p, kind(&was), detail)
    })
}

// ------------------------------------------------------------ an export's

/// An export's appeals, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    checked(entries, ("appeal", NO_OBJECT), |entry| {
        let mut fields = entry.clone();
        for key in ["id", "by", "at", "changed", "changed_by", "show_for"] {
            fields.remove(key);
        }
        check(&fields, true)
    })
}

/// Puts an export's appeals back, each bill and each level before through the numbers the load has given them: one the
/// same person added at the same moment is here already, and a level before that isn't of the same claim or bill here is
/// dropped. That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    appeals: &Checked<'_>,
) -> Result<(), ActionError> {
    let mut here: HashMap<(i64, String), VecDeque<i64>> = HashMap::new();
    let mut all = 0;
    for row in table::of_profile(w, b.p)? {
        let row = readable(row)?;
        all += 1;
        let made = here.entry((row.made.at, row.made.name)).or_default();
        made.push_back(row.id);
    }
    let mut later = Vec::new();
    for (entry, body) in appeals {
        let stamps = Stamps::of(entry);
        let found = stamps.at.and_then(|at| {
            let made = here.get_mut(&(at, stamps.by.clone()))?;
            made.pop_front()
        });
        if let Some(id) = found {
            b.ids.mapped(IdKind::Appeal, entry, id);
            b.counts.add("here", 1);
            continue;
        }
        if all >= MOST {
            return Err(past(MOST, "appeals"));
        }
        let mut body = body.clone();
        if is_dispute(&body) {
            let bill = match body.get("bill") {
                Some(Value::Int(Int::Small(old))) => b.ids.get(IdKind::Bill, *old),
                _ => None,
            };
            body.insert("bill", bill.map_or(Value::Null, int));
        }
        let prev = prev_of(&body);
        body.insert("prev", Value::Null);
        let id = claim_appeals::add(w, b.p, body.clone(), &stamps.made(b.c))?;
        b.ids.mapped(IdKind::Appeal, entry, id);
        if let Some(prev) = prev {
            later.push((id, prev, body));
        }
        b.counts.add("appeals", 1);
        all += 1;
    }
    for (id, prev, mut body) in later {
        let Some(to) = b.ids.get(IdKind::Appeal, prev).filter(|to| *to != id) else {
            continue;
        };
        let before = claim_appeals::get(w, b.p, to)?.unwrap_or_default();
        if subject(&body).1.is_some() && subject(&before) == subject(&body) {
            body.insert("prev", int(to));
            rewrite(w, b.p, id, body)?;
        }
    }
    Ok(())
}
