//! Lab names and units: against what 0.4.2 wrote (`python3 tools/pycompat_data.py lab_names`, `lab_unit`,
//! `split_for` and `resolve_name`), and the scanners written by hand against the server's patterns matched as Python's
//! `re` matches them.

mod keyed_table;

use std::collections::{BTreeMap, BTreeSet};

use keyed_table::{check, gave, list, read, text};
use proptest::prelude::*;
use proptest::test_runner::{Config, TestRunner};
use pycompat::json::Value;
use pycompat::re::{Flags, Regex};
use pycompat::text::{decimal, join_words, lower, split, strip};
use records::keys::names::{split_for, unit_for};
use records::labs::names::{LabNames, NamesError, SeriesUnits};
use records::labs::units::{After, after_number, is_unit, same_unit};

const NAMES_TABLE: &str = include_str!("data/lab_names.tsv");
const UNIT_TABLE: &str = include_str!("data/lab_unit.tsv");
const SPLIT_TABLE: &str = include_str!("data/split_for.tsv");
const RESOLVE_TABLE: &str = include_str!("data/resolve_name.tsv");

fn texts(v: &Value) -> Option<Vec<&str>> {
    list(v)?.iter().map(text).collect()
}

/// A text that may be none
fn maybe(v: &Value) -> Option<Option<&str>> {
    if *v == Value::Null {
        Some(None)
    } else {
        text(v).map(Some)
    }
}

fn said(s: Option<&str>) -> Value {
    s.map_or(Value::Null, |s| Value::Str(s.to_owned()))
}

fn truth(b: bool) -> Option<Option<Value>> {
    Some(Some(Value::Bool(b)))
}

/// The list, with the names a row reads as reported
fn reading(base: &LabNames, reported: &Value) -> Option<LabNames> {
    let names: BTreeSet<String> = texts(reported)?.into_iter().map(str::to_owned).collect();
    Some(base.clone().as_reported(names))
}

#[test]
fn the_names_are_python_s() {
    let base = LabNames::built_in();
    assert_eq!(NAMES_TABLE.lines().count(), 3661);
    check(NAMES_TABLE, "canonical", 844, |args| {
        let [name, loinc, reported] = args else {
            return None;
        };
        let names = reading(&base, reported)?;
        Some(Some(said(names.canonical(text(name)?, text(loinc)?))))
    });
    check(NAMES_TABLE, "loinc_of", 306, |args| {
        let [name, reported] = args else {
            return None;
        };
        let names = reading(&base, reported)?;
        Some(Some(said(names.loinc_of(text(name)?))))
    });
    check(NAMES_TABLE, "series", 1352, |args| {
        let [name, loinc, panels, specimen, reported] = args else {
            return None;
        };
        let names = reading(&base, reported)?;
        let series = names.series(text(name)?, text(loinc)?, &texts(panels)?, maybe(specimen)?);
        Some(gave(series))
    });
    check(NAMES_TABLE, "specimen_said", 1142, |args| {
        let [name, panels, specimen] = args else {
            return None;
        };
        let what = base.specimen_said(text(name)?, &texts(panels)?, maybe(specimen)?);
        Some(gave(what))
    });
    check(NAMES_TABLE, "panel_words", 7, |args| {
        let [prefix, words] = args else {
            return None;
        };
        let prefix = text(prefix)?;
        let what = texts(words)?.into_iter().map(|word| {
            let panel = format!("{prefix}{word}");
            Value::Str(base.specimen_said("Zorb", &[&panel], None))
        });
        Some(Some(Value::Array(what.collect())))
    });
    check(NAMES_TABLE, "own", 10, |args| {
        let [list, name, loinc] = args else {
            return None;
        };
        let names = LabNames::read(text(list)?).ok()?;
        let (name, loinc) = (text(name)?, text(loinc)?);
        Some(Some(Value::Array(vec![
            said(names.canonical(name, loinc)),
            said(names.loinc_of(name)),
            Value::Str(names.series(name, loinc, &["Urinalysis"], None)),
        ])))
    });
}

/// The units the table "units" row lists
fn units() -> Option<Vec<String>> {
    let row = UNIT_TABLE
        .lines()
        .find(|line| line.starts_with("units\t"))?;
    let units = read(row.split('\t').nth(2)?)?;
    Some(texts(&units)?.into_iter().map(str::to_owned).collect())
}

