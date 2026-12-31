//! Python's numbers as text, rounding and `float()`

/// Python's `format(x, ".{digits}g")`
pub fn format_g(_x: f64, _digits: u8) -> String {
    String::new()
}

/// Python's `format(x, ".{places}f")`
pub fn format_fixed(_x: f64, _places: u8) -> String {
    String::new()
}

/// Python's `round(x, places)`
pub fn round_to(_x: f64, _places: i32) -> f64 {
    0.0
}

/// Python's `float(s)`
pub fn parse_float(_s: &str) -> Option<f64> {
    None
}
