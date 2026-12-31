//! The whole read of an upload's spreadsheets, in 0.4.2's order (`csv_labs.parse`). Every line of a file with anything
//! in it becomes a result or is said.
//!
//! Files are read one after another, and a file's text and table are given back once its rows are read. What is kept
//! across files (the results, and what was said) is held in the budget as it grows. No loop is over columns times rows:
//! what is asked of the columns is gathered in one pass over the cells there are.

use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use indexmap::IndexMap;
use pycompat::re::{Flags, ReError, Regex};
use pycompat::text::{first, is_space, strip};

use super::commas::{Commas, Split, map_bytes};
use super::header::{self, Again, Fields, Named, Table, block, spreadsheets, table};
use super::text::read_text;
use super::warnings::{Kept, SHOW, Warnings};
use super::{detect, refusal};
use crate::Edition;
use crate::import::said::{SAID_COLUMNS, named, part, shown};
use crate::import::{
    Ask, Budget, ColumnMap, Columns, Data, Field, Files, Importer, Open, Question, Read, Refusal,
    Rel, Stop, Warning,
};
use crate::keys::names::even_header;
use crate::labs::build::{build, dedupe};
use crate::labs::dates::{DayMonth, Order, Reads, either_way, read_dates};
use crate::labs::number::{DecimalComma, grouped};
use crate::labs::row::{
    LabResult, RowIn, SkipWhy, cell_said, printed_numbers, quoted_decimal_commas, read_row,
    writes_decimal_commas,
};

pub const IMPORTER: Importer = Importer {
    name: "csv",
    label: "Lab results spreadsheet (CSV)",
    detect: detect::detect,
    parse,
    reads: Some(detect::reads),
    refusal: Some(refusal::refusal),
};

/// The source tag of a spreadsheet's points and lab days, and a result's subtitle where it has no panel or lab
const SOURCE: &str = "CSV";
const SUB: &str = "Imported spreadsheet";
/// The characters of a status's or a patient's cell that are looked at
const CELL_LOOKED_AT: usize = 200;
/// Of a cell, more than a warning quotes of it, so that joining two cells copies no more
const CELL_QUOTED: usize = 81;
/// What `dedupe` and `build`'s sort take for a row, beside each distinct text once
const WORK_BYTES: usize = 60;
/// What is taken for a column while the sentences about columns are made: its place in their lists
const COLUMN_BYTES: usize = 24;
/// And more for one that holds a status or whose a result is: its name, and the words first met in it
const SAID_COLUMN_BYTES: usize = 256;

/// Columns that say whether a result stands, which nothing here reads
const STATUS: [&str; 8] = [
    "status",
    "result status",
    "order status",
    "test status",
    "report status",
    "lab status",
    "observation status",
    "specimen status",
];
/// Columns that say whose a result is, which nothing here reads
const PATIENT: [&str; 27] = [
    "patient",
    "patient name",
    "patient full name",
    "patient first name",
    "patient last name",
    "first name",
    "last name",
    "surname",
    "given name",
    "family name",
    "full name",
    "patient id",
    "patient number",
    "patient mrn",
    "mrn",
    "medical record number",
    "dob",
    "date of birth",
    "birth date",
    "birthdate",
    "patient dob",
    "patient date of birth",
    "patient birth date",
    "member name",
    "member id",
    "subject",
    "subject id",
];

static NOT_A_RESULT: LazyLock<Result<Regex, ReError>> = LazyLock::new(|| {
    Regex::new(
        r"(?<!not )\b(?:cancell?ed|withdrawn|entered[ -]in[ -]error)\b",
        Flags {
            ignore_case: true,
            ..Flags::default()
        },
    )
});

fn s(n: usize) -> &'static str {
    if n == 1 { "" } else { "s" }
}

/// "5, 6 and 2 more" of line numbers, the first few
fn lines_said(lines: impl Iterator<Item = usize>, n: usize) -> String {
    let shown: Vec<String> = lines.take(SHOW).map(|line| line.to_string()).collect();
    let mut out = shown.join(", ");
    let more = n.saturating_sub(SHOW);
    if more > 0 {
        out.push_str(&format!(" and {more} more"));
    }
    out
}

