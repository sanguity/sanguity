//! Sleep: the segments of each source, grouped into sessions, and each day's stages from the source that slept best

use std::collections::{BTreeMap, BTreeSet};

use indexmap::IndexMap;
use pycompat::date::DateTime;

use super::days::{Points, instant, seconds};
use crate::import::{Budget, Stop};
use crate::labs::row::block;

/// Segments closer than this are one night, in microseconds
const SESSION_GAP: i64 = 2 * 3600 * 1_000_000;
/// What a segment takes, with the room its list has spare and the copy made to sort it
const SEGMENT_HOLD: usize = 160;
/// What one day of one source takes, with its five points as they are written
const DAY_HOLD: usize = 1500;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Stage {
    Sleeping,
    Light,
    Deep,
    Rem,
    Awake,
}

impl Stage {
    /// None for a value that isn't sleep: "InBed" overlaps the others
    pub(super) fn of(value: &str) -> Option<Stage> {
        Some(match value.strip_prefix("HKCategoryValueSleepAnalysis")? {
            // "Asleep" is from before iOS 16
            "Asleep" | "AsleepUnspecified" => Stage::Sleeping,
            "AsleepCore" => Stage::Light,
            "AsleepDeep" => Stage::Deep,
            "AsleepREM" => Stage::Rem,
            "Awake" => Stage::Awake,
            _ => return None,
        })
    }
}

#[derive(Clone, Copy)]
struct Segment {
    start: i64,
    end: i64,
    /// The day of its end, in its own offset
    day: i64,
    stage: Stage,
}

/// One day's stages of one source, in seconds
#[derive(Clone, Copy, Default)]
struct Stages {
    asleep: f64,
    deep: f64,
    rem: f64,
    light: f64,
    awake: f64,
}

#[derive(Default)]
struct Source {
    segments: Vec<Segment>,
    days: BTreeSet<i64>,
}

/// The segments of an export, by source in the order first seen
#[derive(Default)]
pub(super) struct Sleep(IndexMap<String, Source>);

impl Sleep {
    pub(super) fn add(
        &mut self,
        source: &str,
        start: &DateTime,
        end: &DateTime,
        stage: Stage,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let segment = Segment {
            start: instant(start),
            end: instant(end),
            day: end.date.ordinal(),
            stage,
        };
        if !self.0.contains_key(source) {
            b.hold(block(source.len()) + size_of::<Source>() + 64)?;
            self.0.insert(source.to_owned(), Source::default());
        }
        let Some(of) = self.0.get_mut(source) else {
            return Ok(());
        };
        b.hold(SEGMENT_HOLD)?;
        if of.days.insert(segment.day) {
            b.hold(DAY_HOLD)?;
        }
        of.segments.push(segment);
        Ok(())
    }

    pub(super) fn points(self, out: &mut Points) {
        // by day, the rank of the source taken and its stages
        let mut best: BTreeMap<i64, ((bool, f64), Stages)> = BTreeMap::new();
        for source in self.0.into_values() {
            for (day, a) in days(source.segments) {
                let rank = (a.deep + a.rem + a.light > 0.0, a.asleep);
                if a.asleep != 0.0 && best.get(&day).is_none_or(|held| rank > held.0) {
                    best.insert(day, (rank, a));
                }
            }
        }
        for (day, (_, a)) in best {
            out.put("sleep_h", day, a.asleep / 3600.0);
            for (key, seconds) in [
                ("sleep_deep_min", a.deep),
                ("sleep_rem_min", a.rem),
                ("sleep_light_min", a.light),
                ("sleep_awake_min", a.awake),
            ] {
                if seconds != 0.0 {
                    out.put(key, day, seconds / 60.0);
                }
            }
        }
    }
}

/// Each day's stages of one source: a session is a day's by its end
fn days(mut segments: Vec<Segment>) -> IndexMap<i64, Stages> {
    segments.sort_by_key(|s| s.start);
    let mut out: IndexMap<i64, Stages> = IndexMap::new();
    let mut rest = segments.as_mut_slice();
    while let Some(first) = rest.first() {
        let mut last = first.end;
        let n = rest
            .iter()
            .take_while(|s| {
                let near = s.start - last <= SESSION_GAP;
                if near {
                    last = last.max(s.end);
                }
                near
            })
            .count();
        let Some((session, after)) = rest.split_at_mut_checked(n.max(1)) else {
            break;
        };
        session_into(session, &mut out);
        rest = after;
    }
    out
}

/// A session's stages, with overlaps trimmed (later segments yield to earlier ones), so that no minute counts twice
fn session_into(session: &mut [Segment], out: &mut IndexMap<i64, Stages>) {
    // the day of the first of those that end last
    let Some(latest) = session
        .iter()
        .copied()
        .reduce(|a, b| if b.end > a.end { b } else { a })
    else {
        return;
    };
    let a = out.entry(latest.day).or_default();
    session.sort_by_key(|s| (s.start, s.end));
    let mut cursor: Option<i64> = None;
    for s in session.iter() {
        let start = cursor.map_or(s.start, |at| s.start.max(at));
        if s.end <= start {
            continue;
        }
        cursor = Some(cursor.map_or(s.end, |at| at.max(s.end)));
        let sec = seconds(s.end - start);
        if s.stage != Stage::Awake {
            a.asleep += sec;
        }
        match s.stage {
            Stage::Deep => a.deep += sec,
            Stage::Rem => a.rem += sec,
            Stage::Light => a.light += sec,
            Stage::Awake => a.awake += sec,
            Stage::Sleeping => {}
        }
    }
}
