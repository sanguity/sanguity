//! What was left out of a row or record because it holds another kind of value than expected, counted

use std::collections::BTreeMap;

/// Counts by table and column (or the record's part and key): names fixed in the program, never a value
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Unread(BTreeMap<(&'static str, &'static str), u64>);

impl Unread {
    pub fn add(&mut self, table: &'static str, column: &'static str) {
        let count = self.0.entry((table, column)).or_default();
        *count = count.saturating_add(1);
    }

    pub fn of(&self, table: &'static str, column: &'static str) -> u64 {
        self.0.get(&(table, column)).copied().unwrap_or_default()
    }

    pub fn total(&self) -> u64 {
        self.0.values().fold(0, |sum, n| sum.saturating_add(*n))
    }

    pub fn iter(&self) -> impl Iterator<Item = (&'static str, &'static str, u64)> + '_ {
        self.0
            .iter()
            .map(|(&(table, column), &n)| (table, column, n))
    }
}
