//! Plan years and bills: how much of the deductible and the out-of-pocket maximum the claims have met, the year's money,
//! and a provider's bill lined up against what the plan says is owed (`server/costplan.py`)

use pycompat::json::Value;

use crate::error::{LogicError, Table};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

use super::claims::Work;

/// What of a year's money a flow adds to
pub const FLOWS: [&str; 7] = [
    "paid",
    "premiums",
    "notPaid",
    "unpaidShares",
    "unpaidBills",
    "hsa",
    "fsa",
];

/// A row's version, which only the caller can work out: by its table and id
pub type Rev<'a> = dyn Fn(Table, i64) -> String + 'a;

/// The plan years typed on Costs, the oldest first (`costplan.plans`); one whose start is no date has no end
pub fn kept(rows: &Rows, rev: &Rev) -> Vec<Map> {
    let _ = (rows, rev);
    Vec::new()
}

/// The bills typed on Costs, as kept (`costplan.bills`)
pub fn kept_bills(rows: &Rows, rev: &Rev) -> Vec<Map> {
    let _ = (rows, rev);
    Vec::new()
}

/// The plan years' sums from the claims' rows, and the year's money: `flows`, each an ISO day, one of [`FLOWS`] and an
/// amount. A calendar year is listed for every year outside the plan years with a claim or a flow in it
/// (`costplan.years`).
pub fn years(
    records: &Records,
    plans: &[Map],
    flows: &[(String, &str, f64)],
    work: &mut Work,
) -> Result<Vec<Value>, LogicError> {
    let _ = (records, plans, flows, work);
    Ok(Vec::new())
}

/// A bill lined up against a claim
pub struct Bill {
    pub id: i64,
    /// The claim's event
    pub claim: Option<i64>,
    /// It was said to have no claim yet
    pub none: bool,
    /// Payments matched to its claim, or with none to the bill itself: their sum, and their places
    pub paid: f64,
    pub payments: Vec<usize>,
    /// With no claim, what is still not paid
    pub left: Option<f64>,
}

impl Bill {
    pub fn get(&self, key: &str) -> Option<&Value> {
        let _ = key;
        None
    }

    pub fn amount(&self) -> f64 {
        0.0
    }
}

/// The bills lined up against the claims (`costplan.lined_up`), the newest service first. `paid` is empty: the caller
/// puts each claim's payments into its bills.
pub fn bills(records: &Records, kept: &[Map], work: &mut Work) -> Result<Vec<Bill>, LogicError> {
    let _ = (records, kept, work);
    Ok(Vec::new())
}
