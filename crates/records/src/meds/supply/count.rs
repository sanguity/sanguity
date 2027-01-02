//! One medication's count, and a profile's

use std::borrow::Borrow;
use std::collections::{BTreeSet, HashMap, HashSet};

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Value, py_str};
use pycompat::text::strip;
use pycompat::zone::Zone;

use super::units::{Counts, Kind, Unit, Units, WINDOW, WORDS, date, parse_qty, units_basis};
use crate::Edition;
use crate::calc::units::truthy;
use crate::error::Table;
use crate::meds::doses::{Dose, Entry, PhoneDose, PhoneMed, phone_doses};
use crate::meds::held;
use crate::meds::list::strength::{Strengths, strengths};
use crate::meds::list::{self, Med, stopped_since, strength_current};
use crate::meds::schedule::{Course, Line, real, runs_on};
use crate::snapshot::ctx::Settings;
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;

/// Days before the end that a count is running low, where nothing else says
pub const LEAD: i64 = 7;
/// The profile's own days before
const LEAD_SETTING: &str = "meds.refillLead";
/// A dispense and its claim, or two sources' copies of a fill, this many days apart are one fill
const MERGE_DAYS: i64 = 3;
/// An end more than this many days ago: the count ended
const ENDED_DAYS: i64 = 30;
/// A fill's days' supply counted at most this
const CAP_DAYS: i64 = 400;
/// Different strengths of the fills a count rests on beyond which none can be told
const MANY: usize = 40;

/// A pharmacy fill of a medication
pub type Fill = list::Fill;

/// Fills as the count goes by them: a dispense and its claim made one
#[derive(Clone)]
pub struct Merged {
    pub t: String,
    /// The days' supply, in whole days
    pub supply: Option<i64>,
    /// The quantity as the records say it
    pub quantity: Option<String>,
    pub qty: Option<(f64, Unit)>,
    pub ids: Vec<i64>,
    pub pharmacies: Vec<String>,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Merged {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Merged")
    }
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn map<const N: usize>(pairs: [(&str, Value); N]) -> Map {
    pairs.into_iter().map(|(k, v)| (k.to_owned(), v)).collect()
}

impl Merged {
    pub fn write(&self) -> Map {
        let qty = self.qty.as_ref().map_or(Value::Null, |(n, unit)| {
            Value::Array(vec![Value::Float(*n), text(unit)])
        });
        self.shown(Some(qty))
    }

    /// As a count says it, without the quantity read
    fn shown(&self, qty: Option<Value>) -> Map {
        let mut out = map([
            ("t", text(&self.t)),
            ("supply", self.supply.map_or(Value::Null, int)),
            (
                "quantity",
                self.quantity.as_deref().map_or(Value::Null, text),
            ),
        ]);
        if let Some(qty) = qty {
            out.insert("qty", qty);
        }
        out.insert(
            "ids",
            Value::Array(self.ids.iter().map(|&i| int(i)).collect()),
        );
        out.insert(
            "pharmacies",
            Value::Array(self.pharmacies.iter().map(|p| text(p)).collect()),
        );
        out
    }
}

/// A days' supply as counted: whole days, at most 400; none under 1 or no number. `_days`.
fn days(value: Option<&Value>) -> Option<i64> {
    let n = match value? {
        // a whole number too large for a float is past the cap all the same
        Value::Int(Int::Big(n)) if !n.starts_with('-') => return Some(CAP_DAYS),
        Value::Str(s) => {
            let s = strip(s);
            if s.len() > 4 || !s.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            real(&Value::Int(Int::Big(s.into())))?
        }
        value => real(value)?,
    };
    if !(1.0..f64::INFINITY).contains(&n) {
        return None;
    }
    // whole days, written without a fraction and read back
    let whole: Option<i64> = n.floor().to_string().parse().ok(); // weakened: a number too large to read is over the cap
    Some(whole.map_or(CAP_DAYS, |d| d.min(CAP_DAYS)))
}

fn agree<T: PartialEq>(a: Option<&T>, b: Option<&T>) -> bool {
    a.is_none() || b.is_none() || a == b
}

/// The fills a count goes by, oldest first: none void, after `today`, or of a day there isn't; one within 3 days after
/// the one before it, whose days' supply and quantity each agree with it or one is missing, is that fill. Two strengths
/// the same day with one days' supply are one too, with the smaller quantity. `kept_fills`, `merge_fills`.
pub fn merge(fills: &[Fill], today: Date) -> Vec<Merged> {
    let mut kept: Vec<(&Fill, String, Date)> = fills
        .iter()
        .filter(|f| f.void.is_none())
        .filter_map(|f| {
            let day = date(&f.t).filter(|day| day.ordinal() <= today.ordinal())?;
            Some((f, f.id.to_string(), day))
        })
        .collect();
    kept.sort_by(|a, b| (&a.0.t, &a.1).cmp(&(&b.0.t, &b.1)));
    let mut out: Vec<Merged> = Vec::new();
    // the pharmacies of the last of them
    let mut named: BTreeSet<String> = BTreeSet::new();
    let mut before: Option<Date> = None;
    for (f, _, day) in kept {
        let quantity = f.quantity.clone().filter(|q| !q.is_empty());
        let x = Merged {
            t: f.t.clone(),
            supply: days(f.supply.as_ref()),
            qty: quantity.as_deref().and_then(parse_qty),
            quantity,
            ids: vec![f.id],
            pharmacies: f
                .pharmacy
                .iter()
                .filter(|p| !p.is_empty())
                .cloned()
                .collect(),
        };
        if let (Some(prev), Some(since)) = (out.last_mut(), before) {
            let gap = day.ordinal() - since.ordinal();
            let two = gap == 0
                && prev.supply.is_some()
                && prev.supply == x.supply
                && !agree(prev.qty.as_ref(), x.qty.as_ref());
            if (0..=MERGE_DAYS).contains(&gap)
                && agree(prev.supply.as_ref(), x.supply.as_ref())
                && (two || agree(prev.qty.as_ref(), x.qty.as_ref()))
            {
                if two {
                    // the smaller quantity, none when the units differ
                    if let (Some(a), Some(b)) = (&prev.qty, &x.qty) {
                        if a.1 != b.1 {
                            (prev.quantity, prev.qty) = (None, None);
                        } else if b.0 < a.0 {
                            (prev.quantity, prev.qty) = (x.quantity, x.qty);
                        }
                    }
                } else {
                    prev.supply = prev.supply.or(x.supply);
                    prev.quantity = prev.quantity.take().or(x.quantity);
                    prev.qty = prev.qty.take().or(x.qty);
                }
                prev.ids.extend(x.ids);
                for p in x.pharmacies {
                    if named.insert(p.clone()) {
                        prev.pharmacies.push(p);
                    }
                }
                continue;
            }
        }
        named = x.pharmacies.iter().cloned().collect();
        before = Some(day);
        out.push(x);
    }
    out
}

/// The days basis: the day after the last one the fills cover
struct Days<'a> {
    end: Date,
    fill: &'a Merged,
    carried: i64,
}

