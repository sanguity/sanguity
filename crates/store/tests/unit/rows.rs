//! What the declarations make, what holds each to the schema, and what needs the writer's own connection

use std::collections::BTreeSet;
use std::error::Error;
use std::fs;
use std::path::Path;

use rusqlite::types::ValueRef;
use vault::key::Keyring;

use super::documents::LinksOf;
use super::*;
use crate::gate::enter;
use crate::open::{Options, Store};
use crate::rows::held::{activity, signin_failures as recorded_failures};
use crate::rows::records::events;
use crate::rows::{ProfileId, UserId};
use crate::schema::Version;
use crate::sealed::{Kept, KeptAscii};
use crate::tx::Read;

type Done = Result<(), Box<dyn Error>>;

fn schema() -> Connection {
    let db = Connection::open_in_memory().unwrap();
    db.execute_batch(include_str!("../../src/schema.sql"))
        .unwrap();
    db
}

/// What SQLite would do to run `sql`
fn plan(db: &Connection, sql: &str) -> Vec<String> {
    let mut statement = db.prepare(&format!("EXPLAIN QUERY PLAN {sql}")).unwrap();
    let steps = statement
        .query_map([1, 2], |row| row.get::<_, String>(3))
        .unwrap();
    steps.collect::<Result<_, _>>().unwrap()
}

/// A row looked for among all of a table's, once for each row of a profile, would take time that grows with the square
/// of the rows: each is found by its number
#[test]
fn a_row_of_a_walk_is_found_by_its_number() {
    let db = schema();
    for def in DECLARED.iter().copied().flatten() {
        let steps = plan(&db, &numbered(def));
        let first = steps.first().unwrap();
        assert!(
            first.starts_with("SEARCH t ") && first.contains("rowid=?"),
            "{}: {steps:?}",
            def.table
        );
    }
}

#[test]
fn a_target_s_corrections_are_found_by_their_index() {
    let steps = plan(&schema(), crate::rows::records::EDITS_OF_TARGET);
    assert!(
        matches!(&*steps, [step] if step.contains("INDEX edits_target")),
        "{steps:?}"
    );
}

/// A profile may hold 20,000 links between documents and records, and each document asks for its own
#[test]
fn links_are_looked_for_by_an_index() {
    let db = schema();
    for (which, by) in [
        (LinksOf::Profile, "(profile_id=?)"),
        (LinksOf::Document("a"), "(profile_id=? AND doc_hash=?)"),
        (LinksOf::Record("x"), "(profile_id=? AND rec_hash=?)"),
    ] {
        let (found, hash) = which.found();
        for sql in [
            format!("SELECT id {found} ORDER BY id"),
            format!("SELECT COUNT(*) {found}"),
        ] {
            let mut statement = db.prepare(&format!("EXPLAIN QUERY PLAN {sql}")).unwrap();
            assert_eq!(statement.parameter_count(), 1 + hash.iter().len(), "{sql}");
            let asked: Vec<&str> = ["1"].into_iter().chain(hash).collect();
            let asked = rusqlite::params_from_iter(asked);
            let steps = statement.query_map(asked, |row| row.get::<_, String>(3));
            let steps: Vec<String> = steps.unwrap().collect::<Result<_, _>>().unwrap();
            let first = steps.first().unwrap();
            assert!(
                first.starts_with("SEARCH doc_links USING ") && first.ends_with(by),
                "{sql}: {steps:?}"
            );
        }
    }
}

/// The names `sql` finds, its `?1` being `of`
fn found(db: &Connection, sql: &str, of: &str) -> Vec<String> {
    let mut statement = db.prepare(sql).unwrap();
    let rows = statement.query_map([of], |row| row.get(0)).unwrap();
    rows.collect::<Result<_, _>>().unwrap()
}

fn columns_of(db: &Connection, table: &str) -> Vec<String> {
    found(db, "SELECT name FROM pragma_table_info(?1)", table)
}

