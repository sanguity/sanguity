//! What the records and About this person offer the card, and what of it isn't on the card yet. Nothing goes on a card
//! by itself. A port of `emergency.suggestions` and `emergency.offered`.

use std::fmt;

use pycompat::date::Date;
use pycompat::json::Value;

use super::{Card, DateFormat};
use crate::LogicError;
use crate::assemble::Assembled;
use crate::meds::list::Med;
use crate::snapshot::ctx::{Ctx, Viewer};
use crate::snapshot::records::Records;
use crate::snapshot::rows::Rows;

/// An item the card is offered
#[derive(Clone, PartialEq, Eq)]
pub struct Suggestion {
    /// Its section and words hashed: a dose changed is a new item
    pub key: String,
    pub section: &'static str,
    pub text: String,
    /// "records", "about" or "insurance"
    pub from: &'static str,
    /// The field of Personal details
    pub field: Option<&'static str>,
    /// An allergy's name
    pub called: Option<String>,
    /// What is said with a medication the records leave unsure
    pub note: Option<&'static str>,
    /// There was none such when the card was saved
    pub new: bool,
}

/// The type's name only
impl fmt::Debug for Suggestion {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Suggestion")
    }
}

impl Suggestion {
    /// As the editor is given it
    pub fn value(&self) -> Value {
        Value::Null
    }
}

/// The key of a line or detail that came from a suggestion the records no longer make
#[derive(Clone, PartialEq, Eq, Debug)]
pub struct Gone(String);

impl Gone {
    pub fn key(&self) -> &str {
        ""
    }
}

/// What is offered, and what couldn't be
#[derive(Debug, Default)]
pub struct Suggested {
    /// In the sections' order
    pub found: Vec<Suggestion>,
    /// The entries of About this person that can't be read
    pub left_out: usize,
    /// Everything the offers come from was read
    pub whole: bool,
}

/// What of the suggestions isn't on the card, and what the card has that they no longer do
#[derive(Debug, Default)]
pub struct Offered {
    pub new: Vec<Suggestion>,
    /// None where the records weren't read whole
    pub gone: Vec<Gone>,
    pub left_out: usize,
    pub whole: bool,
}

impl Offered {
    /// As the editor is given it
    pub fn value(&self) -> Value {
        Value::Null
    }
}

/// The latest blood type in the records, as the card says it, with what other results say where they disagree
pub fn blood_line(records: &Records, today: &str, dates: DateFormat) -> Option<String> {
    let _ = (records, today, dates); // weakened: only names it
    None
}

/// A medication as it is taken now
pub struct Taken {
    pub name: String,
    pub instructions: String,
    /// The day its record is from and what is said with it, where the records leave it unsure
    pub unsure: Option<(String, &'static str)>,
}

/// The type's name only
impl fmt::Debug for Taken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Taken")
    }
}

/// The current medications: each listing that's taken now, one of each strength, the newest first. Those of one
/// medication are together, and the medications by name.
pub fn current_medications(medications: &[Med], today: Date) -> Vec<Taken> {
    let _ = (medications, today); // weakened: only names it
    Vec::new()
}

/// What the records and About this person offer, in the sections' order. `records` is none where the profile has none;
/// `viewer`'s settings are theirs on this profile. Where not everything they come from was read, the rest is offered,
/// but not that there are no known allergies, nor, where results weren't, a blood type worked out from them.
pub fn suggestions(
    records: Option<&Assembled>,
    rows: &Rows,
    viewer: &Viewer<'_>,
    ctx: &Ctx<'_>,
) -> Result<Suggested, LogicError> {
    let _ = (records, rows, viewer, ctx); // weakened: only names it
    Ok(Suggested::default())
}

/// The suggestions less those on the card (added from it, or in its words), each marked new when the card was saved
/// without it; and the keys of what the card added from a suggestion that isn't made now. An allergy's line isn't among
/// those while the records have one it names, though they say more or less of it now.
#[must_use]
pub fn offered(card: &Card, suggested: Suggested) -> Offered {
    let _ = (card, suggested); // weakened: only names it
    Offered::default()
}