/// `days_basis`: fills more than 400 days before the latest are left out, one without a days' supply counts the
/// person's usual one, and an early refill carries what was left, at most its own days.
fn days_basis<'a>(fills: &'a [Merged], usual: Option<&Value>) -> Option<Days<'a>> {
    let usual = match usual {
        Some(Value::Str(_)) => None,
        usual => days(usual),
    };
    let first = (date(&fills.last()?.t)?.ordinal() - WINDOW).max(1);
    let mut got: Option<Days<'a>> = None;
    for fill in fills {
        let (Some(day), Some(of)) = (date(&fill.t), fill.supply.or(usual)) else {
            continue;
        };
        if day.ordinal() < first {
            continue;
        }
        let carried = got
            .as_ref()
            .map_or(0, |g| (g.end.ordinal() - day.ordinal()).max(0).min(of));
        let Some(end) = Date::from_ordinal(day.ordinal() + carried + of) else {
            continue;
        };
        got = Some(Days { end, fill, carried });
    }
    got
}

/// The basis that isn't shown
#[derive(Clone)]
pub struct Other {
    pub basis: &'static str,
    pub end: Option<String>,
    pub left: Option<Value>,
    pub unit: Option<Unit>,
}

/// A note on a count
#[derive(Clone)]
pub enum Noted {
    /// The dose changed on a day after the fill, as the "records" or the "schedule" have it
    DoseChanged { t: String, by: &'static str },
    /// Some doses logged are in another unit
    UnitsOther,
}

/// One medication's estimate
#[derive(Clone)]
pub struct Supply {
    pub key: String,
    pub name: String,
    /// "days", "units", "count" (units counted from a count) or "none"
    pub basis: &'static str,
    /// The first day not covered
    pub end: Option<String>,
    pub days_left: Option<i64>,
    pub left: Option<Value>,
    pub unit: Option<Unit>,
    /// The shown basis's latest fill
    pub fill: Option<Merged>,
    /// Days carried into it from the fill before
    pub carried: Option<i64>,
    pub low: bool,
    /// The count ended more than 30 days ago
    pub ended: bool,
    pub lead: Value,
    pub other: Option<Other>,
    pub notes: Vec<Noted>,
    pub why_none: Option<&'static str>,
    pub remind: bool,
    pub off: bool,
    /// It rests on a strength the records have since stopped: `Some(true)` where they don't tell whether that was
    /// before or after
    pub waits: Option<bool>,
    /// Something it rests on can't be read: what is left isn't known, and that it isn't low doesn't mean there is
    /// enough
    pub unread: bool,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Supply {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Supply")
    }
}

fn maybe(s: Option<&str>) -> Value {
    s.map_or(Value::Null, text)
}

impl Other {
    fn write(&self) -> Value {
        Value::Object(map([
            ("basis", text(self.basis)),
            ("end", maybe(self.end.as_deref())),
            ("left", self.left.clone().unwrap_or(Value::Null)),
            ("unit", maybe(self.unit.as_deref())),
        ]))
    }
}

impl Noted {
    fn write(&self) -> Value {
        Value::Object(match self {
            Noted::DoseChanged { t, by } => map([
                ("code", text("dose_changed")),
                ("t", text(t)),
                ("by", text(by)),
            ]),
            Noted::UnitsOther => map([("code", text("units_other"))]),
        })
    }
}

impl Supply {
    pub fn write(&self) -> Map {
        let mut out = map([
            ("key", text(&self.key)),
            ("name", text(&self.name)),
            ("basis", text(self.basis)),
            ("end", maybe(self.end.as_deref())),
            ("days_left", self.days_left.map_or(Value::Null, int)),
            ("left", self.left.clone().unwrap_or(Value::Null)),
            ("unit", maybe(self.unit.as_deref())),
            (
                "fill",
                self.fill
                    .as_ref()
                    .map_or(Value::Null, |f| Value::Object(f.shown(None))),
            ),
            ("low", Value::Bool(self.low)),
            ("ended", Value::Bool(self.ended)),
            ("lead", self.lead.clone()),
            (
                "other",
                self.other.as_ref().map_or(Value::Null, Other::write),
            ),
            (
                "notes",
                Value::Array(self.notes.iter().map(Noted::write).collect()),
            ),
            ("why_none", maybe(self.why_none)),
            ("remind", Value::Bool(self.remind)),
            ("off", Value::Bool(self.off)),
        ]);
        if let Some(carried) = self.carried {
            out.insert("carried", int(carried));
        }
        if let Some(unsure) = self.waits {
            out.insert("waits", Value::Bool(true));
            if unsure {
                out.insert("unsure", Value::Bool(true));
            }
        }
        if self.unread {
            out.insert("unread", Value::Bool(true));
        }
        out
    }
}

fn why(code: &str) -> Option<&'static str> {
    WORDS
        .iter()
        .find(|(c, _)| *c == code)
        .map(|&(_, said)| said)
}

