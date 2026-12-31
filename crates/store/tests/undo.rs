//! The rows an undo needs: an import's note, what a sync changed and took out, and a whole row put back

mod kit;

use std::collections::BTreeSet;
use std::fs;

use kit::*;
use pycompat::json::{Int, Object, Value};
use rusqlite::Connection;
use rusqlite::types::{Value as Cell, ValueRef};
use store::error::StoreError;
use store::open::Store;
use store::rows::{ProfileId, UserId, declared, sealed_columns};
use store::sealed::Kept;
use store::undo::*;
use vault::seal::{open_field, seal_field};

const ONE: ProfileId = ProfileId(1);
const TWO: ProfileId = ProfileId(2);

#[test]
fn the_tables_are_those_0_4_2_puts_rows_back_into() -> Done {
    let source = fs::read_to_string(manifest().join("../../server/phone_undo.py"))?;
    let (_, list) = source.split_once("\nNOT_NOTED = {").ok_or("no list")?;
    let (list, _) = list.split_once("\n}").ok_or("no end")?;
    let not_noted: BTreeSet<&str> = list
        .lines()
        .filter_map(|line| line.trim_ascii().strip_prefix('"')?.split('"').next())
        .collect();
    assert!(not_noted.contains("activity"));
    let mut wanted: BTreeSet<&str> = declared()
        .into_iter()
        .filter(|(table, columns)| columns.contains(&"profile_id") && !not_noted.contains(table))
        .map(|(table, _)| table)
        .collect();
    // `sync._put_back`'s
    let sync = fs::read_to_string(manifest().join("../../server/sync.py"))?;
    for table in ["events", "series", "results"] {
        assert!(sync.contains(&format!("INSERT INTO {table}(")), "{table}");
        wanted.insert(table);
    }
    let ours: BTreeSet<&str> = Table::ALL.iter().map(|table| table.as_str()).collect();
    assert_eq!(ours, wanted);
    for table in Table::ALL {
        assert_eq!(Table::named(table.as_str()), Some(*table));
    }
    for name in [
        "activity",
        "users",
        "profiles",
        "share_links",
        "calendar_feeds",
        "Events",
    ] {
        assert_eq!(Table::named(name), None);
    }
    Ok(())
}

fn value(found: ValueRef<'_>) -> Made<Value> {
    Ok(match found {
        ValueRef::Null => Value::Null,
        ValueRef::Integer(number) => Value::Int(Int::Small(number)),
        ValueRef::Real(number) => Value::Float(number),
        ValueRef::Text(_) => Value::Str(found.as_str()?.to_owned()),
        ValueRef::Blob(_) => return Err("a blob".into()),
    })
}

/// The rows of `table` that `held` picks, each by its columns' names
fn rows(db: &Connection, table: &str, held: &str) -> Made<Vec<Object>> {
    let mut statement = db.prepare(&format!("SELECT * FROM {table} WHERE {held} ORDER BY id"))?;
    let names: Vec<String> = statement.column_names().map(str::to_owned).collect();
    let mut rows = statement.query([])?;
    let mut found = Vec::new();
    while let Some(row) = rows.next()? {
        let mut object = Object::new();
        for (at, name) in names.iter().enumerate() {
            object.insert(name.clone(), value(row.get_ref(at)?)?);
        }
        found.push(object);
    }
    Ok(found)
}

fn row(db: &Connection, table: &str, id: i64) -> Made<Option<Object>> {
    Ok(rows(db, table, &format!("id = {id}"))?.pop())
}

fn number(row: &Object, column: &str) -> Option<i64> {
    match row.get(column) {
        Some(Value::Int(Int::Small(number))) => Some(*number),
        _ => None,
    }
}

