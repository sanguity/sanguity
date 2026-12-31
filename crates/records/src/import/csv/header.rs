//! The row of column names, and the table under it, as 0.4.2's lab spreadsheet importer finds them. A line is what ends at
//! a line feed, and is counted from 0 here and from 1 in what is said.

use std::collections::HashMap;
use std::fmt;
use std::sync::LazyLock;

use indexmap::IndexMap;
use pycompat::csv::{ReadError, Reader, Row};
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{is_space, lower, strip};

use crate::import::said::shown;
use crate::import::{
    Budget, Column, ColumnMap, Field, Files, HeaderRow, Open, OpenError, Refusal, Rel, Stop,
};
use crate::keys::names::even_header;
use crate::labs::dates::date_parts;

/// How many rows are looked through for the header
pub const HEADER_SCAN: usize = 10;

/// What a spreadsheet's name ends in
pub(super) const EXTENSIONS: [&str; 3] = [".csv", ".tsv", ".txt"];
/// The fields a spreadsheet must have a column for
pub(super) const REQUIRED: [Field; 3] = [Field::Date, Field::Test, Field::Value];
/// A header longer than this names no field once its notes are off, and is cut to it in a remembered layout
const MAX_HEADER: usize = 200;
/// As many columns as the required fields: a row of names nobody recognises has as many
const MIN_COLS: usize = 3;
/// A longer cell than any date is a note
const MAX_DATE: usize = 80;
/// More cells with something in them than any table's row has
const LONG_ROW: usize = 1000;
/// The bytes of a line read again that count as a cell, where it has few cells for its length
const BYTES_A_CELL: usize = 16;
/// The row put after the last: read inside another, a quote mark was never closed
const END: &str = "\x1eend of the file\x1e";

/// The column each field was found in, from 0, in the order found: the header's columns from the left, then what a choice
/// adds. Where two fields have one column, the first is the one it is read as.
pub type Fields = IndexMap<Field, usize>;

/// The known spellings of each field's header, in order (0.4.2's `_LOOKUP`)
#[rustfmt::skip]
pub const SPELLINGS: &[(&str, Field)] = &[
    ("date", Field::Date),
    ("collected", Field::Date),
    ("collection date", Field::Date),
    ("collection date time", Field::Date),
    ("collected date", Field::Date),
    ("date collected", Field::Date),
    ("specimen date", Field::Date),
    ("sample date", Field::Date),
    ("draw date", Field::Date),
    ("date drawn", Field::Date),
    ("test date", Field::Date),
    ("observation date", Field::Date),
    ("result date", Field::Date),
    ("date of service", Field::Date),
    ("service date", Field::Date),
    ("date time", Field::Date),
    ("datetime", Field::Date),
    ("timestamp", Field::Date),
    ("effective date", Field::Date),
    ("reported", Field::Date),
    ("date reported", Field::Date),
    ("resulted", Field::Date),
    ("time", Field::Time),
    ("collection time", Field::Time),
    ("collected time", Field::Time),
    ("time collected", Field::Time),
    ("draw time", Field::Time),
    ("test", Field::Test),
    ("test name", Field::Test),
    ("tests", Field::Test),
    ("analyte", Field::Test),
    ("analyte name", Field::Test),
    ("component", Field::Test),
    ("component name", Field::Test),
    ("name", Field::Test),
    ("lab test", Field::Test),
    ("lab name", Field::Test),
    ("lab test name", Field::Test),
    ("parameter", Field::Test),
    ("item", Field::Test),
    ("observation", Field::Test),
    ("observation name", Field::Test),
    ("result name", Field::Test),
    ("measure", Field::Test),
    ("marker", Field::Test),
    ("biomarker", Field::Test),
    ("description", Field::Test),
    ("test description", Field::Test),
    ("value", Field::Value),
    ("result", Field::Value),
    ("result value", Field::Value),
    ("results", Field::Value),
    ("numeric value", Field::Value),
    ("value numeric", Field::Value),
    ("measurement", Field::Value),
    ("reading", Field::Value),
    ("observed value", Field::Value),
    ("observation value", Field::Value),
    ("your value", Field::Value),
    ("your result", Field::Value),
    ("level", Field::Value),
    ("amount", Field::Value),
    ("unit", Field::Unit),
    ("units", Field::Unit),
    ("uom", Field::Unit),
    ("unit of measure", Field::Unit),
    ("units of measure", Field::Unit),
    ("result unit", Field::Unit),
    ("result units", Field::Unit),
    ("measurement unit", Field::Unit),
    ("range", Field::Range),
    ("reference range", Field::Range),
    ("ref range", Field::Range),
    ("reference interval", Field::Range),
    ("ref interval", Field::Range),
    ("normal range", Field::Range),
    ("reference", Field::Range),
    ("standard range", Field::Range),
    ("reference values", Field::Range),
    ("reference value", Field::Range),
    ("expected range", Field::Range),
    ("normal", Field::Range),
    ("normal values", Field::Range),
    ("ref", Field::Range),
    ("ref ranges", Field::Range),
    ("reference ranges", Field::Range),
    ("target range", Field::Range),
    ("low", Field::Low),
    ("ref low", Field::Low),
    ("reference low", Field::Low),
    ("range low", Field::Low),
    ("low range", Field::Low),
    ("lower limit", Field::Low),
    ("lower bound", Field::Low),
    ("min", Field::Low),
    ("minimum", Field::Low),
    ("normal low", Field::Low),
    ("low limit", Field::Low),
    ("low normal", Field::Low),
    ("lo", Field::Low),
    ("ref range low", Field::Low),
    ("reference range low", Field::Low),
    ("lower reference limit", Field::Low),
    ("lower ref", Field::Low),
    ("high", Field::High),
    ("ref high", Field::High),
    ("reference high", Field::High),
    ("range high", Field::High),
    ("high range", Field::High),
    ("upper limit", Field::High),
    ("upper bound", Field::High),
    ("max", Field::High),
    ("maximum", Field::High),
    ("normal high", Field::High),
    ("high limit", Field::High),
    ("high normal", Field::High),
    ("hi", Field::High),
    ("ref range high", Field::High),
    ("reference range high", Field::High),
    ("upper reference limit", Field::High),
    ("upper ref", Field::High),
    ("flag", Field::Flag),
    ("flags", Field::Flag),
    ("abnormal flag", Field::Flag),
    ("abnormal flags", Field::Flag),
    ("abnormal", Field::Flag),
    ("abn", Field::Flag),
    ("h l", Field::Flag),
    ("hl", Field::Flag),
    ("interpretation", Field::Flag),
    ("abnormal indicator", Field::Flag),
    ("result flag", Field::Flag),
    ("out of range", Field::Flag),
    ("indicator", Field::Flag),
    ("panel", Field::Panel),
    ("panel name", Field::Panel),
    ("order", Field::Panel),
    ("order name", Field::Panel),
    ("ordered test", Field::Panel),
    ("test group", Field::Panel),
    ("group", Field::Panel),
    ("category", Field::Panel),
    ("battery", Field::Panel),
    ("profile", Field::Panel),
    ("test panel", Field::Panel),
    ("lab", Field::Lab),
    ("laboratory", Field::Lab),
    ("performing lab", Field::Lab),
    ("performing laboratory", Field::Lab),
    ("lab name performing", Field::Lab),
    ("source", Field::Lab),
    ("provider", Field::Lab),
    ("facility", Field::Lab),
    ("performed at", Field::Lab),
    ("resulting lab", Field::Lab),
    ("loinc", Field::Loinc),
    ("loinc code", Field::Loinc),
    ("loinc number", Field::Loinc),
    ("loinc id", Field::Loinc),
    ("loinc num", Field::Loinc),
];

