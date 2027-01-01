//! The XML reader by value: what it refuses and in which words, what it reads of a document longer than its blocks,
//! its limits, the memory a long document takes, and the tree.

use std::io::{self, Read};

use proptest::prelude::*;
use records::import::{Budget, Limits};
use records::read::xml::{
    Cost, Doctype, Event, Expat, MAX_TOKEN, Reader, Rules, Tree, XmlError, tree, understood,
};

const REFUSE: Rules = Rules {
    doctype: Doctype::Refuse,
    depth: 1000,
    attributes: 100_000,
    name_bytes: 64 * 1024,
    namespaces: 100_000,
    namespace_bytes: 16 * 1024 * 1024,
};

const SUBSET: Rules = Rules {
    doctype: Doctype::SubsetWithoutEntities,
    depth: 1000,
    attributes: 100_000,
    name_bytes: 64 * 1024,
    namespaces: 100_000,
    namespace_bytes: 16 * 1024 * 1024,
};

/// Each event as one line, or why the reading stopped
fn events<R: Read>(r: R, rules: Rules) -> Result<Vec<String>, XmlError> {
    let mut reader = Reader::new(r, rules);
    let mut seen = Vec::new();
    while let Some(event) = reader.next()? {
        seen.push(match event {
            Event::Start { name, attrs, at } => {
                let attrs: Vec<String> = attrs
                    .iter()
                    .map(|(n, v)| format!("{}={v}", n.universal()))
                    .collect();
                format!("<{} {} @{at}", name.universal(), attrs.join(" "))
            }
            Event::Text { text, .. } => format!("\"{text}"),
            Event::End { name, end } => format!(">{} @{end}", name.universal()),
        });
    }
    Ok(seen)
}

fn refusal(doc: &str) -> XmlError {
    events(doc.as_bytes(), REFUSE).map_or_else(|e| e, |_| XmlError::Io)
}

fn words(doc: &str) -> String {
    refusal(doc).words().unwrap_or_default()
}

fn utf16(doc: &str) -> Vec<u8> {
    let mut bytes = vec![0xFF, 0xFE];
    bytes.extend(doc.encode_utf16().flat_map(u16::to_le_bytes));
    bytes
}

#[test]
fn refusals_are_said_in_expats_words() {
    assert_eq!(words("<a><b></a>"), "mismatched tag: line 1, column 8");
    assert_eq!(words(""), "no element found: line 1, column 0");
    assert_eq!(
        words("<a/><b/>"),
        "junk after document element: line 1, column 4"
    );
    assert_eq!(words("<a>&nbsp;</a>"), "undefined entity: line 1, column 3");
    assert_eq!(
        words("<a>\n<b>\r\n </a>"),
        "mismatched tag: line 3, column 3"
    );
}

#[test]
fn an_error_is_the_reader_s_answer_from_then_on() {
    let mut reader = Reader::new(&b"<a></b>"[..], REFUSE);
    assert!(matches!(reader.next(), Ok(Some(Event::Start { .. }))));
    for _ in 0..2 {
        assert!(matches!(
            reader.next(),
            Err(XmlError::Broken {
                what: Expat::TagMismatch,
                line: 1,
                column: 5
            })
        ));
    }
}

#[test]
fn declared_entities_are_never_read() {
    let laughs = "<!DOCTYPE l [<!ENTITY a \"aaaaaaaaaa\"><!ENTITY b \"&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;\">\
                  <!ENTITY c \"&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;\">]><l>&c;</l>";
    let outside = "<!DOCTYPE a [<!ENTITY x SYSTEM \"file:///nowhere\">]><a>&x;</a>";
    for doc in [laughs, outside] {
        for rules in [REFUSE, SUBSET] {
            assert_eq!(
                events(doc.as_bytes(), rules),
                Err(XmlError::Declared),
                "{doc}"
            );
            assert_eq!(
                events(&utf16(doc)[..], rules),
                Err(XmlError::Declared),
                "{doc} in UTF-16"
            );
        }
    }
}

