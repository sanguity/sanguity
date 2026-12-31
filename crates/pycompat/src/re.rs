//! Python 3.12's `re` for `str`: a pattern is read as `re` reads it, written again for `fancy-regex` with every class
//! spelled out as Unicode 15.0 has it, and matched with a limit on its steps. A match is Python's, or there is an
//! error: a construct whose meaning isn't known to be the same is refused ([`ReError::Unsupported`]), and a search
//! that is given up says so ([`ReError::TooManySteps`]). Neither is "no match".
//!
//! Spans are in bytes. What is scanned one match after another (`find_iter`, `find_all`, `split`, `sub`) follows
//! Python's rule for empty matches: after one, another may start at the same place only if it isn't empty.
//!
//! The limit is on the steps one search takes *back*, about 1,000,000 and 16 for each byte of text, at most
//! 33,000,000. It isn't a limit on time. A pattern with `\b`, `$` or a lookaround pays at each place it is tried, and
//! what happens inside a possessive repeat, an atomic group or a simple lookahead is not counted: `\s*+x` searched
//! over tens of thousands of spaces takes seconds to minutes and gives no error. Each branch of an alternation costs
//! steps of its own, so a long list of words is given up on a shorter text. Nor is a whole scan limited: `find_iter`, `split` and `sub` have the limit for each match.
//!
//! What this isn't for, to be ported by hand:
//! - a pattern searched over text of a million characters and more that keeps a way back for every one of them
//!   (`plainwords.py`'s `_KEPT.sub`, on a picture kept in HTML): the engine's own stack ends the search;
//! - a pattern built from names found in the text (`phone_review.py`'s two substitutions of file names), which may
//!   be past any limit on size.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt::{self, Write as _};
use std::sync::OnceLock;

use fancy_regex::{RegexBuilder, RegexInput};

use crate::unicode::{Major, is_assigned};
use crate::unicode_tables::{DECIMAL, MAJOR};

/// The steps one search may take back before it is given up, by the length of its text in bytes: (longest text,
/// steps). About 1,000,000 and 16 a byte; the last is the most for any text.
const TIERS: [(usize, usize); 4] = [
    (62_500, 2_000_000),
    (250_000, 5_000_000),
    (1_000_000, 17_000_000),
    (usize::MAX, 33_000_000),
];
/// The longest pattern read, in characters
const LONGEST: usize = 50_000;
/// How deep groups may be in each other
const DEEPEST: usize = 100;
/// How often a part may be written out by the counted repeats around it, and the sum of that over every part
const MOST_TURNS: u64 = 2_000;
const MOST_PARTS: u64 = 20_000;
/// The most groups that keep what they match
const MOST_GROUPS: usize = 200;
/// The longest translation handed on, and the most memory one part of it may be compiled to
const LONGEST_TRANSLATION: usize = 4 << 20;
const MOST_COMPILED: usize = 32 << 20;

/// `re`'s flags
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Flags {
    pub ignore_case: bool,
    pub ascii: bool,
    pub multiline: bool,
    pub dotall: bool,
    pub verbose: bool,
}

/// Why there is no answer. None of these says that nothing matched.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReError {
    /// Python takes the pattern, or may, and this can't promise the same matches
    Unsupported,
    /// Python refuses the pattern or the replacement
    BadPattern,
    /// The search was given up
    TooManySteps,
}

use ReError::{BadPattern, TooManySteps, Unsupported};

impl fmt::Display for ReError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Unsupported => "a pattern that can't be matched as Python does",
            BadPattern => "not a pattern Python takes",
            TooManySteps => "the search took too many steps",
        })
    }
}

impl std::error::Error for ReError {}

// Sets of characters

/// Code points, as ranges in order that neither touch nor overlap
#[derive(Clone, Default)]
struct Set(Vec<(u32, u32)>);

impl Set {
    fn new(mut ranges: Vec<(u32, u32)>) -> Set {
        ranges.sort_unstable();
        let mut out: Vec<(u32, u32)> = Vec::with_capacity(ranges.len());
        for (first, last) in ranges {
            match out.last_mut() {
                Some(range) if first <= range.1.saturating_add(1) => range.1 = range.1.max(last),
                _ => out.push((first, last)),
            }
        }
        Set(out)
    }

    fn one(c: u32) -> Set {
        Set(vec![(c, c)])
    }

    fn has(&self, c: u32) -> bool {
        let after = self.0.partition_point(|range| range.0 <= c);
        after
            .checked_sub(1)
            .and_then(|at| self.0.get(at))
            .is_some_and(|range| c <= range.1)
    }

    fn with(mut self, other: &Set) -> Set {
        self.0.extend_from_slice(&other.0);
        Set::new(self.0)
    }

    fn not(&self) -> Set {
        let mut out = Vec::with_capacity(self.0.len() + 1);
        let mut next = 0;
        for &(first, last) in &self.0 {
            if first > next {
                out.push((next, first - 1));
            }
            next = last.saturating_add(1);
        }
        if next <= 0x10_ffff {
            out.push((next, 0x10_ffff));
        }
        Set(out)
    }

    /// The set as `fancy-regex` reads it. A `str` holds no surrogate, so none is written.
    fn write(&self, out: &mut String) -> Result<(), ReError> {
        let mut ranges = Vec::with_capacity(self.0.len() + 1);
        for &(first, last) in &self.0 {
            if first < 0xd800 {
                ranges.push((first, last.min(0xd7ff)));
            }
            if last > 0xdfff {
                ranges.push((first.max(0xe000), last));
            }
        }
        match ranges.as_slice() {
            [] => out.push_str("[^\\x{0}-\\x{10ffff}]"),
            [(first, last)] if first == last => write_char(out, *first)?,
            ranges => {
                out.push('[');
                for &(first, last) in ranges {
                    write_char(out, first)?;
                    if first != last {
                        out.push('-');
                        write_char(out, last)?;
                    }
                }
                out.push(']');
            }
        }
        Ok(())
    }
}

/// One character of a pattern or a class. A letter, a digit and anything past ASCII stand for themselves to
/// `fancy-regex`, and are much shorter so: `\b` writes every word character out four times.
fn write_char(out: &mut String, c: u32) -> Result<(), ReError> {
    match char::from_u32(c) {
        Some(c) if c.is_ascii_alphanumeric() || !c.is_ascii() => out.push(c),
        _ => write!(out, "\\x{{{c:x}}}").map_err(|_| Unsupported)?,
    }
    Ok(())
}

