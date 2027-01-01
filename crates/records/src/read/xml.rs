//! XML read a piece at a time, as expat 2.9.0 reads it for 0.4.2: the same events, the same pieces of text, and the
//! same words and place where a document is refused. Names are taken with their namespaces. No entity is ever declared
//! or expanded, and nothing outside the document is read.

mod codecs;
mod prolog;
mod refusal;
mod scan;
mod source;
mod tree;

use std::borrow::Cow;
use std::collections::{HashMap, HashSet};
use std::io;
use std::ops::Range;
use std::rc::Rc;

use crate::import::XmlLimits;
use prolog::{Order, Step, Token};
pub use refusal::XmlRefusal;
use scan::{Cursor, Halt, is_char, is_space, normalize};
use source::{Encoding, Source, Tail, Unread, declared};
pub use tree::{Cost, Element, Tree, tree, understood};

/// One piece of markup or line of text may be this long, counted in the bytes it has as UTF-8 once decoded: past any
/// file a size limit allows
pub const MAX_TOKEN: usize = 32 * 1024 * 1024;
/// Text the parser converts comes in pieces of at most this many bytes
const CONVERTED: usize = 1024;
/// Without namespaces, a run of text longer than this is given in parts
const PART: usize = 64 * 1024;
const XML_NS: &str = "http://www.w3.org/XML/1998/namespace";
const XMLNS_NS: &str = "http://www.w3.org/2000/xmlns/";

/// What a DOCTYPE is to a reader
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Doctype {
    /// Any is refused
    Refuse,
    /// One may stand, and name or hold declarations, none of an entity. Nothing it declares is applied.
    SubsetWithoutEntities,
}

#[derive(Clone, Copy, Debug)]
pub struct Rules {
    pub doctype: Doctype,
    /// Elements inside one another, and groups in a DOCTYPE's content of an element
    pub depth: u32,
    /// In one element's list
    pub attributes: u64,
    /// Of one element's or attribute's name
    pub name_bytes: u64,
    /// Namespace declarations in scope at once
    pub namespaces: u64,
    /// Bytes of their prefixes, and of each namespace once
    pub namespace_bytes: u64,
}

impl Rules {
    /// The limits as `limits` has them; a reader of a shallower format sets `depth` besides
    pub fn new(doctype: Doctype, limits: XmlLimits) -> Rules {
        Rules {
            doctype,
            depth: limits.depth,
            attributes: limits.attributes,
            name_bytes: limits.name_bytes,
            namespaces: limits.namespaces,
            namespace_bytes: limits.namespace_bytes,
        }
    }
}

/// expat's errors that a document without entities can have
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Expat {
    Syntax,
    NoElements,
    InvalidToken,
    UnclosedToken,
    PartialChar,
    TagMismatch,
    DuplicateAttribute,
    Junk,
    UndefinedEntity,
    BadCharRef,
    MisplacedDeclaration,
    UnknownEncoding,
    IncorrectEncoding,
    UnclosedCdata,
    UnboundPrefix,
    UndeclaringPrefix,
    XmlDeclaration,
    PublicId,
    ReservedXml,
    ReservedXmlns,
    ReservedNamespace,
    ParameterEntity,
}

impl Expat {
    pub fn words(self) -> &'static str {
        match self {
            Expat::Syntax => "syntax error",
            Expat::NoElements => "no element found",
            Expat::InvalidToken => "not well-formed (invalid token)",
            Expat::UnclosedToken => "unclosed token",
            Expat::PartialChar => "partial character",
            Expat::TagMismatch => "mismatched tag",
            Expat::DuplicateAttribute => "duplicate attribute",
            Expat::Junk => "junk after document element",
            Expat::UndefinedEntity => "undefined entity",
            Expat::BadCharRef => "reference to invalid character number",
            Expat::MisplacedDeclaration => "XML or text declaration not at start of entity",
            Expat::UnknownEncoding => "unknown encoding",
            Expat::IncorrectEncoding => "encoding specified in XML declaration is incorrect",
            Expat::UnclosedCdata => "unclosed CDATA section",
            Expat::UnboundPrefix => "unbound prefix",
            Expat::UndeclaringPrefix => "must not undeclare prefix",
            Expat::XmlDeclaration => "XML declaration not well-formed",
            Expat::PublicId => "illegal character(s) in public id",
            Expat::ReservedXml => {
                "reserved prefix (xml) must not be undeclared or bound to another namespace name"
            }
            Expat::ReservedXmlns => "reserved prefix (xmlns) must not be declared or undeclared",
            Expat::ReservedNamespace => {
                "prefix must not be bound to one of the reserved namespace names"
            }
            Expat::ParameterEntity => "illegal parameter entity reference",
        }
    }
}

/// Why a document isn't read
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum XmlError {
    /// Not well-formed: the line from 1 and the character in it from 0
    Broken {
        what: Expat,
        line: u32,
        column: u32,
    },
    /// A DOCTYPE or an entity the rules don't allow
    Declared,
    /// The declaration names no text encoding
    Encoding,
    /// The declaration names an encoding of more than one byte to a character, other than UTF-8 and UTF-16
    MultiByte,
    TooDeep,
    /// Attributes in one element, bytes in one name, or bytes in one piece of markup or line of text
    TooMany,
    /// A tree past its estimate
    TooLarge,
    /// A tree past what the budget has
    OverLimit,
    Io,
}

impl XmlError {
    /// expat's message with its place, for a document that isn't well-formed
    pub fn words(&self) -> Option<String> {
        match self {
            XmlError::Broken { what, line, column } => {
                Some(format!("{}: line {line}, column {column}", what.words()))
            }
            _ => None,
        }
    }
}

