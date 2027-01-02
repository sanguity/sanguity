//! What is typed again where the profile has it already: payments saved again on purpose, and the watch summary's
//! daily values, workouts and readings

use std::collections::{BTreeMap, BTreeSet};

use pycompat::date::{Date, DateTime};
use pycompat::json::{Value, py_str, truthy};
use pycompat::number::{parse_float, round_to};
use pycompat::text::first;
use pycompat::zone::Zone;

use super::SOURCE;
use super::build::Seen;
use super::fields::{short, thousands};

/// Each list of readings: its name, where its app is in a row, and how many values follow the time
pub(super) const LISTS: [(&str, usize, usize); 4] = [
    ("bp_readings", 5, 2),
    ("glucose_readings", 3, 1),
    ("temp_readings", 3, 1),
    ("spo2_readings", 3, 1),
];

fn get<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    match v {
        Value::Object(map) => map.get(key),
        _ => None,
    }
}

fn items(v: Option<&Value>) -> &[Value] {
    match v {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

/// A number, or a truth value, which Python takes for one
fn number(v: &Value) -> Option<f64> {
    match v {
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        Value::Int(n) => n.to_f64(),
        Value::Float(x) | Value::Decimal(x, _) => Some(*x),
        _ => None,
    }
}

/// Whether Python takes the two for equal: numbers by their value
fn same(a: &Value, b: &Value) -> bool {
    match (number(a), number(b)) {
        (Some(a), Some(b)) => a == b,
        _ => a == b,
    }
}

/// Each payment of `data` saved again on purpose (its key is one of `have`'s, the profile's, or an earlier one's here)
/// gets a key of its own, ":2", ":3" and on
pub fn own_payment_keys(data: &mut Value, have: impl IntoIterator<Item = String>) {
    let mut have: BTreeSet<String> = have.into_iter().collect();
    let Value::Object(data) = data else { return };
    let Some(Value::Object(paid)) = data.get_mut("outOfPocket") else {
        return;
    };
    let Some(Value::Array(payments)) = paid.get_mut("payments") else {
        return;
    };
    for payment in payments {
        let Value::Object(payment) = payment else {
            continue;
        };
        let Some(Value::Str(key)) = payment.get("key") else {
            continue;
        };
        let (key, mut own, mut n) = (key.clone(), key.clone(), 1_usize);
        while have.contains(&own) {
            n += 1;
            own = format!("{key}:{n}");
        }
        have.insert(own.clone());
        payment.insert("key", Value::Str(own));
    }
}

/// A daily metric's points by day
fn days(metric: &Value) -> BTreeMap<String, &Value> {
    items(get(metric, "pts"))
        .iter()
        .filter_map(|p| match p {
            Value::Array(p) => Some((py_str(p.first()?), p.get(1)?)),
            _ => None,
        })
        .collect()
}

/// Every metric of this key
fn metric<'a>(have: &'a Value, key: &str) -> impl Iterator<Item = &'a Value> {
    let key = Value::Str(key.to_owned());
    let metrics = items(get(have, "metrics")).iter();
    metrics.filter(move |m| get(m, "key") == Some(&key))
}

/// A reading's values as they are compared: to one place
type Values = Vec<Option<f64>>;

fn rounded<'a>(values: impl Iterator<Item = &'a Value>) -> Values {
    let one = |v: &Value| match v {
        Value::Str(s) => parse_float(s),
        v => number(v),
    };
    values.map(|v| one(v).map(|x| round_to(x, 1))).collect()
}

