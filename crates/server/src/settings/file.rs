//! The settings file, which is the source of truth

/// The settings in force
#[derive(Default)]
pub struct Settings;

/// A setting's value and where it is from
pub struct Set;

/// Why the settings do not let the server start
pub struct CannotStart;
