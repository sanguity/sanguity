//! What a certificate among the trusted ones is good for: only one that may issue others is a root, and any other is
//! taken only where a server shows it as its own. Each row answers as Python's TLS context does, but where said

use std::path::PathBuf;

use crate::common::{Made, bed_with, get};
use crate::served::{VERSIONS, asked_under, pem, scratch, serving};
use net::{NetError, Roots};
use rcgen::{
    BasicConstraints, CertificateParams, CustomExtension, DnType, ExtendedKeyUsagePurpose, IsCa,
    Issuer, KeyPair, KeyUsagePurpose, PublicKeyData, SigningKey, date_time_ymd,
};
use rustls::pki_types::CertificateDer;
use rustls::version::TLS13;

type Change = fn(&mut CertificateParams);

/// A certificate's fields under the name `cn`
fn fields(cn: &str, names: &[&str]) -> Made<CertificateParams> {
    let names: Vec<String> = names.iter().map(|&n| n.to_owned()).collect();
    let mut params = CertificateParams::new(names)?;
    params.distinguished_name = rcgen::DistinguishedName::new();
    params.distinguished_name.push(DnType::CommonName, cn);
    Ok(params)
}

struct Signed {
    der: CertificateDer<'static>,
    key: KeyPair,
    params: CertificateParams,
}

/// A certificate signed by `by`, or with its own key
fn certificate(params: CertificateParams, by: Option<&Signed>) -> Made<Signed> {
    let key = KeyPair::generate()?;
    let der = match by {
        Some(by) => params
            .signed_by(&key, &Issuer::from_params(&by.params, &by.key))?
            .der()
            .clone(),
        None => params.self_signed(&key)?.der().clone(),
    };
    Ok(Signed { der, key, params })
}

fn authority(cn: &str, change: Change, by: Option<&Signed>) -> Made<Signed> {
    let mut params = fields(cn, &[])?;
    params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    change(&mut params);
    certificate(params, by)
}

/// A server's certificate for 127.0.0.1, signed by `by`
fn server_by(by: &Signed) -> Made<Signed> {
    let mut params = fields("records", &["records.example.org", "127.0.0.1"])?;
    params.is_ca = IsCa::ExplicitNoCa;
    certificate(params, Some(by))
}

/// A folder and a file that hold no certificate: the system's are left out
fn nothing_else() -> Made<(PathBuf, PathBuf)> {
    let (file, folder) = (scratch("no-file"), scratch("no-folder"));
    std::fs::write(&file, "")?;
    std::fs::create_dir_all(&folder)?;
    Ok((file, folder))
}

/// What `shown`, the server's certificate first, comes to where `trusted` are all that is trusted
fn under(trusted: &[&Signed], shown: &[&Signed]) -> Made<Result<u16, NetError>> {
    let (file, folder) = nothing_else()?;
    let chain: Vec<_> = shown.iter().map(|c| c.der.clone()).collect();
    let key = &shown.first().ok_or("nothing shown")?.key;
    let mut came = Vec::new();
    for version in VERSIONS {
        let port = serving(&chain, key, version)?;
        let roots = Roots {
            file: Some(file.clone()),
            dirs: vec![folder.clone()],
            extra: trusted.iter().map(|c| c.der.to_vec()).collect(),
        };
        came.push(asked_under(roots, "127.0.0.1", port));
    }
    let first = came.pop().ok_or("no version")?;
    if came.iter().any(|other| *other != first) {
        return Err("the two versions differ".into());
    }
    Ok(first)
}

const TAKEN: Result<u16, NetError> = Ok(200);
const REFUSED: Result<u16, NetError> = Err(NetError::BadCertificate);

fn unknown_critical(p: &mut CertificateParams) {
    let mut extension = CustomExtension::from_oid_content(&[1, 2, 3, 4], vec![5, 0]);
    extension.set_criticality(true);
    p.custom_extensions = vec![extension];
}