/// The sets of columns of which no two rows of `table` hold the same: its primary key and its whole unique indexes
fn unique(db: &Connection, table: &str) -> Vec<BTreeSet<String>> {
    let primary = found(db, "SELECT name FROM pragma_table_info(?1) WHERE pk", table);
    let indexes = found(
        db,
        // one over an expression, as `settings_key`, says nothing of its columns
        "SELECT l.name FROM pragma_index_list(?1) AS l WHERE l.\"unique\" AND NOT l.partial
             AND NOT EXISTS(SELECT 1 FROM pragma_index_info(l.name) AS i WHERE i.cid = -2)",
        table,
    );
    let mut sets = vec![primary.into_iter().collect::<BTreeSet<_>>()];
    for index in indexes {
        let columns = found(db, "SELECT name FROM pragma_index_info(?1)", &index);
        sets.push(columns.into_iter().collect());
    }
    sets.retain(|set| !set.is_empty());
    sets
}

/// Where a declaration does not say what the schema does
fn faults(db: &Connection, def: &Def) -> Vec<String> {
    let mut faults = Vec::new();
    let table = def.table;
    let there = columns_of(db, table);
    let mut declared: BTreeSet<&str> = def.names().into_iter().collect();
    declared.remove("rowid");
    if declared != there.iter().map(String::as_str).collect() {
        faults.push("its columns".to_owned());
    }
    let own = def.own.first().copied();
    let scoped = !def.whole && own.is_none_or(|own| own == "profile_id");
    let has = |parent: &str, column: &str| columns_of(db, parent).iter().any(|c| c == column);
    // whose a row is, by what the table has
    let held = matches!(own, Some("profile_id" | "user_id"));
    if own.is_some() && !held {
        faults.push("its owner is neither profile_id nor user_id".to_owned());
    }
    if has(table, "profile_id") && !held {
        faults.push("it has profile_id and is not held by it".to_owned());
    }
    // NOT NULL, or in the primary key
    let always = found(
        db,
        "SELECT name FROM pragma_table_info(?1) WHERE \"notnull\" OR pk",
        table,
    );
    let user = always.iter().any(|name| name == "user_id");
    if !has(table, "profile_id") && user && own != Some("user_id") {
        faults.push("its user_id says whose a row is, and is not the owner".to_owned());
    }
    for (parent, _) in def.through {
        if !has(parent, "profile_id") {
            faults.push(format!("through {parent}, which has no profile_id"));
        }
    }
    for column in def.cols {
        for parent in column.parent {
            if !scoped && def.through.is_empty() || !has(parent, "profile_id") {
                faults.push(format!("=> {parent}, which can't be held to the owner"));
            }
        }
    }
    let through = def.through.first().map(|(_, via)| *via);
    let mut statement = db
        .prepare("SELECT \"from\", \"table\" FROM pragma_foreign_key_list(?1)")
        .unwrap();
    let references: Vec<(String, String)> = statement
        .query_map([table], |row| Ok((row.get(0)?, row.get(1)?)))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    for (from, parent) in &references {
        let named = def
            .cols
            .iter()
            .any(|column| column.name == from && column.parent == [parent.as_str()]);
        if (scoped || through.is_some())
            && has(parent, "profile_id")
            && !named
            && through != Some(from.as_str())
        {
            faults.push(format!("{from} names a row of {parent} and has no =>"));
        }
    }
    for (from, parent) in &references {
        if def.whole && always.contains(from) && has(parent, "profile_id") {
            faults.push(format!("install, and {from} names a profile's row"));
        }
    }
    for (parent, via) in def.through {
        if !references
            .iter()
            .any(|(from, to)| from == via && to == parent)
        {
            faults.push(format!(
                "through {via}, which does not name a row of {parent}"
            ));
        }
    }
    let may_be_null = found(
        db,
        "SELECT name FROM pragma_table_info(?1) WHERE NOT \"notnull\" AND NOT pk",
        table,
    );
    if has(table, "private_to") && def.private != ["private_to"] {
        faults.push("it has private_to and its rows are not private by it".to_owned());
    }
    for private in def.private {
        let column = def.cols.iter().any(|column| column.name == *private);
        if !column || !may_be_null.iter().any(|n| n == private) {
            faults.push(format!(
                "private by {private}, which is no column that may be NULL"
            ));
        }
    }
    let owner = def.own.iter().zip(def.own_null).map(|(n, o)| (*n, *o));
    let cols = def.cols.iter().map(|column| (column.name, column.null));
    for (name, optional) in owner.chain(cols) {
        if may_be_null.iter().any(|n| n == name) && !optional {
            faults.push(format!("{name} may be NULL and is no Option"));
        }
    }
    let never = found(
        db,
        "SELECT name FROM pragma_table_info(?1) WHERE \"notnull\"",
        table,
    );
    let whole_numbers = found(
        db,
        "SELECT name FROM pragma_table_info(?1) WHERE type = 'INTEGER'",
        table,
    );
    let owner = def.own.iter().zip(def.own_null).map(|(n, o)| (*n, *o));
    let cols = def.cols.iter().map(|column| (column.name, column.null));
    for (name, optional) in owner.chain(cols) {
        if optional && never.iter().any(|n| n == name) {
            faults.push(format!("{name} is an Option and may never be NULL"));
        }
    }
    for column in def.cols {
        let number = whole_numbers.iter().any(|n| n == column.name);
        if number && !column.integer && column.style.is_none() {
            faults.push(format!("{} is INTEGER and is no whole number", column.name));
        }
        if !number && column.integer {
            faults.push(format!(
                "{} is a whole number and is not INTEGER",
                column.name
            ));
        }
    }
    let named: BTreeSet<String> = [def.key]
        .into_iter()
        .chain(own)
        .map(str::to_owned)
        .collect();
    if def.key != "rowid" && !unique(db, table).iter().any(|set| set.is_subset(&named)) {
        faults.push("its key and owner name more than one row".to_owned());
    }
    faults
}

