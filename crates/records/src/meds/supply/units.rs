//! Quantities and units, and the units basis: a fill's quantity against what the schedule gives each day

use std::borrow::Borrow;
use std::collections::HashMap;

use pycompat::date::Date;
use pycompat::json::{Int, Value};
use pycompat::number::parse_float;
use pycompat::text::{decimal, is_space, join_words, lower, strip};

use super::count::Merged;
use crate::calc::units::truthy;
use crate::meds::doses::{Entry, Timetable};
use crate::meds::list::{Med, gaps};
use crate::meds::schedule::{Course, Line, real};

/// A unit as the count compares it ([`norm_unit`])
pub type Unit = String;

const AMOUNT_MAX: f64 = 100_000.0;
const UNIT_MAX: usize = 40;
/// Days: fills older than this before the latest kept one are left out of the chain
pub(super) const WINDOW: i64 = 400;

/// Every sentence a count can give
pub const WORDS: [(&str, &str); 6] = [
    ("no_fill", "No fill in the records"),
    (
        "no_amount",
        "The fills don't give a days' supply or quantity",
    ),
    ("dose_changed", "The dose changed on {day}, after this fill"),
    (
        "units_other",
        "Some doses logged are in another unit and aren't counted",
    ),
    ("ended", "Counted to {day}; no fill in the records since"),
    ("running_low", "Running low"),
];

/// A unit in lower case with single spaces, the pharmacy's and the schedule's words for one thing made one. `norm_unit`.
pub fn norm_unit(unit: &str) -> Unit {
    let unit = join_words(&lower(unit));
    match unit.as_str() {
        "tab" | "tabs" | "tablet" | "tablets" | "{tbl}" | "tbl" => "tablet",
        "cap" | "caps" | "capsule" | "capsules" | "{cap}" => "capsule",
        "ea" | "each" | "{each}" | "unit" | "units" => "each",
        "puff" | "puffs" | "actuation" | "{actuat}" => "puff",
        _ => return unit,
    }
    .to_owned()
}

/// [`norm_unit`] of a value: "" for one that is no text
pub(super) fn unit_of(value: Option<&Value>) -> Unit {
    match value {
        Some(Value::Str(unit)) => norm_unit(unit),
        _ => String::new(),
    }
}

/// A fill's quantity ("60 TAB") as an amount and a unit; none without a unit, with an amount that isn't above 0 and at
/// most 100000, or with a unit over 40 characters. `parse_qty`.
pub fn parse_qty(text: &str) -> Option<(f64, Unit)> {
    let chars: Vec<char> = text.chars().collect();
    let at = |i: usize| chars.get(i).copied();
    let digit = |i: usize| at(i).is_some_and(|c| decimal(c).is_some());
    let past = |mut i: usize, space: bool| {
        while at(i).is_some_and(|c| {
            if space {
                is_space(c)
            } else {
                decimal(c).is_some()
            }
        }) {
            i += 1;
        }
        i
    };
    let start = past(0, true);
    let mut end = past(start, false);
    if !(1..=6).contains(&(end - start)) {
        return None;
    }
    if at(end) == Some('.') && digit(end + 1) {
        let after = past(end + 1, false);
        if after - end - 1 > 4 {
            return None;
        }
        end = after;
    }
    // not one of a longer run of digits, nor one written with an exponent
    let exponent = matches!(at(end), Some('e' | 'E'))
        && (digit(end + 1) || matches!(at(end + 1), Some('+' | '-')) && digit(end + 2));
    if digit(end) || at(end) == Some('.') || exponent {
        return None;
    }
    let mut rest = chars.get(past(end, true)..)?;
    // the pattern's `$` lets one line end follow
    if let Some((&'\n', before)) = rest.split_last() {
        rest = before;
    }
    if rest.contains(&'\n') {
        return None;
    }
    let amount = parse_float(&chars.get(start..end)?.iter().collect::<String>())?;
    let unit: String = rest.iter().collect();
    let unit = strip(&unit);
    if !(amount > 0.0 && amount <= AMOUNT_MAX) || unit.is_empty() || unit.chars().count() > UNIT_MAX
    {
        return None;
    }
    Some((amount, norm_unit(unit)))
}

/// The day a "YYYY-MM-DD" names; none for a text that names none. `_date`.
pub(super) fn date(text: &str) -> Option<Date> {
    let bytes = text.as_bytes();
    let dashed = bytes.len() == 10 && bytes.get(4) == Some(&b'-') && bytes.get(7) == Some(&b'-');
    // (a week's date, "2026-W01-1", has no dash in the second place, so isn't one)
    if !dashed {
        return None;
    }
    Date::parse(text)
}

