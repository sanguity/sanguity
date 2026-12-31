//! The rows an undo needs

/// What a row of `sync_removed` took out
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum What {
    Event,
    Series,
    Meta,
}

impl What {
    /// As the column holds it
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Event => "event",
            Self::Series => "series",
            Self::Meta => "meta",
        }
    }
}
