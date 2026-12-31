//! What Python does, done the same in Rust, so that what the Python wrote is read and written alike. Each function is
//! held to a table Python makes (`tools/pycompat_data.py`).

pub mod date;
mod float;
pub mod json;
pub mod number;
pub mod re;
pub mod text;
pub mod unicode;
mod unicode_tables;

pub use float::float_repr;
