//! The activity log's doors, held to `server/activity.py`

mod kit;

use std::fs;

use kit::*;
use pycompat::json::{self, Int, Object, Value};
use rusqlite::Connection;
use rusqlite::types::{Value as Cell, ValueRef};
use store::activity::*;
use store::error::StoreError;
use store::rows::{ProfileId, UserId};
use store::sealed::KeptAscii;
use store::tx::{Read, Write};

const ONE: ProfileId = ProfileId(1);
const TWO: ProfileId = ProfileId(2);
const U: UserId = UserId(1);
const V: UserId = UserId(2);

fn source() -> Made<String> {
    Ok(fs::read_to_string(
        manifest().join("../../server/activity.py"),
    )?)
}

/// The quoted texts between `start` and the first `end` after it
fn quoted(source: &str, start: &str, end: &str) -> Made<Vec<String>> {
    let (_, rest) = source.split_once(start).ok_or("no start")?;
    let (inside, _) = rest.split_once(end).ok_or("no end")?;
    Ok(inside
        .split('"')
        .skip(1)
        .step_by(2)
        .map(str::to_owned)
        .collect())
}

fn texts(actions: &[Action]) -> Vec<String> {
    actions.iter().map(|a| a.as_str().to_owned()).collect()
}

#[test]
fn the_action_lists_are_pythons() -> Done {
    let source = source()?;
    let profile = quoted(&source, "\nPROFILE_ACTIONS = (", ")\n")?;
    let account = quoted(&source, "\nACCOUNT_ACTIONS = (", ")\n")?;
    assert_eq!(texts(Action::PROFILE), profile);
    assert_eq!(texts(Action::ACCOUNT), account);
    for action in Action::PROFILE.iter().chain(Action::ACCOUNT) {
        assert!(Action::named(action.as_str()) == *action);
    }
    assert!(Action::named("made up") == Action::Other("made up".to_owned()));
    Ok(())
}

#[test]
fn the_groups_and_the_system_names_are_pythons() -> Done {
    let source = source()?;
    let (_, groups) = source.split_once("\nFILTER_GROUPS = {").ok_or("none")?;
    let (groups, _) = groups.split_once("\n}").ok_or("no end")?;
    let lines: Vec<&str> = groups
        .lines()
        .filter(|l| !l.trim_ascii().is_empty())
        .collect();
    assert_eq!(lines.len(), Group::ALL.len());
    for (line, group) in lines.iter().zip(Group::ALL) {
        let names: Vec<&str> = line.split('"').skip(1).step_by(2).collect();
        assert_eq!(names[0], group.as_str());
        assert_eq!(names[1..], texts(group.actions()));
        assert_eq!(Group::named(names[0]), Some(*group));
    }
    assert_eq!(Group::named("nothing"), None);
    assert!(source.contains("FILTER_ALSO = {\"outside\": (\"outside.cleared\",)}"));
    assert!(source.contains(&format!("\nPRIVATE = \"{PRIVATE}\"")));
    // SYSTEM names the constants, each a text of its own line
    let (_, names) = source.split_once("\nSYSTEM = (").ok_or("no SYSTEM")?;
    let (names, _) = names.split_once(")\n").ok_or("no end")?;
    let mut python = Vec::new();
    for name in names.split(',').map(str::trim_ascii) {
        let found = source
            .split_once(&format!("{name} = \""))
            .or_else(|| source.split_once(&format!("{name}, SETUP_BUILD = \"")));
        let text = match name {
            "SETUP_BUILD" => "setup build",
            _ => found.ok_or("no constant")?.1.split('"').next().ok_or("")?,
        };
        python.push(text.to_owned());
    }
    let ours: Vec<String> = System::ALL.iter().map(|s| s.as_str().to_owned()).collect();
    assert_eq!(ours, python);
    assert_eq!(System::CommandLine.as_str(), "command line");
    Ok(())
}

fn entry(action: &Action) -> Entry<'_> {
    Entry {
        at: 1000,
        profile: Some(ONE),
        action,
        actor: Actor::Account { user: U, name: "u" },
        detail: None,
        ip: None,
        session: None,
        item: None,
        keep_days: Some(365),
        demo: false,
    }
}

fn kept(text: &str) -> Made<KeptAscii> {
    Ok(KeptAscii(parsed(text)?))
}

fn put(store: &store::open::Store, entry: &Entry<'_>) -> Result<Option<Pruned>, StoreError> {
    write(store, |w| log(w, entry))
}

fn lines(of: &Read<'_>, profile: ProfileId, reader: UserId) -> Result<Vec<Listed>, StoreError> {
    for_profile(of, profile, reader, &Filter::default(), None, 100)
}

