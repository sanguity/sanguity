//! Scanned lab reports

mod importer;
pub mod lines;
pub mod read;
mod refusal;

pub use importer::IMPORTER;
pub use refusal::ScanRefusal;