/// What the files read so far have given
#[derive(Default)]
struct Gathered {
    /// The files not read, said before all else
    not_read: Vec<Warning>,
    warn: Warnings,
    results: Vec<LabResult>,
    dates: Vec<(Rel, Vec<Question>)>,
    took: Vec<Rel>,
}

impl Gathered {
    fn warnings(not_read: Vec<Warning>, warn: Warnings) -> Vec<Warning> {
        let mut out = not_read;
        out.extend(warn.list());
        out
    }

    /// Keeps a result, holding what it takes
    fn keep(&mut self, r: LabResult, b: &mut Budget) -> Result<(), Stop> {
        if self.results.len() == self.results.capacity() {
            // held before it is taken
            let more = self.results.capacity().max(4);
            b.hold(more.saturating_mul(size_of::<LabResult>()))?;
            self.results.reserve_exact(more);
        }
        b.hold(heap(&r))?;
        self.results.push(r);
        Ok(())
    }
}

/// What a result's texts take beside it
fn heap(r: &LabResult) -> usize {
    let texts = [
        &r.t,
        &r.test,
        &r.reported,
        &r.unit,
        &r.range,
        &r.flag,
        &r.kept,
        &r.panel,
        &r.lab,
        &r.loinc,
    ];
    let unread = r.unread.iter().map(|(_, said)| block(said.capacity()));
    texts
        .iter()
        .map(|t| block(t.capacity()))
        .chain(unread)
        .fold(
            r.unread
                .capacity()
                .saturating_mul(size_of::<(Kept, String)>()),
            usize::saturating_add,
        )
}

/// The columns chosen for a file, whether no other column of it is read, and the fields that count as chosen
fn chosen_for<'a>(columns: &'a Columns, rel: &Rel) -> (Option<&'a ColumnMap>, bool, Vec<Field>) {
    let (map, by_file) = match columns {
        Columns::Known => (None, false),
        Columns::All(map) => (Some(map), false),
        Columns::PerFile(files) => (files.get(rel), true),
    };
    let exact = by_file && map.is_some();
    // every column of a file matched by hand was chosen or left out there
    let chosen = match map {
        Some(map) if exact && !map.is_empty() => Field::ALL.to_vec(),
        Some(map) => map.iter().map(|&(field, _)| field).collect(),
        None => Vec::new(),
    };
    (map, exact, chosen)
}

/// Why one file wasn't read, or what stops the whole read
fn read_table(
    rel: &Rel,
    file: &dyn Open,
    a: &Ask,
    b: &mut Budget,
) -> Result<Result<(Table, Vec<Field>), Refusal>, Stop> {
    let most = b.limits().file_bytes;
    if file.size().map_err(|_| Stop::Unreadable)? > most {
        return Ok(Err(Refusal::TooLarge {
            rel: rel.clone(),
            most,
        }));
    }
    let (map, exact, chosen) = chosen_for(&a.columns, rel);
    let read = read_text(file, b).and_then(|text| {
        let found = table(rel, &text, map, exact, a.header_rows.get(rel), b);
        b.release(text.len());
        found
    });
    match read {
        Ok(found) => Ok(Ok((found, chosen))),
        Err(Stop::Refused(refusal)) if refusal != Refusal::OverLimit => Ok(Err(refusal)),
        Err(stop) => Err(stop),
    }
}

/// The upload's lab results. What the answer is made of stays held in `b` only while it is made.
pub fn parse(f: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let mut all = Gathered::default();
    let mut refused: Vec<(Rel, Refusal)> = Vec::new();
    for (rel, file) in spreadsheets(f) {
        b.next_file();
        let before = b.held();
        match read_table(rel, file, a, b)? {
            Err(refusal) => refused.push((rel.clone(), refusal)),
            Ok((found, chosen)) => {
                all.took.push(rel.clone());
                let table_bytes = b.held().saturating_sub(before);
                rows_of(rel, &found, &chosen, a, &mut all, b)?;
                b.release(usize::try_from(table_bytes).unwrap_or(usize::MAX));
            }
        }
    }
    if all.took.is_empty() {
        let mut each: Vec<Refusal> = refused.into_iter().map(|(_, refusal)| refusal).collect();
        let none = match each.len() {
            0 => Refusal::NoSpreadsheet,
            1 => each.pop().unwrap_or(Refusal::NoSpreadsheet),
            _ => Refusal::EveryFile(each),
        };
        return Err(none.into());
    }
    for (rel, refusal) in refused {
        // a sentence may quote a whole row of names: its room is held before it is made
        let most = refusal.said_most(a.edition);
        b.hold(most)?;
        let mut text = String::with_capacity(most);
        text.push_str("Not read: ");
        refusal.say(a.edition, &mut text);
        b.hold(text.len().saturating_sub(most))?;
        all.not_read.push(Warning::NotRead {
            text,
            file: rel,
            why: true,
        });
    }
    finish(all, a, b)
}