/// The day a change's stamp falls on in `zone`
fn stamp_day(at: i64, zone: &Zone) -> Option<Date> {
    const DAY: i64 = 86_400;
    // 1970-01-01's ordinal
    let date = Date::from_ordinal(at.div_euclid(DAY).checked_add(719_163)?)?;
    let second = at.rem_euclid(DAY);
    let utc = DateTime {
        date,
        hour: u8::try_from(second / 3600).ok()?,
        minute: u8::try_from(second / 60 % 60).ok()?,
        second: u8::try_from(second % 60).ok()?,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    zone.local(&utc).map(|there| there.date)
}

/// The notes for a dose change after a fill's day: the records' and the schedule's, the earliest of each. `_changed`.
fn changed<L: Borrow<Line>>(
    med: &Med,
    lines: &[L],
    after: Date,
    today: Date,
    zone: &Zone,
) -> Vec<Noted> {
    let (after, today) = (after.ordinal(), today.ordinal());
    let since = |d: &Date| after < d.ordinal() && d.ordinal() <= today;
    let mut notes = Vec::new();
    let records = med
        .changes
        .iter()
        .filter(|c| date(&c.t).is_some_and(|d| since(&d)));
    if let Some(t) = records.map(|c| &c.t).min() {
        notes.push(Noted::DoseChanged {
            t: t.clone(),
            by: "records",
        });
    }
    let mut first: Option<Date> = None;
    let mut seen = |d: Date| {
        if first.is_none_or(|f| d.ordinal() < f.ordinal()) {
            first = Some(d);
        }
    };
    for line in lines.iter().map(Borrow::borrow) {
        if let Some(from) = line.from.as_deref().and_then(date).filter(since) {
            seen(from);
        }
        let until = line.until.as_deref().and_then(date).map(|d| d.ordinal());
        if let Some(until) = until.filter(|&u| after <= u && u < today)
            && let Some(over) = Date::from_ordinal(until + 1)
        {
            seen(over);
        }
        if let Some(d) = line
            .changed
            .and_then(|at| stamp_day(at, zone))
            .filter(since)
        {
            seen(d);
        }
    }
    if let Some(first) = first {
        notes.push(Noted::DoseChanged {
            t: first.isoformat(),
            by: "schedule",
        });
    }
    notes
}

/// Whether a count from the day `since` is of a strength stopped after it, or may be: none where it isn't, else
/// whether that can't be told. `_waits`.
fn waits<L: Borrow<Line>>(
    med: &Med,
    lines: &[L],
    since: &str,
    fill: Option<&Merged>,
    today: Date,
) -> Option<bool> {
    let ended = med.ended.as_ref().map(|e| e.day.as_str())?;
    let course = Course::of(med, &[]);
    if ended.is_empty()
        || ended > today.isoformat().as_str()
        || lines.iter().any(|l| runs_on(l.borrow(), &course))
    {
        return None;
    }
    let ids: HashSet<i64> = fill.map_or(&[][..], |f| &f.ids).iter().copied().collect();
    // each strength once, by the last of its titles
    let (mut titles, mut seen) = (Vec::<(Strengths, &str)>::new(), HashSet::new());
    for f in med.fills.iter().filter(|f| ids.contains(&f.id)) {
        if !seen.insert(f.title.as_str()) {
            continue;
        }
        let of = strengths(&f.title);
        match titles.iter_mut().find(|(s, _)| *s == of) {
            Some((_, title)) => *title = &f.title,
            None => titles.push((of, &f.title)),
        }
        if titles.len() > MANY {
            return Some(true); // no real fill: can't be told
        }
    }
    if titles.iter().any(|(_, t)| strength_current(med, t, today)) {
        return None;
    }
    let said: Vec<Option<bool>> = match date(since) {
        _ if since <= ended => vec![Some(true)],
        Some(since) => titles
            .iter()
            .map(|(_, t)| stopped_since(med, t, since, today))
            .collect(),
        None => return None,
    };
    if said.contains(&Some(true)) {
        Some(false)
    } else {
        said.contains(&None).then_some(true)
    }
}

/// The person's own number of days before, where it's above 0
fn own_lead(value: Option<&Value>) -> Option<Value> {
    match value? {
        v @ Value::Int(Int::Small(n)) if *n > 0 => Some(v.clone()),
        v @ Value::Int(Int::Big(n)) if !n.starts_with('-') => Some(v.clone()),
        _ => None,
    }
}

/// Whether `days` is at most the lead
fn within(days: i64, lead: &Value) -> bool {
    match lead {
        Value::Int(Int::Small(lead)) => days <= *lead,
        _ => true,
    }
}

/// A medication's own numbers, and what a count of it would rest on and can't be read
#[derive(Clone, Copy, Default)]
pub struct Own<'a> {
    pub numbers: Option<&'a Value>,
    /// They may be in a row that can't be read, which may hold a count too
    pub lost: bool,
    /// That row may ask to be reminded
    pub asked: bool,
    /// A schedule line of it, or one that may be, was left out
    pub line: bool,
    /// Some of the phone's doses can't be read
    pub phone: bool,
    /// Nor one of the doses typed, or one that may be its
    pub dose: bool,
    /// Nor a record or an entry it is made of, or one that may be its
    pub record: bool,
    /// Nor the profile's days before
    pub lead: bool,
}

