//! The server's own settings against 0.4.2's (`python3 tools/pycompat_data.py server_settings`, and the rules that
//! tests/test_server_settings.py holds the Python to)

use std::ffi::OsString;
use std::fs;
use std::io::ErrorKind;
use std::os::unix::ffi::OsStringExt;
use std::os::unix::fs::{MetadataExt, PermissionsExt, chown, symlink};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use pycompat::json::{self, Object, Options, Style, Value};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::aws_lc_rs::default_provider;
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::sign::{CertifiedKey, SingleCertAndKey};
use rustls::{ClientConfig, DigitallySignedStruct, ServerConfig, SignatureScheme};
use server::app::Places;
use server::receiver_file::write_settings;
use server::settings::certificate::{
    Cert, MOST_PEM, certificate, https_files, load, sharing_warning,
};
use server::settings::checks::{
    Check, Plain, Refused, Values, local_host, names_cover, proxies_cover, trusts_everyone,
};
use server::settings::defs::{DEFS, Name, RISKY, proxy_default};
use server::settings::environment::{
    BUILT_IN, Environment, Here, MOST_MANAGED, MOST_ZONE, Managed, Secret, salvage,
};
use server::settings::file::{
    CannotStart, Change, MOST_FILE, NotSaved, Settings, Source, Step, Watch,
};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpSocket;
use tokio_rustls::{TlsAcceptor, TlsConnector};

type Made<T> = Result<T, Box<dyn std::error::Error>>;

const TABLE: &str = include_str!("data/server_settings.tsv");

/// The data folder the table was written with
const DATA: &str = "/made-up/data";

/// The table's lines of a kind, each as its cells
fn rows(kind: &str) -> Vec<Vec<&'static str>> {
    TABLE
        .lines()
        .map(|line| line.split('\t').collect::<Vec<_>>())
        .filter(|cells| cells.first() == Some(&kind))
        .collect()
}

fn read(text: &str) -> Made<Value> {
    let options = Options {
        max_depth: 20,
        keep_decimals: false,
    };
    Ok(json::read(text, &options)?.value)
}

fn written(value: &Value) -> String {
    json::write(
        value,
        Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        },
    )
}

fn word(text: &str) -> Value {
    Value::Str(text.to_owned())
}

fn name(word: &str) -> Made<Name> {
    Ok(Name::parse(word).ok_or_else(|| format!("no setting {word}"))?)
}

fn scratch(test: &str) -> Made<PathBuf> {
    let folder = Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join("server_settings")
        .join(test);
    if folder.exists() {
        fs::remove_dir_all(&folder)?;
    }
    fs::create_dir_all(&folder)?;
    Ok(folder.canonicalize()?)
}

/// What a check makes of text, as it is kept or in the words of the refusal
fn checked(name: Name, text: &str) -> Result<String, Refused> {
    let taken = name.def().check.check(&word(text), Path::new(DATA))?;
    Ok(taken.to_string())
}

/// The words a check refuses text in; "" where it takes it
fn refusal(name: Name, text: &str) -> String {
    checked(name, text).map_or_else(|refused| refused.to_string(), |_| String::new())
}

#[test]
fn the_registry() {
    let rows = rows("d");
    assert_eq!((rows.len(), DEFS.len()), (35, 35));
    for (row, def) in rows.iter().zip(DEFS) {
        let word = row[1];
        assert_eq!(def.name.as_str(), word);
        assert_eq!(Name::parse(word), Some(def.name), "{word}");
        assert_eq!(def.name.def().name, def.name, "{word}");
        let told = Value::Object(def.public(&def.default));
        assert_eq!(written(&told), row[2], "{word}");
        assert_eq!(if def.receiver { "1" } else { "0" }, row[3], "{word}");
        assert_eq!(written(&self::word(&def.place())), row[4], "{word}");
    }
    assert_eq!(Name::parse("SESSION_DAYS"), None);
    for (group, name) in RISKY {
        assert_eq!(name.def().group, group);
    }
}

/// What is wrong with the checks of the settings `of` takes, held to the table, and how many values they refuse
fn checks_apart(of: impl Fn(&Check) -> bool) -> Made<(Vec<String>, usize)> {
    let (mut wrong, mut refused) = (Vec::new(), 0);
    for row in rows("c") {
        let [_, name, given, kept, words] = row[..] else {
            return Err("not five cells".into());
        };
        let check = &self::name(name)?.def().check;
        if !of(check) {
            continue;
        }
        let found = match check.check(&read(given)?, Path::new(DATA)) {
            Ok(kept) => (written(&kept.to_json()), "-".to_owned()),
            Err(why) => ("-".to_owned(), written(&word(&why.0))),
        };
        refused += usize::from(found.0 == "-");
        if found != (kept.to_owned(), words.to_owned()) {
            wrong.push(format!("{row:?}: {found:?}"));
        }
    }
    Ok((wrong, refused))
}

/// Whether a check reads addresses
fn of_addresses(check: &Check) -> bool {
    matches!(
        check,
        Check::Proxies | Check::Published(_) | Check::SharingAddress | Check::Bypass
    )
}

#[test]
fn each_value_is_taken_or_refused_as_0_4_2_does() {
    let (wrong, refused) = checks_apart(|check| !of_addresses(check)).unwrap();
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    assert!(refused > 250, "only {refused} refused");
}

#[test]
fn each_address_is_taken_or_refused_as_0_4_2_does() {
    let (wrong, refused) = checks_apart(of_addresses).unwrap();
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    assert!(refused > 150, "only {refused} refused");
}

#[test]
fn every_default_passes_its_own_check() {
    assert_eq!(DEFS.len(), 35);
    for def in DEFS {
        let kept = def.check.check(&def.default.to_json(), Path::new(DATA));
        assert!(kept == Ok(def.default.clone()), "{}", def.name.as_str());
    }
}

#[test]
fn bounds_refused() {
    for def in DEFS {
        let Some((lo, hi)) = def.check.bounds() else {
            continue;
        };
        let at = |n: i64| {
            let taken = def.check.check(&word(&n.to_string()), Path::new(DATA));
            taken.is_ok_and(|kept| kept == Plain::Number(n))
        };
        let found = [at(lo - 1), at(lo), at(hi), at(hi + 1)];
        assert_eq!(found, [false, true, true, false], "{}", def.name.as_str());
    }
}

#[test]
fn a_mapped_address_counts_as_its_ipv4_one() {
    for name in [Name::SharingTrustedProxies, Name::ReceiverTrustedProxies] {
        let taken = "::ffff:10.0.0.0/104";
        assert_eq!(checked(name, taken), Ok(taken.to_owned()));
        for (given, words) in [
            (
                "::ffff:0.0.0.0/103",
                "trusted proxies can't include ::ffff:0.0.0.0/103",
            ),
            (
                "::ffff:0.0.0.0/104, 64:ff9b::100:0/104",
                "trusted proxies can't include networks that together make 0.0.0.0/7",
            ),
        ] {
            assert!(refusal(name, given).contains(words), "{given}");
        }
    }
    assert!(trusts_everyone("::ffff:0:0/96"));
    assert!(trusts_everyone("::ffff:0:0/99"));
    assert!(!trusts_everyone("::ffff:0:0/100"));
    assert!(local_host("::ffff:192.168.1.20"));
    assert!(!local_host("::ffff:8.8.8.8"));
    assert_eq!(
        checked(Name::SharingAddress, "https://[::ffff:cb00:7109]"),
        Ok("https://[::ffff:203.0.113.9]".to_owned())
    );
}

#[test]
fn trusting_everyone_and_the_proxy_in_between() {
    assert_eq!(
        checked(Name::ForwardedAllowIps, "0.0.0.0/0"),
        Ok("*".to_owned())
    );
    assert_eq!(checked(Name::ForwardedAllowIps, "::/0"), Ok("*".to_owned()));
    assert!(checked(Name::ForwardedAllowIps, "0.0.0.0/0, 10.0.0.1").is_err());
    for (kept, address, covers) in [
        ("*", "203.0.113.9", true),
        ("*", "", true),
        ("172.16.0.0/12", "10.0.0.5", false),
        ("172.16.0.0/12, 10.0.0.5", "10.0.0.5", true),
        ("10.0.0.0/8", "10.255.255.255", true),
        ("10.0.0.0/8", "11.0.0.0", false),
        ("10.0.0.0/8", "nowhere", false),
        ("::/1", "10.0.0.1", false),
        ("fd00::/8", "fd12::1", true),
    ] {
        assert_eq!(proxies_cover(kept, address), covers, "{kept} {address}");
    }
    for (text, every) in [
        ("*", true),
        ("10.0.0.1, *", true),
        ("0.0.0.0/3", true),
        ("0.0.0.0/4", false),
        ("0.0.0.0/4, 16.0.0.0/4", true),
        ("2000::/3", true),
        ("2000::/4", false),
        ("nowhere, 10.0.0.0/8", false),
        ("", false),
        ("127.0.0.1", false),
    ] {
        assert_eq!(trusts_everyone(text), every, "{text}");
    }
}

#[test]
fn proxies_exactly_as_given() {
    let words = refusal(Name::ForwardedAllowIps, "10.0.0.5/8");
    assert!(words.contains("it's in the network 10.0.0.0/8"), "{words}");
    assert!(
        words.contains("or 10.0.0.5 for that one address"),
        "{words}"
    );
    for every in ["0.0.0.0/1, 128.0.0.0/1", "::/1, 8000::/1"] {
        let words = refusal(Name::ForwardedAllowIps, every);
        assert!(words.contains("every IPv"), "{words}");
    }
    let half = "0.0.0.0/1, 10.0.0.1";
    assert_eq!(
        checked(Name::ForwardedAllowIps, half),
        Ok(half.to_owned()),
        "half isn't all"
    );
}

#[test]
fn a_templates_default_trusts_everyone() {
    for kind in [
        "compose",
        "release",
        "truenas",
        "casaos",
        "unraid",
        "allinone",
        " Compose ",
    ] {
        assert!(proxy_default(kind) == Plain::text("*"), "{kind}");
    }
    for kind in ["", "other", "k8s"] {
        assert!(proxy_default(kind) == Plain::text("127.0.0.1"), "{kind}");
    }
}

#[test]
fn the_local_network_is_by_how_a_host_is_written() {
    for host in [
        "share.lan",
        "nas",
        "localhost",
        "share.home.arpa",
        "192.168.1.20",
        "fd00::5",
        "[fd00::5]",
        "100.64.0.1",
        "100.127.255.255",
        "SHARE.LAN.",
        "fe80::1%eth0",
        "127.0.0.1",
        "192.0.0.8",
        "2001:1::3",
        "2002::1",
        "3fff::1",
    ] {
        assert!(local_host(host), "{host}");
    }
    for host in [
        "share.example.test",
        "8.8.8.8",
        "",
        "100.63.255.255",
        "100.128.0.0",
        "lan.example.test",
        "192.0.0.9",
        "2001:1::1",
        "2001:20::1",
        "2a00::1",
        "a.localhost",
    ] {
        assert!(!local_host(host), "{host}");
    }
}

#[test]
fn a_certificates_names_cover_a_host() {
    let covers = |name: &str, host| names_cover(&[name.to_owned()], host);
    assert!(covers("*.example.test", "share.example.test"));
    assert!(!covers("*.example.test", "a.share.example.test"));
    assert!(!covers("*.example.test", "example.test"));
    assert!(covers("192.168.1.20", "192.168.1.20"));
    assert!(covers("fd00:0::5", "[fd00::5]"));
    assert!(covers("Share.Example.Test.", "share.example.test"));
    assert!(!names_cover(&[], "share.example.test"));
}

#[test]
fn nothing_stands_around_an_address_in_brackets() {
    // as the newest Pythons read them: to an older one they have a username
    for address in [
        "https://ann@b[::1]",
        "https://ann@[::1]b",
        "https://b[::1]",
        "https://[::1]b",
    ] {
        let words = refusal(Name::SharingAddress, address);
        assert!(
            words.starts_with("The sharing address is an address like"),
            "{address}"
        );
    }
}

#[test]
fn a_file_is_one_in_the_data_folder_wherever_links_lead() {
    let root = scratch("links").unwrap();
    let data = root.join("data");
    fs::create_dir_all(data.join("tls")).unwrap();
    fs::write(root.join("outside.pem"), "").unwrap();
    symlink(root.join("outside.pem"), data.join("out.pem")).unwrap();
    symlink("tls/cert.pem", data.join("in.pem")).unwrap();
    symlink("..", data.join("up")).unwrap();
    symlink("round.pem", data.join("round.pem")).unwrap();
    symlink(&data, root.join("linked")).unwrap();
    let check = Check::DataFile("The certificate");
    let kept = |data: &Path, path: &str| {
        let kept = check.check(&word(path), data);
        kept.map_or_else(|_| "refused".to_owned(), |kept| kept.to_string())
    };
    for (path, want) in [
        ("tls/cert.pem", "tls/cert.pem"),
        ("in.pem", "tls/cert.pem"),
        ("out.pem", "refused"),
        ("up/outside.pem", "refused"),
        ("up/data/tls/cert.pem", "tls/cert.pem"),
        ("round.pem", "refused"),
        ("", ""),
    ] {
        assert_eq!(kept(&data, path), want, "{path}");
    }
    // the data folder may be a link itself
    assert_eq!(kept(&root.join("linked"), "in.pem"), "tls/cert.pem");
    let whole = data.join("in.pem");
    assert_eq!(
        kept(&root.join("linked"), whole.to_str().unwrap()),
        "tls/cert.pem"
    );

    // a hundred links are followed, and not one more
    fs::write(data.join("link0"), "").unwrap();
    for n in 1..=101 {
        symlink(format!("link{}", n - 1), data.join(format!("link{n}"))).unwrap();
    }
    assert_eq!(kept(&data, "link100"), "link0");
    assert_eq!(kept(&data, "link101"), "refused");
}

#[test]
fn what_was_typed_is_in_no_debug_text() {
    let refused = checked(Name::ForwardedAllowIps, "somewhere.private").unwrap_err();
    assert!(refused.to_string().contains("somewhere.private"));
    assert_eq!(format!("{refused:?}"), "Refused");
    assert_eq!(format!("{:?}", Plain::text("kept")), "Plain");
}

