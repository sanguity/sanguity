//! The outbound proxy: what is said to it, who goes around it and what its answers come to

mod common;

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{IpAddr, Shutdown, TcpStream};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use common::{Bed, HOST, Locked, ME, Made, OK, Seen, answering, bed, get, request, server};
use net::{Ask, Kind, NetError, Proxy};

fn proxy(kind: Kind, port: u16, user: &str, password: &str) -> Proxy {
    Proxy {
        kind,
        host: "127.0.0.1".to_owned(),
        port,
        user: user.to_owned(),
        password: password.to_owned().into(),
        bypass: Vec::new(),
    }
}

/// A proxy that takes `n` bytes at each step and answers with the step's bytes, then answers the request itself
fn scripted(steps: Vec<(usize, Vec<u8>)>) -> Made<(u16, Seen)> {
    let seen = Seen::default();
    let kept = seen.clone();
    let port = server(move |mut stream: TcpStream| {
        for (n, answer) in &steps {
            let mut asked = vec![0; *n];
            if *n == 0 {
                asked = request(&mut stream);
            } else if stream.read_exact(&mut asked).is_err() {
                return;
            }
            kept.locked().push(asked);
            if stream.write_all(answer).is_err() {
                return;
            }
        }
        // then nothing more is said: what comes after is read and left
        stream.shutdown(Shutdown::Write).unwrap_or_default();
        stream
            .read_to_end(&mut Vec::new())
            .map(drop)
            .unwrap_or_default();
    })?;
    Ok((port, seen))
}

/// One request to an outside host through the proxy `through`, and why it failed
fn through(bed: &Bed, through: Proxy, url: &str, only: Option<IpAddr>) -> Result<u16, NetError> {
    *bed.rules.proxy.locked() = Some(through);
    let noted = Mutex::default();
    let permit = bed.permit(&[&net::host_of(url)], &noted);
    let answer = permit.send(Ask {
        only,
        wait: Duration::from_secs(10),
        ..get(url)
    });
    answer.map(|a| a.status())
}

const OUTSIDE: &str = "records.example.org";
const CONNECTED: &[u8] = b"HTTP/1.1 200 Connection established\r\n\r\n";

#[test]
fn connect_and_socks5_as_python_sends_them() {
    // an HTTPS request, so that the proxy is asked before the certificate: the handshake then finds no TLS there
    let url = format!("https://{OUTSIDE}/x");
    let public: IpAddr = "93.184.215.14".parse().unwrap();
    for (user, auth) in [
        ("", ""),
        (
            "sg",
            "Proxy-Authorization: Basic c2c6cGViYmxlIGxhbnRlcm4=\r\n",
        ),
    ] {
        for (only, target) in [(None, OUTSIDE), (Some(public), "93.184.215.14")] {
            let (port, seen) = scripted(vec![(0, CONNECTED.to_vec())]).unwrap();
            let through = through(
                &bed(),
                proxy(Kind::Http, port, user, "pebble lantern"),
                &url,
                only,
            );
            assert!(through.is_err());
            let head = format!("CONNECT {target}:443 HTTP/1.1\r\nHost: {target}:443\r\n{auth}\r\n");
            assert_eq!(seen.locked()[0], head.into_bytes());
        }
    }
    let connected = b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50".to_vec();
    let name = [&[5, 1, 0, 3, 19][..], OUTSIDE.as_bytes(), &[1, 187]].concat();
    let v4 = vec![5, 1, 0, 1, 93, 184, 215, 14, 1, 187];
    let six: IpAddr = "2606:4700::1111".parse().unwrap();
    let mut v6 = vec![5, 1, 0, 4, 0x26, 0x06, 0x47, 0];
    v6.extend([0; 10]);
    v6.extend([0x11, 0x11, 1, 187]);
    for (only, asked) in [(None, name), (Some(public), v4), (Some(six), v6)] {
        let (port, seen) =
            scripted(vec![(3, vec![5, 0]), (asked.len(), connected.clone())]).unwrap();
        let answer = through(&bed(), proxy(Kind::Socks5, port, "", ""), &url, only);
        assert!(answer.is_err());
        assert_eq!(*seen.locked(), [vec![5, 1, 0], asked]);
    }
    let sign_in = [&[1, 2][..], b"sg", &[14], b"pebble lantern"].concat();
    let steps = vec![
        (4, vec![5, 2]),
        (sign_in.len(), vec![1, 0]),
        (26, connected),
    ];
    let (port, seen) = scripted(steps).unwrap();
    let answer = through(
        &bed(),
        proxy(Kind::Socks5, port, "sg", "pebble lantern"),
        &url,
        None,
    );
    assert!(answer.is_err());
    assert_eq!(seen.locked()[..2], [vec![5, 2, 0, 2], sign_in]);
}