fn after(found: Option<After>) -> Value {
    found.map_or(Value::Null, |a| {
        Value::Array(vec![Value::Str(a.unit), Value::Str(a.flag)])
    })
}

#[test]
fn the_units_are_python_s() {
    let names = LabNames::built_in();
    let units = units().expect("the units");
    assert_eq!(UNIT_TABLE.lines().count(), 4237);
    check(UNIT_TABLE, "same_row", 696, |args| {
        let [a, test] = args else {
            return None;
        };
        let (a, test) = (text(a)?, text(test)?);
        let same = units
            .iter()
            .filter(|b| same_unit(a, b, test, &names))
            .map(|b| Value::Str(b.clone()))
            .collect();
        Some(Some(Value::Array(same)))
    });
    check(UNIT_TABLE, "same_unit", 705, |args| {
        let [a, b, test] = args else {
            return None;
        };
        truth(same_unit(text(a)?, text(b)?, text(test)?, &names))
    });
    check(UNIT_TABLE, "is_unit", 1641, |args| {
        let [s, touching] = args else {
            return None;
        };
        truth(is_unit(text(s)?, *touching == Value::Bool(true)))
    });
    check(UNIT_TABLE, "after_number", 1190, |args| {
        let [rest, unit, touching, test] = args else {
            return None;
        };
        let touching = *touching == Value::Bool(true);
        let found = after_number(text(rest)?, text(unit)?, touching, text(test)?, &names);
        Some(Some(after(found)))
    });
    check(UNIT_TABLE, "unit_words", 4, |args| {
        let [prefix, words, suffix] = args else {
            return None;
        };
        let (prefix, suffix) = (text(prefix)?, text(suffix)?);
        let units = texts(words)?
            .into_iter()
            .map(|word| Value::Bool(is_unit(&format!("{prefix}{word}{suffix}"), false)));
        Some(Some(Value::Array(units.collect())))
    });
}

#[test]
fn split_for_is_python_s() {
    check(SPLIT_TABLE, "split_for", 2772, |args| {
        let [canon, unit] = args else {
            return None;
        };
        Some(gave(split_for(text(canon)?, text(unit)?)))
    });
}

#[test]
fn split_for_is_not_unit_for() {
    let mut differ = 0;
    for line in SPLIT_TABLE.lines() {
        let mut columns = line.split('\t').skip(1);
        let args = columns.next().and_then(read).expect("arguments");
        let python = columns.next().and_then(read).expect("an answer");
        let args = texts(&args).expect("texts");
        let [canon, unit] = args[..] else {
            panic!("two arguments");
        };
        let per_cmm = ["cmm", "cumm", "mm3", "mm^3", "mm\u{b3}", "cu.mm"]
            .iter()
            .any(|end| lower(unit).ends_with(end));
        if per_cmm && text(&python) != Some(unit_for(canon, unit).as_str()) {
            assert_eq!(text(&python), Some(split_for(canon, unit).as_str()));
            differ += 1;
        }
    }
    assert!(differ > 0, "no unit per cubic millimetre tells them apart");
}

fn series_units(series: &[(&str, &str)]) -> SeriesUnits {
    let mut labs = SeriesUnits::default();
    for (name, unit) in series {
        labs.add(name, unit);
    }
    labs
}

#[test]
fn the_resolved_names_are_python_s() {
    let base = LabNames::built_in();
    check(RESOLVE_TABLE, "resolve", 2402, |args| {
        let [name, unit, org, series, reported] = args else {
            return None;
        };
        let series: Vec<(&str, &str)> = list(series)?
            .iter()
            .map(|pair| {
                let pair = texts(pair)?;
                Some((*pair.first()?, *pair.get(1)?))
            })
            .collect::<Option<_>>()?;
        let names = reading(&base, reported)?;
        let resolved = names.resolve(text(name)?, text(unit)?, text(org)?, &series_units(&series));
        Some(gave(resolved))
    });
}

