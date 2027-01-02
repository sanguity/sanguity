//! Lab names as they are shown, and how many results a lab day is said to hold, as `server/importers/common.py` has
//! them. A name shown is display text: no key or match is made from it. Every rule reads a name once through.

use std::collections::{BTreeSet, HashMap, HashSet};

use indexmap::{IndexMap, IndexSet};
use pycompat::json::{Int, Value, py_str};
use pycompat::text::{Major, decimal, first, is_space, join_words, lower, major, strip};

use crate::labs::build::{day_sub, day_title};
use crate::labs::names::{LabNames, truthy};
use crate::snapshot::records::{Event, Map};
use crate::snapshot::unread::Unread;

/// The longest name the tidy rules change, in characters
const TIDY_LENGTH: usize = 200;

/// The words of a name in capitals that are words and not abbreviations, as the page has them
const LAB_WORDS: &str = "AND OR OF WITH W/ W/O TO FOR IN ON BY NO PLUS ONLY SED RATE TIME IRON UREA FREE CELL RED GAS \
    ACID URIC DIFF QUAL TEST BODY MASS ZINC LEAD BONE SWAB REACTIVE HYDROXY SPECIFIC TYPE DRUG GAP AUTO MONO GRAM HIGH \
    LOW COMP HEP VIT MAG PHOS FLU PREG BETA PAP TOX LOAD CORD BASE FAST HOUR SITE SKIN BILE STOOL";

/// The starts of a white-cell word
const CELLS: [&str; 14] = [
    "neut", "lymph", "mono", "eos", "baso", "band", "blast", "seg", "gran", "myelo", "promyel",
    "metamyel", "nrbc", "retic",
];

/// A character the page takes off the ends of a text to see whether it is blank
fn page_space(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r'
            | ' '
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
            | '\u{feff}'
    )
}

/// A name "<lab> (<org>)" as its lab and org, where `has` knows the lab; the longest lab is read first. Never a name
/// told apart by its code.
fn suffixed(name: &str, longest: usize, has: impl Fn(&str) -> bool) -> Option<(&str, &str)> {
    if !name.ends_with(')') || name.contains(" (LOINC ") {
        return None;
    }
    // only a start as long as a lab's name can be one
    let mut head = first(name, longest.saturating_add(2));
    while let Some(at) = head.rfind(" (") {
        let (lab, rest) = name.split_at_checked(at)?;
        let org = rest.get(2..rest.len().saturating_sub(1));
        if !lab.is_empty()
            && has(lab)
            && let Some(org) = org.filter(|org| !org.is_empty())
        {
            return Some((lab, org));
        }
        head = name.get(..at)?;
    }
    None
}

/// `lab_display`: Sanguity's name for the listed lab a series is named for, by its canonical name alone
pub fn display(name: &str, list: &LabNames) -> Option<String> {
    if let Some(display) = list.display_of(name) {
        return Some(display.to_owned());
    }
    let (lab, org) = suffixed(name, list.longest(), |lab| list.display_of(lab).is_some())?;
    if list.knows(&lower(strip(name))) {
        return None;
    }
    Some(format!("{} ({org})", list.display_of(lab)?))
}

/// Whether the list knows a series name: a lab's name or alias, or one in a second unit
pub fn known(name: &str, list: &LabNames) -> bool {
    list.knows(&lower(strip(name)))
        || suffixed(name, list.longest(), |lab| list.has_lab(lab)).is_some()
}

fn is_lab_word(word: &str) -> bool {
    LAB_WORDS
        .split_ascii_whitespace()
        .any(|known| known == word)
}

/// Whether a word in capitals starts as an English word does, with a vowel or a consonant or cluster and then one
fn starts_as_a_word(word: &[u8]) -> bool {
    let vowel = |c: &u8| b"AEIOUY".contains(c);
    let two = |a: u8, b: u8| {
        matches!(
            (a, b),
            (
                b'B' | b'C' | b'D' | b'F' | b'G' | b'K' | b'P' | b'T',
                b'L' | b'R'
            ) | (b'C' | b'P' | b'T' | b'W', b'H')
                | (
                    b'S',
                    b'C' | b'K' | b'P' | b'T' | b'L' | b'R' | b'H' | b'M' | b'N' | b'Q' | b'W'
                )
                | (b'D' | b'T', b'W')
                | (b'W', b'R')
                | (b'G' | b'K' | b'P', b'N')
                | (b'P', b'S' | b'T')
                | (b'R', b'H')
        )
    };
    let three = |a: u8, b: u8, c: u8| {
        matches!(
            (a, b, c),
            (b'C' | b'P' | b'T' | b'W', b'H', b'L' | b'R')
                | (b'S', b'C' | b'K' | b'P' | b'T', b'L' | b'R' | b'H')
        )
    };
    match word {
        [a, ..] if vowel(a) => true,
        [_, b, ..] if vowel(b) => true,
        &[a, b, ref c, ..] if vowel(c) && two(a, b) => true,
        &[a, b, c, ref d, ..] => vowel(d) && three(a, b, c),
        _ => false,
    }
}

