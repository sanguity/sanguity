//! Sealed columns: the stored text and the type of what is in it.
//!
//! A value is sealed for one column of one table, the one [`crate::rows`] declares it as: nothing else makes a
//! [`Sealed`], and nothing but this file seals a field. Today's format does not say where a value belongs; one that does
//! can be brought in here without a change to any caller.

use std::fmt;
use std::marker::PhantomData;

use pycompat::json::{self, Value};
use vault::base::decode_lenient;
use vault::error::VaultError;
use vault::key::{DataKey, KeyId, Keyring};
use vault::seal::{FIELD, field_needs_resealing, open_field, seal_field};
use zeroize::Zeroizing;

use crate::error::StoreError;
use crate::tx::Read;

/// How a column's text is written, as the Python server writes it
#[derive(Debug, Clone, Copy)]
pub enum Style {
    /// The text itself
    Text,
    /// JSON
    Json(json::Style),
}

impl Style {
    /// JSON with no spaces, letters outside ASCII kept: `separators=(",", ":"), ensure_ascii=False`
    pub const COMPACT: Self = Self::Json(json::Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    });
    /// JSON with Python's default separators, letters outside ASCII kept: `ensure_ascii=False`
    pub const SPACED: Self = Self::Json(json::Style {
        ascii: false,
        sort_keys: false,
        compact: false,
    });
}

/// A value that is not what the body's type holds
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BadBody;

/// What a sealed column holds. Text comes to and from a [`Value::Str`]
pub trait Body: Sized {
    const STYLE: Style;
    fn read(v: Value) -> Result<Self, BadBody>;
    fn write(&self) -> Value;
}

/// A body whose type a later part brings: the JSON as read, written back compact. The `Debug` of this and of the three
/// below names the type only: what they hold is a person's
#[derive(PartialEq)]
pub struct Kept(pub Value);

/// [`Kept`], for the columns written with Python's default separators
#[derive(PartialEq)]
pub struct KeptSpaced(pub Value);

/// [`Kept`], with what is outside ASCII written as `\u` escapes, as `json.dumps` does with no other word than
/// `separators=(",", ":")`
#[derive(PartialEq)]
pub struct KeptAscii(pub Value);

/// [`KeptSpaced`], with the same escapes: what `json.dumps` writes by default
#[derive(PartialEq)]
pub struct KeptSpacedAscii(pub Value);

