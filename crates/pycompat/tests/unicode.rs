//! Every character against what Python says of it (`python3 tools/pycompat_data.py unicode_blocks`): a block of 256
//! code points a line, its number in hex, a tab, the SHA-256 of what Python gives for each character in it. What is
//! hashed, and in what order, is in the table's maker.

use pycompat::text::{
    Major, casefold, decimal, is_printable, is_space, is_word, lower, major, nfc, nfkc,
};
use sha2::{Digest, Sha256};

const TABLE: &str = include_str!("data/unicode_blocks.tsv");
const CLASSES: &str = include_str!("data/combining_classes.tsv");

fn hex(digest: &[u8]) -> String {
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// What Rust says of `c`, as the table's maker says it of Python: each part ended by the byte FF
fn said(c: char, data: &mut Vec<u8>) {
    let s = c.to_string();
    let marked = format!("a\u{315}{c}\u{300}\u{323}");
    let flag = |yes: bool| String::from(if yes { "1" } else { "0" });
    let letter = match major(c) {
        Major::L => "L",
        Major::M => "M",
        Major::N => "N",
        Major::P => "P",
        Major::S => "S",
        Major::Z => "Z",
        Major::C => "C",
    };
    let parts = [
        lower(&s),
        casefold(&s),
        nfc(&s),
        nfkc(&s),
        String::from(letter),
        decimal(c).map_or_else(|| String::from("-"), |value| value.to_string()),
        flag(is_printable(c)),
        flag(is_space(c)),
        flag(is_word(c)),
        lower(&format!("A{c}\u{3a3}")),
        lower(&format!("{c}\u{3a3}")),
        lower(&format!("A\u{3a3}{c}")),
        nfc(&marked),
        nfkc(&marked),
    ];
    for part in parts {
        data.extend_from_slice(part.as_bytes());
        data.push(0xff);
    }
}

#[test]
fn every_character_matches_python() {
    let mut rows = 0;
    let mut characters = 0;
    let mut differ = Vec::new();
    for (row, line) in TABLE.lines().enumerate() {
        let (block, python) = line.split_once('\t').unwrap();
        let block = u32::from_str_radix(block, 16).unwrap();
        let mut data = Vec::new();
        for c in (block * 256..(block + 1) * 256).filter_map(char::from_u32) {
            said(c, &mut data);
            characters += 1;
        }
        let rust = hex(&Sha256::digest(&data));
        if rust != python {
            differ.push(format!(
                "row {}: U+{:04X} to U+{:04X}",
                row + 1,
                block * 256,
                block * 256 + 255
            ));
        }
        rows += 1;
    }
    assert_eq!((rows, characters), (4344, 1_112_064));
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} blocks differ, the first: {first:#?}",
        differ.len()
    );
}

/// Each character with a combining class, before and after one mark of each class: a class that differs from Python's
/// puts some two of them in another order. A line of `combining_classes.tsv` is the character, its class and the
/// SHA-256 of what Python's NFC gives; the mark of a class is its first character that NFC leaves as it is.
#[test]
fn every_combining_class_matches_python() {
    let rows: Vec<(char, u8, &str)> = CLASSES
        .lines()
        .map(|line| {
            let mut parts = line.split('\t');
            let point = u32::from_str_radix(parts.next().unwrap(), 16).unwrap();
            let class = parts.next().unwrap().parse().unwrap();
            (char::from_u32(point).unwrap(), class, parts.next().unwrap())
        })
        .collect();
    let mut marks = std::collections::BTreeMap::new();
    for &(c, class, _) in &rows {
        if nfc(&c.to_string()) == c.to_string() {
            marks.entry(class).or_insert(c);
        }
    }
    assert_eq!((rows.len(), marks.len()), (922, 55));
    let mut differ = Vec::new();
    for &(c, class, python) in &rows {
        let mut data = Vec::new();
        for &mark in marks.values() {
            for pair in [[c, mark], [mark, c]] {
                data.extend_from_slice(nfc(&String::from_iter(pair)).as_bytes());
                data.push(0xff);
            }
        }
        if hex(&Sha256::digest(&data)) != python {
            differ.push(format!("U+{:04X}, class {class}", u32::from(c)));
        }
    }
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} characters differ, the first: {first:#?}",
        differ.len()
    );
}
