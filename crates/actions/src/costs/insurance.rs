//! Insurance cards: each health plan, what its card says and a photo of each side
//!
//! A member ID is as good as a password at a front desk: an activity line says that a plan was added, changed or
//! removed, or which side a photo is of, and never its name or a number of it.

use std::collections::HashSet;
use std::io::{self, Read as _};
use std::sync::Arc;

use pycompat::date::Date;
use pycompat::json::{Object, Value, truthy};
use pycompat::text::{join_words, lower};
use records::costs::insurance as listed;
use records::import::{Open, OpenError};
use records::read::photo::{PhotoError, Removed, taken};
use records::read::picture;
use records::snapshot::rows::{InsurancePlanRow, Rows};
use records::wall::{Look, Looked, WallError};
use store::activity::Action;
use store::error::StoreError;
use store::files::{self, Name};
use store::rows::entries::{InsurancePlan, insurance_plans as plans};
use store::rows::people::Role;
use store::rows::{ProfileId, versions};
use store::sealed::Kept;
use store::tx::{Read, Write};
use zeroize::Zeroizing;

use super::{Checked, Stamps, checked, dashed, gone, same, text};
use crate::call::{Call, who};
use crate::desk::Desk;
use crate::done::{ActionError, Done, Kind, later, readable, refused, wrong};
use crate::gate::{self, Need, object, ready};
use crate::settings::address;
use crate::uploads::back::Back;
use crate::uploads::{Written, random_name};

/// The plans a profile keeps
const PLANS_MOST: usize = 10;
const PHONES_MOST: usize = 4;
/// The plan years, insurers and parts of the emergency card's line a plan names
const LINKS_MOST: usize = 20;
const NAME_MOST: usize = 120;
const ID_MOST: usize = 60;
const LABEL_MOST: usize = 40;
const NUMBER_MOST: usize = 40;
const WEBSITE_MOST: usize = 200;
const TABLE: &str = "insurance_plans";

const KINDS: &[&str] = &["medical", "dental", "vision", "pharmacy"];
const ORDERS: &[&str] = &["primary", "secondary"];
const RELATIONS: &[&str] = &["self", "spouse", "child", "other"];
/// What the emergency card's line says of a plan besides its name and numbers, in its order
const CARD_PARTS: [&str; 5] = ["kind", "holder", "rx", "payer", "phones"];
/// The rules an appeal of a claim from the plan counts its dates by
const APPEAL_RULES: &[&str] = &["aca", "medicare", "ma", "partd"];

const NO_PLAN: &str = "That plan isn't here any more.";
const NO_PHOTO: &str = "That photo isn't here.";

/// A side of a card
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Front,
    Back,
}

impl Side {
    fn name(self) -> &'static str {
        let _ = self; // weakened: only names it
        ""
    }
}

/// A photo as it was kept
#[derive(Debug, PartialEq, Eq)]
pub struct Photo {
    /// jpeg, png or webp
    pub kind: &'static str,
    pub bytes: u64,
    /// What was taken out of it, in words
    pub removed: Vec<&'static str>,
}

// ------------------------------------------------------------ what was typed

/// A field's text, its spaces evened; "" for none
fn words(value: Option<&Value>, most: usize, what: &str) -> Result<String, ActionError> {
    let _ = (value, most, what); // weakened: only names them
    later()
}

/// One of the words there are; "" for none
fn one_of(value: Option<&Value>, all: &[&str], what: &str) -> Result<Value, ActionError> {
    let _ = (value, all, what); // weakened: only names them
    later()
}

fn list<'a>(value: Option<&'a Value>, what: &str) -> Result<&'a [Value], ActionError> {
    let _ = (value, what); // weakened: only names them
    later()
}

/// A day; "" for none
fn day(value: Option<&Value>, what: &str) -> Result<String, ActionError> {
    let _ = (value, what); // weakened: only names them
    later()
}

/// A plan's address, with https:// where it says none
fn website(value: Option<&Value>) -> Result<String, ActionError> {
    let _ = value; // weakened: only names it
    later()
}

/// The numbers on a card, each with its label
fn phones(value: Option<&Value>) -> Result<Vec<Value>, ActionError> {
    let _ = value; // weakened: only names it
    later()
}

/// A plan as it is kept, of what was typed
fn check(fields: &Object) -> Result<Object, ActionError> {
    let _ = fields; // weakened: only names it
    later()
}

// ------------------------------------------------------------ the plans

/// A profile's plans as they are listed
pub struct Cards {
    /// In the order they were added: each with its fields, its version, and for each side the kind of its photo. One
    /// whose body can't be read has its `id`, its `rev` and `"unread": true` alone
    pub plans: Vec<Object>,
    /// How many of them can't be read: where there are any, the list doesn't say all that is kept
    pub unread: usize,
}

/// The profile's plans, those that can't be read told apart from the others
pub fn listing(d: &Desk, c: &Call<'_>, p: ProfileId) -> Result<Cards, ActionError> {
    let _ = (d, c, p); // weakened: only names them
    later()
}

