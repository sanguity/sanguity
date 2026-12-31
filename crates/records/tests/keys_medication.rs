//! A medication's key: against what Python wrote (`python3 tools/pycompat_data.py keys_medication`), against the
//! patterns of `server/medications.py` matched as Python's `re` matches them, and on long names.

use std::time::{Duration, Instant};

use proptest::prelude::*;
use pycompat::json::{Options, Value, read};
use pycompat::re::{Flags, Regex};
use pycompat::text::{join_words, lower};
use records::keys::medication::med_key;

const TABLE: &str = include_str!("data/keys_medication.tsv");

const PLAIN: Options = Options {
    max_depth: 1,
    keep_decimals: false,
};

/// The text a JSON string stands for
fn unquoted(json: &str) -> Option<String> {
    let read = read(json, &PLAIN).ok()?;
    match read.value {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn check(differ: &[String]) {
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

#[test]
fn med_key_matches_python() {
    let mut differ = Vec::new();
    let mut rows = 0;
    for (number, line) in TABLE.lines().enumerate() {
        let (name, python) = line.split_once('\t').unwrap();
        let (name, python) = (unquoted(name).unwrap(), unquoted(python).unwrap());
        rows += 1;
        let rust = med_key(&name);
        if rust != python {
            differ.push(format!(
                "row {}: med_key({name:?}): Python {python:?}, Rust {rust:?}",
                number + 1
            ));
        }
    }
    assert_eq!(rows, 6941);
    check(&differ);
}

/// `med_key` as `server/medications.py` writes it, with its patterns
struct Patterns {
    cut: Regex,
    and: Regex,
    word: Regex,
    form_word: Regex,
    pair: Regex,
    joined: Regex,
}

const FORM: &str = "tab|tabs|tablet|tablets|cap|caps|capsule|capsules|oral|solution|injection|suspension|cream|\
                    ointment|patch|inhaler|er|xr|sr|dr|hcl|hydrochloride|sodium|calcium|potassium|mg|mcg|ml";
const DENOM: &str =
    r"actuat\w*|hr|hrs|hours?|h|doses?|day|kg|puffs?|sprays?|inh\w*|ml|l|g|gm|grams?";

impl Patterns {
    fn new() -> Option<Patterns> {
        let exact = Flags::default();
        let any_case = Flags {
            ignore_case: true,
            ..exact
        };
        let made = |pattern: &str, flags| Regex::new(pattern, flags).ok();
        Some(Patterns {
            cut: made(
                &format!(r"[(\[]|(?<![a-z\d-])\d(?!\d*-[a-z])|(?<=[a-z]{{2}})\d|\b(?:{FORM})\b"),
                any_case,
            )?,
            and: made(
                &format!(
                    r"\s[/+]\s|(?<![a-z])(?:mg|mcg|ml|meq|g|units?|iu|%)\s*[-/]\s*(?=(?!(?:{DENOM})\b)[a-z][a-z\s-]*\d)"
                ),
                any_case,
            )?,
            word: made(r"(?<!\d)\d+-[a-z][a-z'-]*|[a-z][a-z'-]*\d*", exact)?,
            form_word: made(&format!(r"^(?:{FORM}|meq|units?|iu|g)$"), exact)?,
            pair: made(r"[a-z]{4,}-[a-z]{4,}", exact)?,
            joined: made(r"\b([a-z])-(\d)", exact)?,
        })
    }

    fn words(&self, text: &str) -> Option<Vec<String>> {
        let text = lower(text);
        let found = self.word.find_all(&text).ok()?;
        let words = found
            .iter()
            .filter_map(|m| m.group(0))
            .filter(|w| !w.trim_matches(['-', '\'']).is_empty())
            .map(|w| {
                if w.ends_with(|c| pycompat::text::decimal(c).is_some()) {
                    w.to_owned()
                } else {
                    w.trim_end_matches(['-', '\'']).to_owned()
                }
            });
        Some(words.collect())
    }

    fn head(&self, text: &str) -> Option<(Vec<String>, usize)> {
        // no match is empty, and lookbehinds see the whole text: the next search from an end is the next one found
        for m in self.cut.find_all(text).ok()? {
            let (start, _) = m.span(0)?;
            let words = self.words(text.get(..start)?)?;
            let alpha = m.group(0)?.starts_with(char::is_alphabetic);
            if !(alpha && words.is_empty()) {
                return Some((words, start));
            }
        }
        Some((self.words(text)?, text.len()))
    }

    fn med_key(&self, name: &str) -> Option<String> {
        let name = join_words(name);
        let (first, cut) = self.head(&name)?;
        if first.is_empty() {
            return Some(lower(&name));
        }
        let mut parts = vec![first.join(" ")];
        let segments = self.and.split(name.get(cut..)?, 0).ok()?;
        for segment in segments.into_iter().skip(1) {
            let words = self.head(segment?)?.0;
            let forms: Option<Vec<bool>> = words
                .iter()
                .map(|w| Some(self.form_word.match_start(w).ok()?.is_some()))
                .collect();
            if forms?.contains(&false) {
                parts.push(words.join(" "));
            }
        }
        let mut split = Vec::new();
        for part in parts {
            if self.pair.fullmatch(&part).ok()?.is_some() {
                split.extend(part.split('-').map(str::to_owned));
            } else {
                split.push(part);
            }
        }
        split.sort();
        self.joined.sub(r"\1\2", &split.join("-"), 0).ok()
    }
}

/// Names made of what the patterns look for, and any characters between
fn any_name() -> impl Strategy<Value = String> {
    let piece = prop_oneof![
        8 => "(a|b|x|ab|abcd|defg|amlodipine|vitamin|with|A|X|\u{130}|\u{131}|\u{17f}|\u{212a})",
        4 => "(0|1|5|12|325|\u{663}|\u{ff15}|\u{b2}|\u{bd})",
        4 => "(mg|MG|mcg|ml|meq|g|unit|units|iu|%|m\u{131}|un\u{131}t\u{17f}|\u{130}U)",
        4 => "(tab|tablet|cap|oral|er|sr|dr|hcl|sodium|inhaler|\u{17f}r|\u{130}NHALER)",
        3 => "(actuat|ACTUATION|hr|hours|h|dose|doses|day|kg|puff|sprays|inh|inhx|l|gm|grams|hrx)",
        12 => "( | | |-|-|/|/|\\+|\\(|\\[|'|,|\\.|_|\u{a0}|\u{1c}|\u{301}|\u{3a3}|\u{200b})",
        1 => any::<char>().prop_map(String::from),
    ];
    proptest::collection::vec(piece, 0..24).prop_map(|pieces| pieces.concat())
}

#[test]
fn the_scanner_agrees_with_the_patterns() {
    let patterns = Patterns::new().unwrap();
    let mut runner = proptest::test_runner::TestRunner::new(ProptestConfig {
        cases: 6000,
        failure_persistence: None,
        ..ProptestConfig::default()
    });
    runner
        .run(&any_name(), |name| {
            prop_assert_eq!(Some(med_key(&name)), patterns.med_key(&name), "{:?}", name);
            Ok(())
        })
        .unwrap();
}

#[test]
fn long_names_are_linear() {
    // each repeated to 100,000 characters: what a rule reads again from every place it could begin
    let pieces = [
        "a", "1", "a1", "ab1 ", "1-", "a-", "g-", "mg-", "mg - ", "mg-a ", "a / ", "a 5 mg-", "( ",
        "mg ", "tab ", "'", "- ", "\u{3a3}.", "\u{130}",
    ];
    for piece in pieces {
        for start in ["", "drug 5 "] {
            let repeats = 100_000 / piece.chars().count();
            let name = format!("{start}{}", piece.repeat(repeats));
            let began = Instant::now();
            let key = med_key(&name);
            let took = began.elapsed();
            assert!(!key.is_empty(), "{piece:?}");
            assert!(took < Duration::from_secs(1), "{piece:?}: {took:?}");
        }
    }
}