static LOOKUP: LazyLock<HashMap<&str, Field>> =
    LazyLock::new(|| SPELLINGS.iter().copied().collect());

/// A cell that is a number alone, as 0.4.2's `_VALUE_RE` reads it: nothing in its third group
static NUMBER_ALONE: LazyLock<Result<Regex, ReError>> = LazyLock::new(|| {
    let bounds = r"<\s*(?:(?i:or)\s*)?=|>\s*(?:(?i:or)\s*)?=|=\s*<|=\s*>|<|>|≤|≥";
    let number = concat!(
        r"(?a:[-+]?(?:\d{1,3}(?:['\u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?)",
        r"(?![.,'\u00a0\u202f]?\d)"
    );
    Regex::new(
        &format!(r"\s*+({bounds})?\s*+({number})\s*+(.*)$"),
        Flags::default(),
    )
});

/// The field a header names (0.4.2's `_field`): as it stands, else without its notes in brackets
pub fn field(header: &str) -> Option<Field> {
    if header.is_empty() {
        return None;
    }
    LOOKUP
        .get(norm(header).as_str())
        .or_else(|| LOOKUP.get(bare_header(header).as_str()))
        .copied()
}

/// The first column of each field a header row names
fn columns_of<'a>(cells: impl Iterator<Item = &'a str>) -> Fields {
    let mut out = Fields::new();
    for (i, cell) in cells.enumerate() {
        if let Some(field) = field(cell) {
            out.entry(field).or_insert(i);
        }
    }
    out
}

/// Whether a row names the columns again
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Again {
    No,
    Yes,
    /// In another order: a second table
    Moved,
}

/// The header of one table, evened out once for all its rows
pub struct Named<'a> {
    columns: &'a Fields,
    /// Each column read: its field, its place and its name
    read: Vec<(Field, usize, String)>,
    /// The names of the required columns that have one
    required: Vec<String>,
}

