//! The server's own settings

pub mod certificate;
pub mod checks;
pub mod defs;
pub mod environment;
pub mod file;

pub use file::{CannotStart, Set, Settings};
