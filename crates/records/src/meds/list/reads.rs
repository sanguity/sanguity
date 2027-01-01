//! What is read of a medication: the times it was taken, what is listed beside it, and what a fill or a schedule line is
//! checked against

use std::collections::{BTreeMap, BTreeSet, HashSet};

use pycompat::date::Date;
use pycompat::json::{Value, py_str};
use pycompat::text::{decimal, join_words, strip, upper};

use super::layout::halt;
use super::listing::truthy;
use super::strength::{Strengths, apart, strengths};
use super::{HiddenMed, Med, Span, lead};
use crate::keys::medication::{head, med_key};

/// Said wherever more than one strength of a medication is listed as current
pub const SEVERAL: &str =
    "The records list more than one strength and don't say whether one replaced another.";
/// Said where the one listed as current is an earlier one than a strength since stopped
pub const LATER: &str = "The records list another strength, no longer taken, and don't say whether one replaced the other.";
/// Said where they're of one strength, with other instructions
pub const DIRECTIONS: &str =
    "The records list more than one set of directions and don't say whether one replaced another.";
/// Said where both
pub const BOTH: &str = "The records list more than one strength and more than one set of directions, and don't say whether one replaced another.";
/// The listings taken that a schedule line keeps
const TAKEN_MAX: usize = 20;

/// A time the person started a medication again after a stop
#[derive(Clone, PartialEq, Eq)]
pub struct Restart {
    /// The last day before, where someone gave that day
    pub stopped: Option<String>,
    pub again: String,
}

/// A strength the records say was taken on a day
#[derive(Clone, PartialEq, Eq)]
pub struct TakenStrength {
    pub strength: String,
    /// The day of its latest record that said it had stopped
    pub stopped: Option<String>,
    /// The end planned
    pub end: Option<String>,
}

/// What the records say of a medication on a day, as a schedule line keeps it
#[derive(Clone, PartialEq, Eq)]
pub struct Taken {
    /// The day of the latest record
    pub latest: String,
    /// The latest first
    pub taken: Vec<TakenStrength>,
}

/// `_DAY`
fn is_day(day: &str) -> bool {
    day.chars().count() == 10
        && day.chars().enumerate().all(|(at, c)| match at {
            4 | 7 => c == '-',
            _ => decimal(c).is_some(),
        })
}

/// The day `n` days from `day`; `day` itself where no calendar has one, as an end of 9999-12-31, meant as none
fn shift(day: &str, n: i64) -> String {
    let shifted = Date::parse(day).and_then(|d| Date::from_ordinal(d.ordinal() + n));
    shifted.map_or_else(|| day.to_owned(), |d| d.isoformat())
}

/// The times a medication was taken, each from a day to a day, or none while it's taken: its spans run together, a new
/// one where a span that stopped is followed by one starting after it. The last of one only no longer listed has no end:
/// its schedule goes on. `periods`.
pub fn periods(med: &Med) -> Vec<(String, Option<String>)> {
    let mut out: Vec<(String, Option<String>)> = Vec::new();
    for s in &med.spans {
        let from = &s.from;
        if !is_day(from) {
            continue;
        }
        let to = if s.open {
            None
        } else if s.still() {
            s.until.clone()
        } else {
            let to = s.to.clone().filter(|to| !to.is_empty());
            Some(to.unwrap_or_else(|| from.clone()))
        };
        match out.last_mut() {
            Some((_, end)) if end.as_ref().is_none_or(|end| *from <= shift(end, 1)) => {
                *end = match (to, end.take()) {
                    (Some(to), Some(end)) => Some(end.max(to)),
                    _ => None,
                };
            }
            _ => out.push((from.clone(), to)),
        }
    }
    if let Some((_, end)) = out.last_mut()
        && lead(&med.spans).is_some_and(Span::unlisted)
    {
        *end = None;
    }
    out
}