impl<'a> Named<'a> {
    pub fn new(header: &[String], columns: &'a Fields) -> Named<'a> {
        let name = |k: usize| header.get(k).map(|h| even_header(h)).unwrap_or_default();
        let read: Vec<_> = columns.iter().map(|(&f, &k)| (f, k, name(k))).collect();
        let required = REQUIRED
            .iter()
            .filter_map(|f| columns.get(f))
            .map(|&k| name(k))
            .filter(|n| !n.is_empty())
            .collect();
        Named {
            columns,
            read,
            required,
        }
    }

    /// What a row's cells are, beside the header (0.4.2's `_names_again`): `Yes` where each column read has its own
    /// name there, or none; `Moved` where one has another. A row with a date where the date is read is a result. No list
    /// of the cells is made.
    pub fn again<'c>(&self, mut cells: impl Iterator<Item = &'c str> + Clone) -> Again {
        let date = self.columns.get(&Field::Date);
        let date = date.and_then(|&k| cells.clone().nth(k));
        if date.is_some_and(|d| date_parts(d).is_some()) {
            return Again::No;
        }
        let two_names = self.required.len() >= 2;
        let mut missing: Vec<&str> = self.required.iter().map(String::as_str).collect();
        let mut known = [false; REQUIRED.len()];
        let mut moved = false;
        for (i, cell) in cells.by_ref().enumerate() {
            let named = field(cell);
            for (required, seen) in REQUIRED.iter().zip(&mut known) {
                *seen |= named == Some(*required);
            }
            let short = !longer_than(cell, MAX_HEADER);
            let read_here = self.read.iter().any(|&(_, k, _)| k == i);
            if !(read_here || short && !missing.is_empty()) {
                continue;
            }
            let name = even_header(cell);
            if short {
                missing.retain(|m| *m != name);
            }
            moved |= !name.is_empty()
                && self
                    .read
                    .iter()
                    .any(|(f, k, was)| *k == i && name != *was && named != Some(*f));
        }
        let repeats = two_names && missing.is_empty();
        if !repeats && known.contains(&false) {
            Again::No
        } else if moved {
            Again::Moved
        } else {
            Again::Yes
        }
    }
}

/// [`Named::again`] of one row. A caller with many rows makes one [`Named`].
pub fn names_again(cells: &[&str], header: &[String], columns: &Fields) -> Again {
    Named::new(header, columns).again(cells.iter().copied())
}

#[derive(Clone, PartialEq, Eq)]
pub struct Header {
    /// Its line, from 0, and the line after it
    pub line: usize,
    pub end: usize,
    pub delimiter: char,
    pub cells: Vec<String>,
    pub columns: Fields,
    /// Only the file's first row, as no row above the results holds column names
    pub unnamed: bool,
}

/// Where it is and how many cells it has, none of their text
impl fmt::Debug for Header {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Header")
            .field("line", &self.line)
            .field("end", &self.end)
            .field("cells", &self.cells.len())
            .finish_non_exhaustive()
    }
}

/// What a 64-bit allocator takes for a text of its own: its bytes and 8, in steps of 16, 32 at least; nothing for an
/// empty one
pub(crate) fn block(bytes: usize) -> usize {
    if bytes == 0 {
        0
    } else {
        (bytes.saturating_add(8 + 15) & !15).max(32)
    }
}

/// What a header's cells take to hold, each a `String`
fn held<'a>(cells: impl Iterator<Item = &'a str>) -> usize {
    cells
        .map(|c| size_of::<String>().saturating_add(block(c.len())))
        .fold(0, usize::saturating_add)
}

/// Gives back what [`header`] held for a header that is dropped
pub(super) fn release(header: &Header, b: &mut Budget) {
    b.release(held(header.cells.iter().map(String::as_str)));
}

/// The rows under the header: one text, cell ends, and each row's line
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Rows {
    text: String,
    /// Where each cell ends in `text`
    ends: Vec<u32>,
    /// Each row's line, and where its cells end in `ends`
    rows: Vec<(u32, u32)>,
}

impl Rows {
    pub fn len(&self) -> usize {
        self.rows.len()
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    /// A row's line number, from 1
    pub fn line(&self, row: usize) -> Option<usize> {
        usize::try_from(self.rows.get(row)?.0).ok()
    }

    /// Where a row's cells are in `ends`
    fn span(&self, row: usize) -> Option<(usize, usize)> {
        let start = match row.checked_sub(1) {
            Some(before) => self.rows.get(before)?.1,
            None => 0,
        };
        let end = self.rows.get(row)?.1;
        Some((usize::try_from(start).ok()?, usize::try_from(end).ok()?))
    }

    /// How many cells a row has
    pub fn cells(&self, row: usize) -> usize {
        self.span(row).map_or(0, |(start, end)| end - start)
    }

    pub fn cell(&self, row: usize, i: usize) -> Option<&str> {
        let (start, end) = self.span(row)?;
        let at = start.checked_add(i).filter(|&at| at < end)?;
        let from = match at.checked_sub(1) {
            Some(before) => *self.ends.get(before)?,
            None => 0,
        };
        let to = *self.ends.get(at)?;
        self.text
            .get(usize::try_from(from).ok()?..usize::try_from(to).ok()?)
    }

    /// Adds a row of the cells given
    fn push<'a>(
        &mut self,
        line: usize,
        cells: impl Iterator<Item = &'a str>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let small = |n: usize| u32::try_from(n).map_err(|_| Stop::from(Refusal::OverLimit));
        let room = self.room();
        for cell in cells {
            self.text.push_str(cell);
            self.ends.push(small(self.text.len())?);
        }
        self.rows.push((small(line)?, small(self.ends.len())?));
        // the lists' spare room with what is in them
        b.hold(self.room().saturating_sub(room))
    }

