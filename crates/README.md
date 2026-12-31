# Sanguity's Rust

One Cargo workspace. No published image holds anything from it yet.

| Crate | What it is |
|---|---|
| [`pycompat`](pycompat/) | What Python does, done the same in Rust: `float_repr` is Python's `repr(float)`. |
| [`vault`](vault/) | Keys, seals and hashes. Its modules are empty so far. |
| [`records`](records/) | Records, so far only where their stored keys will be. |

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

## Rules

- No `unsafe`, and no panic on any input. Clippy refuses `unwrap`, `expect`, `panic!` and indexing everywhere but in
  `#[test]` functions (a plain helper in a test file is held to them too), and string slices, `todo!`,
  `unimplemented!` and `unreachable!` everywhere.
- Every crate has `[lints] workspace = true` and is in `members`. `pycompat/tests/lints.rs` fails when that or the lint
  table, `clippy.toml` or `.cargo/config.toml` is changed, a `path` leaves `crates/`, or a crate turns its tests off.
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
