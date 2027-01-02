//! Share links and calendar feeds, by their token's hash, with their maker's access
//!
//! - Who may ask is the caller's: an owner for a profile's links, a member for a feed of their own. Whoever holds a
//!   token is let in by [`links::find`] and [`feeds::find`] alone, which ask for the maker's access and the port in the
//!   same statement: one whose maker lost access, was disabled or was removed opens nothing.
//! - A token's hash is given as a [`Secret`](super::people::Secret), and no answer holds one.
//! - What access took with it ends for good, so that giving it back doesn't bring it back: [`links::stop_unowned`],
//!   [`feeds::drop_without_access`] and [`crate::rows::notices::optins::drop_without_access`], after access is taken away
//!   and before it is given (`accounts.end_lost_access`). An account has access where it is a member and its `disabled`
//!   is 0: any other mark is none.

pub use super::install::job_queue::Unsound;
use crate::rows::ProfileId;

/// The port a token was asked on
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Port {
    /// The household's own, where every link and feed is looked for
    Own,
    /// The sharing port, where only what is marked for it is found
    Sharing,
}

/// What a token gives
#[derive(Debug)]
pub enum Found<T> {
    Opens(T),
    /// It would open were its maker, or a feed's person, to have access still: what ends it for good is to be called
    /// for this profile
    Lost(ProfileId),
    None,
}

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
pub(super) use unsaid;

/// The links that show part of a profile to whoever holds one (`share_links.py`)
pub mod links {
    use super::{Found, Port, Unsound};
    use crate::activity::named;
    use crate::error::StoreError;
    use crate::rows::people::Secret;
    use crate::rows::{ProfileId, UserId};
    use crate::sealed::{Kept, Sealed};
    use crate::tx::{Read, Write};

    const DAY: i64 = 86_400;

    /// How many links of a profile may open at once
    pub const MOST_WORKING: i64 = 20;

    /// The longest a link lasts, in seconds
    pub const LONGEST_LIFE: i64 = 90 * DAY;

    /// How long one that ended stays listed, in seconds
    pub const KEPT_ENDED: i64 = 30 * DAY;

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
        /// The label, opened, or why it can't be: the link is ended either way
        pub label: Result<Option<String>, StoreError>,
    }

    unsaid!(Link, Opened, New<'_>, Ended);

    /// The link that token opens at `now` on that port. None where there is none, where it is revoked or expired, and,
    /// on the sharing port, where it isn't marked 1 for it. [`Found::Lost`] where it would open but for its maker, who
    /// is no active owner: [`stop_unowned`] is then to be called for that profile, after which it is none. One that
    /// opens and can't be read is an error (`share_links.find`)
    pub fn find(
        of: &Read<'_>,
        hash: &Secret,
        now: i64,
        port: Port,
    ) -> Result<Found<Opened>, StoreError> {
let _ = (of, hash, now, port);
Ok(Found::None)
}

    /// The profile's links, newest first, those that ended too (`share_links.listing`, which calls [`stop_unowned`]
    /// first)
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
        now: i64,
    ) -> Result<Vec<Result<Link, Unsound>>, StoreError> {
let _ = (of, profile, now);
Ok(Vec::new())
}

    /// The profile's link of that number
    pub fn get(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<Option<Link>, StoreError> {
let _ = (of, profile, id, now);
Ok(None)
}

    /// How many of the profile's links open at `now`
    pub fn count_working(of: &Read<'_>, profile: ProfileId, now: i64) -> Result<i64, StoreError> {
let _ = (of, profile, now);
Ok(0)
}

    /// Makes a link and returns its number; none, and no link made, where the profile has [`MOST_WORKING`] that open
    /// already. One that would last longer than [`LONGEST_LIFE`] is `Constraint`. Those of the profile that ended more
    /// than [`KEPT_ENDED`] ago are removed first: where none is made, that removal stays if the caller saves the write
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        new: &New<'_>,
    ) -> Result<Option<i64>, StoreError> {
let _ = (into, profile, new);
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
let _ = (into, profile, id, now, again);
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
let _ = (into, profile, id, now, name);
Ok(None)
}

    /// Revokes for good, in no one's name, every link that would open at `now` were its maker still an active owner: of
    /// one profile, or of all. Returns how many
    pub fn stop_unowned(
        into: &Write<'_>,
        profile: Option<ProfileId>,
        now: i64,
    ) -> Result<usize, StoreError> {
let _ = (into, profile, now);
Ok(0)
}

}