#[test]
fn resolve_names_a_second_unit() {
    let names = LabNames::built_in();
    let listed = series_units(&[("Hemoglobin", "g/dL"), ("Zorb Level", "g/dL")]);
    let resolve = |name, unit| names.resolve(name, unit, "Northfield Lab", &listed);
    assert_eq!(
        resolve("Hemoglobin", "mmol/L"),
        "Hemoglobin (Northfield Lab)"
    );
    assert_eq!(resolve("hemoglobin", "g/dL"), "Hemoglobin");
    assert_eq!(resolve("Hemoglobin", "gm/dL"), "Hemoglobin");
    assert_eq!(resolve("Hemoglobin", ""), "Hemoglobin");
    assert_eq!(
        names.resolve(
            "Hemoglobin",
            "mmol/L",
            "x",
            &series_units(&[("Hemoglobin", "")])
        ),
        "Hemoglobin"
    );
    // an unknown name comes back as written, or as the series that differs only in case
    assert_eq!(resolve("Zorb Ratio", "mg"), "Zorb Ratio");
    assert_eq!(resolve("ZORB LEVEL", "g/dL"), "Zorb Level");
    // of two names equal in lower case, the last one added is found; adding one again doesn't move it
    let mut labs = series_units(&[("Zorb", "g"), ("ZORB", "mg")]);
    labs.add("Zorb", "kg");
    assert_eq!(names.resolve("zorb", "", "x", &labs), "ZORB");
    assert_eq!(labs.unit("Zorb"), Some("kg"));
    assert_eq!(labs.unit("zorb"), None);
}

#[test]
fn after_a_number() {
    let names = LabNames::built_in();
    let read = |rest, unit| after_number(rest, unit, false, "", &names);
    let got = |unit: &str, flag: &str| {
        Some(After {
            unit: unit.to_owned(),
            flag: flag.to_owned(),
        })
    };
    assert_eq!(read("mg/dL", ""), got("mg/dL", ""));
    assert_eq!(read("L", "g/dL"), got("", "L"));
    assert_eq!(read("mg/dL H", "mg/dL"), got("mg/dL", "H"));
    for (rest, unit) in [
        ("or 90", ""),
        ("or 90", "mg/dL"),
        ("l g/dL", ""),
        ("x10^3", ""),
        ("x10^3", "uL"),
        ("fasting", ""),
    ] {
        assert_eq!(read(rest, unit), None, "{rest} {unit}");
    }
    assert_eq!(after_number("l", "L", true, "", &names), None);
}

#[test]
fn a_urine_test_is_never_the_blood_test_of_its_name() {
    let names = LabNames::built_in();
    let series = |name, loinc, panel, specimen| names.series(name, loinc, &[panel], specimen);
    assert_eq!(series("Glucose", "", "CMP", None), "Glucose, Blood");
    assert_eq!(series("Glucose", "", "Urinalysis", None), "Glucose (urine)");
    assert_eq!(series("Glucose", "", "CMP + UA", None), "Glucose, Blood");
    assert_eq!(
        series("Glucose", "", "CMP", Some("Urine")),
        "Glucose (urine)"
    );
    assert_eq!(
        series("Creatinine", "2161-8", "Urine", None),
        "Creatinine (LOINC 2161-8)"
    );
    assert_eq!(names.canonical("Creatinine", "2161-8"), None);
}

#[test]
fn sixty_and_forty_characters() {
    let names = LabNames::built_in();
    // `is_unit` reads 40 characters, `after_number` 80 and 8 words, `same_unit` 60
    for (n, unit) in [(14, true), (15, false)] {
        let word = format!("mg/{}", "m".repeat(n));
        assert_eq!(is_unit(&word, false), unit, "{n}");
    }
    let parts = format!("mg{}/dL", "/dL".repeat(11));
    assert_eq!(parts.chars().count(), 38);
    assert!(is_unit(&parts, false));
    assert!(is_unit(&parts.replace("mg", "mmol"), false));
    assert!(!is_unit(&parts.replace("mg", "mmmol"), false));
    let flagged = |spaces| format!("mg/dL{}H", " ".repeat(spaces));
    assert!(after_number(&flagged(74), "", false, "", &names).is_some());
    assert!(after_number(&flagged(75), "", false, "", &names).is_none());
    assert!(same_unit(&"u".repeat(60), &"u".repeat(60), "", &names));
    assert!(!same_unit(&"u".repeat(61), &"u".repeat(61), "", &names));
}

