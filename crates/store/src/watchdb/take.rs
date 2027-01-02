//! What an upload said, written into the database, as `Store._ingest` and `Store._ingest_hae` of `watch/receiver.py`
//! write it

use std::collections::HashMap;

use pycompat::json::{self, Options, Style, Value};
use pycompat::number::parse_float;
use rusqlite::ffi;
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension, params};

use crate::error::StoreError;
use crate::watchdb::tables::{
    Bucket, Cycle, Deletion, Ecg, Exercise, Glucose, Night, Said, Taken, Total, Tracking, Upload,
};
use crate::watchdb::{Moment, WatchDb, set_meta};

/// What an upload changed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// The database has it already
    Nothing,
    /// It is written: this many of its records, as the receiver's log counts them
    Records(u64),
    /// It holds nothing for the database
    Passed,
    /// It can't be read, or doesn't go with a row there is
    NotRead,
}

/// A reading by its key
const READING: &str = "DELETE FROM samples WHERE type=? AND uuid=?";
/// A series' samples by theirs, from the first id they can have to the one after the last
const SERIES: &str = "DELETE FROM samples WHERE type=? AND uuid>=? AND uuid<?";
/// The ids an upload says are deleted, for the tables whose key doesn't begin with the id
const GONE: &str =
    "CREATE TEMP TABLE IF NOT EXISTS gone(kind TEXT, id TEXT, PRIMARY KEY(kind, id)) WITHOUT ROWID;
     DELETE FROM temp.gone;";
const GLUCOSE_GONE: &str =
    "DELETE FROM glucose WHERE app != 'hae' AND id IN (SELECT id FROM temp.gone)";
const CYCLE_GONE: &str =
    "DELETE FROM cycle WHERE app != 'hae' AND (kind, id) IN (SELECT kind, id FROM temp.gone)";

/// An iPhone's `app`
const IPHONE: &str = "healthkit_ios";

/// The types of a reading, whose deletions are of `samples`
const SAMPLES: [&str; 15] = [
    "heart_rate",
    "resting_heart_rate",
    "heart_rate_variability",
    "oxygen_saturation",
    "respiratory_rate",
    "skin_temperature",
    "body_temperature",
    "blood_pressure",
    "weight",
    "body_fat",
    "lean_body_mass",
    "bone_mass",
    "body_water_mass",
    "basal_metabolic_rate",
    "vo2_max",
];

/// The `kind` of `cycle` that an upload's word for a cycle record's type is (`cycle.HC`)
fn cycle_kind(word: &str) -> Option<&'static str> {
    Some(match word {
        "menstruation_flow" => "flow",
        "menstruation_period" => "period",
        "ovulation_test" => "ovulation",
        "cervical_mucus" => "mucus",
        "intermenstrual_bleeding" => "spotting",
        _ => return None,
    })
}

/// A stored number as the receiver's `number` reads it: an older version kept some as the words a phone sent. None for
/// what isn't a finite number
pub(super) fn number(value: ValueRef<'_>) -> Option<f64> {
    let value = match value {
        ValueRef::Integer(whole) => whole as f64,
        ValueRef::Real(real) => real,
        ValueRef::Text(text) => parse_float(std::str::from_utf8(text).ok()?)?,
        ValueRef::Null | ValueRef::Blob(_) => return None,
    };
    value.is_finite().then_some(value)
}

/// Python's `x or 0`, by which a zero loses its sign
fn or_zero(value: Option<f64>) -> f64 {
    value.filter(|value| *value != 0.0).unwrap_or(0.0)
}

impl WatchDb {
    /// Writes what an upload says, all of it or, with an error, nothing. `digest` is the SHA-256 of its payload, in hex: an
    /// upload whose digest is there changes nothing. The mark that the archive holds cycle records, to be cleaned of them
    /// if the profile doesn't keep them, is set first whatever the upload is, and stays with an error too
    pub fn take(&mut self, said: &Said, digest: &str, now: Moment) -> Result<Changed, StoreError> {
        let at = now.utc()?;
        self.mark(said.tracking)?;
        let taken = match &said.upload {
            Upload::Rows(taken) => taken,
            Upload::Passed => return Ok(Changed::Passed),
            Upload::NotRead => return Ok(Changed::NotRead),
        };
        // rolled back where it is dropped before it is committed
        let all = self.db.transaction()?;
        let there = all
            .prepare_cached("SELECT 1 FROM processed WHERE digest = ?1")?
            .exists([digest])?;
        if there {
            return Ok(Changed::Nothing);
        }
        if let Some(zone) = &taken.zone {
            set_meta(&all, "tz", zone)?;
        }
        let records = rows(&all, taken, said.tracking)?;
        all.prepare_cached("INSERT INTO processed VALUES(?,?,?)")?
            .execute(params![taken.sequence.unwrap_or(0), digest, at.isoformat()])?;
        let sent = match &taken.last_payload {
            Some(sent) => sent.clone(),
            None => at.without_micros().isoformat(),
        };
        set_meta(&all, "last_payload", &sent)?;
        all.commit()?;
        Ok(Changed::Records(records))
    }

