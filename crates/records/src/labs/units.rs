//! What stands after a value's number, as `server/importers/csv_labs.py` reads it: its unit, by shape or as the row's
//! unit spelled again, and a flag. The patterns are written by hand; each text they read is cut to a length first.

use std::cell::OnceCell;
use std::fmt;

use pycompat::text::{decimal, is_word, join_words, lower, split, strip};

use super::names::LabNames;
use super::ranges::flag_words;
use crate::keys::names::unit_for;

/// What was made of the text after a number; "" for none
#[derive(Clone, Default, PartialEq, Eq)]
pub struct After {
    pub unit: String,
    pub flag: String,
}

/// How long each is, none of their text
impl fmt::Debug for After {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("After")
            .field("unit", &self.unit.len())
            .field("flag", &self.flag.len())
            .finish()
    }
}

/// A unit written alone after its number
fn alone(s: &str) -> bool {
    const ALONE: &str = "% g gm gms gram grams mg mcg ug ng pg fg kg lb lbs l dl ml ul mcl nl pl fl mol mmol umol nmol \
        pmol fmol meq mosm iu ui miu mui uiu uui kiu u mu uu ku kua units unit sec secs seconds sek s min minutes h \
        hr hrs hours mm cm in mmhg kpa bpm ph ratio index titer copies cells hpf lpf cfu feu eu au ru hu lu percent \
        inch inches ai mom gpl mpl apl inr mg% g% gm% vol%";
    ALONE.split_ascii_whitespace().any(|unit| unit == s)
        || matches!(
            s,
            "mm hg" | "cu mm" | "s/co ratio" | "index value" | "arb units"
        )
}

/// A word after a unit's own: "g creat", "ml feu"
fn after_unit(s: &str) -> bool {
    matches!(
        s,
        "cr" | "crea"
            | "creat"
            | "creatinine"
            | "krea"
            | "kreatinin"
            | "hb"
            | "hgb"
            | "hemoglobin"
            | "haemoglobin"
            | "a1c"
            | "hba1c"
            | "feu"
            | "ddu"
            | "prot"
            | "protein"
            | "bce"
            | "h2o"
            | "calc"
            | "calculated"
    )
}

/// A word after "%"
fn percent_of(s: &str) -> bool {
    after_unit(s)
        || matches!(
            s,
            "of" | "total"
                | "normal"
                | "activity"
                | "sat"
                | "saturation"
                | "ngsp"
                | "dcct"
                | "rbc"
                | "wbc"
                | "nrbc"
                | "cells"
                | "inhibition"
        )
}

/// How many ASCII digits stand at `i`
fn digits(p: &[u8], i: usize) -> usize {
    p.get(i..)
        .unwrap_or_default()
        .iter()
        .take_while(|b| b.is_ascii_digit())
        .count()
}

/// The end of a power of ten at the start: "x10^3", "10*6", "10 9", "x 10(3)", "x103", "x1000"
fn power(p: &[u8]) -> Option<usize> {
    let at = |i: usize| p.get(i).copied();
    let x = at(0) == Some(b'x');
    let ten = if x {
        1 + usize::from(at(1) == Some(b' '))
    } else {
        0
    };
    if p.get(ten..ten + 2) != Some(b"10".as_slice()) {
        return None;
    }
    let after = ten + 2;
    let mark = |i: usize| matches!(at(i), Some(b'^' | b'*' | b'(' | b'e'));
    let space = |i: usize| at(i) == Some(b' ');
    // a mark, spaces about it or not, or one space
    let exponent = if space(after) && mark(after + 1) {
        Some(after + 2 + usize::from(space(after + 2)))
    } else if mark(after) {
        Some(after + 1 + usize::from(space(after + 1)))
    } else {
        space(after).then_some(after + 1)
    };
    if let Some(from) = exponent
        && let n @ 1..=2 = digits(p, from)
    {
        let end = from + n;
        let bracket = at(end) == Some(b')') && digits(p, end + 1) == 0;
        return Some(end + usize::from(bracket));
    }
    let n = digits(p, after);
    (x && n <= 3).then_some(after + n)
}

