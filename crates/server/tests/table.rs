//! The table of routes against the Python server's, as tools/pycompat_tables/routes.py writes it down

use std::collections::BTreeSet;
use std::fs;
use std::path::Path;

use actions::ActionError;
use actions::done::{Kind, Said};
use pycompat::json::{Object, Value};
use server::fail::Fail;
use server::http::reply::{Reply, Sent};
use server::http::req::M;
use server::routes::gone;
use server::table::shape::{Field, Is, Shape};
use server::table::{self, Body, Gate, Of, Route, Verdict, shapes};
use store::rows::people::Role;

const ROUTES: &str = include_str!("data/routes.tsv");

/// The table's lines of one kind, without it
fn lines(kind: &str) -> impl Iterator<Item = Vec<&'static str>> {
    ROUTES
        .lines()
        .map(|line| line.split('\t').collect::<Vec<_>>())
        .filter(move |fields| fields.first() == Some(&kind))
        .map(|fields| fields.into_iter().skip(1).collect())
}

fn method(name: &str) -> M {
    match name {
        "GET" => M::Get,
        "HEAD" => M::Head,
        "POST" => M::Post,
        "PUT" => M::Put,
        "PATCH" => M::Patch,
        "DELETE" => M::Delete,
        _ => M::Other,
    }
}

fn verdict(verdict: Verdict) -> &'static str {
    match verdict {
        Verdict::Allow => "allow",
        Verdict::Preview => "preview",
        Verdict::ReadOnly => "read_only",
        Verdict::Hidden => "hidden",
    }
}

/// A row as the table's file writes one, but for the last field
fn written(route: &Route) -> String {
    let (m, path) = route.at;
    let m = match m {
        M::Get => "GET",
        M::Head => "HEAD",
        M::Post => "POST",
        M::Put => "PUT",
        M::Patch => "PATCH",
        M::Delete => "DELETE",
        M::Options | M::Other => "?",
    };
    let gate = match route.gate {
        Gate::None => "none",
        Gate::Any => "any",
        Gate::Settled => "settled",
        Gate::User => "user",
        Gate::Admin => "admin",
    };
    let role = match route.role {
        None => "-",
        Some(Role::Viewer) => "viewer",
        Some(Role::Editor) => "editor",
        Some(Role::Owner) => "owner",
    };
    let body = match route.body {
        Body::None => "none".to_owned(),
        Body::Json => "json".to_owned(),
        Body::File { most } => format!("file:{most}"),
    };
    [
        m,
        path,
        gate,
        role,
        route.fresh.unwrap_or("-"),
        verdict(route.demo),
        verdict(route.updating),
        verdict(route.sharing),
        &body,
        if route.connected { "1" } else { "0" },
    ]
    .join("\t")
}

#[test]
fn every_row_is_0_4_2_s() {
    let python: BTreeSet<String> = lines("r")
        .map(|fields| {
            let (first, last) = (fields.iter().take(9), fields.get(10));
            first.chain(last).copied().collect::<Vec<_>>().join("\t")
        })
        .collect();
    assert_eq!(python.len(), 337);
    let ours: Vec<String> = table::all().map(written).collect();
    assert_eq!(ours.len(), 337, "a row twice, or one too few");
    let ours: BTreeSet<String> = ours.into_iter().collect();
    let missing: Vec<&String> = python.difference(&ours).collect();
    let more: Vec<&String> = ours.difference(&python).collect();
    assert!(
        missing.is_empty() && more.is_empty(),
        "missing {missing:#?}\nmore {more:#?}"
    );
}

