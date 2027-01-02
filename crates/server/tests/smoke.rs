//! What the server is built on works together: TLS between a client and a server of ours, the signatures a sign-in
//! takes, a page answered. And the program knows its words.

use std::error::Error;
use std::net::SocketAddr;
use std::process::Command;
use std::sync::Arc;

use aws_lc_rs::signature::{self, RsaPublicKeyComponents, UnparsedPublicKey};
use bytes::Bytes;
use http_body_util::{BodyExt, Empty, Full};
use hyper::service::service_fn;
use hyper_util::rt::TokioIo;
use rustls::pki_types::{PrivateKeyDer, PrivatePkcs8KeyDer, ServerName};
use rustls::{ClientConfig, RootCertStore, ServerConfig};
use server::{Word, word};
use tokio_rustls::{TlsAcceptor, TlsConnector};

const PAGE: &str = "a page";

/// One page asked for over TLS: the server's and the client's ends, on this machine
async fn asked() -> Result<(u16, Bytes), Box<dyn Error + Send + Sync>> {
    let made = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()])?;
    let crypto = Arc::new(rustls::crypto::aws_lc_rs::default_provider());
    let key = PrivateKeyDer::from(PrivatePkcs8KeyDer::from(made.signing_key.serialize_der()));
    let serving = ServerConfig::builder_with_provider(crypto.clone())
        .with_safe_default_protocol_versions()?
        .with_no_client_auth()
        .with_single_cert(vec![made.cert.der().clone()], key)?;
    let mut roots = RootCertStore::empty();
    roots.add(made.cert.der().clone())?;
    let trusting = ClientConfig::builder_with_provider(crypto)
        .with_safe_default_protocol_versions()?
        .with_root_certificates(roots)
        .with_no_client_auth();

    let socket = tokio::net::TcpSocket::new_v4()?;
    socket.bind(SocketAddr::from(([127, 0, 0, 1], 0)))?;
    let listener = socket.listen(1)?;
    let at = listener.local_addr()?;
    let server = tokio::spawn(async move {
        let (stream, _) = listener.accept().await?;
        let stream = TlsAcceptor::from(Arc::new(serving)).accept(stream).await?;
        let page = service_fn(|_| async {
            Ok::<_, hyper::Error>(http::Response::new(Full::new(Bytes::from(PAGE))))
        });
        hyper::server::conn::http1::Builder::new()
            .serve_connection(TokioIo::new(stream), page)
            .await?;
        Ok::<_, Box<dyn Error + Send + Sync>>(())
    });

    let stream = tokio::net::TcpSocket::new_v4()?.connect(at).await?;
    let stream = TlsConnector::from(Arc::new(trusting))
        .connect(ServerName::try_from("localhost")?, stream)
        .await?;
    let (mut send, connection) =
        hyper::client::conn::http1::handshake(TokioIo::new(stream)).await?;
    let connection = tokio::spawn(connection);
    let request = http::Request::get("/")
        .header("host", "localhost")
        .header("connection", "close")
        .body(Empty::<Bytes>::new())?;
    let answer = send.send_request(request).await?;
    let status = answer.status().as_u16();
    let body = answer.into_body().collect().await?.to_bytes();
    drop(send);
    connection.await??;
    server.await??;
    Ok((status, body))
}

#[test]
fn a_page_is_answered_over_tls() {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let (status, body) = runtime.block_on(asked()).unwrap();
    assert_eq!((status, &body[..]), (200, PAGE.as_bytes()));
}

fn bytes(hex: &str) -> Vec<u8> {
    hex.as_bytes()
        .chunks(2)
        .filter_map(|pair| std::str::from_utf8(pair).ok())
        .filter_map(|pair| u8::from_str_radix(pair, 16).ok())
        .collect()
}

// Signatures of "a made-up message" by keys made for this test alone
const MESSAGE: &[u8] = b"a made-up message";

#[test]
fn rs256_is_verified() {
    let key = RsaPublicKeyComponents {
        n: bytes(RSA_N),
        e: vec![1, 0, 1],
    };
    let signed = bytes(RSA_SIGNATURE);
    let as_signed = &signature::RSA_PKCS1_2048_8192_SHA256;
    assert!(key.verify(as_signed, MESSAGE, &signed).is_ok());
    assert!(key.verify(as_signed, b"another", &signed).is_err());
}