/// Whether a text is a day there is, as "YYYY-MM-DD"
pub(crate) fn real_day(text: &str) -> bool {
    date(text).is_some()
}

/// A number as an amount: above 0 (0 too when `zero`) and at most 100000. `_amount`.
pub(super) fn amount(value: Option<&Value>, zero: bool) -> Option<f64> {
    let n = match value? {
        Value::Int(Int::Big(_)) => return None,
        n => real(n)?,
    };
    ((if zero { 0.0 <= n } else { 0.0 < n }) && n <= AMOUNT_MAX).then_some(n)
}

/// A quantity the person typed, as an amount and a unit. `_usual_qty`.
fn usual_qty(value: Option<&Value>) -> Option<(f64, Unit)> {
    let Some(Value::Object(value)) = value else {
        return None;
    };
    let unit = unit_of(value.get("unit"));
    amount(value.get("amount"), false)
        .filter(|_| !unit.is_empty())
        .map(|n| (n, unit))
}

/// The amount logged taken each day, in `unit`, from the day `from` on, and whether any dose taken was logged in
/// another unit. One taken with no amount counts the `usual` one; a skipped one counts nothing. `logged_by_day`.
fn logged_by_day<D: Borrow<Entry>>(
    doses: &[D],
    from: &str,
    unit: &str,
    usual: Option<&Value>,
) -> (HashMap<String, f64>, bool) {
    let usual = match usual {
        Some(Value::Object(u)) if unit_of(u.get("unit")) == unit => amount(u.get("amount"), false),
        _ => None,
    };
    let (mut out, mut other) = (HashMap::new(), false);
    for d in doses.iter().map(Borrow::borrow) {
        if d.day() < from || !(d.is("taken") || d.is("late")) || date(d.day()).is_none() {
            continue;
        }
        let n = match amount(Some(&d.amount), false) {
            None => usual,
            Some(_) if unit_of(Some(&d.unit)) != unit => {
                other = true;
                None
            }
            n => n,
        };
        if let Some(n) = n {
            *out.entry(d.day().to_owned()).or_insert(0.0) += n;
        }
    }
    (out, other)
}

/// The amount the schedule gives on a day, in `unit`; none when any of the day's doses has no amount or another unit.
/// `use_on`.
fn use_on(table: &Timetable<'_>, day: Date, unit: &str) -> Option<f64> {
    table.on(day).into_iter().try_fold(0.0, |total, (_, held)| {
        let Value::Object(held) = held else {
            return None;
        };
        let n = match held.get("amount") {
            Some(Value::Bool(_)) | None => return None,
            Some(n) => real(n)?,
        };
        (n > 0.0 && n.is_finite() && unit_of(held.get("unit")) == unit).then_some(total + n)
    })
}

/// What a balance is counted from
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Kind {
    Fill,
    Count,
}

/// The units basis of a medication
pub(super) struct Units {
    /// The first day the balance doesn't cover; none when no line gives a dose in the next 400 days
    pub(super) end: Option<Date>,
    /// The balance at today's start; none for below nothing
    pub(super) left: Option<f64>,
    pub(super) unit: Unit,
    pub(super) from: (Date, Kind),
    pub(super) other_unit: bool,
}

/// A fill or a count, as the balance takes it in
struct Item {
    day: Date,
    kind: Kind,
    held: Option<(f64, Unit)>,
}

fn next(day: Date) -> Option<Date> {
    Date::from_ordinal(day.ordinal() + 1)
}

/// The person's counts, as far as they can be read
#[derive(Default)]
pub(super) struct Counts {
    /// Those of a day no later than today, by it, each with the amount left and its unit, where they can be read
    held: Vec<(Date, Option<(f64, Unit)>)>,
    /// The latest day of any of them, one to come too
    pub(super) latest: Option<Date>,
    /// The day of one can't be read: whether it is the one to go by isn't known
    pub(super) undated: bool,
    /// An empty one is among them
    empty: bool,
}

impl Counts {
    pub(super) fn of(counts: Option<&Value>, today: Date) -> Counts {
        let mut out = Counts::default();
        let counts = match counts {
            Some(Value::Array(counts)) => counts.as_slice(),
            None | Some(Value::Null) => &[],
            Some(_) => {
                out.undated = true;
                &[]
            }
        };
        for c in counts {
            // a list of nothing but empty ones says nothing was counted
            if !truthy(Some(c)) {
                out.empty = true;
                continue;
            }
            let c = match c {
                Value::Object(c) => Some(c),
                _ => None,
            };
            let day = match c.and_then(|c| c.get("day")) {
                Some(Value::Str(day)) => date(day),
                _ => None,
            };
            let (Some(c), Some(day)) = (c, day) else {
                out.undated = true;
                continue;
            };
            if out.latest.is_none_or(|l| l.ordinal() < day.ordinal()) {
                out.latest = Some(day);
            }
            let unit = unit_of(c.get("unit"));
            let n = amount(c.get("amount"), true).filter(|_| !unit.is_empty());
            if day.ordinal() <= today.ordinal() {
                out.held.push((day, n.map(|n| (n, unit))));
            }
        }
        out.undated |= out.empty && out.latest.is_some();
        out.held.sort_by_key(|(day, _)| day.ordinal());
        out
    }

