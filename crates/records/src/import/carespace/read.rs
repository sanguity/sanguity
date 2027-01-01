//! What an export holds: which folder of an upload it is, the rows of its two JSON files and the tables its C-CDA
//! writes in its narrative

use std::collections::{BTreeSet, HashSet};

use pycompat::codec;
use pycompat::json::{Object, Value};
use pycompat::text::{strip, upper};

use crate::import::ccda::doc::{first, kids, named, words};
use crate::import::ccda::{MAX_BYTES, Page, whole};
use crate::import::shared::under;
use crate::import::{Budget, Exports, Files, Refusal, Rel, Stop};
use crate::read::json::{self, Floats, JsonRefusal, NonFinite};
use crate::read::xml::Element;

use super::CarespaceRefusal;

pub(super) const RESULTS: &str = "api/lab_results.json";
pub(super) const PANELS: &str = "api/lab_panels.json";
/// The first found is read
const CCDS: [&str; 2] = ["carespace_ccd_full.xml", "carespace_ccd.xml"];

pub(super) fn refused(why: CarespaceRefusal) -> Stop {
    Refusal::Carespace(why).into()
}

/// The folders ("" or "x/") that hold both JSON files, and the paths of all the upload's files
pub(super) struct Roots<'a> {
    paths: HashSet<&'a str>,
    roots: BTreeSet<&'a str>,
}

impl<'a> Roots<'a> {
    pub fn of(files: &'a Files) -> Roots<'a> {
        let paths: HashSet<&str> = files.iter().map(|(rel, _)| rel.as_str()).collect();
        let roots = paths
            .iter()
            .filter_map(|path| path.strip_suffix(RESULTS))
            .filter(|root| root.is_empty() || root.ends_with('/'))
            .filter(|root| paths.contains(format!("{root}{PANELS}").as_str()))
            .collect();
        Roots { paths, roots }
    }

    /// The export that is read: the one nearest the top
    pub fn first(&self) -> Option<&'a str> {
        let depth = |root: &str| root.matches('/').count();
        self.roots
            .iter()
            .copied()
            .min_by(|a, b| depth(a).cmp(&depth(b)).then(a.cmp(b)))
    }

    /// The C-CDA of the export at `root`
    pub fn ccd(&self, root: &str) -> Option<String> {
        CCDS.iter()
            .map(|name| format!("{root}{name}"))
            .find(|rel| self.paths.contains(rel.as_str()))
    }

    /// Each export with the files of its own, each file with the nearest folder above it
    pub fn exports(&self, files: &Files, b: &mut Budget) -> Result<Exports, Stop> {
        let longest = self.roots.iter().map(|root| root.len()).max().unwrap_or(0);
        for (rel, _) in files.iter() {
            // each folder above the file that may be an export's is looked up
            let folders = rel.bytes().take(longest).filter(|&c| c == b'/').count();
            b.cells((1 + folders) * (1 + rel.len().min(longest) / 64))?;
            b.hold(2 * size_of::<Rel>() + rel.len())?;
        }
        let of = under(files.iter().map(|(rel, _)| rel), &self.roots, |_, below| {
            below.starts_with("api/") || below.starts_with("documents/") || CCDS.contains(&below)
        });
        Ok(of
            .into_iter()
            .map(|(root, files)| (root, files.into_iter().collect()))
            .collect())
    }

    /// The files of the export at `root`
    pub fn reads(&self, files: &Files, root: &str, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
        let exports = self.exports(files, b)?;
        let own = exports.into_iter().find(|(of, _)| of == root);
        Ok(own.map_or_else(Vec::new, |(_, files)| files))
    }
}

/// Whether a file of the export at `root` isn't one with records that is read
pub(super) fn beside(rel: &str, root: &str) -> bool {
    let below = rel.get(root.len()..).unwrap_or_default();
    let lowered = pycompat::text::lower(rel);
    !CCDS.contains(&below) && !lowered.ends_with(".csv") && !lowered.ends_with(".tsv")
}

