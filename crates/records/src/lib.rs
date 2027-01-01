//! Sanguity's records: their keys, lab results, the importers that read them, and what a person is shown of them.

pub mod assemble;
pub mod base;
pub mod body;
pub mod calc;
pub mod costs;
pub mod docs;
pub mod edition;
pub mod error;
pub mod exports;
pub mod fixes;
pub mod import;
pub mod kept;
pub mod keys;
pub mod labs;
pub mod meds;
pub mod own;
pub mod page;
pub mod read;
pub mod reports;
pub mod review;
pub mod snapshot;
pub mod texts;
#[cfg(feature = "server")]
pub mod wall;
pub mod watch;
pub mod write;

pub use edition::Edition;
pub use error::{Limit, LogicError, Refusal, Table};

// what the readers are built on, named here so that it is built on every target before they use it
use bzip2 as _;
use crc32fast as _;
use encoding_rs as _;
use flate2 as _;
use libm as _;
#[cfg(feature = "server")]
use rustix as _;
