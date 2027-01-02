//! The rows of what people entered: written and read as 0.4.2 keeps them, each profile's kept to itself, and a
//! private item of a visit prep kept to who wrote it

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
use store::rows::documents::{self, Keep, LinksOf, count, keep, link, links, tag_had};
use store::rows::entries::{
    By, Entry, ItemChange, NewItem, VisitPrepItem, claim_appeals, cost_bills, cost_marks,
    cost_plans, doc_catalog, doc_links, doc_rules, doc_tags, family_entries, followups,
    insurance_plans, journal, journal_photos, journal_spots, med_doses, med_entries, med_reminders,
    med_supply, records_requests, visit_preps,
};
use store::rows::records::imports;
use store::rows::sealed_columns;
use store::rows::versions;
use store::rows::{ProfileId, UserId};
use store::schema::Version;
use store::sealed::{Kept, KeptAscii, Unread};
use store::tx::{Read, Write};
use vault::key::Keyring;
use vault::seal::open_field;

type Done = Result<(), Box<dyn Error>>;
type Made<T> = Result<T, Box<dyn Error>>;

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

/// The accounts: 1 wrote the rows of profile 1, 2 is another member of it, 3 is of profile 2 alone
const WRITER: i64 = 1;
const MEMBER: i64 = 2;
const STRANGER: i64 = 3;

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

fn new_store(test: &str) -> Made<(PathBuf, Store, Connection)> {
    let data = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("entries")
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys()?, Options::server(0, Version::FIRST))?;
    let other = Connection::open(data.join("sanguity.db"))?;
    other.execute_batch(
        "PRAGMA foreign_keys = ON;
         INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
         INSERT INTO users(id, username, pw_hash, created)
             VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0), (3, 'w', 'x', 0);
         INSERT INTO memberships(user_id, profile_id, role)
             VALUES(1, 1, 'owner'), (2, 1, 'viewer'), (1, 2, 'editor'), (3, 2, 'owner');",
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
    for table in ENTRIES {
        let mut statement = db.prepare(&format!("SELECT * FROM {table} ORDER BY rowid"))?;
        let columns = statement.column_count();
        let rows = statement
            .query_map([], |row| (0..columns).map(|i| row.get(i)).collect())?
            .collect::<Result<Vec<Vec<Cell>>, _>>()?;
        found.insert(table, rows);
    }
    Ok(found)
}

fn stored(db: &Connection, table: &str, column: &str, id: i64) -> Made<Cell> {
    let sql = format!("SELECT \"{column}\" FROM {table} WHERE id = ?1");
    Ok(db.query_row(&sql, [id], |row| row.get(0))?)
}

fn set(db: &Connection, table: &str, column: &str, id: i64, value: Cell) -> Done {
    let sql = format!("UPDATE {table} SET \"{column}\" = ?1 WHERE id = ?2");
    assert_eq!(db.execute(&sql, params![value, id])?, 1);
    Ok(())
}

fn opened(db: &Connection, table: &str, column: &str, id: i64) -> Made<String> {
    let Cell::Text(text) = stored(db, table, column, id)? else {
        return Err(format!("{table}.{column} holds no text").into());
    };
    Ok(open_field(&keys()?, &text)?)
}

fn item<'g>(prep_id: Option<i64>, private: bool, writer: i64, body: &'g Kept) -> NewItem<'g> {
    NewItem {
        prep_id,
        private,
        body,
        created_by: Some(writer),
        created_name: "u",
        created: 5,
        changed_by: None,
        changed_name: None,
        changed: None,
    }
}

/// A new row of a table of the entries' shape, with what the table has of its own
macro_rules! shaped {
    ($table:ident, $body:expr $(, $own:ident: $value:expr)*) => {
        $table::New {
            id: None,
            body: $body,
            created_by: Some(WRITER),
            created_name: "made é",
            created: 5,
            changed_by: Some(MEMBER),
            changed_name: Some("changed é"),
            changed: Some(9),
            $($own: $value,)*
        }
    };
}

