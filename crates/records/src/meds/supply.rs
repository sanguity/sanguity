//! What is left of a medication, counted from its pharmacy fills, its schedule and the doses logged:
//! `server/supply.py`

mod count;
mod units;

use pycompat::json::{Int, Value};

use crate::error::{LogicError, Table};
use crate::own::journal::stamp;
use crate::snapshot::records::Map;
use crate::snapshot::rows::MedSupplyRow;

/// The profile's supply settings, oldest first, as `med_supply.listing` has them. `rev` gives a row's version by its
/// number.
pub fn listing(
    rows: &[MedSupplyRow],
    rev: &dyn Fn(i64) -> String,
) -> Result<Vec<Value>, LogicError> {
    let int = |n: i64| Value::Int(Int::Small(n));
    let one = |row: &MedSupplyRow| {
        let Value::Object(body) = &row.body else {
            return Err(LogicError::Unreadable(Table("med_supply")));
        };
        let mut out = Map::new();
        out.insert("id", int(row.id));
        for (key, value) in body {
            out.insert(key.as_str().to_owned(), value.clone());
        }
        let changed_by = row.changed_name.as_deref();
        stamp(
            &mut out,
            &row.created_name,
            row.created,
            row.changed,
            changed_by,
        );
        out.insert("rev", Value::Str(rev(row.id)));
        Ok(Value::Object(out))
    };
    rows.iter().map(one).collect()
}

pub use count::{
    Fill, LEAD, Lost, Merged, Noted, Other, Own, Profile, Supply, Unread, count, doses_unread,
    estimate, lead_of, lead_unread, merge, phoned, remind_day, remind_due, remind_unread,
    rows_unread,
};
pub(crate) use count::{asked, unread_rows};
pub(crate) use units::real_day;
pub use units::{Unit, WORDS, norm_unit, parse_qty};