#[test]
fn what_a_proxy_answers_is_said_in_words() {
    let url = format!("https://{OUTSIDE}/x");
    let http = |answer: &[u8], user: &str| {
        let (port, _) = scripted(vec![(0, answer.to_vec())]).unwrap();
        through(&bed(), proxy(Kind::Http, port, user, "x"), &url, None).unwrap_err()
    };
    let said = |failed: NetError| match failed {
        NetError::Proxy(words) => words,
        other => format!("{other:?}"),
    };
    assert_eq!(
        said(http(b"HTTP/1.1 407 Auth\r\n\r\n", "")),
        "the outbound proxy wants a username and password it wasn't given"
    );
    assert_eq!(
        said(http(b"HTTP/1.1 403 No\r\n\r\n", "")),
        "the outbound proxy refused it (403)"
    );
    assert_eq!(
        said(http(b"HTTP/1.1 \x07\r\n\r\n", "")),
        "the outbound proxy refused it (no answer)"
    );
    assert_eq!(
        said(http(b"HTTP/1.1 200", "")),
        "the outbound proxy broke off"
    );
    let head = |n: usize| {
        let mut head = b"HTTP/1.1 502 No\r\nA: ".to_vec();
        head.resize(n - 4, b'x');
        head.extend(b"\r\n\r\n");
        head
    };
    assert_eq!(
        said(http(&head(16384), "")),
        "the outbound proxy refused it (502)"
    );
    assert_eq!(
        said(http(&head(16385), "")),
        "the outbound proxy's answer was too long"
    );

    let socks = |steps: Vec<(usize, Vec<u8>)>, user: &str| {
        let (port, _) = scripted(steps).unwrap();
        said(through(&bed(), proxy(Kind::Socks5, port, user, "x"), &url, None).unwrap_err())
    };
    let none = "the outbound proxy (SOCKS5) took none of the ways to sign in Sanguity offers";
    for method in [[5, 0xff], [4, 0], [5, 1]] {
        assert_eq!(socks(vec![(3, method.to_vec())], ""), none, "{method:?}");
    }
    assert_eq!(
        socks(vec![(3, vec![5, 2])], ""),
        "the outbound proxy wants a username and password it wasn't given"
    );
    assert_eq!(
        socks(vec![(4, vec![5, 2]), (6, vec![1, 1])], "sg"),
        "the outbound proxy refused its username and password"
    );
    let replies = [
        (2, "the outbound proxy's rules don't allow it"),
        (3, "the outbound proxy can't reach that network"),
        (4, "the outbound proxy can't reach that host"),
        (5, "the host refused the outbound proxy"),
        (6, "it took too long to answer the outbound proxy"),
        (1, "the outbound proxy refused it"),
    ];
    for (reply, words) in replies {
        let answer = vec![5, reply, 0, 3, 2, b'a', b'b', 0, 80];
        assert_eq!(socks(vec![(3, vec![5, 0]), (26, answer)], ""), words);
    }
    assert_eq!(
        socks(vec![(3, vec![5, 0]), (26, vec![5, 0, 0, 9])], ""),
        "the outbound proxy broke off"
    );
    let odd = "the outbound proxy's username or password holds something that can't be sent";
    for (user, password) in [("s\ng", "x"), ("sg", "x\r\ny")] {
        for kind in [Kind::Http, Kind::Socks5] {
            let (port, seen) = scripted(vec![]).unwrap();
            let failed = through(&bed(), proxy(kind, port, user, password), &url, None);
            assert_eq!(said(failed.unwrap_err()), odd);
            assert!(seen.locked().is_empty());
        }
    }
}

