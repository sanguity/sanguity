//! Reading a spreadsheet of rows under a row of column names, whatever its columns are for: the header row, the rows,
//! the rows left out, how their dates read, and why a file of an upload wasn't read

use pycompat::csv::{Reader, Row as Cells};

use crate::Edition;
use crate::import::csv::warnings::Warnings;
use crate::import::{Ask, Budget, Open, Question, Refusal, Rel, Stop, Warning};
use crate::labs::dates::Order;

/// What the reading of a header row asks of an importer's columns
pub(crate) trait Columns: Copy {
    /// The columns a header row names
    fn of<'a>(cells: impl Iterator<Item = &'a str>) -> Self;

    /// How well the row names them
    fn score(&self) -> usize;

    /// Whether every column a file can't be read without is there
    fn all_required(&self) -> bool;
}

/// The row of column names
pub(crate) struct Head<C> {
    /// Its line, from 0
    pub(crate) line: usize,
    pub(crate) delimiter: char,
    pub(crate) cells: Vec<String>,
    pub(crate) cols: C,
    /// What `cells` holds of the budget
    pub(crate) held: usize,
}

/// A row that Python's csv reader fails on, by the line it fails on, from 1
pub(crate) struct Broken;

impl Broken {
    pub(crate) fn refusal(self, rel: &str) -> Refusal {
        Refusal::Empty {
            rel: rel.to_owned(),
        }
    }
}

/// The row being read, and what is held for the room it has taken
#[derive(Default)]
pub(crate) struct Buffer {
    pub(crate) row: Cells,
    pub(crate) held: usize,
}

/// The next row, its room held as it grows (the caller releases it after the last); a row of more cells than may be
/// read is over the limit
pub(crate) fn next_row(
    _reader: &mut Reader<'_>,
    _buffer: &mut Buffer,
    _before: usize,
    _b: &mut Budget,
) -> Result<Result<bool, Broken>, Stop> {
    Ok(Ok(false))
}

/// The best row of column names among the first lines; none where they hold nothing
pub(crate) fn header<C: Columns>(
    _text: &str,
    _b: &mut Budget,
) -> Result<Result<Option<Head<C>>, Broken>, Stop> {
    Ok(Ok(None))
}

/// The row of column names of what is read to recognise a file; none where it holds nothing, and nothing of it is held
pub(crate) fn head_columns<C: Columns>(
    _text: &str,
    _b: &mut Budget,
) -> Result<Result<Option<C>, Broken>, Stop> {
    Ok(Ok(None))
}

/// The text under the header row
pub(crate) fn body(text: &str, _line: usize) -> &str {
    text
}

/// Whether a text ends, a ")" aside, in a decimal digit, `mark`, and two more digits
pub(crate) fn ends_in_cents(_text: &str, _mark: char) -> bool {
    false
}

/// Why a row is left out, each kind held to the first places it names
#[derive(Default)]
pub(crate) struct Skipped;

impl Skipped {
    pub(crate) fn row(
        &mut self,
        _warn: &mut Warnings,
        _kind: &'static str,
        _at: impl FnOnce() -> String,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }
}

/// How a file's numeric dates read, with what is asked and said of them; `held` is what `pairs` holds of the budget,
/// given back once they are read
pub(crate) fn date_order<const N: usize>(
    _rel: &str,
    _pairs: Vec<[&str; N]>,
    _held: usize,
    _a: &Ask,
    _checks: &mut Vec<Warning>,
    _dates: &mut Vec<(Rel, Vec<Question>)>,
    _b: &mut Budget,
) -> Result<Order, Stop> {
    Ok(Order::default())
}

/// Gives `read` a file's text, held while it runs; why the file wasn't read, where that is the file's alone
pub(crate) fn with_text(
    _rel: &Rel,
    _file: &dyn Open,
    _b: &mut Budget,
    _read: impl FnOnce(&str, &mut Budget) -> Result<Option<Refusal>, Stop>,
) -> Result<Option<Refusal>, Stop> {
    Ok(None)
}

/// Why an upload none of whose files was read is refused: `none` where it has no spreadsheet
pub(crate) fn none_took(_refused: Vec<(Rel, Refusal)>, none: impl Fn() -> Refusal) -> Refusal {
    none()
}

/// Says of each file that wasn't read why
pub(crate) fn say_not_read(
    _refused: Vec<(Rel, Refusal)>,
    _edition: Edition,
    _warn: &mut Warnings,
    _b: &mut Budget,
) -> Result<(), Stop> {
    Ok(())
}
