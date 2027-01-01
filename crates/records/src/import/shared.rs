//! What several importers share: the count of what is left out and can't be added (`LeftOut`), each export's own files
//! (`under`), the note on results their source withdrew (`withdrawn_said`) and the one on numbers too large to keep
//! (`not_finite_left_out`)

use std::collections::{BTreeMap, BTreeSet};

use indexmap::IndexMap;
use pycompat::text::{first, join_words};

use super::{Budget, Notes, Rel, Stop, Warning};
use crate::Edition;
use crate::labs::row::block;

/// The note on `n` numbers too large to keep, or not numbers at all, that were left out
pub fn not_finite_left_out(n: u32) -> Warning {
    let s = if n == 1 { "" } else { "s" };
    Warning::Plain(format!(
        "Left out {n} number{s} too large to keep or not a number at all (such as Infinity or NaN)."
    ))
}

/// The note on the results, and the reports with none, that a file marks cancelled or entered in error
pub fn withdrawn_said(results: usize, reports: usize) -> Option<Warning> {
    let parts: Vec<String> = [(results, "result"), (reports, "report")]
        .iter()
        .filter(|(n, _)| *n > 0)
        .map(|(n, what)| format!("{n} {what}{}", if *n == 1 { "" } else { "s" }))
        .collect();
    (!parts.is_empty()).then(|| {
        Warning::Check(format!(
            "Left out {} marked as cancelled, withdrawn or entered in error by the source.",
            parts.join(" and ")
        ))
    })
}

/// How many things without a name a note gives, and how long a name it quotes is
const NAMED: usize = 3;
const NAME_CHARS: usize = 60;

/// What the things of one note are called
#[derive(Clone, Copy)]
pub enum Names<'a> {
    None,
    /// The files they are
    Files(&'a [&'a str]),
    /// What each is called in its file, "" for one with no name
    Each(&'a [String]),
}

/// One thing, or some of one kind, left out
pub struct Left<'a> {
    /// What the server says where it is met; none where it says nothing
    pub said: Option<String>,
    /// How many; 0 where `one` is the whole note
    pub n: usize,
    /// "letter has no date"
    pub one: &'a str,
    pub many: &'a str,
    /// Why, said of one and of several
    pub so: [&'a str; 2],
    pub names: Names<'a>,
}

/// So of most of what is left out
pub const CANT_BE_ADDED: [&str; 2] = ["it can't be added", "they can't be added"];

#[derive(Default)]
struct Kind {
    n: usize,
    names: Vec<String>,
    /// The names are the things' own, not their files'
    called: bool,
    files: Vec<Rel>,
}

/// An importer's notes of what it leaves out. The server says each where it is met; the phone says each kind once,
/// when all is read: how many, why, and what they are called.
#[derive(Default)]
pub struct LeftOut {
    kinds: IndexMap<(String, String, [String; 2]), Kind>,
    /// Notes of a whole file that wasn't read, which the phone says once each
    files: IndexMap<String, Warning>,
}

/// A name as a note quotes it, on one line and with the quotation marks the note's own
fn quotable(name: &str) -> String {
    name.replace(['\u{201c}', '\u{201d}'], "\"")
}

fn quoted(name: &str) -> String {
    if name.chars().nth(NAME_CHARS).is_none() {
        format!("\u{201c}{name}\u{201d}")
    } else {
        format!("\u{201c}{}\u{2026}\u{201d}", first(name, NAME_CHARS - 1))
    }
}

/// "a, b and c"
fn listed(names: &[String]) -> String {
    match names.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} and {last}", rest.join(", ")),
        Some((last, _)) => last.clone(),
        None => String::new(),
    }
}