/// One row in every table, profile 1's: each has id 1. The visit prep's item is shared
fn one_of_each(store: &Store) -> Done {
    let body = kept(r#"{"k":"é","unknown":[1]}"#)?;
    let ascii = KeptAscii(body.0.clone());
    let words = "é".to_owned();
    write(store, |w| {
        journal::insert(w, ProfileId(1), &shaped!(journal, &body))?;
        journal_spots::insert(
            w,
            ProfileId(1),
            &journal_spots::New {
                id: None,
                name: &words,
                created: 5,
                created_by: Some(WRITER),
            },
        )?;
        journal_photos::insert(
            w,
            ProfileId(1),
            &journal_photos::New {
                id: None,
                entry_id: Some(1),
                file: "f.img",
                kind: "png",
                bytes: 2,
                created: 3,
                created_by: Some(WRITER),
                spot_id: Some(1),
            },
        )?;
        med_entries::insert(w, ProfileId(1), &shaped!(med_entries, &body))?;
        med_doses::insert(w, ProfileId(1), &shaped!(med_doses, &body))?;
        med_reminders::insert(
            w,
            ProfileId(1),
            &shaped!(med_reminders, &body, remind: 1, paused: 0),
        )?;
        med_supply::insert(w, ProfileId(1), &shaped!(med_supply, &body))?;
        family_entries::insert(w, ProfileId(1), &shaped!(family_entries, &body))?;
        followups::insert(w, ProfileId(1), &shaped!(followups, &body))?;
        insurance_plans::insert(
            w,
            ProfileId(1),
            &shaped!(
                insurance_plans,
                &body,
                front: Some("a.img"),
                front_type: Some("png"),
                back: Some("b.img"),
                back_type: Some("webp")
            ),
        )?;
        cost_plans::insert(w, ProfileId(1), &shaped!(cost_plans, &body))?;
        cost_bills::insert(w, ProfileId(1), &shaped!(cost_bills, &body))?;
        cost_marks::insert(
            w,
            ProfileId(1),
            &cost_marks::New {
                id: None,
                target: "t",
                target_key: &words,
                value: &ascii,
                created_by: Some(WRITER),
                at: 5,
            },
        )?;
        claim_appeals::insert(w, ProfileId(1), &shaped!(claim_appeals, &body))?;
        let import = imports::insert(
            w,
            ProfileId(1),
            &imports::New {
                id: None,
                at: 5,
                origin: "upload",
                format: "sanguity-data",
                meta: None,
                synced: None,
                connection_id: None,
                note: None,
                name: None,
                created_by: None,
            },
        )?;
        records_requests::insert(
            w,
            ProfileId(1),
            &shaped!(records_requests, &body, import_id: Some(import)),
        )?;
        visit_preps::insert(w, ProfileId(1), &shaped!(visit_preps, &body))?;
        VisitPrepItem::visible_to(UserId(WRITER)).insert(
            w,
            ProfileId(1),
            &item(Some(1), false, WRITER, &body),
        )?;
        doc_catalog::insert(
            w,
            ProfileId(1),
            &doc_catalog::New {
                id: None,
                key_hash: "h",
                key: &words,
                body: &body,
                created_by: Some(WRITER),
                created: 5,
                changed_by: None,
                changed: None,
            },
        )?;
        doc_tags::insert(
            w,
            ProfileId(1),
            &doc_tags::New {
                id: None,
                name: &words,
                colour: 3,
                created: 5,
            },
        )?;
        doc_links::insert(
            w,
            ProfileId(1),
            &doc_links::New {
                id: None,
                doc_hash: "d",
                rec_hash: "r",
                body: &body,
                state: "linked",
                created_by: Some(WRITER),
                created: 5,
            },
        )?;
        doc_rules::insert(
            w,
            ProfileId(1),
            &doc_rules::New {
                id: None,
                position: 1,
                body: &body,
                created_by: Some(WRITER),
                created: 5,
                changed_by: None,
                changed: None,
            },
        )?;
        Ok(())
    })?;
    Ok(())
}

/// How many rows each table gives profile `profile`'s reader
fn counts(read: &Read<'_>, profile: i64, reader: i64) -> Result<Vec<usize>, StoreError> {
    macro_rules! count {
        ($($table:ident),+) => {
            vec![
                $({
                    let rows = $table::of_profile(read, ProfileId(profile))?;
                    rows.collect::<Result<Vec<_>, _>>()?.len()
                },)+
                VisitPrepItem::visible_to(UserId(reader))
                    .of_profile(read, ProfileId(profile))?
                    .collect::<Result<Vec<_>, _>>()?
                    .len(),
            ]
        };
    }
    Ok(count!(
        journal,
        journal_photos,
        journal_spots,
        med_entries,
        med_doses,
        med_reminders,
        med_supply,
        family_entries,
        followups,
        insurance_plans,
        cost_plans,
        cost_bills,
        cost_marks,
        claim_appeals,
        records_requests,
        visit_preps,
        doc_catalog,
        doc_tags,
        doc_links,
        doc_rules
    ))
}

#[test]
fn the_sealed_columns_of_the_entries_are_those_0_4_2_seals() -> Done {
    let source = fs::read_to_string(manifest().join("../../server/atrest.py"))?;
    let (_, list) = source.split_once("\nFIELDS = (").ok_or("no FIELDS")?;
    let (list, _) = list.split_once("\n\n").ok_or("no end")?;
    let code: String = list
        .lines()
        .map(|line| line.split('#').next().unwrap_or_default())
        .collect();
    let names: Vec<&str> = code.split('"').skip(1).step_by(2).collect();
    let python: BTreeSet<(&str, &str)> = names
        .chunks(3)
        .filter(|of| ENTRIES.contains(&of[0]))
        .map(|of| (of[0], of[2]))
        .collect();
    let columns = sealed_columns().into_iter();
    let ours: BTreeSet<(&str, &str)> = columns
        .filter(|(table, ..)| ENTRIES.contains(table))
        .map(|(table, column, _)| (table, column))
        .collect();
    assert_eq!(ours.len(), 22);
    assert_eq!(ours, python);
    Ok(())
}

/// The fields of an entry that `shaped!` made
fn as_made<T: store::sealed::Body>(entry: &Entry<T>) {
    assert_eq!((entry.id, entry.profile), (1, 1));
    let made = By {
        user: Some(WRITER),
        name: "made é".to_owned(),
        at: 5,
    };
    assert!(entry.made == made);
    let changed = By {
        user: Some(MEMBER),
        name: Some("changed é".to_owned()),
        at: Some(9),
    };
    assert!(entry.changed == Some(changed));
}

#[test]
fn every_table_gives_back_what_was_put_in() -> Done {
    let (_, store, db) = new_store("back")?;
    one_of_each(&store)?;
    let put = kept(r#"{"k":"é","unknown":[1]}"#)?;
    read(&store, |r| {
        assert_eq!(counts(r, 1, WRITER)?, vec![1; 21]);
        macro_rules! entry {
            ($($table:ident),+) => {$({
                let row = $table::get(r, ProfileId(1), 1)?.expect(stringify!($table));
                as_made(&row);
                assert_eq!(r.open(&row.body).as_ref(), Ok(&put));
            })+};
        }
        entry!(
            journal,
            med_entries,
            med_doses,
            med_supply,
            family_entries,
            followups,
            cost_plans,
            cost_bills,
            claim_appeals,
            visit_preps
        );
        let reminder = med_reminders::get(r, ProfileId(1), 1)?.expect("the reminder");
        as_made(&reminder.entry);
        assert_eq!((reminder.remind, reminder.paused), (1, 0));
        let plan = insurance_plans::get(r, ProfileId(1), 1)?.expect("the plan");
        as_made(&plan.entry);
        assert_eq!(plan.front.as_deref(), Some("a.img"));
        assert_eq!(plan.front_type.as_deref(), Some("png"));
        assert_eq!(plan.back.as_deref(), Some("b.img"));
        assert_eq!(plan.back_type.as_deref(), Some("webp"));
        let request = records_requests::get(r, ProfileId(1), 1)?.expect("the request");
        as_made(&request.entry);
        assert_eq!(request.import_id, Some(1));
        let found = VisitPrepItem::visible_to(UserId(WRITER))
            .get(r, ProfileId(1), 1)?
            .expect("the item");
        assert_eq!((found.prep_id, found.private_to), (Some(1), None));
        assert_eq!(found.entry.made.name, "u");
        assert!(found.entry.changed.is_none());
        assert_eq!(r.open(&found.entry.body).as_ref(), Ok(&put));
        let photo = journal_photos::get(r, ProfileId(1), 1)?.expect("the photo");
        assert_eq!(
            (photo.entry_id, photo.spot_id, photo.bytes),
            (Some(1), Some(1), 2)
        );
        assert_eq!((photo.file.as_str(), photo.kind.as_str()), ("f.img", "png"));
        let mark = cost_marks::get(r, ProfileId(1), 1)?.expect("the mark");
        assert_eq!(r.open(&mark.value), Ok(KeptAscii(put.0.clone())));
        assert_eq!(r.open(&mark.target_key), Ok("é".to_owned()));
        let filed = doc_catalog::get(r, ProfileId(1), 1)?.expect("the catalog row");
        assert_eq!(r.open(&filed.key), Ok("é".to_owned()));
        assert_eq!(filed.key_hash, "h");
        Ok(())
    })?;
    // each in its column's style
    assert_eq!(
        opened(&db, "journal", "body", 1)?,
        r#"{"k":"é","unknown":[1]}"#
    );
    assert_eq!(
        opened(&db, "cost_marks", "value", 1)?,
        r#"{"k":"\u00e9","unknown":[1]}"#
    );
    assert_eq!(opened(&db, "doc_tags", "name", 1)?, "é");
    Ok(())
}

#[test]
fn a_change_is_said_by_whichever_of_its_columns_holds_something() -> Done {
    let (_, store, db) = new_store("changed")?;
    one_of_each(&store)?;
    let empty = "UPDATE journal SET changed_by = NULL, changed_name = NULL, changed = NULL";
    for (column, value, said) in [
        (
            "changed_by",
            Cell::Integer(MEMBER),
            (Some(MEMBER), None, None),
        ),
        (
            "changed_name",
            Cell::Text("n".to_owned()),
            (None, Some("n"), None),
        ),
        ("changed", Cell::Integer(7), (None, None, Some(7))),
    ] {
        db.execute_batch(empty)?;
        read(&store, |r| {
            assert!(
                journal::get(r, ProfileId(1), 1)?
                    .expect("the row")
                    .changed
                    .is_none()
            );
            Ok(())
        })?;
        set(&db, "journal", column, 1, value)?;
        read(&store, |r| {
            let changed = journal::get(r, ProfileId(1), 1)?.expect("the row").changed;
            let changed = changed.expect(column);
            let found = (changed.user, changed.name.as_deref(), changed.at);
            assert_eq!(found, said);
            Ok(())
        })?;
    }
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
        ($table:expr, $column:expr, |$w:ident, $inside:ident| $sealed:expr, $write:expr) => {{
            let name = format!("{}.{}", $table, $column);
            let Some(Value::Object(of)) = texts.get(name.as_str()) else {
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
                set(&db, $table, $column, 1, Cell::Text(was.clone()))?;
                write(&store, |$w| {
                    let $inside = $w.open(&$sealed).expect(&name);
                    assert!($write);
                    Ok(())
                })?;
                assert_eq!(&opened(&db, $table, $column, 1)?, text, "{name}");
                done.insert(name.clone());
            }
        }};
    }
    macro_rules! column {
        ($table:ident, $column:ident, $change:ident) => {
            again!(
                stringify!($table),
                stringify!($column),
                |w, inside| $table::get(w, ProfileId(1), 1)?.expect("the row").$column,
                $table::update(w, ProfileId(1), 1, &[$table::Change::$change(&inside)])?
            )
        };
    }
    macro_rules! body {
        ($table:ident, |$row:ident| $body:expr) => {
            again!(
                stringify!($table),
                "body",
                |w, inside| {
                    let $row = $table::get(w, ProfileId(1), 1)?.expect("the row");
                    $body
                },
                $table::update(w, ProfileId(1), 1, &[$table::Change::Body(&inside)])?
            )
        };
    }
    body!(journal, |row| row.body);
    body!(med_entries, |row| row.body);
    body!(med_doses, |row| row.body);
    body!(med_supply, |row| row.body);
    body!(family_entries, |row| row.body);
    body!(followups, |row| row.body);
    body!(cost_plans, |row| row.body);
    body!(cost_bills, |row| row.body);
    body!(claim_appeals, |row| row.body);
    body!(visit_preps, |row| row.body);
    body!(med_reminders, |row| row.entry.body);
    body!(insurance_plans, |row| row.entry.body);
    body!(records_requests, |row| row.entry.body);
    body!(doc_catalog, |row| row.body);
    body!(doc_links, |row| row.body);
    body!(doc_rules, |row| row.body);
    let items = VisitPrepItem::visible_to(UserId(WRITER));
    again!(
        "visit_prep_items",
        "body",
        |w, inside| items.get(w, ProfileId(1), 1)?.expect("the item").entry.body,
        items.update(w, ProfileId(1), 1, &[ItemChange::Body(&inside)])?
    );
    again!(
        "journal_spots",
        "name",
        |w, inside| journal_spots::get(w, ProfileId(1), 1)?
            .expect("the row")
            .name,
        journal_spots::update(w, ProfileId(1), 1, &[journal_spots::Change::Name(&inside)])?
    );
    column!(cost_marks, target_key, TargetKey);
    column!(cost_marks, value, Value);
    column!(doc_catalog, key, Key);
    column!(doc_tags, name, Name);
    assert_eq!(done.len(), 22);
    Ok(())
}

/// A visit prep's item is an object, or a string: a draft an older version moved in
#[test]
fn a_body_that_is_no_object_is_read_and_written_back_the_same() -> Done {
    let (_, store, db) = new_store("no_object")?;
    one_of_each(&store)?;
    let items = VisitPrepItem::visible_to(UserId(WRITER));
    for text in [r#""Ask é\nand this""#, "[1,2.0,null]", "3", "null", "true"] {
        let body = kept(text)?;
        write(&store, |w| {
            assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Body(&body)])?);
            let item = items.get(w, ProfileId(1), 1)?.expect("the item");
            let inside = w.open(&item.entry.body).expect(text);
            assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Body(&inside)])?);
            Ok(())
        })?;
        assert_eq!(opened(&db, "visit_prep_items", "body", 1)?, text);
    }
    Ok(())
}

