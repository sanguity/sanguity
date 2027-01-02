//! Sanguity's data folder, opened and written as the Python server does.
//!
//! No crate above this one holds SQL or `rusqlite`.

pub mod activity;
pub mod backup;
pub mod error;
pub mod files;
pub mod gate;
pub mod lock;
pub mod meta;
pub mod offsite;
pub mod open;
pub mod phone;
pub mod profiles;
#[cfg(feature = "fuzzing")]
pub mod raw;
pub mod reseal;
pub mod restore;
pub mod rows;
pub mod schema;
pub mod sealed;
pub mod tx;
pub mod undo;
pub mod watchdb;

// what the receiver's database is tried with, named here before anything uses it
#[cfg(test)]
use proptest as _;

#[cfg(test)]
#[path = "../tests/again/mod.rs"]
mod again;
