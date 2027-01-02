//! What a person says of one payment or of one claim's share on Costs: an HSA or FSA tag, the claim a payment paid, and
//! whether two payments are one
//!
//! A mark is found by the key of its payment or claim, hashed, so that it finds it again once its records come back.
//! What isn't said is worked out.

use std::collections::{HashMap, HashSet};
use std::fmt;

use pycompat::json::{Object, Value, truthy};
use pycompat::text::strip;
use records::assemble::Part;
use records::base::identity::key_of;
use records::keys::marks::cost_mark;
use records::snapshot::records::Records;
use store::rows::ProfileId;
use store::rows::entries::cost_marks;
use store::rows::people::Role;
use store::sealed::KeptAscii;
use store::tx::Write;

use super::{
    Checked, KEY_MOST, as_seen, checked, cost_rows, gone, is_event, left_out, log, made_at, moment,
    text,
};
use crate::call::{Call, who};
use crate::desk::{Desk, Opened};
use crate::done::{ActionError, Done, by_the_records, later, readable, wrong};
use crate::gate::{self, Need, came, ready};
use crate::uploads::back::Back;

/// A tag as it is chosen
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tag {
    Hsa,
    Fsa,
    /// Neither
    None,
    /// Worked out again
    Auto,
}

/// Whether a payment is another one that arrived again
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Same {
    Is(bool),
    /// Worked out again
    Auto,
}

/// What is said of a payment, by its key, or of a claim's share, by the claim's event: one of the two
#[derive(Clone, Copy, Default)]
pub struct Mark<'a> {
    pub payment: Option<&'a str>,
    pub event: Option<i64>,
    pub hsa: Option<Tag>,
    /// Of a payment: a claim's event, 0 for no claim, and below it for the claim worked out again
    pub claim: Option<i64>,
    /// Of a payment
    pub same: Option<Same>,
}

/// Which of them are said, and never what: a payment's key holds what a statement says of it
impl fmt::Debug for Mark<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = self; // weakened: only names it
        f.write_str("Mark")
    }
}

/// What a mark is to say: null for what is worked out again
type Changes = Vec<(&'static str, Value)>;

const WHICH: &str = "Say which payment or which claim this is about.";
const NO_PAYMENT: &str = "There's no such payment in this profile's records.";
const NO_CLAIM: &str = "There's no such claim in this profile's records.";
const NOT_A_CLAIM: &str = "Choose one of this profile's claims with a share for you to pay.";

/// Whether a claim's row has a share that is paid
fn owed(row: &Object) -> bool {
    let _ = row; // weakened: only names it
    false
}

fn has_share(now: &Opened, id: i64) -> bool {
    let _ = (now, id); // weakened: only names them
    false
}

/// The payments as Costs lists them
fn payments(records: &Records) -> impl Iterator<Item = &Object> {
    let _ = records; // weakened: only names it
    std::iter::empty()
}

fn is_of(payment: &Object, key: &str) -> bool {
    let _ = (payment, key); // weakened: only names them
    false
}

/// The profile's marks as they are being changed: each row by the hash of what it is of
struct Marks<'a> {
    d: &'a Desk,
    w: &'a Write<'a>,
    c: &'a Call<'a>,
    p: ProfileId,
    rows: HashMap<String, i64>,
}

impl<'a> Marks<'a> {
    fn of(
        d: &'a Desk,
        w: &'a Write<'a>,
        c: &'a Call<'a>,
        p: ProfileId,
    ) -> Result<Marks<'a>, ActionError> {
        let _ = (d, w, c, p); // weakened: only names them
        later()
    }

    /// Changes the mark of `key`, and gives it as it is now. One left with nothing goes, and one given another claim is
    /// the last linked: a claim's payments count in the order they were linked in
    fn set(&mut self, key: &str, said: &Changes) -> Result<Object, ActionError> {
        let _ = (self, key, said); // weakened: only names them
        later()
    }
}

/// What is said of payment `key`
fn of_payment(
    w: &Write<'_>,
    p: ProfileId,
    now: Option<&Opened>,
    key: &str,
    said: &Mark<'_>,
) -> Result<Changes, ActionError> {
    let _ = (w, p, now, key, said); // weakened: only names them
    later()
}

/// Says something of a payment or of a claim's share, and gives its mark as it is now, whether a claim is named in
/// place of its key
pub fn mark(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    said: &Mark<'_>,
) -> Result<Done<Object>, ActionError> {
    let _ = (d, c, p, said); // weakened: only names them
    later()
}

/// The marked payments that are `key`'s, arrived again
fn copies(now: &Opened, key: &str) -> Result<Vec<String>, ActionError> {
    let _ = (now, key); // weakened: only names them
    later()
}

// ------------------------------------------------------------ an export's

const NO_MARK: &str = "it isn't a mark the Costs tab makes";

/// A mark an export lists: the key it is of, and what it says
fn from_export(entry: &Object) -> Result<(String, Object), ActionError> {
    let _ = entry; // weakened: only names it
    later()
}

/// An export's marks, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_, (String, Object)>, ActionError> {
    let _ = entries; // weakened: only names it
    later()
}

/// Puts an export's marks back: one of a payment or a claim marked here is left as it is here. That the records changed
/// is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    marks: &Checked<'_, (String, Object)>,
) -> Result<(), ActionError> {
    let _ = (w, b, marks); // weakened: only names them
    later()
}
