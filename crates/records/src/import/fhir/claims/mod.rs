//! Insurance claims: each ExplanationOfBenefit as the claim or pharmacy fill an insurer's own export gives, with its
//! detail and its Costs row. CARIN Blue Button's, as insurers' patient-access APIs and Medicare's give them.
//!
//! Amounts are the claim's totals where it has them, else the sums over its items' adjudications, by the code of the
//! category. A claim another one says it replaces is kept, hidden and with amounts of 0, its own under `original`.

mod amounts;
mod coverage;
mod fill;
mod lines;
mod medical;
mod replaced;

use self::amounts::{Amounts, Money, money};
use self::coverage::{Covered, coverage};
use self::lines::{denied_line, lines};
use self::medical::stays;
use self::replaced::{Claim, claim_number, names_of, replacements};
use super::load::Hit;
use super::parse::{
    Event, Parse, Working, count, field, keep, kind, object, objects, part, shape, size,
    str_or_empty, text, words,
};
use super::value::{at, is_true};
use crate::import::claims::shared;
use crate::import::limits::RESULT_BYTES;
use crate::import::{Budget, Stop, Warning};
use crate::labs::row::block;
use pycompat::json::{Object, Value, py_str};
use pycompat::text::{first, lower, split, strip, title};
use std::collections::BTreeSet;

/// How many times a name's bytes are held for the copies made of it while a claim is put together
const NAME_COPIES: usize = 8;

const DRUG_COPIES: usize = 16;

/// Lower-cased codes of a CodeableConcept, of any system, and its text
fn codes(cc: &Value) -> Result<BTreeSet<String>, Stop> {
    let mut out = BTreeSet::new();
    let Value::Object(cc) = cc else {
        return Ok(out);
    };
    for coding in objects(cc, "coding")? {
        if let Some(code) = at(coding, "code") {
            out.insert(lower(&py_str(code)));
        }
    }
    match at(cc, "text") {
        Some(Value::Str(said)) => {
            out.insert(lower(strip(said)));
        }
        Some(_) => return Err(shape()),
        None => {}
    }
    Ok(out)
}

/// Why a claim or a line was denied: the reasons of its "denialreason" entries, or of one that says "denied"
fn denials(o: &Object) -> Result<Vec<Value>, Stop> {
    let mut out = Vec::new();
    for entry in objects(o, "adjudication")? {
        let categories = codes(field(entry, "category"))?;
        let reason = field(entry, "reason");
        if categories.contains("denialreason")
            || categories.contains("denied")
            || codes(reason)?.contains("denied")
        {
            let said = words(reason)?;
            out.push(if is_true(said) {
                said.clone()
            } else {
                text("Denied")
            });
        }
    }
    Ok(out)
}

/// A claim's day as it is written, "" for none or one that isn't on the calendar: never another day in its place
fn day<'a>(parse: &mut Parse<'_>, given: &'a Value, b: &mut Budget) -> Result<&'a str, Stop> {
    let Value::Str(s) = given else {
        return Ok("");
    };
    let written = first(s, 10);
    if written.is_empty() || parse.iso(&text(written), b)?.is_none() {
        return Ok("");
    }
    Ok(written)
}

/// The day an item was served on: its `servicedDate`, else the `end` of its period named
fn served<'a>(
    parse: &mut Parse<'_>,
    item: Option<&'a Object>,
    end: &str,
    b: &mut Budget,
) -> Result<&'a str, Stop> {
    let Some(item) = item else {
        return Ok("");
    };
    let on = day(parse, field(item, "servicedDate"), b)?;
    if !on.is_empty() {
        return Ok(on);
    }
    match part(item, "servicedPeriod")? {
        Some(period) => day(parse, field(period, end), b),
        None => Ok(""),
    }
}

/// Whether Python's `isupper` takes the text: a capital in it, and no small or title-case letter
fn all_capitals(s: &str) -> bool {
    let titled = |c| {
        matches!(c, '\u{1c5}' | '\u{1c8}' | '\u{1cb}' | '\u{1f2}' | '\u{1f88}'..='\u{1f8f}'
            | '\u{1f98}'..='\u{1f9f}' | '\u{1fa8}'..='\u{1faf}' | '\u{1fbc}' | '\u{1fcc}' | '\u{1ffc}')
    };
    s.chars().any(char::is_uppercase) && !s.chars().any(|c| c.is_lowercase() || titled(c))
}

/// A name as the source gives it, its spaces single; one all in capitals in title case
fn name_said(name: &Value) -> Result<String, Stop> {
    let joined = match name {
        // one word at a time: a list of them would take many times the name
        Value::Str(s) => split(s).fold(String::with_capacity(s.len()), |mut out, word| {
            if !out.is_empty() {
                out.push(' ');
            }
            out.push_str(word);
            out
        }),
        other if is_true(other) => return Err(shape()),
        _ => String::new(),
    };
    Ok(if all_capitals(&joined) {
        title(&joined)
    } else {
        joined
    })
}

