//! What the watch receiver makes its database of

/// The statements `watch/receiver.py` and the modules it takes tables from make its database with, the columns added
/// to an older one after
pub const RECEIVERS: &str = "
    CREATE TABLE IF NOT EXISTS processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
    CREATE TABLE IF NOT EXISTS samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT,
        PRIMARY KEY(type, uuid));
    ALTER TABLE samples ADD COLUMN v3 REAL; ALTER TABLE samples ADD COLUMN app TEXT;
    ALTER TABLE samples ADD COLUMN method TEXT;
    CREATE INDEX IF NOT EXISTS samples_day ON samples(type, day);
    CREATE INDEX IF NOT EXISTS samples_t ON samples(type, t);
    CREATE TABLE IF NOT EXISTS buckets(type TEXT, start INTEGER, end_ INTEGER, day TEXT, n INTEGER,
        avg REAL, min REAL, max REAL, total REAL, PRIMARY KEY(type, start));
    CREATE TABLE IF NOT EXISTS sleep(uuid TEXT PRIMARY KEY, end_t INTEGER, day TEXT, duration INTEGER, stages TEXT,
        src TEXT);
    CREATE TABLE IF NOT EXISTS exercise(uuid TEXT PRIMARY KEY, start_t INTEGER, end_t INTEGER, day TEXT, type TEXT,
        name TEXT, title TEXT, duration INTEGER, src TEXT);
    ALTER TABLE exercise ADD COLUMN hr TEXT;
    CREATE TABLE totals(day TEXT, sender TEXT NOT NULL, seq INTEGER, steps REAL, distance REAL,
        active_cal REAL, total_cal REAL, PRIMARY KEY(day, sender));
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS hae_points(key TEXT, src TEXT, t INTEGER, day TEXT, v REAL, mn REAL, mx REAL,
        PRIMARY KEY(key, src, t));
    CREATE TABLE IF NOT EXISTS hae_sleep(src TEXT, start TEXT, end_ TEXT, stage TEXT, night TEXT,
        PRIMARY KEY(src, start, stage));
    CREATE TABLE IF NOT EXISTS glucose(app TEXT, src TEXT, id TEXT, t INTEGER, wall TEXT, v REAL, kind TEXT,
        PRIMARY KEY(app, src, id)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS hae_vitals(kind TEXT, src TEXT, t INTEGER, day TEXT, v REAL, v2 REAL,
        v3 REAL, PRIMARY KEY(kind, src, t));
    CREATE TABLE IF NOT EXISTS cycle(app TEXT, kind TEXT, id TEXT, src TEXT, day TEXT, end_day TEXT, v TEXT,
        v2 TEXT, PRIMARY KEY(app, kind, id)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS ecg(key TEXT PRIMARY KEY, start TEXT, meta TEXT, wave BLOB);
    CREATE TABLE IF NOT EXISTS hae_doses(key TEXT PRIMARY KEY, start INTEGER, row TEXT);
    INSERT INTO ecg VALUES('a', 'b', 'c', zeroblob(100000));
    INSERT INTO samples(type, uuid) VALUES('a', printf('%.*c', 100000, 'a'));
    INSERT INTO totals(day, sender) VALUES('a', printf('%.*c', 100000, 'a'));
    INSERT INTO meta VALUES('saved', '20261113120000000000');
    ANALYZE;
";
