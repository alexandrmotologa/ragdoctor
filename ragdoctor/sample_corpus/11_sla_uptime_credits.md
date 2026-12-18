---
effective: 2026-01-02
owner: Site Reliability
---
# Production SLA Uptime and Service Credits

## Synthetic Probe Methodology
External uptime probes execute every 60 seconds from three independent European and North American availability zones.
A minute counts as degraded only when all regional probes fail simultaneously with 5xx status codes or TCP timeouts.
Customer-caused client throttling or expired workspace API tokens do not count toward platform downtime minutes.

## Incident Communication Channels
Degraded service events trigger status page updates within 15 minutes of automated alert correlation.
Post-incident root-cause summaries are published to affected enterprise administrators within 5 business days of resolution.

## Availability Target
The production API and web dashboard guarantee 99.95% monthly uptime measured across external synthetic probes.
Scheduled maintenance windows announced 72 hours in advance are excluded from downtime calculations.
Maintenance operations are scheduled during low-traffic weekend UTC windows to avoid disrupting weekday operations.

## Service Credit Tiers
If monthly availability falls between 99.0% and 99.95%, affected workspaces receive a 10% invoice credit.
Availability below 99.0% qualifies for a 25% monthly invoice credit when claimed within 15 days of month end.
Credits apply automatically to the subsequent billing invoice and cannot be redeemed for cash payouts.
