//! One report's pages read as results: the header above the table, then the table's lines (0.4.2's `_read_report`).
//!
//! Every line of a table is a result, a panel's name, a line that is said not to have been read, or one the layout
//! passes over.

use std::borrow::Cow;
use std::sync::{Arc, LazyLock};

use pycompat::date::Date;
use pycompat::re::{Match, Regex};
use pycompat::text::{is_space, is_word, lower, strip, upper};

use super::layout::{
    ANY_CASE, Layout, PLAIN, Pattern, Row, all, at_start, cells, pattern, search, whole,
};
use crate::import::{Budget, Stop};
use crate::labs::names::LabNames;
use crate::labs::row::block;

/// Lines not read that are quoted
pub(in crate::import) const QUOTED: usize = 5;
/// A line over one not read that is longer than this is no part of its name
const NAME_BEGUN: usize = 60;

/// What a report's header says of itself. Each text is shared by all that the header is said of, however long it is.
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Own {
    pub provider: Arc<str>,
    pub specimen: Arc<str>,
    pub reported: Arc<str>,
    pub status: Arc<str>,
}

/// One result, as printed, with when it was collected, its panel and its report's header
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Found {
    pub name: String,
    pub value: String,
    pub flag: String,
    pub unit: String,
    pub range: String,
    pub t: String,
    pub panel: String,
    pub own: Own,
}

/// What one file's pages gave
#[derive(Default)]
pub struct Report {
    pub results: Vec<Found>,
    /// The first ordering provider and specimen number the file gives
    pub provider: Arc<str>,
    pub specimen: Arc<str>,
    /// The lines of the table not read: how many, and the first few with their page and line
    pub unmatched: usize,
    pub quoted: Vec<(usize, usize, String)>,
    /// Results before any collection date
    pub undated: usize,
    pub unreadable: Vec<usize>,
    /// Pages with no table, and whether each may hold results
    pub untabled: Vec<(usize, bool)>,
}

const STATUSES: [(&str, &str); 5] = [
    ("final", "Final"),
    ("preliminary", "Preliminary"),
    ("partial", "Partial"),
    ("corrected", "Corrected"),
    ("amended", "Amended"),
];

/// A report's status on a line of its own among the results
static STATUS: Pattern =
    LazyLock::new(|| Regex::new(r"(?:Report )?Status:\s*(\w+)|(\w+) Report", ANY_CASE));

/// Where a header says the report's own status: after "status", or as all a cell (they are parted by "|") says before
/// a comma, a dash or its end
static SAYS_STATUS: Pattern = LazyLock::new(|| {
    let is = "(?:final|preliminary|partial|corrected|amended)";
    let report = "(?:lab(?:oratory)? )?report";
    let dated = r"(?: issued| dated?)?:?(?: (?:#|no\.? )?\d{1,4}(?:[/.-]\d{1,4}){0,2}(?:,? \d\d?:\d\d(?::\d\d)?)?(?: ?[AP]M)?(?: ?[ECMP][SD]T)?)?";
    let after = format!(r"(?:\breport |(?:^|\|)[*\-: ]*)status[ :|-]*({is}(?:[ ,/&(-]+{is})*)\b");
    let alone = format!(
        r"(?:this is an? )?({is}(?:(?: {report})?[ ,/&-]+{is})*)(?: (?:{report}|results?|copy){dated})?"
    );
    let been = format!(r"(?:this )?{report}(?: is| has been)?:? ({is}){dated}");
    Regex::new(
        &format!(r"{after}|(?:^|\|)[*\-: ]*(?:{alone}|{been})[* ]*(?=$|[|(,;:.-])"),
        ANY_CASE,
    )
});

/// Corrected or amended says the report changed
fn changed(status: &str) -> bool {
    matches!(status, "Corrected" | "Amended")
}

/// The status a line of a report's header gives the report: the first it gives, but corrected or amended before all
pub fn status(line: &str) -> Result<Option<&'static str>, Stop> {
    let line = cells(line).join("|");
    let (mut first, mut moved) = (None, None);
    for found in all(&SAYS_STATUS, &line)? {
        for group in 1..=found.groups() {
            let said = found.group(group).unwrap_or_default();
            for word in said.split(|c: char| !is_word(c)) {
                let word = lower(word);
                let Some(&(_, said)) = STATUSES.iter().find(|(w, _)| *w == word) else {
                    continue;
                };
                first = first.or(Some(said));
                if changed(said) {
                    moved = moved.or(Some(said));
                }
            }
        }
    }
    Ok(moved.or(first))
}

