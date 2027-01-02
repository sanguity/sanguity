//! Accounts as signing in reads them, sessions, known browsers, recovery codes, passkeys and a sign-in provider's
//! identities

mod kit;
mod login_table;

use std::sync::Barrier;
use std::thread;

use kit::*;
use rusqlite::types::Value as Cell;
use rusqlite::{Connection, params};
use store::error::StoreError;
use store::open::Store;
use store::rows::UserId;
use store::rows::login::{
    self, Authenticator, TokenHash, accounts, codes, devices, passkeys, sessions,
};
use store::rows::people::own_failures;
use store::rows::people::{self, Secret, Totp, users};
use store::rows::provider::{self, identities};
use store::sealed::Unread;

const U: UserId = UserId(1);
const V: UserId = UserId(2);
const NOW: i64 = 1_800_000_000;
const ISSUER: &str = "https://id.example.com";

#[test]
fn each_step_of_accounts_and_sign_ins_gives_what_0_4_2_gives() -> Done {
    login_table::play()
}

fn body<T>(found: Result<T, StoreError>, table: &'static str, column: &'static str) -> Done {
    match found {
        Err(error) => {
            assert_eq!(error, StoreError::Body { table, column });
            Ok(())
        }
        Ok(_) => Err(format!("{table}.{column} was read").into()),
    }
}

fn added(
    store: &Store,
    user: UserId,
    token: &str,
    now: i64,
    met: sessions::Met,
) -> Made<sessions::Added> {
    let token = TokenHash::of(token);
    let new = sessions::New {
        token: &token,
        user,
        now,
        expires: now + 3600,
        ip: Some("192.0.2.1"),
        agent: "A made-up browser",
        verified_at: Some(now),
        met,
        device: None,
    };
    Ok(write(store, |w| sessions::add(w, &new))?)
}

fn session(store: &Store, user: UserId, token: &str) -> Made<i64> {
    match added(store, user, token, NOW, sessions::Met::Held)? {
        sessions::Added::Made(id) => Ok(id),
        other => Err(format!("no session: {other:?}").into()),
    }
}

/// Gives the account an authenticator with the secret
fn enrol(store: &Store, user: UserId, secret: &str) -> Done {
    let secret = Totp(Secret::new(secret));
    let started = write(store, |w| {
        users::update(w, user, &[users::Change::TotpPending(Some(&secret))])?;
        users::start_second_step(w, user, &secret, 1)
    })?;
    assert!(started);
    Ok(())
}

/// The hash of a made-up recovery code, as one stored before the pepper looks
fn code(of: &str) -> String {
    TokenHash::of(of).expose().to_owned()
}

fn passkey(store: &Store, user: UserId, credential: &str) -> Made<i64> {
    let new = passkeys::New {
        user,
        credential,
        public_key: &[1, 2, 3],
        sign_count: 4,
        rp_id: "records.example.com",
        name: "Laptop",
        transports: "[]",
        created: NOW,
    };
    Ok(write(store, |w| passkeys::add(w, &new))?)
}

fn link(store: &Store, user: UserId, subject: &str) -> Done {
    write(store, |w| {
        identities::link(w, user, ISSUER, subject, Some("Robin Éxample"), None, NOW)
    })?;
    Ok(())
}

/// Both accounts with a session, a passkey, an identity, two codes and a known browser each
fn both(test: &str) -> Made<(Store, Connection)> {
    let (_, store, db) = new_store(test)?;
    for (user, of) in [(U, "u"), (V, "v")] {
        session(&store, user, &format!("session-{of}"))?;
        passkey(&store, user, &format!("credential-{of}"))?;
        link(&store, user, &format!("subject-{of}"))?;
        let hashes = [
            Secret::new(&code(&format!("code-1-{of}"))),
            Secret::new(&code(&format!("code-2-{of}"))),
        ];
        write(&store, |w| {
            codes::replace(w, user, &hashes)?;
            devices::remember(w, &TokenHash::of(of), user, NOW, 0)
        })?;
    }
    Ok((store, db))
}

