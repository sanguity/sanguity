//! Accounts, sign-ins and sharing: each person's rows kept to that person, secrets in no error, and a second sign-in
//! step that is damaged never taken for none

mod kit;

use std::fs;

use kit::*;
use rusqlite::types::Value as Cell;
use rusqlite::{Connection, params};
use store::error::StoreError;
use store::rows::people::{
    Role, SecondStep, Secret, Totp, calendar_feeds, devices, has_second_step, is_admin,
    memberships, oidc_identities, own_failures, own_feeds, passkeys, profiles, recovery_codes,
    role_of, sessions, share_links, uids_of, users,
};
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::{Read, Write};

fn totp(text: &str) -> Totp {
    Totp(Secret::new(text))
}

fn new_user<'g>(username: &'g str, secret: Option<&'g Totp>) -> users::New<'g> {
    users::New {
        username,
        pw_hash: "pbkdf2$made-up",
        is_admin: false,
        disabled: false,
        must_change_pw: true,
        created: 5,
        totp_secret: secret,
        totp_pending: secret,
        totp_last_step: 0,
        pw_short: 0,
        webauthn_handle: Some("handle"),
        temp_pw_expires: None,
        totp_fails: 0,
    }
}

/// One of each of a person's rows for `user`, and a membership, share link and feed of theirs on `profile`. The hashes
/// are `name`'s
fn one_of_each(w: &Write<'_>, user: i64, profile: i64, name: &str) -> Result<(), StoreError> {
    let hash = |of: &str| format!("{of}-{name}");
    memberships::insert(
        w,
        ProfileId(profile),
        &memberships::New {
            user_id: user,
            role: Role::Editor,
        },
    )?;
    sessions::insert(
        w,
        UserId(user),
        &sessions::New {
            token_hash: &hash("session"),
            created: 1,
            last_seen: 2,
            expires: 3,
            ip: Some("192.0.2.1"),
            agent: None,
            verified_at: None,
            idp_mfa: false,
            stepped_at: Some(4),
            device_hash: Some(&hash("device")),
        },
    )?;
    devices::insert(
        w,
        UserId(user),
        &devices::New {
            token_hash: &hash("device"),
            created: 1,
            last_seen: 2,
        },
    )?;
    passkeys::insert(
        w,
        UserId(user),
        &passkeys::New {
            id: None,
            credential_id: &hash("credential"),
            public_key: &[1, 2, 3],
            sign_count: 4,
            rp_id: "example.test",
            name: "key",
            transports: None,
            created: 1,
            last_used: None,
        },
    )?;
    recovery_codes::insert(
        w,
        UserId(user),
        &recovery_codes::New {
            code_hash: &hash("code"),
            used_at: None,
        },
    )?;
    own_failures::add(w, Some(UserId(user)), 9, Some("192.0.2.1"), Some("code"))?;
    oidc_identities::insert(
        w,
        UserId(user),
        &oidc_identities::New {
            id: None,
            issuer: "https://id.example.test",
            subject: name,
            name: Some(&"Róbin".to_owned()),
            created: 1,
            last_used: None,
            linked_by: None,
        },
    )?;
    let scope = Kept(pycompat::json::Value::Null);
    share_links::insert(
        w,
        ProfileId(profile),
        &share_links::New {
            id: None,
            created_by: Some(user),
            created_name: name,
            token_hash: &hash("link"),
            label: None,
            scope: &scope,
            created: 1,
            expires: 2,
            revoked: None,
            revoked_name: None,
            views: 0,
            last_viewed: None,
            internet: false,
        },
    )?;
    calendar_feeds::insert(
        w,
        ProfileId(profile),
        &calendar_feeds::New {
            id: None,
            user_id: user,
            token_hash: &hash("feed"),
            details: "minimal",
            labs: 1,
            tz: None,
            created: 1,
            rotated: None,
            last_fetched: None,
            meds: 1,
            internet: false,
        },
    )?;
    Ok(())
}

/// How many there are of each of `user`'s own tables, then of `profile`'s
fn counts(r: &Read<'_>, user: i64, profile: i64) -> Result<[usize; 8], StoreError> {
    Ok([
        sessions::of_user(r, UserId(user))?.count(),
        devices::of_user(r, UserId(user))?.count(),
        passkeys::of_user(r, UserId(user))?.count(),
        recovery_codes::of_user(r, UserId(user))?.count(),
        oidc_identities::of_user(r, UserId(user))?.count(),
        memberships::of_profile(r, ProfileId(profile))?.count(),
        share_links::of_profile(r, ProfileId(profile))?.count(),
        calendar_feeds::of_profile(r, ProfileId(profile))?.count(),
    ])
}

#[test]
fn a_secret_is_compared_whole() {
    let secret = Secret::new("abc");
    assert!(secret.matches("abc"));
    // an empty hash is nobody's: nothing matches it, and it matches nothing
    assert!(!Secret::new("").matches(""));
    for other in ["", "ab", "abd", "abcd", "ABC"] {
        assert!(!secret.matches(other), "{other}");
    }
    assert!(secret == Secret::new("abc"));
    assert!(secret != Secret::new("abd"));
    assert_eq!(secret.expose(), "abc");
}