/// An element's or attribute's name
#[derive(Clone, Copy)]
pub struct Name<'a> {
    ns: Option<&'a Rc<str>>,
    qualified: &'a str,
    local: usize,
}

impl<'a> Name<'a> {
    fn new(ns: Option<&'a Rc<str>>, qualified: &'a str, local: usize) -> Name<'a> {
        Name {
            ns,
            qualified,
            local,
        }
    }

    /// The namespace it is in
    pub fn ns(self) -> Option<&'a str> {
        self.ns.map(|ns| &**ns)
    }

    /// The name without its prefix
    pub fn local(self) -> &'a str {
        self.qualified.get(self.local..).unwrap_or_default()
    }

    /// The name as the document writes it
    pub fn qualified(self) -> &'a str {
        self.qualified
    }

    /// Whether it is `tag`, written as ElementTree does: `{namespace}name`, or `name` alone without one
    pub fn matches(self, tag: &str) -> bool {
        match self.ns() {
            Some(ns) => {
                tag.strip_prefix('{')
                    .and_then(|t| t.strip_prefix(ns))
                    .and_then(|t| t.strip_prefix('}'))
                    == Some(self.local())
            }
            None => tag == self.local(),
        }
    }

    /// `{namespace}name`, or `name` alone without one
    pub fn universal(self) -> String {
        match self.ns() {
            Some(ns) => format!("{{{ns}}}{}", self.local()),
            None => self.local().to_owned(),
        }
    }

    fn shared_ns(self) -> Option<Rc<str>> {
        self.ns.cloned()
    }

    fn local_at(self) -> usize {
        self.local
    }
}

/// An attribute of the element just begun, as ranges of the reader's `store`
struct Attr {
    ns: Option<Rc<str>>,
    name: Range<usize>,
    local: usize,
    value: Range<usize>,
}

/// An element's attributes in the order written, without those that declare namespaces
#[derive(Clone, Copy)]
pub struct Attrs<'a> {
    list: &'a [Attr],
    store: &'a str,
}

impl<'a> Attrs<'a> {
    pub fn len(self) -> usize {
        self.list.len()
    }

    pub fn is_empty(self) -> bool {
        self.list.is_empty()
    }

    pub fn iter(self) -> impl Iterator<Item = (Name<'a>, &'a str)> {
        let store = self.store;
        let of = move |r: &Range<usize>| store.get(r.clone()).unwrap_or_default();
        self.list
            .iter()
            .map(move |a| (Name::new(a.ns.as_ref(), of(&a.name), a.local), of(&a.value)))
    }

    /// The value of the attribute written `{namespace}name`, or `name` alone where it has none
    pub fn get(self, name: &str) -> Option<&'a str> {
        self.iter().find(|(n, _)| n.matches(name)).map(|(_, v)| v)
    }
}

