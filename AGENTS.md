# Agent instructions: Sanguity

Sanguity is a self-hosted app that holds a household's medical records. Anything an agent writes here can end up near
health data, so the rules below are firm.

## Process

- Work follows [Superpowers](https://github.com/obra/superpowers) for the process (brainstorm, plan, test first,
  review) and [proofmark](https://github.com/breisen/proofmark)'s gates at "verification before completion" and
  "finishing a development branch". This project's proofmark settings, including the test commands and the rule list,
  are in [`.proofmark.toml`](.proofmark.toml); the `project_config` tool prints them resolved.
- The rules a change is reviewed against are in [CONTRIBUTING.md](CONTRIBUTING.md) (and the extra ones listed under
  `[rules]` in `.proofmark.toml`). Read its "Branches" section before opening a pull request.
- Every pull request targets `dev`. `main` takes only a release or a `hotfix/...` branch.
- Each test file runs on its own as a script (`python3 tests/test_x.py`); `python -m unittest` over several files
  does not work here.
- Dependencies change only through `requirements*.in` and `uv pip compile`, never by editing a lock file.

## Never

- Use real records, names or dates in fixtures, tests, screenshots, issues, pull requests or commit messages. Demo
  data is fictional (`demo/generate.py`).
- Add medical advice to the app or its docs.
- Send anything to an outside service except through `server/net.py`, and only when the user opted in.

## After a completed task

Record what got in your way in the suggestion box with proofmark's post-mortem skill, or `none` if nothing did.
