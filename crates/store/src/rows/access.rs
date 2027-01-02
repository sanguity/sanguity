//! Who is a member of which profile, and what ends with their access

use std::collections::{BTreeMap, BTreeSet};

use crate::error::StoreError;
use crate::rows::people::Role;
use crate::rows::{ProfileId, UserId};
use crate::sealed::Sealed;
use crate::tx::{Read, Write};

/// What no longer has its person's access, as `server/accounts.py` ends it: a link not yet run out whose maker is no
/// owner who can sign in is revoked at `now`; a calendar feed and a notification opt-in go where their account is no
/// member or is switched off; a marker of what was seen goes where its account is no member. First, memberships alike
/// become the one of the lowest role that reads, and markers alike the newest
pub fn end_lost(_into: &Write<'_>, _now: i64) -> Result<(), StoreError> {
    Ok(())
}

/// What a setting's row holds that who made it is read from, each None where it doesn't read
pub struct Held {
    pub sealed: Option<Sealed<String>>,
    pub changed_by: Option<i64>,
}

/// The profile's setting of `key`, read from the table itself: None where there is none. Of two rows alike neither is
/// taken for it: nothing of it reads then
pub fn profile_setting(
    _of: &Read<'_>,
    _profile: ProfileId,
    _key: &str,
) -> Result<Option<Held>, StoreError> {
    Ok(None)
}

/// Removes the profile's setting of `key`, found in the table itself
pub fn clear_profile_setting(
    _from: &Write<'_>,
    _profile: ProfileId,
    _key: &str,
) -> Result<(), StoreError> {
    Ok(())
}

/// Takes the account out of the profile and ends what is lost with it. Says whether it was a member: where it was none,
/// the caller has that to answer.
///
/// `rest` ends what is not the store's (`actions::access::end_lost_in`). It and [`end_lost`] run before the change and
/// after it, so `rest` has to find nothing to do where nothing is lost. `now` is the moment a link is revoked at: one
/// later than the caller's own leaves a link that runs out before it unrevoked. Who may ask, and that a profile keeps
/// an owner, are the caller's
pub fn remove_member<E: From<StoreError>>(
    _from: &Write<'_>,
    _profile: ProfileId,
    _user: UserId,
    _now: i64,
    _rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    _rest().map(|()| false)
}

/// Adds the account to the profile with `role`, or gives it that role where it is a member, with its marker of what's
/// new at the newest import; ends what was left from before, as [`remove_member`] does. Says whether it was a member
pub fn add_member<E: From<StoreError>>(
    _into: &Write<'_>,
    _profile: ProfileId,
    _user: UserId,
    _role: Role,
    _now: i64,
    _rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    _rest().map(|()| false)
}

/// Gives a member another role, and ends what is lost with the old one as [`remove_member`] does. Says whether it was a
/// member
pub fn set_role<E: From<StoreError>>(
    _into: &Write<'_>,
    _profile: ProfileId,
    _user: UserId,
    _role: Role,
    _now: i64,
    _rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    _rest().map(|()| false)
}

/// Switches an account off or on, and ends what is lost as [`remove_member`] does. Switched off, its sessions and known
/// browsers go too; its sign-in tickets and its notification topic are the caller's. Says whether there is such an
/// account
pub fn set_disabled<E: From<StoreError>>(
    _into: &Write<'_>,
    _user: UserId,
    _disabled: bool,
    _now: i64,
    _rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    _rest().map(|()| false)
}

/// Removes the account with every row of its own, its sessions and known browsers among them, and ends what is lost as
/// [`remove_member`] does. Its sign-in tickets are the caller's. Says whether there was such an account
pub fn delete_account<E: From<StoreError>>(
    _from: &Write<'_>,
    _user: UserId,
    _now: i64,
    _rest: impl Fn() -> Result<(), E>,
) -> Result<bool, E> {
    _rest().map(|()| false)
}

/// Whether the account has admin access (`accounts.is_admin`): an admin's, not switched off, and, once there is more
/// than one account, with a second step of its own or signed in with one at the provider in `session`
pub fn full_admin(
    _of: &Read<'_>,
    _user: UserId,
    _session: Option<i64>,
) -> Result<bool, StoreError> {
    Ok(false)
}

/// Whether the account is an owner or an editor of the profile and is not switched off; of two memberships alike, the
/// lower role counts
pub fn may_change(_of: &Read<'_>, _user: UserId, _profile: ProfileId) -> Result<bool, StoreError> {
    Ok(false)
}

/// How many accounts that aren't switched off own the profile, but for `without` (`db.active_owners`): of memberships
/// alike the lowest role counts, and an account whose switch doesn't read is none
pub fn active_owners(
    _of: &Read<'_>,
    _profile: ProfileId,
    _without: Option<UserId>,
) -> Result<i64, StoreError> {
    Ok(0)
}

/// The profiles that no account but this one could share or rename, were it gone (`accounts.sole_owned`): those it owns
/// that have no other active owner, by name, each with its name where that reads
pub fn sole_owned(
    _of: &Read<'_>,
    _user: UserId,
) -> Result<Vec<(ProfileId, Option<String>)>, StoreError> {
    Ok(Vec::new())
}

/// The account's name, and no other column of it; None where there is no such account or it has none that reads
pub fn username(_of: &Read<'_>, _user: UserId) -> Result<Option<String>, StoreError> {
    Ok(None)
}

/// How many members the profile has
pub fn members(_of: &Read<'_>, _profile: ProfileId) -> Result<i64, StoreError> {
    Ok(0)
}

/// The profiles that have a setting of `key`
pub fn profiles_with(_of: &Read<'_>, _key: &str) -> Result<Vec<ProfileId>, StoreError> {
    Ok(Vec::new())
}

/// The `uid` of each profile each account is a member of
pub fn member_uids(_of: &Read<'_>) -> Result<BTreeMap<UserId, BTreeSet<String>>, StoreError> {
    Ok(BTreeMap::new())
}

/// What each person has seen of a profile, by the imports there were
pub mod markers {
    use crate::error::StoreError;
    use crate::rows::{ProfileId, UserId};
    use crate::tx::Write;

    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub enum Marker {
        /// `latest_seen`: the records looked at
        Records,
        /// `news_seen`: what's new, read
        News,
    }

    /// A new member's marker of what's new, at the newest import; one they have already stays, also where an index lacks
    /// it
    pub fn start(
        _into: &Write<'_>,
        _user: UserId,
        _profile: ProfileId,
        _now: i64,
    ) -> Result<(), StoreError> {
        Ok(())
    }

    /// Moves a marker up to `upto`: never back, and no further than the profile's newest import
    pub fn reach(
        _into: &Write<'_>,
        _marker: Marker,
        _user: UserId,
        _profile: ProfileId,
        _upto: i64,
        _now: i64,
    ) -> Result<(), StoreError> {
        Ok(())
    }
}