/// The type's name only: it holds what a person typed
impl std::fmt::Debug for Own<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Own")
    }
}

/// A switch of the person's own numbers, which a form saves as yes or no; none where it holds something else
fn switched(value: Option<&Value>) -> Option<bool> {
    match value {
        None | Some(Value::Null) => Some(false),
        Some(Value::Bool(on)) => Some(*on),
        Some(_) => None,
    }
}

/// The person's own numbers without which a count is made by others
const ODD: [&str; 3] = ["usual_days", "usual_qty", "lead"];

/// Whether what the person's own numbers hold at `key` is what a form keeps there, or nothing
fn readable(held: &Map, key: &str) -> bool {
    let mut of_key = held::NUMBERS.iter().filter(|(name, _)| *name == key);
    of_key.all(|field| held::whole(held, &[*field]))
}

/// One medication's estimate from its fills, its schedule lines, its doses logged and the person's own numbers for it.
/// The earlier end of the days and units bases is shown; a count on or after the latest fill, whatever its end; an end
/// beats none; a tie goes to the days basis. Where the schedule can't be counted for what can't be read, the fills' days
/// don't stand in for a count that is later, or may be. `count`.
pub fn count<L: Borrow<Line>, D: Borrow<Entry>>(
    med: &Med,
    lines: &[L],
    doses: &[D],
    today: Date,
    own: Own<'_>,
    lead: i64,
    zone: &Zone,
) -> Supply {
    let held = match own.numbers {
        Some(Value::Object(own)) => Some(own),
        _ => None,
    };
    let of = |key: &str| held.and_then(|held| held.get(key));
    let fills = merge(&med.fills, today);
    // what a lost row may ask is asked only where a count could be made
    let may_ask = own.asked && !(fills.is_empty() && lines.is_empty());
    let remind = switched(of("remind")).filter(|on| *on || !may_ask);
    let off = switched(of("off"));
    let own_lead = own_lead(of("lead"));
    let odd = ODD
        .iter()
        .any(|key| !held.is_none_or(|held| readable(held, key)))
        || own.lead && own_lead.is_none();
    let lead = own_lead.unwrap_or_else(|| int(lead));
    let mut out = Supply {
        key: med.key.clone(),
        name: med.name.clone(),
        basis: "none",
        end: None,
        days_left: None,
        left: None,
        unit: None,
        fill: None,
        carried: None,
        low: false,
        ended: false,
        lead,
        other: None,
        notes: Vec::new(),
        why_none: None,
        // one that can't be read may be on, and what isn't known to be turned off is counted
        remind: remind.unwrap_or(true),
        off: off.unwrap_or(false),
        waits: None,
        unread: false,
    };
    if out.off {
        return out;
    }
    let mut counts = Counts::of(of("counts"), today);
    counts.undated |= own.lost;
    let line = own.line || lines.iter().any(|l| l.borrow().uncounted());
    let by_units = match line {
        true => None,
        false => units_basis(&fills, lines, med, doses, today, of("usual_qty"), &counts),
    };
    // without a schedule no count is made of one
    let lost = line || !lines.is_empty() && counts.unread();
    let filled = fills.last().and_then(|f| date(&f.t));
    let later = counts.undated
        || counts
            .latest
            .zip(filled)
            .is_some_and(|(c, f)| c.ordinal() >= f.ordinal());
    let by_days = match by_units.is_none() && lost && later {
        true => None,
        false => days_basis(&fills, of("usual_days")),
    };
    out.unread = lost
        || own.lost
        || own.record
        || odd
        || remind.is_none()
        || off.is_none()
        || own.phone && by_units.is_some()
        || own.dose && !lines.is_empty();
    let dd = by_days.as_ref().map(|d| Other {
        basis: "days",
        end: Some(d.end.isoformat()),
        left: None,
        unit: None,
    });
    // none left below nothing is said as a whole 0
    let left = |u: &Units| u.left.map_or_else(|| int(0), Value::Float);
    let uu = by_units.as_ref().map(|u| Other {
        basis: if u.from.1 == Kind::Count {
            "count"
        } else {
            "units"
        },
        end: u.end.map(|d| d.isoformat()),
        left: Some(left(u)),
        unit: Some(u.unit.clone()),
    });
    let counted = by_days
        .as_ref()
        .zip(by_units.as_ref())
        .is_some_and(|(d, u)| {
            u.from.1 == Kind::Count
                && date(&d.fill.t).is_some_and(|t| u.from.0.ordinal() >= t.ordinal())
        });
    let earlier = dd
        .as_ref()
        .zip(uu.as_ref())
        .is_some_and(|(d, u)| u.end.as_ref().is_some_and(|end| Some(end) < d.end.as_ref()));
    let units_shown = dd.is_none() || counted || earlier;
    let (shown, other) = if units_shown { (uu, dd) } else { (dd, uu) };
    let Some(shown) = shown else {
        // the reason is that something can't be read, where something can't
        if !out.unread {
            out.why_none = why(if fills.is_empty() {
                "no_fill"
            } else {
                "no_amount"
            });
        }
        return out;
    };
    if let Some(u) = &by_units {
        out.left = Some(left(u));
        out.unit = Some(u.unit.clone());
    }
    // the fill the shown basis rests on, and the day it counts from
    let (fill, since, after) = match (&by_units, &by_days) {
        (Some(u), _) if units_shown => {
            let from = u.from.0.isoformat();
            let upto = |f: &&Merged| match u.from.1 {
                Kind::Fill => f.t == from,
                Kind::Count => f.t <= from,
            };
            let fill = fills.iter().rev().find(upto);
            let after = fill.and_then(|f| date(&f.t)).unwrap_or(u.from.0);
            (fill, from, after)
        }
        (_, Some(d)) => {
            out.carried = (d.carried != 0).then_some(d.carried);
            let after = date(&d.fill.t).unwrap_or(today);
            (Some(d.fill), d.fill.t.clone(), after)
        }
        // one of the two is shown
        _ => return out,
    };
    out.basis = shown.basis;
    out.end = shown.end;
    out.other = other;
    out.fill = fill.cloned();
    if let Some(end) = out.end.as_deref().and_then(date) {
        let left = end.ordinal() - today.ordinal();
        out.days_left = Some(left);
        out.ended = left < -ENDED_DAYS;
        out.low = !out.ended && within(left, &out.lead);
    }
    out.waits = waits(med, lines, &since, fill, today);
    out.notes = changed(med, lines, after, today, zone);
    if by_units.is_some_and(|u| u.other_unit) {
        out.notes.push(Noted::UnitsOther);
    }
    out
}