fn ids(listed: &[Listed]) -> Vec<i64> {
    listed.iter().map(|l| l.id).collect()
}

fn only(listed: Vec<Listed>) -> Made<Line> {
    assert_eq!(listed.len(), 1);
    Ok(listed.into_iter().next().ok_or("none")?.line?)
}

fn mark(db: &Connection) -> Made<Option<String>> {
    let mut statement = db.prepare("SELECT v FROM meta WHERE k = 'activity_pruned'")?;
    let mut rows = statement.query([])?;
    Ok(rows.next()?.map(|row| row.get(0)).transpose()?)
}

#[test]
fn a_line_is_kept_as_0_4_2_writes_it() -> Done {
    let (_, store, db) = new_store("activity_kept")?;
    let detail = kept("{\"title\": \"Caf\u{e9}\", \"n\": 2}")?;
    let upload = Action::Upload;
    put(
        &store,
        &Entry {
            detail: Some(&detail),
            ip: Some("192.0.2.1"),
            session: Some(7),
            item: Some("k"),
            ..entry(&upload)
        },
    )?;
    assert_eq!(
        opened(&db, "activity", "detail", 1)?,
        "{\"title\":\"Caf\\u00e9\",\"n\":2}"
    );
    let line = only(read(&store, |r| lines(r, ONE, U))?)?;
    assert_eq!((line.id, line.at, line.profile), (1, 1000, Some(ONE)));
    assert_eq!((line.actor_id, line.actor.as_str()), (Some(U), "u"));
    assert!(line.action == Action::Upload && !line.actor_removed);
    assert_eq!(line.ip.as_deref(), Some("192.0.2.1"));
    assert_eq!((line.session, line.item.as_deref()), (Some(7), Some("k")));
    assert_eq!(
        line.detail.get("title"),
        Some(&Value::Str("Caf\u{e9}".into()))
    );
    assert_eq!(line.detail.len(), 2);

    // no detail, and an empty one, are kept as none
    let empty = kept("{}")?;
    for detail in [None, Some(&empty)] {
        put(
            &store,
            &Entry {
                detail,
                ..entry(&upload)
            },
        )?;
    }
    assert_eq!(
        count(&db, "SELECT COUNT(*) FROM activity WHERE detail IS NULL")?,
        2
    );

    // the system's: no account
    let system = Entry {
        actor: Actor::System(System::ShareLink),
        profile: None,
        ..entry(&upload)
    };
    put(&store, &system)?;
    let line = only(read(&store, |r| for_accounts(r, None, 100))?)?;
    assert_eq!((line.actor_id, line.actor.as_str()), (None, "share link"));
    assert!(!line.actor_removed && line.detail.is_empty());
    Ok(())
}

#[test]
fn a_removed_account_s_line_reads_as_removed() -> Done {
    let (_, store, _db) = new_store("activity_removed")?;
    let upload = Action::Upload;
    let removed = Entry {
        actor: Actor::Removed,
        profile: None,
        ip: Some("192.0.2.1"),
        ..entry(&upload)
    };
    put(&store, &removed)?;
    let line = only(read(&store, |r| for_accounts(r, None, 100))?)?;
    assert_eq!(
        (line.actor_id, line.actor.as_str()),
        (None, "removed account")
    );
    assert!(line.actor_removed);
    assert_eq!(line.ip.as_deref(), Some("192.0.2.1"));
    Ok(())
}

#[test]
fn what_is_no_action_and_no_object_is_not_written() -> Done {
    let (_, store, db) = new_store("activity_refused")?;
    for name in ["made up", "view"] {
        let other = Action::Other(name.to_owned());
        assert_eq!(
            put(&store, &entry(&other)),
            Err(StoreError::Body {
                table: "activity",
                column: "action"
            })
        );
    }
    let list = kept("[1]")?;
    let view = Action::View;
    assert_eq!(
        put(
            &store,
            &Entry {
                detail: Some(&list),
                ..entry(&view)
            }
        ),
        Err(StoreError::Body {
            table: "activity",
            column: "detail"
        })
    );
    let nowhere = Entry {
        profile: Some(ProfileId(9)),
        ..entry(&view)
    };
    assert_eq!(put(&store, &nowhere), Err(StoreError::Constraint));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 0);
    Ok(())
}

fn once_of<'a>(action: &'a Action, key: Option<&'a str>) -> Once<'a> {
    Once {
        at: 1000,
        profile: ONE,
        action,
        ip: Some("192.0.2.1"),
        key,
        keep_days: Some(365),
        demo: false,
    }
}

