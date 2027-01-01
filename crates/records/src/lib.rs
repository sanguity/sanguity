//! Sanguity's records: their keys, lab results, and the importers that read them.

pub mod edition;
pub mod import;
pub mod keys;
pub mod labs;
pub mod read;
#[cfg(feature = "server")]
pub mod wall;
pub mod watch;

pub use edition::Edition;

// what the readers are built on, named here so that it is built on every target before they use it
use bzip2 as _;
use crc32fast as _;
use encoding_rs as _;
use flate2 as _;
#[cfg(feature = "server")]
use rustix as _;
