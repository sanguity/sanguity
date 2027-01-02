//! The outbound proxy, HTTP CONNECT and SOCKS5

use std::fmt;
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr};

use pycompat::text::lower;
use zeroize::Zeroizing;

use crate::address;
use crate::words::NetError;

/// How the proxy is spoken to
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Http,
    Socks5,
}

/// The proxy contacts go through
#[derive(Clone)]
pub struct Proxy {
    pub kind: Kind,
    /// Without brackets
    pub host: String,
    pub port: u16,
    /// Empty: no signing in
    pub user: String,
    /// Wiped when dropped
    pub password: Zeroizing<String>,
    /// Names (a leading dot: every name under one), addresses and networks reached without it
    pub bypass: Vec<String>,
}

/// Nothing of it: it holds a password
impl fmt::Debug for Proxy {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Proxy")
    }
}

/// What a name on the local network ends in
const LOCAL_SUFFIXES: [&str; 7] = [
    ".localhost",
    ".local",
    ".lan",
    ".home",
    ".internal",
    ".localdomain",
    ".home.arpa",
];

/// The most of a proxy's answer to CONNECT that is read
const MOST_HEAD: usize = 16384;

fn address_of(text: &str) -> Option<IpAddr> {
    text.split('%').next().and_then(|ip| ip.parse().ok())
}

/// Whether the network written as `net` (an address, with a length or an IPv4 mask) holds `ip`
fn holds(net: &str, ip: IpAddr) -> bool {
    let (start, len) = match net.split_once('/') {
        Some((start, len)) => (start, Some(len)),
        None => (net, None),
    };
    let (bits, all, wanted) = match (start.parse::<IpAddr>(), ip) {
        (Ok(IpAddr::V4(start)), IpAddr::V4(ip)) => {
            (u128::from(u32::from(start) ^ u32::from(ip)), 32, true)
        }
        (Ok(IpAddr::V6(start)), IpAddr::V6(ip)) => (u128::from(start) ^ u128::from(ip), 128, false),
        _ => return false,
    };
    let len = match len {
        None => all,
        Some(len) if !len.is_empty() && len.bytes().all(|b| b.is_ascii_digit()) => {
            match len.parse::<u32>() {
                Ok(len) if len <= all => len,
                _ => return false,
            }
        }
        Some(mask) => {
            let Some(mask) = mask.parse::<Ipv4Addr>().ok().filter(|_| wanted) else {
                return false;
            };
            let mask = u32::from(mask);
            // ones and then zeros, or a host's mask: zeros and then ones
            let Some(mask) = [mask, !mask]
                .into_iter()
                .find(|m| m.leading_ones() + m.trailing_zeros() == 32)
            else {
                return false;
            };
            mask.leading_ones()
        }
    };
    bits.checked_shr(all - len).unwrap_or(0) == 0
}

impl Proxy {
    /// Whether the host `name`, at `ip` where that was checked beforehand, is reached without the proxy
    pub fn bypasses(&self, name: &str, ip: Option<IpAddr>) -> bool {
        let name = lower(name);
        let name = name.trim_matches(['[', ']']).trim_end_matches('.');
        let bypass = || self.bypass.iter().filter(|b| !b.is_empty());
        let direct = |ip: IpAddr| address::local(ip) || bypass().any(|net| holds(net, ip));
        // an address written as the host is answered from the address alone
        match address_of(name) {
            Some(written) => return direct(written),
            None if ip.is_some_and(direct) => return true,
            None => {}
        }
        if name == "localhost"
            || !name.contains('.')
            || LOCAL_SUFFIXES.iter().any(|suffix| name.ends_with(suffix))
        {
            return true;
        }
        bypass().any(|b| {
            name == b
                || b.starts_with('.') && (name.ends_with(b.as_str()) || b.get(1..) == Some(name))
        })
    }

    /// Asks the proxy, over a connection to it, for `host` (a name, which it looks up, or an address) and `port`
    pub(crate) fn open(
        &self,
        stream: &mut (impl Read + Write),
        host: &str,
        port: u16,
    ) -> Result<(), NetError> {
        let odd = |text: &str| text.chars().any(char::is_control);
        if odd(&self.user) || odd(self.password.as_str()) {
            return said(
                "the outbound proxy's username or password holds something that can't be sent",
            );
        }
        match self.kind {
            Kind::Http => self.connect(stream, host, port),
            Kind::Socks5 => self.socks5(stream, host, port),
        }
    }

