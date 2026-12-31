//! What `sealed` writes to a writer that counts, fails or takes part at a time

use std::cell::Cell;
use std::io::{self, ErrorKind, Write};
use std::rc::Rc;

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use sha2::{Digest, Sha256};

use super::{CHUNK, Opener, sealed};
use crate::error::VaultError;
use crate::key::{DataKey, Keyring};

/// The made-up key: bytes 0 to 31
fn current_bytes() -> [u8; 32] {
    let mut bytes = [0; 32];
    for (byte, n) in bytes.iter_mut().zip(0..) {
        *byte = n;
    }
    bytes
}

fn current() -> DataKey {
    DataKey::from_bytes(current_bytes())
}

fn ring() -> Result<Keyring, VaultError> {
    Keyring::handed_over(vec![current()])
}

/// A stream of `plain`, put together here as the format says it, with a prefix the test chooses: the vault takes none
fn built(key: &[u8; 32], prefix: &[u8], chunk: usize, plain: &[u8]) -> Option<Vec<u8>> {
    let size = u32::try_from(chunk).ok()?.to_be_bytes();
    let id = Sha256::digest(key);
    let head = [b"SGS1".as_slice(), id.get(..4)?, prefix, &size].concat();
    let cipher = Aes256Gcm::new(&(*key).into());
    let pieces: Vec<&[u8]> = if plain.is_empty() {
        vec![plain]
    } else {
        plain.chunks(chunk).collect()
    };
    let mut out = head.clone();
    for (n, piece) in pieces.iter().enumerate() {
        let last = u8::from(n + 1 == pieces.len());
        let number = u32::try_from(n).ok()?.to_be_bytes();
        let nonce: [u8; 12] = [prefix, &number, &[last]].concat().try_into().ok()?;
        let with_head = Payload {
            msg: piece,
            aad: &head,
        };
        out.extend(cipher.encrypt(&Nonce::from(nonce), with_head).ok()?);
    }
    Some(out)
}

/// Every chunk an opener gives, joined, and how it ends
fn opened(ring: &Keyring, sealed: &[u8]) -> (Vec<u8>, Result<(), VaultError>) {
    let mut got = Vec::new();
    let end = Opener::new(sealed, ring).and_then(|mut opener| {
        while let Some(chunk) = opener.next_chunk()? {
            got.extend_from_slice(chunk);
        }
        Ok(())
    });
    (got, end)
}

/// What a writer was given: how much, and the most in one call
#[derive(Clone, Default)]
struct Watched {
    total: Rc<Cell<usize>>,
    largest: Rc<Cell<usize>>,
}

