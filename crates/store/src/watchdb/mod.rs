//! The phone receiver's database: held in memory and saved as one sealed file, as the Python receiver keeps it

pub mod read;
pub mod tables;
pub mod take;

/// One slot's database
pub struct WatchDb;

/// A database as it was found when opened
pub struct Opened;

/// What an upload changed
pub struct Changed;
