//! Made-up PDF files in which one large value is referred to from many places, one set for each key the reader looks
//! up and each operator of page content: each read costs the work of going through the value

#[path = "common/pdf_files.rs"]
mod pdf_files;

use std::sync::Arc;

use records::import::{Budget, Limits};
use records::read::pdf::image::{Reading, page_for_words};
use records::read::pdf::{Pdf, PdfError};

use pdf_files::*;

// naming them keeps the helpers other test programs use from being reported as unused
const _: fn() = || {
    let _ = (file, page, content, open, TREE, PAGE);
};

/// How many places share a value
const USERS: u32 = 20;
/// The object every place refers to, and the one its items refer to
const SHARED: u32 = 900;
const ITEM: u32 = 901;
const LONG: usize = MIB;
const MANY: usize = 100_000;

/// Enough to read the shared value once, and not once for every place that shares it
const WORK: u64 = 500_000;
const MEMORY: u64 = 64 * MIB as u64;

type Objects = Vec<(u32, Vec<u8>)>;

/// What the shared object is
const SHAPES: [&str; 8] = [
    "a long string",
    "a long name",
    "the longest name",
    "references to a long string",
    "a stream with a predictor",
    "a stream of clears",
    "a large dictionary",
    "itself",
];

fn shared(shape: usize) -> Objects {
    let long = |open: &str, close: &str, size: usize| {
        [open.as_bytes(), &b"x".repeat(size), close.as_bytes()].concat()
    };
    // a number to read, after all the spaces Python passes over
    let number = || format!("({}500)", " ".repeat(LONG)).into_bytes();
    let value = match shape {
        0 => number(),
        1 => long("/", "", LONG),
        2 => long("/", "", 4000),
        3 => {
            let list = format!("[{}]", format!("{ITEM} 0 R ").repeat(MANY));
            return vec![(SHARED, list.into_bytes()), (ITEM, number())];
        }
        4 => flate(
            "/DecodeParms << /Predictor 12 /Columns 249999 /Colors 16 >>",
            &packed(b"\x00", b" ", 0, b""),
        ),
        5 => {
            // nine bits a code, each the code that empties the table
            let clears = packed(b"", b"\x80\x40\x20\x10\x08\x04\x02\x01\x00", 64 * 1024, b"");
            stream("/Filter [/FlateDecode /LZWDecode]", &clears)
        }
        6 => {
            let entries: String = (0..MANY).map(|n| format!("/k{n} 0 ")).collect();
            format!("<< {entries}>>").into_bytes()
        }
        _ => format!("{SHARED} 0 R").into_bytes(),
    };
    vec![(SHARED, value)]
}

