//! A create sent twice is made once: the same again is answered with the first's reply while its sender may still do
//! what let the first in, and what is remembered is bounded

mod common;

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::Duration;

use common::{Bytes_, EDIT, House, Made, NOW, Rest, Who, answered, header, request, words};
use http::HeaderValue;
use pycompat::date::DateTime;
use pycompat::json::Value;
use server::app::App;
use server::fail::Fail;
use server::http::reply::{Reply, Sent};
use server::http::req::{M, Req};
use server::table::guard;
use server::table::once::{Begin, Key, Let, Limits, Once, StillIn};
use server::table::{self, Ask, Body, Gate, Of, Route, Verdict};
use store::rows::UserId;
use store::rows::login::TokenHash;
use store::rows::people::{Role, users};

struct Says(bool);

impl StillIn for Says {
    fn still(&self, _let_in: &Let) -> bool {
        self.0
    }
}

fn sent(path: &str, once: &str) -> Req {
    let mut req = request(M::Post, path);
    header(&mut req, "x-sanguity-once", once);
    req
}

fn key(user: i64, session: &str, path: &str, once: &str) -> Option<Key> {
    let token = TokenHash::stored(session);
    Key::of(&sent(path, once), UserId(user), &token)
}

fn created(text: &str) -> Reply {
    let mut reply = Reply::json(201, &Value::Str(text.to_owned()));
    let rev = HeaderValue::from_static("4");
    reply.headers.insert("x-records-rev", rev);
    reply
}

/// What `begin` says: the repeat's answer, or the word for the rest
fn asked(once: &Once, key: Key, now: i64, still: bool) -> String {
    match once.begin(key, now, &Says(still)) {
        Begin::Run(_) => "run".to_owned(),
        Begin::Repeat(reply) => answered(&reply).1,
        Begin::AsSent => "as sent".to_owned(),
        Begin::Busy => "busy".to_owned(),
    }
}

fn keep(once: &Once, key: Key, reply: &Reply, now: i64) -> bool {
    let Begin::Run(ticket) = once.begin(key, now, &Says(true)) else {
        return false;
    };
    ticket.keep(reply, Let::default(), now);
    true
}

#[test]
fn a_key_is_a_sign_in_s_a_path_s_and_the_page_s() {
    let one = key(1, "a", "/api/x", "k").unwrap();
    assert_eq!(Some(one), key(1, "a", "/api/x", "k"));
    for other in [
        key(2, "a", "/api/x", "k"),
        key(1, "b", "/api/x", "k"),
        key(1, "a", "/api/y", "k"),
        key(1, "a", "/api/x", "l"),
        key(1, "a/", "api/x", "k"),
    ] {
        assert_ne!(Some(one), other);
    }
    let token = TokenHash::stored("a");
    let of = |req: &Req| Key::of(req, UserId(1), &token);
    assert!(of(&sent("/api/x", &"k".repeat(100))).is_some());
    assert!(of(&sent("/api/x", &"k".repeat(101))).is_none());
    assert!(of(&sent("/api/x", "")).is_none());
    assert!(of(&request(M::Post, "/api/x")).is_none());
    let mut put = sent("/api/x", "k");
    put.method = M::Put;
    assert!(of(&put).is_none());
}

#[test]
fn a_201_is_remembered_and_nothing_else() {
    let once = Once::default();
    let one = key(1, "a", "/api/x", "k").unwrap();
    for status in [200, 400, 409, 500] {
        assert!(keep(&once, one, &Reply::json(status, &Value::Null), 0));
        assert_eq!(asked(&once, one, 0, true), "run", "{status}");
    }
    assert!(keep(&once, one, &created("made"), 0));
    let Begin::Repeat(reply) = once.begin(one, 600, &Says(true)) else {
        panic!("not a repeat");
    };
    assert_eq!(answered(&reply), (201, "\"made\"".to_owned()));
    assert_eq!(reply.headers.get("x-sanguity-repeat").unwrap(), "1");
    assert_eq!(reply.headers.get("x-records-rev").unwrap(), "4");
    // kept 600 seconds
    assert_eq!(asked(&once, one, 601, true), "run");
    assert_eq!(once.held(), (0, 0));
    assert!(keep(&once, one, &created("made"), 0));
    assert_eq!(asked(&once, one, 0, false), "as sent");
}

