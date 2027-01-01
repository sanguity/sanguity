//! JSON files of an upload, against the table Python wrote (`python3 tools/pycompat_data.py json_files`; its module says
//! the cells).

use std::io::{Cursor, Read};
use std::path::Path;

use pycompat::json::{Int, Options, Style, Value, read, write};
use records::Edition;
use records::import::{Budget, Limits, Open, OpenError, Refusal, Stop};
use records::read::json::{
    Counted, Floats, JsonRefusal, Lines, Loaded, NonFinite, cost, lines, load, loads,
};

const TABLE: &str = include_str!("data/json_files.tsv");

const MIB: u64 = 1024 * 1024;

/// A file held in memory
struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(&self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

struct Gone;

impl Open for Gone {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn budget() -> Budget {
    Budget::new(Limits::default())
}

fn parsed(cell: &str) -> Value {
    let options = Options {
        max_depth: 5,
        keep_decimals: false,
    };
    let value = read(cell, &options).ok().map(|read| read.value);
    assert!(value.is_some(), "a cell isn't JSON");
    value.unwrap_or(Value::Null)
}

fn text(value: &Value) -> String {
    assert!(matches!(value, Value::Str(_)), "not a text");
    match value {
        Value::Str(text) => text.clone(),
        _ => String::new(),
    }
}

/// The arguments and what was said, of each row of one kind
fn rows(kind: &str) -> Vec<(Vec<String>, Value)> {
    let rows: Vec<(Vec<String>, Value)> = TABLE
        .lines()
        .filter_map(|line| {
            let mut cells = line.split('\t');
            if cells.next()? != kind {
                return None;
            }
            let Value::Array(args) = parsed(cells.next()?) else {
                return None;
            };
            Some((args.iter().map(text).collect(), parsed(cells.next()?)))
        })
        .collect();
    assert!(rows.len() >= 90, "the table is short of {kind}");
    rows
}

fn number(value: &Value) -> u64 {
    match value {
        Value::Int(Int::Small(n)) => u64::try_from(*n).unwrap_or(0),
        _ => 0,
    }
}

fn refusal<T>(read: Result<T, Stop>) -> Option<JsonRefusal> {
    match read {
        Err(Stop::Refused(Refusal::Json(why))) => Some(why),
        _ => None,
    }
}

fn said<T>(read: Result<T, Stop>) -> Option<String> {
    refusal(read).map(|why| why.said(Edition::Server))
}

fn parts(read: Loaded) -> (Value, u32) {
    (read.value, read.left_out)
}

fn this(text: &str, non_finite: NonFinite) -> Result<(Value, u32), Stop> {
    loads(
        &"This".to_owned(),
        text,
        non_finite,
        Floats::Plain,
        &mut budget(),
    )
    .map(parts)
}

fn file(bytes: &[u8], non_finite: NonFinite, b: &mut Budget) -> Result<(Value, u32), Stop> {
    load(
        &"a.json".to_owned(),
        &Bytes(bytes.to_vec()),
        non_finite,
        Floats::Plain,
        Counted::WithUpload,
        b,
    )
    .map(parts)
}

fn written(value: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: false,
    };
    write(value, style)
}

#[test]
fn cost_matches_python() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for (args, gave) in rows("cost") {
        let found = args.first().map(|text| cost(text.as_bytes()));
        assert_eq!(found, Some(number(&gave)), "{args:?}");
    }
    for (args, gave) in rows("cost_file") {
        let bytes = args
            .first()
            .and_then(|path| std::fs::read(root.join(path)).ok());
        assert_eq!(bytes.map(|b| cost(&b)), Some(number(&gave)), "{args:?}");
    }
}

#[test]
fn words_match_python() {
    let differ: Vec<String> = rows("words")
        .into_iter()
        .filter_map(|(args, gave)| {
            let input = args.first()?;
            let gave = (gave != Value::Null).then(|| text(&gave));
            let read = this(input, NonFinite::Keep);
            let found = match read {
                Ok(_) => None,
                Err(_) => Some(said(read).unwrap_or_default()),
            };
            (found != gave).then(|| input.chars().take(60).collect())
        })
        .collect();
    assert_eq!(differ, Vec::<String>::new());
    assert_eq!(
        said(this("[1, 2, 3 4]", NonFinite::Keep)).as_deref(),
        Some("Expecting ',' delimiter: line 1 column 10 (char 9)")
    );
}

