//! Out-of-pocket costs: where each amount came from, HSA and FSA tags, payments matched to claims and bills, and nothing
//! counted twice (`server/oop.py`)

use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use indexmap::IndexMap;
use pycompat::json::Value;
use pycompat::number::{format_fixed, round_to};
use pycompat::text::{first, join_words, lower, strip};
use sha2::{Digest, Sha256};

use super::claims::{
    self, HELD_ASK, Item, MATCH_AFTER, MATCH_BEFORE, Name, Names, Pairing, Parts, Payer, Seeker,
    Sum, Work, holds, said, said_or_empty, tagged, truthy,
};
use super::plans::{self, Bill, Rev, events, id_of, int, optional, rows_of, text};
use crate::base::identity::{key_of, marked_keys};
use crate::base::money;
use crate::error::LogicError;
use crate::keys::marks;
use crate::keys::source::Field;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Event, Map, Records};
use crate::snapshot::rows::Rows;

/// The latest links gone back over for a claim settled before them
const MAX_BACK: usize = 12;
/// The looks in all for claims' shares paid in parts
const MAX_LOOKS: usize = 200_000;
/// A payment's import as an export stamps it
const VIA: &str = "via";

mod same;
use same::{same_payments, typed_base};

/// Where a payment came from, as the tax report says it
pub fn source_label(src: &str) -> &'static str {
    match src {
        "typed" => "Typed in by you",
        "file" => "From a payments file you uploaded",
        "firefly" => "From a Firefly III file you uploaded",
        "ofx" => "From an OFX or QFX file you uploaded",
        "qif" => "From a QIF file you uploaded",
        _ => "Imported with your records",
    }
}

fn file_source(format: &str) -> Option<&'static str> {
    match format {
        "payments-csv" => Some("file"),
        "payments-firefly" => Some("firefly"),
        "payments-ofx" => Some("ofx"),
        "payments-qif" => Some("qif"),
        _ => None,
    }
}

/// Where a payment came from: typed in, a payments file (by its import's format, or its key's prefix when loaded back
/// from an export), or other records
pub fn source(format: &str, key: &str) -> &'static str {
    if format == "manual" || key.starts_with("manual:") {
        return "typed";
    }
    let prefix = key.split(':').next().unwrap_or_default();
    file_source(format)
        .or_else(|| file_source(prefix))
        .unwrap_or("records")
}

/// The key a payment is found by: its own, or a hash of its date, payee, amount, account and memo
pub fn payment_key(payment: &Map) -> String {
    if let Some(Value::Str(key)) = payment.get("key")
        && !strip(key).is_empty()
    {
        return key.clone();
    }
    let amount = match payment.get("amount") {
        Some(Value::Int(n)) => n
            .to_f64()
            .map_or_else(|| "too large".to_owned(), |x| format_fixed(x, 2)),
        Some(Value::Float(x) | Value::Decimal(x, _)) => format_fixed(*x, 2),
        Some(Value::Bool(b)) => format_fixed(f64::from(u8::from(*b)), 2),
        Some(Value::Null) | None => String::new(),
        Some(other) => said(Some(other)).into_owned(),
    };
    let field = |key: &str| match payment.get(key) {
        Some(Value::Null) | None => String::new(),
        value => said(value).into_owned(),
    };
    let fields = [
        field("d"),
        field("payee"),
        amount,
        field("account"),
        field("memo"),
    ];
    let joined = fields.map(|f| lower(&join_words(&f))).join("\x1f");
    let mut hex: String = Sha256::digest(joined.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    hex.truncate(16);
    format!("pay:h:{hex}")
}

/// For an export of the records as imported: each payment with the import it came from, before the one an earlier export
/// gave it
pub fn stamp(records: &mut Records, imps: &[Option<i64>]) {
    let Some(Value::Object(held)) = records.rest.get_mut("outOfPocket") else {
        return;
    };
    let Some(Value::Array(payments)) = held.get_mut("payments") else {
        return;
    };
    for (payment, imp) in payments.iter_mut().zip(imps) {
        let Value::Object(payment) = payment else {
            continue;
        };
        let earlier = match payment.get(VIA) {
            Some(Value::Null) | None => None,
            value => Some(said(value).into_owned()),
        };
        let stamped: Vec<String> = imp
            .map(|n| n.to_string())
            .into_iter()
            .chain(earlier)
            .filter(|s| !s.is_empty())
            .collect();
        payment.insert(VIA, Value::Str(stamped.join("/")));
    }
}

const MONEY_KEYS: [&str; 5] = ["billed", "paid", "owe", "ded", "amount"];

fn clean(row: &mut Value) {
    let Value::Object(row) = row else { return };
    for key in MONEY_KEYS {
        if let Some(held) = row.get_mut(key)
            && money::past(held)
            && !matches!(held, Value::Bool(_))
        {
            *held = Value::Null;
        }
    }
}

/// The claims' and payments' rows as served, each amount past the largest a record holds as none; their copies in a
/// claim's details too (`records._no_huge_money`)
pub fn no_huge_money(records: &mut Records) {
    records.costs.iter_mut().for_each(clean);
    if let Some(Value::Object(held)) = records.rest.get_mut("outOfPocket")
        && let Some(Value::Array(payments)) = held.get_mut("payments")
    {
        payments.iter_mut().for_each(clean);
    }
    for detail in records.details.values_mut() {
        if !matches!(detail, Value::Object(d) if d.get("type") == Some(&Value::Str("claim".into())))
        {
            continue;
        }
        clean(detail);
        if let Value::Object(d) = detail
            && let Some(Value::Array(lines)) = d.get_mut("lines")
        {
            lines.iter_mut().for_each(clean);
        }
    }
}

// ---------------------------------------------------------------- the payments and claims

/// What a person said of a payment or a claim's share
#[derive(Default)]
struct Mark<'a> {
    /// The mark, where it is an object that holds something
    held: Option<&'a Map>,
}

impl<'a> Mark<'a> {
    fn of(value: Option<&&'a Value>) -> Mark<'a> {
        let held = match value {
            Some(Value::Object(map)) if !map.is_empty() => Some(map),
            _ => None,
        };
        Mark { held }
    }

    fn get(&self, key: &str) -> Option<&'a Value> {
        self.held.and_then(|m| m.get(key))
    }
}