/// `row` with its sealed columns in the clear, as a phone's note holds it
fn cleared(table: &str, row: &Object) -> Made<Object> {
    let sealed: Vec<&str> = sealed_columns()
        .into_iter()
        .filter(|(of, _, _)| *of == table)
        .map(|(_, column, _)| column)
        .collect();
    let ring = keys()?;
    let mut out = row.clone();
    for column in sealed {
        if let Some(Value::Str(text)) = row.get(column) {
            out.insert(column, Value::Str(open_field(&ring, text)?));
        }
    }
    Ok(out)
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

fn take(store: &Store, back: &TakeBack<'_>) -> Result<Option<i64>, StoreError> {
    write(store, |w| take_back_row(w, back))
}

/// How many rows each table of the database holds
fn counts(db: &Connection) -> Made<Vec<(&'static str, i64)>> {
    declared()
        .into_iter()
        .map(|(table, _)| Ok((table, count(db, &format!("SELECT COUNT(*) FROM {table}"))?)))
        .collect()
}

/// The tables whose rows a removal kept as they were stored (`sync._put_back`): a phone's note holds the others' in the
/// clear
const AS_STORED: [Table; 3] = [Table::Events, Table::Series, Table::Results];

/// Every row 0.4.2 left in every one of the tables goes back as it was, over itself, and no table gains or loses a row:
/// a removal's byte for byte, a note's with the same said, sealed anew
#[test]
fn take_back_row_is_the_row_that_was() -> Done {
    let (store, db) = recorded_store("undo_recorded")?;
    let before = counts(&db)?;
    let mut kept = Vec::new();
    for table in Table::ALL {
        let found = rows(&db, table.as_str(), "profile_id IS NOT NULL")?;
        assert!(!found.is_empty(), "{}", table.as_str());
        kept.push((*table, found));
    }
    for (table, found) in kept {
        for was in found {
            let name = table.as_str();
            let id = number(&was, "id").ok_or("no id")?;
            let profile = ProfileId(number(&was, "profile_id").ok_or("no profile")?);
            let as_stored = AS_STORED.contains(&table);
            let given = if as_stored {
                was.clone()
            } else {
                cleared(name, &was)?
            };
            let asked = TakeBack {
                profile,
                instead: Some(id),
                ..back(table, &given)
            };
            // but for the receiver's secret, which is not put back
            let secret =
                matches!(was.get("key"), Some(Value::Str(key)) if key == "_watch.receiver");
            let wanted = (!secret || table != Table::Settings).then_some(id);
            assert_eq!(take(&store, &asked)?, wanted, "{name}");
            assert_eq!(counts(&db)?, before, "{name} {id}");
            let now = row(&db, name, id)?.ok_or("not there")?;
            if as_stored {
                assert!(now == was, "{name} {id}");
            } else {
                assert!(cleared(name, &now)? == given, "{name} {id}");
            }
        }
    }
    Ok(())
}

/// Only the row's own number, on a row of the owner's, is over itself
#[test]
fn another_number_takes_the_place_and_anothers_is_left() -> Done {
    let (_, store, db) = new_store("undo_not_itself")?;
    db.execute_batch(
        "INSERT INTO journal(id, profile_id, body, created_name, created)
             VALUES(5, 2, 'theirs', 'v', 0), (8, 1, 'mine', 'u', 0);",
    )?;
    let given = entry(&[("id", int(6))]);
    let asked = TakeBack {
        instead: Some(8),
        ..back(Table::Journal, &given)
    };
    assert_eq!(take(&store, &asked)?, Some(6));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal WHERE id = 8")?, 0);
    let given = entry(&[]);
    let asked = TakeBack {
        instead: Some(5),
        ..back(Table::Journal, &given)
    };
    let id = take(&store, &asked)?.ok_or("left out")?;
    assert_ne!(id, 5);
    assert_eq!(opened(&db, "journal", "body", id)?, "{\"what\":\"one\"}");
    assert_eq!(
        stored(&db, "journal", "body", 5)?,
        Cell::Text("theirs".to_owned())
    );
    Ok(())
}

/// A row put back over itself keeps what hangs on it, and where the table won't take it stays as it was
#[test]
fn a_row_put_back_over_itself_is_changed_where_it_is() -> Done {
    let (_, store, db) = new_store("undo_in_place")?;
    db.execute_batch(
        "INSERT INTO journal(id, profile_id, body, created_name, created) VALUES(5, 1, 'now', 'u', 0);
         INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created)
             VALUES(1, 5, 'f.jpg', 'jpeg', 1, 1);",
    )?;
    let refused = entry(&[("created_name", Value::Null)]);
    let no_value = entry(&[("created", Value::Array(Vec::new()))]);
    for given in [&refused, &no_value] {
        let asked = TakeBack {
            instead: Some(5),
            ..back(Table::Journal, given)
        };
        assert_eq!(take(&store, &asked)?, None);
        assert_eq!(
            stored(&db, "journal", "body", 5)?,
            Cell::Text("now".to_owned())
        );
    }
    let given = entry(&[]);
    let asked = TakeBack {
        instead: Some(5),
        ..back(Table::Journal, &given)
    };
    assert_eq!(take(&store, &asked)?, Some(5));
    assert_eq!(opened(&db, "journal", "body", 5)?, "{\"what\":\"one\"}");
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal_photos")?, 1);
    Ok(())
}

