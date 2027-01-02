//! What a person says and types about costs, appeals and insurance cards

mod common;

use std::cell::Cell as Flag;
use std::collections::BTreeSet;
use std::io::{self, Read as _};
use std::ops::ControlFlow;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use actions::costs::{appeals, insurance, marks, plans};
use actions::desk::Desk;
use actions::done::JobId;
use actions::{ActionError, By, Call, Denied, Done, Given, Helper, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::import::Scan;
use records::read::photo::Removed;
use records::read::picture;
use records::wall::{Answer, Job, Look, Looked, Message, Rewritten, Sent, Unpack, WallError};
use sha2::{Digest, Sha256};
use store::raw::{self, Cell, Change};
use store::rows::people::Role;
use store::rows::{ProfileId, UserId};
use store::tx::Read;

use common::Made;
use common::acts::costs as recorded;
use common::replay::replay;
use common::{desk, held};

const P: ProfileId = ProfileId(1);
/// 2026-11-15T12:00:00Z
const NOON: i64 = 1_794_744_000;

#[test]
fn what_0_4_2_recorded_is_done_the_same() -> Made<()> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"));
    let folder = folder.join("../../tests/fixtures/recorded/acts/own");
    let ran = replay(&recorded::area(), &folder, Edition::Server, "costs-replay")?;
    assert_eq!((ran.asked, ran.asked + ran.carried), (260, 608));
    Ok(())
}

// ------------------------------------------------------------ a profile made up of rows

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn said(value: &Value) -> Option<&str> {
    match value {
        Value::Str(text) => Some(text),
        _ => None,
    }
}

fn whole(value: &Value) -> Option<i64> {
    match value {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

/// As Python writes it: an object's keys in their order
fn written(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

/// A profile of several people's, and when it is now
struct World {
    desk: Desk,
    at: i64,
    zone: Zone,
}

const TABLES: &[&str] = &[
    "cost_marks",
    "cost_plans",
    "cost_bills",
    "claim_appeals",
    "insurance_plans",
    "doc_links",
    "doc_catalog",
];

/// Who there is: an owner, an editor, a viewer, one who is no member, and a viewer whose account is off
const PEOPLE: [&str; 5] = ["owner", "editor", "viewer", "elsewhere", "asleep"];

fn nothing_ended(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

/// A phone's own store, which has one reader, over a new folder
fn phone_store(test: &str) -> Made<store::open::Store> {
    let data = desk::scratch(&format!("{test}-phone"))?;
    let options = store::open::Options::phone(desk::AT, store::schema::Version::FIRST);
    opened(&data, options)
}

fn opened(data: &Path, options: store::open::Options) -> Made<store::open::Store> {
    let key = Path::new(env!("CARGO_MANIFEST_DIR")).join("../store/tests/data/recorded/key");
    let keys = vault::key::Keyring::parse(&std::fs::read(key)?)?;
    let passed = store::gate::enter(data, Some(&keys)).map_err(store::error::StoreError::from)?;
    Ok(store::open::Store::open(passed, keys, options)?)
}

impl World {
    /// `rows`: the tables as a recording holds them
    fn new(test: &str, edition: Edition, rows: &Value) -> Made<World> {
        let mut parts = desk::parts(test, edition)?;
        if edition == Edition::Phone {
            parts.store = phone_store(test)?;
        }
        parts.helper = Arc::new(recorded::Looking);
        // the one 0.4.2's tables are made with, as a recording's
        parts.pepper = vault::password::Pepper::from_bytes(std::array::from_fn(|i| {
            u8::try_from(i).unwrap_or(0).wrapping_add(32)
        }));
        World::over(Desk::new(parts), rows)
    }

    fn over(desk: Desk, rows: &Value) -> Made<World> {
        let users = PEOPLE.iter().zip(1..).map(|(name, id)| {
            let off = i64::from(id == 5);
            format!(r#"{{"id": {id}, "username": "{name}", "pw_hash": "made-up", "created": 1794700000, "disabled": {off}}}"#)
        });
        let users = users.collect::<Vec<_>>().join(",");
        let own = format!(
            r#"{{"users": [{users}],
            "profiles": [{{"id": 1, "name": "Made up", "created": 1794700000, "records_rev": 1}}],
            "memberships": [{{"user_id": 1, "profile_id": 1, "role": "owner"}}, {{"user_id": 2, "profile_id": 1, "role": "editor"}},
                {{"user_id": 3, "profile_id": 1, "role": "viewer"}}, {{"user_id": 5, "profile_id": 1, "role": "viewer"}}]}}"#
        );
        for tables in [&held::parsed(&own)?, rows] {
            let Value::Object(tables) = tables else {
                return Err("the rows".into());
            };
            let tables: Vec<(&str, &[Value])> = tables
                .iter()
                .map(|(table, rows)| (table.as_str(), items(rows)))
                .collect();
            held::insert(&desk, &tables)?;
        }
        let zone = Zone::utc();
        Ok(World {
            desk,
            at: NOON,
            zone,
        })
    }

    /// A request of the person of this number, a minute after the last
    fn call(&self, user: i64) -> Made<Call<'_>> {
        let second = |n: i64| u8::try_from(n);
        let within = self.at.rem_euclid(86_400);
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163);
        let name = PEOPLE.get(usize::try_from(user - 1)?);
        Ok(Call {
            by: By::Person {
                user: UserId(user),
                name: name.copied().ok_or("who")?,
                session: None,
                ip: Some("127.0.0.1"),
            },
            still: &nothing_ended,
            now: DateTime {
                date: date.ok_or("a day")?,
                hour: second(within / 3600)?,
                minute: second(within / 60 % 60)?,
                second: second(within % 60)?,
                micro: 0,
                offset: Some(Offset(0, 0)),
            },
            zone: &self.zone,
        })
    }

    fn editor(&self) -> Made<Call<'_>> {
        self.call(2)
    }

    /// What each table holds: of a mark its key and what it says; of an entry its body and who made and changed it, and
    /// of a card the kind and the hash of each photo; of a link the record it is to
    fn tables(&self) -> Made<Object> {
        let held = held::held(&self.desk)?;
        let mut out = Object::new();
        for &table in TABLES {
            let rows = held.tables.get(table).map_or(&[][..], Vec::as_slice);
            let mut listed = Vec::new();
            for row in rows {
                let some = |keys: &[&str]| -> Vec<Value> {
                    keys.iter().map(|key| field(row, key).clone()).collect()
                };
                listed.push(Value::Array(match table {
                    "cost_marks" => some(&["id", "target_key", "value", "created_by", "at"]),
                    "doc_catalog" => some(&[
                        "id",
                        "key",
                        "body",
                        "created_by",
                        "created",
                        "changed_by",
                        "changed",
                    ]),
                    "doc_links" => vec![
                        field(row, "id").clone(),
                        field(field(row, "body"), "rec").clone(),
                        field(row, "state").clone(),
                    ],
                    _ => {
                        let mut row_of = some(&[
                            "id",
                            "body",
                            "created_by",
                            "created_name",
                            "created",
                            "changed_by",
                            "changed_name",
                            "changed",
                        ]);
                        if table == "insurance_plans" {
                            row_of.push(photo_of(&held, row, "front")?);
                            row_of.push(photo_of(&held, row, "back")?);
                        }
                        row_of
                    }
                }));
            }
            out.insert(table, Value::Array(listed));
        }
        Ok(out)
    }

    /// The rows of one table alone
    fn rows(&self, table: &str) -> Made<Vec<Value>> {
        let tables = self.tables()?;
        Ok(items(tables.get(table).ok_or("a table")?).to_vec())
    }

    /// The names of the files of cards' photos
    fn files(&self) -> Made<Vec<String>> {
        let held = held::held(&self.desk)?;
        let cards = held
            .files
            .keys()
            .filter(|path| path.contains("/insurance/"));
        Ok(cards.cloned().collect())
    }

    /// How many activity lines there are, and what the last says
    fn lines(&self) -> Made<(i64, Value)> {
        let held = held::held(&self.desk)?;
        let lines = held.tables.get("activity").ok_or("the lines")?;
        let last = lines.last().map(|line| field(line, "detail").clone());
        Ok((i64::try_from(lines.len())?, last.unwrap_or(Value::Null)))
    }

    fn rev(&self) -> Made<i64> {
        let held = held::held(&self.desk)?;
        let profile = held.tables.get("profiles").and_then(|rows| rows.first());
        Ok(whole(field(profile.ok_or("the profile")?, "records_rev")).ok_or("a revision")?)
    }

    /// The version of a row, "" for none
    fn version(&self, table: &str, id: i64) -> Made<String> {
        let read = |r: &Read<'_>| store::rows::versions::of_row(r, P, table, id);
        let versions = common::rows::read(&self.desk, read)?;
        Ok(versions.of(table, id).unwrap_or_default().to_owned())
    }
}

/// A side's photo as its kind and the hash of its bytes
fn photo_of(held: &held::Held, row: &Value, side: &str) -> Made<Value> {
    let Some(name) = said(field(row, side)) else {
        return Ok(Value::Null);
    };
    let path = format!("<data>/profiles/1/insurance/{name}");
    let file = held.files.get(&path).ok_or("a photo's file")?;
    let data = said(field(file, "base64")).ok_or("its bytes")?;
    let data = vault::base::decode_strict(data.as_bytes()).ok_or("its bytes")?;
    let hash: String = Sha256::digest(&data)
        .iter()
        .take(8)
        .map(|b| format!("{b:02x}"))
        .collect();
    let kind = field(row, &format!("{side}_type")).clone();
    Ok(Value::Array(vec![kind, text(&hash)]))
}

