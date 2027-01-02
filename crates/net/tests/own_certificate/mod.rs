//! A server whose certificate is its own, and is among the trusted ones: taken for its name and within its dates, and
//! only by the key it names

use std::sync::Mutex;

use crate::common::{Made, bed_with, get};
use crate::served::{VERSIONS, asked_under, pem, serving};
use net::{NetError, Roots};
use rcgen::{
    BasicConstraints, CertificateParams, CertifiedIssuer, CustomExtension, DnType,
    ExtendedKeyUsagePurpose, IsCa, KeyPair, KeyUsagePurpose, date_time_ymd,
};
use rustls::pki_types::CertificateDer;
use rustls::version::TLS13;

/// A certificate as `openssl req -x509` makes one: signed with its own key, and marked as an authority's
fn own(change: impl FnOnce(&mut CertificateParams)) -> Made<(CertificateDer<'static>, KeyPair)> {
    let key = KeyPair::generate()?;
    let mut params = params()?;
    change(&mut params);
    Ok((params.self_signed(&key)?.der().clone(), key))
}

fn params() -> Made<CertificateParams> {
    let names = ["records.example.org".to_owned(), "127.0.0.1".to_owned()];
    let mut params = CertificateParams::new(names)?;
    params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    Ok(params)
}

/// What a request to `host` comes to where `trusted` are the certificates added
fn asked(trusted: Vec<Vec<u8>>, host: &str, port: u16) -> Result<u16, NetError> {
    let roots = Roots {
        extra: trusted,
        ..Roots::default()
    };
    asked_under(roots, host, port)
}

/// What the server showing `certificate`, which is trusted, comes to
fn shown(
    certificate: &CertificateDer<'static>,
    key: &KeyPair,
    host: &str,
) -> Vec<Result<u16, NetError>> {
    VERSIONS
        .iter()
        .map(|version| {
            let port = serving(std::slice::from_ref(certificate), key, version)
                .map_err(|_| NetError::BrokeOff)?;
            asked(vec![certificate.to_vec()], host, port)
        })
        .collect()
}

const TAKEN: [Result<u16, NetError>; 2] = [Ok(200), Ok(200)];
const REFUSED: [Result<u16, NetError>; 2] =
    [Err(NetError::BadCertificate), Err(NetError::BadCertificate)];

#[test]
fn a_trusted_certificate_of_the_servers_own_is_taken_for_its_names() {
    let (certificate, key) = own(|_| {}).unwrap();
    for host in ["records.example.org", "127.0.0.1"] {
        assert_eq!(shown(&certificate, &key, host), TAKEN, "{host}");
    }
    assert_eq!(shown(&certificate, &key, "nas"), REFUSED);
    let (limited, key) = own(|p| {
        p.is_ca = IsCa::Ca(BasicConstraints::Constrained(0));
        p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ServerAuth];
        p.key_usages = vec![
            KeyUsagePurpose::KeyCertSign,
            KeyUsagePurpose::DigitalSignature,
        ];
    })
    .unwrap();
    assert_eq!(shown(&limited, &key, "127.0.0.1"), TAKEN);
    for usage in [
        KeyUsagePurpose::KeyEncipherment,
        KeyUsagePurpose::KeyAgreement,
    ] {
        let (certificate, key) =
            own(|p| p.key_usages = vec![KeyUsagePurpose::KeyCertSign, usage]).unwrap();
        assert_eq!(shown(&certificate, &key, "127.0.0.1"), TAKEN);
    }
}

#[test]
fn it_is_taken_from_the_file_named() {
    let (certificate, key) = own(|_| {}).unwrap();
    let port = serving(std::slice::from_ref(&certificate), &key, &TLS13).unwrap();
    let file = std::path::PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(format!("own-{port}"));
    std::fs::write(&file, pem(&certificate)).unwrap();
    let bed = bed_with(Roots {
        file: Some(file.clone()),
        ..Roots::default()
    });
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let answer = bed
        .permit(&[&host], &noted)
        .send(get(&format!("https://{host}/")));
    std::fs::remove_file(file).unwrap();
    assert_eq!(answer.unwrap().status(), 200);
}

#[test]
fn one_that_is_not_among_the_trusted_is_refused() {
    let (certificate, key) = own(|_| {}).unwrap();
    let (other, _) = own(|_| {}).unwrap();
    for version in VERSIONS {
        let port = serving(std::slice::from_ref(&certificate), &key, version).unwrap();
        let refused = asked(vec![other.to_vec()], "127.0.0.1", port);
        assert_eq!(refused, Err(NetError::BadCertificate));
        assert_eq!(
            asked(Vec::new(), "127.0.0.1", port),
            Err(NetError::BadCertificate)
        );
    }
}

#[test]
fn one_past_its_dates_or_before_them_is_refused() {
    for (from, to) in [(2000, 2001), (3000, 3001)] {
        let (certificate, key) = own(|p| {
            p.not_before = date_time_ymd(from, 1, 1);
            p.not_after = date_time_ymd(to, 1, 1);
        })
        .unwrap();
        assert_eq!(shown(&certificate, &key, "127.0.0.1"), REFUSED, "{from}");
    }
}

#[test]
fn one_made_for_another_use_is_refused() {
    let client = |p: &mut CertificateParams| {
        p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth];
    };
    let any = |p: &mut CertificateParams| {
        p.extended_key_usages = vec![ExtendedKeyUsagePurpose::Any];
    };
    let signs_certificates = |p: &mut CertificateParams| {
        p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
    };
    // Netscape's certificate type: a client's and no server's
    let netscape = |p: &mut CertificateParams| {
        let kind = [2, 16, 840, 1, 113730, 1, 1];
        let extension = CustomExtension::from_oid_content(&kind, vec![3, 2, 7, 0x80]);
        p.custom_extensions = vec![extension];
    };
    let unknown = |p: &mut CertificateParams| {
        let mut extension = CustomExtension::from_oid_content(&[1, 2, 3, 4], vec![5, 0]);
        extension.set_criticality(true);
        p.custom_extensions = vec![extension];
    };
    let uses: [&dyn Fn(&mut CertificateParams); 5] =
        [&client, &any, &signs_certificates, &netscape, &unknown];
    for (at, change) in uses.iter().enumerate() {
        let (certificate, key) = own(change).unwrap();
        assert_eq!(shown(&certificate, &key, "127.0.0.1"), REFUSED, "{at}");
    }
}

#[test]
fn one_another_authority_signed_is_not_its_own() {
    let mut authority = CertificateParams::default();
    authority.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    authority
        .distinguished_name
        .push(DnType::CommonName, "authority");
    let authority = CertifiedIssuer::self_signed(authority, KeyPair::generate().unwrap()).unwrap();
    let key = KeyPair::generate().unwrap();
    let issued = params().unwrap().signed_by(&key, &authority).unwrap();
    assert_eq!(shown(issued.der(), &key, "127.0.0.1"), REFUSED);
}

#[test]
fn a_handshake_signed_by_another_key_is_refused() {
    let (certificate, _) = own(|_| {}).unwrap();
    let other = KeyPair::generate().unwrap();
    assert_eq!(shown(&certificate, &other, "127.0.0.1"), REFUSED);
}
