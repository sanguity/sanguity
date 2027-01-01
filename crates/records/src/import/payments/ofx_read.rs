//! The statements of an OFX or QFX file (0.4.2's `_ofx`).
//!
//! OFX 1 is SGML, whose leaf elements are never closed, and is read by a tokenizer of its own in one pass. OFX 2 is
//! XML. Both give their aggregates' starts and ends and their leaves' text to one collector, which keeps only the
//! fields a statement's payments are read from. A leaf's text is kept to its first 4,096 characters.

use std::borrow::Cow;
use std::io::Read as _;

use pycompat::codec::cp1252_replace;
use pycompat::text::{first, is_space, lower, strip, upper};

use crate::import::claims::shared::push_held;
use crate::import::{Budget, Refusal, Rel, Stop};
use crate::labs::row::block;
use crate::read::xml::{Doctype, Event, Reader, Rules, XmlError};

use super::PaymentsRefusal;

/// A file past this size isn't read
pub const MAX_BYTES: usize = 25 * 1024 * 1024;
/// "<" in a file
const MAX_TAGS: usize = 3_000_000;
/// "=" in an XML file: each attribute has one
const MAX_ATTRIBUTES: usize = 100_000;
/// Elements inside one another, in XML
const MAX_DEPTH: u32 = 64;
/// Characters of a leaf's text kept
const MAX_LEAF: usize = 4096;
/// What is read to recognise a file named `.ofx`, `.qfx` or `.qbo`
pub const HEAD: u64 = 64 * 1024;
/// What is read to recognise any other file, and where a header's marks are looked for
pub const FIRST: u64 = 4096;
const SUFFIXES: [&str; 3] = [".ofx", ".qfx", ".qbo"];
/// Characters of the XML reader's own words kept
const ERROR_MOST: usize = 200;
const UNREADABLE: &str = "the encoding it names can't be read";
const MARK: &[u8] = b"\xef\xbb\xbf";

/// Why an OFX or QFX file, or an upload of them, is refused
#[derive(Clone, PartialEq, Eq)]
pub enum OfxRefusal {
    /// No file of the upload is OFX
    NoOfx,
    TooLarge {
        rel: Rel,
    },
    /// A DOCTYPE or an entity declared
    Declared {
        rel: Rel,
    },
    TooManyAttributes {
        rel: Rel,
    },
    TooManyTags {
        rel: Rel,
    },
    TooDeep {
        rel: Rel,
    },
    /// With the XML reader's words
    NotWellFormed {
        rel: Rel,
        words: String,
    },
    /// The file takes the upload past its number of transactions
    TooManyRows {
        rel: Rel,
    },
}

impl OfxRefusal {
    /// The sentence a person reads
    pub fn said(&self) -> String {
        match self {
            OfxRefusal::NoOfx => {
                "The upload has no OFX or QFX file (.ofx, .qfx or .qbo) to read.".to_owned()
            }
            OfxRefusal::TooLarge { rel } => format!(
                "{rel} is larger than 25 MB, too large for a bank or card statement, so it was not read."
            ),
            OfxRefusal::Declared { rel } => format!(
                "{rel} contains a DOCTYPE or ENTITY declaration. Bank and card statements never need one, and it can \
                 be used to attack the server, so the file was not read."
            ),
            OfxRefusal::TooManyAttributes { rel } => format!(
                "{rel} holds more than 100,000 attributes, far more than a bank or card statement does, so it was \
                 not read."
            ),
            OfxRefusal::TooManyTags { rel } => format!(
                "{rel} holds more than 3,000,000 tags, far more than a bank or card statement does, so it was not \
                 read."
            ),
            OfxRefusal::TooDeep { rel } => format!(
                "{rel} nests its parts more than 64 deep, far more than a bank or card statement does, so it was not \
                 read."
            ),
            OfxRefusal::NotWellFormed { rel, words } => format!(
                "{rel} isn't well-formed XML ({words}). It may be cut short or damaged; try downloading it again."
            ),
            OfxRefusal::TooManyRows { rel } => format!(
                "{rel} has more than 50,000 transactions. Download a shorter span of dates and upload that."
            ),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            OfxRefusal::NoOfx => "NoOfx",
            OfxRefusal::TooLarge { .. } => "TooLarge",
            OfxRefusal::Declared { .. } => "Declared",
            OfxRefusal::TooManyAttributes { .. } => "TooManyAttributes",
            OfxRefusal::TooManyTags { .. } => "TooManyTags",
            OfxRefusal::TooDeep { .. } => "TooDeep",
            OfxRefusal::NotWellFormed { .. } => "NotWellFormed",
            OfxRefusal::TooManyRows { .. } => "TooManyRows",
        }
    }
}

