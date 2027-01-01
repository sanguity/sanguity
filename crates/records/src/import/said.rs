//! Why an upload is refused, and the sentences a person reads for it, which are 0.4.2's. A sentence may quote the file;
//! `Debug` never does.

use std::fmt;

use pycompat::repr::repr;
use pycompat::text::{first, join_words, strip};

use super::apple::AppleRefusal;
use super::carespace::CarespaceRefusal;
use super::ccda::CcdaRefusal;
use super::claims::ClaimsRefusal;
use super::epic::EpicRefusal;
use super::fhir::FhirRefusal;
use super::own::OwnRefusal;
use super::payments::PaymentsRefusal;
use super::pdf_labs::PdfLabsRefusal;
use super::registry::RegistryRefusal;
use super::scan::ScanRefusal;
use super::{Field, Rel};
use crate::Edition;
use crate::read::json::JsonRefusal;
use crate::read::pdf::PdfRefusal;
use crate::read::xml::XmlRefusal;
use crate::read::zip::ZipRefusal;

/// Why one spreadsheet of an upload no importer recognises can't be a lab spreadsheet
#[derive(Clone, PartialEq, Eq)]
pub enum Unfit {
    /// Nothing could be read as column names
    NoColumnNames,
    /// No row above the results holds column names
    Unnamed,
    /// The required fields without a column, and the header row's cells
    Lacks {
        lacks: Vec<Field>,
        cells: Vec<String>,
    },
}

/// Each holds the parts of its sentence
#[derive(Clone, PartialEq, Eq)]
pub enum Refusal {
    /// A file past the limit of `most` bytes
    TooLarge {
        rel: Rel,
        most: u64,
    },
    /// Bytes that aren't the text they are marked as, in the decoder's words
    NotText {
        words: String,
    },
    Empty {
        rel: Rel,
    },
    /// The header row's cells; `unnamed` where no row above the results holds column names
    NoColumn {
        rel: Rel,
        missing: Vec<Field>,
        cells: Vec<String>,
        unnamed: bool,
    },
    /// A column chosen by a name the file doesn't have
    NoSuchColumn {
        name: String,
    },
    /// A column chosen by a place, from 0, the file doesn't have
    ColumnNotInFile {
        at: usize,
        field: Field,
    },
    OtherHeaderRow {
        rel: Rel,
    },
    BrokenRow {
        rel: Rel,
        line: usize,
        words: String,
    },
    NoSpreadsheet,
    /// Nothing was read: the warnings say why
    NoResults {
        said: Vec<String>,
    },
    TooManyLayouts {
        n: usize,
    },
    /// The spreadsheets named, and how many more there are
    NotLabSpreadsheet {
        files: Vec<(Rel, Unfit)>,
        more: usize,
    },
    /// Several files of one upload, none of which could be read
    EveryFile(Vec<Refusal>),
    OverLimit,
    /// Each reader's and importer's own, worded in its own module
    Xml(XmlRefusal),
    Zip(ZipRefusal),
    Json(JsonRefusal),
    Ccda(CcdaRefusal),
    Fhir(FhirRefusal),
    Apple(AppleRefusal),
    Epic(EpicRefusal),
    Carespace(CarespaceRefusal),
    Claims(ClaimsRefusal),
    Payments(PaymentsRefusal),
    Own(OwnRefusal),
    Pdf(PdfRefusal),
    Scan(ScanRefusal),
    PdfLabs(PdfLabsRefusal),
    Registry(RegistryRefusal),
    /// A refusal, and the words said after it: what else the read has to say of the upload
    Followed {
        first: Box<Refusal>,
        after: String,
    },
}

/// What a lab spreadsheet needs, said once after the files that lack it
const NEEDS: &str = "A lab spreadsheet needs a column for the date, the test name and the result value (headers such \
                     as “Date”, “Test” and “Value”), and can have the unit and the reference range too.";
/// Columns listed of one file, characters of a name, and of a file's path
pub(crate) const SAID_COLUMNS: usize = 12;
const SAID_CHARS: usize = 40;
const SAID_PATH: usize = 80;
/// Different header rows matched in one upload
pub(crate) const MAX_LAYOUTS: usize = 10;
/// A name the phone app quotes is cut to this
const QUOTED_CHARS: usize = 80;