/// What the claim's `supportingInfo` of this category says, null for nothing
fn support(o: &Object, category: &str) -> Result<Value, Stop> {
    let keys = [
        "valueQuantity",
        "valueString",
        "valueCode",
        "code",
        "valueBoolean",
        "timingDate",
    ];
    for info in objects(o, "supportingInfo")? {
        if !codes(field(info, "category"))?.contains(category) {
            continue;
        }
        for key in keys {
            match field(info, key) {
                held @ Value::Object(q) => {
                    return match q.get("value") {
                        Some(value) => Ok(value.clone()),
                        None => Ok(words(held)?.clone()),
                    };
                }
                Value::Null => {}
                Value::Str(s) if s.is_empty() => {}
                value => return Ok(value.clone()),
            }
        }
    }
    Ok(Value::Null)
}

/// What a claim says of its days
struct Days<'a> {
    date: &'a str,
    /// The last day, "" for a claim of one
    end: &'a str,
}

/// The claim's days, none where it has no service date
fn days<'a>(
    parse: &mut Parse<'_>,
    o: &'a Object,
    items: &[&'a Object],
    b: &mut Budget,
) -> Result<Option<Days<'a>>, Stop> {
    let period = part(o, "billablePeriod")?;
    let mut date = match period {
        Some(period) => day(parse, field(period, "start"), b)?,
        None => "",
    };
    if date.is_empty() {
        date = served(parse, items.first().copied(), "start", b)?;
    }
    if date.is_empty() {
        date = day(parse, field(o, "created"), b)?;
    }
    if date.is_empty() {
        return Ok(None);
    }
    let mut end = match period {
        Some(period) => day(parse, field(period, "end"), b)?,
        None => "",
    };
    if end.is_empty() {
        for item in items {
            end = end.max(served(parse, Some(item), "end", b)?);
        }
    }
    let end = if end > date { end } else { "" };
    Ok(Some(Days { date, end }))
}

/// The parts that say something, then that the claim was denied or replaced
fn sub(parts: &[&str], denied: bool, gone: bool) -> String {
    let said: Vec<&str> = parts.iter().copied().filter(|p| !p.is_empty()).collect();
    let mut out = said.join(" \u{b7} ");
    if denied {
        out.push_str(" \u{b7} denied");
    }
    if gone {
        out.push_str(" \u{b7} replaced");
    }
    out
}

/// Who a claim is with, and who billed it
struct Parties {
    insurer: String,
    provider: String,
}

fn parties<'s>(
    parse: &Parse<'s>,
    hit: Hit<'s>,
    o: &Object,
    payor: Value,
    working: &mut Working,
    b: &mut Budget,
) -> Result<Parties, Stop> {
    let mut insurer = parse.name(field(o, "insurer"), hit, b)?;
    if !is_true(&insurer) {
        insurer = payor;
    }
    working.name(&insurer, b)?;
    let mut insurer = name_said(&insurer)?;
    if insurer.is_empty() {
        insurer = "Insurance".to_owned();
    }
    let mut provider = parse.name(field(o, "provider"), hit, b)?;
    if !is_true(&provider) {
        provider = parse.name(field(o, "facility"), hit, b)?;
    }
    working.name(&provider, b)?;
    let provider = name_said(&provider)?;
    let bytes = insurer.len().saturating_add(provider.len());
    working.more(bytes.saturating_mul(NAME_COPIES), b)?;
    Ok(Parties { insurer, provider })
}

/// What a claim shows, whether a fill or a medical claim
struct Shown {
    title: Value,
    kind: &'static str,
    category: &'static str,
    sub: String,
}

/// What both are told by
struct Says<'a> {
    parties: &'a Parties,
    denied: bool,
    gone: bool,
}