#[test]
fn a_path_is_taken_by_the_route_0_4_2_takes() {
    let mut taken = 0;
    let mut wrong = Vec::new();
    for fields in lines("f") {
        let [m, path, template] = fields[..] else {
            panic!("{fields:?}");
        };
        let found = table::find(method(m), path).map_or("-", |(route, _)| route.at.1);
        taken += usize::from(template != "-");
        if found != template {
            wrong.push(format!("{m} {path}: {found}, not {template}"));
        }
    }
    assert!(taken > 300, "{taken}");
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn a_path_s_parameters_are_named_as_written() {
    let ids = |m, path| table::find(m, path).map(|(_, ids)| ids);
    let document = ids(M::Get, "/api/profiles/12/documents/abc/pages/2.png").unwrap();
    assert_eq!(document.get("pid"), Some("12"));
    assert_eq!(document.get("doc"), Some("abc"));
    assert_eq!(document.get("part"), Some("pages/2.png"));
    assert_eq!(document.get("jid"), None);
    // whether it is a number is the shape's to say
    let named = ids(M::Delete, "/api/users/olive").unwrap();
    assert_eq!(named.get("uid"), Some("olive"));
    for path in [
        "/api/users/",
        "/api/users//",
        "/api/me/",
        "api/me",
        "/api/me/x",
        "",
    ] {
        assert!(table::find(M::Delete, path).is_none(), "{path:?}");
        assert!(table::find(M::Get, path).is_none(), "{path:?}");
    }
}

#[test]
fn what_is_left_out_says_it_is_off() {
    let off = gone::off();
    assert_eq!((off.status, off.code, off.retry), (404, None, None));
    assert_eq!(
        off.detail,
        pycompat::json::Value::Str("Connected sources are turned off on this server.".to_owned())
    );
}

#[test]
fn a_role_says_where_its_profile_comes_from() {
    let mut elsewhere = Vec::new();
    for route in table::all() {
        let (m, path) = route.at;
        let in_path = path.contains("{pid}");
        match route.of {
            Of::Nothing => assert!(
                route.role.is_none() || route.connected,
                "{m:?} {path}: a role, and no profile to ask it on"
            ),
            Of::Path => assert!(route.role.is_some() && in_path, "{m:?} {path}"),
            of => {
                assert!(route.role.is_some() && !in_path, "{m:?} {path}");
                elsewhere.push(format!("{m:?} {path} {of:?}"));
            }
        }
    }
    elsewhere.sort();
    assert_eq!(
        elsewhere,
        [
            "Delete /api/labmaps/{mid} MaybeQuery(\"profile\")",
            "Delete /api/settings/install/demo Route",
            "Patch /api/labmaps/{mid} MaybeQuery(\"profile\")",
            "Post /api/labmaps/undo/{cid} Query(\"profile\")",
            "Put /api/me/notify Sent(\"profile\")",
        ]
    );
}

#[test]
fn a_query_s_line_is_of_a_row() {
    let mut lines_read = 0;
    for fields in lines("q") {
        let [m, path, ..] = fields[..] else {
            panic!("{fields:?}");
        };
        assert!(
            table::all().any(|route| route.at == (method(m), path)),
            "{m} {path}"
        );
        lines_read += 1;
    }
    assert!(lines_read > 27, "{lines_read}");
}

// each as Starlette takes it, its patterns' `$` matching before a last line feed too
#[test]
fn a_line_feed_is_taken_as_0_4_2_takes_it() {
    let found = |m, path| {
        table::find(m, path).map(|(route, ids)| {
            let held = ["pid", "uid", "doc", "part"].map(|name| ids.get(name).map(str::to_owned));
            (route.at.1, held.into_iter().flatten().collect::<Vec<_>>())
        })
    };
    let took = |template: &'static str, ids: &[&str]| {
        Some((
            template,
            ids.iter().map(|&id| id.to_owned()).collect::<Vec<_>>(),
        ))
    };
    let part = "/api/profiles/{pid}/documents/{doc}/{part:path}";
    assert_eq!(found(M::Get, "/api/me\n"), took("/api/me", &[]));
    assert_eq!(found(M::Get, "/api/me\n\n"), None);
    assert_eq!(
        found(M::Delete, "/api/users/7\n8"),
        took("/api/users/{uid}", &["7\n8"])
    );
    assert_eq!(
        found(M::Delete, "/api/users/\n"),
        took("/api/users/{uid}", &["\n"])
    );
    assert_eq!(
        found(M::Get, "/api/profiles/7/documents/x/a\n"),
        took(part, &["7", "x", "a"])
    );
    assert_eq!(
        found(M::Get, "/api/profiles/7/documents/x/\n"),
        took(part, &["7", "x", ""])
    );
    assert_eq!(found(M::Get, "/api/profiles/7/documents/x/a\nb"), None);
    assert_eq!(found(M::Get, "/api/profiles/7/documents/x/a\n\n"), None);
}