/// Holds what `dedupe` and `build`'s sort take while they work, something for each row and each distinct text once,
/// and the set the texts are told apart in, held before it grows: the bytes to give back
fn hold_work<'a>(
    rows: usize,
    texts: impl Iterator<Item = &'a str>,
    times: usize,
    b: &mut Budget,
) -> Result<usize, Stop> {
    let mut distinct: HashSet<&str> = HashSet::new();
    let mut set = 0;
    let mut bytes = 0_usize;
    for text in texts {
        if distinct.len() == distinct.capacity() && !distinct.contains(text) {
            let grown = map_bytes(distinct.capacity().saturating_add(2));
            b.hold(grown)?;
            b.release(set);
            set = grown;
        }
        if distinct.insert(text) {
            bytes = bytes.saturating_add(text.len());
        }
    }
    let work = rows
        .saturating_mul(WORK_BYTES)
        .saturating_add(bytes.saturating_mul(times));
    b.hold(work)?;
    Ok(set.saturating_add(work))
}

fn finish(mut all: Gathered, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let rows = all.results.len();
    let bytes = hold_work(rows, all.results.iter().map(|r| r.test.as_str()), 2, b)?;
    let (results, again) = dedupe(std::mem::take(&mut all.results));
    b.release(bytes);
    if again > 0 {
        all.warn.add(Warning::Plain(format!(
            "Left out {again} result{} that appeared twice (same test, date and value).",
            s(again)
        )));
    }
    let warnings = Gathered::warnings(all.not_read, all.warn);
    if results.is_empty() {
        let said = warnings
            .into_iter()
            .map(|w| match w {
                Warning::Plain(text) | Warning::Check(text) | Warning::NotRead { text, .. } => text,
            })
            .collect();
        return Err(Refusal::NoResults { said }.into());
    }
    let names = results
        .iter()
        .flat_map(|r| [r.test.as_str(), r.panel.as_str()]);
    let units = results
        .iter()
        .map(|r| block(r.unit.len()))
        .fold(0, usize::saturating_add);
    b.hold(units)?;
    let bytes = hold_work(results.len(), names, 1, b)?.saturating_add(units);
    b.release(bytes);
    let data = Data::Labs(build(results, SOURCE, SUB, &a.names, b)?);
    Ok(Read {
        data,
        warnings,
        dates: all.dates,
        took: all.took,
    })
}

/// A table being read
#[derive(Clone, Copy)]
struct Sheet<'t> {
    rel: &'t str,
    t: &'t Table,
    chosen: &'t [Field],
}