#[test]
fn one_field_changed_changes_nothing_else() -> Done {
    let (_, store, db) = new_store("one_field")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    write(&store, |w| {
        let changes = [med_reminders::Change::Paused(1)];
        assert!(med_reminders::update(w, ProfileId(1), 1, &changes)?);
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Position(4)])?);
        Ok(())
    })?;
    let mut after = whole(&db)?;
    let reminder = &mut after.get_mut("med_reminders").expect("rows")[0];
    assert_eq!(reminder[10], Cell::Integer(1));
    reminder[10] = Cell::Integer(0);
    let item = &mut after.get_mut("visit_prep_items").expect("rows")[0];
    assert_eq!(item[4], Cell::Integer(4));
    item[4] = Cell::Integer(0);
    assert_eq!(after, before);
    Ok(())
}

#[test]
fn every_column_of_an_item_can_be_changed() -> Done {
    let (_, store, db) = new_store("item_columns")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        let changes = [
            ItemChange::Private(true),
            ItemChange::Position(7),
            ItemChange::Body(&body),
            ItemChange::ChangedBy(Some(WRITER)),
            ItemChange::ChangedName(Some("n")),
            ItemChange::Changed(Some(8)),
        ];
        assert!(items.update(w, ProfileId(1), 1, &changes)?);
        let item = items.get(w, ProfileId(1), 1)?.expect("the item");
        assert_eq!((item.prep_id, item.private_to), (Some(1), Some(WRITER)));
        assert_eq!(w.open(&item.entry.body), Ok(kept_empty()));
        let changed = item.entry.changed.expect("changed");
        let said = (changed.user, changed.name.as_deref(), changed.at);
        assert_eq!(said, (Some(WRITER), Some("n"), Some(8)));
        assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Private(false)])?);
        assert_eq!(
            items.get(w, ProfileId(1), 1)?.expect("the item").private_to,
            None
        );
        Ok(())
    })?;
    let place = stored(&db, "visit_prep_items", "position", 1)?;
    assert_eq!(place, Cell::Integer(7));
    Ok(())
}

fn kept_empty() -> Kept {
    Kept(Value::Object(Default::default()))
}

