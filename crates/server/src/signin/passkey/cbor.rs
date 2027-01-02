//! The forms of CBOR a passkey uses: whole numbers, byte strings, text, lists, maps, true, false and null, each with its
//! length given and, but where [`whole_of_any_width`] reads it, written the one shortest way. A map's keys are numbers or
//! text, none twice.

/// The most lists and maps inside each other
pub const MAX_DEPTH: usize = 16;

/// A value read
pub enum Item<'a> {
    Int(i128),
    Bytes(&'a [u8]),
    Text(&'a str),
    Array(Vec<Item<'a>>),
    Map(Vec<(Item<'a>, Item<'a>)>),
    Bool(bool),
    Null,
}

impl<'a> Item<'a> {
    /// A map's value of a numbered key
    pub fn at(&self, key: i128) -> Option<&Item<'a>> {
        let _ = key;
        None
    }

    /// A map's value of a named key
    pub fn named(&self, key: &str) -> Option<&Item<'a>> {
        let _ = key;
        None
    }

    /// Whether Python takes it for false
    pub fn falsy(&self) -> bool {
        false
    }
}

/// The value the bytes begin with, and how many of them it takes
pub fn first(bytes: &[u8]) -> Option<(Item<'_>, usize)> {
    let _ = bytes;
    None
}

/// The value the bytes are, with nothing after it
pub fn whole(bytes: &[u8]) -> Option<Item<'_>> {
    let _ = bytes;
    None
}

/// As [`whole`], with each number and length written as wide as its writer chose
pub fn whole_of_any_width(bytes: &[u8]) -> Option<Item<'_>> {
    let _ = bytes;
    None
}
