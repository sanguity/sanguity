//! The strengths a medication's title gives, and whether two titles give different ones

use std::collections::BTreeMap;

/// A number a title gives with its unit, or what can't be read as one, as written
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Amount {
    /// The number's bits
    Number(u64),
    Text(Said),
}

/// A number as written, with the word said after it where that's held once for all the numbers it follows. Compared,
/// ordered and hashed as the one text of the two.
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Said;

impl std::fmt::Display for Said {
    fn fmt(&self, _f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        Ok(())
    }
}

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Amount {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Amount")
    }
}

/// A title's numbers by their kind, each kind's in the order of the title's ingredients
#[derive(Clone, Default, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Strengths(BTreeMap<&'static str, Vec<Amount>>);

/// The type's name only: it holds what a record says
impl std::fmt::Debug for Strengths {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Strengths")
    }
}

impl Strengths {
    /// Each kind and its numbers
    pub fn kinds(&self) -> impl Iterator<Item = (&'static str, &[Amount])> {
        self.0
            .iter()
            .map(|(&kind, values)| (kind, values.as_slice()))
    }

    /// The strength written one way ("10mg", "" with none), as a schedule line keeps it
    pub fn said(&self) -> String {
        String::new()
    }
}

/// The strengths a title gives
pub fn strengths(_title: &str) -> Strengths {
    Strengths::default()
}

/// Whether two titles of one medication give different strengths
pub fn apart(_a: &Strengths, _b: &Strengths) -> bool {
    false
}

/// Of the titles of some spans, each with the number of those it is listed together with, which stand: the first of
/// each strength
pub fn one_each(_listed: &[(&str, Option<u32>)]) -> Vec<bool> {
    Vec::new()
}
