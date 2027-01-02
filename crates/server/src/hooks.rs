//! What a test sets from outside, read from the file a variable names. Built only with the feature `hooks`

use std::path::PathBuf;

/// The variable that names the file
pub const NAME: &str = "SANGUITY_TEST_HOOKS";

/// The file, where the variable names one
pub fn file() -> Option<PathBuf> {
    std::env::var_os(NAME).map(PathBuf::from)
}