/// One claim's event, detail and Costs row; false where it has no service date to be filed by
fn add<'s>(
    parse: &mut Parse<'s>,
    claim: &Claim<'s>,
    gone: Option<&str>,
    stays: &[(String, String)],
    amounts: &mut Amounts,
    b: &mut Budget,
) -> Result<bool, Stop> {
    let (hit, o) = (claim.hit, claim.o);
    let mut working = Working::of(o, b)?;
    let items: Vec<&Object> = objects(o, "item")?.collect();
    let Some(Days { date, end }) = days(parse, o, &items, b)? else {
        working.done(b);
        return Ok(false);
    };
    let kinds = codes(field(o, "type"))?;
    // CARIN's claim type, and Blue Button's Part D event type
    let pharmacy = kinds.contains("pharmacy") || kinds.contains("pde");
    let institutional = [
        "institutional",
        "inpatient",
        "outpatient",
        "snf",
        "hha",
        "hospice",
    ]
    .iter()
    .any(|k| kinds.contains(*k));
    let Covered { payor, plan, card } = coverage(parse, hit, o, &mut working, b)?;
    let parties = parties(parse, hit, o, payor, &mut working, b)?;
    let (insurer, provider) = (&parties.insurer, &parties.provider);

    let mut money = money(o, &items, amounts, b)?;
    let (lines, lines_held) = lines(parse, &items, institutional, date, b)?;
    let header_denied = denials(o)?;
    let all_denied = !lines.is_empty() && lines.iter().all(denied_line);
    let denied = (!header_denied.is_empty() || all_denied) && money.paid == 0.0 && gone.is_none();
    let outcome = match field(o, "outcome") {
        Value::Str(s) => lower(s),
        other if is_true(other) => return Err(shape()),
        _ => String::new(),
    };
    let status = if gone.is_some() {
        "Replaced"
    } else if denied {
        "Denied"
    } else if ["queued", "partial"].contains(&outcome.as_str())
        || matches!(field(o, "status"), Value::Str(s) if s == "draft")
    {
        "Pending"
    } else if money.paid != 0.0 {
        "Paid"
    } else {
        "Processed"
    };
    // kept, so that one saved before can be put right, but with nothing to count twice
    let original = gone.map(|_| {
        let original = object([
            ("billed", Value::Float(money.billed)),
            ("paid", Value::Float(money.paid)),
            ("owe", Value::Float(money.owe)),
        ]);
        money = Money {
            billed: 0.0,
            paid: 0.0,
            owe: 0.0,
            deductible: None,
        };
        original
    });
    let Money {
        billed,
        paid,
        owe,
        deductible,
    } = money;
    let mut network = support(o, "benefitpaymentstatus")?;
    if !is_true(&network) {
        network = support(o, "billingnetworkcontractingstatus")?;
    }

    let mut detail = object([
        ("type", text("claim")),
        ("insurer", text(insurer)),
        ("kind", text(if pharmacy { "Pharmacy" } else { "Medical" })),
        ("provider", text(provider)),
        ("claimId", text(&claim.number)),
        ("billed", Value::Float(billed)),
        ("paid", Value::Float(paid)),
        ("owe", Value::Float(owe)),
        ("status", text(status)),
    ]);
    if is_true(&plan) {
        detail.insert("plan", plan);
    }
    if !card.is_empty() {
        detail.insert("coverage", Value::Object(card));
    }
    if let Some(deductible) = deductible {
        detail.insert("deductible", Value::Float(deductible));
    }
    if is_true(&network) {
        detail.insert("network", Value::Str(py_str(&network)));
    }
    if !header_denied.is_empty() {
        detail.insert("denied", Value::Array(header_denied));
    }
    if let (Some(gone), Some(original)) = (gone, original) {
        working.more(block(gone.len()), b)?;
        detail.insert("replacedBy", text(gone));
        detail.insert("original", Value::Object(original));
    }

    let mut hint = object([("date", text(date))]);
    if !end.is_empty() {
        hint.insert("end", text(end));
    }
    if !provider.is_empty() {
        hint.insert("provider", text(provider));
    }
    let says = Says {
        parties: &parties,
        denied,
        gone: gone.is_some(),
    };
    let lines = (lines, lines_held);
    let Shown {
        title: shown,
        kind: event_kind,
        category,
        sub: said,
    } = if pharmacy {
        fill::fill(o, &items, lines, &says, &mut working, &mut detail, b)?
    } else {
        let days = Days { date, end };
        medical::medical(lines, &says, &days, stays, &mut detail, &mut hint, b)?
    };
    detail.insert("visit", Value::Object(hint));

    let t = parse.iso(&text(date), b)?.ok_or_else(shape)?;
    let end = match end {
        "" => None,
        _ if pharmacy => None,
        end => parse.iso(&text(end), b)?,
    };
    let mut extra = Vec::new();
    if denied {
        extra.push(("abn", count(1)));
    }
    if gone.is_some() {
        extra.push(("hidden", count(1)));
    }
    let key = parse.key(hit, b)?;
    let event = Event {
        t: &t,
        kind: event_kind,
        title: &shown,
        sub: said,
        detail,
        end: end.as_deref(),
        extra,
        key,
    };
    let id = parse.add(event, b)?;

    let mut row = object([
        ("id", count(id)),
        ("d", text(date)),
        ("ins", Value::Str(parties.insurer)),
        ("billed", Value::Float(billed)),
        ("paid", Value::Float(paid)),
        ("owe", Value::Float(owe)),
        ("status", text(status)),
        ("kind", text(if pharmacy { "pharmacy" } else { "medical" })),
        ("cat", text(category)),
        ("prov", Value::Str(parties.provider)),
        ("title", shown),
    ]);
    if let Some(deductible) = deductible {
        row.insert("ded", Value::Float(deductible));
    }
    keep(&mut parse.clinical.costs, row, b)?;
    working.done(b);
    Ok(true)
}

