//! What Python does, done the same in Rust, so that what the Python wrote is read and written alike. Each function is
//! held to a table Python makes (`tools/pycompat_data.py`).

mod float;

pub use float::float_repr;