#[test]
fn a_subset_may_declare_elements_and_attributes() {
    let doc = "<!DOCTYPE a [<!ELEMENT a (b)*><!ATTLIST b x CDATA #IMPLIED>]><a><b x=\"1\"/></a>";
    assert_eq!(events(doc.as_bytes(), REFUSE), Err(XmlError::Declared));
    let read = events(doc.as_bytes(), SUBSET).unwrap_or_default();
    assert_eq!(read, ["<a  @61", "<b x=1 @64", ">b @74", ">a @78"]);
}

#[test]
fn a_subset_s_defaults_and_types_are_not_applied() {
    let doc = "<!DOCTYPE a [<!ATTLIST a d CDATA \"given\" t NMTOKEN #IMPLIED>]><a t=\" v \"/>";
    let read = events(doc.as_bytes(), SUBSET).unwrap_or_default();
    assert_eq!(read.first().map(String::as_str), Some("<a t= v  @62"));
}

#[test]
fn a_subset_takes_no_parameter_entity() {
    assert_eq!(
        events(&b"<!DOCTYPE a [%p;]><a/>"[..], SUBSET),
        Err(XmlError::Declared)
    );
}

#[test]
fn encodings_that_are_none_are_told_apart() {
    let doc = |name: &str| format!("<?xml version=\"1.0\" encoding=\"{name}\"?><a/>");
    assert_eq!(refusal(&doc("no-such")), XmlError::Encoding);
    assert_eq!(refusal(&doc("shift_jis")), XmlError::MultiByte);
}

/// Text and markup that a block's end can fall anywhere in
const STRADDLE: &str = "y]]x\r\né\u{1F48A}&amp;<![CDATA[z]\r\n]]]><!--c--><b n='1\r\n2'/></a>";

#[test]
fn a_block_s_end_changes_nothing() {
    let short = events(format!("<a>{STRADDLE}").as_bytes(), REFUSE).unwrap_or_default();
    assert!(short.len() > 10, "{short:?}");
    // the first block ends at the first `>`, and the next is 64 KiB on
    for pad in 65_536 - STRADDLE.len() - 4..65_536 + 4 {
        let x = "x".repeat(pad);
        let long = events(format!("<a>{x}{STRADDLE}").as_bytes(), REFUSE).unwrap_or_default();
        let text = long.get(1).map_or(0, String::len);
        assert_eq!(text, pad + 5, "{pad}");
        let shift = |line: &String| {
            line.rsplit_once('@').map_or_else(
                || line.clone(),
                |(head, n)| {
                    let n: usize = n.parse().unwrap_or(0);
                    format!("{head}@{}", if n > 3 { n + pad } else { n })
                },
            )
        };
        let mut expected: Vec<String> = short.iter().map(shift).collect();
        if let Some(first) = expected.get_mut(1) {
            *first = format!("\"{x}y]]x");
        }
        assert_eq!(long, expected, "{pad}");
    }
}

/// Gives a byte at a time
struct Trickle<'a>(&'a [u8]);

impl Read for Trickle<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = self.0.len().min(buf.len()).min(1);
        let (now, later) = self.0.split_at(n);
        buf.get_mut(..n).unwrap_or_default().copy_from_slice(now);
        self.0 = later;
        Ok(n)
    }
}

#[test]
fn short_reads_change_nothing() {
    let doc = format!("<?xml version=\"1.0\"?><a>{STRADDLE}");
    for bytes in [doc.clone().into_bytes(), utf16(&doc)] {
        assert_eq!(events(Trickle(&bytes), REFUSE), events(&bytes[..], REFUSE));
    }
}

struct Broken;

impl Read for Broken {
    fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
        Err(io::Error::other("no"))
    }
}

