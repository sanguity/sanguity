//! Corrections of the records: on what 0.4.2 recorded, step by step against its own routes, and each rule by itself

mod common;

use actions::fixes;
use actions::{ActionError, By, Call, Desk, Kind};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Object, Value};
use pycompat::zone::Zone;
use records::Edition;
use store::rows::{ProfileId, UserId};
use store::tx::Read;
use vault::password::Pepper;

use common::Made;
use common::desk::{AT, parts};
use common::held;
use common::table::{json, object, written};

const P: ProfileId = ProfileId(1);
const EDITOR: UserId = UserId(2);

// ------------------------------------------------------------ values

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

// ------------------------------------------------------------ a desk with records in it

fn still(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct World {
    desk: Desk,
    zone: Zone,
    at: i64,
}

/// Made-up accounts and a profile, and the rows of `tables`
fn world(test: &str, edition: Edition, tables: &Object) -> Made<World> {
    let mut parts = parts(test, edition)?;
    // the recorder's, which the tables' hashes are made with
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
    let desk = Desk::new(parts);
    let fixed = json(
        r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "created": 1794000000},
                      {"id": 3, "username": "viewer", "pw_hash": "made-up", "created": 1794000000},
                      {"id": 4, "username": "stranger", "pw_hash": "made-up", "created": 1794000000}],
            "profiles": [{"id": 1, "name": "Made up", "created": 1794000000, "records_rev": 1}],
            "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"},
                            {"user_id": 3, "profile_id": 1, "role": "viewer"}]}"#,
    )?;
    held::clear(&desk, "meta")?;
    let world = World {
        desk,
        zone: Zone::utc(),
        at: AT,
    };
    world.insert(object(&fixed)?)?;
    world.insert(tables)?;
    Ok(world)
}

fn of_import(import: i64, id: i64, k: &str, t: &str, title: &str, detail: &str) -> String {
    format!(
        r#"{{"id": {id}, "profile_id": 1, "import_id": {import}, "detail": {detail},
            "body": {{"k": "{k}", "t": "{t}", "title": "{title}", "key": "made:{id}"}}}}"#
    )
}

fn imports(ids: &[i64]) -> String {
    let one = |id: &i64| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "at": 1794000000, "origin": "upload", "format": "csv", "meta": {{}}}}"#
        )
    };
    ids.iter().map(one).collect::<Vec<_>>().join(",")
}

impl World {
    fn insert(&self, tables: &Object) -> Made<()> {
        let all: Vec<(&str, &[Value])> = tables
            .iter()
            .map(|(table, rows)| (table.as_str(), items(Some(rows))))
            .collect();
        held::insert(&self.desk, &all)
    }

    fn call(&self, user: UserId) -> Made<Call<'_>> {
        let name = match user {
            EDITOR => "editor",
            _ => "another",
        };
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163).ok_or("a day")?;
        let within = self.at.rem_euclid(86_400);
        Ok(Call {
            by: By::Person {
                user,
                name,
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &still,
            now: DateTime {
                date,
                hour: u8::try_from(within / 3600)?,
                minute: u8::try_from(within / 60 % 60)?,
                second: u8::try_from(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    fn editor(&self) -> Made<Call<'_>> {
        self.call(EDITOR)
    }
}

fn words<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

// ------------------------------------------------------------ each rule by itself

#[test]
fn what_looks_like_an_entry() -> Made<()> {
    let t = "2026-03-01T10:00:00";
    let of = |import, id, k, title| of_import(import, id, k, t, title, "null");
    let all = [
        of(1, 1, "visit", "Made visit"),
        of(2, 2, "visit", " MADE Visit"),
        of(1, 3, "contact", "Made visit"),
        of(1, 4, "visit", "Another"),
        of(3, 5, "visit", "Made visit"),
    ];
    let imports = imports(&[1, 2]) + "," + &imports(&[3]).replace("csv", "fhir");
    let rows = format!(
        r#"{{"imports": [{imports}], "events": [{}]}}"#,
        all.join(",")
    );
    let w = world("fixes-alike", Edition::Server, object(&json(&rows)?)?)?;
    let found = fixes::similar_entries(&w.desk, &w.editor()?, P, 1)?;
    assert_eq!(
        written(&Value::Object(found)),
        r#"{"event":{"k":"visit","title":"Made visit"},"source":"upload|csv","label":"Lab results spreadsheet (CSV)","items":[{"id":2,"t":"2026-03-01T10:00:00","title":" MADE Visit"}]}"#
    );
    Ok(())
}

#[test]
fn with_no_records_the_corrections_are_listed_still() -> Made<()> {
    let edit = r#"{"edits": [{"id": 1, "profile_id": 1, "target": "x", "target_key": "made:1", "action": "hide",
        "other": null, "other_key": null, "value": {"was": {"k": "visit"}}, "created_by": 2, "at": 5}]}"#;
    let w = world("fixes-no-records", Edition::Server, object(&json(edit)?)?)?;
    let listed = fixes::listing(&w.desk, &w.editor()?, P)?;
    let said = r#"[{"id":1,"action":"hide","found":false,"ids":[],"value":{},"was":{"k":"visit"},"by":"editor","at":5}]"#;
    assert_eq!(written(&Value::Array(listed.edits)), said);
    let none = words(fixes::similar_entries(&w.desk, &w.editor()?, P, 1))?;
    let words = "There's no such event in this profile's records.";
    assert_eq!(none, (Kind::Gone, words.to_owned()));
    Ok(())
}