/// Whether a line was written, and whether its detail was asked for
fn say(w: &Write<'_>, sid: i64, user: UserId, one: &Once<'_>) -> Result<(bool, bool), StoreError> {
    let session = Session {
        sid,
        user,
        name: "u",
    };
    let mut asked = false;
    let wrote = once(w, &session, one, || {
        asked = true;
        Ok::<_, StoreError>(None)
    })?;
    Ok((wrote.is_some(), asked))
}

#[test]
fn once_is_once_for_a_session_and_person() -> Done {
    let (_, store, db) = new_store("activity_once")?;
    let (view, document) = (Action::View, Action::Document);
    write(&store, |w| {
        assert_eq!(say(w, 5, U, &once_of(&view, None))?, (true, true));
        assert_eq!(say(w, 5, U, &once_of(&view, None))?, (false, false));
        // no key is the empty one
        assert_eq!(say(w, 5, U, &once_of(&view, Some("")))?, (false, false));
        // another person with the same session number
        assert_eq!(say(w, 5, V, &once_of(&view, None))?, (true, true));
        assert_eq!(say(w, 6, U, &once_of(&view, None))?, (true, true));
        assert_eq!(
            say(w, 5, U, &once_of(&view, Some("household")))?,
            (true, true)
        );
        assert_eq!(say(w, 5, U, &once_of(&document, None))?, (true, true));
        let there = Once {
            profile: TWO,
            ..once_of(&view, None)
        };
        assert_eq!(say(w, 5, U, &there)?, (true, true));
        assert_eq!(say(w, 5, U, &there)?, (false, false));
        Ok(())
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 6);
    let line = "SELECT COUNT(*) FROM activity WHERE session_id = 5 AND actor_id = 1
                AND ip = '192.0.2.1' AND item = 'household' AND actor = 'u' AND at = 1000";
    assert_eq!(count(&db, line)?, 1);
    Ok(())
}

#[test]
fn a_detail_asked_once_is_kept_and_its_failure_writes_nothing() -> Done {
    let (_, store, db) = new_store("activity_once_detail")?;
    let view = Action::View;
    let session = Session {
        sid: 1,
        user: U,
        name: "u",
    };
    let failed = write(&store, |w| {
        once(w, &session, &once_of(&view, None), || {
            Err::<Option<KeptAscii>, _>(StoreError::Full)
        })
    });
    assert_eq!(failed, Err(StoreError::Full));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 0);
    write(&store, |w| {
        once(w, &session, &once_of(&view, None), || {
            let mut detail = Object::new();
            detail.insert("on", Value::Str("household".into()));
            Ok::<_, StoreError>(Some(KeptAscii(Value::Object(detail))))
        })
    })?;
    assert_eq!(
        opened(&db, "activity", "detail", 1)?,
        "{\"on\":\"household\"}"
    );
    Ok(())
}

/// Lines at these times, the newest last
fn aged(db: &Connection, times: &[i64]) -> Done {
    for at in times {
        db.execute(
            "INSERT INTO activity(at, profile_id, actor, action) VALUES(?1, 1, 'u', 'view')",
            [at],
        )?;
    }
    Ok(())
}

fn times(db: &Connection) -> Made<Vec<i64>> {
    let mut statement = db.prepare("SELECT at FROM activity ORDER BY id")?;
    let found = statement.query_map([], |row| row.get(0))?;
    Ok(found.collect::<Result<_, _>>()?)
}

const NOW: i64 = 100 * 86_400;

#[test]
fn pruned_at_most_once_in_a_day() -> Done {
    let (_, store, db) = new_store("activity_pruned")?;
    let cut = NOW - 30 * 86_400;
    aged(&db, &[cut - 1, cut, cut + 1])?;
    let sweep = |now| write(&store, |w| prune(w, now, Some(30)));
    assert_eq!(sweep(NOW)?, Pruned::Done);
    assert_eq!(times(&db)?, [cut, cut + 1]);
    assert_eq!(mark(&db)?, Some(NOW.to_string()));
    assert_eq!(sweep(NOW + 86_399)?, Pruned::NotDue);
    // a clock that went back
    assert_eq!(sweep(NOW - 5)?, Pruned::NotDue);
    assert_eq!(times(&db)?, [cut, cut + 1]);
    assert_eq!(sweep(NOW + 86_400)?, Pruned::Done);
    assert_eq!(times(&db)?, Vec::<i64>::new());
    Ok(())
}

#[test]
fn a_line_written_takes_the_old_ones_with_it() -> Done {
    let (_, store, db) = new_store("activity_log_prunes")?;
    aged(&db, &[1])?;
    let view = Action::View;
    let now = Entry {
        at: NOW,
        keep_days: Some(30),
        ..entry(&view)
    };
    assert_eq!(put(&store, &now)?, Some(Pruned::Done));
    assert_eq!(times(&db)?, [NOW]);
    assert_eq!(put(&store, &now)?, Some(Pruned::NotDue));
    Ok(())
}

