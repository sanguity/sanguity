//! Columns matched by hand, and remembered layouts, as 0.4.2 offers, checks and matches them: what it reads of each
//! spreadsheet is what recognising one reads, its first 16 KB.

use std::collections::{BTreeMap, HashMap};
use std::fmt;
use std::sync::{Arc, LazyLock};

use pycompat::csv::{ReadError, Reader, Row};
use pycompat::difflib::close_matches;
use pycompat::json::Value;
use pycompat::text::{first, strip};

use super::detect::{kept, only_spreadsheets};
use super::header::{self, Header, MAX_HEADER, MIN_COLS, REQUIRED, SPELLINGS, spreadsheets};
use super::text::head_text;
use crate::Edition;
use crate::import::said::{MAX_LAYOUTS, describe, shown};
use crate::import::{
    Budget, Column, ColumnMap, Field, Files, HeaderRow, Open, Refusal, Rel, SavedLayout, Stop,
};

/// The most columns a row of column names is offered with
pub(crate) const MAX_COLS: usize = 500;
/// Characters of a column's name as shown, of a sample's cell, and the sample rows of one header row
pub(crate) const HEADER_CHARS: usize = 80;
pub(crate) const CELL_CHARS: usize = 60;
pub(crate) const SAMPLE_ROWS: usize = 5;
/// How alike a name and a spelling have to be for a guess, and how many spellings are tried
const FUZZ: f64 = 0.85;
const CLOSE: usize = 3;
/// The most digits Python reads as a number
const MAX_DIGITS: usize = 4300;

/// The spellings alone, in the table's order
static SPELLED: LazyLock<Vec<&str>> = LazyLock::new(|| SPELLINGS.iter().map(|&(s, _)| s).collect());

/// The column guessed to hold a field
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Guess {
    pub column: usize,
    pub field: Field,
    /// By a spelling close to a known one, not a known one
    pub guessed: bool,
}

/// One header row found, for its columns to be matched: files with the same row share it, under the first one's path
#[derive(Clone, PartialEq, Eq)]
pub struct Sniffed {
    /// Each file with this row, and the row's line in it, from 0, in the order found
    pub files: Vec<(Rel, usize)>,
    /// The column names as shown, and as a layout keeps them
    pub headers: Vec<String>,
    pub lookup_headers: Vec<String>,
    pub samples: Vec<Vec<String>>,
    /// In the order guessed
    pub guesses: Vec<Guess>,
}

/// Counts alone: the names and the rows are the file's
impl fmt::Debug for Sniffed {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Sniffed")
            .field("files", &self.files.len())
            .field("headers", &self.headers.len())
            .field("samples", &self.samples.len())
            .field("guesses", &self.guesses.len())
            .finish()
    }
}

/// Why matched columns can't be kept
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ColumnsError {
    words: String,
}

impl ColumnsError {
    pub fn said(&self) -> &str {
        &self.words
    }
}

/// What the texts of a row take to hold
fn held(texts: &[String]) -> usize {
    texts
        .iter()
        .map(|t| t.len().saturating_add(size_of::<String>()))
        .fold(0, usize::saturating_add)
}

/// The first rows under the header with anything to be seen under its names; `None` where one can't be read
fn samples(text: &str, header: &Header, b: &mut Budget) -> Result<Option<Vec<Vec<String>>>, Stop> {
    let body = text
        .splitn(header.end.saturating_add(1), '\n')
        .nth(header.end)
        .unwrap_or_default();
    let columns = header.cells.len();
    let most = usize::try_from(b.limits().cells).unwrap_or(usize::MAX);
    let mut reader = Reader::new(body, header.delimiter);
    let mut row = Row::default();
    let mut out = Vec::new();
    while out.len() < SAMPLE_ROWS {
        match reader.read(&mut row, most) {
            Ok(false) => break,
            Ok(true) => {}
            Err(ReadError::Csv(_)) => return Ok(None),
            Err(ReadError::TooManyCells | ReadError::RowTooLong) => {
                return Err(Refusal::OverLimit.into());
            }
        }
        if row.is_empty() {
            continue;
        }
        b.cells(row.len())?;
        // as for the table, a row of empty cells is none
        if row.iter().all(|cell| strip(cell).is_empty()) {
            continue;
        }
        b.row()?;
        // the cells there are, filled out to the names only where the row is kept
        let mut cleaned: Vec<String> = row
            .iter()
            .take(columns)
            .map(|c| first(&shown(c), CELL_CHARS).to_owned())
            .collect();
        if cleaned.iter().all(String::is_empty) {
            continue;
        }
        cleaned.resize(columns, String::new());
        b.hold(held(&cleaned))?;
        out.push(cleaned);
    }
    Ok(Some(out))
}

