//! The PDF writer against what 0.4.2 wrote down (the tables `pdf_text`, `pdf_widths` and `pdf_docs`), and by value.

mod common;

use common::canon::dumps;
use common::recorded::parsed;
use flate2::read::ZlibDecoder;
use proptest::prelude::*;
use pycompat::json::{Int, Value};
use records::write::pdf::{
    self, Changed, Color, Document, Jpeg, MAX_DRAWING, MAX_PAGES, MAX_TEXT, Page, Style, Watched,
};
use records::{Limit, LogicError};
use sha2::{Digest, Sha256};
use std::io::Read;

const TEXT: &str = include_str!("data/pdf_text.tsv");
const WIDTHS: &str = include_str!("data/pdf_widths.tsv");
const DOCS: &str = include_str!("data/pdf_docs.tsv");

// ---------------------------------------------------------------- reading the tables

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn number(v: &Value) -> f64 {
    match v {
        Value::Int(n) => n.to_f64().unwrap_or(f64::NAN),
        Value::Float(x) => *x,
        _ => f64::NAN,
    }
}

fn whole_number(v: &Value) -> i64 {
    match v {
        Value::Int(Int::Small(n)) => *n,
        _ => i64::MIN,
    }
}

/// The `at`th of a list; null past its end
fn item(v: &Value, at: usize) -> &Value {
    list(v).get(at).unwrap_or(&Value::Null)
}

fn truth(v: &Value) -> bool {
    matches!(v, Value::Bool(true))
}