#[test]
fn a_stream_and_an_answer_past_a_megabyte_are_not_kept() {
    let once = Once::default();
    let one = key(1, "a", "/api/x", "k").unwrap();
    let big = |length: usize| Reply {
        status: 201,
        headers: Default::default(),
        out: Sent::Bytes(vec![0; length].into()),
    };
    assert!(keep(&once, one, &big((1 << 20) + 1), 0));
    assert_eq!(once.held(), (0, 0));
    assert!(keep(&once, one, &big(1 << 20), 0));
    assert_eq!(once.held(), (1, 1 << 20));
    let mut stream = big(0);
    stream.out = Sent::Writes(Box::new(|_| Ok(())));
    assert!(keep(&once, key(1, "a", "/api/x", "l").unwrap(), &stream, 0));
    assert_eq!(once.held(), (1, 1 << 20));
}

fn limits() -> Limits {
    Limits {
        most: 4,
        most_of_one: 2,
        bytes_of_one: 100,
        bytes: 180,
        ..Limits::default()
    }
}

/// An answer of `length` bytes and no headers
fn of_length(length: usize) -> Reply {
    Reply {
        status: 201,
        headers: Default::default(),
        out: Sent::Bytes(vec![b'a'; length].into()),
    }
}

/// Which of these are still remembered
fn remembered(once: &Once, keys: &[Key]) -> Vec<bool> {
    let held = |key: &Key| !matches!(once.begin(*key, 0, &Says(true)), Begin::Run(_));
    keys.iter().map(held).collect()
}

#[test]
fn what_is_remembered_is_bounded_for_each_account_and_in_all() {
    let one = |n: &str| key(1, "a", "/api/x", n).unwrap();
    let two = |n: &str| key(2, "b", "/api/x", n).unwrap();
    let three = |n: &str| key(3, "c", "/api/x", n).unwrap();
    // one account's own oldest go first
    let once = Once::with(limits());
    assert!(keep(&once, two("1"), &of_length(1), 0));
    for n in ["1", "2", "3"] {
        assert!(keep(&once, one(n), &of_length(1), 0));
    }
    let held = remembered(&once, &[two("1"), one("1"), one("2"), one("3")]);
    assert_eq!(held, [true, false, true, true]);
    // and by their bytes: 100 for one account
    let once = Once::with(limits());
    assert!(keep(&once, one("1"), &of_length(60), 0));
    assert!(keep(&once, one("2"), &of_length(41), 0));
    assert_eq!(remembered(&once, &[one("1"), one("2")]), [false, true]);
    assert!(keep(&once, one("3"), &of_length(59), 0));
    assert_eq!(remembered(&once, &[one("2"), one("3")]), [true, true]);
    assert!(keep(&once, one("4"), &of_length(101), 0));
    assert_eq!(once.held(), (2, 100));
    // 180 in all, the oldest of anyone going first
    assert!(keep(&once, two("1"), &of_length(80), 0));
    assert_eq!(once.held(), (3, 180));
    assert!(keep(&once, three("1"), &of_length(1), 0));
    assert_eq!(
        remembered(&once, &[one("2"), one("3"), two("1")]),
        [false, true, true]
    );
    // 4 answers in all
    let once = Once::with(limits());
    for user in 1..=5 {
        assert!(keep(
            &once,
            key(user, "a", "/api/x", "k").unwrap(),
            &of_length(1),
            0
        ));
    }
    assert_eq!(once.held().0, 4);
    assert_eq!(
        remembered(&once, &[key(1, "a", "/api/x", "k").unwrap()]),
        [false]
    );
    // an ended one makes room before a live one
    let once = Once::with(limits());
    assert!(keep(&once, one("1"), &of_length(1), 0));
    assert!(keep(&once, two("1"), &of_length(1), 700));
    assert_eq!(once.held().0, 1);
}

/// One whose repeats wait far longer than a test takes, so that one not woken shows
fn patient() -> Once {
    Once::with(Limits {
        wait: Duration::from_secs(60),
        ..Limits::default()
    })
}