fn refused(why: OfxRefusal) -> Stop {
    Refusal::Payments(PaymentsRefusal::Ofx(why)).into()
}

/// Which of the two forms a file is in
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Sgml,
    Xml,
}

/// A character of a byte read as Latin-1 is a space to Python
fn space(b: u8) -> bool {
    is_space(char::from(b))
}

fn trim_start(mut bytes: &[u8]) -> &[u8] {
    while let [b, rest @ ..] = bytes
        && space(*b)
    {
        bytes = rest;
    }
    bytes
}

fn utf16_marked(raw: &[u8]) -> bool {
    raw.starts_with(b"\xff\xfe") || raw.starts_with(b"\xfe\xff")
}

/// UTF-16 by its mark, what can't be read replaced
fn utf16(raw: &[u8]) -> String {
    let big = raw.starts_with(b"\xfe\xff");
    let (pairs, odd) = raw.get(2..).unwrap_or_default().as_chunks::<2>();
    let units = pairs.iter().map(|&pair| {
        if big {
            u16::from_be_bytes(pair)
        } else {
            u16::from_le_bytes(pair)
        }
    });
    let mut out = String::with_capacity(raw.len());
    out.extend(char::decode_utf16(units).map(|c| c.unwrap_or(char::REPLACEMENT_CHARACTER)));
    // an odd last byte is one replacement with the half of a pair before it
    let half = pairs.last().is_some_and(|&pair| {
        let unit = if big {
            u16::from_be_bytes(pair)
        } else {
            u16::from_le_bytes(pair)
        };
        (0xD800..0xDC00).contains(&unit)
    });
    if !odd.is_empty() && !half {
        out.push(char::REPLACEMENT_CHARACTER);
    }
    out
}

fn has(bytes: &[u8], what: &[u8]) -> bool {
    bytes.windows(what.len()).any(|w| w == what)
}

/// The form of a file whose first bytes are `head`, or none where it isn't OFX: its first 4,096 characters hold
/// "OFXHEADER:", "<?OFX" or "<OFX>", or the name ends `.ofx`, `.qfx` or `.qbo` and "<OFX>" is anywhere. XML where it
/// starts, after a byte order mark and spaces, "<?xml" or "<?OFX".
pub fn kind(rel: &str, head: &[u8]) -> Option<Kind> {
    const MARKS: [&str; 3] = ["OFXHEADER:", "<?OFX", "<OFX>"];
    let suffixed = || {
        let rel = lower(rel);
        SUFFIXES.iter().any(|end| rel.ends_with(end))
    };
    let (marked, start) = if utf16_marked(head) {
        let text = utf16(head);
        let top = first(&text, 4096);
        let marked =
            MARKS.iter().any(|m| top.contains(m)) || (suffixed() && text.contains("<OFX>"));
        // UTF-8's mark, written as UTF-16's characters
        let start = text.strip_prefix("\u{ef}\u{bb}\u{bf}").unwrap_or(&text);
        let start = start.trim_start_matches(is_space);
        (
            marked,
            start.starts_with("<?xml") || start.starts_with("<?OFX"),
        )
    } else {
        let top = head.get(..4096).unwrap_or(head);
        let marked =
            MARKS.iter().any(|m| has(top, m.as_bytes())) || (suffixed() && has(head, b"<OFX>"));
        let start = trim_start(head.strip_prefix(MARK).unwrap_or(head));
        (
            marked,
            start.starts_with(b"<?xml") || start.starts_with(b"<?OFX"),
        )
    };
    let how = if start { Kind::Xml } else { Kind::Sgml };
    marked.then_some(how)
}

/// The value of the first line of the header that says `name`: lines of NAME:VALUE before the first "<"
fn said<'a>(header: &'a str, name: &str) -> Option<&'a str> {
    let ends = |c| {
        matches!(
            c,
            '\n' | '\r' | '\x0b' | '\x0c' | '\x1c'..='\x1e' | '\u{85}'
        )
    };
    header.split(ends).find_map(|line| {
        let (key, value) = strip(line).split_once(':')?;
        if key != name {
            return None;
        }
        let end = value.find(is_space).unwrap_or(value.len());
        value.get(..end)
    })
}