#[test]
fn many_cdata_sections_in_utf16() {
    // would take minutes if each cost as much as the text after it
    let doc = format!("<a>{}</a>", "<![CDATA[x]]>".repeat(200_000));
    assert_eq!(
        events(&utf16(&doc)[..], REFUSE).map(|e| e.len()),
        Ok(200_002)
    );
}

#[test]
fn a_file_that_can_t_be_read_is_said() {
    assert_eq!(events(Broken, REFUSE), Err(XmlError::Io));
}

/// `head`, then `body` over and over up to `len` bytes of it, then `tail`
struct Made {
    head: &'static [u8],
    body: &'static [u8],
    len: u64,
    tail: &'static [u8],
    at: u64,
}

impl Read for Made {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let head = self.head.len() as u64;
        let mut n = 0;
        for slot in buf.iter_mut() {
            let from =
                |part: &[u8], i: u64| part.get(usize::try_from(i).unwrap_or(usize::MAX)).copied();
            let next = if self.at < head {
                from(self.head, self.at)
            } else if self.at < head + self.len {
                from(self.body, (self.at - head) % self.body.len() as u64)
            } else {
                from(self.tail, self.at - head - self.len)
            };
            let Some(next) = next else {
                break;
            };
            *slot = next;
            self.at += 1;
            n += 1;
        }
        Ok(n)
    }
}

#[test]
fn streams_in_constant_memory() {
    // 2 GiB in lines of 4 KiB, a record each
    const LINE: &[u8] = &{
        let mut line = [b'x'; 4096];
        let head = *b"<r a=\"1\" b=\"two\">";
        let tail = *b"</r>\n";
        let mut i = 0;
        while i < head.len() {
            line[i] = head[i];
            i += 1;
        }
        i = 0;
        while i < tail.len() {
            line[4096 - tail.len() + i] = tail[i];
            i += 1;
        }
        line
    };
    let made = Made {
        head: b"<all xmlns:p=\"u\">\n",
        body: LINE,
        len: 2 * 1024 * 1024 * 1024,
        tail: b"</all>",
        at: 0,
    };
    let mut reader = Reader::new(made, REFUSE);
    let (mut records, mut most) = (0_u64, 0);
    while let Ok(Some(event)) = reader.next() {
        if matches!(event, Event::Start { .. }) {
            records += 1;
        }
        if records % 64 == 0 {
            most = most.max(reader.held());
        }
    }
    assert!(matches!(reader.next(), Ok(None)));
    assert_eq!(records, 524_289);
    assert!(most < 8 * 1024 * 1024, "{most} bytes held");
}

#[test]
fn a_line_past_the_longest_token_is_refused() {
    let made = Made {
        head: b"<a>",
        body: b"x",
        len: MAX_TOKEN as u64 + 200_000,
        tail: b"</a>",
        at: 0,
    };
    assert_eq!(
        events(made, REFUSE).map(|e| e.len()),
        Err(XmlError::TooMany)
    );
}

#[test]
fn depth_1000_and_1001() {
    let deep = |n: usize| format!("{}{}", "<a>".repeat(n), "</a>".repeat(n));
    assert_eq!(
        events(deep(1000).as_bytes(), REFUSE).map(|e| e.len()),
        Ok(2000)
    );
    assert_eq!(refusal(&deep(1001)), XmlError::TooDeep);
    let ofx = Rules {
        depth: 64,
        ..REFUSE
    };
    assert_eq!(events(deep(65).as_bytes(), ofx), Err(XmlError::TooDeep));
}

fn attributes(n: usize) -> String {
    let list: String = (0..n).map(|i| format!(" a{i}=''")).collect();
    format!("<a{list}/>")
}

#[test]
fn an_attribute_list_of_100001() {
    assert_eq!(
        events(attributes(100_000).as_bytes(), REFUSE).map(|e| e.len()),
        Ok(2)
    );
    assert_eq!(refusal(&attributes(100_001)), XmlError::TooMany);
}

