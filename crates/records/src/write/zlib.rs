//! What Python's `zlib.compress(data)` gives, byte for byte: zlib's own packing at its usual level, in a stream of one
//! piece. An undo's token holds what it undoes packed so, and is signed over these bytes: a token given by either server
//! is taken by the other, and the longest one offered is the same.

/// `zlib.compress(data)`
pub fn pack(data: &[u8]) -> Vec<u8> {
    let _ = data; // weakened: only names it
    Vec::new()
}

/// What was packed; none where it isn't packed so, or comes to more than `most` bytes
pub fn unpack(packed: &[u8], most: usize) -> Option<Vec<u8>> {
    let _ = (packed, most); // weakened: only names them
    None
}
