//! Everything that changes a record, a document, an import or a setting, as Sanguity does it on a server and on a
//! phone.
//!
//! An action is one function: it checks what was sent, asks role and session under the write lock, works out what to
//! change with `records`, changes it through `store`'s rows, logs it and returns. [`Desk`] holds what an open install
//! has in memory. No HTTP, no thread, no time of day, no environment and no socket: the caller gives them. How long a
//! finishing of an upload takes is measured here.

pub mod access;
pub mod backup;
pub mod call;
pub mod card;
pub mod costs;
pub mod cycle;
pub mod desk;
pub mod docs;
pub mod done;
pub mod ears;
pub mod fixes;
pub mod gate;
pub mod helper;
pub mod imports;
pub mod jobs;
pub mod labs;
pub mod marks;
pub mod meds;
pub mod out;
pub mod own;
pub mod person;
pub mod phone;
pub mod prep;
pub mod profiles;
pub mod restore;
pub mod seen;
pub mod settings;
pub mod sweep;
pub mod typed;
pub mod uploads;

pub use call::{By, Call};
pub use desk::{Both, Desk, Opened, Parts};
pub use done::{ActionError, Denied, Done, Kind, Rev, Said};
pub use ears::{Ears, Heard, Unshown};
pub use helper::{Given, Helper};
pub use sweep::sweep;

// what the actions are built on, named here so that it is built on every target before they use it
use getrandom as _;
use rustix as _;
use sha2 as _;
use zeroize as _;

// so that the tests in `src` reach the crate by the name the tests beside it do
#[cfg(test)]
extern crate self as actions;
#[cfg(test)]
#[path = "../tests/common/mod.rs"]
mod common;
