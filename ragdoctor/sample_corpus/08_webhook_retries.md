---
effective: 2026-01-18
owner: Integrations Team
---
# Webhook Delivery and Signature Verification

## Endpoint Registration and TLS Requirements
Workspace administrators can register up to 10 outbound webhook endpoints per environment inside Developer Integrations.
Every webhook destination must expose a valid TLS 1.2 or TLS 1.3 certificate signed by a trusted public certificate authority.
Private network IP addresses, loopback hosts, and unencrypted HTTP targets are rejected at registration time.
Health probes verify endpoint responsiveness before activating live event subscriptions across production workspaces.

## Event Envelope Schema
All webhook deliveries dispatch JSON payloads with a top-level event_id UUID, event_type string, occurred_at ISO-8601 timestamp, and data object.
Consumers should deduplicate deliveries using event_id because at-least-once delivery semantics may emit duplicate packets during network partition recovery.
Schema versions follow semantic major increments configured per subscription channel.

## Retry Schedule
Failed outbound webhook deliveries are retried 6 times over a 24-hour window using exponential backoff intervals.
Endpoints returning HTTP 410 Gone are marked inactive immediately without further retry attempts.
Timeouts occur if a receiving server fails to return a 2xx HTTP status code within 5,000 milliseconds of socket connection.

## HMAC Verification
Every webhook request includes an X-Signature-256 header computed as HMAC-SHA256 over the raw UTF-8 payload body.
Receivers must compare signatures using constant-time equality and reject timestamps older than 300 seconds.
Dual-secret rotation allows administrators to keep both primary and secondary signing keys active for 72 hours during cutovers.

## Dead-Letter Replay
Events exhausted after 6 retries remain inspectable in the webhook dead-letter queue for 14 days for manual replay.
Bulk replay jobs process up to 250 queued events per minute with per-event delivery status telemetry.