#[test]
fn a_name_past_64_kib() {
    let named = |n: usize| format!("<{}/>", "n".repeat(n));
    let attribute = |n: usize| format!("<a {}=''/>", "n".repeat(n));
    for doc in [named, attribute] {
        assert!(events(doc(65_536).as_bytes(), REFUSE).is_ok());
        assert_eq!(refusal(&doc(65_537)), XmlError::TooMany);
    }
}

#[test]
fn duplicate_attribute_is_refused() {
    assert_eq!(
        words("<a x=\"1\" x=\"2\"/>"),
        "duplicate attribute: line 1, column 9"
    );
    let many = format!(
        "<a{} a3=''/>",
        attributes(100_000)
            .trim_start_matches("<a")
            .trim_end_matches("/>")
    );
    assert_eq!(refusal(&many), XmlError::TooMany);
    let some: String = (0..20).map(|i| format!(" a{i}=''")).collect();
    assert!(words(&format!("<a{some} a3=''/>")).starts_with("duplicate attribute"));
}

#[test]
fn many_namespaces_and_many_elements_after_a_wide_one() {
    // each of these would take minutes if it cost as much as the whole document
    let declared: String = (0..40_000)
        .map(|i| format!(" xmlns:p{i}='u{i}' p{i}:a=''"))
        .collect();
    let narrow = "<b a='' c='' d='' e='' f='' g='' h='' i='' j=''/>".repeat(20_000);
    let doc = format!("<a{declared}>{narrow}</a>");
    assert_eq!(events(doc.as_bytes(), REFUSE).map(|e| e.len()), Ok(40_002));
    let mut budget = Budget::new(Limits::default());
    assert!(read(&doc, &mut budget).is_ok());
}

fn read(doc: &str, budget: &mut Budget) -> Result<Tree, XmlError> {
    tree(doc.as_bytes(), REFUSE, Cost::CCDA, budget, |_, _| false)
}

#[test]
fn the_tree_has_text_and_tail_as_elementtree() {
    let doc = "<r xmlns=\"u\" xmlns:s=\"v\">a<b k=\"1\" s:k=\"2\">c<d>e</d>f<!--x-->g</b>h<s:b/><b><d>i</d></b>j</r>";
    let mut budget = Budget::new(Limits::default());
    let Ok(t) = read(doc, &mut budget) else {
        panic!("not read")
    };
    let Some(r) = t.root() else { panic!("no root") };
    assert!(r.is("{u}r"));
    assert_eq!(r.text(), "a");
    let b = r.find("{u}b");
    assert_eq!(b.and_then(|b| b.attr("k")), Some("1"));
    assert_eq!(b.and_then(|b| b.attr("{v}k")), Some("2"));
    assert_eq!(b.and_then(|b| b.attr("missing")), None);
    assert_eq!(b.map(|b| (b.text(), b.tail())), Some(("c", "h")));
    assert_eq!(
        b.and_then(|b| b.find("{u}d")).map(|d| (d.text(), d.tail())),
        Some(("e", "fg"))
    );
    assert_eq!(b.map(|b| b.all_text()), Some("cefg".to_owned()));
    assert_eq!(r.all_text(), "acefghij");
    assert_eq!(r.children().count(), 3);
    assert_eq!(r.iter().count(), 6);
    let texts = |path: &str| r.find_all(path).map(|e| e.all_text()).collect::<Vec<_>>();
    assert_eq!(texts("{u}b"), ["cefg", "i"]);
    assert_eq!(texts("{u}b/{u}d"), ["e", "i"]);
    assert_eq!(texts(".//{u}d"), ["e", "i"]);
    assert_eq!(texts("*"), ["cefg", "", "i"]);
    assert_eq!(texts("{v}b"), [""]);
    assert!(texts("b").is_empty());
    assert!(t.held() > 0);
    budget.release(t.held());
}

