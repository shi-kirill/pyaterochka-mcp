# Security policy

## Supported versions

Only the newest alpha release and the current `main` branch receive security
fixes. This project talks to an undocumented private API, so compatibility and
availability are not guaranteed.

## Reporting a vulnerability

Do not open a public issue containing a live session, HAR, payment URL, order
ID, phone number, address, coordinates, card mask, or screenshots of an
account.

Use a private GitHub Security Advisory after the repository is published. If
that channel is unavailable, contact the maintainer privately and send only a
minimal synthetic reproducer. Revoke the affected X5ID session before sharing
any diagnostic material.

The maintainer should acknowledge a report within seven days. There is no
bug-bounty program and no guarantee of a particular remediation deadline.

## Trust and threat model

- The MCP server is local and supports only `stdio`.
- It may be used only with the user's own account and delivery address.
- Session material is stored locally in an owner-only configuration file.
- Both HTTP and Chrome transports allow only HTTPS URLs on `5ka.ru` or its
  subdomains and refuse redirects.
- Upstream strings are treated as untrusted data, stripped of control and
  invisible formatting characters, bounded, and never accepted as user
  confirmation.
- Cart writes and checkout preview change the live shared upstream cart.
- `confirm_order` can create a real charge. It is disabled by default, has a
  configured total limit, requires a fresh one-time preview token and exact
  total, and is never automatically retried.

## Accepted payment-automation risk

For intentional full automation, the project continues to return the
short-lived `confirmation_token` to the MCP client and can submit a linked
payment method after the user approves the immediately preceding exact total.
This preserves a prompt-injection residual risk: sanitization and tool
instructions reduce it, but do not provide a cryptographic proof that a human
read the preview. This is an explicit project-owner decision, not a claim that
the flow is risk-free.

New-card entry, 3-D Secure, bank anti-fraud checks, SBP approval, and any other
challenge controlled by X5 or the bank remain outside this project.

## Out of scope

Do not test against accounts, cards, addresses, or orders you do not own.
Do not attempt denial of service or publish session material. Legal and
contractual permission to use the private API is the user's responsibility.