/// The key identifier of some other key, as the one that signed
fn other_key_id(p: &mut CertificateParams) {
    let mut content = vec![0x30, 0x16, 0x80, 0x14];
    content.extend([0x11; 20]);
    p.custom_extensions = vec![CustomExtension::from_oid_content(&[2, 5, 29, 35], content)];
}

/// The serial number of some other certificate, as the one that signed
fn other_serial(p: &mut CertificateParams) {
    let content = vec![0x30, 0x03, 0x82, 0x01, 0x07];
    p.custom_extensions = vec![CustomExtension::from_oid_content(&[2, 5, 29, 35], content)];
}

/// Netscape's certificate type
fn netscape(p: &mut CertificateParams, bits: Vec<u8>) {
    let kind = [2, 16, 840, 1, 113730, 1, 1];
    p.custom_extensions = vec![CustomExtension::from_oid_content(&kind, bits)];
}

#[test]
fn only_a_certificate_that_may_issue_others_vouches_for_another() {
    let rows: [(&str, Change, bool); 18] = [
        ("an authority", |_| {}, true),
        (
            "an authority that signs certificates",
            |p| p.key_usages = vec![KeyUsagePurpose::KeyCertSign],
            true,
        ),
        (
            "an authority for servers",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ServerAuth],
            true,
        ),
        (
            "one with no layer below it",
            |p| p.is_ca = IsCa::Ca(BasicConstraints::Constrained(0)),
            true,
        ),
        (
            "no constraints and signing certificates",
            |p| {
                p.is_ca = IsCa::NoCa;
                p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            },
            true,
        ),
        ("no authority", |p| p.is_ca = IsCa::ExplicitNoCa, false),
        ("no constraints", |p| p.is_ca = IsCa::NoCa, false),
        (
            "no authority, signing certificates",
            |p| {
                p.is_ca = IsCa::ExplicitNoCa;
                p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            },
            false,
        ),
        (
            "no constraints and signing only",
            |p| {
                p.is_ca = IsCa::NoCa;
                p.key_usages = vec![KeyUsagePurpose::DigitalSignature];
            },
            false,
        ),
        (
            "an authority whose key doesn't sign certificates",
            |p| p.key_usages = vec![KeyUsagePurpose::DigitalSignature],
            false,
        ),
        (
            "an authority past its dates",
            |p| {
                p.not_before = date_time_ymd(2000, 1, 1);
                p.not_after = date_time_ymd(2001, 1, 1);
            },
            false,
        ),
        (
            "an authority before its dates",
            |p| {
                p.not_before = date_time_ymd(3000, 1, 1);
                p.not_after = date_time_ymd(3001, 1, 1);
            },
            false,
        ),
        (
            "an authority for clients",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth],
            false,
        ),
        (
            "an authority for any use",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::Any],
            false,
        ),
        // Python takes this one, marked as an authority's by Netscape's type alone
        (
            "an authority by Netscape's type",
            |p| {
                p.is_ca = IsCa::NoCa;
                netscape(p, vec![3, 2, 2, 4]);
            },
            false,
        ),
        ("one that must be understood", unknown_critical, false),
        ("another key's identifier", other_key_id, false),
        ("another certificate's serial number", other_serial, false),
    ];
    for (what, change, vouches) in rows {
        let root = authority("root", change, None).unwrap();
        let leaf = server_by(&root).unwrap();
        let expected = if vouches { TAKEN } else { REFUSED };
        assert_eq!(under(&[&root], &[&leaf]).unwrap(), expected, "{what}");
    }
}

/// A sequence, or whatever `tag` says, of these bytes
fn der(tag: u8, parts: &[&[u8]]) -> Vec<u8> {
    let body = parts.concat();
    let mut out = vec![tag];
    let [.., high, low] = body.len().to_be_bytes();
    match body.len() {
        0..=127 => out.push(low),
        128..=255 => out.extend([0x81, low]),
        _ => out.extend([0x82, high, low]),
    }
    out.extend(body);
    out
}

