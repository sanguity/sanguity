//! Made-up accounts, profiles and sessions, and the activity lines, through the store

use actions::Desk;
use store::activity::{self, Filter, Line};
use store::error::StoreError;
use store::rows::people::{Role, memberships, profiles, sessions, users};
use store::rows::{ProfileId, UserId};
use store::tx::{Read, Write};

use super::Made;
use super::desk::AT;

pub fn write<T, F>(d: &Desk, f: F) -> Made<T>
where
    F: FnOnce(&Write<'_>) -> Result<T, StoreError>,
{
    Ok(d.store().write(|_| Ok::<_, StoreError>(()), f)?.value)
}

pub fn read<T, F>(d: &Desk, f: F) -> Made<T>
where
    F: FnOnce(&Read<'_>) -> Result<T, StoreError>,
{
    Ok(d.store().read(f)?)
}

pub fn user(d: &Desk, name: &str, admin: bool) -> Made<UserId> {
    write(d, |w| {
        users::insert(
            w,
            &users::New {
                username: name,
                pw_hash: "made-up",
                is_admin: admin,
                disabled: false,
                must_change_pw: false,
                created: AT,
                totp_secret: None,
                totp_pending: None,
                totp_last_step: 0,
                pw_short: 0,
                webauthn_handle: None,
                temp_pw_expires: None,
                totp_fails: 0,
            },
        )
    })
}

pub fn profile(d: &Desk, name: &str) -> Made<ProfileId> {
    write(d, |w| {
        profiles::insert(
            w,
            &profiles::New {
                name,
                created: AT,
                linked_build: 0,
                build_mtime: None,
                watch_file: None,
                records_rev: 3,
                settings_seeded: 1,
                uid: None,
            },
        )
    })
}

pub fn member(d: &Desk, p: ProfileId, user: UserId, role: Role) -> Made<()> {
    write(d, |w| {
        let new = memberships::New {
            user_id: user.0,
            role,
        };
        memberships::insert(w, p, &new)?;
        Ok(())
    })
}

pub fn session(d: &Desk, user: UserId) -> Made<i64> {
    write(d, |w| {
        let new = sessions::New {
            token_hash: "made-up",
            created: AT,
            last_seen: AT,
            expires: AT + 3600,
            ip: None,
            agent: None,
            verified_at: None,
            idp_mfa: false,
            stepped_at: None,
            device_hash: None,
        };
        sessions::insert(w, user, &new)
    })
}

/// A profile's activity lines, or the accounts', newest first
pub fn lines(d: &Desk, p: Option<ProfileId>) -> Made<Vec<Line>> {
    let listed = read(d, |r| match p {
        Some(p) => activity::for_profile(r, p, UserId(0), &Filter::default(), None, 100),
        None => activity::for_accounts(r, None, 100),
    })?;
    let lines: Result<Vec<_>, _> = listed.into_iter().map(|one| one.line).collect();
    Ok(lines?)
}
