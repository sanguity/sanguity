//! PDF: a port of `server/pdfdoc.py`. Pages of text, lines and shapes in the two Helvetica fonts, which every reader
//! has, and one file of photos, a page each. Coordinates are points from the bottom left corner of the page.

use crate::error::Refusal;
use crate::{Limit, LogicError};
use flate2::Compression;
use flate2::write::ZlibEncoder;
use indexmap::IndexSet;
use pycompat::codec::cp1252_replace;
use pycompat::json::{Int, Key, Value};
use pycompat::number::{format_fixed, format_g};
use pycompat::text::{Major, join_words, major, nfkd};
use std::collections::HashSet;
use std::io::Write;

/// US Letter, in points
pub const WIDTH: f64 = 612.0;
pub const HEIGHT: f64 = 792.0;
/// The most pages of one file
pub const MAX_PAGES: usize = 2_000;
/// The longest one text or the title may be, in bytes
pub const MAX_TEXT: usize = 1 << 20;
/// The most drawing of one file, all its pages together, in bytes
pub const MAX_DRAWING: usize = 64 << 20;
/// A photo's pixels to the page's size: this many to the inch
pub const DPI: u32 = 150;
/// A page's side in pixels: PDF 1.4 allows at most 14400 points
pub const MAX_SIDE: u16 = 30_000;
/// The most lines `said` names
pub const SAID_MOST: usize = 20;

/// Advance widths, per 1000 units of the font's size, of Helvetica's characters from the space to `~`
const REGULAR: [u16; 95] = [
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667,
    611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667,
    667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500,
    222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
];
/// Helvetica-Bold's
const BOLD: [u16; 95] = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667,
    611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667,
    667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556,
    278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
];
/// Those of a few characters past ASCII, regular and bold
const EXTRA: [(char, u16, u16); 17] = [
    ('\u{2013}', 556, 556),
    ('\u{2014}', 1000, 1000),
    ('\u{2018}', 222, 278),
    ('\u{2019}', 222, 278),
    ('\u{201c}', 333, 500),
    ('\u{201d}', 333, 500),
    ('\u{2022}', 350, 350),
    ('\u{b7}', 278, 278),
    ('\u{b0}', 400, 400),
    ('\u{b1}', 584, 584),
    ('\u{b5}', 556, 611),
    ('\u{2026}', 1000, 1000),
    ('\u{d7}', 584, 584),
    ('\u{b9}', 333, 333),
    ('\u{b2}', 333, 333),
    ('\u{b3}', 333, 333),
    ('\u{a0}', 278, 278),
];
/// Characters Windows-1252 lacks, said in ones it has
const PLAIN: [(char, &str); 15] = [
    ('\u{2264}', "<="),
    ('\u{2265}', ">="),
    ('\u{25b2}', "^"),
    ('\u{25bc}', "v"),
    ('\u{2192}', "->"),
    ('\u{2190}', "<-"),
    ('\u{2212}', "-"),
    ('\u{2010}', "-"),
    ('\u{2011}', "-"),
    ('\u{2009}', " "),
    ('\u{202f}', " "),
    ('\u{2713}', "ok"),
    ('\u{3bc}', "\u{b5}"),
    ('\u{2260}', "!="),
    ('\u{2044}', "/"),
];
/// Those of them whose plain form says exactly the same
const SAME: [char; 11] = [
    '\u{3bc}', '\u{2009}', '\u{2010}', '\u{2011}', '\u{202f}', '\u{2044}', '\u{2190}', '\u{2192}',
    '\u{2212}', '\u{2264}', '\u{2265}',
];
const SUPERSCRIPTS: &str =
    "\u{207b}\u{2070}\u{b9}\u{b2}\u{b3}\u{2074}\u{2075}\u{2076}\u{2077}\u{2078}\u{2079}";
