//! Lab numbers, ranges and flags: against what 0.4.2 wrote (`python3 tools/pycompat_data.py lab_number`, `lab_range`
//! and `lab_flag`), each scanner against its pattern matched as Python's `re` matches it, and on long text.

mod keyed_table;

use keyed_table::{check, gave, list, read, text};
use proptest::prelude::*;
use proptest::test_runner::{Config, TestRunner};
use pycompat::float_repr;
use pycompat::json::Value;
use pycompat::re::{Flags, Match, Regex};
use pycompat::text::{is_space, strip};
use records::labs::number::{
    Comparator, DecimalComma, Number, ValueParts, comparator, decimal_mark, grouped, number_text,
    numbers, steps, value_parts,
};
use records::labs::ranges::{
    Bounds, Edge, bare_range, flag_known, flag_word, flag_words, kept_flag, range_edge, range_part,
    range_text, report_flag,
};

const NUMBER_TABLE: &str = include_str!("data/lab_number.tsv");
const RANGE_TABLE: &str = include_str!("data/lab_range.tsv");
const FLAG_TABLE: &str = include_str!("data/lab_flag.tsv");

const MODES: [DecimalComma; 3] = [DecimalComma::Unknown, DecimalComma::Yes, DecimalComma::No];

/// A number as the tables write it
fn said(x: Option<Number>) -> Value {
    match x {
        None => Value::Null,
        Some(n) if n.whole => Value::Str(format!("i{:.0}", n.value)),
        Some(n) => Value::Str(format!("f{}", float_repr(n.value))),
    }
}

/// The number a table's argument stands for; None for one it can't stand for
fn given(v: &Value) -> Option<Option<Number>> {
    if *v == Value::Null {
        return Some(None);
    }
    let s = text(v)?;
    let (whole, digits) = match s.strip_prefix('i') {
        Some(digits) => (true, digits),
        None => (false, s.strip_prefix('f')?),
    };
    Some(Some(Number {
        value: digits.parse().ok()?,
        whole,
    }))
}

fn mode(v: &Value) -> Option<DecimalComma> {
    match v {
        Value::Null => Some(DecimalComma::Unknown),
        Value::Bool(true) => Some(DecimalComma::Yes),
        Value::Bool(false) => Some(DecimalComma::No),
        _ => None,
    }
}

/// The first argument, a text
fn one(args: &[Value]) -> Option<&str> {
    text(args.first()?)
}

fn words(items: &[&str]) -> Value {
    Value::Array(items.iter().map(|s| Value::Str((*s).to_owned())).collect())
}

fn sign(c: Comparator) -> &'static str {
    match c {
        Comparator::None => "",
        Comparator::Below => "<",
        Comparator::AtMost => "<=",
        Comparator::Above => ">",
        Comparator::AtLeast => ">=",
    }
}

fn signed(s: &str) -> Option<Comparator> {
    [
        Comparator::None,
        Comparator::Below,
        Comparator::AtMost,
        Comparator::Above,
        Comparator::AtLeast,
    ]
    .into_iter()
    .find(|c| sign(*c) == s)
}

fn edged(s: &str) -> Option<Edge> {
    [Edge::None, Edge::Below, Edge::Above]
        .into_iter()
        .find(|e| e.sign() == s)
}

fn parts(p: Option<ValueParts<'_>>) -> Value {
    p.map_or(Value::Null, |p| {
        Value::Array(vec![
            Value::Str(p.comparator.to_owned()),
            Value::Str(p.number.to_owned()),
            Value::Str(p.rest.to_owned()),
            Value::Bool(p.touching),
        ])
    })
}

#[test]
fn the_numbers_are_python_s() {
    assert_eq!(NUMBER_TABLE.lines().count(), 5992);
    check(NUMBER_TABLE, "number_text", 2247, |args| {
        Some(Some(said(number_text(one(args)?, mode(args.get(1)?)?))))
    });
    check(NUMBER_TABLE, "comparator", 749, |args| {
        Some(gave(sign(comparator(one(args)?)).to_owned()))
    });
    check(NUMBER_TABLE, "value_parts", 749, |args| {
        Some(Some(parts(value_parts(one(args)?))))
    });
    check(NUMBER_TABLE, "decimal_mark", 749, |args| {
        let mark = decimal_mark(one(args)?);
        Some(Some(mark.map_or(Value::Null, |c| Value::Str(c.into()))))
    });
    check(NUMBER_TABLE, "grouped", 749, |args| {
        Some(Some(Value::Bool(grouped(one(args)?))))
    });
    check(NUMBER_TABLE, "numbers", 749, |args| {
        Some(Some(words(&numbers(one(args)?).collect::<Vec<_>>())))
    });
}

