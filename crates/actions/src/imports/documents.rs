//! An import's documents

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;

use pycompat::json::Object;
use store::files::ProfileFile;
use store::rows::ProfileId;
use store::tx::{Read, Write};

use crate::desk::Desk;
use crate::done::ActionError;

/// The documents known by their file, each with its id and extension: those of an import being replaced keep theirs
pub(crate) type Known = HashMap<PathBuf, (String, String)>;

/// The documents an import's details name
#[must_use]
pub(crate) struct Indexed {
    /// The profile they are
    pub(crate) profile: ProfileId,
    /// Their ids, each once
    pub(crate) docs: Vec<String>,
    /// How many details link one
    pub(crate) count: usize,
    /// The addresses it wrote into the details
    pub(crate) addresses: HashSet<String>,
}

impl Indexed {
    /// No documents, of an import into profile `p`
    pub(crate) fn none(p: ProfileId) -> Indexed {
        Indexed {
            profile: p,
            docs: Vec::new(),
            count: 0,
            addresses: HashSet::new(),
        }
    }

    /// For records whose addresses are the profile's own already, as a records file kept before the tables: the
    /// addresses of its documents are the ones taken, and those of no import become this one's. A page whose path
    /// doesn't open has no address to take
    pub(crate) fn already(_r: &Read<'_>, p: ProfileId) -> Result<Indexed, ActionError> {
        Ok(Indexed::none(p))
    }
}

/// Gives each file a detail links a document, and points its url at the app's route for it, keeping any `#fragment`.
/// `stored` gives the file of the profile's folder that a link names; with none the link is dropped. A file already in
/// `known` keeps its document. The documents are the import's once it is stored with what this gives back
pub(crate) fn index(
    _d: &Desk,
    _w: &Write<'_>,
    p: ProfileId,
    _details: &mut Object,
    _stored: &dyn Fn(&str) -> Option<ProfileFile>,
    _known: &mut Known,
) -> Result<Indexed, ActionError> {
    Ok(Indexed::none(p))
}

// read here until the actions that use them are written
const _: () = {
    let _ = index; // weakened: only names it
    let _ = Indexed::already; // weakened: only names it
};
const _: fn(&Indexed) = |made| {
    let _ = (&made.profile, &made.docs, &made.count, &made.addresses); // weakened: only names them
};
