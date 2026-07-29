# Contributing

Contributions are welcome, especially synthetic contract fixtures, safety
tests, and compatibility fixes for API versions observed on the contributor's
own account.

## Development setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev,capture]'
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/pip-audit
```

The committed `uv.lock` is the reproducible dependency resolution used by CI:

```bash
uv sync --locked --all-extras
uv run pytest -q
```

## Pull requests

- Keep stdout clean in the MCP process; stdio is the JSON-RPC transport.
- Add a regression test for every bug fix.
- Preserve one-shot semantics for all POST/PUT/PATCH/DELETE requests. A
  non-idempotent request must never be blindly retried.
- Do not weaken the preview token, total, fingerprint, version, TTL, or
  `max_total` checks around `confirm_order`.
- Add new routes to the explicit endpoint table, validate every path
  identifier, and keep all destinations within HTTPS `5ka.ru`.
- Normalize, bound, and sanitize every upstream string before returning it to
  an MCP client.
- Document any tool that mutates the shared cart and provide accurate MCP tool
  annotations.

## Test data and secrets

Never commit a real HAR, configuration file, cookie, authorization header,
payment URL, order ID, phone number, address, coordinates, or screenshot with
personal data. Fixtures must be synthetic and obviously non-live.

Before opening a pull request:

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/pip-audit
python -m build
```

Review the built wheel and sdist contents. If a live session was accidentally
copied anywhere outside the owner-only config directory, revoke it before
continuing.