impl Write for Watched {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.total.set(self.total.get() + data.len());
        self.largest.set(self.largest.get().max(data.len()));
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Writing: all but the last chunk's worth is written out, however much is given at once
#[test]
fn a_sealer_holds_one_chunk() {
    let out = Watched::default();
    let mut given = 0;
    sealed(out.clone(), &current(), |to| {
        for length in [3 * CHUNK + 5, CHUNK - 5, 1, CHUNK, 2] {
            to.write(&vec![1; length])?;
            given += length;
            let whole = (given - 1) / CHUNK;
            assert_eq!(out.total.get(), 19 + whole * (CHUNK + 16), "after {given}");
        }
        Ok::<(), VaultError>(())
    })
    .unwrap();
    assert_eq!(out.total.get(), 19 + given + (given - 1) / CHUNK * 16 + 16);
    assert_eq!(out.largest.get(), CHUNK + 16);
}

/// Fails its `fail`th call, and takes everything before and after it
struct Failing {
    calls: usize,
    fail: usize,
    total: Rc<Cell<usize>>,
}

impl Write for Failing {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.calls += 1;
        if self.calls == self.fail {
            return Err(ErrorKind::StorageFull.into());
        }
        self.total.set(self.total.get() + data.len());
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// After a failed write nothing more is sealed: a chunk would be sealed again under the same nonce, or one left out
#[test]
fn a_failed_write_stops_the_sealer() {
    let full = VaultError::Io(ErrorKind::StorageFull);
    let failing = |fail| Failing {
        calls: 0,
        fail,
        total: Rc::default(),
    };
    let mut asked = false;
    let ended = sealed(failing(1), &current(), |_| {
        asked = true;
        Ok::<(), VaultError>(())
    });
    assert_eq!(ended.err(), Some(full));
    assert!(!asked, "nothing to fill where the head isn't written");

    let out = failing(2);
    let total = Rc::clone(&out.total);
    let ended = sealed(out, &current(), |to| {
        assert_eq!(to.write(&vec![1; 3 * CHUNK]), Err(full));
        assert_eq!(to.write(b"more"), Err(full));
        assert_eq!(to.write(&vec![1; 2 * CHUNK]), Err(full));
        Ok::<(), VaultError>(())
    });
    // the closure passed over the error, which is given all the same
    assert_eq!(ended.err(), Some(full));
    assert_eq!(total.get(), 19);

    // at the last chunk
    let ended = sealed(failing(2), &current(), |to| to.write(b"made up"));
    assert_eq!(ended.err(), Some(full));
}

/// A stream is finished where the closure succeeds, and only there
#[test]
fn a_stream_left_by_a_failed_closure_is_not_whole() {
    let ring = ring().unwrap();
    let failed = VaultError::Io(ErrorKind::UnexpectedEof);
    for length in [0, 7, CHUNK, CHUNK + 1, 2 * CHUNK] {
        let mut out = Vec::new();
        let ended = sealed(&mut out, &current(), |to| {
            to.write(&vec![1; length])?;
            Err(failed)
        });
        assert_eq!(ended.err(), Some(failed));
        assert!(out.starts_with(b"SGS1"), "{length}");
        assert_eq!(opened(&ring, &out).1, Err(VaultError::Damaged), "{length}");
    }
}

#[test]
fn a_new_prefix_each_time() {
    let heads: std::collections::HashSet<Vec<u8>> = (0..1000)
        .map(|_| {
            let stream = sealed(Vec::new(), &current(), |to| {
                to.write(b"made up")?;
                Ok::<(), VaultError>(())
            })
            .unwrap();
            assert_eq!(stream.len(), 19 + 7 + 16);
            assert_eq!(stream[4..8], current().id().0);
            assert_eq!(stream[15..19], (1u32 << 20).to_be_bytes());
            stream[8..15].to_vec()
        })
        .collect();
    assert_eq!(heads.len(), 1000);
}

/// Takes at most `most` bytes a call, and is interrupted before every other one
struct Sparing {
    taken: Vec<u8>,
    most: usize,
    interrupt: bool,
}

impl Write for Sparing {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.interrupt = !self.interrupt;
        if self.interrupt {
            return Err(ErrorKind::Interrupted.into());
        }
        let count = data.len().min(self.most);
        self.taken.extend(data.iter().take(count));
        Ok(count)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[test]
fn a_writer_that_takes_part_at_a_time_gets_the_whole_stream() {
    for (length, most) in [(0, 1), (40, 1), (40, 7), (CHUNK + 5, 4099)] {
        let plain = vec![9; length];
        let out = Sparing {
            taken: Vec::new(),
            most,
            interrupt: false,
        };
        let out = sealed(out, &current(), |to| to.write(&plain)).unwrap();
        let taken = out.taken;
        let prefix = taken.get(8..15).unwrap_or_default();
        let whole = built(&current_bytes(), prefix, CHUNK, &plain);
        assert!(whole == Some(taken), "{length} bytes, {most} a call");
    }
}

/// Counts the bytes it holds at each flush, or fails there
struct Flushed {
    total: usize,
    at: Rc<Cell<Vec<usize>>>,
    fail: bool,
}

impl Write for Flushed {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.total += data.len();
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        let mut at = self.at.take();
        at.push(self.total);
        self.at.set(at);
        if self.fail {
            return Err(ErrorKind::StorageFull.into());
        }
        Ok(())
    }
}

#[test]
fn finish_flushes_once_and_after_the_last_chunk() {
    for fail in [false, true] {
        let at: Rc<Cell<Vec<usize>>> = Rc::default();
        let out = Flushed {
            total: 0,
            at: Rc::clone(&at),
            fail,
        };
        let ended = sealed(out, &current(), |to| to.write(b"made up"));
        let end = ended.map(|_| ());
        let full = Err(VaultError::Io(ErrorKind::StorageFull));
        assert_eq!(end, if fail { full } else { Ok(()) });
        assert_eq!(at.take(), [19 + 7 + 16]);
    }
}