    /// The bytes the three lists hold room for
    fn room(&self) -> usize {
        let ends = self.ends.capacity().saturating_mul(size_of::<u32>());
        let rows = self.rows.capacity().saturating_mul(size_of::<(u32, u32)>());
        self.text
            .capacity()
            .saturating_add(ends.saturating_add(rows))
    }
}

#[derive(Clone, PartialEq, Eq)]
pub struct Table {
    pub header: Header,
    /// The columns read: the header's, and those chosen
    pub columns: Fields,
    /// Lines above the header that are said to be unread, from 1
    pub above: Vec<usize>,
    /// Lines read inside a quote mark left open
    pub inside: Vec<usize>,
    pub rows: Rows,
}

/// The upload's spreadsheets by path, but those that are missing; one whose size can't be told is one of them
pub(super) fn spreadsheets(f: &Files) -> Vec<(&Rel, &dyn Open)> {
    let mut out: Vec<_> = f
        .iter()
        .filter(|(rel, file)| {
            let name = lower(rel);
            EXTENSIONS.iter().any(|end| name.ends_with(end))
                && !matches!(file.size(), Err(OpenError::Missing))
        })
        .collect();
    out.sort_by(|a, b| a.0.cmp(b.0));
    out
}

/// The upload's spreadsheets, by path
pub fn candidates(f: &Files) -> Vec<Rel> {
    spreadsheets(f)
        .into_iter()
        .map(|(rel, _)| rel.clone())
        .collect()
}

/// The delimiter of a header line: the one of tab, semicolon and comma seen most outside quotes, the first of those
/// where several are
pub fn delimiter(line: &str) -> char {
    let mut counts = [('\t', 0_usize), (';', 0), (',', 0)];
    let mut quoted = false;
    for c in line.chars() {
        if c == '"' {
            quoted = !quoted;
        } else if !quoted {
            for (d, n) in &mut counts {
                *n += usize::from(c == *d);
            }
        }
    }
    let mut best = (',', 0);
    for (d, n) in counts {
        if n > best.1 {
            best = (d, n);
        }
    }
    best.0
}

/// A header as it is compared with the known spellings
pub fn norm(header: &str) -> String {
    let mut out = String::new();
    let mut gap = false;
    for c in lower(header).chars() {
        let c = if c == 'µ' { 'u' } else { c };
        if c.is_ascii_digit() || c.is_ascii_lowercase() {
            if gap && !out.is_empty() {
                out.push(' ');
            }
            gap = false;
            out.push(c);
        } else {
            gap = true;
        }
    }
    out
}

fn longer_than(s: &str, n: usize) -> bool {
    s.chars().nth(n).is_some()
}

/// A header without its notes in brackets, evened as [`norm`] does; "" for one too long to hold a name
pub fn bare_header(header: &str) -> String {
    if longer_than(header, MAX_HEADER) {
        return String::new();
    }
    let mut out = String::new();
    let mut rest = header;
    while let Some((before, from)) = rest.find(['(', '[']).and_then(|i| rest.split_at_checked(i)) {
        out.push_str(before);
        let mut chars = from.chars();
        let open = chars.next();
        let close = if open == Some('(') { ')' } else { ']' };
        let inner = chars.as_str();
        if let Some((_, after)) = inner.split_once(close) {
            out.push(' ');
            rest = after;
        } else {
            out.extend(open);
            rest = inner;
        }
    }
    out.push_str(rest);
    norm(&out)
}

/// Where a line starts: its number and its first byte. The byte is past the text's end where there is no such line.
#[derive(Clone, Copy)]
struct At {
    line: usize,
    byte: usize,
}

const TOP: At = At { line: 0, byte: 0 };

fn there(text: &str, at: At) -> bool {
    at.byte <= text.len()
}

/// The line that starts there, without its line feed
fn line_at(text: &str, at: At) -> &str {
    let rest = text.get(at.byte..).unwrap_or_default();
    rest.split_once('\n').map_or(rest, |(line, _)| line)
}

fn next(text: &str, at: At) -> At {
    At {
        line: at.line.saturating_add(1),
        byte: at
            .byte
            .saturating_add(line_at(text, at).len())
            .saturating_add(1),
    }
}

/// The most cells one row is read with
fn most(b: &Budget) -> usize {
    usize::try_from(b.limits().cells).unwrap_or(usize::MAX)
}

/// The next row. `None` where Python raises `csv.Error`; any other failure is over a limit.
fn row_of(reader: &mut Reader, row: &mut Row, b: &Budget) -> Result<Option<bool>, Stop> {
    match reader.read(row, most(b)) {
        Ok(read) => Ok(Some(read)),
        Err(ReadError::Csv(_)) => Ok(None),
        Err(ReadError::TooManyCells | ReadError::RowTooLong) => Err(Refusal::OverLimit.into()),
    }
}