/// A certificate of version 1, which has no extensions, for the two-letter name `v1`, signed with its own key or by
/// the authority whose two-letter name is given with it
fn version_1(by: Option<(&str, &KeyPair)>) -> Made<Signed> {
    let mut params = fields("v1", &[])?;
    params.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    let key = KeyPair::generate()?;
    let cn = der(0x06, &[&[0x55, 0x04, 0x03]]);
    let named = |text: &str| {
        let value = der(0x0c, &[text.as_bytes()]);
        der(0x30, &[&der(0x31, &[&der(0x30, &[&cn, &value])])])
    };
    let name = named("v1");
    let issuer = by.map_or_else(|| name.clone(), |(issuer, _)| named(issuer));
    let signer = by.map_or(&key, |(_, key)| key);
    let ecdsa = der(
        0x30,
        &[&der(
            0x06,
            &[&[0x2a, 0x86, 0x48, 0xce, 0x3d, 0x04, 0x03, 0x02]],
        )],
    );
    let dates = der(
        0x30,
        &[
            &der(0x17, &[b"200101000000Z"]),
            &der(0x17, &[b"490101000000Z"]),
        ],
    );
    let signed = der(
        0x30,
        &[
            &der(0x02, &[&[1]]),
            &ecdsa,
            &issuer,
            &dates,
            &name,
            &key.subject_public_key_info(),
        ],
    );
    let signature = der(0x03, &[&[0], &signer.sign(&signed)?]);
    let all = der(0x30, &[&signed, &ecdsa, &signature]);
    Ok(Signed {
        der: all.into(),
        key,
        params,
    })
}

#[test]
fn an_old_certificate_of_the_first_version_that_signed_itself_is_a_root() {
    let root = version_1(None).unwrap();
    let leaf = server_by(&root).unwrap();
    assert_eq!(under(&[&root], &[&leaf]).unwrap(), TAKEN);
}

#[test]
fn a_certificate_between_is_no_root_and_still_serves_as_a_step_to_one() {
    let root = authority("root", |_| {}, None).unwrap();
    let between = authority("between", |_| {}, Some(&root)).unwrap();
    let leaf = server_by(&between).unwrap();
    assert_eq!(under(&[&between], &[&leaf]).unwrap(), REFUSED);
    assert_eq!(under(&[&between], &[&leaf, &between]).unwrap(), REFUSED);
    // trusted beside its root, it need not be sent
    assert_eq!(under(&[&root, &between], &[&leaf]).unwrap(), TAKEN);
    assert_eq!(under(&[&between, &root], &[&leaf]).unwrap(), TAKEN);
    assert_eq!(under(&[&root], &[&leaf, &between]).unwrap(), TAKEN);
    // one that is no authority is no step, trusted or not
    let no = authority("no", |p| p.is_ca = IsCa::ExplicitNoCa, Some(&root)).unwrap();
    let leaf = server_by(&no).unwrap();
    assert_eq!(under(&[&root, &no], &[&leaf]).unwrap(), REFUSED);
    // one whose key doesn't sign certificates is no step either
    let signs = authority(
        "signs",
        |p| p.key_usages = vec![KeyUsagePurpose::DigitalSignature],
        Some(&root),
    )
    .unwrap();
    let leaf = server_by(&signs).unwrap();
    assert_eq!(under(&[&root, &signs], &[&leaf]).unwrap(), REFUSED);
}

#[test]
fn an_issued_certificate_trusted_by_itself_is_not_a_servers_own() {
    let root = authority("root", |_| {}, None).unwrap();
    let issued = server_by(&root).unwrap();
    assert_eq!(under(&[&issued], &[&issued]).unwrap(), REFUSED);
    assert_eq!(under(&[&issued, &root], &[&issued]).unwrap(), TAKEN);
}

#[test]
fn a_renewed_root_is_taken_beside_the_one_it_replaces() {
    let renewed = authority("renewed", |_| {}, None).unwrap();
    let mut old = renewed.params.clone();
    old.not_before = date_time_ymd(2000, 1, 1);
    old.not_after = date_time_ymd(2001, 1, 1);
    let old = Signed {
        der: old.self_signed(&renewed.key).unwrap().der().clone(),
        key: KeyPair::generate().unwrap(),
        params: old,
    };
    let leaf = server_by(&renewed).unwrap();
    assert_eq!(under(&[&old, &renewed], &[&leaf]).unwrap(), TAKEN);
    assert_eq!(under(&[&old], &[&leaf]).unwrap(), REFUSED);
}

