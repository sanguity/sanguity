//! What the declarations make, what holds each to the schema, and what needs the writer's own connection

use std::collections::BTreeSet;
use std::error::Error;
use std::fs;
use std::path::Path;

use vault::key::Keyring;

use super::*;
use crate::gate::enter;
use crate::open::{Options, Store};
use crate::rows::records::events;
use crate::schema::Version;
use crate::sealed::Kept;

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
        "SELECT name FROM pragma_index_list(?1) WHERE \"unique\" AND NOT partial",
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
        let id = journal_photos::insert(w, 1, &new)?;
        let changes = [
            journal_photos::Change::Kind("jpeg"),
            journal_photos::Change::File("g"),
            journal_photos::Change::Bytes(4),
            journal_photos::Change::Created(5),
        ];
        assert!(journal_photos::update(w, 1, id, &changes)?);
        let journal_photos::Row {
            id: of,
            profile_id,
            file,
            kind,
            bytes,
            created,
        } = journal_photos::get(w, 1, id)?.expect("the row");
        assert_eq!((of, profile_id, bytes, created), (id, 1, 4, 5));
        assert_eq!((file.as_str(), kind.as_str()), ("g", "jpeg"));
        assert_eq!(journal_photos::of_profile(w, 1)?.count(), 1);
        assert_eq!(journal_photos::of_profile(w, 2)?.count(), 0);
        assert!(!journal_photos::delete(w, 2, id)?);
        assert!(journal_photos::delete(w, 1, id)?);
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
            assert_eq!(recovery_codes::insert(w, user, &new)?, "h");
        }
        let used = [recovery_codes::Change::UsedAt(Some(7))];
        assert!(recovery_codes::update(w, 1, "h", &used)?);
        let recovery_codes::Row {
            code_hash,
            user_id,
            used_at,
        } = recovery_codes::get(w, 2, "h")?.expect("the other's");
        assert_eq!((code_hash.as_str(), user_id, used_at), ("h", 2, None));
        assert!(recovery_codes::delete(w, 1, "h")?);
        assert_eq!(recovery_codes::of_profile(w, 1)?.count(), 0);
        assert_eq!(recovery_codes::of_profile(w, 2)?.count(), 1);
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
        refused.push(events::insert(w, 1, &new).map(drop));
        refused.push(events::update(w, 1, 1, &[]).map(drop));
        refused.push(events::delete(w, 1, 1).map(drop));
        Ok(())
    });
    assert!(ended.is_err());
    let aborted = Err(StoreError::Sql {
        code: rusqlite::ffi::SQLITE_ABORT,
    });
    assert_eq!(refused, vec![aborted; 3]);
    Ok(())
}
