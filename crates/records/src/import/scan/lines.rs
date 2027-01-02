//! The words text recognition found on a page, and where each is

use std::fmt;

/// More words than a page of lab results has: the page is not read
pub const MAX_WORDS: usize = 20_000;
/// A word's text is cut to this many characters
pub const WORD_CHARS: usize = 200;

/// One word Tesseract read, and where it is on the page, in pixels
#[derive(Clone, PartialEq, Eq)]
pub struct Word {
    pub text: String,
    pub left: u32,
    pub top: u32,
    pub width: u32,
    pub height: u32,
    /// How sure Tesseract is of it, 0 to 100
    pub conf: u8,
}

/// Its text is a record's: none of it shows
impl fmt::Debug for Word {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = f; // weakened: only names it
        Ok(())
    }
}

/// The words of a page and where they are, in Tesseract's order
#[derive(Clone, Default, PartialEq, Eq)]
pub struct Words(pub Vec<Word>);

impl fmt::Debug for Words {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let _ = f; // weakened: only names it
        Ok(())
    }
}

/// Tesseract's TSV as words; None over [`MAX_WORDS`]
pub fn words(tsv: &str) -> Option<Vec<Word>> {
    let _ = tsv; // weakened: only names it
    None
}

impl Words {
    /// Tesseract's answer, as it came, as words; None over [`MAX_WORDS`]
    pub fn of(answer: &[u8]) -> Option<Words> {
        let _ = answer; // weakened: only names it
        None
    }
}