/// A certificate of a server's own for 127.0.0.1, as `change` leaves it
fn own(change: Change) -> Made<Signed> {
    let mut params = fields("nas", &["records.example.org", "127.0.0.1"])?;
    params.is_ca = IsCa::ExplicitNoCa;
    change(&mut params);
    certificate(params, None)
}

#[test]
fn a_certificate_shown_as_the_servers_own_is_judged_as_one() {
    let rows: [(&str, Change, bool); 17] = [
        ("plain", |_| {}, true),
        ("no constraints", |p| p.is_ca = IsCa::NoCa, true),
        (
            "an authority's",
            |p| p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained),
            true,
        ),
        (
            "for agreeing on keys",
            |p| p.key_usages = vec![KeyUsagePurpose::KeyAgreement],
            true,
        ),
        (
            "for servers",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ServerAuth],
            true,
        ),
        (
            "a server's by Netscape's type",
            |p| netscape(p, vec![3, 2, 6, 0x40]),
            true,
        ),
        (
            "only for signing certificates",
            |p| {
                p.is_ca = IsCa::NoCa;
                p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            },
            false,
        ),
        (
            "an authority's only for signing certificates",
            |p| {
                p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
                p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            },
            false,
        ),
        (
            "for clients",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::ClientAuth],
            false,
        ),
        (
            "for any use",
            |p| p.extended_key_usages = vec![ExtendedKeyUsagePurpose::Any],
            false,
        ),
        (
            "a client's by Netscape's type",
            |p| netscape(p, vec![3, 2, 7, 0x80]),
            false,
        ),
        ("one that must be understood", unknown_critical, false),
        ("another key's identifier", other_key_id, false),
        (
            "past its dates",
            |p| {
                p.not_before = date_time_ymd(2000, 1, 1);
                p.not_after = date_time_ymd(2001, 1, 1);
            },
            false,
        ),
        (
            "before its dates",
            |p| {
                p.not_before = date_time_ymd(3000, 1, 1);
                p.not_after = date_time_ymd(3001, 1, 1);
            },
            false,
        ),
        (
            "for another name",
            |p| p.subject_alt_names = vec![rcgen::SanType::DnsName("nas".try_into().unwrap())],
            false,
        ),
        ("for no name", |p| p.subject_alt_names.clear(), false),
    ];
    for (what, change, taken) in rows {
        let shown = own(change).unwrap();
        let expected = if taken { TAKEN } else { REFUSED };
        assert_eq!(under(&[&shown], &[&shown]).unwrap(), expected, "{what}");
    }
}

#[test]
fn a_certificate_of_its_own_signed_by_a_namesake_is_taken() {
    let namesake = authority("nas", |_| {}, None).unwrap();
    for change in [(|_| {}) as Change, |p| {
        p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained)
    }] {
        let mut params = fields("nas", &["127.0.0.1"]).unwrap();
        params.is_ca = IsCa::ExplicitNoCa;
        change(&mut params);
        let shown = certificate(params, Some(&namesake)).unwrap();
        assert_eq!(under(&[&shown], &[&shown]).unwrap(), TAKEN);
    }
}

#[test]
fn the_trusted_are_read_again_when_their_file_changes() {
    let (first, second) = (own(|_| {}).unwrap(), own(|_| {}).unwrap());
    let (none, folder) = nothing_else().unwrap();
    let file = scratch("changing");
    let chain = [first.der.clone()];
    let port = serving(&chain, &first.key, &TLS13).unwrap();
    let bed = bed_with(Roots {
        file: Some(file.clone()),
        dirs: vec![folder],
        extra: Vec::new(),
    });
    let noted = std::sync::Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed.permit(&[&host], &noted);
    let url = format!("https://{host}/");
    for (holds, taken) in [(&first, true), (&second, false), (&first, true)] {
        // written beside and renamed over, as a certificate tool does
        std::fs::write(&none, pem(&holds.der)).unwrap();
        std::fs::rename(&none, &file).unwrap();
        let answer = permit.send(get(&url)).map(|answer| answer.status());
        assert_eq!(answer, if taken { TAKEN } else { REFUSED });
    }
    std::fs::remove_file(file).unwrap();
}