/// A run of capitals in a panel's name: lower case where it is a word
fn panel_part(run: &str) -> bool {
    let bytes = run.as_bytes();
    let hard_end = bytes
        .iter()
        .rev()
        .take(3)
        .all(|c| !b"AEIOUYHLRST".contains(c));
    is_lab_word(run) || (bytes.len() > 4 && starts_as_a_word(bytes) && !hard_end)
}

/// `text` added to `out`, each of its runs of capitals in lower case where `lowered` says so
fn lower_runs(text: &str, out: &mut String, lowered: impl Fn(&str) -> bool) {
    let mut rest = text;
    while !rest.is_empty() {
        let after = rest.trim_start_matches(|c: char| c.is_ascii_uppercase());
        let run = rest.get(..rest.len() - after.len()).unwrap_or_default();
        if lowered(run) {
            out.push_str(&run.to_ascii_lowercase());
        } else {
            out.push_str(run);
        }
        let next = after.trim_start_matches(|c: char| !c.is_ascii_uppercase());
        out.push_str(after.get(..after.len() - next.len()).unwrap_or_default());
        rest = next;
    }
}

/// One word of a panel's name, with the "/" that may end it
fn panel_word(token: &str, out: &mut String) {
    let word = token.strip_suffix('/').unwrap_or(token);
    if is_lab_word(token) {
        out.push_str(&word.to_ascii_lowercase());
    } else if word.contains(|c: char| c.is_ascii_digit()) {
        lower_runs(word, out, is_lab_word);
    } else {
        lower_runs(word, out, panel_part);
    }
    out.push_str(token.get(word.len()..).unwrap_or_default());
}

/// The length of the word of a panel's name that `rest` starts with, 0 where it starts with none
fn token_length(rest: &str) -> usize {
    let part = |c: char| c.is_ascii_uppercase() || c.is_ascii_digit();
    if let Some(after) = rest.strip_prefix("W/O")
        && !after.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
    {
        return "W/O".len();
    }
    let mut after = rest.trim_start_matches(part);
    if after.len() == rest.len() {
        return 0;
    }
    while let Some(next) = after
        .strip_prefix('-')
        .filter(|next| next.starts_with(part))
    {
        after = next.trim_start_matches(part);
    }
    after = after.strip_prefix('/').unwrap_or(after);
    rest.len() - after.len()
}

/// `panel_name`: a name in capitals in sentence case, its abbreviations kept; one with a lower-case letter as it is
pub fn panel(name: &str) -> String {
    if name.contains(|c: char| c.is_ascii_lowercase()) {
        return name.to_owned();
    }
    let mut out = String::with_capacity(name.len());
    let mut rest = name;
    while let Some(c) = rest.chars().next() {
        let mut length = token_length(rest);
        if length == 0 {
            length = c.len_utf8();
            out.push(c);
        } else {
            panel_word(rest.get(..length).unwrap_or_default(), &mut out);
        }
        rest = rest.get(length..).unwrap_or_default();
    }
    // the first letter or digit, where it is a letter now in lower case
    if let Some(at) = out.find(|c: char| c.is_ascii_alphanumeric())
        && let Some(letter) = out.get_mut(at..=at)
    {
        letter.make_ascii_uppercase();
    }
    out
}

/// `(base, tail)`: the brackets that end a name, with the space before them. None where a bracket is anywhere else,
/// they don't pair up or nothing comes before them.
fn split_tail(name: &str) -> Option<(&str, &str)> {
    let Some(at) = name.find('(') else {
        return (!name.contains(')')).then_some((name, ""));
    };
    let (head, tail) = name.split_at_checked(at)?;
    if head.contains(')') {
        return None;
    }
    let mut depth = 0_usize;
    for c in tail.chars() {
        match c {
            '(' => depth += 1,
            ')' => depth = depth.checked_sub(1)?,
            c if depth == 0 && !is_space(c) => return None,
            _ => {}
        }
    }
    if depth != 0 {
        return None;
    }
    name.split_at_checked(head.trim_end_matches(is_space).len())
}

