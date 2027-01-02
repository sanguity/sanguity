//! Scanned lab reports

mod importer;
pub mod lines;
mod pictures;
pub mod read;
mod refusal;

pub use importer::{IMPORTER, records};
pub use pictures::{PICTURES_BYTES, Pictures};
pub use refusal::ScanRefusal;
