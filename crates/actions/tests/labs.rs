//! Lab names matched, results said to be the same, units chosen and spreadsheet columns matched: on what 0.4.2 recorded,
//! step by step against its own routes, and each rule by itself

mod common;

use std::collections::BTreeMap;
use std::path::Path;

use actions::labs::names::{self, Change, New};
use actions::labs::{Brought, columns, load_back, refile, same, units};
use actions::{ActionError, By, Call, Denied, Desk, Done, Heard, Kind, Said};
use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Int, Object, Options, Style, Value};
use pycompat::zone::Zone;
use records::Edition;
use records::import::csv::mapper::{Sniffed, match_layouts};
use records::import::{Column, Field, SavedLayout};
use records::keys::marks::look;
use records::keys::names::name_norm;
use records::keys::source;
use records::review::labs::{self as review, Match};
use store::activity::System;
use store::raw;
use store::rows::labs::Hashed;
use store::rows::people::Role;
use store::rows::records::{
    csv_maps, imports, labmap_changes, labmaps, same_results, unit_choices,
};
use store::rows::{ProfileId, UserId};
use store::sealed::KeptSpaced;
use store::tx::{Read, Write};
use vault::password::Pepper;

use common::Made;
use common::acts::fixes;
use common::desk::{AT, parts};
use common::held;
use common::helper::Listening;
use common::replay::replay;
use common::rows::{lines, read, user, write};

/// The profile, its editor and an admin, as the table's rows name them
const P: ProfileId = ProfileId(1);
const OTHER: ProfileId = ProfileId(2);
const EDITOR: UserId = UserId(2);
const ADMIN: UserId = UserId(3);

const STEPS: &str = include_str!("data/labs_actions.tsv");

// ------------------------------------------------------------ values

fn json(said: &str) -> Made<Value> {
    let options = Options {
        max_depth: 64,
        keep_decimals: false,
    };
    let read = pycompat::json::read(said, &options).map_err(|e| format!("{e:?}"))?;
    Ok(read.value)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    pycompat::json::write(value, style)
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(value: &Value) -> Made<&Object> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err("an object".into()),
    }
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn word<'a>(of: &'a Object, key: &str) -> Option<&'a str> {
    match of.get(key) {
        Some(Value::Str(said)) => Some(said),
        _ => None,
    }
}

fn number(of: &Object, key: &str) -> Option<i64> {
    match of.get(key) {
        Some(Value::Int(Int::Small(n))) => Some(*n),
        _ => None,
    }
}

fn flag(of: &Object, key: &str) -> bool {
    of.get(key) == Some(&Value::Bool(true))
}

fn whole(n: usize) -> Value {
    int(i64::try_from(n).unwrap_or(i64::MAX))
}

// ------------------------------------------------------------ a desk with labs in it

fn still(_: &Read<'_>) -> Result<(), ActionError> {
    Ok(())
}

struct World {
    desk: Desk,
    heard: std::sync::Arc<Listening>,
    zone: Zone,
    at: i64,
}

/// Made-up accounts and two profiles, and the rows of `tables`
fn world(test: &str, edition: Edition, tables: &Object) -> Made<World> {
    let mut parts = parts(test, edition)?;
    // the recorder's, which the table's hashes are made with
    parts.pepper = Pepper::from_bytes(std::array::from_fn(|i| {
        u8::try_from(i).unwrap_or(0).wrapping_add(32)
    }));
    let heard = std::sync::Arc::new(Listening::default());
    parts.ears = heard.clone();
    let desk = Desk::new(parts);
    let fixed = json(
        r#"{"users": [{"id": 2, "username": "editor", "pw_hash": "made-up", "is_admin": 0, "created": 1794000000},
                      {"id": 3, "username": "admin", "pw_hash": "made-up", "is_admin": 1, "created": 1794000000}],
            "profiles": [{"id": 1, "name": "Made up", "created": 1794000000, "records_rev": 1},
                         {"id": 2, "name": "Made up", "created": 1794000000, "records_rev": 1}],
            "memberships": [{"user_id": 2, "profile_id": 1, "role": "editor"},
                            {"user_id": 3, "profile_id": 1, "role": "viewer"}]}"#,
    )?;
    let all = object(&fixed)?.iter().chain(tables.iter());
    let all: Vec<(&str, &[Value])> = all
        .map(|(table, rows)| (table.as_str(), items(Some(rows))))
        .collect();
    held::clear(&desk, "meta")?;
    held::insert(&desk, &all)?;
    Ok(World {
        desk,
        heard,
        zone: Zone::utc(),
        at: AT,
    })
}

/// A profile of three imports, each series of `labs`: its import, name, unit and code
fn with_labs(test: &str, labs: &[(i64, &str, &str, &str)]) -> Made<World> {
    with_labs_of(test, Edition::Server, labs, &[])
}

fn with_labs_of(
    test: &str,
    edition: Edition,
    labs: &[(i64, &str, &str, &str)],
    maps: &[Value],
) -> Made<World> {
    let owner = |import: i64| if import == 4 { 2 } else { 1 };
    let import = |id: i64| {
        Value::Object(Object::from([
            ("id", int(id)),
            ("profile_id", int(owner(id))),
            ("at", int(AT - 10 + id)),
            ("origin", text("upload")),
            ("format", text("csv")),
            ("meta", Value::Object(Object::new())),
        ]))
    };
    let (mut series, mut results) = (Vec::new(), Vec::new());
    for (n, (import, name, unit, code)) in (1_i64..).zip(labs) {
        let mut body = Object::from([("name", text(name)), ("unit", text(unit))]);
        if !code.is_empty() {
            body.insert("loinc", text(code));
        }
        let of = |id: i64, body: Value| {
            Object::from([
                ("id", int(id)),
                ("profile_id", int(owner(*import))),
                ("import_id", int(*import)),
                ("body", body),
            ])
        };
        series.push(Value::Object(of(n, Value::Object(body))));
        let point = json(r#"["2026-01-04T09:00:00", 5, null, null, "", "5", ""]"#)?;
        let mut result = of(n, point);
        result.insert("series_id", int(n));
        results.push(Value::Object(result));
    }
    let tables = Object::from([
        ("imports", Value::Array((1..=4).map(import).collect())),
        ("series", Value::Array(series)),
        ("results", Value::Array(results)),
        ("labmaps", Value::Array(maps.to_vec())),
    ]);
    world(test, edition, &tables)
}

impl World {
    fn call(&self, by: UserId) -> Made<Call<'_>> {
        let name = if by == ADMIN { "admin" } else { "editor" };
        let by = By::Person {
            user: by,
            name,
            session: None,
            ip: Some("127.0.0.1"),
        };
        Ok(Call {
            by,
            still: &still,
            now: self.now()?,
            zone: &self.zone,
        })
    }

    fn now(&self) -> Made<DateTime> {
        let date = Date::from_ordinal(self.at.div_euclid(86_400) + 719_163).ok_or("a day")?;
        let within = self.at.rem_euclid(86_400);
        Ok(DateTime {
            date,
            hour: u8::try_from(within / 3600)?,
            minute: u8::try_from(within / 60 % 60)?,
            second: u8::try_from(within % 60)?,
            micro: 0,
            offset: Some(Offset(0, 0)),
        })
    }

    /// `f` in one write, as an import's save or undo has it; None for an account removed since
    fn write<T>(
        &self,
        by: Option<UserId>,
        f: impl FnOnce(&Write<'_>, &Call<'_>) -> Result<T, ActionError>,
    ) -> Made<Result<T, ActionError>> {
        let mut call = self.call(by.unwrap_or(EDITOR))?;
        if by.is_none() {
            call.by = By::Removed { ip: None };
        }
        let store = self.desk.store();
        let saved = store.write(|_| Ok::<_, ActionError>(()), |w| f(w, &call));
        Ok(saved.map(|saved| saved.value))
    }

    fn map(&self, owner: Option<ProfileId>, id: i64) -> Made<Option<labmaps::Row>> {
        read(&self.desk, |r| labmaps::get(r, owner, id))
    }

    fn target(&self, owner: Option<ProfileId>, id: i64) -> Made<Option<String>> {
        let row = self.map(owner, id)?.ok_or("no such match")?;
        let opened = row
            .target
            .map(|target| target.open(self.desk.store().keys()));
        Ok(opened
            .transpose()
            .map_err(|_| "a target that doesn't open")?)
    }

    fn rev(&self, p: ProfileId) -> Made<Option<i64>> {
        use store::rows::people::profiles;
        read(&self.desk, |r| profiles::records_rev(r, p))
    }

    /// The names the profile's labs are charted under
    fn charted(&self, p: ProfileId) -> Made<Vec<String>> {
        let mut call = self.call(EDITOR)?;
        call.by = By::Program(System::StartUp);
        let records = self.desk.records(&call, p)?.ok_or("records")?;
        let labs = records.records().labs.iter();
        Ok(labs.map(|series| series.name.to_string()).collect())
    }

    /// Every row of the tables of labs, as written
    fn rows(&self) -> Made<BTreeMap<(String, i64), String>> {
        let held = held::held(&self.desk)?;
        let mut out = BTreeMap::new();
        for table in TABLES {
            for row in held.tables.get(table).into_iter().flatten() {
                let id = number(object(row)?, "id").ok_or("an id")?;
                out.insert((table.to_owned(), id), written(row));
            }
        }
        Ok(out)
    }
}