fn object(pairs: &[(&'static str, Value)]) -> Object {
    let mut object = Object::new();
    for (key, value) in pairs {
        object.insert(*key, value.clone());
    }
    object
}

fn int(number: i64) -> Value {
    Value::Int(Int::Small(number))
}

fn text(text: &str) -> Value {
    Value::Str(text.to_owned())
}

/// A journal entry as a note holds it
fn entry(more: &[(&'static str, Value)]) -> Object {
    let mut row = object(&[
        ("id", int(5)),
        ("profile_id", int(1)),
        ("body", text("{\"what\":\"one\"}")),
        ("created_by", int(1)),
        ("created_name", text("u")),
        ("created", int(10)),
    ]);
    for (key, value) in more {
        row.insert(*key, value.clone());
    }
    row
}

/// An event of profile 1's import 3, as a removal keeps it
fn event(body: &str) -> Object {
    object(&[
        ("id", int(5)),
        ("profile_id", int(1)),
        ("import_id", int(3)),
        ("body", text(body)),
    ])
}

const AN_IMPORT: &str =
    "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(3, 1, 0, 'upload', 'x')";

/// A row sealed with a key that is not the store's any more goes back as it was
#[test]
fn what_no_key_opens_goes_back_as_stored() -> Done {
    let (_, store, db) = new_store("undo_other_key")?;
    db.execute_batch(AN_IMPORT)?;
    let other = format!("enc:1:{}", "A".repeat(64));
    for stored_text in [other.as_str(), "enc:1:AAAA"] {
        let given = event(stored_text);
        let asked = TakeBack {
            instead: Some(5),
            ..back(Table::Events, &given)
        };
        assert_eq!(take(&store, &asked)?, Some(5));
        assert_eq!(
            stored(&db, "events", "body", 5)?,
            Cell::Text(stored_text.to_owned())
        );
    }
    Ok(())
}

/// Nothing is written in the clear where it is kept sealed, nor sealed twice
#[test]
fn clear_and_sealed_are_not_taken_for_each_other() -> Done {
    let (_, store, db) = new_store("undo_mistaken")?;
    db.execute_batch(AN_IMPORT)?;
    let plain = event("in the clear");
    for table in AS_STORED {
        assert_eq!(
            take(&store, &back(table, &plain)),
            Err(StoreError::Constraint),
            "{}",
            table.as_str()
        );
    }
    let sealed = seal_field(keys()?.current(), "{}")?;
    let twice = entry(&[("body", text(&sealed))]);
    assert_eq!(
        take(&store, &back(Table::Journal, &twice)),
        Err(StoreError::Constraint)
    );
    assert_eq!(count(&db, "SELECT COUNT(*) FROM events")?, 0);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 0);
    Ok(())
}

#[test]
fn a_row_from_the_clear_is_sealed() -> Done {
    let (_, store, db) = new_store("undo_sealed")?;
    let given = entry(&[]);
    assert_eq!(take(&store, &back(Table::Journal, &given))?, Some(5));
    assert_eq!(opened(&db, "journal", "body", 5)?, "{\"what\":\"one\"}");
    db.execute_batch(AN_IMPORT)?;
    let odd = entry(&[("id", int(6)), ("body", int(3))]);
    let mut stored_odd = event("");
    stored_odd.insert("body", int(3));
    for (table, given) in [(Table::Journal, &odd), (Table::Events, &stored_odd)] {
        assert_eq!(
            take(&store, &back(table, given)),
            Err(StoreError::Constraint)
        );
    }
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 1);
    Ok(())
}

#[test]
fn a_number_taken_again_is_left_to_its_row() -> Done {
    let (_, store, db) = new_store("undo_taken")?;
    db.execute_batch(
        "INSERT INTO journal(id, profile_id, body, created_name, created)
         VALUES(5, 2, 'theirs', 'v', 0)",
    )?;
    let given = entry(&[]);
    let id = take(&store, &back(Table::Journal, &given))?.ok_or("left out")?;
    assert_ne!(id, 5);
    assert_eq!(
        stored(&db, "journal", "body", 5)?,
        Cell::Text("theirs".to_owned())
    );
    assert_eq!(opened(&db, "journal", "body", id)?, "{\"what\":\"one\"}");
    // with no number of its own, SQLite gives one
    let mut given = entry(&[]);
    given.remove("id");
    assert!(take(&store, &back(Table::Journal, &given))?.is_some());
    Ok(())
}

#[test]
fn a_row_goes_back_only_into_its_own_profile() -> Done {
    let (_, store, db) = new_store("undo_profile")?;
    db.execute_batch(
        "INSERT INTO journal(id, profile_id, body, created_name, created)
         VALUES(7, 2, 'theirs', 'v', 0), (8, 1, 'mine', 'u', 0)",
    )?;
    let theirs = entry(&[("profile_id", int(2))]);
    let unknown = entry(&[("nothing", int(1))]);
    let quoted = entry(&[("body\" FROM users --", int(1))]);
    for given in [&theirs, &unknown, &quoted] {
        let asked = TakeBack {
            instead: Some(8),
            ..back(Table::Journal, given)
        };
        assert_eq!(take(&store, &asked), Err(StoreError::Constraint));
    }
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 2);
    // one that names no profile is this one's, and another's row is not removed for it
    let mut given = entry(&[]);
    given.remove("profile_id");
    let asked = TakeBack {
        instead: Some(7),
        ..back(Table::Journal, &given)
    };
    assert_eq!(take(&store, &asked)?, Some(5));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal WHERE id = 7")?, 1);
    assert_eq!(
        count(&db, "SELECT profile_id FROM journal WHERE id = 5")?,
        1
    );
    Ok(())
}

#[test]
fn a_row_the_table_wont_take_is_left_out_and_the_other_stays() -> Done {
    let (_, store, db) = new_store("undo_left_out")?;
    db.execute_batch(
        "INSERT INTO journal(id, profile_id, body, created_name, created)
         VALUES(8, 1, 'mine', 'u', 0), (9, 2, 'theirs', 'v', 0)",
    )?;
    let none = entry(&[("created_name", Value::Null)]);
    let list = entry(&[("created", Value::Array(Vec::new()))]);
    for given in [&none, &list] {
        let asked = TakeBack {
            instead: Some(8),
            ..back(Table::Journal, given)
        };
        assert_eq!(take(&store, &asked)?, None);
    }
    // a photo of an entry that is gone, and of another profile's
    for (of, taken) in [(99, false), (9, false), (8, true)] {
        let photo = object(&[
            ("profile_id", int(1)),
            ("entry_id", int(of)),
            ("file", text("f.jpg")),
            ("type", text("jpeg")),
            ("bytes", int(1)),
            ("created", int(1)),
        ]);
        let made = take(&store, &back(Table::JournalPhotos, &photo))?;
        assert_eq!(made.is_some(), taken, "{of}");
    }
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 2);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal_photos")?, 1);
    Ok(())
}

