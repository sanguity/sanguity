//! A backup manifest's mark, against what HKDF and HMAC give for it

use hkdf::Hkdf;
use hmac::{Hmac, KeyInit, Mac};
use sha2::Sha256;
use vault::error::VaultError;
use vault::key::{DataKey, Keyring};
use vault::manifest::{Mark, holds, mark};
use vault::seal::seal_field;

type Done = Result<(), Box<dyn std::error::Error>>;

const DIGEST: [u8; 32] = [0xab; 32];

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn key(byte: u8) -> DataKey {
    DataKey::from_bytes([byte; 32])
}

fn ring(keys: Vec<DataKey>) -> Result<Keyring, VaultError> {
    Keyring::handed_over(keys)
}

/// HMAC-SHA256 of `digest` under HKDF-SHA256 of the key's bytes, worked out here
fn expected(
    bytes: [u8; 32],
    info: &[u8],
    digest: &[u8; 32],
) -> Result<String, Box<dyn std::error::Error>> {
    let mut derived = [0; 32];
    Hkdf::<Sha256>::new(None, &bytes)
        .expand(info, &mut derived)
        .map_err(|_| "not 32 bytes")?;
    let mut mac = Hmac::<Sha256>::new_from_slice(&derived)?;
    mac.update(digest);
    Ok(hex(&mac.finalize().into_bytes()))
}

#[test]
fn a_mark_is_the_key_id_and_the_hmac_under_a_key_for_manifests() -> Done {
    let ring = ring(vec![key(1), key(2)])?;
    let want = expected([1; 32], b"sanguity backup manifest 1", &DIGEST)?;
    let want = format!("SGB1:{}:{want}", hex(&key(1).id().0));
    assert_eq!(mark(&ring, &DIGEST), want);
    assert_eq!(holds(&ring, &want, &DIGEST), Mark::Holds);
    Ok(())
}

#[test]
fn a_mark_holds_for_its_digest_alone() -> Done {
    let ring = ring(vec![key(1)])?;
    let made = mark(&ring, &DIGEST);
    for at in [0, 15, 31] {
        let mut other = DIGEST;
        other[at] ^= 1;
        assert_eq!(holds(&ring, &made, &other), Mark::Other, "{at}");
    }
    Ok(())
}

#[test]
fn a_mark_holds_while_its_key_is_in_the_ring() -> Done {
    let made = mark(&ring(vec![key(1)])?, &DIGEST);
    let changed = ring(vec![key(2), key(1)])?;
    assert_eq!(holds(&changed, &made, &DIGEST), Mark::Holds);
    assert_eq!(holds(&ring(vec![key(2)])?, &made, &DIGEST), Mark::NoKey);
    Ok(())
}

/// Two different keys with one id
fn twins() -> ([u8; 32], [u8; 32]) {
    let numbered = |number: u32| {
        let mut bytes = [0; 32];
        bytes[28..].copy_from_slice(&number.to_be_bytes());
        bytes
    };
    let (first, second) = (numbered(50_323), numbered(54_260));
    let id = |bytes| DataKey::from_bytes(bytes).id();
    assert_eq!(id(first), id(second));
    (first, second)
}

#[test]
fn every_key_of_the_marks_id_is_tried() -> Done {
    let (first, second) = twins();
    let both = ring(vec![
        DataKey::from_bytes(first),
        DataKey::from_bytes(second),
    ])?;
    for bytes in [first, second] {
        let made = mark(&ring(vec![DataKey::from_bytes(bytes)])?, &DIGEST);
        assert_eq!(holds(&both, &made, &DIGEST), Mark::Holds);
    }
    // the id is known, and neither key of it made this
    let only = ring(vec![DataKey::from_bytes(first)])?;
    let made = mark(&ring(vec![DataKey::from_bytes(second)])?, &DIGEST);
    assert_eq!(holds(&only, &made, &DIGEST), Mark::Other);
    Ok(())
}

#[test]
fn nothing_else_passes_for_a_mark() -> Done {
    let ring = ring(vec![key(1)])?;
    let made = mark(&ring, &DIGEST);
    let (head, mac) = made.rsplit_once(':').expect("two parts");
    let (head, id) = (format!("{head}:"), head.trim_start_matches("SGB1:"));
    let short: String = mac.chars().take(62).collect();
    let text = hex(&DIGEST);
    let cases = [
        String::new(),
        text.clone(),
        seal_field(ring.current(), &text)?,
        // the same digest under the data key itself, and under the off-site copies' key
        format!(
            "{head}{}",
            expected([1; 32], b"sanguity offsite v1", &DIGEST)?
        ),
        made.replace("SGB1", "SGB2"),
        made.replace("SGB1:", ""),
        format!("{head}{}", mac.to_ascii_uppercase()),
        format!("{head}{short}"),
        format!("{made}00"),
        format!("{made} "),
        format!("{head}{}", "0".repeat(64)),
        format!("SGB1:zzzzzzzz:{mac}"),
        format!("SGB1:{mac}"),
        format!("SGB1:{id}{mac}"),
        format!("{head}{short}é"),
    ];
    for case in cases {
        assert_eq!(holds(&ring, &case, &DIGEST), Mark::Other, "{case}");
    }
    Ok(())
}
