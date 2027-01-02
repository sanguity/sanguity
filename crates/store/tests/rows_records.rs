//! The records' rows: written and read as 0.4.2 keeps them, each profile's kept to itself

use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::fs;
use std::path::{Path, PathBuf};

use pycompat::json::{self, Value};
use rusqlite::types::Value as Cell;
use rusqlite::{Connection, params};
use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::rows::ProfileId;
use store::rows::install::sync_changes;
use store::rows::records::{
    csv_maps, document_text, documents, edits, edits_of_target, events, imports, labmap_changes,
    labmaps, latest_seen, look_marks, results, same_results, series, sizes, sync_removed,
    unit_choices,
};
use store::rows::{declared, sealed_columns};
use store::schema::Version;
use store::sealed::{Kept, KeptSpaced, Unread};
use store::tx::{Read, Write};
use store::undo::What;
use vault::key::{DataKey, Keyring};
use vault::seal::open_field;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

const RECORDS: [&str; 15] = [
    "events",
    "series",
    "results",
    "imports",
    "documents",
    "document_text",
    "edits",
    "same_results",
    "labmaps",
    "labmap_changes",
    "look_marks",
    "csv_maps",
    "unit_choices",
    "latest_seen",
    "sync_removed",
];

/// The tables of what people entered, which tests/rows_entries.rs holds to the rest
const ENTRIES: [&str; 21] = [
    "journal",
    "journal_photos",
    "journal_spots",
    "med_entries",
    "med_doses",
    "med_reminders",
    "med_supply",
    "family_entries",
    "followups",
    "insurance_plans",
    "cost_plans",
    "cost_bills",
    "cost_marks",
    "claim_appeals",
    "records_requests",
    "visit_preps",
    "visit_prep_items",
    "doc_catalog",
    "doc_tags",
    "doc_links",
    "doc_rules",
];

/// The sealed columns of the records' tables
fn sealed_of_records() -> BTreeSet<(&'static str, &'static str)> {
    let columns = sealed_columns().into_iter();
    let ours: Vec<_> = columns.filter(|(t, ..)| RECORDS.contains(t)).collect();
    let set: BTreeSet<_> = ours.iter().map(|(t, c, _)| (*t, *c)).collect();
    assert_eq!(set.len(), ours.len());
    set
}

fn manifest() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

fn keys() -> Made<Keyring> {
    let key = fs::read(manifest().join("tests/data/recorded/key"))?;
    Ok(Keyring::parse(&key)?)
}

fn parsed(text: &str) -> Made<Value> {
    let options = json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

fn kept(text: &str) -> Made<Kept> {
    Ok(Kept(parsed(text)?))
}

fn spaced(text: &str) -> Made<KeptSpaced> {
    Ok(KeptSpaced(parsed(text)?))
}

/// A new store with two profiles, an account and a connection of profile 1's, and another program's connection to it
fn new_store(test: &str) -> Made<(PathBuf, Store, Connection)> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("rows")
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST))?;
    let other = Connection::open(data.join("sanguity.db"))?;
    other.execute_batch(
        "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
         INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0);
         INSERT INTO connections(id, profile_id, source, issuer, fhir_base, state, created)
             VALUES(1, 1, 's', 'i', 'f', 'disconnected', 0);",
    )?;
    Ok((data, store, other))
}

fn write<T>(
    store: &Store,
    f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
}

fn read<T>(
    store: &Store,
    f: impl FnOnce(&Read<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    store.read(f)
}

/// Each table's rows as stored, every column of each
fn whole(db: &Connection) -> Made<BTreeMap<&'static str, Vec<Vec<Cell>>>> {
    let mut found = BTreeMap::new();
    for table in RECORDS {
        let mut statement = db.prepare(&format!("SELECT * FROM {table} ORDER BY rowid"))?;
        let columns = statement.column_count();
        let rows = statement
            .query_map([], |row| (0..columns).map(|i| row.get(i)).collect())?
            .collect::<Result<Vec<Vec<Cell>>, _>>()?;
        found.insert(table, rows);
    }
    Ok(found)
}

fn stored(db: &Connection, table: &str, column: &str, rowid: i64) -> Made<Cell> {
    let sql = format!("SELECT \"{column}\" FROM {table} WHERE rowid = ?1");
    Ok(db.query_row(&sql, [rowid], |row| row.get(0))?)
}

fn set(db: &Connection, table: &str, column: &str, rowid: i64, value: Cell) -> Done {
    let sql = format!("UPDATE {table} SET \"{column}\" = ?1 WHERE rowid = ?2");
    assert_eq!(db.execute(&sql, params![value, rowid])?, 1);
    Ok(())
}

/// The plaintext of what is stored there
fn opened(db: &Connection, table: &str, column: &str, rowid: i64) -> Made<String> {
    let Cell::Text(text) = stored(db, table, column, rowid)? else {
        return Err(format!("{table}.{column} holds no text").into());
    };
    Ok(open_field(&keys()?, &text)?)
}

fn new_import(meta: Option<&Kept>) -> imports::New<'_> {
    imports::New {
        id: None,
        at: 5,
        origin: "upload",
        format: "sanguity-data",
        meta,
        synced: None,
        connection_id: None,
        note: None,
        name: None,
        created_by: Some(1),
    }
}

fn new_event<'g>(import_id: i64, body: &'g Kept) -> events::New<'g> {
    events::New {
        id: None,
        import_id,
        body,
        detail: None,
        cost: None,
        cost_seq: None,
        key_hash: Some("h"),
    }
}