/// A header row, and the first rows under it
type Offered = (Header, Vec<Vec<String>>);

/// A file's header row and first rows; `None` where its columns can't be matched
fn offered(file: &dyn Open, edition: Edition, b: &mut Budget) -> Result<Option<Offered>, Stop> {
    let text = match head_text(file, b) {
        Err(Stop::Unreadable) if edition == Edition::Server => return Ok(None),
        Err(Stop::Refused(Refusal::NotText { .. })) => return Ok(None),
        other => other?,
    };
    let Some(header) = header::header(&text, b)? else {
        return Ok(None);
    };
    // unnamed: its first result would be taken for the column names, and lost
    let fits = !header.unnamed && (MIN_COLS..=MAX_COLS).contains(&header.cells.len());
    let found = if fits {
        samples(&text, &header, b)?.filter(|s| !s.is_empty())
    } else {
        None
    };
    if found.is_none() {
        header::release(&header, b);
    }
    Ok(found.map(|samples| (header, samples)))
}

/// The fields of the spellings closest to a name. Every spelling looked at is a step.
fn closest(name: &str, b: &mut Budget) -> Result<Vec<Field>, Stop> {
    b.cells(SPELLED.len())?;
    Ok(close_matches(name, &SPELLED, CLOSE, FUZZ)
        .into_iter()
        .filter_map(|at| SPELLINGS.get(at).map(|&(_, field)| field))
        .collect())
}

/// A column for each field: those a known spelling names, then those a close one does, each column and field once
fn guesses(cells: &[String], b: &mut Budget) -> Result<Vec<Guess>, Stop> {
    let mut out: Vec<Guess> = Vec::new();
    for (column, cell) in cells.iter().enumerate() {
        if let Some(field) = header::field(cell)
            && !out.iter().any(|g| g.field == field)
        {
            out.push(Guess {
                column,
                field,
                guessed: false,
            });
        }
    }
    for (column, cell) in cells.iter().enumerate() {
        // at most one guess a field, so these are short
        if out.iter().any(|g| g.column == column) || cell.chars().nth(MAX_HEADER).is_some() {
            continue;
        }
        let name = header::norm(cell);
        if name.is_empty() {
            continue;
        }
        let mut hits = closest(&name, b)?;
        if hits.is_empty() {
            let bare = header::bare_header(cell);
            if !bare.is_empty() {
                hits = closest(&bare, b)?;
            }
        }
        let free = hits
            .into_iter()
            .find(|&f| !out.iter().any(|g| g.field == f));
        if let Some(field) = free {
            out.push(Guess {
                column,
                field,
                guessed: true,
            });
        }
    }
    Ok(out)
}

/// The header rows of an upload of unrecognised spreadsheets, by their first file's path; `None` where columns can't be
/// matched. What they hold stays held in `b`.
pub fn sniff(
    f: &Files,
    edition: Edition,
    b: &mut Budget,
) -> Result<Option<Vec<(Rel, Sniffed)>>, Stop> {
    if !only_spreadsheets(f) {
        return Ok(None);
    }
    let mut out: Vec<(Rel, Sniffed)> = Vec::new();
    // where each header row's entry is in `out`
    let mut by_row: HashMap<Vec<String>, usize> = HashMap::new();
    for (rel, file) in spreadsheets(f).into_iter().filter(|(rel, _)| kept(rel)) {
        b.next_file();
        let Some((header, rows)) = offered(file, edition, b)? else {
            return Ok(None);
        };
        let full = header::lookup_headers(&header.cells);
        let place = (rel.clone(), header.line);
        b.hold(rel.len().saturating_add(size_of::<(Rel, usize)>()))?;
        if let Some((_, one)) = by_row.get(&full).and_then(|&at| out.get_mut(at)) {
            // matched once, with the first of them
            one.files.push(place);
            let room = SAMPLE_ROWS.saturating_sub(one.samples.len());
            for dropped in rows.iter().skip(room) {
                b.release(held(dropped));
            }
            one.samples.extend(rows.into_iter().take(room));
        } else {
            let headers: Vec<String> = full
                .iter()
                .map(|name| first(name, HEADER_CHARS).to_owned())
                .collect();
            // the names are kept twice over: in the entry, and to find it by
            b.hold(held(&full).saturating_mul(2).saturating_add(held(&headers)))?;
            let entry = Sniffed {
                files: vec![place],
                headers,
                lookup_headers: full.clone(),
                samples: rows,
                guesses: guesses(&header.cells, b)?,
            };
            by_row.insert(full, out.len());
            out.push((rel.clone(), entry));
        }
        header::release(&header, b);
    }
    Ok((!out.is_empty()).then_some(out))
}