#[test]
fn once_twice_at_the_same_time_is_one() {
    let once = patient();
    let one = key(1, "a", "/api/x", "k").unwrap();
    let Begin::Run(ticket) = once.begin(one, 0, &Says(true)) else {
        panic!("not to be run");
    };
    thread::scope(|threads| {
        let second = threads.spawn(|| asked(&once, one, 0, true));
        while once.waiting() == 0 {
            thread::yield_now();
        }
        // another create waits for no one
        assert_eq!(
            asked(&once, key(1, "a", "/api/x", "l").unwrap(), 0, true),
            "run"
        );
        ticket.keep(&created("made"), Let::default(), 0);
        assert_eq!(second.join().unwrap(), "\"made\"");
    });
    assert_eq!(once.waiting(), 0);
}

#[test]
fn a_create_that_was_refused_is_tried_by_the_one_that_waited() {
    let once = patient();
    let one = key(1, "a", "/api/x", "k").unwrap();
    let Begin::Run(ticket) = once.begin(one, 0, &Says(true)) else {
        panic!("not to be run");
    };
    thread::scope(|threads| {
        let second = threads.spawn(|| asked(&once, one, 0, true));
        while once.waiting() == 0 {
            thread::yield_now();
        }
        drop(ticket);
        assert_eq!(second.join().unwrap(), "run");
    });
}

#[test]
fn a_repeat_waits_so_long_and_so_many_wait() {
    let one = key(1, "a", "/api/x", "k").unwrap();
    let once = Once::with(Limits {
        wait: Duration::ZERO,
        ..Limits::default()
    });
    let Begin::Run(_ticket) = once.begin(one, 0, &Says(true)) else {
        panic!("not to be run");
    };
    assert_eq!(asked(&once, one, 0, true), "as sent");

    let once = Once::with(Limits {
        waiting: 1,
        ..Limits::default()
    });
    let Begin::Run(ticket) = once.begin(one, 0, &Says(true)) else {
        panic!("not to be run");
    };
    thread::scope(|threads| {
        let second = threads.spawn(|| asked(&once, one, 0, true));
        while once.waiting() == 0 {
            thread::yield_now();
        }
        assert_eq!(asked(&once, one, 0, true), "busy");
        ticket.keep(&created("made"), Let::default(), 0);
        assert_eq!(second.join().unwrap(), "\"made\"");
    });
    assert_eq!(
        (
            Limits::default().keep,
            Limits::default().wait,
            Limits::default().most
        ),
        (600, Duration::from_secs(120), 2000)
    );
}

static RUNS: AtomicUsize = AtomicUsize::new(0);