#[test]
fn a_damaged_or_plain_value_is_unread_and_left() -> Done {
    let (_, store, db) = new_store("damaged")?;
    one_of_each(&store)?;
    for (value, plain) in [
        (Cell::Text("enc:1:AAAA".to_owned()), false),
        (Cell::Text("{\"k\":1}".to_owned()), true),
        (Cell::Blob(vec![0, 1]), false),
    ] {
        let why = if plain {
            Unread::NotAsWritten
        } else {
            Unread::Damaged
        };
        set(&db, "journal", "body", 1, value.clone())?;
        set(&db, "visit_prep_items", "body", 1, value.clone())?;
        write(&store, |w| {
            let row = journal::of_profile(w, ProfileId(1))?
                .next()
                .expect("still comes")?;
            assert_eq!(w.open(&row.body), Err(why));
            let changes = [journal::Change::Changed(Some(2))];
            assert!(journal::update(w, ProfileId(1), 1, &changes)?);
            let items = VisitPrepItem::visible_to(UserId(WRITER));
            let item = items
                .of_profile(w, ProfileId(1))?
                .next()
                .expect("still comes")?;
            assert_eq!(w.open(&item.entry.body), Err(why));
            assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Private(true)])?);
            assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Private(false)])?);
            Ok(())
        })?;
        assert_eq!(stored(&db, "journal", "body", 1)?, value);
        assert_eq!(stored(&db, "visit_prep_items", "body", 1)?, value);
    }
    Ok(())
}

#[test]
fn a_row_of_another_profile_is_not_read_changed_or_removed() -> Done {
    let (_, store, db) = new_store("others")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    read(&store, |r| {
        assert_eq!(counts(r, 2, STRANGER)?, vec![0; 21]);
        Ok(())
    })?;
    macro_rules! refused {
        ($($table:ident),+) => {
            write(&store, |w| {
                $(
                    assert!($table::get(w, ProfileId(2), 1)?.is_none(), stringify!($table));
                    assert!(!$table::update(w, ProfileId(2), 1, &[])?, stringify!($table));
                    assert!(!$table::delete(w, ProfileId(2), 1)?, stringify!($table));
                )+
                Ok(())
            })?
        };
    }
    refused!(
        journal,
        journal_photos,
        journal_spots,
        med_entries,
        med_doses,
        med_reminders,
        med_supply,
        family_entries,
        followups,
        insurance_plans,
        cost_plans,
        cost_bills,
        cost_marks,
        claim_appeals,
        records_requests,
        doc_catalog,
        doc_tags,
        doc_links,
        doc_rules
    );
    write(&store, |w| {
        assert!(visit_preps::get(w, ProfileId(2), 1)?.is_none());
        assert!(!visit_preps::update(w, ProfileId(2), 1, &[])?);
        // the writer is of both profiles: it is the profile named that holds
        for reader in [STRANGER, WRITER] {
            let items = VisitPrepItem::visible_to(UserId(reader));
            assert!(items.get(w, ProfileId(2), 1)?.is_none());
            assert!(!items.update(w, ProfileId(2), 1, &[ItemChange::Position(3)])?);
            assert!(!items.update(w, ProfileId(2), 1, &[ItemChange::Private(true)])?);
            assert!(!items.delete(w, ProfileId(2), 1)?);
            assert!(!items.remove_prep(w, ProfileId(2), 1)?);
        }
        Ok(())
    })?;
    assert_eq!(whole(&db)?, before);
    Ok(())
}

#[test]
fn a_row_is_never_made_to_point_into_another_profile() -> Done {
    let (_, store, db) = new_store("pointing")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    let body = kept("{}")?;
    let refused = |f: &dyn Fn(&Write<'_>) -> Result<(), StoreError>| {
        assert_eq!(write(&store, |w| f(w)), Err(StoreError::Constraint));
    };
    let photo = |entry_id, spot_id| journal_photos::New {
        id: None,
        entry_id,
        file: "g.img",
        kind: "png",
        bytes: 1,
        created: 1,
        created_by: None,
        spot_id,
    };
    refused(&|w| journal_photos::insert(w, ProfileId(2), &photo(Some(1), None)).map(drop));
    refused(&|w| journal_photos::insert(w, ProfileId(2), &photo(None, Some(1))).map(drop));
    refused(&|w| {
        let new = shaped!(records_requests, &body, import_id: Some(1));
        records_requests::insert(w, ProfileId(2), &new).map(drop)
    });
    refused(&|w| {
        let items = VisitPrepItem::visible_to(UserId(STRANGER));
        items
            .insert(w, ProfileId(2), &item(Some(1), false, STRANGER, &body))
            .map(drop)
    });
    refused(&|w| {
        let change = [journal_photos::Change::EntryId(Some(9))];
        journal_photos::update(w, ProfileId(1), 1, &change).map(drop)
    });
    assert_eq!(whole(&db)?, before);
    Ok(())
}

/// Profile 1's shared item (1) and, in the same prep, one private to the writer (2) and one to the member (3)
fn private_items(store: &Store) -> Done {
    one_of_each(store)?;
    let body = kept("{}")?;
    write(store, |w| {
        for writer in [WRITER, MEMBER] {
            let items = VisitPrepItem::visible_to(UserId(writer));
            items.insert(w, ProfileId(1), &item(Some(1), true, writer, &body))?;
        }
        Ok(())
    })?;
    Ok(())
}

fn seen(read: &Read<'_>, reader: Option<i64>) -> Result<Vec<i64>, StoreError> {
    let items = VisitPrepItem::visible_to(reader.map(UserId));
    let ids: Vec<i64> = items
        .of_profile(read, ProfileId(1))?
        .map(|item| item.map(|item| item.entry.id))
        .collect::<Result<_, _>>()?;
    // one at a time, the same
    for id in 1..=4 {
        let found = items.get(read, ProfileId(1), id)?.is_some();
        assert_eq!(found, ids.contains(&id), "item {id} for {reader:?}");
    }
    Ok(ids)
}

#[test]
fn a_private_item_is_its_writers_alone() -> Done {
    let (_, store, db) = new_store("private")?;
    private_items(&store)?;
    read(&store, |r| {
        assert_eq!(seen(r, Some(WRITER))?, [1, 2]);
        assert_eq!(seen(r, Some(MEMBER))?, [1, 3]);
        assert_eq!(seen(r, Some(STRANGER))?, [1]);
        assert_eq!(seen(r, None)?, [1]);
        Ok(())
    })?;
    let before = whole(&db)?;
    let body = kept("{}")?;
    write(&store, |w| {
        for reader in [Some(WRITER), Some(STRANGER), None] {
            let items = VisitPrepItem::visible_to(reader.map(UserId));
            for change in [
                ItemChange::Body(&body),
                ItemChange::Private(false),
                ItemChange::Private(true),
                ItemChange::Position(0),
            ] {
                assert!(!items.update(w, ProfileId(1), 3, &[change])?);
            }
            assert!(!items.update(w, ProfileId(1), 3, &[])?);
            assert!(!items.delete(w, ProfileId(1), 3)?);
        }
        Ok(())
    })?;
    assert_eq!(whole(&db)?, before);
    write(&store, |w| {
        assert!(VisitPrepItem::visible_to(UserId(MEMBER)).delete(w, ProfileId(1), 3)?);
        Ok(())
    })?;
    Ok(())
}