#[test]
fn what_it_names_and_is_gone_is_left_empty() -> Done {
    let (_, store, db) = new_store("undo_set_null")?;
    db.execute_batch(
        "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(3, 2, 0, 'upload', 'x'), (4, 1, 0, 'upload', 'x')",
    )?;
    let given = entry(&[("created_by", int(77)), ("changed_by", int(2))]);
    assert_eq!(take(&store, &back(Table::Journal, &given))?, Some(5));
    let kept = "SELECT COUNT(*) FROM journal WHERE created_by IS NULL AND changed_by = 2";
    assert_eq!(count(&db, kept)?, 1);
    // another profile's import is not this one's to name
    for (import, named) in [(3, None), (4, Some(4)), (99, None)] {
        let request = object(&[
            ("profile_id", int(1)),
            ("body", text("{}")),
            ("import_id", int(import)),
            ("created_name", text("u")),
            ("created", int(1)),
        ]);
        let asked = back(Table::RecordsRequests, &request);
        let id = take(&store, &asked)?.ok_or("left out")?;
        let now = row(&db, "records_requests", id)?.ok_or("not there")?;
        assert_eq!(number(&now, "import_id"), named, "{import}");
    }
    Ok(())
}

/// A value no column holds leaves the row out, also in a column that may be empty; so does a number that is none
#[test]
fn a_value_no_column_holds_is_not_made_empty() -> Done {
    let (_, store, db) = new_store("undo_no_value")?;
    let list = entry(&[("changed_by", Value::Array(Vec::new()))]);
    let odd = entry(&[("id", text("five"))]);
    for given in [&list, &odd] {
        assert_eq!(take(&store, &back(Table::Journal, given))?, None);
    }
    assert_eq!(count(&db, "SELECT COUNT(*) FROM journal")?, 0);
    Ok(())
}