impl<'t> Sheet<'t> {
    fn cells(self, row: usize) -> impl Iterator<Item = &'t str> + Clone {
        (0..self.t.rows.cells(row)).filter_map(move |i| self.t.rows.cell(row, i))
    }

    fn line(self, row: usize) -> usize {
        self.t.rows.line(row).unwrap_or_default()
    }

    /// A row's text for a field, trimmed; "" where it has none
    fn get(self, row: usize, f: Field) -> &'t str {
        let column = self.t.columns.get(&f);
        column
            .and_then(|&k| self.t.rows.cell(row, k))
            .map_or("", strip)
    }

    fn row_in(self, row: usize) -> RowIn<'t> {
        let get = |f| self.get(row, f);
        RowIn {
            date: get(Field::Date),
            time: get(Field::Time),
            test: get(Field::Test),
            value: get(Field::Value),
            unit: get(Field::Unit),
            range: get(Field::Range),
            low: get(Field::Low),
            high: get(Field::High),
            flag: get(Field::Flag),
            panel: get(Field::Panel),
            lab: get(Field::Lab),
            loinc: get(Field::Loinc),
        }
    }

    /// A column as a sentence says it. A parse's warnings name it as the server does, on the phone too.
    fn name(self, k: usize) -> String {
        let cell = self.t.header.cells.get(k..=k).unwrap_or_default();
        format!(
            "“{}” (column {})",
            named(cell, Edition::Server),
            k.saturating_add(1)
        )
    }

    fn names(self, columns: &[usize]) -> String {
        let said: Vec<String> = columns
            .iter()
            .take(SAID_COLUMNS)
            .map(|&k| self.name(k))
            .collect();
        said.join(", ")
    }

    /// Which of the header's columns hold anything in the rows given
    fn filled(self, rows: impl Iterator<Item = usize>) -> Vec<bool> {
        let mut out = vec![false; self.t.header.cells.len()];
        for row in rows {
            for (seen, cell) in out.iter_mut().zip(self.cells(row)) {
                *seen = *seen || !strip(cell).is_empty();
            }
        }
        out
    }

    /// Which columns are read
    fn read_columns(self) -> Vec<bool> {
        let mut out = vec![false; self.t.header.cells.len()];
        for &k in self.t.columns.values() {
            if let Some(read) = out.get_mut(k) {
                *read = true;
            }
        }
        out
    }
}

/// Says where more than one column's name is a field's, and gives the columns left out
fn left_columns(
    sheet: Sheet,
    rows: impl Iterator<Item = usize>,
    warn: &mut Warnings,
) -> Vec<usize> {
    let columns: &Fields = &sheet.t.columns;
    let filled = sheet.filled(rows);
    let read = sheet.read_columns();
    let mut others: IndexMap<Field, Vec<usize>> = IndexMap::new();
    for (k, ((name, filled), read)) in sheet
        .t
        .header
        .cells
        .iter()
        .zip(filled)
        .zip(read)
        .enumerate()
    {
        if !filled || read {
            continue;
        }
        if let Some(f) = header::field(name)
            && !sheet.chosen.contains(&f)
        {
            others.entry(f).or_default().push(k);
        }
    }
    let mut left = Vec::new();
    for (f, ks) in others {
        let Some(&k) = columns.get(&f) else { continue };
        let more = ks.len().saturating_sub(SAID_COLUMNS);
        let more = if more > 0 {
            format!(", and {more} more")
        } else {
            String::new()
        };
        let were = if ks.len() > 1 { "were" } else { "was" };
        warn.add(Warning::Check(format!(
            "{}: more than one column could be {}: {} was read, and {}{more} {were} left out. If that's the wrong one, \
             take it out of the file and upload it again.",
            sheet.rel,
            part(f),
            sheet.name(k),
            sheet.names(&ks),
        )));
        left.extend(ks);
    }
    left
}

/// What a comma is in the file: in one of commas from its quoted values, else from all its numbers
fn decimal_comma(sheet: Sheet, end: usize, again: &[Again], a: &Ask) -> DecimalComma {
    if sheet.t.header.delimiter == ',' {
        // every row's, those that name the columns again among them
        let value = sheet.t.columns.get(&Field::Value);
        let values = value
            .into_iter()
            .flat_map(|&k| (0..end).filter_map(move |row| sheet.t.rows.cell(row, k)));
        return quoted_decimal_commas(values);
    }
    let rows = (0..end)
        .zip(again)
        .filter(|&(_, &named)| named == Again::No)
        .map(|(row, _)| sheet.row_in(row));
    writes_decimal_commas(rows, &a.names)
}

/// The columns that hold a result's status or whose it is, with anything in them on the rows read, which aren't read:
/// each with its name as compared
fn unread_columns(sheet: Sheet, rows: &[usize]) -> Vec<(usize, String)> {
    let test = sheet.chosen.contains(&Field::Test);
    let is =
        |name: &str| STATUS.contains(&name) || PATIENT.contains(&name) || test && name == "name";
    let filled = sheet.filled(rows.iter().copied());
    let read = sheet.read_columns();
    sheet
        .t
        .header
        .cells
        .iter()
        .zip(filled)
        .zip(read)
        .enumerate()
        .filter(|&(_, ((_, filled), read))| filled && !read)
        .filter_map(|(k, ((cell, _), _))| {
            // of the two ways a name is compared, the one without its notes wins
            let name = [header::bare_header(cell), header::norm(cell)];
            name.into_iter().find(|n| is(n)).map(|n| (k, n))
        })
        .collect()
}