#[test]
fn the_ranges_are_python_s() {
    assert_eq!(RANGE_TABLE.lines().count(), 5271);
    check(RANGE_TABLE, "bare_range", 632, |args| {
        Some(gave(bare_range(one(args)?).to_owned()))
    });
    check(RANGE_TABLE, "range_part", 632, |args| {
        let s = one(args)?;
        let [first, second, third] = MODES.map(|c| range_part(s, c));
        assert!(first == second && first == third, "{s:?}");
        Some(Some(words(&[&first.0, &first.1])))
    });
    check(RANGE_TABLE, "range_text", 1896, |args| {
        let (lo, hi, edge) = range_text(one(args)?, mode(args.get(1)?)?);
        Some(Some(Value::Array(vec![
            said(lo),
            said(hi),
            Value::Str(edge.sign().to_owned()),
        ])))
    });
    check(RANGE_TABLE, "range_edge", 2111, |args| {
        let lo = given(args.get(1)?)?;
        let hi = given(args.get(2)?)?;
        let edge = range_edge(one(args)?, lo, hi, mode(args.get(3)?)?);
        Some(gave(edge.sign().to_owned()))
    });
}

#[test]
fn the_flags_are_python_s() {
    assert_eq!(FLAG_TABLE.lines().count(), 3168);
    check(FLAG_TABLE, "flag_word", 195, |args| {
        Some(gave(flag_word(one(args)?)))
    });
    check(FLAG_TABLE, "flag_known", 195, |args| {
        Some(Some(Value::Bool(flag_known(one(args)?))))
    });
    check(FLAG_TABLE, "flag_words", 328, |args| {
        let words = list(args.first()?)?
            .iter()
            .map(text)
            .collect::<Option<Vec<_>>>()?;
        Some(Some(flag_words(&words).map_or(Value::Null, Value::Str)))
    });
    type Rule = fn(&str, Option<Number>, &Bounds, Comparator) -> String;
    for (name, rule) in [
        ("report_flag", report_flag as Rule),
        ("kept_flag", kept_flag as Rule),
    ] {
        check(FLAG_TABLE, name, 1225, |args| {
            let bounds = Bounds {
                lo: given(args.get(2)?)?,
                hi: given(args.get(3)?)?,
                edge: edged(text(args.get(5)?)?)?,
            };
            let cmp = signed(text(args.get(4)?)?)?;
            Some(gave(rule(one(args)?, given(args.get(1)?)?, &bounds, cmp)))
        });
    }
}

fn value(s: &str, c: DecimalComma) -> Option<(f64, bool)> {
    number_text(s, c).map(|n| (n.value, n.whole))
}

#[test]
fn no_thousands_after_a_leading_zero() {
    let cells = ["0,500", "0,05", "1,250", "12,500"];
    let no = cells.map(|s| value(s, DecimalComma::No));
    assert_eq!(
        no,
        [
            None,
            Some((0.05, false)),
            Some((1250.0, true)),
            Some((12500.0, true))
        ]
    );
    let yes = cells.map(|s| value(s, DecimalComma::Yes));
    assert_eq!(yes, [0.5, 0.05, 1.25, 12.5].map(|x| Some((x, false))));
}

#[test]
fn unknown_reads_neither() {
    assert_eq!(value("1,250", DecimalComma::Unknown), None);
}

#[test]
fn whole_numbers_come_from_the_float() {
    for c in MODES {
        let long = number_text("12345678901234567890", c).unwrap();
        assert_eq!(said(Some(long)), Value::Str("i12345678901234567168".into()));
        let zero = number_text("-0", c).unwrap();
        assert_eq!(said(Some(zero)), Value::Str("i0".into()));
        assert_eq!(value("5.0", c), Some((5.0, false)));
    }
}