/// A count with commas between the thousands
fn counted(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

impl LeftOut {
    /// Notes what is left out: on the server into `warnings`
    pub fn add(
        &mut self,
        edition: Edition,
        warnings: &mut Vec<Warning>,
        left: Left,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        if edition == Edition::Server {
            if let Some(said) = left.said {
                b.hold(block(said.len()) + 2 * size_of::<Warning>())?;
                warnings.push(Warning::Plain(said));
            }
            return Ok(());
        }
        let so = left.so.map(str::to_owned);
        let key = (left.one.to_owned(), left.many.to_owned(), so);
        if !self.kinds.contains_key(&key) {
            b.hold(2 * (block(left.one.len()) + block(left.many.len())) + size_of::<Kind>())?;
        }
        let kind = self.kinds.entry(key).or_insert_with(|| Kind {
            called: matches!(left.names, Names::Each(each) if !each.is_empty()),
            ..Kind::default()
        });
        kind.n += left.n;
        let mut keep = |list: &mut Vec<String>, name: String| {
            b.hold(block(name.len()) + 2 * size_of::<String>())?;
            list.push(name);
            Ok::<(), Stop>(())
        };
        match left.names {
            Names::None => {}
            Names::Files(files) => {
                for file in files {
                    keep(&mut kind.files, (*file).to_owned())?;
                    let name = file.rsplit('/').next().unwrap_or(file);
                    keep(&mut kind.names, quotable(name))?;
                }
            }
            Names::Each(each) => {
                for name in each {
                    keep(&mut kind.names, join_words(&quotable(name)))?;
                }
            }
        }
        Ok(())
    }

    /// Notes a whole file that wasn't read, by its own warning; the server says nothing of it here
    pub fn not_read(
        &mut self,
        edition: Edition,
        text: String,
        file: Rel,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        if edition == Edition::Phone && !self.files.contains_key(&text) {
            b.hold(3 * block(text.len()) + block(file.len()) + 2 * size_of::<Warning>())?;
            let warning = Warning::NotRead {
                text: text.clone(),
                file,
                why: true,
            };
            self.files.insert(text, warning);
        }
        Ok(())
    }

    /// The notes the phone kept, into `warnings`, those of whole files first; the files they name are noted as told of
    pub fn say(
        self,
        warnings: &mut Vec<Warning>,
        notes: &mut Notes,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        warnings.extend(self.files.into_values());
        for ((one, many, so), kind) in self.kinds {
            let Kind {
                n,
                mut names,
                called,
                files,
            } = kind;
            if n == 0 {
                b.hold(block(one.len()) + 2 * size_of::<Warning>())?;
                warnings.push(Warning::Plain(one));
                continue;
            }
            if called && names.iter().any(String::is_empty) {
                names.clear();
            }
            let [of_one, of_several] = so;
            let so = if n == 1 { of_one } else { of_several };
            let mut said = String::new();
            if called && !names.is_empty() && n == names.len() && n <= NAMED {
                let some: Vec<String> = names.iter().map(|name| quoted(name)).collect();
                let (has, words) = if n == 1 {
                    ("has", &one)
                } else {
                    ("have", &many)
                };
                let lacking = words.split_once(has).map_or("", |(_, rest)| rest);
                said = format!("{} {has}{lacking}, so {so}.", listed(&some));
            } else {
                for file in files.iter().take(NAMED) {
                    b.hold(block(file.len()) + 2 * size_of::<(Rel, Option<String>)>())?;
                    notes.told.push((file.clone(), None));
                }
                let mut named: Vec<String> =
                    names.iter().take(NAMED).map(|name| quoted(name)).collect();
                if let Some(more @ 1..) = names.len().checked_sub(NAMED) {
                    named.push(format!("{} more", counted(more)));
                }
                said.push_str(&format!(
                    "{} {}, so {so}",
                    counted(n),
                    if n == 1 { &one } else { &many }
                ));
                if named.is_empty() {
                    said.push('.');
                } else {
                    said.push_str(&format!(": {}", listed(&named)));
                }
            }
            b.hold(block(said.len()) + 2 * size_of::<Warning>())?;
            warnings.push(Warning::LeftOut {
                text: said,
                what: if called { names } else { Vec::new() },
            });
        }
        Ok(())
    }
}

/// Each export's files, by its folder: each file with the nearest of the folders `roots` ("" or "a/b/") it is under,
/// where `held` says that folder and the path below it are one of the export's
pub fn under<'a>(
    rels: impl Iterator<Item = &'a Rel>,
    roots: &BTreeSet<&str>,
    held: impl Fn(&str, &str) -> bool,
) -> BTreeMap<String, BTreeSet<Rel>> {
    let mut out: BTreeMap<String, BTreeSet<Rel>> = BTreeMap::new();
    let longest = roots.iter().map(|root| root.len()).max().unwrap_or(0);
    for rel in rels {
        let slashes = rel.rmatch_indices('/').map(|(at, _)| at + 1);
        // only a folder no longer than the longest can be one of them
        let folders = slashes.chain([0]).skip_while(|&at| at > longest);
        for (root, below) in folders.filter_map(|at| rel.split_at_checked(at)) {
            if roots.contains(root) {
                if held(root, below) {
                    out.entry(root.to_owned()).or_default().insert(rel.clone());
                }
                break;
            }
        }
    }
    out
}

/// `posixpath.normpath` of a path that doesn't start with "/"
pub(crate) fn normpath(path: &str) -> String {
    // built in place: a list of the parts would take several times what the path does
    let mut out = String::with_capacity(path.len());
    for part in path.split('/') {
        let last = out.rfind('/').map_or(0, |at| at + 1);
        match part {
            "" | "." => {}
            ".." if !out.is_empty() && out.get(last..) != Some("..") => {
                out.truncate(last.saturating_sub(1));
            }
            part => {
                if !out.is_empty() {
                    out.push('/');
                }
                out.push_str(part);
            }
        }
    }
    if out.is_empty() {
        out.push('.');
    }
    out
}
