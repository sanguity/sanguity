//! What today keeps in a restore: what was taken away stays away, what was given is kept, and the records are the
//! backup's. The recorded restores of 0.4.2 are held to row by row

#[path = "restore_todays.rs"]
mod todays;

use pycompat::text::strip;
use rusqlite::hooks::{AuthAction, AuthContext, Authorization};
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

use super::{
    ACCESS_META, ACCESS_SETTINGS, ACCESS_TABLES, BACKUP_TABLES, CYCLE, INSTALL_META, MERGED_TABLES,
    OFFSITE_TABLES, OUR_META, PULLED, RETIRED, Ready, UPDATE_META, WITH_ACCESS_TRIGGERS, Why,
    judged, keep_access, spellings,
};
use crate::backup::check::Problem;
use crate::error::{Refusal, StoreError};
use crate::files::Folder;
use crate::lock;
use crate::restore::journal::tidy_locked;
use crate::restore::kit::{Done, Made, empty, tree};
use crate::restore::rollback::OPEN;
use crate::restore::swap::{How, Stuck};
use crate::restore::{Noted, RestoreError};
use todays::{Case, NOW, count, one, recorded_case};

fn source(file: &str) -> Made<String> {
    let server = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../server");
    Ok(fs::read_to_string(server.join(file))?)
}

/// The text between `from`, at the start of a line, and the `)` that closes it, comments left out
fn tuple(text: &str, from: &str) -> Made<String> {
    let (_, after) = text.split_once(from).ok_or(format!("no {from}"))?;
    let code: Vec<&str> = after
        .lines()
        .map(|line| line.split("  #").next().unwrap_or_default())
        .collect();
    let code = code.join("\n");
    let mut depth = 1;
    for (at, letter) in code.char_indices() {
        depth += match letter {
            '(' => 1,
            ')' => -1,
            _ => 0,
        };
        if depth == 0 {
            return Ok(code.get(..at).ok_or("no end")?.to_owned());
        }
    }
    Err("not closed".into())
}

/// The value of `name = "..."` in a file
fn text_of(file: &str, name: &str) -> Made<String> {
    let text = source(file)?;
    let (_, after) = text
        .split_once(&format!("\n{name} = \""))
        .ok_or(format!("no {name}"))?;
    Ok(after.split('"').next().unwrap_or_default().to_owned())
}

/// The names a tuple of `backup.py` holds: written there, or a constant of another file
fn names(of: &str) -> Made<Vec<String>> {
    let mut found = Vec::new();
    for part in of.split(',') {
        let part = strip(part);
        if part.is_empty() {
            continue;
        }
        if let Some(quoted) = part.strip_prefix('"') {
            found.push(quoted.trim_end_matches('"').to_owned());
        } else if let Some(many) = part.strip_prefix("*offsite.") {
            let text = source("offsite.py")?;
            for name in tuple(&text, &format!("\n{many} = ("))?.split(',') {
                found.push(text_of("offsite.py", strip(name))?);
            }
        } else if let Some(name) = part.strip_prefix("offsite.") {
            found.push(text_of("offsite.py", name)?);
        } else {
            found.push(text_of("backup.py", part)?);
        }
    }
    Ok(found)
}

#[test]
fn the_lists_are_0_4_2s() -> Done {
    let backup = source("backup.py")?;
    let listed = |name: &str| names(&tuple(&backup, &format!("\n{name} = ("))?);
    assert_eq!(ACCESS_TABLES, listed("ACCESS_TABLES")?);
    assert_eq!(OFFSITE_TABLES, listed("OFFSITE_TABLES")?);
    assert_eq!(ACCESS_META, listed("ACCESS_META")?);
    assert_eq!(INSTALL_META, listed("INSTALL_META")?);
    assert_eq!(UPDATE_META, listed("UPDATE_META")?);
    assert_eq!(ACCESS_SETTINGS, listed("ACCESS_SETTINGS")?);
    assert_eq!(PULLED, listed("PULLED")?);
    assert_eq!(RETIRED, text_of("backup.py", "RETIRED")?);
    assert_eq!(CYCLE, text_of("backup.py", "CYCLE")?);
    assert_eq!(CYCLE, text_of("cycle_tracking.py", "KEY")?);
    let (_, after) = backup
        .split_once("\nWITH_ACCESS_TRIGGERS = {")
        .ok_or("no triggers")?;
    let inside = after.split('}').next().unwrap_or_default();
    let words: Vec<&str> = inside.split('"').skip(1).step_by(2).collect();
    let mut ours = Vec::new();
    for (trigger, records, access, columns) in WITH_ACCESS_TRIGGERS {
        ours.extend([*trigger, records, access]);
        for (record, held) in *columns {
            ours.push(record);
            if record != held {
                ours.push(held);
            }
        }
    }
    assert_eq!(ours, words);
    Ok(())
}

#[test]
fn every_table_is_in_one_list() -> Done {
    let text = fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("src/schema.sql"))?;
    let schema: BTreeSet<String> = text
        .lines()
        .filter_map(|line| line.strip_prefix("CREATE TABLE "))
        .map(|rest| {
            let name = rest.split('(').next().unwrap_or_default();
            strip(name).trim_matches('"').to_owned()
        })
        .chain(["sqlite_sequence".to_owned()])
        .collect();
    let mut listed = BTreeSet::new();
    let lists = [ACCESS_TABLES, OFFSITE_TABLES, MERGED_TABLES, BACKUP_TABLES];
    for table in lists.iter().flat_map(|list| list.iter()) {
        assert!(listed.insert((*table).to_owned()), "{table} twice");
    }
    assert_eq!(listed, schema);
    // beside 0.4.2's lists, a mark that 0.4.2 takes the backup's of
    assert_eq!(OUR_META, ["notify.topics_origin"]);
    let theirs = source("backup.py")?;
    assert!(
        OUR_META
            .iter()
            .all(|mark| !theirs.contains(&format!("\"{mark}\"")))
    );
    Ok(())
}

// ---------------------------------------------------------------- 0.4.2's recorded restores

#[test]
fn a_recorded_restore_keeps_what_0_4_2_keeps() -> Done {
    recorded_case("kept")
}

#[test]
fn a_recorded_restore_after_a_profile_was_deleted() -> Done {
    recorded_case("deleted")
}

#[test]
fn a_recorded_restore_after_a_device_and_a_feed_were_revoked() -> Done {
    recorded_case("revoked")
}

#[test]
fn a_recorded_way_back_from_an_update_gives_the_same_rows() -> Done {
    recorded_case("rollback")
}

#[test]
fn a_recorded_restore_with_no_database() -> Done {
    recorded_case("none")
}

#[test]
fn a_recorded_restore_over_a_database_that_cant_be_read() -> Done {
    recorded_case("unreadable")
}

#[test]
fn a_recorded_restore_over_another_installs_database() -> Done {
    recorded_case("other")
}

// ---------------------------------------------------------------- what was taken away stays away

/// What was taken away today, and what was given, each asked of the restored database
fn both_ways(test: &str, rows: &[(&str, &str, i64, i64)]) -> Done {
    for (today, ask, backups, todays) in rows {
        let case = Case::new(test)?;
        assert_eq!(count(&case.backed()?, ask)?, *backups, "the backup: {ask}");
        case.today(today)?;
        let (restored, facts) = case.restored()?;
        assert!(facts.facts.kept, "{today}");
        assert_eq!(count(&restored, ask)?, *todays, "{today}: {ask}");
    }
    Ok(())
}

