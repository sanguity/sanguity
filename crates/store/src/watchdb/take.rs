//! What an upload said, written into the database, as `Store._ingest` and `Store._ingest_hae` of `watch/receiver.py`
//! write it

use pycompat::json::{self, Options, Style, Value};
use pycompat::number::parse_float;
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension, params};

use crate::error::StoreError;
use crate::watchdb::tables::{
    Bucket, Cycle, Deletion, Ecg, Exercise, Glucose, Night, Taken, Total, Tracking,
};
use crate::watchdb::{Moment, WatchDb, set_meta};

/// What an upload changed
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Changed {
    /// The database has it already
    Nothing,
    /// It is written: this many of its records, as the receiver's log counts them
    Records(u64),
}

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
    /// upload whose digest is there changes nothing but, for one that holds cycle records its profile doesn't keep, the
    /// mark that the archive is to be cleaned of them, which stays with an error too
    pub fn take(
        &mut self,
        taken: &Taken,
        digest: &str,
        now: Moment,
    ) -> Result<Changed, StoreError> {
        let at = now.utc()?;
        if taken.tracking == Tracking::Unwanted {
            set_meta(&self.db, "cycle_clean", "0")?;
        }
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
        let records = rows(&all, taken)?;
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
}

/// Every row of an upload, and how many records they are
fn rows(db: &Connection, taken: &Taken) -> Result<u64, StoreError> {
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
    if taken.tracking == Tracking::Kept {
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
    for one in &taken.nights {
        night(db, one)?;
    }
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
    let cycle = match taken.tracking {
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
    for deletion in deletions {
        if deletion.kind.as_deref() == Some("blood_glucose") {
            db.prepare_cached("DELETE FROM glucose WHERE app != 'hae' AND id=?")?
                .execute([&deletion.uuid])?;
        }
    }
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
    for deletion in deletions {
        if let Some(kind) = deletion.kind.as_deref().and_then(cycle_kind) {
            db.prepare_cached("DELETE FROM cycle WHERE app != 'hae' AND kind=? AND id=?")?
                .execute([kind, &deletion.uuid])?;
        }
    }
    Ok(())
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
            // a series' samples too, "<uuid>#<n>": matched as it is, never as a pattern
            let start = format!("{uuid}#");
            let length = i64::try_from(start.chars().count()).unwrap_or(i64::MAX);
            db.prepare_cached(
                "DELETE FROM samples WHERE type=? AND (uuid=? OR substr(uuid, 1, ?)=?)",
            )?
            .execute(params![kind, uuid, length, start])?;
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

fn night(db: &Connection, one: &Night) -> Result<(), StoreError> {
    if let Some(night) = &one.night {
        db.prepare_cached("DELETE FROM hae_sleep WHERE night=?")?
            .execute([night])?;
    }
    let mut put = db.prepare_cached("INSERT OR REPLACE INTO hae_sleep VALUES(?,?,?,?,?)")?;
    for s in &one.stages {
        put.execute(params![s.src, s.start, s.end, s.stage, one.night])?;
    }
    Ok(())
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
        .optional()?;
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