const ZONES: [(&str, &str); 8] = [
    ("EST", "-05:00"),
    ("EDT", "-04:00"),
    ("CST", "-06:00"),
    ("CDT", "-05:00"),
    ("MST", "-07:00"),
    ("MDT", "-06:00"),
    ("PST", "-08:00"),
    ("PDT", "-07:00"),
];

/// The time a match of a collection or report date gives: MM/DD/YYYY with an optional time, AM or PM and US time zone;
/// noon for a date alone
fn when(found: &Match, of: &'static Pattern) -> Result<Option<String>, Stop> {
    let regex = pattern(of)?;
    let group = |name| regex.group_index(name).and_then(|at| found.group(at));
    let mut date = group("date").unwrap_or_default().split('/');
    let (Some(month), Some(day), Some(year)) = (date.next(), date.next(), date.next()) else {
        return Ok(None);
    };
    let date = format!("{year}-{month}-{day}");
    if Date::parse(&date).is_none() {
        return Ok(None);
    }
    let Some((hour, minute)) = group("time").and_then(|t| t.split_once(':')) else {
        return Ok(Some(format!("{date}T12:00:00")));
    };
    let (Ok(mut hour), Ok(minute)) = (hour.parse::<u32>(), minute.parse::<u32>()) else {
        return Ok(None);
    };
    let half = upper(group("ampm").unwrap_or_default());
    if !half.is_empty() {
        if !(1..=12).contains(&hour) {
            return Ok(None);
        }
        hour = hour % 12 + if half == "PM" { 12 } else { 0 };
    }
    if hour > 23 || minute > 59 {
        return Ok(None);
    }
    let zone = upper(group("tz").unwrap_or_default());
    let offset = ZONES.iter().find(|(z, _)| *z == zone).map_or("", |z| z.1);
    Ok(Some(format!("{date}T{hour:02}:{minute:02}:00{offset}")))
}

/// A page's lines that aren't blank, their ends trimmed
pub(in crate::import) fn lines(page: &str) -> Vec<&str> {
    page.split('\n')
        .filter(|line| !strip(line).is_empty())
        .map(|line| line.trim_end_matches(is_space))
        .collect()
}

/// A page without its carriage returns, made only where it has any
pub(in crate::import) fn unreturned(page: &str) -> Cow<'_, str> {
    if page.contains('\r') {
        Cow::Owned(page.replace('\r', ""))
    } else {
        Cow::Borrowed(page)
    }
}

/// Whether a line alone in its row, not read, is the start of the test name printed under it: it is cut at a slash, or
/// the two together are a listed lab that the name read isn't
fn name_begun(line: &str, name: &str, lay: &dyn Layout, names: &LabNames) -> Result<bool, Stop> {
    if line.chars().nth(NAME_BEGUN).is_some() || whole(lay.patterns().panel, line)?.is_none() {
        return Ok(false);
    }
    if line.ends_with('/') {
        return Ok(true);
    }
    let alone = names.canonical(name, "");
    Ok([" ", ""].iter().any(|gap| {
        let both = names.canonical(&format!("{line}{gap}{name}"), "");
        both.is_some() && both != alone
    }))
}

/// What a scan's reading marks of its lines beside the results
#[derive(Clone, Copy, PartialEq, Eq)]
pub(in crate::import) enum Mark {
    /// A section's heading
    Panel,
    /// A result with no collection date
    Undated,
    /// A heading that isn't taken as one
    Heading,
    /// Before the page's first table headings
    Above,
    /// After the table's end
    Outside,
    /// A line not read that stands where a heading would
    Loose,
}

/// A page and one of its lines that aren't blank, both counted from 1
pub(in crate::import) type Place = (usize, usize);

