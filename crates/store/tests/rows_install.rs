//! The install's, files' and jobs' tables: every table and sealed column declared, settings read and written one owner
//! at a time, rows kept to their profile or person, and what is kept for connected sources never opened or changed

mod kit;

use std::collections::BTreeSet;
use std::fs;

use kit::*;
use pycompat::json::{self, Value};
use rusqlite::types::Value as Cell;
use store::error::StoreError;
use store::rows::install::{
    backup_runs, connect_pending, connections, import_undos, jobs, news_seen, notify_optins,
    notify_sent, notify_topics, offsite_copies, offsite_runs, outside_contacts, own_optins,
    settings, smart_clients, sync_changes, sync_skipped, update_runs, upload_files, uploads,
};
use store::rows::people::{profiles, users};
use store::rows::records::{events, imports};
use store::rows::{ProfileId, UserId, declared, sealed_columns};
use store::sealed::{Kept, KeptAscii, KeptSpaced, KeptSpacedAscii, Style, Unread};
use store::tx::{Read, Write};

#[test]
fn every_table_and_column_has_a_type() -> Done {
    let (_, _store, db) = new_store("every_table")?;
    let mut statement = db.prepare(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite~_%' ESCAPE '~'",
    )?;
    let there = statement
        .query_map([], |row| row.get::<_, String>(0))?
        .collect::<Result<BTreeSet<_>, _>>()?;
    assert_eq!(there.len(), 68);
    let tables = declared();
    let names: BTreeSet<String> = tables
        .iter()
        .map(|(table, _)| (*table).to_owned())
        .collect();
    assert_eq!(names.len(), tables.len(), "a table is declared twice");
    assert_eq!(names, there);
    for (table, columns) in tables {
        let mut statement = db.prepare("SELECT name FROM pragma_table_info(?1)")?;
        let there = statement
            .query_map([table], |row| row.get::<_, String>(0))?
            .collect::<Result<BTreeSet<_>, _>>()?;
        let mut declared: BTreeSet<String> = columns.iter().map(|&c| c.to_owned()).collect();
        assert_eq!(declared.len(), columns.len(), "{table}");
        declared.remove("rowid");
        assert_eq!(declared, there, "{table}");
    }
    Ok(())
}

#[test]
fn every_sealed_column_is_declared() -> Done {
    let source = fs::read_to_string(manifest().join("../../server/atrest.py"))?;
    let (_, list) = source.split_once("\nFIELDS = (").ok_or("no FIELDS")?;
    let (list, _) = list.split_once("\n\n").ok_or("no end")?;
    let code: String = list
        .lines()
        .map(|line| line.split('#').next().unwrap_or_default())
        .collect();
    let names: Vec<&str> = code.split('"').skip(1).step_by(2).collect();
    assert_eq!(names.len(), 3 * 70);
    let python: BTreeSet<(&str, &str)> = names.chunks(3).map(|of| (of[0], of[2])).collect();
    let columns = sealed_columns();
    let ours: BTreeSet<(&str, &str)> = columns.iter().map(|(t, c, _)| (*t, *c)).collect();
    assert_eq!(ours.len(), columns.len());
    assert_eq!(ours, python);
    Ok(())
}

/// Each sealed column's style is the one 0.4.2 wrote, those that are never opened too
#[test]
fn every_sealed_column_is_declared_in_the_style_recorded() -> Done {
    for (table, column, style) in sealed_columns() {
        let name = format!("{table}.{column}");
        for (_, text) in recorded(&name)? {
            match style {
                Style::Json(style) => {
                    assert_eq!(json::write(&parsed(&text)?, style), text, "{name}");
                }
                // what is written as text reads as no JSON object or list
                Style::Text => {
                    let structured =
                        matches!(parsed(&text), Ok(Value::Object(_) | Value::Array(_)));
                    // a setting's text is JSON, which who defines it reads
                    assert!(!structured || name == "settings.sealed", "{name}");
                }
            }
        }
    }
    Ok(())
}

fn text(value: &str) -> settings::Value<'_> {
    settings::Value::Plain(value)
}

fn set_of<'a>(key: &'a str, value: settings::Value<'a>) -> settings::Set<'a> {
    settings::Set {
        key,
        value,
        changed: 5,
        changed_by: None,
    }
}

/// Each row's key and plain value
fn listed(
    rows: Result<Vec<Result<settings::Row, StoreError>>, StoreError>,
) -> Result<Vec<(String, String)>, StoreError> {
    rows?
        .into_iter()
        .map(|row| row.map(|row| (row.key, row.value.unwrap_or_default())))
        .collect()
}

fn pairs(of: &[(&str, &str)]) -> Vec<(String, String)> {
    of.iter()
        .map(|(key, value)| ((*key).to_owned(), (*value).to_owned()))
        .collect()
}

/// What each of the five owners has
fn owners(r: &Read<'_>) -> Result<[Vec<(String, String)>; 5], StoreError> {
    Ok([
        listed(settings::of_install(r))?,
        listed(settings::of_profile(r, ProfileId(1)))?,
        listed(settings::of_profile(r, ProfileId(2)))?,
        listed(settings::of_user(r, UserId(1)))?,
        listed(settings::of_user(r, UserId(2)))?,
    ])
}