struct Payment<'a> {
    i: usize,
    key: Rc<str>,
    /// The key as a number, the same for the same key
    key_id: usize,
    /// A typed key without its count, as a number
    typed: Option<usize>,
    src: &'static str,
    imp: Option<i64>,
    /// Where it came from, for the same-payment check, as a number
    came: usize,
    hsa: Option<Cow<'a, Value>>,
    hsa_from: Option<&'static str>,
    premium: bool,
    claim: Option<i64>,
    matched: Option<&'static str>,
    dup: Option<usize>,
    twin: Option<usize>,
    bill: Option<i64>,
    receipt: Option<i64>,
    marked: bool,
    no_claim: bool,
    held: &'a Map,
    mark: Mark<'a>,
    /// What a person said it paid, said of a copy of it
    said_claim: Option<&'a Value>,
    day: Option<i64>,
    amount: f64,
    payee: Rc<Name>,
}

impl<'a> Payment<'a> {
    /// The claim its mark names: what was said of it or of a copy of it
    fn marked_claim(&self) -> Option<&'a Value> {
        self.said_claim.or_else(|| self.mark.get("claim"))
    }

    fn said_same(&self, same: bool) -> bool {
        self.mark.get("same") == Some(&Value::Bool(same))
    }
}

struct Claim<'a> {
    id: i64,
    key: Rc<str>,
    owe: f64,
    by: Vec<usize>,
    paid: f64,
    counted: f64,
    back: f64,
    hsa: Option<&'a Value>,
    marked: bool,
    day: Option<i64>,
    provider: Option<&'a Value>,
    /// Settled by a payment matched here
    auto: bool,
    /// A person's links: when said, the day, whether a refund, the payment, the amount
    links: Vec<(i64, i64, bool, usize, f64)>,
    due: Option<f64>,
}

/// What of a claim's share, and of what its bills ask, some of a person's links leave to pay (`oop._dues`)
fn dues(
    owe: f64,
    ask: Option<f64>,
    links: &[(i64, i64, bool, usize, f64)],
    work: &mut Work,
) -> Result<(f64, Option<f64>), LogicError> {
    work.step(links.len() + 1)?;
    let mut sorted: Vec<&(i64, i64, bool, usize, f64)> = links.iter().collect();
    sorted.sort_by_key(|&&(_, day, refund, i, _)| (day, refund, i));
    let (mut run, mut most) = (None::<f64>, 0.0_f64);
    let mut ask = ask;
    let mut balance = false;
    for &&(.., amount) in &sorted {
        let next = round_to(0.0_f64.max(run.unwrap_or(0.0)) + amount, 2);
        most = if run.is_none() { next } else { most.max(next) };
        run = Some(next);
        balance |= ask.is_some_and(|ask| {
            next > 0.0
                && money::whole(next) != money::whole(ask)
                && money::whole(next + ask) == money::whole(owe)
        });
    }
    if balance {
        ask = None;
    }
    let net = 0.0_f64.max(run.unwrap_or(0.0));
    if net != 0.0 && most >= ask.map_or(owe, |ask| owe.min(ask)) {
        return Ok((0.0, None));
    }
    let left = ask.map(|ask| round_to(ask - net, 2));
    Ok((round_to(owe - net, 2), left))
}

struct Costs<'a> {
    payments: Vec<Payment<'a>>,
    claims: Vec<Claim<'a>>,
    bills: Vec<Bill>,
    /// Each claim's place, by its id; of two rows with one id the last
    shares: BTreeMap<i64, usize>,
    /// What the bills lined up with a claim ask together
    asked: BTreeMap<i64, f64>,
    /// The place each key of a mark holds, the order payments were linked in
    order: BTreeMap<String, i64>,
    /// The payments a person said didn't pay a claim
    not_same: BTreeSet<&'a str>,
    ctx: &'a Ctx<'a>,
}

impl<'a> Costs<'a> {
    fn link_claim(
        &mut self,
        p: usize,
        c: usize,
        how: &'static str,
        work: &mut Work,
    ) -> Result<(), LogicError> {
        work.step(1)?;
        let (Some(payment), Some(claim)) = (self.payments.get_mut(p), self.claims.get_mut(c))
        else {
            return Ok(());
        };
        payment.claim = Some(claim.id);
        payment.matched = Some(how);
        claim.by.push(payment.i);
        claim.paid = round_to(claim.paid + payment.amount, 2);
        if how == "auto" {
            claim.auto = true;
        } else {
            let order = match how {
                "marked" => self.order.get(&*payment.key).copied().unwrap_or(-1),
                _ => -1,
            };
            claim.links.push((
                order,
                payment.day.unwrap_or(0),
                payment.amount < 0.0,
                payment.i,
                payment.amount,
            ));
        }
        if payment.hsa.is_none() && payment.hsa_from != Some("marked") && claim.hsa.is_some() {
            payment.hsa = claim.hsa.map(Cow::Borrowed);
            payment.hsa_from = Some("claim");
        }
        Ok(())
    }

    /// Whether a person said this payment didn't pay this claim
    fn refused(&self, p: usize, c: usize, work: &mut Work) -> Result<bool, LogicError> {
        if self.not_same.is_empty() {
            return Ok(false);
        }
        let (Some(payment), Some(claim)) = (self.payments.get(p), self.claims.get(c)) else {
            return Ok(false);
        };
        let (a, b) = (&*payment.key, &*claim.key);
        work.step((a.len() + b.len()) / 16 + 1)?;
        let (a, b) = if a <= b { (a, b) } else { (b, a) };
        let target = marks::look(self.ctx.pepper, "paid", &[Field::Text(a), Field::Text(b)]);
        Ok(self.not_same.contains(target.as_str()))
    }

    /// A match worked out, unless a person said it isn't one
    fn auto(&mut self, p: usize, c: usize, work: &mut Work) -> Result<(), LogicError> {
        if self.refused(p, c, work)? {
            return Ok(());
        }
        self.link_claim(p, c, "auto", work)
    }

    /// What is left to pay of a claim's share: all of it with nothing paid (or all of that refunded), none of it once a
    /// payment was matched here, else what a person's links leave
    fn left(&mut self, c: usize, work: &mut Work) -> Result<f64, LogicError> {
        let Some(claim) = self.claims.get_mut(c) else {
            return Ok(0.0);
        };
        if !claim.by.is_empty() && claim.paid <= 0.0 {
            return Ok(claim.owe);
        }
        // worked out once: asked for at each payment looked at
        let due = match claim.due {
            Some(due) => due,
            None => {
                let ask = self.asked.get(&claim.id).copied();
                let (due, _) = dues(claim.owe, ask, &claim.links, work)?;
                claim.due = Some(due);
                due
            }
        };
        Ok(if claim.auto { 0.0 } else { due })
    }

