//! Workouts, each once whatever export holds it

use indexmap::IndexMap;
use pycompat::date::DateTime;
use pycompat::json::{Key, Object, Value};
use pycompat::number::{parse_float, round_to};
use pycompat::text::{Major, capitalize, join_words, major};
use sha2::{Digest, Sha256};

use super::days::{instant, object, seconds, text, whole};
use crate::import::{Budget, Stop};
use crate::labs::row::block;

const PREFIX: &str = "HKWorkoutActivityType";
/// What a workout takes beside its activity's name, as it is kept and as it is written
const WORKOUT_HOLD: usize = 1600;

/// A workout's stable identity: the same in every export that holds it. `start` and `end` are in UTC.
fn key(start: &str, end: &str, activity: &str) -> String {
    let hash = Sha256::digest(format!("{start}|{end}|{activity}"));
    let hex: String = hash.iter().take(8).map(|b| format!("{b:02x}")).collect();
    format!("apple-health:workout:{hex}")
}

/// The activity's words: "TraditionalStrengthTraining" as "traditional strength training"
fn words(activity: &str) -> String {
    let mut out = String::with_capacity(activity.len() + 8);
    for (at, c) in activity.chars().enumerate() {
        if c.is_uppercase() && (c.is_ascii() || major(c) != Major::C) && at > 0 {
            out.push(' ');
        }
        // a character Python's Unicode doesn't know keeps its case
        if c.is_ascii() || major(c) != Major::C {
            out.extend(c.to_lowercase());
        } else {
            out.push(c);
        }
    }
    join_words(&out)
}

/// A heart rate a workout's statistics give, in bpm: "avg" and "max", with how many of the two can't be written
pub(super) fn heart(average: Option<&str>, maximum: Option<&str>) -> (Object, u64) {
    let mut out = Vec::new();
    let mut not_finite = 0;
    for (name, said) in [("avg", average), ("max", maximum)] {
        match said.and_then(parse_float) {
            Some(v) if v.is_finite() => out.push((name, Value::Float(round_to(v, 1)))),
            Some(_) => not_finite += 1,
            None => {}
        }
    }
    (object(out), not_finite)
}

/// How long a workout was, in seconds: what it says, else from its start to its end. The second value says that what it
/// said was no number to keep.
pub(super) fn length(
    duration: Option<&str>,
    unit: Option<&str>,
    start: &DateTime,
    end: &DateTime,
) -> (f64, bool) {
    let between = seconds(instant(end) - instant(start));
    let each = match unit {
        Some("s" | "sec") => 1.0,
        Some("hr" | "h") => 3600.0,
        _ => 60.0,
    };
    match duration.and_then(parse_float).map(|v| v * each) {
        Some(v) if v.is_finite() => (v, false),
        Some(_) => (between, true),
        None => (between, false),
    }
}

/// The workouts of an export, by their start, end and activity
#[derive(Default)]
pub(super) struct Workouts(IndexMap<(i64, i64, String), Object>);

impl Workouts {
    /// A workout of `length` seconds. Of one seen before, only a heart rate it lacked is taken.
    pub(super) fn add(
        &mut self,
        activity_type: &str,
        start: &DateTime,
        end: &DateTime,
        length: f64,
        heart: Option<Object>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let activity = match activity_type.strip_prefix(PREFIX).unwrap_or(activity_type) {
            "" => "Other",
            named => named,
        };
        let at = (instant(start), instant(end), activity.to_owned());
        if !self.0.contains_key(&at) {
            let (Some(from), Some(to)) = (start.to_utc(), end.to_utc()) else {
                return Ok(());
            };
            let (from, to) = (from.isoformat(), to.isoformat());
            // the activity is kept three ways, each of at most some bytes for one of its own
            b.hold(WORKOUT_HOLD + 8 * block(activity.len()))?;
            let words = words(activity);
            let entry = object([
                ("key", Value::Str(key(&from, &to, activity_type))),
                ("start", Value::Str(from)),
                ("end", Value::Str(to)),
                ("name", Value::Str(capitalize(&words))),
                ("kind", text(&words.replace(' ', "_"))),
                ("minutes", whole((length / 60.0).round_ties_even())),
            ]);
            self.0.insert(at.clone(), entry);
        }
        if let (Some(heart), Some(entry)) = (heart, self.0.get_mut(&at))
            && !heart.is_empty()
            && !entry.contains_key("hr")
        {
            entry.insert(Key::from("hr".to_owned()), Value::Object(heart));
        }
        Ok(())
    }

    /// By their start
    pub(super) fn list(self) -> Vec<Value> {
        let mut out: Vec<Object> = self.0.into_values().collect();
        out.sort_by(|a, b| start_of(a).cmp(start_of(b)));
        out.into_iter().map(Value::Object).collect()
    }
}

fn start_of(entry: &Object) -> &str {
    match entry.get("start") {
        Some(Value::Str(start)) => start,
        _ => "",
    }
}
