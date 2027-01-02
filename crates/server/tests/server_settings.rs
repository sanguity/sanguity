//! The server's own settings against 0.4.2's (`python3 tools/pycompat_data.py server_settings`, and the rules that
//! tests/test_server_settings.py holds the Python to)

use std::fs;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};

use pycompat::json::{self, Options, Style, Value};
use server::settings::checks::{Check, Plain};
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