/// `\d`, `\s` and `\w`
#[derive(Clone, Copy, PartialEq, Eq)]
enum Class {
    Digit,
    Space,
    Word,
}

fn class(which: Class, ascii: bool) -> Set {
    let pairs = |ranges: &[(char, char)]| {
        Set::new(ranges.iter().map(|&(a, b)| (a.into(), b.into())).collect())
    };
    match which {
        Class::Digit if ascii => pairs(&[('0', '9')]),
        Class::Digit => Set::new(DECIMAL.to_vec()),
        Class::Space if ascii => pairs(&[('\t', '\r'), (' ', ' ')]),
        // the characters of text::is_space
        Class::Space => pairs(&[
            ('\t', '\r'),
            ('\u{1c}', ' '),
            ('\u{85}', '\u{85}'),
            ('\u{a0}', '\u{a0}'),
            ('\u{1680}', '\u{1680}'),
            ('\u{2000}', '\u{200a}'),
            ('\u{2028}', '\u{2029}'),
            ('\u{202f}', '\u{202f}'),
            ('\u{205f}', '\u{205f}'),
            ('\u{3000}', '\u{3000}'),
        ]),
        Class::Word if ascii => pairs(&[('0', '9'), ('A', 'Z'), ('_', '_'), ('a', 'z')]),
        Class::Word => {
            static WORD: OnceLock<Set> = OnceLock::new();
            WORD.get_or_init(|| {
                let mut ranges: Vec<(u32, u32)> = MAJOR
                    .iter()
                    .filter(|range| matches!(range.2, Major::L | Major::N))
                    .map(|&(first, last, _)| (first, last))
                    .collect();
                ranges.push(('_'.into(), '_'.into()));
                Set::new(ranges)
            })
            .clone()
        }
    }
}

/// The characters `re.I` takes for one another, a list for each set of them
fn alike() -> &'static [Vec<u32>] {
    /// `re`'s own extra pairs: characters with different lowercase that match all the same, the first of each standing
    /// for them (CPython's `Lib/re/_casefix.py`)
    const ALSO: &[&[u32]] = &[
        &[0x69, 0x131],
        &[0x73, 0x17f],
        &[0xb5, 0x3bc],
        &[0x345, 0x3b9, 0x1fbe],
        &[0x390, 0x1fd3],
        &[0x3b0, 0x1fe3],
        &[0x3b2, 0x3d0],
        &[0x3b5, 0x3f5],
        &[0x3b8, 0x3d1],
        &[0x3ba, 0x3f0],
        &[0x3c0, 0x3d6],
        &[0x3c1, 0x3f1],
        &[0x3c2, 0x3c3],
        &[0x3c6, 0x3d5],
        &[0x432, 0x1c80],
        &[0x434, 0x1c81],
        &[0x43e, 0x1c82],
        &[0x441, 0x1c83],
        &[0x442, 0x1c84, 0x1c85],
        &[0x44a, 0x1c86],
        &[0x463, 0x1c87],
        &[0x1c88, 0xa64b],
        &[0x1e61, 0x1e9b],
        &[0xfb05, 0xfb06],
    ];
    static ALIKE: OnceLock<Vec<Vec<u32>>> = OnceLock::new();
    ALIKE.get_or_init(|| {
        let mut sets: BTreeMap<u32, BTreeSet<u32>> = BTreeMap::new();
        let also: BTreeMap<u32, u32> = ALSO
            .iter()
            .flat_map(|set| set.iter().filter_map(|&c| Some((c, *set.first()?))))
            .collect();
        for c in (0..=0x10_ffff).filter_map(char::from_u32) {
            if !is_assigned(c) {
                continue;
            }
            // the first character of the full lowercase is the simple one, which re goes by
            let lower = c.to_lowercase().next().map_or(u32::from(c), u32::from);
            let key = also.get(&lower).copied().unwrap_or(lower);
            if key != u32::from(c) {
                sets.entry(key)
                    .or_insert_with(|| BTreeSet::from([key]))
                    .insert(c.into());
            }
        }
        sets.into_values()
            .map(|set| set.into_iter().collect())
            .collect()
    })
}

/// `set` and everything `re.I` takes for something in it
fn any_case(set: Set, ascii: bool) -> Set {
    let mut more = Vec::new();
    if ascii {
        for (upper, lower) in (u32::from('A')..=u32::from('Z')).zip(u32::from('a')..) {
            if set.has(upper) || set.has(lower) {
                more.extend([(upper, upper), (lower, lower)]);
            }
        }
    } else if has_case(&set) {
        for same in alike() {
            if same.iter().any(|&c| set.has(c)) {
                more.extend(same.iter().map(|&c| (c, c)));
            }
        }
    }
    set.with(&Set::new(more))
}

/// Whether some character of the set has another case
fn has_case(set: &Set) -> bool {
    static CASED: OnceLock<Vec<u32>> = OnceLock::new();
    let cased = CASED.get_or_init(|| {
        let mut cased: Vec<u32> = alike().iter().flatten().copied().collect();
        cased.sort_unstable();
        cased
    });
    set.0.iter().any(|&(first, last)| {
        let next = cased.partition_point(|&c| c < first);
        cased.get(next).is_some_and(|&c| c <= last)
    })
}

// The pattern, read

#[derive(Clone, Copy, PartialEq, Eq)]
enum At {
    /// `\A`, and `^` without `re.M`
    Start,
    LineStart,
    /// `$` without `re.M`: the end, or before a last line feed
    LastLine,
    LineEnd,
    /// `\Z`
    End,
    Boundary {
        ascii: bool,
        negate: bool,
    },
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Greedy,
    Lazy,
    Possessive,
}

enum Node {
    Set(Set),
    /// `.` with `re.S`
    Anything,
    At(At),
    Group(Option<usize>, Box<Node>),
    Atomic(Box<Node>),
    Look {
        behind: bool,
        negate: bool,
        body: Box<Node>,
    },
    Repeat {
        min: u32,
        max: Option<u32>,
        mode: Mode,
        body: Box<Node>,
    },
    Backref {
        group: usize,
        ignore_case: bool,
    },
    Concat(Vec<Node>),
    Alt(Vec<Node>),
}

