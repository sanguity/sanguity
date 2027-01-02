//! What a request's JSON body, query and path are read as, and the words of each refusal, against 0.4.2's:
//! tools/pycompat_tables/shape_values.py has FastAPI and pydantic answer drawn requests, wrong_forms.py has the
//! recorder's

use std::fs::File;
use std::io::{self, ErrorKind, Read};
use std::path::Path;

use actions::done::{Kind, Said};
use actions::{ActionError, Denied};
use flate2::read::GzDecoder;
use pycompat::json::{self, Object, Options, Style, Value};
use records::{LogicError, Refusal};
use server::fail::Fail;
use server::http::reply::Sent;
use server::table::shape::{self, Came};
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
    let kind = match fail.told() {
        Some(_) => "text/plain; charset=utf-8",
        None => "application/json",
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
