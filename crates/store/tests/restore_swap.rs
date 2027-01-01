//! Restoring a backup into a folder without a database: what is put there, and what is refused with nothing changed

mod backup;
mod common;
#[path = "backup/forge.rs"]
mod forge;
mod utf16;

use std::collections::BTreeMap;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

use rusqlite::Connection;
use store::backup::check::{Misnamed, Problem, Trouble, Why, check};
use store::backup::create::Made as Made_;
use store::backup::names::Listed;
use store::backup::read::{Limits, verify};
use store::backup::{BackupError, Lacks, Shortfall};
use store::error::{Refusal, StoreError};
use store::files::Folder;
use store::gate::enter;
use store::lock;
use store::open::{Options, Store};
use store::reseal::reseal;
use store::restore::journal::{PutBack, Tidied, Unfinished, kept};
use store::restore::swap::{How, Restored, Slot, prepare};
use store::restore::{Noted, Owed, RestoreError, owed};
use store::schema::Version;
use vault::key::{DataKey, Keyring};
use vault::seal::{open_field, seal, seal_field};

use backup::{
    NAME, NOW, PHOTO, RAW, UPLOAD, backup as make, keys, listing, manifest, member, members, names,
    object, open, parsed, put, recorded, text, unpacked,
};
use common::{Done, Made, Python, snapshot};
use forge::{DB, bytes_of, database, full, other, pack, resealed, rewritten, set, written};
use pycompat::json::Value;
use store::backup::manifest::manifest_digest;
use vault::manifest::mark;

const WATCH: &str = "watch-restored-20261115-120000";
const ASIDE: &str = "before-restore-20261115-120000";

/// A folder with the key of the recorded `full`, and `data` as it is before a first start
fn new_machine(test: &str) -> Made<PathBuf> {
    let root = unpacked(test, "full")?;
    fs::remove_dir_all(root.join("data"))?;
    fs::create_dir(root.join("data"))?;
    fs::copy(recorded(&format!("full/backup/{NAME}")), root.join(NAME))?;
    Ok(root)
}

/// What is known before anything is replaced
#[derive(Debug, PartialEq)]
struct Told {
    created: String,
    watch: BTreeMap<String, Slot>,
    lacks: Lacks,
    mended: bool,
}

/// Restores the backup at `path` into the folder under `root`, with the keys of `ring`
fn restored(root: &Path, path: &Path, ring: &Keyring) -> Result<(Told, Restored), RestoreError> {
    let data = root.join("data");
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let backup = verify(path, ring, &Limits::server())?;
    let ready = prepare(
        &lock,
        &Folder::new(&data),
        None,
        backup,
        How::KeepAccess,
        NOW,
    )?;
    let told = Told {
        created: ready.created().to_owned(),
        watch: ready.watch().clone(),
        lacks: ready.lacks(),
        mended: ready.indexes_mended(),
    };
    Ok((told, ready.told().swap()?.finish(|_, _| Ok(()))?))
}

/// What the folder under `root` was refused the backup at `path` for, which left nothing in it
fn refused(root: &Path, path: &Path) -> Made<RestoreError> {
    let ring = keys(root)?;
    if let Ok(backup) = verify(path, &ring, &Limits::server())
        && lock::take(&root.join("data")).is_ok()
        && !root.join("data").join(DB).exists()
    {
        // a check doesn't pass what a restore refuses
        let report = check(&backup, &Folder::new(root.join("data")));
        if report.ok {
            return Err("a check passes it".into());
        }
    }
    let before = snapshot(&root.join("data"))?;
    let Err(error) = restored(root, path, &keys(root)?) else {
        return Err("restored".into());
    };
    let mut after = snapshot(&root.join("data"))?;
    after.remove("app.lock");
    let names = |found: &BTreeMap<String, String>| -> Vec<(String, String)> {
        let files = found.iter().filter(|(name, _)| !name.is_empty());
        files.map(|(n, holds)| (n.clone(), holds.clone())).collect()
    };
    let mut before = before;
    before.remove("app.lock");
    assert_eq!(names(&after), names(&before), "{error:?}");
    // it says nothing of where it is
    let said = format!("{error} {error:?}");
    assert!(
        !said.contains("restore-") && !said.contains("target"),
        "{said}"
    );
    Ok(error)
}

/// What the backup with `sql` run on its database is refused for
fn after(root: &Path, sql: &str) -> Made<RestoreError> {
    let path = rewritten(root, |files, _| database(root, files, sql))?;
    refused(root, &path).map_err(|error| format!("{error}: {sql}").into())
}

fn wrong(problem: Problem) -> RestoreError {
    RestoreError::Wrong(problem)
}

fn no_start(refusal: Refusal) -> RestoreError {
    RestoreError::Store(refusal.into())
}

#[test]
fn a_new_machine_gets_the_servers_files_too() -> Done {
    let root = new_machine("restore_new")?;
    let data = root.join("data");
    let (told, done) = restored(&root, &root.join(NAME), &keys(&root)?)?;
    let said = manifest(&members(&root.join(NAME))?)?;
    assert_eq!(
        told,
        Told {
            created: text(object(Some(&said))?.get("created"))?.to_owned(),
            watch: [("1".to_owned(), Slot::default())].into(),
            lacks: Lacks::default(),
            mended: false,
        }
    );
    let server = done.server.ok_or("nothing of the server's")?;
    let one: Vec<&str> = server.restored.iter().map(|name| name.as_str()).collect();
    assert_eq!(one, ["server-settings.json"]);
    assert!(server.kept.is_empty() && server.failed.is_empty());
    assert_eq!((done.aside, done.watch.as_deref()), (None, Some(WATCH)));
    assert_eq!(kept(&Folder::new(&data))?, [WATCH]);

    // the files are the backup's, the receiver's in a folder of their own with 0.4.2's note
    let found = members(&root.join(NAME))?;
    for name in [UPLOAD, PHOTO] {
        assert_eq!(fs::read(data.join(name))?, member(&found, name)?.bytes);
    }
    let raw = data
        .join(WATCH)
        .join(RAW.strip_prefix("watch/").ok_or("odd")?);
    assert_eq!(fs::read(raw)?, member(&found, RAW)?.bytes);
    let note = fs::read_to_string(data.join(WATCH).join("restore.json"))?;
    assert_eq!(
        note,
        format!(
            "{{\"backup\": \"{NAME}\", \"created\": \"2026-11-15T12:00:00\", \"profiles\": [\"1\"], \"other\": []}}"
        )
    );
    assert_eq!(
        fs::read(data.join("server-settings.json"))?,
        member(&found, "server/server-settings.json")?.bytes
    );

    // it is a folder like any other: opened, and backed up again
    let store = open(&root)?;
    let again = root.join("again");
    let _done = make(&store, &data, &again)?;
    let ring = keys(&root)?;
    let report = check(
        &verify(&again.join(NAME), &ring, &Limits::server())?,
        &Folder::new(&data),
    );
    assert!(report.ok, "{:?}", report.problems);
    let files = |found: &[backup::Member]| -> Vec<String> {
        let names = names(found).into_iter();
        names
            .filter(|name| !name.starts_with("watch/"))
            .map(str::to_owned)
            .collect()
    };
    let again = members(&again.join(NAME))?;
    assert_eq!(files(&again), files(&found));
    for one in again.iter().filter(|one| one.name.starts_with("profiles/")) {
        let was = member(&found, &one.name)?;
        assert_eq!((one.mode, one.owner), (was.mode, was.owner));
        // written now, as the backup says no time of theirs
        assert!(one.mtime >= was.mtime);
    }
    Ok(())
}

#[test]
fn the_times_of_files_are_the_backups() -> Done {
    let root = new_machine("restore_times")?;
    let times = parsed(&format!("{{\"{UPLOAD}\": 1700000000123456789}}"))?;
    let path = rewritten(&root, |_, said| set(said, "times", Some(times)))?;
    let _done = restored(&root, &path, &keys(&root)?)?;
    let time = fs::metadata(root.join("data").join(UPLOAD))?.modified()?;
    let since = time.duration_since(std::time::UNIX_EPOCH)?;
    assert_eq!(since.as_nanos(), 1_700_000_000_123_456_789);
    Ok(())
}