    /// Marks the archive as one that holds cycle records
    pub(super) fn mark(&mut self, tracking: Tracking) -> Result<(), StoreError> {
        let due = match tracking {
            Tracking::Nothing => false,
            // where it says so already it keeps its place among the marks, as 0.4.2 leaves it
            Tracking::Kept => self.meta("cycle_clean")?.as_deref() != Some("0"),
            Tracking::Unwanted => true,
        };
        if due {
            set_meta(&self.db, "cycle_clean", "0")?;
        }
        Ok(())
    }
}

/// Every row of an upload, and how many records they are
fn rows(db: &Connection, taken: &Taken, tracking: Tracking) -> Result<u64, StoreError> {
    let mut put = db.prepare_cached(
        "INSERT OR REPLACE INTO samples(type, uuid, t, day, v, v2, src, v3, app, method) VALUES(?,?,?,?,?,?,?,?,?,?)",
    )?;
    for s in &taken.samples {
        put.execute(params![
            s.kind, s.uuid, s.t, s.day, s.v, s.v2, s.src, s.v3, s.app, s.method
        ])?;
    }
    for one in &taken.buckets {
        bucket(db, one)?;
    }
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO sleep VALUES(?,?,?,?,?,?)")?;
    for s in &taken.sleep {
        let duration = or_zero(Some(s.duration));
        put.execute(params![s.uuid, s.end, s.day, duration, s.stages, s.src])?;
    }
    exercise(db, &taken.exercise)?;
    glucose(db, &taken.glucose, &taken.deletions)?;
    if tracking == Tracking::Kept {
        set_meta(db, "cycle_clean", "0")?;
        cycle(db, &taken.cycle, &taken.deletions)?;
    }
    for one in &taken.totals {
        total(db, one)?;
    }
    for deletion in &taken.deletions {
        delete(db, deletion)?;
    }
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO hae_points VALUES(?,?,?,?,?,?,?)")?;
    for p in &taken.points {
        put.execute(params![p.key, p.src, p.t, p.day, p.v, p.min, p.max])?;
    }
    nights(db, &taken.nights)?;
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO hae_vitals VALUES(?,?,?,?,?,?,?)")?;
    for v in &taken.vitals {
        put.execute(params![v.kind, v.src, v.t, v.day, v.v, v.v2, v.v3])?;
    }
    for one in &taken.ecg {
        ecg(db, one)?;
    }
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO hae_doses VALUES(?,?,?)")?;
    let mut doses = 0;
    for d in &taken.doses {
        if d.row.is_some() {
            put.execute(params![d.key, d.start, d.row])?;
            doses += 1;
        } else {
            db.prepare_cached("DELETE FROM hae_doses WHERE key=?")?
                .execute([&d.key])?;
        }
    }
    let cycle = match tracking {
        Tracking::Kept => taken.cycle.len(),
        Tracking::Nothing | Tracking::Unwanted => 0,
    };
    let counted = [
        taken.samples.len(),
        taken.buckets.len(),
        taken.sleep.len(),
        taken.exercise.len(),
        taken.glucose.len(),
        cycle,
        taken.points.len(),
        taken.nights.len(),
        taken.vitals.len(),
        taken.ecg.len(),
        doses,
    ];
    Ok(counted.iter().map(|&count| count as u64).sum())
}

/// An hour or a day of a count: a whole one replaces what is there, and a part of one is added to it
fn bucket(db: &Connection, new: &Bucket) -> Result<(), StoreError> {
    let old = db
        .prepare_cached("SELECT n, avg, min, max, total FROM buckets WHERE type=? AND start=?")?
        .query_row(params![new.kind, new.start], |row| {
            let of = |at: usize| row.get_ref(at).map(number);
            Ok([of(0)?, of(1)?, of(2)?, of(3)?, of(4)?])
        })
        .optional()?;
    let (mut n, mut avg, mut min, mut max, mut total) =
        (or_zero(Some(new.n)), new.avg, new.min, new.max, new.total);
    if let Some([there, old_avg, old_min, old_max, old_total]) = old
        && !new.complete
    {
        let there = or_zero(there);
        let all = there + n;
        avg = match (avg, old_avg) {
            (Some(avg), Some(old)) if all != 0.0 => Some((old * there + avg * n) / all),
            (avg, old) => avg.or(old),
        };
        // the new one where neither is less, as Python's min and max
        min = match (min, old_min) {
            (Some(min), Some(old)) => Some(if old < min { old } else { min }),
            (min, old) => min.or(old),
        };
        max = match (max, old_max) {
            (Some(max), Some(old)) => Some(if old > max { old } else { max }),
            (max, old) => max.or(old),
        };
        total = match (total, old_total) {
            (None, None) => None,
            (total, old) => Some(or_zero(total) + or_zero(old)),
        };
        n = all;
    }
    db.prepare_cached("INSERT OR REPLACE INTO buckets VALUES(?,?,?,?,?,?,?,?,?)")?
        .execute(params![
            new.kind, new.start, new.end, new.day, n, avg, min, max, total
        ])?;
    Ok(())
}