    /// The claim a bill's payments are counted on: the bill's own, where it lists a share
    fn share_of(&self, b: usize) -> Option<usize> {
        let claim = self.bills.get(b)?.claim?;
        self.shares.get(&claim).copied()
    }

    /// A payment matched to a bill with no claim listing a share
    fn pay_bill(&mut self, p: usize, b: usize, work: &mut Work) -> Result<(), LogicError> {
        work.step(1)?;
        let (Some(payment), Some(bill)) = (self.payments.get_mut(p), self.bills.get_mut(b)) else {
            return Ok(());
        };
        payment.bill = Some(bill.id);
        payment.matched = Some("auto");
        bill.payments.push(payment.i);
        bill.paid = round_to(bill.paid + payment.amount, 2);
        bill.paid_by = true;
        Ok(())
    }

    fn unpaid_bill(&self, b: usize) -> bool {
        match self.share_of(b) {
            Some(c) => self.claims.get(c).is_some_and(|c| c.by.is_empty()),
            None => self.bills.get(b).is_some_and(|b| b.payments.is_empty()),
        }
    }

    fn free(&self, p: usize) -> bool {
        self.payments
            .get(p)
            .is_some_and(|p| p.claim.is_none() && p.bill.is_none())
    }

    /// The payments a claim's share may still be matched to, in date order: for care, of no claim or bill, and not said
    /// to pay no claim
    fn free_payments(&self) -> Vec<usize> {
        let mut out: Vec<(i64, usize)> = self
            .payments
            .iter()
            .enumerate()
            .filter(|(_, p)| {
                p.dup.is_none()
                    && p.claim.is_none()
                    && p.bill.is_none()
                    && !p.premium
                    && p.marked_claim() != Some(&Value::Str(String::new()))
                    && p.amount > 0.0
                    && !p.payee.named.is_empty()
            })
            .filter_map(|(n, p)| Some((p.day?, n)))
            .collect();
        out.sort_unstable();
        out.into_iter().map(|(_, n)| n).collect()
    }

    fn seeker(&self, p: usize) -> Option<Seeker> {
        let payment = self.payments.get(p)?;
        Some(Seeker {
            order: i64::try_from(payment.i).unwrap_or(i64::MAX),
            day: payment.day,
            amount: money::whole(payment.amount),
            name: Rc::clone(&payment.payee),
            at: p,
        })
    }

    fn payer(&self, p: usize) -> Option<Payer> {
        let payment = self.payments.get(p)?;
        Some(Payer {
            day: payment.day?,
            amount: payment.amount,
            name: Rc::clone(&payment.payee),
            at: p,
        })
    }
}

// ---------------------------------------------------------------- the pairings

/// What a payment may be matched to
#[derive(Clone, Copy)]
enum Target {
    Claim(usize),
    Bill(usize),
}

/// Which matching is being done: it says what is still free, and what a match is
#[derive(Clone, Copy, PartialEq, Eq)]
enum Step {
    /// A payment of a claim's amount
    Claims,
    /// A payment of a bill with no claim
    Bills,
    /// A claim still with no payment, by its bill or by parts
    Shares,
    /// What a person's links leave of a share
    Rest,
}

struct Sides<'c, 'a> {
    costs: &'c mut Costs<'a>,
    targets: &'c [Target],
    step: Step,
}

impl Costs<'_> {
    /// Whether a claim that a person linked payments to still has something to pay. Its sum was worked out when it was
    /// first asked for.
    fn still(&self, c: usize) -> bool {
        self.claims.get(c).is_some_and(|claim| {
            let left = if !claim.by.is_empty() && claim.paid <= 0.0 {
                claim.owe
            } else if claim.auto {
                0.0
            } else {
                claim.due.unwrap_or(0.0)
            };
            left >= 0.01
        })
    }
}

impl Sides<'_, '_> {
    fn claim_of(&self, target: Target) -> Option<usize> {
        match target {
            Target::Claim(c) => Some(c),
            Target::Bill(b) => self.costs.share_of(b),
        }
    }

    fn open(&self, item: usize) -> bool {
        let costs = &*self.costs;
        match (self.step, self.targets.get(item)) {
            (Step::Claims, Some(&Target::Claim(c))) => {
                costs.claims.get(c).is_some_and(|c| c.by.is_empty())
            }
            (Step::Bills, Some(&Target::Bill(b))) => {
                costs.bills.get(b).is_some_and(|b| b.payments.is_empty())
            }
            (Step::Shares, Some(&Target::Claim(c))) => {
                costs.claims.get(c).is_some_and(|c| c.by.is_empty())
            }
            (Step::Shares, Some(&Target::Bill(b))) => costs.unpaid_bill(b),
            (Step::Rest, Some(&Target::Claim(c))) => costs.still(c),
            _ => false,
        }
    }

    fn matched(&mut self, p: usize, item: usize, work: &mut Work) -> Result<(), LogicError> {
        let Some(&target) = self.targets.get(item) else {
            return Ok(());
        };
        if self.step == Step::Bills {
            let Target::Bill(b) = target else {
                return Ok(());
            };
            self.costs.pay_bill(p, b, work)?;
            if let Some(bill) = self.costs.bills.get_mut(b) {
                bill.left = Some(round_to(0.0_f64.max(bill.amount() - bill.paid), 2));
            }
            return Ok(());
        }
        match (self.claim_of(target), target) {
            (Some(c), _) => self.costs.auto(p, c, work),
            // a bill whose claim lists no share takes its payments itself
            (None, Target::Bill(b)) => self.costs.pay_bill(p, b, work),
            (None, Target::Claim(_)) => Ok(()),
        }
    }
}

impl Pairing for Sides<'_, '_> {
    fn seeker_free(&self, p: usize) -> bool {
        let Some(payment) = self.costs.payments.get(p) else {
            return false;
        };
        match self.step {
            Step::Claims | Step::Rest => payment.claim.is_none(),
            Step::Bills => payment.bill.is_none(),
            Step::Shares => self.costs.free(p),
        }
    }

    fn item_free(&self, item: usize) -> bool {
        self.open(item)
    }

    fn link(&mut self, p: usize, item: usize, work: &mut Work) -> Result<(), LogicError> {
        self.matched(p, item, work)
    }
}

