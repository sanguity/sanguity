#![no_main]
//! See `../src/store.rs`

#[path = "../src/store.rs"]
mod store;

libfuzzer_sys::fuzz_target!(|data: &[u8]| {
    store::row_bodies(data);
});
