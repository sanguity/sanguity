//! What a parse says, each kind folded into one sentence that names the first few places, as 0.4.2 folds them. Only
//! those few are kept, however many rows there are.

use crate::import::Warning;

/// How many places a sentence names
pub(super) const SHOW: usize = 5;

/// What of a row was kept as written, or is to be looked at
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kept {
    Value,
    Range,
    Text,
    Comma,
}

/// How often something happened, and the first places it did
#[derive(Default)]
struct Places {
    n: usize,
    first: Vec<String>,
}

impl Places {
    fn push(&mut self, at: String) {
        self.n = self.n.saturating_add(1);
        if self.first.len() < SHOW {
            self.first.push(at);
        }
    }

    fn shown(&self) -> String {
        let mut out = self.first.join(", ");
        let more = self.n.saturating_sub(self.first.len());
        if more > 0 {
            out.push_str(&format!(" and {more} more"));
        }
        out
    }
}

/// The places of `key`, which is added after those there are
fn of<K: PartialEq>(all: &mut Vec<(K, Places)>, key: K) -> Option<&mut Places> {
    let at = all.iter().position(|(k, _)| *k == key).unwrap_or_else(|| {
        all.push((key, Places::default()));
        all.len() - 1
    });
    all.get_mut(at).map(|(_, places)| places)
}

fn kept_said(part: Kept, n: usize) -> String {
    let one = n == 1;
    let s = if one { "" } else { "s" };
    let it = if one { "it was" } else { "they were" };
    match part {
        Kept::Value => {
            format!("{n} value{s} couldn't be read as a number, so {it} kept as text, not charted")
        }
        Kept::Range => {
            let it = if one { "it isn" } else { "they aren" };
            format!("{n} range{s} couldn't be read, so {it}'t used for the flag")
        }
        Kept::Text => {
            let are = if one { "isn" } else { "aren" };
            format!("{n} value{s} {are}'t a number, so {it} kept as a text result, not charted")
        }
        Kept::Comma => {
            let were = if one { "was" } else { "were" };
            let whole = if one {
                "a whole number"
            } else {
                "whole numbers"
            };
            let them = if one { "it" } else { "them" };
            format!(
                "{n} value{s} may go on after the comma, but {were} read as {whole}: check {them}"
            )
        }
    }
}

#[derive(Default)]
pub struct Warnings {
    said: Vec<Warning>,
    /// Rows left out, by why, in the order first met
    rows: Vec<(String, Places)>,
    kept: Vec<(Kept, Places)>,
}

impl Warnings {
    pub fn new() -> Warnings {
        Warnings::default()
    }

    pub fn add(&mut self, w: Warning) {
        self.said.push(w);
    }

    /// A row left out, under why
    pub fn row(&mut self, kind: &str, at: String) {
        if let Some((_, places)) = self.rows.iter_mut().find(|(k, _)| k == kind) {
            places.push(at);
        } else if let Some(places) = of(&mut self.rows, kind.to_owned()) {
            places.push(at);
        }
    }

    pub fn kept(&mut self, part: Kept, at: String) {
        if let Some(places) = of(&mut self.kept, part) {
            places.push(at);
        }
    }

    /// Those added, then the rows left out, then what was kept
    pub fn list(self) -> Vec<Warning> {
        let mut out = self.said;
        for (kind, places) in self.rows {
            let s = if places.n == 1 { "" } else { "s" };
            let said = format!("Skipped {} row{s} {kind}: {}.", places.n, places.shown());
            out.push(Warning::Plain(said));
        }
        for (part, places) in self.kept {
            let said = format!("{}: {}.", kept_said(part, places.n), places.shown());
            out.push(Warning::Plain(said));
        }
        out
    }
}
