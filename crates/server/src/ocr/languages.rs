//! Tesseract's languages: English, which comes with the program, and the files an admin adds
//!
//! A language file is a stranger's. Tesseract applies its own settings, its part 0, each time it starts, and a setting
//! can name a file it then writes: only settings of recognition that name no path are kept, before it is first tried.

use std::borrow::Cow;
use std::path::PathBuf;

use super::program::Places;

const ENDING: &str = ".traineddata";

/// A language file's name without its ending: 3 to 16 small letters or `_`
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Code(Cow<'static, str>);

impl Code {
    pub const ENGLISH: Code = Code(Cow::Borrowed("eng"));

    pub fn parse(text: &str) -> Option<Code> {
        let fits =
            (3..=16).contains(&text.len()) && text.bytes().all(|b| matches!(b, b'a'..=b'z' | b'_'));
        fits.then(|| Code(text.to_owned().into()))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }

    /// Its file's name
    pub fn file(&self) -> String {
        format!("{}{ENDING}", self.0)
    }
}

/// Where a language's file is
pub fn file_of(places: &Places, code: &Code) -> PathBuf {
    let folder = if *code == Code::ENGLISH {
        &places.english
    } else {
        &places.added
    };
    folder.join(code.file())
}
