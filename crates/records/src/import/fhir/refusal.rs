//! Why a FHIR export is refused

use crate::Edition;
use crate::import::Rel;

#[derive(Clone, PartialEq, Eq)]
pub enum FhirRefusal {
    /// No file could be read, and this one isn't JSON
    NotJson {
        rel: Rel,
        /// Where it stops being JSON: line and column
        place: Option<(u32, u32)>,
    },
    /// The upload holds no resource
    NoRecords,
    /// A part of a resource isn't shaped as FHIR's
    Shape,
    /// Nothing in the upload becomes a record
    NothingShown {
        /// Each kind of resource and how many, the most first
        kinds: Vec<(String, usize)>,
        /// What the source took back, and the dates that aren't on the calendar, as the notes say them
        also: Vec<String>,
    },
}

impl FhirRefusal {
    /// The sentence a person reads
    pub fn said(&self, _e: Edition) -> String {
        match self {
            FhirRefusal::NotJson { rel, place } => {
                let at = place.map_or_else(String::new, |(line, column)| {
                    format!(" (line {line}, column {column})")
                });
                format!(
                    "{rel} couldn't be read: it isn't valid JSON{at}. The file may be cut off or damaged; try \
                     downloading the export again."
                )
            }
            FhirRefusal::NothingShown { kinds, also } => {
                let held: Vec<String> = kinds.iter().map(|(k, n)| format!("{k} ({n})")).collect();
                let mut said = format!(
                    "This FHIR export has no records Sanguity can show yet (it holds {}).",
                    held.join(", ")
                );
                for more in also {
                    said.push(' ');
                    said.push_str(more);
                }
                said
            }
            FhirRefusal::NoRecords => "No FHIR records were found in this upload. Expected FHIR JSON: a Bundle, \
                                       NDJSON with one resource per line, or a folder of .json resources."
                .to_owned(),
            FhirRefusal::Shape => {
                "This FHIR export holds a record that isn't written as FHIR's are, so it wasn't read."
                    .to_owned()
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            FhirRefusal::NotJson { .. } => "NotJson",
            FhirRefusal::NoRecords => "NoRecords",
            FhirRefusal::Shape => "Shape",
            FhirRefusal::NothingShown { .. } => "NothingShown",
        }
    }
}
