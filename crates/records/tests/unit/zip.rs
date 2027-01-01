//! What of the zip writer only the crate sees: the list at the end for places and sizes too large to write out

use pycompat::date::{Date, DateTime};

use super::{LIMIT, Listed, ZipOut, may_pack_past_limit};

fn number(bytes: &[u8], at: usize, wide: usize) -> u64 {
    let mut out = [0; 8];
    out[..wide].copy_from_slice(&bytes[at..at + wide]);
    u64::from_le_bytes(out)
}

/// A line of the list as it would be after a file of this size, packed size and place
fn listed(size: u64, packed: u64, at: u64) -> Listed {
    Listed {
        name: (*b"a").into(),
        flags: 8,
        method: 8,
        time: 0,
        date: 0,
        crc: 0,
        size,
        packed,
        at,
        version: 20,
    }
}

#[test]
fn the_list_puts_what_is_too_large_in_zip64s_field() {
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
    let past = LIMIT + 1;
    let mut zip = ZipOut::new(Vec::new(), stamp);
    zip.out.at = past + 100;
    zip.files = vec![listed(past, 5, 0), listed(3, 4, past)];
    let list = zip.finish().unwrap();

    // both sizes, the unpacked one first, although only that one is too large
    let first = &list[..46 + 1 + 20];
    assert_eq!(first[4..8], [45, 3, 45, 0]);
    assert_eq!(number(first, 20, 4), u64::from(u32::MAX));
    assert_eq!(number(first, 24, 4), u64::from(u32::MAX));
    assert_eq!(number(first, 30, 2), 20);
    assert_eq!(number(first, 42, 4), 0);
    assert_eq!(first[47..51], [1, 0, 16, 0]);
    assert_eq!((number(first, 51, 8), number(first, 59, 8)), (past, 5));

    // a file of the plain version, too far in
    let second = &list[67..67 + 46 + 1 + 12];
    assert_eq!(second[..4], *b"PK\x01\x02");
    assert_eq!(second[4..8], [45, 3, 45, 0]);
    assert_eq!((number(second, 20, 4), number(second, 24, 4)), (4, 3));
    assert_eq!(number(second, 30, 2), 12);
    assert_eq!(number(second, 42, 4), u64::from(u32::MAX));
    assert_eq!(second[47..51], [1, 0, 8, 0]);
    assert_eq!(number(second, 51, 8), past);
    assert_eq!(list[126..130], *b"PK\x06\x06");
}

#[test]
fn a_twentieth_is_allowed_for_packing() {
    assert!(!may_pack_past_limit(2_045_222_520));
    assert!(may_pack_past_limit(2_045_222_521));
}