impl Node {
    fn children(&self) -> &[Node] {
        match self {
            Node::Set(_) | Node::Anything | Node::At(_) | Node::Backref { .. } => &[],
            Node::Group(_, body)
            | Node::Atomic(body)
            | Node::Look { body, .. }
            | Node::Repeat { body, .. } => std::slice::from_ref(body),
            Node::Concat(parts) | Node::Alt(parts) => parts,
        }
    }

    /// The fewest and the most characters it matches, None for no most
    fn width(&self, groups: &[Group]) -> (u64, Option<u64>) {
        match self {
            Node::Set(_) | Node::Anything => (1, Some(1)),
            Node::At(_) | Node::Look { .. } => (0, Some(0)),
            Node::Group(_, body) | Node::Atomic(body) => body.width(groups),
            Node::Backref { group, .. } => groups
                .get(*group)
                .and_then(|group| group.width)
                .unwrap_or((0, None)),
            Node::Repeat { min, max, body, .. } => {
                let (fewest, most) = body.width(groups);
                let most = match (most, max) {
                    (Some(0), _) => Some(0),
                    (Some(most), Some(max)) => Some(most.saturating_mul((*max).into())),
                    _ => None,
                };
                (fewest.saturating_mul((*min).into()), most)
            }
            Node::Concat(parts) => parts.iter().fold((0, Some(0)), |(fewest, most), part| {
                let (a, b) = part.width(groups);
                (
                    fewest.saturating_add(a),
                    most.zip(b).map(|(most, b)| most.saturating_add(b)),
                )
            }),
            Node::Alt(parts) => parts
                .iter()
                .map(|part| part.width(groups))
                .reduce(|(a, b), (c, d)| (a.min(c), b.zip(d).map(|(b, d)| b.max(d))))
                .unwrap_or((0, Some(0))),
        }
    }

    /// Whether a group in it keeps what it matched; `sometimes`: only one that a turn may pass by
    fn holds_group(&self, sometimes: bool, passed_by: bool) -> bool {
        let passed_by = match self {
            // what a negative look matched is never kept
            Node::Look { negate: true, .. } => return false,
            Node::Group(Some(_), _) if passed_by || !sometimes => return true,
            Node::Alt(_) => true,
            Node::Repeat { min: 0, .. } => true,
            _ => passed_by,
        };
        self.children()
            .iter()
            .any(|child| child.holds_group(sometimes, passed_by))
    }

    /// Whether a lookbehind of it is known to be read alike: characters, sets, the start and exact repeats of these
    fn is_plain(&self) -> bool {
        match self {
            Node::Set(_) | Node::Anything | Node::At(At::Start | At::LineStart) => true,
            Node::Group(None, _) | Node::Concat(_) | Node::Alt(_) | Node::Repeat { .. } => {
                self.children().iter().all(Node::is_plain)
            }
            _ => false,
        }
    }

    fn has_case(&self) -> bool {
        match self {
            Node::Set(set) => has_case(set),
            Node::Anything | Node::Backref { .. } => true,
            _ => self.children().iter().any(Node::has_case),
        }
    }

    /// Refuses a backreference to a group that may not be set when it is reached, or that `re.I` would compare in its
    /// own way. `set`: the groups set on every way here
    fn check_backrefs(&self, set: &mut BTreeSet<usize>, groups: &[Group]) -> Result<(), ReError> {
        match self {
            Node::Backref { group, ignore_case } => {
                let cased = groups.get(*group).is_none_or(|group| group.cased);
                if !set.contains(group) || (*ignore_case && cased) {
                    return Err(Unsupported);
                }
            }
            Node::Group(number, body) => {
                body.check_backrefs(set, groups)?;
                set.extend(*number);
            }
            Node::Alt(parts) => {
                for part in parts {
                    part.check_backrefs(&mut set.clone(), groups)?;
                }
            }
            Node::Repeat { min: 0, body, .. }
            | Node::Look {
                negate: true, body, ..
            } => {
                body.check_backrefs(&mut set.clone(), groups)?;
            }
            _ => {
                for child in self.children() {
                    child.check_backrefs(set, groups)?;
                }
            }
        }
        Ok(())
    }

    /// The groups inside a negative look, which Python leaves unset
    fn unkept(&self, inside: bool, out: &mut BTreeSet<usize>) {
        if let Node::Group(Some(number), _) = self
            && inside
        {
            out.insert(*number);
        }
        let inside = inside || matches!(self, Node::Look { negate: true, .. });
        for child in self.children() {
            child.unkept(inside, out);
        }
    }

    /// The sum, over its parts, of how often the counted repeats around each write it out
    fn size(&self, turns: u64) -> Result<u64, ReError> {
        let turns = match self {
            Node::Repeat { min, max, .. } => {
                turns.saturating_mul(u64::from(max.unwrap_or(*min)).max(1))
            }
            _ => turns,
        };
        if turns > MOST_TURNS {
            return Err(Unsupported);
        }
        self.children().iter().try_fold(turns, |size, child| {
            Ok(size.saturating_add(child.size(turns)?))
        })
    }

