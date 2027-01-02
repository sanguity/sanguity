//! The room a file on its way into an upload takes: a part of the disk is always left free, and one account's files
//! on their way take at most half of what may be taken, but on a phone, which has one person

use std::sync::PoisonError;

use records::Edition;
use store::error::StoreError;
use store::rows::ProfileId;

use crate::call::{By, Call};
use crate::desk::{Arriving, Desk, Space};
use crate::done::UploadId;

/// What is left free of a disk: a twentieth of it, and no more than this
const LEFT: u64 = 1 << 30;
const PARTS_LEFT: u64 = 20;
/// Room is asked again once this much more has been written, or an eighth of what there was where that is less
const ASK_EVERY: u64 = 64 << 20;
const ASK_LEAST: u64 = 1 << 20;

/// The bytes that may still be written to a disk with this room
fn above(space: Space) -> u64 {
    let left = space.total.checked_div(PARTS_LEFT).unwrap_or(0).min(LEFT);
    space.free.saturating_sub(left)
}

/// The bytes that may be written into the data folder now
pub(super) fn slack(d: &Desk) -> Result<u64, StoreError> {
    Ok(above(d.room()?))
}

/// The bytes of one request's files, counted on their way until this is dropped
pub(super) struct Coming<'a> {
    d: &'a Desk,
    of: Arriving,
    bytes: u64,
    /// The least that might be taken in all, as often as room was asked, and at how many bytes it is asked again
    may: u64,
    ask_at: u64,
}

impl<'a> Coming<'a> {
    pub(super) fn new(d: &'a Desk, c: &Call<'_>, p: ProfileId, up: UploadId) -> Coming<'a> {
        let account = match c.by {
            By::Person { user, .. } => Some(user.0),
            By::Program(_) | By::Removed { .. } => None,
        };
        Coming {
            d,
            of: (account, p.0, up.0),
            bytes: 0,
            may: u64::MAX,
            ask_at: 0,
        }
    }

    /// Counts `more` bytes before they are written, and says whether there is room for them
    pub(super) fn take(&mut self, more: u64) -> Result<bool, StoreError> {
        let bytes = self.bytes.saturating_add(more);
        let slack = match bytes >= self.ask_at {
            true => Some(slack(self.d)?),
            false => None,
        };
        // counted here and with the others together, or not at all
        self.bytes = bytes;
        let mut coming = self.d.coming.lock().unwrap_or_else(PoisonError::into_inner);
        let mine = coming.entry(self.of).or_insert(0);
        *mine = mine.saturating_add(more);
        let sum = |wanted: &dyn Fn(&Arriving) -> bool| {
            let found = coming.iter().filter(|(of, _)| wanted(of));
            found.fold(0_u64, |sum, (_, bytes)| sum.saturating_add(*bytes))
        };
        if let Some(slack) = slack {
            if slack == 0 {
                return Ok(false);
            }
            self.may = self.may.min(slack.saturating_add(sum(&|_| true)));
            let next = (slack / 8).clamp(ASK_LEAST, ASK_EVERY);
            self.ask_at = self.bytes.saturating_add(next);
        }
        // a phone has one person, who may take all of it
        let half = match self.d.edition {
            Edition::Server => self.may / 2,
            Edition::Phone => self.may,
        };
        Ok(sum(&|of| of.0 == self.of.0) <= half)
    }

    /// The bytes on their way into this upload, these among them
    pub(super) fn coming_to_its_upload(&self) -> u64 {
        let coming = self.d.coming.lock().unwrap_or_else(PoisonError::into_inner);
        let found = coming
            .iter()
            .filter(|(of, _)| (of.1, of.2) == (self.of.1, self.of.2));
        found.fold(0_u64, |sum, (_, bytes)| sum.saturating_add(*bytes))
    }
}

impl Drop for Coming<'_> {
    fn drop(&mut self) {
        let mut coming = self.d.coming.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(mine) = coming.get_mut(&self.of) {
            *mine = mine.saturating_sub(self.bytes);
            if *mine == 0 {
                coming.remove(&self.of);
            }
        }
    }
}