fn field<'a>(v: &'a Value, name: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(name).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn said(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn array(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

/// The rows of `name`: the line's number, its arguments and what 0.4.2 gave
fn rows(table: &str, name: &str) -> Vec<(usize, Vec<Value>, Value)> {
    let mut out = Vec::new();
    for (at, line) in table.lines().enumerate() {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            continue;
        }
        let mut value = || columns.next().and_then(|c| parsed(c).ok());
        let args = value().map(|a| list(&a).to_vec()).unwrap_or_default();
        // a row that can't be read has no answer, which nothing gives
        out.push((at + 1, args, value().unwrap_or(Value::Null)));
    }
    assert!(!out.is_empty(), "no rows of {name}");
    out
}

fn held(table: &str, name: &str, mut call: impl FnMut(&[Value]) -> Value) {
    let differ: Vec<usize> = rows(table, name)
        .into_iter()
        .filter(|(_, args, then)| dumps(&call(args)) != dumps(then))
        .map(|(at, ..)| at)
        .collect();
    assert!(
        differ.is_empty(),
        "{name}: {} rows differ from 0.4.2's, the first at {:?}",
        differ.len(),
        differ.iter().take(5).collect::<Vec<_>>()
    );
}

fn pairs(changed: Vec<Changed>) -> Value {
    array(
        changed
            .into_iter()
            .map(|c| array([said(c.character.to_string()), said(c.prints)])),
    )
}

// ---------------------------------------------------------------- text

#[test]
fn text_becomes_what_python_prints() {
    held(TEXT, "text", |args| {
        let t = text(&args[0]);
        array([said(pdf::plain(t)), pairs(pdf::changed(t))])
    });
}

#[test]
fn every_character_becomes_what_python_prints() {
    held(TEXT, "every", |_| {
        let mut printed = Sha256::new();
        let mut seen = Sha256::new();
        for (at, c) in ('\0'..=char::MAX).enumerate() {
            let one = c.to_string();
            if at > 0 {
                printed.update([0]);
                seen.update([0]);
            }
            printed.update(pdf::plain(&one));
            for changed in pdf::changed(&one) {
                seen.update(changed.prints);
            }
        }
        let hex = |hash: Sha256| {
            let bytes = hash.finalize();
            said(bytes.iter().map(|b| format!("{b:02x}")).collect::<String>())
        };
        array([hex(printed), hex(seen)])
    });
}

#[test]
fn fractions_powers_and_right_to_left_letters_by_value() {
    assert_eq!(pdf::plain("5\u{2153} of 10\u{2079}"), "5 1/3 of 10^9");
    assert_eq!(
        pdf::plain("m\u{b2}\u{200f}\r\n\u{5d0}\u{5d1}"),
        "m\u{b2}  ??"
    );
    assert_eq!(pdf::plain("\u{e9} e\u{301}"), "\u{e9} e?");
}

#[test]
fn widths_match() {
    held(WIDTHS, "width", |args| {
        Value::Float(pdf::width(
            text(&args[0]),
            number(&args[1]),
            truth(&args[2]),
        ))
    });
}

#[test]
fn wrapping_matches() {
    held(WIDTHS, "wrap", |args| {
        let [t, size, room, bold] = args else {
            return Value::Null;
        };
        let lines = pdf::wrap(text(t), number(size), number(room), truth(bold));
        array(lines.into_iter().map(said))
    });
}

// ---------------------------------------------------------------- files

fn find(bytes: &[u8], what: &[u8]) -> Option<usize> {
    bytes.windows(what.len()).position(|w| w == what)
}

fn whole(bytes: &[u8]) -> Option<usize> {
    pycompat::text::strip(std::str::from_utf8(bytes).ok()?)
        .parse()
        .ok()
}

/// A file's header, each object with its stream unpacked, and its trailer: read as a reader reads it, by the table of
/// where each object is, each stream by the length it says. None for a file that doesn't read so.
fn opened(file: &[u8]) -> Option<Vec<Vec<u8>>> {
    file.starts_with(b"%PDF-1.4\n").then_some(())?;
    let tail = file.strip_suffix(b"\n%%EOF\n")?;
    let line = tail.iter().rposition(|b| *b == b'\n')?;
    let start = whole(tail.get(line..)?)?;
    let table = file.get(start..)?;
    let trailer = find(table, b"trailer\n")?;
    let mut places = table.get(..trailer)?.split(|b| *b == b'\n').skip(1);
    let count = whole(places.next()?.strip_prefix(b"0 ")?)?;
    (places.next()? == b"0000000000 65535 f ").then_some(())?;
    let offsets: Vec<usize> = places
        .filter(|p| !p.is_empty())
        .map(|p| whole(p.strip_suffix(b" 00000 n ")?))
        .collect::<Option<_>>()?;
    (offsets.len() + 1 == count).then_some(())?;
    let mut out = vec![file.get(..*offsets.first()?)?.to_vec()];
    for (n, at) in offsets.iter().enumerate() {
        let end = offsets.get(n + 1).copied().unwrap_or(start);
        let head = format!("{} 0 obj\n", n + 1);
        let body = file.get(*at..end)?.strip_prefix(head.as_bytes())?;
        out.push(unpacked(body.strip_suffix(b"\nendobj\n")?)?);
    }
    let end = table.get(trailer + b"trailer\n".len()..)?;
    out.push(end.get(..find(end, b"startxref\n")?)?.to_vec());
    Some(out)
}

/// An object, its stream unpacked where it is packed
fn unpacked(body: &[u8]) -> Option<Vec<u8>> {
    let Some(stream) = find(body, b"stream\n") else {
        return Some(body.to_vec());
    };
    let dictionary = std::str::from_utf8(body.get(..stream)?).ok()?;
    let length = dictionary.split("/Length ").nth(1)?;
    let length: usize = length.split(' ').next()?.parse().ok()?;
    let data = stream + b"stream\n".len();
    (body.get(data + length..)? == b"\nendstream").then_some(())?;
    if !dictionary.ends_with("/Filter /FlateDecode >>\n") {
        return Some(body.to_vec());
    }
    let mut out = b"<< /Filter /FlateDecode >>\nstream\n".to_vec();
    ZlibDecoder::new(body.get(data..data + length)?)
        .read_to_end(&mut out)
        .ok()?;
    out.extend(b"\nendstream");
    Some(out)
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|b| char::from(*b)).collect()
}

fn color(v: &Value) -> Color {
    match v {
        Value::Array(_) => Color::Rgb(number(item(v, 0)), number(item(v, 1)), number(item(v, 2))),
        v => Color::Grey(number(v)),
    }
}

fn points(v: &Value) -> Vec<(f64, f64)> {
    list(v)
        .iter()
        .map(|p| (number(item(p, 0)), number(item(p, 1))))
        .collect()
}

/// One call of a table's script; false for one this test doesn't make
fn call(page: &mut Page, seen: &mut Watched, call: &Value) -> bool {
    // the arguments, from 0, after the call's name
    let a = |at: usize| item(call, at + 1);
    let n = |at: usize| number(a(at));
    let style = || Style {
        size: n(3),
        bold: truth(a(4)),
        color: color(a(5)),
    };
    match text(item(call, 0)) {
        "part" => seen.part(text(a(0))),
        "wrap" => {
            seen.wrap(text(a(0)), n(1), n(2), truth(a(3)));
        }
        "text" => page.text(seen, n(0), n(1), text(a(2)), style()),
        "text_right" => page.text_right(seen, n(0), n(1), text(a(2)), style()),
        "line" => page.line((n(0), n(1)), (n(2), n(3)), n(4), color(a(5)), None),
        "dash" => {
            let dash = Some((number(item(a(6), 0)), number(item(a(6), 1))));
            page.line((n(0), n(1)), (n(2), n(3)), n(4), color(a(5)), dash);
        }
        "box" => page.outline(n(0), n(1), n(2), n(3), n(4), color(a(5))),
        "rect" => page.rect(n(0), n(1), n(2), n(3), color(a(4))),
        "polyline" => page.polyline(&points(a(0)), n(1), color(a(2))),
        "shape" => page.shape(&points(a(0)), color(a(1))),
        "dot" => page.dot(n(0), n(1), n(2), color(a(3))),
        _ => return false,
    }
    true
}