#[test]
fn a_tree_is_held_to_its_estimate() {
    // an element 100, one with two attributes 300 + 64 each besides, a piece of text 80 and 1 or 4 a character
    let doc = "<a x='' y=''>ab\né</a>";
    let estimate = 100 + 300 + 128 + (80 + 2) + (80 + 1) + (80 + 4);
    let within = |most| {
        let mut budget = Budget::new(Limits {
            tree_estimate: most,
            ..Limits::default()
        });
        read(doc, &mut budget).map(|_| ())
    };
    assert_eq!(within(estimate), Ok(()));
    assert_eq!(within(estimate - 1), Err(XmlError::TooLarge));
}

#[test]
fn a_tree_is_held_in_the_budget() {
    let doc = format!("<a>{}</a>", "<b>text</b>".repeat(100));
    let mut budget = Budget::new(Limits {
        held_bytes: 4000,
        ..Limits::default()
    });
    assert_eq!(
        read(&doc, &mut budget).map(|_| ()),
        Err(XmlError::OverLimit)
    );
}

/// The byte order marks, and none
const MARKS: [&[u8]; 4] = [b"", b"\xEF\xBB\xBF", b"\xFF\xFE", b"\xFE\xFF"];

#[test]
fn each_element_and_piece_is_work_for_the_budget() {
    let doc = format!("<a>{}</a>", "<b x=''>t</b>".repeat(10));
    let within = |cells| {
        let mut budget = Budget::new(Limits {
            cells,
            ..Limits::default()
        });
        read(&doc, &mut budget).map(|_| ())
    };
    // an element, its attributes and each piece of text count one
    assert_eq!(within(31), Ok(()));
    assert_eq!(within(30), Err(XmlError::OverLimit));
}

#[test]
fn a_refused_tree_gives_back_what_it_held() {
    let mut budget = Budget::new(Limits {
        held_bytes: 100_000,
        ..Limits::default()
    });
    let cut = format!("<a>{}", "<b>text</b>".repeat(100));
    assert!(read(&cut, &mut budget).is_err());
    assert!(budget.hold(100_000).is_ok());
}

#[test]
fn groups_in_a_doctype_s_content_are_held_to_the_depth() {
    let doc = |n: usize| {
        let (open, close) = ("(".repeat(n), ")".repeat(n));
        format!("<!DOCTYPE a [<!ELEMENT a {open}b{close}>]><a/>")
    };
    assert!(events(doc(1000).as_bytes(), SUBSET).is_ok());
    assert_eq!(events(doc(1001).as_bytes(), SUBSET), Err(XmlError::TooDeep));
    // side by side they are not inside one another
    let beside = format!("<!DOCTYPE a [<!ELEMENT a ({}b)>]><a/>", "(b),".repeat(2000));
    assert!(events(beside.as_bytes(), SUBSET).is_ok());
    let never = format!("<!DOCTYPE a [<!ELEMENT a {}", "(".repeat(1_000_000));
    assert_eq!(events(never.as_bytes(), SUBSET), Err(XmlError::TooDeep));
}

#[test]
fn a_tag_s_attributes_are_read_before_its_depth_is_said() {
    let one = Rules { depth: 1, ..REFUSE };
    assert_eq!(events(&b"<a><b/></a>"[..], one), Err(XmlError::TooDeep));
    assert!(matches!(
        events(&b"<a><b x='&z;'/></a>"[..], one),
        Err(XmlError::Broken { .. })
    ));
}

#[test]
fn the_limits_are_the_ones_given() {
    let limits = Limits::default().xml;
    let rules = Rules::new(Doctype::Refuse, limits);
    assert_eq!(
        (rules.depth, rules.attributes, rules.name_bytes),
        (1000, 100_000, 64 * 1024)
    );
    assert_eq!(
        (rules.namespaces, rules.namespace_bytes),
        (100_000, 16 * 1024 * 1024)
    );
    let two = Rules {
        attributes: 2,
        name_bytes: 3,
        ..REFUSE
    };
    assert!(events(&b"<abc x='' y=''/>"[..], two).is_ok());
    for doc in ["<a x='' y='' z=''/>", "<abcd/>", "<a wxyz=''/>"] {
        assert_eq!(events(doc.as_bytes(), two), Err(XmlError::TooMany), "{doc}");
    }
}