#[test]
fn depth_100_and_101() {
    let deep = |n: usize| format!("{}{}", "[".repeat(n), "]".repeat(n));
    assert!(this(&deep(100), NonFinite::Keep).is_ok());
    assert!(matches!(
        refusal(this(&deep(101), NonFinite::Keep)),
        Some(JsonRefusal::TooDeep { .. })
    ));
    assert_eq!(
        said(file(deep(101).as_bytes(), NonFinite::Keep, &mut budget())).as_deref(),
        Some("a.json is nested more than 100 levels deep, so it wasn't read.")
    );
    // the levels are counted first, over the whole text, whatever else is wrong with it
    assert!(matches!(
        refusal(this(&format!("x{}", "[".repeat(101)), NonFinite::Keep)),
        Some(JsonRefusal::TooDeep { .. })
    ));
    // a bracket in a text is no level
    let quoted = format!("[\"{}\"]", "[".repeat(200));
    assert!(this(&quoted, NonFinite::Keep).is_ok());
}

#[test]
fn numbers_match_python() {
    let differ: Vec<String> = rows("finite")
        .into_iter()
        .filter_map(|(args, gave)| {
            let [input, how] = args.as_slice() else {
                return Some("a row".to_owned());
            };
            let floats = if how == "decimal" {
                Floats::AsWritten
            } else {
                Floats::Plain
            };
            let rel = "a.json".to_owned();
            let read = loads(&rel, input, NonFinite::LeaveOut, floats, &mut budget());
            let found = read.ok().map(parts).map(|(value, left)| {
                Value::Array(vec![
                    Value::Str(written(&value)),
                    Value::Int(Int::Small(left.into())),
                ])
            });
            (found != Some(gave)).then(|| input.chars().take(60).collect())
        })
        .collect();
    assert_eq!(differ, Vec::<String>::new());
}

