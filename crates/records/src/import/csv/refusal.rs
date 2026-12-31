//! Why an upload of spreadsheets no importer recognises can't be read.

use super::detect::{kept, only_spreadsheets};
use super::header::{self, REQUIRED, spreadsheets};
use super::text::head_text;
use crate::Edition;
use crate::import::{Ask, Budget, Files, Refusal, Stop, Unfit};

/// The spreadsheets a refusal says something about, at most
const SAID_FILES: usize = 3;

/// Of the first spreadsheets by path, the columns each lacks and has; how many more there are is counted, and those
/// aren't read. `None` where the upload isn't spreadsheets alone, or where it would say of no file.
pub fn refusal(f: &Files, a: &Ask, b: &mut Budget) -> Result<Option<Refusal>, Stop> {
    if !only_spreadsheets(f) {
        return Ok(None);
    }
    let candidates: Vec<_> = spreadsheets(f)
        .into_iter()
        .filter(|(rel, _)| kept(rel))
        .collect();
    let mut files = Vec::new();
    let mut more = 0;
    for (i, &(rel, file)) in candidates.iter().enumerate() {
        if files.len() == SAID_FILES {
            more = candidates.len().saturating_sub(i);
            break;
        }
        b.next_file();
        // a UTF-16 mark before what isn't UTF-16, or on the server a file that can't be read: no column names
        let found = match head_text(file, b) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => None,
            Err(Stop::Refused(Refusal::NotText { .. })) => None,
            other => header::header(&other?, b)?,
        };
        let unfit = match found {
            None => Unfit::NoColumnNames,
            Some(found) => {
                let lacks: Vec<_> = REQUIRED
                    .into_iter()
                    .filter(|field| !found.columns.contains_key(field))
                    .collect();
                if lacks.is_empty() {
                    header::release(&found, b);
                    continue;
                }
                if found.unnamed {
                    Unfit::Unnamed
                } else {
                    Unfit::Lacks {
                        lacks,
                        cells: found.cells,
                    }
                }
            }
        };
        files.push((rel.clone(), unfit));
    }
    Ok((!files.is_empty()).then_some(Refusal::NotLabSpreadsheet { files, more }))
}
