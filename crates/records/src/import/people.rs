//! Whose records an upload says it holds: the names and birth dates its files give, for the review to show beside the
//! profile's

use std::collections::BTreeSet;
use std::fmt;

use pycompat::date::Date;
use pycompat::text::{casefold, combining, decimal, first, is_word, join_words, nfkd, strip};

/// People said of one upload before "and more"; one more than these is kept, so that there are more can be said
pub const MOST: usize = 10;
/// Characters of a name
pub const NAME_MAX: usize = 200;

/// One person as a file gives them: "" for what it doesn't say
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Person {
    pub name: String,
    /// YYYY-MM-DD
    pub born: String,
}

impl fmt::Debug for Person {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Person")
    }
}

/// The review's notice
#[derive(Clone, PartialEq, Eq)]
pub struct Said {
    pub text: Vec<String>,
    /// A birth date or name isn't the profile's, or there's more than one person or name
    pub differs: bool,
}

impl fmt::Debug for Said {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Said")
            .field("text", &self.text.len())
            .field("differs", &self.differs)
            .finish()
    }
}

/// A person of a name and a birth date as a file writes them; None where neither says anything
pub fn person(name: &str, born: &str) -> Option<Person> {
    let name = first(&join_words(name), NAME_MAX).to_owned();
    let born = born_of(strip(born)).unwrap_or_default();
    (!name.is_empty() || !born.is_empty()).then_some(Person { name, born })
}

/// The day a text begins with, YYYY-MM-DD or YYYYMMDD, where there is such a day
fn born_of(text: &str) -> Option<String> {
    let mut rest = text;
    let mut digits = |n: usize, dash: bool| {
        if dash {
            rest = rest.strip_prefix('-').unwrap_or(rest);
        }
        let (head, tail) = rest.split_at_checked(n)?;
        rest = tail;
        head.bytes().all(|b| b.is_ascii_digit()).then_some(head)
    };
    let year = digits(4, false)?;
    let month = digits(2, true)?;
    let day = digits(2, true)?;
    Date::parse(&format!("{year}-{month}-{day}")).map(|d| d.isoformat())
}

/// The letters NFKD leaves whole, and the marks a name is written with or without
fn evened(c: char) -> Option<&'static str> {
    Some(match c {
        'ø' | 'Ø' => "o",
        'æ' | 'Æ' => "ae",
        'œ' | 'Œ' => "oe",
        'đ' | 'Đ' => "d",
        'ł' | 'Ł' => "l",
        '\'' | '’' | 'ʼ' | '`' => "",
        _ => return None,
    })
}

/// A name's words, without accents, case or titles
fn words(name: &str) -> BTreeSet<String> {
    let mut even = String::with_capacity(name.len());
    for c in name.chars() {
        match evened(c) {
            Some(as_written) => even.push_str(as_written),
            None => even.push(c),
        }
    }
    let mut flat = nfkd(&even);
    flat.retain(|c| combining(c) == 0);
    casefold(&flat)
        .split(|c| !is_word(c) || c == '_' || decimal(c).is_some())
        .filter(|w| !matches!(*w, "" | "mr" | "mrs" | "ms" | "miss" | "dr" | "mx"))
        .map(str::to_owned)
        .collect()
}

/// Whether two names can be one person's: every word of one among the other's, a single letter as the first of a word,
/// whatever their order, case or accents
pub fn same_name(a: &str, b: &str) -> bool {
    let (a, b) = (words(a), words(b));
    let (few, many) = if b.len() < a.len() { (b, a) } else { (a, b) };
    let mut rest: BTreeSet<&String> = many.difference(&few).collect();
    let one_letter = |w: &str| w.chars().nth(1).is_none();
    for word in few.difference(&many) {
        let hit = rest.iter().copied().find(|x| {
            x.chars().next() == word.chars().next() && (one_letter(word) || one_letter(x))
        });
        match hit {
            Some(hit) => rest.remove(hit),
            None => return false,
        };
    }
    !few.is_empty()
}

fn same(a: &Person, name: &str, born: &str) -> bool {
    if !a.born.is_empty() && !born.is_empty() && a.born != born {
        return false;
    }
    if !a.name.is_empty() && !name.is_empty() {
        same_name(&a.name, name)
    } else {
        !a.born.is_empty() && a.born == born
    }
}

/// Whether one the files name is the profile's own person, by name, else by birth date
pub fn is_of(p: &Person, name: &str, born: &str) -> bool {
    same(p, name, born)
}

/// What both say of one person: the longer name, and a birth date where either has one
fn join(a: &mut Person, b: Person) {
    if b.name.chars().count() > a.name.chars().count() {
        a.name = b.name;
    }
    if a.born.is_empty() {
        a.born = b.born;
    }
}

