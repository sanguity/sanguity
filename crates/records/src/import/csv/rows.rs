//! Reading a spreadsheet of rows under a row of column names, whatever its columns are for: the header row, the rows,
//! the rows left out, how their dates read, and why a file of an upload wasn't read

use pycompat::csv::{ReadError, Reader, Row as Cells};
use pycompat::text::{decimal, strip};

use crate::Edition;
use crate::import::csv::header::delimiter;
use crate::import::csv::text::read_text;
use crate::import::csv::warnings::Warnings;
use crate::import::{Ask, Budget, Column, Open, Question, Refusal, Rel, Stop, Warning};
use crate::labs::dates::{DayMonth, Order, Reads, either_way, read_dates};
use crate::labs::row::{block, norm};

/// The lines among which the row of column names is looked for
const HEADER_LINES: usize = 10;

/// What the reading of a header row asks of an importer's columns
pub(crate) trait Columns: Copy {
    /// The columns a header row names
    fn of<'a>(cells: impl Iterator<Item = &'a str>) -> Self;

    /// How well the row names them
    fn score(&self) -> usize;

    /// Whether every column a file can't be read without is there
    fn all_required(&self) -> bool;
}

/// Columns that can be chosen by hand
pub(crate) trait Mapped: Columns {
    type Col: Copy;

    /// The column a mapping names
    fn col(name: &str) -> Option<Self::Col>;

    /// Reads `col` from the header's column `at`
    fn set(&mut self, col: Self::Col, at: usize);

