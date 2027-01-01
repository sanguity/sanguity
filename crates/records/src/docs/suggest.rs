//! What is suggested for filing a document from its text, as `server/docsuggest.py` has it: a date, who it's from and a
//! title, each the document's own words or a name its records already hold

use std::collections::HashSet;
use std::sync::OnceLock;

use pycompat::date::Date;
use pycompat::json::{Value, py_str};
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{
    Major, casefold, combining, decimal, first, is_space, join_words, major, nfkd,
};

use super::catalogue::{TITLE_MOST, folded};
use super::held::Work;
use super::rules::{joined, tokens};
use crate::error::{Limit, LogicError};
use crate::labs::names::truthy;
use crate::snapshot::records::{Map, Records};

/// The characters of a text that are read for a date and a title
pub const SCAN: usize = 2000;
pub const NAMES_MOST: usize = 200;
const NAME_LETTERS: usize = 4;
/// The characters before a date that are looked at for a birth date's words
const BEFORE: usize = 24;
const BIRTH: [&str; 3] = ["birth", "dob", "born"];
/// Records whose sub lists who and where
const SUB_KINDS: [&str; 3] = ["visit", "procedure", "imaging"];
const MONTHS: [&str; 12] = [
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
];
/// Words around a person's name
const AROUND: [&str; 12] = [
    "mr", "mrs", "ms", "mx", "miss", "dr", "jr", "sr", "ii", "iii", "iv", "and",
];

macro_rules! month {
    () => {
        r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    };
}

/// Each date's pattern, with the groups of its year, month and day; bounded repeats alone, over at most [`SCAN`]
/// characters
const DATES: [(&str, bool, [usize; 3]); 4] = [
    (r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", false, [1, 2, 3]),
    (
        r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)",
        false,
        [3, 1, 2],
    ),
    (
        concat!(
            r"\b",
            month!(),
            r"\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)"
        ),
        true,
        [3, 1, 2],
    ),
    (
        concat!(
            r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+",
            month!(),
            r"\.?,?\s+(\d{4})(?!\d)"
        ),
        true,
        [3, 2, 1],
    ),
];

struct Patterns {
    dates: Vec<(Regex, [usize; 3])>,
    zip: Regex,
    house: Regex,
    po_box: Regex,
    phone: Regex,
    label: Regex,
    field: Regex,
    brackets: Regex,
}

/// None where one can't be read, which the tests hold never to be
fn patterns() -> Result<&'static Patterns, LogicError> {
    static PATTERNS: OnceLock<Option<Patterns>> = OnceLock::new();
    let read = PATTERNS.get_or_init(|| {
        let new = |pattern: &str, ignore_case: bool| {
            let flags = Flags {
                ignore_case,
                ..Flags::default()
            };
            Regex::new(pattern, flags).ok() // weakened: None is passed on, and nothing is then suggested
        };
        let date = |&(pattern, ignore_case, groups): &(&str, bool, [usize; 3])| {
            Some((new(pattern, ignore_case)?, groups))
        };
        Some(Patterns {
            dates: DATES.iter().map(date).collect::<Option<_>>()?,
            zip: new(r"(?<!\d)\d{5}(?:-\d{4})?(?!\d)", false)?,
            house: new(r"^\d+[a-z]?\s", true)?,
            po_box: new(r"\bp\.?\s*o\.?\s*box\b", true)?,
            // starting with one of these words, never "Telehealth" or "Faxed"
            phone: new(r"(?:tel|phone|fax)\b", true)?,
            label: new(
                r"^(?:dear\b|(?:re|regarding|to|attn|attention)\b|name\s+of\s+(?:the\s+)?(?:patient|member|subscriber|insured)\b|(?:patient|member|subscriber|insured|guarantor|account\s+holder)(?:['\u2019]s)?\b(?:\s+name\b)?|name\b)\s*(?:\(\s*name\s*\))?\s*[:\-\u2013]?\s*",
                false,
            )?,
            field: new(r"\b(?:age|sex|gender|dob|mrn|id)\b\s*(?:[:#]|(?=\d))", false)?,
            brackets: new(r"\([^()]{0,80}\)", false)?,
        })
    });
    read.as_ref().ok_or(LogicError::TooMuch(Limit::RegexSteps))
}

