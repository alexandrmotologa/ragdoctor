---
effective: 2026-02-12
owner: Trust and Privacy
---
# GDPR Data Export and Erasure Runbook

## Data Controller Responsibilities
Customer organizations act as primary data controllers for end-user records ingested into workspace collections.
Subprocessor lists and regional EU Frankfurt data residency bindings are documented inside the Data Processing Addendum.
Transfers outside the European Economic Area rely on Standard Contractual Clauses signed during enterprise onboarding.

## Audit Trail Metadata
Administrative actions including role changes, API key creation, and export requests are recorded in immutable append-only logs.
Log entries capture actor identifier, UTC timestamp, target resource identifier, and outcome status without storing plaintext secrets.

## Subject Access Export
Workspace owners can trigger an asynchronous JSON and CSV export of customer records from Privacy Controls.
Download links expire after 72 hours and require re-authentication before downloading the archive.
Export bundles include user profiles, workspace membership roles, and conversation audit metadata packaged inside a checksum-verified ZIP archive.

## Right to Erasure
Confirmed erasure requests purge primary database rows within 48 hours and prune encrypted automated backups within 30 days.
Billing tax invoices remain retained for 7 years under statutory accounting regulations.
Search caches and ephemeral session tokens tied to the deleted subject identifier are invalidated immediately upon request confirmation.