// ------------------------------------------------------------ held to Python

/// The table's lines, unpacked
fn unpacked(packed: &[u8]) -> Made<String> {
    let mut lines = String::new();
    flate2::read::GzDecoder::new(packed).read_to_string(&mut lines)?;
    Ok(lines)
}

/// A refusal as its route answers it: the status, the words, and the field they are about
fn refusal(error: ActionError) -> Made<Value> {
    let (status, words, more) = match error {
        ActionError::Denied(Denied::NoProfile) => (404, "No such profile.".into(), None),
        ActionError::Denied(Denied::NeedsRole(role)) => {
            let role = if role == Role::Editor {
                "editor"
            } else {
                "viewer"
            };
            let words = format!("This needs the {role} role on this profile.");
            (403, words.into(), None)
        }
        ActionError::Said(Said { kind, words, more }) => {
            let status = match kind {
                Kind::Wrong => 400,
                Kind::Gone => 404,
                Kind::Conflict | Kind::Stale => 409,
                other => return Err(format!("{other:?}").into()),
            };
            (status, words, more)
        }
        other => return Err(format!("{other:?}").into()),
    };
    let mut out = vec![int(status), text(&words)];
    if let Some(more) = more {
        assert_eq!(field(&more, "code"), &text("appeal_field"));
        out.push(field(&more, "field").clone());
    }
    Ok(Value::Array(out))
}

fn answered<T>(
    done: Result<Done<T>, ActionError>,
    of: impl FnOnce(T) -> Made<Object>,
) -> Made<Value> {
    match done {
        Ok(done) => Ok(Value::Object(of(done.value)?)),
        Err(error) => refusal(error),
    }
}

impl World {
    /// The cards as they are listed, without their versions
    fn cards(&self, user: i64) -> Made<Value> {
        let cards = insurance::listing(&self.desk, &self.call(user)?, P)?;
        let cards = cards.plans.into_iter().map(|mut card| {
            card.remove("rev");
            Value::Object(card)
        });
        Ok(Value::Array(cards.collect()))
    }

    fn step(&self, step: &Value) -> Made<Value> {
        let Value::Object(sent) = step else {
            return Err("a step".into());
        };
        let mut sent = sent.clone();
        let mut take = |key: &str| sent.remove(key).unwrap_or(Value::Null);
        let (doing, user) = (take("do"), whole(&take("by")).unwrap_or(2));
        let (id, was) = (whole(&take("id")).unwrap_or_default(), take("was"));
        let doing = said(&doing).ok_or("what is done")?;
        let table = match doing.split('.').next() {
            Some("plan") => "cost_plans",
            Some("bill") => "cost_bills",
            Some("appeal") => "claim_appeals",
            _ => "insurance_plans",
        };
        let was = match said(&was) {
            Some("now") => Some(self.version(table, id)?),
            Some("old") => Some("0".repeat(20)),
            was => was.map(str::to_owned),
        };
        let was = was.as_deref();
        let (d, c) = (&self.desk, self.call(user)?);
        let none = |()| Ok(Object::new());
        let side = match sent.get("side").and_then(said) {
            Some("back") => insurance::Side::Back,
            _ => insurance::Side::Front,
        };
        let listed = |mut answer: Object| {
            answer.insert("plans", self.cards(user)?);
            Ok(answer)
        };
        let numbered = |id: i64| Ok(Object::from([("id", int(id))]));
        match doing {
            "mark" => answered(marks::mark(d, &c, P, &recorded::said(&sent)), Ok),
            "plan.add" => answered(plans::add_plan(d, &c, P, &sent), |_| none(())),
            "plan.change" => answered(plans::change_plan(d, &c, P, id, &sent, was), none),
            "plan.remove" => answered(plans::remove_plan(d, &c, P, id), none),
            "bill.add" => answered(plans::add_bill(d, &c, P, &recorded::bill(&sent)), |_| {
                none(())
            }),
            "bill.change" => {
                let bill = recorded::bill(&sent);
                answered(plans::change_bill(d, &c, P, id, &bill, was), none)
            }
            "bill.remove" => answered(plans::remove_bill(d, &c, P, id), none),
            "appeal.add" => {
                let links = recorded::links(&sent);
                let new = recorded::new_appeal(&sent, &links);
                answered(appeals::add(d, &c, P, &new), numbered)
            }
            "appeal.change" => {
                let done = appeals::change(d, &c, P, id, &sent, was);
                answered(done, |()| numbered(id))
            }
            "appeal.remove" => answered(appeals::remove(d, &c, P, id), |gone| {
                Ok(recorded::removed(&gone))
            }),
            "appeal.show" => {
                let on = |key: &str| match sent.get(key) {
                    Some(Value::Bool(on)) => Some(*on),
                    _ => None,
                };
                let show = on("show").ok_or("a choice")?;
                let done = appeals::show(d, &c, P, id, show, on("show_others"));
                answered(done, |()| numbered(id))
            }
            "card.add" => answered(insurance::add(d, &c, P, &sent), |id| listed(numbered(id)?)),
            "card.change" => answered(insurance::change(d, &c, P, id, &sent, was), |()| {
                listed(numbered(id)?)
            }),
            "card.remove" => answered(insurance::remove(d, &c, P, id), |()| listed(none(())?)),
            "card.photo" => {
                let data = sent.get("data").and_then(said).ok_or("a picture")?;
                let data = vault::base::decode_strict(data.as_bytes()).ok_or("a picture")?;
                let done = insurance::photo(d, &c, P, id, side, &mut data.as_slice());
                answered(done, |photo| Ok(recorded::photo_kept(&photo)))
            }
            "card.photo.off" => answered(insurance::photo_off(d, &c, P, id, side), |()| {
                listed(none(())?)
            }),
            other => Err(format!("{other}: no such step").into()),
        }
    }
}

/// Where a case's steps don't do as Python's did
fn differs(case: &str, folder: &str) -> Made<Option<String>> {
    let case = held::parsed(case)?;
    let [given, told] = items(&case) else {
        return Err("a case".into());
    };
    let edition = match field(given, "phone") {
        Value::Bool(true) => Edition::Phone,
        _ => Edition::Server,
    };
    let mut world = World::new(folder, edition, field(given, "rows"))?;
    let mut theirs = world.tables()?;
    let steps = items(field(given, "steps")).iter().zip(items(told));
    for (n, (step, told)) in steps.enumerate() {
        world.at += 60;
        let [answer, changed, lines, last, rev, files] = items(told) else {
            return Err("what a step did".into());
        };
        let here = world.step(step);
        let here = here.map_err(|e| format!("step {n} {}: {e}", written(step)))?;
        if let Value::Object(changed) = changed {
            for (table, rows) in changed.iter() {
                theirs.insert(table.as_str().to_owned(), rows.clone());
            }
        }
        let (count, detail) = world.lines()?;
        let kept = i64::try_from(world.files()?.len())?;
        for (of, python, ours) in [
            ("answer", answer, here),
            (
                "rows",
                &Value::Object(theirs.clone()),
                Value::Object(world.tables()?),
            ),
            ("lines", lines, int(count)),
            ("line", last, detail),
            ("rev", rev, int(world.rev()?)),
            ("files", files, int(kept)),
        ] {
            let (python, ours) = (written(python), written(&ours));
            if python != ours {
                let step = written(step);
                return Ok(Some(format!(
                    "step {n} {step}\n{of}: {python}\n here: {ours}\n"
                )));
            }
        }
    }
    Ok(None)
}

/// Every case of a table, its steps done as Python did them
fn held_to(packed: &[u8], least: usize, folder: &str) -> Made<()> {
    let lines = unpacked(packed)?;
    let cases: Vec<(usize, &str)> = lines.lines().enumerate().collect();
    assert!(cases.len() >= least);
    let of = |part: usize| {
        let folder = format!("{folder}-{part}");
        let mut wrong = Vec::new();
        for (n, case) in cases.iter().filter(|(n, _)| n % 4 == part) {
            match differs(case, &folder) {
                Ok(None) => {}
                Ok(Some(said)) => wrong.push(format!("case {n} {said}")),
                Err(error) => wrong.push(format!("case {n}: {error}\n")),
            }
        }
        wrong
    };
    let wrong: Vec<String> = std::thread::scope(|scope| {
        let of = &of;
        let parts: Vec<_> = (0..4).map(|part| scope.spawn(move || of(part))).collect();
        let parts = parts.into_iter();
        let ended = |part: std::thread::ScopedJoinHandle<'_, _>| {
            part.join()
                .unwrap_or_else(|_| vec!["a part panicked".to_owned()])
        };
        parts.flat_map(ended).collect()
    });
    let shown: String = wrong.iter().take(4).cloned().collect();
    assert!(wrong.is_empty(), "{} differ\n{shown}", wrong.len());
    Ok(())
}

#[test]
fn what_is_done_on_costs_matches_python() -> Made<()> {
    held_to(
        include_bytes!("data/costs_steps.tsv.gz"),
        115,
        "costs-steps",
    )
}

#[test]
fn what_is_done_to_appeals_matches_python() -> Made<()> {
    held_to(
        include_bytes!("data/costs_appeals.tsv.gz"),
        100,
        "costs-appeals",
    )
}

