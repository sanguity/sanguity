//! No source but this crate's looks a name up, connects or opens a client's TLS, and none but the server's listener
//! listens

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

/// What reaches another computer
const OUT: &[&str] = &[
    "TcpStream::connect",
    "UdpSocket",
    "ToSocketAddrs",
    "to_socket_addrs",
    "lookup_host",
    "rustix::net::connect",
    "TlsConnector",
    "ClientConfig",
    "ClientConnection",
    "client::conn",
];

/// What listens, and binds a socket
const IN: &[&str] = &["TcpListener", "TcpSocket"];

/// The one file that listens
const LISTENS: &str = "server/src/http/listen.rs";

/// Whether a `use` statement brings in rustix's connect, in whatever way it is written
fn brings_connect(text: &str) -> bool {
    text.split(';').any(|statement| {
        let code: Vec<&str> = statement
            .lines()
            .filter(|line| !line.trim_ascii_start().starts_with("//"))
            .collect();
        let code = code.join(" ");
        let code = code.trim_ascii_start().trim_start_matches("pub ");
        code.starts_with("use ")
            && code.contains("rustix")
            && code
                .split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
                .any(|name| name == "connect")
    })
}

/// The words `file`, named from crates/, may not have
fn reaching(file: &str, text: &str) -> Vec<&'static str> {
    if file.starts_with("net/src/") {
        return Vec::new();
    }
    let listening = if file == LISTENS { &[][..] } else { IN };
    let imported = brings_connect(text).then_some("rustix::net::connect");
    text.lines()
        .filter(|line| !line.trim_ascii_start().starts_with("//"))
        .flat_map(|line| {
            let words = OUT.iter().chain(listening);
            words.copied().filter(move |word| line.contains(word))
        })
        .chain(imported)
        .collect()
}

fn sources(folder: &Path, into: &mut Vec<PathBuf>) -> io::Result<()> {
    for entry in fs::read_dir(folder)? {
        let path = entry?.path();
        if path.is_dir() {
            sources(&path, into)?;
        } else if path.extension().is_some_and(|end| end == "rs") {
            into.push(path);
        }
    }
    Ok(())
}

#[test]
fn only_net_connects() {
    let workspace = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
    let mut files = Vec::new();
    for entry in fs::read_dir(&workspace).unwrap() {
        let src = entry.unwrap().path().join("src");
        if src.is_dir() {
            sources(&src, &mut files).unwrap();
        }
    }
    let mut seen = Vec::new();
    let mut found = Vec::new();
    for file in &files {
        let name = file.strip_prefix(&workspace).unwrap();
        let name = name.to_string_lossy().replace('\\', "/");
        for word in reaching(&name, &fs::read_to_string(file).unwrap()) {
            found.push(format!("{name}: {word}"));
        }
        seen.push(name);
    }
    for expected in [LISTENS, "net/src/dial.rs", "records/src/lib.rs"] {
        assert!(seen.iter().any(|file| file == expected), "{expected}");
    }
    assert!(found.is_empty(), "{found:#?}");
}

#[test]
fn a_way_out_elsewhere_is_found() {
    for word in OUT.iter().chain(IN) {
        let line = format!("    let x = {word}::new();\n");
        assert_eq!(reaching("server/src/notify.rs", &line), [*word], "{word}");
        assert_eq!(reaching("net/src/dial.rs", &line), [""; 0], "{word}");
        assert_eq!(
            reaching("server/src/notify.rs", &format!("// {word}")),
            [""; 0]
        );
    }
    assert_eq!(reaching(LISTENS, "TcpSocket::new_v4()"), [""; 0]);
    assert_eq!(
        reaching(LISTENS, "TcpStream::connect"),
        ["TcpStream::connect"]
    );
    // an accepted connection's type may be named
    assert_eq!(reaching(LISTENS, "fn serve(stream: TcpStream) {}"), [""; 0]);
    for imported in [
        "use rustix::net::{connect};",
        "use rustix::{\n    fs,\n    net::{SocketType, connect},\n};",
        "pub use rustix::net::connect as reach;",
    ] {
        let found = reaching("server/src/notify.rs", imported);
        assert!(found.contains(&"rustix::net::connect"), "{imported}");
    }
    assert_eq!(
        reaching("records/src/lib.rs", "use rustix::net::socketpair;"),
        [""; 0]
    );
    assert_eq!(
        reaching("actions/src/lib.rs", "use std::net::TcpListener;"),
        ["TcpListener"]
    );
}