/// The items are those the reader saw when the walk was made, and still sees when it comes to each
#[test]
fn a_walk_gives_no_item_that_was_or_became_private() -> Done {
    let (_, store, _db) = new_store("walk")?;
    private_items(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let writer = VisitPrepItem::visible_to(UserId(WRITER));
        let last = writer.insert(w, ProfileId(1), &item(Some(1), false, WRITER, &body))?;
        let mut walked = Vec::new();
        for found in VisitPrepItem::visible_to(UserId(MEMBER)).of_profile(w, ProfileId(1))? {
            walked.push(found?.entry.id);
            if walked.len() == 1 {
                assert!(writer.update(w, ProfileId(1), 2, &[ItemChange::Private(false)])?);
                assert!(writer.update(w, ProfileId(1), last, &[ItemChange::Private(true)])?);
            }
        }
        assert_eq!(walked, [1, 3]);
        Ok(())
    })?;
    Ok(())
}

/// Nothing another account does tells it that a private item is there, a damaged one too
#[test]
fn a_damaged_private_item_is_no_error_to_others() -> Done {
    let (_, store, db) = new_store("damaged_private")?;
    private_items(&store)?;
    let text = Cell::Text("x".to_owned());
    set(&db, "visit_prep_items", "created", 3, text)?;
    read(&store, |r| {
        assert_eq!(seen(r, Some(WRITER))?, [1, 2]);
        assert_eq!(seen(r, None)?, [1]);
        assert_eq!(in_prep(r, Some(WRITER), 1, Some(1))?, [1, 2]);
        let items = VisitPrepItem::visible_to(UserId(MEMBER));
        let wrong = StoreError::Body {
            table: "visit_prep_items",
            column: "created",
        };
        assert_eq!(items.get(r, ProfileId(1), 3).map(drop), Err(wrong));
        Ok(())
    })?;
    Ok(())
}

fn in_prep(
    read: &Read<'_>,
    reader: Option<i64>,
    profile: i64,
    prep: Option<i64>,
) -> Result<Vec<i64>, StoreError> {
    VisitPrepItem::visible_to(reader.map(UserId))
        .in_prep(read, ProfileId(profile), prep)?
        .map(|item| item.map(|item| item.entry.id))
        .collect()
}

#[test]
fn a_preps_items_come_in_the_order_of_their_places() -> Done {
    let (_, store, _db) = new_store("in_prep")?;
    private_items(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let writer = VisitPrepItem::visible_to(UserId(WRITER));
        // 1, 2 the writer's and 3 the member's are at 0, 1, 2; 4 and 5 are in the general prep
        writer.insert(w, ProfileId(1), &item(None, false, WRITER, &body))?;
        writer.insert(w, ProfileId(1), &item(None, false, WRITER, &body))?;
        assert!(writer.update(w, ProfileId(1), 1, &[ItemChange::Position(9)])?);
        assert!(writer.update(w, ProfileId(1), 5, &[ItemChange::Position(-1)])?);
        // 6: in the same place as 2, so after it
        let last = writer.insert(w, ProfileId(1), &item(Some(1), false, WRITER, &body))?;
        assert!(writer.update(w, ProfileId(1), last, &[ItemChange::Position(1)])?);
        assert_eq!(in_prep(w, Some(WRITER), 1, Some(1))?, [2, 6, 1]);
        assert_eq!(in_prep(w, Some(MEMBER), 1, Some(1))?, [6, 3, 1]);
        assert_eq!(in_prep(w, None, 1, Some(1))?, [6, 1]);
        assert_eq!(in_prep(w, Some(WRITER), 1, None)?, [5, 4]);
        assert_eq!(in_prep(w, Some(WRITER), 2, Some(1))?, [0_i64; 0]);
        assert_eq!(in_prep(w, Some(WRITER), 2, None)?, [0_i64; 0]);
        // what the reader didn't see when the walk was made isn't in it, wherever its place is
        assert!(writer.update(w, ProfileId(1), 2, &[ItemChange::Position(20)])?);
        let mut walked = Vec::new();
        for found in VisitPrepItem::visible_to(UserId(MEMBER)).in_prep(w, ProfileId(1), Some(1))? {
            walked.push(found?.entry.id);
            if walked.len() == 1 {
                assert!(writer.update(w, ProfileId(1), 2, &[ItemChange::Private(false)])?);
            }
        }
        assert_eq!(walked, [6, 3, 1]);
        Ok(())
    })?;
    Ok(())
}

/// A place a caller sends is held to what the store can put items after
#[test]
fn a_place_out_of_range_is_refused() -> Done {
    let (_, store, db) = new_store("range")?;
    one_of_each(&store)?;
    let before = whole(&db)?;
    let items = VisitPrepItem::visible_to(UserId(WRITER));
    for place in [i64::MIN, -2, 2_147_483_647, i64::MAX] {
        let changed = write(&store, |w| {
            items.update(w, ProfileId(1), 1, &[ItemChange::Position(place)])
        });
        assert_eq!(changed, Err(StoreError::Constraint), "{place}");
    }
    assert_eq!(whole(&db)?, before);
    for place in [-1, 2_147_483_646] {
        write(&store, |w| {
            assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Position(place)])?);
            Ok(())
        })?;
        let found = stored(&db, "visit_prep_items", "position", 1)?;
        assert_eq!(found, Cell::Integer(place));
    }
    Ok(())
}

/// Places no caller can send, as damage can leave them
fn damaged_places() -> [Cell; 5] {
    [
        Cell::Real(2.5),
        Cell::Integer(i64::MAX),
        Cell::Text("x".to_owned()),
        Cell::Real(9e99),
        Cell::Blob(vec![1]),
    ]
}

/// Another's private item at a place nothing can follow stops nobody: not an insert, a walk or a removal
#[test]
fn a_damaged_place_stops_nothing() -> Done {
    for (n, damaged) in damaged_places().into_iter().enumerate() {
        let (_, store, db) = new_store(&format!("damaged_place_{n}"))?;
        private_items(&store)?;
        let body = kept("{}")?;
        // 3 the member's private one in the prep, 4 one in the general prep
        write(&store, |w| {
            let member = VisitPrepItem::visible_to(UserId(MEMBER));
            member.insert(w, ProfileId(1), &item(None, true, MEMBER, &body))?;
            Ok(())
        })?;
        for id in [3, 4] {
            set(&db, "visit_prep_items", "position", id, damaged.clone())?;
        }
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        let member = VisitPrepItem::visible_to(UserId(MEMBER));
        write(&store, |w| {
            // after 1 and 2 in the prep, and first in the general one
            assert_eq!(
                items.insert(w, ProfileId(1), &item(Some(1), false, WRITER, &body))?,
                5
            );
            assert_eq!(
                items.insert(w, ProfileId(1), &item(None, false, WRITER, &body))?,
                6
            );
            // its writer still reads it
            assert!(member.get(w, ProfileId(1), 3)?.is_some(), "{damaged:?}");
            assert_eq!(in_prep(w, Some(MEMBER), 1, Some(1))?.len(), 3);
            Ok(())
        })?;
        for (id, place) in [(5, 2), (6, 0)] {
            let found = stored(&db, "visit_prep_items", "position", id)?;
            assert_eq!(found, Cell::Integer(place), "{damaged:?}");
        }
        write(&store, |w| {
            // 7: one more of the member's, at a place that can be followed: it moves after 6, whatever 4 holds
            let id = member.insert(w, ProfileId(1), &item(Some(1), true, MEMBER, &body))?;
            assert!(member.update(w, ProfileId(1), id, &[ItemChange::Position(-1)])?);
            assert!(items.remove_prep(w, ProfileId(1), 1)?);
            let mine = in_prep(w, Some(MEMBER), 1, None)?;
            assert_eq!(mine.len(), 4, "{damaged:?}");
            Ok(())
        })?;
        for id in [3, 4] {
            let found = stored(&db, "visit_prep_items", "position", id)?;
            assert_eq!(found, damaged);
        }
        let found = stored(&db, "visit_prep_items", "position", 7)?;
        assert_eq!(found, Cell::Integer(1), "{damaged:?}");
    }
    Ok(())
}