/// A sign struck through: its plain form would say the sign itself
const STRUCK: char = '\u{338}';
/// The marks that take room of their own (category Mc) in a compatibility form: they stay, where other marks are
/// dropped
const SPACING_MARKS: [char; 40] = [
    '\u{9be}',
    '\u{9c7}',
    '\u{9d7}',
    '\u{b3e}',
    '\u{b47}',
    '\u{b57}',
    '\u{bbe}',
    '\u{bc6}',
    '\u{bc7}',
    '\u{bd7}',
    '\u{cc2}',
    '\u{cd5}',
    '\u{cd6}',
    '\u{d3e}',
    '\u{d46}',
    '\u{d47}',
    '\u{d57}',
    '\u{dcf}',
    '\u{dd9}',
    '\u{ddf}',
    '\u{1b35}',
    '\u{1b3e}',
    '\u{1b3f}',
    '\u{1133e}',
    '\u{11347}',
    '\u{11357}',
    '\u{114b0}',
    '\u{114b9}',
    '\u{114bd}',
    '\u{115af}',
    '\u{115b8}',
    '\u{115b9}',
    '\u{11930}',
    '\u{11935}',
    '\u{1d165}',
    '\u{1d16e}',
    '\u{1d16f}',
    '\u{1d170}',
    '\u{1d171}',
    '\u{1d172}',
];

/// A character the fonts show otherwise, and as what
#[derive(Clone, PartialEq, Eq)]
pub struct Changed {
    pub character: char,
    pub prints: String,
}

/// The byte Windows-1252 has for a character, if it has one
fn cp1252(c: char) -> Option<u8> {
    match u32::from(c) {
        0..0x80 | 0xA0..0x100 => u8::try_from(c).ok(),
        _ if c == char::REPLACEMENT_CHARACTER => None,
        _ => (0x80..0xA0).find(|b| cp1252_replace(&[*b]).chars().eq([c])),
    }
}

/// A mark that takes no room of its own, such as an accent apart from its letter
fn is_accent(c: char) -> bool {
    major(c) == Major::M && !SPACING_MARKS.contains(&c)
}

/// Adds one character as the fonts can show it: nothing for a control character
fn push_character(c: char, out: &mut String) {
    if let Some((_, said)) = PLAIN.iter().find(|(from, _)| *from == c) {
        out.push_str(said);
        return;
    }
    if major(c) == Major::C {
        return;
    }
    if cp1252(c).is_some() {
        out.push(c);
        return;
    }
    let parts = nfkd(c.encode_utf8(&mut [0; 4]));
    if parts.chars().eq([c]) || parts.contains(STRUCK) {
        out.push('?');
        return;
    }
    // its compatibility form, each part shown as itself or said in turn; accents dropped
    let before = out.len();
    for part in parts.chars().filter(|p| !is_accent(*p)) {
        push_character(part, out);
    }
    if out.len() == before {
        out.push('?');
    }
}

fn character(c: char) -> String {
    let mut out = String::new();
    push_character(c, &mut out);
    out
}

/// `text` with each run of superscripts that Windows-1252 can't hold written after a `^`
fn powers(text: &str) -> String {
    let superscript = |c: char| SUPERSCRIPTS.contains(c);
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(start) = rest.find(superscript) {
        let (before, from) = rest.split_at(start);
        let end = from.find(|c| !superscript(c)).unwrap_or(from.len());
        let (run, after) = from.split_at(end);
        out.push_str(before);
        if run.chars().all(|c| "\u{b9}\u{b2}\u{b3}".contains(c)) {
            out.push_str(run);
        } else {
            out.push('^');
            let plain = |c| {
                let at = SUPERSCRIPTS.chars().position(|s| s == c);
                at.and_then(|at| "-0123456789".chars().nth(at))
            };
            out.extend(run.chars().filter_map(plain));
        }
        rest = after;
    }
    out.push_str(rest);
    out
}