/// The objects in the "data" list of one of the JSON files, and what their value holds in `b`
pub(super) fn rows(files: &Files, rel: &Rel, b: &mut Budget) -> Result<(Vec<Object>, usize), Stop> {
    let file = files.get(rel).ok_or(Stop::Unreadable)?;
    let raw = whole(file)?;
    // the estimate first: it is of the whole file, and its words come before those of its size
    let most_bytes = b.limits().json_estimate;
    b.estimate_alone(json::cost(&raw)).map_err(|_| {
        Stop::Refused(Refusal::Json(JsonRefusal::TooLarge {
            rel: rel.clone(),
            most_bytes,
        }))
    })?;
    if raw.len() > MAX_BYTES {
        return Err(refused(CarespaceRefusal::TooLarge { rel: rel.clone() }));
    }
    b.hold(raw.len())?;
    let not_json = || refused(CarespaceRefusal::NotJson { rel: rel.clone() });
    let before = b.held();
    let text = codec::utf8_sig(&raw).map_err(|_| not_json())?;
    let loaded = match json::loads(rel, text, NonFinite::Keep, Floats::Plain, b) {
        Ok(loaded) => loaded,
        Err(Stop::Refused(Refusal::Json(why))) if !matches!(why, JsonRefusal::TooDeep { .. }) => {
            return Err(not_json());
        }
        Err(stop) => return Err(stop),
    };
    let held = usize::try_from(b.held().saturating_sub(before)).unwrap_or(usize::MAX);
    b.release(raw.len());
    let mut data = None;
    if let Value::Object(mut document) = loaded.value {
        data = document
            .get_mut("data")
            .map(|data| std::mem::replace(data, Value::Null));
    }
    let Some(Value::Array(items)) = data else {
        return Err(refused(CarespaceRefusal::NoData { rel: rel.clone() }));
    };
    let rows = items
        .into_iter()
        .filter_map(|item| match item {
            Value::Object(row) => Some(row),
            _ => None,
        })
        .collect();
    Ok((rows, held))
}

/// The organisation the export names: its custodian's, else its author's
pub(super) fn organisation(page: &Page, b: &mut Budget) -> Result<Option<String>, Stop> {
    let paths = [
        [
            "custodian",
            "assignedCustodian",
            "representedCustodianOrganization",
            "name",
        ]
        .as_slice(),
        [
            "author",
            "assignedAuthor",
            "representedOrganization",
            "name",
        ]
        .as_slice(),
    ];
    for path in paths {
        if let Some(name) = first(page.root, path) {
            let name = words(name, b)?;
            if !name.is_empty() {
                return Ok(Some(name));
            }
        }
    }
    Ok(None)
}

/// What is done with the cells of a row that are wanted
pub(super) type Row<'f, const N: usize> =
    dyn FnMut([Option<String>; N], &mut Budget) -> Result<(), Stop> + 'f;

/// The rows of the table of the first section titled `title`, which is given in capitals: of each row, the cells under
/// the headers `wanted`, none where the row or the table hasn't one
pub(super) fn table<const N: usize>(
    page: &Page,
    title: &str,
    wanted: [&str; N],
    b: &mut Budget,
    each: &mut Row<N>,
) -> Result<(), Stop> {
    for section in page.root.iter().filter(|el| named(*el, "section")) {
        let written = first(section, &["title"]).map(|t| t.text());
        let Some(written) = written else {
            continue;
        };
        b.cells(1 + written.len() / 64)?;
        if upper(strip(written)) != title {
            continue;
        }
        let found = kids(section, "text")
            .flat_map(|text| text.iter().skip(1))
            .find(|el| named(*el, "table"));
        let Some(found) = found else {
            return Ok(());
        };
        return read_rows(found, wanted, b, each);
    }
    Ok(())
}

fn read_rows<const N: usize>(
    table: Element,
    wanted: [&str; N],
    b: &mut Budget,
    each: &mut Row<N>,
) -> Result<(), Stop> {
    b.cells(table.size())?;
    // the places of the headers with each wanted name, in order
    let mut places: [Vec<usize>; N] = std::array::from_fn(|_| Vec::new());
    for (at, header) in table.iter().filter(|el| named(*el, "th")).enumerate() {
        let header = words(header, b)?;
        for (name, places) in wanted.iter().zip(places.iter_mut()) {
            if header == *name {
                b.hold(2 * size_of::<usize>())?;
                places.push(at);
            }
        }
    }
    for row in table.iter().filter(|el| named(*el, "tr")) {
        let cells: Vec<Element> = kids(row, "td").collect();
        if cells.is_empty() {
            continue;
        }
        let mut out: [Option<String>; N] = std::array::from_fn(|_| None);
        for (cell, places) in out.iter_mut().zip(places.iter()) {
            // of two columns of one name, the later one the row reaches
            let reached = places.partition_point(|&at| at < cells.len());
            let at = reached.checked_sub(1).and_then(|last| places.get(last));
            if let Some(&td) = at.and_then(|&at| cells.get(at)) {
                *cell = Some(words(td, b)?);
            }
        }
        each(out, b)?;
    }
    for places in places {
        b.release(places.len() * 2 * size_of::<usize>());
    }
    Ok(())
}
