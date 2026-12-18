---
effective: 2026-01-05
owner: Developer Platform
---
# Public API Rate Limits and Throttling

## Authentication Headers and Token Scopes
Every API request requires an Authorization Bearer token generated inside Workspace Settings under Developer Keys.
Tokens inherit read or write scopes and support zero-downtime key rotation with a 24-hour dual-key overlap window.
Audit logs record the token prefix and source IP hash for every administrative mutation.

## Standard Tier Quotas
REST API tokens on the Standard plan are limited to 120 requests per minute per workspace.
When the threshold is exceeded, the gateway returns HTTP 429 with a Retry-After header in seconds.
Enterprise dedicated clusters raise this baseline ceiling to 2,400 requests per minute with regional edge routing.

## Pagination and Cursor Stability
Collection endpoints return at most 100 records per page using opaque keyset cursors rather than offset numbers.
Cursors remain valid for 15 minutes during sequential export runs so concurrent inserts do not duplicate items.

## Burst Allowance
Short burst traffic up to 30 requests in 5 seconds is buffered through the edge token bucket without dropping events.
Batch ingestion endpoints use a separate concurrency pool limited to 4 parallel uploads per API key.

## Exponential Backoff Guidance
Clients should apply jittered exponential backoff starting at 500 milliseconds and capped at 32 seconds before alerting on-call operators.
Idempotency-Key UUID headers prevent duplicate writes when retrying transient 502, 503, or 429 responses.