/// The days between those times, when it wasn't taken: the first and last of each gap. Its schedule gives no dose on
/// them. `gaps`.
pub fn gaps(med: &Med) -> Vec<(String, String)> {
    let periods = periods(med);
    periods
        .iter()
        .zip(periods.iter().skip(1))
        .filter_map(|((_, end), (next, _))| {
            let end = end.as_ref()?;
            Some((shift(end, 1), shift(next, -1)))
        })
        .collect()
}

/// The times the person started it again after a stop, for what says its first day; `stopped` only where someone gave
/// that day, the person or its record. `restarts`.
pub fn restarts(med: &Med) -> Vec<Restart> {
    let row = med.own.as_ref().or(med.change.as_ref());
    let again = match row.and_then(|row| row.get("again")) {
        Some(Value::Array(periods)) => periods.as_slice(),
        _ => &[],
    };
    let text = |map: &Value, key: &str| match map {
        Value::Object(map) => match map.get(key) {
            Some(Value::Str(s)) => Some(s.clone()),
            _ => None,
        },
        _ => None,
    };
    let starts: HashSet<String> = again.iter().filter_map(|a| text(a, "from")).collect();
    if starts.is_empty() {
        return Vec::new();
    }
    let mut said: HashSet<String> = again.iter().filter_map(|a| text(a, "to")).collect();
    if let Some(Value::Str(stop)) = row.and_then(|row| row.get("stop")) {
        said.insert(stop.clone());
    }
    for s in &med.spans {
        if let Some(to) = s.to.as_ref().filter(|to| !to.is_empty())
            && (to.as_str() > s.listed_on() || s.until.as_ref() == Some(to) || s.one_day())
        {
            said.insert(to.clone());
        }
    }
    let periods = periods(med);
    periods
        .iter()
        .zip(periods.iter().skip(1))
        .filter_map(|((_, end), (next, _))| {
            let end = end.as_ref()?;
            starts.contains(next).then(|| Restart {
                stopped: said.contains(end).then(|| end.clone()),
                again: next.clone(),
            })
        })
        .collect()
}

/// The other spans to list as current beside the one it's known by while they run: those of another strength, or listed
/// together with one. `beside`.
pub fn beside(spans: &[Span]) -> Vec<&Span> {
    let known = lead(spans);
    spans
        .iter()
        .filter(|&s| {
            !known.is_some_and(|k| std::ptr::eq(k, s)) && !s.till().is_empty() && !s.twin()
        })
        .collect()
}

/// What a span is one of: those listed together, or itself
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Which {
    Together(u32),
    Alone(*const Span),
}

fn which(s: &Span) -> Which {
    s.together
        .filter(|&n| n != 0)
        .map_or(Which::Alone(s), Which::Together)
}

/// What's said beside the spans of a medication listed as current on `day`: [`SEVERAL`], [`DIRECTIONS`], [`BOTH`],
/// [`LATER`] (once the other's end has come), or nothing. `unsure`.
pub fn unsure(med: &Med, listed: &[&Span], day: Date) -> Option<&'static str> {
    let day = day.isoformat();
    let strengths = listed
        .iter()
        .map(|&s| which(s))
        .collect::<BTreeSet<_>>()
        .len();
    let later = med.ended.as_ref().is_some_and(|e| e.later && e.day <= day);
    if strengths < listed.len() {
        Some(if strengths > 1 || later {
            BOTH
        } else {
            DIRECTIONS
        })
    } else if strengths > 1 {
        Some(SEVERAL)
    } else {
        (!listed.is_empty() && later).then_some(LATER)
    }
}