/// `text` with every character the fonts can show: kept when Windows-1252 has it, else its plain form (`?` when there
/// is none that says the same). A fraction such as ⅓ is `1/3`, after a space when it follows a digit.
pub fn plain(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    // whether what the last character became ends in a digit
    let mut digit = false;
    for c in powers(text).chars() {
        let start = out.len();
        if matches!(c, '\r' | '\n' | '\t') {
            out.push(' ');
        } else {
            // an ASCII character has no other form to look for
            let fraction = !c.is_ascii()
                && c != '\u{2044}'
                && nfkd(c.encode_utf8(&mut [0; 4])).contains('\u{2044}');
            if fraction && digit {
                out.push(' ');
            }
            push_character(c, &mut out);
        }
        digit = out.get(start..).is_some_and(|added| {
            added.ends_with(|d: char| d.is_ascii_digit() || "\u{b9}\u{b2}\u{b3}".contains(d))
        });
    }
    out
}

/// The characters of `text` the PDF shows otherwise, each once and in order. Those said the same way (≤ `<=`, ⅓
/// `1/3`) aren't among them.
pub fn changed(text: &str) -> Vec<Changed> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for c in text.chars() {
        if matches!(c, '\r' | '\n' | '\t')
            || SAME.contains(&c)
            || SUPERSCRIPTS.contains(c)
            || major(c) == Major::C
            || seen.contains(&c)
        {
            continue;
        }
        let prints = character(c);
        if prints.chars().eq([c]) {
            continue;
        }
        // a compatibility form shown whole says the same
        let parts = nfkd(c.encode_utf8(&mut [0; 4]));
        let faithful =
            !parts.chars().eq([c]) && !prints.contains('?') && !parts.chars().any(is_accent);
        if !faithful {
            seen.insert(c);
            out.push(Changed {
                character: c,
                prints,
            });
        }
    }
    out
}

/// A character's advance width, of one that `plain` gave
fn advance(c: char, bold: bool) -> u64 {
    let table = if bold { &BOLD } else { &REGULAR };
    let ascii = u32::from(c)
        .checked_sub(32)
        .and_then(|at| usize::try_from(at).ok())
        .and_then(|at| table.get(at));
    u64::from(match ascii {
        Some(width) => *width,
        None => EXTRA
            .iter()
            .find(|(extra, ..)| *extra == c)
            .map_or(
                556,
                |&(_, regular, heavy)| if bold { heavy } else { regular },
            ),
    })
}

/// Points of `units` thousandths of the font's size
fn points(units: u64, size: f64) -> f64 {
    // a count of units is far below where an f64 stops holding every whole number
    let units = u32::try_from(units).map_or(f64::MAX, f64::from);
    units * size / 1000.0
}

/// How wide `text` is, in points, at this font size
pub fn width(text: &str, size: f64, bold: bool) -> f64 {
    points(plain(text).chars().map(|c| advance(c, bold)).sum(), size)
}

/// `word`, already plain, in pieces that each fit `room`, a piece being one character at least
fn broken(word: &str, size: f64, room: f64, bold: bool) -> Vec<&str> {
    let mut pieces = Vec::new();
    let (mut start, mut total) = (0, 0);
    for (at, c) in word.char_indices() {
        total += advance(c, bold);
        if points(total, size) > room && at > start {
            pieces.extend(word.get(start..at));
            start = at;
            total = advance(c, bold);
        }
    }
    pieces.extend(word.get(start..));
    pieces
}

/// `text` broken into lines that fit `room` points; a word longer than a line is broken across lines, never cut
pub fn wrap(text: &str, size: f64, room: f64, bold: bool) -> Vec<String> {
    let mut lines = Vec::new();
    for paragraph in text.split('\n') {
        // one that fits is kept as it is, spaces and all
        if width(paragraph, size, bold) <= room {
            lines.push(plain(paragraph));
            continue;
        }
        let mut line = String::new();
        for word in plain(paragraph).split(' ').filter(|w| !w.is_empty()) {
            let trial = if line.is_empty() {
                word.to_owned()
            } else {
                format!("{line} {word}")
            };
            if width(&trial, size, bold) <= room {
                line = trial;
                continue;
            }
            if !line.is_empty() {
                lines.push(std::mem::take(&mut line));
            }
            let mut word = word;
            if width(word, size, bold) > room && word.chars().nth(1).is_some() {
                let mut pieces = broken(word, size, room, bold);
                word = pieces.pop().unwrap_or_default();
                lines.extend(pieces.into_iter().map(str::to_owned));
            }
            word.clone_into(&mut line);
        }
        lines.push(line);
    }
    lines
}

