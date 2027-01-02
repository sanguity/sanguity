//! Plan years and bills: how much of the deductible and the out-of-pocket maximum the claims have met, the year's money,
//! and a provider's bill lined up against what the plan says is owed (`server/costplan.py`)

use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::date::Date;
use pycompat::json::{Int, Value};
use pycompat::number::round_to;
use pycompat::text::first;

use super::claims::{
    self, HELD_CLAIM_WORD, Item, Names, Pairing, Seeker, Work, said, said_or_empty, truthy,
    uncovered, voided,
};
use crate::base::identity::marked_keys;
use crate::base::money;
use crate::error::{LogicError, Table};
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::Rows;

/// The days a claim may be from a bill's date of service
const BILL_DAYS: i64 = 3;
/// What of a year's money a flow adds to
pub const FLOWS: [&str; 7] = [
    "paid",
    "premiums",
    "notPaid",
    "unpaidShares",
    "unpaidBills",
    "hsa",
    "fsa",
];

/// A row's version, which only the caller can work out: by its table and id
pub type Rev<'a> = dyn Fn(Table, i64) -> String + 'a;

/// An event's id, or a claim's, where the value is a whole number
pub(crate) fn id_of(value: Option<&Value>) -> Option<i64> {
    match value? {
        Value::Int(Int::Small(n)) => Some(*n),
        Value::Bool(b) => Some(i64::from(*b)),
        _ => None,
    }
}

pub(crate) fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