/// One row in every table, profile 1's: each has rowid 1
fn one_of_each(store: &Store) -> Done {
    let body = kept(r#"{"k":"é","unknown":[1]}"#)?;
    let map = spaced(r#"{"name":"é"}"#)?;
    let words = "é".to_owned();
    write(store, |w| {
        let import = imports::insert(
            w,
            ProfileId(1),
            &imports::New {
                connection_id: Some(1),
                note: Some(&body),
                name: Some(&words),
                ..new_import(Some(&body))
            },
        )?;
        events::insert(
            w,
            ProfileId(1),
            &events::New {
                detail: Some(&body),
                cost: Some(&body),
                cost_seq: Some(0),
                ..new_event(import, &body)
            },
        )?;
        let of_series = series::insert(
            w,
            ProfileId(1),
            &series::New {
                id: None,
                import_id: import,
                body: &body,
                key_hash: None,
            },
        )?;
        results::insert(
            w,
            ProfileId(1),
            &results::New {
                id: None,
                import_id: import,
                series_id: of_series,
                body: &body,
            },
        )?;
        documents::insert(
            w,
            ProfileId(1),
            &documents::New {
                id: "d1",
                path: &words,
                ext: "pdf",
                import_id: Some(import),
                sha: None,
                rules_run: 0,
            },
        )?;
        document_text::insert(
            w,
            ProfileId(1),
            &document_text::New {
                doc_id: "d1",
                state: "found",
                source: Some("ocr"),
                why: None,
                pages: Some(1),
                read: Some(1),
                capped: None,
                langs: Some("eng"),
                tries: 1,
                at: 5,
                body: Some(&words),
            },
        )?;
        edits::insert(
            w,
            ProfileId(1),
            &edits::New {
                id: None,
                target: "t",
                target_key: &words,
                action: "hide",
                other: None,
                other_key: Some(&words),
                value: Some(&body),
                created_by: Some(1),
                at: 5,
            },
        )?;
        same_results::insert(
            w,
            ProfileId(1),
            &same_results::New {
                id: None,
                pair: "p",
                a_key: &words,
                b_key: &words,
                same: 1,
                value: Some(&body),
                created_by: None,
                at: 5,
            },
        )?;
        labmaps::insert(
            w,
            Some(ProfileId(1)),
            &labmaps::New {
                id: None,
                lookup: "l",
                importer: "csv",
                source: &map,
                target: Some(&words),
                created_by: None,
                created_name: "u",
                created: 5,
                changed_by: None,
                changed_name: None,
                changed: None,
                import_id: Some(import),
                used: None,
                checked: None,
            },
        )?;
        labmap_changes::insert(
            w,
            ProfileId(1),
            &labmap_changes::New {
                id: None,
                series: 0,
                value: &map,
                created_by: None,
                at: 5,
            },
        )?;
        look_marks::insert(
            w,
            ProfileId(1),
            &look_marks::New {
                id: None,
                kind: "date_ok",
                target: "t",
                value: &body,
                created: 5,
                created_by: None,
            },
        )?;
        csv_maps::insert(
            w,
            ProfileId(1),
            &csv_maps::New {
                id: None,
                lookup: "l",
                mapping: &body,
                import_id: None,
                used: 0,
                created: 5,
                created_by: None,
            },
        )?;
        unit_choices::insert(
            w,
            ProfileId(1),
            &unit_choices::New {
                id: None,
                lookup: "l",
                value: &body,
                import_id: None,
                used: 0,
                created: 5,
                created_by: None,
                changed: None,
                changed_by: None,
            },
        )?;
        latest_seen::insert(
            w,
            ProfileId(1),
            &latest_seen::New {
                user_id: 1,
                import_id: import,
                at: 5,
            },
        )?;
        sync_removed::insert(
            w,
            ProfileId(1),
            &sync_removed::New {
                id: None,
                import_id: import,
                home_import: import,
                what: What::Event,
                row: &body,
            },
        )?;
        Ok(())
    })?;
    Ok(())
}

/// How many rows each table's `of_profile` gives
fn counts(read: &Read<'_>, profile: i64) -> Result<Vec<usize>, StoreError> {
    macro_rules! count {
        ($($table:ident),+) => {
            vec![$({
                let rows = $table::of_profile(read, ProfileId(profile).into())?;
                rows.collect::<Result<Vec<_>, _>>()?.len()
            }),+]
        };
    }
    Ok(count!(
        events,
        series,
        results,
        imports,
        documents,
        document_text,
        edits,
        same_results,
        labmaps,
        labmap_changes,
        look_marks,
        csv_maps,
        unit_choices,
        latest_seen,
        sync_removed
    ))
}

#[test]
fn each_declared_table_has_the_schemas_columns() -> Done {
    let (_, _store, db) = new_store("columns")?;
    let mut tables = declared();
    // the other groups' are rows_install.rs's to hold to the schema
    tables.retain(|(table, _)| RECORDS.contains(table) || ENTRIES.contains(table));
    let names: BTreeSet<&str> = tables.iter().map(|(table, _)| *table).collect();
    assert_eq!(names, RECORDS.into_iter().chain(ENTRIES).collect());
    for (table, columns) in tables {
        let mut statement = db.prepare("SELECT name FROM pragma_table_info(?1)")?;
        let there = statement
            .query_map([table], |row| row.get::<_, String>(0))?
            .collect::<Result<BTreeSet<_>, _>>()?;
        let mut declared: BTreeSet<String> = columns.iter().map(|&c| c.to_owned()).collect();
        assert_eq!(declared.len(), columns.len(), "{table}");
        // the key of a table that has no column for one
        declared.remove("rowid");
        assert_eq!(declared, there, "{table}");
    }
    Ok(())
}

#[test]
fn the_sealed_columns_are_those_0_4_2_seals() -> Done {
    let source = fs::read_to_string(manifest().join("../../server/atrest.py"))?;
    let (_, list) = source.split_once("\nFIELDS = (").ok_or("no FIELDS")?;
    let (list, _) = list.split_once("\n\n").ok_or("no end")?;
    // the names in quotes, three to a column: its table, its key and itself
    let code: String = list
        .lines()
        .map(|line| line.split('#').next().unwrap_or_default())
        .collect();
    let names: Vec<&str> = code.split('"').skip(1).step_by(2).collect();
    assert_eq!(names.len(), 3 * 70);
    let python: BTreeSet<(&str, &str)> = names
        .chunks(3)
        .filter(|of| RECORDS.contains(&of[0]))
        .map(|of| (of[0], of[2]))
        .collect();
    assert_eq!(sealed_of_records(), python);
    Ok(())
}

#[test]
fn every_table_gives_back_what_was_put_in() -> Done {
    let (_, store, db) = new_store("back")?;
    one_of_each(&store)?;
    let put = kept(r#"{"k":"é","unknown":[1]}"#)?;
    read(&store, |r| {
        assert_eq!(counts(r, 1)?, vec![1; 15]);
        let event = events::get(r, ProfileId(1), 1)?.expect("the event");
        assert_eq!((event.id, event.profile_id, event.import_id), (1, 1, 1));
        assert_eq!(event.cost_seq, Some(0));
        assert_eq!(event.key_hash.as_deref(), Some("h"));
        assert_eq!(r.open(&event.body), Ok(put));
        assert!(event.cost.is_some() && event.detail.is_some());
        let import = imports::get(r, ProfileId(1), 1)?.expect("the import");
        assert_eq!((import.at, import.synced), (5, None));
        assert_eq!(import.origin, "upload");
        assert_eq!(import.connection_id, Some(1));
        let name = import.name.expect("a name");
        assert_eq!(r.open(&name), Ok("é".to_owned()));
        let document = documents::get(r, ProfileId(1), "d1")?.expect("the document");
        assert_eq!((document.id.as_str(), document.ext.as_str()), ("d1", "pdf"));
        let text = document_text::get(r, ProfileId(1), "d1")?.expect("its words");
        assert_eq!((text.pages, text.read, text.why), (Some(1), Some(1), None));
        assert!(latest_seen::get(r, ProfileId(1), 1)?.is_some());
        let removed = sync_removed::get(r, ProfileId(1), 1)?.expect("the removed row");
        assert_eq!(removed.what, What::Event);
        Ok(())
    })?;
    // the database holds them sealed, each in its column's style
    assert_eq!(
        opened(&db, "events", "body", 1)?,
        r#"{"k":"é","unknown":[1]}"#
    );
    assert_eq!(opened(&db, "labmaps", "source", 1)?, r#"{"name": "é"}"#);
    assert_eq!(opened(&db, "imports", "name", 1)?, "é");
    Ok(())
}

#[test]
fn read_then_written_is_the_same_text() -> Done {
    let (_, store, db) = new_store("recorded")?;
    one_of_each(&store)?;
    let full = fs::read_to_string(manifest().join("tests/data/recorded/full.json"))?;
    let Value::Object(full) = parsed(&full)? else {
        panic!("no object");
    };
    let Some(Value::Object(texts)) = full.get("texts") else {
        panic!("no texts");
    };
    let mut done = BTreeSet::new();
    macro_rules! again {
        ($table:ident, $column:ident, $change:ident, $key:expr, |$sealed:ident| $of:expr) => {{
            let name = concat!(stringify!($table), ".", stringify!($column));
            let Some(Value::Object(of)) = texts.get(name) else {
                panic!("{name} is not recorded");
            };
            let Some(Value::Array(values)) = of.get("values") else {
                panic!("{name} has no values");
            };
            for value in values {
                let Value::Object(value) = value else {
                    panic!("no object");
                };
                let (Some(Value::Str(was)), Some(Value::Str(text))) =
                    (value.get("stored"), value.get("text"))
                else {
                    panic!("no texts");
                };
                set(
                    &db,
                    stringify!($table),
                    stringify!($column),
                    1,
                    Cell::Text(was.clone()),
                )?;
                write(&store, |w| {
                    let row = $table::get(w, ProfileId(1).into(), $key)?.expect("the row");
                    let $sealed = row.$column;
                    let inside = w.open($of).expect(name);
                    let changes = [$table::Change::$change((&inside).into())];
                    assert!($table::update(w, ProfileId(1).into(), $key, &changes)?);
                    Ok(())
                })?;
                assert_eq!(
                    &opened(&db, stringify!($table), stringify!($column), 1)?,
                    text,
                    "{name}"
                );
                done.insert(name);
            }
        }};
    }
    again!(events, body, Body, 1, |s| &s);
    again!(events, detail, Detail, 1, |s| s.as_ref().expect("s"));
    again!(events, cost, Cost, 1, |s| s.as_ref().expect("s"));
    again!(series, body, Body, 1, |s| &s);
    again!(results, body, Body, 1, |s| &s);
    again!(imports, meta, Meta, 1, |s| s.as_ref().expect("s"));
    again!(imports, note, Note, 1, |s| s.as_ref().expect("s"));
    again!(imports, name, Name, 1, |s| s.as_ref().expect("s"));
    again!(documents, path, Path, "d1", |s| &s);
    again!(document_text, body, Body, "d1", |s| s.as_ref().expect("s"));
    again!(edits, target_key, TargetKey, 1, |s| &s);
    again!(edits, other_key, OtherKey, 1, |s| s.as_ref().expect("s"));
    again!(edits, value, Value, 1, |s| s.as_ref().expect("s"));
    again!(same_results, a_key, AKey, 1, |s| &s);
    again!(same_results, b_key, BKey, 1, |s| &s);
    again!(same_results, value, Value, 1, |s| s.as_ref().expect("s"));
    again!(labmaps, source, Source, 1, |s| &s);
    again!(labmaps, target, Target, 1, |s| s.as_ref().expect("s"));
    again!(labmap_changes, value, Value, 1, |s| &s);
    again!(look_marks, value, Value, 1, |s| &s);
    again!(csv_maps, mapping, Mapping, 1, |s| &s);
    again!(unit_choices, value, Value, 1, |s| &s);
    again!(sync_removed, row, Row, 1, |s| &s);
    assert_eq!(done.len(), sealed_of_records().len());
    Ok(())
}

#[test]
fn one_field_changed_changes_nothing_else() -> Done {
    let (_, store, db) = new_store("one_field")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    let body = kept(r#"{"k":"other"}"#)?;
    write(&store, |w| {
        assert!(events::update(
            w,
            ProfileId(1),
            1,
            &[events::Change::Body(&body)]
        )?);
        assert!(documents::update(
            w,
            ProfileId(1),
            "d1",
            &[documents::Change::RulesRun(2)]
        )?);
        // nothing named: it only says the row is there
        assert!(series::update(w, ProfileId(1), 1, &[])?);
        assert!(!series::update(w, ProfileId(1), 9, &[])?);
        Ok(())
    })?;
    let mut after = whole(&db)?;
    let event = &mut after.get_mut("events").expect("events")[0];
    assert_ne!(event[3], before["events"][0][3]);
    event[3] = before["events"][0][3].clone();
    let document = &mut after.get_mut("documents").expect("documents")[0];
    assert_eq!(document[6], Cell::Integer(2));
    document[6] = before["documents"][0][6].clone();
    assert_eq!(after, before);
    assert_eq!(opened(&db, "events", "body", 1)?, r#"{"k":"other"}"#);
    Ok(())
}

#[test]
fn a_column_is_made_empty_and_filled_again() -> Done {
    let (_, store, db) = new_store("empty")?;
    one_of_each(&store)?;
    write(&store, |w| {
        let changes = [events::Change::Cost(None), events::Change::KeyHash(None)];
        assert!(events::update(w, ProfileId(1), 1, &changes)?);
        Ok(())
    })?;
    assert_eq!(stored(&db, "events", "cost", 1)?, Cell::Null);
    assert_eq!(stored(&db, "events", "key_hash", 1)?, Cell::Null);
    read(&store, |r| {
        let event = events::get(r, ProfileId(1), 1)?.expect("the event");
        assert!(event.cost.is_none() && event.key_hash.is_none());
        Ok(())
    })?;
    Ok(())
}

fn wrong<T>(table: &'static str, column: &'static str) -> Result<T, StoreError> {
    Err(StoreError::Body { table, column })
}

type Why = fn(&Unread) -> bool;

/// What is not a value of the column: cut short, never sealed, sealed with another key, or no text
fn spoilt() -> Vec<(Cell, Why)> {
    vec![
        (Cell::Text("enc:1:AAAA".to_owned()), |why| {
            *why == Unread::Damaged
        }),
        (Cell::Text("{\"k\":1}".to_owned()), |why| {
            *why == Unread::NotAsWritten
        }),
        (Cell::Text(format!("enc:1:{}", "A".repeat(64))), |why| {
            matches!(why, Unread::NoKey(_))
        }),
        (Cell::Blob(vec![0, 1, 2]), |why| *why == Unread::Damaged),
    ]
}

#[test]
fn a_damaged_value_is_unread_and_its_row_still_comes() -> Done {
    let (_, store, db) = new_store("damaged")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        events::insert(w, ProfileId(1), &new_event(1, &body))?;
        Ok(())
    })?;
    for (value, is) in spoilt() {
        set(&db, "events", "body", 1, value.clone())?;
        set(&db, "events", "detail", 1, value.clone())?;
        read(&store, |r| {
            let rows = events::of_profile(r, ProfileId(1))?.collect::<Result<Vec<_>, _>>()?;
            assert_eq!(rows.iter().map(|e| e.id).collect::<Vec<_>>(), [1, 2]);
            let first = events::get(r, ProfileId(1), 1)?.expect("the row");
            assert!(is(&r.open(&first.body).unwrap_err()), "{value:?}");
            let detail = first.detail.expect("still there");
            assert!(is(&r.open(&detail).unwrap_err()), "{value:?}");
            // its neighbour column and row open as before
            assert!(r.open(first.cost.as_ref().expect("a cost")).is_ok());
            assert!(r.open(&rows[1].body).is_ok());
            Ok(())
        })?;
    }
    Ok(())
}

#[test]
fn an_update_of_another_column_leaves_a_damaged_one() -> Done {
    let (_, store, db) = new_store("left")?;
    one_of_each(&store)?;
    for (value, _) in spoilt() {
        set(&db, "events", "body", 1, value.clone())?;
        set(&db, "events", "detail", 1, value.clone())?;
        write(&store, |w| {
            let changes = [events::Change::CostSeq(Some(3))];
            assert!(events::update(w, ProfileId(1), 1, &changes)?);
            Ok(())
        })?;
        assert_eq!(stored(&db, "events", "body", 1)?, value);
        assert_eq!(stored(&db, "events", "detail", 1)?, value);
    }
    Ok(())
}

#[test]
fn a_plain_value_is_unread_and_left() -> Done {
    let (_, store, db) = new_store("plain")?;
    one_of_each(&store)?;
    let plain = Cell::Text("a path in plain".to_owned());
    set(&db, "documents", "path", 1, plain.clone())?;
    read(&store, |r| {
        let document = documents::get(r, ProfileId(1), "d1")?.expect("the row");
        assert_eq!(r.open(&document.path), Err(Unread::NotAsWritten));
        Ok(())
    })?;
    write(&store, |w| {
        documents::update(w, ProfileId(1), "d1", &[documents::Change::Sha(Some("s"))])?;
        Ok(())
    })?;
    assert_eq!(stored(&db, "documents", "path", 1)?, plain);
    Ok(())
}

#[test]
fn a_column_of_the_wrong_type_is_named_and_the_other_rows_still_come() -> Done {
    let (_, store, db) = new_store("types")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        events::insert(w, ProfileId(1), &new_event(1, &body))?;
        events::insert(w, ProfileId(1), &new_event(1, &body))?;
        Ok(())
    })?;
    // text where a number belongs stays text
    set(
        &db,
        "events",
        "cost_seq",
        2,
        Cell::Text("SECRET".to_owned()),
    )?;
    read(&store, |r| {
        let rows: Vec<Result<i64, StoreError>> = events::of_profile(r, ProfileId(1))?
            .map(|row| row.map(|row| row.id))
            .collect();
        assert_eq!(rows, [Ok(1), wrong("events", "cost_seq"), Ok(3)]);
        assert_eq!(
            events::get(r, ProfileId(1), 2).map(drop),
            wrong("events", "cost_seq")
        );
        Ok(())
    })?;
    for (table, column, value) in [
        ("imports", "at", Cell::Text("x".to_owned())),
        ("imports", "origin", Cell::Blob(vec![0xff])),
        ("imports", "synced", Cell::Real(1.5)),
    ] {
        let was = stored(&db, table, column, 1)?;
        set(&db, table, column, 1, value)?;
        read(&store, |r| {
            let found = imports::get(r, ProfileId(1), 1).map(|_| ());
            assert_eq!(found, wrong(table, column));
            Ok(())
        })?;
        set(&db, table, column, 1, was)?;
    }
    // text that is not UTF-8 is not mended: written back, it would be another
    db.execute_batch("UPDATE imports SET format = CAST(x'ff' AS TEXT)")?;
    read(&store, |r| {
        let found = imports::get(r, ProfileId(1), 1).map(drop);
        assert_eq!(found, wrong("imports", "format"));
        Ok(())
    })?;
    // a word the column is held to, but by a database that did not hold it
    db.execute_batch(
        "PRAGMA ignore_check_constraints = ON; UPDATE sync_removed SET what = 'other'",
    )?;
    read(&store, |r| {
        let found = sync_removed::get(r, ProfileId(1), 1).map(drop);
        assert_eq!(found, wrong("sync_removed", "what"));
        Ok(())
    })?;
    // a number where text belongs is kept by SQLite as its digits
    set(&db, "documents", "ext", 1, Cell::Integer(5))?;
    read(&store, |r| {
        assert_eq!(
            documents::get(r, ProfileId(1), "d1")?.expect("the row").ext,
            "5"
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_row_of_another_profile_is_not_read_changed_or_removed() -> Done {
    let (_, store, db) = new_store("others")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    read(&store, |r| {
        assert_eq!(counts(r, 2)?, vec![0; 15]);
        Ok(())
    })?;
    macro_rules! refused {
        ($($table:ident $key:expr),+) => {
            write(&store, |w| {
                $(
                    assert!($table::get(w, ProfileId(2).into(), $key)?.is_none(), stringify!($table));
                    assert!(!$table::update(w, ProfileId(2).into(), $key, &[])?, stringify!($table));
                    assert!(!$table::delete(w, ProfileId(2).into(), $key)?, stringify!($table));
                )+
                Ok(())
            })?
        };
    }
    refused!(
        events 1, series 1, results 1, imports 1, documents "d1", document_text "d1", edits 1,
        same_results 1, labmaps 1, labmap_changes 1, look_marks 1, csv_maps 1, unit_choices 1,
        latest_seen 1, sync_removed 1
    );
    let body = kept("{}")?;
    write(&store, |w| {
        let change = [events::Change::Body(&body)];
        assert!(!events::update(w, ProfileId(2), 1, &change)?);
        let change = [document_text::Change::State("x")];
        assert!(!document_text::update(w, ProfileId(2), "d1", &change)?);
        let change = [sync_removed::Change::Row(&body)];
        assert!(!sync_removed::update(w, ProfileId(2), 1, &change)?);
        Ok(())
    })?;
    assert_eq!(whole(&db)?, before);
    Ok(())
}

#[test]
fn a_row_is_never_made_to_point_into_another_profile() -> Done {
    let (_, store, db) = new_store("pointing")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        imports::insert(w, ProfileId(2), &new_import(None))?;
        Ok(())
    })?;
    let before = whole(&db)?;
    let refused = |f: &dyn Fn(&Write<'_>) -> Result<(), StoreError>| {
        assert_eq!(write(&store, |w| f(w)), Err(StoreError::Constraint));
    };
    // profile 2's row naming profile 1's import, series, document and connection, and one that isn't there
    refused(&|w| events::insert(w, ProfileId(2), &new_event(1, &body)).map(drop));
    refused(&|w| events::insert(w, ProfileId(1), &new_event(9, &body)).map(drop));
    refused(&|w| {
        let new = results::New {
            id: None,
            import_id: 2,
            series_id: 1,
            body: &body,
        };
        results::insert(w, ProfileId(2), &new).map(drop)
    });
    refused(&|w| {
        let new = imports::New {
            connection_id: Some(1),
            ..new_import(None)
        };
        imports::insert(w, ProfileId(2), &new).map(drop)
    });
    let words = "x".to_owned();
    refused(&|w| {
        let new = document_text::New {
            doc_id: "d1",
            state: "x",
            source: None,
            why: None,
            pages: None,
            read: None,
            capped: None,
            langs: None,
            tries: 0,
            at: 0,
            body: Some(&words),
        };
        document_text::insert(w, ProfileId(2), &new).map(drop)
    });
    refused(&|w| {
        let new = sync_removed::New {
            id: None,
            import_id: 1,
            home_import: 2,
            what: What::Series,
            row: &body,
        };
        sync_removed::insert(w, ProfileId(2), &new).map(drop)
    });
    refused(&|w| {
        let new = sync_removed::New {
            id: None,
            import_id: 2,
            home_import: 1,
            what: What::Meta,
            row: &body,
        };
        sync_removed::insert(w, ProfileId(2), &new).map(drop)
    });
    refused(&|w| {
        let new = series::New {
            id: None,
            import_id: 1,
            body: &body,
            key_hash: None,
        };
        series::insert(w, ProfileId(2), &new).map(drop)
    });
    // its own series, and another's import
    refused(&|w| {
        let new = results::New {
            id: None,
            import_id: 2,
            series_id: 1,
            body: &body,
        };
        results::insert(w, ProfileId(1), &new).map(drop)
    });
    refused(&|w| {
        labmaps::update(
            w,
            Some(ProfileId(1)),
            1,
            &[labmaps::Change::ImportId(Some(2))],
        )
        .map(drop)
    });
    refused(&|w| events::update(w, ProfileId(1), 1, &[events::Change::ImportId(2)]).map(drop));
    refused(&|w| {
        documents::update(
            w,
            ProfileId(1),
            "d1",
            &[documents::Change::ImportId(Some(2))],
        )
        .map(drop)
    });
    refused(&|w| {
        sync_removed::update(w, ProfileId(1), 1, &[sync_removed::Change::ImportId(2)]).map(drop)
    });
    refused(&|w| {
        sync_removed::update(w, ProfileId(1), 1, &[sync_removed::Change::HomeImport(2)]).map(drop)
    });
    assert_eq!(whole(&db)?, before);
    Ok(())
}

#[test]
fn a_map_of_no_profile_is_its_own_kind() -> Done {
    let (_, store, _db) = new_store("global")?;
    one_of_each(&store)?;
    let map = spaced("{}")?;
    write(&store, |w| {
        let new = labmaps::New {
            id: None,
            lookup: "g",
            importer: "csv",
            source: &map,
            target: None,
            created_by: None,
            created_name: "u",
            created: 0,
            changed_by: None,
            changed_name: None,
            changed: None,
            import_id: None,
            used: None,
            checked: None,
        };
        let id = labmaps::insert(w, None, &new)?;
        let rows = labmaps::of_profile(w, None)?.collect::<Result<Vec<_>, _>>()?;
        assert_eq!(rows.iter().map(|m| m.id).collect::<Vec<_>>(), [id]);
        assert_eq!(rows[0].profile_id, None);
        assert!(labmaps::get(w, Some(ProfileId(1)), id)?.is_none());
        assert!(!labmaps::delete(w, Some(ProfileId(1)), id)?);
        assert!(labmaps::delete(w, None, id)?);
        assert!(!labmaps::delete(w, None, 1)?);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn ids_after_a_delete_are_as_sqlite_gives_them() -> Done {
    let (_, store, _db) = new_store("ids")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        // AUTOINCREMENT: never given again
        assert!(events::delete(w, ProfileId(1), 1)?);
        assert_eq!(events::insert(w, ProfileId(1), &new_event(1, &body))?, 2);
        // without it, the last id is given again, as `history.undo` allows for
        assert!(sync_removed::delete(w, ProfileId(1), 1)?);
        let new = sync_removed::New {
            id: None,
            import_id: 1,
            home_import: 1,
            what: What::Meta,
            row: &body,
        };
        assert_eq!(sync_removed::insert(w, ProfileId(1), &new)?, 1);
        // an id that is named is taken, and one another row has is refused
        let named = events::New {
            id: Some(40),
            ..new_event(1, &body)
        };
        assert_eq!(events::insert(w, ProfileId(1), &named)?, 40);
        assert_eq!(
            events::insert(w, ProfileId(1), &named),
            Err(StoreError::Constraint)
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_delete_takes_what_the_schema_says_with_it() -> Done {
    let (_, store, _db) = new_store("cascade")?;
    one_of_each(&store)?;
    write(&store, |w| {
        assert!(imports::delete(w, ProfileId(1), 1)?);
        assert!(!imports::delete(w, ProfileId(1), 1)?);
        assert_eq!(counts(w, 1)?, [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn rows_come_one_at_a_time_in_the_order_they_were_made() -> Done {
    let (_, store, _db) = new_store("order")?;
    let body = kept("{}")?;
    write(&store, |w| {
        let import = imports::insert(w, ProfileId(1), &new_import(None))?;
        let other = imports::insert(w, ProfileId(2), &new_import(None))?;
        for name in ["c", "a", "b"] {
            let new = documents::New {
                id: name,
                path: &name.to_owned(),
                ext: "pdf",
                import_id: None,
                sha: None,
                rules_run: 0,
            };
            documents::insert(w, ProfileId(1), &new)?;
        }
        for _ in 0..3 {
            events::insert(w, ProfileId(1), &new_event(import, &body))?;
            events::insert(w, ProfileId(2), &new_event(other, &body))?;
        }
        let mut ids = Vec::new();
        for row in documents::of_profile(w, ProfileId(1))? {
            ids.push(row?.id);
        }
        assert_eq!(ids, ["c", "a", "b"]);
        // a row changed or removed on the way stops nothing
        let mut seen = Vec::new();
        for row in events::of_profile(w, ProfileId(1))? {
            let row = row?;
            seen.push(row.id);
            assert!(events::delete(w, ProfileId(1), row.id)?);
        }
        assert_eq!(seen, [1, 3, 5]);
        // one removed before the walk comes to it is passed over, and one made meanwhile waits for the next walk
        let mut seen = Vec::new();
        for row in events::of_profile(w, ProfileId(2))? {
            seen.push(row?.id);
            if seen.len() == 1 {
                assert!(events::delete(w, ProfileId(2), 4)?);
                events::insert(w, ProfileId(2), &new_event(other, &body))?;
            }
        }
        assert_eq!(seen, [2, 6]);
        // the order is the rows' own, whatever an index that leads to them sorts by
        for target in ["c", "a", "b"] {
            let new = edits::New {
                id: None,
                target,
                target_key: &target.to_owned(),
                action: "hide",
                other: None,
                other_key: None,
                value: None,
                created_by: None,
                at: 0,
            };
            edits::insert(w, ProfileId(1), &new)?;
        }
        let mut targets = Vec::new();
        for row in edits::of_profile(w, ProfileId(1))? {
            targets.push(row?.target);
        }
        assert_eq!(targets, ["c", "a", "b"]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_target_s_corrections_are_read_alone() -> Done {
    let (_, store, _) = new_store("target")?;
    one_of_each(&store)?;
    write(&store, |w| {
        let made = |profile: i64, target: &str| {
            let new = edits::New {
                id: None,
                target,
                target_key: &target.to_owned(),
                action: "hide",
                other: None,
                other_key: None,
                value: None,
                created_by: None,
                at: 0,
            };
            edits::insert(w, ProfileId(profile), &new)
        };
        let first = made(1, "wanted")?;
        made(1, "another")?;
        made(2, "wanted")?;
        let second = made(1, "wanted")?;
        assert_eq!(edits_of_target(w, ProfileId(1), "wanted")?, [first, second]);
        assert!(edits_of_target(w, ProfileId(1), "none")?.is_empty());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn sync_removed_holds_a_row_with_its_own_seals() -> Done {
    let (_, store, db) = new_store("layers")?;
    one_of_each(&store)?;
    let Cell::Text(inner) = stored(&db, "events", "body", 1)? else {
        panic!("no text");
    };
    let row = kept(&format!(r#"{{"id":1,"body":"{inner}","detail":null}}"#))?;
    write(&store, |w| {
        assert!(sync_removed::update(
            w,
            ProfileId(1),
            1,
            &[sync_removed::Change::Row(&row)]
        )?);
        Ok(())
    })?;
    let ring = keys()?;
    read(&store, |r| {
        let removed = sync_removed::get(r, ProfileId(1), 1)?.expect("the row");
        let Kept(Value::Object(held)) = r.open(&removed.row).expect("opens") else {
            panic!("no object");
        };
        let Some(Value::Str(body)) = held.get("body") else {
            panic!("no body");
        };
        assert_eq!(body, &inner);
        assert!(open_field(&ring, body).is_ok());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn debug_says_nothing_a_row_holds() -> Done {
    let (_, store, _db) = new_store("debug")?;
    one_of_each(&store)?;
    read(&store, |r| {
        let map = labmaps::get(r, Some(ProfileId(1)), 1)?.expect("the row");
        assert_eq!(format!("{map:?}"), "Row");
        assert_eq!(format!("{:?}", map.source), "Sealed");
        assert_eq!(
            format!("{:?}", events::of_profile(r, ProfileId(1))?),
            "OfProfile"
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_map_of_no_profile_keeps_the_import_it_was_made_from() -> Done {
    let (_, store, _db) = new_store("kept_import")?;
    one_of_each(&store)?;
    let map = spaced("{}")?;
    write(&store, |w| {
        let new = |import_id| labmaps::New {
            id: None,
            lookup: "g",
            importer: "csv",
            source: &map,
            target: None,
            created_by: None,
            created_name: "u",
            created: 0,
            changed_by: None,
            changed_name: None,
            changed: Some(1),
            import_id,
            used: None,
            checked: None,
        };
        // as an admin's undo: the match is removed and made again, its import still named
        let id = labmaps::insert(w, None, &new(Some(1)))?;
        assert!(labmaps::delete(w, None, id)?);
        let id = labmaps::insert(w, None, &new(Some(1)))?;
        let changes = [labmaps::Change::ImportId(Some(1))];
        assert!(labmaps::update(w, None, id, &changes)?);
        assert!(labmaps::delete(w, None, id)?);
        assert_eq!(
            labmaps::insert(w, None, &new(Some(9))),
            Err(StoreError::Constraint)
        );
        // a profile's own still names its own imports alone
        assert_eq!(
            labmaps::insert(w, Some(ProfileId(2)), &new(Some(1))),
            Err(StoreError::Constraint)
        );
        // the number of no profile is nobody's: a row is neither found by it nor made for it
        assert!(events::get(w, ProfileId(0), 1)?.is_none());
        let words = document_text::New {
            doc_id: "d1",
            state: "x",
            source: None,
            why: None,
            pages: None,
            read: None,
            capped: None,
            langs: None,
            tries: 0,
            at: 0,
            body: None,
        };
        assert!(document_text::delete(w, ProfileId(1), "d1")?);
        assert_eq!(
            document_text::insert(w, ProfileId(0), &words),
            Err(StoreError::Constraint)
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn an_update_never_takes_another_rows_place() -> Done {
    let (_, store, db) = new_store("replace")?;
    one_of_each(&store)?;
    db.execute_batch(
        "INSERT INTO labmaps(id, profile_id, lookup, importer, source, created_name, created)
             VALUES(2, 2, 'theirs', 'csv', 'x', 'v', 0);",
    )?;
    let before = whole(&db)?;
    let changed = write(&store, |w| {
        labmaps::update(
            w,
            Some(ProfileId(1)),
            1,
            &[labmaps::Change::Lookup("theirs")],
        )
    });
    assert_eq!(changed, Err(StoreError::Constraint));
    assert_eq!(whole(&db)?, before);
    Ok(())
}

#[test]
fn a_walk_gives_no_row_that_became_anothers() -> Done {
    let (_, store, _db) = new_store("reused")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let import = imports::insert(w, ProfileId(2), &new_import(None))?;
        let theirs = series::New {
            id: None,
            import_id: import,
            body: &body,
            key_hash: None,
        };
        let theirs = series::insert(w, ProfileId(2), &theirs)?;
        let result = |import_id, series_id| results::New {
            id: None,
            import_id,
            series_id,
            body: &body,
        };
        assert_eq!(results::insert(w, ProfileId(1), &result(1, 1))?, 2);
        let mut seen = Vec::new();
        for row in results::of_profile(w, ProfileId(1))? {
            seen.push(row?.id);
            if seen.len() == 1 {
                // without AUTOINCREMENT the id is given again, to profile 2
                assert!(results::delete(w, ProfileId(1), 2)?);
                assert_eq!(
                    results::insert(w, ProfileId(2), &result(import, theirs))?,
                    2
                );
            }
        }
        assert_eq!(seen, [1]);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn what_is_written_is_sealed_with_the_first_key() -> Done {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR")).join("rows/two_keys");
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let first = || DataKey::from_bytes([1; 32]);
    let ring = Keyring::handed_over(vec![first(), DataKey::from_bytes([2; 32])])?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, ring, Options::server(0, Version::FIRST))?;
    let db = Connection::open(data.join("sanguity.db"))?;
    db.execute_batch(
        "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0);
         INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0);",
    )?;
    let body = kept("{}")?;
    write(&store, |w| {
        let import = imports::insert(w, ProfileId(1), &new_import(None))?;
        events::insert(w, ProfileId(1), &new_event(import, &body))?;
        let changes = [events::Change::Detail(Some(&body))];
        assert!(events::update(w, ProfileId(1), 1, &changes)?);
        Ok(())
    })?;
    let alone = Keyring::handed_over(vec![first()])?;
    for column in ["body", "detail"] {
        let Cell::Text(text) = stored(&db, "events", column, 1)? else {
            return Err("no text".into());
        };
        assert_eq!(open_field(&alone, &text)?, "{}", "{column}");
    }
    Ok(())
}

/// `csv_maps`, `unit_choices` and `latest_seen` keep the number of an import that was undone
#[test]
fn an_import_that_is_gone_can_still_be_named_where_nothing_holds_it() -> Done {
    let (_, store, _db) = new_store("gone")?;
    write(&store, |w| {
        let body = Kept(Value::Null);
        let new = unit_choices::New {
            id: None,
            lookup: "l",
            value: &body,
            import_id: Some(77),
            used: 0,
            created: 0,
            created_by: None,
            changed: None,
            changed_by: None,
        };
        unit_choices::insert(w, ProfileId(1), &new)?;
        let new = csv_maps::New {
            id: None,
            lookup: "l",
            mapping: &body,
            import_id: Some(77),
            used: 0,
            created: 0,
            created_by: None,
        };
        csv_maps::insert(w, ProfileId(1), &new)?;
        let new = latest_seen::New {
            user_id: 1,
            import_id: 77,
            at: 0,
        };
        latest_seen::insert(w, ProfileId(1), &new)?;
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_body_that_could_not_be_read_back_saves_nothing() -> Done {
    let (_, store, db) = new_store("unreadable")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    let mut deep = Value::Null;
    for _ in 0..513 {
        deep = Value::Array(vec![deep]);
    }
    let deep = Kept(deep);
    let changed = write(&store, |w| {
        events::update(w, ProfileId(1), 1, &[events::Change::Body(&deep)])
    });
    assert_eq!(changed, wrong("events", "body"));
    let made = write(&store, |w| {
        events::insert(w, ProfileId(1), &new_event(1, &deep))
    });
    assert_eq!(made, wrong("events", "body"));
    assert_eq!(whole(&db)?, before);
    Ok(())
}

#[test]
fn what_records_come_from_is_counted() -> Done {
    let (_, store, db) = new_store("sizes")?;
    one_of_each(&store)?;
    // what an import keeps of a record it changed, the longest text here
    let long = kept(&format!(r#"{{"k":"{}"}}"#, "x".repeat(4000)))?;
    write(&store, |w| {
        let new = sync_changes::New {
            id: None,
            import_id: 1,
            event_id: Some(1),
            meta_import: None,
            previous: &long,
        };
        sync_changes::insert(w, ProfileId(1), &new)?;
        Ok(())
    })?;
    let length = |sql: &str| -> Made<(u64, u64, u64)> {
        let mut all = db.prepare(sql)?;
        let lengths = all
            .query_map([], |row| row.get::<_, Option<i64>>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        let lengths = lengths.into_iter().flatten().map(u64::try_from);
        let lengths = lengths.collect::<Result<Vec<_>, _>>()?;
        let past = lengths.iter().map(|n| n.saturating_sub(64)).sum();
        let longest = lengths.iter().copied().max().unwrap_or(0);
        Ok((lengths.iter().sum(), past, longest))
    };
    let (bytes, text, longest) = length(
        "SELECT length(body) FROM events WHERE profile_id = 1
         UNION ALL SELECT length(detail) FROM events WHERE profile_id = 1
         UNION ALL SELECT length(cost) FROM events WHERE profile_id = 1
         UNION ALL SELECT length(body) FROM series WHERE profile_id = 1
         UNION ALL SELECT length(body) FROM results WHERE profile_id = 1
         UNION ALL SELECT length(meta) FROM imports WHERE profile_id = 1
         UNION ALL SELECT length(value) FROM edits WHERE profile_id = 1
         UNION ALL SELECT length(previous) FROM sync_changes",
    )?;
    let found = read(&store, |r| sizes(r, ProfileId(1)))?;
    assert_eq!((found.corrections, found.events, found.results), (1, 1, 1));
    assert_eq!((found.bytes, found.text), (bytes, text));
    assert_eq!(found.longest, longest);
    assert!(bytes > text && text > 0 && longest > 4000);
    let none = read(&store, |r| sizes(r, ProfileId(2)))?;
    assert_eq!(none, Default::default());
    Ok(())
}
