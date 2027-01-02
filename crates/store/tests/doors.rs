//! The store's doors for what changes records: a copy to try a write on, the log's counts and lookups, the order of a
//! visit prep's items, numbers made ahead of their rows, the jobs to run and a row put back for an undo

mod kit;

use std::fs;

use kit::*;
use pycompat::json::{Int, Object, Value};
use rusqlite::types::Value as Cell;
use rusqlite::{Connection, params};
use store::activity::{self, Action, Older, Pruned};
use store::error::StoreError;
use store::rows::entries::{NewItem, VisitPrepItem, journal, visit_preps};
use store::rows::install::{job_queue, job_queue::Take, jobs, upload_numbers, uploads};
use store::rows::people::profiles;
use store::rows::{ProfileId, UserId};
use store::sealed::Kept;
use store::tx::{Read, Write};
use store::undo::{Table, TakeBack, put_back};

const ONE: ProfileId = ProfileId(1);
const TWO: ProfileId = ProfileId(2);
const U: UserId = UserId(1);
const V: UserId = UserId(2);
const DAY: i64 = 86_400;

fn kept(text: &str) -> Made<Kept> {
    Ok(Kept(parsed(text)?))
}

fn add_journal(w: &Write<'_>, body: &Kept) -> Result<i64, StoreError> {
    journal::insert(
        w,
        ONE,
        &journal::New {
            id: None,
            body,
            created_by: Some(1),
            created_name: "u",
            created: 1,
            changed_by: None,
            changed_name: None,
            changed: None,
        },
    )
}

fn journals(of: &Read<'_>) -> Result<usize, StoreError> {
    Ok(journal::of_profile(of, ONE)?.count())
}

#[test]
fn a_write_to_a_copy_never_reaches_the_folder() -> Done {
    let (data, store, db) = new_store("doors_copy")?;
    let body = kept("{\"what\":\"made up\"}")?;
    write(&store, |w| add_journal(w, &body))?;
    let file = data.join("profiles/2/photo");
    fs::create_dir_all(data.join("profiles/2"))?;
    fs::write(&file, "kept")?;

    let ran = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let heard = std::sync::Arc::clone(&ran);
    let mut copy = store.copied()?;
    let seen = copy.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            add_journal(w, &body)?;
            w.bump(ONE)?;
            w.remove_after(file.clone());
            w.after_commit(move || heard.store(true, std::sync::atomic::Ordering::SeqCst));
            profiles::delete(w, TWO)?;
            w.delete_profile_folder(TWO)?;
            assert!(file.exists(), "moved while the copy was written");
            journals(w)
        },
    )?;
    assert_eq!(seen, 2);
    assert!(file.exists());
    assert!(!ran.load(std::sync::atomic::Ordering::SeqCst));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 1);
    assert_eq!(
        count(&db, "SELECT records_rev FROM profiles WHERE id = 1")?,
        0
    );
    // thrown away: the copy is as it was made
    assert_eq!(copy.read(journals)?, 1);
    let again = copy.write(
        |_| Ok::<_, StoreError>(()),
        |w| {
            add_journal(w, &body)?;
            journals(w)
        },
    )?;
    assert_eq!(again, 2);

    let refused = copy.write(
        |read| {
            assert_eq!(journals(read)?, 1);
            Err(StoreError::ReadOnly)
        },
        |_| -> Result<(), StoreError> { Err(StoreError::Busy) },
    );
    assert_eq!(refused, Err(StoreError::ReadOnly));

    // a folder moved with its profile's row left in place, as the store refuses it
    let ok = |_: &Read<'_>| Ok::<_, StoreError>(());
    let kept_row = copy.write(ok, |w| w.delete_profile_folder(TWO));
    assert_eq!(kept_row, Err(StoreError::Constraint));
    assert!(file.exists());

    // whatever fails is undone, and the copy is tried on again
    let failed = copy.write(ok, |w| {
        add_journal(w, &body)?;
        Err::<(), _>(StoreError::ReadOnly)
    });
    assert_eq!(failed, Err(StoreError::ReadOnly));
    let panicked = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        copy.write(ok, |w| -> Result<(), StoreError> {
            add_journal(w, &body)?;
            panic!("made up")
        })
    }));
    assert!(panicked.is_err());
    assert_eq!(copy.read(journals)?, 1);
    let after = copy.write(ok, |w| {
        add_journal(w, &body)?;
        journals(w)
    })?;
    assert_eq!(after, 2);
    Ok(())
}

