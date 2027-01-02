//! What is asked of a certificate beside `webpki`, one condition at a time

use std::sync::Arc;

use rcgen::{
    BasicConstraints, CertificateParams, CustomExtension, ExtendedKeyUsagePurpose, IsCa, KeyPair,
    date_time_ymd,
};
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{CertificateError, Error, OtherError};

use super::{Kept, Roots, marked_for_server, root_dates, settle};

/// 2000-01-01 and 2001-01-01, in seconds since 1970
const FROM: i64 = 946_684_800;
const TO: i64 = 978_307_200;

fn made(
    change: impl FnOnce(&mut CertificateParams),
) -> Result<CertificateDer<'static>, rcgen::Error> {
    let mut params = CertificateParams::new(vec!["127.0.0.1".to_owned()])?;
    params.not_before = date_time_ymd(2000, 1, 1);
    params.not_after = date_time_ymd(2001, 1, 1);
    change(&mut params);
    Ok(params.self_signed(&KeyPair::generate()?)?.der().clone())
}

#[test]
fn a_server_certificate_is_within_its_dates_both_ends_counted() {
    let certificate = made(|_| {}).unwrap();
    for (now, within) in [(FROM - 1, false), (FROM, true), (TO, true), (TO + 1, false)] {
        assert_eq!(marked_for_server(&certificate, now), within, "{now}");
    }
    // dates the wrong way round hold no time at all
    let never = made(|p| p.not_before = date_time_ymd(2002, 1, 1)).unwrap();
    for now in [FROM, TO + 1, TO + 100_000_000] {
        assert!(!marked_for_server(&never, now), "{now}");
    }
}

#[test]
fn nothing_may_follow_a_certificate_and_nothing_in_it_may_be_said_twice() {
    let certificate = made(|_| {}).unwrap();
    assert!(marked_for_server(&certificate, FROM));
    let mut longer = certificate.to_vec();
    longer.push(0);
    assert!(!marked_for_server(&longer, FROM));
    // the extended key usage a second time, saying the same
    let twice = made(|p| {
        p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ServerAuth];
        let usage = vec![0x30, 0x0a, 6, 8, 0x2b, 6, 1, 5, 5, 7, 3, 1];
        p.custom_extensions = vec![CustomExtension::from_oid_content(&[2, 5, 29, 37], usage)];
    })
    .unwrap();
    assert!(!marked_for_server(&twice, FROM));
}

#[test]
fn a_root_is_told_with_its_dates() {
    let root = made(|p| p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained)).unwrap();
    assert_eq!(root_dates(&root), Some((FROM, TO)));
    assert_eq!(root_dates(&made(|_| {}).unwrap()), None);
    let mut longer = root.to_vec();
    longer.push(0);
    assert_eq!(root_dates(&longer), None);
}