#[test]
fn the_password_is_in_no_debug_text() {
    let proxy = proxy(Kind::Http, 3128, "sg", "pebble lantern");
    assert_eq!(format!("{proxy:?}"), "Proxy");
}

/// `tests/fakeproxy.py` running, and the targets it was asked for
struct Fake {
    child: Child,
    port: u16,
    asked: Arc<Mutex<Vec<String>>>,
}

impl Drop for Fake {
    fn drop(&mut self) {
        // it ends by itself where this finds it gone
        if self.child.kill().is_ok() {
            self.child.wait().map(drop).unwrap_or_default();
        }
    }
}

fn fake(kind: &str, to: u16) -> Made<Fake> {
    let tests = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests");
    let script = "import sys, time\n\
                  sys.path.insert(0, sys.argv[1])\n\
                  from fakeproxy import FakeProxy\n\
                  p = FakeProxy(sys.argv[2], int(sys.argv[3]), user='sg', password='pebble lantern').start()\n\
                  print(p.port, flush=True)\n\
                  seen = 0\n\
                  for _ in range(6000):\n\
                  \x20   for target in p.asked[seen:]:\n\
                  \x20       print(target, flush=True)\n\
                  \x20       seen += 1\n\
                  \x20   time.sleep(0.01)\n";
    let mut child = Command::new("python3")
        .args(["-I", "-c", script, tests, kind, &to.to_string()])
        .stdout(Stdio::piped())
        .spawn()?;
    let mut lines = BufReader::new(child.stdout.take().ok_or("no output")?).lines();
    let port = lines.next().ok_or("no port")??.parse()?;
    let asked = Arc::new(Mutex::new(Vec::new()));
    let kept = asked.clone();
    std::thread::spawn(move || {
        for line in lines.map_while(Result::ok) {
            kept.locked().push(line);
        }
    });
    Ok(Fake { child, port, asked })
}

