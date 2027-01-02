//! What the app tells the receiver, in the file the receiver reads

use std::path::Path;

use pycompat::json::Object;

use crate::settings::checks::Values;
use crate::settings::environment::{TAG, python_name};
use crate::settings::file::hand;

/// The receiver's settings, beside its secrets
pub const SETTINGS_NAME: &str = "receiver-settings.json";

/// Held while the receiver's file is written
#[derive(Default)]
pub struct State;

/// Writes the receiver's own among these settings into its folder, for it to read as it starts. They are written only
/// where they aren't what is there, as it restarts on a change. False where the folder isn't there: no receiver. An
/// error is the line for the log
pub fn write_settings(folder: &Path, values: &Values) -> Result<bool, String> {
    let want: Object = values
        .iter()
        .filter(|(name, _)| name.def().receiver)
        .map(|(name, value)| (name.as_str(), value.to_json()))
        .collect();
    // without a file the receiver has its defaults
    hand(&folder.join(SETTINGS_NAME), &want, true).map_err(|(target, kind)| {
        format!(
            "{TAG}couldn't write the receiver's settings to {}: {}",
            target.display(),
            python_name(kind)
        )
    })
}