/// By list and local minute "YYYY-MM-DDTHH:MM": each reading's values, and whether it was typed
type Minutes = BTreeMap<(&'static str, String), Vec<(Values, bool)>>;

/// The summary's readings by their minute. A phone's are instants, put in `tz`, else the summary's own time zone (UTC
/// without one); typed ones are local times already.
fn by_minute(have: &Value, tz: Option<&Zone>) -> Minutes {
    let own = || {
        let named = get(have, "tz").filter(|v| truthy(v)).map(py_str);
        Zone::named(named.as_deref().unwrap_or("UTC")).unwrap_or_else(Zone::utc)
    };
    let tz = tz.cloned().unwrap_or_else(own);
    let mut out = Minutes::new();
    for (list, app, values) in LISTS {
        for row in items(get(have, list)) {
            let Value::Array(row) = row else { continue };
            let Some(by) = row.get(app) else { continue };
            let typed = matches!(by, Value::Str(s) if s == SOURCE);
            let at = row.first().map(py_str).unwrap_or_default();
            let Some(t) = DateTime::parse(&at.replace('Z', "+00:00")) else {
                continue;
            };
            let wall = match t.offset {
                Some(_) => tz.local(&t),
                None => Some(t),
            };
            let Some(wall) = wall else { continue };
            let wall = DateTime {
                offset: None,
                ..wall
            };
            let minute = first(&wall.isoformat(), 16).to_owned();
            let values = rounded(row.iter().skip(1).take(values));
            out.entry((list, minute)).or_default().push((values, typed));
        }
    }
    out
}

/// The minute that many minutes from `t`, a local time cut to its minute
fn minute_from(t: &DateTime, by: i64) -> Option<String> {
    let minutes = t.date.ordinal() * 1440 + i64::from(t.hour) * 60 + i64::from(t.minute) + by;
    let date = Date::from_ordinal(minutes.div_euclid(1440))?;
    let within = minutes.rem_euclid(1440);
    Some(format!(
        "{}T{:02}:{:02}",
        date.isoformat(),
        within / 60,
        within % 60
    ))
}

/// Whether the summary has the typed reading already: one typed for that minute, or one the phone sent within a minute
/// of it, with the same values
fn held(minutes: &Minutes, list: &'static str, at: &str, values: &[Value]) -> bool {
    let values = rounded(values.iter());
    let Some(t) = DateTime::parse(first(at, 16)) else {
        return false;
    };
    [0, -1, 1].into_iter().any(|by| {
        let there = minute_from(&t, by).and_then(|minute| minutes.get(&(list, minute)));
        there.is_some_and(|there| {
            there
                .iter()
                .any(|(have, typed)| *have == values && (!typed || by == 0))
        })
    })
}

/// The numbers of the records whose watch data the profile has already (`have`, its watch summary): a daily value the
/// same on that day, a workout with the same key or start, the same reading of that time. A record with several parts
/// is one where all are. `tz`: the time zone a phone's readings are read in, where it is known.
pub fn watch_duplicates(
    have: &Value,
    seen: &[(usize, Seen)],
    tz: Option<&Zone>,
) -> BTreeSet<usize> {
    if !truthy(have) {
        return BTreeSet::new();
    }
    let workouts = items(get(have, "exercise"));
    let keys: Vec<&Value> = workouts.iter().filter_map(|w| get(w, "key")).collect();
    let starts: BTreeSet<String> = workouts
        .iter()
        .filter(|w| matches!(w, Value::Object(_)))
        .map(|w| first(&py_str(get(w, "start").unwrap_or(&Value::Null)), 16).to_owned())
        .collect();
    let minutes = by_minute(have, tz);
    let mut all: BTreeMap<usize, bool> = BTreeMap::new();
    for (n, part) in seen {
        let again = match part {
            Seen::Day {
                metric: key,
                day,
                value,
            } => metric(have, key)
                .filter_map(|m| days(m).get(day).copied())
                .last()
                .is_some_and(|there| same(there, value)),
            Seen::Workout { key, start } => {
                keys.contains(&&Value::Str(key.clone())) || starts.contains(first(start, 16))
            }
            Seen::Reading { list, at, values } => held(&minutes, list, at, values),
        };
        *all.entry(*n).or_insert(true) &= again;
    }
    all.into_iter()
        .filter_map(|(n, again)| again.then_some(n))
        .collect()
}

/// For readings typed again for a minute with other values, and a weight or a step count typed in for a day the profile
/// has another for: by record number, what its note says it replaces. The one typed is the one shown. `tz` as
/// [`watch_duplicates`] takes it.
pub fn watch_replaces(
    have: &Value,
    seen: &[(usize, Seen)],
    tz: Option<&Zone>,
) -> BTreeMap<usize, Vec<String>> {
    let mut out: BTreeMap<usize, Vec<String>> = BTreeMap::new();
    if !truthy(have) {
        return out;
    }
    let minutes = by_minute(have, tz);
    for (n, part) in seen {
        match part {
            Seen::Day {
                metric: key,
                day,
                value,
            } => {
                // the last metric of a key is the one read
                let Some(there) = metric(have, key).last() else {
                    continue;
                };
                let old = days(there).get(day).copied().and_then(number);
                let Some(old) = old.filter(|old| number(value) != Some(*old)) else {
                    continue;
                };
                let (whose, what, said) = if *key == "weight" {
                    ("the smart scale's", "weight", format!("{} lb", short(old)))
                } else {
                    let steps = thousands(old.trunc() + 0.0, 0);
                    ("the phone's", "step count", format!("{steps} steps"))
                };
                let typed = items(get(there, "typed")).iter();
                let typed = typed.map(py_str).any(|d| d == *day);
                let replaced = if typed {
                    format!("replaces the {what} typed in before for that day ({said})")
                } else {
                    format!("replaces {whose} {said} for that day")
                };
                out.entry(*n)
                    .or_default()
                    .push(format!("{replaced} (undoing this save brings it back)"));
            }
            Seen::Reading { list, at, values } => {
                if held(&minutes, list, at, values) {
                    continue;
                }
                let there = minutes.get(&(*list, first(at, 16).to_owned()));
                if there.is_some_and(|there| there.iter().any(|(_, typed)| *typed)) {
                    out.entry(*n).or_default().push(
                        "replaces the reading typed in before for that time (undoing this save brings it back)"
                            .to_owned(),
                    );
                }
            }
            Seen::Workout { .. } => {}
        }
    }
    out
}
