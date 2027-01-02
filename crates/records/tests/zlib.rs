//! What is packed is what Python's `zlib.compress` makes of it, byte for byte: of the undos 0.4.2 gave as it was
//! recorded, and of texts that take each way zlib has, by the hash of what zlib 1.3 wrote

use std::error::Error;
use std::fs;
use std::path::Path;

use records::write::zlib::{pack, unpack};
use sha2::{Digest, Sha256};

type Done = Result<(), Box<dyn Error>>;

/// Every undo in a recording, the rows it holds packed
fn recorded() -> Result<Vec<Vec<u8>>, Box<dyn Error>> {
    let folder =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/recorded/acts/docs/acts");
    let mut out = Vec::new();
    for case in fs::read_dir(folder)? {
        let acts = fs::read_to_string(case?.path().join("acts.json"))?;
        for said in acts.split('"') {
            let Some((rows, sign)) = said.split_once('.') else {
                continue;
            };
            if !rows.starts_with("eJ") || sign.len() != 64 {
                continue;
            }
            let rows = rows.replace('-', "+").replace('_', "/");
            out.push(vault::base::decode_strict(rows.as_bytes()).ok_or("base64")?);
        }
    }
    out.sort();
    out.dedup();
    Ok(out)
}

#[test]
fn recorded_undos_are_packed_the_same() -> Done {
    let recorded = recorded()?;
    assert!(recorded.len() >= 15, "{}", recorded.len());
    for packed in &recorded {
        let rows = unpack(packed, 1 << 20).ok_or("rows")?;
        assert!(pack(&rows) == *packed, "{}", String::from_utf8_lossy(&rows));
    }
    Ok(())
}

/// The same numbers the hashes below were made of, from a seed
struct Draw(u64);

impl Draw {
    fn next(&mut self) -> usize {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        usize::try_from(self.0 >> 33).unwrap_or_default()
    }

    fn bytes(mut self, n: usize, of: &[u8]) -> Vec<u8> {
        let one = |_| {
            let at = self.next() % of.len();
            of.get(at).copied().unwrap_or_default()
        };
        (0..n).map(one).collect()
    }
}

fn noise(seed: u64, n: usize) -> Vec<u8> {
    let all: Vec<u8> = (0..=255).collect();
    Draw(seed).bytes(n, &all)
}

/// Letters whose counts are Fibonacci's numbers, which would have codes longer than there may be
fn steep() -> Vec<u8> {
    let (mut a, mut b) = (1, 1);
    let mut out = Vec::new();
    for letter in (b'A'..).take(22) {
        out.extend(vec![letter; a]);
        (a, b) = (b, a + b);
    }
    let mut draw = Draw(5);
    for i in (1..out.len()).rev() {
        out.swap(i, draw.next() % (i + 1));
    }
    out
}

fn rows() -> Vec<u8> {
    let row = |i: usize| {
        let of = i * 7919 % 97;
        format!(r#"[{i},{{"filed":[null,true],"from":[null,"Made Lab {of}"]}}],"#)
    };
    let rows: String = (1..=6000).map(row).collect();
    format!("[{rows}").into_bytes()
}

#[test]
fn each_way_zlib_has_is_taken_where_zlib_takes_it() {
    let apart = [b"abc".to_vec(), noise(4, 5000)].concat();
    let near = (8..14)
        .flat_map(|seed| [b"abc".to_vec(), noise(seed, 4093)].concat())
        .collect();
    let some = noise(9, 200);
    let most = some.get(..127).unwrap_or_default();
    let nice = [&some, &b"#"[..], most, b"!", &some, b"?", most, b"-", &some].concat();
    for (name, data, length, hash) in [
        (
            "nothing",
            Vec::new(),
            8,
            "aca503def43dc086a5aaa5c3d6f86bcbbc2aa6a80007ddea4a81bce2b376fceb",
        ),
        (
            "one",
            b"x".to_vec(),
            9,
            "89ae37767e1c0fd466485d9c3997ba1eb7ca7412c8151c058306c4b56ba35ddd",
        ),
        // stored as it is, in several blocks
        (
            "noise",
            noise(1, 70_000),
            70_031,
            "e73ae2a3fae5b653afa3e0c19873e70273ca6ee07eee47a72f80bc1e41128d51",
        ),
        (
            "rows",
            rows(),
            25_415,
            "e2367ce58bc4875fe2ce0f20db4580ced67faeae65107efa175025fc43884315",
        ),
        (
            "a run",
            vec![b'a'; 100_000],
            121,
            "1f6c61f2fcb77bd34683ae7bafa2297c5d720251a2f2b08f1c2eed77c0bfd0f8",
        ),
        (
            "as far back as a match may lie",
            noise(2, 32_506).repeat(3),
            33_656,
            "825b5b1a6c723a9470105507a68baa40fae9e3238fcbfdc8a4914117ae84790a",
        ),
        (
            "one byte farther",
            noise(3, 32_507).repeat(3),
            97_557,
            "f2910c48e2f25daefe05539fed9e7d966569e3a4689aca4cbe26d8633a1a2070",
        ),
        (
            "three bytes too far apart",
            apart.repeat(9),
            5_421,
            "2412f8d723f756fb762198a02c1a47ee6f396e1c43beeb2b6f62ae82acf42296",
        ),
        (
            "three bytes as far apart as they may be",
            near,
            24_592,
            "835091c4ac149a64a1411c8790c489a19dc0e1a363177172ceb6e358745c8d08",
        ),
        (
            "a match that is nearly long enough to look no further",
            nice,
            238,
            "9a9ed055c0fc5b6d30d6e6a73f7e3d47e30f12fae9aaca989f5e1a3ca39f0944",
        ),
        (
            "two letters",
            Draw(6).bytes(90_000, b"ab"),
            14_349,
            "5a4a818578e530e963b7bb3baee5bc69ce28ffbbde8141cac0b1fd2da2795441",
        ),
        (
            "four letters",
            Draw(7).bytes(60_000, b"acgt"),
            17_917,
            "fe8f6eeec9a624d14b8cefb5592eb195207a1666814d8b4617d17ce3d0e2be69",
        ),
        (
            "codes too long",
            steep(),
            18_275,
            "0457cb1953f5a539adb549a96fea217e274d495e396f96ed49f21ae2cc3390da",
        ),
    ] {
        let packed = pack(&data);
        assert_eq!(packed.len(), length, "{name}");
        let found: String = Sha256::digest(&packed)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        assert_eq!(found, hash, "{name}");
        assert!(unpack(&packed, data.len()) == Some(data), "{name}");
    }
}

#[test]
fn no_more_is_unpacked_than_asked_for() {
    let packed = pack(&[b'a'; 1000]);
    assert_eq!(unpack(&packed, 1000).map(|all| all.len()), Some(1000));
    assert_eq!(unpack(&packed, 999), None);
    assert_eq!(unpack(b"not packed", 1000), None);
    assert_eq!(unpack(&[], 1000), None);
    assert_eq!(unpack(&packed[..packed.len() - 5], 1000), None);
}