/// The words of a patient's cell, in any order
fn words(cell: &str) -> String {
    let evened = even_header(first(cell, CELL_LOOKED_AT));
    let mut words: Vec<&str> = evened.split(is_space).filter(|w| !w.is_empty()).collect();
    words.sort_unstable();
    words.join(" ")
}

fn marked(cell: &str) -> Result<bool, Stop> {
    let over = |_| Stop::from(Refusal::OverLimit);
    let pattern = NOT_A_RESULT.as_ref().map_err(|&e| over(e))?;
    let found = pattern.search(first(cell, CELL_LOOKED_AT)).map_err(over)?;
    Ok(found.is_some())
}

/// What the review says of the columns [`unread_columns`] found
fn unread_said(
    sheet: Sheet,
    found: &[(usize, String)],
    rows: &[usize],
) -> Result<Option<String>, Stop> {
    if found.is_empty() {
        return Ok(None);
    }
    let columns: Vec<usize> = found.iter().take(SAID_COLUMNS).map(|&(k, _)| k).collect();
    let were = if columns.len() > 1 { "weren" } else { "wasn" };
    let mut out = format!(
        "{}: the column{} {} {were}'t read.",
        sheet.rel,
        s(columns.len()),
        sheet.names(&columns),
    );
    let status: HashMap<usize, bool> = found
        .iter()
        .map(|(k, name)| (*k, STATUS.contains(&name.as_str())))
        .collect();
    // a patient's columns: the first words met, and whether others differ
    let mut patients: HashMap<usize, (String, bool)> = HashMap::new();
    let mut cancelled = Vec::new();
    let mut n = 0;
    for &row in rows {
        let mut is_marked = false;
        for (k, cell) in sheet.cells(row).enumerate() {
            match status.get(&k) {
                Some(true) => is_marked = is_marked || marked(cell)?,
                Some(false) if !strip(cell).is_empty() => match patients.get_mut(&k) {
                    Some((was, differs)) => *differs = *differs || *was != words(cell),
                    None => {
                        patients.insert(k, (words(cell), false));
                    }
                },
                _ => {}
            }
        }
        if is_marked {
            n += 1;
            if cancelled.len() < SHOW {
                cancelled.push(sheet.line(row));
            }
        }
    }
    if n > 0 {
        let are = if n > 1 { "s are" } else { " is" };
        let read = if n > 1 {
            "were read as results"
        } else {
            "was read as a result"
        };
        out.push_str(&format!(
            " {n} row{are} marked cancelled, withdrawn or entered in error there, and {read} all the same (line{} {}).",
            s(n),
            lines_said(cancelled.into_iter(), n),
        ));
    }
    let differing = found
        .iter()
        .find(|(k, _)| patients.get(k).is_some_and(|&(_, differs)| differs));
    if let Some(&(k, _)) = differing {
        let name = if columns.len() > 1 {
            sheet.name(k)
        } else {
            "It".to_owned()
        };
        out.push_str(&format!(
            " {name} has more than one value, so check that all of these results are one person's."
        ));
    }
    Ok(Some(out))
}

/// One line naming the other columns with anything in them on the rows read that nothing read (`said`: those named in
/// a line of their own already). Not of a file whose columns were all matched by hand.
fn others_said(sheet: Sheet, rows: &[usize], said: &HashSet<usize>) -> Option<String> {
    if Field::ALL.iter().all(|f| sheet.chosen.contains(f)) {
        return None;
    }
    let filled = sheet.filled(rows.iter().copied());
    let read = sheet.read_columns();
    let cells = &sheet.t.header.cells;
    let columns: Vec<usize> = cells
        .iter()
        .zip(filled)
        .zip(read)
        .enumerate()
        .filter(|&(k, ((name, filled), read))| {
            filled
                && !read
                && !said.contains(&k)
                && header::field(name).is_none_or(|f| !sheet.chosen.contains(&f))
        })
        .map(|(k, _)| k)
        .collect();
    if columns.is_empty() {
        return None;
    }
    let many = columns.len() > 1;
    let names: Vec<String> = columns
        .iter()
        .take(SAID_COLUMNS)
        .map(|&k| {
            if cells.get(k).is_some_and(|cell| !shown(cell).is_empty()) {
                sheet.name(k)
            } else {
                let one = if many { "one " } else { "" };
                format!("{one}with no name (column {})", k.saturating_add(1))
            }
        })
        .collect();
    let more = columns.len().saturating_sub(SAID_COLUMNS);
    let more = if more > 0 {
        format!(", and {more} more,")
    } else {
        String::new()
    };
    let s = if many { "s" } else { "" };
    let were = if many { "weren" } else { "wasn" };
    Some(format!(
        "{}: the column{s} {}{more} {were}'t read.",
        sheet.rel,
        names.join(", ")
    ))
}

