//! The rows the summaries are worked out from: what `Store.summary` and the modules it asks (`server/glucose.py`,
//! `server/cycle.py`) ask of the database, by the same statements, and no more of it than they use

use std::collections::BTreeMap;

use rusqlite::{Row, params};

use crate::error::StoreError;
use crate::watchdb::WatchDb;
use crate::watchdb::tables::{Cycle, Exercise, Glucose, Sample, Stage, Vital};
use crate::watchdb::take::number;

/// How a day's heart rate variability was measured
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Method {
    /// Health Connect's
    Rmssd,
    /// Apple Health's
    Sdnn,
}

/// A day of one type of reading, from `samples` or from `buckets`. A text or a number that isn't one counts for nothing
#[derive(Clone, PartialEq)]
pub struct Spread {
    /// The type in the table; a bucket of an iPhone's heart rate variability is given as `heart_rate_variability`
    pub kind: &'static str,
    /// Of `heart_rate_variability` alone. A reading measured in a way nobody says is in none
    pub method: Option<Method>,
    pub day: String,
    /// None where the day's buckets have no average
    pub sum: Option<f64>,
    pub n: f64,
    pub min: Option<f64>,
    pub max: Option<f64>,
}

/// A day's totals, each of them one sender's and never two added, which may count the same steps: the Android app's, else
/// the iPhone's, else another's, of several the one whose name sorts first
#[derive(Clone, PartialEq)]
pub struct DayTotal {
    pub day: String,
    pub steps: Option<f64>,
    pub distance: Option<f64>,
    pub active_cal: Option<f64>,
    pub total_cal: Option<f64>,
}

/// A night as Health Connect says it
#[derive(Clone, PartialEq)]
pub struct Slept {
    pub day: String,
    pub duration: Option<f64>,
    /// A JSON array; an older version kept it as the phone sent it
    pub stages: String,
}

/// What one source of Health Auto Export's counted in a day
#[derive(Clone, PartialEq)]
pub struct PointSum {
    pub key: String,
    pub day: String,
    pub src: String,
    pub sum: f64,
}

/// A day of one of Health Auto Export's metrics, all its sources together
#[derive(Clone, PartialEq)]
pub struct PointSpread {
    pub key: String,
    pub day: String,
    pub sum: f64,
    pub n: u64,
    pub min: f64,
    pub max: f64,
}

/// A recording or a notification, without its samples
#[derive(Clone, PartialEq)]
pub struct Recording {
    /// A JSON object
    pub meta: String,
    /// Whether its samples are kept
    pub wave: bool,
}

/// The rows asked for. A row on no day is in none of them
#[derive(Default, Clone, PartialEq)]
pub struct Rows {
    /// The last time zone an upload named
    pub zone: Option<String>,
    /// When the last upload said it was sent
    pub last_payload: Option<String>,
    /// By type and method, in the order of [`MEASURED`] and then [`AVERAGED`]; of each, by day
    pub samples: Vec<Spread>,
    /// By type and method, in the order of [`MEASURED`]; of each, by day
    pub buckets: Vec<Spread>,
    /// By day
    pub totals: Vec<DayTotal>,
    /// As they were written
    pub sleep: Vec<Slept>,
    /// Workouts, by start
    pub exercise: Vec<Exercise>,
    /// Blood pressure and body temperature from the phones, by type, time and id
    pub home: Vec<Sample>,
    /// The same from Health Auto Export, by type, time and source
    pub vitals: Vec<Vital>,
    /// In the order the first point of each was written
    pub point_sums: Vec<PointSum>,
    /// In the order the first point of each was written
    pub point_spreads: Vec<PointSpread>,
    /// Health Auto Export's stages of sleep, as they were written
    pub stages: Vec<Stage>,
    /// Every reading, by app, source and id
    pub glucose: Vec<Glucose>,
    /// By start and key
    pub ecg: Vec<Recording>,
    /// Each dose's row, a JSON array, by start and key
    pub doses: Vec<String>,
    /// By day, kind, app, source and id; none where they aren't asked for
    pub cycle: Vec<Cycle>,
}

/// How a reading of heart rate variability was measured: as it says, or, in a row from before one could, by its app
const HOW: &str = "COALESCE(method, CASE WHEN app = 'healthkit_ios' THEN 'sdnn' ELSE 'rmssd' END)";
const VARIABILITY: &str = "heart_rate_variability";

/// The types whose day is its samples and its buckets together, and the type such a bucket has
pub const MEASURED: [(&str, Option<Method>, &str); 7] = [
    ("heart_rate", None, "heart_rate"),
    (VARIABILITY, Some(Method::Rmssd), VARIABILITY),
    (
        VARIABILITY,
        Some(Method::Sdnn),
        "heart_rate_variability_sdnn",
    ),
    ("oxygen_saturation", None, "oxygen_saturation"),
    ("respiratory_rate", None, "respiratory_rate"),
    ("vo2_max", None, "vo2_max"),
    ("skin_temperature", None, "skin_temperature"),
];

