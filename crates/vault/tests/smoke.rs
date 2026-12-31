//! The vault's cryptography builds and runs on every platform CI builds for: one published answer each, by calling the
//! crate itself, and the system's random numbers. What the vault does with them is tested against Python elsewhere.

use aes_gcm::aead::{Aead, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use argon2::{Algorithm, Argon2, AssociatedData, Block, ParamsBuilder, Version};
use hkdf::Hkdf;
use hmac::{Hmac, Mac};
use sha1::Sha1;
use sha2::{Digest, Sha256};
use unicode_normalization::UnicodeNormalization;

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The GCM specification's test case 14: a key, a nonce and a block of zeros
#[test]
fn seal_and_open_one_block() {
    let cipher = Aes256Gcm::new(&[0; 32].into());
    let nonce = Nonce::from([0; 12]);
    let sealed = cipher.encrypt(&nonce, [0; 16].as_slice()).unwrap();
    assert_eq!(
        hex(&sealed),
        "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919"
    );
    assert_eq!(cipher.decrypt(&nonce, sealed.as_slice()).unwrap(), [0; 16]);
}

#[test]
fn hash_known_answers() {
    // FIPS 180's "abc"
    assert_eq!(
        hex(&Sha256::digest(b"abc")),
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    );
    assert_eq!(
        hex(&Sha1::digest(b"abc")),
        "a9993e364706816aba3e25717850c26c9cd0d89d"
    );

    // HMAC-SHA-256: RFC 4231, test case 2
    let mut mac = Hmac::<Sha256>::new_from_slice(b"Jefe").unwrap();
    mac.update(b"what do ya want for nothing?");
    assert_eq!(
        hex(&mac.finalize().into_bytes()),
        "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
    );

    // HKDF-SHA-256: RFC 5869, test case 1
    let salt: Vec<u8> = (0x00..=0x0c).collect();
    let info: Vec<u8> = (0xf0..=0xf9).collect();
    let mut derived = [0; 42];
    Hkdf::<Sha256>::new(Some(&salt), &[0x0b; 22])
        .expand(&info, &mut derived)
        .unwrap();
    assert_eq!(
        hex(&derived),
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    );

    // scrypt: RFC 7914, section 12, the first (N = 16, r = 1, p = 1)
    let params = scrypt::Params::new(4, 1, 1).unwrap();
    let mut derived = [0; 64];
    scrypt::scrypt(b"", b"", &params, &mut derived).unwrap();
    assert_eq!(
        hex(&derived),
        "77d6576238657b203b19ca42c18a0497f16b4844e3074ae8dfdffa3fede21442\
         fcd0069ded0948f8326a753a0fc81f17e8d3e0fb2e0d3628cf35e20c38d18906"
    );

    // Argon2id: RFC 9106, section 5.3
    let params = ParamsBuilder::new()
        .m_cost(32)
        .t_cost(3)
        .p_cost(4)
        .data(AssociatedData::new(&[4; 12]).unwrap())
        .build()
        .unwrap();
    let mut memory = vec![Block::new(); params.block_count()];
    let mut tag = [0; 32];
    Argon2::new_with_secret(&[3; 8], Algorithm::Argon2id, Version::V0x13, params)
        .unwrap()
        .hash_password_into_with_memory(&[1; 32], &[2; 16], &mut tag, &mut memory)
        .unwrap();
    assert_eq!(
        hex(&tag),
        "0d640df58d78766c08c037a34a8b53c9d01ef0452d75b65eb52520e96b01e659"
    );
}

#[test]
fn normalise_one() {
    assert_eq!("e\u{301}".nfc().collect::<String>(), "\u{e9}");
    assert_eq!("\u{3b2}\u{2082}".nfkc().collect::<String>(), "\u{3b2}2");
}

#[test]
fn the_system_gives_random_numbers() {
    let (mut one, mut two) = ([0; 32], [0; 32]);
    getrandom::fill(&mut one).unwrap();
    getrandom::fill(&mut two).unwrap();
    assert_ne!(one, [0; 32]);
    assert_ne!(one, two);
}
