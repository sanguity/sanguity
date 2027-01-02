//! What a request's JSON body, query and path are read as, and the words of each refusal, against 0.4.2's:
//! tools/pycompat_tables/shape_values.py has FastAPI and pydantic answer drawn requests, wrong_forms.py has the
//! recorder's

use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{self, ErrorKind, Read};
use std::path::Path;
use std::time::{Duration, Instant};

use actions::done::{Kind, Said};
use actions::{ActionError, Denied};
use flate2::read::GzDecoder;
use pycompat::json::{self, Object, Options, Style, Value};
use records::{Limit, LogicError, Refusal, Table};
use server::fail::{Fail, Wrong};
use server::http::reply::Sent;
use server::http::req::{M, Query};
use server::table::shape::{self, Came, Default, Field, Is, NO_MOST, Shape, may, need, whole};
use server::table::{self, Body, Route, shapes};
use store::error::StoreError;
use store::rows::people::Role;
use vault::error::VaultError;
use vault::password::PasswordError;

/// A table that is kept packed
fn unpacked(name: &str) -> io::Result<String> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/data")
        .join(name);
    let mut text = String::new();
    GzDecoder::new(File::open(path)?).read_to_string(&mut text)?;
    Ok(text)
}

fn unreadable(what: &str) -> io::Error {
    io::Error::new(ErrorKind::InvalidData, what.to_owned())
}

fn parsed(text: &str) -> io::Result<Value> {
    let options = Options {
        max_depth: 300,
        keep_decimals: false,
    };
    let read = json::read(text, &options).map_err(|_| unreadable("a cell that isn't JSON"))?;
    Ok(read.value)
}

/// The text of a cell that is a JSON string
fn string(cell: &str) -> io::Result<String> {
    match parsed(cell)? {
        Value::Str(text) => Ok(text),
        _ => Err(unreadable("a cell that isn't a string")),
    }
}

/// The bytes of a cell that is a JSON string of them
fn bytes(cell: &str) -> io::Result<Vec<u8>> {
    let byte = |c| u8::try_from(u32::from(c)).map_err(|_| unreadable("no byte"));
    string(cell)?.chars().map(byte).collect()
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(value, style)
}

/// An answer's body as text
fn text_of(out: &Sent) -> &str {
    match out {
        Sent::Bytes(body) => str::from_utf8(body).unwrap_or("not text"),
        _ => "not bytes",
    }
}

/// A refusal as the tables have one: its status and its whole answer
fn refused(fail: Fail) -> String {
    let reply = fail.reply();
    let body = match parsed(text_of(&reply.out)) {
        Ok(body) => written(&body),
        Err(_) => text_of(&reply.out).to_owned(),
    };
    format!("!{} {body}", reply.status)
}

/// Whether a text with a lone surrogate was read anywhere in the value
fn is_marked(value: &Value) -> bool {
    match value {
        Value::Decimal(..) => true,
        Value::Array(items) => items.iter().any(is_marked),
        Value::Object(map) => map.values().any(is_marked),
        _ => false,
    }
}

/// The first of what differs, cut short
fn shown(wrong: &[String]) -> String {
    let first = wrong.iter().take(12);
    let first: Vec<String> = first.map(|one| one.chars().take(600).collect()).collect();
    format!("{} differ:\n{}", wrong.len(), first.join("\n"))
}

const TOO_DEEP: &str = r#"!400 {"detail":"That request is nested too deeply to be read."}"#;
const NOT_READ: &str = r#"!400 {"detail":"There was an error parsing the body"}"#;