#[test]
fn a_list_of_names_is_read() {
    let built_in = LabNames::built_in();
    assert_eq!(built_in.canonical("sgpt", ""), Some("ALT"));
    let names = LabNames::read(
        r#"{"labs": {"Zorb": {"loinc": "1-1", "aliases": ["ZB"], "display": " Zorb level "}}}"#,
    )
    .expect("a list");
    assert_eq!(names.canonical("zb", ""), Some("Zorb"));
    assert_eq!(
        names.series("ZB", "", &["Urinalysis"], None),
        "Zorb level (urine)"
    );
    let numbered = LabNames::read(r#"{"labs": {"Zorb": {"loinc": 12}}}"#).expect("a list");
    assert_eq!(numbered.loinc_of("Zorb"), Some("12"));
    assert_eq!(numbered.canonical("zorb", "1-1"), None);
    for wrong in ["", "{", "\u{feff}{\"labs\": {}}"] {
        assert_eq!(
            LabNames::read(wrong).err(),
            Some(NamesError::NotJson),
            "{wrong}"
        );
    }
    for wrong in [
        "[]",
        "{}",
        r#"{"labs": []}"#,
        r#"{"labs": {"Zorb": []}}"#,
        r#"{"labs": {"Zorb": {"aliases": "ZB"}}}"#,
        r#"{"labs": {"Zorb": {"aliases": [1]}}}"#,
        r#"{"labs": {"Zorb": {"loinc": [1]}}}"#,
        r#"{"labs": {"Zorb": {"loinc": {"a": 1}}}}"#,
    ] {
        assert_eq!(
            LabNames::read(wrong).err(),
            Some(NamesError::WrongShape),
            "{wrong}"
        );
    }
}

// The scanners against 0.4.2's patterns

fn pattern(p: &str, ignore_case: bool, ascii: bool) -> Option<Regex> {
    let flags = Flags {
        ignore_case,
        ascii,
        ..Flags::default()
    };
    Regex::new(p, flags).ok()
}

/// Texts of `pieces`, each run through `same`
fn generated(cases: u32, pieces: &'static [&'static str], most: usize, same: impl Fn(String)) {
    let texts = proptest::collection::vec(proptest::sample::select(pieces), 0..most)
        .prop_map(|pieces| pieces.concat());
    let mut runner = TestRunner::new(Config {
        cases,
        failure_persistence: None,
        ..Config::default()
    });
    let result = runner.run(&texts, |s| {
        same(s);
        Ok(())
    });
    assert!(result.is_ok(), "{result:?}");
}

const ALONE: &str = "% g gm gms gram grams mg mcg ug ng pg fg kg lb lbs l dl ml ul mcl nl pl fl mol mmol umol nmol pmol \
    fmol meq mosm iu ui miu mui uiu uui kiu u mu uu ku kua units unit sec secs seconds sek s min minutes h hr hrs \
    hours mm cm in mmhg kpa bpm ph ratio index titer copies cells hpf lpf cfu feu eu au ru hu lu percent inch inches \
    ai mom gpl mpl apl inr mg% g% gm% vol%";
const AFTER: &str = "cr crea creat creatinine krea kreatinin hb hgb hemoglobin haemoglobin a1c hba1c feu ddu prot \
    protein bce h2o calc calculated";
const PERCENT: &str =
    "of total normal activity sat saturation ngsp dcct rbc wbc nrbc cells inhibition";