fn odd_quotes(line: &str) -> bool {
    line.bytes().filter(|&c| c == b'"').count() % 2 == 1
}

/// The row that starts at a line, into `row` (0.4.2's `_record`): the line after it and its delimiter. A quoted cell may
/// hold line breaks; a quote mark not closed within [`HEADER_SCAN`] lines is a stray one, and the row that line alone.
fn record(
    text: &str,
    at: At,
    given: Option<char>,
    row: &mut Row,
    b: &Budget,
) -> Result<(At, char, usize), Stop> {
    let first = line_at(text, at);
    let mut odd = odd_quotes(first);
    let (mut lines, mut end, mut after) = (1, at.byte.saturating_add(first.len()), next(text, at));
    while odd && lines < HEADER_SCAN && there(text, after) {
        let line = line_at(text, after);
        odd ^= odd_quotes(line);
        end = after.byte.saturating_add(line.len());
        after = next(text, after);
        lines += 1;
    }
    let joined = if odd {
        first
    } else {
        text.get(at.byte..end).unwrap_or(first)
    };
    let delimiter = given.unwrap_or_else(|| delimiter(joined));
    let mut reader = Reader::new(joined, delimiter);
    let taken = match row_of(&mut reader, row, b)? {
        Some(_) => reader.line().max(1),
        None => 1,
    };
    let mut end = at;
    for _ in 0..taken {
        end = next(text, end);
    }
    // and the bytes looked through
    Ok((end, delimiter, after.byte.saturating_sub(at.byte)))
}

/// The delimiter a line `sep=;` names (0.4.2's `_SEP_LINE`)
fn named_delimiter(line: &str) -> Option<char> {
    let rest = line.trim_start_matches(is_space);
    let mut chars = rest.strip_prefix('"').unwrap_or(rest).chars();
    // ignoring case as Python's patterns do, where the long s is an s
    let word = [
        ['s', 'S', 'ſ'],
        ['e', 'E', 'e'],
        ['p', 'P', 'p'],
        ['=', '=', '='],
    ];
    for of in word {
        if !of.contains(&chars.next()?) {
            return None;
        }
    }
    let delimiter = chars.next().filter(|c| ";,\t|".contains(*c))?;
    let rest = chars.as_str();
    rest.strip_prefix('"')
        .unwrap_or(rest)
        .chars()
        .all(|c| ";,\t| ".contains(c))
        .then_some(delimiter)
}

/// A `sep=` line, the file's first with anything in it: where it is, and its delimiter
fn sep_line(text: &str) -> Option<(At, char)> {
    let mut at = TOP;
    while there(text, at) {
        let line = line_at(text, at);
        if !strip(line).is_empty() {
            return named_delimiter(line).map(|d| (at, d));
        }
        at = next(text, at);
    }
    None
}

/// The first column of a row that holds a date
fn date_at(row: &Row) -> Option<usize> {
    row.iter()
        .position(|c| !longer_than(c, MAX_DATE) && date_parts(c).is_some())
}

/// Whether a cell reads as a number alone, as a result's do and a column's name doesn't
fn number_alone(cell: &str) -> Result<bool, Stop> {
    let over = |_| Stop::from(Refusal::OverLimit);
    let pattern = NUMBER_ALONE.as_ref().map_err(|&e| over(e))?;
    let found = pattern.match_start(strip(cell)).map_err(over)?;
    Ok(found.is_some_and(|m| m.group(3).is_none_or(str::is_empty)))
}

/// A row the header may be, without its cells
struct Candidate {
    at: At,
    end: At,
    delimiter: char,
    cells: usize,
    /// Cells with anything to be seen in them
    filled: usize,
    columns: Fields,
    date_at: Option<usize>,
    /// Whether a cell reads as a date or as a number alone
    data: bool,
}

impl Candidate {
    fn required(&self) -> usize {
        REQUIRED
            .iter()
            .filter(|f| self.columns.contains_key(*f))
            .count()
    }
}

