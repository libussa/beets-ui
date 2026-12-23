# Contributing

The [README](README.md#how-it-works) shows how the parts fit together. The
[backend](backend/README.md) and the [worker](worker/README.md) describe their
APIs.

## Develop and test

Use uv, which brings its own Python 3.15, and Node 22.12 or newer. From the repository
root, install and build the frontend.

```bash
npm --prefix web --cache "$HOME/.cache/npm" ci
```

```bash
npm --prefix web --cache "$HOME/.cache/npm" run build
```

Serve the built site and API together. For hot reload, run the Vite dev
server in another terminal. It proxies the API to port 8000.

```bash
BEETS_UI_DEMO=1 uv run --locked uvicorn backend.app:app
```

```bash
npm --prefix web --cache "$HOME/.cache/npm" run dev
```

Run the backend tests with disposable SQLite databases.

```bash
uv run --locked pytest -q
```

Build the worker package and check it offline in the Beets image named in
[its Dockerfile](worker/checks/Dockerfile). The checks include changed sources
and imports killed at each stage. Name parts to run only those, and set `JOBS`
to run fewer at once.

```bash
worker/checks/check.sh
```

Each part prints its folder. The reports of `inbox` make a feed to look at.

```bash
BEETS_UI_FEED=.bench/checks.XXXXXX/config/inbox BEETS_UI_DB=.bench/checks.XXXXXX/ui.sqlite uv run --locked uvicorn backend.app:app
```

With the frontend built, install the Playwright browser if it is missing.

```bash
web/node_modules/.bin/playwright install chromium
```

Run desktop and mobile checks. Playwright starts an isolated demo on port
17925 and shuts it down after the tests.

```bash
uv run --locked npm --prefix web --cache "$HOME/.cache/npm" test
```

## Release

Every push to `main` is checked and published as `edge`. For a release, set the
version of the worker package and commit it. Then push a tag with the same
version, which publishes the image, the package and a GitHub release.

```bash
uv version --project worker --bump minor
```