/// A create of a test's own, which counts how often it ran
fn made(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    let n = RUNS.fetch_add(1, Ordering::SeqCst);
    Ok(created(&format!("number {n}")))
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

/// The request's whole way, with the test's own route behind the guard
fn go(house: &House, rest: &Rest, req: &Req) -> (u16, String) {
    match guard::pass(&house.app, rest, req, &mut Bytes_::new(EDIT)) {
        Ok(mut passed) => {
            passed.route = Some(&MADE);
            let mut body = Bytes_::new(b"");
            answered(&guard::carry(&house.app, rest, req, &mut body, passed))
        }
        Err(reply) => answered(&reply),
    }
}

#[test]
fn a_repeat_asks_again_who_may() {
    let house = House::new("repeat", Arc::default()).unwrap();
    let mut who = Who::of(house.editor);
    let rest = Rest::signed_in(who);
    let req = sent("/api/profiles/1/edits", "a-key");
    let first = go(&house, &rest, &req);
    assert_eq!(first.0, 201);
    assert_eq!(go(&house, &rest, &req), first);
    // another session's key is another
    who.session += 100;
    rest.set(Some(who));
    let other = go(&house, &rest, &req);
    assert_eq!(other.0, 201);
    assert_ne!(other, first);
    who.session -= 100;
    rest.set(Some(who));
    assert_eq!(go(&house, &rest, &req), first);
    // a repeat after access ended is refused
    house.remove(house.editor).unwrap();
    assert_eq!(go(&house, &rest, &req), words(404, "No such profile."));
    house.member(house.editor, Role::Viewer).unwrap();
    let editor = words(403, "This needs the editor role on this profile.");
    assert_eq!(go(&house, &rest, &req), editor);
    rest.set(None);
    assert_eq!(go(&house, &rest, &req).0, 401);
    assert_eq!(RUNS.load(Ordering::SeqCst), 2);
}

/// A create that asks a second profile's role itself
fn looks(app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    let profile = store::rows::ProfileId(1);
    guard::may(app, ask, profile, Role::Owner)?;
    Ok(created("looked"))
}

static LOOKS: Route = Route {
    at: (M::Post, "/api/profiles"),
    gate: Gate::User,
    role: table::NOBODY,
    of: Of::Nothing,
    fresh: None,
    demo: Verdict::ReadOnly,
    updating: Verdict::ReadOnly,
    sharing: Verdict::Hidden,
    body: Body::Json,
    query: &[],
    shape: None,
    run: looks,
    connected: false,
};

#[test]
fn a_repeat_asks_what_the_route_asked_too() {
    let house = House::new("looked", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let req = sent("/api/profiles", "a-key");
    let go = || {
        let mut passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT))
            .ok()
            .unwrap();
        passed.route = Some(&LOOKS);
        let mut body = Bytes_::new(b"");
        let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
        let repeat = reply.headers.contains_key("x-sanguity-repeat");
        (reply.status, repeat)
    };
    assert_eq!(go(), (201, false));
    assert_eq!(go(), (201, true));
    house.remove(house.owner).unwrap();
    house.member(house.owner, Role::Viewer).unwrap();
    // as sent: the route itself refuses it, and that is logged
    assert_eq!(go(), (403, false));
    assert_eq!(common::locked(&rest.notes).len(), 1);
}