const ACTIONS: &str = "SELECT COUNT(*) FROM activity WHERE profile_id IS";

/// What a clean-up that keeps `days` removes at `now`, in a write that saves nothing
fn pruned(store: &store::open::Store, now: i64, days: u32) -> Made<Older> {
    let mut gone = Older::default();
    let ended = write(store, |w| {
        let counts = |w: &Write<'_>| -> Result<(usize, usize), StoreError> {
            let all =
                |profile| activity::for_profile(w, profile, U, &Default::default(), None, 500);
            let profiles = all(ONE)?.len() + all(TWO)?.len();
            Ok((profiles, activity::for_accounts(w, None, 500)?.len()))
        };
        let before = counts(w)?;
        w.meta_set("activity_pruned", None)?;
        assert_eq!(activity::prune(w, now, Some(days))?, Pruned::Done);
        let after = counts(w)?;
        gone = Older {
            profiles: i64::try_from(before.0 - after.0).unwrap_or(-1),
            install: i64::try_from(before.1 - after.1).unwrap_or(-1),
        };
        Err::<(), _>(StoreError::Busy)
    });
    assert_eq!(ended, Err(StoreError::Busy));
    Ok(gone)
}

fn agree(store: &store::open::Store, db: &Connection) -> Done {
    let (first, last): (i64, i64) =
        db.query_row("SELECT MIN(at), MAX(at) FROM activity", [], |row| {
            Ok((row.get(0)?, row.get(1)?))
        })?;
    let mut counted = 0;
    for days in [0, 1, 30, 3650] {
        let span = i64::from(days) * DAY;
        for now in [first + span, first + span + 1, last + span, last + span + 1] {
            let older = read(store, |r| activity::older_than(r, now, days))?;
            assert_eq!(older, pruned(store, now, days)?, "{days} days at {now}");
            counted += older.profiles + older.install;
        }
    }
    assert!(counted > 0);
    Ok(())
}

#[test]
fn older_than_counts_what_prune_would_remove() -> Done {
    // the recorded folder's table
    let (store, db) = recorded_store("doors_older_full")?;
    assert!(count(&db, &format!("{ACTIONS} NOT NULL"))? > 0);
    // the reader of the counts below is one account, which a private line of another's is hidden from
    db.execute("DELETE FROM activity WHERE item = 'private'", [])?;
    agree(&store, &db)?;

    // the lines 0.4.2 wrote, spread over days, the accounts' among them
    let (_, store, db) = new_store("doors_older_lines")?;
    let file = fs::read_to_string(manifest().join("tests/data/recorded/activity.json"))?;
    let Value::Object(file) = parsed(&file)? else {
        return Err("no object".into());
    };
    let Some(Value::Array(lines)) = file.get("rows") else {
        return Err("no rows".into());
    };
    for (n, line) in (0..).zip(lines) {
        let Value::Object(line) = line else {
            return Err("no row".into());
        };
        let profile = match line.get("profile_id") {
            Some(Value::Int(Int::Small(profile))) if n % 3 != 0 => Some(*profile),
            _ => None,
        };
        db.execute(
            "INSERT INTO activity(at, profile_id, actor, action) VALUES(?1, ?2, 'u', 'view')",
            params![1_000_000 + n * DAY / 2, profile],
        )?;
    }
    assert!(count(&db, &format!("{ACTIONS} NULL"))? > 0);
    agree(&store, &db)
}

/// A line as another program leaves it, numbered in the order made
fn line(db: &Connection, at: i64, profile: Option<i64>, action: &str, item: Option<&str>) -> Done {
    db.execute(
        "INSERT INTO activity(at, profile_id, actor, action, item) VALUES(?1, ?2, 'u', ?3, ?4)",
        params![at, profile, action, item],
    )?;
    Ok(())
}

