//! Going back from an update (`server/backup.py`, `_rollback_run` and `_carry_activity`): only the backup that the
//! update still under way made first, by its own database's mark and by today's

use rusqlite::types::ValueRef;
use rusqlite::{Connection, OptionalExtension};

use crate::error::StoreError;
use crate::restore::swap::Stuck;

/// The states of a run that is under way (`updater.OPEN`)
pub const OPEN: [&str; 5] = [
    "requested",
    "preparing",
    "backing_up",
    "applying",
    "rolling_back",
];

/// [`OPEN`] as SQL has them
fn open_states() -> String {
    OPEN.map(|state| format!("'{state}'")).join(", ")
}

/// The run of the update that was under way as `db`, the backup's database, was copied, and made the backup `name`
/// first: what says that an update made it
pub(crate) fn run_of(db: &Connection, name: &str) -> Result<Option<String>, StoreError> {
    let sql = format!(
        "SELECT run FROM main.update_runs WHERE backup = ?1 AND state IN ({})",
        open_states()
    );
    let found = db
        .query_row(&sql, [name], |row| {
            Ok(match row.get_ref(0)? {
                ValueRef::Text(run) => Some(String::from_utf8_lossy(run).into_owned()),
                _ => None,
            })
        })
        .optional()?;
    Ok(found.flatten())
}

/// Whether today's database, attached to `db` as `now`, has `run` of the backup `name` under way, or as its newest run
/// and stuck, which is the way back that a stuck run's words give: none where it hasn't, and with it when a stuck one
/// ended
pub(crate) fn under_way(
    db: &Connection,
    run: &str,
    name: &str,
) -> Result<Option<Option<Stuck>>, StoreError> {
    let has = |columns: &str| -> Result<i64, StoreError> {
        let sql = format!(
            "SELECT COUNT(*) FROM pragma_table_info('update_runs', 'now') WHERE name IN ({columns})"
        );
        Ok(db.query_row(&sql, [], |row| row.get(0))?)
    };
    if has("'id', 'run', 'backup', 'state'")? != 4 {
        return Ok(None);
    }
    let finished = match has("'finished'")? {
        0 => "NULL",
        _ => "CASE typeof(finished) WHEN 'integer' THEN finished END",
    };
    let sql = format!(
        "SELECT state = 'stuck', {finished} FROM now.update_runs NOT INDEXED WHERE run = ?1 AND backup = ?2 \
         AND (state IN ({}) OR (state = 'stuck' AND id = (SELECT MAX(id) FROM now.update_runs NOT INDEXED)))",
        open_states()
    );
    let found = db
        .query_row(&sql, [run, name], |row| {
            let stuck: bool = row.get(0)?;
            let finished = row.get(1)?;
            Ok(stuck.then_some(Stuck { finished }))
        })
        .optional()?;
    Ok(found)
}
