//! Restores that 0.4.2 left stopped, and what only a step inside putting one back shows

use std::error::Error;
use std::fs;
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use super::{
    CROSSES, Journal, PutBack, REPLACES, Unfinished, kept, put_back, put_back_with, renamed,
    tidy_locked, unfinished,
};
use crate::error::{Refusal, StoreError};
use crate::files::{Folder, Held};
use crate::gate;
use crate::lock;
use crate::restore::RestoreError;
use crate::restore::kit::{
    ASIDE, Done, Made, NOTE, Tree, at, but_a_restores, empty, put, stopped_at_each, to_be_stopped,
    tree, unpacked,
};

/// The restore of the recording that had all in place, and only its note left
const DONE: usize = 5;
/// What the made-up folder had before its restore
const ALL: [&str; 4] = ["sanguity.db", "sanguity.db-wal", "profiles", "build"];

/// A folder 0.4.2 left, `data` in it
fn stop(test: &str, which: &str) -> Made<PathBuf> {
    let root = empty(test)?;
    unpacked(&root, &format!("stops/{which}.tar.gz"))?;
    Ok(root)
}

/// Today's folder, told from what a stop left before any of the backup's was written: what is in the data folder and
/// what is in the folder beside
fn todays(data: &Path) -> Made<Tree> {
    let mut found = but_a_restores(tree(data)?);
    let mut aside = tree(&data.join(ASIDE))?;
    aside.remove(".restoring.db");
    found.append(&mut aside);
    Ok(found)
}

fn back(data: &Path) -> Result<bool, RestoreError> {
    let lock = lock::take(data).map_err(StoreError::from)?;
    Ok(put_back(&lock, &Folder::new(data))?.was)
}

fn note(data: &Path, text: &str) -> Done {
    put(&data.join(NOTE), text.as_bytes())
}

fn note_of(existed: &[&str], moved: &[&str], more: &str) -> String {
    format!(
        "{{\"backup\": \"b\", \"aside\": \"{ASIDE}\", \"existed\": {existed:?}, \"moved\": {moved:?}{more}}}"
    )
}

/// A data folder with small files, a restore stopped with everything moved and the backup's half written
fn made_up(test: &str) -> Made<PathBuf> {
    let data = empty(test)?.join("data");
    for (name, was, new) in [
        ("sanguity.db", "today's rows", Some("the backup's rows")),
        ("sanguity.db-wal", "today's rows waiting", None),
        (
            "profiles/1/a.json",
            "today's",
            Some("the backup's, half of it"),
        ),
        ("build/b.json", "today's", None),
    ] {
        put(&data.join(ASIDE).join(name), was.as_bytes())?;
        if let Some(new) = new {
            put(&data.join(name), new.as_bytes())?;
        }
    }
    fs::set_permissions(
        data.join(ASIDE).join("profiles/1"),
        fs::Permissions::from_mode(0o750),
    )?;
    symlink("a.json", data.join(ASIDE).join("profiles/1/link"))?;
    put(&data.join("sanguity.db-shm"), b"the restore's")?;
    put(&data.join("other.txt"), b"never moved")?;
    note(&data, &note_of(&ALL, &ALL, ", \"watch\": null"))?;
    Ok(data)
}

fn todays_made_up(data: &Path) -> Made<Tree> {
    let mut found = tree(&data.join(ASIDE))?;
    let kept = tree(data)?.into_iter();
    found.extend(kept.filter(|(name, _)| name == "other.txt"));
    Ok(found)
}

#[test]
fn every_stop_of_0_4_2_is_put_back() -> Done {
    let mut same: Option<Tree> = None;
    for which in (0..10).filter(|&which| which != DONE) {
        let data = stop("python_stops", &which.to_string())?.join("data");
        let today = todays(&data)?;
        // each was left from one folder
        assert_eq!(*same.get_or_insert_with(|| today.clone()), today, "{which}");
        let said = unfinished(&Folder::new(&data));
        assert!(matches!(said, Unfinished::PutBack(_)));
        assert!(back(&data)?);
        assert_eq!(tree(&data)?, today, "{which}");
        assert!(!back(&data)?);
        assert_eq!(gate::note(&data), Ok(false));
    }
    let data = stop("python_stops", "phone")?.join("data");
    let today = todays(&data)?;
    assert!(today.contains_key("watch/profiles/1"));
    assert!(back(&data)?);
    assert_eq!(tree(&data)?, today);
    Ok(())
}

