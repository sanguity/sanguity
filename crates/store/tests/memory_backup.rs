//! A backup is made a piece at a time: what it takes in memory does not grow with what it holds

mod measured;

use std::error::Error;
use std::fs::{self, File};
use std::io::Write as _;
use std::path::Path;

use store::backup::Now;
use store::backup::create::{What, create};
use store::backup::read::Limits;

use measured::{measured, new_install};

const MB: u64 = 1 << 20;

/// A file of `megabytes` that don't compress, written a piece at a time so that none of it stays held
fn noise(path: &Path, megabytes: u64, mut state: u64) -> Result<(), Box<dyn Error>> {
    let mut file = File::create(path)?;
    let mut piece = vec![0; 1 << 16];
    for _ in 0..megabytes * 16 {
        for eight in piece.as_chunks_mut::<8>().0 {
            // xorshift
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            *eight = state.to_le_bytes();
        }
        file.write_all(&piece)?;
    }
    Ok(())
}

#[test]
fn a_backup_of_2_gb_needs_under_64_mb() -> Result<(), Box<dyn Error>> {
    let (data, store) = new_install("memory_backup")?;
    // 32 files of 64 MB that take no room on the disk: all zeros
    for upload in 0..32 {
        let folder = data.join(format!("profiles/1/uploads/{upload}"));
        fs::create_dir_all(&folder)?;
        File::create(folder.join("made-up"))?.set_len(64 * MB)?;
    }
    // and 80 MB that the archive can't make smaller: an archive held in memory would be over the limit too
    for upload in 32..34 {
        let folder = data.join(format!("profiles/1/uploads/{upload}"));
        fs::create_dir_all(&folder)?;
        noise(&folder.join("made-up"), 40, upload)?;
    }
    let to = data.join("backups");
    let now = Now {
        at: 1_794_744_000,
        offset: 0,
    };
    let (made, peak, _) = measured(|| {
        Ok(create(
            &store,
            store.folder(),
            &to,
            &What::default(),
            now,
            &Limits::server(),
            &mut |_, _| {},
        )?)
    })?;
    // all of it went in
    assert_eq!(made.plain, 34);
    assert!(
        made.bytes > 64 * MB,
        "the archive is {} MB",
        made.bytes / MB
    );
    assert!(made.lacks == Default::default());
    assert!(peak < 64 * MB, "{} MB", peak / MB);
    fs::remove_dir_all(&data)?;
    Ok(())
}
