# Contributing to Argus

Thanks for helping. Bug reports, fixes, new tools, new connections, docs and translations are all welcome.

## Set up

```bash
git clone https://github.com/masterbase-creator/argus.git
cd argus
./install.sh                     # virtual environment, pinned dependencies, config, sandbox image
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                 # everything should pass (Docker-only tests skip without Docker)
.venv/bin/argus doctor           # security self-check
```

Use a separate data folder while developing so your own data stays untouched:

```bash
export ARGUS_DATA_DIR=~/.argus-dev ARGUS_CONFIG=~/.argus-dev/config.yaml
.venv/bin/argus-web
```

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first. It maps every module and the request flow.

## Making a change

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Keep changes focused: one topic per pull request.
3. Add or update tests. Security-relevant changes need a test that fails without the change.
4. Run `pytest` and `argus doctor`.
5. Update docs (README, ARCHITECTURE, SECURITY) and add a line to `CHANGELOG.md` under *Unreleased*.

## Rules that keep Argus safe

- Every new tool needs a risk class in `security.TOOL_RISK`. Anything that sends data out is `egress`.
- Outward-facing actions (messages, posts, PRs, payments) go through Approvals.
- Treat everything read from outside (web pages, emails, files, API responses) as untrusted.
- Model-written code runs only in the sandbox.
- Tokens and keys stay in the encrypted store and are never passed to a model.
- No telemetry and no requests the user didn't ask for.

## Code style

- Python 3.12+, type hints on public functions, a docstring on every module and public function.
- Plain JavaScript in the web app, no build step; render model output only through the sanitiser.
- Keep the user-facing text short and clear.
- When you change `favicon.svg`, bump the `?v=` on its links in `index.html`, `login.html` and `app.js`.

## Building the desktop app

```bash
.venv/bin/pip install "pyinstaller==6.22.*"
.venv/bin/python packaging/build.py            # builds the download for this computer, in dist/
python3 packaging/smoke.py dist/Argus.app/Contents/MacOS/Argus   # macOS; Windows: dist/Argus/Argus.exe
```

Windows also needs [Inno Setup](https://jrsoftware.org/isinfo.php) (`iscc`), Linux needs `appimagetool`. You don't
have to build all four: pushing a `vX.Y.Z` tag runs `.github/workflows/release.yml`, which builds, tests and publishes
every download. If you add a dependency that loads data files at runtime (templates, models, fonts), add it to the
`collect_data_files` list in `packaging/argus.spec` and to `packaging/smoke.py`.

## Commits and versions

- Commit messages: a short summary line (imperative, under 72 characters), a blank line, then what changed and why.
- Versions follow [Semantic Versioning](https://semver.org). Releases are tagged `vX.Y.Z` and listed in
  `CHANGELOG.md`.

## Security issues

Please don't open a public issue. Report privately through GitHub's **Security → Report a vulnerability**. See
[SECURITY.md](SECURITY.md).

## Licence

By contributing you agree that your work is licensed under the [AGPL-3.0](LICENSE).
