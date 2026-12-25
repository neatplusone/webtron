# Security policy

Webtron fetches arbitrary URLs you give it, renders pages in a headless browser, and
delivers alerts to webhooks, ntfy servers and your SMTP account. The fetching rules are
the load-bearing part: tracked URLs must be public `http(s)` addresses, loopback,
private LAN, link-local and cloud-metadata targets are refused (including via
redirects, DNS rebinding and anything the page itself loads), and the optional
per-item proxy is checked before use. Reports about any of that — especially a way to
reach an internal address — are especially welcome.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting for this repository
(**Security → Report a vulnerability**), not a public issue.

Include the version, how you run Webtron, steps to reproduce, and what an attacker
gains. A URL or server response that triggers it is ideal.

## What happens next

You will get an acknowledgement as soon as possible and updates while a fix is
prepared. Credit goes in the fix's commit message unless you prefer otherwise. Please keep
the report private until the fix is on `main`.

## Supported versions

There are no versioned releases; only the latest `main` is supported.
