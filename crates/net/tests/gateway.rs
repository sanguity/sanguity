//! The way out: what is refused before anything is looked up or sent, what is sent, and where every answer ends

mod common;
mod own_certificate;
mod served;
mod trusted;

use common::Locked;

use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, Shutdown, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, mpsc};
use std::time::{Duration, Instant};

use common::{
    Bed, HOST, ME, Made, OK, Seen, answering, bed, bed_with, get, listen, request, server,
};
use net::{
    Ask, Gateway, Heed, Kind, NetError, NotNoted, Proxy, Purpose, Resolve, Roots, SendBody,
    address, host_of, local_address, norm,
};
use rcgen::{BasicConstraints, CertificateParams, CertifiedIssuer, IsCa, KeyPair};
use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer};
use rustls::{ServerConfig, ServerConnection, StreamOwned};

/// What one request to `answer` comes to: the status and body, or why not
fn answered(answer: impl Into<Vec<u8>>, most: u64) -> Result<(u16, Vec<u8>), NetError> {
    let (port, _) = answering(answer).map_err(|_| NetError::NameNotFound)?;
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/x");
    let mut answer = permit.send(Ask { most, ..get(&url) })?;
    let body = answer.read_all()?;
    Ok((answer.status(), body))
}

enum Body {
    Nothing,
    Bytes(&'static [u8]),
    Reader(&'static [u8], u64),
}

/// The request's bytes as a server on this machine was sent them
fn sent(method: &str, headers: &[(&str, &str)], body: Body) -> Made<Vec<u8>> {
    let mut reader: &[u8] = match body {
        Body::Reader(bytes, _) => bytes,
        _ => b"",
    };
    let body = match body {
        Body::Nothing => SendBody::Nothing,
        Body::Bytes(bytes) => SendBody::Bytes(bytes),
        Body::Reader(_, length) => SendBody::Reader(&mut reader, length),
    };
    let (port, seen) = answering(OK)?;
    let noted = Mutex::default();
    let host = format!("{HOST}:{port}");
    let url = format!("http://{host}/a/b?c=%20d#e");
    let headers: Vec<(&str, &str)> = headers
        .iter()
        .map(|&(n, v)| (n, if v == "HOST" { &*host } else { v }))
        .collect();
    bed()
        .permit(&[&host], &noted)
        .send(Ask {
            method,
            headers: &headers,
            body,
            ..get(&url)
        })?
        .read_all()?;
    let all = seen.locked().remove(0);
    Ok(String::from_utf8_lossy(&all)
        .replace(&port.to_string(), "PORT")
        .into_bytes())
}

#[test]
fn the_head_is_written_as_pythons_client_writes_it() {
    let headers = [
        ("Authorization", "Bearer made-up"),
        ("X-Title", "Caf\u{e9}"),
    ];
    assert_eq!(
        sent("GET", &headers, Body::Nothing).unwrap(),
        String::from(
            "GET /a/b?c=%20d HTTP/1.1\r\nHost: records.example.org:PORT\r\nAccept-Encoding: identity\r\n\
             Authorization: Bearer made-up\r\nX-Title: Caf\u{fffd}\r\n\r\n"
        )
        .into_bytes()
    );
    let posted = sent("POST", &[("X-A", "1")], Body::Bytes(b"hello")).unwrap();
    assert!(
        posted.ends_with(b"identity\r\nContent-Length: 5\r\nX-A: 1\r\n\r\nhello"),
        "{posted:?}"
    );
    assert!(
        sent("POST", &[], Body::Nothing)
            .unwrap()
            .ends_with(b"Content-Length: 0\r\n\r\n")
    );
    assert!(
        sent("PUT", &[], Body::Bytes(b""))
            .unwrap()
            .ends_with(b"Content-Length: 0\r\n\r\n")
    );
    assert!(
        sent("DELETE", &[], Body::Nothing)
            .unwrap()
            .ends_with(b"identity\r\n\r\n")
    );
    assert!(
        sent("PUT", &[], Body::Reader(b"abcdef", 4))
            .unwrap()
            .ends_with(b"Length: 4\r\n\r\nabcd")
    );
    assert!(
        sent("GET", &[("accept-encoding", "gzip")], Body::Nothing)
            .unwrap()
            .ends_with(b"PORT\r\naccept-encoding: gzip\r\n\r\n")
    );
}

#[test]
fn a_caller_that_names_the_host_writes_the_head_itself() {
    let headers = [("host", "HOST"), ("x-a", "1")];
    assert_eq!(
        sent("PUT", &headers, Body::Bytes(b"hi")).unwrap(),
        b"PUT /a/b?c=%20d HTTP/1.1\r\nhost: records.example.org:PORT\r\nx-a: 1\r\ncontent-length: 2\r\n\r\nhi"
    );
    for method in ["PUT", "POST", "PROPFIND"] {
        assert!(
            sent(method, &headers, Body::Nothing)
                .unwrap()
                .ends_with(b"content-length: 0\r\n\r\n")
        );
    }
    for method in ["GET", "DELETE", "MKCOL"] {
        assert!(
            sent(method, &headers, Body::Bytes(b""))
                .unwrap()
                .ends_with(b"x-a: 1\r\n\r\n")
        );
    }
}

#[test]
fn nothing_that_could_end_a_line_goes_into_a_request() {
    let (port, seen) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/x");
    let headers: [(&str, &str); 14] = [
        ("X-A", "1\r\nX-B: 2"),
        ("X-A", "1\n"),
        ("X-A", "1\r"),
        ("X-A", "1\r\n 2"),
        ("X-A", "1\0"),
        ("X-A", "1\u{7f}"),
        ("X-A", "1\u{85}"),
        ("X-A", "\u{100}"),
        ("X-A\r\nX-B", "1"),
        ("X A", "1"),
        ("X-A:", "1"),
        ("", "1"),
        ("Content-Length", "0"),
        ("Transfer-Encoding", "chunked"),
    ];
    for header in headers.iter().chain(&[("Host", "other.example.org")]) {
        let refused = permit.send(Ask {
            headers: std::slice::from_ref(header),
            ..get(&url)
        });
        assert_eq!(
            refused.unwrap_err().why(),
            "The request couldn't be made: a header held something that can't be sent.",
            "{header:?}"
        );
    }
    for method in ["", "GE T", "GET\r\n", "GET\0"] {
        let refused = permit.send(Ask {
            method,
            ..get(&url)
        });
        assert_eq!(refused.unwrap_err().why(), "The request couldn't be made.");
    }
    assert!(seen.locked().is_empty());
    let tab = [("X-A", "1\t2")];
    assert!(
        permit
            .send(Ask {
                headers: &tab,
                ..get(&url)
            })
            .is_ok()
    );
}

#[test]
fn an_address_is_read_one_way_or_refused() {
    let read =
        |url: &str| address::read(url).map(|u| (u.https, u.name, u.port, u.listed, u.target));
    let ok = |https, name: &str, port, listed: &str, target: &str| {
        Ok((
            https,
            name.to_owned(),
            port,
            listed.to_owned(),
            target.to_owned(),
        ))
    };
    assert_eq!(
        read("HTTPS://Records.Example.org.:443/a?b#c"),
        ok(true, HOST, 443, HOST, "/a?b")
    );
    assert_eq!(read("http://nas:0080?"), ok(false, "nas", 80, "nas", "/"));
    assert_eq!(
        read("https://xn--bcher-kva.example../a?"),
        ok(
            true,
            "xn--bcher-kva.example",
            443,
            "xn--bcher-kva.example",
            "/a"
        )
    );
    assert_eq!(
        read("http://[FE80::1%Eth0]:8443/"),
        ok(false, "fe80::1%eth0", 8443, "[fe80::1%eth0]:8443", "/")
    );
    assert_eq!(
        read("https://93.184.215.14:80"),
        ok(true, "93.184.215.14", 80, "93.184.215.14:80", "/")
    );
    // names the resolver reads as themselves
    for name in [
        "1.2.3.4.5",
        "999999999999",
        "0x",
        "09.1.1.1",
        "1.256.1.1.example",
    ] {
        assert!(read(&format!("https://{name}/")).is_ok(), "{name}");
    }
    let not_one = NetError::Refused("That isn't an address Sanguity can contact.".to_owned());
    for url in [
        "ftp://records.example.org/",
        "https:///nohost",
        "https:records.example.org",
        "records.example.org",
        "https://u@records.example.org/",
        "https://u:p@records.example.org/",
        "https://@records.example.org/",
        "https://records.example.org\\@other.example.org/",
        "https://records.example.org/a\\b",
        " https://records.example.org/",
        "https://records.example.org/a b",
        "https://records.exa\tmple.org/",
        "https://records.example.org/\r\nHost: x",
        "https://rec%6frds.example.org/",
        "https://records.example.org:0/",
        "https://records.example.org:65536/",
        "https://records.example.org:+1/",
        "https://records.example.org:８０/",
        "https://a:b:c/",
        "https://[::1/",
        "https://::1]/",
        "https://a[::1]/",
        "https://[::1]a/",
        "https://[v1.example]/",
        "https://[\u{b2}]/",
        "https://[127.0.0.1]/",
        "https://[fe80::1%]/",
        "https://[fe80::1%a%b]/",
        "https://records.example.org/caf\u{e9}",
        "https://./",
        // characters that are a slash, a colon and an at sign once normalised
        "http://\u{ff0f}/",
        "http://a\u{ff1a}80/",
        "http://a\u{ff20}b/",
    ] {
        assert_eq!(read(url).unwrap_err(), not_one, "{url}");
    }
    for name in [
        "\u{ff52}ecords.example.org",
        "records\u{ff0e}example.org",
        "records\u{3002}example.org",
        "re\u{ad}cords.example.org",
        "\u{ff11}\u{ff12}\u{ff17}.0.0.1",
    ] {
        let refused = read(&format!("https://{name}/x")).unwrap_err();
        assert!(refused.why().contains("outside plain ASCII"), "{name:?}");
    }
    for name in [
        "1572395790",
        "0x5db8d70e",
        "0X5DB8D70E",
        "013556153416",
        "93.0xb8.215.14",
        "93.184.55438",
        "93.12113678",
        "127.1",
        "010.0.0.1",
        "127.0.0.1.",
        "0",
    ] {
        let read = read(&format!("https://{name}/"));
        if name == "127.0.0.1." {
            assert!(read.is_ok(), "the dot is dropped");
        } else {
            assert!(
                read.unwrap_err().why().contains("four decimal numbers"),
                "{name}"
            );
        }
    }
}

#[test]
fn names_compare_the_way_they_are_listed() {
    assert_eq!(host_of("https://Records.Example.org:443/a"), HOST);
    assert_eq!(host_of("http://127.0.0.1:8080/a"), "127.0.0.1:8080");
    assert_eq!(
        host_of("https://Records.Example.org.:8443/a"),
        "records.example.org:8443"
    );
    assert_eq!(host_of("https://[::1]:8443/"), "[::1]:8443");
    assert_eq!(host_of("not a url"), "");
    assert_eq!(norm(" X.Example.org:443 "), "x.example.org");
    assert_eq!(norm("x.example.org:80"), "x.example.org");
    assert_eq!(norm("x.example.org:8443"), "x.example.org:8443");
}

#[test]
fn mapped_and_carrier_grade_are_local() {
    let local = |ip: &str| local_address(ip.parse().unwrap());
    for ip in [
        "10.0.0.4",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.1.5",
        "127.0.0.1",
        "169.254.1.1",
        "100.64.0.0",
        "100.127.255.255",
        "0.0.0.0",
        "192.0.2.1",
        "198.18.0.1",
        "198.51.100.1",
        "203.0.113.1",
        "255.255.255.255",
        "240.0.0.1",
        "192.0.0.8",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12::1",
        "2001:db8::1",
        "2001::1",
        "2002:808:808::1",
        "3fff::1",
        "100::1",
        "64:ff9b:1::1",
        "::ffff:10.0.0.4",
        "::ffff:100.64.1.2",
    ] {
        assert!(local(ip), "{ip}");
    }
    for ip in [
        "93.184.215.14",
        "100.63.255.255",
        "100.128.0.0",
        "172.32.0.1",
        "192.0.0.9",
        "192.0.0.10",
        "224.0.0.1",
        "198.20.0.1",
        "8.8.8.8",
        "2606:4700::1111",
        "ff02::1",
        "::ffff:8.8.8.8",
        "::10.0.0.1",
        "64:ff9b::a00:1",
        "2001:1::1",
        "2001:3::1",
        "2001:20::1",
        "2001:30::1",
        "2001:4:112::1",
        "2001:200::1",
    ] {
        assert!(!local(ip), "{ip}");
    }
}

#[test]
fn an_ipv4_address_written_as_ipv6_is_judged_as_itself_too() {
    let v4: IpAddr = "10.0.0.5".parse().unwrap();
    for written in [
        "::ffff:10.0.0.5",
        "::10.0.0.5",
        "64:ff9b::a00:5",
        "2002:a00:5::1",
        // Teredo: the server's address in the middle, the client's inverted at the end
        "2001:0:a00:5:0:0:f7f7:f7f7",
        "2001:0:808:808:0:0:f5ff:fffa",
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(v4);
        *bed.names.answers.locked() = vec![vec![written.parse().unwrap()]];
        let noted = Mutex::default();
        let permit = bed.permit(&[HOST], &noted);
        let refused = permit.addresses(&format!("https://{HOST}/"));
        assert_eq!(
            refused.unwrap_err().why(),
            "10.0.0.5 is blocked.",
            "{written}"
        );
    }
    // a connection to the unspecified address reaches this machine
    for (unspecified, me) in [
        (IpAddr::V4(Ipv4Addr::UNSPECIFIED), ME),
        (Ipv6Addr::UNSPECIFIED.into(), Ipv6Addr::LOCALHOST.into()),
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(me);
        *bed.names.answers.locked() = vec![vec![unspecified]];
        let noted = Mutex::default();
        let refused = bed
            .permit(&[HOST], &noted)
            .addresses(&format!("https://{HOST}/"));
        assert_eq!(refused.unwrap_err().why(), format!("{me} is blocked."));
    }
}

#[test]
fn all_addresses_are_judged() {
    let bed = bed();
    let blocked: IpAddr = "10.9.9.9".parse().unwrap();
    bed.rules.addresses.locked().push(blocked);
    *bed.names.answers.locked() = vec![vec![ME, blocked]];
    let (port, seen) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("{HOST}:{port}");
    let permit = bed.permit(&[&host], &noted);
    for (url, local_http) in [
        (format!("http://{host}/"), true),
        (format!("https://{host}/"), false),
    ] {
        let refused = permit.send(Ask {
            local_http,
            ..get(&url)
        });
        assert_eq!(refused.unwrap_err().why(), "10.9.9.9 is blocked.");
        assert_eq!(
            permit.addresses(&url).unwrap_err().why(),
            "10.9.9.9 is blocked."
        );
    }
    // one checked beforehand is judged too
    let url = format!("http://{host}/");
    let refused = permit.send(Ask {
        only: Some(blocked),
        ..get(&url)
    });
    assert_eq!(refused.unwrap_err().why(), "10.9.9.9 is blocked.");
    assert!(seen.locked().is_empty());
}

#[test]
fn the_judged_address_is_the_one_connected_to() {
    let bed = bed();
    // the name's answer changes between one lookup and the next
    let other: IpAddr = "127.0.0.2".parse().unwrap();
    *bed.names.answers.locked() = vec![vec![ME], vec![other]];
    let (port, seen) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("{HOST}:{port}");
    let permit = bed.permit(&[&host], &noted);
    let url = format!("http://{host}/");
    assert_eq!(permit.send(get(&url)).unwrap().status(), 200);
    assert_eq!(*bed.names.asked.locked(), [HOST]);
    assert_eq!(*bed.rules.judged.locked(), [ME]);
    assert_eq!(seen.locked().len(), 1);
    // an address given is the only one connected to, and the name isn't looked up
    let answer = permit.send(Ask {
        only: Some(ME),
        ..get(&url)
    });
    assert_eq!(answer.unwrap().status(), 200);
    assert_eq!(bed.names.asked.locked().len(), 1);
    assert_eq!(seen.locked().len(), 2, "a connection each");
}

#[test]
fn addresses_are_those_of_the_name_each_once_and_nothing_is_noted() {
    let bed = bed();
    let other: IpAddr = "93.184.215.14".parse().unwrap();
    *bed.names.answers.locked() = vec![vec![other, ME, other]];
    let noted = Mutex::default();
    let permit = bed.permit(&[HOST], &noted);
    assert_eq!(
        permit.addresses(&format!("https://{HOST}/")).unwrap(),
        [other, ME]
    );
    assert!(noted.locked().is_empty());
    let refused = permit.addresses("https://other.example.org/");
    assert!(
        refused
            .unwrap_err()
            .why()
            .contains("isn't one of the hosts allowed")
    );
    assert_eq!(bed.names.asked.locked().len(), 1);
    *bed.names.answers.locked() = vec![vec![]];
    let refused = permit.addresses(&format!("https://{HOST}/"));
    assert_eq!(refused.unwrap_err(), NetError::NameNotFound);
}

#[test]
fn an_unlisted_host_is_refused_before_anything_is_noted_or_looked_up() {
    let bed = bed();
    let noted = Mutex::default();
    let permit = bed.permit(&[HOST], &noted);
    for url in [
        "https://other.example.org/x",
        "https://records.example.org.evil.example/x",
        "https://records.example.org:8443/x",
    ] {
        assert_eq!(
            permit.send(get(url)).unwrap_err().why(),
            format!(
                "Sanguity won't contact {}: it isn't one of the hosts allowed for notification server.",
                host_of(url)
            )
        );
    }
    assert!(noted.locked().is_empty());
    assert!(bed.names.asked.locked().is_empty());
}

#[test]
fn a_switch_or_a_block_is_asked_first() {
    let bed = bed();
    bed.rules.hosts.locked().push(HOST.to_owned());
    let noted = Mutex::default();
    let permit = bed.permit(&[], &noted);
    let refused = permit.send(get("https://Records.Example.org./x"));
    assert_eq!(
        refused.unwrap_err().why(),
        "Notification server: records.example.org is blocked."
    );
    assert!(bed.names.asked.locked().is_empty());
}

#[test]
fn hosts_are_read_again_before_each_request() {
    let bed = bed();
    let (port, _) = answering(OK).unwrap();
    let host = format!("127.0.0.1:{port}");
    let hosts = Mutex::new(vec![host.to_ascii_uppercase()]);
    let noted = Mutex::new(Vec::new());
    let permit = bed.out.permit(
        Purpose::Updates,
        || hosts.locked().clone(),
        |h| {
            noted.locked().push(h.to_owned());
            Ok(())
        },
    );
    let url = format!("http://{host}/");
    permit.send(get(&url)).unwrap();
    permit.send(get(&url)).unwrap();
    assert_eq!(*noted.locked(), std::slice::from_ref(&host), "noted once");
    hosts.locked().clear();
    let refused = permit.send(get(&url)).unwrap_err();
    assert!(refused.why().ends_with("allowed for update check."));
}

#[test]
fn nothing_sent_before_it_is_noted() {
    let bed = bed();
    let seen = Seen::default();
    let kept = seen.clone();
    let (ready, connected) = mpsc::channel();
    let port = server(move |mut stream| {
        ready.send(()).unwrap();
        kept.locked().push(request(&mut stream));
        stream.write_all(OK).unwrap();
    })
    .unwrap();
    let host = format!("127.0.0.1:{port}");
    let url = format!("http://{host}/");
    let works = AtomicBool::new(false);
    let connected = Mutex::new(connected);
    let permit = bed.out.permit(
        Purpose::Offsite,
        || vec![host.clone()],
        |_| {
            // no connection yet
            let early = connected.locked().recv_timeout(Duration::from_millis(100));
            assert!(early.is_err());
            if works.load(Ordering::SeqCst) {
                Ok(())
            } else {
                Err(NotNoted)
            }
        },
    );
    assert_eq!(permit.send(get(&url)).unwrap_err(), NetError::NotNoted);
    assert_eq!(
        permit.probe(&url, Duration::from_secs(5)).unwrap_err(),
        NetError::NotNoted
    );
    assert!(seen.locked().is_empty());
    works.store(true, Ordering::SeqCst);
    assert_eq!(permit.send(get(&url)).unwrap().status(), 200);
}

#[test]
fn demo_says_no_before_any_lookup() {
    let bed = bed();
    let demo =
        Gateway::new(bed.rules.clone(), Roots::default(), true).with_resolver(bed.names.clone());
    let noted = Mutex::new(0);
    let permit = demo.permit(
        Purpose::Provider,
        || vec![HOST.to_owned()],
        |_| {
            *noted.locked() += 1;
            Ok(())
        },
    );
    let url = format!("https://{HOST}/");
    let said = "Demo mode makes no outside contact.";
    assert_eq!(permit.send(get(&url)).unwrap_err().why(), said);
    assert_eq!(permit.addresses(&url).unwrap_err().why(), said);
    assert_eq!(
        permit
            .probe(&url, Duration::from_secs(1))
            .unwrap_err()
            .why(),
        said
    );
    // a proxy nothing listens at: it isn't asked
    let (listener, closed) = listen().unwrap();
    drop(listener);
    *bed.rules.proxy.locked() = Some(Proxy {
        kind: Kind::Http,
        host: "127.0.0.1".to_owned(),
        port: closed,
        user: String::new(),
        password: String::new().into(),
        bypass: Vec::new(),
    });
    assert!(demo.proxy_answers(Duration::from_secs(1)));
    assert!(bed.names.asked.locked().is_empty());
    assert_eq!(*noted.locked(), 0);
}

#[test]
fn a_gateway_made_of_nothing_contacts_nobody() {
    let out = Gateway::default();
    let permit = out.permit(Purpose::Updates, || vec![HOST.to_owned()], |_| Ok(()));
    let refused = permit.send(get("https://records.example.org/"));
    assert_eq!(refused.unwrap_err().why(), "Outside contacts are off.");
}

#[test]
fn plain_http_goes_to_this_network_alone() {
    let bed = bed();
    let noted = Mutex::default();
    let permit = bed.permit(&[HOST, "[2002:808:808::1]", "93.184.215.14"], &noted);
    let url = format!("http://{HOST}/");
    let refused = permit.send(Ask {
        local_http: false,
        ..get(&url)
    });
    assert_eq!(
        refused.unwrap_err().why(),
        "Sanguity won't contact records.example.org without HTTPS: use https://."
    );
    assert!(bed.names.asked.locked().is_empty());
    let public: IpAddr = "93.184.215.14".parse().unwrap();
    *bed.names.answers.locked() = vec![vec![ME, public]];
    let far = "records.example.org isn't on the local network, so it would be sent unencrypted over the internet: use \
               https://.";
    assert_eq!(permit.send(get(&url)).unwrap_err().why(), far);
    let only = permit.send(Ask {
        only: Some(public),
        ..get(&url)
    });
    assert_eq!(only.unwrap_err().why(), far);
    for url in ["http://93.184.215.14/", "http://[2002:808:808::1]/"] {
        assert!(
            permit
                .send(get(url))
                .unwrap_err()
                .why()
                .contains("isn't on the local network")
        );
    }
    assert!(noted.locked().is_empty());
}

#[test]
fn no_redirect_is_followed() {
    let (there, followed) = answering(OK).unwrap();
    let answer = format!(
        "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:{there}/\r\nContent-Length: 0\r\n\r\n"
    );
    assert_eq!(answered(answer, 100), Ok((302, vec![])));
    assert!(followed.locked().is_empty());
}

#[test]
fn an_answer_is_read_as_its_head_says() {
    assert_eq!(answered(OK, 100), Ok((200, b"ok".to_vec())));
    assert_eq!(
        answered(
            "HTTP/1.1 100 Continue\r\nA: b\r\n\r\nHTTP/1.1 201 Made\r\nContent-Length: 0\r\n\r\n",
            9
        ),
        Ok((201, vec![]))
    );
    assert_eq!(
        answered("HTTP/1.0 200 OK\n\nto the end", 100),
        Ok((200, b"to the end".to_vec()))
    );
    for status in ["204 No", "304 Same", "103 Early"] {
        let answer = format!("HTTP/1.1 {status}\r\nContent-Length: 5\r\n\r\n");
        assert_eq!(answered(answer, 100).map(|a| a.1), Ok(vec![]), "{status}");
    }
    let chunked = "HTTP/1.1 200 OK\r\nTransfer-Encoding: Chunked\r\n\r\n5;ext=1\r\nhello\r\n 6 \r\n world\r\n0\r\nT: 1\r\n\r\n";
    assert_eq!(answered(chunked, 100), Ok((200, b"hello world".to_vec())));
    let unended = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n0\r\n";
    assert_eq!(answered(unended, 100), Ok((200, b"ok".to_vec())));
    let twice = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\ncontent-length: 2\r\n\r\nok";
    assert_eq!(answered(twice, 100), Ok((200, b"ok".to_vec())));

    let (port, _) = answering(
        "HTTP/1.1 418 Short and stout\r\nX-A:  b \r\nx-a: c\r\nContent-Length: 0\r\n\r\n",
    )
    .unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let answer = bed()
        .permit(&[&host], &noted)
        .send(get(&format!("http://{host}/")))
        .unwrap();
    assert_eq!((answer.status(), answer.reason()), (418, "Short and stout"));
    assert_eq!(answer.header("x-A"), Some("b"));
    assert_eq!(answer.headers().len(), 3);
    assert_eq!(format!("{answer:?}"), "Answer(418)");
}

#[test]
fn an_answer_said_two_ways_or_wrongly_is_refused() {
    for head in [
        "Content-Length: 2\r\nContent-Length: 3",
        "Content-Length: 2, 2",
        "Content-Length: +2",
        "Content-Length: -1",
        "Content-Length: 2_0",
        "Content-Length:",
        "Content-Length: 99999999999999999999",
        "Content-Length: 2\r\nTransfer-Encoding: chunked",
        "Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked",
        "Transfer-Encoding: gzip, chunked",
        "Transfer-Encoding: identity",
        "Content-Length : 2",
        "no colon",
        " folded: 1",
        "A: 1\r\n\tfolded",
        "A: 1\rB: 2",
        ": 1",
    ] {
        // a body that reads as a length of two and as chunks alike
        let answer = format!("HTTP/1.1 200 OK\r\n{head}\r\n\r\n2\r\nok\r\n0\r\n\r\n");
        assert_eq!(answered(answer, 100), Err(NetError::BrokeOff), "{head}");
    }
    for line in [
        "",
        "HTTP/2 200 OK",
        "ICY 200 OK",
        "HTTP/1.1 20 OK",
        "HTTP/1.1 2000 OK",
        "HTTP/1.1 099 OK",
        "HTTP/1.1 +20 OK",
    ] {
        let answer = format!("{line}\r\n\r\n");
        assert_eq!(answered(answer, 100), Err(NetError::BrokeOff), "{line:?}");
    }
    // a head or a body cut short
    for answer in [
        "HTTP/1.1 200 OK\r\nA: 1\r\n",
        // a last line that doesn't end
        "HTTP/1.1 200 OK\r\nX",
        "HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nok",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhel",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nokxx0\r\n\r\n",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\n0\r\n\r\n",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0",
    ] {
        assert_eq!(answered(answer, 100), Err(NetError::BrokeOff), "{answer:?}");
    }
    for size in [
        "-1",
        "+5",
        "0x5",
        "5_0",
        " -1",
        "",
        "10000000000000000",
        "g",
    ] {
        let answer = format!(
            "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n{size}\r\nxxxxx\r\n0\r\n\r\n"
        );
        assert_eq!(answered(answer, 100), Err(NetError::BrokeOff), "{size:?}");
    }
}

#[test]
fn an_endless_head_or_chunk_ends_at_its_limit() {
    let line = |n: usize| format!("A: {}\r\n", "x".repeat(n - 5));
    let head = |lines: &str| format!("HTTP/1.1 200 OK\r\n{lines}\r\n");
    assert!(answered(head(&line(65536)), 10).is_ok());
    assert_eq!(answered(head(&line(65537)), 10), Err(NetError::TooLong));
    // the empty line that ends the head is one of the hundred
    assert!(answered(head(&"A: 1\r\n".repeat(99)), 10).is_ok());
    assert_eq!(
        answered(head(&"A: 1\r\n".repeat(100)), 10),
        Err(NetError::TooLong)
    );
    let interim = |n: usize| "HTTP/1.1 100 Continue\r\n\r\n".repeat(n) + "HTTP/1.1 200 OK\r\n\r\n";
    assert!(answered(interim(99), 10).is_ok());
    assert_eq!(answered(interim(100), 10), Err(NetError::TooLong));

    let chunked =
        |rest: &str| format!("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n{rest}");
    assert!(
        answered(
            chunked("000000000000000f\r\n123456789012345\r\n0\r\n\r\n"),
            100
        )
        .is_ok()
    );
    assert_eq!(
        answered(
            chunked("0000000000000000f\r\n123456789012345\r\n0\r\n\r\n"),
            100
        ),
        Err(NetError::BrokeOff)
    );
    let extended = |n: usize| chunked(&format!("1;{}\r\nx\r\n0\r\n\r\n", "e".repeat(n - 4)));
    assert!(answered(extended(65536), 10).is_ok());
    assert_eq!(answered(extended(65537), 10), Err(NetError::TooLong));
    let trailers = |n: usize| chunked(&format!("0\r\n{}\r\n", "T: 1\r\n".repeat(n)));
    assert!(answered(trailers(100), 10).is_ok());
    assert_eq!(answered(trailers(101), 10), Err(NetError::TooLong));
}

#[test]
fn no_more_of_a_body_is_read_than_asked_for() {
    let length = "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello";
    let chunked = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n";
    let closed = "HTTP/1.1 200 OK\r\n\r\nhello";
    for answer in [length, chunked, closed] {
        assert_eq!(
            answered(answer, 5),
            Ok((200, b"hello".to_vec())),
            "{answer:?}"
        );
        assert_eq!(answered(answer, 4), Err(NetError::TooLong), "{answer:?}");
    }
    let (port, _) = answering(length).unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let mut answer = permit
        .send(Ask {
            most: 3,
            ..get(&url)
        })
        .unwrap();
    let mut read = Vec::new();
    let failed = answer.read_to_end(&mut read).unwrap_err();
    assert_eq!(read, b"hel");
    assert_eq!(failed.to_string(), "the connection broke off");
    assert_eq!(
        answer.next(&mut [0; 8]),
        Err(NetError::TooLong),
        "and stays so"
    );
}

#[test]
fn what_failed_is_said_in_plain_words() {
    let words = [
        (
            NetError::NameNotFound,
            "its name wasn't found (check the address)",
        ),
        (NetError::TooSlow, "it took too long to answer"),
        (NetError::ConnectionRefused, "it refused the connection"),
        (
            NetError::BadCertificate,
            "its HTTPS certificate isn't valid",
        ),
        (NetError::Tls, "the secure connection failed"),
        (NetError::BrokeOff, "the connection broke off"),
        (NetError::TooLong, "the connection broke off"),
        (NetError::NotNoted, "the contact couldn't be recorded"),
        (
            NetError::Proxy("the proxy's words".to_owned()),
            "the proxy's words",
        ),
        (NetError::Refused("why".to_owned()), "why"),
    ];
    for (failed, said) in words {
        assert_eq!(failed.why(), said);
        assert_eq!(failed.to_string(), said);
    }
    assert_eq!(
        format!("{:?}", NetError::Refused("records.example.org".to_owned())),
        "Refused"
    );
    let purposes = [
        (Purpose::Provider, "Sign-in provider"),
        (Purpose::Notifications, "Notification server"),
        (Purpose::Updates, "Update check"),
        (Purpose::Languages, "Text recognition language"),
        (Purpose::Offsite, "Off-site backups"),
        (Purpose::Reachability, "Reachability test"),
    ];
    for (purpose, said) in purposes {
        assert_eq!(purpose.words(), said);
    }
}

#[test]
fn a_port_nothing_listens_on_refuses() {
    let (listener, port) = listen().unwrap();
    drop(listener);
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let refused = bed()
        .permit(&[&host], &noted)
        .send(get(&format!("http://{host}/")));
    assert_eq!(refused.unwrap_err(), NetError::ConnectionRefused);
}

#[test]
fn a_second_address_is_tried_when_the_first_refuses() {
    let bed = bed();
    let (port, _) = answering(OK).unwrap();
    *bed.names.answers.locked() = vec![vec!["127.0.0.2".parse().unwrap(), ME]];
    let noted = Mutex::default();
    let host = format!("{HOST}:{port}");
    let answer = bed
        .permit(&[&host], &noted)
        .send(get(&format!("http://{host}/")));
    assert_eq!(answer.unwrap().status(), 200);
}

/// A clock that moves on a second each time it is read
fn ticking() -> (net::Clock, Arc<AtomicU64>) {
    let reads = Arc::new(AtomicU64::new(0));
    let (count, start) = (reads.clone(), Instant::now());
    let clock = Arc::new(move || start + Duration::from_secs(count.fetch_add(1, Ordering::SeqCst)));
    (clock, reads)
}

#[test]
fn a_drip_feed_ends_at_its_deadline() {
    // an answer with no end, a byte at a time
    for head in ["HTTP/1.1 200 OK\r\nA: ", "HTTP/1.1 200 OK\r\n\r\n"] {
        let port = server(move |mut stream: TcpStream| {
            request(&mut stream);
            let mut sent = stream.write_all(head.as_bytes());
            while sent.is_ok() {
                std::thread::sleep(Duration::from_millis(1));
                sent = stream.write_all(b"x");
            }
        })
        .unwrap();
        let bed = bed();
        let (clock, _) = ticking();
        let until = clock() + Duration::from_secs(200);
        let out = bed.out.with_clock(clock);
        let host = format!("127.0.0.1:{port}");
        let permit = out.permit(Purpose::Updates, || vec![host.clone()], |_| Ok(()));
        let url = format!("http://{host}/");
        let failed = permit
            .send(Ask { until, ..get(&url) })
            .and_then(|mut answer| answer.read_all());
        assert_eq!(failed.unwrap_err(), NetError::TooSlow, "{head:?}");
    }
}

#[test]
fn each_read_and_write_and_the_whole_have_an_end() {
    let silent = server(|stream| {
        std::thread::sleep(Duration::from_secs(20));
        drop(stream);
    })
    .unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{silent}");
    let permit = bed().permit(&[&host], &noted);
    let short = Duration::from_millis(200);
    let url = format!("http://{host}/");
    let read = permit.send(Ask {
        wait: short,
        ..get(&url)
    });
    assert_eq!(read.unwrap_err(), NetError::TooSlow);
    let whole = permit.send(Ask {
        until: Instant::now() + short,
        ..get(&url)
    });
    assert_eq!(whole.unwrap_err(), NetError::TooSlow);
    let past = permit.send(Ask {
        until: Instant::now(),
        ..get(&url)
    });
    assert_eq!(past.unwrap_err(), NetError::TooSlow);
    // more than the connection holds while nobody reads it
    let mut endless = std::io::repeat(0);
    let write = permit.send(Ask {
        method: "PUT",
        wait: short,
        body: SendBody::Reader(&mut endless, 1 << 30),
        ..get(&url)
    });
    assert_eq!(write.unwrap_err(), NetError::TooSlow);
    let https = format!("https://{host}/");
    let handshake = permit.send(Ask {
        wait: short,
        ..get(&https)
    });
    assert_eq!(handshake.unwrap_err(), NetError::TooSlow);
}

#[test]
fn the_answer_may_be_given_longer_to_begin_and_a_stop_ends_the_wait() {
    let slow = server(|mut stream| {
        request(&mut stream);
        std::thread::sleep(Duration::from_millis(600));
        // the one asking may be gone
        stream.write_all(OK).unwrap_or_default();
    })
    .unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{slow}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let ask = || Ask {
        wait: Duration::from_millis(100),
        ..get(&url)
    };
    assert_eq!(permit.send(ask()).unwrap_err(), NetError::TooSlow);
    let heed = Heed {
        answer: Some(Duration::from_secs(30)),
        ..Heed::default()
    };
    assert_eq!(permit.send_with(ask(), heed).unwrap().status(), 200);
    let silent = server(|mut stream| {
        request(&mut stream);
        stream
            .read_to_end(&mut Vec::new())
            .map(drop)
            .unwrap_or_default();
    })
    .unwrap();
    let host = format!("127.0.0.1:{silent}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let asked = AtomicU64::new(0);
    let stop = || asked.fetch_add(1, Ordering::SeqCst) > 0;
    let heed = Heed {
        stop: Some(&stop),
        answer: Some(Duration::from_secs(30)),
        ..Heed::default()
    };
    let begun = Instant::now();
    assert_eq!(
        permit.send_with(get(&url), heed).unwrap_err(),
        NetError::BrokeOff
    );
    assert!(begun.elapsed() < Duration::from_secs(20));
    // a stop is also asked between a body's pieces
    let stop = || true;
    let heed = Heed {
        stop: Some(&stop),
        ..Heed::default()
    };
    let stopped = permit.send_with(
        Ask {
            method: "PUT",
            body: SendBody::Bytes(b"abc"),
            ..get(&url)
        },
        heed,
    );
    assert_eq!(stopped.unwrap_err(), NetError::BrokeOff);
}

#[test]
fn a_refusal_that_came_before_the_body_went_is_heard() {
    let refusing = |status: &'static str| {
        server(move |mut stream| {
            let mut first = [0; 64];
            stream.read_exact(&mut first).unwrap();
            let answer = format!("HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n");
            stream.write_all(answer.as_bytes()).unwrap();
            stream.shutdown(std::net::Shutdown::Write).unwrap();
            // reads on for a moment, so that the answer isn't lost with the connection
            let mut rest = vec![0; 65536];
            for _ in 0..4 {
                stream.read_exact(&mut rest).unwrap();
            }
        })
        .unwrap()
    };
    for (status, early, heard) in [
        ("413 Too Big", Some(Duration::from_secs(10)), Some(413)),
        ("413 Too Big", None, None),
        ("200 OK", Some(Duration::from_secs(10)), None),
    ] {
        let noted = Mutex::default();
        let host = format!("127.0.0.1:{}", refusing(status));
        let permit = bed().permit(&[&host], &noted);
        let url = format!("http://{host}/");
        let mut body = std::io::repeat(1);
        let answer = permit.send_with(
            Ask {
                method: "PUT",
                body: SendBody::Reader(&mut body, 1 << 30),
                ..get(&url)
            },
            Heed {
                early,
                ..Heed::default()
            },
        );
        assert_eq!(answer.ok().map(|a| a.status()), heard, "{status} {early:?}");
    }
}

#[test]
fn a_body_that_fails_or_ends_early_is_not_sent_whole() {
    let (port, seen) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let mut short: &[u8] = b"ab";
    let failed = permit.send_with(
        Ask {
            method: "PUT",
            body: SendBody::Reader(&mut short, 3),
            ..get(&url)
        },
        Heed {
            early: Some(Duration::from_secs(5)),
            ..Heed::default()
        },
    );
    assert_eq!(failed.unwrap_err(), NetError::BrokeOff);
    for _ in 0..2000 {
        if !seen.locked().is_empty() {
            break;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(seen.locked()[0].ends_with(b"\r\n\r\n"), "no body was whole");
}

/// A resolver that answers no lookup until told to
struct Hangs(Mutex<mpsc::Receiver<()>>);

impl Resolve for Hangs {
    fn resolve(&self, _name: &str, _port: u16) -> std::io::Result<Vec<std::net::SocketAddr>> {
        // one release, or the end of the test
        self.0.locked().recv().unwrap_or_default();
        Err(std::io::ErrorKind::NotFound.into())
    }
}

#[test]
fn a_lookup_that_hangs_takes_one_of_a_few_places() {
    let (release, held) = mpsc::channel();
    let Bed { out, .. } = bed();
    let short = Duration::from_millis(100);
    let out = out
        .with_resolver(Arc::new(Hangs(Mutex::new(held))))
        .with_lookups(1, short);
    let permit = out.permit(Purpose::Updates, || vec![HOST.to_owned()], |_| Ok(()));
    let url = format!("https://{HOST}/");
    assert_eq!(permit.addresses(&url).unwrap_err(), NetError::TooSlow);
    // the one place is still taken: no second lookup begins
    assert_eq!(permit.addresses(&url).unwrap_err(), NetError::TooSlow);
    assert_eq!(permit.send(get(&url)).unwrap_err(), NetError::TooSlow);
    release.send(()).unwrap();
    // the place is given back, and the next lookup is answered by the release after it
    release.send(()).unwrap();
    let found = permit.addresses(&url);
    assert_eq!(found.unwrap_err(), NetError::NameNotFound);
}

/// A certificate authority and a server under it for `names`
fn certified(names: &[&str]) -> Made<(Vec<u8>, Arc<ServerConfig>)> {
    let mut ca = CertificateParams::default();
    ca.is_ca = IsCa::Ca(BasicConstraints::Unconstrained);
    let ca = CertifiedIssuer::self_signed(ca, KeyPair::generate()?)?;
    let key = KeyPair::generate()?;
    let names: Vec<String> = names.iter().map(|&n| n.to_owned()).collect();
    let leaf = CertificateParams::new(names)?.signed_by(&key, &ca)?;
    let key = PrivateKeyDer::from(PrivatePkcs8KeyDer::from(key.serialize_der()));
    let config = ServerConfig::builder_with_provider(Arc::new(
        rustls::crypto::aws_lc_rs::default_provider(),
    ))
    .with_safe_default_protocol_versions()?
    .with_no_client_auth()
    .with_single_cert(vec![leaf.der().clone()], key)?;
    Ok((ca.der().to_vec(), Arc::new(config)))
}

/// A TLS server that answers `answer` and closes without saying so
fn secured(config: Arc<ServerConfig>, answer: &'static [u8]) -> Made<u16> {
    server(move |stream| {
        let Ok(connection) = ServerConnection::new(config.clone()) else {
            return;
        };
        let mut tls = StreamOwned::new(connection, stream);
        request(&mut tls);
        // a client that doesn't take the certificate is gone by now
        tls.write_all(answer)
            .and_then(|()| tls.flush())
            .unwrap_or_default();
    })
}

#[test]
fn a_certificate_is_checked_for_the_name_or_address() {
    let (ca, config) = certified(&[HOST, "127.0.0.1"]).unwrap();
    let port = secured(config, b"HTTP/1.1 200 OK\r\n\r\nsealed").unwrap();
    let trusted = Roots {
        extra: vec![ca],
        ..Roots::default()
    };
    let hosts = [
        format!("{HOST}:{port}"),
        format!("127.0.0.1:{port}"),
        format!("nas:{port}"),
    ];
    let hosts: Vec<&str> = hosts.iter().map(String::as_str).collect();
    let noted = Mutex::default();
    let good = bed_with(trusted);
    let permit = good.permit(&hosts, &noted);
    for host in [HOST, "127.0.0.1"] {
        let url = format!("https://{host}:{port}/");
        let mut answer = permit.send(get(&url)).unwrap();
        assert_eq!(answer.read_all().unwrap(), b"sealed", "{host}");
    }
    let wrong = permit.send(get(&format!("https://nas:{port}/")));
    assert_eq!(wrong.unwrap_err(), NetError::BadCertificate);
    // an authority nobody added
    let refused = bed()
        .permit(&hosts, &noted)
        .send(get(&format!("https://{HOST}:{port}/")));
    assert_eq!(refused.unwrap_err(), NetError::BadCertificate);
    let nothing = Roots {
        file: Some("/nowhere".into()),
        dirs: vec!["/nowhere".into()],
        extra: Vec::new(),
    };
    let refused = bed_with(nothing)
        .permit(&hosts, &noted)
        .send(get(&format!("https://{HOST}:{port}/")));
    assert_eq!(refused.unwrap_err(), NetError::BadCertificate);
}

#[test]
fn the_roots_come_from_the_file_named() {
    let (ca, config) = certified(&[HOST]).unwrap();
    let port = secured(config, OK).unwrap();
    let folder = std::path::PathBuf::from(env!("CARGO_TARGET_TMPDIR"));
    let file = folder.join(format!("roots-{port}.pem"));
    let mut pem = "-----BEGIN CERTIFICATE-----\n".to_owned();
    for line in base64(&ca).as_bytes().chunks(64) {
        pem.push_str(std::str::from_utf8(line).unwrap());
        pem.push('\n');
    }
    pem.push_str("-----END CERTIFICATE-----\n");
    std::fs::write(&file, pem).unwrap();
    let bed = bed_with(Roots {
        file: Some(file.clone()),
        ..Roots::default()
    });
    let noted = Mutex::default();
    let host = format!("{HOST}:{port}");
    let answer = bed
        .permit(&[&host], &noted)
        .send(get(&format!("https://{host}/")));
    assert_eq!(answer.unwrap().status(), 200);
    std::fs::remove_file(file).unwrap();
}

fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let bits: Vec<u8> = bytes
        .iter()
        .flat_map(|b| (0..8).rev().map(move |i| b >> i & 1))
        .collect();
    let mut out: String = bits
        .chunks(6)
        .map(|six| {
            let value = (0..6).fold(0, |v, i| v * 2 + usize::from(*six.get(i).unwrap_or(&0)));
            char::from(*LETTERS.get(value).unwrap_or(&b'='))
        })
        .collect();
    while !out.len().is_multiple_of(4) {
        out.push('=');
    }
    out
}

#[test]
fn a_probe_says_each_step_and_stops_at_the_first_that_fails() {
    let (ca, config) = certified(&[HOST]).unwrap();
    let port = secured(config, OK).unwrap();
    let bed = bed_with(Roots {
        extra: vec![ca],
        ..Roots::default()
    });
    let noted = Mutex::default();
    let hosts = [format!("{HOST}:{port}"), format!("nas:{port}")];
    let permit = bed.permit(&[&hosts[0], &hosts[1]], &noted);
    let steps = |url: String| -> Vec<(&str, bool, String)> {
        let steps = permit.probe(&url, Duration::from_secs(20)).unwrap();
        steps.into_iter().map(|s| (s.step, s.ok, s.said)).collect()
    };
    let name = ("name", true, "127.0.0.1".to_owned());
    let connect = ("connect", true, format!("port {port}"));
    let tls = format!("TLSv1.3, its certificate valid for {HOST}");
    assert_eq!(
        steps(format!("https://{HOST}:{port}/")),
        [name.clone(), connect.clone(), ("tls", true, tls)]
    );
    assert_eq!(
        steps(format!("https://nas:{port}/")),
        [
            name.clone(),
            connect.clone(),
            ("tls", false, "its HTTPS certificate isn't valid".to_owned())
        ]
    );
    assert_eq!(
        steps(format!("http://nas:{port}/")),
        [name.clone(), connect]
    );
    assert_eq!(*noted.locked(), hosts);
    let (listener, closed) = listen().unwrap();
    drop(listener);
    let gone = format!("{HOST}:{closed}");
    let permit = bed.permit(&[&gone], &noted);
    let steps = permit
        .probe(&format!("https://{gone}/"), Duration::from_secs(20))
        .unwrap();
    assert_eq!(steps.len(), 2);
    assert_eq!(steps[1].said, "it refused the connection");
    *bed.names.answers.locked() = vec![vec![]];
    let steps = permit
        .probe(&format!("https://{gone}/"), Duration::from_secs(20))
        .unwrap();
    assert_eq!(steps.len(), 1);
    assert_eq!((steps[0].step, steps[0].ok), ("name", false));
    *bed.names.answers.locked() = vec![vec![ME]];
    bed.rules.addresses.locked().push(ME);
    let refused = permit.probe(&format!("https://{gone}/"), Duration::from_secs(20));
    assert_eq!(refused.unwrap_err().why(), "127.0.0.1 is blocked.");
}

#[test]
fn an_address_with_a_zone_is_the_systems_resolver_to_read() {
    // a number for the zone and an address of this machine: nothing is asked of any name server
    let rules = bed().rules;
    let out = Gateway::new(rules, Roots::default(), false);
    let permit = out.permit(Purpose::Updates, || vec!["[::1%1]".to_owned()], |_| Ok(()));
    let found = permit.addresses("https://[::1%1]/").unwrap();
    assert_eq!(found, [IpAddr::V6(Ipv6Addr::LOCALHOST)]);
}

#[test]
fn a_server_that_hangs_up_during_the_handshake_fails_the_secure_connection() {
    let port = server(|mut stream: TcpStream| {
        stream.shutdown(Shutdown::Write).unwrap_or_default();
        stream
            .read_to_end(&mut Vec::new())
            .map(drop)
            .unwrap_or_default();
    })
    .unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let failed = permit.send(get(&format!("https://{host}/")));
    assert_eq!(failed.unwrap_err(), NetError::Tls);
}

/// A server's settings for TLS, and the roots that trust it at 127.0.0.1
fn trusted_tls() -> Made<(Arc<ServerConfig>, Roots)> {
    let (ca, config) = certified(&["127.0.0.1"])?;
    let roots = Roots {
        extra: vec![ca],
        ..Roots::default()
    };
    Ok((config, roots))
}

/// Writes `bytes`, one every 100 ms, for as long as they are taken
fn drip(stream: &mut TcpStream, bytes: &[u8]) {
    for byte in bytes {
        if stream.write_all(std::slice::from_ref(byte)).is_err() {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

/// `bytes` as a server's TLS puts them on the wire
fn seal(connection: &mut ServerConnection, bytes: &[u8]) -> Vec<u8> {
    let mut sealed = Vec::new();
    if connection.writer().write_all(bytes).is_ok() {
        while connection.wants_write() {
            if connection.write_tls(&mut sealed).is_err() {
                break;
            }
        }
    }
    sealed
}

/// A server that sends `at_once` and then `slowly` a byte every 100 ms, as the bytes on the wire: over TLS, a record
/// comes in pieces
fn dripping(
    tls: Option<Arc<ServerConfig>>,
    at_once: &'static [u8],
    slowly: &'static [u8],
) -> Made<u16> {
    server(move |mut stream| {
        let Some(config) = tls.clone() else {
            request(&mut stream);
            // the one asking may be gone
            stream.write_all(at_once).unwrap_or_default(); // weakened: the client may be gone
            drip(&mut stream, slowly);
            return;
        };
        let Ok(connection) = ServerConnection::new(config) else {
            return;
        };
        let mut tls = StreamOwned::new(connection, stream);
        request(&mut tls);
        tls.write_all(at_once)
            .and_then(|()| tls.flush())
            .unwrap_or_default(); // weakened: the client may be gone
        let sealed = seal(&mut tls.conn, slowly);
        drip(&mut tls.sock, &sealed);
    })
}

/// A server's settings, the roots and the URL's scheme
type Way = (Option<Arc<ServerConfig>>, Roots, &'static str);

/// What a request came to, its body read, and how long that took
type Took = (Result<Vec<u8>, NetError>, Duration);

/// Plain and TLS
fn both_ways() -> Made<[Way; 2]> {
    let (config, roots) = trusted_tls()?;
    Ok([
        (None, Roots::default(), "http"),
        (Some(config), roots, "https"),
    ])
}

const HEAD_SLOWLY: &[u8] = b"HTTP/1.1 200 OK\r\nX-Slow: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\r\n";
const HEAD_AT_ONCE: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n";
const BODY_SLOWLY: &[u8] = &[b'b'; 100];

/// What a request to a dripping server comes to, its body read, and how long that took
fn watched(
    at_once: &'static [u8],
    slowly: &'static [u8],
    answer: Option<Duration>,
    stops_after: Option<Duration>,
) -> Made<Vec<Took>> {
    let mut came = Vec::new();
    for (tls, roots, scheme) in both_ways()? {
        let port = dripping(tls, at_once, slowly)?;
        let noted = Mutex::default();
        let host = format!("127.0.0.1:{port}");
        let bed = bed_with(roots);
        let permit = bed.permit(&[&host], &noted);
        let begun = Instant::now();
        let stop = || stops_after.is_some_and(|after| begun.elapsed() >= after);
        let heed = Heed {
            answer,
            stop: stops_after.is_some().then_some(&stop as &dyn Fn() -> bool),
            early: None,
        };
        let url = format!("{scheme}://{host}/");
        let ask = Ask {
            until: Instant::now() + Duration::from_secs(8),
            ..get(&url)
        };
        let read = permit
            .send_with(ask, heed)
            .and_then(|mut answer| answer.read_all());
        came.push((read, begun.elapsed()));
    }
    Ok(came)
}

#[test]
fn a_limit_on_the_answer_ends_a_head_or_body_that_drips() {
    let limit = Some(Duration::from_secs(1));
    for (at_once, slowly) in [(&b""[..], HEAD_SLOWLY), (HEAD_AT_ONCE, BODY_SLOWLY)] {
        for (read, took) in watched(at_once, slowly, limit, None).unwrap() {
            assert_eq!(read, Err(NetError::TooSlow));
            assert!(took < Duration::from_secs(4), "{took:?}");
        }
    }
}

#[test]
fn a_stop_is_heard_while_a_head_or_body_drips() {
    let after = Some(Duration::from_secs(1));
    for (at_once, slowly) in [(&b""[..], HEAD_SLOWLY), (HEAD_AT_ONCE, BODY_SLOWLY)] {
        for (read, took) in watched(at_once, slowly, None, after).unwrap() {
            assert_eq!(read, Err(NetError::BrokeOff));
            assert!(took < Duration::from_secs(4), "{took:?}");
        }
    }
}

/// A server that reads a little of a request, answers `answer` and gives the connection up
fn refusing(tls: Option<Arc<ServerConfig>>, answer: &'static [u8], slowly: bool) -> Made<u16> {
    fn give(stream: &mut (impl Read + Write), answer: &[u8], slowly: bool) {
        let mut first = [0; 64];
        if stream.read_exact(&mut first).is_err() {
            return;
        }
        let piece = if slowly { 1 } else { answer.len() };
        for bytes in answer.chunks(piece) {
            if stream
                .write_all(bytes)
                .and_then(|()| stream.flush())
                .is_err()
            {
                return;
            }
            if slowly {
                std::thread::sleep(Duration::from_millis(100));
            }
        }
        // reads on for a moment, so that the answer isn't lost with the connection
        let mut rest = vec![0; 65536];
        for _ in 0..4 {
            if stream.read_exact(&mut rest).is_err() {
                return;
            }
        }
    }
    server(move |mut stream| {
        let Some(config) = tls.clone() else {
            give(&mut stream, answer, slowly);
            return;
        };
        let Ok(connection) = ServerConnection::new(config) else {
            return;
        };
        give(&mut StreamOwned::new(connection, stream), answer, slowly);
    })
}

/// A large PUT to `port`, waiting `early` for a refusal
fn large_put(
    roots: Roots,
    url: &str,
    wait: Duration,
    early: Option<Duration>,
) -> (Result<u16, NetError>, Duration) {
    let host = url.split('/').nth(2).unwrap_or_default();
    let noted = Mutex::default();
    let bed = bed_with(roots);
    let mut body = std::io::repeat(1);
    let begun = Instant::now();
    let answer = bed.permit(&[host], &noted).send_with(
        Ask {
            method: "PUT",
            body: SendBody::Reader(&mut body, 1 << 30),
            wait,
            until: Instant::now() + Duration::from_secs(12),
            ..get(url)
        },
        Heed {
            early,
            ..Heed::default()
        },
    );
    (answer.map(|a| a.status()), begun.elapsed())
}

#[test]
fn a_refusal_that_came_before_the_body_went_is_heard_over_tls() {
    const NO: &[u8] = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n";
    let wait = Duration::from_secs(5);
    for (tls, roots, scheme) in both_ways().unwrap() {
        let port = refusing(tls.clone(), NO, false).unwrap();
        let url = format!("{scheme}://127.0.0.1:{port}/");
        let (answer, _) = large_put(roots.clone(), &url, wait, Some(Duration::from_secs(5)));
        assert_eq!(answer, Ok(401), "{scheme}");
        // one that drips is waited for no longer than said: the server takes no more, so the send ends with its wait
        let port = refusing(tls, NO, true).unwrap();
        let url = format!("{scheme}://127.0.0.1:{port}/");
        let second = Duration::from_secs(1);
        let (answer, took) = large_put(roots, &url, second, Some(second));
        assert!(answer.is_err(), "{scheme} {answer:?}");
        assert!(took < Duration::from_secs(4), "{scheme} {took:?}");
    }
}

#[test]
fn a_send_the_other_end_stops_taking_ends_with_its_wait() {
    for (tls, roots, scheme) in both_ways().unwrap() {
        let port = server(move |mut stream| {
            if let Some(config) = tls.clone() {
                let Ok(mut connection) = ServerConnection::new(config) else {
                    return;
                };
                while connection.is_handshaking() {
                    if connection.complete_io(&mut stream).is_err() {
                        return;
                    }
                }
            }
            std::thread::sleep(Duration::from_secs(20));
        })
        .unwrap();
        let url = format!("{scheme}://127.0.0.1:{port}/");
        let (answer, took) = large_put(roots, &url, Duration::from_secs(1), None);
        assert_eq!(answer, Err(NetError::TooSlow), "{scheme}");
        assert!(took < Duration::from_secs(4), "{scheme} {took:?}");
    }
}

#[test]
fn an_address_written_in_the_url_is_judged_before_the_proxy_is_asked() {
    let (port, seen) = answering(OK).unwrap();
    let blocked: IpAddr = "93.184.215.14".parse().unwrap();
    for written in [
        "93.184.215.14",
        "[::ffff:5db8:d70e]",
        "[::5db8:d70e]",
        "[64:ff9b::5db8:d70e]",
        "[64:ff9b:1::5db8:d70e]",
        "[::ffff:0:5db8:d70e]",
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(blocked);
        *bed.rules.proxy.locked() = Some(Proxy {
            kind: Kind::Http,
            host: "127.0.0.1".to_owned(),
            port,
            user: String::new(),
            password: String::new().into(),
            bypass: Vec::new(),
        });
        let noted = Mutex::default();
        let host = written;
        let permit = bed.permit(&[host], &noted);
        let url = format!("https://{written}/");
        let refused = permit.send(get(&url)).unwrap_err();
        assert_eq!(refused.why(), "93.184.215.14 is blocked.", "{written}");
        let refused = permit.probe(&url, Duration::from_secs(5)).unwrap_err();
        assert_eq!(refused.why(), "93.184.215.14 is blocked.", "{written}");
    }
    assert!(seen.locked().is_empty(), "the proxy was asked nothing");
}

#[test]
fn the_other_ways_an_ipv4_address_is_carried_are_judged_too() {
    for (written, blocked) in [
        ("::ffff:0.0.0.0", "127.0.0.1"),
        ("::ffff:0:a00:5", "10.0.0.5"),
        ("64:ff9b:1::a00:5", "10.0.0.5"),
        ("64:ff9b:1:2:3:4:a00:5", "10.0.0.5"),
        ("::ffff:0:0:0", "127.0.0.1"),
        ("64:ff9b::", "127.0.0.1"),
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(blocked.parse().unwrap());
        *bed.names.answers.locked() = vec![vec![written.parse().unwrap()]];
        let noted = Mutex::default();
        let permit = bed.permit(&[HOST], &noted);
        let refused = permit.addresses(&format!("https://{HOST}/"));
        assert_eq!(
            refused.unwrap_err().why(),
            format!("{blocked} is blocked."),
            "{written}"
        );
    }
    // local as a whole, and on its way over the internet to what it carries: no plain HTTP there
    let bed = bed();
    *bed.names.answers.locked() = vec![vec!["64:ff9b:1::5db8:d70e".parse().unwrap()]];
    let noted = Mutex::default();
    let refused = bed
        .permit(&[HOST], &noted)
        .send(get(&format!("http://{HOST}/")));
    assert_eq!(
        refused.unwrap_err().why(),
        format!(
            "{HOST} isn't on the local network, so it would be sent unencrypted over the internet: use https://."
        )
    );
}

#[test]
fn a_request_sent_from_an_async_task_is_an_answer_and_no_panic() {
    let (port, _) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let bed = bed();
    let permit = bed.permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let runtime = tokio::runtime::Builder::new_current_thread()
        .build()
        .unwrap();
    let status = runtime.block_on(async { permit.send(get(&url)).map(|a| a.status()) });
    assert_eq!(status, Ok(200));
    assert!(runtime.block_on(async { bed.out.proxy_answers(Duration::from_secs(1)) }));
}

#[test]
fn a_url_that_is_no_address_is_listed_as_python_lists_it() {
    assert!(address::read("https://[fe80::1.]/").is_err());
    for (url, listed) in [
        ("http://h:+443", "h"),
        ("http://h: 8/", "h"),
        ("http://[X]/", ""),
        ("http://[1.2.3.4]/", ""),
        ("http://[v1.a]:8/", "v1.a:8"),
        ("ht\ttp://h\n:8\r1/", "h:81"),
        ("https://h:00443/", "h"),
        ("http:// ", " "),
        ("  http://h/", "h"),
        ("http://[@h/", ""),
        ("http://h]@h/", ""),
        ("http://a\u{2100}b/", ""),
        ("//h:8/", "h:8"),
        ("1x://h/", ""),
        ("x#//h/", ""),
        ("://h/", ""),
        ("ftp://h:80/", "h:80"),
        ("//h:443", "h:443"),
        ("https://[fe80::1.]/", ""),
        ("http://[::1]@h/", ""),
    ] {
        assert_eq!(host_of(url), listed, "{url:?}");
    }
}

#[test]
fn a_wait_past_any_clock_is_no_panic() {
    let (port, _) = answering(OK).unwrap();
    let noted = Mutex::default();
    let host = format!("127.0.0.1:{port}");
    let permit = bed().permit(&[&host], &noted);
    let url = format!("http://{host}/");
    let steps = permit.probe(&url, Duration::MAX).unwrap();
    assert!(steps.iter().all(|step| step.ok), "{steps:?}");
    let answer = permit.send_with(
        Ask {
            wait: Duration::MAX,
            ..get(&url)
        },
        Heed {
            answer: Some(Duration::MAX),
            early: Some(Duration::MAX),
            stop: None,
        },
    );
    assert_eq!(answer.map(|a| a.status()), Ok(200));
    let out = bed().out.with_lookups(1, Duration::MAX);
    let permit = out.permit(Purpose::Notifications, || vec![HOST.to_owned()], |_| Ok(()));
    assert!(permit.addresses(&format!("https://{HOST}/")).is_ok());
}

/// A server that takes a connection, reads what comes first and answers with `slowly`, a byte every 100 ms
fn dripping_first(slowly: &'static [u8]) -> Made<u16> {
    server(move |mut stream| {
        let mut first = [0; 3];
        if stream.read_exact(&mut first).is_err() {
            return;
        }
        for byte in slowly.iter().cycle().take(200) {
            if stream.write_all(std::slice::from_ref(byte)).is_err() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    })
}

/// The start of a record of a TLS handshake that says it is long, and then nothing of substance
const SERVER_HELLO: &[u8] = &[
    0x16, 3, 3, 0x40, 0, 2, 0, 0x3f, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
];

/// The proxy, the URL and what the other end drips for each handshake there is
fn handshakes() -> Made<[(&'static str, Option<Proxy>, String); 3]> {
    let proxy = |kind, port| Proxy {
        kind,
        host: "127.0.0.1".to_owned(),
        port,
        user: String::new(),
        password: String::new().into(),
        bypass: Vec::new(),
    };
    let tls = dripping_first(SERVER_HELLO)?;
    let http = dripping_first(b"HTTP/1.1 200 Connection established\r\nX: a\r\n")?;
    // the method chosen, and then a reply whose address never ends
    let socks = dripping_first(&[5, 0, 5, 0, 0, 3, 255, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])?;
    let far = format!("https://{HOST}/");
    Ok([
        ("TLS", None, format!("https://127.0.0.1:{tls}/")),
        ("HTTP proxy", Some(proxy(Kind::Http, http)), far.clone()),
        ("SOCKS5 proxy", Some(proxy(Kind::Socks5, socks)), far),
    ])
}

#[test]
fn a_handshake_that_drips_ends_with_its_wait_or_a_stop() {
    for (what, proxy, url) in handshakes().unwrap() {
        for stopped in [false, true] {
            let bed = bed();
            *bed.rules.proxy.locked() = proxy.clone();
            let noted = Mutex::default();
            let host = host_of(&url);
            let permit = bed.permit(&[&host], &noted);
            let begun = Instant::now();
            let stop = || begun.elapsed() >= Duration::from_secs(1);
            let wait = Duration::from_secs(if stopped { 30 } else { 1 });
            let answer = permit.send_with(
                Ask {
                    wait,
                    until: Instant::now() + Duration::from_secs(8),
                    ..get(&url)
                },
                Heed {
                    stop: stopped.then_some(&stop as &dyn Fn() -> bool),
                    ..Heed::default()
                },
            );
            let expected = if stopped {
                NetError::BrokeOff
            } else {
                NetError::TooSlow
            };
            let took = begun.elapsed();
            assert_eq!(answer.unwrap_err(), expected, "{what} {stopped}");
            assert!(took < Duration::from_secs(4), "{what} {stopped} {took:?}");
        }
    }
}

#[test]
fn every_layout_of_the_local_translation_prefix_is_judged() {
    let blocked: IpAddr = "93.184.215.14".parse().unwrap();
    for written in [
        // the address after the first 48, 56, 64 and 96 bits
        "64:ff9b:1:5db8:d7:e00::",
        "64:ff9b:1:5d:b8:d70e::",
        "64:ff9b:1:0:5d:b8d7:e00:0",
        "64:ff9b:1::5db8:d70e",
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(blocked);
        *bed.names.answers.locked() = vec![vec![written.parse().unwrap()]];
        let noted = Mutex::default();
        let refused = bed
            .permit(&[HOST], &noted)
            .addresses(&format!("https://{HOST}/"));
        assert_eq!(
            refused.unwrap_err().why(),
            "93.184.215.14 is blocked.",
            "{written}"
        );
    }
}

const SHORT_HEAD: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n";
const SHORT_BODY: &[u8] = &[b'b'; 20];

#[test]
fn a_handshakes_wait_ends_with_the_handshake() {
    let (ca, config) = certified(&[HOST, "127.0.0.1"]).unwrap();
    let roots = Roots {
        extra: vec![ca],
        ..Roots::default()
    };
    let direct = dripping(Some(config.clone()), SHORT_HEAD, SHORT_BODY).unwrap();
    // a proxy that says the way is open and is then the server itself
    let proxy = server(move |mut stream| {
        request(&mut stream);
        // the one asking may be gone
        stream
            .write_all(b"HTTP/1.1 200 ok\r\n\r\n")
            .unwrap_or_default(); // weakened: the client may be gone
        let Ok(connection) = ServerConnection::new(config.clone()) else {
            return;
        };
        let mut tls = StreamOwned::new(connection, stream);
        request(&mut tls);
        tls.write_all(SHORT_HEAD)
            .and_then(|()| tls.flush())
            .unwrap_or_default(); // weakened: the client may be gone
        let sealed = seal(&mut tls.conn, SHORT_BODY);
        drip(&mut tls.sock, &sealed);
    })
    .unwrap();
    let through = Proxy {
        kind: Kind::Http,
        host: "127.0.0.1".to_owned(),
        port: proxy,
        user: String::new(),
        password: String::new().into(),
        bypass: Vec::new(),
    };
    for (proxy, host) in [
        (None, format!("127.0.0.1:{direct}")),
        (Some(through), HOST.to_owned()),
    ] {
        let bed = bed_with(roots.clone());
        *bed.rules.proxy.locked() = proxy;
        let noted = Mutex::default();
        let url = format!("https://{host}/");
        let begun = Instant::now();
        let mut answer = bed
            .permit(&[&host], &noted)
            .send(Ask {
                wait: Duration::from_secs(1),
                ..get(&url)
            })
            .unwrap();
        // each read comes well within the wait, and all of them take longer than it
        assert_eq!(answer.read_all().unwrap(), SHORT_BODY, "{host}");
        assert!(begun.elapsed() > Duration::from_secs(2), "{host}");
    }
}

#[test]
fn a_layout_that_holds_nothing_is_not_this_machine() {
    for written in [
        // an address after 48, 56 and 96 bits of the local translation prefix
        "64:ff9b:1:5db8:d7:e00::",
        "64:ff9b:1:5d:b8:d70e::",
        "64:ff9b:1::5db8:d70e",
    ] {
        let bed = bed();
        bed.rules.addresses.locked().push(ME);
        *bed.names.answers.locked() = vec![vec![written.parse().unwrap()]];
        let noted = Mutex::default();
        let found = bed
            .permit(&[HOST], &noted)
            .addresses(&format!("https://{HOST}/"));
        assert!(found.is_ok(), "{written} {found:?}");
    }
    // one that holds nothing in any layout is still what a block on this machine names
    let bed = bed();
    bed.rules.addresses.locked().push(ME);
    *bed.names.answers.locked() = vec![vec!["64:ff9b:1::".parse().unwrap()]];
    let noted = Mutex::default();
    let refused = bed
        .permit(&[HOST], &noted)
        .addresses(&format!("https://{HOST}/"));
    assert_eq!(refused.unwrap_err().why(), "127.0.0.1 is blocked.");
}
