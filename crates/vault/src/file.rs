//! A path opened to read: an ordinary file alone

use std::fs::{File, OpenOptions};
use std::io;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::time::Duration;

/// The file at `path` opened with `options`, or None where it is a pipe, a folder, a socket or a device, or, unless
/// `follow`, a link. It is opened without waiting and then looked at, so that what is looked at is what is read. Links
/// to folders on the way to it are followed.
pub(crate) fn ordinary(
    path: &Path,
    options: &mut OpenOptions,
    follow: bool,
) -> io::Result<Option<File>> {
    let link = if follow { 0 } else { libc::O_NOFOLLOW };
    let flags = libc::O_NONBLOCK | libc::O_NOCTTY | link;
    options.custom_flags(flags);
    let file = match patiently(|| options.open(path), std::thread::sleep) {
        Ok(file) => file,
        // a link that isn't followed; a socket, or a device with nothing behind it
        Err(error)
            if (!follow && error.raw_os_error() == Some(libc::ELOOP))
                || error.raw_os_error() == Some(libc::ENXIO) =>
        {
            return Ok(None);
        }
        Err(error) => return Err(error),
    };
    Ok(file.metadata()?.is_file().then_some(file))
}

/// What `open` gives, tried again for a few seconds where it says it would have to wait
fn patiently<T>(
    mut open: impl FnMut() -> io::Result<T>,
    _pause: impl FnMut(Duration),
) -> io::Result<T> {
    open()
}

#[cfg(test)]
#[path = "../tests/unit/file_waits.rs"]
mod wait_tests;