#[test]
fn a_restore_0_4_2_had_finished_is_only_tidied() -> Done {
    let data = stop("python_done", &DONE.to_string())?.join("data");
    let mut whole = tree(&data)?;
    whole.remove(NOTE);
    let folder = Folder::new(&data);
    assert!(matches!(unfinished(&folder), Unfinished::None));
    assert!(data.join(NOTE).exists());
    let lock = lock::take(&data).map_err(StoreError::from)?;
    assert!(matches!(
        tidy_locked(&lock, &folder, None)?.said,
        Unfinished::None
    ));
    assert!(!put_back(&lock, &folder)?.was);
    // what it replaced stays, and is named
    assert_eq!(tree(&data)?, whole);
    assert_eq!(kept(&folder)?, [ASIDE]);
    Ok(())
}

#[test]
fn the_notes_text_is_0_4_2s_to_the_byte() -> Done {
    for which in ["0", "2", "4", "5", "phone"] {
        let data = stop("python_text", which)?.join("data");
        let text = fs::read_to_string(data.join(NOTE))?;
        let read = Journal::parse(&text).ok_or("not a note")?;
        fs::remove_file(data.join(NOTE))?;
        read.write(&Held::open(&data)?)?;
        assert_eq!(fs::read_to_string(data.join(NOTE))?, text, "{which}");
        let mode = fs::metadata(data.join(NOTE))?.permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
        // and made anew, as a restore writes it once today's database is moved (`the_notes_are_0_4_2s_step_by_step`)
        let backup = read.text("backup").ok_or("no backup")?;
        let mut made = Journal::new(backup, read.aside(), &read.existed(), read.text("watch"));
        read.moved().iter().for_each(|name| made.add_moved(name));
        if read.done() {
            made.set_done();
        }
        made.write(&Held::open(&data)?)?;
        assert_eq!(fs::read_to_string(data.join(NOTE))?, text, "{which}");
    }
    // letters outside ASCII are written as Python writes them
    let data = empty("note_letters")?;
    Journal::new("\u{e9}\u{1f600}", ASIDE, &[], None).write(&Held::open(&data)?)?;
    let text = fs::read_to_string(data.join(NOTE))?;
    let start = "{\"backup\": \"\\u00e9\\ud83d\\ude00\", ";
    assert!(text.starts_with(start), "{text}");
    Ok(())
}

/// What a restore was that is put back while it is stopped at each step
#[derive(Clone, Copy, PartialEq)]
enum Was {
    /// Ours, on one file system
    Renamed,
    /// Its folders have to be copied back
    Copied,
    /// 0.4.2's, stopped after it had moved `profiles` to another file system and before it noted that
    MovedUnnoted,
    /// 0.4.2's, which had handed the receiver its data
    Staged,
}

