//! What a storage answered, and what is said of a failure

/// A storage of off-site copies
pub trait Target: Send {}

/// Why a storage did not do what was asked
pub struct StorageError;
