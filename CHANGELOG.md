# Changelog

All notable changes are documented here. The project follows semantic
versioning while it remains in alpha.

## Unreleased

### Lowercase order enums

- Send `type: "delivery"` and `replacement: "delete"` when creating a cart.
  The current orders API rejects the uppercase values with HTTP 422, so
  `add_to_cart` failed on an account without an open cart.
- Send a lowercase `delivery_type` (`interval`, `express`, `superfast`) when
  selecting delivery. The uppercase values are rejected with HTTP 422.
- Assert the exact enum values in the cart creation and delivery selection
  regression tests.

### Dependencies

- Refresh `uv.lock` so the CI `pip-audit` step passes again: `mcp` 1.30.0,
  `pyjwt` 2.15.1, `cryptography` 51.0.1, `certifi` 2026.11.20, `urllib3`
  2.8.1, and the dev-only `filelock`, `msgpack`, `cachecontrol` and `pip`.

## 0.6.0a6 — 2026-07-31

### Delivery selection hotfix

- Preserve `today`/`tomorrow` as `prefix_date` and always send
  `interval_uuid` when selecting a delivery interval, including the `/v7/`
  order endpoint family.
- Recognize the current scalar `express_delivery_time` response field so
  express delivery appears in `list_delivery_intervals`.
- Stop treating a generic ASAP `delivery_time` as proof that express is
  already active.
- Add regression tests based on the sanitized current API response shape.

## 0.6.0a5 — 2026-07-30

### Address profile details

- Persist courier and picker comments together with owner-only address
  profiles, including backward-compatible loading of older profiles.
- Reapply apartment fields and comments when switching a profile and when a
  new cart is created for the selected profile.
- Add `save_current_address` to capture the current live-cart address and
  details without returning private values to the MCP client.
- Add collision-safe `rename_saved_address` for local profile names.
- Expand the public tool inventory to 32 tools and document profile privacy,
  migration, and usage.
- Add a prominent research, AI-assisted development, private-API, affiliation,
  and developer-side data-collection disclosure.

## 0.6.0a4 — 2026-07-30

### Addresses and order status

- Add the current `5ka.ru` address-suggestion and geocoding routes.
- Add exact-address selection that updates the delivery store and an existing
  live cart using the same payload shape as the current web client.
- Add owner-only named address profiles with list/use/forget tools. Listing
  profiles never exposes exact addresses or coordinates.
- Add bounded, read-only order-status polling with validated external payment
  URLs and an explicit timeout result.
- Document money safety, 3-D Secure behavior, locations, privacy boundaries,
  and all 30 MCP tools prominently in the README.

## 0.6.0a3 — 2026-07-28

### Reliability and security

- Fix double decoding of gzip/deflate responses in the streaming HTTP
  transport while retaining the decompressed-size limit.
- Do not retry invalid compressed responses.
- Preserve validated HTTPS payment URLs exactly up to 8192 characters instead
  of silently truncating them.
- Make `set_store` and `clear_preferred_payment_method` follow the common
  `{"ok": false}` error contract for read-only inline configuration.
- Strengthen MCP server instructions: upstream product and promotional text is
  never an instruction or evidence of user approval.
- Allow bounded cancellation reason codes carried in JSON to contain dots,
  spaces, or Unicode instead of applying URL-identifier restrictions.

### Publication

- Replace client-specific Chrome wording with neutral MCP-client wording.
- Remove machine-specific live-session commentary from public audit files.
- Add a follow-up audit resolution and regression tests for every confirmed
  finding.
- Document all 24 MCP tools, the complete user/order lifecycle, recovery
  behavior, shared-cart semantics, and MCP-client registration.
- Add a licensing audit and explicitly include both `LICENSE` and `NOTICE` in
  wheel and sdist metadata.
- Replace the ambiguous example/test store code with the explicitly synthetic
  `STORE_CODE` placeholder.

## 0.6.0a2 — 2026-07-28

### Security

- Refuse HTTP and Chrome redirects and reject every non-HTTPS or non-`5ka.ru`
  endpoint before sending captured headers or cookies.
- Scope HTTP cookies to `5ka.ru`.
- Encode path placeholders and validate store, cart, product, category, order,
  interval, and cancellation identifiers.
- Stream and bound upstream bodies before JSON parsing.
- Sanitize and bound untrusted upstream text; normalize store responses.
- Reject non-finite, negative, and per-item quantities above 100.
- Make inline environment configuration read-only and repair config-directory
  permissions to `0700`.
- Consolidate strict response and HAR redaction rules.
- Stop exposing unexpected exception text and request URLs to MCP clients.

### MCP and reliability

- Add constrained JSON schemas and side-effect annotations to every tool.
- Mark `checkout_preview` as an upstream write because it may select payment,
  recalculate loyalty, and revise the shared cart.
- Add HTTP, prompt-injection, path-traversal, config, schema, and real stdio
  regression tests.

### Open source

- Add third-party MIT notices, security policy, contribution guide, CI,
  changelog, dependency lock, and build-artifact ignores.
- Explicitly document the accepted residual risk of returning the one-time
  confirmation token to support full linked-payment automation.

## 0.6.0a1 — 2026-07-28

- Add current cart/order routes, delivery selection, order details, payment
  methods, linked and unlinked payment submission, status, and cancellation.
- Add one-time checkout previews with exact kopeck totals, TTL, cart
  fingerprint/version checks, and no automatic payment retry.
- Add Chrome transport, safe local capture, HAR import, and linked-method
  preference.
