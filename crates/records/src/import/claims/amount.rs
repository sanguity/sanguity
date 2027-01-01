//! Amounts of money and their currencies

use std::collections::BTreeSet;
use std::fmt;

use pycompat::json::Value;

use crate::labs::number::DecimalComma;

/// An amount typed with a comma or a space that is neither in thousands nor a decimal comma
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MoneyCommas;

impl fmt::Display for MoneyCommas {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(
            "write commas only between thousands and a point before the cents, such as 1,250.00 \
             or 12.50",
        )
    }
}

impl std::error::Error for MoneyCommas {}

/// The amount a value of a record says
pub fn of(_value: &Value) -> Option<f64> {
    None
}

/// Whether a value is a text that isn't an amount
pub fn unread(_value: &Value) -> bool {
    false
}

/// An amount of money as typed
pub fn typed(_text: &str) -> Result<Option<f64>, MoneyCommas> {
    Ok(None)
}

/// Whether a number is past the largest amount a record holds
pub fn too_much(_amount: f64) -> bool {
    false
}

/// An amount from a spreadsheet's cell
pub fn cell(_text: &str, _decimal_comma: DecimalComma, _before: bool) -> Option<f64> {
    None
}

/// The currency code a Currency column's cell is
pub fn currency_cell(_text: &str) -> Option<String> {
    None
}

/// The currency code an amount as written names
pub fn currency_of(_text: &str) -> Option<String> {
    None
}

/// The index of a spreadsheet's Currency column
pub fn currency_column(_header: &[String], _taken: &[usize]) -> Option<usize> {
    None
}

/// The Currency column's index where each of its filled cells names a currency
pub fn currency_read<'a>(
    _column: Option<usize>,
    _rows: impl IntoIterator<Item = &'a [String]>,
) -> Option<usize> {
    None
}

/// The currencies a row names
pub fn row_currencies(
    _cells: &[String],
    _column: Option<usize>,
    _amounts: &[&str],
) -> BTreeSet<String> {
    BTreeSet::new()
}
