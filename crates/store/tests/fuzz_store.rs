//! The data store's fuzz targets' functions (`crates/fuzz/src/store.rs`), each over a few hundred generated inputs on
//! the ordinary toolchain. `vault/tests/fuzz_targets.rs` holds the targets' files and places to the list

#[path = "../../fuzz/src/store.rs"]
mod targets;

/// Numbers that look random and are the same in every run (xorshift)
struct Numbers(u64);

impl Numbers {
    fn below(&mut self, bound: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        usize::try_from(self.0 % u64::try_from(bound).unwrap_or(1)).unwrap_or(0)
    }

    fn byte(&mut self) -> u8 {
        u8::try_from(self.below(256)).unwrap_or(0)
    }
}

/// `chosen` bytes a target chooses what it does by, then random bytes, or some of its pieces
fn generated(run: fn(&[u8]) -> bool, chosen: usize, pieces: &[&str]) {
    let mut numbers = Numbers(0x5347_6675_7a7a_0001);
    let mut read = usize::from(run(&[]));
    for number in 0..400 {
        let mut input: Vec<u8> = (0..chosen).map(|_| numbers.byte()).collect();
        if number % 4 == 1 {
            // one whole piece
            input.extend_from_slice(
                pieces
                    .get(numbers.below(pieces.len()))
                    .map_or(b"", |piece| piece.as_bytes()),
            );
        } else if number % 3 == 0 {
            let length = numbers.below(200);
            input.extend((0..length).map(|_| numbers.byte()));
        } else {
            for _ in 0..numbers.below(12) {
                if let Some(piece) = pieces.get(numbers.below(pieces.len())) {
                    input.extend_from_slice(piece.as_bytes());
                }
            }
        }
        read += usize::from(run(&input));
    }
    assert!(read > 0, "no input was read");
}

/// As [`generated`], for a target that restores: a backup got all the way in, a profile's file with it
fn restoring(run: fn(&[u8]) -> bool, pieces: &[&str]) {
    generated(run, 1, pieces);
    assert!(targets::swapped() > 0, "no backup was swapped in");
}

#[test]
fn archive() {
    restoring(
        targets::archive,
        &[
            "\u{1f}\u{8b}",
            "sanguity.db",
            "\0",
            "\u{1}",
            "\u{5}",
            "a",
            "@",
            "0",
        ],
    );
}

#[test]
fn manifest() {
    restoring(
        targets::manifest,
        &[
            "{",
            "}",
            ",",
            "\"schema\":78",
            "\"schema\":79",
            "\"format\":2",
            "\"files\":{}",
            "\"times\":{\"build/a\":1}",
            "\"watch\":{\"1\":{\"uploads\":1}}",
            "\"counts\":null",
            // whole objects, laid over a good manifest as they are
            "{\"times\":{\"profiles/1/a\":1}}",
            "{\"counts\":null}",
            "{\"schema\":79}",
            "{\"files\":{}}",
            "{\"watch\":{\"1\":{\"uploads\":1}}}",
        ],
    );
    let (laid, swapped) = targets::laid();
    assert!(laid > 0, "no input was laid over the manifest");
    assert!(swapped > 0, "none that was laid over was swapped in");
}

#[test]
fn under_way() {
    generated(
        targets::under_way,
        1,
        &[
            "{\"aside\":\"before-restore-20261115-120000\",",
            "\"existed\":[\"sanguity.db\"],",
            "\"moved\":[]",
            "\"moved\":[\"sanguity.db\",\"profiles\"]",
            ",",
            "\"done\":true",
            "\"done\":false",
            "\"aside\":\"../kept\",",
            "\"staged\":true",
            "}",
            // whole notes
            "{\"aside\":\"before-restore-20261115-120000\",\"existed\":[\"sanguity.db\"],\"moved\":[]}",
            "{\"aside\":\"before-restore-20261115-120000\",\"existed\":[\"profiles\"],\"moved\":[\"profiles\"],\"done\":false}",
        ],
    );
}

#[test]
fn row_bodies() {
    generated(
        targets::row_bodies,
        2,
        &[
            "[1,\"a\"]",
            "{\"a\":[1.5,null]}",
            "\"made up\"",
            "{",
            "}",
            "[",
            "]",
            "\"a\"",
            ":",
            ",",
            "1",
            "2.50",
            "1e999",
            "null",
            "\"\\ud800\"",
            "enc:1:",
        ],
    );
    targets::done();
}
