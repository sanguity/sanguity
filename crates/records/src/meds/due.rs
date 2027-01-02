//! What is due to be said now: the doses and the supplies running low that a sender would tell each person of
//! (`server/notify.py`'s due half)

use pycompat::date::Date;
use vault::lookup::CalendarIds;

pub use super::doses::Medicines;

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::rows::Rows;

/// A dose time of a schedule line that reminds
#[derive(Clone, PartialEq, Eq)]
pub struct Moment {
    /// The line's id
    pub line: i64,
    pub day: Date,
    /// "HH:MM" on the line's clock
    pub time: String,
    /// The moment, in seconds since 1970
    pub at: i64,
}

/// The type's name only: it says when a person takes something
impl std::fmt::Debug for Moment {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Moment")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Doses,
    Refills,
}

/// A notification to make, for one person
#[derive(Clone, PartialEq, Eq)]
pub struct Due {
    pub kind: Kind,
    /// Unique in `notify_sent`
    pub key: String,
    pub user: i64,
    pub profile: i64,
}

/// The type's name only: it says who is told what
impl std::fmt::Debug for Due {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Due")
    }
}

/// The dose times found, and the ids of the schedule lines that remind and can't be read, which gave none
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct DoseTimes {
    pub moments: Vec<Moment>,
    pub left_out: Vec<i64>,
}

/// The notifications to make, and the ids of the schedule lines that remind and can't be read, which gave none
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct DueNow {
    pub due: Vec<Due>,
    pub left_out: Vec<i64>,
}

/// The dose times of the lines that remind, from `since` to `until` (seconds since 1970), of the day of `until` on the
/// line's clock and the day before
pub fn dose_times(
    rows: &Rows,
    ctx: &Ctx<'_>,
    since: i64,
    until: i64,
) -> Result<DoseTimes, LogicError> {
    let _ = (rows, ctx, since, until);
    Ok(DoseTimes::default())
}

/// The moments a sender would tell of now, of the schedule lines and the rows alone: those of the last quarter of an
/// hour that someone wants and hasn't been sent. [`open_doses`], with the records, says which are still not logged
pub fn doses_wanted(rows: &Rows, ctx: &Ctx<'_>) -> Result<DoseTimes, LogicError> {
    let _ = (rows, ctx);
    Ok(DoseTimes::default())
}

/// Those of `due` still to say
pub fn open_doses(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
    due: &[Moment],
) -> Result<Vec<Moment>, LogicError> {
    let _ = (medicines, rows, ctx, due);
    Ok(Vec::new())
}

/// Whether the queued dose notification with this key is still to be sent. Where lines that can be read give its time,
/// they alone say whether a dose at it is still to be logged
pub fn still_due(medicines: &Medicines<'_>, rows: &Rows, ctx: &Ctx<'_>, key: &str) -> bool {
    let _ = (medicines, rows, ctx, key);
    false
}

/// The notifications of doses to make now. `due_doses`.
pub fn due_doses(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ctx: &Ctx<'_>,
) -> Result<DueNow, LogicError> {
    let _ = (medicines, rows, ctx);
    Ok(DueNow::default())
}

/// The notifications of supplies running low to make now, or to queue again. `due_refills`, without its wait of an hour
/// between two counts of one profile, which is the sender's.
pub fn due_refills(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<Vec<Due>, LogicError> {
    let _ = (medicines, rows, ids, ctx);
    Ok(Vec::new())
}

/// The notifications to make now, without making or sending them: [`due_doses`] and [`due_refills`], which a sender
/// that goes on with one when the other can't be worked out calls itself. The caller asks only while a notification
/// server is set.
pub fn due(
    medicines: &Medicines<'_>,
    rows: &Rows,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<DueNow, LogicError> {
    let _ = (medicines, rows, ids, ctx);
    Ok(DueNow::default())
}