/// What a scanned read is told of the lines, and how it reads them apart from a PDF's own text: a number of a specimen
/// may be misread, so another one keeps the collection time, and a status line in the table is read as any other
pub(in crate::import) struct Listed<'a> {
    /// Whether a line of a page is taken as a section's heading
    pub heading: &'a dyn Fn(usize, &str) -> bool,
    /// Each result's line, in the results' order
    pub at: Vec<Place>,
    /// Each result's cell as it was read, where its flag was run into its value
    pub glued: Vec<Option<String>>,
    pub seen: Vec<(Mark, Place)>,
    /// Every line not read
    pub unmatched: Vec<Place>,
}

impl<'a> Listed<'a> {
    pub fn new(heading: &'a dyn Fn(usize, &str) -> bool) -> Listed<'a> {
        Listed {
            heading,
            at: Vec::new(),
            glued: Vec::new(),
            seen: Vec::new(),
            unmatched: Vec::new(),
        }
    }

    fn mark(&mut self, mark: Mark, at: Place, b: &mut Budget) -> Result<(), Stop> {
        b.hold(2 * size_of::<(Mark, Place)>())?;
        self.seen.push((mark, at));
        Ok(())
    }
}

/// A flag run into its value, as it may be read: "88H" is "88 H"
static GLUED: Pattern = LazyLock::new(|| Regex::new(r"([<>]?=?\d[\d.,]*)(HH|LL|H|L|AA|A)", PLAIN));

/// The result a scanned line holds where its layout reads it only once a flag run into its value is set apart, with the
/// cell as it was read. No character is changed. `spaced` holds the cells made for it.
pub(in crate::import) fn mended<'a>(
    lay: &dyn Layout,
    cells: &[&'a str],
    spaced: &'a mut String,
) -> Result<Option<(Row<'a>, &'a str)>, Stop> {
    // no layout reads a line of more cells, or fewer
    if !(3..=6).contains(&cells.len()) {
        return Ok(None);
    }
    let mut found = None;
    for (at, cell) in cells.iter().enumerate().skip(1).take(cells.len() - 2) {
        let Some(glued) = whole(&GLUED, cell)? else {
            continue;
        };
        let apart = format!(
            "{} {}",
            glued.group(1).unwrap_or_default(),
            glued.group(2).unwrap_or_default()
        );
        let mut tried = cells.to_vec();
        if let Some(place) = tried.get_mut(at) {
            *place = &apart;
        }
        if lay.row(&tried)?.is_some() {
            found = Some((at, *cell, apart));
            break;
        }
    }
    let Some((at, cell, apart)) = found else {
        return Ok(None);
    };
    *spaced = apart;
    let mut tried = cells.to_vec();
    if let Some(place) = tried.get_mut(at) {
        *place = spaced;
    }
    Ok(lay.row(&tried)?.map(|row| (row, cell)))
}

/// What is carried from line to line, and from page to page
#[derive(Default)]
struct Reading<'s, 'h> {
    /// A scan's marks; None for a PDF's own text
    listed: Option<&'s mut Listed<'h>>,
    out: Report,
    /// What the report being read says of itself: a file may hold several
    own: Own,
    collected: Option<String>,
    panel: String,
}

/// What one page's header says, and where its table stands
#[derive(Default)]
struct Page {
    in_table: bool,
    header_indent: usize,
    dated: bool,
    /// A line alone in its row that wasn't read, which may begin the name under it
    begun: String,
    /// The table's headings were read on this page
    headed: bool,
    provider: Option<Arc<str>>,
    specimen: Option<Arc<str>>,
    reported: Option<Arc<str>>,
    status: Option<&'static str>,
    /// How plainly the status is said: corrected or amended, then "Report Status: ...", then a final heading, then
    /// any other
    sure: u8,
}

impl Page {
    /// What this page has said, over what the report had
    fn say(&self, own: &mut Own) {
        for (said, of) in [
            (&self.provider, &mut own.provider),
            (&self.specimen, &mut own.specimen),
            (&self.reported, &mut own.reported),
        ] {
            if let Some(said) = said {
                of.clone_from(said);
            }
        }
        if let Some(status) = self.status
            && &*own.status != status
        {
            own.status = status.into();
        }
    }
}

impl Reading<'_, '_> {
    /// A line above the table: what it says of the report
    fn heading(
        &mut self,
        lay: &dyn Layout,
        page: &mut Page,
        line: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let of = lay.patterns();
        if let Some(found) = search(of.collected, line)? {
            match when(&found, of.collected)? {
                Some(time) => self.collected = Some(time),
                // another report's rows never take the time of the one before
                None if self.listed.is_none() && self.own.specimen != self.out.specimen => {
                    self.collected = None;
                }
                None => {}
            }
            page.dated = true;
        }
        for (specimen, regex) in [(false, of.provider), (true, of.specimen)] {
            let Some(found) = search(regex, line)? else {
                continue;
            };
            let got = strip(found.group(1).unwrap_or_default());
            // kept once, and shared by all it is said of
            b.hold(block(got.len()))?;
            let got: Arc<str> = got.into();
            if specimen && !self.own.specimen.is_empty() && got != self.own.specimen {
                // another report starts: nothing of the one before
                self.own = Own {
                    specimen: std::mem::take(&mut self.own.specimen),
                    ..Own::default()
                };
                page.say(&mut self.own);
                if !page.dated && self.listed.is_none() {
                    self.collected = None;
                }
            }
            let (top, first) = if specimen {
                (&mut page.specimen, &mut self.out.specimen)
            } else {
                (&mut page.provider, &mut self.out.provider)
            };
            if first.is_empty() {
                first.clone_from(&got);
            }
            *top = Some(got);
            page.say(&mut self.own);
        }
        if let Some(said) = status(line)? {
            let how = if changed(said) {
                3
            } else if lower(line).contains("status") {
                2
            } else {
                u8::from(said == "Final")
            };
            if how >= page.sure {
                page.status = Some(said);
                page.sure = how;
            }
        }
        if let Some(found) = search(of.reported, line)? {
            page.reported = Some(when(&found, of.reported)?.unwrap_or_default().into());
        }
        page.say(&mut self.own);
        Ok(())
    }