    fn write(&self, out: &mut String) -> Result<(), ReError> {
        if out.len() > LONGEST_TRANSLATION {
            return Err(Unsupported);
        }
        match self {
            Node::Set(set) => set.write(out)?,
            Node::Anything => out.push_str("(?s:.)"),
            Node::At(at) => match *at {
                At::Start => out.push_str("\\A"),
                At::LineStart => out.push_str("(?m:^)"),
                At::LastLine => out.push_str("(?=\\x{a}?\\z)"),
                At::LineEnd => out.push_str("(?m:$)"),
                At::End => out.push_str("\\z"),
                At::Boundary { ascii, negate } => {
                    let mut word = String::new();
                    class(Class::Word, ascii).write(&mut word)?;
                    let w = word.as_str();
                    let written = if negate {
                        // the empty text has neither \b nor \B
                        write!(out, "(?!\\A\\z)(?:(?<={w})(?={w})|(?<!{w})(?!{w}))")
                    } else {
                        write!(out, "(?:(?<={w})(?!{w})|(?<!{w})(?={w}))")
                    };
                    written.map_err(|_| Unsupported)?;
                }
            },
            Node::Group(number, body) => {
                out.push_str(if number.is_some() { "(" } else { "(?:" });
                body.write(out)?;
                out.push(')');
            }
            Node::Atomic(body) => {
                out.push_str("(?>");
                body.write(out)?;
                out.push(')');
            }
            Node::Look {
                behind,
                negate,
                body,
            } => {
                out.push_str(match (behind, negate) {
                    (false, false) => "(?=",
                    (false, true) => "(?!",
                    (true, false) => "(?<=",
                    (true, true) => "(?<!",
                });
                body.write(out)?;
                out.push(')');
            }
            Node::Repeat {
                min,
                max,
                mode,
                body,
            } => {
                // Python's possessive repeat takes each turn for good, as well as all of them
                let possessive = *mode == Mode::Possessive;
                out.push_str(if possessive { "(?>(?:(?>" } else { "(?:" });
                body.write(out)?;
                out.push_str(if possessive { "))" } else { ")" });
                let max = max.map_or_else(String::new, |max| max.to_string());
                write!(out, "{{{min},{max}}}").map_err(|_| Unsupported)?;
                match mode {
                    Mode::Greedy => {}
                    Mode::Lazy => out.push('?'),
                    Mode::Possessive => out.push(')'),
                }
            }
            Node::Backref { group, .. } => {
                // fenced, so that a digit after it isn't read with its number
                write!(out, "(?:\\{group})").map_err(|_| Unsupported)?;
            }
            Node::Concat(parts) => {
                for part in parts {
                    part.write(out)?;
                }
            }
            Node::Alt(parts) => {
                out.push_str("(?:");
                for (at, part) in parts.iter().enumerate() {
                    if at > 0 {
                        out.push('|');
                    }
                    part.write(out)?;
                }
                out.push(')');
            }
        }
        Ok(())
    }
}

// Reading the pattern, as CPython's Lib/re/_parser.py does

/// A group's number is its place in `Parser::groups`; place 0 is the whole match
#[derive(Default)]
struct Group {
    /// Set once the group is closed
    width: Option<(u64, Option<u64>)>,
    cased: bool,
}

/// An escape, or a character in a class
enum Token {
    Char(u32),
    Class(Class, bool),
    At(At),
    Backref(usize),
}

struct Parser {
    chars: Vec<char>,
    at: usize,
    flags: Flags,
    groups: Vec<Group>,
    names: BTreeMap<String, usize>,
    /// Set by something Python takes and this doesn't; reading goes on, so that what Python refuses is still said
    unsupported: bool,
}

const VERBOSE_SPACE: [char; 6] = [' ', '\t', '\n', '\r', '\u{b}', '\u{c}'];

impl Parser {
    fn peek(&self) -> Option<char> {
        self.chars.get(self.at).copied()
    }

    fn take(&mut self) -> Option<char> {
        let c = self.peek()?;
        self.at += 1;
        Some(c)
    }

    /// In a comment too, Python reads a backslash and what follows it as one: neither ends the comment
    fn pair(&mut self, c: char) {
        if c == '\\' {
            self.at += 1;
        }
    }

    fn eat(&mut self, c: char) -> bool {
        let there = self.peek() == Some(c);
        if there {
            self.at += 1;
        }
        there
    }

    /// Up to `most` digits of the radix, and how many there were
    fn number(&mut self, radix: u32, most: usize) -> (u64, usize) {
        let mut number: u64 = 0;
        let mut digits = 0;
        while digits < most {
            let Some(digit) = self.peek().and_then(|c| c.to_digit(radix)) else {
                break;
            };
            number = number
                .saturating_mul(radix.into())
                .saturating_add(digit.into());
            digits += 1;
            self.at += 1;
        }
        (number, digits)
    }

    /// The text up to `end`, which is taken too
    fn until(&mut self, end: char) -> Result<String, ReError> {
        let mut found = String::new();
        loop {
            match self.take() {
                Some(c) if c == end => break,
                Some(c) => found.push(c),
                None => return Err(BadPattern),
            }
        }
        if found.is_empty() {
            return Err(BadPattern);
        }
        Ok(found)
    }

    /// A character written by its number
    fn code(&mut self, number: u64) -> Result<Token, ReError> {
        let number = u32::try_from(number).map_err(|_| BadPattern)?;
        if number > 0x10_ffff {
            return Err(BadPattern);
        }
        if (0xd800..=0xdfff).contains(&number) {
            self.unsupported = true;
        }
        Ok(Token::Char(number))
    }

    fn hex(&mut self, digits: usize) -> Result<Token, ReError> {
        let (number, found) = self.number(16, digits);
        if found != digits {
            return Err(BadPattern);
        }
        self.code(number)
    }

    /// What follows a backslash
    fn escape(&mut self, in_class: bool) -> Result<Token, ReError> {
        let c = self.take().ok_or(BadPattern)?;
        let ascii = self.flags.ascii;
        let boundary = |negate| Token::At(At::Boundary { ascii, negate });
        Ok(match c {
            'a' => Token::Char(7),
            'b' if in_class => Token::Char(8),
            'f' => Token::Char(12),
            'n' => Token::Char(10),
            'r' => Token::Char(13),
            't' => Token::Char(9),
            'v' => Token::Char(11),
            'd' | 'D' => Token::Class(Class::Digit, c == 'D'),
            's' | 'S' => Token::Class(Class::Space, c == 'S'),
            'w' | 'W' => Token::Class(Class::Word, c == 'W'),
            'A' if !in_class => Token::At(At::Start),
            'Z' if !in_class => Token::At(At::End),
            'b' | 'B' if !in_class => boundary(c == 'B'),
            'x' => self.hex(2)?,
            'u' => self.hex(4)?,
            'U' => self.hex(8)?,
            'N' => {
                if !self.eat('{') {
                    return Err(BadPattern);
                }
                self.until('}')?;
                self.unsupported = true;
                Token::Char(0)
            }
            '0'..='7' if in_class || c == '0' => {
                self.at -= 1;
                self.octal()?
            }
            '1'..='9' if !in_class => self.reference(c)?,
            c if c.is_ascii_alphanumeric() => return Err(BadPattern),
            c => Token::Char(c.into()),
        })
    }

    /// Up to three octal digits
    fn octal(&mut self) -> Result<Token, ReError> {
        let (number, _) = self.number(8, 3);
        if number > 0o377 {
            return Err(BadPattern);
        }
        self.code(number)
    }