impl Parts for Sides<'_, '_> {
    fn payer_free(&self, p: usize) -> bool {
        self.costs.free(p)
    }

    fn done(&self, item: usize, work: &mut Work) -> Result<bool, LogicError> {
        work.step(1)?;
        Ok(!self.open(item))
    }

    fn refused(&self, p: usize, item: usize, work: &mut Work) -> Result<bool, LogicError> {
        let claim = self.targets.get(item).and_then(|&t| self.claim_of(t));
        match claim {
            Some(c) if self.step != Step::Bills => self.costs.refused(p, c, work),
            _ => Ok(false),
        }
    }

    fn link(&mut self, p: usize, item: usize, work: &mut Work) -> Result<(), LogicError> {
        self.matched(p, item, work)
    }
}

/// The amount in cents, day and provider of a bill, as a payment is matched to it
fn bill_item(bill: &Bill, at: usize, names: &mut Names) -> Item {
    Item {
        id: bill.id,
        day: claims::day(bill.get("service")),
        amounts: vec![money::whole(bill.amount())],
        name: names.of(bill.get("provider")),
        at,
    }
}

const WITHIN: (i64, i64) = (-MATCH_BEFORE, MATCH_AFTER);

/// A bill with no claim is paid by the payments matched to it: one of its amount, or for a bill still with none, those
/// that add up to it (`oop._pay_bills`)
fn pay_bills(costs: &mut Costs, names: &mut Names, work: &mut Work) -> Result<(), LogicError> {
    for bill in &mut costs.bills {
        bill.left = bill.claim.is_none().then(|| bill.amount());
    }
    let mut pays: Vec<(i64, usize)> = costs
        .payments
        .iter()
        .enumerate()
        .filter(|(n, p)| p.dup.is_none() && costs.free(*n) && !p.premium && p.amount > 0.0)
        .filter_map(|(n, p)| Some((p.day?, n)))
        .collect();
    pays.sort_unstable();
    let open: Vec<usize> = (0..costs.bills.len())
        .filter(|&b| costs.bills.get(b).is_some_and(|b| b.claim.is_none()))
        .collect();
    let seekers: Vec<Seeker> = pays.iter().filter_map(|&(_, p)| costs.seeker(p)).collect();
    work.step(open.len())?;
    let (mut targets, mut items) = (Vec::new(), Vec::new());
    for &b in &open {
        let Some(bill) = costs.bills.get(b) else {
            continue;
        };
        items.push(bill_item(bill, targets.len(), names));
        targets.push(Target::Bill(b));
    }
    let mut sides = Sides {
        costs,
        targets: &targets,
        step: Step::Bills,
    };
    claims::nearest_named(&mut sides, &seekers, &items, WITHIN, work)?;

    // parts, the oldest bill first
    let payers: Vec<Payer> = pays
        .iter()
        .filter(|&&(_, p)| {
            sides
                .costs
                .payments
                .get(p)
                .is_some_and(|p| p.bill.is_none())
        })
        .filter_map(|&(_, p)| sides.costs.payer(p))
        .collect();
    let mut oldest: Vec<(String, i64, usize, usize)> = Vec::new();
    for (at, target) in targets.iter().enumerate() {
        let &Target::Bill(b) = target else { continue };
        let Some(bill) = sides.costs.bills.get(b) else {
            continue;
        };
        if bill.payments.is_empty() {
            let service = said_or_empty(bill.get("service")).into_owned();
            oldest.push((service, bill.id, b, at));
        }
    }
    oldest.sort_unstable();
    let sums: Vec<Sum> = oldest
        .iter()
        .filter_map(|&(_, _, b, at)| {
            let bill = sides.costs.bills.get(b)?;
            Some(Sum {
                amount: bill.amount(),
                day: claims::day(bill.get("service")),
                name: names.of(bill.get("provider")),
                at,
            })
        })
        .collect();
    claims::parts(&mut sides, &payers, &sums, usize::MAX, work)
}

/// The claims still with no payment, by the payments still free: one of the amount of the bill lined up with the claim;
/// else, oldest claim first, those that add up to its share, then to its bill (`oop._pay_shares`)
fn pay_shares(costs: &mut Costs, names: &mut Names, work: &mut Work) -> Result<(), LogicError> {
    let billed: Vec<usize> = (0..costs.bills.len())
        .filter(|&b| costs.bills.get(b).is_some_and(|b| b.claim.is_some()) && costs.unpaid_bill(b))
        .collect();
    let pays = costs.free_payments();
    if pays.is_empty() {
        return Ok(());
    }
    work.step(billed.len() + costs.claims.len())?;
    let (mut targets, mut items) = (Vec::new(), Vec::new());
    for &b in &billed {
        let Some(bill) = costs.bills.get(b) else {
            continue;
        };
        items.push(bill_item(bill, targets.len(), names));
        targets.push(Target::Bill(b));
    }
    // what a share or a bill asks, to be paid in parts: the oldest first, a claim before a bill of one day
    let mut asks: Vec<((i64, u8, i64), Sum)> = Vec::new();
    for (at, &target) in targets.iter().enumerate() {
        let Target::Bill(b) = target else { continue };
        let Some(bill) = costs.bills.get(b) else {
            continue;
        };
        let day = claims::day(bill.get("service"));
        let sum = Sum {
            amount: bill.amount(),
            day,
            name: names.of(bill.get("provider")),
            at,
        };
        asks.push(((day.unwrap_or(0), 1, bill.id), sum));
    }
    for (c, claim) in costs.claims.iter().enumerate() {
        if claim.by.is_empty() {
            let sum = Sum {
                amount: claim.owe,
                day: claim.day,
                name: names.of(claim.provider),
                at: targets.len(),
            };
            asks.push(((claim.day.unwrap_or(0), 0, claim.id), sum));
            targets.push(Target::Claim(c));
        }
    }
    asks.sort_by_key(|(order, _)| *order);
    let sums: Vec<Sum> = asks.into_iter().map(|(_, sum)| sum).collect();
    let seekers: Vec<Seeker> = pays.iter().filter_map(|&p| costs.seeker(p)).collect();
    let mut sides = Sides {
        costs,
        targets: &targets,
        step: Step::Shares,
    };
    claims::nearest_named(&mut sides, &seekers, &items, WITHIN, work)?;
    let payers: Vec<Payer> = pays
        .iter()
        .filter(|&&p| sides.costs.free(p))
        .filter_map(|&p| sides.costs.payer(p))
        .collect();
    claims::parts(&mut sides, &payers, &sums, MAX_LOOKS, work)
}

