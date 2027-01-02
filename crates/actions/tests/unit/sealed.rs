//! An upload's sealed file, read in place

use std::fs;
use std::io::Read;
use std::path::PathBuf;
use std::thread;

use records::import::{Open, OpenError};
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::stream::{CHUNK, write_stream};

use super::SealedFile;
use crate::common::Made;
use crate::common::desk::scratch;

fn ring() -> Made<Keyring> {
    Ok(Keyring::handed_over(vec![DataKey::from_bytes([7; 32])])?)
}

/// A made-up sealed file of `length` bytes, and what is in it
fn sealed(test: &str, length: usize) -> Made<(PathBuf, Vec<u8>)> {
    let path = scratch(test)?.join("made-up");
    let plain: Vec<u8> = (0..=250).cycle().take(length).collect();
    write_stream::<VaultError>(&path, &ring()?, |to| to.write(&plain))?;
    Ok((path, plain))
}

#[test]
fn a_sealed_file_is_read_at_any_place() -> Made<()> {
    let (path, plain) = sealed("sealed-any-place", 3 * CHUNK + 100)?;
    let file = SealedFile::open(&path, &ring()?, plain.len() as u64)?;
    assert_eq!(file.size(), Ok(plain.len() as u64));
    // within a chunk, across two and three, back again, to the end and past it
    for (at, length) in [
        (0, 10),
        (CHUNK - 3, 6),
        (2 * CHUNK, CHUNK + 100),
        (CHUNK - 1, CHUNK + 2),
        (5, 5),
        (plain.len() - 2, 10),
        (plain.len(), 4),
        (plain.len() + CHUNK, 4),
    ] {
        let mut got = vec![0; length];
        let count = file.read_at(at as u64, &mut got);
        let from = at.min(plain.len());
        let expected = &plain[from..plain.len().min(at + length)];
        assert_eq!(count, Ok(expected.len()), "{at} {length}");
        assert!(&got[..expected.len()] == expected, "{at} {length}");
    }
    let mut whole = Vec::new();
    file.open()
        .map_err(|error| format!("{error:?}"))?
        .read_to_end(&mut whole)?;
    assert!(whole == plain);
    thread::scope(|scope| {
        for n in 0..4 {
            let (file, plain) = (&file, &plain);
            scope.spawn(move || {
                let mut got = [0; 100];
                for at in (n * 7..plain.len() - 100).step_by(CHUNK / 3) {
                    assert_eq!(file.read_at(at as u64, &mut got), Ok(100));
                    assert!(got == plain[at..at + 100]);
                }
            });
        }
    });
    Ok(())
}

#[test]
fn a_file_of_another_length_or_cut_short_is_refused() -> Made<()> {
    let (path, plain) = sealed("sealed-length", CHUNK + 100)?;
    let bytes = plain.len() as u64;
    assert!(SealedFile::open(&path, &ring()?, bytes - 1).is_err());
    assert!(SealedFile::open(&path, &ring()?, bytes + 1).is_err());
    let stored = fs::read(&path)?;
    // cut at the end of its first chunk
    fs::write(&path, &stored[..19 + CHUNK + 16])?;
    assert!(SealedFile::open(&path, &ring()?, CHUNK as u64).is_err());
    assert!(SealedFile::open(&path, &ring()?, bytes).is_err());
    Ok(())
}

#[test]
fn a_damaged_part_is_unreadable() -> Made<()> {
    let (path, plain) = sealed("sealed-damaged", 2 * CHUNK + 100)?;
    let mut stored = fs::read(&path)?;
    stored[19 + CHUNK + 16 + 3] ^= 1;
    fs::write(&path, stored)?;
    let file = SealedFile::open(&path, &ring()?, plain.len() as u64)?;
    let mut got = [0; 8];
    assert_eq!(
        file.read_at(CHUNK as u64, &mut got),
        Err(OpenError::Unreadable)
    );
    assert_eq!(file.read_at(0, &mut got), Ok(8));
    let mut whole = Vec::new();
    assert!(
        file.open()
            .map_err(|error| format!("{error:?}"))?
            .read_to_end(&mut whole)
            .is_err()
    );
    Ok(())
}
