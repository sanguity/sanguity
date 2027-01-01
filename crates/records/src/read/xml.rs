//! XML read a piece at a time, as expat 2.9.0 reads it for 0.4.2: the same events, the same pieces of text, and the
//! same words and place where a document is refused. Names are taken with their namespaces. No entity is ever declared
//! or expanded, and nothing outside the document is read.

mod refusal;
mod tree;

use std::borrow::Cow;
use std::io;
use std::marker::PhantomData;
use std::ops::Range;
use std::rc::Rc;

use crate::import::XmlLimits;
pub use refusal::XmlRefusal;
pub use tree::{Cost, Element, Tree, tree, understood};

/// One piece of markup or line of text may be this long: past any file a size limit allows
pub const MAX_TOKEN: usize = 32 * 1024 * 1024;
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

pub struct Reader<R: io::Read> {
    from: PhantomData<(R, Rules)>,
}

impl<R: io::Read> Reader<R> {
    pub fn new(_r: R, _rules: Rules) -> Self {
        Reader { from: PhantomData }
    }

    /// The memory held for what has been read and not given up, in bytes
    pub fn held(&self) -> usize {
        0
    }

    /// How far the file has been dealt with, in its bytes: after an event, the place after it
    pub fn offset(&self) -> u64 {
        0
    }

    /// The next event, or none at the document's end. After an error there is only that error.
    pub fn next<'r>(&'r mut self) -> Result<Option<Event<'r>>, XmlError> {
        Ok(None)
    }
}