/// The row that is the header (0.4.2's `_header`), and whether it is only the file's first row. `count`: the cells read
/// are taken off the limit, which a caller that reads the rows again doesn't ask.
fn scan(
    text: &str,
    sep: Option<(At, char)>,
    count: bool,
    b: &mut Budget,
) -> Result<Option<(Candidate, bool)>, Stop> {
    let mut at = sep.map_or(TOP, |(at, _)| next(text, at));
    let sep = sep.map(|(_, d)| d);
    let mut rows: Vec<Candidate> = Vec::new();
    // Neither this row's buffer nor `pick`'s own is counted. Each holds one row, so at most the file, which
    // `file_bytes` bounds: about 600 MB together for a file of 50 MB that is one line, inside the server's limit
    let mut row = Row::default();
    while there(text, at) && rows.len() < HEADER_SCAN {
        if strip(line_at(text, at)).is_empty() {
            at = next(text, at);
            continue;
        }
        let (end, delimiter, _) = record(text, at, sep, &mut row, b)?;
        // before anything is made of the cells: all of them for a search of its own, else those of a row with more in it
        // than a table has, which the search looks at here as well as where the rows are read
        if count {
            b.cells(row.len())?;
        } else {
            let filled = row.iter().filter(|c| !c.is_empty()).count();
            if filled > LONG_ROW {
                b.cells(filled)?;
            }
        }
        let filled = row
            .iter()
            .filter(|c| !c.is_empty() && !shown(c).is_empty())
            .count();
        if filled > 0 {
            let columns = columns_of(row.iter());
            let all = REQUIRED.iter().all(|f| columns.contains_key(f));
            // what a row holds matters only where no row names every required column
            let date_at = if all { None } else { date_at(&row) };
            let mut data = date_at.is_some();
            if !(all || data) {
                for cell in row.iter().filter(|c| !longer_than(c, MAX_DATE)) {
                    if number_alone(cell)? {
                        data = true;
                        break;
                    }
                }
            }
            let candidate = Candidate {
                at,
                end,
                delimiter,
                cells: row.len(),
                filled,
                columns,
                date_at,
                data,
            };
            if all {
                return Ok(Some((candidate, false)));
            }
            rows.push(candidate);
        }
        at = end;
    }
    pick(text, rows, b)
}

/// The header among rows none of which names every required column: of those above the first result, the one naming most
/// of them where one names two, else the first of names that a row under it is as wide as; else the first row, unnamed.
fn pick(
    text: &str,
    mut rows: Vec<Candidate>,
    b: &mut Budget,
) -> Result<Option<(Candidate, bool)>, Stop> {
    // the results' rows: those with a date in the column where the last of them has one
    let dated = || {
        rows.iter()
            .enumerate()
            .filter(|(_, r)| r.cells >= MIN_COLS && r.filled >= MIN_COLS)
            .filter_map(|(n, r)| Some((n, r.date_at?)))
    };
    let column = dated().next_back().map(|(_, k)| k);
    let first = dated()
        .find(|&(_, k)| Some(k) == column)
        .map_or(rows.len(), |(n, _)| n);
    let named: Vec<usize> = (0..first)
        .filter(|&n| rows.get(n).is_some_and(|r| !r.data))
        .collect();
    let rank = |n: usize| {
        rows.get(n)
            .map_or((0, 0), |r| (r.required(), r.columns.len()))
    };
    // the first of the best
    let best = named
        .iter()
        .copied()
        .reduce(|a, n| if rank(n) > rank(a) { n } else { a });
    let mut chosen = best.filter(|&n| rank(n).0 >= 2);
    if chosen.is_none() {
        let mut row = Row::default();
        // 2: a column or more without a name
        'least: for least in [MIN_COLS, 2] {
            let wide = || {
                named.iter().copied().filter(|&n| {
                    rows.get(n)
                        .is_some_and(|r| r.cells >= MIN_COLS && r.filled >= least)
                })
            };
            for n in wide() {
                let Some(header) = rows.get(n) else { continue };
                for under in rows.iter().skip(n + 1) {
                    let (_, _, looked) =
                        record(text, under.at, Some(header.delimiter), &mut row, b)?;
                    // a row read again, under each name row tried: its cells count each time, or the bytes where one
                    // cell is long
                    b.cells(row.len().max(looked / BYTES_A_CELL))?;
                    if row.len() == header.cells {
                        chosen = Some(n);
                        break 'least;
                    }
                }
            }
            if let Some(n) = wide().next() {
                chosen = Some(n);
                break;
            }
        }
    }
    let chosen = chosen.or(best);
    let n = chosen.unwrap_or(0);
    Ok((n < rows.len()).then(|| (rows.swap_remove(n), chosen.is_none())))
}

/// The cells of the row just read, kept: held in `b`
fn keep(row: &Row, b: &mut Budget) -> Result<Vec<String>, Stop> {
    b.hold(held(row.iter()))?;
    Ok(row.iter().map(str::to_owned).collect())
}

/// The header, and where the line after it starts
fn find(
    text: &str,
    sep: Option<(At, char)>,
    count: bool,
    b: &mut Budget,
) -> Result<Option<(Header, At)>, Stop> {
    let Some((found, unnamed)) = scan(text, sep, count, b)? else {
        return Ok(None);
    };
    let mut row = Row::default();
    record(text, found.at, sep.map(|(_, d)| d), &mut row, b)?;
    let header = Header {
        line: found.at.line,
        end: found.end.line,
        delimiter: found.delimiter,
        cells: keep(&row, b)?,
        columns: found.columns,
        unnamed,
    };
    Ok(Some((header, found.end)))
}

/// The header of a spreadsheet's text, or `None` where it holds nothing. Its cells stay held in `b`.
pub fn header(text: &str, b: &mut Budget) -> Result<Option<Header>, Stop> {
    Ok(find(text, sep_line(text), true, b)?.map(|(header, _)| header))
}

/// One cell of a header row as a matched layout keeps it
fn lookup_header(cell: &str) -> String {
    pycompat::text::first(&shown(cell), MAX_HEADER).to_owned()
}