pub enum Event<'a> {
    /// `at` is the place of its `<` among the file's bytes
    Start {
        name: Name<'a>,
        attrs: Attrs<'a>,
        at: u64,
    },
    /// A piece of text as expat hands it over: a line, a line end, a reference, a stretch of a CDATA section. `at` is
    /// the place of its first byte among the file's bytes.
    Text { text: Cow<'a, str>, at: u64 },
    /// `end` is the place after its last `>`
    End { name: Name<'a>, end: u64 },
}

/// The event that is next, before it borrows from the reader
enum Ready {
    Start(u64),
    Text(Range<usize>),
    Newline,
    Character(char),
    End(u64),
}

enum Stop {
    Halt(Halt),
    Error(XmlError),
}

impl From<Halt> for Stop {
    fn from(halt: Halt) -> Stop {
        Stop::Halt(halt)
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    Prolog,
    Content,
    Cdata,
    Epilog,
    Done,
}

/// An element not yet ended
struct Open {
    name: String,
    local: usize,
    ns: Option<Rc<str>>,
    /// How many namespaces had been declared before it
    bound: usize,
}

/// A place in the document as expat counts it
#[derive(Clone, Copy)]
struct Place {
    line: u32,
    column: u32,
    after_cr: bool,
}

impl Place {
    fn over(&mut self, text: &str) {
        for &b in text.as_bytes() {
            match b {
                b'\n' if self.after_cr => {}
                b'\n' | b'\r' => {
                    self.line = self.line.saturating_add(1);
                    self.column = 0;
                }
                // not a later byte of a character
                _ if b & 0xC0 != 0x80 => self.column = self.column.saturating_add(1),
                _ => {}
            }
            self.after_cr = b == b'\r';
        }
    }
}

/// Where one attribute's name, colon and value stand in its tag
struct Written {
    name: Range<usize>,
    colon: Option<usize>,
    value: Range<usize>,
}

pub struct Reader<R: io::Read> {
    source: Source<R>,
    rules: Rules,
    /// The text not yet dealt with begins at `pos`
    text: String,
    pos: usize,
    place: Place,
    /// Of `pos` among the file's bytes
    offset: u64,
    /// `offset` as it stood where the step now taken began
    begins: u64,
    started: bool,
    phase: Phase,
    order: Order,
    open: Vec<Open>,
    /// The bytes of the names in `open`
    open_names: usize,
    names: Namespaces,
    /// Read without namespaces
    as_written: bool,
    /// The latest run of text was cut short
    goes_on: bool,
    written: Vec<Written>,
    attrs: Vec<Attr>,
    store: String,
    /// The End of an element written `<a/>`, still to be given
    empty: Option<u64>,
    /// The innermost element has ended and goes at the next call
    ended: bool,
    /// Text already read and still to be given, in pieces
    rest: Range<usize>,
    failed: Option<XmlError>,
    /// What a document not refused for a DOCTYPE is refused for instead
    otherwise: Option<XmlError>,
}

impl<R: io::Read> Reader<R> {
    pub fn new(r: R, rules: Rules) -> Self {
        Reader {
            source: Source::new(r),
            rules,
            text: String::new(),
            pos: 0,
            place: Place {
                line: 1,
                column: 0,
                after_cr: false,
            },
            offset: 0,
            begins: 0,
            started: false,
            phase: Phase::Prolog,
            order: Order::new(),
            open: Vec::new(),
            open_names: 0,
            names: Namespaces::default(),
            as_written: false,
            goes_on: false,
            written: Vec::new(),
            attrs: Vec::new(),
            store: String::new(),
            empty: None,
            ended: false,
            rest: 0..0,
            failed: None,
            otherwise: None,
        }
    }

    /// Reads without namespaces, as expat does when told of none: every name is as the document writes it, colons and
    /// all, and `xmlns` is an attribute like any other. Read so, nothing waits for its end but a tag, a comment and the
    /// like: a long run of text comes in parts, and markup that is no element or text (a comment, an instruction, the
    /// marks of a CDATA section, each piece before the root) gives an empty text.
    #[must_use]
    pub fn names_as_written(mut self) -> Self {
        self.as_written = true;
        self
    }

    /// Notes what a DOCTYPE declares of the attributes of `element`, for [`Reader::attributes_declared`]
    #[must_use]
    pub fn watching(mut self, element: &'static str) -> Self {
        self.order.watch(element);
        self
    }

    /// Whether the DOCTYPE gives the watched element's attributes values or types, so that they say other than what is
    /// written
    pub fn attributes_declared(&self) -> bool {
        self.order.changes()
    }

    /// Whether the text just given is of a CDATA section
    pub fn in_cdata(&self) -> bool {
        self.phase == Phase::Cdata
    }

    /// Whether the run of the text just given goes on with the next
    pub fn goes_on(&self) -> bool {
        self.goes_on || !self.rest.is_empty()
    }

    /// The memory held for what has been read and not given up, in bytes: the text and bytes waiting, the element just
    /// begun and what is kept of those still open
    pub fn held(&self) -> usize {
        self.text.capacity()
            + self.source.held()
            + self.store.capacity()
            + self.attrs.capacity() * size_of::<Attr>()
            + self.written.capacity() * size_of::<Written>()
            + self.order.held()
            + self.open.capacity() * size_of::<Open>()
            + self.open_names
            + self.names.held()
    }

    /// How far the file has been dealt with, in its bytes: after an event, the place after it
    pub fn offset(&self) -> u64 {
        self.offset
    }

    /// The next event, or none at the document's end. After an error there is only that error.
    pub fn next<'r>(&'r mut self) -> Result<Option<Event<'r>>, XmlError> {
        if let Some(e) = self.failed {
            return Err(e);
        }
        let ready = match self.advance() {
            Ok(ready) => ready,
            Err(e) => {
                let e = self
                    .otherwise
                    .filter(|_| e != XmlError::Declared)
                    .unwrap_or(e);
                self.failed = Some(e);
                return Err(e);
            }
        };
        let named = self
            .open
            .last()
            .map(|open| (open.ns.as_ref(), open.name.as_str(), open.local));
        let begins = self.begins;
        Ok(match ready {
            None => None,
            Some(Ready::Text(range)) => Some(Event::Text {
                text: Cow::Borrowed(self.text.get(range).unwrap_or_default()),
                at: begins,
            }),
            Some(Ready::Newline) => Some(Event::Text {
                text: Cow::Borrowed("\n"),
                at: begins,
            }),
            Some(Ready::Character(c)) => Some(Event::Text {
                text: Cow::Owned(c.to_string()),
                at: begins,
            }),
            Some(Ready::Start(at)) => named.map(|(ns, qualified, local)| Event::Start {
                name: Name::new(ns, qualified, local),
                attrs: Attrs {
                    list: &self.attrs,
                    store: &self.store,
                },
                at,
            }),
            Some(Ready::End(end)) => named.map(|(ns, qualified, local)| Event::End {
                name: Name::new(ns, qualified, local),
                end,
            }),
        })
    }

    fn advance(&mut self) -> Result<Option<Ready>, XmlError> {
        if self.ended {
            self.ended = false;
            self.close();
        }
        self.begins = self.offset;
        if let Some(end) = self.empty.take() {
            self.ended = true;
            return Ok(Some(Ready::End(end)));
        }
        if !self.rest.is_empty() {
            return Ok(Some(self.piece()));
        }
        // only a run of text goes on
        self.goes_on = false;
        loop {
            if self.phase == Phase::Done {
                return Ok(None);
            }
            if self.pos >= self.text.len() && self.source.tail.is_some() {
                return self.finish().map(|()| None);
            }
            self.begins = self.offset;
            let halt = match self.step() {
                Ok(Some(ready)) => return Ok(Some(ready)),
                Ok(None) if self.as_written => return Ok(Some(Ready::Text(0..0))),
                Ok(None) => continue,
                Err(Stop::Error(e)) => return Err(e),
                Err(Stop::Halt(halt)) => halt,
            };
            let halt = match (halt, self.source.tail) {
                (Halt::Wants(at), Some(Tail::PartialChar)) => Halt::Bad(at),
                (Halt::Wants(_), _) => Halt::More,
                (other, _) => other,
            };
            match halt {
                // dealt with above
                Halt::Wants(_) => {}
                Halt::More => match self.source.tail {
                    None => self.refill()?,
                    Some(Tail::Bad) => {
                        return Err(self.broken(Expat::InvalidToken, self.text.len() - self.pos));
                    }
                    Some(Tail::PartialChar) => return Err(self.broken(Expat::PartialChar, 0)),
                    Some(Tail::Eof | Tail::Cut) if self.phase == Phase::Cdata => {
                        return Err(self.broken(Expat::UnclosedCdata, 0));
                    }
                    Some(Tail::Eof | Tail::Cut) => return Err(self.broken(Expat::UnclosedToken, 0)),
                },
                Halt::Bad(at) => return Err(self.broken(Expat::InvalidToken, at)),
                Halt::Fail(what, at) => return Err(self.broken(what, at)),
            }
        }
    }

    /// All the text has been dealt with and no more comes
    fn finish(&mut self) -> Result<(), XmlError> {
        let what = match self.source.tail {
            Some(Tail::Bad) => Expat::InvalidToken,
            Some(Tail::PartialChar) => Expat::PartialChar,
            Some(Tail::Cut) if self.phase != Phase::Cdata => Expat::UnclosedToken,
            Some(Tail::Eof | Tail::Cut) | None => match self.phase {
                Phase::Epilog | Phase::Done => {
                    self.phase = Phase::Done;
                    return Ok(());
                }
                Phase::Cdata => Expat::UnclosedCdata,
                Phase::Prolog | Phase::Content => Expat::NoElements,
            },
        };
        self.started();
        Err(self.broken(what, 0))
    }

    /// The error `what`, `at` bytes of text on from here
    fn broken(&self, what: Expat, at: usize) -> XmlError {
        let mut place = self.place;
        let rest = self.text.get(self.pos..).unwrap_or_default();
        place.over(rest.get(..at).unwrap_or(rest));
        XmlError::Broken {
            what,
            line: place.line,
            column: place.column,
        }
    }

    /// Takes account of a byte order mark, which expat counts as a character
    fn started(&mut self) {
        if !self.started {
            self.started = true;
            self.offset = self.source.mark;
            self.place.column = u32::from(self.source.mark > 0);
        }
    }

    fn refill(&mut self) -> Result<(), XmlError> {
        let waiting = self.text.len() - self.pos;
        if waiting > MAX_TOKEN {
            return Err(XmlError::TooMany);
        }
        self.text.drain(..self.pos);
        self.pos = 0;
        // asking for as much again as waits keeps what is read over again in proportion
        let want = waiting.min(MAX_TOKEN + 1 - waiting);
        self.source
            .fill(&mut self.text, want, MAX_TOKEN)
            .map_err(|_| XmlError::Io)?;
        self.started();
        Ok(())
    }

    /// Moves past `n` bytes of text
    fn pass(&mut self, n: usize) {
        let passed = self.text.get(self.pos..self.pos + n).unwrap_or_default();
        self.place.over(passed);
        self.offset = self
            .offset
            .saturating_add(self.source.encoding.file_len(passed));
        self.pos += n;
    }

    /// Whether the text left is all there is: expat looks past half a character at the end until it gets there
    fn at_end(&self) -> bool {
        matches!(self.source.tail, Some(Tail::Eof | Tail::Cut))
    }

    fn step(&mut self) -> Result<Option<Ready>, Stop> {
        if self.pos >= self.text.len() {
            return Err(Halt::More.into());
        }
        match self.phase {
            Phase::Prolog | Phase::Epilog => self.outside(),
            Phase::Content => self.content(),
            Phase::Cdata => self.cdata(),
            Phase::Done => Ok(None),
        }
    }

    /// One token before or after the document's element
    fn outside(&mut self) -> Result<Option<Ready>, Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        // expat takes an element to begin at `<` and the first byte of a character, before it looks at the rest
        if s == "<" && self.source.stopped_at_a_lead() {
            if self.phase == Phase::Epilog {
                return Err(Halt::Fail(Expat::Junk, 0).into());
            }
            if !self.order.element_may_begin() {
                return Err(Halt::Fail(Expat::Syntax, 0).into());
            }
        }
        let (mut token, n) = prolog::token(s, self.source.tail, self.as_written)?;
        // expat takes half a UTF-16 unit at the end into a token the end cuts off, which then spells no keyword
        let open_ended = matches!(
            token,
            Token::Name(_) | Token::Number(_) | Token::Literal(_) | Token::Pound(_)
        ) || matches!(token, Token::Punct(']' | ')'));
        if self.source.tail == Some(Tail::Cut) && n == s.len() && open_ended {
            self.source.tail = Some(Tail::Eof);
            token = match token {
                Token::Name(_) => Token::Name(""),
                Token::Pound(_) => Token::Pound(""),
                other => other,
            };
        }
        if self.phase == Phase::Epilog {
            if !matches!(token, Token::Space | Token::Comment | Token::Instruction) {
                return Err(Halt::Fail(Expat::Junk, 0).into());
            }
            self.pass(n);
            return Ok(None);
        }
        match token {
            Token::Element if self.order.element_may_begin() => self.phase = Phase::Content,
            Token::Element => return Err(Halt::Fail(Expat::Syntax, 0).into()),
            Token::Declaration => {
                if !self.order.at_start() {
                    return Err(Halt::Fail(Expat::MisplacedDeclaration, 0).into());
                }
                let named = xml_declaration(s.get(..n).unwrap_or_default())?;
                if let Some((name, at)) = named {
                    let encoding =
                        declared(self.source.encoding, &name).map_err(|why| match why {
                            Unread::Incorrect => {
                                Stop::Halt(Halt::Fail(Expat::IncorrectEncoding, at))
                            }
                            Unread::Refused => Stop::Halt(Halt::Fail(Expat::UnknownEncoding, at)),
                            Unread::Unknown => Stop::Error(XmlError::Encoding),
                            Unread::MultiByte => Stop::Error(XmlError::MultiByte),
                        })?;
                    // the declaration was read as the bytes before it were, and what follows is not yet read
                    self.pass(n);
                    // expat counts the place over again by the new encoding: a byte to a column
                    let bytewise = matches!(
                        encoding,
                        Encoding::Latin1 | Encoding::Ascii | Encoding::Table(..)
                    );
                    if bytewise && self.source.encoding != encoding && self.place.line == 1 {
                        self.place.column = u32::try_from(self.offset).unwrap_or(u32::MAX);
                    }
                    self.source.encoding = encoding;
                } else {
                    self.pass(n);
                }
                self.order.started();
            }
            _ => {
                let refuse = self.rules.doctype == Doctype::Refuse;
                match self.order.next(
                    token,
                    s.get(..n).unwrap_or_default(),
                    refuse,
                    self.rules.depth,
                )? {
                    Step::On => self.pass(n),
                    Step::Refused => return Err(Stop::Error(XmlError::Declared)),
                    Step::TooDeep => return Err(Stop::Error(XmlError::TooDeep)),
                    Step::OddName => {
                        self.otherwise = Some(self.broken(Expat::Syntax, 0));
                        self.pass(n);
                    }
                }
            }
        }
        Ok(None)
    }

    fn content(&mut self) -> Result<Option<Ready>, Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        let mut c = Cursor::new(s);
        let first = c.need()?;
        c.bump(first);
        match first {
            '<' => match c.need()? {
                '/' => self.end_tag().map(Some),
                '!' => {
                    c.at += 1;
                    if c.eat('-')? {
                        if !c.eat('-')? {
                            return Err(Halt::Bad(c.at).into());
                        }
                        c.comment()?;
                    } else {
                        // expat waits for all of `[CDATA[` before it looks at it
                        // 24 bytes of text hold six characters, however the file writes them
                        if c.need()? == '[' && s.len() - c.at < 25 {
                            let encoding = self.source.encoding;
                            let after = s.get(c.at + 1..).unwrap_or_default();
                            let there = encoding
                                .file_len(after)
                                .saturating_add(self.source.waiting());
                            if there < if encoding.wide() { 12 } else { 6 } {
                                return Err(match self.source.tail {
                                    None => Halt::More,
                                    Some(_) => Halt::Fail(Expat::UnclosedToken, 0),
                                }
                                .into());
                            }
                        }
                        c.word("[CDATA[")?;
                        self.phase = Phase::Cdata;
                    }
                    let n = c.at;
                    self.pass(n);
                    Ok(None)
                }
                '?' => {
                    c.at += 1;
                    if c.instruction(self.as_written)? {
                        return Err(Halt::Fail(Expat::MisplacedDeclaration, 0).into());
                    }
                    let n = c.at;
                    self.pass(n);
                    Ok(None)
                }
                _ => self.start_tag().map(Some),
            },
            '&' => {
                let name = c.reference()?;
                let character = scan::referred(name, 0, 0)?;
                let n = c.at;
                self.pass(n);
                Ok(Some(Ready::Character(character)))
            }
            '\r' | '\n' => self.line_end(first).map(Some),
            _ => self.run(false).map(Some),
        }
    }

    fn cdata(&mut self) -> Result<Option<Ready>, Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        let c = Cursor::new(s);
        let first = c.need()?;
        if s.starts_with("]]>") {
            self.pass(3);
            self.phase = Phase::Content;
            return Ok(None);
        }
        // what may yet turn out to be the section's end
        if matches!(s, "]" | "]]" | "\r") && (self.source.tail.is_none() || self.at_end()) {
            return Err(Halt::More.into());
        }
        match first {
            '\r' | '\n' => self.line_end(first).map(Some),
            _ => self.run(true).map(Some),
        }
    }

    /// A line end, which is one piece however it is written
    fn line_end(&mut self, first: char) -> Result<Ready, Stop> {
        if first == '\n' {
            self.pass(1);
            return Ok(Ready::Newline);
        }
        match self.text.as_bytes().get(self.pos + 1) {
            Some(b'\n') => self.pass(2),
            Some(_) => self.pass(1),
            None => match self.source.tail {
                None => return Err(Halt::More.into()),
                // the file's last byte: the place stays before it
                Some(Tail::Eof | Tail::Cut) => {
                    self.pos += 1;
                    // expat passes over half a UTF-16 unit after it
                    self.source.tail = Some(Tail::Eof);
                }
                Some(_) => self.pass(1),
            },
        }
        Ok(Ready::Newline)
    }

    /// A stretch of text up to what ends it: markup, a reference, a line end, or in a CDATA section a `]`
    fn run(&mut self, cdata: bool) -> Result<Ready, Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        let b = s.as_bytes();
        // a CDATA section's run may begin with a `]` that doesn't end it
        let mut at = usize::from(cdata && b.first() == Some(&b']'));
        loop {
            let found = b.get(at..).unwrap_or_default().iter().position(|&x| {
                matches!(x, b']' | b'\r' | b'\n' | 0xEF)
                    || (x < 0x20 && x != b'\t')
                    || (!cdata && matches!(x, b'<' | b'&'))
            });
            let Some(found) = found else {
                if self.source.tail.is_none() {
                    // nothing in the rest ends a run, so the next part begins where this one stops
                    self.goes_on = self.as_written && b.len() >= PART;
                    if !self.goes_on {
                        return Err(Halt::More.into());
                    }
                }
                at = b.len();
                break;
            };
            at += found;
            match b.get(at) {
                Some(0xEF) => match s.get(at..).and_then(|rest| rest.chars().next()) {
                    Some(c) if is_char(c) => at += c.len_utf8(),
                    _ => break,
                },
                Some(b']') if !cdata => {
                    let rest = s.get(at..).unwrap_or_default();
                    if rest.starts_with("]]>") {
                        return Err(Halt::Bad(at + 2).into());
                    }
                    if matches!(rest, "]" | "]]") {
                        match self.source.tail {
                            None => {
                                self.goes_on = self.as_written && at >= PART;
                                if !self.goes_on {
                                    return Err(Halt::More.into());
                                }
                                break;
                            }
                            // at the file's end these are a piece of their own
                            Some(Tail::Eof | Tail::Cut) => {
                                if at == 0 {
                                    self.source.tail = Some(Tail::Eof);
                                    at = rest.len();
                                }
                                break;
                            }
                            Some(_) => {}
                        }
                    }
                    at += 1;
                }
                _ => break,
            }
        }
        if at == 0 {
            return Err(Halt::Bad(0).into());
        }
        self.rest = self.pos..self.pos + at;
        Ok(self.piece())
    }

    /// The next piece of the run of text at `rest`
    fn piece(&mut self) -> Ready {
        let from = self.rest.start;
        let mut n = self.rest.len();
        if !self.source.encoding.as_it_stands() && n > CONVERTED {
            n = CONVERTED;
            while n > 0 && !self.text.is_char_boundary(from + n) {
                n -= 1;
            }
        }
        self.pass(n);
        self.rest.start = from + n;
        Ready::Text(from..from + n)
    }

    fn end_tag(&mut self) -> Result<Ready, Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        let mut c = Cursor { s, at: 2 };
        // an end tag is only held against its start: its colons are not looked at
        if self.as_written {
            c.written_name()?;
        } else {
            c.name_start()?;
            loop {
                c.name_rest();
                if c.need()? != ':' {
                    break;
                }
                c.bump(':');
            }
        }
        let name = s.get(2..c.at).unwrap_or_default();
        c.spaces();
        if !c.eat('>')? {
            return Err(Halt::Bad(c.at).into());
        }
        if self.open.last().is_none_or(|open| open.name != name) {
            return Err(Halt::Fail(Expat::TagMismatch, 2).into());
        }
        let n = c.at;
        self.pass(n);
        self.ended = true;
        if self.open.len() == 1 {
            self.phase = Phase::Epilog;
        }
        Ok(Ready::End(self.offset))
    }

    /// Finds a start tag's parts: where its name ends and its colon stands, and whether it ends with `/>`
    fn scan_tag(&mut self) -> Result<(usize, Option<usize>, bool, usize), Stop> {
        let Rules {
            attributes,
            name_bytes,
            ..
        } = self.rules;
        let long = |n: usize| u64::try_from(n).unwrap_or(u64::MAX) > name_bytes;
        let as_written = self.as_written;
        let name_of = |c: &mut Cursor| {
            if as_written {
                c.written_name().map(|end| (end, None))
            } else {
                c.name()
            }
        };
        let s = self.text.get(self.pos..).unwrap_or_default();
        let mut c = Cursor { s, at: 1 };
        self.written.clear();
        let (name_end, colon) = name_of(&mut c)?;
        if long(name_end - 1) {
            return Err(Stop::Error(XmlError::TooMany));
        }
        let mut spaced = c.spaces();
        loop {
            // a name may follow only a space
            let next = if spaced { c.need()? } else { c.ascii()? };
            if next == '>' {
                return Ok((name_end, colon, false, c.at + 1));
            }
            if next == '/' {
                c.at += 1;
                if !c.eat('>')? {
                    return Err(Halt::Bad(c.at).into());
                }
                return Ok((name_end, colon, true, c.at));
            }
            if !spaced {
                return Err(Halt::Bad(c.at).into());
            }
            let from = c.at;
            let (end, colon) = name_of(&mut c)?;
            if long(end - from) {
                return Err(Stop::Error(XmlError::TooMany));
            }
            if u64::try_from(self.written.len()).unwrap_or(u64::MAX) >= attributes {
                return Err(Stop::Error(XmlError::TooMany));
            }
            c.spaces();
            if !c.eat('=')? {
                return Err(Halt::Bad(c.at).into());
            }
            c.spaces();
            let quote = c.ascii()?;
            if quote != '"' && quote != '\'' {
                return Err(Halt::Bad(c.at).into());
            }
            c.at += 1;
            let value = c.at;
            loop {
                match c.take()? {
                    next if next == quote => break,
                    '<' => return Err(Halt::Bad(c.at - 1).into()),
                    '&' => {
                        c.reference()?;
                    }
                    _ => {}
                }
            }
            self.written.push(Written {
                name: from..end,
                colon,
                value: value..c.at - 1,
            });
            spaced = c.spaces();
        }
    }

    fn start_tag(&mut self) -> Result<Ready, Stop> {
        let (name_end, colon, empty, n) = self.scan_tag()?;
        let bound = self.names.bound.len();
        self.attributes()?;
        let s = self.text.get(self.pos..).unwrap_or_default();
        let name = s.get(1..name_end).unwrap_or_default();
        let local = colon.unwrap_or(0);
        let prefix = name.get(..local.saturating_sub(1)).unwrap_or_default();
        let ns = self.names.resolve(prefix);
        if !prefix.is_empty() && ns.is_none() {
            return Err(Halt::Fail(Expat::UnboundPrefix, 0).into());
        }
        // after everything the tag itself can be refused for
        if u32::try_from(self.open.len()).unwrap_or(u32::MAX) >= self.rules.depth {
            return Err(Stop::Error(XmlError::TooDeep));
        }
        let name = name.to_owned();
        self.open_names += name.capacity();
        self.open.push(Open {
            name,
            local,
            ns,
            bound,
        });
        let at = self.offset;
        self.pass(n);
        if empty {
            self.empty = Some(self.offset);
            if self.open.len() == 1 {
                self.phase = Phase::Epilog;
            }
        }
        Ok(Ready::Start(at))
    }

    /// Takes the attributes of the tag just scanned in order: each name once, its value, and the namespace it
    /// declares; then the namespace of each
    fn attributes(&mut self) -> Result<(), Stop> {
        let s = self.text.get(self.pos..).unwrap_or_default();
        self.attrs.clear();
        self.store.clear();
        let written = std::mem::take(&mut self.written);
        // a few are compared with each other, more are looked up
        let many = written.len() > 8;
        let mut seen: HashSet<&str> = HashSet::with_capacity(if many { written.len() } else { 0 });
        let mut declarations = Vec::new();
        for (i, w) in written.iter().enumerate() {
            let name = s.get(w.name.clone()).unwrap_or_default();
            let again = if many {
                !seen.insert(name)
            } else {
                written
                    .iter()
                    .take(i)
                    .any(|other| s.get(other.name.clone()) == Some(name))
            };
            if again {
                return Err(Halt::Fail(Expat::DuplicateAttribute, w.name.start).into());
            }
            let value = s.get(w.value.clone()).unwrap_or_default();
            let from = self.store.len();
            normalize(value, w.value.start, Some(0), &mut self.store)?;
            let to = self.store.len();
            let prefix = match w.colon {
                _ if self.as_written => None,
                None if name == "xmlns" => Some(""),
                Some(_) => name.strip_prefix("xmlns:"),
                None => None,
            };
            if let Some(prefix) = prefix {
                declarations.push(prefix);
                let uri = self.store.get(from..to).unwrap_or_default().to_owned();
                self.names.declare(prefix, &uri, &self.rules)?;
                self.store.truncate(from);
                continue;
            }
            let local = w.colon.map_or(0, |colon| colon + 1 - w.name.start);
            let named = self.store.len();
            self.store.push_str(name);
            self.attrs.push(Attr {
                ns: None,
                name: named..self.store.len(),
                local,
                value: from..to,
            });
        }
        let mut attrs = std::mem::take(&mut self.attrs);
        let mut expanded = HashSet::new();
        for attr in &mut attrs {
            let name = self.store.get(attr.name.clone()).unwrap_or_default();
            if attr.local == 0 {
                continue;
            }
            let (prefix, local) = name.split_at_checked(attr.local).unwrap_or_default();
            let Some(ns) = self
                .names
                .resolve(prefix.strip_suffix(':').unwrap_or_default())
            else {
                return Err(Halt::Fail(Expat::UnboundPrefix, 0).into());
            };
            // one copy of each namespace is kept, so its address stands for it
            if !expanded.insert((Rc::as_ptr(&ns).cast::<u8>(), local)) {
                return Err(Halt::Fail(Expat::DuplicateAttribute, 0).into());
            }
            attr.ns = Some(ns);
        }
        drop(expanded);
        self.attrs = attrs;
        self.written = written;
        Ok(())
    }

    /// Lets go of the innermost element and what it declared
    fn close(&mut self) {
        if let Some(open) = self.open.pop() {
            self.open_names -= open.name.capacity();
            self.names.back_to(open.bound);
        }
    }
}