/// An error of some other library, as rustls carries one
#[derive(Debug)]
struct Named(&'static str);

impl std::fmt::Display for Named {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for Named {}

fn other(name: &'static str) -> Error {
    Error::InvalidCertificate(CertificateError::Other(OtherError(Arc::new(Named(name)))))
}

fn judged(
    judged: Result<(), Error>,
    shown: &CertificateDer<'_>,
    trusted: &[CertificateDer<'_>],
    now: i64,
) -> bool {
    let name = ServerName::try_from("127.0.0.1");
    let now = u64::try_from(now).map(std::time::Duration::from_secs);
    let (Ok(name), Ok(now)) = (name, now) else {
        return false;
    };
    let now = UnixTime::since_unix_epoch(now);
    settle(judged, shown, trusted, &name, now).is_ok()
}

#[test]
fn a_trusted_certificate_of_its_own_is_taken_whatever_webpki_says_of_it() {
    let shown = made(|_| {}).unwrap();
    let another = made(|_| {}).unwrap();
    let trusted = std::slice::from_ref(&shown);
    let errors = [
        Error::InvalidCertificate(CertificateError::UnknownIssuer),
        other("CaUsedAsEndEntity"),
        other("PathLenConstraintViolated"),
        Error::InvalidCertificate(CertificateError::BadSignature),
        Error::InvalidCertificate(CertificateError::Expired),
        Error::InvalidCertificate(CertificateError::InvalidPurpose),
    ];
    for error in errors {
        let took =
            |trusted: &[CertificateDer<'_>], now| judged(Err(error.clone()), &shown, trusted, now);
        assert!(took(trusted, FROM), "{error:?}");
        // nothing trusted, and another trusted in its place
        assert!(!took(&[], FROM), "{error:?}");
        assert!(!took(std::slice::from_ref(&another), FROM), "{error:?}");
        assert!(!took(trusted, TO + 1), "{error:?}");
    }
    // trusted, and for another name or another use
    let elsewhere = made(|p| {
        p.subject_alt_names = vec![rcgen::SanType::DnsName("nas".try_into().unwrap())];
    })
    .unwrap();
    let client = made(|p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth]);
    for not in [elsewhere, client.unwrap()] {
        let unknown = Err(Error::InvalidCertificate(CertificateError::UnknownIssuer));
        assert!(!judged(unknown, &not, std::slice::from_ref(&not), FROM));
    }
}

#[test]
fn the_one_shown_must_be_a_trusted_one_byte_for_byte() {
    let shown = made(|_| {}).unwrap();
    // one of the same names and length, and another key: a signature's length varies, so made until one matches
    let twin = std::iter::repeat_with(|| made(|_| {}).unwrap())
        .find(|twin| twin.len() == shown.len())
        .unwrap();
    assert_ne!(twin, shown);
    let unknown = || Err(Error::InvalidCertificate(CertificateError::UnknownIssuer));
    assert!(!judged(
        unknown(),
        &shown,
        std::slice::from_ref(&twin),
        FROM
    ));
    assert!(judged(unknown(), &shown, &[twin, shown.clone()], FROM));
}

#[test]
fn a_certificate_webpki_takes_is_still_held_to_a_servers_marks() {
    let client = made(|p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth]);
    let client = client.unwrap();
    assert!(!judged(
        Ok(()),
        &client,
        std::slice::from_ref(&client),
        FROM
    ));
    // and so is one that isn't among the trusted
    assert!(!judged(Ok(()), &client, &[], FROM));
}

/// A certificate and nothing else trusted, in a file of that name under the build's folder
fn trusting(name: &str) -> std::io::Result<(Roots, std::path::PathBuf)> {
    let folder = std::env::temp_dir().join(format!("kept-{name}-{}", std::process::id()));
    std::fs::create_dir_all(folder.join("none"))?;
    let file = folder.join("roots.pem");
    std::fs::write(&file, "")?;
    let roots = Roots {
        file: Some(file),
        dirs: vec![folder.join("none")],
        extra: Vec::new(),
    };
    Ok((roots, folder))
}

/// Whether what is read under these roots is kept for the next connection
fn keeps(roots: &Roots) -> bool {
    let kept = Kept::default();
    kept.trusted(roots);
    kept.0.lock().is_ok_and(|held| held.is_some())
}

/// Long enough that what was just written is no longer new
fn age() {
    std::thread::sleep(std::time::Duration::from_millis(2100));
}

#[test]
fn what_was_only_just_written_is_not_kept() {
    let (roots, folder) = trusting("new").unwrap();
    assert!(!keeps(&roots));
    age();
    assert!(keeps(&roots));
    std::fs::remove_dir_all(folder).unwrap();
}

#[test]
fn a_reading_that_failed_is_not_kept() {
    let (roots, folder) = trusting("failed").unwrap();
    // a folder where a file should be: opening it works and reading it fails
    let (other, beside) = trusting("failed-beside").unwrap();
    let unreadable = Roots {
        file: Some(beside.join("none")),
        ..other
    };
    // a file that is its own link: it can't be looked at
    std::os::unix::fs::symlink("00000000.0", folder.join("none/00000000.0")).unwrap();
    let looped = roots.clone();
    // one that isn't there is no failure
    let absent = Roots {
        file: Some(folder.join("absent")),
        dirs: vec![folder.join("absent-too")],
        extra: Vec::new(),
    };
    // a file where a folder should be: it can't be listed
    let unlisted = Roots {
        dirs: vec![folder.join("roots.pem")],
        ..roots.clone()
    };
    age();
    assert!(!keeps(&unlisted));
    assert!(!keeps(&unreadable));
    assert!(!keeps(&looped));
    assert!(keeps(&absent));
    std::fs::remove_dir_all(folder).unwrap();
    std::fs::remove_dir_all(beside).unwrap();
}