/// A `key` of "units" makes a row a person's in the settings alone
#[test]
fn another_tables_key_is_nothing_to_the_person() -> Done {
    let (_, store, db) = new_store("undo_doc_key")?;
    let details = object(&[
        ("profile_id", int(1)),
        ("key_hash", text("h")),
        ("key", text("units")),
        ("body", text("{}")),
        ("created", int(1)),
    ]);
    assert!(take(&store, &back(Table::DocCatalog, &details))?.is_some());
    assert_eq!(count(&db, "SELECT profile_id FROM doc_catalog")?, 1);
    Ok(())
}

#[test]
fn a_private_item_and_its_place_go_back() -> Done {
    let (_, store, db) = new_store("undo_item")?;
    let item = |private_to| {
        object(&[
            ("id", int(40)),
            ("prep_id", Value::Null),
            ("profile_id", int(1)),
            ("private_to", int(private_to)),
            ("position", int(17)),
            ("body", text("{}")),
            ("created_by", int(1)),
            ("created_name", text("u")),
            ("created", int(1)),
        ])
    };
    let gone = item(77);
    // a private item of an account that is gone is not made anyone's
    assert_eq!(take(&store, &back(Table::VisitPrepItems, &gone))?, None);
    let mine = item(1);
    assert_eq!(take(&store, &back(Table::VisitPrepItems, &mine))?, Some(40));
    let now = row(&db, "visit_prep_items", 40)?.ok_or("not there")?;
    assert_eq!(number(&now, "private_to"), Some(1));
    assert_eq!(number(&now, "position"), Some(17));
    Ok(())
}