#[test]
fn every_folder_named_is_read() {
    let shown = own(|_| {}).unwrap();
    let (file, empty) = nothing_else().unwrap();
    let second = scratch("second-folder");
    std::fs::create_dir_all(&second).unwrap();
    std::fs::write(second.join("0a1b2c3d.0"), pem(&shown.der)).unwrap();
    let both = format!("{}:{}", empty.display(), second.display());
    for dirs in [
        vec![PathBuf::from(both)],
        vec![empty.clone(), second.clone()],
    ] {
        let chain = [shown.der.clone()];
        let port = serving(&chain, &shown.key, &TLS13).unwrap();
        let roots = Roots {
            file: Some(file.clone()),
            dirs,
            extra: Vec::new(),
        };
        assert_eq!(asked_under(roots, "127.0.0.1", port), TAKEN);
    }
}

/// An extension of this object identifier that holds `content`
fn extension(p: &mut CertificateParams, oid: &[u64], content: &[u8]) {
    let extension = CustomExtension::from_oid_content(oid, content.to_vec());
    p.custom_extensions.push(extension);
}

const KEY_USAGE: &[u64] = &[2, 5, 29, 15];
const CONSTRAINTS: &[u64] = &[2, 5, 29, 19];
const KEY_ID: &[u64] = &[2, 5, 29, 14];
const NETSCAPE: &[u64] = &[2, 16, 840, 1, 113730, 1, 1];
/// What no extension holds: a sequence that says it is longer than it is
const JUNK: &[u8] = &[0x30, 0x7f, 0x01];

#[test]
fn a_certificate_sent_that_may_not_issue_is_no_step() {
    let rows: [(&str, Change); 3] = [
        ("a key that doesn't sign certificates", |p| {
            p.key_usages = vec![KeyUsagePurpose::DigitalSignature];
        }),
        ("a key usage that can't be read", |p| {
            extension(p, KEY_USAGE, JUNK)
        }),
        ("an extension that can't be read", |p| {
            extension(p, NETSCAPE, JUNK)
        }),
    ];
    let root = authority("root", |_| {}, None).unwrap();
    for (what, change) in rows {
        let between = authority("between", change, Some(&root)).unwrap();
        let leaf = server_by(&between).unwrap();
        let sent = under(&[&root], &[&leaf, &between]).unwrap();
        assert_eq!(sent, REFUSED, "{what}");
        let beside = under(&[&root, &between], &[&leaf]).unwrap();
        assert_eq!(beside, REFUSED, "{what}");
    }
}

#[test]
fn what_is_no_step_spoils_nothing_beside_it() {
    let shown = own(|_| {}).unwrap();
    let signer = KeyPair::generate().unwrap();
    let old = version_1(None).unwrap();
    let issued = version_1(Some(("ca", &signer))).unwrap();
    // a root that has nothing to do with it, as the system's are there
    let other = authority("other", |_| {}, None).unwrap();
    // sent beside a server's own
    for extra in [&old, &issued] {
        let came = under(&[&other, &shown], &[&shown, extra]).unwrap();
        assert_eq!(came, TAKEN);
    }
    // trusted beside a server's own
    let came = under(&[&other, &shown, &issued], &[&shown]).unwrap();
    assert_eq!(came, TAKEN);
    // sent under the own certificate's name: one whose mark `webpki` can't heed, and one with no constraints
    let unheeded = authority(
        "nas",
        |p| {
            let mut policies = CustomExtension::from_oid_content(
                &[2, 5, 29, 32],
                vec![0x30, 0x06, 0x30, 0x04, 6, 2, 0x2a, 3],
            );
            policies.set_criticality(true);
            p.custom_extensions = vec![policies];
        },
        None,
    )
    .unwrap();
    let bare = authority(
        "nas",
        |p| {
            p.is_ca = IsCa::NoCa;
            p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
        },
        None,
    )
    .unwrap();
    for extra in [&unheeded, &bare] {
        let came = under(&[&other, &shown], &[&shown, extra]).unwrap();
        assert_eq!(came, TAKEN);
    }
    // and sent beside a chain that stands
    let root = authority("root", |_| {}, None).unwrap();
    let leaf = server_by(&root).unwrap();
    assert_eq!(under(&[&root], &[&leaf, &issued]).unwrap(), TAKEN);
}