pub(crate) fn text(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

pub(crate) fn optional(value: Option<i64>) -> Value {
    value.map_or(Value::Null, int)
}

/// The events by their ids; of two with one id the last
pub(crate) fn events(records: &Records) -> IndexMap<i64, &Event> {
    records.events.iter().map(|e| (e.id, e)).collect()
}

/// The claims' rows of these events
pub(crate) fn rows_of<'a, 'e>(
    costs: &'a [Value],
    events: &'e IndexMap<i64, &'e Event>,
) -> impl Iterator<Item = (&'a Map, i64)> + use<'a, 'e> {
    costs.iter().filter_map(|row| {
        let Value::Object(row) = row else { return None };
        let id = id_of(row.get("id")).filter(|id| events.contains_key(id))?;
        Some((row, id))
    })
}

// ---------------------------------------------------------------- the rows

/// A stored plan year or bill as it is listed: its id, what its body says, and who wrote it when
fn listed(id: i64, body: &Value, who: (&str, i64, Option<i64>, Option<&str>), rev: String) -> Map {
    let (by, at, changed, changed_by) = who;
    let mut out = Map::new();
    out.insert("id", int(id));
    if let Value::Object(body) = body {
        for (key, value) in body.iter() {
            // the row's own id stands, whatever a body says
            if key.as_str() != "id" {
                out.insert(key.as_str().to_owned(), value.clone());
            }
        }
    }
    out.insert("by", text(by));
    out.insert("at", int(at));
    out.insert("changed", optional(changed));
    out.insert("changed_by", changed_by.map_or(Value::Null, text));
    out.insert("rev", text(rev));
    out
}

/// The last day of the plan year starting on `start`
pub fn end_of(start: Date) -> Option<Date> {
    if start.year >= 9999 {
        return Some(Date {
            year: 9999,
            month: 12,
            day: 31,
        });
    }
    let year = start.year + 1;
    let next = Date::parse(&format!("{year:04}-{:02}-{:02}", start.month, start.day))
        .or_else(|| Date::parse(&format!("{year:04}-03-01")))?;
    Date::from_ordinal(next.ordinal() - 1)
}

/// The plan years typed on Costs, the oldest first (`costplan.plans`); one whose start is no date has no end
pub fn kept(rows: &Rows, rev: &Rev) -> Vec<Map> {
    let mut out: Vec<Map> = rows
        .cost_plans
        .iter()
        .map(|r| {
            let who = (
                &*r.created_name,
                r.created,
                r.changed,
                r.changed_name.as_deref(),
            );
            let mut plan = listed(r.id, &r.body, who, rev(Table("cost_plans"), r.id));
            let start = match plan.get("start") {
                Some(Value::Str(s)) => Date::parse(s),
                _ => None,
            };
            let end = start.and_then(end_of).map(|d| text(d.isoformat()));
            plan.insert("end", end.unwrap_or(Value::Null));
            plan
        })
        .collect();
    out.sort_by(|a, b| said_or_empty(a.get("start")).cmp(&said_or_empty(b.get("start"))));
    out
}

/// The bills typed on Costs, as kept (`costplan.bills`)
pub fn kept_bills(rows: &Rows, rev: &Rev) -> Vec<Map> {
    rows.cost_bills
        .iter()
        .map(|r| {
            let changed_by = r.changed_name.as_deref();
            let who = (&*r.created_name, r.created, r.changed, changed_by);
            listed(r.id, &r.body, who, rev(Table("cost_bills"), r.id))
        })
        .collect()
}

/// The record a bill's file is: a document or a letter its key finds
fn bill_file(
    events: &IndexMap<i64, &Event>,
    by_key: &BTreeMap<String, i64>,
    bill: &Map,
) -> Option<i64> {
    let Some(Value::Str(key)) = bill.get("file") else {
        return None;
    };
    let id = by_key.get(key).filter(|_| !key.is_empty()).copied()?;
    let kind = events.get(&id).map(|e| &*e.kind);
    matches!(kind, Some("document" | "letter")).then_some(id)
}

/// What stands for `data["oop"]` while it can't be worked out, for what asks only whether a plan year, a bill or a
/// receipt is there: the typed ones, each bill's file and each payment's receipt as the record they are
pub(crate) fn unworked(records: &Records, rows: &Rows, rev: &Rev) -> Map {
    let events = events(records);
    let mut by_key: BTreeMap<String, i64> = BTreeMap::new();
    for (&id, event) in &events {
        for key in marked_keys(event) {
            by_key.entry(key).or_insert(id);
        }
    }
    let listed = |rows: Vec<Map>| Value::Array(rows.into_iter().map(Value::Object).collect());
    let mut bills = kept_bills(rows, rev);
    for bill in &mut bills {
        let file = bill_file(&events, &by_key, bill);
        bill.insert("file", optional(file));
    }
    let payments = match records.rest.get("outOfPocket") {
        Some(Value::Object(held)) => match held.get("payments") {
            Some(Value::Array(payments)) => payments.as_slice(),
            _ => &[],
        },
        _ => &[],
    };
    let receipts = payments.iter().filter_map(|payment| {
        let Value::Object(payment) = payment else {
            return None;
        };
        let Some(Value::Str(key)) = payment.get("receipt") else {
            return None;
        };
        let mut out = Map::new();
        out.insert("receipt", int(*by_key.get(key)?));
        Some(out)
    });
    let mut out = Map::new();
    out.insert("plans", listed(kept(rows, rev)));
    out.insert("bills", listed(bills));
    out.insert("payments", listed(receipts.collect()));
    out
}

// ---------------------------------------------------------------- the years

struct Year<'a> {
    start: String,
    end: String,
    /// The plan year's listing; none for a calendar year
    plan: Option<&'a Map>,
    claims: Vec<(&'a Map, i64)>,
    flows: Vec<(usize, f64)>,
}

/// A day's place: the first year that holds it, or else its calendar year
fn year_of<'y, 'a>(
    years: &'y mut Vec<Year<'a>>,
    calendar: &mut BTreeMap<String, usize>,
    plans: usize,
    day: &str,
    work: &mut Work,
) -> Result<Option<&'y mut Year<'a>>, LogicError> {
    work.step(plans + 1)?;
    let planned = years
        .iter()
        .take(plans)
        .position(|y| *y.start <= *day && *day <= *y.end);
    let at = match planned {
        Some(at) => at,
        None => {
            let year = first(day, 4);
            match calendar.get(year) {
                Some(&at) => at,
                None => {
                    calendar.insert(year.to_owned(), years.len());
                    years.push(Year {
                        start: format!("{year}-01-01"),
                        end: format!("{year}-12-31"),
                        plan: None,
                        claims: Vec::new(),
                        flows: Vec::new(),
                    });
                    years.len() - 1
                }
            }
        }
    };
    Ok(years.get_mut(at))
}

/// The plan years' sums from the claims' rows, and the year's money: `flows`, each an ISO day, one of [`FLOWS`] and an
/// amount. A calendar year is listed for every year outside the plan years with a claim or a flow in it
/// (`costplan.years`).
pub fn years(
    records: &Records,
    plans: &[Map],
    flows: &[(String, &str, f64)],
    work: &mut Work,
) -> Result<Vec<Value>, LogicError> {
    let events = events(records);
    let mut years: Vec<Year> = plans
        .iter()
        .filter_map(|plan| {
            let (Some(Value::Str(start)), Some(Value::Str(end))) =
                (plan.get("start"), plan.get("end"))
            else {
                return None;
            };
            Some(Year {
                start: start.clone(),
                end: end.clone(),
                plan: Some(plan),
                claims: Vec::new(),
                flows: Vec::new(),
            })
        })
        .collect();
    let planned = years.len();
    let mut calendar = BTreeMap::new();
    for (row, id) in rows_of(&records.costs, &events) {
        let Some(Value::Str(d)) = row.get("d") else {
            continue;
        };
        if d.chars().nth(9).is_none() {
            continue;
        }
        if let Some(year) = year_of(&mut years, &mut calendar, planned, first(d, 10), work)? {
            year.claims.push((row, id));
        }
    }
    for (d, what, amount) in flows {
        let what = FLOWS.iter().position(|f| f == what);
        let (Some(what), Some(_)) = (what, d.chars().nth(9)) else {
            continue;
        };
        if let Some(year) = year_of(&mut years, &mut calendar, planned, first(d, 10), work)? {
            let amount = money::of(Some(&Value::Float(*amount)));
            year.flows.push((what, amount));
        }
    }
    years.sort_by(|a, b| b.start.cmp(&a.start));
    Ok(years.into_iter().map(summed).collect())
}

fn summed(year: Year) -> Value {
    let plan = |key: &str| {
        let held = year.plan.and_then(|p| p.get(key));
        held.cloned().unwrap_or(Value::Null)
    };
    let counted: Vec<&(&Map, i64)> = year
        .claims
        .iter()
        .filter(|(c, _)| money::of(c.get("owe")) != 0.0 || money::of(c.get("ded")) != 0.0)
        .collect();
    let split = |c: &Map| {
        matches!(
            c.get("ded"),
            Some(Value::Int(_) | Value::Float(_) | Value::Decimal(..) | Value::Bool(_))
        )
    };
    let count = |n: usize| int(i64::try_from(n).unwrap_or(i64::MAX));
    let mut out = Map::new();
    out.insert("start", text(year.start.as_str()));
    out.insert("end", text(year.end.as_str()));
    out.insert("plan", plan("id"));
    for key in ["deductible", "oop", "familyDeductible", "familyOop"] {
        out.insert(key, plan(key));
    }
    let sum = |key: &str| money::total(counted.iter().map(|(c, _)| money::of(c.get(key))));
    out.insert("towardDeductible", sum("ded"));
    out.insert("share", sum("owe"));
    let ids = counted.iter().map(|&&(_, id)| int(id)).collect();
    out.insert("claims", Value::Array(ids));
    out.insert(
        "noSplit",
        count(counted.iter().filter(|(c, _)| !split(c)).count()),
    );
    let paid = year.claims.iter().map(|(c, _)| money::of(c.get("paid")));
    out.insert("insurancePaid", money::total(paid));
    out.insert("claimCount", count(year.claims.len()));
    for (n, what) in FLOWS.into_iter().enumerate() {
        let of_kind = year.flows.iter().filter(|(k, _)| *k == n).map(|&(_, v)| v);
        out.insert(what, money::total(of_kind));
    }
    let spent = ["unpaidShares", "unpaidBills", "paid"];
    let any = spent
        .iter()
        .any(|k| matches!(out.get(k), Some(Value::Float(_))));
    let figure = |key: &str| match out.get(key) {
        Some(Value::Float(x)) => *x,
        _ => 0.0,
    };
    // one definition of out of pocket: what isn't paid yet, and what was paid for care
    let spent = figure("unpaidShares") + figure("unpaidBills") + figure("paid");
    let spent = if any {
        Value::Float(round_to(spent, 2))
    } else {
        int(0)
    };
    out.insert("outOfPocket", spent);
    Value::Object(out)
}

// ---------------------------------------------------------------- bills

/// A bill lined up against a claim
pub struct Bill {
    pub id: i64,
    /// What was typed, and who typed it when
    head: Map,
    /// The claim's event
    pub claim: Option<i64>,
    /// "marked" or "auto"
    pub(crate) matched: Option<&'static str>,
    /// It was said to have no claim yet
    pub none: bool,
    owe: Option<f64>,
    /// Payments matched to its claim, or with none to the bill itself: their sum, and their places
    pub paid: f64,
    pub payments: Vec<usize>,
    pub(crate) paid_by: bool,
    /// Its file's event
    file: Option<i64>,
    /// With a claim: whether the amount is all that was billed, and other claims' shares
    beyond: Option<(bool, Value)>,
    /// With no claim, what is still not paid
    pub left: Option<f64>,
}

impl Bill {
    pub fn get(&self, key: &str) -> Option<&Value> {
        self.head.get(key)
    }

    pub fn amount(&self) -> f64 {
        money::of(self.head.get("amount"))
    }

    /// The day of service, where it is a date
    fn service(&self) -> Option<i64> {
        match self.head.get("service") {
            Some(Value::Str(s)) => Date::parse(s).map(|d| d.ordinal()),
            _ => None,
        }
    }

    /// The bill as Costs is given it
    pub(crate) fn write(self) -> Value {
        let mut out = self.head;
        out.insert("claim", optional(self.claim));
        out.insert("match", self.matched.map_or(Value::Null, text));
        out.insert("none", Value::Bool(self.none));
        out.insert("owe", self.owe.map_or(Value::Null, Value::Float));
        out.insert("paid", Value::Float(self.paid));
        let payments = self
            .payments
            .into_iter()
            .map(|i| int(i64::try_from(i).unwrap_or(i64::MAX)));
        out.insert("payments", Value::Array(payments.collect()));
        out.insert(
            "paidBy",
            if self.paid_by {
                text("auto")
            } else {
                Value::Null
            },
        );
        out.insert("file", optional(self.file));
        if let Some((charge, others)) = self.beyond {
            out.insert("charge", Value::Bool(charge));
            out.insert("others", others);
        }
        out.insert("left", self.left.map_or(Value::Null, Value::Float));
        Value::Object(out)
    }
}

/// A claim a bill may be lined up with
struct Claim<'a> {
    row: &'a Map,
    id: i64,
    day: i64,
    /// Its billed amount, or its share where that's more
    asks: f64,
}

