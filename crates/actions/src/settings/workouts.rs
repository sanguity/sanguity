//! The rules for visits counted as workouts: a pattern is held to a small, safe subset of regular expressions

use std::iter::Peekable;
use std::str::Chars;

use pycompat::re::{Flags, ReError, Regex};

const LONGEST: usize = 100;
const REPEATS: u32 = 8;
const WIDE: u32 = 2;
const BOUND: u64 = 100;
const WAYS: u64 = 256;
const WAYS_WIDE: u64 = 32;

const BANNED: &str = "Regular expressions here can't use backreferences, lookarounds (?=…), atomic groups \
                      or possessive repeats (++).";
const NAMED: &str = "Regular expressions here can't use named groups or (?#…) comments.";
const FLAGS: &str = "Regular expressions here can't set flags; matching always ignores case.";
const ENDS: &str = "Use ^ and $ for the start and end of the title (\\A and \\Z aren't supported).";
const CLASS: &str = "Write a ] that's one of the characters in […] as \\], as in [\\]a]: browsers read \
                     []…] and [^]…] differently.";

/// One part of a sequence: how often, and for a group its alternatives
struct Part {
    lo: u64,
    /// None: no limit
    hi: Option<u64>,
    group: Option<Alternatives>,
}

type Alternatives = Vec<Vec<Part>>;

/// Why a pattern is no regular expression, as Python says it, where that is certain
fn invalid(pattern: &str) -> String {
    // Python may meet a backslash at the end before another fault
    let first = |what: &str| !pattern.ends_with('\\') || what.starts_with("bad escape");
    let fault = fault(pattern).filter(|(what, _)| told(pattern) && first(what));
    let why = fault.map_or_else(String::new, |(what, at)| {
        format!(" ({what} at position {at})")
    });
    format!("“{pattern}” isn't a valid regular expression{why}.")
}

/// Whether [`fault`] reads all of the pattern as Python does: none of it can be refused there for a reason this
/// doesn't look for
fn told(pattern: &str) -> bool {
    let escapes = pattern.chars().filter(|c| *c == '\\').count();
    let last = usize::from(pattern.ends_with('\\'));
    // a range in a class can be backwards
    let ranges = pattern.contains('[') && pattern.contains('-');
    escapes == last && !pattern.contains("(?") && !pattern.contains('{') && !ranges
}

fn fault(pattern: &str) -> Option<(&'static str, usize)> {
    let mut chars = pattern.chars().enumerate().peekable();
    let mut open = Vec::new();
    // whether a repeat may follow, and whether what was read last is a repeat
    let (mut can, mut repeated, mut lazy) = (false, false, false);
    while let Some((at, c)) = chars.next() {
        let was = repeated;
        repeated = false;
        let suffixed = std::mem::take(&mut lazy);
        match c {
            '\\' => {
                if chars.next().is_none() {
                    return Some(("bad escape (end of pattern)", at));
                }
                can = true;
            }
            '[' => {
                chars.next_if(|(_, c)| *c == '^');
                chars.next_if(|(_, c)| *c == ']');
                loop {
                    match chars.next() {
                        Some((_, ']')) => break,
                        Some((_, '\\')) => {
                            chars.next();
                        }
                        Some(_) => {}
                        None => return Some(("unterminated character set", at)),
                    }
                }
                can = true;
            }
            '(' => {
                open.push(at);
                if chars.next_if(|(_, c)| *c == '?').is_some() {
                    chars.next();
                }
                can = false;
            }
            ')' => {
                if open.pop().is_none() {
                    return Some(("unbalanced parenthesis", at));
                }
                can = true;
            }
            // nothing repeats an anchor or a bar
            '|' | '^' | '$' => can = false,
            '*' | '+' | '?' => {
                // "?" after a repeat makes it lazy, "+" possessive
                if was && c != '*' {
                    lazy = true;
                    continue;
                }
                if was || suffixed {
                    return Some(("multiple repeat", at));
                }
                if !can {
                    return Some(("nothing to repeat", at));
                }
                repeated = true;
                can = false;
            }
            _ => can = true,
        }
    }
    open.last()
        .map(|&at| ("missing ), unterminated subpattern", at))
}

