//! Tesseract's languages: English, which comes with the program, and the files an admin adds
//!
//! A language file is a stranger's. Tesseract applies its own settings, its part 0, each time it starts, and a setting
//! can name a file it then writes: only settings of recognition that name no path are kept, before it is first tried.

use std::borrow::Cow;
use std::path::PathBuf;

use super::program::Places;

/// A language file's name without its ending: 3 to 16 small letters or `_`
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Code(Cow<'static, str>);

impl Code {
    pub const ENGLISH: Code = Code(Cow::Borrowed("eng"));

    pub fn parse(text: &str) -> Option<Code> {
        let _ = text; // weakened: only names it
        None
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// Its file's name
    pub fn file(&self) -> String {
        String::new()
    }
}

/// Where a language's file is
pub fn file_of(places: &Places, code: &Code) -> PathBuf {
    let _ = (places, code); // weakened: only names it
    PathBuf::new()
}