#[test]
fn is_unit_reads_as_its_patterns_do() {
    let power = pattern(
        r"(?:x ?)?10(?: ?[\^*(e] ?| )\d{1,2}\)?(?!\d)|x ?10\d{0,3}(?!\d)",
        false,
        true,
    )
    .expect("a pattern");
    let count =
        pattern(r"1(?:\.73|0{0,3})(?!\d)|(?:12|24|48|72)(?!\d)", false, true).expect("a pattern");
    let word = pattern(r"[a-z%]{1,14}\.?(?:[\^*]?[23])?", false, true).expect("a pattern");
    let none = pattern(
        "o|i|or|to|and|see|note|no|not|repeat|repeated|pos|neg|positive|negative|trace|normal|abnormal|high|low|hi|lo",
        false,
        false,
    ).expect("a pattern");
    let hundred = pattern("100 ?[a-z]", false, false).expect("a pattern");
    let among = |words: &str, w: &str| split(words).any(|x| x == w);
    let matches = |r: &Regex, s: &str| r.fullmatch(s).expect("an answer").is_some();
    let part = |p: &str, first: bool| {
        let found = power
            .match_start(p)
            .expect("an answer")
            .or_else(|| (!first).then(|| count.match_start(p).expect("an answer"))?);
        let end = found.as_ref().and_then(|m| m.span(0)).map(|(_, end)| end);
        let rest = end.map_or(p, |end| p.get(end..).unwrap_or_default());
        let mut words: Vec<&str> = split(rest).collect();
        if words.is_empty() {
            return end.is_some() && (first || p == "1.73");
        }
        if words.len() > 1 && among("log log10 arb gpl mpl cu sq cells", words[0]) {
            words.remove(0);
        }
        matches(&word, words[0])
            && !matches(&none, words[0])
            && words[1..].iter().all(|w| among(AFTER, w))
            && words.len() < 4
    };
    let reference = |s: &str, touching: bool| {
        let s = lower(s)
            .replace(['\u{b5}', '\u{3bc}'], "u")
            .replace("e.u.", "eu");
        let s = join_words(&s);
        if s.is_empty() || s.chars().count() > 40 || ["n/a", "h/l", "l/h"].contains(&s.as_str()) {
            return false;
        }
        let alone = |w: &str| {
            among(ALONE, w)
                || ["mm hg", "cu mm", "s/co ratio", "index value", "arb units"].contains(&w)
        };
        let start: String = s.chars().take_while(char::is_ascii_lowercase).collect();
        if touching
            && s.starts_with(['l', 'o', 'i', 's', 'b', 'z'])
            && (start == "l"
                || !(alone(&start) || ["osm", "log", "bil", "billion"].contains(&start.as_str())))
        {
            return false;
        }
        if alone(&s)
            || s.strip_prefix('%')
                .is_some_and(|t| split(t).all(|w| among(PERCENT, w) || among(AFTER, w)))
        {
            return true;
        }
        let parts: Vec<&str> = s.split('/').map(strip).collect();
        let (first, rest) = (parts[0], &parts[1..]);
        if first.is_empty() {
            return rest.len() == 1
                && part(
                    rest[0],
                    hundred.match_start(rest[0]).expect("an answer").is_none(),
                );
        }
        !rest.is_empty() && part(first, true) && rest.iter().all(|p| part(p, false))
    };
    generated(
        20_000,
        &[
            "mg", "dL", "/", "/", " ", " ", "1", "10", "100", "3", "0", "00", ".", "73", "1.73",
            "^", "*", "(", ")", "x", "e", "%", "of", "total", "creat", "log", "cells", "u",
            "\u{b5}", "m2", "24", "12", "48", "72", "l", "o", "i", "s", "b", "z", "hi", "no",
            "e.u.", "mm", "hg", "\u{a0}", "\u{663}", "\u{130}", "abcdefg",
        ],
        9,
        |s| {
            for touching in [false, true] {
                assert_eq!(
                    is_unit(&s, touching),
                    reference(&s, touching),
                    "{s:?} {touching}"
                );
            }
        },
    );
}

