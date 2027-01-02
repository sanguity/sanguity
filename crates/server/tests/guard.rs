//! What is asked of every request before its route runs: the order of it, the modes, the address a request was sent
//! to, and the verdicts held to what the Python server answered each role

mod common;

use std::fs;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Duration;

use actions::done::Whose;
use actions::settings::Was;
use actions::{ActionError, By, Call, Denied};
use common::{
    Bytes_, EDIT, House, Made, Rest, Switch, Who, answered, header, locked, refused, request, words,
};
use pycompat::json::{Int, Options, Style, Value, read, write};
use pycompat::text::strip;
use server::app::{App, Places};
use server::fail::Fail;
use server::http::reply::{Reply, Sent};
use server::http::req::{Listener, M, Query, Req};
use server::settings::Settings;
use server::settings::environment::Environment;
use server::table::guard::{self, Passed};
use server::table::modes::{self, Mode};
use server::table::{self, Ask, Body, Gate, Of, Route, Verdict};
use store::activity::System;
use store::error::StoreError;
use store::rows::install::settings;
use store::rows::people::Role;

const EDITS: &str = "/api/profiles/1/edits";

const UNREADABLE_JSON: &str =
    r#"{"detail":[{"type":"json_invalid","loc":["body",1],"msg":"JSON decode error"}]}"#;

/// Saves the public addresses' row as this text
fn origins(house: &House, text: &str) {
    let saved = house.write(|w| {
        let set = settings::Set {
            key: "host.publicOrigins",
            value: settings::Value::Plain(text),
            changed: 0,
            changed_by: None,
        };
        settings::set_install(w, &set)
    });
    assert!(saved.is_ok(), "the row wasn't saved");
    // written past the actions, which say so themselves
    house.app.names.forget();
}

fn method_of(name: &str) -> M {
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

/// A query written without escapes, as these tests send them
fn query(written: &str) -> Query {
    let pairs = written.split('&').filter(|pair| !pair.is_empty());
    Query(
        pairs
            .map(|pair| {
                let (name, value) = pair.split_once('=').unwrap_or((pair, ""));
                (name.to_owned(), value.to_owned())
            })
            .collect(),
    )
}

fn pass(house: &House, rest: &Rest, req: &Req, body: &[u8]) -> Result<Passed, Reply> {
    guard::pass(&house.app, rest, req, &mut Bytes_::new(body))
}

/// The refusal of a request, or (0, "") where it passes
fn said(house: &House, rest: &Rest, req: &Req, body: &[u8]) -> (u16, String) {
    match pass(house, rest, req, body) {
        Ok(_) => (0, String::new()),
        Err(reply) => answered(&reply),
    }
}

fn of(house: &House, rest: &Rest, method: M, path: &str) -> (u16, String) {
    said(house, rest, &request(method, path), b"")
}

fn one_header<'a>(reply: &'a Reply, name: &str) -> Option<&'a str> {
    reply.headers.get(name).and_then(|v| v.to_str().ok())
}