fn latin1(raw: &[u8]) -> String {
    let long = raw.iter().filter(|b| !b.is_ascii()).count();
    let mut out = String::with_capacity(raw.len() + long);
    out.extend(raw.iter().map(|&b| char::from(b)));
    out
}

/// An OFX 1 file's text: UTF-8 or UTF-16 by its byte order mark; else by its header, ENCODING:UTF-8 (or UNICODE) UTF-8
/// and CHARSET:1252 Windows-1252; else Latin-1. A byte that can't be read is replaced, never refused.
fn text_of(raw: &[u8]) -> Cow<'_, str> {
    if let Some(rest) = raw.strip_prefix(MARK) {
        return String::from_utf8_lossy(rest);
    }
    if utf16_marked(raw) {
        return Cow::Owned(utf16(raw));
    }
    let top = raw.get(..4096).unwrap_or(raw);
    let header = top.split(|&b| b == b'<').next().unwrap_or_default();
    let header = latin1(header).to_ascii_uppercase();
    if matches!(said(&header, "ENCODING"), Some("UTF-8" | "UNICODE")) {
        return String::from_utf8_lossy(raw);
    }
    // the same text in either of the other two
    if raw.is_ascii() {
        return String::from_utf8_lossy(raw);
    }
    Cow::Owned(if said(&header, "CHARSET") == Some("1252") {
        cp1252_replace(raw)
    } else {
        latin1(raw)
    })
}

/// The character a reference stands for, "" for one to 0, a surrogate or past U+10FFFF, or none where what follows an
/// "&" up to its ";" is no reference
fn referred(name: &str) -> Option<Option<char>> {
    let named = match name {
        "amp" => Some('&'),
        "lt" => Some('<'),
        "gt" => Some('>'),
        "quot" => Some('"'),
        "apos" => Some('\''),
        _ => None,
    };
    if named.is_some() {
        return Some(named);
    }
    let number = name.strip_prefix('#')?;
    let (digits, radix) = match number.strip_prefix(['x', 'X']) {
        Some(hex) => (hex, 16),
        None => (number, 10),
    };
    if !digits.chars().all(|c| c.is_digit(radix)) {
        return None;
    }
    let n = u32::from_str_radix(digits, radix).ok()?;
    Some(char::from_u32(n).filter(|&c| c != '\0'))
}

/// OFX's five named entities and numeric references decoded, in one pass; anything else as written
fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some((before, after)) = rest.split_once('&') {
        out.push_str(before);
        // the longest reference is "#" and seven digits, or "#x" and six
        let found = after
            .bytes()
            .take(9)
            .position(|b| b == b';')
            .and_then(|end| {
                let (name, more) = after.split_at_checked(end)?;
                Some((referred(name)?, more.get(1..)?))
            });
        match found {
            Some((c, more)) => {
                out.extend(c);
                rest = more;
            }
            None => {
                out.push('&');
                rest = after;
            }
        }
    }
    out.push_str(rest);
    out
}

/// One transaction: each field's first value
#[derive(Default)]
pub struct Row {
    pub trntype: Option<String>,
    pub posted: Option<String>,
    pub amount: Option<String>,
    pub fitid: Option<String>,
    pub name: Option<String>,
    pub memo: Option<String>,
    pub checknum: Option<String>,
    pub sic: Option<String>,
    /// The name of the transaction's PAYEE
    pub payee: Option<String>,
    /// The symbol of the transaction's CURRENCY
    pub cursym: Option<String>,
}

impl Row {
    fn texts(&self) -> [&Option<String>; 10] {
        [
            &self.trntype,
            &self.posted,
            &self.amount,
            &self.fitid,
            &self.name,
            &self.memo,
            &self.checknum,
            &self.sic,
            &self.payee,
            &self.cursym,
        ]
    }
}

/// A bank's or a card's statement with its transactions
#[derive(Default)]
pub struct Statement {
    pub bank: String,
    pub acct: String,
    /// The account's type, "CARD" for a card
    pub kind: String,
    pub currency: String,
    pub rows: Vec<Row>,
}

/// What a text takes
fn taken(text: &str) -> usize {
    if text.is_empty() {
        0
    } else {
        block(text.len())
    }
}