#[test]
fn namespaces_in_scope_are_counted() {
    let two = Rules {
        namespaces: 2,
        ..REFUSE
    };
    let beside = "<a xmlns:p='u'><b xmlns:q='u'/><b xmlns:r='u'/></a>";
    assert!(events(beside.as_bytes(), two).is_ok());
    let within = "<a xmlns:p='u'><b xmlns:q='u'><c xmlns='u'/></b></a>";
    assert_eq!(events(within.as_bytes(), two), Err(XmlError::TooMany));
}

#[test]
fn bytes_of_namespaces_in_scope_are_counted() {
    // each prefix, and each namespace once
    let nine = Rules {
        namespace_bytes: 9,
        ..REFUSE
    };
    for fits in [
        "<a xmlns:p='abcdefg'><b xmlns:q='abcdefg'/></a>",
        "<a><b xmlns:p='abcdefgh'/><b xmlns:q='12345678'/></a>",
    ] {
        assert!(events(fits.as_bytes(), nine).is_ok(), "{fits}");
    }
    for over in [
        "<a xmlns:p='abcdefgh'><b xmlns='abcdefgh' xmlns:q='abcdefgh'/></a>",
        "<a xmlns:p='abcdefg'><b xmlns:qq='abcdefg'/></a>",
        "<a xmlns:p='abcd'><b xmlns:q='efghi'/></a>",
    ] {
        assert_eq!(
            events(over.as_bytes(), nine),
            Err(XmlError::TooMany),
            "{over}"
        );
    }
}

/// `deep` elements inside one another, each declaring `each` namespaces of its own
fn declaring(deep: usize, each: usize) -> String {
    let open: String = (0..deep)
        .map(|d| {
            let list: String = (0..each)
                .map(|i| format!(" xmlns:p{d}_{i}='u{d}_{i}'"))
                .collect();
            format!("<a{list}>")
        })
        .collect();
    open + &"</a>".repeat(deep)
}

#[test]
fn nested_namespaces_are_held_in_bounds() {
    let doc = declaring(999, 100);
    let mut reader = Reader::new(doc.as_bytes(), REFUSE);
    let mut most = 0;
    while let Ok(Some(_)) = reader.next() {
        most = most.max(reader.held());
    }
    assert!(matches!(reader.next(), Ok(None)));
    assert!(
        most > 10 * 1024 * 1024 && most < 64 * 1024 * 1024,
        "{most} bytes held"
    );
    assert_eq!(refusal(&declaring(999, 101)), XmlError::TooMany);

    // the tree holds what the reader does while it reads, and gives it back
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let mut small = Budget::new(limits(most as u64 / 2));
    assert_eq!(read(&doc, &mut small).map(|_| ()), Err(XmlError::OverLimit));
    assert!(small.hold(most / 2).is_ok());
    let mut enough = Budget::new(limits(2 * most as u64));
    let tree = read(&doc, &mut enough);
    let held = tree.as_ref().map_or(0, Tree::held);
    assert!(held > 0 && held < most, "{held}");
    assert!(enough.hold(2 * most - held).is_ok());
}

#[test]
fn the_names_of_the_elements_still_open_are_held() {
    let name = "n".repeat(60_000);
    let doc = format!("<{name}>").repeat(100) + &format!("</{name}>").repeat(100);
    let mut reader = Reader::new(doc.as_bytes(), REFUSE);
    let mut most = 0;
    while let Ok(Some(_)) = reader.next() {
        most = most.max(reader.held());
    }
    assert!(matches!(reader.next(), Ok(None)));
    assert!(
        most > 6_000_000 && most < 16 * 1024 * 1024,
        "{most} bytes held"
    );
}