#[test]
fn other_digits_arent_numbers() {
    for s in [
        "\u{663}",
        "1\u{663}",
        "1.5\u{663}",
        "\u{ff15}",
        "1'234\u{663}",
    ] {
        for c in MODES {
            assert_eq!(number_text(s, c), None, "{s:?}");
        }
        assert_eq!(value_parts(s), None, "{s:?}");
    }
}

#[test]
fn a_number_of_any_length_is_read_as_python_reads_it() {
    let zeros = "0".repeat(70_000);
    let cases = [
        (format!("0.{zeros}1e70001"), Some(1.0)),
        (format!("1{zeros}e-70000"), Some(1.0)),
        (format!("{zeros}5.5"), Some(5.5)),
        (format!("1e{zeros}5"), Some(100_000.0)),
        (format!("1e1{zeros}"), None),
        (format!("1e-1{zeros}"), Some(0.0)),
        (format!("0e1{zeros}"), Some(0.0)),
        ("9".repeat(20_000), None),
    ];
    for (s, x) in cases {
        let got = number_text(&s, DecimalComma::Unknown).map(|n| n.value);
        assert_eq!(got, x, "{}...", s.get(..10).unwrap_or(&s));
    }
}

#[test]
fn at_the_edge() {
    let flag = |x: &str, range: &str| {
        let (lo, hi, edge) = range_text(range, DecimalComma::Unknown);
        let edge_of = range_edge(range, lo, hi, DecimalComma::Unknown);
        assert_eq!(edge_of, edge, "{range}");
        let bounds = Bounds {
            lo,
            hi,
            edge: edge_of,
        };
        let x = number_text(x, DecimalComma::Unknown);
        (report_flag("", x, &bounds, Comparator::None), edge.sign())
    };
    let is = |f: &str, e: &'static str| (f.to_owned(), e);
    assert_eq!(flag("100", "<100"), is("H", "<"));
    assert_eq!(flag("100", "<=100"), is("", ""));
    assert_eq!(flag("100", "up to 100"), is("", ""));
    assert_eq!(flag("60", ">60"), is("L", ">"));
    assert_eq!(flag("60", ">= 60"), is("", ""));
}

/// Everything here that reads a text, on one
fn all(s: &str) {
    for c in MODES {
        let x = number_text(s, c);
        let (lo, hi, _) = range_text(s, c);
        let edge = range_edge(s, lo.or(x), None, c);
        range_part(s, c);
        let bounds = Bounds { lo, hi, edge };
        report_flag(s, x, &bounds, comparator(s));
        kept_flag(s, x, &bounds, Comparator::None);
    }
    value_parts(s);
    grouped(s);
    decimal_mark(s);
    bare_range(s);
    flag_known(&flag_word(s));
    flag_words(&[s]);
    numbers(s).count();
}

/// The steps [`all`] takes on the text `make` gives for `n`
fn taken(make: &dyn Fn(usize) -> String, n: usize) -> u64 {
    let s = make(n);
    let before = steps::taken();
    all(&s);
    steps::taken() - before
}

#[test]
fn long_text_is_linear() {
    // each a text of about `n` characters: what a scanner could read again from every place it could begin
    fn run(
        piece: &'static str,
        start: &'static str,
        end: &'static str,
    ) -> Box<dyn Fn(usize) -> String> {
        Box::new(move |n| format!("{start}{}{end}", piece.repeat(n / piece.chars().count())))
    }
    let mut shapes: Vec<Box<dyn Fn(usize) -> String>> = vec![
        run(" ", "", ""),
        run("1", "", ""),
        run(",", "", ""),
        Box::new(|n| " ".repeat(n) + &"1".repeat(n) + &",".repeat(n)),
        Box::new(|n| {
            "1'234".to_owned() + &"'234".repeat(n / 8) + "." + &"9".repeat(n / 2) + "\u{663}"
        }),
    ];
    for piece in [
        "1,", "1.", ".1", "1 ", "1\u{a0}", "'234", "1'", "-", "<", "or", "=", "(", "[", ")", "*",
        "H ", "a", "e", "1e", "0", "to", "..", "\n", "< ",
    ] {
        for (start, end) in [
            ("", ""),
            ("", "\u{663}"),
            ("5", ""),
            ("<", "x"),
            ("1'234", "\u{663}"),
            ("(", ")"),
        ] {
            shapes.push(run(piece, start, end));
        }
    }
    for start in [
        "less",
        "1",
        "1 to",
        "<",
        "< or",
        "greater than",
        "0.",
        "1e",
        "H",
    ] {
        shapes.push(run(" ", start, "5"));
        shapes.push(run("0", start, "\u{663}"));
    }
    const SHORT: usize = 1_024;
    for (at, make) in shapes.iter().enumerate() {
        let (short, long) = (taken(make, SHORT), taken(make, SHORT * 4));
        assert!(short > 0, "shape {at}");
        assert!(long <= short * 5 + 1_000, "shape {at}: {short} then {long}");
    }
    // the plan's own length
    let cell = " ".repeat(131_072) + &"1".repeat(131_072) + &",".repeat(131_072);
    let before = steps::taken();
    all(&cell);
    assert!(steps::taken() - before < 100 * u64::try_from(cell.len()).unwrap());
}