fn row_bytes(row: &Row) -> usize {
    row.texts().into_iter().flatten().map(|t| taken(t)).sum()
}

/// What one statement holds beside its place in the list
fn statement_bytes(s: &Statement) -> usize {
    let texts = [&s.bank, &s.acct, &s.kind, &s.currency];
    let texts: usize = texts.into_iter().map(|t| taken(t)).sum();
    let rows: usize = s.rows.iter().map(row_bytes).sum();
    texts + rows + s.rows.capacity() * size_of::<Row>()
}

/// What [`statements`] still holds of what it gave, for its caller to release
pub(super) fn held(all: &Vec<Statement>) -> usize {
    let each: usize = all.iter().map(statement_bytes).sum();
    each + all.capacity() * size_of::<Statement>()
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Tag {
    Ofx,
    Bankmsgs,
    Cardmsgs,
    Stmttrnrs,
    Ccstmttrnrs,
    Stmtrs,
    Ccstmtrs,
    Bankacctfrom,
    Ccacctfrom,
    Banktranlist,
    Stmttrn,
    Payee,
    Currency,
    Origcurrency,
}

/// The tags that open and close; any other is a leaf
fn aggregate(name: &str) -> Option<Tag> {
    Some(match name {
        "OFX" => Tag::Ofx,
        "BANKMSGSRSV1" => Tag::Bankmsgs,
        "CREDITCARDMSGSRSV1" => Tag::Cardmsgs,
        "STMTTRNRS" => Tag::Stmttrnrs,
        "CCSTMTTRNRS" => Tag::Ccstmttrnrs,
        "STMTRS" => Tag::Stmtrs,
        "CCSTMTRS" => Tag::Ccstmtrs,
        "BANKACCTFROM" => Tag::Bankacctfrom,
        "CCACCTFROM" => Tag::Ccacctfrom,
        "BANKTRANLIST" => Tag::Banktranlist,
        "STMTTRN" => Tag::Stmttrn,
        "PAYEE" => Tag::Payee,
        "CURRENCY" => Tag::Currency,
        "ORIGCURRENCY" => Tag::Origcurrency,
        _ => return None,
    })
}

/// The statements one file holds, from the aggregates' starts and ends and the leaves' text, in file order
struct Collector<'r> {
    rel: &'r str,
    room: usize,
    rows: usize,
    /// No tag is here twice
    open: Vec<Tag>,
    out: Vec<Statement>,
    statement: Option<Statement>,
    row: Option<Row>,
}