/// What is still asked of a claim or its bill: where it comes among them, the sum, its day, its payee and its claim
type Ask = ((i64, u8, i64, usize), f64, Option<i64>, Rc<Name>, usize);

/// The claims a person linked payments to that leave some of the share, last of all, so a link never moves another
/// claim's match (`oop._pay_rest`)
fn pay_rest(costs: &mut Costs, names: &mut Names, work: &mut Work) -> Result<(), LogicError> {
    let mut open: IndexMap<i64, usize> = IndexMap::new();
    for c in 0..costs.claims.len() {
        let linked = costs.claims.get(c).is_some_and(|c| !c.by.is_empty());
        if linked && costs.left(c, work)? >= 0.01 {
            let id = costs.claims.get(c).map(|c| c.id).unwrap_or_default();
            open.insert(id, c);
        }
    }
    let pays = if open.is_empty() {
        Vec::new()
    } else {
        costs.free_payments()
    };
    if pays.is_empty() {
        return Ok(());
    }
    let mut billed: BTreeMap<i64, Vec<usize>> = BTreeMap::new();
    for (b, bill) in costs.bills.iter().enumerate() {
        if let Some(claim) = bill.claim.filter(|c| open.contains_key(c)) {
            billed.entry(claim).or_default().push(b);
        }
    }
    let seekers: Vec<Seeker> = pays.iter().filter_map(|&p| costs.seeker(p)).collect();
    for earlier in [false, true] {
        let mut asks: Vec<Ask> = Vec::new();
        for (&id, &c) in &open {
            let Some(claim) = costs.claims.get(c) else {
                continue;
            };
            let links = claim.links.len();
            // without the last n linked
            let without: Vec<usize> = if earlier {
                (1..=links.min(MAX_BACK)).chain([links]).collect()
            } else {
                vec![0]
            };
            let ask = costs.asked.get(&id).copied();
            for n in without {
                let held = claim.links.get(..links - n).unwrap_or_default();
                let (share_left, bill_left) = dues(claim.owe, ask, held, work)?;
                if share_left >= 0.01 {
                    let name = names.of(claim.provider);
                    let order = (claim.day.unwrap_or(0), 0, id, n);
                    work.hold(HELD_ASK)?;
                    asks.push((order, share_left, claim.day, name, c));
                }
                let Some(due) = bill_left.filter(|&due| due >= 0.01) else {
                    continue;
                };
                for &b in billed.get(&id).map_or(&[][..], Vec::as_slice) {
                    work.step(1)?;
                    let Some(bill) = costs.bills.get(b) else {
                        continue;
                    };
                    let day = claims::day(bill.get("service"));
                    let name = names.of(bill.get("provider"));
                    work.hold(HELD_ASK)?;
                    asks.push(((day.unwrap_or(0), 1, id, n), due, day, name, c));
                }
            }
        }
        asks.sort_by_key(|(order, ..)| *order);
        let held_here = asks.len().saturating_mul(HELD_ASK);
        let (mut targets, mut items, mut sums) = (Vec::new(), Vec::new(), Vec::new());
        for (at, (_, due, day, name, c)) in asks.into_iter().enumerate() {
            items.push(Item {
                id: i64::try_from(at).unwrap_or(i64::MAX),
                day,
                amounts: vec![money::whole(due)],
                name: Rc::clone(&name),
                at,
            });
            sums.push(Sum {
                amount: due,
                day,
                name,
                at,
            });
            targets.push(Target::Claim(c));
        }
        let mut sides = Sides {
            costs: &mut *costs,
            targets: &targets,
            step: Step::Rest,
        };
        claims::nearest_named(&mut sides, &seekers, &items, WITHIN, work)?;
        let payers: Vec<Payer> = pays.iter().filter_map(|&p| sides.costs.payer(p)).collect();
        claims::parts(&mut sides, &payers, &sums, MAX_LOOKS, work)?;
        work.release(held_here);
    }
    Ok(())
}

// ---------------------------------------------------------------- putting it together

fn account_tag(account: Option<&Value>) -> Option<&'static str> {
    let account = said_or_empty(account);
    if tagged(&account, "hsa", "health", "savings") {
        return Some("HSA");
    }
    tagged(&account, "fsa", "flexible", "spending").then_some("FSA")
}

/// Numbers for texts, the same for the same text
#[derive(Default)]
struct Numbered<T: Ord>(BTreeMap<T, usize>);

impl<T: Ord> Numbered<T> {
    fn of(&mut self, what: T) -> usize {
        let next = self.0.len();
        *self.0.entry(what).or_insert(next)
    }
}

/// An event's own key, and every key it is found by
type EventKeys = Rc<(Rc<str>, Vec<String>)>;

/// An event's keys, worked out once
#[derive(Default)]
struct Keys(BTreeMap<i64, EventKeys>);

impl Keys {
    fn of(&mut self, event: &Event) -> EventKeys {
        let held = self
            .0
            .entry(event.id)
            .or_insert_with(|| Rc::new((Rc::from(key_of(event)), marked_keys(event))));
        Rc::clone(held)
    }
}

/// Adds `data["oop"]` to the assembled records: `imps[i]` is the import payment `i` came from, `rev` a plan year's or a
/// bill's version
pub fn annotate(
    records: &mut Records,
    rows: &Rows,
    imps: &[Option<i64>],
    rev: &Rev,
    ctx: &Ctx,
) -> Result<(), LogicError> {
    annotate_within(records, rows, imps, rev, ctx, &mut Work::default())
}

/// [`annotate`] with a limit of the caller's on its work
pub fn annotate_within(
    records: &mut Records,
    rows: &Rows,
    imps: &[Option<i64>],
    rev: &Rev,
    ctx: &Ctx,
    work: &mut Work,
) -> Result<(), LogicError> {
    // never one an import brought along
    records.rest.remove("oop");
    let typed = plans::kept(rows, rev);
    let kept = plans::kept_bills(rows, rev);
    let found = found(records, rows, imps, &typed, &kept, ctx, work)?;
    if let Some(found) = found {
        records.rest.insert("oop", found);
    }
    Ok(())
}

fn payments_of(records: &Records) -> &[Value] {
    match records.rest.get("outOfPocket") {
        Some(Value::Object(held)) => match held.get("payments") {
            Some(Value::Array(payments)) => payments,
            _ => &[],
        },
        _ => &[],
    }
}

