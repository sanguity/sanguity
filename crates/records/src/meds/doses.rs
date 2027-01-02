//! The doses logged, and held against a schedule: `server/med_log.py`

mod log;
mod matching;
pub(in crate::meds) use matching::phone_doses_of;

use pycompat::json::{Int, Value};
use pycompat::number::{parse_float, round_to};
use pycompat::text::{decimal, is_space, lower};

pub use log::{Logged, MedLog};
pub(in crate::meds) use matching::Timetable;
pub use matching::{
    Counts, Entry, PhoneDose, PhoneMed, ScheduleCounts, counts, matched, phone_doses,
    schedule_counts, scheduled, told,
};

use super::held;
use super::list::{Med, plain, truthy};
use crate::Edition;
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::MedDoseRow;

/// What the rules about a profile's medicines are told: its records as put together, and its phone's watch summary
#[derive(Clone, Copy)]
pub struct Medicines<'a> {
    pub records: &'a Records,
    /// The medications as listed in the records' "medications", typed
    pub medications: &'a [Med],
    /// The medication log
    pub doses: &'a [Dose],
    /// The merged watch summary; null where there is none
    pub watch: &'a Value,
}

/// A dose the person logged, as the log lists it. What its body says is kept as it is.
#[derive(Clone)]
pub struct Dose {
    pub id: i64,
    /// The medication's key
    pub med: Value,
    pub name: Value,
    /// The wall clock's `YYYY-MM-DDTHH:MM`, in the person's own time
    pub t: Value,
    pub status: Value,
    pub note: Value,
    /// The scheduled time it was logged against
    pub slot: Value,
    pub amount: Value,
    pub unit: Value,
    pub asneeded: bool,
    pub tz: Value,
    pub by: String,
    pub at: i64,
    pub changed: Option<i64>,
    pub changed_by: Option<String>,
    pub rev: String,
    /// (a phone) a file brought it
    pub filed: bool,
    /// Something a count goes by isn't what a form keeps there ([`held::DOSE`]): how much was taken, or when, isn't
    /// known. It is no part of what is listed
    pub unread: bool,
}

/// The type's name only: it holds what a person logged
impl std::fmt::Debug for Dose {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Dose")
    }
}

impl Dose {
    pub fn write(&self) -> Map {
        let int = |n: i64| Value::Int(Int::Small(n));
        let changed_by = self.changed_by.clone().map_or(Value::Null, Value::Str);
        let mut map = Map::new();
        for (key, value) in [
            ("id", int(self.id)),
            ("med", self.med.clone()),
            ("name", self.name.clone()),
            ("t", self.t.clone()),
            ("status", self.status.clone()),
            ("note", self.note.clone()),
            ("slot", self.slot.clone()),
            ("amount", self.amount.clone()),
            ("unit", self.unit.clone()),
            ("asneeded", Value::Bool(self.asneeded)),
            ("tz", self.tz.clone()),
            ("by", Value::Str(self.by.clone())),
            ("at", int(self.at)),
            ("changed", self.changed.map_or(Value::Null, int)),
            ("changed_by", changed_by),
            ("rev", Value::Str(self.rev.clone())),
        ] {
            map.insert(key, value);
        }
        if self.filed {
            map.insert("filed", Value::Bool(true));
        }
        map
    }
}

/// The profile's doses, oldest first. `rev` gives a row's version by its number.
pub fn doses(
    rows: &[MedDoseRow],
    rev: &dyn Fn(i64) -> String,
    ctx: &Ctx<'_>,
) -> Result<Vec<Dose>, LogicError> {
    let dose = |r: &MedDoseRow| {
        let Value::Object(body) = &r.body else {
            return Err(LogicError::Unreadable(Table("med_doses")));
        };
        let of = |key: &str| body.get(key).cloned().unwrap_or(Value::Null);
        let or_empty = |key: &str| {
            let held = body.get(key).filter(|v| truthy(v)).cloned();
            held.unwrap_or_else(|| Value::Str(String::new()))
        };
        Ok(Dose {
            id: r.id,
            med: of("med"),
            name: or_empty("name"),
            t: of("t"),
            status: of("status"),
            note: or_empty("note"),
            slot: of("slot"),
            amount: of("amount"),
            unit: or_empty("unit"),
            asneeded: body.get("asneeded").is_some_and(truthy),
            tz: or_empty("tz"),
            by: r.created_name.to_string(),
            at: r.created,
            changed: r.changed,
            changed_by: r.changed_name.as_deref().map(str::to_owned),
            rev: rev(r.id),
            filed: ctx.edition == Edition::Phone && r.created_by.is_none(),
            unread: !held::whole(body, held::DOSE),
        })
    };
    let mut out = rows.iter().map(dose).collect::<Result<Vec<_>, _>>()?;
    out.sort_by_cached_key(|d| (plain(Some(&d.t)), d.id));
    Ok(out)
}