#[test]
fn the_servers_files_go_where_its_settings_have_them() -> Done {
    let root = new_machine("restore_server")?;
    let data = root.join("data");
    let ring = keys(&root)?;
    let key = seal(ring.current(), b"made-up key")?;
    let not_ours = seal(other()?.current(), b"made-up key")?;
    // the certificate is there already, and two of these can't be the server's
    put(&data.join("tls/own.pem"), b"this folder's")?;
    let settings = |cert: &str, key: &str| {
        format!(
            "{{\"good\": {{\"HTTPS_CERT\": \"{cert}\", \"HTTPS_KEY\": \"{key}\"}}, \
             \"pending\": {{\"HTTPS_CERT\": \"../out.pem\", \"HTTPS_KEY\": \"tls/theirs.key\"}}}}"
        )
    };
    let here = fs::canonicalize(&data)?.join("tls/./own.key");
    let settings = settings("tls/own.pem", &here.to_string_lossy());
    let path = rewritten(&root, |files, _| {
        *bytes_of(files, "server/server-settings.json")? = settings.clone().into_bytes();
        for (name, bytes) in [
            ("server/tls/own.pem", b"the backup's".to_vec()),
            ("server/tls/own.key", key),
            ("server/tls/theirs.key", not_ours),
            ("server/unasked.txt", b"made up".to_vec()),
            ("server/out.pem", b"made up".to_vec()),
        ] {
            files.push((name.to_owned(), bytes));
        }
        Ok(())
    })?;
    // a file under a key that isn't here is no reason to refuse the backup
    let (_, done) = restored(&root, &path, &ring)?;
    let server = done.server.ok_or("nothing of the server's")?;
    let names = |shown: &[store::backup::Shown]| -> Vec<String> {
        shown.iter().map(|name| name.as_str().to_owned()).collect()
    };
    assert_eq!(
        names(&server.restored),
        ["server-settings.json", "tls/own.key"]
    );
    assert_eq!(names(&server.kept), ["tls/own.pem"]);
    assert_eq!(names(&server.failed), ["tls/theirs.key"]);
    assert_eq!(fs::read(data.join("tls/own.key"))?, b"made-up key");
    assert_eq!(fs::read(data.join("tls/own.pem"))?, b"this folder's");
    assert_eq!(listing(&data.join("tls"))?, ["own.key", "own.pem"]);
    assert!(!data.join("out.pem").exists() && !data.join("unasked.txt").exists());
    assert!(!root.join("out.pem").exists());
    // what couldn't be put left no folder beside
    assert!(!data.join(ASIDE).exists());
    Ok(())
}

