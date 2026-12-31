//! Python's text functions: against strings Python wrote down (`python3 tools/pycompat_data.py text_cases`), a few
//! cases by hand, and any string at all.

use proptest::prelude::*;
use pycompat::text::{
    Major, casefold, decimal, first, is_printable, is_space, is_word, join_words, lower, major,
    nfc, nfkc, split, strip,
};

const TABLE: &str = include_str!("data/text_cases.tsv");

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

#[test]
fn strings_match_python() {
    let mut rows = 0;
    let mut differ = Vec::new();
    for (row, line) in TABLE.lines().enumerate() {
        let parts: Vec<String> = line
            .split('\t')
            .map(|part| unquoted(part).unwrap())
            .collect();
        let [s, python @ ..] = parts.as_slice() else {
            panic!("row {}: empty", row + 1);
        };
        let rust = [
            strip(s).to_owned(),
            split(s).collect::<Vec<_>>().join("\n"),
            join_words(s),
            lower(s),
            casefold(s),
            nfc(s),
            nfkc(s),
            first(s, 5).to_owned(),
        ];
        assert_eq!(python.len(), rust.len(), "row {}", row + 1);
        let names = [
            "strip",
            "split",
            "join_words",
            "lower",
            "casefold",
            "nfc",
            "nfkc",
            "first",
        ];
        for ((name, python), rust) in names.iter().zip(python).zip(&rust) {
            if python != rust {
                differ.push(format!(
                    "row {}, {name}({s:?}): Python {python:?}, Rust {rust:?}",
                    row + 1
                ));
            }
        }
        rows += 1;
    }
    assert_eq!(rows, 3000);
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

#[test]
fn python_takes_these_29_characters_for_spaces() {
    let spaces: Vec<u32> = (0..=0x10_FFFF)
        .filter_map(char::from_u32)
        .filter(|&c| is_space(c))
        .map(u32::from)
        .collect();
    let python: Vec<u32> = (0x09..=0x0D)
        .chain(0x1C..=0x20)
        .chain([0x85, 0xA0, 0x1680])
        .chain(0x2000..=0x200A)
        .chain([0x2028, 0x2029, 0x202F, 0x205F, 0x3000])
        .collect();
    assert_eq!(python.len(), 29);
    assert_eq!(spaces, python);
    assert_eq!(strip("\u{1c}\u{a0}a\u{1f}b\u{3000}\u{1d}"), "a\u{1f}b");
    assert_eq!(
        split("\u{1e}a\u{85}\u{85}b ").collect::<Vec<_>>(),
        ["a", "b"]
    );
    assert_eq!(join_words(" \u{2028}a \t\u{202f}b\n"), "a b");
}

#[test]
fn final_sigma_cases() {
    for (given, python) in [
        ("\u{3a3}", "\u{3c3}"),
        ("A\u{3a3}", "a\u{3c2}"),
        ("A\u{3a3}B", "a\u{3c3}b"),
        ("A\u{3a3} B", "a\u{3c2} b"),
        // what is ignored is looked past, on both sides
        ("A'\u{301}\u{3a3}", "a'\u{301}\u{3c2}"),
        ("A\u{3a3}'B", "a\u{3c3}'b"),
        ("A\u{3a3}'", "a\u{3c2}'"),
        // U+0345 is cased and ignored: it is looked past
        ("\u{345}\u{3a3}", "\u{345}\u{3c3}"),
        // a letter in 15.0, later not cased
        ("\u{295}\u{3a3}", "\u{295}\u{3c2}"),
        // a mark in 15.0, so ignored; later not
        ("A\u{1171e}\u{3a3}", "a\u{1171e}\u{3c2}"),
        // no character in 15.0: neither cased nor ignored
        ("\u{1c89}\u{3a3}", "\u{1c89}\u{3c3}"),
        ("A\u{3a3}\u{378}B", "a\u{3c2}\u{378}b"),
        ("A\u{897}\u{3a3}", "a\u{897}\u{3c3}"),
    ] {
        assert_eq!(lower(given), python, "lower({given:?})");
    }
}

#[test]
fn a_character_newer_than_15_is_left_alone() {
    // letters with a small form since Unicode 16, one with a compatibility form, one that is two characters
    for new in [
        "\u{1c89}",
        "\u{a7cb}",
        "\u{10d50}",
        "\u{1ccd6}",
        "\u{105c9}",
    ] {
        for function in [lower, casefold, nfc, nfkc] {
            assert_eq!(function(new), new, "{new:?}");
        }
        let c = new.chars().next().unwrap();
        assert_eq!(major(c), Major::C, "{new:?}");
        assert!(
            !is_printable(c) && !is_word(c) && decimal(c).is_none(),
            "{new:?}"
        );
    }
    // nothing composes or is reordered across one, and what is on either side is still worked on
    assert_eq!(nfc("e\u{301}\u{897}e\u{301}"), "\u{e9}\u{897}\u{e9}");
    assert_eq!(nfc("a\u{301}\u{897}\u{323}"), "\u{e1}\u{897}\u{323}");
    assert_eq!(nfkc("\u{ff21}\u{1ccd6}\u{ff21}"), "A\u{1ccd6}A");
    assert_eq!(lower("A\u{1c89}B"), "a\u{1c89}b");
    // the two whose category later versions changed
    assert_eq!(major('\u{295}'), Major::L);
    assert_eq!(major('\u{1171e}'), Major::M);
    assert!(!is_word('\u{1171e}'));
}

#[test]
fn first_counts_characters() {
    assert_eq!(first("\u{e9}\u{1f600}x", 2), "\u{e9}\u{1f600}");
    assert_eq!(first("\u{e9}\u{1f600}x", 0), "");
    assert_eq!(first("\u{e9}\u{1f600}x", 3), "\u{e9}\u{1f600}x");
    assert_eq!(first("\u{e9}\u{1f600}x", usize::MAX), "\u{e9}\u{1f600}x");
    assert_eq!(first("", 1), "");
}

/// Any string, half of them of the characters that matter here
fn any_text() -> impl Strategy<Value = String> {
    let awkward = prop::sample::select(vec![
        ' ',
        '\u{1c}',
        '\u{a0}',
        '\u{3a3}',
        'A',
        '\'',
        '\u{301}',
        '\u{323}',
        '\u{345}',
        '\u{1100}',
        '\u{1161}',
        '\u{11a8}',
        '\u{130}',
        '\u{fdfa}',
        '\u{378}',
        '\u{1ccd6}',
        '\u{10ffff}',
    ]);
    prop_oneof![
        any::<String>(),
        prop::collection::vec(awkward, 0..40).prop_map(String::from_iter),
    ]
}

proptest! {
    #[test]
    fn nothing_panics(s in any_text(), n in any::<usize>()) {
        for function in [join_words, lower, casefold, nfc, nfkc] {
            function(&s);
        }
        prop_assert!(s.starts_with(first(&s, n)));
        prop_assert!(first(&s, n).chars().count() <= n);
        for c in s.chars() {
            std::hint::black_box((major(c), decimal(c), is_printable(c), is_space(c), is_word(c)));
        }
        prop_assert!(s.contains(strip(&s)));
        prop_assert!(split(&s).all(|word| !word.is_empty()));
    }

    #[test]
    fn split_is_strip_then_split(s in any_text()) {
        prop_assert_eq!(split(&s).collect::<Vec<_>>(), split(strip(&s)).collect::<Vec<_>>());
        prop_assert_eq!(split(&s).collect::<Vec<_>>().join(" "), join_words(&s));
        // no character but a space is lost
        let unspaced: String = s.chars().filter(|&c| !is_space(c)).collect();
        prop_assert_eq!(split(&s).collect::<String>(), unspaced);
    }
}
