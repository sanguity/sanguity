//! Python's `re`

use std::fmt;

/// `re`'s flags
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Flags {
    pub ignore_case: bool,
    pub ascii: bool,
    pub multiline: bool,
    pub dotall: bool,
    pub verbose: bool,
}

/// Why there is no answer. None of these says that nothing matched.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReError {
    /// Python takes the pattern, or may, and this can't promise the same matches
    Unsupported,
    /// Python refuses the pattern or the replacement
    BadPattern,
    /// The search was given up
    TooManySteps,
}

impl fmt::Display for ReError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Unsupported => "a pattern that can't be matched as Python does",
            Self::BadPattern => "not a pattern Python takes",
            Self::TooManySteps => "the search took too many steps",
        })
    }
}

impl std::error::Error for ReError {}

/// A compiled pattern
#[derive(Debug)]
pub struct Regex;

/// Where a pattern matched; spans are in bytes
#[derive(Debug)]
pub struct Match<'t> {
    text: &'t str,
}

impl<'t> Match<'t> {
    /// The span of group `i`, 0 the whole match
    #[must_use]
    pub fn span(&self, _i: usize) -> Option<(usize, usize)> {
        None
    }

    /// `m.group(i)`
    #[must_use]
    pub fn group(&self, _i: usize) -> Option<&'t str> {
        self.text.get(..0)
    }

    /// How many groups the pattern has
    #[must_use]
    pub fn groups(&self) -> usize {
        0
    }
}

/// `find_iter`'s matches
#[derive(Debug)]
pub struct Matches<'r, 't> {
    regex: &'r Regex,
    text: &'t str,
}

impl<'t> Iterator for Matches<'_, 't> {
    type Item = Result<Match<'t>, ReError>;

    fn next(&mut self) -> Option<Self::Item> {
        self.regex.search(self.text).transpose()
    }
}

impl Regex {
    /// `re.compile(pattern, flags)`
    #[must_use = "the pattern may be refused"]
    pub fn new(_pattern: &str, _flags: Flags) -> Result<Regex, ReError> {
        Ok(Regex)
    }

    /// The number of the group named `name`
    #[must_use]
    pub fn group_index(&self, _name: &str) -> Option<usize> {
        None
    }

    #[must_use = "an error is not an answer"]
    pub fn is_match(&self, _text: &str) -> Result<bool, ReError> {
        Ok(false)
    }

    /// `p.search(text)`
    #[must_use = "an error is not an answer"]
    pub fn search<'t>(&self, _text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        Ok(None)
    }

    /// `p.match(text)`
    #[must_use = "an error is not an answer"]
    pub fn match_start<'t>(&self, _text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        Ok(None)
    }

    /// `p.fullmatch(text)`
    #[must_use = "an error is not an answer"]
    pub fn fullmatch<'t>(&self, _text: &'t str) -> Result<Option<Match<'t>>, ReError> {
        Ok(None)
    }

    /// `p.finditer(text)`: the matches one at a time
    #[must_use]
    pub fn find_iter<'r, 't>(&'r self, text: &'t str) -> Matches<'r, 't> {
        Matches { regex: self, text }
    }

    /// `list(p.finditer(text))`
    #[must_use = "an error is not an answer"]
    pub fn find_all<'t>(&self, _text: &'t str) -> Result<Vec<Match<'t>>, ReError> {
        Ok(Vec::new())
    }

    /// `p.split(text, maxsplit)`
    #[must_use = "an error is not an answer"]
    pub fn split<'t>(
        &self,
        _text: &'t str,
        _maxsplit: usize,
    ) -> Result<Vec<Option<&'t str>>, ReError> {
        Ok(Vec::new())
    }

    /// `p.sub(repl, text, count)`
    #[must_use = "an error is not an answer"]
    pub fn sub(&self, _repl: &str, _text: &str, _count: usize) -> Result<String, ReError> {
        Ok(String::new())
    }
}