fn exercise(db: &Connection, all: &[Exercise]) -> Result<(), StoreError> {
    let mut put = db.prepare_cached(
        "INSERT OR REPLACE INTO exercise(uuid, start_t, end_t, day, type, name, title, duration, src, hr) \
         VALUES(?,?,?,?,?,?,?,?,?,?)",
    )?;
    for e in all {
        put.execute(params![
            e.uuid, e.start, e.end, e.day, e.kind, e.name, e.title, e.duration, e.src, e.hr
        ])?;
    }
    Ok(())
}

/// Readings, each in place of an iPhone's own copy from when its readings were kept as the Android app's; then the
/// deletions, which take a reading out whichever phone sent it, but never Health Auto Export's, whose ids are times
fn glucose(
    db: &Connection,
    readings: &[Glucose],
    deletions: &[Deletion],
) -> Result<(), StoreError> {
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO glucose VALUES(?,?,?,?,?,?,?)")?;
    for g in readings {
        put.execute(params![g.app, g.src, g.id, g.t, g.wall, g.v, g.kind])?;
        if g.app == IPHONE && g.sent_id {
            db.prepare_cached("DELETE FROM glucose WHERE app='hc' AND src=? AND id=?")?
                .execute([&g.src, &g.id])?;
        }
    }
    let gone = deletions
        .iter()
        .filter(|deletion| deletion.kind.as_deref() == Some("blood_glucose"))
        .map(|deletion| ("", deletion.uuid.as_str()));
    delete_listed(db, gone, GLUCOSE_GONE)
}

/// Runs `delete` once, with the kinds and ids of `gone` in `temp.gone`: a statement an id would read the whole table for
/// each, as neither table's key begins with the id
fn delete_listed<'a>(
    db: &Connection,
    gone: impl Iterator<Item = (&'a str, &'a str)>,
    delete: &str,
) -> Result<(), StoreError> {
    let mut gone = gone.peekable();
    if gone.peek().is_none() {
        return Ok(());
    }
    db.execute_batch(GONE)?;
    let mut put = db.prepare_cached("INSERT OR IGNORE INTO temp.gone VALUES(?,?)")?;
    for (kind, id) in gone {
        put.execute([kind, id])?;
    }
    db.prepare_cached(delete)?.execute([])?;
    db.execute_batch("DELETE FROM temp.gone")?;
    Ok(())
}

/// Cycle records, as [`glucose`] writes readings
fn cycle(db: &Connection, records: &[Cycle], deletions: &[Deletion]) -> Result<(), StoreError> {
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO cycle VALUES(?,?,?,?,?,?,?,?)")?;
    for c in records {
        put.execute(params![
            c.app, c.kind, c.id, c.src, c.day, c.end_day, c.v, c.v2
        ])?;
        if c.app == IPHONE && c.sent_id {
            db.prepare_cached("DELETE FROM cycle WHERE app='hc' AND kind=? AND id=? AND src=?")?
                .execute(params![c.kind, c.id, c.src])?;
        }
    }
    let gone = deletions.iter().filter_map(|deletion| {
        let kind = deletion.kind.as_deref().and_then(cycle_kind)?;
        Some((kind, deletion.uuid.as_str()))
    });
    delete_listed(db, gone, CYCLE_GONE)
}

/// A sender's totals of a day, compared only with its own: each phone counts its uploads itself
fn total(db: &Connection, new: &Total) -> Result<(), StoreError> {
    let old = db
        .prepare_cached("SELECT seq FROM totals WHERE day=? AND sender=?")?
        .query_row([&new.day, &new.sender], |row| row.get_ref(0).map(number))
        .optional()?;
    if let (Some(old), Some(seq)) = (old, new.seq)
        && (seq as f64) < or_zero(old)
    {
        return Ok(());
    }
    db.prepare_cached(
        "INSERT OR REPLACE INTO totals(day, sender, seq, steps, distance, active_cal, total_cal) VALUES(?,?,?,?,?,?,?)",
    )?
    .execute(params![
        new.day,
        new.sender,
        new.seq.unwrap_or(0),
        new.steps,
        new.distance,
        new.active_cal,
        new.total_cal
    ])?;
    Ok(())
}