#[test]
fn stopped_while_putting_back_then_put_back() -> Done {
    let run = |root: &Path| -> Result<bool, RestoreError> {
        CROSSES.set(root.join("crosses").exists());
        let data = root.join("data");
        let lock = lock::take(&data).map_err(StoreError::from)?;
        // where there is none, that is no failure
        let keys = root.join("keys");
        Ok(put_back_with(&lock, &Folder::new(&data), Some(&keys))?.was)
    };
    if let Some(root) = to_be_stopped()? {
        run(&root)?;
        return Ok(());
    }
    let mut seen = Vec::new();
    for (case, was) in [Was::Renamed, Was::Copied, Was::MovedUnnoted, Was::Staged]
        .into_iter()
        .enumerate()
    {
        let data = made_up(&format!("back_stopped_{case}"))?;
        let root = data.parent().ok_or("no root")?;
        let today = todays_made_up(&data)?;
        if [Was::Copied, Was::MovedUnnoted].contains(&was) {
            put(&root.join("crosses"), b"")?;
        }
        if was == Was::MovedUnnoted {
            fs::remove_dir_all(data.join("profiles"))?;
            note(&data, &note_of(&ALL, &ALL[..2], ""))?;
        }
        if was == Was::Staged {
            receivers(root, "restore")?;
            note(&data, &note_of(&ALL, &ALL, ", \"staged\": true"))?;
        }
        let steps = stopped_at_each(
            "restore::journal::tests::stopped_while_putting_back_then_put_back",
            root,
            run,
            |root, step| {
                let data = root.join("data");
                if step == "back_set_aside" {
                    // no longer by its name: a stop while it is deleted leaves half of it
                    let aside = fs::read_dir(data.join(ASIDE))?.collect::<Result<Vec<_>, _>>()?;
                    let names = aside.iter().map(|entry| entry.file_name());
                    let mut names = names.filter_map(|name| name.into_string().ok());
                    assert!(names.any(|name| name.starts_with(".checking-")));
                }
                // the note goes last: nothing starts on a part of the folder, and once all is back it is tidying alone
                if tree(&data)? != today {
                    // the folder beside goes only once nothing is in it
                    let want = match data.join(ASIDE).exists() {
                        true => Err(Refusal::RestoreUnderWay),
                        false => Ok(true),
                    };
                    assert_eq!(gate::note(&data), want, "{step}");
                }
                run(root)?;
                assert_eq!(tree(&data)?, today);
                if was == Was::Staged {
                    let earlier = fs::read(root.join("keys/restore/restore.json"))?;
                    assert_eq!(earlier, b"earlier");
                }
                Ok(())
            },
        );
        CROSSES.set(false);
        seen.extend(steps?);
    }
    let steps = crate::restore::STEPS.iter();
    for step in steps.filter(|step| step.starts_with("back_")) {
        assert!(seen.iter().any(|seen| seen == step), "{step}");
    }
    Ok(())
}

#[test]
fn a_folder_aside_that_is_a_link_is_not_gone() -> Done {
    // moved to a larger disk, with a link left, while today's database is back already
    let data = made_up("aside_linked")?;
    fs::rename(data.join(ASIDE), data.join("moved"))?;
    symlink("moved", data.join(ASIDE))?;
    let left = tree(&data)?;
    let folder = Folder::new(&data);
    assert!(matches!(unfinished(&folder), Unfinished::PutBack(_)));
    assert!(matches!(back(&data), Err(RestoreError::AsideGone(_))));
    {
        let lock = lock::take(&data).map_err(StoreError::from)?;
        assert!(matches!(
            tidy_locked(&lock, &folder, None)?.said,
            Unfinished::PutBack(_)
        ));
    }
    assert_eq!(tree(&data)?, left);
    // the folder itself put in its place, it goes back
    fs::remove_file(data.join(ASIDE))?;
    fs::rename(data.join("moved"), data.join(ASIDE))?;
    assert!(back(&data)?);
    Ok(())
}

#[test]
fn a_command_that_wrote_before_anything_moved_keeps_its_rows() -> Done {
    // the database had no `-wal` as the note was written, and has one with rows by now
    let data = made_up("wal_since")?;
    fs::remove_dir_all(&data)?;
    fs::create_dir_all(data.join(ASIDE))?;
    for name in ["sanguity.db", "sanguity.db-wal", "sanguity.db-shm"] {
        put(&data.join(name), b"today's")?;
    }
    let today = tree(&data)?;
    note(&data, &note_of(&["sanguity.db", "profiles"], &[], ""))?;
    assert!(back(&data)?);
    let mut today = today;
    today.remove(ASIDE);
    assert_eq!(tree(&data)?, today);
    Ok(())
}

#[test]
fn what_a_stop_before_the_note_left_is_tidied() -> Done {
    let data = empty("before_note")?;
    let old = |second: u32, name: &str| format!("before-restore-20261115-12000{second}{name}");
    let left = |second: u32, name: &str| format!("watch-restored-20261115-12000{second}{name}");
    let stays = [
        // something of today's beside it, and one whose restore is long over
        old(1, "/profiles/1/a.json"),
        old(2, "/sanguity.db"),
        left(1, "/restore.json"),
        left(1, "/profiles/1/watch.db"),
        "sanguity.db".to_owned(),
        // no names a restore gives
        "before-restore-mine/.restoring.db".to_owned(),
        "watch-restored-mine/watch.db".to_owned(),
    ];
    let goes = [
        old(0, "/.restoring.db"),
        old(1, "/.restoring.db"),
        old(1, "/.restoring.db-wal"),
        left(0, "/profiles/1/watch.db"),
    ];
    for name in stays.iter().chain(&goes) {
        put(&data.join(name), b"made up")?;
    }
    let folder = Folder::new(&data);
    let lock = lock::take(&data).map_err(StoreError::from)?;
    // nothing while a note says one is under way, whatever it is
    note(&data, "{")?;
    let before = tree(&data)?;
    let _done = tidy_locked(&lock, &folder, None)?;
    assert_eq!(tree(&data)?, before);
    fs::remove_file(data.join(NOTE))?;
    assert!(matches!(
        tidy_locked(&lock, &folder, None)?.said,
        Unfinished::None
    ));
    for name in &stays {
        assert!(data.join(name).exists(), "{name}");
    }
    for name in &goes {
        assert!(!data.join(name).exists(), "{name}");
    }
    assert!(!data.join(old(0, "")).exists() && !data.join(left(0, "")).exists());
    Ok(())
}

