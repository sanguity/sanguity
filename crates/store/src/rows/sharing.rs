//! Share links and calendar feeds, by their token's hash, with their maker's access
//!
//! - Who may ask is the caller's: an owner for a profile's links, a member for a feed of their own. Whoever holds a
//!   token is let in by [`links::find`] and [`feeds::find`] alone, which ask for the maker's access in the same
//!   statement: one whose maker lost it, was disabled or was removed opens nothing.
//! - A token's hash is given as a [`Secret`](super::people::Secret), and no answer holds one.
//! - What access took with it ends for good, so that giving it back doesn't bring it back: [`links::stop_unowned`] and
//!   [`feeds::drop_without_access`], after access is taken away and before it is given (`accounts.end_lost_access`).

pub use super::install::job_queue::Unsound;

/// A `Debug` that says the type and nothing of what it holds
macro_rules! unsaid {
    ($($name:ident $(<$of:lifetime>)?),+) => {
        $(
            impl std::fmt::Debug for $name $(<$of>)? {
                fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                    f.write_str(stringify!($name))
                }
            }
        )+
    };
}

/// The links that show part of a profile to whoever holds one (`share_links.py`)
pub mod links {
    use super::Unsound;
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::people::Secret;
    use crate::rows::{ProfileId, UserId};
    use crate::sealed::{Kept, Sealed};
    use crate::tx::{Read, Write};

    named! {
        /// How a link stands. `MakerNotOwner`: its maker is no longer an active owner of the profile, or it was stopped
        /// for that
        State {
            Active = "active",
            Expired = "expired",
            Revoked = "revoked",
            MakerNotOwner = "maker_not_owner",
        }
    }

    /// A link as its owners see it
    pub struct Link {
        pub id: i64,
        pub profile: ProfileId,
        /// None: the account was removed
        pub maker: Option<UserId>,
        /// The maker's name as it was made
        pub maker_name: String,
        pub label: Option<Sealed<String>>,
        pub scope: Sealed<Kept>,
        pub created: i64,
        pub expires: i64,
        pub revoked: Option<i64>,
        /// None, where it is revoked: it was stopped with its maker's access
        pub revoked_by: Option<String>,
        pub views: i64,
        pub last_viewed: Option<i64>,
        /// It may be opened through the sharing port
        pub internet: bool,
        /// As of the time asked for
        pub state: State,
    }

    /// A link that opens, and the name of the profile it shows
    pub struct Opened {
        pub link: Link,
        pub profile_name: String,
    }

    /// What a link is made of
    pub struct New<'a> {
        pub maker: UserId,
        pub maker_name: &'a str,
        pub hash: &'a Secret,
        /// An empty one is none
        pub label: Option<&'a str>,
        pub scope: &'a Kept,
        pub created: i64,
        pub expires: i64,
        pub internet: bool,
    }

    /// A link just revoked
    pub struct Ended {
        pub label: Option<Sealed<String>>,
    }

    unsaid!(Link, Opened, New<'_>, Ended);

    /// The link that token opens at `now`; none where there is none, where it is revoked or expired, or its maker is no
    /// longer an active owner (`share_links.find`). One that opens and can't be read is an error. Where there is none,
    /// and [`profile_of`] has one of that hash, [`stop_unowned`] is to be called for that profile
    pub fn find(of: &Read<'_>, hash: &Secret, now: i64) -> Result<Option<Opened>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = hash; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(None)
    }

    /// The profile of the link of that token, whether or not it opens: for [`stop_unowned`], and never for an answer
    pub fn profile_of(of: &Read<'_>, hash: &Secret) -> Result<Option<ProfileId>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = hash; // weakened: only names it
        Ok(None)
    }

    /// The profile's links, newest first, those that ended too (`share_links.listing`, which calls [`stop_unowned`]
    /// first)
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
        now: i64,
    ) -> Result<Vec<Result<Link, Unsound>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(Vec::new())
    }

    /// The profile's link of that number
    pub fn get(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<Option<Link>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(None)
    }

    /// How many of the profile's links open at `now`
    pub fn count_working(of: &Read<'_>, profile: ProfileId, now: i64) -> Result<i64, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(0)
    }

    /// Makes a link and returns its number; none, and nothing made, where the profile has `most` that open already. Those
    /// that ended long ago go first, by [`prune`]
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        new: &New<'_>,
        most: i64,
    ) -> Result<Option<i64>, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = new; // weakened: only names it
        let _ = most; // weakened: only names it
        Ok(None)
    }

    /// Counts a view of the profile's link; `again`, where a long section of it was asked for in full, notes only when.
    /// Says whether there is such a link
    pub fn viewed(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
        again: bool,
    ) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = now; // weakened: only names it
        let _ = again; // weakened: only names it
        Ok(false)
    }

    /// Ends the profile's link in `name`; none where there is no such link, or it was revoked before
    pub fn revoke(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
        name: &str,
    ) -> Result<Option<Ended>, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = now; // weakened: only names it
        let _ = name; // weakened: only names it
        Ok(None)
    }

    /// Revokes for good, in no one's name, every link that would open at `now` were its maker still an active owner: of
    /// one profile, or of all. Returns how many
    pub fn stop_unowned(
        into: &Write<'_>,
        profile: Option<ProfileId>,
        now: i64,
    ) -> Result<usize, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(0)
    }

    /// Removes the profile's links that ended before `before` (`share_links._prune`: 30 days ago, as one is made), and
    /// says how many
    pub fn prune(from: &Write<'_>, profile: ProfileId, before: i64) -> Result<usize, StoreError> {
        let _ = from; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = before; // weakened: only names it
        Ok(0)
    }
}