    fn connect(
        &self,
        stream: &mut (impl Read + Write),
        host: &str,
        port: u16,
    ) -> Result<(), NetError> {
        let target = if host.contains(':') {
            format!("[{host}]:{port}")
        } else {
            format!("{host}:{port}")
        };
        let mut head = Zeroizing::new(format!("CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"));
        if !self.user.is_empty() {
            let both = [&self.user, ":", &self.password];
            let mut signed = Zeroizing::new(String::with_capacity(
                both.iter().map(|part| part.len()).sum(),
            ));
            both.iter().for_each(|part| signed.push_str(part));
            // room made at once, so that no copy is left behind as the text grows
            head.reserve(signed.len() * 2 + 64);
            head.push_str("Proxy-Authorization: Basic ");
            base64(signed.as_bytes(), &mut head);
            head.push_str("\r\n");
        }
        head.push_str("\r\n");
        send(stream, head.as_bytes())?;
        // a byte at a time, so that nothing past the answer is taken
        let mut answer = Vec::new();
        while !answer.ends_with(b"\r\n\r\n") {
            let [byte] = exactly(stream)?;
            answer.push(byte);
            if answer.len() > MOST_HEAD {
                return said("the outbound proxy's answer was too long");
            }
        }
        let first = answer.split(|&b| b == b'\r').next().unwrap_or_default();
        let mut words = first
            .split(u8::is_ascii_whitespace)
            .filter(|word| !word.is_empty());
        let code = words.nth(1).unwrap_or_default();
        match code {
            b"200" => Ok(()),
            b"407" => said("the outbound proxy wants a username and password it wasn't given"),
            _ => {
                let code: String = code
                    .iter()
                    .filter(|b| b.is_ascii_graphic())
                    .take(3)
                    .map(|&b| char::from(b))
                    .collect();
                let code = if code.is_empty() { "no answer" } else { &code };
                said(&format!("the outbound proxy refused it ({code})"))
            }
        }
    }

    fn socks5(
        &self,
        stream: &mut (impl Read + Write),
        host: &str,
        port: u16,
    ) -> Result<(), NetError> {
        const NO_WAY: &str =
            "the outbound proxy (SOCKS5) took none of the ways to sign in Sanguity offers";
        let signs_in = !self.user.is_empty();
        let greeting: &[u8] = if signs_in { &[5, 2, 0, 2] } else { &[5, 1, 0] };
        send(stream, greeting)?;
        match exactly(stream)? {
            [5, 0] => {}
            [5, 2] if !signs_in => {
                return said("the outbound proxy wants a username and password it wasn't given");
            }
            [5, 2] => {
                // the most it can take, so that it never moves
                let mut ask = Zeroizing::new(Vec::with_capacity(513));
                ask.push(1);
                for text in [self.user.as_str(), self.password.as_str()] {
                    let bytes = text.as_bytes();
                    let bytes = bytes.get(..255).unwrap_or(bytes);
                    ask.push(u8::try_from(bytes.len()).unwrap_or(u8::MAX));
                    ask.extend_from_slice(bytes);
                }
                send(stream, &ask)?;
                let [_, refused] = exactly(stream)?;
                if refused != 0 {
                    return said("the outbound proxy refused its username and password");
                }
            }
            _ => return said(NO_WAY),
        }
        let mut ask = vec![5, 1, 0];
        match address_of(host) {
            Some(IpAddr::V4(ip)) => {
                ask.push(1);
                ask.extend_from_slice(&ip.octets());
            }
            Some(IpAddr::V6(ip)) => {
                ask.push(4);
                ask.extend_from_slice(&ip.octets());
            }
            None => {
                // the proxy looks the name up, never this server
                let len = u8::try_from(host.len()).map_err(|_| NetError::NameNotFound)?;
                ask.extend_from_slice(&[3, len]);
                ask.extend_from_slice(host.as_bytes());
            }
        }
        ask.extend_from_slice(&port.to_be_bytes());
        send(stream, &ask)?;
        let [_, reply, _, kind] = exactly(stream)?;
        let len = match kind {
            1 => 4,
            4 => 16,
            3 => {
                let [len] = exactly(stream)?;
                usize::from(len)
            }
            _ => return said("the outbound proxy broke off"),
        };
        // the address it bound, and its port, are of no use here
        for _ in 0..len + 2 {
            exactly::<1>(stream)?;
        }
        said(match reply {
            0 => return Ok(()),
            2 => "the outbound proxy's rules don't allow it",
            3 => "the outbound proxy can't reach that network",
            4 => "the outbound proxy can't reach that host",
            5 => "the host refused the outbound proxy",
            6 => "it took too long to answer the outbound proxy",
            _ => "the outbound proxy refused it",
        })
    }
}

fn said<T>(words: &str) -> Result<T, NetError> {
    Err(NetError::Proxy(words.to_owned()))
}

fn send(stream: &mut impl Write, bytes: &[u8]) -> Result<(), NetError> {
    stream
        .write_all(bytes)
        .and_then(|()| stream.flush())
        .map_err(|error| NetError::of(&error))
}

fn exactly<const N: usize>(stream: &mut impl Read) -> Result<[u8; N], NetError> {
    let mut bytes = [0; N];
    match stream.read_exact(&mut bytes) {
        Ok(()) => Ok(bytes),
        Err(error) if error.kind() == std::io::ErrorKind::UnexpectedEof => {
            said("the outbound proxy broke off")
        }
        Err(error) => Err(NetError::of(&error)),
    }
}

/// `base64.b64encode`, written onto `out`
fn base64(bytes: &[u8], out: &mut String) {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    for chunk in bytes.chunks(3) {
        let mut three = [0; 4];
        for (to, from) in three.iter_mut().skip(1).zip(chunk) {
            *to = *from;
        }
        let bits = u32::from_be_bytes(three);
        for at in 0..4 {
            let six = usize::try_from(bits >> (18 - 6 * at) & 63).unwrap_or_default();
            let letter = LETTERS.get(six).copied().unwrap_or(b'=');
            out.push(if at <= chunk.len() {
                char::from(letter)
            } else {
                '='
            });
        }
    }
}
