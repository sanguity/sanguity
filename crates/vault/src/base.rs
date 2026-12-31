//! Base64 and base32 as Python reads and writes them

pub fn decode_lenient(_: &[u8]) -> Option<Vec<u8>> {
    Some(Vec::new())
}

pub fn decode_strict(_: &[u8]) -> Option<Vec<u8>> {
    Some(Vec::new())
}

pub fn encode(_: &[u8]) -> String {
    String::new()
}

pub fn encode_url(_: &[u8]) -> String {
    String::new()
}

pub fn encode32(_: &[u8]) -> String {
    String::new()
}

pub fn decode32(_: &[u8]) -> Option<Vec<u8>> {
    Some(Vec::new())
}