#[test]
fn not_pruned_when_the_days_are_not_known() -> Done {
    let (_, store, db) = new_store("activity_unknown")?;
    // far older than the 365 days a setting nobody changed stands for
    aged(&db, &[1])?;
    const NOW: i64 = 1000 * 86_400;
    assert_eq!(write(&store, |w| prune(w, NOW, None))?, Pruned::DaysUnknown);
    assert_eq!(times(&db)?, [1]);
    // marked all the same, as 0.4.2 does
    assert_eq!(mark(&db)?, Some(NOW.to_string()));
    let view = Action::View;
    let later = Entry {
        at: NOW + 86_400,
        keep_days: None,
        ..entry(&view)
    };
    assert_eq!(put(&store, &later)?, Some(Pruned::DaysUnknown));
    assert_eq!(times(&db)?, [1, NOW + 86_400]);
    Ok(())
}

#[test]
fn a_mark_that_is_no_time_is_as_none() -> Done {
    let (_, store, db) = new_store("activity_mark")?;
    for spoilt in [
        Cell::Text("soon".into()),
        Cell::Text(String::new()),
        Cell::Text("-1".into()),
        Cell::Text("9999999999999999".into()),
        Cell::Blob(vec![1]),
        Cell::Null,
    ] {
        db.execute("DELETE FROM meta WHERE k = 'activity_pruned'", [])?;
        db.execute(
            "INSERT INTO meta(k, v) VALUES('activity_pruned', ?1)",
            [&spoilt],
        )?;
        assert_eq!(
            write(&store, |w| prune(w, NOW, Some(30)))?,
            Pruned::Done,
            "{spoilt:?}"
        );
        assert_eq!(mark(&db)?, Some(NOW.to_string()));
    }
    // days that reach past the first second remove nothing
    aged(&db, &[0])?;
    db.execute("DELETE FROM meta WHERE k = 'activity_pruned'", [])?;
    assert_eq!(
        write(&store, |w| prune(w, 86_400, Some(u32::MAX)))?,
        Pruned::Done
    );
    assert_eq!(times(&db)?, [0]);
    Ok(())
}

#[test]
fn nothing_is_logged_in_a_demo() -> Done {
    let (_, store, db) = new_store("activity_demo")?;
    aged(&db, &[1])?;
    let view = Action::View;
    let demo = Entry {
        at: NOW,
        demo: true,
        ..entry(&view)
    };
    assert_eq!(put(&store, &demo)?, None);
    let one = Once {
        at: NOW,
        demo: true,
        ..once_of(&view, None)
    };
    write(&store, |w| {
        assert_eq!(say(w, 1, U, &one)?, (false, false));
        Ok(())
    })?;
    assert_eq!(times(&db)?, [1]);
    assert_eq!(mark(&db)?, None);
    Ok(())
}

fn prep<'a>(action: &'a Action, user: UserId, item: Option<&'a str>) -> Entry<'a> {
    Entry {
        actor: Actor::Account { user, name: "w" },
        item,
        ..entry(action)
    }
}

