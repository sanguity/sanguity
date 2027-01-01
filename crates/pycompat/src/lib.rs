//! What Python does, done the same in Rust, so that what the Python wrote is read and written alike. Each function is
//! held to a table Python makes (`tools/pycompat_data.py`).

pub mod codec;
pub mod csv;
pub mod date;
pub mod decimal;
pub mod difflib;
mod float;
pub mod json;
pub mod number;
pub mod re;
pub mod repr;
pub mod text;
mod unicode;
mod unicode_tables;
pub mod zone;

pub use float::float_repr;

// what zones and decimals are built on, named here so that it is built on every target before they use it
use jiff as _;
use num_bigint as _;
