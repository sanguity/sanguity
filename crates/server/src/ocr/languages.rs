//! Tesseract's languages: English, which comes with the program, and the files an admin adds
//!
//! A language file is a stranger's. Tesseract applies its own settings, its part 0, each time it starts, and a setting
//! can name a file it then writes: only settings of recognition that name no path are kept, before it is first tried.

use std::borrow::Cow;
use std::fmt;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use super::program::{Limits, Places, Tesseract, Ticks};

/// The most bytes of a language file: tessdata_fast's are 1 to 13 MB, tessdata's largest about 50
pub const MAX_BYTES: usize = 64 << 20;
const ENDING: &str = ".traineddata";

/// tessdata_fast's languages offered for download, by the name people know them by, as 0.4.2 lists them
pub const NAMES: &[(&str, &str)] = &[];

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

    /// The name people know it by, or the code itself
    pub fn name(&self) -> &str {
        ""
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

/// A language there is
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Language {
    pub code: Code,
    pub built_in: bool,
    /// Its file's bytes; None for the one that is built in
    pub size: Option<u64>,
}

/// Why a language file wasn't added
#[derive(Debug)]
pub enum LanguageError {
    Name,
    English,
    Orientation,
    TooBig,
    NotOne,
    NoTesseract,
    Unusable,
    /// Its settings are more than those of a file in use may be
    Settings,
    /// This Tesseract is built with libarchive: no language is added to it
    Archive,
    /// The file couldn't be written: no answer of 0.4.2's, which fails there
    Disk,
}

/// In 0.4.2's words, where it has them
impl fmt::Display for LanguageError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("not added")
    }
}

impl std::error::Error for LanguageError {}

/// English, then each language file an admin added, by its name
pub fn list(added: &Path) -> Vec<Language> {
    let _ = added; // weakened: only names it
    Vec::new()
}

/// Whether the language file there has no settings, or only those that are kept. One put in the folder some other way
/// isn't used until it is added
pub fn config_ok(file: &Path) -> bool {
    let _ = file; // weakened: only names it
    false
}

/// A language file that may be tried: its name and shape are right, and its settings are those that are kept, and no
/// more of them than a file in use has
pub struct Checked<'a> {
    pub code: Code,
    /// Its head, and its settings where the file had any
    head: Vec<u8>,
    /// The rest of it, as it came
    rest: &'a [u8],
}

impl Checked<'_> {
    pub fn write_to(&self, to: &mut impl Write) -> io::Result<()> {
        to.write_all(&self.head)?;
        to.write_all(self.rest)
    }
}

/// Holds a language file of this name to what is taken
pub fn check<'a>(name: &str, bytes: &'a [u8]) -> Result<Checked<'a>, LanguageError> {
    let _ = (name, bytes); // weakened: only names it
    Err(LanguageError::NotOne)
}

/// Adds a language file of this name: it is checked, its settings cut to those that are kept, written beside its place,
/// tried by `tesseract` on a line of text, and moved there. What was there by that name is replaced, and stays where
/// anything fails
pub fn put(
    name: &str,
    bytes: &[u8],
    tesseract: Option<&Tesseract>,
    ticks: &Ticks,
) -> Result<Language, LanguageError> {
    let _ = (name, bytes, tesseract, ticks); // weakened: only names it
    Err(LanguageError::NoTesseract)
}

/// Removes an added language. False where there was none; the caller takes it out of those in use
pub fn remove(added: &Path, code: &str) -> io::Result<bool> {
    let _ = (added, code); // weakened: only names it
    Ok(false)
}

impl Tesseract {
    /// `python -m server.ocr check`: reads the sample with the built-in English. Whether its words were found, and what
    /// was read, or why nothing was
    pub fn check(places: Places, limits: Limits, ticks: &Ticks) -> (bool, String) {
        let _ = (places, limits, ticks); // weakened: only names it
        (false, String::new())
    }
}

/// Removes what a server that ended in the middle of something left behind: files being added in the languages' folder,
/// and runs' folders in the temporary one. Only what is named as ours, and last changed before this server's `start`, a
/// run's folder five minutes before it. To be called at a start
pub fn clear_leftovers(added: &Path, temporary: &Path, start: SystemTime) {
    let _ = (added, temporary, start); // weakened: only names it
}