    /// `\1` to `\99`, or three octal digits
    fn reference(&mut self, first: char) -> Result<Token, ReError> {
        let mut digits = String::from(first);
        if let Some(second) = self.peek().filter(char::is_ascii_digit) {
            self.at += 1;
            digits.push(second);
            let octal = |c: char| c.is_digit(8);
            if octal(first) && octal(second) && self.peek().is_some_and(octal) {
                self.at -= 2;
                return self.octal();
            }
        }
        let group = digits.parse().map_err(|_| BadPattern)?;
        self.closed(group)?;
        Ok(Token::Backref(group))
    }

    /// That the group exists and isn't still being read
    fn closed(&self, group: usize) -> Result<(), ReError> {
        match self.groups.get(group) {
            Some(Group { width: Some(_), .. }) if group > 0 => Ok(()),
            _ => Err(BadPattern),
        }
    }

    fn set(&self, set: Set) -> Set {
        if self.flags.ignore_case {
            any_case(set, self.flags.ascii)
        } else {
            set
        }
    }

    /// `[...]`, after the bracket
    fn bracket(&mut self) -> Result<Node, ReError> {
        let negate = self.eat('^');
        let mut literals = Vec::new();
        let mut classes = Set::default();
        // a class by name is added once, however often it is written
        let mut had = Vec::new();
        let mut empty = true;
        let ascii = self.flags.ascii;
        let named = |which, not: bool| {
            let set = class(which, ascii);
            if not { set.not() } else { set }
        };
        let item = |parser: &mut Parser, c: char| match c {
            '\\' => parser.escape(true),
            c => Ok(Token::Char(c.into())),
        };
        loop {
            let c = self.take().ok_or(BadPattern)?;
            if c == ']' && !empty {
                break;
            }
            empty = false;
            let first = item(self, c)?;
            let mut last = None;
            let mut dash = false;
            if self.eat('-') {
                match self.take().ok_or(BadPattern)? {
                    ']' => dash = true,
                    c => last = Some(item(self, c)?),
                }
            }
            match (first, last) {
                (Token::Char(a), Some(Token::Char(b))) if a <= b => literals.push((a, b)),
                (_, Some(_)) => return Err(BadPattern),
                (Token::Char(a), None) => literals.push((a, a)),
                (Token::Class(which, not), None) => {
                    if !had.contains(&(which, not)) {
                        had.push((which, not));
                        classes = classes.with(&named(which, not));
                    }
                }
                _ => return Err(BadPattern),
            }
            if dash {
                literals.push(('-'.into(), '-'.into()));
                break;
            }
        }
        // past U+FFFF Python compares a range with re.I by another rule than what is below
        if self.flags.ignore_case && !ascii && literals.iter().any(|&(a, b)| a < b && b > 0xffff) {
            self.unsupported = true;
        }
        // re.I reaches the characters named one by one and in ranges; a class by name holds every case already
        let set = self.set(Set::new(literals)).with(&classes);
        Ok(Node::Set(if negate { set.not() } else { set }))
    }

    /// A quantifier after `c`, or None where `{` is only a character
    fn counts(&mut self, c: char) -> Result<Option<(u32, Option<u32>)>, ReError> {
        Ok(Some(match c {
            '?' => (0, Some(1)),
            '*' => (0, None),
            '+' => (1, None),
            _ => {
                if self.peek() == Some('}') {
                    return Ok(None);
                }
                let here = self.at;
                let low = self.number(10, usize::MAX);
                let high = if self.eat(',') {
                    self.number(10, usize::MAX)
                } else {
                    low
                };
                if !self.eat('}') {
                    self.at = here;
                    return Ok(None);
                }
                // u32::MAX is Python's "no end", and it takes no count that large
                let count = |(number, digits): (u64, usize)| match u32::try_from(number) {
                    _ if digits == 0 => Ok(None),
                    Ok(number) if number < u32::MAX => Ok(Some(number)),
                    _ => Err(BadPattern),
                };
                let (min, max) = (count(low)?.unwrap_or(0), count(high)?);
                if max.is_some_and(|max| max < min) {
                    return Err(BadPattern);
                }
                (min, max)
            }
        }))
    }

    /// The last of `parts`, repeated
    fn repeat(&mut self, parts: &mut Vec<Node>, min: u32, max: Option<u32>) -> Result<(), ReError> {
        let body = match parts.pop() {
            None | Some(Node::At(_) | Node::Repeat { .. }) => return Err(BadPattern),
            Some(body) => body,
        };
        let mode = if self.eat('?') {
            Mode::Lazy
        } else if self.eat('+') {
            Mode::Possessive
        } else {
            Mode::Greedy
        };
        if max.is_none_or(|max| max > 1) {
            // an empty turn ends a repeat in Python's way and not the other engines', and they needn't leave a group
            // that a turn passes by holding the same
            if body.width(&self.groups).0 == 0 || body.holds_group(true, false) {
                self.unsupported = true;
            }
        }
        if mode == Mode::Possessive && body.holds_group(false, false) {
            self.unsupported = true;
        }
        parts.push(Node::Repeat {
            min,
            max,
            mode,
            body: Box::new(body),
        });
        Ok(())
    }

    /// `a|b|c`, up to the end or the `)` around it
    fn alternatives(&mut self, depth: usize) -> Result<Node, ReError> {
        if depth > DEEPEST {
            return Err(Unsupported);
        }
        let mut branches = vec![self.sequence(depth, depth == 0)?];
        while self.eat('|') {
            branches.push(self.sequence(depth, false)?);
        }
        Ok(match <[Node; 1]>::try_from(branches) {
            Ok([only]) => only,
            Err(branches) => Node::Alt(branches),
        })
    }