#[test]
fn an_issued_certificate_is_held_to_a_servers_marks() {
    let rows: [(&str, Change, bool); 3] = [
        (
            "only for signing certificates",
            |p| p.key_usages = vec![KeyUsagePurpose::KeyCertSign],
            false,
        ),
        (
            "a client's by Netscape's type",
            |p| netscape(p, vec![3, 2, 7, 0x80]),
            false,
        ),
        (
            "a server's by Netscape's type",
            |p| netscape(p, vec![3, 2, 6, 0x40]),
            true,
        ),
    ];
    let root = authority("root", |_| {}, None).unwrap();
    for (what, change, taken) in rows {
        let mut params = fields("records", &["127.0.0.1"]).unwrap();
        change(&mut params);
        let leaf = certificate(params, Some(&root)).unwrap();
        let expected = if taken { TAKEN } else { REFUSED };
        assert_eq!(under(&[&root], &[&leaf]).unwrap(), expected, "{what}");
    }
}

#[test]
fn a_root_with_what_cant_be_read_or_is_said_twice_is_none() {
    let rows: [(&str, Change); 5] = [
        ("constraints that can't be read", |p| {
            p.is_ca = IsCa::NoCa;
            p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            extension(p, CONSTRAINTS, JUNK);
        }),
        ("a key identifier that can't be read", |p| {
            p.is_ca = IsCa::NoCa;
            p.key_usages = vec![KeyUsagePurpose::KeyCertSign];
            extension(p, KEY_ID, JUNK);
        }),
        ("a Netscape type that can't be read", |p| {
            extension(p, NETSCAPE, JUNK)
        }),
        ("the same extension twice", |p| {
            netscape(p, vec![3, 2, 2, 4]);
            extension(p, NETSCAPE, &[3, 2, 2, 4]);
        }),
        // what only a certificate made from another's key may carry
        ("a proxy certificate's mark", |p| {
            let mut mark = CustomExtension::from_oid_content(
                &[1, 3, 6, 1, 5, 5, 7, 1, 14],
                vec![0x30, 0x0c, 0x30, 0x0a, 6, 8, 0x2b, 6, 1, 5, 5, 7, 21, 1],
            );
            mark.set_criticality(true);
            p.custom_extensions = vec![mark];
        }),
    ];
    for (what, change) in rows {
        let root = authority("root", change, None).unwrap();
        let leaf = server_by(&root).unwrap();
        assert_eq!(under(&[&root], &[&leaf]).unwrap(), REFUSED, "{what}");
    }
}

#[test]
fn a_certificate_signed_with_another_kind_of_key_didnt_sign_itself() {
    let other = KeyPair::generate_for(&rcgen::PKCS_ED25519).unwrap();
    for authority_too in [true, false] {
        let mut params = fields("nas", &["127.0.0.1"]).unwrap();
        params.is_ca = if authority_too {
            IsCa::Ca(BasicConstraints::Unconstrained)
        } else {
            IsCa::ExplicitNoCa
        };
        let key = KeyPair::generate().unwrap();
        let signer = Issuer::from_params(&params, &other);
        let der = params.signed_by(&key, &signer).unwrap().der().clone();
        let odd = Signed { der, key, params };
        assert_eq!(under(&[&odd], &[&odd]).unwrap(), REFUSED);
        if authority_too {
            let leaf = server_by(&odd).unwrap();
            assert_eq!(under(&[&odd], &[&leaf]).unwrap(), REFUSED);
        }
    }
}