/// The listings to say of a medication (some of its spans), the one with the newest record first, those of one day as
/// given, but the ones listed together in the records' order. `newest_first`.
pub fn newest_first<'a>(listed: &[&'a Span], spans: &[Span]) -> Vec<&'a Span> {
    let mut first = BTreeMap::new();
    for (i, &s) in listed.iter().enumerate() {
        first.entry(which(s)).or_insert(i);
    }
    let places: BTreeMap<*const Span, usize> = spans
        .iter()
        .enumerate()
        .map(|(i, s)| (std::ptr::from_ref(s), i))
        .collect();
    let mut out = listed.to_vec();
    out.sort_by_cached_key(|&s| {
        (
            first.get(&which(s)).copied(),
            places.get(&std::ptr::from_ref(s)).copied(),
        )
    });
    out.sort_by(|a, b| b.listed_on().cmp(a.listed_on()));
    out
}

/// The instructions of the listing it's known by, and of each listed together with it that's current on `day` too, one by
/// one. `each_directions`.
pub fn each_directions(spans: &[Span], day: Date) -> Vec<&str> {
    let Some(known) = lead(spans) else {
        return Vec::new();
    };
    let together = known.together.filter(|&n| n != 0);
    let also: Vec<&Span> = beside(spans)
        .into_iter()
        .filter(|s| together.is_some() && s.together == together && s.runs(day) && known.runs(day))
        .collect();
    if also.is_empty() {
        return vec![&known.dose];
    }
    let listed: Vec<&Span> = std::iter::once(known).chain(also).collect();
    newest_first(&listed, spans)
        .into_iter()
        .map(|s| s.dose.as_str())
        .collect()
}

/// [`each_directions`] in words, those after the first after "also listed": never one instruction made of two
pub fn directions(spans: &[Span], day: Date) -> String {
    let each = each_directions(spans, day);
    let Some((first, also)) = each.split_first() else {
        return String::new();
    };
    if also.is_empty() {
        (*first).to_owned()
    } else {
        format!("{first}; also listed: {}", also.join("; "))
    }
}

/// The strength the person typed in (their own entry's, or a change's), where it's for the listing it's known by, else "".
/// `typed_strength`.
pub fn typed_strength(med: &Med) -> String {
    let row = med.own.as_ref().or(med.change.as_ref());
    let typed = row
        .and_then(|row| row.get("strength"))
        .filter(|v| truthy(v))
        .map(py_str)
        .unwrap_or_default();
    let typed = strip(&typed);
    let titled = lead(&med.spans).is_none_or(|s| s.title == format!("{} {typed}", med.name));
    if !typed.is_empty() && titled {
        typed.to_owned()
    } else {
        String::new()
    }
}

fn strength_of(s: &Span) -> Strengths {
    strengths(s.records_title())
}

/// What the records say of the medication on `day`, for a schedule line to keep, or none with no listing: `as_known`
pub fn taken_on(med: &Med, day: Date) -> Option<Taken> {
    let spans: Vec<(&Span, String)> = med
        .spans
        .iter()
        .filter(|s| !s.unlisted())
        .map(|s| (s, strength_of(s).said()))
        .collect();
    let latest = spans.iter().map(|(s, _)| s.listed_on()).max()?.to_owned();
    let on = day.isoformat();
    let mut gone: BTreeMap<&str, &str> = BTreeMap::new();
    let mut stopped = |strength, record| {
        let held = gone.entry(strength).or_insert(record);
        *held = (*held).max(record);
    };
    for (s, strength) in &spans {
        if !s.runs(day) && halt(s).is_some() {
            stopped(strength.as_str(), s.listed_on());
        }
        if let Some(own) = &s.over
            && (own.stopped || own.end <= on)
        {
            stopped(strength.as_str(), &own.record);
        }
    }
    let mut taken: Vec<TakenStrength> = Vec::new();
    for (s, strength) in spans.iter().rev() {
        let one = TakenStrength {
            strength: strength.clone(),
            stopped: gone.get(strength.as_str()).map(|&day| day.to_owned()),
            end: s.until.clone(),
        };
        if taken.len() < TAKEN_MAX && s.runs(day) && !taken.contains(&one) {
            taken.push(one);
        }
    }
    Some(Taken { latest, taken })
}