#[test]
fn documents_match_by_content() {
    let all = rows(DOCS, "drawn");
    assert_eq!(all.len(), 12);
    for (at, args, then) in all {
        let script = &args[0];
        let size = field(script, "size");
        let mut document = Document::new(text(field(script, "title")))
            .sized(number(item(size, 0)), number(item(size, 1)));
        if !truth(field(script, "producer")) {
            document = document.without_producer();
        }
        let mut seen = Watched::default();
        for calls in list(field(script, "pages")) {
            let page = document.page();
            for one in list(calls) {
                assert!(call(page, &mut seen, one), "line {at}");
            }
        }
        let file = document.finish().unwrap();
        let objects = array(opened(&file).unwrap().iter().map(|o| said(latin1(o))));
        assert_eq!(dumps(&objects), dumps(item(&then, 0)), "line {at}");
        assert_eq!(dumps(&pdf::said(&seen)), dumps(item(&then, 1)), "line {at}");
    }
}

/// The bytes a text of hex digits stands for
fn bytes(hex: &str) -> Vec<u8> {
    let digits: Vec<u32> = hex.chars().filter_map(|c| c.to_digit(16)).collect();
    let (pairs, _) = digits.as_chunks::<2>();
    pairs
        .iter()
        .filter_map(|[high, low]| u8::try_from(high * 16 + low).ok())
        .collect()
}

#[test]
fn jpegs_are_the_same_bytes() {
    held(DOCS, "jpegs", |args| {
        let pages: Vec<(Vec<u8>, i64)> = list(&args[0])
            .iter()
            .map(|p| (bytes(text(item(p, 0))), whole_number(item(p, 1))))
            .collect();
        let pages: Vec<Jpeg> = pages
            .iter()
            .map(|(data, rotate)| Jpeg {
                data,
                rotate: *rotate,
            })
            .collect();
        let (key, value) = match pdf::from_jpegs(&pages) {
            Ok(file) => ("file", file.iter().map(|b| format!("{b:02x}")).collect()),
            Err(LogicError::Refused(refusal)) => ("refused", refusal.0.to_owned()),
            Err(other) => ("error", other.to_string()),
        };
        Value::Object(
            [(pycompat::json::Key::from(key), said(value))]
                .into_iter()
                .collect(),
        )
    });
}

fn pages(count: usize) -> Document {
    let mut document = Document::new("");
    for _ in 0..count {
        document.page();
    }
    document
}

#[test]
fn too_many_pages_is_an_error() {
    assert_eq!(
        (MAX_PAGES, MAX_TEXT, MAX_DRAWING),
        (2_000, 1 << 20, 64 << 20)
    );
    assert!(pages(MAX_PAGES).finish().is_ok());
    let over = Err(LogicError::TooMuch(Limit::Pages));
    assert_eq!(pages(MAX_PAGES + 1).finish(), over);
    let mut far = pages(MAX_PAGES + 50);
    assert_eq!(far.pages_mut().len(), MAX_PAGES + 1);
    assert_eq!(far.finish(), over);
    let photo = [
        0xff, 0xd8, 0xff, 0xc0, 0, 11, 8, 0, 1, 0, 1, 1, 1, 0x11, 0, 0xff, 0xd9,
    ];
    let photo = Jpeg {
        data: &photo,
        rotate: 0,
    };
    assert!(pdf::from_jpegs(&vec![photo; MAX_PAGES]).is_ok());
    assert_eq!(pdf::from_jpegs(&vec![photo; MAX_PAGES + 1]), over);
}

/// The bytes of a page's drawing around the one text on it
const AROUND_A_TEXT: usize = "BT /F1 10 Tf 0.000 0.000 0.000 rg 0.00 0.00 Td () Tj ET".len();

/// Draws a text on `page` that takes `bytes` of its drawing, the line end before it left out
fn take(page: &mut Page, bytes: usize) {
    let text = "a".repeat(bytes - AROUND_A_TEXT);
    page.text(&mut Watched::default(), 0.0, 0.0, &text, Style::default());
}

