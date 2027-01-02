//! The security handler's smallest cases, as pypdf 7.4.1 takes them

use zeroize::Zeroizing;

use super::PdfError;
use super::crypt::{Crypt, Method};
use super::parse::{Dict, Obj};
use crate::import::{Budget, Limits};

#[test]
fn aes_data_shorter_than_its_start_vector_is_empty() {
    let crypt = Crypt {
        key: Zeroizing::new(vec![7; 16]),
        version: 4,
        strings: Method::Aes128,
        streams: Method::Aes128,
    };
    for length in [0, 5, 15, 16] {
        let plain = crypt.decrypt(Method::Aes128, (1, 0), &vec![1; length]);
        assert_eq!(plain, Ok(Vec::new()), "{length}");
    }
}

/// The handler of a dictionary with this version, and with its two password strings unless left out
fn opened(version: Obj, passwords: &[&'static str]) -> Result<(), PdfError> {
    let mut dict = Dict::default();
    dict.insert("/Filter", Obj::Name("/Standard".into()));
    dict.insert("/V", version);
    dict.insert("/R", Obj::Int(3));
    dict.insert("/Length", Obj::Int(128));
    dict.insert("/P", Obj::Int(-4));
    for key in passwords {
        dict.insert(key, Obj::Str(vec![1; 32].into()));
    }
    let mut budget = Budget::new(Limits::default());
    Crypt::open(&dict, b"id", |value, _| Ok(value.clone()), &mut budget).map(|_| ())
}

#[test]
fn a_version_written_as_a_whole_float_counts() {
    let both = ["/O", "/U"];
    assert_eq!(opened(Obj::Real(2.0), &both), Err(PdfError::Password));
    assert_eq!(opened(Obj::Real(2.5), &both), Err(PdfError::Damaged));
}

#[test]
fn without_its_password_strings_a_file_is_unreadable() {
    assert_eq!(opened(Obj::Int(2), &["/U"]), Err(PdfError::Damaged));
    assert_eq!(opened(Obj::Int(2), &["/O"]), Err(PdfError::Damaged));
}
