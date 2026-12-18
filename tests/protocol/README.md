# The Life Dashboard Protocol's checker (#1701)

`check_receiver.py` and `payloads.json` are the Life Dashboard Protocol's conformance checker and its test uploads,
copied here unchanged from release 1.3.0, so CI never downloads them. `receiver_harness.py` is ours: it starts
`watch/receiver.py` as the checker asks and prints what it kept. `tests/test_receiver_protocol.py` runs the checker on
every MUST case of status and storage, in the tests job of `.github/workflows/check.yml`.

| File | SHA-256 |
|---|---|
| `check_receiver.py` | `978e33e0678c838d56e6141228ecf9edb96fe8ce6db37e9bb0c5274a01fe095f` |
| `payloads.json` | `260597414a214170ddde4e4b44b23bcf678642f543e7aa8a31e975e6e27edb1c` |

| | |
|---|---|
| Source | [the Life Dashboard Protocol](https://github.com/owen282000/life-dashboard-protocol), tag `1.3.0` (commit `9d8a503b61b2b870609cd5802eb8f4aa367a7198`) |
| Upstream paths | `vectors/check_receiver.py`, `vectors/payloads.json` |
| Fetched | 2026-12-18, once, by hand |
| Licence | MIT, © 2026 Owen Vogelaar: [life-dashboard-protocol-LICENSE.txt](life-dashboard-protocol-LICENSE.txt), the repository's `LICENSE` at the tag, which covers `vectors/` |

Check them: `gh api -H "Accept: application/vnd.github.raw" "repos/owen282000/life-dashboard-protocol/contents/vectors/check_receiver.py?ref=1.3.0" | sha256sum`,
and the same for `vectors/payloads.json`, give the SHA-256 above. The test `Vendored` checks the files here against them.

The test uploads are the protocol's own, written by its `vectors/generate.py` from the apps' documentation: fictional,
not captured from a phone.

## Run it

`python tests/test_receiver_protocol.py`, or by hand from the repository's root:

```sh
python3 -I tests/protocol/check_receiver.py http://127.0.0.1:{port}/ingest --vectors tests/protocol/payloads.json \
  --start "python3 -I tests/protocol/receiver_harness.py --port {port} --db {dir}/db" \
  --state-command "python3 -I tests/protocol/receiver_harness.py --db {dir}/db --dump"
```

The checker starts the receiver fresh for every case, with `LIFE_DASHBOARD_SECRET` set to the case's secret, posts the
case's uploads to `/ingest` (the receiver's one upload path), and then compares what `--dump` prints with the case's
`state`. `--level should` adds the SHOULD cases. It runs with `-I`: it is downloaded code, so no `PYTHONPATH`, no user
site and its own folder not on `sys.path`. It talks to `127.0.0.1` only, and writes only in the temporary folders it
makes.

## A new release

Copy both files from the new tag unchanged, put the tag, its commit and both SHA-256 here, and run the test. The pull
request's diff shows what changed. Nothing downloads them in CI.
