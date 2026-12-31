//! `float_repr` against the table Python wrote (`python3 tools/pycompat_data.py float_repr`): a float's bits as 16 hex
//! digits, a tab, its `repr`.

use pycompat::float_repr;

const TABLE: &str = include_str!("data/float_repr.tsv");

/// (bits, repr) for every line, after checking that each one was read
fn rows() -> Vec<(u64, &'static str)> {
    let rows: Vec<_> = TABLE
        .lines()
        .filter_map(|line| {
            let (bits, repr) = line.split_once('\t')?;
            Some((u64::from_str_radix(bits, 16).ok()?, repr))
        })
        .collect();
    assert_eq!(
        rows.len(),
        TABLE.lines().count(),
        "a line isn't 16 hex digits, a tab and a repr"
    );
    assert!(rows.len() > 2000, "only {} lines", rows.len());
    rows
}

#[test]
fn float_repr_matches_python() {
    let differ: Vec<String> = rows()
        .into_iter()
        .filter_map(|(bits, python)| {
            let rust = float_repr(f64::from_bits(bits));
            (rust != python).then(|| format!("{bits:016x}: Python {python:?}, Rust {rust:?}"))
        })
        .collect();
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
}

/// What's written reads back as the same float, to the bit; a NaN's payload isn't written
#[test]
fn float_repr_roundtrip() {
    let lost: Vec<String> = rows()
        .into_iter()
        .filter(|&(bits, _)| !f64::from_bits(bits).is_nan())
        .filter_map(|(bits, _)| {
            let text = float_repr(f64::from_bits(bits));
            let back = text.parse::<f64>().map(f64::to_bits);
            (back != Ok(bits)).then(|| format!("{bits:016x} written {text:?}"))
        })
        .collect();
    let first: Vec<&String> = lost.iter().take(5).collect();
    assert!(
        lost.is_empty(),
        "{} don't read back, the first: {first:#?}",
        lost.len()
    );
}