/// What an export says of an item comes back as it was given
#[test]
fn a_new_item_keeps_all_that_is_said_of_it() -> Done {
    let (_, store, _db) = new_store("said")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        let new = NewItem {
            created_name: "made é",
            created: 11,
            changed_by: Some(MEMBER),
            changed_name: Some("changed é"),
            changed: Some(12),
            ..item(None, true, WRITER, &body)
        };
        let id = items.insert(w, ProfileId(1), &new)?;
        let found = items.get(w, ProfileId(1), id)?.expect("the item");
        assert_eq!((found.prep_id, found.private_to), (None, Some(WRITER)));
        let made = &found.entry.made;
        let said = (made.user, made.name.as_str(), made.at);
        assert_eq!(said, (Some(WRITER), "made é", 11));
        let changed = found.entry.changed.as_ref().expect("changed");
        let said = (changed.user, changed.name.as_deref(), changed.at);
        assert_eq!(said, (Some(MEMBER), Some("changed é"), Some(12)));
        assert_eq!(w.open(&found.entry.body), Ok(kept_empty()));
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_private_item_needs_its_writer() -> Done {
    let (_, store, db) = new_store("needs_writer")?;
    one_of_each(&store)?;
    let body = kept("{}")?;
    let before = whole(&db)?;
    let refused = |reader: Option<i64>, writer: Option<i64>| {
        let new = NewItem {
            created_by: writer,
            ..item(None, true, WRITER, &body)
        };
        let made = write(&store, |w| {
            VisitPrepItem::visible_to(reader.map(UserId)).insert(w, ProfileId(1), &new)
        });
        assert_eq!(made, Err(StoreError::Constraint), "{reader:?} {writer:?}");
    };
    refused(None, Some(WRITER));
    refused(None, None);
    refused(Some(MEMBER), Some(WRITER));
    refused(Some(WRITER), None);
    // the shared item is the writer's: another can't keep it to itself
    for reader in [Some(MEMBER), None] {
        let changed = write(&store, |w| {
            let items = VisitPrepItem::visible_to(reader.map(UserId));
            items.update(w, ProfileId(1), 1, &[ItemChange::Private(true)])
        });
        assert_eq!(changed, Err(StoreError::Constraint));
    }
    assert_eq!(whole(&db)?, before);
    write(&store, |w| {
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        assert!(items.update(w, ProfileId(1), 1, &[ItemChange::Private(true)])?);
        assert_eq!(
            items.get(w, ProfileId(1), 1)?.expect("the item").private_to,
            Some(WRITER)
        );
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_new_item_is_put_last_in_its_prep() -> Done {
    let (_, store, db) = new_store("last")?;
    private_items(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let items = VisitPrepItem::visible_to(UserId(WRITER));
        // 4: after the member's private one, which the writer doesn't see
        items.insert(w, ProfileId(1), &item(Some(1), false, WRITER, &body))?;
        // 5, 6: each prep its own, the general one too
        items.insert(w, ProfileId(1), &item(None, false, WRITER, &body))?;
        items.insert(w, ProfileId(1), &item(None, false, WRITER, &body))?;
        // 7: and each profile
        items.insert(w, ProfileId(2), &item(None, false, WRITER, &body))?;
        Ok(())
    })?;
    let places: Vec<i64> = items_stored(&db)?.iter().map(|item| item.2).collect();
    assert_eq!(places, [0, 1, 2, 3, 0, 1, 0]);
    Ok(())
}

/// Each item's id, prep, place and whom it is kept to
type Stored = (i64, Option<i64>, i64, Option<i64>);

fn items_stored(db: &Connection) -> Made<Vec<Stored>> {
    let mut statement =
        db.prepare("SELECT id, prep_id, position, private_to FROM visit_prep_items ORDER BY id")?;
    let rows = statement.query_map([], |row| {
        Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?))
    })?;
    Ok(rows.collect::<Result<_, _>>()?)
}

#[test]
fn a_prep_removed_leaves_others_private_items_in_the_general_one() -> Done {
    let (_, store, db) = new_store("remove_prep")?;
    private_items(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let member = VisitPrepItem::visible_to(UserId(MEMBER));
        // 4: a second of the member's, placed before its first; 5: one in the general prep
        let id = member.insert(w, ProfileId(1), &item(Some(1), true, MEMBER, &body))?;
        assert!(member.update(w, ProfileId(1), id, &[ItemChange::Position(0)])?);
        member.insert(w, ProfileId(1), &item(None, false, MEMBER, &body))?;
        // 6: far down another profile's general prep, which has no part in the places of this one
        let theirs = VisitPrepItem::visible_to(UserId(STRANGER));
        let other = theirs.insert(w, ProfileId(2), &item(None, false, STRANGER, &body))?;
        assert!(theirs.update(w, ProfileId(2), other, &[ItemChange::Position(50)])?);
        // and another profile moves nothing by naming this prep
        assert!(!theirs.remove_prep(w, ProfileId(2), 1)?);
        assert_eq!(
            member.get(w, ProfileId(1), 3)?.expect("there").prep_id,
            Some(1)
        );
        // 7: one the member shares in the prep, which goes with it
        member.insert(w, ProfileId(1), &item(Some(1), false, MEMBER, &body))?;
        assert!(VisitPrepItem::visible_to(UserId(WRITER)).remove_prep(w, ProfileId(1), 1)?);
        assert!(!VisitPrepItem::visible_to(UserId(WRITER)).remove_prep(w, ProfileId(1), 1)?);
        assert!(visit_preps::get(w, ProfileId(1), 1)?.is_none());
        Ok(())
    })?;
    let member = Some(MEMBER);
    assert_eq!(
        items_stored(&db)?,
        [
            (3, None, 2, member),
            (4, None, 1, member),
            (5, None, 0, None),
            (6, None, 50, None)
        ]
    );
    Ok(())
}