/// The texts drawn or wrapped that the fonts show otherwise, each under the part it is drawn in
#[derive(Default)]
pub struct Watched {
    part: String,
    /// Each part and text once, in the order first seen
    lines: IndexSet<(String, String)>,
}

impl Watched {
    /// What is drawn from here on is in the part of this name
    pub fn part(&mut self, name: &str) {
        name.clone_into(&mut self.part);
    }

    /// Takes note of a text that is to be drawn
    pub fn see(&mut self, text: &str) {
        if !text.is_ascii() && !changed(text).is_empty() {
            self.lines.insert((self.part.clone(), text.to_owned()));
        }
    }

    /// `wrap`, with the text taken note of
    pub fn wrap(&mut self, text: &str, size: f64, room: f64, bold: bool) -> Vec<String> {
        self.see(text);
        wrap(text, size, room, bold)
    }
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().map(|(k, v)| (Key::from(k), v)).collect())
}

/// What to tell before it is printed: `pdfChanged`, the characters of the first `SAID_MOST` lines that have one;
/// `pdfLines`, those lines; `pdfMore`, how many more there are
pub fn said(watched: &Watched) -> Value {
    let named = || watched.lines.iter().take(SAID_MOST);
    let texts: Vec<&str> = named().map(|(_, text)| text.as_str()).collect();
    let characters = changed(&texts.join("\n")).into_iter().map(|c| {
        object([
            ("char", Value::Str(c.character.to_string())),
            ("prints", Value::Str(c.prints)),
        ])
    });
    let lines = named().map(|(part, text)| {
        object([
            ("part", Value::Str(part.clone())),
            ("text", Value::Str(join_words(text))),
            ("prints", Value::Str(join_words(&plain(text)))),
        ])
    });
    let more = watched.lines.len().saturating_sub(SAID_MOST);
    object([
        ("pdfChanged", Value::Array(characters.collect())),
        ("pdfLines", Value::Array(lines.collect())),
        (
            "pdfMore",
            Value::Int(Int::Small(i64::try_from(more).unwrap_or(i64::MAX))),
        ),
    ])
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Color {
    Grey(f64),
    Rgb(f64, f64, f64),
}

/// How a text is drawn
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Style {
    pub size: f64,
    pub bold: bool,
    pub color: Color,
}

impl Default for Style {
    fn default() -> Self {
        Style {
            size: 10.0,
            bold: false,
            color: Color::Grey(0.0),
        }
    }
}

/// A position or length as it is written in a page's drawing
fn at(x: f64) -> String {
    format_fixed(x, 2)
}

/// A size or line width
fn short(x: f64) -> String {
    format_g(x, 6)
}

fn rgb(color: Color) -> String {
    let (r, g, b) = match color {
        Color::Grey(v) => (v, v, v),
        Color::Rgb(r, g, b) => (r, g, b),
    };
    let one = |v| format_fixed(v, 3);
    format!("{} {} {}", one(r), one(g), one(b))
}

/// `text` as a PDF literal string in Windows-1252, with `( ) \` escaped and the bytes past ASCII in octal
fn literal(text: &str) -> String {
    let mut out = String::from("(");
    for byte in plain(text).chars().map(|c| cp1252(c).unwrap_or(b'?')) {
        match byte {
            b'(' | b')' | b'\\' => out.extend(['\\', char::from(byte)]),
            32..127 => out.push(char::from(byte)),
            _ => out.push_str(&format!("\\{byte:03o}")),
        }
    }
    out.push(')');
    out
}

/// The points as a path: a move to the first, a line to each other
fn path(points: &[(f64, f64)]) -> String {
    let steps: Vec<String> = points
        .iter()
        .enumerate()
        .map(|(n, &(x, y))| {
            let operator = if n == 0 { 'm' } else { 'l' };
            format!("{} {} {operator}", at(x), at(y))
        })
        .collect();
    steps.join(" ")
}

/// One page's drawing
pub struct Page {
    drawing: String,
    /// The most bytes of drawing it takes: what the pages before it had left
    room: usize,
    /// More was drawn than it takes: the document can't be finished
    over: bool,
}

impl Page {
    fn new(room: usize) -> Page {
        Page {
            drawing: String::new(),
            room,
            over: false,
        }
    }

    /// Whether `text` isn't worth working through: the page is over already, or no text this long is drawn
    fn refuses(&mut self, text: &str) -> bool {
        self.over |= text.len() > MAX_TEXT;
        self.over
    }

    fn push(&mut self, operation: &str) {
        // with the line end before it
        let line_end = usize::from(!self.drawing.is_empty());
        self.over |= self.drawing.len() + line_end + operation.len() > self.room;
        if self.over {
            return;
        }
        if !self.drawing.is_empty() {
            self.drawing.push('\n');
        }
        self.drawing.push_str(operation);
    }

    pub fn text(&mut self, seen: &mut Watched, x: f64, y: f64, s: &str, style: Style) {
        if s.is_empty() || self.refuses(s) {
            return;
        }
        seen.see(s);
        let font = if style.bold { "F2" } else { "F1" };
        let (size, color) = (short(style.size), rgb(style.color));
        let (x, y, s) = (at(x), at(y), literal(s));
        self.push(&format!(
            "BT /{font} {size} Tf {color} rg {x} {y} Td {s} Tj ET"
        ));
    }

    /// A text that ends at `x`
    pub fn text_right(&mut self, seen: &mut Watched, x: f64, y: f64, s: &str, style: Style) {
        if self.refuses(s) {
            return;
        }
        let x = x - width(s, style.size, style.bold);
        self.text(seen, x, y, s, style);
    }

    /// `dash`: on and off, in points
    pub fn line(
        &mut self,
        from: (f64, f64),
        to: (f64, f64),
        width: f64,
        color: Color,
        dash: Option<(f64, f64)>,
    ) {
        let (set, reset) = match dash {
            Some((on, off)) => (format!("[{} {}] 0 d ", short(on), short(off)), " [] 0 d"),
            None => (String::new(), ""),
        };
        let (color, width) = (rgb(color), short(width));
        let (x1, y1, x2, y2) = (at(from.0), at(from.1), at(to.0), at(to.1));
        self.push(&format!(
            "{set}{color} RG {width} w {x1} {y1} m {x2} {y2} l S{reset}"
        ));
    }

    /// A rectangle's outline
    pub fn outline(&mut self, x: f64, y: f64, w: f64, h: f64, width: f64, color: Color) {
        let (color, width) = (rgb(color), short(width));
        let (x, y, w, h) = (at(x), at(y), at(w), at(h));
        self.push(&format!("{color} RG {width} w {x} {y} {w} {h} re S"));
    }

    /// A filled rectangle
    pub fn rect(&mut self, x: f64, y: f64, w: f64, h: f64, fill: Color) {
        let fill = rgb(fill);
        let (x, y, w, h) = (at(x), at(y), at(w), at(h));
        self.push(&format!("{fill} rg {x} {y} {w} {h} re f"));
    }

    pub fn polyline(&mut self, points: &[(f64, f64)], width: f64, color: Color) {
        if points.len() >= 2 && !self.over {
            let (color, width, path) = (rgb(color), short(width), path(points));
            self.push(&format!("1 J 1 j {color} RG {width} w {path} S"));
        }
    }

    /// A filled polygon
    pub fn shape(&mut self, points: &[(f64, f64)], color: Color) {
        if self.over {
            return;
        }
        let (color, path) = (rgb(color), path(points));
        self.push(&format!("{color} rg {path} h f"));
    }

    pub fn dot(&mut self, x: f64, y: f64, radius: f64, color: Color) {
        let (r, k) = (radius, radius * 0.5523); // a circle from four Bézier curves
        let curve = |points: [(f64, f64); 3]| {
            let [a, b, c] = points.map(|(x, y)| format!("{} {}", at(x), at(y)));
            format!("{a} {b} {c} c")
        };
        let curves = [
            curve([(x + r, y + k), (x + k, y + r), (x, y + r)]),
            curve([(x - k, y + r), (x - r, y + k), (x - r, y)]),
            curve([(x - r, y - k), (x - k, y - r), (x, y - r)]),
            curve([(x + k, y - r), (x + r, y - k), (x + r, y)]),
        ];
        let (color, x, y, curves) = (rgb(color), at(x + r), at(y), curves.join(" "));
        self.push(&format!("{color} rg {x} {y} m {curves} f"));
    }
}

/// The file of these objects, object `n` being the `n`th, with where each is and what the trailer says of them
fn file(objects: &[Vec<u8>], says: &str) -> Vec<u8> {
    // room for each object with its number's lines and its place in the table, and for the header and the trailer
    let bytes: usize = objects.iter().map(|body| body.len() + 40).sum();
    let mut out = Vec::with_capacity(bytes + 200);
    out.extend_from_slice(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n");
    let mut table = String::new();
    for (n, body) in objects.iter().enumerate() {
        table.push_str(&format!("{:010} 00000 n \n", out.len()));
        out.extend(format!("{} 0 obj\n", n + 1).into_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let (start, size) = (out.len(), objects.len() + 1);
    out.extend(
        format!(
            "xref\n0 {size}\n0000000000 65535 f \n{table}trailer\n<< /Size {size} {says} >>\nstartxref\n{start}\n%%EOF\n"
        )
        .into_bytes(),
    );
    out
}

/// A stream object: its dictionary's other entries, and its bytes as they are
fn stream(entries: &str, data: &[u8]) -> Vec<u8> {
    let mut out = format!("<< {entries}/Length {} >>\nstream\n", data.len()).into_bytes();
    out.extend_from_slice(data);
    out.extend_from_slice(b"\nendstream");
    out
}

/// The tree of the pages that are the objects `kids`
fn tree(kids: &[usize]) -> Vec<u8> {
    let references: Vec<String> = kids.iter().map(|k| format!("{k} 0 R")).collect();
    let (references, count) = (references.join(" "), kids.len());
    format!("<< /Type /Pages /Kids [{references}] /Count {count} >>").into_bytes()
}

const CATALOG: &[u8] = b"<< /Type /Catalog /Pages 2 0 R >>";

/// A file of drawn pages
pub struct Document {
    title: String,
    producer: Option<&'static str>,
    size: (f64, f64),
    pages: Vec<Page>,
    /// What `page` gives where there is no page, which is never
    spare: Page,
}

impl Document {
    /// US Letter pages, with Sanguity said as the producer
    pub fn new(title: &str) -> Document {
        Document {
            title: title.to_owned(),
            producer: Some("Sanguity"),
            size: (WIDTH, HEIGHT),
            pages: Vec::new(),
            spare: Page::new(0),
        }
    }

    /// With pages of this size
    #[must_use]
    pub fn sized(mut self, width: f64, height: f64) -> Document {
        self.size = (width, height);
        self
    }

    /// With the title alone in its information dictionary
    #[must_use]
    pub fn without_producer(mut self) -> Document {
        self.producer = None;
        self
    }

    /// A new page; past the most a document may have, the last one again
    pub fn page(&mut self) -> &mut Page {
        if self.pages.len() <= MAX_PAGES {
            let left = MAX_DRAWING.saturating_sub(self.drawn());
            self.pages.push(Page::new(left));
        }
        match self.pages.last_mut() {
            Some(page) => page,
            None => &mut self.spare,
        }
    }

    /// The bytes of drawing on all pages
    fn drawn(&self) -> usize {
        self.pages.iter().map(|page| page.drawing.len()).sum()
    }

    /// The pages so far
    pub fn pages_mut(&mut self) -> &mut [Page] {
        &mut self.pages
    }

    /// The finished file; an error where there are too many pages, too much drawing, or a text or title too long
    pub fn finish(mut self) -> Result<Vec<u8>, LogicError> {
        if self.pages.len() > MAX_PAGES {
            return Err(LogicError::TooMuch(Limit::Pages));
        }
        let too_long = LogicError::TooMuch(Limit::PageText);
        if self.title.len() > MAX_TEXT
            || self.drawn() > MAX_DRAWING
            || self.pages.iter().any(|p| p.over)
        {
            return Err(too_long);
        }
        if self.pages.is_empty() {
            self.pages.push(Page::new(0));
        }
        let font = |name| {
            format!(
                "<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>"
            )
            .into_bytes()
        };
        // objects 1 and 2 are the catalogue and the page tree, 3 and 4 the fonts, then each page's drawing and itself
        let mut drawn = Vec::new();
        let mut kids = Vec::new();
        let (w, h) = (short(self.size.0), short(self.size.1));
        for (n, page) in self.pages.into_iter().enumerate() {
            let content = 5 + 2 * n;
            let mut packer = ZlibEncoder::new(Vec::new(), Compression::new(9));
            // writing to memory doesn't fail
            let packed = packer
                .write_all(page.drawing.as_bytes())
                .and_then(|()| packer.finish())
                .map_err(|_| too_long)?;
            drawn.push(stream_of(&packed));
            drawn.push(
                format!(
                    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] /Contents {content} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"
                )
                .into_bytes(),
            );
            kids.push(content + 1);
        }
        let mut objects = vec![
            CATALOG.to_vec(),
            tree(&kids),
            font("Helvetica"),
            font("Helvetica-Bold"),
        ];
        objects.append(&mut drawn);
        let producer = self
            .producer
            .map_or_else(String::new, |p| format!(" /Producer {}", literal(p)));
        let title = literal(&self.title);
        objects.push(format!("<< /Title {title}{producer} >>").into_bytes());
        let info = objects.len();
        Ok(file(&objects, &format!("/Root 1 0 R /Info {info} 0 R")))
    }
}

/// A page's drawing, packed with zlib
fn stream_of(packed: &[u8]) -> Vec<u8> {
    let mut out = format!(
        "<< /Length {} /Filter /FlateDecode >>\nstream\n",
        packed.len()
    )
    .into_bytes();
    out.extend_from_slice(packed);
    out.extend_from_slice(b"\nendstream");
    out
}

/// A photo to be a page, turned by `rotate` degrees
#[derive(Clone, Copy)]
pub struct Jpeg<'a> {
    pub data: &'a [u8],
    pub rotate: i64,
}

/// What a JPEG's frame header says
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub width: u16,
    pub height: u16,
    pub bits: u8,
    pub components: u8,
}

fn refused<T>(why: &'static str) -> Result<T, LogicError> {
    Err(LogicError::Refused(Refusal(why)))
}

/// The frame of a JPEG, found by walking its markers; an error when it isn't a JPEG, has no frame header before its
/// picture, or its frame is other than baseline or progressive, which every PDF reader shows
pub fn frame(data: &[u8]) -> Result<Frame, LogicError> {
    if !data.starts_with(b"\xff\xd8\xff") {
        return refused("not a JPEG");
    }
    let mut at = 2;
    while let Some(&[0xFF, marker]) = data.get(at..at + 2) {
        match marker {
            0xFF => at += 1, // fill byte
            0x01 | 0xD8 | 0xD0..=0xD7 => at += 2,
            0xD9 | 0xDA => break, // the picture's end or its data, before any frame header
            _ => {
                let Some(&[high, low]) = data.get(at + 2..at + 4) else {
                    break;
                };
                let size = usize::from(u16::from_be_bytes([high, low]));
                if size < 2 {
                    break;
                }
                if matches!(marker, 0xC0..=0xCF) && !matches!(marker, 0xC4 | 0xC8 | 0xCC) {
                    let header = data.get(at + 4..at + 10).filter(|_| size >= 8);
                    let Some(&[bits, h1, h0, w1, w0, components]) = header else {
                        break;
                    };
                    if !matches!(marker, 0xC0..=0xC2) {
                        return refused("a JPEG of a kind other than baseline or progressive");
                    }
                    return Ok(Frame {
                        width: u16::from_be_bytes([w1, w0]),
                        height: u16::from_be_bytes([h1, h0]),
                        bits,
                        components,
                    });
                }
                at += 2 + size;
            }
        }
    }
    refused("a JPEG without a frame header")
}

/// Why a JPEG can't be a page, if it can't
pub fn check_page(jpeg: Jpeg<'_>) -> Result<Frame, LogicError> {
    let found = frame(jpeg.data)?;
    if found.bits != 8 {
        return refused("a JPEG of other than 8 bits");
    }
    if !matches!(found.components, 1 | 3) {
        return refused("a JPEG of other than 1 or 3 components");
    }
    if found.width == 0 || found.height == 0 {
        return refused("a JPEG without its size in its frame header");
    }
    if found.width > MAX_SIDE || found.height > MAX_SIDE {
        return refused(
            "a JPEG more than 30000 pixels a side: its page would be over 14400 points",
        );
    }
    if !matches!(jpeg.rotate, 0 | 90 | 180 | 270) {
        return refused("a page turned other than 0, 90, 180 or 270 degrees");
    }
    Ok(found)
}

/// `pixels` at `DPI` as PDF points, written exactly: at most two decimals
fn side(pixels: u16) -> String {
    let hundredths = u32::from(pixels) * 7200 / DPI;
    match (hundredths / 100, hundredths % 100) {
        (whole, 0) => whole.to_string(),
        (whole, rest) => format!("{whole}.{rest:02}"),
    }
}

/// One file of photos, a page each, in order: each JPEG an image whose stream is its bytes unchanged, drawn over the
/// whole page, which is its pixels at `DPI`. No information dictionary and no dates, so the same pages give the same
/// bytes. Every page is checked before anything is written.
pub fn from_jpegs(pages: &[Jpeg<'_>]) -> Result<Vec<u8>, LogicError> {
    if pages.is_empty() {
        return refused("no pages");
    }
    if pages.len() > MAX_PAGES {
        return Err(LogicError::TooMuch(Limit::Pages));
    }
    let frames = pages
        .iter()
        .map(|&jpeg| check_page(jpeg))
        .collect::<Result<Vec<_>, _>>()?;
    let mut objects = vec![CATALOG.to_vec(), Vec::new()];
    let mut kids = Vec::new();
    for (jpeg, found) in pages.iter().zip(frames) {
        let (content, image) = (objects.len() + 1, objects.len() + 2);
        let (w, h) = (side(found.width), side(found.height));
        let draw = format!("q {w} 0 0 {h} 0 0 cm /Im0 Do Q");
        objects.push(stream("", draw.as_bytes()));
        let colours = if found.components == 1 {
            "/DeviceGray"
        } else {
            "/DeviceRGB"
        };
        let entries = format!(
            "/Type /XObject /Subtype /Image /Width {} /Height {} /ColorSpace {colours} /BitsPerComponent 8 /Filter /DCTDecode ",
            found.width, found.height
        );
        objects.push(stream(&entries, jpeg.data));
        let rotate = jpeg.rotate;
        objects.push(
            format!(
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] /Rotate {rotate} /Contents {content} 0 R /Resources << /XObject << /Im0 {image} 0 R >> >> >>"
            )
            .into_bytes(),
        );
        kids.push(image + 1);
    }
    if let Some(parent) = objects.get_mut(1) {
        *parent = tree(&kids);
    }
    Ok(file(&objects, "/Root 1 0 R"))
}