#[test]
fn a_name_only_the_proxy_looks_up() {
    // the target closes at once: there is no TLS behind it
    let target = server(drop).unwrap();
    for (name, kind) in [("http", Kind::Http), ("socks5", Kind::Socks5)] {
        let fake = fake(name, target).unwrap();
        let bed = bed();
        let url = format!("https://{OUTSIDE}/x");
        // the fake leads to a server without TLS: what counts is what it was asked for
        let right = proxy(kind, fake.port, "sg", "pebble lantern");
        let failed = through(&bed, right, &url, None).unwrap_err();
        assert!(
            matches!(failed, NetError::Tls | NetError::BrokeOff),
            "{failed:?}"
        );
        for _ in 0..500 {
            if !fake.asked.locked().is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(*fake.asked.locked(), [format!("{OUTSIDE}:443")], "{name}");
        assert!(bed.names.asked.locked().is_empty(), "never looked up here");
        assert!(bed.rules.judged.locked().is_empty());
        let wrong = proxy(kind, fake.port, "sg", "not it");
        let failed = through(&bed, wrong, &url, None).unwrap_err();
        assert!(
            failed
                .why()
                .contains("the outbound proxy refused its username")
                || failed.why().contains("the outbound proxy wants a username"),
            "{name}: {}",
            failed.why()
        );
    }
}

#[test]
fn local_hosts_and_the_bypass_list_are_reached_directly() {
    let mut list = proxy(Kind::Http, 9, "", "");
    list.bypass = [
        ".example.net",
        "93.184.215.0/24",
        "files.example.com",
        "8.8.4.0/255.255.255.0",
        "2606:4700::/32",
        "1.1.1.1",
        "",
    ]
    .map(str::to_owned)
    .to_vec();
    let ip = |text: &str| Some(text.parse().unwrap());
    for (host, at) in [
        ("localhost", None),
        ("printer.lan", None),
        ("a.localhost", None),
        ("a.home.arpa", None),
        ("nas", None),
        ("Nas.", None),
        ("10.0.0.4", None),
        ("[::1]", None),
        ("100.64.1.2", None),
        ("[::ffff:100.64.1.2]", None),
        ("[fe80::1%eth0]", None),
        ("a.example.net", None),
        ("example.net", None),
        ("files.example.com", None),
        ("x.example.org", ip("192.168.1.5")),
        ("x.example.org", ip("93.184.215.14")),
        ("8.8.4.4", None),
        ("2606:4700::1111", None),
        ("1.1.1.1", None),
    ] {
        assert!(list.bypasses(host, at), "{host} {at:?}");
    }
    for (host, at) in [
        ("records.example.org", None),
        ("example.net.evil.example", None),
        ("www.files.example.com", None),
        ("8.8.5.4", None),
        ("1.1.1.2", None),
        // an address written as the host is answered from the address alone
        ("2606:4701::1111", None),
        ("[2001:4860::8888]", ip("10.0.0.1")),
        ("x.example.org", ip("93.184.216.14")),
    ] {
        assert!(!list.bypasses(host, at), "{host} {at:?}");
    }
    let mut odd = proxy(Kind::Http, 9, "", "");
    odd.bypass = ["0.0.0.0/33", "8.8.8.0/x", "::/255.0.0.0"]
        .map(str::to_owned)
        .to_vec();
    assert!(!odd.bypasses("8.8.8.8", None));
    assert!(!odd.bypasses("2606:4700::1111", None));
}

#[test]
fn a_local_host_and_plain_http_never_go_through_the_proxy() {
    let (port, seen) = scripted(vec![]).unwrap();
    let (target, reached) = answering(OK).unwrap();
    let bed = bed();
    let set = proxy(Kind::Http, port, "sg", "pebble lantern");
    for url in [
        format!("http://nas:{target}/"),
        format!("http://{HOST}:{target}/"),
    ] {
        assert_eq!(through(&bed, set.clone(), &url, None), Ok(200), "{url}");
    }
    let url = format!("http://{HOST}:{target}/");
    assert_eq!(through(&bed, set, &url, Some(ME)), Ok(200));
    // and a local host over HTTPS: the host itself is connected to, and closes at once
    let took = Arc::new(Mutex::new(0));
    let count = took.clone();
    let closing = server(move |stream| {
        *count.locked() += 1;
        drop(stream);
    })
    .unwrap();
    let url = format!("https://nas:{closing}/");
    let direct = proxy(Kind::Http, port, "sg", "pebble lantern");
    assert!(through(&bed, direct, &url, None).is_err());
    assert!(seen.locked().is_empty());
    assert_eq!(*took.locked(), 1);
    assert!(
        !reached
            .locked()
            .iter()
            .any(|r| r.windows(6).any(|w| w == b"Proxy-"))
    );
}

#[test]
fn the_proxy_is_asked_whether_it_takes_a_connection() {
    let bed = bed();
    let wait = Duration::from_secs(5);
    assert!(bed.out.proxy_answers(wait), "none set");
    let (port, seen) = scripted(vec![]).unwrap();
    *bed.rules.proxy.locked() = Some(proxy(Kind::Http, port, "", ""));
    assert!(bed.out.proxy_answers(wait));
    assert!(seen.locked().is_empty(), "nothing is sent to it");
    let (listener, closed) = common::listen().unwrap();
    drop(listener);
    *bed.rules.proxy.locked() = Some(proxy(Kind::Http, closed, "", ""));
    assert!(!bed.out.proxy_answers(wait));
}

#[test]
fn a_probe_through_the_proxy_says_who_looks_the_name_up() {
    let (port, _) = scripted(vec![(0, CONNECTED.to_vec())]).unwrap();
    let bed = bed();
    *bed.rules.proxy.locked() = Some(proxy(Kind::Http, port, "", ""));
    let noted = Mutex::default();
    let permit = bed.permit(&[OUTSIDE], &noted);
    let steps = permit
        .probe(&format!("http://{OUTSIDE}:443/"), Duration::from_secs(10))
        .unwrap();
    let said: Vec<&str> = steps.iter().map(|s| s.said.as_str()).collect();
    assert_eq!(
        said,
        [
            &format!("looked up by the outbound proxy (127.0.0.1:{port})"),
            "port 443 through the outbound proxy"
        ]
    );
    assert!(bed.names.asked.locked().is_empty());
}