#[test]
fn an_account_gives_back_what_was_put_in() -> Done {
    let (_, store, db) = new_store("account")?;
    let secret = totp("MADEUPSECRET");
    let id = write(&store, |w| users::insert(w, &new_user("w", Some(&secret))))?;
    read(&store, |r| {
        let user = users::get(r, id)?.expect("the account");
        assert_eq!(user.username, "w");
        assert_eq!(user.pw_hash.expose(), "pbkdf2$made-up");
        assert!(matches!(user.totp_secret, SecondStep::On(_)));
        let SecondStep::On(sealed) = &user.totp_secret else {
            panic!("on");
        };
        assert!(r.open(sealed).is_ok_and(|t| t.0.matches("MADEUPSECRET")));
        let pending = user.totp_pending.as_ref().expect("pending");
        assert!(r.open(pending).is_ok_and(|t| t.0.matches("MADEUPSECRET")));
        let handle = user.webauthn_handle.expect("a handle");
        assert!(handle.matches("handle"));
        assert_eq!((user.must_change_pw, user.is_admin), (true, false));
        assert_eq!(users::all(r)?.count(), 3);
        Ok(())
    })?;
    assert_eq!(opened(&db, "users", "totp_secret", id.0)?, "MADEUPSECRET");
    // taken away, the column holds nothing
    write(&store, |w| {
        assert!(users::end_second_step(w, id)?);
        Ok(())
    })?;
    assert_eq!(stored(&db, "users", "totp_secret", id.0)?, Cell::Null);
    read(&store, |r| {
        let user = users::get(r, id)?.expect("the account");
        assert!(matches!(user.totp_secret, SecondStep::Off));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_damaged_second_step_is_unread_and_never_none() -> Done {
    let (_, store, db) = new_store("second")?;
    for (value, is) in spoilt() {
        set(&db, "users", "totp_secret", 1, value.clone())?;
        read(&store, |r| {
            let user = users::get(r, UserId(1))?.expect("the account");
            let SecondStep::On(sealed) = &user.totp_secret else {
                panic!("{value:?} is taken for none");
            };
            match r.open(sealed) {
                Err(why) => assert!(is(&why), "{value:?}: {why:?}"),
                Ok(_) => panic!("{value:?} was taken"),
            }
            assert!(has_second_step(r, UserId(1))?, "{value:?}");
            Ok(())
        })?;
        // another column changed leaves it as it is
        write(&store, |w| {
            assert!(users::update(w, UserId(1), &[users::Change::PwShort(1)])?);
            Ok(())
        })?;
        assert_eq!(stored(&db, "users", "totp_secret", 1)?, value);
    }
    Ok(())
}

#[test]
fn a_persons_rows_are_that_persons_alone() -> Done {
    let (_, store, _db) = new_store("own")?;
    write(&store, |w| {
        one_of_each(w, 1, 1, "u")?;
        assert_eq!(counts(w, 2, 2)?, [0; 8]);
        // by number, or by hash, as someone else's
        assert!(sessions::get(w, UserId(2), 1)?.is_none());
        assert!(!sessions::update(
            w,
            UserId(2),
            1,
            &[sessions::Change::Expires(99)]
        )?);
        assert!(!sessions::delete(w, UserId(2), 1)?);
        assert!(devices::get(w, UserId(2), "device-u")?.is_none());
        assert!(!devices::delete(w, UserId(2), "device-u")?);
        assert!(!passkeys::delete(w, UserId(2), 1)?);
        assert!(!recovery_codes::spend(w, UserId(2), "code-u", 1)?);
        assert!(!recovery_codes::delete(w, UserId(2), "code-u")?);
        assert!(!oidc_identities::delete(w, UserId(2), 1)?);
        let owner = [memberships::Change::Role(Role::Owner)];
        assert!(!memberships::update(w, ProfileId(2), 1, &owner)?);
        assert!(!memberships::delete(w, ProfileId(2), 1)?);
        assert!(!share_links::delete(w, ProfileId(2), 1)?);
        assert!(!calendar_feeds::delete(w, ProfileId(2), 1)?);
        assert_eq!(counts(w, 1, 1)?, [1; 8]);
        let session = sessions::get(w, UserId(1), 1)?.expect("its own");
        assert_eq!(session.expires, 3);
        assert!(session.token_hash.matches("session-u"));
        let passkey = passkeys::get(w, UserId(1), 1)?.expect("its own");
        assert_eq!(passkey.public_key, [1, 2, 3]);
        let code = recovery_codes::get(w, UserId(1), "code-u")?.expect("its own");
        assert_eq!(code.used_at, None);
        let role = memberships::get(w, ProfileId(1), 1)?.expect("its own").role;
        assert_eq!(role, Role::Editor);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn the_profiles_of_an_account_are_named_by_their_settings_names() -> Done {
    let (_, store, db) = new_store("uids_of")?;
    db.execute_batch(
        "DELETE FROM memberships; DELETE FROM profiles;
         INSERT INTO profiles(id, name, created, uid) VALUES(1, 'a', 0, 'ua'), (2, 'b', 0, 'ub'), (3, 'c', 0, 'uc');
         UPDATE profiles SET uid = NULL WHERE id = 3;
         INSERT INTO memberships(user_id, profile_id, role) VALUES(1, 2, 'viewer'), (1, 3, 'owner'), (2, 1, 'owner');",
    )?;
    store.read(|r| {
        assert_eq!(uids_of(r, Some(UserId(1)))?, ["ub"]);
        assert!(uids_of(r, Some(UserId(9)))?.is_empty());
        assert_eq!(uids_of(r, None)?, ["ua", "ub"]);
        Ok::<_, StoreError>(())
    })?;
    Ok(())
}

#[test]
fn a_role_is_the_named_accounts_on_the_named_profile() -> Done {
    let (_, store, _db) = new_store("role_of")?;
    write(&store, |w| {
        for (user, profile, role) in [(2, 1, Role::Viewer), (1, 2, Role::Owner)] {
            let new = memberships::New {
                user_id: user,
                role,
            };
            memberships::insert(w, ProfileId(profile), &new)?;
        }
        Ok(())
    })?;
    read(&store, |r| {
        let found = |user, profile| role_of(r, UserId(user), ProfileId(profile));
        assert_eq!(found(2, 1)?, Some(Role::Viewer));
        assert_eq!(found(1, 2)?, Some(Role::Owner));
        assert_eq!(found(1, 1)?, None);
        assert_eq!(found(2, 2)?, None);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn an_insert_gives_back_the_key_the_row_has() -> Done {
    let (_, store, _db) = new_store("given_keys")?;
    write(&store, |w| {
        // a key the database counts, and one given
        let first = users::insert(w, &new_user("first", None))?;
        let second = users::insert(w, &new_user("second", None))?;
        assert_eq!(second.0, first.0 + 1);
        // a key that is one of two the row is found by, and no number the database counts
        let new = memberships::New {
            user_id: second.0,
            role: Role::Viewer,
        };
        assert_eq!(memberships::insert(w, ProfileId(1), &new)?, second.0);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_role_that_is_none_of_the_three_is_not_read() -> Done {
    let (_, store, db) = new_store("role")?;
    write(&store, |w| {
        for (user, role) in [(1, Role::Owner), (2, Role::Viewer)] {
            let new = memberships::New {
                user_id: user,
                role,
            };
            memberships::insert(w, ProfileId(1), &new)?;
        }
        Ok(())
    })?;
    read(&store, |r| {
        let roles = memberships::of_profile(r, ProfileId(1))?.map(|row| row.map(|row| row.role));
        let roles = roles.collect::<Result<Vec<_>, _>>()?;
        assert_eq!(roles, [Role::Owner, Role::Viewer]);
        Ok(())
    })?;
    db.execute_batch(
        "PRAGMA ignore_check_constraints = ON; UPDATE memberships SET role = 'Viewer' WHERE user_id = 2",
    )?;
    let other = read(&store, |r| memberships::get(r, ProfileId(1), 2).map(drop));
    let (table, column) = ("memberships", "role");
    assert_eq!(other, Err(StoreError::Body { table, column }));
    db.execute_batch(
        "PRAGMA ignore_check_constraints = ON; UPDATE memberships SET role = 'admin' WHERE user_id = 1",
    )?;
    read(&store, |r| {
        let found = memberships::get(r, ProfileId(1), 1).map(drop);
        let (table, column) = ("memberships", "role");
        assert_eq!(found, Err(StoreError::Body { table, column }));
        // never taken for no member
        let role = role_of(r, UserId(1), ProfileId(1));
        assert_eq!(role, Err(StoreError::Body { table, column }));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_hash_is_in_no_error() -> Done {
    let (_, store, db) = new_store("errors")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    db.execute_batch("UPDATE sessions SET token_hash = x'73656372657421'")?;
    read(&store, |r| {
        let error = sessions::get(r, UserId(1), 1).map(drop).unwrap_err();
        let (table, column) = ("sessions", "token_hash");
        assert_eq!(error, StoreError::Body { table, column });
        assert!(!format!("{error:?}").contains("secret"));
        Ok(())
    })?;
    // a hash that is taken already
    let twice = write(&store, |w| one_of_each(w, 2, 2, "u"));
    let error = twice.unwrap_err();
    assert_eq!(error, StoreError::Constraint);
    assert!(!format!("{error:?}").contains("-u"));
    Ok(())
}

#[test]
fn failures_are_added_counted_and_dropped_by_age() -> Done {
    let (_, store, db) = new_store("failures")?;
    write(&store, |w| {
        for (user, at) in [(Some(1), 8), (Some(2), 9), (None, 10)] {
            let ip = (at == 9).then_some("192.0.2.9");
            own_failures::add(w, user.map(UserId), at, ip, Some("password"))?;
        }
        // after, not at
        assert_eq!(own_failures::count_since(w, 8)?, 2);
        assert_eq!(own_failures::count_since(w, 0)?, 3);
        // before, not at
        assert_eq!(own_failures::prune(w, 9)?, 1);
        assert_eq!(own_failures::count_since(w, 0)?, 2);
        Ok(())
    })?;
    let kept = "SELECT COUNT(*) FROM signin_failures
         WHERE step = 'password' AND (user_id = 2 AND at = 9 AND ip = '192.0.2.9'
             OR user_id IS NULL AND at = 10 AND ip IS NULL)";
    assert_eq!(count(&db, kept)?, 2);
    Ok(())
}

/// A visit item private to account 1, one private to account 2 and one that is shared
fn items(db: &rusqlite::Connection) -> Done {
    db.execute_batch(
        "INSERT INTO visit_prep_items(profile_id, private_to, position, body, created_name, created)
             VALUES(1, 1, 0, 'x', 'u', 0), (1, 2, 1, 'x', 'v', 0), (1, NULL, 2, 'x', 'u', 0);",
    )?;
    Ok(())
}

#[test]
fn deleting_an_account_takes_what_the_schema_says() -> Done {
    let (_, store, db) = new_store("gone_user")?;
    write(&store, |w| {
        one_of_each(w, 1, 1, "u")?;
        one_of_each(w, 2, 1, "v")
    })?;
    items(&db)?;
    write(&store, |w| {
        assert!(users::delete(w, UserId(1))?);
        Ok(())
    })?;
    read(&store, |r| {
        assert_eq!(counts(r, 1, 1)?, [0, 0, 0, 0, 0, 1, 2, 1]);
        assert_eq!(counts(r, 2, 1)?, [1, 1, 1, 1, 1, 1, 2, 1]);
        // the link it made stays, of nobody's making: it is the caller that revokes it (`accounts.end_lost_access`)
        let link = share_links::get(r, ProfileId(1), 1)?.expect("the link");
        assert_eq!(link.created_by, None);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM visit_prep_items")?, 2);
    Ok(())
}

#[test]
fn ending_a_membership_takes_the_members_private_items() -> Done {
    let (_, store, db) = new_store("unshared")?;
    write(&store, |w| {
        one_of_each(w, 1, 1, "u")?;
        one_of_each(w, 2, 1, "v")
    })?;
    items(&db)?;
    write(&store, |w| {
        assert!(memberships::delete(w, ProfileId(1), 1)?);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM visit_prep_items")?, 2);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM sessions")?, 2);
    Ok(())
}

#[test]
fn deleting_a_profile_takes_its_folder_and_no_session() -> Done {
    let (data, store, db) = new_store("gone_profile")?;
    write(&store, |w| {
        one_of_each(w, 1, 1, "u")?;
        one_of_each(w, 2, 2, "v")
    })?;
    for profile in ["1", "2", "7"] {
        let folder = data.join("profiles").join(profile);
        fs::create_dir_all(&folder)?;
        fs::write(folder.join("file"), "x")?;
    }
    // a write that fails puts the folder back
    let failed = write(&store, |w| {
        assert!(profiles::delete(w, ProfileId(1))?);
        Err::<(), _>(StoreError::Full)
    });
    assert_eq!(failed, Err(StoreError::Full));
    assert!(data.join("profiles/1/file").is_file());
    write(&store, |w| {
        assert!(profiles::delete(w, ProfileId(1))?);
        // there is none: no folder of that number is touched
        assert!(!profiles::delete(w, ProfileId(7))?);
        Ok(())
    })?;
    assert!(!data.join("profiles/1").exists());
    assert!(!data.join("profiles/.deleting-1").exists());
    assert!(data.join("profiles/2/file").is_file());
    assert!(data.join("profiles/7/file").is_file());
    read(&store, |r| {
        assert_eq!(counts(r, 1, 1)?, [1, 1, 1, 1, 1, 0, 0, 0]);
        assert_eq!(counts(r, 2, 2)?, [1; 8]);
        assert!(profiles::get(r, ProfileId(1))?.is_none());
        assert_eq!(profiles::all(r)?.count(), 1);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM sessions")?, 2);
    Ok(())
}

#[test]
fn a_profile_gives_back_what_was_put_in() -> Done {
    let (_, store, _db) = new_store("profile")?;
    write(&store, |w| {
        let new = profiles::New {
            name: "c",
            created: 5,
            linked_build: 1,
            build_mtime: Some("1:2"),
            watch_file: None,
            records_rev: 3,
            settings_seeded: 1,
            uid: None,
        };
        let id = profiles::insert(w, &new)?;
        assert!(profiles::update(w, id, &[profiles::Change::Name("d")])?);
        let row = profiles::get(w, id)?.expect("the profile");
        assert_eq!((row.name.as_str(), row.records_rev), ("d", 3));
        assert_eq!(row.build_mtime.as_deref(), Some("1:2"));
        // the trigger made one
        assert!(row.uid.is_some_and(|uid| uid.len() == 32));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_profile_and_an_admin_are_asked_by_their_own_columns() -> Done {
    let (_, store, db) = new_store("asked_by_their_own_columns")?;
    db.execute_batch(
        "UPDATE users SET is_admin = 1 WHERE id IN (1, 2);
         UPDATE users SET disabled = 1 WHERE id = 2;
         UPDATE users SET created = 'x', totp_fails = 'x' WHERE id = 1;
         UPDATE profiles SET records_rev = 7, created = 'x' WHERE id = 1;
         UPDATE profiles SET records_rev = 'x' WHERE id = 2;",
    )?;
    read(&store, |r| {
        assert!(is_admin(r, UserId(1))?);
        // disabled, and no such account
        assert!(!is_admin(r, UserId(2))?);
        assert!(!is_admin(r, UserId(9))?);
        assert!(profiles::is_there(r, ProfileId(1))?);
        assert!(profiles::is_there(r, ProfileId(2))?);
        assert!(!profiles::is_there(r, ProfileId(9))?);
        assert_eq!(profiles::records_rev(r, ProfileId(1))?, Some(7));
        assert_eq!(profiles::records_rev(r, ProfileId(9))?, None);
        let (table, column) = ("profiles", "records_rev");
        let damaged = profiles::records_rev(r, ProfileId(2));
        assert_eq!(damaged, Err(StoreError::Body { table, column }));
        Ok(())
    })?;
    db.execute_batch("UPDATE users SET is_admin = 0 WHERE id = 1")?;
    read(&store, |r| {
        assert!(!is_admin(r, UserId(1))?);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn read_then_written_is_the_same_text() -> Done {
    let (_, store, db) = new_store("recorded")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    // reads `column` of the row numbered 1 and writes what it holds to a row, whose number is returned: the row itself,
    // or a new one where the column has no change
    let written_again = |w: &Write<'_>, column: &str| -> Result<i64, StoreError> {
        let user = || users::get(w, UserId(1)).map(|row| row.expect("the row"));
        let link = || share_links::get(w, ProfileId(1), 1).map(|row| row.expect("the row"));
        match column {
            "totp_secret" => {
                let SecondStep::On(sealed) = user()?.totp_secret else {
                    panic!("on");
                };
                let inside = w.open(&sealed).expect("opens");
                let name = format!("again-{}", users::all(w)?.count());
                Ok(users::insert(w, &new_user(&name, Some(&inside)))?.0)
            }
            "totp_pending" => {
                let inside = w.open(&user()?.totp_pending.expect("s")).expect("opens");
                let change = users::Change::TotpPending(Some(&inside));
                users::update(w, UserId(1), &[change])?;
                Ok(1)
            }
            "name" => {
                let row = oidc_identities::get(w, UserId(1), 1)?.expect("the row");
                let inside = w.open(&row.name.expect("s")).expect("opens");
                let change = oidc_identities::Change::Name(Some(&inside));
                oidc_identities::update(w, UserId(1), 1, &[change])?;
                Ok(1)
            }
            _ => {
                let row = link()?;
                let label = row.label.map(|label| w.open(&label).expect("opens"));
                let scope = w.open(&row.scope).expect("opens");
                let hash = format!(
                    "again-{}",
                    share_links::of_profile(w, ProfileId(1))?.count()
                );
                let new = share_links::New {
                    id: None,
                    created_by: Some(1),
                    created_name: "u",
                    token_hash: &hash,
                    label: label.as_ref(),
                    scope: &scope,
                    created: 1,
                    expires: 2,
                    revoked: None,
                    revoked_name: None,
                    views: 0,
                    last_viewed: None,
                    internet: false,
                };
                share_links::insert(w, ProfileId(1), &new)
            }
        }
    };
    for (table, column) in [
        ("users", "totp_secret"),
        ("users", "totp_pending"),
        ("oidc_identities", "name"),
        ("share_links", "label"),
        ("share_links", "scope"),
    ] {
        for (was, text) in recorded(&format!("{table}.{column}"))? {
            set(&db, table, column, 1, Cell::Text(was.clone()))?;
            let made = write(&store, |w| written_again(w, column))?;
            assert_eq!(opened(&db, table, column, made)?, text, "{table}.{column}");
            assert_ne!(stored(&db, table, column, made)?, Cell::Text(was));
        }
    }
    Ok(())
}

/// Every row 0.4.2 left in these tables is read, and every sealed value of them opened
#[test]
fn the_recorded_database_is_read() -> Done {
    let (store, db) = recorded_store("people_full")?;
    let ring = keys()?;
    let mut found = [0_i64; 9];
    read(&store, |r| {
        for user in users::all(r)? {
            let user = user?;
            if let SecondStep::On(sealed) = &user.totp_secret {
                assert!(sealed.open(&ring).is_ok());
            }
            if let Some(pending) = &user.totp_pending {
                assert!(r.open(pending).is_ok());
            }
            macro_rules! each {
                ($at:literal, $table:ident, $whose:expr) => {
                    for row in $table::of_user(r, $whose)? {
                        row?;
                        found[$at] += 1;
                    }
                };
            }
            each!(0, sessions, UserId(user.id));
            each!(1, devices, UserId(user.id));
            each!(2, passkeys, UserId(user.id));
            each!(3, recovery_codes, UserId(user.id));
            for row in oidc_identities::of_user(r, UserId(user.id))? {
                assert!(r.open(&row?.name.expect("a name")).is_ok());
                found[5] += 1;
            }
        }
        found[4] = own_failures::count_since(r, 0)?;
        for profile in profiles::all(r)? {
            let profile = profile?.id;
            for row in memberships::of_profile(r, ProfileId(profile))? {
                row?;
                found[6] += 1;
            }
            for row in share_links::of_profile(r, ProfileId(profile))? {
                let row = row?;
                assert!(r.open(&row.scope).is_ok());
                if let Some(label) = &row.label {
                    assert!(r.open(label).is_ok());
                }
                found[7] += 1;
            }
            for row in calendar_feeds::of_profile(r, ProfileId(profile))? {
                row?;
                found[8] += 1;
            }
        }
        Ok(())
    })?;
    let tables = [
        "sessions",
        "devices",
        "passkeys",
        "recovery_codes",
        "signin_failures",
        "oidc_identities",
        "memberships",
        "share_links",
        "calendar_feeds",
    ];
    for (table, found) in tables.into_iter().zip(found) {
        let there = count(&db, &format!("SELECT COUNT(*) FROM {table}"))?;
        assert!(there > 0 && there == found, "{table}: {there} {found}");
    }
    Ok(())
}

#[test]
fn a_passkey_is_a_second_step_whatever_it_holds() -> Done {
    let (_, store, db) = new_store("passkey_step")?;
    let step = |user| read(&store, |r| has_second_step(r, UserId(user)));
    assert!(!step(1)? && !step(2)? && !step(9)?);
    db.execute_batch(
        "INSERT INTO passkeys(user_id, credential_id, public_key, sign_count, rp_id, name, created)
             VALUES(2, 'c', 'no bytes', 'x', 'r', 'n', 'x')",
    )?;
    assert!(!step(1)?);
    assert!(step(2)?);
    Ok(())
}

#[test]
fn a_code_is_used_once() -> Done {
    let (_, store, db) = new_store("once")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    write(&store, |w| {
        assert!(!recovery_codes::spend(w, UserId(1), "code-v", 3)?);
        assert!(recovery_codes::spend(w, UserId(1), "code-u", 3)?);
        assert!(!recovery_codes::spend(w, UserId(1), "code-u", 4)?);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT used_at FROM recovery_codes")?, 3);
    Ok(())
}

#[test]
fn a_step_of_the_authenticator_is_taken_once_and_only_forwards() -> Done {
    let (_, store, db) = new_store("steps")?;
    db.execute_batch("UPDATE users SET totp_fails = 3")?;
    let step = |user, at| write(&store, |w| users::step(w, UserId(user), at));
    assert!(step(1, 50)?);
    let fails = "SELECT totp_fails FROM users WHERE id = 1";
    assert_eq!(count(&db, fails)?, 0);
    db.execute_batch("UPDATE users SET totp_fails = 2")?;
    for no in [50, 49, 0] {
        assert!(!step(1, no)?, "{no}");
    }
    assert!(!step(9, 60)?);
    assert_eq!(count(&db, fails)?, 2);
    assert_eq!(count(&db, "SELECT SUM(totp_last_step) FROM users")?, 50);
    assert!(step(1, 51)?);
    Ok(())
}

#[test]
fn a_members_own_feed_is_found_by_both_numbers() -> Done {
    let (_, store, db) = new_store("feeds")?;
    write(&store, |w| {
        one_of_each(w, 1, 1, "u")?;
        one_of_each(w, 2, 1, "v")
    })?;
    let token = |user| {
        read(&store, |r| {
            let row = own_feeds::get(r, ProfileId(1), UserId(user))?.expect("the feed");
            assert_eq!(row.user_id, user);
            Ok(row.token_hash.matches("feed-u"))
        })
    };
    assert!(token(1)? && !token(2)?);
    write(&store, |w| {
        assert!(own_feeds::get(w, ProfileId(2), UserId(1))?.is_none());
        let changes = [own_feeds::Change::Details("full")];
        assert!(!own_feeds::change(w, ProfileId(2), UserId(2), &changes)?);
        assert!(own_feeds::change(w, ProfileId(1), UserId(2), &changes)?);
        assert!(!own_feeds::remove(w, ProfileId(2), UserId(2))?);
        assert!(own_feeds::remove(w, ProfileId(1), UserId(2))?);
        assert!(!own_feeds::remove(w, ProfileId(1), UserId(2))?);
        Ok(())
    })?;
    let left = "SELECT COUNT(*) FROM calendar_feeds WHERE user_id = 1 AND details = 'minimal'";
    assert_eq!(count(&db, left)?, 1);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM calendar_feeds")?, 1);
    Ok(())
}

#[test]
fn a_link_that_is_revoked_stays_revoked() -> Done {
    let (_, store, _db) = new_store("revoked")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    write(&store, |w| {
        assert!(!share_links::revoke(w, ProfileId(2), 1, 5, Some("v"))?);
        assert!(share_links::revoke(w, ProfileId(1), 1, 5, Some("u"))?);
        assert!(!share_links::revoke(w, ProfileId(1), 1, 6, None)?);
        let seen = [
            share_links::Change::Views(3),
            share_links::Change::LastViewed(Some(7)),
        ];
        assert!(share_links::update(w, ProfileId(1), 1, &seen)?);
        let link = share_links::get(w, ProfileId(1), 1)?.expect("the link");
        assert_eq!((link.views, link.last_viewed), (3, Some(7)));
        let link = share_links::get(w, ProfileId(1), 1)?.expect("the link");
        assert_eq!(
            (link.revoked, link.revoked_name.as_deref()),
            (Some(5), Some("u"))
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_flag_is_nought_or_one() -> Done {
    let (_, store, db) = new_store("flags")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    let refused = |table: &'static str, column: &'static str| -> Done {
        let was = stored(&db, table, column, 1)?;
        for value in [
            Cell::Integer(2),
            Cell::Integer(-1),
            Cell::Text("x".to_owned()),
        ] {
            set(&db, table, column, 1, value.clone())?;
            let found = read(&store, |r| match table {
                "users" => users::get(r, UserId(1)).map(drop),
                "sessions" => sessions::get(r, UserId(1), 1).map(drop),
                "share_links" => share_links::get(r, ProfileId(1), 1).map(drop),
                _ => calendar_feeds::get(r, ProfileId(1), 1).map(drop),
            });
            assert_eq!(found, Err(StoreError::Body { table, column }), "{value:?}");
        }
        set(&db, table, column, 1, was)
    };
    refused("users", "is_admin")?;
    refused("users", "disabled")?;
    refused("users", "must_change_pw")?;
    refused("sessions", "idp_mfa")?;
    refused("share_links", "internet")?;
    refused("calendar_feeds", "internet")?;
    Ok(())
}

#[test]
fn every_hash_is_compared_as_a_secret_and_no_key_takes_text_for_bytes() -> Done {
    let (_, store, db) = new_store("compared")?;
    write(&store, |w| one_of_each(w, 1, 1, "u"))?;
    read(&store, |r| {
        let session = sessions::get(r, UserId(1), 1)?.expect("the session");
        assert!(session.device_hash.is_some_and(|d| d.matches("device-u")));
        let link = share_links::get(r, ProfileId(1), 1)?.expect("the link");
        assert!(link.token_hash.matches("link-u"));
        let feed = calendar_feeds::get(r, ProfileId(1), 1)?.expect("the feed");
        assert!(feed.token_hash.matches("feed-u"));
        Ok(())
    })?;
    db.execute_batch("UPDATE passkeys SET public_key = 'text'")?;
    let found = read(&store, |r| passkeys::get(r, UserId(1), 1).map(drop));
    let (table, column) = ("passkeys", "public_key");
    assert_eq!(found, Err(StoreError::Body { table, column }));
    Ok(())
}

// deleting, also in a damaged database

/// Rows of every kind of profile `n` and account `n`
fn rows_of(db: &Connection, n: i64) -> Done {
    db.execute_batch(&format!(
        "UPDATE profiles SET uid = 'u{n}' WHERE id = {n};
         INSERT INTO imports(id, profile_id, at, origin, format) VALUES({n}, {n}, 0, 'o', 'f');
         INSERT INTO events(profile_id, import_id, body) VALUES({n}, {n}, 'b');
         INSERT INTO documents(id, profile_id, import_id, path, ext, sha)
             VALUES('d{n}', {n}, {n}, 'p', 'e', 's');
         INSERT INTO document_text(doc_id, state, tries, at) VALUES('d{n}', 's', 0, 0);
         INSERT INTO sync_changes(import_id, meta_import, previous) VALUES({n}, {n}, 'p');
         INSERT INTO sync_removed(import_id, home_import, what, row) VALUES({n}, {n}, 'event', '{{}}');
         INSERT INTO uploads(id, profile_id, created, state, files, bytes) VALUES({n}, {n}, 0, 'ready', 1, 1);
         INSERT INTO upload_files(upload_id, name, file, path, bytes) VALUES({n}, 'n', 'f', 'p', 1);
         INSERT INTO outside_contacts(profile_id, purpose, host, first, last, count) VALUES({n}, 'p', 'h', 0, 0, 1);
         INSERT INTO sessions(token_hash, user_id, created, last_seen, expires) VALUES('t{n}', {n}, 0, 0, 0);
         INSERT INTO memberships(user_id, profile_id, role) VALUES({n}, {n}, 'owner');
         INSERT INTO notify_optins(user_id, profile_id, kind, created) VALUES({n}, {n}, 'results', 0);
         INSERT INTO visit_prep_items(profile_id, private_to, position, body, created_name, created)
             VALUES({n}, {n}, 0, 'x', 'u', 0);
         INSERT INTO visit_prep_items(profile_id, private_to, position, body, created_name, created)
             VALUES(3 - {n}, {n}, 1, 'x', 'u', 0);
         INSERT INTO settings(profile_id, key, value, changed) VALUES({n}, 'k', 'v', 0);
         INSERT INTO settings(user_id, key, value, changed) VALUES({n}, 'k', 'v', 0);
         INSERT INTO activity(at, profile_id, actor_id, actor, action) VALUES(0, {n}, {n}, 'u', 'a');"
    ))?;
    Ok(())
}

/// The tables with a row of one profile, and how each says whose
const PROFILES: &[(&str, &str)] = &[
    ("imports", "profile_id = ?1"),
    ("events", "profile_id = ?1"),
    ("documents", "profile_id = ?1"),
    ("document_text", "doc_id = 'd' || ?1"),
    ("sync_changes", "import_id = ?1"),
    ("sync_removed", "import_id = ?1"),
    ("uploads", "profile_id = ?1"),
    ("upload_files", "upload_id = ?1"),
    ("outside_contacts", "profile_id = ?1"),
    ("memberships", "profile_id = ?1"),
    ("notify_optins", "profile_id = ?1"),
    ("visit_prep_items", "profile_id = ?1"),
    ("settings", "profile_id = ?1"),
    ("activity", "profile_id = ?1"),
    ("profiles", "id = ?1"),
];

const ACCOUNTS: &[(&str, &str)] = &[
    ("sessions", "user_id = ?1"),
    ("memberships", "user_id = ?1"),
    ("notify_optins", "user_id = ?1"),
    ("visit_prep_items", "private_to = ?1"),
    ("settings", "user_id = ?1"),
    ("users", "id = ?1"),
];

/// How many rows each table has, read from the table itself
fn left(db: &Connection, tables: &[(&str, &str)], n: i64) -> Made<Vec<i64>> {
    let mut found = Vec::new();
    for (table, whose) in tables {
        let sql = format!("SELECT COUNT(*) FROM {table} NOT INDEXED WHERE {whose}");
        found.push(db.query_row(&sql, [n], |row| row.get(0))?);
    }
    Ok(found)
}

/// Writes rows while `index` is taken for one over no row, so that it lacks them once it is as it was
fn lacking(db: &Connection, index: &str, rows: impl FnOnce() -> Done) -> Done {
    let was: String = db.query_row(
        "SELECT sql FROM sqlite_schema WHERE name = ?1",
        [index],
        |row| row.get(0),
    )?;
    let version: i64 = db.query_row("PRAGMA schema_version", [], |row| row.get(0))?;
    let taken = |sql: &str, version: i64| -> Done {
        db.execute_batch("PRAGMA writable_schema = ON")?;
        db.execute(
            "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2",
            [sql, index],
        )?;
        db.execute_batch(&format!(
            "PRAGMA schema_version = {version}; PRAGMA writable_schema = RESET"
        ))?;
        Ok(())
    };
    taken(&format!("{was} WHERE 0"), version + 1)?;
    rows()?;
    taken(&was, version + 2)?;
    let sound: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    assert_ne!(sound, "ok", "{index} lacks nothing");
    Ok(())
}

type Delete = fn(&Write<'_>) -> Result<bool, StoreError>;

const PROFILE: Delete = |w| profiles::delete(w, ProfileId(1));
const ACCOUNT: Delete = |w| users::delete(w, UserId(1));

/// Account or profile 1 is deleted, with `index` damaged where one is given: nothing of its own is left, and all of 2's
/// stays
fn deletes(delete: Delete, tables: &[(&str, &str)], index: Option<&str>) -> Done {
    let name = index.unwrap_or("sound");
    let (data, store, db) = new_store(&format!("delete_{name}_{}", tables.len()))?;
    let both = || {
        rows_of(&db, 1)?;
        rows_of(&db, 2)
    };
    match index {
        Some(index) => lacking(&db, index, both)?,
        None => both()?,
    }
    let folder = data.join("profiles/1");
    fs::create_dir_all(&folder)?;
    fs::write(folder.join("file"), "x")?;
    let before = left(&db, tables, 2)?;
    let found = write(&store, delete);
    assert_eq!(found, Ok(true), "{name}");
    assert_eq!(left(&db, tables, 1)?, vec![0; tables.len()], "{name}");
    assert_eq!(left(&db, tables, 2)?, before, "{name}");
    assert_eq!(write(&store, delete), Ok(false), "{name}");
    Ok(())
}

#[test]
fn a_profile_goes_with_every_row_of_its_own() -> Done {
    deletes(PROFILE, PROFILES, None)
}

#[test]
fn an_account_goes_with_every_row_of_its_own() -> Done {
    deletes(ACCOUNT, ACCOUNTS, None)?;
    let (_, store, db) = new_store("account_kept")?;
    rows_of(&db, 1)?;
    write(&store, ACCOUNT)?;
    // what the schema keeps with no account stays
    let kept = "SELECT COUNT(*) FROM activity WHERE actor_id IS NULL AND profile_id = 1";
    assert_eq!(count(&db, kept)?, 1);
    Ok(())
}

#[test]
fn a_profile_goes_though_an_index_lacks_its_row() -> Done {
    for index in [
        // by `profile_id`, through another table, by another owner's column, one with a trigger on it, and the row's own
        "events_profile",
        "outside_contacts_profile",
        "sync_changes_import",
        "sync_removed_import",
        "document_text_state",
        "notify_optins_profile",
        "memberships_profile",
        "profiles_uid",
    ] {
        deletes(PROFILE, PROFILES, Some(index))?;
    }
    Ok(())
}

#[test]
fn an_account_goes_though_an_index_lacks_its_row() -> Done {
    for index in ["sessions_user", "visit_prep_items_private", "settings_user"] {
        deletes(ACCOUNT, ACCOUNTS, Some(index))?;
    }
    Ok(())
}

#[test]
fn where_a_row_stays_nothing_is_removed() -> Done {
    for (delete, table, tables) in [
        (PROFILE, "events", PROFILES),
        (PROFILE, "upload_files", PROFILES),
        (PROFILE, "profiles", PROFILES),
        (ACCOUNT, "sessions", ACCOUNTS),
        (ACCOUNT, "users", ACCOUNTS),
    ] {
        let (data, store, db) = new_store(&format!("stays_{table}"))?;
        rows_of(&db, 1)?;
        db.execute_batch(&format!(
            "CREATE TRIGGER stays BEFORE DELETE ON {table} BEGIN SELECT RAISE(IGNORE); END"
        ))?;
        let folder = data.join("profiles/1");
        fs::create_dir_all(&folder)?;
        fs::write(folder.join("file"), "x")?;
        let before = left(&db, tables, 1)?;
        // also where the caller goes on and saves
        let found = write(&store, |w| Ok(delete(w)));
        assert_eq!(found, Ok(Err(StoreError::Damaged)), "{table}");
        assert_eq!(left(&db, tables, 1)?, before, "{table}");
        assert!(folder.join("file").is_file(), "{table}");
    }
    Ok(())
}

#[test]
fn a_damaged_column_of_the_row_stops_no_deletion() -> Done {
    let (data, store, db) = new_store("damaged_row")?;
    db.execute_batch(
        "UPDATE profiles SET build_mtime = 5, name = x'00', watch_file = x'00' WHERE id = 1;
         UPDATE users SET username = x'00', is_admin = 7 WHERE id = 1",
    )?;
    fs::create_dir_all(data.join("profiles/1"))?;
    assert_eq!(write(&store, PROFILE), Ok(true));
    assert_eq!(write(&store, ACCOUNT), Ok(true));
    assert!(!data.join("profiles/1").exists());
    assert_eq!(count(&db, "SELECT COUNT(*) FROM profiles")?, 1);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM users")?, 1);
    Ok(())
}

/// The tables are read from the schema, whose names are whatever a database brought from elsewhere gives them
#[test]
fn a_table_of_any_name_is_cleared_and_its_name_runs_nothing() -> Done {
    let (_, store, db) = new_store("odd_name")?;
    rows_of(&db, 1)?;
    db.execute_batch(
        r#"CREATE TABLE "made ""up"" lines"(profile_id INTEGER);
           INSERT INTO "made ""up"" lines" VALUES(1), (2);
           CREATE TRIGGER stays BEFORE DELETE ON events BEGIN SELECT RAISE(IGNORE); END"#,
    )?;
    let meta = count(&db, "SELECT COUNT(*) FROM meta")?;
    // one that stays has the indexes of every table made again, by its name
    assert_eq!(write(&store, PROFILE), Err(StoreError::Damaged));
    db.execute_batch("DROP TRIGGER stays")?;
    assert_eq!(write(&store, PROFILE), Ok(true));
    let left = r#"SELECT SUM(profile_id) FROM "made ""up"" lines""#;
    assert_eq!(count(&db, left)?, 2);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM meta")?, meta);
    Ok(())
}

/// The secret waiting to be confirmed, as the app keeps it: with when it was made
fn waiting(w: &Write<'_>, user: i64, secret: &str) -> Result<(), StoreError> {
    let pending = totp(&format!("{secret}@1700000000"));
    let change = users::Change::TotpPending(Some(&pending));
    users::update(w, UserId(user), &[change])?;
    Ok(())
}

/// What account 1's four columns of the second step hold
fn second_step(db: &Connection) -> Made<[Cell; 4]> {
    Ok([
        stored(db, "users", "totp_secret", 1)?,
        stored(db, "users", "totp_pending", 1)?,
        stored(db, "users", "totp_last_step", 1)?,
        stored(db, "users", "totp_fails", 1)?,
    ])
}

#[test]
fn a_second_step_turned_off_is_turned_on_again_from_the_start() -> Done {
    let (_, store, db) = new_store("again")?;
    write(&store, |w| {
        let one = UserId(1);
        waiting(w, 1, "FIRST")?;
        assert!(users::start_second_step(w, one, &totp("FIRST"), 100)?);
        // the server's clock ran far ahead while they signed in
        assert!(users::step(w, one, 9_000_000)?);
        assert!(users::end_second_step(w, one)?);
        waiting(w, 1, "SECOND")?;
        assert!(users::start_second_step(w, one, &totp("SECOND"), 200)?);
        assert!(users::step(w, one, 201)?);
        Ok(())
    })?;
    assert_eq!(opened(&db, "users", "totp_secret", 1)?, "SECOND");
    Ok(())
}

#[test]
fn a_second_step_is_started_only_with_the_secret_that_waits_and_where_there_is_none() -> Done {
    let (_, store, db) = new_store("start")?;
    db.execute_batch("UPDATE users SET totp_fails = 4")?;
    let start = |user, secret: &str| {
        write(&store, |w| {
            users::start_second_step(w, UserId(user), &totp(secret), 50)
        })
    };
    assert!(!start(1, "MADEUP")?, "nothing waits");
    write(&store, |w| waiting(w, 1, "MADEUP"))?;
    let before = second_step(&db)?;
    for (user, secret) in [
        (1, "MADE"),
        (1, "OTHER"),
        (1, ""),
        (2, "MADEUP"),
        (9, "MADEUP"),
    ] {
        assert!(!start(user, secret)?, "{user} {secret}");
    }
    assert_eq!(second_step(&db)?, before);
    assert!(start(1, "MADEUP")?);
    assert_eq!(opened(&db, "users", "totp_secret", 1)?, "MADEUP");
    let [_, pending, last, fails] = second_step(&db)?;
    assert_eq!(
        (pending, last, fails),
        (Cell::Null, Cell::Integer(50), Cell::Integer(0))
    );
    // there is one: it stays
    write(&store, |w| waiting(w, 1, "OTHER"))?;
    let before = second_step(&db)?;
    assert!(!start(1, "OTHER")?);
    assert_eq!(second_step(&db)?, before);
    Ok(())
}

#[test]
fn a_waiting_secret_that_cant_be_read_is_told_and_one_taken_away_needs_no_reading() -> Done {
    let (_, store, db) = new_store("unreadable")?;
    let (table, column) = ("users", "totp_pending");
    for (value, _) in spoilt() {
        set(&db, table, column, 1, value.clone())?;
        let started = write(&store, |w| {
            users::start_second_step(w, UserId(1), &totp("MADEUP"), 50)
        });
        assert_eq!(
            started,
            Err(StoreError::Body { table, column }),
            "{value:?}"
        );
        assert_eq!(stored(&db, "users", "totp_secret", 1)?, Cell::Null);
        set(&db, "users", "totp_secret", 1, value.clone())?;
        db.execute_batch("UPDATE users SET totp_last_step = 'x', totp_fails = x'00'")?;
        assert!(write(&store, |w| users::end_second_step(w, UserId(1)))?);
        assert_eq!(
            second_step(&db)?,
            [Cell::Null, Cell::Null, Cell::Integer(0), Cell::Integer(0)]
        );
    }
    assert!(!write(&store, |w| users::end_second_step(w, UserId(9)))?);
    Ok(())
}

#[test]
fn a_code_is_counted_before_it_is_checked() -> Done {
    let (_, store, db) = new_store("counted")?;
    let tried = |user, most| write(&store, |w| users::code_try(w, UserId(user), most));
    let fails = "SELECT totp_fails FROM users WHERE id = 1";
    assert_eq!(tried(1, 2)?, Some(1));
    assert_eq!(tried(1, 2)?, Some(2));
    assert_eq!(tried(1, 2)?, None);
    assert_eq!(tried(9, 2)?, None);
    assert_eq!(count(&db, fails)?, 2);
    assert!(write(&store, |w| users::code_right(w, UserId(1)))?);
    assert!(!write(&store, |w| users::code_right(w, UserId(9)))?);
    assert_eq!(count(&db, fails)?, 0);
    for value in [
        Cell::Text("x".to_owned()),
        Cell::Blob(vec![0]),
        Cell::Real(0.5),
    ] {
        set(&db, "users", "totp_fails", 1, value.clone())?;
        let (table, column) = ("users", "totp_fails");
        assert_eq!(tried(1, 2), Err(StoreError::Body { table, column }));
        assert_eq!(stored(&db, table, column, 1)?, value);
    }
    Ok(())
}

/// Writes rows while the table is taken to have no `rule`, so that the index SQLite made for it lacks them
fn lacking_key(db: &Connection, table: &str, rule: &str, rows: impl FnOnce() -> Done) -> Done {
    let (index, root): (String, i64) = db.query_row(
        "SELECT name, rootpage FROM sqlite_schema WHERE type = 'index' AND tbl_name = ?1 AND sql IS NULL",
        [table],
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    let was: String = db.query_row(
        "SELECT sql FROM sqlite_schema WHERE name = ?1",
        [table],
        |row| row.get(0),
    )?;
    assert!(was.contains(rule), "{was}");
    let version: i64 = db.query_row("PRAGMA schema_version", [], |row| row.get(0))?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute("DELETE FROM sqlite_schema WHERE name = ?1", [&index])?;
    db.execute(
        "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2",
        [&was.replace(rule, ""), table],
    )?;
    db.execute_batch(&format!(
        "PRAGMA schema_version = {}; PRAGMA writable_schema = RESET",
        version + 1
    ))?;
    rows()?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute(
        "UPDATE sqlite_schema SET sql = ?1 WHERE name = ?2",
        [&was, table],
    )?;
    db.execute(
        "INSERT INTO sqlite_schema(type, name, tbl_name, rootpage) VALUES('index', ?1, ?2, ?3)",
        params![index, table, root],
    )?;
    db.execute_batch(&format!(
        "PRAGMA schema_version = {}; PRAGMA writable_schema = RESET",
        version + 2
    ))?;
    let sound: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    assert_ne!(sound, "ok", "{index} lacks nothing");
    Ok(())
}

#[test]
fn a_row_goes_though_the_index_of_its_key_lacks_it() -> Done {
    for (table, rule, delete, tables) in [
        // a key of two columns, and one value of its own
        (
            "memberships",
            ",\n        PRIMARY KEY(user_id, profile_id)",
            PROFILE,
            PROFILES,
        ),
        ("sessions", " UNIQUE", ACCOUNT, ACCOUNTS),
    ] {
        let (_, store, db) = new_store(&format!("key_{table}"))?;
        lacking_key(&db, table, rule, || {
            rows_of(&db, 1)?;
            rows_of(&db, 2)
        })?;
        let before = left(&db, tables, 2)?;
        assert_eq!(write(&store, delete), Ok(true), "{table}");
        assert_eq!(left(&db, tables, 1)?, vec![0; tables.len()], "{table}");
        assert_eq!(left(&db, tables, 2)?, before, "{table}");
    }
    Ok(())
}

#[test]
fn an_index_that_cant_be_made_again_stops_no_other_of_its_table() -> Done {
    let (_, store, db) = new_store("index_of_table")?;
    // one profile's setting twice over, which the key's index then can't be made of again
    lacking(&db, "settings_key", || {
        db.execute_batch(
            "INSERT INTO settings(profile_id, key, value, changed) VALUES(2, 'k', 'v', 0), (2, 'k', 'w', 0)",
        )?;
        Ok(())
    })?;
    lacking(&db, "settings_profile", || {
        db.execute_batch(
            "INSERT INTO settings(profile_id, key, value, changed) VALUES(1, 'k', 'v', 0)",
        )?;
        Ok(())
    })?;
    assert_eq!(write(&store, PROFILE), Ok(true));
    let settings = "SELECT COUNT(*) FROM settings NOT INDEXED";
    assert_eq!(count(&db, settings)?, 2);
    Ok(())
}

#[test]
fn an_index_that_cant_be_made_again_stops_no_other_table() -> Done {
    let (_, store, db) = new_store("index_of_other")?;
    db.execute_batch("INSERT INTO profiles(id, name, created) VALUES(3, 'c', 0)")?;
    lacking(&db, "profiles_uid", || {
        db.execute_batch("UPDATE profiles SET uid = 'twice' WHERE id IN (2, 3)")?;
        Ok(())
    })?;
    lacking(&db, "events_profile", || rows_of(&db, 1))?;
    assert_eq!(write(&store, PROFILE), Ok(true));
    assert_eq!(left(&db, PROFILES, 1)?, vec![0; PROFILES.len()]);
    Ok(())
}

/// A database brought from elsewhere can have tables of its own: the rows that go through one are those of the column
/// its reference names, and where that column is not there nothing goes
#[test]
fn an_added_table_loses_no_row_of_another_profile() -> Done {
    let (_, store, db) = new_store("added")?;
    db.execute_batch(
        "CREATE TABLE added(number INTEGER PRIMARY KEY, profile_id INTEGER);
         CREATE TABLE under(id INTEGER, of INTEGER REFERENCES added(number) ON DELETE CASCADE);
         INSERT INTO added VALUES(10, 1), (20, 2);
         INSERT INTO under VALUES(10, 10), (10, 20);",
    )?;
    assert_eq!(write(&store, PROFILE), Ok(true));
    assert_eq!(count(&db, "SELECT SUM(of) FROM under")?, 20);
    // a reference that names no column is to the table's key, which here is not `id`
    db.execute_batch(
        "PRAGMA foreign_keys = OFF;
         CREATE TABLE unnamed(id INTEGER, of INTEGER REFERENCES added ON DELETE CASCADE);
         INSERT INTO unnamed VALUES(20, 20);",
    )?;
    let other: Delete = |w| profiles::delete(w, ProfileId(2));
    assert!(write(&store, other).is_err());
    assert_eq!(count(&db, "SELECT COUNT(*) FROM unnamed")?, 1);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM under")?, 1);
    Ok(())
}
