use tokio::io::{AsyncReadExt, AsyncWriteExt};

use super::*;

const HEAD: &str = "POST /a HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n\r\n";

/// A chunked request's bytes are all passed on while it is being answered; once it has been, the connection's
/// reader ends, whatever more comes
#[test]
fn nothing_is_read_after_a_chunked_requests_answer() {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    runtime.block_on(async {
        let (mut client, server) = tokio::io::duplex(1 << 16);
        let turns = Arc::new(Turns::default());
        let mut watched = Watched::new(server, turns.clone(), &Limits::default());
        client.write_all(HEAD.as_bytes()).await.unwrap();
        client.write_all(b"1\r\nz\r\n").await.unwrap();
        let mut got = vec![0; HEAD.len() + 6];
        watched.read_exact(&mut got).await.unwrap();
        drop(Turn(turns));
        client
            .write_all(b"0\r\n\r\nGET /a HTTP/1.1\r\n")
            .await
            .unwrap();
        assert_eq!(watched.read(&mut got).await.unwrap(), 0);
    });
}

/// The waits for a client begun before something was written start again once it has gone
#[test]
fn no_wait_is_timed_while_something_written_is_unsent() {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .start_paused(true)
        .build()
        .unwrap();
    runtime.block_on(async {
        let (mut client, server) = tokio::io::duplex(1 << 16);
        let turns = Arc::new(Turns::default());
        let mut watched = Watched::new(server, turns.clone(), &Limits::default());
        let head = b"GET /a HTTP/1.1\r\nHost: h\r\n\r\n";
        client.write_all(head).await.unwrap();
        let mut got = [0; 64];
        watched.read_exact(&mut got[..head.len()]).await.unwrap();
        drop(Turn(turns));
        let moment = Duration::from_millis(1);
        let mut read = async |watched: &mut Watched<_>, for_: Duration| {
            tokio::time::timeout(for_, watched.read(&mut got)).await
        };
        assert!(read(&mut watched, moment).await.is_err());
        watched.write_all(b"an answer").await.unwrap();
        assert!(read(&mut watched, Duration::from_secs(100)).await.is_err());
        watched.flush().await.unwrap();
        // from the start, not from before the answer
        assert!(read(&mut watched, moment).await.is_err());
        let after = read(&mut watched, Duration::from_secs(100)).await.unwrap();
        assert_eq!(after.unwrap_err().kind(), io::ErrorKind::TimedOut);
    });
}