/// The namespaces declared by the elements still open
#[derive(Default)]
struct Namespaces {
    /// What each prefix stands for, the newest last
    bindings: HashMap<String, Vec<Option<Rc<str>>>>,
    /// The prefixes declared, in order
    bound: Vec<String>,
    /// One copy of each namespace in use, and how many declarations use it
    uris: HashMap<Rc<str>, usize>,
    /// The bytes of each prefix in `bound` and of each namespace in `uris`
    bytes: u64,
    /// The memory for those, in bytes
    held: usize,
}

impl Namespaces {
    fn held(&self) -> usize {
        self.held
    }

    fn resolve(&self, prefix: &str) -> Option<Rc<str>> {
        match self.bindings.get(prefix).and_then(|uris| uris.last()) {
            Some(uri) => uri.clone(),
            None if prefix == "xml" => Some(Rc::from(XML_NS)),
            None => None,
        }
    }

    /// `xmlns:prefix="uri"`, or `xmlns="uri"` for an empty prefix
    fn declare(&mut self, prefix: &str, uri: &str, rules: &Rules) -> Result<(), Stop> {
        let fail = |what| Err(Halt::Fail(what, 0).into());
        if uri.is_empty() && !prefix.is_empty() {
            return fail(Expat::UndeclaringPrefix);
        }
        if prefix == "xmlns" {
            return fail(Expat::ReservedXmlns);
        }
        // expat joins a namespace and a name with `}`, and so takes none that holds it
        if uri.contains('}') {
            return fail(Expat::Syntax);
        }
        if prefix == "xml" && uri != XML_NS {
            return fail(Expat::ReservedXml);
        }
        if (prefix != "xml" && uri == XML_NS) || uri == XMLNS_NS {
            return fail(Expat::ReservedNamespace);
        }
        let kept = self.uris.get_key_value(uri).map(|(kept, _)| kept);
        let new = kept.is_none() && !uri.is_empty();
        let more = prefix.len() + if new { uri.len() } else { 0 };
        let bytes = self
            .bytes
            .saturating_add(u64::try_from(more).unwrap_or(u64::MAX));
        if u64::try_from(self.bound.len()).unwrap_or(u64::MAX) >= rules.namespaces
            || bytes > rules.namespace_bytes
        {
            return Err(Stop::Error(XmlError::TooMany));
        }
        let uri = (!uri.is_empty()).then(|| kept.map_or_else(|| Rc::from(uri), Rc::clone));
        self.bytes = bytes;
        self.held += 4 * prefix.len() + 128;
        if let Some(uri) = &uri {
            if new {
                self.held += uri.len() + 64;
            }
            *self.uris.entry(Rc::clone(uri)).or_insert(0) += 1;
        }
        self.bindings
            .entry(prefix.to_owned())
            .or_default()
            .push(uri);
        self.bound.push(prefix.to_owned());
        Ok(())
    }