#[test]
fn a_name_in_both_places_is_refused_and_neither_touched() -> Done {
    for (which, moved, more) in [
        // its move wasn't noted
        ("moving", &ALL[..2], ""),
        // it was being moved back
        ("putting", &ALL[..], ", \"putting\": \"profiles\""),
    ] {
        let data = made_up(&format!("split_{which}"))?;
        // the setup build is only beside: it isn't one of them
        note(&data, &note_of(&ALL, moved, more))?;
        let before = tree(&data)?;
        assert_eq!(back(&data), Err(RestoreError::Split(vec!["profiles"])));
        assert_eq!(tree(&data)?, before);
        // once a person has kept the whole one it goes on
        fs::remove_dir_all(data.join("profiles"))?;
        assert!(back(&data)?);
        assert_eq!(fs::read(data.join("profiles/1/a.json"))?, b"today's");
    }
    Ok(())
}

#[test]
fn an_empty_folder_made_again_is_not_a_second_one() -> Done {
    let data = made_up("bare")?;
    let today = todays_made_up(&data)?;
    note(&data, &note_of(&ALL, &ALL[..3], ""))?;
    fs::create_dir_all(data.join("build/inner"))?;
    assert!(back(&data)?);
    assert_eq!(tree(&data)?, today);
    // a link in it is something
    let data = made_up("bare_link")?;
    note(&data, &note_of(&ALL, &ALL[..3], ""))?;
    fs::create_dir_all(data.join("build"))?;
    symlink("nowhere", data.join("build/link"))?;
    assert_eq!(back(&data), Err(RestoreError::Split(vec!["build"])));
    Ok(())
}

#[test]
fn an_unreadable_note_changes_nothing() -> Done {
    let good = note_of(&["profiles"], &["profiles"], "");
    let mut texts: Vec<Vec<u8>> = [
        "",
        "{",
        "[]",
        "{}",
        &good.replace(ASIDE, ".."),
        &good.replace(ASIDE, "before-restore-20261115-120000/.."),
        &good.replace("\"moved\": [\"profiles\"]", "\"moved\": [\"app.lock\"]"),
        &good.replace("\"existed\": [\"profiles\"]", "\"existed\": \"profiles\""),
        // whether it is done can't be told
        &good.replace('}', ", \"done\": 1}"),
        &good.replace('}', ", \"done\": \"no\"}"),
    ]
    .iter()
    .map(|text| text.as_bytes().to_vec())
    .collect();
    texts.push(b"\xff\xfe".to_vec());
    texts.push(
        good.replace('}', &format!("{}}}", " ".repeat(1 << 16)))
            .into_bytes(),
    );
    let data = made_up("unreadable")?;
    let told = |data: &Path| -> Done {
        let before = tree(data)?;
        let folder = Folder::new(data);
        assert!(matches!(unfinished(&folder), Unfinished::Unreadable));
        assert_eq!(back(data), Err(RestoreError::Unreadable));
        assert_eq!(gate::note(data), Err(Refusal::RestoreUnderWay));
        assert_eq!(kept(&folder)?, Vec::<String>::new());
        assert_eq!(tree(data)?, before);
        Ok(())
    };
    for text in texts {
        fs::write(data.join(NOTE), &text)?;
        told(&data)?;
    }
    // a link and a folder are no note either
    fs::rename(data.join(NOTE), data.join("elsewhere"))?;
    fs::write(data.join("elsewhere"), &good)?;
    symlink("elsewhere", data.join(NOTE))?;
    told(&data)?;
    fs::remove_file(data.join(NOTE))?;
    fs::create_dir(data.join(NOTE))?;
    told(&data)
}