#[test]
fn a_private_items_line_is_its_writers_alone() -> Done {
    let (_, store, db) = new_store("activity_private")?;
    let (prep_action, view) = (Action::Prep, Action::View);
    put(&store, &prep(&prep_action, U, None))?; // 1
    put(&store, &prep(&prep_action, U, Some(PRIVATE)))?; // 2
    put(&store, &prep(&view, U, Some(PRIVATE)))?; // 3: not a prep's, so anyone's
    put(&store, &prep(&prep_action, V, None))?; // 4
    let seen = |reader, filter: &Filter, before, limit| {
        read(&store, |r| {
            for_profile(r, ONE, reader, filter, before, limit)
        })
        .map(|l| ids(&l))
    };
    let all = Filter::default();
    assert_eq!(seen(U, &all, None, 100)?, [4, 3, 2, 1]);
    assert_eq!(seen(V, &all, None, 100)?, [4, 3, 1]);
    // pages: no page of another's is short, and none tells of a line between
    assert_eq!(seen(V, &all, None, 3)?, [4, 3, 1]);
    assert_eq!(seen(V, &all, Some(3), 1)?, [1]);
    assert_eq!(seen(V, &all, Some(2), 100)?, [1]);
    let by_writer = Filter {
        actor: Some(U),
        ..Filter::default()
    };
    assert_eq!(seen(V, &by_writer, None, 100)?, [3, 1]);
    let preps = Filter {
        action: Some(Action::Prep),
        ..Filter::default()
    };
    assert_eq!(seen(V, &preps, None, 100)?, [4, 1]);
    let records = Filter {
        group: Some(Group::Records),
        ..Filter::default()
    };
    assert_eq!(seen(V, &records, None, 100)?, [4, 3, 1]);
    // a damaged column hides the line rather than shows another that there is one
    for column in ["action", "item"] {
        let was = stored(&db, "activity", column, 2)?;
        let Cell::Text(text) = &was else {
            return Err("no text".into());
        };
        set(
            &db,
            "activity",
            column,
            2,
            Cell::Blob(text.clone().into_bytes()),
        )?;
        assert_eq!(seen(V, &all, None, 100)?, [4, 3, 1], "{column}");
        assert_eq!(seen(U, &all, None, 100)?, [4, 3, 2, 1], "{column}");
        set(&db, "activity", column, 2, was)?;
    }
    // its writer's account removed: nobody's to read
    db.execute_batch("PRAGMA foreign_keys = ON; DELETE FROM users WHERE id = 1")?;
    assert_eq!(seen(V, &all, None, 100)?, [4, 3, 1]);
    assert_eq!(seen(U, &all, None, 100)?, [4, 3, 1]);
    assert_eq!(seen(UserId(0), &all, None, 100)?, [4, 3, 1]);
    let removed = read(&store, |r| lines(r, ONE, V))?;
    let removed: Vec<bool> = removed
        .into_iter()
        .map(|l| l.line.map(|l| l.actor_removed))
        .collect::<Result<_, _>>()?;
    assert_eq!(removed, [false, true, true]);
    Ok(())
}

