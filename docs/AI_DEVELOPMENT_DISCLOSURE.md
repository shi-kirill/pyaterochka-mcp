# AI-assisted development and research disclosure

## Status

`pyaterochka-mcp` is an independent, unofficial alpha project created for
research and experimentation. It is not a product of X5 Group or the
Pyaterochka retail chain, and neither organization has endorsed, sponsored, or
certified it.

The project uses undocumented private interfaces. Those interfaces may change,
be blocked, or be prohibited by the applicable service terms. The project does
not encourage violating service policies, bypassing technical or regional
restrictions, concealing automation, or accessing an account, address, payment
method, or order that the user does not own. If the applicable rules do not
permit a use case, do not use the project.

## Development provenance

According to the project maintainer:

- the implementation was created primarily through AI-assisted "vibe coding"
  with OpenAI GPT-5.6 in Codex;
- separate security and code-review passes used Anthropic Claude Fable 5 and
  Claude Opus 5;
- a human defined the requirements, selected which changes to accept, ran
  tests and live checks, and made the release decisions.

The repository keeps the resulting technical audit reports and remediation
notes under `docs/`. Mentioning a model does not mean that OpenAI or Anthropic
reviewed, endorsed, sponsored, or certified this project. AI-generated and
AI-reviewed code can still contain defects, security vulnerabilities, unsafe
assumptions, and incomplete legal analysis.

## Data boundary

The project has no maintainer-operated backend, telemetry pipeline, analytics
service, or external user database. The maintainer and contributors do not
receive, centrally collect, retain, sell, license, or otherwise distribute
users' sessions, addresses, carts, orders, or payment data through the
software.

The local MCP must nevertheless process data to perform the user's requests:

- session headers and cookies are stored in an owner-only local configuration;
- delivery coordinates and optional named address profiles are stored locally;
- an optional opaque linked-payment-method identifier may be stored locally;
- requests needed for catalog, cart, delivery, checkout, and order operations
  are sent directly to allowed HTTPS hosts under `5ka.ru`;
- full card details, CVV, SMS codes, and bank challenges remain outside the
  MCP.

Do not publish or share a live `config.json`, HAR file, capture report, browser
profile, cookie, token, exact address, coordinate, order identifier, payment
URL, or screenshot containing account data. Every user must authenticate with
their own account and use only their own delivery and payment details.

## Safety and warranty

Real order submission is disabled by default and requires an immediately
preceding checkout preview, the exact confirmed total, a short-lived one-time
token, an unchanged live cart, and a configured maximum total. These controls
reduce risk but cannot eliminate upstream changes, bank challenges, account
restrictions, prompt injection, user error, or defects in private interfaces.

The software is provided under the MIT License without warranty. This
disclosure is technical project documentation, not legal advice.
