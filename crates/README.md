# Sanguity's Rust

One Cargo workspace. No published image holds anything from it yet.

| Crate | What it is |
|---|---|
| [`pycompat`](pycompat/) | What Python does, done the same in Rust: `float_repr` (`repr(float)`), `date`, `json`, `number`, `re`, `text` and `unicode`. |
| [`store`](store/) | The data folder, so far what it is built on: errors in `error` and a connection's settings in `open`. Its SQLite is bundled; `records` reads a profile's rows through it, and takes SQLite itself only in its tests. |
| [`vault`](vault/) | Keys, seals and hashes: `base`, `error`, `key`, `keyfile`, `lookup`, `offsite`, `password`, `phone`, `seal`, `second` and `stream`. |
| [`records`](records/) | Records, so far their stored keys, in `keys`: `marks`, `medication`, `names`, `prints`, `source` and `timed`. |
| [`actions`](actions/) | Everything that changes a record, so far the one way to the write lock, in `gate`, and the signatures of the rest. |

## Working on it

The toolchain is the one `rust-toolchain.toml` names, which rustup installs by itself. Run cargo from this folder, so
that the toolchain and `.cargo/config.toml` apply:

```sh
cargo test --locked --workspace
cargo fmt --check
cargo clippy --locked --workspace --all-targets --all-features -- -D warnings
cargo deny check                # needs cargo-deny
```

From the repository's root, `python3 tools/run_tests.py crates/<crate>/tests/<name>.rs` runs one test file.

## Fuzzing

[`fuzz`](fuzz/) has a target for the main readers of text or sealed bytes from outside: `csv`, `date_parse`, `envelope`,
`json_read`, `key_file`, `open_small`, `open_stream`, `password_text`, `phone_keys` and `regex_text`, and for damaged
input to the data store: `archive`, `manifest`, `under_way` (a restore's note) and `row_bodies`. It is a workspace
of its own, so nothing shipped holds libFuzzer (whose licence has NCSA beside MIT or Apache-2.0).
`.github/workflows/fuzz.yml` runs each for 10 minutes weekly and by hand, on the nightly compiler it names; everything
else stays on the stable one. A failure prints the target, the kind of failure and the seed alone.

The seed is where a run starts, not a replay of it: two runs with one seed part ways. To find a failure again, empty
`fuzz/corpus/TARGET`, then from this folder, with cargo-fuzz and that nightly, run for longer than the workflow does,
and again with other seeds:

```sh
cargo +nightly-2026-12-15 fuzz run TARGET -- -seed=SEED -max_len=4096 -dict="$PWD/fuzz/words.dict" -timeout=60 \
    -rss_limit_mb=2048 -malloc_limit_mb=65   # envelope: -len_control=0 too; csv: -max_len=40000
```

What a target does is a function in `fuzz/src/lib.rs`, which `vault/tests/fuzz_targets.rs` also runs over generated
input in the ordinary tests; `csv`'s is in `fuzz/src/csv_import.rs`, run by `records/tests/fuzz_csv.rs`, and the store's are in
`fuzz/src/store.rs`, run by `store/tests/fuzz_store.rs`. Each find becomes an ordinary test in its crate.

## Rules

- No `unsafe`, and no panic on any input. Clippy refuses `unwrap`, `expect`, `panic!` and indexing everywhere but in
  `#[test]` functions (a plain helper in a test file is held to them too), and string slices, `todo!`,
  `unimplemented!` and `unreachable!` everywhere.
- Every crate has `[lints] workspace = true` and is in `members`. `pycompat/tests/lints.rs` fails when that or the lint
  table, `clippy.toml` or `.cargo/config.toml` is changed, a `path` leaves `crates/`, a crate turns its tests off, or
  an `allow` or `expect` attribute isn't named in it.
- Tests are in `<crate>/tests/`, never in `src/`.
- Dependencies are from crates.io, under the licences `deny.toml` lists. Each version is named once, in
  `Cargo.toml`'s `[workspace.dependencies]`.
- `clippy.toml` refuses Rust's `trim`, `split_whitespace`, `to_lowercase`, `is_whitespace` and their like, which
  differ from Python's; each refusal names what to use instead.

## Held to the Python

A crate that must do what the Python does is tested against a table Python writes:
`python3 tools/pycompat_data.py TABLE`, run from the repository's root, makes
`<crate>/tests/data/TABLE.tsv`, and the crate's test reads every line. Never edit a table by hand. A new one is a
module `tools/pycompat_tables/TABLE.py`, the file it writes, a Python test `tests/test_table_TABLE.py` and a Rust
test.
