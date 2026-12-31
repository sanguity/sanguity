//! `Regex` against Python's `re`: patterns and texts with what Python made of them
//! (`python3 tools/pycompat_data.py re_cases`), the server's own patterns (`re_patterns`), every character for the
//! classes by name, and what must be refused or given up.

use std::collections::BTreeSet;

use pycompat::re::{Flags, Match, ReError, Regex};
use pycompat::text::{decimal, is_space, is_word};

const CASES: &str = include_str!("data/re_cases.tsv");
const PATTERNS: &str = include_str!("data/re_patterns.tsv");

/// The text a JSON string stands for, as Python writes it in ASCII; None if it isn't one
fn unquoted(json: &str) -> Option<String> {
    let inner = json.strip_prefix('"')?.strip_suffix('"')?;
    let mut units = Vec::new(); // UTF-16, as \u escapes are
    let mut chars = inner.chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            units.extend_from_slice(c.encode_utf16(&mut [0; 2]));
            continue;
        }
        units.push(match chars.next()? {
            'b' => 8,
            't' => 9,
            'n' => 10,
            'f' => 12,
            'r' => 13,
            'u' => {
                let hex: String = chars.by_ref().take(4).collect();
                u16::from_str_radix(&hex, 16).ok()?
            }
            c @ ('"' | '\\') => u16::try_from(c).ok()?,
            _ => return None,
        });
    }
    String::from_utf16(&units).ok()
}

/// The `N` strings of each line
fn rows<const N: usize>(table: &str) -> Vec<[String; N]> {
    let rows: Vec<[String; N]> = table
        .lines()
        .filter_map(|line| {
            let parts: Option<Vec<String>> = line.split('\t').map(unquoted).collect();
            parts?.try_into().ok()
        })
        .collect();
    assert_eq!(
        rows.len(),
        table.lines().count(),
        "a line isn't {N} strings"
    );
    rows
}

fn flags(letters: &str) -> Flags {
    Flags {
        ignore_case: letters.contains('i'),
        ascii: letters.contains('a'),
        multiline: letters.contains('m'),
        dotall: letters.contains('s'),
        verbose: letters.contains('x'),
    }
}

/// A span in characters, as Python counts
fn chars_at(text: &str, byte: usize) -> usize {
    text.get(..byte)
        .map_or(usize::MAX, |head| head.chars().count())
}

fn spans(text: &str, m: &Match<'_>) -> String {
    let groups: Vec<String> = (0..=m.groups())
        .map(|i| match m.span(i) {
            Some((start, end)) => format!("{}-{}", chars_at(text, start), chars_at(text, end)),
            None => "-".to_owned(),
        })
        .collect();
    groups.join(",")
}

fn one(text: &str, found: Result<Option<Match<'_>>, ReError>) -> String {
    match found {
        Ok(Some(m)) => spans(text, &m),
        Ok(None) => "no".to_owned(),
        Err(e) => format!("{e:?}"),
    }
}

/// search(), match(), fullmatch(), finditer(), split() and sub(), written as the table writes them
fn results(regex: &Regex, repl: &str, text: &str) -> [String; 6] {
    let all = match regex.find_all(text) {
        Ok(found) => found
            .iter()
            .map(|m| spans(text, m))
            .collect::<Vec<_>>()
            .join(";"),
        Err(e) => format!("{e:?}"),
    };
    let parts = match regex.split(text, 0) {
        Ok(parts) => parts
            .iter()
            .map(|part| match part {
                Some(part) => format!("{}:{part}", part.chars().count()),
                None => "-".to_owned(),
            })
            .collect(),
        Err(e) => format!("{e:?}"),
    };
    let replaced = match regex.sub(repl, text, 0) {
        Ok(replaced) => replaced,
        // Python refuses a replacement before it searches
        Err(ReError::BadPattern) => return std::array::from_fn(|_| "!".to_owned()),
        Err(e) => format!("{e:?}"),
    };
    [
        one(text, regex.search(text)),
        one(text, regex.match_start(text)),
        one(text, regex.fullmatch(text)),
        all,
        parts,
        replaced,
    ]
}