// The patterns, as `server/importers` writes them
const NUMBER: &str = r"(?a:[-+]?(?:\d{1,3}(?:['\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?)(?![.,'\u00a0\u202f]?\d)";
const BOUNDS: &str = r"<\s*(?:(?i:or)\s*)?=|>\s*(?:(?i:or)\s*)?=|=\s*<|=\s*>|<|>|≤|≥";

fn pattern(p: &str, ignore_case: bool) -> Option<Regex> {
    let flags = Flags {
        ignore_case,
        ..Flags::default()
    };
    Regex::new(p, flags).ok()
}

/// Made-up text out of what the patterns look for
fn any_text() -> impl Strategy<Value = String> {
    let piece = prop_oneof![
        prop::sample::select(vec![
            "0", "1", "2", "5", "34", "567", ".", ",", "'", "\u{a0}", "\u{202f}", " ", " ", "\n",
            "+", "-", "e", "E", "<", ">", "=", "≤", "≥", "or", "OR", "\u{663}", "x",
        ]),
        prop::sample::select(vec![
            "to",
            "TO",
            "..",
            "–",
            "—",
            "less",
            "le\u{17f}s",
            "than",
            "equal",
            "up",
            "greater",
            "more",
            "under",
            "below",
            "over",
            "above",
            "_",
            "(",
            ")",
            "[",
            "]",
            "*",
            "H",
            "l",
        ]),
    ];
    prop::collection::vec(piece, 0..12).prop_map(|pieces| pieces.concat())
}

fn group<'t>(m: &Match<'t>, i: usize) -> &'t str {
    m.group(i).unwrap_or_default()
}

/// What `_range_at` finds: the range's limits, edge and end, by the two patterns
fn range_at(
    span: &Regex,
    bound: &Regex,
    t: &str,
    c: DecimalComma,
) -> Option<(Value, Value, &'static str, usize)> {
    if let Some(m) = span.match_start(t).ok()? {
        let end = m.span(0)?.1;
        return Some(
            match (number_text(group(&m, 1), c), number_text(group(&m, 2), c)) {
                (Some(lo), Some(hi)) if lo.value <= hi.value => {
                    (said(Some(lo)), said(Some(hi)), "", end)
                }
                _ => (Value::Null, Value::Null, "", end),
            },
        );
    }
    let Some(m) = bound.match_start(t).ok()? else {
        return Some((Value::Null, Value::Null, "", 0));
    };
    let end = m.span(0)?.1;
    let Some(x) = number_text(group(&m, 5), c) else {
        return Some((Value::Null, Value::Null, "", end));
    };
    let x = said(Some(x));
    let edge = if m.group(3).is_some() {
        "<"
    } else if m.group(4).is_some() {
        ">"
    } else {
        ""
    };
    Some(if m.group(1).is_some() || m.group(3).is_some() {
        (Value::Null, x, edge, end)
    } else {
        (x, Value::Null, edge, end)
    })
}

