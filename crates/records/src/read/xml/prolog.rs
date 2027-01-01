//! What stands before and after the document's element: its tokens, and the order a DOCTYPE's parts come in

use std::collections::HashSet;

use super::Expat;
use super::scan::{Cursor, Halt, is_space, normalize};
use super::source::Tail;
use crate::read::xml_names::{is_name, is_name_start};

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Token<'a> {
    Space,
    Declaration,
    Instruction,
    Comment,
    /// `<!` and a word
    Open(&'a str),
    /// The `<` of an element
    Element,
    /// What is between the quotes
    Literal(&'a str),
    Name(&'a str),
    /// A name with `?`, `*` or `+` after it
    Counted,
    /// A word that is no name
    Number(&'a str),
    Pound(&'a str),
    Percent,
    /// `%name;`
    Reference,
    Punct(char),
    /// `)` with `?`, `*` or `+` after it
    CountedClose,
    /// `<![` or `]]>`
    Section,
}

/// The token `s` begins with, and its length. `tail` says why no text follows `s`, if none does.
pub(super) fn token(
    s: &str,
    tail: Option<Tail>,
    as_written: bool,
) -> Result<(Token<'_>, usize), Halt> {
    let end = matches!(tail, Some(Tail::Eof | Tail::Cut));
    let partial = tail == Some(Tail::PartialChar);
    let mut c = Cursor::new(s);
    let first = c.need()?;
    c.bump(first);
    // whether the token may end where the text does
    let ends = |c: &Cursor| c.peek().is_none() && end;
    let found = match first {
        '"' | '\'' => {
            while c.need()? != first {
                let next = c.need()?;
                c.bump(next);
            }
            let inside = c.s.get(1..c.at).unwrap_or_default();
            c.at += 1;
            if partial && c.peek().is_none() {
                return Err(Halt::Bad(c.at));
            }
            if !ends(&c) {
                let next = c.need()?;
                if !(is_space(next) || matches!(next, '>' | '%' | '[')) {
                    return Err(Halt::Bad(c.at));
                }
            }
            Token::Literal(inside)
        }
        // past ASCII the element's own reading judges it, whatever the character
        '<' if c.peek().is_some_and(|next| !next.is_ascii()) => return Ok((Token::Element, 0)),
        '<' => match c.need()? {
            '?' => {
                c.at += 1;
                if c.instruction(as_written)? {
                    Token::Declaration
                } else {
                    Token::Instruction
                }
            }
            '!' => {
                c.at += 1;
                declaration(&mut c)?
            }
            next if is_name_start(next) || (as_written && next == ':') => {
                return Ok((Token::Element, 0));
            }
            _ => return Err(Halt::Bad(c.at)),
        },
        ' ' | '\t' | '\r' | '\n' => {
            c.spaces();
            Token::Space
        }
        '%' => {
            let next = c.need()?;
            if is_space(next) || next == '%' {
                Token::Percent
            } else {
                c.plain_name()?;
                if !c.eat(';')? {
                    return Err(Halt::Bad(c.at));
                }
                Token::Reference
            }
        }
        ',' | '|' | '[' | '>' | '(' => Token::Punct(first),
        ']' => {
            let rest = c.s.get(c.at..).unwrap_or_default();
            if matches!(rest, "" | "]") && tail.is_none() {
                return Err(Halt::More);
            }
            // `]]` wants a third character even at the end
            if rest == "]" && end {
                return Err(Halt::Wants(c.at + 1));
            }
            if rest.starts_with("]>") {
                c.at += 2;
                Token::Section
            } else {
                Token::Punct(']')
            }
        }
        ')' => {
            if partial && c.peek().is_none() {
                return Err(Halt::Bad(c.at));
            }
            if ends(&c) {
                Token::Punct(')')
            } else {
                match c.need()? {
                    '*' | '?' | '+' => {
                        c.at += 1;
                        Token::CountedClose
                    }
                    next if is_space(next) || matches!(next, '>' | ',' | '|' | ')') => {
                        Token::Punct(')')
                    }
                    _ => return Err(Halt::Bad(c.at)),
                }
            }
        }
        '#' => {
            c.name_start()?;
            c.name_rest();
            let word = c.s.get(1..c.at).unwrap_or_default();
            if !ends(&c) {
                let next = c.need()?;
                if !(is_space(next) || matches!(next, ')' | '>' | '%' | '|')) {
                    return Err(Halt::Bad(c.at));
                }
            }
            Token::Pound(word)
        }
        _ if is_name(first) || first == ':' => {
            let mut name = is_name_start(first) || (as_written && first == ':');
            let mut colon = first == ':';
            while let Some(next) = c.peek().filter(|&n| is_name(n) || n == ':') {
                c.bump(next);
                if next != ':' || as_written {
                    continue;
                }
                // a name has one colon, with a name's character after it
                if name && !colon && c.peek().is_none() {
                    return Err(Halt::More);
                }
                name = name && !colon && c.peek().is_some_and(is_name);
                colon = true;
            }
            let word = c.s.get(..c.at).unwrap_or_default();
            let plain = if name {
                Token::Name(word)
            } else {
                Token::Number(word)
            };
            if ends(&c) {
                plain
            } else {
                match c.need()? {
                    '+' | '*' | '?' if name => {
                        c.at += 1;
                        Token::Counted
                    }
                    next if is_space(next) || matches!(next, '>' | ')' | ',' | '|' | '[' | '%') => {
                        plain
                    }
                    _ => return Err(Halt::Bad(c.at)),
                }
            }
        }
        _ => return Err(Halt::Bad(0)),
    };
    Ok((found, c.at))
}

/// From after `<!`
fn declaration<'a>(c: &mut Cursor<'a>) -> Result<Token<'a>, Halt> {
    let first = c.ascii()?;
    if first == '-' {
        c.at += 1;
        if !c.eat('-')? {
            return Err(Halt::Bad(c.at));
        }
        c.comment()?;
        return Ok(Token::Comment);
    }
    if first == '[' {
        c.at += 1;
        return Ok(Token::Section);
    }
    let from = c.at;
    // the word is of ASCII letters alone
    let word_char = |n: char| n.is_ascii_alphabetic() || n == '_';
    if !word_char(first) {
        return Err(Halt::Bad(c.at));
    }
    loop {
        let next = c.ascii()?;
        if word_char(next) {
            c.bump(next);
            continue;
        }
        let word = c.s.get(from..c.at).unwrap_or_default();
        if is_space(next) {
            return Ok(Token::Open(word));
        }
        if next == '%' {
            c.at += 1;
            let after = c.peek().ok_or(Halt::More)?;
            if is_space(after) || after == '%' {
                return Err(Halt::Bad(c.at - 1));
            }
            c.at -= 1;
            return Ok(Token::Open(word));
        }
        return Err(Halt::Bad(c.at));
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum At {
    /// Nothing yet, where the XML declaration may stand
    Start,
    Prolog,
    /// After `<!DOCTYPE`, its name, `PUBLIC`, its public id or `SYSTEM`, and what they name
    Doctype,
    Named,
    Public,
    System,
    Identified,
    Subset,
    SubsetDone,
    AfterDoctype,
    /// In `<!ELEMENT`
    Element,
    Content,
    Group,
    Mixed,
    MixedName,
    MixedMore,
    Child,
    AfterChild,
    /// In `<!ATTLIST`
    List,
    Attribute,
    Type,
    Choice,
    AfterChoice,
    Notations,
    Notation,
    AfterNotation,
    Default,
    Fixed,
    /// In `<!NOTATION`
    Declared,
    Kind,
    PublicId,
    SystemId,
    AfterPublicId,
    Close,
}

/// What a token does beside moving on
pub(super) enum Step {
    On,
    /// A DOCTYPE or an entity is declared, and the rules refuse it
    Refused,
    /// A content's groups are inside one another past the depth
    TooDeep,
    /// A DOCTYPE's name has a colon no namespace allows. The parser that looks for a DOCTYPE knows no namespaces:
    /// if it finds one the document is refused for that, and otherwise for this name.
    OddName,
}

/// What a DOCTYPE declares of one element's attributes that changes what they say
struct Watched {
    element: &'static str,
    /// The attributes declared so far: only the first declaration of one counts
    seen: HashSet<String>,
    /// The memory for their names
    held: usize,
    /// In an `<!ATTLIST` of the element
    here: bool,
    /// The attribute being declared counts: it is `type`, or another
    first: Option<bool>,
    changes: bool,
}

impl Watched {
    /// A token of a declaration, taken where `from` stood
    fn note(&mut self, from: At, token: Token<'_>) {
        match (from, token) {
            (At::List, Token::Name(name)) => self.here = name == self.element,
            (At::Attribute, Token::Name(name)) => {
                let first = self.here && !self.seen.contains(name);
                self.first = first.then_some(name == "type");
                if first {
                    self.held += name.len() + 2 * size_of::<String>();
                    self.seen.insert(name.to_owned());
                }
            }
            // another type than CDATA has spaces taken from its values
            (At::Type, token) => {
                self.changes |= self.first == Some(true) && token != Token::Name("CDATA");
            }
            (At::Default, Token::Pound("FIXED")) | (At::Default, Token::Literal(_)) => {
                self.changes |= self.first.is_some();
            }
            _ => {}
        }
    }
}

pub(super) struct Order {
    watched: Option<Box<Watched>>,
    at: At,
    /// For each group open in an element's content, what parts its members
    groups: Vec<Option<char>>,
}

impl Order {
    pub(super) fn new() -> Order {
        Order {
            watched: None,
            at: At::Start,
            groups: Vec::new(),
        }
    }

    pub(super) fn held(&self) -> usize {
        self.groups.capacity() * size_of::<Option<char>>()
            + self.watched.as_ref().map_or(0, |w| w.held)
    }

    /// Notes what is declared of the attributes of `element`
    pub(super) fn watch(&mut self, element: &'static str) {
        self.watched = Some(Box::new(Watched {
            element,
            seen: HashSet::new(),
            held: 0,
            here: false,
            first: None,
            changes: false,
        }));
    }

    /// Whether the watched element's attributes are declared to say other than what is written
    pub(super) fn changes(&self) -> bool {
        self.watched.as_ref().is_some_and(|w| w.changes)
    }

    pub(super) fn at_start(&self) -> bool {
        self.at == At::Start
    }

    /// The XML declaration, a byte order mark or nothing is behind
    pub(super) fn started(&mut self) {
        self.at = At::Prolog;
    }

    /// Whether the document's element may begin here
    pub(super) fn element_may_begin(&self) -> bool {
        matches!(self.at, At::Start | At::Prolog | At::AfterDoctype)
    }

    /// The next token, which stands first in `s`. `refuse` refuses a DOCTYPE; an entity is always refused.
    pub(super) fn next(
        &mut self,
        token: Token<'_>,
        s: &str,
        refuse: bool,
        depth: u32,
    ) -> Result<Step, Halt> {
        use At::{
            AfterChild, AfterChoice, AfterDoctype, AfterNotation, AfterPublicId, Attribute, Child,
            Choice, Close, Content, Declared, Default, Doctype, Element, Fixed, Group, Identified,
            Kind, List, Mixed, MixedMore, MixedName, Named, Notation, Notations, Prolog, Public,
            PublicId, Start, Subset, SubsetDone, System, SystemId, Type,
        };
        use Token::{
            Comment, Counted, CountedClose, Instruction, Literal, Name, Number, Open, Pound, Punct,
            Space,
        };
        let syntax = Err(Halt::Fail(Expat::Syntax, 0));
        if token == Space {
            if self.at == Start {
                self.at = Prolog;
            }
            return Ok(Step::On);
        }
        if matches!(token, Comment | Instruction) {
            return match self.at {
                Start => {
                    self.at = Prolog;
                    Ok(Step::On)
                }
                Prolog | Subset | AfterDoctype => Ok(Step::On),
                _ => syntax,
            };
        }
        if token == Token::Reference && self.at != Subset {
            return Err(Halt::Fail(Expat::ParameterEntity, 0));
        }
        if let (Doctype, Number(word)) = (self.at, token)
            && refuse
            && word.contains(':')
            && word.starts_with(|c| c == ':' || is_name_start(c))
        {
            self.at = Named;
            return Ok(Step::OddName);
        }
        let from = self.at;
        self.at = match (self.at, token) {
            (Start | Prolog, Open("DOCTYPE")) => Doctype,
            (Doctype, Name(_)) => Named,
            (Named, Name("SYSTEM")) => System,
            (Named, Name("PUBLIC")) => Public,
            (Named | Identified, Punct('[')) if refuse => return Ok(Step::Refused),
            (Named | Identified, Punct('>')) if refuse => return Ok(Step::Refused),
            (Named | Identified, Punct('[')) => Subset,
            (Named | Identified | SubsetDone, Punct('>')) => AfterDoctype,
            (Public, Literal(id)) => {
                public_id(id, s)?;
                System
            }
            (System, Literal(_)) => Identified,
            (Subset, Open("ENTITY")) | (Subset, Token::Reference) => return Ok(Step::Refused),
            (Subset, Open("ELEMENT")) => Element,
            (Subset, Open("ATTLIST")) => List,
            (Subset, Open("NOTATION")) => Declared,
            (Subset, Punct(']')) => SubsetDone,

            (Element, Name(_)) => Content,
            (Content, Name("EMPTY" | "ANY")) => Close,
            (Content, Punct('(')) => {
                self.groups.clear();
                self.groups.push(None);
                Group
            }
            (Group, Pound("PCDATA")) => Mixed,
            (Group | Child, Punct('(')) => {
                if self.groups.len() >= usize::try_from(depth).unwrap_or(usize::MAX) {
                    return Ok(Step::TooDeep);
                }
                self.groups.push(None);
                Child
            }
            (Group | Child, Name(_) | Counted) => AfterChild,
            (Mixed, Punct(')')) | (Mixed | MixedMore, CountedClose)
                if s.starts_with(")*") || s == ")" =>
            {
                Close
            }
            (Mixed, Punct(')')) => Close,
            (Mixed | MixedMore, Punct('|')) => MixedName,
            (MixedName, Name(_)) => MixedMore,
            (AfterChild, Punct(')') | CountedClose) => {
                self.groups.pop();
                if self.groups.is_empty() {
                    Close
                } else {
                    AfterChild
                }
            }
            (AfterChild, Punct(part @ (',' | '|'))) => match self.groups.last_mut() {
                Some(was) if was.is_none_or(|was| was == part) => {
                    *was = Some(part);
                    Child
                }
                _ => return syntax,
            },

            (List, Name(_)) => Attribute,
            (Attribute, Punct('>')) => Subset,
            (Attribute, Name(_)) => Type,
            (
                Type,
                Name(
                    "CDATA" | "ID" | "IDREF" | "IDREFS" | "ENTITY" | "ENTITIES" | "NMTOKEN"
                    | "NMTOKENS",
                ),
            ) => Default,
            (Type, Name("NOTATION")) => Notations,
            (Type | AfterChoice, Punct('(')) if self.at == Type => Choice,
            (Choice, Name(_) | Number(_)) => AfterChoice,
            (AfterChoice, Punct('|')) => Choice,
            (AfterChoice | AfterNotation, Punct(')')) => Default,
            (Notations, Punct('(')) => Notation,
            (Notation, Name(_)) => AfterNotation,
            (AfterNotation, Punct('|')) => Notation,
            (Default, Pound("IMPLIED" | "REQUIRED")) => Attribute,
            (Default, Pound("FIXED")) => Fixed,
            (Default | Fixed, Literal(value)) => {
                // checked as expat checks it, and then left: no default is given to an element
                let mut unused = String::new();
                normalize(value, 1, Some(0), &mut unused).map_err(|halt| match halt {
                    // a reference the value cuts short: said where it begins
                    Halt::More | Halt::Wants(_) => {
                        Halt::Bad(1 + value.rfind('&').unwrap_or_default())
                    }
                    other => other,
                })?;
                Attribute
            }

            (Declared, Name(word)) if !word.contains(':') => Kind,
            (Kind, Name("SYSTEM")) => SystemId,
            (Kind, Name("PUBLIC")) => PublicId,
            (PublicId, Literal(id)) => {
                public_id(id, s)?;
                AfterPublicId
            }
            (SystemId | AfterPublicId, Literal(_)) => Close,
            (AfterPublicId | Close, Punct('>')) => Subset,
            _ => return syntax,
        };
        if let Some(watched) = &mut self.watched {
            watched.note(from, token);
        }
        Ok(Step::On)
    }
}

/// `id` stands after the quote that begins `s`
fn public_id(id: &str, s: &str) -> Result<(), Halt> {
    let allowed = |c: char| c.is_ascii_alphanumeric() || " \r\n-'()+,./:=?;!*#@$_%".contains(c);
    match id.char_indices().find(|&(_, c)| !allowed(c)) {
        Some((at, _)) if s.len() > at => Err(Halt::Fail(Expat::PublicId, at + 1)),
        _ => Ok(()),
    }
}
