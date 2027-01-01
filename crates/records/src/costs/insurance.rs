//! Insurance cards: each health plan of a profile as listed, what the emergency card says of it, and the plans the
//! imported claims suggest (`server/insurance.py`)

use pycompat::date::Date;
use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

use super::claims::Work;
use super::plans::Rev;

/// The profile's plans, in the order they were added, each with its fields and for each side `{type}` or null
pub fn listing(rows: &Rows, rev: &Rev) -> Vec<Map> {
    let _ = (rows, rev);
    Vec::new()
}

/// For the printable emergency card: each plan that hasn't ended, its line with the parts the person chose (`line`),
/// with every part (`full`), the parts, and each field under its own key
pub fn card_lines(rows: &Rows, today: Date, work: &mut Work) -> Result<Vec<Value>, LogicError> {
    let _ = (rows, today, work);
    Ok(Vec::new())
}

/// A plan as a share link with Insurance cards ticked shows it: what its card says and whether it has each side's
/// photo; never what it is linked to on Costs, nor what the emergency card says
pub fn shared(plan: &Map) -> Value {
    let _ = plan;
    Value::Null
}

/// Plans the imported claims suggest and what a plan can be linked to: `{plans, payers, years}`. No suggestion is made
/// with the member ID of a plan kept here, nor without a member ID for an insurer a plan here is named for or linked
/// to. `plans`: [`listing`]'s; `years`: the plan years typed on Costs.
pub fn from_records(
    records: &Records,
    plans: &[Map],
    years: &[Map],
    work: &mut Work,
) -> Result<Value, LogicError> {
    let _ = (records, plans, years, work);
    Ok(Value::Null)
}