#[test]
fn cases_match_python() {
    let rows = rows::<10>(CASES);
    assert_eq!(rows.len(), 7096);
    let mut differ = Vec::new();
    let mut last: Option<(String, String, Result<Regex, ReError>)> = None;
    for (row, [pattern, letters, repl, text, python @ ..]) in rows.iter().enumerate() {
        if !matches!(&last, Some((p, l, _)) if p == pattern && l == letters) {
            let regex = Regex::new(pattern, flags(letters));
            last = Some((pattern.clone(), letters.clone(), regex));
        }
        let Some((_, _, regex)) = &last else {
            continue;
        };
        let rust = match regex {
            Ok(regex) => results(regex, repl, text),
            Err(ReError::BadPattern) => std::array::from_fn(|_| "!".to_owned()),
            Err(e) => std::array::from_fn(|_| format!("{e:?}")),
        };
        if *python != rust {
            differ.push(format!(
                "row {}, {pattern:?} {letters:?} on {:?}: Python {:?}, Rust {:?}",
                row + 1,
                text.chars().take(40).collect::<String>(),
                python
                    .clone()
                    .map(|s| s.chars().take(60).collect::<String>()),
                rust.map(|s| s.chars().take(60).collect::<String>()),
            ));
        }
    }
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// The server's patterns this can't take, by the file and how the pattern starts, each with who ports it by hand
const BY_HAND: &[(&str, &str, &str)] = &[
    // a group that is optional inside a repeat: part 5, with the diagnostics
    (
        "server/diagnostic.py",
        "(GET|POST|PUT|PATCH|DELETE) /api",
        "part 5",
    ),
];

#[test]
fn every_server_pattern_compiles_or_is_listed() {
    let rows = rows::<3>(PATTERNS);
    assert_eq!(rows.len(), 760);
    let mut listed = BTreeSet::new();
    let mut refused = Vec::new();
    for [file, letters, pattern] in &rows {
        let error = Regex::new(pattern, flags(letters)).err();
        let entry = BY_HAND
            .iter()
            .position(|(f, start, _)| f == file && pattern.starts_with(start));
        match (error, entry) {
            (Some(_), Some(at)) => {
                listed.insert(at);
            }
            (None, None) => {}
            (error, _) => refused.push(format!(
                "{file} {letters:?} {:?}: {error:?}",
                pattern.chars().take(80).collect::<String>()
            )),
        }
    }
    assert!(
        refused.is_empty(),
        "{} refused and not listed, or listed and taken: {refused:#?}",
        refused.len()
    );
    assert_eq!(
        listed.len(),
        BY_HAND.len(),
        "a listed pattern is in no file"
    );
}

#[test]
fn too_many_steps_is_an_error() {
    let text = "a".repeat(60);
    // the lookahead keeps the search from being done in one pass, and there is no b
    let regex = Regex::new("(a+)+b(?!c)", Flags::default()).unwrap();
    assert_eq!(regex.is_match(&text).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.search(&text).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.match_start(&text).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.fullmatch(&text).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.find_all(&text).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.split(&text, 0).err(), Some(ReError::TooManySteps));
    assert_eq!(regex.sub("", &text, 0).err(), Some(ReError::TooManySteps));
}

/// The limit grows with the text: each place a pattern with `\b` is tried costs a step or more
#[test]
fn a_long_text_is_searched_and_a_quadratic_search_is_still_given_up() {
    let text = format!("{}needle", "word ".repeat(150_000));
    let regex = Regex::new(r"\bneedle\b", Flags::default()).unwrap();
    assert_eq!(
        regex
            .search(&text)
            .map(|found| found.and_then(|m| m.span(0))),
        Ok(Some((750_000, 750_006)))
    );
    // from each of the spaces, over all those after it
    let spaces = format!("{}x", " ".repeat(200_000));
    let regex = Regex::new(r"\s*(?!\S)y", Flags::default()).unwrap();
    assert_eq!(regex.is_match(&spaces).err(), Some(ReError::TooManySteps));
}

#[test]
fn matches_one_at_a_time_are_those_of_find_all() {
    let text = "ab  cab, \u{e9}b";
    for pattern in [r"\w*", r"|a|", r"\b", "(a)(x)?b", "z"] {
        let regex = Regex::new(pattern, Flags::default()).unwrap();
        let spans = |m: &Match<'_>| (0..=m.groups()).map(|i| m.span(i)).collect::<Vec<_>>();
        let one_at_a_time: Vec<_> = regex.find_iter(text).map(|m| spans(&m.unwrap())).collect();
        let all: Vec<_> = regex.find_all(text).unwrap().iter().map(spans).collect();
        assert_eq!(one_at_a_time, all, "{pattern}");
    }
    // nothing follows an error
    let regex = Regex::new("(a+)+b(?!c)", Flags::default()).unwrap();
    let text = format!("ab{}", "a".repeat(60));
    let mut found = regex.find_iter(&text);
    assert_eq!(
        found.next().map(|m| m.map(|m| m.span(0))),
        Some(Ok(Some((0, 2))))
    );
    assert_eq!(
        found.next().map(|m| m.map(|m| m.span(0))),
        Some(Err(ReError::TooManySteps))
    );
    assert!(found.next().is_none());
}

#[test]
fn sub_with_groups() {
    let regex = Regex::new(r"(?P<last>\w+), (\w+)( \w\.)?", Flags::default()).unwrap();
    let text = "Doe, Jane; Roe, Richard Q.";
    assert_eq!(
        regex.sub(r"\2 \g<last>\3", text, 0).unwrap(),
        "Jane Doe; Richard Roe Q."
    );
    assert_eq!(
        regex.sub(r"\g<2>", text, 1).unwrap(),
        "Jane; Roe, Richard Q."
    );
    assert_eq!(regex.group_index("last"), Some(1));
    assert_eq!(regex.group_index("first"), None);
    let found = regex.search(text).unwrap().unwrap();
    assert_eq!(found.group(0), Some("Doe, Jane"));
    assert_eq!(found.group(1), Some("Doe"));
    assert_eq!(found.group(3), None);
    assert_eq!(found.group(4), None);
    assert_eq!(found.groups(), 3);
    assert_eq!(
        regex.split(text, 1).unwrap(),
        [
            Some(""),
            Some("Doe"),
            Some("Jane"),
            None,
            Some("; Roe, Richard Q.")
        ]
    );
}

/// Python takes each of these, or may, and what it would match isn't promised here
#[test]
fn what_cant_be_matched_alike_is_refused() {
    let unsupported = [
        // an empty turn of a repeat ends differently
        "(a*)*",
        "(?:a|)+",
        "(?:^)*",
        r"(?:\b){2}",
        // which turn a group is left holding
        "(?:(a)|b)*",
        "(?:x(a)?)+",
        // a capture that a possessive repeat or a lookbehind would keep
        "(?:(a)b)++",
        "(?<=(a))b",
        // lookbehinds past plain characters
        r"(?<=\ba)b",
        "(?<=a$)b",
        "(?<=(?=a)a)b",
        // a group that may not have been set
        r"(a)?\1",
        r"(?:(a)|b)\1",
        r"(?!(a))\1",
        // what isn't ported
        "(a)(?(1)b|c)",
        r"\N{EM DASH}",
        r"\ud800",
        "(?P<\u{e9}>a)",
        "a{100000}",
        "(?:(?:a{100}){100})",
    ];
    for pattern in unsupported {
        assert_eq!(
            Regex::new(pattern, Flags::default()).err(),
            Some(ReError::Unsupported),
            "{pattern}"
        );
    }
    let ignoring_case = Flags {
        ignore_case: true,
        ..Flags::default()
    };
    // a range past U+FFFF is matched by another rule than a set within it, and a backreference by a third
    for pattern in ["[\u{2000}-\u{10000}]", "[\u{10400}-\u{1044f}]", r"(a)\1"] {
        assert_eq!(
            Regex::new(pattern, ignoring_case).err(),
            Some(ReError::Unsupported),
            "{pattern}"
        );
    }
    let many = "()".repeat(201);
    assert_eq!(
        Regex::new(&many, Flags::default()).err(),
        Some(ReError::Unsupported)
    );
    let deep = format!("{}a{}", "(?:".repeat(10_000), ")".repeat(10_000));
    assert_eq!(
        Regex::new(&deep, Flags::default()).err(),
        Some(ReError::Unsupported)
    );
}

#[test]
fn classes_by_name_match_every_character_as_python_does() {
    type Is = fn(char) -> bool;
    let classes: [(&str, Is); 6] = [
        (r"\w", is_word),
        (r"\W", |c| !is_word(c)),
        (r"\s", is_space),
        (r"\S", |c| !is_space(c)),
        (r"\d", |c| decimal(c).is_some()),
        (r"\D", |c| decimal(c).is_none()),
    ];
    let every: String = (0..=0x10_ffff).filter_map(char::from_u32).collect();
    for (pattern, is) in classes {
        let regex = Regex::new(&format!("{pattern}+"), Flags::default()).unwrap();
        let matched: String = regex
            .find_all(&every)
            .unwrap()
            .iter()
            .filter_map(|m| m.group(0))
            .collect();
        let expected: String = every.chars().filter(|&c| is(c)).collect();
        assert!(matched == expected, "{pattern}");
    }
}

/// Nothing of a pattern or a text is shown by Debug or in an error: either may hold what a record says
#[test]
fn nothing_is_shown() {
    let regex = Regex::new("(secret)", Flags::default()).unwrap();
    assert_eq!(format!("{regex:?}"), "Regex");
    let shown = regex.search("a secret").map(|found| format!("{found:?}"));
    assert_eq!(shown, Ok("Some(Match)".to_owned()));
    for error in [
        ReError::Unsupported,
        ReError::BadPattern,
        ReError::TooManySteps,
    ] {
        assert!(!format!("{error} {error:?}").contains("secret"));
    }
}