const TABLES: [&str; 6] = [
    "labmaps",
    "labmap_changes",
    "same_results",
    "unit_choices",
    "csv_maps",
    "activity",
];

fn words<T>(done: Result<T, ActionError>) -> Made<(Kind, String)> {
    match done {
        Err(ActionError::Said(said)) => Ok((said.kind, said.words.into_owned())),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

fn denied<T>(done: Result<T, ActionError>) -> Made<Denied> {
    match done {
        Err(ActionError::Denied(denied)) => Ok(denied),
        Err(other) => Err(format!("{other:?}").into()),
        Ok(_) => Err("done".into()),
    }
}

/// A match as one made before this review was, of no import
fn a_match<'a>(
    id: Option<i64>,
    lookup: &'a str,
    source: &'a KeptSpaced,
    target: &'a String,
) -> labmaps::New<'a> {
    labmaps::New {
        id,
        lookup,
        importer: "csv",
        source,
        target: Some(target),
        created_by: None,
        created_name: "admin",
        created: AT,
        changed_by: None,
        changed_name: None,
        changed: None,
        import_id: None,
        used: None,
        checked: Some(AT),
    }
}

// ------------------------------------------------------------ as recorded

#[test]
fn lab_actions_as_recorded() -> Made<()> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/fixes");
    let ran = replay(&fixes::area(), &folder, Edition::Server, "labs-recorded")?;
    assert!(ran.asked > 80, "{ran:?}");
    Ok(())
}

// ------------------------------------------------------------ held to Python

fn refusal(error: ActionError) -> Made<Value> {
    let (status, words) = match error {
        ActionError::Denied(Denied::NoProfile) => (404, "No such profile.".into()),
        ActionError::Unreadable => (500, "unreadable".into()),
        ActionError::Said(Said { kind, words, .. }) => {
            let status = match kind {
                Kind::Wrong => 400,
                Kind::Gone => 404,
                Kind::Conflict => 409,
                other => return Err(format!("{other:?}").into()),
            };
            (status, words)
        }
        other => return Err(format!("{other:?}").into()),
    };
    Ok(Value::Array(vec![int(status), text(&words)]))
}

fn answer<T>(
    done: Result<Done<T>, ActionError>,
    of: impl FnOnce(T) -> Object,
) -> Result<Value, ActionError> {
    Ok(Value::Object(of(done?.value)))
}

fn ok<T>(_: T) -> Object {
    Object::from([("ok", Value::Bool(true))])
}

fn ids(of: &Object, key: &str) -> Vec<i64> {
    let ids = items(of.get(key)).iter().filter_map(|id| match id {
        Value::Int(Int::Small(id)) => Some(*id),
        _ => None,
    });
    ids.collect()
}

/// The matches a review's save keeps, worked out as its save does
fn matches(w: &World, x: &Object) -> Made<Vec<Match>> {
    let sent: Vec<(String, Option<String>)> = object(x.get("sent").ok_or("sent")?)?
        .iter()
        .map(|(key, to)| {
            let to = match to {
                Value::Str(to) => Some(to.clone()),
                _ => None,
            };
            (key.as_str().to_owned(), to)
        })
        .collect();
    let labs = x.get("labs").cloned().ok_or("labs")?;
    let data = Value::Object(Object::from([("labs", labs)]));
    let call = w.call(EDITOR)?;
    let ctx = w.desk.ctx(&call);
    let importer = word(x, "importer").ok_or("importer")?;
    Ok(match flag(x, "kept") {
        true => review::keep_review(&sent, &data, importer, P.0, &ctx),
        false => {
            let plan = x.get("plan").ok_or("plan")?;
            review::remember(plan, &sent, &data, importer, P.0, &ctx)
        }
    })
}

