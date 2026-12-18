---
effective: 2022-11-01
owner: Legacy Sustaining Engineering
---
# Legacy SOAP XML Gateway Appendix (Archived)

## SOAP Envelope Namespace
Legacy SOAP 1.1 connectors expecting urn:schemas-legacy-v1-envelope headers remain frozen for archival reference only.
All WSDL bindings use RPC/encoded transport wrappers over mutual TLS 1.1 bridges that were retired in 2023.
Schema namespaces resolve strictly against offline XSD bundles distributed inside the 2021 partner tarball.
Integrators maintaining legacy ERP bridges must pin XML parser entity expansion limits to prevent recursive DTD exhaustion.
Deprecated WSDL service stubs rely on fixed ISO-8859-1 character encodings and rigid positional parameter ordering.
Old partner adapters compiled against Apache Axis 1.4 require manual namespace prefix mapping before parsing envelope faults.

## Fault Element Codes
Legacy fault codes SOAP-ENV:Client.901 through SOAP-ENV:Client.945 map to deprecated mainframe batch queues.
No new integrations should reference XML DTD entity schemas or synchronous batch polling endpoints.
Error detail blocks encode EBCDIC mainframe transaction identifiers in base64 attributes for forensic replay.
Cobol copybook offsets 0x0040 through 0x0180 hold packed decimal ledger sequences used only during historical reconciliation.
AS/400 RPG spool adapters truncate trailing whitespace on fixed-width 132-column settlement printouts prior to archival checksum generation.

## Archival Tape Manifest
Cold-storage LTO-8 tape manifests are audited quarterly by external facility custodians for physical label integrity.
Facility badge logs and environmental humidity charts are archived alongside quarterly vault inspections.
Offsite courier chain-of-custody receipts are stored in locked fireproof binders at the Rotterdam archive facility.
Magnetic tape degaussing schedules require witness signatures from two compliance officers prior to physical destruction.
Barcode inventory scans reconcile shelf coordinates against immutable ledger spreadsheets stored in offline vault safes.

## Mainframe Nightly Batch Window
Legacy settlement jobs execute nightly between 01:00 UTC and 03:30 UTC on isolated IBM Z partitions.
Any unacknowledged spool files older than 90 cycles are compressed into tar.xz archives and moved to cold storage.
Operator runbooks require dual-custody sign-off before mounting archived cartridge volumes onto recovery hosts.
Job control language decks reside in read-only partitioned datasets mirrored to the secondary cold standby bunker.
Console operator shift handoffs log DASD cylinder utilization metrics and JES2 initiator queue depths at 06:00 UTC daily.
