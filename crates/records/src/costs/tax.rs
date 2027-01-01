//! The tax-year report: a year's out-of-pocket payments, their totals, the CSV and the summary's PDF
//! (`server/taxreport.py`). Facts only: what was paid, when, to whom, for what, and whether a receipt is on file.

use std::collections::BTreeMap;

use pycompat::json::Value;

use crate::error::LogicError;
use crate::snapshot::ctx::Attached;
use crate::snapshot::records::Records;
use crate::snapshot::rows::Rows;

use super::claims::Work;

/// A payment of the tax year
pub struct Row {
    pub n: usize,
    pub date: String,
    pub payee: String,
    pub group: String,
    pub amount: f64,
    /// "HSA", "FSA" or ""
    pub hsa: String,
    pub premium: bool,
    pub source: &'static str,
    /// Its receipt's document, where its file is there
    pub receipt: Option<String>,
    /// The receipt's name in the report's zip, or ""
    pub file: String,
}

/// What the report needs, gathered
pub struct TaxPlan {
    pub year: i32,
    pub start: u8,
    pub label: String,
    pub from: String,
    pub to: String,
    pub rows: Vec<Row>,
    /// Each receipt's document: where its file is, and its extension
    pub files: BTreeMap<String, (String, String)>,
    pub total: Value,
    pub care: Value,
    pub care_count: usize,
    pub premiums: Value,
    pub premium_count: usize,
    pub receipts: usize,
    pub missing: usize,
}

/// The tax years with a payment, newest first
pub fn years(records: &Records, start: u8) -> Vec<i32> {
    let _ = (records, start);
    Vec::new()
}

/// The report of the tax year starting in `year`, in month `start`: the records as served, the profile's documents and
/// whether each receipt's file is there
pub fn plan(
    records: &Records,
    rows: &Rows,
    files: &dyn Attached,
    year: i32,
    start: u8,
) -> Result<TaxPlan, LogicError> {
    let _ = (records, rows, files);
    Ok(TaxPlan {
        year,
        start,
        label: String::new(),
        from: String::new(),
        to: String::new(),
        rows: Vec::new(),
        files: BTreeMap::new(),
        total: Value::Null,
        care: Value::Null,
        care_count: 0,
        premiums: Value::Null,
        premium_count: 0,
        receipts: 0,
        missing: 0,
    })
}

/// [`plan`], its work counted against `work`
pub fn plan_within(
    records: &Records,
    rows: &Rows,
    files: &dyn Attached,
    year: i32,
    start: u8,
    work: &mut Work,
) -> Result<TaxPlan, LogicError> {
    let _ = (records, rows, files, work);
    Ok(TaxPlan {
        year,
        start,
        label: String::new(),
        from: String::new(),
        to: String::new(),
        rows: Vec::new(),
        files: BTreeMap::new(),
        total: Value::Null,
        care: Value::Null,
        care_count: 0,
        premiums: Value::Null,
        premium_count: 0,
        receipts: 0,
        missing: 0,
    })
}

/// What the page says before the report is downloaded
pub fn preview(plan: &TaxPlan) -> Value {
    let _ = plan;
    Value::Null
}

/// The report's zip's name
pub fn filename(plan: &TaxPlan) -> String {
    let _ = plan;
    String::new()
}

/// payments.csv, with a byte order mark so that a spreadsheet reads it as UTF-8
pub fn csv(plan: &TaxPlan) -> Vec<u8> {
    let _ = plan;
    Vec::new()
}

/// summary.pdf: the totals of the year, for care and for premiums apart, by kind and by who was paid
pub fn pdf(plan: &TaxPlan) -> Result<Vec<u8>, LogicError> {
    let _ = plan;
    Ok(Vec::new())
}