#[test]
fn a_restore_whose_folder_is_gone() -> Done {
    // today's database is in place: it was put back by hand
    let data = made_up("aside_gone")?;
    fs::remove_dir_all(data.join(ASIDE))?;
    let mut left = tree(&data)?;
    assert!(matches!(unfinished(&Folder::new(&data)), Unfinished::None));
    assert!(!back(&data)?);
    left.remove(NOTE);
    assert_eq!(tree(&data)?, left);
    // it is not
    let data = made_up("aside_lost")?;
    fs::remove_dir_all(data.join(ASIDE))?;
    fs::remove_file(data.join("sanguity.db"))?;
    let left = tree(&data)?;
    let said = unfinished(&Folder::new(&data));
    assert!(matches!(said, Unfinished::PutBack(_)));
    let gone = vec!["sanguity.db", "sanguity.db-wal", "build"];
    assert_eq!(back(&data), Err(RestoreError::AsideGone(gone)));
    assert_eq!(tree(&data)?, left);
    // a link in its place is not it
    let data = made_up("aside_link")?;
    fs::rename(data.join(ASIDE), data.join("moved"))?;
    symlink("moved", data.join(ASIDE))?;
    fs::remove_file(data.join("sanguity.db"))?;
    let left = tree(&data)?;
    assert!(matches!(back(&data), Err(RestoreError::AsideGone(_))));
    assert_eq!(tree(&data)?, left);
    Ok(())
}

#[test]
fn what_of_todays_is_nowhere_is_said_and_the_rest_put_back() -> Done {
    let put_back = |data: &Path| -> Made<Result<PutBack, RestoreError>> {
        let lock = lock::take(data).map_err(StoreError::from)?;
        Ok(put_back(&lock, &Folder::new(data)))
    };
    // deleted to make room, say
    let data = made_up("missing_build")?;
    fs::remove_dir_all(data.join(ASIDE).join("build"))?;
    fs::remove_file(data.join(ASIDE).join("sanguity.db-wal"))?;
    let today = todays_made_up(&data)?;
    let done = put_back(&data)??;
    assert!(done.was && done.stayed.is_empty());
    assert_eq!(done.missing, ["sanguity.db-wal", "build"]);
    assert_eq!(tree(&data)?, today);
    // what SQLite makes anew is no loss
    let data = made_up("missing_shm")?;
    let all = ["sanguity.db", "sanguity.db-shm", "profiles"];
    note(&data, &note_of(&all, &all, ""))?;
    fs::remove_file(data.join("sanguity.db-shm"))?;
    assert!(put_back(&data)??.missing.is_empty());
    // without these it isn't today's data
    for name in ["sanguity.db", "profiles"] {
        let data = made_up("missing_much")?;
        for folder in [&data, &data.join(ASIDE)] {
            let of = Held::open(folder)?;
            of.clear(name)?;
            of.clear("build")?;
        }
        let left = tree(&data)?;
        let gone = Err(RestoreError::AsideGone(vec![name, "build"]));
        assert_eq!(put_back(&data)?, gone);
        assert_eq!(tree(&data)?, left);
        assert_eq!(gate::note(&data), Err(Refusal::RestoreUnderWay));
    }
    Ok(())
}