#[test]
fn the_scanners_read_as_the_patterns_do() {
    let value = pattern(&format!(r"\s*+({BOUNDS})?\s*+({NUMBER})\s*+(.*)$"), false).unwrap();
    let bound = pattern(&format!(r"\s*({BOUNDS})"), false).unwrap();
    let number = pattern(NUMBER, false).unwrap();
    let thousands = Regex::new(
        r"[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,2}(?:\.\d{3})+",
        Flags {
            ascii: true,
            ..Flags::default()
        },
    )
    .unwrap();
    let span = pattern(
        &format!(r"\s*({NUMBER})\s*(?:-|–|—|\.\.|to\b)\s*({NUMBER})"),
        true,
    )
    .unwrap();
    let limit = pattern(
        &format!(
            r"\s*(?:(<\s*(?:or\s*)?=|=\s*<|≤|less\s+than\s+or\s+equal\s+to|up\s+to)|(>\s*(?:or\s*)?=|=\s*>|≥|(?:greater|more)\s+than\s+or\s+equal\s+to)|(<|less\s+than|under|below)|(>|greater\s+than|more\s+than|over|above))\s*({NUMBER})"
        ),
        true,
    ).unwrap();
    let brackets = pattern(r"\([^()\[\]]*\)|\[[^()\[\]]*\]", false).unwrap();
    let printed = pattern(r"[(\[*]*[A-Za-z][A-Za-z -]*[)\]*]*", false).unwrap();
    let config = Config {
        cases: 20_000,
        failure_persistence: None,
        ..Config::default()
    };
    TestRunner::new(config)
        .run(&any_text(), |s| {
            let by_value = value.match_start(&s).unwrap().map(|m| ValueParts {
                comparator: group(&m, 1),
                number: group(&m, 2),
                rest: group(&m, 3),
                touching: m.span(2).unwrap().1 == m.span(3).unwrap().0,
            });
            prop_assert_eq!(value_parts(&s), by_value, "{:?}", s);
            let found = bound.match_start(&s).unwrap().map(|m| {
                let c: String = group(&m, 1)
                    .chars()
                    .filter(|c| !is_space(*c) && !"orOR".contains(*c))
                    .collect();
                match c.as_str() {
                    "=<" | "≤" => "<=".to_owned(),
                    "=>" | "≥" => ">=".to_owned(),
                    _ => c,
                }
            });
            prop_assert_eq!(sign(comparator(&s)), found.unwrap_or_default(), "{:?}", s);
            let all: Vec<&str> = number
                .find_iter(&s)
                .map(|m| m.unwrap().group(0).unwrap())
                .collect();
            prop_assert_eq!(numbers(&s).collect::<Vec<_>>(), all, "{:?}", s);
            prop_assert_eq!(
                grouped(&s),
                thousands.fullmatch(&s).unwrap().is_some(),
                "{:?}",
                s
            );
            for c in MODES {
                let (lo, hi, edge, _) = range_at(&span, &limit, &s, c).unwrap();
                let (got_lo, got_hi, got_edge) = range_text(&s, c);
                prop_assert_eq!(
                    (said(got_lo), said(got_hi), got_edge.sign()),
                    (lo, hi, edge),
                    "{:?}",
                    s
                );
                let t = strip(&s);
                let end = range_at(&span, &limit, t, c).unwrap().3;
                let cut = (
                    strip(t.get(..end).unwrap()).to_owned(),
                    strip(t.get(end..).unwrap()).to_owned(),
                );
                prop_assert_eq!(range_part(&s, c), cut, "{:?}", s);
            }
            let inside = match brackets.fullmatch(&s).unwrap() {
                Some(_) => strip(s.get(1..s.len() - 1).unwrap()),
                None => &s,
            };
            prop_assert_eq!(bare_range(&s), inside, "{:?}", s);
            let word = flag_word(&s);
            let is_word = printed.fullmatch(&s).unwrap().is_some()
                && flag_known(&word)
                && !["y", "yes", "true", "no", "false", "hu", "lu"].contains(&word.as_str());
            prop_assert_eq!(flag_words(&[&s]), is_word.then(|| s.clone()), "{:?}", s);
            Ok(())
        })
        .unwrap();
}

#[test]
fn a_table_s_arguments_are_read() {
    assert_eq!(given(&read("null").unwrap()), Some(None));
    assert_eq!(
        said(given(&read("\"i5\"").unwrap()).unwrap()),
        Value::Str("i5".into())
    );
}