/// What the claims of a day under a word of their provider ask together, and the claims
type Days = BTreeMap<(i64, usize), f64>;

struct Lined<'a> {
    bills: Vec<Bill>,
    /// The words of each bill's provider, and those of the kind of place
    seekers: Vec<(Vec<usize>, Vec<usize>)>,
    claims: Vec<Claim<'a>>,
    /// The words of each claim's provider, by its id
    alike: BTreeMap<i64, Vec<usize>>,
    on: BTreeMap<i64, i64>,
    total: Days,
    /// Each day's claims under a word, the one that asks most last
    most: BTreeMap<(i64, usize), Vec<usize>>,
    taken: BTreeSet<i64>,
}

impl Lined<'_> {
    /// The words a bill's provider and a claim's have in common: those that tell them apart, else the kind of place
    fn shared(&self, bill: usize, claim: i64) -> Vec<usize> {
        let (Some((named, kinds)), Some(alike)) = (self.seekers.get(bill), self.alike.get(&claim))
        else {
            return Vec::new();
        };
        let common = |words: &[usize]| {
            let held = words.iter().filter(|w| alike.binary_search(w).is_ok());
            held.copied().collect::<Vec<usize>>()
        };
        let telling = common(named);
        if telling.is_empty() {
            common(kinds)
        } else {
            telling
        }
    }
}