/// The first thing in a pattern that isn't of the subset
fn banned(pattern: &str) -> Option<&'static str> {
    let mut chars = pattern.chars().peekable();
    let mut repeated = false;
    while let Some(c) = chars.next() {
        let was = repeated;
        repeated = false;
        match c {
            '\\' => match chars.next() {
                Some('1'..='9') => return Some(BANNED),
                Some('A' | 'Z') => return Some(ENDS),
                _ => {}
            },
            '[' => skip_class(&mut chars),
            '(' if chars.next_if_eq(&'?').is_some() => match chars.next() {
                Some(':') => {}
                Some('P') if chars.peek() == Some(&'<') => return Some(NAMED),
                Some('#') => return Some(NAMED),
                Some('P' | '=' | '!' | '<' | '>' | '(') => return Some(BANNED),
                _ => return Some(FLAGS),
            },
            '+' if was => return Some(BANNED),
            '?' if was => {}
            '*' | '+' | '?' => repeated = true,
            '{' => {
                let mut ahead = chars.clone();
                if count(&mut ahead).is_some() {
                    (chars, repeated) = (ahead, true);
                }
            }
            _ => {}
        }
    }
    None
}

fn skip_class(chars: &mut Peekable<Chars<'_>>) {
    chars.next_if_eq(&'^');
    while let Some(c) = chars.next() {
        match c {
            ']' => return,
            '\\' => {
                chars.next();
            }
            _ => {}
        }
    }
}

fn digits(chars: &mut Peekable<Chars<'_>>) -> Option<u64> {
    let mut out: Option<u64> = None;
    while let Some(digit) = chars.peek().and_then(|c| c.to_digit(10)) {
        chars.next();
        let before = out.unwrap_or(0).saturating_mul(10);
        out = Some(before.saturating_add(digit.into()));
    }
    out
}

/// The bounds of a `{…}` after its brace; None where the brace is a plain character
fn count(chars: &mut Peekable<Chars<'_>>) -> Option<(u64, Option<u64>)> {
    let lo = digits(chars);
    let comma = chars.next_if_eq(&',').is_some();
    let hi = digits(chars);
    chars.next_if_eq(&'}')?;
    match (lo, comma) {
        (None, false) => None,
        (lo, false) => Some((lo.unwrap_or(0), lo)),
        (lo, true) => Some((lo.unwrap_or(0), hi)),
    }
}