/// Says how the file's dates were read where nothing settled it, and gives their order
fn dates_of(
    rel: &Rel,
    sheet: Sheet,
    end: usize,
    a: &Ask,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<Order, Stop> {
    let bytes = end.saturating_mul(size_of::<[&str; 1]>());
    b.hold(bytes)?;
    let dates: Vec<[&str; 1]> = (0..end).map(|row| [sheet.get(row, Field::Date)]).collect();
    let read = read_dates(&dates, a.dates.get(rel), a.prefer);
    b.release(bytes);
    if !read.questions.is_empty() {
        all.dates.push((rel.clone(), read.questions));
    }
    for sep in read.guessed {
        let how = match read.order.get(&sep) {
            Some(Reads::As(how)) => *how,
            _ => DayMonth::MonthFirst,
        };
        all.warn.add(Warning::Check(either_way(rel, sep, how)));
    }
    if read.order.values().any(|&v| v == Reads::Unclear) {
        all.warn.add(Warning::Plain(format!(
            "{rel}: the file mixes day-first and month-first dates, so dates where both parts are 12 or under were \
             skipped."
        )));
    }
    Ok(read.order)
}

/// Every row of one table, as a result or said
fn rows_of(
    rel: &Rel,
    t: &Table,
    chosen: &[Field],
    a: &Ask,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<(), Stop> {
    let sheet = Sheet { rel, t, chosen };
    // what is kept of each row while the file is read: what it is, and its place in two lists at most
    let working = t
        .rows
        .len()
        .saturating_mul(size_of::<Again>() + 2 * size_of::<usize>());
    b.hold(working)?;
    let names = Named::new(&t.header.cells, &t.columns);
    let again: Vec<Again> = (0..t.rows.len())
        .map(|row| names.again(sheet.cells(row)))
        .collect();
    let mut end = t.rows.len();
    let mut inside_before = usize::MAX;
    if let Some(moved) = again.iter().position(|&a| a == Again::Moved) {
        // a second table: its results would be read from the wrong columns
        let at = sheet.line(moved);
        let n = end.saturating_sub(moved.saturating_add(1));
        all.warn.add(Warning::Plain(format!(
            "{rel}: line {at} names the columns again in another order, so it and the {n} row{} after it weren't \
             read. Upload them as a file of their own.",
            s(n)
        )));
        (end, inside_before) = (moved, at);
    }
    if !t.above.is_empty() {
        let n = t.above.len();
        let were = if n == 1 { "wasn" } else { "weren" };
        all.warn.add(Warning::Plain(format!(
            "{rel}: {n} line{} above the column names {were}'t read (line{} {}).",
            s(n),
            s(n),
            lines_said(t.above.iter().copied(), n)
        )));
    }
    for line in t.inside.iter().filter(|&&line| line < inside_before) {
        all.warn.row(
            "inside a quote mark (\") left open on an earlier line",
            format!("{rel} line {line}"),
        );
    }
    let results = || {
        (0..end)
            .zip(&again)
            .filter(|&(_, &named)| named == Again::No)
            .map(|(row, _)| row)
    };
    // what is kept of each column from here: whether it's filled or read, and its place in the lists of those left out,
    // which grow by doubling
    let width = t.header.cells.len();
    let mut columns_bytes = width.saturating_mul(COLUMN_BYTES + 4 * size_of::<usize>());
    b.hold(columns_bytes)?;
    let twice = left_columns(sheet, results(), &mut all.warn);
    let comma_is = decimal_comma(sheet, end, &again, a);
    let order = dates_of(rel, sheet, end, a, all, b)?;
    let bounds = t.columns.contains_key(&Field::Low) || t.columns.contains_key(&Field::High);
    let places: Vec<usize> = results().collect();
    let commas = if t.header.delimiter == ',' {
        Some(Commas::new(t, &places, b)?)
    } else {
        None
    };
    drop(places);
    let widest = (0..end).map(|row| t.rows.cells(row)).max().unwrap_or(0);
    let cells_bytes = widest.saturating_mul(size_of::<&str>());
    b.hold(cells_bytes)?;
    let mut cells: Vec<&str> = Vec::with_capacity(widest);
    let value_at = t.columns.get(&Field::Value).copied().unwrap_or_default();
    // the rows read as results, for what's said of the columns that aren't
    let mut read = Vec::new();
    // a number left unread as its comma can be either
    let mut unsure = false;
    for (row, &named) in (0..end).zip(&again) {
        let at = || format!("{rel} line {}", sheet.line(row));
        if named != Again::No {
            all.warn.row("repeating the column names", at());
            continue;
        }
        let comma = commas.as_ref().and_then(|commas| {
            cells.clear();
            cells.extend(sheet.cells(row));
            commas.read(&cells)
        });
        // the value and the cell after it, as the file has them
        let printed = || {
            let two: Vec<&str> = (value_at..value_at.saturating_add(2))
                .filter_map(|i| t.rows.cell(row, i))
                .map(|cell| first(cell, CELL_QUOTED))
                .collect();
            format!("{} ({})", at(), cell_said(&two.join(",")))
        };
        if comma == Some(Split::Sure) {
            all.warn.row(
                "with a comma in the value and no quote marks around it (\"4,1\")",
                printed(),
            );
            continue;
        }
        let r = match read_row(&sheet.row_in(row), comma_is, &order, bounds, &a.names) {
            Ok(r) => r,
            Err(skipped) => {
                let why = match skipped.why {
                    SkipWhy::NoTest => "with no test name",
                    SkipWhy::NoDate => "with no date",
                    SkipWhy::DateUnread => "with a date that couldn't be read",
                    SkipWhy::NoValue => "with no value",
                };
                all.warn.row(why, format!("{}{}", at(), skipped.note));
                continue;
            }
        };
        if comma.is_some() {
            all.warn.kept(Kept::Comma, printed());
        }
        let mut value_unread = false;
        for (kept, said) in &r.unread {
            // kept, and said
            all.warn
                .kept(*kept, format!("{} ({})", at(), cell_said(said)));
            value_unread |= *kept == Kept::Value;
            unsure = unsure
                || comma_is == DecimalComma::Unknown
                    && printed_numbers(&[said], said, &r.unit, &r.test, &a.names)
                        .iter()
                        .any(|n| n.contains(',') && grouped(n));
        }
        if r.x.is_none() && !value_unread {
            let said = format!("{} ({})", at(), cell_said(&r.reported));
            all.warn.kept(Kept::Text, said);
        }
        all.keep(r, b)?;
        read.push(row);
    }
    let unread = unread_columns(sheet, &read);
    let more = unread.len().saturating_mul(SAID_COLUMN_BYTES);
    b.hold(more)?;
    columns_bytes = columns_bytes.saturating_add(more);
    if let Some(left) = unread_said(sheet, &unread, &read)? {
        all.warn.add(Warning::Check(left));
    }
    let said: HashSet<usize> = unread.iter().map(|&(k, _)| k).chain(twice).collect();
    if let Some(left) = others_said(sheet, &read, &said) {
        all.warn.add(Warning::Plain(left));
    }
    if unsure {
        all.warn.add(Warning::Check(format!(
            "{rel}: the file's other numbers don't settle whether the comma in a number like \"1,250\" groups \
             thousands or is a decimal comma, so they weren't read. A value like that is kept as text, not charted."
        )));
    }
    if let Some(commas) = commas {
        commas.release(b);
    }
    b.release(
        working
            .saturating_add(cells_bytes)
            .saturating_add(columns_bytes),
    );
    Ok(())
}