#[test]
fn what_is_done_to_cards_matches_python() -> Made<()> {
    held_to(include_bytes!("data/costs_cards.tsv.gz"), 75, "costs-cards")
}

// ------------------------------------------------------------ rules of their own

const EDITIONS: [Edition; 2] = [Edition::Server, Edition::Phone];

/// The pictures 0.4.2's recording sends: a PNG of one pixel, and a WebP with the camera's notes
const PNG: &str =
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC";
const WEBP: &str = "UklGRmoAAABXRUJQVlA4WAoAAAAMAAAAAAAAAAAAVlA4TAUAAAAvAAAAAABFWElGMgAAAElJKgAIAAAAAwAPAQIABAAAAENhbQASAQMAAQAAAAYAAAAliAQAAQAAAAAAAAAAAAAAWE1QIAMAAABHUFMA";

fn picture(base64: &str) -> Made<Vec<u8>> {
    Ok(vault::base::decode_strict(base64.as_bytes()).ok_or("a picture")?)
}

/// Two claims, a payment of each, and a letter that the third import holds
const HERE: &str = r#"{
    "imports": [
        {"id": 1, "profile_id": 1, "at": 1794700001, "origin": "upload", "format": "manual", "meta": {"outOfPocket": {"payments": [
            {"d": "2026-10-08", "amount": 50, "payee": "Made Clinic", "key": "manual:made-1"},
            {"d": "2026-10-09", "amount": 30, "payee": "Made Lab", "key": "manual:made-2"}]}}},
        {"id": 3, "profile_id": 1, "at": 1794700003, "origin": "upload", "format": "manual", "meta": {}}],
    "events": [
        {"id": 1, "profile_id": 1, "import_id": 1, "body": {"k": "claim", "t": "2026-10-01T09:00:00", "title": "Made up", "key": "made:1"},
            "detail": {"type": "claim"}, "cost": {"id": 1, "d": "2026-10-01", "billed": 200, "paid": 150, "owe": 50, "prov": "Made Clinic"}, "cost_seq": 1, "key_hash": ""},
        {"id": 2, "profile_id": 1, "import_id": 1, "body": {"k": "claim", "t": "2026-10-05T09:00:00", "title": "Made up too", "key": "made:2"},
            "detail": {"type": "claim"}, "cost": {"id": 2, "d": "2026-10-05", "billed": 40, "paid": 10, "owe": 30, "prov": "Made Lab"}, "cost_seq": 2, "key_hash": ""},
        {"id": 9, "profile_id": 1, "import_id": 3, "body": {"k": "document", "t": "2026-10-04T09:00:00", "title": "A letter", "key": "made:letter"},
            "detail": {"type": "file"}, "key_hash": ""}]}"#;

fn here(test: &str, edition: Edition) -> Made<World> {
    World::new(test, edition, &held::parsed(HERE)?)
}

fn plan_from(start: &str) -> Object {
    [
        ("start", text(start)),
        ("deductible", int(1)),
        ("oop", int(2)),
    ]
    .into()
}

fn bill_of(provider: &str) -> plans::Bill {
    plans::Bill {
        fields: [
            ("service", text("2026-10-01")),
            ("provider", text(provider)),
            ("amount", int(50)),
        ]
        .into(),
        ..plans::Bill::default()
    }
}

fn appeal_of(claim: i64, prev: Option<i64>) -> appeals::New<'static> {
    appeals::New {
        fields: [
            ("care", text("after")),
            ("prev", prev.map_or(Value::Null, int)),
        ]
        .into(),
        claim: Some(claim),
        ..appeals::New::default()
    }
}

fn card_of(name: &str, member: &str) -> Object {
    [("name", text(name)), ("member", text(member))].into()
}

/// What a refusal says, whose kind is `kind`
#[track_caller]
fn words<T>(done: Result<T, ActionError>, kind: Kind) -> Made<String> {
    match done {
        Err(ActionError::Said(said)) if said.kind == kind => Ok(said.words.into_owned()),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("it was done".into()),
    }
}

/// Numbers that look drawn, the same each time
struct Drawn(u64);

impl Drawn {
    fn below(&mut self, most: u64) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        (self.0 >> 33) % most
    }
}

#[test]
fn plan_years_never_overlap() -> Made<()> {
    for edition in EDITIONS {
        let mut world = here("costs-overlap", edition)?;
        let mut r = Drawn(1127);
        let first = Date::parse("2020-01-01").ok_or("a day")?.ordinal();
        let (mut done, mut refused) = (0, 0);
        for _ in 0..300 {
            world.at += 60;
            let start = first + i64::try_from(r.below(4000))?;
            let start = Date::from_ordinal(start).ok_or("a day")?.isoformat();
            let fields = plan_from(&start);
            let id = i64::try_from(r.below(12))?;
            let (d, c) = (&world.desk, world.editor()?);
            let asked = match r.below(3) {
                0 => plans::change_plan(d, &c, P, id, &fields, None).map(drop),
                1 if r.below(3) == 0 => plans::remove_plan(d, &c, P, id).map(drop),
                _ => plans::add_plan(d, &c, P, &fields).map(drop),
            };
            match asked {
                Ok(()) => done += 1,
                Err(error) => {
                    refused += i32::from(words(Err::<(), _>(error), Kind::Wrong).is_ok());
                }
            }
            let kept = d.records(&c, P)?.ok_or("records")?;
            let oop = kept.records().rest.get("oop").ok_or("costs")?;
            let mut all: Vec<(&str, &str)> = items(field(oop, "plans"))
                .iter()
                .filter_map(|plan| Some((said(field(plan, "start"))?, said(field(plan, "end"))?)))
                .collect();
            all.sort_unstable();
            assert!(all.iter().all(|(start, end)| start < end));
            assert!(all.windows(2).all(|two| two[0].1 < two[1].0), "{all:?}");
            assert_eq!(all.len(), world.rows("cost_plans")?.len());
        }
        assert!(done >= 20 && refused >= 100, "{done} {refused}");
    }
    Ok(())
}

