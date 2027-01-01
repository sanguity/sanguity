//! What the tests of the record rules share: `mod common;`

pub mod canon;
pub mod recorded;

use recorded::{Case, Folder, World};

/// Reads the helpers' fields, for the programs that don't
fn fields_are_read(case: &Case, folder: &Folder) -> usize {
    case.id.len() + case.folder.as_os_str().len() + folder.held.len()
}

// a test program uses the helpers it needs; naming them all here keeps the others from being reported as unused
const _: fn() = || {
    let _ = (
        canon::dumps,
        canon::summarised,
        canon::Randoms::new,
        canon::Randoms::split,
        canon::Randoms::numbered,
        recorded::repository,
        recorded::cases,
        recorded::cases_from,
        recorded::case,
        recorded::parsed,
        recorded::is_summarised,
        recorded::rows,
        recorded::files,
        recorded::shelf,
        recorded::world,
        recorded::same,
        recorded::same_hashes,
        fields_are_read,
    );
    let _ = (
        Case::text,
        Case::value,
        Case::said,
        Case::random,
        Case::edition,
    );
    let _ = World::ctx;
};