fn found(
    records: &Records,
    rows: &Rows,
    imps: &[Option<i64>],
    typed: &[Map],
    kept: &[Map],
    ctx: &Ctx,
    work: &mut Work,
) -> Result<Option<Value>, LogicError> {
    let pays = payments_of(records);
    // of two marks of one key the later, in the place of the first
    let mut said_marks: IndexMap<&str, &Value> = IndexMap::new();
    for mark in &rows.cost_marks {
        said_marks.insert(&mark.target_key, &mark.value);
    }
    let any_row = records.costs.iter().any(|c| matches!(c, Value::Object(_)));
    if pays.is_empty() && said_marks.is_empty() && typed.is_empty() && kept.is_empty() && !any_row {
        return Ok(None);
    }
    let events = events(records);
    let mut keys = Keys::default();
    let mut names = Names::default();
    let mut payments = read_payments(
        records,
        &events,
        imps,
        &said_marks,
        &mut keys,
        &mut names,
        work,
    )?;
    same_payments(&mut payments, work)?;

    let mut order: BTreeMap<String, i64> = said_marks
        .keys()
        .zip(0_i64..)
        .map(|(&key, n)| (key.to_owned(), n))
        .collect();
    say_of_copies(&mut payments, &mut order);

    let (claims, claim_keys) = read_claims(records, &events, &said_marks, &mut keys, work)?;
    let shares = claims.iter().enumerate().map(|(n, c)| (c.id, n)).collect();
    let not_same = rows
        .look_marks
        .iter()
        .filter(|m| &*m.kind == "not_same_visit")
        .map(|m| &*m.target)
        .collect();
    let mut costs = Costs {
        payments,
        claims,
        bills: Vec::new(),
        shares,
        asked: BTreeMap::new(),
        order,
        not_same,
        ctx,
    };

    // linked by a person first, then worked out
    for p in 0..costs.payments.len() {
        let Some(payment) = costs.payments.get(p).filter(|p| p.dup.is_none()) else {
            continue;
        };
        let marked = payment.marked_claim().filter(|v| truthy(Some(v)));
        let how = if marked.is_some() { "marked" } else { "typed" };
        let own = payment.held.get("claim").filter(|v| truthy(Some(v)));
        let Some(Value::Str(key)) = marked.or(own) else {
            continue;
        };
        if let Some(&c) = claim_keys.get(key.as_str()) {
            costs.link_claim(p, c, how, work)?;
        }
    }
    for claim in &mut costs.claims {
        claim
            .links
            .sort_by_key(|&(order, day, refund, i, _)| (order, day, refund, i));
    }
    match_claims(&mut costs, &mut names, work)?;
    costs.bills = plans::bills(records, kept, work)?;
    pay_bills(&mut costs, &mut names, work)?;
    pay_shares(&mut costs, &mut names, work)?;
    for bill in &costs.bills {
        if let Some(claim) = bill.claim {
            let sum = costs.asked.entry(claim).or_insert(0.0);
            *sum = round_to(*sum + bill.amount(), 2);
        }
    }
    pay_rest(&mut costs, &mut names, work)?;
    for c in 0..costs.claims.len() {
        let counted = costs.left(c, work)?;
        if let Some(claim) = costs.claims.get_mut(c) {
            claim.counted = counted;
        }
    }
    reversed(records, &events, &mut costs.claims, work)?;
    write(records, costs, typed, work).map(Some)
}

fn read_payments<'a>(
    records: &'a Records,
    events: &IndexMap<i64, &Event>,
    imps: &[Option<i64>],
    said_marks: &IndexMap<&str, &'a Value>,
    keys: &mut Keys,
    names: &mut Names,
    work: &mut Work,
) -> Result<Vec<Payment<'a>>, LogicError> {
    let pays = payments_of(records);
    let imports = match records.rest.get("imports") {
        Some(Value::Object(imports)) => Some(imports),
        _ => None,
    };
    // the events by their keys, looked for once a payment names a receipt
    let mut receipts: Option<BTreeMap<String, i64>> = None;
    let mut key_ids = Numbered::<Rc<str>>::default();
    let mut typed_ids = Numbered::<String>::default();
    let mut came_ids = Numbered::<(Option<i64>, String, &str)>::default();
    let mut out = Vec::new();
    for (i, payment) in pays.iter().enumerate() {
        let Value::Object(held) = payment else {
            continue;
        };
        work.step(1)?;
        let key: Rc<str> = Rc::from(payment_key(held));
        let imp = imps.get(i).copied().flatten();
        let import = imp.map_or_else(|| "None".to_owned(), |n| n.to_string());
        // one that is no text names no payments file
        let format = match imports.and_then(|m| m.get(import.as_str())) {
            Some(Value::Object(import)) => match import.get("format") {
                Some(Value::Str(format)) => format.as_str(),
                _ => "",
            },
            _ => "",
        };
        let src = source(format, &key);
        let mark = Mark::of(said_marks.get(&*key));
        let said_hsa = mark.get("hsa").filter(|v| **v != Value::Null);
        let (hsa, hsa_from) = if let Some(said) = said_hsa {
            (
                truthy(Some(said)).then_some(Cow::Borrowed(said)),
                Some("marked"),
            )
        } else {
            let typed = held
                .get("hsa")
                .filter(|v| matches!(v, Value::Str(s) if s == "HSA" || s == "FSA"));
            if let Some(typed) = typed {
                (Some(Cow::Borrowed(typed)), Some("typed"))
            } else {
                let tag = account_tag(held.get("account"));
                let tag = tag.map(|t| Cow::Owned(Value::Str(t.to_owned())));
                let from = tag.is_some().then_some("account");
                (tag, from)
            }
        };
        let receipt = match held.get("receipt") {
            Some(Value::Str(wanted)) if !wanted.is_empty() => {
                if receipts.is_none() {
                    let mut by_key = BTreeMap::new();
                    for (&id, event) in events {
                        work.step(1)?;
                        for key in &keys.of(event).1 {
                            if !by_key.contains_key(key) {
                                by_key.insert(key.clone(), id);
                            }
                        }
                    }
                    receipts = Some(by_key);
                }
                receipts.as_ref().and_then(|m| m.get(wanted)).copied()
            }
            _ => None,
        };
        let via = said_or_empty(held.get(VIA)).into_owned();
        let group = said_or_empty(held.get("group"));
        out.push(Payment {
            i,
            key_id: key_ids.of(Rc::clone(&key)),
            typed: typed_base(&key).map(|base| typed_ids.of(base.to_owned())),
            key,
            src,
            imp,
            came: came_ids.of((imp, via, src)),
            hsa,
            hsa_from,
            premium: holds(&group, "premium"),
            claim: None,
            matched: None,
            dup: None,
            twin: None,
            bill: None,
            receipt,
            marked: mark.held.is_some(),
            no_claim: mark.get("claim") == Some(&Value::Str(String::new())),
            held,
            mark,
            said_claim: None,
            day: claims::day(held.get("d")),
            amount: money::of(held.get("amount")),
            payee: names.of(held.get("payee")),
        });
    }
    Ok(out)
}