#[test]
fn the_latest_line_of_an_action_is_the_newest_anyones() -> Done {
    let (_, store, db) = new_store("doors_latest")?;
    let latest = |action: Action| read(&store, |r| activity::latest(r, &action));
    assert!(latest(Action::RecordsRekey)?.is_none());
    line(&db, 5, None, "records.rekey", None)?;
    line(&db, 1, Some(2), "records.rekey", None)?;
    line(&db, 9, None, "records.copies", None)?;
    let found = latest(Action::RecordsRekey)?.ok_or("none")?;
    assert_eq!((found.id, found.at), (2, 1));
    line(&db, 1, Some(1), "prep", Some("shared"))?;
    line(&db, 1, Some(1), "prep", Some("private"))?;
    assert_eq!(latest(Action::Prep)?.ok_or("none")?.id, 4);
    db.execute(
        "INSERT INTO activity(at, profile_id, actor, action, item)
             VALUES(1, 1, 'u', 'prep', CAST('private' AS BLOB))",
        [],
    )?;
    assert_eq!(latest(Action::Prep)?.ok_or("none")?.id, 4);
    Ok(())
}

#[test]
fn outside_lines_are_every_profile_s_and_the_install_s_newest_first() -> Done {
    let (_, store, db) = new_store("doors_outside")?;
    let outside = |since, until| -> Made<Vec<i64>> {
        let found = read(&store, |r| activity::outside_lines(r, since, until))?;
        Ok(found.iter().map(|one| one.id).collect())
    };
    assert!(outside(None, None)?.is_empty());
    line(&db, 10, Some(1), "outside", None)?;
    line(&db, 20, None, "outside", None)?;
    line(&db, 30, Some(2), "outside", None)?;
    line(&db, 30, Some(2), "outside.cleared", None)?;
    line(&db, 30, None, "view", None)?;
    assert_eq!(outside(None, None)?, [3, 2, 1]);
    assert_eq!(outside(Some(20), None)?, [3, 2]);
    assert_eq!(outside(None, Some(20))?, [2, 1]);
    assert_eq!(outside(Some(20), Some(20))?, [2]);
    // by their numbers, whatever their times say, each with whose it is
    line(&db, 1, Some(1), "outside", None)?;
    assert_eq!(outside(None, None)?, [6, 3, 2, 1]);
    let found = read(&store, |r| activity::outside_lines(r, None, None))?;
    let whose: Vec<_> = found.iter().map(|one| one.profile).collect();
    assert_eq!(whose, [Some(ONE), Some(TWO), None, Some(ONE)]);
    db.execute("DELETE FROM activity WHERE id = 6", [])?;
    db.execute_batch(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000)
             INSERT INTO activity(at, actor, action) SELECT 40, 'u', 'outside' FROM n;",
    )?;
    let found = outside(None, None)?;
    assert_eq!(found.len(), 5000);
    assert_eq!((found.first(), found.last()), (Some(&5005), Some(&6)));
    Ok(())
}

fn item(
    w: &Write<'_>,
    prep: Option<i64>,
    writer: UserId,
    private: bool,
) -> Result<i64, StoreError> {
    let body = Kept(Value::Str("a line".to_owned()));
    let new = NewItem {
        prep_id: prep,
        private,
        body: &body,
        created_by: Some(writer.0),
        created_name: if writer == U { "u" } else { "v" },
        created: 7,
        changed_by: None,
        changed_name: None,
        changed: None,
    };
    VisitPrepItem::visible_to(writer).insert(w, ONE, &new)
}