#[test]
fn a_folder_is_read_by_its_hashed_names_alone() {
    let shown = own(|_| {}).unwrap();
    let (file, _) = nothing_else().unwrap();
    for (name, read) in [
        ("0a1b2c3d.0", true),
        ("ffffffff.12", true),
        ("old-ca.pem.off", false),
        ("0a1b2c3d.pem", false),
        ("0a1b2c3d", false),
        ("0a1b2c3d.", false),
        ("0a1b2c3d.r0", false),
        ("0A1B2C3D.0", false),
        ("0a1b2c3.0", false),
        ("0a1b2c3d4.0", false),
    ] {
        let folder = scratch("hashed");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join(name), pem(&shown.der)).unwrap();
        let chain = [shown.der.clone()];
        let port = serving(&chain, &shown.key, &TLS13).unwrap();
        let roots = Roots {
            file: Some(file.clone()),
            dirs: vec![folder],
            extra: Vec::new(),
        };
        let expected = if read { TAKEN } else { REFUSED };
        assert_eq!(asked_under(roots, "127.0.0.1", port), expected, "{name}");
    }
}

/// A certificate under the name `nas`, as `change` leaves it, with its own key or signed by `by`
fn nas(change: Change, by: Option<&Signed>) -> Made<Signed> {
    let mut params = fields("nas", &["127.0.0.1"])?;
    params.is_ca = IsCa::ExplicitNoCa;
    change(&mut params);
    certificate(params, by)
}

fn marked_authority(p: &mut CertificateParams) {
    p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
}

#[test]
fn a_renewed_certificate_is_taken_beside_the_older_authority_of_its_name() {
    let old = nas(marked_authority, None).unwrap();
    let new = nas(|_| {}, None).unwrap();
    assert_eq!(under(&[&old, &new], &[&new]).unwrap(), TAKEN);
    assert_eq!(under(&[&new, &old], &[&new]).unwrap(), TAKEN);
    // one that isn't trusted is refused, however it is signed
    let signed = nas(|_| {}, Some(&old)).unwrap();
    for untrusted in [&new, &signed] {
        let came = under(&[&old], &[untrusted]).unwrap();
        // what the older one vouches for is another matter
        let vouched = untrusted.der == signed.der;
        assert_eq!(came, if vouched { TAKEN } else { REFUSED });
    }
    let other = authority("other", |_| {}, None).unwrap();
    assert_eq!(under(&[&other], &[&new]).unwrap(), REFUSED);
}

#[test]
fn an_expired_certificate_sent_beside_a_servers_own_doesnt_stand_in_its_way() {
    let other = authority("other", |_| {}, None).unwrap();
    let shown = nas(|_| {}, None).unwrap();
    let expired = nas(
        |p| {
            p.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
            p.not_before = date_time_ymd(2000, 1, 1);
            p.not_after = date_time_ymd(2001, 1, 1);
        },
        None,
    )
    .unwrap();
    let came = under(&[&other, &shown], &[&shown, &expired]).unwrap();
    assert_eq!(came, TAKEN);
    // not trusted, it is refused with the same sent beside it
    let came = under(&[&other], &[&shown, &expired]).unwrap();
    assert_eq!(came, REFUSED);
}

#[test]
fn a_certificate_that_may_sign_and_was_signed_by_a_namesake_is_taken_as_its_own() {
    let namesake = nas(marked_authority, None).unwrap();
    let shown = nas(
        |p| {
            p.is_ca = IsCa::NoCa;
            p.key_usages = vec![
                KeyUsagePurpose::KeyCertSign,
                KeyUsagePurpose::DigitalSignature,
            ];
        },
        Some(&namesake),
    )
    .unwrap();
    assert_eq!(under(&[&shown], &[&shown]).unwrap(), TAKEN);
    let other = authority("other", |_| {}, None).unwrap();
    assert_eq!(under(&[&other], &[&shown]).unwrap(), REFUSED);
}
