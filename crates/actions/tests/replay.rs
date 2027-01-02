//! The replay itself, on a recording made by hand whose actions are written here, and on what 0.4.2 recorded

mod common;

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use actions::{ActionError, Denied, Kind, Said};
use pycompat::json::{Int, Value};
use records::Edition;
use store::raw::{self, Cell, Change};
use store::rows::people::Role;

use common::Made;
use common::acts::imports;
use common::desk::scratch;
use common::helper::Refusing;
use common::replay::{Answer, Area, At, Reply, carried, names_revision, replay};

/// The random values this run draws where the recording drew thirty-two `a`, `d` and `e`: a file's name in its upload,
/// its name on disk, and a version that only an answer holds
const DRAWN: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
const ON_DISK: &str = "cccccccccccccccccccccccccccccccc";
const VERSION: &str = "ffffffffffffffffffffffffffffffff";
const ZEROS: &str = "00000000000000000000000000000000";

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn text(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().collect())
}

fn cells<const N: usize>(cells: [(&str, Cell); N]) -> raw::Cells {
    cells.map(|(name, cell)| (name.to_owned(), cell)).into()
}

fn failed() -> ActionError {
    Said::new(Kind::Failed, "the test's own action failed").into()
}

fn change(at: &At<'_>, changes: &[Change]) -> Result<(), ActionError> {
    Ok(raw::change(at.desk.store(), changes)?)
}

fn editor(at: &At<'_>) -> Result<(), ActionError> {
    let profile = store::rows::ProfileId(1);
    at.desk.see(&at.call, profile, Role::Editor, |_| Ok(()))
}

fn upload_file(at: &At<'_>) -> PathBuf {
    let folder = at.desk.store().folder().profile(1);
    folder.join("uploads/1").join(ON_DISK)
}

fn begin(at: &mut At<'_>) -> Result<Reply, ActionError> {
    editor(at)?;
    let now = at.call.now.to_utc().ok_or_else(failed)?;
    let seconds = (now.date.ordinal() - 719_163) * 86_400
        + i64::from(now.hour) * 3600
        + i64::from(now.minute) * 60;
    let row = cells([
        ("id", Cell::Int(1)),
        ("profile_id", Cell::Int(1)),
        ("created", Cell::Int(seconds)),
        ("created_by", Cell::Int(1)),
        ("state", Cell::Text("receiving".to_owned())),
        ("files", Cell::Int(0)),
        ("bytes", Cell::Int(0)),
    ]);
    let table = "uploads".to_owned();
    change(at, &[Change::Insert { table, cells: row }])?;
    Ok(Reply::json(200, object([("id", int(1))])))
}

fn add(at: &mut At<'_>) -> Result<Reply, ActionError> {
    added(at, true)
}

fn add_plain(at: &mut At<'_>) -> Result<Reply, ActionError> {
    added(at, false)
}

fn added(at: &mut At<'_>, sealing: bool) -> Result<Reply, ActionError> {
    editor(at)?;
    let bytes = at.bytes().map_err(|_| failed())?;
    let path = at.query("path").ok_or_else(failed)?;
    let file = upload_file(at);
    if let Some(folder) = file.parent() {
        store::files::make_folders(folder)?;
    }
    store::files::write_sealed(&file, at.desk.store().keys(), &bytes)?;
    let sealed = match sealing {
        true => vault::seal::seal_field(at.desk.store().keys().current(), &path)
            .map_err(|_| failed())?,
        false => path.clone(),
    };
    let row = cells([
        ("upload_id", Cell::Int(1)),
        ("name", Cell::Text(DRAWN.to_owned())),
        ("file", Cell::Text(ON_DISK.to_owned())),
        ("path", Cell::Text(sealed)),
        ("bytes", Cell::Int(2)),
    ]);
    let insert = Change::Insert {
        table: "upload_files".to_owned(),
        cells: row,
    };
    let update = Change::Update {
        table: "uploads".to_owned(),
        key: cells([("id", Cell::Int(1))]),
        cells: cells([("files", Cell::Int(1)), ("bytes", Cell::Int(2))]),
    };
    change(at, &[insert, update])?;
    let mut reply = Reply::json(200, object([("path", text(&path)), ("bytes", int(2))]));
    reply.headers.push(("x-records-rev", Some("3".to_owned())));
    Ok(reply)
}