/// The end of what a unit counts per, at the start: "1.73", "100", "1", "24"
fn count(p: &[u8]) -> Option<usize> {
    let ends = |end: usize| (digits(p, end) == 0).then_some(end);
    match p {
        [b'1', rest @ ..] => {
            let zeros = rest.iter().take_while(|&&b| b == b'0').count();
            (p.starts_with(b"1.73"))
                .then(|| ends(4))
                .flatten()
                .or_else(|| (zeros <= 3).then(|| ends(1 + zeros)).flatten())
                .or_else(|| (p.starts_with(b"12")).then(|| ends(2)).flatten())
        }
        [b'2', b'4', ..] | [b'4', b'8', ..] | [b'7', b'2', ..] => ends(2),
        _ => None,
    }
}

/// A word of letters that may be a unit: "mg", "tsd.", "mm3", "m^2"
fn unit_word(s: &str) -> bool {
    let rest = s.trim_start_matches(|c: char| c.is_ascii_lowercase() || c == '%');
    let letters = s.len() - rest.len();
    let rest = rest.strip_prefix('.').unwrap_or(rest);
    let marked = rest.strip_prefix(['^', '*']).unwrap_or(rest);
    (1..=14).contains(&letters) && (rest.is_empty() || matches!(marked, "2" | "3"))
}

/// Words, or a digit's look-alike, that are no unit
fn no_unit(s: &str) -> bool {
    matches!(
        s,
        "o" | "i"
            | "or"
            | "to"
            | "and"
            | "see"
            | "note"
            | "no"
            | "not"
            | "repeat"
            | "repeated"
            | "pos"
            | "neg"
            | "positive"
            | "negative"
            | "trace"
            | "normal"
            | "abnormal"
            | "high"
            | "low"
            | "hi"
            | "lo"
    )
}

/// Whether one part of a unit, between its slashes, is one. `first` also says that no count may stand there.
fn unit_part(p: &str, first: bool) -> bool {
    let end = power(p.as_bytes()).or_else(|| count(p.as_bytes()).filter(|_| !first));
    let rest = end.and_then(|end| p.get(end..)).unwrap_or(p);
    let mut words: Vec<&str> = split(rest).collect();
    if words.len() > 1
        && matches!(
            words.first(),
            Some(&("log" | "log10" | "arb" | "gpl" | "mpl" | "cu" | "sq" | "cells"))
        )
    {
        words.remove(0);
    }
    let Some((word, after)) = words.split_first() else {
        return end.is_some() && (first || p == "1.73");
    };
    unit_word(word) && !no_unit(word) && after.iter().all(|w| after_unit(w)) && words.len() < 4
}

/// "100 WBC", in which the 100 is not what a unit counts per
fn hundred(p: &str) -> bool {
    p.strip_prefix("100").is_some_and(|rest| {
        rest.strip_prefix(' ')
            .unwrap_or(rest)
            .starts_with(|c: char| c.is_ascii_lowercase())
    })
}

/// `_is_unit`: whether a text after a number is a unit and nothing else, by its shape. `touching`: no space stands
/// between them, so a letter like a digit starts one only in a unit that is known.
pub fn is_unit(s: &str, touching: bool) -> bool {
    let s = lower(s)
        .replace(['\u{b5}', '\u{3bc}'], "u")
        .replace("e.u.", "eu");
    let s = join_words(&s);
    if s.is_empty() || s.chars().nth(40).is_some() || matches!(s.as_str(), "n/a" | "h/l" | "l/h") {
        return false;
    }
    let after_start = s.trim_start_matches(|c: char| c.is_ascii_lowercase());
    let start = s.get(..s.len() - after_start.len()).unwrap_or_default();
    if touching
        && s.starts_with(['l', 'o', 'i', 's', 'b', 'z'])
        && (start == "l" || !(alone(start) || matches!(start, "osm" | "log" | "bil" | "billion")))
    {
        return false;
    }
    if alone(&s)
        || s.strip_prefix('%')
            .is_some_and(|rest| split(rest).all(percent_of))
    {
        return true;
    }
    let mut parts = s.split('/').map(strip);
    let head = parts.next().unwrap_or_default();
    let rest: Vec<&str> = parts.collect();
    if head.is_empty() {
        // "/hpf", "/100 WBC"; never "/80 mmHg", a second value
        return matches!(rest[..], [one] if unit_part(one, !hundred(one)));
    }
    !rest.is_empty() && unit_part(head, true) && rest.iter().all(|p| unit_part(p, false))
}