/// The types whose day is the average of its samples
pub const AVERAGED: [&str; 7] = [
    "resting_heart_rate",
    "weight",
    "body_fat",
    "lean_body_mass",
    "bone_mass",
    "body_water_mass",
    "basal_metabolic_rate",
];

/// A text, or nothing for anything else
fn text(row: &Row<'_>, at: usize) -> rusqlite::Result<Option<String>> {
    let value = row.get_ref(at)?;
    Ok(value.as_str_or_null().ok().flatten().map(str::to_owned))
}

fn amount(row: &Row<'_>, at: usize) -> rusqlite::Result<Option<f64>> {
    Ok(number(row.get_ref(at)?))
}

/// A day's sums and the like, after its day; none on no day
fn spread(
    row: &Row<'_>,
    kind: &'static str,
    method: Option<Method>,
) -> rusqlite::Result<Option<Spread>> {
    let Some(day) = text(row, 0)? else {
        return Ok(None);
    };
    Ok(Some(Spread {
        kind,
        method,
        day,
        sum: amount(row, 1)?,
        n: amount(row, 2)?.unwrap_or(0.0),
        min: amount(row, 3)?,
        max: amount(row, 4)?,
    }))
}

impl WatchDb {
    /// What the summaries are worked out from. The cycle records are given only where they are `tracked`, which the
    /// person says
    pub fn figures(&self, tracked: bool) -> Result<Rows, StoreError> {
        let (point_sums, point_spreads) = self.points()?;
        Ok(Rows {
            zone: self.zone()?,
            last_payload: self.meta("last_payload")?,
            samples: self.samples()?,
            buckets: self.buckets()?,
            totals: self.day_totals()?,
            sleep: self.sleep()?,
            exercise: self.exercise()?,
            home: self.home()?,
            vitals: self.vitals()?,
            point_sums,
            point_spreads,
            stages: self.stages()?,
            glucose: self.glucose()?,
            ecg: self.all(
                "SELECT meta, wave IS NOT NULL FROM ecg ORDER BY start, key",
                |row| {
                    Ok(Some(Recording {
                        meta: row.get(0)?,
                        wave: row.get(1)?,
                    }))
                },
            )?,
            doses: self.all("SELECT row FROM hae_doses ORDER BY start, key", |row| {
                row.get(0)
            })?,
            cycle: if tracked { self.cycle()? } else { Vec::new() },
        })
    }

    /// The heart rate readings from `start` to `end`, for a workout that came without its own
    pub fn heart_rate(&self, start: i64, end: i64) -> Result<Vec<(i64, f64)>, StoreError> {
        let mut asked = self.db.prepare_cached(
            "SELECT t, v FROM samples WHERE type='heart_rate' AND t BETWEEN ? AND ? \
             AND typeof(v) IN ('integer', 'real')",
        )?;
        let rows = asked.query_map([start, end], |row| Ok((row.get(0)?, row.get(1)?)))?;
        Ok(rows.collect::<Result<_, _>>()?)
    }

    /// Gives `take` each recording's key and packed samples, one at a time
    pub fn waves<E: From<StoreError>>(
        &self,
        mut take: impl FnMut(&str, &[u8]) -> Result<(), E>,
    ) -> Result<(), E> {
        let sql = "SELECT key, wave FROM ecg WHERE wave IS NOT NULL";
        let mut asked = self.db.prepare(sql).map_err(StoreError::from)?;
        let mut rows = asked.query([]).map_err(StoreError::from)?;
        while let Some(row) = rows.next().map_err(StoreError::from)? {
            let key: String = row.get(0).map_err(StoreError::from)?;
            let wave = row.get_ref(1).map_err(StoreError::from)?;
            let wave = wave.as_blob().map_err(|_| StoreError::Body {
                table: "ecg",
                column: "wave",
            })?;
            take(&key, wave)?;
        }
        Ok(())
    }

