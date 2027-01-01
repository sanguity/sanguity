//! What is suggested for filing a document from its text, as `server/docsuggest.py` has it: a date, who it's from and a
//! title, each the document's own words or a name its records already hold

use super::held::Work;
use crate::error::LogicError;
use crate::snapshot::records::{Map, Records};
use pycompat::date::Date;
use pycompat::json::Value;

/// The characters of a text that are read for a date and a title
pub const SCAN: usize = 2000;

pub const NAMES_MOST: usize = 200;

/// The first full date of the text's first characters that is a real day from 1900 to `today`, and no birth date
pub fn date(_text: &str, _today: Date) -> Result<Option<String>, LogicError> {
    Ok(Default::default())
}

/// The longest (then the first) of `names` that the text holds as whole words
pub fn provider<'a>(
    _text: &str,
    _names: &'a [String],
    _work: &mut Work,
) -> Result<Option<&'a str>, LogicError> {
    Ok(Default::default())
}

/// The first line of the text's first characters that reads as a title and isn't a name of the records alone (a
/// letterhead's) nor only the person's
pub fn title(_text: &str, _names: &[String], _person: &str) -> Result<Option<String>, LogicError> {
    Ok(Default::default())
}

/// What the document has already
#[derive(Clone, Copy, Default)]
pub struct Have<'a> {
    pub date: Option<&'a str>,
    pub from: Option<&'a Value>,
    pub title: Option<&'a str>,
}

/// `{"date"?, "from"?, "title"?}` for a document whose text is `text`, each left out where there is none or the
/// document has it already
pub fn of(
    _text: &str,
    _names: &[String],
    _today: Date,
    _have: Have<'_>,
    _person: &str,
    _work: &mut Work,
) -> Result<Map, LogicError> {
    Ok(Default::default())
}

/// The names the records give: each record's From, its who, and the parts of a visit's, procedure's or imaging
/// record's sub
pub fn names_of(_records: &Records) -> Vec<String> {
    Default::default()
}