#[test]
fn es256_and_eddsa_are_verified() {
    for (algorithm, key, signed) in [
        (
            &signature::ECDSA_P256_SHA256_ASN1 as &'static dyn signature::VerificationAlgorithm,
            EC_POINT,
            EC_SIGNATURE,
        ),
        (&signature::ED25519, ED_KEY, ED_SIGNATURE),
    ] {
        let key = UnparsedPublicKey::new(algorithm, bytes(key));
        assert!(key.verify(MESSAGE, &bytes(signed)).is_ok());
        assert!(key.verify(b"another", &bytes(signed)).is_err());
    }
}

#[test]
fn each_word_is_known() {
    let words = [
        ("serve", Word::Serve),
        ("manage", Word::Manage),
        ("receiver", Word::Receiver),
        ("setup", Word::Setup),
        ("read", Word::Read),
        ("limit", Word::Limit),
        ("healthz", Word::Healthz),
    ];
    for (typed, means) in words {
        assert_eq!(word(typed), Some(means), "{typed}");
    }
    for typed in ["", "Serve", "serve ", "help"] {
        assert_eq!(word(typed), None, "{typed:?}");
    }
}

/// The program as a command. In an emulator (the 32-bit ARM tests, `check.yml`) it is started by the program that started
/// this test: the machine itself can't run it
fn program() -> Command {
    let emulator = std::env::var_os("CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_RUNNER");
    match emulator.filter(|_| cfg!(target_arch = "arm")) {
        Some(emulator) => {
            let mut command = Command::new(emulator);
            command.arg(env!("CARGO_BIN_EXE_sanguity"));
            command
        }
        None => Command::new(env!("CARGO_BIN_EXE_sanguity")),
    }
}

#[test]
fn a_word_that_is_none_says_how_the_program_is_used() {
    for arguments in [&[][..], &["nothing"]] {
        let run = program().args(arguments).output().unwrap();
        assert_eq!(run.status.code(), Some(2));
        let said = String::from_utf8_lossy(&run.stderr);
        assert!(said.starts_with("usage: sanguity "), "{said:?}");
    }
}

const RSA_N: &str = "add5fdcd677b8b29fe2c5b2dbec54aed0c88efa9768e37e8efd69d59e2034c51a632ee61d92ee1a131f9fd9570ae5493df83e3747798f4e00d37149105dc64eccc997e8d2c00520c2cea4c9d3e6e5ef622d18240788bc182c0d39f8aa5dd7a4f7915c4b261bcea93d2db44070e992e58a5a2237a2a600860bcfcd6b56d431a2f3c9d7cc37d55d6677991468b4f20ef4f6c14000a261f6e9a8a88395053a7b15a30386125e1f5ec3b904399edaa68403a3feb237226119effdb9d3ce019134867a38c8e38003a4dcaef7dd02d5b96bc3b251fdf9fb05ca2b97b96f047f6cec2d68238a3c264b5a997e1c7f33463b71483ae7d9f929f6905aef018767f5411599b";
const RSA_SIGNATURE: &str = "7c4755ed7e1318b54332d3739af192b229d4d36d7e4dd4d52f677b5ed9aed1250df49358ad0b77d6a256e489217f5011275606ce7efde4e664c6ab309be1cb16de3d8aab36243c8ba15d527a47e9c747a7d8cb289c8a8dc0427281c3aa355526b65917f60668eb4ce9d2b48dad990ccbec930177cf08d84f5b32a5fec44adecf8794ca155401ad62a2fd1dbe7954cb23e710b27f7b7bce014961cc6902649e346e4d5d08339a848b2b44d64bf7ff5559db8bb0ad3527dadead704bc22ed519187bf4a74ccf4679d5c26f540e7dd2d33d62ac1624010742ea44090db1ef8967c450bd73a760c07e673f96dc6c15a362cb4d2b1271e6f06f9fc2f4654ee13d8598";
const EC_POINT: &str = "043c518b98309f753aa071237786baf3e5f7d537a5408b6e68e908ed9390b41fd9d2aa806b7899c705dba00a399610d46fc86aa674785181d338051bb10b15f345";
const EC_SIGNATURE: &str = "304402206e05fc9de80a8113e5c6a9bccfdbc6458be14ccfe51046abcbcdbe474531c594022073a1c29ebbb57cd28dd2815aaf642b733626227b6b4f9b315c74e984990c6284";
const ED_KEY: &str = "7904a512769b8493771b3d4e278e0abe4ad9bdbc643a2a6baacbc6328bac532e";
const ED_SIGNATURE: &str = "63b53b9932aee95279cdb50142524fd8c3df98773d3c2b6adcbef24baedd4c648974fe1dd93506117a46bc8bc5c149affa686e3d0b8bcdf0677ba60bf622300d";