/// Every item of a prep in the order of their places, whoever sees it
fn order(db: &Connection, prep: Option<i64>) -> Made<Vec<i64>> {
    let mut statement =
        db.prepare("SELECT id FROM visit_prep_items WHERE prep_id IS ?1 ORDER BY position, id")?;
    let found = statement.query_map([prep], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

fn place(
    store: &store::open::Store,
    reader: UserId,
    prep: Option<i64>,
    id: i64,
    index: i64,
) -> Result<Option<bool>, StoreError> {
    write(store, |w| {
        VisitPrepItem::visible_to(reader).place(w, ONE, prep, id, index)
    })
}

#[test]
fn place_moves_the_ones_between() -> Done {
    let (_, store, db) = new_store("doors_place")?;
    write(&store, |w| {
        (0..5).try_for_each(|_| item(w, None, U, false).map(drop))
    })?;
    assert_eq!(place(&store, U, None, 5, 0)?, Some(true));
    assert_eq!(order(&db, None)?, [5, 1, 2, 3, 4]);
    assert_eq!(place(&store, U, None, 5, 0)?, Some(false));
    assert_eq!(place(&store, U, None, 5, -3)?, Some(false));
    assert_eq!(place(&store, U, None, 5, 2)?, Some(true));
    assert_eq!(order(&db, None)?, [1, 2, 5, 3, 4]);
    assert_eq!(place(&store, U, None, 1, i64::MAX)?, Some(true));
    assert_eq!(order(&db, None)?, [2, 5, 3, 4, 1]);
    assert_eq!(count(&db, "SELECT MAX(position) FROM visit_prep_items")?, 4);
    // not in that prep, not there, and another profile's
    assert_eq!(place(&store, U, Some(1), 1, 0)?, None);
    assert_eq!(place(&store, U, None, 99, 0)?, None);
    let other = write(&store, |w| {
        VisitPrepItem::visible_to(U).place(w, TWO, None, 1, 0)
    })?;
    assert_eq!(other, None);
    assert_eq!(order(&db, None)?, [2, 5, 3, 4, 1]);
    Ok(())
}

#[test]
fn another_s_private_item_isn_t_counted_or_moved() -> Done {
    let (_, store, db) = new_store("doors_place_private")?;
    write(&store, |w| {
        item(w, None, U, false)?;
        item(w, None, V, true)?;
        item(w, None, U, false)?;
        item(w, None, U, false)?;
        item(w, None, V, true)
    })?;
    // the second of what `U` sees: before 3, after the private one that stays after 1
    assert_eq!(place(&store, U, None, 4, 1)?, Some(true));
    assert_eq!(order(&db, None)?, [1, 2, 4, 3, 5]);
    // where it already is among what `U` sees, with another's private item between it and the one before: nothing moves
    for (id, index) in [(3, 2), (3, 9), (4, 1), (1, 0), (1, -1)] {
        assert_eq!(place(&store, U, None, id, index)?, Some(false));
    }
    assert_eq!(order(&db, None)?, [1, 2, 4, 3, 5]);
    // last of what `U` sees: before the private one that ends the list
    assert_eq!(place(&store, U, None, 1, 9)?, Some(true));
    assert_eq!(order(&db, None)?, [2, 4, 3, 1, 5]);
    assert_eq!(place(&store, U, None, 2, 0)?, None);
    assert_eq!(order(&db, None)?, [2, 4, 3, 1, 5]);
    // with nothing else the reader sees, it goes to the end
    let alone = write(&store, |w| {
        VisitPrepItem::visible_to(U).delete(w, ONE, 1)?;
        VisitPrepItem::visible_to(U).delete(w, ONE, 3)?;
        VisitPrepItem::visible_to(U).place(w, ONE, None, 4, 0)
    })?;
    assert_eq!(alone, Some(false));
    assert_eq!(order(&db, None)?, [2, 4, 5]);
    Ok(())
}

/// Every column of another profile's items
fn theirs(db: &Connection) -> Made<Vec<String>> {
    let mut statement = db.prepare(
        "SELECT quote(id) || quote(prep_id) || quote(private_to) || quote(position) || quote(body)
             || quote(created_by) || quote(created) || quote(changed)
             FROM visit_prep_items WHERE profile_id = 2 ORDER BY id",
    )?;
    let found = statement.query_map([], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

#[test]
fn another_profile_s_items_are_neither_counted_nor_numbered() -> Done {
    let (_, store, db) = new_store("doors_place_profiles")?;
    write(&store, |w| {
        item(w, None, U, false)?;
        item(w, None, U, true)?;
        item(w, None, U, false)
    })?;
    for position in [1, 7, 7] {
        db.execute(
            "INSERT INTO visit_prep_items(profile_id, private_to, position, body, created_by, created_name, created)
                 VALUES(2, 1, ?1, 'theirs', 1, 'u', 0)",
            [position],
        )?;
    }
    let before = theirs(&db)?;
    let positions = || -> Made<Vec<i64>> {
        let mut statement = db.prepare(
            "SELECT position FROM visit_prep_items WHERE profile_id = 1 ORDER BY position",
        )?;
        let found = statement.query_map([], |row| row.get(0))?;
        Ok(found.collect::<Result<_, _>>()?)
    };
    assert_eq!(place(&store, U, None, 3, 0)?, Some(true));
    assert_eq!(positions()?, [0, 1, 2]);
    let lines = [kept("\"first\"")?, kept("\"second\"")?];
    assert_eq!(unfold(&store, U, 2, &lines)?, Some(vec![2, 7]));
    assert_eq!(positions()?, [0, 1, 2, 3]);
    assert_eq!(theirs(&db)?, before);
    Ok(())
}

#[test]
fn a_draft_unfolds_once_and_only_a_draft() -> Done {
    let (_, store, db) = new_store("doors_unfold_once")?;
    write(&store, |w| item(w, None, U, true))?;
    let lines = [kept("{\"text\":\"first\"}")?];
    assert_eq!(unfold(&store, U, 1, &lines)?, Some(vec![1]));
    // its body is no text by now, as any item's
    assert_eq!(unfold(&store, U, 1, &lines)?, None);
    assert_eq!(unfold(&store, U, 1, &[])?, None);
    set(
        &db,
        "visit_prep_items",
        "body",
        1,
        Cell::Text("spoiled".to_owned()),
    )?;
    assert_eq!(unfold(&store, U, 1, &[])?, None);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM visit_prep_items")?, 1);
    Ok(())
}

#[test]
fn a_draft_s_place_and_writer_are_the_new_items() -> Done {
    let (_, store, db) = new_store("doors_unfold_moved")?;
    write(&store, |w| {
        item(w, None, U, false)?;
        item(w, None, U, true)
    })?;
    // as a schema step left a moved draft: first of its prep, its writer's account gone from the row
    db.execute(
        "UPDATE visit_prep_items SET position = -1, created_by = NULL WHERE id = 2",
        [],
    )?;
    let lines = [kept("\"first\"")?, kept("\"second\"")?];
    assert_eq!(unfold(&store, U, 2, &lines)?, Some(vec![2, 3]));
    assert_eq!(order(&db, None)?, [2, 3, 1]);
    assert_eq!(
        count(
            &db,
            "SELECT COUNT(*) FROM visit_prep_items WHERE id IN (2, 3) AND created_by IS NULL AND private_to = 1"
        )?,
        2
    );
    Ok(())
}

fn unfold(
    store: &store::open::Store,
    reader: UserId,
    draft: i64,
    lines: &[Kept],
) -> Result<Option<Vec<i64>>, StoreError> {
    write(store, |w| {
        VisitPrepItem::visible_to(reader).unfold(w, ONE, draft, lines)
    })
}

#[test]
fn a_draft_s_lines_follow_each_other_as_its_writer_s() -> Done {
    let (_, store, db) = new_store("doors_unfold")?;
    write(&store, |w| {
        item(w, None, U, false)?;
        item(w, None, U, true)?;
        item(w, None, V, true)?;
        item(w, None, U, false)
    })?;
    let lines = [kept("\"first\"")?, kept("\"second\"")?, kept("\"third\"")?];
    // not the reader's own private item of the general prep: another's, a shared one, none
    for (reader, draft) in [(V, 2), (U, 1), (U, 3), (U, 99)] {
        assert_eq!(unfold(&store, reader, draft, &lines)?, None);
    }
    assert_eq!(count(&db, "SELECT COUNT(*) FROM visit_prep_items")?, 4);

    assert_eq!(unfold(&store, U, 2, &lines)?, Some(vec![2, 5, 6]));
    assert_eq!(order(&db, None)?, [1, 2, 5, 6, 3, 4]);
    assert_eq!(count(&db, "SELECT MAX(position) FROM visit_prep_items")?, 5);
    assert_eq!(
        count(
            &db,
            "SELECT COUNT(*) FROM visit_prep_items WHERE id IN (2, 5, 6) AND private_to = 1
                 AND created_by = 1 AND created_name = 'u' AND created = 7 AND changed IS NULL
                 AND changed_by IS NULL AND prep_id IS NULL"
        )?,
        3
    );
    for (id, text) in [(2, "\"first\""), (5, "\"second\""), (6, "\"third\"")] {
        assert_eq!(opened(&db, "visit_prep_items", "body", id)?, text);
    }

    assert_eq!(unfold(&store, U, 6, &[])?, Some(Vec::new()));
    assert_eq!(order(&db, None)?, [1, 2, 5, 3, 4]);
    Ok(())
}

#[test]
fn a_draft_of_a_visit_s_prep_is_none() -> Done {
    let (_, store, db) = new_store("doors_unfold_prep")?;
    let body = kept("{}")?;
    write(&store, |w| {
        let prep = visit_preps::insert(
            w,
            ONE,
            &visit_preps::New {
                id: None,
                body: &body,
                created_by: Some(1),
                created_name: "u",
                created: 1,
                changed_by: None,
                changed_name: None,
                changed: None,
            },
        )?;
        item(w, Some(prep), U, true)
    })?;
    assert_eq!(unfold(&store, U, 1, std::slice::from_ref(&body))?, None);
    assert_eq!(opened(&db, "visit_prep_items", "body", 1)?, "\"a line\"");
    Ok(())
}

fn number(store: &store::open::Store) -> Result<i64, StoreError> {
    write(store, upload_numbers::number_ahead)
}

fn upload(w: &Write<'_>, id: Option<i64>) -> Result<i64, StoreError> {
    uploads::insert(
        w,
        ONE,
        &uploads::New {
            id,
            created: 1,
            created_by: None,
            state: "ready",
            files: 0,
            bytes: 0,
            manifest: None,
            put_back: 0,
        },
    )
}

#[test]
fn numbers_are_never_given_twice() -> Done {
    let (_, store, db) = new_store("doors_numbers")?;
    assert_eq!(number(&store)?, 1);
    assert_eq!(number(&store)?, 2);
    assert_eq!(write(&store, |w| upload(w, None))?, 3);
    assert_eq!(number(&store)?, 4);
    assert_eq!(write(&store, |w| upload(w, Some(4)))?, 4);
    assert_eq!(write(&store, |w| upload(w, None))?, 5);
    db.execute("DELETE FROM uploads", [])?;
    assert_eq!(number(&store)?, 6);
    // a count that is behind the rows, or lost
    db.execute(
        "INSERT INTO uploads(id, profile_id, created, state) VALUES(40, 1, 0, 'ready')",
        [],
    )?;
    db.execute(
        "UPDATE sqlite_sequence SET seq = 'x' WHERE name = 'uploads'",
        [],
    )?;
    assert_eq!(number(&store)?, 41);
    db.execute("DELETE FROM sqlite_sequence WHERE name = 'uploads'", [])?;
    assert_eq!(number(&store)?, 41);
    assert_eq!(number(&store)?, 42);
    db.execute(
        "UPDATE sqlite_sequence SET seq = 9223372036854775807 WHERE name = 'uploads'",
        [],
    )?;
    assert_eq!(number(&store), Err(StoreError::Full));
    Ok(())
}

fn job(db: &Connection, profile: i64, state: &str, stage: Option<&str>) -> Done {
    db.execute(
        "INSERT INTO uploads(profile_id, created, state) VALUES(?1, 0, 'ready')",
        [profile],
    )?;
    db.execute(
        "INSERT INTO jobs(profile_id, upload_id, state, stage, created) VALUES(?1, ?2, ?3, ?4, 0)",
        params![profile, db.last_insert_rowid(), state, stage],
    )?;
    Ok(())
}

type Seen = Result<(i64, i64, i64, String, Option<String>), (i64, StoreError)>;

/// What was found: the profile, the job, its upload, state and stage, or the job whose row can't be read
fn in_state(store: &store::open::Store, states: &[&str]) -> Made<Vec<Seen>> {
    let found = read(store, |r| job_queue::in_state(r, states))?;
    Ok(found
        .into_iter()
        .map(|one| match one {
            Ok(job) => Ok((job.profile.0, job.id, job.upload, job.state, job.stage)),
            Err(unsound) => Err((unsound.id, unsound.error)),
        })
        .collect())
}

fn ids(store: &store::open::Store, states: &[&str]) -> Made<Vec<i64>> {
    let found = in_state(store, states)?;
    Ok(found
        .iter()
        .map(|one| match one {
            Ok(job) => job.1,
            Err(bad) => bad.0,
        })
        .collect())
}

const UNREADABLE: fn(&'static str) -> StoreError = |column| StoreError::Body {
    table: "jobs",
    column,
};

#[test]
fn jobs_of_every_profile_are_found_by_their_state() -> Done {
    let (_, store, db) = new_store("doors_in_state")?;
    job(&db, 2, "queued", None)?;
    job(&db, 1, "done", None)?;
    job(&db, 1, "running", Some("saving"))?;
    job(&db, 1, "preview", None)?;
    let active = ["queued", "running"];
    let second = Ok((1, 3, 3, "running".to_owned(), Some("saving".to_owned())));
    assert_eq!(
        in_state(&store, &active)?,
        [Ok((2, 1, 1, "queued".to_owned(), None)), second.clone()]
    );
    assert_eq!(ids(&store, &["preview"])?, [4]);
    assert_eq!(ids(&store, &[])?, [0_i64; 0]);
    // a column that isn't asked for says nothing of the job
    set(&db, "jobs", "created", 1, Cell::Text("soon".to_owned()))?;
    assert_eq!(ids(&store, &active)?, [1, 3]);
    assert!(in_state(&store, &active)?[0].is_ok());
    // one that can't be read is said by itself
    for (column, value) in [
        ("profile_id", Cell::Text("x".to_owned())),
        ("upload_id", Cell::Text("x".to_owned())),
        ("stage", Cell::Blob(vec![1])),
    ] {
        db.execute_batch("PRAGMA foreign_keys = OFF; PRAGMA ignore_check_constraints = ON;")?;
        let was: Cell = db.query_row(
            &format!("SELECT {column} FROM jobs WHERE id = 1"),
            [],
            |row| row.get(0),
        )?;
        set(&db, "jobs", column, 1, value)?;
        assert_eq!(
            in_state(&store, &active)?,
            [Err((1, UNREADABLE(column))), second.clone()]
        );
        set(&db, "jobs", column, 1, was)?;
    }
    Ok(())
}

/// Leaves job `id` out of the index of states, as a damaged one does
fn unindexed(db: &Connection, made: impl FnOnce() -> Done) -> Done {
    let index = |sql: &str, cookie: i64| -> Done {
        db.execute_batch("PRAGMA writable_schema = ON")?;
        db.execute(
            "UPDATE sqlite_master SET sql = ?1 WHERE name = 'jobs_state'",
            [sql],
        )?;
        db.execute_batch(&format!(
            "PRAGMA schema_version = {cookie}; PRAGMA writable_schema = RESET"
        ))?;
        Ok(())
    };
    let cookie: i64 = db.query_row("PRAGMA schema_version", [], |row| row.get(0))?;
    index("CREATE INDEX jobs_state ON jobs(state) WHERE 0", cookie + 1)?;
    made()?;
    index("CREATE INDEX jobs_state ON jobs(state)", cookie + 2)
}

#[test]
fn a_job_the_index_lacks_is_still_found() -> Done {
    let (_, store, db) = new_store("doors_unindexed")?;
    unindexed(&db, || job(&db, 1, "running", Some("parsing")))?;
    assert_eq!(
        count(
            &db,
            "SELECT COUNT(*) FROM jobs INDEXED BY jobs_state WHERE state = 'running'"
        )?,
        0
    );
    assert_eq!(ids(&store, &["running"])?, [1]);
    let found = write(&store, |w| job_queue::take(w, 1, 5))?;
    assert_eq!(found, Take::Other("running".to_owned()));
    Ok(())
}

#[test]
fn a_job_is_taken_by_its_number_once() -> Done {
    let (_, store, db) = new_store("doors_take")?;
    let take = |id, now| write(&store, |w| job_queue::take(w, id, now));
    let taken = |profile, saving| Take::Taken { profile, saving };
    assert_eq!(take(1, 50)?, Take::Gone);
    job(&db, 1, "queued", None)?;
    job(&db, 2, "queued", Some("parsing"))?;
    job(&db, 1, "queued", Some("saving"))?;
    job(&db, 1, "discarded", None)?;
    db.execute("UPDATE jobs SET started = 5 WHERE id = 3", [])?;
    // whichever is asked for, whatever waits before it
    assert_eq!(take(3, 50)?, taken(ONE, true));
    assert_eq!(take(2, 60)?, taken(TWO, false));
    assert_eq!(take(2, 70)?, Take::Other("running".to_owned()));
    assert_eq!(take(4, 70)?, Take::Other("discarded".to_owned()));
    assert_eq!(take(9, 70)?, Take::Gone);
    let rows = read(&store, |r| {
        Ok([
            jobs::get(r, ONE, 1)?,
            jobs::get(r, TWO, 2)?,
            jobs::get(r, ONE, 3)?,
            jobs::get(r, ONE, 4)?,
        ])
    })?;
    let held: Vec<_> = rows
        .iter()
        .flatten()
        .map(|job| (job.state.as_str(), job.stage.as_deref(), job.started))
        .collect();
    assert_eq!(
        held,
        [
            ("queued", None, None),
            ("running", Some("detecting"), Some(60)),
            ("running", Some("saving"), Some(5)),
            ("discarded", None, None),
        ]
    );
    // a queued job of no readable profile is left as it is
    db.execute_batch("PRAGMA foreign_keys = OFF")?;
    set(&db, "jobs", "profile_id", 1, Cell::Text("x".to_owned()))?;
    assert_eq!(take(1, 80), Err(UNREADABLE("profile_id")));
    assert_eq!(
        count(
            &db,
            "SELECT COUNT(*) FROM jobs WHERE id = 1 AND state = 'queued'"
        )?,
        1
    );
    Ok(())
}

fn object(pairs: &[(&str, Value)]) -> Object {
    let mut object = Object::new();
    for (key, value) in pairs {
        object.insert((*key).to_owned(), value.clone());
    }
    object
}

fn text(of: &str) -> Value {
    Value::Str(of.to_owned())
}

fn back(table: Table, row: &Object) -> TakeBack<'_> {
    TakeBack {
        table,
        profile: ONE,
        row,
        instead: None,
        person: None,
    }
}

fn a_journal_row(created_name: Value) -> Object {
    object(&[
        ("body", text("{\"what\":\"back\"}")),
        ("created_name", created_name),
        ("created", Value::Int(Int::Small(1))),
    ])
}

#[test]
fn a_row_refused_ends_the_whole_undo_with_nothing_changed() -> Done {
    let (_, store, db) = new_store("doors_put_back")?;
    let good = a_journal_row(text("u"));
    // one the table won't take, and one of another profile
    let untaken = a_journal_row(Value::Null);
    let mut theirs = a_journal_row(text("u"));
    theirs.insert("profile_id".to_owned(), Value::Int(Int::Small(2)));
    for refused in [&untaken, &theirs] {
        let ended = write(&store, |w| {
            put_back(w, &back(Table::Journal, &good))?;
            put_back(w, &back(Table::Journal, refused))
        });
        assert_eq!(ended, Err(StoreError::Constraint));
        assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 0);
    }
    let made = write(&store, |w| put_back(w, &back(Table::Journal, &good)))?;
    assert_eq!(made, Some(1));
    Ok(())
}

#[test]
fn the_receiver_s_secret_is_passed_over() -> Done {
    let (_, store, db) = new_store("doors_secret")?;
    let secret = object(&[
        ("key", text("_watch.receiver")),
        ("value", text("made up")),
        ("changed", Value::Int(Int::Small(1))),
    ]);
    let good = a_journal_row(text("u"));
    let mut other = secret.clone();
    other.insert("key".to_owned(), text("made.up"));
    other.insert("changed".to_owned(), Value::Null);
    let ended = write(&store, |w| put_back(w, &back(Table::Settings, &other)));
    assert_eq!(ended, Err(StoreError::Constraint));
    write(&store, |w| {
        assert_eq!(put_back(w, &back(Table::Settings, &secret))?, None);
        put_back(w, &back(Table::Journal, &good))
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 0);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 1);
    Ok(())
}

/// As 0.4.2 stored it: an outside line is opened with its detail when asked, and one that can't be read still says
/// whose it is
#[test]
fn an_outside_line_has_its_detail() -> Done {
    let (_, store, db) = new_store("doors_outside_detail")?;
    let lines = || read(&store, |r| activity::outside_lines(r, None, None));
    let opened = |at: usize| {
        read(&store, |r| {
            let found = activity::outside_lines(r, None, None)?;
            found.get(at).map(|one| one.line(r)).transpose()
        })
    };
    let (stored, plain) = recorded("activity.detail")?.swap_remove(0);
    line(&db, 1, Some(2), "outside", None)?;
    set(&db, "activity", "detail", 1, Cell::Text(stored))?;
    let found = opened(0)?.flatten().ok_or("none")?;
    let Value::Object(mut plain) = parsed(&plain)? else {
        return Err("no object".into());
    };
    plain.remove("key");
    assert_eq!(found.detail, plain);
    let newest = read(&store, |r| activity::latest(r, &Action::Outside))?;
    assert_eq!(newest.ok_or("none")?.detail, plain);
    for (spoiled, _) in spoilt() {
        // an empty text is no detail
        if spoiled == Cell::Text(String::new()) {
            continue;
        }
        set(&db, "activity", "detail", 1, spoiled)?;
        let listed = lines()?;
        assert!(listed.len() == 1 && listed[0].profile == Some(TWO));
        assert!(opened(0).is_err());
        assert!(read(&store, |r| activity::latest(r, &Action::Outside)).is_err());
    }
    Ok(())
}
