//! The server's own settings against 0.4.2's (`python3 tools/pycompat_data.py server_settings`, and the rules that
//! tests/test_server_settings.py holds the Python to)

use pycompat::json::{self, Style, Value};
use server::settings::checks::Plain;
use server::settings::defs::{DEFS, Name, RISKY, proxy_default};

const TABLE: &str = include_str!("data/server_settings.tsv");

/// The table's lines of a kind, each as its cells
fn rows(kind: &str) -> Vec<Vec<&'static str>> {
    TABLE
        .lines()
        .map(|line| line.split('\t').collect::<Vec<_>>())
        .filter(|cells| cells.first() == Some(&kind))
        .collect()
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
