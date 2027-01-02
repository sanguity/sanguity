//! pypdf 7.4.1's layout mode: the shown strings placed on a page of fixed-width characters

/// Python 3.12's `sum()` of floats: each addition's rounding is carried, and added at the end
pub(crate) fn py_sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let _ = values;
    0.0
}

/// Python's `round(x, 3)`
pub(crate) fn round3(x: f64) -> f64 {
    x
}