    /// One branch. `first`: the first of the whole pattern, where flags for all of it may be set
    fn sequence(&mut self, depth: usize, first: bool) -> Result<Node, ReError> {
        let mut parts = Vec::new();
        while let Some(c) = self.peek() {
            if c == '|' || c == ')' {
                break;
            }
            self.at += 1;
            if self.flags.verbose {
                if VERBOSE_SPACE.contains(&c) {
                    continue;
                }
                if c == '#' {
                    while let Some(c) = self.take() {
                        if c == '\n' {
                            break;
                        }
                        self.pair(c);
                    }
                    continue;
                }
            }
            match c {
                '\\' => {
                    let node = match self.escape(false)? {
                        Token::Char(c) => Node::Set(self.set(Set::one(c))),
                        Token::Class(which, not) => {
                            let set = class(which, self.flags.ascii);
                            Node::Set(if not { set.not() } else { set })
                        }
                        Token::At(at) => Node::At(at),
                        Token::Backref(group) => self.backref(group),
                    };
                    parts.push(node);
                }
                '[' => parts.push(self.bracket()?),
                '.' => parts.push(if self.flags.dotall {
                    Node::Anything
                } else {
                    Node::Set(Set::one('\n'.into()).not())
                }),
                '^' => parts.push(Node::At(if self.flags.multiline {
                    At::LineStart
                } else {
                    At::Start
                })),
                '$' => parts.push(Node::At(if self.flags.multiline {
                    At::LineEnd
                } else {
                    At::LastLine
                })),
                '?' | '*' | '+' | '{' => match self.counts(c)? {
                    Some((min, max)) => self.repeat(&mut parts, min, max)?,
                    None => parts.push(Node::Set(Set::one(c.into()))),
                },
                '(' => {
                    let node = self.group(depth, first && parts.is_empty())?;
                    parts.extend(node);
                }
                c => parts.push(Node::Set(self.set(Set::one(c.into())))),
            }
        }
        Ok(Node::Concat(parts))
    }

    fn backref(&self, group: usize) -> Node {
        Node::Backref {
            group,
            ignore_case: self.flags.ignore_case,
        }
    }

    /// What follows `(`, up to and with its `)`; None for a comment and for flags of the whole pattern
    fn group(&mut self, depth: usize, at_start: bool) -> Result<Option<Node>, ReError> {
        if !self.eat('?') {
            return self.capture(depth, None).map(Some);
        }
        let body = |parser: &mut Parser| {
            let body = parser.alternatives(depth + 1)?;
            if !parser.eat(')') {
                return Err(BadPattern);
            }
            Ok(Box::new(body))
        };
        let look = |parser: &mut Parser, behind, negate| {
            let body = body(parser)?;
            if behind {
                let (fewest, most) = body.width(&parser.groups);
                if most != Some(fewest) {
                    return Err(BadPattern);
                }
                if !body.is_plain() {
                    parser.unsupported = true;
                }
            }
            Ok(Some(Node::Look {
                behind,
                negate,
                body,
            }))
        };
        match self.take().ok_or(BadPattern)? {
            ':' => Ok(Some(Node::Group(None, body(self)?))),
            '>' => Ok(Some(Node::Atomic(body(self)?))),
            '=' => look(self, false, false),
            '!' => look(self, false, true),
            '<' => match self.take() {
                Some('=') => look(self, true, false),
                Some('!') => look(self, true, true),
                _ => Err(BadPattern),
            },
            '#' => loop {
                match self.take().ok_or(BadPattern)? {
                    ')' => break Ok(None),
                    c => self.pair(c),
                }
            },
            'P' if self.eat('<') => {
                let name = self.until('>')?;
                self.check_name(&name)?;
                self.capture(depth, Some(name)).map(Some)
            }
            'P' if self.eat('=') => {
                let name = self.until(')')?;
                self.check_name(&name)?;
                let group = *self.names.get(&name).ok_or(BadPattern)?;
                self.closed(group)?;
                Ok(Some(self.backref(group)))
            }
            // (?(group)yes|no)
            '(' => Err(Unsupported),
            c => {
                self.at -= 1;
                if c != '-' && !"aiLmsux".contains(c) {
                    return Err(BadPattern);
                }
                let outside = self.flags;
                if self.inline_flags()? {
                    if !at_start {
                        return Err(BadPattern);
                    }
                    return Ok(None);
                }
                let body = body(self)?;
                self.flags = outside;
                Ok(Some(Node::Group(None, body)))
            }
        }
    }

    /// A group's name must be what Python takes for one; only the ASCII ones are taken here
    fn check_name(&mut self, name: &str) -> Result<(), ReError> {
        if !name.is_ascii() {
            self.unsupported = true;
        } else if name.starts_with(|c: char| c.is_ascii_digit())
            || !name.chars().all(|c| c == '_' || c.is_ascii_alphanumeric())
        {
            return Err(BadPattern);
        }
        Ok(())
    }

    fn capture(&mut self, depth: usize, name: Option<String>) -> Result<Node, ReError> {
        let number = self.groups.len();
        if number > MOST_GROUPS {
            return Err(Unsupported);
        }
        self.groups.push(Group::default());
        if let Some(name) = name
            && self.names.insert(name, number).is_some()
        {
            return Err(BadPattern);
        }
        let body = self.alternatives(depth + 1)?;
        if !self.eat(')') {
            return Err(BadPattern);
        }
        let closed = Group {
            width: Some(body.width(&self.groups)),
            cased: body.has_case(),
        };
        if let Some(group) = self.groups.get_mut(number) {
            *group = closed;
        }
        Ok(Node::Group(Some(number), Box::new(body)))
    }

    /// `(?aimsux-imsx` up to its `:`, or to its `)` for flags of the whole pattern, which gives true
    fn inline_flags(&mut self) -> Result<bool, ReError> {
        let mut on = String::new();
        let mut off = String::new();
        let mut minus = false;
        let global = loop {
            match self.take().ok_or(BadPattern)? {
                ')' if !minus => break true,
                ':' => break false,
                '-' if !minus => minus = true,
                c @ ('a' | 'i' | 'm' | 's' | 'u' | 'x') if !minus => on.push(c),
                c @ ('i' | 'm' | 's' | 'x') => off.push(c),
                _ => return Err(BadPattern),
            }
        };
        let both = on.chars().any(|c| off.contains(c));
        if both || (minus && off.is_empty()) || (on.contains('a') && on.contains('u')) {
            return Err(BadPattern);
        }
        // for one group, "u" would give back Unicode's classes inside an ASCII pattern
        if on.contains('u') && self.flags.ascii {
            return Err(if global { BadPattern } else { Unsupported });
        }
        for (letters, value) in [(on, true), (off, false)] {
            for letter in letters.chars() {
                match letter {
                    'a' => self.flags.ascii = value,
                    'i' => self.flags.ignore_case = value,
                    'm' => self.flags.multiline = value,
                    's' => self.flags.dotall = value,
                    'x' => self.flags.verbose = value,
                    _ => {}
                }
            }
        }
        Ok(global)
    }
}

// The compiled pattern

