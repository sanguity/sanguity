//! Python's difflib: how alike two texts are. Not yet written.

/// `SequenceMatcher(None, a, b).ratio()`
pub fn ratio(_a: &str, _b: &str) -> f64 {
    0.0
}

/// `get_close_matches`: the places in `of` of the best, best first
pub fn close_matches(_word: &str, _of: &[&str], _n: usize, _cutoff: f64) -> Vec<usize> {
    Vec::new()
}