/// What a person said the one counted paid, said of a copy of it: taken as its tag and receipt are
fn say_of_copies(payments: &mut [Payment], order: &mut BTreeMap<String, i64>) {
    let by_i: BTreeMap<usize, usize> = payments
        .iter()
        .enumerate()
        .filter(|(_, p)| p.dup.is_none())
        .map(|(n, p)| (p.i, n))
        .collect();
    for n in 0..payments.len() {
        let Some(copy) = payments.get(n) else {
            continue;
        };
        let Some(&one) = copy.dup.and_then(|of| by_i.get(&of)) else {
            continue;
        };
        let said = match copy.mark.held.and_then(|m| m.get("claim")) {
            Some(said) => Some(said),
            None => copy.held.get("claim"),
        };
        let Some(said) = said.filter(|v| **v != Value::Null) else {
            continue;
        };
        let place = order.get(&*copy.key).copied().unwrap_or(-1);
        let Some(one) = payments.get_mut(one) else {
            continue;
        };
        let has = one.marked_claim().is_some_and(|v| *v != Value::Null);
        if has || truthy(one.held.get("claim")) {
            continue;
        }
        one.said_claim = Some(said);
        one.no_claim = *said == Value::Str(String::new());
        order.insert(one.key.to_string(), place);
    }
}

/// The claim shares over zero, and each key a claim is found by
fn read_claims<'a>(
    records: &'a Records,
    events: &IndexMap<i64, &'a Event>,
    said_marks: &IndexMap<&str, &'a Value>,
    keys: &mut Keys,
    work: &mut Work,
) -> Result<(Vec<Claim<'a>>, BTreeMap<String, usize>), LogicError> {
    let mut claims: Vec<Claim> = Vec::new();
    let mut by_key: BTreeMap<String, usize> = BTreeMap::new();
    let mut seen = BTreeSet::new();
    for (row, id) in rows_of(&records.costs, events) {
        let owe = money::of(row.get("owe"));
        let Some(event) = events.get(&id).filter(|_| owe >= 0.01) else {
            continue;
        };
        work.step(1)?;
        let held = keys.of(event);
        let (key, marked) = &*held;
        work.step(marked.len())?;
        let mark = Mark::of(marked.iter().find_map(|k| said_marks.get(k.as_str())));
        let provider = if truthy(row.get("prov")) {
            row.get("prov")
        } else {
            row.get("title")
        };
        // an event's keys find its first row, whatever other rows it has
        if seen.insert(id) {
            for k in marked {
                if !by_key.contains_key(k) {
                    by_key.insert(k.clone(), claims.len());
                }
            }
        }
        claims.push(Claim {
            id,
            key: Rc::clone(key),
            owe,
            by: Vec::new(),
            paid: 0.0,
            counted: 0.0,
            back: 0.0,
            hsa: mark.get("hsa").filter(|v| truthy(Some(v))),
            marked: mark.held.is_some(),
            day: claims::day(row.get("d")),
            provider,
            auto: false,
            links: Vec::new(),
            due: None,
        });
    }
    Ok((claims, by_key))
}

/// Each payment of a claim's amount, `MATCH_BEFORE` days before to `MATCH_AFTER` after it, to a payee alike: the
/// nearest in time first
fn match_claims(costs: &mut Costs, names: &mut Names, work: &mut Work) -> Result<(), LogicError> {
    let seekers: Vec<Seeker> = (0..costs.payments.len())
        .filter(|&n| {
            costs.payments.get(n).is_some_and(|p| {
                p.dup.is_none()
                    && p.claim.is_none()
                    && p.marked_claim() != Some(&Value::Str(String::new()))
                    && !p.payee.named.is_empty()
                    && p.day.is_some()
                    && p.amount > 0.0
                    && !p.premium
            })
        })
        .filter_map(|n| costs.seeker(n))
        .collect();
    let (mut targets, mut items) = (Vec::new(), Vec::new());
    for (c, claim) in costs.claims.iter().enumerate() {
        let name = names.of(claim.provider);
        if claim.by.is_empty() && !name.named.is_empty() {
            items.push(Item {
                id: claim.id,
                day: claim.day,
                amounts: vec![money::whole(claim.owe)],
                name,
                at: targets.len(),
            });
            targets.push(Target::Claim(c));
        }
    }
    let mut sides = Sides {
        costs,
        targets: &targets,
        step: Step::Claims,
    };
    claims::nearest_named(&mut sides, &seekers, &items, WITHIN, work)
}

/// Takes each negative share (a claim the insurer reversed, listed as a claim of its own) off what's still counted of
/// the same provider's claims of the same day: the one of its amount first, then the others in turn
fn reversed(
    records: &Records,
    events: &IndexMap<i64, &Event>,
    claims: &mut [Claim],
    work: &mut Work,
) -> Result<(), LogicError> {
    let who = |provider: Option<&Value>, day: Option<i64>| {
        (day, lower(&join_words(&said_or_empty(provider))))
    };
    let mut backs = Vec::new();
    for (row, _) in rows_of(&records.costs, events) {
        let owe = money::of(row.get("owe"));
        if owe < 0.0 {
            work.step(1)?;
            let provider = if truthy(row.get("prov")) {
                row.get("prov")
            } else {
                row.get("title")
            };
            backs.push((who(provider, claims::day(row.get("d"))), -owe));
        }
    }
    if backs.is_empty() {
        return Ok(());
    }
    type Who = (Option<i64>, String);
    let mut of: BTreeMap<Who, Vec<usize>> = BTreeMap::new();
    let mut same: BTreeMap<(Who, i64), Vec<usize>> = BTreeMap::new();
    for (n, claim) in claims.iter().enumerate() {
        if claim.counted != 0.0 {
            work.step(1)?;
            let key = who(claim.provider, claim.day);
            of.entry(key.clone()).or_default().push(n);
            same.entry((key, money::whole(claim.owe)))
                .or_default()
                .push(n);
        }
    }
    // what of it is still to take off another
    let mut take = |n: usize, left: f64| {
        let Some(claim) = claims.get_mut(n) else {
            return (left, 0.0);
        };
        let took = left.min(claim.counted);
        claim.counted = round_to(claim.counted - took, 2);
        claim.back = round_to(claim.back + took, 2);
        (round_to(left - took, 2), claim.counted)
    };
    let mut rest = Vec::new();
    for (key, mut left) in backs {
        let whole = (key, money::whole(left));
        if let Some(n) = same.get_mut(&whole).and_then(Vec::pop) {
            left = take(n, left).0;
        }
        // one paid in part: what's paid of it comes off the others
        if left >= 0.01 {
            rest.push((whole.0, left));
        }
    }
    for (key, mut left) in rest {
        let Some(open) = of.get_mut(&key) else {
            continue;
        };
        while left >= 0.01
            && let Some(&n) = open.last()
        {
            work.step(1)?;
            let (still, counted) = take(n, left);
            left = still;
            // one with nothing left is passed for good
            if counted < 0.01 {
                open.pop();
            }
        }
    }
    Ok(())
}