fn given_up(_: ReError) -> LogicError {
    LogicError::TooMuch(Limit::RegexSteps)
}

/// The first full date of the text's first characters that is a real day from 1900 to `today`, and no birth date
pub fn date(text: &str, today: Date) -> Result<Option<String>, LogicError> {
    let flat = join_words(first(text, SCAN));
    let mut found = Vec::new();
    for (pattern, groups) in &patterns()?.dates {
        for m in pattern.find_all(&flat).map_err(given_up)? {
            if let Some((at, _)) = m.span(0) {
                found.push((at, m, *groups));
            }
        }
    }
    found.sort_by_key(|&(at, _, _)| at);
    for (at, m, [year, month, day]) in found {
        let number = |group: usize| {
            m.group(group)?
                .chars()
                .try_fold(0u32, |n, c| Some(n * 10 + u32::from(decimal(c)?)))
        };
        let month = number(month).or_else(|| {
            let name = casefold(first(m.group(month)?, 3));
            let place = MONTHS.iter().position(|&m| m == name)?;
            u32::try_from(place + 1).ok()
        });
        let (Some(year), Some(month), Some(day)) = (number(year), month, number(day)) else {
            continue;
        };
        let iso = format!("{year:04}-{month:02}-{day:02}");
        let Some(real) = Date::parse(&iso) else {
            continue;
        };
        if real.year < 1900 || real.ordinal() > today.ordinal() {
            continue;
        }
        let before = flat.get(..at).unwrap_or_default();
        let from = before
            .char_indices()
            .rev()
            .nth(BEFORE - 1)
            .map_or(0, |b| b.0);
        let before = casefold(before.get(from..).unwrap_or_default());
        if BIRTH.iter().any(|w| before.contains(w)) {
            continue;
        }
        return Ok(Some(iso));
    }
    Ok(None)
}

/// The longest (then the first) of `names` that the text holds as whole words
pub fn provider<'a>(
    text: &str,
    names: &'a [String],
    work: &mut Work,
) -> Result<Option<&'a str>, LogicError> {
    if text.is_empty() {
        return Ok(None);
    }
    work.look(text.len())?;
    let hay = joined(&tokens(text));
    let mut seen = HashSet::new();
    let mut best: Option<(usize, &str)> = None;
    for name in names {
        let length = name.chars().count();
        if length > NAMES_MOST || !seen.insert(casefold(name)) {
            continue;
        }
        let words = tokens(name);
        let letters: usize = words.iter().map(|w| w.chars().count()).sum();
        if letters < NAME_LETTERS {
            continue;
        }
        work.look(hay.len())?;
        if hay.contains(&joined(&words))
            && best.is_none_or(|(long, other)| (length, other) > (long, name.as_str()))
        {
            best = Some((length, name));
        }
    }
    Ok(best.map(|(_, name)| name))
}

/// Whether a line reads as a title
fn a_title(line: &str, patterns: &Patterns) -> Result<bool, LogicError> {
    let length = line.chars().count();
    if !(4..=TITLE_MOST).contains(&length) {
        return Ok(false);
    }
    // words of letters
    let words = line
        .split(|c| !matches!(major(c), Major::L | Major::N) || decimal(c).is_some())
        .filter(|w| !w.is_empty());
    if words.count() < 2 {
        return Ok(false);
    }
    for (pattern, _) in &patterns.dates {
        if pattern.is_match(line).map_err(given_up)? {
            return Ok(false);
        }
    }
    let digits = line.chars().filter(|&c| is_digit(c)).count();
    let phone = patterns.phone.match_start(line).map_err(given_up)?;
    let address = patterns.zip.is_match(line).map_err(given_up)?
        || patterns
            .house
            .match_start(line)
            .map_err(given_up)?
            .is_some()
        || patterns.po_box.is_match(line).map_err(given_up)?;
    let letters = line.chars().filter(|&c| major(c) == Major::L).count();
    Ok(digits < 7 && phone.is_none() && !address && letters * 2 >= length)
}

