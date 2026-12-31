//! `repr` against what Python's gave (`python3 tools/pycompat_data.py repr`).

mod quoted;

use pycompat::repr::repr;
use quoted::unquoted;

const TABLE: &str = include_str!("data/repr.tsv");

#[test]
fn repr_matches_python() {
    let mut rows = 0;
    for line in TABLE.lines() {
        let (s, python) = line.split_once('\t').unwrap();
        let s = unquoted(s).unwrap();
        assert_eq!(repr(&s), unquoted(python).unwrap(), "row {}", rows + 1);
        rows += 1;
    }
    assert!(rows > 2000, "only {rows} rows");
}