/// A name without one ":" or " -" at its end, nor the spaces before it
fn trail(name: &str) -> &str {
    let trimmed = name.trim_end_matches(is_space);
    if let Some(before) = trimmed.strip_suffix(':') {
        return before.trim_end_matches(is_space);
    }
    match trimmed.strip_suffix('-') {
        Some(before) if before.ends_with(is_space) => before.trim_end_matches(is_space),
        _ => name,
    }
}

/// `text` without `word`, in any case, at its end
fn ending<'a>(text: &'a str, word: &str) -> Option<&'a str> {
    let (before, end) = text.split_at_checked(text.len().checked_sub(word.len())?)?;
    end.eq_ignore_ascii_case(word).then_some(before)
}

/// `text` without `word` at its end, where it stands there as a word
fn ending_word<'a>(text: &'a str, word: &str) -> Option<&'a str> {
    ending(text, word)
        .filter(|before| !before.ends_with(|c: char| c.is_ascii_alphanumeric() || c == '_'))
}

/// A name without ", Auto" after a "%" or "Absolute"
fn without_auto(name: &str) -> String {
    let before = ending(name, "auto")
        .and_then(|rest| rest.trim_end_matches(' ').strip_suffix(','))
        .filter(|rest| rest.ends_with('%') || ending_word(rest, "absolute").is_some());
    before.unwrap_or(name).to_owned()
}

fn has_cell_word(text: &str) -> bool {
    let mut after_word = false;
    text.char_indices().any(|(at, c)| {
        let starts = !after_word;
        after_word = c.is_ascii_alphanumeric() || c == '_';
        starts
            && CELLS.iter().any(|cell| {
                text.get(at..at + cell.len())
                    .is_some_and(|start| start.eq_ignore_ascii_case(cell))
            })
    })
}

/// A name without its last qualifier, and the qualifier's words; the name whole where what is left has no letter or
/// digit or still ends in one
fn peel(base: &str) -> (&str, Option<&'static str>) {
    // each of the words follows a space
    let found = if let Some(before) = base.strip_suffix('%') {
        Some((before, "%"))
    } else {
        [
            (ending(base, "percent"), "%"),
            (ending(base, "relative"), "%"),
            (ending(base, "absolute"), "absolute"),
            (base.strip_suffix("UA"), "urine"),
            (base.strip_suffix("CSF"), "CSF"),
        ]
        .into_iter()
        .find_map(|(before, said)| Some((before.filter(|before| before.ends_with(' '))?, said)))
    };
    let Some((before, said)) = found else {
        return (base, None);
    };
    let rest = before.trim_end_matches([' ', ',']);
    let lowered = rest.to_ascii_lowercase();
    let holds = |words: &[&str]| words.iter().any(|word| lowered.contains(word));
    let still = rest.ends_with('%')
        || ["percent", "relative", "absolute", "abs", "UA", "CSF"]
            .iter()
            .any(|word| ending_word(rest, word).is_some());
    // "relative" is a percentage only after a white-cell word
    let needs_cell = ending(base, "relative").is_some();
    if !rest.contains(|c: char| c.is_ascii_alphanumeric())
        || (needs_cell && !has_cell_word(rest))
        || still
        || (said == "urine" && holds(&["urin", "uric", "serum", "plasma"]))
        || (said == "CSF" && holds(&["csf", "spinal"]))
    {
        return (base, None);
    }
    (rest, Some(said))
}

fn tidy_once(name: &str) -> String {
    let Some((base, tail)) = split_tail(name) else {
        return name.to_owned();
    };
    let capitals = !base.contains(|c: char| c.is_ascii_lowercase());
    let mut trimmed = trail(base);
    if !trimmed.contains(|c: char| c.is_ascii_alphanumeric()) {
        trimmed = base;
    }
    let trimmed = without_auto(trimmed);
    let (rest, qualifier) = peel(&trimmed);
    let mut out = if capitals {
        panel(rest)
    } else {
        rest.to_owned()
    };
    if let Some(qualifier) = qualifier {
        out.push_str(" (");
        out.push_str(qualifier);
        out.push(')');
    }
    out.push_str(tail);
    out
}