/// `c.isdigit()`: a decimal digit, or a number written as one
fn is_digit(c: char) -> bool {
    decimal(c).is_some()
        || matches!(c, '²' | '³' | '¹' | '\u{1369}'..='\u{1371}' | '\u{19da}'
        | '\u{2070}' | '\u{2074}'..='\u{2079}' | '\u{2080}'..='\u{2089}' | '\u{2460}'..='\u{2468}'
        | '\u{2474}'..='\u{247c}' | '\u{2488}'..='\u{2490}' | '\u{24ea}' | '\u{24f5}'..='\u{24fd}'
        | '\u{24ff}' | '\u{2776}'..='\u{277e}' | '\u{2780}'..='\u{2788}' | '\u{278a}'..='\u{2792}'
        | '\u{10a40}'..='\u{10a43}' | '\u{10e60}'..='\u{10e68}' | '\u{11052}'..='\u{1105a}'
        | '\u{1f100}'..='\u{1f10a}')
}

/// `text` without case and accents, composed or not
fn plain(text: &str) -> String {
    nfkd(&casefold(text))
        .chars()
        .filter(|&c| combining(c) == 0)
        .collect()
}

/// What is left of `line`, plain, once the labels before a name are taken off, and whether it had one
fn after_labels(line: &str, patterns: &Patterns) -> Result<(String, bool), LogicError> {
    let whole = plain(line);
    let mut rest = whole.as_str();
    let mut labelled = false;
    while let Some(found) = patterns.label.match_start(rest).map_err(given_up)? {
        let Some((_, end)) = found.span(0).filter(|&(_, end)| end > 0) else {
            break;
        };
        let dear = rest.starts_with("dear");
        rest = rest.get(end..).unwrap_or_default();
        labelled = true;
        // "Dear patient" isn't a form's label
        if dear {
            break;
        }
    }
    Ok((rest.to_owned(), labelled))
}

/// Whether only a value follows a field: a number or one short word, to the line's end
fn a_value(rest: &str) -> bool {
    let word = |c: char| c == '_' || matches!(major(c), Major::L | Major::N);
    // where the last word character ends
    let spoken = rest
        .char_indices()
        .rev()
        .find(|&(_, c)| word(c))
        .map_or(0, |(at, c)| at + c.len_utf8());
    let from = rest.len() - rest.trim_start_matches(is_space).len();
    if spoken <= from {
        return true;
    }
    let run = rest.get(from..).unwrap_or_default();
    let run = run.split(is_space).next().unwrap_or_default();
    // one run of anything with a digit in it
    if spoken - from <= run.len() && run.chars().any(|c| decimal(c).is_some()) {
        return true;
    }
    let said = rest.get(from..spoken).unwrap_or_default();
    said.chars().count() <= 6
        && said
            .chars()
            .all(|c| matches!(major(c), Major::L | Major::N) && decimal(c).is_none())
}

/// The words of `text` that aren't only around a name
fn name_words(text: &str) -> Vec<String> {
    let mut words = tokens(text);
    words.retain(|w| !AROUND.contains(&w.as_str()));
    words
}

/// A profile's name, as a line is held to it
struct Person {
    /// Its words, what stands in brackets left out
    own: Vec<String>,
    known: HashSet<String>,
}

impl Person {
    fn of(name: &str, patterns: &Patterns) -> Result<Person, LogicError> {
        let name = plain(name);
        let bare = patterns.brackets.sub(" ", &name, 0).map_err(given_up)?;
        Ok(Person {
            own: name_words(&bare),
            known: name_words(&name).into_iter().collect(),
        })
    }

    fn knows(&self, word: &str) -> bool {
        self.known.contains(word)
    }

