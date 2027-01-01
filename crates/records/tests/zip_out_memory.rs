//! What writing a large file into a zip holds, measured by the process's highest resident size, which Linux tells: in
//! a program of its own, so that nothing else is counted.
#![cfg(target_os = "linux")]

use std::fs;
use std::io::{self, Read, Write};

use pycompat::date::{Date, DateTime};
use records::write::zip::{WriteError, ZipOut};

/// Bytes that don't deflate, made as they are read, so that what is packed is as long as what is read
struct Noise(u64);

impl Read for Noise {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        for piece in buf.chunks_mut(8) {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            for (to, byte) in piece.iter_mut().zip(self.0.to_le_bytes()) {
                *to = byte;
            }
        }
        Ok(buf.len())
    }
}

/// Keeps only how much was written
struct Count(u64);

impl Write for Count {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.0 += data.len() as u64;
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// A size of this process in bytes, by its name in /proc/self/status
fn status(name: &str) -> usize {
    let status = fs::read_to_string("/proc/self/status").unwrap_or_default();
    let line = status.lines().find_map(|line| line.strip_prefix(name));
    let kb = line.and_then(|rest| rest.split_ascii_whitespace().next());
    kb.and_then(|kb| kb.parse::<usize>().ok()).unwrap_or(0) * 1024
}

/// Writes a zip of two files of `size` bytes each, and says how long it is
fn write(size: u64) -> Result<u64, WriteError> {
    let stamp = DateTime {
        date: Date {
            year: 2026,
            month: 3,
            day: 4,
        },
        hour: 5,
        minute: 6,
        second: 7,
        micro: 0,
        offset: None,
    };
    let mut zip = ZipOut::new(Count(0), stamp);
    zip.file("stored", false, &mut Noise(1).take(size))?;
    zip.file("packed", true, &mut Noise(2).take(size))?;
    zip.finish().map(|count| count.0)
}

#[test]
fn a_file_is_never_whole_in_memory() {
    // once with little, so that the code and what is taken once are there already
    write(1 << 20).unwrap();
    let before = status("VmRSS:");
    let written = write(200 << 20).unwrap();
    assert!(before > 0);
    let more = status("VmHWM:").saturating_sub(before);
    assert!(written > 400 << 20, "{written}");
    assert!(more < 2 << 20, "{more}");
}
