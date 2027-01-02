//! The limits of a key's numbers, and base64 as it is read and written

use super::{Public, b64_read, b64_write, point, rsa};

/// An odd number of exactly `bits` bits
fn odd(bits: usize) -> Vec<u8> {
    let mut number = vec![0_u8; bits.div_ceil(8)];
    if let Some(top) = number.first_mut() {
        *top = 1 << ((bits - 1) % 8);
    }
    if let Some(low) = number.last_mut() {
        *low |= 1;
    }
    number
}

#[test]
fn an_rsa_key_is_from_2048_to_8192_bits() {
    let e = || Some(vec![1, 0, 1]);
    for (bits, taken) in [
        (1024, false),
        (2047, false),
        (2048, true),
        (8192, true),
        (8193, false),
    ] {
        assert_eq!(rsa(Some(odd(bits)), e()).is_some(), taken, "{bits}");
    }
    let mut even = odd(2048);
    if let Some(low) = even.last_mut() {
        *low &= !1;
    }
    assert!(rsa(Some(even), e()).is_none());
    assert!(rsa(None, e()).is_none());
    assert!(rsa(Some(odd(2048)), None).is_none());
    assert!(rsa(Some(Vec::new()), e()).is_none());
}

#[test]
fn an_rsa_exponent_is_odd_from_3_to_33_bits() {
    let taken = |e: u64| rsa(Some(odd(2048)), Some(e.to_be_bytes().to_vec())).is_some();
    assert!(taken(3) && taken(65537) && taken((1 << 33) - 1));
    for e in [0, 1, 2, 4, 65536, (1 << 33) + 1, u64::MAX] {
        assert!(!taken(e), "{e}");
    }
    assert!(rsa(Some(odd(2048)), Some(odd(80))).is_none());
    // the zeros in front say nothing
    let led = rsa(Some([vec![0, 0], odd(2048)].concat()), Some(vec![0, 3]));
    assert!(matches!(led, Some(Public::Rsa { n, e }) if n.len() == 256 && e == [3]));
}

#[test]
fn a_point_is_two_halves_of_at_most_32_bytes() {
    let made = |x: usize, y: usize| point(Some(vec![7; x]), Some(vec![9; y]));
    for (x, y) in [(32, 32), (31, 1)] {
        let Some(Public::Ec(at)) = made(x, y) else {
            panic!("no point of {x} and {y}")
        };
        assert_eq!((at.len(), at.first()), (65, Some(&4)));
        assert_eq!(at.last(), Some(&9));
    }
    assert!(made(33, 32).is_none() && made(32, 33).is_none());
    assert!(point(None, Some(vec![9])).is_none() && point(Some(vec![7]), None).is_none());
}

#[test]
fn base64url_is_read_only_as_it_is_written() {
    let written = |bytes: &[u8], standard| {
        let mut out = String::new();
        b64_write(bytes, standard, &mut out);
        out
    };
    let bytes: Vec<u8> = (0..=255).rev().collect();
    for length in 0..=bytes.len() {
        let part = &bytes[..length];
        assert_eq!(b64_read(&written(part, false)).as_deref(), Some(part));
    }
    assert_eq!(written(b"\xfb\xff", false), "-_8");
    assert_eq!(written(b"\xfb\xff", true), "+/8=");
    assert_eq!(written(b"a", true), "YQ==");
    assert_eq!(b64_read("YQ").as_deref(), Some(&b"a"[..]));
    for text in ["Y", "YR", "YQ==", "YQ=", "Y Q", "+/8", "YQ\n", "AAAAA", "é"] {
        assert_eq!(b64_read(text), None, "{text:?}");
    }
}
