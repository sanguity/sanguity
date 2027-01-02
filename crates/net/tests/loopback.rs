//! The one connection made without a permit reaches this machine's own addresses and no other

use std::io::{ErrorKind, Read, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::time::Duration;

use net::loopback;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

const WAIT: Duration = Duration::from_secs(5);

#[test]
fn a_loopback_address_is_reached() {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(1)
        .enable_all()
        .build()
        .unwrap();
    let guard = runtime.enter();
    let socket = tokio::net::TcpSocket::new_v4().unwrap();
    socket
        .bind(SocketAddr::from((Ipv4Addr::LOCALHOST, 0)))
        .unwrap();
    let listener = socket.listen(1).unwrap();
    let at = listener.local_addr().unwrap();
    let server = runtime.spawn(async move {
        let (mut stream, _) = listener.accept().await?;
        let mut asked = [0; 4];
        stream.read_exact(&mut asked).await?;
        stream.write_all(&asked).await
    });
    drop(guard);

    let mut stream = loopback(at, WAIT).unwrap();
    assert_eq!(stream.read_timeout().unwrap(), Some(WAIT));
    assert_eq!(stream.write_timeout().unwrap(), Some(WAIT));
    stream.write_all(b"well").unwrap();
    let mut answer = Vec::new();
    stream.read_to_end(&mut answer).unwrap();
    assert_eq!(answer, b"well");
    runtime.block_on(server).unwrap().unwrap();
}

// each of these would reach this machine too, so that nothing leaves it should the rule not hold
#[test]
fn any_other_address_is_refused() {
    for ip in [
        IpAddr::V4(Ipv4Addr::UNSPECIFIED),
        IpAddr::V6(Ipv6Addr::UNSPECIFIED),
        IpAddr::V6(Ipv4Addr::LOCALHOST.to_ipv6_mapped()),
    ] {
        let refused = loopback(SocketAddr::new(ip, 9), WAIT).map(|_| ());
        assert_eq!(
            refused.map_err(|error| error.kind()),
            Err(ErrorKind::PermissionDenied),
            "{ip}"
        );
    }
}
