//! An Apple Health export written again without some of its records: what is written, held to what the server writes of
//! the same documents (tools/pycompat_tables/apple_rewrite.py)

use std::io::{Cursor, Read as _, Write};

use pycompat::json::{self, Options, Value};
use records::Edition;
use records::import::apple::AppleRefusal;
use records::import::apple::rewrite::{RewriteError, without};
use records::import::{Budget, Limits, Open, OpenError, Refusal, Stop};
use records::read::xml::Attrs;

const TABLE: &str = include_str!("data/apple_rewrite.tsv");
const GONE: &str = "<Record type=\"gone\" value=\"1\"/>";
const KEPT: &str = "<Record type=\"kept\" value=\"7\"/>";
/// The reader takes the file in blocks of this many bytes
const BLOCK: usize = 64 * 1024;
const MIB: usize = 1 << 20;

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(&self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// A file that gives `most` bytes at a read, and after `good` bytes no more
struct Pieces {
    bytes: Vec<u8>,
    most: usize,
    good: Option<usize>,
}

struct Reading<'a>(&'a Pieces, usize);

impl std::io::Read for Reading<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.0.good.is_some_and(|good| self.1 >= good) {
            return Err(std::io::Error::other("gone"));
        }
        let rest = self.0.bytes.get(self.1..).unwrap_or_default();
        let n = rest.len().min(buf.len()).min(self.0.most);
        for (slot, &byte) in buf.iter_mut().zip(rest).take(n) {
            *slot = byte;
        }
        self.1 += n;
        Ok(n)
    }
}