fn step(w: &World, x: &Object, loaded: &mut Option<Brought>) -> Made<Result<Value, ActionError>> {
    let d = &w.desk;
    let (c, admin) = (w.call(EDITOR)?, w.call(ADMIN)?);
    let id = number(x, "id").unwrap_or_default();
    let import = number(x, "import");
    let by = match x.get("by") {
        Some(Value::Null) => None,
        _ => Some(EDITOR),
    };
    let from = number(x, "from").map(ProfileId);
    let (target, name) = (word(x, "target"), word(x, "name").unwrap_or_default());
    let reference = word(x, "ref").unwrap_or_default();
    Ok(match word(x, "do").ok_or("do")? {
        "wait" => Ok(Value::Null),
        "add" => {
            let new = New {
                name,
                target,
                refile: flag(x, "move"),
            };
            answer(names::add(d, &c, P, &new), |done| fixes::matched(&done))
        }
        "change" | "keep" => {
            let to = Change {
                target,
                refile: flag(x, "move"),
                keep: flag(x, "keep"),
            };
            let done = names::change(d, &c, P, id, &to);
            answer(done, |done| fixes::matched(&done))
        }
        "remove" => answer(names::remove(d, &c, P, id), |change| {
            Object::from([("change", int(change))])
        }),
        "undo" => answer(names::undo(d, &c, P, id), ok),
        "every" => {
            let done = names::change_every(d, &admin, from, id, target, flag(x, "keep"));
            answer(done, |done| {
                let mut shown = done.shown;
                if let Some(change) = done.change {
                    shown.insert("change", int(change));
                }
                shown
            })
        }
        "every_remove" => answer(names::remove_every(d, &admin, from, id), |change| {
            let mut out = ok(());
            if let Some(change) = change {
                out.insert("change", int(change));
            }
            out
        }),
        "every_undo" => {
            let from = from.ok_or("from")?;
            answer(names::undo_every(d, &admin, from, id), ok)
        }
        "same" => answer(same::decide(d, &c, P, reference, flag(x, "same")), |id| {
            Object::from([("id", int(id))])
        }),
        "unsame" => answer(same::undo(d, &c, P, id), ok),
        "choose" => {
            let done = units::choose(d, &c, P, reference, fixes::chosen(x));
            answer(done, |done| fixes::made(done, x))
        }
        "unchoose" => answer(units::undo(d, &c, P, id), ok),
        "used" => w.write(by, |w, c| {
            names::used(w, c, P, &ids(x, "maps"))?;
            units::used(w, c, P, &ids(x, "units"))?;
            columns::used(w, c, P, &ids(x, "columns"))?;
            Ok(Value::Null)
        })?,
        "forget" => w.write(by, |w, _| {
            let import = import.unwrap_or_default();
            Ok(Value::Array(vec![
                whole(names::forget(w, P, import)?),
                whole(columns::forget(w, P, import)?),
                whole(units::forget(w, P, import)?),
            ]))
        })?,
        "gone" => w.write(by, |w, _| {
            imports::delete(w, P, import.unwrap_or_default())?;
            w.bump(P)?;
            Ok(Value::Null)
        })?,
        "review" => {
            let matches = matches(w, x)?;
            w.write(by, |w, c| {
                let kept = names::remember(w, c, P, &matches, import)?;
                Ok(whole(kept))
            })?
        }
        "unit" => {
            let choice = units::Choice {
                test: word(x, "test").unwrap_or_default(),
                code: word(x, "code"),
                unit: word(x, "unit").unwrap_or_default(),
                alias: word(x, "choice") == Some("alias"),
                to_unit: word(x, "to").unwrap_or_default(),
            };
            w.write(by, |w, c| {
                Ok(int(units::write(d, w, c, P, &choice, import)?))
            })?
        }
        "columns" => {
            let matched = columns::Matched {
                headers: x.get("headers").ok_or("headers")?,
                columns: x.get("columns").ok_or("columns")?,
                from: number(x, "from"),
            };
            w.write(by, |w, c| {
                let import = import.unwrap_or_default();
                Ok(int(columns::keep(d, w, c, P, &matched, import)?))
            })?
        }
        "load" => match Brought::read(x.get("data").ok_or("data")?) {
            Err(error) => Err(error),
            Ok(brought) => {
                let done = w.write(by, |w, c| {
                    let done = load_back(d, w, c, P, &brought)?;
                    Ok(Value::Array(vec![int(done.added), int(done.here)]))
                })?;
                *loaded = Some(brought);
                done
            }
        },
        "refile" => match loaded {
            None => Ok(Value::Null),
            Some(brought) => w.write(by, |w, c| {
                refile(d, w, c, P, brought)?;
                Ok(Value::Null)
            })?,
        },
        other => return Err(format!("{other}: no such step").into()),
    })
}

fn state(w: &World) -> Made<BTreeMap<(String, i64), String>> {
    let mut out = w.rows()?;
    let rev = w.rev(P)?.ok_or("a revision")?;
    let maps = read(&w.desk, |r| r.meta("labmaps_rev"))?;
    out.insert(("rev".to_owned(), 1), rev.to_string());
    let maps = maps.unwrap_or_else(|| "0".to_owned());
    out.insert(("maps_rev".to_owned(), 0), maps);
    Ok(out)
}

/// [`state`], without the targets of the matches `unread`, which can't be opened
fn state_but(w: &World, unread: &[i64]) -> Made<BTreeMap<(String, i64), String>> {
    for id in unread {
        put(w, "labmaps", *id, ("target", raw::Cell::Null))?;
    }
    let state = state(w)?;
    for id in unread {
        spoil(w, "labmaps", *id, "target")?;
    }
    Ok(state)
}

/// How many steps of a case are answered and change what 0.4.2's do, and the first that isn't or doesn't
fn case(line: &str) -> Made<(usize, Option<String>)> {
    let Value::Array(line) = json(line)? else {
        return Err("a case".into());
    };
    let (Some(given), said) = (line.first(), items(line.get(1))) else {
        return Err("a case".into());
    };
    let given = object(given)?;
    let edition = match flag(given, "phone") {
        true => Edition::Phone,
        false => Edition::Server,
    };
    let rows = object(given.get("rows").ok_or("rows")?)?;
    let mut w = world("labs-steps", edition, rows)?;
    let unread = ids(given, "unread");
    let mut before = state_but(&w, &unread)?;
    let mut loaded = None;
    for (n, (x, said)) in items(given.get("steps")).iter().zip(said).enumerate() {
        let x = object(x)?;
        w.at += 60 + 86_400 * number(x, "days").unwrap_or_default();
        let ours = match step(&w, x, &mut loaded)? {
            Ok(answer) => answer,
            Err(error) => refusal(error)?,
        };
        let now = state_but(&w, &unread)?;
        let keys: std::collections::BTreeSet<_> = before.keys().chain(now.keys()).collect();
        let changed = keys
            .into_iter()
            .filter(|key| before.get(*key) != now.get(*key))
            .map(|key| {
                let row = now.get(key).map_or("null", String::as_str);
                format!("[\"{}\",{},{row}]", key.0, key.1)
            });
        let changed = changed.collect::<Vec<_>>().join(",");
        let mut theirs = items(Some(said)).first().cloned().unwrap_or(Value::Null);
        if let Value::Object(answer) = &mut theirs {
            // the importer's own word, which the caller has
            answer.remove("label");
        }
        let expected = items(Some(said)).get(1).map(written).unwrap_or_default();
        if written(&ours) != written(&theirs) || format!("[{changed}]") != expected {
            let x = written(&Value::Object(x.clone()));
            let (ours, theirs) = (written(&ours), written(&theirs));
            return Ok((
                n,
                Some(format!(
                    "step {n} {x}\n  0.4.2 {theirs}\n  here  {ours}\n  0.4.2 {expected}\n  here  [{changed}]"
                )),
            ));
        }
        before = now;
    }
    Ok((items(given.get("steps")).len(), None))
}

#[test]
fn every_step_as_0_4_2_does_it() -> Made<()> {
    let (mut steps, mut wrong) = (0, Vec::new());
    for (n, line) in STEPS.lines().enumerate() {
        let (right, differs) = case(line).map_err(|error| format!("case {n}: {error}"))?;
        steps += right;
        wrong.extend(differs.map(|differs| format!("case {n} {differs}")));
    }
    println!("{steps} steps agreed");
    assert!(steps > 600, "{steps}");
    let shown = wrong.get(..6).unwrap_or(&wrong).join("\n");
    assert!(wrong.is_empty(), "{} differ:\n{shown}", wrong.len());
    Ok(())
}

// ------------------------------------------------------------ who may

