//! Lab results from a spreadsheet: one result a row, columns for date, test, value and more

pub mod commas;
pub mod detect;
pub mod header;
pub mod mapper;
pub mod parse;
pub mod refusal;
pub(crate) mod rows;
pub mod text;
pub mod warnings;

pub use parse::IMPORTER;