/// What a profile's counts are made of
#[derive(Clone, Copy)]
pub struct Profile<'a> {
    pub medications: &'a [Med],
    /// Every schedule line
    pub lines: &'a [Line],
    /// The doses typed
    pub doses: &'a [Dose],
    pub phone: &'a [PhoneDose],
    /// The records' "supply": the person's own numbers, by medication
    pub own: &'a [Value],
    pub unread: Unread<'a>,
}

/// What a profile's counts would be made of and can't be read, beside what is listed and says so itself:
/// [`crate::assemble::Assembled::uncounted`]
#[derive(Clone, Copy, Default)]
pub struct Unread<'a> {
    /// The schedule lines left out, or whose amounts were, each by its row and the medication it names
    pub lines: &'a [(i64, Option<String>)],
    /// Lines left out for a column beside what they say, which may be any medication's, and whose rows aren't known
    pub line: bool,
    /// The rows of the person's own numbers left out
    pub own: &'a [i64],
    /// Those left out for a column beside what they say
    pub numbers: bool,
    /// The typed doses left out, which may be any medication's
    pub doses: &'a [i64],
    /// Those left out for a column beside what they say
    pub dose: bool,
    /// Some of the phone's doses
    pub phone: bool,
    /// The records and entries a medication is made of
    pub records: &'a [Lost],
    /// The profile's days before: [`lead_unread`]
    pub lead: bool,
}