#[test]
fn a_request_s_whole_way_is_the_guard_then_the_route() {
    let house = House::new("whole", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let way = |req: &Req| {
        let mut body = Bytes_::new(b"");
        guard::answer(&house.app, &rest, req, &mut body)
    };
    // what is not in this version says so, with the API's headers
    let reply = way(&request(M::Get, "/api/activity"));
    assert_eq!(reply.status, 403);
    assert_eq!(reply.headers.get("cache-control").unwrap(), "no-store");
    let reply = way(&request(M::Get, "/api/profiles/1/connections"));
    assert_eq!(
        answered(&reply),
        words(404, "Connected sources are turned off on this server.")
    );
    assert_eq!(reply.headers.get("x-frame-options").unwrap(), "DENY");
    // a page is the pages' to answer
    assert_eq!(way(&request(M::Get, "/index.html")).status, 404);
}

/// A create that an admin alone may make, which its route saw to itself
fn admins(_app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    ask.let_in.admin();
    Ok(created("as an admin"))
}

static ADMINS: Route = Route {
    at: (M::Post, "/api/profiles"),
    gate: Gate::User,
    role: table::NOBODY,
    of: Of::Nothing,
    fresh: None,
    demo: Verdict::ReadOnly,
    updating: Verdict::ReadOnly,
    sharing: Verdict::Hidden,
    body: Body::Json,
    query: &[],
    shape: None,
    run: admins,
    connected: false,
};

#[test]
fn an_answer_for_an_admin_is_given_to_an_admin() {
    let house = House::new("admins", Arc::default()).unwrap();
    for (user, repeated) in [(house.admin, true), (house.owner, false)] {
        let rest = Rest::signed_in(Who::of(user));
        let req = sent("/api/profiles", &format!("key-{}", user.0));
        let go = || {
            let pass = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
            let mut passed = pass.ok().unwrap();
            passed.route = Some(&ADMINS);
            let mut body = Bytes_::new(b"");
            let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
            reply.headers.contains_key("x-sanguity-repeat")
        };
        assert!(!go());
        assert_eq!(go(), repeated);
    }
}

#[test]
fn an_account_has_two_repeats_waiting_and_not_all_of_the_places() {
    let once = patient();
    let mine = |n: &str| key(1, "a", "/api/x", n).unwrap();
    let theirs = key(2, "b", "/api/x", "k").unwrap();
    assert_eq!(Limits::default().waiting_of_one, 2);
    let Begin::Run(first) = once.begin(mine("k"), 0, &Says(true)) else {
        panic!("not to be run");
    };
    let Begin::Run(other) = once.begin(theirs, 0, &Says(true)) else {
        panic!("not to be run");
    };
    thread::scope(|threads| {
        let waits: Vec<_> = (0..2)
            .map(|_| threads.spawn(|| asked(&once, mine("k"), 0, true)))
            .collect();
        while once.waiting() < 2 {
            thread::yield_now();
        }
        assert_eq!(asked(&once, mine("k"), 0, true), "busy");
        let second = threads.spawn(|| asked(&once, theirs, 0, true));
        while once.waiting() < 3 {
            thread::yield_now();
        }
        // woken by another's answer, one that waits keeps its place
        other.keep(&created("theirs"), Let::default(), 0);
        assert_eq!(second.join().unwrap(), "\"theirs\"");
        assert_eq!(once.waiting(), 2);
        // the place given back is the other account's, so this one's two are taken still
        assert_eq!(asked(&once, mine("k"), 0, true), "busy");
        first.keep(&created("made"), Let::default(), 0);
        for wait in waits {
            assert_eq!(wait.join().unwrap(), "\"made\"");
        }
    });
    assert_eq!(once.waiting(), 0);
}

#[test]
fn a_ticket_says_whether_it_waited() {
    let once = patient();
    let one = key(1, "a", "/api/x", "k").unwrap();
    let Begin::Run(ticket) = once.begin(one, 0, &Says(true)) else {
        panic!("not to be run");
    };
    assert!(!ticket.waited());
    thread::scope(|threads| {
        let second = threads.spawn(|| match once.begin(one, 0, &Says(true)) {
            Begin::Run(ticket) => ticket.waited(),
            _ => false,
        });
        while once.waiting() == 0 {
            thread::yield_now();
        }
        drop(ticket);
        assert!(second.join().unwrap());
    });
}

/// A route of a test's own that only answers
fn ran(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Ok(Reply::json(200, &Value::Str("ran".to_owned())))
}

static RAN: Route = Route {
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
    run: ran,
    connected: false,
};

fn turn_off(house: &House, user: UserId) {
    let done = house.write(|w| users::update(w, user, &[users::Change::Disabled(true)]));
    assert!(done.is_ok(), "not turned off");
}

#[test]
fn what_waited_is_asked_the_whole_question_again() {
    let signed_out = (
        401,
        r#"{"detail":"Not signed in.","code":"not_signed_in"}"#.to_owned(),
    );
    for change in ["ended", "off", "role", "removed"] {
        // the first is answered 201, or answers something else and the one that waited runs
        for create in [true, false] {
            let name = format!("again-{change}-{create}");
            let house = House::new(&name, Arc::default()).unwrap();
            let rest = Rest::signed_in(Who::of(house.editor));
            let req = sent("/api/profiles/1/edits", "a-key");
            let token = TokenHash::stored(&format!("token-{}", house.editor.0));
            let key = Key::of(&req, house.editor, &token).unwrap();
            let let_in = Let {
                user: Some(house.editor),
                admin: false,
                roles: vec![(house.profile, Role::Editor)],
            };
            let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
            let mut passed = passed.ok().unwrap();
            passed.route = Some(&RAN);
            let now = 64_000_000_000;
            let Begin::Run(ticket) = house.app.once.begin(key, now, &Says(true)) else {
                panic!("not to be run");
            };
            let reply = thread::scope(|threads| {
                let second = threads.spawn(|| {
                    let mut body = Bytes_::new(b"");
                    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
                    let has = reply.headers.contains_key("x-frame-options");
                    (answered(&reply), has)
                });
                while house.app.once.waiting() == 0 {
                    thread::yield_now();
                }
                match change {
                    // its sign-in is no longer found
                    "ended" => rest.set(None),
                    "off" => turn_off(&house, house.editor),
                    "role" => {
                        house.remove(house.editor).unwrap();
                        house.member(house.editor, Role::Viewer).unwrap();
                    }
                    _ => house.remove(house.editor).unwrap(),
                }
                if create {
                    ticket.keep(&created("a record of theirs"), let_in, now);
                } else {
                    drop(ticket);
                }
                second.join().unwrap()
            });
            let expected = match change {
                "role" => words(403, "This needs the editor role on this profile."),
                "removed" => words(404, "No such profile."),
                _ => signed_out.clone(),
            };
            assert_eq!(reply, (expected, true), "{change} {create}");
        }
    }
}

/// A create of a test's own that counts nothing
fn also_made(_app: &App, _ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    Ok(created("made too"))
}

static QUIET: Route = Route {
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
    run: also_made,
    connected: false,
};

/// An editor's create on the real path, remembered, with the request to send again
fn a_create_made(house: &House, rest: &Rest) -> Req {
    let req = sent("/api/profiles/1/edits", "a-key");
    let status = match guard::pass(&house.app, rest, &req, &mut Bytes_::new(EDIT)) {
        Ok(mut passed) => {
            passed.route = Some(&QUIET);
            let mut body = Bytes_::new(b"");
            guard::carry(&house.app, rest, &req, &mut body, passed).status
        }
        Err(reply) => reply.status,
    };
    assert_eq!(status, 201);
    req
}

#[test]
fn a_repeat_is_asked_again_though_it_waited_for_nothing() {
    let house = House::new("repeat-off", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = a_create_made(&house, &rest);
    let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
    let mut passed = passed.ok().unwrap();
    passed.route = Some(&RAN);
    turn_off(&house, house.editor);
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(reply.status, 401);
}

#[test]
fn a_repeat_asks_what_the_route_s_gate_asks() {
    let house = House::new("repeat-gate", Arc::default()).unwrap();
    let mut who = Who::of(house.editor);
    let rest = Rest::signed_in(who);
    let req = a_create_made(&house, &rest);
    let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
    let mut passed = passed.ok().unwrap();
    passed.route = Some(&RAN);
    who.password_due = true;
    rest.set(Some(who));
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(answered(&reply), words(403, "password_change_required"));
}

#[test]
fn a_repeat_has_the_api_s_headers_and_ends_after_ten_minutes() {
    let mut house = House::new("later", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = a_create_made(&house, &rest);
    let repeated = |house: &House| {
        let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
        let mut passed = passed.ok().unwrap();
        passed.route = Some(&RAN);
        let mut body = Bytes_::new(b"");
        let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
        let headers = reply.headers.contains_key("x-frame-options");
        (reply.headers.contains_key("x-sanguity-repeat"), headers)
    };
    assert_eq!(repeated(&house), (true, true));
    house.app.now = Arc::new(|| DateTime { minute: 11, ..NOW });
    assert!(!repeated(&house).0);
}

#[test]
fn an_answer_whose_access_can_t_be_asked_is_not_repeated() {
    let house = House::new("unreadable", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.owner));
    let req = sent("/api/profiles", "a-key");
    let go = || {
        let pass = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
        let mut passed = pass.ok().unwrap();
        passed.route = Some(&LOOKS);
        let mut body = Bytes_::new(b"");
        let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
        (
            reply.status,
            reply.headers.contains_key("x-sanguity-repeat"),
        )
    };
    assert_eq!(go(), (201, false));
    // the route's own role alone holds the profile, so no other question reads it
    house.spoil_role(house.owner).unwrap();
    assert_eq!(go(), (503, false));
}

#[test]
fn the_demo_remembers_no_create() {
    let house = House::new("demo-once", Arc::default()).unwrap();
    let rest = Rest {
        demo: true,
        ..Rest::signed_in(Who::of(house.editor))
    };
    let preview = table::all()
        .find(|route| route.demo == Verdict::Preview && route.at.0 == M::Post)
        .unwrap();
    let req = sent(&preview.at.1.replace("{pid}", "1"), "a-key");
    let go = || {
        let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
        let mut passed = passed.ok().unwrap();
        passed.route = Some(&QUIET);
        let mut body = Bytes_::new(b"");
        let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
        reply.headers.contains_key("x-sanguity-repeat")
    };
    assert!(!go());
    assert!(!go());
    assert_eq!(house.app.once.held(), (0, 0));
}

/// A create of a test's own that says whether its sender is an admin, as the route was told
fn told(_app: &App, ask: &mut Ask<'_>) -> Result<Reply, Fail> {
    let admin = ask.who.as_ref().is_some_and(|who| who.admin);
    Ok(Reply::json(200, &Value::Bool(admin)))
}

const fn told_to(gate: Gate, role: Option<Role>) -> Route {
    Route {
        at: (M::Post, "/api/profiles/{pid}/edits"),
        gate,
        role,
        of: Of::Path,
        fresh: None,
        demo: Verdict::ReadOnly,
        updating: Verdict::ReadOnly,
        sharing: Verdict::Hidden,
        body: Body::Json,
        query: &[],
        shape: None,
        run: told,
        connected: false,
    }
}

static TOLD: Route = told_to(Gate::User, table::EDITOR);
static TOLD_ADMINS: Route = told_to(Gate::Admin, table::NOBODY);

/// The answer to an admin's create that waited for another, which was then not answered 201, after `change` to who
/// its sender is
fn waited_admin(name: &str, route: &'static Route, change: fn(&mut Who)) -> Made<(u16, String)> {
    let house = House::new(name, Arc::default())?;
    house.member(house.admin, Role::Editor)?;
    let mut who = Who::of(house.admin);
    who.admin = true;
    let rest = Rest::signed_in(who);
    let req = sent("/api/profiles/1/edits", "a-key");
    let token = TokenHash::stored(&format!("token-{}", who.session));
    let key = Key::of(&req, house.admin, &token).ok_or("no key")?;
    let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
    let mut passed = passed.ok().ok_or("not let in")?;
    passed.route = Some(route);
    let Begin::Run(ticket) = house.app.once.begin(key, 64_000_000_000, &Says(true)) else {
        return Err("not to be run".into());
    };
    let answer = thread::scope(|threads| {
        let second = threads.spawn(|| {
            let mut body = Bytes_::new(b"");
            answered(&guard::carry(&house.app, &rest, &req, &mut body, passed))
        });
        while house.app.once.waiting() == 0 {
            thread::yield_now();
        }
        change(&mut who);
        rest.set(Some(who));
        drop(ticket);
        second.join()
    });
    answer.map_err(|_| "the one that waited stopped".into())
}

#[test]
fn an_admin_s_create_that_waited_asks_for_an_admin_again() {
    let taken = waited_admin("waited-taken", &TOLD_ADMINS, |who| who.admin = false).unwrap();
    assert_eq!(taken, words(403, "Only an admin can do that."));
    let due = waited_admin("waited-due", &TOLD_ADMINS, |who| who.admin_step_due = true).unwrap();
    assert_eq!(due, words(403, "admin_two_factor_required"));
    let still = waited_admin("waited-still", &TOLD_ADMINS, |_| {}).unwrap();
    assert_eq!(still, (200, "true".to_owned()));
}

#[test]
fn a_route_is_told_who_its_sender_is_after_the_wait() {
    let told = waited_admin("waited-told", &TOLD, |who| who.admin = false).unwrap();
    assert_eq!(told, (200, "false".to_owned()));
}

#[test]
fn an_error_met_when_a_repeat_asks_again_is_told_to_the_log() {
    let house = House::new("repeat-told", Arc::default()).unwrap();
    let rest = Rest::signed_in(Who::of(house.editor));
    let req = a_create_made(&house, &rest);
    let passed = guard::pass(&house.app, &rest, &req, &mut Bytes_::new(EDIT));
    let mut passed = passed.ok().unwrap();
    passed.route = Some(&RAN);
    rest.unwritable.store(true, Ordering::SeqCst);
    let mut body = Bytes_::new(b"");
    let reply = guard::carry(&house.app, &rest, &req, &mut body, passed);
    assert_eq!(reply.status, 500);
    let notes = common::locked(&rest.notes);
    let told = "Failed { kind: \"StoreError::ReadOnly\", place: \"server/tests/";
    assert!(
        notes.len() == 1 && notes.iter().all(|note| note.starts_with(told)),
        "{notes:?}"
    );
}
