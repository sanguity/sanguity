//! The server's own settings against 0.4.2's (`python3 tools/pycompat_data.py server_settings`, and the rules that
//! tests/test_server_settings.py holds the Python to)

use std::fs;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};

use pycompat::json::{self, Options, Style, Value};
use server::settings::checks::{
    Check, Plain, Refused, local_host, names_cover, proxies_cover, trusts_everyone,
};
use server::settings::defs::{DEFS, Name, RISKY, proxy_default};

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