/// A row of which something a medication is made of can't be read
#[derive(Clone, PartialEq, Eq)]
pub struct Lost {
    pub table: Table,
    /// None where not even that is told
    pub id: Option<i64>,
    /// The medication it is of; none where it may be any
    pub med: Option<String>,
}

/// The row alone: the key is a medicine's name
impl std::fmt::Debug for Lost {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Lost({}, {:?})", self.table.0, self.id)
    }
}

/// The type's name only: it holds medicines' names
impl std::fmt::Debug for Unread<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Unread")
    }
}

/// The clock a server reads the phone's doses on, by its name: the watch's own, UTC where it says none
fn clock_named(watch: &Value) -> String {
    let named = match watch {
        Value::Object(watch) => watch.get("tz").filter(|tz| truthy(Some(tz))),
        _ => None,
    };
    named.map_or_else(|| "UTC".to_owned(), py_str)
}

/// Whether the watch summary has a dose that can't be read, or one taken of which not all can. One said to be neither
/// taken nor skipped is read, and is no dose. A server reads none of them on a clock it doesn't know
pub fn doses_unread(watch: &Value, edition: Edition) -> bool {
    let counts = |row: &&Value| match row {
        Value::Array(row) => match row.get(2) {
            Some(Value::Str(status)) => status == "taken" || status == "skipped",
            _ => true,
        },
        _ => true,
    };
    match watch {
        Value::Object(summary) => match summary.get("med_doses") {
            None | Some(Value::Null) => false,
            Some(Value::Array(rows)) => {
                let sent = rows.iter().filter(counts).count();
                let whole = |row: &Value| match row {
                    Value::Array(row) => held::phone_dose(row, false),
                    _ => false,
                };
                sent > phone_doses(watch, None).len()
                    || !rows.iter().all(whole)
                    || sent > 0
                        && edition == Edition::Server
                        && Zone::named(&clock_named(watch)).is_none()
            }
            Some(_) => true,
        },
        _ => false,
    }
}

/// The phone's doses of a watch summary as [`estimate`] reads them
pub fn phoned(watch: &Value, edition: Edition, reader: &Zone) -> Vec<PhoneDose> {
    // a server reads them on the watch's own clock, UTC where it says none
    let theirs = match edition {
        Edition::Phone => None,
        Edition::Server => match Zone::named(&clock_named(watch)) {
            Some(zone) => Some(zone),
            None => return Vec::new(),
        },
    };
    phone_doses(watch, Some(theirs.as_ref().unwrap_or(reader)))
}

/// The profile's days before, of its setting `meds.refillLead`
pub fn lead_of(settings: &Settings) -> i64 {
    match settings.get(LEAD_SETTING) {
        Some(Value::Int(Int::Small(n))) => *n,
        _ => LEAD,
    }
}

/// Whether the profile's own days before, `meds.refillLead`, can't be read: what is stored isn't a whole number from 1
/// to 60, or a setting was left out and may be it. [`lead_of`] gives a number all the same
pub fn lead_unread(rows: &Rows, profile: Option<i64>) -> bool {
    let unread = |column| rows.unread.of("settings", column) > 0;
    let mut stored = rows.settings.iter().filter(|row| {
        &*row.key == LEAD_SETTING
            && row.user_id.is_none()
            && (row.profile_id.is_none() || row.profile_id == profile)
    });
    ["id", "key", "profile_id", "user_id"]
        .map(unread)
        .contains(&true)
        || stored.any(|row| {
            let (held, column) = match &row.sealed {
                Some(sealed) => (Some(sealed), "sealed"),
                None => (row.value.as_ref(), "value"),
            };
            held.is_some_and(|held| match held {
                Value::Null => unread(column),
                held => !held::lead(held),
            })
        })
}

/// The medication a row of the person's own numbers is of
fn med_of(row: &Value) -> Option<&str> {
    match row {
        Value::Object(row) => match row.get("med") {
            Some(Value::Str(med)) if !med.is_empty() => Some(med),
            _ => None,
        },
        _ => None,
    }
}

/// The person's own numbers by medication, the later of two rows standing
fn own_rows(own: &[Value]) -> HashMap<&str, &Value> {
    own.iter()
        .filter_map(|row| Some((med_of(row)?, row)))
        .collect()
}