#[test]
fn what_cant_be_tidied_is_passed_over_and_said() -> Done {
    let data = empty("untidied")?;
    let name = |kind: &str, second: u32| format!("{kind}-20261115-12000{second}");
    let (old, left) = ("before-restore", "watch-restored");
    // ones that can't be opened, and ones with a folder in them that can't be emptied
    let stays = [
        name(old, 1),
        name(old, 2),
        name(left, 1),
        name(left, 2),
        format!("{NOTE}.tmp"),
    ];
    let shut = [
        name(old, 1),
        name(old, 2) + "/.restoring.db",
        name(left, 1),
        name(left, 2) + "/profiles",
        format!("{NOTE}.tmp/profiles"),
    ];
    let goes = [name(old, 0), name(old, 3), name(left, 0), name(left, 3)];
    for name in &goes {
        put(&data.join(name).join(".restoring.db"), b"made up")?;
    }
    for name in &shut {
        put(&data.join(name).join("made-up"), b"made up")?;
    }
    let mode = |mode| -> Done {
        for name in &shut {
            fs::set_permissions(data.join(name), fs::Permissions::from_mode(mode))?;
        }
        Ok(())
    };
    mode(0o000)?;
    let folder = Folder::new(&data);
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let tidied = tidy_locked(&lock, &folder, None);
    let back = put_back(&lock, &folder);
    let named = kept(&folder);
    mode(0o700)?;
    let (tidied, back) = (tidied?, back?);
    assert!(matches!(tidied.said, Unfinished::None));
    let mut stayed = tidied.stayed;
    stayed.sort();
    let mut wanted = stays.clone();
    wanted.sort();
    assert_eq!(stayed, wanted);
    assert!(!back.was && back.stayed.len() == stays.len());
    for name in &goes {
        assert!(!data.join(name).exists(), "{name}");
    }
    // the folders of restores are named to a person too
    assert_eq!(named?.len(), 4);
    // a folder by the note's own name is cleared where it can be
    let _done = tidy_locked(&lock, &folder, None)?;
    assert!(!data.join(format!("{NOTE}.tmp")).exists());
    Ok(())
}

#[test]
fn a_new_machine_is_empty_again() -> Done {
    let data = empty("back_new")?;
    fs::create_dir(data.join(ASIDE))?;
    for name in REPLACES {
        put(&data.join(name).join("1/a"), b"the backup's")?;
    }
    note(&data, &note_of(&[], &[], ", \"watch\": null"))?;
    let Unfinished::PutBack(said) = unfinished(&Folder::new(&data)) else {
        return Err("no restore".into());
    };
    assert!(!said.had_data());
    assert_eq!(said.aside(), ASIDE);
    let backup = said.backup();
    assert_eq!(backup.as_ref().map(|name| name.as_str()), Some("b"));
    assert!(back(&data)?);
    assert_eq!(tree(&data)?, Tree::new());
    Ok(())
}

#[test]
fn a_receivers_folder_that_isnt_there_is_none() -> Done {
    let data = made_up("no_receiver")?;
    let today = todays_made_up(&data)?;
    let nowhere = data.with_extension("nowhere");
    let folder = Folder::new(&data);
    let lock = lock::take(&data).map_err(StoreError::from)?;
    assert!(put_back_with(&lock, &folder, Some(&nowhere))?.was);
    assert!(matches!(
        tidy_locked(&lock, &folder, Some(&nowhere))?.said,
        Unfinished::None
    ));
    assert_eq!(tree(&data)?, today);
    assert!(!nowhere.exists());
    Ok(())
}

/// The receiver's folder as 0.4.2 left it: an earlier restore's data held, and this one's staged as `stage`
fn receivers(root: &Path, stage: &str) -> Made<PathBuf> {
    let keys = root.join("keys");
    put(&keys.join("restore.old/restore.json"), b"earlier")?;
    put(&keys.join(stage).join("restore.json"), b"this one")?;
    put(&keys.join("watch_keys.json"), b"never touched")?;
    Ok(keys)
}

#[test]
fn what_0_4_2_staged_for_the_receiver_is_taken_back() -> Done {
    for (stage, staged) in [
        ("restore", true),
        ("restore.part", true),
        ("restore.part", false),
    ] {
        let data = made_up("staged")?;
        let keys = receivers(data.parent().ok_or("no root")?, stage)?;
        note(
            &data,
            &note_of(&ALL, &ALL, &format!(", \"staged\": {staged}")),
        )?;
        let today = todays_made_up(&data)?;
        let folder = Folder::new(&data);
        let lock = lock::take(&data).map_err(StoreError::from)?;
        if staged {
            // it can't be without the receiver's folder, and nothing is half done
            let before = tree(&data)?;
            assert_eq!(put_back(&lock, &folder), Err(RestoreError::Staged));
            assert_eq!(tree(&data)?, before);
        }
        assert!(put_back_with(&lock, &folder, Some(&keys))?.was);
        assert_eq!(tree(&data)?, today);
        let left = tree(&keys)?;
        assert_eq!(
            left.keys().collect::<Vec<_>>(),
            ["restore", "restore/restore.json", "watch_keys.json"],
            "{stage}"
        );
        assert_eq!(fs::read(keys.join("restore/restore.json"))?, b"earlier");
    }
    // one that is done: the earlier one's goes, and what this one staged stays
    let data = made_up("staged_done")?;
    let keys = receivers(data.parent().ok_or("no root")?, "restore")?;
    note(
        &data,
        &note_of(&ALL, &ALL, ", \"staged\": true, \"done\": true"),
    )?;
    let lock = lock::take(&data).map_err(StoreError::from)?;
    let _done = tidy_locked(&lock, &Folder::new(&data), Some(&keys))?;
    assert!(!keys.join("restore.old").exists());
    assert_eq!(fs::read(keys.join("restore/restore.json"))?, b"this one");
    Ok(())
}

