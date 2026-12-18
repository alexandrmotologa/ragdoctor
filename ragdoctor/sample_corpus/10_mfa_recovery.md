---
effective: 2026-02-20
owner: Account Security
---
# Multi-Factor Authentication and Recovery Codes

## Workspace Enforcement Policy
Organization owners can enforce mandatory multi-factor authentication across all collaborator and read-only seats.
Grace periods of 7 days allow invited members to finish initial authenticator enrollment before login gating takes effect.
API service tokens remain scoped separately and require workspace audit approval for non-interactive CI runners.

## Trusted Device Persistence
Users may optionally mark a managed corporate workstation browser as trusted for 14 days via signed HTTP-only cookies.
Revoking all active sessions from Account Security immediately invalidates every trusted device token across the workspace.

## Authenticator Enrollment
Every workspace administrator must enroll either a TOTP authenticator application or a FIDO2 hardware security key.
SMS one-time codes are disabled across all workspaces due to SIM-swap risk.
Multiple hardware passkeys may be bound to a single profile so operators keep a secondary physical token offsite.

## Lost Device Recovery
Users who lose their primary authenticator can sign in with one of 8 single-use backup recovery codes generated during onboarding.
If no backup code remains, a workspace owner must verify identity via video check before resetting MFA factors.
Each recovery code becomes invalid immediately after one successful authentication challenge.