    /// Each row `read` gives something for
    fn all<T>(
        &self,
        sql: &str,
        mut read: impl FnMut(&Row<'_>) -> rusqlite::Result<Option<T>>,
    ) -> Result<Vec<T>, StoreError> {
        let mut asked = self.db.prepare(sql)?;
        let mut rows = asked.query([])?;
        let mut found = Vec::new();
        while let Some(row) = rows.next()? {
            found.extend(read(row)?);
        }
        Ok(found)
    }

    /// One statement a type, as the receiver has it, so that SQLite adds a day's readings in the same order
    fn samples(&self) -> Result<Vec<Spread>, StoreError> {
        let mut found = Vec::new();
        let measured = MEASURED.map(|(kind, method, _)| (kind, method));
        let averaged = AVERAGED.map(|kind| (kind, None));
        for (kind, method) in measured.into_iter().chain(averaged) {
            let which = match method {
                None => "1".to_owned(),
                Some(Method::Rmssd) => format!("{HOW} = 'rmssd'"),
                Some(Method::Sdnn) => format!("{HOW} = 'sdnn'"),
            };
            let mut asked = self.db.prepare_cached(&format!(
                "SELECT day, SUM(v), COUNT(*), MIN(v), MAX(v) FROM samples WHERE type=? AND {which} \
                 AND typeof(v) IN ('integer', 'real') GROUP BY day"
            ))?;
            let mut rows = asked.query([kind])?;
            while let Some(row) = rows.next()? {
                found.extend(spread(row, kind, method)?);
            }
        }
        Ok(found)
    }

    fn buckets(&self) -> Result<Vec<Spread>, StoreError> {
        let mut found = Vec::new();
        for (kind, method, held_as) in MEASURED {
            let mut asked = self.db.prepare_cached(
                "SELECT day, SUM(avg*n), SUM(n), MIN(min), MAX(max) FROM buckets WHERE type=? \
                 AND typeof(avg) IN ('integer', 'real', 'null') AND typeof(n) IN ('integer', 'real', 'null') \
                 GROUP BY day",
            )?;
            let mut rows = asked.query([held_as])?;
            while let Some(row) = rows.next()? {
                found.extend(spread(row, kind, method)?);
            }
        }
        Ok(found)
    }

    fn day_totals(&self) -> Result<Vec<DayTotal>, StoreError> {
        let mut days: BTreeMap<String, [Option<f64>; 4]> = BTreeMap::new();
        self.all(
            "SELECT day, steps, distance, active_cal, total_cal FROM totals \
             ORDER BY sender = 'health_connect' DESC, sender = 'healthkit_ios' DESC, sender",
            |row| {
                if let Some(day) = text(row, 0)? {
                    let held = days.entry(day).or_default();
                    for (at, total) in held.iter_mut().enumerate() {
                        // a total one sender left out is the next one's
                        if total.is_none() {
                            *total = amount(row, at + 1)?;
                        }
                    }
                }
                Ok(None::<()>)
            },
        )?;
        let totals = days.into_iter();
        Ok(totals
            .map(|(day, [steps, distance, active_cal, total_cal])| DayTotal {
                day,
                steps,
                distance,
                active_cal,
                total_cal,
            })
            .collect())
    }

    fn sleep(&self) -> Result<Vec<Slept>, StoreError> {
        self.all("SELECT day, duration, stages FROM sleep", |row| {
            let Some(day) = text(row, 0)? else {
                return Ok(None);
            };
            let stages = text(row, 2)?.filter(|stages| !stages.is_empty());
            Ok(Some(Slept {
                day,
                duration: amount(row, 1)?,
                stages: stages.unwrap_or_else(|| "[]".to_owned()),
            }))
        })
    }

    fn exercise(&self) -> Result<Vec<Exercise>, StoreError> {
        self.all(
            "SELECT start_t, end_t, type, name, title, duration, hr, src, uuid, day FROM exercise ORDER BY start_t",
            |row| {
                Ok(Some(Exercise {
                    uuid: text(row, 8)?.unwrap_or_default(),
                    start: row.get(0)?,
                    end: row.get(1)?,
                    day: text(row, 9)?.unwrap_or_default(),
                    kind: text(row, 2)?,
                    name: text(row, 3)?,
                    title: text(row, 4)?,
                    duration: amount(row, 5)?,
                    src: text(row, 7)?,
                    hr: text(row, 6)?,
                }))
            },
        )
    }

    fn home(&self) -> Result<Vec<Sample>, StoreError> {
        let mut found = Vec::new();
        for kind in ["blood_pressure", "body_temperature"] {
            let mut asked = self.db.prepare_cached(
                "SELECT t, day, v, v2, v3, src, app, uuid, method FROM samples WHERE type=? ORDER BY t, uuid",
            )?;
            let mut rows = asked.query([kind])?;
            while let Some(row) = rows.next()? {
                let (Some(day), Some(v)) = (text(row, 1)?, amount(row, 2)?) else {
                    continue;
                };
                found.push(Sample {
                    kind: kind.to_owned(),
                    uuid: text(row, 7)?.unwrap_or_default(),
                    t: row.get(0)?,
                    day,
                    v,
                    v2: amount(row, 3)?,
                    src: text(row, 5)?,
                    v3: amount(row, 4)?,
                    app: text(row, 6)?,
                    method: text(row, 8)?,
                });
            }
        }
        Ok(found)
    }

    fn vitals(&self) -> Result<Vec<Vital>, StoreError> {
        let mut found = Vec::new();
        for kind in ["bp", "temp"] {
            let mut asked = self.db.prepare_cached(
                "SELECT t, day, v, v2, v3, src FROM hae_vitals WHERE kind=? ORDER BY t, src",
            )?;
            let mut rows = asked.query(params![kind])?;
            while let Some(row) = rows.next()? {
                let (Some(day), Some(v)) = (text(row, 1)?, amount(row, 2)?) else {
                    continue;
                };
                found.push(Vital {
                    kind: kind.to_owned(),
                    src: text(row, 5)?.unwrap_or_default(),
                    t: row.get(0)?,
                    day,
                    v,
                    v2: amount(row, 3)?,
                    v3: amount(row, 4)?,
                });
            }
        }
        Ok(found)
    }

    /// Health Auto Export's points, added up as they are read: they may be far more than the days they are of. Each is
    /// added in the order they were written, one by one, as the receiver adds them
    fn points(&self) -> Result<(Vec<PointSum>, Vec<PointSpread>), StoreError> {
        let (mut sums, mut spreads) = (Vec::new(), Vec::new());
        let mut sum_at: BTreeMap<(String, String, String), usize> = BTreeMap::new();
        let mut spread_at: BTreeMap<(String, String), usize> = BTreeMap::new();
        self.all("SELECT key, src, day, v, mn, mx FROM hae_points", |row| {
            let (Some(key), Some(day)) = (text(row, 0)?, text(row, 2)?) else {
                return Ok(None);
            };
            let Some(v) = amount(row, 3)? else {
                return Ok(None);
            };
            let src = text(row, 1)?.unwrap_or_default();
            let (low, high) = (amount(row, 4)?.unwrap_or(v), amount(row, 5)?.unwrap_or(v));
            let at = *sum_at
                .entry((key.clone(), day.clone(), src.clone()))
                .or_insert(sums.len());
            match sums.get_mut(at) {
                Some(PointSum { sum, .. }) => *sum += v,
                None => sums.push(PointSum {
                    key: key.clone(),
                    day: day.clone(),
                    src,
                    // a zero loses its sign
                    sum: 0.0 + v,
                }),
            }
            let at = *spread_at
                .entry((key.clone(), day.clone()))
                .or_insert(spreads.len());
            match spreads.get_mut(at) {
                Some(PointSpread {
                    sum, n, min, max, ..
                }) => {
                    *sum += v;
                    *n += 1;
                    *min = if low < *min { low } else { *min };
                    *max = if high > *max { high } else { *max };
                }
                None => spreads.push(PointSpread {
                    key,
                    day,
                    sum: v,
                    n: 1,
                    min: low,
                    max: high,
                }),
            }
            Ok(None::<()>)
        })?;
        Ok((sums, spreads))
    }

    fn stages(&self) -> Result<Vec<Stage>, StoreError> {
        self.all("SELECT src, start, end_, stage FROM hae_sleep", |row| {
            Ok(Some(Stage {
                src: text(row, 0)?.unwrap_or_default(),
                start: row.get(1)?,
                end: row.get(2)?,
                stage: row.get(3)?,
            }))
        })
    }

    fn glucose(&self) -> Result<Vec<Glucose>, StoreError> {
        self.all(
            "SELECT app, src, id, t, wall, v, kind FROM glucose ORDER BY app, src, id",
            |row| {
                Ok(Some(Glucose {
                    app: row.get(0)?,
                    src: row.get(1)?,
                    id: row.get(2)?,
                    // the table doesn't say
                    sent_id: false,
                    t: row.get(3)?,
                    wall: row.get(4)?,
                    v: row.get(5)?,
                    kind: row.get(6)?,
                }))
            },
        )
    }

    /// Every cycle record, by day, kind, app, source and id
    pub fn cycle(&self) -> Result<Vec<Cycle>, StoreError> {
        self.all(
            "SELECT app, kind, src, day, end_day, v, v2, id FROM cycle ORDER BY day, kind, app, src, id",
            |row| {
                Ok(Some(Cycle {
                    app: row.get(0)?,
                    kind: row.get(1)?,
                    id: row.get(7)?,
                    // the table doesn't say
                    sent_id: false,
                    src: text(row, 2)?,
                    day: text(row, 3)?,
                    end_day: text(row, 4)?,
                    v: text(row, 5)?,
                    v2: text(row, 6)?,
                }))
            },
        )
    }
}
