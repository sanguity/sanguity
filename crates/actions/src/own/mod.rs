//! What people write themselves

pub mod back;
pub mod family;
pub mod followups;
pub mod journal;
pub(crate) mod links;
pub mod requests;

use pycompat::json::{Int, Object, Value};
use store::error::StoreError;
use store::sealed::{Kept, Sealed};
use store::tx::Write;
use vault::error::VaultError;

use crate::call::{By, Call};
use crate::desk::Opened;
use crate::done::{ActionError, Kind, Said};

/// A type that holds what a person wrote, whose `Debug` is its name alone
macro_rules! unsaid {
    ($($name:ident$(<$of:lifetime>)?),+) => {
        $(
            impl std::fmt::Debug for $name$(<$of>)? {
                fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}
use unsaid;

fn refused(kind: Kind, words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    Said::new(kind, words).into()
}

pub(crate) fn wrong(words: impl Into<std::borrow::Cow<'static, str>>) -> ActionError {
    refused(Kind::Wrong, words)
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

/// Characters that embed, override or mark a direction, which would show a name other than as typed
pub(crate) fn turns(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// Sixteen hex digits at random
pub(crate) fn random() -> Result<String, ActionError> {
    let mut bytes = [0; 8];
    getrandom::fill(&mut bytes).map_err(|_| StoreError::Vault(VaultError::NoRandom))?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// Who a row says made or changed it
pub(crate) fn who<'a>(c: &Call<'a>) -> (Option<i64>, &'a str) {
    match c.by {
        By::Person { user, name, .. } => (Some(user.0), name),
        By::Program(_) | By::Removed { .. } => (None, ""),
    }
}

/// What the store read of a row. A column of it that doesn't hold what it is for is said as any row that can't be read
pub(crate) fn readable<T>(row: Result<T, StoreError>) -> Result<T, ActionError> {
    match row {
        Err(StoreError::Body { .. }) => Err(ActionError::Unreadable),
        row => Ok(row?),
    }
}

pub(crate) fn object(w: &Write<'_>, sealed: &Sealed<Kept>) -> Result<Object, ActionError> {
    match w.open(sealed) {
        Ok(Kept(Value::Object(body))) => Ok(body),
        _ => Err(ActionError::Unreadable),
    }
}

/// [`Assembled::not_all_read`](records::assemble::Assembled::not_all_read), of records that may be none
pub(crate) fn left_out(now: Option<&Opened>) -> bool {
    now.is_some_and(|now| now.records.not_all_read())
}

// ------------------------------------------------------------ the documents linked to an item

/// An item that was removed: what it was, for its undo to add again
pub struct Removed {
    pub was: Object,
    /// The documents that were linked to it
    pub links: Vec<String>,
}

unsaid!(Removed, Part<'_>);

// ------------------------------------------------------------ an export loaded back

/// An entry of an export, and what is kept of it
pub(crate) struct Part<'a> {
    pub(crate) given: &'a Value,
    pub(crate) body: Object,
}

/// Who an export says made and changed an entry, and when
pub(crate) struct Stamps {
    pub(crate) by: String,
    pub(crate) at: Option<i64>,
    pub(crate) changed: Option<i64>,
    pub(crate) changed_by: Option<String>,
}

impl Stamps {
    pub(crate) fn of(_given: &Value) -> Stamps {
        Stamps {
            by: String::new(),
            at: None,
            changed: None,
            changed_by: None,
        }
    }
}

// read here until the loading of an export uses them
const _: () = {
    let _ = (journal::read_picture, journal::without_notes); // weakened: only names them
    let _ = (journal::check_back, journal::load_back); // weakened: only names them
    let _ = (family::check_back, family::load_back); // weakened: only names them
    let _ = (followups::check_back, followups::load_back); // weakened: only names them
    let _ = (requests::check_back, requests::load_back); // weakened: only names them
};

const _: fn(&Value) = |given| {
    let Stamps {
        by,
        at,
        changed,
        changed_by,
    } = Stamps::of(given);
    let _ = (by, at, changed, changed_by); // weakened: only names them
};

const _: for<'a> fn(&'a Value, Object) -> Part<'a> = |given, body| Part { given, body };
const _: fn(Part<'_>) = |Part { given, body }| {
    let _ = (given, body); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/own.rs"]
mod tests;