/// Whether no letter or digit stands before `i`
fn word_starts(s: &str, i: usize) -> bool {
    !s.get(..i).unwrap_or_default().ends_with(is_word)
}

/// The end of the first of `words` at `i`
fn one_of(s: &str, i: usize, words: &[&str]) -> Option<usize> {
    let rest = s.get(i..)?;
    let word = words.iter().find(|word| rest.starts_with(**word))?;
    Some(i + word.len())
}

/// The end of the first of `words` at `i` that no letter or digit follows
fn whole(s: &str, i: usize, words: &[&str]) -> Option<usize> {
    words.iter().find_map(|word| {
        let end = one_of(s, i, &[word])?;
        (!s.get(end..)?.starts_with(is_word)).then_some(end)
    })
}

/// `s` with what `find` finds at a place, from the left, written as it says: the end of what is found, and the text
fn rewrite(s: &str, find: impl Fn(&str, usize) -> Option<(usize, String)>) -> String {
    let mut out = String::with_capacity(s.len());
    let mut from = 0;
    for (i, c) in s.char_indices() {
        if i < from {
            continue;
        }
        if let Some((end, to)) = find(s, i) {
            out.push_str(&to);
            from = end;
        } else {
            out.push(c);
        }
    }
    out
}

/// `s` with each of `words` that starts a word written as `to`
fn starting(s: &str, words: &[&str], to: &str) -> String {
    rewrite(s, |s, i| {
        let end = one_of(s, i, words).filter(|_| word_starts(s, i))?;
        Some((end, to.to_owned()))
    })
}

const HOURS: &[&str] = &["hours", "hrs", "hr"];

/// `_RESPELL`: spellings `unit_norm` leaves as they are, written as it reads them
fn respell(u: &str) -> String {
    let u = u.replace(['\u{b5}', '\u{3bc}'], "u");
    let u = starting(&u, &["e.u."], "eu");
    let u = u.replace("mcg", "ug").replace("mcl", "ul");
    let thousands = ["thousands/", "thousand/", "thous/", "tsd./", "tsd/"];
    let u = starting(&u, &thousands, "k/");
    let u = starting(
        &u,
        &["millions/", "million/", "mill/", "mio./", "mio/"],
        "m/",
    );
    let billions = ["billions/", "billion/", "bil/", "mrd./", "mrd/", "gpt/"];
    let u = starting(&u, &billions, "10^9/");
    let u = starting(&u, &["trillions/", "trillion/", "tpt/", "t/"], "10^12/");
    let u = rewrite(&u, |s, i| {
        let end = whole(s, i, &["units", "unit"]).filter(|_| word_starts(s, i))?;
        Some((end, "u".to_owned()))
    });
    let u = starting(&u, &["uiu/ml", "uu/ml", "miu/l"], "mu/l");
    // "2 hrs" as "2h"
    let u = rewrite(&u, |s, i| {
        let digit = s
            .get(i..)?
            .chars()
            .next()
            .filter(|c| decimal(*c).is_some())?;
        let after = i + digit.len_utf8();
        let after = after + usize::from(s.get(after..)?.starts_with(' '));
        Some((whole(s, after, HOURS)?, format!("{digit}h")))
    });
    let u = rewrite(&u, |s, i| {
        let end = whole(s, i, HOURS).filter(|_| s.get(..i).is_some_and(|b| b.ends_with('/')))?;
        Some((end, "h".to_owned()))
    });
    // "mg/g creat" as "mg/g"
    let creatinine = [" creatinine", " creat", " crea", " krea", " cr"];
    let u = creatinine
        .iter()
        .find_map(|word| u.strip_suffix(word))
        .filter(|top| ["/g", "/mg", "/mmg"].iter().any(|end| top.ends_with(end)))
        .map_or_else(|| u.clone(), str::to_owned);
    // "% of total Hgb" as "%"
    let of = u.strip_prefix('%').map(|rest| {
        let rest = rest.strip_prefix(' ').unwrap_or(rest);
        let rest = rest.strip_prefix("of ").unwrap_or(rest);
        rest.strip_prefix("total ").unwrap_or(rest)
    });
    if matches!(of, Some("hgb" | "hb" | "hemoglobin" | "a1c" | "hba1c")) {
        "%".to_owned()
    } else {
        u
    }
}

