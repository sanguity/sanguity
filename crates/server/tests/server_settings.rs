//! The server's own settings against 0.4.2's (`python3 tools/pycompat_data.py server_settings`, and the rules that
//! tests/test_server_settings.py holds the Python to)

use std::fs;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};

use pycompat::json::{self, Options, Style, Value};
use server::receiver_file::write_settings;
use server::settings::certificate::{Cert, MOST_PEM, certificate, https_files, sharing_warning};
use server::settings::checks::{
    Check, Plain, Refused, Values, local_host, names_cover, proxies_cover, trusts_everyone,
};
use server::settings::defs::{DEFS, Name, RISKY, proxy_default};
use server::settings::environment::{
    Environment, Here, MOST_MANAGED, MOST_ZONE, Managed, Secret, salvage,
};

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
    // names are as the database has them
    for (tz, known) in [
        ("America/Chicago", true),
        ("america/chicago", false),
        ("EST5EDT", true),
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

fn mode(path: &Path) -> Made<u32> {
    Ok(fs::metadata(path)?.permissions().mode() & 0o777)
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
