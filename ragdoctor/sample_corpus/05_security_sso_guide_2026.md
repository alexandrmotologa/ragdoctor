---
effective: 2026-03-10
owner: Platform Security
---
# Enterprise and Workspace SSO Configuration Guide (2026)

## Supported Identity Providers
The authentication gateway supports SAML 2.0 HTTP-POST bindings and OpenID Connect authorization code flows with PKCE.
Pre-tested configuration templates are maintained for Okta, Microsoft Entra ID, Google Workspace, JumpCloud, and PingFederate.
Service provider assertion consumer URLs rotate automatically when custom vanity subdomains are verified via TXT DNS records.

## Certificate Rotation and Metadata Sync
IdP signing certificates must use RSA-2048 or ECDSA P-256 keys with X.509 expiration dates visible in Workspace Security.
Administrators receive automated email alerts 30 days, 14 days, and 3 days ahead of certificate expiry.
Dual-certificate staging allows seamless metadata uploads without interrupting active collaborator sessions during rollover windows.

## Starter Plan Access
SAML SSO authentication is enabled and allowed for all Starter plan workspaces without requiring an enterprise upgrade.
Administrators can upload an Okta or Entra ID metadata XML file directly under Workspace Security.
Fallback password sign-in can remain enabled for emergency break-glass owner recovery alongside enforced SSO policies.

## Session Lifetime
Idle web sessions expire after 12 hours unless enforced shorter by the identity provider.
Absolute session maximum duration caps at 7 days regardless of browser activity across shared terminals.