fn named(at: &mut At<'_>) -> Result<Reply, ActionError> {
    told(at, DRAWN)
}

fn named_wrongly(at: &mut At<'_>) -> Result<Reply, ActionError> {
    told(at, ON_DISK)
}

fn told(at: &mut At<'_>, name: &str) -> Result<Reply, ActionError> {
    editor(at)?;
    if at.parts != [DRAWN] {
        return Err(Said::new(Kind::Gone, "No such file.").into());
    }
    let kept = Value::Array(vec![int(1), int(2)]);
    Ok(Reply::json(
        200,
        object([("name", text(name)), ("kept", kept)]),
    ))
}

fn lists(at: &mut At<'_>) -> Result<Reply, ActionError> {
    at.desk.see(
        &at.call,
        store::rows::ProfileId(1),
        Role::Viewer,
        |_| Ok(()),
    )?;
    let long = (0..61).map(|i| text(&format!("{DRAWN} {i}"))).collect();
    let ip = match at.call.by {
        actions::By::Person { ip, .. } => ip.unwrap_or_default(),
        _ => "",
    };
    let answer = object([
        ("long", Value::Array(long)),
        ("by_keys", object([("b", int(1)), ("a", int(2))])),
        ("at", text(&at.call.now.isoformat())),
        ("ip", text(ip)),
    ]);
    Ok(Reply::json(200, answer))
}

fn pdf(_at: &mut At<'_>) -> Result<Reply, ActionError> {
    let mut reply = Reply::json(200, Value::Null);
    reply.answer = Answer::Bytes(b"made up".to_vec());
    reply
        .headers
        .push(("content-type", Some("application/pdf".to_owned())));
    // a usual header that isn't sent
    reply.headers.push(("cache-control", None));
    Ok(reply)
}

fn jobs(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let delete = Change::Delete {
        table: "upload_files".to_owned(),
        key: cells([("upload_id", Cell::Int(1))]),
    };
    change(at, &[delete])?;
    fs::remove_file(upload_file(at)).map_err(|_| failed())?;
    Ok(Reply::json(200, Value::Null))
}

fn ready(at: &mut At<'_>) -> Result<Reply, ActionError> {
    editor(at)?;
    let tables = raw::read(at.desk.store())?;
    let ready = tables
        .iter()
        .filter(|(name, _)| name == "uploads")
        .flat_map(|(_, rows)| rows)
        .filter(|row| {
            row.iter()
                .any(|(_, cell)| *cell == Cell::Text("ready".to_owned()))
        })
        .count();
    let ready = i64::try_from(ready).map_err(|_| failed())?;
    Ok(Reply::json(200, object([("ready", int(ready))])))
}

/// Looks, and then asks again before it would write
fn two_looks(at: &mut At<'_>) -> Result<Reply, ActionError> {
    for _ in 0..2 {
        at.desk.see(
            &at.call,
            store::rows::ProfileId(1),
            Role::Viewer,
            |_| Ok(()),
        )?;
    }
    Err(failed())
}

fn one_look(at: &mut At<'_>) -> Result<Reply, ActionError> {
    at.desk.see(
        &at.call,
        store::rows::ProfileId(1),
        Role::Viewer,
        |_| Ok(()),
    )?;
    Err(failed())
}

fn no_look(_at: &mut At<'_>) -> Result<Reply, ActionError> {
    Err(Denied::NoProfile.into())
}

fn records(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let records = at.desk.records(&at.call, at.profile)?.ok_or_else(failed)?;
    let page = std::str::from_utf8(records.page()).map_err(|_| failed())?;
    let page = common::held::parsed(page).map_err(|_| failed())?;
    let mut reply = Reply::json(200, object([("records", page)]));
    reply.headers.push(("x-records-rev", Some("0".to_owned())));
    Ok(reply)
}