fn one_each(w: &Write<'_>) -> Result<(), StoreError> {
    settings::set_install(w, &set_of("k", text("0")))?;
    settings::set_profile(w, ProfileId(1), &set_of("k", text("p1")))?;
    settings::set_profile(w, ProfileId(2), &set_of("k", text("p2")))?;
    settings::set_user(w, UserId(1), &set_of("k", text("u1")))?;
    settings::set_user(w, UserId(2), &set_of("k", text("u2")))
}

#[test]
fn settings_are_one_owners_at_a_time() -> Done {
    let (_, store, db) = new_store("owners")?;
    write(&store, one_each)?;
    let k = |value| pairs(&[("k", value)]);
    read(&store, |r| {
        assert_eq!(owners(r)?, [k("0"), k("p1"), k("p2"), k("u1"), k("u2")]);
        Ok(())
    })?;
    // saved again, the row is the same one and no other
    write(&store, |w| {
        settings::set_profile(w, ProfileId(1), &set_of("k", text("again")))?;
        settings::set_user(w, UserId(1), &set_of("k", text("mine")))
    })?;
    read(&store, |r| {
        assert_eq!(
            owners(r)?,
            [k("0"), k("again"), k("p2"), k("mine"), k("u2")]
        );
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 5);
    write(&store, |w| {
        assert!(settings::clear_profile(w, ProfileId(1), "k")?);
        assert!(!settings::clear_profile(w, ProfileId(1), "k")?);
        assert!(!settings::clear_user(w, UserId(1), "other")?);
        Ok(())
    })?;
    read(&store, |r| {
        assert_eq!(owners(r)?, [k("0"), vec![], k("p2"), k("mine"), k("u2")]);
        Ok(())
    })?;
    write(&store, |w| {
        assert!(settings::clear_user(w, UserId(2), "k")?);
        assert!(settings::clear_install(w, "k")?);
        Ok(())
    })?;
    read(&store, |r| {
        assert_eq!(owners(r)?, [vec![], vec![], k("p2"), k("mine"), vec![]]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_row_of_two_owners_is_nobodys_and_a_number_of_nobody_takes_no_row() -> Done {
    let (_, store, db) = new_store("both")?;
    db.execute_batch(
        "PRAGMA ignore_check_constraints = ON;
         INSERT INTO settings(key, profile_id, user_id, value, changed) VALUES('both', 1, 1, 'x', 0);",
    )?;
    write(&store, |w| {
        settings::set_install(w, &set_of("k", text("0")))
    })?;
    read(&store, |r| {
        let k = pairs(&[("k", "0")]);
        assert_eq!(owners(r)?, [k, vec![], vec![], vec![], vec![]]);
        Ok(())
    })?;
    write(&store, |w| {
        assert!(!settings::clear_profile(w, ProfileId(1), "both")?);
        assert!(!settings::clear_user(w, UserId(1), "both")?);
        assert!(!settings::clear_install(w, "both")?);
        Ok(())
    })?;
    // the index takes a profile or an account numbered 0 for the install's row
    for of in [
        |w: &Write<'_>| settings::set_profile(w, ProfileId(0), &set_of("k", text("taken"))),
        |w: &Write<'_>| settings::set_user(w, UserId(0), &set_of("k", text("taken"))),
        |w: &Write<'_>| settings::set_profile(w, ProfileId(9), &set_of("new", text("taken"))),
    ] {
        assert_eq!(write(&store, of), Err(StoreError::Constraint));
    }
    assert_eq!(
        count(&db, "SELECT COUNT(*) FROM settings WHERE value = 'taken'")?,
        0
    );
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 2);
    Ok(())
}

#[test]
fn a_setting_nobody_defined_is_kept() -> Done {
    let (_, store, db) = new_store("unknown")?;
    db.execute_batch(
        "INSERT INTO settings(key, profile_id, value, changed) VALUES('later.thing', 1, '{\"a\": [1]}', 0);",
    )?;
    write(&store, |w| {
        settings::set_profile(w, ProfileId(1), &set_of("units", text("\"us\"")))?;
        assert!(settings::clear_profile(w, ProfileId(1), "units")?);
        Ok(())
    })?;
    read(&store, |r| {
        let found = listed(settings::of_profile(r, ProfileId(1)))?;
        assert_eq!(found, pairs(&[("later.thing", "{\"a\": [1]}")]));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_sealed_setting_is_sealed_and_a_damaged_one_is_left() -> Done {
    let (_, store, db) = new_store("sealed_setting")?;
    let secret = "[\"Glucosé\"]";
    write(&store, |w| {
        let new = settings::Set {
            changed_by: Some(2),
            ..set_of("labs", settings::Value::Sealed(secret))
        };
        settings::set_profile(w, ProfileId(1), &new)
    })?;
    let id = count(&db, "SELECT id FROM settings")?;
    assert_eq!(opened(&db, "settings", "sealed", id)?, secret);
    assert_eq!(stored(&db, "settings", "value", id)?, Cell::Null);
    read(&store, |r| {
        let row = settings::of_profile(r, ProfileId(1))?
            .pop()
            .expect("a row")?;
        assert_eq!((row.changed, row.changed_by), (5, Some(2)));
        let sealed = row.sealed.expect("sealed");
        assert_eq!(r.open(&sealed), Ok(secret.to_owned()));
        Ok(())
    })?;
    for (value, is) in spoilt() {
        set(&db, "settings", "sealed", id, value.clone())?;
        read(&store, |r| {
            let row = settings::of_profile(r, ProfileId(1))?
                .pop()
                .expect("a row")?;
            let why: Unread = r.open(&row.sealed.expect("there")).unwrap_err();
            assert!(is(&why), "{value:?}: {why:?}");
            Ok(())
        })?;
        assert_eq!(stored(&db, "settings", "sealed", id)?, value);
    }
    // saved as plain it is refused, and the sealed column left as it is
    let was = stored(&db, "settings", "sealed", id)?;
    let again = write(&store, |w| {
        settings::set_profile(w, ProfileId(1), &set_of("labs", text("[]")))
    });
    assert_eq!(again, Err(StoreError::Constraint));
    assert_eq!(stored(&db, "settings", "sealed", id)?, was);
    Ok(())
}

#[test]
fn a_setting_that_cant_be_read_is_its_owners_error_alone() -> Done {
    let (_, store, db) = new_store("bad_setting")?;
    write(&store, one_each)?;
    db.execute_batch("UPDATE settings SET value = x'00' WHERE user_id = 2")?;
    read(&store, |r| {
        assert!(listed(settings::of_install(r)).is_ok());
        assert!(listed(settings::of_user(r, UserId(1))).is_ok());
        assert!(listed(settings::of_profile(r, ProfileId(1))).is_ok());
        let (table, column) = ("settings", "value");
        let found = listed(settings::of_user(r, UserId(2)));
        assert_eq!(found, Err(StoreError::Body { table, column }));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_setting_s_key_is_read_apart_from_the_rest_of_its_row() -> Done {
    let (_, store, db) = new_store("keyed_setting")?;
    write(&store, |w| {
        one_each(w)?;
        settings::set_user(w, UserId(2), &set_of("l", text("u2")))
    })?;
    db.execute_batch(
        "UPDATE settings SET value = x'00' WHERE user_id = 2 AND key = 'k';
         UPDATE settings SET key = x'00' WHERE user_id = 2 AND key = 'l';
         UPDATE settings SET key = x'00' WHERE profile_id = 2 OR user_id IS NULL AND profile_id IS NULL;",
    )?;
    let keys = |rows: Vec<settings::Keyed>| {
        let rows = rows.into_iter().map(|(key, row)| (key, row.is_ok()));
        rows.collect::<Vec<_>>()
    };
    let k = || Some("k".to_owned());
    read(&store, |r| {
        let of_user = settings::keyed_of_user(r, UserId(2))?;
        assert_eq!(keys(of_user), [(k(), false), (None, false)]);
        assert_eq!(
            keys(settings::keyed_of_profile(r, ProfileId(1))?),
            [(k(), true)]
        );
        assert_eq!(
            keys(settings::keyed_of_profile(r, ProfileId(2))?),
            [(None, false)]
        );
        assert_eq!(keys(settings::keyed_of_install(r)?), [(None, false)]);
        Ok(())
    })?;
    write(&store, |w| {
        assert_eq!(settings::clear_unnamed_user(w, UserId(2))?, 1);
        assert_eq!(settings::clear_unnamed_user(w, UserId(1))?, 0);
        assert_eq!(settings::clear_unnamed_profile(w, ProfileId(2))?, 1);
        assert_eq!(settings::clear_unnamed_install(w)?, 1);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 3);
    Ok(())
}

/// A connection, a sync skip, a registration and a sign-in that waits, as 0.4.2 leaves them: what is sealed is `text`
fn sources(db: &rusqlite::Connection, profile: i64, text: &str) -> Done {
    db.execute_batch(&format!(
        "INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created, patient, secret, last_error, report)
             VALUES({profile}, 's', 'i', 'f', 'disconnected', 0, '{text}', '{text}', '{text}', '{text}');
         INSERT INTO smart_clients(name, vendor, issuer, client_id, secret, auth, scopes, created)
             VALUES('n', 'v', 'i{profile}', 'c', '{text}', 'public', 's', 0);
         INSERT INTO sessions(token_hash, user_id, created, last_seen, expires) VALUES('t{profile}', 1, 0, 0, 0);
         INSERT INTO connect_pending(state_hash, session_id, profile_id, client_id, verifier, redirect_uri, scopes,
                 token_url, expires)
             VALUES('state{profile}', last_insert_rowid(), {profile},
                    (SELECT id FROM smart_clients WHERE issuer = 'i{profile}'), '{text}', 'r', 's', 'u', 0);"
    ))?;
    Ok(())
}

#[test]
fn what_is_kept_for_connected_sources_is_left_as_it_is() -> Done {
    let (_, store, db) = new_store("sources")?;
    sources(&db, 1, "enc:1:kept")?;
    write(&store, |w| {
        let row = connections::get(w, ProfileId(1), 1)?.expect("the connection");
        assert!(row.patient.is_some() && row.secret.is_some());
        assert!(row.last_error.is_some() && row.report.is_some());
        assert!(connections::get(w, ProfileId(2), 1)?.is_none());
        let client = smart_clients::get(w, 1)?.expect("the registration");
        assert!(client.secret.is_some());
        let waiting = connect_pending::get(w, ProfileId(1), "state1")?.expect("the sign-in");
        assert_eq!(waiting.connection_id, None);
        assert!(connect_pending::get(w, ProfileId(2), "state1")?.is_none());
        Ok(())
    })?;
    let kept = Cell::Text("enc:1:kept".to_owned());
    for (table, column) in [
        ("connections", "patient"),
        ("connections", "secret"),
        ("connections", "last_error"),
        ("connections", "report"),
        ("smart_clients", "secret"),
        ("connect_pending", "verifier"),
    ] {
        assert_eq!(stored(&db, table, column, 1)?, kept, "{table}.{column}");
    }
    db.execute_batch("UPDATE connections SET patient = NULL")?;
    read(&store, |r| {
        assert!(
            connections::get(r, ProfileId(1), 1)?
                .expect("the row")
                .patient
                .is_none()
        );
        Ok(())
    })?;
    Ok(())
}

/// One row of each of a profile's tables of files and jobs, and of its activity and outside contacts, all pointing
/// within the profile
fn of_a_profile(w: &Write<'_>, profile: i64) -> Result<(), StoreError> {
    let import = imports::insert(
        w,
        ProfileId(profile),
        &imports::New {
            id: None,
            at: 5,
            origin: "upload",
            format: "f",
            meta: None,
            synced: None,
            connection_id: None,
            note: None,
            name: None,
            created_by: None,
        },
    )?;
    let body = Kept(Value::Null);
    let event = events::insert(
        w,
        ProfileId(profile),
        &events::New {
            id: None,
            import_id: import,
            body: &body,
            detail: None,
            cost: None,
            cost_seq: None,
            key_hash: None,
        },
    )?;
    let detail = KeptAscii(Value::Str("é".to_owned()));
    let host = "example.test".to_owned();
    outside_contacts::insert(
        w,
        Some(ProfileId(profile)),
        &outside_contacts::New {
            id: None,
            purpose: "p",
            host: &host,
            first: 1,
            last: 2,
            count: 3,
        },
    )?;
    let upload = uploads::insert(
        w,
        ProfileId(profile),
        &uploads::New {
            id: None,
            created: 1,
            created_by: Some(1),
            state: "receiving",
            files: 1,
            bytes: 2,
            manifest: Some(&detail),
            put_back: 0,
        },
    )?;
    let path = "a.txt".to_owned();
    upload_files::insert(
        w,
        ProfileId(profile),
        &upload_files::New {
            rowid: None,
            upload_id: upload,
            name: "n",
            file: "f",
            path: &path,
            bytes: 2,
        },
    )?;
    let spaced = KeptSpacedAscii(Value::Array(vec![Value::Str("é".to_owned()), Value::Null]));
    let message = "m".to_owned();
    jobs::insert(
        w,
        ProfileId(profile),
        &jobs::New {
            id: None,
            upload_id: upload,
            created_by: Some(1),
            state: "queued",
            stage: None,
            importer: None,
            message: Some(&message),
            warnings: Some(&spaced),
            summary: Some(&spaced),
            import_id: Some(import),
            created: 1,
            started: None,
            finished: None,
            confirmed_by: None,
            keep: None,
            labs: Some(&spaced),
            same: None,
            aside: Some(upload),
            units: Some(&spaced),
        },
    )?;
    import_undos::insert(
        w,
        ProfileId(profile),
        &import_undos::New {
            id: None,
            import_id: import,
            at: 1,
            by_id: Some(1),
            by_name: "u",
            entry: &detail,
        },
    )?;
    sync_changes::insert(
        w,
        ProfileId(profile),
        &sync_changes::New {
            id: None,
            import_id: import,
            event_id: Some(event),
            meta_import: None,
            previous: &body,
        },
    )?;
    let connection = profile;
    sync_skipped::insert(
        w,
        ProfileId(profile),
        &sync_skipped::New {
            id: None,
            connection_id: connection,
            ref_hash: "r",
            detail: &detail,
            found: 1,
            import_id: Some(import),
        },
    )?;
    Ok(())
}

/// How many of each of those a profile has
fn counts(r: &Read<'_>, profile: i64) -> Result<[usize; 7], StoreError> {
    Ok([
        outside_contacts::of_profile(r, Some(ProfileId(profile)))?.count(),
        uploads::of_profile(r, ProfileId(profile))?.count(),
        upload_files::of_profile(r, ProfileId(profile))?.count(),
        jobs::of_profile(r, ProfileId(profile))?.count(),
        import_undos::of_profile(r, ProfileId(profile))?.count(),
        sync_changes::of_profile(r, ProfileId(profile))?.count(),
        sync_skipped::of_profile(r, ProfileId(profile))?.count(),
    ])
}

/// One line of each profile's history, by account 1, as the app writes them
fn lines(db: &rusqlite::Connection) -> Done {
    db.execute_batch(
        "INSERT INTO activity(at, profile_id, actor_id, actor, action)
             VALUES(1, 1, 1, 'u', 'upload'), (1, 2, 1, 'u', 'upload')",
    )?;
    Ok(())
}

/// Two profiles, each with its connection (number 1 and 2) and one row of each
fn two_profiles(test: &str) -> Made<(store::open::Store, rusqlite::Connection)> {
    let (_, store, db) = new_store(test)?;
    sources(&db, 1, "enc:1:kept")?;
    sources(&db, 2, "enc:1:kept")?;
    write(&store, |w| {
        of_a_profile(w, 1)?;
        of_a_profile(w, 2)
    })?;
    lines(&db)?;
    Ok((store, db))
}

#[test]
fn a_row_of_another_profile_is_not_read_changed_or_removed() -> Done {
    let (store, _db) = two_profiles("others")?;
    write(&store, |w| {
        assert_eq!(counts(w, 1)?, [1; 7]);
        assert!(!outside_contacts::delete(w, Some(ProfileId(2)), 1)?);
        assert!(!uploads::delete(w, ProfileId(2), 1)?);
        assert!(upload_files::get(w, ProfileId(2), 1)?.is_none());
        assert!(!upload_files::delete(w, ProfileId(2), 1)?);
        assert!(!jobs::delete(w, ProfileId(2), 1)?);
        assert!(!import_undos::delete(w, ProfileId(2), 1)?);
        assert!(!sync_changes::delete(w, ProfileId(2), 1)?);
        assert!(!sync_skipped::delete(w, ProfileId(2), 1)?);
        assert_eq!(counts(w, 1)?, [1; 7]);
        assert_eq!(counts(w, 2)?, [1; 7]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_row_is_never_made_to_point_into_another_profile() -> Done {
    let (store, _db) = two_profiles("pointing")?;
    let refused = |f: &dyn Fn(&Write<'_>) -> Result<(), StoreError>| {
        assert_eq!(write(&store, f), Err(StoreError::Constraint));
    };
    // profile 1's rows, each to name profile 2's upload, import, event or connection (number 2)
    refused(&|w| jobs::update(w, ProfileId(1), 1, &[jobs::Change::UploadId(2)]).map(drop));
    refused(&|w| jobs::update(w, ProfileId(1), 1, &[jobs::Change::Aside(Some(2))]).map(drop));
    refused(&|w| jobs::update(w, ProfileId(1), 1, &[jobs::Change::ImportId(Some(2))]).map(drop));
    refused(&|w| {
        upload_files::update(w, ProfileId(1), 1, &[upload_files::Change::UploadId(2)]).map(drop)
    });
    refused(&|w| {
        let changes = [sync_changes::Change::ImportId(2)];
        sync_changes::update(w, ProfileId(1), 1, &changes).map(drop)
    });
    refused(&|w| {
        let changes = [sync_changes::Change::EventId(Some(2))];
        sync_changes::update(w, ProfileId(1), 1, &changes).map(drop)
    });
    refused(&|w| {
        let changes = [sync_changes::Change::MetaImport(Some(2))];
        sync_changes::update(w, ProfileId(1), 1, &changes).map(drop)
    });
    refused(&|w| {
        let changes = [sync_skipped::Change::ConnectionId(2)];
        sync_skipped::update(w, ProfileId(1), 1, &changes).map(drop)
    });
    refused(&|w| {
        let changes = [sync_skipped::Change::ImportId(Some(2))];
        sync_skipped::update(w, ProfileId(1), 1, &changes).map(drop)
    });
    Ok(())
}

/// One of each of what is a person's own
fn of_a_person(w: &Write<'_>, user: i64) -> Result<(), StoreError> {
    let topic = format!("topic-{user}");
    notify_topics::insert(
        w,
        UserId(user),
        &notify_topics::New {
            rowid: None,
            topic: &topic,
            created: 1,
            renewed: None,
        },
    )?;
    notify_optins::insert(
        w,
        UserId(user),
        &notify_optins::New {
            rowid: None,
            profile_id: 1,
            kind: "results",
            created: 1,
        },
    )?;
    let key = format!("key-{user}");
    notify_sent::insert(
        w,
        UserId(user),
        &notify_sent::New {
            id: None,
            key: &key,
            profile_id: Some(1),
            kind: "results",
            state: "queued",
            tries: 0,
            next_at: 1,
            created: 1,
            sent: None,
        },
    )?;
    news_seen::insert(
        w,
        UserId(user),
        &news_seen::New {
            profile_id: 1,
            import_id: 1,
            at: 1,
        },
    )?;
    settings::set_user(w, UserId(user), &set_of("theme", text("\"dark\"")))
}

fn of_person(r: &Read<'_>, user: i64) -> Result<[usize; 5], StoreError> {
    Ok([
        notify_topics::of_user(r, UserId(user))?.count(),
        notify_optins::of_user(r, UserId(user))?.count(),
        notify_sent::of_user(r, UserId(user))?.count(),
        news_seen::of_user(r, UserId(user))?.count(),
        settings::of_user(r, UserId(user))?.len(),
    ])
}

#[test]
fn a_persons_rows_are_that_persons_alone() -> Done {
    let (_, store, db) = new_store("person")?;
    write(&store, |w| {
        of_a_person(w, 1)?;
        assert_eq!(of_person(w, 2)?, [0; 5]);
        assert!(!notify_topics::delete(w, UserId(2), 1)?);
        assert!(!notify_optins::delete(w, UserId(2), 1)?);
        assert!(!notify_sent::delete(w, UserId(2), 1)?);
        assert!(!news_seen::delete(w, UserId(2), 1)?);
        assert!(!own_optins::remove(w, UserId(2), ProfileId(1), "results")?);
        assert!(!own_optins::change(
            w,
            UserId(2),
            ProfileId(1),
            "results",
            &[]
        )?);
        assert_eq!(of_person(w, 1)?, [1; 5]);
        of_a_person(w, 2)
    })?;
    // the topic's row is its person's number
    assert_eq!(
        count(
            &db,
            "SELECT COUNT(*) FROM notify_topics WHERE topic IS NOT NULL"
        )?,
        2
    );
    assert_eq!(count(&db, "SELECT SUM(user_id) FROM notify_topics")?, 3);
    write(&store, |w| {
        assert!(!own_optins::remove(w, UserId(1), ProfileId(2), "results")?);
        assert!(!own_optins::remove(
            w,
            UserId(1),
            ProfileId(1),
            "documents"
        )?);
        let changes = [notify_optins::Change::Created(7)];
        assert!(own_optins::change(
            w,
            UserId(1),
            ProfileId(1),
            "results",
            &changes
        )?);
        let created = notify_optins::of_user(w, UserId(1))?
            .next()
            .expect("one")?
            .created;
        assert_eq!(created, 7);
        let theirs = notify_optins::of_user(w, UserId(2))?
            .next()
            .expect("one")?
            .created;
        assert_eq!(theirs, 1);
        assert!(own_optins::remove(w, UserId(1), ProfileId(1), "results")?);
        assert_eq!(of_person(w, 1)?, [1, 0, 1, 1, 1]);
        assert_eq!(of_person(w, 2)?, [1; 5]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_deletion_takes_what_the_schema_says() -> Done {
    let (_, store, db) = new_store("gone")?;
    sources(&db, 1, "enc:1:kept")?;
    sources(&db, 2, "enc:1:kept")?;
    write(&store, |w| {
        of_a_profile(w, 1)?;
        of_a_profile(w, 2)?;
        of_a_person(w, 1)?;
        of_a_person(w, 2)?;
        one_each(w)
    })?;
    lines(&db)?;
    write(&store, |w| {
        assert!(users::delete(w, UserId(1))?);
        Ok(())
    })?;
    read(&store, |r| {
        assert_eq!(of_person(r, 1)?, [0; 5]);
        assert_eq!(of_person(r, 2)?, [1, 1, 1, 1, 2]);
        assert_eq!(counts(r, 1)?, [1; 7]);
        Ok(())
    })?;
    // what they did stays, by their name
    let kept = "SELECT COUNT(*) FROM activity WHERE actor_id IS NULL AND actor = 'u'";
    assert_eq!(count(&db, kept)?, 2);
    // the sign-ins that waited on that account's sessions are gone with them
    assert_eq!(count(&db, "SELECT COUNT(*) FROM connect_pending")?, 0);
    write(&store, |w| {
        assert!(profiles::delete(w, ProfileId(1))?);
        Ok(())
    })?;
    read(&store, |r| {
        assert_eq!(counts(r, 1)?, [0; 7]);
        assert_eq!(counts(r, 2)?, [1; 7]);
        assert_eq!(settings::of_profile(r, ProfileId(1))?.len(), 0);
        assert_eq!(settings::of_profile(r, ProfileId(2))?.len(), 1);
        assert_eq!(settings::of_install(r)?.len(), 1);
        assert_eq!(of_person(r, 2)?, [1, 0, 0, 0, 2]);
        assert!(connections::get(r, ProfileId(1), 1)?.is_none());
        assert!(connections::get(r, ProfileId(2), 2)?.is_some());
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM smart_clients")?, 2);
    Ok(())
}

#[test]
fn the_installs_runs_give_back_what_was_put_in() -> Done {
    let (_, store, _db) = new_store("runs")?;
    write(&store, |w| {
        let backup = backup_runs::insert(
            w,
            &backup_runs::New {
                id: None,
                kind: "backup",
                origin: "manual",
                state: "queued",
                file: None,
                size: None,
                stage: None,
                done: None,
                total: None,
                ok: None,
                message: None,
                result: None,
                created_by: Some(1),
                created_name: "u",
                created: 1,
                started: None,
                finished: None,
            },
        )?;
        offsite_runs::insert(
            w,
            &offsite_runs::New {
                id: None,
                kind: "upload",
                origin: "schedule",
                state: "done",
                file: Some("f"),
                stage: None,
                done: Some(1),
                total: Some(2),
                ok: Some(1),
                message: None,
                result: Some("{}"),
                created_by: None,
                created_name: "s",
                created: 1,
                started: Some(2),
                finished: Some(3),
            },
        )?;
        offsite_copies::insert(
            w,
            &offsite_copies::New {
                id: None,
                target: "t",
                name: "n",
                size: 1,
                sha256: "h",
                key_id: "k",
                uploaded: 2,
                checked: None,
                check_ok: None,
                state: "present",
                gone: None,
            },
        )?;
        update_runs::insert(
            w,
            &update_runs::New {
                id: None,
                run: "r",
                from_version: "0.4.2",
                to_version: "0.5.0",
                state: "requested",
                stage: None,
                backup: None,
                message: None,
                created_by: None,
                created_name: "u",
                created: 1,
                finished: None,
            },
        )?;
        assert!(backup_runs::update(
            w,
            backup,
            &[backup_runs::Change::Ok(Some(1))]
        )?);
        assert_eq!(backup_runs::get(w, backup)?.expect("it").ok, Some(1));
        assert_eq!(offsite_runs::all(w)?.count(), 1);
        assert_eq!(offsite_copies::all(w)?.count(), 1);
        assert_eq!(update_runs::all(w)?.count(), 1);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn read_then_written_is_the_same_text() -> Done {
    let (store, db) = two_profiles("recorded")?;
    write(&store, |w| {
        of_a_person(w, 1)?;
        settings::set_profile(w, ProfileId(1), &set_of("s", settings::Value::Sealed("x")))
    })?;
    let setting = count(&db, "SELECT id FROM settings WHERE sealed IS NOT NULL")?;
    let mut done = 0;
    macro_rules! again {
        ($table:ident, $column:ident, $change:ident, $owner:expr, |$row:ident| $of:expr) => {{
            let name = concat!(stringify!($table), ".", stringify!($column));
            for (was, text) in recorded(name)? {
                set(
                    &db,
                    stringify!($table),
                    stringify!($column),
                    1,
                    Cell::Text(was.clone()),
                )?;
                write(&store, |w| {
                    let $row = $table::get(w, $owner, 1)?.expect("the row");
                    let inside = w.open($of).expect(name);
                    assert!($table::update(
                        w,
                        $owner,
                        1,
                        &[$table::Change::$change((&inside).into())]
                    )?);
                    Ok(())
                })?;
                let now = opened(&db, stringify!($table), stringify!($column), 1)?;
                assert_eq!(now, text, "{name}");
                assert_ne!(
                    stored(&db, stringify!($table), stringify!($column), 1)?,
                    Cell::Text(was)
                );
            }
            done += 1;
        }};
    }
    again!(outside_contacts, host, Host, ProfileId(1).into(), |s| &s
        .host);
    again!(notify_topics, topic, Topic, UserId(1), |s| &s.topic);
    again!(uploads, manifest, Manifest, ProfileId(1), |s| s
        .manifest
        .as_ref()
        .expect("s"));
    again!(upload_files, path, Path, ProfileId(1), |s| &s.path);
    again!(jobs, message, Message, ProfileId(1), |s| s
        .message
        .as_ref()
        .expect("s"));
    again!(jobs, warnings, Warnings, ProfileId(1), |s| s
        .warnings
        .as_ref()
        .expect("s"));
    again!(jobs, summary, Summary, ProfileId(1), |s| s
        .summary
        .as_ref()
        .expect("s"));
    again!(jobs, labs, Labs, ProfileId(1), |s| s
        .labs
        .as_ref()
        .expect("s"));
    again!(jobs, units, Units, ProfileId(1), |s| s
        .units
        .as_ref()
        .expect("s"));
    again!(import_undos, entry, Entry, ProfileId(1), |s| &s.entry);
    again!(sync_changes, previous, Previous, ProfileId(1), |s| {
        &s.previous
    });
    again!(sync_skipped, detail, Detail, ProfileId(1), |s| &s.detail);
    assert_eq!(done, 12);
    for (_, text) in recorded("settings.sealed")? {
        write(&store, |w| {
            settings::set_profile(
                w,
                ProfileId(1),
                &set_of("s", settings::Value::Sealed(&text)),
            )
        })?;
        assert_eq!(opened(&db, "settings", "sealed", setting)?, text);
    }
    Ok(())
}

/// Every row 0.4.2 left in these tables is read, and every sealed value of them opened, but what is never opened
#[test]
fn the_recorded_database_is_read() -> Done {
    let (store, db) = recorded_store("install_full")?;
    let mut found = std::collections::BTreeMap::new();
    read(&store, |r| {
        macro_rules! each {
            ($table:ident, $rows:expr $(, |$row:ident| $($open:expr),+)?) => {
                for row in $rows {
                    let row = row?;
                    $(let $row = &row; $(assert!($open, stringify!($table));)+)?
                    let _ = row;
                    *found.entry(stringify!($table)).or_insert(0_i64) += 1;
                }
            };
        }
        let mut owners = vec![None];
        for profile in profiles::all(r)? {
            owners.push(Some(profile?.id));
        }
        for &owner in &owners {
            each!(
                outside_contacts,
                outside_contacts::of_profile(r, owner.map(ProfileId))?,
                |s| r.open(&s.host).is_ok()
            );
        }
        for &profile in owners.iter().flatten() {
            each!(uploads, uploads::of_profile(r, ProfileId(profile))?, |s| s
                .manifest
                .as_ref()
                .is_none_or(|v| r.open(v).is_ok()));
            each!(
                upload_files,
                upload_files::of_profile(r, ProfileId(profile))?,
                |s| r.open(&s.path).is_ok()
            );
            each!(
                jobs,
                jobs::of_profile(r, ProfileId(profile))?,
                |s| s.message.as_ref().is_none_or(|v| r.open(v).is_ok()),
                s.warnings.as_ref().is_none_or(|v| r.open(v).is_ok()),
                s.summary.as_ref().is_none_or(|v| r.open(v).is_ok()),
                s.labs.as_ref().is_none_or(|v| r.open(v).is_ok()),
                s.units.as_ref().is_none_or(|v| r.open(v).is_ok())
            );
            each!(
                import_undos,
                import_undos::of_profile(r, ProfileId(profile))?,
                |s| r.open(&s.entry).is_ok()
            );
            each!(
                sync_changes,
                sync_changes::of_profile(r, ProfileId(profile))?,
                |s| r.open(&s.previous).is_ok()
            );
            each!(
                sync_skipped,
                sync_skipped::of_profile(r, ProfileId(profile))?,
                |s| r.open(&s.detail).is_ok()
            );
            each!(connections, connections::of_profile(r, ProfileId(profile))?);
            each!(
                connect_pending,
                connect_pending::of_profile(r, ProfileId(profile))?
            );
        }
        for user in users::all(r)? {
            let user = user?.id;
            each!(
                notify_topics,
                notify_topics::of_user(r, UserId(user))?,
                |s| r.open(&s.topic).is_ok()
            );
            each!(notify_optins, notify_optins::of_user(r, UserId(user))?);
            each!(notify_sent, notify_sent::of_user(r, UserId(user))?);
            each!(news_seen, news_seen::of_user(r, UserId(user))?);
        }
        each!(backup_runs, backup_runs::all(r)?);
        each!(offsite_runs, offsite_runs::all(r)?);
        each!(offsite_copies, offsite_copies::all(r)?);
        each!(update_runs, update_runs::all(r)?);
        each!(smart_clients, smart_clients::all(r)?);
        let mut owned = Vec::new();
        owned.extend(settings::of_install(r)?);
        for &profile in owners.iter().flatten() {
            owned.extend(settings::of_profile(r, ProfileId(profile))?);
        }
        for user in users::all(r)? {
            owned.extend(settings::of_user(r, UserId(user?.id))?);
        }
        each!(settings, owned, |s| s
            .sealed
            .as_ref()
            .is_none_or(|v| r.open(v).is_ok()));
        Ok(())
    })?;
    assert_eq!(found.len(), 19);
    for (table, found) in found {
        let there = count(&db, &format!("SELECT COUNT(*) FROM {table}"))?;
        assert_eq!(found, there, "{table}");
    }
    Ok(())
}

#[test]
fn a_setting_saved_again_says_who_saved_it_and_when() -> Done {
    let (_, store, db) = new_store("resaved")?;
    let saved = |value, changed, changed_by| {
        let new = settings::Set {
            key: "k",
            value,
            changed,
            changed_by,
        };
        write(&store, |w| settings::set_user(w, UserId(1), &new))
    };
    let row = || {
        read(&store, |r| {
            let row = settings::of_user(r, UserId(1))?.pop().expect("a row")?;
            let sealed = row.sealed.as_ref().map(|s| r.open(s).expect("opens"));
            Ok((row.id, row.value, sealed, row.changed, row.changed_by))
        })
    };
    saved(text("plain"), 7, Some(1))?;
    let first = row()?;
    assert_eq!(first, (first.0, Some("plain".to_owned()), None, 7, Some(1)));
    saved(settings::Value::Sealed("hidden"), 8, Some(2))?;
    let second = (first.0, None, Some("hidden".to_owned()), 8, Some(2));
    assert_eq!(row()?, second);
    // a save that fails says so, and what was there stays
    assert_eq!(
        saved(settings::Value::Sealed("other"), 9, Some(99)),
        Err(StoreError::Constraint)
    );
    assert_eq!(row()?, second);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 1);
    Ok(())
}

#[test]
fn a_sealed_setting_is_never_saved_again_in_the_clear() -> Done {
    let (_, store, db) = new_store("kept_sealed")?;
    write(&store, |w| {
        settings::set_profile(
            w,
            ProfileId(1),
            &set_of("born", settings::Value::Sealed("x")),
        )
    })?;
    let was = stored(&db, "settings", "sealed", 1)?;
    let again = write(&store, |w| {
        settings::set_profile(w, ProfileId(1), &set_of("born", text("1990-01-01")))
    });
    assert_eq!(again, Err(StoreError::Constraint));
    assert_eq!(stored(&db, "settings", "sealed", 1)?, was);
    assert_eq!(stored(&db, "settings", "value", 1)?, Cell::Null);
    // another owner's row of that key is its own, and a cleared one is gone
    write(&store, |w| {
        settings::set_profile(w, ProfileId(2), &set_of("born", text("a")))?;
        assert!(settings::clear_profile(w, ProfileId(1), "born")?);
        settings::set_profile(w, ProfileId(1), &set_of("born", text("b")))
    })?;
    Ok(())
}

#[test]
fn a_damaged_opt_in_stops_no_other() -> Done {
    let (_, store, db) = new_store("optins")?;
    db.execute_batch(
        "INSERT INTO notify_optins(user_id, profile_id, kind, created)
             VALUES(1, 1, 'appointments', 1), (1, 1, 'results', 2), (1, 2, 'results', 3);
         UPDATE notify_optins SET created = 'x' WHERE profile_id = 1 AND kind = 'appointments'",
    )?;
    write(&store, |w| {
        let changes = [notify_optins::Change::Created(9)];
        assert!(own_optins::change(
            w,
            UserId(1),
            ProfileId(1),
            "results",
            &changes
        )?);
        assert!(own_optins::remove(w, UserId(1), ProfileId(2), "results")?);
        assert!(own_optins::remove(w, UserId(1), ProfileId(1), "results")?);
        // and the damaged one is removed like any other
        assert!(own_optins::remove(
            w,
            UserId(1),
            ProfileId(1),
            "appointments"
        )?);
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM notify_optins")?, 0);
    Ok(())
}

#[test]
fn a_column_that_is_never_opened_says_there_is_one_whatever_it_holds() -> Done {
    let (_, store, db) = new_store("unopened")?;
    sources(&db, 1, "enc:1:kept")?;
    db.execute_batch("UPDATE connections SET patient = x'00'")?;
    read(&store, |r| {
        let row = connections::get(r, ProfileId(1), 1)?.expect("the row");
        assert!(row.patient.is_some());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn what_is_kept_as_read_shows_nothing_of_itself() {
    let value = || Value::Str("made-up words".to_owned());
    for (shown, name) in [
        (format!("{:?}", Kept(value())), "Kept"),
        (format!("{:?}", KeptSpaced(value())), "KeptSpaced"),
        (format!("{:?}", KeptAscii(value())), "KeptAscii"),
        (format!("{:?}", KeptSpacedAscii(value())), "KeptSpacedAscii"),
    ] {
        assert_eq!(shown, name);
    }
}
