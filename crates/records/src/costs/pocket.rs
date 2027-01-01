//! Out-of-pocket costs: where each amount came from, HSA and FSA tags, payments matched to claims and bills, and nothing
//! counted twice (`server/oop.py`)

mod same;

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;

use super::claims::Work;
use super::plans::Rev;

/// Where a payment came from, as the tax report says it
pub fn source_label(src: &str) -> &'static str {
    let _ = src;
    ""
}

/// Where a payment came from: typed in, a payments file (by its import's format, or its key's prefix when loaded back
/// from an export), or other records
pub fn source(format: &str, key: &str) -> &'static str {
    let _ = (format, key);
    ""
}

/// The key a payment is found by: its own, or a hash of its date, payee, amount, account and memo
pub fn payment_key(payment: &Map) -> String {
    let _ = payment;
    String::new()
}

/// For an export of the records as imported: each payment with the import it came from, before the one an earlier export
/// gave it
pub fn stamp(records: &mut Records, imps: &[Option<i64>]) {
    let _ = (records, imps);
}

/// The claims' and payments' rows as served, each amount past the largest a record holds as none; their copies in a
/// claim's details too (`records._no_huge_money`)
pub fn no_huge_money(records: &mut Records) {
    let _ = records;
}

/// Adds `data["oop"]` to the assembled records: `imps[i]` is the import payment `i` came from, `rev` a plan year's or a
/// bill's version
pub fn annotate(
    records: &mut Records,
    rows: &Rows,
    imps: &[Option<i64>],
    rev: &Rev,
    ctx: &Ctx,
) -> Result<(), LogicError> {
    let _ = (records, rows, imps, rev, ctx);
    Ok(())
}

/// [`annotate`] with a limit of the caller's on its work
pub fn annotate_within(
    records: &mut Records,
    rows: &Rows,
    imps: &[Option<i64>],
    rev: &Rev,
    ctx: &Ctx,
    work: &mut Work,
) -> Result<(), LogicError> {
    let _ = (records, rows, imps, rev, ctx, work);
    Ok(())
}