/// The largest of `sums` over the words, each summed over the days given, or else those around the bill's
fn days(sums: &Days, service: Option<i64>, words: &[usize], given: Option<i64>) -> f64 {
    let Some(day) = service else { return 0.0 };
    let (from, to) = match given {
        Some(d) => (d, d),
        None => (day - BILL_DAYS, day + BILL_DAYS),
    };
    let of_word =
        |&w: &usize| money::sum((from..=to).map(|d| sums.get(&(d, w)).copied().unwrap_or(0.0)));
    let largest = words.iter().map(of_word).reduce(f64::max);
    round_to(largest.unwrap_or(0.0), 2)
}

impl Pairing for Lined<'_> {
    fn seeker_free(&self, seeker: usize) -> bool {
        self.bills.get(seeker).is_some_and(|b| b.claim.is_none())
    }

    fn item_free(&self, item: usize) -> bool {
        self.claims
            .get(item)
            .is_some_and(|c| !self.taken.contains(&c.id))
    }

    fn link(&mut self, seeker: usize, item: usize, work: &mut Work) -> Result<(), LogicError> {
        let (Some(bill), Some(claim)) = (self.bills.get(seeker), self.claims.get(item)) else {
            return Ok(());
        };
        let (amount, service) = (bill.amount() - 0.005, bill.service());
        let (mut id, asks) = (claim.id, claim.asks);
        let words = self.shared(seeker, id);
        work.step(words.len() * 8 + 1)?;
        // a bill for over twice what the claim asks is another's of that provider's that day, where one asks enough, or
        // one for several claims; far more than all of theirs in its days, it's left for a person to choose
        if 2.0 * asks < amount {
            let (mut best, mut most) = (id, asks);
            let day = self.on.get(&id).copied().unwrap_or_default();
            for &word in &words {
                let Some(held) = self.most.get_mut(&(day, word)) else {
                    continue;
                };
                while let Some(&last) = held.last()
                    && self
                        .claims
                        .get(last)
                        .is_some_and(|c| self.taken.contains(&c.id))
                {
                    work.step(1)?;
                    held.pop();
                }
                if let Some(c) = held.last().and_then(|&last| self.claims.get(last))
                    && c.asks > most
                {
                    (best, most) = (c.id, c.asks);
                }
            }
            if 2.0 * most >= amount {
                id = best;
            } else if asks != 0.0 && 2.0 * days(&self.total, service, &words, None) < amount {
                return Ok(());
            }
        }
        if let Some(bill) = self.bills.get_mut(seeker) {
            bill.claim = Some(id);
            bill.matched = Some("auto");
        }
        self.taken.insert(id);
        Ok(())
    }
}

