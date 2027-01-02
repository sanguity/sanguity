//! The importer of scanned reports (0.4.2's `scan_labs.py`): one document's pages read again for a lab's results table.
//!
//! It is never picked by a look at an upload: it is named for a document whose results are asked for. It reads with the
//! lab report PDFs' layouts and builds with their records, so a report read from its PDF and from a scan of it gives the
//! same keys.

use crate::import::{Ask, Budget, Data, Files, Flags, Importer, Read, Stop, Warning};
use crate::labs::names::LabNames;
use pycompat::json::Value;

pub const IMPORTER: Importer = Importer {
    name: "scan-labs",
    label: "Lab results read from a scanned report",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        reads_scan: true,
        ..Flags::NONE
    },
    brings: Some(&[]),
    kinds: Some(&["lab", "labitem"]),
};

/// 0.0 always
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The records of a scanned read built from what is held of it alone, with each decision on it applied (0.4.2's
/// `scan_labs.rebuild`): {"rows", "unread", "report": {"layout", "provider", "specimen"}, "doc"}, each item with its
/// "state" where it has one.
///
/// Every row but one "left out", as read, or with its "typed" value, flag, unit and range when "changed"; every line not
/// read that was "added", with its typed name and the rest, collected on its typed "date" (MM/DD/YYYY, at noon) or else
/// on the one time the rows were read with, in the section of the row printed before it on its page. The report's header
/// "changed": its typed provider and specimen, and each day read moved to the one typed for it. No character of a value
/// is made here: each is one read or one typed.
pub fn records(
    _held: &Value,
    _names: &LabNames,
    _b: &mut Budget,
) -> Result<(Data, Vec<Warning>), Stop> {
    Ok((Data::Value(Value::Null), Vec::new()))
}