/// Takes out a reading, a night or a workout that the phone says it deleted
fn delete(db: &Connection, deletion: &Deletion) -> Result<(), StoreError> {
    let uuid = &deletion.uuid;
    match deletion.kind.as_deref() {
        Some(kind) if SAMPLES.contains(&kind) => {
            db.prepare_cached(READING)?.execute([kind, uuid])?;
            // a series' samples too, "<uuid>#<n>": all from "<uuid>#" to before "<uuid>$", the next character, so that
            // the key finds them
            db.prepare_cached(SERIES)?
                .execute([kind, &format!("{uuid}#"), &format!("{uuid}$")])?;
        }
        Some("sleep") => {
            db.prepare_cached("DELETE FROM sleep WHERE uuid=?")?
                .execute([uuid])?;
        }
        Some("exercise") => {
            db.prepare_cached("DELETE FROM exercise WHERE uuid=?")?
                .execute([uuid])?;
        }
        _ => {}
    }
    Ok(())
}

/// Each record of sleep of Health Auto Export. A whole night takes out what was kept of it: which rows those are is read
/// once, as the table has no key that begins with the night
fn nights(db: &Connection, all: &[Night]) -> Result<(), StoreError> {
    let mut kept: Option<HashMap<String, Vec<i64>>> = None;
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO hae_sleep VALUES(?,?,?,?,?)")?;
    for one in all {
        if let Some(night) = &one.night {
            let kept = match &mut kept {
                Some(kept) => kept,
                empty => empty.insert(kept_nights(db)?),
            };
            // a row that has since been replaced by another night's stays
            let mut take = db.prepare_cached("DELETE FROM hae_sleep WHERE rowid=? AND night=?")?;
            for row in kept.remove(night).unwrap_or_default() {
                take.execute(params![row, night])?;
            }
        }
        for s in &one.stages {
            put.execute(params![s.src, s.start, s.end, s.stage, one.night])?;
            if let (Some(kept), Some(night)) = (&mut kept, &one.night) {
                kept.entry(night.clone())
                    .or_default()
                    .push(db.last_insert_rowid());
            }
        }
    }
    Ok(())
}

/// The rows of each night that is kept
fn kept_nights(db: &Connection) -> Result<HashMap<String, Vec<i64>>, StoreError> {
    let mut kept: HashMap<String, Vec<i64>> = HashMap::new();
    let mut asked = db.prepare_cached("SELECT rowid, night FROM hae_sleep")?;
    let mut rows = asked.query([])?;
    while let Some(row) = rows.next()? {
        if let Ok(night) = row.get_ref(1)?.as_str() {
            kept.entry(night.to_owned()).or_default().push(row.get(0)?);
        }
    }
    Ok(kept)
}

/// The most brackets inside one another that a recording's `meta` has: the receiver writes none inside its object
const DEEPEST: usize = 8;

/// `json.loads` of an object
fn object(text: &str) -> Option<json::Object> {
    let options = Options {
        max_depth: DEEPEST,
        keep_decimals: false,
    };
    match json::read(text, &options).ok()?.value {
        Value::Object(object) => Some(object),
        _ => None,
    }
}

/// `json.dumps` as the receiver calls it
const SPACED: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

/// A recording or a notification: one sent again keeps what only the earlier copy had
fn ecg(db: &Connection, new: &Ecg) -> Result<(), StoreError> {
    const META: StoreError = StoreError::Body {
        table: "ecg",
        column: "meta",
    };
    let old: Option<(String, Option<Vec<u8>>)> = db
        .prepare_cached("SELECT meta, wave FROM ecg WHERE key=?")?
        .query_row([&new.key], |row| Ok((row.get(0)?, row.get(1)?)))
        .optional()
        .map_err(|error| match StoreError::from(error) {
            // a column of another type than the receiver writes
            StoreError::Sql {
                code: ffi::SQLITE_MISMATCH,
            } => META,
            error => error,
        })?;
    let (meta, wave) = match old {
        None => (new.meta.clone(), None),
        Some((meta, wave)) => {
            let mut both = object(&meta).ok_or(META)?;
            for (key, value) in object(&new.meta).ok_or(META)? {
                both.insert(key, value);
            }
            (json::write(&Value::Object(both), SPACED), wave)
        }
    };
    let wave = new.wave.as_ref().or(wave.as_ref());
    db.prepare_cached("INSERT OR REPLACE INTO ecg VALUES(?,?,?,?)")?
        .execute(params![new.key, new.start, meta, wave])?;
    Ok(())
}

#[cfg(test)]
#[path = "../../tests/unit/watch_plans.rs"]
mod plans;