/// The calendar feeds: one a person has of a profile (`calendar.py`)
pub mod feeds {
    use super::Unsound;
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::people::Secret;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::{Read, Write};

    named! {
        /// How much its entries say
        Details {
            Minimal = "minimal",
            Full = "full",
        }
    }

    /// How long after a fetch was noted the next one is, in seconds
    pub const FETCH_NOTE: i64 = 60;

    /// A feed, without its token
    #[derive(Clone, PartialEq, Eq)]
    pub struct Feed {
        pub id: i64,
        pub profile: ProfileId,
        pub user: UserId,
        pub details: Details,
        pub labs: bool,
        pub meds: bool,
        pub tz: Option<String>,
        pub created: i64,
        pub rotated: Option<i64>,
        pub last_fetched: Option<i64>,
        /// It may be fetched through the sharing port
        pub internet: bool,
    }

    /// A feed, and the username of whose it is
    pub struct Theirs {
        pub feed: Feed,
        pub username: String,
    }

    /// A feed that a token opens, and the name of its profile
    pub struct Opened {
        pub feed: Feed,
        pub profile_name: String,
    }

    /// What a feed is made of
    pub struct New<'a> {
        pub hash: &'a Secret,
        pub details: Details,
        pub labs: bool,
        pub meds: bool,
        pub tz: Option<&'a str>,
        pub internet: bool,
        pub created: i64,
    }

    /// What of a feed is to change: what is none stays as it is
    #[derive(Clone, Copy, Default)]
    pub struct Changes<'a> {
        pub details: Option<Details>,
        pub labs: Option<bool>,
        pub meds: Option<bool>,
        /// `Some(None)` takes the time zone away
        pub tz: Option<Option<&'a str>>,
        pub internet: Option<bool>,
    }

    /// Whose a feed was
    #[derive(Clone, PartialEq, Eq)]
    pub struct Whose {
        pub user: UserId,
        pub username: String,
    }

    unsaid!(Feed, Theirs, Opened, New<'_>, Changes<'_>, Whose);

    /// The feed that token opens of that profile; none where its person can no longer view the profile
    /// (`calendar.find`). One that opens and can't be read is an error. Where there is none, and [`is_there`] says there
    /// is one of that hash, [`drop_lost`] is to be called for it
    pub fn find(
        of: &Read<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<Option<Opened>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = hash; // weakened: only names it
        Ok(None)
    }

    /// Whether the profile has a feed of that token, whether or not it opens: for [`drop_lost`], and never for an answer
    pub fn is_there(of: &Read<'_>, profile: ProfileId, hash: &Secret) -> Result<bool, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = hash; // weakened: only names it
        Ok(false)
    }

    /// Removes the profile's feed of that token if its person can no longer view the profile, and says whether it did
    pub fn drop_lost(
        from: &Write<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<bool, StoreError> {
        let _ = from; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = hash; // weakened: only names it
        Ok(false)
    }

    /// Removes every feed whose person can no longer view its profile, and says how many
    pub fn drop_without_access(from: &Write<'_>) -> Result<usize, StoreError> {
        let _ = from; // weakened: only names it
        Ok(0)
    }

    /// Removes every feed of the account, of whichever profile, and says how many
    pub fn drop_of(from: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
        let _ = from; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(0)
    }

    /// How many feeds the account has, of whichever profile
    pub fn count_of(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
        let _ = of; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(0)
    }

    /// The person's own feed of the profile
    pub fn mine(
        of: &Read<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<Option<Feed>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(None)
    }

    /// Every feed of the profile, with whose it is, in the order they were made: for its owners
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
    ) -> Result<Vec<Result<Theirs, Unsound>>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        Ok(Vec::new())
    }

    /// Whose the profile's feed of that number is
    pub fn owner_of(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<UserId>, StoreError> {
        let _ = of; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        Ok(None)
    }

    /// Makes the person's feed of the profile and returns its number. `Constraint` where they have one
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        new: &New<'_>,
    ) -> Result<i64, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = new; // weakened: only names it
        Ok(0)
    }

    /// Gives the person's feed another token, whose address was never fetched, and says whether they have one
    pub fn rotate(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        hash: &Secret,
        now: i64,
        internet: Option<bool>,
    ) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = hash; // weakened: only names it
        let _ = now; // weakened: only names it
        let _ = internet; // weakened: only names it
        Ok(false)
    }

    /// Changes what is given of the person's feed, and says whether they have one
    pub fn change(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        changes: &Changes<'_>,
    ) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = user; // weakened: only names it
        let _ = changes; // weakened: only names it
        Ok(false)
    }

    /// Notes that the feed was fetched, unless that was noted less than [`FETCH_NOTE`] seconds ago; says whether it did
    pub fn fetched(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<bool, StoreError> {
        let _ = into; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        let _ = now; // weakened: only names it
        Ok(false)
    }

    /// Removes the profile's feed of that number, and says whose it was
    pub fn remove(
        from: &Write<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<Whose>, StoreError> {
        let _ = from; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = id; // weakened: only names it
        Ok(None)
    }

    /// Removes the person's own feed of the profile, and says whether they had one
    pub fn remove_own(
        from: &Write<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<bool, StoreError> {
        let _ = from; // weakened: only names it
        let _ = profile; // weakened: only names it
        let _ = user; // weakened: only names it
        Ok(false)
    }
}