#[test]
fn a_tree_holds_its_namespaces_once() {
    let long = "u".repeat(100_000);
    let doc = format!("<a xmlns='{long}'>{}</a>", "<b/>".repeat(100));
    let mut budget = Budget::new(Limits::default());
    let held = read(&doc, &mut budget).map_or(0, |t| t.held());
    assert!(held > 100_000 && held < 200_000, "{held}");
}

#[test]
fn each_piece_of_text_has_its_place() {
    let doc = "<a>x\r\n&amp;<![CDATA[y]]></a>";
    for (bytes, mark, wide) in [
        (doc.as_bytes().to_vec(), 0, 1),
        ([b"\xEF\xBB\xBF", doc.as_bytes()].concat(), 3, 1),
        (utf16(doc), 2, 2),
    ] {
        let mut reader = Reader::new(&bytes[..], REFUSE);
        let mut places = Vec::new();
        while let Ok(Some(event)) = reader.next() {
            let at = match event {
                Event::Text { at, .. } => Some(at),
                _ => None,
            };
            places.push((at, reader.offset()));
        }
        let on = |n: u64| mark + wide * n;
        let expected = [
            (None, on(3)),
            (Some(on(3)), on(4)),
            (Some(on(4)), on(6)),
            (Some(on(6)), on(11)),
            (Some(on(20)), on(21)),
            (None, on(28)),
        ];
        assert_eq!(places, expected);
    }
}

fn stopped(doc: &str, stop: impl FnMut(&str, usize) -> bool) -> Vec<(String, String, String)> {
    let mut stop = stop;
    let mut budget = Budget::new(Limits::default());
    let read = tree(
        doc.as_bytes(),
        REFUSE,
        Cost::CCDA,
        &mut budget,
        |name, open| stop(name.local(), open),
    );
    let Ok(t) = read else {
        return Vec::new();
    };
    t.root().map_or_else(Vec::new, |r| {
        r.iter()
            .map(|e| {
                (
                    e.name().local().to_owned(),
                    e.text().to_owned(),
                    e.all_text(),
                )
            })
            .collect()
    })
}

#[test]
fn a_tree_stops_where_it_is_told() {
    let row = |n: &str, t: &str, all: &str| (n.to_owned(), t.to_owned(), all.to_owned());
    // what follows the place is not looked at
    let doc = "<r>a<h>b<n>c</n>d</h>e<s>f<c>g</c></s><c/><";
    assert_eq!(
        stopped(doc, |name, open| name == "c" && open == 2),
        [
            row("r", "a", "abcdefg"),
            row("h", "b", "bcd"),
            row("n", "c", "c"),
            row("s", "f", "fg"),
            row("c", "g", "g"),
        ]
    );
    let doc = "<r>a<h>b<n>c</n>d</h>e<s>f<c>g</c></s><<";
    assert_eq!(
        stopped(doc, |name, _| name == "c"),
        [
            row("r", "a", "abcdef"),
            row("h", "b", "bcd"),
            row("n", "c", "c"),
            row("s", "f", "f"),
        ]
    );
    let mut count = 0;
    assert_eq!(
        stopped("<r><a/><b/><c/></r>", |_, _| {
            count += 1;
            count > 2
        }),
        [row("r", "", ""), row("a", "", "")]
    );
    assert_eq!(stopped("<r/>", |_, _| true), Vec::new());
}