#[test]
fn an_earlier_restores_data_for_the_receiver_stays() -> Done {
    // not yet staged, or staged in part: what is there by its last name is the earlier restore's
    for (part, staged, old) in [
        (false, false, false),
        (true, true, false),
        (false, false, true),
    ] {
        let data = made_up("staged_earlier")?;
        let keys = data.parent().ok_or("no root")?.join("keys");
        put(&keys.join("restore/restore.json"), b"earlier")?;
        if part {
            put(&keys.join("restore.part/restore.json"), b"this one")?;
        }
        if old {
            put(&keys.join("restore.old/restore.json"), b"older")?;
        }
        let more = format!(", \"staged\": {staged}, \"watch\": \"watch-restored-mine\"");
        note(&data, &note_of(&ALL, &ALL, &more))?;
        fs::create_dir(data.join("watch-restored-mine"))?;
        let lock = lock::take(&data).map_err(StoreError::from)?;
        assert!(put_back_with(&lock, &Folder::new(&data), Some(&keys))?.was);
        assert_eq!(fs::read(keys.join("restore/restore.json"))?, b"earlier");
        assert!(!keys.join("restore.part").exists());
        assert_eq!(keys.join("restore.old").exists(), old);
        // no name a restore gives
        assert!(data.join("watch-restored-mine").exists());
    }
    Ok(())
}

#[test]
fn what_0_4_2_was_putting_back_is_copied_whole() -> Done {
    // the half in the data folder was removed by a person, as the refusal asks
    let data = made_up("putting_stale")?;
    let today = todays_made_up(&data)?;
    fs::remove_dir_all(data.join("profiles"))?;
    note(&data, &note_of(&ALL, &ALL, ", \"putting\": \"profiles\""))?;
    CROSSES.set(true);
    let shut = data.join(NOTE);
    let through = data.join(format!(".deleting-{ASIDE}"));
    let seen = std::rc::Rc::new(std::cell::RefCell::new(String::new()));
    let told = std::rc::Rc::clone(&seen);
    let look = move || {
        *told.borrow_mut() = fs::read_to_string(&shut)?;
        // all of it at once: a stop while it is copied leaves no half by its name
        assert!(!through.join("profiles").exists());
        Ok(())
    };
    let (got, looked) = at("back_named", 0, look, || back(&data));
    CROSSES.set(false);
    assert!(got? && looked);
    // stopped here, it isn't taken for two halves
    assert!(!seen.borrow().contains("putting"));
    assert_eq!(tree(&data)?, today);
    Ok(())
}

#[test]
fn a_move_between_file_systems_is_told_apart() -> Done {
    let to = empty("other_disk")?;
    let shared = Path::new("/dev/shm");
    let device = |path: &Path| fs::metadata(path).map(|meta| meta.dev());
    if !device(shared).is_ok_and(|other| device(&to).is_ok_and(|ours| ours != other)) {
        return Ok(());
    }
    let from = shared.join(format!("sanguity-store-test-{}", std::process::id()));
    fs::create_dir(&from)?;
    let tried = || -> Made<[Result<bool, std::io::ErrorKind>; 2]> {
        put(&from.join("profiles/1/a.json"), b"today's")?;
        put(&from.join("sanguity.db"), b"today's")?;
        let (from, to) = (Held::open(&from)?, Held::open(&to)?);
        Ok(["profiles", "sanguity.db"]
            .map(|name| renamed(&from, &to, name).map_err(|error| error.kind())))
    };
    let tried = tried();
    fs::remove_dir_all(&from)?;
    // the database's files are never copied by hand
    let crosses = std::io::ErrorKind::CrossesDevices;
    assert_eq!(tried?, [Ok(false), Err(crosses)]);
    Ok(())
}