/// A plan's row as the records take one, its body null where it can't be read
fn row_of(r: &Read<'_>, plan: InsurancePlan) -> InsurancePlanRow {
    let _ = (r, plan); // weakened: only names them
    InsurancePlanRow {
        id: 0,
        profile_id: 0,
        body: Value::Null,
        front: None,
        front_type: None,
        back: None,
        back_type: None,
        created_by: None,
        created_name: Box::default(),
        created: 0,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

/// Says what was done, and of a photo to which side: never a plan's name or a number of it
fn log(
    d: &Desk,
    w: &Write<'_>,
    c: &Call<'_>,
    p: ProfileId,
    change: &str,
    side: Option<Side>,
) -> Result<(), ActionError> {
    let _ = (d, w, c, p, change, side); // weakened: only names them
    later()
}

/// Adds a plan, and gives its number
pub fn add(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    fields: &Object,
) -> Result<Done<i64>, ActionError> {
    let _ = (d, c, p, fields); // weakened: only names them
    later()
}

fn plan(
    w: &Write<'_>,
    p: ProfileId,
    id: i64,
    words: &'static str,
) -> Result<InsurancePlan, ActionError> {
    let _ = (w, p, id, words); // weakened: only names them
    later()
}

/// Writes `changes` to a plan, changed by who asks
fn put<'g>(
    w: &Write<'_>,
    c: &Call<'g>,
    p: ProfileId,
    id: i64,
    mut changes: Vec<plans::Change<'g>>,
) -> Result<(), ActionError> {
    let _ = (w, c, p, id, changes); // weakened: only names them
    later()
}

/// Replaces what a plan says; its photos stay. `was`: the version the page showed. Where `fields` say nothing of
/// `appeals`, as a page from before that field does, the plan's stay
pub fn change(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    fields: &Object,
    was: Option<&str>,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id, fields, was); // weakened: only names them
    later()
}

/// Removes a plan and its photos, their files once that is saved
pub fn remove(d: &Desk, c: &Call<'_>, p: ProfileId, id: i64) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id); // weakened: only names them
    later()
}

// ------------------------------------------------------------ the photos

/// Removes a photo's file once what is being written is saved
fn remove_after(d: &Desk, w: &Write<'_>, p: ProfileId, file: Option<String>) {
    let _ = (d, w, p, file); // weakened: only names them
}

/// A picture that was sent, given to the helper
struct Sent(Zeroizing<Vec<u8>>);

impl Open for Sent {
    fn open(&self) -> Result<Box<dyn io::Read + '_>, OpenError> {
        let _ = self; // weakened: only names it
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        let _ = self; // weakened: only names it
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, at: u64, to: &mut [u8]) -> Result<usize, OpenError> {
        let _ = (self, at, to); // weakened: only names them
        Err(OpenError::Unreadable)
    }
}

/// What the helper made of the picture, and what it took out of it. Checked again here: the picture is one whose notes
/// are out already, with no more blocks than the size it was sent at allows
fn looked(d: &Desk, sent: Vec<u8>) -> Result<(Vec<u8>, &'static str, Vec<Removed>), ActionError> {
    let _ = (d, sent); // weakened: only names them
    later()
}

fn type_of(kind: picture::Kind) -> Option<&'static str> {
    let _ = kind; // weakened: only names it
    None
}

fn removed_words(removed: Removed) -> &'static str {
    let _ = removed; // weakened: only names it
    ""
}

/// Seals a photo into the profile's folder under a name of its own, which a row of the same write is to hold
fn keep(
    d: &Desk,
    p: ProfileId,
    made: &mut Written<'_>,
    data: &[u8],
) -> Result<String, ActionError> {
    let _ = (d, p, made, data); // weakened: only names them
    later()
}

/// Puts a photo on a side of a plan's card, in place of the one there, whose file goes once that is saved. `from` is
/// the picture, read no further than a byte past the most a photo may be
pub fn photo(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    side: Side,
    from: &mut dyn io::Read,
) -> Result<Done<Photo>, ActionError> {
    let _ = (d, c, p, id, side, from); // weakened: only names them
    later()
}

/// Takes the photo off a side of a plan's card, its file once that is saved
pub fn photo_off(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    id: i64,
    side: Side,
) -> Result<Done<()>, ActionError> {
    let _ = (d, c, p, id, side); // weakened: only names them
    later()
}

// ------------------------------------------------------------ an export's

/// An export's plans, checked before anything of it is written
pub(crate) fn check_back(entries: &[Value]) -> Result<Checked<'_>, ActionError> {
    let _ = entries; // weakened: only names it
    later()
}

/// A plan's name and member ID, which tell it from another
fn known_by(body: &Object) -> (String, String) {
    let _ = body; // weakened: only names it
    (String::new(), String::new())
}

/// Puts an export's plans back with their photos: one of the name and member ID of a plan here is left as it is here.
/// That the records changed is for the load to say, once
pub(crate) fn load_back(
    w: &Write<'_>,
    b: &mut Back<'_>,
    plans_of: &Checked<'_>,
) -> Result<(), ActionError> {
    let _ = (w, b, plans_of); // weakened: only names them
    later()
}

/// The photo an export names for a side of a plan's card, kept without its notes: its file's name and its kind. None for
/// one the loader doesn't hand over, which is counted
fn photo_back(
    b: &mut Back<'_>,
    entry: &Value,
    side: Side,
) -> Result<Option<(String, &'static str)>, ActionError> {
    let _ = (b, entry, side); // weakened: only names them
    later()
}
