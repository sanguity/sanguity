//! What Unicode 15.0 says of a character, as Python 3.12 knows it. A newer character is to it no character at all,
//! whatever Rust or a dependency knows of it.

use crate::unicode_tables::{
    ASSIGNED, CASE_IGNORABLE, CASED, CASED_AT_ALL, DECIMAL, ENCLOSING, FOLDED, MAJOR,
    MODIFIER_SYMBOL, OTHER_SYMBOL, PRINTABLE, TITLE, UPPER,
};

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

/// The range `c` is in, of ranges sorted and apart, each given by `ends`
fn range_of<T>(table: &[T], c: char, ends: impl Fn(&T) -> (u32, u32)) -> Option<&T> {
    let point = u32::from(c);
    let after = table.partition_point(|range| ends(range).0 <= point);
    let range = table.get(after.checked_sub(1)?)?;
    (point <= ends(range).1).then_some(range)
}

fn within(table: &[(u32, u32)], c: char) -> bool {
    range_of(table, c, |&range| range).is_some()
}

/// `unicodedata.category(c)[0]`
pub fn major(c: char) -> Major {
    range_of(MAJOR, c, |&(first, last, _)| (first, last)).map_or(Major::C, |&(_, _, major)| major)
}

/// `unicodedata.decimal(c, None)`
pub fn decimal(c: char) -> Option<u8> {
    let &(first, _) = range_of(DECIMAL, c, |&range| range)?;
    u8::try_from(u32::from(c).checked_sub(first)? % 10).ok()
}

/// `unicodedata.category(c) == "So"`
pub fn is_other_symbol(c: char) -> bool {
    within(OTHER_SYMBOL, c)
}

/// `unicodedata.category(c) == "Sk"`
pub fn is_modifier_symbol(c: char) -> bool {
    within(MODIFIER_SYMBOL, c)
}

/// `unicodedata.category(c) == "Me"`
pub fn is_enclosing_mark(c: char) -> bool {
    within(ENCLOSING, c)
}

/// `c.isprintable()`
pub fn is_printable(c: char) -> bool {
    within(PRINTABLE, c)
}

/// Whether Unicode 15.0 has the character
pub(crate) fn is_assigned(c: char) -> bool {
    within(ASSIGNED, c)
}

/// Cased and not case-ignorable
pub(crate) fn is_cased(c: char) -> bool {
    within(CASED, c)
}

pub(crate) fn is_case_ignorable(c: char) -> bool {
    within(CASE_IGNORABLE, c)
}

/// What `casefold()` writes for `c`, where that isn't `c`
pub(crate) fn folded(c: char) -> Option<&'static str> {
    let at = FOLDED
        .binary_search_by_key(&u32::from(c), |&(point, _)| point)
        .ok()?;
    FOLDED.get(at).map(|&(_, folded)| folded)
}

pub(crate) fn upper(c: char) -> Option<&'static str> {
    let at = UPPER
        .binary_search_by_key(&u32::from(c), |&(point, _)| point)
        .ok()?;
    UPPER.get(at).map(|&(_, upper)| upper)
}

/// What `title()` writes for `c`, where that isn't what `upper()` does
pub(crate) fn titled(c: char) -> Option<&'static str> {
    let at = TITLE
        .binary_search_by_key(&u32::from(c), |&(point, _)| point)
        .ok()?;
    TITLE.get(at).map(|&(_, titled)| titled)
}

/// Cased, whether or not case-ignorable too
pub(crate) fn is_cased_at_all(c: char) -> bool {
    within(CASED_AT_ALL, c)
}
