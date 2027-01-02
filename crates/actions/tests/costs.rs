//! What a person says and types about costs, appeals and insurance cards

mod common;

use std::cell::Cell as Flag;
use std::io::Read as _;
use std::path::Path;
use std::sync::Arc;

use actions::costs::{appeals, marks, plans};
use actions::desk::Desk;
use actions::{ActionError, By, Call, Denied, Done, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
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
    assert_eq!(ran.asked + ran.carried, 608);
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

// ------------------------------------------------------------ rules of their own

const EDITIONS: [Edition; 2] = [Edition::Server, Edition::Phone];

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
    let empty = Object::new();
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
    ];
    for (n, refused) in refused.into_iter().enumerate() {
        let editor = Denied::NeedsRole(Role::Editor);
        assert!(
            matches!(&refused, Err(ActionError::Denied(denied)) if *denied == editor),
            "{n}: {refused:?}"
        );
    }
    Ok(())
}

#[test]
fn another_profile_s_is_as_one_that_isn_t_there() -> Made<()> {
    const THEIRS: &[(&str, i64)] = &[
        ("cost_marks", 1),
        ("cost_plans", 1),
        ("cost_bills", 1),
        ("claim_appeals", 1),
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
    assert!(stored(&world)? == before);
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