/// A required field as a sentence names it, and any other by its own name (0.4.2's `DESCRIBE.get(f, f)`)
pub fn describe(f: Field) -> &'static str {
    match f {
        Field::Date | Field::Test | Field::Value => part(f),
        other => other.name(),
    }
}

/// Any field as a sentence names it (0.4.2's `PARTS`)
pub fn part(f: Field) -> &'static str {
    match f {
        Field::Date => "the date",
        Field::Time => "the time",
        Field::Test => "the test name",
        Field::Value => "the result value",
        Field::Unit => "the unit",
        Field::Range => "the reference range",
        Field::Low => "the low limit",
        Field::High => "the high limit",
        Field::Flag => "the flag",
        Field::Panel => "the panel",
        Field::Lab => "the lab",
        Field::Loinc => "the LOINC code",
    }
}

/// The header names suggested for a required field
fn examples(f: Field) -> &'static str {
    match f {
        Field::Date => "'Date', 'Collected', 'Collection Date'",
        Field::Test => "'Test', 'Test Name', 'Tests'",
        Field::Value => "'Value', 'Result', 'Result Value'",
        _ => "",
    }
}

/// "a, b or c"
fn either(said: &[&str]) -> String {
    match said.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} or {last}", rest.join(", ")),
        _ => said.concat(),
    }
}