/// Whether the strength `title` (a fill's) gives stopped on or after `since`, as its records have it on `day`: false
/// where it can't be told which strength it is, none where they say it stopped and not when: by a record with none before
/// it, dated when it was prescribed or first listed, or with an end still to come. `stopped_since`.
pub fn stopped_since(med: &Med, title: &str, since: Date, day: Date) -> Option<bool> {
    let mine = strengths(title);
    let of: Vec<&Span> = med
        .spans
        .iter()
        .filter(|s| mine != Strengths::default() && !s.unlisted() && !apart(&mine, &strength_of(s)))
        .collect();
    let last = of.last().filter(|s| !s.runs(day));
    let Some(x) = last.and_then(|s| halt(s)) else {
        return Some(false);
    };
    let to = x.to.as_deref().unwrap_or_default();
    if to > x.listed_on() {
        return if to < since.isoformat().as_str() {
            Some(false)
        } else {
            (to <= day.isoformat().as_str()).then_some(true)
        };
    }
    let undated = of
        .iter()
        .all(|s| s.from == s.listed_on() && s.listed_on() == x.from);
    (!undated).then_some(false)
}

/// Whether `title` (a fill's) gives the strength of a listing that's current on `day`, and not one that has stopped:
/// false too where that can't be told. `strength_current`.
pub fn strength_current(med: &Med, title: &str, day: Date) -> bool {
    let mine = strengths(title);
    if mine == Strengths::default() {
        return false;
    }
    let on = day.isoformat();
    let (mut now, mut gone) = (BTreeSet::new(), BTreeSet::new());
    for s in &med.spans {
        // (a dose change dated ahead too)
        let ahead = !s.stopped && s.to.as_deref().is_some_and(|to| to > on.as_str());
        if s.runs(day) || ahead {
            now.insert(strengths(&s.title));
            now.insert(strength_of(s));
        } else if s.stopped {
            gone.insert(strength_of(s));
        }
    }
    now.iter().any(|x| !apart(&mine, x))
        && gone.iter().filter(|x| !apart(&mine, x)).all(|x| {
            // (stopped once, current again: current)
            now.iter()
                .any(|y| *y != Strengths::default() && !apart(x, y))
        })
}

/// Its records, oldest first, its listings after every fill
pub fn ids_of(med: &Med) -> Vec<i64> {
    let fills = med.fills.iter().map(|f| f.id);
    let listed = med.spans.iter().flat_map(|s| s.ids.iter().copied());
    fills.chain(listed).collect()
}

/// A medication's name without its strength or form: "Changedol" of "Changedol 10 mg tablet"; a combination's
/// ingredients as its grouping key joins them. `bare_name`.
pub fn bare_name(name: &str) -> String {
    let name = join_words(name);
    let chars: Vec<char> = name.chars().collect();
    let cut = head(&chars).1;
    let before: String = chars.get(..cut).unwrap_or_default().iter().collect();
    let words = before.trim_matches([' ', ',', ';', ':', '-', '/', '+']);
    let key = med_key(&name);
    if words.is_empty() {
        "Medication".to_owned()
    } else if med_key(words) == key {
        words.to_owned()
    } else {
        let mut rest = key.chars();
        let first = rest.next().map(|c| upper(&c.to_string()));
        first.unwrap_or_default() + rest.as_str()
    }
}

/// Whether a name is one of a medication hidden by hand, by its grouping key or the name it was shown by: what's shared
/// of a medication's name leaves those out. `hidden_test`.
pub fn hidden_test(hidden: &[HiddenMed]) -> impl Fn(&str) -> bool + use<> {
    let keys: HashSet<String> = hidden
        .iter()
        .flat_map(|h| [h.key.clone(), med_key(&h.name)])
        .filter(|k| !k.is_empty())
        .collect();
    move |name| !keys.is_empty() && !strip(name).is_empty() && keys.contains(&med_key(name))
}
