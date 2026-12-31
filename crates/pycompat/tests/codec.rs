//! The codecs: against what Python decodes (`python3 tools/pycompat_data.py codec`), and its words by hand.

mod quoted;

use proptest::prelude::*;
use pycompat::codec::{cp1252_replace, utf8_sig, utf8_sig_cut, utf16, utf16_cut};
use quoted::unquoted;

const TABLE: &str = include_str!("data/codec.tsv");

fn bytes(hex: &str) -> Option<Vec<u8>> {
    (0..hex.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(hex.get(at..at + 2)?, 16).ok())
        .collect()
}

/// ("text", what it is) or ("error", why not); None for a codec there isn't
fn decoded(codec: &str, raw: &[u8]) -> Option<(&'static str, String)> {
    let result = match codec {
        "utf-8-sig" => utf8_sig(raw).map(str::to_owned),
        "cp1252" => Ok(cp1252_replace(raw)),
        "utf-16" => utf16(raw),
        "utf-8-sig cut" => utf8_sig_cut(raw).map(str::to_owned),
        "utf-16 cut" => utf16_cut(raw),
        _ => return None,
    };
    Some(match result {
        Ok(text) => ("text", text),
        Err(e) => ("error", e.said().to_owned()),
    })
}

#[test]
fn decoding_matches_python() {
    let mut rows = 0;
    for line in TABLE.lines() {
        let [codec, hex, kind, said] = line.split('\t').collect::<Vec<_>>()[..] else {
            panic!("row {}: not four cells", rows + 1);
        };
        let (rust_kind, rust) = decoded(codec, &bytes(hex).unwrap()).unwrap();
        assert_eq!(
            (rust_kind, rust),
            (kind, unquoted(said).unwrap()),
            "row {}: {codec} {hex}",
            rows + 1
        );
        rows += 1;
    }
    assert!(rows > 4000, "only {rows} rows");
}

#[test]
fn the_start_of_a_mark_is_no_text() {
    for raw in [&b""[..], b"\xef", b"\xef\xbb", b"\xef\xbb\xbf"] {
        assert_eq!(utf8_sig(raw), Ok(""), "{raw:?}");
        assert_eq!(utf8_sig_cut(raw), Ok(""), "{raw:?}");
    }
}

#[test]
fn a_cut_character_is_left_out() {
    for raw in [&b"a\xc3"[..], b"a\xe2\x82", b"a\xed\xa0", b"a\xed\xbf"] {
        assert_eq!(utf8_sig_cut(raw), Ok("a"), "{raw:?}");
        assert!(utf8_sig(raw).is_err(), "{raw:?}");
    }
    for raw in [&b"\xe0\x80"[..], b"\xf4\x90", b"\xed\xa0\x80"] {
        assert!(utf8_sig_cut(raw).is_err(), "{raw:?}");
    }
    assert_eq!(utf16_cut(b"\xff\xfea\x00\x00\xd8A"), Ok("a".to_owned()));
    for raw in [&b"\xff\xfe\x00\xdc"[..], b"\xff\xfe\x00\xd8\x00\xd8"] {
        assert_eq!(utf16_cut(raw), utf16(raw), "{raw:?}");
        assert!(utf16_cut(raw).is_err(), "{raw:?}");
    }
}

#[test]
fn utf16_says_pythons_words() {
    let said = |raw: &[u8]| utf16(raw).unwrap_err().said().to_owned();
    assert_eq!(
        said(b"\xff\xfe\x00\xd8A\x00"),
        "'utf-16-le' codec can't decode bytes in position 2-3: illegal UTF-16 surrogate"
    );
    assert_eq!(
        said(b"\xfe\xff\xd8\x00"),
        "'utf-16-be' codec can't decode bytes in position 2-3: unexpected end of data"
    );
    assert_eq!(
        said(b"\xff\xfea\x00b"),
        "'utf-16-le' codec can't decode byte 0x62 in position 4: truncated data"
    );
    assert_eq!(
        said(b"\xff\xfe\x00\xdc"),
        "'utf-16-le' codec can't decode bytes in position 2-3: illegal encoding"
    );
}

proptest! {
    #[test]
    fn any_bytes_decode_or_say_why(raw in prop::collection::vec(any::<u8>(), 0..64)) {
        prop_assert_eq!(cp1252_replace(&raw).chars().count(), raw.len());
        match utf8_sig(&raw) {
            Ok(text) => prop_assert!(raw.ends_with(text.as_bytes())),
            Err(e) => prop_assert!(e.said().starts_with("'utf-8' codec can't decode byte")),
        }
        if let Err(e) = utf16(&raw) {
            prop_assert!(e.said().starts_with("'utf-16-"));
        }
        // what reads whole reads the same cut, but for nothing
        if let Ok(text) = utf8_sig(&raw) {
            prop_assert_eq!(utf8_sig_cut(&raw), Ok(text));
        }
        if let Ok(text) = utf16(&raw) {
            prop_assert_eq!(utf16_cut(&raw), Ok(text));
        }
    }
}