impl<'r> Collector<'r> {
    fn new(rel: &'r str, room: usize) -> Collector<'r> {
        Collector {
            rel,
            room,
            rows: 0,
            open: Vec::new(),
            out: Vec::new(),
            statement: None,
            row: None,
        }
    }

    fn start(&mut self, tag: Tag, b: &mut Budget) -> Result<(), Stop> {
        // opened again while open, an end tag left out: the open one ends first
        self.end(tag, b)?;
        self.open.push(tag);
        if matches!(tag, Tag::Stmtrs | Tag::Ccstmtrs) {
            if let Some(lost) = &self.statement {
                b.release(statement_bytes(lost));
            }
            let card = tag == Tag::Ccstmtrs;
            let kind = if card { "CARD" } else { "" }.to_owned();
            b.hold(taken(&kind))?;
            self.statement = Some(Statement {
                kind,
                ..Statement::default()
            });
        } else if tag == Tag::Stmttrn {
            self.row = Some(Row::default());
        }
        Ok(())
    }

    /// Ends `tag` and what is open inside it; a stray end does nothing
    fn end(&mut self, tag: Tag, b: &mut Budget) -> Result<(), Stop> {
        if !self.open.contains(&tag) {
            return Ok(());
        }
        while let Some(closed) = self.open.pop() {
            match closed {
                Tag::Stmttrn => {
                    let listed = self.open.contains(&Tag::Banktranlist);
                    if let (Some(row), Some(statement), true) =
                        (self.row.take(), &mut self.statement, listed)
                    {
                        self.rows += 1;
                        if self.rows > self.room {
                            let rel = self.rel.to_owned();
                            return Err(refused(OfxRefusal::TooManyRows { rel }));
                        }
                        b.row()?;
                        b.hold(row_bytes(&row))?;
                        push_held(&mut statement.rows, row, b)?;
                    }
                }
                Tag::Stmtrs | Tag::Ccstmtrs => {
                    if let Some(statement) = self.statement.take() {
                        if statement.rows.is_empty() {
                            b.release(statement_bytes(&statement));
                        } else {
                            push_held(&mut self.out, statement, b)?;
                        }
                    }
                }
                _ => {}
            }
            if closed == tag {
                break;
            }
        }
        Ok(())
    }

    /// Where a leaf's text is kept, if it is kept
    fn place(&mut self, name: &str) -> Option<&mut Option<String>> {
        let row = &mut self.row;
        let field = match self.open.last()? {
            Tag::Stmttrn => {
                let row = row.as_mut()?;
                match name {
                    "TRNTYPE" => &mut row.trntype,
                    "DTPOSTED" => &mut row.posted,
                    "TRNAMT" => &mut row.amount,
                    "FITID" => &mut row.fitid,
                    "NAME" => &mut row.name,
                    "MEMO" => &mut row.memo,
                    "CHECKNUM" => &mut row.checknum,
                    "SIC" => &mut row.sic,
                    _ => return None,
                }
            }
            Tag::Payee if name == "NAME" => &mut row.as_mut()?.payee,
            Tag::Currency if name == "CURSYM" => &mut row.as_mut()?.cursym,
            _ => return None,
        };
        Some(field)
    }

    fn leaf(
        &mut self,
        name: &str,
        text: impl FnOnce() -> String,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let inner = self.open.last().copied();
        if let Some(field) = self.place(name) {
            if field.is_none() {
                *field = Some(text());
            }
            return Ok(());
        }
        let Some(statement) = &mut self.statement else {
            return Ok(());
        };
        let field = match (inner, name) {
            (Some(Tag::Bankacctfrom), "BANKID") => &mut statement.bank,
            (Some(Tag::Bankacctfrom | Tag::Ccacctfrom), "ACCTID") => &mut statement.acct,
            (Some(Tag::Bankacctfrom), "ACCTTYPE") => &mut statement.kind,
            (Some(Tag::Stmtrs | Tag::Ccstmtrs), "CURDEF") => &mut statement.currency,
            _ => return Ok(()),
        };
        // the first that says anything
        if field.is_empty() {
            *field = text();
            b.hold(taken(field))?;
        }
        Ok(())
    }

    fn finish(mut self, b: &mut Budget) -> Result<Vec<Statement>, Stop> {
        if let Some(&outermost) = self.open.first() {
            self.end(outermost, b)?;
        }
        Ok(self.out)
    }
}

/// An OFX 1 body read in one pass: "<" to the next ">" a tag, a leaf's text to the next "<"
fn read_sgml(text: &str, c: &mut Collector, b: &mut Budget) -> Result<(), Stop> {
    let mut next = text.split_once('<').map(|(_, rest)| rest);
    while let Some(rest) = next {
        let Some((body, after)) = rest.split_once('>') else {
            break;
        };
        let (value, following) = match after.split_once('<') {
            Some((value, following)) => (value, Some(following)),
            None => (after, None),
        };
        // no name that is kept is nearly as long, so a longer tag isn't copied
        let body = if body.len() <= 40 { body } else { "" };
        let (name, ends) = match body.strip_prefix('/') {
            Some(name) => (name.to_ascii_uppercase(), true),
            None => (body.to_ascii_uppercase(), false),
        };
        match aggregate(&name) {
            Some(tag) if ends => c.end(tag, b)?,
            _ if ends => {}
            Some(tag) => c.start(tag, b)?,
            None => c.leaf(&name, || unescape(strip(first(value, MAX_LEAF))), b)?,
        }
        next = following;
    }
    Ok(())
}

/// Why a document the XML reader stops at isn't read
fn why(error: XmlError, rel: &str) -> Stop {
    let rel = rel.to_owned();
    let words = match error {
        XmlError::Declared => return refused(OfxRefusal::Declared { rel }),
        XmlError::TooDeep => return refused(OfxRefusal::TooDeep { rel }),
        XmlError::Broken { .. } => {
            let words = error.words().unwrap_or_default();
            first(&words, ERROR_MOST).to_owned()
        }
        XmlError::Encoding | XmlError::MultiByte => UNREADABLE.to_owned(),
        XmlError::TooMany | XmlError::TooLarge | XmlError::OverLimit => {
            return Refusal::OverLimit.into();
        }
        XmlError::Io => return Stop::Unreadable,
    };
    refused(OfxRefusal::NotWellFormed { rel, words })
}

/// Holds what the reader holds beyond the most it has held so far
fn grown(held: &mut usize, now: usize, b: &mut Budget) -> Result<(), Stop> {
    if now > *held {
        b.hold(now - *held)?;
        *held = now;
    }
    Ok(())
}

/// An OFX 2 document: each element's name without its namespace, upper-cased; its text since the last start or end,
/// kept to [`MAX_LEAF`] characters; aggregates' starts and ends passed on, and every other element's end as a leaf
fn read_xml<R: std::io::Read>(
    mut reader: Reader<R>,
    c: &mut Collector,
    held: &mut usize,
    b: &mut Budget,
) -> Result<(), Stop> {
    let mut text = String::new();
    let mut kept = 0;
    loop {
        let event = reader.next().map_err(|e| why(e, c.rel))?;
        match event {
            None => break,
            Some(Event::Start { name, .. }) => {
                text.clear();
                kept = 0;
                if let Some(tag) = aggregate(&upper(name.local())) {
                    c.start(tag, b)?;
                }
            }
            Some(Event::Text { text: piece, .. }) => {
                let piece = first(&piece, MAX_LEAF - kept);
                text.push_str(piece);
                kept += piece.chars().count();
            }
            Some(Event::End { name, .. }) => {
                let name = upper(name.local());
                match aggregate(&name) {
                    Some(tag) => c.end(tag, b)?,
                    None => c.leaf(&name, || strip(&text).to_owned(), b)?,
                }
                text.clear();
                kept = 0;
            }
        }
        grown(held, reader.held() + text.capacity(), b)?;
    }
    Ok(())
}

/// The statements with rows in one OFX file's bytes, at most `room` rows among them. Refused, in this order, before it
/// is read: larger than [`MAX_BYTES`]; for XML, more than 100,000 "=", then a DOCTYPE or an entity declared; more than
/// 3,000,000 "<". What is given stays held in `b`.
pub fn statements(
    rel: &Rel,
    raw: &[u8],
    how: Kind,
    room: usize,
    b: &mut Budget,
) -> Result<Vec<Statement>, Stop> {
    if raw.len() > MAX_BYTES {
        return Err(refused(OfxRefusal::TooLarge { rel: rel.clone() }));
    }
    let count = |bytes: &[u8], of: u8| bytes.iter().filter(|&&x| x == of).count();
    // the spaces and blank lines some downloads put before <?xml are left out
    let (mark, body): (&[u8], &[u8]) = match how {
        Kind::Sgml => (&[], raw),
        Kind::Xml => match raw.strip_prefix(MARK) {
            Some(rest) => (MARK, trim_start(rest)),
            None => (&[], trim_start(raw)),
        },
    };
    let rules = Rules {
        depth: MAX_DEPTH,
        ..Rules::new(Doctype::Refuse, b.limits().xml)
    };
    if how == Kind::Xml {
        b.cells(body.len() / 16)?;
        if count(body, b'=') > MAX_ATTRIBUTES {
            return Err(refused(OfxRefusal::TooManyAttributes { rel: rel.clone() }));
        }
        // up to the first element
        let mut reader = Reader::new(mark.chain(body), rules);
        let declared = matches!(reader.next().map(drop), Err(XmlError::Declared));
        let looked = reader.held();
        b.hold(looked)?;
        b.release(looked);
        if declared {
            return Err(refused(OfxRefusal::Declared { rel: rel.clone() }));
        }
    }
    b.cells(body.len() / 16)?;
    if count(body, b'<') > MAX_TAGS {
        return Err(refused(OfxRefusal::TooManyTags { rel: rel.clone() }));
    }
    let mut c = Collector::new(rel, room);
    // the file is gone over again to be read
    b.cells(body.len() / 16)?;
    match how {
        Kind::Sgml => {
            let text = text_of(body);
            let copied = match &text {
                Cow::Owned(text) => text.capacity(),
                Cow::Borrowed(_) => 0,
            };
            b.hold(copied)?;
            read_sgml(&text, &mut c, b)?;
            b.release(copied);
        }
        Kind::Xml => {
            let mut held = 0;
            read_xml(Reader::new(mark.chain(body), rules), &mut c, &mut held, b)?;
            b.release(held);
        }
    }
    c.finish(b)
}