    /// Lets go of the declarations after the first `kept`
    fn back_to(&mut self, kept: usize) {
        while self.bound.len() > kept {
            let Some(prefix) = self.bound.pop() else {
                break;
            };
            self.bytes -= u64::try_from(prefix.len()).unwrap_or(u64::MAX);
            self.held -= 4 * prefix.len() + 128;
            let Some(uris) = self.bindings.get_mut(&prefix) else {
                continue;
            };
            let uri = uris.pop().flatten();
            if uris.is_empty() {
                self.bindings.remove(&prefix);
            }
            let Some(uri) = uri else {
                continue;
            };
            if let Some(uses) = self.uris.get_mut(&uri) {
                *uses -= 1;
                if *uses == 0 {
                    self.bytes -= u64::try_from(uri.len()).unwrap_or(u64::MAX);
                    self.held -= uri.len() + 64;
                    self.uris.remove(&uri);
                }
            }
        }
    }
}

/// Where a declaration's name and value stand
type Pseudo = (Range<usize>, Range<usize>);

/// `<?xml version="..." encoding="..." standalone="..."?>` as expat takes it: the encoding named, and where
fn xml_declaration(tag: &str) -> Result<Option<(String, usize)>, Halt> {
    let bad = |at| Err(Halt::Fail(Expat::XmlDeclaration, at));
    let end = tag.len().saturating_sub(2);
    let body = tag.get(..end).unwrap_or_default();
    let mut c = Cursor { s: body, at: 5 };
    // the next `name="value"`, if there is one: where the name and the value stand
    let next = |c: &mut Cursor| -> Result<Option<Pseudo>, Halt> {
        if c.at >= end {
            return Ok(None);
        }
        if !c.spaces() {
            return bad(c.at).map(|()| None);
        }
        if c.at >= end {
            return Ok(None);
        }
        let name = c.at;
        while let Some(x) = c
            .peek()
            .filter(|&x| x.is_ascii() && x != '=' && !is_space(x))
        {
            c.bump(x);
        }
        let named = name..c.at;
        c.spaces();
        if c.peek() != Some('=') || named.is_empty() {
            return bad(c.at).map(|()| None);
        }
        c.at += 1;
        c.spaces();
        let Some(quote @ ('"' | '\'')) = c.peek() else {
            return bad(c.at).map(|()| None);
        };
        c.at += 1;
        let value = c.at;
        while c.peek() != Some(quote) {
            match c.peek() {
                Some(x) if x.is_ascii_alphanumeric() || matches!(x, '.' | '-' | '_') => c.at += 1,
                _ => return bad(c.at).map(|()| None),
            }
        }
        c.at += 1;
        Ok(Some((named, value..c.at - 1)))
    };
    let text = |r: &Range<usize>| body.get(r.clone()).unwrap_or_default();
    // expat points at where the reading of the name and value began, when that reading fails
    let mut part = next(&mut c)?;
    match &part {
        Some((name, value)) if text(name) == "version" => {
            let minor = text(value).strip_prefix("1.");
            if !minor.is_some_and(|m| !m.is_empty() && m.bytes().all(|b| b.is_ascii_digit())) {
                return bad(value.start).map(|()| None);
            }
        }
        Some((name, _)) => return bad(name.start).map(|()| None),
        // nothing there: where it was looked for
        None => return bad(5).map(|()| None),
    }
    part = next(&mut c)?;
    let mut encoding = None;
    if let Some((name, value)) = &part
        && text(name) == "encoding"
    {
        if !text(value).starts_with(|x: char| x.is_ascii_alphabetic()) {
            return bad(value.start).map(|()| None);
        }
        encoding = Some((text(value).to_owned(), value.start));
        part = next(&mut c)?;
    }
    if let Some((name, value)) = part {
        if text(&name) != "standalone" {
            return bad(name.start).map(|()| None);
        }
        if !matches!(text(&value), "yes" | "no") {
            return bad(value.start).map(|()| None);
        }
        c.spaces();
        if c.at != end {
            return bad(c.at).map(|()| None);
        }
    }
    Ok(encoding)
}
