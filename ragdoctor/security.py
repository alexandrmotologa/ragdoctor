"""Security, upload validation, path containment, and anti-SSRF webhook guards."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ragdoctor.models import CorpusDocument

MAX_CORPUS_BYTES = 4 * 1024 * 1024
MAX_DOC_COUNT = 60
MAX_DOC_CHARS = 25_000
ALLOWED_DOC_EXTENSIONS = {".md", ".txt", ".json", ".csv"}


class SecurityValidationError(ValueError):
    """Raised when input size, path containment, or SSRF guardrails fail."""


def decode_text_bytes(raw: bytes) -> str:
    """Decode bytes cleanly, stripping UTF-8 BOM and falling back to Latin-1."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


def validate_corpus_documents(documents: Iterable[CorpusDocument]) -> list[CorpusDocument]:
    """Enforce corpus file count, per-document character limits, and total 4 MB cap."""
    docs = list(documents)
    if not docs:
        raise SecurityValidationError("At least 1 document is required for an audit.")
    if len(docs) > MAX_DOC_COUNT:
        raise SecurityValidationError(
            f"Corpus exceeds maximum of {MAX_DOC_COUNT} documents (received {len(docs)})."
        )
    total_bytes = 0
    seen_ids: set[str] = set()
    for doc in docs:
        if doc.doc_id in seen_ids:
            raise SecurityValidationError(f"Duplicate document id '{doc.doc_id}' is not allowed.")
        seen_ids.add(doc.doc_id)
        if len(doc.content) > MAX_DOC_CHARS:
            raise SecurityValidationError(
                f"Document '{doc.filename}' exceeds {MAX_DOC_CHARS:,} characters."
            )
        total_bytes += len(doc.content.encode("utf-8"))
        if total_bytes > MAX_CORPUS_BYTES:
            raise SecurityValidationError(
                f"Total corpus size exceeds {MAX_CORPUS_BYTES // (1024 * 1024)} MB limit."
            )
    return docs


def resolve_safe_corpus_files(root_dir: Path) -> list[Path]:
    """Enumerate allowed corpus files strictly within root_dir, blocking traversal and symlinks."""
    resolved_root = root_dir.resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        raise SecurityValidationError(f"Corpus directory does not exist: {root_dir}")

    collected: list[Path] = []
    total_bytes = 0

    for candidate in sorted(resolved_root.rglob("*")):
        if candidate.is_symlink():
            raise SecurityValidationError(
                f"Refusing symlink inside corpus directory: {candidate.name}"
            )
        if not candidate.is_file():
            continue
        resolved_file = candidate.resolve()
        try:
            resolved_file.relative_to(resolved_root)
        except ValueError as exc:
            raise SecurityValidationError(
                f"Path traversal blocked outside corpus root: {candidate}"
            ) from exc

        if resolved_file.suffix.lower() not in ALLOWED_DOC_EXTENSIONS:
            continue

        file_size = resolved_file.stat().st_size
        total_bytes += file_size
        if total_bytes > MAX_CORPUS_BYTES:
            raise SecurityValidationError(
                f"Corpus directory exceeds {MAX_CORPUS_BYTES // (1024 * 1024)} MB limit."
            )
        collected.append(resolved_file)
        if len(collected) > MAX_DOC_COUNT:
            raise SecurityValidationError(
                f"Corpus directory exceeds {MAX_DOC_COUNT} document limit."
            )

    if not collected:
        raise SecurityValidationError(
            f"No supported corpus files ({', '.join(sorted(ALLOWED_DOC_EXTENSIONS))}) found in {resolved_root}."
        )
    return collected


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_webhook_url(url: str) -> str:
    """Validate outbound webhook URL against SSRF (HTTPS only, public DNS IPs only)."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise SecurityValidationError("Outbound webhook URL must use HTTPS.")
    if not parsed.netloc or not parsed.hostname:
        raise SecurityValidationError("Outbound webhook URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise SecurityValidationError("Embedded credentials in webhook URL are not allowed.")

    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "metadata.google.internal"} or hostname.endswith(".local"):
        raise SecurityValidationError("Local and internal hostnames are blocked for webhooks.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_blocked_ip(ip_literal):
            raise SecurityValidationError("Private or reserved IP targets are blocked for webhooks.")
        return cleaned

    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SecurityValidationError(f"Could not resolve webhook host '{hostname}'.") from exc

    if not addr_infos:
        raise SecurityValidationError(f"No DNS records found for webhook host '{hostname}'.")

    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = sockaddr[0].split("%")[0]
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SecurityValidationError(f"Invalid resolved IP for webhook host '{hostname}'.") from exc
        if _is_blocked_ip(resolved_ip):
            raise SecurityValidationError(
                f"Webhook target '{hostname}' resolved to blocked address {resolved_ip}."
            )

    return cleaned


def sign_webhook_payload(payload_bytes: bytes, secret: str) -> str:
    """Generate HMAC-SHA256 signature header value."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def dispatch_reindex_webhook(
    webhook_url: str,
    payload: dict,
    hmac_secret: str | None = None,
    timeout_s: float = 5.0,
) -> tuple[bool, str]:
    """Send approved patch notification to an SSRF-validated HTTPS webhook without redirects."""
    safe_url = validate_public_webhook_url(webhook_url)
    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "ragdoctor/0.1.0",
    }
    if hmac_secret:
        headers["X-RagDoctor-Signature"] = sign_webhook_payload(body_bytes, hmac_secret)

    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
            resp = client.post(safe_url, content=body_bytes, headers=headers)
        if 200 <= resp.status_code < 300:
            return True, f"dispatched:{resp.status_code}"
        return False, f"http_{resp.status_code}"
    except httpx.HTTPError as exc:
        return False, f"network_error:{exc.__class__.__name__}"


def hash_client_ip(client_ip: str, salt: str) -> str:
    """Salted SHA-256 hash of client IP for rate-limit buckets without storing raw IPs."""
    raw = f"{salt}:{client_ip}".encode()
    return hashlib.sha256(raw).hexdigest()[:24]