#[test]
fn same_unit_reads_as_its_patterns_do() {
    let respell: Vec<(Regex, &str)> = [
        ("\u{b5}|\u{3bc}", "u"),
        (r"\be\.u\.", "eu"),
        ("mcg", "ug"),
        ("mcl", "ul"),
        (r"\b(?:thousands?|thous|tsd\.?)/", "k/"),
        (r"\b(?:millions?|mill|mio\.?)/", "m/"),
        (r"\b(?:billions?|bil|mrd\.?|gpt)/", "10^9/"),
        (r"\b(?:trillions?|tpt|t)/", "10^12/"),
        (r"\bunits?\b", "u"),
        (r"\buiu/ml|\buu/ml|\bmiu/l", "mu/l"),
        (r"(\d) ?(?:hours|hrs?)\b", r"\1h"),
        (r"(?<=/)(?:hours|hrs?)\b", "h"),
        (r"(/m?m?g) (?:creatinine|creat|crea|krea|cr)$", r"\1"),
        (
            r"^% ?(?:of )?(?:total )?(?:hgb|hb|hemoglobin|a1c|hba1c)$",
            "%",
        ),
    ]
    .into_iter()
    .map(|(p, to)| (pattern(p, false, false).expect("a pattern"), to))
    .collect();
    let counts: BTreeMap<&str, &str> = [
        ("10*9/l", "k/ul"),
        ("x10e9/l", "k/ul"),
        ("10^9/l", "k/ul"),
        ("giga/l", "k/ul"),
        ("10*12/l", "m/ul"),
        ("x10e12/l", "m/ul"),
        ("10^12/l", "m/ul"),
        ("tera/l", "m/ul"),
    ]
    .into();
    let scale = |u: &str| {
        let (top, bottom) = u.split_once('/')?;
        let volume = [("l", 0), ("dl", -1), ("ml", -3), ("ul", -6), ("fl", -15)];
        let bottom = volume.iter().find(|(v, _)| *v == bottom)?.1;
        let mass = [
            ("g", 0),
            ("mg", -3),
            ("ug", -6),
            ("mcg", -6),
            ("ng", -9),
            ("pg", -12),
        ];
        let mol = [
            ("mol", 0),
            ("mmol", -3),
            ("umol", -6),
            ("nmol", -9),
            ("pmol", -12),
            ("meq", -3),
            ("eq", 0),
        ];
        mass.iter()
            .find(|(t, _)| *t == top)
            .map(|(_, p)| (0, p - bottom))
            .or_else(|| {
                let p = mol.iter().find(|(t, _)| *t == top)?.1;
                Some((if top.ends_with("eq") { 2 } else { 1 }, p - bottom))
            })
    };
    let form = |u: &str, test: &str| {
        let mut u = join_words(&lower(u));
        for (r, to) in &respell {
            u = r.sub(to, &u, 0).expect("an answer");
        }
        let u = unit_for(test, &u);
        counts
            .get(u.as_str())
            .map_or(u.clone(), |c| (*c).to_owned())
    };
    let names = LabNames::built_in();
    generated(
        5_000,
        &[
            "mg",
            "g",
            "mmol",
            "meq",
            "eq",
            "/",
            "/",
            "/",
            " ",
            " ",
            "l",
            "dL",
            "uL",
            "\u{b5}",
            "\u{3bc}",
            "e.u.",
            "mc",
            "thousand",
            "thous",
            "tsd",
            ".",
            "s",
            "million",
            "mill",
            "mio",
            "billion",
            "bil",
            "mrd",
            "gpt",
            "trillion",
            "tpt",
            "t",
            "unit",
            "u",
            "uiu",
            "uu",
            "miu",
            "ml",
            "1",
            "24",
            "\u{663}",
            "hours",
            "hr",
            "hrs",
            "creatinine",
            "creat",
            "crea",
            "krea",
            "cr",
            "%",
            "of",
            "total",
            "hgb",
            "hb",
            "a1c",
            "hba1c",
            "hemoglobin",
            "x10e3",
            "10^12",
            "_",
            "\u{e9}",
        ],
        16,
        |s| {
            let cut = s.len() / 2;
            let cut = (0..=cut)
                .rev()
                .find(|i| s.is_char_boundary(*i))
                .unwrap_or(0);
            let (a, b) = s.split_at(cut);
            for (a, b) in [(s.as_str(), s.as_str()), (a, b)] {
                for other in [
                    b, "k/ul", "u/l", "%", "mu/l", "mg", "mg/h", "h", "eu", "ug/ul",
                ] {
                    let within = a.chars().count() <= 60 && other.chars().count() <= 60;
                    let same = within && {
                        let (fa, fb) = (form(a, ""), form(other, ""));
                        fa == fb || scale(&fa).zip(scale(&fb)).is_some_and(|(x, y)| x == y)
                    };
                    assert_eq!(same_unit(a, other, "", &names), same, "{a:?} {other:?}");
                }
            }
        },
    );
}