#[test]
fn the_accounts_lines_and_each_profiles_stay_apart() -> Done {
    let (_, store, _db) = new_store("activity_apart")?;
    let view = Action::View;
    put(&store, &entry(&view))?;
    put(
        &store,
        &Entry {
            profile: Some(TWO),
            ..entry(&view)
        },
    )?;
    put(
        &store,
        &Entry {
            profile: None,
            ..entry(&view)
        },
    )?;
    // a profile's line written last takes no place on the accounts' page
    put(&store, &entry(&view))?;
    assert_eq!(ids(&read(&store, |r| for_accounts(r, None, 1))?), [3]);
    read(&store, |r| {
        assert_eq!(ids(&lines(r, ONE, U)?), [4, 1]);
        assert_eq!(ids(&lines(r, TWO, U)?), [2]);
        assert_eq!(ids(&for_accounts(r, None, 100)?), [3]);
        assert!(for_accounts(r, Some(3), 100)?.is_empty());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_private_line_is_some_profiles() -> Done {
    let (_, store, db) = new_store("activity_private_nowhere")?;
    let prep_action = Action::Prep;
    let nowhere = Entry {
        profile: None,
        item: Some(PRIVATE),
        ..entry(&prep_action)
    };
    assert_eq!(
        put(&store, &nowhere),
        Err(StoreError::Body {
            table: "activity",
            column: "item"
        })
    );
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 0);
    Ok(())
}

#[test]
fn a_filter_and_a_page_are_as_0_4_2s() -> Done {
    let (_, store, db) = new_store("activity_filter")?;
    for action in [
        "outside",
        "outside.cleared",
        "upload",
        "medication",
        "made up",
    ] {
        db.execute(
            "INSERT INTO activity(at, profile_id, actor_id, actor, action) VALUES(1, 1, 1, 'u', ?1)",
            [action],
        )?;
    }
    let found = |filter: Filter, before, limit| {
        read(&store, |r| for_profile(r, ONE, U, &filter, before, limit)).map(|l| ids(&l))
    };
    let action = |action, also| Filter {
        action: Some(action),
        also,
        ..Filter::default()
    };
    assert_eq!(found(action(Action::Outside, true), None, 100)?, [2, 1]);
    assert_eq!(found(action(Action::Outside, false), None, 100)?, [1]);
    assert_eq!(found(action(Action::OutsideCleared, true), None, 100)?, [2]);
    assert_eq!(
        found(action(Action::Other("made up".into()), true), None, 100)?,
        [5]
    );
    let group = Filter {
        group: Some(Group::Sharing),
        ..Filter::default()
    };
    assert_eq!(found(group, None, 100)?, [2, 1]);
    let both = Filter {
        group: Some(Group::Imports),
        ..action(Action::Medication, true)
    };
    assert_eq!(found(both, None, 100)?, Vec::<i64>::new());
    let nobody = Filter {
        actor: Some(V),
        ..Filter::default()
    };
    assert_eq!(found(nobody, None, 100)?, Vec::<i64>::new());
    // 0 is no `before`, and a limit is held to 1 and 500
    assert_eq!(found(Filter::default(), Some(0), 2)?, [5, 4]);
    assert_eq!(found(Filter::default(), Some(4), 2)?, [3, 2]);
    assert_eq!(found(Filter::default(), None, 0)?, [5]);
    assert_eq!(found(Filter::default(), None, -3)?, [5]);
    for _ in 0..501 {
        db.execute(
            "INSERT INTO activity(at, actor, action) VALUES(1, 'u', 'setup')",
            [],
        )?;
    }
    assert_eq!(
        read(&store, |r| for_accounts(r, None, i64::MAX))?.len(),
        500
    );
    Ok(())
}

#[test]
fn a_damaged_line_fails_alone_naming_its_column() -> Done {
    let (_, store, db) = new_store("activity_damaged")?;
    let detail = kept("{\"key\": \"old\", \"n\": 1}")?;
    let view = Action::View;
    for _ in 0..3 {
        put(
            &store,
            &Entry {
                detail: Some(&detail),
                ..entry(&view)
            },
        )?;
    }
    let middle = |column: &'static str, value: Cell| -> Done {
        set(&db, "activity", column, 2, value)?;
        let listed = read(&store, |r| lines(r, ONE, U))?;
        assert_eq!(ids(&listed), [3, 2, 1]);
        assert_eq!(
            listed[1].line.as_ref().err(),
            Some(&StoreError::Body {
                table: "activity",
                column
            }),
            "{column}"
        );
        for at in [0, 2] {
            // an older line's own "key" is left out
            let line = listed[at].line.as_ref().map_err(Clone::clone)?;
            assert_eq!(line.detail.get("n"), Some(&Value::Int(Int::Small(1))));
            assert_eq!(line.detail.len(), 1);
        }
        Ok(())
    };
    let Cell::Text(good) = stored(&db, "activity", "detail", 2)? else {
        return Err("no text".into());
    };
    for (spoilt, _) in spoilt() {
        // an empty text is no detail, as 0.4.2 reads it
        if spoilt != Cell::Text(String::new()) {
            middle("detail", spoilt)?;
        }
    }
    let sealed = vault::seal::seal_field(keys()?.current(), "[1]")?;
    middle("detail", Cell::Text(sealed))?;
    set(&db, "activity", "detail", 2, Cell::Text(good))?;
    for column in ["actor", "action", "ip", "item"] {
        let before = stored(&db, "activity", column, 2)?;
        middle(column, Cell::Blob(vec![0xff]))?;
        set(&db, "activity", column, 2, before)?;
    }
    set(&db, "activity", "detail", 2, Cell::Text(String::new()))?;
    let listed = read(&store, |r| lines(r, ONE, U))?;
    assert!(
        listed[1]
            .line
            .as_ref()
            .map_err(Clone::clone)?
            .detail
            .is_empty()
    );
    Ok(())
}

#[test]
fn a_line_shows_nothing_of_itself() -> Done {
    let (_, store, _db) = new_store("activity_debug")?;
    let detail = kept("{\"title\": \"secret title\"}")?;
    let view = Action::View;
    put(
        &store,
        &Entry {
            actor: Actor::Account {
                user: U,
                name: "secret name",
            },
            detail: Some(&detail),
            ip: Some("secret ip"),
            item: Some("secret item"),
            ..entry(&view)
        },
    )?;
    let listed = read(&store, |r| lines(r, ONE, U))?;
    let shown = format!("{listed:?} {:?}", Action::named("secret action"));
    assert!(!shown.contains("secret"), "{shown}");
    Ok(())
}

/// A column as it is stored, `detail` opened
fn raw(db: &Connection, held: &str) -> Made<Vec<Vec<String>>> {
    let sql = format!(
        "SELECT id, profile_id, at, actor_id, actor, action, detail, ip, session_id, item
         FROM activity WHERE {held} ORDER BY id DESC"
    );
    let mut statement = db.prepare(&sql)?;
    let mut rows = statement.query([])?;
    let mut found = Vec::new();
    while let Some(row) = rows.next()? {
        let mut line = Vec::new();
        for at in 0..10 {
            line.push(match row.get_ref(at)? {
                ValueRef::Null => String::new(),
                ValueRef::Integer(number) => number.to_string(),
                value => value.as_str()?.to_owned(),
            });
        }
        if let Some(detail) = line.get_mut(6)
            && !detail.is_empty()
        {
            *detail = vault::seal::open_field(&keys()?, detail)?;
        }
        found.push(line);
    }
    Ok(found)
}

fn shown(line: &Line) -> Vec<String> {
    let number = |n: Option<i64>| n.map_or_else(String::new, |n| n.to_string());
    let text = |t: &Option<String>| t.clone().unwrap_or_default();
    let style = json::Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    let detail = line.detail.clone();
    let detail = if detail.is_empty() {
        String::new()
    } else {
        json::write(&Value::Object(detail), style)
    };
    vec![
        line.id.to_string(),
        number(line.profile.map(|p| p.0)),
        line.at.to_string(),
        number(line.actor_id.map(|u| u.0)),
        line.actor.clone(),
        line.action.as_str().to_owned(),
        detail,
        text(&line.ip),
        number(line.session),
        text(&line.item),
    ]
}

/// Every line 0.4.2 left, every column, in its order, a page at a time
#[test]
fn the_recorded_lines_are_read_whole_and_in_order() -> Done {
    let (store, db) = recorded_store("activity_recorded")?;
    let walk = |of: Option<ProfileId>| -> Made<Vec<Vec<String>>> {
        let (mut found, mut before) = (Vec::new(), None);
        loop {
            let page = read(&store, |r| match of {
                Some(profile) => for_profile(r, profile, U, &Filter::default(), before, 3),
                None => for_accounts(r, before, 3),
            })?;
            let Some(last) = page.last() else {
                return Ok(found);
            };
            before = Some(last.id);
            for listed in page {
                let line = listed.line?;
                assert!(
                    Action::PROFILE.contains(&line.action)
                        || Action::ACCOUNT.contains(&line.action)
                );
                found.push(shown(&line));
            }
        }
    };
    let mut total = 0;
    for (profile, held) in [
        (Some(ONE), "profile_id = 1"),
        (Some(TWO), "profile_id = 2"),
        (None, "profile_id IS NULL"),
    ] {
        let lines = walk(profile)?;
        assert_eq!(lines, raw(&db, held)?, "{held}");
        assert!(!lines.is_empty(), "{held}");
        total += lines.len() as i64;
    }
    assert_eq!(total, count(&db, "SELECT COUNT(*) FROM activity")?);
    assert!(count(&db, "SELECT COUNT(*) FROM activity WHERE ip IS NOT NULL")? > 0);
    Ok(())
}

/// Each detail 0.4.2 stored, written through the door, is the same text
#[test]
fn a_recorded_detail_is_written_as_it_was() -> Done {
    let (_, store, db) = new_store("activity_detail")?;
    let view = Action::View;
    for (at, (_, text)) in recorded("activity.detail")?.into_iter().enumerate() {
        let detail = kept(&text)?;
        put(
            &store,
            &Entry {
                detail: Some(&detail),
                ..entry(&view)
            },
        )?;
        assert_eq!(opened(&db, "activity", "detail", at as i64 + 1)?, text);
    }
    Ok(())
}

/// The lines of `tests/data/recorded/activity.json`, written by 0.4.2's own `log` and `once`: items, sessions, private
/// lines of two people and the system's, which no recorded folder has
fn written() -> Made<Object> {
    let file = fs::read_to_string(manifest().join("tests/data/recorded/activity.json"))?;
    let Value::Object(file) = parsed(&file)? else {
        return Err("no object".into());
    };
    Ok(file)
}

fn objects(of: Option<&Value>) -> Made<Vec<Object>> {
    let Some(Value::Array(found)) = of else {
        return Err("no list".into());
    };
    found
        .iter()
        .map(|one| match one {
            Value::Object(object) => Ok(object.clone()),
            _ => Err("no object".into()),
        })
        .collect()
}

fn number(row: &Object, column: &str) -> Option<i64> {
    match row.get(column) {
        Some(Value::Int(Int::Small(number))) => Some(*number),
        _ => None,
    }
}

fn word<'a>(row: &'a Object, column: &str) -> Option<&'a str> {
    match row.get(column) {
        Some(Value::Str(text)) => Some(text),
        _ => None,
    }
}