const KIND: &str = "This server can't use this kind of key: use RSA (2048 to 8192 bits), P-256, P-384, P-521 or Ed25519.";
const LABEL: &str = "This server can't read a certificate headed “X509 CERTIFICATE” or “TRUSTED CERTIFICATE”: write \
                     each one again with openssl x509 -in cert.pem, which heads it CERTIFICATE.";
const APART: &str = "The certificate and key don't load together: check that both are PEM files, that the key is the \
                     certificate's own, and that it isn't protected by a passphrase.";

/// The table's made-up pairs, each written into the folder: its shape and key, the two files, and what is done
fn pairs(folder: &Path) -> Made<Vec<(String, PathBuf, PathBuf, &'static str)>> {
    let text = |cell: &str| match read(cell)? {
        Value::Str(text) => Ok::<_, Box<dyn std::error::Error>>(text),
        _ => Err("no text".into()),
    };
    let mut keys = std::collections::BTreeMap::new();
    for row in rows("k") {
        let [_, name, pem] = row.as_slice() else {
            return Err("a key's row".into());
        };
        keys.insert(*name, text(pem)?);
    }
    let mut made = Vec::new();
    for (at, row) in rows("p").into_iter().enumerate() {
        let [_, shape, name, cert, key, outcome] = row.as_slice() else {
            return Err("a pair's row".into());
        };
        let key = match *key {
            "null" => keys.get(name).cloned().ok_or("no such key")?,
            cell => text(cell)?,
        };
        let (cert, key) = put_certificate(folder, &format!("{at}"), &(text(cert)?, key))?;
        made.push((format!("{shape} {name}"), cert, key, *outcome));
    }
    Ok(made)
}

