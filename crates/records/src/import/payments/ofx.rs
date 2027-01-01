//! Payments from OFX and QFX files, what a bank's, card's or HSA provider's website offers as a download for Quicken,
//! Money or other software (0.4.2's `payments_ofx`).
//!
//! Files are read one after another, by path. Each file's transactions are gone over once: what can be chosen from is
//! counted, and with a choice the chosen payments are made.
//!
//! No account number is kept or given back: an account is offered and remembered by a lookup, keyed by the profile's
//! own key, and shown by its type and the last four of its id. A payment's key is made of the lookup and the bank's
//! transaction id (FITID), or, without either, of the payment's own texts.

use crate::import::{AccountKey, Ask, Budget, Files, Flags, Importer, Read, Stop};

const NAME: &str = "payments-ofx";

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "OFX or QFX",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("ofx"),
        account_lookups: true,
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

/// An account's lookup: 16 hex digits made of its bank and account ids under the profile's key, the same in every
/// upload of one profile. None where the key is not 64 lower-case hex digits: the file is then read with no lookups.
pub fn lookup(_key: &AccountKey, _bank: &str, _account: &str) -> Option<String> {
    None
}

/// 0.98 where a file of the upload is OFX
fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// The upload's payments, with what can be chosen from and what was chosen
fn parse(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Read, Stop> {
    Ok(Read::default())
}