#[test]
fn a_hundred_plan_years_and_one_more() -> Made<()> {
    for edition in EDITIONS {
        let world = here("costs-hundred", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        for n in 0..100 {
            plans::add_plan(d, &c, P, &plan_from(&format!("{}-01-01", 1900 + n)))?;
        }
        let more = plan_from("2100-01-01");
        assert_eq!(
            words(plans::add_plan(d, &c, P, &more), Kind::Wrong)?,
            "A profile keeps at most 100 plan years."
        );
        assert_eq!(world.rows("cost_plans")?.len(), 100);
        // one of them is still changed, and where one goes another comes
        plans::change_plan(d, &c, P, 100, &more, None)?;
        plans::remove_plan(d, &c, P, 1)?;
        plans::add_plan(d, &c, P, &plan_from("1999-01-01"))?;
        assert_eq!(world.rows("cost_plans")?.len(), 100);
    }
    Ok(())
}

#[test]
fn two_thousand_bills_and_one_more() -> Made<()> {
    for edition in EDITIONS {
        let world = here("costs-bills", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        plans::add_bill(d, &c, P, &bill_of("Made Clinic"))?;
        held::fill(d, "cost_bills", 1, 1998)?;
        d.forget(P);
        plans::add_bill(d, &c, P, &bill_of("The last"))?;
        let before = (world.rev()?, world.lines()?.0);
        assert_eq!(
            words(plans::add_bill(d, &c, P, &bill_of("One more")), Kind::Wrong)?,
            "A profile keeps at most 2000 bills."
        );
        assert_eq!((world.rev()?, world.lines()?.0), before);
        assert_eq!(world.rows("cost_bills")?.len(), 2000);
        let was = world.version("cost_bills", 2000)?;
        plans::change_bill(d, &c, P, 2000, &bill_of("Changed"), Some(&was))?;
        plans::remove_bill(d, &c, P, 1)?;
        plans::add_bill(d, &c, P, &bill_of("In its place"))?;
    }
    Ok(())
}

#[test]
fn an_appeal_s_earlier_one_of_another_claim_is_refused() -> Made<()> {
    const OTHER: &str = "The appeal before this one is of another claim.";
    for edition in EDITIONS {
        let world = here("costs-prev", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        appeals::add(d, &c, P, &appeal_of(1, None))?;
        let other = appeals::add(d, &c, P, &appeal_of(2, Some(1)));
        assert_eq!(words(other, Kind::Wrong)?, OTHER);
        assert_eq!(world.rows("claim_appeals")?.len(), 1);
        // of the same claim it is taken, and a change is held to the same
        appeals::add(d, &c, P, &appeal_of(1, Some(1)))?;
        appeals::add(d, &c, P, &appeal_of(2, None))?;
        let was = world.version("claim_appeals", 3)?;
        let fields = appeal_of(2, Some(1)).fields;
        let change = appeals::change(d, &c, P, 3, &fields, Some(&was));
        assert_eq!(words(change, Kind::Wrong)?, OTHER);
        // a dispute and an appeal are never of the same
        plans::add_bill(d, &c, P, &bill_of("Made Clinic"))?;
        let dispute = appeals::New {
            fields: [("of", text("bill")), ("prev", int(1))].into(),
            bill: Some(1),
            ..appeals::New::default()
        };
        assert_eq!(
            words(appeals::add(d, &c, P, &dispute), Kind::Wrong)?,
            "The dispute before this one is of another bill."
        );
        // another profile's is as one that isn't there
        common::rows::profile(d, "Another")?;
        let theirs = Change::Update {
            table: "claim_appeals".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(1))],
            cells: vec![("profile_id".to_owned(), Cell::Int(2))],
        };
        raw::change(d.store(), &[theirs])?;
        d.forget(P);
        let gone = appeals::add(d, &c, P, &appeal_of(1, Some(1)));
        let gone = words(gone, Kind::Gone)?;
        let never = appeals::add(d, &c, P, &appeal_of(1, Some(77)));
        assert_eq!(gone, words(never, Kind::Gone)?);
    }
    Ok(())
}

/// Whose choice an appeal's words are, kept as it once was, is put in the list that took its place, and what it was kept
/// in goes: each as 0.4.2 leaves it
#[test]
fn a_choice_kept_the_old_way_is_kept_the_new_way() -> Made<()> {
    let old = |by: Option<(i64, &str)>| {
        let mut old = vec![("show", Value::Bool(true))];
        if let Some((id, name)) = by {
            old.extend([("show_by", int(id)), ("show_name", text(name))]);
        }
        old
    };
    let (editor, viewer, owner) = ((2, "editor"), (3, "viewer"), (1, "owner"));
    type Who = (i64, &'static str);
    // whose it was, who chooses what, and whose it is then; none for a body that stays as it was
    type Chosen<'a> = (Option<Who>, i64, bool, Option<&'a [Who]>);
    let all: &[Chosen<'_>] = &[
        (Some(editor), 2, true, Some(&[editor])),
        (Some(editor), 2, false, None),
        (Some(editor), 1, true, Some(&[editor, owner])),
        (Some(viewer), 2, true, Some(&[viewer, editor])),
        (Some(viewer), 2, false, Some(&[viewer])),
        (None, 2, true, Some(&[editor])),
        (None, 2, false, None),
    ];
    for &(was, by, show, is) in all {
        let world = here("costs-old-choice", Edition::Server)?;
        let d = &world.desk;
        appeals::add(d, &world.editor()?, P, &appeal_of(1, None))?;
        let body = |world: &World| -> Made<Object> {
            let rows = world.rows("claim_appeals")?;
            match items(rows.first().ok_or("the appeal")?).get(1) {
                Some(Value::Object(body)) => Ok(body.clone()),
                _ => Err("its body".into()),
            }
        };
        let plain = body(&world)?;
        let mut kept = plain.clone();
        kept.extend(old(was));
        let held = store::sealed::Kept(Value::Object(kept.clone()));
        common::rows::write(d, |w| {
            use store::rows::entries::claim_appeals as table;
            table::update(w, P, 1, &[table::Change::Body(&held)])
        })?;
        d.forget(P);
        appeals::show(d, &world.call(by)?, P, 1, show, None)?;
        let expected = match is {
            None => kept,
            Some(people) => {
                let people = people.iter().map(|&(id, name)| {
                    Value::Object([("id", int(id)), ("name", text(name))].into())
                });
                let mut expected = plain;
                expected.insert("show_for", Value::Array(people.collect()));
                expected
            }
        };
        let (now, expected) = (body(&world)?, Value::Object(expected));
        let case = format!("{was:?} {by} {show}");
        assert_eq!(written(&Value::Object(now)), written(&expected), "{case}");
    }
    Ok(())
}

// ------------------------------------------------------------ a card's photos

/// A desk over the folder another of `test` left
fn reopened(test: &str, edition: Edition) -> Made<World> {
    let mut parts = desk::parts(&format!("{test}-other"), edition)?;
    let data = parts.store.folder().data().to_owned();
    let data = data.with_file_name(test);
    let first = store::schema::Version::FIRST;
    parts.store = opened(&data, store::open::Options::server(desk::AT, first))?;
    parts.helper = Arc::new(recorded::Looking);
    Ok(World {
        desk: Desk::new(parts),
        at: NOON,
        zone: Zone::utc(),
    })
}

/// The name of the file on the front of the first card, and what it holds
fn front(world: &World) -> Made<(String, Vec<u8>)> {
    let held = held::held(&world.desk)?;
    let cards = held.tables.get("insurance_plans").ok_or("the cards")?;
    let name = said(field(cards.first().ok_or("a card")?, "front")).ok_or("a photo")?;
    let file = held
        .files
        .get(&format!("<data>/profiles/1/insurance/{name}"));
    let data = said(field(file.ok_or("its file")?, "base64")).ok_or("its bytes")?;
    Ok((name.to_owned(), picture(data)?))
}

/// What the child process of the next test does until it is ended
const PHOTOS_UNTIL_ENDED: &str = "COSTS_PHOTOS_UNTIL_ENDED";

#[test]
fn a_card_s_photo_replaced_keeps_the_new_one_after_a_stop() -> Made<()> {
    use insurance::Side::Front;
    const TEST: &str = "costs-photo-stop";
    let (png, webp) = (picture(PNG)?, picture(WEBP)?);
    if std::env::var_os(PHOTOS_UNTIL_ENDED).is_some() {
        let world = reopened(TEST, Edition::Server)?;
        for photo in [&png, &webp].into_iter().cycle() {
            let c = world.editor()?;
            insurance::photo(&world.desk, &c, P, 1, Front, &mut photo.as_slice())?;
        }
    }
    let world = here(TEST, Edition::Server)?;
    let c = world.editor()?;
    insurance::add(&world.desk, &c, P, &card_of("Made Plan", "M1"))?;
    insurance::photo(&world.desk, &c, P, 1, Front, &mut png.as_slice())?;
    let (old, _) = front(&world)?;
    insurance::photo(&world.desk, &c, P, 1, Front, &mut webp.as_slice())?;
    let (new, shown) = front(&world)?;
    assert_ne!(old, new);
    assert_eq!(shown.len(), 44, "its notes are out");
    assert_eq!(world.files()?.len(), 1, "the one replaced is gone");
    // as a stop between the save and the old file's end leaves it
    let folder = world.desk.store().folder().profile(1).join("insurance");
    store::files::write_sealed(&folder.join(&old), world.desk.store().keys(), &png)?;
    drop(world);
    let world = reopened(TEST, Edition::Server)?;
    assert_eq!(front(&world)?, (new, shown));
    drop(world);
    // and wherever the process is when it is ended, the row names a whole photo: the one before or the one after
    let mut left = 0;
    for wait in [150, 210, 260, 330, 390, 450] {
        let mut child = std::process::Command::new(std::env::current_exe()?)
            .args([
                "--exact",
                "a_card_s_photo_replaced_keeps_the_new_one_after_a_stop",
            ])
            .env(PHOTOS_UNTIL_ENDED, "1")
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()?;
        // some have been replaced by then
        let seen = || -> Vec<std::ffi::OsString> {
            let names = std::fs::read_dir(&folder).into_iter().flatten().flatten();
            let mut names: Vec<_> = names.map(|one| one.file_name()).collect();
            names.sort();
            names
        };
        let (before, started) = (seen(), Instant::now());
        while seen() == before && started.elapsed() < Duration::from_secs(20) {
            std::thread::sleep(Duration::from_millis(5));
        }
        std::thread::sleep(Duration::from_millis(wait));
        child.kill()?;
        child.wait()?;
        let world = reopened(TEST, Edition::Server)?;
        let (_, shown) = front(&world)?;
        assert!(shown == png || shown.len() == 44);
        let held = held::held(&world.desk)?;
        let row = held.tables.get("insurance_plans").ok_or("the cards")?;
        let kind = said(field(row.first().ok_or("a card")?, "front_type")).ok_or("its kind")?;
        assert_eq!(kind, if shown == png { "png" } else { "webp" });
        left = world.files()?.len();
    }
    // what a stop leaves is named by no row: at most one file for each
    assert!(left <= 2 + 6, "{left}");
    Ok(())
}

/// A helper whose answer is given to it
struct Answers(Mutex<Option<Result<Looked, WallError>>>);

impl Helper for Answers {
    fn read(&self, _: &Job, _: &[Given], _: &mut dyn FnMut(Message)) -> Result<Answer, WallError> {
        Err(WallError::Refused)
    }

    fn scan(&self, _: Given, _: &str) -> Result<Scan, WallError> {
        Err(WallError::Refused)
    }

    fn unpack(
        &self,
        _: Given,
        _: &Unpack,
        _: Duration,
        _: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<(), WallError> {
        Err(WallError::Refused)
    }

    fn without_cycle(
        &self,
        _: Given,
        _: bool,
        _: Duration,
        _: &mut dyn FnMut(Sent) -> ControlFlow<()>,
    ) -> Result<Rewritten, WallError> {
        Err(WallError::Refused)
    }

    fn look(&self, _: &[Given], _: Look) -> Result<Looked, WallError> {
        let mut answer = self.0.lock().map_err(|_| WallError::Refused)?;
        answer.take().unwrap_or(Err(WallError::Refused))
    }

    fn stop(&self, _: JobId) -> bool {
        false
    }
}

#[test]
fn what_the_helper_gives_is_checked_again() -> Made<()> {
    use insurance::Side::Front;
    let (png, webp) = (picture(PNG)?, picture(WEBP)?);
    let looked = |data: &[u8]| {
        Ok(Looked::Picture {
            data: data.to_vec(),
            kind: picture::Kind::Png,
            removed: vec![Removed::Time],
        })
    };
    let long = {
        // a whole picture of more bytes than was sent
        let mut long = png.clone();
        let chunk = [&200_u32.to_be_bytes()[..], b"pHYs", &[0; 204]].concat();
        long.splice(33..33, chunk);
        long
    };
    let over = WallError::Refused.said(Edition::Server);
    let none = "That file isn't a picture Sanguity can keep: attach a JPEG, PNG or WebP photo.";
    let heic = records::read::photo::PhotoError::Heic.said();
    let gave_way = WallError::GaveWay.said(Edition::Server);
    let refused = [
        // notes left in it, no picture, another answer, more than was sent
        (looked(&webp), Kind::Unprocessable, over.as_str()),
        (looked(b"made up"), Kind::Unprocessable, &over),
        (looked(b""), Kind::Unprocessable, &over),
        (looked(&long), Kind::Unprocessable, &over),
        (Ok(Looked::Pages(1)), Kind::Unprocessable, &over),
        (Err(WallError::Refused), Kind::Unprocessable, &over),
        (Err(WallError::Late), Kind::Unprocessable, &over),
        (
            Err(WallError::Crashed { at: String::new() }),
            Kind::Unprocessable,
            &over,
        ),
        (
            Err(WallError::TooBig("Made up.".to_owned())),
            Kind::Unprocessable,
            &over,
        ),
        // a reader's own words are never passed on
        (
            Err(WallError::Said("Made up.".to_owned())),
            Kind::Wrong,
            none,
        ),
        (Err(WallError::Said(heic.to_owned())), Kind::Wrong, heic),
        (
            Err(WallError::Busy { imports: true }),
            Kind::Busy,
            "A file is being read. Try again when it's done.",
        ),
        (Err(WallError::GaveWay), Kind::Busy, gave_way.as_str()),
        (Err(WallError::Stopped), Kind::Conflict, "You stopped it."),
    ];
    let helper = Arc::new(Answers(Mutex::new(None)));
    let mut parts = desk::parts("costs-photo-answers", Edition::Server)?;
    parts.helper = helper.clone();
    let world = World::over(Desk::new(parts), &held::parsed(HERE)?)?;
    let (d, c) = (&world.desk, world.editor()?);
    insurance::add(d, &c, P, &card_of("Made Plan", "M1"))?;
    for (n, (answer, kind, said)) in refused.into_iter().enumerate() {
        *helper.0.lock().map_err(|_| "held")? = Some(answer);
        let done = insurance::photo(d, &c, P, 1, Front, &mut png.as_slice());
        assert_eq!(words(done, kind).map_err(|e| format!("{n}: {e}"))?, said);
        assert!(world.files()?.is_empty(), "{n}");
    }
    *helper.0.lock().map_err(|_| "held")? = Some(looked(&png));
    let done = insurance::photo(d, &c, P, 1, Front, &mut png.as_slice())?;
    assert_eq!(done.value.removed, ["when it was taken"]);
    Ok(())
}

/// A PNG of `blocks` empty blocks that are kept, and a text of `notes` bytes that isn't
fn png_of(blocks: usize, notes: usize) -> Vec<u8> {
    let chunk = |name: &[u8; 4], body: &[u8]| {
        let size = u32::try_from(body.len()).unwrap_or(u32::MAX);
        [&size.to_be_bytes()[..], name, body, &[0; 4]].concat()
    };
    let mut png = b"\x89PNG\r\n\x1a\n".to_vec();
    png.extend(chunk(b"IHDR", &[0; 13]));
    if notes > 0 {
        png.extend(chunk(b"tEXt", &vec![b'x'; notes]));
    }
    for _ in 0..blocks {
        png.extend(chunk(b"IDAT", &[]));
    }
    png.extend(chunk(b"IEND", &[]));
    png
}

/// A picture may have as many blocks as the size it was sent at allows, which it is held to again once its notes are out
#[test]
fn a_picture_of_very_many_blocks_is_held_to_the_size_it_was_sent_at() -> Made<()> {
    use insurance::Side::Front;
    // 0.4.2 takes it as it is sent, and wouldn't take it sent without its notes
    let (sent, clean) = (png_of(102_000, 4 << 20), png_of(102_000, 0));
    for edition in EDITIONS {
        let world = here("costs-photo-blocks", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        insurance::add(d, &c, P, &card_of("Made Plan", "M1"))?;
        let done = insurance::photo(d, &c, P, 1, Front, &mut clean.as_slice());
        assert!(words(done, Kind::Wrong)?.starts_with("That file isn't a picture"));
        let done = insurance::photo(d, &c, P, 1, Front, &mut sent.as_slice())?;
        assert_eq!(done.value.bytes, u64::try_from(clean.len())?);
        assert!(front(&world)?.1 == clean);
    }
    // and no more than that, whatever the helper gives
    let parts = desk::parts("costs-photo-blocks-most", Edition::Server)?;
    let given = Looked::Picture {
        data: clean.clone(),
        kind: picture::Kind::Png,
        removed: Vec::new(),
    };
    let parts = actions::desk::Parts {
        helper: Arc::new(Answers(Mutex::new(Some(Ok(given))))),
        ..parts
    };
    let world = World::over(Desk::new(parts), &held::parsed(HERE)?)?;
    let (d, c) = (&world.desk, world.editor()?);
    insurance::add(d, &c, P, &card_of("Made Plan", "M1"))?;
    let done = insurance::photo(d, &c, P, 1, Front, &mut clean.as_slice());
    assert_eq!(
        words(done, Kind::Unprocessable)?,
        WallError::Refused.said(Edition::Server)
    );
    Ok(())
}

/// What gives `.0` bytes and counts how many were read
struct Long(u64, u64);

impl io::Read for Long {
    fn read(&mut self, to: &mut [u8]) -> io::Result<usize> {
        let left = usize::try_from(self.0 - self.1).unwrap_or(usize::MAX);
        let n = to.len().min(left);
        to.iter_mut().take(n).for_each(|byte| *byte = 0);
        self.1 += n as u64;
        Ok(n)
    }
}

/// What fails as it is read
struct Broken;

impl io::Read for Broken {
    fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
        Err(io::ErrorKind::ConnectionReset.into())
    }
}

#[test]
fn a_photo_is_read_no_further_than_a_byte_past_the_most() -> Made<()> {
    use insurance::Side::Back;
    for edition in EDITIONS {
        let world = here("costs-photo-most", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        insurance::add(d, &c, P, &card_of("Made Plan", "M1"))?;
        let twenty = 20 << 20;
        let mut long = Long(30 << 20, 0);
        assert_eq!(
            words(insurance::photo(d, &c, P, 1, Back, &mut long), Kind::TooBig)?,
            "That photo is too big: a photo can be at most 20 MB."
        );
        assert_eq!(long.1, twenty + 1);
        // one of the most is looked at
        let done = insurance::photo(d, &c, P, 1, Back, &mut Long(twenty, 0));
        assert!(words(done, Kind::Wrong)?.starts_with("That file isn't a picture"));
        // the most is the server's setting, and never past what is read back
        let png = picture(PNG)?;
        d.set_photo_limit(u64::try_from(png.len())?);
        insurance::photo(d, &c, P, 1, Back, &mut png.as_slice())?;
        d.set_photo_limit(u64::try_from(png.len())? - 1);
        words(
            insurance::photo(d, &c, P, 1, Back, &mut png.as_slice()),
            Kind::TooBig,
        )?;
        d.set_photo_limit(u64::MAX);
        let mut long = Long(30 << 20, 0);
        assert_eq!(
            words(insurance::photo(d, &c, P, 1, Back, &mut long), Kind::TooBig)?,
            "That photo is too big: a photo can be at most 25 MB."
        );
        let broken = insurance::photo(d, &c, P, 1, Back, &mut Broken);
        assert!(matches!(broken, Err(ActionError::Store(_))));
        assert_eq!(world.files()?.len(), 1);
    }
    Ok(())
}

// ------------------------------------------------------------ what is never said

#[test]
fn no_member_id_in_a_log_line() -> Made<()> {
    for edition in EDITIONS {
        let world = here("costs-lines", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        let mut card = card_of("Secretplan", "MEMBER77");
        card.insert("group", text("GROUP77"));
        card.insert("payer", text("PAYER77"));
        card.insert("holder", text("Holder Seventyseven"));
        let png = picture(PNG)?;
        for (side, other) in [
            (insurance::Side::Front, insurance::Side::Back),
            (insurance::Side::Back, insurance::Side::Front),
        ] {
            let id = insurance::add(d, &c, P, &card)?.value;
            let was = world.version("insurance_plans", id)?;
            insurance::change(d, &c, P, id, &card, Some(&was))?;
            insurance::photo(d, &c, P, id, side, &mut png.as_slice())?;
            insurance::photo_off(d, &c, P, id, side)?;
            words(insurance::photo_off(d, &c, P, id, other), Kind::Gone)?;
            insurance::remove(d, &c, P, id)?;
        }
        let bill = plans::Bill {
            claim: Some(1),
            ..bill_of("Provider77")
        };
        plans::add_bill(d, &c, P, &bill)?;
        let was = world.version("cost_bills", 1)?;
        plans::change_bill(d, &c, P, 1, &bill, Some(&was))?;
        let mut appeal = appeal_of(1, None);
        appeal.fields.insert("ref", text("REF77"));
        appeal.fields.insert("note", text("Note seventyseven"));
        appeal.fields.insert("amount", text("7777.77"));
        appeals::add(d, &c, P, &appeal)?;
        let was = world.version("claim_appeals", 1)?;
        appeals::change(d, &c, P, 1, &appeal.fields, Some(&was))?;
        appeals::show(d, &c, P, 1, true, None)?;
        appeals::remove(d, &c, P, 1)?;
        plans::remove_bill(d, &c, P, 1)?;
        plans::add_plan(d, &c, P, &plan_from("2077-07-07"))?;
        plans::remove_plan(d, &c, P, 1)?;
        let mark = marks::Mark {
            payment: Some("manual:made-2"),
            claim: Some(1),
            hsa: Some(marks::Tag::Hsa),
            ..marks::Mark::default()
        };
        marks::mark(d, &c, P, &mark)?;
        let held = held::held(d)?;
        let lines = held.tables.get("activity").ok_or("the lines")?;
        assert_eq!(lines.len(), 20);
        let mut said = BTreeSet::new();
        for line in lines {
            let line = written(line);
            for secret in [
                "77", "secret", "seventy", "made:", "made-", "manual", "clinic",
            ] {
                assert!(!pycompat::text::lower(&line).contains(secret), "{line}");
            }
            said.insert(
                line.split_once("\"detail\":")
                    .ok_or("a detail")?
                    .1
                    .to_owned(),
            );
        }
        assert!(
            said.iter()
                .any(|line| line.starts_with(r#"{"change":"photo.delete","side":"back"}"#))
        );
        assert!(said.iter().any(|line| {
            line.starts_with(r#"{"action":"cost","of":"payment","claim":"claim","hsa":"HSA"}"#)
        }));
        // nor in what an error is written as
        card.insert("phones", held::parsed(r#"[{"label": "LABEL77"}]"#)?);
        let refused = insurance::add(d, &c, P, &card).err().ok_or("refused")?;
        assert_eq!(format!("{refused:?} {refused}"), "Said(Wrong) Said(Wrong)");
    }
    Ok(())
}

/// What is said of a payment is written for a log as which of them was said and never as what
#[test]
fn a_mark_is_written_without_what_it_says() {
    let mark = marks::Mark {
        payment: Some("manual:secret-77"),
        event: Some(7701),
        hsa: Some(marks::Tag::Hsa),
        claim: Some(7702),
        same: Some(marks::Same::Is(true)),
    };
    let said = format!("{mark:?} {mark:#?}");
    for secret in ["manual", "secret", "77", "Hsa", "true"] {
        assert!(!said.contains(secret), "{said}");
    }
    assert!(said.starts_with("Mark"), "{said}");
}

// ------------------------------------------------------------ what can't be read

/// Puts what can't be opened in the place of a column
fn damage(world: &World, table: &str, column: &str, id: i64) -> Made<()> {
    let update = Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![(column.to_owned(), Cell::Text("damaged".to_owned()))],
    };
    raw::change(world.desk.store(), &[update])?;
    world.desk.forget(P);
    Ok(())
}

/// Every table's rows as they are stored
fn stored(world: &World) -> Made<Vec<(String, Vec<raw::Cells>)>> {
    Ok(raw::read(world.desk.store())?)
}

type Act = fn(&World, &Call<'_>) -> Result<(), ActionError>;

fn now(world: &World, table: &str, id: i64) -> Option<String> {
    world.version(table, id).ok()
}

fn tag(event: bool) -> marks::Mark<'static> {
    marks::Mark {
        payment: (!event).then_some("manual:made-1"),
        event: event.then_some(1),
        hsa: Some(marks::Tag::Fsa),
        ..marks::Mark::default()
    }
}

/// Each thing that is done, and what it changes
const ACTS: &[(&str, Act)] = &[
    ("mark a payment", |w, c| {
        marks::mark(&w.desk, c, P, &tag(false)).map(drop)
    }),
    ("mark a claim", |w, c| {
        marks::mark(&w.desk, c, P, &tag(true)).map(drop)
    }),
    ("add_plan", |w, c| {
        plans::add_plan(&w.desk, c, P, &plan_from("2030-01-01")).map(drop)
    }),
    ("change_plan", |w, c| {
        let was = now(w, "cost_plans", 1);
        plans::change_plan(&w.desk, c, P, 1, &plan_from("2031-01-01"), was.as_deref()).map(drop)
    }),
    ("remove_plan", |w, c| {
        plans::remove_plan(&w.desk, c, P, 1).map(drop)
    }),
    ("add_bill", |w, c| {
        let bill = plans::Bill {
            claim: Some(2),
            file_import: Some(3),
            ..bill_of("Made Lab")
        };
        plans::add_bill(&w.desk, c, P, &bill).map(drop)
    }),
    ("change_bill", |w, c| {
        let was = now(w, "cost_bills", 1);
        plans::change_bill(&w.desk, c, P, 1, &bill_of("Another"), was.as_deref()).map(drop)
    }),
    ("remove_bill", |w, c| {
        plans::remove_bill(&w.desk, c, P, 1).map(drop)
    }),
    ("appeals::add", |w, c| {
        appeals::add(&w.desk, c, P, &appeal_of(1, Some(1))).map(drop)
    }),
    ("appeals::change", |w, c| {
        let (was, fields) = (now(w, "claim_appeals", 1), appeal_of(1, None).fields);
        appeals::change(&w.desk, c, P, 1, &fields, was.as_deref()).map(drop)
    }),
    ("appeals::remove", |w, c| {
        appeals::remove(&w.desk, c, P, 1).map(drop)
    }),
    ("appeals::show", |w, c| {
        appeals::show(&w.desk, c, P, 1, true, None).map(drop)
    }),
    ("insurance::add", |w, c| {
        insurance::add(&w.desk, c, P, &card_of("Another", "")).map(drop)
    }),
    ("insurance::change", |w, c| {
        let was = now(w, "insurance_plans", 1);
        let card = card_of("Changed", "");
        insurance::change(&w.desk, c, P, 1, &card, was.as_deref()).map(drop)
    }),
    ("insurance::remove", |w, c| {
        insurance::remove(&w.desk, c, P, 1).map(drop)
    }),
    ("insurance::photo", |w, c| {
        let png = picture(PNG).unwrap_or_default();
        let front = insurance::Side::Front;
        insurance::photo(&w.desk, c, P, 1, front, &mut png.as_slice()).map(drop)
    }),
];

/// A profile with one of everything, where each of [`ACTS`] can be done
fn one_of_each(test: &str, edition: Edition) -> Made<World> {
    let world = here(test, edition)?;
    let (d, c) = (&world.desk, world.editor()?);
    for event in [false, true] {
        let mark = marks::Mark {
            hsa: Some(marks::Tag::Hsa),
            ..tag(event)
        };
        marks::mark(d, &c, P, &mark)?;
    }
    plans::add_plan(d, &c, P, &plan_from("2026-01-01"))?;
    plans::add_bill(d, &c, P, &bill_of("Made Clinic"))?;
    appeals::add(d, &c, P, &appeal_of(1, None))?;
    insurance::add(d, &c, P, &card_of("Made Plan", "M1"))?;
    let png = picture(PNG)?;
    insurance::photo(d, &c, P, 1, insurance::Side::Front, &mut png.as_slice())?;
    Ok(world)
}

#[test]
fn reads_what_says_left_out() -> Made<()> {
    // the row that can't be read, how the records say so, and what may be done all the same
    let all: &[(&str, &str, &[&str])] = &[
        ("cost_marks", "value", &["mark a claim"]),
        ("cost_plans", "body", &["remove_plan"]),
        ("cost_bills", "body", &["add_bill", "remove_bill"]),
        ("claim_appeals", "body", &[]),
        (
            "insurance_plans",
            "body",
            &["insurance::add", "insurance::remove", "insurance::photo"],
        ),
        ("events", "body", &[]),
        ("events", "cost", &[]),
    ];
    let touches = |table: &str, act: &str| match table {
        "cost_marks" => act.starts_with("mark"),
        "cost_plans" => act.ends_with("plan"),
        "cost_bills" => act.ends_with("bill"),
        "claim_appeals" => act.starts_with("appeals"),
        "insurance_plans" => act.starts_with("insurance"),
        _ => act == "mark a claim",
    };
    for edition in EDITIONS {
        for &(table, column, taken) in all {
            for &(name, act) in ACTS {
                if !touches(table, name) {
                    continue;
                }
                let world = one_of_each("costs-unread", edition)?;
                damage(&world, table, column, 1)?;
                let c = world.editor()?;
                let unread = world.desk.opened(&c, P)?.ok_or("records")?.rows.unread;
                let marked = unread
                    .iter()
                    .any(|(t, c, n)| (t, c, n) == (table, column, 1));
                assert!(marked, "{table}.{column}: the records don't say it");
                let before = (stored(&world)?, world.files_on_disk()?);
                let done = act(&world, &c);
                if taken.contains(&name) {
                    done.map_err(|e| format!("{table} {name}: {e:?}"))?;
                    continue;
                }
                assert!(
                    matches!(done, Err(ActionError::Unreadable)),
                    "{table}.{column} {name}: {done:?}"
                );
                let after = (stored(&world)?, world.files_on_disk()?);
                assert!(after == before, "{table}.{column} {name}");
            }
        }
        // a claim or a file that isn't among the records, where one of them can't be read, may be that one
        let world = one_of_each("costs-unread", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        let asked = [
            plans::Bill {
                claim: Some(1),
                ..bill_of("Made Clinic")
            },
            plans::Bill {
                file_import: Some(1),
                ..bill_of("Made Clinic")
            },
        ];
        words(plans::add_bill(d, &c, P, &asked[1]), Kind::Wrong)?;
        damage(&world, "events", "cost", 1)?;
        for bill in &asked {
            let done = plans::add_bill(d, &c, P, bill);
            assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        }
        // nor where a correction of one can't be
        let world = one_of_each("costs-unread", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        words(plans::add_bill(d, &c, P, &asked[1]), Kind::Wrong)?;
        let hidden = r#"{"edits": [{"id": 1, "profile_id": 1, "target": "made", "target_key": "made:3", "action": "hide", "value": {}, "at": 1794700001}]}"#;
        held::insert(
            d,
            &[("edits", items(field(&held::parsed(hidden)?, "edits")))],
        )?;
        words(plans::add_bill(d, &c, P, &asked[1]), Kind::Wrong)?;
        damage(&world, "edits", "value", 1)?;
        let done = plans::add_bill(d, &c, P, &asked[1]);
        assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        // and a payment no record has, where an import's own lists can't be read
        let nothing = marks::Mark {
            payment: Some("manual:nothing"),
            ..tag(false)
        };
        let world = one_of_each("costs-unread", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        words(marks::mark(d, &c, P, &nothing), Kind::Gone)?;
        damage(&world, "imports", "meta", 1)?;
        let done = marks::mark(d, &c, P, &nothing);
        assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        // and a claim that a payment is said to have paid
        let paid = marks::Mark {
            claim: Some(1),
            ..tag(false)
        };
        let world = one_of_each("costs-unread", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        let none = marks::Mark {
            claim: Some(9),
            ..paid
        };
        words(marks::mark(d, &c, P, &none), Kind::Wrong)?;
        damage(&world, "events", "cost", 1)?;
        let done = marks::mark(d, &c, P, &paid);
        assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    }
    Ok(())
}

/// A card that can't be read is listed as one that can't be, beside the others, and is never taken for an empty one
#[test]
fn a_card_that_can_t_be_read_is_listed_as_unread() -> Made<()> {
    for edition in EDITIONS {
        let world = here("costs-card-unread", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        for name in ["First", "Second", "Third"] {
            insurance::add(d, &c, P, &card_of(name, "M1"))?;
        }
        let png = picture(PNG)?;
        let front = insurance::Side::Front;
        insurance::photo(d, &c, P, 2, front, &mut png.as_slice())?;
        let whole = insurance::listing(d, &c, P)?;
        assert_eq!((whole.plans.len(), whole.unread), (3, 0));
        assert!(whole.plans.iter().all(|plan| !plan.contains_key("unread")));
        damage(&world, "insurance_plans", "body", 2)?;
        let now = insurance::listing(d, &c, P)?;
        assert_eq!(now.unread, 1);
        // nothing else of it, and nothing that looks like a field left empty
        let rev = world.version("insurance_plans", 2)?;
        assert_eq!(rev.len(), 20);
        let unread = Object::from([
            ("id", int(2)),
            ("unread", Value::Bool(true)),
            ("rev", text(&rev)),
        ]);
        assert_eq!(now.plans.get(1), Some(&unread));
        for n in [0, 2] {
            assert_eq!(now.plans.get(n), whole.plans.get(n), "{n}");
        }
        // it isn't changed, from the page that lists it either
        let card = card_of("Another", "");
        let done = insurance::change(d, &c, P, 2, &card, Some(&rev));
        assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        // a body that is no object is no card either
        let other = Change::Update {
            table: "insurance_plans".to_owned(),
            key: vec![("id".to_owned(), Cell::Int(3))],
            cells: vec![("body".to_owned(), Cell::Blob(b"made up".to_vec()))],
        };
        raw::change(d.store(), &[other])?;
        let now = insurance::listing(d, &c, P)?;
        assert_eq!((now.plans.len(), now.unread), (3, 2));
        let third = now.plans.get(2).ok_or("the third")?;
        assert_eq!(third.get("unread"), Some(&Value::Bool(true)));
        // and each goes by hand, with its photo
        insurance::remove(d, &c, P, 3)?;
        insurance::remove(d, &c, P, 2)?;
        assert!(world.files_on_disk()?.is_empty());
        let now = insurance::listing(d, &c, P)?;
        assert_eq!((now.plans.len(), now.unread), (1, 0));
    }
    Ok(())
}

/// The cards are listed without a look at the profile's other rows, however much those hold
#[test]
fn cards_are_listed_without_the_profile_s_other_rows() -> Made<()> {
    let world = one_of_each("costs-card-rows", Edition::Server)?;
    let (d, c) = (&world.desk, world.editor()?);
    let long = "x".repeat(200_000);
    let others = (1..=100).map(|id| Change::Insert {
        table: "followups".to_owned(),
        cells: vec![
            ("id".to_owned(), Cell::Int(id)),
            ("profile_id".to_owned(), Cell::Int(1)),
            ("body".to_owned(), Cell::Text(long.clone())),
            ("created_name".to_owned(), Cell::Text("editor".to_owned())),
            ("created".to_owned(), Cell::Int(1_794_700_000)),
        ],
    });
    raw::change(d.store(), &others.collect::<Vec<_>>())?;
    let (mut listing, mut every) = (Duration::MAX, Duration::MAX);
    for _ in 0..3 {
        let started = Instant::now();
        assert_eq!(insurance::listing(d, &c, P)?.plans.len(), 1);
        listing = listing.min(started.elapsed());
        let started = Instant::now();
        common::rows::read(d, |r| store::rows::versions::of_profile(r, P))?;
        every = every.min(started.elapsed());
    }
    assert!(listing * 4 < every, "{listing:?}, and {every:?} for all");
    Ok(())
}

impl World {
    /// The files of cards' photos as they are on disk, in no row's words
    fn files_on_disk(&self) -> Made<Vec<std::ffi::OsString>> {
        let folder = self.desk.store().folder().profile(1).join("insurance");
        if !folder.exists() {
            return Ok(Vec::new());
        }
        let names = std::fs::read_dir(folder)?;
        let names = names.map(|one| Ok(one?.file_name()));
        let mut names = names.collect::<Made<Vec<_>>>()?;
        names.sort();
        Ok(names)
    }
}

/// A record's details say nothing of whether there is a claim, a payment or a file: where some can't be read, one that
/// isn't there is said not to be
#[test]
fn details_that_can_t_be_read_hide_no_claim_payment_or_file() -> Made<()> {
    for edition in EDITIONS {
        let world = one_of_each("costs-details", edition)?;
        let (d, c) = (&world.desk, world.editor()?);
        for id in [1, 9] {
            damage(&world, "events", "detail", id)?;
        }
        let unread = d.opened(&c, P)?.ok_or("records")?.rows.unread;
        assert_eq!(unread.of("events", "detail"), 2);
        let nothing = marks::Mark {
            payment: Some("manual:nothing"),
            ..tag(false)
        };
        words(marks::mark(d, &c, P, &nothing), Kind::Gone)?;
        let nothing = marks::Mark {
            event: Some(7),
            ..tag(true)
        };
        words(marks::mark(d, &c, P, &nothing), Kind::Gone)?;
        let nothing = marks::Mark {
            claim: Some(7),
            ..tag(false)
        };
        words(marks::mark(d, &c, P, &nothing), Kind::Wrong)?;
        let asked = |claim: Option<i64>, file_import: Option<i64>| plans::Bill {
            claim,
            file_import,
            ..bill_of("Made Lab")
        };
        for bill in [asked(Some(7), None), asked(None, Some(1))] {
            words(plans::add_bill(d, &c, P, &bill), Kind::Wrong)?;
        }
        // those that are there are found, and refused for what can't be read of them
        for bill in [asked(Some(1), None), asked(None, Some(3))] {
            let done = plans::add_bill(d, &c, P, &bill);
            assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        }
        let done = marks::mark(d, &c, P, &tag(true));
        assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
        // and the rest is done
        marks::mark(d, &c, P, &tag(false))?;
        plans::add_bill(d, &c, P, &asked(Some(2), None))?;
    }
    Ok(())
}

// ------------------------------------------------------------ who may, and of what

#[test]
fn whether_they_may_is_asked_where_it_is_written() -> Made<()> {
    for &(name, act) in ACTS {
        let world = one_of_each("costs-may", Edition::Server)?;
        let (asked, allowed) = (Flag::new(0), Flag::new(i32::MAX));
        let under = Flag::new(false);
        let still = |_: &Read<'_>| {
            asked.set(asked.get() + 1);
            // a write from inside one is refused at once
            let store = world.desk.store();
            let busy = store.write(|_| Ok(()), |_| Ok::<_, ActionError>(()));
            let error = store::error::StoreError::Busy;
            under.set(busy.is_err_and(|e| matches!(e, ActionError::Store(e) if e == error)));
            match asked.get() > allowed.get() {
                true => Err(Denied::SignedOut.into()),
                false => Ok(()),
            }
        };
        let c = Call {
            still: &still,
            ..world.editor()?
        };
        act(&world, &c).map_err(|e| format!("{name}: {e:?}"))?;
        assert!(under.get(), "{name}: asked last before the write lock");
        let times = asked.get();
        drop(world);
        // whoever's access ends before the last time it is asked changes nothing
        let world = one_of_each("costs-may", Edition::Server)?;
        for allow in 0..times {
            asked.set(0);
            allowed.set(allow);
            let still = |_: &Read<'_>| {
                asked.set(asked.get() + 1);
                match asked.get() > allowed.get() {
                    true => Err(Denied::SignedOut.into()),
                    false => Ok(()),
                }
            };
            let c = Call {
                still: &still,
                ..world.editor()?
            };
            let before = (stored(&world)?, world.files_on_disk()?);
            // (what is kept is asked for again, as it was the first time)
            world.desk.forget_all();
            let refused = act(&world, &c);
            assert!(
                matches!(refused, Err(ActionError::Denied(_))),
                "{name} {allow}"
            );
            let after = (stored(&world)?, world.files_on_disk()?);
            assert!(after == before, "{name} {allow}");
        }
    }
    Ok(())
}

#[test]
fn a_viewer_is_told_so_before_what_they_sent_is_read() -> Made<()> {
    let world = one_of_each("costs-viewer", Edition::Server)?;
    let (d, c) = (&world.desk, world.call(3)?);
    let (empty, mut unread) = (Object::new(), Long(1, 0));
    let front = insurance::Side::Front;
    let refused = vec![
        marks::mark(d, &c, P, &marks::Mark::default()).map(drop),
        plans::add_plan(d, &c, P, &empty).map(drop),
        plans::change_plan(d, &c, P, 1, &empty, None).map(drop),
        plans::remove_plan(d, &c, P, 9).map(drop),
        plans::add_bill(d, &c, P, &plans::Bill::default()).map(drop),
        plans::change_bill(d, &c, P, 1, &plans::Bill::default(), None).map(drop),
        plans::remove_bill(d, &c, P, 9).map(drop),
        appeals::add(d, &c, P, &appeals::New::default()).map(drop),
        appeals::change(d, &c, P, 9, &empty, None).map(drop),
        appeals::remove(d, &c, P, 9).map(drop),
        insurance::add(d, &c, P, &empty).map(drop),
        insurance::change(d, &c, P, 9, &empty, None).map(drop),
        insurance::remove(d, &c, P, 9).map(drop),
        insurance::photo(d, &c, P, 1, front, &mut unread).map(drop),
        insurance::photo_off(d, &c, P, 9, front).map(drop),
    ];
    for (n, refused) in refused.into_iter().enumerate() {
        let editor = Denied::NeedsRole(Role::Editor);
        assert!(
            matches!(&refused, Err(ActionError::Denied(denied)) if *denied == editor),
            "{n}: {refused:?}"
        );
    }
    assert_eq!(unread.1, 0, "nothing of the photo was read");
    // what a viewer reads, and what someone who is no member doesn't
    assert_eq!(insurance::listing(d, &c, P)?.plans.len(), 1);
    let other = insurance::listing(d, &world.call(4)?, P);
    assert!(matches!(other, Err(ActionError::Denied(Denied::NoProfile))));
    Ok(())
}

#[test]
fn another_profile_s_is_as_one_that_isn_t_there() -> Made<()> {
    const THEIRS: &[(&str, i64)] = &[
        ("cost_marks", 1),
        ("cost_plans", 1),
        ("cost_bills", 1),
        ("claim_appeals", 1),
        ("insurance_plans", 1),
    ];
    let world = one_of_each("costs-theirs", Edition::Server)?;
    common::rows::profile(&world.desk, "Another")?;
    let moved = THEIRS.iter().map(|&(table, id)| Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), Cell::Int(id))],
        cells: vec![("profile_id".to_owned(), Cell::Int(2))],
    });
    raw::change(world.desk.store(), &moved.collect::<Vec<_>>())?;
    world.desk.forget_all();
    let c = world.editor()?;
    let before = stored(&world)?;
    for &(name, act) in ACTS {
        let one = ["change", "remove", "show", "photo"];
        if !one.iter().any(|what| name.contains(what)) {
            continue;
        }
        let refused = words(act(&world, &c), Kind::Gone).map_err(|e| format!("{name}: {e}"))?;
        assert!(
            refused.starts_with("There's no such ") || refused == "That plan isn't here any more.",
            "{name}: {refused}"
        );
    }
    let off = insurance::photo_off(&world.desk, &c, P, 1, insurance::Side::Front);
    assert_eq!(words(off, Kind::Gone)?, "That photo isn't here.");
    assert!(stored(&world)? == before);
    assert!(insurance::listing(&world.desk, &c, P)?.plans.is_empty());
    Ok(())
}

// ------------------------------------------------------------ the rest

/// Where what was paid couldn't be worked out, no payment is said not to be there
#[test]
fn a_payment_is_not_said_to_be_gone_where_costs_are_left_out() -> Made<()> {
    let world = here("costs-left-out", Edition::Server)?;
    // thirty thousand, each from a provider of thirty-two words: more than what is worked out may hold
    let claims = (100..30_100).map(|id| {
        let names: Vec<String> = (0..32).map(|n| format!("w{}x{n:02}", id % 50)).collect();
        let provider = names.join(" ");
        format!(
            r#"{{"id": {id}, "profile_id": 1, "import_id": 1, "body": {{"k": "claim", "t": "2026-10-02"}},
                "cost": {{"id": {id}, "d": "2026-10-02", "billed": 90, "paid": 0, "owe": 40, "prov": "{provider}"}}, "cost_seq": {id}, "key_hash": ""}}"#
        )
    });
    let claims = held::parsed(&format!("[{}]", claims.collect::<Vec<_>>().join(",")))?;
    let (d, c) = (&world.desk, world.editor()?);
    plans::add_bill(d, &c, P, &bill_of("Made Clinic"))?;
    held::insert(d, &[("events", items(&claims))])?;
    d.forget(P);
    let records = d.records(&c, P)?.ok_or("records")?;
    assert_eq!(records.left_out(), [records::assemble::Part::Costs]);
    let done = marks::mark(d, &c, P, &tag(false));
    assert!(matches!(done, Err(ActionError::Unreadable)), "{done:?}");
    // a claim's share is there all the same
    marks::mark(d, &c, P, &tag(true))?;
    Ok(())
}

/// Many payments of one key, each come again in another import: what is said of one takes no time that grows with their
/// square
#[test]
fn many_payments_of_one_key_are_marked_soon() -> Made<()> {
    const EACH: usize = 60_000;
    let all = (1..=EACH).map(|n| {
        format!(
            r#"{{"d": "2026-10-08", "amount": {n}, "payee": "Made Clinic", "key": "manual:one"}}"#
        )
    });
    let all = all.collect::<Vec<_>>().join(",");
    let import = |id: i64| {
        format!(
            r#"{{"id": {id}, "profile_id": 1, "at": 1794700001, "origin": "upload", "format": "manual",
                "meta": {{"outOfPocket": {{"payments": [{all}]}}}}}}"#
        )
    };
    let rows = format!(r#"{{"imports": [{}, {}]}}"#, import(1), import(2));
    let world = World::new(
        "costs-many-payments",
        Edition::Server,
        &held::parsed(&rows)?,
    )?;
    let (d, c) = (&world.desk, world.editor()?);
    {
        let records = d.records(&c, P)?.ok_or("records")?;
        let oop = records.records().rest.get("oop").ok_or("what was paid")?;
        let payments = items(field(oop, "payments"));
        let again = payments.iter();
        let again = again.filter(|one| whole(field(one, "dup")).is_some());
        assert_eq!((payments.len(), again.count()), (2 * EACH, EACH));
    }
    // the one asks for the payments come again, and the other doesn't: the sooner of two each
    let timed = |said: marks::Mark<'_>| -> Made<Duration> {
        let mut soonest = Duration::MAX;
        for _ in 0..2 {
            d.records(&c, P)?;
            let started = Instant::now();
            marks::mark(d, &c, P, &said)?;
            soonest = soonest.min(started.elapsed());
        }
        Ok(soonest)
    };
    let one = marks::Mark {
        payment: Some("manual:one"),
        ..marks::Mark::default()
    };
    let plain = timed(marks::Mark {
        hsa: Some(marks::Tag::Auto),
        ..one
    })?;
    let asked = timed(marks::Mark {
        claim: Some(-1),
        ..one
    })?;
    assert!(asked < plain * 2, "{asked:?}, and {plain:?} without");
    Ok(())
}

/// What a card's form gives is taken to its length and not a character past it
#[test]
fn a_card_is_held_to_its_lengths() -> Made<()> {
    let world = here("costs-card", Edition::Server)?;
    let (d, c) = (&world.desk, world.editor()?);
    for (key, most) in [
        ("name", 120),
        ("member", 60),
        ("group", 60),
        ("holder", 120),
        ("rxbin", 60),
        ("rxpcn", 60),
        ("rxgroup", 60),
        ("payer", 60),
    ] {
        for (over, n) in [(false, most), (true, most + 1)] {
            let mut card = card_of("Made Plan", "");
            card.insert(key, Value::Str("é".repeat(n)));
            let done = insurance::add(d, &c, P, &card);
            if over {
                let end = format!("can be at most {most} characters.");
                assert!(words(done, Kind::Wrong)?.ends_with(&end), "{key}");
            } else {
                insurance::remove(d, &c, P, done?.value)?;
            }
        }
    }
    Ok(())
}
