//! Python's csv reader as `csv.reader(io.StringIO(text), delimiter=d)` reads: not strict, a `"` quoting, two in a
//! quoted cell one of it. A line ends at `\n` alone. One pass, and each cell is copied once, into its row's buffer. The
//! caller says how many cells a row may have, as a line of delimiters is as many cells as it is long.

/// The most characters of a cell
const FIELD_LIMIT: usize = 131_072;
/// The room a row keeps for the next: bytes of text, and cells
const KEPT_TEXT: usize = 64 * 1024;
const KEPT_CELLS: usize = 4 * 1024;

/// The ways Python's reading fails
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CsvError {
    /// A cell past 131,072 characters
    FieldTooLong,
    /// A carriage return outside quotes with more of its line after it
    NewlineInField,
}

impl CsvError {
    /// Python's words
    pub fn said(&self) -> &'static str {
        match self {
            CsvError::FieldTooLong => "field larger than field limit (131072)",
            CsvError::NewlineInField => {
                "new-line character seen in unquoted field - do you need to open the file with newline=''?"
            }
        }
    }
}

/// Why a row wasn't read. Only [`ReadError::Csv`] is Python's `csv.Error`: a caller that passes over one of those must
/// not pass over the others.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReadError {
    Csv(CsvError),
    /// The row has more cells than the caller allows
    TooManyCells,
    /// The row's cells are over 4 GiB of text
    RowTooLong,
}

impl From<CsvError> for ReadError {
    fn from(e: CsvError) -> ReadError {
        ReadError::Csv(e)
    }
}

/// One row's cells, in one buffer
#[derive(Clone, Default)]
pub struct Row {
    text: String,
    /// Where each cell ends in `text`
    ends: Vec<u32>,
}

/// A cell's end as a place in the buffer; `usize::MAX`, which is in no buffer, where it can't be one
fn place(end: u32) -> usize {
    usize::try_from(end).unwrap_or(usize::MAX)
}

impl Row {
    pub fn len(&self) -> usize {
        self.ends.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ends.is_empty()
    }

    pub fn get(&self, i: usize) -> Option<&str> {
        let end = place(*self.ends.get(i)?);
        let start = match i.checked_sub(1) {
            Some(before) => place(*self.ends.get(before)?),
            None => 0,
        };
        self.text.get(start..end)
    }

    pub fn iter(&self) -> impl Iterator<Item = &str> {
        let mut start = 0;
        self.ends.iter().map(move |&end| {
            let end = place(end);
            let cell = self.text.get(start..end).unwrap_or_default();
            start = end;
            cell
        })
    }

    /// The bytes this row holds room for
    pub fn room(&self) -> usize {
        self.text.capacity() + self.ends.capacity() * size_of::<u32>()
    }

    fn clear(&mut self) {
        self.text.clear();
        self.text.shrink_to(KEPT_TEXT);
        self.ends.clear();
        self.ends.shrink_to(KEPT_CELLS);
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    StartRecord,
    StartField,
    InField,
    InQuoted,
    /// After a `"` inside a quoted cell: its end, or the first of two
    QuoteInQuoted,
    /// After the line break that ended a row
    EatCrNl,
}

/// The row being read
struct Parse<'r> {
    row: &'r mut Row,
    state: State,
    /// Characters of the cell being read
    chars: usize,
    /// The most cells the row may have
    most: usize,
}