impl Open for Pieces {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Reading(self, 0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.bytes.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// A head, a piece many times over, and a tail, made as they are read
struct Made {
    head: String,
    piece: String,
    times: usize,
    tail: String,
}

impl Open for Made {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        let mut all: Box<dyn std::io::Read> = Box::new(self.head.as_bytes());
        let mut left = self.times;
        let piece = self.piece.as_bytes();
        let mut at = 0;
        let many = std::iter::from_fn(move || {
            if left == 0 {
                return None;
            }
            let byte = piece.get(at).copied();
            at += 1;
            if at == piece.len() {
                (at, left) = (0, left - 1);
            }
            byte
        });
        all = Box::new(all.chain(Repeated(many)).chain(self.tail.as_bytes()));
        Ok(all)
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(0)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

struct Repeated<I>(I);

impl<I: Iterator<Item = u8>> std::io::Read for Repeated<I> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let mut n = 0;
        for (slot, byte) in buf.iter_mut().zip(self.0.by_ref()) {
            *slot = byte;
            n += 1;
        }
        Ok(n)
    }
}

/// A copy that takes `writes` writes and no more, and may not keep what it took
#[derive(Default)]
struct Failing {
    taken: Vec<u8>,
    writes: usize,
    unflushed: bool,
}

impl Write for Failing {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        if self.writes == 0 {
            return Err(std::io::ErrorKind::StorageFull.into());
        }
        self.writes -= 1;
        self.taken.extend_from_slice(buf);
        Ok(buf.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        if self.unflushed {
            return Err(std::io::ErrorKind::StorageFull.into());
        }
        Ok(())
    }
}

fn gone(attrs: &Attrs) -> bool {
    attrs.get("type") == Some("gone")
}

/// What came of it, where nothing was wrong with writing the copy
fn stops(got: Result<u64, RewriteError>) -> Result<u64, Stop> {
    match got {
        Ok(n) => Ok(n),
        Err(RewriteError::Stop(stop)) => Err(stop),
        // the copy is a Vec, which takes all it is given
        Err(RewriteError::Write(_)) => Err(Stop::Unreadable),
    }
}

fn no_room(got: &Result<u64, RewriteError>) -> bool {
    matches!(got, Err(RewriteError::Write(e)) if e.kind() == std::io::ErrorKind::StorageFull)
}

fn write_again(
    of: &dyn Open,
    drop: &dyn Fn(&Attrs) -> bool,
    limits: Limits,
) -> (Result<u64, Stop>, Vec<u8>) {
    let mut out = Vec::new();
    let got = without(of, &mut out, drop, &mut Budget::new(limits));
    (stops(got), out)
}

/// The count and the copy of a document without its records of type "gone"
fn copy(xml: &[u8]) -> (Result<u64, Stop>, Vec<u8>) {
    write_again(&Bytes(xml.to_vec()), &gone, Limits::default())
}

fn said(got: &Result<u64, Stop>) -> String {
    match got {
        Err(Stop::Refused(why)) => why.said(Edition::Server),
        other => format!("{other:?}"),
    }
}

fn refused(why: AppleRefusal) -> Result<u64, Stop> {
    Err(Stop::Refused(Refusal::Apple(why)))
}

fn over_limit() -> Result<u64, Stop> {
    Err(Stop::Refused(Refusal::OverLimit))
}

fn read_json(field: &str) -> Value {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(field, &options).map_or(Value::Null, |read| read.value)
}

fn item(v: &Value, at: usize) -> &Value {
    match v {
        Value::Array(a) => a.get(at).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn bytes(v: &Value) -> Vec<u8> {
    vault::base::decode_strict(text(v).as_bytes()).unwrap_or_default()
}

/// Whether a row's result is what is written of its document
fn same(args: &Value, given: &Value) -> Result<(), String> {
    let xml = bytes(item(args, 1));
    let Value::Array(types) = item(args, 2) else {
        return Err("no types".to_owned());
    };
    let drop = |attrs: &Attrs| {
        let kind = pycompat::text::lower(attrs.get("type").unwrap_or_default());
        types.iter().any(|t| text(t) == kind)
    };
    let (got, out) = write_again(&Bytes(xml), &drop, Limits::default());
    let Value::Object(given) = given else {
        return Err("no result".to_owned());
    };
    if let Some(error) = given.get("error").map(text) {
        let words = said(&got);
        let as_said = if error.starts_with("export.xml isn't well-formed XML (") {
            words.starts_with(error)
        } else if error.starts_with("This export.xml declares XML entities") {
            got == refused(AppleRefusal::Entities)
        } else {
            got == refused(AppleRefusal::OtherEncoding)
        };
        return as_said
            .then_some(())
            .ok_or_else(|| format!("{words}\n  want {error}"));
    }
    let want = bytes(given.get("out").unwrap_or(&Value::Null));
    let n = given.get("n").unwrap_or(&Value::Null);
    let written = got
        .as_ref()
        .ok()
        .and_then(|&n| i64::try_from(n).ok())
        .map(|n| read_json(&n.to_string()));
    if written.as_ref() != Some(n) || out != want {
        let cut = |b: &[u8]| {
            String::from_utf8_lossy(b)
                .chars()
                .take(400)
                .collect::<String>()
        };
        return Err(format!("{got:?} {}\n  want {}", cut(&out), cut(&want)));
    }
    Ok(())
}

fn held_to(kind: &str, rows: usize) {
    let mut seen = 0;
    let mut differ = Vec::new();
    for line in TABLE.lines() {
        let mut fields = line.split('\t');
        if fields.next() != Some(kind) {
            continue;
        }
        seen += 1;
        let args = read_json(fields.next().unwrap_or_default());
        let given = read_json(fields.next().unwrap_or_default());
        if let Err(why) = same(&args, &given) {
            differ.push(format!(
                "{} {:?}: {why}",
                text(item(&args, 0)),
                item(&args, 2) != &Value::Null
            ));
        }
    }
    assert!(seen >= rows, "{seen} rows");
    let first: Vec<&str> = differ.iter().take(8).map(String::as_str).collect();
    assert!(
        differ.is_empty(),
        "{} of {seen} differ\n{}",
        differ.len(),
        first.join("\n")
    );
}

#[test]
fn recorded_rewrite() {
    held_to("recorded", 6);
}

#[test]
fn made_documents_are_written_as_the_server_writes_them() {
    held_to("without", 640);
}

/// Records of both kinds among everything else a file can hold, over several blocks; and the file without the "gone"
fn long(times: usize) -> (Vec<u8>, Vec<u8>) {
    let (mut with, mut without) = (String::new(), String::new());
    let mut both = |s: &str| {
        with.push_str(s);
        without.push_str(s);
    };
    both(
        "\u{feff}<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n<!DOCTYPE HealthData [\n<!ELEMENT HealthData (Record*)>\n]>\n<HealthData>",
    );
    let mut left_out = Vec::new();
    for i in 0..times {
        let note = "\u{e9}".repeat(i % 97);
        let kept =
            format!("\r\n <!-- {note} -->\n\t<Record type=\"kept\" n=\"{i}\">{note}</Record>  ");
        let dropped =
            format!("\n <Record type=\"gone\" n=\"{i}\">\r\n  <M v=\"{note}\"/>\n </Record>");
        left_out.push((kept, dropped));
    }
    for (kept, dropped) in &left_out {
        with.push_str(kept);
        // the blank text before a record left out goes with it
        without.push_str(kept.trim_end_matches(pycompat::text::is_space));
        with.push_str(dropped);
    }
    let end = "\r\n</HealthData>\r\n<!-- the end -->\r\n";
    with.push_str(end);
    without.push_str(end);
    (with.into_bytes(), without.into_bytes())
}

#[test]
fn kept_bytes_are_the_same_bytes() {
    let (with, without) = long(2000);
    assert!(with.len() > 6 * BLOCK);
    let (got, out) = copy(&with);
    assert_eq!(got, Ok(2000));
    assert!(out == without);
}

#[test]
fn nothing_to_drop_is_the_same_file() {
    let (with, without) = long(2000);
    for xml in [&with, &without] {
        let (got, out) = write_again(&Bytes(xml.clone()), &|_| false, Limits::default());
        assert_eq!(got, Ok(0));
        assert!(&out == xml);
    }
}

#[test]
fn a_record_across_a_block_edge() {
    let record = "\n <Record type=\"gone\" value=\"1\">\n  <M/>\n </Record>";
    for edge in [BLOCK, 2 * BLOCK] {
        for before in edge - record.len() - 2..=edge + 2 {
            let head = "<HealthData><!--";
            let head = format!("{head}{}-->", "x".repeat(before - head.len() - 3));
            let xml = format!("{head}{record}{KEPT}</HealthData>");
            let (got, out) = copy(xml.as_bytes());
            assert_eq!(got, Ok(1), "{before}");
            assert!(
                out == format!("{head}{KEPT}</HealthData>").into_bytes(),
                "{before}"
            );
        }
    }
    // however the reads cut the file
    let (with, without) = long(700);
    for most in [1, 7, 4095] {
        let of = Pieces {
            bytes: with.clone(),
            most,
            good: None,
        };
        let (got, out) = write_again(&of, &gone, Limits::default());
        assert_eq!(got, Ok(700), "{most}");
        assert!(out == without, "{most}");
    }
}

#[test]
fn utf8_offsets() {
    let wide = "\u{e9}\u{20ac}\u{1f600}".repeat(9000);
    let xml = format!("<HealthData a=\"{wide}\">{wide}{GONE}{wide}{GONE}{KEPT}</HealthData>");
    let (got, out) = copy(xml.as_bytes());
    assert_eq!(got, Ok(2));
    assert!(
        out == format!("<HealthData a=\"{wide}\">{wide}{wide}{KEPT}</HealthData>").into_bytes()
    );
}

/// The places are the file's bytes whatever the encoding
#[test]
fn a_file_in_another_encoding_keeps_its_bytes() {
    let with = format!("<HealthData>\u{e9}\n {GONE}\n {KEPT}{GONE}</HealthData>\n");
    let without = format!("<HealthData>\u{e9}\n {KEPT}</HealthData>\n");
    for big in [false, true] {
        let utf16 = |s: &str| {
            let unit = |u: u16| {
                if big {
                    u.to_be_bytes()
                } else {
                    u.to_le_bytes()
                }
            };
            let mark = unit(0xfeff).into_iter();
            mark.chain(s.encode_utf16().flat_map(unit))
                .collect::<Vec<u8>>()
        };
        let (got, out) = copy(&utf16(&with));
        assert_eq!(got, Ok(2), "{big}");
        assert!(out == utf16(&without), "{big}");
    }
}

#[test]
fn blank_text_in_a_cdata_section_stays_in_it() {
    let xml = format!("<HealthData><![CDATA[ ]]>{GONE}<![CDATA[\n]]>\n {GONE}</HealthData>");
    let (got, out) = copy(xml.as_bytes());
    assert_eq!(got, Ok(2));
    assert_eq!(
        String::from_utf8_lossy(&out),
        "<HealthData><![CDATA[ ]]><![CDATA[\n]]></HealthData>"
    );
}

#[test]
fn an_export_that_stops_half_way_gives_no_record_left_out() {
    let (with, without) = long(900);
    for cut in (1..with.len()).step_by(997).chain([with.len() - 30]) {
        let (got, out) = copy(with.get(..cut).unwrap_or_default());
        assert!(
            said(&got).starts_with("export.xml isn't well-formed XML ("),
            "{cut}: {got:?}"
        );
        assert!(without.starts_with(&out), "{cut}");
    }
}

#[test]
fn what_can_be_written_is_written_as_the_file_is_read() {
    let (with, without) = long(900);
    let half = with.len() / 2;
    let (got, out) = write_again(
        &Pieces {
            bytes: with,
            most: 4096,
            good: Some(half),
        },
        &gone,
        Limits::default(),
    );
    assert_eq!(got, Err(Stop::Unreadable));
    assert!(without.starts_with(&out));
    assert!(out.len() > half / 4, "{}", out.len());
    // with no record to leave out, too
    let long = format!("<HealthData>{}", "<a/>\n".repeat(100_000));
    let of = Pieces {
        bytes: long.clone().into_bytes(),
        most: 4096,
        good: Some(long.len() - 1),
    };
    let (got, out) = write_again(&of, &|_| false, Limits::default());
    assert_eq!(got, Err(Stop::Unreadable));
    assert!(out.len() > 5 * BLOCK, "{}", out.len());
}

#[test]
fn a_file_that_cant_be_read_stops_the_copy() {
    struct Locked;
    impl Open for Locked {
        fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
            Err(OpenError::Unreadable)
        }
        fn size(&self) -> Result<u64, OpenError> {
            Err(OpenError::Unreadable)
        }
        fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
            Err(OpenError::Unreadable)
        }
    }
    let (got, out) = write_again(&Locked, &gone, Limits::default());
    assert_eq!((got, out), (Err(Stop::Unreadable), Vec::new()));
}

#[test]
fn a_copy_that_cant_be_written_is_said() {
    let (with, _) = long(900);
    let of = Bytes(with);
    let mut all = Failing {
        writes: usize::MAX,
        ..Failing::default()
    };
    let mut b = Budget::new(Limits::default());
    assert_eq!(stops(without(&of, &mut all, &gone, &mut b)), Ok(900));
    let writes = usize::MAX - all.writes;
    assert!(writes > 2, "{writes}");
    for writes in 0..writes {
        let mut copy = Failing {
            writes,
            ..Failing::default()
        };
        let got = without(&of, &mut copy, &gone, &mut b);
        assert!(no_room(&got), "{writes}: {got:?}");
        assert!(all.taken.starts_with(&copy.taken), "{writes}");
    }
    let mut copy = Failing {
        writes: usize::MAX,
        unflushed: true,
        ..Failing::default()
    };
    let got = without(&of, &mut copy, &gone, &mut b);
    assert!(no_room(&got), "{got:?}");
}

#[test]
fn an_entity_is_refused_wherever_it_stands() {
    for xml in [
        "<!DOCTYPE HealthData [<!ENTITY a \"b\">]><HealthData/>",
        "<HealthData><!-- <!ENTITY --></HealthData>",
        "<HealthData><![CDATA[<!ENTITY]]></HealthData>",
    ] {
        assert_eq!(copy(xml.as_bytes()).0, refused(AppleRefusal::Entities));
    }
}

fn made(head: &str, piece: &str, times: usize, tail: &str) -> Made {
    Made {
        head: head.to_owned(),
        piece: piece.to_owned(),
        times,
        tail: tail.to_owned(),
    }
}

/// More than 8 MiB is never kept back: a tag, a record left out, a comment or blank text
#[test]
fn what_is_kept_back_at_once_is_bounded() {
    let head = "<HealthData><Record type=\"gone\"";
    let cases = [
        made(&format!("{head} value=\""), "a", 40 * MIB, ""),
        made(
            &format!("{head}>"),
            "<M k='v'/>",
            MIB,
            "</Record></HealthData>",
        ),
        made("<HealthData><!--", "a", 9 * MIB, "--></HealthData>"),
        made("<HealthData>", "    ", 3 * MIB, "<a/></HealthData>"),
        made(
            &format!("{head} value=\""),
            "a",
            9 * MIB,
            "\"/></HealthData>",
        ),
        // after the root's end
        made("<HealthData/><!--", "a", 9 * MIB, "-->"),
    ];
    for (at, of) in cases.iter().enumerate() {
        let got = write_again(of, &gone, Limits::default()).0;
        assert_eq!(got, refused(AppleRefusal::TooLongToRewrite), "{at}");
    }
    // under it, and a record that is kept however long it is
    let under = made(
        &format!("{head}>"),
        "<M k='v'/>",
        700_000,
        "</Record></HealthData>",
    );
    let (got, out) = write_again(&under, &gone, Limits::default());
    assert_eq!((got, out), (Ok(1), b"<HealthData></HealthData>".to_vec()));
    let kept = made(
        "<HealthData><Record>",
        "<M k='v'/>",
        MIB,
        "</Record></HealthData>",
    );
    let (got, out) = write_again(&kept, &gone, Limits::default());
    assert_eq!(got, Ok(0));
    assert!(out.len() > 10 * MIB);
}

#[test]
fn a_long_export_takes_no_more_memory_than_a_short_one() {
    let piece = format!("\n {KEPT}\n {GONE}");
    let limits = Limits {
        held_bytes: 600_000,
        ..Limits::default()
    };
    let of = made("<HealthData>", &piece, 300_000, "\n</HealthData>");
    let (got, out) = write_again(&of, &gone, limits);
    assert_eq!(got, Ok(300_000));
    assert!(out.len() > 9 * MIB);
}

#[test]
fn what_is_read_and_not_yet_written_is_counted_and_let_go_of() {
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let long = made("<HealthData><!--", "a", 2 * MIB, "--></HealthData>");
    assert_eq!(write_again(&long, &gone, limits(3 << 20)).0, over_limit());
    // the reader's own: a name list of an element that is long in it and short in the file
    let attrs: String = (0..20_000).map(|i| format!(" a{i}=''")).collect();
    let many = format!("<HealthData{attrs}/>");
    assert_eq!(
        write_again(&Bytes(many.into_bytes()), &gone, limits(600_000)).0,
        over_limit()
    );
    // twice over on one budget
    let long = format!("<HealthData><!--{}--></HealthData>", "a".repeat(2 * MIB));
    let of = Bytes(long.into_bytes());
    let mut b = Budget::new(limits(12 << 20));
    for _ in 0..4 {
        assert_eq!(stops(without(&of, &mut Vec::new(), &gone, &mut b)), Ok(0));
    }
}

/// A DOCTYPE that gives a record's attributes values or another type changes what the attributes say
#[test]
fn a_doctype_that_changes_what_a_record_says_is_refused() {
    let with = |declared: &str| {
        let xml = format!(
            "<!DOCTYPE HealthData [{declared}]>\n<HealthData>\n <Record v=\"1\"/>\n</HealthData>"
        );
        copy(xml.as_bytes()).0
    };
    for declared in [
        "<!ATTLIST Record type CDATA \"gone\">",
        "<!ATTLIST Record type CDATA #FIXED \"gone\">",
        "<!ATTLIST Record unit CDATA 'x'>",
        "<!ATTLIST Record type NMTOKEN #REQUIRED>",
        "<!ATTLIST Record type ID #IMPLIED>",
        "<!ATTLIST Record type (gone|kept) #IMPLIED>",
        "<!NOTATION n SYSTEM \"n\"><!ATTLIST Record type NOTATION (n) #IMPLIED>",
        "<!ATTLIST Record unit CDATA #IMPLIED type NMTOKEN #REQUIRED>",
        "<!ATTLIST Record unit CDATA #IMPLIED><!ATTLIST Record type CDATA \"gone\">",
    ] {
        assert_eq!(
            with(declared),
            refused(AppleRefusal::AttributesDeclared),
            "{declared}"
        );
    }
    for declared in [
        "<!ATTLIST Record type CDATA #REQUIRED>",
        "<!ATTLIST Record type CDATA #IMPLIED unit NMTOKEN #IMPLIED>",
        // the first declaration of an attribute is the one that counts
        "<!ATTLIST Record type CDATA #REQUIRED><!ATTLIST Record type NMTOKEN #REQUIRED>",
        "<!ATTLIST Record type CDATA #IMPLIED type CDATA \"gone\">",
        // of another element, by the name as written
        "<!ATTLIST Correlation type NMTOKEN \"gone\"><!ATTLIST a:Record type CDATA \"gone\">",
        "<!ATTLIST record type CDATA \"gone\">",
    ] {
        assert_eq!(with(declared), Ok(0), "{declared}");
    }
}

#[test]
fn blanks_that_end_a_long_line_of_several_parts_stay() {
    let line = format!("{}{}", "a".repeat(70_000), " ".repeat(300_000));
    let xml = format!("<HealthData>{line}{GONE}</HealthData>");
    let (got, out) = copy(xml.as_bytes());
    assert_eq!(got, Ok(1));
    assert!(out == format!("<HealthData>{line}</HealthData>").into_bytes());
}

/// A file not in UTF-8 gives a long run of text in several pieces
#[test]
fn blanks_that_end_a_line_of_a_latin_1_file_stay() {
    let head = b"<?xml version=\"1.0\" encoding=\"ISO-8859-1\"?><HealthData>";
    for before in [1000, 1020, 1030, 3000, 2 * BLOCK] {
        let mut line = vec![0xE9; before];
        line.resize(before + 2000, b' ');
        let xml = [head.as_slice(), &line, GONE.as_bytes(), b"</HealthData>"].concat();
        let (got, out) = copy(&xml);
        assert_eq!(got, Ok(1), "{before}");
        assert!(
            out == [head.as_slice(), &line, b"</HealthData>"].concat(),
            "{before}"
        );
    }
}

/// Where a part of a long line ends the file's block, what follows is still read for itself
#[test]
fn what_follows_a_long_line_goes_with_a_record_as_after_a_short_one() {
    let comment = "<!--c-->";
    // the reader's buffer ends 4 KiB past a block, and so does a part
    let end = 2 * BLOCK + 4096 - "<HealthData>".len();
    for before in end - 40..end + 8 {
        let line = "a".repeat(before);
        for (what, after, left) in [
            ("record", format!("{GONE}\n {GONE}"), ""),
            ("markup", format!("{comment}\n {GONE}"), comment),
            ("line end", format!("\n {GONE}"), ""),
            ("record, no line end", format!("{GONE} {GONE}"), ""),
            ("markup, no line end", format!("{comment} {GONE}"), comment),
        ] {
            let xml = format!("<HealthData>{line}{after}</HealthData>");
            let (_, out) = copy(xml.as_bytes());
            assert!(
                out == format!("<HealthData>{line}{left}</HealthData>").into_bytes(),
                "{before} {what}"
            );
        }
    }
}

/// The names of the attributes a DOCTYPE declares for records are counted while they are kept
#[test]
fn what_a_doctype_declares_is_counted() {
    let long = "a".repeat(2000);
    let attrs: String = (0..1000)
        .map(|i| format!(" {long}{i} CDATA #IMPLIED"))
        .collect();
    let xml = format!("<!DOCTYPE HealthData [<!ATTLIST Record{attrs}>]>\n<HealthData/>");
    let limits = Limits {
        held_bytes: 8_000_000,
        ..Limits::default()
    };
    let got = write_again(&Bytes(xml.into_bytes()), &gone, limits).0;
    assert_eq!(got, over_limit());
}

/// Text, CDATA and comments are written as they are read, however long they are together
#[test]
fn long_text_and_many_comments_are_written_as_they_come() {
    let line = "a]".repeat(9 * MIB / 2);
    let comments = "<!--c-->".repeat(2 * MIB);
    let lines = "<!--c-->\n<?p?>\n".repeat(700_000);
    let limits = Limits {
        held_bytes: 1 << 20,
        ..Limits::default()
    };
    for (what, xml) in [
        ("text", format!("<HealthData>{line}</HealthData>")),
        (
            "text in an element",
            format!("<HealthData><a>{line}</a></HealthData>"),
        ),
        (
            "cdata",
            format!("<HealthData><![CDATA[{line}]]></HealthData>"),
        ),
        (
            "blank cdata",
            format!(
                "<HealthData><![CDATA[{}]]></HealthData>",
                " ".repeat(9 * MIB)
            ),
        ),
        // no record left out can stand beside it
        (
            "blank in an element",
            format!("<HealthData><a>{}</a></HealthData>", " ".repeat(9 * MIB)),
        ),
        ("comments", format!("<HealthData>{comments}</HealthData>")),
        ("before the root", format!("{lines}<HealthData/>")),
        ("after the root", format!("<HealthData/>\n{lines}")),
        (
            "blank around the root",
            format!("{0}<HealthData/>{0}", "<!--c-->\n    ".repeat(700_000)),
        ),
    ] {
        let (got, out) = write_again(&Bytes(xml.clone().into_bytes()), &gone, limits);
        assert_eq!(got, Ok(0), "{what}");
        assert!(out == xml.into_bytes(), "{what}");
    }
}

/// Blank text goes with the record after it, so it is kept back until what follows it is read
#[test]
fn blank_text_before_a_record_is_kept_back_to_the_limit() {
    let under = " ".repeat(8 * MIB - 2 * BLOCK);
    // a run of text begins after each line end
    let xml = format!("<HealthData>x\n{under}{GONE}</HealthData>");
    let (got, out) = copy(xml.as_bytes());
    assert_eq!((got, out), (Ok(1), b"<HealthData>x</HealthData>".to_vec()));
    let over = " ".repeat(8 * MIB + BLOCK);
    let xml = format!("<HealthData>x\n{over}{GONE}</HealthData>");
    assert_eq!(
        copy(xml.as_bytes()).0,
        refused(AppleRefusal::TooLongToRewrite)
    );
}

/// A run of text read in parts is blank only where all of it is
#[test]
fn blank_text_at_the_end_of_a_long_line_stays() {
    for long in [BLOCK, 2 * BLOCK, 3 * BLOCK] {
        for before in long - 8..long + 8 {
            let line = format!("{}{}", "a".repeat(before), " ".repeat(40));
            let xml = format!("<HealthData>{line}{GONE}</HealthData>");
            let (got, out) = copy(xml.as_bytes());
            assert_eq!(got, Ok(1), "{before}");
            assert!(
                out == format!("<HealthData>{}</HealthData>", line).into_bytes(),
                "{before}"
            );
        }
    }
}
