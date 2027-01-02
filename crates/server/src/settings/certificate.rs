//! The built-in HTTPS certificate

use std::path::{Path, PathBuf};

pub use crate::settings::checks::Refused;
use crate::settings::checks::Values;

/// The most a certificate's or a key's file may be
pub const MOST_PEM: u64 = 1 << 20;
/// A certificate that was taken
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Cert {
    /// The names and then the addresses it is for
    pub names: Vec<String>,
    /// Seconds from 1970
    pub expires: i64,
    pub days_left: i64,
    /// Whether it expires within 30 days
    pub warn: bool,
}

/// A certificate and its key, checked as the server loads them: the key must be the certificate's own, and an expired
/// certificate isn't taken
pub fn certificate(_cert: &Path, _key: &Path, _now: i64) -> Result<Cert, Refused> {
    Err("".into())
}

/// Built-in HTTPS's certificate and key in these values, by their whole paths; None while it is off
pub fn https_files(_values: &Values, _data: &Path) -> Option<(PathBuf, PathBuf)> {
    None
}

/// What the sharing port's settings among these leave to put right, in a sentence: a port without its address, the
/// built-in certificate where there is none, or a certificate that doesn't name the address' host. A certificate that
/// isn't taken is said where built-in HTTPS is
pub fn sharing_warning(_values: &Values, _data: &Path, _now: i64) -> Option<String> {
    None
}
