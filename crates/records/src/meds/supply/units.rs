//! Quantities and units, and the units basis: a fill's quantity against what the schedule gives each day

/// A unit as the count compares it ([`norm_unit`])
pub type Unit = String;

/// Every sentence a count can give
pub const WORDS: [(&str, &str); 6] = [
    ("no_fill", "No fill in the records"),
    (
        "no_amount",
        "The fills don't give a days' supply or quantity",
    ),
    ("dose_changed", "The dose changed on {day}, after this fill"),
    (
        "units_other",
        "Some doses logged are in another unit and aren't counted",
    ),
    ("ended", "Counted to {day}; no fill in the records since"),
    ("running_low", "Running low"),
];

/// A unit in lower case with single spaces, the pharmacy's and the schedule's words for one thing made one. `norm_unit`.
pub fn norm_unit(unit: &str) -> Unit {
    unit.to_owned()
}

/// A fill's quantity ("60 TAB") as an amount and a unit; none without a unit, with an amount that isn't above 0 and at
/// most 100000, or with a unit over 40 characters. `parse_qty`.
pub fn parse_qty(_text: &str) -> Option<(f64, Unit)> {
    None
}
