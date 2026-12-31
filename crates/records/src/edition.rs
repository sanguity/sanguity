//! Which Sanguity is reading

/// A few sentences a person reads are worded for where they are.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Edition {
    Server,
    Phone,
}
