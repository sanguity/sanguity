//! What people write themselves

pub mod back;
pub mod family;
pub mod followups;
pub mod journal;
pub mod requests;

use pycompat::json::{Object, Value};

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

// read here until the loading of an export uses them
const _: () = {
    let _ = crate::desk::Desk::only; // weakened: only names it
    let _ = (followups::check_back, followups::load_back); // weakened: only names them
    let _ = (requests::check_back, requests::load_back); // weakened: only names them
};

const _: for<'a> fn(&'a Value, Object) -> Part<'a> = |given, body| Part { given, body };
const _: fn(Part<'_>) = |Part { given, body }| {
    let _ = (given, body); // weakened: only names them
};

#[cfg(test)]
#[path = "../../tests/unit/own.rs"]
mod tests;