/// The money of each day, for the years: a payment counted is paid (for care) or premiums, a claim's share counted and
/// what's left of a bill with no claim are not paid, and an HSA or FSA tag adds it to that too
fn flows(records: &Records, costs: &Costs) -> Vec<(String, &'static str, f64)> {
    let day = |v: Option<&Value>| first(&said_or_empty(v), 10).to_owned();
    let days: BTreeMap<i64, String> = records
        .costs
        .iter()
        .filter_map(|c| match c {
            Value::Object(c) => Some((id_of(c.get("id"))?, day(c.get("d")))),
            _ => None,
        })
        .collect();
    let tag = |hsa: Option<&Value>| match hsa {
        Some(Value::Str(tag)) => plans::FLOWS.into_iter().find(|f| *f == lower(tag)),
        _ => None,
    };
    let mut out = Vec::new();
    for p in costs.payments.iter().filter(|p| p.dup.is_none()) {
        let d = day(p.held.get("d"));
        let what = if p.premium { "premiums" } else { "paid" };
        out.push((d.clone(), what, p.amount));
        if let Some(tag) = tag(p.hsa.as_deref()) {
            out.push((d, tag, p.amount));
        }
    }
    for claim in costs.claims.iter().filter(|c| c.counted != 0.0) {
        let d = days.get(&claim.id).cloned().unwrap_or_default();
        out.push((d.clone(), "unpaidShares", claim.counted));
        out.push((d.clone(), "notPaid", claim.counted));
        if let Some(tag) = tag(claim.hsa) {
            out.push((d, tag, claim.counted));
        }
    }
    for bill in &costs.bills {
        let left = bill.left.filter(|&l| bill.claim.is_none() && l != 0.0);
        if let (Some(left), Some(Value::Str(service))) = (left, bill.get("service")) {
            out.push((service.clone(), "unpaidBills", left));
            out.push((service.clone(), "notPaid", left));
        }
    }
    out
}

/// `data["oop"]`
fn write(
    records: &Records,
    mut costs: Costs,
    typed: &[Map],
    work: &mut Work,
) -> Result<Value, LogicError> {
    let money_of_days = flows(records, &costs);
    let years = plans::years(records, typed, &money_of_days, work)?;
    let count = |n: usize| int(i64::try_from(n).unwrap_or(i64::MAX));
    let places = |places: &[usize]| Value::Array(places.iter().map(|&i| count(i)).collect());
    // a bill with a claim says what was paid of the claim, and by which payments
    for b in 0..costs.bills.len() {
        let Some(claim) = costs.share_of(b).and_then(|c| costs.claims.get(c)) else {
            continue;
        };
        work.copy(claim.by.len() * std::mem::size_of::<Value>())?;
        let (paid, by) = (claim.paid, claim.by.clone());
        if let Some(bill) = costs.bills.get_mut(b) {
            (bill.paid, bill.payments) = (paid, by);
        }
    }
    let mut payments = Vec::with_capacity(costs.payments.len());
    for p in &costs.payments {
        work.copy(p.key.len())?;
        let mut out = Map::new();
        out.insert("i", count(p.i));
        out.insert("key", text(&*p.key));
        out.insert("src", text(p.src));
        out.insert("imp", optional(p.imp));
        out.insert("hsa", work.copied(p.hsa.as_deref())?);
        out.insert("hsaFrom", p.hsa_from.map_or(Value::Null, text));
        out.insert("premium", Value::Bool(p.premium));
        out.insert("claim", optional(p.claim));
        out.insert("match", p.matched.map_or(Value::Null, text));
        out.insert("dup", p.dup.map_or(Value::Null, count));
        out.insert("twin", p.twin.map_or(Value::Null, count));
        out.insert("bill", optional(p.bill));
        out.insert("receipt", optional(p.receipt));
        out.insert("marked", Value::Bool(p.marked));
        out.insert("noClaim", Value::Bool(p.no_claim));
        payments.push(Value::Object(out));
    }
    let mut claims = Vec::with_capacity(costs.claims.len());
    for c in &costs.claims {
        work.copy(c.key.len())?;
        let mut out = Map::new();
        out.insert("id", int(c.id));
        out.insert("key", text(&*c.key));
        out.insert("owe", Value::Float(c.owe));
        out.insert("by", places(&c.by));
        out.insert("paid", Value::Float(c.paid));
        out.insert("counted", Value::Float(c.counted));
        out.insert("back", Value::Float(c.back));
        out.insert("hsa", work.copied(c.hsa)?);
        out.insert("marked", Value::Bool(c.marked));
        claims.push(Value::Object(out));
    }
    let mut plans = Vec::with_capacity(typed.len());
    for plan in typed {
        let sized = plan.iter().map(|(k, v)| k.as_str().len() + claims::size(v));
        work.copy(sized.sum())?;
        let plan = Value::Object(plan.clone());
        plans.push(plan);
    }
    let bills = costs.bills.into_iter().map(Bill::write).collect();
    let mut out = Map::new();
    out.insert("payments", Value::Array(payments));
    out.insert("claims", Value::Array(claims));
    out.insert("plans", Value::Array(plans));
    out.insert("years", Value::Array(years));
    out.insert("bills", Value::Array(bills));
    Ok(Value::Object(out))
}