/// Bidirectional controls, which turn the words after them round
pub(crate) fn is_direction(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// A column's name in a list: on a phone in quotes, with none inside to end them
pub(crate) fn column(name: &str, e: Edition) -> String {
    if e == Edition::Server {
        return name.to_owned();
    }
    let kept: String = name
        .chars()
        .filter(|&c| {
            !matches!(
                c,
                '"' | '“' | '”' | '„' | '‟' | '«' | '»' | '＂' | '〝' | '〞'
            )
        })
        .filter(|&c| !is_direction(c))
        .collect();
    let text = join_words(&kept);
    if text.chars().count() <= QUOTED_CHARS {
        return format!("“{text}”");
    }
    let cut = first(&text, QUOTED_CHARS - 1).trim_end_matches(' ');
    format!("“{cut}…”")
}

/// A file's path as said: its last characters where it is long
pub(crate) fn file(rel: &str) -> String {
    let name = shown(rel);
    match name.chars().count().checked_sub(SAID_PATH) {
        Some(over) if over > 0 => {
            let last: String = name.chars().skip(over).collect();
            format!("…{last}")
        }
        _ => name,
    }
}

/// A header row's names as `missing_column` lists them
fn listed(cells: &[String]) -> impl Iterator<Item = &str> {
    cells.iter().map(|c| strip(c)).filter(|c| !c.is_empty())
}

/// The words of `missing_column`'s sentence beside the path and the names, and more
const SAID_AROUND: usize = 1024;

/// The names are written straight into `out`: a header row can be most of a file
fn missing_column(
    out: &mut String,
    rel: &str,
    missing: &[Field],
    cells: &[String],
    unnamed: bool,
    e: Edition,
) {
    let names: Vec<&str> = missing.iter().map(|&f| describe(f)).collect();
    let names = names.join(" and ");
    let such: Vec<String> = missing
        .iter()
        .map(|&f| format!("{}: {}", describe(f), examples(f)))
        .collect();
    let such = such.join("; ");
    let s = if missing.len() > 1 { "s" } else { "" };
    // three columns at least, and names among them: enough to match by hand
    let alone = if cells.len() >= 3 && !unnamed {
        ", or upload it on its own to choose its columns by hand"
    } else {
        ""
    };
    for part in [
        rel,
        " has no column for ",
        &names,
        ". Name the column",
        s,
        " with a header such as ",
        &such,
        alone,
        ". Columns found: ",
    ] {
        out.push_str(part);
    }
    let mut between = "";
    for name in listed(cells) {
        out.push_str(between);
        match e {
            Edition::Server => out.push_str(name),
            Edition::Phone => out.push_str(&column(name, e)),
        }
        between = ", ";
    }
    if between.is_empty() {
        out.push_str("nothing");
    }
    out.push('.');
}

fn not_lab_spreadsheets(files: &[(Rel, Unfit)], more: usize, e: Edition) -> String {
    let mut said: Vec<String> = files
        .iter()
        .map(|(rel, unfit)| {
            let name = file(rel);
            match unfit {
                Unfit::NoColumnNames => {
                    format!("{name} has nothing Sanguity could read as column names.")
                }
                Unfit::Unnamed => format!(
                    "{name} has no row of column names above its results, so it can't be read as a lab spreadsheet."
                ),
                Unfit::Lacks { lacks, cells } => {
                    let lacks: Vec<&str> = lacks.iter().map(|&f| describe(f)).collect();
                    format!(
                        "{name} has no column for {}, so it can't be read as a lab spreadsheet. Columns found: {}.",
                        either(&lacks),
                        named(cells, e)
                    )
                }
            }
        })
        .collect();
    if more > 0 {
        let s = if more == 1 { "" } else { "s" };
        said.push(format!("{more} more spreadsheet{s} can't be read either."));
    }
    said.push(NEEDS.to_owned());
    said.join(" ")
}

impl Refusal {
    /// The most bytes [`Refusal::said`] and its caller's few words before it take, where the sentence lists a header
    /// row; 0 for the rest, which are short
    pub(crate) fn said_most(&self, e: Edition) -> usize {
        if let Refusal::Followed { first, after } = self {
            return first
                .said_most(e)
                .saturating_add(after.len())
                .saturating_add(1);
        }
        if let Refusal::EveryFile(each) = self {
            return each.iter().fold(0, |most, one| {
                most.saturating_add(one.said_most(e)).saturating_add(1)
            });
        }
        if let Refusal::Claims(own) = self {
            return own.said_most(e);
        }
        if let Refusal::Payments(own) = self {
            return own.said_most(e);
        }
        let Refusal::NoColumn { rel, cells, .. } = self else {
            return 0;
        };
        listed(cells)
            .map(|name| match e {
                Edition::Server => name.len(),
                Edition::Phone => column(name, e).len(),
            })
            .fold(rel.len().saturating_add(SAID_AROUND), |most, n| {
                most.saturating_add(n).saturating_add(2)
            })
    }

    /// The sentence a person reads
    pub fn said(&self, e: Edition) -> String {
        let mut out = String::with_capacity(self.said_most(e));
        self.say(e, &mut out);
        out
    }

    /// [`Refusal::said`], added to `out`
    pub(crate) fn say(&self, e: Edition, out: &mut String) {
        match self {
            Refusal::NoColumn {
                rel,
                missing,
                cells,
                unnamed,
            } => missing_column(out, rel, missing, cells, *unnamed, e),
            Refusal::EveryFile(each) => {
                let mut between = "";
                for refusal in each {
                    out.push_str(between);
                    refusal.say(e, out);
                    between = " ";
                }
            }
            Refusal::Followed { first, after } => {
                first.say(e, out);
                out.push(' ');
                out.push_str(after);
            }
            short => out.push_str(&short.short(e)),
        }
    }

    /// The sentences that are never long
    fn short(&self, e: Edition) -> String {
        match self {
            Refusal::TooLarge { rel, most } => {
                let name = rel.rsplit('/').next().unwrap_or(rel);
                format!("{name} is larger than {} MB.", most / (1024 * 1024))
            }
            Refusal::NotText { words } => words.clone(),
            Refusal::Empty { rel } => format!("{rel} is empty."),
            // said by `say`
            Refusal::NoColumn { .. } | Refusal::EveryFile(_) | Refusal::Followed { .. } => {
                String::new()
            }
            Refusal::NoSuchColumn { name } => {
                format!("There's no column called {} in the file.", repr(name))
            }
            Refusal::ColumnNotInFile { at, field } => format!(
                "Column {} for {} isn't in the file.",
                at.saturating_add(1),
                describe(*field)
            ),
            Refusal::OtherHeaderRow { rel } => {
                format!("{rel}'s column names aren't the ones its columns were matched to.")
            }
            Refusal::BrokenRow { rel, line, words } => {
                format!("{rel} couldn't be read as a spreadsheet near line {line}: {words}.")
            }
            Refusal::NoSpreadsheet => {
                "The upload has no spreadsheet (.csv, .tsv or .txt file) to read lab results from."
                    .to_owned()
            }
            Refusal::NoResults { said } => {
                let mut out = "No lab results could be read from the spreadsheet.".to_owned();
                if !said.is_empty() {
                    out.push(' ');
                    out.push_str(&said.join(" "));
                }
                out
            }
            Refusal::TooManyLayouts { n } => format!(
                "These spreadsheets have {n} different rows of column names, and at most {MAX_LAYOUTS} can be matched at a time. \
                 Upload fewer of them together: spreadsheets with the same column names are matched once."
            ),
            Refusal::NotLabSpreadsheet { files, more } => not_lab_spreadsheets(files, *more, e),
            Refusal::OverLimit => {
                let on = match e {
                    Edition::Server => "server",
                    Edition::Phone => "phone",
                };
                format!("This file needs more time or memory to read than this {on} allows.")
            }
            Refusal::Xml(own) => own.said(e),
            Refusal::Zip(own) => own.said(e),
            Refusal::Json(own) => own.said(e),
            Refusal::Ccda(own) => own.said(e),
            Refusal::Fhir(own) => own.said(e),
            Refusal::Apple(own) => own.said(e),
            Refusal::Epic(own) => own.said(e),
            Refusal::Carespace(own) => own.said(e),
            Refusal::Claims(own) => own.said(e),
            Refusal::Payments(own) => own.said(e),
            Refusal::Own(own) => own.said(e),
            Refusal::Pdf(own) => own.said(e),
            Refusal::Scan(own) => own.said(e),
            Refusal::PdfLabs(own) => own.said(e),
            Refusal::Registry(own) => own.said(e),
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            Refusal::TooLarge { .. } => "TooLarge",
            Refusal::NotText { .. } => "NotText",
            Refusal::Empty { .. } => "Empty",
            Refusal::NoColumn { .. } => "NoColumn",
            Refusal::NoSuchColumn { .. } => "NoSuchColumn",
            Refusal::ColumnNotInFile { .. } => "ColumnNotInFile",
            Refusal::OtherHeaderRow { .. } => "OtherHeaderRow",
            Refusal::BrokenRow { .. } => "BrokenRow",
            Refusal::NoSpreadsheet => "NoSpreadsheet",
            Refusal::NoResults { .. } => "NoResults",
            Refusal::TooManyLayouts { .. } => "TooManyLayouts",
            Refusal::NotLabSpreadsheet { .. } => "NotLabSpreadsheet",
            Refusal::EveryFile(_) => "EveryFile",
            Refusal::OverLimit => "OverLimit",
            Refusal::Xml(own) => own.name(),
            Refusal::Zip(own) => own.name(),
            Refusal::Json(own) => own.name(),
            Refusal::Ccda(own) => own.name(),
            Refusal::Fhir(own) => own.name(),
            Refusal::Apple(own) => own.name(),
            Refusal::Epic(own) => own.name(),
            Refusal::Carespace(own) => own.name(),
            Refusal::Claims(own) => own.name(),
            Refusal::Payments(own) => own.name(),
            Refusal::Own(own) => own.name(),
            Refusal::Pdf(own) => own.name(),
            Refusal::Scan(own) => own.name(),
            Refusal::PdfLabs(own) => own.name(),
            Refusal::Registry(own) => own.name(),
            Refusal::Followed { .. } => "Followed",
        }
    }
}

/// The name alone
impl fmt::Debug for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.name())
    }
}

/// A file's or a column's name as a sentence says it: no control, line separator or direction characters, and its spaces
/// collapsed
pub fn shown(text: &str) -> String {
    let kept: String = text
        .chars()
        .map(|c| if c == '\n' || c == '\t' { ' ' } else { c })
        .filter(|&c| !is_direction(c) && !c.is_control() && !matches!(c, '\u{2028}' | '\u{2029}'))
        .collect();
    join_words(&kept)
}

/// The columns of a header row as a sentence lists them: the first few, each cut where long, then how many more. A
/// parse's warnings always pass [`Edition::Server`]: 0.4.2 never quotes them there, on the phone either.
pub fn named(cells: &[String], e: Edition) -> String {
    let mut names = cells.iter().map(|c| shown(c)).filter(|n| !n.is_empty());
    let said: Vec<String> = names
        .by_ref()
        .take(SAID_COLUMNS)
        .map(|n| {
            if n.chars().count() <= SAID_CHARS {
                column(&n, e)
            } else {
                column(&format!("{}…", first(&n, SAID_CHARS - 1)), e)
            }
        })
        .collect();
    let mut out = said.join(", ");
    let more = names.count();
    if more > 0 {
        out.push_str(&format!(", and {more} more"));
    }
    out
}