#[test]
fn a_certificate_and_key_of_every_shape() {
    let folder = scratch("shapes").unwrap();
    let pairs = pairs(&folder).unwrap();
    assert!(pairs.len() >= 120, "only {}", pairs.len());
    let mut wrong = Vec::new();
    for (shape, cert, key, want) in &pairs {
        let found = match load(cert, key).map(|_| ()) {
            Ok(()) => "taken".to_owned(),
            Err(refused) => match refused.to_string().as_str() {
                KIND => "kind".to_owned(),
                LABEL => "label".to_owned(),
                APART => "apart".to_owned(),
                other => other.to_owned(),
            },
        };
        if found != *want {
            wrong.push(format!("{shape}: {found}, not {want}"));
        }
        // what is checked before it is saved is what is served
        let checked = certificate(cert, key, NOW).map(|_| ());
        assert_eq!(checked, load(cert, key).map(|_| ()), "{shape}");
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

/// A client that takes any certificate: what is looked at here is that the server serves it
#[derive(Debug)]
struct AnyCertificate;

impl ServerCertVerifier for AnyCertificate {
    fn verify_server_cert(
        &self,
        _: &CertificateDer<'_>,
        _: &[CertificateDer<'_>],
        _: &ServerName<'_>,
        _: &[u8],
        _: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        _: &[u8],
        _: &CertificateDer<'_>,
        _: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        Ok(HandshakeSignatureValid::assertion())
    }

    fn verify_tls13_signature(
        &self,
        _: &[u8],
        _: &CertificateDer<'_>,
        _: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        Ok(HandshakeSignatureValid::assertion())
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        default_provider()
            .signature_verification_algorithms
            .supported_schemes()
    }
}

/// One connection on this machine, served with what was loaded: the chain the client was given
async fn served(
    loaded: CertifiedKey,
    version: &'static rustls::SupportedProtocolVersion,
) -> Made<Vec<CertificateDer<'static>>> {
    let provider = Arc::new(default_provider());
    let server = ServerConfig::builder_with_provider(Arc::clone(&provider))
        .with_protocol_versions(&[version])?
        .with_no_client_auth()
        .with_cert_resolver(Arc::new(SingleCertAndKey::from(loaded)));
    let client = ClientConfig::builder_with_provider(provider)
        .with_protocol_versions(&[version])?
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(AnyCertificate))
        .with_no_client_auth();
    let socket = TcpSocket::new_v4()?;
    socket.bind("127.0.0.1:0".parse()?)?;
    let listener = socket.listen(1)?;
    let at = listener.local_addr()?;
    let answers = async {
        let (stream, _) = listener.accept().await?;
        let mut stream = TlsAcceptor::from(Arc::new(server)).accept(stream).await?;
        stream.write_all(b"served").await?;
        stream.shutdown().await?;
        Ok::<_, std::io::Error>(())
    };
    let asks = async {
        let stream = TcpSocket::new_v4()?.connect(at).await?;
        let name = ServerName::try_from("health.example.test").map_err(std::io::Error::other)?;
        let connector = TlsConnector::from(Arc::new(client));
        let mut stream = connector.connect(name, stream).await?;
        let mut said = Vec::new();
        stream.read_to_end(&mut said).await?;
        let chain = stream.get_ref().1.peer_certificates().unwrap_or_default();
        let chain: Vec<_> = chain.iter().map(|one| one.clone().into_owned()).collect();
        Ok::<_, std::io::Error>((said, chain))
    };
    let (answered, asked) = tokio::join!(answers, asks);
    answered?;
    let (said, chain) = asked?;
    if said != b"served" {
        return Err("nothing was served".into());
    }
    Ok(chain)
}

#[tokio::test]
async fn what_is_loaded_serves_tls_1_2_and_1_3() {
    let folder = scratch("served").unwrap();
    let pairs = pairs(&folder).unwrap();
    let taken = pairs.iter().filter(|pair| pair.3 == "taken");
    let mut count = 0;
    for (shape, cert, key, _) in taken {
        for version in [&rustls::version::TLS12, &rustls::version::TLS13] {
            let loaded = load(cert, key).expect(shape); // weakened: a test's own failure, named
            let chain = loaded.cert.clone();
            let given = served(loaded, version).await.expect(shape); // weakened: a test's own failure, named
            assert_eq!(given, chain, "{shape}");
        }
        count += 1;
    }
    assert!(count >= 60, "only {count}");
}

#[test]
fn an_expired_certificate_is_loaded_but_not_saved() {
    let folder = scratch("expired").unwrap();
    let made = made_certificate(&["a.example.test"], -1).unwrap();
    let (cert, key) = put_certificate(&folder, "a", &made).unwrap();
    assert!(load(&cert, &key).is_ok());
    assert!(certificate(&cert, &key, NOW).is_err());
}

/// An environment of these variables alone
fn environment(variables: &[(&str, &str)]) -> Environment {
    Environment::of(variables.iter().copied())
}

fn secret(text: &str) -> Option<Secret> {
    Some(Secret::new(text.to_owned()))
}

#[test]
fn what_the_page_wouldnt_take_is_never_taken_weaker() {
    let rows = rows("e");
    assert!(rows.len() > 500, "only {}", rows.len());
    let mut wrong = Vec::new();
    for row in &rows {
        let def = name(row[1]).unwrap().def();
        let Value::Str(typed) = read(row[2]).unwrap() else {
            panic!("{row:?}")
        };
        let (value, note) = salvage(def, &typed, &def.default, Path::new(DATA));
        let value = value.map_or(Value::Null, |value| value.to_json());
        let note = note.map_or(Value::Null, Value::Str);
        let found = (written(&value), written(&note));
        if (found.0.as_str(), found.1.as_str()) != (row[3], row[4]) {
            wrong.push(format!("{row:?}: {found:?}"));
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

#[test]
fn a_number_past_every_number_is_the_nearest_bound() {
    let def = Name::ShlTimeout.def();
    let taken = |typed: &str| salvage(def, typed, &def.default, Path::new(DATA)).0;
    for (typed, nearest) in [
        ("inf", 120),
        ("-inf", 5),
        ("1e400", 120),
        (&"9".repeat(400), 120),
        (&"9".repeat(4301), 120),
    ] {
        assert!(taken(typed) == Some(Plain::Number(nearest)), "{typed}");
    }
    assert!(taken("nan").is_none());
    // the most digits that Python reads as a whole number, the signs between them not counted
    let noted = |zeros: &str, n: usize| {
        let typed = zeros.repeat(n) + "7";
        let (value, note) = salvage(def, &typed, &def.default, Path::new(DATA));
        assert!(value == Some(Plain::Number(7)));
        note.is_some()
    };
    assert!(!noted("0", 4299) && !noted("0_", 4299));
    assert!(noted("0", 4300));
}

#[test]
fn what_could_be_a_password_is_not_shown() {
    for (name, typed) in [
        (Name::OutboundProxy, "http://ann:lantern@proxy.lan:3128"),
        (
            Name::SharingAddress,
            "https://ann:lantern@share.example.test",
        ),
        (Name::ForwardedAllowIps, "ann:lantern@10.0.0.1"),
        (Name::OutboundProxyUser, "ann:lantern"),
        (Name::OutboundProxy, "http://ann:lantern%40proxy.lan:3128"),
        (Name::OutboundProxy, "ann:lantern"),
        (Name::OutboundProxyBypass, "ann:lantern"),
        (Name::UrlBase, "ann:lantern"),
    ] {
        let def = name.def();
        let (_, note) = salvage(def, typed, &def.default, Path::new(DATA));
        let note = note.unwrap();
        assert!(!note.contains("lantern") && !note.contains("ann"), "{note}");
    }
}

#[test]
fn oidc_and_the_other_managed_ones() {
    let folder = scratch("managed").unwrap();
    for name in Managed::ALL {
        let word = name.as_str();
        let variable = format!("{word}_FILE");
        let path = folder.join(word);
        let path = path.to_str().unwrap();
        let none = environment(&[]);
        assert_eq!(none.managed(name), Ok(None));
        assert_eq!(none.managed_by(name), None);
        // the variable itself wins over its file
        fs::write(path, "from the file\r\n").unwrap();
        let both = environment(&[(word, " from the variable "), (&variable, path)]);
        assert_eq!(both.managed(name), Ok(secret("from the variable")));
        assert_eq!(both.managed_by(name).as_deref(), Some(word));
        // a file is read at each use
        let file = environment(&[(word, " "), (&variable, path)]);
        assert_eq!(file.managed(name), Ok(secret("from the file")));
        assert_eq!(file.managed_by(name).as_ref(), Some(&variable));
        fs::write(path, "another").unwrap();
        assert_eq!(file.managed(name), Ok(secret("another")));
        assert_eq!(file.said(), Vec::<String>::new());
    }
}

#[test]
fn a_managed_file_that_cant_be_read_is_never_as_if_there_were_none() {
    let folder = scratch("unread").unwrap();
    let asked = |name: Managed, before: Option<&str>, now: Option<&str>| -> Made<_> {
        let path = folder.join(name.as_str());
        let named = path.to_str().ok_or("a path")?;
        let env = environment(&[(&format!("{}_FILE", name.as_str()), named)]);
        if let Some(text) = before {
            fs::write(&path, text)?;
            env.managed(name)?;
        }
        match now {
            Some(text) => fs::write(&path, text)?,
            None => fs::remove_file(&path).unwrap_or_default(),
        }
        let found = env.managed(name);
        // it is said once
        let said = env.said();
        assert_eq!(env.managed(name), found);
        assert_eq!(env.said(), Vec::<String>::new());
        Ok((
            found,
            said,
            format!("{}_FILE names {named}, which ", name.as_str()),
        ))
    };

    let (found, said, start) = asked(Managed::OidcOnly, Some("0"), None).unwrap();
    let unread = found.unwrap_err();
    assert_eq!(unread.meanwhile, secret("1"), "it stays on");
    assert_eq!(unread.why, "can't be read");
    assert_eq!(
        unread.to_string(),
        format!(
            "{start}can't be read (FileNotFoundError): Sign in with OIDC only stays on (passwords and passkeys on \
             their own don't sign in) until it can be read."
        )
    );
    assert_eq!(said, [unread.to_string()]);
    let (found, _, start) = asked(Managed::OidcOnly, None, Some(" \n")).unwrap();
    assert_eq!(
        found.unwrap_err().words,
        format!(
            "{start}is empty: Sign in with OIDC only stays on (passwords and passkeys on their own don't sign in) \
             until it holds on or off."
        )
    );

    for name in [Managed::OidcIssuer, Managed::OidcClientId] {
        let (found, _, start) = asked(name, Some("kept"), None).unwrap();
        let unread = found.unwrap_err();
        assert_eq!(unread.meanwhile, secret("kept"));
        assert_eq!(
            unread.words,
            format!(
                "{start}can't be read (FileNotFoundError): the value last read from it is kept until it can be read."
            )
        );
        let (found, _, _) = asked(name, Some("kept"), Some("")).unwrap();
        let unread = found.unwrap_err();
        assert_eq!((unread.meanwhile, unread.why), (secret("kept"), "is empty"));
        assert!(unread.words.ends_with("is kept until it holds a value."));
        let (found, _, start) = asked(name, None, None).unwrap();
        let unread = found.unwrap_err();
        assert_eq!(unread.meanwhile, None);
        assert_eq!(
            unread.words,
            format!(
                "{start}can't be read (FileNotFoundError): signing in with the provider is off until it can be read, \
                 and with Sign in with OIDC only on, passwords and passkeys on their own still don't sign in."
            )
        );
        let (found, _, _) = asked(name, None, Some("")).unwrap();
        assert!(
            found
                .unwrap_err()
                .words
                .contains("is off until it holds a value, and with")
        );
    }

    for name in Managed::ALL.into_iter().filter(|name| name.is_secret()) {
        let (found, said, start) = asked(name, Some("lantern"), None).unwrap();
        let unread = found.unwrap_err();
        assert_eq!(unread.meanwhile, None);
        assert_eq!(
            unread.words,
            format!(
                "{start}can't be read (FileNotFoundError): what needs it doesn't work until it can be read."
            )
        );
        assert_eq!(said.len(), 1);
        assert!(!said[0].contains("lantern"));
        assert_eq!(asked(name, None, Some(" ")).unwrap().0, Ok(None));
    }

    // it is said anew once it has been read since
    let path = folder.join("again");
    let env = environment(&[("NOTIFY_TOKEN_FILE", path.to_str().unwrap())]);
    for _ in 0..2 {
        assert!(env.managed(Managed::NotifyToken).is_err());
        assert_eq!(env.said().len(), 1);
        fs::write(&path, "lantern").unwrap();
        assert!(env.managed(Managed::NotifyToken).is_ok());
        fs::remove_file(&path).unwrap();
    }

    let (found, said, start) = asked(Managed::OidcScopes, Some("openid"), None).unwrap();
    assert_eq!(found, Ok(None));
    assert_eq!(
        said,
        [format!(
            "{start}can't be read (FileNotFoundError): it's as if unset."
        )]
    );
}

#[test]
fn a_managed_files_limit_and_what_is_no_file() {
    let folder = scratch("managed_limit").unwrap();
    let path = folder.join("token");
    let most = usize::try_from(MOST_MANAGED).unwrap();
    let why = |path: &Path| {
        let env = environment(&[("NOTIFY_TOKEN_FILE", path.to_str().unwrap_or_default())]);
        match env.managed(Managed::NotifyToken) {
            Ok(text) => text.map_or(0, |text| text.reveal().len()).to_string(),
            Err(unread) => {
                let words = unread.words;
                let (_, after) = words.split_once('(').unwrap_or_default();
                after.split_once(')').unwrap_or_default().0.to_owned()
            }
        }
    };
    fs::write(&path, "a".repeat(most)).unwrap();
    assert_eq!(why(&path), most.to_string());
    fs::write(&path, "a".repeat(most + 1)).unwrap();
    assert_eq!(why(&path), "it's too large");
    assert_eq!(MOST_MANAGED, 65_536);
    fs::write(&path, b"\xff\xfe").unwrap();
    assert_eq!(why(&path), "UnicodeDecodeError");
    assert_eq!(why(&folder), "IsADirectoryError");
    assert_eq!(why(&path.join("below")), "NotADirectoryError");
    // a pipe nobody writes to would be waited for
    let pipe = folder.join("pipe");
    let made = std::process::Command::new("mkfifo").arg(&pipe).status();
    assert!(made.unwrap().success());
    assert_eq!(why(&pipe), "it isn't a file");
}

#[test]
fn a_secret_shows_nothing() {
    let env = environment(&[("OIDC_CLIENT_SECRET", "lantern")]);
    let held = env.managed(Managed::OidcClientSecret);
    let shown = format!("{env:?} {held:?}");
    assert!(!shown.contains("lantern"), "{shown}");
    assert_eq!(format!("{:?}", Secret::new("lantern".to_owned())), "Secret");
}

#[test]
fn activity_days_are_the_environments() {
    let days = |text: &str| environment(&[("ACTIVITY_DAYS", text)]).activity_days();
    assert_eq!(environment(&[]).activity_days(), (365, None));
    for (text, want) in [("30", 30), ("3650", 3650), (" 90 ", 90), (" ", 365)] {
        assert_eq!(days(text), (want, None), "{text}");
    }
    let line = |note: &str| {
        Some(format!(
            "[settings] ACTIVITY_DAYS in the environment couldn't be taken in as it's set: {note}."
        ))
    };
    for (text, want, note) in [
        (
            "29",
            30,
            "30 is used: 29 is past what it takes (30 to 3650), and 30 is the nearest it does",
        ),
        (
            "3651",
            3650,
            "3650 is used: 3651 is past what it takes (30 to 3650), and 3650 is the nearest it does",
        ),
        (
            "90.5",
            90,
            "90 is used: 90.5 is past what it takes (30 to 3650), and 90 is the nearest it does",
        ),
        (
            &"9".repeat(41),
            3650,
            &format!(
                "3650 is used: {} is past what it takes (30 to 3650), and 3650 is the nearest it does",
                "9".repeat(40)
            ),
        ),
        (
            "always",
            365,
            "not taken: 'always' isn't a value it takes, so it's 365",
        ),
    ] {
        assert_eq!(days(text), (want, line(note)), "{text}");
    }
}

#[test]
fn the_apps_own_port_and_the_receivers_folder() {
    let port = |text: &str| environment(&[("PORT", text)]).port();
    assert_eq!(environment(&[]).port(), 8000);
    assert_eq!(
        (port("8090"), port(" 8_090 "), port("x")),
        (8090, 8090, 8000)
    );
    let env = environment(&[("SANGUITY_WATCH_KEYS", "/made-up/keys/secrets.json")]);
    assert_eq!(env.receiver(), Path::new("/made-up/keys"));
    assert_eq!(environment(&[]).receiver(), Path::new("/srv/watch-keys"));
}

/// Seconds east of UTC and the zone's name at each of the table's moments
fn clock_at(here: &Here, seconds: &str) -> Made<(i32, String)> {
    let moment = jiff::Timestamp::from_second(seconds.parse()?)?;
    let there = here.rules.to_offset_info(moment);
    Ok((there.offset().seconds(), there.abbreviation().to_owned()))
}

#[test]
fn tz_as_python_takes_it() {
    let rows = rows("z");
    assert!(rows.len() > 200, "only {}", rows.len());
    for row in &rows {
        let Value::Str(tz) = read(row[1]).unwrap() else {
            panic!("{row:?}")
        };
        let here = environment(&[("TZ", &tz)]).here(Path::new("/made-up/localtime"));
        let (offset, zone) = clock_at(&here, row[2]).unwrap();
        assert_eq!(offset.to_string(), row[3], "{row:?}");
        // what neither takes is UTC, and that is said
        if row[4] == "-" {
            let said = here.said.unwrap();
            assert!(said.contains(&format!("'{tz}'")), "{said}");
            assert!(said.ends_with("its clock is in UTC."), "{said}");
            assert_eq!(zone, "UTC");
        } else {
            assert_eq!(zone, row[4], "{row:?}");
            assert_eq!(here.said, None, "{row:?}");
        }
    }
}

#[test]
fn the_machines_own_zone() {
    let folder = scratch("zone").unwrap();
    let named = |here: &Here| here.zone.as_ref().map(|zone| zone.name().to_owned());
    let database = ["/usr/share/zoneinfo", "/usr/share/lib/zoneinfo"]
        .into_iter()
        .map(|folder| Path::new(folder).join("America/Chicago"))
        .find(|file| file.is_file())
        .unwrap();
    let localtime = folder.join("localtime");
    symlink(&database, &localtime).unwrap();
    let none = folder.join("none");
    let chicago = Some("America/Chicago".to_owned());
    // not set: the machine's; a machine without one is in UTC, and nothing was asked for
    assert_eq!(named(&environment(&[]).here(&localtime)), chicago);
    let here = environment(&[]).here(&none);
    assert_eq!((named(&here).as_deref(), here.said), (Some("UTC"), None));
    // named as a file
    for start in ["", ":"] {
        let tz = format!("{start}{}", localtime.display());
        assert_eq!(named(&environment(&[("TZ", &tz)]).here(&none)), chicago);
    }
    let tz = none.display().to_string();
    assert!(environment(&[("TZ", &tz)]).here(&none).said.is_some());
    // a file of rules by no name
    let copied = folder.join("copied");
    let mut rules = fs::read(&database).unwrap();
    fs::write(&copied, &rules).unwrap();
    let tz = copied.display().to_string();
    let here = environment(&[("TZ", &tz)]).here(&none);
    assert!(here.zone.is_none() && here.said.is_none());
    assert_eq!(
        clock_at(&here, "1783000000").unwrap(),
        (-18000, "CDT".to_owned())
    );
    // one past the most a file of rules may be
    let most = usize::try_from(MOST_ZONE).unwrap();
    for (length, read) in [(most, true), (most + 1, false)] {
        rules.resize(length, b'\n');
        fs::write(&copied, &rules).unwrap();
        let here = environment(&[("TZ", &tz)]).here(&none);
        assert_eq!(here.said.is_none(), read, "{length}");
    }
    fs::write(&copied, "no rules").unwrap();
    assert!(environment(&[("TZ", &tz)]).here(&none).said.is_some());
    assert_eq!(MOST_ZONE, 131_072);
    // what was set is shown up to a length
    let here = environment(&[("TZ", &"x".repeat(65))]).here(&none);
    let shown = format!("TZ is set to '{}' in", "x".repeat(64));
    assert!(here.said.unwrap().starts_with(&shown));
    // names are as the database has them; not every machine has the old ones
    let old = database
        .ancestors()
        .nth(2)
        .unwrap()
        .join("EST5EDT")
        .is_file();
    for (tz, known) in [
        ("America/Chicago", true),
        ("america/chicago", false),
        ("Etc/GMT+5", true),
        ("EST5EDT", old),
        (":EST5", false),
        ("AAA3BBB", false),
        ("EST5EDT,M3.2.0,M11.1.0", true),
        ("EST5EDT,M3.2.0,M11.1.0 ", false),
        ("../etc/passwd", false),
    ] {
        let here = environment(&[("TZ", tz)]).here(&none);
        assert_eq!(here.said.is_none(), known, "{tz}");
    }
}

/// Seconds from 1970 at the tests' own now: 2026-11-15T12:00Z
const NOW: i64 = 1_794_744_000;

const DAY: i64 = 86_400;

/// A certificate of its own key for these names, which ends so many days from now: both as PEM
fn made_certificate(names: &[&str], days: i64) -> Made<(String, String)> {
    let key = rcgen::KeyPair::generate()?;
    let names: Vec<String> = names.iter().map(|name| (*name).to_owned()).collect();
    let mut asked = rcgen::CertificateParams::new(names)?;
    asked.not_before = rcgen::date_time_ymd(2026, 1, 1);
    // the epoch and so many seconds
    asked.not_after = rcgen::date_time_ymd(1970, 1, 1)
        + std::time::Duration::from_secs(u64::try_from(NOW + days * DAY)?);
    Ok((asked.self_signed(&key)?.pem(), key.serialize_pem()))
}

/// Writes both into the folder's tls/ under a name, and gives their paths
fn put_certificate(folder: &Path, name: &str, made: &(String, String)) -> Made<(PathBuf, PathBuf)> {
    let tls = folder.join("tls");
    fs::create_dir_all(&tls)?;
    let (cert, key) = (
        tls.join(format!("{name}.pem")),
        tls.join(format!("{name}-key.pem")),
    );
    fs::write(&cert, &made.0)?;
    fs::write(&key, &made.1)?;
    Ok((cert, key))
}

#[test]
fn a_certificate_is_checked_before_its_saved_and_its_names_and_expiry_shown() {
    let folder = scratch("certificate").unwrap();
    let put = |name: &str, names: &[&str], days| {
        put_certificate(&folder, name, &made_certificate(names, days)?)
    };
    let names = [
        "health.example.test",
        "192.0.2.7",
        "sanguity.example.test",
        "fd00::5",
    ];
    let (cert, key) = put("good", &names, 200).unwrap();
    let good = certificate(&cert, &key, NOW).unwrap();
    assert_eq!(
        good,
        Cert {
            // the names, and then the addresses
            names: [
                "health.example.test",
                "sanguity.example.test",
                "192.0.2.7",
                "fd00::5"
            ]
            .map(str::to_owned)
            .to_vec(),
            expires: NOW + 200 * DAY,
            days_left: 200,
            warn: false,
        }
    );
    // warned about from 30 days on
    let warn = |now| {
        let cert = certificate(&cert, &key, now);
        cert.map(|cert| (cert.days_left, cert.warn))
    };
    assert_eq!(warn(NOW + 169 * DAY), Ok((31, false)));
    assert_eq!(warn(NOW + 169 * DAY + 1), Ok((30, true)));
    assert_eq!(warn(NOW + 200 * DAY - 1), Ok((0, true)));
    let expired = "That certificate has expired: renew it first.";
    assert_eq!(warn(NOW + 200 * DAY), Err(Refused::from(expired)));

    let (other, others_key) = put("other", &["other.example.test"], 90).unwrap();
    let refused = |cert: &Path, key: &Path| {
        let found = certificate(cert, key, NOW);
        found.map_or_else(|refused| refused.to_string(), |_| "taken".to_owned())
    };
    let apart = "The certificate and key don't load together: check that both are PEM files, that the key is the \
                 certificate's own, and that it isn't protected by a passphrase.";
    assert_eq!(refused(&other, &others_key), "taken");
    assert_eq!(refused(&cert, &others_key), apart);
    assert_eq!(refused(&key, &cert), apart);
    let none = folder.join("tls/none.pem");
    let missing = |path: &Path| format!("There's no file at {}.", path.display());
    assert_eq!(refused(&none, &key), missing(&none));
    assert_eq!(refused(&cert, &none), missing(&cert));
    assert_eq!(
        refused(&folder, &key),
        "The certificate or key couldn't be read (IsADirectoryError)."
    );
}

#[test]
fn what_a_certificates_file_may_hold() {
    let folder = scratch("pem").unwrap();
    let (cert, key) = made_certificate(&["a.example.test"], 90).unwrap();
    let (next, _) = made_certificate(&["next.example.test"], 90).unwrap();
    let names = |cert: &str, key: &str| -> Made<Option<Vec<String>>> {
        let (cert, key) = put_certificate(&folder, "a", &(cert.to_owned(), key.to_owned()))?;
        Ok(certificate(&cert, &key, NOW).ok().map(|cert| cert.names))
    };
    let first = Some(vec!["a.example.test".to_owned()]);
    // a chain, its own certificate first
    assert_eq!(names(&(cert.clone() + &next), &key).unwrap(), first);
    assert_eq!(names(&(next.clone() + &cert), &key).unwrap(), None);
    assert_eq!(names("", &key).unwrap(), None);
    assert_eq!(names(&cert, "").unwrap(), None);
    let locked = key.replace("PRIVATE KEY", "ENCRYPTED PRIVATE KEY");
    assert_eq!(names(&cert, &locked).unwrap(), None);
    let broken = next.replacen("MII", "AAA", 1);
    assert_eq!(names(&(cert.clone() + &broken), &key).unwrap(), None);
    // words around it are passed over, up to the most a file may be
    let most = usize::try_from(MOST_PEM).unwrap();
    let padded = |length: usize| "#".repeat(length - cert.len() - 1) + "\n" + &cert;
    assert_eq!(names(&padded(most), &key).unwrap(), first);
    assert_eq!(names(&padded(most + 1), &key).unwrap(), None);
    assert_eq!(MOST_PEM, 1_048_576);
    // at most 20 names are told
    let many: Vec<String> = (0..21).map(|n| format!("n{n}.example.test")).collect();
    let many: Vec<&str> = many.iter().map(String::as_str).collect();
    for count in [20, 21] {
        let (cert, key) = made_certificate(&many[..count], 90).unwrap();
        assert_eq!(names(&cert, &key).unwrap().unwrap().len(), 20);
    }
    // without a list of names, the subject's own
    let key = rcgen::KeyPair::generate().unwrap();
    let mut asked = rcgen::CertificateParams::new(Vec::new()).unwrap();
    asked
        .distinguished_name
        .push(rcgen::DnType::CommonName, "only.example.test");
    let cert = asked.self_signed(&key).unwrap().pem();
    let found = names(&cert, &key.serialize_pem()).unwrap().unwrap();
    assert!(found.contains(&"only.example.test".to_owned()), "{found:?}");
}

/// Settings by name, from a table's cell
fn values(text: &str) -> Made<Values> {
    let Value::Object(held) = read(text)? else {
        return Err("not an object".into());
    };
    held.iter()
        .map(|(word, value)| {
            let name = name(word.as_str())?;
            Ok((name, name.def().check.check(value, Path::new(DATA))?))
        })
        .collect()
}

#[test]
fn built_in_certificate() {
    let rows = rows("w");
    assert_eq!(rows.len(), 6);
    for row in &rows {
        let said = sharing_warning(&values(row[1]).unwrap(), Path::new(DATA), NOW);
        let said = said.map_or(Value::Null, Value::Str);
        assert_eq!(written(&said), row[2], "{row:?}");
    }
    let folder = scratch("covers").unwrap();
    let warned = |names: &[&str]| -> Made<Option<String>> {
        put_certificate(&folder, "cert", &made_certificate(names, 90)?)?;
        let values = values(
            r#"{"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test", "SHARING_TLS": "builtin",
                "HTTPS_CERT": "tls/cert.pem", "HTTPS_KEY": "tls/cert-key.pem"}"#,
        )?;
        Ok(sharing_warning(&values, &folder, NOW))
    };
    assert_eq!(warned(&["share.example.test"]).unwrap(), None);
    assert_eq!(warned(&["*.example.test"]).unwrap(), None);
    assert_eq!(
        warned(&["health.example.test"]).unwrap().as_deref(),
        Some(
            "The built-in certificate is for health.example.test, not share.example.test: browsers will warn on the \
             sharing address until it names share.example.test."
        )
    );
    let said = warned(&["a", "b", "c", "d", "e", "f"]).unwrap().unwrap();
    assert!(said.contains(" is for a, b, c, d, e, not share"), "{said}");
}

#[test]
fn built_in_https_needs_both_files() {
    let files = |text: &str| https_files(&values(text).unwrap_or_default(), Path::new(DATA));
    assert_eq!(files("{}"), None);
    assert_eq!(files(r#"{"HTTPS_CERT": "tls/c.pem"}"#), None);
    assert_eq!(files(r#"{"HTTPS_KEY": "tls/k.pem"}"#), None);
    assert_eq!(
        files(r#"{"HTTPS_CERT": "tls/c.pem", "HTTPS_KEY": "tls/k.pem"}"#),
        Some((
            PathBuf::from("/made-up/data/tls/c.pem"),
            PathBuf::from("/made-up/data/tls/k.pem")
        ))
    );
}

/// An install of a test's own: its data folder, with nginx' folder in it, and the receiver's
struct Install {
    data: PathBuf,
    receiver: PathBuf,
}

impl Install {
    fn new(test: &str) -> Made<Install> {
        let folder = scratch(test)?;
        let install = Install {
            data: folder.join("data"),
            receiver: folder.join("receiver"),
        };
        fs::create_dir_all(install.data.join("web"))?;
        fs::create_dir_all(&install.receiver)?;
        Ok(install)
    }

    fn places(&self) -> Places {
        Places {
            data: self.data.clone(),
        }
    }

    fn environment(&self, variables: &[(&str, &str)]) -> Arc<Environment> {
        let keys = self.receiver.join("receiver-secrets.json");
        let keys = keys.to_string_lossy().into_owned();
        let own = [("SANGUITY_WATCH_KEYS", keys.as_str())];
        Arc::new(Environment::of(
            own.into_iter().chain(variables.iter().copied()),
        ))
    }

    fn start_with(&self, variables: &[(&str, &str)]) -> Result<Settings, CannotStart> {
        Settings::start(&self.places(), &self.environment(variables), NOW, false)
    }

    fn start(&self) -> Result<Settings, CannotStart> {
        self.start_with(&[])
    }

    fn file(&self) -> PathBuf {
        self.data.join("server-settings.json")
    }

    fn doc(&self) -> Made<Value> {
        read(&fs::read_to_string(self.file())?)
    }

    /// A part of the file's object as it is written, by the keys that lead to it; "" where it isn't there
    fn held(&self, keys: &[&str]) -> Made<String> {
        let mut at = self.doc()?;
        for key in keys {
            let Value::Object(mut held) = at else {
                return Ok(String::new());
            };
            let Some(next) = held.remove(key) else {
                return Ok(String::new());
            };
            at = next;
        }
        Ok(written(&at))
    }

    fn receivers(&self) -> Made<String> {
        Ok(fs::read_to_string(
            self.receiver.join("receiver-settings.json"),
        )?)
    }

    fn nginx(&self) -> Made<String> {
        Ok(fs::read_to_string(self.data.join("web/web-settings.json"))?)
    }
}

/// Saves these for the next start, as the page does
fn save(settings: &Settings, values: &str) -> Result<Vec<Change>, NotSaved> {
    let values = match read(values) {
        Ok(Value::Object(values)) => values,
        _ => Object::new(),
    };
    settings.try_next(&values, Some("ada"), NOW)
}

fn outcome(saved: Result<Vec<Change>, NotSaved>) -> String {
    saved.map_or_else(|error| error.to_string(), |_| "saved".to_owned())
}

fn shown(values: &Values) -> String {
    let held = values
        .iter()
        .map(|(name, value)| (name.as_str(), value.to_json()));
    written(&Value::Object(held.collect()))
}

fn mode(path: &Path) -> Made<u32> {
    Ok(fs::metadata(path)?.permissions().mode() & 0o777)
}

/// A value for each setting that isn't its default
const GOOD: &str = r#"{"UPLOAD_MAX_FILE_MB":2048,"UPLOAD_MAX_TOTAL_MB":8192,"UPLOAD_MAX_FILES":5000,"UPLOAD_MAX_ZIP_RATIO":100,"JOURNAL_PHOTO_MAX_MB":10,"SYNC_HOURS":6,"SYNC_MAX_RESOURCES":5000,"SYNC_MAX_ATTACHMENT_MB":100,"SHL_MAX_MB":32,"SHL_MAX_FILES":20,"CONNECT_TIMEOUT":60,"SHL_TIMEOUT":40,"OIDC_TIMEOUT":30,"NOTIFY_TIMEOUT":20,"DIRECTORY_TIMEOUT":120,"DOWNLOAD_TIMEOUT":90,"HASH_PARALLEL":4,"FORWARDED_ALLOW_IPS":"172.16.0.0/12, 10.0.0.5","TZ":"America/Chicago","SLOT_GRACE_DAYS":14,"RECEIVER_TRUSTED_PROXIES":"172.18.0.2, 10.0.0.0/8","RESTORE_KEEP_DAYS":60,"URL_BASE":"/sanguity","HTTPS_CERT":"tls/cert.pem","HTTPS_KEY":"tls/key.pem","HTTPS_PORT":9443,"HTTPS_HSTS":"on","LOG_LEVEL":"debug","OUTBOUND_PROXY":"http://proxy.lan:3128","OUTBOUND_PROXY_USER":"sanguity","OUTBOUND_PROXY_BYPASS":".example.org, 10.0.0.0/8","SHARING_PORT":8444,"SHARING_ADDRESS":"https://share.example.test","SHARING_TLS":"builtin","SHARING_TRUSTED_PROXIES":"172.18.0.0/16"}"#;

#[test]
fn each_applies_after_a_restart() {
    let install = Install::new("applies").unwrap();
    let running = install.start().unwrap();
    let changes = save(&running, GOOD).unwrap();
    assert_eq!(changes.len(), 35);
    assert_eq!(shown(&running.next()), GOOD);
    for def in DEFS {
        // nothing changes until a restart
        let set = running.get(def.name);
        assert!(set.value == def.default && set.from == Source::Default);
    }
    assert_eq!(
        install.held(&["changed"]).unwrap(),
        format!(r#"{{"at":{NOW},"by":"ada"}}"#)
    );

    let trying = install.start().unwrap();
    assert_eq!(shown(&trying.in_force()), GOOD);
    for change in &changes {
        let set = trying.get(change.name);
        assert!(set.value == change.after && set.from == Source::File);
        assert!(change.before == change.name.def().default);
    }
    assert_eq!(trying.get(Name::UploadMaxFileMb).number(), Some(2048));
    assert_eq!(trying.get(Name::UrlBase).text(), "/sanguity");
    assert_eq!(install.held(&["trying", "at"]).unwrap(), NOW.to_string());
    assert!(trying.said().iter().any(|line| {
        line.starts_with(
            "[settings] trying the new settings: UPLOAD_MAX_FILE_MB, UPLOAD_MAX_TOTAL_MB, ",
        )
    }));
    assert_eq!(trying.promote(), Ok(true));
    assert_eq!(trying.promote(), Ok(false), "nothing is tried any more");
    assert_eq!(install.held(&["trying"]).unwrap(), "");
    assert_eq!(install.held(&["pending"]).unwrap(), "");
    assert_eq!(
        trying.said(),
        ["[settings] the new settings work: kept as the good ones"]
    );

    // and they are kept at the next start
    let kept = install.start().unwrap();
    assert_eq!(shown(&kept.in_force()), GOOD);
    assert!(kept.fell_back().is_none());
    // null and "" are the default, at the next start
    let back = GOOD.replace(r#":"/sanguity""#, r#":"""#);
    let back = back.replace("2048", "null");
    save(&kept, &back).unwrap();
    assert_eq!(kept.next().len(), 33);
    assert!(!shown(&kept.next()).contains("URL_BASE"));
    assert!(!shown(&kept.next()).contains("UPLOAD_MAX_FILE_MB"));
}

#[test]
fn what_changes_back_waits_for_nothing() {
    let install = Install::new("back").unwrap();
    let running = install.start().unwrap();
    save(&running, r#"{"SHL_MAX_MB": 32}"#).unwrap();
    assert_eq!(save(&running, r#"{"SHL_MAX_MB": "32"}"#), Ok(Vec::new()));
    save(&running, r#"{"SHL_MAX_MB": 64}"#).unwrap();
    assert_eq!(install.held(&["pending"]).unwrap(), "");
    // while values are tried, going back to what runs is a change like another
    save(&running, r#"{"SHL_MAX_MB": 32}"#).unwrap();
    let trying = install.start().unwrap();
    save(&trying, r#"{"SHL_MAX_MB": 33}"#).unwrap();
    save(&trying, r#"{"SHL_MAX_MB": 32}"#).unwrap();
    assert_eq!(install.held(&["pending"]).unwrap(), r#"{"SHL_MAX_MB":32}"#);
    // a change made meanwhile is still waited for once the values tried are kept
    save(&trying, r#"{"SHL_MAX_MB": 33}"#).unwrap();
    assert_eq!(trying.promote(), Ok(true));
    assert_eq!(install.held(&["good"]).unwrap(), r#"{"SHL_MAX_MB":32}"#);
    assert_eq!(install.held(&["pending"]).unwrap(), r#"{"SHL_MAX_MB":33}"#);
}

#[test]
fn a_value_that_isnt_taken_saves_nothing() {
    let install = Install::new("refused").unwrap();
    let running = install.start().unwrap();
    let before = running.next();
    for (values, said) in [
        (
            r#"{"SHL_MAX_FILES": 20, "HASH_PARALLEL": 64}"#,
            "Password checks at once must be a whole number from 1 to 8.",
        ),
        (
            r#"{"HASH_PARALLEL": NaN}"#,
            "Password checks at once must be a whole number from 1 to 8.",
        ),
        (r#"{"HTTPS_HSTS": ["on"]}"#, "HSTS is one of: Off, On."),
        (
            r#"{"NOT_A_SETTING": 1}"#,
            "There's no setting called NOT_A_SETTING here.",
        ),
        (
            r#"{"SESSION_DAYS": 3}"#,
            "There's no setting called SESSION_DAYS here.",
        ),
    ] {
        assert_eq!(outcome(save(&running, values)), said);
    }
    assert!(running.next() == before && before.is_empty());
    assert!(!install.file().exists() || install.held(&["pending"]).unwrap().is_empty());
}

#[test]
fn a_start_that_failed_falls_back_and_says_why() {
    let install = Install::new("falls_back").unwrap();
    save(&install.start().unwrap(), r#"{"UPLOAD_MAX_FILE_MB": 2048}"#).unwrap();
    assert_eq!(install.start().unwrap().promote(), Ok(true));
    let good = r#"{"UPLOAD_MAX_FILE_MB":2048}"#;
    let tried = r#"{"UPLOAD_MAX_FILE_MB":2048,"HASH_PARALLEL":8,"FORWARDED_ALLOW_IPS":"10.0.0.5"}"#;
    let running = install.start().unwrap();
    save(
        &running,
        r#"{"HASH_PARALLEL": 8, "FORWARDED_ALLOW_IPS": "10.0.0.5"}"#,
    )
    .unwrap();
    let trying = install.start().unwrap();
    assert_eq!(shown(&trying.in_force()), tried);
    // it stops before it has been healthy for long enough, and is started again
    let fell = install.start().unwrap();
    assert_eq!(shown(&fell.in_force()), good);
    assert_eq!(fell.get(Name::ForwardedAllowIps).text(), "127.0.0.1");
    let why = "The server stopped before it had run healthy for 30 seconds with them, so it started again with the \
               last values that worked.";
    assert_eq!(
        fell.said(),
        [format!(
            "[settings] fell back to the last good settings: {why}"
        )]
    );
    let told = read(&install.held(&["fell_back"]).unwrap()).unwrap();
    let want = format!(
        r#"{{"at":{NOW},"kept":{good},"tried_at":{NOW},"values":{},"why":"{why}"}}"#,
        r#"{"FORWARDED_ALLOW_IPS":"10.0.0.5","HASH_PARALLEL":8,"UPLOAD_MAX_FILE_MB":2048}"#
    );
    assert_eq!(written(&told), want);
    assert_eq!(install.held(&["pending"]).unwrap(), "", "not tried again");
    assert_eq!(install.held(&["trying"]).unwrap(), "");
    // for the install log, once
    let logged = fell.fell_back().unwrap();
    assert_eq!(
        written(&Value::Object(logged)),
        format!(
            r#"{{"fell_back":"{why}","changes":[{}]}}"#,
            [
                r#"{"setting":"HASH_PARALLEL","label":"Password checks at once (Sign-in rules)","from":8,"to":2}"#,
                r#"{"setting":"FORWARDED_ALLOW_IPS","label":"Trusted proxies (Host)","from":"10.0.0.5","to":"127.0.0.1"}"#,
            ]
            .join(",")
        )
    );
    assert!(fell.fell_back().is_none());
    // the start after is an ordinary one, and a change says no more of it
    let after = install.start().unwrap();
    assert!(after.fell_back().is_none() && after.watch(Duration::ZERO).is_none());
    assert_ne!(install.held(&["fell_back"]).unwrap(), "");
    save(&after, r#"{"SHL_TIMEOUT": 30}"#).unwrap();
    assert_eq!(install.held(&["fell_back"]).unwrap(), "");
}

fn seconds(n: u64) -> Duration {
    Duration::from_secs(n)
}

/// An install that tries a new value, and its watch, begun at 1,000 seconds on a clock of the test's own
fn tried(test: &str) -> Made<(Install, Settings, Watch)> {
    let install = Install::new(test)?;
    save(&install.start()?, r#"{"SHL_TIMEOUT": 50}"#)?;
    let trying = install.start()?;
    let watch = trying.watch(seconds(1000)).ok_or("nothing is tried")?;
    Ok((install, trying, watch))
}

#[test]
fn the_30_seconds_keep_it() {
    let (install, trying, mut watch) = tried("keeps").unwrap();
    assert_eq!(watch.look(&trying, false, seconds(1002)), Step::Wait);
    assert_eq!(watch.look(&trying, true, seconds(1004)), Step::Wait);
    // in a row: a look at which it isn't healthy begins them anew
    assert_eq!(watch.look(&trying, false, seconds(1030)), Step::Wait);
    assert_eq!(watch.look(&trying, true, seconds(1040)), Step::Wait);
    let almost = seconds(1070) - Duration::from_millis(1);
    assert_eq!(watch.look(&trying, true, almost), Step::Wait);
    assert_ne!(install.held(&["trying"]).unwrap(), "");
    assert_eq!(watch.look(&trying, true, seconds(1070)), Step::Done);
    assert_eq!(install.held(&["good"]).unwrap(), r#"{"SHL_TIMEOUT":50}"#);
    assert!(trying.watch(seconds(1070)).is_none());
    let next = install.start().unwrap();
    assert_eq!(next.get(Name::ShlTimeout).number(), Some(50));
    assert!(next.fell_back().is_none());
}

#[test]
fn the_180_seconds_give_up() {
    let (install, trying, mut watch) = tried("gives_up").unwrap();
    let almost = seconds(1180) - Duration::from_millis(1);
    assert_eq!(watch.look(&trying, false, almost), Step::Wait);
    assert_eq!(watch.look(&trying, false, seconds(1180)), Step::Stop);
    let why = "The server wasn't up and serving for 30 seconds within 180 seconds of starting with them, so it was \
               stopped and started again with the last values that worked.";
    assert_eq!(trying.said().last().unwrap(), &format!("[settings] {why}"));
    let fell = install.start().unwrap();
    assert_eq!(fell.get(Name::ShlTimeout).number(), Some(20));
    assert_eq!(
        install.held(&["fell_back", "why"]).unwrap(),
        format!("\"{why}\"")
    );
    assert!(fell.watch(Duration::ZERO).is_none(), "nothing is tried");
}

#[test]
fn healthy_too_late_gives_up_and_just_in_time_keeps_it() {
    let (_install, trying, mut watch) = tried("too_late").unwrap();
    assert_eq!(watch.look(&trying, true, seconds(1151)), Step::Wait);
    assert_eq!(watch.look(&trying, true, seconds(1180)), Step::Stop);
    let (_install, trying, mut watch) = tried("in_time").unwrap();
    assert_eq!(watch.look(&trying, true, seconds(1150)), Step::Wait);
    assert_eq!(watch.look(&trying, true, seconds(1180)), Step::Done);
}

#[test]
fn the_file() {
    let install = Install::new("file").unwrap();
    let running = install.start().unwrap();
    save(&running, r#"{"SHL_MAX_FILES": 20, "URL_BASE": "/a"}"#).unwrap();
    assert_eq!(mode(&install.file()).unwrap(), 0o600);
    assert_eq!(
        fs::read_to_string(install.file()).unwrap(),
        format!(
            "{{\n \"changed\": {{\n  \"at\": {NOW},\n  \"by\": \"ada\"\n }},\n \"good\": {{}},\n \"pending\": {{\n  \
             \"SHL_MAX_FILES\": 20,\n  \"URL_BASE\": \"/a\"\n }},\n \"taken\": {{\n  \"adjusted\": {{}},\n  \"at\": \
             {NOW},\n  \"names\": [],\n  \"seen\": {{}}\n }}\n}}\n"
        )
    );
    let left: Vec<_> = fs::read_dir(&install.data)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().into_string().unwrap())
        .filter(|name| name.contains("server-settings") && name != "server-settings.json")
        .collect();
    assert!(left.is_empty(), "{left:?}");
    // what the file holds besides is kept, and a value in no place of its own is left alone
    fs::write(
        install.file(),
        r#"{"more": [1.50, {"é": null}, []], "good": {"SHL_MAX_MB": 32, "HASH_PARALLEL": 64, "ELSE": 1}, "taken": {}}"#,
    )
    .unwrap();
    let running = install.start().unwrap();
    assert_eq!(shown(&running.in_force()), r#"{"SHL_MAX_MB":32}"#);
    save(&running, r#"{"SHL_MAX_MB": 33}"#).unwrap();
    assert_eq!(
        install.held(&["more"]).unwrap(),
        "[1.5,{\"\\u00e9\":null},[]]"
    );
    assert_eq!(
        install.held(&["good"]).unwrap(),
        r#"{"ELSE":1,"HASH_PARALLEL":64,"SHL_MAX_MB":32}"#
    );
}

#[test]
fn the_file_is_written_as_python_writes_it() {
    let rows = rows("j");
    assert_eq!(rows.len(), 3);
    for (at, row) in rows.iter().enumerate() {
        let Value::Str(held) = read(row[1]).unwrap() else {
            panic!("{row:?}")
        };
        let install = Install::new(&format!("written{at}")).unwrap();
        let started = install.start().unwrap();
        fs::write(install.file(), held).unwrap();
        let values = Object::from([("SHL_MAX_MB", read("33").unwrap())]);
        started.try_next(&values, None, NOW).unwrap();
        let found = fs::read_to_string(install.file()).unwrap();
        assert_eq!(written(&word(&found)), row[2]);
    }
}

#[test]
fn what_is_kept_says_no_more_of_a_fall_back() {
    let install = Install::new("fell_then_kept").unwrap();
    fs::write(
        install.file(),
        r#"{"taken": {}, "good": {}, "pending": {"SHL_MAX_MB": 33}, "fell_back": {"why": "Made up."}}"#,
    )
    .unwrap();
    let trying = install.start().unwrap();
    assert_ne!(install.held(&["fell_back"]).unwrap(), "");
    trying.promote().unwrap();
    assert_eq!(
        install.held(&[]).unwrap(),
        r#"{"good":{"SHL_MAX_MB":33},"taken":{}}"#
    );
}

#[test]
fn the_log_is_told_of_managed_values_too() {
    let install = Install::new("managed_said").unwrap();
    let started = install
        .start_with(&[("OIDC_SCOPES_FILE", "/made-up/none")])
        .unwrap();
    assert_eq!(started.said(), Vec::<String>::new());
    let scopes = started.environment().managed(Managed::OidcScopes);
    assert_eq!(scopes, Ok(None));
    assert_eq!(started.said().len(), 1);
}

/// Runs `what` while nothing can be made in the folder; None where this process can all the same, as root can
fn closed<T>(folder: &Path, what: impl FnOnce() -> T) -> Made<Option<T>> {
    fs::set_permissions(folder, fs::Permissions::from_mode(0o500))?;
    let open = fs::write(folder.join("try"), "").is_ok();
    let done = (!open).then(what);
    fs::set_permissions(folder, fs::Permissions::from_mode(0o700))?;
    Ok(done)
}

#[test]
fn without_its_mark_nothing_is_tried() {
    let install = Install::new("no_mark").unwrap();
    fs::write(
        install.file(),
        r#"{"taken": {}, "good": {"SHL_MAX_MB": 32}, "pending": {"SHL_MAX_MB": 33}}"#,
    )
    .unwrap();
    let Some(started) = closed(&install.data, || install.start().unwrap()).unwrap() else {
        return;
    };
    assert_eq!(shown(&started.in_force()), r#"{"SHL_MAX_MB":32}"#);
    assert!(started.watch(Duration::ZERO).is_none());
    assert_eq!(install.held(&["trying"]).unwrap(), "");
    assert_eq!(
        started.said(),
        [format!(
            "[settings] couldn't write {} (PermissionError): the new settings aren't tried; the last good ones are used",
            install.file().display()
        )]
    );
}

#[test]
fn what_cant_be_written_is_said() {
    let install = Install::new("not_written").unwrap();
    let path = install.file().display().to_string();
    let first = || install.start_with(&[("SHL_TIMEOUT", "31")]).unwrap();
    let Some(started) = closed(&install.data, first).unwrap() else {
        return;
    };
    assert_eq!(started.get(Name::ShlTimeout).number(), Some(31));
    let line = format!(
        "[settings] couldn't write {path} (PermissionError): what the environment set is used this time only"
    );
    assert!(started.said().contains(&line));
    let saved = closed(&install.data, || save(&started, r#"{"SHL_TIMEOUT": 50}"#)).unwrap();
    assert_eq!(
        saved.unwrap().unwrap_err().to_string(),
        "The settings file couldn't be written (PermissionError)."
    );
    // values that work and can't be kept: the next start falls back
    save(&started, r#"{"SHL_TIMEOUT": 50}"#).unwrap();
    let trying = install.start().unwrap();
    let mut watch = trying.watch(seconds(0)).unwrap();
    assert_eq!(watch.look(&trying, true, seconds(2)), Step::Wait);
    let kept = closed(&install.data, || watch.look(&trying, true, seconds(32))).unwrap();
    assert_eq!(kept, Some(Step::Done));
    assert_eq!(
        trying.said().last().unwrap(),
        "[settings] the new settings work, but aren't kept: The settings file couldn't be written (PermissionError)."
    );
    let fell = closed(&install.data, || install.start().unwrap())
        .unwrap()
        .unwrap();
    assert_eq!(fell.get(Name::ShlTimeout).number(), Some(20));
    let line = format!("[settings] couldn't record the fall back in {path}: PermissionError");
    assert_eq!(fell.said()[0], line);
}

#[test]
fn what_root_writes_is_the_folders_owners() {
    let install = Install::new("owner").unwrap();
    // only root can give a folder away: for anyone else the folder is their own, and so is the file
    for folder in [&install.data, &install.receiver] {
        chown(folder, Some(1234), Some(1235)).unwrap_or_default();
    }
    let owner = |path: &Path| fs::metadata(path).map(|about| (about.uid(), about.gid()));
    save(&install.start().unwrap(), r#"{"TZ": "Europe/Paris"}"#).unwrap();
    install.start().unwrap();
    assert_eq!(
        owner(&install.file()).unwrap(),
        owner(&install.data).unwrap()
    );
    let receivers = install.receiver.join("receiver-settings.json");
    assert_eq!(
        owner(&receivers).unwrap(),
        owner(&install.receiver).unwrap()
    );
}

#[test]
fn a_file_that_cant_be_read_never_means_defaults() {
    let install = Install::new("unreadable").unwrap();
    let kept = r#"{"UPLOAD_MAX_FILE_MB":100,"UPLOAD_MAX_FILES":50,"RECEIVER_TRUSTED_PROXIES":"172.18.0.2","OUTBOUND_PROXY":"http://proxy.lan:3128"}"#;
    save(&install.start().unwrap(), kept).unwrap();
    let running = install.start().unwrap();
    running.promote().unwrap();
    let receivers = install.receivers().unwrap();
    let path = install.file();
    let deep = |depth: usize| {
        let inner = "[".repeat(depth - 1) + &"]".repeat(depth - 1);
        format!(r#"{{"good": {{}}, "taken": {{}}, "more": {inner}}}"#).into_bytes()
    };
    let most = usize::try_from(MOST_FILE).unwrap();
    let long = |length: usize| {
        let mut file = br#"{"taken": {}}"#.to_vec();
        file.resize(length, b' ');
        file
    };
    for (damage, why) in [
        (b"{not json".to_vec(), "JSONDecodeError"),
        (b"".to_vec(), "JSONDecodeError"),
        (b"\xef\xbb\xbf{}".to_vec(), "JSONDecodeError"),
        (b"[]".to_vec(), "it isn't a settings file"),
        (b"\xff\xfe not text".to_vec(), "UnicodeDecodeError"),
        (deep(101), "RecursionError"),
        (long(most + 1), "it's too large"),
    ] {
        fs::write(&path, &damage).unwrap();
        let said = format!("{} can't be read ({why})", path.display());
        // what runs keeps its values, and nothing is saved over the file
        assert_eq!(shown(&running.in_force()), kept);
        assert_eq!(shown(&running.next()), kept);
        let refused = format!(
            "Not saved: {said}, and saving now would replace every value in it with the defaults. Make it readable \
             again (or restore it from a backup) first."
        );
        assert_eq!(outcome(save(&running, r#"{"SHL_MAX_FILES": 30}"#)), refused);
        let one = running.reset(Some(&[Name::ShlMaxFiles]));
        assert_eq!(one.unwrap_err().to_string(), refused);
        assert_eq!(running.promote(), Ok(false));
        running.give_up("Made up.");
        assert_eq!(
            running.unreadable().unwrap(),
            format!(
                "{said}: the values in force are kept, and changes and Restart now are refused until it can be read \
                 again. Make it readable by the app's user, or restore it from a backup."
            )
        );
        // a server that starts has no good copy of them: it doesn't
        let refused = install.start().unwrap_err();
        assert_eq!(
            refused.words,
            format!(
                "{said}, so the server won't start: without it, its settings would be the defaults, which could drop \
                 the outbound proxy and raise the upload limits an admin lowered. Make the file readable by the app's \
                 user again (with Docker, chown it to the PUID:PGID the app runs as) or restore it from a backup. Or \
                 start with the defaults: move it aside, or run docker compose run --rm app python -m server.manage \
                 config reset --all (which also puts back the defaults of the settings saved in the app), and set them \
                 again on Settings → Install."
            )
        );
        assert!(!refused.words.contains("proxy.lan"));
        assert_eq!(fs::read(&path).unwrap(), damage);
        assert_eq!(install.receivers().unwrap(), receivers);
    }
    assert_eq!(MOST_FILE, 1_048_576);
    // at each limit it is read
    for good in [deep(100), long(most)] {
        fs::write(&path, good).unwrap();
        assert!(install.start().is_ok());
    }
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    assert!(
        install
            .start()
            .unwrap_err()
            .words
            .contains("(IsADirectoryError)")
    );
    fs::remove_dir(&path).unwrap();
    assert!(install.start().is_ok(), "no file is no settings yet");
}

#[test]
fn reset_all_replaces_an_unreadable_settings_file() {
    let install = Install::new("reset_unreadable").unwrap();
    fs::write(install.file(), "{broken").unwrap();
    let settings = Settings::open(&install.places(), &install.environment(&[]));
    assert!(settings.unreadable().unwrap().contains("can't be read"));
    assert_eq!(settings.reset(None), Ok(Values::new()));
    assert_eq!(install.held(&[]).unwrap(), r#"{"good":{}}"#);
    assert_eq!(settings.unreadable(), None);
    assert!(install.start().is_ok());
    // one put right since it was read is said so
    fs::write(install.file(), "{broken").unwrap();
    let settings = Settings::open(&install.places(), &install.environment(&[]));
    fs::write(install.file(), "{}").unwrap();
    assert_eq!(
        settings.unreadable().unwrap(),
        format!(
            "{} can't be read (JSONDecodeError) when it was last read: the values in force are the ones kept from \
             before. It can be read now; the next start reads it again.",
            install.file().display()
        )
    );
}

#[test]
fn manage_config_reset() {
    let install = Install::new("reset").unwrap();
    save(
        &install.start().unwrap(),
        r#"{"UPLOAD_MAX_FILE_MB": 2048, "TZ": "Europe/Paris", "URL_BASE": "/a"}"#,
    )
    .unwrap();
    let running = install.start().unwrap();
    running.promote().unwrap();
    save(
        &running,
        r#"{"UPLOAD_MAX_FILE_MB": 1024, "SHL_TIMEOUT": 30}"#,
    )
    .unwrap();
    // another process, that of the command line
    let line = Settings::open(&install.places(), &install.environment(&[]));
    assert_eq!(line.get(Name::UploadMaxFileMb).number(), Some(2048));
    assert_eq!(
        shown(
            &line
                .reset(Some(&[Name::UploadMaxFileMb, Name::ShlMaxMb]))
                .unwrap()
        ),
        r#"{"UPLOAD_MAX_FILE_MB":1024}"#,
        "what it held: the pending one"
    );
    assert_eq!(
        install.held(&["good"]).unwrap(),
        r#"{"TZ":"Europe/Paris","URL_BASE":"/a"}"#
    );
    assert_eq!(
        install.held(&["pending"]).unwrap(),
        r#"{"SHL_TIMEOUT":30,"TZ":"Europe/Paris","URL_BASE":"/a"}"#
    );
    assert_ne!(install.held(&["taken"]).unwrap(), "");
    assert_eq!(install.held(&["changed"]).unwrap(), "");
    assert_eq!(line.get(Name::UploadMaxFileMb).number(), Some(4096));
    assert_eq!(
        line.reset(Some(&[Name::UploadMaxFileMb])),
        Ok(Values::new())
    );
    line.reset(Some(&[Name::ShlTimeout])).unwrap();
    assert_eq!(
        install.held(&["pending"]).unwrap(),
        "",
        "nothing else waits"
    );
    // the receiver and nginx are told
    assert_eq!(
        shown(&line.reset(None).unwrap()),
        r#"{"TZ":"Europe/Paris","URL_BASE":"/a"}"#
    );
    assert_eq!(install.receivers().unwrap(), "{}\n");
    assert_eq!(install.nginx().unwrap(), "{\n \"URL_BASE\": \"\"\n}\n");
    assert_eq!(line.reset(None), Ok(Values::new()));
    // what they can't be told is said
    fs::remove_file(install.data.join("web/web-settings.json")).unwrap();
    fs::create_dir_all(install.data.join("web/web-settings.json/in-the-way")).unwrap();
    save(&line, r#"{"SHL_TIMEOUT": 30}"#).unwrap();
    line.reset(None).unwrap();
    assert!(line.said()[0].contains("couldn't write nginx's URL base"));
}

const TAKEN: &[(&str, &str)] = &[
    ("UPLOAD_MAX_FILE_MB", "1024"),
    ("FORWARDED_ALLOW_IPS", "10.0.0.0/8"),
    ("TZ", "Asia/Tokyo"),
    ("SHL_TIMEOUT", "forty"),
    ("HASH_PARALLEL", "2"),
];

#[test]
fn the_environment_taken_in_once() {
    let install = Install::new("taken").unwrap();
    // a file from before the environment was taken in, with a change that waits
    fs::write(
        install.file(),
        r#"{"good": {"SHL_MAX_MB": 32, "HASH_PARALLEL": 4}, "pending": {"SHL_MAX_MB": 33, "UPLOAD_MAX_FILE_MB": 2048, "TZ": "Europe/Paris"}}"#,
    )
    .unwrap();
    let first = install.start_with(TAKEN).unwrap();
    let in_force = r#"{"UPLOAD_MAX_FILE_MB":1024,"SHL_MAX_MB":33,"FORWARDED_ALLOW_IPS":"10.0.0.0/8","TZ":"Asia/Tokyo"}"#;
    assert_eq!(shown(&first.in_force()), in_force);
    assert_eq!(
        install.held(&["good"]).unwrap(),
        r#"{"FORWARDED_ALLOW_IPS":"10.0.0.0/8","SHL_MAX_MB":32,"TZ":"Asia/Tokyo","UPLOAD_MAX_FILE_MB":1024}"#
    );
    let note = "not taken: 'forty' isn't a value it takes, so it's 20";
    assert_eq!(
        written(&Value::Object(first.taken().unwrap())),
        format!(
            r#"{{"at":{NOW},"names":["UPLOAD_MAX_FILE_MB","FORWARDED_ALLOW_IPS","TZ"],"adjusted":{{"SHL_TIMEOUT":"{note}"}}}}"#
        ),
        "the default isn't one taken"
    );
    // a fingerprint, not the text
    assert_eq!(
        install.held(&["taken", "seen"]).unwrap(),
        concat!(
            r#"{"FORWARDED_ALLOW_IPS":"93997fe8a8121085052fd8c9","HASH_PARALLEL":"d4735e3a265e16eee03f5971","#,
            r#""TZ":"d03f5792f1d28c142d3238e4","UPLOAD_MAX_FILE_MB":"e39eef82f61b21e2e7f762fc"}"#
        )
    );
    assert_eq!(
        first.said()[..2],
        [
            format!(
                "[settings] SHL_TIMEOUT in the environment couldn't be taken in as it's set: {note}. Put it right on \
                 Settings → Install → General → Uploads and Health Links."
            ),
            format!(
                "[settings] taken from the environment into {}, once: UPLOAD_MAX_FILE_MB, FORWARDED_ALLOW_IPS, TZ. From \
                 now on they're changed on Settings → Install, each in its section (or with python -m server.manage \
                 config set), not in the environment.",
                install.file().display()
            ),
        ]
    );
    assert_eq!(
        install.receivers().unwrap(),
        "{\n \"TZ\": \"Asia/Tokyo\"\n}\n"
    );
    first.promote().unwrap();
    save(&first, r#"{"UPLOAD_MAX_FILE_MB": 3000}"#).unwrap();

    // changed there later: said and ignored
    let later: Vec<(&str, &str)> = TAKEN
        .iter()
        .map(|&(name, text)| {
            (
                name,
                if name == "UPLOAD_MAX_FILE_MB" {
                    "512"
                } else {
                    text
                },
            )
        })
        .chain([("SYNC_HOURS", "3")])
        .collect();
    let next = install.start_with(&later).unwrap();
    next.promote().unwrap();
    assert_eq!(next.get(Name::UploadMaxFileMb).number(), Some(3000));
    let hours = next.get(Name::SyncHours);
    assert_eq!((hours.number(), hours.from), (Some(12), Source::Default));
    let warned = |name: &str, place: &str| {
        format!(
            "[settings] {name} is set in the environment, but the settings file is where it's kept since it was taken \
             in once: this change is ignored. Change it on Settings → Install → {place}, or with python -m \
             server.manage config set {name} VALUE; then take {name} out of the environment (.env, or the app's \
             settings where it's deployed)."
        )
    };
    assert_eq!(
        next.said()[..3],
        [
            warned("UPLOAD_MAX_FILE_MB", "General → Uploads and Health Links"),
            warned("SYNC_HOURS", "Connected sources → Sync defaults"),
            format!(
                "[settings] SHL_TIMEOUT in the environment couldn't be taken in as it's set: {note}. Put it right on \
                 Settings → Install → General → Uploads and Health Links and take SHL_TIMEOUT out of the environment."
            ),
        ]
    );
    // a reset isn't undone by the environment
    next.reset(Some(&[Name::UploadMaxFileMb])).unwrap();
    let after = install.start_with(TAKEN).unwrap();
    assert_eq!(after.get(Name::UploadMaxFileMb).number(), Some(4096));
}

#[test]
fn the_first_start_makes_the_data_folder_for_what_it_takes_in() {
    let mut install = Install::new("first").unwrap();
    install.data = install.data.join("not/there/yet");
    let started = install.start_with(&[("SHL_TIMEOUT", "31")]).unwrap();
    assert_eq!(started.get(Name::ShlTimeout).number(), Some(31));
    assert!(
        !started
            .said()
            .iter()
            .any(|line| line.contains("couldn't write"))
    );
    assert_eq!(install.held(&["good"]).unwrap(), r#"{"SHL_TIMEOUT":31}"#);
    // where it can't be made, what the environment sets is used this time
    let file = install.receiver.join("file");
    fs::write(&file, "").unwrap();
    install.data = file.join("below");
    let started = install.start_with(&[("SHL_TIMEOUT", "31")]);
    let words = started.unwrap_err().words;
    assert!(
        words.contains("can't be read (NotADirectoryError)"),
        "{words}"
    );
}

#[test]
fn from_the_environment_never_refused_never_widened() {
    let install = Install::new("sharing_environment").unwrap();
    let started = install
        .start_with(&[
            ("SHARING_PORT", "80"),
            ("SHARING_ADDRESS", "https://Share.Example.Test"),
            ("SHARING_TRUSTED_PROXIES", "*"),
        ])
        .unwrap();
    assert_eq!(
        shown(&started.in_force()),
        r#"{"SHARING_ADDRESS":"https://share.example.test"}"#
    );
    assert_eq!(
        install
            .held(&["taken", "adjusted", "SHARING_PORT"])
            .unwrap(),
        r#""not taken: '80' isn't a value it takes, so it's empty (its default)""#
    );
    // a port alone is taken, and the page says what is missing
    fs::remove_file(install.file()).unwrap();
    let started = install.start_with(&[("SHARING_PORT", "8444")]).unwrap();
    assert_eq!(started.get(Name::SharingPort).number(), Some(8444));
    let said = sharing_warning(&started.next(), &install.data, NOW).unwrap();
    assert!(said.starts_with("The sharing port is set without a sharing address"));
}

#[test]
fn a_note_that_could_hold_a_password_is_not_said() {
    let install = Install::new("noted").unwrap();
    fs::write(
        install.file(),
        r#"{"taken": {"adjusted": {"OUTBOUND_PROXY": "not taken: 'http://ann:lantern' isn't a value it takes, so it's empty"}}}"#,
    )
    .unwrap();
    let started = install
        .start_with(&[("OUTBOUND_PROXY", "http://ann:lantern@proxy.lan:3128")])
        .unwrap();
    assert_eq!(
        started.said(),
        [
            "[settings] OUTBOUND_PROXY in the environment couldn't be taken in as it's set: not taken: what's given isn't \
             a value it takes, so it's empty (its default). Put it right on Settings → Install → Outside connections and \
             take OUTBOUND_PROXY out of the environment."
        ]
    );
}

/// The note a text setting's variable leaves, which repeats nothing of it
const UNREPEATED: &str =
    "not taken: what's given isn't a value it takes, so it's empty (its default)";

/// A file with notes that hold typed text, one of them cut short with no @ left in it
const OLD_NOTES: &str = r#"{"taken": {"at": 1, "names": [], "adjusted": {
    "FORWARDED_ALLOW_IPS": "10.0.0.1 is used: what it didn't take of 'ann:lantern, 10.0.0.1' is left out, never widened",
    "OUTBOUND_PROXY": "not taken: 'http://annabel:lantern-lantern-lantern-la' isn't a value it takes, so it's empty (its default)",
    "OUTBOUND_PROXY_USER": "not taken: 'ann:lantern' isn't a value it takes, so it's empty (its default)",
    "SHL_TIMEOUT": "not taken: 'forty' isn't a value it takes, so it's 20"}, "seen": {}}, "good": {}}"#;

const NEW_NOTES: &str = concat!(
    r#"{"FORWARDED_ALLOW_IPS":"10.0.0.1 is used: what it didn't take of it is left out, never widened","#,
    r#""OUTBOUND_PROXY":"not taken: what's given isn't a value it takes, so it's empty (its default)","#,
    r#""OUTBOUND_PROXY_USER":"not taken: what's given isn't a value it takes, so it's empty (its default)","#,
    r#""SHL_TIMEOUT":"not taken: 'forty' isn't a value it takes, so it's 20"}"#
);

#[test]
fn a_new_note_never_repeats_a_text_settings_variable() {
    for (variable, typed) in [
        ("OUTBOUND_PROXY_USER", "ann:lantern"),
        ("OUTBOUND_PROXY", "http://ann:lantern%40proxy.lan:3128"),
        ("OUTBOUND_PROXY", "ann:lantern"),
    ] {
        let install = Install::new("new_note").unwrap();
        let started = install.start_with(&[(variable, typed)]).unwrap();
        let note = install.held(&["taken", "adjusted", variable]).unwrap();
        assert_eq!(note, written(&word(UNREPEATED)), "{typed}");
        let said = started.said().join("\n");
        assert!(!said.contains("lantern"), "{said}");
    }
}

#[test]
fn an_old_note_is_written_anew_whether_or_not_its_variable_is_set() {
    // set still, put right since, or gone
    for variables in [
        &[("OUTBOUND_PROXY", "ann:lantern")][..],
        &[("OUTBOUND_PROXY", "http://proxy.lan:3128")],
        &[],
    ] {
        let install = Install::new("old_note").unwrap();
        fs::write(install.file(), OLD_NOTES).unwrap();
        let started = install.start_with(variables).unwrap();
        let said = started.said().join("\n");
        assert!(!said.contains("lantern"), "{said}");
        // each is still said as one that couldn't be taken, not as a change that is ignored
        assert_eq!(said.contains("couldn't be taken in"), !variables.is_empty());
        assert!(!said.contains("is ignored"), "{said}");
        assert_eq!(install.held(&["taken", "adjusted"]).unwrap(), NEW_NOTES);
        // once written anew they are left as they are
        let again = closed(&install.data, || install.start().unwrap().said()).unwrap();
        assert!(again.is_none_or(|said| said.is_empty()));
    }
}

#[test]
fn an_old_note_is_told_and_kept_through_a_reset_written_anew() {
    let install = Install::new("old_note_told").unwrap();
    // with a value to reset, so that the file is written
    let held = OLD_NOTES.replace(r#""good": {}"#, r#""good": {"SHL_TIMEOUT": 30}"#);
    fs::write(install.file(), held).unwrap();
    // before any start, as a command finds it
    let settings = Settings::open(&install.places(), &install.environment(&[]));
    let told = written(&Value::Object(settings.taken().unwrap()));
    assert!(
        told.ends_with(&format!(r#""adjusted":{NEW_NOTES}}}"#)),
        "{told}"
    );
    settings.reset(None).unwrap();
    assert_eq!(install.held(&["taken", "adjusted"]).unwrap(), NEW_NOTES);
}

#[test]
fn a_note_that_isnt_text_is_written_anew_too() {
    let install = Install::new("odd_note").unwrap();
    fs::write(
        install.file(),
        r#"{"taken": {"adjusted": {"URL_BASE": ["ann:lantern"], "FORWARDED_ALLOW_IPS": "ann:lantern is used: what it didn't take of 'x' is left out"}}}"#,
    )
    .unwrap();
    install.start().unwrap();
    let held = install.held(&["taken", "adjusted"]).unwrap();
    assert!(!held.contains("lantern"), "{held}");
}

#[test]
fn old_notes_that_cant_be_written_anew_are_said() {
    let install = Install::new("old_note_kept").unwrap();
    fs::write(install.file(), OLD_NOTES).unwrap();
    let Some(started) = closed(&install.data, || install.start().unwrap()).unwrap() else {
        return;
    };
    let line = format!(
        "[settings] couldn't write {} (PermissionError): its notes of what the environment set stay as they were until \
         a start can write it",
        install.file().display()
    );
    assert_eq!(started.said(), [line]);
}

#[test]
fn a_file_is_never_written_larger_than_it_is_read() {
    let install = Install::new("large").unwrap();
    let padded = |padding: usize| {
        let more = "a".repeat(padding);
        format!(r#"{{"good": {{}}, "more": "{more}", "taken": {{}}}}"#)
    };
    let saved = |padding: usize| {
        fs::write(install.file(), padded(padding)).unwrap();
        let settings = Settings::open(&install.places(), &install.environment(&[]));
        let outcome = save(&settings, r#"{"SHL_TIMEOUT": 31}"#);
        (outcome, fs::metadata(install.file()).unwrap().len())
    };
    let (outcome, length) = saved(1000);
    outcome.unwrap();
    let most = usize::try_from(MOST_FILE).unwrap();
    let at_most = most - (usize::try_from(length).unwrap() - 1000);
    let (outcome, length) = saved(at_most);
    outcome.unwrap();
    assert_eq!(length, MOST_FILE);
    assert!(install.start().is_ok());
    let (outcome, _) = saved(at_most + 1);
    assert_eq!(outcome, Err(NotSaved::NotWritten(ErrorKind::FileTooLarge)));
    assert_eq!(
        fs::read_to_string(install.file()).unwrap(),
        padded(at_most + 1)
    );
}

#[test]
fn an_empty_secret_file_is_as_if_unset_and_the_start_says_so_once() {
    for name in Managed::ALL.into_iter().filter(|name| name.is_secret()) {
        let install = Install::new("empty_secret").unwrap();
        let path = install.receiver.join("secret");
        fs::write(&path, " \n").unwrap();
        let named = path.to_str().unwrap();
        let variable = format!("{}_FILE", name.as_str());
        let started = install.start_with(&[(&variable, named)]).unwrap();
        assert_eq!(
            started.said(),
            [format!(
                "{variable} names {named}, which is empty: it's as if unset."
            )]
        );
        assert_eq!(started.environment().managed(name), Ok(None));
        assert_eq!(started.said(), Vec::<String>::new());
    }
}

#[test]
fn a_secret_that_isnt_utf_8_is_said_not_altered() {
    for name in Managed::ALL.into_iter().filter(|name| name.is_secret()) {
        let bytes = OsString::from_vec(b"lan\xffern".to_vec());
        let env = Environment::of([(OsString::from(name.as_str()), bytes)]);
        let unread = env.managed(name).unwrap_err();
        let words = format!(
            "{} in the environment holds what isn't UTF-8 text: what needs it doesn't work until it does.",
            name.as_str()
        );
        assert_eq!(
            (unread.why, unread.meanwhile, &unread.words),
            ("can't be read", None, &words)
        );
        assert_eq!(env.managed_by(name).as_deref(), Some(name.as_str()));
        assert_eq!(env.said(), [words]);
    }
}

#[test]
fn a_secrets_file_that_turns_empty_or_unreadable_is_said_again() {
    let folder = scratch("turns").unwrap();
    for name in Managed::ALL.into_iter().filter(|name| name.is_secret()) {
        let path = folder.join(name.as_str());
        let variable = format!("{}_FILE", name.as_str());
        let env = environment(&[(&variable, path.to_str().unwrap())]);
        let said = || {
            drop(env.managed(name));
            let lines = env.said();
            lines
                .iter()
                .map(|line| line.contains("is empty"))
                .collect::<Vec<_>>()
        };
        // empty, then gone, then empty again, then gone again: each turn once
        for empty in [true, false, true, false] {
            if empty {
                fs::write(&path, "").unwrap();
            } else {
                fs::remove_file(&path).unwrap();
            }
            assert_eq!(said(), [empty], "{variable}");
            assert_eq!(said(), Vec::<bool>::new(), "{variable}");
        }
    }
}

#[test]
fn the_providers_files_failure_is_said_once_until_the_file_is_read() {
    let folder = scratch("once").unwrap();
    let path = folder.join("issuer");
    let env = environment(&[("OIDC_ISSUER_FILE", path.to_str().unwrap())]);
    assert!(env.managed(Managed::OidcIssuer).is_err());
    assert_eq!(env.said().len(), 1);
    fs::write(&path, "").unwrap();
    assert!(env.managed(Managed::OidcIssuer).is_err());
    assert_eq!(env.said(), Vec::<String>::new());
}

#[test]
fn a_file_variables_value_is_repeated_only_as_a_whole_path() {
    for (name, typed) in [
        (Managed::OutboundProxyPassword, "lantern"),
        (Managed::NotifyToken, "tk_lantern0123"),
        (Managed::OidcIssuer, "https://ann:lantern@id.example.test"),
    ] {
        let install = Install::new("not_a_path").unwrap();
        let variable = format!("{}_FILE", name.as_str());
        let started = install.start_with(&[(&variable, typed)]).unwrap();
        let env = started.environment();
        let unread = env.managed(name).unwrap_err();
        let start = format!("{variable} doesn't name a file by its whole path that can be read: ");
        assert!(unread.words.starts_with(&start), "{}", unread.words);
        let mut shown = started.said();
        assert!(
            shown.iter().any(|line| line.starts_with(&start)),
            "{shown:?}"
        );
        shown.push(unread.to_string());
        shown.push(written(&Value::Object(started.told())));
        shown.push(format!("{started:?} {env:?} {unread:?}"));
        shown.push(env.managed_by(name).unwrap_or_default());
        let shown = shown.join("\n");
        assert!(!shown.contains("lantern"), "{shown}");
    }
}

#[test]
fn a_file_named_from_where_the_server_runs_is_read_and_never_named() {
    let folder = scratch("relative").unwrap();
    let up = "../".repeat(std::env::current_dir().unwrap().components().count());
    let path = folder.join("secret");
    let below = path.strip_prefix("/").unwrap().to_str().unwrap();
    let named = format!("{up}{below}");
    let env = environment(&[("NOTIFY_TOKEN_FILE", &named)]);
    fs::write(&path, "kept").unwrap();
    assert_eq!(env.managed(Managed::NotifyToken), Ok(secret("kept")));
    assert_eq!(env.said(), Vec::<String>::new());
    fs::write(&path, "").unwrap();
    assert_eq!(env.managed(Managed::NotifyToken), Ok(None));
    assert_eq!(
        env.said(),
        ["NOTIFY_TOKEN_FILE names a file which is empty: it's as if unset."]
    );
    let env = environment(&[("OIDC_ISSUER_FILE", &named)]);
    let unread = env.managed(Managed::OidcIssuer).unwrap_err();
    assert!(
        unread
            .words
            .starts_with("OIDC_ISSUER_FILE names a file which is empty: "),
        "{}",
        unread.words
    );
}

#[test]
fn values_that_work_and_cant_be_read_back_are_said() {
    let (install, settings, mut watch) = tried("unread_at_30").unwrap();
    fs::write(install.file(), "{broken").unwrap();
    assert_eq!(watch.look(&settings, true, seconds(2)), Step::Wait);
    settings.said();
    assert_eq!(watch.look(&settings, true, seconds(32)), Step::Done);
    assert_eq!(
        settings.said(),
        [format!(
            "[settings] the new settings work, but aren't kept: {} can't be read (JSONDecodeError)",
            install.file().display()
        )]
    );
}

#[test]
fn only_values_being_tried_are_said_not_to_be_kept() {
    let install = Install::new("not_tried").unwrap();
    let settings = install.start().unwrap();
    fs::write(install.file(), "{broken").unwrap();
    assert_eq!(settings.promote(), Ok(false));
    assert_eq!(settings.said(), Vec::<String>::new());
}

#[test]
fn a_template_trusts_its_own_proxy() {
    let install = Install::new("template").unwrap();
    let compose = ("SANGUITY_DEPLOYMENT", "compose");
    let started = install.start_with(&[compose]).unwrap();
    let proxies = started.get(Name::ForwardedAllowIps);
    assert_eq!((proxies.text(), proxies.from), ("*", Source::Default));
    // what isn't taken is never weaker than it was: this machine's own, which is no default here
    fs::remove_file(install.file()).unwrap();
    let started = install
        .start_with(&[compose, ("FORWARDED_ALLOW_IPS", "172.18.0.5/16")])
        .unwrap();
    let proxies = started.get(Name::ForwardedAllowIps);
    assert_eq!((proxies.text(), proxies.from), ("127.0.0.1", Source::File));
    // and where the file says so, that is no change from the default
    save(&started, r#"{"FORWARDED_ALLOW_IPS": "*"}"#).unwrap();
    assert!(started.next().is_empty());
}

#[test]
fn a_file_that_is_part_of_the_program_is_said_once() {
    let install = Install::new("built_in").unwrap();
    for (variable, file) in BUILT_IN {
        let started = install
            .start_with(&[(variable, "/made-up/own.json")])
            .unwrap();
        assert_eq!(
            started.said(),
            [format!(
                "[settings] {variable} is set in the environment, but {file} is part of the program now: this is \
                 ignored. Take {variable} out of the environment."
            )]
        );
        assert_eq!(started.said(), Vec::<String>::new());
    }
}

#[test]
fn a_demo_starts_with_no_proxy_of_everyones_and_no_sharing_port() {
    let install = Install::new("demo").unwrap();
    let demo = |variables: &[(&str, &str)]| {
        Settings::start(
            &install.places(),
            &install.environment(variables),
            NOW,
            true,
        )
    };
    let refused = |variables: &[(&str, &str)]| {
        demo(variables).map_or_else(|refused| refused.words, |_| "started".to_owned())
    };
    for everyone in ["*", "0.0.0.0/2", "2000::/3"] {
        let words = refused(&[("FORWARDED_ALLOW_IPS", everyone)]);
        assert!(words.starts_with("Demo mode needs FORWARDED_ALLOW_IPS to name your proxy's own address, never * or a \
                                   network of every client: with those, anyone can claim any address"), "{words}");
    }
    assert!(refused(&[("SANGUITY_DEPLOYMENT", "release")]).starts_with("Demo mode needs"));
    let words = refused(&[("SHARING_PORT", "8444")]);
    assert_eq!(
        words,
        "Demo mode doesn't run with a sharing port: the demo is a site of its own. Take SHARING_PORT out of the \
         environment; where this install took one in before, also run python -m server.manage config reset SHARING_PORT."
    );
    // a start that is refused takes nothing in, so putting it right works; what was said before it is told
    assert!(!install.file().exists());
    let refused_start = demo(&[("SHARING_PORT", "8444"), ("SHL_TIMEOUT", "x")]).unwrap_err();
    assert!(refused_start.said[0].contains("SHL_TIMEOUT"));
    assert_eq!(refused(&[("FORWARDED_ALLOW_IPS", "10.0.0.5")]), "started");
    // it is the values this start would use that count: the pending ones, and after a failed start the good ones
    let held = r#"{"good": {}, "pending": {"SHARING_PORT": 8444}, "taken": {}"#;
    fs::write(install.file(), format!("{held}}}")).unwrap();
    assert!(refused(&[]).starts_with("Demo mode doesn't run"));
    fs::write(
        install.file(),
        format!("{held}, \"trying\": {{\"at\": 1}}}}"),
    )
    .unwrap();
    assert_eq!(refused(&[]), "started");
}

#[test]
fn trusted_proxies_never_a_network_wider_than_a_proxys() {
    let install = Install::new("in_part").unwrap();
    // saved before the rule
    fs::write(
        install.file(),
        r#"{"taken": {}, "good": {"SHL_TIMEOUT": 30, "SHARING_TRUSTED_PROXIES": "0.0.0.0/1",
            "RECEIVER_TRUSTED_PROXIES": "10.0.0.2, 128.0.0.0/2, fd00::/8"}}"#,
    )
    .unwrap();
    let kept = r#"{"SHL_TIMEOUT":30,"RECEIVER_TRUSTED_PROXIES":"10.0.0.2, fd00::/8"}"#;
    for _ in 0..2 {
        // said at each start, until it is set again
        let started = install.start().unwrap();
        assert_eq!(shown(&started.in_force()), kept);
        assert_eq!(
            started.said(),
            [
                "[settings] SHARING_TRUSTED_PROXIES's saved value isn't taken any more, so it's empty (its default) \
                 until it's set again on Settings → Install → General → Sharing port.",
                "[settings] RECEIVER_TRUSTED_PROXIES's saved value isn't all taken any more: 1 entry is left out, so \
                 it's 10.0.0.2, fd00::/8 until it's set again on Settings → Install → General → Phone receiver.",
            ]
        );
        assert_eq!(
            install.receivers().unwrap(),
            "{\n \"RECEIVER_TRUSTED_PROXIES\": \"10.0.0.2, fd00::/8\"\n}\n"
        );
    }
    let cleaned = |name: &str, value: &str| -> Made<String> {
        fs::write(
            install.file(),
            format!(r#"{{"taken": {{}}, "good": {{"{name}": {value}}}}}"#),
        )?;
        let started = install.start()?;
        let said = started.said().concat();
        if let Some((_, left)) = said.split_once("any more: ") {
            assert!(left.contains("left out"), "{left}");
        }
        Ok(shown(&started.in_force()))
    };
    for (value, kept) in [
        (r#""1.0.0.0/8, 0.0.0.0/8, 10.0.0.2""#, "1.0.0.0/8, 10.0.0.2"),
        (r#""*, 10.0.0.2""#, "10.0.0.2"),
        (r#""10.0.0.2, 0.0.0.0/1, 128.0.0.0/1""#, "10.0.0.2"),
        (r#""0.0.0.0/1, 64:ff9b::/96""#, ""),
        (r#"["10.0.0.2", "0.0.0.0/7"]"#, "10.0.0.2"),
        ("7", ""),
    ] {
        for name in ["SHARING_TRUSTED_PROXIES", "RECEIVER_TRUSTED_PROXIES"] {
            let want = if kept.is_empty() {
                "{}".to_owned()
            } else {
                format!(r#"{{"{name}":"{kept}"}}"#)
            };
            assert_eq!(cleaned(name, value).unwrap(), want, "{value}");
        }
    }
    // of more than there can be, as many as there can
    let many: Vec<String> = (0..22).map(|n| format!("10.0.0.{n}")).collect();
    let kept = format!(
        r#"{{"SHARING_TRUSTED_PROXIES":"{}"}}"#,
        many[..20].join(", ")
    );
    let all = format!("\"{}\"", many.join(","));
    assert_eq!(cleaned("SHARING_TRUSTED_PROXIES", &all).unwrap(), kept);
    let said = install.start().unwrap().said().concat();
    assert!(
        said.contains("any more: 2 entries are left out, so it's 10.0.0.0, "),
        "{said}"
    );
    let other = cleaned("FORWARDED_ALLOW_IPS", r#""10.0.0.5/8, 10.0.0.2""#);
    assert_eq!(other.unwrap(), "{}", "every other is at its default");
}

#[test]
fn the_receiver_is_given_its_own_settings() {
    let folder = scratch("receiver").unwrap();
    let file = folder.join("receiver-settings.json");
    for row in rows("f") {
        let given = values(row[1]).unwrap();
        fs::remove_file(&file).unwrap_or_default();
        assert_eq!(write_settings(&folder, &given), Ok(true));
        let found = fs::read_to_string(&file).map_or(Value::Null, Value::Str);
        assert_eq!(written(&found), row[2], "{row:?}");
    }
    assert_eq!(mode(&file).unwrap(), 0o600);
    // what it holds already, as Python compares it, is left as it is
    let given = values(r#"{"SLOT_GRACE_DAYS": 9, "TZ": "Europe/Paris"}"#).unwrap();
    for (held, left) in [
        (r#"{"TZ": "Europe/Paris",   "SLOT_GRACE_DAYS": 9.0}"#, true),
        (r#"{"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 8}"#, false),
        (r#"{"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": "9"}"#, false),
        (r#"{"TZ": "Europe/Paris"}"#, false),
        (
            r#"{"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 9, "MORE": 1}"#,
            false,
        ),
        ("[]", false),
        ("{broken", false),
    ] {
        fs::write(&file, held).unwrap();
        assert_eq!(write_settings(&folder, &given), Ok(true));
        let now = fs::read_to_string(&file).unwrap();
        assert_eq!(now == held, left, "{held}");
    }
    assert_eq!(write_settings(&folder.join("none"), &given), Ok(false));
    assert!(!folder.join("none").exists());
}

#[test]
fn the_receivers_and_nginx_files_byte_for_byte() {
    let rows = rows("f");
    assert_eq!(rows.len(), 5);
    for (at, row) in rows.iter().enumerate() {
        let install = Install::new(&format!("handed{at}")).unwrap();
        fs::write(
            install.file(),
            format!(r#"{{"taken": {{}}, "good": {}}}"#, row[1]),
        )
        .unwrap();
        install.start().unwrap();
        for (found, want) in [(install.receivers(), row[2]), (install.nginx(), row[3])] {
            let found = found.map_or(Value::Null, Value::Str);
            assert_eq!(written(&found), want, "{row:?}");
        }
    }
    let install = Install::new("handed").unwrap();
    save(
        &install.start().unwrap(),
        r#"{"TZ": "Europe/Paris", "HASH_PARALLEL": 4}"#,
    )
    .unwrap();
    assert!(install.receivers().is_err(), "saved, and not yet in force");
    let trying = install.start().unwrap();
    let file = install.receiver.join("receiver-settings.json");
    assert_eq!(mode(&file).unwrap(), 0o600);
    assert_eq!(
        mode(&install.data.join("web/web-settings.json")).unwrap(),
        0o600
    );
    // it is written only where it holds something else: the receiver restarts on a change
    let same = "{\"TZ\":   \"Europe/Paris\"}";
    fs::write(&file, same).unwrap();
    assert_eq!(trying.tell_receiver(), Ok(true));
    assert_eq!(install.receivers().unwrap(), same);
    fs::write(&file, "{broken").unwrap();
    assert_eq!(trying.tell_receiver(), Ok(true));
    assert_eq!(
        install.receivers().unwrap(),
        "{\n \"TZ\": \"Europe/Paris\"\n}\n"
    );
    // after a fall back they have the good values again
    install.start().unwrap();
    assert_eq!(install.receivers().unwrap(), "{}\n");
    fs::write(&file, "{\"SLOT_GRACE_DAYS\": 9.0}").unwrap();
    save(&trying, r#"{"SLOT_GRACE_DAYS": 9, "TZ": null}"#).unwrap();
    assert_eq!(trying.tell_receiver(), Ok(true));
    assert_eq!(
        install.receivers().unwrap(),
        "{\"SLOT_GRACE_DAYS\": 9.0}",
        "as Python compares"
    );
}

#[test]
fn nginx_is_given_the_url_base_alone_in_a_folder_of_its_own() {
    let install = Install::new("nginx").unwrap();
    let folder = install.data.join("web");
    fs::remove_dir(&folder).unwrap();
    fs::remove_dir(&install.receiver).unwrap();
    let started = install.start().unwrap();
    assert!(
        !folder.exists() && !install.receiver.exists(),
        "none is made"
    );
    assert_eq!(started.tell_receiver(), Ok(false));
    fs::create_dir(&folder).unwrap();
    save(
        &started,
        r#"{"URL_BASE": "/sanguity", "OUTBOUND_PROXY_USER": "made-up"}"#,
    )
    .unwrap();
    assert!(install.nginx().is_err(), "saved, and not yet in force");
    install.start().unwrap();
    assert_eq!(
        install.nginx().unwrap(),
        "{\n \"URL_BASE\": \"/sanguity\"\n}\n"
    );
    install.start().unwrap();
    assert_eq!(
        install.nginx().unwrap(),
        "{\n \"URL_BASE\": \"\"\n}\n",
        "it fell back"
    );
    // what can't be written is said, and stops nothing
    fs::remove_file(folder.join("web-settings.json")).unwrap();
    fs::create_dir_all(folder.join("web-settings.json/in-the-way")).unwrap();
    fs::create_dir_all(install.receiver.join("receiver-settings.json/in-the-way")).unwrap();
    let said = install.start().unwrap().said();
    assert_eq!(said.len(), 2, "{said:?}");
    assert!(
        said[0].starts_with("[settings] couldn't write the receiver's settings to "),
        "{said:?}"
    );
    assert!(
        said[1].starts_with("[settings] couldn't write nginx's URL base to "),
        "{said:?}"
    );
    let left = fs::read_dir(&folder).unwrap().count();
    assert_eq!(left, 1, "no file is left beside it");
}

#[test]
fn the_page_is_told_as_0_4_2_tells_it() {
    let rows = rows("s");
    assert_eq!(rows.len(), 6);
    for (at, row) in rows.iter().enumerate() {
        let install = Install::new(&format!("told{at}")).unwrap();
        fs::write(install.file(), row[1]).unwrap();
        let settings = Settings::open(&install.places(), &install.environment(&[]));
        assert_eq!(
            written(&Value::Object(settings.told())),
            row[2],
            "{}",
            row[1]
        );
    }
    // connected sources' stay settings, and are not shown
    let told = written(&Value::Object(Settings::default().told()));
    for def in DEFS {
        let hidden = [
            "SYNC_HOURS",
            "SYNC_MAX_RESOURCES",
            "SYNC_MAX_ATTACHMENT_MB",
            "CONNECT_TIMEOUT",
            "DIRECTORY_TIMEOUT",
        ]
        .contains(&def.name.as_str());
        let word = format!("\"{}\"", def.name.as_str());
        assert_eq!(told.contains(&word), !hidden, "{word}");
    }
}

#[test]
fn not_the_apps_port_nor_https() {
    let install = Install::new("ports").unwrap();
    let started = install.start_with(&[("PORT", "8090")]).unwrap();
    let address = r#""SHARING_ADDRESS": "https://share.example.test""#;
    let saved = |port: i64| {
        outcome(save(
            &started,
            &format!(r#"{{"SHARING_PORT": {port}, {address}}}"#),
        ))
    };
    for port in [8000, 8090] {
        assert_eq!(
            saved(port),
            format!(
                "The sharing port can't be {port}: the app itself listens there. Pick another, such as 8444."
            )
        );
    }
    let both = |port: i64| {
        format!(
            "The sharing port and built-in HTTPS's port can't both be {port}: pick another for one of them."
        )
    };
    assert_eq!(saved(8443), both(8443));
    assert_eq!(saved(8444), "saved");
    assert_eq!(
        outcome(save(&started, r#"{"HTTPS_PORT": 8444}"#)),
        both(8444)
    );
    assert_eq!(outcome(save(&started, r#"{"HTTPS_PORT": 9443}"#)), "saved");
}

#[test]
fn the_port_needs_its_address() {
    let install = Install::new("address").unwrap();
    let started = install.start().unwrap();
    let needs = "The sharing port needs a sharing address: the https:// address people will open links at, such as \
                 https://share.example.org.";
    assert_eq!(outcome(save(&started, r#"{"SHARING_PORT": 8444}"#)), needs);
    save(
        &started,
        r#"{"SHARING_PORT": 8444, "SHARING_ADDRESS": "HTTPS://Share.Example.Test:443/"}"#,
    )
    .unwrap();
    assert_eq!(
        outcome(save(&started, r#"{"SHARING_ADDRESS": null}"#)),
        needs
    );
    // another setting's change isn't held up by what the environment or a reset left
    started.reset(Some(&[Name::SharingAddress])).unwrap();
    assert_eq!(outcome(save(&started, r#"{"SHL_TIMEOUT": 30}"#)), "saved");
    assert_eq!(
        outcome(save(&started, r#"{"SHARING_TLS": "builtin"}"#)),
        "The sharing port's Built-in certificate is built-in HTTPS's own: it needs that certificate and key, under Host. \
         Set them, or choose Off for the sharing port's HTTPS."
    );
}

#[test]
fn the_address_in_force_only_while_the_port_opens() {
    let install = Install::new("opens").unwrap();
    let opens = |good: &str| -> Made<Option<String>> {
        fs::write(
            install.file(),
            format!(r#"{{"taken": {{}}, "good": {good}}}"#),
        )?;
        let started = install.start()?;
        let host = started.sharing_host();
        assert_eq!(host.is_some(), started.sharing_address().is_some());
        Ok(started.sharing_address())
    };
    let address = r#""SHARING_ADDRESS": "https://share.example.test:8444""#;
    let open = Some("https://share.example.test:8444".to_owned());
    assert_eq!(opens(&format!("{{{address}}}")).unwrap(), None);
    assert_eq!(opens(r#"{"SHARING_PORT": 8444}"#).unwrap(), None);
    let port = format!(r#"{address}, "SHARING_PORT": 8444"#);
    assert_eq!(opens(&format!("{{{port}}}")).unwrap(), open);
    let tls = format!(r#"{port}, "SHARING_TLS": "builtin""#);
    assert_eq!(opens(&format!("{{{tls}}}")).unwrap(), None);
    let files = r#""HTTPS_CERT": "c.pem", "HTTPS_KEY": "k.pem""#;
    assert_eq!(opens(&format!("{{{tls}, {files}}}")).unwrap(), open);
    let started = install.start().unwrap();
    assert_eq!(
        started.sharing_host().as_deref(),
        Some("share.example.test")
    );
    assert_eq!(
        started.https_files(),
        Some((install.data.join("c.pem"), install.data.join("k.pem")))
    );
}

#[test]
fn settings_without_a_file_are_the_defaults_and_save_nothing() {
    let settings = Settings::default();
    for def in DEFS {
        assert!(settings.get(def.name).value == def.default);
    }
    let saved = save(&settings, r#"{"SHL_TIMEOUT": 30}"#);
    assert_eq!(saved, Err(NotSaved::NotWritten(ErrorKind::NotFound)));
    assert!(!Path::new("server-settings.json").exists());
    assert_eq!(format!("{settings:?}"), "Settings");
}