#[test]
fn every_declaration_says_what_the_schema_does() {
    let db = schema();
    for def in DECLARED.iter().copied().flatten() {
        assert_eq!(faults(&db, def), Vec::<String>::new(), "{}", def.table);
        for column in def.cols {
            // a change under another column's name would write that one
            assert_eq!(
                column.change.to_ascii_lowercase(),
                column.field.replace('_', ""),
                "{}",
                def.table
            );
        }
    }
}

const fn made_up(name: &'static str, null: bool, parent: &'static [&'static str]) -> Column {
    Column {
        name,
        field: name,
        change: name,
        null,
        integer: false,
        flag: false,
        parent,
        style: None,
    }
}

/// `events` as it is declared, but for what is given
fn events_with(cols: &'static [Column]) -> Def {
    Def {
        table: "events",
        key: "id",
        own: &["profile_id"],
        own_null: &[false],
        whole: false,
        private: &[],
        through: &[],
        cols,
    }
}

#[test]
fn a_declaration_that_the_schema_does_not_bear_out_is_told() {
    let db = schema();
    let told = |def: Def, what: &str| {
        let faults = faults(&db, &def);
        assert!(
            faults.iter().any(|fault| fault.contains(what)),
            "{faults:?}"
        );
    };
    const BODY: Column = made_up("body", false, &[]);
    told(events_with(&[BODY]), "its columns");
    told(
        events_with(const { &[made_up("body", true, &[])] }),
        "may never be NULL",
    );
    told(
        events_with(const { &[made_up("import_id", false, &[])] }),
        "is no whole number",
    );
    told(
        events_with(
            const {
                &[Column {
                    integer: true,
                    ..made_up("body", false, &[])
                }]
            },
        ),
        "is not INTEGER",
    );
    told(
        events_with(const { &[made_up("import_id", false, &[])] }),
        "has no =>",
    );
    told(
        events_with(const { &[made_up("cost_seq", false, &[])] }),
        "may be NULL",
    );
    told(
        events_with(const { &[made_up("import_id", false, &["users"])] }),
        "can't be held",
    );
    let optins = Def {
        table: "notify_optins",
        key: "kind",
        own: &["user_id"],
        own_null: &[false],
        whole: false,
        private: &[],
        through: &[],
        cols: &[],
    };
    told(optins, "more than one row");
    // an account's table, whose `=>` would be held to no profile
    let accounts = Def {
        table: "latest_seen",
        key: "import_id",
        own: &["user_id"],
        own_null: &[false],
        whole: false,
        private: &[],
        through: &[],
        cols: const { &[made_up("profile_id", false, &["imports"])] },
    };
    told(accounts, "can't be held");
    let through = Def {
        table: "recovery_codes",
        key: "code_hash",
        own: &[],
        own_null: &[],
        whole: false,
        private: &[],
        through: &[("users", "user_id")],
        cols: &[],
    };
    told(through, "no profile_id");

    // a profile's or a person's rows declared as nobody's, or as the wrong one's
    type Names = &'static [&'static str];
    type Through = &'static [(&'static str, &'static str)];
    let held = |table, key, own: Names, through: Through, cols| Def {
        table,
        key,
        own,
        own_null: &[false],
        private: &[],
        whole: matches!((own, through), (&[], &[])),
        through,
        cols,
    };
    told(
        held(
            "family_entries",
            "id",
            &[],
            &[],
            const { &[made_up("profile_id", false, &[])] },
        ),
        "not held by it",
    );
    told(
        held("document_text", "doc_id", &[], &[], &[]),
        "names a profile's row",
    );
    told(
        held(
            "recovery_codes",
            "code_hash",
            &[],
            &[],
            const { &[made_up("user_id", false, &[])] },
        ),
        "its user_id says whose",
    );
    let written_by = || held("journal_spots", "id", &["created_by"], &[], &[]);
    told(written_by(), "neither profile_id nor user_id");
    told(written_by(), "not held by it");
    told(
        held(
            "results",
            "id",
            &[],
            &[("imports", "import_id")],
            const { &[made_up("profile_id", false, &[])] },
        ),
        "not held by it",
    );
    told(
        held("sync_removed", "id", &[], &[("imports", "id")], &[]),
        "does not name a row of imports",
    );
    // a name is one upload's, and the functions look a row up by its key and its profile alone
    told(
        held(
            "upload_files",
            "name",
            &[],
            &[("uploads", "upload_id")],
            &[],
        ),
        "more than one row",
    );
}