/// A unit's form for `units.py`'s factors: `unit_for`, and a count per litre as one per microlitre
fn form(canon: &str, u: &str) -> String {
    let u = unit_for(canon, &respell(&join_words(&lower(u))));
    match u.as_str() {
        "10*9/l" | "x10e9/l" | "10^9/l" | "giga/l" => "k/ul".to_owned(),
        "10*12/l" | "x10e12/l" | "10^12/l" | "tera/l" => "m/ul".to_owned(),
        _ => u,
    }
}

/// `units._scale`: (what is measured, the power of ten) of an "<amount>/<volume>" unit
fn scale(u: &str) -> Option<(&'static str, i8)> {
    let (top, bottom) = u.split_once('/')?;
    let volume = match bottom {
        "l" => 0,
        "dl" => -1,
        "ml" => -3,
        "ul" => -6,
        "fl" => -15,
        _ => return None,
    };
    let (kind, amount) = match top {
        "g" => ("mass", 0),
        "mg" => ("mass", -3),
        "ug" | "mcg" => ("mass", -6),
        "ng" => ("mass", -9),
        "pg" => ("mass", -12),
        "mol" => ("mol", 0),
        "mmol" => ("mol", -3),
        "umol" => ("mol", -6),
        "nmol" => ("mol", -9),
        "pmol" => ("mol", -12),
        "meq" => ("mol:eq", -3),
        "eq" => ("mol:eq", 0),
        _ => return None,
    };
    Some((kind, amount - volume))
}

/// `_same_unit`: whether two units are one spelled two ways for a test, so that a value in one is the same number in
/// the other
pub fn same_unit(a: &str, b: &str, test: &str, names: &LabNames) -> bool {
    let canon = names.canonical(test, "").unwrap_or_default();
    unit_form(canon, b).is_some_and(|b| is_form(a, &b, canon))
}

/// A unit as it is compared, or none for one too long to be a unit
fn unit_form(canon: &str, u: &str) -> Option<String> {
    u.chars().nth(60).is_none().then(|| form(canon, u))
}

/// Whether `a` is the unit whose form is `b`
fn is_form(a: &str, b: &str, canon: &str) -> bool {
    unit_form(canon, a)
        .is_some_and(|a| a == b || scale(&a).zip(scale(b)).is_some_and(|(a, b)| a == b))
}

/// `_after_number`: the unit and the flag of what follows a value's number: the row's own `unit` again or, where it
/// has none, a unit, and a flag alone, after it or before it. None where it isn't understood whole.
pub fn after_number(
    rest: &str,
    unit: &str,
    touching: bool,
    test: &str,
    names: &LabNames,
) -> Option<After> {
    if rest.chars().nth(80).is_some() {
        return None;
    }
    let words: Vec<&str> = split(rest).collect();
    // ("1l": as likely 11)
    if words.len() > 8 || touching && words.first().is_none_or(|word| *word == "l") {
        return None;
    }
    // the test's listed name and the row's own unit as it is compared, worked out once for all the places tried
    let own = OnceCell::new();
    let is_the_unit = |u: &str| {
        if unit.is_empty() {
            is_unit(u, touching)
        } else {
            let (canon, b) = own.get_or_init(|| {
                let canon = names.canonical(test, "").unwrap_or_default();
                (canon, unit_form(canon, unit))
            });
            b.as_deref().is_some_and(|b| is_form(u, b, canon))
        }
    };
    // ("2 l" a volume, "2 L" low, unless L is the row's unit)
    if is_the_unit(rest) && (!unit.is_empty() || !matches!(rest, "H" | "L")) {
        return Some(After {
            unit: rest.to_owned(),
            flag: String::new(),
        });
    }
    // the longest flag first: "Critical High"
    for n in (1..=words.len()).rev() {
        let last = words.get(words.len() - n..)?;
        let before_last = words.get(..words.len() - n)?;
        for (flag, u) in [(last, before_last), words.split_at(n)] {
            let Some(said) = flag_words(flag) else {
                continue;
            };
            if u.is_empty() || (flag != ["l"] || flag == last) && is_the_unit(&u.join(" ")) {
                return Some(After {
                    unit: u.join(" "),
                    flag: said,
                });
            }
        }
    }
    None
}