#[test]
fn what_stands_beside_a_refusal_s_words_is_kept_and_not_shown() {
    let beside = Value::Object(Object::from([(
        "field".to_owned(),
        Value::Str("region".to_owned()),
    )]));
    let mut said = Said::new(Kind::Wrong, "Words of a record.");
    said.more = Some(Box::new(beside.clone()));
    let fail = Fail::from(ActionError::Said(said));
    assert_eq!(fail.more.as_deref(), Some(&beside));
    assert_eq!(fail.detail, Value::Str("Words of a record.".to_owned()));
    assert_eq!(fail.status, 400);
    assert_eq!(format!("{fail:?}"), "Fail { status: 400, code: None }");
    let refused: Result<(), Fail> = Err(fail);
    assert!(format!("{refused:?}").starts_with("Err(Fail {"));
}

#[test]
fn a_json_answer_is_written_as_0_4_2_writes_one() {
    let value = Value::Object(Object::from([
        (
            "detail".to_owned(),
            Value::Str("caf\u{e9} \"x\"".to_owned()),
        ),
        ("n".to_owned(), Value::Null),
    ]));
    let reply = Reply::json(201, &value);
    assert_eq!(reply.status, 201);
    assert_eq!(
        reply.headers.get("content-type").unwrap(),
        "application/json"
    );
    let Sent::Bytes(body) = reply.out else {
        panic!("not bytes");
    };
    assert_eq!(
        &body[..],
        "{\"detail\":\"caf\u{e9} \\\"x\\\"\",\"n\":null}".as_bytes()
    );
}

/// Whether two fields of a query hold the same: of what no query holds, never
fn same(one: &Is, other: &Is) -> bool {
    match (one, other) {
        (Is::Text, Is::Text) | (Is::Whole, Is::Whole) | (Is::Yes, Is::Yes) => true,
        (Is::Long { least, most }, Is::Long { least: l, most: m }) => (least, most) == (l, m),
        (Is::Int { from, to }, Is::Int { from: f, to: t }) => (from, to) == (f, t),
        (Is::Null(one), Is::Null(other)) => same(one, other),
        (Is::Or(one, default), Is::Or(other, unsent)) => default == unsent && same(one, other),
        _ => false,
    }
}

#[test]
fn a_shape_can_say_null_and_no_body_at_all() {
    const WHOLE: Is = Is::Int { from: 0, to: 9 };
    const SHAPE: Shape = Shape {
        absent: true,
        fields: &[Field {
            name: "profile",
            is: Is::Null(&WHOLE),
            needed: false,
        }],
    };
    const { assert!(SHAPE.absent) };
    assert_eq!(SHAPE.fields.len(), 1);
    let mut asked = 0;
    for route in table::all() {
        let (m, path) = route.at;
        let named = shapes::query(route.at);
        assert_eq!(route.query.len(), named.len(), "{m:?} {path}");
        for (field, other) in route.query.iter().zip(named) {
            assert!(
                field.name == other.name && field.needed == other.needed,
                "{m:?} {path}: {}",
                field.name
            );
            assert!(same(&field.is, &other.is), "{m:?} {path}: {}", field.name);
        }
        asked += usize::from(!route.query.is_empty());
    }
    assert_eq!(asked, 27);
}

#[test]
fn no_area_s_rows_timers_or_state_are_forgotten() {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/routes");
    let gathered = fs::read_to_string(folder.join("mod.rs")).unwrap();
    let mut areas = 0;
    for entry in fs::read_dir(&folder).unwrap() {
        let path = entry.unwrap().path();
        let area = path.file_stem().unwrap().to_str().unwrap().to_owned();
        if area == "mod" {
            continue;
        }
        let own = fs::read_to_string(&path).unwrap();
        assert!(own.contains("const WORKERS: &[Worker]"), "{area}");
        for expected in [
            format!("\n    {area}::ROUTES,"),
            format!("\n    {area}::WORKERS,"),
            format!("pub {area}: {area}::State,"),
        ] {
            assert!(gathered.contains(&expected), "{expected}");
        }
        areas += 1;
    }
    assert!(areas > 30, "{areas}");
}