#[test]
fn a_private_column_that_the_schema_does_not_bear_out_is_told() {
    let db = schema();
    let declared = |table, private, cols| Def {
        table,
        key: "id",
        own: &["profile_id"],
        own_null: &[false],
        whole: false,
        private,
        through: &[],
        cols,
    };
    let told = |def: Def, what: &str| {
        let faults = faults(&db, &def);
        assert!(
            faults.iter().any(|fault| fault.contains(what)),
            "{faults:?}"
        );
    };
    // a private item's table declared as one whose rows are all shared, and as private by another column
    told(declared("visit_prep_items", &[], &[]), "not private by it");
    told(
        declared("visit_prep_items", &["created_by"], &[]),
        "not private by it",
    );
    // a column that is not declared, and one that always holds something
    told(
        declared("events", &["cost_seq"], &[]),
        "private by cost_seq",
    );
    const BODY: Column = made_up("body", false, &[]);
    told(declared("events", &["body"], &[BODY]), "private by body");
}

/// An account's rows and the install's, declared as they are, are told of nothing but the columns left out here
#[test]
fn a_right_declaration_is_told_of_nothing() {
    let db = schema();
    assert_eq!(faults(&db, &recovery_codes::DEF), Vec::<String>::new());
    assert_eq!(faults(&db, &signin_failures::DEF), ["its columns"]);
}