/// The paths with a condition or a deep step that C-CDA is read by, and plain ones like the rest
const PATHS: [&str; 7] = [
    "{urn:hl7-org:v3}entryRelationship[@typeCode='RSON']/{urn:hl7-org:v3}observation",
    "{urn:hl7-org:v3}participant[@typeCode='LOC']/{urn:hl7-org:v3}participantRole",
    "{urn:hl7-org:v3}text//{urn:hl7-org:v3}tr",
    ".//{urn:hl7-org:v3}table",
    "{urn:a/b[1]}x/y",
    "a[@{urn:x/y}k=\"it's/]\"]/b",
    "*",
];

#[test]
fn a_path_s_condition_picks_by_an_attribute() {
    let doc = "<r xmlns:p='u'><a k='x'>1</a><a k=\"it's/]\">2</a><a>3</a><a p:k='x'>4</a><b k='x'>5</b></r>";
    let mut budget = Budget::new(Limits::default());
    let Ok(t) = read(doc, &mut budget) else {
        panic!("not read")
    };
    let Some(r) = t.root() else { panic!("no root") };
    let texts = |path: &str| r.find_all(path).map(|e| e.all_text()).collect::<Vec<_>>();
    assert_eq!(texts("a[@k='x']"), ["1"]);
    assert_eq!(texts("a[@k=\"x\"]"), ["1"]);
    assert_eq!(texts("a[@k=\"it's/]\"]"), ["2"]);
    assert_eq!(texts("a[@{u}k='x']"), ["4"]);
    assert_eq!(texts("*[@k='x']"), ["1", "5"]);
    assert_eq!(texts(".//a[@k='x']"), ["1"]);
    assert_eq!(r.find("b[@k='x']").map(|e| e.text()), Some("5"));
    for path in PATHS {
        assert!(understood(path), "{path}");
    }
}

#[test]
fn a_path_that_isn_t_understood_finds_nothing() {
    let doc = "<r><a k='x'><b/></a></r>";
    let mut budget = Budget::new(Limits::default());
    let Ok(t) = read(doc, &mut budget) else {
        panic!("not read")
    };
    let Some(r) = t.root() else { panic!("no root") };
    for path in [
        "a[1]",
        "a[b]",
        "a[@k]",
        "a[@k=x]",
        "a[@k='x\"]",
        "a[@k='x'",
        "a[@k='x']b",
        "a[@k='x'][@k='x']",
        "a[@='x']",
        "a]",
        "[@k='x']",
        ".[@k='x']",
        "a/b[last()]",
        "a[",
        "..",
        "{u",
    ] {
        assert!(!understood(path), "{path}");
        assert_eq!(r.find_all(path).count(), 0, "{path}");
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(2000))]

    #[test]
    fn any_bytes_no_panic(
        bytes in prop_oneof![
            prop::collection::vec(any::<u8>(), 0..300),
            prop::collection::vec(
                prop::sample::select(&[
                    "<", ">", "/", "a", ":", "=", "'", "\"", "&", ";", "#", "x", "!", "-", "[", "]", "?", " ", "\r",
                    "\n", "%", "(", ")", "|", "*", "<!DOCTYPE ", "<!ATTLIST ", "<!ELEMENT ", "<![CDATA[", "<?xml ",
                    "version", "encoding", "1.0", "xmlns", "é", "\0",
                ][..]),
                0..120,
            ).prop_map(|parts| parts.concat().into_bytes()),
        ],
        mark in prop::sample::select(&MARKS[..]),
    ) {
        let doc = [mark, &bytes].concat();
        for rules in [REFUSE, SUBSET] {
            let mut reader = Reader::new(&doc[..], rules);
            // every call takes some of the file or ends the reading
            let mut calls = 0;
            while let Ok(Some(_)) = reader.next() {
                calls += 1;
                prop_assert!(calls <= 2 * doc.len() + 2);
            }
        }
        let mut budget = Budget::new(Limits::default());
        if let Ok(t) = tree(&doc[..], SUBSET, Cost::CCDA, &mut budget, |_, _| false) {
            prop_assert!(t.root().is_some_and(|r| r.all_text().len() <= 4 * doc.len()));
        }
    }
}