impl Parse<'_> {
    fn add(&mut self, c: char) -> Result<(), CsvError> {
        if self.chars == FIELD_LIMIT {
            return Err(CsvError::FieldTooLong);
        }
        self.chars += 1;
        self.row.text.push(c);
        Ok(())
    }

    fn save(&mut self) -> Result<(), ReadError> {
        if self.row.ends.len() >= self.most {
            return Err(ReadError::TooManyCells);
        }
        let end = u32::try_from(self.row.text.len()).map_err(|_| ReadError::RowTooLong)?;
        self.row.ends.push(end);
        self.chars = 0;
        Ok(())
    }

    fn take(&mut self, c: char, delimiter: char) -> Result<(), ReadError> {
        let newline = matches!(c, '\n' | '\r');
        match self.state {
            State::StartRecord if newline => self.state = State::EatCrNl,
            State::StartRecord | State::StartField => {
                if newline {
                    self.save()?;
                    self.state = State::EatCrNl;
                } else if c == '"' {
                    self.state = State::InQuoted;
                } else if c == delimiter {
                    self.save()?;
                    self.state = State::StartField;
                } else {
                    self.add(c)?;
                    self.state = State::InField;
                }
            }
            State::InField => {
                if newline {
                    self.save()?;
                    self.state = State::EatCrNl;
                } else if c == delimiter {
                    self.save()?;
                    self.state = State::StartField;
                } else {
                    self.add(c)?;
                }
            }
            State::InQuoted => {
                if c == '"' {
                    self.state = State::QuoteInQuoted;
                } else {
                    self.add(c)?;
                }
            }
            State::QuoteInQuoted => {
                if c == '"' {
                    self.add(c)?;
                    self.state = State::InQuoted;
                } else if c == delimiter {
                    self.save()?;
                    self.state = State::StartField;
                } else if newline {
                    self.save()?;
                    self.state = State::EatCrNl;
                } else {
                    self.add(c)?;
                    self.state = State::InField;
                }
            }
            State::EatCrNl => {
                if !newline {
                    return Err(CsvError::NewlineInField.into());
                }
            }
        }
        Ok(())
    }

    /// The end of a line, which is none of its characters
    fn end_of_line(&mut self) -> Result<(), ReadError> {
        match self.state {
            State::StartField | State::InField | State::QuoteInQuoted => {
                self.save()?;
                self.state = State::StartRecord;
            }
            State::EatCrNl => self.state = State::StartRecord,
            State::StartRecord | State::InQuoted => {}
        }
        Ok(())
    }
}

pub struct Reader<'a> {
    rest: &'a str,
    delimiter: char,
    line: usize,
    ended_in_quote: bool,
}

impl<'a> Reader<'a> {
    pub fn new(text: &'a str, delimiter: char) -> Reader<'a> {
        Reader {
            rest: text,
            delimiter,
            line: 0,
            ended_in_quote: false,
        }
    }

    /// The next row, of `most` cells at most, into `row`; false at the end. After an error `row` is empty, and the next
    /// read starts at the next line.
    pub fn read(&mut self, row: &mut Row, most: usize) -> Result<bool, ReadError> {
        row.clear();
        self.ended_in_quote = false;
        let read = self.fill(row, most);
        if read.is_err() {
            row.clear();
        }
        read
    }

    fn fill(&mut self, row: &mut Row, most: usize) -> Result<bool, ReadError> {
        if self.rest.is_empty() {
            return Ok(false);
        }
        let mut parse = Parse {
            row,
            state: State::StartRecord,
            chars: 0,
            most,
        };
        loop {
            let end = self.rest.find('\n').map_or(self.rest.len(), |at| at + 1);
            let Some((line, rest)) = self.rest.split_at_checked(end) else {
                return Ok(false); // `end` is after a `\n` or the text's own end
            };
            self.rest = rest;
            self.line += 1;
            for c in line.chars() {
                parse.take(c, self.delimiter)?;
            }
            parse.end_of_line()?;
            if parse.state == State::StartRecord {
                return Ok(true);
            }
            if self.rest.is_empty() {
                // only a quoted cell goes on past its line, and here there is no more of it
                parse.save()?;
                self.ended_in_quote = true;
                return Ok(true);
            }
        }
    }

    /// Lines read, those inside quotes too
    pub fn line(&self) -> usize {
        self.line
    }

    /// Whether the text ended inside the last row's quotes
    pub fn ended_in_quote(&self) -> bool {
        self.ended_in_quote
    }
}