/// A group that is declared and not listed is checked by nothing
#[test]
fn every_group_declared_is_listed() {
    let rows = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/rows");
    let mut groups = 0;
    for entry in fs::read_dir(rows).unwrap() {
        let path = entry.unwrap().path();
        if path.file_name().is_some_and(|name| name != "mod.rs") {
            let source = fs::read_to_string(path).unwrap();
            groups += source
                .lines()
                .filter(|line| line.starts_with("table! {"))
                .count();
        }
    }
    assert_eq!(groups, DECLARED.len());
}

// the forms a declaration can take that no table of the records takes
table! {
    FORMS:

    journal_photos {
        key id: i64 = Option<i64>;
        profile profile_id: i64;
        cols {
            File file: String,
            Kind kind as "type": String,
            Bytes bytes: i64,
            Created created: i64,
        }
    }

    recovery_codes {
        key code_hash: String = String;
        profile user_id: i64;
        cols {
            UsedAt used_at: Option<i64>,
        }
    }

    signin_failures {
        key rowid: i64 = Option<i64>;
        install;
        cols {
            At at: i64,
            Step step: Option<String>,
        }
    }
}

/// A new store with two profiles and two accounts
fn opened(test: &str) -> Result<Store, Box<dyn Error>> {
    let data = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(format!("../target/tmp/unit-rows-{}", std::process::id()))
        .join(test);
    if data.exists() {
        fs::remove_dir_all(&data)?;
    }
    fs::create_dir_all(&data)?;
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key");
    let keys = Keyring::parse(&fs::read(key)?)?;
    let passed = enter(&data, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    write(&store, |w| {
        w.db()?.execute_batch(
            "INSERT INTO profiles(id, name, created) VALUES(1, 'a', 0), (2, 'b', 0);
             INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'u', 'x', 0), (2, 'v', 'x', 0);",
        )?;
        Ok(())
    })?;
    Ok(store)
}