#[test]
fn a_disabled_account_has_no_session() -> Done {
    let (store, db) = both("login_disabled")?;
    let token = TokenHash::of("session-u");
    let found = read(&store, |r| sessions::by_token(r, &token))?.ok_or("no session")?;
    let id = found.signed.session;
    assert_eq!((found.signed.user, found.signed.name.as_str()), (U, "u"));
    assert!(found.second_factor);
    set(&db, "users", "disabled", 1, Cell::Integer(1))?;
    read(&store, |r| {
        assert!(sessions::by_token(r, &token)?.is_none());
        assert!(sessions::account_of(r, id, U)?.is_none());
        assert!(accounts::hash_of_enabled(r, U)?.is_none());
        assert!(!passkeys::still_there(r, "credential-u", U)?);
        assert!(!identities::still_linked(r, ISSUER, "subject-u", U)?);
        let of: Vec<_> = sessions::of_enabled(r)?.into_iter().flatten().collect();
        assert_eq!(of.len(), 1);
        // the account is still found, so that signing in can say it is disabled
        let account = accounts::by_name(r, "U")?;
        assert!(account.is_some_and(|account| account.disabled));
        assert!(sessions::account_of(r, id + 1, V)?.is_some());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_damaged_second_step_is_not_none() -> Done {
    let (_, store, db) = new_store("login_second")?;
    let state = |user: &str| -> Made<(bool, Option<Unread>, bool)> {
        Ok(read(&store, |r| {
            let account = accounts::by_name(r, user)?.ok_or(StoreError::Damaged)?;
            let why = match accounts::authenticator(r, &account) {
                Authenticator::Unreadable(why) => Some(why),
                Authenticator::Off => None,
                Authenticator::On(_) => return Err(StoreError::Constraint),
            };
            let on = !matches!(account.totp, people::SecondStep::Off);
            Ok((on, why, people::has_second_step(r, account.id)?))
        })?)
    };
    assert_eq!(state("u")?, (false, None, false));
    session(&store, U, "t")?;
    for (value, as_expected) in spoilt() {
        set(&db, "users", "totp_secret", 1, value.clone())?;
        let (on, why, second) = state("u")?;
        assert!(on && second, "{value:?}");
        assert!(why.is_some_and(|why| as_expected(&why)), "{value:?}");
        // a session already held has the account as one with a second factor, where the column holds anything
        let found = read(&store, |r| sessions::by_token(r, &TokenHash::of("t")))?;
        let anything = value != Cell::Text(String::new());
        assert_eq!(found.map(|found| found.second_factor), Some(anything));
    }
    // nothing at all in it is no second factor to a session already held
    set(&db, "users", "totp_secret", 1, Cell::Blob(Vec::new()))?;
    let found = read(&store, |r| sessions::by_token(r, &TokenHash::of("t")))?;
    assert_eq!(found.map(|found| found.second_factor), Some(false));

    // sealed as it should be, and no key a code can be made from
    enrol(&store, V, "not a key!")?;
    assert_eq!(state("v")?, (true, Some(Unread::NotAsWritten), true));

    // sealed as it should be, with no secret in it: it opens, to nothing
    write(&store, |w| {
        users::update(
            w,
            V,
            &[users::Change::TotpPending(Some(&Totp(Secret::new(""))))],
        )
    })?;
    db.execute(
        "UPDATE users SET totp_secret = totp_pending WHERE id = 2",
        [],
    )?;
    let sealed = opened(&db, "users", "totp_pending", 2)?;
    assert_eq!(sealed, "");
    assert_eq!(state("v")?, (true, Some(Unread::NotAsWritten), true));
    // turning it off reads nothing, so it does so whatever is there
    write(&store, |w| users::end_second_step(w, U))?;
    assert_eq!(state("u")?, (false, None, false));
    Ok(())
}

#[test]
fn an_account_that_can_t_be_read_is_an_error_and_still_set_right() -> Done {
    let (store, db) = both("login_account")?;
    let token = TokenHash::of("session-u");
    let damage = [
        ("pw_hash", Cell::Blob(vec![1])),
        ("is_admin", Cell::Integer(2)),
        ("disabled", Cell::Text("no".to_owned())),
        ("must_change_pw", Cell::Text("no".to_owned())),
        ("temp_pw_expires", Cell::Text("soon".to_owned())),
        ("totp_last_step", Cell::Text("x".to_owned())),
        ("totp_fails", Cell::Text("x".to_owned())),
    ];
    for (column, value) in damage {
        let before = stored(&db, "users", column, 1)?;
        set(&db, "users", column, 1, value)?;
        body(read(&store, |r| accounts::by_name(r, "u")), "users", column)?;
        body(read(&store, |r| accounts::get(r, U)), "users", column)?;
        // no session of one whose `disabled` is not 0; else the damage is said
        let found = read(&store, |r| sessions::by_token(r, &token));
        if column == "disabled" {
            assert!(found?.is_none());
        } else {
            body(found, "users", column)?;
        }
        read(&store, |r| {
            assert_eq!(accounts::named(r, "u")?.map(|(id, _)| id), Some(U));
            assert!(accounts::by_name(r, "v")?.is_some());
            assert!(sessions::by_token(r, &TokenHash::of("session-v"))?.is_some());
            let listed = accounts::listed(r, NOW, 100)?;
            assert_eq!(listed.len(), 2);
            Ok(())
        })?;
        assert!(write(&store, |w| sessions::end_token(w, &token))?);
        set(&db, "users", column, 1, before)?;
        session(&store, U, "session-u")?;
    }
    set(&db, "users", "disabled", 1, Cell::Text("no".to_owned()))?;
    assert!(write(&store, |w| accounts::set_temporary(
        w, U, "new", NOW
    ))?);
    Ok(())
}

#[test]
fn a_row_that_can_t_be_read_is_in_nobody_else_s_way_and_can_be_ended() -> Done {
    let (store, db) = both("login_rows")?;
    let blob = || Cell::Blob(vec![0]);
    let text = || Cell::Text("x".to_owned());
    set(&db, "sessions", "expires", 2, text())?;
    set(&db, "passkeys", "name", 2, blob())?;
    set(&db, "passkeys", "sign_count", 2, text())?;
    set(&db, "oidc_identities", "name", 2, blob())?;
    db.execute("UPDATE devices SET last_seen = 'x' WHERE user_id = 2", [])?;
    db.execute(
        "UPDATE recovery_codes SET code_hash = x'00' WHERE code_hash = ?1",
        [code("code-1-v")],
    )?;

    // the other account's
    let token = TokenHash::of("session-u");
    read(&store, |r| {
        assert!(sessions::by_token(r, &token)?.is_some());
        assert!(passkeys::by_credential(r, "credential-u", "records.example.com")?.is_some());
        assert_eq!(identities::account_for(r, ISSUER, "subject-u")?, Some(U));
        assert_eq!(codes::unused(r, U)?.unread, 0);
        Ok(())
    })?;
    session(&store, U, "another")?;
    write(&store, |w| devices::remember(w, &token, U, NOW, 0))?;

    // one's own
    let own = TokenHash::of("session-v");
    body(
        read(&store, |r| sessions::by_token(r, &own)),
        "sessions",
        "expires",
    )?;
    body(
        read(&store, |r| {
            passkeys::by_credential(r, "credential-v", "records.example.com")
        }),
        "passkeys",
        "sign_count",
    )?;
    read(&store, |r| {
        let listed = sessions::listed(r, V, NOW, 3600, 0)?;
        assert!(matches!(listed.as_slice(), [Err(row)] if row.id == 2));
        let listed = passkeys::of_user(r, V)?;
        assert!(matches!(listed.as_slice(), [Err(row)] if row.id == 2));
        let codes = codes::unused(r, V)?;
        assert_eq!((codes.hashes.len(), codes.unread), (1, 1));
        assert_eq!(codes::left(r, V)?, 2);
        assert_eq!(passkeys::count(r, V)?, 1);
        assert!(passkeys::has(r, V, 2)?);
        assert!(people::has_second_step(r, V)?);
        let all = sessions::of_enabled(r)?;
        assert_eq!(all.iter().filter(|row| row.is_err()).count(), 1);
        Ok(())
    })?;
    write(&store, |w| {
        assert!(sessions::end_own(w, V, 2)?);
        assert_eq!(passkeys::remove(w, U, 2)?, None);
        assert_eq!(passkeys::remove(w, V, 2)?, Some(None));
        let gone = identities::unlink(w, V, 2)?.ok_or(StoreError::Damaged)?;
        assert_eq!(gone.subject.as_deref(), Some("subject-v"));
        assert_eq!(codes::remove_all(w, V)?, 2);
        assert_eq!(devices::forget_all(w, V)?, 1);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM passkeys")?, 1);

    // an identity that says no account is an error, not one that isn't linked
    db.execute_batch("PRAGMA foreign_keys = OFF")?;
    db.execute("UPDATE oidc_identities SET user_id = 'x'", [])?;
    body(
        read(&store, |r| identities::account_for(r, ISSUER, "subject-u")),
        "oidc_identities",
        "user_id",
    )?;
    set(
        &db,
        "users",
        "webauthn_handle",
        1,
        Cell::Text(String::new()),
    )?;
    body(
        read(&store, |r| accounts::handle(r, U)),
        "users",
        "webauthn_handle",
    )?;
    Ok(())
}

#[test]
fn what_is_used_once_is_used_once_by_two_at_once() -> Done {
    let (store, _db) = both("login_once")?;
    let start = Barrier::new(2);
    let both_at_once = |f: &(dyn Fn() -> Result<bool, StoreError> + Sync)| -> Made<usize> {
        thread::scope(|scope| {
            let two = [(); 2].map(|()| {
                scope.spawn(|| {
                    start.wait();
                    f()
                })
            });
            let mut did = 0;
            for one in two {
                did += usize::from(one.join().map_err(|_| "a thread ended")??);
            }
            Ok(did)
        })
    };
    let first = code("code-1-u");
    let spend = || write(&store, |w| codes::spend(w, U, &first, NOW));
    assert_eq!(both_at_once(&spend)?, 1);
    // each read the counter before either wrote it
    let used = || write(&store, |w| passkeys::used(w, 1, 4, 5, NOW));
    assert_eq!(both_at_once(&used)?, 1);
    let replace = || write(&store, |w| accounts::replace_hash(w, U, "x", "new"));
    assert_eq!(both_at_once(&replace)?, 1);
    Ok(())
}

#[test]
fn a_password_is_written_over_the_one_checked_alone() -> Done {
    let (_, store, db) = new_store("login_password")?;
    let hash = || stored(&db, "users", "pw_hash", 1);
    write(&store, |w| {
        users::update(
            w,
            U,
            &[users::Change::TotpPending(Some(&Totp(Secret::new("AAAA"))))],
        )
    })?;
    assert!(read(&store, |r| accounts::pending(r, U))?.is_some());
    assert!(read(&store, |r| accounts::pending(r, V))?.is_none());
    assert!(!write(&store, |w| accounts::change_password(
        w, U, "other", "new", true
    ))?);
    assert_eq!(hash()?, Cell::Text("x".to_owned()));
    assert!(write(&store, |w| accounts::change_password(
        w, U, "x", "new", true
    ))?);
    assert_eq!(hash()?, Cell::Text("new".to_owned()));
    assert!(read(&store, |r| accounts::pending(r, U))?.is_none());
    assert!(write(&store, |w| accounts::hold_short_password(w, U))?);
    assert!(!write(&store, |w| accounts::hold_short_password(w, V))?);
    assert_eq!(stored(&db, "users", "must_change_pw", 1)?, Cell::Integer(1));
    Ok(())
}

#[test]
fn what_is_asked_of_all_accounts_and_of_one() -> Done {
    let (store, db) = both("login_all")?;
    db.execute(
        "INSERT INTO users(id, username, pw_hash, created) VALUES(3, x'00', 'x', 0)",
        [],
    )?;
    read(&store, |r| {
        assert!(accounts::any(r)?);
        assert_eq!(accounts::count(r)?, 3);
        assert_eq!(accounts::names(r)?, ["u", "v"]);
        assert!(passkeys::taken(r, "credential-v")?);
        assert!(!passkeys::taken(r, "credential-w")?);
        assert_eq!(
            passkeys::by_site(r)?,
            [("records.example.com".to_owned(), 2)]
        );
        assert_eq!(identities::linked(r, ISSUER)?, 2);
        assert_eq!(identities::issuer_of(r, U, 1)?.as_deref(), Some(ISSUER));
        assert_eq!(identities::issuer_of(r, V, 1)?, None);
        assert!(identities::used_since(r, U, ISSUER, 0).is_ok_and(|used| !used));
        assert_eq!(sessions::others(r, U, 1)?, 0);
        assert_eq!(sessions::others(r, U, 2)?, 1);
        assert_eq!(sessions::last_seen(r, 1)?, Some(NOW));
        assert_eq!(sessions::last_seen(r, 9)?, None);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_list_of_sessions_leaves_out_those_over() -> Done {
    let (_, store, _db) = new_store("login_listed")?;
    session(&store, U, "one")?;
    let listed = |now, life, idle| -> Made<usize> {
        Ok(read(&store, |r| sessions::listed(r, U, now, life, idle))?.len())
    };
    // made and last used at NOW, its stored end an hour on
    assert_eq!(listed(NOW + 99, 100, 0)?, 1);
    assert_eq!(listed(NOW + 100, 100, 0)?, 0);
    assert_eq!(listed(NOW + 100, 7200, 100)?, 1);
    assert_eq!(listed(NOW + 101, 7200, 100)?, 0);
    assert_eq!(listed(NOW + 3600, 7200, 0)?, 0);
    Ok(())
}

#[test]
fn nothing_secret_is_shown() -> Done {
    let (store, db) = both("login_debug")?;
    write(&store, |w| {
        users::update(
            w,
            U,
            &[users::Change::TotpPending(Some(&Totp(Secret::new("AAAA"))))],
        )?;
        users::start_second_step(w, U, &Totp(Secret::new("AAAA")), 1)
    })?;
    read(&store, |r| {
        let account = accounts::get(r, U)?.ok_or(StoreError::Damaged)?;
        assert_eq!(format!("{account:?}"), "Account");
        let opened = accounts::authenticator(r, &account);
        assert_eq!(format!("{opened:?}"), "Authenticator");
        assert_eq!(format!("{:?}", TokenHash::of("session-u")), "TokenHash");
        let found = sessions::by_token(r, &TokenHash::of("session-u"))?;
        assert_eq!(format!("{found:?}"), "Some(Session)");
        assert_eq!(format!("{:?}", codes::unused(r, U)?), "Unused");
        let key = passkeys::by_credential(r, "credential-u", "records.example.com")?;
        assert_eq!(format!("{key:?}"), "Some(Passkey)");
        let linked: Vec<_> = identities::of_user(r, U)?.into_iter().flatten().collect();
        assert_eq!(format!("{linked:?}"), "[Identity]");
        Ok(())
    })?;
    set(
        &db,
        "users",
        "pw_hash",
        1,
        Cell::Blob(b"made-up-secret".to_vec()),
    )?;
    let Err(error) = read(&store, |r| accounts::get(r, U)) else {
        return Err("read".into());
    };
    assert!(!format!("{error:?} {error}").contains("made-up"));
    Ok(())
}

/// The lines of the statement's plan that read a whole table or index
fn scans(db: &Connection, sql: &str) -> Made<Vec<String>> {
    let mut statement = db.prepare(&format!("EXPLAIN QUERY PLAN {sql}"))?;
    let unbound = vec![Cell::Null; statement.parameter_count()];
    let mut rows = statement.query(rusqlite::params_from_iter(unbound))?;
    let mut found = Vec::new();
    while let Some(row) = rows.next()? {
        let line: String = row.get(3)?;
        // the last is the schema's own, as a session goes: a table of connected sources, which holds nothing
        if line.starts_with("SCAN") && line != "SCAN CONSTANT ROW" && line != "SCAN connect_pending"
        {
            found.push(line);
        }
    }
    Ok(found)
}

#[test]
fn a_thousand_accounts_and_sessions_are_not_read_through() -> Done {
    let (store, db) = both("login_many")?;
    db.execute_batch("BEGIN")?;
    for n in 3..=1000 {
        db.execute(
            "INSERT INTO users(id, username, pw_hash, created) VALUES(?1, 'user ' || ?1, 'x', 0)",
            [n],
        )?;
        db.execute(
            "INSERT INTO sessions(token_hash, user_id, created, last_seen, expires) VALUES(?1, ?2, 0, 0, ?3)",
            params![TokenHash::of(&n.to_string()).expose(), n, NOW + 60],
        )?;
        // as many of each other table, as the planner goes by what a table holds
        for sql in [
            "INSERT INTO devices(token_hash, user_id, created, last_seen) VALUES('d' || ?1, ?1, 0, 0)",
            "INSERT INTO recovery_codes(user_id, code_hash) VALUES(?1, 'c' || ?1)",
            "INSERT INTO passkeys(user_id, credential_id, public_key, rp_id, name, created)
             VALUES(?1, 'p' || ?1, x'00', 'r', 'n', 0)",
            "INSERT INTO oidc_identities(issuer, subject, user_id, created) VALUES('i', 's' || ?1, ?1, 0)",
        ] {
            db.execute(sql, [n])?;
        }
    }
    db.execute_batch("COMMIT; ANALYZE")?;
    assert_eq!(
        (login::LOOKUPS.len(), provider::identities::LOOKUPS.len()),
        (33, 9)
    );
    for sql in login::LOOKUPS.iter().chain(provider::identities::LOOKUPS) {
        assert_eq!(scans(&db, sql)?, Vec::<String>::new(), "{sql}");
    }
    let found = read(&store, |r| sessions::by_token(r, &TokenHash::of("999")))?;
    assert_eq!(found.map(|found| found.signed.user), Some(UserId(999)));
    Ok(())
}

#[test]
fn the_recorded_install_is_read_as_its_own_statements_read_it() -> Done {
    let (store, db) = recorded_store("login_recorded")?;
    let numbers = |sql: &str| -> Made<Vec<i64>> {
        let mut statement = db.prepare(sql)?;
        let found = statement.query_map([], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    let texts = |sql: &str, of: i64| -> Made<Vec<String>> {
        let mut statement = db.prepare(sql)?;
        let found = statement.query_map([of], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    let users = numbers("SELECT id FROM users ORDER BY username COLLATE NOCASE")?;
    let listed = read(&store, |r| accounts::listed(r, 0, 100))?;
    let listed: Vec<_> = listed.into_iter().flatten().collect();
    assert_eq!(listed.iter().map(|of| of.id.0).collect::<Vec<_>>(), users);
    let mut seen = [0_usize; 5];
    let mut secrets = Vec::new();
    for of in &listed {
        let user = of.id;
        let account = read(&store, |r| accounts::by_name(r, &of.username))?.ok_or("no account")?;
        assert_eq!(account.id, user);
        read(&store, |r| {
            if let Authenticator::On(totp) = accounts::authenticator(r, &account) {
                secrets.push(totp.0.expose().to_owned());
            }
            Ok(())
        })?;
        let hashes = texts(
            "SELECT code_hash FROM recovery_codes WHERE user_id = ?1 AND used_at IS NULL",
            user.0,
        )?;
        let unused = read(&store, |r| codes::unused(r, user))?;
        let unused: Vec<_> = unused.hashes.iter().map(|hash| hash.expose()).collect();
        assert_eq!(unused, hashes);
        let credentials = texts(
            "SELECT credential_id FROM passkeys WHERE user_id = ?1 ORDER BY created",
            user.0,
        )?;
        let held = read(&store, |r| passkeys::of_user(r, user))?;
        let held: Vec<_> = held.into_iter().flatten().collect();
        assert_eq!(
            held.iter().map(|key| &key.credential).collect::<Vec<_>>(),
            credentials.iter().collect::<Vec<_>>()
        );
        for key in &held {
            let found = read(&store, |r| {
                passkeys::by_credential(r, &key.credential, &key.rp_id)
            })?;
            assert_eq!(
                found.map(|found| (found.id, found.user)),
                Some((key.id, user))
            );
        }
        let subjects = texts(
            "SELECT subject FROM oidc_identities WHERE user_id = ?1 ORDER BY id",
            user.0,
        )?;
        let linked = read(&store, |r| identities::of_user(r, user))?;
        let linked: Vec<_> = linked.into_iter().flatten().collect();
        assert_eq!(
            linked.iter().map(|of| &of.subject).collect::<Vec<_>>(),
            subjects.iter().collect::<Vec<_>>()
        );
        let tokens = texts("SELECT token_hash FROM sessions WHERE user_id = ?1", user.0)?;
        for token in &tokens {
            let token = TokenHash::stored(token);
            let found = read(&store, |r| sessions::by_token(r, &token))?;
            assert_eq!(
                found.map(|found| found.signed.user),
                (!of.disabled).then_some(user)
            );
        }
        for (count, more) in
            seen.iter_mut()
                .zip([hashes.len(), held.len(), linked.len(), tokens.len(), 1])
        {
            *count += more;
        }
    }
    // each kind is there to be read
    assert!(seen.iter().all(|&count| count > 0), "{seen:?}");
    let written: Vec<String> = recorded("users.totp_secret")?
        .into_iter()
        .map(|(_, text)| text)
        .collect();
    assert!(!secrets.is_empty());
    assert!(secrets.iter().all(|secret| written.contains(secret)));
    Ok(())
}

#[test]
fn each_command_leaves_a_damaged_account_signing_in() -> Done {
    let text = |value: &str| Cell::Text(value.to_owned());
    let damage = [
        ("pw_hash", Cell::Blob(vec![1])),
        ("is_admin", Cell::Integer(2)),
        ("is_admin", text("yes")),
        ("is_admin", Cell::Blob(Vec::new())),
        ("disabled", Cell::Integer(2)),
        ("disabled", text("no")),
        ("must_change_pw", Cell::Integer(2)),
        ("must_change_pw", text("no")),
        ("temp_pw_expires", text("soon")),
        ("temp_pw_expires", text("")),
        ("totp_secret", text("enc:1:AAAA")),
        ("totp_secret", Cell::Blob(vec![1])),
        ("totp_last_step", text("x")),
        ("totp_last_step", Cell::Real(1.5)),
        ("totp_fails", text("x")),
    ];
    let (_, store, db) = new_store("login_commands")?;
    let ended = |w: &store::tx::Write<'_>| -> Result<(), StoreError> {
        sessions::end_all(w, U)?;
        devices::forget_all(w, U)?;
        Ok(())
    };
    // `manage.py reset-password`, the same with `--enable`, and `manage.py disable-2fa`
    for command in ["reset", "reset and enable", "disable the second step"] {
        for (column, value) in &damage {
            let before = stored(&db, "users", column, 1)?;
            set(&db, "users", column, 1, value.clone())?;
            write(&store, |w| {
                if command == "disable the second step" {
                    users::end_second_step(w, U)?;
                    codes::remove_all(w, U)?;
                    passkeys::remove_all(w, U)?;
                    accounts::hold_short_password(w, U)?;
                    accounts::mend_flags(w, U)?;
                } else {
                    accounts::set_temporary(w, U, "new", NOW)?;
                    if command == "reset and enable" {
                        users::update(w, U, &[users::Change::Disabled(false)])?;
                    }
                }
                ended(w)
            })?;
            let found = read(&store, |r| accounts::by_name(r, "u"));
            // the second command writes no password
            if command == "disable the second step" && *column == "pw_hash" {
                body(found, "users", column)?;
            } else {
                let account = found.map_err(|error| format!("{command}, {value:?}: {error}"))?;
                let account = account.ok_or("no account")?;
                if *column == "is_admin" {
                    assert_eq!(account.admin, !matches!(value, Cell::Blob(_)), "{value:?}");
                }
            }
            set(&db, "users", column, 1, before)?;
            db.execute(
                "UPDATE users SET must_change_pw = 0, temp_pw_expires = NULL WHERE id = 1",
                [],
            )?;
        }
    }
    // the authenticator's counts start over as it is turned off, whatever they held
    enrol(&store, U, "JBSWY3DPEHPK3PXP")?;
    for column in ["totp_last_step", "totp_fails"] {
        set(&db, "users", column, 1, text("x"))?;
    }
    write(&store, |w| {
        users::end_second_step(w, U)?;
        accounts::mend_flags(w, U)
    })?;
    assert!(read(&store, |r| accounts::by_name(r, "u"))?.is_some());
    // what is 0 or 1 already, and another account's row, are left
    set(&db, "users", "is_admin", 2, Cell::Integer(2))?;
    write(&store, |w| accounts::mend_flags(w, U))?;
    assert_eq!(stored(&db, "users", "is_admin", 2)?, Cell::Integer(2));
    Ok(())
}

#[test]
fn a_known_browser_is_asked_of_one_account_or_of_all() -> Done {
    let (_, store, db) = new_store("login_known")?;
    let token = TokenHash::of("browser");
    write(&store, |w| devices::remember(w, &token, U, NOW, 0))?;
    read(&store, |r| {
        assert!(devices::known_to(r, &token, 0, U)?);
        assert!(!devices::known_to(r, &token, 0, V)?);
        assert!(devices::known_to_any(r, &token, 0)?);
        // seen exactly at the limit is over
        assert!(!devices::known_to(r, &token, NOW, U)?);
        assert!(!devices::known_to_any(r, &token, NOW)?);
        assert!(devices::known_to(r, &token, NOW - 1, U)?);
        Ok(())
    })?;
    write(&store, |w| {
        devices::remember(w, &TokenHash::of("other"), V, NOW + 1, NOW)
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM devices")?, 1);
    Ok(())
}

#[test]
fn the_second_step_is_read_from_the_account_as_it_is() -> Done {
    let (_, store, db) = new_store("login_step")?;
    let step = |user| read(&store, |r| accounts::second_step(r, user));
    assert!(step(U)?.is_none());
    assert!(step(UserId(9))?.is_none());
    passkey(&store, U, "credential-u")?;
    let found = step(U)?.ok_or("none")?;
    assert!(matches!(found.authenticator, Authenticator::Off));
    assert_eq!((found.passkeys, found.sites.len()), (1, 1));
    assert!(step(V)?.is_none());
    enrol(&store, V, "JBSWY3DPEHPK3PXP")?;
    set(&db, "users", "totp_fails", 2, Cell::Integer(7))?;
    let found = step(V)?.ok_or("none")?;
    assert!(matches!(found.authenticator, Authenticator::On(_)));
    assert_eq!((found.wrong_codes, found.passkeys), (7, 0));
    set(&db, "users", "totp_secret", 2, Cell::Text("x".to_owned()))?;
    let found = step(V)?.ok_or("none")?;
    assert!(matches!(found.authenticator, Authenticator::Unreadable(_)));
    set(&db, "users", "is_admin", 2, Cell::Integer(2))?;
    body(step(V), "users", "is_admin")?;
    Ok(())
}

#[test]
fn a_session_is_made_where_the_account_may_have_it() -> Done {
    use sessions::{Added, Met};

    let (_, store, db) = new_store("login_add")?;
    let held = || count(&db, "SELECT COUNT(*) FROM sessions");
    assert!(matches!(
        added(&store, U, "a", NOW, Met::NoneThere)?,
        Added::Made(_)
    ));
    passkey(&store, U, "credential-u")?;
    assert_eq!(added(&store, U, "b", NOW, Met::NoneThere)?, Added::StepDue);
    assert!(matches!(
        added(&store, U, "c", NOW, Met::Passkey)?,
        Added::Made(_)
    ));
    assert_eq!(
        added(&store, UserId(9), "d", NOW, Met::Code)?,
        Added::Disabled
    );
    set(&db, "users", "disabled", 1, Cell::Integer(1))?;
    assert_eq!(added(&store, U, "e", NOW, Met::Code)?, Added::Disabled);
    assert_eq!(held()?, 2);
    // one that ends exactly now goes as the next is made
    assert!(matches!(
        added(&store, V, "f", NOW + 3600, Met::NoneThere)?,
        Added::Made(_)
    ));
    assert_eq!(held()?, 1);
    Ok(())
}

#[test]
fn what_one_account_holds_is_not_another_s() -> Done {
    let (store, _db) = both("login_own")?;
    let token = TokenHash::of("session-u");
    let id = read(&store, |r| sessions::by_token(r, &token))?
        .ok_or("no session")?
        .signed
        .session;
    read(&store, |r| {
        assert!(sessions::account_of(r, id, U)?.is_some());
        assert!(sessions::account_of(r, id, V)?.is_none());
        assert!(passkeys::still_there(r, "credential-u", U)?);
        assert!(!passkeys::still_there(r, "credential-u", V)?);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_handle_that_is_there_stays_and_a_new_password_ends_what_waits() -> Done {
    let (_, store, _db) = new_store("login_handle")?;
    let give = |new: &str| -> Made<String> {
        let kept = write(&store, |w| accounts::give_handle(w, U, new))?;
        Ok(kept.ok_or("no account")?.expose().to_owned())
    };
    assert_eq!(give("the first")?, "the first");
    assert_eq!(give("another")?, "the first");
    write(&store, |w| {
        users::update(
            w,
            U,
            &[users::Change::TotpPending(Some(&Totp(Secret::new("AAAA"))))],
        )
    })?;
    write(&store, |w| accounts::set_temporary(w, U, "new", NOW))?;
    assert!(read(&store, |r| accounts::pending(r, U))?.is_none());
    Ok(())
}

#[test]
fn an_identity_is_counted_at_its_own_provider() -> Done {
    const OTHER: &str = "https://other.example.com";
    let (_, store, _db) = new_store("login_providers")?;
    link(&store, U, "subject-u")?;
    let made = write(&store, |w| {
        identities::link(w, U, OTHER, "subject-u", None, None, NOW)
    })?;
    assert!(matches!(made, identities::Linked::Made(_)), "{made:?}");
    write(&store, |w| {
        identities::used(w, ISSUER, "subject-u", None, NOW)
    })?;
    read(&store, |r| {
        assert_eq!(identities::count_at(r, U, ISSUER)?, 1);
        assert_eq!(identities::count_at(r, U, OTHER)?, 1);
        assert!(identities::used_since(r, U, ISSUER, NOW)?);
        assert!(!identities::used_since(r, U, ISSUER, NOW + 1)?);
        assert!(!identities::used_since(r, U, OTHER, NOW)?);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn the_list_of_accounts_at_its_limits_and_with_damaged_rows() -> Done {
    let (store, db) = both("login_list")?;
    enrol(&store, U, "JBSWY3DPEHPK3PXP")?;
    set(&db, "users", "totp_fails", 1, Cell::Integer(100))?;
    let first = |now, stop| -> Made<(i64, bool)> {
        let listed = read(&store, |r| accounts::listed(r, now, stop))?;
        let row = listed.into_iter().flatten().next().ok_or("no row")?;
        Ok((row.sessions, row.codes_stopped))
    };
    // the session ends at NOW + 3600
    assert_eq!(first(NOW + 3599, 100)?, (1, true));
    assert_eq!(first(NOW + 3600, 101)?, (0, false));

    set(&db, "users", "is_admin", 1, Cell::Integer(2))?;
    db.execute("UPDATE users SET username = x'00' WHERE id = 2", [])?;
    let listed = read(&store, |r| accounts::listed(r, NOW, 100))?;
    let mut named: Vec<_> = listed
        .into_iter()
        .filter_map(Result::err)
        .map(|row| (row.id, row.username))
        .collect();
    named.sort_by_key(|(id, _)| id.0);
    assert_eq!(named, [(U, Some("u".to_owned())), (V, None)]);
    read(&store, |r| {
        assert_eq!(accounts::disabled(r, U)?, Some(false));
        assert_eq!(accounts::disabled(r, UserId(9))?, None);
        Ok(())
    })?;
    for (value, as_python) in [
        (Cell::Integer(2), true),
        (Cell::Text("no".to_owned()), true),
        (Cell::Text(String::new()), false),
        (Cell::Blob(Vec::new()), false),
        (Cell::Null, false),
    ] {
        // (the column is NOT NULL)
        if value == Cell::Null {
            continue;
        }
        set(&db, "users", "disabled", 1, value.clone())?;
        let found = read(&store, |r| accounts::disabled(r, U))?;
        assert_eq!(found, Some(as_python), "{value:?}");
    }
    Ok(())
}

#[test]
fn the_admins_are_counted_and_none_twice() -> Done {
    let (_, store, db) = new_store("login_admins")?;
    let admins = |without| read(&store, |r| accounts::active_admins(r, without));
    set(&db, "users", "is_admin", 1, Cell::Integer(1))?;
    set(&db, "users", "is_admin", 2, Cell::Integer(1))?;
    assert_eq!(
        (admins(None)?, admins(Some(U))?, admins(Some(V))?),
        (2, 1, 1)
    );
    for (column, value) in [
        ("is_admin", Cell::Integer(2)),
        ("is_admin", Cell::Text("yes".to_owned())),
        ("disabled", Cell::Integer(1)),
        ("disabled", Cell::Text("no".to_owned())),
    ] {
        let before = stored(&db, "users", column, 2)?;
        set(&db, "users", column, 2, value)?;
        assert_eq!((admins(None)?, admins(Some(U))?), (1, 0));
        set(&db, "users", column, 2, before)?;
    }
    Ok(())
}

#[test]
fn the_failed_sign_ins_are_counted_as_the_notice_shows_them() -> Done {
    use login::failures;

    let (_, store, _db) = new_store("login_failures")?;
    write(&store, |w| {
        own_failures::add(w, Some(U), NOW, Some("192.0.2.1"), Some("password"))?;
        own_failures::add(w, None, NOW + 1, Some("192.0.2.1"), Some("check code"))?;
        own_failures::add(w, Some(V), NOW + 2, Some("192.0.2.2"), Some("code"))
    })?;
    read(&store, |r| {
        assert_eq!(failures::total(r, NOW)?, (2, Some(NOW + 2)));
        assert_eq!(failures::total(r, NOW + 2)?, (0, None));
        assert_eq!(failures::at_step(r, 0, "check")?, 1);
        let by_address = failures::by_address(r, 0, 1)?;
        assert_eq!(by_address.len(), 1);
        assert_eq!(by_address[0].of.as_deref(), Some("192.0.2.1"));
        // (a failure that names no account is in no account's count)
        assert_eq!(failures::by_account(r, 0, 10)?.len(), 2);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_recovery_code_none_could_match_is_counted_apart() -> Done {
    let (_, store, _db) = new_store("login_codes")?;
    let hex = code("one");
    let good = [
        hex.clone(),
        format!("h1:00ff:{hex}"),
        format!("h1:00 ff:{hex}"),
    ];
    let bad = [
        String::new(),
        "h1:".to_owned(),
        format!("h1:0:{hex}"),
        format!("h1:zz:{hex}"),
        format!("h1:00:{}", hex.to_ascii_uppercase()),
        format!("h1:00{hex}"),
        hex.chars().skip(1).collect(),
    ];
    let all: Vec<_> = good.iter().chain(&bad).map(|of| Secret::new(of)).collect();
    write(&store, |w| codes::replace(w, U, &all))?;
    let unused = read(&store, |r| codes::unused(r, U))?;
    let mut held: Vec<_> = unused.hashes.iter().map(|of| of.expose()).collect();
    let mut expected: Vec<_> = good.iter().map(String::as_str).collect();
    held.sort_unstable();
    expected.sort_unstable();
    assert_eq!((held, unused.unread), (expected, bad.len()));
    Ok(())
}

#[test]
fn a_passkey_s_counter_only_goes_on() -> Done {
    let (store, db) = both("login_counter")?;
    let used = |seen, new| write(&store, |w| passkeys::used(w, 1, seen, new, NOW));
    assert!(!used(4, 3)?);
    assert!(!used(4, 4)?);
    assert!(used(4, 5)?);
    // one that keeps no counter says 0 each time
    set(&db, "passkeys", "sign_count", 1, Cell::Integer(0))?;
    assert!(used(0, 0)?);
    assert!(used(0, 0)?);
    Ok(())
}
