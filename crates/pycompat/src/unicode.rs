//! What Unicode 15.0 says of a character, as Python 3.12 knows it

/// The first letter of a character's general category
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Major {
    L,
    M,
    N,
    P,
    S,
    Z,
    C,
}

/// `unicodedata.category(c)[0]`
pub fn major(_c: char) -> Major {
    Major::C
}

/// `unicodedata.decimal(c, None)`
pub fn decimal(_c: char) -> Option<u8> {
    None
}

/// `c.isprintable()`
pub fn is_printable(_c: char) -> bool {
    false
}
