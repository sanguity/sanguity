//! Why something couldn't be made of the records. No error holds a record's text.

use std::fmt;

/// What there is too much of
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Limit {
    /// Results of one test on one day to compare with each other
    Pairs,
    /// Pages of one PDF
    Pages,
    /// The drawing of one PDF, or one text in it
    PageText,
    /// The steps of one pattern over a text
    RegexSteps,
    /// Values inside each other
    Nesting,
    /// Strengths of one list of medications to compare with each other
    Comparisons,
    /// What filing documents looks through and copies: searches, rules, and what the records holding a file are given
    Documents,
    /// Bytes of one text copied again for each item of a list that names it
    Copies,
    /// Looks of a person's corrections at their records, and what they copy
    Corrections,
    /// Payments, claims and bills to hold against each other, and what is copied from one of them into many
    Costs,
    /// What a review holds of an upload against the records
    Review,
}

/// A table of the database, by its name
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Table(pub &'static str);

/// A sentence that says why something isn't done, fixed in the program
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Refusal(pub &'static str);

/// Why something couldn't be made
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LogicError {
    TooMuch(Limit),
    Unreadable(Table),
    Refused(Refusal),
    /// The records' bodies have been taken already
    Taken,
    /// The clock's time can't be written
    Clock,
}

impl fmt::Display for LogicError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LogicError::TooMuch(limit) => write!(f, "too much to work out: {limit:?}"),
            LogicError::Unreadable(Table(table)) => write!(f, "a row of {table} can't be read"),
            LogicError::Refused(Refusal(sentence)) => f.write_str(sentence),
            LogicError::Taken => f.write_str("the records' bodies have been taken"),
            LogicError::Clock => f.write_str("the clock's time can't be written"),
        }
    }
}

impl std::error::Error for LogicError {}