/// [`count`] of each current medication, with its own lines and doses: the typed by its key, the phone's by their
/// name. `zone`: the one a change's stamp is a day of. `estimate`.
pub fn estimate(of: &Profile<'_>, today: Date, lead: i64, zone: &Zone) -> Vec<Supply> {
    let mut doses: HashMap<String, Vec<Entry>> = HashMap::new();
    for d in of.doses {
        if let Value::Str(med) = &d.med {
            doses.entry(med.clone()).or_default().push(d.into());
        }
    }
    if !of.phone.is_empty() {
        let mut named = PhoneMed::new(of.medications, today);
        for d in of.phone {
            let day = pycompat::text::first(&d.t, 10);
            let key = named.key(&d.name, (!day.is_empty()).then_some(day));
            doses.entry(key).or_default().push(d.into());
        }
    }
    let mut lines: HashMap<&str, Vec<&Line>> = HashMap::new();
    for line in of.lines {
        if let Some(med) = &line.med {
            lines.entry(med).or_default().push(line);
        }
    }
    let own = own_rows(of.own);
    // a row that doesn't say whose it is may be any medication's: numbers may be of one that has no others
    let any_own = own_left_out(of) || of.own.iter().any(|row| med_of(row).is_none());
    let any_asks = own_left_out(of) || of.own.iter().any(|row| med_of(row).is_none() && asks(row));
    let any_line = of.unread.line || of.lines.iter().any(|l| l.med.is_none() && l.uncounted());
    let left_out = |key: &str| {
        let mut lines = of.unread.lines.iter();
        any_line || lines.any(|(_, med)| med.as_deref().is_none_or(|med| med == key))
    };
    let any_dose = of.unread.dose || !of.unread.doses.is_empty() || of.doses.iter().any(of_anyone);
    let lost = of.doses.iter().filter(|dose| dose.unread);
    let lost: HashSet<&str> = lost
        .filter_map(|dose| match &dose.med {
            Value::Str(med) => Some(med.as_str()),
            _ => None,
        })
        .collect();
    let mut out: Vec<Supply> = Vec::new();
    // two of one key, as only a damaged row makes: the later count, in the first's place
    let mut places: HashMap<&str, usize> = HashMap::new();
    for med in of.medications {
        let key = med.key.as_str();
        // one that isn't current may be, where that rests on what can't be read: told of where it is asked for
        let record = lost_record(of, key);
        let may_be = || record && own.get(key).is_some_and(|row| asks(row));
        if key.is_empty() || !list::current(med, today) && !may_be() {
            continue;
        }
        let counted = count(
            med,
            lines.get(key).map_or(&[][..], Vec::as_slice),
            doses.get(key).map_or(&[][..], Vec::as_slice),
            today,
            Own {
                numbers: own.get(key).copied(),
                lost: any_own && !own.contains_key(key),
                asked: any_asks && !own.contains_key(key),
                line: left_out(key),
                phone: of.unread.phone,
                dose: any_dose || lost.contains(key),
                record,
                lead: of.unread.lead,
            },
            lead,
            zone,
        );
        match places.get(key).and_then(|&i| out.get_mut(i)) {
            Some(place) => *place = counted,
            None => {
                places.insert(key, out.len());
                out.push(counted);
            }
        }
    }
    // nor is one there at all where its only record can't be read
    for row in of.own.iter().filter(|row| asks(row)) {
        if let Some(key) = med_of(row)
            && lost_record(of, key)
            && !of.medications.iter().any(|med| med.key == key)
            && !out.iter().any(|e| e.key == key)
        {
            out.push(missing(key, row, today, lead));
        }
    }
    out
}

/// Whether rows of the person's own numbers were left out, which may say anything of any medication
fn own_left_out(of: &Profile<'_>) -> bool {
    of.unread.numbers || !of.unread.own.is_empty()
}

/// Whether whose a typed dose is can't be read
fn of_anyone(dose: &Dose) -> bool {
    !matches!(&dose.med, Value::Null) && !matches!(&dose.med, Value::Str(med) if !med.is_empty())
}

/// Whether something the medication of this key is made of, or may be, can't be read
fn lost_record(of: &Profile<'_>, key: &str) -> bool {
    let mut lost = of.unread.records.iter();
    lost.any(|lost| lost.med.as_deref().is_none_or(|med| med == key))
}

/// The count of a medication that isn't listed, of the person's own numbers for it alone
fn missing(key: &str, row: &Value, today: Date, lead: i64) -> Supply {
    let mut med = Med::default();
    key.clone_into(&mut med.key);
    if let Value::Object(row) = row
        && let Some(Value::Str(name)) = row.get("name")
    {
        med.name.clone_from(name);
    }
    let own = Own {
        numbers: Some(row),
        record: true,
        ..Own::default()
    };
    let (lines, doses): (&[&Line], &[Entry]) = (&[], &[]);
    count(&med, lines, doses, today, own, lead, &Zone::utc())
}

/// Whether the person is to be told that a count they asked to be reminded of can't be made, or not wholly: beside
/// [`remind_day`], which goes by what of it can
pub fn remind_unread(e: &Supply) -> bool {
    e.remind && !e.off && e.unread
}

/// Whether the person asked to be reminded of any count, or may have
pub(crate) fn asked(of: &Profile<'_>) -> bool {
    own_left_out(of) || of.own.iter().any(asks)
}

/// Whether a row of the person's own numbers asks to be reminded of its count
fn asks(row: &Value) -> bool {
    match row {
        Value::Object(row) => {
            switched(row.get("remind")) != Some(false) && switched(row.get("off")) != Some(true)
        }
        _ => false,
    }
}