macro_rules! named_only {
    ($($name:ident),+) => {
        $(
            impl fmt::Debug for $name {
                fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}

named_only!(Kept, KeptSpaced, KeptAscii, KeptSpacedAscii);

/// The table and column a value is sealed for
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Place {
    pub(crate) table: &'static str,
    pub(crate) column: &'static str,
}

/// A sealed column of one row: the text as it is stored, opened when asked. Its `Debug` says only that it is sealed
pub struct Sealed<T> {
    /// None where the column holds no text at all, as damage can leave it
    stored: Option<String>,
    place: Place,
    of: PhantomData<fn() -> T>,
}

impl<T> fmt::Debug for Sealed<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Sealed")
    }
}

/// Why a sealed value was not opened. It stays as it is stored
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unread {
    /// Sealed with a key that is not among those given
    NoKey(KeyId),
    /// It can't be opened
    Damaged,
    /// Not as its column is written: never sealed, or what is inside is not the column's type
    NotAsWritten,
}

/// `text` sealed for the column at `place`. The one call of `vault::seal::seal_field` for a stored value
pub(crate) fn seal_text(_place: Place, key: &DataKey, text: &str) -> Result<String, StoreError> {
    Ok(seal_field(key, text)?)
}

/// The text sealed for the column at `place`. Today's format does not say where a value belongs, so it isn't asked
pub(crate) fn open_text(_place: Place, ring: &Keyring, stored: &str) -> Result<String, VaultError> {
    open_field(ring, stored)
}

/// What is sealed in `stored`, sealed again for the same place with the current key, as `change` rewrites it where it
/// does. None, and nothing sealed, where the seal is current and `change` leaves the text
pub(crate) fn sealed_again(
    place: Place,
    ring: &Keyring,
    stored: &str,
    change: impl FnOnce(&str) -> Option<Zeroizing<String>>,
) -> Result<Option<String>, StoreError> {
    let text = Zeroizing::new(open_text(place, ring, stored)?);
    let changed = change(&text);
    if changed.is_none() && !field_needs_resealing(ring, stored) {
        return Ok(None);
    }
    let text = changed.as_deref().unwrap_or(&text);
    seal_text(place, ring.current(), text).map(Some)
}

/// The key a sealed text says it was sealed with (`crypto.field_key_id`)
pub(crate) fn key_of(stored: &str) -> Option<KeyId> {
    let body = decode_lenient(stored.strip_prefix(FIELD)?.as_bytes())?;
    body.first_chunk().copied().map(KeyId)
}

impl<T: Body> Sealed<T> {
    /// The column at `place` as it is stored
    pub(crate) fn stored_at(place: Place, stored: Option<String>) -> Self {
        Self {
            stored,
            place,
            of: PhantomData,
        }
    }

    /// The text as it is stored
    pub(crate) fn stored(&self) -> Option<&str> {
        self.stored.as_deref()
    }

    /// Whether the column holds a text that was never sealed, which is left as it is: told apart from the other
    /// [`Unread::NotAsWritten`] for whoever counts them
    pub(crate) fn is_plain(&self) -> bool {
        self.stored()
            .is_some_and(|stored| !stored.starts_with(FIELD))
    }

    /// `value` written in the column's style and sealed. `Body` where what is written could not be read back
    pub(crate) fn seal_at(place: Place, key: &DataKey, value: &T) -> Result<Self, StoreError> {
        let refused = StoreError::Body {
            table: place.table,
            column: place.column,
        };
        let text = match (T::STYLE, value.write()) {
            (Style::Json(style), value) => json::write(&value, style),
            (Style::Text, Value::Str(text)) => text,
            (Style::Text, _) => return Err(refused),
        };
        // as `open` will read it
        let back = match T::STYLE {
            Style::Text => Value::Str(text.clone()),
            Style::Json(_) => parsed(&text).map_err(|_| refused.clone())?,
        };
        if T::read(back).is_err() {
            return Err(refused);
        }
        let stored = seal_text(place, key, &text)?;
        Ok(Self::stored_at(place, Some(stored)))
    }

    /// What is inside
    pub fn open(&self, ring: &Keyring) -> Result<T, Unread> {
        let stored = self.stored().ok_or(Unread::Damaged)?;
        if self.is_plain() {
            return Err(Unread::NotAsWritten);
        }
        let text = open_text(self.place, ring, stored).map_err(|error| match error {
            VaultError::UnknownKey => key_of(stored).map_or(Unread::Damaged, Unread::NoKey),
            _ => Unread::Damaged,
        })?;
        let value = match T::STYLE {
            Style::Text => Value::Str(text),
            Style::Json(_) => parsed(&text)?,
        };
        T::read(value).map_err(|_| Unread::NotAsWritten)
    }
}

/// JSON that can be written again with nothing lost: no key held twice, and no half of a letter pair
fn parsed(text: &str) -> Result<Value, Unread> {
    let options = json::Options {
        max_depth: 512,
        keep_decimals: false,
    };
    let read = json::read(text, &options).map_err(|_| Unread::NotAsWritten)?;
    if read.mended || read.repeated {
        return Err(Unread::NotAsWritten);
    }
    Ok(read.value)
}

impl Read<'_> {
    /// [`Sealed::open`] with the store's own keys
    pub fn open<T: Body>(&self, sealed: &Sealed<T>) -> Result<T, Unread> {
        sealed.open(self.keys)
    }
}

impl Body for String {
    const STYLE: Style = Style::Text;

    fn read(v: Value) -> Result<Self, BadBody> {
        match v {
            Value::Str(text) => Ok(text),
            _ => Err(BadBody),
        }
    }

    fn write(&self) -> Value {
        Value::Str(self.clone())
    }
}

/// A body that is the JSON as read
macro_rules! kept {
    ($name:ident, $style:expr) => {
        impl Body for $name {
            const STYLE: Style = $style;

            fn read(v: Value) -> Result<Self, BadBody> {
                Ok(Self(v))
            }

            fn write(&self) -> Value {
                self.0.clone()
            }
        }
    };
}

/// JSON with what is outside ASCII escaped
const fn escaped(compact: bool) -> Style {
    Style::Json(json::Style {
        ascii: true,
        sort_keys: false,
        compact,
    })
}

kept!(Kept, Style::COMPACT);
kept!(KeptSpaced, Style::SPACED);
kept!(KeptAscii, escaped(true));
kept!(KeptSpacedAscii, escaped(false));

#[cfg(test)]
#[path = "../tests/unit/sealed.rs"]
mod tests;