#[test]
fn not_finite_is_left_out_and_counted() {
    let read = |input: &str| {
        this(input, NonFinite::LeaveOut)
            .ok()
            .map(|(value, left)| (written(&value), left))
    };
    assert_eq!(
        read(r#"{"a":NaN,"a":1}"#),
        Some((r#"{"a": 1}"#.to_owned(), 1))
    );
    assert_eq!(read(&"1".repeat(310)), Some(("null".to_owned(), 1)));
    assert_eq!(read(&"1".repeat(5000)), Some(("null".to_owned(), 1)));
    let whole = "1".repeat(309);
    assert_eq!(read(&whole), Some((whole.clone(), 0)));
}

#[test]
fn without_the_option_5000_digits_is_refused() {
    let why = refusal(this(&"1".repeat(5000), NonFinite::Keep));
    assert_eq!(
        why.as_ref().map(JsonRefusal::python_class),
        Some("ValueError")
    );
    assert_eq!(
        why.map(|why| why.said(Edition::Server)).as_deref(),
        Some(
            "Exceeds the limit (4300 digits) for integer string conversion: value has 5000 digits; use \
             sys.set_int_max_str_digits() to increase the limit"
        )
    );
}

#[test]
fn a_bom_is_skipped() {
    let read = file(b"\xef\xbb\xbf{\"a\":\r\n1}", NonFinite::Keep, &mut budget());
    assert_eq!(
        read.ok().map(|(value, _)| written(&value)).as_deref(),
        Some(r#"{"a": 1}"#)
    );
    // a second mark is part of the text
    assert_eq!(
        said(file(
            b"\xef\xbb\xbf\xef\xbb\xbf1",
            NonFinite::Keep,
            &mut budget()
        ))
        .as_deref(),
        Some("Unexpected UTF-8 BOM (decode using utf-8-sig): line 1 column 1 (char 0)")
    );
}

#[test]
fn positions_are_counted_as_python_reads_a_text_file() {
    // `\r\n` and `\r` alone are each one line's end, and one character
    for input in [&b"[1,\r\n2 3]"[..], b"[1,\r2 3]", b"[1,\n2 3]"] {
        let why = refusal(file(input, NonFinite::Keep, &mut budget()));
        assert!(matches!(
            why,
            Some(JsonRefusal::Invalid {
                line: 2,
                column: 3,
                ..
            })
        ));
        assert_eq!(
            why.map(|why| (why.python_class(), why.said(Edition::Server))),
            Some((
                "JSONDecodeError",
                "Expecting ',' delimiter: line 2 column 3 (char 6)".to_owned()
            ))
        );
    }
}

#[test]
fn a_file_that_is_not_utf8_says_where() {
    let why = refusal(file(b"\"\xff\"", NonFinite::Keep, &mut budget()));
    assert_eq!(
        why.map(|why| (why.python_class(), why.said(Edition::Server))),
        Some((
            "UnicodeDecodeError",
            "'utf-8' codec can't decode byte 0xff in position 1: invalid start byte".to_owned()
        ))
    );
}

#[test]
fn a_file_that_is_not_read_stops() {
    let rel = "a.json".to_owned();
    let read = load(
        &rel,
        &Gone,
        NonFinite::Keep,
        Floats::Plain,
        Counted::Alone,
        &mut budget(),
    );
    assert!(matches!(read, Err(Stop::Unreadable)));
}

#[test]
fn the_estimate_counts_the_files_of_an_upload_together() {
    let bytes = format!("[{}1]", "1,".repeat(8000));
    let limits = Limits {
        json_estimate: 2 * MIB,
        ..Limits::default()
    };
    let mut b = Budget::new(limits);
    assert!(file(bytes.as_bytes(), NonFinite::Keep, &mut b).is_ok());
    assert_eq!(
        said(file(bytes.as_bytes(), NonFinite::Keep, &mut b)).as_deref(),
        Some(
            "a.json would take more of the server's memory to read than a health record does (with the JSON \
             before it, over 2 MB), so the upload was not read."
        )
    );
    // refused for its size before anything else is said of it
    let mut b = Budget::new(limits);
    let broken = "[,".repeat(20_000);
    assert!(matches!(
        refusal(file(broken.as_bytes(), NonFinite::Keep, &mut b)),
        Some(JsonRefusal::TooLarge { .. })
    ));
    // the refused file is not counted
    assert!(file(bytes.as_bytes(), NonFinite::Keep, &mut b).is_ok());
    let on_phone = JsonRefusal::TooLarge {
        rel: "a.json".to_owned(),
        most_bytes: 512 * MIB,
    };
    assert_eq!(
        on_phone.said(Edition::Phone),
        "a.json would take more memory to read than a health record does (with the JSON before it, over 512 MB), \
         so the upload was not read."
    );
}

#[test]
fn what_a_value_takes_is_held() {
    let bytes = format!("[{}1]", "1,".repeat(100_000));
    let mut limits = Limits {
        held_bytes: MIB,
        ..Limits::default()
    };
    let mut b = Budget::new(limits);
    assert!(matches!(
        file(bytes.as_bytes(), NonFinite::Keep, &mut b),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
    limits.held_bytes = 16 * MIB;
    let mut b = Budget::new(limits);
    assert!(file(bytes.as_bytes(), NonFinite::Keep, &mut b).is_ok());
    // the value stays held and the file's bytes don't: what is left holds no 13 MiB, and does 8 MiB
    assert!(b.hold(13 << 20).is_err());
    assert!(b.hold(8 << 20).is_ok());
}

#[test]
fn a_value_keeps_its_size() {
    let size = if cfg!(target_pointer_width = "32") {
        24
    } else {
        32
    };
    assert_eq!(size_of::<Value>(), size);
}

fn ndjson(bytes: &[u8], b: &mut Budget) -> (Result<Lines, Stop>, Vec<String>) {
    let mut values = Vec::new();
    let found = lines(
        &"a.ndjson".to_owned(),
        &Bytes(bytes.to_vec()),
        NonFinite::LeaveOut,
        Floats::AsWritten,
        b,
        &mut |value, _| {
            values.push(written(&value));
            Ok(true)
        },
    );
    (found, values)
}

#[test]
fn lines_are_read_one_by_one() {
    let deep = format!("{}{}", "[".repeat(101), "]".repeat(101));
    let input = format!(
        "\u{feff}{{\"a\":1}}\r\n\r\n \u{2003} \n{{bad\r[NaN, 1e999]\n{deep}\n\u{feff}1\n\"z\""
    );
    let (found, values) = ndjson(input.as_bytes(), &mut budget());
    assert_eq!(
        found.ok(),
        Some(Lines {
            skipped: 2,
            deep: 1,
            left_out: 2,
            mended: false
        })
    );
    assert_eq!(values, [r#"{"a": 1}"#, "[null, null]", r#""z""#]);
}

#[test]
fn a_line_that_is_not_utf8_refuses_the_file() {
    let (found, _) = ndjson(b"\xef\xbb\xbf1\n2\n\xff\n", &mut budget());
    assert_eq!(
        said(found).as_deref(),
        Some("'utf-8' codec can't decode byte 0xff in position 4: invalid start byte")
    );
}

#[test]
fn what_takes_the_lines_can_stop_them() {
    let mut seen = 0;
    let found = lines(
        &"a.ndjson".to_owned(),
        &Bytes(b"1\n2\n3\n".to_vec()),
        NonFinite::Keep,
        Floats::Plain,
        &mut budget(),
        &mut |_, _| {
            seen += 1;
            Err(Stop::Unreadable)
        },
    );
    assert!(matches!(found, Err(Stop::Unreadable)));
    assert_eq!(seen, 1);
}

#[test]
fn lines_are_counted_against_the_same_estimate_and_memory() {
    let bytes = "[1,1,1,1,1,1,1,1]\n".repeat(2000);
    let limits = Limits {
        json_estimate: MIB,
        ..Limits::default()
    };
    assert!(matches!(
        refusal(ndjson(bytes.as_bytes(), &mut Budget::new(limits)).0),
        Some(JsonRefusal::TooLarge { .. })
    ));
    let limits = Limits {
        held_bytes: 64 * 1024,
        ..Limits::default()
    };
    assert!(matches!(
        ndjson(bytes.as_bytes(), &mut Budget::new(limits)).0,
        Err(Stop::Refused(Refusal::OverLimit))
    ));
}

#[test]
fn large_and_broken_inputs_are_read_in_proportion() {
    let start = std::time::Instant::now();
    for input in [
        format!("\"{}", "\\".repeat(1 << 20)),
        "[".repeat(1 << 20),
        format!("\"{}\"", "a\\n".repeat(1 << 18)),
        format!("[{}", "\"\",".repeat(1 << 18)),
    ] {
        let read = this(&input, NonFinite::LeaveOut);
        assert!(read.is_ok() || refusal(read).is_some());
    }
    assert!(start.elapsed() < std::time::Duration::from_secs(20));
}

/// A file that never ends
struct Endless;

impl Open for Endless {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(std::io::repeat(b',')))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::MAX)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_past_the_estimate_is_not_read_to_its_end() {
    let rel = "a.json".to_owned();
    let read = load(
        &rel,
        &Endless,
        NonFinite::Keep,
        Floats::Plain,
        Counted::WithUpload,
        &mut budget(),
    );
    assert!(matches!(refusal(read), Some(JsonRefusal::TooLarge { .. })));
}

#[test]
fn an_escape_cut_by_a_piece_of_the_file_counts() {
    // the estimate looks through 1 MiB at a time: every place the escape can be cut in two
    for before in (1 << 20) - 6..(1 << 20) {
        for (escape, width) in [("\\u0100", 2), ("\\ud800", 4)] {
            let text = format!("{}{escape}", "a".repeat(before));
            assert_eq!(
                cost(text.as_bytes()),
                2 * width * (before as u64 + 6),
                "{before}"
            );
        }
    }
}

/// Whether `bytes` more can be held
fn room(b: &mut Budget, bytes: u64) -> bool {
    usize::try_from(bytes).is_ok_and(|bytes| b.hold(bytes).is_ok())
}

fn holding(most: u64) -> Budget {
    Budget::new(Limits {
        held_bytes: most,
        ..Limits::default()
    })
}

#[test]
fn a_files_bytes_are_given_back() {
    // the value is one text, as long as the file
    let bytes = format!("\"{}\"", "a".repeat(4 << 20));
    let mut b = holding(10 * MIB);
    assert!(file(bytes.as_bytes(), NonFinite::Keep, &mut b).is_ok());
    assert!(room(&mut b, 5 * MIB));
}

#[test]
fn a_refused_value_is_not_held() {
    let bytes = format!("[{}x", "1,".repeat(100_000));
    let mut b = holding(16 * MIB);
    assert!(refusal(file(bytes.as_bytes(), NonFinite::Keep, &mut b)).is_some());
    assert!(room(&mut b, 16 * MIB));
}

#[test]
fn a_lines_room_is_held_while_it_is_read() {
    let blank = " ".repeat(4 << 20);
    let (found, _) = ndjson(blank.as_bytes(), &mut holding(MIB));
    assert!(matches!(found, Err(Stop::Refused(Refusal::OverLimit))));
    let mut b = holding(16 * MIB);
    assert!(ndjson(blank.as_bytes(), &mut b).0.is_ok());
    assert!(room(&mut b, 16 * MIB));
}

#[test]
fn a_comma_before_a_closing_bracket_is_said_as_python_3_12_says_it() {
    for (input, words) in [
        ("[1,]", "Expecting value: line 1 column 4 (char 3)"),
        (
            "{\"a\":1,}",
            "Expecting property name enclosed in double quotes: line 1 column 8 (char 7)",
        ),
    ] {
        assert_eq!(said(this(input, NonFinite::Keep)).as_deref(), Some(words));
    }
}

fn counted(bytes: &[u8], count: Counted, b: &mut Budget) -> Result<Loaded, Stop> {
    load(
        &"a.json".to_owned(),
        &Bytes(bytes.to_vec()),
        NonFinite::Keep,
        Floats::Plain,
        count,
        b,
    )
}

#[test]
fn a_file_counted_alone_is_outside_the_uploads_count() {
    let bytes = format!("[{}1]", "1,".repeat(8000));
    let limits = Limits {
        json_estimate: 2 * MIB,
        ..Limits::default()
    };
    // two of them are past the limit together
    assert!(2 * cost(bytes.as_bytes()) > limits.json_estimate);
    let mut b = Budget::new(limits);
    assert!(counted(bytes.as_bytes(), Counted::Alone, &mut b).is_ok());
    assert!(counted(bytes.as_bytes(), Counted::Alone, &mut b).is_ok());
    // and count nothing against what follows
    assert!(counted(bytes.as_bytes(), Counted::WithUpload, &mut b).is_ok());
    assert!(matches!(
        refusal(counted(bytes.as_bytes(), Counted::WithUpload, &mut b)),
        Some(JsonRefusal::TooLarge { .. })
    ));
    // one past the limit by itself is refused alone too
    let large = format!("[{}1]", "1,".repeat(20_000));
    assert!(matches!(
        refusal(counted(large.as_bytes(), Counted::Alone, &mut b)),
        Some(JsonRefusal::TooLarge { .. })
    ));
}

#[test]
fn a_read_says_whether_a_text_was_mended() {
    let mended = |text: &str| {
        counted(text.as_bytes(), Counted::WithUpload, &mut budget())
            .ok()
            .map(|read| read.mended)
    };
    assert_eq!(mended(r#"["\ud800"]"#), Some(true));
    assert_eq!(mended(r#"{"a\udc00":1}"#), Some(true));
    assert_eq!(mended(r#"["\ud83d\ude00"]"#), Some(false));
    let (found, _) = ndjson(b"1\n\"\\ud800\"\n2\n", &mut budget());
    assert_eq!(found.ok().map(|lines| lines.mended), Some(true));
}

/// `n` lines, each a list that takes some thousands of bytes
fn many_lines(n: usize) -> Bytes {
    let line = format!("[{}1]\n", "1,".repeat(100));
    Bytes(line.repeat(n).into_bytes())
}

fn taken(
    file: &Bytes,
    b: &mut Budget,
    each: &mut dyn FnMut(Value, &mut Budget) -> Result<bool, Stop>,
) -> Result<Lines, Stop> {
    let rel = "a.ndjson".to_owned();
    lines(&rel, file, NonFinite::Keep, Floats::Plain, b, each)
}

#[test]
fn a_dropped_lines_memory_is_given_back() {
    let file = many_lines(1000);
    let mut b = holding(256 * 1024);
    assert!(taken(&file, &mut b, &mut |_, _| Ok(false)).is_ok());
    assert!(room(&mut b, 256 * 1024));
    assert!(matches!(
        taken(&file, &mut holding(256 * 1024), &mut |_, _| Ok(true)),
        Err(Stop::Refused(Refusal::OverLimit))
    ));
    // what was held for something else while a line was looked at stays held
    let mut b = holding(256 * 1024);
    let read = taken(&many_lines(100), &mut b, &mut |_, b| {
        b.hold(1000)?;
        Ok(false)
    });
    assert!(read.is_ok());
    assert!(!room(&mut b, 256 * 1024 - 99_000));
    assert!(room(&mut b, 256 * 1024 - 100_000));
}

#[test]
fn the_start_of_a_mark_alone_is_an_empty_file() {
    for bytes in [&b"\xef"[..], b"\xef\xbb", b"\xef\xbb\xbf"] {
        let (found, values) = ndjson(bytes, &mut budget());
        assert_eq!(found.ok(), Some(Lines::default()), "{bytes:?}");
        assert!(values.is_empty());
        assert_eq!(
            said(file(bytes, NonFinite::Keep, &mut budget())).as_deref(),
            Some("Expecting value: line 1 column 1 (char 0)")
        );
    }
    // with a line's end it is a byte that can't be read
    for found in [
        said(ndjson(b"\xef\n", &mut budget()).0),
        said(file(b"\xef\n", NonFinite::Keep, &mut budget())),
    ] {
        assert_eq!(
            found.as_deref(),
            Some("'utf-8' codec can't decode byte 0xef in position 0: invalid continuation byte")
        );
    }
}

/// A file that gives at most so many bytes at a read
struct Cut(Vec<u8>, usize);

struct Pieces<'a>(&'a [u8], usize);

impl Read for Pieces<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = self.1.min(buf.len()).min(self.0.len());
        let (piece, rest) = self.0.split_at_checked(n).unwrap_or((self.0, &[]));
        buf.iter_mut().zip(piece).for_each(|(to, from)| *to = *from);
        self.0 = rest;
        Ok(n)
    }
}

impl Open for Cut {
    fn open(&self) -> Result<Box<dyn Read + '_>, OpenError> {
        Ok(Box::new(Pieces(&self.0, self.1)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// Whether the file is read where the estimate may be `most`
fn read_within(file: &Cut, most: u64) -> bool {
    let limits = Limits {
        json_estimate: most,
        ..Limits::default()
    };
    load(
        &"a.json".to_owned(),
        file,
        NonFinite::Keep,
        Floats::Plain,
        Counted::WithUpload,
        &mut Budget::new(limits),
    )
    .is_ok()
}

#[test]
fn the_estimate_is_the_same_however_the_file_is_read() {
    let long = format!("[\"{}\\u0100\"]", "a".repeat((1 << 20) - 5));
    for text in [long.as_str(), r#"["\u0100"]"#, r#"["\ud800"]"#] {
        let estimate = cost(text.as_bytes());
        for at_a_time in [1, 2, 3, 1 << 20] {
            let file = Cut(text.as_bytes().to_vec(), at_a_time);
            assert!(read_within(&file, estimate), "{at_a_time} at a time");
            assert!(!read_within(&file, estimate - 1), "{at_a_time} at a time");
        }
    }
}