/// The rows that the counts of these medications can't be made for, or not wholly: the schedule lines of `listed` and
/// those left out, the person's own numbers, the typed doses and what the medications are made of, each by its table
/// and its id
pub(crate) fn unread_rows(
    listed: &[Value],
    of: &Profile<'_>,
    meds: &HashSet<&str>,
    today: Date,
) -> Vec<(Table, i64)> {
    let id_of = |row: &Value| match row {
        Value::Object(row) => match row.get("id") {
            Some(Value::Int(Int::Small(id))) => Some(*id),
            _ => None,
        },
        _ => None,
    };
    let theirs = |med: Option<&str>| match med {
        Some(med) => meds.contains(med),
        None => !meds.is_empty(),
    };
    let line = |row: &Value| {
        let line = Line::of(row).filter(Line::uncounted)?;
        theirs(line.med.as_deref()).then(|| id_of(row)).flatten()
    };
    let mut lines: Vec<i64> = listed.iter().filter_map(line).collect();
    let left = of.unread.lines.iter();
    lines.extend(
        left.filter(|(_, med)| theirs(med.as_deref()))
            .map(|(id, _)| id),
    );
    lines.sort_unstable();
    lines.dedup();
    let numbers = |row: &Value| {
        let Value::Object(held) = row else {
            return None;
        };
        let switches = ["remind", "off"];
        let odd = switches.iter().chain(&ODD).any(|key| !readable(held, key))
            || Counts::of(held.get("counts"), today).unread();
        match med_of(row) {
            Some(med) if !odd || !meds.contains(med) => None,
            _ => id_of(row),
        }
    };
    let mut own: Vec<i64> = of.own.iter().filter_map(numbers).collect();
    own.extend(of.unread.own);
    let named =
        |table: &'static str, ids: Vec<i64>| ids.into_iter().map(move |id| (Table(table), id));
    let mut out: Vec<(Table, i64)> = named("med_reminders", lines).collect();
    out.extend(named("med_supply", own));
    out.extend(rest_unread(of, &theirs));
    out
}

/// The typed doses, and the records and entries a medication is made of, that can't be read, of medications `theirs`
/// says: one that doesn't say whose it is has none
fn rest_unread(of: &Profile<'_>, theirs: &dyn Fn(Option<&str>) -> bool) -> Vec<(Table, i64)> {
    let doses = of.doses.iter().filter(|dose| match &dose.med {
        Value::Str(med) if !med.is_empty() => dose.unread && theirs(Some(med)),
        _ => (dose.unread || of_anyone(dose)) && theirs(None),
    });
    let records = of.unread.records.iter();
    let records = records.filter(|lost| theirs(lost.med.as_deref()));
    let left = of.unread.doses.iter().filter(|_| theirs(None));
    let doses = doses.map(|dose| dose.id).chain(left.copied());
    let mut out: Vec<(Table, i64)> = doses.map(|id| (Table("med_doses"), id)).collect();
    out.extend(records.filter_map(|lost| Some((lost.table, lost.id?))));
    out
}

/// The typed doses, and the records and entries a medication is made of, that can't be read, whosever they are
pub fn rows_unread(of: &Profile<'_>) -> Vec<(Table, i64)> {
    rest_unread(of, &|_| true)
}

/// The day a count is in the calendar: its lead of days before its end, or `today` once those have begun; none with
/// Remind me off, the count turned off, no end, an end before today, or a count that waits. `remind_day`.
pub fn remind_day(e: &Supply, today: Date) -> Option<Date> {
    if !e.remind || e.off || e.waits.is_some() {
        return None;
    }
    let end = date(e.end.as_deref()?).filter(|end| end.ordinal() >= today.ordinal())?;
    let lead = match &e.lead {
        Value::Int(Int::Small(n)) if *n >= 0 => *n,
        Value::Int(Int::Big(n)) if !n.starts_with('-') => i64::MAX,
        _ => LEAD,
    };
    let before = Date::from_ordinal(end.ordinal().saturating_sub(lead));
    Some(
        before
            .filter(|d| d.ordinal() > today.ordinal())
            .unwrap_or(today),
    )
}

/// The medications whose reminder's day is `today`, soonest end first: each `{key, name, end}`; then those of
/// [`remind_unread`], by their key: each `{key, name, unread}`, which is true. The counts are made only when some row
/// has Remind me on. `remind_due`.
pub fn remind_due(of: &Profile<'_>, today: Date, lead: i64, zone: &Zone) -> Vec<Value> {
    if !asked(of) {
        return Vec::new();
    }
    let counts = estimate(of, today, lead, zone);
    let mut unread: Vec<(String, String)> = counts
        .iter()
        .filter(|e| remind_unread(e))
        .map(|e| (e.key.clone(), e.name.clone()))
        .collect();
    unread.sort();
    let mut due: Vec<(String, String, String)> = counts
        .into_iter()
        .filter(|e| remind_day(e, today).is_some_and(|d| d.ordinal() == today.ordinal()))
        .filter_map(|e| Some((e.end?, e.key, e.name)))
        .collect();
    due.sort();
    let due = due.into_iter().map(|(end, key, name)| {
        Value::Object(map([
            ("key", text(&key)),
            ("name", text(&name)),
            ("end", text(&end)),
        ]))
    });
    let unread = unread.into_iter().map(|(key, name)| {
        Value::Object(map([
            ("key", text(&key)),
            ("name", text(&name)),
            ("unread", Value::Bool(true)),
        ]))
    });
    due.chain(unread).collect()
}