/// Each file's header row, as parse takes it
pub fn header_rows(s: &[(Rel, Sniffed)]) -> BTreeMap<Rel, HeaderRow> {
    s.iter()
        .flat_map(|(_, entry)| {
            let headers: Arc<[String]> = entry.lookup_headers.as_slice().into();
            entry.files.iter().map(move |(rel, line)| {
                let row = HeaderRow {
                    line: *line,
                    headers: Arc::clone(&headers),
                };
                (rel.clone(), row)
            })
        })
        .collect()
}

/// More different header rows than are matched at once; public for its test
#[doc(hidden)]
pub fn too_many(s: &[(Rel, Sniffed)]) -> bool {
    s.len() > MAX_LAYOUTS
}

fn wrong(words: impl Into<String>) -> ColumnsError {
    ColumnsError {
        words: words.into(),
    }
}

/// The place a key names among `columns`, from its digits
fn place(key: &str, columns: usize) -> Result<usize, ColumnsError> {
    let none = || wrong("it matches a column the file doesn't have");
    if key.is_empty() || !key.bytes().all(|c| c.is_ascii_digit()) {
        return Err(none());
    }
    if key.len() > MAX_DIGITS {
        // Python's own words: 0.4.2 passes them on
        return Err(wrong(format!(
            "Exceeds the limit ({MAX_DIGITS} digits) for integer string conversion: value has {} digits; use \
             sys.set_int_max_str_digits() to increase the limit",
            key.len()
        )));
    }
    key.parse().ok().filter(|&at| at < columns).ok_or_else(none)
}

/// The columns matched in a header row, checked: each field's, in the columns' order
pub fn check_columns(headers: &Value, columns: &Value) -> Result<ColumnMap, ColumnsError> {
    let headers = match headers {
        Value::Array(headers) if !headers.is_empty() => headers,
        _ => return Err(wrong("it has no columns")),
    };
    if headers.len() > MAX_COLS {
        return Err(wrong(format!("it has more than {MAX_COLS} columns")));
    }
    let name = |h: &Value| matches!(h, Value::Str(s) if s.chars().nth(MAX_HEADER).is_none());
    if !headers.iter().all(name) {
        return Err(wrong(format!(
            "a column's name isn't text of at most {MAX_HEADER} characters"
        )));
    }
    let mut out: BTreeMap<usize, Field> = BTreeMap::new();
    if let Value::Object(columns) = columns {
        for (key, field) in columns {
            let at = place(key, headers.len())?;
            let field = match field {
                Value::Str(name) => Field::ALL.into_iter().find(|f| f.name() == name),
                _ => None,
            };
            let field = field
                .ok_or_else(|| wrong("it matches a column to something Sanguity doesn't read"))?;
            out.insert(at, field);
        }
    }
    let matched = |f: &Field| out.values().filter(|&g| g == f).count();
    if Field::ALL.iter().any(|f| matched(f) > 1) {
        return Err(wrong("it matches two columns to one field"));
    }
    let missing: Vec<&str> = REQUIRED
        .iter()
        .filter(|f| matched(f) == 0)
        .map(|&f| describe(f))
        .collect();
    if let Some((last, rest)) = missing.split_last() {
        let said = if rest.is_empty() {
            (*last).to_owned()
        } else {
            format!("{} and {last}", rest.join(", "))
        };
        return Err(wrong(format!("it doesn't match a column to {said}")));
    }
    Ok(out
        .into_iter()
        .map(|(at, field)| (field, Column::At(at)))
        .collect())
}

/// The remembered layout's id for each entry whose header row is exactly its own; of two with one row, the later.
/// [`match_layouts`] is what a caller asks: this has no limit on the header rows. Public for its test.
#[doc(hidden)]
pub fn match_saved(s: &[(Rel, Sniffed)], saved: &[SavedLayout]) -> BTreeMap<Rel, i64> {
    let by_row: HashMap<&[String], &SavedLayout> = saved
        .iter()
        .map(|layout| (layout.headers.as_slice(), layout))
        .collect();
    s.iter()
        .filter_map(|(rel, entry)| {
            let layout = by_row.get(entry.lookup_headers.as_slice())?;
            header::same_headers(&layout.headers, &entry.lookup_headers)
                .then(|| (rel.clone(), layout.id))
        })
        .collect()
}

/// [`match_saved`], refused for an upload with more header rows than are matched by hand at once ([`too_many`]) unless
/// every one is remembered, as `importers.read` of 0.4.2 has it
pub fn match_layouts(
    s: &[(Rel, Sniffed)],
    saved: &[SavedLayout],
) -> Result<BTreeMap<Rel, i64>, Refusal> {
    let matched = match_saved(s, saved);
    if matched.len() != s.len() && too_many(s) {
        return Err(Refusal::TooManyLayouts { n: s.len() });
    }
    Ok(matched)
}