    /// Whether what was left when last counted isn't known. One that can't be read before a later one that can says
    /// nothing any more
    pub(super) fn unread(&self) -> bool {
        self.undated || self.empty || self.held.last().is_some_and(|(_, n)| n.is_none())
    }
}

/// The balance of fills and counts less what each day takes, walked from the chain's start; the days walked are at most
/// 800 before today and 400 after. None where the day of a count isn't known. `units_basis`.
pub(super) fn units_basis<L: Borrow<Line>, D: Borrow<Entry>>(
    fills: &[Merged],
    lines: &[L],
    med: &Med,
    doses: &[D],
    today: Date,
    own_qty: Option<&Value>,
    counts: &Counts,
) -> Option<Units> {
    if lines.is_empty() || counts.undated {
        return None;
    }
    let usual = usual_qty(own_qty);
    let mut items = Vec::new();
    if let Some(last) = fills.last() {
        let first = (date(&last.t)?.ordinal() - WINDOW).max(1);
        for f in fills {
            let day = date(&f.t)?;
            if day.ordinal() >= first {
                let held = f.qty.clone().or_else(|| usual.clone());
                items.push(Item {
                    day,
                    kind: Kind::Fill,
                    held,
                });
            }
        }
    }
    for (day, held) in &counts.held {
        items.push(Item {
            day: *day,
            kind: Kind::Count,
            held: held.clone(),
        });
    }
    items.sort_by_key(|i| (i.day.ordinal(), i.kind == Kind::Count));
    // the latest ones of one unit, back to the count that set the balance: what came before it is counted in it
    let unit = items.last()?.held.as_ref()?.1.clone();
    let mut chain = Vec::new();
    for item in items.iter().rev() {
        match &item.held {
            Some((n, u)) if *u == unit => chain.push((item.day, item.kind, *n)),
            _ => break,
        }
        if item.kind == Kind::Count {
            break;
        }
    }
    chain.reverse();
    let &(start, ..) = chain.first()?;
    if today.ordinal() - start.ordinal() > 2 * WINDOW {
        return None;
    }
    let gaps = gaps(med);
    let table = Timetable::of(lines, &Course::of(med, &gaps));
    let as_needed = lines
        .iter()
        .map(Borrow::borrow)
        .find_map(|l| l.dose.as_ref().filter(|_| l.asneeded));
    let (logged, other_unit) = logged_by_day(doses, &start.isoformat(), &unit, as_needed);
    let (mut at, mut balance, mut end, mut from, mut k) = (start, 0.0_f64, None, None, 0);
    let take = |balance: f64, from: &Option<(Date, Kind)>, n: f64| {
        // a count is only ever the chain's first
        if from.is_none() {
            n
        } else {
            balance.max(0.0).min(n) + n
        }
    };
    while at.ordinal() < today.ordinal() {
        while let Some(&(day, kind, n)) = chain.get(k)
            && day.ordinal() <= at.ordinal()
        {
            balance = take(balance, &from, n);
            (from, end, k) = (Some((day, kind)), None, k + 1);
        }
        if end.is_some() && k == chain.len() {
            break; // ran out, and nothing after: what's left stays 0
        }
        let used =
            use_on(&table, at, &unit)?.max(logged.get(&at.isoformat()).copied().unwrap_or(0.0));
        if end.is_none() && used > balance {
            end = Some(at);
        }
        balance -= used;
        at = next(at)?;
    }
    // today's own fill or count
    for &(day, kind, n) in chain.get(k..).unwrap_or_default() {
        balance = take(balance, &from, n);
        (from, end) = (Some((day, kind)), None);
    }
    let left = (balance >= 0.0).then_some(balance);
    if end.is_none() {
        let mut held = left.unwrap_or(0.0);
        let mut at = today;
        for _ in 0..WINDOW {
            let mut used = use_on(&table, at, &unit)?;
            if at.ordinal() == today.ordinal() {
                used = used.max(logged.get(&at.isoformat()).copied().unwrap_or(0.0));
            }
            if used > held {
                end = Some(at);
                break;
            }
            held -= used;
            let Some(after) = next(at) else { break };
            at = after;
        }
    }
    Some(Units {
        end,
        left,
        unit,
        from: from?,
        other_unit,
    })
}