#[test]
fn a_specimen_is_read_as_its_patterns_do() {
    let specimens: Vec<(&str, Regex)> = [
        ("blood", "blood|bld|serum|plasma|clearance"),
        (
            "urine",
            r"urines?|urinary|urinalys[ie]s|ua|u/a|ur|microalb\w*",
        ),
        ("CSF", "csf|cerebrospinal|spinal fluid"),
        ("stool", "stools?|fa?eces|fa?ecal"),
        ("saliva", "saliva|salivary"),
        ("sweat", "sweat"),
        (
            "body fluid",
            "(?:body|pleural|peritoneal|ascitic|synovial|joint|pericardial|amniotic) fluid",
        ),
    ]
    .into_iter()
    .map(|(said, words)| {
        let rx = pattern(&format!(r"\b(?:{words})\b"), true, false);
        (said, rx.expect("a pattern"))
    })
    .collect();
    let without = pattern(
        r"\b(?:without|w/o|no) (?:micro\w*|reflex|culture)\b",
        true,
        false,
    )
    .expect("a pattern");
    let not_one = pattern(
        r"\b(?:occult blood|(?:red|white) blood cells?)\b",
        true,
        false,
    )
    .expect("a pattern");
    let found = pattern(r"[^\W\d_]+", false, false).expect("a pattern");
    let of_any = "a and analysis automated by clean catch collection complete culture exam examination for hour \
        hours hr hrs if in indicated manual microscopic microscopy of only panel poc poct random randm reflex \
        reflexed rflx routine sample screen specimen spot stain studies study test tests timed to void w with";
    let of_one = |one: &str| match one {
        "urine" => {
            "alb albumin creat creatinine dip dipstick gross m macroscopic micro midstream prot protein ratio sediment stick total"
        }
        "CSF" => "cell cells count counts diff differential fluid glucose gram protein total",
        "stool" => "fat fit immunochemical occult ova parasite parasites",
        "saliva" => "cortisol",
        "sweat" => "chloride",
        "body fluid" => "cell cells count counts diff differential glucose gram protein total",
        _ => "",
    };
    let words = join_words;
    let cleaned = |r: &Regex, s: &str| r.sub(" ", s, 0).expect("an answer");
    let measured = |s: &str| {
        let cut: String = s.chars().take(500).collect();
        let text = cleaned(&not_one, &words(&cut));
        specimens
            .iter()
            .filter(|(_, r)| r.search(&text).expect("an answer").is_some())
            .collect::<Vec<_>>()
    };
    let panel_of = |s: &str| {
        let what = measured(s);
        let [(one, r)] = what[..] else {
            return None;
        };
        if *one == "blood" {
            return Some(*one);
        }
        if s.chars().count() > 500 {
            return None;
        }
        let rest = cleaned(&without, &cleaned(&not_one, &words(s)));
        let rest = lower(&cleaned(r, &rest));
        let all = found.find_all(&rest).expect("an answer");
        all.iter()
            .filter_map(|m| m.group(0))
            .all(|w| {
                assert!(w.chars().all(|c| decimal(c).is_none()));
                of_any
                    .split_ascii_whitespace()
                    .chain(of_one(one).split_ascii_whitespace())
                    .any(|x| x == w)
            })
            .then_some(*one)
    };
    let names = LabNames::built_in();
    generated(
        20_000,
        &[
            "urine",
            "URINE",
            "urines",
            "urinalysis",
            "ur",
            "ua",
            "u/a",
            "u\u{17f}e",
            "microalb",
            "umin",
            " ",
            " ",
            " ",
            ",",
            "/",
            "-",
            "_",
            "x",
            "2",
            "\u{b2}",
            "\u{663}",
            "\u{e9}",
            "\u{130}",
            "\u{131}",
            "\u{212a}",
            "occult ",
            "blood",
            "red ",
            "white ",
            "cell",
            "s",
            "without ",
            "w/o ",
            "no ",
            "micro",
            "reflex",
            "culture",
            "csf",
            "spinal ",
            "fluid",
            "body ",
            "joint ",
            "stool",
            "fa",
            "eces",
            "ecal",
            "saliva",
            "ry",
            "sweat",
            "serum",
            "with",
            "and",
            "total",
            "fit",
            "gram",
            "cortisol",
            "chloride",
            "bld",
            "plasma",
            "clearance",
            "cerebrospinal",
        ],
        12,
        |s| {
            let one = panel_of(&s)
                .filter(|one| *one != "blood")
                .unwrap_or_default();
            assert_eq!(names.specimen_said("Zorb", &[&s], None), one, "panel {s:?}");
            let what = measured(&s);
            let named = match what[..] {
                [(one, _)] => Some(*one),
                _ => None,
            };
            let said = named.filter(|one| *one != "blood").unwrap_or_default();
            assert_eq!(
                names.specimen_said("Zorb", &[], Some(&s)),
                said,
                "specimen {s:?}"
            );
            let expected = if what.is_empty() { "urine" } else { "" };
            assert_eq!(
                names.specimen_said(&s, &["Urine"], None),
                expected,
                "name {s:?}"
            );
        },
    );
}
