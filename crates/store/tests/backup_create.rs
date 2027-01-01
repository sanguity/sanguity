//! Making a backup, as 0.4.2 makes one, and the list and tidying of those made

mod again;
mod backup;
mod common;

use std::collections::BTreeSet;
use std::ffi::OsStr;
use std::fs::{self, File, Permissions};
use std::io::Read;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use flate2::read::MultiGzDecoder;
use pycompat::json::Value;
use rusqlite::Connection;
use store::backup::check::{Uncounted, Why, check};
use store::backup::create::{Receiver, ServerFile, What, create};
use store::backup::manifest::manifest_digest;
use store::backup::names::{clean_leftovers, is_backup_name, list, prune};
use store::backup::read::{Limits, verify};
use store::backup::{BackupError, Lacks, Now, Over, Shortfall};
use store::files::Folder;
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::{DataKey, Keyring};
use vault::seal::{open, open_field, seal, seal_field};

use backup::{
    AT, NAME, NOW, PHOTO, RAW, UPLOAD, backup as make, keys, listing, manifest, member, members,
    names, object, open as opened, parsed, put, recorded, sha, text, unpacked, what,
};
use common::{Done, Made, Python, snapshot};

/// A sealed column of the manifest opened
fn unsealed(root: &Path, value: Option<&Value>) -> Made<Value> {
    parsed(&open_field(&keys(root)?, text(value)?)?)
}

fn keys_of(value: &Value) -> Made<Vec<&str>> {
    Ok(object(Some(value))?
        .keys()
        .map(|key| key.as_str())
        .collect())
}

#[test]
fn same_members_and_manifest_as_0_4_2() -> Done {
    for case in ["new", "full"] {
        let root = unpacked(&format!("same_{case}"), case)?;
        let data = root.join("data");
        let to = root.join("backups");
        let made = make(&opened(&root)?, &data, &to)?;
        assert_eq!(made.name, NAME, "{case}");
        assert_eq!(made.lacks, Lacks::default(), "{case}");
        assert_eq!(made.left_out, 0, "{case}");
        assert_eq!(made.bytes, fs::metadata(to.join(NAME))?.len(), "{case}");
        assert_eq!(listing(&to)?, [NAME], "{case}");
        // padded as Python's tar is, to records of 10,240 bytes
        let mut tar = Vec::new();
        MultiGzDecoder::new(File::open(to.join(NAME))?).read_to_end(&mut tar)?;
        assert_eq!(tar.len() % 10_240, 0, "{case}");

        let ours = members(&to.join(NAME))?;
        let theirs = members(&recorded(&format!("{case}/backup/{NAME}")))?;
        assert_eq!(names(&ours), names(&theirs), "{case}");
        for (our, their) in ours.iter().zip(&theirs) {
            assert_eq!(
                (our.mode, our.mtime, our.owner),
                (their.mode, their.mtime, their.owner),
                "{case} {}",
                our.name
            );
            // what 0.4.2 read from this folder is what is read now
            if !["sanguity.db", "manifest.json"].contains(&our.name.as_str()) {
                assert_eq!(sha(&our.bytes), sha(&their.bytes), "{case} {}", our.name);
            }
        }

        let (our, their) = (manifest(&ours)?, manifest(&theirs)?);
        assert_eq!(keys_of(&our)?, keys_of(&their)?, "{case}");
        let (our, their) = (object(Some(&our))?, object(Some(&their))?);
        for key in ["format", "created", "schema", "no_watch"] {
            assert!(our.get(key) == their.get(key), "{case} {key}");
        }
        let listed: Vec<&str> = object(our.get("files"))?
            .keys()
            .map(|k| k.as_str())
            .collect();
        assert_eq!(listed, names(&ours[..ours.len() - 1]), "{case}");
        for (name, digest) in object(our.get("files"))?.iter() {
            assert_eq!(
                text(Some(digest))?,
                sha(&member(&ours, name.as_str())?.bytes),
                "{case}"
            );
        }
        // the recordings' counts were taken at the backup: the same rows, table by table
        let (counted, expected) = (
            unsealed(&root, our.get("counts"))?,
            unsealed(&root, their.get("counts"))?,
        );
        assert_eq!(keys_of(&counted)?, keys_of(&expected)?, "{case}");
        assert!(counted == expected, "{case}: counts");
        let sealed = open_field(&keys(&root)?, text(our.get("seal"))?)?;
        let whole = Value::Object(our.clone());
        assert_eq!(sealed, manifest_digest(&whole), "{case}");
        if case == "full" {
            let slot = |of: Option<&Value>| -> Made<Value> {
                Ok(object(of)?.get("1").ok_or("no slot")?.clone())
            };
            let (our_slot, their_slot) = (slot(our.get("watch"))?, slot(their.get("watch"))?);
            assert_eq!(keys_of(&our_slot)?, keys_of(&their_slot)?);
            assert!(our_slot == their_slot, "the slot");
            let times = |of: Option<&Value>| -> Made<Vec<String>> {
                Ok(object(of)?.keys().map(|k| k.as_str().to_owned()).collect())
            };
            assert_eq!(times(our.get("times"))?, times(their.get("times"))?);
            let nanos = fs::metadata(data.join("build/made-up.json"))?
                .modified()?
                .duration_since(UNIX_EPOCH)?
                .as_nanos();
            let kept = object(our.get("times"))?.get("build/made-up.json");
            assert_eq!(
                kept.map(pycompat::json::py_str),
                Some(nanos.to_string()),
                "the build's time"
            );
        }
    }
    Ok(())
}

#[test]
fn the_database_in_it_is_a_copy_that_opens_alone() -> Done {
    let root = unpacked("copy", "full")?;
    let to = root.join("backups");
    make(&opened(&root)?, &root.join("data"), &to)?;
    let found = members(&to.join(NAME))?;
    put(&root.join("copy.db"), &member(&found, "sanguity.db")?.bytes)?;
    let db = Connection::open(root.join("copy.db"))?;
    let ok: String = db.query_row("PRAGMA integrity_check", [], |row| row.get(0))?;
    assert_eq!(ok, "ok");
    let events: i64 = db.query_row("SELECT COUNT(*) FROM events", [], |row| row.get(0))?;
    assert_eq!(events, 38);
    Ok(())
}

#[test]
fn a_manifests_digest_is_pythons() -> Done {
    let table = fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/manifest_digest.tsv"),
    )?;
    let mut seen = 0;
    for line in table.lines() {
        let (manifest, digest) = line.split_once('\t').ok_or("no tab")?;
        assert_eq!(manifest_digest(&parsed(manifest)?), digest, "{manifest}");
        seen += 1;
    }
    assert_eq!(seen, 8);
    // and every recorded seal is over what is made here
    for case in ["full", "new", "old-0.2.0", "old-0.4.0"] {
        let root = unpacked(&format!("digest_{case}"), case)?;
        let found = members(&recorded(&format!("{case}/backup/{NAME}")))?;
        let whole = manifest(&found)?;
        let seal = text(object(Some(&whole))?.get("seal"))?;
        assert_eq!(
            open_field(&keys(&root)?, seal)?,
            manifest_digest(&whole),
            "{case}"
        );
    }
    Ok(())
}