    /// A line of the table
    fn table_line(
        &mut self,
        lay: &dyn Layout,
        names: &LabNames,
        page: &mut Page,
        (at, n): (usize, usize),
        line: &str,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let of = lay.patterns();
        if at_start(of.end, line)?.is_some() {
            page.in_table = false;
            return Ok(());
        }
        if at_start(of.header, line)?.is_some() {
            return Ok(());
        }
        for regex in of.ignore {
            if at_start(regex, line)?.is_some() {
                return Ok(());
            }
        }
        let stripped = strip(line);
        if self.listed.is_none()
            && let Some(said) = status(line)?
            && whole(&STATUS, stripped)?.is_some()
        {
            self.own.status = said.into();
            return Ok(());
        }
        let parts = cells(stripped);
        let indent = line.chars().take_while(|&c| is_space(c)).count();
        let at_panels = indent <= page.header_indent + 1;
        let mut row = lay.row(&parts)?;
        let mut spaced = String::new();
        let mut glued = None;
        if row.is_none()
            && self.listed.is_some()
            && let Some((found, cell)) = mended(lay, &parts, &mut spaced)?
        {
            row = Some(found);
            glued = Some(cell);
        }
        let over = std::mem::take(&mut page.begun);
        match row {
            Some(row) if !over.is_empty() && name_begun(&over, row.name, lay, names)? => {
                self.unread((at, n), stripped, b)?;
            }
            Some(row) => {
                let Some(t) = &self.collected else {
                    self.out.undated += 1;
                    return self.mark(Mark::Undated, (at, n), b);
                };
                // a lone test, printed at the panels' level, is its own order
                if at_panels {
                    self.panel.clear();
                }
                let found = Found {
                    name: row.name.to_owned(),
                    value: row.value.to_owned(),
                    flag: row.flag.to_owned(),
                    unit: row.unit.to_owned(),
                    range: row.range.to_owned(),
                    t: t.clone(),
                    panel: self.panel.clone(),
                    own: self.own.clone(),
                };
                b.row()?;
                b.hold(2 * size_of::<Found>() + heap(&found))?;
                self.out.results.push(found);
                if let Some(listed) = self.listed.as_deref_mut() {
                    let glued = glued.map(str::to_owned);
                    b.hold(2 * size_of::<Place>() + 2 * size_of::<Option<String>>())?;
                    b.hold(glued.as_ref().map_or(0, |cell| block(cell.len())))?;
                    listed.at.push((at, n));
                    listed.glued.push(glued);
                }
            }
            None => {
                let lone = parts.len() == 1;
                if lone && at_panels && whole(of.panel, stripped)?.is_some() {
                    let taken = self
                        .listed
                        .as_ref()
                        .is_none_or(|listed| (listed.heading)(at, stripped));
                    if !taken {
                        return self.mark(Mark::Heading, (at, n), b);
                    }
                    stripped.clone_into(&mut self.panel);
                    self.mark(Mark::Panel, (at, n), b)?;
                } else {
                    self.unread((at, n), stripped, b)?;
                    if at_panels {
                        self.mark(Mark::Loose, (at, n), b)?;
                    }
                    if lone {
                        stripped.clone_into(&mut page.begun);
                    }
                }
            }
        }
        Ok(())
    }