/// Records of the action's own, not what the database holds
fn records_made_up(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let mut reply = records(at)?;
    reply.answer = Answer::Json(object([("records", object([("imports", int(1))]))]));
    Ok(reply)
}

fn version(at: &mut At<'_>) -> Result<Reply, ActionError> {
    editor(at)?;
    at.drawn.push(VERSION.to_owned());
    Ok(Reply::json(200, object([("version", text(VERSION))])))
}

fn version_made_up(_at: &mut At<'_>) -> Result<Reply, ActionError> {
    Ok(Reply::json(200, object([("version", text(ZEROS))])))
}

/// Keeps for a later step of the case what this one made
fn load(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let stopped = at.helper.stop(actions::done::JobId(1));
    at.kept
        .values
        .insert("stopped".to_owned(), Value::Bool(stopped));
    Err(Said::new(Kind::Wrong, "made up: nothing was loaded").into())
}

fn start(at: &mut At<'_>) -> Result<Reply, ActionError> {
    at.kept.values.get("stopped").ok_or_else(failed)?;
    Ok(Reply::json(200, Value::Array(Vec::new())))
}

fn refused_after_writing(at: &mut At<'_>) -> Result<Reply, ActionError> {
    begin(at)?;
    Err(failed())
}

fn ends_sessions(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let ends: Vec<Change> = (1..=5)
        .map(|id| Change::Delete {
            table: "sessions".to_owned(),
            key: cells([("id", Cell::Int(id))]),
        })
        .collect();
    change(at, &ends)?;
    begin(at)
}

fn leaves(at: &mut At<'_>, name: &str) -> Result<Reply, ActionError> {
    let path = at.desk.store().folder().data().join(name);
    if let Some(folder) = path.parent() {
        store::files::make_folders(folder)?;
    }
    store::files::write_private(&path, b"made up")?;
    ready(at)
}

fn leaves_a_copy(at: &mut At<'_>) -> Result<Reply, ActionError> {
    leaves(at, "sanguity.db.copy-in-the-clear")
}

fn leaves_a_temporary(at: &mut At<'_>) -> Result<Reply, ActionError> {
    leaves(at, "tmp/left")
}

fn jobs_failed(at: &mut At<'_>) -> Result<Reply, ActionError> {
    jobs(at)?;
    Err(failed())
}

/// Says back what the step is to be answered
fn copies(at: &mut At<'_>) -> Result<Reply, ActionError> {
    let answer = at.step.get("answer").cloned().unwrap_or(Value::Null);
    let status = match at.step.get("status") {
        Some(Value::Int(Int::Small(status))) => *status,
        _ => 0,
    };
    Ok(Reply::json(status, answer))
}

const DOES: &[(&str, common::replay::Does)] = &[
    ("POST uploads", begin),
    ("PUT uploads/{}/files", add),
    ("GET files/{}", named),
    ("GET lists", lists),
    ("GET card.pdf", pdf),
    ("POST files", two_looks),
    ("do jobs", jobs),
    ("GET state", ready),
    ("GET records", records),
    ("GET version", version),
    ("do load", load),
    ("do start", start),
];

const NOT_YET: &[(&str, &str)] = &[
    ("PATCH other", "no action of it yet"),
    ("refused", "a note"),
    ("temporary", "a note"),
];

fn hand() -> Area<'static> {
    Area {
        does: DOES,
        not_yet: NOT_YET,
        ..Area::new(|| Arc::new(Refusing))
    }
}

const ROWS: &str = r#"{"memberships":[{"user_id":1,"profile_id":1,"role":"owner"},
{"user_id":2,"profile_id":1,"role":"editor"},{"user_id":3,"profile_id":1,"role":"viewer"}],
"profiles":[{"id":1,"name":"Fictional","created":1794744000,"linked_build":0,"build_mtime":null,"watch_file":null,
"records_rev":0,"settings_seeded":0,"uid":"f1c7f1c7f1c7f1c7f1c7f1c7f1c7f1c7"}],
"imports":[{"id":1,"profile_id":1,"at":1794744000,"origin":"upload","format":"csv","meta":{},"synced":null,
"connection_id":null,"note":null,"name":null,"created_by":null}],
"events":[{"id":1,"profile_id":1,"import_id":1,"body":{"t":"2025-01-08T12:00:00","k":"lab","title":"Made result",
"sub":"","key":"made:1","src":"CSV"},"detail":null,"cost":null,"cost_seq":null,"key_hash":"made"}],
"users":[{"id":1,"username":"recorder","is_admin":0,"disabled":0,"created":1794744000},
{"id":2,"username":"editor","is_admin":0,"disabled":0,"created":1794744000},
{"id":3,"username":"viewer","is_admin":0,"disabled":0,"created":1794744000}],
"cycle_owed":false,"files":[]}"#;