/// A header row's cells as a matched layout keeps them
pub fn lookup_headers(cells: &[String]) -> Vec<String> {
    cells.iter().map(|c| lookup_header(c)).collect()
}

/// Whether a remembered layout's header row is exactly this one. Not where a name was cut, as what followed isn't known.
pub fn same_headers(a: &[String], b: &[String]) -> bool {
    a == b && b.iter().all(|h| !longer_than(h, MAX_HEADER - 1))
}

/// The columns a choice names (0.4.2's `_resolve_mapping`): by place, or by the header's text, as written and then as
/// compared. One pass over the header for all of them.
fn chosen(cells: &[String], map: &ColumnMap) -> Result<Fields, Stop> {
    let wanted: Vec<(&str, String)> = map
        .iter()
        .filter_map(|(_, column)| match column {
            Column::Named(name) if !name.is_empty() => Some((strip(name), norm(name))),
            _ => None,
        })
        .collect();
    let mut hits: Vec<(Option<usize>, Option<usize>)> = vec![(None, None); wanted.len()];
    if !wanted.is_empty() {
        for (i, cell) in cells.iter().enumerate() {
            let (written, compared) = (strip(cell), norm(cell));
            for ((name, evened), (exact, near)) in wanted.iter().zip(&mut hits) {
                if written == *name {
                    exact.get_or_insert(i);
                }
                if compared == *evened {
                    near.get_or_insert(i);
                }
            }
        }
    }
    let mut hits = hits.into_iter();
    let mut out = Fields::new();
    for &(field, ref column) in map {
        let at = match column {
            Column::At(at) if *at < cells.len() => *at,
            Column::At(at) => return Err(Refusal::ColumnNotInFile { at: *at, field }.into()),
            Column::Named(name) if name.is_empty() => continue,
            Column::Named(name) => hits
                .next()
                .and_then(|(exact, near)| exact.or(near))
                .ok_or_else(|| Refusal::NoSuchColumn { name: name.clone() })?,
        };
        out.insert(field, at);
    }
    Ok(out)
}

/// The lines above the header that are said: each with anything in it of a row matched by hand, whose row may be the
/// wrong one; under names known for sure, only one that could be a result, not a title
fn above(
    text: &str,
    header: &Header,
    sep: Option<usize>,
    matched: bool,
    b: &mut Budget,
) -> Result<Vec<usize>, Stop> {
    let mut out = Vec::new();
    let mut row = Row::default();
    let mut at = TOP;
    while at.line < header.line && there(text, at) {
        let line = line_at(text, at);
        let empty = line.trim_matches(|c| " \t;,|".contains(c)).is_empty();
        if Some(at.line) != sep && !empty {
            let said = matched || {
                record(text, at, Some(header.delimiter), &mut row, b)?;
                b.cells(row.len())?;
                row.iter().filter(|c| !strip(c).is_empty()).count() >= MIN_COLS
            };
            if said {
                b.hold(size_of::<usize>())?;
                out.push(at.line + 1);
            }
        }
        at = next(text, at);
    }
    Ok(out)
}

/// Whether a line read inside another row's cell is a result of its own: a date, a test and a value
fn looks_like_a_result(
    line: &str,
    delimiter: char,
    columns: &Fields,
    row: &mut Row,
    b: &Budget,
) -> Result<bool, Stop> {
    let mut reader = Reader::new(line, delimiter);
    if row_of(&mut reader, row, b)? != Some(true) {
        return Ok(false);
    }
    let get = |f: &Field| columns.get(f).and_then(|&k| row.get(k)).map_or("", strip);
    Ok(REQUIRED.iter().all(|f| !get(f).is_empty()) && date_parts(get(&Field::Date)).is_some())
}

