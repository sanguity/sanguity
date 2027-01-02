//! A policy, a resolver and servers on this machine's own address, for the way out's tests

use std::io::{self, Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use net::{Ask, Gateway, Permit, Policy, Proxy, Purpose, Resolve, Roots, SendBody};
use tokio::net::TcpSocket;
use tokio::runtime::Builder;

pub type Made<T> = Result<T, Box<dyn std::error::Error>>;

pub trait Locked<T> {
    fn locked(&self) -> MutexGuard<'_, T>;
}

impl<T> Locked<T> for Mutex<T> {
    fn locked(&self) -> MutexGuard<'_, T> {
        self.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

pub const HOST: &str = "records.example.org";

/// What the settings say, as a test sets it
#[derive(Default)]
pub struct Rules {
    pub hosts: Mutex<Vec<String>>,
    pub addresses: Mutex<Vec<IpAddr>>,
    pub proxy: Mutex<Option<Proxy>>,
    /// Every address asked about
    pub judged: Mutex<Vec<IpAddr>>,
}

impl Policy for Rules {
    fn refuse(&self, p: Purpose, host: &str) -> Option<String> {
        let blocked = self.hosts.locked().iter().any(|h| h == host);
        blocked.then(|| format!("{}: {host} is blocked.", p.words()))
    }

    fn refuse_address(&self, ip: IpAddr) -> Option<String> {
        self.judged.locked().push(ip);
        let blocked = self.addresses.locked().contains(&ip);
        blocked.then(|| format!("{ip} is blocked."))
    }

    fn proxy(&self) -> Option<Proxy> {
        self.proxy.locked().clone()
    }
}

/// A resolver that gives what it was told to, and says what it was asked
#[derive(Default)]
pub struct Names {
    /// One answer for each lookup in turn; the last one for every lookup after
    pub answers: Mutex<Vec<Vec<IpAddr>>>,
    pub asked: Mutex<Vec<String>>,
}

impl Resolve for Names {
    fn resolve(&self, name: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
        self.asked.locked().push(name.to_owned());
        let mut answers = self.answers.locked();
        let ips = if answers.len() > 1 {
            answers.remove(0)
        } else {
            answers.first().cloned().unwrap_or_default()
        };
        if ips.is_empty() {
            return Err(io::ErrorKind::NotFound.into());
        }
        Ok(ips
            .into_iter()
            .map(|ip| SocketAddr::new(ip, port))
            .collect())
    }
}

/// A gateway with a test's rules and names: every name is this machine unless a test says otherwise
pub struct Bed {
    pub rules: Arc<Rules>,
    pub names: Arc<Names>,
    pub out: Gateway,
}

pub const ME: IpAddr = IpAddr::V4(Ipv4Addr::LOCALHOST);

pub fn bed() -> Bed {
    bed_with(Roots::default())
}

pub fn bed_with(roots: Roots) -> Bed {
    let rules = Arc::new(Rules::default());
    let names = Arc::new(Names::default());
    *names.answers.locked() = vec![vec![ME]];
    let out = Gateway::new(rules.clone(), roots, false).with_resolver(names.clone());
    Bed { rules, names, out }
}

impl Bed {
    /// A permit for `hosts` whose notes go into `noted`
    pub fn permit<'a>(&self, hosts: &[&str], noted: &'a Mutex<Vec<String>>) -> Permit<'a> {
        let hosts: Vec<String> = hosts.iter().map(|&h| h.to_owned()).collect();
        self.out.permit(
            Purpose::Notifications,
            move || hosts.clone(),
            |host| {
                noted.locked().push(host.to_owned());
                Ok(())
            },
        )
    }
}

/// A plain request with long waits, allowed on this network
pub fn get<'a>(url: &'a str) -> Ask<'a> {
    Ask {
        method: "GET",
        url,
        headers: &[],
        body: SendBody::Nothing,
        only: None,
        wait: Duration::from_secs(30),
        until: Instant::now() + Duration::from_secs(60),
        most: 1 << 20,
        local_http: true,
    }
}

pub fn listen() -> Made<(TcpListener, u16)> {
    let runtime = Builder::new_current_thread().enable_all().build()?;
    let _guard = runtime.enter();
    let socket = TcpSocket::new_v4()?;
    socket.bind(SocketAddr::new(ME, 0))?;
    let listener = socket.listen(64)?.into_std()?;
    listener.set_nonblocking(false)?;
    let port = listener.local_addr()?.port();
    Ok((listener, port))
}

/// A server that does `each` with every connection
pub fn server(each: impl Fn(TcpStream) + Send + Sync + 'static) -> Made<u16> {
    let (listener, port) = listen()?;
    let each = Arc::new(each);
    thread::spawn(move || {
        for stream in listener.incoming().map_while(Result::ok) {
            let each = each.clone();
            thread::spawn(move || each(stream));
        }
    });
    Ok(port)
}

/// A request's head and, by its length, its body
pub fn request(stream: &mut impl Read) -> Vec<u8> {
    let mut all = Vec::new();
    let mut byte = [0];
    while !all.ends_with(b"\r\n\r\n") && stream.read(&mut byte).is_ok_and(|n| n == 1) {
        all.extend(byte);
    }
    let head = String::from_utf8_lossy(&all).to_ascii_lowercase();
    let length = head
        .lines()
        .find_map(|line| line.strip_prefix("content-length: "))
        .and_then(|n| n.trim_ascii().parse().ok())
        .unwrap_or(0);
    let mut body = vec![0; length];
    if stream.read_exact(&mut body).is_ok() {
        all.extend(body);
    }
    all
}

/// What a server was sent, one entry a connection
pub type Seen = Arc<Mutex<Vec<Vec<u8>>>>;

/// A server that answers every request with the same bytes and closes
pub fn answering(answer: impl Into<Vec<u8>>) -> Made<(u16, Seen)> {
    let seen = Seen::default();
    let (kept, answer) = (seen.clone(), answer.into());
    let port = server(move |mut stream| {
        let asked = request(&mut stream);
        kept.locked().push(asked);
        // the one asking may stop before all of it is written
        stream.write_all(&answer).unwrap_or_default();
    })?;
    Ok((port, seen))
}

pub const OK: &[u8] = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok";