fn not_json(at: usize) -> String {
    let error =
        format!(r#"{{"type":"json_invalid","loc":["body",{at}],"msg":"JSON decode error"}}"#);
    format!(r#"!422 {{"detail":[{error}]}}"#)
}

/// What a body is read as, as the tables write it
fn read(body: &[u8]) -> String {
    match shape::read(body) {
        Ok(value) if is_marked(&value) => "?".to_owned(),
        Ok(value) => written(&value),
        Err(fail) => refused(fail),
    }
}

#[test]
fn every_body_is_read_as_0_4_2_reads_it() {
    let table = unpacked("shape_values.tsv.gz").unwrap();
    let (mut lines, mut wrong) = (0, Vec::new());
    for line in table.lines() {
        let ["b", "any", "\"application/json\"", body, answer] =
            line.split('\t').collect::<Vec<_>>()[..]
        else {
            continue;
        };
        if body == "\"\"" {
            // an empty body isn't read at all
            continue;
        }
        lines += 1;
        let ours = read(&bytes(body).unwrap());
        if ours != answer {
            wrong.push(format!("{body}: {ours}\n  not {answer}"));
        }
    }
    assert!(lines > 200, "{lines}");
    assert!(wrong.is_empty(), "{}", shown(&wrong));
}

#[test]
fn a_hundred_levels_are_taken_and_one_more_refused() {
    let nested = |levels: usize, open: &str, close: &str| {
        format!("{}1{}", open.repeat(levels), close.repeat(levels)).into_bytes()
    };
    for (open, close) in [("[", "]"), ("{\"a\":", "}")] {
        let taken = nested(100, open, close);
        assert_eq!(read(&taken).as_bytes(), taken);
        assert!(shape::nested(&taken).is_ok());
        for levels in [101, 102, 600, 30_000] {
            let deep = nested(levels, open, close);
            assert_eq!(read(&deep), TOO_DEEP, "{levels}");
            assert_eq!(refused(shape::nested(&deep).unwrap_err()), TOO_DEEP);
        }
    }
    // before anything reads the body: what isn't JSON, and what isn't said to be, too
    let open = "[".repeat(101);
    for body in [open.clone(), format!("x {open}"), format!("\"a\" {open}")] {
        assert_eq!(read(body.as_bytes()), TOO_DEEP, "{body}");
        for kind in [None, Some(&b"text/plain"[..]), Some(b"application/json")] {
            let Err(fail) = shape::came(kind, body.as_bytes()) else {
                panic!("{body}: taken");
            };
            assert_eq!(refused(fail), TOO_DEEP);
        }
    }
    // in UTF-16 too; in a string they are no levels; what isn't text isn't counted
    let wide: Vec<u8> = open.encode_utf16().flat_map(u16::to_le_bytes).collect();
    assert_eq!(read(&wide), TOO_DEEP);
    assert_eq!(
        read(format!("\"{open}\"").as_bytes()),
        format!("\"{open}\"")
    );
    let bad = [b"\"\xff\"", open.as_bytes()].concat();
    assert!(shape::nested(&bad).is_ok());
    assert_eq!(read(&bad), NOT_READ);
}

// each place is Python 3.12's, on which 0.4.2 runs: 3.13 says the comma's for the first four
#[test]
fn where_json_stops_is_said_as_python_says_it() {
    for (body, at) in [
        ("[1,]", 3),
        ("[1, ]", 4),
        ("{\"a\":1,}", 7),
        ("{\"a\":1 , }", 9),
        ("", 0),
        (" ", 1),
        ("[", 1),
        ("[1 2]", 3),
        ("{\"a\" 1}", 5),
        ("{\"a\":\"b", 5),
        ("[\"\u{e9}\u{1f600}\", x]", 7),
        ("[\"a\tb\"]", 3),
        ("[\"a\\qb\"]", 3),
        ("[\"a\\u12\"]", 4),
        ("\"\\u0041", 2),
        ("\"\\", 0),
        ("\u{feff}\u{feff}1", 0),
    ] {
        assert_eq!(read(body.as_bytes()), not_json(at), "{body:?}");
    }
}

#[test]
fn a_number_of_thousands_of_digits_is_answered_as_0_4_2_answers_it() {
    let nines = "9".repeat(4_300);
    assert_eq!(read(nines.as_bytes()), nines);
    for body in [
        format!("{nines}9"),
        format!("-{nines}9"),
        format!("[1,{nines}9 x"),
    ] {
        assert_eq!(read(body.as_bytes()), NOT_READ);
    }
    // one with a fraction or an exponent has no such limit
    let zeros = "0".repeat(30_000);
    for (body, value) in [
        (format!("1.{zeros}"), "1.0"),
        (format!("-1.{zeros}"), "-1.0"),
        (format!("1{zeros}e-30000"), "1.0"),
        (format!("1{zeros}E1"), "Infinity"),
        (format!("-1{zeros}.5"), "-Infinity"),
        (format!("0.{zeros}1"), "0.0"),
        (format!("[1.{zeros},\"1.{zeros}\"]"), ""),
    ] {
        let value = match value {
            "" => format!("[1.0,\"1.{zeros}\"]"),
            value => value.to_owned(),
        };
        assert_eq!(read(body.as_bytes()), value);
    }
    // and what is wrong after one is where it was
    assert_eq!(read(format!("[1.{zeros} x]").as_bytes()), not_json(30_004));
    assert_eq!(read(format!("[1.{zeros}x]").as_bytes()), not_json(30_003));
    // a surrogate beside one, as an escape and as it is
    let escaped = format!("[1.{zeros},\"\\ud800\"]");
    assert_eq!(read(escaped.as_bytes()), "?");
    let raw = [b"[\"\xed\xa0\x80\",1.", zeros.as_bytes(), b"]"].concat();
    assert_eq!(read(&raw), "?");
}

#[test]
fn a_surrogate_is_told_from_every_character() {
    // each character that could have stood for one is in the text
    let text: String = ('\u{f0000}'..='\u{f0100}').collect();
    let body = format!("[\"{text}\",\"\\udb80\\udd01\",\"\\udc00\",\"\u{fffd}\",\"\\ufffd\"]");
    let Ok(Value::Array(items)) = shape::read(body.as_bytes()) else {
        panic!("not read");
    };
    assert_eq!(items[0], Value::Str(text));
    assert_eq!(items[1], Value::Str("\u{f0101}".to_owned()));
    assert!(matches!(items[2], Value::Decimal(..)));
    assert_eq!(items[3], Value::Str("\u{fffd}".to_owned()));
    assert_eq!(items[4], items[3]);
    // a name too, and what stands under it
    let Ok(Value::Object(map)) = shape::read(b"{\"\\ud800\":1,\"\\ufffd\":2,\"a\":3}") else {
        panic!("not read");
    };
    let held: Vec<bool> = map.values().map(is_marked).collect();
    assert_eq!(held, [true, false, false]);
}

#[test]
fn a_body_is_json_by_its_content_type() {
    let came = |kind: Option<&str>, body: &[u8]| match shape::came(kind.map(str::as_bytes), body) {
        Ok(Came::Nothing) => "nothing",
        Ok(Came::Json(_)) => "json",
        Ok(Came::Other) => "other",
        Err(_) => "refused",
    };
    assert_eq!(came(Some("application/json"), b""), "nothing");
    assert_eq!(came(None, b""), "nothing");
    assert_eq!(came(None, b"1"), "other");
    assert_eq!(came(Some("text/plain"), b"["), "other");
    assert_eq!(came(Some("application/fhir+json; a=b"), b"1"), "json");
    assert_eq!(came(Some("application/json"), b"["), "refused");
}

/// A refusal's whole answer, and after how long to ask again
fn answer(fail: Fail) -> (String, Option<String>) {
    let asked = fail.retry.map(|seconds| seconds.to_string());
    let kind = match fail.detail {
        Value::Null => "text/plain; charset=utf-8",
        _ => "application/json",
    };
    let reply = fail.reply();
    let header = |name: &str| {
        let value = reply.headers.get(name)?;
        Some(String::from_utf8_lossy(value.as_bytes()).into_owned())
    };
    assert_eq!(header("content-type").as_deref(), Some(kind));
    let retry = header("retry-after");
    assert_eq!(retry, asked);
    (format!("{} {}", reply.status, text_of(&reply.out)), retry)
}

#[test]
fn what_0_4_2_has_words_for_is_said_in_them() {
    let busy = "503 {\"detail\":\"Something else is being saved. Try again in a moment.\"}";
    let five = Some("5".to_owned());
    assert_eq!(
        answer(StoreError::Busy.into()),
        (busy.to_owned(), five.clone())
    );
    let within = ActionError::Store(StoreError::Busy);
    assert_eq!(answer(within.into()), (busy.to_owned(), five));
    let hashing =
        "503 {\"detail\":\"The server is busy checking other sign-ins. Try again in a moment.\"}";
    let two = Some("2".to_owned());
    assert_eq!(
        answer(PasswordError::Busy.into()),
        (hashing.to_owned(), two)
    );
    let full = "507 {\"detail\":\"The server's disk is full, so nothing can be saved. Free some space on it, then \
                try again.\"}";
    assert_eq!(answer(StoreError::Full.into()).0, full);
    let fails = "507 {\"detail\":\"The server couldn't read or write its disk: it may be full, or failing. Nothing was \
                 saved. Free some space on it or check it, then try again.\"}";
    // SQLITE_IOERR, and SQLITE_IOERR_WRITE
    for code in [10, 778] {
        assert_eq!(answer(StoreError::Sql { code }.into()).0, fails);
    }
    for (denied, said) in [
        (
            Denied::SignedOut,
            "401 {\"detail\":\"Not signed in.\",\"code\":\"not_signed_in\"}",
        ),
        (Denied::NoProfile, "404 {\"detail\":\"No such profile.\"}"),
        (
            Denied::NeedsRole(Role::Viewer),
            "403 {\"detail\":\"This needs the viewer role on this profile.\"}",
        ),
        (
            Denied::NeedsRole(Role::Editor),
            "403 {\"detail\":\"This needs the editor role on this profile.\"}",
        ),
        (
            Denied::NeedsRole(Role::Owner),
            "403 {\"detail\":\"This needs the owner role on this profile.\"}",
        ),
        (
            Denied::NotAdmin,
            "403 {\"detail\":\"Only an admin can do that.\"}",
        ),
    ] {
        assert_eq!(answer(ActionError::Denied(denied).into()).0, said);
    }
    let refused = LogicError::Refused(Refusal("Pick one of the tests offered."));
    let said = "400 {\"detail\":\"Pick one of the tests offered.\"}";
    assert_eq!(answer(ActionError::Logic(refused).into()).0, said);
}

#[test]
fn an_error_of_ours_says_nothing_and_tells_the_log_its_type_and_place() {
    let bare = |fail: Fail, kind: &str| {
        let Some(Value::Object(told)) = fail.told() else {
            panic!("{kind}: nothing for the log");
        };
        assert_eq!(told.len(), 2);
        assert_eq!(told.get("type"), Some(&Value::Str(kind.to_owned())));
        let Some(Value::Str(place)) = told.get("place") else {
            panic!("{kind}: no place");
        };
        assert!(place.starts_with("server/tests/shape.rs:"), "{place}");
        assert_eq!(answer(fail).0, "500 Internal Server Error");
    };
    let body = StoreError::Body {
        table: "edits",
        column: "value",
    };
    bare(body.into(), "StoreError::Body");
    bare(StoreError::Damaged.into(), "StoreError::Damaged");
    bare(StoreError::ReadOnly.into(), "StoreError::ReadOnly");
    // SQLITE_ERROR, and one that ends with no 10
    for code in [1, 266 + 1] {
        bare(StoreError::Sql { code }.into(), "StoreError::Sql");
    }
    bare(ActionError::Unreadable.into(), "ActionError::Unreadable");
    bare(
        ActionError::Logic(LogicError::Taken).into(),
        "LogicError::Taken",
    );
    let hash = PasswordError::Failed(VaultError::NoRandom);
    bare(hash.into(), "PasswordError::Failed");
    // by `?` the place is the line that asked
    let asked = || -> Result<(), Fail> { Err(StoreError::Constraint)? };
    bare(asked().unwrap_err(), "StoreError::Constraint");
}

/// A status, whether the caller is given words, and the seconds to wait: all that is said of an error of each kind, with
/// whether the log is told of it. Each match names every variant, so that a new one has to be given its answer here
type Answered = (u16, bool, Option<u32>, bool);
const BARE: Answered = (500, false, None, true);

fn of_the_store(error: &StoreError) -> Answered {
    match error {
        StoreError::Busy => (503, true, Some(5), false),
        StoreError::Full => (507, true, None, true),
        // SQLITE_IOERR and those that extend it
        StoreError::Sql { code: 10 | 778 } => (507, true, None, true),
        StoreError::Refused(_)
        | StoreError::TookTooLong
        | StoreError::ReadOnly
        | StoreError::Damaged
        | StoreError::Encoding
        | StoreError::Constraint
        | StoreError::Io(_)
        | StoreError::Vault(_)
        | StoreError::Sql { .. }
        | StoreError::Body { .. } => BARE,
    }
}

fn of_the_logic(error: &LogicError) -> Answered {
    match error {
        LogicError::Refused(_) => (400, true, None, false),
        LogicError::TooMuch(_)
        | LogicError::Unreadable(_)
        | LogicError::Taken
        | LogicError::Clock => BARE,
    }
}

fn of_a_password(error: &PasswordError) -> Answered {
    match error {
        PasswordError::Busy => (503, true, Some(2), false),
        PasswordError::Failed(_) => BARE,
    }
}

fn of_an_action(error: &ActionError) -> Answered {
    let status = match error {
        ActionError::Store(error) => return of_the_store(error),
        ActionError::Logic(error) => return of_the_logic(error),
        ActionError::Unreadable => return BARE,
        ActionError::Denied(denied) => match denied {
            Denied::SignedOut => 401,
            Denied::NoProfile => 404,
            Denied::NeedsRole(_) | Denied::NotAdmin => 403,
        },
        ActionError::Said(said) => match said.kind {
            Kind::Wrong => 400,
            Kind::Forbidden => 403,
            Kind::Unprocessable => 422,
            Kind::Failed => 500,
            Kind::Gone => 404,
            Kind::Conflict | Kind::Stale => 409,
            Kind::TooBig => 413,
            Kind::NoRoom => 507,
            Kind::TooMany => 429,
            Kind::Busy => 503,
        },
    };
    (status, true, None, false)
}

fn answered(fail: &Fail) -> Answered {
    let worded = matches!(&fail.detail, Value::Str(words) if !words.is_empty());
    (fail.status, worded, fail.retry, fail.told().is_some())
}

#[test]
fn every_error_has_its_status_its_words_and_its_wait() {
    let store = [
        StoreError::Refused(store::error::Refusal::Busy),
        StoreError::Busy,
        StoreError::TookTooLong,
        StoreError::Full,
        StoreError::ReadOnly,
        StoreError::Damaged,
        StoreError::Encoding,
        StoreError::Constraint,
        StoreError::Io(ErrorKind::NotFound),
        StoreError::Io(ErrorKind::StorageFull),
        StoreError::Io(ErrorKind::QuotaExceeded),
        StoreError::Vault(VaultError::Damaged),
        StoreError::Vault(VaultError::Io(ErrorKind::StorageFull)),
        StoreError::Sql { code: 1 },
        StoreError::Sql { code: 10 },
        StoreError::Sql { code: 778 },
        StoreError::Body {
            table: "edits",
            column: "value",
        },
    ];
    let logic = [
        LogicError::TooMuch(Limit::Pairs),
        LogicError::TooMuch(Limit::Nesting),
        LogicError::Unreadable(Table("edits")),
        LogicError::Refused(Refusal("Words.")),
        LogicError::Taken,
        LogicError::Clock,
    ];
    let passwords = [
        PasswordError::Busy,
        PasswordError::Failed(VaultError::NoRandom),
    ];
    let denied = [
        Denied::SignedOut,
        Denied::NoProfile,
        Denied::NeedsRole(Role::Editor),
        Denied::NotAdmin,
    ];
    let said = [
        Kind::Wrong,
        Kind::Forbidden,
        Kind::Unprocessable,
        Kind::Failed,
        Kind::Gone,
        Kind::Conflict,
        Kind::Stale,
        Kind::TooBig,
        Kind::NoRoom,
        Kind::TooMany,
        Kind::Busy,
    ];
    for error in passwords {
        let expected = of_a_password(&error);
        assert_eq!(answered(&error.into()), expected);
    }
    for error in &store {
        assert_eq!(
            answered(&error.clone().into()),
            of_the_store(error),
            "{error:?}"
        );
    }
    for error in &logic {
        assert_eq!(answered(&(*error).into()), of_the_logic(error), "{error:?}");
    }
    for one in denied {
        assert_eq!(answered(&one.into()), of_an_action(&one.into()), "{one:?}");
    }
    // and each again as an action gives it
    let mut actions = vec![ActionError::Unreadable];
    actions.extend(denied.map(ActionError::Denied));
    actions.extend(said.map(|kind| ActionError::Said(Said::new(kind, "Words."))));
    actions.extend(store.map(ActionError::Store));
    actions.extend(logic.map(ActionError::Logic));
    for error in actions {
        let (expected, shown) = (of_an_action(&error), format!("{error:?}"));
        assert_eq!(answered(&error.into()), expected, "{shown}");
    }
}

#[test]
fn a_full_or_failing_disk_is_said_and_the_log_is_told() {
    for (error, kind) in [
        (StoreError::Full, "StoreError::Full"),
        (
            StoreError::Sql { code: 10 },
            "StoreError::Sql (SQLITE_IOERR)",
        ),
        (
            StoreError::Sql { code: 778 },
            "StoreError::Sql (SQLITE_IOERR)",
        ),
    ] {
        let fail = Fail::from(ActionError::Store(error));
        let Some(Value::Object(told)) = fail.told() else {
            panic!("{kind}: nothing for the log");
        };
        assert_eq!(told.get("type"), Some(&Value::Str(kind.to_owned())));
        let place = told.get("place");
        assert!(
            matches!(place, Some(Value::Str(place)) if place.starts_with("server/tests/shape.rs:"))
        );
        let (said, _) = answer(fail);
        assert!(said.starts_with("507 {\"detail\":\"The server") && !said.contains("StoreError"));
    }
}

#[test]
fn a_write_to_the_demo_s_database_is_answered_as_the_demo_answers() {
    let demo = "403 {\"detail\":\"This is a read-only demo: nothing you change is saved.\",\"code\":\"demo_read_only\"}";
    for read_only in [
        || Fail::from(StoreError::ReadOnly),
        || Fail::from(ActionError::Store(StoreError::ReadOnly)),
    ] {
        assert_eq!(answer(read_only()).0, "500 Internal Server Error");
        let fail = read_only().in_demo();
        // the log is told still: a route the demo let through wrote
        assert!(fail.told().is_some());
        assert_eq!(answer(fail), (demo.to_owned(), None));
    }
    // and nothing else is turned
    let damaged = Fail::from(StoreError::Damaged).in_demo();
    assert_eq!(answer(damaged).0, "500 Internal Server Error");
    let gone = Fail::said(404, "No such import.").in_demo();
    assert_eq!(answer(gone).0, r#"404 {"detail":"No such import."}"#);
}

#[test]
fn what_stands_beside_the_words_is_answered_in_0_4_2_s_order() {
    let beside = Object::from([
        ("field".to_owned(), Value::Str("region".to_owned())),
        ("known".to_owned(), Value::Null),
    ]);
    let mut said = Said::new(Kind::Conflict, "Words.");
    said.more = Some(Box::new(Value::Object(beside)));
    let mut fail = Fail::from(ActionError::Said(said));
    fail.code = Some("offsite_field");
    let expected =
        r#"409 {"known":null,"detail":"Words.","code":"offsite_field","field":"region"}"#;
    assert_eq!(answer(fail), (expected.to_owned(), None));
    let plain = Fail::said(404, "No such import.");
    assert!(plain.told().is_none());
    assert_eq!(answer(plain).0, r#"404 {"detail":"No such import."}"#);
}

// ---------------------------------------------------------------- holding

const UNSAVABLE: &str = r#"!400 {"detail":"The text has a character that can't be saved."}"#;

const fn of(fields: &'static [Field]) -> Shape {
    Shape {
        fields,
        absent: false,
    }
}

const fn long(least: usize, most: usize) -> Is {
    Is::Long { least, most }
}

const TO_2: Is = long(0, 2);
const TO_3: Is = long(0, 3);
const INSIDE: Shape = of(&[need("n", Is::Whole), may("s", Is::Null(&TO_2))]);
const FIELDS: Shape = of(&[
    need("a", Is::Whole),
    may("b", Is::Null(&Is::Text)),
    may("c", Is::Or(&Is::Any, Default::Null)),
    may("d", Is::Or(&LIST, Default::List)),
    may("from", Is::Or(&TO_3, Default::Text("x"))),
    may("e", Is::Null(&Is::Inner(&INSIDE))),
    may("f", Is::Or(&Is::Yes, Default::Yes(true))),
]);
const LIST: Is = Is::List {
    of: &Is::Inner(&INSIDE),
    least: 0,
    most: NO_MOST,
};
const AMOUNT: Is = Is::Either(&[("float", Is::Number), ("str", Is::Text)]);

const fn list(of: &'static Is, least: usize, most: usize) -> Is {
    Is::List { of, least, most }
}

const fn dict(name: &'static Is, of: &'static Is, most: usize) -> Is {
    Is::Dict { name, of, most }
}

/// The shape of each type of the table
fn shape_of(name: &str) -> Option<Shape> {
    const fn one(all: &'static [Field]) -> Option<Shape> {
        Some(of(all))
    }
    match name {
        "any" => one(const { &[whole(Is::Any)] }),
        "text" => one(const { &[whole(Is::Text)] }),
        "to 2" => one(const { &[whole(TO_2)] }),
        "to 1" => one(const { &[whole(long(0, 1))] }),
        "1 to 2" => one(const { &[whole(long(1, 2))] }),
        "2 to 3" => one(const { &[whole(long(2, 3))] }),
        "day" => one(const { &[whole(Is::Day)] }),
        "int" => one(const { &[whole(Is::Whole)] }),
        "int 1 to 5" => one(const { &[whole(Is::Int { from: 1, to: 5 })] }),
        "int from 1" => one(const {
            &[whole(Is::Int {
                from: 1,
                to: i64::MAX,
            })]
        }),
        "int at least 0" => one(const { &[whole(Is::AtLeast(0))] }),
        "strict int" => one(const { &[whole(Is::Strict(&Is::Whole))] }),
        "float" => one(const { &[whole(Is::Number)] }),
        "strict float" => one(const { &[whole(Is::Strict(&Is::Number))] }),
        "bool" => one(const { &[whole(Is::Yes)] }),
        "strict bool" => one(const { &[whole(Is::Strict(&Is::Yes))] }),
        "one of 1" => one(const { &[whole(Is::One(&["auto"]))] }),
        "one of 2" => one(const { &[whole(Is::One(&["one", "it's"]))] }),
        "one of 3" => one(const { &[whole(Is::One(&["one", "two", "three"]))] }),
        "true" => one(const { &[whole(Is::Only(true))] }),
        "false" => one(const { &[whole(Is::Only(false))] }),
        "ints" => one(const { &[whole(list(&Is::Whole, 0, NO_MOST))] }),
        "ints 1 to 2" => one(const { &[whole(list(&Is::Whole, 1, 2))] }),
        "texts 2 to 9" => one(const { &[whole(list(&Is::Text, 2, 9))] }),
        "texts to 1" => one(const {
            const TO_1: Is = long(0, 1);
            &[whole(list(&TO_1, 0, 1))]
        }),
        "dict" => one(const { &[whole(dict(&Is::Any, &Is::Any, NO_MOST))] }),
        "dict of ints" => one(const { &[whole(dict(&Is::Text, &Is::Whole, NO_MOST))] }),
        "dict of texts" => one(const { &[whole(dict(&TO_2, &TO_2, NO_MOST))] }),
        "dict to 2" => one(const { &[whole(dict(&TO_2, &Is::Whole, 2))] }),
        "dict to 1" => one(const { &[whole(dict(&Is::Text, &Is::Any, 1))] }),
        "dicts" => one(const {
            const INNER: Is = dict(&Is::Text, &Is::Text, NO_MOST);
            &[whole(dict(&Is::Text, &INNER, NO_MOST))]
        }),
        "amount" => one(const { &[whole(AMOUNT)] }),
        "amount or null" => one(const { &[whole(Is::Null(&AMOUNT))] }),
        "how many" => one(const {
            &[whole(Is::Either(&[
                ("int", Is::Strict(&Is::Whole)),
                ("float", Is::Strict(&Is::Number)),
            ]))]
        }),
        "same" => one(const {
            &[whole(Is::Either(&[
                ("literal['auto']", Is::One(&["auto"])),
                ("bool", Is::Yes),
            ]))]
        }),
        "bool or int" => {
            one(const { &[whole(Is::Either(&[("bool", Is::Yes), ("int", Is::Whole)]))] })
        }
        "undo" => one(const {
            &[whole(Is::Either(&[
                ("int", Is::Strict(&Is::Whole)),
                ("constrained-str", TO_2),
            ]))]
        }),
        "typed" => one(const {
            const EITHER: Is = Is::Either(&[
                ("constrained-str", TO_3),
                (
                    "dict[constrained-str,constrained-str]",
                    dict(&TO_2, &TO_3, 2),
                ),
            ]);
            &[whole(dict(&TO_2, &EITHER, NO_MOST))]
        }),
        "fields" => Some(FIELDS),
        "fields or none" => Some(Shape {
            absent: true,
            ..FIELDS
        }),
        "exact" => one(const { &[whole(Is::Exact(&FIELDS))] }),
        "exact or none" => Some(Shape {
            fields: const { &[whole(Is::Exact(&FIELDS))] },
            absent: true,
        }),
        "list of fields" => one(const { &[whole(list(&Is::Inner(&FIELDS), 0, NO_MOST))] }),
        _ => None,
    }
}

/// What a body is held to be, as the table writes it
fn held(shape: &Shape, kind: Option<&[u8]>, body: &[u8]) -> String {
    match shape::came(kind, body).and_then(|came| shape::hold_body(shape, came)) {
        Ok(value) => written(&value),
        Err(fail) => refused(fail),
    }
}

#[test]
fn every_drawn_value_is_held_as_0_4_2_s_pydantic_holds_it() {
    let table = unpacked("shape_values.tsv.gz").unwrap();
    let (mut lines, mut taken, mut lost, mut wrong) = (0, 0, 0, Vec::new());
    for line in table.lines() {
        let ["b", name, kind, body, answer] = line.split('\t').collect::<Vec<_>>()[..] else {
            continue;
        };
        let shape = shape_of(name).unwrap_or_else(|| panic!("{name}"));
        let kind = (kind != "-").then(|| bytes(kind).unwrap());
        let ours = held(&shape, kind.as_deref(), &bytes(body).unwrap());
        lines += 1;
        taken += usize::from(!answer.starts_with('!'));
        // what pydantic takes with a lone surrogate in it 0.4.2 refuses where it is saved, and here at once
        let answer = if answer == "?" { UNSAVABLE } else { answer };
        lost += usize::from(answer == UNSAVABLE);
        if ours != answer {
            wrong.push(format!("{name} {body}: {ours}\n  not {answer}"));
        }
    }
    assert!(
        lines > 5_000 && taken > 500 && lost > 200,
        "{lines} {taken} {lost}"
    );
    assert!(wrong.is_empty(), "{}", shown(&wrong));
}

#[test]
fn a_query_s_and_a_path_s_texts_are_held_as_0_4_2_holds_them() {
    const QUERIES: [(&str, &[Field]); 6] = [
        ("int", &[need("v", Is::Whole)]),
        ("int or null", &[may("v", Is::Null(&Is::Whole))]),
        ("int 0 to 1", &[need("v", Is::Int { from: 0, to: 1 })]),
        ("bool", &[need("v", Is::Yes)]),
        ("text", &[need("v", Is::Text)]),
        ("to 2", &[need("v", TO_2)]),
    ];
    let table = unpacked("shape_values.tsv.gz").unwrap();
    let (mut queries, mut paths, mut wrong) = (0, 0, Vec::new());
    for line in table.lines() {
        let (text, ours, answer) = match line.split('\t').collect::<Vec<_>>()[..] {
            ["q", name, text, answer] => {
                queries += 1;
                let (_, fields) = QUERIES.iter().find(|(query, _)| *query == name).unwrap();
                let query = Query(vec![("v".to_owned(), string(text).unwrap())]);
                let ours = match shape::hold_query(fields, &query) {
                    Ok(held) => written(held.get("v").unwrap()),
                    Err(fail) => refused(fail),
                };
                (text, ours, answer)
            }
            ["p", text, answer] => {
                paths += 1;
                let ours = match shape::path_int(&string(text).unwrap()) {
                    Ok(n) => written(&Value::Int(n)),
                    Err((kind, words)) => {
                        let error =
                            format!(r#"{{"type":"{kind}","loc":["path","v"],"msg":"{words}"}}"#);
                        format!(r#"!422 {{"detail":[{error}]}}"#)
                    }
                };
                (text, ours, answer)
            }
            _ => continue,
        };
        if ours != answer {
            wrong.push(format!("{text}: {ours}\n  not {answer}"));
        }
    }
    assert!(queries > 500 && paths > 90, "{queries} {paths}");
    assert!(wrong.is_empty(), "{}", shown(&wrong));
}

fn sent(pairs: &[(&str, &str)]) -> Query {
    let pairs = pairs.iter();
    Query(pairs.map(|&(k, v)| (k.to_owned(), v.to_owned())).collect())
}

#[test]
fn of_a_query_s_name_sent_twice_the_last_counts() {
    const ASKED: &[Field] = &[
        may("n", Is::Or(&Is::Whole, Default::Int(100))),
        may("t", Is::Null(&Is::Text)),
        need("y", Is::Yes),
    ];
    let held = shape::hold_query(
        ASKED,
        &sent(&[("n", "x"), ("y", "on"), ("z", "1"), ("n", "7")]),
    );
    assert_eq!(
        written(&Value::Object(held.unwrap())),
        r#"{"n":7,"t":null,"y":true}"#
    );
    let held = shape::hold_query(ASKED, &sent(&[("y", "0")]));
    assert_eq!(
        written(&Value::Object(held.unwrap())),
        r#"{"n":100,"t":null,"y":false}"#
    );
    let Err(fail) = shape::hold_query(ASKED, &sent(&[("n", "")])) else {
        panic!("taken");
    };
    let parsing = r#"{"type":"int_parsing","loc":["query","n"],"msg":"Input should be a valid integer, unable to parse string as an integer"}"#;
    let missing = r#"{"type":"missing","loc":["query","y"],"msg":"Field required"}"#;
    let expected = format!(r#"!422 {{"detail":[{parsing},{missing}]}}"#);
    assert_eq!(refused(fail), expected);
}

#[test]
fn a_lone_surrogate_is_400() {
    const SHAPE: Shape = of(&[
        need("short", TO_3),
        may("text", Is::Null(&Is::Text)),
        may("n", Is::Null(&Is::Whole)),
        may("any", Is::Or(&Is::Any, Default::Null)),
        may("names", Is::Or(&NAMES, Default::Object)),
        may("one", Is::Null(&Is::One(&["a"]))),
    ]);
    const NAMES: Is = dict(&TO_3, &Is::Any, NO_MOST);
    const EXACT: Shape = of(&[whole(Is::Exact(&SHAPE))]);
    let json = Some(&b"application/json"[..]);
    let ask = |shape: &Shape, body: &[u8]| held(shape, json, body);
    for body in [
        r#"{"short":"\ud800"}"#,
        r#"{"short":"a","text":"b\udfffc"}"#,
        r#"{"short":"a","n":"\ud800"}"#,
        r#"{"short":"a","one":"\ud800"}"#,
        r#"{"short":"a","any":{"deep":[["\udc00\ud800"]]}}"#,
        r#"{"short":"a","any":{"\ud800":1}}"#,
        r#"{"short":"a","names":{"\ud800":1}}"#,
        // whatever else is wrong
        r#"{"short":"\ud800","n":[],"text":5}"#,
    ] {
        assert_eq!(ask(&SHAPE, body.as_bytes()), UNSAVABLE, "{body}");
    }
    assert_eq!(ask(&SHAPE, b"{\"short\":\"\xed\xa0\x80\"}"), UNSAVABLE);
    // in what is ignored it is ignored
    let all = r#"{"short":"a","text":null,"n":null,"any":null,"names":{},"one":null}"#;
    for body in [
        r#"{"short":"a","zz":"\ud800"}"#,
        r#"{"short":"a","\ud800":1}"#,
        r#"{"short":"a","zz":{"\ud800":["\ud800"]}}"#,
    ] {
        assert_eq!(ask(&SHAPE, body.as_bytes()), all, "{body}");
    }
    // where no other field is taken, its name is looked at, and what is under it isn't
    assert_eq!(ask(&EXACT, br#"{"short":"a","\ud800":1}"#), UNSAVABLE);
    let extra = r#"!422 {"detail":[{"type":"extra_forbidden","loc":["body","zz"],"msg":"Extra inputs are not permitted"}]}"#;
    assert_eq!(ask(&EXACT, br#"{"short":"a","zz":"\ud800"}"#), extra);
    // text with no limit isn't looked at while anything else is wrong
    let wrong = r#"!422 {"detail":[{"type":"int_type","loc":["body","n"],"msg":"Input should be a valid integer"}]}"#;
    assert_eq!(
        ask(&SHAPE, br#"{"short":"a","text":"\ud800","n":[]}"#),
        wrong
    );
    // what was meant is taken
    let pair = ask(&SHAPE, br#"{"short":"\ud83d\ude00"}"#);
    assert!(pair.starts_with(r#"{"short":"\ud83d\ude00","#), "{pair}");
}

#[test]
fn a_field_whose_route_asks_whether_it_was_sent_is_only_there_if_it_was() {
    const SHAPE: Shape = of(&[
        may("was", Is::Sent(&Is::Null(&Is::Text), Default::Null)),
        may("n", Is::Or(&Is::Whole, Default::Int(3))),
    ]);
    let ask = |body: &str| {
        let value = shape::read(body.as_bytes()).unwrap();
        written(&shape::hold(&SHAPE, &value).unwrap())
    };
    assert_eq!(ask("{}"), r#"{"n":3}"#);
    assert_eq!(ask(r#"{"was":null}"#), r#"{"was":null,"n":3}"#);
    assert_eq!(ask(r#"{"n":"4","was":"x"}"#), r#"{"was":"x","n":4}"#);
}

#[test]
fn a_rule_with_words_of_its_own_is_a_value_error() {
    fn even(value: &Value) -> Result<(), String> {
        match value {
            Value::Array(items) if items.len() % 2 == 1 => Err("Send them in pairs.".to_owned()),
            _ => Ok(()),
        }
    }
    const PAIRS: Is = Is::Checked(&list(&Is::Whole, 0, NO_MOST), even);
    const SHAPE: Shape = of(&[
        need("pairs", PAIRS),
        may(
            "files",
            Is::Or(&Is::AtMostSetting(&PAIRS, "MOST"), Default::List),
        ),
    ]);
    let ask = |body: &str| {
        let value = shape::read(body.as_bytes()).unwrap();
        match shape::hold(&SHAPE, &value) {
            Ok(value) => written(&value),
            Err(fail) => refused(fail),
        }
    };
    assert_eq!(ask(r#"{"pairs":[1,"2"]}"#), r#"{"pairs":[1,2],"files":[]}"#);
    let error = |at: &str| {
        format!(
            r#"{{"type":"value_error","loc":["body","{at}"],"msg":"Value error, Send them in pairs."}}"#
        )
    };
    assert_eq!(
        ask(r#"{"pairs":[1],"files":[1]}"#),
        format!(
            r#"!422 {{"detail":[{},{}]}}"#,
            error("pairs"),
            error("files")
        )
    );
    // it isn't asked of what isn't a list
    assert!(ask(r#"{"pairs":["x"]}"#).contains("int_parsing"));
}

#[test]
fn a_row_s_id_is_a_number_a_row_can_have() {
    let id = |text| shape::row(&shape::path_int(text).unwrap());
    assert_eq!(id("7").unwrap(), 7);
    assert_eq!(id("-9223372036854775808").unwrap(), i64::MIN);
    for text in ["9223372036854775808", "-9223372036854775809"] {
        let fail = id(text).unwrap_err();
        assert_eq!(refused(fail), r#"!404 {"detail":"Not found."}"#);
    }
}

/// The bytes of what is answered a body that is refused, 0 for one that is taken
fn said_of(shape: &Shape, body: &str) -> usize {
    let read = shape::read(body.as_bytes());
    match read.and_then(|value| shape::hold(shape, &value)) {
        Ok(_) => 0,
        Err(fail) => refused(fail).len(),
    }
}

#[test]
fn a_long_name_over_many_wrong_values_isn_t_said_for_each() {
    let shape = shape_of("dicts").unwrap();
    let name = "n".repeat(32_000);
    let many: Vec<String> = (0..4_000).map(|i| format!("\"{i}\":1")).collect();
    let said = said_of(&shape, &format!("{{\"{name}\":{{{}}}}}", many.join(",")));
    // 33 times the name is what a megabyte has room for
    assert!(said > 32 * 32_000 && said < 2 << 20, "{said}");
    // names that aren't long are all said
    let many: Vec<String> = (0..8_000).map(|i| format!("\"{i}\":1")).collect();
    let body = format!("{{\"{}\":{{{}}}}}", "n".repeat(100), many.join(","));
    assert!(said_of(&shape, &body) > 8_000 * 150);
    // one longer than all of that is said once, never not at all
    let name = "n".repeat(3 << 20);
    assert!(said_of(&shape, &format!("{{\"{name}\":5}}")) > 3 << 20);
    // and a surrogate after all that can be said is found
    const TEXTS: Is = dict(&Is::Text, &TO_2, NO_MOST);
    const SHAPE: Shape = of(&[whole(dict(&Is::Text, &TEXTS, NO_MOST))]);
    let many: Vec<String> = (0..4_000).map(|i| format!("\"{i}\":1")).collect();
    let name = "n".repeat(32_000);
    let body = format!("{{\"{name}\":{{{},\"z\":\"\\ud800\"}}}}", many.join(","));
    let value = shape::read(body.as_bytes()).unwrap();
    let fail = shape::hold(&SHAPE, &value).unwrap_err();
    assert_eq!(refused(fail), UNSAVABLE);
}

#[test]
fn a_wrong_value_is_never_in_what_is_shown() {
    let value = shape::read(br#"{"secret name":"secret text"}"#).unwrap();
    let shape = shape_of("dict to 2").unwrap();
    let fail = shape::hold(&shape, &value).unwrap_err();
    assert_eq!(format!("{fail:?}"), "Fail { status: 422, code: None }");
    let wrong = Wrong {
        kind: "missing",
        at: vec![Value::Str("secret name".to_owned())],
        words: "secret text".to_owned(),
    };
    assert_eq!(format!("{wrong:?}"), "Wrong(missing)");
    let said = refused(Fail::wrong(vec![wrong]));
    assert_eq!(
        said,
        r#"!422 {"detail":[{"type":"missing","loc":["secret name"],"msg":"secret text"}]}"#
    );
}

#[test]
fn no_body_takes_the_square_of_its_size() {
    const SIZE: usize = 1 << 20;
    let times = |piece: &str| piece.repeat(SIZE / piece.len());
    let numbered = |around: &dyn Fn(usize) -> String| {
        let all: Vec<String> = (0..SIZE / 20).map(around).collect();
        all.join(",")
    };
    let bodies = [
        times("["),
        times("\""),
        times("\\"),
        times("1"),
        format!("\"{}\"", times("\\ud800")),
        format!("\"{}\"", times("\\u0041")),
        format!("\"{}\"", times("\\ud83d\\ude00")),
        format!("[{}1]", times("1.5,")),
        format!("[{}1]", times("\"\\udc00\",")),
        format!("[{}1]", times(&format!("1.{} ,", "0".repeat(10_000)))),
        format!("1.{}", times("0")),
        format!("{{{}}}", numbered(&|i| format!("\"\\ud800{i}\":{i}"))),
        format!("{{{}}}", numbered(&|i| format!("\"{i}\":{{\"{i}\":[]}}"))),
        format!(
            "{{\"{}\":{{{}}}}}",
            times("n"),
            numbered(&|i| format!("\"{i}\":1"))
        ),
    ];
    let started = Instant::now();
    let mut taken = 0;
    for body in bodies {
        for name in ["any", "dicts", "fields", "exact", "ints", "typed"] {
            let said = held(
                &shape_of(name).unwrap(),
                Some(b"application/json"),
                body.as_bytes(),
            );
            // an error for every few bytes of the body, and a megabyte of names
            assert!(said.len() < 64 * SIZE);
            taken += usize::from(!said.starts_with('!'));
        }
    }
    assert!(taken > 5, "{taken}");
    // all of it takes a few seconds: one of them by the square of its size would take hours
    assert!(started.elapsed() < Duration::from_secs(300));
}

// ---------------------------------------------------------------- each route's

const SHAPES: &str = include_str!("../../../tests/fixtures/recorded/http/shapes.tsv");

/// The recorded types that aren't a model's name
const PLAIN: [&str; 9] = [
    "str", "int", "float", "bool", "any", "literal", "list", "dict", "union",
];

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

/// The name pydantic has for a choice
fn label(is: &Is) -> String {
    match is {
        Is::Text => "str".to_owned(),
        Is::Long { .. } => "constrained-str".to_owned(),
        Is::Whole => "int".to_owned(),
        Is::Number => "float".to_owned(),
        Is::Yes => "bool".to_owned(),
        Is::Strict(is) => label(is),
        Is::One(words) => format!("literal['{}']", words.join("','")),
        Is::Dict { name, of, .. } => format!("dict[{},{}]", label(name), label(of)),
        _ => "?".to_owned(),
    }
}

/// One value of a shape, as shapes.tsv writes one
struct Row {
    kind: &'static str,
    null: bool,
    default: String,
    limits: Vec<String>,
    /// What is inside it
    inside: Vec<(String, &'static Is, bool)>,
}

fn row_of(is: &'static Is) -> Row {
    let plain = |kind| Row {
        kind,
        null: false,
        default: String::new(),
        limits: Vec::new(),
        inside: Vec::new(),
    };
    let with = |kind, limits: Vec<String>| Row {
        limits,
        ..plain(kind)
    };
    let most = |most: usize| (most != NO_MOST).then(|| format!("max_length={most}"));
    let least = |least: usize| (least > 0).then(|| format!("min_length={least}"));
    let model = |shape: &'static Shape, limits| Row {
        limits,
        inside: shape
            .fields
            .iter()
            .map(|field| (format!(".{}", field.name), &field.is, field.needed))
            .collect(),
        ..plain("model")
    };
    let unsent = |is, default: Default| Row {
        default: match default {
            Default::Null => "null".to_owned(),
            Default::Yes(yes) => yes.to_string(),
            Default::Int(n) => n.to_string(),
            Default::Text(text) => format!("\"{text}\""),
            Default::List => "[]".to_owned(),
            Default::Object => "{}".to_owned(),
        },
        ..row_of(is)
    };
    match is {
        Is::Text => plain("str"),
        Is::Long { least: l, most: m } => {
            with("str", least(*l).into_iter().chain(most(*m)).collect())
        }
        Is::Day => with("str", vec![r"pattern=^\d{4}-\d{2}-\d{2}$".to_owned()]),
        Is::Whole => plain("int"),
        Is::Int { from, to } => with("int", vec![format!("ge={from}"), format!("le={to}")]),
        Is::AtLeast(from) => with("int", vec![format!("ge={from}")]),
        Is::Number => plain("float"),
        Is::Yes => plain("bool"),
        Is::Strict(is) => {
            let mut row = row_of(is);
            row.limits.insert(0, "strict".to_owned());
            row
        }
        Is::One(words) => with(
            "literal",
            vec![format!("expected=[\"{}\"]", words.join("\",\""))],
        ),
        Is::Only(yes) => with("literal", vec![format!("expected=[{yes}]")]),
        Is::List {
            of,
            least: l,
            most: m,
        } => Row {
            inside: vec![("[]".to_owned(), of, true)],
            ..with("list", least(*l).into_iter().chain(most(*m)).collect())
        },
        Is::Dict { name, of, most: m } => Row {
            inside: vec![
                ("{key}".to_owned(), name, true),
                ("{}".to_owned(), of, true),
            ],
            ..with("dict", most(*m).into_iter().collect())
        },
        Is::Any => plain("any"),
        Is::Inner(shape) => model(shape, Vec::new()),
        Is::Exact(shape) => model(shape, vec!["extra=forbid".to_owned()]),
        Is::Either(choices) => Row {
            inside: choices
                .iter()
                .enumerate()
                .map(|(n, (name, is))| {
                    assert_eq!(label(is), *name);
                    (format!("|{n}"), is, true)
                })
                .collect(),
            ..plain("union")
        },
        Is::Null(is) => Row {
            null: true,
            default: "null".to_owned(),
            ..row_of(is)
        },
        Is::Or(is, default) | Is::Sent(is, default) => unsent(is, *default),
        Is::Checked(is, _) | Is::AtMostSetting(is, _) => {
            let mut row = row_of(is);
            row.limits.push("validator".to_owned());
            row
        }
    }
}

/// The lines of a value and of all that is inside it
fn lines_of(from: &str, name: &str, is: &'static Is, needed: bool, out: &mut Vec<String>) {
    let row = row_of(is);
    let null = if row.null { "|null" } else { "" };
    let (needed, default) = match needed {
        true => ("yes", ""),
        false => ("no", row.default.as_str()),
    };
    let limits = row.limits.join(" ");
    let kind = row.kind;
    out.push(format!(
        "{from}\t{name}\t{kind}{null}\t{needed}\t{default}\t{limits}"
    ));
    for (step, is, needed) in row.inside {
        let inside = format!("{name}{step}");
        lines_of(from, inside.trim_start_matches('.'), is, needed, out);
    }
}

/// A route's lines, as shapes.tsv has them
fn ours(m: M, route: &'static Route) -> Vec<String> {
    let mut out = Vec::new();
    for field in shapes::path(route.at.1) {
        // none of a path's has anything inside
        let row = match &field.is {
            Is::Text => "str\tyes\t\t",
            Is::Whole => "int\tyes\t\t",
            Is::One(words) if words.join("|") == "front|back" => {
                "literal\tyes\t\texpected=[\"front\",\"back\"]"
            }
            _ => "?",
        };
        out.push(format!("path\t{}\t{row}", field.name));
    }
    for field in shapes::query((m, route.at.1)) {
        lines_of("query", field.name, &field.is, field.needed, &mut out);
    }
    match route.shape {
        None => {}
        Some(Shape { fields, absent }) => match fields {
            [all] if all.name.is_empty() => {
                let mut whole = Vec::new();
                lines_of("body", "", &all.is, true, &mut whole);
                if *absent {
                    for first in whole.iter_mut().take(1) {
                        *first = first.replacen("model\tyes\t\t", "model|null\tno\t\t", 1);
                    }
                }
                out.append(&mut whole);
            }
            _ => {
                let first = if *absent {
                    "model|null\tno\t\t"
                } else {
                    "model\tyes\t\t"
                };
                out.push(format!("body\t\t{first}"));
                for field in *fields {
                    lines_of("body", field.name, &field.is, field.needed, &mut out);
                }
            }
        },
    }
    out
}

/// shapes.tsv's lines of each route, a model's name as `model` and a validator's left out
fn recorded() -> io::Result<BTreeMap<(String, String), Vec<String>>> {
    let mut all: BTreeMap<(String, String), Vec<String>> = BTreeMap::new();
    for line in SHAPES.lines().skip(1) {
        let [m, path, from, name, kind, needed, default, limits] =
            line.split('\t').collect::<Vec<_>>()[..]
        else {
            return Err(unreadable("a line of other than eight cells"));
        };
        let (kind, null) = match kind.strip_suffix("|null") {
            Some(kind) => (kind, "|null"),
            None => (kind, ""),
        };
        let kind = if PLAIN.contains(&kind) { kind } else { "model" };
        let limits = match limits.split_once("validator=") {
            Some((before, _)) => format!("{before}validator"),
            None => limits.to_owned(),
        };
        let line = format!("{from}\t{name}\t{kind}{null}\t{needed}\t{default}\t{limits}");
        let of = all.entry((m.to_owned(), path.to_owned())).or_default();
        of.push(line);
    }
    Ok(all)
}

/// A route of the table, by what shapes.tsv calls it
fn route_of(m: &str, path: &str) -> Option<&'static Route> {
    // the feed's HEAD is its GET's row
    let m = if m == "HEAD" { M::Get } else { method(m) };
    table::all().find(|route| route.at == (m, path))
}

#[test]
fn the_shapes_are_the_recorded_ones() {
    let recorded = recorded().unwrap();
    let mut wrong = Vec::new();
    for ((m, path), lines) in &recorded {
        let route = route_of(m, path).unwrap_or_else(|| panic!("{m} {path}: no row"));
        let ours = ours(method(m), route);
        for n in 0..lines.len().max(ours.len()) {
            if lines.get(n) != ours.get(n) {
                wrong.push(format!(
                    "{m} {path}: {:?}\n  not {:?}",
                    ours.get(n),
                    lines.get(n)
                ));
            }
        }
    }
    assert!(wrong.is_empty(), "{}", shown(&wrong));
    // and the other way: no row has a shape of which nothing is recorded
    for route in table::all() {
        let (m, path) = route.at;
        let known = recorded
            .keys()
            .any(|(name, of)| method(name) == m && of == path);
        assert!(known || ours(m, route).is_empty(), "{m:?} {path}");
    }
}

#[test]
fn every_row_has_its_shape() {
    let (mut bodies, mut queries) = (0, 0);
    for route in table::all() {
        let (m, path) = route.at;
        assert_eq!(
            route.body == Body::Json,
            route.shape.is_some(),
            "{m:?} {path}"
        );
        bodies += usize::from(route.shape.is_some());
        queries += usize::from(!shapes::query(route.at).is_empty());
    }
    assert_eq!((bodies, queries), (157, 27));
    let recorded = recorded().unwrap();
    let having = |from: &str| {
        let has = |lines: &&Vec<String>| lines.iter().any(|line| line.starts_with(from));
        recorded.values().filter(has).count()
    };
    // the feed's HEAD is recorded beside its GET
    assert_eq!((having("body"), having("query")), (157, 28));
}

/// Calls `each` with the name of every field in it
fn each_field(shape: &'static Shape, each: &mut impl FnMut(&'static str, &'static Is)) {
    fn inside(is: &'static Is, each: &mut impl FnMut(&'static str, &'static Is)) {
        for (_, is, _) in row_of(is).inside {
            each("", is);
            inside(is, each);
        }
    }
    for field in shape.fields {
        each(field.name, &field.is);
        inside(&field.is, each);
    }
}

#[test]
fn what_a_route_is_left_to_ask_is_named_here() {
    let (mut settings, mut sent) = (BTreeSet::new(), BTreeSet::new());
    for route in table::all() {
        let Some(shape) = route.shape else {
            continue;
        };
        each_field(shape, &mut |name, is| match is {
            Is::AtMostSetting(_, setting) => {
                settings.insert(format!("{} {name} {setting}", route.at.1));
            }
            Is::Sent(..) => {
                sent.insert(route.at.1);
            }
            _ => {}
        });
    }
    let most = "/api/profiles/{pid}/documents/add files UPLOAD_MAX_FILES";
    assert_eq!(settings.into_iter().collect::<Vec<_>>(), [most]);
    assert_eq!(
        sent.into_iter().collect::<Vec<_>>(),
        [
            "/api/profiles/{pid}/doc-rules",
            "/api/profiles/{pid}/doc-rules/{rid}",
            "/api/profiles/{pid}/doc-views",
            "/api/profiles/{pid}/documents/bulk",
            "/api/profiles/{pid}/documents/{doc}/details",
            "/api/profiles/{pid}/insurance",
            "/api/profiles/{pid}/insurance/{iid}",
            "/api/profiles/{pid}/prep/{prep_id}",
            "/api/profiles/{pid}/settings/{key}",
            "/api/settings/install/defaults/{key}",
            "/api/settings/install/{key}",
            "/api/settings/install/{key}/effects",
            "/api/settings/user/{key}",
        ]
    );
}

/// A path's or a query's text, its `%41` and, in a query, its `+` read
fn unquoted(text: &str, plus: bool) -> String {
    let mut out = Vec::new();
    let mut bytes = text.bytes();
    while let Some(byte) = bytes.next() {
        let hex = |bytes: &mut dyn Iterator<Item = u8>| {
            let digit = |byte: Option<u8>| char::from(byte?).to_digit(16);
            Some(digit(bytes.next())? * 16 + digit(bytes.next())?)
        };
        out.push(match byte {
            b'%' => hex(&mut bytes)
                .and_then(|n| u8::try_from(n).ok())
                .unwrap_or(b'?'),
            b'+' if plus => b' ',
            byte => byte,
        });
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// A request asked of its route: what 0.4.2 answers where its shape isn't the route's, or None where it is held
fn asked(m: &str, address: &str, kind: Option<&str>, body: &[u8]) -> Option<String> {
    let (path, query) = address.split_once('?').unwrap_or((address, ""));
    let Some((route, ids)) = table::find(method(m), &unquoted(path, false)) else {
        return Some(format!("no route for {m} {address}"));
    };
    let pairs = query.split('&').filter(|pair| !pair.is_empty());
    let pairs = pairs.map(|pair| pair.split_once('=').unwrap_or((pair, "")));
    let query = Query(
        pairs
            .map(|(k, v)| (unquoted(k, true), unquoted(v, true)))
            .collect(),
    );
    let held = shape::came(kind.map(str::as_bytes), body)
        .and_then(|came| shape::ask(route, &ids, &query, came, &|_| 20_000));
    held.err().map(refused)
}

/// The routes whose body with a lone surrogate 0.4.2 reads and answers with something else. The surrogate is in text
/// with no limit, which pydantic doesn't look at: 0.4.2 refuses it only where it is saved, and these say what else is
/// wrong first, or have no use for the text. Here no value can hold one, so it is refused at once, in the same words
const READ_ON: [&str; 59] = [
    "DELETE /api/me/passkeys/{pk}",
    "DELETE /api/profiles/{pid}",
    "DELETE /api/profiles/{pid}/medications/supply/counts/{i}",
    "DELETE /api/users/{uid}",
    "PATCH /api/me/passkeys/{pk}",
    "PATCH /api/profiles/{pid}/calendar",
    "POST /api/backups/check",
    "POST /api/login",
    "POST /api/login/code",
    "POST /api/login/oidc/return",
    "POST /api/login/passkey",
    "POST /api/login/passkey/options",
    "POST /api/me/2fa/confirm",
    "POST /api/me/2fa/off",
    "POST /api/me/2fa/recovery-codes",
    "POST /api/me/2fa/start",
    "POST /api/me/oidc/start",
    "POST /api/me/passkeys",
    "POST /api/me/passkeys/options",
    "POST /api/me/password",
    "POST /api/me/reauth",
    "POST /api/ownerless/{pid}/owner",
    "POST /api/profiles",
    "POST /api/profiles/{pid}/calendar",
    "POST /api/profiles/{pid}/costs/bills",
    "POST /api/profiles/{pid}/costs/plans",
    "POST /api/profiles/{pid}/documents/search",
    "POST /api/profiles/{pid}/edits",
    "POST /api/profiles/{pid}/edits/result-day",
    "POST /api/profiles/{pid}/emergency/pdf",
    "POST /api/profiles/{pid}/journal",
    "POST /api/profiles/{pid}/journal/group",
    "POST /api/profiles/{pid}/medications/doses",
    "POST /api/profiles/{pid}/medications/own",
    "POST /api/profiles/{pid}/medications/reminders",
    "POST /api/profiles/{pid}/medications/stopped",
    "POST /api/profiles/{pid}/medications/supply/counts",
    "POST /api/profiles/{pid}/person/heights",
    "POST /api/profiles/{pid}/settings/reset",
    "POST /api/profiles/{pid}/uploads/{upload_id}/import",
    "POST /api/settings/install/ocr/download",
    "POST /api/setup",
    "POST /api/users",
    "POST /api/users/{uid}/oidc",
    "PUT /api/me/notify",
    "PUT /api/profiles/{pid}/costs/mark",
    "PUT /api/profiles/{pid}/emergency",
    "PUT /api/profiles/{pid}/family/hidden",
    "PUT /api/profiles/{pid}/followups/{fid}",
    "PUT /api/profiles/{pid}/imports/{iid}/name",
    "PUT /api/profiles/{pid}/journal/spots/{sid}",
    "PUT /api/profiles/{pid}/medications/supply",
    "PUT /api/profiles/{pid}/medications/taking",
    "PUT /api/profiles/{pid}/members",
    "PUT /api/profiles/{pid}/person",
    "PUT /api/profiles/{pid}/requests/{rid}",
    "PUT /api/profiles/{pid}/settings/{key}/name",
    "PUT /api/settings/install/notify/token",
    "PUT /api/settings/install/oidc",
];

#[test]
fn every_wrong_body_as_recorded() {
    let scene = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../tests/fixtures/recorded/http/scenes/ground");
    let list = |name: &str| {
        let Value::Array(items) = parsed(&fs::read_to_string(scene.join(name)).unwrap()).unwrap()
        else {
            panic!("{name}");
        };
        items.into_iter().map(|item| match item {
            Value::Array(cells) => cells,
            _ => panic!("not a list"),
        })
    };
    let text = |value: &Value| match value {
        Value::Str(text) => text.clone(),
        value => written(value),
    };
    let answers: BTreeMap<String, String> = list("answers.json")
        .map(|cells| {
            (
                text(&cells[0]),
                format!("!{} {}", text(&cells[1]), written(&cells[3])),
            )
        })
        .collect();
    let forms: BTreeMap<String, String> = list("table.json")
        .map(|cells| (text(&cells[0]), text(&cells[1])))
        .filter(|(label, _)| label.ends_with(']'))
        .collect();
    let (mut lines, mut same, mut read_on, mut off) = (0, 0, BTreeSet::new(), 0);
    let mut wrong = Vec::new();
    for line in unpacked("wrong_forms.tsv.gz").unwrap().lines() {
        let [label, m, address, body] = line.split('\t').collect::<Vec<_>>()[..] else {
            panic!("{line}");
        };
        lines += 1;
        let recorded = &answers[&forms[label]];
        let body = if body == "-" {
            String::new()
        } else {
            string(body).unwrap()
        };
        let ours = asked(m, address, Some("application/json"), body.as_bytes());
        let path = address.split_once('?').map_or(address, |(path, _)| path);
        let (route, _) = table::find(method(m), &unquoted(path, false)).unwrap();
        // by what its answer says, 0.4.2 refused it for its shape
        let for_its_shape = recorded.starts_with("!422 {\"detail\":[")
            || [UNSAVABLE, TOO_DEEP].contains(&recorded.as_str());
        match ours {
            // connected sources are off: 0.4.2 says so before it looks at what was sent, and so does this row
            _ if route.connected && !for_its_shape => off += 1,
            Some(ours) if ours == *recorded => same += 1,
            Some(ours)
                if ours == UNSAVABLE
                    && !for_its_shape
                    && label.ends_with(" [body lone-surrogate]") =>
            {
                let route = label.trim_end_matches(" [body lone-surrogate]");
                read_on.insert(route.to_owned());
            }
            None if !for_its_shape => {}
            ours => wrong.push(format!("{label}: {ours:?}\n  not {recorded}")),
        }
    }
    assert!(wrong.is_empty(), "{}", shown(&wrong));
    assert_eq!((lines, forms.len()), (3_548, 3_548));
    assert_eq!(read_on.into_iter().collect::<Vec<_>>(), READ_ON);
    assert_eq!((same, off), (2_486, 102));
}

#[test]
fn a_path_s_errors_come_first_then_the_query_s_then_the_body_s() {
    let json = Some("application/json");
    let int = |from: &str, name: &str| {
        format!(
            r#"{{"type":"int_parsing","loc":["{from}","{name}"],"msg":"Input should be a valid integer, unable to parse string as an integer"}}"#
        )
    };
    let bool = r#"{"type":"bool_parsing","loc":["query","records"],"msg":"Input should be a valid boolean, unable to interpret input"}"#;
    let missing = r#"{"type":"missing","loc":["body"],"msg":"Field required"}"#;
    let path = "/api/profiles/x/labmaps/y?records=maybe";
    let errors = [int("path", "pid"), int("path", "mid"), bool.to_owned()].join(",");
    let all = |last: String| Some(format!(r#"!422 {{"detail":[{errors},{last}]}}"#));
    let text =
        r#"{"type":"string_type","loc":["body","target"],"msg":"Input should be a valid string"}"#;
    assert_eq!(
        asked("PATCH", path, json, b"{\"target\":5}"),
        all(text.to_owned())
    );
    // no body, and one that isn't JSON's
    assert_eq!(asked("PATCH", path, json, b""), all(missing.to_owned()));
    assert_eq!(asked("PATCH", path, None, b""), all(missing.to_owned()));
    let object = r#"{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary or object to extract fields from"}"#;
    assert_eq!(asked("PATCH", path, None, b"{}"), all(object.to_owned()));
    // what can't be read as JSON is said alone
    assert_eq!(asked("PATCH", path, json, b"{"), Some(not_json(1)));
    assert_eq!(
        asked("PATCH", path, json, b"\xff"),
        Some(NOT_READ.to_owned())
    );
}

// each answer is 0.4.2's own, with its setting at 3
#[test]
fn an_upload_s_files_are_as_many_as_the_setting_says() {
    let ask = |body: &str| {
        let (route, ids) = table::find(M::Post, "/api/profiles/1/documents/add").unwrap();
        let came = shape::came(Some(b"application/json"), body.as_bytes()).unwrap();
        let setting = |name| {
            assert_eq!(name, "UPLOAD_MAX_FILES");
            3
        };
        let held = shape::ask(route, &ids, &sent(&[]), came, &setting);
        held.err().map(refused)
    };
    let files = r#"{"type":"value_error","loc":["body","files"],"msg":"Value error, An upload holds at most 3 files."}"#;
    assert_eq!(ask(r#"{"upload":1,"files":["a","b","c"]}"#), None);
    assert_eq!(
        ask(r#"{"upload":1,"files":["a","b","c","d"]}"#),
        Some(format!(r#"!422 {{"detail":[{files}]}}"#))
    );
    let upload = r#"{"type":"int_parsing","loc":["body","upload"],"msg":"Input should be a valid integer, unable to parse string as an integer"}"#;
    let one = r#"{"type":"bool_parsing","loc":["body","one"],"msg":"Input should be a valid boolean, unable to interpret input"}"#;
    assert_eq!(
        ask(r#"{"upload":"x","files":["a","b","c","d"],"one":"maybe"}"#),
        Some(format!(r#"!422 {{"detail":[{upload},{files},{one}]}}"#))
    );
    // what is wrong with a file is said in its place
    let short = r#"{"type":"string_too_short","loc":["body","files",3],"msg":"String should have at least 1 character"}"#;
    assert_eq!(
        ask(r#"{"upload":1,"files":["a","b","c",""]}"#),
        Some(format!(r#"!422 {{"detail":[{short}]}}"#))
    );
}

#[test]
fn a_request_that_is_right_is_given_to_its_route_whole() {
    let given = |m, path: &str, pairs: &[(&str, &str)], body: &[u8]| {
        let (route, ids) = table::find(m, path).unwrap();
        let came = shape::came(Some(b"application/json"), body).unwrap();
        let held = shape::ask(route, &ids, &sent(pairs), came, &|_| 20_000).unwrap();
        let [path, query] = [held.path, held.query].map(|held| written(&Value::Object(held)));
        format!("{path} {query} {}", written(&held.sent))
    };
    assert_eq!(
        given(M::Get, "/api/profiles/7/activity", &[("limit", "5")], b""),
        r#"{"pid":7} {"actor":null,"action":null,"before":null,"limit":5,"group":null} null"#
    );
    assert_eq!(
        given(
            M::Head,
            "/api/profiles/7/calendar.ics",
            &[("token", "t")],
            b""
        ),
        r#"{"pid":7} {"token":"t"} null"#
    );
    assert_eq!(
        given(M::Get, "/api/profiles/7/documents/5/pages/2.png", &[], b""),
        r#"{"pid":7,"doc":"5","part":"pages/2.png"} {} null"#
    );
    // a body that may be left out
    for body in [&b""[..], b"null"] {
        assert_eq!(
            given(M::Post, "/api/settings/install/updates/seen", &[], body),
            "{} {} null"
        );
    }
}

#[test]
fn a_scan_s_answer_decides_ten_thousand_values_and_no_more() {
    let refs = |n: usize| vec!["\"a\""; n].join(",");
    let ask = |one: usize, other: usize| {
        let change = r#""add":{"b":{}}"#;
        let body = format!(
            "{{\"confirm\":[{}],\"leave\":[{}],{change}}}",
            refs(one),
            refs(other)
        );
        asked(
            "POST",
            "/api/profiles/1/jobs/1/scan",
            Some("application/json"),
            body.as_bytes(),
        )
    };
    assert_eq!(ask(5_000, 4_999), None);
    let many = r#"!422 {"detail":[{"type":"value_error","loc":["body"],"msg":"Value error, Too many values decided at once."}]}"#;
    assert_eq!(ask(5_000, 5_000).as_deref(), Some(many));
}

#[test]
fn names_are_said_again_up_to_a_megabyte_and_no_further() {
    let json = Some("application/json");
    let errors = |path: &str, body: &str| {
        let said = asked("POST", path, json, body.as_bytes()).unwrap();
        said.matches("\"type\":").count()
    };
    // two errors, each with `body`, `dates`, the name and the name of its value: a megabyte of names, then a byte more
    let reread = "/api/profiles/1/jobs/1/reread";
    let name = "n".repeat((1 << 19) - 10);
    let dates = |second: &str| format!("{{\"dates\":{{\"{name}\":{{\"a\":1,\"{second}\":1}}}}}}");
    assert_eq!(errors(reread, &dates("b")), 2);
    assert_eq!(errors(reread, &dates("bc")), 1);
    // and of a model under a name: `body`, `units`, the name, then `choice` and `target`
    let confirm = "/api/profiles/1/jobs/1/confirm";
    let units = |length: usize| {
        let name = "n".repeat(length);
        format!("{{\"units\":{{\"{name}\":{{\"choice\":1,\"target\":1}}}}}}")
    };
    assert_eq!(errors(confirm, &units((1 << 19) - 15)), 2);
    assert_eq!(errors(confirm, &units((1 << 19) - 14)), 1);
}
