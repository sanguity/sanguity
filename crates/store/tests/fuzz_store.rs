//! The data store's fuzz targets' functions (`crates/fuzz/src/store.rs`), each over a few hundred generated inputs on
//! the ordinary toolchain. `vault/tests/fuzz_targets.rs` holds the targets' files and places to the list

use std::path::Path;

use store::error::StoreError;
use store::gate::enter;
use store::open::{Options, Store};
use store::schema::Version;
use vault::key::Keyring;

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

#[test]
fn rows_are_read_and_changed_as_stored() -> Result<(), Box<dyn std::error::Error>> {
    use store::raw::{self, Cell, Change};

    let folder = Path::new(env!("CARGO_TARGET_TMPDIR")).join("raw_rows");
    if folder.exists() {
        std::fs::remove_dir_all(&folder)?;
    }
    std::fs::create_dir_all(&folder)?;
    let keys = Keyring::parse(&std::fs::read(
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/data/recorded/key"),
    )?)?;
    let passed = enter(&folder, None).map_err(StoreError::from)?;
    let store = Store::open(passed, keys, Options::server(0, Version::FIRST))?;
    let cells = |cells: &[(&str, Cell)]| -> raw::Cells {
        cells
            .iter()
            .map(|(name, cell)| ((*name).to_owned(), cell.clone()))
            .collect()
    };
    let named = |name: &str| Cell::Text(name.to_owned());
    // the child first: what it points at is asked once both are in
    let row = Change::Insert {
        table: "imports".to_owned(),
        cells: cells(&[
            ("id", Cell::Int(1)),
            ("profile_id", Cell::Int(1)),
            ("at", Cell::Int(0)),
            ("origin", named("dataset")),
            ("format", named("a")),
        ]),
    };
    let parent = Change::Insert {
        table: "profiles".to_owned(),
        cells: cells(&[
            ("id", Cell::Int(1)),
            ("name", named("Fictional")),
            ("created", Cell::Int(0)),
        ]),
    };
    raw::change(&store, &[row, parent])?;
    let update = Change::Update {
        table: "profiles".to_owned(),
        key: cells(&[("id", Cell::Int(1))]),
        cells: cells(&[("name", named("Made up")), ("uid", Cell::Null)]),
    };
    raw::change(&store, &[update])?;
    let of = |table: &str| -> Result<Vec<raw::Cells>, StoreError> {
        let tables = raw::read(&store)?;
        let found = tables.into_iter().find(|(name, _)| name == table);
        Ok(found.map_or_else(Vec::new, |(_, rows)| rows))
    };
    let profiles = of("profiles")?;
    let name = profiles
        .first()
        .and_then(|row| row.iter().find(|(column, _)| column == "name"));
    assert_eq!(name.map(|(_, cell)| cell), Some(&named("Made up")));
    assert_eq!(of("imports")?.len(), 1);
    let delete = Change::Delete {
        table: "imports".to_owned(),
        key: cells(&[("id", Cell::Int(1)), ("name", Cell::Null)]),
    };
    raw::change(&store, std::slice::from_ref(&delete))?;
    assert!(of("imports")?.is_empty());
    // a change that meets no row is said, and nothing of its write is kept
    let renamed = Change::Update {
        table: "profiles".to_owned(),
        key: cells(&[("id", Cell::Int(1))]),
        cells: cells(&[("name", named("Other"))]),
    };
    assert!(raw::change(&store, &[renamed, delete]).is_err());
    let profiles = of("profiles")?;
    let name = profiles
        .first()
        .and_then(|row| row.iter().find(|(column, _)| column == "name"));
    assert_eq!(name.map(|(_, cell)| cell), Some(&named("Made up")));
    Ok(())
}