    /// Whether `line` is only the person's name, or only a label for it. `after_label`: the line before was a name's
    /// label alone.
    fn only(&self, line: &str, after_label: bool, patterns: &Patterns) -> Result<bool, LogicError> {
        let Some(own_first) = self.own.first() else {
            return Ok(false);
        };
        let (mut rest, labelled) = after_labels(line, patterns)?;
        if let Some((at, end)) = patterns
            .field
            .search(&rest)
            .map_err(given_up)?
            .and_then(|m| m.span(0))
        {
            let named = tokens(rest.get(..at).unwrap_or_default())
                .iter()
                .any(|w| w.chars().nth(1).is_some() && self.knows(w));
            if named || a_value(rest.get(end..).unwrap_or_default()) {
                rest.truncate(at);
            }
        }
        let words = name_words(&rest);
        if words.is_empty() {
            return Ok(labelled);
        }
        let initial = |w: &String| w.chars().nth(1).is_none();
        if words.iter().any(|w| !initial(w) && self.knows(w))
            && words.iter().all(|w| initial(w) || self.knows(w))
        {
            return Ok(true);
        }
        let (before, after) = rest.split_once(',').unwrap_or((&rest, ""));
        let (last, given) = (name_words(before), name_words(after));
        let named = labelled || after_label;
        let first_of = words.first() == Some(own_first);
        if self.own.len() == 1 {
            return Ok(if given.is_empty() {
                named && (2..=3).contains(&words.len()) && first_of
            } else {
                named && last.len() == 1 && given == self.own
            });
        }
        if !given.is_empty() {
            let unknown = given.iter().skip(1).filter(|w| !self.knows(w)).count();
            return Ok(!last.is_empty()
                && last.iter().all(|w| self.knows(w))
                && given.first() == Some(own_first)
                && unknown <= 1);
        }
        Ok((3..=4).contains(&words.len()) && first_of && words.last() == self.own.last())
    }
}

/// `str.splitlines()`, its empty lines among what is left out later
fn lines(text: &str) -> impl Iterator<Item = &str> {
    text.split([
        '\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}',
        '\u{2029}',
    ])
}

/// The first line of the text's first characters that reads as a title and isn't a name of the records alone (a
/// letterhead's) nor only the person's
pub fn title(text: &str, names: &[String], person: &str) -> Result<Option<String>, LogicError> {
    let patterns = patterns()?;
    let named: HashSet<String> = names.iter().map(|n| joined(&tokens(n))).collect();
    let person = Person::of(person, patterns)?;
    let mut after_label = false;
    for line in lines(first(text, SCAN)) {
        let line = folded(line);
        if line.is_empty() {
            continue;
        }
        let (rest, labelled) = after_labels(&line, patterns)?;
        if a_title(&line, patterns)?
            && !named.contains(&joined(&tokens(&line)))
            && !person.only(&line, after_label, patterns)?
        {
            return Ok(Some(line));
        }
        after_label = labelled && tokens(&rest).is_empty();
    }
    Ok(None)
}

/// What the document has already
#[derive(Clone, Copy, Default)]
pub struct Have<'a> {
    pub date: Option<&'a str>,
    pub from: Option<&'a Value>,
    pub title: Option<&'a str>,
}

/// `{"date"?, "from"?, "title"?}` for a document whose text is `text`, each left out where there is none or the
/// document has it already
pub fn of(
    text: &str,
    names: &[String],
    today: Date,
    have: Have<'_>,
    person: &str,
    work: &mut Work,
) -> Result<Map, LogicError> {
    let from = have.from.filter(|f| truthy(f)).map(py_str);
    let found = [
        ("date", date(text, today)?, have.date),
        (
            "from",
            provider(text, names, work)?.map(str::to_owned),
            from.as_deref(),
        ),
        ("title", title(text, names, person)?, have.title),
    ];
    let mut out = Map::new();
    for (key, value, had) in found {
        if let Some(value) = value
            && !value.is_empty()
            && casefold(&value) != casefold(had.unwrap_or_default())
        {
            out.insert(key, Value::Str(value));
        }
    }
    Ok(out)
}

/// The names the records give: each record's From, its who, and the parts of a visit's, procedure's or imaging
/// record's sub
pub fn names_of(records: &Records) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    let mut add = |name: &str| {
        let name = name.trim_matches(is_space);
        if out.len() < NAMES_MOST
            && !name.is_empty()
            && name.chars().nth(NAMES_MOST).is_none()
            && seen.insert(casefold(name))
        {
            out.push(name.to_owned());
        }
        out.len() >= NAMES_MOST
    };
    let text = |value: Option<&Value>| match value {
        Some(Value::Str(s)) => s.clone(),
        _ => String::new(),
    };
    for event in &records.events {
        if let Some(Value::Object(doc)) = event.rest.get("doc") {
            add(&text(doc.get("from")));
        }
        let mut full = add(&text(event.rest.get("who")));
        if SUB_KINDS.contains(&&*event.kind)
            && let Some(Value::Str(sub)) = event.rest.get("sub")
        {
            for part in sub.split(" · ") {
                full = add(part);
                if full {
                    break;
                }
            }
        }
        if full {
            break;
        }
    }
    out
}