fn compile(pattern: &str, not_empty: bool, steps: usize) -> Result<fancy_regex::Regex, ReError> {
    // no rewriting of the pattern before it is compiled: what is written is what is matched
    RegexBuilder::new(pattern)
        .backtrack_limit(steps)
        .delegate_size_limit(MOST_COMPILED)
        .optimize(false)
        .find_not_empty(not_empty)
        .build()
        .map_err(|_| Unsupported)
}

/// One way of matching, compiled for each of `TIERS` when a text of that length is first met: `fancy-regex` takes the
/// limit on steps when it compiles
#[derive(Default)]
struct Tiered([OnceLock<Result<fancy_regex::Regex, ReError>>; TIERS.len()]);

impl Tiered {
    fn for_length(
        &self,
        length: usize,
        pattern: &str,
        not_empty: bool,
    ) -> Result<&fancy_regex::Regex, ReError> {
        let (tier, &(_, steps)) = self
            .0
            .iter()
            .zip(&TIERS)
            .find(|(_, (longest, _))| length <= *longest)
            .ok_or(Unsupported)?;
        tier.get_or_init(|| compile(pattern, not_empty, steps))
            .as_ref()
            .map_err(|&e| e)
    }
}

/// A compiled pattern
pub struct Regex {
    /// The translation, compiled as each way of matching is first asked for
    translated: String,
    search: Tiered,
    /// `fullmatch`'s: the translation, then the end
    full_translated: OnceLock<String>,
    full: Tiered,
    /// The pattern's matches that aren't empty
    not_empty: Tiered,
    /// The most characters a match has, when that is none
    always_empty: bool,
    names: BTreeMap<String, usize>,
    groups: usize,
    unkept: BTreeSet<usize>,
}

/// Where a pattern matched; spans are in bytes
pub struct Match<'t> {
    text: &'t str,
    spans: Vec<Option<(usize, usize)>>,
}

impl<'t> Match<'t> {
    /// The span of group `i`, 0 the whole match; None for a group that took no part, and for one there is none of
    #[must_use]
    pub fn span(&self, i: usize) -> Option<(usize, usize)> {
        self.spans.get(i).copied().flatten()
    }

    /// `m.group(i)`
    #[must_use]
    pub fn group(&self, i: usize) -> Option<&'t str> {
        let (start, end) = self.span(i)?;
        self.text.get(start..end)
    }

    /// How many groups the pattern has
    #[must_use]
    pub fn groups(&self) -> usize {
        self.spans.len().saturating_sub(1)
    }
}

/// Python's 0 for no limit
fn most(count: usize) -> usize {
    if count == 0 { usize::MAX } else { count }
}

/// `find_iter`'s matches
pub struct Matches<'r, 't> {
    regex: &'r Regex,
    text: &'t str,
    /// Where the next search starts
    from: usize,
    /// The last match was empty
    after_empty: bool,
    done: bool,
}

impl<'t> Matches<'_, 't> {
    fn following(&self) -> Result<Option<Match<'t>>, ReError> {
        let (regex, text, from) = (self.regex, self.text, self.from);
        if !self.after_empty {
            return regex.run(regex.searching(text)?, text, from, false);
        }
        // one that starts here and isn't empty comes before any that starts further on
        if !regex.always_empty {
            let not_empty = regex
                .not_empty
                .for_length(text.len(), &regex.translated, true)?;
            if let Some(found) = regex.run(not_empty, text, from, true)? {
                return Ok(Some(found));
            }
        }
        match text.get(from..).and_then(|rest| rest.chars().next()) {
            Some(c) => regex.run(regex.searching(text)?, text, from + c.len_utf8(), false),
            None => Ok(None),
        }
    }
}

impl<'t> Iterator for Matches<'_, 't> {
    type Item = Result<Match<'t>, ReError>;

    fn next(&mut self) -> Option<Self::Item> {
        if self.done {
            return None;
        }
        let found = self.following().transpose();
        match &found {
            Some(Ok(found)) => match found.span(0) {
                Some((start, end)) => {
                    self.from = end;
                    self.after_empty = start == end;
                }
                None => self.done = true,
            },
            Some(Err(_)) | None => self.done = true,
        }
        found
    }
}

impl std::iter::FusedIterator for Matches<'_, '_> {}

/// A part of a replacement
enum Part {
    Text(String),
    Group(usize),
}

impl Regex {
    /// `re.compile(pattern, flags)`
    #[must_use = "the pattern may be refused"]
    pub fn new(pattern: &str, flags: Flags) -> Result<Regex, ReError> {
        if pattern.chars().nth(LONGEST).is_some() {
            return Err(Unsupported);
        }
        // Python refuses a backslash with nothing after it wherever it is, a comment too
        if (pattern.len() - pattern.trim_end_matches('\\').len()) % 2 == 1 {
            return Err(BadPattern);
        }
        let mut parser = Parser {
            chars: pattern.chars().collect(),
            at: 0,
            flags,
            groups: vec![Group::default()],
            names: BTreeMap::new(),
            unsupported: false,
        };
        let tree = parser.alternatives(0)?;
        if parser.peek().is_some() {
            return Err(BadPattern);
        }
        if parser.unsupported {
            return Err(Unsupported);
        }
        tree.check_backrefs(&mut BTreeSet::new(), &parser.groups)?;
        if tree.size(1)? > MOST_PARTS {
            return Err(Unsupported);
        }
        let mut translated = String::new();
        tree.write(&mut translated)?;
        let mut unkept = BTreeSet::new();
        tree.unkept(false, &mut unkept);
        let search = Tiered::default();
        // compiled now, so that a pattern the engine won't take is refused here
        search.for_length(0, &translated, false)?;
        Ok(Regex {
            search,
            full_translated: OnceLock::new(),
            full: Tiered::default(),
            not_empty: Tiered::default(),
            always_empty: tree.width(&parser.groups).1 == Some(0),
            translated,
            names: parser.names,
            groups: parser.groups.len() - 1,
            unkept,
        })
    }

    /// The number of the group named `name`
    #[must_use]
    pub fn group_index(&self, name: &str) -> Option<usize> {
        self.names.get(name).copied()
    }

    /// Whether `search` finds anything
    #[must_use = "an error is not an answer"]
    pub fn is_match(&self, text: &str) -> Result<bool, ReError> {
        Ok(self.search(text)?.is_some())
    }