/// The pattern as written: its alternatives, each a sequence of parts
fn written(chars: &mut Peekable<Chars<'_>>) -> Result<Alternatives, &'static str> {
    let (mut alternatives, mut sequence) = (Vec::new(), Vec::new());
    while let Some(c) = chars.next_if(|c| *c != ')') {
        let mut group = None;
        match c {
            '|' => {
                alternatives.push(std::mem::take(&mut sequence));
                continue;
            }
            '(' => {
                if chars.next_if_eq(&'?').is_some() {
                    chars.next_if_eq(&':');
                }
                group = Some(written(chars)?);
                chars.next();
            }
            '[' => {
                chars.next_if_eq(&'^');
                if chars.peek() == Some(&']') {
                    return Err(CLASS);
                }
                skip_class(chars);
            }
            '\\' => {
                chars.next();
            }
            _ => {}
        }
        let mut ahead = chars.clone();
        let bounds = match ahead.next() {
            Some('?') => Some((0, Some(1))),
            Some('*') => Some((0, None)),
            Some('+') => Some((1, None)),
            Some('{') => count(&mut ahead),
            _ => None,
        };
        let (lo, hi) = match bounds {
            Some(bounds) => {
                ahead.next_if_eq(&'?');
                *chars = ahead;
                bounds
            }
            None => (1, Some(1)),
        };
        sequence.push(Part { lo, hi, group });
    }
    alternatives.push(sequence);
    Ok(alternatives)
}

/// Whether the group repeats, is optional or has alternatives inside
fn complex(alternatives: &Alternatives) -> bool {
    alternatives.len() > 1
        || alternatives.iter().flatten().any(|part| {
            (part.lo, part.hi) != (1, Some(1)) || part.group.as_ref().is_some_and(complex)
        })
}

#[derive(Default)]
struct Shape {
    repeats: u32,
    wide: u32,
}

fn too_many_ways(most: u64, wide: &str) -> String {
    format!(
        "A regular expression can have at most {most} ways through its alternatives (a|b) and optional \
         parts (?) together{wide}: more can make matching very slow."
    )
}

impl Shape {
    /// The ways through the alternatives and optional parts, which side by side multiply
    fn walk(&mut self, alternatives: &Alternatives) -> Result<u64, String> {
        let mut total = 0u64;
        for sequence in alternatives {
            let mut ways = 1u64;
            for part in sequence {
                let inner = match &part.group {
                    Some(group) => self.walk(group)?,
                    None => 1,
                };
                if (part.lo, part.hi) != (1, Some(1)) {
                    self.repeats += 1;
                    if self.repeats > REPEATS {
                        return Err(format!(
                            "A regular expression can repeat at most {REPEATS} things (*, +, ? or {{…}})."
                        ));
                    }
                    if part.lo > BOUND || part.hi.is_some_and(|hi| hi > BOUND) {
                        return Err(format!("A repeat count can be at most {BOUND}."));
                    }
                }
                match part.hi {
                    Some(1) => ways = ways.saturating_mul(u64::from(part.lo == 0) + inner),
                    Some(0) => ways = ways.saturating_mul(inner),
                    _ => {
                        self.wide += 1;
                        if self.wide > WIDE {
                            return Err(format!(
                                "A regular expression can have at most {WIDE} repeats that match more than once \
                                 (*, + or {{…}}): more can make matching very slow."
                            ));
                        }
                        if part.group.as_ref().is_some_and(complex) {
                            return Err("A repeat around something that itself repeats, is optional or has \
                                        alternatives, like (a+)+, (a?){20} or (a|b)*, can make matching very \
                                        slow, so it isn't allowed."
                                .to_owned());
                        }
                    }
                }
                if ways > WAYS {
                    return Err(too_many_ways(WAYS, ""));
                }
            }
            total = total.saturating_add(ways);
        }
        if total > WAYS {
            return Err(too_many_ways(WAYS, ""));
        }
        Ok(total)
    }
}

/// `safe_regex`: nothing for a pattern of the subset, else the words it is refused in
pub(super) fn safe(pattern: &str) -> Result<(), String> {
    if pattern.chars().nth(LONGEST).is_some() {
        return Err(format!(
            "A regular expression can be at most {LONGEST} characters."
        ));
    }
    // a lookbehind is refused as banned below, whatever its width
    let ahead = pattern.replace("(?<=", "(?=").replace("(?<!", "(?!");
    let compiled = Regex::new(&ahead, Flags::default());
    if fault(pattern).is_some() || matches!(compiled, Err(ReError::BadPattern)) {
        return Err(invalid(pattern));
    }
    if pattern.contains("(?#") {
        return Err(NAMED.to_owned());
    }
    if let Some(words) = banned(pattern) {
        return Err(words.to_owned());
    }
    let alternatives = written(&mut pattern.chars().peekable())?;
    let mut shape = Shape::default();
    let ways = shape.walk(&alternatives)?;
    if shape.wide == WIDE && ways > WAYS_WIDE {
        let with = format!(" with {WIDE} repeats that match more than once");
        return Err(too_many_ways(WAYS_WIDE, &with));
    }
    Ok(())
}