/// `tidy_lab_name`: a name the list doesn't know, as it is shown. Its spacing is collapsed, and a short ASCII name is
/// tidied where tidying it again would leave it the same.
pub fn tidy(name: &str) -> String {
    let spaced = join_words(name);
    if spaced.is_empty() || !spaced.is_ascii() || spaced.len() > TIDY_LENGTH {
        return spaced;
    }
    let once = tidy_once(&spaced);
    if tidy_once(&once) == once {
        once
    } else {
        spaced
    }
}

/// Whether `shown` differs from `name` beyond its spacing
fn differs(shown: &str, name: &str) -> bool {
    !shown.is_empty() && join_words(shown) != join_words(name)
}

/// `sanguity_name`: the name a series is shown by whatever else is charted, where that isn't the name itself
pub fn sanguity(name: &str, list: &LabNames) -> Option<String> {
    let built = display(name, list).or_else(|| (!known(name, list)).then(|| tidy(name)));
    built.filter(|built| differs(built, name))
}

/// A name for telling two apart as people read them: letter case and everything but letters and digits aside
pub fn loose(name: &str) -> String {
    lower(name)
        .chars()
        .filter(|&c| matches!(major(c), Major::L | Major::N))
        .collect()
}

/// `lab_names`: the name shown for each of the series and rows that has another than its own, none reading as another
/// series' name. `reserved` are series charted beside the labs that aren't labs.
pub fn names(
    series: &[&str],
    rows: &[&str],
    reserved: &[&str],
    list: &LabNames,
) -> IndexMap<String, String> {
    let blank = |name: &&str| strip(name).is_empty();
    let charted: IndexSet<&str> = series.iter().copied().filter(|n| !blank(n)).collect();
    let mut every = charted.clone();
    every.extend(rows.iter().copied().filter(|n| !blank(n)));

    let mut taken: HashMap<String, usize> = HashMap::new();
    for name in &charted {
        *taken.entry(loose(name)).or_default() += 1;
    }
    let reserved: HashSet<String> = reserved
        .iter()
        .filter(|n| !blank(n) && !charted.contains(*n))
        .map(|n| loose(n))
        .collect();
    for name in reserved {
        *taken.entry(name).or_default() += 1;
    }

    let listed: HashSet<String> = list.spellings().map(loose).collect();
    let mut shown: Vec<(&str, String, String)> = Vec::new();
    for name in every {
        let mut built = display(name, list);
        if built.is_none() && !known(name, list) {
            let tidied = tidy(name);
            // it would say it is charted as a listed lab
            if listed.contains(&loose(&tidied)) {
                continue;
            }
            built = Some(tidied);
        }
        if let Some(built) = built.filter(|built| differs(built, name)) {
            let read = loose(&built);
            shown.push((name, built, read));
        }
    }

    // of the series alone: rows aren't tests
    let mut alike: HashMap<&str, usize> = HashMap::new();
    for (name, _, read) in &shown {
        if charted.contains(name) {
            *alike.entry(read).or_default() += 1;
        }
    }
    let clear = |name: &str, read: &str| {
        let own = charted.contains(name);
        let its_own = usize::from(own && read == loose(name));
        taken.get(read).copied().unwrap_or_default() <= its_own
            && alike.get(read).copied().unwrap_or_default() <= usize::from(own)
    };
    shown
        .iter()
        .filter(|(name, _, read)| clear(name, read))
        .map(|(name, built, _)| ((*name).to_owned(), built.clone()))
        .collect()
}

/// A text that isn't blank as the page has it
pub(crate) fn page_text(v: Option<&Value>) -> Option<&str> {
    match v {
        Some(Value::Str(text)) if !text.trim_matches(page_space).is_empty() => Some(text),
        _ => None,
    }
}

/// The value at `name`, where `v` is an object
fn held<'a>(v: &'a Value, name: &str) -> Option<&'a Value> {
    match v {
        Value::Object(map) => map.get(name),
        _ => None,
    }
}

/// `display_name`: the name a series is shown by. The user's own comes first, then Sanguity's (`shown`, what `names`
/// gave) unless that reads as a name the user gave another series, then the name itself.
pub fn chosen(name: &str, nicknames: &Value, shown: &Value) -> String {
    if let Some(own) = page_text(held(nicknames, name)) {
        return own.to_owned();
    }
    if let Some(built) = page_text(held(shown, name)) {
        let read = loose(built);
        let taken = matches!(nicknames, Value::Object(map) if map
            .iter()
            .any(|(_, v)| page_text(Some(v)).is_some_and(|v| loose(v) == read)));
        if !taken {
            return built.to_owned();
        }
    }
    name.to_owned()
}