    /// `p.search(text)`
    #[must_use = "an error is not an answer"]
    pub fn search<'t>(&self, text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        self.run(self.searching(text)?, text, 0, false)
    }

    /// `p.match(text)`
    #[must_use = "an error is not an answer"]
    pub fn match_start<'t>(&self, text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        self.run(self.searching(text)?, text, 0, true)
    }

    /// `p.fullmatch(text)`
    #[must_use = "an error is not an answer"]
    pub fn fullmatch<'t>(&self, text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        let translated = self
            .full_translated
            .get_or_init(|| format!("(?:{})\\z", self.translated));
        let full = self.full.for_length(text.len(), translated, false)?;
        self.run(full, text, 0, true)
    }

    /// `p.finditer(text)`: the matches one at a time. After an error there are no more.
    #[must_use]
    pub fn find_iter<'r, 't>(&'r self, text: &'t str) -> Matches<'r, 't> {
        Matches {
            regex: self,
            text,
            from: 0,
            after_empty: false,
            done: false,
        }
    }

    /// `list(p.finditer(text))`
    #[must_use = "an error is not an answer"]
    pub fn find_all<'t>(&self, text: &'t str) -> Result<Vec<Match<'t>>, ReError> {
        self.find_iter(text).collect()
    }

    /// `p.split(text, maxsplit)`: what is between the matches, and each match's groups. 0 for no limit
    #[must_use = "an error is not an answer"]
    pub fn split<'t>(
        &self,
        text: &'t str,
        maxsplit: usize,
    ) -> Result<Vec<Option<&'t str>>, ReError> {
        let mut parts = Vec::new();
        let mut last = 0;
        for found in self.find_iter(text).take(most(maxsplit)) {
            let found = found?;
            let Some((start, end)) = found.span(0) else {
                continue;
            };
            parts.push(text.get(last..start));
            parts.extend((1..=found.groups()).map(|i| found.group(i)));
            last = end;
        }
        parts.push(text.get(last..));
        Ok(parts)
    }

    /// `p.sub(repl, text, count)`, `repl` as Python reads a replacement. 0 for no limit
    #[must_use = "an error is not an answer"]
    pub fn sub(&self, repl: &str, text: &str, count: usize) -> Result<String, ReError> {
        let template = self.template(repl)?;
        let mut out = String::new();
        let mut last = 0;
        for found in self.find_iter(text).take(most(count)) {
            let found = found?;
            let Some((start, end)) = found.span(0) else {
                continue;
            };
            out.push_str(text.get(last..start).unwrap_or_default());
            for part in &template {
                match part {
                    Part::Text(part) => out.push_str(part),
                    Part::Group(i) => out.push_str(found.group(*i).unwrap_or_default()),
                }
            }
            last = end;
        }
        out.push_str(text.get(last..).unwrap_or_default());
        Ok(out)
    }

    fn run<'t>(
        &self,
        regex: &fancy_regex::Regex,
        text: &'t str,
        from: usize,
        anchored: bool,
    ) -> Result<Option<Match<'t>>, ReError> {
        let input = RegexInput::new(text).from_pos(from).anchored(anchored);
        let found = regex.captures_input(input).map_err(|e| match e {
            fancy_regex::Error::RuntimeError(_) => TooManySteps,
            _ => Unsupported,
        })?;
        Ok(found.map(|captures| Match {
            text,
            spans: (0..=self.groups)
                .map(|i| {
                    let group = captures.get(i).filter(|_| !self.unkept.contains(&i))?;
                    Some((group.start(), group.end()))
                })
                .collect(),
        }))
    }

    fn searching(&self, text: &str) -> Result<&fancy_regex::Regex, ReError> {
        self.search.for_length(text.len(), &self.translated, false)
    }

    /// A replacement, read as CPython's `parse_template` reads it
    fn template(&self, repl: &str) -> Result<Vec<Part>, ReError> {
        let mut parser = Parser {
            chars: repl.chars().collect(),
            at: 0,
            flags: Flags::default(),
            groups: Vec::new(),
            names: BTreeMap::new(),
            unsupported: false,
        };
        let mut parts = Vec::new();
        let mut text = String::new();
        let group = |parts: &mut Vec<Part>, text: &mut String, number: usize| {
            if number > self.groups {
                return Err(BadPattern);
            }
            parts.push(Part::Text(std::mem::take(text)));
            parts.push(Part::Group(number));
            Ok(())
        };
        let octal = |number: u64| {
            u32::try_from(number)
                .ok()
                .filter(|&number| number <= 0o377)
                .and_then(char::from_u32)
                .ok_or(BadPattern)
        };
        while let Some(c) = parser.take() {
            if c != '\\' {
                text.push(c);
                continue;
            }
            match parser.take().ok_or(BadPattern)? {
                'g' => {
                    if !parser.eat('<') {
                        return Err(BadPattern);
                    }
                    let name = parser.until('>')?;
                    let number = if name.bytes().all(|b| b.is_ascii_digit()) {
                        name.parse().ok()
                    } else {
                        self.group_index(&name)
                    };
                    group(&mut parts, &mut text, number.ok_or(BadPattern)?)?;
                }
                '0' => text.push(octal(parser.number(8, 2).0)?),
                '1'..='9' => {
                    parser.at -= 1;
                    let start = parser.at;
                    if parser.number(8, 3).1 == 3 {
                        parser.at = start;
                        text.push(octal(parser.number(8, 3).0)?);
                    } else {
                        parser.at = start;
                        let number = parser.number(10, 2).0;
                        let number = usize::try_from(number).map_err(|_| BadPattern)?;
                        group(&mut parts, &mut text, number)?;
                    }
                }
                'a' => text.push('\u{7}'),
                'b' => text.push('\u{8}'),
                'f' => text.push('\u{c}'),
                'n' => text.push('\n'),
                'r' => text.push('\r'),
                't' => text.push('\t'),
                'v' => text.push('\u{b}'),
                '\\' => text.push('\\'),
                c if c.is_ascii_alphabetic() => return Err(BadPattern),
                // an escape Python doesn't know is left as it is written
                c => text.extend(['\\', c]),
            }
        }
        parts.push(Part::Text(text));
        Ok(parts)
    }
}

impl fmt::Debug for Regex {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Regex")
    }
}

impl fmt::Debug for Matches<'_, '_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Matches")
    }
}

impl fmt::Debug for Match<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Match")
    }
}