#[test]
fn a_removed_member_stays_removed() -> Done {
    let held = "SELECT COUNT(*) FROM memberships WHERE user_id = 1 AND profile_id = 1";
    both_ways(
        "access_member",
        &[
            (
                "DELETE FROM memberships WHERE user_id = 1 AND profile_id = 1",
                held,
                1,
                0,
            ),
            (
                "UPDATE memberships SET role = 'viewer' WHERE profile_id = 1",
                "SELECT COUNT(*) FROM memberships WHERE profile_id = 1 AND role = 'owner'",
                1,
                0,
            ),
            (
                "INSERT INTO memberships VALUES (2, 1, 'viewer')",
                "SELECT COUNT(*) FROM memberships WHERE user_id = 2 AND role = 'viewer'",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn a_revoked_link_stays_revoked() -> Done {
    let live = "SELECT COUNT(*) FROM share_links WHERE id = 1 AND revoked IS NULL";
    both_ways(
        "access_link",
        &[
            (
                "UPDATE share_links SET revoked = 1794744000, revoked_name = 'recorder' WHERE id = 1",
                live,
                1,
                0,
            ),
            ("DELETE FROM share_links WHERE id = 1", live, 1, 0),
            (
                "UPDATE share_links SET internet = 0, expires = 1 WHERE id = 1",
                "SELECT COUNT(*) FROM share_links WHERE id = 1 AND (internet = 1 OR expires > 1)",
                1,
                0,
            ),
            (
                "INSERT INTO share_links(id, profile_id, created_by, created_name, token_hash, scope, created, expires) \
                 VALUES (9, 1, 2, 'helper', 'made-up-9', '{}', 1, 2)",
                "SELECT COUNT(*) FROM share_links WHERE id = 9",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn a_revoked_feed_device_passkey_or_identity_stays_revoked() -> Done {
    both_ways(
        "access_ways_in",
        &[
            (
                "DELETE FROM calendar_feeds",
                "SELECT COUNT(*) FROM calendar_feeds",
                1,
                0,
            ),
            (
                "INSERT INTO calendar_feeds(id, profile_id, user_id, token_hash, created) VALUES (9, 1, 2, 'feed-9', 1)",
                "SELECT COUNT(*) FROM calendar_feeds WHERE id = 9",
                0,
                1,
            ),
            (
                "DELETE FROM devices WHERE user_id = 3",
                "SELECT COUNT(*) FROM devices WHERE user_id = 3",
                1,
                0,
            ),
            (
                "INSERT INTO devices VALUES ('device-9', 2, 1, 1)",
                "SELECT COUNT(*) FROM devices WHERE user_id = 2",
                0,
                1,
            ),
            (
                "DELETE FROM passkeys",
                "SELECT COUNT(*) FROM passkeys",
                1,
                0,
            ),
            (
                "INSERT INTO passkeys(id, user_id, credential_id, public_key, rp_id, name, created) \
                 VALUES (9, 2, 'made-up-9', x'00', 'example.test', 'made-up', 1)",
                "SELECT COUNT(*) FROM passkeys WHERE user_id = 2",
                0,
                1,
            ),
            (
                "DELETE FROM oidc_identities",
                "SELECT COUNT(*) FROM oidc_identities",
                1,
                0,
            ),
            (
                "INSERT INTO oidc_identities(id, issuer, subject, user_id, created) VALUES (9, 'i', 's', 2, 1)",
                "SELECT COUNT(*) FROM oidc_identities WHERE user_id = 2",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn recovery_codes_second_steps_and_passwords_are_todays() -> Done {
    let unused = "SELECT COUNT(*) FROM recovery_codes WHERE user_id = 3 AND used_at IS NULL";
    both_ways(
        "access_secrets",
        &[
            (
                "UPDATE recovery_codes SET used_at = 1 WHERE user_id = 3",
                unused,
                10,
                0,
            ),
            ("DELETE FROM recovery_codes", unused, 10, 0),
            (
                "INSERT INTO recovery_codes(user_id, code_hash) VALUES (2, 'h1:made-up')",
                "SELECT COUNT(*) FROM recovery_codes WHERE user_id = 2",
                0,
                1,
            ),
            (
                "UPDATE users SET totp_secret = NULL WHERE id = 3",
                "SELECT COUNT(*) FROM users WHERE totp_secret IS NOT NULL AND id = 3",
                1,
                0,
            ),
            (
                "UPDATE users SET totp_secret = (SELECT totp_secret FROM users WHERE id = 3) WHERE id = 2",
                "SELECT COUNT(*) FROM users WHERE totp_secret IS NOT NULL AND id = 2",
                0,
                1,
            ),
            (
                "UPDATE users SET pw_hash = 'pepper1:changed', totp_fails = 5, must_change_pw = 1 WHERE id = 1",
                "SELECT COUNT(*) FROM users WHERE id = 1 AND pw_hash = 'pepper1:changed' AND totp_fails = 5 \
                 AND must_change_pw = 1",
                0,
                1,
            ),
            (
                "INSERT INTO signin_failures(at, ip, user_id, step) VALUES (1, 'made-up', 2, 'password')",
                "SELECT COUNT(*) FROM signin_failures WHERE at = 1",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn a_disabled_or_deleted_account_stays_so() -> Done {
    both_ways(
        "access_account",
        &[
            (
                "UPDATE users SET disabled = 1 WHERE id = 2",
                "SELECT COUNT(*) FROM users WHERE id = 2 AND disabled = 0",
                1,
                0,
            ),
            (
                "UPDATE users SET is_admin = 1 WHERE id = 2",
                "SELECT COUNT(*) FROM users WHERE id = 2 AND is_admin = 1",
                0,
                1,
            ),
            (
                "DELETE FROM users WHERE id = 3",
                "SELECT COUNT(*) FROM users WHERE id = 3",
                1,
                0,
            ),
            (
                "DELETE FROM users WHERE id = 1",
                "SELECT (SELECT COUNT(*) FROM memberships) + (SELECT COUNT(*) FROM calendar_feeds) \
                 + (SELECT COUNT(*) FROM passkeys) + (SELECT COUNT(*) FROM settings WHERE user_id = 1) \
                 + (SELECT COUNT(*) FROM visit_prep_items WHERE private_to IS NOT NULL)",
                3 + 1 + 1 + 2 + 1,
                0,
            ),
            (
                "INSERT INTO users(id, username, pw_hash, created) VALUES (9, 'since', 'x', 1)",
                "SELECT COUNT(*) FROM users WHERE username = 'since'",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn a_new_account_with_an_old_number_gets_nothing_of_it() -> Done {
    let case = Case::new("access_reused")?;
    case.today(
        "DELETE FROM users WHERE id = 1; \
         INSERT INTO users(id, username, pw_hash, created) VALUES (1, 'another', 'x', 1)",
    )?;
    let (restored, _) = case.restored()?;
    let name = one::<String>(&restored, "SELECT username FROM users WHERE id = 1")?;
    assert_eq!(name, "another");
    for none in [
        "memberships WHERE user_id = 1",
        "settings WHERE user_id = 1",
        "visit_prep_items WHERE private_to = 1",
        "share_links WHERE created_by = 1",
        "journal WHERE created_by = 1",
        "passkeys WHERE user_id = 1",
        "latest_seen WHERE user_id = 1",
        "activity WHERE actor_id = 1",
    ] {
        assert_eq!(
            count(&restored, &format!("SELECT COUNT(*) FROM {none}"))?,
            0,
            "{none}"
        );
    }
    // a name in another letter case is the same account
    let case = Case::new("access_cased")?;
    case.today("UPDATE users SET username = 'RECORDER' WHERE id = 1")?;
    let (restored, _) = case.restored()?;
    assert_eq!(
        count(&restored, "SELECT COUNT(*) FROM settings WHERE user_id = 1")?,
        2
    );
    Ok(())
}

#[test]
fn private_prep_items_keep_their_writer() -> Done {
    let private = "SELECT COUNT(*) FROM visit_prep_items WHERE private_to = 1";
    let shared = "SELECT COUNT(*) FROM visit_prep_items WHERE private_to IS NULL";
    for (test, today, mine) in [
        (
            "access_prep_kept",
            "UPDATE memberships SET role = 'viewer' WHERE profile_id = 1",
            1,
        ),
        (
            "access_prep_gone",
            "DELETE FROM memberships WHERE profile_id = 1",
            0,
        ),
        (
            "access_prep_other",
            "DELETE FROM memberships WHERE profile_id = 1; INSERT INTO memberships VALUES (2, 1, 'owner')",
            0,
        ),
    ] {
        let case = Case::new(test)?;
        case.today(today)?;
        let (restored, _) = case.restored()?;
        assert_eq!(count(&restored, private)?, mine, "{test}");
        assert_eq!(count(&restored, shared)?, 1, "{test}");
    }
    Ok(())
}

#[test]
fn a_session_from_the_backup_is_dead() -> Done {
    let case = Case::new("access_session")?;
    case.today(
        "INSERT INTO sessions(id, token_hash, user_id, created, last_seen, expires) VALUES (9, 'today', 1, 1, 1, 2)",
    )?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.sessions, 2);
    for table in ["sessions", "connect_pending"] {
        assert_eq!(
            count(&restored, &format!("SELECT COUNT(*) FROM {table}"))?,
            0
        );
    }
    Ok(())
}

/// What gives something of profile 1 to somebody
const OF_PROFILE_1: [&str; 7] = [
    "memberships",
    "share_links",
    "calendar_feeds",
    "notify_optins",
    "notify_sent",
    "latest_seen",
    "news_seen",
];

#[test]
fn another_profiles_slot_is_set_aside_where_the_backup_gives_the_receiver_nothing() -> Done {
    let case = Case::new("access_slot_alone")?;
    case.backup_without_watch()?;
    case.today("UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 1")?;
    let (_, done) = case.restored()?;
    assert!(done.watch.is_some());
    assert!(
        case.handed()?.contains("\"aside\": [\"1\"]"),
        "{}",
        case.handed()?
    );
    Ok(())
}

#[test]
fn another_profile_with_the_same_number_gets_nobody() -> Done {
    let case = Case::new("access_other_profile")?;
    case.today(
        "UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff', name = 'Somebody else' WHERE id = 1; \
         INSERT INTO memberships VALUES (2, 1, 'owner'); \
         INSERT INTO calendar_feeds(id, profile_id, user_id, token_hash, created) VALUES (9, 1, 2, 'feed-9', 1); \
         INSERT INTO latest_seen VALUES (2, 1, 1, 1)",
    )?;
    let (restored, done) = case.restored()?;
    for table in OF_PROFILE_1 {
        let ask = format!("SELECT COUNT(*) FROM {table} WHERE profile_id = 1");
        assert_eq!(count(&restored, &ask)?, 0, "{table}");
    }
    let settings = "SELECT COUNT(*) FROM settings WHERE profile_id = 1 AND key IN ('_watch.receiver', '_cycle')";
    assert_eq!(count(&restored, settings)?, 0);
    assert_eq!(
        count(
            &restored,
            "SELECT COUNT(*) FROM visit_prep_items WHERE private_to IS NOT NULL"
        )?,
        0
    );
    let other: Vec<(i64, &str, &str)> = done
        .facts
        .other
        .iter()
        .map(|(was, is)| (was.id, was.name.as_str(), is.name.as_str()))
        .collect();
    assert_eq!(other, [(1, "Fictional", "Somebody else")]);
    // the backup's cycle records of it go, as tracking is nobody's
    assert_eq!(done.facts.cycle, [1]);
    // and are said to be owed, as the last write left the note
    assert_eq!(done.owed.cycle_restored, Noted::Profiles(vec![1]));
    // and what the receiver keeps for today's is to be set aside
    let said = case.handed()?;
    assert!(said.contains("\"other\": [\"1\"]"), "{said}");
    Ok(())
}

#[test]
fn the_phone_secret_and_the_cycle_setting_are_todays() -> Done {
    let secret = "SELECT COUNT(*) FROM settings WHERE key = '_watch.receiver' AND profile_id = 1";
    let cycle = "SELECT COUNT(*) FROM settings WHERE key = '_cycle' AND profile_id = 1";
    both_ways(
        "access_phone",
        &[
            (
                "DELETE FROM settings WHERE key = '_watch.receiver'",
                secret,
                1,
                0,
            ),
            ("DELETE FROM settings WHERE key = '_cycle'", cycle, 1, 0),
            (
                "INSERT INTO settings(key, profile_id, sealed, changed) \
                 SELECT key, 2, sealed, 7 FROM settings WHERE key = '_watch.receiver'",
                "SELECT COUNT(*) FROM settings WHERE key = '_watch.receiver' AND profile_id = 2 AND changed = 7",
                0,
                1,
            ),
        ],
    )
}

#[test]
fn cycle_records_that_today_doesnt_keep_are_named() -> Done {
    for (test, value, gone) in [
        ("access_cycle_on", Some("{\"on\": true}"), false),
        ("access_cycle_off", Some("{\"on\": false}"), true),
        (
            "access_cycle_purged",
            Some("{\"on\": true, \"purge\": 1794744001}"),
            true,
        ),
        ("access_cycle_unread", Some("not JSON"), true),
        ("access_cycle_none", None, true),
    ] {
        let case = Case::new(test)?;
        case.today(&match value {
            Some(value) => {
                let sealed = case.sealed(value)?;
                format!("UPDATE settings SET sealed = '{sealed}' WHERE key = '_cycle'")
            }
            None => "DELETE FROM settings WHERE key = '_cycle'".to_owned(),
        })?;
        let (restored, done) = case.restored()?;
        let want: &[i64] = if gone { &[1] } else { &[] };
        assert_eq!(done.facts.cycle, want, "{test}");
        let note = "SELECT COUNT(*) FROM meta WHERE k = 'cycle_restored'";
        assert_eq!(count(&restored, note)?, i64::from(gone), "{test}");
        if gone {
            let stored = one::<String>(&restored, "SELECT v FROM meta WHERE k = 'cycle_restored'")?;
            assert_eq!(case.opened(&stored)?, "[1]", "{test}");
        }
    }
    Ok(())
}

#[test]
fn ids_are_not_given_again() -> Done {
    let case = Case::new("access_ids")?;
    let was = count(
        &case.backed()?,
        "SELECT seq FROM sqlite_sequence WHERE name = 'events'",
    )?;
    case.today(
        "UPDATE sqlite_sequence SET seq = seq + 7 WHERE name IN ('users', 'events', 'profiles'); \
         UPDATE sqlite_sequence SET seq = 1 WHERE name = 'imports'; \
         DELETE FROM sqlite_sequence WHERE name = 'series'; \
         INSERT INTO sqlite_sequence VALUES ('doc_rules_of_none', 9)",
    )?;
    let (restored, _) = case.restored()?;
    let seq = |name: &str| {
        let ask = format!("SELECT seq FROM sqlite_sequence WHERE name = '{name}'");
        count(&restored, &ask)
    };
    assert_eq!(seq("users")?, 11);
    assert_eq!(seq("events")?, was + 7);
    assert_eq!(seq("profiles")?, 10);
    assert_eq!(seq("imports")?, 11);
    assert_eq!(seq("series")?, 28);
    let unknown = "SELECT COUNT(*) FROM sqlite_sequence WHERE name = 'doc_rules_of_none'";
    assert_eq!(count(&restored, unknown)?, 0);
    Ok(())
}

#[test]
fn no_row_points_at_nothing() -> Done {
    let case = Case::new("access_keys")?;
    case.today("DELETE FROM users WHERE id IN (1, 4); DELETE FROM profiles WHERE id = 2")?;
    let (restored, _) = case.restored()?;
    let broken: Vec<String> = restored
        .prepare("PRAGMA foreign_key_check")?
        .query_map([], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    assert!(broken.is_empty(), "{broken:?}");
    Ok(())
}

#[test]
fn the_installs_settings_and_history_are_todays() -> Done {
    let case = Case::new("access_install")?;
    let sealed = case.sealed("made-up")?;
    let mut sql = "UPDATE settings SET value = '\"today\"' WHERE key = 'notify.url'; \
         INSERT INTO settings(key, value, changed) VALUES ('security.idleMinutes', '5', 1); \
         DELETE FROM offsite_copies; UPDATE offsite_runs SET created_name = 'today'; \
         UPDATE update_runs SET message = 'today'; \
         INSERT INTO meta(k, v) VALUES ('watch_legacy_retired', 'today');"
        .to_owned();
    for key in ACCESS_META.iter().chain(INSTALL_META).chain(UPDATE_META) {
        sql += &format!("INSERT OR REPLACE INTO meta(k, v) VALUES ('{key}', '{sealed}');");
    }
    sql += "DELETE FROM meta WHERE k = 'oidc.secret';";
    case.today(&sql)?;
    let (restored, done) = case.restored()?;
    for key in ACCESS_META.iter().chain(INSTALL_META).chain(UPDATE_META) {
        let ask = format!("SELECT COUNT(*) FROM meta WHERE k = '{key}' AND v = '{sealed}'");
        assert_eq!(
            count(&restored, &ask)?,
            i64::from(*key != "oidc.secret"),
            "{key}"
        );
        let ask = format!("SELECT COUNT(*) FROM meta WHERE k = '{key}'");
        assert_eq!(
            count(&restored, &ask)?,
            i64::from(*key != "oidc.secret"),
            "{key}"
        );
    }
    for (ask, want) in [
        (
            "SELECT COUNT(*) FROM meta WHERE k = 'watch_legacy_retired' AND v = 'today'",
            1,
        ),
        (
            "SELECT COUNT(*) FROM settings WHERE key = 'notify.url' AND value = '\"today\"'",
            1,
        ),
        (
            "SELECT COUNT(*) FROM settings WHERE key = 'security.idleMinutes'",
            1,
        ),
        ("SELECT COUNT(*) FROM offsite_copies", 0),
        (
            "SELECT COUNT(*) FROM offsite_runs WHERE created_name = 'today'",
            1,
        ),
        (
            "SELECT COUNT(*) FROM update_runs WHERE message = 'today'",
            1,
        ),
    ] {
        assert_eq!(count(&restored, ask)?, want, "{ask}");
    }
    assert!(!done.facts.offsite_phrase);
    assert!(done.facts.taken.settings.is_empty() && done.facts.taken.backup_schedule.is_none());
    Ok(())
}

#[test]
fn the_backups_install_settings_are_named_where_todays_arent_kept() -> Done {
    let case = Case::new("access_taken")?;
    case.no_database()?;
    let (_, done) = case.restored()?;
    let taken = done.facts.taken;
    let keys: Vec<&str> = taken.settings.iter().map(|key| key.as_str()).collect();
    assert_eq!(keys, ["notify.url"]);
    assert!(taken.proxy_password && taken.offsite_signin && taken.offsite_keys);
    assert!(!taken.offsite_host_key);
    assert_eq!(taken.backup_schedule, Some(("off", 14)));
    assert_eq!(done.facts.why, Some(Why::NoDatabase));
    Ok(())
}

#[test]
fn todays_activity_since_the_backup_is_kept() -> Done {
    let case = Case::new("access_activity")?;
    case.today(
        "UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 3; \
         INSERT INTO users(id, username, pw_hash, created) VALUES (9, 'since', 'x', 1); \
         INSERT INTO activity(id, at, profile_id, actor_id, actor, action) VALUES \
           (5000, 1, NULL, 9, 'since', 'made.account'), \
           (5001, 1, 1, 1, 'recorder', 'made.profile'), \
           (5002, 1, 3, 1, 'recorder', 'made.other'), \
           (5003, 1, NULL, NULL, 'command line', 'made.line'); \
         UPDATE activity SET actor = 'changed' WHERE id = 1",
    )?;
    let (restored, _) = case.restored()?;
    let kept: Vec<(i64, Option<i64>)> = restored
        .prepare("SELECT id, actor_id FROM activity WHERE action GLOB 'made.*' ORDER BY id")?
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?
        .collect::<Result<_, _>>()?;
    assert_eq!(kept, [(5000, Some(9)), (5001, Some(1)), (5003, None)]);
    let changed = "SELECT COUNT(*) FROM activity WHERE actor = 'changed'";
    assert_eq!(count(&restored, changed)?, 0);
    Ok(())
}

#[test]
fn a_machine_with_no_database_is_new_to_off_site_copies() -> Done {
    let case = Case::new("access_new_writer")?;
    case.backup_changed("INSERT OR REPLACE INTO meta(k, v) VALUES('offsite.uid', 'theirs')")?;
    case.no_database()?;
    let (restored, done) = case.restored()?;
    let ask = "SELECT COUNT(*) FROM meta WHERE k = 'offsite.uid'";
    assert_eq!(count(&restored, ask)?, 0);
    assert!(done.server.is_some());
    Ok(())
}

#[test]
fn what_a_source_pulled_goes_with_the_records() -> Done {
    let case = Case::new("access_pulled")?;
    case.backup_changed("UPDATE connections SET cursor = 'then', last_sync = 5")?;
    case.today("UPDATE connections SET cursor = 'now', last_sync = 9, failures = 7")?;
    let (restored, _) = case.restored()?;
    let ask =
        "SELECT COUNT(*) FROM connections WHERE cursor = 'then' AND last_sync = 5 AND failures = 7";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

#[test]
fn a_source_gone_since_has_no_sign_in_left() -> Done {
    let case = Case::new("access_source_gone")?;
    case.backup_changed("UPDATE connections SET next_sync = 5, expires = 5")?;
    case.today("DELETE FROM connections")?;
    let (restored, _) = case.restored()?;
    let ask = "SELECT COUNT(*) FROM connections WHERE state = 'disconnected' AND next_sync IS NULL \
               AND expires IS NULL AND secret IS NULL AND patient IS NULL";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

#[test]
fn a_disconnected_sources_store_goes() -> Done {
    let case = Case::new("access_store")?;
    let (restored, _) = case.restored()?;
    drop(restored);
    // the backup with a file where its connection kept what it read
    let case = Case::new("access_store_file")?;
    case.backup_with("profiles/2/connections/1", b"made-up")?;
    let (_, _) = case.restored()?;
    assert!(!case.root.join("data/profiles/2/connections/1").exists());
    Ok(())
}

// ---------------------------------------------------------------- today's database, as it can be

#[test]
fn a_damaged_database_today_keeps_nothing() -> Done {
    for (test, bytes) in [
        ("access_garbage", Some(b"not a database\n".repeat(64))),
        ("access_empty", Some(Vec::new())),
    ] {
        let case = Case::new(test)?;
        case.no_database()?;
        if let Some(bytes) = bytes {
            fs::write(case.root.join("data/sanguity.db"), bytes)?;
        }
        let (restored, done) = case.restored()?;
        assert_eq!(done.facts.why, Some(Why::Unreadable), "{test}");
        assert!(!done.facts.kept);
        assert_eq!(count(&restored, "SELECT COUNT(*) FROM memberships")?, 3);
        // the server has its own files still
        assert!(done.server.is_none(), "{test}");
    }
    Ok(())
}

#[test]
fn a_database_that_fails_sqlites_own_check_keeps_nothing() -> Done {
    let case = Case::new("access_unsound")?;
    case.today("PRAGMA ignore_check_constraints = ON; UPDATE update_runs SET state = 'made-up'")?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.why, Some(Why::Unreadable));
    Ok(())
}

#[test]
fn another_installs_database_keeps_nothing() -> Done {
    let case = Case::new("access_another")?;
    let pepper = case.sealed("another pepper")?;
    case.today(&format!(
        "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'; DELETE FROM memberships"
    ))?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.why, Some(Why::AnotherInstall));
    assert!(done.server.is_none());
    assert_eq!(count(&restored, "SELECT COUNT(*) FROM memberships")?, 3);
    Ok(())
}

/// What today's database with `sql` run on it is refused for, which leaves every file as it was
fn refused(test: &str, sql: &str) -> Made<RestoreError> {
    let case = Case::new(test)?;
    case.today(sql)?;
    let before = tree(&case.root.join("data"))?;
    let Err(error) = case.run() else {
        return Err("restored".into());
    };
    assert_eq!(tree(&case.root.join("data"))?, before);
    let said = format!("{error} {error:?}");
    assert!(
        !said.contains("Fictional") && !said.contains("recorder"),
        "{said}"
    );
    Ok(error)
}

#[test]
fn todays_rows_that_cant_be_kept_are_refused() -> Done {
    for (test, sql) in [
        (
            "refused_disabled",
            "UPDATE users SET disabled = 2 WHERE id = 2",
        ),
        (
            "refused_admin",
            "UPDATE users SET is_admin = 'yes' WHERE id = 2",
        ),
        ("refused_internet", "UPDATE share_links SET internet = -1"),
        (
            "refused_orphan",
            "PRAGMA foreign_keys = OFF; INSERT INTO devices VALUES ('d', 99, 1, 1)",
        ),
    ] {
        assert_eq!(refused(test, sql)?, RestoreError::TodaysRows, "{test}");
    }
    Ok(())
}

#[test]
fn a_connected_source_today_is_refused() -> Done {
    let error = refused("refused_source", "UPDATE connections SET state = 'active'")?;
    let want = StoreError::from(Refusal::ConnectedSources(1));
    assert_eq!(error, RestoreError::Store(want));
    Ok(())
}

#[test]
fn a_phone_slot_that_is_no_number_is_refused() -> Done {
    let case = Case::new("refused_slot")?;
    let sealed = case.sealed("{\"slot\": \"../up\", \"secret\": \"s\"}")?;
    let error = refused(
        "refused_slot_run",
        &format!("UPDATE settings SET sealed = '{sealed}' WHERE key = '_watch.receiver'"),
    )?;
    assert_eq!(error, RestoreError::TodaysRows);
    Ok(())
}

// ---------------------------------------------------------------- going back from an update

const NAMED: &str = "sanguity-backup-20261115-120000.tar.gz";

/// A rollback is refused for this, and nothing is changed
fn no_way_back(case: &Case, why: &RestoreError, what: &str) -> Done {
    let was = tree(&case.root.join("data"))?;
    // refused as it is made ready, before anything waits on it
    let Err(early) = case.restore_after(How::Rollback, || Err("made ready".into())) else {
        return Err(format!("{what}: restored").into());
    };
    assert_eq!(early.downcast_ref(), Some(why), "{what}: {early}");
    assert_eq!(tree(&case.root.join("data"))?, was, "{what}");
    Ok(())
}

/// The way back takes the backup the update itself made, so one that can't be confirmed has no yes to give: the
/// ordinary restore is the way for it
#[test]
fn a_backup_that_is_not_confirmed_is_no_way_back() -> Done {
    for state in ["backing_up", "stuck"] {
        let case = Case::new(&format!("back_unconfirmed_{state}"))?;
        case.updating()?;
        if state == "stuck" {
            case.today("UPDATE update_runs SET state = 'stuck', finished = 123")?;
        }
        case.unmarked()?;
        no_way_back(&case, &RestoreError::UnconfirmedBack, state)?;
        // told, and not going back, it is restored
        let _done = case.restore(How::KeepAccess)?;
    }
    assert!(
        RestoreError::UnconfirmedBack
            .to_string()
            .contains("(restore NAME, without --rollback)")
    );
    Ok(())
}

/// It is refused before a restore that was stopped is put back
#[test]
fn an_unconfirmed_way_back_moves_nothing_of_an_earlier_restore() -> Done {
    let case = Case::new("back_unconfirmed_stopped")?;
    case.updating()?;
    case.ready(How::KeepAccess, |ready| ready.swap().map(drop))???;
    case.unmarked()?;
    no_way_back(&case, &RestoreError::UnconfirmedBack, "stopped")
}

#[test]
fn the_states_of_a_run_under_way_are_updaters() -> Done {
    let states = tuple(&source("updater.py")?, "\nOPEN = (")?;
    let states: Vec<String> = states
        .split(',')
        .map(|state| strip(state).trim_matches('"').to_owned())
        .filter(|state| !state.is_empty())
        .collect();
    assert_eq!(states, OPEN);
    Ok(())
}

#[test]
fn only_the_backup_of_an_update_goes_back() -> Done {
    // no run of it at all, one that ended, and one that names another backup
    for (test, change) in [
        ("back_failed", "UPDATE update_runs SET backup = 'NAMED'"),
        (
            "back_another",
            "UPDATE update_runs SET state = 'applying', backup = 'another.tar.gz'",
        ),
        ("back_none", "DELETE FROM update_runs"),
        (
            "back_stuck_there",
            "UPDATE update_runs SET state = 'stuck', backup = 'NAMED'",
        ),
    ] {
        let case = Case::new(test)?;
        case.backup_changed(&change.replace("NAMED", NAMED))?;
        no_way_back(&case, &RestoreError::NothingToGoBackFrom, test)?;
    }
    Ok(())
}

#[test]
fn a_way_back_needs_the_update_under_way_today() -> Done {
    for (test, change) in [
        ("back_done", "UPDATE update_runs SET state = 'done'"),
        ("back_gone", "DELETE FROM update_runs"),
        (
            "back_renamed",
            "UPDATE update_runs SET backup = 'another.tar.gz'",
        ),
        ("back_other_run", "UPDATE update_runs SET run = 'another'"),
        (
            "back_stuck_before",
            "UPDATE update_runs SET state = 'stuck'; \
             INSERT INTO update_runs(run, state, created, created_name, from_version, to_version) \
             SELECT 'later', 'done', created, created_name, from_version, to_version FROM update_runs",
        ),
    ] {
        let case = Case::new(test)?;
        case.updating()?;
        case.today(change)?;
        no_way_back(&case, &RestoreError::NotUnderWayToday, test)?;
    }
    Ok(())
}

#[test]
fn a_way_back_with_the_run_under_way_or_stuck() -> Done {
    for state in OPEN.iter().copied().chain(["stuck"]) {
        let case = Case::new(&format!("back_state_{state}"))?;
        case.updating()?;
        case.today(&format!("UPDATE update_runs SET state = '{state}'"))?;
        assert!(case.restore(How::Rollback)?.facts.run.is_some(), "{state}");
    }
    Ok(())
}

#[test]
fn a_way_back_needs_todays_database() -> Done {
    for test in ["back_no_db", "back_garbage", "back_another_install"] {
        let case = Case::new(test)?;
        case.updating()?;
        match test {
            "back_no_db" => case.no_database()?,
            "back_garbage" => {
                case.no_database()?;
                fs::write(
                    case.root.join("data/sanguity.db"),
                    b"not a database\n".repeat(64),
                )?;
            }
            _ => {
                let pepper = case.sealed("another pepper")?;
                case.today(&format!(
                    "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'"
                ))?;
            }
        }
        no_way_back(&case, &RestoreError::NoDatabaseToday, test)?;
    }
    Ok(())
}

#[test]
fn a_run_that_ends_while_the_way_back_is_made_ready_stops_it() -> Done {
    let case = Case::new("back_ends")?;
    case.updating()?;
    let got = case.restore_after(How::Rollback, || {
        case.today("UPDATE update_runs SET state = 'done'")
    })?;
    assert_eq!(got.err(), Some(RestoreError::NotUnderWayToday));
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    let done = "SELECT COUNT(*) FROM update_runs WHERE state = 'done'";
    assert_eq!(count(&db, done)?, 1);
    Ok(())
}

#[test]
fn a_way_back_is_the_backups_but_for_the_activity() -> Done {
    let case = Case::new("back_activity")?;
    case.updating()?;
    // since the backup: a member removed, account 2 gone and its number another's, profile 3 another profile
    case.today(
        "DELETE FROM memberships WHERE profile_id = 1; \
         DELETE FROM users WHERE id = 2; \
         INSERT INTO users(id, username, pw_hash, created) VALUES (2, 'since', 'x', 1); \
         INSERT INTO users(id, username, pw_hash, created) VALUES (9, 'later', 'x', 1); \
         UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 3; \
         INSERT INTO activity(id, at, profile_id, actor_id, actor, action) VALUES \
           (5000, 1, NULL, 9, 'later', 'made.account'), \
           (5001, 1, 1, 1, 'recorder', 'made.profile'), \
           (5002, 1, 3, 1, 'recorder', 'made.other'), \
           (5003, 1, NULL, 2, 'since', 'made.reused'); \
         UPDATE activity SET actor = 'changed' WHERE id = 1",
    )?;
    let done = case.restore(How::Rollback)?;
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    let kept: Vec<(i64, Option<i64>)> = db
        .prepare("SELECT id, actor_id FROM activity WHERE action GLOB 'made.*' ORDER BY id")?
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?
        .collect::<Result<_, _>>()?;
    assert_eq!(kept, [(5000, None), (5001, Some(1)), (5003, None)]);
    for (ask, backups) in [
        ("SELECT COUNT(*) FROM memberships", 3),
        (
            "SELECT COUNT(*) FROM users WHERE username IN ('since', 'later')",
            0,
        ),
        ("SELECT COUNT(*) FROM activity WHERE actor = 'changed'", 0),
        ("SELECT COUNT(*) FROM sessions", 0),
    ] {
        assert_eq!(count(&db, ask)?, backups, "{ask}");
    }
    assert_eq!(done.facts.carried, 3);
    assert_eq!(done.facts.why, Some(Why::NoDatabase));
    assert!(!done.facts.kept);
    assert!(done.facts.other.is_empty() && done.watch.is_some());
    assert!(done.server.is_some());
    Ok(())
}

#[test]
fn a_copy_of_todays_database_left_by_a_stop_is_cleared() -> Done {
    let case = Case::new("access_left_copy")?;
    let data = case.root.join("data");
    let aside = data.join("before-restore-20261115-120000");
    fs::create_dir(&aside)?;
    for name in [
        ".restoring.db",
        ".checking-made-up.tmp",
        ".checking-made-up.tmp-journal",
    ] {
        fs::write(aside.join(name), b"made-up")?;
    }
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let _done = tidy_locked(&lock, &Folder::new(&data), None)?;
    assert!(!aside.exists());
    Ok(())
}

// ---------------------------------------------------------------- what is said of today's database before the yes

/// Runs `change` on the database at `path` while it has no index `index`, which then lacks what the change added
fn unindexed(path: &Path, index: &str, change: &str) -> Done {
    let db = rusqlite::Connection::open(path)?;
    let (table, root, sql): (String, i64, String) = db.query_row(
        "SELECT tbl_name, rootpage, sql FROM sqlite_master WHERE name = ?1",
        [index],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
    )?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute("DELETE FROM sqlite_master WHERE name = ?1", [index])?;
    db.execute_batch("PRAGMA writable_schema = RESET")?;
    db.execute_batch(change)?;
    db.execute_batch("PRAGMA writable_schema = ON")?;
    db.execute(
        "INSERT INTO sqlite_master(type, name, tbl_name, rootpage, sql) VALUES('index', ?1, ?2, ?3, ?4)",
        rusqlite::params![index, table, root, sql],
    )?;
    db.execute_batch("PRAGMA writable_schema = RESET")?;
    Ok(())
}

/// Why a restore of `case` says nothing of today's access will be kept, and why it then kept nothing
fn judged_as(case: &Case) -> Made<(Option<Why>, Option<Why>)> {
    let done = case.ready(How::KeepAccess, |ready| {
        let said = ready.why();
        let done = ready.told().swap()?.finish(|_, _| Ok(()))?;
        Ok::<_, RestoreError>((said, done.facts.why))
    })?;
    Ok(done??)
}

#[test]
fn what_will_be_kept_is_said_as_the_restore_is_made_ready() -> Done {
    let case = Case::new("said_same")?;
    assert_eq!(judged_as(&case)?, (None, None));
    let case = Case::new("said_none")?;
    case.no_database()?;
    assert_eq!(
        judged_as(&case)?,
        (Some(Why::NoDatabase), Some(Why::NoDatabase))
    );
    let case = Case::new("said_unreadable")?;
    case.no_database()?;
    fs::write(
        case.root.join("data/sanguity.db"),
        b"not a database\n".repeat(64),
    )?;
    assert_eq!(
        judged_as(&case)?,
        (Some(Why::Unreadable), Some(Why::Unreadable))
    );
    let case = Case::new("said_another")?;
    let pepper = case.sealed("another pepper")?;
    case.today(&format!(
        "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'"
    ))?;
    let another = Some(Why::AnotherInstall);
    assert_eq!(judged_as(&case)?, (another, another));
    // the way back takes the backup's
    let case = Case::new("said_back")?;
    case.updating()?;
    let said = case.ready(How::Rollback, |ready| (ready.why(), ready.stuck()))?;
    assert_eq!(said, Ok((Some(Why::NoDatabase), None)));
    Ok(())
}

#[test]
fn a_database_that_changed_in_what_is_kept_stops_the_restore() -> Done {
    let case = Case::new("changed_another")?;
    let pepper = case.sealed("another pepper")?;
    let got = case.restore_after(How::KeepAccess, || {
        case.today(&format!(
            "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'"
        ))
    })?;
    assert_eq!(got.err(), Some(RestoreError::TodaysChanged));
    let case = Case::new("changed_gone")?;
    let got = case.restore_after(How::KeepAccess, || case.no_database())?;
    assert_eq!(got.err(), Some(RestoreError::TodaysChanged));
    assert!(!case.root.join("data/sanguity.db").exists());
    Ok(())
}

#[test]
fn going_back_from_a_stuck_update_is_said() -> Done {
    let case = Case::new("stuck_said")?;
    case.updating()?;
    case.today("UPDATE update_runs SET state = 'stuck', finished = 123")?;
    let said = case.ready(How::Rollback, |ready| ready.stuck())?;
    assert_eq!(
        said,
        Ok(Some(Stuck {
            finished: Some(123)
        }))
    );
    // one that ends so while the restore waits was not warned of
    let case = Case::new("stuck_since")?;
    case.updating()?;
    let got = case.restore_after(How::Rollback, || {
        case.today("UPDATE update_runs SET state = 'stuck', finished = 123")
    })?;
    assert_eq!(got.err(), Some(RestoreError::TodaysChanged));
    Ok(())
}

#[test]
fn an_index_that_lacks_a_row_is_made_again_in_the_copy() -> Done {
    let case = Case::new("unindexed")?;
    let today = case.root.join("data/sanguity.db");
    unindexed(
        &today,
        "settings_profile",
        "INSERT INTO settings(key, profile_id, value, changed) VALUES('made.up', 1, '1', 1)",
    )?;
    case.today("DELETE FROM memberships WHERE user_id = 1 AND profile_id = 1")?;
    assert_eq!(judged_as(&case)?, (None, None));
    let db = rusqlite::Connection::open(&today)?;
    let held = "SELECT COUNT(*) FROM memberships WHERE user_id = 1 AND profile_id = 1";
    assert_eq!(count(&db, held)?, 0);
    Ok(())
}

#[test]
fn a_database_sqlite_cant_make_out_keeps_nothing() -> Done {
    let case = Case::new("unmade_format")?;
    let today = case.root.join("data/sanguity.db");
    let mut bytes = fs::read(&today)?;
    bytes
        .get_mut(44..48)
        .ok_or("short")?
        .copy_from_slice(&[0, 0, 0, 5]);
    fs::write(&today, bytes)?;
    let unreadable = Some(Why::Unreadable);
    assert_eq!(judged_as(&case)?, (unreadable, unreadable));

    // an index of the marks with an entry too many for one row and none for another: the counts agree
    let case = Case::new("unmade_pepper")?;
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    let root = |name: &str| -> Made<i64> {
        one(
            &db,
            &format!("SELECT rootpage FROM sqlite_master WHERE name = '{name}'"),
        )
    };
    db.execute_batch("CREATE TABLE made_up(k TEXT PRIMARY KEY)")?;
    let (ours, theirs) = (
        root("sqlite_autoindex_meta_1")?,
        root("sqlite_autoindex_made_up_1")?,
    );
    let point = |at: i64| -> Done {
        db.execute_batch(&format!(
            "PRAGMA writable_schema = ON; UPDATE sqlite_master SET rootpage = {at} \
             WHERE name = 'sqlite_autoindex_meta_1'; PRAGMA writable_schema = RESET"
        ))?;
        Ok(())
    };
    db.execute_batch("INSERT INTO made_up(rowid, k) SELECT rowid, k FROM meta WHERE k = 'pepper'")?;
    point(theirs)?;
    db.execute_batch(
        "DELETE FROM meta WHERE k = 'pepper'; INSERT INTO meta(rowid, k, v) VALUES(9999, 'made-up', 'x')",
    )?;
    point(ours)?;
    drop(db);
    // read from the table, which has no such row
    let another = Some(Why::AnotherInstall);
    assert_eq!(judged_as(&case)?, (another, another));
    Ok(())
}

/// Gives the index of `meta` an entry that isn't its row's: `key` and `rowid` are what the entry says of each row. The
/// counts still agree, so SQLite's quick check finds nothing
fn meta_index_changed(path: &Path, key: &str, rowid: &str) -> Done {
    let db = rusqlite::Connection::open(path)?;
    db.execute_batch(&format!(
        "CREATE TABLE made_up(k TEXT PRIMARY KEY); INSERT INTO made_up(rowid, k) SELECT {rowid}, {key} FROM meta"
    ))?;
    let root = |name: &str| -> Made<i64> {
        one(
            &db,
            &format!("SELECT rootpage FROM sqlite_master WHERE name = '{name}'"),
        )
    };
    let (ours, theirs) = ("sqlite_autoindex_meta_1", "sqlite_autoindex_made_up_1");
    let (at, to) = (root(ours)?, root(theirs)?);
    db.execute_batch(&format!(
        "PRAGMA writable_schema = ON; \
         UPDATE sqlite_master SET rootpage = CASE name WHEN '{ours}' THEN {to} ELSE {at} END \
         WHERE name IN ('{ours}', '{theirs}'); PRAGMA writable_schema = RESET; DROP TABLE made_up"
    ))?;
    assert_eq!(one::<String>(&db, "PRAGMA quick_check(1)")?, "ok");
    Ok(())
}

#[test]
fn a_changed_entry_of_an_index_leaves_todays_second_step_rule_in_force() -> Done {
    let case = Case::new("index_mark")?;
    case.today("INSERT OR REPLACE INTO meta(k, v) VALUES('require_2fa', 'made-up')")?;
    meta_index_changed(
        &case.root.join("data/sanguity.db"),
        "CASE k WHEN 'require_2fa' THEN 'require_2fz' ELSE k END",
        "rowid",
    )?;
    let (restored, done) = case.restored()?;
    assert!(done.facts.kept);
    let ask = "SELECT COUNT(*) FROM meta NOT INDEXED WHERE k = 'require_2fa' AND v = 'made-up'";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

#[test]
fn a_pepper_the_index_has_elsewhere_keeps_todays_access() -> Done {
    let case = Case::new("index_pepper")?;
    case.today("DELETE FROM memberships WHERE user_id = 1 AND profile_id = 1")?;
    meta_index_changed(
        &case.root.join("data/sanguity.db"),
        "k",
        "CASE k WHEN 'pepper' THEN 9999 ELSE rowid END",
    )?;
    assert_eq!(judged_as(&case)?, (None, None));
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    let held = "SELECT COUNT(*) FROM memberships WHERE user_id = 1 AND profile_id = 1";
    assert_eq!(count(&db, held)?, 0);
    Ok(())
}

// ---------------------------------------------------------------- a write after the copy

/// A command that had the database open already takes every membership away once today's has been copied
fn written_after_the_copy(test: &str, wal: bool) -> Done {
    let case = Case::new(test)?;
    let today = case.root.join("data/sanguity.db");
    let opened = || -> Made<rusqlite::Connection> {
        let db = rusqlite::Connection::open(&today)?;
        db.set_db_config(
            rusqlite::config::DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE,
            true,
        )?;
        Ok(db)
    };
    if wal {
        opened()?.execute_batch("PRAGMA journal_mode = WAL; UPDATE profiles SET name = name")?;
    }
    let (path, done) = (today.clone(), std::rc::Rc::new(std::cell::Cell::new(false)));
    let told = std::rc::Rc::clone(&done);
    crate::files::HOOK.set(Some(Box::new(move |step| {
        if step == "restore_merged" {
            let write = || -> Done {
                let db = rusqlite::Connection::open(&path)?;
                db.set_db_config(
                    rusqlite::config::DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE,
                    true,
                )?;
                db.execute_batch("DELETE FROM memberships")?;
                Ok(())
            };
            told.set(write().is_ok());
        }
    })));
    let got = case.run();
    crate::files::HOOK.set(None);
    assert!(done.get());
    assert_eq!(got.err(), Some(RestoreError::Store(StoreError::Busy)));
    assert_eq!(count(&opened()?, "SELECT COUNT(*) FROM memberships")?, 0);
    assert!(!case.root.join("data/restore-under-way.json").exists());
    Ok(())
}

#[test]
fn a_write_after_the_copy_stops_the_restore() -> Done {
    written_after_the_copy("after_copy", false)?;
    written_after_the_copy("after_copy_wal", true)
}

// ---------------------------------------------------------------- watch files

#[test]
fn a_watch_file_of_another_profiles_is_taken_out() -> Done {
    let case = Case::new("watch_files")?;
    let data = case.root.join("data");
    let data = data.to_str().ok_or("no text")?;
    case.backup_changed(&format!(
        "UPDATE profiles SET watch_file = '{data}/profiles/1/watch/daily.json' WHERE id = 2; \
         UPDATE profiles SET watch_file = '/made-up/watch/profiles/1/daily.json' WHERE id = 3"
    ))?;
    case.today("UPDATE profiles SET watch_file = NULL")?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [2, 3]);
    let ask = "SELECT COUNT(*) FROM profiles WHERE id IN (2, 3) AND watch_file IS NULL";
    assert_eq!(count(&restored, ask)?, 2);
    Ok(())
}

#[test]
fn a_watch_file_of_ones_own_or_elsewhere_stays() -> Done {
    let case = Case::new("watch_files_own")?;
    let data = case.root.join("data");
    let data = data.to_str().ok_or("no text")?;
    let secret = case.sealed("{\"slot\": \"7\", \"secret\": \"s\"}")?;
    case.backup_changed(&format!(
        "UPDATE profiles SET watch_file = '/etc/made-up' WHERE id = 1; \
         UPDATE profiles SET watch_file = '{data}/profiles/2/watch/daily.json' WHERE id = 2; \
         UPDATE profiles SET watch_file = '/made-up/watch/profiles/7/daily.json' WHERE id = 3; \
         INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 3, '{secret}', 1)"
    ))?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    let ask = "SELECT COUNT(*) FROM profiles WHERE watch_file IS NOT NULL";
    assert_eq!(count(&restored, ask)?, 3);
    Ok(())
}

const ONE_SLOT: &str = "UPDATE profiles SET watch_file = '/made-up/profiles/1/daily.json'";

#[test]
fn a_watch_file_today_has_for_the_same_person_stays() -> Done {
    let case = Case::new("watch_files_todays")?;
    case.backup_changed(ONE_SLOT)?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    let ask = "SELECT COUNT(*) FROM profiles WHERE watch_file IS NOT NULL";
    assert_eq!(count(&restored, ask)?, 3);
    Ok(())
}

#[test]
fn a_watch_file_the_backup_brings_anew_is_held_to_the_rule() -> Done {
    let case = Case::new("watch_files_anew")?;
    case.backup_changed(ONE_SLOT)?;
    // another path today for the third, and another person under the second's number
    case.today(&format!(
        "UPDATE profiles SET watch_file = '/made-up/elsewhere' WHERE id = 3; {OTHER_UID}"
    ))?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [2, 3]);
    Ok(())
}

#[test]
fn a_watch_file_today_has_stays_on_the_way_back_too() -> Done {
    let case = Case::new("watch_files_back")?;
    case.backup_changed(ONE_SLOT)?;
    case.updating()?;
    let done = case.restore(How::Rollback)?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    Ok(())
}

// ---------------------------------------------------------------- slots the receiver is asked to delete

fn deleted(slots: &[&str]) -> String {
    let all: Vec<String> = slots.iter().map(|s| format!("\"{s}\": \"1-a\"")).collect();
    format!(
        "INSERT OR REPLACE INTO meta(k, v) VALUES('watch_deleted', '{{{}}}')",
        all.join(", ")
    )
}

fn asked_to_delete(db: &rusqlite::Connection) -> Made<String> {
    one(
        db,
        "SELECT IFNULL(group_concat(key, ','), '') FROM (SELECT key FROM \
         json_each((SELECT v FROM meta WHERE k = 'watch_deleted')) ORDER BY key)",
    )
}

/// The backup asks for the slots "1" (a profile's number), "7" (a profile's secret), "6" (a profile's watch file) and
/// "8" (nobody's); today's database for "2" (a profile that the backup has) and "9" (one it hasn't)
fn slots_case(test: &str) -> Made<Case> {
    let case = Case::new(test)?;
    let secret = case.sealed("{\"slot\": \"7\", \"secret\": \"s\"}")?;
    case.backup_changed(&format!(
        "DELETE FROM settings WHERE key = '_watch.receiver'; UPDATE profiles SET watch_file = NULL; \
         UPDATE profiles SET watch_file = '/made-up/profiles/6/daily.json' WHERE id = 2; \
         INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 3, '{secret}', 1); {}",
        deleted(&["1", "7", "6", "8"])
    ))?;
    case.today(&deleted(&["2", "9"]))?;
    Ok(case)
}

#[test]
fn the_slots_to_delete_are_both_databases_but_for_those_read() -> Done {
    let (restored, _) = slots_case("slots")?.restored()?;
    assert_eq!(asked_to_delete(&restored)?, "8,9");
    Ok(())
}

#[test]
fn the_slots_to_delete_are_the_backups_where_today_has_none() -> Done {
    let case = slots_case("slots_none")?;
    case.no_database()?;
    let (restored, _) = case.restored()?;
    // nothing says today that the second profile's file is its own, so it is taken out and reads no slot
    assert_eq!(asked_to_delete(&restored)?, "6,8");
    Ok(())
}

#[test]
fn the_slots_to_delete_are_both_databases_on_the_way_back() -> Done {
    let case = slots_case("slots_back")?;
    case.updating()?;
    // which made today's database the backup's again
    case.today(&deleted(&["2", "9"]))?;
    let _done = case.restore(How::Rollback)?;
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    assert_eq!(asked_to_delete(&db)?, "8,9");
    Ok(())
}

#[test]
fn another_installs_slots_and_watch_files_count_for_nothing() -> Done {
    let case = slots_case("slots_another")?;
    let pepper = case.sealed("another pepper")?;
    case.today(&format!(
        "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'"
    ))?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [2]);
    assert_eq!(asked_to_delete(&restored)?, "6,8");
    Ok(())
}

#[test]
fn activity_that_cant_be_counted_is_said_not_to_be() -> Done {
    let case = Case::new("lines_uncounted")?;
    case.updating()?;
    case.today("ALTER TABLE activity RENAME COLUMN profile_id TO of_profile")?;
    let done = case.restore(How::Rollback)?;
    assert_eq!((done.facts.carried, done.facts.left_out), (0, None));
    Ok(())
}

// ---------------------------------------------------------------- numbers too high

const HIGH: &str = "9007199254740993";

#[test]
fn a_number_past_what_is_counted_to_is_refused() -> Done {
    let line = format!("INSERT INTO activity(id, at, actor, action) VALUES({HIGH}, 1, 'x', 'y')");
    let count_of = format!("UPDATE sqlite_sequence SET seq = {HIGH} WHERE name = 'users'");
    for (test, sql) in [("high_line", &line), ("high_count", &count_of)] {
        // in the backup
        let case = Case::new(&format!("{test}_backup"))?;
        case.backup_changed(sql)?;
        case.no_database()?;
        let high = RestoreError::Wrong(Problem::NumbersTooHigh(1));
        assert_eq!(case.run().err(), Some(high), "{test}");
        // in today's
        assert_eq!(
            refused(&format!("{test}_today"), sql)?,
            RestoreError::TodaysRows,
            "{test}"
        );
    }
    // the last one counted to is let be
    let case = Case::new("high_at_the_end")?;
    case.today("UPDATE sqlite_sequence SET seq = 9007199254740992 WHERE name = 'users'")?;
    let _done = case.run()?;
    Ok(())
}

// ---------------------------------------------------------------- flags where the backup's accounts are used

#[test]
fn a_flag_of_the_backups_that_is_neither_is_said_to_be_the_backups() -> Done {
    let bad = "UPDATE users SET disabled = 2 WHERE id = 2";
    let flags = Some(RestoreError::Wrong(Problem::Flags));
    let case = Case::new("flag_backup_new")?;
    case.backup_changed(bad)?;
    case.no_database()?;
    // refused as it is made ready
    let got = case.restore_after(How::KeepAccess, || Err("made ready".into()));
    let early = got.err().ok_or("made ready")?;
    assert_eq!(early.downcast_ref(), flags.as_ref(), "{early}");
    assert_eq!(case.run().err(), flags);
    let case = Case::new("flag_backup_back")?;
    case.updating()?;
    case.backup_changed(bad)?;
    assert_eq!(case.restore(How::Rollback).err(), flags);
    // today's accounts take its place
    let case = Case::new("flag_backup_kept")?;
    case.backup_changed(bad)?;
    case.today("UPDATE users SET disabled = 0")?;
    let _done = case.run()?;
    // a session is ended, whatever it holds
    let case = Case::new("flag_backup_session")?;
    case.backup_changed("UPDATE sessions SET idp_mfa = 7")?;
    case.no_database()?;
    let _done = case.run()?;
    Ok(())
}

// ---------------------------------------------------------------- marks of Rust's own

#[test]
fn the_notification_topics_origin_is_todays() -> Done {
    let case = Case::new("our_marks")?;
    case.backup_changed("INSERT OR REPLACE INTO meta(k, v) VALUES('notify.topics_origin', 'old')")?;
    case.today("UPDATE meta SET v = 'new' WHERE k = 'notify.topics_origin'")?;
    let (restored, _) = case.restored()?;
    let ask = "SELECT COUNT(*) FROM meta WHERE k = 'notify.topics_origin' AND v = 'new'";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

// ---------------------------------------------------------------- going back is never refused for a line

#[test]
fn activity_lines_that_cant_be_copied_are_left_out() -> Done {
    let mut case = Case::new("lines_left")?;
    case.updating()?;
    let old = case.older_key()?;
    // a key the restore doesn't have
    let lost = vault::seal::seal_field(
        vault::key::Keyring::parse(b"QkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkI=\n")?.current(),
        "{}",
    )?;
    drop(old);
    case.today(&format!(
        "CREATE TABLE a2(id INTEGER PRIMARY KEY, at INTEGER, profile_id INTEGER, actor_id INTEGER, actor TEXT, \
           action TEXT, detail TEXT, ip TEXT, session_id INTEGER, item TEXT); \
         INSERT INTO a2 SELECT * FROM activity; DROP TABLE activity; ALTER TABLE a2 RENAME TO activity; \
         INSERT INTO activity(id, at, actor, action, detail) VALUES \
           (5000, 1, NULL, 'made.none', NULL), (5001, 1, 'x', 'made.good', NULL), \
           (5002, 1, 'x', 'made.lost', '{lost}'), (5003, 1, 'x', 'made.lost', '{lost}'), \
           ({HIGH}, 1, 'x', 'made.high', NULL)"
    ))?;
    let done = case.restore(How::Rollback)?;
    assert_eq!((done.facts.carried, done.facts.left_out), (1, Some(4)));
    let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
    let ask = "SELECT COUNT(*) FROM activity WHERE action GLOB 'made.*'";
    assert_eq!(count(&db, ask)?, 1);
    assert_eq!(
        count(&db, "SELECT COUNT(*) FROM activity WHERE id = 5001")?,
        1
    );
    Ok(())
}

// ---------------------------------------------------------------- faults of today's rows are today's

#[test]
fn a_secret_of_todays_under_a_lost_key_is_said_to_be_todays() -> Done {
    let case = Case::new("lost_made")?;
    let lost = vault::seal::seal_field(
        vault::key::Keyring::parse(b"QkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkI=\n")?.current(),
        "made-up",
    )?;
    let sql = format!(
        "UPDATE users SET totp_secret = '{lost}' WHERE id = 3; UPDATE settings SET sealed = '{lost}' WHERE key = '_watch.receiver'"
    );
    assert_eq!(refused("lost_today", &sql)?, RestoreError::TodaysRows);
    drop(case);
    Ok(())
}

// ---------------------------------------------------------------- rules that need a case of their own

const OTHER_UID: &str = "UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 2";

#[test]
fn another_persons_connection_is_not_this_one() -> Done {
    let case = Case::new("conn_other")?;
    case.today(&format!(
        "{OTHER_UID}; UPDATE connections SET error_kind = 'today'; \
         INSERT INTO connections(id, profile_id, source, issuer, fhir_base, state, created) \
           VALUES(9, 2, 's', 'i', 'f', 'disconnected', 1)"
    ))?;
    let (restored, _) = case.restored()?;
    let ask = "SELECT COUNT(*) FROM connections WHERE error_kind = 'today' OR id = 9";
    assert_eq!(count(&restored, ask)?, 0);
    Ok(())
}

#[test]
fn a_new_connection_has_pulled_nothing() -> Done {
    let case = Case::new("conn_new")?;
    case.today(
        "INSERT INTO connections(id, profile_id, source, issuer, fhir_base, state, created, cursor, last_sync) \
           VALUES(9, 2, 's', 'i', 'f', 'disconnected', 1, 'today', 5)",
    )?;
    let (restored, _) = case.restored()?;
    assert_eq!(
        count(&restored, "SELECT COUNT(*) FROM connections WHERE id = 9")?,
        1
    );
    let ask =
        "SELECT COUNT(*) FROM connections WHERE id = 9 AND cursor IS NULL AND last_sync IS NULL";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

#[test]
fn the_vendors_apps_are_todays() -> Done {
    let case = Case::new("clients")?;
    let app = |id: i64, issuer: &str| {
        format!(
            "INSERT INTO smart_clients(id, name, vendor, issuer, client_id, auth, scopes, created) \
             VALUES({id}, 'n', 'v', '{issuer}', 'c', 'public', 's', 1)"
        )
    };
    case.backup_changed(&app(8, "removed"))?;
    case.today(&format!("DELETE FROM smart_clients; {}", app(9, "added")))?;
    let (restored, _) = case.restored()?;
    let ask = "SELECT COUNT(*) FROM smart_clients WHERE issuer = 'removed'";
    assert_eq!(count(&restored, ask)?, 0);
    let ask = "SELECT COUNT(*) FROM smart_clients WHERE issuer = 'added'";
    assert_eq!(count(&restored, ask)?, 1);
    Ok(())
}

#[test]
fn a_slot_another_profile_reads_or_holds_is_not_set_aside() -> Done {
    let other = "UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 1";
    let case = Case::new("slot_read")?;
    case.today(&format!(
        "{other}; UPDATE profiles SET watch_file = '/made-up/profiles/1/daily.json' WHERE id = 2"
    ))?;
    let _done = case.run()?;
    assert!(
        case.handed()?.contains("\"other\": []"),
        "{}",
        case.handed()?
    );
    let case = Case::new("slot_held")?;
    let secret = case.sealed("{\"slot\": \"1\", \"secret\": \"s\"}")?;
    case.today(&format!(
        "{other}; INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 2, '{secret}', 1)"
    ))?;
    let _done = case.run()?;
    assert!(
        case.handed()?.contains("\"other\": []"),
        "{}",
        case.handed()?
    );
    Ok(())
}

#[test]
fn the_copy_of_todays_database_goes_once_it_is_read() -> Done {
    let case = Case::new("copy_goes")?;
    let done = case.run()?;
    let aside = case
        .root
        .join("data")
        .join(done.aside.ok_or("nothing aside")?);
    for entry in fs::read_dir(aside)? {
        let name = entry?.file_name();
        assert!(
            !name.to_string_lossy().starts_with(".checking-"),
            "{name:?}"
        );
    }
    Ok(())
}

#[test]
fn a_row_of_todays_under_an_older_key_needs_sealing_again() -> Done {
    let mut case = Case::new("older_key")?;
    let old = case.older_key()?;
    let again = vault::seal::seal_field(old.current(), "made-up")?;
    case.today(&format!(
        "UPDATE users SET totp_secret = '{again}' WHERE id = 3"
    ))?;
    assert!(case.run()?.needs_resealing);
    Ok(())
}

// ---------------------------------------------------------------- watch files, however they are spelled

const RECEIVERS: &str = "/made-up/public/daily.json";

/// Today the first profile reads `todays` and the second nothing; the backup gives the second `brought`. Returns the
/// profiles whose watch file was taken out
fn brought_to_the_second(test: &str, todays: &str, brought: &str) -> Made<Vec<i64>> {
    let case = Case::new(test)?;
    case.backup_changed(&format!(
        "UPDATE profiles SET watch_file = NULL; \
         UPDATE profiles SET watch_file = '{brought}' WHERE id = 2"
    ))?;
    case.today(&format!(
        "UPDATE profiles SET watch_file = NULL; UPDATE profiles SET watch_file = '{todays}' WHERE id = 1"
    ))?;
    let (restored, done) = case.restored()?;
    let left = count(
        &restored,
        "SELECT COUNT(watch_file) FROM profiles WHERE id = 2",
    )?;
    assert_eq!(done.facts.watch_removed.is_empty(), left == 1, "{brought}");
    Ok(done.facts.watch_removed)
}

#[test]
fn a_way_to_another_profiles_data_is_taken_out_however_it_is_spelled() -> Done {
    let data = Case::new("spelled_data")?.root.join("data");
    let data = data
        .to_str()
        .ok_or("no text")?
        .replace("spelled_data", "spelled");
    for (at, brought) in [
        RECEIVERS.to_owned(),
        "/made-up/public/profiles/1/0123456789abcdef".to_owned(),
        "/made-up/public/profiles/1/cycle.json".to_owned(),
        format!("/proc/self/root{data}/profiles/1/watch/daily.json"),
        format!("..{data}/profiles/1/watch/daily.json"),
        // the folder beside such a file is looked in too
        "/made-up/public/profiles/1/..".to_owned(),
        "/made-up/public/profiles/1/".to_owned(),
        "/made-up/public/profiles//./1/x".to_owned(),
        "/made-up/public/profiles/x/../1/x".to_owned(),
        // the receiver's own slot, written otherwise
        "/made-up/public//./daily.json".to_owned(),
        "/made-up/public/x/../daily.json".to_owned(),
        // the folder of the receiver's own file, what is in it and what is below it
        "/made-up/public".to_owned(),
        "/made-up/public/".to_owned(),
        "/made-up/public/other.json".to_owned(),
        "/made-up/public/cycle.json".to_owned(),
        "/made-up/public/ecg/0123456789abcdef.json.gz".to_owned(),
        "/made-up/public/profiles".to_owned(),
    ]
    .iter()
    .enumerate()
    {
        let removed = brought_to_the_second("spelled", RECEIVERS, brought)?;
        assert_eq!(removed, [2], "{at}: {brought}");
    }
    Ok(())
}

#[test]
fn a_way_through_a_link_to_a_file_another_reads_is_taken_out() -> Done {
    let root = empty("access_linked")?;
    fs::create_dir(root.join("public"))?;
    fs::write(root.join("public/daily.json"), "made-up")?;
    std::os::unix::fs::symlink("public", root.join("link"))?;
    let root = root.to_str().ok_or("no text")?;
    let (file, linked) = (
        format!("{root}/public/daily.json"),
        format!("{root}/link/daily.json"),
    );
    for (todays, brought) in [
        (&file, &linked),
        (&linked, &file),
        (&file, &format!("/proc/self/root{file}")),
        // no file need be there: what is beside it is looked in too
        (&file, &format!("{root}/link/none.json")),
        (&file, &format!("/proc/self/root{root}/public/none.json")),
        (&linked, &format!("{root}/public/none/none.json")),
    ] {
        let removed = brought_to_the_second("linked", todays, brought)?;
        assert_eq!(removed, [2], "{brought}");
    }
    Ok(())
}

#[test]
fn a_path_with_no_way_to_another_profiles_data_stays() -> Done {
    for brought in [
        "/etc/made-up",
        // a folder of its own number, below the folder of the file another reads
        "/made-up/public/profiles/2/cycle.json",
        "/made-up/public/profiles/2/daily.json",
        "/made-up/profiles/of-ones/daily.json",
    ] {
        let removed = brought_to_the_second("spelled_stays", RECEIVERS, brought)?;
        assert_eq!(removed, [0_i64; 0], "{brought}");
    }
    Ok(())
}

#[test]
fn the_root_as_anothers_folder_takes_only_what_is_directly_in_it() -> Done {
    for (brought, removed) in [
        ("/made-up/elsewhere/daily.json", Vec::new()),
        ("/etc/made-up", Vec::new()),
        ("/other.json", vec![2]),
        ("/", vec![2]),
    ] {
        let got = brought_to_the_second("folder_root", "/daily.json", brought)?;
        assert_eq!(got, removed, "{brought}");
    }
    Ok(())
}

/// Today the first profile reads `first` and the second `second`; the backup has `brought` for the second. Returns the
/// profiles whose watch file was taken out
fn both_read(test: &str, first: &str, second: &str, brought: &str) -> Made<Vec<i64>> {
    let two = |second: &str| {
        format!(
            "UPDATE profiles SET watch_file = NULL; UPDATE profiles SET watch_file = '{first}' WHERE id = 1; \
             UPDATE profiles SET watch_file = '{second}' WHERE id = 2"
        )
    };
    let case = Case::new(test)?;
    case.backup_changed(&two(brought))?;
    case.today(&two(second))?;
    let (_, done) = case.restored()?;
    Ok(done.facts.watch_removed)
}

#[test]
fn profiles_that_share_a_folder_today_keep_their_files() -> Done {
    let (first, second) = ("/made-up/shared/a.json", "/made-up/shared/b.json");
    for brought in [
        second,
        "/made-up/shared/c.json",
        "/made-up/shared",
        "/made-up/shared/deeper/c.json",
    ] {
        let removed = both_read("folder_shared", first, second, brought)?;
        assert_eq!(removed, [0_i64; 0], "{brought}");
    }
    // a folder of its own below the other's
    let (second, brought) = ("/made-up/public/own/a.json", "/made-up/public/own/b.json");
    let removed = both_read("folder_below", RECEIVERS, second, brought)?;
    assert_eq!(removed, [0_i64; 0]);
    Ok(())
}

#[test]
fn a_file_below_anothers_folder_gives_no_way_into_that_folder() -> Done {
    let slot = "/made-up/public/profiles/2/daily.json";
    let removed = both_read("folder_slot", RECEIVERS, slot, "/made-up/public/other.json")?;
    assert_eq!(removed, [2]);
    Ok(())
}

#[test]
fn a_folder_of_ones_own_secrets_slot_below_anothers_folder_stays() -> Done {
    let case = Case::new("folder_secret")?;
    let secret = case.sealed("{\"slot\": \"7\", \"secret\": \"s\"}")?;
    let held = format!(
        "{NO_SECRETS}; INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 2, '{secret}', 1)"
    );
    case.backup_changed(&format!(
        "{held}; UPDATE profiles SET watch_file = '/made-up/public/profiles/7/daily.json' WHERE id = 2"
    ))?;
    case.today(&format!(
        "UPDATE profiles SET watch_file = NULL; UPDATE profiles SET watch_file = '{RECEIVERS}' WHERE id = 1"
    ))?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    Ok(())
}

#[test]
fn a_path_today_has_for_the_same_person_written_otherwise_stays() -> Done {
    let case = Case::new("spelled_own")?;
    case.backup_changed("UPDATE profiles SET watch_file = '/made-up/public//daily.json'")?;
    case.today(&format!("UPDATE profiles SET watch_file = '{RECEIVERS}'"))?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    Ok(())
}

#[test]
fn a_folder_named_by_the_slot_of_ones_own_secret_stays() -> Done {
    let case = Case::new("spelled_secret")?;
    let secret = case.sealed("{\"slot\": \"7\", \"secret\": \"s\"}")?;
    case.backup_changed(&format!(
        "{NO_SECRETS}; UPDATE profiles SET watch_file = '/made-up/public/profiles/7/daily.json' WHERE id = 2; \
         INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 2, '{secret}', 1)"
    ))?;
    case.today("UPDATE profiles SET watch_file = NULL")?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    Ok(())
}

#[test]
fn a_path_counts_as_todays_own_only_for_the_same_person_of_this_install() -> Done {
    let brought = format!(
        "UPDATE profiles SET watch_file = NULL; UPDATE profiles SET watch_file = '{RECEIVERS}' WHERE id = 2"
    );
    // another person has the number and the path today
    let case = Case::new("spelled_person")?;
    case.backup_changed(&brought)?;
    case.today(OTHER_UID)?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [2]);
    // another install's paths are nobody's here
    let case = Case::new("spelled_install")?;
    case.backup_changed(&brought)?;
    let pepper = case.sealed("another pepper")?;
    case.today(&format!(
        "UPDATE meta SET v = '{pepper}' WHERE k = 'pepper'; UPDATE profiles SET watch_file = NULL; \
         UPDATE profiles SET watch_file = '{RECEIVERS}' WHERE id = 1"
    ))?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [0_i64; 0]);
    Ok(())
}

#[test]
fn a_file_in_the_data_folder_is_judged_by_its_path_below_it() -> Done {
    // the data folder's own path goes by a profile's number
    let case = Case::new("numbered/profiles/3")?;
    let data = case.root.join("data");
    let data = data.to_str().ok_or("no text")?;
    case.backup_changed(&format!(
        "UPDATE profiles SET watch_file = '{data}/profiles/2/..' WHERE id = 1; \
         UPDATE profiles SET watch_file = '{data}/profiles/2/watch/daily.json' WHERE id = 2; \
         UPDATE profiles SET watch_file = '{data}/profiles/1/watch/daily.json' WHERE id = 3"
    ))?;
    case.today("UPDATE profiles SET watch_file = NULL")?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.watch_removed, [1, 3]);
    Ok(())
}

// ---------------------------------------------------------------- a file of imported watch data reads no slot

const NO_SECRETS: &str = "DELETE FROM settings WHERE key = '_watch.receiver'; \
                          UPDATE profiles SET watch_file = NULL";

/// The backup holds nothing of the receiver's, and profile 1 has a file of imported watch data of its own
fn own_file(test: &str, more: &str) -> Made<Case> {
    let case = Case::new(test)?;
    let data = case.root.join("data");
    let data = data.to_str().ok_or("no text")?;
    case.backup_without_watch()?;
    case.backup_changed(&format!(
        "{NO_SECRETS}; UPDATE profiles SET watch_file = '{data}/profiles/1/watch/daily.json' WHERE id = 1; {more}"
    ))?;
    Ok(case)
}

#[test]
fn the_receivers_slot_is_set_aside_past_a_profile_with_its_own_file() -> Done {
    let case = own_file(
        "own_first",
        &format!("UPDATE profiles SET watch_file = '{RECEIVERS}' WHERE id = 2"),
    )?;
    case.today(OTHER_UID)?;
    let _done = case.run()?;
    assert!(
        case.handed()?.contains("\"aside\": [\"\"]"),
        "{}",
        case.handed()?
    );
    Ok(())
}

#[test]
fn a_profile_with_its_own_file_has_its_own_slot_set_aside() -> Done {
    let case = own_file("own_alone", "SELECT 1")?;
    case.today("UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 1")?;
    let _done = case.run()?;
    assert!(
        case.handed()?.contains("\"aside\": [\"1\"]"),
        "{}",
        case.handed()?
    );
    Ok(())
}

#[test]
fn a_request_to_delete_the_receivers_slot_outlasts_a_profiles_own_file() -> Done {
    let case = own_file("own_deleted", &deleted(&[""]))?;
    case.no_database()?;
    let (restored, _) = case.restored()?;
    assert_eq!(
        count(
            &restored,
            "SELECT COUNT(*) FROM json_each((SELECT v FROM meta WHERE k = 'watch_deleted'))"
        )?,
        1
    );
    Ok(())
}

#[test]
fn a_backups_request_for_todays_profile_or_for_no_number_is_left_out() -> Done {
    let odd = ["9", "8", "", "../1", "-1", "1a", " 5"];
    for (test, today, left) in [
        ("slot_todays", true, ",8"),
        ("slot_todays_none", false, ",8,9"),
    ] {
        let case = Case::new(test)?;
        case.backup_changed(&format!("{NO_SECRETS}; {}", deleted(&odd)))?;
        match today {
            true => case.today(
                "DELETE FROM meta WHERE k = 'watch_deleted'; \
                 INSERT INTO profiles(id, name, created) VALUES(9, 'made-up', 1)",
            )?,
            false => case.no_database()?,
        }
        let (restored, _) = case.restored()?;
        assert_eq!(asked_to_delete(&restored)?, left, "{test}");
    }
    Ok(())
}

#[test]
fn a_backups_request_for_a_number_from_2_to_the_52_is_left_out() -> Done {
    let case = Case::new("slot_high")?;
    let asked = [
        "4503599627370495",
        "4503599627370496",
        "99999999999999999999",
    ];
    case.backup_changed(&format!("{NO_SECRETS}; {}", deleted(&asked)))?;
    case.no_database()?;
    let (restored, _) = case.restored()?;
    assert_eq!(asked_to_delete(&restored)?, "4503599627370495");
    Ok(())
}

#[test]
fn a_backups_request_for_a_slot_of_todays_profiles_is_left_out() -> Done {
    let case = Case::new("slot_of_todays")?;
    let asked = ["", "8", "9", "10", "12", "44"];
    case.backup_changed(&format!("{NO_SECRETS}; {}", deleted(&asked)))?;
    // two made since: one on the receiver's own file, one with a secret's slot and a file in another
    let secret = case.sealed("{\"slot\": \"12\", \"secret\": \"s\"}")?;
    case.today(&format!(
        "DELETE FROM meta WHERE k = 'watch_deleted'; \
         INSERT INTO profiles(id, name, created, watch_file) VALUES(9, 'made-up', 1, '{RECEIVERS}'); \
         INSERT INTO profiles(id, name, created, watch_file) \
           VALUES(10, 'made-up-too', 1, '/made-up/public/profiles/44/daily.json'); \
         INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', 10, '{secret}', 1)"
    ))?;
    let (restored, _) = case.restored()?;
    assert_eq!(asked_to_delete(&restored)?, "8");
    Ok(())
}

#[test]
fn a_slot_is_read_from_a_path_however_it_is_written() -> Done {
    for path in [
        "/made-up/public/profiles/7//daily.json",
        "/made-up/public/profiles//7/daily.json",
        "/made-up/public/profiles/7/./daily.json",
    ] {
        let case = Case::new("slot_spelled")?;
        case.backup_changed(&format!(
            "{NO_SECRETS}; UPDATE profiles SET watch_file = '{path}' WHERE id = 2; {}",
            deleted(&["7", "8"])
        ))?;
        case.today("DELETE FROM meta WHERE k = 'watch_deleted'")?;
        let (restored, _) = case.restored()?;
        assert_eq!(asked_to_delete(&restored)?, "8", "{path}");
    }
    Ok(())
}

// ---------------------------------------------------------------- room to go on past what a backup brings

#[test]
fn a_backups_numbers_are_taken_below_2_to_the_52_only() -> Done {
    let line =
        |id: &str| format!("INSERT INTO activity(id, at, actor, action) VALUES({id}, 1, 'x', 'y')");
    let counted =
        |seq: &str| format!("UPDATE sqlite_sequence SET seq = {seq} WHERE name = 'users'");
    let (first_refused, last_taken) = ("4503599627370496", "4503599627370495");
    for (test, sql, fine) in [
        ("room_line", line(first_refused), line(last_taken)),
        ("room_count", counted(first_refused), counted(last_taken)),
    ] {
        let case = Case::new(&format!("{test}_backup"))?;
        case.backup_changed(&sql)?;
        case.no_database()?;
        let high = RestoreError::Wrong(Problem::NumbersTooHigh(1));
        assert_eq!(case.run().err(), Some(high), "{test}");
        let case = Case::new(&format!("{test}_last"))?;
        case.backup_changed(&fine)?;
        case.no_database()?;
        let _done = case.run()?;
        // today's go on past it
        let case = Case::new(&format!("{test}_today"))?;
        case.today(&sql)?;
        let _done = case.run()?;
    }
    Ok(())
}

#[test]
fn a_session_a_backup_names_from_2_to_the_52_raises_no_count() -> Done {
    let case = Case::new("room_session")?;
    case.backup_changed(
        "UPDATE activity SET session_id = 4503599627370496 WHERE id = (SELECT MIN(id) FROM activity)",
    )?;
    case.no_database()?;
    let (restored, _) = case.restored()?;
    let ask =
        "SELECT COUNT(*) FROM sqlite_sequence WHERE name = 'sessions' AND seq >= 4503599627370496";
    assert_eq!(count(&restored, ask)?, 0);
    Ok(())
}

#[test]
fn todays_activity_that_doesnt_come_along_is_counted() -> Done {
    let line = |id: i64, action: &str, profile: &str| {
        format!(
            "INSERT INTO activity(id, at, profile_id, actor, action) VALUES({id}, 1, {profile}, 'x', '{action}')"
        )
    };
    let case = Case::new("left_ordinary")?;
    // an entry of the backup's above all of today's
    case.backup_changed(&line(100_000, "made.backups", "NULL"))?;
    case.today(&format!(
        "DELETE FROM activity WHERE id = 100000; {}; {}; {OTHER_UID}; {}",
        line(5000, "made.account", "NULL"),
        line(5001, "made.profile", "1"),
        line(5002, "made.another", "2"),
    ))?;
    let (_, done) = case.restored()?;
    assert_eq!(done.facts.left_out, Some(2));
    // another entry under a number the backup has
    let case = Case::new("left_same_number")?;
    case.backup_changed(&line(5000, "made.backups", "NULL"))?;
    case.today(&format!(
        "DELETE FROM activity WHERE id = 5000; {}; {}",
        line(5000, "made.todays", "NULL"),
        line(5001, "made.since", "NULL"),
    ))?;
    let (restored, done) = case.restored()?;
    assert_eq!(done.facts.left_out, Some(1));
    let since = "SELECT COUNT(*) FROM activity WHERE action = 'made.since'";
    assert_eq!(count(&restored, since)?, 1);
    // a number the backup has for a line of another time, or of another profile
    for (test, today) in [
        ("left_time", "UPDATE activity SET at = 2 WHERE id = 5000"),
        (
            "left_of",
            "UPDATE activity SET profile_id = 1 WHERE id = 5000",
        ),
    ] {
        let case = Case::new(test)?;
        case.backup_changed(&line(5000, "made.backups", "NULL"))?;
        case.today(today)?;
        let (_, done) = case.restored()?;
        assert_eq!(done.facts.left_out, Some(1), "{test}");
    }
    Ok(())
}

// ---------------------------------------------------------------- the way back over another version's tables

#[test]
fn a_way_back_over_tables_the_activity_cant_be_read_with_brings_no_line() -> Done {
    for (test, sql) in [
        (
            "other_users",
            "ALTER TABLE users RENAME COLUMN username TO login",
        ),
        (
            "other_profiles",
            "DROP TRIGGER profiles_uid_made; DROP INDEX profiles_uid; ALTER TABLE profiles DROP COLUMN uid; \
             ALTER TABLE profiles DROP COLUMN created",
        ),
    ] {
        let case = Case::new(test)?;
        case.updating()?;
        case.today(&format!(
            "INSERT INTO activity(id, at, actor_id, actor, action) VALUES(5000, 1, 1, 'x', 'made.since'); {sql}"
        ))?;
        let done = case.restore(How::Rollback)?;
        assert_eq!(
            (done.facts.carried, done.facts.left_out),
            (0, None),
            "{test}"
        );
        let db = rusqlite::Connection::open(case.root.join("data/sanguity.db"))?;
        let ask = "SELECT COUNT(*) FROM activity WHERE action = 'made.since'";
        assert_eq!(count(&db, ask)?, 0, "{test}");
    }
    Ok(())
}

// ---------------------------------------------------------------- what is asked of SQLite, and how much

/// `case`'s backup's database, open to be made ready as a restore makes it, with a copy of it as it is today's
fn made_ready_by_hand(case: &Case) -> Made<(rusqlite::Connection, PathBuf)> {
    let today = case.root.join("today.db");
    fs::copy(case.root.join("backed.db"), &today)?;
    Ok((case.backed()?, today))
}

#[test]
fn the_sessions_go_in_a_transaction_before_the_journal_is_kept_in_memory() -> Done {
    let case = Case::new("own_sessions")?;
    let (mut db, copy) = made_ready_by_hand(&case)?;
    let today = super::today(
        &Ready {
            db: &db,
            ring: case.ring(),
            now: NOW,
            data: Vec::new(),
        },
        Some(copy),
    )?;
    let seen = Arc::new(Mutex::new(Vec::new()));
    let told = Arc::clone(&seen);
    db.authorizer(Some(move |asked: AuthContext<'_>| {
        let step = match asked.action {
            AuthAction::Delete {
                table_name: "sessions",
            } => Some("sessions"),
            AuthAction::Pragma {
                pragma_name: "journal_mode",
                ..
            } => Some("journal"),
            AuthAction::Transaction { .. } => Some("transaction"),
            _ => None,
        };
        if let (Some(step), Ok(mut seen)) = (step, told.lock()) {
            seen.push(step);
        }
        Authorization::Allow
    }))?;
    let mut ready = Ready {
        db: &db,
        ring: case.ring(),
        now: NOW,
        data: Vec::new(),
    };
    keep_access(&mut ready, today, true)?;
    let seen = seen.lock().map_err(|_| "poisoned")?;
    assert_eq!(
        seen.get(..3),
        Some(&["sessions", "journal", "transaction"][..])
    );
    Ok(())
}

#[test]
fn the_phone_secrets_are_read_once() -> Done {
    let case = Case::new("secrets_once")?;
    let secret = case.sealed("{\"slot\": \"7\"}")?;
    case.backed()?.execute_batch(&format!(
        "WITH RECURSIVE n(i) AS (SELECT 100 UNION ALL SELECT i + 1 FROM n WHERE i < 2099) \
         INSERT INTO profiles(id, name, created, watch_file, uid) \
           SELECT i, 'made-up', 1, '/made-up/x', printf('%032x', i) FROM n; \
         INSERT INTO settings(key, profile_id, sealed, changed) \
           SELECT '_watch.receiver', id, '{secret}', 1 FROM profiles WHERE id >= 100"
    ))?;
    let (mut db, copy) = made_ready_by_hand(&case)?;
    // one profile is another today, so that today's secrets are asked too
    rusqlite::Connection::open(&copy)?.execute_batch(
        "UPDATE profiles SET uid = 'ffffffffffffffffffffffffffffffff' WHERE id = 100",
    )?;
    let today = super::today(
        &Ready {
            db: &db,
            ring: case.ring(),
            now: NOW,
            data: Vec::new(),
        },
        Some(copy),
    )?;
    let thousands = Arc::new(AtomicU64::new(0));
    let counted = Arc::clone(&thousands);
    db.progress_handler(
        1000,
        Some(move || {
            counted.fetch_add(1, Ordering::Relaxed);
            false
        }),
    )?;
    let mut ready = Ready {
        db: &db,
        ring: case.ring(),
        now: NOW,
        data: Vec::new(),
    };
    let done = keep_access(&mut ready, today, false)?;
    assert!(done.kept);
    // 2,000 profiles and as many secrets: read for each profile, they are over 30,000 thousands
    let thousands = thousands.load(Ordering::Relaxed);
    assert!(thousands < 8000, "{thousands}");
    Ok(())
}

#[test]
fn a_path_over_4096_bytes_is_only_what_is_written() {
    // as written, and as the links of its start lead
    assert_eq!(spellings(&"/a".repeat(2048)).len(), 2);
    assert_eq!(spellings(&format!("{}b", "/a".repeat(2048))).len(), 1);
}

#[test]
fn todays_copy_attached_has_a_cache_of_our_own_size() -> Done {
    let folder = empty("attached_cache")?;
    let copy = folder.join("copy.db");
    rusqlite::Connection::open(&copy)?
        .execute_batch("PRAGMA default_cache_size = 2147483647; CREATE TABLE t(v)")?;
    let db = rusqlite::Connection::open_in_memory()?;
    judged(
        &db,
        &vault::key::Keyring::handed_over(vec![vault::key::DataKey::from_bytes([7; 32])])?,
        &copy,
    )?;
    let size: i64 = db.query_row("PRAGMA now.cache_size", [], |row| row.get(0))?;
    assert_eq!(size, -2000);
    Ok(())
}