/// `pages` pages of texts, their drawing `total` bytes in all
fn drawn(pages: usize, total: usize) -> Document {
    const TEXTS: usize = 16;
    // between the texts of a page, a line end
    let bytes = total - pages * (TEXTS - 1);
    let count = pages * TEXTS;
    let mut document = Document::new("");
    let mut n = 0;
    for _ in 0..pages {
        let page = document.page();
        for _ in 0..TEXTS {
            n += 1;
            let rest = if n == count { bytes % count } else { 0 };
            take(page, bytes / count + rest);
        }
    }
    document
}

#[test]
fn a_text_or_a_title_too_long_is_an_error() {
    let over = Err(LogicError::TooMuch(Limit::PageText));
    let mut seen = Watched::default();
    for (length, fits) in [(MAX_TEXT, true), (MAX_TEXT + 1, false)] {
        let text = "a".repeat(length);
        let mut document = Document::new("");
        document
            .page()
            .text(&mut seen, 0.0, 0.0, &text, Style::default());
        assert_eq!(document.finish().is_ok(), fits);
        let mut document = Document::new("");
        document
            .page()
            .text_right(&mut seen, 0.0, 0.0, &text, Style::default());
        assert_eq!(document.finish().is_ok(), fits);
        assert_eq!(Document::new(&text).finish().is_ok(), fits);
    }
    assert_eq!(Document::new(&"a".repeat(MAX_TEXT + 1)).finish(), over);
}

#[test]
fn one_page_may_hold_a_long_chart() {
    let mut document = Document::new("");
    let page = document.page();
    for n in 0..5_000 {
        page.dot(f64::from(n), 100.0, 1.4, Color::Grey(0.0));
    }
    let file = document.finish().unwrap();
    assert!(opened(&file).unwrap()[5].len() > MAX_TEXT);
}

#[test]
fn too_much_drawing_in_all_is_an_error() {
    let over = Err(LogicError::TooMuch(Limit::PageText));
    assert!(drawn(4, MAX_DRAWING).finish().is_ok());
    assert_eq!(drawn(4, MAX_DRAWING + 1).finish(), over);
    // pages made first and drawn on afterwards are counted together
    let mut document = Document::new("");
    document.page();
    document.page();
    for page in document.pages_mut() {
        for _ in 0..33 {
            take(page, MAX_TEXT);
        }
    }
    assert_eq!(document.finish(), over);
}

/// Whether a literal string of `content` ends where its line says it does
fn literals_are_closed(content: &[u8]) -> bool {
    content.split(|b| *b == b'\n').all(|line| {
        let mut depth = 0;
        let mut escaped = false;
        for b in line {
            match b {
                _ if escaped => escaped = false,
                b'\\' => escaped = true,
                b'(' => depth += 1,
                b')' => depth -= 1,
                _ => {}
            }
        }
        depth == 0 && !escaped
    })
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(300))]

    #[test]
    fn any_text_gives_a_file_that_reads(
        chars in prop::collection::vec(any::<char>(), 0..80),
        marks in "[()\\\\\u{2153}\u{2079}\u{301}\n a]{0,40}",
        size in 1.0..40.0f64,
        room in -10.0..600.0f64,
    ) {
        let any: String = chars.into_iter().chain(marks.chars()).collect();
        let mut seen = Watched::default();
        seen.part(&any);
        let mut document = Document::new(&any);
        let page = document.page();
        let style = Style { size, ..Style::default() };
        page.text(&mut seen, 1.0, 2.0, &any, style);
        page.text_right(&mut seen, 1.0, 2.0, &any, style);
        for line in seen.wrap(&any, size, room, false) {
            page.text(&mut seen, 1.0, 2.0, &line, style);
        }
        pdf::said(&seen);
        let file = document.finish().unwrap();
        prop_assert!(file.len() < 200 * (any.len() + 20) * (any.len() + 1));
        let objects = opened(&file).unwrap();
        prop_assert!(objects.iter().all(|o| o.is_ascii() || o.starts_with(b"%PDF")));
        prop_assert!(literals_are_closed(&objects[5]));
        prop_assert!(literals_are_closed(&objects[objects.len() - 2]));
    }

    #[test]
    fn any_bytes_as_a_photo_give_an_answer(
        head in prop::sample::select(vec![&b""[..], b"\xff\xd8\xff", b"\xff\xd8\xff\xc0\x00\x0b"]),
        rest in prop::collection::vec(any::<u8>(), 0..60),
        rotate in any::<i64>(),
    ) {
        let data = [head, &rest].concat();
        let photo = Jpeg { data: &data, rotate };
        match pdf::from_jpegs(&[photo]) {
            Ok(file) => prop_assert_eq!(opened(&file).map(|o| o.len()), Some(7)),
            Err(e) => prop_assert!(matches!(e, LogicError::Refused(_))),
        }
    }
}
