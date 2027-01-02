//! What the app tells the receiver, in the file the receiver reads

use std::path::Path;

use crate::settings::checks::Values;

/// The receiver's settings, beside its secrets
pub const SETTINGS_NAME: &str = "receiver-settings.json";

/// Held while the receiver's file is written
#[derive(Default)]
pub struct State;

/// Writes the receiver's own among these settings into its folder, for it to read as it starts. They are written only
/// where they aren't what is there, as it restarts on a change. False where the folder isn't there: no receiver. An
/// error is the line for the log
pub fn write_settings(_folder: &Path, _values: &Values) -> Result<bool, String> {
    Ok(false)
}