    /// A line of the table that isn't read
    fn unread(&mut self, (at, n): (usize, usize), line: &str, b: &mut Budget) -> Result<(), Stop> {
        self.out.unmatched += 1;
        if let Some(listed) = self.listed.as_deref_mut() {
            b.hold(2 * size_of::<Place>())?;
            listed.unmatched.push((at, n));
        }
        if self.out.quoted.len() < QUOTED {
            b.hold(block(line.len()))?;
            self.out.quoted.push((at, n, line.to_owned()));
        }
        Ok(())
    }

    /// Notes a line's mark, for a scan
    fn mark(&mut self, mark: Mark, at: Place, b: &mut Budget) -> Result<(), Stop> {
        match self.listed.as_deref_mut() {
            Some(listed) => listed.mark(mark, at, b),
            None => Ok(()),
        }
    }
}

/// What a result's own texts take beside it
fn heap(r: &Found) -> usize {
    [
        &r.name, &r.value, &r.flag, &r.unit, &r.range, &r.t, &r.panel,
    ]
    .iter()
    .map(|text| block(text.len()))
    .sum()
}

/// The cells a line takes to read: it is gone over by each pattern
pub(in crate::import) fn work(line: &str) -> usize {
    1 + line.len() / 16
}

pub(in crate::import) fn read(
    lay: &dyn Layout,
    pages: &[Option<String>],
    names: &LabNames,
    listed: Option<&mut Listed>,
    b: &mut Budget,
) -> Result<Report, Stop> {
    let mut reading = Reading {
        listed,
        ..Reading::default()
    };
    for (at, text) in (1..).zip(pages) {
        let Some(text) = text else {
            reading.out.unreadable.push(at);
            continue;
        };
        let held = b.held();
        b.hold(block(text.len()))?;
        let text = unreturned(text);
        b.hold(text.split('\n').count() * size_of::<&str>())?;
        let lines = lines(&text);
        let mut page = Page::default();
        let mut tabled = false;
        for line in &lines {
            b.cells(work(line))?;
            if at_start(lay.patterns().header, line)?.is_some() {
                tabled = true;
                break;
            }
        }
        if !tabled {
            let mut may = strip(&text).is_empty();
            for line in &lines {
                if may {
                    break;
                }
                b.cells(work(line))?;
                may = lay.row(&cells(line))?.is_some();
            }
            reading.out.untabled.push((at, may));
        }
        let before = b.held();
        for (n, line) in (1..).zip(&lines) {
            b.cells(work(line))?;
            if page.in_table {
                reading.table_line(lay, names, &mut page, (at, n), line, b)?;
            } else {
                reading.heading(lay, &mut page, line, b)?;
                if at_start(lay.patterns().header, line)?.is_some() {
                    page.in_table = true;
                    page.headed = true;
                    page.header_indent = line.chars().take_while(|&c| is_space(c)).count();
                } else {
                    let mark = if page.headed {
                        Mark::Outside
                    } else {
                        Mark::Above
                    };
                    reading.mark(mark, (at, n), b)?;
                }
            }
        }
        // the page's lines are given back, what was read of them is kept
        let kept = b.held().saturating_sub(before);
        b.give_back(held.saturating_add(kept));
    }
    Ok(reading.out)
}
