//! The records nothing here reads, and which of them are spoken of

/// What nothing here reads, as the phone counts it for the person: one and many, in the order said, the heart's first
pub(super) const NOT_READ: [(&str, &str); 14] = [("", ""); 14];

/// The place in [`NOT_READ`] of a category type nothing reads; None for one that isn't spoken of
pub(super) fn not_read(_kind: &str) -> Option<usize> {
    None
}
