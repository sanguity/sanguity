//! A holder seen for a moment is not believed: it is let go of in the first pause, so nothing here hangs on timing.
//!
//! Other tests of this binary start processes, and one holds a copy of every file this process has open until it runs
//! its own program: a lock let go of by closing is then still held. So each is let go of by unlocking, which counts for
//! every copy, and a copy is kept here to hold the test to that.

use std::error::Error;
use std::fs::{self, File};
use std::path::Path;

use super::{AGAIN, Holder, ask};

#[test]
fn a_holder_is_asked_about_again_before_it_is_believed() -> Result<(), Box<dyn Error>> {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(format!("../target/tmp/unit-lock-{}", std::process::id()));
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    let path = folder.join("app.lock");
    File::create(&path)?;
    // one open of the file is kept off by another's lock as another process is
    for (shared, holder) in [(false, Holder::Rust), (true, Holder::Python)] {
        let held = || -> std::io::Result<File> {
            let other = File::open(&path)?;
            if shared {
                other.lock_shared()?;
            } else {
                other.lock()?;
            }
            Ok(other)
        };
        // it lets go in the first pause
        let other = held()?;
        let _copy = other.try_clone()?;
        let mut pauses = 0;
        let mut let_go = Ok(());
        let asking = File::open(&path)?;
        let got = ask(&asking, &mut || {
            if pauses == 0 {
                let_go = other.unlock();
            }
            pauses += 1;
        })?;
        let_go?;
        assert_eq!((got, pauses), (None, 1), "{holder:?}");
        asking.unlock()?;
        // one that stays is believed once it has been asked about again
        let stays = held()?;
        let mut pauses = 0;
        let got = ask(&File::open(&path)?, &mut || pauses += 1)?;
        assert_eq!((got, pauses), (Some(holder), AGAIN), "{holder:?}");
        stays.unlock()?;
    }
    fs::remove_dir_all(&folder)?;
    Ok(())
}