fn cell(row: &Object, column: &str) -> Cell {
    match (number(row, column), word(row, column)) {
        (Some(number), _) => Cell::Integer(number),
        (_, Some(text)) => Cell::Text(text.to_owned()),
        _ => Cell::Null,
    }
}

const COLUMNS: [&str; 10] = [
    "id",
    "at",
    "profile_id",
    "actor_id",
    "actor",
    "action",
    "detail",
    "ip",
    "session_id",
    "item",
];

/// Whether the lines read are those 0.4.2's reader gave, and have the session and item of their rows
fn same(listed: Vec<Listed>, python: &[Object], rows: &[Object]) -> Done {
    assert_eq!(listed.len(), python.len());
    for (listed, wanted) in listed.into_iter().zip(python) {
        let line = listed.line?;
        let row = rows
            .iter()
            .find(|row| number(row, "id") == Some(line.id))
            .ok_or("no row")?;
        assert_eq!(number(wanted, "id"), Some(line.id));
        assert_eq!(number(wanted, "at"), Some(line.at));
        assert_eq!(number(wanted, "profile_id"), line.profile.map(|p| p.0));
        assert_eq!(number(wanted, "actor_id"), line.actor_id.map(|u| u.0));
        assert_eq!(word(wanted, "actor"), Some(line.actor.as_str()));
        assert_eq!(word(wanted, "action"), Some(line.action.as_str()));
        assert!(wanted.get("detail") == Some(&Value::Object(line.detail)));
        assert_eq!(word(wanted, "ip"), line.ip.as_deref());
        assert!(wanted.get("actor_removed") == Some(&Value::Bool(line.actor_removed)));
        assert_eq!(number(row, "session_id"), line.session);
        assert_eq!(word(row, "item"), line.item.as_deref());
    }
    Ok(())
}