/// The rows under the header, from where the line after it starts, and the lines read inside a quote mark left open
fn rows_under(
    rel: &Rel,
    text: &str,
    header: &Header,
    start: At,
    columns: &Fields,
    b: &mut Budget,
) -> Result<(Rows, Vec<usize>), Stop> {
    // the lines, with the row that ends the file
    let rest = text.get(start.byte..);
    // all of it at once, or it doubles as the line feed is added
    let mut body = String::with_capacity(rest.map_or(0, str::len) + 1 + END.len());
    if let Some(rest) = rest {
        body.push_str(rest);
        body.push('\n');
    }
    body.push_str(END);
    b.hold(body.len())?;
    let lines = text.bytes().filter(|&c| c == b'\n').count() + 1;
    let (mut rows, mut inside) = (Rows::default(), Vec::new());
    let mut reader = Reader::new(&body, header.delimiter);
    let (mut row, mut other) = (Row::default(), Row::default());
    // what the row's own buffer has grown to, held while the rows are read
    let mut buffer = 0;
    // the line the row starts on, and a place in the text that follows it down
    let (mut first, mut at) = (header.end, start);
    loop {
        match reader.read(&mut row, most(b)) {
            Ok(false) => break,
            Ok(true) => {}
            Err(ReadError::Csv(e)) => {
                return Err(Refusal::BrokenRow {
                    rel: rel.clone(),
                    line: header.end.saturating_add(reader.line()),
                    words: e.said().to_owned(),
                }
                .into());
            }
            Err(ReadError::TooManyCells | ReadError::RowTooLong) => {
                return Err(Refusal::OverLimit.into());
            }
        }
        if row.room() > buffer {
            b.hold(row.room() - buffer)?;
            buffer = row.room();
        }
        // the line after this row
        let end = header.end.saturating_add(reader.line());
        let last = row.len() == 1 && row.get(0) == Some(END);
        let open = end > lines && !last;
        if end > lines && !open {
            break;
        }
        if open || end - first > 1 {
            // every line of an open quote, up to the end of the file; of line breaks in a cell, which are a note's, only
            // those that are results
            let until = if open { lines } else { end };
            while at.line <= first {
                at = next(text, at);
            }
            while at.line < until {
                let line = line_at(text, at);
                let said = if open {
                    !strip(line).is_empty()
                } else {
                    looks_like_a_result(line, header.delimiter, columns, &mut other, b)?
                };
                if said {
                    b.hold(size_of::<usize>())?;
                    inside.push(at.line + 1);
                }
                at = next(text, at);
            }
        }
        first = end;
        if row.is_empty() {
            continue;
        }
        b.cells(row.len())?;
        let ends = row.len() - 1;
        let read = &row;
        let cells = move || {
            read.iter().enumerate().map(move |(i, cell)| {
                if open && i == ends {
                    cell.strip_suffix(END)
                        .unwrap_or(cell)
                        .trim_end_matches('\n')
                } else {
                    cell
                }
            })
        };
        // a row of empty cells, as a sheet saved with all its rows has a million of, is no row: it says nothing
        if cells().all(|cell| strip(cell).is_empty()) {
            continue;
        }
        b.row()?;
        rows.push(end.min(lines), cells(), b)?;
    }
    b.release(body.len().saturating_add(buffer));
    Ok((rows, inside))
}

/// The table under the header. `columns`: those chosen for this file. `exact`: the choice was made for this file by
/// name, so no other column of it is read; else it is laid over the known names. What the table holds stays held in `b`;
/// a file that is refused holds nothing, but the cells a [`Refusal::NoColumn`] names.
pub fn table(
    rel: &Rel,
    text: &str,
    columns: Option<&ColumnMap>,
    exact: bool,
    at: Option<&HeaderRow>,
    b: &mut Budget,
) -> Result<Table, Stop> {
    let held = b.held();
    let out = read_table(rel, text, columns, exact, at, b);
    if !matches!(out, Ok(_) | Err(Stop::Refused(Refusal::NoColumn { .. }))) {
        b.give_back(held);
    }
    out
}

fn read_table(
    rel: &Rel,
    text: &str,
    columns: Option<&ColumnMap>,
    exact: bool,
    at: Option<&HeaderRow>,
    b: &mut Budget,
) -> Result<Table, Stop> {
    let sep = sep_line(text);
    let found = if let Some(matched) = at {
        let mut from = TOP;
        while from.line < matched.line && there(text, from) {
            from = next(text, from);
        }
        let mut row = Row::default();
        let (end, delimiter) = if there(text, from) {
            let (end, delimiter, _) = record(text, from, sep.map(|(_, d)| d), &mut row, b)?;
            (end, delimiter)
        } else {
            (from, ',')
        };
        let same = row.len() == matched.headers.len()
            && row
                .iter()
                .zip(matched.headers.iter())
                .all(|(cell, was)| lookup_header(cell) == *was);
        if !same {
            return Err(Refusal::OtherHeaderRow { rel: rel.clone() }.into());
        }
        let header = Header {
            line: matched.line,
            end: end.line,
            delimiter,
            columns: columns_of(row.iter()),
            cells: keep(&row, b)?,
            unnamed: false,
        };
        Some((header, end))
    } else {
        find(text, sep, false, b)?
    };
    let Some((header, start)) = found else {
        return Err(Refusal::Empty { rel: rel.clone() }.into());
    };
    b.cells(header.cells.len())?;
    let mut read = header.columns.clone();
    if let Some(map) = columns.filter(|map| !map.is_empty()) {
        let mapped = chosen(&header.cells, map)?;
        if exact {
            read = mapped;
        } else {
            read.extend(mapped);
        }
    }
    let missing: Vec<Field> = REQUIRED
        .into_iter()
        .filter(|f| !read.contains_key(f))
        .collect();
    if !missing.is_empty() {
        return Err(Refusal::NoColumn {
            rel: rel.clone(),
            missing,
            cells: header.cells,
            unnamed: header.unnamed,
        }
        .into());
    }
    let above = above(text, &header, sep.map(|(at, _)| at.line), at.is_some(), b)?;
    let (rows, inside) = rows_under(rel, text, &header, start, &read, b)?;
    Ok(Table {
        header,
        columns: read,
        above,
        inside,
        rows,
    })
}