/// Objects at any numbers, then a cross-reference table over them all
fn numbered(mut objects: Objects, shared: Objects, trailer: &[(&str, &str)]) -> Vec<u8> {
    objects.extend(shared);
    objects.sort_by_key(|(n, _)| *n);
    let mut out = b"%PDF-1.7\n".to_vec();
    let top = objects.last().map_or(0, |(n, _)| *n) + 1;
    let mut rows = vec![String::from("0000000000 00000 f \n"); top as usize];
    for (n, body) in &objects {
        if let Some(row) = rows.get_mut(*n as usize) {
            *row = format!("{:010} 00000 n \n", out.len());
        }
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let at = out.len();
    out.extend(format!("xref\n0 {top}\n{}", rows.concat()).into_bytes());
    let size = top.to_string();
    let mut entries = vec![("Size", size.as_str()), ("Root", "1 0 R")];
    for (key, value) in trailer {
        entries.retain(|(k, _)| k != key);
        entries.push((key, value));
    }
    let entries: String = entries.iter().map(|(k, v)| format!("/{k} {v} ")).collect();
    out.extend(format!("trailer\n<< {entries}>>\nstartxref\n{at}\n%%EOF\n").into_bytes());
    out
}

fn refs(from: u32, count: u32) -> String {
    (from..from + count).map(|n| format!("{n} 0 R ")).collect()
}

/// A catalog, a tree of these pages and the pages, each a whole page dictionary's entries
fn pages(entries: &[String]) -> Objects {
    let count = entries.len() as u32;
    let mut objects: Objects = vec![
        (1, CATALOG.into()),
        (
            2,
            format!(
                "<< /Type /Pages /Kids [{}] /Count {count} >>",
                refs(3, count)
            )
            .into_bytes(),
        ),
    ];
    for (i, page) in entries.iter().enumerate() {
        objects.push((3 + i as u32, format!("<< {page} >>").into_bytes()));
    }
    objects
}

const PAGE_ENTRIES: &str = "/Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]";

fn one_page(contents: &str, resources: &str) -> Objects {
    pages(&[format!(
        "{PAGE_ENTRIES} /Contents {contents} /Resources << {resources} >>"
    )])
}

/// `dictionary` with `entry` written into it, in the place of any other of its key
fn with(dictionary: &[(&str, &str)], key: &str, value: &str) -> String {
    let mut out: String = dictionary
        .iter()
        .filter(|(k, _)| *k != key)
        .map(|(k, v)| format!("/{k} {v} "))
        .collect();
    out.push_str(&format!("/{key} {value}"));
    out
}

/// One page showing text in many fonts, each the dictionary of `entries`
fn fonts(entries: &str, more: Objects) -> Vec<u8> {
    let names: String = (0..USERS)
        .map(|n| format!("/F{n} {} 0 R ", 100 + n))
        .collect();
    let shown: String = (0..USERS)
        .map(|n| format!("/F{n} 12 Tf (ab) Tj "))
        .collect();
    let mut objects = one_page("50 0 R", &format!("/Font << {names}>>"));
    objects.push((50, stream("", format!("BT 72 700 Td {shown}ET").as_bytes())));
    for n in 0..USERS {
        objects.push((100 + n, format!("<< {entries} >>").into_bytes()));
    }
    numbered(objects, more, &[])
}

const REF: &str = "900 0 R";

/// A font of some subtype with `key` referring to the shared object
fn font(subtype: &str, others: &[(&str, &str)], key: &str, mut shared: Objects) -> Vec<u8> {
    let mut entries = vec![
        ("Type", "/Font"),
        ("Subtype", subtype),
        ("BaseFont", "/Made"),
    ];
    entries.extend_from_slice(others);
    shared.push((70, stream("", b"")));
    fonts(&with(&entries, key, REF), shared)
}

const WIDTHS: (&str, &str) = ("Widths", "[500 500]");
const FIRST: (&str, &str) = ("FirstChar", "97");
const PROCS: (&str, &str) = ("CharProcs", "<< /a 70 0 R /b 70 0 R >>");
const SCALE: (&str, &str) = ("FontMatrix", "[0.001 0 0 0.001 0 0]");

/// Fonts whose `/FontDescriptor` has `key` referring to the shared object
fn descriptor(key: &str, shared: Objects) -> Vec<u8> {
    let entries = format!(
        "/Type /Font /Subtype /TrueType /BaseFont /Made /FontDescriptor << {} >>",
        with(&[("Type", "/FontDescriptor"), ("Flags", "32")], key, REF)
    );
    fonts(&entries, shared)
}

/// Fonts over a font of character codes, `entries` written into that one
fn descendant(entries: &str, shared: Objects) -> Vec<u8> {
    let entries = format!(
        "/Type /Font /Subtype /Type0 /BaseFont /Made /Encoding /Identity-H /DescendantFonts [<< {entries} >>]"
    );
    fonts(&entries, shared)
}

/// Pages that each have `key` referring to the shared object
fn page_key(key: &str, shared: Objects) -> Vec<u8> {
    let entries: Vec<String> = (0..USERS)
        .map(|_| {
            let page = [
                ("Type", "/Page"),
                ("Parent", "2 0 R"),
                ("MediaBox", "[0 0 612 792]"),
                ("Contents", "50 0 R"),
                ("Resources", "<< /Font << /F1 60 0 R >> >>"),
            ];
            with(&page, key, REF)
        })
        .collect();
    let mut objects = pages(&entries);
    objects.push((50, stream("", HELLO)));
    objects.push((60, FONT.into()));
    numbered(objects, shared, &[])
}

/// A page of many content streams, each with these entries and this data
fn parts(entries: &str, data: &[u8], shared: Objects) -> Vec<u8> {
    let mut objects = one_page(&format!("[{}]", refs(200, USERS)), "/Font << /F1 60 0 R >>");
    for n in 0..USERS {
        let body = [
            format!("<< {entries} >>\nstream\n").into_bytes(),
            data.to_vec(),
            b"\nendstream".to_vec(),
        ];
        objects.push((200 + n, body.concat()));
    }
    objects.push((60, FONT.into()));
    numbered(objects, shared, &[])
}

fn part_key(key: &str, shared: Objects) -> Vec<u8> {
    let length = format!("{}", HELLO.len());
    parts(&with(&[("Length", &length)], key, REF), HELLO, shared)
}

/// The same with the data packed, and `key` of the packing's settings referring to the shared object
fn setting(key: &str, shared: Objects) -> Vec<u8> {
    let data = packed(b"", HELLO, HELLO.len(), b"");
    let parms = with(&[("Predictor", "12"), ("Columns", "4")], key, REF);
    parts(
        &format!(
            "/Length {} /Filter /FlateDecode /DecodeParms << {parms} >>",
            data.len()
        ),
        &data,
        shared,
    )
}

/// The content as a fax, with `key` of its settings referring to the shared object
fn fax(key: &str, shared: Objects) -> Vec<u8> {
    let entries = format!(
        "/Length {} /Filter /CCITTFaxDecode /DecodeParms << /{key} {REF} >>",
        HELLO.len()
    );
    parts(&entries, HELLO, shared)
}

/// A page drawing many forms, each with these entries
fn forms(key: &str, shared: Objects) -> Vec<u8> {
    let names: String = (0..USERS)
        .map(|n| format!("/X{n} {} 0 R ", 300 + n))
        .collect();
    let drawn: String = (0..USERS).map(|n| format!("/X{n} Do ")).collect();
    let mut objects = one_page(
        "50 0 R",
        &format!("/Font << /F1 60 0 R >> /XObject << {names}>>"),
    );
    objects.push((50, stream("", drawn.as_bytes())));
    for n in 0..USERS {
        let entries = with(&[("Type", "/XObject"), ("Subtype", "/Form")], key, REF);
        objects.push((300 + n, stream(&entries, HELLO)));
    }
    objects.push((60, FONT.into()));
    numbered(objects, shared, &[])
}

/// A file whose fonts are said by a cross-reference stream to be in object streams, each with `key` referring to the
/// shared object; or whose cross-reference stream has it
fn object_streams(key: &str, of_table: bool, shared: Objects) -> Vec<u8> {
    let names: String = (0..USERS)
        .map(|n| format!("/F{n} {} 0 R ", 100 + n))
        .collect();
    let shown: String = (0..USERS)
        .map(|n| format!("/F{n} 12 Tf (ab) Tj "))
        .collect();
    let mut objects = one_page("50 0 R", &format!("/Font << {names}>>"));
    objects.push((50, stream("", format!("BT 72 700 Td {shown}ET").as_bytes())));
    for n in 0..USERS {
        let head = format!("{} 0 ", 100 + n);
        let mut data = head.clone().into_bytes();
        data.extend_from_slice(FONT.as_bytes());
        let first = head.len().to_string();
        let entries = [("Type", "/ObjStm"), ("N", "1"), ("First", &first)];
        let entries = if of_table {
            with(&entries, "Type", "/ObjStm")
        } else {
            with(&entries, key, REF)
        };
        objects.push((400 + n, stream(&entries, &data)));
    }
    objects.extend(shared);
    let mut out = b"%PDF-1.7\n".to_vec();
    let size = ITEM + 2;
    let mut rows = vec![(0u8, 0u32); size as usize];
    for n in 0..USERS {
        if let Some(row) = rows.get_mut((100 + n) as usize) {
            *row = (2, 400 + n);
        }
    }
    for (n, body) in &objects {
        if let Some(row) = rows.get_mut(*n as usize) {
            *row = (1, out.len() as u32);
        }
        out.extend(format!("{n} 0 obj\n").into_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let table = size - 1;
    let at = out.len();
    if let Some(row) = rows.get_mut(table as usize) {
        *row = (1, at as u32);
    }
    let data: Vec<u8> = rows
        .iter()
        .flat_map(|(kind, first)| {
            let mut row = vec![*kind];
            row.extend(first.to_be_bytes());
            row.push(0);
            row
        })
        .collect();
    let index = format!("[0 {size}]");
    let size = size.to_string();
    let entries = [
        ("Type", "/XRef"),
        ("Size", size.as_str()),
        ("W", "[1 4 1]"),
        ("Index", index.as_str()),
        ("Root", "1 0 R"),
    ];
    let entries = if of_table {
        with(&entries, key, REF)
    } else {
        with(&entries, "Type", "/XRef")
    };
    out.extend(format!("{table} 0 obj\n").into_bytes());
    out.extend(stream(&entries, &data));
    out.extend(format!("\nendobj\nstartxref\n{at}\n%%EOF\n").into_bytes());
    out
}

/// A file with `key` of its trailer referring to the shared object
fn trailer(key: &str, shared: Objects) -> Vec<u8> {
    let mut objects = one_page("50 0 R", "/Font << /F1 60 0 R >>");
    objects.push((50, stream("", HELLO)));
    objects.push((60, FONT.into()));
    numbered(objects, shared, &[(key, REF)])
}

/// A file said to be encrypted, `key` of its encryption dictionary referring to the shared object
fn crypt(key: &str, shared: Objects) -> Vec<u8> {
    let half = format!("<{}>", "11".repeat(32));
    let long = format!("<{}>", "11".repeat(48));
    let revision = if matches!(key, "OE" | "UE") { "6" } else { "4" };
    let version = if revision == "6" { "5" } else { "4" };
    let (password, method) = if revision == "6" {
        (long.as_str(), "<< /StdCF << /CFM /AESV3 >> >>")
    } else {
        (half.as_str(), "<< /StdCF << /CFM /V2 >> >>")
    };
    let entries = [
        ("Filter", "/Standard"),
        ("V", version),
        ("R", revision),
        ("Length", "128"),
        ("P", "-4"),
        ("O", password),
        ("U", password),
        ("OE", half.as_str()),
        ("UE", half.as_str()),
        ("CF", method),
        ("StmF", "/StdCF"),
        ("StrF", "/StdCF"),
    ];
    let entries = if key == "CFM" {
        with(&entries, "CF", &format!("<< /StdCF << /CFM {REF} >> >>"))
    } else {
        with(&entries, key, REF)
    };
    let mut objects = one_page("50 0 R", "/Font << /F1 60 0 R >>");
    objects.push((50, stream("", HELLO)));
    objects.push((60, FONT.into()));
    objects.push((61, format!("<< {entries} >>").into_bytes()));
    let id = "<00112233445566778899aabbccddeeff>";
    let ids = format!("[{id} {id}]");
    numbered(objects, shared, &[("Encrypt", "61 0 R"), ("ID", &ids)])
}

/// A page's content read by many pages: `operands` then `operator`
fn operated(operator: &str, operands: &[u8]) -> Vec<u8> {
    let data = [
        b"BT /F1 12 Tf 72 700 Td ".as_slice(),
        operands,
        b" ",
        operator.as_bytes(),
        b" ET",
    ]
    .concat();
    let page = format!("{PAGE_ENTRIES} /Contents 50 0 R /Resources << /Font << /F1 60 0 R >> >>");
    let mut objects = pages(&vec![page; USERS as usize]);
    objects.push((50, flate("", &packed(&data, b" ", 0, b""))));
    objects.push((60, FONT.into()));
    numbered(objects, Vec::new(), &[])
}

const OPERAND_SHAPES: [&str; 5] = [
    "a long string",
    "a long name",
    "the longest name",
    "many strings",
    "a large dictionary",
];

fn operand(shape: usize) -> Vec<u8> {
    match shape {
        3 => format!("[{}]", "(ab) ".repeat(MANY)).into_bytes(),
        4 => shared(6).pop().map(|(_, v)| v).unwrap_or_default(),
        _ => shared(shape).pop().map(|(_, v)| v).unwrap_or_default(),
    }
}

/// An outcome as a letter: `o` text, `d` damaged, `t` too much, `p` a password, `n` not a PDF
fn letter<T>(read: &Result<T, PdfError>) -> char {
    match read {
        Ok(_) => 'o',
        Err(PdfError::Damaged) => 'd',
        Err(PdfError::TooMuch) => 't',
        Err(PdfError::Password) => 'p',
        Err(PdfError::NotPdf) => 'n',
    }
}

/// Every page in layout mode and then in plain, each mode's first refusal or `o`
fn read(data: Vec<u8>, limits: Limits) -> String {
    let mut budget = Budget::new(limits);
    let mut out = String::new();
    for plain in [false, true] {
        let mut answer = match Pdf::open(&Held(Arc::new(data.clone())), &limits.pdf, &mut budget) {
            Ok(mut pdf) => {
                let mut answer = 'o';
                for page in 0..pdf.pages() {
                    let text = if plain {
                        pdf.plain_text(page, &mut budget)
                    } else {
                        pdf.layout_text(page, &mut budget)
                    };
                    if text.is_err() {
                        answer = letter(&text);
                        break;
                    }
                }
                pdf.close(&mut budget);
                answer
            }
            Err(e) => letter::<()>(&Err(e)),
        };
        out.push(std::mem::take(&mut answer));
        budget.next_file();
    }
    out
}

/// A key and the file that has many places share its value
type Site = (&'static str, Box<dyn Fn(Objects) -> Vec<u8>>);

fn sites() -> Vec<Site> {
    let mut sites: Vec<Site> = Vec::new();
    let mut site =
        |key: &'static str, build: Box<dyn Fn(Objects) -> Vec<u8>>| sites.push((key, build));
    for key in [
        "Subtype",
        "BaseFont",
        "Encoding",
        "ToUnicode",
        "FontDescriptor",
        "DescendantFonts",
        "FontBBox",
    ] {
        site(key, Box::new(move |s| font("/Type1", &[], key, s)));
    }
    for key in ["Widths", "FirstChar"] {
        site(
            key,
            Box::new(move |s| font("/Type1", &[FIRST, WIDTHS], key, s)),
        );
    }
    for key in ["CharProcs", "FontMatrix"] {
        site(
            key,
            Box::new(move |s| font("/Type3", &[FIRST, WIDTHS, PROCS, SCALE], key, s)),
        );
    }
    site(
        "Widths item",
        Box::new(|s| {
            let entries = format!(
                "/Type /Font /Subtype /Type1 /BaseFont /Made /FirstChar 0 /Widths [{}]",
                format!("{REF} ").repeat(256)
            );
            fonts(&entries, s)
        }),
    );
    for key in [
        "Flags",
        "FontFile",
        "FontFile2",
        "FontFile3",
        "MissingWidth",
    ] {
        site(key, Box::new(move |s| descriptor(key, s)));
    }
    for key in ["W", "DW"] {
        let entries = format!("/Subtype /CIDFontType2 /{key} {REF}");
        site(key, Box::new(move |s| descendant(&entries, s)));
    }
    for (name, list) in [
        ("W list", "97 R"),
        ("W range", "R R 500"),
        ("W width", "97 [R]"),
    ] {
        let list = format!("{list} ").replace('R', REF).repeat(64);
        let entries = format!("/Subtype /CIDFontType2 /W [{list}]");
        site(name, Box::new(move |s| descendant(&entries, s)));
    }
    site(
        "BaseEncoding",
        Box::new(|s| {
            fonts(
                &format!(
                    "/Type /Font /Subtype /Type1 /BaseFont /Made /Encoding << /BaseEncoding {REF} /Differences [97 /a] >>"
                ),
                s,
            )
        }),
    );
    site(
        "Differences",
        Box::new(|s| {
            fonts(
                &format!(
                    "/Type /Font /Subtype /Type1 /BaseFont /Made /Encoding << /Differences {REF} >>"
                ),
                s,
            )
        }),
    );
    site(
        "Differences item",
        Box::new(|s| {
            let items = format!("{REF} ").repeat(256);
            fonts(
                &format!(
                    "/Type /Font /Subtype /Type1 /BaseFont /Made /Encoding << /Differences [0 {items}] >>"
                ),
                s,
            )
        }),
    );
    site(
        "Differences of codes not shown",
        Box::new(|s| {
            let items = format!("{REF} ").repeat(157);
            let entries = format!(
                "/Type /Font /Subtype /Type1 /BaseFont /Made /Encoding << /Differences [99 {items}] >>"
            );
            fonts(&entries, s)
        }),
    );
    for key in [
        "Type",
        "Parent",
        "MediaBox",
        "CropBox",
        "Rotate",
        "Resources",
        "Contents",
    ] {
        site(key, Box::new(move |s| page_key(key, s)));
    }
    site(
        "Font",
        Box::new(|s| {
            let entries: Vec<String> = (0..USERS)
                .map(|_| format!("{PAGE_ENTRIES} /Contents 50 0 R /Resources << /Font {REF} >>"))
                .collect();
            let mut objects = pages(&entries);
            objects.push((50, stream("", HELLO)));
            numbered(objects, s, &[])
        }),
    );
    site(
        "XObject",
        Box::new(|s| {
            let page = format!("{PAGE_ENTRIES} /Contents 50 0 R /Resources << /XObject {REF} >>");
            let mut objects = pages(&vec![page; USERS as usize]);
            objects.push((50, stream("", b"/k1 Do")));
            numbered(objects, s, &[])
        }),
    );
    site(
        "Kids",
        Box::new(|s| {
            let mut objects: Objects = vec![
                (1, CATALOG.into()),
                (
                    2,
                    format!("<< /Type /Pages /Kids [{}] >>", refs(3, USERS)).into_bytes(),
                ),
            ];
            for n in 0..USERS {
                let node = format!("<< /Type /Pages /Parent 2 0 R /Kids {REF} >>");
                objects.push((3 + n, node.into_bytes()));
            }
            numbered(objects, s, &[])
        }),
    );
    for key in ["Filter", "DecodeParms", "Length", "Name"] {
        site(key, Box::new(move |s| part_key(key, s)));
    }
    site(
        "Filter item",
        Box::new(|s| {
            let filters = format!("{REF} ").repeat(16);
            let entries = format!("/Length {} /Filter [{filters}]", HELLO.len());
            parts(&entries, HELLO, s)
        }),
    );
    for key in ["Predictor", "Columns", "Colors", "BitsPerComponent"] {
        site(key, Box::new(move |s| setting(key, s)));
    }
    for key in ["K", "BlackIs1"] {
        site(key, Box::new(move |s| fax(key, s)));
    }
    site(
        "Height",
        Box::new(|s| {
            let length = format!("/Length {}", HELLO.len());
            let entries = format!("{length} /Filter /CCITTFaxDecode /Height {REF}");
            parts(&entries, HELLO, s)
        }),
    );
    site("Subtype of a form", Box::new(|s| forms("Subtype", s)));
    site("Resources of a form", Box::new(|s| forms("Resources", s)));
    for (label, key) in [
        ("N", "N"),
        ("First", "First"),
        ("Type of an object stream", "Type"),
    ] {
        site(label, Box::new(move |s| object_streams(key, false, s)));
    }
    for (label, key) in [
        ("W of a table", "W"),
        ("Size of a table", "Size"),
        ("Index", "Index"),
        ("XRefStm", "XRefStm"),
        ("Prev", "Prev"),
    ] {
        site(label, Box::new(move |s| object_streams(key, true, s)));
    }
    for (label, key) in [
        ("Root", "Root"),
        ("Info", "Info"),
        ("ID", "ID"),
        ("Encrypt", "Encrypt"),
        ("Size of a trailer", "Size"),
    ] {
        site(label, Box::new(move |s| trailer(key, s)));
    }
    for key in [
        "Filter of encryption",
        "SubFilter",
        "V",
        "R",
        "P",
        "O",
        "U",
        "OE",
        "UE",
        "Length of encryption",
        "CF",
        "CFM",
        "StmF",
        "StrF",
        "EncryptMetadata",
    ] {
        // the first word is the key
        let name = key.split_once(' ').map_or(key, |(name, _)| name);
        site(key, Box::new(move |s| crypt(name, s)));
    }
    sites
}

/// An operator, and what it is given besides its operands
const OPERATORS: [&str; 32] = [
    "Tc",
    "Tz",
    "Tw",
    "TL",
    "Ts",
    "cm",
    "BT",
    "Tj",
    "TJ",
    "'",
    "\"",
    "Td",
    "Tm",
    "TD",
    "T*",
    "Tf",
    "q",
    "Q",
    "ET",
    "Do",
    "BI",
    "ID",
    "EI",
    "MC",
    ">",
    "~>",
    "BI /W",
    "BI /H",
    "BI /BPC",
    "BI /CS",
    "BI /F",
    "BI /Filter",
];

fn operator(name: &str, shape: usize) -> Vec<u8> {
    let value = operand(shape);
    match name.strip_prefix("BI /") {
        // a setting of an image written into the content
        Some(key) => {
            let image = [
                format!("BI /W 1 /H 1 /BPC 8 /{key} ").into_bytes(),
                value,
                // operators after it, so that its end is not judged by the end of the content
                b" ID x EI q Q q Q".to_vec(),
            ]
            .concat();
            operated("Q", &image)
        }
        None => operated(name, &value),
    }
}

/// Many pages that each have a picture, with `key` of each page or of each picture as `value`
fn pictures(of_page: bool, key: &str, value: &str, shared: Objects) -> Vec<u8> {
    let entries: Vec<String> = (0..USERS)
        .map(|n| {
            let resources = format!("<< /XObject << /A {} 0 R >> >>", 200 + n);
            let page = [
                ("Type", "/Page"),
                ("Parent", "2 0 R"),
                ("MediaBox", "[0 0 612 792]"),
                ("Resources", resources.as_str()),
            ];
            if of_page {
                with(&page, key, value)
            } else {
                with(&page, "Type", "/Page")
            }
        })
        .collect();
    let mut objects = pages(&entries);
    let image = [
        ("Subtype", "/Image"),
        ("Width", "2"),
        ("Height", "2"),
        ("BitsPerComponent", "8"),
        ("ColorSpace", "/DeviceGray"),
    ];
    let image = if of_page {
        with(&image, "Subtype", "/Image")
    } else {
        with(&image, key, value)
    };
    for n in 0..USERS {
        objects.push((200 + n, stream(&image, b"abcd")));
    }
    numbered(objects, shared, &[])
}

/// The keys a picture is looked up by, and its values that hold others
fn picture_sites() -> Vec<Site> {
    let item = "[900 0 R]";
    [
        ("Resources of a picture's page", true, "Resources", REF),
        (
            "XObject of a picture's page",
            true,
            "Resources",
            "<< /XObject 900 0 R >>",
        ),
        ("MediaBox of a picture's page", true, "MediaBox", REF),
        ("MediaBox item", true, "MediaBox", "[0 0 900 0 R 792]"),
        ("Rotate of a picture's page", true, "Rotate", REF),
        ("Subtype of a picture", false, "Subtype", REF),
        ("Width", false, "Width", REF),
        ("Height of a picture", false, "Height", REF),
        ("Filter of a picture", false, "Filter", REF),
        ("Filter item of a picture", false, "Filter", item),
        ("ImageMask", false, "ImageMask", REF),
        (
            "BitsPerComponent of a picture",
            false,
            "BitsPerComponent",
            REF,
        ),
        ("Decode", false, "Decode", REF),
        ("Decode item", false, "Decode", item),
        ("ColorSpace", false, "ColorSpace", REF),
        ("ColorSpace kind", false, "ColorSpace", item),
        (
            "N of a profile",
            false,
            "ColorSpace",
            "[/ICCBased << /N 900 0 R >>]",
        ),
        (
            "ColorSpace top",
            false,
            "ColorSpace",
            "[/Indexed /DeviceGray 900 0 R (ab)]",
        ),
        (
            "ColorSpace table",
            false,
            "ColorSpace",
            "[/Indexed /DeviceGray 1 900 0 R]",
        ),
    ]
    .into_iter()
    .map(|(label, of_page, key, value)| {
        let build: Box<dyn Fn(Objects) -> Vec<u8>> =
            Box::new(move |s| pictures(of_page, key, value, s));
        (label, build)
    })
    .collect()
}

/// Every page's picture in plain reading and then in layout, each reading's first refusal or `o`
fn looked(data: Vec<u8>, limits: Limits) -> String {
    let mut budget = Budget::new(limits);
    let mut out = String::new();
    for reading in [Reading::Plain, Reading::Layout] {
        let mut answer = 'o';
        match Pdf::open(&Held(Arc::new(data.clone())), &limits.pdf, &mut budget) {
            Ok(mut pdf) => {
                for page in 0..pdf.pages() {
                    let got = page_for_words(&mut pdf, page, reading, &mut budget);
                    if got.is_err() {
                        answer = letter(&got);
                        break;
                    }
                }
                pdf.close(&mut budget);
            }
            Err(e) => answer = letter::<()>(&Err(e)),
        }
        out.push(answer);
        budget.next_file();
    }
    out
}

#[test]
fn a_value_shared_by_many_pictures_costs_its_length_at_each() {
    let limits = Limits {
        cells: WORK,
        held_bytes: MEMORY,
        ..Limits::default()
    };
    let mut found = String::from("\n");
    for (key, build) in picture_sites() {
        let answers: Vec<String> = (0..SHAPES.len())
            .map(|shape| looked(build(shared(shape)), limits))
            .collect();
        found.push_str(&format!("{key}: {}\n", answers.join(" ")));
    }
    assert_eq!(found, PICTURES);
}

const PICTURES: &str = r#"
Resources of a picture's page: tt tt oo oo oo oo oo oo
XObject of a picture's page: tt tt oo oo oo oo tt oo
MediaBox of a picture's page: oo tt oo oo oo oo oo oo
MediaBox item: oo tt oo oo oo oo oo oo
Rotate of a picture's page: tt tt oo oo oo oo oo oo
Subtype of a picture: tt tt oo oo oo oo oo oo
Width: tt tt oo oo oo oo oo oo
Height of a picture: tt tt oo oo oo oo oo oo
Filter of a picture: tt tt oo tt oo oo oo oo
Filter item of a picture: tt tt oo oo oo oo oo oo
ImageMask: tt tt oo oo oo oo oo oo
BitsPerComponent of a picture: tt tt oo oo oo oo oo oo
Decode: tt tt oo tt oo oo oo oo
Decode item: tt tt oo oo oo oo oo oo
ColorSpace: tt tt oo tt oo oo oo oo
ColorSpace kind: tt tt oo oo oo oo oo oo
N of a profile: tt tt oo oo oo oo oo oo
ColorSpace top: tt tt oo oo oo oo oo oo
ColorSpace table: tt tt oo tt oo oo oo oo
"#;

#[test]
fn a_value_shared_by_many_places_costs_its_length_at_each() {
    let limits = Limits {
        cells: WORK,
        held_bytes: MEMORY,
        ..Limits::default()
    };
    let mut found = String::from("\n");
    for (key, build) in sites() {
        let answers: Vec<String> = (0..SHAPES.len())
            .map(|shape| read(build(shared(shape)), limits))
            .collect();
        found.push_str(&format!("{key}: {}\n", answers.join(" ")));
    }
    for name in OPERATORS {
        let answers: Vec<String> = (0..OPERAND_SHAPES.len())
            .map(|shape| read(operator(name, shape), limits))
            .collect();
        found.push_str(&format!("{name} operator: {}\n", answers.join(" ")));
    }
    assert_eq!(found, EXPECTED);
}

/// Names written in the reader's source that no dictionary is asked for: what some key may say
const VALUES: [&str; 51] = [
    "Standard",
    "Identity",
    "V2",
    "AESV2",
    "AESV3",
    "WinAnsiEncoding",
    "Type0",
    "Type1",
    "MMType1",
    "TrueType",
    "Type3",
    "I",
    "G",
    "Indexed",
    "DeviceGray",
    "Image",
    "FlateDecode",
    "LZWDecode",
    "ASCII85Decode",
    "ASCIIHexDecode",
    "RunLengthDecode",
    "DCTDecode",
    "DCT",
    "CCF",
    "JBIG2Decode",
    "DeviceRGB",
    "RGB",
    "ICCBased",
    "CalGray",
    "CalRGB",
    "CCITTFaxDecode",
    "JPXDecode",
    "Crypt",
    "StandardEncoding",
    "uni",
    "u",
    "UniCNS-UTF16",
    "UniGB-UTF16",
    "UniJIS-UTF16",
    "GB-EUC",
    "GBpc-EUC",
    "GBK-EUC",
    "GBK2K",
    "ETen-B5",
    "ETenms-B5",
    "90ms-RKSJ",
    "XRef",
    "ObjStm",
    "Catalog",
    "Pages",
    "Page",
];

/// Byte strings in the source that are no operators
const NOT_OPERATORS: [&str; 2] = ["/", "\\x80"];

/// Each quoted text of `source` that starts with `open`, as it is written
fn quoted<'a>(source: &'a str, open: &'a str) -> impl Iterator<Item = &'a str> {
    source.split(open).skip(1).filter_map(|rest| {
        let mut escaped = false;
        let end = rest.find(|c| {
            let ends = c == '"' && !escaped;
            escaped = c == '\\' && !escaped;
            ends
        })?;
        rest.get(..end)
    })
}

#[test]
fn every_key_and_operator_of_the_source_is_in_the_set() {
    let folder = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/read/pdf");
    let keys: Vec<&str> = sites()
        .iter()
        .chain(&picture_sites())
        .filter_map(|(key, _)| key.split(' ').next())
        .chain(OPERATORS.iter().filter_map(|o| o.strip_prefix("BI /")))
        .collect();
    let mut missing = Vec::new();
    let listed = std::fs::read_dir(&folder).and_then(|d| d.collect::<Result<Vec<_>, _>>());
    assert!(listed.is_ok(), "the reader's source is there");
    let mut files = 0;
    for entry in listed.into_iter().flatten() {
        files += 1;
        let file = entry.file_name().to_string_lossy().into_owned();
        // the glyphs' names, which are looked up as text
        if file == "tables.rs" {
            continue;
        }
        let source = match std::fs::read_to_string(entry.path()) {
            Ok(source) => source,
            Err(e) => {
                missing.push(format!("{file}: {e}"));
                continue;
            }
        };
        for name in quoted(&source, "\"/") {
            if !name.is_empty() && !keys.contains(&name) && !VALUES.contains(&name) {
                missing.push(format!("{file}: /{name}"));
            }
        }
        if matches!(file.as_str(), "content.rs" | "layout.rs" | "plain.rs") {
            for written in quoted(&source, "b\"") {
                let name = written.replace("\\\"", "\"");
                if !OPERATORS.contains(&name.as_str()) && !NOT_OPERATORS.contains(&written) {
                    missing.push(format!("{file}: operator {name}"));
                }
            }
        }
    }
    assert!(files > 10, "the reader's source is there");
    assert_eq!(missing, Vec::<String>::new());
}

const EXPECTED: &str = r#"
Subtype: oo oo oo oo oo oo oo oo
BaseFont: oo tt oo oo oo oo oo oo
Encoding: oo tt oo oo oo oo oo oo
ToUnicode: oo tt oo oo tt tt oo oo
FontDescriptor: do tt do do oo oo oo do
DescendantFonts: oo oo oo oo oo oo oo oo
FontBBox: oo oo oo oo oo oo oo oo
Widths: oo tt oo tt oo oo oo oo
FirstChar: oo oo oo oo oo oo oo oo
CharProcs: oo tt oo tt oo oo tt do
FontMatrix: oo tt oo oo oo oo oo oo
Widths item: do tt do do do do do do
Flags: do tt do do do do do do
FontFile: oo tt oo oo oo oo oo oo
FontFile2: oo tt oo oo oo oo oo oo
FontFile3: oo tt oo oo oo oo oo oo
MissingWidth: oo oo oo oo oo oo oo oo
W: do tt do tt oo oo oo do
DW: oo oo oo oo oo oo oo oo
W list: tt tt do tt oo oo oo oo
W range: tt tt do tt oo oo oo oo
W width: do tt do do do do do do
BaseEncoding: oo tt oo oo oo oo oo oo
Differences: oo tt oo tt oo oo oo oo
Differences item: tt tt tt oo oo oo oo oo
Differences of codes not shown: tt tt tt oo oo oo oo oo
Type: oo tt oo oo oo oo oo oo
Parent: oo to oo oo oo oo oo oo
MediaBox: oo oo oo oo oo oo oo oo
CropBox: oo oo oo oo oo oo oo oo
Rotate: oo oo oo oo oo oo oo oo
Resources: oo tt oo oo oo oo oo oo
Contents: oo tt oo tt tt tt oo oo
Font: oo tt oo oo oo oo tt oo
XObject: oo ot oo oo oo oo oo oo
Kids: dd tt dd tt dd dd dd dd
Filter: dd tt dd tt dd dd dd dd
DecodeParms: oo tt oo oo oo oo oo oo
Length: oo tt oo oo oo oo oo oo
Name: oo oo oo oo oo oo oo oo
Filter item: dd tt dd dd dd dd dd dd
Predictor: dd tt dd dd dd dd dd dd
Columns: dd tt dd dd dd dd dd dd
Colors: dd tt dd dd dd dd dd dd
BitsPerComponent: dd tt dd dd dd dd dd dd
K: dd tt dd dd dd dd dd dd
BlackIs1: dd tt dd dd dd dd dd dd
Height: dd tt dd dd dd dd dd dd
Subtype of a form: oo ot oo oo oo oo oo oo
Resources of a form: oo ot oo oo oo oo oo oo
N: dd dd dd dd dd dd dd dd
First: dd dd dd dd dd dd dd dd
Type of an object stream: oo oo oo oo oo oo oo oo
W of a table: dd dd dd dd dd dd dd dd
Size of a table: oo oo oo oo oo oo oo oo
Index: dd dd dd dd dd dd dd dd
XRefStm: oo oo oo oo oo oo oo oo
Prev: dd dd dd dd dd dd dd dd
Root: oo tt oo oo oo oo oo oo
Info: oo oo oo oo oo oo oo oo
ID: oo oo oo oo oo oo oo oo
Encrypt: dd tt dd dd dd dd dd dd
Size of a trailer: oo oo oo oo oo oo oo oo
Filter of encryption: dd tt dd dd dd dd dd dd
SubFilter: dd dd dd dd dd dd dd dd
V: dd tt dd dd dd dd dd dd
R: dd tt dd dd dd dd dd dd
P: dd tt dd dd dd dd dd dd
O: pp tt dd dd dd dd dd dd
U: pp tt dd dd dd dd dd dd
OE: pp tt pp pp pp pp pp pp
UE: pp tt pp pp pp pp pp pp
Length of encryption: pp tt pp pp pp pp pp pp
CF: dd tt dd dd dd dd dd dd
CFM: dd tt dd dd dd dd dd dd
StmF: pp pp pp pp pp pp pp pp
StrF: pp pp pp pp pp pp pp pp
EncryptMetadata: pp tt pp pp pp pp pp pp
Tc operator: tt tt oo tt tt
Tz operator: tt tt oo tt tt
Tw operator: tt tt oo tt tt
TL operator: tt tt oo tt tt
Ts operator: tt tt oo tt tt
cm operator: tt tt oo tt tt
BT operator: tt tt oo tt tt
Tj operator: tt tt oo tt tt
TJ operator: tt tt oo tt tt
' operator: tt tt oo tt tt
" operator: tt tt oo tt tt
Td operator: tt tt oo tt tt
Tm operator: tt tt oo tt tt
TD operator: tt tt oo tt tt
T* operator: tt tt oo tt tt
Tf operator: tt tt oo dt tt
q operator: tt tt oo tt tt
Q operator: tt tt oo tt tt
ET operator: tt tt oo tt tt
Do operator: tt tt oo tt tt
BI operator: dt tt do dt tt
ID operator: tt tt oo tt tt
EI operator: tt tt oo tt tt
MC operator: tt tt oo tt tt
> operator: dt tt do dt tt
~> operator: dt tt do dt tt
BI /W operator: tt tt oo tt tt
BI /H operator: tt tt oo tt tt
BI /BPC operator: tt tt oo tt tt
BI /CS operator: tt tt oo tt tt
BI /F operator: tt tt oo tt tt
BI /Filter operator: tt tt oo tt tt
"#;
