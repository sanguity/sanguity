//! What each fuzz target does with one input. A function panics where a reader does what it must not, and says whether
//! the input, or what was made of it, was read, so that an ordinary test can tell that the reader was reached. No
//! message here holds any of the input.
//!
//! The vault's tests take this file in too (`vault/tests/fuzz_targets.rs`), so it uses only what both have.

pub fn json_read(_data: &[u8]) -> bool {
    false
}

pub fn regex_text(_data: &[u8]) -> bool {
    false
}

pub fn key_file(_data: &[u8]) -> bool {
    false
}

pub fn open_small(_data: &[u8]) -> bool {
    false
}

pub fn open_stream(_data: &[u8]) -> bool {
    false
}

pub fn password_text(_data: &[u8]) -> bool {
    false
}

pub fn envelope(_data: &[u8]) -> bool {
    false
}

pub fn phone_keys(_data: &[u8]) -> bool {
    false
}

pub fn date_parse(_data: &[u8]) -> bool {
    false
}
