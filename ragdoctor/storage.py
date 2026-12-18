"""Persistence layer supporting Memory, SQLite WAL, and Supabase PostgREST."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx

from ragdoctor.models import AuditSummary, CorpusDocument, PatchRecord, PatchStatus, QueryLogEntry

logger = logging.getLogger("ragdoctor.storage")


class StorageBackend(Protocol):
    """Contract for persisting audits, patch decisions, rate limits, and audit logs."""

    mode_name: str

    def save_audit(
        self,
        session_key: str,
        audit: AuditSummary,
        corpus_snapshot: dict | None = None,
    ) -> None: ...
    def get_latest_audit(self, session_key: str) -> AuditSummary | None: ...
    def get_corpus_snapshot(
        self, session_key: str
    ) -> tuple[list[CorpusDocument], list[QueryLogEntry]] | None: ...
    def get_audit(self, session_key: str, audit_id: str) -> AuditSummary | None: ...
    def list_audits(self, session_key: str, limit: int = 10) -> list[dict]: ...
    def save_patch_decision(self, session_key: str, audit_id: str | None, patch: PatchRecord) -> None: ...
    def list_patches(self, session_key: str) -> list[PatchRecord]: ...
    def consume_ai_rate_limit(self, ip_hash: str) -> tuple[bool, str]: ...
    def append_audit_log(self, session_key: str, event_type: str, actor: str, target_id: str | None, details: dict) -> None: ...


class MemoryStore:
    """In-process store for deterministic testing and stateless fallback."""

    mode_name = "memory"

    def __init__(self) -> None:
        self._audits: dict[str, dict[str, AuditSummary]] = {}
        self._audit_order: dict[str, list[str]] = {}
        self._snapshots: dict[str, dict] = {}
        self._patches: dict[str, dict[str, PatchRecord]] = {}
        self._rate_buckets: dict[str, int] = {}
        self._logs: list[dict] = []

    def save_audit(
        self,
        session_key: str,
        audit: AuditSummary,
        corpus_snapshot: dict | None = None,
    ) -> None:
        self._audits.setdefault(session_key, {})[audit.audit_id] = audit
        order = self._audit_order.setdefault(session_key, [])
        if audit.audit_id not in order:
            order.append(audit.audit_id)
        if corpus_snapshot is not None:
            self._snapshots[session_key] = corpus_snapshot
        for p in audit.patches:
            self._patches.setdefault(session_key, {}).setdefault(p.conflict_id, p)

    def get_corpus_snapshot(
        self, session_key: str
    ) -> tuple[list[CorpusDocument], list[QueryLogEntry]] | None:
        snap = self._snapshots.get(session_key)
        if not snap:
            return None
        docs = [CorpusDocument.model_validate(d) for d in snap.get("documents", [])]
        queries = [QueryLogEntry.model_validate(q) for q in snap.get("queries", [])]
        return (docs, queries) if docs else None

    def get_latest_audit(self, session_key: str) -> AuditSummary | None:
        order = self._audit_order.get(session_key, [])
        if not order:
            return None
        return self._audits.get(session_key, {}).get(order[-1])

    def get_audit(self, session_key: str, audit_id: str) -> AuditSummary | None:
        return self._audits.get(session_key, {}).get(audit_id)

    def list_audits(self, session_key: str, limit: int = 10) -> list[dict]:
        order = list(reversed(self._audit_order.get(session_key, [])))[:limit]
        audits = self._audits.get(session_key, {})
        return [
            {
                "audit_id": a.audit_id,
                "corpus_name": a.corpus_name,
                "health_score": a.health_score,
                "contradiction_count": a.contradiction_count,
                "dead_chunk_ratio": a.dead_chunk_ratio,
                "created_at": a.created_at,
            }
            for aid in order
            if (a := audits.get(aid)) is not None
        ]

    def save_patch_decision(self, session_key: str, audit_id: str | None, patch: PatchRecord) -> None:
        self._patches.setdefault(session_key, {})[patch.conflict_id] = patch
        if audit_id:
            audit = self.get_audit(session_key, audit_id)
            if audit:
                updated_patches = [
                    patch if existing.conflict_id == patch.conflict_id else existing
                    for existing in audit.patches
                ]
                audit.patches = updated_patches

    def list_patches(self, session_key: str) -> list[PatchRecord]:
        return list(self._patches.get(session_key, {}).values())

    def consume_ai_rate_limit(self, ip_hash: str) -> tuple[bool, str]:
        now = datetime.now(UTC)
        two_min_bucket = now.strftime("%Y%m%d%H") + f"{now.minute // 2:02d}"
        day_bucket = now.strftime("%Y%m%d")

        ip_2m_key = f"ip2m:{ip_hash}:{two_min_bucket}"
        ip_day_key = f"ipday:{ip_hash}:{day_bucket}"
        global_day_key = f"globalday:{day_bucket}"

        if self._rate_buckets.get(ip_2m_key, 0) >= 5:
            return False, "2-minute IP limit reached (5 calls / 2 min)"
        if self._rate_buckets.get(ip_day_key, 0) >= 25:
            return False, "daily IP limit reached (25 calls / day)"
        if self._rate_buckets.get(global_day_key, 0) >= 120:
            return False, "daily global limit reached (120 calls / day)"

        self._rate_buckets[ip_2m_key] = self._rate_buckets.get(ip_2m_key, 0) + 1
        self._rate_buckets[ip_day_key] = self._rate_buckets.get(ip_day_key, 0) + 1
        self._rate_buckets[global_day_key] = self._rate_buckets.get(global_day_key, 0) + 1
        return True, "ok"

    def append_audit_log(self, session_key: str, event_type: str, actor: str, target_id: str | None, details: dict) -> None:
        self._logs.append(
            {
                "session_key": session_key,
                "event_type": event_type,
                "actor": actor,
                "target_id": target_id,
                "details": details,
                "created_at": datetime.now(UTC).isoformat(),
            }
        )


class SqliteStore:
    """Local SQLite WAL persistence for CLI and offline studio runs."""

    mode_name = "sqlite"

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS audits (
                    audit_id TEXT PRIMARY KEY,
                    session_key TEXT NOT NULL,
                    corpus_name TEXT NOT NULL,
                    health_score REAL NOT NULL,
                    dead_chunk_ratio REAL NOT NULL,
                    contradiction_count INTEGER NOT NULL,
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS patches (
                    conflict_id TEXT NOT NULL,
                    session_key TEXT NOT NULL,
                    audit_id TEXT,
                    patch_json TEXT NOT NULL,
                    PRIMARY KEY (session_key, conflict_id)
                );
                CREATE TABLE IF NOT EXISTS rate_limits (
                    scope_key TEXT NOT NULL,
                    window_bucket TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (scope_key, window_bucket)
                );
                CREATE TABLE IF NOT EXISTS corpus_snapshots (
                    session_key TEXT PRIMARY KEY,
                    snapshot_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id TEXT PRIMARY KEY,
                    session_key TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    target_id TEXT,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def save_audit(
        self,
        session_key: str,
        audit: AuditSummary,
        corpus_snapshot: dict | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO audits
                (audit_id, session_key, corpus_name, health_score, dead_chunk_ratio, contradiction_count, summary_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit.audit_id,
                    session_key,
                    audit.corpus_name,
                    audit.health_score,
                    audit.dead_chunk_ratio,
                    audit.contradiction_count,
                    audit.model_dump_json(),
                    audit.created_at,
                ),
            )
            if corpus_snapshot is not None:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO corpus_snapshots (session_key, snapshot_json, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (session_key, json.dumps(corpus_snapshot), datetime.now(UTC).isoformat()),
                )
            for p in audit.patches:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO patches (conflict_id, session_key, audit_id, patch_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (p.conflict_id, session_key, audit.audit_id, p.model_dump_json()),
                )

    def get_corpus_snapshot(
        self, session_key: str
    ) -> tuple[list[CorpusDocument], list[QueryLogEntry]] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT snapshot_json FROM corpus_snapshots WHERE session_key = ?",
                (session_key,),
            ).fetchone()
        if not row:
            return None
        snap = json.loads(row["snapshot_json"])
        docs = [CorpusDocument.model_validate(d) for d in snap.get("documents", [])]
        queries = [QueryLogEntry.model_validate(q) for q in snap.get("queries", [])]
        return (docs, queries) if docs else None

    def get_latest_audit(self, session_key: str) -> AuditSummary | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT summary_json FROM audits WHERE session_key = ? ORDER BY created_at DESC LIMIT 1",
                (session_key,),
            ).fetchone()
        return AuditSummary.model_validate_json(row["summary_json"]) if row else None

    def get_audit(self, session_key: str, audit_id: str) -> AuditSummary | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT summary_json FROM audits WHERE session_key = ? AND audit_id = ?",
                (session_key, audit_id),
            ).fetchone()
        return AuditSummary.model_validate_json(row["summary_json"]) if row else None

    def list_audits(self, session_key: str, limit: int = 10) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT audit_id, corpus_name, health_score, contradiction_count, dead_chunk_ratio, created_at
                FROM audits WHERE session_key = ? ORDER BY created_at DESC LIMIT ?
                """,
                (session_key, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_patch_decision(self, session_key: str, audit_id: str | None, patch: PatchRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO patches (conflict_id, session_key, audit_id, patch_json)
                VALUES (?, ?, ?, ?)
                """,
                (patch.conflict_id, session_key, audit_id, patch.model_dump_json()),
            )
            if audit_id:
                audit = self.get_audit(session_key, audit_id)
                if audit:
                    audit.patches = [
                        patch if p.conflict_id == patch.conflict_id else p for p in audit.patches
                    ]
                    conn.execute(
                        "UPDATE audits SET summary_json = ? WHERE session_key = ? AND audit_id = ?",
                        (audit.model_dump_json(), session_key, audit_id),
                    )

    def list_patches(self, session_key: str) -> list[PatchRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT patch_json FROM patches WHERE session_key = ?",
                (session_key,),
            ).fetchall()
        return [PatchRecord.model_validate_json(r["patch_json"]) for r in rows]

    def consume_ai_rate_limit(self, ip_hash: str) -> tuple[bool, str]:
        now = datetime.now(UTC)
        two_min = now.strftime("%Y%m%d%H") + f"{now.minute // 2:02d}"
        day = now.strftime("%Y%m%d")
        checks = [
            (f"ip2m:{ip_hash}", two_min, 5, "2-minute IP limit reached (5 calls / 2 min)"),
            (f"ipday:{ip_hash}", day, 25, "daily IP limit reached (25 calls / day)"),
            ("global", day, 120, "daily global limit reached (120 calls / day)"),
        ]
        with self._connect() as conn:
            for scope, bucket, cap, msg in checks:
                row = conn.execute(
                    "SELECT hit_count FROM rate_limits WHERE scope_key = ? AND window_bucket = ?",
                    (scope, bucket),
                ).fetchone()
                if row and int(row["hit_count"]) >= cap:
                    return False, msg
            for scope, bucket, _cap, _msg in checks:
                conn.execute(
                    """
                    INSERT INTO rate_limits (scope_key, window_bucket, hit_count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(scope_key, window_bucket) DO UPDATE SET hit_count = hit_count + 1
                    """,
                    (scope, bucket),
                )
        return True, "ok"

    def append_audit_log(self, session_key: str, event_type: str, actor: str, target_id: str | None, details: dict) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (id, session_key, event_type, actor, target_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex,
                    session_key,
                    event_type,
                    actor,
                    target_id,
                    json.dumps(details),
                    datetime.now(UTC).isoformat(),
                ),
            )


class SupabaseStore:
    """Supabase PostgREST persistence with isolated ragdoctor_* tables and RLS secret header."""

    mode_name = "supabase"

    def __init__(self, url: str, anon_key: str, server_secret: str) -> None:
        self.base_url = url.rstrip("/") + "/rest/v1"
        self.headers = {
            "apikey": anon_key,
            "Authorization": f"Bearer {anon_key}",
            "x-ragdoctor-server-secret": server_secret,
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        }
        self._fallback = MemoryStore()

    def _ensure_workspace(self, client: httpx.Client, session_key: str) -> str:
        resp = client.get(
            f"{self.base_url}/ragdoctor_workspaces",
            headers=self.headers,
            params={"session_key": f"eq.{session_key}", "select": "id"},
        )
        if resp.status_code == 200 and resp.json():
            return resp.json()[0]["id"]
        created = client.post(
            f"{self.base_url}/ragdoctor_workspaces",
            headers={**self.headers, "Prefer": "resolution=merge-duplicates,return=representation"},
            json={"session_key": session_key},
        )
        created.raise_for_status()
        return created.json()[0]["id"]

    def save_audit(
        self,
        session_key: str,
        audit: AuditSummary,
        corpus_snapshot: dict | None = None,
    ) -> None:
        self._fallback.save_audit(session_key, audit, corpus_snapshot=corpus_snapshot)
        summary_payload = audit.model_dump()
        if corpus_snapshot is not None:
            summary_payload["corpus_snapshot"] = corpus_snapshot
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.post(
                    f"{self.base_url}/ragdoctor_audits",
                    headers=self.headers,
                    json={
                        "workspace_id": ws_id,
                        "corpus_name": audit.corpus_name,
                        "doc_count": audit.doc_count,
                        "chunk_count": audit.chunk_count,
                        "health_score": audit.health_score,
                        "dead_chunk_ratio": audit.dead_chunk_ratio,
                        "contradiction_count": audit.contradiction_count,
                        "gap_count": audit.coverage_gap_count,
                        "summary_json": summary_payload,
                    },
                )
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("Supabase save_audit failed (%s); kept in fallback memory.", exc.__class__.__name__)

    def get_corpus_snapshot(
        self, session_key: str
    ) -> tuple[list[CorpusDocument], list[QueryLogEntry]] | None:
        cached = self._fallback.get_corpus_snapshot(session_key)
        if cached is not None:
            return cached
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.get(
                    f"{self.base_url}/ragdoctor_audits",
                    headers=self.headers,
                    params={
                        "workspace_id": f"eq.{ws_id}",
                        "select": "summary_json",
                        "order": "created_at.desc",
                        "limit": "1",
                    },
                )
                if resp.status_code == 200 and resp.json():
                    summary_json = resp.json()[0].get("summary_json") or {}
                    snap = summary_json.get("corpus_snapshot")
                    if isinstance(snap, dict):
                        docs = [CorpusDocument.model_validate(d) for d in snap.get("documents", [])]
                        queries = [QueryLogEntry.model_validate(q) for q in snap.get("queries", [])]
                        if docs:
                            return docs, queries
        except httpx.HTTPError as exc:
            logger.warning("Supabase get_corpus_snapshot failed (%s).", exc.__class__.__name__)
        return None

    def get_latest_audit(self, session_key: str) -> AuditSummary | None:
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.get(
                    f"{self.base_url}/ragdoctor_audits",
                    headers=self.headers,
                    params={
                        "workspace_id": f"eq.{ws_id}",
                        "select": "summary_json",
                        "order": "created_at.desc",
                        "limit": "1",
                    },
                )
                if resp.status_code == 200 and resp.json():
                    return AuditSummary.model_validate(resp.json()[0]["summary_json"])
        except httpx.HTTPError as exc:
            logger.warning("Supabase get_latest_audit failed (%s); falling back to memory.", exc.__class__.__name__)
        return self._fallback.get_latest_audit(session_key)

    def get_audit(self, session_key: str, audit_id: str) -> AuditSummary | None:
        cached = self._fallback.get_audit(session_key, audit_id)
        if cached is not None:
            return cached
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.get(
                    f"{self.base_url}/ragdoctor_audits",
                    headers=self.headers,
                    params={
                        "workspace_id": f"eq.{ws_id}",
                        "summary_json->>audit_id": f"eq.{audit_id}",
                        "select": "summary_json",
                        "limit": "1",
                    },
                )
                if resp.status_code == 200 and resp.json():
                    return AuditSummary.model_validate(resp.json()[0]["summary_json"])
        except httpx.HTTPError:
            pass
        return None

    def list_audits(self, session_key: str, limit: int = 10) -> list[dict]:
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.get(
                    f"{self.base_url}/ragdoctor_audits",
                    headers=self.headers,
                    params={
                        "workspace_id": f"eq.{ws_id}",
                        "select": "corpus_name,health_score,contradiction_count,dead_chunk_ratio,created_at,summary_json",
                        "order": "created_at.desc",
                        "limit": str(limit),
                    },
                )
                if resp.status_code == 200:
                    rows = []
                    for item in resp.json():
                        s = item.get("summary_json") or {}
                        rows.append(
                            {
                                "audit_id": s.get("audit_id", ""),
                                "corpus_name": item["corpus_name"],
                                "health_score": float(item["health_score"]),
                                "contradiction_count": item["contradiction_count"],
                                "dead_chunk_ratio": float(item["dead_chunk_ratio"]),
                                "created_at": item["created_at"],
                            }
                        )
                    return rows
        except httpx.HTTPError:
            pass
        return self._fallback.list_audits(session_key, limit=limit)

    def save_patch_decision(self, session_key: str, audit_id: str | None, patch: PatchRecord) -> None:
        self._fallback.save_patch_decision(session_key, audit_id, patch)
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                client.post(
                    f"{self.base_url}/ragdoctor_patches",
                    headers=self.headers,
                    json={
                        "workspace_id": ws_id,
                        "conflict_id": patch.conflict_id,
                        "doc_a": patch.doc_a,
                        "doc_b": patch.doc_b,
                        "reconciled_text": patch.reconciled_text,
                        "status": patch.status.value,
                        "operator_note": patch.operator_note,
                        "webhook_status": patch.webhook_status,
                        "resolved_at": patch.resolved_at,
                    },
                )
        except httpx.HTTPError:
            pass

    def list_patches(self, session_key: str) -> list[PatchRecord]:
        try:
            with httpx.Client(timeout=6.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                resp = client.get(
                    f"{self.base_url}/ragdoctor_patches",
                    headers=self.headers,
                    params={
                        "workspace_id": f"eq.{ws_id}",
                        "order": "created_at.desc",
                        "limit": "50",
                    },
                )
                if resp.status_code == 200:
                    seen: dict[str, PatchRecord] = {}
                    for row in resp.json():
                        cid = row["conflict_id"]
                        if cid not in seen:
                            seen[cid] = PatchRecord(
                                patch_id=str(row["id"]),
                                conflict_id=cid,
                                doc_a=row["doc_a"],
                                doc_b=row["doc_b"],
                                reconciled_text=row["reconciled_text"],
                                status=PatchStatus(row["status"]),
                                operator_note=row.get("operator_note"),
                                webhook_status=row.get("webhook_status"),
                                created_at=row["created_at"],
                                resolved_at=row.get("resolved_at"),
                            )
                    if seen:
                        return list(seen.values())
        except httpx.HTTPError:
            pass
        return self._fallback.list_patches(session_key)

    def consume_ai_rate_limit(self, ip_hash: str) -> tuple[bool, str]:
        now = datetime.now(UTC)
        two_min = now.strftime("%Y%m%d%H") + f"{now.minute // 2:02d}"
        day = now.strftime("%Y%m%d")
        checks = [
            (f"ip2m:{ip_hash}", two_min, 5, "2-minute IP limit reached (5 calls / 2 min)"),
            (f"ipday:{ip_hash}", day, 25, "daily IP limit reached (25 calls / day)"),
            ("global", day, 120, "daily global limit reached (120 calls / day)"),
        ]
        try:
            with httpx.Client(timeout=4.0) as client:
                for scope, bucket, cap, msg in checks:
                    resp = client.get(
                        f"{self.base_url}/ragdoctor_rate_limits",
                        headers=self.headers,
                        params={
                            "scope_key": f"eq.{scope}",
                            "window_bucket": f"eq.{bucket}",
                            "select": "id,hit_count",
                        },
                    )
                    if resp.status_code == 200 and resp.json():
                        row = resp.json()[0]
                        if int(row["hit_count"]) >= cap:
                            return False, msg
                for scope, bucket, _cap, _msg in checks:
                    resp = client.get(
                        f"{self.base_url}/ragdoctor_rate_limits",
                        headers=self.headers,
                        params={
                            "scope_key": f"eq.{scope}",
                            "window_bucket": f"eq.{bucket}",
                            "select": "id,hit_count",
                        },
                    )
                    if resp.status_code == 200 and resp.json():
                        row = resp.json()[0]
                        client.patch(
                            f"{self.base_url}/ragdoctor_rate_limits",
                            headers=self.headers,
                            params={"id": f"eq.{row['id']}"},
                            json={
                                "hit_count": int(row["hit_count"]) + 1,
                                "updated_at": now.isoformat(),
                            },
                        )
                    else:
                        client.post(
                            f"{self.base_url}/ragdoctor_rate_limits",
                            headers=self.headers,
                            json={
                                "scope_key": scope,
                                "window_bucket": bucket,
                                "hit_count": 1,
                            },
                        )
                return True, "ok"
        except httpx.HTTPError:
            return self._fallback.consume_ai_rate_limit(ip_hash)

    def append_audit_log(self, session_key: str, event_type: str, actor: str, target_id: str | None, details: dict) -> None:
        self._fallback.append_audit_log(session_key, event_type, actor, target_id, details)
        try:
            with httpx.Client(timeout=4.0) as client:
                ws_id = self._ensure_workspace(client, session_key)
                client.post(
                    f"{self.base_url}/ragdoctor_audit_log",
                    headers=self.headers,
                    json={
                        "workspace_id": ws_id,
                        "event_type": event_type,
                        "actor": actor,
                        "target_id": target_id,
                        "details": details,
                    },
                )
        except httpx.HTTPError as exc:
            logger.warning("Supabase append_audit_log failed (%s).", exc.__class__.__name__)


def get_storage_diagnostics() -> dict[str, str | None]:
    """Report configured vs active storage mode without exposing secrets."""
    mode = (os.getenv("RAGDOCTOR_STORAGE_MODE") or "").strip().lower() or "auto"
    supabase_url = (os.getenv("SUPABASE_URL") or "").strip()
    supabase_key = (os.getenv("SUPABASE_ANON_KEY") or "").strip()
    server_secret = (os.getenv("RAGDOCTOR_SERVER_SECRET") or "").strip()
    missing = [
        name
        for name, val in (
            ("SUPABASE_URL", supabase_url),
            ("SUPABASE_ANON_KEY", supabase_key),
            ("RAGDOCTOR_SERVER_SECRET", server_secret),
        )
        if not val
    ]
    if mode == "supabase" and missing:
        return {
            "configured_mode": mode,
            "warning": f"Supabase requested but missing env vars: {', '.join(missing)}. Using fallback.",
        }
    return {"configured_mode": mode, "warning": None}


def create_storage_backend() -> StorageBackend:
    """Instantiate configured persistence backend cleanly."""
    mode = (os.getenv("RAGDOCTOR_STORAGE_MODE") or "").strip().lower()
    supabase_url = (os.getenv("SUPABASE_URL") or "").strip()
    supabase_key = (os.getenv("SUPABASE_ANON_KEY") or "").strip()
    server_secret = (os.getenv("RAGDOCTOR_SERVER_SECRET") or "").strip()

    if (mode == "supabase" or not mode) and supabase_url and supabase_key and server_secret:
        return SupabaseStore(supabase_url, supabase_key, server_secret)

    if mode == "sqlite" or os.getenv("RAGDOCTOR_SQLITE_PATH"):
        db_path = Path(os.getenv("RAGDOCTOR_SQLITE_PATH") or ".ragdoctor/ragdoctor.db")
        return SqliteStore(db_path)

    return MemoryStore()