#[test]
fn a_prep_removed_by_nobody_keeps_every_private_item() -> Done {
    let (_, store, db) = new_store("remove_prep_nobody")?;
    private_items(&store)?;
    write(&store, |w| {
        assert!(VisitPrepItem::visible_to(None).remove_prep(w, ProfileId(1), 1)?);
        Ok(())
    })?;
    assert_eq!(
        items_stored(&db)?,
        [(2, None, 0, Some(WRITER)), (3, None, 1, Some(MEMBER))]
    );
    Ok(())
}

#[test]
fn leaving_a_profile_unshares_items() -> Done {
    let (_, store, db) = new_store("leaving")?;
    private_items(&store)?;
    let body = kept("{}")?;
    write(&store, |w| {
        let items = VisitPrepItem::visible_to(UserId(MEMBER));
        items.insert(w, ProfileId(1), &item(None, false, MEMBER, &body))?;
        Ok(())
    })?;
    db.execute_batch("DELETE FROM memberships WHERE user_id = 2 AND profile_id = 1")?;
    read(&store, |r| {
        // its private item is gone; what it shared stays, and the other's private one
        assert_eq!(seen(r, Some(MEMBER))?, [1, 4]);
        assert_eq!(seen(r, Some(WRITER))?, [1, 2, 4]);
        Ok(())
    })?;
    Ok(())
}

/// By the trigger the account's memberships fire, and by the foreign key of `private_to` without it
#[test]
fn an_account_removed_takes_its_private_items() -> Done {
    let key_alone = "DROP TRIGGER visit_prep_items_unshared;";
    for (test, without) in [("removed", ""), ("removed_by_the_key", key_alone)] {
        let (_, store, db) = new_store(test)?;
        private_items(&store)?;
        db.execute_batch(without)?;
        db.execute_batch("DELETE FROM users WHERE id = 1")?;
        read(&store, |r| {
            assert_eq!(seen(r, Some(MEMBER))?, [1, 3]);
            let shared = VisitPrepItem::visible_to(None).get(r, ProfileId(1), 1)?;
            let made = shared.expect("stays").entry.made;
            assert_eq!((made.user, made.name.as_str()), (None, "u"));
            Ok(())
        })?;
        assert_eq!(items_stored(&db)?.len(), 2, "{test}");
    }
    Ok(())
}

#[test]
fn debug_says_nothing_a_row_holds() -> Done {
    let (_, store, _db) = new_store("debug")?;
    private_items(&store)?;
    read(&store, |r| {
        let found = VisitPrepItem::visible_to(UserId(WRITER))
            .get(r, ProfileId(1), 2)?
            .expect("the item");
        assert_eq!(format!("{found:?}"), "VisitPrepItem");
        assert_eq!(format!("{:?}", found.entry), "Entry");
        assert_eq!(format!("{:?}", found.entry.made), "By");
        assert_eq!(
            format!("{:?}", VisitPrepItem::visible_to(UserId(WRITER))),
            "VisibleItems"
        );
        let reminder = med_reminders::get(r, ProfileId(1), 1)?.expect("the row");
        assert_eq!(format!("{reminder:?}"), "MedReminder");
        let plan = insurance_plans::get(r, ProfileId(1), 1)?.expect("the row");
        assert_eq!(format!("{plan:?}"), "InsurancePlan");
        let request = records_requests::get(r, ProfileId(1), 1)?.expect("the row");
        assert_eq!(format!("{request:?}"), "RecordsRequest");
        Ok(())
    })?;
    Ok(())
}

/// The versions 0.4.2 makes (`stale.rev`) of a body stored as `stored <table>`, changed at 1794744000
const VERSIONS: [(&str, &str); 12] = [
    ("med_entries", "e69c4a397715e6f73025"),
    ("family_entries", "ea82781746c4d5b7c602"),
    ("med_doses", "1ad9a96ba11e27f03ed4"),
    ("med_supply", "4da997a24358f14da003"),
    ("followups", "6de12e0ea8e6450a04a3"),
    ("records_requests", "8903d65cbd7c8b196b65"),
    ("claim_appeals", "c88e7b8cc13c89c10aee"),
    ("cost_plans", "0d99a272406ee4f353c6"),
    ("cost_bills", "c953e9ba6bfa8ab58d5c"),
    ("insurance_plans", "a1203cbeaf7dbf36444f"),
    ("visit_preps", "cbb04cd31d7007a17582"),
    ("visit_prep_items", "ef127583a1b681d76278"),
];

#[test]
fn each_listed_row_s_version_is_0_4_2_s_of_the_row_as_stored() -> Done {
    let (_, store, db) = new_store("versions")?;
    let add = |table: &str, id: i64, profile: i64, body: Cell, changed: Option<i64>| -> Done {
        let sql = format!(
            "INSERT INTO {table}(id, profile_id, body, created_name, created, changed)
             VALUES(?1, ?2, ?3, 'u', 5, ?4)"
        );
        db.execute(&sql, params![id, profile, body, changed])?;
        Ok(())
    };
    let stored = |table: &str| Cell::Text(format!("stored {table}"));
    for (table, _) in VERSIONS {
        if table == "visit_prep_items" {
            let sql = "INSERT INTO visit_prep_items(id, profile_id, position, body, created_name, created, changed)
                       VALUES(1, 1, 0, 'stored visit_prep_items', 'u', 5, 1794744000)";
            db.execute(sql, [])?;
        } else {
            add(table, 1, 1, stored(table), Some(1_794_744_000))?;
        }
    }
    // a stamp that is no whole number, which Python writes its own way, and a body that is no text
    let odd = "INSERT INTO followups(id, profile_id, body, created_name, created, changed)
               VALUES(?1, 1, ?2, 'u', 5, ?3)";
    db.execute(odd, params![5, "stored followups", 1e300])?;
    db.execute(
        "INSERT INTO followups(id, profile_id, body, created_name, created)
         VALUES(6, 1, CAST(x'ff' AS TEXT), 'u', 5)",
        [],
    )?;
    add("followups", 2, 1, stored("never"), None)?;
    add("followups", 3, 2, stored("followups"), Some(1_794_744_000))?;
    add("followups", 4, 1, Cell::Blob(vec![1]), None)?;
    // a schedule line's takes Remind me and paused too, which are set alone
    let sql = "INSERT INTO med_reminders(id, profile_id, body, remind, paused, created_name, created, changed)
               VALUES(?1, 1, 'stored med_reminders', ?2, ?3, 'u', 5, ?4)";
    db.execute(sql, params![1, 1, 0, 1_794_744_000])?;
    db.execute(sql, params![2, 0, 1_794_744_000, 1_794_744_000])?;

    let found = read(&store, |r| versions::of_profile(r, ProfileId(1)))?;
    for (table, version) in VERSIONS {
        assert_eq!(found.of(table, 1), Some(version), "{table}");
    }
    assert_eq!(found.of("followups", 2), Some("ea030e5275e0b5a395ff"));
    assert_eq!(found.of("med_reminders", 1), Some("9b08b3abdf25576f40de"));
    assert_eq!(found.of("med_reminders", 2), Some("ba525c5a42268aba83de"));
    assert_eq!(found.of("followups", 5), Some("dcb96062b887b4b8b8ff"));
    // another profile's row, a body of bytes or of no UTF-8, no such row
    for id in [3, 4, 6, 9] {
        assert_eq!(found.of("followups", id), None, "{id}");
        // which no version matches, not even none
        assert!(!found.same("followups", id, Some("")), "{id}");
        assert!(!found.same("followups", id, None), "{id}");
    }
    let (table, version) = VERSIONS[0];
    assert!(found.same(table, 1, Some(version)));
    for was in [None, Some(""), Some("ea82781746c4d5b7c602")] {
        assert!(!found.same(table, 1, was), "{was:?}");
    }

    // one row alone is told as with the rest, and only the profile's own
    for (table, version) in VERSIONS {
        let one = read(&store, |r| versions::of_row(r, ProfileId(1), table, 1))?;
        assert_eq!(one.of(table, 1), Some(version), "{table}");
        let theirs = read(&store, |r| versions::of_row(r, ProfileId(2), table, 1))?;
        assert_eq!(theirs.of(table, 1), None, "{table}");
    }
    let one = read(&store, |r| {
        versions::of_row(r, ProfileId(1), "followups", 2)
    })?;
    assert_eq!(
        (one.of("followups", 1), one.of("followups", 2).is_some()),
        (None, true)
    );
    let none = read(&store, |r| versions::of_row(r, ProfileId(1), "profiles", 1));
    assert!(matches!(none, Err(StoreError::Constraint)));

    // and the rows of one table, without the others'
    let of_table = read(&store, |r| versions::of_table(r, ProfileId(1), "followups"))?;
    for id in [1, 2, 3, 4, 5, 6, 9] {
        assert_eq!(of_table.of("followups", id), found.of("followups", id));
    }
    assert_eq!(of_table.of("med_reminders", 1), None);
    let none = read(&store, |r| versions::of_table(r, ProfileId(1), "profiles"));
    assert!(matches!(none, Err(StoreError::Constraint)));
    Ok(())
}

