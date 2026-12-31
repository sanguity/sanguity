//! A holder seen for a moment is not believed: it is let go of in the first pause, so nothing here hangs on timing

use std::error::Error;
use std::fs::{self, File};

use super::{AGAIN, Holder, ask};

#[test]
fn a_holder_is_asked_about_again_before_it_is_believed() -> Result<(), Box<dyn Error>> {
    let folder = std::env::temp_dir().join(format!("store-pause-{}", std::process::id()));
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
        let mut other = Some(held()?);
        let mut pauses = 0;
        let got = ask(&File::open(&path)?, &mut || {
            other.take();
            pauses += 1;
        })?;
        assert_eq!((got, pauses), (None, 1), "{holder:?}");
        // one that stays is believed once it has been asked about again
        let _other = held()?;
        let mut pauses = 0;
        let got = ask(&File::open(&path)?, &mut || pauses += 1)?;
        assert_eq!((got, pauses), (Some(holder), AGAIN), "{holder:?}");
    }
    fs::remove_dir_all(&folder)?;
    Ok(())
}