#[test]
fn lines_0_4_2_wrote_are_read_as_it_reads_them() -> Done {
    let (_, store, db) = new_store("activity_written_read")?;
    let file = written()?;
    let rows = objects(file.get("rows"))?;
    for row in &rows {
        let sql = format!(
            "INSERT INTO activity({}) VALUES({})",
            COLUMNS.join(", "),
            vec!["?"; COLUMNS.len()].join(", ")
        );
        let cells = COLUMNS.iter().map(|column| cell(row, column));
        db.execute(&sql, rusqlite::params_from_iter(cells))?;
    }
    let Some(Value::Object(readers)) = file.get("readers") else {
        return Err("no readers".into());
    };
    for (reader, user) in [("1", U), ("2", V)] {
        let listed = read(&store, |r| lines(r, ONE, user))?;
        same(listed, &objects(readers.get(reader))?, &rows)?;
    }
    let accounts = read(&store, |r| for_accounts(r, None, 100))?;
    same(accounts, &objects(file.get("accounts"))?, &rows)?;
    Ok(())
}

/// Written through `once` and `log`, each column is what 0.4.2 wrote; then `prune` takes them all
#[test]
fn the_doors_write_lines_as_0_4_2_does() -> Done {
    let (_, store, db) = new_store("activity_written")?;
    let rows = objects(written()?.get("rows"))?;
    const AT: i64 = 1_794_744_000;
    for row in &rows {
        let action = Action::named(word(row, "action").ok_or("no action")?);
        let name = word(row, "actor").ok_or("no actor")?;
        let detail = word(row, "opened").map(kept).transpose()?;
        let (ip, item) = (word(row, "ip"), word(row, "item"));
        if let Some(sid) = number(row, "session_id") {
            let user = UserId(number(row, "actor_id").ok_or("no account")?);
            let session = Session { sid, user, name };
            let one = Once {
                at: AT,
                ip,
                ..once_of(&action, item)
            };
            // and again, which writes nothing
            write(&store, |w| {
                assert!(once(w, &session, &one, || Ok::<_, StoreError>(detail))?.is_some());
                let again = once(w, &session, &one, || Ok::<_, StoreError>(None))?;
                assert!(again.is_none());
                Ok(())
            })?;
            continue;
        }
        let actor = match number(row, "actor_id") {
            Some(user) => Actor::Account {
                user: UserId(user),
                name,
            },
            None => Actor::System(System::named(name).ok_or("no system")?),
        };
        let line = Entry {
            at: AT,
            profile: number(row, "profile_id").map(ProfileId),
            actor,
            detail: detail.as_ref(),
            ip,
            item,
            ..entry(&action)
        };
        assert!(put(&store, &line)?.is_some());
    }
    let mut statement = db.prepare("SELECT * FROM activity ORDER BY id")?;
    let mut found = statement.query([])?;
    let mut wanted = rows.iter();
    while let Some(line) = found.next()? {
        let row = wanted.next().ok_or("a line too many")?;
        for column in COLUMNS {
            let stored: Cell = line.get(column)?;
            match (column, stored) {
                ("detail", Cell::Text(sealed)) => assert_eq!(
                    Some(vault::seal::open_field(&keys()?, &sealed)?.as_str()),
                    word(row, "opened")
                ),
                ("detail", stored) => assert_eq!((stored, word(row, "opened")), (Cell::Null, None)),
                (column, stored) => assert_eq!(stored, cell(row, column), "{column}"),
            }
        }
    }
    assert!(wanted.next().is_none());
    write(&store, |w| {
        w.meta_set("activity_pruned", None)?;
        prune(w, AT + 366 * 86_400, Some(365))
    })?;
    assert_eq!(count(&db, "SELECT COUNT(*) FROM activity")?, 0);
    Ok(())
}