/// The bills lined up against the claims (`costplan.lined_up`), the newest service first. `paid` is empty: the caller
/// puts each claim's payments into its bills.
pub fn bills(records: &Records, kept: &[Map], work: &mut Work) -> Result<Vec<Bill>, LogicError> {
    // without bills there is nothing to line up
    if kept.is_empty() {
        return Ok(Vec::new());
    }
    let events = events(records);
    let mut keys: BTreeMap<i64, Rc<Vec<String>>> = BTreeMap::new();
    let mut keys_of = |event: &Event| {
        let held = keys
            .entry(event.id)
            .or_insert_with(|| Rc::new(marked_keys(event)));
        Rc::clone(held)
    };
    let rows: Vec<(&Map, i64)> = rows_of(&records.costs, &events)
        .filter(|(c, _)| {
            matches!(c.get("d"), Some(Value::Str(_)))
                && said_or_empty(c.get("status")) != "Replaced"
        })
        .collect();
    let mut by_key: BTreeMap<String, i64> = BTreeMap::new();
    let mut claim_keys: BTreeMap<String, i64> = BTreeMap::new();
    for (&id, event) in &events {
        for key in keys_of(event).iter() {
            by_key.entry(key.clone()).or_insert(id);
        }
    }
    let mut seen = BTreeSet::new();
    for &(_, id) in &rows {
        work.step(1)?;
        // an event's keys find its first row already, whatever other rows it has
        let Some(event) = events.get(&id).filter(|_| seen.insert(id)) else {
            continue;
        };
        for key in keys_of(event).iter() {
            claim_keys.entry(key.clone()).or_insert(id);
        }
    }

    let mut names = Names::default();
    let mut lined = Lined {
        bills: Vec::with_capacity(kept.len()),
        seekers: Vec::with_capacity(kept.len()),
        claims: Vec::new(),
        alike: BTreeMap::new(),
        on: BTreeMap::new(),
        total: BTreeMap::new(),
        most: BTreeMap::new(),
        taken: BTreeSet::new(),
    };
    let mut seekers = Vec::new();
    for b in kept {
        work.step(1)?;
        let mut head = Map::new();
        for key in [
            "id",
            "service",
            "provider",
            "amount",
            "due",
            "by",
            "at",
            "changed",
            "changed_by",
            "rev",
        ] {
            head.insert(key, work.copied(b.get(key))?);
        }
        let file = bill_file(&events, &by_key, b);
        let claim = match b.get("claim") {
            Some(Value::Str(key)) if !key.is_empty() => claim_keys.get(key).copied(),
            _ => None,
        };
        if let Some(id) = claim {
            lined.taken.insert(id);
        }
        let at = lined.bills.len();
        let none = matches!(b.get("claim"), Some(Value::Str(s)) if s.is_empty());
        let name = names.of(b.get("provider"));
        lined.seekers.push((name.named.clone(), name.kinds.clone()));
        let bill = Bill {
            id: id_of(b.get("id")).unwrap_or_default(),
            head,
            claim,
            matched: claim.map(|_| "marked"),
            none,
            owe: None,
            paid: 0.0,
            payments: Vec::new(),
            paid_by: false,
            file,
            beyond: None,
            left: None,
        };
        // one not chosen for; a bill whose chosen claim is gone isn't worked out instead
        if claim.is_none() && !none && !truthy(b.get("claim")) {
            seekers.push(Seeker {
                order: bill.id,
                day: bill.service(),
                amount: money::whole(bill.amount()),
                name,
                at,
            });
        }
        lined.bills.push(bill);
    }

    let mut items = Vec::new();
    for &(row, id) in &rows {
        let Some(Value::Str(d)) = row.get("d") else {
            continue;
        };
        let Some(day) = Date::parse(first(d, 10)).map(|d| d.ordinal()) else {
            continue;
        };
        let (billed, owe) = (money::of(row.get("billed")), money::of(row.get("owe")));
        let asks = 0.0_f64.max(billed).max(owe);
        // a voided one, counted as $0, is no bill's
        if asks == 0.0 && voided(&said_or_empty(row.get("status"))) {
            continue;
        }
        let provider = if truthy(row.get("prov")) {
            row.get("prov")
        } else {
            row.get("title")
        };
        let name = names.of(provider);
        let mut alike = [name.named.as_slice(), name.kinds.as_slice()].concat();
        alike.sort_unstable();
        alike.dedup();
        let at = lined.claims.len();
        lined.alike.insert(id, alike);
        lined.on.insert(id, day);
        lined.claims.push(Claim { row, id, day, asks });
        items.push(Item {
            id,
            day: Some(day),
            amounts: vec![money::whole(owe), money::whole(billed)],
            name,
            at,
        });
    }
    let places: usize = lined
        .claims
        .iter()
        .filter_map(|c| lined.alike.get(&c.id).map(Vec::len))
        .sum();
    let held_here = places.saturating_mul(HELD_CLAIM_WORD);
    work.hold(held_here)?;
    // the claims of a day under each word of their provider, so a bill is held against all its provider's in a step or
    // two
    for (at, claim) in lined.claims.iter().enumerate() {
        let Some(alike) = lined.alike.get(&claim.id) else {
            continue;
        };
        work.step(alike.len())?;
        for &word in alike {
            let key = (claim.day, word);
            *lined.total.entry(key).or_insert(0.0) += claim.asks;
            lined.most.entry(key).or_default().push(at);
        }
    }
    let claims = &lined.claims;
    for held in lined.most.values_mut() {
        held.sort_by(|&a, &b| match (claims.get(a), claims.get(b)) {
            (Some(a), Some(b)) => a.asks.total_cmp(&b.asks).then(b.id.cmp(&a.id)),
            _ => a.cmp(&b),
        });
    }

    let within = (-BILL_DAYS, BILL_DAYS);
    claims::nearest_named(&mut lined, &seekers, &items, within, work)?;
    // then whatever the amount
    for seeker in &mut seekers {
        seeker.amount = 0;
    }
    for item in &mut items {
        item.amounts = vec![0];
    }
    claims::nearest_named(&mut lined, &seekers, &items, within, work)?;
    // of two rows with one id, the last is the claim
    let by_id: BTreeMap<i64, &Map> = rows.iter().map(|&(row, id)| (id, row)).collect();
    let out = finish(lined, &by_id, work)?;
    work.release(held_here);
    Ok(out)
}