    /// The refusal of a place, from 0, outside the header
    fn not_in_file(at: usize, col: Self::Col) -> Refusal;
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
pub(crate) struct Broken {
    line: usize,
    words: &'static str,
}

impl Broken {
    pub(crate) fn refusal(self, rel: &str) -> Refusal {
        Refusal::BrokenRow {
            rel: rel.to_owned(),
            line: self.line,
            words: self.words.to_owned(),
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
    reader: &mut Reader<'_>,
    buffer: &mut Buffer,
    before: usize,
    b: &mut Budget,
) -> Result<Result<bool, Broken>, Stop> {
    let most = usize::try_from(b.limits().cells).unwrap_or(usize::MAX);
    let read = reader.read(&mut buffer.row, most);
    if let Some(more) = buffer.row.room().checked_sub(buffer.held) {
        b.hold(more)?;
        buffer.held = buffer.row.room();
    }
    match read {
        Ok(read) => Ok(Ok(read)),
        Err(ReadError::Csv(e)) => Ok(Err(Broken {
            line: before.saturating_add(reader.line()),
            words: e.said(),
        })),
        Err(ReadError::TooManyCells | ReadError::RowTooLong) => Err(Refusal::OverLimit.into()),
    }
}

/// The best row of column names among the first lines; none where they hold nothing
pub(crate) fn header<C: Columns>(
    text: &str,
    b: &mut Budget,
) -> Result<Result<Option<Head<C>>, Broken>, Stop> {
    let mut best: Option<Head<C>> = None;
    let mut buffer = Buffer::default();
    for (line, written) in text.split('\n').take(HEADER_LINES).enumerate() {
        if strip(written).is_empty() {
            continue;
        }
        let delimiter = delimiter(written);
        let mut reader = Reader::new(written, delimiter);
        if let Err(broken) = next_row(&mut reader, &mut buffer, line, b)? {
            b.release(buffer.held);
            return Ok(Err(broken));
        }
        let row = &buffer.row;
        b.cells(row.len())?;
        let cols = C::of(row.iter());
        if best.as_ref().is_none_or(|h| cols.score() > h.cols.score()) {
            // held before the cells are made
            let held = row
                .iter()
                .map(|c| size_of::<String>() + block(c.len()))
                .fold(0, usize::saturating_add);
            b.hold(held)?;
            if let Some(before) = best.take() {
                b.release(before.held);
            }
            best = Some(Head {
                line,
                delimiter,
                cells: row.iter().map(str::to_owned).collect(),
                cols,
                held,
            });
        }
        if cols.all_required() {
            break;
        }
    }
    b.release(buffer.held);
    Ok(Ok(best))
}

/// The row of column names of what is read to recognise a file; none where it holds nothing, and nothing of it is held
pub(crate) fn head_columns<C: Columns>(
    text: &str,
    b: &mut Budget,
) -> Result<Result<Option<C>, Broken>, Stop> {
    Ok(header::<C>(text, b)?.map(|head| {
        head.map(|head| {
            b.release(head.held);
            head.cols
        })
    }))
}

/// The columns with those chosen by hand over them; each name looked up in the header is counted
pub(crate) fn mapped<C: Mapped>(
    head: &Head<C>,
    named: &[(String, Column)],
    b: &mut Budget,
) -> Result<Result<C, Refusal>, Stop> {
    let mut cols = head.cols;
    for (name, column) in named {
        let Some(col) = C::col(name) else {
            continue;
        };
        let at = match column {
            Column::At(at) if *at < head.cells.len() => *at,
            Column::At(at) => return Ok(Err(C::not_in_file(*at, col))),
            Column::Named(said) if said.is_empty() => continue,
            Column::Named(said) => {
                b.cells(head.cells.len())?;
                let exact = head.cells.iter().position(|c| strip(c) == strip(said));
                let found = exact.or_else(|| {
                    let said = norm(said);
                    head.cells.iter().position(|c| norm(c) == said)
                });
                let Some(found) = found else {
                    let name = said.clone();
                    return Ok(Err(Refusal::NoSuchColumn { name }));
                };
                found
            }
        };
        cols.set(col, at);
    }
    Ok(Ok(cols))
}

/// The text under the header row
pub(crate) fn body(text: &str, line: usize) -> &str {
    text.splitn(line.saturating_add(2), '\n')
        .nth(line.saturating_add(1))
        .unwrap_or_default()
}

/// Whether a text ends, a ")" aside, in a decimal digit, `mark`, and two more digits
pub(crate) fn ends_in_cents(text: &str, mark: char) -> bool {
    let mut last = text.strip_suffix(')').unwrap_or(text).chars().rev();
    let digit = |c: Option<char>| c.is_some_and(|c| decimal(c).is_some());
    digit(last.next()) && digit(last.next()) && last.next() == Some(mark) && digit(last.next())
}

/// Why a row is left out, each kind held to the first places it names
#[derive(Default)]
pub(crate) struct Skipped {
    of: Vec<(&'static str, usize)>,
}

impl Skipped {
    /// How many places of a kind the warnings name
    const SHOWN: usize = 5;

    pub(crate) fn row(
        &mut self,
        warn: &mut Warnings,
        kind: &'static str,
        at: impl FnOnce() -> String,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let n = match self.of.iter_mut().find(|(k, _)| *k == kind) {
            Some((_, n)) => n,
            None => {
                self.of.push((kind, 0));
                match self.of.last_mut() {
                    Some((_, n)) => n,
                    None => return Ok(()),
                }
            }
        };
        // past the places named, a row is only counted
        let place = if *n < Self::SHOWN {
            let place = at();
            b.hold(block(place.len()) * 2)?;
            place
        } else {
            String::new()
        };
        *n += 1;
        warn.row(kind, place);
        Ok(())
    }
}

/// How a file's numeric dates read, with what is asked and said of them; `held` is what `pairs` holds of the budget,
/// given back once they are read
pub(crate) fn date_order<const N: usize>(
    rel: &str,
    pairs: Vec<[&str; N]>,
    held: usize,
    a: &Ask,
    checks: &mut Vec<Warning>,
    dates: &mut Vec<(Rel, Vec<Question>)>,
    b: &mut Budget,
) -> Result<Order, Stop> {
    let rel = rel.to_owned();
    let read = read_dates(&pairs, a.dates.get(&rel), a.prefer);
    b.release(held);
    for sep in read.guessed {
        let how = match read.order.get(&sep) {
            Some(Reads::As(how)) => *how,
            _ => DayMonth::MonthFirst,
        };
        let said = either_way(&rel, sep, how);
        b.hold(block(said.len()) * 2)?;
        checks.push(Warning::Check(said));
    }
    if !read.questions.is_empty() {
        b.hold(read.questions.len() * 512 + block(rel.len()))?;
        dates.push((rel, read.questions));
    }
    Ok(read.order)
}

/// Gives `read` a file's text, held while it runs; why the file wasn't read, where that is the file's alone
pub(crate) fn with_text(
    rel: &Rel,
    file: &dyn Open,
    b: &mut Budget,
    read: impl FnOnce(&str, &mut Budget) -> Result<Option<Refusal>, Stop>,
) -> Result<Option<Refusal>, Stop> {
    let most = b.limits().file_bytes;
    if file.size().map_err(|_| Stop::Unreadable)? > most {
        return Ok(Some(Refusal::TooLarge {
            rel: rel.clone(),
            most,
        }));
    }
    let text = match read_text(file, b) {
        Ok(text) => text,
        Err(Stop::Refused(refusal)) if refusal != Refusal::OverLimit => return Ok(Some(refusal)),
        Err(stop) => return Err(stop),
    };
    let refused = read(&text, b);
    b.release(text.len());
    refused
}

/// Why an upload none of whose files was read is refused: `none` where it has no spreadsheet
pub(crate) fn none_took(refused: Vec<(Rel, Refusal)>, none: impl Fn() -> Refusal) -> Refusal {
    let mut each: Vec<Refusal> = refused.into_iter().map(|(_, refusal)| refusal).collect();
    match each.len() {
        0 => none(),
        1 => each.pop().unwrap_or_else(none),
        _ => Refusal::EveryFile(each),
    }
}

/// Says of each file that wasn't read why
pub(crate) fn say_not_read(
    refused: Vec<(Rel, Refusal)>,
    edition: Edition,
    warn: &mut Warnings,
    b: &mut Budget,
) -> Result<(), Stop> {
    for (file, refusal) in refused {
        // a sentence may quote a whole row of names: its room is held before it is made
        let most = refusal.said_most(edition);
        b.hold(most)?;
        let text = format!("Not read: {}", refusal.said(edition));
        b.hold(block(text.len()).saturating_sub(most))?;
        warn.add(Warning::NotRead {
            text,
            file,
            why: true,
        });
    }
    Ok(())
}
