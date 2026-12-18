"""Optional Gemini semantic judge for contradiction reconciliation with deterministic fallback."""

from __future__ import annotations

import json
import os
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from ragdoctor.models import ContradictionFinding, Severity


class AIJudgeResponse(BaseModel):
    """Strict schema validated on Gemini JSON output."""

    confirmed_conflict: bool = True
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    reconciled_proposal: str = Field(..., min_length=15, max_length=800)


def refine_contradictions_with_gemini(
    findings: list[ContradictionFinding],
    api_key: str | None = None,
    model: str | None = None,
    max_items: int = 5,
    timeout_s: float = 8.0,
) -> list[ContradictionFinding]:
    """Refine top contradiction findings via Gemini REST API, falling back cleanly on error."""
    resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not resolved_key or not findings:
        return findings

    resolved_model = (model or os.getenv("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{resolved_model}:generateContent?key={resolved_key}"
    )

    refined: list[ContradictionFinding] = []
    with httpx.Client(timeout=timeout_s) as client:
        for idx, finding in enumerate(findings):
            if idx >= max_items:
                refined.append(finding)
                continue

            prompt = (
                "You are auditing two enterprise knowledge base excerpts for contradiction.\n"
                "Return strict JSON matching keys: confirmed_conflict (bool), "
                "severity ('HIGH'|'MEDIUM'|'LOW'), reconciled_proposal (string).\n"
                "Anchor reconciled_proposal strictly in the provided quotes without inventing new numbers.\n\n"
                f"Document A ({finding.doc_a}, year={finding.doc_a_year}, line={finding.doc_a_line}):\n"
                f"{finding.doc_a_quote}\n\n"
                f"Document B ({finding.doc_b}, year={finding.doc_b_year}, line={finding.doc_b_line}):\n"
                f"{finding.doc_b_quote}\n"
            )
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                },
            }

            try:
                resp = client.post(endpoint, json=payload)
                if resp.status_code != 200:
                    refined.append(finding)
                    continue
                data = resp.json()
                raw_text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                parsed_json = json.loads(raw_text)
                validated = AIJudgeResponse.model_validate(parsed_json)
                if not validated.confirmed_conflict:
                    continue
                updated = finding.model_copy(
                    update={
                        "severity": Severity(validated.severity),
                        "reconciled_proposal": validated.reconciled_proposal.strip(),
                        "judge_source": "gemini",
                    }
                )
                refined.append(updated)
            except (httpx.HTTPError, ValueError, KeyError, IndexError, ValidationError):
                refined.append(finding)

    return refined
