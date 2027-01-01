//! The names XML allows, as expat has them: XML 1.0's fourth edition, which has no character past U+FFFF in a name.
//! A colon parts a prefix from a name and is neither.

/// Whether a name may begin with `c`
pub fn is_name_start(_c: char) -> bool {
    false
}

/// Whether `c` may stand in a name after its first character
pub fn is_name(_c: char) -> bool {
    false
}