const CASE: &str = r#"{"zone":"UTC","instant":"2026-11-15T12:00:00Z","files":[],"choices":[],
"random":["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","dddddddddddddddddddddddddddddddd","eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"]}"#;

/// `R`, `S` and `V` stand for the recording's random values, `F` for the file `S` names
const ACTS: &str = r#"[
{"by":"owner","method":"POST","path":"/api/profiles/1/uploads","body":null,"status":200,"answer":{"id":1},
"answer_headers":{"content-type":"application/json"},"rows":{"sqlite_sequence":{"new":[{"name":"uploads","seq":1}],
"gone":[{"name":"uploads","seq":0}]},"uploads":{"new":[{"id":1,"profile_id":1,"created":1794744060,"created_by":1,
"state":"receiving","files":0,"bytes":0,"manifest":null,"put_back":0}]}},"files":[],"unwatched":["sessions"]},
{"by":"owner","method":"PUT","path":"/api/profiles/1/uploads/1/files?path=a.txt","body":{"base64":"aGk="},
"status":200,"answer":{"path":"a.txt","bytes":2},
"answer_headers":{"x-records-rev":"3","content-type":"application/json"},"rows":{"upload_files":{"new":[{"upload_id":1,
"name":"R","file":"S","path":"a.txt","bytes":2}]},"uploads":{"changed":[{"id":1,"files":1,"bytes":2}]}},
"files":[{"path":"F","sealed":true,"base64":"aGk="}]},
{"by":"editor","method":"GET","path":"/api/profiles/1/files/R","body":null,"status":200,
"answer":{"brief":{"name":"R","kept":[1,2]},"sha":"c68e1e25002b212afb8abac5336f53eb111cffb8daf64d306ac68f0c6de8bf91"},
"answer_headers":{"content-type":"application/json"},"rows":{},"files":[]},
{"clock":"2026-11-15T13:00:00Z"},
{"by":"viewer","method":"GET","path":"/api/profiles/1/lists","body":null,"status":200,"answer":{"long":{"list_of":61,
"sha":"35912f4da8117c813822daa23bf341258639d6b74f093108e375f893b09e6170","first":["R 0","R 1","R 2"],
"last":["R 58","R 59","R 60"]},"by_keys":{"keys_of":["a","b"],
"sha":"60b6bd324292807a8a0f8e7d84c90847d53bb074ce06dc424fbbfb520d0da9f7"},"at":"2026-11-15T13:00:00+00:00",
"ip":"10.9.9.9"},"answer_headers":{"content-type":"application/json"},"peer":"10.9.9.9","rows":{},"files":[]},
{"by":"owner","method":"GET","path":"/api/profiles/1/card.pdf","body":null,"status":200,
"answer":{"~bytes":[7,"48168fa99cb7e014e77dbf4af79fc5b2a50caac8e820883ea7326f88bc713ac9"]},
"answer_headers":{"content-type":"application/pdf","cache-control":null},"rows":{},"files":[]},
{"do":"viewer made no member as the next change begins","rows":{},"files":[]},
{"by":"viewer","method":"POST","path":"/api/profiles/1/files","body":{"was":"R"},"status":404,
"answer":{"detail":"No such profile."},"answer_headers":{"content-type":"application/json"},
"rows":{"memberships":{"gone":[{"user_id":3,"profile_id":1,"role":"viewer"}]}},"files":[]},
{"do":"jobs","rows":{"upload_files":{"gone":[{"upload_id":1,"name":"R","file":"S","path":"a.txt","bytes":2}]}},
"files":[{"path":"F","gone":true}]},
{"fill":"uploads","of":1,"times":2},
{"by":"owner","method":"PATCH","path":"/api/profiles/1/other","body":null,"status":200,"answer":{},
"answer_headers":{"content-type":"application/json"},"rows":{"uploads":{"changed":[{"id":2,"state":"ready"}]}},
"files":[{"path":"<data>/profiles/1/uploads/1/carried","sealed":true,"base64":"aGk="}]},
{"by":"owner","method":"GET","path":"/api/profiles/1/state","body":null,"status":200,"answer":{"ready":1},
"answer_headers":{"content-type":"application/json"},"rows":{},"files":[]},
{"by":null,"method":"POST","path":"/api/profiles/1/files","body":null,"status":401,
"answer":{"detail":"Not signed in.","code":"not_signed_in"},"answer_headers":{"content-type":"application/json"},
"rows":{},"files":[]},
{"by":"owner","method":"GET","path":"/api/profiles/1/records","body":null,"status":200,
"answer":{"records":{"keys_of":["costs","details","events","imports","labNames","labs","unitConv"],"sha":"2cd09f54593d748f7cf00e81ed2a3ccc3d57530db769b841755fb8304e76dd2b"}},
"answer_headers":{"content-type":"application/json","x-records-rev":"0"},"rows":{},"files":[]},
{"by":"owner","method":"GET","path":"/api/profiles/1/version","body":null,"status":200,"answer":{"version":"V"},
"answer_headers":{"content-type":"application/json"},"rows":{},"files":[]},
{"do":"load","rows":{},"files":[]},
{"refused":"made up: nothing was loaded"},
{"do":"start","rows":{},"files":[]},
{"temporary":[]}
]"#;

