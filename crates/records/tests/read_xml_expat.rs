//! The XML reader held to what expat gives for the same made-up documents: every event with its place, every piece of
//! text, the message of each refusal, each encoding a declaration can name, and the characters a name takes.

use pycompat::json::{self, Int, Options, Value};
use records::import::Limits;
use records::read::xml::{Doctype, Event, Reader, Rules, XmlError};
use records::read::xml_names::{is_name, is_name_start};

const TABLE: &str = include_str!("data/xml_expat.tsv");

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "not a text",
    }
}

/// A list's member
fn at(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn number(v: &Value) -> u64 {
    match v {
        Value::Int(Int::Small(n)) => u64::try_from(*n).unwrap_or(u64::MAX),
        _ => u64::MAX,
    }
}

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn rows(kind: &'static str) -> impl Iterator<Item = (Value, Value)> {
    TABLE.lines().filter_map(move |line| {
        let mut columns = line.split('\t');
        (columns.next() == Some(kind)).then(|| {
            (
                read(columns.next().unwrap_or_default()),
                read(columns.next().unwrap_or_default()),
            )
        })
    })
}

#[derive(Debug, PartialEq)]
enum Seen {
    Start(String, Vec<(String, String)>, u64),
    Text(String, u64),
    End(String, u64),
}

fn expected(event: &Value) -> Seen {
    match text(at(event, 0)) {
        "S" => Seen::Start(
            text(at(event, 1)).to_owned(),
            list(at(event, 2))
                .iter()
                .map(|a| (text(at(a, 0)).to_owned(), text(at(a, 1)).to_owned()))
                .collect(),
            number(at(event, 3)),
        ),
        "T" => Seen::Text(text(at(event, 1)).to_owned(), number(at(event, 2))),
        _ => Seen::End(text(at(event, 1)).to_owned(), number(at(event, 2))),
    }
}

fn run(doc: &[u8], doctype: Doctype) -> (Vec<Seen>, String) {
    let mut reader = Reader::new(doc, Rules::new(doctype, Limits::default().xml));
    let mut seen = Vec::new();
    let end = loop {
        match reader.next() {
            Ok(Some(Event::Start { name, attrs, at })) => seen.push(Seen::Start(
                name.universal(),
                attrs
                    .iter()
                    .map(|(n, v)| (n.universal(), v.to_owned()))
                    .collect(),
                at,
            )),
            Ok(Some(Event::Text { text, at })) => seen.push(Seen::Text(text.into_owned(), at)),
            Ok(Some(Event::End { name, end })) => seen.push(Seen::End(name.universal(), end)),
            Ok(None) => break "ok".to_owned(),
            Err(XmlError::Declared) => break "declared".to_owned(),
            Err(XmlError::Encoding) => break "lookup".to_owned(),
            Err(XmlError::MultiByte) => break "multibyte".to_owned(),
            Err(e) => break e.words().unwrap_or_else(|| format!("{e:?}")),
        }
    };
    (seen, end)
}

/// A document's bytes, written one character each
fn bytes(v: &Value) -> Vec<u8> {
    text(v)
        .chars()
        .map(|c| u8::try_from(c).unwrap_or(0))
        .collect()
}

#[test]
fn expat_table_matches() {
    let mut count = 0;
    let mut differ = Vec::new();
    for (mode, row) in rows("doc") {
        let doctype = match text(&mode) {
            "refuse" => Doctype::Refuse,
            _ => Doctype::SubsetWithoutEntities,
        };
        let doc = bytes(&list(&row)[0]);
        let said = &list(&row)[1];
        let events: Vec<Seen> = list(field(said, "events")).iter().map(expected).collect();
        let end = text(field(said, "end"));
        let got = run(&doc, doctype);
        count += 1;
        // what was given before a DOCTYPE or an entity is nothing, as a refused document is not used
        if got != (events, end.to_owned()) && differ.len() < 12 {
            differ.push(format!(
                "{doctype:?} {:?}\n  want {end} {:?}\n  got  {} {:?}",
                String::from_utf8_lossy(&doc),
                list(field(said, "events"))
                    .iter()
                    .map(expected)
                    .collect::<Vec<_>>(),
                got.1,
                got.0
            ));
        }
    }
    assert!(count > 1500, "{count} documents");
    assert!(differ.is_empty(), "{}", differ.join("\n"));
}

#[test]
fn encodings_are_read_as_expat_reads_them() {
    let maps: Vec<Value> = rows("map").map(|(_, read)| read).collect();
    let mut count = 0;
    let mut differ = Vec::new();
    for (name, said) in rows("codec") {
        let name = text(&name);
        let head = format!("<?xml version=\"1.0\" encoding=\"{name}\"?>");
        let (_, end) = run(format!("{head}<a/>").as_bytes(), Doctype::Refuse);
        count += 1;
        let want = match &said {
            Value::Str(s) if s == "utf-16" => {
                "encoding specified in XML declaration is incorrect: line 1, column 30".to_owned()
            }
            Value::Str(s) if s == "refused" => "unknown encoding: line 1, column 30".to_owned(),
            Value::Str(s) => s.clone(),
            _ => "ok".to_owned(),
        };
        if end != want {
            differ.push(format!("{name}: {end}, not {want}"));
            continue;
        }
        let Value::Int(Int::Small(map)) = said else {
            continue;
        };
        let map = maps
            .get(usize::try_from(map).unwrap_or(0))
            .map_or(&[][..], list);
        for (byte, want) in std::iter::once(b'~').chain(128..=255).zip(map) {
            let mut doc = format!("{head}<a>").into_bytes();
            doc.push(byte);
            doc.extend_from_slice(b"</a>");
            let (seen, end) = run(&doc, Doctype::Refuse);
            let got: String = seen
                .iter()
                .filter_map(|e| match e {
                    Seen::Text(t, _) => Some(t.as_str()),
                    _ => None,
                })
                .collect();
            let got = (end == "ok").then_some(got);
            let want = (*want != Value::Null).then(|| text(want).to_owned());
            if got != want && differ.len() < 20 {
                differ.push(format!("{name} {byte:#x}: {got:?} ({end}), not {want:?}"));
            }
        }
    }
    assert!(count > 900, "{count} names");
    assert!(differ.is_empty(), "{}", differ.join("\n"));
}

#[test]
fn names_take_the_characters_expat_takes() {
    let mut count = 0;
    for (kind, ranges) in rows("names") {
        let wanted = |c: u32| {
            list(&ranges)
                .iter()
                .any(|r| (number(at(r, 0))..=number(at(r, 1))).contains(&u64::from(c)))
        };
        let takes: fn(char) -> bool = match text(&kind) {
            "start" => is_name_start,
            _ => is_name,
        };
        for c in (128..0x11000).filter_map(char::from_u32) {
            assert_eq!(
                takes(c),
                wanted(u32::from(c)),
                "{kind} U+{:04X}",
                u32::from(c),
                kind = text(&kind)
            );
        }
        count += 1;
    }
    assert_eq!(count, 2);
}