#[test]
fn a_file_removed_while_copying_is_not_missing() -> Done {
    let root = unpacked("removed", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let mut removed = false;
    let mut failed = None;
    let made = create(
        &store,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        NOW,
        &Limits::server(),
        &mut |_, _| {
            if !removed {
                removed = true;
                // as the app removes a photo: the row first, then the file
                let gone = Connection::open(data.join("sanguity.db"))
                    .and_then(|db| db.execute("DELETE FROM journal_photos", []))
                    .map(|_| fs::remove_file(data.join(PHOTO)));
                failed = (!matches!(gone, Ok(Ok(())))).then_some("not removed");
            }
        },
    )?;
    assert_eq!(failed, None);
    assert_eq!(made.lacks, Lacks::default());
    let found = members(&root.join("backups").join(&made.name))?;
    assert!(!names(&found).contains(&PHOTO));
    put(&root.join("copy.db"), &member(&found, "sanguity.db")?.bytes)?;
    let db = Connection::open(root.join("copy.db"))?;
    let left: i64 = db.query_row("SELECT COUNT(*) FROM journal_photos", [], |row| row.get(0))?;
    assert_eq!(left, 0, "the database was copied again after the removal");
    Ok(())
}

#[test]
fn a_file_missing_from_the_folder_is_counted() -> Done {
    let root = unpacked("lacks", "full")?;
    let data = root.join("data");
    for gone in [
        PHOTO,
        UPLOAD,
        "profiles/1/insurance/21daa7bd8326e306bede8bd8619fc05d.img",
    ] {
        fs::remove_file(data.join(gone))?;
    }
    let store = opened(&root)?;
    let made = make(&store, &data, &root.join("backups"))?;
    let lacks = Lacks {
        photos: 1,
        cards: 1,
        uploads: 1,
        ..Lacks::default()
    };
    assert_eq!(made.lacks, lacks);

    // an upload that isn't finished yet is not asked for
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch("UPDATE uploads SET state = 'receiving' WHERE id = 1")?;
    let made = make(&store, &data, &root.join("backups"))?;
    assert_eq!(made.lacks.uploads, 0);

    // a document is one a backup should have only where it lies in a folder a backup takes
    let ring = keys(&root)?;
    let whole = fs::canonicalize(&data)?;
    let whole = whole.to_str().ok_or("no text")?;
    for (path, missing) in [
        (format!("{whole}/profiles/1/gone.pdf"), 1),
        (format!("{whole}/records/made/gone.pdf"), 0),
        (format!("{whole}/build/../records/gone.pdf"), 0),
        (format!("{whole}/records/../build/gone.pdf"), 1),
        ("/elsewhere/profiles/1/gone.pdf".to_owned(), 0),
    ] {
        db.execute(
            "UPDATE documents SET path = ?1 WHERE id = (SELECT min(id) FROM documents)",
            [seal_field(ring.current(), &path)?],
        )?;
        let made = make(&store, &data, &root.join("backups"))?;
        assert_eq!(made.lacks.documents, missing, "{path}");
    }
    Ok(())
}

#[test]
fn progress_comes_to_the_whole() -> Done {
    let root = unpacked("progress", "full")?;
    let data = root.join("data");
    let mut told: Vec<(u64, u64)> = Vec::new();
    create(
        &opened(&root)?,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        NOW,
        &Limits::server(),
        &mut |done, total| told.push((done, total)),
    )?;
    assert!(told.windows(2).all(|two| two[0].0 <= two[1].0));
    assert!(told.iter().all(|(done, total)| done <= total));
    assert!(told.last().is_some_and(|(done, _)| *done > 100_000));
    Ok(())
}

/// Set for the copy of this test binary that makes a backup which fails or stops
const CHILD: &str = "STORE_BACKUP_CHILD";

/// Run again by the tests of a full disk and of a stop, on the folder they made
#[test]
fn in_a_child() -> Done {
    let Some(root) = std::env::var_os(CHILD).map(PathBuf::from) else {
        return Ok(());
    };
    let data = root.join("data");
    let stop = root.join("stop").exists();
    // no receiver's database is read whole where this is there
    let mut limits = Limits::server();
    if root.join("copied").exists() {
        limits.watch_db = 1;
    }
    let store = opened(&root)?;
    let mut told = 0;
    let made = create(
        &store,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        NOW,
        &limits,
        &mut |_, _| {
            told += 1;
            if stop && told == 3 {
                std::process::exit(7);
            }
        },
    );
    assert!(made.is_err());
    Ok(())
}

fn child(root: &Path, before: &str) -> Made<Option<i32>> {
    let script = format!("{before}exec \"$0\" \"$@\"");
    let status = again::own_binary(&["sh", "-c", &script])?
        .args(["--exact", "in_a_child", "--nocapture"])
        .env(CHILD, root)
        .status()?;
    Ok(status.code())
}

#[test]
fn a_full_disk_leaves_no_part() -> Done {
    // no file may grow past the limit, as on a full disk: first under the archive's size, then under the database's
    for (case, limit) in [("archive", 4096), ("database", 512)] {
        let root = unpacked(&format!("full_{case}"), "full")?;
        let mut made_up = vec![0; 8 << 20];
        getrandom::fill(&mut made_up)?;
        put(&root.join("data/profiles/1/uploads/1/big"), &made_up)?;
        let code = child(&root, &format!("trap '' XFSZ; ulimit -f {limit}; "))?;
        assert_eq!(code, Some(0), "{case}");
        assert_eq!(
            listing(&root.join("backups"))?,
            Vec::<String>::new(),
            "{case}"
        );
    }
    Ok(())
}

#[test]
fn a_full_disk_while_a_receivers_database_is_copied_is_an_error() -> Done {
    let root = unpacked("full_receiver", "full")?;
    let mut made_up = vec![0; 8 << 20];
    getrandom::fill(&mut made_up)?;
    put(&root.join("data/watch/profiles/1/watch.db"), &made_up)?;
    put(&root.join("copied"), b"")?;
    let code = child(&root, "trap '' XFSZ; ulimit -f 4096; ")?;
    assert_eq!(code, Some(0));
    assert_eq!(listing(&root.join("backups"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_stop_leaves_only_what_a_start_clears() -> Done {
    let root = unpacked("stopped", "full")?;
    put(&root.join("stop"), b"")?;
    assert_eq!(child(&root, "")?, Some(7));
    let to = root.join("backups");
    let left = listing(&to)?;
    assert_eq!(left.len(), 2, "{left:?}");
    assert!(left[0].starts_with(".sanguity-snapshot-"), "{left:?}");
    assert_eq!(left[1], format!("{NAME}.part"));
    assert_eq!(list(&to)?, Vec::new());
    assert_eq!(clean_leftovers(&opened(&root)?, &to, AT)?, 2);
    assert_eq!(listing(&to)?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_backup_and_its_folder_are_the_apps_own() -> Done {
    let root = unpacked("private", "new")?;
    let to = root.join("backups");
    make(&opened(&root)?, &root.join("data"), &to)?;
    let mode = |path: &Path| -> Made<u32> { Ok(fs::metadata(path)?.permissions().mode() & 0o777) };
    assert_eq!(mode(&to)?, 0o700);
    assert_eq!(mode(&to.join(NAME))?, 0o600);
    Ok(())
}

#[test]
fn a_name_that_is_taken_is_not_written_over() -> Done {
    let root = unpacked("taken", "new")?;
    let data = root.join("data");
    let to = root.join("backups");
    put(&to.join(NAME), b"made up")?;
    // another run's, under way
    put(
        &to.join("sanguity-backup-20261115-120001.tar.gz.part"),
        b"its",
    )?;
    let made = make(&opened(&root)?, &data, &to)?;
    assert_eq!(made.name, "sanguity-backup-20261115-120002.tar.gz");
    assert_eq!(fs::read(to.join(NAME))?, b"made up");
    assert_eq!(
        fs::read(to.join("sanguity-backup-20261115-120001.tar.gz.part"))?,
        b"its"
    );
    let found = members(&to.join(&made.name))?;
    let whole = manifest(&found)?;
    assert_eq!(
        text(object(Some(&whole))?.get("created"))?,
        "2026-11-15T12:00:02"
    );
    Ok(())
}

#[test]
fn a_name_and_its_time_are_the_zones() -> Done {
    let root = unpacked("zone", "new")?;
    let data = root.join("data");
    let made = create(
        &opened(&root)?,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        Now {
            at: AT,
            offset: 13 * 3600,
        },
        &Limits::server(),
        &mut |_, _| {},
    )?;
    assert_eq!(made.name, "sanguity-backup-20261116-010000.tar.gz");
    let found = members(&root.join("backups").join(&made.name))?;
    let whole = manifest(&found)?;
    assert_eq!(
        text(object(Some(&whole))?.get("created"))?,
        "2026-11-16T01:00:00"
    );
    assert!(found.iter().all(|one| one.mtime == AT.unsigned_abs()));
    Ok(())
}

#[test]
fn the_servers_files_go_in_and_no_key() -> Done {
    let root = unpacked("server", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&data.join("tls/cert.pem"), b"made-up certificate")?;
    put(&data.join("tls/key.pem"), b"made-up key")?;
    fs::copy(root.join("key"), data.join("data_key"))?;
    put(&data.join("profiles/1/note"), b"made up")?;
    let file = |name: &str, from: &str, sealed: bool| ServerFile {
        name: name.to_owned(),
        path: data.join(from),
        sealed,
    };
    let pipe = Command::new("mkfifo").arg(data.join("tls/pipe")).status()?;
    assert!(pipe.success());
    let what = What {
        server: vec![
            file("tls/cert.pem", "tls/cert.pem", false),
            file("tls/key.pem", "tls/key.pem", true),
            // twice, as a value in force and one waiting name it
            file("tls/cert.pem", "tls/cert.pem", false),
            // none of these goes in
            file("tls/key-file", "data_key", false),
            file("data_key", "data_key", true),
            file("app.lock", "app.lock", false),
            file("../outside", "tls/cert.pem", false),
            file("/etc/made-up", "tls/cert.pem", false),
            file("profiles/1/note", "profiles/1/note", false),
            file("sanguity.db", "sanguity.db", false),
            file("tls/gone", "tls/gone", false),
            // a pipe is not waited for
            file("tls/pipe", "tls/pipe", false),
        ],
        watch: None,
        watch_seen: true,
    };
    let made = create(
        &store,
        &Folder::new(&data),
        &root.join("backups"),
        &what,
        NOW,
        &Limits::server(),
        &mut |_, _| {},
    )?;
    assert_eq!(made.left_out, 9);
    let found = members(&root.join("backups").join(&made.name))?;
    assert_eq!(
        names(&found),
        [
            "profiles/1/note",
            "sanguity.db",
            "server/tls/cert.pem",
            "server/tls/key.pem",
            "manifest.json"
        ]
    );
    assert_eq!(
        member(&found, "server/tls/cert.pem")?.bytes,
        b"made-up certificate"
    );
    assert_eq!(
        open(&keys(&root)?, &member(&found, "server/tls/key.pem")?.bytes)?,
        b"made-up key"
    );
    let whole = manifest(&found)?;
    assert_eq!(text(object(Some(&whole))?.get("no_watch"))?, "none");
    Ok(())
}

#[test]
fn no_link_is_read_into_a_backup() -> Done {
    let root = unpacked("links", "full")?;
    let data = root.join("data");
    let secret = root.join("secret");
    put(&secret, b"made-up secret")?;
    let raw = data.join("watch/profiles/1/raw/2026/11/14");
    symlink(&secret, raw.join("090000000001-link.json.gz"))?;
    symlink(&root, data.join("watch/profiles/1/raw/2027"))?;
    symlink(&secret, data.join("profiles/1/journal/link.img"))?;
    symlink(&root, data.join("profiles/1/folder"))?;
    let fifo = Command::new("mkfifo")
        .arg(data.join("profiles/1/pipe"))
        .status()?;
    assert!(fifo.success());
    let store = opened(&root)?;
    put(&data.join("profiles/1/journal/half.tmp"), b"half")?;
    // a slot whose folder of uploads is itself a link
    put(
        &root.join("uploads/2026/090000000000-linked.json.gz"),
        b"made up",
    )?;
    fs::create_dir_all(data.join("watch/profiles/2"))?;
    symlink(root.join("uploads"), data.join("watch/profiles/2/raw"))?;
    let mut what = what(&data);
    let receiver = what.watch.as_mut().ok_or("no receiver")?;
    receiver.slots.push("2".to_owned());
    let to = root.join("backups");
    create(
        &store,
        &Folder::new(&data),
        &to,
        &what,
        NOW,
        &Limits::server(),
        &mut |_, _| {},
    )?;
    let found = members(&to.join(NAME))?;
    let linked = names(&found)
        .into_iter()
        .filter(|name| {
            ["link", "folder", "pipe", "2027", "half", "profiles/2/raw"]
                .iter()
                .any(|part| name.contains(part))
        })
        .collect::<Vec<_>>();
    assert_eq!(linked, Vec::<&str>::new());
    assert!(found.iter().all(|one| one.bytes != b"made-up secret"));
    assert!(names(&found).contains(&RAW));
    Ok(())
}

#[test]
fn long_and_foreign_names_are_read_by_python() -> Done {
    let root = unpacked("pax", "new")?;
    let data = root.join("data");
    let long = format!("profiles/1/imported/1/{}.txt", "a".repeat(200));
    let foreign = "profiles/1/imported/1/létter \u{1f600}.html";
    let split = format!("build/{}/{}", "d".repeat(80), "f".repeat(30));
    let store = opened(&root)?;
    for name in [long.as_str(), foreign, split.as_str()] {
        put(&data.join(name), name.as_bytes())?;
    }
    let to = root.join("backups");
    make(&store, &data, &to)?;
    let script = "import sys, tarfile\nwith tarfile.open(sys.argv[1], 'r:gz') as tar:\n for m in tar.getmembers():\n  if m.name.startswith(('profiles/', 'build/')):\n   assert tar.extractfile(m).read().decode() == m.name\n   sys.stdout.buffer.write(m.name.encode() + b'\\n')";
    let said = Command::new("python3")
        .args(["-I", "-c", script])
        .arg(to.join(NAME))
        .output()?;
    assert!(said.status.success());
    assert_eq!(
        String::from_utf8(said.stdout)?,
        format!("{split}\n{long}\n{foreign}\n")
    );
    Ok(())
}

#[test]
fn a_receivers_database_says_what_it_held() -> Done {
    let root = unpacked("watch", "full")?;
    let data = root.join("data");
    let made = root.join("watch.db");
    Connection::open(&made)?.execute_batch(
        "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT); CREATE TABLE samples(v); \
         INSERT INTO meta VALUES('saved', '20261113120000000000'); INSERT INTO samples VALUES(1), (2), (3)",
    )?;
    let slot = data.join("watch/profiles/1");
    fs::remove_file(data.join(RAW))?;
    put(
        &slot.join("watch.db"),
        &seal(keys(&root)?.current(), &fs::read(&made)?)?,
    )?;
    put(&slot.join("raw/2026/11/12/090000000000-a.json.gz"), b"a")?;
    put(&slot.join("raw/2026/11/14/090000000000-b.json.gz"), b"b")?;
    put(&slot.join("raw/2026/11/14/other.txt"), b"c")?;
    let to = root.join("backups");
    make(&opened(&root)?, &data, &to)?;
    let found = members(&to.join(NAME))?;
    let watched: Vec<&str> = names(&found)
        .into_iter()
        .filter(|name| name.starts_with("watch/"))
        .collect();
    assert_eq!(
        watched,
        [
            "watch/profiles/1/watch.db",
            "watch/profiles/1/raw/2026/11/12/090000000000-a.json.gz",
            "watch/profiles/1/raw/2026/11/14/090000000000-b.json.gz"
        ]
    );
    let whole = manifest(&found)?;
    let slots = object(object(Some(&whole))?.get("watch"))?;
    let said = object(slots.get("1"))?;
    assert_eq!(text(said.get("saved"))?, "2026-11-13T12:00:00+00:00");
    assert_eq!(
        said.get("uploads").map(pycompat::json::py_str),
        Some("2".into())
    );
    assert_eq!(
        said.get("after").map(pycompat::json::py_str),
        Some("1".into())
    );
    let counts = unsealed(&root, said.get("counts"))?;
    assert!(counts == parsed(r#"{"meta":1,"samples":3}"#)?);
    Ok(())
}

#[test]
fn a_command_beside_the_app_saves_nothing_once_the_app_has_stopped() -> Done {
    for stops in [false, true] {
        let root = unpacked(&format!("beside_{stops}"), "new")?;
        let data = root.join("data");
        drop(opened(&root)?);
        // the Rust app, as far as the lock says
        let mut app = Python::start(
            &data,
            "fcntl.flock(f, fcntl.LOCK_EX)\nsay('held')\nsys.stdin.readline()",
        )?;
        assert_eq!(app.said()?, "held");
        let mut app = Some(app);
        let store = Store::beside(&data, keys(&root)?, Options::server(AT, Version::FIRST))?;
        let to = root.join("backups");
        let made = create(
            &store,
            &Folder::new(&data),
            &to,
            &what(&data),
            NOW,
            &Limits::server(),
            &mut |_, _| {
                if stops && let Some(app) = app.take() {
                    app.end().ok();
                }
            },
        );
        if stops {
            assert!(made.is_err());
            assert_eq!(listing(&to)?, Vec::<String>::new());
        } else {
            made?;
            assert_eq!(listing(&to)?, [NAME]);
            // what a start clears is left to the app
            put(&to.join(format!("{NAME}.part")), b"")?;
            assert_eq!(clean_leftovers(&store, &to, AT)?, 0);
            assert_eq!(listing(&to)?.len(), 2);
        }
    }
    Ok(())
}

#[test]
fn beside_a_python_app_there_is_no_store_to_back_up_with() -> Done {
    let root = unpacked("beside_python", "new")?;
    let data = root.join("data");
    let app = Python::app(&data)?;
    assert!(Store::beside(&data, keys(&root)?, Options::server(AT, Version::FIRST)).is_err());
    app.end()
}

#[test]
fn a_part_that_is_no_longer_its_own_takes_no_name() -> Done {
    let root = unpacked("swapped", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let to = root.join("backups");
    let part = to.join(format!("{NAME}.part"));
    let mut swapped = false;
    let made = create(
        &store,
        &Folder::new(&data),
        &to,
        &what(&data),
        NOW,
        &Limits::server(),
        &mut |_, _| {
            // as where a start cleared it and another run made one of the same name
            if !swapped {
                swapped = fs::remove_file(&part).is_ok() && fs::write(&part, b"its").is_ok();
            }
        },
    );
    assert!(swapped);
    assert!(made.is_err());
    assert!(!to.join(NAME).exists());
    assert_eq!(fs::read(&part)?, b"its", "the other run's is left");
    Ok(())
}

#[test]
fn a_file_too_deep_to_be_checked_is_counted_and_left_out() -> Done {
    let root = unpacked("deep", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let deep = format!("build/{}file", "a/".repeat(70));
    put(&data.join(&deep), b"made up")?;
    let to = root.join("backups");
    let made = make(&store, &data, &to)?;
    let lacks = Lacks {
        unnamed: 1,
        ..Lacks::default()
    };
    assert_eq!(made.lacks, lacks);
    assert!(!names(&members(&to.join(NAME))?).contains(&deep.as_str()));
    Ok(())
}

/// A backup of `data` with `between` called once, after its first piece is written
fn during(root: &Path, store: &Store, between: impl FnOnce() -> Done) -> Made<bool> {
    let data = root.join("data");
    let mut between = Some(between);
    let mut failed = false;
    let made = create(
        store,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        NOW,
        &Limits::server(),
        &mut |_, _| {
            if let Some(between) = between.take() {
                failed = between().is_err();
            }
        },
    );
    assert!(!failed, "what was to be done meanwhile wasn't");
    Ok(made.is_ok())
}

#[test]
fn a_file_cut_short_while_it_is_read_makes_no_backup() -> Done {
    let root = unpacked("cut", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let file = data.join("build/big");
    put(&file, &vec![7; 3 << 20])?;
    let cut = || -> Done {
        File::options().write(true).open(&file)?.set_len(0)?;
        Ok(())
    };
    assert!(!during(&root, &store, cut)?);
    assert_eq!(listing(&root.join("backups"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_file_that_becomes_a_link_or_a_pipe_while_copying_is_not_read() -> Done {
    let root = unpacked("becomes", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&root.join("secret"), b"made-up secret")?;
    for name in ["build/a", "build/b", "build/c"] {
        put(&data.join(name), b"made up")?;
    }
    let swap = || -> Done {
        fs::remove_file(data.join("build/b"))?;
        symlink(root.join("secret"), data.join("build/b"))?;
        fs::remove_file(data.join("build/c"))?;
        let made = Command::new("mkfifo").arg(data.join("build/c")).status()?;
        assert!(made.success());
        Ok(())
    };
    assert!(during(&root, &store, swap)?);
    let found = members(&root.join("backups").join(NAME))?;
    assert_eq!(
        names(&found)
            .iter()
            .filter(|name| name.starts_with("build/"))
            .collect::<Vec<_>>(),
        [&"build/a"]
    );
    Ok(())
}

#[test]
fn files_new_since_one_went_are_read_too() -> Done {
    let root = unpacked("again", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    for name in ["build/a", "build/b"] {
        put(&data.join(name), b"made up")?;
    }
    // no row names either: one that went is reason enough to look again
    let change = || -> Done {
        fs::remove_file(data.join("build/b"))?;
        put(&data.join("build/c"), b"made up")
    };
    assert!(during(&root, &store, change)?);
    let found = members(&root.join("backups").join(NAME))?;
    assert!(names(&found).contains(&"build/c"));
    Ok(())
}

#[test]
fn a_backup_never_takes_a_name_that_is_there() -> Done {
    let root = unpacked("meanwhile", "new")?;
    let store = opened(&root)?;
    let to = root.join("backups");
    let other = || put(&to.join(NAME), b"its");
    assert!(!during(&root, &store, other)?);
    assert_eq!(listing(&to)?, [NAME]);
    assert_eq!(fs::read(to.join(NAME))?, b"its");
    Ok(())
}

#[test]
fn a_command_beside_the_app_stops_where_the_data_is_sealed_anew() -> Done {
    let root = unpacked("beside_resealed", "new")?;
    let data = root.join("data");
    drop(opened(&root)?);
    let mut app = Python::start(
        &data,
        "fcntl.flock(f, fcntl.LOCK_EX)\nsay('held')\nsys.stdin.readline()",
    )?;
    assert_eq!(app.said()?, "held");
    let store = Store::beside(&data, keys(&root)?, Options::server(AT, Version::FIRST))?;
    let reseal = || -> Done {
        let theirs = Keyring::handed_over(vec![DataKey::from_bytes([0x5a; 32])])?;
        Connection::open(data.join("sanguity.db"))?.execute(
            "UPDATE meta SET v = ?1 WHERE k = 'pepper'",
            [seal_field(theirs.current(), "made up")?],
        )?;
        Ok(())
    };
    assert!(!during(&root, &store, reseal)?);
    assert_eq!(listing(&root.join("backups"))?, Vec::<String>::new());
    app.end()
}

fn named(day: u32) -> String {
    format!("sanguity-backup-202611{day:02}-120000.tar.gz")
}

#[test]
fn a_backups_name() {
    assert!(is_backup_name(NAME));
    for bad in [
        "sanguity-backup-20261115-120000.tar.gz.part",
        "sanguity-backup-20261115-12000.tar.gz",
        "sanguity-backup-20261115_120000.tar.gz",
        "sanguity-backup-2026111a-120000.tar.gz",
        "sanguity-backup-20261115-120000.tar",
        "x-sanguity-backup-20261115-120000.tar.gz",
        "",
    ] {
        assert!(!is_backup_name(bad), "{bad}");
    }
}

#[test]
fn prune_keeps_the_newest_the_updates_own_and_one_dated_ahead() -> Done {
    let root = common::scratch("prune")?;
    let to = root.join("backups");
    for day in [1, 2, 3, 4, 5, 16, 17] {
        put(&to.join(named(day)), b"made up")?;
    }
    put(&to.join("notes.txt"), b"made up")?;
    fs::create_dir(to.join("sanguity-backup-20261101-000000.tar.gz"))?;
    put(&root.join("target"), b"kept")?;
    symlink(root.join("target"), to.join(named(6)))?;
    let listed: Vec<String> = list(&to)?.into_iter().map(|one| one.name).collect();
    assert_eq!(listed, [1, 2, 3, 4, 5, 6, 16, 17].map(named));
    assert_eq!(prune(&to, 0, &[], NOW)?, Vec::<String>::new());
    // the 16th at noon is a day ahead to the second, which is not yet dated ahead; the 17th is
    let update = named(1);
    let gone = prune(&to, 2, &[&update], NOW)?;
    assert_eq!(gone, [2, 3, 4, 5].map(named));
    let listed: Vec<String> = list(&to)?.into_iter().map(|one| one.name).collect();
    assert_eq!(listed, [1, 6, 16, 17].map(named));
    assert_eq!(prune(&to, 1, &[], NOW)?, [1, 6].map(named));
    assert!(root.join("target").exists());
    assert!(to.join("notes.txt").exists());
    // 18:00 on the 16th, in a zone 12 hours ahead, is 6:00 that day in UTC: not yet a day ahead
    let evening = "sanguity-backup-20261116-180000.tar.gz";
    put(&to.join(evening), b"made up")?;
    let zoned = Now {
        at: AT,
        offset: 12 * 3600,
    };
    assert_eq!(prune(&to, 1, &[], zoned)?, [named(16)]);
    assert_eq!(list(&root.join("none"))?, Vec::new());
    Ok(())
}

/// A file whose last change was `ago` seconds before the tests' moment
fn aged(path: &Path, bytes: &[u8], ago: u64) -> Done {
    put(path, bytes)?;
    let at: SystemTime = UNIX_EPOCH + Duration::from_secs(AT.unsigned_abs() - ago);
    File::options().write(true).open(path)?.set_modified(at)?;
    Ok(())
}

#[test]
fn clean_leftovers_spares_an_empty_file_younger_than_an_hour() -> Done {
    let root = unpacked("leftovers", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let to = root.join("backups");
    aged(&to.join(named(1)), b"", 3601)?;
    aged(&to.join(named(2)), b"", 3599)?;
    aged(&to.join(named(3)), b"made up", 7200)?;
    put(&to.join(format!("{}.part", named(4))), b"half")?;
    put(&to.join("notes.part"), b"made up")?;
    put(&to.join("sanguity-backup-x.tar.gz.part"), b"made up")?;
    let folders = [
        to.join(".sanguity-snapshot-ab"),
        to.join(".sanguity-check-cd"),
        to.join(".sanguity-offsite-ef"),
        data.join(".sanguity-key-check-gh"),
    ];
    for folder in &folders {
        put(&folder.join("sanguity.db"), b"made up")?;
    }
    put(&root.join("elsewhere/kept"), b"made up")?;
    symlink(root.join("elsewhere"), to.join(".sanguity-check-link"))?;
    symlink(root.join("elsewhere/kept"), to.join(named(5)))?;
    let elsewhere = snapshot(&root.join("elsewhere"))?;
    assert_eq!(clean_leftovers(&store, &to, AT)?, 6);
    assert_eq!(
        listing(&to)?,
        [
            ".sanguity-check-link".to_owned(),
            "notes.part".to_owned(),
            named(2),
            named(3),
            named(5),
            "sanguity-backup-x.tar.gz.part".to_owned(),
        ]
    );
    assert!(folders.iter().all(|folder| !folder.exists()));
    assert_eq!(snapshot(&root.join("elsewhere"))?, elsewhere);
    assert_eq!(clean_leftovers(&store, &root.join("none"), AT)?, 0);
    Ok(())
}

#[test]
fn a_backup_folder_that_cant_be_written_says_so() -> Done {
    let root = unpacked("readonly", "new")?;
    let to = root.join("backups");
    fs::create_dir(&to)?;
    fs::set_permissions(&to, Permissions::from_mode(0o500))?;
    let made = make(&opened(&root)?, &root.join("data"), &to);
    fs::set_permissions(&to, Permissions::from_mode(0o700))?;
    // root writes all the same
    if made.is_err() {
        assert_eq!(listing(&to)?, Vec::<String>::new());
    }
    Ok(())
}

#[test]
fn a_backup_writes_only_in_the_folder_it_made() -> Done {
    let root = unpacked("held", "full")?;
    let data = root.join("data");
    let to = root.join("backups");
    let store = opened(&root)?;
    // named by a row and not there: the database is copied again
    fs::remove_file(data.join(PHOTO))?;
    let had = fs::metadata(data.join("sanguity.db"))?;
    let names_before = listing(&data)?;
    let elsewhere = || -> Done {
        let work = listing(&to)?
            .into_iter()
            .find(|name| name.starts_with(".sanguity-snapshot-"))
            .ok_or("no work folder")?;
        fs::rename(to.join(&work), root.join("moved"))?;
        symlink(&data, to.join(&work))?;
        Ok(())
    };
    assert!(!during(&root, &store, elsewhere)?);
    let has = fs::metadata(data.join("sanguity.db"))?;
    assert_eq!((has.ino(), has.len()), (had.ino(), had.len()));
    assert_eq!(listing(&data)?, names_before);
    assert_eq!(listing(&root.join("moved"))?, Vec::<String>::new());
    Ok(())
}

/// A backup of `data` with these server files, and what it holds
fn with_server(root: &Path, store: &Store, server: &[(&str, &str)]) -> Made<(u64, Vec<String>)> {
    let data = root.join("data");
    let what = What {
        server: server
            .iter()
            .map(|(name, from)| ServerFile {
                name: (*name).to_owned(),
                path: data.join(from),
                sealed: false,
            })
            .collect(),
        watch: None,
        watch_seen: false,
    };
    let to = root.join("backups");
    let made = create(
        store,
        &Folder::new(&data),
        &to,
        &what,
        NOW,
        &Limits::server(),
        &mut |_, _| {},
    )?;
    let found = members(&to.join(&made.name))?;
    let names = names(&found).into_iter().map(str::to_owned).collect();
    Ok((made.left_out, names))
}

#[test]
fn the_databases_files_are_never_read_by_another_name() -> Done {
    let root = unpacked("aliases", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    store.write(
        |_| Ok::<_, store::error::StoreError>(()),
        |write| write.meta_set("made_up", Some("1")),
    )?;
    fs::create_dir_all(data.join("tls"))?;
    fs::create_dir_all(data.join("profiles/1/imported/1"))?;
    fs::create_dir_all(data.join("build"))?;
    symlink(data.join("sanguity.db"), data.join("tls/cert.pem"))?;
    symlink(data.join("sanguity.db-wal"), data.join("tls/wal"))?;
    fs::hard_link(
        data.join("sanguity.db"),
        data.join("profiles/1/imported/1/copy"),
    )?;
    fs::hard_link(data.join("sanguity.db-shm"), data.join("build/shm"))?;
    let given = [("tls/cert.pem", "tls/cert.pem"), ("tls/wal", "tls/wal")];
    let (left_out, names) = with_server(&root, &store, &given)?;
    assert_eq!(left_out, 2);
    assert_eq!(names, ["sanguity.db", "manifest.json"]);
    Ok(())
}

#[test]
fn a_server_file_is_taken_from_the_data_folder_alone() -> Done {
    let root = unpacked("server_inside", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&root.join("outside.pem"), b"made up")?;
    put(&data.join("tls/real.pem"), b"made up")?;
    put(&data.join("profiles/1/note"), b"made up")?;
    symlink(root.join("outside.pem"), data.join("tls/out.pem"))?;
    symlink("real.pem", data.join("tls/in.pem"))?;
    symlink("../profiles/1/note", data.join("tls/note.pem"))?;
    let given = [
        ("tls/out.pem", "tls/out.pem"),
        ("tls/away.pem", "../outside.pem"),
        ("tls/note.pem", "tls/note.pem"),
        ("tls\\real.pem", "tls/real.pem"),
        ("tls/in.pem", "tls/in.pem"),
    ];
    let (left_out, names) = with_server(&root, &store, &given)?;
    assert_eq!(left_out, 4);
    let server: Vec<&String> = names.iter().filter(|n| n.starts_with("server/")).collect();
    assert_eq!(server, ["server/tls/in.pem"]);
    Ok(())
}

#[test]
fn the_receivers_folders_are_read_below_its_own_without_links() -> Done {
    let root = unpacked("receiver_below", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let to = root.join("backups");
    let watched = |to: &Path| -> Made<Vec<String>> {
        let made = make(&store, &data, to)?;
        let found = members(&to.join(made.name))?;
        Ok(names(&found)
            .into_iter()
            .filter(|name| name.starts_with("watch/"))
            .map(str::to_owned)
            .collect())
    };
    // the receiver's own folder may be a link
    fs::rename(data.join("watch"), root.join("receiver"))?;
    symlink(root.join("receiver"), data.join("watch"))?;
    assert!(watched(&to)?.iter().any(|name| name == RAW));
    // a folder below it may not
    fs::rename(data.join("watch/profiles"), root.join("elsewhere"))?;
    symlink(root.join("elsewhere"), data.join("watch/profiles"))?;
    assert_eq!(watched(&root.join("again"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_folder_of_the_data_folder_may_be_a_link() -> Done {
    let root = unpacked("top_link", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&root.join("built/a"), b"made up")?;
    fs::create_dir_all(data.join("build"))?;
    fs::remove_dir_all(data.join("build"))?;
    symlink(root.join("built"), data.join("build"))?;
    let to = root.join("backups");
    make(&store, &data, &to)?;
    assert!(names(&members(&to.join(NAME))?).contains(&"build/a"));
    Ok(())
}

/// One limit made smaller
type Change = fn(&mut Limits);

/// What a backup's limits count, as this one of them has it
fn counted(archive: &Path) -> Made<Limits> {
    let found = members(archive)?;
    let sizes = || found.iter().map(|one| one.bytes.len() as u64);
    // each member's name and each folder's on the way to one
    let mut held = BTreeSet::new();
    for one in &found {
        for (at, _) in one.name.match_indices('/') {
            held.insert(one.name.get(..at).ok_or("no folder")?.to_owned());
        }
    }
    let names = held.iter().chain(found.iter().map(|one| &one.name));
    let said = &member(&found, "manifest.json")?.bytes;
    Ok(Limits {
        members: found.len() as u64,
        unpacked: sizes().sum(),
        member: sizes().max().ok_or("empty")?,
        manifest: said.len() as u64,
        names: names.map(|name| name.len() as u64).sum(),
        values: said.iter().filter(|byte| b",[{".contains(byte)).count(),
        ..Limits::server()
    })
}

#[test]
fn what_create_names_verify_takes_and_one_more_is_refused() -> Done {
    let root = unpacked("within", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let ring = keys(&root)?;
    let within = |to: &str, limits: &Limits| {
        let folder = Folder::new(&data);
        // the records alone: what of the receiver's doesn't fit is left out, and nothing fails
        let what = What {
            watch: None,
            ..what(&data)
        };
        let to = root.join(to);
        create(&store, &folder, &to, &what, NOW, limits, &mut |_, _| {})
    };
    let free = within("free", &Limits::server())?;
    assert_eq!(free.limit_percent, 0);
    let exact = counted(&root.join("free").join(&free.name))?;
    let made = within("exact", &exact)?;
    assert_eq!(made.limit_percent, 100);
    assert!(verify(&root.join("exact").join(&made.name), &ring, &exact).is_ok());
    let half = Limits {
        members: exact.members * 2,
        ..Limits::server()
    };
    assert_eq!(within("half", &half)?.limit_percent, 50);
    let less: [(Over, Change); 6] = [
        (Over::Members, |l| l.members -= 1),
        (Over::Members, |l| l.names -= 1),
        (Over::Unpacked, |l| l.unpacked -= 1),
        (Over::Member, |l| l.member -= 1),
        (Over::Manifest, |l| l.manifest -= 1),
        (Over::Manifest, |l| l.values -= 1),
    ];
    for (at, (over, change)) in less.into_iter().enumerate() {
        let mut limits = exact;
        change(&mut limits);
        let to = format!("less{at}");
        assert_eq!(
            within(&to, &limits),
            Err(BackupError::TooLarge(over)),
            "{at}"
        );
        assert_eq!(listing(&root.join(&to))?, Vec::<String>::new(), "{at}");
    }
    // one more file than was taken
    put(&data.join("build/one-more"), b"")?;
    let members = Limits {
        members: exact.members,
        ..Limits::server()
    };
    assert_eq!(
        within("more", &members),
        Err(BackupError::TooLarge(Over::Members))
    );
    assert_eq!(listing(&root.join("more"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn a_servers_file_is_sealed_where_it_holds_a_key_or_any_entry_says_so() -> Done {
    let root = unpacked("sealed_server", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&data.join("tls/both.pem"), b"made-up certificate and key")?;
    let held = b"made up\n-----BEGIN EC PRIVATE KEY-----\nmade up\n";
    put(&data.join("tls/said-plain.pem"), held)?;
    put(&data.join("tls/first.pem"), b"made up")?;
    // a key's file name in the settings, which 0.4.2 reads without unsealing
    let settings = br#"{"key": "tls/MY PRIVATE KEY.pem", "note": "-----BEGIN PRIVATE KEY-----"}"#;
    put(&data.join("server-settings.json"), settings)?;
    let words = b"made up: where the PRIVATE KEY is kept\n-----\n";
    put(&data.join("tls/notes.txt"), words)?;
    let file = |name: &str, sealed: bool| ServerFile {
        name: name.to_owned(),
        path: data.join(name),
        sealed,
    };
    // one file that is both certificate and key is named twice
    let what = What {
        server: vec![
            file("tls/both.pem", false),
            file("tls/both.pem", true),
            file("tls/said-plain.pem", false),
            file("tls/first.pem", true),
            file("tls/first.pem", false),
            file("server-settings.json", true),
            file("tls/notes.txt", false),
        ],
        watch: None,
        watch_seen: false,
    };
    let to = root.join("backups");
    let folder = Folder::new(&data);
    let limits = Limits::server();
    let made = create(&store, &folder, &to, &what, NOW, &limits, &mut |_, _| {})?;
    assert_eq!(made.left_out, 0);
    let found = members(&to.join(&made.name))?;
    let sealed =
        |name: &str| -> Made<Vec<u8>> { Ok(open(&keys(&root)?, &member(&found, name)?.bytes)?) };
    assert_eq!(
        sealed("server/tls/both.pem")?,
        b"made-up certificate and key"
    );
    assert_eq!(sealed("server/tls/said-plain.pem")?, held);
    assert_eq!(sealed("server/tls/first.pem")?, b"made up");
    // as they are: 0.4.2 puts them back as the member holds them
    assert_eq!(
        member(&found, "server/server-settings.json")?.bytes,
        settings
    );
    assert_eq!(member(&found, "server/tls/notes.txt")?.bytes, words);
    assert_eq!(
        names(&found)
            .iter()
            .filter(|n| n.starts_with("server/"))
            .count(),
        5
    );
    Ok(())
}

#[test]
fn files_that_are_not_sealed_are_counted() -> Done {
    let root = unpacked("plain", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    assert_eq!(make(&store, &data, &root.join("sealed"))?.plain, 0);
    put(&data.join("profiles/1/imported/1/a.txt"), b"made up")?;
    put(&data.join("profiles/1/journal/empty.img"), b"")?;
    // not under profiles/, where nothing is sealed
    put(&data.join("build/a"), b"made up")?;
    let to = root.join("backups");
    let made = make(&store, &data, &to)?;
    assert_eq!(made.plain, 2);
    let report = check(
        &verify(&to.join(&made.name), &keys(&root)?, &Limits::server())?,
        &Folder::new(&data),
    );
    assert_eq!(report.plain, 2);
    assert!(report.ok, "{:?}", report.problems);
    Ok(())
}

#[test]
fn a_long_text_is_digested_as_it_is_written_whole() -> Done {
    // past the piece it is written in, with marks of two to four bytes across the edges
    let text = format!("a{}", "\u{e9}\"\n\u{1f600}".repeat(3000));
    let mut all = pycompat::json::Object::new();
    all.insert("x", Value::Str(text));
    all.insert(
        "a",
        Value::Array(vec![Value::Str("b".to_owned()), Value::Bool(true)]),
    );
    let value = Value::Object(all);
    let style = pycompat::json::Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    let whole = pycompat::json::write(&value, style);
    assert_eq!(manifest_digest(&value), sha(whole.as_bytes()));
    Ok(())
}

const DATABASE_OF: &str = "watch/profiles/1/watch.db";
const EARLY: &str = "watch/profiles/1/raw/2026/11/12/090000000000-a.json.gz";
const LATER: &str = "watch/profiles/1/raw/2026/11/13/090000000000-b.json.gz";
const LAST: &str = "watch/profiles/1/raw/2026/11/14/090000000000-c.json.gz";

/// The recorded folder with a receiver's database made by `sql`, sealed, and three uploads of 3,000, 2,000 and 1,000
/// bytes, oldest first
fn received(test: &str, sql: &str) -> Made<PathBuf> {
    let root = unpacked(test, "full")?;
    let data = root.join("data");
    fs::remove_dir_all(data.join("watch"))?;
    let made = root.join("watch.db");
    Connection::open(&made)?.execute_batch(sql)?;
    let sealed = seal(keys(&root)?.current(), &fs::read(&made)?)?;
    put(&data.join(DATABASE_OF), &sealed)?;
    for (name, size) in [(EARLY, 3000), (LATER, 2000), (LAST, 1000)] {
        put(&data.join(name), &vec![7; size])?;
    }
    Ok(root)
}

const RECEIVED: &str = "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT); CREATE TABLE samples(v); \
                        INSERT INTO samples VALUES(1), (2)";

/// A backup of the folder under `root` into `to` under it, with or without the receiver's data
fn made_within(
    root: &Path,
    store: &Store,
    to: &str,
    watched: bool,
    limits: &Limits,
) -> Made<(store::backup::create::Made, PathBuf)> {
    let data = root.join("data");
    // said whatever the folder lets be seen
    let receiver = Receiver {
        folder: data.join("watch"),
        slots: vec!["1".to_owned()],
    };
    let what = What {
        watch: watched.then_some(receiver),
        ..what(&data)
    };
    let to = root.join(to);
    let folder = Folder::new(&data);
    let made = create(store, &folder, &to, &what, NOW, limits, &mut |_, _| {})?;
    let path = to.join(&made.name);
    Ok((made, path))
}

fn watched_in(found: &[backup::Member]) -> Vec<&str> {
    let mut watched = names(found);
    watched.retain(|name| name.starts_with("watch/"));
    watched
}

fn short(database: bool, uploads: u64, folders: u64) -> Shortfall {
    Shortfall {
        database,
        uploads,
        folders,
        uncounted: false,
    }
}

fn one(short: Shortfall) -> std::collections::BTreeMap<String, Shortfall> {
    [("1".to_owned(), short)].into()
}

/// What the manifest of the backup at `path` says, what a check of it finds it was made without, and that it passes
fn said_short(root: &Path, path: &Path, limits: &Limits) -> Made<(Value, Value)> {
    let ring = keys(root)?;
    let checked = verify(path, &ring, limits)?;
    let report = check(&checked, &Folder::new(root.join("data")));
    assert_eq!(report.problems, Vec::new());
    assert!(report.ok);
    let found = members(path)?;
    let whole = manifest(&found)?;
    let all = object(Some(&whole))?;
    let slots = object(all.get("watch"))?;
    let slot = slots.get("1").ok_or("no slot")?.clone();
    let left = all.get("watch_left_out").cloned().unwrap_or(Value::Null);
    assert_eq!(all.get("no_watch"), None);
    Ok((slot, left))
}

#[test]
fn the_receivers_data_gets_what_the_records_leave() -> Done {
    let root = received("room", RECEIVED)?;
    let store = opened(&root)?;
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    let records = counted(&records)?;
    let (whole, _) = made_within(&root, &store, "whole", true, &Limits::server())?;
    assert_eq!(whole.short, [].into());
    // room for the database and two files more: the database, then the newest uploads
    let limits = Limits {
        members: records.members + 3,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "members", true, &limits)?;
    let found = members(&path)?;
    assert_eq!(watched_in(&found), [DATABASE_OF, LATER, LAST]);
    assert_eq!(made.short, one(short(false, 1, 0)));
    assert_eq!(made.limit_percent, 100);
    let (slot, left) = said_short(&root, &path, &limits)?;
    assert_eq!(
        object(Some(&slot))?
            .get("uploads")
            .map(pycompat::json::py_str),
        Some("2".into())
    );
    assert!(left == parsed(r#"{"1": {"database": false, "uploads": 1, "folders": 0}}"#)?);
    let ring = keys(&root)?;
    let checked = verify(&path, &ring, &limits)?;
    let report = check(&checked, &Folder::new(root.join("data")));
    assert_eq!(report.short, one(short(false, 1, 0)));
    // room for the records alone: all of the receiver's is left out, and said
    let limits = Limits {
        members: records.members,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "none", true, &limits)?;
    assert_eq!(watched_in(&members(&path)?), Vec::<&str>::new());
    assert_eq!(made.short, one(short(true, 3, 0)));
    said_short(&root, &path, &limits)?;
    // the records alone over it: no backup
    let limits = Limits {
        members: records.members - 1,
        ..Limits::server()
    };
    assert!(made_within(&root, &store, "over", true, &limits).is_err());
    Ok(())
}

#[test]
fn whatever_the_limit_what_is_made_passes_under_it() -> Done {
    let root = received("any_limit", RECEIVED)?;
    let store = opened(&root)?;
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    let (_, whole) = made_within(&root, &store, "whole", true, &Limits::server())?;
    let (records, whole) = (counted(&records)?, counted(&whole)?);
    let ring = keys(&root)?;
    type Field = fn(&mut Limits) -> &mut u64;
    // above the records alone by what the manifest says of one slot
    let fields: [(Field, u64, u64); 4] = [
        (
            |l| &mut l.unpacked,
            records.unpacked + 1500,
            whole.unpacked + 600,
        ),
        (
            |l| &mut l.member,
            records.member.max(500),
            records.member + 4000,
        ),
        (
            |l| &mut l.manifest,
            records.manifest + 1000,
            whole.manifest + 600,
        ),
        (|l| &mut l.names, records.names, whole.names),
    ];
    let mut trials: Vec<Limits> = Vec::new();
    for (field, from, to) in fields {
        for step in 0..=12 {
            let mut limits = Limits::server();
            *field(&mut limits) = from + (to - from) * step / 12;
            trials.push(limits);
        }
    }
    for values in records.values + 14..=whole.values + 2 {
        trials.push(Limits {
            values,
            ..Limits::server()
        });
    }
    for (at, limits) in trials.iter().enumerate() {
        let to = format!("trial{at}");
        let (_, path) = made_within(&root, &store, &to, true, limits)
            .map_err(|error| format!("{at}: {error}"))?;
        assert!(verify(&path, &ring, limits).is_ok(), "{at}");
    }
    Ok(())
}

#[test]
fn what_cant_be_read_of_the_receivers_is_left_out() -> Done {
    let root = received("unreadable", RECEIVED)?;
    let data = root.join("data");
    let store = opened(&root)?;
    let mode = |name: &str, mode: u32| -> Done {
        fs::set_permissions(data.join(name), Permissions::from_mode(mode))?;
        Ok(())
    };
    let all = Limits::server();
    let cases: [(&str, u32, Shortfall, &[&str]); 4] = [
        (
            LAST,
            0o600,
            short(false, 1, 0),
            &[DATABASE_OF, EARLY, LATER],
        ),
        (
            "watch/profiles/1/raw/2026/11/13",
            0o700,
            short(false, 0, 1),
            &[DATABASE_OF, EARLY, LAST],
        ),
        (DATABASE_OF, 0o600, short(true, 0, 0), &[EARLY, LATER, LAST]),
        // a folder whose names can't be asked after
        ("watch/profiles/1", 0o700, short(true, 0, 1), &[]),
    ];
    for (at, (name, back, left, kept)) in cases.into_iter().enumerate() {
        mode(name, 0)?;
        let made = made_within(&root, &store, &format!("case{at}"), true, &all);
        mode(name, back)?;
        let (made, path) = made?;
        assert_eq!(watched_in(&members(&path)?), kept, "{name}");
        assert_eq!(made.short, one(left), "{name}");
        said_short(&root, &path, &all)?;
    }
    // the receiver's folder itself
    mode("watch", 0)?;
    let made = made_within(&root, &store, "folder", true, &all);
    mode("watch", 0o700)?;
    let (made, path) = made?;
    assert_eq!(made.short, one(short(false, 0, 1)));
    said_short(&root, &path, &all)?;
    // a record that can't be read still makes no backup
    mode(PHOTO, 0)?;
    let made = made_within(&root, &store, "record", true, &all);
    mode(PHOTO, 0o600)?;
    assert!(made.is_err());
    Ok(())
}

/// Rows enough that counting them takes more than one look at the clock
const ROWS: &str = "CREATE TABLE samples(v); \
     WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000) INSERT INTO samples SELECT i FROM n";

#[test]
fn a_receivers_database_that_takes_too_long_is_taken_uncounted() -> Done {
    let root = received("slow", ROWS)?;
    let store = opened(&root)?;
    let limits = Limits {
        time: Duration::ZERO,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "slow", true, &limits)?;
    let found = members(&path)?;
    assert_eq!(watched_in(&found), [DATABASE_OF, EARLY, LATER, LAST]);
    let uncounted = Shortfall {
        uncounted: true,
        ..Shortfall::default()
    };
    assert_eq!(made.short, one(uncounted));
    let (slot, left) = said_short(&root, &path, &Limits::server())?;
    assert_eq!(object(Some(&slot))?.get("counts"), Some(&Value::Null));
    assert_eq!(left, Value::Null);
    Ok(())
}

#[test]
fn nothing_long_is_read_from_a_receivers_database_as_a_backup_is_made() -> Done {
    // a mark longer than what is read as a backup is made
    let long = "CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT); \
                INSERT INTO meta VALUES('saved', printf('%.*c', 17000, '9'))";
    let root = received("short", long)?;
    let store = opened(&root)?;
    let (_, path) = made_within(&root, &store, "short", true, &Limits::server())?;
    let whole = manifest(&members(&path)?)?;
    let slots = object(object(Some(&whole))?.get("watch"))?;
    // not read, so that every upload came after it
    let after = object(slots.get("1"))?.get("after");
    assert_eq!(after.map(pycompat::json::py_str), Some("3".into()));
    Ok(())
}

#[test]
fn a_receivers_database_too_long_to_be_read_whole_is_taken_uncounted() -> Done {
    let root = received("unread", RECEIVED)?;
    let store = opened(&root)?;
    let limits = Limits {
        watch_db: 1,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "unread", true, &limits)?;
    let found = members(&path)?;
    assert_eq!(watched_in(&found), [DATABASE_OF, EARLY, LATER, LAST]);
    assert_eq!(made.short, std::collections::BTreeMap::new());
    let whole = manifest(&found)?;
    let slots = object(object(Some(&whole))?.get("watch"))?;
    assert_eq!(object(slots.get("1"))?.get("counts"), Some(&Value::Null));
    // and a check that reads no more than that says so
    let ring = keys(&root)?;
    let checked = verify(&path, &ring, &limits)?;
    let report = check(&checked, &Folder::new(root.join("data")));
    assert!(report.ok, "{:?}", report.problems);
    let too_large = Uncounted {
        slot: "1".to_owned(),
        why: Why::TooLarge,
    };
    assert_eq!(report.uncounted, [too_large]);
    Ok(())
}

#[test]
fn an_upload_longer_than_the_receiver_takes_is_left_out() -> Done {
    let root = received("too_long", RECEIVED)?;
    let long = root.join("data/watch/profiles/1/raw/2026/11/15/090000000000-long.json.gz");
    put(&long, b"")?;
    File::options().write(true).open(&long)?.set_len(34 << 20)?;
    let store = opened(&root)?;
    let (made, path) = made_within(&root, &store, "long", true, &Limits::server())?;
    assert_eq!(made.short, one(short(false, 1, 0)));
    assert_eq!(
        watched_in(&members(&path)?),
        [DATABASE_OF, EARLY, LATER, LAST]
    );
    Ok(())
}

#[test]
fn a_receivers_file_under_a_name_no_backup_takes_is_counted() -> Done {
    let root = received("odd_names", RECEIVED)?;
    let raw = root.join("data/watch/profiles/1/raw");
    let deep = format!("{}made-up.json.gz", "a/".repeat(70));
    put(&raw.join(deep), b"made up")?;
    let not_text = OsStr::from_bytes(b"090000000000-\xff.json.gz");
    put(&raw.join(not_text), b"made up")?;
    // a folder whose name isn't text
    fs::create_dir(raw.join(OsStr::from_bytes(b"\xfe")))?;
    // and one that is no upload
    put(&raw.join(OsStr::from_bytes(b"\xff.txt")), b"made up")?;
    let store = opened(&root)?;
    let (made, path) = made_within(&root, &store, "odd", true, &Limits::server())?;
    assert_eq!(made.short, one(short(false, 2, 1)));
    said_short(&root, &path, &Limits::server())?;
    Ok(())
}

#[test]
fn the_newest_uploads_are_kept_over_all_slots() -> Done {
    let root = received("two_slots", RECEIVED)?;
    for (slot, month) in [("1", 9), ("2", 8)] {
        for at in 0..100 {
            let name = format!(
                "data/watch/profiles/{slot}/raw/2026/{month:02}/01/{at:06}000000-made-up.json.gz"
            );
            put(&root.join(name), b"made up")?;
        }
    }
    let store = opened(&root)?;
    let data = root.join("data");
    let receiver = Receiver {
        folder: data.join("watch"),
        slots: vec!["1".to_owned(), "2".to_owned()],
    };
    let what = What {
        watch: Some(receiver),
        ..what(&data)
    };
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    // the database, the three latest and two of the first slot's others
    let limits = Limits {
        members: counted(&records)?.members + 6,
        ..Limits::server()
    };
    let to = root.join("many");
    let folder = Folder::new(&data);
    let made = create(&store, &folder, &to, &what, NOW, &limits, &mut |_, _| {})?;
    let found = members(&to.join(&made.name))?;
    let watched = watched_in(&found);
    assert_eq!(watched.len(), 6, "{watched:?}");
    assert!(
        watched
            .iter()
            .all(|name| name.starts_with("watch/profiles/1/"))
    );
    let left = |slot: &str| made.short.get(slot).map(|short| short.uploads);
    assert_eq!((left("1"), left("2")), (Some(98), Some(100)));
    Ok(())
}

#[test]
fn a_file_that_becomes_a_folder_while_copying_makes_no_backup() -> Done {
    let root = unpacked("file_folder", "new")?;
    let data = root.join("data");
    let store = opened(&root)?;
    put(&data.join("build/a"), b"made up")?;
    put(&data.join("build/went"), b"made up")?;
    let becomes = || -> Done {
        // one gone, so that it is all looked at again
        fs::remove_file(data.join("build/went"))?;
        fs::remove_file(data.join("build/a"))?;
        put(&data.join("build/a/b"), b"made up")
    };
    assert!(!during(&root, &store, becomes)?);
    assert_eq!(listing(&root.join("backups"))?, Vec::<String>::new());
    Ok(())
}

#[test]
fn more_files_than_a_backup_takes_are_said_before_it_is_written() -> Done {
    let root = unpacked("too_many", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let limits = Limits {
        members: 2,
        ..Limits::server()
    };
    let mut told = 0;
    let made = create(
        &store,
        &Folder::new(&data),
        &root.join("backups"),
        &what(&data),
        NOW,
        &limits,
        &mut |_, _| told += 1,
    );
    assert_eq!(made, Err(BackupError::TooLarge(Over::Members)));
    assert_eq!(told, 0);
    Ok(())
}

#[test]
fn a_persons_own_tmp_file_is_in_the_backup() -> Done {
    let root = unpacked("own_tmp", "full")?;
    let data = root.join("data");
    let store = opened(&root)?;
    let taken = [
        "build/files-a/scan.tmp",
        "profiles/1/imported/.deleting-2/scan.tmp",
        "profiles/1/imported/3/documents/scan.tmp",
    ];
    let left = [
        "build/made-up.json.0123456789ab.tmp",
        "profiles/1/imported/3/documents/a.pdf.0123456789ab.tmp",
        "profiles/1/journal/half.tmp",
    ];
    for name in taken.iter().chain(&left) {
        put(&data.join(name), b"made up")?;
    }
    let to = root.join("backups");
    make(&store, &data, &to)?;
    let found = members(&to.join(NAME))?;
    let mut ours = names(&found);
    ours.retain(|name| taken.contains(name) || left.contains(name));
    assert_eq!(ours, taken);
    let ring = keys(&root)?;
    let checked = verify(&to.join(NAME), &ring, &Limits::server())?;
    assert!(check(&checked, &Folder::new(&data)).ok);
    Ok(())
}

#[test]
fn row_counts_there_is_no_room_for_are_not_said() -> Done {
    // so many tables that their rows' counts are longer than all else of the slot
    let tables: String = (0..300)
        .map(|at| format!("CREATE TABLE made_up_table_{at:03}(v);"))
        .collect();
    let root = received("long_counts", &tables)?;
    let store = opened(&root)?;
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    let limits = Limits {
        manifest: counted(&records)?.manifest + 2000,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "counts", true, &limits)?;
    assert_eq!(made.short, [].into());
    let whole = manifest(&members(&path)?)?;
    let slots = object(object(Some(&whole))?.get("watch"))?;
    assert_eq!(object(slots.get("1"))?.get("counts"), Some(&Value::Null));
    assert!(verify(&path, &keys(&root)?, &limits).is_ok());
    Ok(())
}

#[test]
fn uploads_there_are_no_values_left_for_are_left_out() -> Done {
    let root = received("many_values", RECEIVED)?;
    let raw = root.join("data/watch/profiles/1/raw/2026/11/10");
    for at in 0..40 {
        put(
            &raw.join(format!("{at:06}000000-made-up.json.gz")),
            b"made up",
        )?;
    }
    let store = opened(&root)?;
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    let limits = Limits {
        values: counted(&records)?.values + 30,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "values", true, &limits)?;
    let left = made.short.get("1").ok_or("all taken")?.uploads;
    assert!((1..43).contains(&left), "{left}");
    assert!(verify(&path, &keys(&root)?, &limits).is_ok());
    Ok(())
}

#[test]
fn of_many_more_uploads_than_a_backup_takes_the_newest_are_kept() -> Done {
    let root = received("very_many", RECEIVED)?;
    let raw = root.join("data/watch/profiles/1/raw/2026/11/10");
    for at in 0..100 {
        put(
            &raw.join(format!("{at:06}000000-made-up.json.gz")),
            b"made up",
        )?;
    }
    let store = opened(&root)?;
    let (_, records) = made_within(&root, &store, "records", false, &Limits::server())?;
    let limits = Limits {
        members: counted(&records)?.members + 4,
        ..Limits::server()
    };
    let (made, path) = made_within(&root, &store, "many", true, &limits)?;
    assert_eq!(
        watched_in(&members(&path)?),
        [DATABASE_OF, EARLY, LATER, LAST]
    );
    assert_eq!(made.short, one(short(false, 100, 0)));
    Ok(())
}