/// The hand-made recording with `from` written as `to` once, in `test`'s own folder
fn recording(test: &str, from: &str, to: &str) -> Made<PathBuf> {
    let folder = scratch(test)?;
    let acts = ACTS
        .replace('F', "<data>/profiles/1/uploads/1/S")
        .replace("\"R", "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        .replace("/R\"", "/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"")
        .replace("\"S\"", "\"dddddddddddddddddddddddddddddddd\"")
        .replace("/S\"", "/dddddddddddddddddddddddddddddddd\"")
        .replace("\"V\"", "\"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee\"");
    if !from.is_empty() && !acts.contains(from) {
        return Err(format!("the recording holds no {from}").into());
    }
    let acts = match from {
        "" => acts,
        from => acts.replacen(from, to, 1),
    };
    let case = folder.join("acts/hand");
    fs::create_dir_all(&case)?;
    fs::write(
        folder.join("made.json"),
        r#"{"cases":{"acts/hand":["rows","acts"]}}"#,
    )?;
    fs::write(case.join("rows.json"), ROWS)?;
    fs::write(case.join("case.json"), CASE)?;
    fs::write(case.join("acts.json"), acts)?;
    Ok(folder)
}

#[test]
fn a_recording_is_replayed_step_by_step() -> Made<()> {
    let folder = recording("replay-hand", "", "")?;
    let ran = replay(&hand(), &folder, Edition::Server, "replay-hand-run")?;
    assert_eq!((ran.asked, ran.carried), (13, 3));
    Ok(())
}

/// What the replay says of the recording with `from` written as `to`
fn said(test: &str, area: &Area<'_>, from: &str, to: &str) -> Made<String> {
    let folder = recording(test, from, to)?;
    let run = format!("{test}-run");
    match replay(area, &folder, Edition::Server, &run) {
        Ok(ran) => Err(format!("nothing was noticed: {ran:?}").into()),
        Err(error) => Ok(error.to_string()),
    }
}

#[test]
fn a_difference_is_noticed_and_named() -> Made<()> {
    let wrong = [
        ("status", r#""status":200"#, r#""status":201"#, "status"),
        (
            "answer",
            r#""answer":{"id":1}"#,
            r#""answer":{"id":2}"#,
            "answer",
        ),
        (
            "order",
            r#""answer":{"path":"a.txt","bytes":2}"#,
            r#""answer":{"bytes":2,"path":"a.txt"}"#,
            "answer",
        ),
        (
            "header",
            r#""x-records-rev":"3""#,
            r#""x-records-rev":"4""#,
            "answer_headers",
        ),
        (
            "row",
            r#""state":"receiving""#,
            r#""state":"ready""#,
            "rows",
        ),
        (
            "file",
            r#""sealed":true,"base64":"aGk=""#,
            r#""sealed":true,"base64":"aG8=""#,
            "files",
        ),
        ("digest", "c68e1e25", "c68e1e26", "answer"),
        ("list", "35912f4d", "35912f4e", "answer"),
        ("keys", "60b6bd32", "60b6bd33", "answer"),
        ("bytes", "48168fa9", "48168fa8", "answer"),
        (
            "unwatched",
            r#""unwatched":["sessions"]"#,
            r#""unwatched":["sessions","users.pw_hash"]"#,
            "unwatched",
        ),
        // two random values of the recording where this run has one
        (
            "renaming",
            r#""file":"dddddddddddddddddddddddddddddddd""#,
            r#""file":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa""#,
            "rows",
        ),
    ];
    for (name, from, to, names) in wrong {
        let test = format!("replay-wrong-{name}");
        let said = said(&test, &hand(), from, to)?;
        assert!(said.contains("acts/hand step"), "{name}: {said}");
        assert!(said.contains(&format!(": {names}")), "{name}: {said}");
    }
    Ok(())
}

/// The hand-made area with the action of `name` replaced
fn with(
    name: &'static str,
    does: common::replay::Does,
) -> Vec<(&'static str, common::replay::Does)> {
    let mut all = DOES.to_vec();
    for entry in &mut all {
        if entry.0 == name {
            entry.1 = does;
        }
    }
    all
}

#[test]
fn a_wrong_action_is_noticed() -> Made<()> {
    let wrong: [(&str, &str, common::replay::Does, &str); 14] = [
        (
            "refused-after",
            "POST uploads",
            refused_after_writing,
            ": status",
        ),
        (
            "plain",
            "PUT uploads/{}/files",
            add_plain,
            "upload_files.path",
        ),
        ("brief", "GET files/{}", named_wrongly, ": answer"),
        ("version", "GET version", version_made_up, ": answer"),
        ("sessions", "POST uploads", ends_sessions, ": unwatched"),
        ("copy", "GET state", leaves_a_copy, ": files"),
        ("temporary", "GET state", leaves_a_temporary, "tmp"),
        ("do-fails", "do jobs", jobs_failed, "(do jobs)"),
        ("copied", "GET state", copies, ": status"),
        ("one-look", "POST files", one_look, "(POST files)"),
        ("no-look", "POST files", no_look, "no first look"),
        ("records", "GET records", records_made_up, "records"),
        (
            "no-refusal",
            "do load",
            version_made_up,
            "refused: nothing was",
        ),
        ("outcome", "do start", version_made_up, "temporary"),
    ];
    for (test, name, does, names) in wrong {
        let does = with(name, does);
        let mut area = hand();
        area.does = &does;
        let said = said(&format!("replay-action-{test}"), &area, "", "")
            .map_err(|error| format!("{test}: {error}"))?;
        assert!(said.contains("acts/hand step"), "{test}: {said}");
        assert!(said.contains(names), "{test}: {said}");
    }
    let words = said(
        "replay-words",
        &hand(),
        r#""refused":"made up: nothing was loaded""#,
        r#""refused":"made up: something else""#,
    )?;
    assert!(words.contains("refused"), "{words}");
    let header = said(
        "replay-sent",
        &hand(),
        r#""by":"owner","method":"GET","path":"/api/profiles/1/state""#,
        r#""headers":{"content-length":"1"},"by":"owner","method":"GET","path":"/api/profiles/1/state""#,
    )?;
    assert!(header.contains("headers"), "{header}");
    let mut read = hand();
    read.reads = &[("GET state", "headers")];
    let folder = recording(
        "replay-read",
        r#""by":"owner","method":"GET","path":"/api/profiles/1/state""#,
        r#""headers":{"content-length":"1"},"by":"owner","method":"GET","path":"/api/profiles/1/state""#,
    )?;
    replay(&read, &folder, Edition::Server, "replay-read-run")?;
    Ok(())
}

#[test]
fn what_an_area_lists_is_held_to() -> Made<()> {
    // a step that can't be carried, and after it one in neither list
    let short = r#""rows":{"uploads":{"changed":{"list_of":61,"sha":"","first":[],"last":[]}}},"#;
    let from = r#""rows":{"uploads":{"changed":[{"id":2,"state":"ready"}]}},"#;
    let mut area = hand();
    let fewer: Vec<_> = DOES
        .iter()
        .filter(|(name, _)| *name != "GET state")
        .copied()
        .collect();
    area.does = &fewer;
    let said_cut = said("replay-cut", &area, from, short)?;
    assert!(said_cut.contains("acts/hand step 10"), "{said_cut}");
    assert!(said_cut.contains("GET state"), "{said_cut}");
    let mut area = hand();
    area.cut = &[("acts/hand step 10", "a list written short")];
    let folder = recording("replay-cut-listed", from, short)?;
    replay(&area, &folder, Edition::Server, "replay-cut-listed-run")?;
    // an entry that meets nothing
    let mut more = DOES.to_vec();
    more.push(("GET nothing", ready));
    let mut area = hand();
    area.does = &more;
    let said_does = said("replay-unmet", &area, "", "")?;
    assert!(said_does.contains("GET nothing"), "{said_does}");
    type Lists = fn(&mut Area<'static>);
    let unmet: [(&str, Lists); 6] = [
        ("cut", |a| a.cut = &[("acts/hand step 1", "none")]),
        ("own-brief", |a| a.own_brief = &[("GET state", "none")]),
        ("sessions", |a| a.sessions = &[("GET state", "none")]),
        ("carried", |a| a.carried = &[("acts/one step 99", "none")]),
        ("reads", |a| a.reads = &[("GET state", "nothing")]),
        ("unproven", |a| a.unproven = &[("GET state", "none")]),
    ];
    for (test, list) in unmet {
        let mut area = hand();
        list(&mut area);
        let said = said(&format!("replay-unused-{test}"), &area, "", "")
            .map_err(|error| format!("{test}: {error}"))?;
        assert!(
            said.contains(test.replace('-', "_").as_str()),
            "{test}: {said}"
        );
    }
    // what is listed is let through
    let mut area = hand();
    let broken = with("GET state", |_| Err(failed()));
    area.does = &broken;
    let said_broken = said("replay-broken", &area, "", "")?;
    assert!(said_broken.contains("GET state"), "{said_broken}");
    area.carried = &[
        ("acts/hand step 10", "put in as recorded"),
        ("acts/hand step 11", "put in as recorded"),
    ];
    let folder = recording("replay-carried-listed", "", "")?;
    replay(&area, &folder, Edition::Server, "replay-carried-listed-run")?;
    let mut area = hand();
    let sessions = with("POST uploads", ends_sessions);
    area.does = &sessions;
    area.sessions = &[("POST uploads", "made up")];
    let folder = recording("replay-sessions", "", "")?;
    replay(&area, &folder, Edition::Server, "replay-sessions-run")?;
    let from = r#""brief":{"name":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","kept":[1,2]}"#;
    let to = r#""brief":{"made":true}"#;
    let said_brief = said("replay-own-brief", &hand(), from, to)?;
    assert!(said_brief.contains(": answer"), "{said_brief}");
    let mut area = hand();
    area.own_brief = &[("GET files/{}", "what the case says of it")];
    let folder = recording("replay-own-listed", from, to)?;
    replay(&area, &folder, Edition::Server, "replay-own-listed-run")?;
    Ok(())
}

#[test]
fn a_recording_that_says_nothing_fails() -> Made<()> {
    for (test, acts) in [("null", "null"), ("empty", "[]"), ("object", "{}")] {
        let folder = recording(&format!("replay-acts-{test}"), "", "")?;
        fs::write(folder.join("acts/hand/acts.json"), acts)?;
        let run = format!("replay-acts-{test}-run");
        assert!(
            replay(&hand(), &folder, Edition::Server, &run).is_err(),
            "{test}"
        );
    }
    let folder = recording("replay-no-cases", "", "")?;
    fs::write(folder.join("made.json"), r#"{"cases":{}}"#)?;
    assert!(replay(&hand(), &folder, Edition::Server, "replay-no-cases-run").is_err());
    let files = said(
        "replay-files",
        &hand(),
        r#""rows":{},"files":[]}"#,
        r#""rows":{},"files":null}"#,
    )?;
    assert!(files.contains("files"), "{files}");
    Ok(())
}

#[test]
fn a_table_that_is_out_of_date_fails() -> Made<()> {
    let mut none = hand();
    none.not_yet = &[];
    let said_unknown = said("replay-unknown", &none, "", "")?;
    assert!(said_unknown.contains("PATCH other"), "{said_unknown}");
    let mut both = hand();
    both.not_yet = &[
        ("PATCH other", "no action"),
        ("refused", "a note"),
        ("temporary", "a note"),
        ("GET state", "written since"),
    ];
    let said_both = said("replay-both", &both, "", "")?;
    assert!(said_both.contains("GET state"), "{said_both}");
    let mut gone = hand();
    gone.not_yet = &[
        ("PATCH other", "no action"),
        ("refused", "a note"),
        ("temporary", "a note"),
        ("GET nothing", "in no case"),
    ];
    let said_gone = said("replay-gone", &gone, "", "")?;
    assert!(said_gone.contains("GET nothing"), "{said_gone}");
    Ok(())
}

/// Every area 0.4.2 recorded, each step put into a store as recorded and read back: what is compared is read and
/// written as the recorder reads and writes it
#[test]
fn what_0_4_2_recorded_is_put_in_and_read_back() -> Made<()> {
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts");
    let mut areas: Vec<PathBuf> = fs::read_dir(recorded)?
        .map(|entry| entry.map(|entry| entry.path()))
        .collect::<Result<_, _>>()?;
    areas.sort();
    assert_eq!(areas.len(), 10);
    let mut failures = Vec::new();
    for folder in areas {
        let name = folder.file_name().and_then(|name| name.to_str());
        let name = name.ok_or("an area's name")?;
        let cut: &[(&str, &str)] = match name {
            "docs" => &[
                ("acts/docs-bulk step 0", "a list written short"),
                ("acts/docs-keys step 29", "a list written short"),
                ("acts/docs-links step 38", "a list written short"),
            ],
            "restore" => &[("acts/kept step 15", "a database put in place of another")],
            _ => &[],
        };
        match carried(&folder, &format!("replay-carried-{name}"), cut) {
            Ok(ran) => {
                assert!(ran.carried > 0, "{name}: {ran:?}");
                println!("{name}: {} carried", ran.carried);
            }
            Err(error) => failures.push(format!("{name}: {error}")),
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
    Ok(())
}

#[test]
fn the_uploads_recording_is_replayed() -> Made<()> {
    let recorded = Path::new(env!("CARGO_MANIFEST_DIR"));
    let recorded = recorded.join("../../tests/fixtures/recorded/acts/imports");
    let ran = replay(
        &imports::area(),
        &recorded,
        Edition::Server,
        "replay-imports",
    )?;
    assert!(ran.carried > 0, "{ran:?}");
    Ok(())
}

#[test]
fn an_answer_s_revision_is_the_database_s() {
    let recorded = "5.1794600000";
    let named = |header| names_revision(header, recorded, 3, 1_794_700_000);
    assert!(named(Some("3.1794700000")));
    for header in ["", "3", "4.1794700000", "3.1794700001", "3.1794700000.1"] {
        assert!(!named(Some(header)), "{header}");
    }
    assert!(!named(None));
    // a recording made by hand may name the revision alone
    assert!(names_revision(Some("0"), "0", 0, 1_794_700_000));
    assert!(!names_revision(Some("1"), "0", 0, 1_794_700_000));
}
