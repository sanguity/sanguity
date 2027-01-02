//! What a request's JSON body, query and path are read as, and the words of each refusal, against 0.4.2's:
//! tools/pycompat_tables/shape_values.py has FastAPI and pydantic answer drawn requests, wrong_forms.py has the
//! recorder's

use std::fs::File;
use std::io::{self, ErrorKind, Read};
use std::path::Path;
use std::time::{Duration, Instant};

use actions::done::{Kind, Said};
use actions::{ActionError, Denied};
use flate2::read::GzDecoder;
use pycompat::json::{self, Object, Options, Style, Value};
use records::{LogicError, Refusal};
use server::fail::{Fail, Wrong};
use server::http::reply::Sent;
use server::http::req::Query;
use server::table::shape::{self, Came, Default, Field, Is, NO_MOST, Shape, may, need, whole};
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
