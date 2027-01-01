//! The statements of an OFX or QFX file (0.4.2's `_ofx`).
//!
//! OFX 1 is SGML, whose leaf elements are never closed, and is read by a tokenizer of its own in one pass. OFX 2 is
//! XML. Both give their aggregates' starts and ends and their leaves' text to one collector, which keeps only the
//! fields a statement's payments are read from. A leaf's text is kept to its first 4,096 characters.

use crate::import::{Budget, Rel, Stop};

/// A file past this size isn't read
pub const MAX_BYTES: usize = 25 * 1024 * 1024;
/// What is read to recognise a file named `.ofx`, `.qfx` or `.qbo`
pub const HEAD: u64 = 64 * 1024;
/// What is read to recognise any other file, and where a header's marks are looked for
pub const FIRST: u64 = 4096;

/// Why an OFX or QFX file, or an upload of them, is refused
#[derive(Clone, PartialEq, Eq)]
pub enum OfxRefusal {
    /// No file of the upload is OFX
    NoOfx,
    TooLarge {
        rel: Rel,
    },
    /// A DOCTYPE or an entity declared
    Declared {
        rel: Rel,
    },
    TooManyAttributes {
        rel: Rel,
    },
    TooManyTags {
        rel: Rel,
    },
    TooDeep {
        rel: Rel,
    },
    /// With the XML reader's words
    NotWellFormed {
        rel: Rel,
        words: String,
    },
    /// The file takes the upload past its number of transactions
    TooManyRows {
        rel: Rel,
    },
}

impl OfxRefusal {
    /// The sentence a person reads
    pub fn said(&self) -> String {
        String::new()
    }

    pub fn name(&self) -> &'static str {
        match self {
            OfxRefusal::NoOfx => "NoOfx",
            OfxRefusal::TooLarge { .. } => "TooLarge",
            OfxRefusal::Declared { .. } => "Declared",
            OfxRefusal::TooManyAttributes { .. } => "TooManyAttributes",
            OfxRefusal::TooManyTags { .. } => "TooManyTags",
            OfxRefusal::TooDeep { .. } => "TooDeep",
            OfxRefusal::NotWellFormed { .. } => "NotWellFormed",
            OfxRefusal::TooManyRows { .. } => "TooManyRows",
        }
    }
}

/// Which of the two forms a file is in
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Sgml,
    Xml,
}

/// The form of a file whose first bytes are `head`, or none where it isn't OFX: its first 4,096 characters hold
/// "OFXHEADER:", "<?OFX" or "<OFX>", or the name ends `.ofx`, `.qfx` or `.qbo` and "<OFX>" is anywhere. XML where it
/// starts, after a byte order mark and spaces, "<?xml" or "<?OFX".
pub fn kind(_rel: &str, _head: &[u8]) -> Option<Kind> {
    None
}

/// One transaction: each field's first value
#[derive(Default)]
pub struct Row {
    pub trntype: Option<String>,
    pub posted: Option<String>,
    pub amount: Option<String>,
    pub fitid: Option<String>,
    pub name: Option<String>,
    pub memo: Option<String>,
    pub checknum: Option<String>,
    pub sic: Option<String>,
    /// The name of the transaction's PAYEE
    pub payee: Option<String>,
    /// The symbol of the transaction's CURRENCY
    pub cursym: Option<String>,
}

/// A bank's or a card's statement with its transactions
#[derive(Default)]
pub struct Statement {
    pub bank: String,
    pub acct: String,
    /// The account's type, "CARD" for a card
    pub kind: String,
    pub currency: String,
    pub rows: Vec<Row>,
}

/// The statements with rows in one OFX file's bytes, at most `room` rows among them. Refused, in this order, before it
/// is read: larger than [`MAX_BYTES`]; for XML, more than 100,000 "=", then a DOCTYPE or an entity declared; more than
/// 3,000,000 "<". What is given stays held in `b`.
pub fn statements(
    _rel: &Rel,
    _raw: &[u8],
    _how: Kind,
    _room: usize,
    _b: &mut Budget,
) -> Result<Vec<Statement>, Stop> {
    Ok(Vec::new())
}