/// A strength a name says: a number and its unit, micrograms, milligrams and grams as micrograms
#[derive(Clone, PartialEq)]
pub struct Strength {
    pub number: f64,
    pub unit: String,
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Strength {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Strength")
    }
}

/// The units of a strength, in the order the pattern tries them
const UNITS: [&str; 12] = [
    "mcg", "µg", "μg", "ug", "mg", "g", "ml", "meq", "iu", "units", "unit", "%",
];

/// What a character is to a pattern with `re.I`: a capital is its small letter, and so are `İ` and `ı` for i, `ſ` for s,
/// the Kelvin sign for k, and either mu for the other
fn folded(c: char) -> char {
    match c {
        '\u{130}' | '\u{131}' => 'i',
        '\u{17f}' => 's',
        '\u{212a}' => 'k',
        '\u{b5}' | '\u{39c}' => '\u{3bc}',
        c => c.to_ascii_lowercase(),
    }
}

/// `_THOUSAND`: without the commas that only part a number's thousands
fn without_thousands(text: &str) -> Vec<char> {
    let all: Vec<char> = text.chars().collect();
    let digit = |i: usize| all.get(i).is_some_and(|&c| decimal(c).is_some());
    let thousands = |i: usize| {
        all.get(i) == Some(&',')
            && i.checked_sub(1).is_some_and(digit)
            && (1..=3).all(|n| digit(i + n))
            && !digit(i + 4)
    };
    all.iter()
        .enumerate()
        .filter(|&(i, _)| !thousands(i))
        .map(|(_, &c)| c)
        .collect()
}

/// A match of `_STRENGTH` at `i`, a number's first digit: the number, its unit as written, and where it ends
fn strength_at(text: &[char], i: usize) -> Option<(String, String, usize)> {
    let digits = |from: usize| {
        let more = text.get(from..).unwrap_or_default();
        from + more.iter().take_while(|&&c| decimal(c).is_some()).count()
    };
    // more than 12 digits in a run are followed by a digit, which no unit starts with
    let mut end = digits(i);
    if end == i || end - i > 12 {
        return None;
    }
    if matches!(text.get(end), Some('.' | ',')) {
        let after = digits(end + 1);
        if after > end + 1 {
            if after - end - 1 > 12 {
                return None;
            }
            end = after;
        }
    }
    let mut at = end;
    while text.get(at).copied().is_some_and(is_space) {
        at += 1;
    }
    let stands = |unit: &&&str| {
        let mut n = at;
        for c in unit.chars() {
            if text.get(n).copied().map(folded) != Some(folded(c)) {
                return false;
            }
            n += 1;
        }
        !text.get(n).is_some_and(|&c| folded(c).is_ascii_lowercase())
    };
    let unit = UNITS.iter().find(stands)?;
    let last = at + unit.chars().count();
    let piece = |from: usize, to: usize| -> String {
        text.get(from..to).unwrap_or_default().iter().collect()
    };
    Some((piece(i, end), piece(at, last), last))
}

/// The strengths a medication's name or title says, one written two ways alike ("1 mg", "1000 mcg"), each once, in order
/// of number and unit: `strengths`
pub fn strength(text: &str) -> Vec<Strength> {
    let text = without_thousands(text);
    let mut out = Vec::new();
    let mut i = 0;
    while i < text.len() {
        let first = !i
            .checked_sub(1)
            .and_then(|i| text.get(i))
            .is_some_and(|&c| decimal(c).is_some());
        let Some((number, unit, end)) = first.then(|| strength_at(&text, i)).flatten() else {
            i += 1;
            continue;
        };
        i = end;
        let Some(number) = parse_float(&number.replace(',', ".")) else {
            continue;
        };
        let unit = lower(&unit);
        let weight = match unit.as_str() {
            "g" => Some(1e6),
            "mg" => Some(1e3),
            "mcg" | "µg" | "μg" | "ug" => Some(1.0),
            _ => None,
        };
        out.push(match weight {
            Some(times) => Strength {
                number: round_to(number * times, 6),
                unit: "mcg".to_owned(),
            },
            None => Strength {
                number,
                unit: unit.trim_end_matches('s').to_owned(),
            },
        });
    }
    out.sort_by(|a, b| {
        a.number
            .total_cmp(&b.number)
            .then_with(|| a.unit.cmp(&b.unit))
    });
    out.dedup();
    out
}