// ------------------------------------------------------------ the documents, by their hashes

fn entry<'g>(hash: &'g str, body: &'g Kept, by: Option<UserId>, at: i64) -> Keep<'g> {
    Keep {
        key_hash: hash,
        key: "made:key",
        body,
        by,
        at,
    }
}

#[test]
fn a_document_s_row_is_made_once_and_then_replaced() -> Done {
    let (_, store, _db) = new_store("entries-documents-keep")?;
    let (first, second) = (kept(r#"{"note":"a"}"#)?, kept(r#"{"note":"b"}"#)?);
    let (ours, theirs) = (ProfileId(1), ProfileId(2));
    write(&store, |w| {
        let id = keep(w, ours, &entry("h", &first, Some(UserId(WRITER)), 10))?;
        let other = keep(w, theirs, &entry("h", &first, None, 10))?;
        assert_ne!(id, other);
        assert_eq!(
            keep(w, ours, &entry("h", &second, Some(UserId(MEMBER)), 20))?,
            id
        );
        Ok(())
    })?;
    read(&store, |r| {
        let row = documents::kept(r, ours, "h")?.ok_or(StoreError::Constraint)?;
        assert_eq!(r.open(&row.body).map(|body| body == second), Ok(true));
        assert_eq!(r.open(&row.key).as_deref(), Ok("made:key"));
        let who = (row.created_by, row.created, row.changed_by, row.changed);
        assert_eq!(who, (Some(WRITER), 10, Some(MEMBER), Some(20)));
        let row = documents::kept(r, theirs, "h")?.ok_or(StoreError::Constraint)?;
        assert_eq!((row.changed_by, row.changed), (None, None));
        assert!(documents::kept(r, ours, "x")?.is_none());
        Ok(())
    })?;
    Ok(())
}

#[test]
fn links_are_found_by_either_end() -> Done {
    let (_, store, _db) = new_store("entries-documents-links")?;
    let (ours, theirs) = (ProfileId(1), ProfileId(2));
    let body = kept("{}")?;
    let ids = write(&store, |w| {
        let mut ids = Vec::new();
        for (p, doc, rec) in [
            (ours, "a", "x"),
            (ours, "a", "y"),
            (ours, "b", "x"),
            (theirs, "a", "x"),
        ] {
            let new = doc_links::New {
                id: None,
                doc_hash: doc,
                rec_hash: rec,
                body: &body,
                state: "linked",
                created_by: None,
                created: 1,
            };
            ids.push(doc_links::insert(w, p, &new)?);
        }
        Ok(ids)
    })?;
    let [ax, ay, bx, other] = ids[..] else {
        return Err("four links".into());
    };
    read(&store, |r| {
        assert_eq!(links(r, ours, LinksOf::Profile)?, [ax, ay, bx]);
        assert_eq!(links(r, ours, LinksOf::Document("a"))?, [ax, ay]);
        assert_eq!(links(r, ours, LinksOf::Record("x"))?, [ax, bx]);
        assert_eq!(links(r, theirs, LinksOf::Record("x"))?, [other]);
        assert!(links(r, ours, LinksOf::Record("z"))?.is_empty());
        for (p, which, n) in [
            (ours, LinksOf::Profile, 3),
            (ours, LinksOf::Document("a"), 2),
            (ours, LinksOf::Record("x"), 2),
            (theirs, LinksOf::Record("y"), 0),
        ] {
            assert_eq!(count(r, p, which)?, n);
        }
        let found = |p, doc, rec| Ok::<_, StoreError>(link(r, p, doc, rec)?.map(|row| row.id));
        // another profile may hold the very same
        assert_eq!(found(ours, "a", "x")?, Some(ax));
        assert_eq!(found(theirs, "a", "x")?, Some(other));
        assert_eq!(found(ours, "b", "x")?, Some(bx));
        assert_eq!(found(ours, "b", "y")?, None);
        assert_eq!(found(theirs, "b", "x")?, None);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_tag_s_number_is_known_once_it_was_given() -> Done {
    let (_, store, _db) = new_store("entries-documents-tags")?;
    let (ours, theirs) = (ProfileId(1), ProfileId(2));
    let name = "Made tag".to_owned();
    let new = doc_tags::New {
        id: None,
        name: &name,
        colour: 1,
        created: 1,
    };
    let had = |p, id| read(&store, |r| tag_had(r, p, id));
    assert!(!had(ours, 1)?);
    let (gone, other) = write(&store, |w| {
        let gone = doc_tags::insert(w, ours, &new)?;
        doc_tags::delete(w, ours, gone)?;
        Ok((gone, doc_tags::insert(w, theirs, &new)?))
    })?;
    assert!(had(ours, gone)? && had(theirs, gone)?);
    assert!(had(theirs, other)? && !had(ours, other)?);
    for never in [0, -1, other + 1, i64::MAX, i64::MIN] {
        assert!(!had(ours, never)?, "{never}");
    }
    Ok(())
}