#[test]
fn the_order_is_b2_s() {
    let freeze = Arc::new(Switch::default());
    let house = House::new("order", Arc::clone(&freeze)).unwrap();
    origins(&house, r#"["https://health.example.test"]"#);
    let mut demo = Rest {
        demo: true,
        ..Rest::default()
    };
    let deep = [b"[".repeat(101), b"]".repeat(101)].concat();
    let mut req = request(M::Post, EDITS);
    header(&mut req, "host", "rebind.example.net");
    header(&mut req, "x-sanguity", "0");
    freeze.shut.store(true, Ordering::SeqCst);

    // the address it was sent to, before the mode
    let host = words(400, "This address isn't one of this server's.");
    assert_eq!(said(&house, &demo, &req, &deep), host);
    header(&mut req, "host", "localhost");
    // the mode, before the demo's count and the cross-site check
    assert_eq!(said(&house, &demo, &req, &deep), words(404, "Not found."));
    // the count replaces the mode's refusal
    *locked(&demo.wait) = Some(7);
    let busy = (
        429,
        r#"{"detail":"The demo is busy for this address. Try again in a minute.","code":"demo_busy"}"#
            .to_owned(),
    );
    assert_eq!(said(&house, &demo, &req, &deep), busy);
    demo.demo = false;
    let rest = demo;
    // the cross-site check, before the body
    let cross = words(403, "Request refused (cross-site check).");
    assert_eq!(said(&house, &rest, &req, &deep), cross);
    header(&mut req, "x-sanguity", "1");
    header(&mut req, "origin", "https://elsewhere.example.net");
    assert_eq!(said(&house, &rest, &req, &deep), cross);
    header(&mut req, "origin", "http://localhost");
    // the body's depth and size, before the freeze
    let nested = words(400, "That request is nested too deeply to be read.");
    assert_eq!(said(&house, &rest, &req, &deep), nested);
    let long = vec![b' '; 65_537];
    let much = words(413, "That's more than this address takes.");
    assert_eq!(said(&house, &rest, &req, &long), much);
    // the freeze, before the body is read as JSON
    let updating = (
        503,
        r#"{"detail":"Sanguity is updating to a new version. Try again in a few minutes.","code":"updating"}"#
            .to_owned(),
    );
    assert_eq!(said(&house, &rest, &req, b"{"), updating);
    freeze.shut.store(false, Ordering::SeqCst);
    // what can't be read, before anything about the session
    assert_eq!(
        said(&house, &rest, &req, b"{"),
        (422, UNREADABLE_JSON.to_owned())
    );
    assert_eq!(*locked(&rest.looked), 0);
    // the gate
    let signed_out = (
        401,
        r#"{"detail":"Not signed in.","code":"not_signed_in"}"#.to_owned(),
    );
    assert_eq!(said(&house, &rest, &req, EDIT), signed_out);
    let mut who = Who::of(house.stranger);
    who.password_due = true;
    who.second_step_due = true;
    rest.set(Some(who));
    let password = words(403, "password_change_required");
    assert_eq!(said(&house, &rest, &req, EDIT), password);
    who.password_due = false;
    rest.set(Some(who));
    assert_eq!(
        said(&house, &rest, &req, EDIT),
        words(403, "two_factor_required")
    );
    who.second_step_due = false;
    rest.set(Some(who));
    // the shape, before the role
    let missing = r#"{"detail":[{"type":"missing","loc":["body","event"],"msg":"Field required"},{"type":"missing","loc":["body","action"],"msg":"Field required"}]}"#;
    assert_eq!(said(&house, &rest, &req, b"{}"), (422, missing.to_owned()));
    // a body that doesn't say it is JSON is the shape's to refuse: after the session, before the role
    let mut plain = request(req.method, &req.path);
    header(&mut plain, "content-type", "text/plain");
    rest.set(None);
    assert_eq!(said(&house, &rest, &plain, b"{"), signed_out);
    rest.set(Some(who));
    let other = r#"{"detail":[{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary or object to extract fields from"}]}"#;
    assert_eq!(said(&house, &rest, &plain, b"{"), (422, other.to_owned()));
    // the role
    assert_eq!(
        said(&house, &rest, &req, EDIT),
        words(404, "No such profile.")
    );
    rest.set(Some(Who::of(house.viewer)));
    let editor = words(403, "This needs the editor role on this profile.");
    assert_eq!(said(&house, &rest, &req, EDIT), editor);
    rest.set(Some(Who::of(house.editor)));
    let passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
    assert_eq!(
        passed.route.map(|r| r.at.1),
        Some("/api/profiles/{pid}/edits")
    );
    assert_eq!(passed.profile, Some(house.profile));
    assert_eq!(passed.let_in.roles, vec![(house.profile, Role::Editor)]);
    assert_eq!(
        (passed.let_in.user, passed.let_in.admin),
        (Some(house.editor), false)
    );
    assert!(passed.admitted.is_some());
    assert_eq!(
        passed.sent,
        read(
            r#"{"event":1,"action":"hide","title":null,"t":null,"other":null,"k":null,"also":null,"rule":null}"#,
            &Options {
                max_depth: 8,
                keep_decimals: false
            }
        )
        .unwrap()
        .value
    );
}

#[test]
fn an_admin_s_route_asks_an_admin() {
    let house = House::new("admin", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let only = words(403, "Only an admin can do that.");
    assert_eq!(of(&house, &rest, M::Get, "/api/activity"), only);
    let mut who = Who::of(house.admin);
    who.admin = true;
    who.admin_step_due = true;
    rest.set(Some(who));
    let second = words(403, "admin_two_factor_required");
    assert_eq!(of(&house, &rest, M::Get, "/api/activity"), second);
    who.admin_step_due = false;
    who.second_step_due = true;
    rest.set(Some(who));
    assert_eq!(
        of(&house, &rest, M::Get, "/api/activity"),
        words(403, "two_factor_required")
    );
    who.second_step_due = false;
    rest.set(Some(who));
    let passed = pass(&house, &rest, &request(M::Get, "/api/activity"), b"")
        .ok()
        .unwrap();
    assert!(passed.let_in.admin);
    assert_eq!(
        *locked(&rest.notes),
        vec![
            format!("Admin(UserId({}), \"admin\")", house.owner.0),
            format!("Admin(UserId({}), \"admin second factor\")", house.admin.0),
        ]
    );
    // an admin is not thereby a member
    assert_eq!(
        of(&house, &rest, M::Get, "/api/profiles/1/edits"),
        words(404, "No such profile.")
    );
}

#[test]
fn a_profile_that_is_not_there_and_one_that_is_not_theirs_answer_alike() {
    let house = House::new("alike", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.stranger));
    let none = words(404, "No such profile.");
    assert_eq!(of(&house, &rest, M::Get, "/api/profiles/1/edits"), none);
    assert_eq!(
        of(&house, &rest, M::Get, "/api/profiles/999999/edits"),
        none
    );
    // past any number a row has
    assert_eq!(
        of(
            &house,
            &rest,
            M::Get,
            "/api/profiles/99999999999999999999/edits"
        ),
        words(404, "Not found.")
    );
}

/// A choice of one's notifications for the profile written so
fn choice(profile: &str) -> Vec<u8> {
    format!(r#"{{"profile":{profile},"kind":"results","on":true}}"#).into_bytes()
}

#[test]
fn a_role_asked_of_the_query_or_the_body_is_of_the_profile_named() {
    let house = House::new("named", Arc::default()).unwrap();
    let mut who = Who::of(house.admin);
    who.admin = true;
    let rest = Rest::signed_in(who);
    let mut req = request(M::Delete, "/api/labmaps/1");
    // none named: no role is asked
    assert_eq!(said(&house, &rest, &req, b""), (0, String::new()));
    req.query = query("profile=999999&profile=1");
    // the last of a name sent twice
    let none = words(404, "No such profile.");
    assert_eq!(said(&house, &rest, &req, b""), none);
    house.member(house.admin, Role::Viewer).unwrap();
    assert_eq!(said(&house, &rest, &req, b""), (0, String::new()));
    rest.set(Some(Who::of(house.viewer)));
    let req = request(M::Put, "/api/me/notify");
    assert_eq!(
        said(&house, &rest, &req, &choice("999999")),
        words(404, "No such profile.")
    );
    assert_eq!(said(&house, &rest, &req, &choice("1")), (0, String::new()));
    // one that has to be named and isn't lets no one in with no role asked: the shape refuses it
    for body in [&choice("null")[..], b"{}", b"[1]", b""] {
        assert_eq!(said(&house, &rest, &req, body).0, 422);
    }
    let mut undo = request(M::Post, "/api/labmaps/undo/1");
    rest.set(Some(who));
    assert_eq!(said(&house, &rest, &undo, b"").0, 422);
    undo.query = query("profile=1");
    assert_eq!(said(&house, &rest, &undo, b""), (0, String::new()));
    rest.set(Some(Who::of(house.viewer)));
    // what is no number names no profile, and a number written as text is the number, as 0.4.2 takes it
    assert_eq!(said(&house, &rest, &req, &choice(r#""x""#)).0, 422);
    assert_eq!(
        said(&house, &rest, &req, &choice(r#""1""#)),
        (0, String::new())
    );
}

#[test]
fn a_mode_without_a_verdict_answers_nothing() {
    let house = House::new("unknown", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    for (method, path) in [
        (M::Get, "/api/healthz"),
        (M::Post, "/ingest"),
        (M::Get, "/"),
    ] {
        let mut req = request(method, path);
        req.listener = Listener::Receiver;
        assert_eq!(said(&house, &rest, &req, b"").0, 404, "{path}");
    }
    // nothing of such a request is looked at
    let mut req = request(M::Post, "/api/logout");
    req.listener = Listener::Receiver;
    header(&mut req, "host", "rebind.example.net");
    origins(&house, r#"["https://health.example.test"]"#);
    let mut body = Bytes_::new(b"{}");
    let reply = guard::pass(&house.app, &rest, &req, &mut body)
        .err()
        .unwrap();
    assert_eq!((answered(&reply), body.at), (words(404, "Not found."), 0));
    assert!(locked(&rest.notes).is_empty());
    assert_eq!(modes::of(Listener::Receiver, false, false), Mode::Unknown);
    assert!(
        table::all().all(|route| { modes::verdict(Mode::Unknown, Some(route)) == Verdict::Hidden })
    );
    assert_eq!(modes::verdict(Mode::Unknown, None), Verdict::Hidden);
    assert!(!modes::serves(Mode::Unknown, "/index.html"));
}

#[test]
fn the_listener_wins_then_the_demo_then_the_freeze() {
    assert_eq!(modes::of(Listener::Sharing, true, true), Mode::Sharing);
    assert_eq!(modes::of(Listener::Main, true, true), Mode::Demo);
    assert_eq!(modes::of(Listener::Https, false, true), Mode::Updating);
    assert_eq!(modes::of(Listener::Main, false, false), Mode::Normal);
    // a route no table has
    assert_eq!(modes::verdict(Mode::Demo, None), Verdict::Hidden);
    assert_eq!(modes::verdict(Mode::Updating, None), Verdict::Hidden);
    assert_eq!(modes::verdict(Mode::Sharing, None), Verdict::Hidden);
}

#[test]
fn updating_lets_five_through() {
    let freeze = Arc::new(Switch::default());
    let house = House::new("updating", Arc::clone(&freeze)).unwrap();
    *locked(&freeze.to) = Some("9.9.9".to_owned());
    let mut who = Who::of(house.owner);
    who.admin = true;
    let rest = Rest::signed_in(who);
    let waits = (
        503,
        r#"{"detail":"Sanguity is updating to 9.9.9. Try again in a few minutes.","code":"updating"}"#
            .to_owned(),
    );
    let mut through = Vec::new();
    for route in table::all() {
        let (method, template) = route.at;
        if matches!(method, M::Get | M::Head) {
            continue;
        }
        let path = template.replace("{name}", "eng.traineddata");
        let path = path.replace(['{', '}'], "").replace("pid", "1");
        if of(&house, &rest, method, &path) != waits {
            through.push(template);
        }
    }
    assert_eq!(through.len(), 5, "{through:?}");
    // those five are counted all the same
    assert_eq!(*locked(&freeze.asked), vec![true; 5]);
    // a read goes on, and what no route takes is answered as ever
    assert_eq!(of(&house, &rest, M::Get, "/api/profiles/1/edits").0, 0);
    for method in [M::Get, M::Post] {
        assert_eq!(
            of(&house, &rest, method, "/api/nothing"),
            words(404, "Not Found")
        );
    }
    let wrong = words(405, "Method Not Allowed");
    assert_eq!(of(&house, &rest, M::Patch, "/api/users"), wrong);
    assert_eq!(of(&house, &rest, M::Post, "/api/login/").0, 307);
    let mut elsewhere = request(M::Post, "/api/nothing");
    header(&mut elsewhere, "origin", "https://elsewhere.example.net");
    let cross = words(403, "Request refused (cross-site check).");
    assert_eq!(said(&house, &rest, &elsewhere, b""), cross);
    assert_eq!(
        locked(&rest.notes).last().map(String::as_str),
        Some("CrossSite(\"https://elsewhere.example.net\")")
    );
    let mut req = request(M::Post, "/api/users");
    req.headers.remove("x-sanguity");
    // the mode's refusal comes first
    let reply = pass(&house, &rest, &req, b"").err().unwrap();
    assert_eq!(answered(&reply), waits);
    assert_eq!(one_header(&reply, "retry-after"), Some("60"));
}

#[test]
fn a_link_is_opened_while_writing_is_held() {
    let freeze = Arc::new(Switch::default());
    let house = House::new("link", Arc::clone(&freeze)).unwrap();
    freeze.shut.store(true, Ordering::SeqCst);
    let mut req = request(M::Post, "/api/share/view");
    req.listener = Listener::Sharing;
    assert_eq!(
        said(&house, &Rest::default(), &req, EDIT),
        (0, String::new())
    );
    assert_eq!(*locked(&freeze.asked), vec![true]);
}

#[test]
fn the_demo_shows_what_a_viewer_reads() {
    let house = House::new("demo", Arc::default()).unwrap();
    let rest = Rest {
        demo: true,
        ..Rest::signed_in(Who::of(house.viewer))
    };
    let not_found = words(404, "Not found.");
    assert_eq!(of(&house, &rest, M::Get, "/api/activity"), not_found);
    assert_eq!(of(&house, &rest, M::Get, "/api/nothing"), not_found);
    assert_eq!(of(&house, &rest, M::Get, "/api/me").0, 0);
    let read_only = (
        403,
        r#"{"detail":"This is a read-only demo: nothing you change is saved.","code":"demo_read_only"}"#
            .to_owned(),
    );
    assert_eq!(of(&house, &rest, M::Post, "/api/me/password"), read_only);
    for (method, path) in [
        (M::Post, "/api/nothing"),
        (M::Put, "/api/me/2fa/off"),
        (M::Options, "/api/me"),
        (M::Other, "/api/me"),
    ] {
        assert_eq!(of(&house, &rest, method, path), not_found, "{path}");
    }
    for (path, served) in [
        ("/", true),
        ("/index.html", true),
        ("/css/base.css", true),
        ("/setup.html", false),
        ("/css/../setup.html", false),
        ("/css/a\\b", false),
        ("/connect/return", false),
    ] {
        let expected = if served {
            (0, String::new())
        } else {
            not_found.clone()
        };
        assert_eq!(of(&house, &rest, M::Get, path), expected, "{path}");
    }
    let passed = pass(&house, &rest, &request(M::Get, "/"), b"")
        .ok()
        .unwrap();
    assert!(passed.route.is_none());
}

#[test]
fn the_sharing_port_answers_a_link_and_a_feed_alone() {
    let house = House::new("sharing", Arc::default()).unwrap();
    origins(&house, r#"["https://health.example.test"]"#);
    let rest = Rest {
        sharing: "https://share.example.test".to_owned(),
        ..Rest::signed_in(Who::of(house.owner))
    };
    let ask = |method, path: &str, host: &str| {
        let mut req = request(method, path);
        req.listener = Listener::Sharing;
        header(&mut req, "host", host);
        header(&mut req, "x-forwarded-host", "elsewhere.example.net");
        match pass(&house, &rest, &req, EDIT) {
            Ok(_) => (0, String::new()),
            Err(reply) => answered(&reply),
        }
    };
    let bare = (404, "Not found.\n".to_owned());
    let host = "share.example.test";
    assert_eq!(ask(M::Post, "/api/share/view", host).0, 0);
    assert_eq!(ask(M::Get, "/api/profiles/7/calendar.ics", host).0, 0);
    assert_eq!(ask(M::Head, "/api/profiles/7/calendar.ics", host).0, 0);
    for path in ["/share.html", "/js/share.js", "/robots.txt"] {
        assert_eq!(ask(M::Get, path, host).0, 0, "{path}");
    }
    for (method, path) in [
        (M::Get, "/api/me"),
        (M::Get, "/api/healthz"),
        (M::Get, "/api/share/view"),
        (M::Post, "/api/nothing"),
        (M::Get, "/"),
        (M::Get, "/index.html"),
        (M::Post, "/share.html"),
        (M::Get, "/api/profiles/x/calendar.ics"),
        (M::Get, "/api/profiles/1234567890123456789/calendar.ics"),
    ] {
        assert_eq!(ask(method, path, host), bare, "{path}");
    }
    // its own address stands in for the public ones, and they are no name of its
    let foreign = words(400, "This address isn't one of this server's.");
    assert_eq!(
        ask(M::Post, "/api/share/view", "health.example.test"),
        foreign
    );
    assert_eq!(*locked(&rest.looked), 0, "no cookie is read there");
    assert!(locked(&rest.notes).is_empty(), "and nothing logged");
    let bare_rest = Rest::default();
    let mut req = request(M::Post, "/api/share/view");
    req.listener = Listener::Sharing;
    header(&mut req, "host", host);
    assert_eq!(
        said(&house, &bare_rest, &req, EDIT),
        foreign,
        "with no address set"
    );
}

#[test]
fn hosts_as_recorded() {
    let house = House::new("hosts", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let refused = words(400, "This address isn't one of this server's.");
    let listed = [
        "health.example.test",
        "Health.Example.Test:443",
        "health.example.test.",
    ];
    let addresses = [
        "192.168.1.20:8730",
        "10.0.0.5",
        "[::1]:8000",
        "[fd00::20]:8730",
        "[::1]",
        "::1",
        "192.168.1.5.",
        "192.168.1.5.:8730",
    ];
    let local = [
        "localhost",
        "localhost:8730",
        "127.0.0.1:8000",
        "nas.local:8730",
        "nas.lan",
        "nas.home:8443",
        "nas.home.arpa",
        "app.internal",
        "app:8000",
        "testserver",
        "dev.localhost",
        "",
    ];
    let unlisted = [
        "rebind.example.net",
        "rebind.example.net:8730",
        "evil.ts.net:8443",
        "health.example.test.evil.example",
    ];
    let to = |host: &str, forwarded: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        if !forwarded.is_empty() {
            header(&mut req, "x-forwarded-host", forwarded);
        }
        said(&house, &rest, &req, b"")
    };
    let passes = |host: &str, forwarded: &str| to(host, forwarded) == (0, String::new());
    // none set: any name
    for host in listed
        .iter()
        .chain(&addresses)
        .chain(&local)
        .chain(&unlisted)
    {
        assert!(passes(host, ""), "{host}");
    }
    origins(
        &house,
        r#"["https://health.example.test","http://192.168.1.20:8730"]"#,
    );
    for host in listed.iter().chain(&addresses).chain(&local) {
        assert!(passes(host, ""), "{host}");
    }
    for host in unlisted {
        assert_eq!(to(host, ""), refused, "{host}");
    }
    // a page can add `X-Forwarded-Host` itself: each name of it counts, and so does `Host`
    assert_eq!(to("rebind.example.net", "health.example.test"), refused);
    assert_eq!(to("192.168.1.20:8730", "rebind.example.net"), refused);
    assert_eq!(
        to("localhost", "health.example.test, rebind.example.net"),
        refused
    );
    assert!(passes("app:8000", "health.example.test, nas.lan"));
    assert_eq!(
        locked(&rest.notes).last().map(String::as_str),
        Some("Host(\"rebind.example.net\", \"/api/healthz\")")
    );
    // the port clients reach directly believes no such header
    let mut req = request(M::Get, "/api/healthz");
    req.listener = Listener::Https;
    header(&mut req, "x-forwarded-host", "rebind.example.net");
    assert_eq!(said(&house, &rest, &req, b""), (0, String::new()));
    // a page's address is held to it too
    let mut req = request(M::Get, "/index.html");
    header(&mut req, "host", "rebind.example.net");
    assert_eq!(said(&house, &rest, &req, b""), refused);
    origins(
        &house,
        r#"["https://nas.tail1234.ts.net:8443","http://[fd00::1]:80"]"#,
    );
    assert!(passes("nas.tail1234.ts.net:8443", ""));
    assert_eq!(to("other.tail1234.ts.net:8443", ""), refused);
}

#[test]
fn a_row_that_can_t_be_read_keeps_the_addresses_last_read() {
    let house = House::new("kept", Arc::default()).unwrap();
    let rest = Rest::default();
    let to = |host: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        said(&house, &rest, &req, b"").0
    };
    origins(&house, r#"["https://health.example.test"]"#);
    assert_eq!(to("rebind.example.net"), 400);
    origins(&house, "\"not a list of addresses");
    assert_eq!(to("rebind.example.net"), 400);
    assert_eq!(to("health.example.test"), 0);
}

#[test]
fn with_none_read_only_this_network_s_names_pass() {
    let house = House::new("unread", Arc::default()).unwrap();
    let rest = Rest::default();
    origins(&house, "\"not a list of addresses");
    for (host, status) in [
        ("health.example.test", 400),
        ("rebind.example.net", 400),
        ("localhost", 0),
        ("192.168.1.20:8730", 0),
        ("nas.lan", 0),
        ("app:8000", 0),
    ] {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        assert_eq!(said(&house, &rest, &req, b"").0, status, "{host}");
    }
}

#[test]
fn a_change_comes_from_this_site() {
    let house = House::new("site", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    origins(&house, r#"["https://health.example.test"]"#);
    let from = |host: &str, origin: &str, forwarded: &str, listener| {
        let mut req = request(M::Post, "/api/logout");
        req.listener = listener;
        header(&mut req, "host", host);
        header(&mut req, "origin", origin);
        if !forwarded.is_empty() {
            header(&mut req, "x-forwarded-host", forwarded);
        }
        said(&house, &rest, &req, EDIT).0
    };
    let main = Listener::Main;
    for (host, origin, forwarded, status) in [
        ("nas.lan:8730", "http://nas.lan:8730", "", 0),
        ("nas.lan:8730", "http://NAS.LAN:8730/", "", 0),
        ("nas.lan:80", "http://nas.lan", "", 0),
        ("nas.lan", "https://nas.lan:443", "", 0),
        ("nas.lan:8730", "http://nas.lan:8731", "", 403),
        ("app:8000", "https://nas.home", "nas.home", 0),
        ("app:8000", "https://nas.home", "other.lan, NAS.home:443", 0),
        ("app:8000", "https://health.example.test", "", 0),
        ("app:8000", "http://health.example.test", "", 403),
        ("app:8000", "null", "", 403),
        ("app:8000", "", "", 0),
    ] {
        assert_eq!(
            from(host, origin, forwarded, main),
            status,
            "{host} {origin} {forwarded}"
        );
    }
    assert_eq!(
        from("app:8000", "https://nas.home", "nas.home", Listener::Https),
        403
    );
    assert_eq!(
        locked(&rest.notes).last().map(String::as_str),
        Some("CrossSite(\"https://nas.home\")")
    );
    // a read asks neither the header nor the origin
    let mut req = request(M::Get, "/api/healthz");
    header(&mut req, "origin", "https://elsewhere.example.net");
    req.headers.remove("x-sanguity");
    for method in [M::Get, M::Head, M::Options] {
        req.method = method;
        assert_ne!(said(&house, &rest, &req, b"").0, 403, "{method:?}");
    }
}

#[test]
fn a_body_is_counted_as_text() {
    let house = House::new("depth", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let req = request(M::Post, "/api/logout");
    let nested = |levels: usize| [b"[".repeat(levels), b"]".repeat(levels)].concat();
    assert_eq!(said(&house, &rest, &req, &nested(100)).0, 0);
    assert_eq!(said(&house, &rest, &req, &nested(101)).0, 400);
    // brackets in a string, and after an escaped quote, are no levels
    let string = format!("\"a\\\"{}\"", "[".repeat(200));
    assert_eq!(said(&house, &rest, &req, string.as_bytes()).0, 0);
    let wide: Vec<u8> = "["
        .repeat(101)
        .encode_utf16()
        .flat_map(u16::to_le_bytes)
        .collect();
    assert_eq!(said(&house, &rest, &req, &wide).0, 400);
    let quoted = format!("\"\\\"{}\"", "[".repeat(200));
    let wide: Vec<u8> = quoted.encode_utf16().flat_map(u16::to_be_bytes).collect();
    assert_eq!(said(&house, &rest, &req, &wide).0, 0);
    // and in each width and byte order, with a mark or without
    for (size, big) in [(2, false), (2, true), (4, false), (4, true)] {
        for mark in ["", "\u{feff}"] {
            let brackets = "[".repeat(101);
            // the brackets alone, and inside a text after a quote mark that doesn't end it
            let quoted = format!("[\"\\\"{brackets}\"]");
            for (inner, status) in [(brackets, 400), (quoted, 0)] {
                let text = format!("{mark}{inner}");
                let bytes: Vec<u8> = text
                    .chars()
                    .flat_map(|c| {
                        let little = u32::from(c).to_le_bytes();
                        let mut unit: Vec<u8> = little.into_iter().take(size).collect();
                        if big {
                            unit.reverse();
                        }
                        unit
                    })
                    .collect();
                let got = said(&house, &rest, &req, &bytes).0;
                assert_eq!(got, status, "{size} {big} {mark:?}");
            }
        }
    }
    // what is no text is left to the reader
    assert_eq!(
        said(&house, &rest, &req, &[vec![0xC3], nested(101)].concat()).0,
        0
    );
}

#[test]
fn caps_match_nginx() {
    const KB: u64 = 1 << 10;
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let conf = fs::read_to_string(root.join("nginx.conf")).unwrap();
    let mut held = Vec::new();
    let mut location = "";
    for line in conf.lines().map(strip) {
        if line.starts_with("location ") {
            location = line;
        }
        if let Some(size) = line.strip_prefix("client_max_body_size ") {
            let size = size.trim_end_matches(';');
            let (number, unit) = size.split_at(size.len() - 1);
            let unit = match unit {
                "k" => KB,
                "m" => KB * KB,
                "g" => KB * KB * KB,
                _ => 0,
            };
            held.push((location, number.parse::<u64>().unwrap() * unit));
        }
    }
    let sample = |location: &str| -> &[&str] {
        match location {
            l if l.contains("calendar") => &["/api/profiles/12/calendar.ics"],
            l if l.contains("share/view") => &["/api/share/view"],
            l if l.contains("uploads") => &["/api/profiles/1/uploads/23/files"],
            l if l.contains("journal/photos") => &[
                "/api/profiles/1/journal/photos",
                "/api/profiles/1/insurance/2/front",
                "/api/profiles/1/insurance/2/back",
                "/api/profiles/1/insurance/read",
            ],
            l if l.contains("traineddata") => {
                &["/api/settings/install/ocr/languages/chi_sim.traineddata"]
            }
            l if l.contains("/api/") => &[
                "/api/me",
                "/api/profiles/x/calendar.ics",
                "/api/profiles/1/insurance/2/side",
                "/api/profiles//journal/photos",
                "/api/settings/install/ocr/languages/de.traineddata",
                "/api/settings/install/ocr/languages/DEU.traineddata",
            ],
            _ => &[],
        }
    };
    assert_eq!(held.len(), 6);
    for (location, most) in held {
        assert!(!sample(location).is_empty(), "{location}");
        for path in sample(location) {
            assert_eq!(guard::cap(path), most, "{path}");
        }
    }
    assert_eq!(guard::cap("/index.html"), 0);
    assert_eq!(guard::cap("/connect/return"), 0);
    // a row that takes a file says the same
    for route in table::all() {
        if let Body::File { most } = route.body {
            let path = route
                .at
                .1
                .replace("{name}", "eng.traineddata")
                .replace("{side}", "front");
            let path = path
                .replace(['{', '}'], "")
                .replace("pid", "1")
                .replace("upload_id", "1");
            let path = path.replace("iid", "1");
            assert_eq!(guard::cap(&path), most, "{path}");
        }
    }
}

#[test]
fn a_path_s_cap_is_given_before_its_body_is_read() {
    let house = House::new("cap", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let mut body = Bytes_::new(b"");
    let mut req = request(M::Put, "/api/profiles/1/uploads/1/files");
    req.query = query("path=made-up.pdf");
    assert!(guard::pass(&house.app, &rest, &req, &mut body).is_ok());
    assert_eq!((body.most, body.at), (4 << 30, 0));
    // a file's body is left to its route, and no one unsigned has a byte of theirs read
    let mut body = Bytes_::new(b"held");
    rest.set(None);
    assert!(guard::pass(&house.app, &rest, &req, &mut body).is_err());
    assert_eq!(body.at, 0);
    // a length past the cap is refused before anything is asked
    let mut req = request(M::Post, "/api/share/view");
    header(&mut req, "content-length", "1025");
    header(&mut req, "host", "rebind.example.net");
    let reply = pass(&house, &rest, &req, b"").err().unwrap();
    assert_eq!(
        answered(&reply),
        (413, "That's more than this address takes.".to_owned())
    );
    assert_eq!(one_header(&reply, "connection"), Some("close"));
    header(&mut req, "content-length", "1024");
    header(&mut req, "host", "localhost");
    assert_eq!(said(&house, &rest, &req, b"").0, 0);
}

#[test]
fn the_port_reached_directly_takes_a_path_s_methods_alone() {
    let house = House::new("methods", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let not_here = (405, "That method isn't allowed here.".to_owned());
    for (method, path) in [
        (M::Delete, "/api/profiles/1/calendar.ics"),
        (M::Get, "/api/share/view"),
        (
            M::Delete,
            "/api/settings/install/ocr/languages/deu.traineddata",
        ),
        (M::Post, "/index.html"),
        (M::Post, "/connect/return"),
    ] {
        let mut req = request(method, path);
        req.listener = Listener::Https;
        header(&mut req, "host", "rebind.example.net");
        assert_eq!(said(&house, &rest, &req, b""), not_here, "{path}");
        req.listener = Listener::Main;
        header(&mut req, "host", "localhost");
        assert_ne!(said(&house, &rest, &req, b""), not_here, "{path}");
    }
}

#[test]
fn where_no_route_takes_a_request_it_is_said_as_0_4_2_says_it() {
    let house = House::new("lost", Arc::default()).unwrap();
    let rest = Rest::default();
    let lost = |method, path: &str| {
        let reply = pass(&house, &rest, &request(method, path), b"")
            .err()
            .unwrap();
        let of = |name| one_header(&reply, name).map(str::to_owned);
        (reply.status, of("allow"), of("location"))
    };
    for (method, path, allow) in [
        (M::Patch, "/api/users", "GET"),
        (M::Put, "/api/me", "GET"),
        (M::Head, "/api/me", "GET"),
        (M::Options, "/api/me", "GET"),
        (M::Get, "/api/login", "POST"),
        (M::Put, "/api/profiles", "POST"),
        (M::Get, "/api/users/7", "DELETE"),
        (M::Get, "/api/profiles/1", "DELETE"),
        (M::Post, "/api/profiles/1/insurance/2/front", "PUT"),
        (M::Post, "/api/me/passkeys/3", "PATCH"),
        (M::Post, "/api/profiles/1/medications/reminders/3", "PUT"),
        (M::Post, "/api/profiles/1/calendar.ics", "GET, HEAD"),
        (M::Delete, "/api/profiles/1/documents/x/file", "GET"),
        (M::Get, "/api/sessions/revoke-others", "DELETE"),
        (M::Get, "/api/profiles/1/settings/reset", "PUT"),
        (M::Get, "/api/profiles/1/settings/visitWorkouts", "PUT"),
        (M::Post, "/api/profiles/1/settings/sections", "GET"),
        (M::Post, "/api/settings/install/about", "PUT"),
        (M::Get, "/api/settings/install/defaults/effects", "PUT"),
        (M::Post, "/api/settings/user/sections", "PUT"),
    ] {
        assert_eq!(
            lost(method, path),
            (405, Some(allow.to_owned()), None),
            "{path}"
        );
    }
    assert_eq!(
        answered(
            &pass(&house, &rest, &request(M::Put, "/api/me"), b"")
                .err()
                .unwrap()
        ),
        words(405, "Method Not Allowed")
    );
    for (method, path, to) in [
        (M::Get, "/api/me/", "http://localhost/api/me"),
        (M::Post, "/api/login/", "http://localhost/api/login"),
        (
            M::Delete,
            "/api/profiles/1//",
            "http://localhost/api/profiles/1",
        ),
        (
            M::Get,
            "/api/users/a b/",
            "http://localhost/api/users/a%20b",
        ),
    ] {
        assert_eq!(
            lost(method, path),
            (307, None, Some(to.to_owned())),
            "{path}"
        );
    }
    let mut req = request(M::Get, "/api/me/");
    req.query = Query(vec![
        ("a".to_owned(), "1 2".to_owned()),
        ("b".to_owned(), "&".to_owned()),
    ]);
    req.https = true;
    header(&mut req, "host", "nas.lan:8443");
    let reply = pass(&house, &rest, &req, b"").err().unwrap();
    assert_eq!(
        one_header(&reply, "location"),
        Some("https://nas.lan:8443/api/me?a=1%202&b=%26")
    );
    assert_eq!(lost(M::Get, "/api/nothing"), (404, None, None));
    assert_eq!(lost(M::Get, "/api/"), (404, None, None));
}

#[test]
fn a_refusal_under_api_has_the_api_s_headers() {
    let house = House::new("headers", Arc::default()).unwrap();
    let rest = Rest::default();
    let reply = pass(&house, &rest, &request(M::Get, "/api/me"), b"")
        .err()
        .unwrap();
    for (name, value) in [
        ("cache-control", "no-store"),
        ("x-frame-options", "DENY"),
        ("x-content-type-options", "nosniff"),
        ("referrer-policy", "no-referrer"),
        ("x-robots-tag", "noindex, nofollow"),
        ("content-disposition", "attachment; filename=\"api.json\""),
        ("content-type", "application/json"),
    ] {
        assert_eq!(one_header(&reply, name), Some(value), "{name}");
    }
    let mut made = Reply::json(200, &Value::Null);
    made.headers
        .insert("cache-control", "private, max-age=60".parse().unwrap());
    made.headers
        .insert("content-disposition", "inline".parse().unwrap());
    made.headers
        .insert("x-frame-options", "SAMEORIGIN".parse().unwrap());
    let made = guard::api_headers(made);
    assert_eq!(
        one_header(&made, "cache-control"),
        Some("private, max-age=60")
    );
    assert_eq!(one_header(&made, "content-disposition"), Some("inline"));
    assert_eq!(one_header(&made, "x-frame-options"), Some("SAMEORIGIN"));
}

/// A route of a test's own: an editor's create, which writes under the lock and answers 201
fn made(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    let call = ask.call(app);
    let held = app
        .desk
        .store()
        .read(|r| Ok::<_, StoreError>((call.still)(r)));
    match held.map_err(|_| refused(500, "the store"))? {
        Ok(()) => {
            let mut reply = Reply::json(201, &Value::Str("made".to_owned()));
            reply.out = Sent::Bytes(
                write(
                    &ask.sent,
                    Style {
                        ascii: false,
                        sort_keys: false,
                        compact: true,
                    },
                )
                .into(),
            );
            Ok(reply)
        }
        Err(ActionError::Denied(Denied::SignedOut)) => Err(refused(401, "signed out")),
        Err(ActionError::Denied(Denied::NoProfile)) => Err(refused(404, "no profile")),
        Err(ActionError::Denied(Denied::NeedsRole(_))) => Err(refused(403, "no role")),
        Err(ActionError::Denied(Denied::NotAdmin)) => Err(refused(403, "no admin")),
        Err(_) => Err(refused(500, "else")),
    }
}

static MADE: Route = Route {
    at: (M::Post, "/api/profiles/{pid}/edits"),
    gate: Gate::User,
    role: table::EDITOR,
    of: Of::Path,
    fresh: None,
    demo: Verdict::ReadOnly,
    updating: Verdict::ReadOnly,
    sharing: Verdict::Hidden,
    body: Body::Json,
    query: &[],
    shape: None,
    run: made,
    connected: false,
};

#[test]
fn what_let_a_request_in_is_asked_again_under_the_write_lock() {
    let house = House::new("lock", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = request(M::Post, EDITS);
    let run = |change: &dyn Fn()| {
        let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
        passed.route = Some(&MADE);
        change();
        answered(&guard::carry(
            &house.app,
            &rest,
            &req,
            &mut Bytes_::new(b""),
            passed,
        ))
    };
    let held = r#"{"event":1,"action":"hide","title":null,"t":null,"other":null,"k":null,"also":null,"rule":null}"#;
    assert_eq!(run(&|| {}), (201, held.to_owned()));
    let ended = run(&|| rest.ended.store(true, Ordering::SeqCst));
    assert_eq!(ended, words(401, "signed out"));
    rest.ended.store(false, Ordering::SeqCst);
    let lowered = run(&|| {
        house.remove(house.editor).unwrap();
        house.member(house.editor, Role::Viewer).unwrap();
    });
    assert_eq!(lowered, words(403, "no role"));
    house.remove(house.editor).unwrap();
    house.member(house.editor, Role::Editor).unwrap();
    assert_eq!(
        run(&|| house.remove(house.editor).unwrap()),
        words(404, "no profile")
    );
    // what an admin's route writes asks under the lock that they are one still
    house.member(house.editor, Role::Editor).unwrap();
    house.member(house.admin, Role::Editor).unwrap();
    let admin = |user| {
        rest.set(Some(Who::of(user)));
        let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
        passed.route = Some(&MADE);
        passed.let_in.admin = true;
        let mut body = Bytes_::new(b"");
        answered(&guard::carry(&house.app, &rest, &req, &mut body, passed))
    };
    assert_eq!(admin(house.editor), words(403, "no admin"));
    assert_eq!(admin(house.admin).0, 201);
    rest.ended.store(true, Ordering::SeqCst);
    assert_eq!(admin(house.admin), words(403, "no admin"));
}

#[test]
fn a_role_a_route_asks_itself_is_kept_with_the_request() {
    let house = House::new("may", Arc::default()).unwrap();
    let req = request(M::Post, "/api/profiles");
    let mut ask = Ask::new(&req, Default::default(), None);
    let profile = house.profile;
    let may = |ask: &mut Ask<'_>, need| {
        guard::may(&house.app, ask, profile, need).map_err(|fail| fail.status)
    };
    assert_eq!(may(&mut ask, Role::Viewer), Err(401));
    ask.who = Some(store::rows::login::Signed {
        session: 1,
        user: house.editor,
        name: "Made Up".to_owned(),
        admin: false,
    });
    assert_eq!(may(&mut ask, Role::Owner), Err(403));
    let missing = format!(
        "Role {{ user: UserId({}), profile: ProfileId({}), need: Owner, has: Some(Editor) }}",
        house.editor.0, profile.0
    );
    assert_eq!(ask.noted.map(|what| format!("{what:?}")), Some(missing));
    assert_eq!(may(&mut ask, Role::Editor), Ok(()));
    assert_eq!(ask.let_in.now().roles, vec![(profile, Role::Editor)]);
}

/// The recording's answers, and its table's lines
type Recorded = (Vec<Value>, Vec<Value>);

fn json(path: &str) -> Made<Value> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let text = fs::read_to_string(root.join(path))?;
    let options = Options {
        max_depth: 256,
        keep_decimals: false,
    };
    Ok(read(&text, &options)?.value)
}

fn list(value: &Value) -> &[Value] {
    match value {
        Value::Array(list) => list,
        _ => &[],
    }
}

fn field<'a>(value: &'a Value, name: &str) -> Option<&'a Value> {
    match value {
        Value::Object(fields) => fields.get(name),
        _ => None,
    }
}

fn text(value: Option<&Value>) -> &str {
    match value {
        Some(Value::Str(text)) => text,
        _ => "",
    }
}

fn compact(value: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    write(value, style)
}

fn recorded(scene: &str) -> Made<Recorded> {
    let folder = format!("tests/fixtures/recorded/http/scenes/{scene}");
    let answers = json(&format!("{folder}/answers.json"))?;
    let table = json(&format!("{folder}/table.json"))?;
    Ok((list(&answers).to_vec(), list(&table).to_vec()))
}

/// The status and body recorded under an answer's id
fn answer<'a>(recorded: &'a Recorded, id: &Value) -> Option<(u16, &'a Value)> {
    let found = recorded
        .0
        .iter()
        .find(|one| list(one).first() == Some(id))?;
    let [_, Value::Int(Int::Small(status)), _, body] = list(found) else {
        return None;
    };
    Some((u16::try_from(*status).ok()?, body))
}

/// Whether an answer is one the guard gives for who is asking
fn a_gate_s(status: u16, body: &Value) -> bool {
    let detail = text(field(body, "detail"));
    match status {
        401 => text(field(body, "code")) == "not_signed_in",
        403 => {
            let words = [
                "password_change_required",
                "two_factor_required",
                "admin_two_factor_required",
                "Only an admin can do that.",
            ];
            words.contains(&detail) || detail.starts_with("This needs the ")
        }
        404 => detail == "No such profile.",
        _ => false,
    }
}

/// Where the guard's verdict on one recorded request is not the recording's
fn held_to(
    house: &House,
    rest: &Rest,
    req: &Req,
    body: &[u8],
    expected: (u16, &Value),
) -> Option<String> {
    let reply = match pass(house, rest, req, body) {
        Ok(passed) => {
            // what is not in this version answers itself
            let off = passed.route.is_some_and(|route| route.connected);
            if !off {
                let wrong = a_gate_s(expected.0, expected.1);
                return wrong
                    .then(|| format!("passed, not {} {}", expected.0, compact(expected.1)));
            }
            guard::carry(&house.app, rest, req, &mut Bytes_::new(b""), passed)
        }
        Err(reply) => reply,
    };
    let (status, said) = answered(&reply);
    let body = if status == 422 {
        compact(expected.1)
    } else {
        said.clone()
    };
    ((status, &body) != (expected.0, &compact(expected.1))).then(|| {
        format!(
            "{status} {said}, not {} {}",
            expected.0,
            compact(expected.1)
        )
    })
}

#[test]
fn each_role_is_answered_as_recorded() {
    let house = House::new("recorded", Arc::default()).unwrap();
    let recording = recorded("ground").unwrap();
    let scene = json("tools/recorder/scenes/ground.json").unwrap();
    let admin = |step_due| {
        let mut who = Who::of(house.admin);
        who.admin = true;
        who.admin_step_due = step_due;
        who
    };
    let who = [
        None,
        Some(Who::of(house.viewer)),
        Some(Who::of(house.editor)),
        Some(Who::of(house.owner)),
        Some(admin(true)),
        Some(admin(false)),
    ];
    let rest = Rest::default();
    let mut wrong = Vec::new();
    let (mut steps, mut refusals) = (0, 0);
    let mut reached = std::collections::BTreeSet::new();
    for step in list(field(&scene, "steps").unwrap()) {
        let send = field(step, "send").unwrap();
        let method = text(field(send, "method"));
        let label = match text(field(step, "label")) {
            "" => format!("{method} {}", text(field(step, "route"))),
            label => label.to_owned(),
        };
        let line = recording
            .1
            .iter()
            .find(|line| text(list(line).first()) == label);
        let ids = list(line.unwrap()).get(1..).unwrap();
        assert_eq!(ids.len(), who.len(), "{label}");
        let path = text(field(send, "path")).replace("{pid}", "1");
        let (path, written) = path.split_once('?').unwrap_or((&path, ""));
        let mut req = request(method_of(method), path);
        req.query = query(written);
        let body = field(send, "json").map(compact).unwrap_or_default();
        if !body.is_empty() {
            header(&mut req, "content-type", "application/json");
        }
        steps += 1;
        for (who, id) in who.iter().zip(ids) {
            rest.set(*who);
            let expected = answer(&recording, id).unwrap();
            if a_gate_s(expected.0, expected.1) {
                refusals += 1;
                reached.insert(text(field(step, "route")).to_owned() + method);
            }
            let said = held_to(&house, &rest, &req, body.as_bytes(), expected);
            wrong.extend(said.map(|said| format!("{label} {:?}: {said}", who.map(|w| w.user))));
        }
    }
    assert!(wrong.is_empty(), "{} wrong: {wrong:#?}", wrong.len());
    assert!(steps > 400 && refusals > 1200, "{steps} {refusals}");
    // every row but those no one is refused at: the public ones, and the off ones
    let open = table::all()
        .filter(|route| route.gate == Gate::None)
        .count();
    assert!(
        reached.len() >= 337 - open - 2,
        "{} of 337, {open} open",
        reached.len()
    );
}

#[test]
fn a_gate_of_each_kind_is_answered_as_recorded() {
    let house = House::new("gates", Arc::default()).unwrap();
    let recording = recorded("gates").unwrap();
    let rest = Rest::default();
    let mut wrong = Vec::new();
    for line in &recording.1 {
        let label = text(list(line).first());
        let (asked, account) = label.split_once(" as ").unwrap();
        let (method, path) = asked.split_once(' ').unwrap();
        let mut who = Who::of(house.stranger);
        who.password_due = account == "must-change";
        who.second_step_due = account == "no-second-step";
        rest.set(Some(who));
        let expected = answer(&recording, list(line).get(1).unwrap()).unwrap();
        let req = request(method_of(method), path);
        let said = held_to(&house, &rest, &req, b"", expected);
        wrong.extend(said.map(|said| format!("{label}: {said}")));
    }
    assert_eq!(recording.1.len(), 6);
    assert!(wrong.is_empty(), "{wrong:#?}");
}

#[test]
fn half_a_pair_does_not_stop_the_count_of_levels() {
    let house = House::new("surrogate", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let req = request(M::Post, "/api/logout");
    let status = |bytes: &[u8]| said(&house, &rest, &req, bytes).0;
    let nested = |inner: &[u8]| {
        let open = b"[".repeat(101);
        let close = b"]".repeat(101);
        [open.as_slice(), inner, close.as_slice()].concat()
    };
    assert_eq!(status(&nested(b"\"\xED\xA0\x80\"")), 400);
    assert_eq!(status(&nested(b"\xED\xBF\xBF")), 400);
    // what is no text at all is left to the reader
    assert_ne!(status(&nested(b"\xED\x20\x80")), 400);
    for (size, big) in [(2, false), (2, true), (4, false), (4, true)] {
        let units = "["
            .repeat(101)
            .chars()
            .map(u32::from)
            .chain([0xD800])
            .collect::<Vec<u32>>();
        let bytes: Vec<u8> = units
            .into_iter()
            .flat_map(|unit| {
                let mut unit: Vec<u8> = unit.to_le_bytes().into_iter().take(size).collect();
                if big {
                    unit.reverse();
                }
                unit
            })
            .collect();
        assert_eq!(status(&bytes), 400, "{size} {big}");
        // and half a pair is no level itself
        let one_less = bytes.get(size..).unwrap_or_default();
        assert_ne!(status(one_less), 400, "{size} {big}");
    }
}

/// Where a request for `path` is sent on to, and the answer's status
fn sent_on(house: &House, rest: &Rest, req: &Req) -> (u16, Option<String>) {
    let Err(reply) = pass(house, rest, req, b"") else {
        return (0, None);
    };
    let to = one_header(&reply, "location").map(str::to_owned);
    (reply.status, to)
}

#[test]
fn a_redirect_escapes_its_path_and_takes_no_name_it_can_t() {
    let house = House::new("redirect", Arc::default()).unwrap();
    let rest = Rest::default();
    let mut req = request(M::Delete, "/api/users/1?x#y\\z/");
    let to = Some("http://localhost/api/users/1%3Fx%23y%5Cz".to_owned());
    assert_eq!(sent_on(&house, &rest, &req), (307, to));
    req.path = "/api/me/".to_owned();
    req.method = M::Get;
    for host in [
        "nas.lan",
        "NAS.lan:0080",
        "[::1]:65535",
        "[v1.a:b]",
        "a_b~!$&'()*+,;=%-",
    ] {
        header(&mut req, "host", host);
        let to = sent_on(&house, &rest, &req).1.unwrap_or_default();
        assert!(to.ends_with("/api/me") && to.len() > 14, "{host}: {to}");
        assert!(!to.contains("192.0.2.1"), "{host}: {to}");
    }
    let odd = [
        "evil.example/x",
        "a b",
        "[evil.example]",
        "nas.lan:65536",
        "nas.lan:x",
        "a@b",
        "[::1",
        "[12345::]",
        "",
    ];
    for (reached, https, expected) in [
        ("192.0.2.1:8000", false, "http://192.0.2.1:8000/api/me"),
        ("192.0.2.1:80", false, "http://192.0.2.1/api/me"),
        ("192.0.2.1:443", true, "https://192.0.2.1/api/me"),
        ("192.0.2.1:80", true, "https://192.0.2.1:80/api/me"),
        (
            "[2001:db8::1]:8000",
            false,
            "http://[2001:db8::1]:8000/api/me",
        ),
    ] {
        *locked(&rest.reached) = reached.parse().ok();
        req.https = https;
        for host in odd {
            header(&mut req, "host", host);
            let to = Some(expected.to_owned());
            assert_eq!(sent_on(&house, &rest, &req), (307, to), "{host}");
        }
    }
    // with no address known, the path alone
    *locked(&rest.reached) = None;
    let to = Some("/api/me".to_owned());
    assert_eq!(sent_on(&house, &rest, &req), (307, to));
}

#[test]
fn a_long_name_is_cut_for_the_log() {
    let house = House::new("cut", Arc::default()).unwrap();
    let rest = Rest::default();
    origins(&house, r#"["https://health.example.test"]"#);
    let long = |n: usize| "a".repeat(n);
    let mut req = request(M::Get, &format!("/api/{}", long(300)));
    header(&mut req, "host", &format!("{}.example", long(300)));
    assert_eq!(said(&house, &rest, &req, b"").0, 400);
    let expected = format!("Host({:?}, {:?})", long(200), format!("/api/{}", long(195)));
    assert_eq!(locked(&rest.notes).last(), Some(&expected));
    let mut req = request(M::Post, "/api/logout");
    header(&mut req, "origin", &format!("https://{}", long(300)));
    assert_eq!(said(&house, &rest, &req, b"").0, 403);
    let expected = format!("CrossSite(\"https://{}\")", long(192));
    assert_eq!(locked(&rest.notes).last(), Some(&expected));
}

#[test]
fn a_role_that_can_t_be_read_lets_no_one_in() {
    let house = House::new("spoiled", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    house.spoil_role(house.editor).unwrap();
    let unread = words(
        503,
        "Your access couldn't be read just now, so nothing was done. Try again.",
    );
    assert_eq!(of(&house, &rest, M::Get, "/api/profiles/1/edits"), unread);
    assert_eq!(said(&house, &rest, &request(M::Post, EDITS), EDIT), unread);
}

#[test]
fn a_store_that_is_busy_is_said_as_0_4_2_says_it() {
    let house = House::new("busy", Arc::default()).unwrap();
    let req = request(M::Post, "/api/profiles");
    let mut ask = Ask::new(&req, Default::default(), None);
    ask.who = Some(store::rows::login::Signed {
        session: 1,
        user: house.editor,
        name: "Made Up".to_owned(),
        admin: false,
    });
    // every reading connection in use, by this thread itself
    let store = house.app.desk.store();
    let busy = store.read(|_| {
        store.read(|_| {
            store.read(|_| {
                store.read(|_| {
                    Ok::<_, StoreError>(guard::may(
                        &house.app,
                        &mut ask,
                        house.profile,
                        Role::Viewer,
                    ))
                })
            })
        })
    });
    let refused = busy.unwrap().err().unwrap();
    assert_eq!(refused.retry, Some(5));
    assert_eq!(
        answered(&refused.reply()),
        words(503, "Something else is being saved. Try again in a moment.")
    );
}

#[test]
fn sessions_that_can_t_be_asked_are_not_taken_for_none() {
    let house = House::new("broken", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    rest.broken.store(true, Ordering::SeqCst);
    assert_eq!(of(&house, &rest, M::Get, "/api/me"), words(503, "sessions"));
}

#[test]
fn the_sharing_port_holds_a_change_to_its_own_address() {
    let house = House::new("sharing-change", Arc::default()).unwrap();
    origins(&house, r#"["https://health.example.test"]"#);
    let rest = Rest {
        sharing: "https://share.example.test".to_owned(),
        ..Rest::default()
    };
    let ask = |method, path: &str, name: &'static str, value: &str| {
        let mut req = request(method, path);
        req.listener = Listener::Sharing;
        header(&mut req, "host", "share.example.test");
        header(&mut req, name, value);
        said(&house, &rest, &req, EDIT).0
    };
    let view = "/api/share/view";
    for (origin, status) in [
        ("https://share.example.test", 0),
        ("https://health.example.test", 403),
        ("https://elsewhere.example.net", 403),
    ] {
        assert_eq!(ask(M::Post, view, "origin", origin), status, "{origin}");
    }
    assert_eq!(ask(M::Post, view, "content-length", "1024"), 0);
    assert_eq!(ask(M::Post, view, "content-length", "1025"), 413);
    for method in [M::Post, M::Delete, M::Options] {
        assert_eq!(ask(method, "/robots.txt", "x-sanguity", "1"), 404);
    }
}

#[test]
fn the_demo_counts_what_the_api_is_asked() {
    let house = House::new("counted", Arc::default()).unwrap();
    let rest = Rest {
        demo: true,
        ..Rest::signed_in(Who::of(house.viewer))
    };
    let preview = table::all()
        .find(|route| route.demo == Verdict::Preview && route.at.1.matches('{').count() == 1)
        .unwrap();
    let path = preview.at.1.replace("{pid}", "1");
    let from = request(M::Get, "/").ip;
    let passed = pass(&house, &rest, &request(preview.at.0, &path), EDIT)
        .ok()
        .unwrap();
    assert!(passed.preview);
    assert_eq!(*locked(&rest.counted), vec![(from, true)]);
    let passed = pass(&house, &rest, &request(M::Get, "/api/me"), b"")
        .ok()
        .unwrap();
    assert!(!passed.preview);
    assert_eq!(locked(&rest.counted).last(), Some(&(from, false)));
    assert_eq!(said(&house, &rest, &request(M::Get, "/"), b"").0, 0);
    assert_eq!(locked(&rest.counted).len(), 2);
}

#[test]
fn which_refusals_have_the_api_s_headers() {
    let freeze = Arc::new(Switch::default());
    let house = House::new("which", Arc::clone(&freeze)).unwrap();
    origins(&house, r#"["https://health.example.test"]"#);
    let rest = Rest::signed_in(Who::of(house.owner));
    let has = |rest: &Rest, req: &Req| {
        let reply = pass(&house, rest, req, EDIT).err().unwrap();
        one_header(&reply, "x-frame-options").is_some()
    };
    let demo = Rest {
        demo: true,
        ..Rest::default()
    };
    assert!(has(&demo, &request(M::Post, "/api/me/password")));
    assert!(has(&rest, &request(M::Put, "/api/me")));
    *locked(&freeze.to) = Some("9.9.9".to_owned());
    assert!(has(&rest, &request(M::Post, "/api/users")));
    *locked(&freeze.to) = None;
    let mut req = request(M::Get, "/api/me");
    header(&mut req, "host", "rebind.example.net");
    assert!(!has(&rest, &req));
    let mut req = request(M::Post, "/api/logout");
    header(&mut req, "x-sanguity", "0");
    assert!(!has(&rest, &req));
}

#[test]
fn a_role_the_guard_refuses_is_logged() {
    let house = House::new("logged", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.viewer));
    assert_eq!(said(&house, &rest, &request(M::Post, EDITS), EDIT).0, 403);
    let expected = format!(
        "Role {{ user: UserId({}), profile: ProfileId({}), need: Editor, has: Some(Viewer) }}",
        house.viewer.0, house.profile.0
    );
    assert_eq!(*locked(&rest.notes), vec![expected]);
}

#[test]
fn a_connected_source_s_route_asks_the_second_step() {
    let house = House::new("connected", Arc::default()).unwrap();
    let mut who = Who::of(house.owner);
    who.second_step_due = true;
    let rest = Rest::signed_in(who);
    let path = "/api/profiles/1/connections";
    assert!(table::find(M::Get, path).is_some_and(|(route, _)| route.connected));
    assert_eq!(
        of(&house, &rest, M::Get, path),
        words(403, "two_factor_required")
    );
}

/// Runs `route` behind the guard, as the request for an editor's save was let in
fn behind(house: &House, rest: &Rest, route: &'static Route) -> (u16, String) {
    let req = request(M::Post, EDITS);
    let Ok(mut passed) = pass(house, rest, &req, EDIT) else {
        return (0, String::new());
    };
    passed.route = Some(route);
    let mut body = Bytes_::new(b"");
    answered(&guard::carry(&house.app, rest, &req, &mut body, passed))
}

/// A route of a test's own, made as [`MADE`] is
const fn of_run(run: table::Run) -> Route {
    Route {
        at: (M::Post, "/api/profiles/{pid}/edits"),
        gate: Gate::User,
        role: table::EDITOR,
        of: Of::Path,
        fresh: None,
        demo: Verdict::ReadOnly,
        updating: Verdict::ReadOnly,
        sharing: Verdict::Hidden,
        body: Body::Json,
        query: &[],
        shape: None,
        run,
        connected: false,
    }
}

#[test]
fn access_that_ended_under_the_lock_is_logged() {
    static ROUTE: Route = of_run(made);
    let house = House::new("lock-logged", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = request(M::Post, EDITS);
    let passed = pass(&house, &rest, &req, EDIT).ok();
    let mut passed = passed.unwrap();
    passed.route = Some(&ROUTE);
    house.remove(house.editor).unwrap();
    let mut body = Bytes_::new(b"");
    guard::carry(&house.app, &rest, &req, &mut body, passed);
    let role = format!(
        "Role {{ user: UserId({}), profile: ProfileId({}), need: Editor, has: None }}",
        house.editor.0, house.profile.0
    );
    assert_eq!(*locked(&rest.notes), vec![role]);
    // an admin's, whichever way it ended
    house.member(house.editor, Role::Editor).unwrap();
    locked(&rest.notes).clear();
    let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
    passed.route = Some(&ROUTE);
    passed.let_in.admin = true;
    guard::carry(&house.app, &rest, &req, &mut body, passed);
    let admin = format!("Admin(UserId({}), \"admin\")", house.editor.0);
    assert_eq!(*locked(&rest.notes), vec![admin]);
}

#[test]
fn what_can_t_be_told_under_the_lock_is_not_accepted_for_an_admin() {
    static ROUTE: Route = of_run(breaks);
    fn breaks(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.admin();
        made(app, ask)
    }
    let house = House::new("untold", Arc::default()).unwrap();
    house.member(house.admin, Role::Editor).unwrap();
    let rest = Rest::signed_in(Who::of(house.admin));
    let req = request(M::Post, EDITS);
    let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
    passed.route = Some(&ROUTE);
    rest.broken.store(true, Ordering::SeqCst);
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(answered(&reply), words(500, "else"));
}

/// The signed-in person's membership goes, as a route's own write would have it
fn leaves(app: &App, ask: &mut Ask<'_>) {
    let user = ask.who.as_ref().map_or(0, |who| who.user.0);
    let profile = ask.profile.unwrap_or(store::rows::ProfileId(0));
    let gone = app.desk.store().write(
        |_| Ok::<_, StoreError>(()),
        |w| store::rows::people::memberships::delete(w, profile, user).map(|_| ()),
    );
    assert!(gone.is_ok(), "not removed");
}

#[test]
fn what_a_route_adds_is_asked_under_the_lock() {
    fn looks(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        let profile = store::rows::ProfileId(1);
        guard::may(app, ask, profile, Role::Owner)?;
        leaves(app, ask);
        made(app, ask)
    }
    fn admins(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.admin();
        made(app, ask)
    }
    static LOOKS: Route = of_run(looks);
    static ADMINS: Route = of_run(admins);
    let house = House::new("added", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    assert_eq!(behind(&house, &rest, &LOOKS), words(404, "no profile"));
    assert_eq!(
        behind_editor(&house, &rest, &ADMINS),
        words(403, "no admin")
    );
}

/// [`behind`] for the editor
fn behind_editor(house: &House, rest: &Rest, route: &'static Route) -> (u16, String) {
    rest.set(Some(Who::of(house.editor)));
    behind(house, rest, route)
}

#[test]
fn what_a_route_takes_off_itself_is_not_asked_again() {
    fn left(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        leaves(app, ask);
        ask.let_in.forget();
        made(app, ask)
    }
    fn asks_anew(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.forget();
        let profile = store::rows::ProfileId(1);
        guard::may(app, ask, profile, Role::Editor)?;
        leaves(app, ask);
        made(app, ask)
    }
    fn asks_less(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.forget();
        let profile = store::rows::ProfileId(1);
        guard::may(app, ask, profile, Role::Viewer)?;
        let user = ask.who.as_ref().map_or(0, |who| who.user.0);
        leaves(app, ask);
        let new = store::rows::people::memberships::New {
            user_id: user,
            role: Role::Viewer,
        };
        let lowered = app.desk.store().write(
            |_| Ok::<_, StoreError>(()),
            |w| store::rows::people::memberships::insert(w, profile, &new).map(|_| ()),
        );
        assert!(lowered.is_ok(), "not lowered");
        made(app, ask)
    }
    fn admin_anew(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.forget();
        ask.let_in.admin();
        made(app, ask)
    }
    fn no_admin_left(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        ask.let_in.admin();
        ask.let_in.forget();
        let profile = store::rows::ProfileId(1);
        guard::may(app, ask, profile, Role::Editor)?;
        made(app, ask)
    }
    static LESS: Route = of_run(asks_less);
    static ADMIN_ANEW: Route = of_run(admin_anew);
    static NO_ADMIN_LEFT: Route = of_run(no_admin_left);
    static LEFT: Route = of_run(left);
    static ANEW: Route = of_run(asks_anew);
    let house = House::new("forgot", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    assert_eq!(behind(&house, &rest, &LEFT).0, 201);
    house.member(house.editor, Role::Editor).unwrap();
    assert_eq!(behind(&house, &rest, &ANEW), words(404, "no profile"));
    // what was taken off stays off once the route asks again
    house.member(house.editor, Role::Editor).unwrap();
    assert_eq!(behind(&house, &rest, &LESS).0, 201);
    house.remove(house.editor).unwrap();
    house.member(house.editor, Role::Editor).unwrap();
    // an admin asked for once the rest is taken off is asked under the lock
    let no_admin = words(403, "no admin");
    assert_eq!(behind(&house, &rest, &ADMIN_ANEW), no_admin);
    // and one taken off is not
    assert_eq!(behind(&house, &rest, &NO_ADMIN_LEFT).0, 201);
    house.remove(house.editor).unwrap();
    // an account that removed itself has no session either
    house.member(house.editor, Role::Editor).unwrap();
    let req = request(M::Post, EDITS);
    let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
    passed.route = Some(&LEFT);
    rest.ended.store(true, Ordering::SeqCst);
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(reply.status, 201);
}

#[test]
fn a_change_is_counted_while_its_route_runs() {
    fn counts(app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        let busy = app.freeze.busy().join(",");
        Ok(Reply::json(200, &Value::Str(busy)))
    }
    static COUNTS: Route = of_run(counts);
    let house = House::new("counts", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let during = behind(&house, &rest, &COUNTS);
    assert_eq!(during, (200, "\"a change being saved\"".to_owned()));
    assert!(house.app.freeze.busy().is_empty());
}

#[test]
fn a_route_that_looks_its_profile_up_is_seen_to_ask() {
    fn forgets(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        Ok(Reply::json(200, &Value::Null))
    }
    fn refuses(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        Err(refused(404, "none"))
    }
    fn asks(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
        guard::may(app, ask, store::rows::ProfileId(1), Role::Viewer)?;
        ask.let_in.forget();
        Ok(Reply::json(200, &Value::Null))
    }
    const fn looking(run: table::Run) -> Route {
        let mut route = of_run(run);
        route.of = Of::Route;
        route
    }
    static FORGETS: Route = looking(forgets);
    static REFUSES: Route = looking(refuses);
    static ASKS: Route = looking(asks);
    let house = House::new("unasked", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    for route in [&REFUSES, &ASKS] {
        behind(&house, &rest, route);
        assert!(locked(&rest.notes).is_empty());
    }
    behind(&house, &rest, &FORGETS);
    assert_eq!(
        *locked(&rest.notes),
        vec!["Unasked(\"/api/profiles/{pid}/edits\")".to_owned()]
    );
}

/// A row, and what makes a house in which an admin's request to it is answered below 300
type Scene = (M, &'static str, fn(&House));

/// The scene of each row that looks its profile up itself
const SCENES: &[Scene] = &[];

/// Such rows whose routes aren't written yet, each with the scene to give it in [`SCENES`] once it is
const NOT_YET: &[(M, &str, &str)] = &[(
    M::Delete,
    "/api/settings/install/demo",
    "a demo profile that the admin owns",
)];

#[test]
fn every_route_that_looks_its_profile_up_is_run_and_seen_to_ask() {
    let rows: Vec<_> = table::all()
        .filter(|route| route.of == Of::Route)
        .map(|route| route.at)
        .collect();
    let scened = SCENES.iter().map(|&(method, path, _)| (method, path));
    let waiting = NOT_YET.iter().map(|&(method, path, _)| (method, path));
    let listed: Vec<_> = scened.chain(waiting).collect();
    assert_eq!(
        listed.len(),
        rows.len(),
        "a row in neither list, or in both"
    );
    for (number, at) in rows.into_iter().enumerate() {
        assert!(listed.contains(&at), "{at:?} has no scene");
        let house = House::new(&format!("scene-{number}"), Arc::default()).unwrap();
        let mut who = Who::of(house.admin);
        who.admin = true;
        let rest = Rest::signed_in(who);
        let scene = SCENES.iter().find(|(m, path, _)| (*m, *path) == at);
        if let Some((_, _, scene)) = scene {
            scene(&house);
        }
        let req = request(at.0, at.1);
        let reply = guard::answer(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
        if scene.is_some() {
            assert!(reply.status < 300, "{at:?} answered {}", reply.status);
            assert!(locked(&rest.notes).is_empty(), "{at:?} asked no role");
        } else {
            let later = Fail::later().reply();
            assert_eq!(answered(&reply), answered(&later), "{at:?} wants a scene");
        }
    }
}

#[test]
fn the_public_addresses_are_kept_for_two_seconds() {
    let mut house = House::new("names", Arc::default()).unwrap();
    assert_eq!(guard::Names::default().keep(), Duration::from_secs(2));
    // longer than a test takes, so that what is kept is still kept
    house.app.names = Arc::new(guard::Names::kept_for(Duration::from_secs(3600)));
    let rest = Rest::default();
    let to = |house: &House, host: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        said(house, &rest, &req, b"").0
    };
    // written past the actions, so nothing says it changed
    let written = |house: &House, text: &str| {
        let saved = house.write(|w| {
            let set = settings::Set {
                key: "host.publicOrigins",
                value: settings::Value::Plain(text),
                changed: 0,
                changed_by: None,
            };
            settings::set_install(w, &set)
        });
        assert!(saved.is_ok(), "the row wasn't saved");
    };
    written(&house, r#"["https://health.example.test"]"#);
    assert_eq!(to(&house, "rebind.example.net"), 400);
    written(&house, r#"["https://rebind.example.net"]"#);
    assert_eq!(to(&house, "rebind.example.net"), 400);
    // kept for no time, they are read again
    house.app.names = Arc::new(guard::Names::kept_for(Duration::ZERO));
    assert_eq!(to(&house, "rebind.example.net"), 0);
    written(&house, r#"["https://health.example.test"]"#);
    assert_eq!(to(&house, "rebind.example.net"), 400);
    // none read before and the row unreadable: not kept, so it counts the moment it reads again
    house.app.names.forget();
    let house = House::new("names-unread", Arc::default()).unwrap();
    let write = |text: &str| {
        let saved = house.write(|w| {
            let set = settings::Set {
                key: "host.publicOrigins",
                value: settings::Value::Plain(text),
                changed: 0,
                changed_by: None,
            };
            settings::set_install(w, &set)
        });
        assert!(saved.is_ok(), "the row wasn't saved");
    };
    let to = |host: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        said(&house, &rest, &req, b"").0
    };
    write("\"not a list");
    assert_eq!(to("health.example.test"), 400);
    write(r#"["https://health.example.test"]"#);
    assert_eq!(to("health.example.test"), 0);
}

#[test]
fn a_saved_setting_drops_what_is_kept() {
    let house = House::new("dropped", Arc::default()).unwrap();
    let rest = Rest::default();
    let to = |host: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        said(&house, &rest, &req, b"").0
    };
    let save = |address: &str| {
        let still = |_: &store::tx::Read<'_>| Ok::<_, ActionError>(());
        let call = Call {
            by: By::Program(System::CommandLine),
            still: &still,
            now: (house.app.now)(),
            zone: &house.app.zone,
        };
        let list = Value::Array(vec![Value::Str(address.to_owned())]);
        let done = actions::settings::set(
            &house.app.desk,
            &call,
            Whose::Install,
            "host.publicOrigins",
            &list,
            Was::default(),
        );
        assert!(done.is_ok(), "not saved: {:?}", done.err());
    };
    save("https://health.example.test");
    assert_eq!(to("rebind.example.net"), 400);
    save("https://rebind.example.net");
    assert_eq!(to("rebind.example.net"), 0);
}

#[test]
fn addresses_that_were_read_before_are_not_kept() {
    let wait = Duration::from_millis(20);
    let mut house = House::waiting("names-older", Arc::default(), wait).unwrap();
    house.app.names = Arc::new(guard::Names::kept_for(Duration::from_secs(3600)));
    let rest = Rest::default();
    let to = |host: &str| {
        let mut req = request(M::Get, "/api/healthz");
        header(&mut req, "host", host);
        said(&house, &rest, &req, b"").0
    };
    origins(&house, r#"["https://health.example.test"]"#);
    assert_eq!(to("health.example.test"), 0);
    origins(&house, r#"["https://new.example.test"]"#);
    // with each of the four reading connections in use, the settings can't be read
    let store = house.app.desk.store();
    let held = |f: &dyn Fn()| {
        let read = store.read(|_| {
            f();
            Ok::<_, StoreError>(())
        });
        assert!(read.is_ok(), "not read");
    };
    held(&|| {
        held(&|| {
            held(&|| {
                held(&|| {
                    assert_eq!(to("health.example.test"), 0);
                    assert_eq!(to("new.example.test"), 400);
                });
            });
        });
    });
    assert_eq!(to("new.example.test"), 0);
    assert_eq!(to("health.example.test"), 400);
}

/// The refusal of a request, as its status and the place and kind of each thing its shape found
fn found(house: &House, rest: &Rest, req: &Req, body: &[u8]) -> (u16, Vec<String>) {
    let (status, said) = said(house, rest, req, body);
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    let said = read(&said, &options).map(|read| read.value);
    let Ok(Value::Object(said)) = said else {
        return (status, Vec::new());
    };
    let Some(Value::Array(all)) = said.get("detail") else {
        return (status, Vec::new());
    };
    let written = |value: Option<&Value>| value.map(compact).unwrap_or_default();
    let found = all.iter().filter_map(|one| match one {
        Value::Object(one) => Some(written(one.get("loc")) + &written(one.get("type"))),
        _ => None,
    });
    (status, found.collect())
}

#[test]
fn depth_is_counted_whatever_the_body_says_it_is_and_before_anyone_is_looked_for() {
    let house = House::new("deep-first", Arc::default()).unwrap();
    let rest = Rest::default();
    let deep = [b"[".repeat(101), b"]".repeat(101)].concat();
    let nested = words(400, "That request is nested too deeply to be read.");
    for kind in ["application/json", "text/plain"] {
        let mut req = request(M::Post, EDITS);
        header(&mut req, "content-type", kind);
        assert_eq!(said(&house, &rest, &req, &deep), nested, "{kind}");
    }
    assert_eq!(*locked(&rest.looked), 0);
}

#[test]
fn who_is_signed_in_is_said_before_what_the_address_holds() {
    let house = House::new("signed-first", Arc::default()).unwrap();
    let rest = Rest::default();
    let path = "/api/profiles/abc/edits";
    for method in [M::Get, M::Post] {
        let (status, said) = said(&house, &rest, &request(method, path), EDIT);
        assert_eq!(status, 401, "{said}");
    }
    // a route that asks for no session says what it found of the number
    let feed = request(M::Get, "/api/profiles/abc/calendar.ics");
    let no_number = r#"["path","pid"]"int_parsing""#.to_owned();
    assert_eq!(
        found(&house, &rest, &feed, b""),
        (422, vec![no_number.clone()])
    );
    // and once signed in, the shape comes before the role
    rest.set(Some(Who::of(house.stranger)));
    let req = request(M::Get, path);
    assert_eq!(found(&house, &rest, &req, b""), (422, vec![no_number]));
}

#[test]
fn a_shape_says_the_path_then_the_query_then_the_body() {
    let house = House::new("shape-order", Arc::default()).unwrap();
    let mut who = Who::of(house.stranger);
    who.admin = false;
    let rest = Rest::signed_in(who);
    let mut req = request(M::Patch, "/api/profiles/x/labmaps/y");
    req.query = query("records=z");
    let (status, places) = found(&house, &rest, &req, br#"{"target":1}"#);
    let expected = [
        r#"["path","pid"]"int_parsing""#,
        r#"["path","mid"]"int_parsing""#,
        r#"["query","records"]"bool_parsing""#,
        r#"["body","target"]"string_type""#,
    ];
    assert_eq!(
        (status, places),
        (422, expected.map(str::to_owned).to_vec())
    );
}

/// A route of a test's own that answers with what was held of the address
fn shows(_app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    let held = [&ask.path, &ask.query].map(|held| Value::Object(held.clone()));
    Ok(Reply::json(200, &Value::Array(held.to_vec())))
}

#[test]
fn a_route_is_given_the_path_and_the_query_as_they_were_held() {
    static SHOWS: Route = of_run(shows);
    let house = House::new("held", Arc::default()).unwrap();
    house.member(house.admin, Role::Viewer).unwrap();
    let mut who = Who::of(house.admin);
    who.admin = true;
    let rest = Rest::signed_in(who);
    let mut req = request(M::Post, "/api/labmaps/undo/007");
    req.query = query("profile=%201&profile=+1");
    let mut passed = pass(&house, &rest, &req, b"").ok().unwrap();
    assert_eq!(passed.profile, Some(house.profile));
    passed.route = Some(&SHOWS);
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(
        answered(&reply),
        (200, r#"[{"cid":7},{"profile":1}]"#.to_owned())
    );
}

#[test]
fn a_profile_s_number_no_row_can_have_is_not_found() {
    let house = House::new("past", Arc::default()).unwrap();
    let mut who = Who::of(house.admin);
    who.admin = true;
    let rest = Rest::signed_in(who);
    let past = "99999999999999999999";
    let none = words(404, "Not found.");
    let mut req = request(M::Delete, "/api/labmaps/1");
    req.query = query(&format!("profile={past}"));
    assert_eq!(said(&house, &rest, &req, b""), none);
    let req = request(M::Put, "/api/me/notify");
    assert_eq!(said(&house, &rest, &req, &choice(past)), none);
    let req = request(M::Get, &format!("/api/profiles/{past}/edits"));
    assert_eq!(said(&house, &rest, &req, b""), none);
}

#[test]
fn an_add_takes_as_many_files_as_the_server_s_setting_says() {
    let mut house = House::new("files", Arc::default()).unwrap();
    let file = house.data.join("server-settings.json");
    fs::write(file, r#"{"good":{"UPLOAD_MAX_FILES":3}}"#).unwrap();
    let places = Places {
        data: house.data.clone(),
    };
    let environment = Arc::new(Environment::of([("SANGUITY_DATA", "unused")]));
    house.app.settings = Arc::new(Settings::open(&places, &environment));
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = request(M::Post, "/api/profiles/1/documents/add");
    let three = br#"{"upload":1,"files":["a","b","c"]}"#;
    assert_eq!(said(&house, &rest, &req, three), (0, String::new()));
    let four = br#"{"upload":1,"files":["a","b","c","d"]}"#;
    let refused = (422, vec![r#"["body","files"]"value_error""#.to_owned()]);
    assert_eq!(found(&house, &rest, &req, four), refused);
    // with the shape's other refusals, before the role
    rest.set(Some(Who::of(house.stranger)));
    assert_eq!(found(&house, &rest, &req, four), refused);
}

/// A route that meets an error of the store that isn't its caller's
fn damaged(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Err(StoreError::Damaged.into())
}

/// A route whose write reaches a database that is only read
fn writes(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Err(StoreError::ReadOnly.into())
}

/// The log's line of an error, without the place's line number
fn failed(rest: &Rest, kind: &str) -> bool {
    let start = format!("Failed {{ kind: {kind:?}, place: \"server/tests/");
    let notes = locked(&rest.notes);
    notes.len() == 1 && notes.iter().all(|note| note.starts_with(&start))
}

#[test]
fn an_error_that_isn_t_the_caller_s_is_told_to_the_log_and_not_to_the_page() {
    static DAMAGED: Route = of_run(damaged);
    let house = House::new("told", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let answer = (500, "Internal Server Error".to_owned());
    assert_eq!(behind(&house, &rest, &DAMAGED), answer);
    assert!(failed(&rest, "StoreError::Damaged"), "{:?}", rest.notes);
}

#[test]
fn the_demo_answers_a_write_that_reached_its_database_as_its_own() {
    static WRITES: Route = of_run(writes);
    let house = House::new("demo-write", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = request(M::Post, EDITS);
    let run = |mode| {
        locked(&rest.notes).clear();
        let mut passed = pass(&house, &rest, &req, EDIT).ok().unwrap();
        passed.route = Some(&WRITES);
        passed.mode = mode;
        let mut body = Bytes_::new(b"");
        answered(&guard::carry(&house.app, &rest, &req, &mut body, passed))
    };
    let demo = (
        403,
        r#"{"detail":"This is a read-only demo: nothing you change is saved.","code":"demo_read_only"}"#
            .to_owned(),
    );
    assert_eq!(run(Mode::Demo), demo);
    assert!(failed(&rest, "StoreError::ReadOnly"), "{:?}", rest.notes);
    assert_eq!(run(Mode::Normal), (500, "Internal Server Error".to_owned()));
    // and so before the route, where the session is looked for
    let seen = Rest {
        demo: true,
        ..Rest::signed_in(Who::of(house.editor))
    };
    seen.unwritable.store(true, Ordering::SeqCst);
    let read = request(M::Get, "/api/profiles/1/labmaps");
    assert_eq!(said(&house, &seen, &read, b""), demo);
    assert_eq!(locked(&seen.notes).len(), 1);
}