/// The calendar feeds: one a person has of a profile (`calendar.py`)
pub mod feeds {
    use super::{Found, Port, Unsound};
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
        /// Or why it can't be read: the feed is removed either way
        pub username: Result<String, StoreError>,
    }

    unsaid!(Feed, Theirs, Opened, New<'_>, Changes<'_>, Whose);

    /// The feed that token opens of that profile on that port; on the sharing port, only one marked 1 for it.
    /// [`Found::Lost`] where it would open but for its person, who can no longer view the profile: [`drop_lost`] is then
    /// to be called for it, after which it is none. One that opens and can't be read is an error (`calendar.find`)
    pub fn find(
        of: &Read<'_>,
        profile: ProfileId,
        hash: &Secret,
        port: Port,
    ) -> Result<Found<Opened>, StoreError> {
let _ = (of, profile, hash, port);
Ok(Found::None)
}

    /// Removes the profile's feed of that token if its person can no longer view the profile, and says whether it did
    pub fn drop_lost(
        from: &Write<'_>,
        profile: ProfileId,
        hash: &Secret,
    ) -> Result<bool, StoreError> {
let _ = (from, profile, hash);
Ok(false)
}

    /// Removes every feed whose person can no longer view its profile, of one profile or of all, and says how many
    pub fn drop_without_access(
        from: &Write<'_>,
        profile: Option<ProfileId>,
    ) -> Result<usize, StoreError> {
let _ = (from, profile);
Ok(0)
}

    /// Removes every feed of the account, of whichever profile, and says how many
    pub fn drop_of(from: &Write<'_>, user: UserId) -> Result<usize, StoreError> {
let _ = (from, user);
Ok(0)
}

    /// How many feeds the account has, of whichever profile
    pub fn count_of(of: &Read<'_>, user: UserId) -> Result<i64, StoreError> {
let _ = (of, user);
Ok(0)
}

    /// The person's own feed of the profile
    pub fn mine(
        of: &Read<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<Option<Feed>, StoreError> {
let _ = (of, profile, user);
Ok(None)
}

    /// Every feed of the profile, with whose it is, in the order they were made: for its owners
    pub fn of_profile(
        of: &Read<'_>,
        profile: ProfileId,
    ) -> Result<Vec<Result<Theirs, Unsound>>, StoreError> {
let _ = (of, profile);
Ok(Vec::new())
}

    /// Whose the profile's feed of that number is
    pub fn owner_of(
        of: &Read<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<UserId>, StoreError> {
let _ = (of, profile, id);
Ok(None)
}

    /// Makes the person's feed of the profile and returns its number. `Constraint` where they have one
    pub fn make(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        new: &New<'_>,
    ) -> Result<i64, StoreError> {
let _ = (into, profile, user, new);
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
let _ = (into, profile, user, hash, now, internet);
Ok(false)
}

    /// Changes what is given of the person's feed, and says whether they have one
    pub fn change(
        into: &Write<'_>,
        profile: ProfileId,
        user: UserId,
        changes: &Changes<'_>,
    ) -> Result<bool, StoreError> {
let _ = (into, profile, user, changes);
Ok(false)
}

    /// Notes that the feed was fetched, unless that was noted less than [`FETCH_NOTE`] seconds ago; says whether it did
    pub fn fetched(
        into: &Write<'_>,
        profile: ProfileId,
        id: i64,
        now: i64,
    ) -> Result<bool, StoreError> {
let _ = (into, profile, id, now);
Ok(false)
}

    /// Removes the profile's feed of that number, and says whose it was
    pub fn remove(
        from: &Write<'_>,
        profile: ProfileId,
        id: i64,
    ) -> Result<Option<Whose>, StoreError> {
let _ = (from, profile, id);
Ok(None)
}

    /// Removes the person's own feed of the profile, and says whether they had one
    pub fn remove_own(
        from: &Write<'_>,
        profile: ProfileId,
        user: UserId,
    ) -> Result<bool, StoreError> {
let _ = (from, profile, user);
Ok(false)
}
}