#[test]
fn settings_never_name_a_file_of_the_stores() -> Done {
    for (case, name) in [
        "sanguity.db-journal",
        "profiles/1/made-up.key",
        "restore-under-way.json",
        "before-restore-20200101-000000/made-up.key",
        "restore-under-way.json.tmp",
        ".deleting-1/made-up.key",
        "Profiles/1/made-up.key",
        "SANGUITY.DB-wal",
        "\u{17f}anguity.db",
        // what says that a phone's restore was checked
        "ready.json",
        "Ready.JSON",
        // what the app acts on or keeps there
        "updater/request.json",
        "Updater/request.json",
        "backups/sanguity-backup-20300101-000000.tar.gz",
        "setup-code.txt",
        "SETUP-CODE.TXT.tmp",
        "APP.LOCK",
        "app.lock",
        // on another system this is a path
        r"tls\\made-up.key",
        "",
    ]
    .into_iter()
    .enumerate()
    {
        let root = new_machine(&format!("restore_names_{case}"))?;
        let settings = format!("{{\"good\": {{\"HTTPS_KEY\": \"{name}\"}}}}");
        let path = rewritten(&root, |files, _| {
            *bytes_of(files, "server/server-settings.json")? = settings.into_bytes();
            if !name.is_empty() {
                let name = name.replace(r"\\", r"\");
                files.push((format!("server/{name}"), b"made up".to_vec()));
            }
            Ok(())
        })?;
        let (_, done) = restored(&root, &path, &keys(&root)?)?;
        let server = done.server.ok_or("nothing of the server's")?;
        assert_eq!(server.restored.len(), 1, "{name}");
        assert!(server.kept.is_empty(), "{name}");
        // left out, and said: but for what is no name in the folder
        let failed: Vec<&str> = server.failed.iter().map(|name| name.as_str()).collect();
        let no_name = name.is_empty() || name.contains('\\');
        assert!(no_name == failed.is_empty() && failed.iter().all(|said| *said == name));
        let there = root.join("data").join(name.replace(r"\\", r"\"));
        assert!(fs::read(there).map_or(true, |bytes| bytes != b"made up"));
        open(&root)?;
    }
    Ok(())
}

#[test]
fn a_server_file_that_cant_be_put_is_said_and_leaves_nothing() -> Done {
    let root = new_machine("restore_server_shut")?;
    let data = root.join("data");
    let shut = data.join("tls");
    fs::create_dir(&shut)?;
    fs::set_permissions(&shut, fs::Permissions::from_mode(0o500))?;
    let settings = r#"{"good": {"HTTPS_CERT": "large.pem", "HTTPS_KEY": "tls/own.key"}}"#;
    let path = rewritten(&root, |files, _| {
        *bytes_of(files, "server/server-settings.json")? = settings.as_bytes().to_vec();
        files.push(("server/tls/own.key".to_owned(), b"made up".to_vec()));
        // more than all of a server's own files take
        files.push(("server/large.pem".to_owned(), vec![0; 24 << 20]));
        Ok(())
    })?;
    let done = restored(&root, &path, &keys(&root)?);
    fs::set_permissions(&shut, fs::Permissions::from_mode(0o700))?;
    let (_, done) = done?;
    let server = done.server.ok_or("nothing of the server's")?;
    let failed: Vec<&str> = server.failed.iter().map(|name| name.as_str()).collect();
    assert_eq!(failed, ["tls/own.key", "large.pem"]);
    assert_eq!(server.restored.len(), 1);
    assert_eq!(done.aside, None);
    assert!(!data.join(ASIDE).exists() && !data.join("large.pem").exists());
    assert_eq!(listing(&shut)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_file_changed_after_the_check_is_refused() -> Done {
    let settings = "server/server-settings.json";
    // a file with another byte at its end, and one that is gone
    let made = [
        (UPLOAD, false),
        (RAW, false),
        (settings, false),
        (PHOTO, true),
    ];
    for (case, (name, gone)) in made.into_iter().enumerate() {
        for late in [false, true] {
            let root = new_machine(&format!("restore_changed_{case}_{late}"))?;
            let data = root.join("data");
            let other = rewritten(&root, |files, _| {
                if gone {
                    files.retain(|one| one.0 != name);
                } else {
                    bytes_of(files, name)?.push(b' ');
                }
                Ok(())
            })?;
            let path = root.join(NAME);
            let ring = keys(&root)?;
            let folder = Folder::new(&data);
            let lock = lock::take(&data).map_err(StoreError::from)?;
            let backup = verify(&path, &ring, &Limits::server())?;
            let got = if late {
                let ready = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)?;
                fs::copy(&other, &path)?;
                ready.told().swap().map(drop)
            } else {
                fs::copy(&other, &path)?;
                prepare(&lock, &folder, None, backup, How::KeepAccess, NOW).map(drop)
            };
            // the receiver's was read, and left for it, before the swap
            if late && name == RAW {
                got?;
                continue;
            }
            let Err(RestoreError::Backup(BackupError::Changed(said))) = got else {
                return Err(format!("{name} {late}: {got:?}").into());
            };
            assert_eq!(said.as_str(), name);
            assert_eq!(listing(&data)?, ["app.lock"], "{name} {late}");
        }
    }
    Ok(())
}

#[test]
fn a_database_with_long_values_is_restored() -> Done {
    let root = new_machine("restore_long")?;
    let sql = "UPDATE document_text SET body = hex(zeroblob(100000))";
    let path = rewritten(&root, |files, _| database(&root, files, sql))?;
    let _done = restored(&root, &path, &keys(&root)?)?;
    Ok(())
}

#[test]
fn a_folder_with_a_database_is_restored_over_with_its_access_kept() -> Done {
    let root = unpacked("restore_todays", "full")?;
    let data = root.join("data");
    let path = recorded(&format!("full/backup/{NAME}"));
    let (_, done) = restored(&root, &path, &keys(&root)?)?;
    assert!(done.facts.kept);
    assert_eq!(done.facts.why, None);
    // today's database is set aside whole
    assert!(data.join(DB).is_file() && data.join(ASIDE).join(DB).is_file());
    Ok(())
}

#[test]
fn a_rollback_of_a_backup_no_update_made_is_refused() -> Done {
    // the way back from an update needs its database
    let root = new_machine("restore_rollback")?;
    let data = root.join("data");
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let ring = keys(&root)?;
    // 0.4.2's backup with the mark that this program would have given it
    let (files, mut said) = full()?;
    set(&mut said, "seal", None)?;
    let digest = manifest_digest(&said);
    let mut bytes = [0; 32];
    for (at, byte) in bytes.iter_mut().enumerate() {
        *byte = u8::from_str_radix(digest.get(2 * at..2 * at + 2).ok_or("short")?, 16)?;
    }
    set(&mut said, "mark", Some(Value::Str(mark(&ring, &bytes))))?;
    resealed(&mut said, &ring)?;
    let path = root.join("marked.tar.gz");
    pack(&path, &files, Some(&written(&said)))?;
    let backup = verify(&path, &ring, &Limits::server())?;
    let got = prepare(&lock, &Folder::new(&data), None, backup, How::Rollback, NOW);
    assert_eq!(got.err(), Some(RestoreError::NothingToGoBackFrom));
    assert_eq!(listing(&data)?, ["app.lock"]);
    Ok(())
}

#[test]
fn a_second_copy_of_the_app_keeps_a_restore_out() -> Done {
    let root = new_machine("restore_running")?;
    let app = Python::app(&root.join("data"))?;
    let error = refused(&root, &root.join(NAME))?;
    assert_eq!(error, no_start(Refusal::PythonRunning));
    app.end()
}

#[test]
fn older_newer_and_unsettled_backups_are_refused() -> Done {
    let root = new_machine("restore_versions")?;
    let of = |schema: &str| -> Made<RestoreError> {
        let schema = parsed(schema)?;
        let path = rewritten(&root, |_, said| set(said, "schema", Some(schema)))?;
        refused(&root, &path)
    };
    assert_eq!(of("77")?, wrong(Problem::Older(77)));
    assert_eq!(of("79")?, wrong(Problem::Newer(79)));
    // the database says another version than the manifest
    assert_eq!(
        after(&root, "PRAGMA user_version = 77")?,
        wrong(Problem::WrongVersion)
    );
    assert_eq!(
        after(&root, "PRAGMA user_version = 79")?,
        wrong(Problem::Newer(79))
    );
    assert_eq!(
        after(&root, "DELETE FROM meta WHERE k = 'ready_for_0.5.0'")?,
        no_start(Refusal::NotSettled)
    );
    Ok(())
}

#[test]
fn a_database_no_start_would_take_is_refused() -> Done {
    let root = new_machine("restore_foreign")?;
    let trigger = "CREATE TRIGGER made_up AFTER DELETE ON sessions BEGIN DELETE FROM users; END";
    assert_eq!(after(&root, trigger)?, wrong(Problem::Foreign(1)));
    assert!(matches!(
        after(&root, "DROP TABLE csv_maps")?,
        RestoreError::Store(StoreError::Refused(Refusal::Missing(_)))
    ));
    assert_eq!(
        after(&root, "UPDATE journal_photos SET file = '../../escape'")?,
        wrong(Problem::Misnamed(vec![Misnamed::Photo]))
    );
    // a rule of a table broken, which an index made again doesn't mend
    assert_eq!(
        after(
            &root,
            "PRAGMA ignore_check_constraints = 1; UPDATE uploads SET state = 'made-up'"
        )?,
        wrong(Problem::DatabaseDamaged)
    );
    assert_eq!(
        after(&root, "UPDATE connections SET state = 'active'")?,
        no_start(Refusal::ConnectedSources(1))
    );
    assert_eq!(
        after(&root, "DELETE FROM meta WHERE k = 'pepper'")?,
        no_start(Refusal::NoPepper)
    );
    let theirs = seal_field(other()?.current(), "made up")?;
    assert_eq!(
        after(
            &root,
            &format!("UPDATE meta SET v = '{theirs}' WHERE k = 'pepper'")
        )?,
        wrong(Problem::DatabaseKey)
    );
    // two things under a key that isn't here, where one may be a value that only looks sealed
    assert_eq!(
        after(&root, &format!("UPDATE events SET detail = '{theirs}'"))?,
        wrong(Problem::OtherKey)
    );
    let path = rewritten(&root, |files, _| {
        *bytes_of(files, DB)? = b"made up".to_vec();
        Ok(())
    })?;
    assert_eq!(refused(&root, &path)?, wrong(Problem::DatabaseUnreadable));
    // files of a profile the database never made
    let path = rewritten(&root, |files, _| {
        files.push((
            "profiles/99/insurance/made-up.img".to_owned(),
            b"x".to_vec(),
        ));
        Ok(())
    })?;
    assert_eq!(refused(&root, &path)?, no_start(Refusal::UnknownFolders(1)));
    Ok(())
}

#[test]
fn a_database_sqlite_only_reads_is_refused() -> Done {
    let root = new_machine("restore_only_read")?;
    // the version of its format that a writer has to know, in the file's header
    let path = rewritten(&root, |files, _| {
        let version = bytes_of(files, DB)?.get_mut(18).ok_or("no header")?;
        *version = 3;
        Ok(())
    })?;
    assert_eq!(refused(&root, &path)?, wrong(Problem::DatabaseReadOnly));
    let ring = keys(&root)?;
    let backup = verify(&path, &ring, &Limits::server())?;
    let report = check(&backup, &Folder::new(root.join("data")));
    assert_eq!(report.problems, [Problem::DatabaseReadOnly]);
    Ok(())
}

#[test]
fn rows_of_a_profile_that_was_never_given_out_are_refused() -> Done {
    let root = new_machine("restore_never_given")?;
    let given = "(SELECT seq FROM sqlite_sequence WHERE name = 'profiles')";
    let of = |table: &str, add: u8| {
        format!(
            "PRAGMA foreign_keys = OFF; \
             UPDATE {table} SET profile_id = {given} + {add} \
             WHERE rowid = (SELECT MIN(rowid) FROM {table})"
        )
    };
    for table in ["activity", "events", "imports"] {
        assert_eq!(
            after(&root, &of(table, 1))?,
            wrong(Problem::NeverGiven(1)),
            "{table}"
        );
    }
    // one that is gone was given out, the highest too: its lines are still in the activity log
    let sql = format!(
        "UPDATE sqlite_sequence SET seq = seq + 1 WHERE name = 'profiles'; {}",
        of("activity", 0)
    );
    let path = rewritten(&root, |files, _| database(&root, files, &sql))?;
    let _done = restored(&root, &path, &keys(&root)?)?;
    // the count of what was given out is no whole number, or there are two of one
    let root = new_machine("restore_odd_count")?;
    for sql in [
        "UPDATE sqlite_sequence SET seq = 'x' WHERE name = 'users'",
        "UPDATE sqlite_sequence SET seq = 4.5 WHERE name = 'users'",
        "INSERT INTO sqlite_sequence VALUES('users', 1000)",
    ] {
        assert_eq!(after(&root, sql)?, wrong(Problem::NeverGiven(1)), "{sql}");
    }
    Ok(())
}

#[test]
fn rows_of_accounts_and_imports_to_come_are_refused() -> Done {
    let root = new_machine("restore_to_come")?;
    let next =
        |table: &str| format!("(SELECT seq + 1 FROM sqlite_sequence WHERE name = '{table}')");
    let off = "PRAGMA foreign_keys = OFF;";
    let first = |table: &str| format!("rowid = (SELECT MIN(rowid) FROM {table})");
    let (user, import, upload) = (next("users"), next("imports"), next("uploads"));
    for sql in [
        format!("INSERT INTO memberships VALUES({user}, 1, 'owner')"),
        format!(
            "UPDATE passkeys SET user_id = {user} WHERE {}",
            first("passkeys")
        ),
        format!(
            "UPDATE sync_removed SET import_id = {import} WHERE {}",
            first("sync_removed")
        ),
        format!(
            "UPDATE upload_files SET upload_id = {upload} WHERE {}",
            first("upload_files")
        ),
        // these name an import without the schema saying so
        format!(
            "UPDATE import_undos SET import_id = {import} WHERE {}",
            first("import_undos")
        ),
        format!(
            "UPDATE latest_seen SET import_id = {import} WHERE {}",
            first("latest_seen")
        ),
        format!(
            "UPDATE news_seen SET import_id = {import} WHERE {}",
            first("news_seen")
        ),
        format!(
            "UPDATE csv_maps SET import_id = {import} WHERE {}",
            first("csv_maps")
        ),
        format!(
            "UPDATE unit_choices SET import_id = {import} WHERE {}",
            first("unit_choices")
        ),
        // nothing was ever given out where there is no count
        "DELETE FROM sqlite_sequence WHERE name = 'users'; \
         INSERT INTO memberships VALUES(1000, 1, 'owner')"
            .to_owned(),
    ] {
        assert_eq!(
            after(&root, &format!("{off}{sql}"))?,
            wrong(Problem::NeverGiven(1)),
            "{sql}"
        );
    }
    // one of something that is gone, or that is there above the count
    for sql in [
        format!(
            "UPDATE sqlite_sequence SET seq = seq + 1 WHERE name = 'users'; \
             INSERT INTO memberships VALUES({user} - 1, 1, 'owner')"
        ),
        "UPDATE sqlite_sequence SET seq = 1 WHERE name = 'users'".to_owned(),
    ] {
        let path = rewritten(&root, |files, _| {
            database(&root, files, &format!("{off}{sql}"))
        })?;
        fs::remove_dir_all(root.join("data"))?;
        fs::create_dir(root.join("data"))?;
        let _done =
            restored(&root, &path, &keys(&root)?).map_err(|error| format!("{sql}: {error:?}"))?;
    }
    Ok(())
}

#[test]
fn a_document_outside_its_profiles_folder_is_refused() -> Done {
    let root = new_machine("restore_documents")?;
    let ring = keys(&root)?;
    let data = fs::canonicalize(root.join("data"))?;
    let data = data.to_string_lossy();
    let of = |path: &str| -> Made<String> {
        let sealed = seal_field(ring.current(), path)?;
        Ok(format!(
            "UPDATE documents SET path = '{sealed}' WHERE profile_id = 1 \
             AND rowid = (SELECT MIN(rowid) FROM documents WHERE profile_id = 1)"
        ))
    };
    let plain = "UPDATE documents SET path = '/etc/hostname' \
                 WHERE rowid = (SELECT MIN(rowid) FROM documents)";
    let blob = "UPDATE documents SET path = x'00' \
                WHERE rowid = (SELECT MIN(rowid) FROM documents)";
    for sql in [
        plain.to_owned(),
        blob.to_owned(),
        of(&format!("{data}/profiles/2/uploads/2/made-up"))?,
        of(&format!("{data}/profiles/1/../2/uploads/2/made-up"))?,
        of(&format!("{data}/Profiles/2/uploads/2/made-up"))?,
        of(&format!("{data}/profiles/.deleting-2/made-up"))?,
        of(&format!("{data}/profiles/11/made-up"))?,
    ] {
        assert_eq!(
            after(&root, &sql)?,
            wrong(Problem::DocumentPaths(1)),
            "{sql}"
        );
    }
    for sql in [
        of(&format!("{data}/profiles/1/uploads/1/made-up"))?,
        of(&format!("{data}/build/made-up.pdf"))?,
        // somebody's own export, and where the folder was on another machine
        of("/records/profiles/2/made-up.pdf")?,
    ] {
        let path = rewritten(&root, |files, _| database(&root, files, &sql))?;
        fs::remove_dir_all(root.join("data"))?;
        fs::create_dir(root.join("data"))?;
        let _done = restored(&root, &path, &ring).map_err(|error| format!("{sql}: {error:?}"))?;
    }
    Ok(())
}

#[test]
fn a_server_file_may_have_the_name_of_what_the_receiver_takes_its_data_by() -> Done {
    let root = new_machine("restore_server_name")?;
    let path = rewritten(&root, |files, _| {
        files.push(("server/restore.json".to_owned(), b"made up".to_vec()));
        Ok(())
    })?;
    assert!(verify(&path, &keys(&root)?, &Limits::server()).is_ok());
    Ok(())
}

#[test]
fn a_session_the_activity_log_names_is_never_given_again() -> Done {
    let first = "rowid = (SELECT MIN(rowid) FROM activity)";
    let ask = "SELECT seq FROM sqlite_sequence WHERE name = 'sessions'";
    // going back from an update brings 0.4.2's older database newer lines
    for (sql, wanted) in [
        (
            format!("UPDATE activity SET session_id = 5000 WHERE {first}"),
            5000,
        ),
        (
            format!(
                "DELETE FROM sqlite_sequence WHERE name = 'sessions'; \
                 UPDATE activity SET session_id = 5000 WHERE {first}"
            ),
            5000,
        ),
        // the count is ahead of the log
        (
            format!(
                "UPDATE sqlite_sequence SET seq = 7000 WHERE name = 'sessions'; \
                 UPDATE activity SET session_id = 5000 WHERE {first}"
            ),
            7000,
        ),
        (
            format!(
                "UPDATE sqlite_sequence SET seq = 7000 WHERE name = 'sessions'; \
                 UPDATE activity SET session_id = 8000.5 WHERE {first}"
            ),
            7000,
        ),
        // no numbers that are ever come to: a count of them would let nobody sign in
        (
            format!(
                "UPDATE sqlite_sequence SET seq = 7000 WHERE name = 'sessions'; \
                 UPDATE activity SET session_id = 9223372036854775807 WHERE {first}; \
                 UPDATE activity SET session_id = 'x' WHERE rowid = (SELECT MAX(rowid) FROM activity)"
            ),
            7000,
        ),
    ] {
        let root = new_machine("restore_sessions")?;
        let path = rewritten(&root, |files, _| database(&root, files, &sql))?;
        let _done = restored(&root, &path, &keys(&root)?)?;
        let db = Connection::open(root.join("data").join(DB))?;
        let mut rows = db.prepare(ask)?;
        let counts = rows.query_map([], |row| row.get(0))?;
        let counts: Vec<i64> = counts.collect::<Result<_, _>>()?;
        assert_eq!(counts, [wanted], "{sql}");
    }
    Ok(())
}

#[test]
fn an_index_or_a_trigger_that_is_gone_is_made_again() -> Done {
    let root = new_machine("restore_made_again")?;
    let sql = "DROP TRIGGER visit_prep_items_unshared; DROP INDEX look_marks_target; \
               DROP INDEX sessions_user";
    let path = rewritten(&root, |files, _| database(&root, files, sql))?;
    let data = root.join("data");
    {
        let ring = keys(&root)?;
        let lock = lock::take(&data).map_err(StoreError::from)?;
        let backup = verify(&path, &ring, &Limits::server())?;
        let ready = prepare(
            &lock,
            &Folder::new(&data),
            None,
            backup,
            How::KeepAccess,
            NOW,
        )?;
        let mut again = ready.made_again().to_vec();
        again.sort_unstable();
        assert_eq!(
            again,
            [
                "look_marks_target",
                "sessions_user",
                "visit_prep_items_unshared"
            ]
        );
        let _done = ready.told().swap()?.finish(|_, _| Ok(()))?;
    }
    let objects = |path: &Path| -> Made<Vec<(String, String)>> {
        let db = Connection::open(path)?;
        let mut rows = db.prepare(
            "SELECT name, sql FROM sqlite_master WHERE type IN ('index', 'trigger') \
             AND sql IS NOT NULL ORDER BY name",
        )?;
        let found = rows.query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    let whole = root.join("whole.db");
    fs::write(&whole, &member(&members(&root.join(NAME))?, DB)?.bytes)?;
    let (has, had) = (objects(&data.join(DB))?, objects(&whole)?);
    let names = |of: &[(String, String)]| -> Vec<String> {
        of.iter().map(|(name, _)| name.clone()).collect()
    };
    assert_eq!(names(&has), names(&had));

    // two rows of what may be there once: neither can be told to be the right one
    let root = new_machine("restore_twice")?;
    // as many rows as there were: nothing but the index tells of it, to a check either
    let one_uid = "DROP INDEX profiles_uid; UPDATE profiles SET uid = 'x'";
    assert_eq!(after(&root, one_uid)?, wrong(Problem::DatabaseDamaged));
    let twice = "DROP INDEX csv_maps_lookup; UPDATE csv_maps SET lookup = 'x'; \
                 INSERT INTO csv_maps(profile_id, lookup, mapping, created) \
                 SELECT profile_id, lookup, mapping, created FROM csv_maps";
    assert_eq!(after(&root, twice)?, wrong(Problem::DatabaseDamaged));
    Ok(())
}

#[test]
fn a_receivers_database_that_couldnt_be_asked_is_left_out() -> Done {
    let root = new_machine("restore_unasked")?;
    let ring = keys(&root)?;
    let sound = "CREATE TABLE samples(v); INSERT INTO samples VALUES(1)";
    let path = with_receivers(&root, Some(sound), &ring)?;
    let small = Limits {
        watch_db: 16,
        ..Limits::server()
    };
    let short = Limits {
        watch_time: std::time::Duration::ZERO,
        ..Limits::server()
    };
    for (limits, why) in [(small, Why::TooLarge), (short, Why::TookTooLong)] {
        let root = new_machine("restore_unasked_into")?;
        let data = root.join("data");
        let lock = lock::take(&data).map_err(StoreError::from)?;
        let backup = verify(&path, &ring, &limits)?;
        let ready = prepare(
            &lock,
            &Folder::new(&data),
            None,
            backup,
            How::KeepAccess,
            NOW,
        )?;
        let one = ready.watch().get("1").ok_or("no slot")?.clone();
        assert_eq!(one.trouble, Some(Trouble::Uncounted(why)));
        assert!(one.lacks.database);
        let done = ready.told().swap()?.finish(|_, _| Ok(()))?;
        let watch = data.join(done.watch.ok_or("no folder")?);
        assert!(!watch.join("profiles/1/watch.db").exists());
    }
    Ok(())
}

#[test]
fn every_recorded_backup_is_restored() -> Done {
    for case in [
        "new",
        "full",
        "old-0.2.0",
        "old-0.2.1",
        "old-0.3.0",
        "old-0.3.7",
        "old-0.4.0",
    ] {
        let root = unpacked(&format!("restore_recorded_{case}"), case)?;
        fs::remove_dir_all(root.join("data"))?;
        fs::create_dir(root.join("data"))?;
        let path = recorded(&format!("{case}/backup/{NAME}"));
        let _done =
            restored(&root, &path, &keys(&root)?).map_err(|error| format!("{case}: {error:?}"))?;
        open(&root).map_err(|error| format!("{case}: {error}"))?;
    }
    Ok(())
}

#[test]
fn a_backup_that_isnt_this_installs_is_refused() -> Done {
    let root = new_machine("restore_other_key")?;
    let path = root.join(NAME);
    let data = root.join("data");
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let ring = other()?;
    assert!(matches!(
        verify(&path, &ring, &Limits::server()).err(),
        Some(BackupError::OtherKey)
    ));
    drop(lock);
    // cut short
    let bytes = fs::read(&path)?;
    fs::write(&path, bytes.get(..bytes.len() / 2).ok_or("empty")?)?;
    assert!(matches!(refused(&root, &path)?, RestoreError::Backup(_)));
    Ok(())
}

#[test]
fn an_index_that_lacks_a_row_is_made_again() -> Done {
    let root = new_machine("restore_index")?;
    let path = rewritten(&root, |files, _| {
        let inside = root.join("inside.db");
        fs::write(&inside, bytes_of(files, DB)?.as_slice())?;
        let db = Connection::open(&inside)?;
        let sql = "SELECT sql FROM sqlite_master WHERE name = 'sessions_user'";
        let made: String = db.query_row(sql, [], |row| row.get(0))?;
        // made as one of no rows, and then said to be the whole one
        db.execute_batch(&format!(
            "DROP INDEX sessions_user; {made} WHERE user_id < 0; PRAGMA writable_schema = ON"
        ))?;
        db.execute(
            "UPDATE sqlite_master SET sql = ?1 WHERE name = 'sessions_user'",
            [made],
        )?;
        drop(db);
        *bytes_of(files, DB)? = fs::read(&inside)?;
        Ok(())
    })?;
    let (told, _) = restored(&root, &path, &keys(&root)?)?;
    assert!(told.mended);
    let db = Connection::open(root.join("data").join(DB))?;
    let sound: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    assert_eq!(sound, "ok");
    Ok(())
}

#[test]
fn a_backup_under_an_older_key_says_it_needs_sealing_again() -> Done {
    let root = new_machine("restore_older_key")?;
    // the recorded key: the bytes 0 to 31
    let mut old = [0; 32];
    (0..).zip(&mut old).for_each(|(byte, to)| *to = byte);
    let ring = Keyring::handed_over(vec![
        DataKey::from_bytes([0x5a; 32]),
        DataKey::from_bytes(old),
    ])?;
    let (_, done) = restored(&root, &root.join(NAME), &ring)?;
    assert!(done.needs_resealing);
    let (_, done) = {
        let root = new_machine("restore_same_key")?;
        restored(&root, &root.join(NAME), &keys(&root)?)?
    };
    assert!(!done.needs_resealing);
    Ok(())
}

/// The backup with a receiver's database made by `sql`, or bytes that are none, in slot 1
fn with_receivers(root: &Path, sql: Option<&str>, ring: &Keyring) -> Made<PathBuf> {
    let made = root.join("receivers.db");
    if made.exists() {
        fs::remove_file(&made)?;
    }
    let mut bytes = b"made up".to_vec();
    if let Some(sql) = sql {
        Connection::open(&made)?.execute_batch(sql)?;
        bytes = fs::read(&made)?;
    }
    let sealed = seal(ring.current(), &bytes)?;
    rewritten(root, |files, said| {
        files.push(("watch/profiles/1/watch.db".to_owned(), sealed));
        let left = parsed(r#"{"1": {"uploads": 2}, "2": {"database": true}}"#)?;
        set(said, "watch_left_out", Some(left))
    })
}

#[test]
fn the_receivers_data_is_handed_over_and_what_it_lacks_said() -> Done {
    let ring = keys(&new_machine("restore_receiver")?)?;
    let sound = "CREATE TABLE samples(v); INSERT INTO samples VALUES(1)";
    let foreign = "CREATE TABLE samples(v); \
                   CREATE TRIGGER g AFTER INSERT ON samples BEGIN DELETE FROM samples; END";
    let long = format!(
        "CREATE TABLE samples(v); CREATE TRIGGER g AFTER INSERT ON samples BEGIN \
         DELETE FROM samples WHERE v = '{}'; END",
        "x".repeat(20_000)
    );
    let damaged = "CREATE TABLE samples(v); INSERT INTO samples VALUES(1); \
                   CREATE INDEX lost ON samples(v) WHERE v < 0; PRAGMA writable_schema = ON; \
                   UPDATE sqlite_master SET sql = 'CREATE INDEX lost ON samples(v)' WHERE name = 'lost'";
    let slot = "1".to_owned();
    for (sql, there, trouble) in [
        (Some(sound), true, None),
        (
            Some(foreign),
            false,
            Some(Problem::WatchForeign { slot: slot.clone() }),
        ),
        // neither can be told to be the receiver's
        (
            Some(long.as_str()),
            false,
            Some(Problem::WatchUnreadable { slot: slot.clone() }),
        ),
        (
            None,
            false,
            Some(Problem::WatchUnreadable { slot: slot.clone() }),
        ),
        (
            Some(damaged),
            true,
            Some(Problem::WatchDamaged { slot: slot.clone() }),
        ),
    ] {
        let root = new_machine("restore_receiver")?;
        let path = with_receivers(&root, sql, &ring)?;
        let (told, done) = restored(&root, &path, &ring)?;
        let watch = root.join("data").join(done.watch.ok_or("no folder")?);
        assert_eq!(watch.join("profiles/1/watch.db").exists(), there, "{sql:?}");
        let one = told.watch.get("1").ok_or("no slot")?;
        let lacks = Shortfall {
            database: !there,
            uploads: 2,
            ..Shortfall::default()
        };
        assert_eq!(one.lacks, lacks, "{sql:?}");
        assert_eq!(one.trouble, trouble.map(Trouble::Wrong), "{sql:?}");
        // one the backup has nothing of is said too
        assert!(told.watch.get("2").ok_or("no slot")?.lacks.database);
        assert!(watch.join("restore.json").exists());
    }
    Ok(())
}

#[test]
fn a_backup_without_the_receivers_leaves_its_data_alone() -> Done {
    let root = new_machine("restore_no_receiver")?;
    put(&root.join("data/watch/profiles/1/watch.db"), b"today's")?;
    let path = rewritten(&root, |files, said| {
        files.retain(|one| !one.0.starts_with("watch/"));
        set(said, "watch", None)
    })?;
    let (told, done) = restored(&root, &path, &keys(&root)?)?;
    assert!(told.watch.is_empty() && done.watch.is_none());
    let left = fs::read(root.join("data/watch/profiles/1/watch.db"))?;
    assert_eq!(left, b"today's");
    Ok(())
}

#[test]
fn files_the_database_names_and_the_backup_lacks_are_said() -> Done {
    let root = new_machine("restore_lacks")?;
    let path = rewritten(&root, |files, _| {
        files.retain(|one| one.0 != PHOTO);
        Ok(())
    })?;
    let (told, _) = restored(&root, &path, &keys(&root)?)?;
    let lacks = Lacks {
        photos: 1,
        ..Lacks::default()
    };
    assert_eq!(told.lacks, lacks);
    Ok(())
}

#[test]
fn a_restore_ends_with_its_callers_last_write() -> Done {
    let root = new_machine("restore_last")?;
    let data = root.join("data");
    let ring = keys(&root)?;
    let folder = Folder::new(&data);
    {
        let lock = lock::take(&data).map_err(StoreError::from)?;
        let backup = verify(&root.join(NAME), &ring, &Limits::server())?;
        let ready = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)?;
        let done = ready.told().swap()?.finish(|write, facts| {
            assert_eq!((facts.kept, facts.sessions), (false, 2));
            write.after_commit(|| std::panic::resume_unwind(Box::new("made up")));
            Ok(())
        })?;
        // saved whatever a closure does
        assert!(done.hook_failed);
    }
    open(&root)?;
    // the rows are the backup's, opened by its key
    let db = Connection::open(data.join(DB))?;
    let pepper: String = db.query_row("SELECT v FROM meta WHERE k = 'pepper'", [], |row| {
        row.get(0)
    })?;
    assert!(!open_field(&ring, &pepper)?.is_empty());
    Ok(())
}

/// The recorded backup with `sql` run on its database, and with no counts of rows for a mark that is added to miss
fn with_sql(root: &Path, sql: &str) -> Made<PathBuf> {
    rewritten(root, |files, said| {
        database(root, files, sql)?;
        set(said, "counts", None)
    })
}

/// The key of the recorded `full`: the bytes 0 to 31
fn recorded_key() -> DataKey {
    let mut key = [0; 32];
    (0..).zip(&mut key).for_each(|(byte, to)| *to = byte);
    DataKey::from_bytes(key)
}

/// A value under a key that the recorded ring lacks
fn lost() -> Made<String> {
    Ok(seal_field(other()?.current(), "made up")?)
}

/// `columns` of one event set to `value`
fn one_event(columns: &[&str], value: &str) -> String {
    let set: Vec<String> = columns.iter().map(|c| format!("{c} = '{value}'")).collect();
    let set = set.join(", ");
    format!("UPDATE events SET {set} WHERE rowid = (SELECT MIN(rowid) FROM events);")
}

fn a_mark(name: &str, value: &str) -> String {
    format!("INSERT OR REPLACE INTO meta(k, v) VALUES('{name}', '{value}');")
}

/// What a check of the backup at `path` against the folder under `root` found
fn checked(root: &Path, path: &Path) -> Made<Vec<Problem>> {
    let ring = keys(root)?;
    let backup = verify(path, &ring, &Limits::server())?;
    Ok(check(&backup, &Folder::new(root.join("data"))).problems)
}

/// What a start and a resealing of the folder under `root` leave
fn started(root: &Path) -> Made<u64> {
    let data = root.join("data");
    let passed = enter(&data, Some(&keys(root)?)).map_err(StoreError::from)?;
    let store = Store::open(passed, keys(root)?, Options::server(0, Version::FIRST))?;
    Ok(reseal(&store, &data.join("build"), |_| {})?.left)
}

#[test]
fn one_row_under_a_lost_key_is_taken_by_all() -> Done {
    for (name, columns) in [("both", &["body", "detail"][..]), ("one", &["body"][..])] {
        let sql = one_event(columns, &lost()?);
        for (over, root) in [
            ("new", new_machine(&format!("restore_lost_new_{name}"))?),
            (
                "today",
                unpacked(&format!("restore_lost_today_{name}"), "full")?,
            ),
        ] {
            let path = with_sql(&root, &sql)?;
            assert_eq!(checked(&root, &path)?, Vec::new(), "{name} {over}");
            let _done = restored(&root, &path, &keys(&root)?)?;
            if over == "new" {
                assert_eq!(started(&root)?, 1, "{name}");
            }
        }
    }
    Ok(())
}

#[test]
fn a_row_and_a_note_under_one_lost_key_are_refused() -> Done {
    let sql = one_event(&["body"], &lost()?) + &a_mark("cycle_owed", &lost()?);
    let root = new_machine("restore_lost_two")?;
    assert_eq!(
        refused(&root, &with_sql(&root, &sql)?)?,
        wrong(Problem::OtherKey)
    );
    let root = unpacked("restore_lost_two_today", "full")?;
    let path = with_sql(&root, &sql)?;
    assert_eq!(checked(&root, &path)?, [Problem::OtherKey]);
    assert_eq!(refused(&root, &path)?, wrong(Problem::OtherKey));
    Ok(())
}

/// A value sealed with `key` in each place that no lost key stops a start over, and the notes
fn quiet_places(key: &DataKey) -> Made<[(&'static str, String); 4]> {
    let value = seal_field(key, "made up")?;
    let row = seal_field(&recorded_key(), &format!(r#"{{"body": "{value}"}}"#))?;
    Ok([
        ("note", a_mark("cycle_owed", &value)),
        ("password", a_mark("phone.password", &value)),
        (
            "aside",
            a_mark("cycle_owed_unread", &format!(r#"["{value}"]"#)),
        ),
        ("inside", format!("UPDATE sync_removed SET row = '{row}';")),
    ])
}

#[test]
fn whatever_is_under_an_older_key_needs_sealing_again() -> Done {
    let ring = || Keyring::handed_over(vec![recorded_key(), DataKey::from_bytes([0x5a; 32])]);
    for (name, sql) in quiet_places(other()?.current())? {
        let root = new_machine(&format!("restore_older_{name}"))?;
        let path = with_sql(&root, &sql)?;
        let (_, done) = restored(&root, &path, &ring()?)?;
        assert!(done.needs_resealing, "{name}");
    }
    Ok(())
}

#[test]
fn what_stops_no_start_stops_no_restore() -> Done {
    // beside one event under the same lost key: none of these is a second thing, but for the notes
    for (name, sql) in quiet_places(other()?.current())? {
        if name == "note" {
            continue;
        }
        let root = new_machine(&format!("restore_quiet_{name}"))?;
        let sql = sql + &one_event(&["body"], &lost()?);
        let path = with_sql(&root, &sql)?;
        assert_eq!(checked(&root, &path)?, Vec::new(), "{name}");
        let _done = restored(&root, &path, &keys(&root)?)?;
        started(&root)?;
    }
    Ok(())
}

#[test]
fn a_check_says_a_flag_that_a_restore_without_todays_accounts_refuses() -> Done {
    let sql = "UPDATE users SET disabled = 2";
    let root = new_machine("restore_flags")?;
    assert_eq!(after(&root, sql)?, wrong(Problem::Flags));
    // over a settled folder of this install today's accounts stay, and nothing is refused
    let root = unpacked("restore_flags_today", "full")?;
    let path = with_sql(&root, sql)?;
    assert_eq!(checked(&root, &path)?, Vec::new());
    // as it is while the app has the folder
    let data = root.join("data");
    let passed = enter(&data, Some(&keys(&root)?)).map_err(StoreError::from)?;
    let app = Store::open(passed, keys(&root)?, Options::server(0, Version::FIRST))?;
    assert_eq!(checked(&root, &path)?, Vec::new());
    drop(app);
    let _done = restored(&root, &path, &keys(&root)?)?;
    // over a database that is not one, nothing of today's is kept
    let root = unpacked("restore_flags_unreadable", "full")?;
    let path = with_sql(&root, sql)?;
    fs::write(root.join("data").join(DB), b"made up")?;
    assert_eq!(checked(&root, &path)?, [Problem::Flags]);
    let lock = lock::take(&root.join("data")).map_err(StoreError::from)?;
    let ring = keys(&root)?;
    let backup = verify(&path, &ring, &Limits::server())?;
    let folder = Folder::new(root.join("data"));
    let refused = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW).err();
    assert_eq!(refused, Some(wrong(Problem::Flags)));
    Ok(())
}

#[test]
fn what_a_restore_still_owes_comes_back_and_can_be_asked() -> Done {
    let ring = keys(&new_machine("restore_owed_ring")?)?;
    let sealed = |text: &str| seal_field(ring.current(), text);
    let cases = [
        (
            "both",
            a_mark("cycle_restored", &sealed("[2, 1]")?)
                + &a_mark("cycle_owed", &sealed(r#"{"3": null, "1": [1, 2, 3]}"#)?),
            Noted::Profiles(vec![1, 2]),
            Noted::Profiles(vec![1, 3]),
        ),
        // as the first that noted it kept what is owed
        (
            "list",
            a_mark("cycle_owed", &sealed("[4]")?),
            Noted::Nothing,
            Noted::Profiles(vec![4]),
        ),
        (
            "unread",
            a_mark("cycle_restored", "made up") + &a_mark("cycle_owed", &sealed("7")?),
            Noted::Unread,
            Noted::Unread,
        ),
        // a list of more values than are read
        (
            "long",
            a_mark("cycle_owed", &sealed(&ones(1_300_001))?),
            Noted::Nothing,
            Noted::Unread,
        ),
        (
            "lost",
            a_mark("cycle_owed", &lost()?),
            Noted::Nothing,
            Noted::Unread,
        ),
    ];
    for (name, sql, cycle_restored, cycle_owed) in cases {
        let root = new_machine(&format!("restore_owed_{name}"))?;
        let (_, done) = restored(&root, &with_sql(&root, &sql)?, &ring)?;
        let want = Owed {
            cycle_restored,
            cycle_owed,
        };
        assert_eq!(done.owed, want, "{name}");
        // and a start asks the folder
        let data = root.join("data");
        let passed = enter(&data, Some(&ring)).map_err(StoreError::from)?;
        let store = Store::open(passed, keys(&root)?, Options::server(0, Version::FIRST))?;
        assert_eq!(store.read(owed)?, want, "{name}");
    }
    // a last write that does it takes the note away, and then nothing is owed
    let root = new_machine("restore_owed_done")?;
    let path = with_sql(&root, &a_mark("cycle_restored", &sealed("[1]")?))?;
    let data = root.join("data");
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let backup = verify(&path, &ring, &Limits::server())?;
    let folder = Folder::new(&data);
    let ready = prepare(&lock, &folder, None, backup, How::KeepAccess, NOW)?;
    let done = ready
        .told()
        .swap()?
        .finish(|write, _| write.meta_set("cycle_restored", None))?;
    assert_eq!(done.owed, Owed::default());
    Ok(())
}

#[test]
fn no_debug_of_what_was_done_names_a_file() -> Done {
    let root = new_machine("restore_debug")?;
    let (_, done) = restored(&root, &root.join(NAME), &keys(&root)?)?;
    let secret = || vec!["SECRET".to_owned()];
    let back = PutBack {
        was: true,
        missing: Vec::new(),
        stayed: secret(),
    };
    let tidied = Tidied {
        said: Unfinished::None,
        stayed: secret(),
    };
    let listed = Listed {
        name: "SECRET".to_owned(),
        bytes: 1,
    };
    let made = Made_ {
        name: "SECRET".to_owned(),
        bytes: 1,
        lacks: Lacks::default(),
        left_out: 0,
        plain: 0,
        limit_percent: 0,
        short: BTreeMap::new(),
    };
    let restored = Restored {
        aside: Some("SECRET".to_owned()),
        watch: Some("SECRET".to_owned()),
        untidy: secret(),
        ..done
    };
    let said = format!("{back:?} {tidied:?} {listed:?} {made:?} {restored:?}");
    assert!(!said.contains("SECRET"), "{said}");
    Ok(())
}

/// Two files of a backup under one key that is lacked, at `names`
fn with_lost_files(root: &Path, names: &[&str]) -> Made<PathBuf> {
    let theirs = seal(other()?.current(), b"made up")?;
    rewritten(root, |files, said| {
        for name in names {
            files.push(((*name).to_owned(), theirs.clone()));
        }
        set(said, "counts", None)
    })
}

#[test]
fn files_a_resealing_passes_over_are_not_counted() -> Done {
    let root = new_machine("restore_passed_files")?;
    let passed = [
        "profiles/1/imported/3/documents/one.tmp",
        "profiles/1/imported/3/documents/two.tmp",
    ];
    restored(&root, &with_lost_files(&root, &passed)?, &keys(&root)?).map(drop)?;
    let root = new_machine("restore_counted_files")?;
    let counted = ["profiles/1/imported/3/documents/one", "build/lost.json"];
    let path = with_lost_files(&root, &counted)?;
    let refused = restored(&root, &path, &keys(&root)?).err();
    assert_eq!(refused, Some(wrong(Problem::OtherKey)));
    Ok(())
}

/// A start first puts such a folder back under the profile's own name, and then counts what is in it
#[test]
fn files_of_a_stopped_deletion_are_counted_by_all() -> Done {
    for (test, names) in [
        (
            "both",
            ["profiles/.deleting-1/one", "profiles/.deleting-1/two"],
        ),
        (
            "one",
            [
                "profiles/1/imported/3/documents/one",
                "profiles/.deleting-1/two",
            ],
        ),
    ] {
        let root = new_machine(&format!("restore_aside_{test}"))?;
        let path = with_lost_files(&root, &names)?;
        assert!(!checked(&root, &path)?.is_empty(), "{test}");
        assert_eq!(refused(&root, &path)?, wrong(Problem::OtherKey), "{test}");
    }
    // no folder of a deletion, and one that is none of a profile's: 0.4.2 passes over them
    let root = new_machine("restore_aside_other")?;
    let passed = [
        "profiles/.deleting-x/one",
        "profiles/.deleting-x/two",
        "build/.deleting-1/one",
        "profiles/.deleting-1/two.tmp",
    ];
    restored(&root, &with_lost_files(&root, &passed)?, &keys(&root)?).map(drop)?;
    Ok(())
}

#[test]
fn what_a_start_passes_over_still_needs_sealing_again() -> Done {
    let ring = Keyring::handed_over(vec![recorded_key(), DataKey::from_bytes([0x5a; 32])])?;
    let older = seal(other()?.current(), b"made up")?;
    for (test, name) in [
        ("imported", "profiles/1/imported/3/documents/one.tmp"),
        ("build", "build/one.tmp"),
        ("deleting", "profiles/1/imported/.deleting-3/one"),
    ] {
        let root = new_machine(&format!("restore_older_passed_{test}"))?;
        let path = rewritten(&root, |files, said| {
            files.push((name.to_owned(), older.clone()));
            set(said, "counts", None)
        })?;
        let (_, done) = restored(&root, &path, &ring)?;
        assert!(done.needs_resealing, "{test}");
    }
    Ok(())
}

#[test]
fn todays_value_and_a_file_under_one_lost_key_are_refused() -> Done {
    let root = unpacked("restore_lost_merged", "full")?;
    let path = with_lost_files(&root, &["profiles/1/imported/3/documents/one"])?;
    let db = Connection::open(root.join("data").join(DB))?;
    db.execute_batch(&a_mark("oidc.secret", &lost()?))?;
    drop(db);
    assert_eq!(refused(&root, &path)?, RestoreError::TodaysRows);
    Ok(())
}

/// Why a start and a resealing of the folder under `root` are refused; none where they aren't
fn unstarted(root: &Path) -> Option<String> {
    started(root).err().map(|error| error.to_string())
}

fn other_key() -> Option<String> {
    Some(StoreError::from(Refusal::OtherKey).to_string())
}

#[test]
fn files_named_as_a_folder_being_deleted_are_counted_by_all() -> Done {
    let names = [
        "profiles/1/imported/3/documents/.deleting-one",
        "profiles/1/imported/3/documents/.deleting-two",
    ];
    let root = new_machine("restore_deleting_files")?;
    let path = with_lost_files(&root, &names)?;
    assert!(!checked(&root, &path)?.is_empty());
    assert_eq!(refused(&root, &path)?, wrong(Problem::OtherKey));
    let root = unpacked("restore_deleting_files_today", "full")?;
    let folder = root.join("data/profiles/1/imported/3/documents");
    fs::create_dir_all(&folder)?;
    let theirs = seal(other()?.current(), b"made up")?;
    for name in [".deleting-one", ".deleting-two"] {
        fs::write(folder.join(name), &theirs)?;
    }
    assert_eq!(unstarted(&root), other_key());
    Ok(())
}

#[test]
fn todays_line_and_a_file_under_one_lost_key_are_refused() -> Done {
    let root = unpacked("restore_lost_line", "full")?;
    let path = with_lost_files(&root, &["profiles/1/imported/3/documents/one"])?;
    let db = Connection::open(root.join("data").join(DB))?;
    db.execute_batch(&format!(
        "INSERT INTO activity(at, actor, action, detail) VALUES(0, 'made up', 'made.up', '{}')",
        lost()?
    ))?;
    drop(db);
    assert!(!checked(&root, &path)?.is_empty());
    assert_eq!(refused(&root, &path)?, RestoreError::TodaysRows);
    Ok(())
}

#[test]
fn a_row_and_a_note_of_todays_under_one_lost_key_stop_its_start() -> Done {
    let root = unpacked("restore_lost_two_start", "full")?;
    let db = Connection::open(root.join("data").join(DB))?;
    db.execute_batch(&(one_event(&["body"], &lost()?) + &a_mark("cycle_owed", &lost()?)))?;
    drop(db);
    assert_eq!(unstarted(&root), other_key());
    Ok(())
}

/// `count` activity lines, each under a key of its own that nobody has
fn lines_under_lost_keys(count: u8) -> Made<String> {
    let mut sql = String::new();
    for number in 0..count {
        let key = DataKey::from_bytes([100 + number; 32]);
        let value = seal_field(&key, "made up")?;
        sql.push_str(&format!(
            "INSERT INTO activity(at, actor, action, detail) VALUES(0, 'made up', 'made.up', '{value}');"
        ));
    }
    Ok(sql)
}

#[test]
fn more_than_100_lost_keys_are_refused_by_all() -> Done {
    let sql = lines_under_lost_keys(100)?;
    let root = new_machine("restore_100_keys")?;
    let path = with_sql(&root, &sql)?;
    assert_eq!(checked(&root, &path)?, Vec::new());
    let _done = restored(&root, &path, &keys(&root)?)?;
    assert_eq!(started(&root)?, 100);

    let sql = lines_under_lost_keys(101)?;
    let root = new_machine("restore_101_keys")?;
    let path = with_sql(&root, &sql)?;
    assert_eq!(refused(&root, &path)?, wrong(Problem::OtherKey));
    let root = unpacked("restore_101_keys_today", "full")?;
    let path = with_sql(&root, &sql)?;
    assert_eq!(checked(&root, &path)?, [Problem::OtherKey]);
    let db = Connection::open(root.join("data").join(DB))?;
    db.execute_batch(&sql)?;
    drop(db);
    assert_eq!(unstarted(&root), other_key());
    Ok(())
}

/// A list of `count` ones
fn ones(count: usize) -> String {
    format!("[{}]", vec!["1"; count].join(","))
}

/// What is longer than any list or value is read at
const TOO_LONG: usize = (16 << 20) + 1;

/// A note set aside of `bytes` bytes, as a list
fn note_of(name: &str, bytes: usize) -> String {
    let spaces = bytes - 2;
    format!(
        "INSERT OR REPLACE INTO meta(k, v) VALUES('{name}', '[' || printf('%.*c', {spaces}, ' ') || ']');"
    )
}

#[test]
fn a_set_aside_note_over_1_mib_is_refused() -> Done {
    for name in [
        "cycle_refused_unread",
        "cycle_owed_unread",
        "cycle_restored_unread",
    ] {
        let root = new_machine(&format!("restore_{name}"))?;
        let path = with_sql(&root, &note_of(name, 1 << 20))?;
        assert_eq!(checked(&root, &path)?, Vec::new(), "{name}");
        let path = with_sql(&root, &note_of(name, (1 << 20) + 1))?;
        assert_eq!(refused(&root, &path)?, wrong(Problem::TooLong), "{name}");
        let root = unpacked(&format!("restore_{name}_today"), "full")?;
        let path = with_sql(&root, &note_of(name, (1 << 20) + 1))?;
        assert_eq!(checked(&root, &path)?, [Problem::TooLong], "{name}");
    }
    Ok(())
}

#[test]
fn a_list_longer_than_is_read_is_refused() -> Done {
    let spaces = format!("[{}]", " ".repeat(TOO_LONG));
    for (name, list) in [("bytes", spaces), ("values", ones(1_300_001))] {
        let root = new_machine(&format!("restore_long_manifest_{name}"))?;
        let sql = format!("UPDATE uploads SET manifest = '{list}';");
        let refused = refused(&root, &with_sql(&root, &sql)?)?;
        let upload = Problem::Misnamed(vec![Misnamed::Upload]);
        assert_eq!(refused, wrong(upload), "{name}");
        let root = new_machine(&format!("restore_long_deleted_{name}"))?;
        let sql = a_mark("watch_deleted", &list);
        let refused = self::refused(&root, &with_sql(&root, &sql)?)?;
        assert_eq!(refused, wrong(Problem::TooLong), "{name}");
    }
    Ok(())
}

#[test]
fn row_counts_longer_than_are_read_cannot_be_read() -> Done {
    let root = unpacked("restore_long_counts", "full")?;
    let each: Vec<String> = (0..1_300_001).map(|n| format!("\"{n}\": 1")).collect();
    let text = format!("{{{}}}", each.join(", "));
    let sealed = seal_field(keys(&root)?.current(), &text)?;
    let path = rewritten(&root, |_, said| {
        set(said, "counts", Some(Value::Str(sealed.clone())))
    })?;
    assert_eq!(checked(&root, &path)?, [Problem::CountsUnreadable]);
    Ok(())
}

#[test]
fn a_watch_file_too_long_to_be_looked_up_is_taken_out() -> Done {
    let sql = format!(
        "UPDATE profiles SET watch_file = '{}' WHERE id = 1;",
        "/a".repeat(2049)
    );
    let root = new_machine("restore_long_path")?;
    let path = with_sql(&root, &sql)?;
    let (_, done) = restored(&root, &path, &keys(&root)?)?;
    assert_eq!(done.facts.watch_removed, [1]);
    let db = Connection::open(root.join("data").join(DB))?;
    let file: Option<String> =
        db.query_row("SELECT watch_file FROM profiles WHERE id = 1", [], |row| {
            row.get(0)
        })?;
    assert_eq!(file, None);
    // today's having it for the same person makes it no better
    let root = unpacked("restore_long_path_today", "full")?;
    let path = with_sql(&root, &sql)?;
    Connection::open(root.join("data").join(DB))?.execute_batch(&sql)?;
    let (_, done) = restored(&root, &path, &keys(&root)?)?;
    assert_eq!(done.facts.watch_removed, [1]);
    Ok(())
}

#[test]
fn todays_list_of_slots_longer_than_is_read_stops_the_restore() -> Done {
    let root = unpacked("restore_long_deleted_today", "full")?;
    let path = with_sql(&root, "")?;
    let sql = a_mark("watch_deleted", &ones(1_300_001));
    Connection::open(root.join("data").join(DB))?.execute_batch(&sql)?;
    let wanted = StoreError::Body {
        table: "meta",
        column: "v",
    };
    assert_eq!(refused(&root, &path)?, RestoreError::Store(wanted));
    Ok(())
}

/// The tables of statistics in the database at `path`
fn statistics(path: &Path) -> Made<i64> {
    let db = Connection::open(path)?;
    let sql = "SELECT COUNT(*) FROM sqlite_master WHERE name GLOB 'sqlite_stat*'";
    Ok(db.query_row(sql, [], |row| row.get(0))?)
}

/// Statistics as SQLite itself gathers them
const ANALYZED: &str = "ANALYZE;";

#[test]
fn a_restored_database_has_no_statistics() -> Done {
    for (over, root) in [
        ("new", new_machine("restore_statistics_new")?),
        ("today", unpacked("restore_statistics_today", "full")?),
    ] {
        let path = with_sql(&root, ANALYZED)?;
        assert_eq!(checked(&root, &path)?, Vec::new(), "{over}");
        let _done = restored(&root, &path, &keys(&root)?)?;
        assert_eq!(statistics(&root.join("data").join(DB))?, 0, "{over}");
    }
    Ok(())
}

#[test]
fn a_start_drops_the_statistics_it_finds() -> Done {
    let root = unpacked("restore_statistics_start", "full")?;
    let database = root.join("data").join(DB);
    Connection::open(&database)?.execute_batch(ANALYZED)?;
    assert_eq!(statistics(&database)?, 2);
    started(&root)?;
    assert_eq!(statistics(&database)?, 0);
    Ok(())
}

#[test]
fn a_backup_in_another_encoding_is_refused() -> Done {
    for (over, root) in [
        ("new", new_machine("restore_utf16_new")?),
        ("today", unpacked("restore_utf16_today", "full")?),
    ] {
        let path = rewritten(&root, |files, said| {
            let inside = root.join("inside.db");
            fs::write(&inside, bytes_of(files, DB)?.as_slice())?;
            utf16::in_utf16(&inside)?;
            *bytes_of(files, DB)? = fs::read(&inside)?;
            set(said, "counts", None)
        })?;
        assert_eq!(
            refused(&root, &path)?,
            wrong(Problem::OtherEncoding),
            "{over}"
        );
        if over == "today" {
            assert_eq!(checked(&root, &path)?, [Problem::OtherEncoding]);
        }
    }
    Ok(())
}

#[test]
fn todays_database_in_another_encoding_stops_the_restore() -> Done {
    let root = unpacked("restore_over_utf16", "full")?;
    let path = with_sql(&root, "")?;
    utf16::in_utf16(&root.join("data").join(DB))?;
    // but for the folder's own time, as the restore makes its folder beside and takes it away again
    let held = || -> Made<_> {
        let mut held = snapshot(&root.join("data"))?;
        held.remove("");
        Ok(held)
    };
    let before = held()?;
    assert_eq!(refused(&root, &path)?, RestoreError::TodaysEncoding);
    assert!(held()? == before);
    Ok(())
}