#[test]
fn for_every_profile_only_an_admin() -> Made<()> {
    let labs = [
        (1, "ALT (SGPT)", "U/L", ""),
        (1, "ALT", "U/L", ""),
        (4, "ALT (SGPT)", "U/L", ""),
        (4, "ALT", "U/L", ""),
    ];
    let w = with_labs("labs-every", &labs)?;
    let d = &w.desk;
    let (editor, admin) = (w.call(EDITOR)?, w.call(ADMIN)?);
    let id = w.write(Some(ADMIN), |w, c| {
        let pepper = d.ctx(c).pepper;
        let lookup = records::keys::marks::lab_map(pepper, "csv", "ALT (SGPT)", "U/L", "", None);
        let source = json(r#"{"name": "ALT (SGPT)", "unit": "U/L", "loinc": ""}"#);
        let source = KeptSpaced(source.unwrap_or(Value::Null));
        let target = "ALT".to_owned();
        let new = a_match(None, &lookup, &source, &target);
        Ok(labmaps::insert(w, None, &new)?)
    })??;
    let refused = [
        denied(names::change_every(d, &editor, None, id, None, false))?,
        denied(names::remove_every(d, &editor, Some(P), id))?,
        denied(names::undo_every(d, &editor, P, 1))?,
    ];
    assert_eq!(refused, [Denied::NotAdmin; 3]);
    // an admin who isn't a member of it makes none from a profile's page
    let from = denied(names::change_every(d, &admin, Some(OTHER), id, None, false))?;
    assert_eq!(from, Denied::NoProfile);
    assert_eq!(w.target(None, id)?.as_deref(), Some("ALT"));
    // the editor's own way doesn't reach it
    let to = Change {
        target: None,
        refile: false,
        keep: false,
    };
    let (kind, _) = words(names::change(d, &editor, P, id, &to))?;
    assert_eq!(kind, Kind::Gone);

    // what is kept of every profile's records goes with the change, though no revision of the other's moves
    let (joined, apart) = (["ALT", "ALT"], ["ALT (SGPT)", "ALT"]);
    assert_eq!(w.charted(P)?, joined);
    assert_eq!(w.charted(OTHER)?, joined);
    let rev = w.rev(OTHER)?;
    let done = names::change_every(d, &admin, Some(P), id, None, false)?.value;
    assert_eq!(w.charted(OTHER)?, apart);
    let change = done.change.ok_or("a change")?;
    let heard = |w: &World| w.heard.0.lock().map_or(0, |heard| heard.len());
    let before = heard(&w);
    names::undo_every(d, &admin, P, change)?;
    assert_eq!(w.charted(OTHER)?, joined);
    assert_eq!(w.charted(P)?, joined);
    assert_eq!(w.rev(OTHER)?, rev);
    // the profile it was made from has another revision, and is told of it
    assert_eq!(heard(&w), before + 1);
    let last = w.heard.0.lock().map_or(None, |heard| heard.last().cloned());
    assert!(
        matches!(last, Some(Heard::RecordsChanged(P, _))),
        "{last:?}"
    );
    names::remove_every(d, &admin, None, id)?;
    assert!(w.map(None, id)?.is_none());
    Ok(())
}

#[test]
fn a_viewer_and_a_stranger_change_nothing() -> Made<()> {
    let w = with_labs("labs-roles", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let stranger = user(d, "stranger", false)?;
    let before = w.rows()?;
    for (by, why) in [
        (ADMIN, Denied::NeedsRole(Role::Editor)),
        (stranger, Denied::NoProfile),
    ] {
        let c = w.call(by)?;
        let new = New {
            name: "Glucose",
            target: None,
            refile: true,
        };
        let to = Change {
            target: None,
            refile: true,
            keep: false,
        };
        let refused = [
            denied(names::add(d, &c, P, &new))?,
            denied(names::change(d, &c, P, 1, &to))?,
            denied(names::remove(d, &c, P, 1))?,
            denied(names::undo(d, &c, P, 1))?,
            denied(same::decide(d, &c, P, "", true))?,
            denied(same::undo(d, &c, P, 1))?,
            denied(units::choose(d, &c, P, "", units::Chosen::Apart))?,
            denied(units::undo(d, &c, P, 1))?,
        ];
        assert_eq!(refused, [why; 8]);
    }
    assert_eq!(w.rows()?, before);
    Ok(())
}

/// A role taken between an act's first look and its write refuses it
#[test]
fn the_role_is_asked_again_where_it_is_written() -> Made<()> {
    let w = with_labs("labs-again", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let looks = std::cell::Cell::new(0);
    let ends = |_: &Read<'_>| {
        looks.set(looks.get() + 1);
        match looks.get() {
            1 => Ok(()),
            _ => Err(Denied::SignedOut.into()),
        }
    };
    let (mut editor, mut admin) = (w.call(EDITOR)?, w.call(ADMIN)?);
    (editor.still, admin.still) = (&ends, &ends);
    let new = New {
        name: "Glucose",
        target: None,
        refile: true,
    };
    assert_eq!(denied(names::add(d, &editor, P, &new))?, Denied::SignedOut);
    assert_eq!(looks.get(), 2);
    looks.set(0);
    let every = names::change_every(d, &admin, None, 1, None, false);
    assert_eq!(denied(every)?, Denied::NotAdmin);
    assert_eq!(looks.get(), 2);

    // an admin taken out of the profile whose page it is made from, once they were let in
    looks.set(0);
    let leaves = |_: &Read<'_>| {
        looks.set(looks.get() + 1);
        if looks.get() == 2 {
            let of = |column: &str, id| (column.to_owned(), raw::Cell::Int(id));
            let gone = raw::Change::Delete {
                table: "memberships".to_owned(),
                key: vec![of("user_id", ADMIN.0), of("profile_id", P.0)],
            };
            raw::change(d.store(), &[gone])?;
        }
        Ok(())
    };
    admin.still = &leaves;
    let every = names::change_every(d, &admin, Some(P), 1, None, false);
    assert_eq!(denied(every)?, Denied::NoProfile);
    assert!(looks.get() > 2);
    Ok(())
}

/// An editor made a viewer between an act's first look and its write changes nothing
#[test]
fn a_viewer_by_now_is_refused_where_it_is_written() -> Made<()> {
    let w = with_labs("labs-viewer-now", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let looks = std::cell::Cell::new(0);
    let demoted = |r: &Read<'_>| {
        looks.set(looks.get() + 1);
        if looks.get() == 1 {
            // the first look reads the rows as they are here
            r.meta("labmaps_rev")?;
            let of = |column: &str, id| (column.to_owned(), raw::Cell::Int(id));
            let role = raw::Cell::Text("viewer".to_owned());
            let viewer = raw::Change::Update {
                table: "memberships".to_owned(),
                key: vec![of("user_id", EDITOR.0), of("profile_id", P.0)],
                cells: vec![("role".to_owned(), role)],
            };
            raw::change(d.store(), &[viewer])?;
        }
        Ok(())
    };
    let mut editor = w.call(EDITOR)?;
    editor.still = &demoted;
    let new = New {
        name: "Glucose",
        target: None,
        refile: true,
    };
    let refused = denied(names::add(d, &editor, P, &new))?;
    assert_eq!(refused, Denied::NeedsRole(Role::Editor));
    assert_eq!(looks.get(), 2);
    assert!(w.map(Some(P), 1)?.is_none());
    Ok(())
}

#[test]
fn another_profile_s_match_is_none() -> Made<()> {
    let w = with_labs("labs-another", &[(1, "Glucose", "mg/dL", "")])?;
    let (d, c) = (&w.desk, w.call(EDITOR)?);
    let id = w.write(None, |w, c| {
        let m = matched(d, c, OTHER, "Made secret", Some("Glucose"), false);
        names::remember(w, c, OTHER, &[m], Some(4))?;
        Ok(store::rows::labs::find(
            w,
            Hashed::Labmaps,
            Some(OTHER),
            &matched(d, c, OTHER, "Made secret", None, false).lookup,
        )?)
    })??;
    let id = id.ok_or("a match")?;
    let to = Change {
        target: None,
        refile: false,
        keep: true,
    };
    let (there, none) = (
        names::change(d, &c, P, id, &to),
        names::change(d, &c, P, 999, &to),
    );
    assert_eq!(words(there)?, words(none)?);
    let (there, none) = (names::remove(d, &c, P, id), names::remove(d, &c, P, 999));
    assert_eq!(words(there)?, words(none)?);
    assert!(lines(d, Some(P))?.is_empty());
    assert!(w.map(Some(OTHER), id)?.is_some());
    Ok(())
}

// ------------------------------------------------------------ an import's review

/// A match as a review makes it
fn matched(
    d: &Desk,
    c: &Call<'_>,
    p: ProfileId,
    name: &str,
    target: Option<&str>,
    replaces_unchecked: bool,
) -> Match {
    let pepper = d.ctx(c).pepper;
    Match {
        lookup: records::keys::marks::lab_map(pepper, "csv", name, "mg/dL", "", Some(p.0)),
        importer: "csv".to_owned(),
        name: name.to_owned(),
        unit: "mg/dL".to_owned(),
        loinc: String::new(),
        target: target.map(str::to_owned),
        replaces_unchecked,
    }
}

fn choice<'a>(test: &'a str, code: Option<&'a str>, alias: bool) -> units::Choice<'a> {
    units::Choice {
        test,
        code,
        unit: "arb'U/mL",
        alias,
        to_unit: "mg/dL",
    }
}

fn a_layout(w: &World, import: i64, headers: &str, by_hand: &str) -> Made<i64> {
    let (headers, chosen) = (json(headers)?, json(by_hand)?);
    let matched = columns::Matched {
        headers: &headers,
        columns: &chosen,
        from: None,
    };
    let kept = w.write(Some(EDITOR), |w_, c| {
        columns::keep(&w.desk, w_, c, P, &matched, import)
    })?;
    Ok(kept?)
}

#[test]
fn undone_with_its_import_unless_used_since() -> Made<()> {
    let w = with_labs("labs-undone", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let layout = r#"["Date", "Test", "Result"]"#;
    let fields = r#"{"0": "date", "1": "test", "2": "value"}"#;
    // what import 1's review made of each: one to go, one used since, and one changed since
    let (maps, chosen) = w.write(Some(EDITOR), |w, c| {
        let all = ["Made one", "Made two", "Made three"];
        let all = all.map(|name| matched(d, c, P, name, None, false));
        assert_eq!(names::remember(w, c, P, &all, Some(1))?, 3);
        let other = matched(d, c, P, "Made four", None, false);
        assert_eq!(names::remember(w, c, P, &[other], Some(2))?, 1);
        names::used(w, c, P, &[2])?;
        let first = units::write(d, w, c, P, &choice("Made one", None, false), Some(1))?;
        let second = units::write(d, w, c, P, &choice("Made two", None, false), Some(1))?;
        units::used(w, c, P, &[second])?;
        Ok((vec![1, 2, 3, 4], [first, second]))
    })??;
    let to = Change {
        target: Some("Glucose"),
        refile: false,
        keep: false,
    };
    names::change(d, &w.call(EDITOR)?, P, 3, &to)?;
    // one for every profile is not the import's, whatever it notes
    let source = KeptSpaced(json(
        r#"{"name": "Made one", "unit": "mg/dL", "loinc": ""}"#,
    )?);
    let target = "Glucose".to_owned();
    let every = write(d, |w| {
        let new = labmaps::New {
            import_id: Some(1),
            ..a_match(None, "made for every profile", &source, &target)
        };
        labmaps::insert(w, None, &new)
    })?;
    let first = a_layout(&w, 1, layout, fields)?;
    let second = a_layout(&w, 1, r#"["When", "What", "How much"]"#, fields)?;
    w.write(Some(EDITOR), |w, c| columns::used(w, c, P, &[second]))??;

    let gone = w.write(Some(EDITOR), |w, _| {
        Ok((
            names::forget(w, P, 1)?,
            units::forget(w, P, 1)?,
            columns::forget(w, P, 1)?,
        ))
    })??;
    assert_eq!(gone, (1, 1, 1));
    assert!(w.map(None, every)?.is_some());
    let left: Vec<bool> = maps
        .iter()
        .map(|id| Ok(w.map(Some(P), *id)?.is_some()))
        .collect::<Made<_>>()?;
    assert_eq!(left, [false, true, true, true]);
    read(d, |r| {
        assert!(unit_choices::get(r, P, chosen[0])?.is_none());
        assert!(unit_choices::get(r, P, chosen[1])?.is_some());
        assert!(csv_maps::get(r, P, first)?.is_none());
        assert!(csv_maps::get(r, P, second)?.is_some());
        Ok(())
    })
}

/// A first pull whose results are all here saves no import, and its review's matches are kept
#[test]
fn a_review_that_saved_no_import_keeps_its_matches() -> Made<()> {
    let w = with_labs("labs-nothing-saved", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let keep = |target: Option<&str>, import: Option<i64>| {
        w.write(Some(EDITOR), |w, c| {
            let one = matched(d, c, P, "Made one", target, true);
            names::remember(w, c, P, &[one], import)
        })
    };
    assert_eq!(keep(Some("Glucose"), None)??, 1);
    let row = w.map(Some(P), 1)?.ok_or("the match")?;
    assert_eq!((row.import_id, row.checked), (None, Some(AT)));
    // and one still to check that it takes the place of is of no import either
    write(d, |w| {
        let changes = [
            labmaps::Change::ImportId(Some(1)),
            labmaps::Change::Checked(None),
        ];
        labmaps::update(w, Some(P), 1, &changes)
    })?;
    assert_eq!(keep(None, None)??, 1);
    let row = w.map(Some(P), 1)?.ok_or("the match")?;
    assert_eq!((row.import_id, row.checked), (None, Some(AT)));
    let gone = w.write(Some(EDITOR), |w, _| names::forget(w, P, 1))??;
    assert_eq!(gone, 0);
    Ok(())
}

#[test]
fn forget_profile_leaves_what_others_use() -> Made<()> {
    let w = with_labs("labs-forgotten", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let counted = || read(d, |r| r.meta("labmaps_rev"));
    w.write(Some(EDITOR), |w, c| {
        let mine = ["Made one", "Made two"].map(|name| matched(d, c, P, name, None, false));
        names::remember(w, c, P, &mine, Some(1))?;
        let theirs = matched(d, c, OTHER, "Made one", None, false);
        names::remember(w, c, OTHER, &[theirs], Some(4))?;
        // one this profile's import made, which an admin has for every profile
        let source = json(r#"{"name": "Made one", "unit": "mg/dL", "loinc": ""}"#);
        let source = KeptSpaced(source.unwrap_or(Value::Null));
        let target = "Glucose".to_owned();
        let new = labmaps::New {
            changed: Some(AT),
            import_id: Some(1),
            ..a_match(None, "made for every profile", &source, &target)
        };
        labmaps::insert(w, None, &new)?;
        Ok(())
    })??;
    let before = counted()?;
    let gone = w.write(Some(EDITOR), |w, _| names::forget_profile(w, P))??;
    assert_eq!(gone, 2);
    let of = |p| read(d, |r| Ok(labmaps::of_profile(r, p)?.count()));
    assert_eq!((of(Some(P))?, of(Some(OTHER))?, of(None)?), (0, 1, 1));
    // a review that waits is planned again, and only where something went
    let after = counted()?;
    assert_ne!(before, after);
    let none = w.write(Some(EDITOR), |w, _| names::forget_profile(w, P))??;
    assert_eq!((none, counted()?), (0, after));
    Ok(())
}

#[test]
fn a_confirm_replaces_a_match_still_to_check() -> Made<()> {
    let w = with_labs("labs-to-check", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let old = |name: &str, checked: Option<i64>| {
        let c = w.call(EDITOR)?;
        let m = matched(d, &c, P, name, None, false);
        let source = json(&format!(
            r#"{{"name": "{name}", "unit": "mg/dL", "loinc": ""}}"#
        ))?;
        write(d, |w| {
            let (source, target) = (KeptSpaced(source), "Glucose".to_owned());
            let new = labmaps::New {
                created: 5,
                import_id: Some(1),
                used: Some(6),
                checked,
                ..a_match(None, &m.lookup, &source, &target)
            };
            labmaps::insert(w, Some(P), &new)
        })
    };
    let (to_check, checked) = (old("Made B6", None)?, old("Made B7", Some(7))?);
    let confirm = |replaces: bool| {
        w.write(Some(EDITOR), |w, c| {
            let all = ["Made B6", "Made B7"];
            let all = all.map(|name| matched(d, c, P, name, Some("Made"), replaces));
            names::remember(w, c, P, &all, Some(2))
        })
    };
    // one remembered meanwhile wins, unless the review said it was to check
    assert_eq!(confirm(false)??, 0);
    assert_eq!(w.target(Some(P), to_check)?.as_deref(), Some("Glucose"));
    assert_eq!(confirm(true)??, 1);
    assert_eq!(w.target(Some(P), to_check)?.as_deref(), Some("Made"));
    assert_eq!(w.target(Some(P), checked)?.as_deref(), Some("Glucose"));
    // it is this review's from now on: checked, and unused since
    let row = w.map(Some(P), to_check)?.ok_or("the match")?;
    assert_eq!(
        (row.import_id, row.used, row.checked),
        (Some(2), None, Some(AT))
    );
    assert_eq!((row.created, &*row.created_name), (AT, "editor"));
    assert_eq!(confirm(true)??, 0);
    Ok(())
}

// ------------------------------------------------------------ the same result

#[test]
fn a_pair_in_either_order_is_one() -> Made<()> {
    let w = with_labs("labs-pair", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let say = |keys: (&str, &str), same: bool| {
        w.write(Some(EDITOR), |w, c| {
            same::decide_in(d, w, c, P, keys, same, Vec::new())
        })
    };
    let first = say(("b", "a"), true)??;
    let second = say(("a", "b"), false)??;
    assert_ne!(first, second);
    let rows = read(d, |r| {
        same_results::of_profile(r, P)?.collect::<Result<Vec<_>, _>>()
    })?;
    let [row] = rows.as_slice() else {
        return Err(format!("{} answers", rows.len()).into());
    };
    assert_eq!((row.id, row.same), (second, 0));
    // an export's answer on the pair, the other way round, is the one that is here
    let data = json(
        r#"{"corrections": {"same": [{"a": "b", "b": "a", "same": true}, {"a": "b", "b": "c", "same": true}]}}"#,
    )?;
    let brought = Brought::read(&data)?;
    assert_eq!(brought.count(), 2);
    let done = w.write(None, |w, c| load_back(d, w, c, P, &brought))??;
    assert_eq!((done.added, done.here), (1, 1));
    // a result is not said to be itself
    assert_eq!(words(say(("a", "a"), true)?)?.0, Kind::Failed);
    Ok(())
}

/// On a phone the first side that is one names the answer that is taken back; on a server the first is to be one
#[test]
fn a_phone_reads_past_a_side_that_is_none() -> Made<()> {
    for (edition, title) in [(Edition::Phone, r#""Made""#), (Edition::Server, "null")] {
        let w = with_labs_of("labs-sides", edition, &[(1, "Glucose", "mg/dL", "")], &[])?;
        let d = &w.desk;
        let sides = vec![int(5), json(r#"{"name": "Made"}"#)?];
        let id = w.write(Some(EDITOR), |w, c| {
            same::decide_in(d, w, c, P, ("a", "b"), true, sides)
        })??;
        same::undo(d, &w.call(EDITOR)?, P, id)?;
        let held = held::held(d)?;
        let line = held.tables.get("activity").and_then(|rows| rows.last());
        let detail = object(line.ok_or("a line")?)?.get("detail").map(written);
        let said = format!(r#"{{"action":"same","title":{title},"undone":true}}"#);
        assert_eq!(detail, Some(said));
    }
    Ok(())
}

// ------------------------------------------------------------ units

#[test]
fn a_unit_choice_read_by_name_and_code() -> Made<()> {
    let code = "1111-1";
    let labs = [
        (1, "Madeglobin", "mg/dL", code),
        (2, "Madeglobin", "arb'U/mL", code),
        (1, "Otherglobin", "mg/dL", ""),
        (2, "Otherglobin", "arb'U/mL", ""),
    ];
    let w = with_labs("labs-unit-choice", &labs)?;
    let d = &w.desk;
    let both = ["Madeglobin (arb'U/mL)", "Otherglobin (arb'U/mL)"];
    let asked = || -> Made<Vec<String>> {
        let charted = w.charted(P)?;
        Ok(charted
            .into_iter()
            .filter(|name| name.contains('('))
            .collect())
    };
    let say = |choice: units::Choice<'_>| {
        w.write(Some(EDITOR), |w, c| {
            let id = units::write(d, w, c, P, &choice, None)?;
            w.bump(P)?;
            Ok(id)
        })
    };
    assert_eq!(asked()?, both);
    // by its name alone it isn't the one with a code, and by another's name it is none
    say(choice("Madeglobin", None, true))??;
    say(choice("Otherglobin", Some(code), true))??;
    assert_eq!(asked()?, [both[1]]);
    say(choice("OTHERGLOBIN ", None, true))??;
    assert!(asked()?.is_empty());
    Ok(())
}

/// Waiting for you lists 500, each test and unit once however the unit is written, by name
#[test]
fn a_unit_past_those_listed_is_not_waiting() -> Made<()> {
    for count in [500_u32, 501] {
        let names: Vec<String> = (1..=count).map(|n| format!("Made {n:03}")).collect();
        let mut labs: Vec<(i64, &str, &str, &str)> = Vec::new();
        // the last by name come first in the records
        for name in names.iter().rev() {
            labs.push((1, name, "mg/dL", ""));
            labs.push((2, name, "arb'U/mL", ""));
        }
        labs.push((3, "Made 001", "ARB'U/ML", ""));
        let w = with_labs("labs-listed", &labs)?;
        let (d, c) = (&w.desk, w.call(EDITOR)?);
        let last = names.last().ok_or("a name")?;
        let named = format!("name:{}", name_norm(last));
        let parts = [named.as_str(), "arb'u/ml", last].map(source::Field::Text);
        let reference = look(d.ctx(&c).pepper, "unit", &parts);
        let done = units::choose(d, &c, P, &reference, units::Chosen::Apart);
        if count == 500 {
            done?;
        } else {
            assert_eq!(words(done)?.0, Kind::Conflict);
        }
    }
    Ok(())
}

/// A test charted by its code under two names has one choice for a unit, and two without
#[test]
fn a_choice_by_code_is_for_every_name_of_it() -> Made<()> {
    let w = with_labs("labs-by-code", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let (one, two, three, four) = w.write(Some(EDITOR), |w, c| {
        Ok((
            units::write(d, w, c, P, &choice("Made", Some("1111-1"), false), None)?,
            units::write(d, w, c, P, &choice("Another", Some(" 1111-1 "), true), None)?,
            units::write(d, w, c, P, &choice("Made", None, false), None)?,
            units::write(d, w, c, P, &choice("Another", Some("  "), false), None)?,
        ))
    })??;
    assert_eq!(one, two);
    assert!(one != three && three != four && one != four);
    Ok(())
}

#[test]
fn a_unit_choice_is_changed_in_place() -> Made<()> {
    let mut w = with_labs("labs-unit-again", &[(1, "Glucose", "mg/dL", "")])?;
    let say = |w: &World, alias: bool, import: i64| -> Made<i64> {
        let id = w.write(Some(EDITOR), |w_, c| {
            let id = units::write(
                &w.desk,
                w_,
                c,
                P,
                &choice("Made", None, alias),
                Some(import),
            )?;
            units::used(w_, c, P, &[id])?;
            Ok(id)
        })??;
        Ok(id)
    };
    let first = say(&w, false, 1)?;
    w.at += 60;
    // made again by another import's review: it is that one's, and used by none since
    let again = w.write(Some(EDITOR), |w_, c| {
        units::write(&w.desk, w_, c, P, &choice("made", None, true), Some(2))
    })??;
    assert_eq!(again, first);
    let row = read(&w.desk, |r| unit_choices::get(r, P, first))?.ok_or("the choice")?;
    assert_eq!((row.import_id, row.used), (Some(2), 0));
    assert_eq!((row.created, row.changed), (AT, Some(AT + 60)));
    assert_eq!((row.created_by, row.changed_by), (Some(2), Some(2)));
    let value = row
        .value
        .open(w.desk.store().keys())
        .map_err(|_| "a value")?;
    assert_eq!(
        written(&value.0),
        r#"{"test":"made","unit":"arb'U/mL","loinc":null,"choice":"alias","to_unit":"mg/dL","by":"editor"}"#
    );
    Ok(())
}

// ------------------------------------------------------------ columns

/// `count` header names, and columns for the first three
fn a_wide_row(count: usize) -> Value {
    let headers = (0..count).map(|n| text(&format!("Column {n}")));
    Value::Array(headers.collect())
}

#[test]
fn five_hundred_columns_and_one_more() -> Made<()> {
    let w = with_labs("labs-wide", &[(1, "Glucose", "mg/dL", "")])?;
    let d = &w.desk;
    let fields = json(r#"{"0": "date", "1": "test", "499": "value"}"#)?;
    let many = "it has more than 500 columns";
    for (count, refused) in [(500, None), (501, Some(many))] {
        let headers = a_wide_row(count);
        let matched = columns::Matched {
            headers: &headers,
            columns: &fields,
            from: None,
        };
        let kept = w.write(Some(EDITOR), |w, c| {
            columns::remember(d, w, c, P, &matched, None)
        })?;
        let entry = Object::from([("headers", headers.clone()), ("columns", fields.clone())]);
        let list = Value::Array(vec![Value::Object(entry)]);
        let part = Value::Object(Object::from([("columns", list)]));
        let data = Value::Object(Object::from([("corrections", part)]));
        let brought = Brought::read(&data);
        match refused {
            None => {
                let id = kept?;
                let row = read(d, |r| csv_maps::get(r, P, id))?;
                assert!(row.is_some());
                assert_eq!(brought?.count(), 1);
            }
            Some(why) => {
                assert_eq!(words(kept)?, (Kind::Wrong, why.to_owned()));
                let words = words(brought)?;
                let all =
                    format!("The export's spreadsheet column match 1 can't be loaded: {why}.");
                assert_eq!(words, (Kind::Wrong, all));
            }
        }
    }
    let rows = read(d, |r| Ok(csv_maps::of_profile(r, P)?.count()))?;
    assert_eq!(rows, 1);
    Ok(())
}

#[test]
fn what_an_export_holds_of_labs_is_loaded_once() -> Made<()> {
    let w = with_labs("labs-loaded-once", &[])?;
    let d = &w.desk;
    let data = json(
        r#"{"corrections": {
            "labmaps": [{"importer": "csv", "name": "Made sugar", "unit": "mg/dL", "target": "Glucose"}],
            "refiled": [{"key": null, "name": "Made sugar", "unit": "mg/dL", "as": "Glucose"}],
            "same": [{"a": "a", "b": "b", "same": true}, {"a": "b", "b": "a", "same": false}],
            "columns": [{"headers": ["a", "b", "c"], "columns": {"0": "date", "1": "test", "2": "value"}}],
            "units": [{"test": "Made", "unit": "mg/dL", "choice": "apart", "to_unit": "mmol/L"}]}}"#,
    )?;
    let brought = Brought::read(&data)?;
    assert_eq!(brought.count(), 6);
    for counted in [(4, 1), (0, 5)] {
        let done = w.write(None, |w, c| load_back(d, w, c, P, &brought))??;
        assert_eq!((done.added, done.here), counted);
    }
    Ok(())
}

#[test]
fn a_column_match_is_changed_in_place() -> Made<()> {
    let mut w = with_labs("labs-columns-again", &[(1, "Glucose", "mg/dL", "")])?;
    let first = a_layout(
        &w,
        1,
        r#"["Date", "Test", "Result"]"#,
        r#"{"0": "date", "1": "test", "2": "value"}"#,
    )?;
    w.write(Some(EDITOR), |w, c| columns::used(w, c, P, &[first]))??;
    w.at += 60;
    // the names evened out are one header row
    let again = a_layout(
        &w,
        2,
        r#"["date ", "TEST", "Result"]"#,
        r#"{"2": "test", "1": "value", "0": "date"}"#,
    )?;
    assert_eq!(again, first);
    let c = w.call(EDITOR)?;
    let found = w.desk.see(&c, P, Role::Editor, |r| {
        columns::find(&w.desk, r, &c, P, &["Date", "Test", "RESULT"])
    })?;
    let found = found.ok_or("the columns")?;
    assert_eq!((found.saved.id, found.created), (first, AT + 60));
    assert_eq!(found.saved.headers, ["date ", "TEST", "Result"]);
    let at = [
        (Field::Date, Column::At(0)),
        (Field::Value, Column::At(1)),
        (Field::Test, Column::At(2)),
    ];
    assert!(found.saved.columns == at);
    let row = read(&w.desk, |r| csv_maps::get(r, P, first))?.ok_or("the row")?;
    assert_eq!((row.import_id, row.used), (Some(2), 0));
    Ok(())
}

/// What a spreadsheet of that header row is read with
fn read_with(w: &World, headers: &[&str]) -> Made<Option<i64>> {
    let headers: Vec<String> = headers.iter().map(|name| (*name).to_owned()).collect();
    let sniffed = Sniffed {
        files: vec![("more.csv".into(), 0)],
        headers: headers.clone(),
        lookup_headers: headers,
        samples: Vec::new(),
        guesses: Vec::new(),
    };
    let c = w.call(EDITOR)?;
    let all = w.desk.see(&c, P, Role::Editor, |r| columns::all(r, P))?;
    let all: Vec<SavedLayout> = all.into_iter().map(|layout| layout.saved).collect();
    let found = match_layouts(&[("more.csv".into(), sniffed)], &all);
    let found = found.map_err(|_| "too many header rows")?;
    Ok(found.values().next().copied())
}

#[test]
fn a_second_spreadsheet_is_read_by_remembered_columns() -> Made<()> {
    let w = with_labs("labs-second", &[(1, "Glucose", "mg/dL", "")])?;
    let names = ["When taken", "Analyte", "Measured"];
    let fields = r#"{"0": "date", "1": "test", "2": "value"}"#;
    assert_eq!(read_with(&w, &names)?, None);
    let headers = r#"["When taken", "Analyte", "Measured"]"#;
    let first = a_layout(&w, 1, headers, fields)?;
    assert_eq!(read_with(&w, &names)?, Some(first));
    // only where its row is exactly the one kept
    assert_eq!(read_with(&w, &["When taken", "analyte", "Measured"])?, None);

    // matched again, as they were: the layout is used, and stays when the first import is undone
    let (headers, same) = (json(headers)?, json(fields)?);
    let other = json(r#"{"0": "date", "2": "test", "1": "value"}"#)?;
    let keep = |chosen: &Value, import: i64| {
        let matched = columns::Matched {
            headers: &headers,
            columns: chosen,
            from: Some(first),
        };
        w.write(Some(EDITOR), |w_, c| {
            columns::keep(&w.desk, w_, c, P, &matched, import)
        })
    };
    assert_eq!(keep(&same, 2)??, first);
    let of = |import| w.write(Some(EDITOR), |w, _| columns::forget(w, P, import));
    assert_eq!((of(1)??, of(2)??), (0, 0));
    // changed, they are the second's own, which takes them away with it
    assert_eq!(keep(&other, 2)??, first);
    assert_eq!((of(1)??, of(2)??), (0, 1));
    assert_eq!(read_with(&w, &names)?, None);
    Ok(())
}

/// A match put back takes a number of its own where another has its number by now
#[test]
fn a_match_is_put_back_beside_one_of_its_number() -> Made<()> {
    let w = with_labs("labs-number", &[(1, "Glucose", "mg/dL", "")])?;
    let (d, c) = (&w.desk, w.call(EDITOR)?);
    let change = w.write(None, |w, c| {
        let one = matched(d, c, P, "Made one", Some("Glucose"), false);
        names::remember(w, c, P, &[one], Some(1))
    })?;
    assert_eq!(change?, 1);
    let change = names::remove(d, &c, P, 1)?.value;
    let source = json(r#"{"name": "Made two", "unit": "", "loinc": ""}"#)?;
    let (lookup, target) = ("another", "Glucose".to_owned());
    write(d, |w| {
        labmaps::insert(
            w,
            Some(P),
            &a_match(Some(1), lookup, &KeptSpaced(source), &target),
        )
    })?;
    names::undo(d, &c, P, change)?;
    let row = w.map(Some(P), 1)?.ok_or("the other")?;
    assert_eq!(row.lookup, lookup);
    let back = w.map(Some(P), 2)?.ok_or("the match put back")?;
    assert_eq!((back.import_id, back.created), (Some(1), AT));
    Ok(())
}

/// A series whose import isn't the profile's is no lab of it
#[test]
fn a_series_of_no_import_here_is_not_filed() -> Made<()> {
    let w = with_labs(
        "labs-no-import",
        &[(1, "Glucose", "mg/dL", ""), (2, "Made", "", "")],
    )?;
    let change = raw::Change::Update {
        table: "series".to_owned(),
        key: vec![("id".to_owned(), raw::Cell::Int(2))],
        cells: vec![("import_id".to_owned(), raw::Cell::Int(4))],
    };
    raw::change(w.desk.store(), &[change])?;
    let new = New {
        name: "Made",
        target: None,
        refile: true,
    };
    let (kind, _) = words(names::add(&w.desk, &w.call(EDITOR)?, P, &new))?;
    assert_eq!(kind, Kind::Gone);
    Ok(())
}

// ------------------------------------------------------------ what can't be read

/// Puts a text that doesn't open in a sealed column
fn put(w: &World, table: &str, id: i64, (column, cell): (&str, raw::Cell)) -> Made<()> {
    let change = raw::Change::Update {
        table: table.to_owned(),
        key: vec![("id".to_owned(), raw::Cell::Int(id))],
        cells: vec![(column.to_owned(), cell)],
    };
    Ok(raw::change(w.desk.store(), &[change])?)
}

fn spoil(w: &World, table: &str, id: i64, column: &str) -> Made<()> {
    let cell = raw::Cell::Text("enc:1:AAAA".to_owned());
    put(w, table, id, (column, cell))
}

fn unreadable<T>(done: Result<T, ActionError>) -> bool {
    matches!(done, Err(ActionError::Unreadable))
}

#[test]
fn what_can_t_be_read_is_not_written_over() -> Made<()> {
    let labs = [
        (1, "Glucose", "mg/dL", ""),
        (2, "Made sugar", "mg/dL", ""),
        (2, "Made third", "mg/dL", ""),
    ];
    let to = Change {
        target: Some("Glucose"),
        refile: true,
        keep: false,
    };
    let add = New {
        name: "Made sugar",
        target: Some("Glucose"),
        refile: true,
    };
    let third = New {
        name: "Made third",
        ..add
    };
    // a match, by what it is for and where it goes
    for column in ["source", "target"] {
        let w = with_labs("labs-unread-match", &labs)?;
        let (d, c) = (&w.desk, w.call(EDITOR)?);
        names::add(d, &c, P, &add)?;
        spoil(&w, "labmaps", 1, column)?;
        let held = raw::read(d.store())?;
        assert!(unreadable(names::change(d, &c, P, 1, &to)), "{column}");
        assert!(unreadable(names::remove(d, &c, P, 1)), "{column}");
        assert!(unreadable(names::undo(d, &c, P, 1)), "{column}");
        // both labs are charted under the one now
        let both = New {
            name: "Glucose",
            target: Some("Made third"),
            refile: true,
        };
        assert!(unreadable(names::add(d, &c, P, &both)), "{column}");
        assert!(held == raw::read(d.store())?, "{column}");
    }
    // a change that filed a series anew: where that is now can't be told
    let w = with_labs("labs-unread-change", &labs)?;
    let (d, c) = (&w.desk, w.call(EDITOR)?);
    names::add(d, &c, P, &add)?;
    spoil(&w, "labmap_changes", 1, "value")?;
    assert!(unreadable(names::add(d, &c, P, &third)));
    assert!(unreadable(names::undo(d, &c, P, 1)));
    let data = r#"{"corrections": {"refiled": [{"key": null, "name": "Made sugar", "unit": "mg/dL", "as": "Made third"}]}}"#;
    let brought = Brought::read(&json(data)?)?;
    assert!(unreadable(
        w.write(None, |w, c| { load_back(d, w, c, P, &brought) })?
    ));
    let rows = read(d, |r| Ok(labmap_changes::of_profile(r, P)?.count()))?;
    assert_eq!(rows, 1);
    // where a series is, by another match than the one that is made
    let labs_apart = [
        (1, "ALT (SGPT)", "mg/dL", ""),
        (1, "ALT", "mg/dL", ""),
        labs[1],
    ];
    let w = with_labs("labs-unread-apart", &labs_apart)?;
    let (d, c) = (&w.desk, w.call(EDITOR)?);
    w.write(None, |w, c| {
        let other = matched(d, c, P, "ALT (SGPT)", Some("ALT"), false);
        names::remember(w, c, P, &[other], Some(1))
    })??;
    spoil(&w, "labmaps", 1, "target")?;
    let to_alt = New {
        target: Some("ALT"),
        ..add
    };
    assert!(unreadable(names::add(d, &c, P, &to_alt)));
    // a series
    let w = with_labs("labs-unread-series", &labs)?;
    spoil(&w, "series", 3, "body")?;
    assert!(unreadable(names::add(&w.desk, &w.call(EDITOR)?, P, &add)));
    // an answer, a choice and a layout
    let w = with_labs("labs-unread-rest", &labs)?;
    let d = &w.desk;
    let (answer, chosen) = w.write(Some(EDITOR), |w, c| {
        Ok((
            same::decide_in(d, w, c, P, ("a", "b"), true, Vec::new())?,
            units::write(d, w, c, P, &choice("Made", None, false), None)?,
        ))
    })??;
    let fields = r#"{"0": "date", "1": "test", "2": "value"}"#;
    let layout = a_layout(&w, 1, r#"["a", "b", "c"]"#, fields)?;
    spoil(&w, "same_results", answer, "value")?;
    spoil(&w, "unit_choices", chosen, "value")?;
    spoil(&w, "csv_maps", layout, "mapping")?;
    let c = w.call(EDITOR)?;
    assert!(unreadable(same::undo(d, &c, P, answer)));
    assert!(unreadable(units::undo(d, &c, P, chosen)));
    assert!(unreadable(
        d.see(&c, P, Role::Editor, |r| columns::all(r, P))
    ));
    Ok(())
}
