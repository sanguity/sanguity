//! The forms of CBOR a passkey uses: whole numbers, byte strings, text, lists, maps, true, false and null, each with its
//! length given and, but where [`whole_of_any_width`] reads it, written the one shortest way. A map's keys are numbers or
//! text, none twice.

use std::collections::BTreeSet;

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
        let Item::Map(entries) = self else {
            return None;
        };
        entries
            .iter()
            .find_map(|(k, v)| matches!(k, Item::Int(k) if *k == key).then_some(v))
    }

    /// A map's value of a named key
    pub fn named(&self, key: &str) -> Option<&Item<'a>> {
        let Item::Map(entries) = self else {
            return None;
        };
        entries
            .iter()
            .find_map(|(k, v)| matches!(k, Item::Text(k) if *k == key).then_some(v))
    }

    /// Whether Python takes it for false
    pub fn falsy(&self) -> bool {
        match self {
            Item::Int(n) => *n == 0,
            Item::Bytes(bytes) => bytes.is_empty(),
            Item::Text(text) => text.is_empty(),
            Item::Array(items) => items.is_empty(),
            Item::Map(entries) => entries.is_empty(),
            Item::Bool(b) => !b,
            Item::Null => true,
        }
    }
}

/// A number of bytes off the front
fn cut<'a>(rest: &mut &'a [u8], count: u64) -> Option<&'a [u8]> {
    let (front, after) = rest.split_at_checked(usize::try_from(count).ok()?)?;
    *rest = after;
    Some(front)
}

/// A value's kind and the number its head carries; `shortest`: only where that is written the shortest way
fn head(rest: &mut &[u8], shortest: bool) -> Option<(u8, u64)> {
    let first = *cut(rest, 1)?.first()?;
    let (kind, short) = (first >> 5, first & 0x1f);
    let (width, least) = match short {
        0..=23 => return Some((kind, u64::from(short))),
        24 => (1, 24),
        25 => (2, 0x100),
        26 => (4, 0x1_0000),
        27 => (8, 0x1_0000_0000),
        _ => return None,
    };
    let number = cut(rest, width)?
        .iter()
        .fold(0_u64, |all, byte| all << 8 | u64::from(*byte));
    (!shortest || number >= least).then_some((kind, number))
}

fn item<'a>(rest: &mut &'a [u8], depth: usize, shortest: bool) -> Option<Item<'a>> {
    // a simple value's head is not a number: only the three of one byte are taken
    if let Some((&first, after)) = rest.split_first()
        && first >> 5 == 7
    {
        *rest = after;
        return match first {
            0xf4 => Some(Item::Bool(false)),
            0xf5 => Some(Item::Bool(true)),
            0xf6 => Some(Item::Null),
            _ => None,
        };
    }
    let (kind, number) = head(rest, shortest)?;
    Some(match kind {
        0 => Item::Int(i128::from(number)),
        1 => Item::Int(-1 - i128::from(number)),
        2 => Item::Bytes(cut(rest, number)?),
        3 => Item::Text(std::str::from_utf8(cut(rest, number)?).ok()?),
        4 => {
            let inside = depth.checked_sub(1)?;
            // nothing is set aside for the count: each item takes a byte or more
            let mut items = Vec::new();
            for _ in 0..number {
                items.push(item(rest, inside, shortest)?);
            }
            Item::Array(items)
        }
        5 => {
            let inside = depth.checked_sub(1)?;
            let mut entries = Vec::new();
            let (mut numbers, mut names) = (BTreeSet::new(), BTreeSet::new());
            for _ in 0..number {
                let key = item(rest, inside, shortest)?;
                let new = match &key {
                    Item::Int(n) => numbers.insert(*n),
                    Item::Text(text) => names.insert(*text),
                    _ => false,
                };
                if !new {
                    return None;
                }
                entries.push((key, item(rest, inside, shortest)?));
            }
            Item::Map(entries)
        }
        _ => return None,
    })
}

/// The value the bytes begin with, and how many of them it takes
pub fn first(bytes: &[u8]) -> Option<(Item<'_>, usize)> {
    let mut rest = bytes;
    let value = item(&mut rest, MAX_DEPTH, true)?;
    Some((value, bytes.len() - rest.len()))
}

/// The value the bytes are, with nothing after it
pub fn whole(bytes: &[u8]) -> Option<Item<'_>> {
    first(bytes)
        .filter(|(_, taken)| *taken == bytes.len())
        .map(|(value, _)| value)
}

/// As [`whole`], with each number and length written as wide as its writer chose
pub fn whole_of_any_width(bytes: &[u8]) -> Option<Item<'_>> {
    let mut rest = bytes;
    let value = item(&mut rest, MAX_DEPTH, false)?;
    rest.is_empty().then_some(value)
}