fn setting(more: &[(&'static str, Value)]) -> Object {
    let mut row = object(&[
        ("id", int(3)),
        ("key", text("cycle.kind")),
        ("profile_id", int(1)),
        ("user_id", Value::Null),
        ("value", Value::Null),
        ("sealed", text("\"on\"")),
        ("changed", int(1)),
        ("changed_by", Value::Null),
    ]);
    for (key, value) in more {
        row.insert(*key, value.clone());
    }
    row
}

#[test]
fn a_sealed_setting_never_comes_back_in_the_clear() -> Done {
    let (_, store, db) = new_store("undo_setting")?;
    let given = setting(&[]);
    assert_eq!(take(&store, &back(Table::Settings, &given))?, Some(3));
    assert_eq!(opened(&db, "settings", "sealed", 3)?, "\"on\"");
    let asked = |row| TakeBack {
        instead: Some(3),
        ..back(Table::Settings, row)
    };
    // plain in its place
    let plain = setting(&[("value", text("\"on\"")), ("sealed", Value::Null)]);
    assert_eq!(take(&store, &asked(&plain)), Err(StoreError::Constraint));
    assert_eq!(opened(&db, "settings", "sealed", 3)?, "\"on\"");
    Ok(())
}

/// The phone upload secret ends with its maker's access, so no undo brings one back
#[test]
fn the_receivers_secret_is_not_put_back() -> Done {
    let (_, store, db) = new_store("undo_receiver")?;
    db.execute_batch(
        "INSERT INTO settings(id, key, profile_id, sealed, changed) VALUES(8, 'other', 1, 'x', 0)",
    )?;
    let secret = setting(&[("key", text("_watch.receiver"))]);
    let asked = TakeBack {
        instead: Some(8),
        ..back(Table::Settings, &secret)
    };
    assert_eq!(take(&store, &asked)?, None);
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 1);
    let source = fs::read_to_string(manifest().join("../../server/watch_keys.py"))?;
    assert!(source.contains("\nKEY = \"_watch.receiver\""));
    Ok(())
}

#[test]
fn a_profiles_setting_names_no_account() -> Done {
    let (_, store, db) = new_store("undo_setting_owner")?;
    let given = setting(&[("user_id", int(2))]);
    assert_eq!(take(&store, &back(Table::Settings, &given))?, Some(3));
    let theirs = "SELECT COUNT(*) FROM settings WHERE profile_id = 1 AND user_id IS NULL";
    assert_eq!(count(&db, theirs)?, 1);
    Ok(())
}

#[test]
fn the_units_an_import_brought_are_the_persons() -> Done {
    let (_, store, db) = new_store("undo_units")?;
    let units = setting(&[
        ("key", text("units")),
        ("profile_id", Value::Null),
        ("value", text("\"us\"")),
        ("sealed", Value::Null),
    ]);
    let nobody = back(Table::Settings, &units);
    assert_eq!(take(&store, &nobody), Err(StoreError::Constraint));
    let person = TakeBack {
        person: Some(UserId(2)),
        ..back(Table::Settings, &units)
    };
    assert_eq!(take(&store, &person)?, Some(3));
    let theirs = "SELECT COUNT(*) FROM settings WHERE user_id = 2 AND profile_id IS NULL AND value = '\"us\"'";
    assert_eq!(count(&db, theirs)?, 1);
    // it takes the place of the person's own row, and of no other account's
    let again = TakeBack {
        instead: Some(3),
        ..person
    };
    assert_eq!(take(&store, &again)?, Some(3));
    let other = TakeBack {
        instead: Some(3),
        person: Some(UserId(1)),
        ..back(Table::Settings, &units)
    };
    assert_ne!(take(&store, &other)?, Some(3));
    assert_eq!(count(&db, "SELECT COUNT(*) FROM settings")?, 2);
    Ok(())
}

#[test]
fn a_note_is_its_uploads() -> Done {
    let (_, store, db) = new_store("undo_note")?;
    db.execute_batch(
        "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(3, 1, 0, 'upload', 'x'), (4, 1, 0, 'build', 'x')",
    )?;
    let kept = Kept(parsed("{\"brought\":{},\"named\":{\"1\":\"Caf\u{e9}\"}}")?);
    write(&store, |w| {
        assert!(note(w, ONE, 3, Some(&kept))?);
        assert!(note(w, ONE, 4, Some(&kept))?);
        assert!(!note(w, TWO, 3, None)?);
        assert!(!note(w, ONE, 9, Some(&kept))?);
        Ok(())
    })?;
    assert_eq!(
        opened(&db, "imports", "note", 3)?,
        "{\"brought\":{},\"named\":{\"1\":\"Caf\u{e9}\"}}"
    );
    let asked = |profile, import| read(&store, |r| noted(r, profile, import));
    assert!(asked(ONE, 3)?.ok_or("none")? == kept);
    for (profile, import) in [(TWO, 3), (ONE, 4), (ONE, 9)] {
        assert!(asked(profile, import)?.is_none());
    }
    let unread = StoreError::Body {
        table: "imports",
        column: "note",
    };
    for (spoilt, _) in spoilt() {
        set(&db, "imports", "note", 3, spoilt.clone())?;
        match spoilt {
            Cell::Text(text) if text.is_empty() => assert!(asked(ONE, 3)?.is_none()),
            _ => assert_eq!(asked(ONE, 3).err(), Some(unread.clone())),
        }
    }
    write(&store, |w| note(w, ONE, 3, None))?;
    assert!(asked(ONE, 3)?.is_none());
    Ok(())
}

#[test]
fn what_was_changed_and_taken_out_is_the_profiles_own() -> Done {
    let (_, store, db) = new_store("undo_changes")?;
    db.execute_batch(
        "INSERT INTO imports(id, profile_id, at, origin, format)
             VALUES(3, 1, 0, 'upload', 'x'), (4, 1, 0, 'upload', 'x'), (5, 2, 0, 'upload', 'x');
         INSERT INTO events(id, profile_id, import_id, body) VALUES(1, 1, 3, 'b'), (2, 2, 5, 'b');
         INSERT INTO sync_changes(id, import_id, event_id, meta_import, previous)
             VALUES(1, 3, 1, NULL, 'p'), (2, 4, 1, NULL, 'p'), (3, 4, NULL, 3, 'p'), (4, 5, 2, NULL, 'p');
         INSERT INTO sync_removed(id, import_id, home_import, what, row)
             VALUES(1, 3, 3, 'event', 'r'), (2, 5, 5, 'series', 'r'), (3, 3, 3, 'meta', 'r');",
    )?;
    let changes = |profile, changed| -> Made<Vec<i64>> {
        let found = read(&store, |r| previous(r, profile, changed))?;
        Ok(found
            .into_iter()
            .map(|row| row.map(|row| row.id))
            .collect::<Result<_, _>>()?)
    };
    assert_eq!(changes(ONE, Changed::ByImport(4))?, [2, 3]);
    assert_eq!(changes(ONE, Changed::OfEvent(1))?, [1, 2]);
    assert_eq!(changes(ONE, Changed::OfImport(3))?, [3]);
    assert_eq!(changes(ONE, Changed::ByImport(5))?, Vec::<i64>::new());
    assert_eq!(changes(ONE, Changed::OfEvent(2))?, Vec::<i64>::new());
    assert_eq!(changes(TWO, Changed::OfImport(3))?, Vec::<i64>::new());
    assert_eq!(changes(TWO, Changed::ByImport(5))?, [4]);
    let taken = |profile, import| -> Made<Vec<i64>> {
        let found = read(&store, |r| removed(r, profile, import))?;
        Ok(found
            .into_iter()
            .map(|row| row.map(|row| row.id))
            .collect::<Result<_, _>>()?)
    };
    assert_eq!(taken(ONE, 3)?, [1, 3]);
    assert_eq!(taken(ONE, 5)?, Vec::<i64>::new());
    assert_eq!(taken(TWO, 5)?, [2]);
    // a damaged row is an error in its place
    db.execute_batch("PRAGMA foreign_keys = OFF")?;
    set(&db, "sync_removed", "home_import", 1, Cell::Blob(vec![0]))?;
    let found = read(&store, |r| removed(r, ONE, 3))?;
    assert_eq!(found.len(), 2);
    assert!(found[0].is_err() && found[1].is_ok());
    Ok(())
}

/// What 0.4.2 kept of the records a sync changed is read as it wrote it
#[test]
fn the_recorded_changes_are_read() -> Done {
    let (store, db) = recorded_store("undo_recorded_changes")?;
    let mut texts: Vec<String> = recorded("sync_changes.previous")?
        .into_iter()
        .map(|(_, text)| text)
        .collect();
    let mut statement = db.prepare(
        "SELECT i.profile_id, c.import_id FROM sync_changes c JOIN imports i ON i.id = c.import_id GROUP BY 1, 2",
    )?;
    let of = statement
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?
        .collect::<Result<Vec<(i64, i64)>, _>>()?;
    let mut found = Vec::new();
    for (profile, import) in of {
        read(&store, |r| {
            for row in previous(r, ProfileId(profile), Changed::ByImport(import))? {
                let kept = r.open(&row?.previous).map_err(|_| StoreError::Damaged)?;
                found.push(pycompat::json::write(&kept.0, STYLE));
            }
            Ok(())
        })?;
    }
    assert_eq!(
        found.len() as i64,
        count(&db, "SELECT COUNT(*) FROM sync_changes")?
    );
    // the recorder lists a sample of the column's values
    texts.retain(|text| !found.contains(text));
    assert_eq!(texts, Vec::<String>::new());
    Ok(())
}

const STYLE: pycompat::json::Style = pycompat::json::Style {
    ascii: false,
    sort_keys: false,
    compact: true,
};
