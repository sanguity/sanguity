//! Lab report PDFs: the results printed in a Quest or Labcorp report, read from the text of its pages
//! (0.4.2's `importers/pdf_labs.py` and `pdf_layouts/`)

mod build;
mod importer;
pub mod labcorp;
pub mod layout;
pub mod quest;
mod refusal;
mod report;

pub use importer::{IMPORTER, Reports, alone, any_known, layouts};
pub use layout::{Layout, Line, Row, cells};
pub use refusal::{PdfLabsRefusal, Why};
pub use report::{Found, Own, Report, status};
