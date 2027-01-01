//! CareSpace and OncoEMR portal exports: a folder with the lab results and their panels as JSON, a C-CDA of the chart
//! beside them and the documents as PDF files

mod chart;
mod events;
mod importer;
mod labs;
pub mod read;
mod refusal;

pub use importer::IMPORTER;
pub use refusal::CarespaceRefusal;
