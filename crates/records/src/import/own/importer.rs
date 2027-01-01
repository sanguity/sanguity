//! The importer of Sanguity's own data

use crate::import::{Ask, Budget, Exports, Files, Flags, Importer, Read, Rel, Stop};

pub const IMPORTER: Importer = Importer {
    name: "sanguity",
    label: "Sanguity data or export",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: Some(own),
    exports: Some(exports),
    flags: Flags {
        imports: true,
        ..Flags::NONE
    },
    brings: None,
    kinds: None,
};

/// 0.0 where the upload isn't this importer's
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}

/// The files parse reads
fn reads(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    Ok(Vec::new())
}

/// Whether the upload holds an export of its own, uploads of other formats among its files
fn own(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<bool, Stop> {
    Ok(false)
}

/// Each export in the upload: its folder and its files
fn exports(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Exports, Stop> {
    Ok(Vec::new())
}