fn write<T>(
    store: &Store,
    f: impl FnOnce(&Write<'_>) -> Result<T, StoreError>,
) -> Result<T, StoreError> {
    Ok(store.write(|_| Ok::<_, StoreError>(()), f)?.value)
}

#[test]
fn a_column_is_named_as_sql_has_it() -> Done {
    assert_eq!(FORMS.len(), 3);
    let store = opened("named")?;
    write(&store, |w| {
        let new = journal_photos::New {
            id: None,
            file: "f",
            kind: "png",
            bytes: 2,
            created: 3,
        };
        let id = journal_photos::insert(w, ProfileId(1), &new)?;
        let changes = [
            journal_photos::Change::Kind("jpeg"),
            journal_photos::Change::File("g"),
            journal_photos::Change::Bytes(4),
            journal_photos::Change::Created(5),
        ];
        assert!(journal_photos::update(w, ProfileId(1), id, &changes)?);
        let journal_photos::Row {
            id: of,
            profile_id,
            file,
            kind,
            bytes,
            created,
        } = journal_photos::get(w, ProfileId(1), id)?.expect("the row");
        assert_eq!((of, profile_id, bytes, created), (id, 1, 4, 5));
        assert_eq!((file.as_str(), kind.as_str()), ("g", "jpeg"));
        assert_eq!(journal_photos::of_profile(w, ProfileId(1))?.count(), 1);
        assert_eq!(journal_photos::of_profile(w, ProfileId(2))?.count(), 0);
        assert!(!journal_photos::delete(w, ProfileId(2), id)?);
        assert!(journal_photos::delete(w, ProfileId(1), id)?);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn an_accounts_rows_are_its_own() -> Done {
    let store = opened("account")?;
    write(&store, |w| {
        // the same code of two accounts is two rows
        for user in [1, 2] {
            let new = recovery_codes::New {
                code_hash: "h",
                used_at: None,
            };
            assert_eq!(recovery_codes::insert(w, UserId(user), &new)?, "h");
        }
        let used = [recovery_codes::Change::UsedAt(Some(7))];
        assert!(recovery_codes::update(w, UserId(1), "h", &used)?);
        let recovery_codes::Row {
            code_hash,
            user_id,
            used_at,
        } = recovery_codes::get(w, UserId(2), "h")?.expect("the other's");
        assert_eq!((code_hash.as_str(), user_id, used_at), ("h", 2, None));
        assert!(recovery_codes::delete(w, UserId(1), "h")?);
        assert_eq!(recovery_codes::of_user(w, UserId(1))?.count(), 0);
        assert_eq!(recovery_codes::of_user(w, UserId(2))?.count(), 1);
        Ok(())
    })?;
    Ok(())
}

#[test]
fn a_table_of_the_install_is_nobodys() -> Done {
    let store = opened("install")?;
    write(&store, |w| {
        let new = signin_failures::New {
            rowid: None,
            at: 1,
            step: None,
        };
        let first = signin_failures::insert(w, &new)?;
        let second = signin_failures::insert(w, &new)?;
        assert_ne!(first, second);
        let changes = [
            signin_failures::Change::At(2),
            signin_failures::Change::Step(Some("code")),
        ];
        assert!(signin_failures::update(w, first, &changes)?);
        let signin_failures::Row { rowid, at, step } =
            signin_failures::get(w, first)?.expect("the row");
        assert_eq!((rowid, at, step.as_deref()), (first, 2, Some("code")));
        assert_eq!(signin_failures::all(w)?.count(), 2);
        assert!(signin_failures::delete(w, first)?);
        assert!(!signin_failures::delete(w, first)?);
        assert_eq!(signin_failures::all(w)?.count(), 1);
        Ok(())
    })?;
    Ok(())
}

/// As SQLite does on a full disk or a failed write: what came after would be saved on its own
#[test]
fn no_row_is_written_once_the_transaction_has_ended() -> Done {
    let store = opened("ended")?;
    let body = Kept(pycompat::json::Value::Null);
    let mut refused = Vec::new();
    let ended = write(&store, |w| {
        w.db()?.execute_batch("ROLLBACK")?;
        let new = events::New {
            id: None,
            import_id: 1,
            body: &body,
            detail: None,
            cost: None,
            cost_seq: None,
            key_hash: None,
        };
        refused.push(events::insert(w, ProfileId(1), &new).map(drop));
        refused.push(events::update(w, ProfileId(1), 1, &[]).map(drop));
        refused.push(events::delete(w, ProfileId(1), 1).map(drop));
        Ok(())
    });
    assert!(ended.is_err());
    let aborted = Err(StoreError::Sql {
        code: rusqlite::ffi::SQLITE_ABORT,
    });
    assert_eq!(refused, vec![aborted; 3]);
    Ok(())
}

/// A line of `actor`'s, for a profile or for the accounts
fn line<'g>(actor: &'g str, detail: Option<&'g KeptAscii>) -> activity::New<'g> {
    activity::New {
        id: None,
        at: 1,
        actor_id: Some(1),
        actor,
        action: "upload",
        detail,
        ip: None,
        session_id: None,
        item: None,
    }
}

#[test]
fn a_line_of_the_history_is_its_profiles_or_the_accounts() -> Done {
    let store = opened("history")?;
    write(&store, |w| {
        let first = activity::insert(w, Some(ProfileId(1)), &line("u", None))?;
        let second = activity::insert(w, None, &line("command line", None))?;
        assert_eq!(activity::of_profile(w, None)?.count(), 1);
        assert_eq!(activity::of_profile(w, Some(ProfileId(1)))?.count(), 1);
        assert_eq!(activity::of_profile(w, Some(ProfileId(2)))?.count(), 0);
        assert!(activity::get(w, Some(ProfileId(1)), second)?.is_none());
        assert!(activity::get(w, None, second)?.is_some());
        assert!(!activity::delete(w, Some(ProfileId(2)), first)?);
        assert!(!activity::delete(w, None, first)?);
        assert!(activity::delete(w, Some(ProfileId(1)), first)?);
        Ok(())
    })?;
    Ok(())
}

/// Each line's detail as 0.4.2 stored it is opened, and written back is the same text
#[test]
fn a_recorded_detail_of_the_history_is_read_and_written_as_it_was() -> Done {
    let store = opened("detail")?;
    let full = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/full.json");
    let options = pycompat::json::Options {
        max_depth: 64,
        keep_decimals: false,
    };
    let full = pycompat::json::read(&fs::read_to_string(full)?, &options)?.value;
    let of = |value: &pycompat::json::Value, key: &str| match value {
        pycompat::json::Value::Object(object) => object.get(key).cloned().ok_or("not there"),
        _ => Err("no object"),
    };
    let values = of(&of(&of(&full, "texts")?, "activity.detail")?, "values")?;
    let pycompat::json::Value::Array(values) = values else {
        return Err("no values".into());
    };
    assert!(!values.is_empty());
    for value in values {
        let (pycompat::json::Value::Str(stored), pycompat::json::Value::Str(text)) =
            (of(&value, "stored")?, of(&value, "text")?)
        else {
            return Err("no texts".into());
        };
        write(&store, |w| {
            let id = activity::insert(w, Some(ProfileId(1)), &line("u", None))?;
            w.db()?.execute(
                "UPDATE activity SET detail = ?1 WHERE id = ?2",
                rusqlite::params![stored, id],
            )?;
            let row = activity::get(w, Some(ProfileId(1)), id)?.expect("the line");
            let inside = w.open(&row.detail.expect("a detail")).expect("opens");
            let change = [activity::Change::Detail(Some(&inside))];
            assert!(activity::update(w, Some(ProfileId(1)), id, &change)?);
            let row = activity::get(w, Some(ProfileId(1)), id)?.expect("the line");
            let again = w.open(&row.detail.expect("a detail")).expect("opens");
            assert_eq!(pycompat::json::write(&again.0, STYLE), text);
            Ok(())
        })?;
    }
    Ok(())
}

const STYLE: pycompat::json::Style = pycompat::json::Style {
    ascii: true,
    sort_keys: false,
    compact: true,
};

/// What the columns of one row hold, as text: NULL is empty
fn whole(db: &Connection, sql: &str) -> Vec<Vec<String>> {
    let mut statement = db.prepare(sql).unwrap();
    let columns = statement.column_count();
    let rows = statement.query_map([], |row| {
        (0..columns)
            .map(|at| {
                Ok(match row.get_ref(at)? {
                    ValueRef::Null => String::new(),
                    ValueRef::Integer(number) => number.to_string(),
                    value => value.as_str()?.to_owned(),
                })
            })
            .collect()
    });
    rows.unwrap().collect::<Result<_, _>>().unwrap()
}

fn shown<T: std::fmt::Display>(of: Option<T>) -> String {
    of.map_or_else(String::new, |of| of.to_string())
}

/// Every line of the history and every failed sign-in 0.4.2 left, column by column
#[test]
fn the_recorded_history_and_failures_are_read_whole() -> Done {
    let data = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(format!("../target/tmp/unit-rows-{}", std::process::id()))
        .join("recorded");
    fs::create_dir_all(&data)?;
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded");
    let folder = fs::File::open(recorded.join("full/folder.tar.gz"))?;
    let mut archive = tar::Archive::new(flate2::read::GzDecoder::new(folder));
    for member in archive.entries()? {
        let mut member = member?;
        if member.path()?.as_ref() == Path::new("data/sanguity.db") {
            member.unpack(data.join("sanguity.db"))?;
        }
    }
    let db = Connection::open(data.join("sanguity.db"))?;
    let keys = Keyring::parse(&fs::read(recorded.join("key"))?)?;
    let read = Read {
        db: &db,
        keys: &keys,
        phone: false,
    };
    let numbers = |table: &str| {
        let ids = whole(&db, &format!("SELECT id FROM {table}"));
        ids.iter()
            .map(|id| id[0].parse::<i64>().unwrap())
            .collect::<Vec<_>>()
    };

    let mut lines = Vec::new();
    let profiles = numbers("profiles").into_iter().map(|p| Some(ProfileId(p)));
    for profile in std::iter::once(None).chain(profiles) {
        for row in activity::of_profile(&read, profile)? {
            let row = row?;
            let detail = row.detail.map(|detail| read.open(&detail).expect("opens"));
            lines.push(vec![
                row.id.to_string(),
                shown(row.profile_id),
                row.at.to_string(),
                shown(row.actor_id),
                row.actor,
                row.action,
                shown(detail.map(|detail| pycompat::json::write(&detail.0, STYLE))),
                shown(row.ip),
                shown(row.session_id),
                shown(row.item),
            ]);
        }
    }
    let mut stored = whole(
        &db,
        "SELECT id, profile_id, at, actor_id, actor, action, detail, ip, session_id, item FROM activity",
    );
    for line in &mut stored {
        if !line[6].is_empty() {
            line[6] = vault::seal::open_field(&keys, &line[6])?;
        }
    }
    lines.sort();
    stored.sort();
    assert!(!stored.is_empty());
    assert_eq!(lines, stored);

    let mut failures = Vec::new();
    let users = numbers("users").into_iter().map(|u| Some(UserId(u)));
    for user in std::iter::once(None).chain(users) {
        for row in recorded_failures::of_user(&read, user)? {
            let row = row?;
            failures.push(vec![
                row.rowid.to_string(),
                shown(row.user_id),
                row.at.to_string(),
                shown(row.ip),
                shown(row.step),
            ]);
        }
    }
    let mut stored = whole(
        &db,
        "SELECT rowid, user_id, at, ip, step FROM signin_failures",
    );
    failures.sort();
    stored.sort();
    assert!(!stored.is_empty());
    assert_eq!(failures, stored);
    Ok(())
}

/// A walk of the rows of a table whose making again meets something else than damage: a full disk is told as one
#[test]
fn a_full_disk_while_indexes_are_made_again_is_told_as_one() -> Done {
    let store = opened("full")?;
    let found = write(&store, |w| {
        let db = w.db()?;
        let was: String = db.query_row(
            "SELECT sql FROM sqlite_schema WHERE name = 'events_key'",
            [],
            |row| row.get(0),
        )?;
        let damaged = |sql: &str| -> Result<(), StoreError> {
            db.execute_batch("PRAGMA writable_schema = ON")?;
            db.execute(
                "UPDATE sqlite_schema SET sql = ?1 WHERE name = 'events_key'",
                [sql],
            )?;
            db.execute_batch("PRAGMA writable_schema = RESET")?;
            Ok(())
        };
        damaged(&format!("{was} WHERE 0"))?;
        // long keys, so that the index made again needs many pages
        db.execute_batch(
            "INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'o', 'f');
             WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 300)
             INSERT INTO events(profile_id, import_id, body, key_hash)
                 SELECT 1, 1, 'b', printf('%.900c', 'k') || i FROM n",
        )?;
        damaged(&was)?;
        let pages: i64 = db.query_row("PRAGMA page_count", [], |row| row.get(0))?;
        db.query_row(&format!("PRAGMA max_page_count = {pages}"), [], |_| Ok(()))?;
        let found = crate::rows::people::profiles::delete(w, ProfileId(1));
        db.query_row("PRAGMA max_page_count = 1000000", [], |_| Ok(()))?;
        Ok(found)
    })?;
    assert_eq!(found, Err(StoreError::Full));
    Ok(())
}

/// Only a column declared sealed is sealed for
#[test]
fn text_from_the_clear_is_sealed_for_a_sealed_column_alone() -> Done {
    let ring = Keyring::parse(&fs::read(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key"),
    )?)?;
    let sealed = seal_clear("journal", "body", ring.current(), "t")?;
    assert_eq!(vault::seal::open_field(&ring, &sealed)?, "t");
    for (table, column) in [
        ("journal", "created_name"),
        ("journal", "no"),
        ("no", "body"),
    ] {
        assert_eq!(
            seal_clear(table, column, ring.current(), "t"),
            Err(StoreError::Constraint)
        );
    }
    Ok(())
}