/// What each bill with a claim says of it: its share, whether the amount is all that was billed, and what else of the
/// provider's the bill may be for
fn finish(
    mut lined: Lined,
    by_id: &BTreeMap<i64, &Map>,
    work: &mut Work,
) -> Result<Vec<Bill>, LogicError> {
    // what a bill asks beyond its claim's share leaves out a full charge, and other claims' shares
    let (mut billed, mut owed) = (Days::new(), Days::new());
    for claim in &lined.claims {
        if lined.taken.contains(&claim.id) {
            continue;
        }
        let Some(alike) = lined.alike.get(&claim.id) else {
            continue;
        };
        work.step(alike.len())?;
        for &word in alike {
            let key = (claim.day, word);
            *billed.entry(key).or_insert(0.0) += 0.0_f64.max(money::of(claim.row.get("billed")));
            *owed.entry(key).or_insert(0.0) += 0.0_f64.max(money::of(claim.row.get("owe")));
        }
    }
    // each claim's status read once, whatever bills it has
    let mut statuses: BTreeMap<i64, bool> = BTreeMap::new();
    // a claim marked for a bill may be one that was no item
    let beyond: Vec<Option<(Vec<usize>, i64)>> = lined
        .bills
        .iter()
        .enumerate()
        .map(|(n, b)| b.claim.map(|id| (lined.shared(n, id), id)))
        .collect();
    for (bill, beyond) in lined.bills.iter_mut().zip(beyond) {
        let Some((words, id)) = beyond else { continue };
        work.step(words.len() * 16 + 1)?;
        let Some(row) = by_id.get(&id) else { continue };
        let (owe, own) = (money::of(row.get("owe")), money::of(row.get("billed")));
        let (amount, service) = (bill.amount(), bill.service());
        let read = match statuses.get(&id) {
            Some(&held) => held,
            None => {
                let status = said_or_empty(row.get("status"));
                work.step(status.len() / 64)?;
                let held = !uncovered(&status);
                statuses.insert(id, held);
                held
            }
        };
        let covered = read && (owe > 0.0 || money::of(row.get("paid")) > 0.0);
        let day = lined.on.get(&id).copied();
        let more = words.iter().flat_map(|&w| {
            let billed = &billed;
            [day, None].map(|given| days(billed, service, &[w], given))
        });
        let charge = covered
            && std::iter::once(0.0)
                .chain(more)
                .any(|more| (own + more - amount).abs() < 0.005);
        let others = if (own - amount).abs() < 0.005 {
            Value::Float(0.0)
        } else {
            Value::Float(days(&owed, service, &words, None))
        };
        bill.owe = Some(owe);
        bill.beyond = Some((charge, others));
    }
    let mut out = lined.bills;
    out.sort_by(|a, b| {
        let service = said(b.get("service")).cmp(&said(a.get("service")));
        service.then(b.id.cmp(&a.id))
    });
    Ok(out)
}
