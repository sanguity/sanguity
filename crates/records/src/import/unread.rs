//! What of an upload was chosen and not read

/// What becomes of a thing that wasn't read when it is added by itself
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum How {
    /// It is read
    Alone,
    /// It is read once its columns are matched
    Columns,
    /// The importer that takes it refuses it
    Unfit,
    /// It is a zip inside a zip, which nothing opens
    Zip,
}

/// The warning that names what wasn't read, with what to do; "" with nothing to say. `unchecked`: there are files beside
/// these that weren't tried against the importers.
pub fn unread_said(_things: &[(String, How)], _unchecked: bool) -> String {
    String::new()
}