/// `renamed`: whether the user gave a series a name of its own, other than its name and Sanguity's name for it. A
/// `shown` of null says there are no records at hand, and Sanguity's name is then `sanguity`'s.
pub fn renamed(name: &str, nicknames: &Value, shown: &Value, list: &LabNames) -> bool {
    let Some(own) = page_text(held(nicknames, name)).map(loose) else {
        return false;
    };
    if own == loose(name) {
        return false;
    }
    let built = match shown {
        Value::Null => sanguity(name, list).map(Value::Str),
        _ => held(shown, name).cloned(),
    };
    page_text(built.as_ref()).is_none_or(|built| own != loose(built))
}

/// What follows the count in a lab day's title worded as `day_title` words it
fn after_count(title: &str) -> Option<&str> {
    let words = title.trim_start_matches(|c| decimal(c).is_some());
    if words.len() == title.len() {
        return None;
    }
    let rest = words.strip_prefix(" lab result")?;
    let rest = rest.strip_prefix('s').unwrap_or(rest);
    (rest.is_empty() || rest == "\n" || rest.starts_with(" · ")).then_some(rest)
}

/// `lab_day_counted`: a lab day's body (an event without its id) said for what it holds, from the details of each
/// labitem it lists. A title that counts results, and with it the subtitle of orders, and the count of flagged
/// results; the body as it is where no labitem has a row.
pub fn day_counted(body: &Map, items: &[Option<&Value>]) -> Map {
    let mut count = 0;
    let mut flagged = 0_i64;
    for item in items.iter().flatten() {
        if let Some(Value::Array(rows)) = held(item, "rows") {
            for row in rows.iter().filter(|row| **row != Value::Null) {
                count += 1;
                if matches!(row, Value::Array(cells) if cells.get(4).is_some_and(truthy)) {
                    flagged += 1;
                }
            }
        }
    }
    let mut out = body.clone();
    if count == 0 {
        return out;
    }
    out.remove("abn");
    let title = match out.get("title") {
        Some(Value::Str(title)) => {
            after_count(title).map(|rest| format!("{}{rest}", day_title(count)))
        }
        _ => None,
    };
    if let Some(title) = title {
        out.insert("title", Value::Str(title));
        let orders: Option<Vec<&Value>> = items
            .iter()
            .map(|item| item.and_then(|item| held(item, "order")))
            .collect();
        if let Some(orders) = orders {
            let orders: BTreeSet<String> = orders
                .into_iter()
                .filter(|order| truthy(order))
                .map(py_str)
                .collect();
            let orders: Vec<&str> = orders.iter().map(String::as_str).collect();
            out.insert("sub", Value::Str(day_sub(&orders)));
        }
    }
    if flagged != 0 {
        out.insert("abn", Value::Int(Int::Small(flagged)));
    }
    out
}

/// `lab_days_counted`: `day_counted` for the lab days of these ids, each said in place for the labitems its details
/// list
pub fn days_counted(events: &mut [Event], details: &Map, days: &BTreeSet<String>) {
    let text = |v: Option<&Value>| py_str(v.unwrap_or(&Value::Null));
    let places: HashMap<String, usize> = events
        .iter()
        .enumerate()
        .map(|(at, event)| (text(event.get("id").as_deref()), at))
        .collect();
    for day in days {
        let Some(detail) = details.get(day) else {
            continue;
        };
        let (Some(Value::Str(kind)), Some(Value::Array(ids))) =
            (held(detail, "type"), held(detail, "ids"))
        else {
            continue;
        };
        let Some(event) = places.get(day).and_then(|&at| events.get_mut(at)) else {
            continue;
        };
        if kind != "labday" {
            continue;
        }
        let items: Vec<Option<&Value>> = ids.iter().map(|id| details.get(&py_str(id))).collect();
        let mut body = event.clone().write();
        let Some(id) = body.remove("id") else {
            continue;
        };
        let mut said = Map::new();
        said.insert("id", id);
        for (key, value) in day_counted(&body, &items) {
            said.insert(key.as_str().to_owned(), value);
        }
        // what doesn't fit a typed field was counted when the event was first read
        *event = Event::read(said, &mut Unread::default());
    }
}