/// Each person once, with all that is said of them, in the order met, and at most one more than [`MOST`]. One said only
/// by birth date and one only by name, where there is one of each, are taken as one.
pub fn distinct(found: Vec<Person>) -> Vec<Person> {
    let mut out: Vec<Person> = Vec::new();
    for x in found {
        let Some(mut p) = person(&x.name, &x.born) else {
            continue;
        };
        let mut at = out.len();
        // joined, it may be another's too
        while let Some(i) = out.iter().position(|o| same(o, &p.name, &p.born)) {
            at = at.min(i);
            let mut had = out.remove(i);
            join(&mut had, p);
            p = had;
        }
        out.insert(at.min(out.len()), p);
        out.truncate(MOST + 1);
    }
    let only = |empty: fn(&Person) -> bool| {
        let mut of = out.iter().enumerate().filter(|(_, p)| empty(p));
        match (of.next(), of.next()) {
            (Some((at, _)), None) => Some(at),
            _ => None,
        }
    };
    let unnamed = only(|p| p.name.is_empty());
    let undated = only(|p| p.born.is_empty());
    if let (Some(unnamed), Some(undated)) = (unnamed, undated) {
        let nameless = out.remove(unnamed);
        let at = undated - usize::from(undated > unnamed);
        if let Some(named) = out.get_mut(at) {
            join(named, nameless);
        }
    }
    out
}

/// "Jan 5, 1990"
fn day(born: &str) -> String {
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let said = Date::parse(born).and_then(|d| {
        let month = MONTHS.get(usize::from(d.month).checked_sub(1)?)?;
        Some(format!("{month} {}, {}", d.day, d.year))
    });
    said.unwrap_or_else(|| born.to_owned())
}

/// The names and birth date of people who can be one
fn one_of(people: &[&Person]) -> String {
    let named: Vec<&str> = people
        .iter()
        .map(|p| p.name.as_str())
        .filter(|n| !n.is_empty())
        .collect();
    let names = named.join(" or ");
    match people.first() {
        Some(p) if !p.born.is_empty() => {
            let who = if names.is_empty() {
                "someone born ".to_owned()
            } else {
                format!("{names}, born ")
            };
            who + &day(&p.born)
        }
        _ => names,
    }
}

/// The review's notice, None where the upload names no one. `name`, `born`: the profile's own, "" for none.
///
/// People are counted by their birth dates alone: several names with one birth date, or none, can be one person's or
/// twins', which can't be told.
pub fn said(people: &[Person], name: &str, born: &str) -> Option<Said> {
    if people.is_empty() {
        return None;
    }
    let mut dated: Vec<(&str, Vec<&Person>)> = Vec::new();
    for p in people.iter().filter(|p| !p.born.is_empty()) {
        match dated.iter_mut().find(|(born, _)| *born == p.born) {
            Some((_, of)) => of.push(p),
            None => dated.push((&p.born, vec![p])),
        }
    }
    let undated: Vec<&Person> = people.iter().filter(|p| p.born.is_empty()).collect();
    let each: Vec<Vec<&Person>> = if dated.len() > 1 {
        let groups = dated.iter().map(|(_, of)| of.clone());
        groups.chain(undated.iter().map(|&p| vec![p])).collect()
    } else {
        vec![people.iter().collect()]
    };
    let called: Vec<&str> = people
        .iter()
        .map(|p| p.name.as_str())
        .filter(|n| !n.is_empty())
        .collect();

    let mut text = Vec::new();
    if dated.len() > 1 {
        let n = if dated.len() > MOST {
            format!("more than {MOST}")
        } else if !undated.is_empty() || people.len() > MOST {
            format!("at least {}", dated.len())
        } else {
            dated.len().to_string()
        };
        let listed: Vec<String> = each.iter().take(MOST).map(|of| one_of(of)).collect();
        text.push(format!(
            "This upload holds records of {n} people: {}. Adding it puts them all in this profile.",
            listed.join("; ")
        ));
    } else if people.len() > 1 {
        let names: Vec<&str> = called.iter().take(MOST).copied().collect();
        let more = if called.len() > MOST {
            "; and more"
        } else {
            ""
        };
        let when = dated.first().map_or_else(String::new, |(born, _)| {
            let joined = if undated.is_empty() {
                ", born"
            } else {
                ", and the birth date"
            };
            format!("{joined} {}", day(born))
        });
        text.push(format!(
            "This upload gives more than one name: {}{more}{when}. If they aren't one person, adding it puts them all \
             in this profile.",
            names.join("; ")
        ));
    } else {
        let all: Vec<&Person> = people.iter().collect();
        text.push(format!(
            "This upload says its records are of {}.",
            one_of(&all)
        ));
    }

    let born = Date::parse(born).map_or("", |_| born);
    let odd = !born.is_empty() && people.iter().any(|p| !p.born.is_empty() && p.born != born);
    if odd {
        text.push(format!(
            "This profile's birth date is another: {}.",
            day(born)
        ));
    }
    let another = !name.is_empty()
        && each.iter().any(|of| {
            let mut names = of.iter().filter(|p| !p.name.is_empty()).peekable();
            names.peek().is_some() && !names.any(|p| same_name(&p.name, name))
        });
    if another {
        text.push(format!("This profile has another name: {name}."));
    }
    Some(Said {
        text,
        differs: odd || another || people.len() > 1,
    })
}
