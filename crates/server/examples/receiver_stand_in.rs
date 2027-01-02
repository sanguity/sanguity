//! The phone receiver's door on a loopback port, with a stand-in that only remembers what it was handed: what
//! `tests/protocol/check_receiver.py` is run against, on status alone.
//!
//! ```sh
//! cargo build -p server --example receiver_stand_in
//! python3 -I tests/protocol/check_receiver.py http://127.0.0.1:{port}/ingest --vectors tests/protocol/payloads.json \
//!   --level may --clock-header X-Clock --start "exec <the built example> {port} {dir}"
//! ```
//!
//! The checker gives the secret in `LIFE_DASHBOARD_SECRET`

#[cfg(not(target_os = "linux"))]
fn main() {}

#[cfg(target_os = "linux")]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    linux::run()
}

#[cfg(target_os = "linux")]
mod linux {
    use std::collections::HashSet;
    use std::error::Error;
    use std::fs;
    use std::path::PathBuf;
    use std::sync::{Arc, Mutex, PoisonError};
    use std::time::Instant;

    use pycompat::json::{Style, Value, write};
    use server::http::listen::{Places as Listeners, Pool, listen, signalled};
    use server::receiver::{Keeps, Kept, KeyFiles, Parts, Places, Sent, Shared, Waiting, limits};
    use store::files::Folder;
    use store::watchdb::tables::Slot;
    use vault::key::Keyring;

    /// A made-up key, for a folder that is thrown away
    const KEY: &[u8] = b"bWFkZS11cC1rZXktb2YtdGhpcnR5LXR3by1ieXRlcyE=\n";

    #[derive(Default)]
    struct Remembered(Mutex<HashSet<(String, Vec<u8>)>>);

    struct Settled;

    impl Waiting for Settled {
        fn fold_in(self: Box<Self>) {}
        fn take_back(self: Box<Self>) {}
    }

    impl Keeps for Remembered {
        fn keep(&self, slot: &Slot, body: &[u8], _sent: Sent) -> Kept {
            let mut had = self.0.lock().unwrap_or_else(PoisonError::into_inner);
            match had.insert((slot.0.clone(), body.to_vec())) {
                true => Kept::New(Box::new(Settled)),
                false => Kept::Had,
            }
        }
    }

    pub fn run() -> Result<(), Box<dyn Error>> {
        let mut arguments = std::env::args().skip(1);
        let (Some(port), Some(folder)) = (arguments.next(), arguments.next()) else {
            return Err("two arguments: the port and a folder that is empty".into());
        };
        let folder = PathBuf::from(folder);
        fs::create_dir_all(folder.join("keys"))?;
        let ring = Arc::new(Keyring::parse(KEY)?);
        let secret = Value::Str(std::env::var("LIFE_DASHBOARD_SECRET")?);
        let style = Style {
            ascii: true,
            sort_keys: false,
            compact: true,
        };
        // one profile with cycle tracking on, as the checker's cases take it
        let document = format!(
            r#"{{"legacy":false,"profiles":[{{"slot":"1","secret":{}}}],"cycle":["1"]}}"#,
            write(&secret, style)
        );
        let secrets = folder.join("keys/receiver-secrets.json");
        vault::stream::write_file(&secrets, &ring, document.as_bytes())?;
        let began = Instant::now();
        let shared = Shared::new(Parts {
            folder: Folder::new(&folder),
            files: KeyFiles {
                secrets: None,
                shared: folder.join("keys/no-shared-secret"),
            },
            ring,
            keeps: Arc::new(Remembered::default()),
            places: Places::default(),
            now: Box::new(move || began.elapsed().as_secs_f64()),
            free: Box::new(|| Ok(u64::MAX / 2)),
            say: Box::new(|line| println!("{line}")),
        });
        let listeners = Listeners {
            receiver: Some(format!("127.0.0.1:{port}").parse()?),
            ..Listeners::default()
        };
        let runtime = tokio::runtime::Builder::new_multi_thread()
            .enable_all()
            .build()?;
        runtime.block_on(async {
            let limits = limits();
            let pool = Pool::new(&limits);
            let running = listen(listeners, Arc::new(shared), limits, &pool, signalled()?)?;
            running.done().await;
            Ok(())
        })
    }
}