#[test]
fn a_journal_of_the_restored_database_goes_with_it() -> Done {
    let journal = "sanguity.db-journal";
    let data = made_up("hot_theirs")?;
    let today = todays_made_up(&data)?;
    put(&data.join(journal), b"the restored database's")?;
    assert!(back(&data)?);
    assert_eq!(tree(&data)?, today);
    // with no database of the restore's there, it is today's own
    let data = made_up("hot_todays")?;
    fs::remove_file(data.join("sanguity.db"))?;
    put(&data.join(journal), b"today's")?;
    assert!(back(&data)?);
    assert_eq!(fs::read(data.join(journal))?, b"today's");
    Ok(())
}

#[test]
fn nothing_is_put_back_through_a_link() -> Done {
    let data = made_up("links")?;
    let root = data.parent().ok_or("no root")?;
    put(&root.join("other/1/a.json"), b"somebody else's")?;
    fs::remove_dir_all(data.join("profiles"))?;
    symlink("../other", data.join("profiles"))?;
    let today = todays_made_up(&data)?;
    assert!(back(&data)?);
    assert_eq!(tree(&data)?, today);
    let others = fs::read(root.join("other/1/a.json"))?;
    assert_eq!(others, b"somebody else's");
    Ok(())
}

#[test]
fn a_failure_while_putting_back_is_taken_up_again() -> Done {
    for nth in 0..4 {
        let data = made_up(&format!("back_fails_{nth}"))?;
        let today = todays_made_up(&data)?;
        let shut = data.clone();
        let close = move || {
            Ok(fs::set_permissions(
                &shut,
                fs::Permissions::from_mode(0o500),
            )?)
        };
        let (got, closed) = at("back_moved", nth, close, || back(&data));
        fs::set_permissions(&data, fs::Permissions::from_mode(0o755))?;
        assert!(closed);
        assert!(got.is_err());
        assert_eq!(gate::note(&data), Err(Refusal::RestoreUnderWay));
        assert!(back(&data)?);
        assert_eq!(tree(&data)?, today);
    }
    Ok(())
}

#[test]
fn another_folders_lock_is_refused() -> Done {
    let data = made_up("lock_mine")?;
    let other = empty("lock_other")?;
    let before = tree(&data)?;
    let lock = lock::take(&other).map_err(StoreError::from)?;
    let folder = Folder::new(&data);
    let busy = RestoreError::Store(StoreError::Refused(Refusal::Busy));
    assert_eq!(put_back(&lock, &folder), Err(busy.clone()));
    assert_eq!(tidy_locked(&lock, &folder, None).err(), Some(busy));
    assert_eq!(tree(&data)?, before);
    Ok(())
}

#[test]
fn what_restores_replaced_is_named_but_not_what_one_needs() -> Done {
    let data = made_up("kept")?;
    let older = [
        "before-restore-20260101-000000",
        "watch-restored-20260101-000000-1",
    ];
    for name in older {
        fs::create_dir(data.join(name))?;
    }
    for name in [
        "before-restore-2026",
        "before-restore-20260101-000000-2",
        "other",
    ] {
        fs::create_dir(data.join(name))?;
    }
    fs::write(data.join("before-restore-20260102-000000"), b"no folder")?;
    let left = "watch-restored-20261115-120000";
    fs::create_dir(data.join(left))?;
    note(
        &data,
        &note_of(&[], &[], &format!(", \"watch\": \"{left}\"")),
    )?;
    let folder = Folder::new(&data);
    assert_eq!(kept(&folder)?, older);
    note(&data, &note_of(&[], &[], ", \"done\": true"))?;
    assert_eq!(kept(&folder)?.len(), 4);
    Ok(())
}

#[test]
fn an_error_says_no_path_and_no_name() -> Result<(), Box<dyn Error>> {
    let data = empty("no_such")?.join("SECRET");
    let lock = lock::take(&empty("no_such_lock")?).map_err(StoreError::from)?;
    let error = put_back(&lock, &Folder::new(&data));
    let error = error.err().ok_or("no error")?;
    assert!(!format!("{error} {error:?}").contains("SECRET"));
    let note = Journal::new("SECRET", ASIDE, &[], None);
    let said = Unfinished::PutBack(note.clone());
    assert!(!format!("{note:?} {said:?}").contains("SECRET"));
    Ok(())
}