/// The claims that were left out or replaced
#[derive(Default)]
struct Left {
    cancelled: u64,
    ahead: u64,
    replaced: u64,
    undated: u64,
}

/// What is said of them, and of the amounts
fn said(left: &Left, amounts: &Amounts) -> Vec<Warning> {
    let s = |n: u64| if n == 1 { "" } else { "s" };
    let mut out = Vec::new();
    if left.cancelled > 0 {
        out.push(Warning::Plain(format!(
            "Skipped {} claim{} the insurer marked cancelled or entered in error.",
            left.cancelled,
            s(left.cancelled)
        )));
    }
    if left.ahead > 0 {
        let (are, claims, their) = if left.ahead == 1 {
            ("it isn't", "a claim", "its")
        } else {
            ("they aren't", "claims", "their")
        };
        let (ahead, s) = (left.ahead, s(left.ahead));
        out.push(Warning::Plain(format!(
            "Skipped {ahead} estimate{s} or prior authorization{s}: {are} {claims}, so {their} amounts aren't counted."
        )));
    }
    if left.replaced > 0 {
        let (were, are) = if left.replaced == 1 {
            (" was", "it is")
        } else {
            ("s were", "they are")
        };
        out.push(Warning::Plain(format!(
            "{} claim{were} replaced by an adjusted claim: {are} kept as \"Replaced\", with no amounts, so the Costs \
             tab counts only the adjusted one.",
            left.replaced
        )));
    }
    if left.undated > 0 {
        let were = if left.undated == 1 { "was" } else { "were" };
        out.push(Warning::Plain(format!(
            "{} claim{} had no service date and {were} left out.",
            left.undated,
            s(left.undated)
        )));
    }
    out.extend(shared::currency_said(&amounts.currencies));
    if amounts.big > 0 {
        out.push(shared::too_large_left_out(amounts.big));
    }
    out
}

/// The upload's claims, and what is left out of them
fn live<'s>(parse: &Parse<'s>, left: &mut Left, b: &mut Budget) -> Result<Vec<Claim<'s>>, Stop> {
    let mut out = Vec::new();
    for (place, r) in parse.set.resources.iter().enumerate() {
        let o = &r.value;
        if kind(o) != "ExplanationOfBenefit" {
            continue;
        }
        if matches!(field(o, "status"), Value::Str(s) if s == "entered-in-error" || s == "cancelled")
        {
            left.cancelled += 1;
            continue;
        }
        let used = str_or_empty(field(o, "use"));
        if !used.is_empty() && lower(&used) != "claim" {
            left.ahead += 1;
            continue;
        }
        b.cells(size(o))?;
        let names = names_of(o, b)?;
        let number = claim_number(o)?;
        b.hold(block(number.len()) + RESULT_BYTES)?;
        out.push(Claim {
            hit: Hit::Listed(place),
            o,
            names,
            number,
        });
    }
    Ok(out)
}

/// Adds the claims of the upload: their events and details, their Costs rows and what is said of them. The stays read
/// before them file a facility bill under its stay.
pub(super) fn claims(parse: &mut Parse<'_>, b: &mut Budget) -> Result<(), Stop> {
    let mut left = Left::default();
    let live = live(parse, &mut left, b)?;
    let replaced_by = replacements(parse, &live, b)?;

    let mut order = Vec::new();
    for (at, claim) in live.iter().enumerate() {
        let key = parse.key(claim.hit, b)?;
        b.hold(block(key.len()) + RESULT_BYTES)?;
        order.push((key, at));
    }
    order.sort_by(|a, z| a.0.cmp(&z.0));

    let stays = stays(parse, b)?;
    let mut amounts = Amounts::default();
    for (_, at) in order {
        let Some(claim) = live.get(at) else {
            continue;
        };
        let by = claim.names.iter().find_map(|name| replaced_by.get(name));
        let gone = by
            .and_then(|&by| live.get(by))
            .map(|newer| newer.number.as_str())
            .filter(|number| !number.is_empty());
        if add(parse, claim, gone, &stays, &mut amounts, b)? {
            left.replaced += u64::from(gone.is_some());
        } else {
            left.undated += 1;
        }
    }
    parse.clinical.claim_warnings = said(&left, &amounts);
    Ok(())
}
