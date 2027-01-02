//! The setup's build, loaded into its profiles

/// A profile the build was loaded into
pub struct Loaded;

/// The builds that could not be loaded, so that each is said once
#[derive(Default)]
pub struct Failed;
